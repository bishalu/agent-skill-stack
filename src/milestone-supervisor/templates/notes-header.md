---
requires: 14 15 16 17 18
written_against: 4cf608730774
touches: infra/terraform/ src/app/tracing.py
---
An example of .milestones/notes-N.md with the header run-milestones.sh reads at launch (KTD9).
Everything above the second `---` is the driver's and is left out of the brief the agent gets;
everything below it is the notes.

- `requires`: milestone numbers, space or comma separated. The launch refuses while any of them
  has an empty Merged cell in .milestones/STATUS.md, and names each one.
- `written_against`: the integration-branch commit the notes were written against
  (`git rev-parse HEAD` when you write or re-read them). A value that is not a commit refuses.
- `touches`: paths or directories the notes make claims about. The launch refuses when
  `git diff --stat <written_against> HEAD -- <touches>` (INTEGRATION_BRANCH in place of HEAD when
  set) is not empty, and prints that diffstat.

A refusal is fixed by re-reading the notes against what changed and re-dating written_against;
no flag overrides it. A --from-phase plan relaunch is checked the same way. A notes file with no
header still launches, with a warning in chain.log.
