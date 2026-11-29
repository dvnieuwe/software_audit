#!/usr/bin/env python3
"""Collect the delta inventory for a delta (incremental) audit.

Usage:
    python3 collect_changes.py TARGET --base REV --out audit-report/changed-files.json
                                [--impact arch-analysis.json]

Defaults:
    --out       audit-report/changed-files.json

Enumerates, deterministically and read-only (runs in static mode), what
changed between a base revision and HEAD of a git repository:

    - per file: path, status (added / modified / deleted / renamed),
      detected language, top-level module (directory)
    - aggregate counts by status, by module, by language
    - commit count over the range, resolved base and head commits

`--impact arch-analysis.json` adds the blast radius: with the internal
import graph (produced by scripts/analyze_arch.py, which must list its
edges), every module that directly imports a changed module is reported
with its files — the *impact scope* every delta-scoped task agent audits
in addition to the changed files themselves. Only Python and JS/TS imports
are parsed (analyzer limitation); other languages get the changed files
and a note, never a fake graph.

Requires git history — a source snapshot cannot be delta-audited; say so
and fall back to a full audit. Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import collect_stats as cs

SCHEMA = "software-audit/changes@1"
MAX_IMPACT_FILES_LISTED = 500

STATUS_MAP = {"A": "added", "M": "modified", "D": "deleted", "T": "typechange"}


def fail(msg: str) -> None:
    print(f"collect_changes: {msg}", file=sys.stderr)
    sys.exit(1)


def git(root: Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(root), *args],
                              capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        fail(f"git failed: {e}")
    if proc.returncode != 0:
        fail(f"git {' '.join(args[:2])}… failed: {proc.stderr.strip()[:500]}")
    return proc.stdout


def module_of(rel_parts) -> str:
    return rel_parts[0] if len(rel_parts) > 1 else "(root)"


def repo_layout(root: Path) -> tuple[str, str]:
    """(repo_root, target_prefix) — prefix '' when the target is the repo root."""
    top = git(root, ["rev-parse", "--show-toplevel"]).strip()
    if not top:
        fail(f"{root} is inside a git worktree but its root cannot be resolved")
    try:
        prefix = str(root.relative_to(Path(top).resolve()))
    except ValueError:
        fail(f"{root} does not lie inside its git root {top} — odd worktree")
    return top, "" if prefix == "." else prefix.replace("\\", "/")


def language_stub(path: Path) -> str:
    """cs.language_of for files that may no longer exist (deleted)."""
    if not path.is_file():
        ext = path.suffix[1:].lower() if path.suffix else ""
        return cs.EXT_LANG.get(ext, "Unknown")
    return cs.language_of(path)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", help="directory of the audited git repository")
    ap.add_argument("--base", required=True,
                    help="base revision: commit, tag, or branch (default delta base)")
    ap.add_argument("--out", default=None,
                    help="output changed-files.json (default: audit-report/changed-files.json)")
    ap.add_argument("--impact", default=None, metavar="ARCH_JSON",
                    help="arch-analysis.json with an edge list — adds the impact "
                         "scope (modules that import changed modules)")
    args = ap.parse_args()

    root = Path(args.target)
    if not root.is_dir():
        fail(f"target is not a directory: {root}")
    root = root.resolve()

    # resolve base and head; keep the diff scoped to the target subtree when
    # the target is a subdirectory of the repository
    repo_root, prefix = repo_layout(root)
    try:
        base_commit = git(root, ["rev-parse", "--verify", args.base]).strip()
    except SystemExit:
        fail(f"base revision {args.base!r} does not resolve in {root}")
    head_commit = git(root, ["rev-parse", "HEAD"]).strip()

    # changed files (NUL-delimited, rename-aware)
    raw = git(root, ["diff", "--name-status", "-M", "-z", base_commit, head_commit])
    tokens = raw.split("\0")
    files: list[dict] = []
    i = 0

    def target_relative(path: str) -> str | None:
        """Repo-relative diff path → target-relative path (None: out of target)."""
        if not prefix:
            return path
        if not path.startswith(prefix + "/"):
            return None
        return path[len(prefix) + 1:]

    while i < len(tokens):
        if not tokens[i]:
            i += 1
            continue
        status = tokens[i]
        i += 1
        if status.startswith("R") or status.startswith("C"):
            old, new = target_relative(tokens[i]), target_relative(tokens[i + 1])
            i += 2
            if new is None:
                continue  # rename leaving/entering the target subtree — skip
            rel = new
            entry_status = "renamed" if status.startswith("R") else "copied"
            old_rel = old
        else:
            maybe = target_relative(tokens[i])
            i += 1
            if maybe is None:
                continue
            rel = maybe
            entry_status = STATUS_MAP.get(status[0], "other")
            old_rel = None
        rel_path = Path(rel)
        files.append({
            "path": rel,
            "status": entry_status,
            "language": language_stub(root / rel_path),
            "module": module_of(rel_path.parts),
            **({"oldPath": old_rel} if old_rel else {}),
        })

    files.sort(key=lambda f: f["path"])
    count_args = ["rev-list", "--count", f"{base_commit}..{head_commit}"]
    if prefix:
        count_args += ["--", prefix]
    commits = int(git(root, count_args).strip() or 0)

    by_status: dict[str, int] = {}
    by_module: dict[str, int] = {}
    by_language: dict[str, int] = {}
    for f in files:
        by_status[f["status"]] = by_status.get(f["status"], 0) + 1
        by_module[f["module"]] = by_module.get(f["module"], 0) + 1
        by_language[f["language"]] = by_language.get(f["language"], 0) + 1

    # ---- impact scope (blast radius) ----------------------------------------
    impact = None
    if args.impact:
        arch_path = Path(args.impact)
        try:
            arch = json.loads(arch_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            fail(f"cannot read {arch_path}: {e}")
        edges = arch.get("edgeList") or arch.get("edges_list") or []
        if not isinstance(edges, list) or not edges:
            impact = {
                "archAnalysis": str(arch_path),
                "modules": {},
                "files": {},
                "note": "no edge list in arch-analysis.json (regenerate it with a "
                        "current scripts/analyze_arch.py) — impact scope limited to "
                        "the changed files",
            }
        else:
            changed_modules = {f["module"] for f in files}

            def edge_pair(e):
                return (e[0], e[1]) if isinstance(e, list) \
                    else (e.get("from"), e.get("to"))

            pairs = [edge_pair(e) for e in edges]
            importers = sorted({src for src, dst in pairs
                                if dst in changed_modules and src not in changed_modules})
            seams = sorted([f"{src} → {dst}" for src, dst in pairs
                            if src in changed_modules and dst in changed_modules
                            and src != dst])
            impact = {
                "archAnalysis": str(arch_path),
                "modules": {},
                "files": {},
                "seams": seams,
                "note": "direct importers of changed modules per the import graph "
                        "(Python and JS/TS only — modules in other languages may "
                        "import changed code invisibly to the analyzer); 'seams' "
                        "lists changed modules that import each other — the "
                        "integration points synthesis and the reviewers must "
                        "cross-check even though both sides are in scope",
            }
            listed = 0
            truncated = False
            for mod in importers:
                impact["modules"][mod] = []
                for path, rel in cs.iter_files(root, [], prune_abs=None):
                    if module_of(rel.parts) != mod:
                        continue
                    if path.name in cs.LOCKFILE_NAMES or path.name.endswith(cs.GENERATED_SUFFIXES):
                        continue
                    if any(f["path"] == str(rel) for f in files):
                        continue  # already in the changed set
                    if listed >= MAX_IMPACT_FILES_LISTED:
                        truncated = True
                        break
                    impact["modules"][mod].append(str(rel))
                    impact["files"][str(rel)] = mod
                    listed += 1
            if truncated:
                impact["note"] += f"; impact file list capped at {MAX_IMPACT_FILES_LISTED}"

    out = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target": str(root),
        "repoRoot": repo_root,
        "targetPrefix": prefix or None,
        "base": {"spec": args.base, "commit": base_commit},
        "head": {"commit": head_commit},
        "commits": commits,
        "counts": {"files": len(files), **by_status},
        "byStatus": by_status,
        "byModule": dict(sorted(by_module.items(), key=lambda kv: -kv[1])),
        "byLanguage": dict(sorted(by_language.items(), key=lambda kv: -kv[1])),
        "files": files,
        "impact": impact,
        "notes": [
            "statuses come from `git diff --name-status -M <base> HEAD`; renamed files "
            "list their old path in oldPath",
            "languages for deleted files are inferred from the extension only",
        ],
    }

    out_path = Path(args.out) if args.out else Path("audit-report/changed-files.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"wrote {out_path} — {len(files)} changed files over {commits} commits "
          f"({args.base} → {head_commit[:7]})")
    bits = [f"{v} {k}" for k, v in sorted(by_status.items())]
    if bits:
        print("  " + ", ".join(bits))
    if impact is not None:
        mods = impact.get("modules") or {}
        if mods:
            print(f"  impact scope: modules {', '.join(mods)} "
                  f"({sum(len(v) for v in mods.values())} files import changed code)")
        if impact.get("seams"):
            print(f"  internal seams: {'; '.join(impact['seams'])}")


if __name__ == "__main__":
    main()
