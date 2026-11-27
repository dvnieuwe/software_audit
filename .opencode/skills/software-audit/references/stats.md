# stats.json — the quantitative baseline

`audit-report/stats.json` + `audit-report/stats.md` are written by the **`stats-collector`** agent in **phase 1**, in parallel with recon. They are the audit's single source of truth for every quantitative statement and every score computed later — findings density, test-to-code ratio, documentation coverage, per-language weight.

## How it is produced

```
python3 <skill-dir>/scripts/collect_stats.py <target> --out-dir <audit-dir> [--exclude GLOB ...]
```

- Stdlib-only, read-only — runs in static mode as well as sandbox mode.
- `stats.json` is machine-readable (schema below); `stats.md` is the human-readable rendering plus an `## Agent notes` section the stats agent fills in (exclusions applied, anomalies, interpretation).
- Default exclusions: VCS dirs, dependency caches, build outputs, the audit-report dir itself. Lockfiles, minified/generated assets, binaries, and files > 32 MiB are counted as *skipped*, not line-counted. Vendored code inside the tree **is** counted unless explicitly excluded — the stats agent decides and documents this.

## Definitions

| Bucket | Meaning |
| ------ | ------- |
| `lines_code` | non-blank, non-comment lines in source files |
| `lines_doc` | comment lines in source/test files + Python docstring lines + all non-blank lines of doc files (`*.md`, `*.rst`, …) |
| `lines_test` | code lines inside test files (`tests/`, `test_*.py`, `*_test.go`, `*.spec.*`, …); their comments count as doc |
| `lines_blank` | empty or whitespace-only lines in analyzed text files |

The three content buckets are disjoint; `lines_all` is their sum plus blanks. Per-language entries use the same buckets, so `lines_code` per language = source-file code lines, `test` = test-file code lines.

## Schema (top level)

```jsonc
{
  "schema": "software-audit/stats@1",
  "generated": "ISO-8601",
  "root": "analyzed path",
  "excluded_dirs": ["…"],           // built-in dir exclusions
  "extra_excludes": ["…"],          // --exclude globs actually used
  "project":  { "size_bytes": 0, "file_count": 0 },          // everything on disk
  "analyzed": { "size_bytes": 0, "file_count": 0,
                "skipped": { "lockfile": {"files":0,"bytes":0}, "…": {} } },
  "totals": { "lines_code": 0, "lines_doc": 0, "lines_test": 0,
              "lines_blank": 0, "lines_all": 0 },
  "ratios":  { "test_to_code": 0.0, "doc_to_code": 0.0,
               "avg_loc_per_analyzed_file": 0.0 },
  "languages": [ { "language": "Python", "files": 0, "code": 0, "doc": 0,
                   "test": 0, "blank": 0, "bytes": 0 } ],   // sorted by code desc
  "top_files_by_code": [ { "path": "…", "code": 0 } ],      // top 10
  "notes": ["classifier limitations, …"]
}
```

## How downstream agents use it

- **Task agents** (phase 2) quantify their evidence against it: e.g. *findings per KLOC* = registered findings / (`lines_code` / 1000), *test-to-code ratio* straight from `ratios`, per-language weight from `languages`.
- **`main-auditor`** (phase 3–4) uses it in synthesis: severity in context (a missing test suite matters more when `lines_test` ≈ 0), and quantified statements in the findings register.
- **The orchestrator** (phase 5) puts the headline numbers — size, LOC, doc/test ratios, top languages — into `REPORT.md` ("Scope & method") and `report-data.json`, so the HTML report can show the same numbers.
- **Scoring rules** (added in later steps) anchor here: every score must cite `stats.json` as its denominator, never ad-hoc recomputed numbers.

## Rules

1. Never recompute the baseline ad-hoc in another agent — read `stats.json`.
2. Never edit `stats.json` by hand; it is the script's output. Corrections happen as reruns (with different `--exclude`) plus agent notes.
3. If the numbers look wrong (e.g. vendored code dominating), the fix is a rerun with exclusions — not silent adjustment.
4. Monorepos: if components should be scored separately, run the script per component with the same `--out-dir`-style naming (`stats-<component>.json`) and say so in the agent notes.