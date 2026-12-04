# Plan: the `dispatch-sandbox-agents` skill

Date: 2026-10-15. Branch: `agent-sandbox/agent-skill-stack-320515fe`.

The judgment half of a two-part system. `agent-sandbox` is the mechanics half and its
new release (R-27 to R-32) already measures what can be measured: `--size auto` with
learned sizing, peak memory per run, an out-of-memory resize-and-retry, `--model` and
`--effort` under a model ceiling. This skill teaches an orchestrating agent the half no
release can do for it: which runs to make, what to put in each prompt, how big each one
should be, and what to do with the branches that come back.

## Scope

One skill at `src/dispatch-sandbox-agents/`, model-invoked, class ACTIVE, domain
orchestration, built by `build_local()` like the other four skills under `src/`.

| File | Budget | Holds |
|---|---|---|
| `SKILL.md` | 120 lines | the steps, the sizing table, its two rules, review and merge |
| `references/job-prompt.md` | 80 lines | the random-job prompt skeleton |
| `references/ticket-prompt.md` | 80 lines | the reusable ticket prompt, `{{TICKET}}` placeholder |
| `scripts/frontier.py` | ~60 lines | stdlib, reads local `/to-tickets` files, prints JSON |
| `scripts/frontier_test.py` + fixture | - | pytest against tickets in the exact `/to-tickets` format |

Two entry points, served equally. A **random job** has no spec, so the orchestrator
writes a self-contained prompt from the skeleton. A **spec and tickets** set made by
`/to-spec` and `/to-tickets` has one, so the orchestrator works the frontier: one
sandbox per ready ticket, one reusable prompt filled by `--arg TICKET=NN`, and the
agent updates its own ticket file.

## Decisions taken without asking

- **U1 Model-invoked, not manual.** The owner's phrasing for this work ("run this in a
  sandbox", "spin up agents for X") is a request, not a slash command, so the agent has
  to reach the skill on its own. Cost: one always-loaded description.
- **U2 The neighbour is `milestone-supervisor`.** A spec with numbered milestones, exit
  criteria and a `.milestones/` driver stays with that skill. This one takes a one-off
  job or a ticket set. Both the description and one line of the body say so, and an
  eval case holds the boundary.
- **U3 Never restate the CLI.** Flags, defaults and behaviour live in
  `agent-sandbox run --help` and the skill points at it. The skill carries only what the
  CLI cannot know: which flag value this work deserves.
- **U4 Sizing lives in one table** keyed on the four signals the owner named: the kind
  of work, its ambiguity, its blast radius, and whether it runs builds, ML or browsers
  rather than LLM and API calls. The table's `--tag workload=` column is also how
  `--size auto` gets its evidence, so one row sets size, model and effort together. Two
  rules travel with it: an `oom` result or an incomplete result at low effort moves the
  next choice one row up, and nothing goes above the configured ceiling, which is Opus.
- **U5 Three buckets from the script, one flag.** `frontier.py <path>` takes the issues
  directory or the project directory above it, and prints `ready`, `blocked` and `done`.
  A ticket whose file carries a `## Blockers` section is kept out of `ready` and marked
  `blockers_recorded`, because its last agent already stopped on something an owner has
  to clear. Deterministic, so it is code rather than prose. `done` is the ticket's
  `**Status:**` reading `done`, which is the one value `references/ticket-prompt.md`
  tells the agent to write, so the two files cannot drift.
- **U6 Blocked-by parsing is conservative.** Numbers in the `**Blocked by:**` line win;
  failing that, another ticket's title appearing in the line counts; `None` and an empty
  line mean no blockers. Anything else is reported verbatim so a human can see it.
- **U7 Concurrency cap, written as the owner's measurement.** Four Opus agents in
  parallel hit the shared Claude usage limit on 2026-10-14, so the default is at most
  two Opus runs at a time inside a total of four, mechanical units on Sonnet. A run
  stopped by quota resumes its session rather than restarting it.
