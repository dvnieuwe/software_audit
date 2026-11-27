# quality.md — documentation, code quality, tests & AI-readiness audit

Four task agents (phase 2) cover the seven quality dimensions. Data flows like the dependency scores: **agents gather evidenced data into JSON, scripts compute every score**.

```
documentation-auditor ──► audit-report/docs-data.json ─┐
code-quality-auditor ────► quality-data.json ◄── scripts/analyze_code.py → analysis.json
test-coverage-auditor ──► tests-data.json ────────────┤   (orchestrator runs after phase 2)
ai-readiness-auditor ──► ai-data.json ────────────────┤
audit-report/stats.json (phase 1 baseline) ───────────┤
                                                      ▼
                        scripts/score_quality.py → audit-report/quality-scores.json
```

The orchestrator runs `score_quality.py` **once, after all task agents finish** (single writer, no races — unlike the dependency scores, which the dependency-auditor scores itself in phase 2). Schemas below; formulas are implemented in `score_quality.py` and listed here — keep in sync.

## docs-data.json — documentation-auditor

```jsonc
{
  "schema": "software-audit/docs@1",
  "generated": "ISO", "target": "…", "mode": "static | sandbox",
  "functional": { "rating": 0-10, "files": ["README.md", "docs/usage.md"] },
    // user-facing docs: setup, usage, examples, changelog — rating evidence-backed
  "technical": { "rating": 0-10, "files": ["docs/architecture.md", "docs/adr/…"] },
    // architecture, ADRs, API reference, dev setup, comment quality in top files
  "claims": {
    "checked": 14, "matching": 12,
    "mismatches": [ { "claim": "npm run build", "location": "README.md:23",
                      "actual": "script missing from package.json", "severity": "major | minor" } ]
  },
  "completeness": {
    "described": 20, "implemented": 17,
    "undocumentedImplemented": [ { "name": "plugin loader", "evidence": "src/plugins:1" } ]
  },
  "notes": ["…"]
}
```

Rules: ratings are **evidence-backed** — the notes/evidence file must justify every rating with concrete examples; checkable claims are concrete (commands, flags, endpoints, env vars, file paths, versions); completeness counts *capabilities described in docs* verified against the code, both directions.

## quality-data.json — code-quality-auditor

Built from `scripts/analyze_code.py` output (`analysis.json`, written by the agent run) plus judgment:

```jsonc
{
  "schema": "software-audit/quality@1",
  "generated": "ISO", "target": "…", "mode": "…",
  "functions": { "total": 41, "long": 3, "threshold": 50 },   // from analysis.json
  "duplication": { "linesInvolved": 812, "codeLines": 13000 },  // from analysis.json
  "qualityRating": 0-10,   // craftsmanship: naming, error handling, dead code, structure
  "qualityNotes": ["evidence-backed observations"],
  "patterns": {
    "assessed": true,        // false → the patterns dimension is *not evaluated*
    "used":     [ { "name": "repository", "where": "src/db/repo.py", "appropriate": true } ],
    "anti":     [ { "name": "god class", "where": "src/core.py", "severity": "major | moderate | minor", "note": "…" } ],
    "missing":  [ { "name": "input validation layer", "why": "…", "severity": "major | moderate | minor" } ]
  },
  "notes": ["…"]
}
```

`analyze_code.py` measures duplication (repeated windows of normalized code lines), long functions (Python via indentation, C-like via keyword/brace tracking — heuristic), and long files. The agent reviews its output, reruns with `--exclude` if vendored code distorts it, and only then transcribes the numbers.

## tests-data.json — test-coverage-auditor

```jsonc
{
  "schema": "software-audit/tests@1",
  "generated": "ISO", "target": "…", "mode": "…",
  "coverage": { "pct": 72.5, "tool": "pytest --cov", "captured": "TOTAL … 72%" },
    // sandbox mode only — null in static mode (approximation used instead)
  "criticalGaps": [ { "area": "auth token expiry", "evidence": "src/auth/tokens.py:31 — no test touches it",
                      "why": "security-sensitive path" } ],
  "testQualityRating": 0-10,   // assertion quality, isolation, determinism, fixtures
  "suite": { "passed": 120, "failed": 2, "skipped": 1 },   // optional, sandbox mode
  "notes": ["…"]
}
```

