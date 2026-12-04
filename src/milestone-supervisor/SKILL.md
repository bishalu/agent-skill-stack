---
name: milestone-supervisor
description: Supervise a spec's numbered milestones being built unattended by sandboxed agents running the Compound Engineering loop. Set a project up for it, launch and watch a milestone, review its report and learnings, do or escalate owner actions, carry corrections backward and forward, merge and ship. Use when a spec has milestones with exit criteria and the owner is away from the keyboard.
---

# Milestone supervisor

Three roles. The **owner** is the human. The **supervisor** is this session: long-lived, on the host, holding the owner's tools and credentials. A **milestone agent** is one autonomous Claude Code run inside a disposable sandbox worktree, owning one milestone through the Compound Engineering loop. The agent plans, builds, reviews, commits and writes learnings. The supervisor verifies, fixes the environment, ships, and carries knowledge between milestones. Neither does the other's job, and neither approves anything: approvals are the owner's, typed at a terminal.

A project without a `.milestones/` folder is not set up: read [`SETUP.md`](SETUP.md) and do that first. Everything below assumes the driver, the folder, the CE config and the permission rules from there exist. The driver's header comment (`run-milestones.sh` next to this file) is the reference for every verb, key and refusal; this file says when to use them.

## How the agent uses Compound Engineering

Each milestone runs as three processes, each its own `enter` with its own session id and model: **plan** (`ce-plan` on the Durable contract, then `ce-doc-review`), **implement** (`ce-work mode:return-to-caller`, then `ce-simplify-code`) and **review** (`ce-code-review apply:local` with its reviewers dispatched on their tiers, `ce-compound`, the report and residuals, `ce-handoff`). The steps and each phase's handoff live in `templates/phases/*.md`, installed as `.milestones/phases/`. The driver starts a phase only when its predecessor's handoff is committed, checks the review's artifacts (report, residuals, the three strong reviewers' files, `acceptance.json`) before the gate, and stops the unit as `phase-incomplete:<phase>` when one is missing. `grade.py loop-check N` reads the transcripts for whether each step ran and produced its outcome; `integrate` records a miss as a finding.

The supervisor does the shipping tail through `run-milestones.sh integrate`: merge, scan, gate, acceptance, delivery guard, push. Learnings ride forward only through that merge, which is why merge precedes the next brief.

## At session start: resume

A supervisor session can die under a running milestone; the units keep running, and a VM death ends everything at once. The first acts of a session, in order:

1. Read `.milestones/STATUS.md`: where every milestone stands (merged commit, gate evidence, unmet criteria, blockers, next action). A Next action starting `ESCALATED:` is an exhausted budget waiting on the owner (see [`APPROVALS.md`](APPROVALS.md)).
2. `run-milestones.sh status`: each sandbox's state, derived from Docker, the launcher and the systemd unit.
3. `run-milestones.sh resume`: for every sandbox that is not running or finished, what happened and the exact finishing command. Read the diagnosis against the log before issuing it with `--issue`, because a wrong finishing turn costs a model run and can double-apply fixes. `agent-sandbox status --reconcile` corrects run records whose containers are gone.
4. `run-milestones.sh audit`: one line per STATUS row with a Merged commit, `verified`, `stale`, `unverified` or `pre-evidence`. It writes nothing. A `stale` or `unverified` row is a finding for the owner: that commit reached the remote without a delivery record that still holds.

Done when every sandbox of this project is running, finished, or has its finishing turn issued and recorded in `chain.log`, and every audit line that is not `verified` or `pre-evidence` is written into `chain.log` with what you will do about it.

## Per milestone

Run these in order for every milestone. Each ends on a condition you can check.

### 1. Brief

