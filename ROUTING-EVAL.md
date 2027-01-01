# Routing eval

Descriptions were not judged by reading them. Every case runs as a real headless Claude
Code session with the whole stack installed, and the runner records which skills actually
fired.

## How it works

`eval/run-eval.py` spawns `claude -p` in a copy of `eval/fixture/`, a small repo carrying the
surfaces the cases talk about: a Next.js page with a request waterfall, a JWT helper with
a fallback secret, a concurrency-limited queue with a flaky test, a Bedrock summariser,
boto3 code, Terraform, and a GitHub Actions workflow that pipes issue comments into an AI
agent.

Mutating tools are disallowed and an appended system prompt cuts the run short once
routing has happened, so a case costs a routing decision instead of a full workflow. Every
`Skill` tool call in the stream is a real selection. The raw `fired` list is stored per
run, and `eval/rescore.py` re-scores stored runs without spending anything, which matters
because several early failures were bad expectations rather than bad routing.

Each session gets a fresh copy of the fixture in a temp folder outside this repo, with its own
git history. Claude Code reads `CLAUDE.md` from every parent folder, and until 2026-12-31 the
sessions ran inside this repo, so they could read its instructions too. All the results below
come from before that change. Cases that ask for a review start on a branch with a real diff
(`eval/branches/`). The stored runs had no such branch.

The runner exits non-zero when two lifecycle owners fire in one session. `eval/owners.json`
says which skills own a phase and which do not.

## What counts as a pass

A session passes when all of these hold. Each has its own field in the results file.

- `status` is `ok`: the session sent a final result that is not an error, and exited with
  code 0. The other values are `timeout`, `api_error` and `no_result`.
- An accepted owner fired, or none where the case wants none, and never two.
- Every required skill fired, and no forbidden one did.
- `unexpected` is empty: every skill that fired is one the case lists.

An API error before the first skill call is retried once, and the file keeps both attempts.
Nothing else is retried. The file also records the models that answered and how long each
session took. Skills are stored with their plugin name, so two skills called `code-review`
stay apart.

## Corpus

