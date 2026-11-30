#!/usr/bin/env python3
"""Deterministic secret-pattern sweep for the security audit.

Usage:
    python3 check_secrets.py [TARGET] [--out PATH] [--no-history]
                             [--max-history-mb N] [--json]

Defaults:
    TARGET       .            (the directory to sweep)
    --out        audit-report/secrets-data.json
    --no-history skip the git-history pass (working tree only)

Secrets are exactly the kind of fact an LLM can both hallucinate and miss,
so the sweep is anchored by a script before the agent's judgment is layered
on. It scans:

    - the working tree (text files; vendored/build dirs, lockfiles and
      binaries are skipped)
    - git history, when a .git exists: every line ever *added* by any commit
      (`git log -p`, read-only — allowed in static mode), with commit +
      file + line attribution

Every hit is a **candidate**: the security-auditor verifies each one (real
value vs. example/test/fixture, still live or long-rotated) before it
becomes a finding; the script never claims a secret is real. Obvious
examples and placeholders (documented AWS example keys, values containing
"example"/"placeholder"/…) are recorded under `allowlisted` — visible
evidence that they were seen and judged, never silently dropped.

Redaction: output carries location + a redacted prefix (first 4 chars) only
— the full value never lands in the audit trail. A secret found by an audit
must not be exfiltrated by the audit.

Exit code 0 whenever the output was written (candidates are data, not
errors); 1 on input errors. Python 3 standard library only — runs in
static mode.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "software-audit/secrets-data@1"

# ------------------------------------------------------------------ rules

def R(rule, pattern, severity, cwe, why, group=0):
    return {"id": rule, "re": re.compile(pattern), "severity": severity,
            "cwe": cwe, "why": why, "group": group}

RULES = [
    R("aws-access-key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", "critical", "CWE-798",
      "AWS access key id format"),
    R("aws-secret-key",
      r"(?i)aws_secret_access_key\s*[:=]\s*[\"']?([A-Za-z0-9/+=]{35,45})",
      "critical", "CWE-798", "AWS secret access key assignment", group=1),
    R("github-token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|github_pat_[A-Za-z0-9_]{20,}",
      "critical", "CWE-798", "GitHub token format"),
    R("gitlab-token", r"\bglpat-[A-Za-z0-9_-]{18,}\b", "critical", "CWE-798",
      "GitLab personal access token format"),
    R("slack-token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", "critical", "CWE-798",
      "Slack token format"),
    R("slack-webhook", r"https://hooks\.slack\.com/services/T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9]+",
      "high", "CWE-798", "Slack incoming-webhook URL (contains a credential)"),
    R("stripe-live-key", r"\b[sr]k_live_[A-Za-z0-9]{16,}\b", "critical", "CWE-798",
      "Stripe live secret/restricted key format"),
    R("google-api-key", r"\bAIza[0-9A-Za-z_-]{35}\b", "critical", "CWE-798",
      "Google API key format"),
    R("private-key-block", r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "critical", "CWE-321",
      "private key material committed"),
    R("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
      "medium", "CWE-312", "signed JWT literal — often a session token in source"),
    R("connection-string",
      r"\b(?:postgres|postgresql|mysql|mongodb(?:\+srv)?|redis|amqp|ftp)://[^\s'\"@/]+:[^\s'\"@]+@",
      "high", "CWE-798", "connection string with embedded credentials"),
    R("basic-auth-header",
      r"(?i)authorization[\"']?\s*[:=]\s*[\"']?(?:basic|bearer)\s+[A-Za-z0-9+/=]{12,}",
      "high", "CWE-798", "hardcoded Authorization header value"),
]

# generic keyword assignment, e.g.  SECRET_KEY = "..." / password: hunter2 /
# app.config["TOKEN"] = "..."  — quoted values always qualify; unquoted values
# only when they do not look like a variable reference (they must contain a
# non-identifier character: / + = . @, or mixed-case entropy). The keyword group
# is non-capturing so the capture groups are exactly the candidate values.
GENERIC_NAME = (r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?key"
                r"|admin[_-]?token|token|credential)\w*(?:\"\])?\s*[:=]\s*")
GENERIC_VALUE_QUOTED = r"(?:\"([^\"]{8,})\"|'([^']{8,})')"
GENERIC_VALUE_BARE = r"([^\s\"'#]{8,})"
GENERIC_RE = re.compile(GENERIC_NAME + "(?:" + GENERIC_VALUE_QUOTED + "|" + GENERIC_VALUE_BARE + ")")
GENERIC_RULE = "generic-credential"

# values that are references, not secrets — dropped (not allowlisted: not even
# candidates). allowlist reasons are recorded; drops are just noise.
DROP_RE = re.compile(
    r"(?i)\A(?:"
    r"https?://|ftp://"                     # URLs (webhooks have their own rule)
    r"|os\.environ|process\.env|getenv|env\.|environ"
    r"|\$\{|\{\{|%\(|%\{|#\{|\$\(|\$[A-Za-z_{]"   # interpolation / shell vars
    r"|[A-Z][A-Z0-9_]*\Z"                    # bare ALL_CAPS identifier reference
    r"|true\Z|false\Z|none\Z|null\Z|nil\Z|0\Z|\d+\Z"
    r"|\*\*\*+|x{4,}\Z|<[^>]{2,}>|\.\.\.*"
    r")")

ALLOWLIST_RES = [
    ("documented example key", re.compile(
        r"\A(?:AKIAIOSFODNN7EXAMPLE|wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
        r"|AKIAIOSFODNN7EXAMPLEKEY)\Z")),
    ("example/placeholder value", re.compile(
        r"(?i)example|placeholder|dummy|sample|changeme|change[-_]me|xxxx"
        r"|your[-_ ]|insert[-_ ]|replace[-_ ]me|fixme|not[-_ ]?a[-_ ]?(secret|token|key)")),
]

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox",
             ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build",
             "target", ".idea", ".vscode", ".next", ".terraform", "coverage",
             "site-packages", ".eggs", "vendor", "third_party"}
SKIP_FILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
              "Pipfile.lock", "composer.lock", "Gemfile.lock", "go.sum",
              "Cargo.lock", "mix.lock", "pubspec.lock", "Cargo.lock"}
MAX_FILE_BYTES = 1_000_000


def fail(msg: str) -> None:
    print(f"check_secrets: {msg}", file=sys.stderr)
    sys.exit(1)


def redact(value: str) -> str:
    return (value[:4] + "…") if len(value) > 4 else value


def allowlist_reason(value: str) -> str | None:
    for reason, rx in ALLOWLIST_RES:
        if rx.search(value):
            return reason
    return None


def scan_line(line: str):
    """Yield (rule_id, severity, cwe, why, value) for one line of text."""
    for rule in RULES:
        m = rule["re"].search(line)
        if m:
            value = m.group(rule["group"]) or m.group(0)
            yield rule["id"], rule["severity"], rule["cwe"], rule["why"], value
    m = GENERIC_RE.search(line)
    if m:
        quoted, value = (m.group(1) or m.group(2)), next(
            (g for g in m.groups() if g), "")
        # bare values that contain call syntax are code references, not literals
        if value and not DROP_RE.search(value) \
                and (quoted or ("(" not in value and ")" not in value)):
            yield (GENERIC_RULE, "high", "CWE-798",
                   "credential-like keyword assigned a literal value", value)


def looks_binary(chunk: bytes) -> bool:
    return b"\x00" in chunk


def scan_working_tree(target: Path, candidates: list, allowlisted: list) -> dict:
    files_scanned = 0
    bytes_scanned = 0
    skipped_files = 0
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not d.startswith("audit-report")]
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if name in SKIP_FILES:
                skipped_files += 1
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    skipped_files += 1
                    continue
                with path.open("rb") as fh:
                    head = fh.read(1024)
                if looks_binary(head):
                    skipped_files += 1
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                skipped_files += 1
                continue
            rel = path.relative_to(target).as_posix()
            files_scanned += 1
            bytes_scanned += len(text)
            for lineno, line in enumerate(text.splitlines(), 1):
                for rule_id, sev, cwe, why, value in scan_line(line):
                    entry = {
                        "rule": rule_id, "severity": sev, "cwe": cwe, "why": why,
                        "path": rel, "line": lineno, "commit": None,
                        "inHistory": False, "redactedPrefix": redact(value),
                    }
                    reason = allowlist_reason(value)
                    if reason:
                        entry["reason"] = reason
                        allowlisted.append(entry)
                    else:
                        candidates.append(entry)
    return {"filesScanned": files_scanned, "bytesScanned": bytes_scanned,
            "skippedFiles": skipped_files}


def scan_history(target: Path, max_bytes: int, candidates: list, allowlisted: list):
    """Walk `git log -p` and match every line any commit ever added."""
    commit_re = re.compile(r"^commit ([0-9a-f]{7,40})$", re.M)
    file_re = re.compile(r"^\+\+\+ b/(.+)$")
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")
    try:
        proc = subprocess.run(
            ["git", "-C", str(target), "log", "-p", "--no-color", "--date=iso"],
            capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"historyChecked": False, "historyReason": f"git log failed: {e}",
                "commits": 0, "truncated": False}
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()[:200]
        return {"historyChecked": False, "historyReason": f"git log exited {proc.returncode}: {err}",
                "commits": 0, "truncated": False}
    out = proc.stdout
    truncated = len(out) > max_bytes
    text = out[:max_bytes].decode("utf-8", errors="replace")

    commit = None
    path = None
    lineno = 0
    commits_seen: set[str] = set()
    for line in text.splitlines():
        cm = commit_re.match(line)
        if cm:
            commit = cm.group(1)
            commits_seen.add(commit[:10])
            continue
        fm = file_re.match(line)
        if fm:
            path = fm.group(1).strip()
            lineno = 0
            continue
        hm = hunk_re.match(line)
        if hm:
            lineno = int(hm.group(1))
            continue
        if line.startswith("+++") or line.startswith("---") or not line.startswith("+"):
            if not line.startswith(("+", "-", "@@", "diff ", "index ", "commit ",
                                    "Author", "Date", "Merge")):
                lineno += 1  # context line advances the new-file line number
            continue
        content = line[1:]
        for rule_id, sev, cwe, why, value in scan_line(content):
            entry = {
                "rule": rule_id, "severity": sev, "cwe": cwe, "why": why,
                "path": path or "?", "line": lineno,
                "commit": commit[:10] if commit else None,
                "inHistory": True, "redactedPrefix": redact(value),
            }
            reason = allowlist_reason(value)
            if reason:
                entry["reason"] = reason
                allowlisted.append(entry)
            else:
                candidates.append(entry)
        lineno += 1  # the added line occupies `lineno`; the next one follows
    return {"historyChecked": True, "historyReason": None,
            "commits": len(commits_seen), "truncated": truncated}


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("target", nargs="?", default=".",
                    help="directory to sweep (default: .)")
    ap.add_argument("--out", default="audit-report/secrets-data.json",
                    help="output path (default: audit-report/secrets-data.json)")
    ap.add_argument("--no-history", action="store_true",
                    help="skip the git-history pass")
    ap.add_argument("--max-history-mb", type=float, default=64.0,
                    help="cap on git log -p bytes scanned (default: 64)")
    ap.add_argument("--json", action="store_true", help="print the raw result JSON")
    args = ap.parse_args()

    target = Path(args.target)
    if not target.is_dir():
        fail(f"target not a directory: {target}")
    if args.max_history_mb <= 0:
        fail("--max-history-mb must be positive")

    candidates: list[dict] = []
    allowlisted: list[dict] = []
    notes: list[str] = []

    tree_stats = scan_working_tree(target, candidates, allowlisted)

    history = None
    if args.no_history:
        notes.append("history not swept (--no-history) — record the pass as "
                     "skipped, never as clean")
    elif not (target / ".git").exists():
        history = {"historyChecked": False,
                   "historyReason": "no .git — source snapshot, history not sweepable",
                   "commits": 0, "truncated": False}
        notes.append("no .git found — git history could not be swept; record the "
                     "area as unchecked (a snapshot can still hold secrets in its "
                     "past if a repo exists elsewhere)")
    else:
        history = scan_history(target, int(args.max_history_mb * 1_000_000),
                               candidates, allowlisted)
        if not history["historyChecked"]:
            notes.append(f"history sweep failed: {history['historyReason']}")
        else:
            if history["truncated"]:
                notes.append(f"git log -p exceeded {args.max_history_mb:.0f} MiB — "
                             "history scan truncated; the oldest commits were not "
                             "swept, record that")
            notes.append(f"history swept: {history['commits']} commit(s) examined")

    if tree_stats["skippedFiles"]:
        notes.append(f"{tree_stats['skippedFiles']} file(s) skipped (lockfiles, "
                     "binaries, oversized)")
    if not candidates and not allowlisted:
        notes.append("no secret-pattern candidates matched — the pattern sweep is a "
                     "candidate generator, not proof of absence; the agent's own "
                     "reading still applies")

    # dedupe identical (rule, path, line, commit) — a value can match twice per line
    def dedupe(rows: list[dict]) -> list[dict]:
        seen: set[tuple] = set()
        out = []
        for r in rows:
            key = (r["rule"], r["path"], r["line"], r["commit"])
            if key in seen:
                continue
            seen.add(key)
            out.append(r)
        return out

    candidates = sorted(dedupe(candidates), key=lambda r: (r["inHistory"], r["path"], r["line"], r["rule"]))
    allowlisted = sorted(dedupe(allowlisted), key=lambda r: (r["inHistory"], r["path"], r["line"], r["rule"]))

    out = {
        "schema": SCHEMA,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target": str(target),
        "filesScanned": tree_stats["filesScanned"],
        "bytesScanned": tree_stats["bytesScanned"],
        "history": history,
        "candidateCount": len(candidates),
        "allowlistedCount": len(allowlisted),
        "candidates": candidates,
        "allowlisted": allowlisted,
        "notes": notes,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    out_path.write_text(payload, encoding="utf-8")

    if args.json:
        print(payload)
        return
    hist = "no git history" if not history or not history.get("historyChecked") \
        else f"{history['commits']} commit(s)"
    print(f"secret sweep: {len(candidates)} candidate(s), "
          f"{len(allowlisted)} allowlisted example(s)/placeholder(s) — "
          f"{tree_stats['filesScanned']} file(s), history: {hist}")
    for c in candidates[:20]:
        loc = f"{c['path']}:{c['line']}" + (f" @ {c['commit']}" if c["commit"] else "")
        print(f"  candidate {c['rule']} ({c['severity']}) {loc} — {c['redactedPrefix']}")
    if len(candidates) > 20:
        print(f"  … and {len(candidates) - 20} more (see {out_path})")
    for a in allowlisted[:10]:
        loc = f"{a['path']}:{a['line']}" + (f" @ {a['commit']}" if a["commit"] else "")
        print(f"  allowlisted {a['rule']} {loc} — {a['reason']}")
    if len(allowlisted) > 10:
        print(f"  … and {len(allowlisted) - 10} more (see {out_path})")
    for n in notes:
        print(f"  note: {n}")
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
