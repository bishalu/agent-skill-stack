#!/usr/bin/env python3
"""CE lifecycle guard, inside a sandbox (PreToolUse and Stop hooks of the sandbox's own Claude).

The host merge gate (sandbox_ce_gate.py) judges a run only after it has finished, so a run
that announces "now invoking ce-work" and then writes the code itself is caught only when
there is nothing left to do but review it on the host. S5 (vibeset-audio-embed-c756f614)
did exactly that. This guard moves the check to where the drift happens.

It is active only in a session whose prompt carries the CE lifecycle block (the marker
`CE lifecycle (mandatory`), so interactive shells and milestone runs are left alone.

- PreToolUse Write, Edit, MultiEdit, NotebookEdit: a path inside the workspace is refused
  until the session has invoked `compound-engineering:ce-work` or `compound-engineering:ce-debug`.
  `docs/plans/` stays writable, because ce-plan writes and commits the plan before building.
- PreToolUse Bash: `git commit` is refused until then, unless every staged path and every
  path the command adds is under `docs/plans/`.
- Stop: a session that has built something (commits since it started, or uncommitted
  changes outside `docs/plans/`) may not end until it has invoked ce-work (or ce-debug)
  and a completed ce-code-review covers its commits. Completed means the review's own run
  record: metadata.json naming a reviewed head that is one of this session's commits, a
  report.md or review.json beside it, and a verdict other than "Not ready". Reviewer agents
  dispatched by hand leave no such record. The stop is refused at most MAX_BLOCKS times,
  after which the host gate decides.

Every completed review record is copied to ~/.claude/ce-review-records/<review-run>/ so the
host merge gate can read it after the container, and its /tmp, are gone.

A guard that crashes allows the call: the host merge gate is still there behind it.
"""

import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

LIFECYCLE_MARKER = "CE lifecycle (mandatory"
BUILD_SKILLS = ("compound-engineering:ce-work", "compound-engineering:ce-debug")
REVIEW_SKILL = "compound-engineering:ce-code-review"
PLAN_PREFIX = "docs/plans/"
MAX_BLOCKS = 3
RECORD_FILES = ("metadata.json", "report.md", "review.json")
EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
SKILL_USE = re.compile(r'"skill":\s*"([^"\\]{1,200})"')
GIT_COMMIT = re.compile(r"\bgit\b(?:\s+(?:-C\s+\S+|-c\s+\S+|--?[A-Za-z][\w-]*(?:=\S+)?))*\s+commit\b")
GIT_ADD = re.compile(r"\bgit\b(?:\s+(?:-C\s+\S+|-c\s+\S+|--?[A-Za-z][\w-]*(?:=\S+)?))*\s+add\b([^;&|]*)")


def claude_home():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


def workspace():
    return os.environ.get("CE_GUARD_WORKSPACE", "/workspace")


def review_roots():
    override = os.environ.get("CE_REVIEW_ROOT")
    if override:
        return [override]
    uid = os.getuid()
    roots = [f"/tmp/compound-engineering-{uid}"]
    if os.environ.get("TMPDIR"):
        roots.append(os.path.join(os.environ["TMPDIR"], f"compound-engineering-{uid}"))
    return roots


def emit(obj):
    print(json.dumps(obj))
    sys.exit(0)


def deny(reason):
    emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                 "permissionDecision": "deny",
                                 "permissionDecisionReason": reason}})


def transcripts(path):
    """The session's transcript, plus the parent session's when this is a subagent."""
    found = []
    if path:
        found.append(path)
        if f"{os.sep}subagents{os.sep}" in path:
            found.append(path.split(f"{os.sep}subagents{os.sep}")[0] + ".jsonl")
    return [p for p in found if os.path.isfile(p)]


def session_facts(paths):
    """(lifecycle, skills): whether the prompt carries the block, and every skill invoked."""
    lifecycle, skills = False, set()
    for path in paths:
        try:
            with open(path, errors="ignore") as f:
                for line in f:
                    if not lifecycle and LIFECYCLE_MARKER in line and '"user"' in line:
                        lifecycle = True
                    if '"skill"' in line and '"tool_use"' in line:
                        skills.update(SKILL_USE.findall(line))
        except OSError:
            continue
    return lifecycle, skills


def git(cwd, *args):
    try:
        p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=15)
    except Exception:
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def state_path(session):
    return os.path.join(claude_home(), "ce-guard", f"{session or 'unknown'}.json")


