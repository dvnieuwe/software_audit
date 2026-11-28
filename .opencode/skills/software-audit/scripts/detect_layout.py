#!/usr/bin/env python3
"""Detect the repository layout of an audit target.

Usage:
    python3 detect_layout.py [TARGET] [--out PATH]

Defaults:
    TARGET     .
    --out      audit-report/layout.json

Classifies the target (deterministically, read-only — runs in static mode):

    single-repo   one repository / one project at the target
    monorepo     one repository containing several projects/packages
                  (workspace manifests, or apps|packages|services with their
                  own manifests, inside a root .git)
    multi-repo   a folder containing subfolders that are each a repo on
                  their own (subfolder .git, no root .git)

Signals checked: root .git, .git in immediate subfolders, workspace
manifests (pnpm-workspace.yaml, lerna.json, turbo.json, nx.json, go.work,
rush.json, WORKSPACE, package.json "workspaces", Cargo.toml [workspace]),
and apps/packages/services directories holding manifests.

The result is a heuristic input for the orchestrator (see
references/multi-repo.md) — judgment and user information can override it.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

WORKSPACE_FILES = [
    "pnpm-workspace.yaml", "lerna.json", "turbo.json", "nx.json",
    "go.work", "rush.json", "WORKSPACE",
]
MANIFESTS = ["package.json", "pyproject.toml", "Cargo.toml", "go.mod", "pom.xml",
             "build.gradle", "build.gradle.kts", "composer.json", "Gemfile", "mix.exs"]
PROJECT_DIRS = ["apps", "packages", "services", "projects"]


def fail(msg: str) -> None:
    print(f"detect_layout: {msg}", file=sys.stderr)
    sys.exit(1)


def has_manifest(d: Path) -> bool:
    return any((d / m).is_file() for m in MANIFESTS)


def workspace_signals(root: Path) -> list[str]:
    signals = []
    for f in WORKSPACE_FILES:
        if (root / f).is_file():
            signals.append(f)
    pj = root / "package.json"
    if pj.is_file():
        try:
            if "workspaces" in json.loads(pj.read_text(encoding="utf-8")):
                signals.append("package.json workspaces")
        except (json.JSONDecodeError, OSError):
            pass
    cargo = root / "Cargo.toml"
    if cargo.is_file():
        try:
            if "[workspace]" in cargo.read_text(encoding="utf-8"):
                signals.append("Cargo.toml [workspace]")
        except OSError:
            pass
    return signals


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", nargs="?", default=".", help="directory to inspect")
    ap.add_argument("--out", default=None, help="output layout.json (default: audit-report/layout.json)")
    args = ap.parse_args()

    root = Path(args.target)
    if not root.is_dir():
        fail(f"target is not a directory: {root}")
    root = root.resolve()

    root_git = (root / ".git").exists()
    subdirs = sorted(
        d for d in root.iterdir()
        if d.is_dir() and not d.name.startswith(".") and d.name not in ("node_modules", "vendor", "venv", ".venv")
    )
    sub_repos = [
        {"name": d.name, "path": d.name, "git": (d / ".git").exists()}
        for d in subdirs if (d / ".git").exists()
    ]
    signals = workspace_signals(root)

    # monorepo heuristics inside a root repo: explicit workspace signals, or
    # project dirs (apps/packages/services) whose children have manifests
    project_children = []
    for pd in PROJECT_DIRS:
        pdir = root / pd
        if pdir.is_dir():
            project_children += [d.name for d in sorted(pdir.iterdir())
                                 if d.is_dir() and has_manifest(d)]

    if root_git and (signals or len(project_children) >= 2):
        layout = "monorepo"
    elif root_git:
        layout = "single-repo"
    elif sub_repos:
        layout = "multi-repo"
    elif any(has_manifest(d) for d in subdirs):
        # no git anywhere: treat the first manifest-bearing tree as the project
        layout = "single-repo"
    else:
        layout = "single-repo"

    notes = []
    if not root_git and layout == "single-repo":
        notes.append("no .git found — source snapshot or plain project directory; "
                     "git-history checks (secrets, crash evidence) cannot run")
    if layout == "monorepo" and not signals:
        notes.append("monorepo inferred from project directories, not workspace manifests")
    if layout == "single-repo" and len(subdirs) > 8 and not root_git:
        notes.append("many subfolders without .git — if these are separate repos, "
                     "treat as multi-repo per references/multi-repo.md")

    out = {
        "schema": "software-audit/layout@1",
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root),
        "layout": layout,
        "rootGit": root_git,
        "signals": signals,
        "monorepoProjectDirs": project_children,
        "subRepos": sub_repos,
        "notes": notes,
    }

    out_path = Path(args.out) if args.out else Path("audit-report/layout.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out_path} — layout: {layout}"
          + (f" ({len(sub_repos)} sub-repos)" if layout == "multi-repo" else "")
          + (f" (signals: {', '.join(signals)})" if signals else ""))
    for n in notes:
        print(f"  note: {n}")


if __name__ == "__main__":
    main()