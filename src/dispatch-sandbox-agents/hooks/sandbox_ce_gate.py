#!/usr/bin/env python3
"""PreToolUse(Bash) gate for agent-sandbox runs: the Compound Engineering lifecycle, enforced.

At launch (`agent-sandbox run ... --prompt-file P [--arg TICKET=NN]`):
  - DENY unless the prompt carries the CE lifecycle block (ce-plan when the spec is thin,
    ce-work always, ce-code-review before the signal).
  - DENY a mount of ~/.aws or any .env, and an Opus launch that would exceed the Opus cap.
  - Grade the spec (ticket + plan unit, or the job prompt itself) as detailed or thin and
    record what the run owes in ~/agent-sandbox/ce-expect/<ticket-or-prompt>.json.
  - Otherwise allow, with the dispatch checklist and the spec verdict as context.
While a run works, or is resumed (`agent-sandbox enter <id> -- <cmd>`):
  - DENY a command-form resume (`claude ... --resume`) of a run whose record does not yet
    show ce-code-review, unless the resume prompt names `compound-engineering:ce-code-review`
    exactly. A resume re-sends no lifecycle block, and a short name such as
    "ce-code-review" was once resolved to the built-in `code-review` skill.
  - DENY when run.json says the run is still running and its prompt run has not finished:
    entering with a command overwrites the run's status record. Interactive enter passes,
    and so does `claude -p --resume` once the run has stopped.
At merge (a git fetch, pull, cherry-pick or merge whose ref is agent-sandbox/<id>):
  - DENY unless the run's record shows ce-work and ce-code-review, plus ce-plan when its
    spec was graded thin. The record is stdout.log and every session jsonl under the run's
    agent-home, which is where a resumed run writes instead.
  - ~/agent-sandbox/runs/<id>/host-reviewed is the host's own review. It holds the commit
    that was reviewed, and only that commit or an ancestor of it is accepted, and only when a
    ce-code-review record (metadata.json plus report.md or review.json under
    /tmp/compound-engineering-<uid>/ce-code-review/<run>/) names that same commit as its
    head_sha with a verdict other than "Not ready". A marker is a receipt for a review that
    ran, not a statement that one did. An empty marker is refused.
  - Every run the command lands is judged, and a refusal of one refuses the command.
  - DENY when the command lands commits with git and names a run branch the parse cannot
    resolve to one run: a substitution, a nested shell, an xargs template, a wildcard
    refspec. The gate cannot tell whose lifecycle to check, so it refuses.
Every other command passes through silently, and any internal error exits 0 in silence.

Stated limits. `git rebase`, `am`, `apply` and `reset --hard` can carry a run's commits and
are not gated. Neither is a landing that names a commit rather than the branch
(`cherry-pick FETCH_HEAD`), nor a launch through a nested shell. The gate holds the
lifecycle for a cooperating operator; the host-reviewed marker is the only receipt.

Installed by `scripts/install.sh --hooks` in the agent-skill-stack repo. Tested by
sandbox_ce_gate_test.py next to this file. Stdlib only, by design: it runs on every Bash
call the owner makes.
"""
import glob, gzip, hashlib, json, os, re, shlex, subprocess, sys, time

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
6. Never enter a working run with a command: `enter <id> -- <cmd>` overwrites the run's status record while its prompt run is going. Watch it, or resume it once it has stopped.
7. After it finishes: the merge gate checks the run's record for the CE lifecycle; cherry-pick only the run's own commits, verify, sandbox-harvest, ce-compound, agent-sandbox rm.
8. Run skipped its review? Run compound-engineering:ce-code-review on the run's branch tip yourself, then `git rev-parse <ref> > ~/agent-sandbox/runs/<id>/host-reviewed`. The gate accepts that commit and its ancestors only when a ce-code-review record names it as head_sha; a partial read is not a review.
9. Never run a host /login while a sandbox is running."""


# The verbs that move a run's commits into the host's tree. `pull` is a fetch and a merge
# in one word, so it belongs with them. `rebase`, `am`, `apply` and `reset --hard` can also
# carry a run's commits and are deliberately not gated: see SKILL.md's stated limits.
MERGE_VERBS = ("fetch", "pull", "cherry-pick", "merge")
# A run id is a slug and eight hex digits. No slash, so a path that happens to hold one
# (`.../runs/<id>/host-reviewed`) cannot be read as the id itself.
RUN_ID = r"[A-Za-z0-9._-]*[A-Za-z0-9._]-[0-9a-f]{8}"
# `agent-sandbox/<id>`, or any form git would resolve to it: a remote-tracking name, a
# short remote-qualified name, or a full ref path.
REF_PREFIX = r"(?:refs/heads/|refs/remotes/[^/]+/|[A-Za-z0-9._-]+/)?"
BRANCH = re.compile(REF_PREFIX + r"agent-sandbox/(" + RUN_ID + r")")
# A name in the run-branch namespace that is not one resolvable run: a wildcard refspec, or
# a run whose id the gate cannot read. One trailing segment only, so a path through the
# sandbox directory (`agent-sandbox/runs/<id>/host-reviewed`) is not one of these.
VAGUE_BRANCH = re.compile(REF_PREFIX + r"agent-sandbox/[^/\s]+")
# git's own options, the ones that take a separate value, skipped when looking for the
# subcommand. Four of them say which repository the command targets, so they are kept.
GIT_REPO_OPTS = ("-C", "--git-dir", "--work-tree")
GIT_VALUE_OPTS = ("-c", "--exec-path", "--namespace", "--config-env", "--super-prefix")
SHELL_OPERATORS = "();<>|&"
# Words that precede the command without being it, so `nohup agent-sandbox run ...` is
# still a launch while `echo agent-sandbox run` is not.
WRAPPERS = ("env", "sudo", "nohup", "time", "command", "stdbuf")
ENV_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
LONG_OPT_WITH_VALUE = re.compile(r"(--[A-Za-z0-9][A-Za-z0-9-]*)=(.*)", re.S)
# `git <its own options> <landing verb>` anywhere in the raw text, including inside a
# quoted `sh -c` string or an xargs template the parse cannot walk into. The verb has to
# follow git's own options directly, so a commit message that merely contains the word
# `merge` is not one of these.
LANDING_HINT = re.compile(r"\bgit\b(?:\s+-\S+(?:\s+[^\s-]\S*)?)*\s+(?:"
                          + "|".join(MERGE_VERBS) + r")\b")
# One budget for every git call the marker check makes, so a slow or lock-contended
# repository cannot hold the owner's shell for a minute.
GIT_BUDGET_SECONDS = 20
# The session's working directory, from the hook payload. A list so main() can set it
# without a global statement.
CWD = [None]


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
# Any python, versioned or not: `python3.11 .../agent-sandbox run` is the same run.
OWN_PROCESS = re.compile(r"^(\S*python[0-9.]*\s+)?\S*/?agent-sandbox (run|enter)\b")


def count_runs(ps):
    """(opus, running) from `ps -eo args` output. Pure, so the counting has a test."""
    runs = [l for l in ps.splitlines() if OWN_PROCESS.match(l)
            and (("--prompt-file" in l) or ("enter" in l.split()[:3] and "claude -p" in l))]
    opus = sum(1 for l in runs if re.search(r"--model[=\s]+(opus|claude-opus)", l))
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
    message stays one token of a `git commit` and never looks like a ref argument. A line
    break ends a statement as surely as `;` does, and shlex treats it as whitespace, so
    the lines are lexed separately -- otherwise `git status\\ngit merge <branch>` reads as
    one `git status` call with odd arguments and the merge on the second line is invisible.
    """
    argvs = []
    for line in cmd.split("\n"):
        if not line.strip():
            continue
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = list(lexer)
        except ValueError:
            tokens = line.split()   # unbalanced quotes: this will not run as written either
        cur = []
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


