# lifecycle.md — fresh, resume, re-audit, delta

Audits are long, and they repeat. The skill therefore supports **four lifecycles**, chosen at startup from what already exists on disk:

| Lifecycle | When | What it does |
| --------- | ---- | ------------ |
| `fresh` | no previous audit | the normal flow (everything below assumes it) |
| `resume` | an **interrupted** audit exists and the target is unchanged | continue exactly where it stopped — re-ask nothing, re-run only what is missing |
| `re-audit` | a **complete** audit exists | full new audit + a **fix-verification pass** on the previous findings + score trend |
| `delta` | any complete audit (or an explicit base revision) | audit **only what changed** since the base — changed files plus their impact scope — and report against that scope |

Every lifecycle needs the audit to know **exactly which snapshot it ran against**: phase 0 pins it (`scripts/pin_revision.py` → `audit-report/revision.json`). Resume compares pins; delta uses the previous pin as its default base; every report cites it.

## Phase 0 — detect, then ask

```
scripts/audit_state.py audit-report --target <target>
        │  (deterministic, read-only — the disk IS the ledger)
        ▼
lifecycle question (only when a previous run exists)
        ▼
┌─────────────────────────────────────────────────────────────┐
│ interrupted → "Resume or start fresh?"                      │
│   resume offered only when target is UNCHANGED              │
│   target changed → fresh (recommended) or delta-since-pin   │
│ complete   → "Re-audit / delta / fresh?"                     │
│ fresh     → skip the question; record lifecycle "fresh"     │
└─────────────────────────────────────────────────────────────┘
```

Then:

- **fresh / re-audit / delta** → ask the four standard startup questions (goals, depth, model lineup, mode). For re-audit and delta, offer the previous run's recorded answers as the defaults in the question text.
- **resume** → do **not** re-ask the four questions; the recorded `audit-context.md` rules the run (changing goals/depth/mode/lineup mid-audit is a fresh audit, not a resume). Show the recorded configuration in the lifecycle question so the user consciously resumes *that* audit.

`audit_state.py` reports per-phase status, per-agent completion, corrupt artifacts, recorded failures, whether the target changed, and a resume plan. It is the single source of truth for "what is missing" — never guess from `ls`.

## Resume

The disk is the ledger: every phase writes files, so what exists *is* what finished. Resume re-runs **only** what is incomplete, then everything downstream of it.

**The dirty-propagation rule (soundness):** a phase may be skipped only when it *and every upstream phase* is complete. Re-running a phase changes its outputs, so every downstream phase re-runs too — even if its files exist. Verdicts written against a register that synthesis re-wrote are stale, not evidence.

- Phase 1 has per-artifact granularity: `recon.md` (← `explore`) and `stats.json` (← `stats-collector`) re-run independently.
- Phase 2 has per-agent granularity: only agents with missing or corrupt output re-run. **Sandbox sequencing still applies**: if `build-run-auditor` is among the missing, it runs first and alone, then the rest in parallel. `test-coverage-auditor` reuses the existing `build-data.json` when the build pass is already done.
- Phase 4 has per-reviewer granularity: only a missing reviewer's verdict file re-runs — *unless* synthesis re-ran, in which case both reviewers re-run. After any phase-4 re-run, `scripts/check_verdicts.py` re-verifies coverage before phase 5 (it re-derives from the register and both verdict files, so it costs nothing to re-run).
- Phase 5 is cheap and deterministic: re-run it whenever anything upstream re-ran (REPORT.md, report-data.json, REPORT.html, decks are all derived).

**Interrupted mid-write:** a truncated or unparseable data file is `corrupt` in `audit_state.py` output. Rename it to `<name>.partial-<n>` (preserve the audit trail — never delete evidence), then re-run the agent. Corrupt verdict/evidence markdown (zero bytes) is treated the same way.

**Failed agents:** when a subagent fails or times out, append a record to `audit-report/failures.json` (never overwrite it):

```jsonc
{
  "schema": "software-audit/failures@1",
  "failures": [
    { "phase": "2", "agent": "test-coverage-auditor", "attempt": 1,
      "error": "timeout after 20m during pytest run", "recorded": "ISO-8601" }
  ]
}
```

