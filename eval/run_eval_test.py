"""Tests for eval/run-eval.py and eval/owners.json: what counts as a clean session, how a
session is scored, where it runs, and which skills own a phase.

Run: uv run --with pytest pytest -q eval/run_eval_test.py

No real session runs. A fake `claude` is first on PATH, emits stream-json from a plan the
test writes, and records the folder it was started in.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CE = "compound-engineering:"
UPSTREAM = REPO / "upstream" / "EveryInc_compound-engineering-plugin"

# Call N follows entry N of the plan, and the last entry repeats. It notes what a real session
# would see: its cwd, any instructions above it, its commits, and the branch diff.
FAKE_CLAUDE = """#!{python}
import os, subprocess, sys, time
plan = {plan!r}
log = {log!r}
n = len(os.listdir(log))
call = os.path.join(log, str(n))
os.mkdir(call)
def note(name, text):
    with open(os.path.join(call, name), "w") as f:
        f.write(text)
def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout
cwd = os.getcwd()
note("cwd", cwd)
above, d = [], cwd
while True:
    above += [os.path.join(d, x) for x in ("CLAUDE.md", ".claude") if os.path.exists(os.path.join(d, x))]
    if os.path.dirname(d) == d:
        break
    d = os.path.dirname(d)
note("instructions", "\\n".join(above))
note("toplevel", git("rev-parse", "--show-toplevel").strip())
note("diff", git("diff", "main...HEAD"))
note("status", git("status", "--porcelain"))
step = plan[min(n, len(plan) - 1)]
for line in step["lines"]:
    print(line, flush=True)