def normalize_flags(argv):
    """`--flag=value` as two tokens, so one spelling of a flag is the only spelling."""
    out = []
    for t in argv:
        m = LONG_OPT_WITH_VALUE.fullmatch(t)
        out.extend([m.group(1), m.group(2)] if m else [t])
    return out


def command_word(argv):
    """The index of the command itself, past env assignments and wrapper words."""
    i = 0
    while i < len(argv) and (argv[i] in WRAPPERS or ENV_ASSIGN.fullmatch(argv[i])):
        i += 1
    return i


def git_calls(cmd):
    """(repo, subcommand, args) for each git invocation.

    `repo` is the repository the command acts in, taken from whichever of `-C`,
    `--git-dir`, `--work-tree` or a leading `cd` names it. Asking the ancestry question of
    the wrong repository is worse than not asking: a commit absent here can be an ancestor
    there.
    """
    calls, cd_to = [], None
    for raw in simple_commands(cmd):
        argv = normalize_flags(raw)
        i = command_word(argv)
        if i >= len(argv):
            continue
        if argv[i] == "cd" and len(argv) > i + 1:
            cd_to = argv[i + 1]
            continue
        if os.path.basename(argv[i]) != "git":
            continue
        repo, i = cd_to, i + 1
        while i < len(argv):
            t = argv[i]
            if t in GIT_REPO_OPTS and i + 1 < len(argv):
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


