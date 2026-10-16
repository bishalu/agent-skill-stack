#!/usr/bin/env python3
"""PreToolUse(Bash) gate for agent-sandbox runs: the Compound Engineering lifecycle, enforced.

At launch (`agent-sandbox run ... --prompt-file P [--arg TICKET=NN]`):
  - DENY unless the prompt carries the CE lifecycle block (ce-plan when the spec is thin,
    ce-work always, ce-code-review before the signal).
  - DENY a mount of ~/.aws or any .env, and an Opus launch that would exceed the Opus cap.
  - Grade the spec (ticket + plan unit, or the job prompt itself) as detailed or thin and
    record what the run owes in ~/agent-sandbox/ce-expect/<ticket-or-prompt>.json.
  - Otherwise allow, with the dispatch checklist and the spec verdict as context.
While a run works (`agent-sandbox enter <id> -- <cmd>`):
  - DENY when run.json says the run is still running and its prompt run has not finished:
    entering with a command overwrites the run's status record. Interactive enter passes,
    and so does `claude -p --resume` once the run has stopped.
At merge (a git fetch, cherry-pick or merge whose ref is agent-sandbox/<id>):
  - DENY unless the run's record shows ce-work and ce-code-review, plus ce-plan when its
    spec was graded thin. The record is stdout.log and every session jsonl under the run's
    agent-home, which is where a resumed run writes instead.
  - ~/agent-sandbox/runs/<id>/host-reviewed is the host's own review. It holds the commit
    that was reviewed, and only that commit or an ancestor of it is accepted.
Every other command passes through silently, and any internal error exits 0 in silence.

Installed by `scripts/install.sh --hooks` in the agent-skill-stack repo. Tested by
sandbox_ce_gate_test.py next to this file. Stdlib only, by design: it runs on every Bash
call the owner makes.
"""
import glob, gzip, hashlib, json, os, re, shlex, subprocess, sys

OPUS_CAP = 4
HOME = os.path.expanduser("~")
SANDBOX = os.path.join(HOME, "agent-sandbox")
EXPECT_DIR = os.path.join(SANDBOX, "ce-expect")
LIFECYCLE_MARKER = "CE lifecycle (mandatory"
REQUIRED_IN_PROMPT = ("engineering-router", "compound-engineering:ce-plan", "compound-engineering:ce-work", "compound-engineering:ce-code-review")

CHECKLIST = """dispatch-sandbox-agents applies. If that skill is not loaded in this session, load it (Skill tool: dispatch-sandbox-agents) first.
1. One unit per run; the prompt states objective, output, tools/sources and boundaries.
2. CE lifecycle in the prompt, owned by engineering-router (the run's first action): ce-plan first when the spec is thin, ce-work (or ce-debug) always, ce-code-review before the signal, ce-compound for costly lessons.
3. Model/effort from the skill's table; at most {cap} Opus runs at once machine-wide (now running: {opus} Opus of {running} sandboxes).
4. One scoped credential per run, mounted read-only; never ~/.aws or a .env; verify scope with a clean env.
5. Launch from a plain clone, never a worktree; reserved mount targets (e.g. /run/secrets) are refused.
6. After it finishes: the merge gate checks the transcript for the CE lifecycle; cherry-pick only the run's own commits, verify, sandbox-harvest, ce-compound, agent-sandbox rm.
7. Never run a host /login while a sandbox is running."""


MERGE_VERBS = ("fetch", "cherry-pick", "merge")
# A run id is a slug and eight hex digits. No slash, so a path that happens to hold one
# (`.../runs/<id>/host-reviewed`) cannot be read as the id itself.
RUN_ID = r"[A-Za-z0-9._-]*[A-Za-z0-9._]-[0-9a-f]{8}"
# `agent-sandbox/<id>`, or any form git would resolve to it: a remote-tracking name, a
# short remote-qualified name, or a full ref path.
BRANCH = re.compile(r"(?:refs/heads/|refs/remotes/[^/]+/|[A-Za-z0-9._-]+/)?"
                    r"agent-sandbox/(" + RUN_ID + r")")
# git's own options, the ones that take a separate value, skipped when looking for the
# subcommand. `-C` is kept: it says which repository the command targets.
GIT_VALUE_OPTS = ("-c", "--exec-path", "--git-dir", "--work-tree", "--namespace",
                  "--config-env", "--super-prefix")
SHELL_OPERATORS = "();<>|&"


