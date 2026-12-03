# The job prompt

For work with no spec: "fix these three bugs unattended", "run this in a sandbox". One
prompt per unit, each self-contained, because the run starts with no conversation and
cannot ask. Fill every slot, delete the lines a unit does not need, and keep it to a
screen: what the run needs to do the work, and nothing it can read for itself.

```
CE lifecycle (mandatory, owned by the engineering router, in this order):
1. Your FIRST action is the Skill tool with `engineering-router` on your ticket or job. Follow its answer: the single lifecycle owner for each phase, the supporting skills that advise that owner, and any specialist it escalates to (for example `differential-review` when the work touches secrets, auth or external calls). Re-enter the router whenever the work moves to a new phase.
2. Planning: when the spec is thin (no Files, Approach and test scenarios, and no acceptance criteria concrete enough to code against), the planning owner is `compound-engineering:ce-plan`. Save its plan under `docs/plans/` and commit it before writing code. A detailed spec skips this step.
3. Building: always `compound-engineering:ce-work`, or `compound-engineering:ce-debug` when the router names a diagnosis phase. Use `compound-engineering:ce-optimize` for a measured loop.
4. Before the completion signal, run `compound-engineering:ce-code-review` (the CE review, not the built-in `code-review` skill) on your branch's diff and fix what it confirms.
5. If a lesson cost real time, record it with `compound-engineering:ce-compound` into `docs/solutions/`.

You are <one sentence: the unit of work> in a sandbox worktree of <repo> at /workspace,
on its own branch.

Done means: <the one observable thing that is true at the end>.

Read these first:
- <path>: <what it settles>
- <path>: <what it settles>

How to work:
- Build with `compound-engineering:ce-work`, then review with `compound-engineering:ce-code-review`.
- Verify with `<the exact command>`. It must pass, and its output is the evidence.
- Commit to the current branch in small, complete commits. End every commit message
  with "Co-Authored-By: <the configured trailer>".

Environment facts:
- <read-only mounts and what each is for>
- <what this sandbox does not have: no GPU, no AWS credentials, no tracker access>.
  Build and test against fakes or tiny fixtures, and write down the exact command the
  host must run for the real thing.
- Never write outside /workspace. Do not push.

Out of scope: <the neighbouring work to leave alone>.

Leave behind: <the file to write, and what goes in it: what changed, the verification
evidence, anything left for the owner>.

When <done means> holds and is committed, print <promise>COMPLETE</promise> on its own
line. If you hit a blocker you cannot resolve, write it into <path>, commit, and stop
without printing the signal.
```

## What each slot is doing

- **One sentence, then "done means".** The objective and its completion criterion. A run
  stops when the work looks done, so the criterion is what decides whether it is.
- **Read these first** carries context as pointers, not copies. A path the run can open
  beats a paragraph summarising it, and it cannot go stale in the prompt.
- **Verify with a command.** The check closes the loop without the owner in it: the run
  does the work, runs the check, reads the result, and iterates. A unit with no command
  to run is a unit to keep for the keyboard.
- **Environment facts** are the things no file in the repo confesses: what is mounted,
  what is missing, and what to do instead. Say what the sandbox cannot reach, so the run
  records the command for the host rather than inventing a way around it.
- **Out of scope** is the boundary. Several runs on one repository at once will each
  wander into the others' files unless each one's edge is named.
- **Leave behind** is the output format. Evidence in a file survives the container; a
  claim in the final message is harder to check and easy to lose.
- **The signal, and the way out.** One token for done and one for blocked, so the status
  is unambiguous to whatever reads `result.json` next.

## Two or three units at once

Write each prompt separately, even when the units are siblings, so one unit's trouble
cannot rewrite another's scope. Where the units touch the same files, say so in each
prompt's **Out of scope** and merge them in the order you wrote them.

Try the first unit's prompt on the first unit before launching the rest. Most prompt
defects show up in the first few minutes of the first run, and fixing one prompt is
cheaper than recovering three runs.