def mentioned_branches(cmd):
    """(ids, vague) for every run-branch name in the raw command text.

    Read from the text rather than the parse, so a name the parser cannot reach is still
    seen: inside a command substitution, a nested shell, an `xargs` template, a variable,
    or a wildcard refspec.
    """
    ids, vague = set(), False
    for piece in re.split(r"[\s'\"(){};|&`$<>=]+", cmd):
        for part in refs_in(piece.strip()):
            m = BRANCH.fullmatch(part)
            if m:
                ids.add(m.group(1))
            elif VAGUE_BRANCH.fullmatch(part):
                vague = True
    return ids, vague


def merge_plan(cmd):
    """(targets, blocked): what this command lands, and why it cannot be judged.

    `targets` is (run_id, ref, repo, verb) for every gated git call naming a run branch --
    every one, because a command can land two runs and a marker covering the first says
    nothing about the second.

    `blocked` is a refusal reason when a gated verb is present and the command names a run
    branch the parse could not resolve to one run. The gate cannot tell which run's
    lifecycle to check, and for a gate that is a refusal, not a pass.
    """
    targets, gated_call = [], False
    for repo, verb, args in git_calls(cmd):
        if verb not in MERGE_VERBS:
            continue
        gated_call = True
        for a in args:
            if a == "--" or a.startswith("-"):
                continue
            for piece in refs_in(a):
                m = BRANCH.fullmatch(piece)
                if m:
                    targets.append((m.group(1), piece, repo, verb))
    # A nested shell, an xargs template or a variable hides the call from the parse, so the
    # raw text is asked as well: is this command landing commits with git at all?
    if not gated_call and not LANDING_HINT.search(cmd):
        return targets, None
    ids, vague = mentioned_branches(cmd)
    unseen = ids - {t[0] for t in targets}
    if vague or unseen:
        named = ", ".join(sorted(unseen)) if unseen else "a wildcard refspec"
        return targets, (
            f"Merge refused: this command lands commits with git, and names a run branch "
            f"the gate cannot resolve to one run ({named}). A substitution, a nested shell, "
            f"an xargs template and a wildcard refspec all hide which run is being landed, "
            f"so its lifecycle cannot be checked. Name the branch directly in the git "
            f"command.")
    return targets, None


def merge_target(cmd):
    """The first (run_id, ref, repo) this command lands, or None. See merge_plan."""
    targets, _ = merge_plan(cmd)
    return (targets[0][0], targets[0][1], targets[0][2]) if targets else None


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
    """The argv of an `agent-sandbox run|enter` call, as the command word of its statement.

    Two things this is not. It is not the first occurrence of the name in the string, which
    is the path in `cd ~/agent-sandbox && agent-sandbox enter ...` and left the call itself
    missed. And it is not any token that happens to read like a launch: `echo agent-sandbox
    run` is talking about one, and treating it as one ended the hook before the merge gate.
    """
    for raw in simple_commands(cmd):
        argv = normalize_flags(raw)
        i = command_word(argv)
        if i + 1 < len(argv) and os.path.basename(argv[i]) == "agent-sandbox" \
                and argv[i + 1] in ("run", "enter"):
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
        gate_resume(run_id, command)
        return
    out("deny", f"Refused: run {run_id} is still running and its prompt run has recorded no "
                f"finish, so entering it with a command would overwrite the run's own status "
                f"record and can leave the run unreadable. Watch it with `agent-sandbox status "
                f"{run_id}` or read its log, and once it has stopped, resume it with "
                f"`claude -p --resume <session>` if it stopped early.")


REVIEW_SKILL = "compound-engineering:ce-code-review"


