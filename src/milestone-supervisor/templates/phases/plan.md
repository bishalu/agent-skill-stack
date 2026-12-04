## Your phase: plan

You own these steps, in this order, and nothing after them:

1. ce-plan with the milestone section above as the request. Take the Durable contract: write the plan file, grounded in docs/solutions/ and the milestones pack, and cite the exit criteria by their ids. Commit the plan.
2. ce-doc-review on the plan you just committed. Commit that review's corrections as their own commit: the supervisor counts them from that commit, and a plan whose review is folded into the commit that adds it cannot be counted. When the review asks for no correction, say so in the handoff instead.

Build nothing. The plan is the whole of this phase's output: a later process, on its own model and with none of your context, builds from it, so a decision the plan does not write down is lost.

Then commit REPORT_DIR/milestone-N-plan-handoff.json, on its own, as the last commit of this phase:

    {"schema": 1, "milestone": MILESTONE_NUMBER, "phase": "plan", "at": "<the time you write it, ISO 8601>",
     "plan_path": "<the plan file, relative to the repository root>",
     "doc_review_commit": "<the full sha of the commit holding the doc review's corrections>",
     "notes": "<what the builder must know that the plan does not say, or an empty string>"}

with "no_corrections": true in place of doc_review_commit when the review asked for none. The driver checks that the plan file is committed at plan_path and that doc_review_commit is a commit on this branch. A handoff that is missing, malformed or names neither, or any commit after it, stops the milestone at this phase.
