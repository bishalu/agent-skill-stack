---
name: dispatch-sandbox-agents
description: Dispatch unattended work to agent-sandbox runs. Turn a job or a ticket set into runs, write each run's prompt, choose its size, model and effort, launch under a quota cap, then recover, review and merge the branches that come back. Use when work is being handed to sandboxed agents, or tickets are being worked unattended. A spec's numbered milestones with exit criteria belong to milestone-supervisor, and authoring a skill or an agent-facing document belongs to writing-for-agents.
---

# Dispatch sandbox agents

Two roles. The **orchestrator** is this session, on the host, holding the owner's
credentials and the only account that can push. A **run** is one headless Claude Code
session in a disposable sandbox worktree: one unit of work, its own branch, one signal.

Mechanics belong to agent-sandbox. Read `agent-sandbox run --help` once per session and
take every flag, default and refusal from there.

## 1. Cut the work into runs

One run owns one unit: one bug, one ticket, one sweep. Each unit's prompt states its
objective, the output it must leave behind, the tools and sources to use, and its
boundaries. A unit with those four written down is dispatchable; one without them is a
question for the owner.

**Before an eval or benchmark unit, read the registry:** `sandbox-harvest --registry`. It holds
every model measured at every position, from every sandbox. Dispatch only the rows that are
missing, or that a new model version, a prompt or schema change, or a harness fix has
invalidated.

- **A job with no spec** ("fix these three bugs unattended"): one self-contained prompt
  per unit, from [`references/job-prompt.md`](references/job-prompt.md).
- **A spec and its tickets**, from `/to-spec` and `/to-tickets` (often after a
  `/wayfinder` map): work the **frontier**, the tickets whose blockers are all done.
  Each run still builds with `ce-work` and reviews with `ce-code-review`; `/implement`
  and `/implement-spec` stay at the keyboard. `python3 scripts/frontier.py <path>` prints
  `ready`, `blocked` and `done` from the local ticket files; one reusable prompt from
  [`references/ticket-prompt.md`](references/ticket-prompt.md) serves every run, filled
  per run with `--arg TICKET=NN`.
- **A spec's numbered milestones with exit criteria**: `milestone-supervisor` owns those.

Four kinds of work stay at the keyboard: ambiguous requirements, production-critical
changes, work needing knowledge from repositories the sandbox cannot see, and a design
decision the owner would weigh. Settle or split those first, then dispatch the rest.

## The CE lifecycle, enforced

Every run's prompt carries the block below, verbatim (its first line is the marker the gate looks for). The run's first action is `engineering-router`, which names one lifecycle owner per phase, the supporting skills and any escalation: thin specs plan with `ce-plan` first, detailed ones start at `ce-work`, and every run builds with `ce-work` (or `ce-debug` for diagnosis) and ends with `ce-code-review`.

```
CE lifecycle (mandatory, owned by the engineering router, in this order):
1. Your FIRST action is the Skill tool with `engineering-router` on your ticket or job. Follow its answer: the single lifecycle owner for each phase, the supporting skills that advise that owner, and any specialist it escalates to (for example `differential-review` when the work touches secrets, auth or external calls). Re-enter the router whenever the work moves to a new phase.
2. Planning: when the spec is thin (no Files, Approach and test scenarios, and no acceptance criteria concrete enough to code against), the planning owner is `compound-engineering:ce-plan`. Save its plan under `docs/plans/` and commit it before writing code. A detailed spec skips this step.
3. Building: always `compound-engineering:ce-work`, or `compound-engineering:ce-debug` when the router names a diagnosis phase. Use `compound-engineering:ce-optimize` for a measured loop.
4. Before the completion signal, run `compound-engineering:ce-code-review` (the CE review, not the built-in `code-review` skill) on your branch's diff and fix what it confirms.
5. If a lesson cost real time, record it with `compound-engineering:ce-compound` into `docs/solutions/`.
```

The gate ships with this skill: [`hooks/sandbox_ce_gate.py`](hooks/sandbox_ce_gate.py), a
`PreToolUse` hook on Bash. Register it once with `scripts/install.sh --hooks` in the skill
stack; `--hooks --dry-run` prints the change first. It then holds three moments:

