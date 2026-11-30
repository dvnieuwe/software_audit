# deps-data.json & scores.json — dependency & tooling audit

The **`dependency-auditor`** agent (phase 2) inventories every tool and library the project uses and produces the audit's quantitative dependency scores. Data flow:

```
dependency-auditor
   ├── reads manifests + lockfiles (+ installs & queries resolved versions in sandbox mode)
   ├── writes the inventory to audit-report/deps-data.json  ← raw data (schema below)
   ├── runs scripts/check_advisories.py on deps-data.json
   │       → audit-report/osv-data.json        ← deterministic OSV.dev lookup, range-checked
   ├── runs scripts/check_registry.py on deps-data.json
   │       → audit-report/registry-data.json   ← deterministic registry lookup: latest
   │                                             versions + licenses, range resolution
   ├── merges the in-range OSV advisories back into deps-data.json (source: "osv"),
   │   adopts/repairs latest+license per the registry pass (registry-data.json is
   │   the recorded evidence), adds vendor advisories OSV will not carry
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
                                                   // version null + resolution "manifest-range" for un-resolved ranges;
                                                   // record the constraint itself under "range" (e.g. ">=2.0,<3") so the
                                                   // registry pass can resolve it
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

## Advisory lookups — the deterministic OSV pass

CVE ids and affected ranges are exactly the kind of fact an LLM can hallucinate, so the advisory data is **anchored by a script before the agent's own research is layered on**:

```
python3 <skill-dir>/scripts/check_advisories.py audit-report/deps-data.json
        → audit-report/osv-data.json
```

- Read-only HTTPS queries to OSV.dev (`querybatch` + one `GET /vulns/{id}` per unique advisory) — no install, no execution of the audited software, so it is allowed in **static mode** too.
- Every returned advisory is **range-checked against the used version** by the script: in-range ones land in `results[].advisories` (ready to merge), ones that do not cover the used version land in `results[].notInRange` — the evidence that the range was checked, not name-matched.
- Advisories whose ranges cannot be decided (`rangeCheck: "unknown-range"`) are included, flagged, and must be verified by hand before scoring them as anything but `unknown` severity.
- When the network is unavailable the script writes `vulnCheck: "unavailable"` and exits 0 — the agent then either verifies advisories another way or records `vulnCheck: "unavailable"` in `deps-data.json` (the vulnerability score reads *not evaluated*, never a fake clean).
- `--replay FILE` runs the same matching code offline against canned responses (tests use this; live queries are not re-run for verification).

**Merge rules:** the agent copies each in-range advisory into the dependency's `vulnerabilities` with `source: "osv"` (id, severity, summary, fixedIn as given — never reworded), then adds vendor advisories OSV does not carry with their own `source`. It must not soften an OSV severity; disagreeing with a severity goes in a note with evidence, not in the data.

`osv-data.json` (schema `software-audit/osv-data@1`) is part of the audit trail: reviewers spot-check it against `deps-data.json` — every `source: "osv"` advisory must be traceable to an in-range entry, and every not-in-range advisory that *looks* affected by name must genuinely not cover the used version.

## Registry lookups — the deterministic registry pass

"Latest version" and "license" are exactly the kind of fact an LLM can mistype — and a wrong `latest` makes every freshness call lie (stale looks current, current looks stale). The registry pass anchors them the same way the OSV script anchors advisory data:

```
python3 <skill-dir>/scripts/check_registry.py audit-report/deps-data.json
        → audit-report/registry-data.json
```

- Read-only HTTPS queries to the package registries (PyPI, npmjs, crates.io, rubygems, the Go module proxy) — no install, no execution of the audited software, so it runs in **static mode** too. Self-hosted mirrors are supported via per-registry `--pip-url` / `--npm-url` / … flags.
- For each dependency in a known ecosystem it records the registry's answer — `latest`, `released`, `license` (+ raw value + source) — plus, for `manifest-range` entries that record their constraint under `used.range`, the **highest registry version satisfying the range** (`resolvedRange`; a modest pip/npm constraint subset, anything undecidable is surfaced, never guessed).
- It compares its answers with what the agent recorded: a **disagreement is written to the notes** ("agent latest 3.0.0, registry says 3.1.0"). The agent fixes `deps-data.json` or justifies the disagreement with evidence (registries can lag or be wrong) — but the disagreement is on the record either way.
- Ecosystems without a fetcher are skipped with a reason; a package the registry does not know is an **error row** (usually a typo in the data — investigate, never paper over it).
- When the network is unavailable the script writes `registryCheck: "unavailable"` and exits 0 — the agent then relies on its own verified lookups and says so in the evidence; unverified data is never presented as checked.

**Merge rules:** adopt the registry's `latest` when the agent had none; repair a disagreeing `latest`/license (or justify in notes); keep `license.source` honest — registry metadata the script recorded is `source: "registry"` with `registry-data.json` as evidence. Like the OSV pass, the script is **not re-run live during verification** (registry answers drift by the hour) — reviewers verify by reading `registry-data.json` and spot-checking rows against the recorded answers; `--replay` runs the same code offline.

`registry-data.json` (schema `software-audit/registry-data@1`) is part of the audit trail, cited in the evidence file alongside `osv-data.json`.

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
2. Spot-checking the data: is the used version real (lockfile/install evidence)? is each advisory actually in range for that version? is each license category backed by metadata or a LICENSE file? Every `source: "osv"` advisory must match an in-range entry in `osv-data.json`; the OSV script is not re-run live (network answers drift) — replay the evidence file instead.
3. Challenging **category** assignments and **freshness** calls (a wrong `latest` makes everything look stale) — the enriched rows carry the evidence pointers.