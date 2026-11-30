# quality.md — documentation, code quality, tests & AI-readiness audit

Twelve task agents (phase 2) cover the fifteen quality dimensions. Data flows like the dependency scores: **agents gather evidenced data into JSON, scripts compute every score**.

**Delta audits do not produce quality scores** (`references/lifecycle.md`): task agents in a delta run are scoped to the changed files + impact modules, so their data describes a subset — scoring the whole project from it would be fake. `score_quality.py` is not run; `quality-scores.json` stays absent; the quality dimensions read *not evaluated (delta scope)*. Dependency scoring is unaffected (manifest-global facts).

```
documentation-auditor ──► audit-report/docs-data.json ─┐
code-quality-auditor ────► quality-data.json ◄── scripts/analyze_code.py → analysis.json
test-coverage-auditor ──► tests-data.json ────────────┤   (reuses build-data.json suite/coverage in sandbox mode)
ai-readiness-auditor ──► ai-data.json ────────────────┤
build-run-auditor ─────► build-data.json (sandbox only)
cicd-auditor ──────────► cicd-data.json ──────────────┤
security-auditor ──────► security-data.json ───────────┤
performance-auditor ───► perf-data.json ────────────────┤
architecture-auditor ──► arch-data.json ◄── scripts/analyze_arch.py → arch-analysis.json
accessibility-auditor ─► a11y-data.json ───────────────┤   (no UI → applicable:false → not evaluated)
compliance-auditor ────► compliance-data.json ──────────┤
observability-auditor ─► ops-data.json ────────────────┤
audit-report/stats.json (phase 1 baseline) ───────────┤
                                                      ▼
                        scripts/score_quality.py → audit-report/quality-scores.json
```

The orchestrator runs `score_quality.py` **once, after all task agents finish** (single writer, no races — unlike the dependency scores, which the dependency-auditor scores itself in phase 2). **Sandbox sequencing**: in sandbox mode the orchestrator launches `build-run-auditor` **first** and waits for it — it installs and builds in the target, and concurrent installs from parallel agents would race — then the remaining task agents run in parallel. Schemas below; formulas are implemented in `score_quality.py` and listed here — keep in sync.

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

## build-data.json — build-run-auditor (sandbox mode only)

The complete-pipeline experience, strictly from the repo's own instructions. Every departure from those instructions is a **deviation** and is scored (below). In static mode the agent does not run and the `build-instructions` dimension is *not evaluated (static mode)*.

```jsonc
{
  "schema": "software-audit/build@1",
  "generated": "ISO", "target": "…", "mode": "sandbox",
  "instructions": { "sources": ["README.md:12", "Makefile", ".github/workflows/ci.yml"] },
    // wherever the repo itself documents install/build/run/test
  "stages": {
    "install": { "attempted": true, "result": "success | partial | failed", "followed": "npm ci", "seconds": 120, "notes": "…" },
    "build":   { "attempted": true, "result": "success", "followed": "npm run build", "seconds": 45 },
    "run":     { "attempted": true, "result": "success", "followed": "node dist/server.js",
                 "evidence": "curl localhost:3000/health → 200", "notes": "…" },
    "test":    { "attempted": true, "result": "success", "followed": "pytest --cov",
                 "passed": 41, "failed": 2, "skipped": 1,
                 "coveragePct": 72.5, "coverageTool": "pytest-cov" }
  },
  "deviations": [
    { "stage": "install", "kind": "missing-prerequisite | missing-step | broken-instruction | extra-install | invented-step | ambiguity",
      "what": "needed Node 22; nothing in the repo mentions a node version",
      "evidence": "no .nvmrc, no engines field, README silent",
      "fix": "installed node 22 via nvm" }
  ],
  "notes": ["…"]
}
```

Rules: `followed` is the documented command verbatim; `coveragePct` comes from captured tool output (never estimation); a hung stage is killed, `result: "failed"`, and reported. Deviations are **honest and complete** — an unrecorded deviation is a lie about the instructions. The `test-coverage-auditor` reuses `stages.test` instead of re-running the suite (see above).

