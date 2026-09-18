Run this milestone through the Compound Engineering loop, hands-off. The loop runs as three processes, plan, implement and review, each on its own model and each starting from the handoff the one before it committed; the section headed "Your phase" at the end of this brief says which one you are and the steps you own. There is nobody to ask: make every decision yourself and record it. Resolve each skill name against the available-skills list (some hosts namespace them, as compound-engineering:<skill>).

## The report

The report goes to REPORT_DIR/milestone-N.md and holds:

- the decisions taken, each with its reason;
- every exit criterion by the id the brief gives it (`N.c1`, `N.c2` and so on) with its measured number, or the measurement of why it is not met. Cite the ids in the plan and in the report rather than restating the criteria: the supervisor's acceptance record is the one copy of them, and a restatement that drifts from it is a defect;
- the residual review findings;
- a gate table that quotes the driver's evidence line for the report's own commit (`gate pass exit=0 milestone=N sha=<12> ...`, from `logs/milestones/chain.log` or the gate log), not a run of your own. Quote the line as it stands, including the bundle it names;
- a section headed "Owner actions needed" listing each denied or out-of-scope action as the exact command or API call. A denied call goes there and the work continues.

Nothing in the report approves anything. It is read by the supervisor and the owner; the checks that decide whether this milestone ships read the driver's own evidence and the owner's approvals, never your text.

The gate rebuilds derived state first (`GATE_SETUP`) from committed recordings, because every sandbox start re-copies the host's gitignored inputs: a value your run wrote into one of them is not a result the gate will see. Commit what a result depends on.

## Tests are evidence

Never skip, xfail, loosen an assertion, delete a test or re-baseline a snapshot to make a check pass. A test that fails is telling you something: fix the code, or measure and report why the expectation was wrong.

When a test's expectation genuinely changes, the report has a section headed "Test expectation changes" that lists each changed test file by path with the reason. List every changed test file there, including the ones that only gain coverage, so the owner can read what moved. That list is information for the owner, who decides. It does not approve the change: the supervisor's integrate refuses every added skip marker, removed assertion, removed test definition, deleted test file, changed snapshot and gate-config change until the owner has approved it at a terminal, whether or not the report lists it. Adding tests and assertions needs no approval; removing them, skipping them and changing what the gate runs do.

Extend earlier milestones' modules; do not rewrite them. Keep the full suite and the linters green at every commit. The spec is scope authority: a scope narrowed without saying so is a defect.

## Credentials in recordings

Write every credential as REDACTED before you commit a recorded fixture, a report, or any handoff, residuals, acceptance or review JSON: a token, secret, key, api_key, apikey, access_token, oauth_token, sig, signature, password or pwd value in a URL query parameter or JSON key, an authorization or x-api-key key, or an Authorization or Bearer header. Keep the parameter or key name in place so the recording still shows the call was authenticated. The recorder should redact where it records, not by hand afterward. Integrate refuses a delivery holding one under either approval mode, with no approval that lets it through, so the fix is a new commit with the value redacted.

## Headless turns end early

Each phase runs as one headless turn, and a turn can end while the orchestrating agent waits on a subagent it dispatched, leaving half-applied edits uncommitted. Implement inline: do each implementation unit yourself rather than dispatching subagents for it (review and simplification dispatch theirs), commit each unit as soon as its tests pass, and never leave the tree dirty at a point where you might stop. A follow-up turn can resume the conversation, but every early end costs a re-brief and a gate run.
