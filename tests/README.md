# Tests — end-to-end fixture for the software-audit skill

A small, deliberately flawed sample repo (**tasks-api**) plus the harness to
exercise the whole skill against it. Two layers, one fixture:

1. **Deterministic regression suite** — no LLM, no network, ~5 seconds:

   ```bash
   python3 tests/run_tests.py
   ```

   Runs every script of the skill against the fixture or against crafted
   agent-data files and compares the results to golden values
   (`tests/expected/values.json`). Catches regressions in any formula,
   script, template, or schema before a real audit does.

2. **Live-audit benchmark** — the real thing, with the LLM agent fleet.
   The fixture has ~37 planted issues (`tests/expected-findings.json`);
   a good audit finds them. Run the skill against the fixture, then grade
   the finished report to get a recall score:

   ```bash
   python3 tests/run_tests.py --materialize          # → tests/fixture-repo
   # …run the software-audit skill against tests/fixture-repo (ask to
   #    "audit tests/fixture-repo", answer the startup questions)…
   python3 tests/grade_report.py audit-report/report-data.json
   ```

## Layout

```
tests/
├── run_tests.py             the runner (deterministic suite + materializer)
├── grade_report.py          grades a finished audit against the ground truth
├── expected-findings.json   the ground truth: every planted issue + matchers
├── expected/values.json     golden values (regenerate with --update)
├── conftest.py              keeps pytest out of the fixture sample repo
├── fixture/                 the tasks-api sample repo (audit target)
│   ├── core/  storage/  web/   seeded flaws: secrets, md5, alg=none, SQLi,
│   │                            yaml.load, div-by-zero, recursion, N+1, …
│   │                            plus absence seeds: zero logging, no health
│   │                            endpoint, audit trail with no retention
│   ├── templates/index.html     seeded a11y failures (no alt/label/lang)
│   ├── tests/test_api.py        3 happy-path tests, security paths untested
│   ├── docs/, README.md         seeded doc mismatches (run.py, 80%, plugins)
│   ├── .github/workflows/ci.yml seeded CI flaws (tag pins, continue-on-error)
│   ├── Dockerfile, deploy.sh    runs-as-root, password echoed to logs
│   └── requirements.txt         flask 2.0.1, PyYAML 5.3.1 (real CVEs)
└── data/                    crafted agent-data files (what the LLM agents
    ├── deps-data.json          would have written) — every scoring branch
    ├── osv-deps-input.json     crafted deps for the OSV replay test
    ├── osv-replay.json         canned OSV.dev responses (offline, deterministic)
    ├── registry-deps-input.json  crafted deps for the registry replay test
    ├── registry-replay.json     canned registry answers (offline, deterministic)
    ├── quality-full/           all 12 quality data files (sandbox flavor)
    ├── quality-minimal/        static flavor: missing files, a11y n/a
    ├── sample-report/          a complete phase-5 report-data.json + stats
    ├── sample-reaudit/          a finished re-audit: fix statuses + score trend
    └── sample-delta/             a finished delta audit: scope + seams
```

The fixture's git history is **materialized** by the runner (3 commits:
initial import → add `config/staging.cfg` with an AWS-style key → remove it),
so the deleted-secret-in-history seed is reproducible byte-for-byte and the
repo itself stays untracked. The credentials are the documented AWS example
keys — fake, but pattern-real.

## What the deterministic suite covers

