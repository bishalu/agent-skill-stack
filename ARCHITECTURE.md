# Architecture

Seven upstream skill collections, one engineering environment.

The problem is not "which skills are good". It is that four independently authored
collections all describe themselves as the thing to use when you review code, debug a
failure, or plan a feature. Installed side by side, they race.

## The ownership model

Every lifecycle phase has exactly one owner. Everything else advises that owner or waits
to be called.

| Layer | Source | Role |
|---|---|---|
| Lifecycle | Compound Engineering | Owns brainstorming, planning, implementation, debugging, review, PR and CI, shipping, learning. The default. |
| Methodology | Matt Pocock | Disciplines applied inside a CE phase: module design, test-first, deep diagnosis. Separately, the wayfinder bundle, for starting a whole new endeavor larger than one session. |
| Frontend | Vercel Labs | Knowledge overlays for React and Next.js, plus an explicit UI and accessibility audit. |
| Security | Trail of Bits | Specialists that fire on a named security surface, never on "review this". |
| Infrastructure | AWS, HashiCorp | SDK and service patterns, Terraform conventions, module structure, tests. |
| Tooling | Cursor | CLI design, design-rationale archaeology, prose editing, documentation style. |

Compound wins ties. When a non-Compound workflow could plausibly own a phase, it is
either narrowed until it describes a different operation, or demoted to manual
invocation. It is never left to race.

## Invocation classes

| Class | Meaning | Mechanism |
|---|---|---|
| **Owner** | Runs the phase. One at a time. | Broad trigger, Compound only |
| **Passive** | Cheap knowledge that advises whoever is running. | Narrow trigger plus an explicit non-ownership clause |
| **Conditional** | Fires on a narrow trigger, or when the owner hands off. | Trigger names the precondition, negative boundary names the neighbour |
| **Manual** | Expensive, side-effecting, or deliberately user-controlled. | `disable-model-invocation: true` |

Manual is not a soft preference. A manual skill never appears in the model's skill
listing, so it cannot be selected at all. You type `/name`. That is what makes "do not
compete with the default reviewer" enforceable rather than aspirational, and it is where
most of the context-budget saving comes from.

## The wayfinder bundle

Matt Pocock's `wayfinder` charts an effort too large for one session as a map of
decision tickets, then hands a cleared map to `to-spec` and `to-tickets`. Twelve skills
come with it: the entry points the user types (`wayfinder`, `grill-me`,
`grill-with-docs`, `to-spec`, `to-tickets`, `implement`, `implement-spec`,
`setup-matt-pocock-skills`, all manual-only upstream) and the techniques they call by
name (`grilling`, `domain-modeling`, `prototype`, `research`). The techniques stay
model-invocable because a manual skill cannot be called by another, so each carries a
description narrowed to that delegation or an explicit request.

The bundle is the entry for starting a whole new endeavor larger than one session, and
nothing else. The router suggests `/wayfinder` there and lets the user choose it or
`ce-brainstorm` before either runs; Compound owns everything else. Its spec and tickets
may feed `dispatch-sandbox-agents`, and every sandbox run still builds with `ce-work` and
reviews with `ce-code-review`. `/implement` and `/implement-spec` are for the keyboard,
and their closing call to Pocock's `code-review` names a skill this stack does not
install, so their branch is reviewed with `ce-code-review`.

## Claude Code's bundled skills

Claude Code ships skills of its own, and four sit on a Compound phase. A bundled skill
stays visible to the model only while its lane is clear.

- `code-review` would compete with `ce-code-review` for every review request.
  `install.sh` sets it to `user-invocable-only` under `skillOverrides`, which hides it
  from the model and leaves it typable. Pocock's `code-review`, which shared the name, was
  dropped in 2026-12.
- `simplify` is Claude Code's pass before a commit. It stays, because Compound's
  simplify phase does not run on every change; `ce-simplify-code` still owns tightening
  code before review.
- `security-review` and `init` are commands `skillOverrides` is not documented to reach,
  and the one switch that hides them, `disableBundledSkills`, removes every bundled skill.
  They stay, and the router gives each a lane: a security review of a change goes to
  `ce-code-review` with `differential-review`, and agent instructions are edited with
  `writing-for-agents`. Eval cases forbid both, so a drift shows in the sweep.