sys.stderr.write(step["stderr"])
time.sleep(step["sleep"])
sys.exit(step["exit"])
"""


def says(*skills, model="model-a"):
    """An assistant message that calls each skill."""
    calls = [{"type": "tool_use", "name": "Skill", "input": {"skill": s}} for s in skills]
    return json.dumps({"type": "assistant", "message": {"model": model, "content": calls}})


def ends(**fields):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.5,
                       "modelUsage": {"model-a": {"outputTokens": 3}}, **fields})


# What an API failure looks like: is_error is true while the subtype still says success.
API_ERROR = ends(is_error=True, result="API Error: 529 overloaded")


def step(*lines, exit_code=0, sleep=0, stderr=""):
    return {"lines": list(lines), "exit": exit_code, "sleep": sleep, "stderr": stderr}


@pytest.fixture(autouse=True)
def no_git_hook_environment(monkeypatch):
    """The gate can run these tests from a git hook, whose GIT_* variables name another repo."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def ev(monkeypatch):
    spec = importlib.util.spec_from_file_location("run_eval_under_test", HERE / "run-eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # The real check starts `claude` too. scripts/check-listing.test.sh covers it.
    monkeypatch.setattr(mod, "measure_listing",
                        lambda: {"listingChars": 1, "verdict": "pass", "claudeCodeVersion": "9.9.9"})
    return mod


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Install a fake claude that follows `plan`. Returns the folder of per-call notes."""
    def install(*plan):
        log, bin_dir = tmp_path / "calls", tmp_path / "bin"
        log.mkdir()
        bin_dir.mkdir()
        exe = bin_dir / "claude"
        exe.write_text(FAKE_CLAUDE.format(python=sys.executable, plan=list(plan), log=str(log)))
        exe.chmod(0o755)
        monkeypatch.setenv("PATH", str(bin_dir), prepend=":")
        return log
    return install


@pytest.fixture
def sweep(ev, tmp_path, monkeypatch, capsys):
    """Run the whole runner on one case. Returns (printed output, results file text, exit code)."""
    def run(case, *args):
        corpus, out = tmp_path / "corpus.jsonl", tmp_path / "out.json"
        corpus.write_text(json.dumps({"id": "the-case", "prompt": "p", **case}) + "\n")
        monkeypatch.setattr(sys, "argv", ["run-eval.py", "--corpus", str(corpus), "--runs", "1",
                                          "--out", str(out), *args])
        with pytest.raises(SystemExit) as e:
            ev.main()
        return capsys.readouterr().out, out.read_text(), e.value.code
    return run


NO_SKILL = {"owner_any": [], "expect_no_owner": True}


# ---------------------------------------------------------------- did the session finish?

def test_a_clean_finish_with_no_skills_passes_a_no_skill_case(fake, sweep):
    fake(step(says(), ends()))
    out, stored, code = sweep(NO_SKILL)
    assert "ok   the-case" in out
    assert '"status": "ok"' in stored
    assert '"passRate": 1.0' in stored
    assert code == 0


def test_a_timeout_fails_a_no_skill_case(fake, sweep):
    fake(step(says(), sleep=30))
    out, stored, _ = sweep(NO_SKILL, "--timeout", "1")
    assert "FAIL the-case" in out
    assert "status: timeout" in out
    assert '"passRate": 0.0' in stored


def test_an_api_error_labelled_success_fails_a_no_skill_case(fake, sweep):
    fake(step(API_ERROR))
    out, stored, _ = sweep(NO_SKILL)
    assert "FAIL the-case" in out
    assert "status: api_error" in out
    assert "529 overloaded" in stored


@pytest.mark.parametrize(("plan", "error"), [
    (step(says()), "no result event, exit code 0"),
    (step(exit_code=1, stderr="not logged in"), "no result event, exit code 1: not logged in"),
    (step(says(), ends(), exit_code=3), "exit code 3 after the result event"),
])
def test_a_missing_result_or_a_non_zero_exit_is_not_ok(ev, fake, tmp_path, plan, error):
    fake(plan)
    r = ev.run_once("p", str(tmp_path))
    assert r["status"] == "no_result"
    assert error in r["error"]
    assert not ev.score(NO_SKILL, r["skills"], r["status"])["pass"]


def test_skills_called_before_a_timeout_are_still_recorded(ev, tmp_path, monkeypatch):
    def cut_off(cmd, **kwargs):
        # Raised here, not waited for: how much a real process prints within a second depends on the machine.
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output=says(CE + "ce-work").encode())
    monkeypatch.setattr(ev.subprocess, "run", cut_off)
    r = ev.run_once("p", str(tmp_path), timeout=1)
    assert (r["status"], r["skills"]) == ("timeout", [CE + "ce-work"])


def test_a_run_records_full_ids_the_models_that_answered_and_the_duration(ev, fake, tmp_path):
    fake(step(says("mattpocock-skills:code-review"), says("code-review", model="model-b"),
              says(model="<synthetic>"), ends(), sleep=0.3))
    r = ev.run_once("p", str(tmp_path), model="asked-for")
    assert r["skills"] == ["mattpocock-skills:code-review", "code-review"]
    assert r["models"] == ["model-a", "model-b"]
    assert r["modelUsage"] == {"model-a": {"outputTokens": 3}}
    assert r["durationSeconds"] >= 0.3


# ---------------------------------------------------------------- the one retry

def test_an_api_error_before_any_skill_is_retried_once_and_both_attempts_are_kept(fake, sweep):
    log = fake(step(API_ERROR), step(says(CE + "ce-work"), ends()))
    out, stored, _ = sweep({"owner_any": ["ce-work"]})
    assert "ok   the-case" in out
    assert "(retried)" in out
    assert '"status": "api_error"' in stored   # the first attempt
    assert '"costUsd": 1.0' in stored          # both attempts are paid for
    assert len(list(log.iterdir())) == 2


@pytest.mark.parametrize(("plan", "calls"), [
    (step(API_ERROR), 2),                             # the second error is final
    (step(says(CE + "ce-work"), API_ERROR), 1),       # something was already routed
    (step(says()), 1),                                # no result is not an API error
])
def test_nothing_else_is_retried(ev, fake, plan, calls):
    log = fake(plan)
    attempts = ev.run_case({"prompt": "p"})
    assert len(attempts) == len(list(log.iterdir())) == calls
    assert attempts[-1]["status"] != "ok"


# ---------------------------------------------------------------- scoring

def test_a_skill_in_no_list_fails_the_case_and_is_named(ev):
    res = ev.score({"owner_any": ["ce-work"]}, [CE + "ce-work", "surprise"], "ok")
    assert res["unexpected"] == ["surprise"]
    assert not res["pass"]
    assert res["owner_ok"] and not res["duplicate_owner"]
    assert ev.why_failed(res) == "unexpected: surprise"


def test_ce_optimize_counts_as_an_owner(ev):
    res = ev.score({"owner_any": ["ce-debug"], "allow": ["ce-optimize"]}, [CE + "ce-debug", CE + "ce-optimize"], "ok")
    assert res["owners_fired"] == [CE + "ce-debug", CE + "ce-optimize"]
    assert res["duplicate_owner"]
    assert not res["pass"]


def test_two_skills_called_code_review_are_two_owners(ev):
    res = ev.score({"owner_any": ["code-review"]}, ["code-review", "mattpocock-skills:code-review"], "ok")
    assert res["owners_fired"] == ["code-review", "mattpocock-skills:code-review"]
    assert res["duplicate_owner"]


def test_a_bare_name_and_its_full_id_are_one_skill(ev):
    case = {"owner_any": ["ce-work"], "require": ["differential-review", "pdf"]}
    for fired in (["ce-work", "diff-review", "pdf"],
                  [CE + "ce-work", "ce-work", "differential-review:differential-review", "anthropic-skills:pdf"]):
        res = ev.score(case, fired, "ok")
        assert res["pass"], ev.why_failed(res)


def test_another_plugins_skill_of_the_same_name_does_not_stand_in(ev):
    res = ev.score({"owner_any": [], "require": ["tdd"], "forbid": ["ce-work"]}, ["other:tdd", "other:ce-work"], "ok")
    assert res["missing_support"] == ["tdd"]
    assert res["forbidden_fired"] == ["other:ce-work"]   # a bare forbid covers every plugin
    assert res["unexpected"] == ["other:ce-work", "other:tdd"]


# ---------------------------------------------------------------- where a session runs

def test_a_session_runs_in_its_own_repo_outside_this_one_and_leaves_nothing(ev, fake):
    log = fake(step(ends()))
    ev.run_case({"prompt": "p"})
    ev.run_case({"prompt": "p"})
    cwds = [Path((log / n / "cwd").read_text()) for n in "01"]
    assert cwds[0] != cwds[1]
    for n, cwd in zip("01", cwds):
        assert REPO not in cwd.parents
        assert (log / n / "instructions").read_text() == ""
        assert (log / n / "toplevel").read_text() == str(cwd)
        assert (log / n / "status").read_text() == ""   # everything is committed
        assert (log / n / "diff").read_text() == ""
        assert not cwd.parent.exists()


def test_a_session_folder_below_a_claude_md_is_refused(ev, tmp_path, monkeypatch):
    (tmp_path / "CLAUDE.md").write_text("instructions")
    monkeypatch.setattr(ev.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(SystemExit, match="CLAUDE.md would apply to every session"):
        with ev.session_repo():
            pass
    assert [p.name for p in tmp_path.iterdir()] == ["CLAUDE.md"]


def test_the_session_repo_ignores_a_git_hooks_environment(ev, tmp_path, monkeypatch):
    decoy = tmp_path / "decoy"
    subprocess.run(["git", "init", "--quiet", str(decoy)], check=True)
    before = sorted(p.name for p in (decoy / ".git").iterdir())
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(decoy / ".git" / "index"))
    with ev.session_repo("queue-stats") as repo:
        assert (Path(repo) / ".git").is_dir()
    assert sorted(p.name for p in (decoy / ".git").iterdir()) == before


REVIEW_CASES = {"review-pr-bare", "review-auth-pr-security", "take-a-look-at-changes", "pr-hides-a-bug",
                "ho-glance-before-push", "ho-refunds-and-cards"}


def all_cases(ev):
    lines = [x for f in ("corpus.jsonl", "regression-reworded.jsonl") for x in (HERE / f).read_text().splitlines()]
    return ev.read_cases(lines)


def test_every_review_case_starts_on_a_branch_with_a_diff(ev, fake):
    log = fake(step(ends()))
    cases = [c for c in all_cases(ev) if "branch" in c]
    assert {c["id"] for c in cases} == REVIEW_CASES
    for n, case in enumerate(cases):
        ev.run_case(case)
        assert (log / str(n) / "diff").read_text().startswith("diff --git"), case["id"]
        assert (log / str(n) / "status").read_text() == ""


# ---------------------------------------------------------------- eval/owners.json

def built_skills(build: Path) -> set[str]:
    """Full ids of every skill and command in a build/ folder."""
    ids = {p.parent.name for p in build.glob("skills/*/SKILL.md")}
    for plugin in build.glob("marketplace*/plugins/*"):
        ids |= {f"{plugin.name}:{p.parent.name}" for p in plugin.glob("skills/*/SKILL.md")}
        ids |= {f"{plugin.name}:{p.stem}" for p in plugin.glob("commands/*.md")}
    return ids


def compound_skills(clone: Path) -> set[str]:
    return {CE + p.parent.name for p in clone.glob("skills/*/SKILL.md")}


def assert_classified(ev, ids):
    missing = ev.PHASES.unclassified(ids)
    assert not missing, f"add to owners or nonOwners in eval/owners.json: {', '.join(missing)}"


def test_every_built_skill_is_classified(ev):
    ids = built_skills(REPO / "build")
    if not ids:
        pytest.skip("build/ is missing: run python3 scripts/build.py")
    assert_classified(ev, ids)


def test_every_compound_engineering_skill_is_classified(ev):
    if not UPSTREAM.is_dir():
        pytest.skip("upstream/ is missing: run scripts/sync.sh. The pin test below still runs.")
    ids = compound_skills(UPSTREAM)
    assert CE + "ce-work" in ids
    assert_classified(ev, ids)


def test_the_owner_list_was_checked_against_the_pinned_compound_engineering(ev):
    sha = ev.PHASES.checked_against["compound-engineering"]
    assert f'"pinnedSha": "{sha}"' in (REPO / "sources.json").read_text(), (
        "sources.json pins another Compound Engineering commit than eval/owners.json was checked against. "
        "Run scripts/sync.sh and this test, classify any skill it names, then update checkedAgainst.")


def test_a_new_workflow_skill_in_neither_list_is_named(ev, tmp_path):
    for skill in ("build/skills/new-flow", "build/marketplace/plugins/some-plugin/skills/other-flow",
                  "build/marketplace/plugins/tdd-plugin/skills/tdd", "build/skills/triage", "build/skills/grilling",
                  "clone/skills/ce-foo", "clone/skills/ce-work"):
        (tmp_path / skill).mkdir(parents=True)
        (tmp_path / skill / "SKILL.md").write_text("---\nname: x\n---\n")
    with pytest.raises(AssertionError, match="owners.json: new-flow, some-plugin:other-flow, tdd-plugin:tdd, triage\n"):
        assert_classified(ev, built_skills(tmp_path / "build"))
    with pytest.raises(AssertionError, match=f"owners.json: {CE}ce-foo\n"):
        assert_classified(ev, compound_skills(tmp_path / "clone"))


def test_every_skill_a_case_needs_is_classified(ev):
    """A required name owners.json cannot resolve would never match the full id a session fires."""
    names = {x for c in all_cases(ev) for x in [*c.get("owner_any", []), *c.get("require", [])]}
    assert_classified(ev, {ev.PHASES.resolve(x) for x in names})


@pytest.mark.parametrize(("change", "message"), [
    ({"nonOwners": ["a"]}, "listed as owner and non-owner: a"),
    ({"owners": {"a": ""}}, "owners must map names"),
    ({"aliases": {"b": "gone"}}, "unlisted skills: gone"),
])
def test_a_bad_owner_list_is_refused_on_load(ev, change, message):
    good = {"owners": {"a": "review"}, "nonOwners": [], "aliases": {}, "checkedAgainst": {}}
    ev.SkillPhases.parse(good)
    with pytest.raises(ValueError, match=message):
        ev.SkillPhases.parse({**good, **change})
