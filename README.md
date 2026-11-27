# Software Audit — AI skill

A comprehensive **software audit skill for OpenCode**: an orchestrator skill that delegates
specialized audit work to a fleet of subagents and cross-verifies every finding with two
independent verifier models before anything reaches the user.

## How it runs

```
User: "Audit this project"
        │
        ▼
┌─────────────────────────────────────────────────────────────┐
│  software-audit skill (orchestrator)                        │
│                                                             │
│  Step 0  asks the user two questions:                       │
│            1. model & effort lineup (defaults below)        │
│            2. audit mode: static check or sandbox           │
│                                                             │
│  1  explore + stats-collector ── recon + baseline numbers   │
│  2  task agents ── evidence, candidate findings, scores     │
│  3  main-auditor ── synthesis → findings register           │
│  4  verifier-glm + verifier-deepseek ── independent         │
│     cross-verification (parallel, different model families) │
│  5  orchestrator ── adjudication → REPORT.md + REPORT.html  │
└─────────────────────────────────────────────────────────────┘
```

## Default model lineup

| Role | Agent | Model | Effort |
| ---- | ----- | ----- | ------ |
| Main auditor | `main-auditor` | `anthropic/claude-fable-5-2#high` (Claude Fable 5.2) | high |
| Verifier | `verifier-glm` | `openrouter/~z-ai/glm-latest#max` (GLM Latest) | max |
| Verifier | `verifier-deepseek` | `openrouter/~deepseek/deepseek-pro-latest#max` (DeepSeek Pro Latest) | max |

The startup question lets the user accept these defaults or name replacements. A custom
answer is an explicit model request, resolved to exact IDs via the models tool — never guessed.

The auditor and the verifiers are deliberately **different model families**: verification is
a genuine second opinion, not an echo.

## Audit modes

- **Static check** — read-only analysis. No installs, no builds, no execution of the audited
  software. Checks that need execution are reported as *not evaluated (static mode)*.
- **Sandbox audit** — additionally installs dependencies, builds, runs tests, and executes
  the software inside this sandbox to verify findings empirically. Always contained: nothing
  leaves the sandbox, no real credentials, every run time-boxed.

## Layout

```
software_audit/
├── README.md                              ← you are here
└── .opencode/
    ├── agents/                            ← the subagents
    │   ├── main-auditor.md                Claude Fable 5.2 high — analysis & synthesis
    │   ├── verifier-glm.md                GLM Latest max — adversarial verification
    │   ├── verifier-deepseek.md           DeepSeek Pro Latest max — adversarial verification
    │   ├── stats-collector.md             inherits session model — quantitative baseline
    │   └── dependency-auditor.md          inherits session model — tools & libraries + scores
    └── skills/
        └── software-audit/
            ├── SKILL.md                   ← the orchestrator skill (entry point)
            ├── references/
            │   ├── models.md              model lineup & override rules
            │   ├── modes.md               static vs. sandbox definitions
            │   ├── orchestration.md       phases, registry, finding/verdict formats, report layout
            │   ├── report-data.md         JSON schema for the interactive report data
            │   ├── stats.md               JSON schema + definitions for the quantitative baseline
            │   └── deps.md                deps-data/scores schemas, license categories, scoring formulas
            ├── scripts/
            │   ├── build_report.py        builds REPORT.html from report-data.json (stdlib only)
            │   ├── collect_stats.py       collects the baseline: size, LOC/doc/test, per language
            │   └── score_dependencies.py  scores the dependency data: freshness, vulnerability, license
            └── assets/
                └── report-template.html   self-contained interactive report template
```

## Using it

- **From this folder**: OpenCode discovers `.opencode/skills/` and `.opencode/agents/`
  automatically when run here — just ask for a software audit.
- **In another project**: copy `.opencode/skills/software-audit/` and `.opencode/agents/`
  into that project's `.opencode/`, or install them globally under
  `~/.config/opencode/skills/` and `~/.config/opencode/agents/`.
- **In a session**: mention `@software-audit` in the prompt, or just ask to "audit this
  project" — the skill is advertised by its description and loaded when relevant.

Shared audit state (context, evidence, findings, verdicts, final report) lives in
`audit-report/` under the session working directory. Phase 1 also collects the
**quantitative baseline** (`stats.json` / `stats.md`: total size, lines of code /
documentation / test, per language) — every later score is computed against these
numbers. Two final deliverables:
`REPORT.md` (the full markdown report) and `REPORT.html` (an interactive report —
dashboard, verification agreement, filterable findings explorer, audit timeline —
built from `report-data.json` by `scripts/build_report.py`).

## Status

Built so far (step-by-step construction, in progress):

- ✅ Orchestrator skill with the two startup questions (model lineup, audit mode)
- ✅ Model-role agents: `main-auditor`, `verifier-glm`, `verifier-deepseek`
- ✅ Orchestration framework: phases, finding/verdict formats, report layout
- ✅ Interactive HTML report — dashboard, severity/category charts, verification
  agreement, filterable findings explorer, audit timeline (`scripts/build_report.py`)
- ✅ Quantitative baseline — `stats-collector` agent + `scripts/collect_stats.py`:
  total size, LOC / doc / test lines, per language → `audit-report/stats.json` + `stats.md`
- ✅ Dependency & tooling audit — `dependency-auditor` agent: versions (static vs.
  installed), latest, advisories, licenses → `deps-data.json`, scored by
  `scripts/score_dependencies.py` → **freshness / vulnerability / license scores** → `scores.json`,
  rendered as the Scores section + dependency table in the HTML report
- ⏳ **Task subagents** (one per audit dimension — security, dependencies, licensing, …)
  are added next, step by step (`stats-collector` was the first; scoring rules anchor
  against its baseline)

The finding and verdict formats are defined both in
`references/orchestration.md` (canonical) and in the agent system prompts — keep them in
sync when editing either.