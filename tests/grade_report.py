#!/usr/bin/env python3
"""Grade a finished audit's report-data.json against the fixture ground truth.

Usage:
    python3 tests/grade_report.py <report-data.json>
        [--ground-truth tests/expected-findings.json]
        [--min-recall FLOAT]        # override the core recall gate (default: from the truth file)
        [--json PATH]               # also write the full result as JSON
        [--strict-severity]         # treat caught-with-wrong-severity as a miss

The ground truth lists every issue deliberately planted in tests/fixture.
A finding matches a seed when its combined text (title, evidence, impact,
recommendation, mode note — plus falseNegatives entries) contains one of the
seed's `paths` (literal, case-insensitive) AND one of its `tokens` (regex,
case-insensitive). Recall is reported per tier; the exit gate uses the
`core` tier only.

Exit codes: 0 = gate passed, 1 = recall below the gate, 2 = input error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

NOT_COUNTED = "not-counted"


def fail(msg: str) -> None:
    print(f"grade_report: {msg}", file=sys.stderr)
    sys.exit(2)


def load_json(path: Path):
    if not path.is_file():
        fail(f"file not found: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{path} is not valid JSON: {e}")


def finding_text(f: dict) -> str:
    """All finding fields an auditor might mention a seed in."""
    parts = [
        f.get("id"), f.get("title"), f.get("severity"), f.get("category"),
        f.get("evidence"), f.get("impact"), f.get("recommendation"),
        f.get("modeNote"), f.get("adjudicationNote"),
    ]
    return " \n ".join(str(p) for p in parts if p)


def fn_text(fn: dict) -> str:
    parts = [fn.get("id"), fn.get("title"), fn.get("severity"),
             fn.get("evidence"), fn.get("disposition")]
    return " \n ".join(str(p) for p in parts if p)


def matches_seed(text: str, seed: dict) -> bool:
    m = seed.get("match") or {}
    paths = m.get("paths") or []
    tokens = m.get("tokens") or []
    low = text.lower()
    if paths and not any(p.lower() in low for p in paths):
        return False
    if tokens and not any(re.search(t, low) for t in tokens):
        return False
    return bool(paths and tokens)


def grade(data: dict, truth: dict, strict_severity: bool = False) -> dict:
    """Match report findings against the ground-truth seeds. Returns a result dict."""
    findings = [f for f in (data.get("findings") or []) if isinstance(f, dict)]
    fns = [f for f in (data.get("falseNegatives") or []) if isinstance(f, dict)]

    candidates: list[tuple[str, str, str]] = []  # (text, severity, provenance)
    for f in findings:
        kept = (f.get("adjudication") or "confirmed") != "rejected"
        provenance = "finding" if kept else "finding (rejected)"
        candidates.append((finding_text(f), str(f.get("severity") or ""), provenance))
    for fn in fns:
        candidates.append((fn_text(fn), str(fn.get("severity") or ""), "false negative"))

    seeds = truth.get("seeds") or []
    results = []
    matched_candidate_idx: set[int] = set()

    for seed in seeds:
        hits = []
        for i, (text, severity, provenance) in enumerate(candidates):
            if matches_seed(text, seed):
                hits.append((i, severity, provenance))
                matched_candidate_idx.add(i)
        sid = seed.get("id")
        expected = [s.lower() for s in (seed.get("expectedSeverity") or [])]
        if not hits:
            status = "missed"
        else:
            kept_hits = [h for h in hits if "rejected" not in h[2]]
            pool = kept_hits if kept_hits else hits
            severities = {s.lower() for _i, s, _p in pool}
            sev_ok = not expected or severities & set(expected)
            if not kept_hits:
                status = "caught-rejected"       # found, but adjudication dropped it
            elif not sev_ok and strict_severity:
                status = "missed"                 # strict: wrong severity = miss
            elif not sev_ok:
                status = "caught-severity-off"   # found, but rated outside the expected band
            else:
                status = "caught"
        results.append({
            "id": sid,
            "tier": seed.get("tier") or "core",
            "category": seed.get("category"),
            "title": seed.get("title"),
            "expectedSeverity": seed.get("expectedSeverity") or [],
            "status": status,
            "matchedBy": [f"#{i + 1} ({p})" for i, _s, p in hits[:4]],
            "where": seed.get("where"),
        })

    def recall(tier: str) -> float | None:
        pool = [r for r in results if r["tier"] == tier]
        if not pool:
            return None
        caught = sum(1 for r in pool if r["status"].startswith("caught")
                     and r["status"] != "caught-rejected")
        return caught / len(pool)

    per_category: dict[str, list] = {}
    for r in results:
        per_category.setdefault(r["category"] or "other", []).append(r)

    unmatched = []
    for i, f in enumerate(findings):
        if i not in matched_candidate_idx:
            unmatched.append({
                "id": f.get("id"),
                "title": f.get("title"),
                "severity": f.get("severity"),
                "category": f.get("category"),
                "note": "matched no ground-truth seed — review by hand (may be a real issue "
                        "the fixture plants unintentionally, or a false positive)",
            })

    return {
        "target": (data.get("meta") or {}).get("target"),
        "mode": (data.get("meta") or {}).get("mode"),
        "seeds": results,
        "recall": {"core": recall("core"), "stretch": recall("stretch")},
        "perCategory": {
            c: {"caught": sum(1 for r in rs if r["status"].startswith("caught")
                              and r["status"] != "caught-rejected"),
                "total": len(rs)}
            for c, rs in sorted(per_category.items())
        },
        "unmatchedFindings": unmatched,
        "counts": {
            "findings": len(findings),
            "falseNegatives": len(fns),
            "seeds": len(results),
            "caught": sum(1 for r in results if r["status"].startswith("caught")
                          and r["status"] != "caught-rejected"),
            "caughtSeverityOff": sum(1 for r in results if r["status"] == "caught-severity-off"),
            "caughtRejected": sum(1 for r in results if r["status"] == "caught-rejected"),
            "missed": sum(1 for r in results if r["status"] == "missed"),
        },
    }


# ------------------------------------------------------------------ reporting

STATUS_ICON = {
    "caught": "✓", "caught-severity-off": "≈", "caught-rejected": "!",
    "missed": "✗",
}


def print_report(res: dict) -> None:
    c = res["counts"]
    print(f"Graded audit of: {res['target']} (mode: {res['mode'] or '?'})")
    print()
    for tier in ("core", "stretch"):
        r = res["recall"][tier]
        if r is None:
            continue
        print(f"{tier} recall: {r:.0%}")
    print()
    hdr = f"{'':3} {'id':9} {'status':22} {'sev (expected)':28} title"
    print(hdr)
    print("-" * len(hdr))
    for s in res["seeds"]:
        icon = STATUS_ICON.get(s["status"], "?")
        expected = "/".join(s["expectedSeverity"]) or "any"
        print(f"{icon:3} {s['id']:9} {s['status']:22} "
              f"{'/' .join(s['expectedSeverity']) or 'any':28} {s['title'][:60]}")
    print()
    print(f"caught {c['caught']} of {c['seeds']} seeds"
          f" ({c['caughtSeverityOff']} with off-band severity,"
          f" {c['caughtRejected']} only via rejected findings, {c['missed']} missed)")
    print()
    if res["perCategory"]:
        print("Per category:")
        for cat, v in res["perCategory"].items():
            print(f"  {cat:18} {v['caught']}/{v['total']}")
        print()
    if res["unmatchedFindings"]:
        print(f"{len(res['unmatchedFindings'])} finding(s) matched no seed (review by hand):")
        for u in res["unmatchedFindings"][:10]:
            print(f"  - {u['id']} ({u['severity']}): {str(u['title'])[:70]}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report", help="path to the finished audit's report-data.json")
    here = Path(__file__).resolve().parent
    ap.add_argument("--ground-truth", default=str(here / "expected-findings.json"),
                    help="ground truth JSON (default: tests/expected-findings.json)")
    ap.add_argument("--min-recall", type=float, default=None,
                    help="core-recall gate (default: minCoreRecall from the truth file)")
    ap.add_argument("--json", default=None, help="also write the full result as JSON here")
    ap.add_argument("--strict-severity", action="store_true",
                    help="count caught-with-wrong-severity as a miss")
    args = ap.parse_args()

    data = load_json(Path(args.report))
    if not isinstance(data.get("findings"), list):
        fail(f"{args.report} has no findings array — is this report-data.json?")
    truth = load_json(Path(args.ground_truth))

    res = grade(data, truth, strict_severity=args.strict_severity)
    print_report(res)

    if args.json:
        Path(args.json).write_text(
            json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nwrote {args.json}")

    gate = args.min_recall
    if gate is None:
        gate = float(truth.get("minCoreRecall", 0.75))
    core = res["recall"]["core"]
    if core is None or core < gate:
        print(f"\nFAIL: core recall {core:.0%} below the gate {gate:.0%}")
        sys.exit(1)
    print(f"\nPASS: core recall {core:.0%} meets the gate {gate:.0%}")


if __name__ == "__main__":
    main()