On resume (and during a live run), a failed agent gets **one retry**. If it fails again, its dimension is reported as *not evaluated (agent failed — see failures.json)* — never silently clean, never a guessed score. An agent-failure "not evaluated" is an honesty marker, distinct from *not applicable* and from *static mode*.

**Target changed during the interruption:** a plain resume would mix stale evidence with fresh — it is not offered. Offer a fresh audit or a **delta audit since the recorded revision** (the delta covers exactly what moved).

**Multi-repo:** resume applies per sub-repo (`audit_state.py audit-report/<repo-name>/`). Completed sub-repos are untouched; the pipeline continues with the first incomplete one; `SUMMARY.md` is written last, as always.

## Re-audit (verify fixes, re-score)

The audit lifecycle does not end at delivery: the user fixes things and comes back. A re-audit is a **full new audit** (same phases, same verification bar — a re-audit never weakens the dual review) plus two additions:

1. **Archive the previous run.** The existing `audit-report/` moves to `audit-report-prev-<ISO-stamp>/` (sibling). Two runs' outputs never share a directory. The archived `report-data.json` is the **previous report** for the whole re-audit, recorded in `audit-context.md` and `plan.json`.
2. **Fix-verification pass (phase 2).** Spawn `main-auditor` once with the fix-verification assignment, in parallel with the task agents: it takes the previous register (kept findings of the previous `report-data.json`) and re-derives each against the **current** code, writing `audit-report/fix-status.json` + `audit-report/evidence/fix-verification.md`:

```jsonc
{
  "schema": "software-audit/fix-status@1",
  "generated": "ISO", "target": "…", "previousReport": "audit-report-prev-…/report-data.json",
  "statuses": [
    { "previousId": "AUD-01", "status": "fixed",
      "evidence": "storage/db.py:51 — parameterized query; repro re-run, no injection",
      "currentId": null },
    { "previousId": "AUD-02", "status": "not-fixed",
      "evidence": "core/auth.py:12 — md5 unchanged",
      "currentId": "AUD-03" }        // the new register's matching finding
  ],
  "notes": []
}
```

Status definitions (each requires current-code evidence, re-derived like any finding):

| Status | Means |
| ------ | ----- |
| `fixed` | re-derived against the current code: gone (repro fails / path re-walks clean) |
| `partially-fixed` | the cited instance is gone but the class remains, or the fix is incomplete (rotation without history purge, one of two injection sites closed) |
| `not-fixed` | still present as found; `currentId` links the new finding that carries it |
| `regressed` | a verified fix from an earlier re-audit round is back — only settable when the previous report itself contains re-audit fix-status data marking it fixed |
| `obsolete` | the cited code no longer exists and no equivalent surface remains (feature removed) |

Rejected findings from the previous report are **not** fix-verified — they were adjudicated as unsound; verifying them would resurrect settled disputes. Record that in `fix-status.json` notes.

**Synthesis & review:** `main-auditor` merges `fix-status.json` during synthesis (dedupe: an unfixed previous finding and the new finding for the same issue are one finding — the new register is authoritative, the old ID lives in the fix table). Both reviewers additionally **challenge fix-status claims** like any other finding (re-derive `fixed`/`not-fixed` from the current code).

**Report additions (phase 5):**

- `REPORT.md` gains a **Fix verification** section after the scores: per-status counts, the full previous-findings table with status + evidence + the `currentId` link, and the score trend (previous vs current per dimension, copied verbatim from both reports — deltas are arithmetic on copied values, never recomputed scores).
- `report-data.json` gains `meta.lifecycle: "re-audit"` and a `reaudit` section (schema: `references/report-data.md`); the HTML report and both decks render it.
- `summary.overallRisk` describes the **current** audit; the fix table tells the trend story.

A quick-scan re-audit is allowed: fix verification covers every kept previous finding regardless of depth (that is its point); dimensions outside the quick-scan set show as not evaluated in the trend.

## Delta (audit what changed)

A delta audit answers "what did the changes since `<base>` break?" instead of re-scoring the world. Triggered when a complete previous audit exists and the user picks delta — or explicitly, with a named base (commit, tag, branch).

