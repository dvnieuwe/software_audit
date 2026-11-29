#!/usr/bin/env python3
"""Pin the exact audited revision of a target (reproducibility + resume safety).

Usage:
    python3 pin_revision.py TARGET --out audit-report/revision.json
    python3 pin_revision.py TARGET --check audit-report/revision.json

Writes (or checks) `revision.json` — the identity of the snapshot the audit
ran against. Every lifecycle feature needs it:

    - resume    — the audit may only resume when the target is unchanged,
                  otherwise stale evidence would silently mix with fresh
    - delta     — the recorded commit of the previous audit is the default
                  delta base ("audit what changed since then")
    - re-audit  — the report cites the audited revision so findings stay
                  traceable after the code moves on

Two kinds of pin, chosen automatically:

    git    target inside a git repository — commit, branch, commit date,
           and the dirty (uncommitted) file list. Authoritative.
    tree   no git — a coarse content fingerprint: sha256 over the sorted
           (relative path, size) pairs of every file, minus the standard
           exclusions (dependency caches, build outputs, VCS dirs — same
           exclusions as collect_stats.py). Detects added / removed /
           resized files; a same-size rewrite can slip through — say so
           in the report when running on a snapshot.

`--check` recomputes the current pin and compares it with the recorded one.
Exit codes for --check: 0 unchanged · 1 changed · 2 error. Read-only with
respect to the target. Python 3 standard library only, so it also runs in
static audit mode.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import collect_stats as cs

SCHEMA = "software-audit/revision@1"
MAX_DIRTY_LISTED = 50

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def fail(msg: str) -> None:
    print(f"pin_revision: {msg}", file=sys.stderr)
    sys.exit(2)


def git(args: list[str], root: Path) -> tuple[int, str]:
    """Run a git command in root; return (returncode, stdout). Never raises."""
    try:
        proc = subprocess.run(["git", "-C", str(root), *args],
                              capture_output=True, text=True, timeout=60)
        return proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def is_git_repo(root: Path) -> bool:
    code, _ = git(["rev-parse", "--git-dir"], root)
    return code == 0


def repo_layout(root: Path) -> tuple[str, str]:
    """(repo_root, target_prefix) — prefix is '' when root IS the repo root."""
    _c, top = git(["rev-parse", "--show-toplevel"], root)
    repo_root = top.strip()
    if not repo_root:
        return str(root), ""
    try:
        prefix = str(root.relative_to(Path(repo_root).resolve()))
    except ValueError:
        return str(root), ""
    return repo_root, "" if prefix == "." else prefix.replace("\\", "/")


def tree_fingerprint(root: Path) -> tuple[str, int]:
    """Coarse content fingerprint: sha256 over sorted 'relpath:size' lines."""
    entries: list[str] = []
    count = 0
    for _path, rel in cs.iter_files(root, [], prune_abs=None):
        try:
            size = _path.stat().st_size
        except OSError:
            continue
        entries.append(f"{rel}:{size}")
        count += 1
    digest = hashlib.sha256("\n".join(sorted(entries)).encode("utf-8")).hexdigest()
    return digest, count


def pin_of(root: Path) -> dict:
    if is_git_repo(root):
        code, commit = git(["rev-parse", "HEAD"], root)
        if code == 0 and commit.strip():
            _repo_root, prefix = repo_layout(root)
            _c, short = git(["rev-parse", "--short", "HEAD"], root)
            _c, branch = git(["rev-parse", "--abbrev-ref", "HEAD"], root)
            _c, date = git(["show", "-s", "--format=%cI", "HEAD"], root)
            _c, dirty_out = git(["status", "--porcelain"], root)
            dirty: list[str] = []
            for ln in dirty_out.splitlines():
                if not ln.strip():
                    continue
                path = ln[3:].strip()
                if prefix:
                    # status paths are repo-relative; keep only the target
                    # subtree and make them target-relative
                    if not path.startswith(prefix + "/"):
                        continue
                    path = path[len(prefix) + 1:]
                dirty.append(path)
            return {
                "kind": "git",
                "git": {
                    "commit": commit.strip(),
                    "short": short.strip(),
                    "branch": branch.strip() or "HEAD (detached)",
                    "committedAt": date.strip() or None,
                    "repoRoot": _repo_root,
                    "targetPrefix": prefix,
                    "dirtyFileCount": len(dirty),
                    "dirtyFiles": dirty[:MAX_DIRTY_LISTED],
                },
                "tree": None,
            }
    digest, count = tree_fingerprint(root)
    return {
        "kind": "tree",
        "git": None,
        "tree": {
            "fingerprint": digest,
            "fileCount": count,
            "method": "sha256 over sorted (relative path, size) pairs — coarse; "
                      "a same-size rewrite can slip through",
        },
    }


def compare_pins(recorded: dict, current: dict) -> tuple[bool, str]:
    """True when the target state is materially the same as the recorded pin."""
    if recorded.get("kind") != current.get("kind"):
        return False, "pin kind changed (git ↔ tree) — treat as changed"
    if current["kind"] == "git":
        r, c = recorded["git"], current["git"]
        if r["commit"] != c["commit"]:
            return False, (f"HEAD moved: {r['short']} → {c['short']}")
        if r["dirtyFiles"] != c["dirtyFiles"]:
            return False, "uncommitted changes differ from the recorded state"
        return True, f"{c['short']} ({c['branch']}), dirty files: {c['dirtyFileCount']}"
    r, c = recorded["tree"], current["tree"]
    if r["fingerprint"] == c["fingerprint"]:
        return True, f"fingerprint {c['fingerprint'][:12]} over {c['fileCount']} files"
    return False, f"fingerprint differs: {r['fingerprint'][:12]} → {c['fingerprint'][:12]}"


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", help="directory to pin")
    ap.add_argument("--out", default=None, help="write the pin to this path (default: audit-report/revision.json)")
    ap.add_argument("--check", default=None, metavar="REV_JSON",
                    help="compare the current target state against a recorded pin")
    args = ap.parse_args()

    root = Path(args.target)
    if not root.is_dir():
        fail(f"target is not a directory: {root}")
    root = root.resolve()

    if args.check:
        rec_path = Path(args.check)
        try:
            recorded = json.loads(rec_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            fail(f"cannot read recorded pin {rec_path}: {e}")
        same, why = compare_pins(recorded.get("pin") or recorded, pin_of(root))
        print(f"pin_revision: {'unchanged' if same else 'CHANGED'} — {why}")
        sys.exit(0 if same else 1)

    out = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target": str(root),
        "pin": pin_of(root),
        "notes": [],
    }
    if out["pin"]["kind"] == "tree":
        out["notes"].append(
            "no git repository — tree fingerprint is coarse; findings cite path:line "
            "against an unpinned snapshot"
        )
    if out["pin"]["kind"] == "git" and out["pin"]["git"]["dirtyFileCount"]:
        out["notes"].append(
            "the working tree is dirty: evidence was gathered against the dirty state, "
            "not the committed one"
        )

    out_path = Path(args.out) if args.out else Path("audit-report/revision.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pin = out["pin"]
    if pin["kind"] == "git":
        print(f"wrote {out_path} — {pin['git']['short']} ({pin['git']['branch']}), "
              f"dirty files: {pin['git']['dirtyFileCount']}")
    else:
        print(f"wrote {out_path} — tree fingerprint {pin['tree']['fingerprint'][:12]} "
              f"over {pin['tree']['fileCount']} files")


if __name__ == "__main__":
    main()
