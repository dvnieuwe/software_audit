#!/usr/bin/env python3
"""Build the MARP presentation decks from report-data.json.

Usage:
    python3 build_deck.py [DATA_JSON] [--out-dir DIR]

Defaults:
    DATA_JSON     audit-report/report-data.json
    --out-dir     the data file's directory

Reads the same report data that drives REPORT.html (schema:
references/report-data.md) — meta, summary, scores, dependencies, findings,
false negatives, not-evaluated, audit log — plus stats.json from the same
directory when present (baseline numbers for the technical deck).

Writes two MARP markdown decks (frontmatter `marp: true`):

    presentation-executive.md    ~10 slides  — key findings, executive management
    presentation-technical.md    ~15-20 slides — depth, technical leadership

Slide outlines and rules: references/decks.md. Decks are generated, never
hand-written: same data, same numbers as REPORT.md / REPORT.html.

Render (optional, marp-cli — needs an install, so sandbox mode only):
    npx @marp-team/marp-cli presentation-executive.md -o presentation-executive.html
    (also --pptx / --pdf). The .md files render in VS Code (Marp extension) or
any Marp renderer, so static mode still delivers usable decks.

Python 3 standard library only — generation works in static mode too.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SEV_ORDER = ["critical", "high", "medium", "low", "info"]
SEV_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵", "info": "⚪"}
LABEL_ICON = {"good": "✅", "ok": "👍", "attention": "⚠️", "poor": "❌", "not evaluated": "➖"}

DIM_ORDER = [
    "freshness", "vulnerability", "license",
    "documentation", "doc-code-match", "completeness", "code-quality",
    "patterns", "test-coverage", "ai-readiness", "build-instructions",
    "ci-cd", "security", "performance", "architecture", "accessibility",
    "compliance", "observability",
]
DIM_LABEL = {
    "freshness": "Freshness — tools & libraries", "vulnerability": "Vulnerability exposure",
    "license": "License hygiene", "documentation": "Documentation quality",
    "doc-code-match": "Docs ↔ code match", "completeness": "Completeness — implemented vs described",
    "code-quality": "Code quality", "patterns": "Design & patterns", "test-coverage": "Test coverage",
    "ai-readiness": "AI readiness", "build-instructions": "Build & run instructions",
    "ci-cd": "CI/CD & deployment automation", "security": "Security posture",
    "performance": "Performance", "architecture": "Architecture", "accessibility": "Accessibility",
    "compliance": "Compliance & privacy", "observability": "Observability & ops readiness",
}

FRONT = "---\nmarp: true\ntheme: default\npaginate: true\nsize: 16:9\n---\n"
STYLE = (
    "\n<style>\n"
    "section { font-size: 22px; }\n"
    "table { font-size: 17px; }\n"
    "code { font-size: 15px; }\n"
    "</style>\n"
)


def fail(msg: str) -> None:
    print(f"build_deck: {msg}", file=sys.stderr)
    sys.exit(1)


def load_json(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{path} is not valid JSON: {e}")


def cell(s, limit: int = 0) -> str:
    """Markdown table cell: escape pipes, collapse newlines, truncate."""
    t = " ".join(str(s or "").split()).replace("|", "\\|")
    if limit and len(t) > limit:
        t = t[: limit - 1].rstrip() + "…"
    return t


def text(s, limit: int = 0) -> str:
    """Slide body text: collapse newlines to ' · ', truncate."""
    t = " · ".join(x.strip() for x in str(s or "").splitlines() if x.strip())
    if limit and len(t) > limit:
        t = t[: limit - 1].rstrip() + "…"
    return t


def fmt_bytes(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "—"


def sev_weight(sev: str) -> int:
    return SEV_ORDER.index(sev) if sev in SEV_ORDER else len(SEV_ORDER)


def is_kept(f: dict) -> bool:
    return (f.get("adjudication") or "confirmed") != "rejected"


def kept_findings(data: dict) -> list[dict]:
    return [f for f in (data.get("findings") or []) if is_kept(f)]


def agreement(f: dict) -> str:
    vs = [str(v.get("verdict")) for v in (f.get("verdicts") or [])]
    if not vs:
        return "unverified"
    if "disputed" in vs:
        return "contested"
    if "insufficient-evidence" in vs:
        return "insufficient"
    if "adjusted" in vs:
        return "adjusted"
    return "confirmed"


def mode_text(mode: str) -> str:
    m = str(mode or "").lower()
    if m == "sandbox":
        return "Sandbox audit — the system was built, run, and tested inside a sandbox"
    if m == "static":
        return "Static check — read-only analysis; nothing was installed, built, or executed"
    return "Unknown mode"


def score_str(score) -> str:
    return "—" if score is None else f"{score:g}/10"


def join(slides: list[str]) -> str:
    return FRONT + STYLE + "\n---\n".join(s.strip() + "\n" for s in slides)


# ---------------------------------------------------------------- executive --


def deck_exec(data: dict, stats: dict | None) -> list[str]:
    meta = data.get("meta") or {}
    summary = data.get("summary") or {}
    scores = (data.get("scores") or {})
    dims = scores.get("dimensions") or {}
    overall = scores.get("overall") or {}
    kept = kept_findings(data)
    fns = data.get("falseNegatives") or []
    rejected = [f for f in (data.get("findings") or []) if not is_kept(f)]

    sev_counts: dict[str, int] = {}
    cat_counts: dict[str, int] = {}
    for f in kept:
        sev_counts[f.get("severity") or "info"] = sev_counts.get(f.get("severity") or "info", 0) + 1
        cat_counts[f.get("category") or "other"] = cat_counts.get(f.get("category") or "other", 0) + 1
    crit_high = sum(sev_counts.get(s, 0) for s in ("critical", "high"))
    agree_counts: dict[str, int] = {}
    for f in kept:
        a = agreement(f)
        agree_counts[a] = agree_counts.get(a, 0) + 1

    evaluated = sorted(
        ((k, d) for k, d in dims.items() if isinstance(d, dict) and d.get("score") is not None),
        key=lambda kv: (kv[1]["score"], kv[0]),
    )
    weakest = evaluated[:5]

    slides: list[str] = []

    # 1 — title
    slides.append(
        f"# Software audit\n\n## {cell(meta.get('target'), 90)}\n\n"
        f"{meta.get('completed') or ''} · {mode_text(meta.get('mode'))}\n\n"
        f"**Overall score: {score_str(overall.get('score'))} — {overall.get('label') or 'not evaluated'}**"
    )

    # 2 — executive summary
    risk = summary.get("overallRisk") or "—"
    tiles = [
        ("Overall risk", f"**{risk.upper() if risk != '—' else '—'}**"),
        ("Findings in report", f"**{len(kept)}** — {crit_high} critical/high"),
        ("Overall score", f"**{score_str(overall.get('score'))} ({overall.get('label') or '—'})**"),
        ("Confirmed by reviewers", f"**{agree_counts.get('confirmed', 0)} of {len(kept)}** kept findings"),
    ]
    tiles_md = "\n".join(f"| {k} | {v} |" for k, v in tiles)
    slides.append(
        "## Executive summary\n\n"
        f"{text(summary.get('headline'), 180)}\n\n"
        f"| | |\n| --- | --- |\n{tiles_md}"
    )

    # 3 — lifecycle slide (re-audit: fix summary / delta: scope)
    reaudit = data.get("reaudit")
    delta = data.get("delta")
    if reaudit:
        st = reaudit.get("summary") or {}
        prev = reaudit.get("previous") or {}
        rows = "\n".join(
            f"| {cell(lbl)} | **{st.get(key, 0)}** |"
            for key, lbl in (("fixed", "Fixed"), ("partiallyFixed", "Partially fixed"),
                             ("notFixed", "Still open"), ("regressed", "Regressed"),
                             ("obsolete", "Obsolete (code gone)"))
        )
        slides.append(
            "## Since the last audit — fix verification\n\n"
            f"Previous report: `{cell(prev.get('report'), 70)}`\n\n"
            f"| Status | Findings |\n| --- | --- |\n{rows}\n\n"
            "Every previous finding was re-derived against the current code — details in the technical deck and `REPORT.md`."
        )
    elif delta:
        by_status = delta.get("byStatus") or {}
        status_bits = ", ".join(f"{v} {k}" for k, v in sorted(by_status.items()))
        impact = delta.get("impactModules") or []
        impact_bits = ", ".join(str(m) for m in impact[:8]) or "none beyond the changed files"
        slides.append(
            "## What this delta audit covered\n\n"
            f"**{delta.get('commits', '—')} commits** · **{delta.get('filesChanged', '—')} files changed**"
            f" ({status_bits})\n\n"
            f"**Impact scope** — modules importing changed code: {cell(impact_bits, 110)}\n\n"
            "Everything outside this scope was **not evaluated** in this run — see `REPORT.md`."
        )

    # 4 — weakest areas
    if weakest:
        lines = "\n".join(
            f"- {LABEL_ICON.get(d.get('label'), '⚠️')} **{DIM_LABEL.get(k, k)} — {score_str(d.get('score'))}**"
            f" ({d.get('label')}) — {cell(d.get('detail'), 90)}"
            for k, d in weakest
        )
        slides.append("## Weakest areas\n\n" + lines)

    # 5 — critical & high
    top = [f for f in kept if (f.get("severity") or "info") in ("critical", "high")]
    if top:
        blocks = []
        for f in top[:5]:
            blocks.append(
                f"{SEV_ICON.get(f.get('severity'), '⚪')} **{f.get('id')} — {cell(f.get('title'), 70)}** "
                f"({f.get('severity')})\n{cell(f.get('impact'), 130)}"
            )
        if len(top) > 5:
            blocks.append(f"…and {len(top) - 5} more critical/high findings")
        slides.append("## Highest-risk findings\n\n" + "\n\n".join(blocks))

    # 6 — medium & lower
    rest = [f for f in kept if (f.get("severity") or "info") not in ("critical", "high")]
    if rest:
        rows = "\n".join(
            f"| {SEV_ICON.get(f.get('severity'), '⚪')} {f.get('severity')} | {cell(f.get('id'))} | {cell(f.get('title'), 80)} |"
            for f in rest[:10]
        )
        extra = f"\n\n…and {len(rest) - 10} more" if len(rest) > 10 else ""
        slides.append(
            "## Other findings needing attention\n\n"
            f"| Severity | ID | Title |\n| --- | --- | --- |\n{rows}{extra}"
        )

    # 7 — distribution
    sev_rows = "\n".join(
        f"| {SEV_ICON.get(s, '⚪')} {s} | {sev_counts.get(s, 0)} |"
        for s in SEV_ORDER if sev_counts.get(s)
    )
    cat_rows = "\n".join(
        f"| {cell(k)} | {v} |" for k, v in sorted(cat_counts.items(), key=lambda kv: -kv[1])
    )
    slides.append(
        "## Where the issues are\n\n"
        f"| Severity | Findings |\n| --- | --- |\n{sev_rows or '| — | 0 |'}\n\n"
        f"| Category | Findings |\n| --- | --- |\n{cat_rows or '| — | 0 |'}"
    )

    # 8 — trust
    reviewers = ", ".join(str(r) for r in (meta.get("reviewers") or [])) or "two independent models"
    contested = agree_counts.get("contested", 0) + agree_counts.get("insufficient", 0)
    slides.append(
        "## How much you can trust this audit\n\n"
        f"- Every finding was **re-derived independently** by {len(meta.get('reviewers') or []) or 2} reviewers"
        f" ({cell(reviewers, 110)})\n"
        f"- **{agree_counts.get('confirmed', 0)} of {len(kept)}** kept findings confirmed by all reviewers · "
        f"{agree_counts.get('adjusted', 0)} adjusted · {contested} contested → resolved in adjudication\n"
        f"- **{len(rejected)}** candidate finding" + ("" if len(rejected) == 1 else "s")
        + " rejected as unsound during adjudication\n"
        f"- Reviewers also hunted what the audit missed: **{len(fns)} false negative"
        + ("" if len(fns) == 1 else "s") + "** found, each dispositioned"
    )

    # 9 — fix these first
    fixes = summary.get("topFixes") or []
    if fixes:
        lines = "\n".join(f"{i}. {text(t, 130)}" for i, t in enumerate(fixes[:5], 1))
        slides.append("## Fix these first\n\n" + lines)

    # 10 — not evaluated
    ne = data.get("notEvaluated") or []
    if ne:
        rows = "\n".join(f"| {cell(n.get('check'), 70)} | {cell(n.get('reason'), 60)} |" for n in ne[:6])
        extra = f"\n\n…and {len(ne) - 6} more" if len(ne) > 6 else ""
        slides.append(
            "## What this audit could not check\n\n"
            f"| Check | Reason |\n| --- | --- |\n{rows}{extra}"
        )

    # 11 — next steps
    lowest = ", ".join(DIM_LABEL.get(k, k).split(" —")[0] for k, _ in evaluated[:3]) or "—"
    slides.append(
        "## Recommended next steps\n\n"
        f"1. Fix the **{crit_high} critical/high** findings first\n"
        f"2. Address the weakest scores: {lowest}\n"
        "3. Re-run the audit after remediation to verify the numbers moved\n\n"
        "Full detail: `REPORT.md` · `REPORT.html` · technical deck"
    )
    return slides


# --------------------------------------------------------------- technical --


def deck_tech(data: dict, stats: dict | None) -> list[str]:
    meta = data.get("meta") or {}
    summary = data.get("summary") or {}
    scores = data.get("scores") or {}
    dims = scores.get("dimensions") or {}
    overall = scores.get("overall") or {}
    deps = data.get("dependencies") or []
    findings = data.get("findings") or []
    kept = kept_findings(data)
    rejected = [f for f in findings if not is_kept(f)]
    fns = data.get("falseNegatives") or []
    ne = data.get("notEvaluated") or []
    log = data.get("auditLog") or []

    slides: list[str] = []

    # 1 — title
    slides.append(
        f"# Software audit — technical review\n\n"
        f"## {cell(meta.get('target'), 90)}\n\n"
        f"{meta.get('completed') or ''} · {mode_text(meta.get('mode'))}"
    )

    # 2 — scope & method
    models = [f"Main auditor: {meta.get('mainAuditor') or '—'}"]
    models += [f"Reviewer: {r}" for r in (meta.get("reviewers") or [])]
    stats_lines = []
    if stats:
        t = stats.get("totals") or {}
        r = stats.get("ratios") or {}
        langs = sorted((stats.get("languages") or []), key=lambda e: -e.get("code", 0))[:3]
        stats_lines = [
            f"**Baseline**: {fmt_bytes((stats.get('project') or {}).get('size_bytes'))}, "
            f"{(stats.get('project') or {}).get('file_count', 0):,} files · "
            f"{t.get('lines_code', 0):,} code / {t.get('lines_doc', 0):,} doc / {t.get('lines_test', 0):,} test lines",
            f"**Test-to-code {r.get('test_to_code', 0)} · doc-to-code {r.get('doc_to_code', 0)}** · "
            "top languages: " + ", ".join(str(e.get("language")) for e in langs),
        ]
    notes = f"\n- User notes: {cell(meta.get('userNotes'), 110)}" if meta.get("userNotes") else ""
    slides.append(
        "## Scope & method\n\n"
        f"- **Mode**: {mode_text(meta.get('mode'))}\n"
        + "\n".join(f"- {cell(m, 120)}" for m in models)
        + ("\n" + "\n".join(f"- {cell(s, 130)}" for s in stats_lines) if stats_lines else "")
        + notes
    )

    # 2b — lifecycle slides (re-audit: fix verification + trend / delta: scope)
    reaudit = data.get("reaudit")
    delta = data.get("delta")
    lifecycle = str(meta.get("lifecycle") or "fresh")
    if lifecycle != "fresh":
        slides.append(
            "## Lifecycle\n\n" + {
                "fresh": "Fresh audit — full pipeline.",
                "resume": "Resumed — continued from an interrupted audit (see failures.json).",
                "re-audit": f"Re-audit — full audit plus fix verification of the previous report"
                           + (f" (`{cell(meta.get('previousReport'), 70)}`)" if meta.get("previousReport") else ""),
                "delta": "Delta audit — scoped to what changed since the recorded base"
                        + (f" `{cell(meta.get('deltaBase'), 40)}`" if meta.get("deltaBase") else ""),
            }.get(lifecycle, "—")
        )
    if reaudit:
        st = reaudit.get("summary") or {}
        rows = "\n".join(
            f"| {cell(s.get('previousId'))} | {SEV_ICON.get(s.get('severity'), '⚪')} {cell(s.get('severity'))} | "
            f"{cell(s.get('title'), 60)} | **{cell(s.get('status'))}** | {cell(s.get('currentId') or '—')} |"
            for s in reaudit.get("fixStatuses") or []
        )
        slides.append(
            "## Fix verification — previous findings vs current code\n\n"
            f"Fixed **{st.get('fixed', 0)}** · partially **{st.get('partiallyFixed', 0)}** · "
            f"still open **{st.get('notFixed', 0)}** · regressed **{st.get('regressed', 0)}** · "
            f"obsolete **{st.get('obsolete', 0)}**\n\n"
            f"| Previous | Severity | Title | Status | Now |\n| --- | --- | --- | --- | --- |\n{rows}"
        )
        trend = reaudit.get("scoreTrend") or []
        if trend:
            trows = "\n".join(
                f"| {cell(t.get('label') or t.get('dimension'), 50)} | {score_str(t.get('previous'))} | "
                f"{score_str(t.get('current'))} | {'▲' if isinstance(t.get('current'), (int, float)) and isinstance(t.get('previous'), (int, float)) and t['current'] > t['previous'] else ('▼' if isinstance(t.get('current'), (int, float)) and isinstance(t.get('previous'), (int, float)) and t['current'] < t['previous'] else '—')} |"
                for t in trend
            )
            slides.append(
                "## Score trend — previous → current\n\n"
                f"| Dimension | Previous | Current | ▲▼ |\n| --- | --- | --- | --- |\n{trows}"
            )
    if delta:
        by_status = delta.get("byStatus") or {}
        status_bits = ", ".join(f"{v} {k}" for k, v in sorted(by_status.items()))
        seams = delta.get("seams") or []
        slides.append(
            "## Delta scope\n\n"
            f"- **Range**: `{cell(delta.get('base'), 50)}` → `{cell(str(delta.get('headCommit') or ''), 12)}` — "
            f"**{delta.get('commits', '—')} commits**, **{delta.get('filesChanged', '—')} files** ({status_bits})\n"
            f"- **Impact modules** (import changed code): {cell(', '.join(str(m) for m in (delta.get('impactModules') or [])[:10]) or '—', 110)}\n"
            f"- **Seams** (changed modules importing each other): {cell(', '.join(seams[:10]) or 'none', 110)}\n"
            f"- Out of scope was **not evaluated** — full detail in `changed-files.json`"
        )

    # 3 — scorecard
    if dims:
        rows = []
        for k in DIM_ORDER:
            d = dims.get(k)
            if not isinstance(d, dict):
                continue
            icon = LABEL_ICON.get(d.get("label"), "➖")
            rows.append(
                f"| {cell(DIM_LABEL.get(k, k))} | {score_str(d.get('score'))} | {icon} {d.get('label') or '—'} |"
            )
        rows += [
            f"| {cell(DIM_LABEL.get(k, k))} | {score_str(d.get('score'))} | {LABEL_ICON.get(d.get('label'), '➖')} {d.get('label') or '—'} |"
            for k, d in sorted(dims.items()) if k not in DIM_ORDER and isinstance(d, dict)
        ]
        slides.append(
            f"## Scorecard — overall {score_str(overall.get('score'))} ({overall.get('label') or '—'})\n\n"
            f"| Dimension | Score | Label |\n| --- | --- | --- |\n" + "\n".join(rows)
        )

    # 4 — dependencies
    if deps:
        affected = [d for d in deps if d.get("vulnerabilities")]
        lines = [
            f"**{len(deps)} dependencies audited** "
            f"({sum(1 for d in deps if d.get('direct'))} direct, "
            f"{sum(1 for d in deps if not d.get('direct'))} transitive)"
        ]
        if affected:
            rows = "\n".join(
                f"| {cell(d.get('name'))} | {cell(d.get('used'))} | {cell(d.get('latest'))} | "
                f"{len(d.get('vulnerabilities'))} ({', '.join(str(v.get('severity')) for v in d.get('vulnerabilities'))[:40]}) |"
                for d in affected[:10]
            )
            lines.append(
                f"**{len(affected)} affected by known advisories:**\n\n"
                f"| Dependency | Used | Latest | Advisories |\n| --- | --- | --- | --- |\n{rows}"
            )
        else:
            lines.append("No known advisories affect the used versions.")
        slides.append("## Dependencies\n\n" + "\n\n".join(lines))

    # 5 — license concerns
    lic = dims.get("license") or {}
    concerns = lic.get("concerns") or []
    if not concerns:
        concerns = [
            {"name": d.get("name"), "spdx": (d.get("license") or {}).get("spdx"),
             "category": (d.get("license") or {}).get("category"),
             "note": (d.get("license") or {}).get("note")}
            for d in deps if d.get("concern") and (d.get("license") or {}).get("category") not in (None, "permissive")
        ]
    if concerns:
        rows = "\n".join(
            f"| {cell(c.get('name'))} | {cell(c.get('spdx'))} | {cell(c.get('category'))} | {cell(c.get('note'), 60)} |"
            for c in concerns[:10]
        )
        slides.append(
            f"## License posture — score {score_str(lic.get('score'))} ({lic.get('label') or '—'})\n\n"
            f"| Dependency | SPDX | Category | Note |\n| --- | --- | --- | --- |\n{rows}"
        )

    # 6-9 — findings by severity
    def detail_block(f: dict) -> str:
        return (
            f"{SEV_ICON.get(f.get('severity'), '⚪')} **{f.get('id')} — {cell(f.get('title'), 70)}** "
            f"({f.get('severity')} · {f.get('category')} · confidence {f.get('confidence') or '—'})\n\n"
            f"**Impact** — {cell(f.get('impact'), 150)}\n\n"
            f"**Evidence** — `{cell(f.get('evidence'), 150)}`\n\n"
            f"**Fix** — {cell(f.get('recommendation'), 150)}"
        )

    for sev in ("critical", "high"):
        group = [f for f in kept if (f.get("severity") or "info") == sev]
        for i in range(0, len(group), 2):
            chunk = group[i:i + 2]
            title = f"## {SEV_ICON.get(sev)} {sev.title()} findings" + (f" ({i // 2 + 1})" if len(group) > 2 else "")
            slides.append(title + "\n\n" + "\n\n---\n\n".join(detail_block(f) for f in chunk))

    lower = [f for f in kept if (f.get("severity") or "info") in ("medium", "low", "info")]
    if lower:
        rows = "\n".join(
            f"| {SEV_ICON.get(f.get('severity'), '⚪')} {f.get('severity')} | {cell(f.get('id'))} | "
            f"{cell(f.get('title'), 70)} | {cell(f.get('category'))} | {cell(f.get('impact'), 70)} |"
            for f in lower[:12]
        )
        extra = f"\n\n…and {len(lower) - 12} more" if len(lower) > 12 else ""
        slides.append(
            "## Medium, low & info findings\n\n"
            f"| Severity | ID | Title | Category | Impact |\n| --- | --- | --- | --- | --- |\n{rows}{extra}"
        )

    # 10 — rejected
    if rejected:
        rows = "\n".join(
            f"| {cell(f.get('id'))} | {cell(f.get('title'), 60)} | {cell(f.get('adjudicationNote'), 90)} |"
            for f in rejected
        )
        slides.append(
            "## Rejected during adjudication\n\n"
            f"| ID | Title | Why rejected |\n| --- | --- | --- |\n{rows}"
        )

    # 11 — verification
    per_reviewer: dict[str, dict[str, int]] = {}
    for f in findings:
        for v in (f.get("verdicts") or []):
            who = str(v.get("reviewer") or "reviewer")
            per_reviewer.setdefault(who, {})
            vd = str(v.get("verdict") or "?")
            per_reviewer[who][vd] = per_reviewer[who].get(vd, 0) + 1
    if per_reviewer:
        heads = ["confirmed", "adjusted", "disputed", "insufficient-evidence"]
        rows = "\n".join(
            f"| {cell(who)} | " + " | ".join(str(c.get(h, 0)) for h in heads) + " |"
            for who, c in per_reviewer.items()
        )
        agree_counts = {"confirmed": 0, "adjusted": 0, "contested": 0}
        for f in kept:
            agree_counts[agreement(f)] = agree_counts.get(agreement(f), 0) + 1
        slides.append(
            "## Verification — dual independent review\n\n"
            f"| Reviewer | confirmed | adjusted | disputed | insufficient |\n"
            f"| --- | --- | --- | --- | --- |\n{rows}\n\n"
            f"Kept findings: **{agree_counts.get('confirmed', 0)} confirmed by all**, "
            f"{agree_counts.get('adjusted', 0)} adjusted, {agree_counts.get('contested', 0)} contested → resolved"
        )

    # 12 — false negatives
    if fns:
        rows = "\n".join(
            f"| {cell(fn.get('id'))} | {SEV_ICON.get(fn.get('severity'), '⚪')} {cell(fn.get('severity'))} | "
            f"{cell(fn.get('title'), 60)} | {cell(fn.get('disposition'), 80)} |"
            for fn in fns
        )
        slides.append(
            "## False negatives found by the reviewers\n\n"
            f"| ID | Severity | Title | Disposition |\n| --- | --- | --- | --- |\n{rows}"
        )

    # 13 — not evaluated
    if ne:
        rows = "\n".join(
            f"| {cell(n.get('check'), 80)} | {cell(n.get('reason'), 70)} |" for n in ne
        )
        slides.append(
            "## Not evaluated\n\n"
            f"| Check | Reason |\n| --- | --- |\n{rows}"
        )

    # 14 — timeline
    if log:
        rows = "\n".join(
            f"| {cell(e.get('phase'))} | {cell(e.get('agent'), 40)} | {cell(e.get('summary'), 90)} |"
            for e in log
        )
        slides.append(
            "## Audit timeline\n\n"
            f"| Phase | Agent | Summary |\n| --- | --- | --- |\n{rows}"
        )

    # 15 — appendix
    appendix = [
        "## Appendix — where everything lives\n\n",
        "- `REPORT.md` / `REPORT.html` — full adjudicated report\n",
        "- `evidence/` — raw evidence per dimension\n",
        "- `scores.json` / `quality-scores.json` — score data\n",
        "- `stats.json` — quantitative baseline\n",
    ]
    if data.get("reaudit"):
        appendix.append("- `fix-status.json` — previous findings, verified against current code\n")
    if data.get("delta"):
        appendix.append("- `changed-files.json` — the delta inventory (changed files, impact scope, seams)\n")
    appendix.append("\nThis deck is **generated** by `scripts/build_deck.py` — regenerate, don't edit.")
    slides.append("".join(appendix))
    return slides


# ----------------------------------------------------------------------- main


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("data", nargs="?", default="audit-report/report-data.json", help="path to report-data.json")
    ap.add_argument("--out-dir", default=None, help="output directory (default: next to the data file)")
    args = ap.parse_args()

    data_path = Path(args.data)
    data = load_json(data_path)
    if data is None:
        fail(f"data file not found: {data_path} — the orchestrator writes it in phase 5 "
             "(schema: references/report-data.md)")
    if not isinstance(data.get("meta"), dict) or not isinstance(data.get("findings"), list):
        fail(f"{data_path} is not report data (need meta + findings) — schema: references/report-data.md")

    stats = load_json(data_path.parent / "stats.json")

    out_dir = Path(args.out_dir) if args.out_dir else data_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    exec_md = join(deck_exec(data, stats))
    tech_md = join(deck_tech(data, stats))

    exec_path = out_dir / "presentation-executive.md"
    tech_path = out_dir / "presentation-technical.md"
    exec_path.write_text(exec_md, encoding="utf-8")
    tech_path.write_text(tech_md, encoding="utf-8")

    exec_slides = exec_md.count("\n---\n")
    tech_slides = tech_md.count("\n---\n")
    print(f"wrote {exec_path} ({exec_slides} slides)")
    print(f"wrote {tech_path} ({tech_slides} slides)")
    print("render (sandbox, needs marp-cli): npx @marp-team/marp-cli "
          f"{exec_path.name} -o {exec_path.stem}.html")


if __name__ == "__main__":
    main()