Write `.milestones/notes-N.md` before launching. It carries only what a learning or the spec cannot: the branch to merge first, the files to extend rather than rewrite, a reading that moved, an owner action still open from the previous report. Everything durable goes elsewhere: a correction the supervisor made becomes a learning via `ce-compound mode:non-interactive` on the host, and a rule that every later milestone must honor becomes a pack rule. `ce-plan` reads both without being told. Open the notes with the header in `templates/notes-header.md` (`requires`, `written_against`, `touches`): launch refuses while a required milestone is unmerged or a touched path moved since the notes were written, and the fix is to re-read and re-date them. Open residuals from earlier reports whose paths overlap `touches` reach the brief as quoted evidence; when a milestone resolves one, close it with `run-milestones.sh residual close <id> "<reason>"`. Commit the notes on the integration branch; a supervisor commit that changes only `.milestones/` is allowed ahead of the upstream.

Done when the notes hold nothing a learning, a pack rule or the spec already says, name every upstream change that touches this milestone's inputs, and state the dependency reading: which milestones this one needs merged first, and which it may run beside.

### 2. Launch

From the project root:

```
~/.claude/skills/milestone-supervisor/run-milestones.sh N [--sandbox ID]
```

A launch writes `.milestones/acceptance/N.json` from the milestone's `Exit:` paragraph when it is absent, and refuses (exit 2, nothing launched) when the record and that paragraph disagree or when no criteria extract: the record is the single copy of the exit criteria. The brief carries them as `N.c<i>: <text>` lines with the rule to cite the ids in the plan and report rather than restate them, so the report's measurements line up with the acceptance record without a second copy to drift.

Every launch runs `agent-sandbox doctor --quick` and the `DRIFT_CHECKS` probes first and refuses on a failing row or a host-local value that names dead infrastructure, naming it in `chain.log`: fix or escalate that row. The driver launches one milestone per call as a transient systemd user unit, so the run outlives this session, and returns as soon as systemd accepts the unit, printing the unit name and its log path under `logs/milestones/`. It refuses two milestones in one call: the supervisor reviews each milestone on its own. Fresh sandbox when the milestone opens a new area; `--sandbox` with the previous id when it builds directly on that branch. A deploy milestone needs `--deploy`, and the owner's yes before that flag. A launch of a milestone whose attempt budget is spent refuses (see [`APPROVALS.md`](APPROVALS.md)).

Resources come from `.milestones/config`: `MEMORY` and `CPUS` for every milestone, `MEMORY_N` and `CPUS_N` for one; likewise `MODEL` and `EFFORT`, with `MODEL_N` and `EFFORT_N`, for the model and effort the agent runs at, and `MODEL_PLAN`, `MODEL_IMPLEMENT`, `MODEL_REVIEW` (each with `_N`) for one phase. The usual split is `MODEL_IMPLEMENT=sonnet` with plan and review on Opus: implementation is most of a milestone's tokens, and most of those are cache reads. The driver refuses any model above Opus 5, or one it does not know, at launch and at `--continue`. Set them from the milestone's shape: a milestone that plans a new subsystem, touches an external boundary or deploys gets the strongest model at high effort; a docs, measurement or follow-up milestone runs a tier down. Unset means the sandbox account's default, which is not necessarily the supervisor's own model, so set `MODEL` explicitly. The cap for everything the supervisor runs, in the sandbox or as its own subagents, is Opus: the supervisor session may run on a stronger model, and the agents and subagents must not inherit it. When dispatching subagents, pass the model on every call: `opus` for the strong tier (correctness, security, adversarial reviewers, validators, fix workers), `sonnet` for the rest. Write the reason next to the key. Size them to the job: a milestone that runs onnxruntime or a full test suite gets more memory than a documentation milestone, and the host's admission budget bounds the total. Admission inside `agent-sandbox` refuses a launch when the memory budget, the memory floor, the disk floor or the memory log's freshness says no, with exit code 3 and the reasons; the driver writes them to `chain.log`. A refusal is information, not a retry.

Every edit to `.milestones/config` or `config.local` changes the gate definition hash, so the owner has to approve the new definition before the next delivery (see [`APPROVALS.md`](APPROVALS.md)). Batch config changes and ask once.

`run-milestones.sh config N` prints what milestone N resolves to (resources, model, lane, evaluation, gate setup, each gate step, where integrate gates, budgets); read it before a launch you have not run before.

**Choosing the shape.** Independent milestones run in lanes; tightly coupled work runs in one sandbox with an evaluator.

