#!/usr/bin/env python3
"""Verify dual-review coverage: every finding needs a verdict from BOTH reviewers.

Usage:
    python3 check_verdicts.py [AUDIT_DIR] [--out PATH] [--json]

Defaults:
    AUDIT_DIR    audit-report
    --out        <dir>/verdict-coverage.json

Reads:
    <dir>/findings-draft.md       the findings register (## AUD-<nn> headings)
    <dir>/verdicts-reviewer1.md   reviewer 1 verdicts (### AUD-<nn> blocks)
    <dir>/verdicts-reviewer2.md   reviewer 2 verdicts

Checks (deterministic, read-only — the disk is the ledger):
    missing      a register finding with no verdict block from a reviewer
    orphans      a verdict for an id that is not in the register — a renumbering
                 bug or stale verdicts written against a rewritten register
    duplicates   the same id with two verdict blocks in one reviewer file
    malformed    a verdict block without a valid "**Verdict**:" line
    excluded     a re-audit's `## Fix verification` section (fix-status
                 challenges reference the *previous* report's ids) is ignored
    false-negative blocks (### FN-<n>) are counted for information only — they
                 are routed through the *other* reviewer in phase 5, not here

Writes verdict-coverage.json and prints a summary. Exit code 0 when coverage is
complete, 1 when anything is missing — the orchestrator sends the gaps back to
the responsible reviewer (or to synthesis, for orphans) before adjudication.
Adjudicating without this check means a finding can reach the report unverified.
Python 3 standard library only — runs in static mode.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "software-audit/verdict-coverage@1"

VERDICTS = ("confirmed", "adjusted", "disputed", "insufficient-evidence")
REVIEWERS = ["reviewer1", "reviewer2"]

RE_FINDING = re.compile(r"^##\s+(AUD-\d+)\b", re.M)
RE_VERDICT_HEAD = re.compile(r"^###\s+(AUD-\d+)\b", re.M)
RE_FN_HEAD = re.compile(r"^###\s+(FN-\d+)\b", re.M)
RE_VERDICT_LINE = re.compile(r"\*\*Verdict\*\*:\s*(.+?)\s*$", re.M)
RE_HEADING = re.compile(r"^#{2,4}\s", re.M)


def fail(msg: str) -> None:
    print(f"check_verdicts: {msg}", file=sys.stderr)
    sys.exit(1)


def parse_blocks(text: str) -> dict[str, dict]:
    """Map AUD id → block info for one verdict file.

    Each block starts at a `### AUD-<nn>` heading and ends at the next
    heading of any level. Duplicates keep both occurrences (the last block's
    verdict line wins, and the id is flagged as a duplicate).

    A `## Fix verification` section (re-audit fix-status challenges) is
    excluded: it references the *previous* report's ids, which share the
    AUD- namespace with the current register and must not be counted as
    verdicts on this register.
    """
    cut = re.search(r"^##\s+Fix verification\b", text, re.M)
    if cut:
        text = text[:cut.start()]
    blocks: dict[str, dict] = {}
    for m in RE_VERDICT_HEAD.finditer(text):
        fid = m.group(1)
        start = m.end()
        nxt = RE_HEADING.search(text, start)
        end = nxt.start() if nxt else len(text)
        body = text[start:end]
        vm = RE_VERDICT_LINE.search(body)
        verdict = vm.group(1).strip().lower() if vm else None
        valid = verdict in VERDICTS
        info = blocks.get(fid) or {"count": 0, "verdict": None, "valid": False}
        info["count"] += 1
        info["verdict"] = verdict
        info["valid"] = valid
        blocks[fid] = info
    return blocks


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("audit_dir", nargs="?", default="audit-report",
                    help="directory holding findings-draft.md and both verdict files (default: audit-report)")
    ap.add_argument("--out", default=None,
                    help="output path (default: <dir>/verdict-coverage.json)")
    ap.add_argument("--json", action="store_true", help="print the raw coverage JSON")
    args = ap.parse_args()

    audit = Path(args.audit_dir)
    register_path = audit / "findings-draft.md"
    if not register_path.is_file():
        fail(f"findings-draft.md not found in {audit} — the register precedes "
             "verification; run check_verdicts after phase 3")
    register_ids = RE_FINDING.findall(register_path.read_text(encoding="utf-8", errors="replace"))

    notes: list[str] = []
    state = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(audit),
        "register": {
            "file": "findings-draft.md",
            "present": True,
            "findings": len(register_ids),
            "ids": register_ids,
        },
        "reviewers": [],
        "ok": True,
        "notes": notes,
    }

    for reviewer in REVIEWERS:
        rel = f"verdicts-{reviewer}.md"
        path = audit / rel
        entry = {
            "reviewer": reviewer,
            "file": rel,
            "present": path.is_file(),
            "verdicts": 0,
            "falseNegatives": 0,
            "missing": [],
            "orphans": [],
            "duplicates": [],
            "malformed": [],
        }
        state["reviewers"].append(entry)
        if not path.is_file():
            entry["missing"] = list(register_ids)
            notes.append(f"{rel} is missing — phase 4 incomplete for {reviewer}")
            state["ok"] = False
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        entry["falseNegatives"] = len(RE_FN_HEAD.findall(text))
        blocks = parse_blocks(text)
        entry["verdicts"] = sum(b["count"] for b in blocks.values())
        for fid in register_ids:
            if fid not in blocks:
                entry["missing"].append(fid)
        seen: set[str] = set()
        for fid in register_ids:  # keep register order, no double-flagging
            if fid in seen:
                continue
            seen.add(fid)
            if blocks.get(fid, {}).get("count", 0) > 1:
                entry["duplicates"].append(fid)
        for fid, info in blocks.items():
            if fid not in seen:
                entry["orphans"].append(fid)
            if not info["valid"] and info["count"] == 1:
                entry["malformed"].append(fid)
        if entry["missing"]:
            notes.append(f"{rel}: no verdict for {', '.join(entry['missing'])} — "
                        "send these finding ids back to the reviewer")
        if entry["orphans"]:
            notes.append(f"{rel}: verdict for unknown id {', '.join(entry['orphans'])} — "
                        "synthesis renumbered after review (or the verdict is stale); "
                        "reconcile via main-auditor before adjudication")
        if entry["duplicates"]:
            notes.append(f"{rel}: duplicate verdict block(s) for {', '.join(entry['duplicates'])}")
        if entry["malformed"]:
            notes.append(f"{rel}: verdict block without a valid '**Verdict**:' line "
                         f"({', '.join(entry['malformed'])})")
        if entry["missing"] or entry["orphans"] or entry["duplicates"] or entry["malformed"]:
            state["ok"] = False

    if len(register_ids) != len(set(register_ids)):
        state["ok"] = False
        dupes = sorted({f for f in register_ids if register_ids.count(f) > 1})
        notes.append(f"findings-draft.md: duplicate register id(s) {', '.join(dupes)} — "
                    "synthesis must assign unique ids")

    out_path = Path(args.out) if args.out else audit / "verdict-coverage.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return

    r = state["register"]
    print(f"verdict coverage: {'complete' if state['ok'] else 'INCOMPLETE'}  "
          f"({len(r['ids'])} findings, {state['reviewers'][0]['verdicts']} + "
          f"{state['reviewers'][1]['verdicts']} verdict blocks)")
    for entry in state["reviewers"]:
        line = (f"  {entry['reviewer']}: {entry['verdicts']} verdicts, "
                f"{entry['falseNegatives']} false-negative block(s)")
        problems = [p for p in (
            f"missing {entry['missing']}" if entry["missing"] else "",
            f"orphans {entry['orphans']}" if entry["orphans"] else "",
            f"duplicates {entry['duplicates']}" if entry["duplicates"] else "",
            f"malformed {entry['malformed']}" if entry["malformed"] else "",
        ) if p]
        line += f" — {'; '.join(problems)}" if problems else " — full coverage"
        if not entry["present"]:
            line = f"  {entry['reviewer']}: {entry['file']} MISSING"
        print(line)
    for n in notes:
        print(f"  note: {n}")
    print(f"wrote {out_path}")
    if not state["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
