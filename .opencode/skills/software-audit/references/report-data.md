# report-data.json — schema for the interactive report

`audit-report/report-data.json` is the machine-readable mirror of `REPORT.md`: the adjudicated findings with their full verification trails, plus the audit's scope and process. It drives the interactive HTML report (`audit-report/REPORT.html`).

The orchestrator writes it in **phase 5**, after `REPORT.md`. It drives both the interactive HTML report (`audit-report/REPORT.html`) and the MARP presentation decks (`presentation-executive.md` / `presentation-technical.md` — outlines & rules: `references/decks.md`). Build the HTML with (script path relative to this skill's directory):

```
python3 scripts/build_report.py audit-report/report-data.json audit-report/REPORT.html
```

- The script needs only the Python 3 standard library — no installs, so it also works in **static mode**.
- The template is `assets/report-template.html`; the script injects the JSON over the `/*__AUDIT_DATA__*/null` marker.
- **Never hand-write `REPORT.html`.** If Python is genuinely unavailable, copy the template and replace that single marker with the JSON text — same result, still data-driven.

## Schema

```jsonc
{
  "meta": {
    "target": "string — path(s) / repo audited",
    "mode": "static | sandbox",
    "lifecycle": "fresh | resume | re-audit | delta — optional, omitted means fresh",
    "started": "ISO-8601 date",
    "completed": "ISO-8601 date",
    "mainAuditor": "model ref, e.g. openrouter/~z-ai/glm-latest#high",
    "reviewers": ["model ref", "..."],
    "goals": ["the user's priority areas, verbatim from step 0 — e.g. 'Security & attack surface'"],
    "depth": "full | quick scan — optional, omitted means full",
    "auditedRevision": "commit short + branch, or tree fingerprint — verbatim from revision.json",
    "previousReport": "path to the previous run's report-data.json — re-audit / delta only",
    "deltaBase": "base revision the delta starts from — delta only",
    "userNotes": "string — optional"
  },
  "summary": {
    "overallRisk": "critical | high | medium | low | clean",
    "headline": "one sentence",
    "topFixes": ["fix", "fix", "fix"]
  },
  "findings": [
    {
      "id": "AUD-01",
      "title": "short title",
      "severity": "critical | high | medium | low | info",
      "category": "security | dependencies | code-quality | documentation | tests | licensing | secrets | build | runtime | stability | cicd | performance | accessibility | compliance | observability | ai-readiness | other",
      "confidence": "high | medium | low",
      "evidence": "path:line / lock entry / command + output — plain text, backticks for code",
      "impact": "what an attacker or breakage gains, concretely",
      "recommendation": "the fix, actionable",
      "modeNote": "optional — e.g. 'runtime behavior not evaluated (static mode)'",
      "verdicts": [
        {
          "reviewer": "reviewer1",
          "model": "openrouter/~deepseek/deepseek-pro-latest#high",
          "verdict": "confirmed | adjusted | disputed | insufficient-evidence",
          "severityCheck": "agree | 'should be <severity>, because …' — optional",
          "notes": "optional"
        }
      ],
      "adjudication": "confirmed | adjusted | rejected",
      "adjudicationNote": "how a dispute was resolved — required when adjudication is adjusted or rejected"
    }
  ],
  "falseNegatives": [
    {
      "id": "FN-1",
      "source": "reviewer1 | reviewer2",
      "severity": "…",
      "title": "short title",
      "evidence": "…",
      "disposition": "accepted as AUD-XX after verification by the other reviewer | rejected, because …"
    }
  ],
  "notEvaluated": [
    { "check": "what was not evaluated", "reason": "static mode | out of scope (quick scan) | delta scope | agent failed | missing tooling | …" }
  ],
  "reaudit": {
    "schema-note": "re-audit only — transcribed from fix-status.json (phase 3) + both reports' scores; omitted in every other lifecycle",
    "previous": { "report": "audit-report-prev-…/report-data.json", "completed": "ISO",
                  "overallRisk": "high", "resumed": false },
    "summary": { "fixed": 3, "partiallyFixed": 1, "notFixed": 4, "regressed": 0, "obsolete": 1 },
    "fixStatuses": [
      { "previousId": "AUD-01", "title": "SQL injection in fetch_task", "severity": "high",
        "status": "fixed | partially-fixed | not-fixed | regressed | obsolete",
        "evidence": "storage/db.py:51 — parameterized; repro re-run, no injection",
        "currentId": "AUD-03 | null" }
    ],
    "scoreTrend": [
      { "dimension": "documentation", "label": "Documentation quality",
        "previous": 6.5, "current": 7.2,
        "previousLabel": "attention", "currentLabel": "ok" }
    ]
  },
  "delta": {
    "schema-note": "delta only — copied verbatim from changed-files.json; omitted in every other lifecycle",
    "base": "rev spec", "baseCommit": "…", "headCommit": "…",
    "commits": 12, "filesChanged": 18,
    "byStatus": { "added": 3, "modified": 12, "deleted": 3 },
    "topDirs": [ { "dir": "web", "files": 9 } ],
    "impactModules": ["storage", "core"],
    "seams": ["core → storage"],
    "scopeNote": "one sentence — what this delta audit covered and what it deliberately did not"
  },
  "scores": {
    "schema-note": "assembled in phase 5: dimensions = scores.json (dependency) ∪ quality-scores.json (quality); overall = mean of all evaluated dimensions",
    "dimensions": {
      "freshness":     { "score": 7.9, "label": "…", "detail": "…", "status_counts": { } },
      "vulnerability": { "score": 6.0, "label": "…", "detail": "…", "by_severity": { }, "affected": [ ] },
      "license":       { "score": 8.5, "label": "…", "detail": "…", "by_category": { }, "concerns": [ ] },
      "documentation":  { "score": 7.0, "label": "…", "detail": "…" },
      "doc-code-match": { "score": 8.6, "label": "…", "detail": "…" },
      "completeness":   { "score": 8.5, "label": "…", "detail": "…" },
      "code-quality":   { "score": 6.5, "label": "…", "detail": "…" },
      "patterns":       { "score": 7.2, "label": "…", "detail": "…" },
      "test-coverage":  { "score": 5.5, "label": "…", "detail": "…" },
      "ai-readiness":   { "score": 4.0, "label": "…", "detail": "…" },
      "build-instructions": { "score": 4.5, "label": "…", "detail": "…" },
      "ci-cd":         { "score": 6.8, "label": "…", "detail": "…" },
      "security":      { "score": 6.9, "label": "…", "detail": "…" },
      "performance":   { "score": 6.0, "label": "…", "detail": "…" },
      "architecture":  { "score": 7.3, "label": "…", "detail": "…" },
      "compliance":    { "score": 5.5, "label": "…", "detail": "…" },
      "observability": { "score": 4.2, "label": "…", "detail": "…" },
      "accessibility": { "score": null, "label": "not evaluated", "detail": "not applicable — CLI tool, no UI" }
    },
    "overall": { "score": 6.9, "label": "…", "detail": "mean of the evaluated dimensions" }
  },
  "dependencies": [
    {
      "name": "flask", "ecosystem": "pip", "type": "library", "direct": true,
      "used": "2.28.0", "resolution": "lockfile", "latest": "3.1.0",
      "freshness": { "status": "major-behind", "points": 3 },
      "vulnerabilities": [ { "id": "CVE-…", "severity": "high", "fixedIn": "…", "source": "osv" } ],
      "license": { "spdx": "BSD-3-Clause", "category": "permissive", "source": "registry", "note": null },
      "concern": false
    }
  ],
  "auditLog": [
    { "phase": "recon | stats | task audits | synthesis | verification | report",
      "agent": "explore | <agent id> | orchestrator",
      "model": "model ref — optional",
      "summary": "one line" }
  ]
}
```

Only `meta` and `findings` are required; every other section may be an empty array.

## Field rules

- **findings** — every register finding from `REPORT.md`, *including rejected ones* (`adjudication: "rejected"`). The HTML separates them; the dashboard counts only kept findings (`confirmed` + `adjusted`).
- **verdicts** — one entry per reviewer, transcribed from `verdicts-reviewer1.md` / `verdicts-reviewer2.md`. Keep `verdict` and `severityCheck` verbatim; shorten `notes` only where necessary to stay readable.
- **adjudication** — `confirmed` (kept as-is), `adjusted` (kept, details changed after verification), or `rejected` (dropped after adjudication). `adjudicationNote` is required for `adjusted` and `rejected` — it is the audit's paper trail for disagreements.
- **Text fields are plain text.** Backticks mark inline code; the template escapes everything — no HTML/Markdown in the data.
- **summary.overallRisk is derived by rule, never by feel.** Take the kept findings (`adjudication` is `confirmed` or `adjusted`) and report the **highest severity among them**:

  | Kept findings include… | overallRisk |
  | --- | --- |
  | any `critical` | `critical` |
  | any `high` (no critical) | `high` |
  | any `medium` (no high/critical) | `medium` |
  | any `low` (no above) | `low` |
  | none, or only `info` | `clean` |

  `info` findings never raise the risk level; rejected findings never count. `scripts/check_report.py` re-derives this and fails the report on a mismatch — fix the data or the finding severities, never the rule.
- **falseNegatives** — only the FNs the final report documents, with their final disposition.
- **notEvaluated** — every check skipped because of the mode (`reason: "static mode"`), missing tooling, a quick-scan scope cut (`reason: "out of scope (quick scan)"`), a delta scope cut (`reason: "delta scope"`), or an agent that failed after its retry (`reason: "agent failed"`); feeds the "Not evaluated" table. The reasons are distinct on purpose — they say different things about the audit's honesty.
- **meta.lifecycle** — `fresh` (default when omitted), `resume`, `re-audit`, or `delta`. `meta.auditedRevision` / `previousReport` / `deltaBase` are copied verbatim from `revision.json` / `plan.json`.
- **reaudit** — re-audit only, omitted otherwise. `fixStatuses` transcribes `fix-status.json` (the synthesis-merged version, with `currentId` links); `summary` counts the statuses (they must sum to the previous kept-findings count); `scoreTrend` carries **both reports' dimension values verbatim** — previous from the previous report-data.json, current from this audit's scores. The displayed difference is arithmetic on copied values, never a recomputed score.
- **delta** — delta only, omitted otherwise. Every number is copied verbatim from `audit-report/changed-files.json` — no recomputation, no rounding.
- **scores** — assembled by the orchestrator in phase 5: `dimensions` = union of `audit-report/scores.json` (dependency: freshness / vulnerability / license — from `scripts/score_dependencies.py`, formulas in `references/deps.md`) and `audit-report/quality-scores.json` (quality: the fifteen dimensions of `references/quality.md` — documentation, doc-code-match, completeness, code-quality, patterns, test-coverage, ai-readiness, build-instructions, ci-cd, security, performance, architecture, accessibility, compliance, observability — from `scripts/score_quality.py`); `overall` = mean of **all** evaluated dimension scores, rounded to 1 decimal, labeled with the shared thresholds (≥ 8.5 good, ≥ 7 ok, ≥ 5 attention, < 5 poor, else `not evaluated`). Per-dimension values are copied **verbatim** — never recompute or adjust them; a mismatch means data was faked, and the HTML shows them from here. The section may be omitted when no scoring ran; then the HTML renders a "no scores" note instead.
- **dependencies** — the enriched per-dependency rows from `scores.json` (`name`, `ecosystem`, `type`, `direct`, `used`, `resolution`, `latest`, `freshness.status/points`, `vulnerabilities`, `license`, `concern`). Copy them verbatim — the Scores section's dependency table renders from here. Schemas, lookup rules, and formulas: `references/deps.md`.
- **auditLog** — one entry per phase as it actually ran (`agent` + `model` used); feeds the timeline.

## Consistency checker — check_report.py

Phase 5 transcribes `findings-draft.md` + both verdict files into this file by hand — the last unverified hop in the pipeline. `scripts/check_verdicts.py` gates the verdicts; **`scripts/check_report.py` gates the report**. Run it immediately after writing `report-data.json`, before building the HTML or the decks:

```
python3 <skill-dir>/scripts/check_report.py audit-report
        → audit-report/report-consistency.json    (exit 0 = consistent, 1 = problems)
```

It machine-checks, deterministically:

- **register ↔ report id sets** — every register finding present exactly once (missing/orphan/duplicate), so nothing the reviewers verified vanishes at transcription and nothing unverified appears;
- **severity** — a *confirmed* finding keeps its register severity (adjusted findings may change; their `adjudicationNote` is the trail);
- **verdict trail** — exactly one verdict entry per reviewer per finding, and each entry's value equals what that reviewer wrote in its own verdict file;
- **adjudication** — enum-clean, and `adjudicationNote` present for every `adjusted`/`rejected`;
- **overallRisk** — re-derived by the rule above;
- **scores.overall** — recomputed as the mean of the evaluated dimensions, 1 decimal, plus the label thresholds;
- **re-audit section** — summary counts sum to the fix-statuses *and* to the previous report's kept-findings count; score-trend values copied verbatim from both reports; `currentId` links resolve;
- **delta section** — `commits` / `filesChanged` / `byStatus` / `baseCommit` copied verbatim from `changed-files.json` when it is present.

The exit must be **0** before the report is published; `report-consistency.json` is part of the audit trail and cited in the report's method section. A report that cannot be shown to agree with its register and verdicts is not a report — fix `report-data.json` and re-run.

## What the HTML report shows

- **Summary** — stat tiles, the headline, fix-these-first list, severity donut, and the overall-score badge when scores exist.
- **Scores** — one card per dimension (dependency + quality) with its detail line, the overall score, and the searchable dependency table (used vs latest, freshness, advisories, license, concern flags). Skips itself with a note when `scores` is absent.
- **Fix verification** (re-audit) — per-status count tiles, the previous-findings table (previous ID, status, evidence, current link), and the score-trend table with up/down arrows.
- **Delta scope** (delta) — base → head, commits, files by status, impact modules, seams — the scope card every delta finding must be read against.
- **Insights** — findings by category, verification-agreement breakdown across the two reviewers.
- **Findings explorer** — search, filter (severity, category, adjudication), sort, expandable cards with impact, evidence, recommendation, the per-reviewer verdict trail, and the adjudication note.
- **False negatives**, **Not evaluated**, **Models & mode** (which also shows the audit's lifecycle, goals, and depth when present), and the **audit timeline**.

Everything is inlined in one file: it opens offline, from `file://`, with no network access and no external assets.

## Verification

1. Run `build_report.py` — it fails loudly on invalid JSON or a missing `meta`/`findings`.
2. Run `check_report.py` — exit 0: the report agrees with its register and verdict files (see the consistency-checker section above).
3. Cross-check the HTML headline numbers against `REPORT.md`: same total findings, same severity counts, same rejected count.
4. Confirm the two reports agree before pointing the user at `audit-report/REPORT.html`.