def out(decision=None, reason=None, context=None):
    spec = {"hookEventName": "PreToolUse"}
    if decision:
        spec["permissionDecision"] = decision
        spec["permissionDecisionReason"] = reason
    if context:
        spec["additionalContext"] = context
    print(json.dumps({"hookSpecificOutput": spec}))
    sys.exit(0)


# Count the agent-sandbox process itself, not the shells that launched it (each run shows up
# once as `bash -c ... agent-sandbox run ...` and once as `python3 .../agent-sandbox run ...`).
OWN_PROCESS = re.compile(r"^(\S*python3?\s+)?\S*/?agent-sandbox (run|enter)\b")


def count_runs(ps):
    """(opus, running) from `ps -eo args` output. Pure, so the counting has a test."""
    runs = [l for l in ps.splitlines() if OWN_PROCESS.match(l)
            and (("--prompt-file" in l) or ("enter" in l.split()[:3] and "claude -p" in l))]
    opus = sum(1 for l in runs if re.search(r"--model\s+(opus|claude-opus)", l))
    return opus, len(runs)


def running_counts():
    try:
        ps = subprocess.run(["ps", "-ww", "-eo", "args"], capture_output=True, text=True, timeout=5).stdout  # -ww: no width cut, or --model is lost
    except Exception:
        return 0, 0
    return count_runs(ps)


def simple_commands(cmd):
    """A shell command as one argv list per simple command, operators dropped.

    shlex with punctuation_chars keeps quoting intact, so a branch name inside a commit
    message stays one token of a `git commit` and never looks like a ref argument.
    """
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        tokens = cmd.split()   # unbalanced quotes: this will not run as written either
    argvs, cur = [], []
    for t in tokens:
        if t and all(c in SHELL_OPERATORS for c in t):
            if cur:
                argvs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        argvs.append(cur)
    return argvs