- **U8 Credentials by example, not by policy.** Two concrete shapes: a one-profile copy
  of `~/.aws/credentials`, or STS `GetFederationToken` with a session policy for
  Bedrock-only work. Both mounted read-only, both scoped to one run.
- **U9 The plan artifact lives at `docs/plans/`**, the Compound Engineering default,
  since this repo sets no `docs_root`.
- **U10 Routing cases go in `eval/corpus.jsonl`**, the convention `ROUTING-EVAL.md`
  documents: a positive that must fire, a negative on the `milestone-supervisor`
  boundary, and the new skill added to the forbid list of three cases that already exist
  there, so it cannot become noise. Those are the two trivial-work negatives
  (`string-typo`, `explain-function`) and the skill-authoring positive `author-a-skill`,
  which belongs to `writing-for-agents` alone. `VERIFICATION.md` is generated, so it is
  left alone.
- **U11 `curation.json` stays untouched.** The owner has uncommitted work in it, so the
  `$local` entry this skill needs is reported in the summary instead. One line is added
  to `scripts/build.py`'s `LOCAL_META` as part of this work, since without it the build
  inventory records the domain as `uncategorised` rather than orchestration.
- **U12 The branches come back to the host.** A sandbox agent cannot push, so review and
  merge are the orchestrator's last step and they live in `SKILL.md`: read
  `runs/<id>/result.json` for the status, read the branch's diff, merge only into a
  clean tree, and leave the owner's uncommitted work alone. A ticket run also leaves its
  evidence in the ticket file, which is what `frontier.py` reads next.

## Sources borrowed

Recorded in `CREDITS.md` in the repo's format.

- **Anthropic, multi-agent research system.** "Each subagent needs an objective, an
  output format, guidance on the tools and sources to use, and clear task boundaries" is
  the shape of both prompt skeletons. Scaling effort to query complexity is the sizing
  table's premise. Resuming "from where the agent was when the errors occurred" rather
  than restarting is the quota rule and the recovery step.
- **Anthropic, Claude Code best practices.** Give the agent a check it can run; have it
  show evidence rather than assert success; `claude -p` fan-out with pre-approved tools;
  the adversarial review step in a fresh context. The ticket prompt's verification and
  review lines come from here.
- **Anthropic, Agent Skills docs.** Progressive disclosure into reference files, scripts
  executed rather than read, and the description as the trigger.
- **GitHub, Copilot coding agent.** Treat the issue as the prompt. "Complete acceptance
  criteria on what a good solution looks like". The list of work not to delegate
  (ambiguous, production-critical, needs cross-repository knowledge) is the sizing
  table's top row and the escalation rule.
- **Cognition, Devin task guidance.** Be as specific as you would be briefing a
  colleague; name the validation steps; do not delegate work that needs significant
  design decisions made without guidance.
- **OpenAI, `AGENTS.md`.** A README for agents: durable repo guidance belongs in the
  repo, not in every prompt. Why the ticket prompt points at the repo's own lifecycle
  owner instead of inlining it.
- **Matt Pocock, `/implement-spec`.** The frontier and the merger: implementers run
  concurrently in their own worktrees, a merger lands each branch, and finishing one
  ticket re-opens the frontier.
- **The owner's `implement-ticket.md`.** The shape of the real ticket prompt: read-first
  pointers, environment facts, ticket bookkeeping, one completion signal.

## Verification

1. `uv run --with pytest pytest -q src/dispatch-sandbox-agents/scripts/frontier_test.py`
2. `python3 scripts/check-doc-refs.py .` and `python3 scripts/check-doc-style.py .`
3. `build_local()` imported from `scripts/build.py` and called directly, which
   materialises the skill under `build/skills/`. The whole of `build.py` cannot run
   here: `main()` refuses when it cannot ask Docker what is mounting `build/`, and
   `upstream/` is gitignored so there is nothing to vendor. Report both.
4. Both entry points dry-run on paper in the summary: a two-fix random job, and a
   three-ticket set with one blocking edge.
