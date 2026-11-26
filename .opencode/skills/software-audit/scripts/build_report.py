#!/usr/bin/env python3
"""Build the interactive audit report HTML from report-data.json.

Usage:
    python3 build_report.py [DATA_JSON] [OUT_HTML] [--template PATH]

Defaults:
    DATA_JSON      audit-report/report-data.json   (relative to the current directory)
    OUT_HTML       <DATA_JSON dir>/REPORT.html
    --template     assets/report-template.html bundled with this skill

Reads the JSON data, injects it into the template over the
/*__AUDIT_DATA__*/null marker, and writes a self-contained HTML file that
works offline (no external assets). Uses only the Python 3 standard
library, so it also runs in static audit mode.

See references/report-data.md for the data schema.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

MARKER = "/*__AUDIT_DATA__*/null"


def fail(msg: str) -> None:
    print(f"build_report: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    here = Path(__file__).resolve().parent
    default_template = here.parent / "assets" / "report-template.html"

    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("data", nargs="?", default="audit-report/report-data.json",
                    help="path to report-data.json")
    ap.add_argument("out", nargs="?", default=None,
                    help="output HTML path (default: REPORT.html next to DATA)")
    ap.add_argument("--template", default=str(default_template),
                    help="HTML template path (default: bundled template)")
    args = ap.parse_args()

    data_path = Path(args.data)
    if not data_path.is_file():
        fail(f"data file not found: {data_path} — write report-data.json first "
             "(schema: references/report-data.md)")
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{data_path} is not valid JSON: {e}")

    # Minimal validation so the template never renders garbage.
    problems = []
    if not isinstance(data, dict):
        problems.append("top-level value must be an object")
    else:
        if not isinstance(data.get("meta"), dict):
            problems.append("'meta' (object) is required")
        if not isinstance(data.get("findings"), list):
            problems.append("'findings' (array) is required")
    if problems:
        fail("invalid report data: " + "; ".join(problems))

    template_path = Path(args.template)
    if not template_path.is_file():
        fail(f"template not found: {template_path}")
    template = template_path.read_text(encoding="utf-8")
    if MARKER not in template:
        fail(f"template {template_path} lacks the {MARKER!r} marker")

    # "</" would let data text close the <script> tag early; "\/" is a valid
    # JSON escape for "/" and keeps the payload inside the script element.
    payload = json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/")
    html_out = template.replace(MARKER, payload)

    out_path = Path(args.out) if args.out else data_path.parent / "REPORT.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_out, encoding="utf-8")

    sev_counts: dict[str, int] = {}
    for f in data.get("findings", []):
        sev = f.get("severity", "unknown")
        sev_counts[sev] = sev_counts.get(sev, 0) + 1
    breakdown = ", ".join(f"{v} {k}" for k, v in sorted(sev_counts.items())) or "no findings"
    print(f"wrote {out_path} ({len(html_out):,} bytes) — "
          f"{len(data.get('findings', []))} findings: {breakdown}")


if __name__ == "__main__":
    main()