# Credits

Almost every skill in this stack was written by someone else. This repository adds
curation, routing metadata, a router, and an eval harness. The skills are upstream work
and the credit for them belongs upstream.

## Compound Engineering

[EveryInc/compound-engineering-plugin](https://github.com/EveryInc/compound-engineering-plugin)
by Kieran Klaassen and Trevin Chow at [Every](https://every.to). MIT.

The backbone. Brainstorm, plan, work, simplify, review, compound. It installs unmodified
from a pinned commit, this repo changes nothing about it, and it does most of
the work here. The essay behind it is
[worth reading](https://every.to/source-code/my-ai-had-already-fixed-the-code-before-i-saw-it).

## Matt Pocock

[mattpocock/skills](https://github.com/mattpocock/skills) by Matt Pocock. MIT.

Vendored, some with a rewritten `description`. The rewrites change when each
skill activates so it stops racing Compound Engineering. The methodology inside is
Matt's and is untouched: the deep-module vocabulary, the diagnosis loop, the
red-green-refactor discipline. His collection is worth installing whole if you are not
running Compound alongside it. `claude plugin install mattpocock-skills`.

## Vercel Labs

[vercel-labs/agent-skills](https://github.com/vercel-labs/agent-skills) by Vercel Labs.
MIT.

Vendored, with adjusted descriptions. The React and Next.js
performance rules, the composition patterns, and the Web Interface Guidelines are Vercel
Engineering's work, and the rule files under `rules/` are theirs verbatim.

## Trail of Bits

[trailofbits/skills](https://github.com/trailofbits/skills) by
[Trail of Bits](https://www.trailofbits.com). **CC BY-SA 4.0.**

Two plugins forked into a local marketplace so their descriptions can be narrowed:
`differential-review` and `supply-chain-risk-auditor`. Every
skill body, reference file, agent, hook, and script is theirs unmodified. Eight more
were carried until 2026-12 and dropped for lack of use; MANIFEST.md lists them.

The ShareAlike term matters. The forked plugins under `build/marketplace/` derive from
CC BY-SA 4.0 material, so they stay CC BY-SA 4.0, with attribution and a statement of
changes. `scripts/build.py` writes both into `build/marketplace/NOTICE.md` on every
build. Redistribute this repo's build output and that licence travels with it.

## Amazon Web Services

[aws/agent-toolkit-for-aws](https://github.com/aws/agent-toolkit-for-aws) by Amazon Web
Services. Apache 2.0.

The `aws-core` plugin, forked and trimmed to the skills listed in
[MANIFEST.md](MANIFEST.md). Some descriptions are shorter and two skills are manual; the
instructions inside are AWS's work unmodified. The plugin's own description was rewritten,
because the original advertises CDK, CloudFormation, Neptune and Keyspaces, none of which
survive the trim, and the server it starts is pinned to one version.

## HashiCorp

[hashicorp/agent-skills](https://github.com/hashicorp/agent-skills) by HashiCorp.
**MPL 2.0.**

Three Terraform skills, vendored: `terraform-style-guide`, `refactor-module` and
`terraform-test`. The rest are for authors of Terraform providers, or are
Azure and paid HCP products.

MPL 2.0 is file-level weak copyleft. Those three files stay MPL and are marked as such
in their provenance records. The rest of this repo is unaffected.

## Cursor

[cursor/plugins](https://github.com/cursor/plugins) by Cursor, with per-plugin authors.
MIT.

Five skills vendored, and a sixth, `correct`, kept in `src/correct`. `cli-for-agents` is
Cursor's, under `cli-for-agent/`. `unslop`, `why`, `technical-writing`, `in-your-own-words` and
`correct` come from the `pstack` plugin, copyright 2026 Lauren Tan. `unslop` edited this README,
which is the most direct credit I can give it. `correct` is unchanged except for a
"Local substitutions" section at the end.

## Jakub Krehel

[jakubkrehel/skills](https://github.com/jakubkrehel/skills) by Jakub Krehel. MIT.

Two skills vendored, both with a rewritten `description`: `better-typography` and
`better-layout`. The type and layout values inside are his and are untouched.

## Ideas borrowed for skills that moved out

The published practices behind `dispatch-sandbox-agents` are credited in
[rnd-skills's NOTICE.md](https://github.com/bishalu/rnd-skills/blob/main/NOTICE.md), where that skill now lives.

## This repository

The curation manifest, the build and install scripts, the `engineering-router` skill,
the routing eval harness and corpus, the fixture repo, and the documentation. MIT, see
[LICENSE](LICENSE).

## What this repository distributes

One upstream skill: `src/correct`, by Lauren Tan, MIT, with its license beside it.
`upstream/` and `build/` are both gitignored, so nothing else from an upstream source is
published here, apart from the descriptions quoted in `DEVIATIONS.md`. The rest of what you clone is the curation manifest, the build and install scripts, the router, the eval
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
the statement of changes those licences ask for.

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
| Vendored Anthropic skill | Apache 2.0 | Anthropic |
| `src/correct` | MIT | Lauren Tan |
| Everything else | MIT | this repo |

## Anthropic

[anthropics/claude-plugins-official](https://github.com/anthropics/claude-plugins-official)
by Anthropic. Apache 2.0.

One skill vendored, `frontend-design`, unmodified, with its license beside it.