def git_calls(cmd):
    """(repo, subcommand, args) for each git invocation, repo from `-C` or a leading `cd`."""
    calls, cd_to = [], None
    for argv in simple_commands(cmd):
        if argv[0] == "cd" and len(argv) > 1:
            cd_to = argv[1]
            continue
        i = 0
        while i < len(argv) and (argv[i] in ("env", "sudo", "nohup", "time", "command", "xargs")
                                 or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", argv[i])):
            i += 1
        if i >= len(argv) or os.path.basename(argv[i]) != "git":
            continue
        repo, i = cd_to, i + 1
        while i < len(argv):
            t = argv[i]
            if t in ("-C",) and i + 1 < len(argv):
                repo = argv[i + 1]
                i += 2
            elif t in GIT_VALUE_OPTS and i + 1 < len(argv):
                i += 2
            elif t.startswith("-"):
                i += 1
            else:
                break
        if i < len(argv):
            calls.append((repo, argv[i], argv[i + 1:]))
    return calls


def refs_in(arg):
    """The ref names inside one git argument: a refspec, a range, or a revision suffix."""
    return [p for p in re.split(r"\.\.\.?|[:^~@]", arg.lstrip("+")) if p]


def merge_target(cmd):
    """(run_id, ref, repo) when this command fetches, cherry-picks or merges a run branch.

    Only the three subcommands that move a run's commits into the host's tree count. A
    branch name in a commit message, a `git log` of it, or a path under `runs/<id>/` is
    not a merge, and the id is never read out of a path.
    """
    for repo, verb, args in git_calls(cmd):
        if verb not in MERGE_VERBS:
            continue
        for a in args:
            if a == "--" or a.startswith("-"):
                continue
            for piece in refs_in(a):
                m = BRANCH.fullmatch(piece)
                if m:
                    return m.group(1), piece, repo
    return None


def spec_is_detailed(prompt_text, ticket_text, plan_text):
    """Detailed = an implementer can code against it without planning first."""
    if ticket_text:
        unit = re.search(r"\*\*Plan units?:\*\*\s*([^\n]+)", ticket_text)
        if unit and plan_text:
            ids = re.findall(r"U\d+[a-z]?", unit.group(1))
            for uid in ids:
                m = re.search(rf"^### {re.escape(uid)}\. .*?(?=^### |\Z)", plan_text, re.S | re.M)
                if m and all(k in m.group(0) for k in ("**Files:**", "**Approach:**")) and (
                        "**Test scenarios:**" in m.group(0) or "Test expectation" in m.group(0)):
                    return True, f"plan unit {uid} has Files, Approach and test scenarios"
        boxes = len(re.findall(r"^- \[[ x]\]", ticket_text, re.M))
        files = len(re.findall(r"`[\w./-]+/[\w./-]+`", ticket_text))
        if boxes >= 3 and files >= 2:
            return True, f"ticket has {boxes} acceptance criteria and names {files} files"
        return False, "ticket lacks a planned unit (Files/Approach/tests) and concrete criteria"
    steps = len(re.findall(r"^\s*\d+\.\s", prompt_text, re.M))
    if "Done means" in prompt_text and "Leave behind" in prompt_text and steps >= 3:
        return True, f"job prompt states done-means, leave-behind and {steps} numbered steps"
    return False, "job prompt lacks done-means, leave-behind or concrete steps"


def gate_launch(cmd, tokens):
    if "--prompt-file" not in tokens:
        return  # interactive or one-shot command, not an agent run
    pf = tokens[tokens.index("--prompt-file") + 1]
    cwd_match = re.search(r"cd\s+(\S+)\s*&&", cmd)
    base = os.path.expanduser(cwd_match.group(1)) if cwd_match else os.getcwd()
    pf_path = pf if os.path.isabs(pf) else os.path.join(base, pf)
    try:
        prompt = open(os.path.expanduser(pf_path)).read()
    except OSError:
        out("deny", f"Cannot read --prompt-file {pf_path} to check its CE lifecycle block.")
    problems = []
    if LIFECYCLE_MARKER not in prompt or not all(s in prompt for s in REQUIRED_IN_PROMPT):
        problems.append("the prompt lacks the CE lifecycle block (marker 'CE lifecycle (mandatory' naming compound-engineering:ce-plan, ce-work and ce-code-review)")
    for i, t in enumerate(tokens):
        if t == "--mount" and i + 1 < len(tokens):
            src = os.path.expanduser(tokens[i + 1].split(":")[0])
            if src.rstrip("/") == os.path.join(HOME, ".aws") or src.endswith(".env") or "/.env" in src:
                problems.append(f"mount of {src} (never mount ~/.aws or a .env; mint a scoped token)")
    model = tokens[tokens.index("--model") + 1] if "--model" in tokens else ""
    opus, running = running_counts()
    if "opus" in model and opus >= OPUS_CAP:
        problems.append(f"{opus} Opus runs already running; cap is {OPUS_CAP}")
    if problems:
        out("deny", "Sandbox launch refused: " + "; ".join(problems) + ".")
    ticket = next((a.split("=", 1)[1] for i, a in enumerate(tokens) if tokens[i - 1] == "--arg" and a.startswith("TICKET=")), None)
    ticket_text = plan_text = ""
    if ticket:
        repo = base
        for cand in glob.glob(os.path.join(repo, ".scratch", "*", "issues", f"{ticket}-*.md")):
            ticket_text = open(cand).read()
            pm = re.search(r"`(docs/plans/[^`]+\.md)`", ticket_text)
            if pm and os.path.exists(os.path.join(repo, pm.group(1))):
                plan_text = open(os.path.join(repo, pm.group(1))).read()
            break
    detailed, why = spec_is_detailed(prompt, ticket_text, plan_text)
    key = f"ticket-{ticket}" if ticket else "prompt-" + hashlib.sha1(prompt.encode()).hexdigest()[:12]
    os.makedirs(EXPECT_DIR, exist_ok=True)
    json.dump({"key": key, "plan_required": not detailed, "router_required": True, "why": why, "prompt_file": pf_path},
              open(os.path.join(EXPECT_DIR, key + ".json"), "w"))
    verdict = (f"Spec graded DETAILED ({why}): the run may start at ce-work." if detailed
               else f"Spec graded THIN ({why}): the run MUST run ce-plan before ce-work; the merge gate will check.")
    out(context=CHECKLIST.format(cap=OPUS_CAP, opus=opus, running=running) + "\n" + verdict)


def run_dirs(run_id):
    return (os.path.join(SANDBOX, "runs", run_id), os.path.join(SANDBOX, "archive", run_id))


def read_text(path):
    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rt", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def sandbox_call(cmd):
    """The argv of an `agent-sandbox run|enter` call, found as a token rather than a substring.

    `cd ~/agent-sandbox && agent-sandbox enter ...` used to be read from the first
    occurrence of the name in the string, which is the path in the `cd`, and the call
    itself was missed.
    """
    for argv in simple_commands(cmd):
        for i, t in enumerate(argv[:-1]):
            if os.path.basename(t) == "agent-sandbox" and argv[i + 1] in ("run", "enter"):
                return argv[i:]
    return None


def read_run_json(run_id):
    for base in run_dirs(run_id):
        path = os.path.join(base, "run.json")
        if os.path.exists(path):
            try:
                info = json.loads(read_text(path))
            except ValueError:
                return {}
            return info if isinstance(info, dict) else {}
    return {}


FINISH_KEYS = ("finished_at", "ended_at", "completed_at", "exited_at", "finished",
               "exit_code", "returncode")


def has_finished(record):
    # Identity, not `in (None, "", False)`: a clean `"exit_code": 0` equals False and would
    # read as no exit recorded at all.
    for key in FINISH_KEYS:
        value = record.get(key)
        if value is None or value is False or value == "":
            continue
        return True
    return False


def run_is_live(info):
    """run.json says the run is running and records no finish for its prompt run."""
    status = str(info.get("status") or info.get("state") or info.get("phase") or "").lower()
    if status not in ("running", "starting", "launching", "live"):
        return False
    prompt = info.get("prompt_run") or info.get("prompt") or {}
    if isinstance(prompt, dict) and has_finished(prompt):
        return False
    return not has_finished(info)


def gate_enter(argv):
    """`enter <id> -- <cmd>` while the prompt run is still working corrupts the run.

    Interactive `enter <id>` has nothing to overwrite and passes. A resume is the normal
    way to finish an unfinished lifecycle, so it passes too, once the run has stopped.
    """
    run_id, command = None, []
    for i, t in enumerate(argv[2:]):
        if t == "--":
            command = argv[2 + i + 1:]
            break
        if run_id is None and not t.startswith("-"):
            run_id = t
    if not run_id or not command:
        return
    info = read_run_json(run_id)
    if not run_is_live(info):
        return
    out("deny", f"Refused: run {run_id} is still running and its prompt run has recorded no "
                f"finish, so entering it with a command would overwrite the run's own status "
                f"record and can leave the run unreadable. Watch it with `agent-sandbox status "
                f"{run_id}` or read its log, and once it has stopped, resume it with "
                f"`claude -p --resume <session>` if it stopped early.")


def transcript_text(run_id):
    """Everything the run recorded, or None when it recorded nothing.

    Two places, because a run has two ways to be driven. A launch with --prompt-file
    writes stdout.log. A resume (`enter <id> -- claude -p --resume <session>`) writes to
    the session jsonl under the run's own agent-home instead, so a merge judged on
    stdout.log alone cannot see the lifecycle a resumed run completed.
    """
    chunks = []
    for base in run_dirs(run_id):
        for name in ("stdout.log", "stdout.log.gz"):
            path = os.path.join(base, name)
            if os.path.exists(path):
                chunks.append(read_text(path))
        home = os.path.join(base, "agent-home")
        for path in sorted(glob.glob(os.path.join(home, "**", "*.jsonl"), recursive=True)):
            chunks.append(read_text(path))
    return "\n".join(chunks) if chunks else None


def host_review(run_id):
    """(found, text) of the run's host-reviewed marker. The text is the reviewed commit."""
    for base in run_dirs(run_id):
        path = os.path.join(base, "host-reviewed")
        if os.path.exists(path):
            return True, read_text(path).strip()
    return False, ""


def git_run(repo, *args):
    try:
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                              timeout=15)
    except Exception:
        return None


