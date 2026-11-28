# Software Audit — AI skill

A comprehensive **software audit skill for OpenCode**: an orchestrator skill that delegates
specialized audit work to a fleet of subagents and cross-verifies every finding with two
independent reviewer models before anything reaches the user.

## How it runs

```
User: "Audit this project"
        │
        ▼
┌─────────────────────────────────────────────────────────────┐
│  software-audit skill (orchestrator)                        │
│                                                             │
│  Step 0  asks the user four questions (one prompt):         │
│            1. goals & priority areas — tailors the audit    │
│            2. depth: quick scan or full audit               │
│            3. model & effort lineup (defaults below)        │
│            4. audit mode: static check or sandbox           │
│                                                             │
│  1  explore + stats-collector ── recon + baseline numbers   │
│  2  task agents ── evidence, candidate findings, scores     │
│  3  main-auditor ── synthesis → findings register           │
│  4  reviewer1 + reviewer2 ── independent cross-review       │
│     cross-verification (parallel, different model families) │
│  5  orchestrator ── adjudication → REPORT.md + REPORT.html  │
└─────────────────────────────────────────────────────────────┘
```

## Default model lineup

| Role | Agent | Model | Effort |
| ---- | ----- | ----- | ------ |
| Main auditor | `main-auditor` | `openrouter/~z-ai/glm-latest#high` (GLM Latest) | high |
| Reviewer 1 | `reviewer1` | `openrouter/~deepseek/deepseek-pro-latest#high` (DeepSeek Pro Latest) | high |
| Reviewer 2 | `reviewer2` | `openrouter/qwen/qwen3.8-flash#high` (Qwen3.8 Flash) | high |

The startup question lets the user accept these defaults or name replacements. A custom
answer is an explicit model request, resolved to exact IDs via the models tool — never guessed.

The auditor and the reviewers are deliberately **different model families**: their cross-check
is a genuine second opinion, not an echo.

## Audit modes

- **Static check** — read-only analysis. No installs, no builds, no execution of the audited
  software. Checks that need execution are reported as *not evaluated (static mode)*.
- **Sandbox audit** — additionally installs dependencies, builds, runs tests, and executes
  the software inside this sandbox to verify findings empirically. Always contained: nothing
  leaves the sandbox, no real credentials, every run time-boxed.

## Tailoring

Step 0 asks *why* before *how*: the **goals** (security? release readiness?
maintainability? dependencies? performance? — or full spectrum) set where the agents dig
deepest and what the report's fix-first list leads with, and the **depth** picks a
**quick scan** (risk core — security, dependencies, code quality — plus the priority
areas; everything else reported as *out of scope*) or a **full audit** (the whole fleet).
Either way the tailoring changes emphasis, never the facts: severities, confidences, and
scores stay evidence-based, and every finding still passes both reviewers.

## Layout

