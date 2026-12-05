---
title: Skill Listing Budget Reconsolidation - Plan
type: refactor
date: 2026-12-03
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Skill Listing Budget Reconsolidation - Plan

## Goal Capsule

- **Objective:** In any repo the owner opens, every skill that should fire on its own is shown to the model with its description, so routing no longer depends on which skills happened to be used recently, and the stack carries no skill or source that has not earned its place.
- **Means:** Measure the real listing, give every skill a tier (KTD1), cut repo-controlled descriptions through curation and everything else through `skillOverrides` (KTD2, KTD3), move the owner's domain skills to a private opt-in bucket (KTD6), and add a guard that fails when the listing outgrows its target (KTD7).
- **Authority:** owner decisions in Key Decisions below, then this plan's KTDs, then unit text. Drops of whole sources or skills are proposals until the owner approves them (U10).
- **Stop conditions:** stop and ask if the probe (U1) shows a Claude Code version whose listing format or budget formula differs from the one measured here; if a trim drops an eval case below 100% twice after a re-word; or if any change would need Compound Engineering forked.
- **Execution profile:** small commits in unit order, each verified before the next; live eval sessions only in U9, plus at most a handful of targeted cases while iterating on a trim.
- **Who finishes:** `ce-work` builds U1 to U5 and the code and tests of U7, then pauses: the owner runs U6 (private repo, files outside this repo), after which `ce-work` finishes U7's live verification, U8 and U9. The owner approves U10.

---

## Product Contract

### Summary

The listing Claude Code builds from every installed skill is 58,342 characters against a 30,000 budget, so it truncates descriptions in order of recent use and two eval-required skills went 0/3. This plan brings the listing to about 23,400 characters by tiering all 121 entries, trimming what the repo controls, hiding or name-listing what it does not, and moving twelve personal domain skills out of the global install. A guard in `install.sh` and the eval runner keeps it there.

### Problem Frame

The stack was built to stop skills from racing, and its eval proved that at 100%. Since then the installed set grew: an upstream sync, the claude.ai-synced `anthropic-skills` set, Claude Code's own bundled skills, and the owner's personal skills all land in the same listing. Over budget, Claude Code keeps full descriptions for bundled skills, then fills the rest by a usage score that decays with a 7-day half-life, and shows everything else as a bare name. A skill nobody has used lately, which is exactly a passive overlay waiting for its first relevant prompt, loses its trigger. `aws-sdk-python-usage` and `refactor-module` both had zero recorded use and both went 0/3.

The stack is meant to be installed once and used across every repo, including monorepos whose own `<project>/.claude/skills` add more entries on top. So the fix is a smaller listing with headroom, not a bigger budget.

### Key Decisions

- **Compound Engineering is the primary lifecycle and wins ties.** (session-settled: user-directed — chosen over letting a non-CE workflow own a phase: one owner per phase.) Governs R10.
- **Compound Engineering stays native and unmodified.** Its 29 listed entries (8,379 chars) are a fixed cost; no fork. Governs R4.
- **The wayfinder bundle is only for starting a whole new large endeavor.** (session-settled: user-directed — chosen over using its techniques as supporting skills: CE owns ordinary work.) Governs R5.
- **Bundled `code-review` stays hidden; bundled `simplify` stays beside `ce-simplify-code`.** (session-settled: user-directed — chosen over hiding `simplify`: different moments.) Governs R6.
- **Bundled `security-review` and `init` stay, with router lanes and eval guards.** (session-settled: user-directed — chosen over removing them.) Governs R6. See Open Questions for the visibility follow-up the measurements raise.
- **`mc` becomes a first-party skill under `src/mc/`, tier Name-only, and must stay model-invocable.** (session-settled: user-directed — chosen over the R&D bucket, over staying a personal skill, and over Manual: the owner types `/mc` mid-sentence, and the harness then needs the model to call the Skill tool, which `disable-model-invocation` blocks.) Governs R7.
- **Domain personal skills move to a private, opt-in bucket.** (session-settled: user-directed — chosen over keeping them global: the owner reports they usually do not work and should not load everywhere.) Governs R8.

### Requirements

**Listing size and fidelity**

