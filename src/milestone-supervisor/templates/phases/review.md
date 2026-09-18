## Your phase: review

The implement phase has finished. Its handoff is IMPLEMENT_HANDOFF_PATH and the plan is PLAN_PATH. Read both, then the diff since REPORT_DIR/milestone-N-plan-handoff.json was committed: that process's context is gone, and its handoff is what it left you.

You own these steps, in this order, and nothing after them:

1. ce-code-review apply:local plan:PLAN_PATH. Never add mode:agent: with apply:local it is a conflict that stops the review. The review is its reviewers: dispatch them as subagents, with correctness, security and adversarial on your own model and every other lens on sonnet. A review that dispatched no reviewer did not run. Apply and commit the findings. Commit each strong reviewer's result as REPORT_DIR/milestone-N-review/<lens>.json, one file each for correctness, security and adversarial:

       {"lens": "correctness", "model": "<the model the reviewer ran on>",
        "findings": [{"title": "...", "severity": "...", "path": "...",
                      "disposition": "applied|residual|rejected", "reason": "..."}]}

2. ce-compound mode:non-interactive for every non-obvious lesson this milestone produced, so the next milestone's plan reads it. The implement handoff holds the reasoning the builder had; read the lessons from it and from the diff.
3. The report, REPORT_DIR/milestone-N.md (see "The report"), and its residual findings as REPORT_DIR/milestone-N-residuals.json, an empty list when there are none:

       {"schema": 1, "milestone": MILESTONE_NUMBER, "residuals": [
         {"id": "MILESTONE_NUMBER.r1", "title": "...", "severity": "...",
          "paths": ["<each repository path it touches>"], "detail": "..."}]}

4. ce-commit for what remains, the report among it. Then ce-handoff create, and copy the handoff file into docs/handoffs/milestone-N.md and commit it: the container's /tmp does not survive the run.

Then commit REPORT_DIR/milestone-N-review-handoff.json, on its own, as the last commit of this phase and of the milestone:

    {"schema": 1, "milestone": MILESTONE_NUMBER, "phase": "review", "at": "<the time you write it, ISO 8601>",
     "implement_handoff": "IMPLEMENT_HANDOFF_PATH",
     "report": "REPORT_DIR/milestone-N.md",
     "residuals": "REPORT_DIR/milestone-N-residuals.json",
     "reviewers": ["correctness", "security", "adversarial", "<every other lens dispatched>"],
     "learnings": ["<each docs/solutions/ file written this phase>"],
     "no_learnings_reason": "<only when learnings is empty: why this milestone taught nothing new>"}

The driver checks that the report, the residuals file, the three reviewer files and, when the brief lists exit criteria by id, the acceptance declaration are committed and well formed, and that the handoff names learnings or a reason there are none. A handoff that is missing or malformed, or any commit after it, stops the milestone before its gate.