def gate_resume(run_id, command):
    """A command-form resume re-sends no lifecycle block. When the run still owes its CE
    review, the resume prompt must name the review skill exactly, so the resumed session
    cannot satisfy "run the review" with the similarly named built-in `code-review`."""
    words = " ".join(command)
    if "claude" not in words or not re.search(r"(^|\s)(--resume|-r|--continue|-c)(\s|=|$)", words):
        return
    found, text = transcript_record(run_id)
    if re.search(r'"skill":\s*"compound-engineering:ce-code-review"', text):
        return
    if REVIEW_SKILL in words:
        return
    out("deny", f"Refused: run {run_id} has not yet run its CE review, and this resume prompt "
                f"does not name `{REVIEW_SKILL}`. A resume re-sends no lifecycle block, so name "
                f"the skill exactly (not the built-in `code-review`), for example: \"... then run "
                f"{REVIEW_SKILL} on the branch diff and fix what it confirms\".")


SKILL_HINT = '"skill"'
SKILL_USE = re.compile(r'"skill":\s*"[^"\\]{1,200}"')


def skill_lines(path):
    """Only the lines that can name a skill, so a 40 MB transcript costs a scan, not a read.

    The lifecycle markers can sit anywhere in a session, so truncating the file would turn
    a long run into a refusal. Filtering by line keeps the whole file in scope at bounded
    memory.
    """
    opener = gzip.open if path.endswith(".gz") else open
    kept = []
    try:
        with opener(path, "rt", errors="ignore") as f:
            for line in f:
                if SKILL_HINT in line:
                    # Keep every skill name on the line, wherever it sits. A cut at a fixed
                    # width lost Skill calls that follow long reasoning text on the same line.
                    kept.extend(m.group(0) for m in SKILL_USE.finditer(line))
    except OSError:
        return []
    return kept


def session_records(base):
    """Every session jsonl the run itself wrote, without leaving its own agent-home.

    A symlink out of agent-home points at a record some other run wrote, and this file's
    whole job is to judge *this* run, so the walk does not follow one.
    """
    home = os.path.join(base, "agent-home")
    try:
        root = os.path.realpath(home)
    except OSError:
        return []
    found = []
    for dirpath, dirnames, filenames in os.walk(home, followlinks=False):
        dirnames[:] = [d for d in dirnames
                       if not os.path.islink(os.path.join(dirpath, d))]
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            if not name.endswith((".jsonl", ".jsonl.gz")) or os.path.islink(path):
                continue
            if os.path.realpath(path).startswith(root + os.sep):
                found.append(path)
    return found


def transcript_record(run_id):
    """(found, text): whether the run left any record, and the lines that can name a skill.

    Two places, because a run has two ways to be driven. A launch with --prompt-file
    writes stdout.log. A resume (`enter <id> -- claude -p --resume <session>`) writes to
    the session jsonl under the run's own agent-home instead, so a merge judged on
    stdout.log alone cannot see the lifecycle a resumed run completed.

    `found` is kept apart from the text: a run that recorded nothing and a run that
    recorded no skill use are different refusals, and the first one's remedy is different.
    """
    found, lines = False, []
    for base in run_dirs(run_id):
        for name in ("stdout.log", "stdout.log.gz"):
            path = os.path.join(base, name)
            if os.path.exists(path):
                found = True
                lines += skill_lines(path)
        for path in session_records(base):
            found = True
            lines += skill_lines(path)
    return found, "\n".join(lines)


REVIEW_SUBDIR = "ce-code-review"


def review_roots():
    """Where ce-code-review writes its run directories: the owner's scratch root, or the
    one named by CE_REVIEW_ROOT (tests point it at a temporary directory)."""
    override = os.environ.get("CE_REVIEW_ROOT")
    if override:
        return [override]
    uid = os.getuid()
    roots = [f"/tmp/compound-engineering-{uid}"]
    tmpdir = os.environ.get("TMPDIR")
    if tmpdir:
        roots.append(os.path.join(tmpdir, f"compound-engineering-{uid}"))
    return roots