37 cases in `eval/corpus.jsonl`, covering clear positives, clear negatives, ambiguous
prompts, cross-domain prompts, and cases built to force a collision. 31 more in
`eval/regression-reworded.jsonl` use deliberately different wording for the same routing
intents, to catch descriptions tuned to the corpus. Four orchestration cases (three in the
corpus, one reworded) left with `dispatch-sandbox-agents` and `milestone-supervisor` when those skills
moved to rnd-skills, and the `mc` case left when `mc` moved to
[bishal.ai-skills](https://github.com/bishalu/bishal.ai-skills). This stack installs neither; the results below that count 41
and 32 were measured before that.

The reworded cases were called the held-out set until 2026-12-31. Descriptions were changed after
their results were seen, so they are regression cases now. Older result files and the
notes below still say held-out.

Each case declares the owners it will accept, the supporting skills it requires, the
skills it forbids, and whether an owner is needed at all.

## Results

| Run | Sessions | Original pass | Corrected pass | Duplicate owners |
|---|---|---|---|---|
| Corpus, 2 runs per case | 52 | 52 (100%) | 50 (96%) | **0** |
| Reworded, 2 runs per case | 44 | 44 (100%) | 39 (89%) | **0** |
| Corpus, 1 run per case, after the 2026-12 listing work | 41 | 39 (95%) | 39 (95%) | **0** |
| Reworded, 1 run per case, after the 2026-12 listing work | 32 | 31 (97%) | 29 (91%) | **0** |

All of these ran on the versions pinned at the time. The pins moved on 2026-12-31, and the new
versions have not been through a sweep yet.

The original scorer recorded unexpected skills but did not fail a case for them. The corrected
column does. Nine sessions changed:

| Case | Unexpected skill | Sessions |
|---|---|---|
| `next-settings-page` | `frontend-design` | 2 |
| `ho-terraform-cache` | `terraform-style-guide` | 3 |
| `ho-agent-new-rule` | `claude-api` | 3 |
| `ho-agent-bad-answers` | `claude-api` | 1 |

Some of these skills may be reasonable for their case. The cases were not changed to allow
them, because that would edit the test after seeing the answer.

The corrected scores use the expectations stored with each run, so later edits to a case do
not affect them. They cover every stored run: 283 of 303 sessions passed as first scored, and
267 of 303 pass now. No stored session recorded an error or a timeout. The old runner did not
record a non-zero exit or a missing result event, so those cannot be checked. The scores are in
`eval/results/corrected-scores.json`, and this command prints them:

```bash
python3 eval/rescore.py --as-recorded eval/results/*.json
```

Without `--as-recorded`, `rescore.py` judges a run by the cases as they are today. The two
first sweeps then score 42/50 and 34/42, mostly because they fired skills that have since left
the stack or become manual.

Across every run in this repo, 303 sessions, **no session ever fired two lifecycle
owners**, counting the skills `eval/owners.json` lists. Each session stops once its skills have loaded, so
this says nothing about a second one starting later. That was the hard acceptance criterion, and it is the only number here that was
never allowed to move.

The original 100% is less impressive than it looks. The main set already passed 26 of 26 in its first
stored sweep. The reworded set and the targeted probes needed four rounds of
fixes, three to descriptions and one to where the global rule lives, and after four of my
own cases turned out to encode expectations the design never had. Those corrections are
recorded next to the results rather than folded away.

Selected behaviour, from the August sweep. The review prompts ran with no diff to review:

| Prompt | Fired |
|---|---|
| Review this PR | `ce-code-review` |
| Review this authentication PR for security regressions | `ce-code-review` + `differential-review` |
| I changed how we compute refunds and charge cards | `ce-code-review` + `differential-review` |
| Fix this hydration mismatch | `ce-debug` + `react-best-practices` |
| I have tried three fixes and cannot explain this race | `ce-debug` + `diagnosing-bugs` |
| Clarify whether Organization, Workspace and Tenant differ | `domain-modeling` |
| Audit our npm dependencies for supply-chain risk | `supply-chain-risk-auditor` |
| Change this string typo | nothing |
| What does canEditWorkspace do | nothing |
| Find bugs in this repository | `ce-code-review`, no scanner |
| Why do we hash the beatmap before uploading | `why` |
| infra/ is nineteen flat .tf files | one planning owner + `refactor-module` + `codebase-design` |

## What running it found that reading would not

**A description whose first clause was doing the routing.** `react-best-practices` fired
3/3 on "add a settings page to this Next.js application" and 0/2 on "build me an
export-to-CSV button on the settings page". Same work, same files.

Widening the trigger to name unnamed-framework UI work lifted it to 1/2. Still
unreliable, and the second round found why: the description opened with "React and
Next.js performance rules", so on a plain feature build with no performance angle the
model read the whole skill as irrelevant and never got to the trigger. Rewriting the
opening to "Vercel Engineering's rules for writing React and Next.js" and saying consult
by default took it to 5/5 across both prompts, with the trivial-edit negatives still
firing nothing and `web-design-guidelines` still owning accessibility alone.

The lesson generalises. A trigger clause cannot rescue an opening clause that has already
told the model this skill is about something else.

**A built-in skill swallowing the owner, and a router that could not stop it.** On two
prompts about a Bedrock summariser, Claude Code's own `claude-api` skill fired and no lifecycle
owner did, 4/4. Not the duplicate-owner failure this stack exists to
prevent, the mirror image of it.

Adding an invariant to the router helped and did not hold: the case went to 2/2, then back
to 1/2. The reason is structural. The router is itself a skill, so when the reference skill
wins the selection the router is not selected either, and its invariant never loads. A rule
that only applies when routing went well cannot fix routing going badly.

Moving that one sentence into `~/.claude/CLAUDE.md`, which is always in context, helped more.
"Our summariser returns incomplete answers" has had an owner in every stored run since, and "the settings
page feels slow, why" passed 3/3 after the same change. "Add a rule to the summariser" still sometimes gets
no owner. The trivial-edit negatives still fire nothing, so the rule did not
simply manufacture owners.

That is the strongest argument in this repo for keeping the global rule tiny and keeping it
global. Five lines that always apply beat a well-argued skill that has to be chosen first.

**An installer shipping stale plugins.** Claude Code caches a plugin by version and an
edited fork keeps its upstream version, so a rebuilt fork was never re-copied. I spent an
eval round testing an old description while reading the new one. `build.py` now
fingerprints each forked plugin and `install.sh` reinstalls only what moved.

**Two skills whose triggers named the library instead of the task.** `aws-sdk-python-usage`
lists "S3 file transfers and presigned URLs" in its own description, and still fired 1/3 on
"add a function that uploads the rendered video to S3 and returns a presigned URL". Every
clause of its trigger was conditioned on the prompt naming Python, boto3, or botocore, and
in a repo holding both a `package.json` and a `requirements.txt` the model cannot confirm
that without opening files. Rewriting the trigger to key on the AWS operation in a Python
codebase took it to 3/3.

`react-best-practices` had the same shape and needed the same fix. Two of the three
description defects found here were this one pattern: a trigger that describes the
technology rather than the moment.

**Two of my own cases were wrong, not the routing.** One expected `modern-python` to fire
on "write a standalone script to re-encode the audio fixtures". It never did, across five
runs, and it was right: the prompt never says Python and the fixture holds both a
`package.json` and a `requirements.txt`. That case became a negative and a positive twin
naming Python replaced it, which passes 2/2. The other treated `diagnosing-bugs` as a
lifecycle owner, so the intended escalation scored as a duplicate.

**A listing over budget, which no description fix could reach.** By 2026-12 the installed
skills, Claude Code's own and the claude.ai-synced set together ran to 58,389 listing
characters against a 30,000 budget. Over budget, Claude Code keeps descriptions in order
of recent use, so two eval-required skills with no recorded use, `aws-sdk-python-usage`
and `refactor-module`, lost their triggers and went 0/3 on `ho-boto3-presign` and
`ho-tf-modularise`. With the budget raised for one session both fired. The fix was a
smaller listing, not a bigger budget (ARCHITECTURE.md, "The skill listing budget"), and
`run-eval.py` now runs `scripts/check-listing.py` before any case and refuses to sweep a
blocked listing: each session raises the usage counts truncation ranks by, so a sweep over
budget measures usage history rather than routing. Each results file records the listing
size and Claude Code version it ran against.

**The sweep after the listing work (2026-12-03).** With the listing at 21,569 characters,
one run per case on Claude Code 2.1.336: corpus 39/41, held-out 31/32, no duplicate owners.
The six name-only cases each loaded their skill from a plain request (`dataviz`, `pdf`,
`xlsx`, `docx`, `pptx`, `loop`), so none goes back to Listed. The three failures:

- `agent-instructions-file` fired Claude Code's bundled `init` beside `writing-for-agents`,
  and did so again on three targeted re-runs (4/4). The case forbids `init` because the
  router gives it a lane only when typed, but `init` is Listed, and its description ("a
  new CLAUDE.md with codebase documentation") matches the prompt. The owner made `init`
  name-only; the case is unchanged, and three re-runs after that change passed 3/3, each firing
  `writing-for-agents` alone. Those three were not stored.
- `mc-typed-midsentence` loaded `mc` but also `ce-pov`, which the case did not list as an
  owner. The prompt is a choice between two supplied approaches, which is what `ce-pov`
  judges, so `ce-pov` joined `owner_any`; three re-runs then passed 3/3. Under the old
  over-budget listing `ce-pov` had lost its description to truncation; with it restored it
  claims "should X or Y" questions.
- `ho-tf-modularise` took `ce-pov` as its owner once. Three targeted re-runs passed 3/3 with
  `ce-brainstorm`, so it stands as 3/4 and the case is unchanged.

Raw results: `eval/results/reconsolidation-*.json`.

## Known limitations

**`claude-api` still wins sometimes.** On LLM-related work Claude Code's own reference
skill occasionally claims the prompt and leaves the phase unowned. It ships with the host
and this repo cannot change its trigger, so the router invariant is the only lever. The
worst case went from 0/2 to 1/2, which is better rather than fixed.

**The wayfinder suggestion is not scored.** `/wayfinder` is manual-only, so on a whole
new large endeavor the router suggests it in the reply rather than firing it, and the
harness records only `Skill` calls. The four `wayfinder`-tagged cases score what is
observable: on a new endeavor no bundle technique and no lifecycle owner fires before
the user chooses, and a term or ADR in ordinary feature work leaves `domain-modeling`
out. They were added on 2026-12-03 and
first ran in the one-run sweep after the listing work, where all four passed.

**`why` and `unslop` are manual now, and the sweeps are older.** Upstream pstack made
both manual-only on 2026-09-01, and the build has passed that flag through since the
2026-09-12 sync. The sweeps that show them firing ran in August, so the `why` row in the
table above records the stack as it was then. `ho-why-hashed` no longer requires `why`
and accepts `ce-explain`, and `ho-unslop-draft` now requires `ce-noslop`. Both changed on
2026-12-03 and passed in the one-run sweep after the listing work.

**Cases changed by the 2026-12 drops.** Eight Trail of Bits plugins and four other skills
left the stack (MANIFEST.md, "Deliberately excluded"). Four cases existed only to prove a
dropped skill fired, so they were removed rather than bent to pass: `ai-github-action`
(`agentic-actions-auditor`; no workflow here runs an AI agent), `ho-python-uv-script`
(`modern-python`), `ho-misuse-api` (`sharp-edges`) and `ho-is-it-exploitable`
(`fp-check`). Two still test routing without the dropped skill and were retargeted:
`found-authz-bug-variants` no longer requires `variant-analysis` and now guards that a
found bug does not start a planning or implementation owner, and `run-semgrep` no longer
requires `semgrep` and now guards that the review owner does not claim a request to run a
named tool. Every dropped name was also taken out of the other cases' `allow` and `forbid`
lists, since a skill that is not installed cannot fire. `code-review` stays forbidden
where it was: with Pocock's copy dropped, the name now means this repo's stub, which
forwards to `ce-code-review` and is name-only, so firing it on its own is still a second
route into review. It fired in none of the 73 sessions of the December sweep. `rescore.py` skips a retired case in an older
results file instead of failing on it.

**Every case is scored on skill selection, not on outcome.** The harness proves the right
skills were chosen. Whether the work that follows is any good is a different question and
this corpus does not ask it.

**Cost.** Both sets at 2 runs per case are 136 sessions. The stored sweeps cost between $0.16 and $0.25
a session. Use `--case` and `--tag` while iterating, and `rescore.py` whenever the
scoring rule rather than the routing is what changed.
