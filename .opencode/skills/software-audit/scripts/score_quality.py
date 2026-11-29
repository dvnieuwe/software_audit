#!/usr/bin/env python3
"""Score the quality audit: documentation, doc-code match, completeness,
code quality, patterns, test coverage, AI readiness, build & run
instructions, CI/CD automation, security, performance, architecture,
accessibility, compliance & privacy, and observability.

Usage:
    python3 score_quality.py [AUDIT_DIR]

Defaults:
    AUDIT_DIR     audit-report

Reads (each optional — a missing file scores its dimensions *not evaluated*):
    <dir>/stats.json        quantitative baseline (doc-to-code, test-to-code)
    <dir>/docs-data.json    documentation agent data
    <dir>/quality-data.json code-quality agent data (incl. analyze_code.py metrics)
    <dir>/tests-data.json   test-coverage agent data
    <dir>/ai-data.json      AI-readiness agent data
    <dir>/build-data.json   sandbox build & run data (build-run-auditor; sandbox mode only)
    <dir>/cicd-data.json    CI/CD & deployment automation data (cicd-auditor)
    <dir>/security-data.json security posture data (security-auditor)
    <dir>/perf-data.json    performance data (performance-auditor)
    <dir>/arch-data.json    architecture data (architecture-auditor)
    <dir>/a11y-data.json    accessibility data (accessibility-auditor; no UI → not evaluated)
    <dir>/compliance-data.json privacy & regulatory compliance data (compliance-auditor)
    <dir>/ops-data.json     observability & ops-readiness data (observability-auditor)

Writes:
    <dir>/quality-scores.json — fifteen dimensions, 0-10 (10 = best), plus an
    overall score. Same labels as the dependency scores: good (>= 8.5),
    ok (>= 7), attention (>= 5), poor (< 5), not evaluated.

All formulas are documented in references/quality.md — keep script and doc in
sync. Deterministic: same inputs, same scores; reviewers re-derive by
re-running. Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_OUT = "software-audit/quality-scores@1"
NOT_EVALUATED = "not evaluated"
LABELS: list[tuple[float, str]] = [(8.5, "good"), (7.0, "ok"), (5.0, "attention"), (0.0, "poor")]

PENALTY_ANTI = {"major": 2.0, "moderate": 1.0, "minor": 0.4}
PENALTY_MISSING = {"major": 1.0, "moderate": 0.5, "minor": 0.2}

# build & run instruction deviations (sandbox mode)
BUILD_PENALTY = {
    "broken-instruction": 2.0,     # documented step errors as written
    "missing-prerequisite": 1.5,  # undocumented runtime / toolchain needed
    "missing-step": 1.5,          # needed step absent from the docs
    "extra-install": 1.0,          # undocumented package needed
    "invented-step": 1.0,          # undocumented workaround figured out
    "ambiguity": 0.4,              # unclear instruction, had to interpret
}

# shared issue deductions for posture+issues dimensions
# (security-auditor, performance-auditor, architecture-auditor, accessibility-auditor,
#  compliance-auditor, observability-auditor)
ISSUE_PENALTY = {
    "critical": 3.0,   # exploitable secret / auth bypass / unusable core flow
    "high": 1.5,      # injection surface, hot-path issue, focus trap
    "medium": 0.7,    # risky config, god module, systematic label failures
    "low": 0.3,       # defense-in-depth / hardening gaps
}


def fail(msg: str) -> None:
    print(f"score_quality: {msg}", file=sys.stderr)
    sys.exit(1)


def load_json(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{path} is not valid JSON: {e}")


def dig(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def label_for(score):
    if score is None:
        return NOT_EVALUATED
    for threshold, name in LABELS:
        if score >= threshold:
            return name
    return "poor"


def round1(x):
    return None if x is None else round(x, 1)


def weighted(parts):
    """[(weight, value)] — None values drop out and the rest reweight."""
    vals = [(w, v) for w, v in parts if v is not None]
    if not vals:
        return None
    return sum(w * v for w, v in vals) / sum(w for w, v in vals)


def not_eval(detail: str) -> dict:
    return {"score": None, "label": NOT_EVALUATED, "detail": detail}


def names_of(items, limit=3):
    out = []
    for it in items:
        if isinstance(it, dict) and it.get("name"):
            out.append(str(it["name"]))
    return ", ".join(out[:limit])


# --- point tables -------------------------------------------------------------

def doc_ratio_points(r):
    if r is None:
        return None
    if r >= 0.25:
        return 10.0
    if r >= 0.10:
        return 7.0
    if r >= 0.03:
        return 4.0
    if r > 0:
        return 2.0
    return 0.0


def test_ratio_points(r):
    if r is None:
        return None
    if r >= 0.5:
        return 8.0
    if r >= 0.25:
        return 6.0
    if r >= 0.10:
        return 4.0
    if r > 0:
        return 2.0
    return 0.0


def fn_points(ratio):
    if ratio is None:
        return None
    if ratio <= 0:
        return 10.0
    if ratio <= 0.05:
        return 8.0
    if ratio <= 0.15:
        return 6.0
    if ratio <= 0.30:
        return 4.0
    return 2.0


def dup_points(ratio):
    if ratio is None:
        return None
    if ratio <= 0.01:
        return 10.0
    if ratio <= 0.03:
        return 8.0
    if ratio <= 0.07:
        return 6.0
    if ratio <= 0.12:
        return 4.0
    return 2.0


# --- dimensions ----------------------------------------------------------------

def dim_documentation(docs, stats) -> dict:
    if not isinstance(docs, dict):
        return not_eval("no documentation data (documentation-auditor did not run)")
    functional = num(dig(docs, "functional", "rating"))
    technical = num(dig(docs, "technical", "rating"))
    if functional is None and technical is None:
        return not_eval("no documentation ratings in docs-data.json")
    r = num(dig(stats, "ratios", "doc_to_code"))
    rp = doc_ratio_points(r)
    score = weighted([(0.5, rp), (0.25, functional), (0.25, technical)])
    parts = []
    if r is not None:
        parts.append(f"doc-to-code {round(r, 3)} → {rp:g} pts")
    if functional is not None:
        parts.append(f"functional docs {functional:g}/10")
    if technical is not None:
        parts.append(f"technical docs {technical:g}/10")
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


def dim_doc_code_match(docs) -> dict:
    checked = num(dig(docs, "claims", "checked"))
    matching = num(dig(docs, "claims", "matching"))
    mismatches = dig(docs, "claims", "mismatches")
    if checked is None or checked < 3 or matching is None:
        return not_eval("fewer than 3 documented claims checked")
    pct = round(100 * matching / checked)
    detail = f"{int(matching)} of {int(checked)} documented claims match the code ({pct}%)"
    if isinstance(mismatches, list) and mismatches:
        n = len(mismatches)
        detail += f" · {n} mismatch" + ("" if n == 1 else "s")
    score = 10.0 * matching / checked
    return {"score": round1(score), "label": label_for(score), "detail": detail}


def dim_completeness(docs) -> dict:
    described = num(dig(docs, "completeness", "described"))
    implemented = num(dig(docs, "completeness", "implemented"))
    undoc = dig(docs, "completeness", "undocumentedImplemented")
    if described is None or described < 1 or implemented is None:
        return not_eval("no described-capabilities data")
    pct = round(100 * implemented / described)
    detail = f"{int(implemented)} of {int(described)} described capabilities implemented ({pct}%)"
    if isinstance(undoc, list) and undoc:
        n = len(undoc)
        detail += (f" · {n} major implemented feature" + ("" if n == 1 else "s")
                   + " undocumented")
    score = 10.0 * implemented / described
    return {"score": round1(score), "label": label_for(score), "detail": detail}


def dim_code_quality(quality) -> dict:
    fns = dig(quality, "functions") or {}
    dup = dig(quality, "duplication") or {}
    fn_total = num(fns.get("total"))
    fn_long = num(fns.get("long"))
    ratio_fn = (fn_long / fn_total) if (fn_total and fn_long is not None) else None
    fp = fn_points(ratio_fn)
    dup_lines = num(dup.get("linesInvolved"))
    code_lines = num(dup.get("codeLines"))
    ratio_dup = (dup_lines / code_lines) if (code_lines and dup_lines is not None) else None
    dp = dup_points(ratio_dup)
    rating = num(dig(quality, "qualityRating"))
    score = weighted([(0.25, fp), (0.25, dp), (0.5, rating)])
    if score is None:
        return not_eval("no code-quality data")
    parts = []
    if ratio_dup is not None:
        parts.append(f"duplication {100 * ratio_dup:.1f}% of code lines")
    if ratio_fn is not None:
        parts.append(f"{int(fn_long)} of {int(fn_total)} functions over "
                     f"{dig(quality, 'functions', 'threshold') or 50} lines")
    if rating is not None:
        parts.append(f"craftsmanship {rating:g}/10")
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


def dim_patterns(quality) -> dict:
    p = dig(quality, "patterns") or {}
    if not p.get("assessed"):
        return not_eval("patterns not assessed")
    used = p.get("used") or []
    anti = p.get("anti") or []
    missing = p.get("missing") or []
    deduction = 0.0
    for a in anti:
        sev = str((a or {}).get("severity", "minor")).lower()
        deduction += PENALTY_ANTI.get(sev, 0.4)
    for m in missing:
        sev = str((m or {}).get("severity", "minor")).lower()
        deduction += PENALTY_MISSING.get(sev, 0.2)
    score = max(0.0, 10.0 - deduction)
    detail = (f"{len(used)} patterns used appropriately · {len(anti)} anti-patterns"
              + (f" ({names_of(anti)})" if anti else "")
              + f" · {len(missing)} missing"
              + (f" ({names_of(missing)})" if missing else ""))
    return {"score": round1(score), "label": label_for(score), "detail": detail}


def dim_test_coverage(tests, stats) -> dict:
    if not isinstance(tests, dict):
        return not_eval("no test data (test-coverage-auditor did not run)")
    cov = dig(tests, "coverage") or {}
    pct = num(cov.get("pct"))
    gaps = tests.get("criticalGaps") if isinstance(tests, dict) else None
    gaps = gaps if isinstance(gaps, list) else []
    if pct is not None:
        penalty = min(2.0, 0.5 * len(gaps))
        score = max(0.0, pct / 10.0 - penalty)
        detail = (f"line coverage {pct:g}% ({cov.get('tool') or 'coverage tool'}) · "
                  f"{len(gaps)} critical gaps (−{penalty:g})")
        return {"score": round1(score), "label": label_for(score), "detail": detail}
    ratio = num(dig(stats, "ratios", "test_to_code"))
    rp = test_ratio_points(ratio)
    if rp is None:
        return not_eval("no coverage tool run and no test-to-code baseline")
    rating = num(dig(tests, "testQualityRating"))
    score = weighted([(0.6, rp), (0.4, rating)])
    if score is None:
        score = rp
    parts = [f"approx via test-to-code {round(ratio, 3)} (no coverage run)"]
    if rating is not None:
        parts.append(f"test quality {rating:g}/10")
    parts.append(f"{len(gaps)} critical gaps")
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


def dim_ai_readiness(ai) -> dict:
    core = (ai or {}).get("core") if isinstance(ai, dict) else None
    nice = (ai or {}).get("nice") if isinstance(ai, dict) else None
    core = core if isinstance(core, list) else []
    nice = nice if isinstance(nice, list) else []

    def present_ratio(items):
        if not items:
            return None
        return sum(1 for i in items if (i or {}).get("present")) / len(items)

    cr = present_ratio(core)
    nr = present_ratio(nice)
    score = weighted([(7.0, 10.0 * cr if cr is not None else None),
                      (3.0, 10.0 * nr if nr is not None else None)])
    if score is None:
        return not_eval("no AI-readiness checklist data")
    parts = []
    if cr is not None:
        parts.append(f"{round(cr * len(core))} of {len(core)} core signals")
    if nr is not None:
        parts.append(f"{round(nr * len(nice))} of {len(nice)} nice-to-haves")
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


CICD_SECTIONS = [
    # (key, weight, label) — applicable sections only; weights kept for reference
    ("ci", 0.35, "CI"),
    ("cd", 0.20, "CD"),
    ("iac", 0.20, "IaC"),
    ("container", 0.10, "container"),
    ("release", 0.15, "release"),
]


def dim_build_instructions(build) -> dict:
    """Sandbox only: how good are the repo's own build & run instructions."""
    if not isinstance(build, dict):
        return not_eval("sandbox only — build & run instructions not exercised (static mode)")
    stages = build.get("stages") or {}
    devs = build.get("deviations") or []
    counts: dict[str, int] = {}
    penalty = 0.0
    for d in devs:
        kind = str((d or {}).get("kind", "invented-step")).lower()
        counts[kind] = counts.get(kind, 0) + 1
        penalty += BUILD_PENALTY.get(kind, 1.0)
    score = max(0.0, 10.0 - penalty)
    parts = []
    for st in ("install", "build", "run", "test"):
        s = stages.get(st) or {}
        if not s.get("attempted"):
            parts.append(f"{st} not attempted")
            continue
        res = str(s.get("result") or "?").lower()
        mark = "✓" if res == "success" else ("~" if res == "partial" else "✗")
        parts.append(f"{st} {mark}")
    t = stages.get("test") or {}
    if num(t.get("coveragePct")) is not None:
        parts.append(f"coverage {t['coveragePct']:g}%")
    if devs:
        summary = ", ".join(f"{v} {k}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
        parts.append(f"{len(devs)} deviation" + ("" if len(devs) == 1 else "s")
                     + f" ({summary})")
    parts.append("repo instructions followed")
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


def dim_cicd(cicd) -> dict:
    """CI/CD & deployment automation: mean rating over the applicable sections."""
    if not isinstance(cicd, dict):
        return not_eval("no CI/CD data (cicd-auditor did not run)")
    ratings = []
    labels = []
    skipped = []
    for key, _w, label in CICD_SECTIONS:
        sec = cicd.get(key)
        if not isinstance(sec, dict) or sec.get("applicable") is False:
            skipped.append(label)
            continue
        r = num(sec.get("rating"))
        present = bool(sec.get("present"))
        if r is not None:
            ratings.append(max(0.0, min(10.0, r)))
            labels.append(f"{label} {r:g}/10" + ("" if present else " (absent)"))
    if not ratings:
        return not_eval("no applicable CI/CD sections rated")
    score = sum(ratings) / len(ratings)
    auto = (cicd.get("automation") or {}) if isinstance(cicd.get("automation"), dict) else {}
    deploy = str(auto.get("deployAutomated")).lower()
    parts = [" · ".join(labels)]
    if skipped:
        parts.append("not applicable: " + ", ".join(skipped))
    if deploy == "false":
        parts.append("deployment NOT automated")
    elif deploy == "true":
        parts.append("deployment automated")
    issues = cicd.get("issues") if isinstance(cicd.get("issues"), list) else []
    if issues:
        parts.append(f"{len(issues)} pipeline issue" + ("" if len(issues) == 1 else "s"))
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


def dim_security(security) -> dict:
    """Security posture: posture rating blended with issue deductions."""
    if not isinstance(security, dict):
        return not_eval("no security data (security-auditor did not run)")
    posture = num(security.get("postureRating"))
    issues = security.get("issues") if isinstance(security.get("issues"), list) else []
    penalty = 0.0
    for i in issues:
        sev = str((i or {}).get("severity", "low")).lower()
        penalty += ISSUE_PENALTY.get(sev, 0.3)
    issue_score = max(2.0, 10.0 - min(penalty, 8.0)) if issues else 10.0
    score = weighted([(0.5, posture), (0.5, issue_score)])
    if score is None:
        return not_eval("no security posture data")
    parts = []
    if posture is not None:
        parts.append(f"posture {posture:g}/10")
    if issues:
        counts: dict[str, int] = {}
        for i in issues:
            sev = str((i or {}).get("severity", "low")).lower()
            counts[sev] = counts.get(sev, 0) + 1
        parts.append(f"{len(issues)} issue" + ("" if len(issues) == 1 else "s") + " ("
                     + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + ")")
    else:
        parts.append("no issues recorded")
    areas = security.get("areas") if isinstance(security.get("areas"), list) else []
    unchecked = [a.get("area") for a in areas
                 if isinstance(a, dict) and a.get("checked") is False and a.get("area")]
    if unchecked:
        parts.append(f"unchecked: {', '.join(str(u) for u in unchecked)}")
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


def _posture_issues(data, rating_key, rating_label, missing_msg,
                    applicability_key=None, extra=None) -> dict:
    """Shared blend for the posture+issues dimensions:
    0.5 x rating + 0.5 x issue score (10 - min(sum penalties, 8), floor 2)."""
    if not isinstance(data, dict):
        return not_eval(missing_msg)
    if applicability_key is not None and data.get("applicable") is False:
        reason = data.get("reason") or "not applicable"
        return not_eval(f"not applicable — {reason}")
    rating = num(data.get(rating_key))
    issues = data.get("issues") if isinstance(data.get("issues"), list) else []
    penalty = 0.0
    for i in issues:
        sev = str((i or {}).get("severity", "low")).lower()
        penalty += ISSUE_PENALTY.get(sev, 0.3)
    issue_score = max(2.0, 10.0 - min(penalty, 8.0)) if issues else 10.0
    score = weighted([(0.5, rating), (0.5, issue_score)])
    if score is None:
        return not_eval(missing_msg)
    parts = []
    if rating is not None:
        parts.append(f"{rating_label} {rating:g}/10")
    if issues:
        counts: dict[str, int] = {}
        for i in issues:
            sev = str((i or {}).get("severity", "low")).lower()
            counts[sev] = counts.get(sev, 0) + 1
        parts.append(f"{len(issues)} issue" + ("" if len(issues) == 1 else "s") + " ("
                     + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + ")")
    else:
        parts.append("no issues recorded")
    areas = data.get("areas") if isinstance(data.get("areas"), list) else []
    unchecked = [a.get("area") for a in areas
                 if isinstance(a, dict) and a.get("checked") is False and a.get("area")]
    if unchecked:
        parts.append("unchecked: " + ", ".join(str(u) for u in unchecked))
    if extra:
        parts += [p for p in extra if p]
    return {"score": round1(score), "label": label_for(score), "detail": " · ".join(parts)}


def dim_performance(perf) -> dict:
    if not isinstance(perf, dict):
        return not_eval("no performance data (performance-auditor did not run)")
    measurements = perf.get("measurements") if isinstance(perf.get("measurements"), list) else []
    extra = None
    if measurements:
        extra = [f"measured: {len(measurements)} capture" + ("" if len(measurements) == 1 else "s")]
    dim = _posture_issues(perf, "postureRating", "posture",
                          "no performance posture data", extra=extra)
    if measurements:
        samples = " · ".join(str((m or {}).get("what", "?")) for m in measurements[:3])
        dim["detail"] += f" ({samples})"
    return dim


def dim_architecture(arch) -> dict:
    if not isinstance(arch, dict):
        return not_eval("no architecture data (architecture-auditor did not run)")
    modules = arch.get("modules") if isinstance(arch.get("modules"), dict) else {}
    extra = []
    if modules.get("count") is not None:
        extra.append(f"{modules['count']} modules"
                     + (f", {modules['cycles']} cycles" if modules.get("cycles") is not None else ""))
    return _posture_issues(arch, "rating", "architecture rating",
                           "no architecture rating data", extra=extra)


def dim_accessibility(a11y) -> dict:
    return _posture_issues(a11y, "rating", "a11y rating",
                           "no accessibility data (accessibility-auditor did not run)",
                           applicability_key="applicable")


def dim_compliance(compliance) -> dict:
    """Privacy & regulatory compliance: posture blended with issue deductions."""
    return _posture_issues(compliance, "postureRating", "compliance posture",
                           "no compliance data (compliance-auditor did not run)")


def dim_observability(ops) -> dict:
    """Observability & ops readiness: posture blended with issue deductions."""
    return _posture_issues(ops, "postureRating", "observability posture",
                           "no observability data (observability-auditor did not run)")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("audit_dir", nargs="?", default="audit-report",
                    help="directory holding the audit data files (default: audit-report)")
    args = ap.parse_args()

    audit_dir = Path(args.audit_dir)
    if not audit_dir.is_dir():
        fail(f"audit directory not found: {audit_dir}")

    stats = load_json(audit_dir / "stats.json") or {}
    docs = load_json(audit_dir / "docs-data.json")
    quality = load_json(audit_dir / "quality-data.json")
    tests = load_json(audit_dir / "tests-data.json")
    ai = load_json(audit_dir / "ai-data.json")
    build = load_json(audit_dir / "build-data.json")
    cicd = load_json(audit_dir / "cicd-data.json")
    security = load_json(audit_dir / "security-data.json")
    perf = load_json(audit_dir / "perf-data.json")
    arch = load_json(audit_dir / "arch-data.json")
    a11y = load_json(audit_dir / "a11y-data.json")
    compliance = load_json(audit_dir / "compliance-data.json")
    ops = load_json(audit_dir / "ops-data.json")

    notes: list[str] = []
    for name, obj in (("docs-data.json", docs), ("quality-data.json", quality),
                      ("tests-data.json", tests), ("ai-data.json", ai),
                      ("build-data.json", build), ("cicd-data.json", cicd),
                      ("security-data.json", security), ("perf-data.json", perf),
                      ("arch-data.json", arch), ("a11y-data.json", a11y),
                      ("compliance-data.json", compliance), ("ops-data.json", ops)):
        if obj is None:
            notes.append(f"{name} missing — its dimensions are not evaluated")

    dims = {
        "documentation": dim_documentation(docs, stats),
        "doc-code-match": dim_doc_code_match(docs),
        "completeness": dim_completeness(docs),
        "code-quality": dim_code_quality(quality),
        "patterns": dim_patterns(quality),
        "test-coverage": dim_test_coverage(tests, stats),
        "ai-readiness": dim_ai_readiness(ai),
        "build-instructions": dim_build_instructions(build),
        "ci-cd": dim_cicd(cicd),
        "security": dim_security(security),
        "performance": dim_performance(perf),
        "architecture": dim_architecture(arch),
        "accessibility": dim_accessibility(a11y),
        "compliance": dim_compliance(compliance),
        "observability": dim_observability(ops),
    }

    evaluated = [d["score"] for d in dims.values() if d["score"] is not None]
    overall = round1(sum(evaluated) / len(evaluated)) if evaluated else None

    out = {
        "schema": SCHEMA_OUT,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(audit_dir),
        "dimensions": dims,
        "overall": {
            "score": overall,
            "label": label_for(overall),
            "detail": (f"mean of {len(evaluated)} evaluated quality dimensions"
                       if evaluated else "no quality dimension was evaluated"),
        },
        "notes": notes,
    }

    out_path = audit_dir / "quality-scores.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out_path}")
    for k, v in dims.items():
        print(f"  {k:15} {str(v['score']):>4}  {v['label']:13} {v['detail']}")
    print(f"  {'overall':15} {str(out['overall']['score']):>4}  {out['overall']['label']}")


if __name__ == "__main__":
    main()