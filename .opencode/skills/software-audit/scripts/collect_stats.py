#!/usr/bin/env python3
"""Collect quantitative baseline statistics for an audit target.

Usage:
    python3 collect_stats.py [TARGET] [--out-dir DIR] [--exclude GLOB ...]

Defaults:
    TARGET       .                  directory to analyze
    --out-dir    audit-report       where stats.json / stats.md are written

Writes:
    <out-dir>/stats.json    machine-readable baseline — schema: references/stats.md
    <out-dir>/stats.md      human-readable summary, definitions, notes

What it measures:
    - total project size on disk and analyzed size (after exclusions)
    - per language: files, code / documentation / test / blank lines, bytes
    - totals plus derived ratios (test-to-code, doc-to-code)

Definitions (also rendered into stats.md):
    code lines     non-blank, non-comment lines in source files
    doc lines      comment lines in source/test files, Python docstring
                   lines, and all non-blank lines of documentation files
    test lines     code lines in test files (identified by path/name patterns)
    blank lines    empty or whitespace-only lines in analyzed text files

Excluded by default: VCS dirs, dependency caches, build outputs, the output
dir itself; lockfiles and minified/generated assets are counted as skipped,
not line-counted. Read-only with respect to the target. Python 3 standard
library only, so it also runs in static audit mode.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "software-audit/stats@1"
MAX_FILE_BYTES = 32 * 1024 * 1024  # larger text files are counted as skipped

EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", ".pijul",
    "node_modules", "bower_components", ".pnpm-store",
    "__pycache__", ".venv", "venv", ".tox", ".eggs",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache",
    "dist", "build", "out", "target", "vendor", "vendors",
    ".next", ".nuxt", ".terraform", ".gradle", ".idea", ".vscode",
    "coverage", "htmlcov", "Pods", "DerivedData",
}

LOCKFILE_NAMES = {
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
    "bun.lockb", "poetry.lock", "Pipfile.lock", "composer.lock", "Gemfile.lock",
    "Cargo.lock", "go.sum", "mix.lock", "Podfile.lock", "Cartfile.resolved",
    "pubspec.lock",
}

GENERATED_SUFFIXES = (".min.js", ".min.css", ".map", ".bundle.js")

DOC_EXTS = {"md", "markdown", "rst", "adoc", "asciidoc"}
DOC_DIRS = {"doc", "docs", "documentation"}
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "cypress", "unittest"}

EXT_LANG = {
    "py": "Python", "pyi": "Python", "pyw": "Python",
    "js": "JavaScript", "mjs": "JavaScript", "cjs": "JavaScript", "jsx": "JavaScript",
    "ts": "TypeScript", "tsx": "TypeScript",
    "java": "Java", "kt": "Kotlin", "kts": "Kotlin", "swift": "Swift",
    "go": "Go", "rs": "Rust",
    "c": "C", "h": "C", "cc": "C++", "cpp": "C++", "cxx": "C++",
    "hpp": "C++", "hh": "C++", "hxx": "C++", "ino": "C++",
    "cs": "C#", "rb": "Ruby", "php": "PHP", "scala": "Scala", "sc": "Scala",
    "sh": "Shell", "bash": "Shell", "zsh": "Shell", "fish": "Shell",
    "ps1": "PowerShell", "psm1": "PowerShell",
    "sql": "SQL", "hs": "Haskell", "lhs": "Haskell", "lua": "Lua",
    "clj": "Clojure", "cljs": "Clojure", "el": "Emacs Lisp",
    "erl": "Erlang", "hrl": "Erlang", "ex": "Elixir", "exs": "Elixir",
    "dart": "Dart", "m": "Objective-C", "mm": "Objective-C",
    "vue": "Vue", "svelte": "Svelte", "astro": "Astro",
    "html": "HTML", "htm": "HTML", "xhtml": "HTML",
    "css": "CSS", "scss": "SCSS", "sass": "Sass", "less": "Less",
    "md": "Markdown", "markdown": "Markdown", "rst": "reStructuredText",
    "adoc": "AsciiDoc", "asciidoc": "AsciiDoc",
    "json": "JSON", "yaml": "YAML", "yml": "YAML", "toml": "TOML",
    "ini": "INI", "cfg": "INI", "conf": "INI", "env": "INI",
    "xml": "XML", "svg": "XML", "plist": "XML",
    "proto": "Protocol Buffers", "graphql": "GraphQL", "gql": "GraphQL",
    "tf": "Terraform", "tfvars": "Terraform",
    "r": "R", "pl": "Perl", "pm": "Perl",
    "asm": "Assembly", "s": "Assembly", "ada": "Ada", "adb": "Ada",
    "tex": "LaTeX", "texi": "Texinfo",
    "mk": "Makefile", "vim": "Vim script", "nix": "Nix",
    "txt": "Text", "csv": "CSV",
}

FILENAME_LANG = {
    "dockerfile": "Dockerfile", "makefile": "Makefile", "gnumakefile": "Makefile",
    "rakefile": "Ruby", "gemfile": "Ruby", "vagrantfile": "Ruby",
}

SHEBANG_LANG = [
    ("python", "Python"), ("node", "JavaScript"), ("bash", "Shell"), ("sh", "Shell"),
    ("zsh", "Shell"), ("ksh", "Shell"), ("ruby", "Ruby"), ("perl", "Perl"),
    ("php", "PHP"), ("awk", "AWK"),
]

LINE_COMMENT: dict[str, str] = {}
for _lang in ("Python", "Shell", "Ruby", "R", "Perl", "YAML", "TOML", "INI",
              "Makefile", "Dockerfile", "PowerShell", "Elixir", "Nim", "GraphQL",
              "Terraform", "Protocol Buffers", "Nix", "Text", "INI"):
    LINE_COMMENT[_lang] = "#"
for _lang in ("JavaScript", "TypeScript", "Java", "C", "C++", "C#", "Go", "Rust",
              "Swift", "Kotlin", "Scala", "PHP", "Dart", "SCSS", "Less", "Sass",
              "Astro", "Vue", "Svelte"):
    LINE_COMMENT[_lang] = "//"
for _lang in ("SQL", "Lua", "Haskell", "Ada"):
    LINE_COMMENT[_lang] = "--"
for _lang in ("Clojure", "Emacs Lisp", "Assembly"):
    LINE_COMMENT[_lang] = ";"
LINE_COMMENT["LaTeX"] = "%"
LINE_COMMENT["Vim script"] = '"'

BLOCKS: dict[str, tuple[str, str]] = {}
for _lang in ("JavaScript", "TypeScript", "Java", "C", "C++", "C#", "Go", "Rust",
              "Swift", "Kotlin", "Scala", "PHP", "Dart", "SCSS", "Less", "Sass",
              "CSS", "Astro", "Vue", "Svelte", "Protocol Buffers", "SQL", "Terraform"):
    BLOCKS[_lang] = ("/*", "*/")
BLOCKS["HTML"] = ("<!--", "-->")
BLOCKS["XML"] = ("<!--", "-->")
BLOCKS["PowerShell"] = ("<#", "#>")
BLOCKS["Lua"] = ("--[[", "]]")
BLOCKS["Haskell"] = ("{-", "-}")


def fmt_bytes(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def fail(msg: str) -> None:
    print(f"collect_stats: {msg}", file=sys.stderr)
    sys.exit(1)


def language_of(path: Path) -> str:
    name = path.name.lower()
    ext = path.suffix[1:].lower() if path.suffix else ""
    if ext in EXT_LANG:
        return EXT_LANG[ext]
    if name in FILENAME_LANG:
        return FILENAME_LANG[name]
    if name.startswith("dockerfile"):
        return "Dockerfile"
    if name.startswith("makefile"):
        return "Makefile"
    try:
        with path.open("rb") as fh:
            head = fh.read(300)
    except OSError:
        return "Unknown"
    if head.startswith(b"#!"):
        first = head.decode("utf-8", errors="replace").splitlines()[0] if head.split(b"\n", 1) else ""
        for token, lang in SHEBANG_LANG:
            if token in first:
                return lang
    return "Unknown"


def role_of(rel: Path) -> str:
    name = rel.name.lower()
    parts = [p.lower() for p in rel.parts[:-1]]
    ext = rel.suffix[1:].lower()
    if any(p in TEST_DIRS for p in parts):
        return "test"
    if ".test." in name or ".spec." in name:
        return "test"
    if name == "conftest.py" or name.startswith("test_") or name.endswith("_test"):
        return "test"
    if ext in DOC_EXTS or any(p in DOC_DIRS for p in parts):
        return "docs"
    return "source"


def classify_text(lines: list[str], lang: str) -> tuple[int, int, int]:
    """Return (code, doc, blank) lines for one text file."""
    code = doc = blank = 0
    lc = LINE_COMMENT.get(lang)
    bopen, bclose = BLOCKS.get(lang, ("", ""))
    in_block = False
    py_doc_open: str | None = None
    for raw in lines:
        s = raw.strip()
        if not s:
            blank += 1
            continue
        if in_block:
            doc += 1
            if bclose and bclose in s:
                in_block = False
            continue
        if py_doc_open is not None:
            doc += 1
            if s.endswith(py_doc_open):
                py_doc_open = None
            continue
        if lang == "Python" and (s.startswith('"""') or s.startswith("'''")):
            quote = '"""' if s.startswith('"""') else "'''"
            doc += 1
            if not (s.endswith(quote) and len(s) > len(quote)):
                py_doc_open = quote
            continue
        if bopen and s.startswith(bopen):
            doc += 1
            if bclose not in s[len(bopen):]:
                in_block = True
            continue
        if lc and s.startswith(lc):
            doc += 1
            continue
        code += 1
    return code, doc, blank


