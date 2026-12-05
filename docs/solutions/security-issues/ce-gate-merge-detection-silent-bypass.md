---
title: "Sandboxed agent CE gate silently bypassed by incomplete merge-command parsing"
date: 2026-10-16
category: security-issues
module: dispatch-sandbox-agents
problem_type: security_issue
component: tooling
severity: high
symptoms:
  - "Launch checklist emitted (and ended the hook) before the merge check ran, so any command carrying or mentioning a sandbox call disarmed the gate"
  - "shlex treated a newline between shell statements as whitespace, so 'git status' then 'git merge <branch>' on the next line parsed as one bare git status and the merge went unchecked"
  - "Only the first run branch named in a multi-target command was judged; later merge/cherry-pick/fetch targets in the same command went unverified"
  - "Branch names reachable only via command substitution, a nested sh -c, an xargs template, a shell variable, or a wildcard refspec passed the gate because the tokenizer could not reach that text"
  - "Test suite asserted == {} for the verified-merge path, indistinguishable from a crashing hook's empty output, so 39 of 56 tests passed while the gate raised on every input"
root_cause: missing_validation
resolution_type: code_fix
related_components:
  - sandbox-agent-lifecycle
tags:
  - pretooluse-hook
  - fail-closed
  - shell-parsing
  - merge-detection
  - test-assertions
---

