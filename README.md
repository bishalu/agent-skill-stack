# curated-skills

**A curated set of Claude Code skills where one skill owns each job.** Ask for a review, and one reviewer answers.

Good skills are easy to find, but they get in each other's way once you install a few collections together. Say you type
"review this PR". Claude picks a skill by reading their descriptions, and seven of them say they review code. This stack
gives the job to one of them. The others get a narrower job, or stay out.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.svg">
  <img alt="Installed side by side, seven skills say they review code. With this stack, ce-code-review does it, and the others have a narrower job or are left out." src="docs/images/review-light.svg">
</picture>

## Try it

You need [Claude Code](https://code.claude.com/docs/en/setup), git and Python 3.9 or later, on macOS or Linux.

```sh
git clone https://github.com/bishalu/curated-skills
cd curated-skills
./scripts/sync.sh
./scripts/install.sh
```

Restart Claude Code and work as usual. The install backs up your settings, then adds the skills, four plugins, five
lines in `~/.claude/CLAUDE.md` and six settings. It runs from this folder, so keep the folder where it is.

The AWS plugin brings two things of its own: a hook that blocks commands that fetch AWS secrets directly, and a connection
to AWS's own server, which needs [uv](https://docs.astral.sh/uv/).

If it isn't for you, `./scripts/uninstall.sh` takes all of that out and puts back anything it moved. Settings you
changed in the meantime stay as you left them.

## What you get

| For | From |
|---|---|
| Planning, building, debugging, reviewing and shipping | [Compound Engineering](https://github.com/EveryInc/compound-engineering-plugin) |
| Test-first work, module design and hard bugs | [Matt Pocock](https://github.com/mattpocock/skills) |
| React, accessibility, layout, type and visual design | [Vercel](https://github.com/vercel-labs/agent-skills), [Jakub Krehel](https://github.com/jakubkrehel/skills), [Anthropic](https://github.com/anthropics/claude-plugins-official) |
| Security reviews and risky dependencies | [Trail of Bits](https://github.com/trailofbits/skills) |
| AWS and Terraform | [AWS](https://github.com/aws/agent-toolkit-for-aws), [HashiCorp](https://github.com/hashicorp/agent-skills) |
| Command-line tools and documentation | [Cursor](https://github.com/cursor/plugins) |

<!-- BEGIN counts -->
That's 79 skills, 34 of them from Compound Engineering. [MANIFEST.md](MANIFEST.md) lists every one, and what was left out.
<!-- END counts -->

## Does it work?

I ran 303 test sessions in Claude Code and stopped each one once it had picked its skills. It never picked two that each
run a whole job, such as planning or review. These are the latest results, from December:

| Test prompts | Picked the right skills |
|---|---|
| The main set | 39 of 41 |
| The same requests in different words | 29 of 32 |

A small request stays small, too. "Change this string typo" started no skill in any of ten runs.

I used both sets to tune the descriptions, and I haven't run them on the original collections yet. So this shows how the
stack behaves, and a comparison comes next. [ROUTING-EVAL.md](ROUTING-EVAL.md) has every result, including the scores I had
to correct.

## How it works

Every change to a fetched skill is in one file, [`curation.json`](curation.json), with the reason for
it. Almost all of them rewrite the short description that Claude reads when it picks a skill. The instructions inside
stay as their author wrote them. [DEVIATIONS.md](DEVIATIONS.md) shows each change next to the original.

Each collection is pinned to an exact commit, so everyone installs the same versions. The results above came from
slightly older ones. `./scripts/sync.sh --update` moves the pins, and if the new versions don't build,
you keep the ones you had.

A small router skill holds the rest of the rules, such as when a security review should join a normal one.
[ARCHITECTURE.md](ARCHITECTURE.md) explains who owns what and why, and [UPDATING.md](UPDATING.md) covers changing it.

## The other two repos

- [bishal-ai-skills](https://github.com/bishalu/bishal-ai-skills) has the skills I wrote myself, such as one that turns open decisions into
  multiple-choice questions.
- [rnd-skills](https://github.com/bishalu/rnd-skills) holds my experiments, which a project opts into one at a time.

## Credits

The skills are their authors' work, and [CREDITS.md](CREDITS.md) names them and their licenses. I decide what goes in
and which skill owns which job, and agents wrote most of the scripts.

[MIT license](LICENSE) for what's original here.