def iter_files(root: Path, excludes: list[str], prune_abs: Path | None):
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for d in sorted(dirnames):
            if d in EXCLUDED_DIRS:
                continue
            if any(fnmatch.fnmatch(d, pat) for pat in excludes):
                continue
            if prune_abs and (Path(dirpath) / d).resolve() == prune_abs:
                continue
            keep.append(d)
        dirnames[:] = keep
        for fn in sorted(filenames):
            path = Path(dirpath) / fn
            rel = path.relative_to(root)
            if any(fnmatch.fnmatch(str(rel), pat) or fnmatch.fnmatch(fn, pat) for pat in excludes):
                continue
            yield path, rel


def total_disk_size(root: Path) -> tuple[int, int]:
    size = files = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            try:
                size += os.stat(os.path.join(dirpath, fn)).st_size
                files += 1
            except OSError:
                pass
    return size, files


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", nargs="?", default=".", help="directory to analyze")
    ap.add_argument("--out-dir", default="audit-report", help="output directory (default: audit-report)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="extra exclusion, repeatable (matched against names and relative paths)")
    args = ap.parse_args()

    root = Path(args.target)
    if not root.is_dir():
        fail(f"target is not a directory: {root}")
    root = root.resolve()
    out_dir = Path(args.out_dir)
    out_abs = out_dir.resolve() if out_dir.is_absolute() else (root / out_dir).resolve()

    langs: dict[str, dict[str, int]] = {}
    skipped: dict[str, dict[str, int]] = {}
    top_files: list[tuple[int, str]] = []

    for path, rel in iter_files(root, args.exclude, prune_abs=out_abs):
        try:
            size = path.stat().st_size
        except OSError:
            continue

        if path.name in LOCKFILE_NAMES:
            bucket = skipped.setdefault("lockfile", {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
            continue
        if path.name.endswith(GENERATED_SUFFIXES):
            bucket = skipped.setdefault("generated", {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
            continue

        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data:
            bucket = skipped.setdefault("binary", {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
            continue
        if size > MAX_FILE_BYTES:
            bucket = skipped.setdefault("large", {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
            continue

        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        lang = language_of(path)
        role = role_of(rel)

        if role == "docs":
            doc = sum(1 for line in lines if line.strip())
            code, blank = 0, len(lines) - doc
        else:
            code, doc, blank = classify_text(lines, lang)

        entry = langs.setdefault(lang, {"files": 0, "code": 0, "doc": 0, "test": 0,
                                        "blank": 0, "bytes": 0})
        entry["files"] += 1
        entry["bytes"] += size
        entry["blank"] += blank
        entry["doc"] += doc
        if role == "test":
            entry["test"] += code
        else:
            entry["code"] += code
            if code:
                top_files.append((code, str(rel)))

    lines_code = sum(e["code"] for e in langs.values())
    lines_test = sum(e["test"] for e in langs.values())
    lines_doc = sum(e["doc"] for e in langs.values())
    lines_blank = sum(e["blank"] for e in langs.values())
    analyzed_files = sum(e["files"] for e in langs.values())
    analyzed_bytes = sum(e["bytes"] for e in langs.values())

    total_size, total_files = total_disk_size(root)

    lang_list = []
    for lang, e in langs.items():
        lang_list.append({
            "language": lang,
            "files": e["files"],
            "code": e["code"],
            "doc": e["doc"],
            "test": e["test"],
            "blank": e["blank"],
            "bytes": e["bytes"],
        })
    lang_list.sort(key=lambda d: (-d["code"], -d["bytes"], d["language"]))

    ratios = {
        "test_to_code": round(lines_test / max(lines_code, 1), 4),
        "doc_to_code": round(lines_doc / max(lines_code, 1), 4),
        "avg_loc_per_analyzed_file": round((lines_code + lines_test) / max(analyzed_files, 1), 1),
    }

    out = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root),
        "excluded_dirs": sorted(EXCLUDED_DIRS),
        "extra_excludes": args.exclude,
        "project": {"size_bytes": total_size, "file_count": total_files},
        "analyzed": {
            "size_bytes": analyzed_bytes,
            "file_count": analyzed_files,
            "skipped": skipped,
        },
        "totals": {
            "lines_code": lines_code,
            "lines_doc": lines_doc,
            "lines_test": lines_test,
            "lines_blank": lines_blank,
            "lines_all": lines_code + lines_doc + lines_test + lines_blank,
        },
        "ratios": ratios,
        "languages": lang_list,
        "top_files_by_code": [
            {"path": p, "code": c} for c, p in sorted(top_files, reverse=True)[:10]
        ],
        "notes": [
            "Line classes are heuristic: comment styles per language, Python docstrings, "
            "doc files (*.md, *.rst, ...) count fully as documentation.",
            "Test lines are code lines inside test files (path/name patterns like tests/, "
            "test_*.py, *_test.go, *.spec.*). Their comment lines count as documentation.",
            f"Directories skipped by default: VCS, dependency caches, build outputs "
            f"(see excluded_dirs). Add more with --exclude GLOB.",
            "Lockfiles, minified/generated assets, binaries and files > 32 MiB are counted "
            "as skipped, not line-counted.",
            "Vendored/third-party code inside the tree IS counted — exclude it explicitly "
            "if it should not count toward the project's own numbers.",
        ],
    }

    # ---- stats.md -----------------------------------------------------------
    md: list[str] = []
    a = md.append
    a(f"# Codebase statistics — `{out['root']}`")
    a("")
    a(f"_Generated {out['generated']} by `scripts/collect_stats.py` — heuristic classifier, see notes._")
    a("")
    a("## Project size")
    a("")
    a("| | files | bytes |")
    a("| --- | ---: | ---: |")
    a(f"| total on disk | {total_files:,} | {total_size:,} ({fmt_bytes(total_size)}) |")
    a(f"| analyzed | {analyzed_files:,} | {analyzed_bytes:,} ({fmt_bytes(analyzed_bytes)}) |")
    for kind, b in sorted(skipped.items()):
        a(f"| skipped: {kind} | {b['files']:,} | {b['bytes']:,} ({fmt_bytes(b['bytes'])}) |")
    a("")
    a("## Line totals")
    a("")
    t = out["totals"]
    a("| lines of code | lines of documentation | lines of test | blank lines | all lines |")
    a("| ---: | ---: | ---: | ---: | ---: |")
    a(f"| {t['lines_code']:,} | {t['lines_doc']:,} | {t['lines_test']:,} | "
      f"{t['lines_blank']:,} | {t['lines_all']:,} |")
    a("")
    a("## Ratios")
    a("")
    r = out["ratios"]
    a(f"- test-to-code: **{r['test_to_code']}**")
    a(f"- doc-to-code: **{r['doc_to_code']}**")
    a(f"- avg LOC per analyzed file: **{r['avg_loc_per_analyzed_file']}**")
    a("")
    a("## Per language")
    a("")
    a("| language | files | code | doc | test | blank | bytes |")
    a("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for e in lang_list:
        a(f"| {e['language']} | {e['files']:,} | {e['code']:,} | {e['doc']:,} | "
          f"{e['test']:,} | {e['blank']:,} | {e['bytes']:,} |")
    a(f"| **total** | **{analyzed_files:,}** | **{lines_code:,}** | **{lines_doc:,}** | "
      f"**{lines_test:,}** | **{lines_blank:,}** | **{analyzed_bytes:,}** |")
    a("")
    if out["top_files_by_code"]:
        a("## Largest files by code lines")
        a("")
        for i, e in enumerate(out["top_files_by_code"], 1):
            a(f"{i}. `{e['path']}` — {e['code']:,}")
        a("")
    a("## Definitions")
    a("")
    a("- **code lines** — non-blank, non-comment lines in source files")
    a("- **doc lines** — comment lines in source/test files, Python docstring lines, "
      "plus all non-blank lines of documentation files (*.md, *.rst, ...)")
    a("- **test lines** — code lines in test files (tests/, test_*.py, *_test.go, *.spec.*, ...)")
    a("- **blank lines** — empty or whitespace-only lines in analyzed text files")
    a("")
    a("## Notes")
    a("")
    for note in out["notes"]:
        a(f"- {note}")
    a("")
    a("## Agent notes")
    a("")
    a("_(filled in by the stats-collector agent: exclusions applied on rerun, anomalies, "
      "what the numbers mean for this codebase)_")
    a("")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "stats.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "stats.md").write_text("\n".join(md), encoding="utf-8")

    print(f"wrote {out_dir / 'stats.json'} and {out_dir / 'stats.md'}")
    print(f"project: {fmt_bytes(total_size)} on disk, {total_files:,} files; "
          f"analyzed: {fmt_bytes(analyzed_bytes)}, {analyzed_files:,} files")
    print(f"lines: {lines_code:,} code · {lines_doc:,} doc · {lines_test:,} test · "
          f"{lines_blank:,} blank · {len(lang_list)} languages")


if __name__ == "__main__":
    main()