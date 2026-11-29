# multi-repo.md — repo layout: single, monorepo, multi-repo

**Phase 0 runs `scripts/detect_layout.py <target> --out audit-report/layout.json`** (deterministic, read-only, works in static mode) and records the result in `audit-context.md` as the **Layout** line:

| Layout | Meaning |
| --- | --- |
| `single-repo` | one repository / one project at the target |
| `monorepo` | **one** repository containing several projects/packages — workspace manifests (`pnpm-workspace.yaml`, `turbo.json`, `nx.json`, `go.work`, `package.json workspaces`, `Cargo.toml [workspace]`, …) or `apps|packages|services` children with their own manifests, inside a root `.git` |
| `multi-repo` | the target folder contains subfolders that are **each a repo on its own** (subfolder `.git`, no root `.git`) — the audit runs on a folder of repositories |

Detection is a heuristic input: if the target was explicitly given as one specific subfolder, that is a `single-repo` audit of that folder — no special flow. When the detector and reality disagree, trust reality (and note why in `layout.json`'s spirit — in `audit-context.md`).

## Decision flow

### single-repo

Normal flow, nothing special.

### monorepo

Ask the user a **follow-up startup question** (only now — the standard startup questions stay untouched):

> *"This is a monorepo with N components (a, b, c). Audit the whole monorepo as one, or focus on specific components?"*

- **Whole monorepo** → single audit of the root. Agents get the component list from `layout.json` (`monorepoProjectDirs`) and use it when judging architecture and boundaries (component boundaries are exactly what `architecture-auditor` should assess). `stats-collector` may add per-component runs (`stats-<component>.json`, its documented monorepo option) when components are very unequal — say so in the agent notes either way.
- **Selected components** → one audit per selected component (see the multi-repo mechanics below, minus the sub-repo part), with the shared/root code flagged in `recon.md` so agents judge shared code as context, not as the target.

### multi-repo

Ask the user (only now):

> *"The target contains N repositories (a, b, c). Audit all of them, or a selection?"*

Then **one full audit pipeline per selected sub-repo**, sequenced:

1. `audit-report/<repo-name>/` per sub-repo — the complete normal tree (`audit-context.md`, `recon.md`, …, `REPORT.md`, decks) lives inside that folder. **Never mix two repos' outputs in one `audit-report/`.**
2. Run the per-repo audits **sequentially, one repo fully finished before the next starts**. In sandbox mode this is mandatory — the repos share one sandbox: concurrent installs, port bindings, and build-run agents across repos would collide. In static mode sequential is still the default: deterministic, debuggable, and the reports stay attributable.
3. The orchestrator re-asks nothing per repo: the startup questions (goals, depth, model lineup, mode) are asked **once** and apply to every sub-repo (the user can still override per repo when answering the selection question).
4. When all repos are done, the orchestrator writes **`audit-report/SUMMARY.md`**: a table of `repo → overall score/label · findings (critical/high) · worst finding · weakest dimension`, plus one-line verdicts, and points the user at each `audit-report/<repo>/REPORT.html` and the decks. The summary is hand-organized by the orchestrator but every number in it is copied verbatim from the per-repo scores — no recomputation.

## Layout caveats

- **No `.git` at the root and no sub-repos** — a source snapshot. Proceed as `single-repo`, but git-history checks (secret history in `security-auditor`, `git log` evidence elsewhere) cannot run: each affected agent records that as an *unchecked area*, never as clean. A snapshot also pins by tree fingerprint (`scripts/pin_revision.py`) and **cannot be delta-audited** — offer a full audit instead.
- **Nested repos** (a sub-repo containing further repos) — treat each top-level `.git`-bearing subfolder as one unit; do not recurse into deeper nesting unless the user asks.
- **Per-repo mode mix** — not supported in one run: static/sandbox applies to all selected repos (a mixed run makes `SUMMARY.md` incomparable). If the user wants one repo in sandbox mode, run a second audit for it.
- **Lifecycle per sub-repo** (resume / re-audit / delta — `references/lifecycle.md`): each sub-repo has its own `revision.json`, `plan.json`, and its own archive. An interruption resumes per sub-repo — completed sub-repos are untouched, the pipeline continues with the first incomplete one. A delta names a **base per sub-repo** (default: that sub-repo's previous recorded revision; a shared base spec like a tag applies to each repo that has it). A re-audit fix-verifies each sub-repo against its own previous report. Mixed lifecycles across sub-repos in one multi-repo run are not supported — `SUMMARY.md` compares like with like.