- **At launch:** it refuses an `agent-sandbox run` whose prompt lacks the block, a mount of `~/.aws` or a `.env`, or an Opus launch over the cap. It grades the spec (the ticket's plan unit, or the job prompt) as detailed or thin and records what the run owes in `~/agent-sandbox/ce-expect/`.
- **While a run works:** it refuses `agent-sandbox enter <id> -- <cmd>` while that run's prompt run is still going, because entering with a command overwrites the run's status record. Interactive `enter <id>` passes, and so does `claude -p --resume <session>` once the run has stopped, provided the resume prompt names `compound-engineering:ce-code-review` exactly whenever the run has not run it yet. A resume re-sends no lifecycle block, and a resumed run once read "run ce-code-review" as the built-in `code-review`.
- **Inside the run:** every new sandbox's own Claude carries `hooks/ce_lifecycle_guard.py` (seeded from `~/agent-sandbox/templates/agent-home/claude/`), active only when the prompt carries the block. Until the session invokes `compound-engineering:ce-work` (or `ce-debug`), it refuses `Write`/`Edit` inside `/workspace` and `git commit`, except a plan under `docs/plans/`. The session cannot stop, up to three refusals, while it has built without ce-work or without a completed ce-code-review record (`metadata.json` beside `report.md`) covering its commits. It copies those records into the run's agent home. S5 of vibeset-audio-embed announced ce-work, never invoked it, and wrote the code itself; this is what stops that while it happens.
- **At merge:** it refuses a `git fetch`, `pull`, `cherry-pick` or `merge` of `agent-sandbox/<id>` unless the run's record shows `engineering-router`, an implementation owner (`ce-work` or `ce-debug`) and `ce-code-review`, plus `ce-plan` when the spec was graded thin. For a run seeded with the guard, it also requires one of the run's own review records to name a commit this landing brings in, with a report and a verdict other than "Not ready": invoking the review skill and then dispatching reviewers by hand leaves no record and is refused. It reads both records a run can leave: `stdout.log` from the launch, and the session jsonl under the run's `agent-home` that a resume writes instead. Every run a command lands is judged, and one refusal refuses the command.

Landing a run that skipped its review? Run `compound-engineering:ce-code-review` on the
run's branch tip yourself (in `~/agent-sandbox/worktrees/<id>`, before `agent-sandbox rm`),
apply what it confirms, then write the reviewed commit into the marker with
`git rev-parse <ref> > ~/agent-sandbox/runs/<id>/host-reviewed`. The gate accepts that
commit or an ancestor of it only when a completed ce-code-review record (its
`metadata.json` beside `report.md` or `review.json`) names that same commit as its
`head_sha` with a verdict other than "Not ready". Reading part of the diff is not a
review, and an empty marker is refused. Commits the run made after your review are refused
rather than carried through on the strength of it. A fetch passes on the marker alone,
because a fetch lands nothing and is what makes the commits local in the first place; the
cherry-pick or merge that follows is the one checked against the reviewed commit.

**What the gate does not catch.** It reads the command, so name the branch in the git
command: a branch arriving through a substitution, a variable, a nested `sh -c`, an `xargs`
template or a wildcard refspec is refused rather than guessed at, because the gate cannot
tell which run it would be landing. `git rebase`, `am`, `apply` and `reset --hard` can
carry a run's commits and are not gated, and neither is a landing that names a commit
instead of the branch (`cherry-pick FETCH_HEAD` after a fetch). The run's own record is
the run's own output, so it is a reminder rather than a receipt: the `host-reviewed`
marker, written by you on the host, is the receipt.

## 2. Size, model and effort

| The work | Ambiguity | Blast radius | What it runs | `--tag workload=` | `--model` | `--effort` |
|---|---|---|---|---|---|---|
| Mechanical sweep: a rename, a lint fix, a typo, a fixture | none | one file at a time | LLM and API calls | `llm` | `sonnet` | `low` |
| A bug with a reproducer, a flaky test, a feature behind a stated interface | low | one module | unit tests | `test` | `sonnet` | `medium` |
| A tracer-bullet ticket with its criteria written and its seams agreed | low | one vertical slice | unit tests | `test` | `sonnet` | `high` |
| A ticket leaving a choice open, or crossing a shared interface or a schema | some | several modules | unit tests | `test` | `opus` | `high` |
| A wide refactor's expand or contract step, or a migration | some | the whole tree | full suite | `test` | `opus` | `xhigh` |
| Anything that builds, trains or infers locally, or drives a browser | any | any | all of it | `build`, `ml`, `browser` | from the row above | from the row above |

The last row sets size only: its tag is what `--size auto` reads, and the model and
effort stay those of the row that describes the work. Two rules travel with the table:

- **Escalate on evidence.** An `oom` result, or an incomplete result at low effort,
  moves the next choice one row up. Write the pair that worked into the ticket's notes
  or the job's notes, so the next dispatch starts where this one ended.
- **Opus is the ceiling.** Choose under it rather than around it; the CLI refuses the
  rest before a sandbox exists.

## 3. One credential per run

Each run gets the least it needs, scoped to itself, mounted read-only, and deleted after
it exits. Never the whole `~/.aws`: a single-profile copy, or a short-lived federated
token with a session policy naming only the calls the work makes.

```bash
aws sts get-federation-token --name run-$ID --duration-seconds 43200 \
    --policy file://bedrock-only.json --query Credentials --output json > /tmp/$ID/sts.json
# write those three values as [default] into /tmp/$ID/aws/credentials, mode 600, then:
agent-sandbox run . --mount /tmp/$ID/aws:/root/.aws:ro ...
```

## 4. Launch detached, then wait

```bash
for N in $(python3 scripts/frontier.py .scratch/<slug> | python3 -c \
           'import json,sys; print(*[t["n"] for t in json.load(sys.stdin)["ready"]])'); do
  nohup agent-sandbox run . --new --prompt-file /tmp/ticket.md --arg TICKET=$N \
      --tag ticket=$N --tag workload=test --model sonnet --effort high \
      --max-iterations 3 --timeout 4h --json > /tmp/run-$N.json 2>&1 &
done
wait
```

Detached, because leaving the operator shell ends everything in the container. `wait`
rather than a sleep loop: each run records its own outcome, so there is nothing to poll.

**Quota is a resource too.** Four Opus runs in parallel hit the shared Claude usage limit
on 2026-10-14; the owner has since set the cap at four Opus runs at once across the machine
(2026-10-15). Keep every mechanical unit on Sonnet, and let agent-sandbox admission bound the
total number of runs. When the limit stops a run, its session is still there:
`agent-sandbox enter <id> -- claude -p --resume <session-id> "continue the ticket"` once
the limit resets, which pays for that context once rather than twice.

When a ticket's text changes while its run is still waiting for admission, that run has
produced nothing. Cancel it, then dispatch the new text.

## 5. Recover by status

`runs/<id>/result.json` carries the outcome, and a failed run's workspace is kept, so the
branch and the transcript both survive for reading.

| Status | What happened | What to do |
|---|---|---|
| `complete` | the run printed its signal | review and merge it |
| `incomplete` | turns ran out first | read the branch and the ticket, then resume the session one effort up with more iterations |
| `oom` | killed at its size, and the one automatic resize also failed | re-dispatch with `--size large` and the workload tag the table gives it |
| `timed_out`, `idle_timeout` | the wall clock, or silence | the unit is too big or too vague: split it, sharpen the prompt, dispatch again |

A ticket run that hit something it could not resolve says so in its own file, under
`## Blockers`. That ticket, and any ticket naming a blocker `frontier.py` cannot
resolve, stays out of `ready` until an owner has cleared it.

## 6. Review and merge on the host

A sandbox agent cannot push, so the branches land here.

1. Read what came back: `git log --oneline main..agent-sandbox/<id>` and its diff, plus
   the run's own evidence, which is the test counts and commands in the ticket's
   `## Implementation notes` or in the final message.
2. Merge into a clean tree only. Check `git status --porcelain` first and stop if it is
   not empty: the owner's uncommitted work outranks every run.
3. Merge one branch at a time in ticket order, then re-read the frontier. A merged ticket
   usually opens the next one, which is the next dispatch.
4. Report per unit: the status, the evidence, and what the owner still has to do. A unit
   nobody merged is named as unmerged, never as done.
5. Keep what the run learned:
   - Run `sandbox-harvest <id>` so its eval reports reach the shared MLflow registry
     (`~/agent-sandbox/mlflow`).
   - Run `ce-compound` for each costly gotcha it hit.
   - `agent-sandbox rm` archives transcripts, uncommitted work and branch-only commits to
     `~/agent-sandbox/archive/<id>/` before deleting, so removing a finished sandbox loses
     nothing.
