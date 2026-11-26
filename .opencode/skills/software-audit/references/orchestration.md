# Orchestration playbook

Phases, subagent registry, and the shared data formats. The orchestrator runs the phases; every subagent gets its assignment in the spawn prompt and reads `audit-report/audit-context.md` first.

## Phases

| # | Phase | Runs on | Output |
| - | ----- | ------- | ------ |
| 0 | Startup | orchestrator | `audit-report/audit-context.md` |
| 1 | Recon | built-in `explore` subagent (read-only) | `audit-report/recon.md` |
| 2 | Task audits | registered task subagents, in parallel where independent | `audit-report/evidence/<task>.md` |
| 3 | Synthesis | `main-auditor` | `audit-report/findings-draft.md` |
| 4 | Verification | `verifier-glm` + `verifier-deepseek`, in parallel | `audit-report/verdicts-glm.md`, `audit-report/verdicts-deepseek.md` |
| 5 | Final report | orchestrator (adjudication) + `main-auditor` for disputes | `audit-report/REPORT.md`, `report-data.json`, `REPORT.html` |

### Phase 0 — Startup
Ask the two startup questions (`SKILL.md` Step 0), then write `audit-report/audit-context.md`. Create the `audit-report/` directory tree (`audit-report/evidence/`) before spawning anything.

### Phase 1 — Recon
Launch the built-in `explore` subagent (read-only, no model override needed) to inventory the target:
languages and versions, frameworks, entry points, dependency manifests and lock files, build/test system, repository size and structure, git history highlights, and the areas most worth deep auditing. Output: `audit-report/recon.md`. The orchestrator turns this into the audit plan and decides which task agents to launch.

### Phase 2 — Task audits
Launch one registered task subagent per audit dimension (see registry below), in parallel where independent. Each agent:
reads `audit-context.md` + `recon.md`, does its own evidence gathering for its dimension, and writes `audit-report/evidence/<dimension>.md` — raw evidence plus **candidate findings** in the standard finding format.

### Phase 3 — Synthesis
`main-auditor` reads all evidence files, cross-cuts them (patterns that only appear across files), hunts false negatives, deduplicates, and writes `audit-report/findings-draft.md` — the single findings register in the standard format.

### Phase 4 — Verification
`verifier-glm` and `verifier-deepseek` run **in parallel, independently of each other** (they must not see each other's verdicts). Each re-derives every finding in the register, challenges severity, and hunts false negatives. Output: verdicts files in the verdict format.

### Phase 5 — Final report
The orchestrator merges both verdict files:
- **confirmed** (or adjusted with agreement) → into the report with its verdict trail
- **disputed / insufficient-evidence** → back to `main-auditor` for one adjudication pass; drop or downgrade per the result
- **false negatives from verifiers** → new findings, routed through one verification pass by the *other* verifier

Write `audit-report/REPORT.md` (layout below) and give the user the executive summary in chat.

Then build the interactive HTML report:

1. Transcribe the adjudicated results — findings with their verdict trails, false negatives, not-evaluated checks, and the phase log — into `audit-report/report-data.json`. Schema and field rules: `references/report-data.md`.
2. Build it: `python3 <skill-dir>/scripts/build_report.py audit-report/report-data.json audit-report/REPORT.html` (script path relative to this skill's directory; the template lives in this skill's `assets/`). The script needs only the Python 3 standard library, so it works in static mode too.
3. Cross-check the HTML's headline numbers against `REPORT.md` — same totals, same severity counts — then point the user at `audit-report/REPORT.html` alongside the markdown report.

## Subagent registry

| Agent | Model | Mode | Purpose | Status |
| ----- | ----- | ---- | ------- | ------ |
| `main-auditor` | `anthropic/claude-fable-5-2#high` | subagent | Deep analysis, cross-cutting, synthesis, adjudication support | defined |
| `verifier-glm` | `openrouter/~z-ai/glm-latest#max` | subagent | Independent adversarial verification, false-negative hunt | defined |
| `verifier-deepseek` | `openrouter/~deepseek/deepseek-pro-latest#max` | subagent | Independent adversarial verification, false-negative hunt | defined |
| task agents (one per audit dimension) | — | subagent | Evidence gathering + candidate findings per dimension | *to be added step by step* |

New task agents are added as `.opencode/agents/<name>.md` and registered here with their dimension, model, and permissions.

## Finding format

Every candidate finding, in evidence files and in `findings-draft.md`, uses exactly this shape:

```markdown
## AUD-<nn> — <short title>

- **Severity**: critical | high | medium | low | info
- **Category**: security | dependencies | code-quality | licensing | secrets | build | runtime | other
- **Confidence**: high | medium | low
- **Evidence**: <path:line, lock-file entry, or captured command + output>
- **Impact**: <what an attacker/breakage gains, concretely>
- **Recommendation**: <the fix, actionable>
- **Mode note**: <only when relevant, e.g. "runtime behavior not evaluated (static mode)">
```

IDs (`AUD-01`, `AUD-02`, …) are assigned by `main-auditor` in the register; evidence files may use temporary IDs and must be re-mapped during synthesis.

## Verdict format

Each verifier writes one block per finding — no preamble commentary that another verifier could be biased by:

```markdown
### AUD-<nn> — <verdict>

- **Verdict**: confirmed | adjusted | disputed | insufficient-evidence
- **Evidence re-derived**: <what you independently checked: path:line, command + output>
- **Severity check**: agree | should be <severity>, because …
- **Notes**: <optional>
```

Plus a false-negative section at the end:

```markdown
## False negatives found

### FN-<n>: <short title>
- **Severity**: …
- **Evidence**: <path:line / command + output>
- **Why the audit likely missed it**: …
```

## Report layout

```text
audit-report/
├── audit-context.md        # configuration: target, mode, model lineup
├── recon.md                # target inventory (phase 1)
├── evidence/               # task agents' raw evidence + candidate findings (phase 2)
├── findings-draft.md      # main auditor's findings register (phase 3)
├── verdicts-glm.md        # verifier 1 (phase 4)
├── verdicts-deepseek.md   # verifier 2 (phase 4)
├── REPORT.md              # final adjudicated report (phase 5)
├── report-data.json       # structured adjudicated results — feeds the HTML report
└── REPORT.html            # interactive report — built by scripts/build_report.py
```

`REPORT.md` structure:

1. **Executive summary** — overall risk, counts by severity, the three things to fix first
2. **Scope & method** — target, mode, model lineup, what was and was not evaluated
3. **Findings** — full register with per-finding verdict trail (which verifier confirmed/adjusted)
4. **Disagreements & adjudication** — how disputes were resolved
5. **Not evaluated** — checks skipped due to mode or missing tooling
6. **Raw evidence index** — pointers into `evidence/`