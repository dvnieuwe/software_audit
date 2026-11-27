#!/usr/bin/env python3
"""Deterministic code metrics for the code-quality audit.

Usage:
    python3 analyze_code.py [TARGET] [--out PATH] [--long-fn N] [--long-file N]
                            [--window N] [--exclude GLOB ...]

Defaults:
    TARGET        .
    --out         audit-report/analysis.json
    --long-fn     50      function length threshold (non-blank span, heuristic)
    --long-file   500     file length threshold (code lines)
    --window      5       duplication window size (normalized lines)

Measures, read-only, stdlib only (runs in static mode):
    - functions: total and long (> threshold), longest, top offenders
    - duplication: repeated windows of normalized code lines, lines involved
    - long files: source files with more code lines than the threshold

Heuristics (documented in references/quality.md):
    - Python functions via indentation; C-like functions via keyword/brace
      tracking. Other languages: counted for duplication, not for functions.
    - Normalization strips comments, blank lines, and Python docstrings;
      windows containing degenerate lines (< 2 chars) are ignored.

Reuses the file walking, language detection, and line classification from
collect_stats.py, so exclusions and roles behave identically.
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

C_LIKE_FUNCS = {
    "JavaScript", "TypeScript", "Java", "C", "C++", "C#", "Go", "Rust",
    "Swift", "Kotlin", "Scala", "PHP", "Dart", "Astro", "Vue", "Svelte",
}

CONTROL_RE = re.compile(
    r"^\s*(?:\}\s*)?(if|for|while|switch|catch|finally|else|do|try|elif|"
    r"unless|when|match|loop|with|using|return|throw|case|new)\b")
FUNC_KW_RE = re.compile(r"\b(function|func|fn|fun|def|sub)\s+[A-Za-z_(]")
ARROW_RE = re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+\w+.*=>")
PY_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)")
NAME_RE = re.compile(r"([A-Za-z_]\w*)\s*\(")


def fail(msg: str) -> None:
    print(f"analyze_code: {msg}", file=sys.stderr)
    sys.exit(1)


def python_functions(lines: list[str]) -> list[tuple[str, int, int]]:
    """(name, 1-based start line, length in lines) via indentation tracking."""
    funcs: list[tuple[str, int, int]] = []
    stack: list[tuple[int, int, str]] = []  # (indent, start_idx, name)
    for idx, raw in enumerate(lines):
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip())
        while stack and indent <= stack[-1][0]:
            ind, start, name = stack.pop()
            funcs.append((name, start + 1, idx - start))
        m = PY_DEF_RE.match(raw)
        if m:
            stack.append((indent, idx, m.group(1)))
    for ind, start, name in stack:
        funcs.append((name, start + 1, len(lines) - start))
    return funcs


def clike_functions(lines: list[str]) -> list[tuple[str, int, int]]:
    """(name, 1-based start line, length in lines) via keyword + brace tracking."""
    funcs: list[tuple[str, int, int]] = []
    n = len(lines)
    i = 0
    while i < n:
        s = lines[i].strip()
        if (not s or s.startswith("}") or s.startswith("#") or s.startswith("//")
                or s.startswith("*") or s.startswith("/*") or CONTROL_RE.match(s)):
            i += 1
            continue
        candidate = bool(FUNC_KW_RE.search(s) or ARROW_RE.match(s))
        if not candidate:
            head = s.split("(")[0]
            if ("(" in s and ")" in s and "=" not in head and not head.endswith(":")
                    and (s.endswith("{") or s.rstrip().endswith(")"))):
                candidate = True
        if not candidate:
            i += 1
            continue
        # require an opening brace on this line or the next non-empty line
        k = i
        while k < n and not lines[k].strip():
            k += 1
        if k >= n or "{" not in lines[k]:
            if k + 1 < n and "{" in lines[k + 1]:
                k = k + 1
            else:
                # braceless one-liner (e.g. arrow function): counts, length 1
                if ARROW_RE.match(s):
                    m = NAME_RE.search(s)
                    funcs.append((m.group(1) if m else "?", i + 1, 1))
                i += 1
                continue
        depth = 0
        end = None
        j = i
        while j < n:
            for ch in lines[j]:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
            if depth <= 0 and j >= k:
                end = j
                break
            j += 1
        if end is None:
            i += 1
            continue
        m = NAME_RE.search(s)
        name = m.group(1) if m else "?"
        funcs.append((name, i + 1, end - i + 1))
        i = end
    return funcs


def normalized_code_lines(lines: list[str], lang: str) -> list[tuple[str, int]]:
    """Stripped, non-blank, non-comment lines with their 1-based line numbers."""
    lc = cs.LINE_COMMENT.get(lang)
    bopen, bclose = cs.BLOCKS.get(lang, ("", ""))
    out: list[tuple[str, int]] = []
    in_block = False
    in_docstr = False
    for idx, raw in enumerate(lines):
        line_no = idx + 1
        s = raw.strip()
        if not s:
            continue
        if in_block:
            if bclose and bclose in s:
                in_block = False
            continue
        if in_docstr:
            if s.endswith('"""') or s.endswith("'''"):
                in_docstr = False
            continue
        if lang == "Python" and (s.startswith('"""') or s.startswith("'''")):
            q = '"""' if s.startswith('"""') else "'''"
            if not (s.endswith(q) and len(s) > len(q)):
                in_docstr = True
            continue
        if bopen and s.startswith(bopen):
            if bclose not in s[len(bopen):]:
                in_block = True
            continue
        if lc and s.startswith(lc):
            continue
        out.append((s, line_no))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", nargs="?", default=".", help="directory to analyze")
    ap.add_argument("--out", default=None, help="output analysis.json (default: audit-report/analysis.json)")
    ap.add_argument("--long-fn", type=int, default=50, help="long-function threshold in lines (default: 50)")
    ap.add_argument("--long-file", type=int, default=500, help="long-file threshold in code lines (default: 500)")
    ap.add_argument("--window", type=int, default=5, help="duplication window size (default: 5)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="extra exclusion, repeatable")
    args = ap.parse_args()

    root = Path(args.target)
    if not root.is_dir():
        fail(f"target is not a directory: {root}")
    root = root.resolve()
    out_path = Path(args.out) if args.out else Path("audit-report/analysis.json")
    out_abs = out_path.resolve()
    if not out_path.is_absolute():
        out_abs = (Path.cwd() / out_path).resolve()

    total_functions = 0
    long_functions: list[dict] = []
    longest: dict = {"name": "?", "where": "", "lines": 0}
    parsed_langs: set[str] = set()
    long_files: list[dict] = []
    code_lines_total = 0
    norm_entries: list[tuple[str, list[tuple[str, int]]]] = []

    for path, rel in cs.iter_files(root, args.exclude, prune_abs=None):
        if path.name in cs.LOCKFILE_NAMES or path.name.endswith(cs.GENERATED_SUFFIXES):
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data or path.stat().st_size > cs.MAX_FILE_BYTES:
            continue
        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        lang = cs.language_of(path)
        role = cs.role_of(rel)
        if role == "docs":
            continue
        code, _doc, _blank = cs.classify_text(lines, lang)
        code_lines_total += code
        if code > 0:
            norm_entries.append((str(rel), normalized_code_lines(lines, lang)))
        if code > args.long_file:
            long_files.append({"path": str(rel), "codeLines": code})
        if lang == "Python":
            parsed_langs.add(lang)
            for name, start, length in python_functions(lines):
                total_functions += 1
                if length > longest["lines"]:
                    longest = {"name": name, "where": f"{rel}:{start}", "lines": length}
                if length > args.long_fn:
                    long_functions.append(
                        {"name": name, "where": f"{rel}:{start}", "lines": length})
        elif lang in C_LIKE_FUNCS:
            parsed_langs.add(lang)
            for name, start, length in clike_functions(lines):
                total_functions += 1
                if length > longest["lines"]:
                    longest = {"name": name, "where": f"{rel}:{start}", "lines": length}
                if length > args.long_fn:
                    long_functions.append(
                        {"name": name, "where": f"{rel}:{start}", "lines": length})

    long_functions.sort(key=lambda f: -f["lines"])
    long_files.sort(key=lambda f: -f["codeLines"])

    # --- duplication ---------------------------------------------------------
    windows: dict[tuple, list[tuple[str, int]]] = defaultdict(list)
    w = args.window
    for rel, norm in norm_entries:
        for i in range(len(norm) - w + 1):
            key = tuple(t for t, _ in norm[i:i + w])
            if len(set(key)) <= 1 or any(len(t) < 2 for t in key):
                continue
            windows[key].append((rel, norm[i][1]))

    dup_blocks = 0
    dup_lines_positions: set[tuple[str, int]] = set()
    examples: list[dict] = []
    for key, positions in sorted(windows.items(), key=lambda kv: -len(kv[1])):
        if len(positions) < 2:
            continue
        dup_blocks += 1
        for rel, start in positions:
            for off in range(w):
                dup_lines_positions.add((rel, start + off))
        if len(examples) < 10:
            examples.append({
                "count": len(positions),
                "firstAt": f"{positions[0][0]}:{positions[0][1]}",
                "sample": " | ".join(key[:2])[:160],
            })
    dup_lines = len(dup_lines_positions)

    out = {
        "schema": "software-audit/code-analysis@1",
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root),
        "thresholds": {
            "longFunctionLines": args.long_fn,
            "longFileCodeLines": args.long_file,
            "duplicationWindow": w,
        },
        "excludes": args.exclude,
        "codeLinesAnalyzed": code_lines_total,
        "functions": {
            "total": total_functions,
            "long": len(long_functions),
            "longest": longest,
            "longList": long_functions[:15],
            "parsedLanguages": sorted(parsed_langs),
        },
        "longFiles": long_files[:15],
        "duplication": {
            "blocks": dup_blocks,
            "linesInvolved": dup_lines,
            "examples": examples,
        },
        "notes": [
            "Function detection is heuristic: Python via indentation, C-like via "
            "keyword/brace tracking; other languages count for duplication only.",
            "Duplication counts repeated windows of normalized (non-blank, "
            "non-comment) code lines, within and across files.",
            "Vendored/third-party code inside the tree IS counted — exclude it "
            "with --exclude GLOB if it should not count.",
        ],
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out_path}")
    print(f"functions: {total_functions} total, {len(long_functions)} over {args.long_fn} lines "
          f"(parsed: {', '.join(sorted(parsed_langs)) or 'none'})")
    print(f"duplication: {dup_blocks} blocks, {dup_lines} of {code_lines_total} code lines involved")
    print(f"long files: {len(long_files)} over {args.long_file} code lines")


if __name__ == "__main__":
    main()