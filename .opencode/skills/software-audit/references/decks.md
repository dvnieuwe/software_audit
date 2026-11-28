# decks.md — MARP presentation decks

Two presentation decks are generated from the **same data** as `REPORT.md` / `REPORT.html`: `audit-report/report-data.json` (schema: `references/report-data.md`), plus `stats.json` from the same directory when present (baseline numbers for the technical deck).

```
audit-report/report-data.json (+ stats.json)
        │
        └── python3 <skill-dir>/scripts/build_deck.py audit-report/report-data.json
                ├── presentation-executive.md    ~10 slides  — key findings for executive management
                └── presentation-technical.md    ~15-20 slides — depth for technical leadership
```

The orchestrator builds both in **phase 5**, right after `REPORT.md` / `report-data.json` / `REPORT.html`.

## Executive deck — `presentation-executive.md`

Decision-oriented: what happened, how bad it is, what to do. Minimal jargon, no code paths, severity icons instead of tables where possible.

1. Title — target, date, mode, **overall score**
2. Executive summary — headline, risk, findings count, critical/high, overall score
3. Weakest areas — the 5 lowest evaluated dimensions
4. Highest-risk findings — critical + high, title + plain-language impact
5. Other findings — medium and below, compact
6. Where the issues are — severity + category distribution
7. How much you can trust this audit — dual independent review, agreement, rejected, false negatives
8. Fix these first — `summary.topFixes`
9. What this audit could not check — not-evaluated table
10. Recommended next steps — fix criticals, address weakest scores, re-run

## Technical deck — `presentation-technical.md`

Depth for engineering leadership: how the audit ran, all the numbers, evidence per finding.

1. Title · 2. Scope & method (mode, model lineup, baseline stats) · 3. Full scorecard (13 dimensions) · 4. Dependencies & advisories · 5. License posture & concerns · 6+. Findings by severity — critical/high with evidence + fix, medium/low/info compact · 10. Rejected findings + why · 11. Verification — per-reviewer verdict counts, agreement · 12. False negatives + dispositions · 13. Not evaluated · 14. Audit timeline · 15. Appendix (file index)

## Rules

1. **Decks are generated, never hand-written** — the same data drives every output, so all three reports always agree. To change a deck, change `report-data.json` (or the script) and regenerate.
2. **Cross-check before presenting**: same total findings, same severity counts, same scores as `REPORT.md`.
3. **Rendering** needs marp-cli (an install) — **sandbox mode only**: `npx @marp-team/marp-cli presentation-executive.md -o presentation-executive.html` (also `--pptx` / `--pdf`), time-boxed. In **static mode** the `.md` files are the deliverable — they render in VS Code (Marp extension) or any Marp renderer; generation itself is stdlib-only and always works.
4. Tables escape pipes and truncate long text (`…`) so slides stay inside the 16:9 frame; the full untruncated text lives in `REPORT.md`.

## Verification

1. Run `build_deck.py` again on the same data → identical decks (deterministic).
2. Spot-check headline numbers against `REPORT.md` / `REPORT.html` — they share the source by construction.
3. If a slide looks wrong, the data is wrong: fix `report-data.json` and regenerate all outputs — never the deck alone.