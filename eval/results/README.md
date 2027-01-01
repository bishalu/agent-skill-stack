# Eval results

Every file here is the output of `eval/run-eval.py`, kept as evidence rather than
summary. Each holds the prompt, the accept and forbid lists, and the exact skills that
fired on every run, so most claims in [ROUTING-EVAL.md](../../ROUTING-EVAL.md) can be
checked against the raw observation. A few early re-runs of single cases were not kept.

`rescore.py` reads these back and re-scores them without spending anything, which is how several early "failures" turned out to be bad
expectations rather than bad routing.

## The runs that matter

| File | What it is |
|---|---|
| `corrected-scores.json` | Every run below under the corrected pass rule, beside its original score ([ROUTING-EVAL.md](../../ROUTING-EVAL.md)) |
| `final-corpus.json` | Corpus sweep of 2026-08. 26 cases, 52 sessions, scored 52 at the time, 50 corrected |
| `final-heldout.json` | Reworded sweep of 2026-08. 22 cases, 44 sessions, scored 44 at the time, 39 corrected |
| `sweep-1.json` | The first sweep, before any description was tuned. Useful as a baseline |
| `reconsolidation-corpus.json`, `reconsolidation-heldout.json` | One run per case after the 2026-12 listing work (21,569 listing chars). Corpus 39/41, reworded 31/32 at the time, 29/32 corrected |
| `reconsolidation-retest-*.json` | Three targeted re-runs of each case that failed in those sweeps (ROUTING-EVAL.md) |

## The rest

`probe-*` files are collision probes written to test a specific worry: whether MLflow's
`fix-agent-issue` would steal the implementation phase, whether `launch-with-aws` would
claim a deployment request, whether the AWS and Python overlays fire at all. Two of them
sit at 0% and are kept deliberately, because that is where the `claude-api` suppression
and the weak `modern-python` trigger were found.

`round2-*` and `round3-*` are re-runs of individual cases after a description change.
`retest-*` and `rbp-*` are the same thing for the two overlay reliability passes, each
paired with the negative cases the change was most likely to break.

A file scoring 0% is not a defect left in the repo. It is the measurement that caused a
fix, and the fix is recorded in `curation.json` under that skill's `reason`.

## Reproducing

```bash
python3 eval/run-eval.py --runs 2                    # corpus
python3 eval/run-eval.py --corpus eval/regression-reworded.jsonl --runs 2
```

138 sessions in total. The stored sweeps cost between $0.16 and $0.25 a session. Use `--case` or `--tag` while
iterating.