## cicd-data.json — cicd-auditor

CI/CD & deployment automation. Mostly file analysis — nearly identical work in static and sandbox mode.

```jsonc
{
  "schema": "software-audit/cicd@1",
  "generated": "ISO", "target": "…", "mode": "static | sandbox",
  "ci":        { "present": true, "rating": 7, "evidence": [".github/workflows/ci.yml"] },
  "cd":        { "present": false, "rating": 3, "evidence": ["scripts/deploy.sh — human-run"] },
  "iac":       { "present": true, "rating": 8, "evidence": ["infra/ (terraform)"], "tools": ["terraform"] },
  "container": { "present": true, "rating": 6, "evidence": ["Dockerfile"] },
  "release":   { "present": true, "rating": 7, "evidence": [".github/workflows/release.yml"] },
    // any section may instead be: { "applicable": false, "reason": "library — no deployment" }
  "automation": { "deployAutomated": false, "approvals": "none — manual script", "rollback": "none documented" },
  "issues": [ { "id": "CICD-1", "severity": "high", "title": "third-party action pinned to a tag, not a SHA",
                "evidence": ".github/workflows/ci.yml:34" } ],
  "notes": ["…"]
}
```

Rules: sections a repo genuinely cannot have are `applicable: false` with a reason (a CLI library has no CD) — they drop out of the score instead of rating 0. `automation.deployAutomated` is `true` only when a **pipeline**, not a human, performs the deploy. Pipeline issues (unpinned actions, secrets in logs, `continue-on-error` hiding breakage) go in `issues` with severity and are also candidate findings (category `cicd`); secrets found in workflows are category `secrets` findings instead.

## security-data.json — security-auditor

Dedicated security posture: secrets (working tree + git history), auth & sessions, injection surfaces, crypto, configuration.

```jsonc
{
  "schema": "software-audit/security@1",
  "generated": "ISO", "target": "…", "mode": "static | sandbox",
  "areas": [
    { "area": "secrets", "checked": true, "issues": 1, "evidence": "config/prod.env:4" },
    { "area": "git history", "checked": false, "reason": "source tarball — no .git" }
  ],
  "issues": [
    { "id": "SEC-1", "severity": "critical", "title": "AWS secret key committed",
      "evidence": "config/prod.env:4", "redactedPrefix": "AKIA",
      "alsoFinding": "AUD-07 or temp id" }
  ],
  "postureRating": 6,      // 0-10, evidence-backed via the area results
  "notes": ["…"]
}
```

Rules: **never exfiltrate a found secret** — location + redacted prefix only. Severity: exploitable secret / auth bypass → `critical`; direct injection surface / weak password hashing → `high`; risky config → `medium`; hardening gaps → `low`. `checked: false` areas are noted, never silently clean. Dependency advisories stay in `deps-data.json` (that score), referenced here — not duplicated.

### Deterministic sweeps — `check_secrets.py` & `check_sast.py`

Secrets and code-level security issues are the two inputs an LLM is most likely to mistype or miss, so the agent **anchors them with scripts before its own reading** (the same principle as the OSV advisory pass — `references/deps.md`):

```
python3 <skill-dir>/scripts/check_secrets.py <target> --out <audit-dir>/secrets-data.json
python3 <skill-dir>/scripts/check_sast.py    <target> --out <audit-dir>/sast-data.json
```

Both are stdlib-only and read-only — **they run in static mode too** (`references/modes.md`). The secret sweep scans the working tree **and git history** (`git log -p`, every line any commit ever added), redacts every hit to a 4-char prefix, and records obvious examples/placeholders (documented AWS example keys, values containing "example"/"placeholder"/…) under `allowlisted` — visible evidence they were judged, never silently dropped. The SAST sweep applies a curated high-signal rule table (deserialization, command injection, SQL string-building, weak hashing, TLS verification off, JWT `alg` none, debug on, insecure randomness, credential echoing, world-open binds …), each rule with a CWE id.

