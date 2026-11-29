# deps-data.json & scores.json — dependency & tooling audit

The **`dependency-auditor`** agent (phase 2) inventories every tool and library the project uses and produces the audit's quantitative dependency scores. Data flow:

```
dependency-auditor
   ├── reads manifests + lockfiles (+ installs & queries resolved versions in sandbox mode)
   ├── looks up latest versions, advisories, licenses (registry APIs / web)
   ├── writes audit-report/deps-data.json          ← raw data (schema below)
   ├── runs scripts/score_dependencies.py
   │       → audit-report/scores.json              ← deterministic scores (schema below)
   └── writes audit-report/evidence/dependencies.md ← evidence + candidate findings
```

**Delta audits** (`references/lifecycle.md`): the dependency audit stays **global** — manifests, lockfiles, and advisories are whole-project facts, not properties of the changed files — with emphasis on manifest/lockfile entries that changed in the delta range. Dependency scores are the only scores a delta audit produces.

Phase 5 copies `scores.json`'s `dimensions`/`overall` and its enriched `dependencies` rows into `report-data.json` (`scores` + `dependencies` fields) — the HTML report renders the Scores section and the dependency table from them.

## Version resolution — static vs. sandbox

The audit mode decides how exact the "used version" is. Record `resolution` per dependency:

| `resolution` | Meaning | Typical in |
| --- | --- | --- |
| `installed` | resolved from an actual install — exact | sandbox |
| `lockfile` | read from a lockfile — exact pin | static & sandbox |
| `manifest-range` | only a constraint is known (`>=2.0`); version `null` | static |
| `unknown` | not determinable | either |

Static mode is **less exact by design**: manifest ranges cannot be scored as fresh (they score `unknown`), and that uncertainty shows up in the freshness score instead of being papered over. The evidence file should say which level each entry achieved.

## deps-data.json — schema

```jsonc
{
  "schema": "software-audit/deps@1",
  "generated": "ISO-8601",
  "target": "…",
  "mode": "static | sandbox",
  "vulnCheck": "checked | unavailable",        // unavailable → vulnerability score = not evaluated
  "ecosystems": ["pip", "npm", …],
  "dependencies": [
    {
      "name": "flask",
      "ecosystem": "pip",                        // pip | npm | cargo | go | gem | maven | composer | mix | pub | system | …
      "type": "library",                        // library | tool | runtime
      "direct": true,                            // direct manifest entry vs transitive
      "used": { "version": "2.28.0", "resolution": "lockfile" },
                                                   // version null + resolution "manifest-range" for un-resolved ranges
      "latest": { "version": "3.1.0", "released": "2026-09-01" },   // released optional
      "vulnerabilities": [
        { "id": "GHSA-…/CVE-…", "severity": "critical | high | medium | low",
          "summary": "…", "fixedIn": "2.31.0", "source": "osv | ghsa | nvd | npm-audit | pip-audit | web | vendor" }
      ],                                          // [] when checked and clean
      "license": { "spdx": "BSD-3-Clause", "category": "permissive",
                    "source": "registry | package | web | assumed", "note": "why this could be a problem, if it could" }
    }
  ],
  "notes": ["anything the next agent should know — exclusions, uncertainty, oddities"]
}
```

Only `advisories affecting the used version` belong in `vulnerabilities` — check the affected range, don't name-match.

## License categories

| Category | Typical SPDX ids | Deduction | Report note |
| --- | --- | ---: | --- |
| `permissive` | MIT, Apache-2.0, BSD-2/3-Clause, ISC, Zlib, Python-2.0, … | 0 | — |
| `weak-copyleft` | LGPL-2.1/3.0, MPL-2.0, EPL-2.0, CDDL | −0.5 | note when dynamic-linking/static-boundary caveats apply |
| `strong-copyleft` | GPL-2.0/3.0 (+only/or-later) | −2.5 | **IP risk** if the code is distributed — viral for linked work; build-time-only tools are usually fine but say so |
| `network-copyleft` | AGPL-3.0, SSPL-1.0, OSL-3.0 | −3.5 | **IP risk for hosted/SaaS use** — network interaction can trigger source obligations |
| `commercial` | (proprietary/vendor ids) | −0.5 | flag obligations: seats, attribution, redistribution limits |
| `unknown` | — (unverifiable) | −1.5 | **risk by uncertainty** — cannot clear IP due diligence |

