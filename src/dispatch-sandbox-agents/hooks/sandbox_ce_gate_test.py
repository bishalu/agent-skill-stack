"""Tests for sandbox_ce_gate.py, the PreToolUse(Bash) gate that enforces the CE lifecycle.

Run: uv run --with pytest pytest -q src/dispatch-sandbox-agents/hooks/sandbox_ce_gate_test.py

Two styles, by what the defect lives in. The pure parsers and the process counter are
called directly. Everything that decides a permission runs the hook the way Claude Code
runs it: the tool-call JSON on stdin, one `hookSpecificOutput` object on stdout, always
exit 0. Those tests get a temporary HOME, so the owner's own `~/agent-sandbox` is never
read.

The launch command's first word is assembled from `CLI` rather than written out, in this
file and in every payload it builds. A test that spelled it literally would be a Bash
call carrying the string the owner's live copy of this hook watches for, and the live
hook would gate the test run itself.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
HOOK = HERE / "sandbox_ce_gate.py"

CLI = "agent-" + "sandbox"          # see the module docstring
BRANCH_PREFIX = CLI + "/"
RUN_ID = "submission-review-6dbf5cd0"
BRANCH = BRANCH_PREFIX + RUN_ID


def _load():
    spec = importlib.util.spec_from_file_location("sandbox_ce_gate", HOOK)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sandbox_ce_gate"] = mod
    spec.loader.exec_module(mod)
    return mod


gate = _load()


# ---------------------------------------------------------------- running the hook
def hook(cmd, home=None, cwd=None, env=None):
    """Run the hook as the harness does. Returns its hookSpecificOutput, {} when silent."""
    e = dict(os.environ)
    if home is not None:
        e["HOME"] = str(home)
    e.update(env or {})
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": cmd}}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=120,
                       cwd=str(cwd) if cwd else None, env=e)
    assert p.returncode == 0, f"the hook must always exit 0; got {p.returncode}\n{p.stderr}"
    assert not p.stderr.strip(), f"the hook must stay silent on stderr, got: {p.stderr}"
    if not p.stdout.strip():
        return {}
    return json.loads(p.stdout)["hookSpecificOutput"]


def verdict(out):
    return out.get("permissionDecision"), out.get("permissionDecisionReason", "")


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / CLI / "runs").mkdir(parents=True)
    return h


def run_dir(home, run_id=RUN_ID, archived=False):
    d = home / CLI / ("archive" if archived else "runs") / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- the Opus counter
# `ps` truncates to the terminal width unless told not to, which silently dropped the
# `--model opus` from the end of every launch line and made the cap uncountable. Each
# live run also shows up twice, as the bash wrapper that launched it and as the python
# process itself, so a naive line count doubles it.
def ps_line(run_id, model="sonnet", pad=""):
    return (f"python3 /home/o/.local/bin/{CLI} run . --new {pad}"
            f"--prompt-file /tmp/ticket-{run_id}.md --arg TICKET=7 --tag ticket=7 "
            f"--tag workload=test --model {model} --effort high --max-iterations 3")


def wrapper_line(run_id, model="sonnet"):
    return f"bash -c nohup {CLI} run . --new --prompt-file /tmp/ticket-{run_id}.md --model {model}"


def test_each_run_is_counted_once_despite_its_bash_wrapper():
    ps = "\n".join([
        "COMMAND",
        "/sbin/init",
        wrapper_line("a"), ps_line("a", "opus"),
        wrapper_line("b"), ps_line("b", "opus"),
        wrapper_line("c"), ps_line("c", "sonnet"),
        "ps -ww -eo args",
        f"grep {CLI} run",
    ])
    assert gate.count_runs(ps) == (2, 3)


def test_an_interactive_enter_is_not_a_run_and_a_resumed_one_is():
    ps = "\n".join([
        f"python3 /home/o/.local/bin/{CLI} enter {RUN_ID}",
        f"python3 /home/o/.local/bin/{CLI} enter other-1234abcd -- claude -p --resume s1 --model opus",
    ])
    assert gate.count_runs(ps) == (1, 1)


def test_a_line_mentioning_the_cli_but_not_running_it_is_not_a_run():
    ps = "\n".join([
        f"vim /home/o/projects/{CLI}/runner.py",
        f"less /home/o/{CLI}/runs/{RUN_ID}/stdout.log",
        f"tail -f /home/o/{CLI}/runs/{RUN_ID}/stdout.log",
    ])
    assert gate.count_runs(ps) == (0, 0)


@pytest.mark.skipif(shutil.which("ps") is None, reason="the counter needs ps")
def test_a_narrow_terminal_does_not_hide_the_model_flag(tmp_path):
    """COLUMNS=80 is what the owner's shell reports; `ps` honours it without -ww."""
    # The real CLI is a python3 script, so ps shows it behind its interpreter. That is the
    # shape the own-process regex has to match, so the fixture keeps it.
    fake = tmp_path / CLI
    fake.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(120)\n")
    fake.chmod(0o755)
    argv = [str(fake), "run", ".", "--new",
            "--prompt-file", str(tmp_path / "a-very-long-prompt-file-name-to-push-past-eighty.md"),
            "--arg", "TICKET=7", "--tag", "workload=test", "--effort", "high",
            "--model", "opus"]
    proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        reader = (f"import importlib.util, json, sys\n"
                  f"s = importlib.util.spec_from_file_location('g', {str(HOOK)!r})\n"
                  f"m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
                  f"print(json.dumps(m.running_counts()))\n")
        env = dict(os.environ, COLUMNS="80", LINES="24")
        done = subprocess.run([sys.executable, "-c", reader], capture_output=True,
                              text=True, timeout=120, env=env)
        opus, running = json.loads(done.stdout)
        assert running >= 1, f"the launched run was not seen at all: {done.stdout} {done.stderr}"
        assert opus >= 1, "--model opus fell off the end of the ps line at COLUMNS=80"
    finally:
        proc.kill()
        proc.wait(timeout=30)