- Two milestones may run at the same time when neither the spec nor their plans put them in sequence: neither consumes the other's output, they do not both write the same mutable dataset, and they do not rewrite the same modules. Give each its own `LANE_N`; milestones that share a dataset or modules share a lane. agent-sandbox holds one milestone lock per repository and lane, and the driver refuses a launch while `STATUS.md` shows another milestone in the same lane not yet pushed. Admission's memory budget bounds how many run; raise it for a parallel pair only when the host's memory log shows room, and remember a host-route gate in `integrate` is not counted by admission. Each milestone is still reviewed and integrated on its own, and the second `integrate` gates a tree that already holds the first.

  Decide "the same modules" from the files each milestone will actually edit, not from the screens it owns. Two milestones whose screens do not overlap still collide when both add an endpoint to one service module, a field to one schema, a recipe to one task file, or a dependency to one lock file; the shared files are usually the service's app and models, the task runner, the lock file and the generated API client. Read the spec sections for the endpoints and the data each milestone adds, and put them in one lane when those land in the same file. The second `integrate` then hits a conflict the driver refuses and cannot regenerate, and the cost is a follow-up turn to resolve it, which is more than the parallel run saved. `REGENERATE_ON_CONFLICT` covers only generated artifacts; a conflict in hand-written code is always a merge someone has to do.
- Work whose parts only make sense together (a contract and its only consumer, a schema and the screen that reads it) stays one milestone in one sandbox with `EVALUATE_N=1`. Splitting it into lanes buys parallelism and pays for it in merges and re-measurements.

Right after launching, read `run-milestones.sh status`. Done when it lists the new sandbox as running under its unit, and each `logs/milestones/milestone-N-<phase>.prompt` reads as a complete brief: spec section, standing rules, notes, open residuals, its phase's steps and handoff.

### 3. Watch

`run-milestones.sh status` is the watch. It derives each sandbox's state from Docker, the launching process and the systemd unit, never from what the run record says, and labels it: running, waiting (admission is holding the launch until the budget has room), finished, vanished (container gone, no report committed), finished-unrecorded (the run ended without a committed report, or the report is committed but the gate never ran; `resume` prints the finishing command for either), phase-incomplete:<phase> (a phase stopped without its handoff), auth-expired (a 401 in this run's own log segment, named by phase), orphaned (container up, launcher gone). Arm one watch per sandbox, in the same message that launches or continues it, firing once on any state other than running or waiting, then exiting; a watch that only knows the happy path is silent through a crash, and silence looks like running. Poll `status` once a minute at most.

A launch and a `--continue` both run as systemd units, which report to `status` and to nothing else. Only the watch or the roll call below turns one of them finishing into something you find out about.

**Silence is not a pass.** Take every verdict from the thing that produced it, because this project keeps manufacturing green readings three ways and has been burned by all three: a watch that knows only the happy path stays quiet through a crash; a suite whose gitignored inputs are absent skips its exit tests while `pytest -q` prints green; and a long command read through `| tail` hands back the exit status of `tail`. So run a long command with its output to a file, read the status from the command itself, then read the file:

```
cmd > "$out" 2>&1; echo "EXIT=$?"; grep -cE '^(PASS|FAIL)' "$out"; tail -20 "$out"
```

A count of both outcomes beats a glance at the end: a run that died halfway prints no failure at all, and only the missing passes show it.

A vanished run is usually not a crash: the agent finished one long assistant turn partway through the loop, which is a limit of headless runs. Turns end soonest when the agent dispatches subagents and waits on them, so the standing rules tell the agent to implement inline and commit per unit; a finishing turn that repeats that instruction ends the pattern. `run-milestones.sh resume` reads the log's last output, prints the diagnosis and the finishing command per sandbox, and issues it with `--issue`. For a stopped phase, `resume` prints `--from-phase <phase>`, which resumes that phase's session by id on its model and runs the phases after it and the gate; a bare `--continue` resumes the newest phase session, which after a failed gate is the review's. A relaunch would re-brief and lose the conversation.

