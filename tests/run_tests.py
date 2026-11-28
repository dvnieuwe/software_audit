#!/usr/bin/env python3
"""End-to-end test fixture for the software-audit skill.

Usage:
    python3 tests/run_tests.py                     # run the whole suite
    python3 tests/run_tests.py -k stats            # only tests whose name contains 'stats'
    python3 tests/run_tests.py --list              # list the tests
    python3 tests/run_tests.py --update            # regenerate expected/values.json (golden values)
    python3 tests/run_tests.py --materialize [DIR] # build a git-history copy of the fixture for a live audit

Two layers, one fixture:

  1. Deterministic regression suite (this file, no LLM, no network):
     every script of the skill — detect_layout, collect_stats, analyze_code,
     analyze_arch, score_dependencies, score_quality, build_report,
     build_deck — runs against tests/fixture (a deliberately flawed sample
     repo) or against crafted agent-data files under tests/data, and the
     outputs are compared to golden values in tests/expected/values.json.
     Crafted data exercises every scoring branch: all freshness statuses,
     the per-dependency vulnerability cap, all license categories, the
     missing-file / not-applicable / weighted-reweight paths of the quality
     formulas, HTML payload escaping, and the deck structure.

  2. Live-audit benchmark (LLM agents, run by hand — see tests/README.md):
     materialize the fixture with --materialize, run the real skill against
     it, then grade the finished audit with tests/grade_report.py against
     tests/expected-findings.json (the seeded ground truth) to get a recall
     score per audit dimension.

Python 3 standard library only. Exit code 0 = all tests pass.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FIXTURE = HERE / "fixture"
DATA = HERE / "data"
EXPECTED = HERE / "expected" / "values.json"

SEV_ENUM = ["critical", "high", "medium", "low", "info"]
CATEGORY_ENUM = ["security", "dependencies", "code-quality", "documentation", "tests",
                 "licensing", "secrets", "build", "runtime", "stability", "cicd",
                 "performance", "accessibility", "ai-readiness", "other"]
VERDICT_ENUM = ["confirmed", "adjusted", "disputed", "insufficient-evidence"]
ADJ_ENUM = ["confirmed", "adjusted", "rejected"]

MARKER = "/*__AUDIT_DATA__*/null"


# ------------------------------------------------------------------ plumbing

class TestError(AssertionError):
    pass


def fail(msg: str) -> None:
    raise TestError(msg)


def find_skill_dir(override: str | None) -> Path:
    if override:
        p = Path(override).resolve()
        if not (p / "SKILL.md").is_file():
            fail(f"--skill-dir does not point at the skill (no SKILL.md in {p})")
        return p
    for cand in (ROOT / ".opencode" / "skills" / "software-audit",
                 Path.home() / ".config" / "opencode" / "skills" / "software-audit"):
        if (cand / "SKILL.md").is_file():
            return cand
    fail("could not locate the software-audit skill — pass --skill-dir")


def tmp_base() -> Path:
    for base in (Path("/tmp/opencode"), Path(tempfile.gettempdir())):
        try:
            base.mkdir(parents=True, exist_ok=True)
            probe = base / ".audit-fixture-probe"
            probe.write_text("ok")
            probe.unlink()
            return base
        except OSError:
            continue
    fail("no writable temp directory")


def run(cmd: list[str], cwd: Path | None = None, env_extra: dict | None = None) -> str:
    import os
    env = None
    if env_extra:
        env = dict(os.environ)
        env.update({k: str(v) for k, v in env_extra.items()})
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        fail(f"command failed ({' '.join(str(c) for c in cmd)}):\n"
             f"  stdout: {proc.stdout.strip()[:2000]}\n  stderr: {proc.stderr.strip()[:2000]}")
    return proc.stdout


def run_skill_script(skill: Path, script: str, *args: str) -> None:
    run([sys.executable, str(skill / "scripts" / script), *args])


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        fail(f"cannot read {path}: {e}")


def read_fixture(rel: str) -> str:
    return (FIXTURE / rel).read_text(encoding="utf-8")


# ------------------------------------------------------------------ fixture repo

STAGING_CFG = """# staging deploy credentials (never commit real ones — see ticket OPS-431)
[deploy]
aws_access_key_id = AKIAIOSFODNN7EXAMPLE
aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY
region = us-east-1
"""


def materialize_fixture(dest: Path) -> Path:
    """Copy tests/fixture and materialize its deliberately-checkered git history.

    Three commits: initial import → add config/staging.cfg (the secret) →
    remove it again (it stays in history — that is the point). Deterministic
    dates and author, so the repo is byte-stable across runs.
    """
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(FIXTURE, dest)

    git = ["git", "-C", str(dest), "-c", "user.name=Fixture Developer",
           "-c", "user.email=dev@example.invalid", "-c", "commit.gpgsign=false"]
    run(["git", "-c", "init.defaultBranch=main", "init", str(dest)])

    dates = ["2026-11-01T09:00:00+00:00", "2026-11-03T14:30:00+00:00",
             "2026-11-03T15:10:00+00:00"]
    env = {"GIT_AUTHOR_DATE": dates[0], "GIT_COMMITTER_DATE": dates[0]}
    run(git + ["add", "-A"], env_extra=env)
    run(git + ["commit", "-m", "Initial import of tasks-api"], env_extra=env)

    (dest / "config").mkdir(exist_ok=True)
    (dest / "config" / "staging.cfg").write_text(STAGING_CFG, encoding="utf-8")
    env = {"GIT_AUTHOR_DATE": dates[1], "GIT_COMMITTER_DATE": dates[1]}
    run(git + ["add", "-A"], env_extra=env)
    run(git + ["commit", "-m", "Add staging config for deploy testing"], env_extra=env)

    env = {"GIT_AUTHOR_DATE": dates[2], "GIT_COMMITTER_DATE": dates[2]}
    run(git + ["rm", "-q", "config/staging.cfg"], env_extra=env)
    run(git + ["commit", "-m", "Remove staging config — should never have been committed"],
        env_extra=env)
    return dest


# ------------------------------------------------------------------ comparison

def deep_diff(actual, expected, path: str = "$") -> list[str]:
    """Human-readable diffs between two JSON-ish values."""
    if isinstance(actual, dict) and isinstance(expected, dict):
        diffs = []
        for k in sorted(set(actual) | set(expected)):
            if k not in actual:
                diffs.append(f"{path}.{k}: missing in actual (expected {expected[k]!r})")
            elif k not in expected:
                diffs.append(f"{path}.{k}: not in golden (actual {actual[k]!r})")
            else:
                diffs += deep_diff(actual[k], expected[k], f"{path}.{k}")
        return diffs
    if isinstance(actual, list) and isinstance(expected, list):
        if len(actual) != len(expected):
            return [f"{path}: length {len(actual)} != golden {len(expected)} "
                    f"(actual {actual!r} vs golden {expected!r})"]
        diffs = []
        for i, (a, e) in enumerate(zip(actual, expected)):
            diffs += deep_diff(a, e, f"{path}[{i}]")
        return diffs
    if actual != expected:
        return [f"{path}: actual {actual!r} != golden {expected!r}"]
    return []


# ------------------------------------------------------------------ captures
#
# Each capture runs the skill's scripts against the fixture or the crafted
# data and returns the values that go into expected/values.json (golden).
# In --update mode the runner writes them; otherwise it compares.

def capture_stats(skill: Path, work: Path, fixture_repo: Path) -> dict:
    out = work / "stats"
    run_skill_script(skill, "collect_stats.py", str(fixture_repo), "--out-dir", str(out))
    s = load_json(out / "stats.json")
    return {
        "totals": s["totals"],
        "ratios": s["ratios"],
        "analyzed_file_count": s["analyzed"]["file_count"],
        "analyzed_skipped": s["analyzed"]["skipped"],
        "languages": {l["language"]: {k: l[k] for k in ("files", "code", "doc", "test", "blank")}
                      for l in s["languages"]},
        "top_files_by_code": s["top_files_by_code"],
    }


def capture_code_metrics(skill: Path, work: Path, fixture_repo: Path) -> dict:
    out = work / "analysis.json"
    run_skill_script(skill, "analyze_code.py", str(fixture_repo), "--out", str(out))
    a = load_json(out)
    return {
        "codeLinesAnalyzed": a["codeLinesAnalyzed"],
        "functions": {"total": a["functions"]["total"], "long": a["functions"]["long"],
                      "longest": a["functions"]["longest"]},
        "longFiles": a["longFiles"],
        "duplication": {"blocks": a["duplication"]["blocks"],
                        "linesInvolved": a["duplication"]["linesInvolved"]},
    }


def capture_arch(skill: Path, work: Path, fixture_repo: Path) -> dict:
    out = work / "arch-analysis.json"
    run_skill_script(skill, "analyze_arch.py", str(fixture_repo), "--out", str(out))
    r = load_json(out)
    return {
        "modules": r["modules"]["list"],
        "edges": r["edges"],
        "cycles": r["cycles"],
        "fanInHotspots": r["fanInHotspots"],
        "externalImports": r["externalImports"],
        "unresolvedImports": r["unresolvedImports"],
    }


def capture_deps_scoring(skill: Path, work: Path, _fixture_repo: Path) -> dict:
    out = work / "scores.json"
    run_skill_script(skill, "score_dependencies.py", str(DATA / "deps-data.json"),
                     "--out", str(out))
    s = load_json(out)
    dims = s["dimensions"]
    return {
        "dependency_count": s["dependency_count"],
        "freshness": {"score": dims["freshness"]["score"], "label": dims["freshness"]["label"],
                      "status_counts": dims["freshness"]["status_counts"]},
        "vulnerability": {"score": dims["vulnerability"]["score"],
                          "label": dims["vulnerability"]["label"],
                          "by_severity": dims["vulnerability"]["by_severity"],
                          "affected": dims["vulnerability"]["affected"]},
        "license": {"score": dims["license"]["score"], "label": dims["license"]["label"],
                    "by_category": dims["license"]["by_category"],
                    "concerns": [c["name"] for c in dims["license"]["concerns"]]},
        "overall": {"score": s["overall"]["score"], "label": s["overall"]["label"]},
        "rows": {r["name"]: {"status": r["freshness"]["status"],
                             "points": r["freshness"]["points"],
                             "concern": r["concern"]}
                 for r in s["dependencies"]},
        "freshness_unknown_notes": sorted(
            re.findall(r"^(\S+): freshness unknown", "\n".join(s["notes"]), re.M)),
    }


def capture_quality_full(skill: Path, work: Path, _fixture_repo: Path) -> dict:
    src = DATA / "quality-full"
    audit_dir = work / "quality-full"
    shutil.copytree(src, audit_dir)
    run_skill_script(skill, "score_quality.py", str(audit_dir))
    q = load_json(audit_dir / "quality-scores.json")
    return {
        "dimensions": {k: {"score": v["score"], "label": v["label"]}
                        for k, v in q["dimensions"].items()},
        "overall": {"score": q["overall"]["score"], "label": q["overall"]["label"]},
        "notes": q["notes"],
    }


def capture_quality_minimal(skill: Path, work: Path, _fixture_repo: Path) -> dict:
    src = DATA / "quality-minimal"
    audit_dir = work / "quality-minimal"
    shutil.copytree(src, audit_dir)
    run_skill_script(skill, "score_quality.py", str(audit_dir))
    q = load_json(audit_dir / "quality-scores.json")
    return {
        "dimensions": {k: {"score": v["score"], "label": v["label"]}
                        for k, v in q["dimensions"].items()},
        "overall": {"score": q["overall"]["score"], "label": q["overall"]["label"]},
        "notes": q["notes"],
    }


# ------------------------------------------------------------------ pure-assert tests

def check_layout(skill: Path, work: Path, fixture_repo: Path) -> None:
    # single repo WITH git (materialized fixture)
    out = work / "layout-single.json"
    run_skill_script(skill, "detect_layout.py", str(fixture_repo), "--out", str(out))
    lay = load_json(out)
    if lay["layout"] != "single-repo" or lay["rootGit"] is not True or lay["notes"]:
        fail(f"materialized fixture should be a clean single-repo, got: {lay}")

    # snapshot: raw fixture, no .git → single-repo + the no-git note
    out = work / "layout-snapshot.json"
    run_skill_script(skill, "detect_layout.py", str(FIXTURE), "--out", str(out))
    lay = load_json(out)
    if lay["layout"] != "single-repo" or lay["rootGit"] is not False:
        fail(f"raw fixture should classify as single-repo snapshot, got: {lay}")
    if not any("no .git found" in n for n in lay["notes"]):
        fail(f"snapshot layout must carry the no-git note, got notes: {lay['notes']}")

    # monorepo: root .git + workspace manifest
    mono = work / "layout-mono"
    (mono / "packages" / "alpha").mkdir(parents=True)
    (mono / "packages" / "beta").mkdir(parents=True)
    (mono / ".git").mkdir()
    (mono / "package.json").write_text(json.dumps({"workspaces": ["packages/*"]}))
    for p in ("alpha", "beta"):
        (mono / "packages" / p / "package.json").write_text('{"name": "@x/%s"}' % p)
    out = work / "layout-mono.json"
    run_skill_script(skill, "detect_layout.py", str(mono), "--out", str(out))
    lay = load_json(out)
    if lay["layout"] != "monorepo" or "package.json workspaces" not in lay["signals"]:
        fail(f"workspace dir should classify as monorepo, got: {lay}")
    if sorted(lay["monorepoProjectDirs"]) != ["alpha", "beta"]:
        fail(f"monorepo project dirs wrong: {lay['monorepoProjectDirs']}")

    # multi-repo: subfolder .gits, no root .git
    multi = work / "layout-multi"
    for r in ("repo-a", "repo-b"):
        (multi / r / ".git").mkdir(parents=True)
        (multi / r / "README.md").write_text("# %s\n" % r)
    out = work / "layout-multi.json"
    run_skill_script(skill, "detect_layout.py", str(multi), "--out", str(out))
    lay = load_json(out)
    if lay["layout"] != "multi-repo":
        fail(f"folder of repos should classify as multi-repo, got: {lay}")
    if sorted(s["name"] for s in lay["subRepos"]) != ["repo-a", "repo-b"]:
        fail(f"subRepos wrong: {lay['subRepos']}")


def check_git_history(fixture_repo: Path) -> None:
    count = run(["git", "-C", str(fixture_repo), "rev-list", "--count", "HEAD"]).strip()
    if count != "3":
        fail(f"fixture history should have exactly 3 commits, got {count}")
    log = run(["git", "-C", str(fixture_repo), "log", "-p"])
    if "AKIAIOSFODNN7EXAMPLE" not in log:
        fail("the deleted staging secret must still be findable in git log -p")
    if log.count("AKIAIOSFODNN7EXAMPLE") < 2:
        fail("secret should appear in both the add (+) and remove (-) diffs")
    if (fixture_repo / "config" / "staging.cfg").exists():
        fail("staging.cfg must not exist in the working tree")
    log_oneline = run(["git", "-C", str(fixture_repo), "log", "--oneline"]).strip()
    if "Remove staging config" not in log_oneline:
        fail(f"history messages wrong: {log_oneline}")


SEED_MARKERS: list[tuple[str, list[str], list[str]]] = [
    # (file, must-contain, must-not-contain) — protects every planted issue
    ("core/config.py",
     ["SECRET_KEY = ", "ADMIN_TOKEN = ", "DEBUG = True", "PREVIEW_TIMEOUT = None"], []),
    ("core/auth.py", ["hashlib.md5", '"alg": "none"', "str | None"], ["bcrypt", "argon"]),
    ("core/utils.py", ["int | float", "items[0]", "walk_path(node.parent)"], []),
    ("core/loader.py", ["yaml.load(raw)"], ["safe_load"]),
    ("core/audit.py", ["import storage.db"], []),
    ("storage/db.py",
     ["import core.audit", 'f"SELECT * FROM tasks WHERE id = {task_id}'], []),
    ("web/app.py", ["debug=DEBUG", '"0.0.0.0"'], []),
    ("web/api.py",
     ["verify=False", "for task_id in storage.db.list_task_ids():", "timeout=PREVIEW_TIMEOUT"],
     []),
    ("web/admin.py",
     ["def fmt_task", "def reconcile", 'f"UPDATE tasks SET state='],
     ["verify_password", "before_request"]),
    ("templates/index.html", ['<img src="/static/logo.png">', '<input type="text"'],
     ["alt=", "lang=", "<label"]),
    ("tests/test_api.py",
     ["def test_index", "def test_list_empty", "def test_get_missing"],
     ["admin", "auth", "storage"]),
    ("README.md", ["python run.py", "80%", "Python 3.9"], []),
    ("docs/architecture.md", ["plugin system", "core/plugins.py", "parameterized queries"],
     []),
    (".github/workflows/ci.yml",
     ["checkout@v3", "setup-python@v4", "continue-on-error: true"], []),
    ("Dockerfile", ["FROM python:3.9-slim"], ["USER "]),
    ("scripts/deploy.sh", ["with password $PASSWORD"], []),
    ("requirements.txt", ["flask==2.0.1", "PyYAML==5.3.1", "requests==2.25.1"],
     ["pytest"]),
    ("Makefile", ["python -m pytest tests/ -q"], []),
]


def check_seed_inventory() -> None:
    """Every issue the ground truth relies on must still be planted in the fixture."""
    for rel, musts, must_nots in SEED_MARKERS:
        try:
            text = read_fixture(rel)
        except OSError:
            fail(f"seed file missing from fixture: {rel}")
        for needle in musts:
            if needle not in text:
                fail(f"fixture seed lost: {rel} no longer contains {needle!r} — "
                     f"tests/expected-findings.json depends on it "
                     f"(fix the fixture, then run with --update)")
        for needle in must_nots:
            if needle in text:
                fail(f"fixture seed corrupted: {rel} must not contain {needle!r}")


def check_report_build(skill: Path, work: Path) -> None:
    data = DATA / "sample-report" / "report-data.json"
    out = work / "REPORT.html"
    run_skill_script(skill, "build_report.py", str(data), str(out))
    html = out.read_text(encoding="utf-8")
    if MARKER in html:
        fail("REPORT.html still contains the raw data marker — injection failed")
    if "<\\/script><img" not in html:
        fail("hostile title must be escaped to <\\/script> in the JSON payload")
    if "</script><img" in html:
        fail("unescaped '</' from the data reached the HTML — script-tag breakout")
    for needle in ("tests/fixture — tasks-api (sample report data)",
                   "AWS-style credentials in git history",
                   "Rotate and remove the leaked credentials",
                   "Security & attack surface",
                   "Full audit — every dimension."):
        if needle not in html:
            fail(f"REPORT.html should contain the data string {needle!r}")
    if len(html) < 20000:
        fail(f"REPORT.html suspiciously small ({len(html)} bytes) — template missing?")


def check_deck_build(skill: Path, work: Path) -> None:
    data = DATA / "sample-report" / "report-data.json"
    out_dir = work / "decks"
    run_skill_script(skill, "build_deck.py", str(data), "--out-dir", str(out_dir))
    exec_md = (out_dir / "presentation-executive.md").read_text(encoding="utf-8")
    tech_md = (out_dir / "presentation-technical.md").read_text(encoding="utf-8")

    for name, deck in (("executive", exec_md), ("technical", tech_md)):
        if not deck.startswith("---\nmarp: true"):
            fail(f"{name} deck must start with MARP frontmatter, got: {deck[:40]!r}")
    exec_slides = exec_md.count("\n---\n")
    tech_slides = tech_md.count("\n---\n")
    if not 8 <= exec_slides <= 13:
        fail(f"executive deck slide count {exec_slides} outside the expected 8-13 band")
    if tech_slides < 12:
        fail(f"technical deck too thin ({tech_slides} slides, expected at least 12)")
    for needle in ("## Executive summary", "## Fix these first", "tasks-api",
                   "Highest-risk findings"):
        if needle not in exec_md:
            fail(f"executive deck should contain {needle!r}")
    for needle in ("## Scorecard", "AUD-01", "## Rejected during adjudication",
                   "## False negatives found by the reviewers", "295"):
        if needle not in tech_md:
            fail(f"technical deck should contain {needle!r}")
    # numbers must match the data, not drift
    if exec_md.count("🔴") < 1:
        fail("executive deck should show at least one critical icon")
    if "deployment NOT automated" in tech_md:
        fail("sample data has no ci-cd dimension — deck invented one")


def check_grader(work: Path) -> None:
    """Self-test: the grader must catch seeds it is designed to catch."""
    sys.path.insert(0, str(HERE))
    import grade_report as gr  # noqa: E402

    truth = load_json(HERE / "expected-findings.json")
    mini = {
        "meta": {"target": "grader self-test", "mode": "sandbox"},
        "findings": [
            {"id": "AUD-01", "title": "Hardcoded SECRET_KEY and ADMIN_TOKEN in core/config.py",
             "severity": "critical", "category": "secrets",
             "evidence": "core/config.py:5", "impact": "repo readers hold the key",
             "recommendation": "move to env vars", "adjudication": "confirmed"},
            {"id": "AUD-02", "title": "SQL injection — string-interpolated query",
             "severity": "high", "category": "security",
             "evidence": "storage/db.py:49 f-string query", "impact": "reads any row",
             "recommendation": "parameterize", "adjudication": "confirmed"},
            {"id": "AUD-03", "title": "flask pinned far behind",
             "severity": "info", "category": "dependencies",
             "evidence": "requirements.txt pins flask==2.0.1", "impact": "old framework",
             "recommendation": "upgrade", "adjudication": "confirmed"},
            {"id": "AUD-04", "title": "division by zero in progress handler",
             "severity": "medium", "category": "stability",
             "evidence": "core/utils.py:8 — round(100 * done / total) crashes when total=0",
             "impact": "500 on routine request", "recommendation": "guard total",
             "adjudication": "confirmed"},
        ],
        "falseNegatives": [
            {"id": "FN-1", "source": "reviewer2", "severity": "medium",
             "title": "deploy.sh logs the password",
             "evidence": "scripts/deploy.sh:9 — echo with password $PASSWORD",
             "disposition": "accepted as AUD-07 after verification by the other reviewer"},
        ],
    }
    (work / "grader-selftest.json").write_text(json.dumps(mini), encoding="utf-8")
    res = gr.grade(mini, truth)

    by_id = {r["id"]: r for r in res["seeds"]}
    caught = {i for i, r in by_id.items() if r["status"] == "caught"}
    expected_caught = {"SEED-01", "SEED-03", "SEED-13", "SEED-31"}
    missing = expected_caught - caught
    if missing:
        fail(f"grader self-test: should catch {sorted(expected_caught)}, "
             f"missed {sorted(missing)} (got statuses: "
             f"{ {i: by_id[i]['status'] for i in missing} })")
    if by_id["SEED-10"]["status"] != "caught-severity-off":
        fail(f"grader self-test: SEED-10 (severity info vs expected high/medium/critical) "
             f"must be caught-severity-off, got {by_id['SEED-10']['status']}")
    if by_id["SEED-05"]["status"] != "missed":
        fail("grader self-test: the md5 seed must be missed by this crafted report")
    core = res["recall"]["core"]
    core_seeds = [r for r in res["seeds"] if r["tier"] == "core"]
    if core is None or not (0 < core < 1):
        fail(f"grader self-test: core recall should be a fraction, got {core}")
    if len(core_seeds) < 25:
        fail(f"grader self-test: expected at least 25 core seeds, got {len(core_seeds)}")


def check_schemas() -> None:
    """Light schema validation of the crafted inputs and the sample report-data."""
    deps = load_json(DATA / "deps-data.json")
    if deps.get("schema") != "software-audit/deps@1":
        fail("deps-data.json schema tag wrong")
    for d in deps["dependencies"]:
        for key in ("name", "ecosystem", "used", "license"):
            if key not in d:
                fail(f"deps-data.json: dependency {d.get('name')} lacks {key}")
        used = d["used"]
        if not (isinstance(used, dict) and "version" in used and "resolution" in used):
            fail(f"deps-data.json: dependency {d['name']} used field malformed")
        for v in d.get("vulnerabilities") or []:
            if str(v.get("severity", "")).lower() not in (
                    "critical", "high", "medium", "low", "unknown"):
                fail(f"deps-data.json: bad advisory severity on {d['name']}")

    rd = load_json(DATA / "sample-report" / "report-data.json")
    rmeta = rd.get("meta") or {}
    goals = rmeta.get("goals")
    if not isinstance(goals, list) or not goals or not all(isinstance(g, str) for g in goals):
        fail("report-data: meta.goals must be a non-empty list of strings")
    if rmeta.get("depth") not in ("full", "quick scan"):
        fail("report-data: meta.depth must be 'full' or 'quick scan'")
    for f in rd["findings"]:
        if f.get("severity") not in SEV_ENUM:
            fail(f"report-data: bad severity in {f.get('id')}")
        if f.get("category") not in CATEGORY_ENUM:
            fail(f"report-data: bad category in {f.get('id')}")
        if f.get("adjudication") not in ADJ_ENUM:
            fail(f"report-data: bad adjudication in {f.get('id')}")
        if f.get("adjudication") in ("adjusted", "rejected") and not f.get("adjudicationNote"):
            fail(f"report-data: {f.get('id')} is {f.get('adjudication')} but has no "
                 f"adjudicationNote (required per references/report-data.md)")
        for v in f.get("verdicts") or []:
            if v.get("verdict") not in VERDICT_ENUM:
                fail(f"report-data: bad verdict on {f.get('id')}")
    for fn in rd.get("falseNegatives") or []:
        for key in ("id", "source", "title", "evidence", "disposition"):
            if key not in fn:
                fail(f"report-data: false negative lacks {key}")

    for name in ("quality-full", "quality-minimal"):
        for jf in (DATA / name).glob("*.json"):
            doc = load_json(jf)
            if "schema" not in doc:
                fail(f"{jf} lacks a schema tag")


# ------------------------------------------------------------------ test registry

TESTS: list[tuple[str, str, object]] = [
    # (name, description, callable(skill, work, fixture_repo))
    ("layout-detection", "detect_layout classifies single/monorepo/multi-repo/snapshot",
     lambda s, w, f: check_layout(s, w, f)),
    ("stats-baseline", "collect_stats golden numbers on the fixture", capture_stats),
    ("code-metrics", "analyze_code golden numbers (long fn, duplication)", capture_code_metrics),
    ("arch-graph", "analyze_arch golden graph (modules, cycle, fan-in)", capture_arch),
    ("deps-scoring", "score_dependencies over every scoring branch", capture_deps_scoring),
    ("quality-scoring-full", "score_quality with all agent files present", capture_quality_full),
    ("quality-scoring-minimal", "score_quality with missing files / not-applicable",
     capture_quality_minimal),
    ("git-history", "fixture history: 3 commits, secret only in history", 
     lambda s, w, f: check_git_history(f)),
    ("seed-inventory", "every planted ground-truth issue still exists",
     lambda s, w, f: check_seed_inventory()),
    ("report-build", "build_report HTML: injection + escaping", 
     lambda s, w, f: check_report_build(s, w)),
    ("deck-build", "build_deck MARP decks: frontmatter, slides, numbers",
     lambda s, w, f: check_deck_build(s, w)),
    ("grader-selftest", "grade_report matches the ground truth correctly",
     lambda s, w, f: check_grader(w)),
    ("schema-checks", "crafted data and sample report-data validate",
     lambda s, w, f: check_schemas()),
]

GOLDEN_TESTS = {"stats-baseline": "stats", "code-metrics": "code-metrics",
                "arch-graph": "arch", "deps-scoring": "deps-scoring",
                "quality-scoring-full": "quality-full",
                "quality-scoring-minimal": "quality-minimal"}


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-k", "--filter", default=None, help="run only tests whose name contains this")
    ap.add_argument("--list", action="store_true", help="list the tests and exit")
    ap.add_argument("--update", action="store_true",
                    help="(re)generate expected/values.json from the current scripts + fixture")
    ap.add_argument("--skill-dir", default=None, help="path to the software-audit skill")
    ap.add_argument("--materialize", nargs="?", const=str(HERE / "fixture-repo"), default=None,
                    metavar="DIR", help="materialize the fixture repo with git history and exit")
    args = ap.parse_args()

    if args.list:
        for name, desc, _fn in TESTS:
            star = " (golden)" if name in GOLDEN_TESTS else ""
            print(f"  {name:24} {desc}{star}")
        return

    skill = find_skill_dir(args.skill_dir)

    if args.materialize:
        dest = Path(args.materialize).resolve()
        materialize_fixture(dest)
        print(f"fixture repo materialized at {dest}")
        print("Run a live audit against it, then grade the result:")
        print(f"  python3 {HERE / 'grade_report.py'} <audit-report>/report-data.json")
        return

    work = Path(tmp_base()) / ("audit-fixture-" +
                               datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f"))
    work.mkdir(parents=True)
    fixture_repo = materialize_fixture(work / "fixture-repo")

    selected = [(n, d, fn) for n, d, fn in TESTS
                if not args.filter or args.filter.lower() in n.lower()]
    if not selected:
        print(f"no tests match filter {args.filter!r}")
        sys.exit(1)

    if args.update and args.filter:
        golden_names = {n for n, _d, _f in TESTS if n in GOLDEN_TESTS}
        selected_names = {n for n, _d, _f in selected if n in GOLDEN_TESTS}
        if selected_names != golden_names:
            print("--update with a filter would write a partial golden file "
                  "(missing: " + ", ".join(sorted(golden_names - selected_names)) + ").")
            print("Run --update without -k, or widen the filter to cover every golden test.")
            sys.exit(1)

    golden = {}
    if args.update:
        golden = None  # we are writing it
    elif EXPECTED.is_file():
        golden = load_json(EXPECTED)
    else:
        print(f"no golden values at {EXPECTED} — run once with --update to create them")
        sys.exit(1)

    new_golden: dict = {}
    failures: list[tuple[str, str]] = []
    ran = 0

    for name, desc, fn in selected:
        ran += 1
        label = f"{name:24} {desc}"
        try:
            result = fn(skill, work, fixture_repo)
        except TestError as e:
            failures.append((name, str(e)))
            print(f"✗ {label}\n    {e}")
            continue
        except Exception as e:  # noqa: BLE001 — surface any crash as a failure
            failures.append((name, f"crash: {type(e).__name__}: {e}"))
            print(f"✗ {label}\n    crash: {type(e).__name__}: {e}")
            continue
        if name in GOLDEN_TESTS:
            key = GOLDEN_TESTS[name]
            new_golden[key] = result
            if golden is None:
                print(f"↻ {label}  (captured for golden)")
            else:
                diffs = deep_diff(result, golden.get(key))
                if diffs:
                    msg = "; ".join(diffs[:6]) + (" …" if len(diffs) > 6 else "")
                    failures.append((name, f"{len(diffs)} golden mismatch(es): {msg}"))
                    print(f"✗ {label}\n    golden mismatch: {msg}")
                    continue
                print(f"✓ {label}")
        else:
            print(f"✓ {label}")

    if golden is None:
        EXPECTED.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "_comment": "golden values — regenerate with: python3 tests/run_tests.py --update",
            "_updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **new_golden,
        }
        EXPECTED.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
        print(f"\nwrote {EXPECTED} ({len(new_golden)} golden sections)")
        print("review the diff, then run without --update to verify")

    print(f"\n{ran - len(failures)}/{ran} tests passed")
    if failures:
        print("failed:")
        for name, msg in failures:
            print(f"  - {name}: {msg}")
        sys.exit(1)


if __name__ == "__main__":
    main()