# ---------------------------------------------------------------- what counts as a merge
# The gate used to find the run id with one regex over the whole command and ask only
# whether the words `git` and `merge` were both somewhere in it. Two false positives came
# out of that: a path under `runs/<id>/` was read as the run id `runs/<id>`, and a commit
# message naming a branch was read as a merge of it.
@pytest.mark.parametrize("cmd, expected", [
    # not a merge: the subcommand is not one of the three
    (f'git commit -m "wip: {BRANCH} is ready, will merge after review"', None),
    (f"git log --oneline {BRANCH} | grep merge", None),
    (f"git checkout {BRANCH}", None),
    (f"git branch -a | grep {BRANCH}", None),
    (f"echo {BRANCH} | git merge-base --stdin HEAD", None),
    # not a merge: a path that merely contains a run id
    (f"cat /home/o/{CLI}/runs/{RUN_ID}/host-reviewed", None),
    (f"git status && cat /home/o/{CLI}/runs/{RUN_ID}/run.json", None),
    # not a merge: cherry-picking commits by sha names no run branch
    ("git cherry-pick 1a2b3c4d..5e6f7a8b", None),
    # a merge: every form of the ref that git itself would resolve
    (f"git merge --ff-only {BRANCH}", (RUN_ID, BRANCH, None)),
    (f'git merge {BRANCH} -m "landing the run"', (RUN_ID, BRANCH, None)),
    (f"git merge origin/{BRANCH}", (RUN_ID, f"origin/{BRANCH}", None)),
    (f"git fetch sandbox {BRANCH}:refs/remotes/sandbox/{RUN_ID}", (RUN_ID, BRANCH, None)),
    (f"git fetch sandbox +{BRANCH}", (RUN_ID, BRANCH, None)),
    (f"git cherry-pick main..{BRANCH}", (RUN_ID, BRANCH, None)),
    (f"git -C /srv/repo cherry-pick {BRANCH}", (RUN_ID, BRANCH, "/srv/repo")),
    (f"cd /srv/repo && git cherry-pick refs/remotes/origin/{BRANCH}",
     (RUN_ID, f"refs/remotes/origin/{BRANCH}", "/srv/repo")),
    (f"git -C /srv/repo fetch sandbox {BRANCH} && git -C /srv/repo cherry-pick FETCH_HEAD",
     (RUN_ID, BRANCH, "/srv/repo")),
])
def test_only_a_git_fetch_cherry_pick_or_merge_of_the_run_branch_counts(cmd, expected):
    assert gate.merge_target(cmd) == expected