**A finishing turn states the invariant and the evidence, not a cause.** Say what must hold ("every milestone 14 flow passes in a full run"), quote what shows it does not (the run, the step, the line), and list the remaining steps in order. A theory of the cause goes after both, labelled as a hypothesis the agent may discard. Three times in two days the supervisor's guessed cause was wrong while the stated constraint did the work: milestone 13's parallel workers, milestone 21's two session rows, and the repository lock blamed for milestone 14's stall, which milestone 14 measured at 0.002 s of wait and traced to a live model call with no deadline. Every `--continue` counts against the milestone's finishing-turn budget. Auth-expired needs the owner's re-login before the finishing turn.

While a sandbox runs, the supervisor stays light on the host: at most two of its own subagents at once, no `agent-sandbox build` (the guard refuses it while a container runs), no second milestone unless the lane test above clears it, and no full `install.sh` of the skill stack (it reinstalls plugins the sandboxes mount; switch only the skill link). The memory log under `agent-sandbox memlog show` tells whether the run approached the floor; write that into the review.

**Roll call.** Whatever returns control — a watch firing, a background command finishing, a subagent reporting, the owner speaking — starts with `run-milestones.sh resume --auto-recover`, `run-milestones.sh status` and a look at every background job this session started, before anything else. Then act on everything that moved, not only the thing that spoke.

`--auto-recover` issues a finishing turn for a revoked token and for nothing else. The owner cannot always avoid a host re-login, since the app can sign them out, and a re-login revokes the token every running agent holds. The loss is bounded to that turn's uncommitted work; commits survive on the branch, and a fresh turn reads the bind-mounted credentials. It retries once: when two turns in a row are refused, the owner is signed out and it stops rather than spending runs to be refused again. Jobs finish on their own schedules, so an event carries news of one and says nothing about the rest, and the one you are not thinking about is the one holding up the queue behind it.

The roll call is what makes a missed watch cost minutes instead of hours. On 2026-09-17 a finishing turn committed its fix fourteen minutes after it was issued; no watch was armed, the next arriving event belonged to an unrelated four-hour subagent, and the finished work sat for 3 hours 54 minutes with milestones 14, 17 and 18 queued behind it.

Done when every sandbox in flight has a watch armed and the roll call has run.

### 4. Review

Read the report, then the CE artifacts, then the evidence, then the tree. In order:

1. Every exit criterion in the spec section has a measured number beside it in the report. A criterion with a sentence and no number is unmeasured.
2. The gate evidence line (`gate pass ... sha=<12> tree=<12> def=<12> ... evidence=<bundle>` in `chain.log`) names the sandbox branch's head. Rerun `--gate` when it names an older commit. The report's gate table quotes that line, not a run of the agent's own.
3. The sealed evidence bundle behind that line, not only the line: `logs/milestones/evidence/<bundle>/evidence.json` (its sha256 is the `seal` line in `chain.log`) and the step logs under `steps/`. Check that each step ran the tests the report claims, that `dirty` is false, and which steps were `not run`. A gate with no `integration` step, on a milestone whose contract touches a store, a service or the browser, is a finding: its checks never exercised the thing the milestone promises.
4. The CE trail exists: `grade.py loop-check N` passes, or each miss it names has a written verdict. A milestone with code and no plan or no dispatched review skipped the loop.
5. The "Owner actions needed" section, classified per step 5.
6. The decisions list against the spec section, reading for scope narrowed without saying so. Log a `spec-clarification` finding per report decision that departs from the spec's wording (`kind=reinterpretation`), per appendix that contradicts another (`kind=conflict`), and per appendix contract no exit criterion covers (`kind=uncovered-appendix`). These are spec losses, not defects a stage caught: the report counts them by kind in their own section and keeps them out of the per-stage catch statistics.
7. Test integrity. `integrate` refuses every weakening-scan hit (an added skip or xfail marker, a removed assertion, a removed test definition, a deleted test file, a changed snapshot, a gate-config change) that has no owner approval of its current blob. A test file that only gains tests and assertions is no hit, so every hit is a specific signal worth reading. The report's "Test expectation changes" section is information for the owner and approves nothing. Read the listed diffs yourself, because the scan forces a change to be approved and cannot judge whether a rewritten assertion is weaker, and put each hit in front of the owner with your reading of it.
8. The data invariants from the pack, by counting: rows, distinct keys, sources. Then rebuild a handful of output rows from the data through the real code path and compare with the report's rows. A summary can say ten of ten while three rows are wrong underneath.
9. The run's memory, from `agent-sandbox memlog show --since <launch time>`: the container's peak, the host's minimum available, and the suggested `--memory` it prints (peak plus half, rounded up). Write the peak into the chain log and set the next milestone's `MEMORY_N` from it when the next job resembles this one. A minimum that approached the floor is a finding about the host, not the agent.
10. When `config N` shows `EVALUATE=1`: dispatch one independent evaluator on `opus` with [`EVALUATOR.md`](EVALUATOR.md), filling its three slots: the milestone section verbatim, `EVALUATE_TARGET` from `config N`, and the checkout path, which is either a fresh sandbox of the milestone branch or the host checkout with that branch checked out; state which in the chain log. Write its result to `.milestones/evaluation-N.md` and commit it before `integrate`: it is outside the metadata allowlist, so committing it after the gate makes the gate's bundle stale. Reproduced findings become a finishing turn; criteria that need the owner's sign-in to a third-party account stay marked `owner action required` until the owner confirms them, and `integrate` refuses while any remain.
11. Acceptance and planted defects, below.

