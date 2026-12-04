# Credits

Almost every skill in this stack was written by someone else. This repository adds
curation, routing metadata, a router, and an eval harness. The skills are upstream work
and the credit for them belongs upstream.

## Compound Engineering

[EveryInc/compound-engineering-plugin](https://github.com/EveryInc/compound-engineering-plugin)
by Kieran Klaassen and Trevin Chow at [Every](https://every.to). MIT.

The backbone. Brainstorm, plan, work, simplify, review, compound. It installs unmodified
from the upstream marketplace, this repo changes nothing about it, and it does most of
the work here. The essay behind it is
[worth reading](https://every.to/source-code/my-ai-had-already-fixed-the-code-before-i-saw-it).

## Matt Pocock

[mattpocock/skills](https://github.com/mattpocock/skills) by Matt Pocock. MIT.

Six skills vendored, four with a rewritten `description`. The rewrites change when each
skill activates so it stops racing Compound Engineering. The methodology inside is
Matt's and is untouched: the deep-module vocabulary, the diagnosis loop, the
red-green-refactor discipline. His collection is worth installing whole if you are not
running Compound alongside it. `claude plugin install mattpocock-skills`.

## Vercel Labs

[vercel-labs/agent-skills](https://github.com/vercel-labs/agent-skills) by Vercel Labs.
MIT.

Five skills vendored, all five with adjusted descriptions. The React and Next.js
performance rules, the composition patterns, and the Web Interface Guidelines are Vercel
Engineering's work, and the 40-odd rule files under `rules/` are theirs verbatim.

## Trail of Bits

[trailofbits/skills](https://github.com/trailofbits/skills) by
[Trail of Bits](https://www.trailofbits.com). **CC BY-SA 4.0.**

Two plugins forked into a local marketplace so their routing metadata can be narrowed:
`differential-review` and `supply-chain-risk-auditor`. One description changed. Every
skill body, reference file, agent, hook, and script is theirs unmodified. Eight more
were carried until 2026-12 and dropped for lack of use; MANIFEST.md lists them.

The ShareAlike term matters. The forked plugins under `build/marketplace/` derive from
CC BY-SA 4.0 material, so they stay CC BY-SA 4.0, with attribution and a statement of
changes. `scripts/build.py` writes both into `build/marketplace/NOTICE.md` on every
build. Redistribute this repo's build output and that licence travels with it.

## Amazon Web Services

[aws/agent-toolkit-for-aws](https://github.com/aws/agent-toolkit-for-aws) by Amazon Web
Services. Apache 2.0.

The `aws-core` plugin, forked and trimmed from 21 skills to 8. The trim is the only
change to the skills themselves, which are AWS's work unmodified. The plugin manifest's
description was rewritten, because the upstream blurb advertises CDK, CloudFormation,
Neptune, Keyspaces and the Swift SDK, none of which survive the trim.

## HashiCorp

[hashicorp/agent-skills](https://github.com/hashicorp/agent-skills) by HashiCorp.
**MPL 2.0.**

Three of sixteen Terraform skills, vendored: `terraform-style-guide`, `refactor-module`,
`terraform-test`. The other thirteen are for authors of Terraform providers, or are
Azure and paid HCP products.

MPL 2.0 is file-level weak copyleft. Those three files stay MPL and are marked as such
in their provenance records. The rest of this repo is unaffected.

## Cursor

[cursor/plugins](https://github.com/cursor/plugins) by Cursor, with per-plugin authors.
MIT.

Four skills vendored. `cli-for-agents` is Cursor's, under `cli-for-agent/`. `unslop`,
`why` and `technical-writing` come from the `pstack` plugin, copyright 2026 Lauren Tan. `unslop` edited this
README, which is the most direct credit I can give it.

## Jakub Krehel

[jakubkrehel/skills](https://github.com/jakubkrehel/skills) by Jakub Krehel. MIT.

Two of sixteen skills vendored, both with a rewritten `description`: `better-typography`
and `better-layout`. The type and layout values inside are his and are untouched. The
other fourteen are not carried.

## Ideas borrowed for this repo's own skills

No code, and no licence attaches. These are published practices whose ideas and short
quoted phrases shaped a skill written here, named so the reader can go to the source.
`dispatch-sandbox-agents` draws on all of them.

- [Anthropic, "How we built our multi-agent research system"](https://www.anthropic.com/engineering/multi-agent-research-system).
  The orchestrator-worker split, and the four things a delegated task must carry: "an
  objective, an output format, guidance on the tools and sources to use, and clear task
  boundaries". Scaling effort to the task rather than spending the same on every one is
  the premise of the sizing table. Resuming "from where the agent was when the errors
  occurred" is the quota rule and the recovery step.
- [Anthropic, Claude Code best practices](https://code.claude.com/docs/en/best-practices).
  Give the agent a check it can run, and have it show evidence rather than assert
  success. Non-interactive `claude -p` fan-out with pre-approved tools. The adversarial
  review step a fresh context performs better than the author.
- [Anthropic, Agent Skills](https://code.claude.com/docs/en/skills) and
  [anthropics/skills](https://github.com/anthropics/skills). Progressive disclosure into
  reference files, scripts executed rather than read, and the description as the trigger.
- [GitHub, best practices for Copilot coding agent](https://docs.github.com/copilot/how-tos/agents/copilot-coding-agent/best-practices-for-using-copilot-to-work-on-tasks).
  Treat the issue as the prompt, and give it "complete acceptance criteria on what a good
  solution looks like". Its list of work not to delegate (ambiguous, production-critical,
  needing cross-repository knowledge) is what the skill keeps for the keyboard.
- [Cognition, instructing Devin effectively](https://docs.devin.ai/essential-guidelines/instructing-devin-effectively).
  Brief it as specifically as you would brief a colleague, name the validation steps, and
  do not hand over work that needs design decisions made without guidance.
- [OpenAI, `AGENTS.md`](https://agents.md). A README for agents: durable repository
  guidance belongs in the repository, which is why the ticket prompt points at the repo's
  own lifecycle owner instead of inlining one.
- [mattpocock/skills](https://github.com/mattpocock/skills), `implement-spec`. MIT. The
  frontier and the merger: implementers run concurrently in their own worktrees, a merger
  lands each branch, and finishing a ticket re-opens the frontier.
- The owner's own `implement-ticket.md`, written for the Choon artist-verification
  project. The shape of a working ticket prompt: read-first pointers, environment facts,
  ticket bookkeeping, one completion signal and one way out.

## This repository

The curation manifest, the build and install scripts, the `engineering-router` skill,
the routing eval harness and corpus, the fixture repo, and the documentation. MIT, see
[LICENSE](LICENSE). That is the only original content here.

## What this repository distributes

Nothing upstream. `upstream/` and `build/` are both gitignored, so no skill body,
reference file, script, agent, or hook from any upstream source is published here. What
you clone is the curation manifest, the build and install scripts, the router, the eval
harness and corpus, and the documentation. `scripts/sync.sh` fetches the upstream
sources onto your own machine at build time.

That matters for the two non-permissive licences in the table below. The Trail of Bits
plugins are CC BY-SA 4.0 and the HashiCorp skills are MPL 2.0, and both are copyleft, but
neither attaches to this repository because this repository does not carry their code.
They attach to your `build/` directory once you run the build, which is why
`scripts/build.py` writes a `NOTICE.md` with attribution and a statement of changes into
every forked marketplace it produces. If you redistribute your build output, those terms
travel with it.

`DEVIATIONS.md` quotes upstream `description` strings next to the replacements. That is
the statement of changes those licences ask for, and it is the only upstream text in the
repo.

## Licence summary

| Component | Licence | Holder |
|---|---|---|
| Compound Engineering plugin | MIT | Every Inc. |
| Vendored Pocock skills | MIT | Matt Pocock |
| Vendored Vercel skills | MIT | Vercel Labs |
| Vendored Cursor skills | MIT | Cursor, Lauren Tan |
| Vendored Jakub Krehel skills | MIT | Jakub Krehel |
| Vendored HashiCorp skills | **MPL 2.0** | HashiCorp |
| Forked Trail of Bits plugins (`build/marketplace/`) | **CC BY-SA 4.0** | Trail of Bits |
| Forked AWS plugin (`build/marketplace-aws/`) | Apache 2.0 | Amazon Web Services |
| Everything else | MIT | this repo |
