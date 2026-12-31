# Updating

```bash
./scripts/sync.sh --update   # newest upstream commits, rebuild, then pin what was built
git diff                     # read what upstream changed underneath you
./scripts/install.sh         # relink skills, reinstall changed plugins
```

Then restart Claude Code. `./scripts/sync.sh` without `--update` goes back to the pinned
commits, and `--update aws` moves one source.

## Hooks

This repo adds none of its own, and the AWS plugin keeps the one AWS ships. The CE gate hook moved with `dispatch-sandbox-agents` and
`milestone-supervisor` to [skills-rnd](https://github.com/bishalu/skills-rnd), where a
project opts in (`scripts/link.sh link` and `scripts/project-settings.py apply`).
`scripts/retire-settings.py` takes back the gate hook, the milestone rules and the
`agent-sandbox` launch verbs an earlier release wrote into `settings.json`, while they are
still what it wrote, and names any it leaves. A hook whose script is gone makes Claude Code
refuse every Bash call, so it runs before that script can go: `build.py` (and so `sync.sh`)
runs it before it replaces `build/` in the checkout the install comes from, and `install.sh`
before it removes a link. `install.sh --config-only` removes no link, so it defers whatever
is still linked and names it. Do not rebuild or install while a milestone run is active in
a project that still relies on the global skills.

## A new machine

Run `scripts/bootstrap.sh` instead of the three steps above; it ends by running
`install.sh`. Rerun it after pulling this repo on a machine that is already set up: it
skips what is in place, and while a sandbox container runs it holds back the agent-sandbox
pull, the image build and the plugin reinstall, and applies only `install.sh
--config-only`. To change a pinned host tool, edit `src/host-tools.txt`; a tool already
installed is never upgraded, so remove the old one first. `bash
scripts/bootstrap.test.sh` covers the settings merge and the dry run.

## What each step does

`sync.sh` checks every clone in `upstream/` out at the commit `sources.json` pins, runs
`build.py`, and re-renders the generated docs. With `--update` it moves to the newest
commits first and pins them only if the build succeeds; otherwise the pins, the docs and
the old `build/` stay as they were. The edits live in `curation.json` and are re-applied to
freshly copied files, so an upstream skill can rewrite its whole body and the curation
survives.

Read what a new version of a plugin starts before you commit its pin: hooks and servers run
on your machine. The build refuses a plugin whose server has no fixed version.

`build.py` refuses while a running container uses `build/`, or when Docker is installed but
does not answer. If Docker is only stopped and no sandbox runs, pass
`--skip-container-check` to `sync.sh`.

`git diff` after an update is the review step, and it is the point of the whole
arrangement. `MANIFEST.md` shows the new pinned commits. `DEVIATIONS.md` shows each
changed description next to the upstream text it replaced. If upstream has already
narrowed a description this repo was narrowing, the diff is where you notice, and the
right move is to delete the override from `curation.json` rather than keep carrying it.

`install.sh` is idempotent. It relinks `~/.claude/skills` (and removes the link of a
skill curation dropped), updates the marketplaces, reinstalls plugins whose fingerprint
changed and uninstalls curated plugins that were dropped, writes the routing block in
`~/.claude/CLAUDE.md`, and merges the managed settings, including the listing tiers.
A plugin that fails to install is named and skipped, and the rest of the run still
happens. The run then exits non-zero with a list of the failed plugins, and rerunning
`install.sh` retries each of them.

Its last step is `scripts/check-listing.py`, which measures the skill listing the model
will see. A sync can grow it: Compound Engineering adds a skill, an upstream lengthens a
description, Claude Code ships a new bundled skill or claude.ai syncs a new one. A BLOCK
names the entry and its lever: shorten a description in `curation.json`, tier a bundled
or `anthropic-skills` entry in your settings (with `--with-tiers`, in
`src/settings-personal.json`, where a new one fails until it has a value), or drop a source. Fix it and rerun `install.sh --config-only`.
A WARN between 24,000 and 30,000 characters is the signal to trim before the next sync
crosses the budget.

## The stale-plugin trap

Claude Code caches a plugin by version. An edited fork keeps its upstream version, so
neither `claude plugin install` nor `claude plugin update` re-copies it, and you end up
testing the old description while reading the new one. This cost me an eval round.

`build.py` writes a fingerprint of each plugin to `build/plugins.json`. `install.sh` compares against `~/.claude/.agent-skill-stack-plugins.json` and
uninstalls then reinstalls only the plugins whose fingerprint moved. If you ever suspect
a stale plugin, delete `~/.claude/.agent-skill-stack-plugins.json` and run `install.sh` again to force a clean
reinstall of everything.

## When a build fails

`FATAL: <path> no longer exists upstream` usually means a rename. Find the new path, update
`curation.json`, and run the update again. Nothing is half-written: a build goes to
`build.tmp/` and replaces `build/` only when it is complete.

`FATAL: no frontmatter in <path>` means an upstream SKILL.md lost its YAML header. That
is an upstream bug. Report it there.

## After any change to a description

Re-run the routing eval. A narrowed description that stops firing is as broken as a broad
one that fires too often, and only a run tells you which you have.

```bash
python3 eval/run-eval.py --runs 3                       # full corpus
python3 eval/run-eval.py --case review                  # one case while iterating
python3 eval/run-eval.py --tag collision                # only the deliberate fights
python3 eval/run-eval.py --corpus eval/regression-reworded.jsonl  # the reworded cases
python3 eval/rescore.py eval/results/x.json             # rescore stored runs, no new sessions
python3 eval/rescore.py eval/results/x.json --out y.json  # also write it, never over a stored run
python3 eval/rescore.py --as-recorded eval/results/x.json  # judge it by the cases as they stood then
```

The runner exits non-zero if any session fired two lifecycle owners. That is the
acceptance gate.

Then regenerate the coverage matrix with `python3 scripts/render-verification.py`. It
counts how many cases require, forbid, and allow each installed skill, and lists any that
no case names at all. Adding a skill without adding cases shows up there immediately,
which is how the last five coverage holes were found.

`rescore.py` matters more than it looks. The stored `fired` list per run is the raw
observation and scoring is derived, so when a scoring rule turns out to be wrong you fix
the rule and rescore rather than paying for the sessions again. Two of my early failures
were bad expectations, not bad routing. The stored file stays as it was recorded: the
rescore prints, and `--out` refuses any existing file that is not itself a rescore.

## Writing a good eval case

Say what you mean in the prompt. One of my cases asked for "a standalone script to
re-encode the audio fixtures" and expected `modern-python` to fire. It never did, across
five runs, and it was right not to: the prompt never said Python and the fixture repo
holds both a `package.json` and a `requirements.txt`. The case became a negative, and a
positive twin that names Python replaced it.

Every positive case wants a negative twin using the neighbouring wording. That is what
catches a description tuned to your corpus instead of to the task.

## Adding a skill

Add an entry under the right source in `curation.json` with its upstream `path`, an
invocation `class`, a `domain`, and, if its trigger needs narrowing, a `frontmatter`
override with a `reason`. Rebuild, then add eval cases covering both the trigger you want
and the neighbour you are afraid of stealing from.

## Removing a skill

Delete its entry from `curation.json`, rebuild, and run `install.sh`, which removes
the skill's link or uninstalls the plugin.

## Uninstalling

`scripts/uninstall.sh` works from the record in
`~/.claude/.agent-skill-stack-managed.json`: what the install added, what it moved, and
where each marketplace pointed before. It keeps any setting you changed since, and tells you
where the backup is. An install made before that record existed left no history of who added
the Compound Engineering and `frontend-design` plugins, so those are named and kept unless
you pass `--include-unknown`.

## Personal tiers

`install.sh --with-tiers` also hides or shortens some skills that come with Claude Code, by
the maintainer's taste (`src/settings-personal.json`). Later installs remember it, and
`--without-tiers` takes it back.

## Upstream drift worth watching

Trail of Bits ships new plugins often, and `MANIFEST.md`'s exclusion list records what
was considered and declined. Read it before adding more. Matt Pocock's `in-progress/`
directory is explicitly unstable and nothing from it is vendored here, which should stay
true. AWS adds skills to `aws-core` regularly, and the fork's `includeSkills` list means
new ones are ignored until you add them deliberately.