> The hook and both skills moved to [skills-rnd](https://github.com/bishalu/skills-rnd). Paths below that start `skills/` are that repository's; line numbers are as of the fix. The prevention rules still apply to this repository's own gate (`scripts/check`).

# Sandboxed agent CE gate silently bypassed by incomplete merge-command parsing

## Problem

A `PreToolUse` hook that gates sandboxed-agent merges on the Compound Engineering lifecycle both refused commands that landed nothing (`git commit -m "will merge agent-sandbox/<id> after review"`, `cat ~/agent-sandbox/runs/<id>/host-reviewed`) and, after being rewritten to parse the command properly instead of pattern-matching it, waved real landings straight through. Five separate ways of writing a merge reached the owner's tree without the gate checking any run's lifecycle, and the test suite could not see the difference because its pass assertion was an empty output, which is also what a crashed hook produces.

## Symptoms

The hook is `skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py`. The harness runs it on every Bash tool call, hands it the tool-call JSON on stdin, and reads one `hookSpecificOutput` object from stdout. At merge time it is supposed to deny a `fetch|pull|cherry-pick|merge` of `agent-sandbox/<id>` until the run's own record shows `ce-work` (or `ce-debug`) and `ce-code-review`, or until `~/agent-sandbox/runs/<id>/host-reviewed` names a commit a human read.

Two families of wrong answers were reproduced against the running hook.

**False refusals, from detection by loose regex.** The original check was two searches over the whole command string, in `skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py` as it stood at this branch's base:

```python
m = re.search(r"agent-sandbox/(\S+?-[0-9a-f]{8})\b", cmd)
if m and re.search(r"\bgit\b.*\b(fetch|cherry-pick|merge)\b", cmd):
    gate_merge(m.group(1))
```

`\S+?` crosses a slash, so the path `.../agent-sandbox/runs/<id>/host-reviewed` was read as the run id `runs/<id>`. And the verb search only required the words `git` and `merge` to both appear anywhere, so a commit message mentioning a future merge was refused as one.

**Silent bypasses, from detection by parser.** The rewrite tokenised the command and gated only a landing verb in git's own argument position. Each of these then reached the tree with no lifecycle check:

1. `git status\ngit merge agent-sandbox/<id>` was invisible. `shlex` treats a newline as ordinary whitespace, so the whole thing lexed as one `git status` call with four odd arguments. Multi-line Bash is the common case for an agent.
2. `git merge <run-a> && git cherry-pick <run-b>` was judged on run A alone, so a `host-reviewed` marker covering A landed B unreviewed.
3. A branch that reaches git through a command substitution (`git merge $(git rev-parse <branch>)`), a nested shell (`sh -c '...'`), an `xargs` template, or a shell variable is named in the command text but sits in no argument position the tokeniser can walk. A wildcard refspec (`refs/heads/agent-sandbox/*:refs/heads/landed/*`) names many runs and resolves to none.
4. `git --git-dir=/elsewhere/.git merge <branch>` was recognised as a merge, but the `host-reviewed` ancestry question was then asked of the hook subprocess's own working directory. Asked in the wrong repository the answer is not merely unknown, it is actively misleading: a commit absent here can be an ancestor there.
5. `out()` ends the hook with `sys.exit(0)` (`sandbox_ce_gate.py:96-104`), and the launch checklist was emitted before the merge check ran. Any command carrying a sandbox call, or merely the words of one, disarmed the merge gate for the rest of the line: `echo agent-sandbox run; git merge <branch>`.

**A suite that could not fail.** The verified-merge tests asserted `assert hook(...) == {}`. The hook swallows every internal error and exits 0 by design, so that it can never block the owner's shell (`sandbox_ce_gate.py:695-698`). An empty output therefore meant both "lifecycle verified" and "the gate collapsed". Measured in this session: with `route()` made to raise on every input, 39 of the suite's 56 tests still passed.

## What Didn't Work

Tightening the regexes alone. Pinning the run id to a slug-plus-eight-hex shape fixes the path false positive, but the verb half of the check still answers a different question than the one the gate needs: "do the words `git` and `merge` appear" rather than "is this command landing this branch". No amount of regex tightening separates a ref argument from a commit message, because the distinction is positional and the regex has no positions.

Replacing the regexes entirely with the parser, and trusting it. This is what produced bypasses 1 through 5. Each one is a place where the parse is silently incomplete, and the code treated "nothing found in the parse" as "nothing being landed". Precision bought over the regex was paid for in recall, invisibly, with no test failing. The loose regex had been catching substitutions, nested shells and `xargs` templates by accident, purely because it read the command as text.

Judging the first target found and returning. Convenient for the caller, wrong for a gate: a command is free to land two runs, and a receipt covering one of them says nothing about the other.

## Solution

The fix is on this branch, unmerged as of this writing (branch `agent-sandbox/agent-skill-stack-sbx-6dbf5cd0`; no PR, unpushed). Three mechanisms, layered.

**A precise parser decides what IS a landing.** `simple_commands` (`sandbox_ce_gate.py:129-159`) lexes each line separately, because a newline ends a statement as surely as `;` does:

```python
for line in cmd.split("\n"):
    ...
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
```

`punctuation_chars=True` splits on shell operators while quoting stays intact, which is what keeps a branch name inside a commit message one token of a `git commit` rather than a ref argument. `git_calls` (`:179-212`) then walks each invocation's own options to find its subcommand, and keeps the four that say which repository the command acts in (`GIT_REPO_OPTS = ("-C", "--git-dir", "--work-tree")`, `:74`, read at `:201-203`); `normalize_flags` (`:162-168`) splits `--flag=value` first so one spelling of a flag is the only spelling. `merge_plan` (`:238-275`) returns every gated target rather than the first, as `(run_id, ref, repo, verb)`.

**A coarse raw-text hint decides whether the command is landing anything at all.** `mentioned_branches` (`:220-235`) reads run-branch names out of the command text, deliberately not out of the parse, so a name inside a substitution, a nested shell, an `xargs` template, a variable or a wildcard refspec is still seen. `LANDING_HINT` (`:86-87`) asks the same question of the verb, and requires the verb to follow git's own options directly:

```python
LANDING_HINT = re.compile(r"\bgit\b(?:\s+-\S+(?:\s+[^\s-]\S*)?)*\s+(?:"
                          + "|".join(MERGE_VERBS) + r")\b")
```

**Where the two disagree, the gate refuses.** A landing verb present, a run branch named, and no resolvable target is exactly the signature of an incomplete parse (`:263-274`):

```python
if not gated_call and not LANDING_HINT.search(cmd):
    return targets, None
ids, vague = mentioned_branches(cmd)
unseen = ids - {t[0] for t in targets}
if vague or unseen:
    ...
    return targets, ("Merge refused: this command lands commits with git, and names a run "
                     "branch the gate cannot resolve to one run (...)")
```

The refusal names which run it could not resolve, and says what to do instead ("Name the branch directly in the git command").

Two supporting changes make the layering hold. `route` runs the merge gate first and alone (`:667-675`), because emitting ends the hook; `sandbox_call` (`:364-378`) recognises the CLI as the command word of its statement via `command_word` (`:171-176`), so `echo agent-sandbox run` is talking about a launch rather than being one. And `judge_merge` (`:620-645`) returns a `(decision, reason)` pair instead of calling `out()` itself, which is what lets `gate_merge` (`:648-664`) collect a verdict per target before deciding:

```python
denied = [r for _, d, r in verdicts if d == "deny"]
if denied:
    out("deny", "Merge refused: " + " Also: ".join(denied))
```

The `allow` decision waves the whole Bash call past the owner's own permission rules, so it is handed out only for a command that is nothing but the one covered landing (`lone = len(targets) == 1 and len(simple_commands(cmd)) == 1`, `:661`). Anything riding along in a compound command gets the reason as context and its normal permission prompt.

**The separable second fix: the pass path now says something.** The satisfied branch of `judge_merge` returns a positive receipt (`:645`):

```python
return None, (f"CE lifecycle verified for {run_id}: {', '.join(sorted(used))}.")
```

and the tests assert that string through a helper rather than asserting silence (`sandbox_ce_gate_test.py:72-80`):

```python
def verified(out):
    """A merge the gate checked and allowed through.

    Asserted on the receipt, never on an empty output: a hook that crashed prints nothing
    and exits 0, so `== {}` reads a broken gate as a verified lifecycle."""
```

Measured in this session: the same mutation that left 39 of 56 tests green now fails 43 of 100.

## Why This Works

The two detectors are asked different questions, and each is used only where it is sound.

The parser answers "which run is this command landing, in which repository" -- a question that needs argument positions, and which only a parse can answer. It is allowed to be the sole authority on *what* gets checked, because when it resolves a target it is right.

The raw-text scan answers "is this command landing commits with git at all, and does it name a run branch" -- a question about the presence of words, where a parse that cannot reach into a quoted `sh -c` string is strictly worse than reading the characters. It is never allowed to name the run being landed, only to contradict a parse that found nothing.

The disagreement between them is the signal. A parse finding no target is ambiguous on its own: it means either "nothing is being landed" or "something is being landed somewhere I cannot see". The text scan separates those two cases, and the second one becomes a refusal with a stated reason instead of a silent pass.

The false positives stay fixed because the refusal still requires a landing verb in git's own argument position. `git commit -m "will merge agent-sandbox/<id> after review"` has the branch name, but `LANDING_HINT` does not match (`commit` is not a landing verb and the word `merge` is not in git's option position), so `merge_plan` returns `([], None)`. Likewise `cat ~/agent-sandbox/runs/<id>/host-reviewed`: no git landing verb, and `RUN_ID` (`:63`) excludes slashes while `VAGUE_BRANCH` (`:71`) allows only one trailing segment, so a path through the sandbox directory is neither a resolved id nor a vague one. Both verified against the current tree.