Static mode: no suite run — the score approximates via the stats baseline (`test_to_code`) blended with the agent's quality rating; say so in the notes. Sandbox mode: install per lockfile, run the suite (time-boxed), capture coverage when tooling exists (`pytest --cov`, `jest --coverage`, `go test ./... -cover`).

## ai-data.json — ai-readiness-auditor

```jsonc
{
  "schema": "software-audit/ai@1",
  "generated": "ISO", "target": "…", "mode": "…",
  "core":  [ { "name": "agent instructions file", "present": true, "evidence": "AGENTS.md" } ],
  "nice":  [ { "name": "ADRs", "present": false, "evidence": "no docs/adr" } ],
  "notes": ["…"]
}
```

Checklist (adjust per repo, keep every item evidence-backed):

- **core** — agent instructions file (AGENTS.md / CLAUDE.md / equivalent); agent skills or commands (.opencode/, .claude/skills, prompt templates); LLM-navigable docs (llms.txt, docs index, doc structure a fresh agent can follow); deterministic task entry points (Makefile / justfile / package.json scripts — runnable without human judgment); discoverable structure (manifests, config, entry points at expected places); instrumentation for agents (MCP servers, hooks, lint/format/test wiring agents can rely on).
- **nice** — ADRs/design docs; examples directory; comments explaining *why*; .editorconfig / tool configs; seed/demo scripts; small testable modules.

## scores — formulas

All scores 0–10 (10 best). Labels: `good` ≥ 8.5, `ok` ≥ 7, `attention` ≥ 5, `poor` < 5, `not evaluated` when the data is missing. None-values drop out of weighted mixes and reweight the rest.

| Dimension | Formula |
| --- | --- |
| `documentation` | 0.5 × doc-ratio points + 0.25 × functional rating + 0.25 × technical rating. Doc-ratio points from `stats.json` `doc_to_code`: ≥ .25→10, ≥ .10→7, ≥ .03→4, > 0→2, 0→0 |
| `doc-code-match` | 10 × matching / checked, when ≥ 3 claims were checked |
| `completeness` | 10 × implemented / described, when ≥ 1 described capability |
| `code-quality` | 0.25 × long-function points + 0.25 × duplication points + 0.5 × craftsmanship rating. Long-function points from long/total: 0→10, ≤ .05→8, ≤ .15→6, ≤ .30→4, else 2. Duplication points from duplicated/code lines: ≤ .01→10, ≤ .03→8, ≤ .07→6, ≤ .12→4, else 2 |
| `patterns` | 10 − deductions; anti-patterns: major −2, moderate −1, minor −0.4; missing patterns: major −1, moderate −0.5, minor −0.2; floor 0. `assessed: false` → not evaluated |
| `test-coverage` | coverage run exists: coverage% / 10 − min(2, 0.5 × critical gaps). Otherwise (static): 0.6 × test-ratio points (≥ .5→8, ≥ .25→6, ≥ .1→4, > 0→2, 0→0 from `stats.json` `test_to_code`) + 0.4 × test-quality rating |
| `ai-readiness` | 0.7 × core-present ratio + 0.3 × nice-present ratio (×10) |

`overall` = mean of the evaluated dimensions. A dimension whose agent data file is missing is **not evaluated** — the stats baseline only *modulates* dimensions whose agent actually ran (documentation needs at least one agent rating; test-coverage needs `tests-data.json`). **Never recompute or adjust scores by hand** — wrong-looking score means wrong data: fix the data file and rerun. Reviewers re-derive by re-running `score_quality.py` on the same audit dir.

## Phase 5 assembly

`report-data.json`'s `scores` merges both score files (rules in `references/report-data.md`): `dimensions` = union of `scores.json` (dependency) + `quality-scores.json` (quality); `overall` = mean of **all** evaluated dimensions, rounded to 1 decimal, labeled with the same thresholds. The dependency `dependencies` rows come from `scores.json` as before.

## Verification

1. Re-run `score_quality.py <audit-dir>` → identical scores.
2. Spot-check the data: do the ratings have evidence? are the claim checks real? is the coverage number from actual tool output? do the duplication/long-function numbers match `analysis.json`?
3. Challenge judgment calls (ratings, pattern severities, gap criticality) with counter-evidence — the formulas are deterministic, the inputs are not.