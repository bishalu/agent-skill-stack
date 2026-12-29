# agent-skill-stack

Skills from eight upstream collections, plus Anthropic's `frontend-design`, curated into one
Claude Code environment designed so that one workflow owns each phase of engineering work.

The problem this repo solves is not "which skills are good". It is that four
independently authored collections all describe themselves as the thing to use when you
review code, debug a failure, or plan a feature. Install them side by side and a plain
"review this PR" can wake three reviewers at once, each starting its own loop over the
same diff.

Nothing here rewrites anyone's skill. The fix is routing metadata. Every change this
repo makes is a `description` or a `disable-model-invocation` flag, applied at build
time from one file, and every one of them is listed with the upstream text it replaced.

## What is installed

| Layer | Source | What it owns |
|---|---|---|
| Lifecycle | [Compound Engineering](https://github.com/EveryInc/compound-engineering-plugin) | Brainstorm, plan, implement, debug, review, PR, ship, capture the learning |
| Methodology | [Matt Pocock](https://github.com/mattpocock/skills) | Module design, test-first, deep diagnosis inside a CE phase; the wayfinder bundle for starting a whole new large endeavor |
| Frontend | [Vercel Labs](https://github.com/vercel-labs/agent-skills), [Jakub Krehel](https://github.com/jakubkrehel/skills), Anthropic's [frontend-design](https://github.com/anthropics/claude-plugins-official) | React and Next.js performance, component API shape, accessibility audit; layout and typography values; visual direction for new UI |
| Security | [Trail of Bits](https://github.com/trailofbits/skills) | Security diffs and supply-chain audits |
| Infrastructure | [AWS](https://github.com/aws/agent-toolkit-for-aws), [HashiCorp](https://github.com/hashicorp/agent-skills) | boto3, Bedrock, IAM, CloudWatch, Terraform authoring and tests |
| Tooling | [Cursor](https://github.com/cursor/plugins) | CLI design, design-rationale archaeology, prose editing, documentation style |

45 curated skills install from this repo, 26 of them with routing metadata changed here
([MANIFEST.md](MANIFEST.md) lists each). Compound Engineering's 38 install unmodified,
because it is the default owner and its triggers are meant to be broad. Six of the 45 are
first-party: `engineering-router`, `mc`, `verify-site`, `design-transfer`,
`host-ticket-runner`, and a `code-review` stub that forwards to `ce-code-review`, so a step
that calls `code-review` by name lands on the one review owner. `/correct` is Lauren Tan's,
kept in `src/correct` with added notes on how it works with lintel's gate.

No hook ships. Unattended sandbox work is opt-in per project: `milestone-supervisor`,
`dispatch-sandbox-agents` and its CE gate hook (`sandbox_ce_gate.py`, which refuses a
sandbox launch or landing that skips the lifecycle) live in
[skills-rnd](https://github.com/bishalu/skills-rnd), which links them into one project
at a time. An install here takes back the gate hook and the milestone rules that earlier
releases wrote into `~/.claude/settings.json`.

## What it does for a working day

These are results from `eval/results/`: 303 stored sessions of the curated stack, run against a
small fixture repo. Read them with three limits in mind.

- **There is no comparison with the raw collections yet.** The runs show how the curated stack
  behaves, not that curation caused it. That comparison is planned.
- **Descriptions were tuned on these cases**, including some that were first written as a held-out
  set, so expect new prompts to do worse.
- **Not every run passed.** The latest sweep scored 39 of 41 on the main cases and 31 of 32 on the
  reworded ones ([ROUTING-EVAL.md](ROUTING-EVAL.md)).

**You stop refereeing your own tools.** Ask for a review and you get a reviewer. Nine
workflows advertised for "review this PR" before curation: Matt Pocock's two-axis review,
three from Trail of Bits, two from Vercel, and three from Cursor. Now the bare phrase
routes to `ce-code-review` alone, four runs out of four. So does "take a look at my
changes", and so does "find bugs in this repository", which never wakes a scanner.

**The security specialist arrives on evidence, not on the word security.** Say "review
this authentication PR for security regressions" and you get the review owner plus Trail
of Bits `differential-review`, four out of four. Say "I changed how we compute refunds
and charge cards", which contains no security vocabulary at all, and you get the same
pair, three out of three. Payments sits on the list of surfaces that trigger escalation, so
the specialist threat-models the change whether or not you thought to ask.

**Small work stays small.** "Change this string typo" fires nothing, ten runs out of
ten. "What does canEditWorkspace do" fires nothing, eight out of eight. "Rename the
prefs variable to preferences" fires nothing, seven out of seven. Twenty-five sessions of
trivial work, no skill selected and no plan written.

**The specialist you asked for is the one you get.** "Audit our npm dependencies for
supply-chain risk" runs `supply-chain-risk-auditor` directly, four out of four, with no
feature lifecycle wrapped around a dependency audit.

**Escalation waits for a reason.** "Fix this hydration mismatch" gets `ce-debug` and the
React overlay, and Matt Pocock's deep diagnosis stays out of it. Add the evidence, as in
"I have tried three fixes and still cannot explain this race condition", and
`diagnosing-bugs` joins the same owner. Four out of four both ways.

**Advice shows up where you write code, without taking over.** Ask for an export-to-CSV
button and you get the implementation owner plus Vercel's React rules, eight out of
eight. Ask why a page feels slow and you get the debugger every time, with those rules in six
runs out of seven. The overlay advises. It never runs the phase.

### What stacking collections can cost

Three costs are worth expecting.

**Workflows fighting over the same code.** None of the 303 stored sessions fired two
lifecycle owners, counting the 22 workflows that `eval/run-eval.py` lists as owners. That list
leaves some out, such as `ce-optimize`, and the raw collections have not been run, so this does
not show how often they would collide.

**Noise on work too small to need it.** The trivial cases above cover 25 sessions across
three phrasings, and no skill fired in any of them. Those cases forbid every passive overlay by
name, so a widened trigger cannot slip past unnoticed.

**Context you pay for on every prompt.** Claude Code sends a listing of every skill the
model may pick with each request, and past a 30,000-character budget it starts cutting
descriptions short. Installed on the machine this repo is maintained on, the listing
measured 21,569 characters across 86 entries (Claude Code 2.1.336), down from 58,389.
Dropped sources did part of it. Every description this repo controls is now at most 400
characters, and every entry has a tier: `src/settings-snippet.json` sets Claude Code's own
skills and Anthropic's `on`, `name-only` (listed as a bare name, loaded when asked for by
name) or `off`, and 16 skills that only run when you type them carry
`disable-model-invocation`, which drops them out of the listing.

`scripts/check-listing.py` measures the real listing, and `install.sh` runs it last. It
fails the install over 30,000 characters, when Claude Code logs its own over-budget
warning, or when an entry has no tier, and it warns between 24,000 and 30,000, naming the
largest entries and what to trim. `eval/run-eval.py` runs it before any case. Skills this
repo does not manage are counted, never named. Skills in `<project>/.claude/skills` add to the
listing inside that project, so run `python3 scripts/check-listing.py --cwd <repo>` there,
and again after linking a skill into it.

Skills that only one project needs belong in that project, not in `~/.claude/skills`. Keep
them in their own repo and symlink each into `<project>/.claude/skills` where it is wanted,
so it loads there and nowhere else.

The session counts above come from the stored runs. Regenerate the coverage matrix and rescore a
sweep with:

```bash
python3 scripts/render-verification.py    # coverage matrix and fire counts
python3 eval/rescore.py eval/results/final-corpus.json
```

[VERIFICATION.md](VERIFICATION.md) has the method behind each claim, and a generated
coverage matrix naming which cases exercise which skill.

## How the rule works

Compound Engineering owns every phase by default. A non-Compound workflow becomes the
owner only when the request is a different operation, not a differently worded version of
the same one. When two candidates fit, Compound wins.

One entry sits outside that. Starting a whole new endeavor larger than one session is
where the router suggests Matt Pocock's `/wayfinder`, which charts the effort as a map of
decision tickets and hands off to `/to-spec` and `/to-tickets`. The bundle runs only when
you type it or one of its skills delegates by name, and sandbox runs fed by its tickets
still build and review with Compound.

Five lines go in `~/.claude/CLAUDE.md`, where they are always in context. Everything else
lives in the `engineering-router` skill. Where the rule lives decides whether it holds. A rule
that has to work when routing goes wrong cannot live in a skill that routing has to select
first. The eval measured the gap. The same invariant held 1 time in 2 from the router and
3 times in 3 from the global file.

Every other skill falls into one of three classes.

**Passive.** Cheap knowledge that advises whoever is running. React performance rules,
HCL conventions, boto3 patterns.

**Conditional.** Fires on a narrow trigger, or when the owner hands off. Deep bug
diagnosis after ordinary debugging failed. A security diff review when the change touches
authentication.

**Manual.** Expensive or side-effecting, so `disable-model-invocation: true` hides it
from the model. CodeQL, a whole-codebase audit pass, a second-opinion review. The model
cannot pick these. You type them.

That last class is what makes "do not compete with the default reviewer" enforceable
instead of aspirational.

Read [ARCHITECTURE.md](ARCHITECTURE.md) for the conflict matrix and the ownership model,
and [ROUTING-EVAL.md](ROUTING-EVAL.md) for the eval harness and the three defects it
found that reading the descriptions never would have.

## Install

```bash
./scripts/sync.sh                  # clone or update upstreams, rebuild, regenerate the docs
./scripts/install.sh               # symlink skills, install plugins, append the CLAUDE.md rule
```

Restart Claude Code afterwards.

### Install from one checkout, and promote into it

Whichever checkout runs `install.sh` becomes live for every Claude Code session on the
machine, so the first install records its checkout as the install source, and later runs
refuse a checkout with uncommitted changes or one that is not that source. Develop in a
separate worktree. To ship a reviewed commit, check it out in the install checkout and
install there:

```bash
git -C ~/projects/agent-skill-stack-live checkout --detach <commit>
cd ~/projects/agent-skill-stack-live && python3 scripts/build.py && ./scripts/install.sh
```

`--from-dev` installs from the current checkout on purpose and makes it the source.

`sync.sh` pulls every clone in `upstream/`, rebuilds `build/` from scratch, and rewrites
`MANIFEST.md` and `DEVIATIONS.md` so they cannot drift from what is installed. Read
`git diff` after a sync. That is the review step, and it is the point of the whole
arrangement: if upstream has already narrowed a description this repo was narrowing, the
diff is where you see it, and the right move is to delete the override rather than keep
carrying it.

### A new machine

```bash
git clone https://github.com/bishalu/agent-skill-stack.git ~/projects/agent-skill-stack
~/projects/agent-skill-stack/scripts/bootstrap.sh --dry-run   # what it would do
~/projects/agent-skill-stack/scripts/bootstrap.sh
```

`bootstrap.sh` takes a fresh Linux or WSL machine to the whole stack in six phases:
the host tools pinned in `src/host-tools.txt`, agent-sandbox, rootless Docker, the
sandbox image with admission and the memory log, this repo's skills, plugins and
managed config, then `agent-sandbox doctor` and a checklist of the logins only you can
do. Every step checks first, so a rerun changes nothing that is already in place. Steps
that need sudo are printed rather than run, unless you pass `--with-sudo` and sudo
needs no password. `--phase N` runs one phase.

The managed config is two blocks. `install.sh` replaces its delimited block in
`CLAUDE.md` and merges `src/settings-snippet.json` into `settings.json`: permission
rules are added only when missing and the `autoMode` environment lines appended once,
so your other settings survive. `install.sh --config-only` does just that merge, with
no relinking and no plugin reinstall, which is safe while a sandbox runs.

## How it is built

```
upstream/        read-only git clones, never edited, never committed
curation.json    what is included, what is excluded and why, every routing change
overlay/         reserved for changes that cannot be expressed as frontmatter
src/             first-party skills (engineering-router, mc, the code-review stub, ...),
                 the CLAUDE.md snippet and the managed settings snippet
build/           generated: vendored skills, plus a forked Trail of Bits marketplace
eval/            corpus, held-out set, runner, fixture repo, results
scripts/         sync, build, render-docs, install
```

Three install mechanisms, picked per source by what the source needs.

Compound Engineering installs natively from its own marketplace, unmodified. Its skills
depend on plugin assets under `src/`, and nothing about its routing needed changing.
Anthropic's `frontend-design` installs the same way, from `claude-plugins-official`.

Pocock, Vercel, Cursor and HashiCorp ship self-contained skill directories with no
plugin-level dependencies, so the selected ones get copied into `build/skills/` and
symlinked into `~/.claude/skills`.

Trail of Bits gets forked. Its plugins carry agents, hooks, commands and
`CLAUDE_PLUGIN_ROOT`-relative workflows that only survive a real plugin install, and a
plugin's routing metadata cannot be changed from outside the plugin. So the selected
plugins are rebuilt into `build/marketplace/` and installed from there as
`trailofbits-curated`. Claude's plugin cache is never hand-edited.

## What was left out, and why

`MANIFEST.md` lists every skill considered and declined, with the reason. Some of it is
worth knowing before you go adding more.

Trail of Bits `second-opinion` runs an external LLM review of a diff. Good skill, but it
would have been a third owner in the review domain. Cursor's `review-and-ship` and
`thermo-nuclear-review` are the same story.

HashiCorp ships sixteen Terraform skills. Twelve are for people writing Terraform
*providers*, and three more are Azure or paid HCP products. Three are useful here, so
three are installed, and the plugin is not.

The Vercel deploy skills are out because the Vercel MCP server already owns deployment
in this environment. Installing them would put two owners on that phase for no gain.

## Credits

Almost none of this is my work. [CREDITS.md](CREDITS.md) names every author and licence.
The short version: Compound Engineering is by Kieran Klaassen and Trevin Chow at Every,
and it does most of the heavy lifting here. The Trail of Bits plugins are CC BY-SA 4.0,
so the fork under `build/marketplace/` stays CC BY-SA 4.0 and says so. The three
HashiCorp files are MPL 2.0. Everything original in this repo is MIT.

## Reading order

[ARCHITECTURE.md](ARCHITECTURE.md) has the ownership model, the four invocation classes,
and the conflict matrix showing who was fighting over what before curation.
[VERIFICATION.md](VERIFICATION.md) has the testing method per invocation class and a
generated coverage matrix showing which cases exercise which skill.
[DEVIATIONS.md](DEVIATIONS.md) has every changed description next to the upstream text.
[MANIFEST.md](MANIFEST.md) has pinned commits and the exclusion list.
[UPDATING.md](UPDATING.md) is the update procedure.
