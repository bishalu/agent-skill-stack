# The ticket prompt

One prompt serves every ticket in a set. agent-sandbox substitutes `{{TICKET}}` from
`--arg TICKET=NN`, so the file is written once, dispatched per ready ticket, and the
ticket file itself carries the work and the result.

## First, find the repo's lifecycle owner

The run must work the way the repository already works, so detect the owner rather than
assuming one:

- A `.compound-engineering/` directory, a `ce-config.yaml`, or Compound Engineering
  commits in the log: the ticket runs `ce-work`, then `ce-code-review`.
- Pocock's skills installed and used in the log: the ticket runs `/implement`, which
  reaches `tdd` and `code-review` itself.
- Neither: name the steps in the prompt, in the repo's own idiom, and say which test
  command is the gate.

Write the owner's name into the prompt's "How to work" block. One owner per run.

## The prompt

```
CE lifecycle (mandatory, owned by the engineering router, in this order):
1. Your FIRST action is the Skill tool with `engineering-router` on your ticket or job. Follow its answer: the single lifecycle owner for each phase, the supporting skills that advise that owner, and any specialist it escalates to (for example `differential-review` when the work touches secrets, auth or external calls). Re-enter the router whenever the work moves to a new phase.
2. Planning: when the spec is thin (no Files, Approach and test scenarios, and no acceptance criteria concrete enough to code against), the planning owner is `compound-engineering:ce-plan`. Save its plan under `docs/plans/` and commit it before writing code. A detailed spec skips this step.
3. Building: always `compound-engineering:ce-work`, or `compound-engineering:ce-debug` when the router names a diagnosis phase. Use `compound-engineering:ce-optimize` for a measured loop.
4. Before the completion signal, run `compound-engineering:ce-code-review` (the CE review, not the built-in `code-review` skill) on your branch's diff and fix what it confirms.
5. If a lesson cost real time, record it with `compound-engineering:ce-compound` into `docs/solutions/`.

You are implementing ticket {{TICKET}} of <project>. The repo is at /workspace, a git
worktree on its own branch.

Read these first:
- `.scratch/<slug>/issues/{{TICKET}}-*.md`: the ticket. Its "What to build" and its
  acceptance criteria are the whole scope.
- `.scratch/<slug>/spec.md`: the reference spec. Do not build beyond this ticket.
- <the domain glossary, the tracker conventions, any ADR for the area>.

Then <the lifecycle owner from above> for this ticket and follow it:
- Work test-first at the spec's agreed seams.
- Run single test files often and `<the full suite command>` at the end.
- Review your own changes with <the review step> and fix what it confirms.
- Commit to the current branch in small, complete commits, ending every message with
  "Co-Authored-By: <the configured trailer>".

Environment facts:
- <read-only mounts and what each is for>
- <what is absent: no GPU, no credentials, no network to the tracker>. Build it, test it
  with fakes or tiny fixtures, and record in the ticket notes the exact command the host
  must run for the real thing.
- Never write outside /workspace. Do not push.

Ticket bookkeeping. When every acceptance criterion is met:
1. Tick its checkbox in the ticket file.
2. Set the ticket's `**Status:**` to `done`.
3. Append a short `## Implementation notes`: what was built, the verification evidence
   (test counts, commands run), and anything left for the host.
4. Commit that too.

When, and only when, the ticket is fully done and committed, print
<promise>COMPLETE</promise> on its own line.

If you hit a blocker you cannot resolve, write it under `## Blockers` in the ticket,
commit, and stop without printing the signal.
```

## Why the ticket file is the interface

The run updates the ticket, so the ticket is both the input and the record. That is what
makes the frontier re-readable: `scripts/frontier.py` reads `**Status:**` for `done`,
`**Blocked by:**` for the edges, and a `## Blockers` section as a ticket an owner has to
clear. Those three strings are a contract between this prompt and that script, so change
them in both places or in neither.

Keep the prompt free of file paths inside the repo and of code. The ticket carries the
scope and goes stale in one place; a path copied into the prompt goes stale in every run.

## On a tracker

The same prompt works against GitHub or Linear: replace the ticket path with the issue
reference, and give the run `--with-github-auth` only when the ticket genuinely needs to
read the tracker. The bookkeeping becomes a comment and a status transition, in the
tracker's own vocabulary, and the frontier comes from the blocking links rather than
from `frontier.py`.