Write the Unmet criteria, Open blockers and Next action cells of the milestone's `STATUS.md` row.

Done when each item has a written verdict in the chain log, pass or the specific gap, every finding is logged as an event (see [`LOGGING.md`](LOGGING.md)), and the STATUS row says the same.

#### Acceptance and planted defects

A criterion is met only when a passing gate step proves it. [`EVIDENCE.md`](EVIDENCE.md) carries
how a criterion is bound to evidence, what `integrate` refuses when it is not, and the planted-defect
protocol that tests whether the gate would have caught a real one. Read it when reviewing criteria,
when a delivery refuses as acceptance incomplete, or before running a planted defect.

### 5. Fix or escalate

Every owner action is one of three kinds. Sort each, then act.

- **Within the supervisor's tools**: a policy statement, a spend limit in a cloud account, a model subscription, a bucket, a seed file. Do it, record it in the milestone report, log it as an intervention, and give the sandbox a follow-up turn to re-take the readings it blocked:
  ```
  run-milestones.sh --sandbox ID --continue "The owner has done X. Re-take Y and update the report. Leave Z untouched."
  ```
  A follow-up turn continues the sandbox's last conversation, so it is a paragraph, not a re-brief. Without `N`, `--continue` takes the milestone from the sandbox's milestone tag.
- **Outward-facing or costly**: a deploy, a public endpoint, spend above the budget. Put the exact action and its cost in front of the owner and wait.
- **A scope change**: state the concern in two sentences, continue with everything else, and leave the cut to the owner.

Owner approvals (below) are never within the supervisor's tools: put the exact `approve` command in front of the owner.

Done when every owner action is either done and re-taken, or in front of the owner with a cost attached.

### 6. Coordinate

A milestone moves things outside itself in two directions. Check both before merging.

- **Backward**: a change here invalidates a reading, a fixture or a report in an earlier milestone. Re-take it: a follow-up turn in that sandbox if it still exists, otherwise the re-take on the host, and the earlier report updated either way. A report describing data that no longer exists is a defect.
- **Forward**: a decision here constrains later work. A one-milestone fact goes into the next `notes-N.md`. A rule every later milestone must honor becomes a pack rule with an `applies_when`. A lesson becomes a learning.

Done when no report in the repo describes a state that is no longer true, and every forward fact has landed in notes, pack or learning.

### 7. Ship

Nothing merges itself; the sandbox cannot push. From the project root, on the integration branch:

```
~/.claude/skills/milestone-supervisor/run-milestones.sh integrate <sandbox-id> [N]
~/.claude/skills/milestone-supervisor/run-milestones.sh integrate <sandbox-id> [N] --evidence logs/milestones/evidence/<bundle>
```