- R1. With the stack installed, the CLI logs no `Skill listing over budget` warning in a session started outside any project, and the listing is at most 24,000 characters.
- R2. Every skill whose tier is Listed keeps its full description in that listing, independent of usage history.
- R3. Every description this repo controls is at most 400 characters (`description` plus `when_to_use`, as the CLI joins them, without the `- name: ` prefix that Appendix C's entry lengths include).

**Tiering**

- R4. Every model-visible entry, including bundled, `anthropic-skills`, plugin workflows and commands, has exactly one tier: Listed, Name-only, Manual, R&D, Off, or Removed.
- R5. Wayfinder delegation techniques stay callable by name; none is a supporting skill for CE work.
- R6. The settled bundled lanes hold: `code-review` hidden, `simplify` listed, `security-review` and `init` installed with router lanes.
- R7. `mc` is built and linked by `install.sh`, listed name-only, and a typed `/mc` mid-sentence still loads it.

**Sources and personal skills**

- R8. The owner's domain skills are not installed globally; they live in a private repo and are linked per project on request. Cross-project personal tools stay global.
- R9. Each upstream source carries a recorded keep, trim, or drop verdict with evidence, and drops happen only after owner approval.

**Routing quality**

- R10. The full live sweep (corpus and held-out) passes at 100% with zero duplicate-owner runs.

**Guard**

- R11. `install.sh` and `eval/run-eval.py` fail with an actionable message when the listing would exceed the target or an entry has no tier.
- R12. README, ARCHITECTURE, CONCEPTS, ROUTING-EVAL and VERIFICATION state the same facts about the listing, the tiers and the guard.

### Success Criteria

- `ho-boto3-presign` and `ho-tf-modularise` pass 3/3 with no budget setting raised.
- Plain requests for each name-only skill with a self-describing name (`dataviz`, `pdf`, `xlsx`, `docx`, `pptx`, `loop`) still load it, or that skill goes back to Listed.

### Scope Boundaries

- Not in scope: changing Compound Engineering, raising `skillListingBudgetFraction`, rewriting skill bodies (only descriptions, flags and tiers change), or editing the personal skills' contents.
- Outside this public repo: the private R&D repo and the personal skills themselves. This repo documents the pattern and counts global personal skills only as an unnamed total in probe output; it never names or copies them. The one permitted change to a personal skill is U6's fix of a frontmatter hook path that points under `~/.claude/skills`.
- Inside a project, the 6,000-char headroom (KTD5) is the only protection until `check-listing.py --cwd <repo>` is run there; U8 documents that check.
- Deferred: a per-repo listing check for specific monorepos (the probe supports `--cwd`, but no repo is wired yet).

### Open Questions

Deferred to the owner; none blocks U1 to U8. U9 needs the owner to finish U6 first.

- Q1. Approve the drops in U10: Pocock `code-review`, Vercel `vercel-optimize`, the `emilkowalski` source (`improve-animations`), and AWS `aws-billing-and-cost-management`?
- Q2. `security-review` and `init` are reachable by `skillOverrides` after all (measured, KTD3). Keep them Listed as settled, or set them `user-invocable-only` so the router's "run only when the user types them" is enforced rather than advised?
- Q3. Keep `claude-api` (1,184 chars) and `update-config` (707) Listed, or name-only them for another ~1,850 chars of headroom?
- Q4. Bring `frontend-design@claude-plugins-official` (95 recorded uses, the most-used non-CE skill) under `install.sh` and `sources.json` like CE, or leave it as a personal plugin?
- Q5. Name and location of the private R&D repo, and which projects opt in first.
- Q6. `design-transfer` and `verify-site` have no eval coverage and no recorded use. Name-only (this plan) or Listed with an eval case each?
- Q7. When only Compound Engineering's growth pushes the listing past 24,000, should the guard block install (this plan) or warn and proceed? The margin after this plan is about 600 chars, so one CE release can cross it.

### Sources

Measured on 2026-12-03 with Claude Code 2.1.336 (Appendix A has the method and the full per-entry table).

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Six tiers, defined by mechanism.** Listed: full description, at most 400 chars where the repo controls it. Name-only: `skillOverrides: "name-only"`, shown as `- name`, still callable by the model and by a typed `/name`. Manual: `disable-model-invocation: true` (or `user-invocable-only` for non-plugin skills), absent from the listing, typed only. Off: `skillOverrides: "off"`. R&D: not installed globally. Removed: dropped from curation. Name-only replaces the old "narrow the description to delegation" approach for delegation-only skills, because a description nobody should match costs characters and still invites matches.
- KTD2. **Repo-controlled text is cut in `curation.json`, nowhere else.** Vendored skills and fork skills use the existing `frontmatter.description` override. Two new curation keys cover fork surfaces the build does not reach today: `commands.<name>.frontmatter` for plugin commands, and `workflowMeta.<name>` for the `description` and `whenToUse` fields of a plugin workflow's `export const meta`. Workflows have no `disable-model-invocation` (the CLI reads only name, description, whenToUse and phases), so a stub description is the only lever that keeps them callable.
- KTD3. **Everything the repo does not author is tiered through `skillOverrides` in `src/settings-snippet.json`.** Measured: overrides reach bundled skills (including `init` and `security-review`), the `anthropic-skills` set (bare or `anthropic-skills:`-qualified keys both work), and personal skills. They do not reach plugin skills, so CE stays as shipped and ToB/AWS go through KTD2.
- KTD4. **`install.sh` owns the override keys it wrote.** Today a snippet string is set only where the key is absent, so a later tier change never lands. Record the values `install.sh` wrote in a state file under `$CLAUDE_HOME`; on the next run, update or remove a key whose live value still equals what was recorded, leave any key the owner changed, and print each one it left.
- KTD5. **Target 24,000, not the 30,000 budget.** The 6,000 gap is headroom for a monorepo's own project skills and for CE growing between syncs. The budget itself is `floor(3,000,000 x skillListingBudgetFraction)` on this host for Opus, Sonnet and Haiku alike (measured at fraction 0.01 and 0.2), so raising the fraction was rejected: it buys routing fidelity with context on every prompt, which is the bloat the owner asked to remove.
- KTD6. **R&D bucket: a private repo with project-scoped links.** Claude Code loads `<project>/.claude/skills` only inside that project, so a per-project symlink is the opt-in. The private repo carries a manifest marking each skill `global` or `rnd` and a link script that refuses to run outside a git work tree, resolves the exclude file with `git rev-parse --git-path info/exclude` (so it works in worktrees, where `.git` is a file), writes the exclude entry before creating the link, and confirms with `git check-ignore`, removing the link and failing if the path is not ignored. The link is never committed, so each new worktree of an opted-in project needs the script run again. Two cross-project tools stay `global`.
- KTD7. **The guard is one probe of the real listing.** `scripts/check-listing.py` starts `claude -p` twice against a 127.0.0.1 capture endpoint that answers HTTP 400 to every request, so no model request leaves the machine and no tokens are spent. Both runs pass `--strict-mcp-config` with an empty server list, so no MCP server starts. Pass one raises `skillListingBudgetFraction` to 0.2 through `--settings`: its request body carries the full, untruncated listing, which gives exact per-entry sizes and the total. Pass two uses the effective settings and only reads the CLI's own budget line from `--debug-file`. The probe fails when pass two logs the over-budget warning, the pass-one total exceeds the target, or an entry has no tier. A static estimator with a committed allowance file was rejected: it copies an undocumented formula, goes stale with every Claude Code release and every claude.ai skill sync, and would carry one machine's numbers into a public repo.
  - **Classification.** Linked from `build/` is this stack; a `plugin:` prefix is a plugin (named only when its marketplace is in `sources.json` or is the official one); `anthropic-skills:` is that set; an entry with no file under `$CLAUDE_HOME/skills`, `$CLAUDE_HOME/commands` or the probe cwd's `<cwd>/.claude/skills` is bundled. Everything else, including personal skills and private-marketplace plugins, is counted as `unmanaged` (count and chars only, never names).
  - **Tiers it checks against.** A bundled or `anthropic-skills` entry is tiered when `src/settings-snippet.json` has a `skillOverrides` key for it. Listed ones carry an explicit `"on"`, so a new entry from a Claude Code upgrade or a skill sync fails as untiered instead of landing Listed by default.
  - **Privacy.** The capture server binds a random 127.0.0.1 port, never forwards, never stores headers, and has no dump-to-disk option. Request bodies stay in memory. The debug file and the neutral cwd live in one 0700 `mkdtemp` directory that is deleted after parsing. Failure messages print the Claude Code version and body length, never the body. The JSON result records sizes, counts and the Claude Code version, never a path. Test fixtures are hand-written synthetic bodies, never derived from a capture.
- KTD8. **The eval runner refuses to sweep an over-budget listing.** Every eval session also increments `skillUsage` in `~/.claude.json`, which is the truncation priority, so an over-budget sweep changes the very ordering it measures. A sweep only means something once the listing fits.

### High-Level Technical Design

Directional, not a specification.

```text
install.sh (full and --config-only)
  link skills, install plugins (fingerprints now cover SKILL.md, commands/, workflows/)
  merge_config: CLAUDE.md block, settings-snippet (managed skillOverrides per KTD4)
  scripts/check-listing.py                    (last step, so it sees the CE just installed)

eval/run-eval.py
  scripts/check-listing.py --json eval/results/listing-<date>.json   (before any case)
  run cases; record listingChars and Claude Code version in each results file

scripts/check-listing.py
  mkdtemp 0700 -> capture server on 127.0.0.1:<random> (400 to all, nothing stored)
  pass 1: claude -p --settings '{"skillListingBudgetFraction":0.2}' --strict-mcp-config
          -> exact listing from the request body (after "The following skills are available ...")
  pass 2: claude -p --strict-mcp-config --debug-file <tmp>  -> budget line only
  fail if pass 2 warned, pass-1 total > 24,000, or an entry has no tier; delete tmp
```

### Assumptions

Headless run with no synchronous owner, so the inferred scope is recorded here.

- The projected 23,398 characters assumes the trims in Appendix B land at their target lengths, U6 is done, and CE stays at 3.40.0; each CE upgrade is re-measured by the guard at the end of `install.sh`.
- Name-only entries with self-describing names (`pdf`, `xlsx`, `docx`, `pptx`, `dataviz`, `loop`) still route on plain requests. One live check confirmed only the typed `/name` path; the held-out cases U4 adds test the plain path, and a skill that fails them goes back to Listed.
- Personal skill tiers follow the owner's statement that domain skills usually do not work. The per-skill list is in the owner's report, not in this public file.
- The probe's parse anchors on a CLI string that may change between versions; the probe fails loudly when it cannot find it, naming the Claude Code version.

### Risks

| Risk | Mitigation |
|---|---|
| A trim removes the clause that made a passive fire (the eval found this twice) | Keep each skill's opening clause and trigger verbs; cut examples and boundary prose first; re-run that skill's three passive tests (VERIFICATION) before moving on |
| CE upgrade adds entries and eats the ~600 char margin | The guard runs after the plugin step, so the install that pulls a larger CE fails and names the CE entries; Q3 holds the next 1,850 chars in reserve; Q7 decides block or warn |
| Remote config changes the budget | With the fraction unset, a GrowthBook value can lift the budget; the target is fixed at 24,000 in the repo, so a budget change never loosens the guard |
| Probe captures an OAuth bearer header | KTD7 privacy rules; U1 also tests whether a fixed dummy `ANTHROPIC_AUTH_TOKEN` yields the same listing, and if it does the probe never uses the real credential |
| Moving `mc` aside inside `~/.claude/skills` leaves a second copy loaded | Install moves pre-existing directories to `~/.claude/skills-archive/` instead (U5) |
| Personal names leak into the public repo through probe output | KTD7 classification folds them into `unmanaged`; a test fails if any name in a results file matches a real directory under `$CLAUDE_HOME/skills` |

---

## Implementation Units

### U1. Probe and inventory

- **Goal:** an exact, repeatable, zero-token measurement of the listing with every entry classified and tier-checked.
- **Requirements:** R1, R4, R11
- **Dependencies:** none
- **Files:** `scripts/check-listing.py`, `scripts/check-listing.test.sh`, `.gitignore`
- **Approach:**
  1. Two-pass probe, classification, tier check and privacy rules per KTD7; `--cwd <repo>` measures inside a project; `--json <path>` writes the result.
  2. Once, compare a run with a fixed dummy `ANTHROPIC_AUTH_TOKEN` against `env -u ANTHROPIC_API_KEY` with the real login. Keep the dummy if the listings match; otherwise record in the script header which entries need the login.
  3. Record the first measurement under `eval/results/` (sizes and counts only).
- **Patterns to follow:** `bootstrap.test.sh` for a temp `CLAUDE_HOME` and `ok`/`fail` helpers; `scripts/render-verification.py` for reading `eval/results/`.
- **Test scenarios:**
  - A synthetic request body containing a 3-entry listing parses to 3 entries and the CLI's total.
  - A body without the listing header exits non-zero with the Claude Code version and body length, and prints no body text.
  - A synthetic debug file with the over-budget line fails the run even when pass one is under target.
  - An entry whose directory exists under the temp `$CLAUDE_HOME/skills` is counted as `unmanaged`, and its name appears nowhere in the JSON.
  - A results JSON containing a name that matches a real directory under `$CLAUDE_HOME/skills` fails the leak check.
  - After a run, the probe's temp directory no longer exists.
- **Verification:** on this machine before any trim, pass one reports 121 entries and 58,340 to 58,342 chars, and pass two reports the 30,000 budget warning.

### U2. Trim vendored descriptions

- **Goal:** every Listed vendored or first-party skill at its Appendix B length, and delegation-only skills moved to Name-only.
- **Requirements:** R3, R5
- **Dependencies:** U1
- **Files:** `curation.json`, `src/engineering-router/SKILL.md`, `src/dispatch-sandbox-agents/SKILL.md`, `src/milestone-supervisor/SKILL.md`, `src/settings-snippet.json` (name-only for `grilling`, `prototype`, `design-transfer`, `verify-site`)
- **Approach:** cut example lists and boundary prose, keep the opening clause and trigger verbs (Risks row 1). `grilling` and `prototype` keep their current narrowed descriptions in curation, since name-only hides them anyway, but the router text stops relying on them.
- **Execution note:** run each trimmed passive's three tests (VERIFICATION, "How passive skills were verified") with `--case` before the next skill, with `skillListingBudgetFraction` raised to 0.2 for those sessions until U9 (KTD8: an over-budget run tests usage ranking, not wording). Record the raised budget in the results file.
- **Test scenarios:**
  - The probe shows every Listed repo-controlled description (`description` plus `when_to_use`, without the `- name: ` prefix) at or under 400 chars.
  - `python3 scripts/build.py` regenerates `DEVIATIONS.md` with each new description beside the upstream text.
- **Verification:** targeted cases for each trimmed passive pass; `DEVIATIONS.md` diff shows only description changes.

### U3. Trim the Trail of Bits and AWS forks

- **Goal:** fork entries at Appendix B lengths, three workflow leaks and one command leak closed, and two duplicate workflow entries stubbed.
- **Requirements:** R3, R4
- **Dependencies:** U1
- **Files:** `scripts/build.py`, `curation.json`
- **Approach:**
  1. `build.py`: apply `commands.<name>.frontmatter` (KTD2); apply `workflowMeta` by replacing exactly the `description:` and `whenToUse:` values inside the first `export const meta = {` literal, failing the build when either key is not found exactly once; record both in `DEVIATIONS.md`, and update the fork's `NOTICE.md` text in `build_fork` to name command frontmatter and workflow meta as modified surfaces.
  2. Fingerprints hash `SKILL.md`, `commands/*.md` and `workflows/*.js`, so `install.sh` reinstalls a plugin whose command or workflow changed.
  3. `insecure-defaults` command `audit`: `disable-model-invocation: true` (the plugin is already classed MANUAL).
  4. Stub the leaks (`codeql-build`, `audit-context`, `audit-pipeline`, workflows of manual-class skills) and the duplicates (`semgrep-scan`, `variants`): one sentence each, `whenToUse` emptied.
  5. AWS: trim `aws-storage`, `amazon-bedrock`, `aws-iam` and `aws-sdk-python-usage`; `aws-observability`, `aws-messaging-and-streaming` and `aws-billing-and-cost-management` get `disable-model-invocation: true` (U10 decides whether billing is dropped outright).
- **Test scenarios:**
  - A workflow file whose meta lacks `whenToUse` fails the build naming the file.
  - Changing only a workflow's meta changes that plugin's fingerprint and no other.
  - The built `insecure-defaults` command carries the flag and the probe no longer lists it.
- **Verification:** probe shows ToB at about 3,520 and AWS at about 1,950 chars; `semgrep` and `codeql` skill bodies still name the workflows they call.

### U4. Tier bundled, anthropic-skills and managed overrides

- **Goal:** every non-plugin entry the repo does not author carries its tier through `skillOverrides`, and later tier changes land.
- **Requirements:** R4, R6, R11
- **Dependencies:** U1
- **Files:** `src/settings-snippet.json`, `scripts/install.sh`, `scripts/bootstrap.test.sh`
- **Approach:**
  1. Add the Appendix C overrides: 8 bundled name-only, 6 `anthropic-skills` name-only, 8 off, an explicit `"on"` for every Listed bundled entry (KTD7), and `code-review` still `user-invocable-only`.
  2. Implement KTD4 with the state file `$CLAUDE_HOME/.agent-skill-stack-managed.json`.
  3. Add held-out cases, each a plain request that names no skill and requires it: a chart for `dataviz`, a PDF form for `pdf`, a spreadsheet file for `xlsx`, a Word document for `docx`, a slide deck for `pptx`, a recurring check for `loop`. Run them at `--runs 2` with the budget raised; a skill that fails both runs goes back to Listed.
- **Test scenarios:**
  - First merge sets every snippet override and records it.
  - Snippet changes `dataviz` from `name-only` to `off`; a second merge updates it because the live value still matches the record.
  - The owner set `dataviz: on` by hand; the merge leaves it and prints that it did.
  - A key removed from the snippet is deleted from settings only when its live value matches the record.
  - The existing "owner values win" and "unrelated keys kept" assertions still pass.
- **Verification:** `bash scripts/bootstrap.test.sh` passes; the probe shows bundled at about 2,730 and `anthropic-skills` at about 150 chars, with no untiered entry; the six new cases pass.

### U5. Make `mc` a first-party Name-only skill

- **Goal:** `mc` ships from this repo, listed as `- mc`, and stays model-invocable.
- **Requirements:** R7
- **Dependencies:** U4
- **Files:** `src/mc/SKILL.md`, `curation.json` (`$local.mc`), `scripts/install.sh`, `src/settings-snippet.json`, `scripts/bootstrap.test.sh`, `eval/corpus.jsonl`
- **Approach:**
  1. Copy the skill body from the owner's personal copy after reading it in full; it is generic. Drop `disable-model-invocation`.
  2. Snippet: `"mc": "name-only"`.
  3. `install.sh`: a pre-existing real directory is moved to `$CLAUDE_HOME/skills-archive/<name>.pre-stack.<ts>`, not left inside `$CLAUDE_HOME/skills`, where it would load as a second skill.
  4. Eval case `mc-typed-midsentence`: a short question ending "also /mc", requires `mc`, owner optional.
- **Test scenarios:**
  - `bootstrap.test.sh` fails if built `mc` carries `disable-model-invocation`, or if the snippet sets `mc` to anything but `name-only`.
  - Linking over an existing real `mc` directory leaves no directory with a `SKILL.md` named `mc` in `$CLAUDE_HOME/skills` other than the link.
- **Verification:** `--case mc-typed-midsentence` passes; a typed `/name` mid-sentence on a name-only skill already loaded it in a live check (Appendix A).

### U6. Move personal domain skills to the private R&D repo (owner-run)

- **Goal:** twelve domain skills and one personal-project skill stop loading globally; two cross-project tools stay.
- **Requirements:** R8
- **Dependencies:** U1 (to measure before and after)
- **Files (this repo):** `README.md` section on the R&D pattern (written in U8)
- **Approach:** the owner creates the private repo with a `global`/`rnd` manifest and the link script from KTD6, moves the directories out of `~/.claude/skills` into it, re-links the two globals, and links domain skills into the projects that use them. One skill's frontmatter hook points at an absolute path under `~/.claude/skills`; it needs a path that survives a project link before it moves.
- **Test expectation:** none in this repo -- the files live outside it.
- **Verification:** the probe from a neutral cwd shows `unmanaged` at the two globals' size (662 chars); the probe with `--cwd` in an opted-in project shows the linked skill; `git status` there shows no new file.

### U7. Guard wired into install and eval

- **Goal:** install and eval stop on an over-target or untiered listing with a message that names the fix.
- **Requirements:** R1, R2, R11
- **Dependencies:** U1, U2, U3, U4, U5 for the code and tests; U6 for live verification, since the listing is about 30,900 chars until the personal skills move out.
- **Files:** `scripts/check-listing.py`, `scripts/install.sh`, `eval/run-eval.py`, `scripts/check-listing.test.sh`, `scripts/bootstrap.test.sh`
- **Approach:**
  1. Failure message: total vs target and budget, the five largest movable entries, and the lever per source ("vendored or fork: shorten in curation.json"; "bundled or anthropic-skills: tier in src/settings-snippet.json"; "personal: move to the R&D bucket"; "Compound Engineering: native, not trimmable here, see Q7").
  2. Also fail on: a repo-controlled Listed description over 400 chars; built `mc` carrying `disable-model-invocation`.
  3. `install.sh` runs the probe as its last step in both the full path and `--config-only`, so it sees the CE just installed and every override just merged. `bootstrap.test.sh` sets `LISTING_CHECK=skip`, which `install.sh` honours with a printed notice, so the merge tests never start `claude`.
  4. `run-eval.py` runs the probe before any case (KTD8) and records `listingChars` and the Claude Code version in each results file.
- **Test scenarios:**
  - A synthetic listing of 23,999 chars exits 0; 24,001 exits 1 with the largest entries named.
  - A name-only entry counts as `- name`.
  - A Listed repo-controlled description of 401 chars fails with its skill named.
  - A bundled entry with no snippet key fails as "untiered: <name>"; the same entry with `"on"` passes.
  - `LISTING_CHECK=skip` skips the probe and says so.
- **Verification:** `bash scripts/check-listing.test.sh` and `bash scripts/bootstrap.test.sh` pass; after U6, `install.sh --config-only` prints the listing total under 24,000.

### U8. Docs and router

- **Goal:** the docs describe the stack as built.
- **Requirements:** R12
- **Dependencies:** U2 to U7
- **Files:** `README.md`, `ARCHITECTURE.md`, `CONCEPTS.md`, `ROUTING-EVAL.md`, `UPDATING.md`, `scripts/render-verification.py`, `VERIFICATION.md` (regenerated), `src/engineering-router/SKILL.md`, `src/claude-md-snippet.md`
- **Approach:**
  1. README: replace "About 8,800 tokens of always-on skill descriptions" with the measured listing size and the guard; add the R&D pattern without personal names; name `check-listing.py --cwd <repo>` as the check to run when adopting the stack in a monorepo and after linking an R&D skill into a project.
  2. ARCHITECTURE: add Name-only to the invocation classes; correct "commands skillOverrides is not documented to reach" (measured reachable); add the listing-budget section.
  3. ROUTING-EVAL: record the over-budget finding (0/3 to 1/1 with the budget raised) and KTD8.
  4. `render-verification.py`: a Name-only class row ("fails by: picked without being named, or never reached by name").
  5. CONCEPTS: add "Listing tier" under Skill routing.
  6. Router: drop references to delegation-only skills as candidates; keep lanes.
- **Test scenarios:**
  - `python3 scripts/check-doc-refs.py` and `python3 scripts/check-doc-style.py` pass.
  - `python3 scripts/check-fact-drift.py .` lists only the intended changed numbers.
- **Verification:** every listing number in the docs matches the latest probe JSON.

### U9. Full sweep

- **Goal:** prove routing at 100% with the listing in budget.
- **Requirements:** R10, R1, R2
- **Dependencies:** U6, U8
- **Files:** `eval/results/`
- **Approach:** install from the branch, probe, then corpus and held-out at `--runs 2` (about 142 sessions; ROUTING-EVAL puts 100 at about $12). Re-run any failure at `--runs 3` before changing a description.
- **Test expectation:** the sweep is the test.
- **Verification:** both result files show pass rate 1.0 and `duplicateOwnerRuns` 0, and each records a listing under 24,000 chars.

### U10. Approved drops (conditional on Q1)

- **Goal:** remove only what the owner approved.
- **Requirements:** R9
- **Dependencies:** owner answer to Q1
- **Files:** `curation.json`, `sources.json`, `MANIFEST.md`, `CREDITS.md`, `README.md`, `ARCHITECTURE.md`
- **Approach:** move each approved skill to `excluded` with its reason; drop `emilkowalski` from `sources.json` if approved; rebuild.
- **Test expectation:** none -- removal of manual-only or unused skills; the guard and the sweep cover regressions.
- **Verification:** `MANIFEST.md` lists each drop with its reason; the probe passes.

---

## Verification Contract

| Check | Command | When |
|---|---|---|
| Guard unit tests | `bash scripts/check-listing.test.sh` | U1, U7 |
| Exact listing | `python3 scripts/check-listing.py` (add `--cwd <repo>` inside a project) | after each of U1 to U6 |
| Install and merge tests | `bash scripts/bootstrap.test.sh` | U4, U5, U7 |
| Build and deviations | `python3 scripts/build.py` then read the `DEVIATIONS.md` diff | U2, U3, U10 |
| Targeted routing | `python3 eval/run-eval.py --case <id> --runs 2`, budget raised until U9 | U2, U3, U4, U5 |
| Docs | `python3 scripts/check-doc-refs.py`, `python3 scripts/check-doc-style.py`, `python3 scripts/check-fact-drift.py .` | U8 |
| Full sweep | `python3 eval/run-eval.py --runs 2` and `--corpus eval/heldout.jsonl --runs 2` | U9 |

## Definition of Done

- Probe from a neutral cwd: no over-budget warning, at most 24,000 chars, every entry tiered; the six name-only routing cases pass or their skills are back to Listed.
- Every Listed repo-controlled description at most 400 chars.
- `mc` listed as `- mc`, built without the flag, `mc-typed-midsentence` passing.
- Corpus and held-out at 100%, zero duplicate-owner runs, listing size recorded in both result files.
- Docs agree with the probe JSON; no personal skill named anywhere in the repo.
- No dead code from abandoned trim attempts; `overlay/` unused unless a unit needed it.

---

## Appendix

### A. Measurement method and evidence

- **Exact listing.** `claude -p` pointed at a local endpoint that returns HTTP 400, with `skillListingBudgetFraction` raised to 0.2 so nothing truncates. The request body's listing block has 121 entries totalling 58,342 chars, within 2 of the CLI's own "121 skills, 58340 chars > 30000 budget". No request reached the API.
- **Budget.** 30,000 for Opus, Sonnet and Haiku at the default and at an explicit fraction of 0.01; a fraction of 0.2 gives 600,000.
- **Truncation order.** Bundled entries are always kept whole. The rest are kept by `usageCount x max(0.5^(days/7), 0.1)` from `skillUsage` in `~/.claude.json`; both failing skills had no entry there.
- **Override reach.** One captured run with overrides set: `dataviz`, `init`, `claude-api`, `anthropic-skills:docx`, `anthropic-skills:pptx` and a personal skill became `- name`; `security-review` and `simplify` set to `off` disappeared; `aws-core:aws-iam` (plugin) was unchanged.
- **Live checks (3 sessions, $0.76).** With the budget raised: `ho-boto3-presign` fired `ce-work` + `aws-sdk-python-usage`; `ho-tf-modularise` fired `ce-brainstorm` + `refactor-module` + `codebase-design`. With `terraform-style-guide` name-only, a prompt ending "also /terraform-style-guide" loaded it.
- **Fire evidence.** 221 scored eval sessions in `eval/results/` plus Skill calls in local transcripts and `skillUsage`. Never fired in any of them: `sarif-parsing`, `aws-observability`, `aws-messaging-and-streaming`, `aws-billing-and-cost-management`, `design-transfer`, `verify-site`, `vercel-optimize`, `improve-animations`, and most `anthropic-skills` and bundled entries.

### B. Listing by source

| Source | Entries now -> after | Chars now -> after | Verdict |
|---|---|---|---|
| This stack (vendored + first-party) | 23 -> 23 (+`mc`) | 10,699 -> 5,675 (+4) | Trim; 4 to Name-only |
| `anthropic-skills` | 14 -> 6 | 10,226 -> 146 | Trim via overrides; 6 name-only, 8 off |
| Compound Engineering | 29 -> 29 | 8,379 -> 8,379 | Keep, native |
| Personal (owner) | 15 -> 2 | 8,194 -> 662 | R&D bucket; 2 stay global |
| Trail of Bits | 16 -> 15 | 7,411 -> 3,520 | Keep plugins; trim; close 4 leaks; stub 2 duplicate workflows |
| AWS | 9 -> 6 | 6,788 -> 1,948 | Trim; 3 Manual, billing drop proposed |
| Claude Code bundled | 14 -> 14 | 6,286 -> 2,729 | Keep lanes; 8 name-only |
| `frontend-design` | 1 -> 1 | 239 -> 239 | Keep |
| **Total** | **121 -> 97** | **58,342 -> 23,398** | |

Sources with no listed entries today, so no listing cost: Cursor (`cli-for-agents` is counted under this stack; `why`, `unslop`, `technical-writing` are Manual, keep), HashiCorp (counted under this stack, keep all three), Vercel and Pocock manual entries (see Q1), `emilkowalski` (one Manual skill, drop proposed).

### C. Per-entry tiers (public entries)

Chars are full listing-entry length (`- name: description`). Personal entries are tiered in the owner's report, not here.

| Entry | Source | Tier | Chars now -> after | Why |
|---|---|---|---|---|
| `compound-engineering:ce-retro` | compound-engineering | Listed | 555 -> 555 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-compound` | compound-engineering | Listed | 499 -> 499 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-setup` | compound-engineering | Listed | 380 -> 380 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:lfg` | compound-engineering | Listed | 378 -> 378 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-prototype` | compound-engineering | Listed | 376 -> 376 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-pov` | compound-engineering | Listed | 362 -> 362 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-resolve-pr-feedback` | compound-engineering | Listed | 353 -> 353 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-noslop` | compound-engineering | Listed | 343 -> 343 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-optimize` | compound-engineering | Listed | 324 -> 324 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-work` | compound-engineering | Listed | 307 -> 307 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-bakeoff` | compound-engineering | Listed | 306 -> 306 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-code-review` | compound-engineering | Listed | 306 -> 306 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-riffrec-feedback-analysis` | compound-engineering | Listed | 296 -> 296 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-simplify-code` | compound-engineering | Listed | 295 -> 295 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-brainstorm` | compound-engineering | Listed | 291 -> 291 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-babysit-pr` | compound-engineering | Listed | 279 -> 279 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-ideate` | compound-engineering | Listed | 278 -> 278 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-plan` | compound-engineering | Listed | 268 -> 268 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-proof` | compound-engineering | Listed | 243 -> 243 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-compound-refresh` | compound-engineering | Listed | 239 -> 239 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-explain` | compound-engineering | Listed | 237 -> 237 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-handoff` | compound-engineering | Listed | 232 -> 232 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-worktree` | compound-engineering | Listed | 224 -> 224 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-commit` | compound-engineering | Listed | 194 -> 194 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-commit-push-pr` | compound-engineering | Listed | 187 -> 187 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-test-browser` | compound-engineering | Listed | 174 -> 174 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-doc-review` | compound-engineering | Listed | 167 -> 167 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-strategy` | compound-engineering | Listed | 151 -> 151 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `compound-engineering:ce-debug` | compound-engineering | Listed | 135 -> 135 | Native, unmodified; plugin skills are out of skillOverrides reach |
| `better-typography` | stack | Listed (trim) | 675 -> 281 | Eval-required; 3 uses + 5 typed |
| `react-best-practices` | stack | Listed (trim) | 672 -> 394 | 32 eval fires; keep the "rules for writing React" opening |
| `react-view-transitions` | stack | Listed (trim) | 655 -> 318 | Eval-required; keep the Astro exclusion in one clause |
| `better-layout` | stack | Listed (trim) | 631 -> 277 | Eval-required; 3 uses + 5 typed |
| `composition-patterns` | stack | Listed (trim) | 511 -> 314 | Eval-required; trim |
| `dispatch-sandbox-agents` | stack | Listed (trim) | 510 -> 327 | 3 eval cases require it; 16 uses |
| `diagnosing-bugs` | stack | Listed (trim) | 496 -> 299 | Escalation partner; eval-required |
| `domain-modeling` | stack | Listed (trim) | 490 -> 279 | 3 eval cases require it on explicit request; 24 uses |
| `engineering-router` | stack | Listed (trim) | 470 -> 352 | 135 eval fires; the routing entry point |
| `writing-for-agents` | stack | Listed (trim) | 470 -> 302 | 3 eval cases require it; 25 uses |
| `grilling` | stack | Name-only | 469 -> 10 | Delegation-only (wayfinder, grill-me); explicit asks use /grill-me |
| `design-transfer` | stack | Name-only | 447 -> 17 | No eval coverage, no recorded use; reached by name |
| `research` | stack | Listed (trim) | 447 -> 252 | wf-research-explicit requires it; trim |
| `codebase-design` | stack | Listed (trim) | 437 -> 279 | Eval-required; trim |
| `tdd` | stack | Listed (trim) | 426 -> 247 | Eval-required; trim |
| `web-design-guidelines` | stack | Listed (trim) | 426 -> 285 | Eval-required; trim |
| `milestone-supervisor` | stack | Listed (trim) | 409 -> 284 | First-party; trim |
| `verify-site` | stack | Name-only | 409 -> 13 | No eval coverage, no recorded use; reached by name |
| `terraform-test` | stack | Listed (trim) | 358 -> 258 | Eval-required; trim |
| `cli-for-agents` | stack | Listed (trim) | 356 -> 258 | Eval-required; trim |
| `refactor-module` | stack | Listed | 346 -> 346 | Eval-required (ho-tf-modularise); 346 already |
| `prototype` | stack | Name-only | 317 -> 11 | Delegation-only; ce-prototype owns prototyping |
| `terraform-style-guide` | stack | Listed | 272 -> 272 | 272 already |
| `static-analysis:codeql-build` | trailofbits | Listed (trim) | 722 -> 122 | Workflow of a manual skill leaks into the listing; cut meta to a stub |
| `differential-review:differential-review` | trailofbits | Listed (trim) | 682 -> 403 | Eval-gated specialist; keep surface list, trim prose |
| `static-analysis:semgrep-scan` | trailofbits | Listed (trim) | 677 -> 152 | Second entry for the semgrep lane; stub meta |
| `variant-analysis:variants` | trailofbits | Listed (trim) | 671 -> 149 | Second entry for the variant lane; stub meta |
| `agentic-actions-auditor:agentic-actions-auditor` | trailofbits | Listed (trim) | 622 -> 311 | Eval-required; trim vendor list |
| `variant-analysis:variant-analysis` | trailofbits | Listed (trim) | 603 -> 337 | Eval-required; trim |
| `sharp-edges:sharp-edges` | trailofbits | Listed (trim) | 446 -> 307 | Eval-required; trim |
| `modern-python:modern-python` | trailofbits | Listed (trim) | 425 -> 331 | Eval-required passive; trim |
| `supply-chain-risk-auditor:supply-chain-risk-auditor` | trailofbits | Listed (trim) | 422 -> 315 | Eval-required; trim |
| `static-analysis:sarif-parsing` | trailofbits | Listed (trim) | 406 -> 193 | 0 fires; called from semgrep/codeql flows, so stays model-visible but short |
| `static-analysis:semgrep` | trailofbits | Listed (trim) | 388 -> 287 | Eval-required; trim |
| `fp-check:fp-check` | trailofbits | Listed (trim) | 364 -> 261 | Eval-required; trim |
| `insecure-defaults:audit` | trailofbits | Manual | 343 -> 0 | Plugin is classed MANUAL but its command is model-visible; add disable-model-invocation |
| `audit-context-building:audit-context` | trailofbits | Listed (trim) | 313 -> 130 | Workflow of a manual skill leaks; stub meta |
| `insecure-defaults:audit-pipeline` | trailofbits | Listed (trim) | 231 -> 126 | Workflow of a manual plugin leaks; stub meta |
| `differential-review:diff-review` | trailofbits | Listed | 96 -> 96 | Already 96 |
| `aws-core:aws-observability` | aws | Manual | 1053 -> 0 | 0 fires; AWS MCP retrieve_skill serves it on demand |
| `aws-core:aws-storage` | aws | Listed (trim) | 1047 -> 304 | S3 is the common AWS surface; trim 1,047 |
| `aws-core:amazon-bedrock` | aws | Listed (trim) | 1033 -> 367 | 9 eval fires; trim 1,033 |
| `aws-core:aws-iam` | aws | Listed (trim) | 1012 -> 300 | IAM touches most deploys; trim 1,012 |
| `aws-core:aws-messaging-and-streaming` | aws | Manual | 981 -> 0 | 0 fires; MCP retrieve_skill covers it |
| `aws-core:aws-billing-and-cost-management` | aws | Manual (drop proposed) | 536 -> 0 | 0 fires; not coding work |
| `aws-core:aws-sdk-python-usage` | aws | Listed (trim) | 522 -> 373 | Eval-required (ho-boto3-presign); keep the operation-keyed trigger |
| `aws-core:aws-sdk-js-v3-usage` | aws | Listed | 310 -> 310 | Already short; 4 uses |
| `aws-core:aws-secrets-manager` | aws | Listed | 294 -> 294 | Already short; 7 uses |
| `dataviz` | bundled | Name-only | 1447 -> 9 | Self-describing name; 5 uses, none in 65 days; fixed cost 1,447 is the largest bundled entry |
| `claude-api` | bundled | Listed | 1184 -> 1184 | 14 uses, 12 eval fires; its trigger is what keeps LLM work from answering from memory |
| `update-config` | bundled | Listed | 707 -> 707 | Its hook trigger ("whenever X") is not guessable from the name |
| `schedule` | bundled | Name-only | 463 -> 10 | Cloud routines; name says it |
| `claude-approvals` | bundled | Name-only | 462 -> 18 | GitHub-app policy files; niche |
| `run` | bundled | Listed | 368 -> 368 | Launch-the-app lane every repo needs |
| `loop` | bundled | Name-only | 344 -> 6 | Typed as /loop; name says it |
| `plugin-authoring` | bundled | Name-only | 275 -> 18 | Mods; niche, reached by name |
| `workflow-authoring` | bundled | Name-only | 252 -> 20 | Loads only for a workflow already opted into |
| `keybindings-help` | bundled | Name-only | 248 -> 18 | Name says it |
| `fewer-permission-prompts` | bundled | Name-only | 191 -> 26 | Name says it; 3 uses, none in 141 days |
| `simplify` | bundled | Listed | 188 -> 188 | Settled: stays beside ce-simplify-code |
| `security-review` | bundled | Listed | 90 -> 90 | Settled: stays with its router lane (see open question on user-invocable-only) |
| `init` | bundled | Listed | 67 -> 67 | Settled: stays with its router lane (see open question) |
| `anthropic-skills:docs` | anthropic-skills | Name-only | 1029 -> 23 | Claude Docs MCP tells the model to load it by name |
| `anthropic-skills:google-workspace` | anthropic-skills | Off (skillOverrides) | 991 -> 0 | No Google Workspace connector in this CLI setup |
| `anthropic-skills:pptx` | anthropic-skills | Name-only | 985 -> 23 | File-type name routes itself |
| `anthropic-skills:xlsx` | anthropic-skills | Name-only | 973 -> 23 | File-type name routes itself |
| `anthropic-skills:computer-use` | anthropic-skills | Off (skillOverrides) | 967 -> 0 | Desktop surface; not used from the CLI |
| `anthropic-skills:docx` | anthropic-skills | Name-only | 959 -> 23 | File-type name routes itself |
| `anthropic-skills:built-in-browser` | anthropic-skills | Off (skillOverrides) | 854 -> 0 | Desktop surface; 1 use |
| `anthropic-skills:chrome-browser` | anthropic-skills | Off (skillOverrides) | 786 -> 0 | Desktop surface; 0 uses |
| `anthropic-skills:artifact-emulator` | anthropic-skills | Off (skillOverrides) | 724 -> 0 | claude.ai artifact tooling; 0 uses |
| `anthropic-skills:deep-research` | anthropic-skills | Name-only | 604 -> 32 | Same lane as Pocock research; reach by name |
| `anthropic-skills:pdf` | anthropic-skills | Name-only | 461 -> 22 | File-type name routes itself |
| `anthropic-skills:morning` | anthropic-skills | Off (skillOverrides) | 367 -> 0 | Personal brief; not engineering |
| `anthropic-skills:skill-creator` | anthropic-skills | Off (skillOverrides) | 353 -> 0 | Duplicate lane: writing-for-agents owns skill authoring |
| `anthropic-skills:import-memory` | anthropic-skills | Off (skillOverrides) | 173 -> 0 | Not engineering |
| `frontend-design:frontend-design` | frontend-design | Listed | 239 -> 239 | 95 uses, the most-used non-CE skill; 239 chars |

Zero-cost entries today (already Manual or hidden): Pocock `code-review` (drop proposed), `grill-me`, `grill-with-docs`, `implement`, `implement-spec`, `setup-matt-pocock-skills`, `to-spec`, `to-tickets`, `wayfinder`; Cursor `why`, `unslop`, `technical-writing`; Vercel `vercel-optimize` (drop proposed); `emilkowalski` `improve-animations` (drop proposed); ToB `codeql`, `audit-context-building`; CE `ce-dogfood`, `ce-help`, `ce-polish`, `ce-product-pulse`, `ce-promote`, `ce-retune`, `ce-sweep`, `ce-test-xcode`, `wtf`; bundled `code-review`, `ship-local`, `steward`.