Asking the ancestry question in the right repository matters for the same reason the rest does. `reviewed_covers` takes `where` from the parsed `-C`/`--git-dir`/`--work-tree` or from the session's cwd out of the hook payload (`:539`, with `CWD` set in `main` at `:692`), and fails closed when that repository or either commit does not resolve.

## Prevention

**A guard built on a parser must fail closed where the parse is incomplete.** This is the transferable rule, and it applies to any check that decides permission from a parse of untrusted or merely messy input: a lint-driven policy gate, a WAF rule over parsed SQL, a CI check over a diff, an allowlist over a parsed URL. Concretely:

- Separate "what is being done" from "is anything being done at all", and use a different, deliberately coarser detector for the second. Keep the coarse one authoritative only for the negative: it may veto a pass, never grant one or name the subject.
- Enumerate the ways input can reach the sink without passing through your parse, and write a test per way. For a shell command that list is: a newline instead of `;`, a command substitution, a nested shell (`sh -c` and `bash -lc` are separate cases), an `xargs` template, a variable expansion, and a wildcard. The parametrised block at `sandbox_ce_gate_test.py:236-241` asserts a refusal for all of those except the newline, which is covered separately among the detection cases at `:215-217` because a newline is now *resolvable* rather than unresolvable -- it produces a target to judge, not a refusal. Pair the fail-closed assertions with their mirror image: `:254-257` asserts that two of the same shapes without a landing verb stay silent, alongside the two original false-positive cases. Write both halves or the first half gets loosened later by whoever trips over it.
- Return every match, not the first. A gate's input is adversarial or at least compound; `merge_plan` returning all targets and `gate_merge` refusing on any one of them is the shape (`:649-659`, asserted at `sandbox_ce_gate_test.py:223`).
- Treat a short-circuiting emit as control flow and order the checks by consequence. `out()` exits, so the strictest check runs first (`:670-675`). The regression test for this is `sandbox_ce_gate_test.py:264-270`.
- Keep the subject of a check positional. Recognising a command as "the command word of its statement" rather than "a token that looks like one" (`command_word`, `:171`) is what distinguishes `nohup agent-sandbox run ...` from `echo agent-sandbox run`.
- State the limits in the doc rather than implying completeness. The module docstring (`:27-30`) and `SKILL.md:71` both say `git rebase`, `am`, `apply` and `reset --hard` can carry a run's commits and are not gated. A guard that names what it does not cover is safer than one that lets its users infer coverage.

