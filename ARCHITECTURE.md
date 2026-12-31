# Architecture

How this stack decides which skill owns each job.

Several independently written collections describe themselves as the thing to use when you
review code, debug a failure, or plan a feature. Installed side by side, they compete.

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
| **Name-only** | Reached by name: delegation from another skill, a typed `/name`, or a request whose own words are the name. | `skillOverrides: "name-only"` in `src/settings-snippet.json` |
| **Manual** | Expensive, side-effecting, or deliberately user-controlled. | `disable-model-invocation: true` |

Name-only sits between Conditional and Manual. The skill stays in the listing as a bare
`- name`, so the model can still call it and a typed `/name` mid-sentence still loads it,
but it costs a dozen characters instead of a description nobody should match. The
wayfinder techniques `grilling` and `prototype`, `design-transfer`, `verify-site`, `mc`
and the `code-review` stub are name-only, along with the bundled and `anthropic-skills`
entries whose name says what they do (`dataviz`, `pdf`, `xlsx`, `loop` and the rest).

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
model-invocable because a manual skill cannot be called by another. `grilling` and
`prototype` are name-only, since only a delegation reaches them; `domain-modeling` and
`research` keep a description narrowed to that delegation or an explicit request, because
the user asks for them in plain words.

The bundle is the entry for starting a whole new endeavor larger than one session, and
nothing else. The router suggests `/wayfinder` there and lets the user choose it or
`ce-brainstorm` before either runs; Compound owns everything else. Its spec and tickets
may feed sandboxed runs (skills-rnd's opt-in `dispatch-sandbox-agents`), and every sandbox
run still builds with `ce-work` and reviews with `ce-code-review`. `/implement` and `/implement-spec` are for the keyboard.
Each ends by calling the Skill tool with `code-review`, and this stack's `code-review` is a
stub that forwards to `compound-engineering:ce-code-review`, so that closing review is
Compound's.

## Claude Code's bundled skills

Claude Code ships skills of its own, and four sit on a Compound phase. A bundled skill
stays visible to the model only while its lane is clear.

- `code-review` would compete with `ce-code-review` for every review request. This stack
  installs its own `code-review` skill in `~/.claude/skills`, which takes the name from the
  bundled one: a stub with no review logic that forwards to
  `compound-engineering:ce-code-review`, so `/implement`'s closing call reaches Compound's
  reviewer. It is name-only, so a review request still picks `ce-code-review` directly, and
  every eval case that forbade `code-review` still does. `scripts/check-listing.py` fails if
  the stub is hidden from the model or stops forwarding. (Pocock's `code-review`, which held
  the name before, was dropped in 2026-12.)
- `simplify` is Claude Code's pass before a commit. It stays, because Compound's
  simplify phase does not run on every change; `ce-simplify-code` still owns tightening
  code before review.
- `security-review` stays Listed (`skillOverrides` reaches it, measured on 2.1.336, and
  the snippet sets it `"on"` explicitly); the router sends a security review of a change
  to `ce-code-review` with `differential-review`, and eval cases forbid it there.
- `init` is name-only. Listed, it took `agent-instructions-file` in 4 of 4 runs, because
  its description ("a new CLAUDE.md with codebase documentation") matches any request for
  agent instructions, and a whole new CLAUDE.md breaks repos whose CLAUDE.md only imports
  AGENTS.md. Name-only enforces the lane the router used to only advise: agent
  instructions are edited with `writing-for-agents`, and `/init` still works when typed.

## The skill listing budget

Claude Code shows the model one listing of every model-visible skill, and gives it a
budget: 30,000 characters on this host (`floor(3,000,000 x skillListingBudgetFraction)`,
measured the same for Opus, Sonnet and Haiku). Over budget it keeps bundled entries whole
and fills the rest by recent use, with a 7-day half-life, and shows everything else as a
bare name. A skill nobody used lately loses its trigger. Before this was measured the
listing ran to 58,389 characters over 121 entries, and two eval-required skills with no
recorded use went 0/3.

Raising the budget was rejected: it buys routing fidelity with context on every prompt.
Instead every entry has a tier, and each source has its lever:

| Source | Lever |
|---|---|
| Vendored and first-party skills | the description in `curation.json` (or `src/`), at most 400 characters when Listed; `skillOverrides` for name-only |
| Trail of Bits and AWS forks | the description or `disable-model-invocation` in `curation.json`; `skillOverrides` does not reach plugin skills |
| Claude Code bundled and `anthropic-skills` | `skillOverrides` in your own settings, or this repo's `src/settings-personal.json` with `install.sh --with-tiers`: `"on"`, `"name-only"`, `"off"` |
| Compound Engineering | none: unmodified, a fixed cost |
| Personal and project skills | an opt-in bucket linked into the projects that use it, not installed globally |

`install.sh` owns the `skillOverrides` keys it wrote: it records each value in
`$CLAUDE_HOME/.agent-skill-stack-managed.json` and changes a key on a later run only while
its live value still equals that record, so a tier change lands and a value the owner set
by hand is kept and named.

`scripts/check-listing.py` measures the real listing, not an estimate: it starts `claude -p`
against a capture endpoint on 127.0.0.1 that answers HTTP 400, so nothing reaches the API,
and reads the listing out of the request body. It blocks over 30,000 characters, on the
CLI's own over-budget warning, with `--strict` on a bundled or `anthropic-skills` entry that has no tier, on a
Listed description this repo controls over 400 characters, and when `mc` or the
`code-review` stub is hidden from the model. Between 24,000 and 30,000 it warns and names
the largest entries; the 6,000 below the budget is headroom for a monorepo's own project
skills and for Compound Engineering growing between syncs. `install.sh` runs it last, and
`eval/run-eval.py` runs it before any case, because every eval session bumps the usage
counts truncation ranks by, so a sweep over budget would change what it measures.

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
| Code review | `ce-code-review` | Pocock `code-review`; ToB `differential-review`, `semgrep`, `second-opinion`; Vercel `react-best-practices` and `web-design-guidelines`; Cursor `review-and-ship`, `thermo-nuclear-review`, `interrogate`. Nine besides `ce-code-review` when this was drawn up; `thermo-nuclear-review` and `interrogate` are manual upstream now | Pocock `code-review` and ToB `semgrep` installed narrowed, then dropped in 2026-12. `differential-review` gated on security surfaces. The Vercel pair lost their review verbs. Everything else excluded |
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

Three mechanisms, chosen per source by what the source needs. All three start from the commit
that `sources.json` pins.

**Compound Engineering installs whole, unmodified.** Its skills lean on plugin assets
under `src/`, and as the default owner its broad triggers are the intended ones. The pinned
commit is exported to `build/marketplace-ce/` and installed from there, because installing
from GitHub would take whatever is newest that day.

**Pocock, Vercel, Krehel, Cursor, HashiCorp and Anthropic's `frontend-design` are vendored.**
They are self-contained skill directories with no plugin-level dependencies, so each selected skill is copied to
`build/skills/` and symlinked into `~/.claude/skills`. The copy is regenerated from the
upstream clone on every build, and the routing edits live in `curation.json`, not in the
copy.

**Trail of Bits and AWS are forked into local marketplaces.** Their plugins carry agents,
hooks, MCP servers, commands, and `CLAUDE_PLUGIN_ROOT`-relative workflows that only
survive a real plugin install, and a plugin's routing metadata cannot be changed from
outside the plugin. So the selected plugins are rebuilt into `build/marketplace/` and
`build/marketplace-aws/` and installed from there. Claude's plugin cache is never
hand-edited. The AWS plugin starts a server with `@latest`, so the build swaps in a fixed
version, and it refuses any plugin that starts an unpinned one.

**No hook ships, and unattended work is opt-in.** The milestone driver
(`milestone-supervisor`), sandbox dispatch (`dispatch-sandbox-agents`) and its CE gate, a
`PreToolUse` hook on Bash that holds sandboxed runs to the lifecycle at launch, during the
run and at merge, are R&D: they live in [skills-rnd](https://github.com/bishalu/skills-rnd)
and a project links them, and registers the gate in its own `.claude/settings.local.json`,
when it wants them. A skill advises; a hook refuses, so neither arrives as a side effect of
installing this stack. `scripts/retire-settings.py` takes back the gate hook, the driver
rule, the `.milestones/` edit rules, the `agent-sandbox` launch verbs and the auto-mode line
earlier releases wrote globally (`src/settings-retired.json`), only while they are still what
the stack wrote, and before the gate's script can go: `build.py` runs it before it deletes
the install's `build/`, `install.sh` before it removes a link.

Nothing under `upstream/` is ever modified. Every edit is in `curation.json`, applied at
build time, and listed in [DEVIATIONS.md](DEVIATIONS.md).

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
