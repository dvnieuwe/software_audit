#!/usr/bin/env python3
"""Deterministic SAST sweep for the security audit.

Usage:
    python3 check_sast.py [TARGET] [--out PATH] [--json]

Defaults:
    TARGET    .           (the directory to sweep)
    --out     audit-report/sast-data.json

A small, stdlib-only static analyzer in the spirit of bandit/semgrep — but
deterministic, read-only, and therefore allowed in static mode too. It does
NOT try to be a full SAST engine: it applies a curated table of high-signal
rules (deserialization, command injection, SQL string-building, weak
hashing, TLS verification off, JWT alg none, debug on, insecure randomness,
credential echoing, world-open binds …) and writes every hit as a
**candidate** with rule id, CWE, and a severity hint.

The security-auditor verifies each candidate — is the line reachable from
external input? is the severity right for the context? — and only confirmed
hits become findings. The script's job is to make the obvious things
impossible to hallucinate *past*: every candidate carries path:line evidence
that the reviewers can re-derive by re-running the script.

Exit code 0 whenever the output was written (candidates are data, not
errors); 1 on input errors. Python 3 standard library only — runs in
static mode.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "software-audit/sast-data@1"

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox",
             ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build",
             "target", ".idea", ".vscode", ".next", ".terraform", "coverage",
             "site-packages", ".eggs"}
SKIP_FILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
              "Pipfile.lock", "composer.lock", "Gemfile.lock", "go.sum",
              "Cargo.lock", "mix.lock", "pubspec.lock"}
MAX_FILE_BYTES = 1_000_000
SNIPPET_MAX = 160


def fail(msg: str) -> None:
    print(f"check_sast: {msg}", file=sys.stderr)
    sys.exit(1)


def rule(rid, pattern, severity, cwe, why, langs, window=False, context=None):
    """langs: file extensions the rule applies to; context: a file-level
    marker that must be present anywhere in the file for the rule to fire
    (e.g. child_process); window: the rule also looks at the next line
    (multi-line call openings)."""
    return {"id": rid, "re": re.compile(pattern), "severity": severity,
            "cwe": cwe, "why": why, "langs": langs, "window": window,
            "context": context and re.compile(context)}


RULES = [
    # ---- Python -----------------------------------------------------------------
    rule("PY-001", r"yaml\.load\s*\((?!.*Loader\s*=)", "high", "CWE-502",
         "yaml.load without an explicit safe loader deserializes arbitrary objects "
         "(use yaml.safe_load)", [".py"]),
    rule("PY-002", r"(?i)\b(?:pickle|marshal|dill|shelve)\.loads?\s*\(", "high", "CWE-502",
         "unsafe deserialization of potentially untrusted data", [".py"]),
    rule("PY-003", r"shell\s*=\s*True|\bos\.system\s*\(|\bos\.popen\s*\(", "high", "CWE-78",
         "shell execution of a (possibly interpolated) command string — command "
         "injection surface", [".py"]),
    rule("PY-004", r"(?<![\w.])(?:eval|exec)\s*\(", "high", "CWE-95",
         "eval/exec on dynamic input — code injection surface", [".py"]),
    rule("PY-005", r"hashlib\.(?:md5|sha1)\s*\(", "medium", "CWE-327",
         "weak hash (md5/sha1) — fine for checksums, broken for passwords/tokens; "
         "verify the use", [".py"]),
    rule("PY-006", r"verify\s*=\s*False", "high", "CWE-295",
         "TLS certificate verification disabled", [".py"]),
    rule("PY-007",
         r"\.executew{0,2}\(\s*f[\"']"
         r"|\.executew{0,2}\([^)]*[\"']\s*%"
         r"|\.executew{0,2}\(\s*[\"'][^\"']*\s*\+",
         "high", "CWE-89",
         "SQL statement built by string interpolation/format/concatenation — "
         "injection; parameterize instead", [".py"], window=True),
    rule("PY-008", r"random\.(?:choice|randint|random|randrange|uniform)\s*\(", "medium",
         "CWE-338",
         "insecure randomness on a line that also names a token/secret/key — "
         "verify whether a security value is generated from `random`",
         [".py"], context=r"(?i)token|secret|password|otp|nonce|session|salt|\bkey\b"),
    rule("PY-009",
         r"\.run\s*\([^)]*debug\s*=\s*(?:True|1|DEBUG\b)"
         r"|^\s*DEBUG\s*=\s*True\b",
         "medium", "CWE-489",
         "debug mode enabled — debugger/code execution and verbose errors in a "
         "production path", [".py"]),
    rule("PY-010", r"tempfile\.mktemp\s*\(|\bos\.tmpnam\b", "medium", "CWE-377",
         "insecure temporary file creation (race condition)", [".py"]),
    # ---- JavaScript / TypeScript --------------------------------------------------
    rule("JS-001", r"\b(?:exec|execSync)\s*\(\s*[`\"'][^)]*(?:\$\{|\+)", "high", "CWE-78",
         "child_process exec/execSync with a dynamic string — command injection",
         [".js", ".jsx", ".ts", ".tsx"], context=r"child_process|execSync"),
    rule("JS-002", r"(?<![\w$.])eval\s*\(", "high", "CWE-95",
         "eval on dynamic input — code injection surface", [".js", ".jsx", ".ts", ".tsx"]),
    rule("JS-003", r"dangerouslySetInnerHTML", "medium", "CWE-79",
         "raw HTML injection — XSS when the input is user-controlled",
         [".js", ".jsx", ".ts", ".tsx"]),
    rule("JS-004", r"(?:rejectUnauthorized|secure|verify)\s*:\s*false", "high", "CWE-295",
         "TLS certificate verification disabled", [".js", ".jsx", ".ts", ".tsx"]),
    rule("JS-005", r"Math\.random\s*\(", "medium", "CWE-338",
         "Math.random on a line that also names a token/id/key — verify whether a "
         "security value is generated from it",
         [".js", ".jsx", ".ts", ".tsx"],
         context=r"(?i)token|secret|password|session|otp|nonce|\bkey\b"),
    rule("JS-006", r"(?<![\w$.])unserialize\s*\(|serialize\.unserialize\s*\(", "high",
         "CWE-502", "unsafe deserialization (node-serialize class — RCE on crafted input)",
         [".js", ".jsx", ".ts", ".tsx"]),
    # ---- language-agnostic -----------------------------------------------------------
    rule("GF-003", r"[\"']alg[\"']\s*:\s*[\"']none[\"']", "high", "CWE-347",
         "JWT signed with alg none — unsigned tokens accepted; integrity is gone",
         []),
    rule("GF-004",
         r"(?i)\b(?:echo|console\.log|system\.out\.print\w*)\b[^\n]{0,120}"
         r"\b(?:password|passwd|secret)\b",
         "medium", "CWE-532",
         "credential name echoed to logs/output", []),
    rule("GF-001", r"\bchmod\s+[\"']?(?:0)?777\b|\bos\.chmod\s*\([^)]*0o777", "low",
         "CWE-732", "world-writable permissions", []),
    rule("GF-002", r"[\"']0\.0\.0\.0[\"']", "low", "CWE-668",
         "binds all network interfaces — exposure depends on auth in front of it",
         []),
]


def iter_text_files(target: Path):
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not d.startswith("audit-report")]
        for name in sorted(filenames):
            if name in SKIP_FILES:
                continue
            path = Path(dirpath) / name
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                with path.open("rb") as fh:
                    if b"\x00" in fh.read(1024):
                        continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            ext = path.suffix.lower()
            yield path.relative_to(target).as_posix(), ext, text


def rules_for(ext: str):
    return [r for r in RULES if not r["langs"] or ext in r["langs"]]


def scan_file(rel: str, ext: str, text: str) -> list[dict]:
    hits: list[dict] = []
    lines = text.splitlines()
    rules = rules_for(ext)
    # rules with a context marker only fire when the marker appears in the file
    active = [r for r in rules
              if r["context"] is None or r["context"].search(text)]
    for i, line in enumerate(lines):
        window = line + "\n" + (lines[i + 1] if i + 1 < len(lines) else "")
        for r in active:
            m = r["re"].search(line) or (r["window"] and r["re"].search(window))
            if not m:
                continue
            hits.append({
                "rule": r["id"],
                "language": "Python" if r["id"].startswith("PY")
                            else "JavaScript/TypeScript" if r["id"].startswith("JS")
                            else "generic",
                "severity": r["severity"],
                "cwe": r["cwe"],
                "location": f"{rel}:{i + 1}",
                "path": rel,
                "line": i + 1,
                "snippet": line.strip()[:SNIPPET_MAX],
                "why": r["why"],
            })
    # dedupe (rule, location) — a window rule can hit on both the opening and
    # the continuation line of one call
    seen: set[tuple[str, str]] = set()
    out = []
    for h in hits:
        key = (h["rule"], h["location"])
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", nargs="?", default=".",
                    help="directory to sweep (default: .)")
    ap.add_argument("--out", default="audit-report/sast-data.json",
                    help="output path (default: audit-report/sast-data.json)")
    ap.add_argument("--json", action="store_true", help="print the raw result JSON")
    args = ap.parse_args()

    target = Path(args.target)
    if not target.is_dir():
        fail(f"target not a directory: {target}")

    candidates: list[dict] = []
    files_scanned = 0
    for rel, ext, text in iter_text_files(target):
        files_scanned += 1
        candidates += scan_file(rel, ext, text)

    candidates.sort(key=lambda c: (c["path"], c["line"], c["rule"]))
    counts: dict[str, int] = {}
    for c in candidates:
        counts[c["rule"]] = counts.get(c["rule"], 0) + 1

    notes: list[str] = []
    if not candidates:
        notes.append("no rule matches — this is a candidate generator with a "
                     "curated rule table, not proof of safety; the agent's own "
                     "reading still applies")
    notes.append("rule severities are hints from the table — the security-auditor "
                 "owns the final severity after verifying reachability")

    out = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target": str(target),
        "filesScanned": files_scanned,
        "ruleCounts": counts,
        "candidateCount": len(candidates),
        "candidates": candidates,
        "notes": notes,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    out_path.write_text(payload, encoding="utf-8")

    if args.json:
        print(payload)
        return
    print(f"sast sweep: {len(candidates)} candidate(s) across {files_scanned} file(s)")
    for rid in sorted(counts, key=lambda r: -counts[r]):
        print(f"  {rid}: {counts[rid]}")
    for c in candidates[:15]:
        print(f"  {c['location']}  {c['rule']} ({c['severity']})  {c['snippet'][:80]}")
    if len(candidates) > 15:
        print(f"  … and {len(candidates) - 15} more (see {out_path})")
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