| Test | What it pins down |
| --- | --- |
| `layout-detection` | `detect_layout.py`: single-repo, monorepo (workspaces), multi-repo, snapshot-without-git note |
| `stats-baseline` | `collect_stats.py` totals, ratios, per-language lines, top files |
| `code-metrics` | `analyze_code.py`: the 59-line `reconcile` function, `fmt_task` duplication (6 blocks / 22 lines) |
| `arch-graph` | `analyze_arch.py`: 4 modules, the core↔storage cycle, fan-in hotspots, external imports, `edgeList` for the delta impact scope |
| `deps-scoring` | `score_dependencies.py`: every freshness status, the −6/dep advisory cap, all license categories, weak-copyleft-with-note concern, unknown-severity advisory, computed notes |
| `quality-scoring-full` | `score_quality.py` with all data files: 15 dimension scores + overall, hand-verified against the documented formulas |
| `quality-scoring-minimal` | missing-file → *not evaluated* notes, not-applicable a11y, weighted-reweight path (technical rating absent), overall = mean of the evaluated only |
| `git-history` | 3 commits, the deleted secret findable in `git log -p`, absent from the working tree |
| `seed-inventory` | every planted issue still exists in the fixture (guards against accidental edits) |
| `pin-revision` | `pin_revision.py`: git pin (commit, branch, dirty list, targetPrefix), `--check` exit 0 = unchanged · 1 = changed, tree-fingerprint mode for snapshots |
| `audit-state` | `audit_state.py`: fresh / interrupted / complete classification, per-phase status, per-agent resume plan with dirty propagation, corrupt-artifact flag, target-change warning, `failures.json` surfacing; a finished report **without** `report-consistency.json` is interrupted, not complete |
| `collect-changes` | `collect_changes.py`: added/modified/renamed statuses with `oldPath`, aggregation, commit count over the range, impact scope from the import graph, internal seams, loud failure on an unresolvable base |
| `verdict-coverage` | `check_verdicts.py`: complete coverage passes; missing / orphan / duplicate / malformed verdict blocks each named and failing (exit 1); absent reviewer file; empty register; re-audit `## Fix verification` sections excluded (previous-report ids); missing register fails loudly |
| `report-consistency` | `check_report.py`: report ↔ register id sets, confirmed-finding severities, verdict trail vs the reviewers' own files, adjudication notes, the rule-derived `overallRisk` (info-only → clean), recomputed scores overall, re-audit fix-table accounting vs the previous report, delta numbers vs `changed-files.json` — each failure named and blocking (exit 1) |
| `osv-advisories` | `check_advisories.py` offline replay: in-range + fixedIn, `notInRange` exclusion (range-check, not name-match), CVSS-vector severity mapping, `last_affected` (not a fix), re-entering event chains, unknown ranges surfaced, GIT ranges skipped, ecosystem/unresolved skips, network-down → `vulnCheck: unavailable` |
| `registry-check` | `check_registry.py` offline replay: latest/license lookups recorded, agent-vs-registry disagreements on the record (stale latest, wrong license), manifest-range resolution (`>=2.25,<3` → 2.31.0, 3.0.0 excluded), unqueryable ecosystems skipped with reasons, network-down → `registryCheck: unavailable` + exit 0 |
| `secrets-sweep` | `check_secrets.py` on the materialized fixture: working-tree candidates (`SECRET_KEY`, `ADMIN_TOKEN`), the same values as history hits with commit attribution, the documented AWS example pair allowlisted with a reason (never silently dropped), redaction (full values never in the output), `token = request.headers…` reference not flagged, `--no-history` noted as skipped |
| `sast-sweep` | `check_sast.py` over the fixture, exactly: yaml.load ×2, md5, JWT alg none, f-string SQL ×5 (incl. multi-line call openings), verify=False, debug ×2, 0.0.0.0 bind, password echo; constant SQL *not* flagged; every candidate carries CWE + snippet + why |
| `report-build` | `build_report.py`: marker injection, `</` escaping of hostile titles (no script-tag breakout), data strings present |
| `lifecycle-reports` | `build_report.py` renders the re-audit section (fix statuses, `currentId` links, score trend) and the delta section (base → head, seams, scope note) from the lifecycle fixtures |
| `deck-build` | `build_deck.py`: MARP frontmatter, slide-count bands, rejected-findings / false-negatives / scorecard sections, numbers from `stats.json` |
| `lifecycle-decks` | `build_deck.py` renders the fix-verification and delta-scope slides for lifecycle data — and **no** lifecycle slides for a fresh report |
| `grader-selftest` | `grade_report.py` catches the seeds it must, flags severity misses, and reports misses honestly |
| `schema-checks` | crafted data and the sample reports validate against the documented shapes (incl. the adjudicationNote-required rule, lifecycle enums, fix-status statuses, delta fields) |

Filter with `-k <substring>`, list with `--list`.

## Updating the golden values

When you intentionally change a script, the template, or the fixture:

```bash
python3 tests/run_tests.py --update    # regenerate expected/values.json
git diff tests/expected/values.json     # review every changed number by hand
python3 tests/run_tests.py             # verify green
```

`--update` refuses to run with a `-k` filter (a partial golden file would
silently drop sections). The golden values were hand-verified against the
formulas in `references/deps.md` and `references/quality.md` when first
captured — keep that bar when regenerating.

## Adding a new seed

1. Plant the issue in `tests/fixture/` (keep it greppable).
2. Add a `SEED-xx` entry to `tests/expected-findings.json` — `paths` are
   literal substrings, `tokens` are regexes; a finding must match one of
   each. Choose `tier: "core"` only if a registered agent's brief covers it.
3. Extend the `SEED_MARKERS` list in `tests/run_tests.py` so the
   seed-inventory test guards it.
4. If the change alters deterministic numbers, regenerate the goldens.

## Grading a live audit

`grade_report.py` matches every finding and false negative of the finished
`report-data.json` against the ground truth and reports:

- per-seed status: caught / caught-severity-off / caught-rejected / missed
- recall per tier (`core` gates at 75% by default; `stretch` is informational)
- per-category recall, unmatched findings (for hand review)
- exit code 1 when core recall is below the gate — usable as a CI check

The grader is deliberately lenient about *wording* (path + topic regex) and
strict about *presence*: a live audit of the fixture is a benchmark of the
fleet, not of the grader.
