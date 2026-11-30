#!/usr/bin/env python3
"""Deterministic registry lookup for the dependency audit.

Usage:
    python3 check_registry.py [DEPS_JSON] [--out PATH] [--replay FILE]
                               [--timeout SEC] [--json]

Defaults:
    DEPS_JSON    audit-report/deps-data.json
    --out        audit-report/registry-data.json
    --replay     (none) — offline mode: canned registry answers from a JSON
                 file keyed "name@ecosystem" → normalized answer. For tests.

"Latest version" and "license" are facts an LLM can mistype and a wrong
`latest` makes every freshness call lie (stale looks current, current looks
stale). This script anchors them the same way check_advisories.py anchors
CVE data: it queries the package registries directly (read-only HTTPS, no
install — allowed in static mode) and records what they answered.

For every dependency in a known ecosystem it resolves:

    registry.latest / released     what the registry says is current
    registry.license (+source)     what the registry metadata says (SPDX when
                                   derivable, raw value otherwise)
    resolvedRange                  for manifest-range entries (version null):
                                   the highest registry version satisfying
                                   the recorded range (pip/npm constraint
                                   subset), when it is recorded under
                                   used.range and decidable
    agreement.latest / license     whether the agent's own recorded values
                                   match the registry — a mismatch means the
                                   agent fixes its data or justifies it in
                                   notes; the registry answer is the anchor

When the network is unavailable the script writes registryCheck:
"unavailable" and exits 0 — the agent falls back to its own lookups and
must say so; the freshness score then leans on unverified data (recorded,
never hidden). Exit 0 whenever output was written; 1 on input errors.
Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import check_advisories as ca  # version_cmp lives there — one comparison, everywhere

SCHEMA = "software-audit/registry-data@1"

# deps-data ecosystem → registry fetcher
KNOWN_ECOSYSTEMS = ("pip", "npm", "cargo", "gem", "go")


def fail(msg: str) -> None:
    print(f"check_registry: {msg}", file=sys.stderr)
    sys.exit(1)


def fetch_json(url: str, timeout: float):
    """GET a URL → (parsed json, None) or (None, error string)."""
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                   "User-Agent": "software-audit/1"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
        return None, str(e)


def _pip_license(info: dict):
    lic = str(info.get("license") or "").strip()
    if lic and len(lic) < 100:
        return lic, "metadata"
    for c in info.get("classifiers") or []:
        if str(c).startswith("License ::"):
            return str(c), "classifier"
    return None, None


def lookup_pip(name: str, timeout: float, base: str):
    doc, err = fetch_json(f"{base.rstrip('/')}/pypi/{urllib.parse.quote(name)}/json", timeout)
    if err:
        return None, err
    info = doc.get("info") or {}
    latest = info.get("version")
    released = None
    files = (doc.get("releases") or {}).get(str(latest)) or []
    if files:
        released = files[0].get("upload_time")
    license_value, license_source = _pip_license(info)
    versions = {}
    for v, fl in (doc.get("releases") or {}).items():
        versions[v] = (fl[0].get("upload_time") if fl else None)
    return {"latest": str(latest) if latest else None, "released": released,
            "license": license_value, "licenseRaw": license_value,
            "licenseSource": license_source, "versions": versions}, None


def lookup_npm(name: str, timeout: float, base: str):
    doc, err = fetch_json(f"{base.rstrip('/')}/{urllib.parse.quote(name)}", timeout)
    if err:
        return None, err
    latest = (doc.get("dist-tags") or {}).get("latest")
    versions = doc.get("versions") or {}
    vinfo = versions.get(str(latest)) or {}
    lic = vinfo.get("license")
    if isinstance(lic, dict):
        lic = lic.get("type") or lic.get("url")
    released = (doc.get("time") or {}).get(str(latest))
    return {"latest": str(latest) if latest else None, "released": released,
            "license": lic, "licenseRaw": lic, "licenseSource": "metadata" if lic else None,
            "versions": {v: None for v in versions}}, None


def lookup_cargo(name: str, timeout: float, base: str):
    doc, err = fetch_json(f"{base.rstrip('/')}/api/v1/crates/{urllib.parse.quote(name)}", timeout)
    if err:
        return None, err
    crate = doc.get("crate") or {}
    latest = crate.get("max_stable_version") or crate.get("max_version")
    versions = {}
    lic = None
    created = None
    for v in doc.get("versions") or []:
        versions[v.get("num")] = v.get("created_at")
        if str(v.get("num")) == str(latest):
            lic = v.get("license")
            created = v.get("created_at")
    return {"latest": str(latest) if latest else None, "released": created,
            "license": lic, "licenseRaw": lic,
            "licenseSource": "metadata" if lic else None, "versions": versions}, None


def lookup_gem(name: str, timeout: float, base: str):
    doc, err = fetch_json(
        f"{base.rstrip('/')}/api/v1/gems/{urllib.parse.quote(name)}.json", timeout)
    if err:
        return None, err
    lic = doc.get("license")
    return {"latest": doc.get("version"), "released": doc.get("version_created_at"),
            "license": lic, "licenseRaw": lic,
            "licenseSource": "metadata" if lic else None,
            "versions": {doc.get("version"): doc.get("version_created_at")}}, None


def lookup_go(name: str, timeout: float, base: str):
    # golang.org/x/mod/module escaping: each uppercase letter → "!" + lowercase
    module = "".join("!" + ch.lower() if ch.isupper() else ch for ch in name)
    doc, err = fetch_json(
        f"{base.rstrip('/')}/{urllib.parse.quote(module, safe='/!.')}/@latest",
        timeout)
    if err:
        return None, err
    return {"latest": doc.get("Version"), "released": doc.get("Time"),
            "license": None, "licenseRaw": None, "licenseSource": None,
            "versions": {}}, None


DEFAULT_ENDPOINTS = {
    "pip": "https://pypi.org",
    "npm": "https://registry.npmjs.org",
    "cargo": "https://crates.io",
    "gem": "https://rubygems.org",
    "go": "https://proxy.golang.org",
}


# ------------------------------------------------------------ range resolution

def parse_constraints(range_str: str, ecosystem: str):
    """A modest, honest constraint parser. Returns [(op, version)] or None
    when the range uses syntax it does not understand."""
    range_str = str(range_str or "").strip()
    if not range_str:
        return None
    parts = [p.strip() for p in re.split(r"[,\s]+", range_str) if p.strip()]
    if not parts or any("||" in range_str or "*" in p or p.lower() == "x"
                        for p in parts):
        if parts == ["*"]:
            return []  # anything goes
        return None
    out = []
    for p in parts:
        m = re.match(r"^(~=|==|!=|>=|<=|>|<|=|\^|~)?\s*v?([0-9][0-9A-Za-z.\-+*]*)$", p)
        if not m:
            return None
        op, ver = m.group(1) or ("==" if ecosystem == "npm" else "=="), m.group(2)
        if "*" in ver:
            return None
        if op in ("^", "~"):
            toks = re.findall(r"\d+", ver)
            if not toks:
                return None
            out.append((">=", ver))
            if op == "^":
                major = int(toks[0])
                if major > 0:                       # ^1.2.3 → >=1.2.3 <2.0.0
                    out.append(("<", f"{major + 1}.0.0"))
                elif len(toks) >= 2 and int(toks[1]) > 0:   # ^0.2.3 → <0.3.0
                    out.append(("<", f"0.{int(toks[1]) + 1}.0"))
                elif len(toks) >= 3 and int(toks[2]) > 0:   # ^0.0.3 → <0.0.4
                    out.append(("<", f"0.0.{int(toks[2]) + 1}"))
                else:
                    return None                     # ^0 / ^0.0 — pin exactly instead
            else:                                   # ~1.2.3 → >=1.2.3 <1.3.0
                if len(toks) >= 2:
                    out.append(("<", f"{toks[0]}.{int(toks[1]) + 1}.0"))
                else:
                    out.append(("<", f"{int(toks[0]) + 1}"))
        elif op == "~=":  # PEP 440 compatible release: ~=2.2.3 → >=2.2.3, <2.3
            toks = re.findall(r"\d+", ver)
            if len(toks) < 2:
                return None
            out.append((">=", ver))
            out.append(("<", f"{toks[0]}.{int(toks[1]) + 1}"))
        else:
            out.append((op, ver))
    return out


def satisfies(version: str, constraints: list) -> bool | None:
    """True/False, or None when a comparison was undecidable."""
    for op, bound in constraints:
        c = ca.version_cmp(version, bound)
        if c is None:
            return None
        if op == "==" and c != 0:
            return False
        if op == "!=" and c == 0:
            return False
        if op == ">=" and not c >= 0:
            return False
        if op == "<=" and not c <= 0:
            return False
        if op == ">" and not c > 0:
            return False
        if op == "<" and not c < 0:
            return False
    return True


def resolve_range(answer: dict, range_str: str, ecosystem: str):
    """Highest registry version satisfying the recorded range, or
    (None, reason) when it cannot be decided."""
    constraints = parse_constraints(range_str, ecosystem)
    if constraints is None:
        return None, "unparseable constraint — resolve by hand"
    if not answer.get("versions"):
        return None, "registry answer carries no version list — resolve by hand"
    best = None
    undecidable = False
    for v in answer["versions"]:
        s = satisfies(v, constraints)
        if s is None:
            undecidable = True
            continue
        if not s:
            continue
        if best is None:
            best = v
            continue
        c = ca.version_cmp(v, best)
        if c == 1:
            best = v
        elif c is None:
            undecidable = True
    if best is None:
        return None, "no registry version satisfies the recorded range"
    if undecidable:
        return best, "some candidate versions were undecidable — verify by hand"
    return best, None


# ---------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("deps", nargs="?", default="audit-report/deps-data.json",
                    help="path to deps-data.json (default: audit-report/deps-data.json)")
    ap.add_argument("--out", default="audit-report/registry-data.json",
                    help="output path (default: audit-report/registry-data.json)")
    ap.add_argument("--replay", default=None,
                    help="offline mode: canned registry answers keyed "
                         '"name@ecosystem" → normalized answer object')
    ap.add_argument("--timeout", type=float, default=20.0,
                    help="per-request timeout seconds")
    for eco, url in DEFAULT_ENDPOINTS.items():
        ap.add_argument(f"--{eco}-url", default=url, dest=eco,
                        help=f"{eco} registry base URL (default: {url}) — "
                             "override for a self-hosted mirror")
    ap.add_argument("--json", action="store_true", help="print the raw result JSON")
    args = ap.parse_args()

    deps_path = Path(args.deps)
    if not deps_path.is_file():
        fail(f"deps data not found: {deps_path} — write deps-data.json first "
             "(the inventory precedes registry lookups)")
    try:
        deps = json.loads(deps_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{deps_path} is not valid JSON: {e}")
    entries = deps.get("dependencies") if isinstance(deps, dict) else None
    if not isinstance(entries, list):
        fail(f"{deps_path} has no dependencies array — is this deps-data.json?")

    replay = None
    if args.replay:
        rp = Path(args.replay)
        if not rp.is_file():
            fail(f"replay file not found: {rp}")
        replay = json.loads(rp.read_text(encoding="utf-8"))

    notes: list[str] = []
    results: list[dict] = []
    network_failures = 0
    queried = 0

    for d in entries:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name") or "")
        eco = str(d.get("ecosystem") or "")
        used = d.get("used") if isinstance(d.get("used"), dict) else {}
        agent_latest = None
        if isinstance(d.get("latest"), dict):
            agent_latest = d["latest"].get("version")
        agent_spdx = None
        if isinstance(d.get("license"), dict):
            agent_spdx = d["license"].get("spdx")

        row = {
            "name": name, "ecosystem": eco, "queried": False,
            "registry": None, "agentRecorded": {"latest": agent_latest, "spdx": agent_spdx},
            "agreement": {"latest": None, "license": None},
            "resolvedRange": None, "resolvedRangeNote": None,
            "skipped": None, "error": None,
        }
        results.append(row)

        if not name:
            row["skipped"] = "no dependency name"
            continue
        if eco not in KNOWN_ECOSYSTEMS:
            row["skipped"] = f"ecosystem {eco!r} has no registry fetcher"
            continue

        if replay is not None:
            key = f"{name}@{eco}"
            if key not in replay:
                fail(f"replay file lacks an answer for {key!r}")
            answer = replay[key]
            err = None
        else:
            queried += 1
            fetcher = {e: globals()[f"lookup_{e}"] for e in KNOWN_ECOSYSTEMS}[eco]
            answer, err = fetcher(name, args.timeout, getattr(args, eco))
        if err:
            row["error"] = err
            if replay is None and not re.match(r"^HTTP [45]", err):
                network_failures += 1
            continue
        row["queried"] = True
        row["registry"] = answer

        reg_latest = answer.get("latest")
        if agent_latest is not None and reg_latest is not None:
            cmpv = ca.version_cmp(str(agent_latest), str(reg_latest))
            row["agreement"]["latest"] = None if cmpv is None else cmpv == 0
        if agent_spdx is not None and answer.get("license") is not None:
            row["agreement"]["license"] = \
                str(agent_spdx).strip().lower() == str(answer["license"]).strip().lower()

        # manifest-range entries: try to resolve the range against the registry
        if used.get("resolution") == "manifest-range" and used.get("version") is None:
            rng = used.get("range")
            if not rng:
                row["resolvedRangeNote"] = (
                    "manifest-range entry does not record used.range — record the "
                    "constraint in deps-data.json so it can be resolved")
            else:
                resolved, why = resolve_range(answer, str(rng), eco)
                row["resolvedRange"] = resolved
                row["resolvedRangeNote"] = why

    unavailable = replay is None and queried > 0 and network_failures == queried
    if unavailable:
        notes.append("registry lookup unavailable (network) — set a note in "
                     "deps-data.json and lean on your own verified lookups; say so "
                     "in the evidence, never present unverified data as checked")
    if replay is None and 0 < network_failures < queried:
        notes.append(f"{network_failures} of {queried} registry queries failed — "
                     "those entries are unchecked, not clean")

    disagreements = [r for r in results
                     if r["agreement"]["latest"] is False or r["agreement"]["license"] is False]
    if disagreements:
        for r in disagreements:
            why = []
            if r["agreement"]["latest"] is False:
                why.append(f"latest: agent recorded {r['agentRecorded']['latest']!r}, "
                           f"registry says {r['registry']['latest']!r}")
            if r["agreement"]["license"] is False:
                why.append(f"license: agent recorded {r['agentRecorded']['spdx']!r}, "
                           f"registry says {r['registry'].get('licenseRaw')!r}")
            notes.append(f"{r['name']}: registry disagreement ({'; '.join(why)}) — "
                         "fix deps-data.json or justify in notes with evidence; a "
                         "registry can lag, but the disagreement is on the record")

    out = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(deps_path),
        "mode": "replay" if replay is not None else "live",
        "registryCheck": "unavailable" if unavailable else "checked",
        "queried": queried,
        "results": results,
        "notes": notes,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")

    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return

    agree = sum(1 for r in results if r["agreement"]["latest"] is True)
    disagree = len(disagreements)
    print(f"registry check: {out['registryCheck']}  ({queried} queried live, "
          f"{agree} latest agree, {disagree} disagreement(s))")
    for r in results:
        if r.get("skipped"):
            print(f"  {r['name']} [{r['ecosystem']}]: skipped — {r['skipped']}")
        elif r.get("error"):
            print(f"  {r['name']} [{r['ecosystem']}]: error — {r['error']}")
        else:
            reg = r["registry"]
            extra = []
            if r["resolvedRange"]:
                extra.append(f"range → {r['resolvedRange']}")
            if r["agreement"]["latest"] is False:
                extra.append(f"agent latest {r['agentRecorded']['latest']} != registry {reg['latest']}")
            if r["agreement"]["license"] is False:
                extra.append(f"agent license {r['agentRecorded']['spdx']} != registry {reg.get('license')}")
            suffix = (" — " + "; ".join(extra)) if extra else ""
            print(f"  {r['name']} [{r['ecosystem']}]: latest {reg['latest']}"
                  f" (license {reg.get('license') or '?'}){suffix}")
    for n in notes:
        print(f"  note: {n}")
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