def reviewed_covers(sha, ref, repo):
    """(ok, why): is `ref` the reviewed commit, or an ancestor of it, in the target repo?

    Fail closed. A repository or a ref the check cannot resolve is an unknown answer, not
    a yes, because the marker's whole job is to say which commits a human has read.
    """
    where = os.path.expanduser(repo) if repo else os.getcwd()
    probe = git_run(where, "rev-parse", "--git-dir")
    if probe is None or probe.returncode != 0:
        return False, (f"the marker reviewed {sha[:12]}, but {where} is not a git repository, so "
                       f"the repository this command targets could not be determined and the "
                       f"commit being landed cannot be checked against the reviewed one")
    for name in (ref, sha):
        found = git_run(where, "rev-parse", "--verify", "--quiet", name + "^{commit}")
        if found is None or found.returncode != 0:
            return False, (f"the marker reviewed {sha[:12]}, but {name} is not a commit in "
                           f"{where}, so ancestry cannot be checked there. Review the run in a "
                           f"checkout that has both, and write that commit into the marker")
    ancestor = git_run(where, "merge-base", "--is-ancestor", ref, sha)
    if ancestor is not None and ancestor.returncode == 0:
        return True, f"{ref} is {sha[:12]} or an ancestor of it"
    return False, (f"{ref} is neither {sha[:12]} nor an ancestor of it, so this would land "
                   f"commits the review never saw")