## Conflict matrix

Who owns each domain, who was competing for it as shipped, and what was done.

| Domain | Owner | Competing as shipped upstream | Resolution |
|---|---|---|---|
| Planning | `ce-plan` | Pocock `implement`, `to-spec`, `to-tickets`, `wayfinder`; Cursor `architect`, `figure-it-out` | `wayfinder`, `to-spec` and `to-tickets` installed manual-only (upstream ships them that way) as the wayfinder bundle, which the router suggests only for starting a whole new endeavor larger than one session. Its `prototype` and `research` helpers are narrowed to wayfinder delegation so they cannot claim prototyping from `ce-prototype`. Cursor's two excluded as owner-level competitors |
| Requirements | `ce-brainstorm` | Pocock `grill-with-docs`, `grill-me`, `grilling` | `grill-me` and `grill-with-docs` installed manual-only as wayfinder bundle entry points. `grilling` narrowed to their delegation, wayfinder's, or an explicit grill request |
| Implementation | `ce-work` | Pocock `implement`, `implement-spec`; MLflow `fix-agent-issue` | `implement` and `implement-spec` installed manual-only, for building a wayfinder spec at the keyboard. Sandbox runs always build with `ce-work`, whatever cut their tickets. `fix-agent-issue` probed and never fired, then removed with mlflow |
| TDD and testing | `ce-work` plus `tdd` | Pocock `tdd`; Cursor `tdd`; ToB `property-based-testing`, `mutation-testing` | Pocock `tdd` narrowed to a methodology overlay with an explicit non-ownership clause. The rest excluded |
| Architecture | `ce-plan` plus `codebase-design` | Pocock `codebase-design`, `improve-codebase-architecture`; Cursor `how` | `codebase-design` narrowed to boundary questions and delegation. The rest excluded |
| Domain modeling | the running CE owner | Pocock `domain-modeling` against `ce-plan` and `ce-brainstorm` | Narrowed to wayfinder and `grill-with-docs` delegation and an explicit request to settle terms. A term or ADR met in ordinary work stays with the CE owner; the router no longer attaches `domain-modeling` as a supporting skill |
| Debugging | `ce-debug` | Pocock `diagnosing-bugs`, a direct collision, both triggered on "debug this" | Rewritten as an escalation trigger: failed prior attempts, or delegation from `ce-debug` |
| Code review | `ce-code-review` | Pocock `code-review`; ToB `differential-review`, `semgrep`, `second-opinion`; Vercel `react-best-practices` and `web-design-guidelines`; Cursor `review-and-ship`, `thermo-nuclear-review`, `interrogate`. A nine-way collision | Pocock `code-review` and ToB `semgrep` installed narrowed, then dropped in 2026-12. `differential-review` gated on security surfaces. The Vercel pair lost their review verbs. Everything else excluded |
| Frontend implementation | `ce-work` plus `react-best-practices` | Vercel `react-best-practices` | Kept as a passive overlay, non-ownership stated, trigger widened after it missed unnamed-framework work |
| Component API design | `composition-patterns` | Vercel `composition-patterns` against `codebase-design` | Narrowed to the public prop shape of a reusable component |
| UI and UX review | `web-design-guidelines` | Vercel `web-design-guidelines` against `ce-code-review` and `ce-polish` | Narrowed to explicit request or delegation |
| Security review | `differential-review` | ToB `differential-review`, `audit-context-building`, `sharp-edges` | Gated on named surfaces. `audit-context-building` (manual) and `sharp-edges` (reframed as a misuse-resistance question) were dropped in 2026-12, with the rest of the research-grade ToB plugins |
| Static analysis | none installed | ToB `semgrep`, `codeql` | Installed narrowed, `codeql` manual, then the plugin was dropped in 2026-12: about one use each. One `/plugin install` away |
| Dependency and supply chain | `supply-chain-risk-auditor` | none | Unmodified. The router keeps it out of the feature lifecycle |
| Git, PR, CI | `ce-commit*`, `ce-babysit-pr`, `ce-resolve-pr-feedback` | ToB `gh-cli`, `git-cleanup`, `github-triage`; Cursor `fix-ci`, `loop-on-ci`, `new-branch-and-pr` | Excluded |
| Deployment | Vercel MCP server | Vercel `deploy-to-vercel`, `vercel-cli-with-tokens`, `vercel-optimize`; AWS `launch-with-aws` | Deploy skills excluded, the MCP already owns it. `vercel-optimize` demoted to manual, then dropped in 2026-12. `launch-with-aws` removed in the AWS trim |
| Infrastructure as code | `ce-work` plus `terraform-style-guide` | HashiCorp `terraform-style-guide`; AWS `aws-cdk`, `aws-cloudformation` | The style guide lost its review verb. The AWS IaC skills were dropped, this environment uses Terraform |
| Python tooling | `ce-work` | ToB `modern-python` | Installed as a passive overlay, then dropped in 2026-12: it overlapped the owner's own Python lint and repo-template rules |
| Learning and documentation | `ce-compound`, `ce-retro`, `ce-explain` | Pocock `retro`, `teach`, `handoff`, `writing-*`; Cursor `teach`, `continual-learning`, `recall`, `reflect` | Excluded, all duplicates of a Compound skill |
| Design rationale | `ce-explain` | Cursor `why` | `why` went manual-only upstream and is installed that way, for `/why`. `ce-explain` explains how and why something has its current shape from evidence, so it owns the question when nobody types `/why` |
| CLI design | `cli-for-agents` | nothing | New domain |
| Prose editing | `ce-noslop` | Cursor `unslop` | `unslop` went manual-only upstream and is installed that way, for `/unslop`. `ce-noslop` owns rewriting prose free of AI tells |
| Documentation style | `technical-writing` | nothing | Manual by design. Decides the document mode and how its sentences address the reader, where `ce-noslop` removes the tells. This README was written against both |