def load_state(session):
    try:
        with open(state_path(session)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(session, state):
    path = state_path(session)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(state, f)


def remember_base(session, cwd):
    """The commit the session started from, recorded on its first guarded call."""
    state = load_state(session)
    if not state.get("base"):
        head = git(cwd, "rev-parse", "HEAD")
        if head:
            state["base"] = head
            save_state(session, state)
    return state


def in_workspace(path, cwd):
    """The workspace-relative path, or None for a path outside the workspace."""
    if not path:
        return None
    full = os.path.realpath(os.path.join(cwd, path))
    root = os.path.realpath(workspace())
    if full == root or not full.startswith(root + os.sep):
        return None
    return os.path.relpath(full, root)


def built(skills):
    return any(s in skills for s in BUILD_SKILLS)


BUILD_FIRST = ("Invoke the Skill tool with `compound-engineering:ce-work` (or "
               "`compound-engineering:ce-debug` for a diagnosis) before writing code. The CE "
               "lifecycle in your prompt names ce-work as the build owner, and announcing it "
               "does not invoke it. Only `docs/plans/` is writable before then, for ce-plan.")


def guard_edit(tool, tool_input, cwd, skills):
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    rel = in_workspace(path, cwd)
    if rel is None or rel.startswith(PLAN_PREFIX) or built(skills):
        return
    deny(f"Refused {tool} of {rel}: this session has not invoked ce-work yet. {BUILD_FIRST}")


def added_paths(command):
    paths = []
    for m in GIT_ADD.finditer(command):
        try:
            words = shlex.split(m.group(1))
        except ValueError:
            return None
        if any(w in ("-A", "--all", ".", "-u", "--update") for w in words):
            return None
        paths += [w for w in words if not w.startswith("-")]
    return paths


def guard_commit(command, cwd, skills):
    if not GIT_COMMIT.search(command) or built(skills):
        return
    added = added_paths(command)
    staged = git(cwd, "diff", "--cached", "--name-only")
    commit_all = re.search(r"\bcommit\b[^;&|]*\s-(?:[A-Za-z]*a[A-Za-z]*|-all)\b", command)
    plan_only = (added is not None and staged is not None and not commit_all
                 and all(p.startswith(PLAN_PREFIX) for p in added + staged.splitlines() if p))
    if not plan_only:
        deny(f"Refused `git commit`: this session has not invoked ce-work yet, and only a "
             f"plan under {PLAN_PREFIX} may be committed before it. {BUILD_FIRST}")


def sync_records():
    """Copy every completed ce-code-review record into the persistent agent home."""
    dest_root = os.path.join(claude_home(), "ce-review-records")
    for root in review_roots():
        for meta in glob.glob(os.path.join(root, "ce-code-review", "*", "metadata.json")):
            run = os.path.dirname(meta)
            dest = os.path.join(dest_root, os.path.basename(run))
            os.makedirs(dest, exist_ok=True)
            for name in RECORD_FILES:
                src = os.path.join(run, name)
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(dest, name))
    return dest_root


def covering_review(cwd, base):
    """(ok, why): a completed review record whose reviewed head is one of this session's commits."""
    dest_root = sync_records()
    head = git(cwd, "rev-parse", "HEAD")
    not_ready = None
    for meta in sorted(glob.glob(os.path.join(dest_root, "*", "metadata.json"))):
        try:
            with open(meta) as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        run = os.path.dirname(meta)
        sha = str(data.get("head_sha") or "")
        if not sha or not any(os.path.isfile(os.path.join(run, n)) for n in ("report.md", "review.json")):
            continue
        if git(cwd, "merge-base", "--is-ancestor", sha, head or "HEAD") is None:
            continue
        if base and git(cwd, "merge-base", "--is-ancestor", sha, base) is not None:
            continue   # reviewed before this session committed anything
        if str(data.get("verdict") or "").strip().lower() == "not ready":
            not_ready = os.path.basename(run)
            continue
        return True, os.path.basename(run)
    if not_ready:
        return False, (f"the ce-code-review {not_ready} said Not ready. Fix what it confirmed, "
                       f"commit, and run {REVIEW_SKILL} again")
    return False, (f"no completed {REVIEW_SKILL} record covers this session's commits. Invoke "
                   f"the Skill tool with `{REVIEW_SKILL}` (not the built-in `code-review`, and "
                   f"not reviewer agents dispatched by hand) and let it finish: it writes "
                   f"metadata.json and report.md under /tmp/compound-engineering-<uid>/"
                   f"ce-code-review/, which is the record the merge gate reads")


def has_built(cwd, base):
    head = git(cwd, "rev-parse", "HEAD")
    if base and head and head != base:
        return True
    status = git(cwd, "status", "--porcelain")
    if not status:
        return False
    return any(not line[3:].startswith(PLAN_PREFIX) for line in status.splitlines())


def guard_stop(payload, cwd, skills, session):
    state = load_state(session)
    base = state.get("base")
    if not has_built(cwd, base):
        return
    problems = []
    if not built(skills):
        problems.append("it never invoked `compound-engineering:ce-work` (or ce-debug), the "
                        "build owner the router named; invoke it now so its verification and "
                        "finishing checks run over the work")
    ok, why = covering_review(cwd, base)
    if not ok:
        problems.append(why)
    if not problems:
        return
    blocks = int(state.get("stop_blocks", 0))
    if blocks >= MAX_BLOCKS:
        return
    state["stop_blocks"] = blocks + 1
    save_state(session, state)
    emit({"decision": "block",
          "reason": ("CE lifecycle guard: this run cannot finish yet, because "
                     + "; and ".join(problems) + ". If you are stopping on a blocker you "
                     "recorded under `## Blockers`, say so and stop again.")})


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    try:
        event = payload.get("hook_event_name") or ""
        cwd = payload.get("cwd") or os.getcwd()
        session = payload.get("session_id") or ""
        lifecycle, skills = session_facts(transcripts(payload.get("transcript_path") or ""))
        if not lifecycle:
            sys.exit(0)
        if event == "PreToolUse":
            remember_base(session, cwd)
            tool = payload.get("tool_name") or ""
            tool_input = payload.get("tool_input") or {}
            if tool in EDIT_TOOLS:
                guard_edit(tool, tool_input, cwd, skills)
            elif tool == "Bash":
                guard_commit(tool_input.get("command") or "", cwd, skills)
        elif event == "Stop":
            guard_stop(payload, cwd, skills, session)
    except SystemExit:
        raise
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
