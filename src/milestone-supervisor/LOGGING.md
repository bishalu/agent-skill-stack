# What the supervisor writes down

Read when writing a chain.log entry, a STATUS.md row or a milestone report, and when reading one back.

## Logging

The events ledger, `.milestones/events.jsonl`, is how the process is judged later; write to it as things happen, not from memory at the end. It is append-only, and it is where the history lives: `grades.jsonl` beside it is a derived current summary rebuilt from these ledgers, so re-grading a milestone replaces its line and erases none of its acceptance, findings or effort. The driver writes integrate, push, budget, mutation, acceptance, finishing-turn and gate-failure events itself. A gate failure is recorded once: the sandbox post-turn gate writes the `gate FAIL` finding, and the integrate routes write the integrate event instead, because a finding beside it would count the same failure twice. The supervisor writes two kinds:

```
python3 ~/.claude/skills/milestone-supervisor/grade.py event finding --change milestone:N \
  stage=<stage> raised_stage=<stage> title='<one line>' confirmation=<executable|reviewer|owner> [reviewer=<name>] [step=<step>] [bundle=<bundle>] \
  [expectation='<what was violated>'] [observed='<what happened>'] [trigger='<the conditions>'] [consequence='<what it cost>'] \
  [causes='[{"cause": "<one cause>", "status": "suspected|confirmed"}]'] [learning=docs/solutions/<file>.md] [learning_recurrence='<the earlier occurrence>|unknown']
python3 ~/.claude/skills/milestone-supervisor/grade.py event intervention --change milestone:N \
  actor=<supervisor|owner|agent> intervention_class=<environment|context|reconciliation|spec> minutes=<M> detail='<what>'
```

- A `spec-clarification` finding also takes `kind=<conflict|reinterpretation|uncovered-appendix>`; no other stage takes a kind.
- Plan doc-review is logged from its commit, not by hand: `grade.py plan-review N --commit <sha> [--minutes M] [--tokens T]` writes one `plan-doc-review` finding per changed section of the plan file that commit modifies, plus a stage event carrying the minutes and tokens. It refuses a commit that adds the plan rather than modifying it, which is why the standing rules have the plan committed before `ce-doc-review` and its corrections in their own commit. The report shows plan review as corrections applied against the escapes attributed to it, and never lists it as a drop candidate.
- A finding names the stage it was found at in `stage` (`spec-clarification`, `plan-doc-review`, `code-review`, `supervisor-review`, `evaluator`, `gate`, `mutate`, `integrate`, `owner`) and how it was confirmed: `executable` only when a failing check exposed it, `reviewer` when one or more agents asserted it, `owner` when the owner found it. Agreement between reviewers never makes a finding `executable`. When a check later confirms it, log the same title again with `confirmation=executable`.
- **Always set `raised_stage`**: the stage that raised the issue, as against `stage`, the stage that found it. They are usually the same and the field is still written, because a finding with no `raised_stage` cannot be told apart from one raised where it was found, and the two answer different questions. Nothing here computes containment from them; the capture comes first.
- A finding may say what it means as well as what it is: `expectation` (what was violated), `observed`, `trigger` (the conditions), `consequence`. `causes` is a list, may be empty, and may hold the cause `unknown`; every entry says `suspected` or `confirmed`, so a finding is never forced to a single cause. Leave `valid`, `uniqueness`, `actionable` and `consequential` unset at capture — they are a later pass's, not a guess at the moment of writing.
- `learning=<path>` cites the learning the finding came from, and `learning_recurrence` names the earlier occurrence it recurs from, or `unknown` where none is identifiable. **A learning reference records that a learning was reused, never that it worked.** Do not report reuse as effectiveness, in a report or anywhere else; whether the learning prevented a recurrence or moved its detection earlier is a question a later analysis asks of these two fields, not something this capture answers.
- `accept` writes an `acceptance` event itself, one per criterion it binds: the criterion, the spec version it was judged against, the candidate revision, the evidence and its kind. `.milestones/acceptance/N.json` stays the record `integrate` reads; the event is the history of who bound what, and nothing reads it for a decision.
- An intervention is anything the supervisor or owner did so the run could continue: `environment` (a tool installed, a seed fixed), `context` (information the agent lacked), `reconciliation` (ledgers, branches or reports brought back into agreement), `spec` (the spec clarified or changed). Minutes are required unless the actor is the owner.

Every 10 changes, run `python3 ~/.claude/skills/milestone-supervisor/grade.py report --last 10` and act on it: narrow or drop a stage with no confirmed catch in the window, and fix the cause of the top intervention class. Gate failures the driver wrote are listed apart from findings. Write what you changed, or why you changed nothing, into `chain.log`.