**Candidates, not findings.** The agent verifies each candidate before it becomes a finding or an `issues` entry: a secret candidate is checked in context (real value vs. example/test fixture, still live), a SAST candidate for reachability from external input — and the script's severity is a hint the agent may adjust with evidence. A verified candidate cites the script's output file (`secrets-data.json` / `sast-data.json`) plus `path:line`; the reviewers re-derive by re-running the script (deterministic) and re-reading the cited lines. A candidate the agent rejects is noted in `security-data.json` notes with the reason — never silently dropped.

`secrets-data.json` (schema `software-audit/secrets-data@1`, written by the script, never hand-edited):

```jsonc
{
  "generated": "ISO", "target": "…", "filesScanned": 21, "bytesScanned": 0,
  "history": { "historyChecked": true, "commits": 3, "truncated": false,
                "historyReason": null },   // no .git → historyChecked false + reason
  "candidateCount": 4, "allowlistedCount": 2,
  "candidates": [
    { "rule": "generic-credential", "severity": "high", "cwe": "CWE-798",
      "why": "credential-like keyword assigned a literal value",
      "path": "core/config.py", "line": 6, "commit": null,
      "inHistory": false, "redactedPrefix": "0f8b…" }
  ],
  "allowlisted": [
    { "rule": "aws-access-key", "path": "config/staging.cfg", "line": 3,
      "commit": "9442dfb6a9", "inHistory": true,
      "redactedPrefix": "AKIA…", "reason": "documented example key" }
  ],
  "notes": ["history swept: 3 commit(s) examined"]
}
```

`sast-data.json` (schema `software-audit/sast-data@1`, written by the script, never hand-edited):

```jsonc
{
  "generated": "ISO", "target": "…", "filesScanned": 21,
  "ruleCounts": { "PY-001": 2, "PY-007": 5 },
  "candidateCount": 14,
  "candidates": [
    { "rule": "PY-007", "language": "Python", "severity": "high", "cwe": "CWE-89",
      "location": "storage/db.py:52", "path": "storage/db.py", "line": 52,
      "snippet": "row = conn.execute(", 
      "why": "SQL statement built by string interpolation/format/concatenation — injection; parameterize instead" }
  ],
  "notes": ["rule severities are hints from the table — the security-auditor owns the final severity after verifying reachability"]
}
```

## perf-data.json — performance-auditor

Hot-path analysis (both modes) plus time-boxed measurements (sandbox only).

```jsonc
{
  "schema": "software-audit/perf@1",
  "generated": "ISO", "target": "…", "mode": "static | sandbox",
  "areas": [
    { "area": "database access patterns", "checked": true, "issues": 2, "evidence": "src/api/users.py:42" },
    { "area": "startup path", "checked": false, "reason": "static mode — no measurements" }
  ],
  "issues": [
    { "id": "PERF-1", "severity": "high", "title": "N+1 query in user listing",
      "evidence": "src/api/users.py:42 — query inside loop over results",
      "measured": "listing 500 users issues 501 queries (0.9s)" }   // optional, sandbox
  ],
  "postureRating": 6,      // 0-10, evidence-backed
  "measurements": [        // sandbox only; captured numbers, never estimates
    { "what": "cold start", "value": "2.3s", "how": "time node dist/server.js" }
  ],
  "notes": ["…"]
}
```

Severity: measurable hot-path issue reachable from routine traffic → `high`; slow startup / unbounded growth under plausible conditions → `medium`; off-hot-path inefficiency → `low`.

## arch-data.json — architecture-auditor

Built from `scripts/analyze_arch.py` output (`arch-analysis.json`, written by the agent run) plus judgment.

```jsonc
{
  "schema": "software-audit/arch@1",
  "generated": "ISO", "target": "…", "mode": "…",
  "analysis": "audit-report/arch-analysis.json",
  "modules": { "count": 42, "cycles": 2 },          // from the reviewed analyzer run
  "rating": 6,      // 0-10: layering, boundaries, coupling/cohesion, data model, API design
  "issues": [
    { "id": "ARCH-1", "severity": "high", "title": "circular dependency core ↔ db",
      "evidence": "arch-analysis.json cycles[0]: core → db → core" }
  ],
  "notes": ["analyzer could not parse Rust imports — graph covers Python/TS only"]
}
```

