# Concepts

Shared domain vocabulary for this project — entities, named processes, and status concepts with project-specific meaning. Seeded with core domain vocabulary, then accretes as ce-compound and ce-compound-refresh process learnings; direct edits are fine. Glossary only, not a spec or catch-all.

## Sandboxed dispatch

The skills that dispatch and supervise runs, `dispatch-sandbox-agents` and `milestone-supervisor`, live in
[skills-rnd](https://github.com/bishalu/skills-rnd) and are linked per project; the terms stay here because the
router's rules use them.

### Run
One headless agent session working a single unit of work in its own disposable sandbox, on its own branch, ending in one completion signal.

A run is the unit of both dispatch and review: its branch carries only its own work, and its record is what the lifecycle is judged against. A run that stops early can be resumed, and a resumed run writes to its own session record rather than to the log its launch wrote, so both are part of its record. Entering a run with a command while its prompt is still working overwrites the run's status, which is why only an interactive visit, or a resume after it has stopped, is safe.

### Orchestrator
The host session that cuts work into runs, writes each run's prompt, launches them under the concurrency cap, and lands the branches that come back.

The orchestrator holds the credentials and is the only party that can push. A run does neither.

### CE lifecycle
The ordered phases a run owes: route the work first, plan when the spec is too thin to code against, build, review its own diff, and record a lesson that cost real time.

An obligation rather than advice. A run that skipped a phase it owed is refused at the moment its branch would be landed, not at the moment it skipped it.

### Host review
The orchestrator's own review of a run's diff, standing in for a lifecycle phase the run did not complete itself.

A host review names the commit it covered, and covers that commit and its ancestors only: whatever the run commits afterwards is outside it. It is the receipt the enforcement treats as authoritative, because a run writes its own record.

## Skill routing

### Wayfinder bundle
The Matt Pocock skills reached from `/wayfinder`: the manual entry points the user types and the techniques they call by name (`grilling`, `domain-modeling`, `prototype`, `research`).

The entry for starting a whole new endeavor larger than one session, and for nothing else. Its techniques are never a supporting skill for Compound work, and a sandbox run fed by its spec and tickets still builds with `ce-work` and reviews with `ce-code-review`.

### Listing tier
How a skill appears in the one listing Claude Code shows the model: Listed (name and description), Name-only (a bare `- name`, still callable), Manual (absent; typed only), Off (absent and not typable), R&D (not installed globally; linked into the projects that opt in), or Removed (dropped from curation).

Every model-visible entry has exactly one. The tier is set where that source can be changed: `curation.json` for what this repo builds, `skillOverrides` in `src/settings-snippet.json` for Claude Code's bundled and `anthropic-skills` entries, and nothing for Compound Engineering, which is a fixed cost. `scripts/check-listing.py` fails on an entry with no tier.