def review_record(sha):
    """(ok, why): is there a completed ce-code-review whose reviewed head is `sha`?

    A review that ran leaves metadata.json naming the commit it read (`head_sha`) and its
    verdict, next to the rendered report.md (or review.json in agent mode). Fail closed:
    an unreadable record is no record, and a "Not ready" verdict is not a pass.
    """
    sha = sha.lower()
    not_ready = None
    for root in review_roots():
        for meta in sorted(glob.glob(os.path.join(root, REVIEW_SUBDIR, "*", "metadata.json"))):
            try:
                data = json.loads(read_text(meta))
            except ValueError:
                continue
            head = str(data.get("head_sha") or "").lower()
            if not head or not (head.startswith(sha) or sha.startswith(head)):
                continue
            run = os.path.dirname(meta)
            if not any(os.path.exists(os.path.join(run, f)) for f in ("report.md", "review.json")):
                continue
            verdict = str(data.get("verdict") or "")
            if verdict.strip().lower() == "not ready":
                not_ready = run
                continue
            return True, f"ce-code-review {os.path.basename(run)} reviewed {sha[:12]} ({verdict or 'no verdict'})"
    if not_ready:
        return False, (f"the ce-code-review at {not_ready} reviewed {sha[:12]} and said Not ready. "
                       f"Fix what it found, review again, and write the new reviewed commit")
    return False, (f"no completed ce-code-review record names {sha[:12]} as its reviewed head, "
                   f"so the marker is not backed by a review. Run ce-code-review on the run's "
                   f"branch tip (for example in ~/agent-sandbox/worktrees/<id>), then write that "
                   f"commit into the marker")


def host_review(run_id):
    """(found, text) of the run's host-reviewed marker. The text is the reviewed commit."""
    for base in run_dirs(run_id):
        path = os.path.join(base, "host-reviewed")
        if os.path.exists(path):
            return True, read_text(path).strip()
    return False, ""


def git_run(repo, *args, timeout=10):
    try:
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                              timeout=timeout)
    except Exception:
        return None


def reviewed_covers(sha, ref, repo, cwd):
    """(ok, why): is `ref` the reviewed commit, or an ancestor of it, in the target repo?

    Fail closed. A repository or a ref the check cannot resolve is an unknown answer, not
    a yes, because the marker's whole job is to say which commits a human has read. One
    time budget covers every git call, so a repository under a lock cannot hold the
    owner's shell while each call waits its own turn.
    """
    where = os.path.expanduser(repo) if repo else cwd
    deadline = time.monotonic() + GIT_BUDGET_SECONDS

    def ask(*args):
        left = deadline - time.monotonic()
        return git_run(where, *args, timeout=left) if left > 0 else None

    probe = ask("rev-parse", "--git-dir")
    if probe is None or probe.returncode != 0:
        return False, (f"the marker reviewed {sha[:12]}, but {where} did not answer as a git "
                       f"repository, so the repository this command targets could not be "
                       f"determined and the commit being landed cannot be checked against the "
                       f"reviewed one")
    for name in (ref, sha):
        found = ask("rev-parse", "--verify", "--quiet", name + "^{commit}")
        if found is None or found.returncode != 0:
            return False, (f"the marker reviewed {sha[:12]}, but {name} is not a commit in "
                           f"{where}, so ancestry cannot be checked there. Fetch the run's branch "
                           f"first, or review it in a checkout that has both commits and write "
                           f"that commit into the marker")
    ancestor = ask("merge-base", "--is-ancestor", ref, sha)
    if ancestor is None:
        return False, (f"the marker reviewed {sha[:12]}, but git did not answer within "
                       f"{GIT_BUDGET_SECONDS}s in {where}, so ancestry is unknown")
    if ancestor.returncode == 0:
        return True, f"{ref} is {sha[:12]} or an ancestor of it"
    return False, (f"{ref} is neither {sha[:12]} nor an ancestor of it, so this would land "
                   f"commits the review never saw")