Severity: cycles through core domain / layering that blocks testing or security work → `high`; god modules, inverted dependencies, smeared domain logic → `medium`; organizational cosmetics → `low`.

## a11y-data.json — accessibility-auditor

Applicable **only when the project produces a UI**; otherwise:

```jsonc
{ "schema": "software-audit/a11y@1", "applicable": false,
  "reason": "CLI tool — no user interface", "notes": [] }
```

When applicable:

```jsonc
{
  "schema": "software-audit/a11y@1",
  "generated": "ISO", "target": "…", "mode": "…",
  "applicable": true,
  "areas": [
    { "area": "images & icons", "checked": true, "issues": 3, "evidence": "src/web/templates/list.html:12" },
    { "area": "rendered-page contrast", "checked": false, "reason": "static mode — cannot render" }
  ],
  "issues": [
    { "id": "A11Y-1", "severity": "high", "title": "modal menu traps keyboard focus",
      "evidence": "src/web/components/Menu.tsx:34 — focus never returns on close" }
  ],
  "rating": 5,      // 0-10, evidence-backed
  "notes": ["axe-core run captured in sandbox: 12 violations (4 serious)"]
}
```

Severity: core flow unusable by keyboard/screen reader → `high`; systematic form/label or heading failures → `medium`; isolated instances → `low`.

## compliance-data.json — compliance-auditor

Privacy & regulatory exposure, audited **at the code level** (never legal conclusions): personal data inventory, data flows & egress, logging hygiene, retention & deletion, consent & documentation claims, jurisdiction hints. Near-identical work in static and sandbox mode (sandbox may additionally exercise the system with synthetic data to observe what actually lands in logs and stores).

```jsonc
{
  "schema": "software-audit/compliance@1",
  "generated": "ISO", "target": "…", "mode": "static | sandbox",
  "areas": [
    { "area": "personal data inventory", "checked": true, "issues": 1, "evidence": "storage/db.py:11 — owner column, user column in audit_log" },
    { "area": "retention & deletion", "checked": true, "issues": 1, "evidence": "no purge path for audit rows anywhere in storage/" },
    { "area": "consent & lawful basis", "checked": false, "reason": "no documented policy to check claims against" }
  ],
  "issues": [
    { "id": "COMP-1", "severity": "medium", "title": "user activity recorded permanently with no retention limit or per-user deletion path",
      "evidence": "core/audit.py:7 — INSERT into audit_log, no purge anywhere" }
  ],
  "postureRating": 5,      // 0-10, evidence-backed via the area results
  "notes": ["code-level exposure review — regulatory interpretation requires counsel"]
}
```

Rules: every issue is a **code fact** with `path:line` evidence, phrased as exposure, not as a legal verdict. Severity: sensitive personal data leaving the system unprotected (or no deletion capability at all) → `high`; unbounded retention of identifiable data, PII in logs, doc-claims contradicted by code → `medium`; documentation gaps → `low`. A project that genuinely processes no personal data reports clean areas with the reasons, not padded issues. `checked: false` areas are noted, never silently clean. Advisories stay in `deps-data.json`, auth strength in `security-data.json` — referenced here, not duplicated.

## ops-data.json — observability-auditor

Observability & ops readiness: can the people running this system answer "is it working, and when it isn't — why?" Mostly file analysis — near-identical work in both modes; sandbox may exercise the running system to observe what actually appears in logs/metrics/health endpoints.