The two forms run the same checks and the same delivery guard; `--evidence` only replaces the gate run with a sealed bundle of the existing merge. In order, `integrate`:

1. refuses when the milestone's attempt budget is spent;
2. refuses tracked changes outside the metadata allowlist (`STATUS.md`, `events.jsonl`, `grades.jsonl`, `acceptance/`, `approvals/` and `mutations/` under `.milestones/`), the wrong branch, a branch behind its upstream, or one ahead of it with anything but this sandbox's merge, fixes on top of it, or supervisor commits touching only `.milestones/`;
3. refuses a sandbox branch that touches `.milestones/`, adds or changes a path the host's `.gitignore` ignores, or has no milestone report;
4. merges (with `--evidence`, the merge must already exist). A conflict only in paths `REGENERATE_ON_CONFLICT` names, with `REGENERATE_COMMAND` set, is resolved mechanically instead of refusing: after the candidate checks and the weakening and gate-config scans pass, `integrate` takes the integration branch's side of those paths, runs the command in a temporary worktree of the merge seeded from `SEED_PATHS` with its own `TMPDIR` (never in the owner's checkout), copies only those paths back, completes the merge and records `signal=regenerated` with the paths on that attempt's integrate event. A failing command aborts the merge as a `conflict` failure, one that cannot start as `environment`; a conflict in any other path refuses as before;
5. refuses a malformed residuals file, and a credential-shaped value in a changed fixture (`FIXTURE_GLOBS`), handoff, residuals file or report; a secret has no approval path;
6. runs the weakening scan and refuses any hit without an owner approval of its kind, path and current blob; a scan that errors refuses;
7. with `EVALUATE_N=1`, refuses without a committed `evaluation-N.md` free of `owner action required`;
8. gates the merge where `INTEGRATE_GATE_WHERE` says: `host` in a temporary worktree seeded from `SEED_PATHS`, or `sandbox` in a fresh sandbox of the merge commit, removed after;
9. checks acceptance, and refuses with the bundle and the commands when a criterion is open;
10. runs the delivery guard, commits the STATUS row with `events.jsonl` (now carrying the residuals and loop-check findings) and `acceptance/N.json`, runs the guard again on that commit, logs a `delivery milestone=N push=<sha> ...` line and pushes exactly that sha.

`SANDBOX_GATE_STEPS` keeps the gate after a milestone's turn to a named subset; `--gate` always runs every step, so the full sandbox gate stays one command away, and a subset bundle never delivers because its unselected steps are recorded `not run: not selected`.

Delivery evidence is one thing only: a sealed bundle directly under `logs/milestones/evidence/` that `integrate` produced for milestone N (`where=host-integrate` or `sandbox-integration`), with verdict pass, `dirty=false`, every step passed and none `not run`, each step log matching its sealed hash, and a gate definition hash equal both to the hash computed now and to the newest owner-approved one. The pushed tree must equal the bundle's tree or differ from it only in metadata allowlist paths. Bundles from a sandbox `--gate` or from `mutate` never deliver, and neither does a host run that skipped a `sandbox-only` step: a project with such steps gates with `INTEGRATE_GATE_WHERE=sandbox`.

A refusal or failure after the merge pushes nothing and keeps the merge local; the log names the pre-merge sha and the `git reset --hard` that drops it, or on a re-run the unpushed commits. Fix forward on the integration branch, or with a finishing turn merged again, and rerun `integrate`. When a later milestone builds on an earlier one that was still moving, it merges that branch first and again before its own exit measurements; write that into its notes. Run `ce-compound mode:non-interactive` on the host for anything the supervisor itself learned during review and coordination.

#### Before another gate attempt

After a gate fails, and before an `integrate` or `--gate` that would gate the same code again, ask what the recorded evidence says:

```
uv run ~/.claude/skills/milestone-supervisor/grade.py compare N
```

Always through `uv run`: the answer comes from duckdb, and a bare `python3` answers `unknown`. Act on its `retry` line:

- `retry-once`: one more gate on the same code. The next ask after that retry answers `decline`.
- `decline`: spend no gate on that code. Fix what the answer names (the toolchain that moved, the step that fails across trees), then gate the fix.
- `unchanged`: the evidence says nothing either way; decide as you would without it.