def test_a_commit_message_naming_the_branch_is_not_gated(home):
    assert hook(f'git commit -m "wip: {BRANCH} will merge after review"', home=home) == {}


def test_a_merge_of_the_branch_is_gated_under_its_own_run_id(home):
    out = hook(f"cat /home/o/{CLI}/runs/{RUN_ID}/host-reviewed; git merge --ff-only {BRANCH}",
               home=home)
    decision, reason = verdict(out)
    assert decision == "deny"
    assert RUN_ID in reason
    assert "runs/runs/" not in reason, "the path in the command was read as the run id"


# ---------------------------------------------------------------- where the transcript is
# A run launched with --prompt-file writes stdout.log. A run resumed with
# `enter <id> -- claude -p --resume <session>` writes nothing there: its record is the
# session jsonl under the run's own agent-home. Reading only stdout.log made every
# resumed run look like a run with no transcript at all.
def skill_use(name):
    """One transcript line in the shape the runs actually write."""
    return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "name": "Skill", "input": {"skill": name, "args": ""}}]}})


def transcript(*skills):
    return "\n".join([json.dumps({"type": "system", "subtype": "init"})]
                     + [skill_use(s) for s in skills]) + "\n"


def write_session(d, skills, session="7df7926a-6874-4666-afe6-21396ec8b34f"):
    p = d / "agent-home" / "claude" / "projects" / "-workspace"
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{session}.jsonl").write_text(transcript(*skills))


def test_a_resumed_run_is_judged_on_its_session_jsonl(home):
    write_session(run_dir(home), ["compound-engineering:ce-work",
                                  "compound-engineering:ce-code-review"])
    assert hook(f"git merge --ff-only {BRANCH}", home=home) == {}


def test_the_launch_log_and_the_resumed_session_are_read_together(home):
    d = run_dir(home)
    (d / "stdout.log").write_text(transcript("compound-engineering:ce-work"))
    write_session(d, ["compound-engineering:ce-code-review"])
    assert hook(f"git merge --ff-only {BRANCH}", home=home) == {}


def test_a_resumed_run_that_skipped_the_review_is_still_refused(home):
    write_session(run_dir(home), ["compound-engineering:ce-work"])
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "ce-code-review" in reason
    assert "no transcript" not in reason, "the session jsonl was not read"


def test_an_archived_runs_session_jsonl_is_read(home):
    write_session(run_dir(home, archived=True), ["compound-engineering:ce-debug",
                                                 "compound-engineering:ce-code-review"])
    assert hook(f"git cherry-pick {BRANCH}", home=home) == {}


def test_a_run_with_no_record_at_all_is_refused(home):
    run_dir(home)
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "no transcript" in reason


# ---------------------------------------------------------------- the host-reviewed marker
# The marker used to be a bare touch, which said "a human reviewed this run" and then
# waved through every commit the run made afterwards. It now carries the reviewed commit,
# and the gate checks that what is being landed is that commit or an ancestor of it.
GIT = ("git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
       "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main")


