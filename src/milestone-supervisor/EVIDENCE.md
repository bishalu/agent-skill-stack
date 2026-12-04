# Proving a criterion

Read when reviewing a milestone's exit criteria, when `integrate` refuses as acceptance incomplete, or when a planted defect is being run.

## Acceptance

`integrate` accepts a milestone only when every exit criterion has sealed evidence or an owner waiver. Start the record at review:

```
run-milestones.sh accept N --init
```

It splits the "Exit:" paragraph of milestone N's section into `.milestones/acceptance/N.json` with ids `N.c1`, `N.c2` and so on, and no evidence. Each criterion is then filled with one of two kinds of evidence:

- A step of a sealed integrate bundle, and the test ids in that step's log that exercise the criterion: `accept N --criterion N.c2 --evidence bundle:<bundle>#<step>:<test id>[,<test id>...]`. Only a bundle `integrate` produced qualifies (clean, milestone N's, the step passed, its log matching its seal and naming every test id as a whole token). Cite the tests that would fail if the promise broke, not every test in the step.
- A caught mutation: `accept N --criterion N.c3 --evidence mutation:<line of mutations/N.jsonl, or its patched seal>`. Only a `caught` verdict whose patch cites this criterion qualifies.

An evaluator's `met` line is context only: attach it with `--context evaluator:<text>` if it helps the owner, never as evidence. A criterion no check can reach needs the owner's `criterion-waiver` approval.

The integrate bundle exists only once `integrate` has gated, so the order is: mutation evidence at review; then `integrate`, which gates and, with criteria still open, refuses with `refused: acceptance incomplete`, keeps the merge local and prints the sealed bundle and the exact `accept` and `approve` commands; then `accept` against that bundle; then `integrate <id> --evidence <bundle>`, or `integrate` again. Evidence counts only on the gated tree and the current gate definition hash, so a code change or a definition change after it means gating and accepting again.

Most criteria never need that order. The agent declares, in `REPORT_DIR/milestone-N-acceptance.json`, the gate step and test ids that prove each criterion, and `integrate` binds each entry against the bundle it just sealed through the same check a hand-written `accept` runs. The declaration is a claim, not a grant: an entry whose step did not pass, or whose test id is absent from that step's sealed log, stays open, and only those open criteria take the order above.

## Planted defects

Before `integrate`, find out whether the gate would notice the milestone's riskiest promises breaking. Write one to three defect patches, or take them from the evaluator's "Defect patches" section. Each patch:

- aims at what would hurt most if silently broken: authorization, persistence, the interaction the spec names;
- is written from the spec section, never from the milestone's tests or report, reading the code only to find where the promise is kept;
- starts with a `# criterion: <id or text>` line before its first diff, naming the exit criterion it breaks, or `# criterion: appendix <path> §<section>` for a contract only the appendices state, such as a tenancy guard. `mutate` checks that the target tree holds that file and a heading with that section, records `criterion_kind=appendix`, and `accept` refuses such a record as evidence for an exit criterion: it proves the appendix contract, and may be cited as context;
- touches no gate definition file, no file a gate step or `GATE_SETUP` or `GATE_ENV` names, nothing under `.milestones/` and nothing outside the repository (`mutate` refuses those).

Save each as `.milestones/mutations/N-<slug>.patch` and run:

```
run-milestones.sh mutate N .milestones/mutations/N-<slug>.patch [--steps name,name]
```

It gates a temporary merge of the sandbox branch into the integration branch head (the baseline, which must pass), applies the patch, gates again running every step, and appends the verdict to `.milestones/mutations/N.jsonl`. `caught` (an integration or replay step failed) is acceptance evidence for the cited criterion. `missed`, or `caught-static` (only lint or types noticed), becomes a finishing turn: the agent adds the test that fails on that defect. `inconclusive` means the step that would catch it is `sandbox-only` and did not run on the host; re-run it where that step runs with `mutate N <patch> --where sandbox`, which overrides `INTEGRATE_GATE_WHERE` for that run alone. Do not edit the config for it: that changes the gate definition hash and costs the owner a fresh `gate-definition` approval.