```jsonc
{
  "schema": "software-audit/ops@1",
  "generated": "ISO", "target": "…", "mode": "static | sandbox",
  "areas": [
    { "area": "structured logging", "checked": true, "issues": 1, "evidence": "no logging module usage anywhere in web/ or core/" },
    { "area": "error reporting", "checked": true, "issues": 0, "evidence": "flask default tracebacks on 500s" },
    { "area": "metrics", "checked": true, "issues": 1, "evidence": "no metrics export anywhere" },
    { "area": "tracing", "checked": true, "issues": 0, "evidence": "single service — tracing n/a, noted" },
    { "area": "alerting & dashboards", "checked": false, "reason": "no deployment config in repo to hold alerts" },
    { "area": "health checks", "checked": true, "issues": 1, "evidence": "no /health or readiness route in web/app.py" },
    { "area": "security-event trails", "checked": true, "issues": 1, "evidence": "audit rows exist (core/audit.py) but admin actions unlogged" }
  ],
  "issues": [
    { "id": "OPS-1", "severity": "high", "title": "the service emits no logs at all — failures are invisible in production",
      "evidence": "grep for logging across web/ core/ storage/: only print() in scripts/" }
  ],
  "postureRating": 2,      // 0-10, evidence-backed via the area results
  "notes": ["…"]
}
```

Rules: severity — failures invisible in production (no logging, errors swallowed, no health check on a long-running service) → `high`; partial gaps (prose logs, hot paths unmeasured, no correlation ids) → `medium`; polish (missing runbook) → `low`. Rate what the artifact is: a CLI library needs less observability than a service — note that, don't pad. Crash *causes* belong to `crash-hunter`, auth strength to `security-auditor`, the data-protection aspect of logged content to `compliance-auditor` — reference their data instead of duplicating it. `checked: false` areas are noted, never silently clean.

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
| `build-instructions` | sandbox only: 10 − Σ deviation penalties — broken-instruction −2.0, missing-prerequisite −1.5, missing-step −1.5, extra-install −1.0, invented-step −1.0, ambiguity −0.4 (unknown kinds −1.0), floor 0. Static mode: not evaluated |
| `ci-cd` | mean rating over the **applicable** sections (CI, CD, IaC, container, release); sections marked `applicable: false` drop out; no applicable section rated → not evaluated. Detail flags `deployAutomated: false` |
| `security` | 0.5 × posture rating + 0.5 × issue score, where issue score = 10 − min(Σ issue penalties, 8) with critical −3, high −1.5, medium −0.7, low −0.3 (no issues → 10); floor 2 on the issue part |
| `performance` | same blend as security: 0.5 × posture rating + 0.5 × issue score (shared issue-penalty table) |
| `architecture` | same blend: 0.5 × architecture rating + 0.5 × issue score (shared issue-penalty table) |
| `accessibility` | `applicable: false` (no UI) → not evaluated; otherwise same blend: 0.5 × rating + 0.5 × issue score (shared issue-penalty table) |
| `compliance` | same blend: 0.5 × compliance posture rating + 0.5 × issue score (shared issue-penalty table) |
| `observability` | same blend: 0.5 × observability posture rating + 0.5 × issue score (shared issue-penalty table) |

`overall` = mean of the evaluated dimensions. A dimension whose agent data file is missing is **not evaluated** — the stats baseline only *modulates* dimensions whose agent actually ran (documentation needs at least one agent rating; test-coverage needs `tests-data.json`). **Never recompute or adjust scores by hand** — wrong-looking score means wrong data: fix the data file and rerun. Reviewers re-derive by re-running `score_quality.py` on the same audit dir.

## Phase 5 assembly

`report-data.json`'s `scores` merges both score files (rules in `references/report-data.md`): `dimensions` = union of `scores.json` (dependency) + `quality-scores.json` (quality); `overall` = mean of **all** evaluated dimensions, rounded to 1 decimal, labeled with the same thresholds. The dependency `dependencies` rows come from `scores.json` as before. **In a re-audit**, `scoreTrend` additionally carries the previous report's dimension values verbatim next to the current ones (`references/report-data.md`); **in a delta**, only the dependency scores exist and the Scores section says why.

## Verification

1. Re-run `score_quality.py <audit-dir>` → identical scores.
2. Spot-check the data: do the ratings have evidence? are the claim checks real? is the coverage number from actual tool output? do the duplication/long-function numbers match `analysis.json`?
3. Challenge judgment calls (ratings, pattern severities, gap criticality) with counter-evidence — the formulas are deterministic, the inputs are not.