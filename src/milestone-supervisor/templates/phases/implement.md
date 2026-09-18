## Your phase: implement

The plan phase has finished. The plan is PLAN_PATH and its handoff is REPORT_DIR/milestone-N-plan-handoff.json; read both before anything else.

You own these steps, in this order, and nothing after them:

1. ce-work mode:return-to-caller PLAN_PATH. Implementation and local verification, unit-scoped commits, until the exit criteria are met or you have measured why one is not.
2. ce-simplify-code on the diff this phase wrote (from the plan handoff's commit to HEAD). Commit what it changes.

Leave the review of this work, the learnings and the report to the process after you: it runs on its own model and starts from your handoff. Commit every change: the driver refuses a dirty tree at the end of this phase.

Then commit REPORT_DIR/milestone-N-implement-handoff.json, on its own, as the last commit of this phase:

    {"schema": 1, "milestone": MILESTONE_NUMBER, "phase": "implement", "at": "<the time you write it, ISO 8601>",
     "plan_path": "PLAN_PATH",
     "units_done": ["<each plan unit implemented>"],
     "units_not_done": [{"unit": "<id>", "reason": "<the measurement or decision behind it>"}],
     "simplify": "<what the simplification changed, or why it changed nothing>",
     "verification": "<the commands you ran and what they showed>",
     "notes": "<the reasoning the diff does not show: decisions, deviations from the plan, risks you saw>"}

The next process has none of your context, so what this file does not say is lost to the review and to the learnings. The driver checks that a commit after the plan handoff changes something, that the tree is clean, that units_done names at least one unit and that simplify is stated. A handoff that is missing or malformed, or any commit after it, stops the milestone at this phase.