Set a category only when actually verified (registry metadata, package LICENSE file, SPDX page). `source: "assumed"` entries score as `unknown` — guess strong, not permissive.

## scores.json — schema & formulas

`scripts/score_dependencies.py` computes all of it deterministically. **Never recompute scores by hand** — if a score looks wrong, the data is wrong; fix `deps-data.json` and rerun. Reviewers re-derive scores by re-running the script on the same input.

```jsonc
{
  "schema": "software-audit/scores@1",
  "generated": "ISO-8601", "source": "audit-report/deps-data.json", "mode": "…",
  "dependency_count": 0,
  "dimensions": {
    "freshness":     { "score": 0.0, "label": "…", "detail": "…", "status_counts": { } },
    "vulnerability": { "score": 0.0, "label": "…", "detail": "…", "by_severity": { }, "affected": [ ] },
    "license":       { "score": 0.0, "label": "…", "detail": "…", "by_category": { }, "concerns": [ ] }
  },
  "overall":         { "score": 0.0, "label": "…", "detail": "mean of …" },
  "dependencies": [ /* enriched per-dependency rows, see below */ ],
  "notes": [ ]
}
```

### Freshness (how current are the tools & libraries?)

Per dependency, compare `used` vs `latest` (numeric version parts; pre-release/build tags ignored):

| Status | Means | Points |
| --- | --- | ---: |
| `current` | used = latest | 10 |
| `patch-behind` | same major.minor, older patch | 8 |
| `minor-behind` | same major, older minor | 6 |
| `major-behind` | older major | 3 |
| `unknown` | version or latest not determinable (incl. manifest ranges, unparseable, or used > latest — lookup data odd) | 5 |

Score = weighted mean: direct dependencies count double (weight 2) vs transitive (weight 1). `label` per the thresholds below.

### Vulnerability (exposure to known advisories)

Start at 10. Per dependency, deduct per advisory affecting the used version: critical **−3**, high **−1.5**, medium **−0.5**, low **−0.2**, unknown severity **−0.5**. Capped at **−6 per dependency** (one very broken package can't alone zero the system; several do). Score = 10 − total deduction, floor 0. If `vulnCheck: "unavailable"` → score `null`, label **not evaluated**.

### License (license hygiene)

Start at 10. Per dependency, deduct per the category table above. Score = 10 − total, floor 0. Every `strong-copyleft` / `network-copyleft` / `commercial` / `unknown` dependency lands in `concerns` (weak-copyleft too, when it carries a note) with a human note on the actual risk — GPL build tool vs GPL library in shipped code are very different risks, and the note should say which case this is.

### Labels & overall

| Score | Label |
| --- | --- |
| ≥ 8.5 | `good` |
| ≥ 7 | `ok` |
| ≥ 5 | `attention` |
| < 5 | `poor` |
| `null` | `not evaluated` |

`overall` = mean of the evaluated dimensions (skipping `null`s); `null` when nothing was evaluated.

## Report integration

Phase 5 (orchestrator):

1. `report-data.json` gains `scores` (= `scores.json`'s `dimensions` + `overall`) and `dependencies` (= the enriched rows). Schema: `references/report-data.md`. The HTML template renders the Scores cards + the dependency table from these.
2. `REPORT.md` gains a **Scores** section after the executive summary: the three scores + overall, the per-dependency table, and the concerns list.
3. Every score quoted anywhere must be traceable to `scores.json` — no ad-hoc arithmetic in the report text.

## Verification

Reviewers re-derive by:

1. Re-running the script on `audit-report/deps-data.json` → identical scores (deterministic).
2. Spot-checking the data: is the used version real (lockfile/install evidence)? is each advisory actually in range for that version? is each license category backed by metadata or a LICENSE file?
3. Challenging **category** assignments and **freshness** calls (a wrong `latest` makes everything look stale) — the enriched rows carry the evidence pointers.