def judge_marker(run_id, sha, ref, repo, verb, cwd):
    """The host-reviewed marker, which is an exemption and so is checked harder than one."""
    marker = os.path.join(SANDBOX, "runs", run_id, "host-reviewed")
    if not sha:
        return "deny", (f"{marker} is empty. An empty marker names no commit and points at no "
                        f"review, so it would exempt every commit the run makes. Run "
                        f"ce-code-review on the run's branch tip, then write that commit's SHA "
                        f"into the marker.")
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
        return "deny", (f"{marker} holds {sha.splitlines()[0][:60]!r}, which is not a commit "
                        f"SHA. Write the commit the review covered (`git rev-parse HEAD` in the "
                        f"reviewed checkout), or empty the file to fall back to the legacy "
                        f"marker.")
    if verb == "fetch":
        # A fetch brings the ref in; it lands nothing. Demanding that the ref already
        # resolve locally would refuse the one command that makes it resolve, and the
        # cherry-pick or merge that follows is checked against this same marker. A `pull`
        # is a fetch and a merge, so it is checked like a merge.
        return "allow", (f"the host reviewed {sha[:12]} for {run_id}; a fetch lands nothing, and "
                         f"the cherry-pick or merge that follows will be checked against that "
                         f"commit.")
    ok, why = reviewed_covers(sha, ref, repo, cwd)
    if ok:
        backed, record = review_record(sha)
        if not backed:
            return "deny", f"{record}. ({marker})"
        return "allow", f"the host reviewed {sha[:12]} for {run_id} ({record}), and {why}."
    return "deny", (f"{why}. Re-run ce-code-review over the new commits, then write the "
                    f"reviewed commit into {marker}.")


def expectation(run_id):
    """(plan_required, router_required) recorded for this run at launch.

    Unreadable is not absent: a truncated record used to raise here, and a gate that
    raises exits 0, which is a pass. An expectation that cannot be read is treated as the
    strictest one.
    """
    tags = read_run_json(run_id).get("tags") or {}
    ticket = tags.get("ticket")
    if not ticket:
        return False, False
    path = os.path.join(EXPECT_DIR, f"ticket-{ticket}.json")
    if not os.path.exists(path):
        return False, False
    try:
        exp = json.loads(read_text(path))
        if not isinstance(exp, dict):
            raise ValueError("not an object")
    except ValueError:
        return True, True
    return bool(exp.get("plan_required", False)), bool(exp.get("router_required", False))


def judge_merge(run_id, ref, repo, verb, cwd):
    """(decision, reason) for landing one run's branch. Nothing here calls out()."""
    found_marker, sha = host_review(run_id)
    if found_marker:
        return judge_marker(run_id, sha, ref, repo, verb, cwd)
    found, text = transcript_record(run_id)
    if not found:
        return "deny", (f"no record found for {run_id}, so its CE lifecycle cannot be verified. "
                        f"Run ce-code-review on the diff on the host, then write the reviewed "
                        f"commit's SHA into {SANDBOX}/runs/{run_id}/host-reviewed.")
    used = set(re.findall(r'"skill":\s*"compound-engineering:(ce-[a-z-]+)"', text))
    if re.search(r'"skill":\s*"engineering-router"', text):
        used.add("engineering-router")
    plan_required, router_required = expectation(run_id)
    owed = ((["engineering-router"] if router_required else [])
            + (["ce-plan"] if plan_required else []) + ["ce-code-review"])
    missing = [s for s in owed if s not in used]
    if not ({"ce-work", "ce-debug"} & used):
        missing.append("ce-work (or ce-debug)")
    builtin = ("ce-code-review" in missing
               and re.search(r'"skill":\s*"code-review"', text) is not None)
    if missing:
        note = (" It ran the built-in `code-review` skill, which is not the lifecycle's "
                "review: the CE review is `compound-engineering:ce-code-review`."
                if builtin else "")
        return "deny", (f"run {run_id} never invoked {', '.join(missing)} "
                        f"(used: {', '.join(sorted(used)) or 'no CE skills'}). Resume the run to "
                        f"finish its lifecycle, or run ce-code-review on its diff on the host and "
                        f"then write the reviewed commit's SHA into "
                        f"{SANDBOX}/runs/{run_id}/host-reviewed.{note}")
    if guarded(run_id):
        ok, why = run_review_record(run_id, ref, repo, cwd)
        if not ok:
            return "deny", (f"run {run_id} invoked {REVIEW_SKILL} but {why}. Naming the skill "
                            f"is not a review: run ce-code-review on its branch tip on the host, "
                            f"then write that commit's SHA into "
                            f"{SANDBOX}/runs/{run_id}/host-reviewed.")
        return None, (f"CE lifecycle verified for {run_id}: {', '.join(sorted(used))}; {why}.")
    return None, (f"CE lifecycle verified for {run_id}: {', '.join(sorted(used))}.")