**A silent-pass guard needs a pass path that says something, or its tests cannot tell success from collapse.** When the success signal is the absence of output and the failure mode is also the absence of output, the suite measures nothing. Give the satisfied path a positive receipt and assert the receipt's content. The repo already holds the general form of this at `skills/milestone-supervisor/SKILL.md:72` ("**Silence is not a pass.** Take every verdict from the thing that produced it"); this incident is the same lesson reached from a different direction, and agrees with it. The addition here is the measurement: break the subject deliberately (make the entry point raise on every input) and count how many tests still pass. A suite that stays mostly green under total collapse is the finding.

## Related Issues

- `skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py` -- the hook. Merge path: `merge_plan` (`:238`), `gate_merge` (`:648`), `judge_merge` (`:620`), `route` (`:667`).
- `skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate_test.py` -- the suite. `verified()` (`:72`), the resolvable/unresolvable pair (`:243`, `:259`), the statement-boundary cases inside the detection table (`:215-217`), the disarm regression (`:264`).
- `skills/dispatch-sandbox-agents/SKILL.md` -- the skill that ships the hook, and where its stated limits live (`:71`).
- `skills/milestone-supervisor/SKILL.md:72` -- "Silence is not a pass", the project's earlier statement of the second finding.
- `scripts/install.sh --hooks` registered the hook when this was written, and refused to register a gate whose file is absent rather than pointing every Bash call at a missing path and reporting success. The flag is gone; skills-rnd's project-settings script registers the gate per project and keeps that refusal.
- History on this branch, unmerged as of this writing: the two false positives were closed in `b5aa5c8`, the host-reviewed marker tied to its commit in `42a644b`, and the bypasses plus the test-blindness in `4233fc9` ("fix(review): close the gate's parse bypasses, and stop a pass looking like a crash"). No PR exists for any of these yet, and these SHAs are local to this branch: a squash or rebase merge will rewrite them, so search the commit subjects rather than the hashes.