- **Base resolution:** default = the previous audit's recorded revision (`audit-report-prev-…/revision.json`); the user may name any revision instead. Deltas can chain: the previous audit may itself have been a delta.
- **Phase 1 additions:** run `scripts/analyze_arch.py` first (deterministic import graph), then
  `scripts/collect_changes.py <target> --base <rev> --out audit-report/changed-files.json --impact audit-report/arch-analysis.json`
  → per-file statuses, per-module/per-language counts, **impact scope** (modules that import changed modules, with their files), and **seams** (changed modules importing each other — the integration points that break). The stats baseline still runs **in full**: denominators stay comparable to previous audits.
- **Phase 2 scoping:** every task agent's spawn prompt names its scope from `changed-files.json` — the changed files plus its impact modules — and the mode rules verbatim. Within that scope the agents work exactly as in a full audit: same schemas, same finding format, same severity bars. Everything outside is **out of delta scope** and reported as such — never silently clean.
  - `dependency-auditor` stays **global** (manifests and advisories are whole-project facts), emphasizing changed manifest/lockfile entries.
  - `build-run-auditor` stays **global**: the whole system must still build and run; changed code cannot be excused by being small.
  - `crash-hunter` probes the changed surfaces and the seams first.
- **Scoring honesty:** quality scores are **not computed** in delta mode (`score_quality.py` is not run; `quality-scores.json` is absent) — data gathered on a subset would produce fake whole-project scores. The quality dimensions read *not evaluated (delta scope)*. Dependency scores **are** computed (they are manifest-global). `audit_state.py` knows this: it does not expect `quality-scores.json` when `plan.json` says delta.
- **Verification is never narrowed:** both reviewers re-derive every delta finding, and additionally check the seams — a change is verified at its integration points, not just in the changed lines.
- **Report additions:** `REPORT.md` gains a **Delta scope** section (base → head, commits, files by status, impact modules, seams — numbers copied verbatim from `changed-files.json`); `report-data.json` gains `meta.lifecycle: "delta"` and a `delta` section; findings carry `modeNote` like "delta scope — file changed in range `abc..def`". The executive summary leads with what the change broke, not with the whole project.
- **Requires git history.** A source snapshot cannot be delta-audited — say so and offer a full audit instead.
- **Multi-repo:** each sub-repo gets its own base revision (its previous `revision.json`); `changed-files.json` lives inside that sub-repo's audit dir.

## Archive protocol

Any new run (fresh, re-audit, delta) that finds an existing `audit-report/` moves it, unmodified, to `audit-report-prev-<YYYYMMDD-HHMMSS>/` before creating the new one. Never delete, never mix runs, never reuse a previous run's artifacts in place. In multi-repo audits the whole per-repo tree archives the same way. The pin of the archived run is the delta base and the re-audit reference; keeping it intact is what makes both honest.

## plan.json — the run contract

Phase 0 writes `audit-report/plan.json` right after the startup questions — the machine-readable contract of this run, and what makes resume deterministic:

```jsonc
{
  "schema": "software-audit/plan@1",
  "generated": "ISO-8601",
  "target": "…",
  "layout": "single-repo | monorepo | multi-repo",
  "lifecycle": "fresh | resume | re-audit | delta",
  "mode": "static | sandbox",
  "depth": "full | quick scan",
  "agents": ["security-auditor", "dependency-auditor", "…"],  // phase-2 agents this run launches
  "deltaBase": "rev | null",           // delta only
  "previousReport": "path | null",     // re-audit / delta reference
  "resumedFrom": "phase N | null",     // resume only
  "notes": []
}
```

The `agents` list is exactly what `audit_state.py` checks against on resume: planned agents with output are done; planned agents without output re-run. A quick scan's cuts stay cuts across an interruption.

## Verification

1. `audit_state.py` twice around a resume: identical status before, all-complete after.
2. Delta: `changed-files.json` totals match `REPORT.md`'s scope section verbatim; base commit matches the previous run's pin. **`scripts/check_report.py` machine-checks the delta-section numbers against `changed-files.json`** — its exit must be 0 before the report ships.
3. Re-audit: every kept previous finding appears exactly once in the fix table (`fixed` + `partially-fixed` + `not-fixed` + `regressed` + `obsolete` = previous kept count); trend values equal both reports' scores verbatim. **`scripts/check_report.py` machine-checks both** against the previous report's `report-data.json` when it is readable.
4. Resume: no phase skipped that is downstream of a re-run phase (dirty propagation); `revision.json` unchanged from before the interruption.
