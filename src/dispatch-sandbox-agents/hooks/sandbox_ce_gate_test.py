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


def verified(out):
    """A merge the gate checked and allowed through.

    Asserted on the receipt, never on an empty output: a hook that crashed prints nothing
    and exits 0, so `== {}` reads a broken gate as a verified lifecycle."""
    assert out.get("permissionDecision") is None, out
    context = out.get("additionalContext", "")
    assert RUN_ID in context, f"the gate did not say it checked the run: {out}"
    return context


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


def test_a_versioned_interpreter_and_an_equals_model_are_still_counted():
    """`python3.11 .../agent-sandbox run` is the same run, and `--model=opus` the same cap."""
    ps = "\n".join([
        f"python3.11 /home/o/.local/bin/{CLI} run . --prompt-file /tmp/a.md --model opus",
        f"python3 /home/o/.local/bin/{CLI} run . --prompt-file /tmp/b.md --model=opus",
    ])
    assert gate.count_runs(ps) == (2, 2)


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
    # a pull is a fetch and a merge in one command, so it lands commits the same way
    (f"git pull sandbox {BRANCH}", (RUN_ID, BRANCH, None)),
    # the repository the command targets, however it was named
    (f"git --git-dir=/srv/repo/.git merge {BRANCH}", (RUN_ID, BRANCH, "/srv/repo/.git")),
    (f"git --work-tree=/srv/repo merge {BRANCH}", (RUN_ID, BRANCH, "/srv/repo")),
    (f"git --git-dir /srv/repo/.git merge {BRANCH}", (RUN_ID, BRANCH, "/srv/repo/.git")),
    # a statement boundary is a statement boundary whichever character made it
    (f"git status\ngit merge --ff-only {BRANCH}", (RUN_ID, BRANCH, None)),
    (f"cd /srv/repo\ngit merge --ff-only {BRANCH}", (RUN_ID, BRANCH, "/srv/repo")),
    (f"git log --oneline\ngit cherry-pick {BRANCH}\ngit status", (RUN_ID, BRANCH, None)),
])
def test_only_a_git_fetch_cherry_pick_or_merge_of_the_run_branch_counts(cmd, expected):
    assert gate.merge_target(cmd) == expected


def test_every_run_branch_in_the_command_is_found_not_just_the_first():
    other = BRANCH_PREFIX + "other-run-1234abcd"
    targets, blocked = gate.merge_plan(f"git merge {BRANCH} && git cherry-pick {other}")
    assert blocked is None
    assert [(t[0], t[1]) for t in targets] == [(RUN_ID, BRANCH), ("other-run-1234abcd", other)]


# A command can name a run branch somewhere the parser cannot reach: inside a command
# substitution, inside a nested shell, through xargs, or as a wildcard refspec that stands
# for several branches at once. The old single regex caught those by accident, because it
# read the whole command as text. Refusing is the only honest answer: the gate cannot tell
# which run's lifecycle to check.
@pytest.mark.parametrize("cmd", [
    f"git merge $(git rev-parse {BRANCH})",
    f"sh -c 'git merge {BRANCH}'",
    f"bash -lc \"git cherry-pick {BRANCH}\"",
    f"echo {BRANCH} | xargs -I@ git merge @",
    "git fetch ../clone 'refs/heads/" + BRANCH_PREFIX + "*:refs/heads/landed/*'",
    f"REF={BRANCH}; git merge $REF",
])
def test_a_run_branch_the_gate_cannot_resolve_is_refused(cmd, home):
    targets, blocked = gate.merge_plan(cmd)
    assert not targets
    assert blocked, "an unresolvable run branch beside a landing verb must block"
    decision, reason = verdict(hook(cmd, home=home))
    assert decision == "deny"
    assert "cannot" in reason or "could not" in reason


@pytest.mark.parametrize("cmd", [
    # the same shapes without a landing verb stay silent: nothing is being landed
    f"echo {BRANCH} | xargs -I@ git log @",
    f"git log --oneline $(git rev-parse {BRANCH})",
    f'git commit -m "merge {BRANCH} once it is reviewed"',
    f"cat /home/o/{CLI}/runs/{RUN_ID}/host-reviewed && git merge --ff-only release",
])
def test_an_unresolvable_name_without_a_landing_verb_is_not_refused(cmd, home):
    assert gate.merge_plan(cmd)[1] is None
    assert verdict(hook(cmd, home=home))[0] != "deny"