## Installation strategy

Three mechanisms for skills, chosen per source by what the source needs, and one more for
the single hook this repo ships.

**Compound Engineering installs natively, unmodified.** Its skills lean on plugin assets
under `src/`, and as the default owner its broad triggers are the intended ones.

**Pocock, Vercel, Cursor and HashiCorp are vendored.** All four ship self-contained skill
directories with no plugin-level dependencies, so each selected skill is copied to
`build/skills/` and symlinked into `~/.claude/skills`. The copy is regenerated from the
upstream clone on every build, and the routing edits live in `curation.json`, not in the
copy.

**Trail of Bits and AWS are forked into local marketplaces.** Their plugins carry agents,
hooks, MCP servers, commands, and `CLAUDE_PLUGIN_ROOT`-relative workflows that only
survive a real plugin install, and a plugin's routing metadata cannot be changed from
outside the plugin. So the selected plugins are rebuilt into `build/marketplace/` and
`build/marketplace-aws/` and installed from there. Claude's plugin cache is never
hand-edited.

**The CE gate is a hook, registered on request.** `dispatch-sandbox-agents` ships
`src/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py`, a `PreToolUse` hook on Bash that holds sandboxed runs to the
lifecycle at launch, during the run, and at merge. A skill advises; this refuses, so it
cannot arrive as a side effect of installing skills. `install.sh --hooks` registers it in
`settings.json` beside whatever hooks are already there, pointing at the skill through the
link rather than at a copy, and `--hooks --dry-run` prints the change first.

Nothing under `upstream/` is ever modified. Every edit is a frontmatter key in
`curation.json`, applied at build time, and listed in [DEVIATIONS.md](DEVIATIONS.md).

## One thing the eval taught the architecture

The stack was built to stop two owners running at once. Running it found the opposite
failure and it is just as bad.

On "our Bedrock summariser returns incomplete answers", the Claude Code built-in
`claude-api` skill fired and no lifecycle owner did, four runs out of four. A knowledge
skill had claimed the prompt and the phase went unowned.

Putting the rule in the router was not enough. The router is itself a skill, so on the
runs where a reference skill won the selection the router lost it too, and the invariant
never loaded. The rule had to live in `~/.claude/CLAUDE.md`, which is always in context,
before it held: 0/4 to 3/3 on that case, and 1/2 to 3/3 on "the settings page feels slow,
why", with the trivial-edit negatives still firing nothing.

So the global rule carries five lines and the router carries the rest. The split is not
stylistic. Anything that has to work when routing goes wrong cannot live in a skill that
routing has to select.
