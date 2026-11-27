#!/usr/bin/env python3
"""Score the dependency & tooling audit data.

Usage:
    python3 score_dependencies.py [DEPS_JSON] [--out SCORES_JSON]

Defaults:
    DEPS_JSON      audit-report/deps-data.json
    --out          audit-report/scores.json

Reads the dependency data gathered by the dependency-auditor agent
(schema: references/deps.md) and computes three deterministic scores on a
0-10 scale (10 = best) plus an overall score:

    freshness      how current the used tools & libraries are
    vulnerability  exposure to known advisories affecting the used versions
    license        license hygiene — copyleft, unknown, and commercial flags

Scoring is fully deterministic: same input, same scores. Verifiers re-derive
by re-running this script on the same deps-data.json. Formulas are documented
in references/deps.md — keep script and doc in sync.

Writes scores.json (schema: software-audit/scores@1) with per-dimension
details and an enriched per-dependency summary that phase 5 copies into
report-data.json for the interactive report.

Python 3 standard library only — runs in static mode too.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_OUT = "software-audit/scores@1"
NOT_EVALUATED = "not evaluated"

# --- scoring constants (documented in references/deps.md) -------------------

FRESH_POINTS = {
    "current": 10.0,
    "patch-behind": 8.0,
    "minor-behind": 6.0,
    "major-behind": 3.0,
    "unknown": 5.0,
}
DIRECT_WEIGHT = 2.0
TRANSITIVE_WEIGHT = 1.0

VULN_DEDUCT = {"critical": 3.0, "high": 1.5, "medium": 0.5, "low": 0.2}
VULN_UNKNOWN_SEVERITY = 0.5   # advisory without severity → treat as medium
VULN_PER_DEP_CAP = 6.0

LICENSE_DEDUCT = {
    "permissive": 0.0,
    "weak-copyleft": 0.5,
    "strong-copyleft": 2.5,
    "network-copyleft": 3.5,
    "commercial": 0.5,
    "unknown": 1.5,
}
CONCERN_CATEGORIES = {"strong-copyleft", "network-copyleft", "commercial", "unknown"}

LABELS: list[tuple[float, str]] = [(8.5, "good"), (7.0, "ok"), (5.0, "attention"), (0.0, "poor")]

# --- SPDX id → category fallback ---------------------------------------------

SPDX_CATEGORY = {
    # permissive
    "mit": "permissive", "isc": "permissive", "zlib": "permissive",
    "0bsd": "permissive", "unlicense": "permissive", "wtfpl": "permissive",
    "bsd-2-clause": "permissive", "bsd-3-clause": "permissive",
    "bsd-3-clause-clear": "permissive", "bsd-2-clause-freebsd": "permissive",
    "apache-1.0": "permissive", "apache-1.1": "permissive", "apache-2.0": "permissive",
    "python-2.0": "permissive", "psf-2.0": "permissive", "postgresql": "permissive",
    "curl": "permissive", "artistic-2.0": "permissive",
    "boost-1.0": "permissive", "boost-1.1": "permissive",
    # weak copyleft
    "mpl-1.0": "weak-copyleft", "mpl-1.1": "weak-copyleft", "mpl-2.0": "weak-copyleft",
    "lgpl-2.0": "weak-copyleft", "lgpl-2.1": "weak-copyleft", "lgpl-3.0": "weak-copyleft",
    "lgpl-2.1-rx": "weak-copyleft",
    "epl-1.0": "weak-copyleft", "epl-2.0": "weak-copyleft",
    "cddl-1.0": "weak-copyleft", "cddl-1.1": "weak-copyleft",
    # strong copyleft
    "gpl-1.0": "strong-copyleft", "gpl-1.1": "strong-copyleft",
    "gpl-2.0": "strong-copyleft", "gpl-3.0": "strong-copyleft",
    # network copyleft
    "agpl-1.0": "network-copyleft", "agpl-3.0": "network-copyleft",
    "sspl-1.0": "network-copyleft",
    "osl-1.0": "network-copyleft", "osl-1.1": "network-copyleft",
    "osl-2.0": "network-copyleft", "osl-2.1": "network-copyleft", "osl-3.0": "network-copyleft",
    "eupl-1.1": "network-copyleft", "eupl-1.2": "network-copyleft",
}

CATEGORY_ALIASES = {
    "proprietary": "commercial",
    "permissive": "permissive",
    "weak-copyleft": "weak-copyleft",
    "strong-copyleft": "strong-copyleft",
    "network-copyleft": "network-copyleft",
    "copyleft": "strong-copyleft",
    "commercial": "commercial",
    "unknown": "unknown",
    "": None,
}


def normalize_category(category, spdx):
    """Resolve a license category: explicit category first, then SPDX id."""
    cat = str(category or "").strip().lower().replace("_", "-").replace(" ", "-")
    if cat in CATEGORY_ALIASES and CATEGORY_ALIASES[cat]:
        return CATEGORY_ALIASES[cat]
    s = str(spdx or "").strip().lower()
    s = re.sub(r"-only$", "", s)
    s = re.sub(r"-or-later$", "", s)
    s = re.sub(r"\+?$", "", s)
    if s in SPDX_CATEGORY:
        return SPDX_CATEGORY[s]
    if s.startswith("agpl") or s.startswith("sspl") or s.startswith("osl") or s.startswith("eupl"):
        return "network-copyleft"
    if s.startswith("gpl") or s == "gpl":
        return "strong-copyleft"
    if s.startswith("lgpl") or s.startswith("mpl") or s.startswith("epl") or s.startswith("cddl"):
        return "weak-copyleft"
    if (s.startswith("bsd") or s.startswith("mit") or s.startswith("apache")
            or s.startswith("isc") or s.startswith("zlib") or s.startswith("python")
            or s.startswith("psf") or s.startswith("boost")):
        return "permissive"
    return "unknown"


# --- version handling ---------------------------------------------------------

def parse_version(v):
    """Best-effort numeric version parse → (major, minor, patch) or None."""
    m = re.match(r"^\s*[vV]?\s*(\d+)(?:[.](\d+))?(?:[.](\d+))?", str(v or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))


def freshness_status(used, latest):
    u, l = parse_version(used), parse_version(latest)
    if u is None or l is None:
        return "unknown"
    if u == l:
        return "current"
    if u < l:
        if u[0] < l[0]:
            return "major-behind"
        if u[1] < l[1]:
            return "minor-behind"
        return "patch-behind"
    return "unknown"  # used newer than latest — lookup data is odd; treat as unknown


def label_for(score):
    if score is None:
        return NOT_EVALUATED
    for threshold, name in LABELS:
        if score >= threshold:
            return name
    return "poor"


def round1(x):
    return None if x is None else round(x, 1)


# --- main --------------------------------------------------------------------

def fail(msg):
    print(f"score_dependencies: {msg}", file=sys.stderr)
    sys.exit(1)


def dep_used_version(d):
    used = d.get("used")
    if isinstance(used, dict):
        return used.get("version"), used.get("resolution", "unknown")
    return used, "unknown"


def dep_latest_version(d):
    latest = d.get("latest")
    if isinstance(latest, dict):
        return latest.get("version")
    return latest


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("deps", nargs="?", default="audit-report/deps-data.json",
                    help="path to deps-data.json")
    ap.add_argument("--out", default=None, help="output scores.json (default: audit-report/scores.json)")
    args = ap.parse_args()

    deps_path = Path(args.deps)
    if not deps_path.is_file():
        fail(f"dependency data not found: {deps_path} — the dependency-auditor agent writes it "
             "(schema: references/deps.md)")
    try:
        doc = json.loads(deps_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{deps_path} is not valid JSON: {e}")

    deps = doc.get("dependencies")
    if not isinstance(deps, list):
        fail(f"{deps_path} must contain a 'dependencies' array (schema: references/deps.md)")

    mode = str(doc.get("mode") or "static").lower()
    notes = [str(n) for n in (doc.get("notes") or [])]
    computed_notes: list[str] = []

    # --- enriched per-dependency rows -----------------------------------------
    rows = []
    fresh_status_counts: dict[str, int] = {}
    fresh_weighted_sum = 0.0
    fresh_weight_sum = 0.0
    sev_counts: dict[str, int] = {}
    affected: list[str] = []
    vuln_deduct_total = 0.0
    lic_counts: dict[str, int] = {}
    lic_deduct_total = 0.0
    concerns = []

    for d in deps:
        name = str(d.get("name") or "?")
        used_ver, resolution = dep_used_version(d)
        latest_ver = dep_latest_version(d)
        weight = TRANSITIVE_WEIGHT if d.get("direct") is False else DIRECT_WEIGHT

        status = freshness_status(used_ver, latest_ver)
        points = FRESH_POINTS[status]
        fresh_status_counts[status] = fresh_status_counts.get(status, 0) + 1
        fresh_weighted_sum += points * weight
        fresh_weight_sum += weight
        if status == "unknown" and (used_ver or latest_ver):
            computed_notes.append(
                f"{name}: freshness unknown — used/latest version not comparable "
                f"(used={used_ver!r}, latest={latest_ver!r})")

        vs = []
        per_dep_deduct = 0.0
        for v in (d.get("vulnerabilities") or []):
            sev = str(v.get("severity") or "").strip().lower()
            if sev not in VULN_DEDUCT:
                sev = "unknown"
            sev_counts[sev] = sev_counts.get(sev, 0) + 1
            per_dep_deduct += VULN_DEDUCT.get(sev, VULN_UNKNOWN_SEVERITY)
            vs.append({
                "id": str(v.get("id") or "?"),
                "severity": v.get("severity") or "unknown",
                "fixedIn": v.get("fixedIn"),
                "source": v.get("source"),
            })
        per_dep_deduct = min(per_dep_deduct, VULN_PER_DEP_CAP)
        vuln_deduct_total += per_dep_deduct
        if vs:
            affected.append(name)

        lic_raw = d.get("license") or {}
        category = normalize_category(lic_raw.get("category"), lic_raw.get("spdx"))
        lic_counts[category] = lic_counts.get(category, 0) + 1
        lic_deduct_total += LICENSE_DEDUCT[category]
        concern = bool(vs) or category in CONCERN_CATEGORIES or (
            category == "weak-copyleft" and bool(lic_raw.get("note")))
        if category in CONCERN_CATEGORIES or (category == "weak-copyleft" and lic_raw.get("note")):
            concerns.append({
                "name": name,
                "spdx": lic_raw.get("spdx"),
                "category": category,
                "note": lic_raw.get("note"),
            })

        rows.append({
            "name": name,
            "ecosystem": d.get("ecosystem"),
            "type": d.get("type") or "library",
            "direct": d.get("direct") is not False,
            "used": used_ver,
            "resolution": resolution,
            "latest": latest_ver,
            "freshness": {"status": status, "points": points},
            "vulnerabilities": vs,
            "license": {
                "spdx": lic_raw.get("spdx"),
                "category": category,
                "source": lic_raw.get("source"),
                "note": lic_raw.get("note"),
            },
            "concern": concern,
        })

    n = len(deps)

    # --- dimensions ----------------------------------------------------------
    dims: dict[str, dict] = {}

    if n:
        fresh_score = round1(fresh_weighted_sum / fresh_weight_sum)
        fresh_detail = f"{fresh_status_counts.get('current', 0)} of {n} current"
        for k in ("patch-behind", "minor-behind", "major-behind", "unknown"):
            if fresh_status_counts.get(k):
                fresh_detail += f" · {fresh_status_counts[k]} {k}"
        dims["freshness"] = {"score": fresh_score, "label": label_for(fresh_score),
                             "detail": fresh_detail, "status_counts": fresh_status_counts}

        if str(doc.get("vulnCheck") or "").strip().lower() == "unavailable":
            dims["vulnerability"] = {
                "score": None, "label": NOT_EVALUATED,
                "detail": "advisory lookup unavailable in this run — not evaluated",
                "by_severity": {}, "affected": []}
            computed_notes.append("vulnerability score not evaluated: vulnCheck unavailable")
        else:
            vuln_score = round1(max(0.0, 10.0 - vuln_deduct_total))
            total_v = sum(sev_counts.values())
            sev_detail = f"{total_v} advisories"
            for k in ("critical", "high", "medium", "low", "unknown"):
                if sev_counts.get(k):
                    sev_detail += f" · {sev_counts[k]} {k}"
            sev_detail += f" — across {len(affected)} of {n} dependencies"
            dims["vulnerability"] = {"score": vuln_score, "label": label_for(vuln_score),
                                     "detail": sev_detail, "by_severity": sev_counts,
                                     "affected": affected}

        lic_score = round1(max(0.0, 10.0 - lic_deduct_total))
        lic_detail = " · ".join(
            f"{v} {k}" for k, v in sorted(lic_counts.items(), key=lambda kv: -kv[1]))
        dims["license"] = {"score": lic_score, "label": label_for(lic_score),
                           "detail": lic_detail, "by_category": lic_counts,
                           "concerns": concerns}
    else:
        dims["freshness"] = {"score": None, "label": NOT_EVALUATED,
                             "detail": "no dependencies listed", "status_counts": {}}
        dims["vulnerability"] = {"score": None, "label": NOT_EVALUATED,
                                 "detail": "no dependencies listed", "by_severity": {},
                                 "affected": []}
        dims["license"] = {"score": None, "label": NOT_EVALUATED,
                           "detail": "no dependencies listed", "by_category": {},
                           "concerns": []}

    evaluated = [d["score"] for d in dims.values() if d["score"] is not None]
    overall_score = round1(sum(evaluated) / len(evaluated)) if evaluated else None
    overall_detail = ", ".join(
        f"{k} {dims[k]['score']}" for k in ("freshness", "vulnerability", "license")
        if dims[k]["score"] is not None) or "nothing evaluated"

    out = {
        "schema": SCHEMA_OUT,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(deps_path),
        "mode": mode,
        "dependency_count": n,
        "dimensions": dims,
        "overall": {"score": overall_score, "label": label_for(overall_score),
                    "detail": "mean of " + overall_detail},
        "dependencies": rows,
        "notes": notes + computed_notes,
    }

    out_path = Path(args.out) if args.out else deps_path.parent / "scores.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"wrote {out_path} — {n} dependencies, mode {mode}")
    for k, v in dims.items():
        print(f"  {k:13} {str(v['score']):>4}  {v['label']:13} {v['detail']}")
    print(f"  {'overall':13} {str(out['overall']['score']):>4}  {out['overall']['label']}")
    if concerns:
        print(f"  license concerns: {', '.join(c['name'] + ' (' + str(c['spdx']) + ')' for c in concerns)}")


if __name__ == "__main__":
    main()