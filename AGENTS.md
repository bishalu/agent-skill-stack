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
| Build `build/` | `./scripts/sync.sh` (upstreams at their pinned commits, then `scripts/build.py`) |
| Upstream update | [UPDATING.md](UPDATING.md) |
| Routing eval (paid) | `eval/run-eval.py` spends real sessions: only when the owner asks; [ROUTING-EVAL.md](ROUTING-EVAL.md) |

Never run `scripts/install.sh` against your own `~/.claude` to test something: the suites install into a
temporary `CLAUDE_HOME`.

## Checks
`./scripts/check` is lintel's shared gate ([The gate](https://github.com/bishalu/lintel/blob/v0.3.1/python/README.md#the-gate)).
It checks only what a commit or push carries, in a temporary worktree, never the rest of the tree. lintel runs its
own checks on every tier: owner approval (baselines, suppressions, lint config, owner paths), gitleaks, then on
changed files Ruff, lintel's ast-grep rules and shellcheck (`.lintel-baseline.json`), shell coverage and the doc
check. [`lintel.toml`](lintel.toml) adds this repo's steps:

| Tier | Repo steps |
|---|---|
| Commit (staged files) | `scripts/check-doc-refs.py` |
| Push (each pushed commit) | the same, then `bootstrap.test.sh`, `check-listing.test.sh`, and pytest over `scripts/`, `eval/rescore_test.py` and `eval/run_eval_test.py` |

The push tier needs `build/` in the checkout (`bootstrap.test.sh` installs from it). The milestone and sandbox
dispatch skills, and their tests, live in [skills-rnd](https://github.com/bishalu/skills-rnd).

## Baselines
Findings that existed when lintel was adopted are recorded in config, never in the source:
- Ruff: `[lint.extend-per-file-ignores]` in `ruff.toml` lists the codes each file had. A new file gets no entry.
- lintel's ast-grep rules and shellcheck (warning and above): `.lintel-baseline.json`, counts per file and rule.
  A count above it fails: fix the code. A count below it passes and prints the prune command; the baseline is an
  owner path, so the owner runs `python3 -I .lint-config/python/file_baseline.py prune --shellcheck <files>` and
  commits it.
- `eval/fixture/` is bait code for the routing eval and is never linted.

## Hooks
`./scripts/check --install` writes lintel's `pre-commit` and `pre-push` hooks into `.git/hooks`, the vendored
agent guard, and the pinned tools (Ruff, ast-grep, shellcheck, pytest through `uvx`; gitleaks into git's common
dir). How the hooks, linked worktrees, merges and pushes are judged, and the threat model:
[lintel's Hooks](https://github.com/bishalu/lintel/blob/v0.3.1/python/README.md#hooks) and
[Owner approval](https://github.com/bishalu/lintel/blob/v0.3.1/python/README.md#owner-approval).

## When a check blocks you
Read the error: it says what to do and links back here. Fix the code. Baseline entries, suppressions, lint config,
`lintel.toml`, `scripts/check`, `scripts/gate/`, `.shellcheckrc`, `.gitleaks.toml`, `.gitleaksignore` and anything
under `.claude/` need the owner, who approves with `LINTEL_OWNER=1`; agents never set it or skip hooks
(`.claude/hooks/guard_bash.py`, lintel's guard, refuses `--no-verify`, `SKIP=` and the rest). The gate ignores
`gitleaks:allow` comments: build a secret-shaped test fixture at runtime instead. If a rule is wrong, say so, so it
gets fixed in [lintel](https://github.com/bishalu/lintel/blob/v0.3.1/python/README.md).
If the guard says this session inherited `LINTEL_OWNER`, stop: the owner restarts Claude from a shell without it.

## Where things live
- `src/<skill>/`: the skills this repo authors. `build.py` copies each directory into `build/skills/` byte for byte,
  so anything added there ships.
- `curation.json` and `sources.json`: what is taken from each upstream and how its frontmatter is changed.
- Generated, never edited by hand: `MANIFEST.md` and `DEVIATIONS.md` (`scripts/render-docs.py`),
  `VERIFICATION.md` (`scripts/render-verification.py`), and everything in `build/`.
- `scripts/install.sh`, `scripts/bootstrap.sh` and `scripts/uninstall.sh`: `src/settings-snippet.json` and
  `src/claude-md-snippet.md` are what an install merges into the user's settings and CLAUDE.md, and
  `scripts/install_record.py` keeps the record that uninstall works from.
- Vocabulary: [CONCEPTS.md](CONCEPTS.md). Lessons from past work: `docs/solutions/`. Plans: `docs/plans/`.

## When the owner corrects you
A mistake that happened twice becomes a check (a lintel rule, a test, or a `scripts/gate/` step), not a sentence
here. A lesson no check can carry goes to `ce-compound` (`docs/solutions/`).
