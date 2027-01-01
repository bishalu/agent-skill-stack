---
name: correct
description: "Find the mistakes agents keep repeating in this repo and make each one impossible. Try architecture first, then types, then a lint whose error names the fix, then a test, and write docs last. Prove each check fails on a real past mistake. Repeat this each time the operator corrects you. Use for /correct."
disable-model-invocation: true
---

# Correct

The operator keeps correcting agents in this repo for the same mistakes. Change the repo so the next agent can't make them.

Assume every contributor is an agent that sees only the files it opened, copies the nearest example, and takes the shortest path that compiles. Design the repo so a change that looks right from one file is right for the whole repo.

## Find the mistake classes

First, read recent commits, reverts, review comments, agent instruction files, and comments that explain workarounds. Group the mistakes into classes. A class counts once it has happened twice.

## Fix each class at the highest level that works

1. **Eliminate it with architecture.** Give each piece of state one owner and each task one supported way. Hide internals so the wrong import fails. Replace hand-synced lists with one source of truth. Delete old ways and dead code an agent would copy.
2. **Enforce it with types so the bad state can't be written.** If bad code still compiles, add a lint or CI check whose error names the file, type, or function to use instead. If the pattern is already common, fail only when a change adds more.
3. **Test the behavior.** Fix or delete any test that still passes when the behavior it checks breaks, or that fails when only the internals change.
4. **Write docs or agent rules last, only for judgment calls.** Nothing fails when an agent skips them.

## Fix and prove

Then fix the most frequent classes now, one commit each. Prove each new check fails on a real past mistake. Run the same command locally and in CI. Exceptions go on the offending line with a reason, an expiry date, and a human's approval.

## Keep the rule table

Last, keep a table in the agent instruction file that pairs each rule with what enforces it. When the operator corrects you, fix the mistake and add the rule. If the rule was already there and nothing enforces it, that's a repeat, so fix it at the highest level in the same change. Drop a rule once its mistake can't happen.

**Reply:** each class with its evidence, the level you picked, and why a higher level didn't work.

## Local substitutions

Everything above is upstream `cursor/plugins` `pstack/skills/correct/SKILL.md` at `e5136d8`, unchanged (MIT, see `LICENSE`). Where it assumes a setup these repos lack, read it this way:

- **"The same command locally and in CI":** in a repo with `./scripts/check` (lintel's gate), that is the command, run by the git hooks at both commit and push, and by GitHub Actions where the repo has a workflow. In a repo without it, use the lint and test commands the repo already has, and say that nothing enforces the new check on commit.
- **Mistake history:** the owner's corrections in Claude Code session transcripts, `ce-code-review` findings, the Prevention sections of `docs/solutions/*.md`, and reverts and fix commits in `git log`.
- **Periodic look-back:** Compound Engineering's `ce-retro` finds what costs agents effort. Every new or changed check follows this skill's steps, whichever skill proposed it.
- **"A human's approval":** the owner runs the commit with `LINTEL_OWNER=1` from their own terminal. Agents cannot set it.
- **Where a check lives:** rules shared across repos live in lintel (`.lint-config`). A rule for one repo lives where its `AGENTS.md` says, else `tools/lint/`. A rule moves to lintel when a second repo needs it.
- **Before adding a rule to a shared config:** check how the tool merges two blocks that set the same rule. In ESLint flat config a later block replaces the earlier options, so a repo ban can silently drop a lintel ban.
- **The rule table:** the "Rules" table in the repo's `AGENTS.md`. Add one if it is missing, within the 100-line limit.
- **Lessons no check can carry:** go to `ce-compound` (`docs/solutions/`), not here.