def gate_marker(run_id, sha, ref, repo):
    """The host-reviewed marker, which is an exemption and so is checked harder than one."""
    marker = os.path.join(SANDBOX, "runs", run_id, "host-reviewed")
    if not sha:
        out("allow", f"Merge allowed by the legacy empty host-reviewed marker for {run_id}. "
                     f"WARNING: an empty marker names no commit, so it exempts every commit the "
                     f"run has made since the review. Write the reviewed commit's SHA into "
                     f"{marker} instead, and this merge will be checked against it.")
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
        out("deny", f"Merge refused: {marker} holds {sha.splitlines()[0][:60]!r}, which is not a "
                    f"commit SHA. Write the commit the review covered (`git rev-parse HEAD` in the "
                    f"reviewed checkout), or empty the file to fall back to the legacy marker.")
    if ref is None:
        out("deny", f"Merge refused: the marker for {run_id} reviewed {sha[:12]}, but this command "
                    f"names no ref to check against it.")
    ok, why = reviewed_covers(sha, ref, repo)
    if ok:
        out("allow", f"Merge allowed: the host reviewed {sha[:12]} for {run_id}, and {why}.")
    out("deny", f"Merge refused: {why}. Re-run ce-code-review over the new commits, then write "
                f"the reviewed commit into {marker}.")


def gate_merge(run_id, ref=None, repo=None):
    found, sha = host_review(run_id)
    if found:
        gate_marker(run_id, sha, ref, repo)
    text = transcript_text(run_id)
    if text is None:
        out("deny", f"Merge refused: no transcript found for {run_id}, so its CE lifecycle cannot be verified. "
                    f"Run ce-code-review on the diff on the host, then write the reviewed commit's "
                    f"SHA into {SANDBOX}/runs/{run_id}/host-reviewed.")
    used = set(re.findall(r'"skill":\s*"compound-engineering:(ce-[a-z-]+)"', text))
    tags = {}
    try:
        tags = json.load(open(os.path.join(SANDBOX, "runs", run_id, "run.json"))).get("tags") or {}
    except Exception:
        pass
    key = f"ticket-{tags.get('ticket')}" if tags.get("ticket") else None
    plan_required = router_required = False
    if key and os.path.exists(os.path.join(EXPECT_DIR, key + ".json")):
        exp = json.load(open(os.path.join(EXPECT_DIR, key + ".json")))
        plan_required, router_required = exp.get("plan_required", False), exp.get("router_required", False)
    if re.search(r'"skill":\s*"engineering-router"', text):
        used.add("engineering-router")
    owed = (["engineering-router"] if router_required else []) + (["ce-plan"] if plan_required else []) + ["ce-code-review"]
    missing = [s for s in owed if s not in used]
    if not ({"ce-work", "ce-debug"} & used):
        missing.append("ce-work (or ce-debug)")
    if missing:
        out("deny", f"Merge refused: run {run_id} never invoked {', '.join(missing)} "
                    f"(used: {', '.join(sorted(used)) or 'no CE skills'}). Resume the run to finish its lifecycle, or run "
                    f"ce-code-review on its diff on the host and then write the reviewed commit's SHA "
                    f"into {SANDBOX}/runs/{run_id}/host-reviewed.")


def route(cmd):
    argv = sandbox_call(cmd)
    if argv:
        if argv[1] == "run":
            gate_launch(cmd, argv)
        else:
            gate_enter(argv)
        opus, running = running_counts()
        out(context=CHECKLIST.format(cap=OPUS_CAP, opus=opus, running=running))
    target = merge_target(cmd)
    if target:
        gate_merge(*target)


def main():
    try:
        cmd = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
    except Exception:
        sys.exit(0)
    try:
        route(cmd)
    except Exception:
        pass   # a gate that crashes must not be a gate that blocks every command
    sys.exit(0)


if __name__ == "__main__":
    main()