def test_a_sandbox_call_in_the_same_command_does_not_disarm_the_merge_gate(home):
    """The launch checklist used to be emitted first, and emitting ends the hook."""
    decision, _ = verdict(hook(f"{CLI} enter other-1234abcd -- true; git merge --ff-only {BRANCH}",
                               home=home))
    assert decision == "deny"
    decision, _ = verdict(hook(f"echo {CLI} run; git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"


def test_merely_naming_the_cli_is_not_a_launch():
    assert gate.sandbox_call(f"echo {CLI} run is how a dispatch starts") is None
    assert gate.sandbox_call(f"grep -rn '{CLI} enter' docs/") is None
    assert gate.sandbox_call(f"nohup {CLI} run . --new") == [CLI, "run", ".", "--new"]


def test_the_launch_check_reads_an_equals_form_flag(home, tmp_path):
    """`--prompt-file=P` is the same flag; the gate used to see no prompt file at all."""
    prompt = tmp_path / "p.md"
    prompt.write_text("do the thing\n")
    decision, reason = verdict(hook(f"{CLI} run . --new --prompt-file={prompt}", home=home))
    assert decision == "deny"
    assert "CE lifecycle" in reason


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
    verified(hook(f"git merge --ff-only {BRANCH}", home=home))


def test_the_launch_log_and_the_resumed_session_are_read_together(home):
    d = run_dir(home)
    (d / "stdout.log").write_text(transcript("compound-engineering:ce-work"))
    write_session(d, ["compound-engineering:ce-code-review"])
    verified(hook(f"git merge --ff-only {BRANCH}", home=home))


def test_a_resumed_run_that_skipped_the_review_is_still_refused(home):
    write_session(run_dir(home), ["compound-engineering:ce-work"])
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "ce-code-review" in reason
    assert "no transcript" not in reason, "the session jsonl was not read"


def test_a_run_that_used_the_builtin_code_review_is_told_so(home):
    """S1 of vibeset-audio-embed ran the built-in `code-review` twice and no CE review."""
    write_session(run_dir(home), ["engineering-router", "compound-engineering:ce-work",
                                  "code-review"])
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "built-in `code-review`" in reason
    assert "compound-engineering:ce-code-review" in reason


def test_an_archived_runs_session_jsonl_is_read(home):
    write_session(run_dir(home, archived=True), ["compound-engineering:ce-debug",
                                                 "compound-engineering:ce-code-review"])
    verified(hook(f"git cherry-pick {BRANCH}", home=home))


def test_a_record_the_run_could_point_outside_its_own_home_is_not_followed(home, tmp_path):
    """agent-home belongs to the run; a symlink out of it is not the run's own record."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "borrowed.jsonl").write_text(transcript("compound-engineering:ce-work",
                                                        "compound-engineering:ce-code-review"))
    d = run_dir(home)
    (d / "agent-home").mkdir()
    (d / "stdout.log").write_text(transcript("compound-engineering:ce-work"))
    (d / "agent-home" / "projects").symlink_to(elsewhere, target_is_directory=True)
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "ce-code-review" in reason


def test_a_record_far_larger_than_memory_is_still_judged(home):
    """The record is scanned for the lines that can name a skill, not loaded whole."""
    d = run_dir(home)
    p = d / "agent-home" / "claude" / "projects" / "-workspace"
    p.mkdir(parents=True)
    filler = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "x" * 2000}]}}) + "\n"
    with (p / "big.jsonl").open("w") as f:
        for _ in range(20000):                       # ~40 MB of lines naming no skill
            f.write(filler)
        f.write(skill_use("compound-engineering:ce-work") + "\n")
        f.write(skill_use("compound-engineering:ce-code-review") + "\n")
    assert verdict(hook(f"git merge --ff-only {BRANCH}", home=home))[0] is None


def test_an_unreadable_expectation_record_fails_closed(home):
    """A truncated expectation file used to raise, and a raising gate exits 0: a pass."""
    write_session(run_dir(home), ["compound-engineering:ce-work",
                                  "compound-engineering:ce-code-review"])
    write_run_json(home, {"id": RUN_ID, "tags": {"ticket": "7"}})
    expect = home / CLI / "ce-expect"
    expect.mkdir(parents=True)
    (expect / "ticket-7.json").write_text("{ truncated")
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "ce-plan" in reason


def test_an_archived_runs_expectation_and_tags_are_read(home):
    """The tags read used to look only under runs/, so an archived run lost its grading."""
    write_session(run_dir(home, archived=True), ["compound-engineering:ce-work",
                                                 "compound-engineering:ce-code-review"])
    (run_dir(home, archived=True) / "run.json").write_text(
        json.dumps({"id": RUN_ID, "tags": {"ticket": "7"}}))
    expect = home / CLI / "ce-expect"
    expect.mkdir(parents=True)
    (expect / "ticket-7.json").write_text(json.dumps({"plan_required": True,
                                                      "router_required": False}))
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "ce-plan" in reason


def test_a_run_with_no_record_at_all_is_refused(home):
    run_dir(home)
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "no record" in reason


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


@pytest.fixture(autouse=True)
def review_root(tmp_path, monkeypatch):
    """Every test reads ce-code-review records from its own directory, never the owner's
    real /tmp, so a review the owner ran cannot make a test pass."""
    root = tmp_path / "ce-review-root"
    root.mkdir()
    monkeypatch.setenv("CE_REVIEW_ROOT", str(root))
    return root


def record_review(root, sha, verdict="Ready with fixes", report=True, name="20261018-000000-ab"):
    run = root / "ce-code-review" / name
    run.mkdir(parents=True, exist_ok=True)
    (run / "metadata.json").write_text(json.dumps(
        {"run_id": name, "branch": BRANCH, "head_sha": sha, "verdict": verdict,
         "completed_at": "2026-10-18T00:00:00Z"}))
    if report:
        (run / "report.md").write_text("# review\n")
    return run


def test_the_reviewed_commit_is_accepted(home, repo, review_root):
    d, _, second = repo
    record_review(review_root, second)
    mark(home, second + "\n")
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "allow"
    assert second[:12] in reason


def test_an_ancestor_of_the_reviewed_commit_is_accepted(home, repo, review_root):
    """An older copy of the branch holds commits the review already covered."""
    d, _, second = repo
    record_review(review_root, second)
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


def test_an_empty_marker_is_refused(home, repo):
    """An empty marker names no commit and no review, so it would exempt everything."""
    d, _, _ = repo
    mark(home, "")
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "empty" in reason
    assert "host-reviewed" in reason


def test_a_marker_without_a_review_record_is_refused(home, repo):
    """A SHA in the marker is a claim; the ce-code-review record is the receipt."""
    d, _, second = repo
    mark(home, second)
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "no completed ce-code-review record" in reason


def test_a_review_of_a_different_commit_does_not_back_the_marker(home, repo, review_root):
    d, first, second = repo
    record_review(review_root, first)
    mark(home, second)
    decision, _ = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"


def test_a_not_ready_review_does_not_back_the_marker(home, repo, review_root):
    d, _, second = repo
    record_review(review_root, second, verdict="Not ready")
    mark(home, second)
    decision, reason = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"
    assert "Not ready" in reason


def test_a_review_that_never_wrote_its_report_does_not_count(home, repo, review_root):
    d, _, second = repo
    record_review(review_root, second, report=False)
    mark(home, second)
    decision, _ = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "deny"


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


def test_a_merge_outside_any_repo_is_refused(home, tmp_path):
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    mark(home, "cafe1234cafe1234cafe1234cafe1234cafe1234")
    decision, reason = verdict(hook(f"git merge --ff-only {BRANCH}", home=home, cwd=outside))
    assert decision == "deny"
    assert "git repository" in reason


def test_an_archived_runs_marker_still_counts(home, repo, review_root):
    d, _, second = repo
    record_review(review_root, second)
    mark(home, second, archived=True)
    decision, _ = verdict(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))
    assert decision == "allow"


def test_a_complete_lifecycle_needs_no_marker(home, repo):
    d, _, _ = repo
    write_session(run_dir(home), ["compound-engineering:ce-work",
                                  "compound-engineering:ce-code-review"])
    verified(hook(f"git -C {d} merge --ff-only {BRANCH}", home=home))


def test_a_fetch_is_accepted_before_the_branch_exists_in_the_target_repo(home, repo):
    """The fetch is what makes the ref resolvable, so demanding it already resolve is a
    dead end. Only the verbs that actually land commits are ancestry-checked."""
    d, _, second = repo
    git(d, "branch", "-D", BRANCH)
    mark(home, second)
    decision, reason = verdict(hook(f"git -C {d} fetch sandbox {BRANCH}", home=home))
    assert decision != "deny"
    assert second[:12] in reason or second[:12] in hook(f"git -C {d} fetch sandbox {BRANCH}",
                                                        home=home).get("additionalContext", "")


def test_a_cherry_pick_still_needs_the_ref_to_be_checkable(home, repo):
    d, _, second = repo
    git(d, "branch", "-D", BRANCH)
    mark(home, second)
    decision, reason = verdict(hook(f"git -C {d} cherry-pick {BRANCH}", home=home))
    assert decision == "deny"
    assert BRANCH in reason


def test_the_allow_is_not_handed_to_a_compound_command(home, repo, review_root):
    """An allow waves the whole Bash call through, so it is only ever given to a command
    that is nothing but the covered merge."""
    d, _, second = repo
    record_review(review_root, second)
    mark(home, second)
    out = hook(f"git -C {d} merge --ff-only {BRANCH} && rm -rf /srv/other", home=home)
    assert verdict(out)[0] is None, "the gate must not authorise what rides along"
    assert second[:12] in out.get("additionalContext", "")


def test_the_repo_is_taken_from_a_leading_cd(home, repo, review_root):
    d, _, second = repo
    record_review(review_root, second)
    mark(home, second)
    out = hook(f"cd {d} && git merge --ff-only {BRANCH}", home=home)
    assert verdict(out)[0] is None
    assert second[:12] in out.get("additionalContext", "")


@pytest.mark.parametrize("flag", ["--git-dir={d}/.git", "--work-tree={d}"])
def test_the_ancestry_answer_comes_from_the_repo_the_command_targets(home, repo, flag, tmp_path):
    """Asked in the wrong repository the question is meaningless: a commit absent here can
    be an ancestor there."""
    d, first, _ = repo
    mark(home, first)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    decision, reason = verdict(hook(f"git {flag.format(d=d)} merge --ff-only {BRANCH}",
                                    home=home, cwd=elsewhere))
    assert decision == "deny"
    assert "ancestor" in reason, f"the check did not reach {d}: {reason}"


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
    cmd = ('claude -p --resume 7df7926a --model opus "finish, then run '
           'compound-engineering:ce-code-review on the branch diff"')
    out = hook(enter(command=cmd), home=home)
    assert verdict(out)[0] is None


def test_a_resume_that_does_not_name_the_owed_review_is_refused(home):
    """The short name "ce-code-review" was resolved to the built-in `code-review` once."""
    write_run_json(home, STOPPED)
    cmd = 'claude -p --resume 7df7926a --model sonnet "continue, then run ce-code-review"'
    decision, reason = verdict(hook(enter(command=cmd), home=home))
    assert decision == "deny"
    assert "compound-engineering:ce-code-review" in reason


def test_a_resume_after_the_review_already_ran_needs_no_name(home):
    write_run_json(home, STOPPED)
    write_session(run_dir(home), ["compound-engineering:ce-work",
                                  "compound-engineering:ce-code-review"])
    out = hook(enter(command='claude -p --resume 7df7926a "fix the last test"'), home=home)
    assert verdict(out)[0] is None


def test_a_non_claude_command_after_the_run_stopped_is_not_a_resume(home):
    write_run_json(home, STOPPED)
    assert verdict(hook(enter(command="pytest -q"), home=home))[0] is None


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


@pytest.mark.parametrize("record", [
    {"status": "running"},
    {"state": "running"},
    {"phase": "starting"},
    {"status": "RUNNING"},
    {"status": "running", "finished_at": None},
    {"status": "running", "exit_code": None},
    {"status": "running", "prompt_run": {"started_at": "2026-10-16T09:00:00Z"}},
])
def test_the_live_run_guard_reads_each_spelling_of_running(home, record):
    """run.json belongs to agent-sandbox, so the guard accepts its synonyms. Every one of
    them is tested, or a renamed field would make the guard dead code silently."""
    write_run_json(home, dict(record, id=RUN_ID))
    assert verdict(hook(enter(command="pytest -q"), home=home))[0] == "deny"


@pytest.mark.parametrize("record", [
    {"status": "exited", "exit_code": 0},
    {"status": "running", "ended_at": "2026-10-16T11:20:00Z"},
    {"status": "running", "completed_at": "2026-10-16T11:20:00Z"},
    {"status": "running", "returncode": 0},
    {"status": "running", "prompt_run": {"finished_at": "2026-10-16T11:20:00Z"}},
    {"status": "done"},
    {"status": "oom"},
])
def test_a_recorded_finish_in_any_spelling_releases_the_guard(home, record):
    write_run_json(home, dict(record, id=RUN_ID))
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


def test_a_skill_call_far_into_a_long_transcript_line_is_still_read(home):
    """Real transcripts put the Skill call after long reasoning text on the same line."""
    d = run_dir(home) / "agent-home" / "claude" / "projects" / "-workspace"
    d.mkdir(parents=True, exist_ok=True)
    long_line = json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": "x" * 20000},
        {"type": "tool_use", "name": "Skill",
         "input": {"skill": "compound-engineering:ce-code-review", "args": ""}}]}})
    (d / "s.jsonl").write_text("\n".join([skill_use("compound-engineering:ce-work"), long_line]) + "\n")
    context = verified(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert "ce-code-review" in context


def test_an_archived_runs_gzipped_session_record_is_read(home):
    """`agent-sandbox rm` gzips session transcripts into the archive."""
    import gzip
    d = run_dir(home, archived=True) / "agent-home" / "claude" / "projects" / "-workspace"
    d.mkdir(parents=True, exist_ok=True)
    with gzip.open(d / "7df7926a.jsonl.gz", "wt") as f:
        f.write(transcript("compound-engineering:ce-work", "compound-engineering:ce-code-review"))
    context = verified(hook(f"git merge --ff-only {BRANCH}", home=home))
    assert "ce-code-review" in context


# ---------------------------------------------------------------- runs seeded with the guard
# A run seeded with ce_lifecycle_guard.py copies every completed ce-code-review record into
# its agent home. For those runs, naming the review skill is not enough: S5 of
# vibeset-audio-embed invoked it, ran the reviewers by hand, and left no record.
def guarded_run(home, skills=("compound-engineering:ce-work", "compound-engineering:ce-code-review")):
    d = run_dir(home)
    hooks = d / "agent-home" / "claude" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "ce_lifecycle_guard.py").write_text("# guard\n")
    (d / "stdout.log").write_text(transcript(*skills))
    return d


def branch_ahead(d):
    """Add one commit to the run branch that main does not have; return its SHA."""
    git(d, "checkout", "-q", BRANCH)
    (d / "c.txt").write_text("c\n")
    git(d, "add", "c.txt")
    git(d, "commit", "-q", "-m", "run work")
    sha = git(d, "rev-parse", "HEAD")
    git(d, "checkout", "-q", "-")
    return sha


def run_record(d, sha, verdict="Ready with fixes", report=True, name="20261018-010000-cd"):
    rec = d / "agent-home" / "claude" / "ce-review-records" / name
    rec.mkdir(parents=True, exist_ok=True)
    (rec / "metadata.json").write_text(json.dumps({"head_sha": sha, "verdict": verdict}))
    if report:
        (rec / "report.md").write_text("# review\n")


def test_a_guarded_run_with_a_covering_record_is_verified(home, repo):
    d_repo, _, _ = repo
    tip = branch_ahead(d_repo)
    run_record(guarded_run(home), tip)
    context = verified(hook(f"git -C {d_repo} cherry-pick main..{BRANCH}", home=home))
    assert tip[:12] in context


def test_a_guarded_run_that_only_named_the_review_is_refused(home, repo):
    d_repo, _, _ = repo
    branch_ahead(d_repo)
    guarded_run(home)
    decision, reason = verdict(hook(f"git -C {d_repo} cherry-pick main..{BRANCH}", home=home))
    assert decision == "deny"
    assert "no completed ce-code-review record" in reason


def test_a_guarded_runs_review_of_already_landed_commits_does_not_count(home, repo):
    d_repo, _, second = repo
    branch_ahead(d_repo)
    run_record(guarded_run(home), second)
    decision, reason = verdict(hook(f"git -C {d_repo} cherry-pick main..{BRANCH}", home=home))
    assert decision == "deny"
    assert "brings in" in reason


def test_a_guarded_runs_not_ready_review_is_refused(home, repo):
    d_repo, _, _ = repo
    tip = branch_ahead(d_repo)
    run_record(guarded_run(home), tip, verdict="Not ready")
    decision, reason = verdict(hook(f"git -C {d_repo} cherry-pick main..{BRANCH}", home=home))
    assert decision == "deny"
    assert "Not ready" in reason


def test_a_guarded_runs_record_without_a_report_is_refused(home, repo):
    d_repo, _, _ = repo
    tip = branch_ahead(d_repo)
    run_record(guarded_run(home), tip, report=False)
    assert verdict(hook(f"git -C {d_repo} cherry-pick main..{BRANCH}", home=home))[0] == "deny"


def test_a_run_seeded_before_the_guard_is_judged_on_its_transcript(home, repo):
    d_repo, _, _ = repo
    branch_ahead(d_repo)
    (run_dir(home) / "stdout.log").write_text(
        transcript("compound-engineering:ce-work", "compound-engineering:ce-code-review"))
    verified(hook(f"git -C {d_repo} cherry-pick main..{BRANCH}", home=home))
