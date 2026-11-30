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
                 "performance", "accessibility", "compliance", "observability",
                 "ai-readiness", "other"]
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


def run_code(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    """Like run(), but tolerates a non-zero exit — returns (code, combined output)."""
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()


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


def check_pin_revision(skill: Path, work: Path, fixture_repo: Path) -> None:
    """pin_revision.py: git pin, --check change detection, tree fingerprint mode."""
    pin_script = skill / "scripts" / "pin_revision.py"

    # git pin on the clean materialized fixture
    rev = work / "revision.json"
    run_skill_script(skill, "pin_revision.py", str(fixture_repo), "--out", str(rev))
    doc = load_json(rev)
    if doc.get("schema") != "software-audit/revision@1":
        fail(f"revision.json schema tag wrong: {doc.get('schema')}")
    pin = doc.get("pin") or {}
    if pin.get("kind") != "git":
        fail(f"materialized fixture must pin as git, got {pin.get('kind')}")
    g = pin.get("git") or {}
    if not g.get("commit") or g.get("branch") != "main" or g.get("dirtyFileCount") != 0:
        fail(f"git pin fields wrong: {g}")
    if g.get("dirtyFiles"):
        fail(f"clean fixture pinned with dirty files: {g['dirtyFiles']}")
    if g.get("targetPrefix") != "":
        fail(f"repo-root target should have empty prefix, got {g.get('targetPrefix')!r}")

    # unchanged → exit 0
    code, out = run_code([sys.executable, str(pin_script), str(fixture_repo), "--check", str(rev)])
    if code != 0 or "unchanged" not in out:
        fail(f"--check on an unchanged target must exit 0 and say unchanged, got ({code}) {out[:200]}")

    # dirty a file → exit 1
    probe = fixture_repo / "web" / "app.py"
    original = probe.read_text(encoding="utf-8")
    probe.write_text(original + "\n# resume probe\n", encoding="utf-8")
    try:
        code, out = run_code([sys.executable, str(pin_script), str(fixture_repo), "--check", str(rev)])
        if code != 1 or "CHANGED" not in out:
            fail(f"--check on a dirty target must exit 1 and say CHANGED, got ({code}) {out[:200]}")
    finally:
        probe.write_text(original, encoding="utf-8")

    # tree fingerprint mode: a snapshot copy outside any git repo
    snap = work / "tree-snapshot"
    shutil.copytree(FIXTURE, snap)
    tree_rev = work / "tree-revision.json"
    run_skill_script(skill, "pin_revision.py", str(snap), "--out", str(tree_rev))
    doc = load_json(tree_rev)
    pin = doc.get("pin") or {}
    if pin.get("kind") != "tree" or not (pin.get("tree") or {}).get("fingerprint"):
        fail(f"snapshot outside git must pin as tree with a fingerprint, got {pin}")
    t = pin.get("tree") or {}
    if len(t.get("fingerprint", "")) != 64 or t.get("fileCount", 0) < 5:
        fail(f"fingerprint shape wrong: {t}")
    code, out = run_code([sys.executable, str(pin_script), str(snap), "--check", str(tree_rev)])
    if code != 0:
        fail(f"unchanged snapshot must --check exit 0, got ({code}) {out[:200]}")
    (snap / "extra-note.md").write_text("# a new file changes the fingerprint\n", encoding="utf-8")
    code, out = run_code([sys.executable, str(pin_script), str(snap), "--check", str(tree_rev)])
    if code != 1:
        fail(f"changed snapshot must --check exit 1, got ({code}) {out[:200]}")


def check_audit_state(skill: Path, work: Path, fixture_repo: Path) -> None:
    """audit_state.py: fresh / interrupted / complete / corrupt + resume plan."""
    state_script = skill / "scripts" / "audit_state.py"

    def state_json(audit_dir: Path, target: str | None = None) -> dict:
        cmd = [sys.executable, str(state_script), str(audit_dir), "--json"]
        if target:
            cmd += ["--target", target]
        return json.loads(run(cmd))

    # fresh: nothing there
    st = state_json(work / "state-empty")
    if st.get("lifecycle") != "fresh":
        fail(f"empty dir must classify as fresh, got {st.get('lifecycle')}")
    if st.get("resumePlan") is not None:
        fail("fresh dir must not produce a resume plan")

    # complete: REPORT.md + valid report-data.json + the consistency gate passed
    complete = work / "state-complete"
    complete.mkdir()
    shutil.copy(DATA / "sample-report" / "report-data.json", complete / "report-data.json")
    (complete / "REPORT.md").write_text("# Report\n\nsample\n", encoding="utf-8")
    (complete / "report-consistency.json").write_text(
        '{"schema": "software-audit/report-consistency@1", "ok": true}', encoding="utf-8")
    st = state_json(complete)
    if st.get("lifecycle") != "complete":
        fail(f"report-data.json + REPORT.md + report-consistency.json must classify as "
             f"complete, got {st.get('lifecycle')}")
    if not any("re-audit" in n for n in st.get("notes", [])):
        fail(f"a complete run must be told the re-audit/delta/fresh options, got {st.get('notes')}")
    if st.get("resumePlan") is not None:
        fail("a complete run must not get a resume plan")

    # report written but the check_report gate never ran → interrupted, phase 5 re-runs
    ungated = work / "state-ungated"
    ungated.mkdir()
    shutil.copy(DATA / "sample-report" / "report-data.json", ungated / "report-data.json")
    (ungated / "REPORT.md").write_text("# Report\n\nsample\n", encoding="utf-8")
    st = state_json(ungated)
    if st.get("lifecycle") != "interrupted":
        fail("a report whose consistency gate never ran is NOT a complete run — the "
             "audit is not finished until check_report.py has passed")
    if st["phases"]["5"]["status"] != "partial" or \
            st["phases"]["5"]["artifacts"].get("report-consistency.json") != "missing":
        fail(f"phase 5 must show the missing gate artifact, got {st['phases']['5']}")
    if "5" not in ((st.get("resumePlan") or {}).get("rerunPhases") or []):
        fail(f"the resume plan must re-run phase 5 (the gate), got {st.get('resumePlan')}")

    # interrupted: phases 0-1 complete, two of three planned agents missing,
    # one agent corrupt, target moved since the recorded revision
    part = work / "state-partial"
    (part / "evidence").mkdir(parents=True)
    (part / "audit-context.md").write_text("# Audit context\n", encoding="utf-8")
    (part / "layout.json").write_text('{"schema":"software-audit/layout@1","layout":"single-repo"}', encoding="utf-8")
    (part / "plan.json").write_text(json.dumps({
        "schema": "software-audit/plan@1", "lifecycle": "fresh", "mode": "sandbox",
        "depth": "full",
        "agents": ["security-auditor", "dependency-auditor", "code-quality-auditor"],
    }), encoding="utf-8")
    (part / "revision.json").write_text(json.dumps({
        "schema": "software-audit/revision@1", "target": str(fixture_repo),
        "pin": {"kind": "git", "git": {"commit": "dead0000", "short": "dead000",
                                       "branch": "main", "dirtyFileCount": 0,
                                       "dirtyFiles": []}, "tree": None},
    }), encoding="utf-8")
    (part / "recon.md").write_text("# recon\n", encoding="utf-8")
    (part / "stats.json").write_text('{"schema":"software-audit/stats@1"}', encoding="utf-8")
    (part / "security-data.json").write_text('{"schema":"software-audit/security@1"}', encoding="utf-8")
    (part / "quality-data.json").write_text("{ not json", encoding="utf-8")  # corrupt

    st = state_json(part, target=str(fixture_repo))
    if st.get("lifecycle") != "interrupted":
        fail(f"partial dir must classify as interrupted, got {st.get('lifecycle')}")
    if st["phases"]["0"]["status"] != "complete" or st["phases"]["1"]["status"] != "complete":
        fail(f"phases 0/1 should be complete, got {st['phases']}")
    if st["phases"]["2"]["status"] != "partial":
        fail(f"phase 2 should be partial, got {st['phases']['2']}")
    agents = st.get("agents") or {}
    if agents.get("security-auditor", {}).get("done") is not True:
        fail(f"security-auditor with output present must be done, got {agents}")
    if agents.get("dependency-auditor", {}).get("done") is not False:
        fail(f"dependency-auditor without output must be missing, got {agents}")
    plan = st.get("resumePlan") or {}
    if sorted(plan.get("rerunAgents") or []) != ["code-quality-auditor", "dependency-auditor"]:
        fail(f"resume plan must re-run the missing agents, got {plan.get('rerunAgents')}")
    if [p for p in plan.get("rerunPhases") or []] != ["2", "3", "4", "5"]:
        fail(f"dirty propagation must re-run phases 3-5 after a partial phase 2, got {plan.get('rerunPhases')}")
    if st.get("target", {}).get("changed") is not True:
        fail(f"fake recorded pin must report the target as changed, got {st.get('target')}")
    if not any("corrupt" in n for n in st.get("notes", [])):
        fail(f"corrupt quality-data.json must be flagged for rename+re-run, got {st.get('notes')}")

    # recorded failures surface
    (part / "failures.json").write_text(json.dumps({
        "schema": "software-audit/failures@1",
        "failures": [{"phase": "2", "agent": "crash-hunter", "attempt": 1,
                      "error": "timeout", "recorded": "2026-11-29T10:00:00+00:00"}],
    }), encoding="utf-8")
    st = state_json(part)
    if not st.get("failures"):
        fail("failures.json entries must surface in the state report")
    if not any("crash-hunter" in n for n in st.get("notes", [])):
        fail(f"recorded agent failures must be summarized in the notes, got {st.get('notes')}")


def check_collect_changes(skill: Path, work: Path, _fixture_repo: Path) -> None:
    """collect_changes.py: statuses, aggregation, impact scope, seams."""
    repo = materialize_fixture(work / "changes-repo")
    base = run(["git", "-C", str(repo), "rev-parse", "HEAD"]).strip()

    git = ["git", "-C", str(repo), "-c", "user.name=Fixture Developer",
           "-c", "user.email=dev@example.invalid", "-c", "commit.gpgsign=false"]
    # two commits: modify db.py + add newmod.py, then rename utils.py → util.py
    (repo / "storage" / "db.py").write_text(
        (repo / "storage" / "db.py").read_text(encoding="utf-8") + "\n# modified\n", encoding="utf-8")
    (repo / "core" / "newmod.py").write_text("print('new')\n", encoding="utf-8")
    run(git + ["add", "-A"])
    run(git + ["commit", "-m", "modify db + add newmod"])
    run(git + ["mv", "core/utils.py", "core/util.py"])
    run(git + ["commit", "-m", "rename utils"])

    arch_out = work / "arch.json"
    run_skill_script(skill, "analyze_arch.py", str(repo), "--out", str(arch_out))
    arch = load_json(arch_out)
    if not arch.get("edgeList"):
        fail("analyze_arch.py must now emit its edgeList (feeds the delta impact scope)")

    out = work / "changed.json"
    run_skill_script(skill, "collect_changes.py", str(repo), "--base", base,
                     "--out", str(out), "--impact", str(arch_out))
    doc = load_json(out)
    if doc.get("schema") != "software-audit/changes@1":
        fail(f"changed-files.json schema tag wrong: {doc.get('schema')}")
    if doc["base"]["commit"] != base:
        fail(f"base commit not recorded verbatim: {doc['base']}")
    if doc.get("commits") != 2:
        fail(f"expected 2 commits over the range, got {doc.get('commits')}")
    by_path = {f["path"]: f for f in doc["files"]}
    if sorted(by_path) != ["core/newmod.py", "core/util.py", "storage/db.py"]:
        fail(f"changed set wrong: {sorted(by_path)}")
    if by_path["core/newmod.py"]["status"] != "added":
        fail(f"newmod must be added, got {by_path['core/newmod.py']}")
    if by_path["storage/db.py"]["status"] != "modified":
        fail(f"db.py must be modified, got {by_path['storage/db.py']}")
    if by_path["core/util.py"]["status"] != "renamed" or by_path["core/util.py"].get("oldPath") != "core/utils.py":
        fail(f"rename must carry the old path, got {by_path['core/util.py']}")
    if doc["byStatus"].get("renamed") != 1 or doc["byStatus"].get("added") != 1 or doc["byStatus"].get("modified") != 1:
        fail(f"byStatus wrong: {doc['byStatus']}")
    if doc["byModule"].get("core") != 2 or doc["byModule"].get("storage") != 1:
        fail(f"byModule wrong: {doc['byModule']}")
    impact = doc.get("impact") or {}
    mods = impact.get("modules") or {}
    if list(mods) != ["web"]:
        fail(f"impact scope = direct unchanged importers of changed modules, got {mods}")
    if not any("core/utils" in f or f == "web/api.py" for f in mods.get("web", [])):
        fail(f"web impact files must list the module's files, got {mods.get('web')}")
    if sorted(impact.get("seams") or []) != ["core → storage", "storage → core"]:
        fail(f"seams = changed modules importing each other, got {impact.get('seams')}")

    # base that does not resolve → loud failure, no output file
    bad = work / "changed-bad.json"
    code, out_err = run_code([sys.executable, str(skill / "scripts" / "collect_changes.py"),
                              str(repo), "--base", "no-such-ref", "--out", str(bad)])
    if code == 0 or bad.exists():
        fail("an unresolvable base must fail loudly and write nothing")


def check_verdict_coverage(skill: Path, work: Path, _fixture_repo: Path) -> None:
    """check_verdicts.py: dual-review coverage is machine-checked, and precisely."""
    script = skill / "scripts" / "check_verdicts.py"

    def run_cv(audit_dir: Path) -> tuple[int, str]:
        return run_code([sys.executable, str(script), str(audit_dir)])

    # full coverage → exit 0, ok=true, FN blocks counted
    good = work / "vc-good"
    good.mkdir(parents=True)
    (good / "findings-draft.md").write_text(
        "# Findings register\n\n## AUD-01 — first\n- **Severity**: high\n\n"
        "## AUD-02 — second\n- **Severity**: medium\n", encoding="utf-8")
    for rev in ("reviewer1", "reviewer2"):
        (good / f"verdicts-{rev}.md").write_text(
            "### AUD-01 — confirmed\n- **Verdict**: confirmed\n\n"
            "### AUD-02 — disputed\n- **Verdict**: disputed\n\n"
            "## False negatives found\n\n### FN-1: a miss\n- **Evidence**: somewhere\n\n"
            "## Fix verification\n\n"
            "### AUD-01 — fix-status challenge (previous report's id, must be excluded)\n"
            "- **Verdict**: disputed\n",
            encoding="utf-8")
    code, out = run_cv(good)
    cov = load_json(good / "verdict-coverage.json")
    if code != 0 or not cov["ok"]:
        fail(f"full coverage must exit 0 with ok=true, got ({code}) {out[:200]}")
    if cov["register"]["findings"] != 2 or cov["register"]["ids"] != ["AUD-01", "AUD-02"]:
        fail(f"register parsing wrong: {cov['register']}")
    if any(r["falseNegatives"] != 1 or r["missing"] or r["orphans"]
           or r["duplicates"] or r["malformed"] for r in cov["reviewers"]):
        fail(f"clean verdict files must show full coverage — and a re-audit 'Fix "
             f"verification' section (previous-report ids) must be excluded, got "
             f"{cov['reviewers']}")
    if cov["schema"] != "software-audit/verdict-coverage@1":
        fail(f"verdict-coverage schema tag wrong: {cov['schema']}")

    # gaps → exit 1: missing, orphan, duplicate, malformed — each named
    bad = work / "vc-bad"
    bad.mkdir(parents=True)
    (bad / "findings-draft.md").write_text(
        "# Findings register\n\n## AUD-01 — first\n\n## AUD-02 — second\n\n"
        "## AUD-03 — third\n", encoding="utf-8")
    (bad / "verdicts-reviewer1.md").write_text(
        "### AUD-01 — confirmed\n- **Verdict**: confirmed\n\n"
        "### AUD-02 — adjusted\n- **Verdict**: adjusted\n\n"
        "### AUD-99 — stale\n- **Verdict**: confirmed\n", encoding="utf-8")
    (bad / "verdicts-reviewer2.md").write_text(
        "### AUD-01 — confirmed\n- **Verdict**: confirmed\n\n"
        "### AUD-02 — first block\n- **Verdict**: confirmed\n\n"
        "### AUD-02 — second block\n- **Verdict**: confirmed\n\n"
        "### AUD-03 — malformed\n(no verdict line here)\n", encoding="utf-8")
    code, out = run_cv(bad)
    cov = load_json(bad / "verdict-coverage.json")
    if code != 1 or cov["ok"]:
        fail(f"coverage gaps must exit 1 with ok=false, got ({code}) {out[:200]}")
    r1 = next(r for r in cov["reviewers"] if r["reviewer"] == "reviewer1")
    r2 = next(r for r in cov["reviewers"] if r["reviewer"] == "reviewer2")
    if r1["missing"] != ["AUD-03"]:
        fail(f"reviewer1 must be missing exactly AUD-03, got {r1['missing']}")
    if r1["orphans"] != ["AUD-99"]:
        fail(f"reviewer1's stale AUD-99 must be an orphan, got {r1['orphans']}")
    if r2["duplicates"] != ["AUD-02"]:
        fail(f"reviewer2's double block must flag AUD-02, got {r2['duplicates']}")
    if r2["malformed"] != ["AUD-03"]:
        fail(f"reviewer2's block without a Verdict line must be malformed, got {r2['malformed']}")
    if not any("send these finding ids back" in n for n in cov["notes"]):
        fail(f"the missing-coverage note must say to route ids back, got {cov['notes']}")

    # a verdict file that does not exist → every finding missing, loud
    part = work / "vc-partial"
    part.mkdir(parents=True)
    (part / "findings-draft.md").write_text(
        "# Findings register\n\n## AUD-01 — only\n", encoding="utf-8")
    (part / "verdicts-reviewer1.md").write_text(
        "### AUD-01 — confirmed\n- **Verdict**: confirmed\n", encoding="utf-8")
    code, out = run_cv(part)
    cov = load_json(part / "verdict-coverage.json")
    if code != 1 or cov["ok"]:
        fail(f"a missing reviewer file must fail the check, got ({code}) {out[:200]}")
    r2 = next(r for r in cov["reviewers"] if r["reviewer"] == "reviewer2")
    if r2["present"] or r2["missing"] != ["AUD-01"]:
        fail(f"the absent reviewer must show every finding missing, got {r2}")

    # empty register + FN-only verdicts → trivially complete
    empty = work / "vc-empty"
    empty.mkdir(parents=True)
    (empty / "findings-draft.md").write_text(
        "# Findings register\n\nNothing survived synthesis.\n", encoding="utf-8")
    for rev in ("reviewer1", "reviewer2"):
        (empty / f"verdicts-{rev}.md").write_text(
            "## False negatives found\n\n### FN-1: thing\n- **Evidence**: e\n",
            encoding="utf-8")
    code, out = run_cv(empty)
    if code != 0:
        fail(f"empty register with FN-only verdicts must pass, got ({code}) {out[:200]}")

    # no register at all → loud failure, nothing written
    noreg = work / "vc-noreg"
    noreg.mkdir(parents=True)
    code, out = run_cv(noreg)
    if code == 0 or (noreg / "verdict-coverage.json").exists():
        fail("a missing findings-draft.md must fail loudly and write nothing")


def check_osv_advisories(skill: Path, work: Path, _fixture_repo: Path) -> None:
    """check_advisories.py: offline replay — range checks, severity mapping, skips."""
    out = work / "osv-data.json"
    run_skill_script(skill, "check_advisories.py", str(DATA / "osv-deps-input.json"),
                     "--out", str(out), "--replay", str(DATA / "osv-replay.json"))
    d = load_json(out)
    if d["schema"] != "software-audit/osv-data@1":
        fail(f"osv-data schema tag wrong: {d['schema']}")
    if d["vulnCheck"] != "checked" or d["mode"] != "replay":
        fail(f"replay run must record checked/replay, got {d['vulnCheck']}/{d['mode']}")
    if d["queried"] != 3:
        fail(f"3 resolved versions are queryable (pip, pip, npm), got {d['queried']}")
    if d["skippedUnresolved"] != 1 or d["skippedEcosystem"] != 1:
        fail(f"manifest-range and unknown-ecosystem skips wrong: "
             f"{d['skippedUnresolved']}/{d['skippedEcosystem']}")
    by = {r["name"]: r for r in d["results"]}

    fl = by["flask"]
    adv = {a["id"]: a for a in fl["advisories"]}
    if set(adv) != {"VULN-A-inrange", "VULN-C-cvss"}:
        fail(f"flask advisories wrong: {sorted(adv)}")
    if adv["VULN-A-inrange"]["fixedIn"] != "2.2.5" or adv["VULN-A-inrange"]["severity"] != "high":
        fail(f"in-range advisory must carry fixedIn 2.2.5 + high, got {adv['VULN-A-inrange']}")
    if adv["VULN-C-cvss"]["severity"] != "critical":
        fail(f"CVSS 9.8 vector with no database_specific must map to critical, "
             f"got {adv['VULN-C-cvss']['severity']}")
    if fl["notInRange"] != ["VULN-B-notrange"]:
        fail(f"an advisory introduced only in 3.0.0 must not affect 2.0.1 "
             f"(name-matching is not range-checking), got {fl['notInRange']}")

    rq = by["requests"]
    adv = {a["id"]: a for a in rq["advisories"]}
    if set(adv) != {"VULN-D-lastaffected", "VULN-E-chain", "VULN-F-unknownrange",
                    "VULN-H-versionslist"}:
        fail(f"requests advisories wrong: {sorted(adv)}")
    if adv["VULN-D-lastaffected"]["fixedIn"] is not None:
        fail("last_affected is an inclusive bound, not a fix — fixedIn must be null")
    if adv["VULN-E-chain"]["fixedIn"] != "2.26.0":
        fail(f"the re-entering window (fixed 2.20.1, back in 2.25.0, fixed 2.26.0) "
             f"must yield fixedIn 2.26.0, got {adv['VULN-E-chain']['fixedIn']}")
    if adv["VULN-F-unknownrange"]["rangeCheck"] != "unknown-range":
        fail("an undecidable range must surface as unknown-range, never silently dropped")
    if adv["VULN-H-versionslist"]["severity"] != "high":
        fail("explicit affected-versions list must decide membership")

    st = by["some-tool"]
    if [(a["id"], a["fixedIn"]) for a in st["advisories"]] != [("VULN-G-gitrange", "1.5.0")]:
        fail(f"a GIT range must be skipped and the ECOSYSTEM range must decide, "
             f"got {st['advisories']}")
    if not str(by["weird-pkg"].get("skipped") or "").startswith("ecosystem"):
        fail(f"an unqueryable ecosystem must be skipped with a reason, got {by['weird-pkg']}")
    if not str(by["range-only"].get("skipped") or "").startswith("unresolved"):
        fail(f"an unresolved manifest range must be skipped with a reason, got {by['range-only']}")
    if d["advisoryCount"] != 7:
        fail(f"expected 7 in-range/unknown advisories total, got {d['advisoryCount']}")

    # unreachable network → vulnCheck unavailable, still exit 0 (the honest path)
    unreachable = work / "osv-unavailable.json"
    code, out = run_code([sys.executable, str(skill / "scripts" / "check_advisories.py"),
                          str(DATA / "osv-deps-input.json"), "--out", str(unreachable),
                          "--endpoint", "https://invalid.example.invalid/v1",
                          "--timeout", "5"])
    if code != 0 or not unreachable.is_file():
        fail(f"a network-down lookup must still write osv-data.json and exit 0, "
             f"got ({code}) {out[:200]}")
    d = load_json(unreachable)
    if d["vulnCheck"] != "unavailable" or not d["notes"]:
        fail(f"the unavailable path must record vulnCheck unavailable + the fallback note, "
             f"got {d['vulnCheck']} / {d['notes']}")


def check_report_consistency(skill: Path, work: Path, _fixture_repo: Path) -> None:
    """check_report.py: the phase-5 transcription gate, failure by failure."""
    script = skill / "scripts" / "check_report.py"

    def build_dir(name: str, severities=("critical", "high")) -> Path:
        d = work / name
        d.mkdir(parents=True)
        (d / "findings-draft.md").write_text(
            "# Findings register\n\n"
            f"## AUD-01 — first\n- **Severity**: {severities[0]}\n- **Category**: secrets\n\n"
            f"## AUD-02 — second\n- **Severity**: {severities[1]}\n- **Category**: security\n",
            encoding="utf-8")
        for rev in ("reviewer1", "reviewer2"):
            (d / f"verdicts-{rev}.md").write_text(
                "### AUD-01 — confirmed\n- **Verdict**: confirmed\n\n"
                "### AUD-02 — adjusted\n- **Verdict**: adjusted\n", encoding="utf-8")
        return d

    def report_for(d: Path, mutate=None, meta=None) -> dict:
        doc = {
            "meta": {"target": "fixture", "started": "2026-11-29T09:00:00+00:00",
                     "lifecycle": "fresh"},
            "summary": {"overallRisk": "critical", "headline": "h", "topFixes": ["a"]},
            "findings": [
                {"id": "AUD-01", "title": "t", "severity": "critical", "category": "secrets",
                 "confidence": "high", "evidence": "core/config.py:6", "impact": "i",
                 "recommendation": "r",
                 "verdicts": [{"reviewer": "reviewer1", "verdict": "confirmed"},
                              {"reviewer": "reviewer2", "verdict": "confirmed"}],
                 "adjudication": "confirmed"},
                {"id": "AUD-02", "title": "t2", "severity": "high", "category": "security",
                 "confidence": "high", "evidence": "storage/db.py:52", "impact": "i",
                 "recommendation": "r",
                 "verdicts": [{"reviewer": "reviewer1", "verdict": "adjusted"},
                              {"reviewer": "reviewer2", "verdict": "adjusted"}],
                 "adjudication": "adjusted", "adjudicationNote": "severity rechecked"},
            ],
            "scores": {"dimensions": {"security": {"score": 3.0},
                                       "test-coverage": {"score": 5.5}},
                       "overall": {"score": 4.2, "label": "poor"}},
            "notEvaluated": [{"check": "runtime behavior", "reason": "static mode"}],
        }
        doc["meta"].update(meta or {})
        if mutate:
            mutate(doc)
        (d / "report-data.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
        return doc

    def run_cr(d: Path):
        return run_code([sys.executable, str(script), str(d)])

    def expect_problem(name: str, mutate, kind: str, meta=None, after=None) -> None:
        d = build_dir(f"rc-{name}")
        report_for(d, mutate, meta)
        if after:
            after(d)
        code, out = run_cr(d)
        doc = load_json(d / "report-consistency.json")
        if code != 1 or doc["ok"]:
            fail(f"{name}: must exit 1 with ok=false, got ({code}) {out[:300]}")
        if not any(p["kind"] == kind for p in doc["problems"]):
            fail(f"{name}: expected problem {kind!r}, got "
                 f"{[p['kind'] for p in doc['problems']]}")
        if not (d / "report-consistency.json").is_file():
            fail(f"{name}: the coverage file is part of the audit trail")

    # clean → exit 0, derived risk matches
    good = build_dir("rc-good")
    report_for(good)
    code, out = run_cr(good)
    if code != 0:
        fail(f"a consistent report must exit 0, got ({code}) {out[:300]}")
    cov = load_json(good / "report-consistency.json")
    if cov["schema"] != "software-audit/report-consistency@1" or not cov["ok"]:
        fail(f"clean run must produce ok=true with the right schema, got {cov.get('schema')}/{cov['ok']}")
    if cov["counts"]["derivedRisk"] != "critical" or cov["counts"]["kept"] != 2:
        fail(f"derived risk must follow the kept findings, got {cov['counts']}")

    # info-only kept findings → risk clean (info never raises the level)
    info = build_dir("rc-info", severities=("info", "info"))
    report_for(info, meta=None, mutate=None)
    doc = json.loads((info / "report-data.json").read_text(encoding="utf-8"))
    for f in doc["findings"]:
        f["severity"] = "info"
    doc["summary"]["overallRisk"] = "clean"
    doc["scores"] = {"dimensions": {}, "overall": {"score": None, "label": "not evaluated"}}
    doc["scores"] = {}  # no scores at all is fine
    (info / "report-data.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    code, out = run_cr(info)
    if code != 0:
        fail(f"info-only kept findings derive risk=clean and must pass, got ({code}) {out[:300]}")

    # the failures, each named and blocking
    expect_problem("missing", lambda d: d["findings"].__delitem__(1), "missing-finding")
    expect_problem("orphan", lambda d: d["findings"].append(
        {"id": "AUD-99", "title": "ghost", "severity": "low", "category": "other",
         "confidence": "low", "evidence": "e", "impact": "i", "recommendation": "r",
         "verdicts": [], "adjudication": "confirmed"}), "orphan-finding")
    expect_problem("severity", lambda d: d["findings"][0].update(severity="high"),
                   "severity-mismatch")
    expect_problem("verdict", lambda d: d["findings"][0]["verdicts"][1].update(verdict="disputed"),
                   "verdict-mismatch")
    expect_problem("no-verdict", lambda d: d["findings"][1]["verdicts"].pop(), "missing-verdict")
    expect_problem("no-note", lambda d: d["findings"][1].pop("adjudicationNote"),
                   "adjudication-note")
    expect_problem("risk", lambda d: d["summary"].update(overallRisk="low"), "risk-mismatch")
    expect_problem("scores", lambda d: d["scores"]["overall"].update(score=9.9, label="good"),
                   "scores-mismatch")

    # re-audit: fix table must account for every kept previous finding
    prev = work / "prev-report-data.json"
    prev.write_text(json.dumps({
        "meta": {"target": "fixture"},
        "findings": [
            {"id": "AUD-01", "severity": "critical", "adjudication": "confirmed"},
            {"id": "AUD-02", "severity": "high", "adjudication": "confirmed"},
            {"id": "AUD-03", "severity": "low", "adjudication": "rejected"}],
        "scores": {"dimensions": {"security": {"score": 3.0}}},
    }), encoding="utf-8")

    def add_reaudit(doc):
        doc["reaudit"] = {
            "previous": {"report": "prev-report-data.json",
                         "completed": "2026-11-20T08:00:00+00:00",
                         "overallRisk": "critical", "resumed": False},
            "summary": {"fixed": 1, "partiallyFixed": 0, "notFixed": 0,
                        "regressed": 0, "obsolete": 0},
            "fixStatuses": [
                {"previousId": "AUD-01", "title": "x", "severity": "critical",
                 "status": "fixed", "evidence": "core/config.py:6 — removed",
                 "currentId": None}],
            "scoreTrend": [{"dimension": "security", "previous": 5.0, "current": 3.0}],
        }
    expect_problem("reaudit", add_reaudit, "reaudit-summary", meta={"lifecycle": "re-audit"})

    # delta: numbers copied verbatim from changed-files.json
    def add_delta(doc):
        doc["delta"] = {"base": "abc1234", "baseCommit": "abc1234", "commits": 12,
                        "filesChanged": 19, "byStatus": {"added": 3}, "topDirs": [],
                        "impactModules": [], "seams": [], "scopeNote": "n"}

    def write_changed(d: Path):
        (d / "changed-files.json").write_text(json.dumps(
            {"base": {"commit": "abc1234"}, "commits": 12,
             "files": list(range(18)), "byStatus": {"added": 3}}), encoding="utf-8")
    expect_problem("delta", add_delta, "delta-scope", meta={"lifecycle": "delta"},
                   after=write_changed)

    # no register → loud failure, nothing written
    noreg = work / "rc-noreg"
    noreg.mkdir(parents=True)
    code, out = run_code([sys.executable, str(script), str(noreg)])
    if code == 0:
        fail("a missing register must fail loudly — check_report verifies against it")


def check_secrets_sweep(skill: Path, work: Path, fixture_repo: Path) -> None:
    """check_secrets.py: candidates (tree + history), allowlist, redaction."""
    out = work / "secrets-data.json"
    run_skill_script(skill, "check_secrets.py", str(fixture_repo), "--out", str(out))
    d = load_json(out)
    if d["schema"] != "software-audit/secrets-data@1":
        fail(f"secrets-data schema tag wrong: {d['schema']}")
    if not d["history"]["historyChecked"] or d["history"]["commits"] != 3:
        fail(f"the fixture's 3-commit history must be swept, got {d['history']}")
    cands = {(c["rule"], c["path"], c["line"], c["inHistory"]) for c in d["candidates"]}
    # planted credentials: working tree …
    if ("generic-credential", "core/config.py", 6, False) not in cands:
        fail(f"SECRET_KEY at core/config.py:6 must be a working-tree candidate, got {sorted(cands)}")
    if ("generic-credential", "core/config.py", 7, False) not in cands:
        fail("ADMIN_TOKEN at core/config.py:7 must be a working-tree candidate")
    # … and the same lines, as *added* by the initial commit
    if ("generic-credential", "core/config.py", 6, True) not in cands:
        fail("the initial commit added the same credentials — they must also be history hits")
    if not all(c["commit"] for c in d["candidates"] if c["inHistory"]):
        fail("history hits must carry their commit")
    # redaction discipline: prefix ≤ 4 chars + ellipsis, full values never in the output
    if any(len(c["redactedPrefix"]) > 5 for c in d["candidates"] + d["allowlisted"]):
        fail("redacted prefixes are the first 4 chars max — a longer prefix leaks the value")
    raw = out.read_text(encoding="utf-8")
    for full in ("0f8b7c4d2a9e6f1b3c5d7e9f1a3b5c7d", "adm-token-4f7b2c",
                 "wJalrXUtnFEMI", "AKIAIOSFODNN7EXAMPLE"):
        if full in raw:
            fail(f"the full value {full!r} leaked into the audit trail — redaction is the point")
    # allowlisted: the documented AWS example pair, in history only (removed in commit 3)
    al = {(a["rule"], a["path"], a["line"], a["inHistory"], a["reason"])
          for a in d["allowlisted"]}
    if ("aws-access-key", "config/staging.cfg", 3, True, "documented example key") not in al:
        fail(f"the staged AWS example key must be allowlisted with its reason, got {sorted(al)}")
    if ("aws-secret-key", "config/staging.cfg", 4, True, "documented example key") not in al:
        fail("the staged AWS example secret must be allowlisted with its reason")
    if any(a["path"] == "config/staging.cfg" and not a["inHistory"] for a in d["allowlisted"]):
        fail("staging.cfg is history-only (removed in commit 3) — no working-tree row expected")
    # false-positive discipline: request-derived tokens are not literals
    if any(c["path"] == "web/api.py" for c in d["candidates"]):
        fail("token = request.headers.get(...) is a reference, not a hardcoded credential")
    # --no-history: no history rows at all, and the skip is on the record
    out2 = work / "secrets-nohistory.json"
    run_skill_script(skill, "check_secrets.py", str(fixture_repo), "--out", str(out2),
                     "--no-history")
    d2 = load_json(out2)
    if any(c["inHistory"] for c in d2["candidates"] + d2["allowlisted"]):
        fail("--no-history must leave history unswept")
    if not any("history not swept" in n for n in d2["notes"]):
        fail("a skipped history pass must be noted, never silently clean")


def check_sast_sweep(skill: Path, work: Path, fixture_repo: Path) -> None:
    """check_sast.py: the curated rule table over the fixture, exactly."""
    out = work / "sast-data.json"
    run_skill_script(skill, "check_sast.py", str(fixture_repo), "--out", str(out))
    d = load_json(out)
    if d["schema"] != "software-audit/sast-data@1":
        fail(f"sast-data schema tag wrong: {d['schema']}")
    got = {(c["rule"], c["location"]) for c in d["candidates"]}
    expected = {
        ("PY-001", "core/loader.py:8"), ("PY-001", "core/loader.py:13"),
        ("PY-005", "core/auth.py:11"), ("GF-003", "core/auth.py:20"),
        ("PY-007", "storage/db.py:52"), ("PY-007", "web/admin.py:89"),
        ("PY-007", "web/admin.py:94"), ("PY-007", "web/api.py:61"),
        ("PY-007", "core/audit.py:8"),
        ("PY-006", "web/api.py:80"),
        ("PY-009", "core/config.py:8"), ("PY-009", "web/app.py:25"),
        ("GF-002", "web/app.py:25"), ("GF-004", "scripts/deploy.sh:8"),
    }
    if got != expected:
        fail(f"sast sweep drifted — extra: {sorted(got - expected)}, "
             f"missing: {sorted(expected - got)}")
    if d["ruleCounts"]["PY-007"] != 5 or d["candidateCount"] != len(expected):
        fail(f"rule counts wrong: {d['ruleCounts']} / {d['candidateCount']}")
    if not all(re.match(r"CWE-\d+$", c["cwe"]) and c["snippet"] and c["why"]
               for c in d["candidates"]):
        fail("every candidate needs a CWE id, a snippet, and a why")
    # constant SQL must not be flagged (no interpolation on the line)
    if any(c["path"] == "web/admin.py" and c["line"] == 29 for c in d["candidates"]):
        fail("a constant SQL string is not an injection candidate — the rule table "
             "must stay high-signal")


def check_registry_lookup(skill: Path, work: Path, _fixture_repo: Path) -> None:
    """check_registry.py: replay — agreements, range resolution, unavailable path."""
    out = work / "registry-data.json"
    run_skill_script(skill, "check_registry.py", str(DATA / "registry-deps-input.json"),
                     "--out", str(out), "--replay", str(DATA / "registry-replay.json"))
    d = load_json(out)
    if d["schema"] != "software-audit/registry-data@1":
        fail(f"registry-data schema tag wrong: {d['schema']}")
    if d["registryCheck"] != "checked" or d["mode"] != "replay":
        fail(f"replay run must record checked/replay, got {d['registryCheck']}/{d['mode']}")
    r = {x["name"]: x for x in d["results"]}
    # disagreement: the agent's stale `latest` vs the registry's answer — on the record
    if r["flask"]["agreement"]["latest"] is not False:
        fail("agent latest 3.0.0 vs registry 3.1.0 must be flagged as a disagreement")
    if r["flask"]["registry"]["latest"] != "3.1.0":
        fail(f"registry answer must be recorded verbatim, got {r['flask']['registry']}")
    if r["flask"]["agreement"]["license"] is not True:
        fail("matching licenses must agree (BSD-3-Clause)")
    # agent had no latest → nothing to disagree with; the registry answer is the anchor
    if r["pyyaml"]["agreement"]["latest"] is not None or \
            r["pyyaml"]["registry"]["latest"] != "6.0.3":
        fail(f"a missing agent latest is not a disagreement, and the answer anchors it, "
             f"got {r['pyyaml']}")
    if r["left-pad"]["agreement"]["license"] is not False:
        fail("agent license MIT vs registry WTFPL must be flagged as a disagreement")
    # manifest-range resolution: highest satisfying version; 3.0.0 is outside <3
    if r["range-only"]["resolvedRange"] != "2.31.0":
        fail(f">=2.25,<3 over the canned versions must resolve to 2.31.0, "
             f"got {r['range-only']['resolvedRange']}")
    if "no registry fetcher" not in (r["weird-thing"]["skipped"] or ""):
        fail(f"an unqueryable ecosystem must be skipped with a reason, got {r['weird-thing']}")
    if not any("flask: registry disagreement" in n for n in d["notes"]):
        fail(f"disagreements must be written to the notes, got {d['notes']}")
    # network down → registryCheck unavailable, honest path, exit 0
    un = work / "registry-unavailable.json"
    code, output = run_code([sys.executable, str(skill / "scripts" / "check_registry.py"),
                             str(DATA / "registry-deps-input.json"), "--out", str(un),
                             "--pip-url", "https://invalid.example.invalid",
                             "--npm-url", "https://invalid.example.invalid",
                             "--timeout", "5"])
    if code != 0 or not un.is_file():
        fail(f"a network-down lookup must still write registry-data.json and exit 0, "
             f"got ({code}) {output[:200]}")
    du = load_json(un)
    if du["registryCheck"] != "unavailable" or not du["notes"]:
        fail(f"the unavailable path must record registryCheck unavailable + the fallback "
             f"note, got {du['registryCheck']} / {du['notes']}")


def check_lifecycle_report_build(skill: Path, work: Path) -> None:
    """build_report.py renders the re-audit and delta sections when the data is there."""
    for name, needles in (
        ("sample-reaudit", ["RE-AUDIT", "Score trend", "previous → current", "partially-fixed",
                            '"currentId": "AUD-01"', "storage/db.py:49",
                            "Fixed since last audit",
                            "5d3a9f1", "audit-report-prev-20261120-080000"]),
        ("sample-delta", ["DELTA AUDIT", "b233c37", "8677ebc", '"filesChanged": 18',
                          "core → storage", "deliberately not evaluated in this delta run",
                          '"commits": 12']),
    ):
        data = DATA / name / "report-data.json"
        out = work / f"REPORT-{name}.html"
        run_skill_script(skill, "build_report.py", str(data), str(out))
        html = out.read_text(encoding="utf-8")
        if MARKER in html:
            fail(f"{name}: marker not replaced")
        for needle in needles:
            if needle not in html:
                fail(f"{name} REPORT.html should contain {needle!r}")
        if len(html) < 15000:
            fail(f"{name} REPORT.html suspiciously small ({len(html)} bytes)")


def check_lifecycle_deck_build(skill: Path, work: Path) -> None:
    """build_deck.py renders lifecycle slides for re-audit and delta data."""
    # re-audit
    out_dir = work / "decks-reaudit"
    run_skill_script(skill, "build_deck.py", str(DATA / "sample-reaudit" / "report-data.json"),
                     "--out-dir", str(out_dir))
    exec_md = (out_dir / "presentation-executive.md").read_text(encoding="utf-8")
    tech_md = (out_dir / "presentation-technical.md").read_text(encoding="utf-8")
    for needle in ("## Since the last audit", "fix verification", "Still open"):
        if needle not in exec_md:
            fail(f"re-audit executive deck should contain {needle!r}")
    for needle in ("## Fix verification", "AUD-02", "## Score trend", "▲"):
        if needle not in tech_md:
            fail(f"re-audit technical deck should contain {needle!r}")
    # delta
    out_dir = work / "decks-delta"
    run_skill_script(skill, "build_deck.py", str(DATA / "sample-delta" / "report-data.json"),
                     "--out-dir", str(out_dir))
    exec_md = (out_dir / "presentation-executive.md").read_text(encoding="utf-8")
    tech_md = (out_dir / "presentation-technical.md").read_text(encoding="utf-8")
    if "## What this delta audit covered" not in exec_md:
        fail("delta executive deck should contain the coverage slide")
    for needle in ("## Delta scope", "Seams", "## Lifecycle"):
        if needle not in tech_md:
            fail(f"delta technical deck should contain {needle!r}")
    # a plain (fresh) report must NOT invent lifecycle slides
    out_dir = work / "decks-fresh"
    run_skill_script(skill, "build_deck.py", str(DATA / "sample-report" / "report-data.json"),
                     "--out-dir", str(out_dir))
    exec_md = (out_dir / "presentation-executive.md").read_text(encoding="utf-8")
    for needle in ("## Since the last audit", "## What this delta audit covered"):
        if needle in exec_md:
            fail(f"a fresh report must not contain the {needle!r} slide")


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
    ("web/app.py", ["debug=DEBUG", '"0.0.0.0"'], ["import logging", "health"]),
    ("web/api.py",
     ["verify=False", "for task_id in storage.db.list_task_ids():", "timeout=PREVIEW_TIMEOUT"],
     ["import logging"]),
    ("web/admin.py",
     ["def fmt_task", "def reconcile", 'f"UPDATE tasks SET state='],
     ["verify_password", "before_request", "logging"]),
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

    # lifecycle samples: re-audit + delta
    FIX_STATUS_ENUM = ["fixed", "partially-fixed", "not-fixed", "regressed", "obsolete"]
    LIFE_ENUM = ["fresh", "resume", "re-audit", "delta"]
    FIXTURE_LIFECYCLE = {"sample-reaudit": "re-audit", "sample-delta": "delta"}
    for name, expected_life in FIXTURE_LIFECYCLE.items():
        doc = load_json(DATA / name / "report-data.json")
        rmeta = doc.get("meta") or {}
        if rmeta.get("lifecycle") not in LIFE_ENUM:
            fail(f"{name}: meta.lifecycle must be one of {LIFE_ENUM}, got {rmeta.get('lifecycle')!r}")
        if rmeta.get("lifecycle") != expected_life:
            fail(f"{name}: fixture should exercise its own lifecycle, got {rmeta.get('lifecycle')!r}")

    ra = load_json(DATA / "sample-reaudit" / "report-data.json")
    reaudit = ra.get("reaudit") or {}
    if not isinstance(reaudit.get("previous"), dict) or not reaudit["previous"].get("report"):
        fail("sample-reaudit: reaudit.previous.report is required")
    statuses = reaudit.get("fixStatuses") or []
    if not statuses or any(s.get("status") not in FIX_STATUS_ENUM for s in statuses):
        fail(f"sample-reaudit: every fixStatus must be one of {FIX_STATUS_ENUM}")
    if any(not s.get("evidence") or "previousId" not in s for s in statuses):
        fail("sample-reaudit: every fixStatus needs previousId + current-code evidence")
    if sum((reaudit.get("summary") or {}).values()) != len(statuses):
        fail("sample-reaudit: summary counts must sum to the fixStatuses count "
             "(they must account for every kept previous finding)")
    for t in reaudit.get("scoreTrend") or []:
        if not {"dimension", "previous", "current"} <= set(t):
            fail("sample-reaudit: scoreTrend entries need dimension + previous + current")

    dl = load_json(DATA / "sample-delta" / "report-data.json")
    delta = dl.get("delta") or {}
    for key in ("base", "commits", "filesChanged", "byStatus", "topDirs", "impactModules",
                 "seams", "scopeNote"):
        if key not in delta:
            fail(f"sample-delta: delta.{key} is required")
    KNOWN_NE_REASONS = ("static mode", "out of scope (quick scan)", "delta scope",
                       "agent failed", "missing tooling")
    for ne in (dl.get("notEvaluated") or []):
        reason = str(ne.get("reason") or "")
        if not any(reason == p or reason.startswith(p + " ") or reason.startswith(p + " —")
                   for p in KNOWN_NE_REASONS):
            fail(f"sample-delta: not-evaluated reason must start with a known reason "
                 f"({', '.join(KNOWN_NE_REASONS)}), got {reason!r}")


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
    ("pin-revision", "pin_revision: git pin, --check change detection, tree fingerprint",
     lambda s, w, f: check_pin_revision(s, w, f)),
    ("audit-state", "audit_state: fresh / interrupted / complete, resume plan, failures",
     lambda s, w, f: check_audit_state(s, w, f)),
    ("collect-changes", "collect_changes: statuses, aggregation, impact scope, seams",
     lambda s, w, f: check_collect_changes(s, w, f)),
    ("verdict-coverage", "check_verdicts: dual-review coverage machine-checked",
     lambda s, w, f: check_verdict_coverage(s, w, f)),
    ("report-consistency", "check_report: report ↔ register ↔ verdicts machine-checked",
     lambda s, w, f: check_report_consistency(s, w, f)),
    ("osv-advisories", "check_advisories: OSV replay — ranges, severities, skips",
     lambda s, w, f: check_osv_advisories(s, w, f)),
    ("registry-check", "check_registry: replay — agreements, range resolution, unavailable",
     lambda s, w, f: check_registry_lookup(s, w, f)),
    ("secrets-sweep", "check_secrets: tree + history candidates, allowlist, redaction",
     lambda s, w, f: check_secrets_sweep(s, w, f)),
    ("sast-sweep", "check_sast: the curated rule table over the fixture, exactly",
     lambda s, w, f: check_sast_sweep(s, w, f)),
    ("report-build", "build_report HTML: injection + escaping", 
     lambda s, w, f: check_report_build(s, w)),
    ("lifecycle-reports", "build_report renders re-audit + delta sections",
     lambda s, w, f: check_lifecycle_report_build(s, w)),
    ("deck-build", "build_deck MARP decks: frontmatter, slides, numbers",
     lambda s, w, f: check_deck_build(s, w)),
    ("lifecycle-decks", "build_deck renders re-audit + delta slides (and none for fresh)",
     lambda s, w, f: check_lifecycle_deck_build(s, w)),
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
