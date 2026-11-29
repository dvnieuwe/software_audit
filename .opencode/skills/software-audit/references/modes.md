# Audit modes: static vs. sandbox

The startup question (see `SKILL.md` Step 0) selects one of two modes. The mode is recorded in `audit-report/audit-context.md` and every subagent must respect it.

**Mode is orthogonal to lifecycle** (fresh / resume / re-audit / delta — `references/lifecycle.md`): every lifecycle runs in either mode. A **resume keeps the recorded mode** — changing static↔sandbox mid-audit is a fresh audit, because it changes what the evidence can even say. Re-audits and deltas may pick either mode freely.

## Static check (read-only)

**Definition**: the audit inspects the code as text. Nothing that produces side effects on the system or executes the audited software happens.

Allowed:

- Reading files anywhere in the target (`read`, `glob`, `grep`)
- Read-only shell inspection: `ls`, `wc`, `git log`, `git show`, `git blame`, text search, and similar
- Web lookups (`webfetch`, `websearch`) for CVEs, advisories, license texts, and documentation

Not allowed:

- Installing dependencies (`npm install`, `pip install`, `cargo fetch`, …)
- Building (`make`, `npm run build`, `cargo build`, …)
- Executing the audited software, its tests, its scripts, or any code from the target
- Modifying anything in the target repository

Any check that needs the above is reported as **not evaluated (static mode)** rather than skipped silently.

## Sandbox audit (build & run)

**Definition**: everything static mode allows, plus the audit may **build and execute the software inside this sandbox** to verify claims empirically.

Additionally allowed:

- Installing the target's dependencies (lock files respected where possible)
- Building the project and running its test suite
- Running the software, probing it locally (e.g. starting a server on `localhost` and exercising endpoints)
- Small, targeted experiments to confirm or refute a specific finding

Hard safety rules, regardless of findings:

- Everything runs **inside the sandbox**. No network attacks against anything outside it; no credentials, tokens, or secrets from the user's environment are used.
- Time-box every run (a build or test that hangs gets killed and reported, not waited on indefinitely).
- Never run found malicious patterns "to see what happens" without containment and a reason tied to a specific finding.
- Do not push anything anywhere, do not modify git remotes, do not sign anything.
- Changes to the target (build artifacts, `node_modules`, installed packages) are fine inside the sandbox; source edits still require an explicit user request.

## Enforcement

Static mode is enforced by **instruction, not by permissions**: the analysis agents keep `shell` access so read-only inspection stays smooth, and they are told the mode in `audit-report/audit-context.md`. If you want a hard boundary for a given run, deny `shell` on the analysis agents in `.opencode/agents/*.md` for that run — but then say so in the report, because static tooling will be limited to `read`/`glob`/`grep`.

## What the mode changes in the plan

| Phase | Static | Sandbox |
| ----- | ------ | ------- |
| Recon (`explore`) | runs | runs |
| Baseline statistics (`stats-collector`) | runs (read-only script) | runs |
| Static task audits (security, deps, licenses, docs, code quality, architecture, AI readiness, CI/CD, accessibility, compliance, observability) | run | run — evidence gets *more* precise where tooling needs deps installed (e.g. type-checking); do installs where needed |
| Privacy & compliance (`compliance-auditor`) | file analysis only — what the code stores, sends, logs, and documents | sandbox adds: exercise the system with synthetic data (no real personal data) to observe what actually lands in logs and stores |
| Observability (`observability-auditor`) | file analysis of logging/metrics/alerting wiring | sandbox adds: start the built system and observe what actually appears in logs, metrics endpoints, and health checks |
| Performance (`performance-auditor`) | hot-path code analysis only — no measurements | adds time-boxed measurements on the built system (startup, representative flow, small local concurrency probe) |
| Test suite run & coverage (`test-coverage-auditor`) | approximated: test-to-code ratio + critical-gap analysis | runs — actual coverage % when tooling exists (reuses the build-run pass's capture when present) |
| Complete build & run per repo instructions (`build-run-auditor`) | *not evaluated (static mode)* | runs **first** in phase 2 — install, build, run, tests with coverage; deviations feed the `build-instructions` score |
| Crash & severe-bug hunting (`crash-hunter`) | code-level crash-path analysis — no execution of the audited software | runs — probes the built system with hostile inputs; may fan out `general` probe workers |
| Synthesis (`main-auditor`) | runs | runs |
| Verification (`reviewer1`, `reviewer2`) | runs | runs — reviewers may reproduce findings empirically |
| Final report | flags every not-evaluated check | includes empirical results |