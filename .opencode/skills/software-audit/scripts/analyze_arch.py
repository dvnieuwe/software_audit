#!/usr/bin/env python3
"""Deterministic architecture metrics: the internal dependency graph.

Usage:
    python3 analyze_arch.py [TARGET] [--out PATH] [--exclude GLOB ...]

Defaults:
    TARGET        .
    --out         audit-report/arch-analysis.json

Builds the internal import graph (read-only, stdlib only, runs in static mode):

    - Python imports (import x / from x import y, incl. relative) and
      JS/TS imports (import / require, relative specifiers) are resolved to
      files inside the repo; bare specifiers count as external imports.
    - Modules = top-level source directories (immediate children of the
      target that contain source files), plus "(root)" for top-level files.
    - Metrics: per-module fan-in / fan-out, internal edge list, dependency
      cycles (module level, DFS), fan-in hotspots, top external imports.
      `edgeList` (module → module pairs) also feeds the delta-audit impact
      scope in scripts/collect_changes.py.

Heuristics (documented in references/quality.md — keep in sync):
    - Only Python and JS/TS imports are parsed; other languages contribute
      files but no edges.
    - Resolution is path/package based; dynamic imports, path aliases
      (jsconfig baseUrl, webpack aliases) may resolve as external.
    - Modules are a coarse granularity by design: the graph answers "does A
      depend on B", not "which function".

Reuses collect_stats.py's file walking, language detection, and roles, so
exclusions behave identically to the stats baseline.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import collect_stats as cs

PY_IMPORT = re.compile(r"^\s*import\s+([.\w]+)|^\s*from\s+([.\w]+)\s+import\s")
JS_IMPORT = re.compile(
    r"""(?:import[^'"]*?from\s*|require\(\s*|import\s*\(\s*|import\s+)['"]([^'"]+)['"]""")
JS_RELATIVE = ("./", "../")


def fail(msg: str) -> None:
    print(f"analyze_arch: {msg}", file=sys.stderr)
    sys.exit(1)


def module_of(root: Path, rel: Path) -> str:
    """Module name = first path component under the root ('(root)' at top level)."""
    parts = rel.parts
    if len(parts) == 1:
        return "(root)"
    return parts[0]


def resolve_python(root: Path, spec: str, importer: Path) -> Path | None:
    """Resolve a Python module spec ('a.b', '.b') to a file path under root."""
    clean = spec.lstrip(".")
    if not clean:
        return None
    base = root
    if spec.startswith("."):
        # relative: walk up one dir per dot beyond the first
        up = max(0, len(spec) - len(spec.lstrip(".")) - 1)
        base = importer.parent
        for _ in range(up):
            base = base.parent
    candidate = base / Path(*clean.split("."))
    for p in (candidate.with_suffix(".py"), candidate / "__init__.py"):
        if p.is_file():
            try:
                return p.relative_to(root)
            except ValueError:
                return None
    if candidate.is_dir():
        # namespace package (no __init__.py): attribute to a representative
        # file — module attribution only needs a path inside the package
        pys = sorted(candidate.glob("*.py"))
        if pys:
            try:
                return pys[0].relative_to(root)
            except ValueError:
                return None
    return None


def resolve_js(root: Path, spec: str, importer_rel: Path) -> Path | None:
    """Resolve a relative JS/TS specifier to a file path under root."""
    if not spec.startswith(JS_RELATIVE):
        return None
    base = (root / importer_rel).parent
    target = (base / spec).resolve()
    exts = ["", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", "/index.js", "/index.ts"]
    for ext in exts:
        p = Path(str(target) + ext) if ext else target
        if p.is_file():
            try:
                return p.resolve().relative_to(root.resolve())
            except ValueError:
                return None
    return None


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", nargs="?", default=".", help="directory to analyze")
    ap.add_argument("--out", default=None, help="output arch-analysis.json (default: audit-report/arch-analysis.json)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="extra exclusion, repeatable")
    args = ap.parse_args()

    root = Path(args.target)
    if not root.is_dir():
        fail(f"target is not a directory: {root}")
    root = root.resolve()
    out_path = Path(args.out) if args.out else Path("audit-report/arch-analysis.json")

    # collect source files and their modules
    files: list[tuple[Path, Path, str]] = []  # (abs, rel, lang)
    for path, rel in cs.iter_files(root, args.exclude, prune_abs=None):
        if path.name in cs.LOCKFILE_NAMES or path.name.endswith(cs.GENERATED_SUFFIXES):
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data or path.stat().st_size > cs.MAX_FILE_BYTES:
            continue
        lang = cs.language_of(path)
        if lang not in ("Python", "JavaScript", "TypeScript"):
            continue
        if cs.role_of(rel) == "docs":
            continue
        files.append((path, rel, lang))

    module_files: dict[str, int] = defaultdict(int)
    for _p, rel, _l in files:
        module_files[module_of(root, rel)] += 1

    edges: set[tuple[str, str]] = set()
    unresolved = 0
    external: dict[str, int] = defaultdict(int)

    for path, rel, lang in files:
        src_module = module_of(root, rel)
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            s = line.strip()
            if lang == "Python":
                m = PY_IMPORT.match(s)
                if not m:
                    continue
                spec = m.group(1) or m.group(2)
                target = resolve_python(root, spec, path)
                if target is None:
                    top = spec.lstrip(".").split(".")[0]
                    if top:
                        external["py:" + top] += 1
                    continue
            else:
                m = JS_IMPORT.search(s)
                if not m:
                    continue
                spec = m.group(1)
                if not spec.startswith(JS_RELATIVE):
                    external["js:" + spec.split("/")[0]] += 1
                    continue
                target = resolve_js(root, spec, rel)
                if target is None:
                    unresolved += 1
                    continue
            dst_module = module_of(root, target)
            if dst_module != src_module:
                edges.add((src_module, dst_module))

    modules = sorted(module_files)
    fan_in: dict[str, int] = defaultdict(int)
    fan_out: dict[str, int] = defaultdict(int)
    for a, b in edges:
        fan_out[a] += 1
        fan_in[b] += 1

    # cycle detection (module level, DFS)
    graph: dict[str, list[str]] = defaultdict(list)
    for a, b in edges:
        graph[a].append(b)
    cycles: list[list[str]] = []
    state: dict[str, int] = {}
    stack: list[str] = []

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, [])):
            if state.get(nxt) == 1:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif state.get(nxt) is None:
                dfs(nxt)
        stack.pop()
        state[node] = 2

    for m in modules:
        if state.get(m) is None:
            dfs(m)

    top_external = sorted(external.items(), key=lambda kv: -kv[1])[:15]
    hotspots = sorted(
        ((m, fan_in[m]) for m in modules if fan_in[m] > 0),
        key=lambda kv: -kv[1],
    )[:10]

    out = {
        "schema": "software-audit/arch-analysis@1",
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root),
        "excludes": args.exclude,
        "modules": {
            "count": len(modules),
            "list": [
                {"module": m, "files": module_files[m],
                 "fanIn": fan_in[m], "fanOut": fan_out[m]}
                for m in modules
            ],
        },
        "edges": len(edges),
        "edgeList": [list(e) for e in sorted(edges)],
        "cycles": cycles[:10],
        "fanInHotspots": [{"module": m, "fanIn": c} for m, c in hotspots],
        "externalImports": [{"specifier": k, "count": v} for k, v in top_external],
        "unresolvedImports": unresolved,
        "notes": [
            "Only Python and JS/TS imports are parsed; other languages contribute "
            "files but no edges.",
            "Modules are top-level source directories — a coarse granularity by design.",
            "Dynamic imports and path aliases may resolve as external; treat "
            "unresolvedImports as a confidence signal.",
        ],
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out_path}")
    print(f"modules: {len(modules)} · internal edges: {len(edges)} · cycles: {len(cycles)}")
    if cycles:
        print("  example cycle: " + " → ".join(cycles[0]))
    if hotspots:
        print(f"  fan-in hotspot: {hotspots[0][0]} ({hotspots[0][1]})")


if __name__ == "__main__":
    main()