def git(repo, *args):
    p = subprocess.run([*GIT, "-C", str(repo), *args], capture_output=True, text=True,
                       timeout=120)
    assert p.returncode == 0, f"git {' '.join(args)} failed: {p.stderr}"
    return p.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """Two commits on main, the run branch at the second, an older remote copy at the first.

    Returns (path, first_sha, second_sha).
    """
    d = tmp_path / "repo"
    d.mkdir()
    subprocess.run([*GIT, "init", "-q", str(d)], check=True, capture_output=True, timeout=120)
    (d / "a.txt").write_text("a\n")
    git(d, "add", "a.txt")
    git(d, "commit", "-q", "-m", "first")
    first = git(d, "rev-parse", "HEAD")
    (d / "b.txt").write_text("b\n")
    git(d, "add", "b.txt")
    git(d, "commit", "-q", "-m", "second")
    second = git(d, "rev-parse", "HEAD")
    git(d, "branch", BRANCH)
    git(d, "update-ref", f"refs/remotes/origin/{BRANCH}", first)
    return d, first, second


def mark(home, content, run_id=RUN_ID, archived=False):
    (run_dir(home, run_id, archived) / "host-reviewed").write_text(content)


def test_the_reviewed_commit_is_accepted(home, repo):
    d, _, second = repo
    mark(home, second + "\n")
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "allow"
    assert second[:12] in reason


def test_an_ancestor_of_the_reviewed_commit_is_accepted(home, repo):
    """An older copy of the branch holds commits the review already covered."""
    d, _, second = repo
    mark(home, second)
    decision, _ = verdict(hook(f"git -C {d} cherry-pick origin/{BRANCH}", home=home))
    assert decision == "allow"


def test_a_commit_the_review_never_saw_is_refused(home, repo):
    """The marker is from the first commit; the branch has moved on since."""
    d, first, _ = repo
    mark(home, first)
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert first[:12] in reason
    assert "ancestor" in reason


def test_an_empty_legacy_marker_is_accepted_with_a_warning(home, repo):
    d, _, _ = repo
    mark(home, "")
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "allow"
    assert "legacy" in reason.lower()
    assert "host-reviewed" in reason


def test_a_marker_holding_something_other_than_a_sha_is_refused(home, repo):
    d, _, _ = repo
    mark(home, "looks good to me\n")
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "host-reviewed" in reason


def test_a_reviewed_commit_absent_from_the_target_repo_is_refused(home, repo):
    d, _, _ = repo
    mark(home, "cafe1234cafe1234cafe1234cafe1234cafe1234")
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert str(d) in reason


def test_a_ref_absent_from_the_target_repo_is_refused(home, repo, tmp_path):
    """Nothing to compare: the branch is not in this repo yet, so ancestry is unknowable."""
    d, _, second = repo
    git(d, "branch", "-D", BRANCH)
    mark(home, second)
    decision, reason = verdict(hook(f"git -C {d} fetch sandbox {BRANCH}", home=home))
    assert decision == "deny"
    assert BRANCH in reason


def test_a_merge_outside_any_repo_is_refused(home, tmp_path):
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    mark(home, "cafe1234cafe1234cafe1234cafe1234cafe1234")
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home, cwd=outside))
    assert decision == "deny"
    assert "git repository" in reason


def test_the_repo_is_taken_from_a_leading_cd(home, repo):
    d, _, second = repo
    mark(home, second)
    decision, _ = verdict(hook(f"cd {d} && git merge --ff-only {BRANCH}", home=home))
    assert decision == "allow"


def test_an_archived_runs_marker_still_counts(home, repo):
    d, _, second = repo
    mark(home, second, archived=True)
    decision, _ = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "allow"


def test_a_complete_lifecycle_needs_no_marker(home, repo):
    d, _, _ = repo
    write_session(run_dir(home), ["compound-engineering:ce-work",
                                  "compound-engineering:ce-code-review"])
    assert hook(f"git -C {d} merge --ff-only {BRANCH}", home=home) == {}


# ---------------------------------------------------------------- exec-ing into a live run
# Entering a sandbox with a command while its prompt run is still working overwrites the
# run's status record, and the run comes back unreadable. Entering interactively is fine,
# and so is resuming a run that has stopped -- which is how an unfinished lifecycle gets
# finished.
def enter(run_id=RUN_ID, command=None):
    return f"{CLI} enter {run_id}" + (f" -- {command}" if command else "")