The driver records the same answer on the attempt as a `retry` event and refuses nothing, so a gate spent against a `decline` shows in the report as advice ignored. `run-milestones.sh spend N` shows the attempt budgets as `budget_guard` counts them, with the failed gates split into environment and code failures. A comparison verdict never grounds a budget extension: `approve --as supervisor` refuses a budget entry whose only support is its comparison field.

`integrate` writes the milestone's grade record into its STATUS commit. When `chain.log` says it could not, run `python3 ~/.claude/skills/milestone-supervisor/grade.py record N` yourself. When the owner is next present, ask for their minutes and anything the milestone missed, and amend the same line with `--owner-minutes`, `--missed` and `--regression`.

Done when `chain.log` holds the `delivery milestone=N` line and the push, the milestone's STATUS row shows the merged commit, `run-milestones.sh audit` reads `verified` for it, and `grades.jsonl` has its line.

## Owner approvals, budgets and escalation

[`APPROVALS.md`](APPROVALS.md) carries the approval kinds and what each one covers, who may grant
them under which `APPROVAL_MODE`, the budgets that bound a milestone, and what escalation does. Read
it when the weakening scan hits, when a gate definition or gate config changes, when a budget is
exhausted, or when a milestone escalates.

## Logging

[`LOGGING.md`](LOGGING.md) carries the formats: what belongs in `chain.log`, in a `STATUS.md` row and
in a milestone report, and how each is read back. Read it when writing one or reading one.

## Limits of these controls

The controls stop a headless session and a candidate branch from approving or delivering their own work. They do not stop everything:

- An approvals line committed by hand in the exact format is accepted. The terminal check stops a headless session; it does not stop a process running as the owner's user with a terminal.
- A host-route gate (`INTEGRATE_GATE_WHERE=host`, and `mutate` on that route) runs candidate code as the owner's user, with that user's files and credentials in reach. The sandbox route runs it in a container.
- `logs/milestones/chain.log` and the evidence bundles are ordinary files writable by that user. A seal catches a bundle changed after the fact, not a process that rewrites both the bundle and its seal line.

## Invariants the pack must carry

These break silently across milestones, so they live as pack rules that `ce-plan` grounds in and `ce-code-review` enforces, in the project's own words, each with the `applies_when` that triggers it.

- **Seed, never rebuild, mutable data.** A pipeline that fills a table from sources overwrites refined values with first-pass ones. The agent gets a seeded copy of the current data and reads it; one sandbox at a time owns a mutable dataset, everyone else reads a pinned copy.
- **Replay fixtures are keyed on prompt text.** Changing anything that feeds a model prompt means a new recorded run. Decide re-record or revert at the moment of the change.
- **Derived keys move when derivation changes.** Remap every fixture in one commit and record the mapping as a learning.
- **Tunables live in config.** A bake-off winner is read from config, so the next milestone changes it without a code edit.
- **Every outbound call has a deadline, and the gate never calls a live model.** A socket read with no deadline wedges whatever is waiting on it, and a gate script that sets fewer replay variables than the developer's recipe reaches the network unnoticed.

The standing rules and phase briefs carry the process rules instead: the CE steps above, the report contract, and that there is nobody to ask, so every decision is the agent's to make and record.

## What the supervisor keeps

`.milestones/STATUS.md` is the committed summary: one row per milestone, what anyone opening the repo reads first. Beside it, `acceptance/N.json` holds each criterion's evidence, `approvals/N.md` the owner's approvals, `mutations/N.jsonl` the planted-defect verdicts, `events.jsonl` the typed events and `grades.jsonl` one grade line per change. `logs/milestones/chain.log` is the running record: per milestone, the sandbox id, launch time, gate lines and seals, review verdicts, owner actions taken, follow-up turns given, delivery lines, what moved backward or forward; the sealed bundles sit beside it under `evidence/`. `docs/solutions/` carries the lessons, the pack carries the rules, the project's memory file carries where things live, the milestone reports carry the numbers. One meaning, one place.