GUARD_FILE = os.path.join("agent-home", "claude", "hooks", "ce_lifecycle_guard.py")
RUN_RECORDS = os.path.join("agent-home", "claude", "ce-review-records")


def guarded(run_id):
    """The run was seeded with the in-sandbox lifecycle guard, which copies every completed
    ce-code-review record into its agent home. Runs seeded before the guard have no such
    records and are judged on their transcript alone."""
    return any(os.path.exists(os.path.join(base, GUARD_FILE)) for base in run_dirs(run_id))


def run_review_record(run_id, ref, repo, cwd):
    """(ok, why): a completed ce-code-review record from inside the run whose reviewed head
    is one of the commits this landing brings in: an ancestor of `ref` (or `ref` itself)
    that the target checkout does not already contain. Fail closed on any unknown."""
    where = os.path.expanduser(repo) if repo else cwd
    records = []
    for base in run_dirs(run_id):
        records += sorted(glob.glob(os.path.join(base, RUN_RECORDS, "*", "metadata.json")))
    if not records:
        return False, "its sandbox left no completed ce-code-review record"
    not_ready = None
    for meta in records:
        try:
            data = json.loads(read_text(meta))
        except ValueError:
            continue
        run = os.path.dirname(meta)
        sha = str(data.get("head_sha") or "")
        if not re.fullmatch(r"[0-9a-fA-F]{7,40}", sha):
            continue
        if not any(os.path.exists(os.path.join(run, f)) for f in ("report.md", "review.json")):
            continue
        inside = git_run(where, "merge-base", "--is-ancestor", sha, ref)
        if inside is None or inside.returncode != 0:
            continue
        landed = git_run(where, "merge-base", "--is-ancestor", sha, "HEAD")
        if landed is None or landed.returncode == 0:
            continue   # reviewed only commits the target already has
        if str(data.get("verdict") or "").strip().lower() == "not ready":
            not_ready = os.path.basename(run)
            continue
        return True, f"ce-code-review {os.path.basename(run)} reviewed {sha[:12]}"
    if not_ready:
        return False, f"its ce-code-review {not_ready} said Not ready"
    return False, ("none of its ce-code-review records reviewed a commit this landing brings "
                   "in, with a report beside it")


def gate_merge(cmd, targets, cwd):
    """Judge every run this command lands. A refusal of any one of them refuses the command.

    An `allow` here waves the whole Bash call past the owner's permission rules, so it is
    only ever given to a command that is nothing but the one covered landing. Anything
    riding along in a compound command gets the reason as context and its normal prompt.
    """
    verdicts = [(run_id, *judge_merge(run_id, ref, repo, verb, cwd))
                for run_id, ref, repo, verb in targets]
    denied = [r for _, d, r in verdicts if d == "deny"]
    if denied:
        out("deny", "Merge refused: " + " Also: ".join(denied))
    reasons = " ".join(r for _, _, r in verdicts)
    lone = len(targets) == 1 and len(simple_commands(cmd)) == 1
    if any(d == "allow" for _, d, _ in verdicts) and lone:
        out("allow", "Merge allowed: " + reasons)
    out(context="dispatch-sandbox-agents merge gate: " + reasons)


def route(cmd):
    # The merge gate runs first and on its own: emitting ends the hook, so a launch
    # checklist emitted ahead of it used to disarm it for the rest of the command.
    cwd = CWD[0] or os.getcwd()
    targets, blocked = merge_plan(cmd)
    if blocked:
        out("deny", blocked)
    if targets:
        gate_merge(cmd, targets, cwd)
    argv = sandbox_call(cmd)
    if argv:
        if argv[1] == "run":
            gate_launch(cmd, argv)
        else:
            gate_enter(argv)
        opus, running = running_counts()
        out(context=CHECKLIST.format(cap=OPUS_CAP, opus=opus, running=running))


def main():
    try:
        payload = json.load(sys.stdin)
        cmd = (payload.get("tool_input") or {}).get("command") or ""
        # The session's directory, not this subprocess's: the command runs there, so that
        # is the repository an unqualified git call acts in.
        CWD[0] = payload.get("cwd") or None
    except Exception:
        sys.exit(0)
    try:
        route(cmd)
    except Exception:
        pass   # a gate that crashes must not be a gate that blocks every command
    sys.exit(0)


if __name__ == "__main__":
    main()
