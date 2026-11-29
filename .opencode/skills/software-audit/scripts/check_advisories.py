#!/usr/bin/env python3
"""Deterministic OSV.dev advisory lookup for the dependency audit.

Usage:
    python3 check_advisories.py [DEPS_JSON] [--out PATH] [--endpoint URL]
                                [--replay FILE] [--timeout SEC] [--batch N] [--json]

Defaults:
    DEPS_JSON     audit-report/deps-data.json
    --out         audit-report/osv-data.json
    --endpoint    https://api.osv.dev/v1
    --replay      (none) — offline mode: canned responses from a JSON file,
                  keyed "name@<osv-ecosystem>@version" → [vuln objects].
                  Runs the same matching code with no network. For tests.

Reads the dependency-auditor's deps-data.json and, for every dependency with
a resolved version in a known ecosystem, queries OSV (one batch POST plus one
GET per unique advisory id — read-only, no install: allowed in static mode
too). For each returned advisory it then checks the **affected range against
the used version** — an advisory that does not cover the used version is
listed under notInRange, never as affecting (check the range, don't
name-match).

Writes osv-data.json:
    results[].advisories   in-range advisories, ready to merge into
                           deps-data.json's vulnerabilities (source: "osv")
    results[].notInRange   ids OSV returned but that do NOT affect the used
                           version — evidence that the range was checked
    rangeCheck             "in-range" | "unknown-range" (undecidable versions —
                           listed under advisories, verify by hand)
    vulnCheck              "checked" | "unavailable" (network down → the
                           vulnerability score reports not evaluated; the
                           agent may still look advisories up by hand)

The dependency-auditor merges results into deps-data.json and cites this
file as evidence; it adds vendor advisories OSV does not carry itself.
Exit code: 0 whenever the output was written (advisories found are data, not
errors); 1 on input errors. Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "software-audit/osv-data@1"

# deps-data ecosystem names → OSV ecosystem names
OSV_ECOSYSTEM = {
    "pip": "PyPI",
    "npm": "npm",
    "cargo": "crates.io",
    "go": "Go",
    "gem": "RubyGems",
    "maven": "Maven",
    "composer": "Packagist",
    "mix": "Hex",
    "pub": "Pub",
    "nuget": "NuGet",
}

SEVERITIES = ("critical", "high", "medium", "low")


def fail(msg: str) -> None:
    print(f"check_advisories: {msg}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- versions

# recognized pre-release / release suffix markers, in release-order rank
PRE_RELEASE = {"dev": 0, "snapshot": 0, "a": 1, "alpha": 1, "b": 2, "beta": 2,
               "c": 3, "pre": 4, "preview": 4, "rc": 5, "r": 5,
               "final": 6, "release": 6, "post": 7, "rev": 7, "pl": 8, "p": 8}


def version_tokens(v: str):
    """Numeric and alpha runs of a version string, lowercase, 'v' stripped."""
    return re.findall(r"\d+|[a-z]+", str(v).strip().lstrip("vV").lower())


def version_cmp(a: str, b: str):
    """-1 / 0 / 1, or None when the shapes cannot be ordered confidently.

    Release > its pre-release (1.2.0 > 1.2.0rc1); trailing numeric parts pad
    (1.2 == 1.2.0); recognized markers rank (dev < alpha < beta < rc < final);
    wildcard-ish tokens ('x') are undecidable → None → 'unknown-range'.
    """
    ta, tb = version_tokens(a), version_tokens(b)
    for i in range(max(len(ta), len(tb))):
        x = ta[i] if i < len(ta) else None
        y = tb[i] if i < len(tb) else None
        if x is None and y is None:
            return 0
        if x is None:          # a exhausted
            if y.isdigit():
                continue        # 1.2 == 1.2.0
            return 1           # plain release > the pre-release suffix b carries
        if y is None:          # b exhausted
            if x.isdigit():
                continue
            return -1
        if x.isdigit() and y.isdigit():
            xa, ya = int(x), int(y)
            if xa != ya:
                return -1 if xa < ya else 1
            continue
        if x.isdigit() != y.isdigit():
            alpha = y if not x.isdigit() else x
            if alpha in PRE_RELEASE:
                return 1 if x.isdigit() else -1  # the numeric side is the release
            return None                          # wildcard-ish token — undecidable
        if x in PRE_RELEASE and y in PRE_RELEASE:
            if PRE_RELEASE[x] != PRE_RELEASE[y]:
                return -1 if PRE_RELEASE[x] < PRE_RELEASE[y] else 1
            continue
        if x == y:
            continue
        return None             # unrecognized alpha tokens — undecidable
    return 0


def in_range(version: str, events: list) -> tuple[bool | None, list]:
    """Walk one OSV range's events. Returns (affected, fixed_in_candidates).

    affected is True/False, or None when a needed comparison was undecidable.
    """
    affected = False
    undecidable = False
    fixed_candidates: list[str] = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        if "introduced" in ev:
            c = version_cmp(version, str(ev["introduced"]))
            if c is None:
                undecidable = True
                continue
            if c >= 0:
                affected = True
        elif "fixed" in ev:
            c = version_cmp(version, str(ev["fixed"]))
            if c is None:
                undecidable = True
                continue
            if affected and c < 0:
                fixed_candidates.append(str(ev["fixed"]))
            if c >= 0:
                affected = False
        elif "last_affected" in ev:
            c = version_cmp(version, str(ev["last_affected"]))
            if c is None:
                undecidable = True
                continue
            if affected and c > 0:
                affected = False
    if undecidable:
        return None, fixed_candidates
    return affected, fixed_candidates


def pick_fixed_in(candidates: list[str]):
    """The earliest fix above the used version; None when no fixed event covers it."""
    best = None
    for f in candidates:
        if best is None:
            best = f
            continue
        if version_cmp(f, best) == -1:
            best = f
    return best


# ---------------------------------------------------------------- severity

CVSS_W = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.20},
    "AC": {"L": 0.77, "H": 0.44},
    "PR": {"N": 0.85, "L": None, "H": None},   # scope-dependent
    "UI": {"N": 0.85, "R": 0.62},
    "C": {"H": 0.56, "L": 0.22, "N": 0.0},
    "I": {"H": 0.56, "L": 0.22, "N": 0.0},
    "A": {"H": 0.56, "L": 0.22, "N": 0.0},
}
PR_SCOPE = {"U": {"L": 0.68, "H": 0.50}, "C": {"L": 0.62, "H": 0.27}}


def cvss_base_score(vector: str):
    """CVSS 3.x base score from a vector string, or None."""
    m = re.match(r"CVSS:3[.][01]/(.+)", str(vector).strip())
    if not m:
        return None
    metrics = {}
    for part in m.group(1).split("/"):
        if ":" not in part:
            return None
        k, v = part.split(":", 1)
        metrics[k] = v
    try:
        scope = metrics["S"]
        pr = 0.85 if metrics["PR"] == "N" else PR_SCOPE[scope][metrics["PR"]]
        iss = 1 - ((1 - CVSS_W["C"][metrics["C"]]) * (1 - CVSS_W["I"][metrics["I"]])
                   * (1 - CVSS_W["A"][metrics["A"]]))
        if scope == "U":
            impact = 6.42 * iss
        else:
            impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
        exploit = 8.22 * CVSS_W["AV"][metrics["AV"]] * CVSS_W["AC"][metrics["AC"]] * pr \
            * CVSS_W["UI"][metrics["UI"]]
        if impact <= 0:
            return 0.0
        score = impact + exploit
        if scope == "C":
            score = min(1.08 * impact + exploit, 10.0)
        score = min(score, 10.0)
    except KeyError:
        return None
    # CVSS roundup: ceil to one decimal (with the spec's epsilon)
    return math.ceil(score * 10 - 0.0001) / 10.0


def severity_of(vuln: dict):
    """critical|high|medium|low|unknown for an OSV vuln object."""
    ds = vuln.get("database_specific") or {}
    sev = str(ds.get("severity") or "").strip().lower()
    if sev in SEVERITIES:
        return sev
    best = 0.0
    for s in vuln.get("severity") or []:
        if str((s or {}).get("type", "")).lower().startswith("cvss"):
            score = cvss_base_score((s or {}).get("score") or "")
            if score is not None:
                best = max(best, score)
    if best >= 9.0:
        return "critical"
    if best >= 7.0:
        return "high"
    if best >= 4.0:
        return "medium"
    if best > 0:
        return "low"
    return "unknown"


# ---------------------------------------------------------------- matching

def pkg_matches(entry: dict, name: str, osv_eco: str) -> bool:
    pkg = entry.get("package") or {}
    if str(pkg.get("ecosystem", "")).lower() != osv_eco.lower():
        return False
    theirs = str(pkg.get("name", ""))
    if theirs == name:
        return True
    if osv_eco == "PyPI":  # PEP 503: case-insensitive, - and _ equivalent
        norm = lambda s: re.sub(r"[-_]+", "-", s.strip().lower())
        return norm(theirs) == norm(name)
    return False


def advisories_for(vuln: dict, name: str, osv_eco: str, version: str) -> dict:
    """Range-check one vuln against (name, ecosystem, version)."""
    in_range_hits: list[bool | None] = []
    fixed_in: list[str] = []
    for entry in vuln.get("affected") or []:
        if not pkg_matches(entry, name, osv_eco):
            continue
        rngs = entry.get("ranges") or []
        for rng in rngs:
            if str(rng.get("type", "")) == "GIT":
                continue  # git hashes cannot be matched against a version
            hit, candidates = in_range(version, rng.get("events") or [])
            in_range_hits.append(hit)
            if hit:
                fixed_in += candidates
        # explicit version lists (no ranges, or alongside them): exact membership
        for listed in entry.get("versions") or []:
            c = version_cmp(version, str(listed))
            if c == 0:
                in_range_hits.append(True)
            elif c is None:
                in_range_hits.append(None)
        if not rngs and not entry.get("versions"):
            in_range_hits.append(None)  # claims the package with no checkable range
    if True in in_range_hits:
        verdict, fix = "in-range", pick_fixed_in(fixed_in)
    elif None in in_range_hits:
        verdict, fix = "unknown-range", pick_fixed_in(fixed_in)
    elif in_range_hits:
        verdict, fix = "not-in-range", None
    else:
        verdict, fix = "unknown-range", None  # no matching package entry at all
    return {"verdict": verdict, "fixedIn": fix}


def advisory_row(vuln: dict, name: str, osv_eco: str, version: str) -> dict:
    match = advisories_for(vuln, name, osv_eco, version)
    return {
        "id": vuln.get("id"),
        "aliases": vuln.get("aliases") or [],
        "severity": severity_of(vuln),
        "summary": vuln.get("summary") or vuln.get("details", "")[:200],
        "fixedIn": match["fixedIn"],
        "source": "osv",
        "rangeCheck": match["verdict"],
        "url": f"https://osv.dev/vulnerability/{vuln.get('id')}",
    }


# ---------------------------------------------------------------- lookups

def query_osv(queries: list[dict], endpoint: str, timeout: float, batch: int):
    """[(name, eco, version, query)] → {key: [vuln objects]}, with error strings."""
    out: dict[tuple, list] = {}
    errors: list[str] = []
    for i in range(0, len(queries), batch):
        chunk = queries[i:i + batch]
        body = json.dumps({"queries": chunk}).encode("utf-8")
        req = urllib.request.Request(f"{endpoint.rstrip('/')}/querybatch", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
            errors.append(f"querybatch {i // batch + 1}: {e}")
            continue
        results = data.get("results") or []
        if len(results) < len(chunk):
            errors.append(f"querybatch {i // batch + 1}: short response "
                          f"({len(results)} of {len(chunk)})")
            continue
        for q, r in zip(chunk, results):
            key = (q["package"]["name"], q["package"]["ecosystem"], q.get("version"))
            out[key] = r.get("vulns") or []
    return out, errors


def fetch_vuln(vuln_id: str, endpoint: str, timeout: float):
    url = f"{endpoint.rstrip('/')}/vulns/{urllib.parse.quote(vuln_id)}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
        return None, str(e)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("deps", nargs="?", default="audit-report/deps-data.json",
                    help="path to deps-data.json (default: audit-report/deps-data.json)")
    ap.add_argument("--out", default="audit-report/osv-data.json",
                    help="output path (default: audit-report/osv-data.json)")
    ap.add_argument("--endpoint", default="https://api.osv.dev/v1",
                    help="OSV API base URL")
    ap.add_argument("--replay", default=None,
                    help="offline mode: canned responses JSON keyed "
                         '"name@ecosystem@version" → [vuln objects]')
    ap.add_argument("--timeout", type=float, default=20.0, help="per-request timeout seconds")
    ap.add_argument("--batch", type=int, default=100, help="queries per batch POST")
    ap.add_argument("--json", action="store_true", help="print the raw result JSON")
    args = ap.parse_args()

    deps_path = Path(args.deps)
    if not deps_path.is_file():
        fail(f"deps data not found: {deps_path} — write deps-data.json first "
             "(the inventory precedes advisory lookups)")
    try:
        deps = json.loads(deps_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{deps_path} is not valid JSON: {e}")
    entries = deps.get("dependencies") if isinstance(deps, dict) else None
    if not isinstance(entries, list):
        fail(f"{deps_path} has no dependencies array — is this deps-data.json?")

    queries: list[dict] = []
    plan: list[dict] = []  # dependency rows in deps-data order
    notes: list[str] = []
    for d in entries:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name") or "")
        eco = str(d.get("ecosystem") or "")
        used = d.get("used") or {}
        version = used.get("version") if isinstance(used, dict) else None
        row = {"name": name, "ecosystem": eco, "version": version, "query": False,
               "reason": None}
        plan.append(row)
        if not version:
            row["reason"] = "unresolved version (manifest-range) — cannot range-check"
            continue
        osv_eco = OSV_ECOSYSTEM.get(eco)
        if osv_eco is None:
            row["reason"] = f"ecosystem {eco!r} not queryable on OSV"
            continue
        row["query"] = True
        queries.append({"package": {"name": name, "ecosystem": osv_eco}, "version": version})

    unavailable_reason = None
    raw: dict[tuple, list] = {}
    fetch_errors: list[str] = []

    if args.replay:
        replay_path = Path(args.replay)
        if not replay_path.is_file():
            fail(f"replay file not found: {replay_path}")
        canned = json.loads(replay_path.read_text(encoding="utf-8"))
        for q in queries:
            key = f"{q['package']['name']}@{q['package']['ecosystem']}@{q['version']}"
            raw[(q["package"]["name"], q["package"]["ecosystem"], q["version"])] = \
                canned.get(key) or []
    else:
        if not queries:
            notes.append("nothing to query — no resolved versions in OSV-known ecosystems")
        raw, batch_errors = query_osv(queries, args.endpoint, args.timeout, args.batch)
        fetch_errors += batch_errors
        if queries and not raw:
            unavailable_reason = "; ".join(batch_errors) or "no responses"

    # hydrate vuln ids → full objects (shared across dependencies)
    vuln_cache: dict[str, dict] = {}
    vuln_errors: dict[str, str] = {}
    for key, vulns in raw.items():
        for v in vulns:
            vid = v.get("id")
            if vid and vid not in vuln_cache and vid not in vuln_errors:
                if args.replay:
                    vuln_cache[vid] = v  # replay entries are already full objects
                else:
                    full, err = fetch_vuln(vid, args.endpoint, args.timeout)
                    if err:
                        vuln_errors[vid] = err
                        fetch_errors.append(f"vuln {vid}: {err}")
                    else:
                        vuln_cache[vid] = full

    results: list[dict] = []
    for row in plan:
        entry: dict = {"name": row["name"], "ecosystem": row["ecosystem"],
                       "version": row["version"]}
        if not row["query"]:
            entry["advisories"] = []
            entry["notInRange"] = []
            entry["skipped"] = row["reason"]
            results.append(entry)
            continue
        key = (row["name"], OSV_ECOSYSTEM[row["ecosystem"]], row["version"])
        if key not in raw:
            entry["advisories"] = []
            entry["notInRange"] = []
            entry["error"] = "query failed — treat as unchecked"
            results.append(entry)
            continue
        advisories: list[dict] = []
        not_in_range: list[str] = []
        for v in raw[key]:
            vid = (v or {}).get("id")
            vuln = vuln_cache.get(vid) or v
            if not isinstance(vuln, dict) or not vid:
                continue
            adv = advisory_row(vuln, key[0], key[1], key[2])
            if adv["rangeCheck"] in ("in-range", "unknown-range"):
                advisories.append(adv)
            else:
                not_in_range.append(adv["id"])
        entry["advisories"] = advisories
        entry["notInRange"] = not_in_range
        results.append(entry)

    if unavailable_reason:
        notes.append(f"OSV lookup unavailable ({unavailable_reason}) — set "
                     "vulnCheck: \"unavailable\" in deps-data.json unless you verify "
                     "advisories another way; the vulnerability score then reports "
                     "not evaluated instead of lying with a clean score")
    if fetch_errors and not unavailable_reason:
        notes.append("partial lookup errors: " + "; ".join(sorted(set(fetch_errors))[:5]))

    total_adv = sum(len(r.get("advisories") or []) for r in results)
    out = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(deps_path),
        "mode": "replay" if args.replay else "live",
        "endpoint": args.endpoint if not args.replay else None,
        "vulnCheck": "unavailable" if unavailable_reason else "checked",
        "queried": len(queries),
        "skippedUnresolved": sum(1 for r in plan if r["version"] is None),
        "skippedEcosystem": sum(1 for r in plan
                                 if r["version"] is not None and not r["query"]),
        "advisoryCount": total_adv,
        "results": results,
        "notes": notes,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(f"osv advisory check: {out['vulnCheck']}  ({len(queries)} queried, "
              f"{total_adv} in-range advisories)")
        for r in results:
            if r.get("skipped"):
                print(f"  {r['name']} {r['version'] or '?'}: skipped — {r['skipped']}")
                continue
            adv = ", ".join(f"{a['id']}({a['severity']})" for a in r.get("advisories") or []) or "none"
            extra = f" · excluded: {', '.join(r['notInRange'])}" if r.get("notInRange") else ""
            print(f"  {r['name']} {r['version']}: {adv}{extra}")
        for n in notes:
            print(f"  note: {n}")
        print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
