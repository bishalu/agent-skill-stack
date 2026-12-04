"""Tests for the in-sandbox CE lifecycle guard. Run: pytest -q ce_lifecycle_guard_test.py"""

import json
import os
import subprocess
import sys

import pytest

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ce_lifecycle_guard.py")
BLOCK = "CE lifecycle (mandatory, owned by the engineering router, in this order):"


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def env(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    ws.mkdir()
    sh(ws, "git", "init", "-q", "-b", "main")
    sh(ws, "git", "config", "user.email", "t@t")
    sh(ws, "git", "config", "user.name", "t")
    (ws / "README.md").write_text("seed\n")
    sh(ws, "git", "add", "README.md")
    sh(ws, "git", "commit", "-q", "-m", "seed")
    home = tmp_path / "claude"
    home.mkdir()
    reviews = tmp_path / "reviews"
    (reviews / "ce-code-review").mkdir(parents=True)
    vars_ = {"CE_GUARD_WORKSPACE": str(ws), "CLAUDE_CONFIG_DIR": str(home),
             "CE_REVIEW_ROOT": str(reviews)}
    for k, v in vars_.items():
        monkeypatch.setenv(k, v)
    transcript = tmp_path / "session.jsonl"
    return {"ws": ws, "home": home, "reviews": reviews, "transcript": transcript}


def write_transcript(env, prompt=BLOCK + "\nbuild U13", skills=()):
    lines = [json.dumps({"type": "user", "message": {"role": "user", "content": prompt}})]
    for s in skills:
        lines.append(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": s}}]}}))
    env["transcript"].write_text("\n".join(lines) + "\n")


def run(env, event, tool=None, tool_input=None, transcript=None, **extra):
    payload = {"hook_event_name": event, "cwd": str(env["ws"]), "session_id": "s1",
               "transcript_path": str(transcript or env["transcript"]), **extra}
    if tool:
        payload["tool_name"] = tool
        payload["tool_input"] = tool_input or {}
    p = subprocess.run([sys.executable, GUARD], input=json.dumps(payload),
                       capture_output=True, text=True, env=os.environ.copy())
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout.strip() else {}


def decision(result):
    return (result.get("hookSpecificOutput") or {}).get("permissionDecision")


def start(env):
    """The router call, which records the session's base commit."""
    run(env, "PreToolUse", "Skill", {"skill": "engineering-router"})


def commit_file(env, rel, text="x\n"):
    path = env["ws"] / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    sh(env["ws"], "git", "add", rel)
    sh(env["ws"], "git", "commit", "-q", "-m", f"add {rel}")
    return sh(env["ws"], "git", "rev-parse", "HEAD")


def record_review(env, sha, verdict="Ready to merge", name="20261018-000000-abcd1234", report=True):
    run_dir = env["reviews"] / "ce-code-review" / name
    run_dir.mkdir(parents=True)
    (run_dir / "metadata.json").write_text(json.dumps({"head_sha": sha, "verdict": verdict}))
    if report:
        (run_dir / "report.md").write_text("# review\n")
    return run_dir


# --- edits ---------------------------------------------------------------------------

def test_a_source_edit_before_ce_work_is_refused(env):
    write_transcript(env, skills=["engineering-router"])
    r = run(env, "PreToolUse", "Write", {"file_path": str(env["ws"] / "src/replay/cue.py")})
    assert decision(r) == "deny"
    assert "compound-engineering:ce-work" in r["hookSpecificOutput"]["permissionDecisionReason"]


def test_announcing_ce_work_in_text_does_not_count(env):
    write_transcript(env, prompt=BLOCK + "\nProceeding to invoke `compound-engineering:ce-work`.",
                     skills=["engineering-router"])
    r = run(env, "PreToolUse", "Edit", {"file_path": str(env["ws"] / "src/a.py")})
    assert decision(r) == "deny"


def test_a_plan_may_be_written_before_ce_work(env):
    write_transcript(env, skills=["engineering-router", "compound-engineering:ce-plan"])
    r = run(env, "PreToolUse", "Write", {"file_path": str(env["ws"] / "docs/plans/p.md")})
    assert r == {}


def test_edits_pass_once_ce_work_ran(env):
    write_transcript(env, skills=["engineering-router", "compound-engineering:ce-work"])
    assert run(env, "PreToolUse", "Write", {"file_path": str(env["ws"] / "src/a.py")}) == {}


def test_ce_debug_also_opens_the_build(env):
    write_transcript(env, skills=["compound-engineering:ce-debug"])
    assert run(env, "PreToolUse", "Edit", {"file_path": str(env["ws"] / "src/a.py")}) == {}


def test_paths_outside_the_workspace_are_not_guarded(env, tmp_path):
    write_transcript(env)
    assert run(env, "PreToolUse", "Write", {"file_path": str(tmp_path / "scratch.md")}) == {}


def test_a_relative_escape_is_not_mistaken_for_the_workspace(env, tmp_path):
    write_transcript(env)
    assert run(env, "PreToolUse", "Write", {"file_path": "../outside.py"}) == {}


def test_a_session_without_the_lifecycle_block_is_left_alone(env):
    write_transcript(env, prompt="fix the typo in README")
    assert run(env, "PreToolUse", "Write", {"file_path": str(env["ws"] / "src/a.py")}) == {}


def test_a_subagent_inherits_its_parent_sessions_skills(env):
    write_transcript(env, skills=["compound-engineering:ce-work"])
    sub = env["transcript"].with_suffix("") / "subagents" / "agent-1.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "implement unit"}}) + "\n")
    r = run(env, "PreToolUse", "Write", {"file_path": str(env["ws"] / "src/a.py")}, transcript=sub)
    assert r == {}


def test_a_subagent_of_a_session_that_skipped_ce_work_is_refused(env):
    write_transcript(env, skills=["engineering-router"])
    sub = env["transcript"].with_suffix("") / "subagents" / "agent-1.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "implement"}}) + "\n")
    r = run(env, "PreToolUse", "Write", {"file_path": str(env["ws"] / "src/a.py")}, transcript=sub)
    assert decision(r) == "deny"


# --- commits -------------------------------------------------------------------------

def test_a_code_commit_before_ce_work_is_refused(env):
    write_transcript(env, skills=["engineering-router"])
    (env["ws"] / "src").mkdir()
    (env["ws"] / "src/a.py").write_text("x = 1\n")
    r = run(env, "PreToolUse", "Bash", {"command": "git add src/a.py && git commit -m 'U13'"})
    assert decision(r) == "deny"


def test_already_staged_code_cannot_ride_a_plan_commit(env):
    write_transcript(env, skills=["engineering-router"])
    (env["ws"] / "src").mkdir()
    (env["ws"] / "src/a.py").write_text("x = 1\n")
    sh(env["ws"], "git", "add", "src/a.py")
    r = run(env, "PreToolUse", "Bash", {"command": "git add docs/plans/p.md && git commit -m plan"})
    assert decision(r) == "deny"


def test_commit_all_before_ce_work_is_refused(env):
    write_transcript(env, skills=["engineering-router"])
    r = run(env, "PreToolUse", "Bash", {"command": "git commit -am 'wip'"})
    assert decision(r) == "deny"


def test_a_plan_commit_before_ce_work_passes(env):
    write_transcript(env, skills=["compound-engineering:ce-plan"])
    r = run(env, "PreToolUse", "Bash",
            {"command": "git add docs/plans/2026-p.md && git commit -m 'plan'"})
    assert r == {}


def test_git_dash_c_commit_is_still_a_commit(env):
    write_transcript(env, skills=["engineering-router"])
    r = run(env, "PreToolUse", "Bash", {"command": "git -C /workspace add -A && git -C /workspace commit -m x"})
    assert decision(r) == "deny"


def test_commits_pass_once_ce_work_ran(env):
    write_transcript(env, skills=["compound-engineering:ce-work"])
    assert run(env, "PreToolUse", "Bash", {"command": "git add -A && git commit -m x"}) == {}


def test_other_bash_is_not_guarded(env):
    write_transcript(env, skills=["engineering-router"])
    assert run(env, "PreToolUse", "Bash", {"command": "uv run pytest -q"}) == {}


# --- stop ----------------------------------------------------------------------------

def test_a_session_that_built_nothing_may_stop(env):
    write_transcript(env, skills=["engineering-router"])
    start(env)
    assert run(env, "Stop") == {}


def test_stop_without_ce_work_is_blocked(env):
    write_transcript(env, skills=["engineering-router", "compound-engineering:ce-code-review"])
    start(env)
    sha = commit_file(env, "src/a.py")
    record_review(env, sha)
    r = run(env, "Stop")
    assert r["decision"] == "block" and "ce-work" in r["reason"]


def test_stop_without_a_review_record_is_blocked_even_if_the_skill_was_named(env):
    """S5's shape: the review skill was invoked, but reviewers were run by hand and no
    record was written."""
    write_transcript(env, skills=["compound-engineering:ce-work", "compound-engineering:ce-code-review"])
    start(env)
    commit_file(env, "src/a.py")
    r = run(env, "Stop")
    assert r["decision"] == "block" and "metadata.json" in r["reason"]


def test_stop_passes_with_ce_work_and_a_covering_review_and_copies_the_record(env):
    write_transcript(env, skills=["compound-engineering:ce-work", "compound-engineering:ce-code-review"])
    start(env)
    reviewed = commit_file(env, "src/a.py")
    record_review(env, reviewed, name="rev-1")
    commit_file(env, "src/b.py")   # a fix commit after the review
    assert run(env, "Stop") == {}
    copied = env["home"] / "ce-review-records" / "rev-1"
    assert (copied / "metadata.json").is_file() and (copied / "report.md").is_file()


def test_a_review_of_the_starting_commit_does_not_cover_the_session(env):
    write_transcript(env, skills=["compound-engineering:ce-work", "compound-engineering:ce-code-review"])
    start(env)
    base = sh(env["ws"], "git", "rev-parse", "HEAD")
    record_review(env, base)
    commit_file(env, "src/a.py")
    assert run(env, "Stop")["decision"] == "block"


def test_a_not_ready_review_blocks_the_stop(env):
    write_transcript(env, skills=["compound-engineering:ce-work", "compound-engineering:ce-code-review"])
    start(env)
    sha = commit_file(env, "src/a.py")
    record_review(env, sha, verdict="Not ready")
    r = run(env, "Stop")
    assert r["decision"] == "block" and "Not ready" in r["reason"]


def test_a_review_with_no_report_is_not_a_record(env):
    write_transcript(env, skills=["compound-engineering:ce-work", "compound-engineering:ce-code-review"])
    start(env)
    sha = commit_file(env, "src/a.py")
    record_review(env, sha, report=False)
    assert run(env, "Stop")["decision"] == "block"


def test_uncommitted_code_counts_as_built(env):
    write_transcript(env, skills=["engineering-router"])
    start(env)
    (env["ws"] / "src").mkdir()
    (env["ws"] / "src/a.py").write_text("x\n")
    assert run(env, "Stop")["decision"] == "block"


def test_the_stop_is_blocked_at_most_three_times(env):
    write_transcript(env, skills=["engineering-router"])
    start(env)
    commit_file(env, "src/a.py")
    results = [run(env, "Stop") for _ in range(4)]
    assert [r.get("decision") for r in results] == ["block", "block", "block", None]


def test_stop_outside_a_lifecycle_session_is_left_alone(env):
    write_transcript(env, prompt="interactive shell")
    start(env)
    commit_file(env, "src/a.py")
    assert run(env, "Stop") == {}


def test_garbage_input_allows(env):
    p = subprocess.run([sys.executable, GUARD], input="not json", capture_output=True, text=True)
    assert p.returncode == 0 and p.stdout == ""
