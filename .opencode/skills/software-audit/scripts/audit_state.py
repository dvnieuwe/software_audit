#!/usr/bin/env python3
"""Detect the state of an audit directory: fresh, interrupted, or complete.

Usage:
    python3 audit_state.py [AUDIT_DIR] [--target TARGET] [--json]

Defaults:
    AUDIT_DIR    audit-report
    --target     (optional) when given, also checks whether the target
                 changed since the recorded revision.json (resume safety)

The audit's shared state lives in files under the audit dir — so the disk
*is* the ledger. This script derives, deterministically and read-only:

    - lifecycle   fresh (nothing to resume) | interrupted (partial
                  artifacts) | complete (REPORT.md + valid report-data.json
                  + report-consistency.json — the check_report.py gate
                  must have passed before a run counts as finished)
    - per phase   complete | partial | missing, with the artifacts checked
    - phase 2     per-agent: done / missing / corrupt, from the planned
                  agent set in plan.json (full registry when absent)
    - resume plan what to re-run, applying the dirty-propagation rule:
                  a phase may only be skipped when it and every upstream
                  phase is complete — re-running a phase invalidates all
                  phases downstream of it
    - target      unchanged / changed since the recorded revision (pin
                  comparison via pin_revision.py), and any recorded agent
                  failures from failures.json

Run it at startup (before asking the lifecycle question), and after any
interruption. Python 3 standard library only — runs in static mode.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pin_revision as pr

SCHEMA = "software-audit/audit-state@1"

# phase-2 registry: agent id → required output file(s) under the audit dir.
# Secondary artifacts (analysis.json etc.) are listed as "extra" info only.
AGENT_OUTPUTS: dict[str, list[str]] = {
    "stats-collector": ["stats.json"],
    "dependency-auditor": ["deps-data.json", "scores.json"],
    "documentation-auditor": ["docs-data.json"],
    "code-quality-auditor": ["quality-data.json"],
    "test-coverage-auditor": ["tests-data.json"],
    "ai-readiness-auditor": ["ai-data.json"],
    "build-run-auditor": ["build-data.json"],
    "crash-hunter": ["crash-data.json"],
    "cicd-auditor": ["cicd-data.json"],
    "security-auditor": ["security-data.json"],
    "performance-auditor": ["perf-data.json"],
    "architecture-auditor": ["arch-data.json"],
    "accessibility-auditor": ["a11y-data.json"],
    "compliance-auditor": ["compliance-data.json"],
    "observability-auditor": ["ops-data.json"],
    "fix-verification": ["fix-status.json"],  # main-auditor pass, re-audit only
}

# phase-1 artifacts are per-agent too: recon.md ← explore, stats ← stats-collector
PHASE1_ARTIFACTS = {"recon.md": "explore", "stats.json": "stats-collector"}

PHASE_ARTIFACTS: dict[str, list[str]] = {
    "0": ["audit-context.md", "layout.json", "plan.json", "revision.json"],
    "3": ["findings-draft.md"],
    "4": ["verdicts-reviewer1.md", "verdicts-reviewer2.md"],
    "5": ["REPORT.md", "report-data.json", "report-consistency.json"],
}

PHASE_NAMES = {"0": "startup", "1": "recon & stats", "2": "task audits",
               "3": "synthesis", "4": "verification", "5": "final report"}


def load_json_if(path: Path):
    """None (missing), 'corrupt' (unparseable/not an object), or the dict."""
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return "corrupt"
    return doc if isinstance(doc, dict) else "corrupt"


def artifact_state(audit: Path, rel: str) -> str:
    """present | missing | corrupt — JSON files must parse to an object."""
    path = audit / rel
    if not path.is_file():
        return "missing"
    if rel.endswith(".json"):
        return "present" if load_json_if(path) != "corrupt" else "corrupt"
    try:
        return "present" if path.stat().st_size > 0 else "corrupt"
    except OSError:
        return "corrupt"


def plan_of(audit: Path) -> dict:
    plan = load_json_if(audit / "plan.json")
    return plan if isinstance(plan, dict) else {}


def planned_agents(plan: dict) -> tuple[list[str], bool]:
    """Phase-2 agent ids planned for this run; (agents, plan_usable)."""
    agents = plan.get("agents")
    if isinstance(agents, list):
        known = [a for a in agents if a in AGENT_OUTPUTS]
        if known:
            return known, True
        return [], False
    # no usable plan → assume the full registry (quick-scan cuts are unknown)
    return list(AGENT_OUTPUTS), False


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("audit_dir", nargs="?", default="audit-report",
                    help="the audit directory to inspect (default: audit-report)")
    ap.add_argument("--target", default=None,
                    help="target directory — checks it against the recorded revision.json")
    ap.add_argument("--json", action="store_true", help="print the raw state JSON")
    args = ap.parse_args()

    audit = Path(args.audit_dir)
    plan = plan_of(audit)
    lifecycle_plan = str(plan.get("lifecycle") or "").lower()

    # ---- lifecycle ----------------------------------------------------------
    report = load_json_if(audit / "report-data.json")
    report_md = artifact_state(audit, "REPORT.md")
    consistency = load_json_if(audit / "report-consistency.json")
    if not audit.is_dir() or not any(audit.iterdir() if audit.is_dir() else []):
        lifecycle = "fresh"
    elif report == "corrupt":
        lifecycle = "interrupted"
    elif isinstance(report, dict) and isinstance(report.get("meta"), dict) \
            and isinstance(report.get("findings"), list) and report_md == "present" \
            and isinstance(consistency, dict):
        lifecycle = "complete"
    else:
        lifecycle = "interrupted"

    state = {
        "schema": SCHEMA,
        "auditDir": str(audit),
        "lifecycle": lifecycle,
        "planLifecycle": lifecycle_plan or None,
        "phases": {},
        "agents": {},
        "resumePlan": None,
        "target": None,
        "failures": [],
        "notes": [],
    }

    # ---- phases 0, 3, 4, 5 ---------------------------------------------------
    for phase, artifacts in PHASE_ARTIFACTS.items():
        states = {a: artifact_state(audit, a) for a in artifacts}
        if all(s == "present" for s in states.values()):
            status = "complete"
        elif all(s == "missing" for s in states.values()):
            status = "missing"
        else:
            status = "partial"
        state["phases"][phase] = {"status": status, "artifacts": states}

    # ---- phase 1 (per-artifact, agent-mapped) --------------------------------
    p1_states = {a: artifact_state(audit, a) for a in PHASE1_ARTIFACTS}
    state["phases"]["1"] = {
        "status": ("complete" if all(s == "present" for s in p1_states.values())
                   else "partial" if any(s != "missing" for s in p1_states.values())
                   else "missing"),
        "artifacts": p1_states,
    }

    # ---- phase 2 (per-agent, from the planned set) ----------------------------
    agents, plan_usable = planned_agents(plan)
    for agent in agents:
        states = {f: artifact_state(audit, f) for f in AGENT_OUTPUTS[agent]}
        done = all(s == "present" for s in states.values())
        state["agents"][agent] = {"done": done, "artifacts": states}

    # quality-scores.json is written by the orchestrator after all agents —
    # except in delta audits, where whole-project quality scoring is skipped
    # by design (delta findings are not whole-project scores).
    qs = artifact_state(audit, "quality-scores.json")
    qs_expected = lifecycle_plan != "delta"
    any_agent_done = any(a["done"] for a in state["agents"].values())
    p2_complete = bool(state["agents"]) and all(a["done"] for a in state["agents"].values()) \
        and (qs == "present" or not qs_expected)
    state["phases"]["2"] = {
        "status": "complete" if p2_complete
                  else "partial" if any_agent_done or qs == "present"
                  else "missing",
        "qualityScores": qs,
        "qualityScoresExpected": qs_expected,
    }

    if not plan_usable and state["lifecycle"] != "fresh":
        state["notes"].append(
            "plan.json missing or has no agent list — the planned phase-2 set is "
            "unknown; confirm the depth with the user before resuming (full "
            "registry checked instead)")
    if lifecycle == "complete":
        state["notes"].append(
            "a finished audit exists — offer re-audit (verify fixes), delta (audit "
            "what changed since it), or a fresh audit; archive the old dir before "
            "starting any new run")
    for agent, v in state["agents"].items():
        corrupt = [f for f, s in v["artifacts"].items() if s == "corrupt"]
        if corrupt:
            state["notes"].append(
                f"{agent}: corrupt output ({', '.join(corrupt)}) — rename it to "
                f"<name>.partial before re-running, to preserve the audit trail")

    # ---- resume plan (dirty propagation) --------------------------------------
    # A phase re-runs when it is incomplete, or when any earlier phase re-runs
    # (its inputs changed). Within phase 2, a *complete* upstream means only
    # the missing agents re-run; a re-run upstream means the whole phase 2.
    if lifecycle == "interrupted":
        rerun: dict[str, list[str]] = {p: [] for p in PHASE_NAMES}
        dirty = False
        for phase in PHASE_NAMES:
            info = state["phases"][phase]
            if dirty:
                rerun[phase] = ["*"] if phase != "2" else ["all agents"]
            elif info["status"] != "complete":
                if phase == "2":
                    rerun["2"] = [a for a, v in state["agents"].items() if not v["done"]]
                    if not rerun["2"] and info["status"] == "missing":
                        rerun["2"] = ["all agents"]
                else:
                    rerun[phase] = [a for a, s in info["artifacts"].items()
                                    if s != "present"] or ["*"]
                dirty = True
        state["resumePlan"] = {
            "rerunPhases": [p for p in PHASE_NAMES if rerun[p]],
            "rerunAgents": rerun["2"],
            "detail": rerun,
            "skipPhases": [p for p in PHASE_NAMES if not rerun[p]],
            "note": "re-run everything from the first incomplete phase onward; within "
                    "phase 2 only the agents with missing/corrupt output re-run "
                    "(sandbox: build-run-auditor first when it is among them); a "
                    "re-run phase makes every downstream phase stale even if its "
                    "files exist",
        }

    # ---- target change check ---------------------------------------------------
    if args.target:
        recorded = load_json_if(audit / "revision.json")
        if recorded == "corrupt":
            state["target"] = {"checked": False, "reason": "revision.json corrupt"}
        elif isinstance(recorded, dict):
            tgt = Path(args.target)
            if not tgt.is_dir():
                state["target"] = {"checked": False,
                                   "reason": f"target not a directory: {args.target}"}
            else:
                same, why = pr.compare_pins(recorded.get("pin") or recorded,
                                            pr.pin_of(tgt.resolve()))
                state["target"] = {"checked": True, "changed": not same, "detail": why}
                if not same:
                    state["notes"].append(
                        "TARGET CHANGED since the recorded revision — a plain resume "
                        "would mix stale evidence with fresh; offer a fresh audit or a "
                        "delta audit since the recorded revision instead")
        else:
            state["target"] = {"checked": False,
                               "reason": "no revision.json recorded (pre-lifecycle run)"}

    # ---- recorded failures -------------------------------------------------------
    failures = load_json_if(audit / "failures.json")
    if isinstance(failures, dict) and isinstance(failures.get("failures"), list):
        state["failures"] = failures["failures"]
        if failures["failures"]:
            counts: dict[str, int] = {}
            for f in failures["failures"]:
                counts[str(f.get("agent") or "?")] = counts.get(str(f.get("agent") or "?"), 0) + 1
            state["notes"].append(
                "recorded agent failures: "
                + ", ".join(f"{k}×{v}" for k, v in sorted(counts.items()))
                + " — retry once on resume, then mark the dimension not evaluated "
                "(agent failed) if it fails again")

    # ---- output --------------------------------------------------------------------
    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return

    lines = [f"audit state: {state['lifecycle']}  ({audit})"]
    if state["lifecycle"] == "fresh":
        lines.append("  no previous audit found — start fresh and ask the standard "
                     "startup questions")
        for n in state["notes"]:
            lines.append(f"  note: {n}")
        print("\n".join(lines))
        return
    for phase in PHASE_NAMES:
        info = state["phases"][phase]
        lines.append(f"  phase {phase} ({PHASE_NAMES[phase]}): {info['status']}")
        if info["status"] == "partial":
            bad = [a for a, s in info.get("artifacts", {}).items() if s != "present"]
            if bad:
                lines.append(f"    missing/corrupt: {', '.join(bad)}")
    if state["agents"]:
        done = [a for a, v in state["agents"].items() if v["done"]]
        missing = [a for a, v in state["agents"].items() if not v["done"]]
        if done:
            lines.append(f"    agents done: {', '.join(done)}")
        if missing:
            lines.append(f"    agents missing/corrupt: {', '.join(missing)}")
    if state["target"]:
        t = state["target"]
        if t.get("checked"):
            lines.append(f"  target: {'CHANGED' if t['changed'] else 'unchanged'} — {t['detail']}")
        else:
            lines.append(f"  target: not checked — {t.get('reason')}")
    if state["resumePlan"]:
        plan_r = state["resumePlan"]
        detail = "; ".join(f"phase {p}: {', '.join(v)}" for p, v in plan_r["detail"].items() if v)
        lines.append(f"  resume plan → {detail}")
    if state["failures"]:
        lines.append(f"  recorded failures: {len(state['failures'])} (see failures.json)")
    for n in state["notes"]:
        lines.append(f"  note: {n}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
