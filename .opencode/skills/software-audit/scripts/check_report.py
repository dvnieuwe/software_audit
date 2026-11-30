#!/usr/bin/env python3
"""Verify the final report against the register and the verdict files.

Usage:
    python3 check_report.py [AUDIT_DIR] [--out PATH] [--json]

Defaults:
    AUDIT_DIR    audit-report
    --out        <dir>/report-consistency.json

Phase 5 transcribes findings-draft.md + both verdict files into
report-data.json by hand — the last unverified hop in the pipeline. This
script machine-checks that transcription before anything is published
(check_verdicts.py gates the verdicts; this gates the report):

    missing-finding          a register finding absent from the report
    orphan-finding           a report finding absent from the register
    severity-mismatch        a *confirmed* finding whose severity differs
                             from the register (adjusted findings may
                             legitimately change — their note is the trail)
    missing-verdict          a finding without exactly one verdict entry
                             from each reviewer
    verdict-mismatch         a verdict value that differs from the
                             reviewer's own verdict file
    adjudication-note        adjusted/rejected without an adjudicationNote
    risk-mismatch            summary.overallRisk != the rule-derived value
                             (any kept critical → critical; else any kept
                             high → high; else medium → medium; else low →
                             low; else/only info → clean)
    scores-mismatch          scores.overall != mean of the evaluated
                             dimension scores (recomputed, 1 decimal)
    reaudit-*                fix-status counts vs the previous report's
                             kept findings; score-trend values vs both
                             reports
    delta-*                  delta-section numbers vs changed-files.json

Writes report-consistency.json (part of the audit trail — cite it in the
report's method section) and prints a summary. Exit 0 = consistent, 1 =
problems — the orchestrator fixes report-data.json and re-runs; a report
that cannot be shown to agree with its register and verdicts is not a
report. Python 3 standard library only — runs in static mode.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import check_verdicts as cv

SCHEMA = "software-audit/report-consistency@1"

SEVERITIES = ("critical", "high", "medium", "low", "info")
CATEGORIES = ("security", "dependencies", "code-quality", "documentation", "tests",
              "licensing", "secrets", "build", "runtime", "stability", "cicd",
              "performance", "accessibility", "compliance", "observability",
              "ai-readiness", "other")
VERDICTS = cv.VERDICTS
ADJUDICATIONS = ("confirmed", "adjusted", "rejected")
RISK_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
RISK_BY_LEVEL = ("clean", "low", "medium", "high", "critical")
FIX_STATUSES = ("fixed", "partially-fixed", "not-fixed", "regressed", "obsolete")
FIX_SUMMARY_KEYS = ("fixed", "partiallyFixed", "notFixed", "regressed", "obsolete")


def fail(msg: str) -> None:
    print(f"check_report: {msg}", file=sys.stderr)
    sys.exit(1)


def derive_risk(findings: list) -> str:
    """The documented overallRisk rule — highest severity among kept findings."""
    kept = [f for f in findings
            if isinstance(f, dict) and f.get("adjudication") in ("confirmed", "adjusted")]
    level = max((RISK_ORDER.get(str(f.get("severity")), 0) for f in kept), default=0)
    return RISK_BY_LEVEL[level]


def label_for(score: float) -> str:
    if score >= 8.5:
        return "good"
    if score >= 7.0:
        return "ok"
    if score >= 5.0:
        return "attention"
    return "poor"


def parse_register(text: str) -> dict[str, dict]:
    """AUD id → {severity, category} parsed from the findings register."""
    ids = cv.RE_FINDING.findall(text)
    blocks: dict[str, dict] = {}
    for m in cv.RE_FINDING.finditer(text):
        fid = m.group(1)
        start = m.end()
        nxt = cv.RE_HEADING.search(text, start)
        body = text[start:nxt.start()] if nxt else text[start:]
        sev = re.search(r"\*\*Severity\*\*:\s*([A-Za-z]+)", body)
        cat = re.search(r"\*\*Category\*\*:\s*([A-Za-z-]+)", body)
        blocks[fid] = {
            "severity": sev.group(1).lower() if sev else None,
            "category": cat.group(1).lower() if cat else None,
        }
    return blocks


def resolve_previous(path_str: str, audit_dir: Path):
    """Find the previous report-data.json: absolute, or next to the audit dir."""
    if not path_str:
        return None
    p = Path(path_str)
    for cand in ([p] if p.is_absolute() else [audit_dir.parent / p, Path.cwd() / p]):
        if cand.is_file():
            try:
                doc = json.loads(cand.read_text(encoding="utf-8"))
                return doc if isinstance(doc, dict) else None
            except (json.JSONDecodeError, OSError):
                return None
    return None


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("audit_dir", nargs="?", default="audit-report",
                    help="directory holding report-data.json, findings-draft.md, "
                         "and both verdict files (default: audit-report)")
    ap.add_argument("--out", default=None,
                    help="output path (default: <dir>/report-consistency.json)")
    ap.add_argument("--json", action="store_true", help="print the raw consistency JSON")
    args = ap.parse_args()

    audit = Path(args.audit_dir)
    report_path = audit / "report-data.json"
    register_path = audit / "findings-draft.md"
    if not register_path.is_file():
        fail(f"findings-draft.md not found in {audit} — check_report verifies the "
             "report against the register; run it in phase 5, after synthesis")
    if not report_path.is_file():
        fail(f"report-data.json not found in {audit} — transcribe the adjudicated "
             "results first, then run this check before building the HTML")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"report-data.json is not valid JSON: {e}")
    if not isinstance(report, dict):
        fail("report-data.json must be a JSON object")

    problems: list[dict] = []
    notes: list[str] = []

    def problem(kind: str, fid: str | None, detail: str) -> None:
        problems.append({"kind": kind, "id": fid, "detail": detail})

    # ---- shape ----------------------------------------------------------------
    meta = report.get("meta")
    findings = report.get("findings")
    summary = report.get("summary")
    if not isinstance(meta, dict):
        problem("shape", None, "meta is missing or not an object")
        meta = {}
    if not isinstance(findings, list):
        problem("shape", None, "findings is missing or not an array")
        findings = []
    if not isinstance(summary, dict):
        problem("shape", None, "summary is missing or not an object — overallRisk, "
                               "headline and topFixes are required")
        summary = {}
    lifecycle = str(meta.get("lifecycle") or "fresh")

    # ---- register ↔ findings id sets -------------------------------------------
    register = parse_register(register_path.read_text(encoding="utf-8", errors="replace"))
    reg_ids = list(register)
    rep_ids = [str(f.get("id")) for f in findings if isinstance(f, dict)]
    for fid in reg_ids:
        if fid not in rep_ids:
            problem("missing-finding", fid,
                    "in the register but not in report-data.json — a finding the "
                    "reviewers verified cannot vanish at transcription")
    for fid in rep_ids:
        if fid not in register:
            problem("orphan-finding", fid,
                    "in report-data.json but not in the register — invented at "
                    "transcription, or synthesis renumbered after review")
    if len(rep_ids) != len(set(rep_ids)):
        dupes = sorted({i for i in rep_ids if rep_ids.count(i) > 1})
        problem("duplicate-finding", ", ".join(dupes),
                "report-data.json lists the same finding id more than once")

    # ---- per-finding fields ------------------------------------------------------
    verdict_files = {}
    for rev in ("reviewer1", "reviewer2"):
        p = audit / f"verdicts-{rev}.md"
        verdict_files[rev] = (cv.parse_blocks(p.read_text(encoding="utf-8", errors="replace"))
                              if p.is_file() else None)
        if verdict_files[rev] is None:
            problem("verdict-file-missing", None,
                    f"verdicts-{rev}.md not found — check_verdicts.py should have "
                    "caught this first")

    by_id = {str(f.get("id")): f for f in findings if isinstance(f, dict)}
    for fid, f in by_id.items():
        if str(f.get("severity")) not in SEVERITIES:
            problem("bad-severity", fid, f"severity {f.get('severity')!r} not in the enum")
        if str(f.get("category")) not in CATEGORIES:
            problem("bad-category", fid, f"category {f.get('category')!r} not in the enum")
        adj = str(f.get("adjudication") or "")
        if adj not in ADJUDICATIONS:
            problem("bad-adjudication", fid, f"adjudication {adj!r} not in the enum")
        elif adj in ("adjusted", "rejected") and not f.get("adjudicationNote"):
            problem("adjudication-note", fid,
                    f"{adj} without an adjudicationNote — the audit's paper trail "
                    "for disagreements is required")
        if adj == "confirmed" and fid in register and register[fid]["severity"] \
                and f.get("severity") != register[fid]["severity"]:
            problem("severity-mismatch", fid,
                    f"register says {register[fid]['severity']}, report says "
                    f"{f.get('severity')} — a *confirmed* finding keeps its severity; "
                    "changes go through adjusted + a note")

        # verdict trail: exactly one entry per reviewer, matching the reviewer's file
        entries = f.get("verdicts") or []
        reviewers = [str(v.get("reviewer")) for v in entries if isinstance(v, dict)]
        for rev in ("reviewer1", "reviewer2"):
            n = reviewers.count(rev)
            if n != 1:
                problem("missing-verdict", fid,
                        f"{n} verdict entries from {rev} (exactly 1 required)")
                continue
            entry = next(v for v in entries if isinstance(v, dict) and str(v.get("reviewer")) == rev)
            value = str(entry.get("verdict") or "")
            if value not in VERDICTS:
                problem("verdict-mismatch", fid, f"{rev} verdict {value!r} not in the enum")
                continue
            blocks = verdict_files.get(rev)
            if blocks is None:
                continue
            if fid not in blocks:
                problem("verdict-mismatch", fid,
                        f"report cites a {rev} verdict, but verdicts-{rev}.md has no "
                        "block for this id")
            elif blocks[fid]["verdict"] != value:
                problem("verdict-mismatch", fid,
                        f"{rev} wrote {blocks[fid]['verdict']!r} in its own file; the "
                        f"report transcribed {value!r}")

    # ---- summary.overallRisk is rule-derived, never felt -------------------------
    recorded_risk = str(summary.get("overallRisk") or "")
    expected_risk = derive_risk(findings)
    if recorded_risk not in RISK_BY_LEVEL:
        problem("risk-mismatch", None,
                f"overallRisk {recorded_risk!r} not in the enum {RISK_BY_LEVEL}")
    elif recorded_risk != expected_risk:
        problem("risk-mismatch", None,
                f"summary.overallRisk is {recorded_risk!r} but the kept findings "
                f"derive {expected_risk!r} (rule: highest kept severity; info-only "
                "counts as clean) — fix the data or the finding severities, never "
                "the rule")

    # ---- scores.overall is the mean of the evaluated dimensions -------------------
    scores = report.get("scores")
    if isinstance(scores, dict):
        dims = scores.get("dimensions")
        overall = scores.get("overall")
        if isinstance(dims, dict) and isinstance(overall, dict):
            evaluated = [d["score"] for d in dims.values()
                         if isinstance(d, dict) and isinstance(d.get("score"), (int, float))]
            if evaluated:
                mean = round(sum(evaluated) / len(evaluated), 1)
                if isinstance(overall.get("score"), (int, float)):
                    if abs(float(overall["score"]) - mean) > 1e-9:
                        problem("scores-mismatch", None,
                                f"scores.overall is {overall['score']} but the mean of "
                                f"the {len(evaluated)} evaluated dimensions is {mean} — "
                                "recompute from the data, never by hand")
                else:
                    problem("scores-mismatch", None,
                            "scores.overall.score missing while evaluated dimensions "
                            "exist")
                if isinstance(overall.get("score"), (int, float)) \
                        and overall.get("label") != label_for(float(overall["score"])):
                    problem("scores-mismatch", None,
                            f"scores.overall.label is {overall.get('label')!r}; the "
                            f"thresholds give {label_for(float(overall['score']))!r}")

    # ---- re-audit section ----------------------------------------------------------
    reaudit = report.get("reaudit")
    if lifecycle == "re-audit" and not isinstance(reaudit, dict):
        problem("reaudit-section", None,
                "meta.lifecycle is re-audit but the reaudit section is missing")
    if isinstance(reaudit, dict):
        st = reaudit.get("summary") or {}
        statuses = reaudit.get("fixStatuses") or []
        if any(k not in FIX_SUMMARY_KEYS for k in st):
            problem("reaudit-summary", None,
                    f"unknown fix-status kind(s) in reaudit.summary: "
                    f"{sorted(k for k in st if k not in FIX_SUMMARY_KEYS)}")
        if sum(st.values()) != len(statuses):
            problem("reaudit-summary", None,
                    f"reaudit.summary sums to {sum(st.values())} but there are "
                    f"{len(statuses)} fixStatuses — every kept previous finding must "
                    "be accounted for exactly once")
        seen_prev: set[str] = set()
        for s in statuses:
            pid = str(s.get("previousId"))
            if not pid or pid in seen_prev:
                problem("reaudit-status", pid or "?",
                        "previousId missing or duplicated in fixStatuses")
            seen_prev.add(pid)
            if str(s.get("status")) not in FIX_STATUSES:
                problem("reaudit-status", pid,
                        f"status {s.get('status')!r} not in the enum")
            if not s.get("evidence"):
                problem("reaudit-status", pid, "fix status without current-code evidence")
            cur = s.get("currentId")
            if cur and str(cur) not in by_id:
                problem("reaudit-status", pid,
                        f"currentId {cur!r} does not exist in the report's findings")
        prev_doc = None
        prev_meta = reaudit.get("previous") or {}
        prev_doc = resolve_previous(str(prev_meta.get("report") or ""), audit)
        if prev_doc is not None and isinstance(prev_doc.get("findings"), list):
            kept = [f for f in prev_doc["findings"]
                    if isinstance(f, dict) and f.get("adjudication") != "rejected"]
            if sum(st.values()) != len(kept):
                problem("reaudit-summary", None,
                        f"the previous report kept {len(kept)} findings "
                        f"(non-rejected), but the fix table accounts for {sum(st.values())} "
                        "— every kept finding needs a status; rejected findings do not")
        dims_now = (report.get("scores") or {}).get("dimensions") \
            if isinstance(report.get("scores"), dict) else None
        for t in reaudit.get("scoreTrend") or []:
            dim = t.get("dimension")
            if not dim or "previous" not in t or "current" not in t:
                problem("reaudit-trend", str(dim or "?"),
                        "scoreTrend entries need dimension + previous + current")
                continue
            if prev_doc is not None:
                prev_val = ((prev_doc.get("scores") or {}).get("dimensions") or {}) \
                    .get(dim, {}).get("score")
                if prev_val is not None and t["previous"] != prev_val:
                    problem("reaudit-trend", dim,
                            f"trend previous is {t['previous']!r} but the previous "
                            f"report's score is {prev_val!r} — copy verbatim, never "
                            "recompute")
            if isinstance(dims_now, dict) and dim in dims_now:
                cur_val = (dims_now[dim] or {}).get("score")
                if cur_val is not None and t["current"] != cur_val:
                    problem("reaudit-trend", dim,
                            f"trend current is {t['current']!r} but this report's score "
                            f"is {cur_val!r}")

    # ---- delta section ---------------------------------------------------------------
    delta = report.get("delta")
    if lifecycle == "delta" and not isinstance(delta, dict):
        problem("delta-section", None,
                "meta.lifecycle is delta but the delta section is missing")
    if isinstance(delta, dict):
        changed_path = audit / "changed-files.json"
        if changed_path.is_file():
            try:
                changed = json.loads(changed_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                changed = None
                notes.append("changed-files.json is corrupt — delta numbers could not "
                             "be cross-checked against it")
            if isinstance(changed, dict):
                base_commit = (changed.get("base") or {}).get("commit")
                if delta.get("baseCommit") != base_commit:
                    problem("delta-scope", None,
                            f"delta.baseCommit {delta.get('baseCommit')!r} != "
                            f"changed-files.json base {base_commit!r}")
                if delta.get("commits") != changed.get("commits"):
                    problem("delta-scope", None,
                            f"delta.commits is {delta.get('commits')!r}, changed-files "
                            f"say {changed.get('commits')!r} — copy verbatim")
                n_files = len(changed.get("files") or [])
                if delta.get("filesChanged") != n_files:
                    problem("delta-scope", None,
                            f"delta.filesChanged is {delta.get('filesChanged')!r}, "
                            f"changed-files.json lists {n_files} files")
                if delta.get("byStatus") != changed.get("byStatus"):
                    problem("delta-scope", None,
                            "delta.byStatus differs from changed-files.json — copy "
                            "verbatim, no recomputation")

    # ---- not-evaluated / false negatives ---------------------------------------------
    for ne in report.get("notEvaluated") or []:
        if not ne.get("check") or not ne.get("reason"):
            problem("not-evaluated", None,
                    "a notEvaluated entry without a check or a reason — every skip "
                    "must say what and why")
    fns = report.get("falseNegatives") or []
    for fn in fns:
        for key in ("id", "source", "title", "evidence", "disposition"):
            if not fn.get(key):
                problem("false-negative", str(fn.get("id") or "?"),
                        f"false negative entry lacks {key}")
        if str(fn.get("source")) not in ("reviewer1", "reviewer2"):
            problem("false-negative", str(fn.get("id") or "?"),
                    f"source {fn.get('source')!r} must be reviewer1 or reviewer2")

    ok = not problems
    state = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(report_path),
        "lifecycle": lifecycle,
        "ok": ok,
        "counts": {
            "registerFindings": len(reg_ids),
            "reportFindings": len(findings),
            "kept": sum(1 for f in findings
                        if isinstance(f, dict) and f.get("adjudication") in ("confirmed", "adjusted")),
            "rejected": sum(1 for f in findings
                            if isinstance(f, dict) and f.get("adjudication") == "rejected"),
            "bySeverity": {s: sum(1 for f in findings
                                   if isinstance(f, dict) and f.get("severity") == s)
                           for s in SEVERITIES},
            "derivedRisk": expected_risk,
            "recordedRisk": recorded_risk,
        },
        "problems": problems,
        "notes": notes,
    }

    out_path = Path(args.out) if args.out else audit / "report-consistency.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return

    c = state["counts"]
    print(f"report consistency: {'clean' if ok else 'INCONSISTENT'}  "
          f"({c['registerFindings']} register → {c['reportFindings']} report findings, "
          f"risk {recorded_risk} (derived: {expected_risk}))")
    for p in problems:
        tag = f" [{p['id']}]" if p.get("id") else ""
        print(f"  ✗ {p['kind']}{tag}: {p['detail']}")
    for n in notes:
        print(f"  note: {n}")
    print(f"wrote {out_path}")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
