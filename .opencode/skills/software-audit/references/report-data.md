# report-data.json — schema for the interactive report

`audit-report/report-data.json` is the machine-readable mirror of `REPORT.md`: the adjudicated findings with their full verification trails, plus the audit's scope and process. It drives the interactive HTML report (`audit-report/REPORT.html`).

The orchestrator writes it in **phase 5**, after `REPORT.md`. Build the HTML with (script path relative to this skill's directory):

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
    "started": "ISO-8601 date",
    "completed": "ISO-8601 date",
    "mainAuditor": "model ref, e.g. anthropic/claude-fable-5-2#high",
    "verifiers": ["model ref", "..."],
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
      "category": "security | dependencies | code-quality | licensing | secrets | build | runtime | other",
      "confidence": "high | medium | low",
      "evidence": "path:line / lock entry / command + output — plain text, backticks for code",
      "impact": "what an attacker or breakage gains, concretely",
      "recommendation": "the fix, actionable",
      "modeNote": "optional — e.g. 'runtime behavior not evaluated (static mode)'",
      "verdicts": [
        {
          "verifier": "verifier-glm",
          "model": "openrouter/~z-ai/glm-latest#max",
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
      "source": "verifier-glm | verifier-deepseek",
      "severity": "…",
      "title": "short title",
      "evidence": "…",
      "disposition": "accepted as AUD-XX after verification by the other verifier | rejected, because …"
    }
  ],
  "notEvaluated": [
    { "check": "what was not evaluated", "reason": "static mode | missing tooling | …" }
  ],
  "auditLog": [
    { "phase": "recon | task audits | synthesis | verification | report",
      "agent": "explore | <agent id> | orchestrator",
      "model": "model ref — optional",
      "summary": "one line" }
  ]
}
```

Only `meta` and `findings` are required; every other section may be an empty array.

## Field rules

- **findings** — every register finding from `REPORT.md`, *including rejected ones* (`adjudication: "rejected"`). The HTML separates them; the dashboard counts only kept findings (`confirmed` + `adjusted`).
- **verdicts** — one entry per verifier, transcribed from `verdicts-glm.md` / `verdicts-deepseek.md`. Keep `verdict` and `severityCheck` verbatim; shorten `notes` only where necessary to stay readable.
- **adjudication** — `confirmed` (kept as-is), `adjusted` (kept, details changed after verification), or `rejected` (dropped after adjudication). `adjudicationNote` is required for `adjusted` and `rejected` — it is the audit's paper trail for disagreements.
- **Text fields are plain text.** Backticks mark inline code; the template escapes everything — no HTML/Markdown in the data.
- **falseNegatives** — only the FNs the final report documents, with their final disposition.
- **notEvaluated** — every check skipped because of the mode (`reason: "static mode"`) or missing tooling; feeds the "Not evaluated" table.
- **auditLog** — one entry per phase as it actually ran (`agent` + `model` used); feeds the timeline.

## What the HTML report shows

- **Summary** — stat tiles, the headline, fix-these-first list, severity donut.
- **Insights** — findings by category, verification-agreement breakdown across the two verifiers.
- **Findings explorer** — search, filter (severity, category, adjudication), sort, expandable cards with impact, evidence, recommendation, the per-verifier verdict trail, and the adjudication note.
- **False negatives**, **Not evaluated**, **Models & mode**, and the **audit timeline**.

Everything is inlined in one file: it opens offline, from `file://`, with no network access and no external assets.

## Verification

1. Run `build_report.py` — it fails loudly on invalid JSON or a missing `meta`/`findings`.
2. Cross-check the HTML headline numbers against `REPORT.md`: same total findings, same severity counts, same rejected count.
3. Confirm the two reports agree before pointing the user at `audit-report/REPORT.html`.