```
software_audit/
├── README.md                              ← you are here
├── tests/                                 ← end-to-end fixture + regression suite (tests/README.md)
└── .opencode/
    ├── agents/                            ← the subagents
    │   ├── main-auditor.md                GLM Latest high — analysis & synthesis
    │   ├── reviewer1.md                   DeepSeek Pro Latest high — adversarial review
    │   ├── reviewer2.md                   Qwen3.8 Flash high — adversarial review
    │   ├── stats-collector.md             inherits session model — quantitative baseline
    │   ├── dependency-auditor.md          inherits session model — tools & libraries + scores
    │   ├── documentation-auditor.md       inherits session model — docs, doc-code match, completeness
    │   ├── code-quality-auditor.md        inherits session model — duplication, functions, patterns
    │   ├── test-coverage-auditor.md       inherits session model — coverage & critical gaps
    │   ├── ai-readiness-auditor.md        inherits session model — AI/agent readiness
    │   ├── build-run-auditor.md           inherits session model — sandbox build & run + deviations
    │   ├── crash-hunter.md                inherits session model — crash hunting + probe-worker fan-out
    │   ├── cicd-auditor.md                inherits session model — CI/CD, CD, IaC, container, release
    │   ├── security-auditor.md            inherits session model — secrets, auth, injection, crypto, config
    │   ├── performance-auditor.md         inherits session model — hot paths + sandbox measurements
    │   ├── architecture-auditor.md        inherits session model — import graph + structure judgment
    │   └── accessibility-auditor.md       inherits session model — WCAG basics; n/a without a UI
    └── skills/
        └── software-audit/
            ├── SKILL.md                   ← the orchestrator skill (entry point)
            ├── references/
            │   ├── models.md              model lineup & override rules
            │   ├── modes.md               static vs. sandbox definitions
            │   ├── orchestration.md       phases, registry, finding/verdict formats, report layout
            │   ├── report-data.md         JSON schema for the interactive report data
            │   ├── stats.md               JSON schema + definitions for the quantitative baseline
            │   ├── deps.md                deps-data/scores schemas, license categories, scoring formulas
            │   ├── quality.md             docs/quality/tests/ai schemas, checklists, scoring formulas
            │   ├── crash-hunting.md       crash taxonomy, probe playbook, fan-out protocol, crash-data schema
            │   ├── decks.md               MARP presentation decks: outlines, generation & rendering
            │   └── multi-repo.md          layout detection; monorepo & multi-repo audit flows
            ├── scripts/
            │   ├── build_report.py        builds REPORT.html from report-data.json (stdlib only)
            │   ├── build_deck.py          builds the MARP decks from report-data.json (stdlib only)
            │   ├── collect_stats.py       collects the baseline: size, LOC/doc/test, per language
            │   ├── score_dependencies.py  scores the dependency data: freshness, vulnerability, license
            │   ├── analyze_code.py        measures duplication, long functions, long files
            │   ├── analyze_arch.py        import graph: fan-in/fan-out, cycles, hotspots
            │   ├── detect_layout.py       single-repo / monorepo / multi-repo detection
            │   └── score_quality.py       scores docs/completeness/quality/patterns/tests/AI/cicd/security/perf/arch/a11y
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
numbers. Final deliverables: `REPORT.md` (the full markdown report),
`REPORT.html` (an interactive report — dashboard, verification agreement,
filterable findings explorer, audit timeline — built from `report-data.json`
by `scripts/build_report.py`), and two **MARP presentation decks** built by
`scripts/build_deck.py` from the same data: `presentation-executive.md`
(key findings for executive management) and `presentation-technical.md`
(depth for technical leadership).

## Status

Built so far (step-by-step construction, in progress):

- ✅ Orchestrator skill with the four startup questions (goals & priority areas, depth, model lineup, audit mode)
- ✅ Model-role agents: `main-auditor`, `reviewer1`, `reviewer2`
- ✅ Orchestration framework: phases, finding/verdict formats, report layout
- ✅ Interactive HTML report — dashboard, severity/category charts, verification
  agreement, filterable findings explorer, audit timeline (`scripts/build_report.py`)
- ✅ Quantitative baseline — `stats-collector` agent + `scripts/collect_stats.py`:
  total size, LOC / doc / test lines, per language → `audit-report/stats.json` + `stats.md`
- ✅ Dependency & tooling audit — `dependency-auditor` agent: versions (static vs.
  installed), latest, advisories, licenses → `deps-data.json`, scored by
  `scripts/score_dependencies.py` → **freshness / vulnerability / license scores** → `scores.json`,
  rendered as the Scores section + dependency table in the HTML report
- ✅ Quality audits — five agents (`documentation-auditor`, `code-quality-auditor`,
  `test-coverage-auditor`, `ai-readiness-auditor`, and sandbox-only `build-run-auditor`)
  + `scripts/analyze_code.py` and `scripts/score_quality.py` → **documentation /
  doc-code-match / completeness / code-quality / patterns / test-coverage /
  ai-readiness / build-instructions scores** → `quality-scores.json`, merged with the
  dependency scores into the report's overall score. In sandbox mode, `build-run-auditor`
  builds & runs the complete system and the tests with coverage strictly per the repo's
  own instructions — every extra install or invented step is a recorded deviation and
  feeds the build-instructions score.
- ✅ Crash & severe-bug hunting — `crash-hunter` agent (`references/crash-hunting.md`):
  static crash-path analysis, sandbox hostile-input probing, `stability` findings, and
  optional `general`/`explore` probe-worker fan-out → `crash-data.json`
- ✅ CI/CD & deployment audit — `cicd-auditor` agent: CI pipeline quality (PR gating,
  supply-chain pins), automated deployment, infrastructure as code, container pipeline,
  release automation → `cicd-data.json`, scored as **ci-cd**
- ✅ Dedicated security audit — `security-auditor` agent: secrets (working tree + git
  history), auth & sessions, injection surfaces, crypto misuse, insecure config →
  `security-data.json`, scored as **security**
- ✅ Performance audit — `performance-auditor` agent: hot-path analysis (N+1, blocking IO,
  unbounded work) + time-boxed measurements in sandbox → `perf-data.json`, scored as
  **performance**
- ✅ Architecture audit — `architecture-auditor` agent + `scripts/analyze_arch.py` (import
  graph, cycles, fan-in/fan-out): layering, boundaries, coupling, data model →
  `arch-data.json`, scored as **architecture**
- ✅ Accessibility audit — `accessibility-auditor` agent: WCAG basics on templates and
  components; `applicable: false` (no UI) → not evaluated → `a11y-data.json`, scored as
  **accessibility**
- ✅ Repo layout detection — `scripts/detect_layout.py` in phase 0 classifies the target
  as single-repo, monorepo, or multi-repo (a folder of repos, each subfolder its own repo);
  monorepo/multi-repo follow-up scope question + per-repo sequential audits into
  `audit-report/<repo-name>/` with a final `SUMMARY.md` (`references/multi-repo.md`)

The agent fleet is complete: 16 custom agents + the built-in `explore`, covering 16 scored
dimensions plus stability/security findings, all through the dual-review adjudication pipeline.
- ✅ MARP presentation decks — `scripts/build_deck.py` + `references/decks.md`:
  `presentation-executive.md` (management — key findings) and
  `presentation-technical.md` (technical leadership — depth), generated from
  `report-data.json` like every other report; rendering via marp-cli is sandbox-only
- ✅ End-to-end test fixture — `tests/`: a deliberately flawed sample repo
  (`tests/fixture`, ~33 planted issues incl. secrets in git history), a
  deterministic 13-test regression suite over every script with hand-verified
  golden values (`python3 tests/run_tests.py`), crafted data covering every
  scoring branch, and a ground-truth grader that scores live audits of the
  fixture by recall (`tests/grade_report.py`) — see `tests/README.md`

The finding and verdict formats are defined both in
`references/orchestration.md` (canonical) and in the agent system prompts — keep them in
sync when editing either.