def write_run_json(home, payload, run_id=RUN_ID):
    (run_dir(home, run_id) / "run.json").write_text(json.dumps(payload))


LIVE = {"id": RUN_ID, "status": "running", "started_at": "2026-10-16T09:00:00Z",
        "exit_code": None, "tags": {"ticket": "7"}}
STOPPED = {"id": RUN_ID, "status": "exited", "started_at": "2026-10-16T09:00:00Z",
           "finished_at": "2026-10-16T11:20:00Z", "exit_code": 0, "tags": {"ticket": "7"}}


def test_a_command_in_a_live_run_is_refused(home):
    write_run_json(home, LIVE)
    decision, reason = verdict(hook(enter(command='bash -lc "ls -la"'), home=home))
    assert decision == "deny"
    assert RUN_ID in reason
    assert "running" in reason


def test_entering_a_live_run_interactively_is_allowed(home):
    write_run_json(home, LIVE)
    out = hook(enter(), home=home)
    assert verdict(out)[0] is None
    assert "additionalContext" in out


def test_resuming_a_run_that_has_stopped_is_allowed(home):
    write_run_json(home, STOPPED)
    out = hook(enter(command="claude -p --resume 7df7926a --model opus"), home=home)
    assert verdict(out)[0] is None


def test_resuming_a_run_that_is_still_live_is_refused(home):
    write_run_json(home, LIVE)
    decision, _ = verdict(hook(enter(command="claude -p --resume 7df7926a"), home=home))
    assert decision == "deny"


def test_a_run_whose_prompt_run_has_finished_is_not_live(home):
    """Status can be left behind; a recorded exit means the prompt run is done."""
    write_run_json(home, dict(LIVE, exit_code=0))
    assert verdict(hook(enter(command="pytest -q"), home=home))[0] is None


def test_a_nested_prompt_run_record_is_read(home):
    write_run_json(home, dict(LIVE, prompt_run={"finished_at": "2026-10-16T11:20:00Z"}))
    assert verdict(hook(enter(command="pytest -q"), home=home))[0] is None


def test_a_run_with_no_run_json_is_not_second_guessed(home):
    run_dir(home)
    assert verdict(hook(enter(command="pytest -q"), home=home))[0] is None


def test_an_unreadable_run_json_is_not_second_guessed(home):
    (run_dir(home) / "run.json").write_text("{ truncated")
    assert verdict(hook(enter(command="pytest -q"), home=home))[0] is None


def test_the_call_is_found_even_behind_a_cd_into_the_sandbox_directory(home):
    write_run_json(home, LIVE)
    cmd = f"cd {home}/{CLI} && " + enter(command='bash -lc "ls"')
    decision, _ = verdict(hook(cmd, home=home))
    assert decision == "deny", "the call was read from the path in the cd, not the command"


# ---------------------------------------------------------------- never raising
def raw(payload):
    return subprocess.run([sys.executable, str(HOOK)], input=payload,
                          capture_output=True, text=True, timeout=120)


def test_garbage_on_stdin_exits_zero_and_says_nothing():
    p = raw("not json at all")
    assert (p.returncode, p.stdout.strip(), p.stderr.strip()) == (0, "", "")


@pytest.mark.parametrize("payload", [
    "{}",
    json.dumps({"tool_input": None}),
    json.dumps({"tool_input": {}}),
    json.dumps({"tool_input": {"command": None}}),
    # not a string: whatever the gate does with it, it must not become a traceback the
    # harness reads as a refusal
    json.dumps({"tool_input": {"command": ["git", "merge", BRANCH]}}),
    json.dumps({"tool_input": {"command": 17}}),
])
def test_a_payload_the_gate_cannot_read_exits_zero_and_says_nothing(payload):
    p = raw(payload)
    assert (p.returncode, p.stdout.strip(), p.stderr.strip()) == (0, "", "")


def test_an_unparseable_command_exits_zero():
    assert hook('git merge "unbalanced') == {}
