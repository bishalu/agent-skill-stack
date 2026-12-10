# AGENTS.md

Map of this repo: the Claude Code skill stack, built from pinned upstreams plus the skills under `src/`, and the
scripts that install it. Rules live in checks, not here: if `./scripts/check` passes, the conventions it covers
are met. Read [README.md](README.md) for what the stack is and [ARCHITECTURE.md](ARCHITECTURE.md) for who owns
what.

## Commands
| Do | Run |
|---|---|
| Set up (once per clone) | `./scripts/check --install` (also fetches lintel into `.lint-config`) |
| **Before saying "done"** | `./scripts/check` (the commit hook runs the same), then `./scripts/check --pre-push` |
| Build `build/` | `python3 scripts/build.py` (needs `upstream/`, which `./scripts/sync.sh` fetches) |
| Upstream update | [UPDATING.md](UPDATING.md) |
| Routing eval (paid) | `eval/run-eval.py` spends real sessions: only when the owner asks; [ROUTING-EVAL.md](ROUTING-EVAL.md) |

Never run `scripts/install.sh` against your own `~/.claude` to test something: the suites install into a
temporary `CLAUDE_HOME`.

## Checks
`./scripts/check` checks only what a commit or push carries, in a temporary worktree, never the rest of the tree:

| Tier | Runs |
|---|---|
| Commit (staged files) | lintel's `baseline_guard` (lint config, suppressions), `scripts/gate/baseline.py guard`, gitleaks on the staged diff, then on changed files Ruff, lintel's ast-grep rules and shellcheck (`baseline.py check`), shell coverage, and `scripts/check-doc-refs.py` |
| Push (each pushed commit) | the same over the pushed range, then the agent-guard tests, `htr_test.py`, `bootstrap.test.sh`, `check-listing.test.sh`, and pytest over `scripts/` and `eval/rescore_test.py` |

The push tier needs `build/` in the checkout (`bootstrap.test.sh` installs from it). The milestone and sandbox
dispatch skills, and their tests, live in [skills-rnd](https://github.com/bishalu/skills-rnd).

## Baselines
Findings that existed when lintel was adopted are recorded in config, never in the source:
- Ruff: `[lint.extend-per-file-ignores]` in `ruff.toml` lists the codes each file had. A new file gets no entry.
- lintel's ast-grep rules and shellcheck (warning and above): `.lintel-baseline.json`, counts per file and rule.
  A count above it fails: fix the code. A count below it asks you to run
  `python3 -I scripts/gate/baseline.py prune <files>` and stage the result, so the baseline shrinks.
- `eval/fixture/` is bait code for the routing eval and is never linted.

## Hooks
`./scripts/check --install` writes plain `pre-commit` and `pre-push` hooks into `.git/hooks` and fetches the pinned
tools (Ruff, ast-grep, shellcheck, pytest through `uvx`; gitleaks into git's common dir). They are not the
pre-commit framework, which stashes unstaged changes while it runs. A branch whose HEAD has no `scripts/check` is
not gated; on one that has it, a missing or non-executable `scripts/check` blocks the commit. A push from a checkout
without it is refused when it carries a commit that has it: push that from a gated branch. The gate fails while the
installed `pre-push` hook is not the one `--install` writes now: rerun `./scripts/check --install`. A merge is judged
only on what it changes itself (`scripts/gate/judged.py`): a file equal to what a parent brought in since the merge base, or
to git's own merge of both sides, was checked on that side, so merging `main` in needs no owner. A conflict resolution,
or taking back a copy the other side never changed, is checked like any edit, against the copy of each parent that
changed the file and whose change the merge did not keep, so keeping a stale copy over `main`'s change is judged
as undoing it. The push tier also judges every other pushed commit against its own parent, so a later commit cannot
put back what a clean merge of `main` replaced.
Linked worktrees share these hooks; one whose `.lint-config` is not initialised uses the main worktree's when that is a
clean checkout of the pinned commit, and otherwise is told to run `git submodule update --init .lint-config`.
The gate stops accidental and drive-by changes, not deliberate local subversion: crafted refs, merge drivers or
hand-written merge state can get past it, as can anyone who skips hooks, so those are not treated as gate bugs.

## When a check blocks you
Read the error: it says what to do and links back here. Fix the code. A deliberate secret-shaped test fixture line
ends with a `gitleaks:allow` comment. Baseline entries, suppressions, lint config, `scripts/check`, `scripts/gate/`,
`.shellcheckrc` and anything under `.claude/` need the owner, who approves with `LINTEL_OWNER=1`; agents never set
it or skip hooks (`.claude/hooks/guard_bash.py` refuses `--no-verify`, `SKIP=` and the rest). If a rule is wrong,
say so, so it gets fixed in [lintel](https://github.com/bishalu/lintel/blob/v0.2.2/python/README.md).
If the guard says this session inherited `LINTEL_OWNER`, stop: the owner restarts Claude from a shell without it.

## Where things live
- `src/<skill>/`: the skills this repo authors. `build.py` copies each directory into `build/skills/` byte for byte,
  so anything added there ships.
- `curation.json` and `sources.json`: what is taken from each upstream and how its frontmatter is changed.
- Generated, never edited by hand: `MANIFEST.md` and `DEVIATIONS.md` (`scripts/render-docs.py`),
  `VERIFICATION.md` (`scripts/render-verification.py`), and everything in `build/`.
- `scripts/install.sh` and `scripts/bootstrap.sh`: install the stack; `src/settings-snippet.json` and
  `src/claude-md-snippet.md` are what they merge into the user's settings and CLAUDE.md.
- Vocabulary: [CONCEPTS.md](CONCEPTS.md). Lessons from past work: `docs/solutions/`. Plans: `docs/plans/`.

## When the owner corrects you
A mistake that happened twice becomes a check (a lintel rule, a test, or a `scripts/gate/` step), not a sentence
here. A lesson no check can carry goes to `ce-compound` (`docs/solutions/`).
