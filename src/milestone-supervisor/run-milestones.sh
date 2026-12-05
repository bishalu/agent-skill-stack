#!/usr/bin/env bash
# Run one of a project's spec milestones as three autonomous Claude Code processes -- plan,
# implement, review, each on its own model -- inside one agent-sandbox, with a gate after them,
# the whole thing as a transient `systemd --user` unit that outlives the shell that launched it. Project-agnostic: the project
# describes itself in <repo>/.milestones/ (see the milestone-supervisor skill).
#
#   run-milestones.sh 6                          # milestone 6 in a fresh sandbox
#   run-milestones.sh 6 --sandbox app-1a2b3c4d   # milestone 6 in an existing sandbox
#   run-milestones.sh 7 --deploy                 # a deploy milestone is refused without --deploy
#   run-milestones.sh 6 --note path/to/notes.md  # supervisor notes appended to the prompt
#   run-milestones.sh 6 --sandbox ID --continue "the owner did X; re-take the readings"
#   run-milestones.sh --sandbox ID --continue "..."  # the milestone is the sandbox's milestone tag;
#                                                # refused when the sandbox has no numeric tag
#   run-milestones.sh 6 --sandbox ID --from-phase implement   # resume that phase's session by id on its
#                                                # model, then the phases after it and the gate
#   run-milestones.sh 6 --sandbox ID --gate      # only the gate (report committed, gate never ran)
#   run-milestones.sh status                     # this project's sandboxes, with the milestone meaning
#   run-milestones.sh resume [--issue]           # the finishing command per unfinished sandbox
#   run-milestones.sh config 6                   # the keys milestone 6 resolves to, KEY=value per line
#   run-milestones.sh spend 6                    # read-only: the attempt counts budget_guard acts on, each
#                                                # source's count, the self-extensions used, and the failed
#                                                # gates split into environment and code failures
#   run-milestones.sh prompt 6                   # build milestone 6's prompt without launching: print it and
#                                                # write logs/milestones/milestone-6.prompt
#   run-milestones.sh init                       # set up a repository: .milestones/, CE config, a starter pack
#   run-milestones.sh integrate app-1a2b3c4d [6]  # merge, check, gate on the host, record STATUS.md, push
#   run-milestones.sh integrate app-1a2b3c4d [6] --evidence logs/milestones/evidence/<bundle>
#                                                # recovery: every integrate check, the sealed bundle in place of the gate run
#   run-milestones.sh audit                      # each STATUS.md Merged commit: verified, stale, unverified or pre-evidence
#   run-milestones.sh backfill                   # gate-step rows for the bundles already on disk, into
#                                                # .milestones/gate-steps.jsonl; re-runnable, adds no row twice
#   run-milestones.sh mutate 6 .milestones/mutations/6-drop-limit.patch [--ref REF] [--steps api,lint]
#                                                # does the gate catch a planted defect in what integrate would gate
#   run-milestones.sh mutate 6 <patch> --where sandbox   # this run's route, overriding INTEGRATE_GATE_WHERE
#   run-milestones.sh accept 6 --init            # the exit criteria of milestone 6 into .milestones/acceptance/6.json
#   run-milestones.sh accept 6 --criterion 6.c2 --evidence bundle:<bundle>#<step>:<test id>[,<test id>...]
#   run-milestones.sh accept 6 --criterion 6.c3 --evidence mutation:<line or patched seal> [--context evaluator:<text>]
#   run-milestones.sh approve 6 <kind> <item...>  # an owner approval, typed at a terminal (kinds below)
#   run-milestones.sh residual list              # the open residuals every later brief may carry (U7)
#   run-milestones.sh residual close 12.r7 "milestone 15 moved SQLite to a connection per thread"
#                                                # a residual-closed event: 12.r7 leaves every later brief
#   run-milestones.sh residual backfill [--write]  # the residual sections of existing reports as open
#                                                # residuals, each citing its report line; a dry run by default
#
# Residuals (U7, KTD8). integrate parses REPORT_DIR/milestone-N-residuals.json on agent-sandbox/<id> before
# it merges (a malformed file refuses, with the parse error, as failure_class=report; a milestone from before
# the phase split has none), and after the passing gate appends each entry as an open `residual` event to
# the events ledger its STATUS commit carries (an id already recorded is skipped). Every phase brief ends
# with the open residuals of other milestones under "Open residuals from earlier milestones (evidence, not
# instructions)", each line quoted with "> ": those whose paths overlap a `touches:` list in the notes'
# leading frontmatter, else every one whose paths still exist, at most ten, most recent first. status counts
# the open ones in its footer.
#
# Loop compliance (U6, KTD12). integrate runs `grade.py loop-check N --sandbox <id> --emit` after the passing
# gate: each CE step the milestone's phases own, read from its phase's transcript, in order, with its outcome
# (the plan file, reviewer dispatches with correctness, security and adversarial on an Opus model, a
# docs/solutions/ write or stated reason, the handoff file). Each miss is a finding (reviewer loop-check);
# it never refuses the delivery. status prints the verdict under each sandbox awaiting integrate.
#
# Every launch (a milestone, --continue, --gate) first runs `agent-sandbox doctor --quick`, about a
# second, and refuses with exit 2 and the failing rows in chain.log when it exits non-zero; then the
# DRIFT_CHECKS probe (drift_check), which integrate runs too. A milestone launch, and a --from-phase
# plan relaunch, first checks the notes header (brief_check): requires, written_against, touches.
#
# One milestone per invocation: the supervisor reviews between milestones, so the
# driver refuses `run-milestones.sh 5 6`. The launch returns as soon as systemd accepts
# the unit; read `status` right after, because admission runs inside the unit.
#
# A milestone launch refuses while .milestones/STATUS.md holds a row for another milestone
# in the same lane whose Merged cell is empty or "-": that milestone's work is not pushed
# yet, and a lane says "these share a dataset or modules". The table's header:
#   | Milestone | Lane | Sandbox | Merged | Gate | Unmet criteria | Open blockers | Next action |
#
# init, from a git repository's top level (the one verb that runs without .milestones/),
# copies each file under templates/ next to this script to its target only when the target
# is absent, printing "wrote <path>" or "kept <path>":
#   templates/config             -> .milestones/config (GATE left empty, so gating refuses until set)
#   templates/standing-rules.md  -> .milestones/standing-rules.md
#   templates/STATUS.md          -> .milestones/STATUS.md
#   templates/phases/<phase>.md  -> .milestones/phases/<phase>.md (plan, implement, review)
#   templates/ce-config.yaml     -> .compound-engineering/config.yaml
#   templates/pack-README.md     -> compound-packs/milestones/README.md
# and appends each line of templates/gitignore-lines missing from .gitignore. It ends with
# what the owner still fills in.
#
# <repo>/.milestones/config      shell assignments, all optional:
#   MILESTONES_FILE=docs/spec/11-milestones.md   file whose "## Milestone N" sections are the briefs
#   REPORT_DIR=docs/reports                      the agent writes milestone-N.md here
#   GATE="just check"                            the gate as one step (kind static, named gate); this
#                                                or GATE_STEPS is required to gate (no default)
#   GATE_STEPS=("integration|pg|just test-pg|sandbox-only" "replay|api|just test-replay" "static|lint|just lint")
#                                                the gate as labeled steps, in order, instead of GATE:
#                                                kind|name|command[|sandbox-only]. kind: integration (real
#                                                services or stores), replay (recorded external calls) or
#                                                static (lint, types, drift). A sandbox-only step is recorded
#                                                "not run: sandbox-only" on the host, never as a pass. The
#                                                command may hold "|"; a trailing "|sandbox-only" is the flag
#   GATE_SETUP="just replay"                     step `setup` (kind static), first, to rebuild derived state
#                                                from committed recordings in the worktree before the gate
#                                                reads it (steps share the worktree, not a shell or /tmp)
#   GATE_ENV="sha256sum data/catalog.db | cut -c1-12"   a probe; its first stdout line goes
#                                                into the gate's evidence line as env="...",
#                                                or "refused: secret-shaped" (or too long, or
#                                                unprintable) in its place: the line reaches
#                                                chain.log and STATUS.md, so it is never raw.
#                                                A step command is recorded in evidence.json with
#                                                every secret-shaped substring redacted
#   GATE_ENV_PROBE="node -v | sed s/^/node=/; pnpm -v | sed s/^/pnpm=/"
#                                                a second probe, run immediately before every gate
#                                                step that runs (not once per run: a toolchain that
#                                                moves between step 1 and step 5 has to be visible).
#                                                It prints `name=value` lines -- toolchain versions,
#                                                a lockfile or fixture digest, an image tag -- and
#                                                each step's evidence record carries them. Only
#                                                identifier-shaped names and short, single-line,
#                                                non-secret values are recorded; anything else is
#                                                recorded as "refused: ..." and never as the value.
#                                                Never print a credential from it: a bundle is
#                                                written to be read and shared
#   SANDBOX_GATE_STEPS="lint replay"             the steps the gate after a milestone's turn runs
#   SANDBOX_GATE_STEPS_13="lint replay browser"  the same, for one milestone: the cheap loop has to
#                                                cover what that milestone can break
#                                                (names, space or comma separated; unset means every
#                                                step). --gate always runs every step. Unselected
#                                                steps are recorded "not run: not selected", and a
#                                                bundle with a not-run step never delivers
#   REGENERATE_ON_CONFLICT="contract/openapi.json web/api/generated/"
#   REGENERATE_COMMAND="just contract-dump && just client-gen"
#                                                generated paths a merge conflict may be resolved in
#                                                mechanically, and the command that rebuilds them
#                                                (see integrate step 3). Every repository path the
#                                                command names is a gate-config path
#   DEPLOY_MILESTONES="7"                        numbers that need --deploy
#   MAX_FAILED_GATES=3 MAX_FINISHING_TURNS=3 MAX_HOURS=24   attempt budgets per milestone, _N overrides
#                                                (MAX_FAILED_GATES_7=5); see "attempt budgets" below
#   TIMEOUT=12h                                  per-phase wall clock (12h, 90m, 3600), and a --continue turn's
#   TIMEOUT_IMPLEMENT=8h                         one phase's (TIMEOUT_<PHASE>_N, TIMEOUT_<PHASE>, TIMEOUT_N, TIMEOUT);
#                                                a unit's RuntimeMaxSec is its phases' timeouts, GATE_TIMEOUT and 300
#   MEMORY=8g CPUS=6                             container resources for every milestone
#   MEMORY_6=12g CPUS_6=8                        overrides for one milestone; unset keys fall back
#   MODEL=opus EFFORT=high                         the model and effort the agent runs at (claude --model/--effort)
#   MODEL_7=opus EFFORT_7=max                      per-milestone overrides; a launch refuses when no MODEL key resolves (the account default cannot be checked)
#   MODEL_PLAN MODEL_IMPLEMENT MODEL_REVIEW        one phase's model (EFFORT_PLAN/_IMPLEMENT/_REVIEW its effort);
#   MODEL_REVIEW_14=opus                           _N overrides one milestone's phase. The chain is MODEL_<PHASE>_N,
#                                                MODEL_<PHASE>, MODEL_N, MODEL (EFFORT_* the same). MODEL_IMPLEMENT=sonnet
#                                                is the usual one: 86-87% of implementation cost is cache reads on the
#                                                dearest model; plan and review stay on Opus. Opus 5 is the ceiling:
#                                                launch and --continue refuse (exit 2, naming the key) any resolved
#                                                model above it (fable, mythos) or unknown. `config N` prints each
#                                                phase's model, its full id and whether grade.PRICES can price it
#                                                to MEMORY/CPUS, then to agent-sandbox's config
#   LANE_12=library                              the lane milestone 12 runs in (default main); every
#                                                agent-sandbox call is tagged lane=<lane>
#   EVALUATE_16=1 EVALUATE_TARGET_16="pnpm dev"  milestone 16 gets an independent evaluation
#   INTEGRATION_BRANCH=main                      integrate refuses on any other branch (unset: any branch)
#   SEED_PATHS="data/catalog.db .env"            gitignored paths copied into integrate's temporary worktree
#   GATE_TIMEOUT=30m                             bound on each gate run, sandbox and host: every step gets
#                                                what is left of it
#   GATE_PORT_RANGE=20000-29999                  where a host gate run's GATE_PORT_1..4 come from
#   INTEGRATE_GATE_WHERE=host                    where integrate gates: host (a temporary worktree) or
#                                                sandbox (a fresh sandbox of the merge commit, removed after)
#   TEST_WEAKENING_PATTERN / TEST_ASSERT_PATTERN / TEST_DEF_PATTERN
#                                                grep -E patterns for integrate's weakening scan:
#                                                added skip markers, removed assertions, removed
#                                                test definitions
#   TEST_GLOBS / SNAPSHOT_GLOBS                  space-separated globs of test and snapshot files
#   GATE_DEFINITION_GLOBS                        globs of the files that define what the gate runs
#                                                (justfile, Makefile, package.json, pyproject.toml, runner
#                                                configs, .github/); a change to one is a gate-config hit
#                                                (defaults and matching rules at the integrate section)
#   DRIFT_CHECKS="infra/terraform/host.tfvars:otel_endpoint .env:DB_ADDR"
#                                                host-local <file>:<key> values naming infrastructure,
#                                                probed before every launch and before integrate; a
#                                                dead endpoint, missing file or missing key refuses
#                                                (see drift_check). Empty skips
#   FIXTURE_GLOBS="tests/fixtures/**/*.json"     files integrate's secret scan reads when the merge
#                                                adds or changes them, beside milestone N's report and
#                                                JSON files in REPORT_DIR (see secret_scan). A hit is
#                                                not approvable
# <repo>/.milestones/config.local  gitignored, sourced after config: this host's values
#                                                (a PATH prefix for its toolchain, say)
# <repo>/.milestones/standing-rules.md          rules every phase's brief gets; "milestone-N" is substituted
# <repo>/.milestones/phases/<phase>.md          one phase's section: the CE steps it owns and the handoff it
#                                                commits; absent, the driver's templates/phases/<phase>.md.
#                                                REPORT_DIR, milestone-N, MILESTONE_NUMBER, PLAN_PATH and
#                                                IMPLEMENT_HANDOFF_PATH are substituted
# <repo>/.milestones/milestone-N.md             optional extra paragraph for milestone N
# <repo>/.milestones/notes-N.md                 optional supervisor notes, appended if present and --note is not given;
#                                                an opening header (requires / written_against / touches, see
#                                                brief_check) is read at launch and left out of the brief
#
# Files under <repo>/logs/milestones/: chain.log (every decision), unit-<unit>.out (the
# unit's stdout+stderr), milestone-N-<phase>.prompt and milestone-N-<phase>.log per phase,
# milestone-N.gate.log (the agent-sandbox result JSON, or the admission refusal), create-N-<stamp>.log (a new sandbox),
# continue-<stamp>.log (a --continue turn's result JSON). An exit 3 is an admission refusal
# only when its JSON is the admission payload; otherwise it is the command's own exit.
#
# Every gate run runs each step as its own invocation (a `bash -c` child on the host, an
# `agent-sandbox enter` per step in a sandbox) and takes the step's exit code from that
# invocation, stopping at the first failure; later steps are recorded "not run: censored" (or
# "not run: deadline spent" when the deadline, not a failure, stopped the run). A run gets
# a fresh TMPDIR and, on the host, GATE_PORT_1..4 registered in logs/milestones/ports.registry
# until it ends (in a sandbox the container's own namespace isolates them). Before any step
# the host reads the gated commit's tree, a definition hash (the step list, GATE_SETUP,
# GATE_ENV, config, config.local, this driver, MAX_* budget keys) and the dirt: tracked
# changes and untracked files git does not ignore, SEED_PATHS excluded, plus a sandbox's
# seed_kept paths. The bundle, always on the host, is
#   logs/milestones/evidence/<milestone>-<where>-<stamp>/
#     evidence.json  dirty.patch  untracked.txt  steps/<i>-<name>.log  steps/env.log
# evidence.json is written after the last step (each step's log_sha256 in it), and its sha256 is
# logged as the seal. Its
# produced_by names the verb that made it (gate, integrate, check, mutate); only an
# integrate bundle is ever delivery evidence.
# Each step's status says what happened to it, set where that is known rather than inferred from a
# duration afterwards: pass, fail, "fail: deadline spent" (killed mid-run by GATE_TIMEOUT),
# "not run: censored" (an earlier step failed), "not run: deadline spent" (the deadline was
# already gone), "not run: not selected", "not run: sandbox-only", "not admitted".
# At the seal, one row per step is appended to .milestones/gate-steps.jsonl, the second host-owned
# ledger, under the lock and the seq rule grade.py's append_ledger uses; a run that could not start
# leaves one bundle-level row there naming the reason and no step rows. `backfill` writes the same
# rows for the bundles already on disk, marked source=backfill.
# Each run appends to its gate log and chain.log:
#   gate pass|FAIL exit=N milestone=N sha=<12> tree=<12> def=<12> dirty=yes|no
#     where=sandbox|host-integrate|sandbox-integration|local|host-mutate|sandbox-mutate setup=yes|none
#     steps=integration:<passed>/<n> replay:<passed>/<n> static:<passed>/<n> skipped:sandbox-only:<k>
#     env="..." evidence=<bundle> at=<iso>                                  (one line)
# and to chain.log only:
#   seal <sha256 of evidence.json> <bundle>
# The agent's transcript is the sandbox's own runs/<id>/stdout.log, which `status` scans.
#
# A failed gate stops the unit and leaves the sandbox for inspection. Nothing is merged
# or pushed: the work stays on the sandbox branch, and push is denied inside the container.
#
# integrate <id> [N] [--evidence <bundle>], run from the host checkout on the integration branch. N is
# the sandbox record's milestone tag, else the positional number; the two must agree. In order:
#   0. the attempt budgets of N (budget_guard; see "attempt budgets" below), then the DRIFT_CHECKS
#      probe (drift_check): a dead endpoint refuses before anything merges;
#   1. refuse on tracked changes outside METADATA_ALLOWLIST (STATUS.md, events.jsonl,
#      gate-steps.jsonl, grades.jsonl,
#      acceptance/, approvals/, mutations/ under .milestones/), a detached HEAD, a branch other than INTEGRATION_BRANCH,
#      no agent-sandbox/<id> branch, no upstream, a branch behind its upstream, or a branch
#      ahead of its upstream with a commit that is not (a) reachable from agent-sandbox/<id>,
#      (b) an earlier merge of that branch or a descendant of one, or (c) a non-merge commit
#      changing only .milestones/ (the supervisor's STATUS.md cells, evaluation-N.md);
#   2. refuse when the sandbox's own range (merge-base with the upstream..agent-sandbox/<id>)
#      touches anything under .milestones/ (supervisor files come only from host commits),
#      adds or changes a path `git check-ignore` reports ignored in the host checkout (a
#      merge would overwrite it), or does not add or change a non-empty REPORT_DIR/milestone-N.md;
#   3. merge --no-ff --no-overwrite-ignore agent-sandbox/<id> (skipped when already merged;
#      a conflict aborts). With --evidence the merge must already exist: a merge made now is a
#      commit no bundle gated, so it refuses before merging. A conflict whose every path matches
#      REGENERATE_ON_CONFLICT, with REGENERATE_COMMAND set, is regenerated instead of refused: the
#      integration branch's side is taken for those paths, the resolved merge is built as a commit
#      object, the weakening and gate-config scan of step 4 runs over it (the candidate checks of
#      step 2 have already run), then REGENERATE_COMMAND runs under GATE_TIMEOUT with stdin closed
#      in a temporary detached worktree of that commit, seeded with SEED_PATHS and with its own
#      TMPDIR, never in the owner's checkout; only the REGENERATE_ON_CONFLICT paths are copied back
#      and staged, and the merge is then committed and gated like any other. That attempt's
#      integrate event carries signal=regenerated and the regenerated paths. A command that fails
#      aborts the merge as failure_class=conflict, one that could not start (exit 127) as
#      environment;
#   3b. the secret scan over @{upstream}..HEAD (secret_scan): a credential in a changed FIXTURE_GLOBS
#      file or milestone N's report or JSON files refuses, naming file and key path or line, never
#      the value. Not approvable, under either APPROVAL_MODE;
#   4. the weakening scan over @{upstream}..HEAD: every hit (skip-marker, removed-assert,
#      removed-test, deleted-test, snapshot, gate-config; see weakening_hits) needs an owner
#      approval of its kind, path and current blob in .milestones/approvals/N.md as committed at
#      HEAD. The report approves nothing. Any git error in the scan refuses (fails closed);
#   5. EVALUATE_N=1: .milestones/evaluation-N.md committed, no "owner action required" line;
#   6. the gate steps under GATE_TIMEOUT: INTEGRATE_GATE_WHERE=host in a temporary detached
#      worktree of HEAD seeded with SEED_PATHS (where=host-integrate); =sandbox in a fresh
#      `agent-sandbox run <repo> --new` tagged purpose=integration-gate, refused unless its
#      HEAD is the merge commit, removed on every exit path (where=sandbox-integration); then
#      refuse unless the bundle still matches its seal and HEAD is still the gated commit on
#      the same branch with no tracked change outside METADATA_ALLOWLIST. With --evidence
#      <bundle> no gate runs: the bundle passes delivery_check against HEAD instead, and its
#      tree, definition hash and counts stand in for the gate run's;
#   6b. acceptance (acceptance_complete): every criterion of .milestones/acceptance/N.json has
#      evidence recorded on the gated tree (or one differing from it only in METADATA_ALLOWLIST
#      paths) and definition hash with its seals intact, or a criterion-waiver approval at HEAD.
#      Otherwise it prints "refused: acceptance incomplete", the sealed bundle and the exact accept
#      and approve commands, keeps the merge local and exits 2 (run accept, then integrate again,
#      or integrate --evidence <that bundle>);
#   6c. the delivery guard (delivery_check) on the bundle and HEAD, before anything is committed:
#      a sealed bundle directly under logs/milestones/evidence/, milestone N's, produced_by=integrate
#      at host-integrate or sandbox-integration, verdict pass, dirty=false, every step passed (none
#      "not run", so a host run with a sandbox-only skip never delivers) with its sealed log; its
#      definition hash equal to the latest owner-approved gate-definition hash (any approvals file,
#      newest by the commit that added it; none refuses with the approve command) and to the hash
#      computed now; HEAD a descendant of its sha whose tree differs from it only in
#      METADATA_ALLOWLIST paths, through non-merge commits changing only such paths. Bundles from
#      --gate (produced_by=gate), check or mutate never qualify;
#   7. upsert the STATUS.md row (Lane, Sandbox, Merged = the gated sha, Gate = pass <sha> tree= def=
#      and the kind counts; an ESCALATED Next action is cleared), then one commit of STATUS.md,
#      .milestones/events.jsonl and .milestones/acceptance/N.json (those present and not ignored),
#      checked to sit on the gated sha and to change nothing else;
#   8. verify_delivery: the guard again on HEAD, a chain.log line
#        delivery milestone=N push=<sha> evidence_sha=<sha> tree=<tree> gate_hash=<64> approved_gate_hash=<64>
#          seal=<sha256 of evidence.json> bundle=<bundle> where=<where> produced_by=integrate at=<iso>
#      then the push of that exact sha under timeout GATE_TIMEOUT with stdin closed, then a push event.
# Events (grade.py, .milestones/events.jsonl), one integrate event per attempt from step 2 on: where,
# result, failure_class (report for the candidate range, the report, evaluation, acceptance and the
# delivery guard; environment for a gate that could not start, a changed checkout or a failed push;
# grade.py's rule from failed_step for a failed gate, from signal=merge-abort or scan-refusal
# otherwise), failed_step, and the bundle, seal, tree and gate_hash once a bundle exists. The pass
# event is written before the STATUS commit and committed with it; the push event after the push stays
# uncommitted until the next metadata commit.
# A refusal or failure after step 3 pushes nothing. When this run made the merge, it keeps
# the merge local and logs the pre-merge sha with the `git reset --hard` that drops it; on
# an already-merged re-run it logs `git log --oneline <upstream>..HEAD` instead, because a
# reset would also drop fix-forward commits. Exit 2 refused (acceptance incomplete, the delivery
# guard and an exhausted budget included), 1 gate or push failed. A gate that could not start (no
# ports, no worktree) writes no bundle and logs why in chain.log; the failure line reads
# "evidence: none (could not start: <why>)".
#
# audit: read-only. For each STATUS.md row whose Merged cell names a commit, one line
#   milestone=<N> merged=<cell> verdict=verified|stale|unverified|pre-evidence bundle=<bundle|-> reason="..."
# from the delivery lines in chain.log and the push events (evidence_sha): verified when a record's
# bundle still matches its seal, is eligible and its tree equals the merged commit's modulo
# METADATA_ALLOWLIST; stale when a record exists and that fails; unverified with no record;
# pre-evidence when the Gate cell says pre-evidence or backfilled. Exit 0; 2 when STATUS.md cannot be read.
#
# attempt budgets, per milestone N (budget_guard, budget_state): failed_gates (MAX_FAILED_GATES),
# finishing_turns (MAX_FINISHING_TURNS, --continue launches) and wall_hours (MAX_HOURS since N's first
# launch in chain.log). Counts are the larger of the events.jsonl and chain.log counts. At count >=
# limit a launch, --continue, --gate, integrate or mutate of N refuses with exit 2, sets STATUS.md's
# Next action to "ESCALATED: ...", left uncommitted, and appends a budget event; sandboxes and bundles
# stay. `approve N budget <name>`, accepted only while that budget is exhausted, allows one more attempt.
# A sandbox gate failure appends a finding (stage gate, "gate FAIL ...") and a --continue launch a
# stage event (finishing-turn), so both ledgers count them. Only the sandbox route appends that
# finding: an integrate-route failure is already recorded by its integrate event, and budget_state
# counts the union of the two, so a finding beside it would count the failure twice (R10).
#
# A milestone launch (not --gate or --continue) writes .milestones/acceptance/N.json when it is
# absent, as `accept N --init` does, and refuses (exit 2, nothing launched) when the record's
# criteria differ from the "Exit:" paragraph as it reads now or when no criteria extract: the record
# is the single copy of the exit criteria. The prompt carries them as "  N.c<i>: <text>" lines with
# the rule to cite the ids rather than restate them. `prompt N` makes the same check.
#
# accept N --init [--force]: the "Exit:" paragraph of milestone N's section, split at sentence
# ends and at semicolons outside (), [], {} and `code`, into .milestones/acceptance/N.json with
# ids N.c1.. and null evidence; refuses to replace the file without --force.
# accept N --criterion N.c<i> --evidence bundle:<bundle>#<step>:<test ids>: the bundle must be
# sealed, milestone N's, produced_by=integrate (host-integrate or sandbox-integration), dirty=false,
# the step passed, its log matching its sealed sha256 and naming every test id as a whole token.
# --evidence mutation:<line of .milestones/mutations/N.jsonl, 1-based, or its patched_seal>: verdict
# caught, citing the criterion (id, index, "<id or index>: ..." or text), both seals intact. A record
# whose criterion_kind is appendix is refused: it proves an appendix contract, never an exit criterion.
# --context evaluator:<text> appends reviewer-grade context, never evidence. Exit 2 on a refusal.
#
# approve N <kind> <item...> [--sandbox ID | --ref REF]: refused unless stdin is a terminal; the
# owner types "approve N <kind>" exactly. Kinds: criterion-waiver <N.c<i>...>; weakening <hit kind>
# <path...>; gate-config <path...>; gate-definition (the current definition hash; the newest such
# approval in any approvals file is the one delivery accepts); budget <failed_gates|finishing_turns|
# wall_hours...> (refused unless that budget of N is exhausted now).
# Blob ids come from --ref, else the unmerged sandbox branch (--sandbox, else the STATUS.md cell),
# else HEAD. One line per item is appended to .milestones/approvals/N.md in the format at
# APPROVAL_LINE_RE, and that file alone is committed; it refuses while the file has uncommitted
# edits. Readers use the committed file and ignore any line not in that exact format.
# A budget entry may carry comparison=<verdict> (APPROVE_COMPARISON), the comparison answer
# consulted before it; `approve --as supervisor` refuses a budget entry whose only support is that
# field, with no --reason of its own (R26). budget_guard's self-grant always gives one.
#
# The comparison, consulted: at a --gate or integrate gate that follows a failed gate of N, and
# before a budget extension, the driver runs `uv run grade.py compare N` and records the answer
# (a retry event, or comparison= on the budget event). It refuses nothing on it: acting on the
# advice is the supervisor's. spend N is read-only and prints the counts budget_guard acts on.
#
# mutate N <patch> [--ref REF] [--steps name,name] [--where host|sandbox] [--sandbox ID], from the
# host checkout. --where overrides INTEGRATE_GATE_WHERE for this run only, so an inconclusive verdict
# is re-run on the other route without a config edit invalidating the gate-definition approval.
# The sandbox is the Sandbox cell of milestone N's STATUS.md row, else --sandbox. In order:
#   1. integrate's candidate checks on agent-sandbox/<id>: its range touches no .milestones/
#      path and no path ignored in the host checkout, and every weakening or gate-config hit
#      is approved in .milestones/approvals/N.md (unapproved_hits, as integrate);
#   2. the patch carries a "# criterion: <exit criterion text or index>" line before its
#      first diff, or "# criterion: appendix <path> §<section>" for a contract only the appendices
#      state (the file and a heading holding that section must exist in the target tree; the record
#      says criterion_kind=appendix and accept never takes it as exit-criterion evidence), and
#      changes no GATE_DEFINITION_GLOBS file, no .milestones/ path, no path outside the repository
#      and no file a step, GATE_SETUP, GATE_ENV or REGENERATE_COMMAND names;
#   3. the target: a temporary merge of agent-sandbox/<id> into the integration branch head
#      (INTEGRATION_BRANCH, else the checked-out branch), or into --ref, built in a temporary
#      worktree; the patch must `git apply --check` there and is committed on top. Both
#      commits are held by refs under refs/run-milestones/mutate/ until the run ends;
#   4. the baseline: the selected steps (all, or --steps; setup always runs) on the target,
#      where INTEGRATE_GATE_WHERE says (host-mutate: a temporary worktree; sandbox-mutate: a
#      fresh sandbox of the commit, removed after). It must pass;
#   5. the patched commit, same steps, every step run even after a failure;
#   6. the verdict from the patched bundle: caught (an integration or replay step failed,
#      exit 0), inconclusive (none failed, and one of them was not run, sandbox-only on the
#      host, exit 3), caught-static (only a static step failed, exit 1), missed (exit 1);
#   7. one line appended to .milestones/mutations/N.jsonl: patch, criterion, criterion_kind, verdict,
#      failing_step, steps, where, sha and tree (the baseline's), patched_sha, both bundles
#      and seals, definition_hash, at; then grade.py events: control-proof for every
#      verdict, and a finding (stage mutate, executable) when caught.
# Worktrees, refs, sandboxes and ports are removed on every exit path. A refusal, a patch
# that does not apply, a failing baseline or any other error exits 2 and writes no record.
# The phases (U4, U5). A milestone launch runs plan, implement and review in one unit, each its own
# `agent-sandbox enter` under its own --session-id, model and effort (MODEL_<PHASE>, EFFORT_<PHASE>),
# then the gate once. A phase is done by its artifact, never its exit: it commits
# REPORT_DIR/milestone-N-<phase>-handoff.json last, and the driver reads the sandbox branch after it:
#   plan       plan_path (a committed file) and doc_review_commit (a commit on the branch) or no_corrections: true
#   implement  a commit after the plan handoff that changes something, a clean tree, units_done, simplify
#   review     REPORT_DIR/milestone-N.md, milestone-N-residuals.json {schema, milestone, residuals: [{id, paths, ...}]},
#              milestone-N-acceptance.json when the brief lists criterion ids, milestone-N-review/<lens>.json
#              {lens, findings: [...]} for correctness, security and adversarial, and learnings or no_learnings_reason
# and nothing committed after the handoff. A phase that is not done writes `phase <name> ... result=incomplete`
# (a refused admission `not-admitted`), stops the unit before any later phase and the gate, and prints
#   run-milestones.sh N --sandbox ID --from-phase <name>
# which resumes that phase's session by id (`claude --resume`) on its model, then runs the rest and the
# gate. It is a continue launch for the budgets: `=== launch continue N ... === phase=<name>`. status labels
# such a run phase-incomplete:<name> (auth-expired when its segment holds a 401), and resume prints, and
# --auto-recover issues for a 401, that command. A bare --continue resumes the newest phase session by id.
set -euo pipefail

SELF="$(readlink -f "${BASH_SOURCE[0]}")"
REPO="$(pwd -P)"

do_init() {
  # Everything the supervisor needs to run a first milestone, never overwriting a file.
  local tpl top src dst line
  tpl="$(dirname "$SELF")/templates"
  (( $# == 0 )) || { echo "init takes no arguments: run-milestones.sh init" >&2; exit 2; }
  [[ -d "$tpl" ]] || { echo "init: no templates/ next to $SELF" >&2; exit 2; }
  top="$(git rev-parse --show-toplevel 2>/dev/null)" || top=""
  [[ -n "$top" && "$(cd "$top" && pwd -P)" == "$REPO" ]] \
    || { echo "init: $REPO is not the top level of a git repository; run init from the repository's top level" >&2; exit 2; }
  for line in config:.milestones/config standing-rules.md:.milestones/standing-rules.md STATUS.md:.milestones/STATUS.md \
              phases/plan.md:.milestones/phases/plan.md phases/implement.md:.milestones/phases/implement.md \
              phases/review.md:.milestones/phases/review.md \
              ce-config.yaml:.compound-engineering/config.yaml pack-README.md:compound-packs/milestones/README.md; do
    src="$tpl/${line%%:*}"; dst="${line#*:}"
    if [[ -e "$REPO/$dst" ]]; then echo "kept $dst"; continue; fi
    mkdir -p "$(dirname "$REPO/$dst")"
    cp "$src" "$REPO/$dst"
    echo "wrote $dst"
  done
  local gi="$REPO/.gitignore" added=0
  if [[ -s "$gi" && -n "$(tail -c 1 "$gi")" ]]; then echo >> "$gi"; fi   # a last line without a newline stays whole
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    grep -qxF -- "$line" "$gi" 2>/dev/null && continue
    echo "$line" >> "$gi"; added=1
  done < "$tpl/gitignore-lines"
  if (( added )); then echo "wrote .gitignore lines"; else echo "kept .gitignore"; fi
  # The pre-commit hook refuses a commit while a gate is running, which is otherwise a rule the
  # supervisor has to remember: a gate checks at the end that HEAD and the tracked tree are what it
  # gated, so a commit landing mid-run spends the whole gate after it has already passed. An
  # existing hook is left alone -- a project's own hook is not this driver's to replace.
  local hookdir hook
  hookdir="$(git -C "$REPO" rev-parse --git-path hooks 2> /dev/null)" || hookdir=""
  if [[ -n "$hookdir" ]]; then
    [[ "$hookdir" = /* ]] || hookdir="$REPO/$hookdir"
    mkdir -p "$hookdir"
    hook="$hookdir/pre-commit"
    if [[ -e "$hook" ]]; then
      echo "kept the existing pre-commit hook (this skill's is templates/pre-commit)"
    else
      cp "$tpl/pre-commit" "$hook" && chmod +x "$hook" && echo "wrote $(realpath --relative-to="$REPO" "$hook" 2> /dev/null || echo "$hook")"
    fi
  fi
  cat <<'EOF'

Still to fill in before the first launch:
  .milestones/config   MILESTONES_FILE: the path of the file whose "## Milestone N" sections are the briefs
  .milestones/config   GATE: the project's full check; empty, every launch, --gate and integrate refuse
  .milestones/config   SEED_PATHS: the gitignored inputs the gate needs (env file, seeded data), if any
  .milestones/standing-rules.md   the project facts no learning holds yet
  compound-packs/milestones/      one rule file per invariant (see its README)
Then: run-milestones.sh config 1, and run-milestones.sh prompt 1 to read the assembled prompt.
EOF
}
if [[ "${1-}" == init ]]; then shift; do_init "$@"; exit 0; fi

[[ -d "$REPO/.milestones" ]] || { echo "no .milestones/ in $REPO; run from the project root" >&2; exit 2; }
PROJECT="$(basename "$REPO")"
MILESTONES_FILE="docs/spec/11-milestones.md"; REPORT_DIR="docs/reports"   # defaults; .milestones/config overrides
GATE=""; GATE_SETUP=""; GATE_ENV=""; GATE_ENV_PROBE=""; DEPLOY_MILESTONES=""; TIMEOUT="12h"
GATE_TIMEOUT="30m"; GATE_STEPS=(); GATE_PORT_RANGE="20000-29999"; INTEGRATE_GATE_WHERE="host"
SANDBOX_GATE_STEPS=""; REGENERATE_ON_CONFLICT=""; REGENERATE_COMMAND=""
DRIFT_CHECKS=""; FIXTURE_GLOBS=""   # the host-config probe before launch and integrate; integrate's secret scan
# Who approves a weakening, a gate-config or gate-definition change, or a budget extension.
# supervisor (the default): the supervisor records the approval itself and the run continues
# unattended; every entry says by=supervisor with its reason, so the ledger shows what was
# self-approved. owner: the run stops and the owner types the confirmation at a terminal.
# A criterion waiver is the owner's in both modes: acceptance still needs evidence.
APPROVAL_MODE="supervisor"
# shellcheck disable=SC2034  # read through resolve_override and hashed through compgen -v MAX_
MAX_FAILED_GATES=3 MAX_FINISHING_TURNS=3 MAX_HOURS=24   # attempt budgets (see budget_state); _N overrides
# How many times the supervisor may extend one exhausted budget of one milestone by itself under
# APPROVAL_MODE=supervisor. Past this the milestone stops and waits for the owner, whatever the
# mode: an unattended run that always granted itself one more attempt would turn every budget into
# a slower loop, and exhaustion would never mean anything. _N overrides.
MAX_SELF_EXTENSIONS=2
die() { echo "$*" >&2; exit 2; }
# shellcheck disable=SC1091
[[ -f "$REPO/.milestones/config" ]] && source "$REPO/.milestones/config"
# A host's own values (its toolchain's PATH) stay out of the committed config.
# shellcheck disable=SC1091
[[ -f "$REPO/.milestones/config.local" ]] && source "$REPO/.milestones/config.local"
[[ "$APPROVAL_MODE" == supervisor || "$APPROVAL_MODE" == owner ]] \
  || die "APPROVAL_MODE is '$APPROVAL_MODE'; it is supervisor (the supervisor approves, unattended) or owner (the owner types each approval at a terminal)"
LOGS="$REPO/logs/milestones"; mkdir -p "$LOGS"
CHAIN="$LOGS/chain.log"

# ---------------------------------------------------------------- helpers
log() { echo "$*" | tee -a "$CHAIN"; }

to_seconds() {
  # 12h, 90m, 45s or a bare number of seconds.
  local v="$1"
  case "$v" in
    *h) [[ "${v%h}" =~ ^[0-9]+$ ]] && { echo $(( ${v%h} * 3600 )); return; } ;;
    *m) [[ "${v%m}" =~ ^[0-9]+$ ]] && { echo $(( ${v%m} * 60 )); return; } ;;
    *s) [[ "${v%s}" =~ ^[0-9]+$ ]] && { echo "${v%s}"; return; } ;;
    *)  [[ "$v" =~ ^[0-9]+$ ]] && { echo "$v"; return; } ;;
  esac
  die "cannot read timeout '$v' (want 12h, 90m, 45s or seconds)"
}

have_jq() { [[ -z "${RUN_MILESTONES_NO_JQ:-}" ]] && command -v jq >/dev/null 2>&1; }

resolve_override() {
  # KEY_<n>, then KEY, then empty: the fallback every per-milestone key follows.
  local per="$1_$2"
  echo "${!per:-${!1:-}}"
}

resolve_resources() {
  # MEMORY_<n>, CPUS_<n>; then MEMORY, CPUS; then nothing (agent-sandbox's config).
  # MODEL_<n>, EFFORT_<n>; then MODEL, EFFORT; then nothing (claude's session default; model_ceiling_check refuses a launch with no model).
  # The agent's model and effort are per milestone because the stages differ in
  # what they need: a plan or a review earns a strong model, a docs or a
  # measurement milestone does not.
  local n="$1" mem cpus model effort
  mem="$(resolve_override MEMORY "$n")"; cpus="$(resolve_override CPUS "$n")"
  model="$(resolve_override MODEL "$n")"; effort="$(resolve_override EFFORT "$n")"
  RES=(); AGENT_OPTS=()
  [[ -n "$mem" ]] && RES+=(--memory "$mem")
  [[ -n "$cpus" ]] && RES+=(--cpus "$cpus")
  [[ -n "$model" ]] && AGENT_OPTS+=(--model "$model")
  [[ -n "$effort" ]] && AGENT_OPTS+=(--effort "$effort")
  return 0   # an empty last test must not fail the call under set -e
}

# ---------------------------------------------------------------- per-phase models, the Opus 5 ceiling
# A milestone runs in three phases (plan, implement, review), each on its own model and effort:
# MODEL_<PHASE>_<n>, then MODEL_<PHASE>, then MODEL_<n>, then MODEL (EFFORT_* the same way).
# Unset phase keys fall back, so a project that wants implementation on Sonnet sets only
# MODEL_IMPLEMENT=sonnet. Opus 5 is the ceiling for everything the supervisor runs: fable and
# mythos are above it, and a model this list does not know is refused as well, since nothing
# can say where it sits. Every full id here is a key in grade.PRICES, or the milestone's cost is null.
PHASES=(PLAN IMPLEMENT REVIEW)
MODEL_ALLOWED=(opus sonnet haiku
  claude-opus-5 claude-opus-4-8 claude-opus-4-7 claude-opus-4-6
  claude-sonnet-5 claude-sonnet-4-6 claude-haiku-4-5)

resolve_phase_source() {
  # resolve_phase_source KEY PHASE N: the name of the key that supplies KEY for PHASE of milestone N
  # (KEY_PHASE_N, KEY_PHASE, KEY_N, KEY), or nothing when none is set.
  local key="$1" ph="${2^^}" n="$3" k
  for k in "${key}_${ph}_$n" "${key}_$ph" "${key}_$n" "$key"; do
    [[ -n "${!k:-}" ]] && { echo "$k"; return 0; }
  done
  return 0
}

resolve_phase_key() {
  # resolve_phase_key KEY PHASE N: the value that key chain gives, or nothing.
  local src; src="$(resolve_phase_source "$1" "$2" "$3")"
  [[ -n "$src" ]] && echo "${!src}"
  return 0
}
resolve_phase_model() { resolve_phase_key MODEL "$1" "$2"; }
resolve_phase_effort() { resolve_phase_key EFFORT "$1" "$2"; }

resolve_phase_opts() {
  # PHASE_OPTS: the --model/--effort arguments one phase of milestone N runs with.
  local model effort
  model="$(resolve_phase_model "$1" "$2")"; effort="$(resolve_phase_effort "$1" "$2")"
  PHASE_OPTS=()
  [[ -n "$model" ]] && PHASE_OPTS+=(--model "$model")
  [[ -n "$effort" ]] && PHASE_OPTS+=(--effort "$effort")
  return 0
}

model_full_id() {
  # The full model id an alias resolves to; a full id (with a [1m] or date suffix dropped) as it is.
  local m="${1%\[*\]}"
  case "$m" in
    opus) echo claude-opus-5 ;;
    sonnet) echo claude-sonnet-5 ;;
    haiku) echo claude-haiku-4-5 ;;
    *) [[ "$m" =~ ^(.*)-[0-9]{8}$ ]] && m="${BASH_REMATCH[1]}"; echo "$m" ;;
  esac
}

# ---------------------------------------------------------------- session ids and phase lines (U3)
# Every claude process the driver starts runs under a session id the driver assigns (KTD3), so its
# transcript, <session-id>.jsonl in the sandbox's agent home, can be told apart from any other and
# its cost attributed. A phase boundary writes one chain.log line (KTD7):
#   phase <plan|implement|review|single> milestone=<n> sandbox=<id> session=<uuid> model=<full id or empty> result=<started|done|incomplete|not-admitted> at=<ISO>
# It is not a launch line and never starts with "===": budget_state's launch_re/cont_re and
# grade.py's RE_LAUNCH/RE_TURN/RE_CONTINUE count attempts, and a phase is not one. grade.py reads it
# back as RE_PHASE to map each session to its phase. "single" is today's one process per milestone.
new_session_id() {
  local id=""
  if command -v uuidgen > /dev/null 2>&1; then id="$(uuidgen -r 2> /dev/null || uuidgen)"; fi
  [[ -n "$id" ]] || id="$(cat /proc/sys/kernel/random/uuid 2> /dev/null || true)"
  [[ -n "$id" ]] || id="$(python3 -c 'import uuid; print(uuid.uuid4())')"
  echo "${id,,}"
}

phase_line() {
  # phase_line <phase> <n> <sandbox> <session> <model> <result>
  local ph="$1" n="$2" sb="$3" sid="$4" model="$5" result="$6"
  case "$ph" in plan|implement|review|single) ;; *) die "phase_line: no phase '$ph'" ;; esac
  case "$result" in started|done|incomplete|not-admitted) ;; *) die "phase_line: no result '$result'" ;; esac
  log "phase $ph milestone=$n sandbox=$sb session=$sid model=$model result=$result at=$(date -Is)"
}

opts_model_id() {
  # The full model id the --model among the given claude arguments names, or nothing.
  local m="" i args=("$@")
  for ((i = 0; i < ${#args[@]}; i++)); do [[ "${args[i]}" == --model ]] && m="${args[i + 1]:-}"; done
  [[ -n "$m" ]] && model_full_id "$m"
  return 0
}

model_allowed() {
  # True for a model at or under the Opus 5 ceiling. An empty value is not: claude would run on the
  # account default, which may be above the ceiling and which nothing here can read.
  local m="${1%\[*\]}" a
  [[ -z "$1" ]] && return 1
  [[ "$m" =~ ^(claude-.*)-[0-9]{8}$ ]] && m="${BASH_REMATCH[1]}"
  for a in "${MODEL_ALLOWED[@]}"; do [[ "$m" == "$a" ]] && return 0; done
  return 1
}

model_ceiling_violations() {
  # "KEY=value" for every resolved model of milestone N that is off the allowlist: the base
  # MODEL chain (what today's single turn runs) and each phase's chain, each key named once.
  # A chain that resolves nothing is "MODEL=<unset>" (base) or "MODEL_<PHASE>=<unset>": claude
  # would run on the account default, which cannot be checked against the ceiling.
  local n="$1" base="MODEL_$1" src ph seen=" " out=() srcs=()
  if [[ -n "${!base:-}" ]]; then srcs+=("$base"); elif [[ -n "${MODEL:-}" ]]; then srcs+=(MODEL); else out+=("MODEL=<unset>"); fi
  for ph in "${PHASES[@]}"; do
    src="$(resolve_phase_source MODEL "$ph" "$n")"
    if [[ -n "$src" ]]; then srcs+=("$src"); else out+=("MODEL_$ph=<unset>"); fi
  done
  for src in "${srcs[@]}"; do
    [[ "$seen" == *" $src "* ]] && continue
    seen+="$src "
    model_allowed "${!src}" || out+=("$src=${!src}")
  done
  (( ${#out[@]} )) && printf '%s\n' "${out[@]}"
  return 0
}

model_ceiling_check() {
  # Refuse (exit 2) a launch, a --continue or a phase-scoped launch of milestone N when any
  # resolved model is above Opus 5, unknown, or unset (the account default cannot be checked).
  # Runs on the host before a unit is started. The gate-only unit runs no model and is not checked.
  local n="$1" bad
  bad="$(model_ceiling_violations "$n" | paste -sd, - | sed 's/,/, /g')"
  [[ -z "$bad" ]] && return 0
  if [[ "$bad" == *"=<unset>"* ]]; then
    log "refused: milestone $n resolves no model for: $bad. An unset model runs claude on the account default, which cannot be checked against the Opus 5 ceiling: set MODEL (or MODEL_<PHASE>) explicitly in .milestones/config. Allowed: ${MODEL_ALLOWED[*]}"
  else
    log "refused: milestone $n resolves a model above the Opus 5 ceiling or one this driver does not know: $bad. Allowed: ${MODEL_ALLOWED[*]}. Fix the key in .milestones/config"
  fi
  exit 2
}

unit_model_check() {
  # unit_model_check <n> <what> <claude arguments...>: inside the unit, refuse (exit 2) a claude
  # launch whose --model is unset or off the allowlist, as model_ceiling_check does on the host.
  local n="$1" what="$2" m; shift 2
  m="$(opts_model_id "$@")"
  model_allowed "$m" && return 0
  if [[ -z "$m" ]]; then
    log "refused: milestone $n's $what resolves no model. An unset model runs claude on the account default, which cannot be checked against the Opus 5 ceiling: pass --model, or set MODEL (or MODEL_<PHASE>) explicitly in .milestones/config. Allowed: ${MODEL_ALLOWED[*]}"
  else
    log "refused: milestone $n's $what runs $m, above the Opus 5 ceiling or a model this driver does not know. Allowed: ${MODEL_ALLOWED[*]}. Fix --model, or the MODEL key (MODEL_<n>, MODEL_<PHASE>) in .milestones/config"
  fi
  exit 2
}

json_from() {
  # The JSON object agent-sandbox printed to stdout, from a log that may hold other
  # lines before it (admission's effective-numbers lines, image notices).
  sed -n '/^{/,$p' "$1"
}

refusal_reasons() {
  # "message; reason; reason. remedy" from an exit-3 admission payload in a log file.
  local out
  if have_jq; then
    out="$(json_from "$1" | jq -r '([.message // empty] + (.reasons // []) | join("; ")) + (if .remedy then ". " + (.remedy|tostring) else "" end)' 2>/dev/null || true)"
  else
    out="$(json_from "$1" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
s = "; ".join([x for x in [d.get("message")] + list(d.get("reasons") or []) if x])
if d.get("remedy"): s += ". " + str(d["remedy"])
print(s)' 2>/dev/null || true)"
  fi
  [[ -n "$out" ]] && { echo "$out"; return; }
  tail -n 5 "$1" | tr '\n' ' '
}

json_field() {
  # A string field (dotted path, e.g. logs.stdout) of a run/enter --json result in a
  # log file; empty when absent or unreadable.
  if have_jq; then
    json_from "$1" | jq -r --arg p "$2" 'getpath($p | split(".")) // empty' 2>/dev/null || true
  else
    json_from "$1" | python3 -c '
import json, sys
try:
    v = json.load(sys.stdin)
    for k in sys.argv[1].split("."): v = v.get(k) if isinstance(v, dict) else None
    print(v if v is not None else "")
except Exception: pass' "$2" 2>/dev/null || true
  fi
}

json_sandbox_id() { json_field "$1" sandbox_id; }   # empty when absent

admission_kind() {
  # "refused" or "timeout" when the log holds agent-sandbox's exit-3 admission payload,
  # whose `admission` is a string; empty otherwise. A run record's `admission` is an
  # object (the decision that admitted it), and a command of its own may exit 3.
  if have_jq; then
    json_from "$1" | jq -r '.admission | strings' 2>/dev/null || true
  else
    json_from "$1" | python3 -c '
import json, sys
try:
    v = json.load(sys.stdin).get("admission")
    if isinstance(v, str): print(v)
except Exception: pass' 2>/dev/null || true
  fi
}

resolve_lane() {
  # LANE_<n>, then main. The value becomes an agent-sandbox tag, so keep it a plain word.
  local v="LANE_$1" lane
  lane="${!v:-main}"
  [[ "$lane" =~ ^[A-Za-z0-9_.-]+$ ]] || die "LANE_$1='$lane': a lane is letters, digits, _ . or -"
  echo "$lane"
}

require_gate() {
  # No default gate: a language-specific guess would pass or fail for the wrong reason.
  [[ -n "$GATE" || ${#GATE_STEPS[@]} -gt 0 ]] || die "no GATE in $REPO/.milestones/config: set GATE to the project's check command, or GATE_STEPS to its labeled steps (and GATE_SETUP if derived state must be rebuilt first)"
  load_gate_steps
}

# ---------------------------------------------------------------- gate runner
# The effective step list, parallel arrays: kind, name, command, "sandbox-only" or empty.
ST_KIND=(); ST_NAME=(); ST_CMD=(); ST_ONLY=()

add_gate_step() {
  local kind="$1" name="$2" cmd="$3" only="$4" seen
  [[ "$kind" == integration || "$kind" == replay || "$kind" == static ]] \
    || die "gate step '$name': kind '$kind' is not integration, replay or static"
  [[ "$name" =~ ^[A-Za-z0-9_.-]+$ ]] || die "gate step name '$name': letters, digits, _ . or -"
  [[ "$cmd" =~ [^[:space:]] ]] || die "gate step '$name' has no command"
  for seen in "${ST_NAME[@]}"; do
    [[ "$seen" != "$name" ]] || die "gate step name '$name' appears twice (GATE_SETUP is the step named setup)"
  done
  ST_KIND+=("$kind"); ST_NAME+=("$name"); ST_CMD+=("$cmd"); ST_ONLY+=("$only")
}

load_gate_steps() {
  # GATE_SETUP as step `setup`, then GATE_STEPS, or GATE as one static step named `gate`.
  local e kind rest name cmd only
  ST_KIND=(); ST_NAME=(); ST_CMD=(); ST_ONLY=()
  [[ -z "$GATE" || ${#GATE_STEPS[@]} -eq 0 ]] || die "set GATE or GATE_STEPS in .milestones/config, not both"
  [[ -z "$GATE_SETUP" ]] || add_gate_step static setup "$GATE_SETUP" ""
  if (( ${#GATE_STEPS[@]} )); then
    for e in "${GATE_STEPS[@]}"; do
      [[ "$e" == *"|"*"|"* ]] || die "GATE_STEPS entry '$e': want kind|name|command[|sandbox-only]"
      kind="${e%%|*}"; rest="${e#*|}"; name="${rest%%|*}"; cmd="${rest#*|}"; only=""
      if [[ "$cmd" == *"|sandbox-only" ]]; then cmd="${cmd%|sandbox-only}"; only=sandbox-only; fi
      add_gate_step "$kind" "$name" "$cmd" "$only"
    done
  else
    add_gate_step static gate "$GATE" ""
  fi
}

gate_definition_hash() {
  # sha256 over what decides a run's verdict: the effective steps, GATE_SETUP, GATE_ENV,
  # .milestones/config and config.local as files, this driver, and the MAX_* budget keys.
  local k f v
  {
    printf 'steps\0'
    for k in "${!ST_NAME[@]}"; do printf '%s|%s|%s|%s\0' "${ST_KIND[k]}" "${ST_NAME[k]}" "${ST_CMD[k]}" "${ST_ONLY[k]}"; done
    printf 'setup\0%s\0env\0%s\0' "$GATE_SETUP" "$GATE_ENV"
    for f in config config.local; do
      printf '%s\0' "$f"
      if [[ -f "$REPO/.milestones/$f" ]]; then cat "$REPO/.milestones/$f"; else printf 'absent'; fi
      printf '\0'
    done
    printf 'driver\0'; cat "$SELF"; printf '\0budgets\0'
    for v in $(compgen -v MAX_ | LC_ALL=C sort); do printf '%s=%s\0' "$v" "${!v}"; done
  } | sha256sum | cut -d' ' -f1
}

gate_content_hash() {
  # gate_content_hash <dir>: sha256 over the gate's *content* -- the effective step list,
  # GATE_SETUP, GATE_ENV, GATE_ENV_PROBE, GATE_TIMEOUT, SEED_PATHS, and the bytes of every
  # in-repo file a step command names, resolved one level: the named scripts, and the justfile
  # recipes the commands invoke. One level, deliberately: chasing the whole call graph reaches
  # the whole repository, which `tree` already records. A step command is mostly a pointer
  # (scripts/e2e.sh, just gate-web), so hashing the command string alone would let the script it
  # points at change completely while the hash reported the gate unmoved.
  #
  # This is not gate_definition_hash and does not replace it: that one hashes the driver and the
  # config files whole, for provenance, so it moves on every install and every unrelated config
  # edit. This one moves only when what the steps execute moves, so two runs can be compared on
  # the gate they actually ran. Step selection is NOT in it -- it is a grouping key, and the
  # bundle records it in `selected`.
  #
  # Prints the hash, then one "R<TAB><entry>" line per resolved entry and one "U<TAB><word>" line
  # per candidate that resolves to no repo file, so the hash's own coverage is inspectable.
  local dir="$1" named
  named="$(gate_named_paths "${ST_CMD[@]}" "$GATE_ENV" "$GATE_ENV_PROBE")" || return 1
  local args=() k
  for k in "${!ST_NAME[@]}"; do args+=("${ST_KIND[k]}" "${ST_NAME[k]}" "${ST_CMD[k]}" "${ST_ONLY[k]}"); done
  python3 - "$dir" "$GATE_SETUP" "$GATE_ENV" "$GATE_ENV_PROBE" "$GATE_TIMEOUT" "${SEED_PATHS:-}" "$named" -- "${args[@]}" <<'PY'
import hashlib, os, re, sys
a = sys.argv[1:]
cut = a.index("--")
d, setup, envc, probe, timeout, seed, named = a[:7]
rest = a[cut + 1:]
steps = [tuple(rest[i:i + 4]) for i in range(0, len(rest), 4)]
MAX_FILE = 8 * 1024 * 1024
root = os.path.realpath(d)


def inside(p):
    rp = os.path.realpath(p)
    return rp == root or rp.startswith(root + os.sep)


resolved, unresolved = {}, set()
for w in [x for x in named.splitlines() if x.strip()]:
    p = os.path.join(d, w)
    if os.path.isfile(p) and inside(p):
        try:
            n = os.path.getsize(p)
            if n > MAX_FILE:
                # A seeded database or a model file: its identity is the environment probe's
                # business, not this hash's, and reading it every gate run would not be cheap.
                resolved[w] = "oversize:%d" % n
            else:
                with open(p, "rb") as f:
                    resolved[w] = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            unresolved.add(w)
    else:
        unresolved.add(w)

jf, jtext = None, ""
for cand in ("justfile", "Justfile", ".justfile", "JUSTFILE"):
    p = os.path.join(d, cand)
    if os.path.isfile(p) and inside(p):
        jf = p
        break
if jf:
    try:
        jtext = open(jf, "r", errors="replace").read()
    except OSError:
        jtext = ""
JUST = re.compile(r"\bjust\s+(?:--?\S+\s+)*([A-Za-z0-9][A-Za-z0-9_-]*)")
recipes = set()
for s in steps:
    recipes.update(JUST.findall(s[2]))
for c in (setup, envc, probe):
    recipes.update(JUST.findall(c))


def recipe_body(text, name):
    head = re.compile(r"^" + re.escape(name) + r"\s*(\([^)]*\))?\s*:")
    out, on = [], False
    for l in text.splitlines():
        if on:
            if l.strip() and not l[:1].isspace():
                break
            out.append(l)
        elif head.match(l):
            on = True
            out.append(l)
    return "\n".join(out) if on else None


for r in recipes:
    body = recipe_body(jtext, r) if jf else None
    label = "justfile:" + r
    if body is None:
        unresolved.add(label)
    else:
        resolved[label] = hashlib.sha256(body.encode()).hexdigest()

h = hashlib.sha256()


def feed(*xs):
    for x in xs:
        h.update(str(x).encode())
        h.update(b"\0")


feed("steps")
for s in steps:
    feed("|".join(s))
feed("setup", setup, "env", envc, "probe", probe, "timeout", timeout, "seed", seed, "files")
for k in sorted(resolved):
    feed(k, resolved[k])
feed("unresolved")
for k in sorted(unresolved):
    feed(k)
print(h.hexdigest())
for k in sorted(resolved):
    print("R\t" + k)
for k in sorted(unresolved):
    print("U\t" + k)
PY
}

# ---- the environment a gate run was tested with (R1, R2, R3, R3a)
# GATE_ENV_PROBE prints `name=value` lines; gate_record turns them into the facts a step's record
# carries. Only identifier-shaped names and short, single-line, non-secret values survive: a probe
# that emits a credential records a refusal sentinel, never the value, and the driver never dumps
# the ambient environment of its own accord. An evidence bundle is written to be read and shared,
# so a secret that reached one would reach every later reader of it.
gate_record() {
  # gate_record facts <file>      line 1: recorded|truncated|unavailable; then name=value lines
  # gate_record signature <file>  one line: a failing step log's short signature, or empty
  # gate_record value <file>      GATE_ENV's first stdout line, or a refusal sentinel in its place
  # grade.py owns the rule, so the driver, the comparison and spend read one definition of a
  # secret shape and a signature. A failure here prints nothing, and every caller reads nothing
  # as unavailable: the raw value is never the fallback.
  python3 "$(dirname "$SELF")/grade.py" sanitise "$@"
}

# ---- the resource envelope: what the run was given, and what it was observed to need
GATE_IMAGE=""; GATE_MEM_CFG=""; GATE_CPUS_CFG=""; GATE_MEM_PEAK=""; GATE_CPUS_PEAK=""
gate_res_flag() {
  # The value RES holds for <flag> (--memory, --cpus); empty when the driver passed none.
  local i
  for (( i = 0; i + 1 < ${#RES[@]}; i++ )); do
    [[ "${RES[i]}" != "$1" ]] || { echo "${RES[i + 1]}"; return; }
  done
}
gate_envelope_from() {
  # The image and resources of an `enter --json` sidecar, kept for the bundle's environment
  # record. The configured limit and the observed peak are separate values: a run that was given
  # 10g and a run that needed 10g are different facts, and nothing reports the peak today.
  local f="$1" v
  [[ -f "$f" ]] || return 0
  v="$(json_field "$f" image)"; [[ -z "$v" ]] || GATE_IMAGE="$v"
  v="$(json_field "$f" resources.memory)"; [[ -z "$v" ]] || GATE_MEM_CFG="$v"
  v="$(json_field "$f" resources.cpus)"; [[ -z "$v" ]] || GATE_CPUS_CFG="$v"
  v="$(json_field "$f" resources.memory_peak)"; [[ -z "$v" ]] || GATE_MEM_PEAK="$v"
  v="$(json_field "$f" resources.cpus_peak)"; [[ -z "$v" ]] || GATE_CPUS_PEAK="$v"
  return 0
}

file_size() { if [[ -f "$1" ]]; then wc -c < "$1" | tr -d ' '; else echo 0; fi; }

# ---- ports: a host gate run's GATE_PORT_1..4
PORTS=(); PORT_TOKEN=""; PORT_WHY=""
free_ports() {
  # free_ports <count> <candidate>...: the first <count> candidates nothing is bound to, by a
  # bind on every address (IPv4 and IPv6); /dev/tcp connects when python3 is absent.
  local want="$1" p free=()
  shift
  if command -v python3 > /dev/null 2>&1; then
    python3 -c '
import errno, socket, sys
want, out = int(sys.argv[1]), []
for a in sys.argv[2:]:
    busy = False
    for fam, host in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
        try:
            s = socket.socket(fam, socket.SOCK_STREAM)
        except OSError:
            continue
        try:
            if fam == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind((host, int(a)))
        except OSError as e:
            busy = e.errno in (errno.EADDRINUSE, errno.EACCES)
        finally:
            s.close()
        if busy:
            break
    if not busy:
        out.append(a)
        if len(out) == want:
            break
print(" ".join(out))' "$want" "$@"
    return
  fi
  for p in "$@"; do
    (exec 3<> "/dev/tcp/127.0.0.1/$p") 2> /dev/null && continue
    free+=("$p"); (( ${#free[@]} < want )) || break
  done
  echo "${free[*]}"
}

alloc_ports() {
  # Four ports into PORTS, under an flock on logs/milestones/ports.registry: a port is taken
  # only when no live run has it registered and nothing is bound to it, and it stays
  # registered until release_ports, because an app binds it minutes later. Registry lines:
  # "<port> <token> <pid> <at>"; a line whose pid is gone is pruned.
  local token="$1" reg="$LOGS/ports.registry" lo hi fd p tok pid at span start i got
  PORT_WHY=""
  local keep=() cands=() held=" " inrange=() busy=() pruned=0 eph why
  if [[ ! "$GATE_PORT_RANGE" =~ ^([0-9]+)-([0-9]+)$ ]]; then PORT_WHY="GATE_PORT_RANGE='$GATE_PORT_RANGE': want <low>-<high>"; log "$PORT_WHY"; return 1; fi
  lo="${BASH_REMATCH[1]}"; hi="${BASH_REMATCH[2]}"
  if (( lo < 1024 || hi > 65535 || hi - lo < 3 )); then PORT_WHY="GATE_PORT_RANGE=$GATE_PORT_RANGE: want four or more ports within 1024-65535"; log "$PORT_WHY"; return 1; fi
  exec {fd}>> "$reg.lock"
  if ! flock -w 60 "$fd"; then exec {fd}>&-; PORT_WHY="could not lock $reg within 60s"; log "$PORT_WHY"; return 1; fi
  if [[ -f "$reg" ]]; then
    while read -r p tok pid at; do
      if [[ ! "$p" =~ ^[0-9]+$ || ! "$pid" =~ ^[0-9]+$ ]] || ! kill -0 "$pid" 2> /dev/null; then pruned=$(( pruned + 1 )); continue; fi
      keep+=("$p $tok $pid $at"); held+="$p "
      (( p < lo || p > hi )) || inrange+=("$p")
    done < "$reg"
  fi
  span=$(( hi - lo + 1 )); start=$(( RANDOM % span ))
  for (( i = 0; i < span; i++ )); do
    p=$(( lo + (start + i) % span ))
    [[ "$held" == *" $p "* ]] || cands+=("$p")
  done
  got=""; (( ${#cands[@]} )) && got="$(free_ports 4 "${cands[@]}")"
  read -r -a PORTS <<< "$got"
  if (( ${#PORTS[@]} < 4 )); then
    # Say why, port by port: fewer than four were found, so every candidate was probed.
    for p in "${cands[@]}"; do [[ " $got " == *" $p "* ]] || busy+=("$p"); done
    why="no four free, unregistered ports in GATE_PORT_RANGE=$GATE_PORT_RANGE ($span ports):"
    why+=" registered to live runs in $reg: $(( ${#inrange[@]} ))${inrange[*]:+ ($(printf '%s\n' "${inrange[@]}" | sort -n | tr '\n' ' ' | sed 's/ $//'))};"
    why+=" in use on this host (a listener, a connection or TIME_WAIT): ${#busy[@]}${busy[*]:+ ($(printf '%s\n' "${busy[@]}" | sort -n | tr '\n' ' ' | sed 's/ $//'))};"
    why+=" free: ${got:-none}; dead registrations pruned: $pruned"
    eph="$(cat /proc/sys/net/ipv4/ip_local_port_range 2> /dev/null | tr -s ' \t' '-' || true)"
    if [[ "$eph" =~ ^([0-9]+)-([0-9]+)$ ]] && (( lo <= BASH_REMATCH[2] && hi >= BASH_REMATCH[1] )); then
      why+="; the range overlaps the kernel's ephemeral range $eph, where outbound connections take ports: pick one outside it"
    fi
    PORTS=(); exec {fd}>&-
    PORT_WHY="$why"; log "$why"; return 1
  fi
  at="$(date -Is)"
  { if (( ${#keep[@]} )); then printf '%s\n' "${keep[@]}"; fi
    for p in "${PORTS[@]}"; do echo "$p $token $$ $at"; done; } > "$reg.$$"
  mv -f "$reg.$$" "$reg"
  PORT_TOKEN="$token"
  exec {fd}>&-
}

release_ports() {
  [[ -n "$PORT_TOKEN" ]] || return 0
  local reg="$LOGS/ports.registry" tok="$PORT_TOKEN" fd
  PORT_TOKEN=""; PORTS=()
  exec {fd}>> "$reg.lock"
  flock -w 60 "$fd" || true
  if [[ -f "$reg" ]]; then awk -v t="$tok" '$2 != t' "$reg" > "$reg.$$" && mv -f "$reg.$$" "$reg"; fi
  exec {fd}>&-
}

# ---- cleanup on every exit path of a gate run
GATE_TMP=""; INTEGRATE_TREE=""; GATE_SANDBOX_CREATED=""; MUTATE_TMP=""; MUTATE_REFS=()
REGEN_TREE=""; REGEN_REFS=(); REGENERATED=()
on_exit() {
  release_ports
  [[ -z "$GATE_TMP" ]] || rm -rf "$GATE_TMP" 2> /dev/null || true
  GATE_TMP=""
  integrate_cleanup
  remove_gate_sandbox
  mutate_cleanup
  regenerate_cleanup
}
arm_cleanup() { trap on_exit EXIT; trap 'exit 130' INT TERM; }

REGEN_REF_PREFIX="refs/run-milestones/integrate/"
regenerate_tree_cleanup() {
  # The regeneration worktree alone. The ref holding the resolved merge stays until the run ends,
  # so that commit is reachable for as long as anything may still need it.
  [[ -n "$REGEN_TREE" ]] || return 0
  git -C "$REPO" worktree remove --force "$REGEN_TREE/tree" > /dev/null 2>&1 || true
  rm -rf "$REGEN_TREE"
  git -C "$REPO" worktree prune > /dev/null 2>&1 || true
  REGEN_TREE=""
}

regenerate_cleanup() {
  # The regeneration worktree and the throwaway ref holding its merge, on every exit path.
  local r
  regenerate_tree_cleanup
  for r in "${REGEN_REFS[@]}"; do
    [[ "$r" == "$REGEN_REF_PREFIX"?* && "$r" != *..* ]] || continue
    git -C "$REPO" update-ref -d "$r" > /dev/null 2>&1 || true
  done
  REGEN_REFS=()
}

integrate_cleanup() {
  # Remove the temporary worktree on every exit path.
  [[ -n "$INTEGRATE_TREE" ]] || return 0
  git -C "$REPO" worktree remove --force "$INTEGRATE_TREE/tree" > /dev/null 2>&1 || true
  rm -rf "$INTEGRATE_TREE"
  git -C "$REPO" worktree prune > /dev/null 2>&1 || true
  INTEGRATE_TREE=""
}

remove_gate_sandbox() {
  # agent-sandbox rm for the integration sandbox this run created, and only that one:
  # GATE_SANDBOX_CREATED is set only after the id read back from `run --new` passed the id
  # rule, and the rule is checked again here. --force: the sandbox holds no work (its HEAD
  # is the merge commit already on the host branch), only what the steps left in its tree.
  local id="$GATE_SANDBOX_CREATED" rc=0
  [[ -n "$id" ]] || return 0
  GATE_SANDBOX_CREATED=""
  if [[ ! "$id" =~ $SANDBOX_ID_RE || "$id" == *..* ]]; then log "  integration sandbox id '$id' fails the id rule; not removed"; return 0; fi
  agent-sandbox rm "$id" --force > "$LOGS/integrate-rm-$id.log" 2>&1 || rc=$?
  if (( rc )); then log "  could not remove integration sandbox $id (exit $rc, see $LOGS/integrate-rm-$id.log)"
  else log "  removed integration sandbox $id"; fi
}

# ---- identity and dirt, read on the host before any step
DIRTY_TRACKED=1; DIRTY_UNTRACKED=1
gate_dirty() {
  # gate_dirty <dir> <bundle> <sha>: dirty.patch (tracked changes and untracked files, one
  # patch that applies to <sha>) and untracked.txt. Ignored files and SEED_PATHS never enter
  # either. Returns non-zero on a git error, leaving both flags dirty.
  local dir="$1" b="$2" sha="$3" idx="$GATE_TMP/dirty.index" z="$GATE_TMP/untracked.z" p rc=0
  local ex=()
  DIRTY_TRACKED=1; DIRTY_UNTRACKED=1
  local -
  set -f
  for p in ${SEED_PATHS:-}; do
    [[ "$p" == /* || "/$p/" == */../* ]] || ex+=(":(top,exclude)${p%/}")
  done
  set +f
  : > "$b/dirty.patch"; : > "$b/untracked.txt"
  git -C "$dir" ls-files --others --exclude-standard -z -- . "${ex[@]}" > "$z" || return 1
  tr '\0' '\n' < "$z" > "$b/untracked.txt"
  GIT_INDEX_FILE="$idx" git -C "$dir" read-tree "$sha" || return 1
  if [[ -s "$z" ]]; then
    GIT_INDEX_FILE="$idx" GIT_LITERAL_PATHSPECS=1 git -C "$dir" add -N --pathspec-from-file="$z" --pathspec-file-nul || return 1
  fi
  GIT_INDEX_FILE="$idx" git -C "$dir" -c core.quotePath=false diff --binary --no-color --no-ext-diff --no-renames "$sha" -- . "${ex[@]}" > "$b/dirty.patch" || return 1
  git -C "$dir" diff --quiet --no-ext-diff "$sha" -- . "${ex[@]}" || rc=$?
  (( rc <= 1 )) || return 1
  DIRTY_TRACKED="$rc"; DIRTY_UNTRACKED=0
  [[ ! -s "$z" ]] || DIRTY_UNTRACKED=1
}

seed_kept_of() {
  # The seed_kept paths of an agent-sandbox run.json: seeded files the run changed, which
  # the sandbox kept instead of refreshing from the host. One per line.
  [[ -f "$1" ]] || return 0
  if have_jq; then jq -r '(.seed_kept // [])[] | strings' "$1" 2> /dev/null || true
  else python3 -c '
import json, sys
try:
    for p in json.load(open(sys.argv[1])).get("seed_kept") or []:
        if isinstance(p, str): print(p)
except Exception: pass' "$1" 2> /dev/null || true
  fi
}

# ---- one invocation
host_step_script() { printf 'set -o pipefail\n%s\n' "$1"; }

sandbox_step_script() {
  # Each enter is a fresh container: its own ports and /tmp, so any values work.
  # shellcheck disable=SC2016
  printf 'set -o pipefail\nexport GATE_PORT_1=20001 GATE_PORT_2=20002 GATE_PORT_3=20003 GATE_PORT_4=20004\nTMPDIR="$(mktemp -d)" && export TMPDIR\n(\n%s\n)\n__gate_rc=$?\nrm -rf "$TMPDIR"\nexit "$__gate_rc"\n' "$1"
}

SB_STDOUT=""; SB_RUNDIR=""
gate_invoke() {
  # gate_invoke host <dir> <script> <log> <seconds>
  # gate_invoke sandbox <id> <script> <log> <seconds>
  # Returns the invocation's exit code, read from the driver's own wait (host) or from that
  # invocation's own `enter` (sandbox, whose container output is sliced back into <log>
  # from the sandbox's stdout.log and stderr.log).
  local route="$1" target="$2" script="$3" out="$4" secs="$5" rc=0
  if [[ "$route" == host ]]; then
    (cd "$target" && TMPDIR="$GATE_TMP/tmp" GATE_PORT_1="${PORTS[0]}" GATE_PORT_2="${PORTS[1]}" \
      GATE_PORT_3="${PORTS[2]}" GATE_PORT_4="${PORTS[3]}" timeout "${secs}s" bash -c "$script") > "$out" 2>&1 < /dev/null || rc=$?
    return "$rc"
  fi
  local so se o0 e0 jo res="${out%.log}.enter.json"
  so="${SB_STDOUT:-${AGENT_SANDBOX_HOME:-$HOME/agent-sandbox}/runs/$target/stdout.log}"; se="$(dirname "$so")/stderr.log"
  o0="$(file_size "$so")"; e0="$(file_size "$se")"
  sandbox_call "$res" enter "$target" --timeout "${secs}s" "${RES[@]}" "${TAGS[@]}" --json -- bash -lc "$script" || rc=$?
  jo="$(json_field "$res" logs.stdout)"
  if [[ -n "$jo" ]]; then
    [[ "$jo" == "$so" ]] || { o0=0; e0=0; }
    so="$jo"; se="$(json_field "$res" logs.stderr)"; se="${se:-$(dirname "$so")/stderr.log}"
    SB_STDOUT="$jo"; SB_RUNDIR="$(json_field "$res" logs.dir)"
  fi
  { log_segment "$so" "$o0" "$(file_size "$so")"
    if (( $(file_size "$se") > e0 )); then echo "--- stderr"; log_segment "$se" "$e0" "$(file_size "$se")"; fi
  } > "$out" 2> /dev/null || true
  return "$rc"
}

write_evidence() {
  # write_evidence <file> key=value... --
  #   <kind name command flag status exit ms log env_status env_facts failure_signature>...
  # Writes evidence.json and prints the kind counts for the evidence line.
  python3 - "$@" <<'PY'
import hashlib, json, os, sys
a = sys.argv[1:]
path = a.pop(0)
cut = a.index("--")
h = dict(x.split("=", 1) for x in a[:cut])
r = a[cut + 1:]
W = 11
# A step command is recorded verbatim because its shape matters, so a credential inlined in one
# would reach the bundle: grade.py's rule redacts every secret-shaped substring first (R3a). When
# the rule cannot load, the command is withheld whole rather than recorded unfiltered.
try:
    import importlib.util
    _spec = importlib.util.spec_from_file_location("grade_for_evidence", h.get("grade", ""))
    _grade = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_grade)
    redact = _grade.redact_secrets
except Exception:
    def redact(cmd):
        return "withheld: the redaction rule in grade.py could not be loaded"
steps = []
for i in range(0, len(r), W):
    kind, name, cmd, flag, status, ex, ms, log, envst, envfacts, sig = r[i:i + W]
    lp = os.path.join(os.path.dirname(path), log) if log else ""
    # The step log's sha256 is sealed with evidence.json, so a line added to the log later shows.
    lsha = hashlib.sha256(open(lp, "rb").read()).hexdigest() if lp and os.path.isfile(lp) else None
    # The environment this step ran in, key by key. A key missing here is no evidence for that
    # key: it can neither establish that two runs agree nor that the environment moved.
    facts = {}
    for ln in envfacts.split("\n"):
        if not ln:
            continue
        kk, _, vv = ln.partition("=")
        if kk:
            facts[kk] = vv
    steps.append({"index": i // W + 1, "name": name, "kind": kind, "command": redact(cmd),
                  "sandbox_only": flag == "sandbox-only", "status": status,
                  "exit": int(ex) if ex else None, "duration_ms": int(ms) if ms else None,
                  "log": log or None, "log_sha256": lsha,
                  "environment": facts, "environment_status": envst or "unknown",
                  "failure_signature": sig or None})
named_text = "\n".join(redact(c) for c in [st["command"] for st in steps] + [h.get("env_cmd", ""), h.get("probe_cmd", "")])
counts = {}
for k in ("integration", "replay", "static"):
    mine = [s for s in steps if s["kind"] == k]
    counts[k] = {"passed": sum(s["status"] == "pass" for s in mine), "total": len(mine)}
counts["skipped_sandbox_only"] = sum(s["status"] == "not run: sandbox-only" for s in steps)
doc = {
    "schema": 1,
    "milestone": h["milestone"], "where": h["where"],
    "verdict": "pass" if h["exit"] == "0" else "fail", "exit": int(h["exit"]),
    "failed_step": h["failed_step"] or None,
    "sha": h["sha"], "tree": h["tree"], "definition_hash": h["definition_hash"],
    "gate_content_hash": h["content_hash"] or None,
    "gate_content_paths": {
        "resolved": [p for p in h["content_resolved"].split("\n") if p],
        # A word that resolved to no file is recorded only where it survives redaction of the
        # command it came from: an unresolved word can be a credential's value, split off at "=".
        "unresolved": [p for p in h["content_unresolved"].split("\n") if p and p in named_text and redact(p) == p],
    },
    "dirty": h["dirty"] == "yes", "dirty_tracked": h["dirty_tracked"] == "1",
    "dirty_untracked": h["dirty_untracked"] == "1",
    "seed_kept": [p for p in h["seed_kept"].split("\n") if p],
    "dirty_patch": "dirty.patch", "untracked": "untracked.txt",
    "sandbox": h["sandbox"] or None, "setup": h["setup"], "env": h["env"],
    # What the run was tested with, beside what was tested. The image and the resource envelope
    # are fixed for a run and sit here; the toolchain half is probed per step and sits on each
    # step, because a toolchain that moved mid-run is exactly what one probe per run cannot see.
    "environment": {
        "probe": h["env_probe"] or None,
        "image": h["image"],
        "resources": {
            "memory_configured": h["mem_configured"], "memory_peak": h["mem_peak"],
            "cpus_configured": h["cpus_configured"], "cpus_peak": h["cpus_peak"],
        },
    },
    "report": h["report"] or None, "timeout": h["timeout"],
    "ports": [int(p) for p in h["ports"].split()],
    "produced_by": h["produced_by"],
    "selected": [x for x in h["selected"].split(",") if x] or None,
    "keep_going": h["keep_going"] == "1",
    "driver": h["driver"], "started_at": h["started_at"], "finished_at": h["finished_at"],
    "counts": counts, "steps": steps,
}
with open(path, "w") as f:
    json.dump(doc, f, indent=2)
    f.write("\n")
print(" ".join("%s:%d/%d" % (k, counts[k]["passed"], counts[k]["total"]) for k in ("integration", "replay", "static"))
      + " skipped:sandbox-only:%d" % counts["skipped_sandbox_only"])
PY
}

# ---------------------------------------------------------------- the gate-step ledger
# .milestones/gate-steps.jsonl: one durable line per gate step of every sealed bundle, plus one
# bundle-level line for a gate run that could not start (R4, R5). A second ledger beside
# events.jsonl, not more lines in it: events.jsonl has a typed schema and one line per decision,
# and one row per gate step multiplies its append rate by the step count for facts that are not
# decisions. Keeping them apart keeps the decision ledger readable.
#
# No merge driver and no .gitattributes entry: integrate refuses any candidate branch whose own
# range touches .milestones/ (supervisor files come only from host commits), so a sandboxed agent
# can never contribute a line, no branch ever carries one, and two copies of this file never meet.
# Every line is written on the host, under the same lock and by the same seq rule grade.py's
# append_ledger uses, so a bash writer and a python one block against each other.
GATE_STEPS_LEDGER=".milestones/gate-steps.jsonl"

ledger_append() {
  # ledger_append <ledger path, repository-relative> <file of JSON rows, one per line>
  # Appends every row the ledger does not already hold, stamping seq, written_at and written_by
  # inside the lock. A row carrying an "id" is skipped when that id is already in the file, so
  # both the projection at seal and a re-run of the backfill are idempotent on it.
  # Returns 1 and logs when the lock, the directory or the append fails; never fails its caller.
  local rel="$1" rows="$2" ledger="$REPO/$1" lock="$LOGS/ledgers/${1##*/}.lock" fd n at rc=0
  [[ -s "$rows" ]] || return 0
  if ! mkdir -p "$(dirname "$ledger")" "$LOGS/ledgers"; then log "  could not create $LOGS/ledgers; $rel not appended"; return 1; fi
  exec {fd}>> "$lock" || { log "  could not open $lock; $rel not appended"; return 1; }
  if ! flock -w 60 "$fd"; then exec {fd}>&-; log "  could not lock $lock within 60s; $rel not appended"; return 1; fi
  # The seq rule, exactly as grade.py's next_seq states it: a line's effective seq is its own
  # "seq" when it carries an integer one, and its 1-based file position otherwise; the next seq
  # is the largest plus one, and a batch takes that many consecutive values. Read inside the
  # lock, from the file itself: no cached counter, and no counter file to fall out of step.
  if [[ -f "$ledger" ]]; then
    n="$(awk 'BEGIN { m = 0 } { s = NR
           if (match($0, /"seq"[ \t]*:[ \t]*[0-9]+/)) {
             t = substr($0, RSTART, RLENGTH); sub(/[^0-9]*/, "", t); s = t + 0 }
           if (s > m) m = s } END { print m + 1 }' "$ledger" 2> /dev/null)" || n=""
  else
    n=1
  fi
  [[ "$n" =~ ^[0-9]+$ ]] || n=1
  at="$(date -Is)"
  python3 - "$ledger" "$rows" "$n" "$at" <<'PY' || rc=$?
import json, os, sys
ledger, rows, n, at = sys.argv[1:5]
have = set()
try:
    with open(ledger, errors="replace") as fh:
        for ln in fh:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("id") is not None:
                have.add(d["id"])
except OSError:
    pass
out = []
with open(rows, errors="replace") as fh:
    for ln in fh:
        if not ln.strip():
            continue
        r = json.loads(ln)
        rid = r.get("id")
        if rid is not None and rid in have:
            continue
        if rid is not None:
            have.add(rid)
        for k in ("seq", "written_at", "written_by"):
            r.pop(k, None)
        r["seq"] = int(n) + len(out)
        # written_by is a claimed channel, not an authenticated identity: the driver states it.
        r["written_at"], r["written_by"] = at, "driver"
        out.append(r)
if out:
    with open(ledger, "a") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in out))
        fh.flush()
        os.fsync(fh.fileno())
print(len(out))
PY
  exec {fd}>&-
  (( rc == 0 )) || log "  could not append to $rel (python3)"
  return "$rc"
}

gate_step_rows() {
  # gate_step_rows <evidence.json> <bundle, repository-relative> <seal|""> <sealed|backfill>
  # One JSON row per step on stdout, without seq/written_at/written_by (ledger_append stamps
  # those). The stable identity is id = "<bundle>#<step index>#<source>": nothing else tells a
  # duplicate apart, because a backfilled row carries no seq from a live run.
  python3 - "$@" <<'PY'
import hashlib, json, os, re, sys
ej, rel, seal, source = sys.argv[1:5]
b = os.path.dirname(ej)
d = json.load(open(ej))
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Toolchains a pre-U1 bundle can be read for: the probe did not exist when it was sealed, so its
# only environment evidence is what its own sealed step logs and enter sidecars happen to say.
TOOLS = (r"node|npm|pnpm|yarn|corepack|python|ruby|golang|go|java|deno|bun|vitest|jest|"
         r"playwright|pytest|uv|cargo|rustc|docker|gradle|maven|dotnet|php|composer")
VER = re.compile(r"(?<![A-Za-z0-9_.-])(%s)[ /@_-]{0,3}v?(\d+(?:\.\d+){1,3})(?![0-9.])" % TOOLS, re.I)


def read(p):
    try:
        return open(p, "rb").read()
    except OSError:
        return None


def enter_env(step):
    """image, cpus and memory from this step's enter sidecar, else the run's env probe's."""
    out = {}
    names = []
    if step.get("log"):
        names.append(os.path.join(b, step["log"][:-4] + ".enter.json"))
    names.append(os.path.join(b, "steps", "env.enter.json"))
    for p in names:
        raw = read(p)
        if raw is None:
            continue
        try:
            j = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        res = j.get("resources") or {}
        for k, v in (("image", j.get("image")), ("cpus_configured", res.get("cpus")),
                     ("memory_configured", res.get("memory"))):
            if v is not None and k not in out:
                out[k] = str(v)
        if out:
            break
    env = d.get("environment") or {}
    res = env.get("resources") or {}
    for k, v in (("image", env.get("image")), ("cpus_configured", res.get("cpus_configured")),
                 ("memory_configured", res.get("memory_configured"))):
        if v is not None and k not in out:
            out[k] = str(v)
    return out


def log_facts(step, verified):
    """Toolchain facts read from this step's own sealed log. A log whose sha256 does not match
    the one sealed with evidence.json is not read at all: a backfill that trusted it would record
    an environment the bundle never attested."""
    if not verified or not step.get("log"):
        return {}
    raw = read(os.path.join(b, step["log"]))
    if raw is None:
        return {}
    text = ANSI.sub("", raw.decode("utf-8", "replace"))
    found = {}
    for name, ver in VER.findall(text):
        found.setdefault(name.lower(), set()).add(ver)
    return {k: ",".join(sorted(v)) for k, v in sorted(found.items())}


for s in d.get("steps") or []:
    if not isinstance(s, dict):
        continue
    i = s.get("index")
    log = s.get("log")
    verified = None
    if log:
        raw = read(os.path.join(b, log))
        verified = bool(raw is not None and s.get("log_sha256")
                        and hashlib.sha256(raw).hexdigest() == s.get("log_sha256"))
    facts, status = s.get("environment") or {}, s.get("environment_status")
    if source == "backfill" and not facts and status in (None, "", "unknown"):
        # Sealed before U1: no probe ran, so the digest is derived from what the bundle itself
        # holds, and stamped log-derived so it is never read as a probe's answer.
        env = enter_env(s)
        facts = log_facts(s, verified)
        env.update({"source": "log-derived", "status": "recorded" if facts else "unavailable",
                    "facts": facts})
    else:
        # What the run itself recorded. "none" when no probe was configured, so a view can tell
        # "this run had no probe" from "the probe answered"; neither is ever log-derived.
        env = enter_env(s)
        env.update({"source": "probe" if (facts or status not in (None, "", "unknown")) else "none",
                    "status": status or "unknown", "facts": facts})
    row = {
        "schema": 1, "kind": "gate-step",
        "id": "%s#%s#%s" % (rel, i, source), "source": source,
        # The run this step belonged to.
        "bundle": rel, "seal": seal or None, "milestone": str(d.get("milestone")),
        "where": d.get("where"), "produced_by": d.get("produced_by"),
        "sha": d.get("sha"), "tree": d.get("tree"),
        "definition_hash": d.get("definition_hash"), "gate_content_hash": d.get("gate_content_hash"),
        "run_verdict": d.get("verdict"), "run_exit": d.get("exit"),
        "run_started_at": d.get("started_at"), "run_finished_at": d.get("finished_at"),
        "at": d.get("finished_at") or d.get("started_at"),
        # The step.
        "step_index": i, "step": s.get("name"), "step_kind": s.get("kind"),
        "sandbox_only": bool(s.get("sandbox_only")),
        "status": s.get("status"), "exit": s.get("exit"), "duration_ms": s.get("duration_ms"),
        "log": log, "log_sha256": s.get("log_sha256"), "log_verified": verified,
        "failure_signature": s.get("failure_signature"),
        "environment": env,
    }
    print(json.dumps(row))
PY
}

gate_steps_project() {
  # gate_steps_project <bundle dir> <seal>: append this sealed bundle's step rows to the ledger.
  local b="$1" seal="$2" rel="${1#"$REPO"/}" tmp rc=0
  tmp="$(mktemp "${TMPDIR:-/tmp}/gate-steps.XXXXXX")" || { log "  could not write the gate-step rows of $rel"; return 1; }
  if gate_step_rows "$b/evidence.json" "$rel" "$seal" sealed > "$tmp" 2> /dev/null; then
    ledger_append "$GATE_STEPS_LEDGER" "$tmp" > /dev/null || rc=$?
  else
    rc=1; log "  could not read $rel/evidence.json for the gate-step rows"
  fi
  rm -f "$tmp"
  return "$rc"
}

GATE_NOSTART_N=0
gate_steps_nostart() {
  # gate_steps_nostart <milestone> <where> <sha> <reason>: the one bundle-level line a gate run
  # that never started leaves (R5). No step rows: no step ran, and a zero-step run and a run
  # whose steps are all absent are different facts.
  # The id carries the writing process and an attempt counter as well as the moment: a bundle-level
  # row is written once per attempt and never re-derived, so it needs to be unique, not stable, and
  # two attempts that fail to start inside one second must not silently become one row.
  local tmp rc=0
  GATE_NOSTART_N=$(( GATE_NOSTART_N + 1 ))
  tmp="$(mktemp "${TMPDIR:-/tmp}/gate-nostart.XXXXXX")" || return 1
  python3 - "$1" "$2" "$3" "$4" "$(date -Is)" "$$.$GATE_NOSTART_N" > "$tmp" <<'PY' || rc=$?
import json, sys
n, where, sha, reason, at, nonce = sys.argv[1:7]
print(json.dumps({"schema": 1, "kind": "gate-nostart", "source": "sealed",
                  "id": "nostart:%s:%s:%s:%s" % (n, where or "-", at, nonce),
                  "milestone": n, "where": where or None, "bundle": None, "seal": None,
                  "sha": sha or None, "reason": reason, "at": at}))
PY
  (( rc )) || ledger_append "$GATE_STEPS_LEDGER" "$tmp" > /dev/null || rc=$?
  rm -f "$tmp"
  return "$rc"
}

# ---- one gate run
GATE_RC=0; GATE_BUNDLE=""; GATE_FAILED_STEP=""; GATE_COUNTS=""; GATE_TREE=""; GATE_DEF=""; GATE_ADMISSION=0
# The content hash of the gate the last run ran, and that hash's own coverage (one path per line).
GATE_CONTENT=""; GATE_CONTENT_RESOLVED=""; GATE_CONTENT_UNRESOLVED=""
# GATE_NOSTART: why the last gate run wrote no bundle (empty when it wrote one). Every such
# path also logs that reason to chain.log.
GATE_NOSTART=""
# Where and what the run that could not start was for, so its bundle-level record can name them.
GATE_WHERE=""; GATE_SHA=""
gate_nostart() {
  GATE_NOSTART="$1"; log "milestone $2: gate could not start: $1; no gate step ran"
  gate_steps_nostart "$2" "$GATE_WHERE" "$GATE_SHA" "$1" || true
}
# Set by a caller for its next gate_run: GATE_SELECT holds step names (space separated; empty
# runs every step, and setup always runs), the rest are recorded "not run: not selected".
# GATE_KEEP_GOING=1 runs the later steps after a failure (mutate's patched run needs to
# know which kinds fail), stopping only at an admission refusal or a spent GATE_TIMEOUT.
GATE_SELECT=""; GATE_KEEP_GOING=0
gate_run() {
  # gate_run <where> <milestone> <dir> <sha> [sandbox-id]
  #   where: sandbox (a milestone's own sandbox, whose report must exist), host-integrate,
  #   sandbox-integration, local, host-mutate, sandbox-mutate. <dir> is the gated worktree as
  #   the host sees it. evidence.json's produced_by follows where: sandbox -> gate,
  #   *-integrate/*-integration -> integrate, local -> check, *-mutate -> mutate.
  # Returns GATE_RC: 0, or the failing step's exit. Returns 1 with no bundle when the run
  # could not start (unreadable tree, no ports), with the reason in GATE_NOSTART and chain.log.
  # Sets GATE_BUNDLE, GATE_FAILED_STEP,
  # GATE_COUNTS, GATE_TREE, GATE_DEF and GATE_ADMISSION (a step enter not admitted).
  local where="$1" n="$2" dir="$3" sha="$4" sb="${5:-}" route=host target="$3" produced_by
  GATE_WHERE="$where"; GATE_SHA="$sha"
  case "$where" in sandbox|sandbox-integration|sandbox-mutate) route=sandbox; target="$sb" ;; esac
  case "$where" in
    sandbox) produced_by=gate ;;
    host-integrate|sandbox-integration) produced_by=integrate ;;
    local) produced_by=check ;;
    host-mutate|sandbox-mutate) produced_by=mutate ;;
    *) gate_nostart "unknown gate location '$where'" "$n"; return 1 ;;
  esac
  GATE_RC=0; GATE_BUNDLE=""; GATE_FAILED_STEP=""; GATE_COUNTS=""; GATE_ADMISSION=0; SB_STDOUT=""; SB_RUNDIR=""; GATE_NOSTART=""
  arm_cleanup
  GATE_TREE="$(git -C "$dir" rev-parse --verify -q "$sha^{tree}" 2> /dev/null)" \
    || { gate_nostart "cannot read the tree of ${sha:0:12} in $dir" "$n"; return 1; }
  GATE_DEF="$(gate_definition_hash)"
  local ch_out
  ch_out="$(gate_content_hash "$dir" 2> /dev/null || true)"
  GATE_CONTENT="$(awk 'NR == 1 { print }' <<< "$ch_out")"
  GATE_CONTENT_RESOLVED="$(awk -F'\t' '$1 == "R" { print $2 }' <<< "$ch_out")"
  GATE_CONTENT_UNRESOLVED="$(awk -F'\t' '$1 == "U" { print $2 }' <<< "$ch_out")"
  GATE_IMAGE=""; GATE_MEM_CFG=""; GATE_CPUS_CFG=""; GATE_MEM_PEAK=""; GATE_CPUS_PEAK=""
  local stamp b i=1
  stamp="$(date +%Y%m%dT%H%M%S)"; mkdir -p "$LOGS/evidence"
  b="$LOGS/evidence/$n-$where-$stamp"
  until mkdir "$b" 2> /dev/null; do
    i=$(( i + 1 )); b="$LOGS/evidence/$n-$where-$stamp.$i"
    (( i < 100 )) || { gate_nostart "cannot create an evidence directory under $LOGS/evidence" "$n"; return 1; }
  done
  if ! mkdir -p "$b/steps" || ! GATE_TMP="$(mktemp -d "${TMPDIR:-/tmp}/gate-$PROJECT-$n.XXXXXX")" || ! mkdir -p "$GATE_TMP/tmp"; then
    rm -rf "$b"; gate_nostart "cannot create the bundle's steps/ or a temporary directory under ${TMPDIR:-/tmp}" "$n"; return 1
  fi
  if [[ "$route" == host ]] && ! alloc_ports "$(basename "$b")"; then
    rm -rf "$b"; gate_nostart "no ports: ${PORT_WHY:-alloc_ports failed without a reason}" "$n"; return 1
  fi
  GATE_BUNDLE="$b"

  local started seed_kept="" seed_read=0 dirty=no env="-" probed=0 total deadline rem k rc t0 report="" halt=0 pf
  local s_status=() s_exit=() s_ms=() s_log=() s_envst=() s_env=() s_sig=()
  # Why the run stopped, so a censored step can say whether the deadline or an ordinary failure
  # took it. Set where the condition is known: no later reader can tell a step the deadline killed
  # from one that never started from a duration alone (R6).
  local deadline_halt=0 unstarted
  started="$(date -Is)"
  gate_dirty "$dir" "$b" "$sha" || log "  could not read the dirt of $dir; the bundle counts as dirty"
  [[ -z "$GATE_ENV" ]] || env="unavailable"
  total="$(to_seconds "$GATE_TIMEOUT")"; deadline=$(( SECONDS + total ))
  for k in "${!ST_NAME[@]}"; do
    # unknown, not "same as last time": a step that never ran has no environment evidence, and a
    # pair whose only difference is an unknown must answer at the no-data layer.
    s_log[k]=""; s_exit[k]=""; s_ms[k]=""; s_envst[k]=unknown; s_env[k]=""; s_sig[k]=""
    if (( GATE_RC )) && [[ "$GATE_KEEP_GOING" != 1 || "$halt" == 1 ]]; then
      if (( deadline_halt )); then s_status[k]="not run: deadline spent"; else s_status[k]="not run: censored"; fi
      continue
    fi
    if [[ -n "$GATE_SELECT" && "${ST_NAME[k]}" != setup && " $GATE_SELECT " != *" ${ST_NAME[k]} "* ]]; then
      s_status[k]="not run: not selected"; continue
    fi
    # The GATE_ENV probe: once, after setup, before the first other step. Not a step.
    if [[ -n "$GATE_ENV" && "$probed" == 0 && "${ST_NAME[k]}" != setup ]]; then
      probed=1; rem=$(( deadline - SECONDS ))
      if (( rem > 0 )); then
        ADMISSION_REFUSED=0
        # The probe's raw stdout stays out of every record: evidence.json, chain.log, the gate log
        # and STATUS.md (committed) all carry this value, so only its sanitised form reaches them,
        # and steps/env.log holds that same form (R3a).
        gate_invoke "$route" "$target" "$(printf '{\n%s\n} 2>/dev/null | head -n 1' "$GATE_ENV")" "$GATE_TMP/env.raw" "$rem" || true
        if (( ! ADMISSION_REFUSED )); then
          env="$(gate_record value "$GATE_TMP/env.raw" 2> /dev/null || true)"; env="${env:-unavailable}"
        fi
        printf '%s\n' "$env" > "$b/steps/env.log"
        rm -f "$GATE_TMP/env.raw" "$GATE_TMP/env.raw.enter.json"
        if [[ "$route" == sandbox && "$seed_read" == 0 ]]; then seed_read=1; seed_kept="$(seed_kept_of "$SB_RUNDIR/run.json")"; fi
      fi
    fi
    if [[ "$route" == host && "${ST_ONLY[k]}" == sandbox-only ]]; then s_status[k]="not run: sandbox-only"; continue; fi
    s_log[k]="steps/$(( k + 1 ))-${ST_NAME[k]}.log"
    # The GATE_ENV_PROBE probe: on every step that runs, immediately before its command. Not once
    # per run -- steps 1 to 3 of the 2026-09-17 bundle used pnpm 12.4.1 and only step 5 fetched
    # 12.4.2, so one probe per run would have recorded the same value on both sides of the pair.
    if [[ -n "$GATE_ENV_PROBE" ]]; then
      rem=$(( deadline - SECONDS ))
      if (( rem > 0 )); then
        ADMISSION_REFUSED=0
        # The probe's raw output stays out of the bundle: only the sanitised facts belong in a
        # record written to be read and shared (R3a).
        gate_invoke "$route" "$target" "$(printf '{\n%s\n} 2>/dev/null | head -n 200' "$GATE_ENV_PROBE")" \
          "$GATE_TMP/probe.log" "$rem" || true
        gate_envelope_from "$GATE_TMP/probe.enter.json"
        if (( ADMISSION_REFUSED )); then
          s_envst[k]=unavailable
        else
          pf="$(gate_record facts "$GATE_TMP/probe.log" 2> /dev/null || true)"
          s_envst[k]="$(awk 'NR == 1 { print }' <<< "$pf")"; s_envst[k]="${s_envst[k]:-unavailable}"
          s_env[k]="$(awk 'NR > 1 { print }' <<< "$pf")"
        fi
        rm -f "$GATE_TMP/probe.log" "$GATE_TMP/probe.enter.json"
      else
        s_envst[k]=unavailable
      fi
    fi
    rem=$(( deadline - SECONDS )); rc=0; t0="${EPOCHREALTIME//[.,]/}"; unstarted=0
    if (( rem <= 0 )); then
      rc=124; unstarted=1; echo "not started: GATE_TIMEOUT $GATE_TIMEOUT was spent" > "$b/${s_log[k]}"
    elif [[ "$route" == host ]]; then
      gate_invoke host "$dir" "$(host_step_script "${ST_CMD[k]}")" "$b/${s_log[k]}" "$rem" || rc=$?
    else
      gate_invoke sandbox "$sb" "$(sandbox_step_script "${ST_CMD[k]}")" "$b/${s_log[k]}" "$rem" || rc=$?
      gate_envelope_from "$b/${s_log[k]%.log}.enter.json"
      if [[ "$seed_read" == 0 ]]; then seed_read=1; seed_kept="$(seed_kept_of "$SB_RUNDIR/run.json")"; fi
    fi
    s_ms[k]=$(( (${EPOCHREALTIME//[.,]/} - t0) / 1000 )); s_exit[k]="$rc"
    if (( rc == 0 )); then s_status[k]=pass; continue; fi
    # The deadline's two facts, set here where the difference is still known (R6): a step the
    # deadline killed mid-run failed, a step that never started because the deadline was already
    # gone did not run. Afterwards nothing tells them apart -- both end at rc 124, and the second
    # one's duration is the same near-zero a fast failure has.
    if (( unstarted )); then s_status[k]="not run: deadline spent"
    elif (( rc == 124 )); then s_status[k]="fail: deadline spent"
    else s_status[k]=fail; fi
    # A short, single-line signature of the failure, so a moving upstream can be named from the
    # record rather than inferred by re-reading the log (R3).
    s_sig[k]="$(gate_record signature "$b/${s_log[k]}" 2> /dev/null || true)"
    if [[ "$route" == sandbox ]] && (( rc == 3 && ADMISSION_REFUSED )); then s_status[k]="not admitted"; GATE_ADMISSION=1; halt=1; fi
    (( rc != 124 )) || { halt=1; deadline_halt=1; }
    if (( ! GATE_RC )); then GATE_RC="$rc"; GATE_FAILED_STEP="${ST_NAME[k]}"; fi
  done
  if [[ "$where" == sandbox ]]; then
    # The milestone's report, read on the host after the steps.
    report=missing; [[ ! -s "$dir/$REPORT_DIR/milestone-$n.md" ]] || report=present
    if (( GATE_RC == 0 )) && [[ "$report" == missing ]]; then GATE_RC=1; GATE_FAILED_STEP=report; fi
  fi
  [[ "$DIRTY_TRACKED" == 0 && "$DIRTY_UNTRACKED" == 0 && -z "$seed_kept" ]] || dirty=yes

  local args=() setup=none result=FAIL rel="${b#"$REPO"/}" seal line
  for k in "${!ST_NAME[@]}"; do
    args+=("${ST_KIND[k]}" "${ST_NAME[k]}" "${ST_CMD[k]}" "${ST_ONLY[k]}" "${s_status[k]}" "${s_exit[k]}" "${s_ms[k]}" "${s_log[k]}" \
           "${s_envst[k]}" "${s_env[k]}" "${s_sig[k]}")
  done
  [[ -z "$GATE_SETUP" ]] || setup=yes
  # The envelope: what the driver gave this run, and what it was observed to need. On the host
  # route there is no container, so `none` -- a fact of its own, never `unknown`.
  local img mem_cfg cpus_cfg mem_peak cpus_peak
  mem_cfg="$(gate_res_flag --memory)"; cpus_cfg="$(gate_res_flag --cpus)"
  [[ -n "$mem_cfg" ]] || mem_cfg="$GATE_MEM_CFG"
  [[ -n "$cpus_cfg" ]] || cpus_cfg="$GATE_CPUS_CFG"
  img="$GATE_IMAGE"; mem_peak="$GATE_MEM_PEAK"; cpus_peak="$GATE_CPUS_PEAK"
  if [[ "$route" == host ]]; then img="${img:-none}"; mem_cfg="${mem_cfg:-none}"; cpus_cfg="${cpus_cfg:-none}"; fi
  img="${img:-unknown}"; mem_cfg="${mem_cfg:-unknown}"; cpus_cfg="${cpus_cfg:-unknown}"
  mem_peak="${mem_peak:-unknown}"; cpus_peak="${cpus_peak:-unknown}"
  if ! GATE_COUNTS="$(write_evidence "$b/evidence.json" milestone="$n" where="$where" exit="$GATE_RC" \
      failed_step="$GATE_FAILED_STEP" sha="$sha" tree="$GATE_TREE" definition_hash="$GATE_DEF" dirty="$dirty" \
      dirty_tracked="$DIRTY_TRACKED" dirty_untracked="$DIRTY_UNTRACKED" seed_kept="$seed_kept" sandbox="$sb" \
      setup="$setup" env="$env" report="$report" timeout="$GATE_TIMEOUT" ports="${PORTS[*]}" driver="$SELF" \
      produced_by="$produced_by" selected="${GATE_SELECT// /,}" keep_going="$GATE_KEEP_GOING" \
      content_hash="$GATE_CONTENT" content_resolved="$GATE_CONTENT_RESOLVED" \
      content_unresolved="$GATE_CONTENT_UNRESOLVED" \
      env_probe="${GATE_ENV_PROBE:+configured}" image="$img" mem_configured="$mem_cfg" mem_peak="$mem_peak" \
      cpus_configured="$cpus_cfg" cpus_peak="$cpus_peak" grade="$(dirname "$SELF")/grade.py" env_cmd="$GATE_ENV" probe_cmd="$GATE_ENV_PROBE" \
      started_at="$started" finished_at="$(date -Is)" -- "${args[@]}")" || [[ ! -s "$b/evidence.json" ]]; then
    log "milestone $n: could not write $b/evidence.json (python3); the gate counts as failed"
    (( GATE_RC )) || GATE_RC=1
    release_ports
    return "$GATE_RC"
  fi
  (( GATE_RC )) || result=pass
  env="${env//\"/\'}"   # keep the quoted field one field
  seal="$(sha256sum "$b/evidence.json" | cut -d' ' -f1)"
  line="gate $result exit=$GATE_RC milestone=$n sha=${sha:0:12} tree=${GATE_TREE:0:12} def=${GATE_DEF:0:12} dirty=$dirty where=$where setup=$setup steps=$GATE_COUNTS env=\"$env\" evidence=$rel at=$(date -Is)"
  echo "$line" >> "$LOGS/milestone-$n.gate.log"
  log "$line"
  log "seal $seal $rel"
  # One durable row per step, after the seal so each row carries it (R4). Written here, not
  # derived later: a bundle can be deleted, and the ledger is what survives it.
  gate_steps_project "$b" "$seal" || true
  release_ports
  rm -rf "$GATE_TMP" 2> /dev/null || true
  GATE_TMP=""
  return "$GATE_RC"
}

seal_of() {
  # The seal chain.log holds for <bundle> (absolute, or relative to the project): the sha256
  # of its "seal <sha256> <bundle>" line. Empty unless exactly one such line exists, so an
  # extra line appended by anything but the run that sealed it voids the seal.
  local rel="${1#"$REPO"/}"
  rel="${rel%/}"
  [[ -f "$CHAIN" ]] || return 0
  awk -v b="$rel" '$1 == "seal" && $3 == b && NF == 3 { s = $2; c++ } END { if (c == 1) print s }' "$CHAIN"
}

bundle_sealed() {
  # True when <bundle>/evidence.json's sha256 equals its seal in chain.log now.
  local rel="${1#"$REPO"/}" want have
  rel="${rel%/}"
  want="$(seal_of "$rel")"
  [[ -n "$want" && -f "$REPO/$rel/evidence.json" ]] || return 1
  have="$(sha256sum "$REPO/$rel/evidence.json" | cut -d' ' -f1)"
  [[ "$have" == "$want" ]]
}

milestone_merged() {
  # Milestone <n>'s STATUS.md Merged cell, or nothing when the row, the file or the cell is
  # absent. The same cell lane_blocker reads, so "delivered" has one definition.
  local f="$REPO/.milestones/STATUS.md"
  [[ -f "$f" ]] || return 0
  awk -F'|' -v n="$1" '
    function t(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
    /^[ \t]*\|/ {
      if (t($2) != n) next
      g = t($5); if (g != "" && g != "-") print g
      exit
    }' "$f"
}

lane_blocker() {
  # The first STATUS.md row, other than milestone <n>, in lane <lane> whose Merged cell
  # is empty or "-": "<milestone> <sandbox>". Nothing when the file or such a row is absent.
  # Columns: | Milestone | Lane | Sandbox | Merged | Gate | Unmet criteria | Open blockers | Next action |
  local f="$REPO/.milestones/STATUS.md"
  [[ -f "$f" ]] || return 0
  awk -F'|' -v n="$1" -v lane="$2" '
    function t(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
    /^[ \t]*\|/ {
      m = t($2); if (m !~ /^[0-9]+$/ || m == n) next
      l = t($3); if (l == "") l = "main"
      g = t($5); if (l == lane && (g == "" || g == "-")) { print m, (t($4) == "" ? "-" : t($4)); exit }
    }' "$f"
}

ADMISSION_REFUSED=0
sandbox_call() {
  # agent-sandbox <args...> with stdout+stderr in <logfile>. Returns its exit code. An
  # admission refusal (exit 3 with the admission payload) sets ADMISSION_REFUSED=1 and is
  # written to chain.log with its reasons; an exit 3 without that payload is the
  # command's own exit and leaves ADMISSION_REFUSED=0.
  local logfile="$1"; shift
  local rc=0
  ADMISSION_REFUSED=0
  agent-sandbox "$@" >"$logfile" 2>&1 || rc=$?
  if (( rc == 3 )) && [[ -n "$(admission_kind "$logfile")" ]]; then
    ADMISSION_REFUSED=1
    log "admission refused ($(date -Is)): $(refusal_reasons "$logfile")"
    log "  payload: $logfile"
  fi
  return $rc
}

# ---------------------------------------------------------------- arguments
MUTATE_PATCH=""; MUTATE_REF=""; MUTATE_STEPS=""; MUTATE_WHERE=""; MUTATE_EXIT=2
ACCEPT_INIT=0; ACCEPT_FORCE=0; ACCEPT_CRITERION=""; ACCEPT_EVIDENCE=""; ACCEPT_CONTEXT=""
APPROVE_KIND=""; APPROVE_ITEMS=(); APPROVE_AS=""; APPROVE_REASON="${APPROVE_REASON:-}"; APPROVE_COMPARISON="${APPROVE_COMPARISON:-}"
VERB=""; INTEGRATE_ID=""; SANDBOX=""; DEPLOY=0; NOTE=""; CONTINUE=""; INSIDE=""; UNIT=""; GATE_ONLY=0; ISSUE=0; AUTO_RECOVER=0
FROM_PHASE=""
MILESTONES=(); RES=(); TAGS=(); AGENT_OPTS=(); RESIDUAL_ARGS=()
while (($#)); do
  case "$1" in
    status|resume|config|prompt|audit|backfill|spend) VERB="$1"; shift ;;
    residual) VERB=residual; shift; RESIDUAL_ARGS=("$@"); set -- ;;   # its own arguments: an id and a reason
    init) die "init takes no other arguments: run-milestones.sh init" ;;
    integrate) VERB=integrate; shift; INTEGRATE_ID="${1-}"; if (($#)); then shift; fi ;;   # the next argument is the id
    accept) VERB=accept; shift
            if (($#)) && [[ "$1" =~ ^[0-9]+$ ]]; then MILESTONES+=("$1"); shift; fi ;;
    approve) VERB=approve; shift   # approve N <kind> <item...>: items may start with a digit (7.c1)
            if (($#)) && [[ "$1" =~ ^[0-9]+$ ]]; then MILESTONES+=("$1"); shift; fi
            if (($#)) && [[ "$1" != --* ]]; then APPROVE_KIND="$1"; shift; fi
            while (($#)) && [[ "$1" != --* ]]; do APPROVE_ITEMS+=("$1"); shift; done ;;
    --init) ACCEPT_INIT=1; shift ;;
    --force) ACCEPT_FORCE=1; shift ;;
    --criterion|--evidence|--context) (($# >= 2)) || die "$1 needs a value"
            case "$1" in --criterion) ACCEPT_CRITERION="$2" ;; --evidence) ACCEPT_EVIDENCE="$2" ;; *) ACCEPT_CONTEXT="$2" ;; esac
            shift 2 ;;
    mutate) VERB=mutate; shift   # mutate N <patch>: the patch path may start with a digit
            if (($#)) && [[ "$1" =~ ^[0-9]+$ ]]; then MILESTONES+=("$1"); shift; fi
            if (($#)) && [[ "$1" != --* ]]; then MUTATE_PATCH="$1"; shift; fi ;;
    --ref|--steps|--where) (($# >= 2)) || die "$1 needs a value"
            case "$1" in --ref) MUTATE_REF="$2" ;; --steps) MUTATE_STEPS="$2" ;; *) MUTATE_WHERE="$2" ;; esac
            shift 2 ;;
    --sandbox) SANDBOX="$2"; shift 2 ;;
    --as) APPROVE_AS="$2"; shift 2 ;;          # approve: --as supervisor, under APPROVAL_MODE=supervisor
    --reason) APPROVE_REASON="$2"; shift 2 ;;  # approve --as supervisor: what the entry records
    --deploy) DEPLOY=1; shift ;;
    --note) NOTE="$2"; shift 2 ;;
    --continue) CONTINUE="$2"; shift 2 ;;
    --from-phase) (($# >= 2)) || die "--from-phase needs a phase: plan, implement or review"
            FROM_PHASE="$2"; shift 2 ;;
    --gate) GATE_ONLY=1; shift ;;
    --issue) ISSUE=1; shift ;;
    --auto-recover) AUTO_RECOVER=1; shift ;;
    --inside) INSIDE="$2"; shift 2 ;;          # the unit's body: milestone turn, then the gate
    --unit) UNIT="$2"; shift 2 ;;              # (inside) the systemd unit this body runs under
    --memory|--cpus) RES+=("$1" "$2"); shift 2 ;;   # (inside) resolved by the launcher
    --model|--effort) AGENT_OPTS+=("$1" "$2"); shift 2 ;;   # (inside) the agent's model and effort
    --phase-model) shift 2 ;;   # (inside) the resumed phase's model, shown on the unit's argv only
    --tag) TAGS+=(--tag "$2"); shift 2 ;;      # (inside) unit=<unit> milestone=<n> lane=<lane>
    [0-9]*) [[ "$1" =~ ^[0-9]+$ ]] || die "unknown argument: $1"; MILESTONES+=("$1"); shift ;;
    *) die "unknown argument: $1" ;;
  esac
done

# ---------------------------------------------------------------- prompt
milestone_section() {
  # The "## Milestone N" section of the milestones file, up to the next "## ".
  awk -v n="$1" '
    /^## /{ if (on) exit; on = ($0 ~ "^## Milestone " n "( |$|[^0-9])") }
    on' "$REPO/$MILESTONES_FILE"
}

milestone_prompt() {
  local n="$1"
  echo "Milestone $n of $MILESTONES_FILE. Read that section, then every appendix it names, then the principles file the spec points to."
  echo
  if [[ -f "$REPO/.milestones/standing-rules.md" ]]; then
    sed "s/milestone-N/milestone-$n/g; s#REPORT_DIR#$REPORT_DIR#g" "$REPO/.milestones/standing-rules.md"; echo
  fi
  echo "The milestone section, verbatim:"; echo
  milestone_section "$n"; echo
  local ids; ids="$(acceptance_criterion_lines "$n")"
  if [[ -n "$ids" ]]; then
    # The acceptance record is the single copy of the criteria (R32): the brief hands over its ids.
    echo "Exit criteria by id, from the supervisor's record .milestones/acceptance/$n.json:"; echo
    echo "$ids"; echo
    echo "Cite these ids in your plan and in your report ($n.c1, $n.c2 and so on) rather than restating the criteria: the record is the one copy of them, and the supervisor reads your measurements against these ids."; echo
  fi
  [[ -f "$REPO/.milestones/milestone-$n.md" ]] && { cat "$REPO/.milestones/milestone-$n.md"; echo; }
  local note="$NOTE"; [[ -z "$note" && -f "$REPO/.milestones/notes-$n.md" ]] && note="$REPO/.milestones/notes-$n.md"
  # The header (requires / written_against / touches) is the driver's, read at launch by brief_check;
  # the agent gets the notes without it.
  [[ -n "$note" ]] && { echo "Notes from the supervisor:"; echo; notes_body "$note"; echo; }
  # Open residuals from earlier milestones (U7, KTD8): quoted evidence under a fixed heading, never
  # instructions. With a `touches:` list in the notes' frontmatter, those whose paths overlap it; without
  # one, every open residual whose paths still exist, at most ten, most recent first.
  local rb; rb="$(python3 "$(dirname "$SELF")/grade.py" residuals brief "$n" --project "$REPO" ${note:+--notes "$note"} 2> /dev/null || true)"
  [[ -n "$rb" ]] && { printf '%s\n' "$rb"; echo; }
  return 0
}

# ---------------------------------------------------------------- the brief's header (U8, KTD9)
# A notes file may open with a header naming what the brief was written against:
#   ---
#   requires: 14 15 16          milestones whose STATUS.md Merged cell must be filled
#   written_against: <sha>      the integration-branch commit the notes were written against
#   touches: infra/terraform/ src/app/tracing.py    paths the notes make claims about
#   ---
# A milestone launch, and a --from-phase plan relaunch (which re-plans from the brief), refuses
# (exit 2) while a required milestone is unmerged, or while the integration branch has changed a
# touches path since written_against, printing that diffstat. The fix is to re-read the notes and
# re-date them; no flag overrides it. A notes file without a header launches with a warning in
# chain.log. templates/notes-header.md is the example.
notes_path() {
  # The notes file milestone <n>'s brief carries: --note, else .milestones/notes-<n>.md, else nothing.
  if [[ -n "$NOTE" ]]; then echo "$NOTE"
  elif [[ -f "$REPO/.milestones/notes-$1.md" ]]; then echo "$REPO/.milestones/notes-$1.md"; fi
}

notes_header() {
  # notes_header <file>: the header's lines, between an opening --- on line 1 and the next ---.
  # Returns 1 when the file has no header, 2 when a header opens and never closes.
  local line first=1 body=""
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    if (( first )); then [[ "$line" == --- ]] || return 1; first=0; continue; fi
    if [[ "$line" == --- ]]; then printf '%s' "$body"; return 0; fi
    body+="$line"$'\n'
  done < "$1"
  (( first )) && return 1
  return 2
}

notes_body() {
  # notes_body <file>: the notes without their header; the whole file when there is no closed one.
  if notes_header "$1" > /dev/null; then
    awk 'n < 2 { if ($0 == "---" || $0 == "---\r") n++; next } { print }' "$1"
  else
    cat "$1"
  fi
}

brief_check() {
  # brief_check <n>: refuses (chain.log, exit 2) a brief that is stale against its header.
  local n="$1" f rel hdr rc=0 line k v requires="" wa="" touches="" m against stat unmerged=() tp=()
  f="$(notes_path "$n")"
  [[ -n "$f" && -f "$f" ]] || return 0
  rel="${f#"$REPO"/}"
  hdr="$(notes_header "$f")" || rc=$?
  if (( rc == 1 )); then
    log "warning: $rel has no header (requires, written_against, touches): milestone $n launches without the stale-brief check (see templates/notes-header.md)"
    return 0
  fi
  if (( rc )); then log "refused: $rel opens a header with --- on its first line and never closes it; nothing launched"; exit 2; fi
  while IFS= read -r line; do
    [[ "$line" =~ ^[[:space:]]*([A-Za-z_]+)[[:space:]]*:[[:space:]]*(.*)$ ]] || continue
    k="${BASH_REMATCH[1]}"; v="${BASH_REMATCH[2]}"
    case "$k" in
      requires) requires="${v//,/ }" ;;
      written_against) read -r wa _ <<< "$v" ;;
      touches) touches="$v" ;;
    esac
  done <<< "$hdr"
  for m in $requires; do
    [[ "$m" =~ ^[0-9]+$ ]] || { log "refused: $rel requires '$m', which is not a milestone number; nothing launched"; exit 2; }
    [[ -n "$(milestone_merged "$m")" ]] || unmerged+=("$m")
  done
  if (( ${#unmerged[@]} )); then
    log "refused: milestone $n's brief $rel requires milestones not merged (STATUS.md Merged cell empty): ${unmerged[*]}"
    log "  integrate them first; if the brief no longer depends on them, re-read and re-date the notes. Nothing launched"
    exit 2
  fi
  if [[ -n "$wa" ]] && ! git -C "$REPO" rev-parse --verify -q "$wa^{commit}" > /dev/null; then
    log "refused: $rel: written_against $wa is not a commit in $REPO; re-read the notes and set written_against to the commit they were written against. Nothing launched"
    exit 2
  fi
  [[ -n "$touches" ]] || return 0
  [[ -n "$wa" ]] || { log "refused: $rel names touches but no written_against, so there is nothing to compare them with; nothing launched"; exit 2; }
  read -r -a tp <<< "$touches"
  against="${INTEGRATION_BRANCH:-HEAD}"
  stat="$(git -C "$REPO" diff --stat "$wa" "$against" -- "${tp[@]}")" \
    || { log "refused: $rel: git diff --stat $wa $against failed; nothing launched"; exit 2; }
  [[ -n "$stat" ]] || return 0
  log "refused: milestone $n's brief $rel makes claims about paths the integration branch changed since written_against ${wa:0:12}:"
  while IFS= read -r line; do log "    $line"; done <<< "$stat"
  log "  re-read $rel against these changes, correct it, then re-date it: written_against: $(git -C "$REPO" rev-parse --short=12 "$against"). No flag overrides this. Nothing launched"
  exit 2
}

# ---------------------------------------------------------------- host-config drift (U9, KTD10)
# DRIFT_CHECKS="infra/terraform/host.tfvars:otel_endpoint .env:DATABASE_ADDR" names host-local values
# that point at infrastructure. Before every launch (beside doctor --quick) and before integrate, each
# value is read from its file (HCL/tfvars `key = "value"` or dotenv `KEY=value`) and probed: an
# http(s) URL answers when any HTTP response comes back within 5 seconds (a 4xx or 5xx included), a
# host:port when a TCP connect succeeds. One retry; then the run refuses (exit 2), naming the file,
# the key and the value. A missing file or key, or a value that is neither, refuses too. DRIFT_PROBE
# names a command run as `<command> http|tcp <target>` in place of the built-in probe (tests use it).
DRIFT_WHY=""
drift_value() {
  # drift_value <file> <key>: the key's last assignment in <file>, quotes and a trailing comment
  # removed. Returns 1 when no line assigns it.
  local line v found=1
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_.-]*)[[:space:]]*=[[:space:]]*(.*)$ ]] || continue
    [[ "${BASH_REMATCH[2]}" == "$2" ]] || continue
    v="${BASH_REMATCH[3]}"
    if [[ "$v" =~ ^\"([^\"]*)\" ]]; then v="${BASH_REMATCH[1]}"
    elif [[ "$v" =~ ^\'([^\']*)\' ]]; then v="${BASH_REMATCH[1]}"
    else v="${v%%[[:space:]]#*}"; v="${v%"${v##*[![:space:]]}"}"; fi
    found=0
  done < "$1"
  (( found == 0 )) && printf '%s\n' "$v"
  return "$found"
}

drift_probe() {
  # drift_probe http|tcp <target>: 0 when something answers within 5 seconds.
  if [[ -n "${DRIFT_PROBE:-}" ]]; then "$DRIFT_PROBE" "$1" "$2"; return; fi
  python3 - "$1" "$2" <<'PY' > /dev/null 2>&1
import socket, ssl, sys, urllib.error, urllib.request
kind, target = sys.argv[1], sys.argv[2]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None   # a redirect is an answer; following it would probe somewhere else


try:
    if kind == "http":
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # liveness, not trust
        try:
            urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ctx)).open(target, timeout=5).close()
        except urllib.error.HTTPError:
            pass   # any HTTP status is something answering
    else:
        host, port = target.rsplit(":", 1)
        socket.create_connection((host.strip("[]"), int(port)), timeout=5).close()
except Exception:
    sys.exit(1)
PY
}

DRIFT_SECRET_PARAMS="token secret key api_key apikey access_token oauth_token sig signature password pwd"
drift_redact_params() {
  # drift_redact_params <k=v&k=v...>: each credential-named parameter's value (DRIFT_SECRET_PARAMS,
  # any case) replaced with REDACTED; every other pair as it is.
  local q="$1" part name out="" first=1
  local IFS='&'
  for part in $q; do
    name="${part%%=*}"
    [[ "$part" == *=* && " $DRIFT_SECRET_PARAMS " == *" ${name,,} "* ]] && part="$name=REDACTED"
    if (( first )); then out="$part"; first=0; else out+="&$part"; fi
  done
  printf '%s' "$out"
}

drift_shown() {
  # drift_shown <value>: the value as a refusal or chain.log may show it: URL userinfo and the value
  # of every credential-named query or fragment parameter redacted.
  local v="$1" frag="" q=""
  local -
  set -f
  [[ "$v" =~ ^([A-Za-z][A-Za-z0-9+.-]*://)[^/@]*@(.*)$ ]] && v="${BASH_REMATCH[1]}[redacted]@${BASH_REMATCH[2]}"
  if [[ "$v" == *#* ]]; then frag="${v#*#}"; v="${v%%#*}"; fi
  if [[ "$v" == *\?* ]]; then q="${v#*\?}"; v="${v%%\?*}?$(drift_redact_params "$q")"; fi
  [[ -n "$frag" ]] && v+="#$(drift_redact_params "$frag")"
  printf '%s' "$v"
}

drift_check() {
  # Every DRIFT_CHECKS pair probed. Returns 1 with DRIFT_WHY set at the first that fails.
  local pair file key v shown kind try ok count=0
  DRIFT_WHY=""
  [[ -n "${DRIFT_CHECKS//[[:space:]]/}" ]] || return 0
  local -
  set -f
  for pair in $DRIFT_CHECKS; do
    file="${pair%:*}"; key="${pair##*:}"
    [[ "$pair" == *:* && -n "$file" && -n "$key" ]] || { DRIFT_WHY="DRIFT_CHECKS entry '$pair' is not <file>:<key>"; return 1; }
    [[ -f "$REPO/$file" ]] || { DRIFT_WHY="DRIFT_CHECKS names $file, which does not exist in $REPO (key $key)"; return 1; }
    v="$(drift_value "$REPO/$file" "$key")" || { DRIFT_WHY="DRIFT_CHECKS: $file has no key $key"; return 1; }
    shown="$(drift_shown "$v")"
    if [[ "$v" =~ ^https?:// ]]; then kind=http
    elif [[ "$v" =~ ^([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\]):[0-9]{1,5}$ ]]; then kind=tcp
    else DRIFT_WHY="DRIFT_CHECKS: $file: $key = \"$shown\" is neither an http(s) URL nor host:port, so there is nothing to probe"; return 1; fi
    ok=0
    for try in 1 2; do
      if drift_probe "$kind" "$v"; then ok=1; break; fi
      (( try == 2 )) || sleep "${DRIFT_RETRY_SLEEP:-2}"
    done
    (( ok )) || { DRIFT_WHY="DRIFT_CHECKS: $file: $key = $shown does not answer ($kind, 5s timeout, tried twice): this host's config names dead infrastructure; fix $file or bring the endpoint back"; return 1; }
    count=$((count + 1))
  done
  log "drift check: $count configured endpoint(s) answer"
}

# ---------------------------------------------------------------- the secret scan (U11, KTD11)
# integrate reads every file the merge adds or changes that matches FIXTURE_GLOBS, or is milestone N's
# report (REPORT_DIR/milestone-N.md) or one of its JSON files (REPORT_DIR/milestone-N.json,
# milestone-N-*.json: handoffs, residuals, acceptance, review lenses), with `grade.py secret-scan` at
# the merge: a credential-named URL query parameter or JSON key with a value that is not empty or
# REDACTED, or an Authorization / Bearer header. A hit refuses like the weakening scan, naming the
# file and the key path or line and never the value, and no approval of any kind, under either
# APPROVAL_MODE, lets it through: the fix is to redact it on the sandbox branch.
SECRET_PATHS=(); SECRET_HITS=""; SECRET_ERROR=""
fixture_path() {
  # fixture_path <path>: it matches FIXTURE_GLOBS, where a/**/b also matches a/b.
  [[ -n "${FIXTURE_GLOBS:-}" ]] || return 1
  path_matches "$1" "$FIXTURE_GLOBS" || path_matches "$1" "${FIXTURE_GLOBS//\/\*\*\//\/}"
}

secret_scan() {
  # secret_scan <base> <head> <n>: SECRET_PATHS the files scanned, SECRET_HITS grade.py's hit lines
  # (path TAB where TAB rule TAB masked). Returns 1 with SECRET_ERROR set when the scan could not run.
  local base="$1" head="$2" n="$3" names errf p rc=0 entries=()
  SECRET_PATHS=(); SECRET_HITS=""; SECRET_ERROR=""
  names="$(mktemp "${TMPDIR:-/tmp}/secret-names.XXXXXX")" || { SECRET_ERROR="could not create a temporary file"; return 1; }
  git -c core.quotePath=false diff --no-renames --name-only -z --diff-filter=d "$base" "$head" > "$names" || rc=$?
  (( rc == 0 )) && { mapfile -d '' -t entries < "$names" || rc=$?; }
  rm -f "$names"
  (( rc == 0 )) || { SECRET_ERROR="could not list the files ${base:0:12}..$head changes"; return 1; }
  for p in "${entries[@]}"; do
    if fixture_path "$p" || [[ "$p" == "$REPORT_DIR/milestone-$n.md" || "$p" == "$REPORT_DIR/milestone-$n.json" \
         || "$p" == "$REPORT_DIR/milestone-$n-"*.json ]]; then SECRET_PATHS+=("$p"); fi
  done
  (( ${#SECRET_PATHS[@]} )) || return 0
  errf="$(mktemp "${TMPDIR:-/tmp}/secret-err.XXXXXX")" || { SECRET_ERROR="could not create a temporary file"; return 1; }
  SECRET_HITS="$(python3 "$(dirname "$SELF")/grade.py" secret-scan --project "$REPO" --rev "$head" -- "${SECRET_PATHS[@]}" 2> "$errf")" || rc=$?
  # Exit 1 is "hits printed". An exit 1 with no hit line (path TAB where TAB rule TAB masked) is a
  # crash, not a clean scan: it refuses like any other failed scan rather than logging "no hits".
  if (( rc > 1 )) || { (( rc == 1 )) && ! grep -Eq $'^[^\t]+\t[^\t]+\t[^\t]+\t' <<< "$SECRET_HITS"; }; then
    local nohit=""; (( rc == 1 )) && nohit=" with no hit line"
    SECRET_ERROR="grade.py secret-scan exited $rc$nohit: $(tr '\n' ' ' < "$errf" | cut -c1-300)"; SECRET_HITS=""
  fi
  rm -f "$errf"
  [[ -z "$SECRET_ERROR" ]]
}

# ---------------------------------------------------------------- phases (U4, U5)
# A milestone runs as three processes, plan, implement and review, each its own `agent-sandbox enter`
# under one unit, each on its own model (resolve_phase_opts) and session id. A phase is done by its
# committed artifact, never its exit code (KTD4): it ends by committing
# REPORT_DIR/milestone-N-<phase>-handoff.json, and nothing after it. The driver reads the sandbox
# branch after each phase; a phase that is not done stops the unit before the next phase and the gate.
PHASE_NAMES=(plan implement review)
PHASE_ORDINAL=(first second third)
# The CE steps each phase owns. A brief names only its own phase's steps (KTD5). grade.py's
# PHASE_CE_STEPS is the loop-check's copy and leaves out ce-commit on purpose: committing is
# checked by the phase handoff, not by a Skill call. Change the two together.
PHASE_STEPS_plan="ce-plan ce-doc-review"
PHASE_STEPS_implement="ce-work ce-simplify-code"
PHASE_STEPS_review="ce-code-review ce-compound ce-commit ce-handoff"
STRONG_LENSES="correctness security adversarial"

phase_valid() { case "$1" in plan|implement|review) return 0 ;; *) return 1 ;; esac; }

phase_timeout() {
  # TIMEOUT_<PHASE>_N, TIMEOUT_<PHASE>, TIMEOUT_N, then TIMEOUT: each phase gets the whole per-turn
  # timeout unless a key says otherwise, so no phase has less time than the single turn had.
  local v; v="$(resolve_phase_key TIMEOUT "$1" "$2")"
  echo "${v:-$TIMEOUT}"
}

phase_runtime_seconds() {
  # phase_runtime_seconds <n> <from>: the seconds the phases from <from> to review may take.
  local n="$1" from="$2" ph on=0 sum=0
  for ph in "${PHASE_NAMES[@]}"; do
    [[ "$ph" == "$from" ]] && on=1
    (( on )) && sum=$(( sum + $(to_seconds "$(phase_timeout "$ph" "$n")") ))
  done
  echo "$sum"
}

phase_handoff_path() { echo "$REPORT_DIR/milestone-$1-$2-handoff.json"; }

phase_template() {
  # The project's .milestones/phases/<phase>.md, else this driver's own template.
  local f="$REPO/.milestones/phases/$1.md"
  [[ -f "$f" ]] || f="$(dirname "$SELF")/templates/phases/$1.md"
  echo "$f"
}

sed_repl() { printf '%s' "$1" | sed 's/[\\#&]/\\&/g'; }   # a value safe on the right of s#..#..#

acceptance_declaration_block() {
  # The acceptance declaration the review phase owns, when milestone <n> has criterion ids.
  local n="$1"
  [[ -n "$(acceptance_criterion_lines "$n")" ]] || return 0
  cat <<EOF
Name, for each exit criterion id, the gate step and the tests that prove it, in
$REPORT_DIR/milestone-$n-acceptance.json:

  {"schema": 1, "milestone": $n, "criteria": [
    {"id": "$n.c1", "step": "<a gate step name>", "tests": ["<test id>", "..."]}
  ]}

A test id is whatever that step's own output calls the test, because the driver
checks the id appears in the step's sealed log: pytest names a test
tests/test_x.py::test_y, Playwright names it file.spec.ts:LINE:COL. Name the gate
step the test actually runs in; \`$SELF config $n\` lists the steps.

Write it for every id you meet, and leave out any you did not. Only the gate can
prove a criterion, so this is a claim the driver checks rather than one it takes:
it binds each entry against the sealed evidence, and a step that failed or a test
id absent from its log is refused and the criterion stays unmet. Declaring it is
what lets the milestone deliver in one integrate instead of two. Commit it before
the review handoff: the driver checks it is there.

EOF
}

phase_brief() {
  # phase_brief <n> <phase> [plan path]: the whole brief one phase's process gets -- milestone_prompt
  # (spec section, standing rules, notes), then that phase's section with its steps and handoff,
  # the acceptance declaration for review, and the stop condition last.
  local n="$1" ph="$2" plan="${3:-}" i ord="" tpl
  for i in "${!PHASE_NAMES[@]}"; do [[ "${PHASE_NAMES[i]}" == "$ph" ]] && ord="${PHASE_ORDINAL[i]}"; done
  [[ -n "$plan" ]] || plan="<the plan_path in $(phase_handoff_path "$n" plan)>"
  tpl="$(phase_template "$ph")"
  milestone_prompt "$n"
  echo "This process runs the $ph phase of milestone $n, the $ord of three (plan, implement, review). Each phase runs as its own process on its own model; the driver starts the next only when this one's handoff is committed, and runs the gate after review."
  echo
  sed "s#REPORT_DIR#$(sed_repl "$REPORT_DIR")#g; s/milestone-N/milestone-$n/g; s/MILESTONE_NUMBER/$n/g; s#IMPLEMENT_HANDOFF_PATH#$(sed_repl "$(phase_handoff_path "$n" implement)")#g; s#PLAN_PATH#$(sed_repl "$plan")#g" "$tpl"
  echo
  [[ "$ph" == review ]] && acceptance_declaration_block "$n"
  echo "Stop when $(phase_handoff_path "$n" "$ph") is committed as this phase's last commit, with nothing after it: the driver reads that file, not your exit, to decide whether the next phase starts."
}

phase_foreign_steps() {
  # The CE steps another phase owns that a brief (on stdin) names, one per line.
  local ph="$1" other var s text IFS=$' \t\n'
  text="$(cat)"
  for other in "${PHASE_NAMES[@]}"; do
    [[ "$other" == "$ph" ]] && continue
    var="PHASE_STEPS_$other"
    for s in ${!var}; do
      grep -Eq "(^|[^A-Za-z0-9-])$s([^A-Za-z0-9-]|\$)" <<< "$text" && echo "$s ($other)"
    done
  done
  return 0
}

phase_plan_path() {
  # The plan_path the committed plan handoff in worktree <ws> names, when it is a plain path.
  local ws="$1" n="$2" p
  p="$(git -C "$ws" show "HEAD:$(phase_handoff_path "$n" plan)" 2> /dev/null | python3 -c '
import json, sys
try:
    v = json.load(sys.stdin).get("plan_path")
    if isinstance(v, str): print(v)
except Exception: pass' 2> /dev/null || true)"
  [[ "$p" =~ ^[A-Za-z0-9._/-]+$ && "$p" != *..* ]] && echo "$p"
  return 0
}

PHASE_WHY=""; PHASE_HC=""
phase_check() {
  # phase_check <n> <phase> <since> <strict>: 0 when <phase>'s artifacts are committed on the sandbox
  # branch, read on the host from the worktree. <since>: the handoff commit must not be an ancestor
  # of it (a handoff an earlier run left is not this run's). <strict> 1: nothing committed after the
  # handoff, and for implement a clean tree; 0 when checking a predecessor before a later phase.
  # Sets PHASE_WHY (the reason, or the handoff path) and PHASE_HC (the handoff commit).
  local n="$1" ph="$2" since="${3:-}" strict="${4:-1}" ws out need_acc=0
  ws="$(sandbox_workspace "$SANDBOX")"
  [[ -n "$(acceptance_criterion_lines "$n")" ]] && need_acc=1
  # The tree is clean by the gate's own measure: SEED_PATHS never count as dirt (gate_dirty).
  local seeds="" p IFS=$' \t\n'
  local -
  set -f
  for p in ${SEED_PATHS:-}; do [[ "$p" == /* || "/$p/" == */../* ]] || seeds+="${p%/} "; done
  set +f
  out="$(python3 - "$ws" "$REPORT_DIR" "$n" "$ph" "$since" "$strict" "$need_acc" "$STRONG_LENSES" "$seeds" <<'PY' 2>&1
import json, subprocess, sys
ws, rd, n, ph, since, strict, need_acc, lenses, seeds = sys.argv[1:]
def git(*a):
    try:
        r = subprocess.run(["git", "-C", ws, *a], capture_output=True, text=True)
    except OSError as e:
        return 1, str(e)
    return r.returncode, r.stdout.strip()
def out(ok, why, hc=""):
    print("%s\t%s\t%s" % ("ok" if ok else "no", hc, why.replace("\t", " ").replace("\n", " ")))
    sys.exit(0)
def last_commit(p):
    rc, s = git("log", "-1", "--format=%H", "HEAD", "--", p)
    return s if rc == 0 else ""
def blob(p):
    rc, s = git("show", "HEAD:" + p)
    return s if rc == 0 else None
def load(p, what):
    s = blob(p)
    if s is None:
        out(False, "%s %s is not committed" % (what, p))
    try:
        return json.loads(s)
    except ValueError as e:
        out(False, "%s %s is not JSON (%s)" % (what, p, e))
def committed_file(p):
    return isinstance(p, str) and p.strip() != "" and git("cat-file", "-e", "HEAD:" + p)[0] == 0
if git("rev-parse", "-q", "--verify", "HEAD")[0]:
    out(False, "the sandbox worktree %s has no commit to read" % ws)
hp = "%s/milestone-%s-%s-handoff.json" % (rd, n, ph)
hc = last_commit(hp)
if not hc:
    out(False, "no committed handoff %s" % hp)
if since and git("merge-base", "--is-ancestor", hc, since)[0] == 0:
    out(False, "%s was last committed at %s, before this run of the phase: it did not commit its handoff" % (hp, hc[:12]))
if strict == "1":
    after = [x for x in git("rev-list", "%s..HEAD" % hc)[1].split() if x]
    if after:
        out(False, "%d commit(s) after the handoff %s (newest %s): the handoff is the phase's last commit" % (len(after), hp, after[0][:12]))
h = load(hp, "the handoff")
if not isinstance(h, dict) or str(h.get("milestone")) != n:
    out(False, "the handoff %s is not a JSON object naming milestone %s" % (hp, n))
if ph == "plan":
    pp = h.get("plan_path")
    if not committed_file(pp):
        out(False, "the plan handoff's plan_path %r is not a committed file" % (pp,))
    drc = h.get("doc_review_commit")
    if drc:
        drc = str(drc)
        if git("rev-parse", "-q", "--verify", drc + "^{commit}")[0]:
            out(False, "the plan handoff's doc_review_commit %s is not a commit" % drc)
        if git("merge-base", "--is-ancestor", drc, "HEAD")[0]:
            out(False, "the plan handoff's doc_review_commit %s is not on this branch" % drc)
    elif h.get("no_corrections") is not True:
        out(False, "the plan handoff names neither doc_review_commit nor no_corrections: true")
elif ph == "implement":
    php = "%s/milestone-%s-plan-handoff.json" % (rd, n)
    phc = last_commit(php)
    if not phc:
        out(False, "no committed plan handoff %s" % php)
    changed = [c for c in git("diff", "--name-only", phc, hc)[1].splitlines() if c and c != hp]
    if not changed:
        out(False, "no commit after the plan handoff changes anything but the implement handoff")
    if strict == "1":
        dirty = git("status", "--porcelain", "--", ".", *[":(top,exclude)" + x for x in seeds.split()])[1].splitlines()
        if dirty:
            out(False, "the tree is not clean (%d path(s), first: %s)" % (len(dirty), dirty[0].strip()))
    ud = h.get("units_done")
    if not isinstance(ud, list) or not ud or not all(isinstance(u, str) and u.strip() for u in ud):
        out(False, "the implement handoff names no units_done")
    sm = h.get("simplify")
    if not isinstance(sm, str) or not sm.strip():
        out(False, "the implement handoff states no simplify outcome")
elif ph == "review":
    rp = "%s/milestone-%s.md" % (rd, n)
    s = blob(rp)
    if not s or not s.strip():
        out(False, "the report %s is not committed, or is empty" % rp)
    resp = "%s/milestone-%s-residuals.json" % (rd, n)
    r = load(resp, "the residuals file")
    if not isinstance(r, dict) or str(r.get("milestone")) != n or not isinstance(r.get("residuals"), list):
        out(False, "%s is not {\"schema\": 1, \"milestone\": %s, \"residuals\": [...]}" % (resp, n))
    for i, e in enumerate(r["residuals"], 1):
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"].strip() \
                or not isinstance(e.get("paths"), list):
            out(False, "residual %d of %s has no id or no paths list" % (i, resp))
    if need_acc == "1":
        ap = "%s/milestone-%s-acceptance.json" % (rd, n)
        a = load(ap, "the acceptance declaration")
        if not isinstance(a, dict) or str(a.get("milestone")) != n or not isinstance(a.get("criteria"), list):
            out(False, "%s is not {\"schema\": 1, \"milestone\": %s, \"criteria\": [...]}" % (ap, n))
    for lens in lenses.split():
        lp = "%s/milestone-%s-review/%s.json" % (rd, n, lens)
        v = load(lp, "the %s reviewer's result" % lens)
        if not isinstance(v, dict) or v.get("lens") != lens or not isinstance(v.get("findings"), list):
            out(False, "%s is not {\"lens\": \"%s\", \"findings\": [...]}" % (lp, lens))
    le, nr = h.get("learnings"), h.get("no_learnings_reason")
    if isinstance(le, list) and le:
        for p in le:
            if not committed_file(p):
                out(False, "the review handoff's learning %r is not a committed file" % (p,))
    elif not (isinstance(nr, str) and nr.strip()):
        out(False, "the review handoff names no learnings and no no_learnings_reason")
out(True, hp, hc)
PY
)" || true
  PHASE_HC=""; PHASE_WHY="$out"
  if [[ "$out" == ok$'\t'* ]]; then
    out="${out#ok$'\t'}"; PHASE_HC="${out%%$'\t'*}"; PHASE_WHY="${out#*$'\t'}"; return 0
  fi
  [[ "$out" == no$'\t'* ]] && { out="${out#no$'\t'}"; PHASE_WHY="${out#*$'\t'}"; }
  [[ -n "$PHASE_WHY" ]] || PHASE_WHY="the artifact check printed nothing"
  return 1
}

phase_sessions() {
  # phase_sessions <sandbox>: one line per session a phase line names for <sandbox>, oldest last
  # appearance first: "<phase> <session> <model> <result> <ran> <milestone>". <result> is the
  # session's last result; <ran> is 1 when its process got past admission (a done or incomplete
  # line, or a started line no not-admitted line answered: a unit killed mid-phase).
  [[ -f "$CHAIN" ]] || return 0
  awk -v sb="$1" '
    $1 == "phase" {
      split("", v); for (i = 3; i <= NF; i++) { split($i, kv, "="); v[kv[1]] = substr($i, length(kv[1]) + 2) }
      if (v["sandbox"] != sb || v["session"] == "") next
      s = v["session"]; ln++
      name[s] = $2; last[s] = ln; res[s] = v["result"]; ms[s] = v["milestone"]
      if (v["model"] != "") model[s] = v["model"]
      if (v["result"] == "started") pend[s] = 1
      else if (v["result"] == "not-admitted") pend[s] = 0
      else { ran[s] = 1; pend[s] = 0 }
    }
    END {
      for (s in last) printf "%d %s %s %s %s %d %s\n", last[s], name[s], s, (model[s] == "" ? "-" : model[s]), res[s], (ran[s] || pend[s]) ? 1 : 0, ms[s]
    }' "$CHAIN" | sort -n | cut -d' ' -f2-
}

PL_NAME=""; PL_SID=""; PL_MODEL=""; PL_RESULT=""; PL_N=""
phase_last() {
  # The newest phase line for sandbox <id>: PL_NAME, PL_SID, PL_MODEL, PL_RESULT, PL_N (empty when none).
  local l; PL_NAME=""; PL_SID=""; PL_MODEL=""; PL_RESULT=""; PL_N=""
  l="$(phase_sessions "$1" | tail -n 1)"
  [[ -n "$l" ]] || return 0
  IFS=' ' read -r PL_NAME PL_SID PL_MODEL PL_RESULT _ PL_N <<< "$l"   # status and resume run under IFS=tab
  [[ "$PL_MODEL" == - ]] && PL_MODEL=""
  return 0
}

PS_SID=""; PS_NAME=""
phase_session_to_resume() {
  # phase_session_to_resume <sandbox> [phase]: PS_SID, the newest session of <phase> (any phase when
  # omitted) whose process ran, so `claude --resume` finds its transcript; PS_NAME its phase.
  local l; PS_SID=""; PS_NAME=""
  l="$(phase_sessions "$1" | awk -v ph="${2:-}" '(ph == "" || $1 == ph) && $5 == 1' | tail -n 1)"
  [[ -n "$l" ]] || return 0
  PS_NAME="${l%% *}"; l="${l#* }"; PS_SID="${l%% *}"
  return 0
}

phase_opts() {
  # PHASE_OPTS for <phase> of milestone <n>, with a --model or --effort the unit was given filling
  # what the phase keys leave unset.
  local i has_m=0 has_e=0
  resolve_phase_opts "$1" "$2"
  for ((i = 0; i < ${#PHASE_OPTS[@]}; i++)); do
    [[ "${PHASE_OPTS[i]}" == --model ]] && has_m=1
    [[ "${PHASE_OPTS[i]}" == --effort ]] && has_e=1
  done
  for ((i = 0; i < ${#AGENT_OPTS[@]}; i += 2)); do
    case "${AGENT_OPTS[i]}" in
      --model) (( has_m )) || PHASE_OPTS+=(--model "${AGENT_OPTS[i + 1]}") ;;
      --effort) (( has_e )) || PHASE_OPTS+=(--effort "${AGENT_OPTS[i + 1]}") ;;
    esac
  done
  return 0
}

phase_from_command() { printf '%s %s --sandbox %s --from-phase %s' "$SELF" "$1" "$SANDBOX" "$2"; }

run_phase() {
  # run_phase <n> <phase> [resume]: one phase as its own enter. Fresh: a new session id and the
  # phase's brief. resume: `claude --resume` on the phase's newest session that ran, with a short
  # prompt, keeping its context; fresh when it has none. Returns 0 done, 1 incomplete, 3 not admitted.
  local n="$1" ph="$2" resume="${3:-}" ws before since="" sid model_id rc=0 plan="" prompt t fp
  local claude_id=()
  ws="$(sandbox_workspace "$SANDBOX")"
  before="$(git -C "$ws" rev-parse -q --verify HEAD 2> /dev/null || true)"
  phase_opts "$ph" "$n"
  model_id="$(opts_model_id "${PHASE_OPTS[@]}")"
  t="$(phase_timeout "$ph" "$n")"
  [[ "$ph" != plan ]] && plan="$(phase_plan_path "$ws" "$n")"
  PS_SID=""
  [[ -n "$resume" ]] && phase_session_to_resume "$SANDBOX" "$ph"
  if [[ -n "$PS_SID" ]]; then
    sid="$PS_SID"; claude_id=(--resume "$sid")
    # A resumed phase's handoff has to be newer than its predecessor's, not than HEAD now: the
    # session may have committed work before it died.
    case "$ph" in
      implement) phase_check "$n" plan "" 0 && since="$PHASE_HC" ;;
      review) phase_check "$n" implement "" 0 && since="$PHASE_HC" ;;
    esac
    prompt="Your $ph phase of milestone $n ended before the driver found its handoff committed. Continue that phase from where it stopped: read git status and git log first, finish the steps this phase owns, commit every change, and commit $(phase_handoff_path "$n" "$ph") last, with nothing after it. Do only this phase's steps: the phases after it run as their own processes."
    fp="$LOGS/milestone-$n-$ph.resume.prompt"
    printf '%s\n' "$prompt" > "$fp"
    log "milestone $n: resuming the $ph phase's session $sid by id"
  else
    sid="$(new_session_id)"; claude_id=(--session-id "$sid"); since="$before"
    fp="$LOGS/milestone-$n-$ph.prompt"
    phase_brief "$n" "$ph" "$plan" > "$fp"
    prompt="$(cat "$fp")"
    local foreign; foreign="$(phase_foreign_steps "$ph" < "$fp" | paste -sd, - | sed 's/,/, /g')"
    [[ -z "$foreign" ]] || log "milestone $n: warning: the $ph brief names $foreign, owned by another phase (from the notes or the standing rules); $fp"
  fi
  unit_model_check "$n" "$ph phase" "${PHASE_OPTS[@]}"
  phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" started
  sandbox_call "$LOGS/milestone-$n-$ph.log" enter "$SANDBOX" --timeout "$t" "${RES[@]}" "${TAGS[@]}" --json -- \
    claude --dangerously-skip-permissions --output-format text "${claude_id[@]}" "${PHASE_OPTS[@]}" -p "$prompt" || rc=$?
  if (( rc == 3 && ADMISSION_REFUSED )); then
    phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" not-admitted
    log "milestone $n: not admitted; unit stops at the $ph phase, before any later phase and the gate. When admission allows:"
    log "  $(phase_from_command "$n" "$ph")"
    return 3
  fi
  (( rc )) && log "milestone $n: claude exited $rc in the $ph phase; its handoff, not the exit, decides"
  if phase_check "$n" "$ph" "$since" 1; then
    phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" done
    log "milestone $n: $ph phase done: $PHASE_WHY at ${PHASE_HC:0:12}"
    return 0
  fi
  phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" incomplete
  log "milestone $n: the $ph phase is incomplete: $PHASE_WHY. Unit stops: no later phase and no gate. Resume it:"
  log "  $(phase_from_command "$n" "$ph")"
  return 1
}

run_chain() {
  # run_chain <n> <from> [resume] <post-turn gate selection>: the phases from <from> in order, each
  # started only when the one before it is done, then the gate once. <resume> resumes <from>'s own
  # session; the phases after it always start fresh.
  local n="$1" from="$2" resume="$3" select="$4" ph prev="" on=0 rc=0
  for ph in "${PHASE_NAMES[@]}"; do
    if (( ! on )); then
      if [[ "$ph" != "$from" ]]; then prev="$ph"; continue; fi
      on=1
      if [[ -n "$prev" ]] && ! phase_check "$n" "$prev" "" 0; then
        log "milestone $n: the $ph phase cannot start: the $prev phase is not done ($PHASE_WHY). Unit stops. Resume that phase:"
        log "  $(phase_from_command "$n" "$prev")"
        return 1
      fi
      run_phase "$n" "$ph" "$resume" || return $?
    else
      run_phase "$n" "$ph" || return $?
    fi
  done
  run_gate "$n" "$select" || return $?
  log "milestone $n done: $(date -Is). Branch agent-sandbox/$SANDBOX holds the work."
}

# ---------------------------------------------------------------- the unit's body
sandbox_gate_selection() {
  # SANDBOX_GATE_STEPS_<n>, then SANDBOX_GATE_STEPS (names, space or comma separated) as a
  # selection for the post-turn gate; empty means every step. Unknown names die here, before a
  # turn is spent on them. `--gate` never reads this: one full gate per milestone stays available
  # on demand (R36).
  #
  # Per milestone because the cheap loop has to cover what that milestone can break. A web
  # milestone whose post-turn gate runs only the engine and component suites gets no browser
  # feedback at all, so a browser failure is first seen at the integration gate -- the most
  # expensive place to find one, and the one that blocks every milestone queued behind its lane.
  local raw names=() s found k
  raw="$(resolve_override SANDBOX_GATE_STEPS "$1")"
  raw="${raw//,/ }"
  [[ -n "${raw// /}" ]] || { echo ""; return 0; }
  read -r -a names <<< "$raw"
  for s in "${names[@]}"; do
    found=0
    for k in "${!ST_NAME[@]}"; do [[ "${ST_NAME[k]}" != "$s" ]] || found=1; done
    (( found )) || die "SANDBOX_GATE_STEPS names no gate step '$s' (the steps: ${ST_NAME[*]})"
  done
  echo "${names[*]}"
}

# R10. The one route that records a gate failure as a finding. budget_state counts failed_gates as a
# UNION of two events:
#     integrate result=fail with a failed_step   OR   finding stage=gate titled "gate FAIL ..."
# so a route that already writes an integrate event must not also write the finding: the same failure
# would be counted twice. On milestone 11 that would have made its four failures read as eight against
# a limit of three and escalated it after its second real failure. The sandbox post-turn gate writes no
# integrate event, so there the finding is the only record of the failure and must be written.
#
# This is a guard, not a filter to relax: adding GATE_FINDING_ROUTE members, or calling this from
# do_integrate's gate, is what doubles the count. Read budget_state (grep for fg_ev) before changing it.
GATE_FINDING_ROUTE=sandbox
emit_gate_failure_finding() {
  # emit_gate_failure_finding <n> <route> <step> <bundle-relative-path> <detail>
  local n="$1" route="$2" step="$3" bundle="$4" detail="$5"
  if [[ "$route" != "$GATE_FINDING_ROUTE" ]]; then
    log "  no gate FAIL finding on the $route route: its integrate event already records this failure (R10)"
    return 0
  fi
  [[ -n "$bundle" ]] || return 0
  emit_event finding "$n" "$(json_obj stage=gate raised_stage=gate confirmation=executable step="$step" bundle="$bundle" \
    title="gate FAIL milestone $n at ${step:-gate} ($bundle)" detail="$detail")"
}

run_gate() {
  # A milestone's own sandbox: identity, dirt and the report read on the host from its
  # worktree, each step through its own enter. <select> (step names, space separated) limits the
  # run; the rest are recorded "not run: not selected", which no delivery guard accepts.
  local n="$1" select="${2-}" ws sha rc=0
  require_gate
  ws="$(sandbox_workspace "$SANDBOX")"
  sha="$(git -C "$ws" rev-parse --verify -q HEAD 2> /dev/null || true)"
  if [[ ! -d "$ws" || -z "$sha" ]]; then
    log "milestone $n: gate FAILED: cannot read the gated commit in $ws; no step ran; unit stops"; return 1
  fi
  [[ -z "$select" ]] || log "milestone $n: post-turn gate limited by SANDBOX_GATE_STEPS to: $select"
  GATE_SELECT="$select"
  gate_run sandbox "$n" "$ws" "$sha" "$SANDBOX" || rc=$?
  GATE_SELECT=""
  if (( GATE_ADMISSION )); then log "milestone $n: gate not admitted; unit stops"; return 3; fi
  if (( rc == 0 )); then log "milestone $n: gate passed $(date -Is)"; return 0; fi
  log "milestone $n: gate FAILED (exit $rc${GATE_FAILED_STEP:+, at $GATE_FAILED_STEP}), see ${GATE_BUNDLE:-$LOGS} and the sandbox transcript; unit stops"
  emit_gate_failure_finding "$n" sandbox "$GATE_FAILED_STEP" "${GATE_BUNDLE#"$REPO"/}" \
    "sandbox gate exit $rc; counted by the failed_gates budget"
  return 1
}

unit_models_check() {
  # Every model this unit's claude launches will use, checked before a sandbox is made or entered:
  # the --continue turn's, else each phase of the chain from --from-phase (from plan when fresh).
  # The gate-only unit runs no model.
  local n="$1" ph on=0
  if [[ -n "$CONTINUE" ]]; then
    phase_session_to_resume "$SANDBOX"
    if [[ -z "$PS_SID" || "$PS_NAME" == single ]]; then unit_model_check "$n" "--continue turn" "${AGENT_OPTS[@]}"
    else phase_opts "$PS_NAME" "$n"; unit_model_check "$n" "$PS_NAME phase" "${PHASE_OPTS[@]}"; fi
    return 0
  fi
  (( GATE_ONLY )) && return 0
  for ph in "${PHASE_NAMES[@]}"; do
    [[ "$ph" == "${FROM_PHASE:-plan}" ]] && on=1
    (( on )) && { phase_opts "$ph" "$n"; unit_model_check "$n" "$ph phase" "${PHASE_OPTS[@]}"; }
  done
  return 0
}

inside_body() {
  local n="$INSIDE" rc=0
  UNIT="${UNIT:-${MILESTONE_UNIT:-untracked}}"
  ((${#TAGS[@]})) || TAGS=(--tag "unit=$UNIT" --tag "milestone=$n" --tag "lane=$(resolve_lane "$n")")
  unit_models_check "$n"
  # Fail before a sandbox or a turn is spent when the milestone could never be gated.
  local post_turn=""
  if [[ -z "$CONTINUE" ]]; then
    require_gate
    post_turn="$(sandbox_gate_selection "$n")" || exit 2
  fi

  if [[ -n "$CONTINUE" ]]; then
    # A follow-up turn in the sandbox's last conversation: owner actions done, a correction from
    # another milestone, a reading to re-take, a fix after a failed gate. No gate; the supervisor
    # reads the transcript and decides. It resumes the newest phase session that ran by its id, on
    # that phase's model, never `-c`: after a phase split the newest session is not necessarily the
    # one meant (KTD3). After a chain that is the review session, which is what a finishing turn
    # after a failed gate needs. A sandbox with no phase line (a run from before them) keeps -c.
    [[ -n "$SANDBOX" ]] || die "--continue needs --sandbox ID"
    local stamp; stamp="$(date +%Y%m%dT%H%M%S)"
    log "=== continue in $SANDBOX (unit $UNIT): $(date -Is) ==="
    phase_session_to_resume "$SANDBOX"
    if [[ -z "$PS_SID" ]]; then
      unit_model_check "$n" "--continue turn" "${AGENT_OPTS[@]}"
      sandbox_call "$LOGS/continue-$stamp.log" enter "$SANDBOX" --timeout "$TIMEOUT" "${RES[@]}" "${TAGS[@]}" --json -- \
        claude --dangerously-skip-permissions --output-format text "${AGENT_OPTS[@]}" -c -p "$CONTINUE" || rc=$?
      (( rc == 3 && ADMISSION_REFUSED )) && { log "continue: not admitted; unit stops"; return 3; }
    else
      local ph="$PS_NAME" sid="$PS_SID" model_id
      if [[ "$ph" == single ]]; then PHASE_OPTS=("${AGENT_OPTS[@]}"); else phase_opts "$ph" "$n"; fi
      model_id="$(opts_model_id "${PHASE_OPTS[@]}")"
      log "continue: resuming the $ph session $sid by id"
      unit_model_check "$n" "$ph phase" "${PHASE_OPTS[@]}"
      phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" started
      sandbox_call "$LOGS/continue-$stamp.log" enter "$SANDBOX" --timeout "$TIMEOUT" "${RES[@]}" "${TAGS[@]}" --json -- \
        claude --dangerously-skip-permissions --output-format text --resume "$sid" "${PHASE_OPTS[@]}" -p "$CONTINUE" || rc=$?
      if (( rc == 3 && ADMISSION_REFUSED )); then
        phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" not-admitted
        log "continue: not admitted; unit stops"; return 3
      fi
      # A turn resumed into a phase session is done only when that phase's artifacts are committed,
      # never by its exit alone (KTD4). The check is the loose one a --from-phase predecessor gets
      # (no <since>, not strict): a finishing turn legitimately commits fixes after the handoff (after
      # a failed gate, say), which the strict check would count against it. A "single" session has
      # no artifact contract: its exit is all there is to record.
      if (( rc )); then phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" incomplete
      elif [[ "$ph" == single ]] || phase_check "$n" "$ph" "" 0; then phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" done
      else
        phase_line "$ph" "$n" "$SANDBOX" "$sid" "$model_id" incomplete
        log "continue: the $ph phase is still incomplete after the turn: $PHASE_WHY. Resume it:"
        log "  $(phase_from_command "$n" "$ph")"
      fi
    fi
    (( rc )) && log "continue: claude exited $rc"
    log "continue done $(date -Is): $LOGS/continue-$stamp.log"
    return 0
  fi

  if (( GATE_ONLY )); then
    [[ -n "$SANDBOX" ]] || die "--gate needs --sandbox ID"
    log "=== gate only, milestone $n in $SANDBOX (unit $UNIT): $(date -Is) ==="
    run_gate "$n"
    return
  fi

  if [[ -n "$FROM_PHASE" ]]; then
    # A phase-scoped relaunch (KTD3, KTD7): that phase's own session resumed by id on its model, then
    # the phases after it and the gate. The header carries the phase after the closing "===", where
    # grade.py's RE_CONTINUE (not end-anchored) still reads the line as it always has.
    [[ -n "$SANDBOX" ]] || die "--from-phase needs --sandbox ID"
    log "=== continue in $SANDBOX (unit $UNIT): $(date -Is) === phase=$FROM_PHASE"
    run_chain "$n" "$FROM_PHASE" resume "$post_turn"
    return
  fi

  if [[ -z "$SANDBOX" ]]; then
    # A fresh worktree, seeded with whatever the sandbox config lists. Created inside
    # the unit so its admission (and any wait) is visible in status, not blocking the caller.
    # One log per creation: two units starting together must not read each other's id.
    local created; created="$LOGS/create-$n-$(date +%Y%m%dT%H%M%S).log"
    sandbox_call "$created" run "$REPO" --new "${RES[@]}" "${TAGS[@]}" --json -- true || rc=$?
    (( rc == 3 && ADMISSION_REFUSED )) && { log "milestone $n: sandbox creation not admitted; unit stops"; return 3; }
    # The id comes from the result JSON, else the create log's own "workspace
    # preserved" line. Never pick the newest worktree by mtime: a running agent keeps
    # its worktree newer than a freshly created one.
    SANDBOX="$(json_sandbox_id "$created")"
    [[ -n "$SANDBOX" ]] || SANDBOX="$(sed -n 's#.*workspace preserved: .*/worktrees/\([^/ ]*\).*#\1#p' "$created" | tail -1)"
    [[ -n "$SANDBOX" ]] || { log "could not read the new sandbox id from $created (agent-sandbox exit $rc)"; return 1; }
    log "sandbox: $SANDBOX"
    rc=0
  fi

  log "=== milestone $n in $SANDBOX (unit $UNIT): $(date -Is) ==="
  run_chain "$n" plan "" "$post_turn"
}

# ---------------------------------------------------------------- launch
launch_unit() {
  # kind: milestone | continue | gate. The body is this script under --inside.
  local kind="$1" n="$2" max t g stamp unit out lane
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
  t="$(to_seconds "$TIMEOUT")"; g="$(to_seconds "$GATE_TIMEOUT")"
  # One unit per attempt (KTD2): a milestone's three phases, or a --from-phase relaunch's remaining
  # ones, run inside it, so its ceiling is their timeouts, the gate and five minutes.
  case "$kind" in
    milestone) max=$(( $(phase_runtime_seconds "$n" plan) + g + 300 )) ;;
    continue)  if [[ -n "$FROM_PHASE" ]]; then max=$(( $(phase_runtime_seconds "$n" "$FROM_PHASE") + g + 300 ))
               else max=$(( t + 300 )); fi ;;
    gate)      max=$(( g + 300 )) ;;
  esac
  stamp="$(date +%Y%m%dT%H%M%S)"
  unit="milestone-$(printf '%s' "$PROJECT" | tr -c 'A-Za-z0-9_.-' '-')-$n-$stamp"
  out="$LOGS/unit-$unit.out"
  resolve_resources "$n"
  # A phase-scoped relaunch keeps AGENT_OPTS as the base MODEL_N/MODEL resolution: every phase in the
  # unit resolves its own chain, and phase_opts falls back to AGENT_OPTS, so a later phase must never
  # inherit the resumed phase's keys. The resumed phase's model rides under --phase-model, which the
  # unit ignores, so the unit's argv still shows what it resumes on.
  local shown_model=() i
  if [[ -n "$FROM_PHASE" ]]; then
    phase_opts "$FROM_PHASE" "$n"
    for ((i = 0; i < ${#PHASE_OPTS[@]}; i += 2)); do
      [[ "${PHASE_OPTS[i]}" == --model ]] && shown_model=(--phase-model "${PHASE_OPTS[i + 1]}")
    done
  fi
  lane="$(resolve_lane "$n")"

  local inner=("$SELF" --inside "$n" --unit "$unit" "${RES[@]}" "${AGENT_OPTS[@]}" "${shown_model[@]}" --tag "unit=$unit" --tag "milestone=$n" --tag "lane=$lane")
  [[ -n "$SANDBOX" ]] && inner+=(--sandbox "$SANDBOX")
  (( DEPLOY )) && inner+=(--deploy)
  [[ -n "$NOTE" ]] && inner+=(--note "$NOTE")
  [[ "$kind" == continue && -z "$FROM_PHASE" ]] && inner+=(--continue "$CONTINUE")
  [[ -n "$FROM_PHASE" ]] && inner+=(--from-phase "$FROM_PHASE")
  [[ "$kind" == gate ]] && inner+=(--gate)

  local cmd=(systemd-run --user --collect "--unit=$unit"
    "--property=RuntimeMaxSec=$max"
    "--property=StandardOutput=append:$out" "--property=StandardError=append:$out"
    "--working-directory=$REPO"
    "--setenv=PATH=$PATH" "--setenv=HOME=$HOME" "--setenv=MILESTONE_UNIT=$unit")
  local v
  for v in $(compgen -e | grep -E '^(AGENT_SANDBOX_|LANG$|LC_ALL$)' || true); do cmd+=("--setenv=$v=${!v}"); done
  cmd+=(-- "${inner[@]}")

  # The host check, before every launch rather than once per session: a red host disk, memory log
  # or vhdx row means no launch, and a launch that gets past a stale check can take the VM down.
  # It takes about a second, so it runs every time and nothing has to remember it.
  local drc=0 dout
  dout="$(agent-sandbox doctor --quick 2>&1)" || drc=$?
  if (( drc )); then
    log "refused: agent-sandbox doctor --quick exited $drc before the $kind launch of milestone $n; nothing launched. Fix or escalate the failing rows:"
    grep -E '^\[(FAIL|ERROR)\]' <<< "$dout" | tee -a "$CHAIN" || printf '%s\n' "$dout" | tail -n 20 | tee -a "$CHAIN"
    exit 2
  fi
  # Beside it, the host's own config: a value naming dead infrastructure refuses (KTD10).
  drift_check || { log "refused: before the $kind launch of milestone $n: $DRIFT_WHY; nothing launched"; exit 2; }

  # A --from-phase relaunch is a continue launch, counted by budget_state and grade.py exactly as one;
  # its phase rides after the closing "===", where neither side's pattern (not end-anchored) looks.
  log "=== launch $kind $n${SANDBOX:+ in $SANDBOX} as $unit: $(date -Is) ===${FROM_PHASE:+ phase=$FROM_PHASE}"
  local rc=0
  "${cmd[@]}" || rc=$?
  (( rc )) && { log "systemd-run refused $unit (exit $rc); nothing launched"; exit 1; }
  log "unit: $unit (RuntimeMaxSec=$max${RES[*]:+, ${RES[*]}})"
  log "unit log: $out"
  echo "watch: systemctl --user status $unit   |   $(basename "$SELF") status"
}

# ---------------------------------------------------------------- status and resume
UNITS_UP=""
load_units() {
  UNITS_UP=" $(systemctl --user list-units --plain --no-legend 'milestone-*' 2>/dev/null | awk '{print $1}' | sed 's/\.service$//' | tr '\n' ' ' || true) "
}

project_rows() {
  # agent-sandbox status --json, this project's sandboxes only (worktree basename or
  # branch `agent-sandbox/<project>-<hash>`), one TSV line each:
  # id state newest_status evidence container off_start off_end unit milestone workspace branch stdout
  local js re
  js="$(agent-sandbox status --json)" || die "agent-sandbox status --json failed"
  re="^$(printf '%s' "$PROJECT" | sed 's/[.[\*^$]/\\&/g')-[0-9a-f]+$"
  if have_jq; then
    printf '%s' "$js" | jq -r --arg re "$re" '
      def s: if . == null then "-" else tostring end;
      .[] | select((((.workspace // "") | split("/") | last) | test($re))
                   or ((.branch // "") | ltrimstr("agent-sandbox/") | test($re)))
      | [.sandbox_id, .state, (.newest.status|s), (.newest.evidence|s), (.newest.container|s),
         (.newest.stdout_offset_start|s), (.newest.stdout_offset_end|s),
         (.tags.unit|s), (.tags.milestone|s), (.workspace|s), (.branch|s), (.logs.stdout|s)]
      | map(gsub("[\t\n]"; " ")) | @tsv'
  else
    printf '%s' "$js" | python3 -c '
import json, re, sys
rx = re.compile(sys.argv[1])
def s(v): return "-" if v is None else str(v).replace("\t", " ").replace("\n", " ")
for r in json.load(sys.stdin):
    ws = (r.get("workspace") or "").rstrip("/").split("/")[-1]
    br = (r.get("branch") or "")
    br = br[len("agent-sandbox/"):] if br.startswith("agent-sandbox/") else br
    if not (rx.search(ws) or rx.search(br)): continue
    n = r.get("newest") or {}; t = r.get("tags") or {}; lg = r.get("logs") or {}
    print("\t".join(s(x) for x in [r.get("sandbox_id"), r.get("state"), n.get("status"), n.get("evidence"),
          n.get("container"), n.get("stdout_offset_start"), n.get("stdout_offset_end"),
          t.get("unit"), t.get("milestone"), r.get("workspace"), r.get("branch"), lg.get("stdout")]))' "$re"
  fi
}

auth_failure_streak() {
  # auth_failure_streak <stdout.log>: how many of the newest consecutive `claude` turns ended in
  # a 401, counting back from the newest. 0 when the newest turn did not.
  #
  # This is what makes automatic recovery safe to leave running. One revoked turn means the host
  # re-authenticated while an agent held the old token, which is recoverable: a fresh turn reads
  # the bind-mounted credentials file and gets the new one. Two in a row means the fresh turn was
  # refused as well, so the owner is genuinely signed out, and retrying would only spend a model
  # run to be refused again. The count is read from the run record, so the rule needs no state.
  local f="$1" rj
  rj="$(dirname "$f")/run.json"
  [[ -f "$rj" && -f "$f" ]] || { echo 0; return 0; }
  python3 - "$rj" "$f" <<'PY2'
import json, re, sys
try:
    cs = json.load(open(sys.argv[1])).get("containers") or []
    data = open(sys.argv[2], "rb").read()
except Exception:
    print(0); sys.exit(0)
pat = re.compile(rb"(^|[^0-9])401([^0-9]|$)")
turns = [c for c in cs if (c.get("command") or [""])[0] == "claude"]
n = 0
for c in reversed(turns):
    s, e = c.get("stdout_offset_start"), c.get("stdout_offset_end")
    if not isinstance(s, int):
        break
    seg = data[s:e] if isinstance(e, int) else data[s:]
    if pat.search(seg):
        n += 1
    else:
        break
print(n)
PY2
}

agent_turn_segment() {
  # agent_turn_segment <stdout.log>: the bytes of the newest agent turn -- the last container in
  # the run record whose command is `claude` -- or nothing when there is none.
  #
  # The 401 check cannot use the newest entry alone. Every agent turn is followed by a post-turn
  # gate, and the gate is a newer entry, so the newest entry is almost always the gate. When a
  # host `/login` revoked a running agent's token, its headless `claude -p` printed exactly one
  # line -- the 401 -- as bytes 0 to 76, and the gate then appended 3,009 clean lines as later
  # entries. status read the gate's bytes, reported 401 no and labelled the dead turn
  # finished-unrecorded, for which resume prescribes running the gate rather than re-auth.
  #
  # Only an agent turn can 401: a gate runs tests and never calls the API. So the newest `claude`
  # container is the right window. It cannot be masked by a gate, and it cannot resurrect an old
  # 401 that a later, successful turn already superseded.
  local f="$1" rj offs
  rj="$(dirname "$f")/run.json"
  [[ -f "$rj" ]] || return 0
  offs="$(python3 - "$rj" <<'PY'
import json, sys
try:
    cs = json.load(open(sys.argv[1])).get("containers") or []
except Exception:
    sys.exit(0)
turns = [c for c in cs if (c.get("command") or [""])[0] == "claude"]
if turns:
    c = turns[-1]
    s, e = c.get("stdout_offset_start"), c.get("stdout_offset_end")
    print("%s %s" % ("-" if s is None else s, "-" if e is None else e))
PY
)" || return 0
  [[ -n "$offs" ]] || return 0
  log_segment "$f" "${offs% *}" "${offs#* }"
}

log_segment() {
  # The newest entry's own bytes of the sandbox stdout.log: [start, end); to EOF when
  # end is unrecorded; the last 200 lines when the record has no offsets.
  local f="$1" start="$2" end="$3"
  [[ -f "$f" ]] || return 0
  if [[ "$start" =~ ^[0-9]+$ ]]; then
    if [[ "$end" =~ ^[0-9]+$ ]] && (( end >= start )); then
      tail -c "+$(( start + 1 ))" "$f" | head -c "$(( end - start ))" || true   # head closing early is not an error
    else
      tail -c "+$(( start + 1 ))" "$f" || true
    fi
  else
    tail -n 200 "$f" || true
  fi
}

# Per-row facts, filled by judge_row.
J_LABEL=""; J_UNIT=""; J_REPORT=""; J_401=""; J_LAST=""; J_DIRTY=""
J_PHASE=""; J_PHASE_OPEN=0; J_PHASE_SID=""; J_PHASE_MODEL=""; J_PHASE_RESULT=""; J_PHASE_N=""
judge_row() {
  local id="$1" state="$2" start="$6" end="$7" unit="$8" m="$9" ws="${10}" stdout="${12}"
  J_UNIT="gone"; [[ "$unit" != "-" && "$UNITS_UP" == *" $unit "* ]] && J_UNIT="up"
  J_REPORT="-"; J_DIRTY="-"
  if [[ "$ws" != "-" && -d "$ws" ]]; then
    J_DIRTY="$(git -C "$ws" status --porcelain 2>/dev/null | wc -l | tr -d ' ' || true)"
    if [[ "$m" =~ ^[0-9]+$ ]]; then
      if [[ -n "$(git -C "$ws" log --oneline -n 1 -- "$REPORT_DIR/milestone-$m.md" 2>/dev/null)" ]]; then J_REPORT="committed"
      elif [[ -s "$ws/$REPORT_DIR/milestone-$m.md" ]]; then J_REPORT="uncommitted"
      else J_REPORT="none"; fi
    fi
  fi
  local seg aseg; seg="$(log_segment "$stdout" "$start" "$end")"
  aseg="$(agent_turn_segment "$stdout")"
  J_401="no"; printf '%s\n%s\n' "$seg" "$aseg" | grep -Eq '(^|[^0-9])401([^0-9]|$)' && J_401="yes"
  J_LAST="$(printf '%s\n' "$seg" | grep -v '^[[:space:]]*$' | tail -n 1 | cut -c1-100 || true)"   # an empty log matches nothing; not an error
  # The newest phase line chain.log holds for this sandbox (U5). A phase chain that stopped -- its last
  # phase incomplete, not admitted, or started by a unit that is gone -- is that phase's to resume,
  # never `vanished`; a 401 in it still reads auth-expired first, since only a re-login fixes that.
  phase_last "$id"
  J_PHASE=""; J_PHASE_OPEN=0; J_PHASE_SID="$PL_SID"; J_PHASE_MODEL="$PL_MODEL"; J_PHASE_RESULT="$PL_RESULT"; J_PHASE_N="$PL_N"
  phase_valid "$PL_NAME" && J_PHASE="$PL_NAME"
  if [[ -n "$J_PHASE" && ( "$state" == crashed || "$state" == finished ) ]]; then
    if [[ "$J_UNIT" == up ]]; then
      # Between phases, or in the gate after review: the unit is still working.
      [[ "$PL_RESULT" == started || "$PL_RESULT" == done ]] && { J_LABEL="running"; return 0; }
    elif [[ "$PL_RESULT" == started || "$PL_RESULT" == incomplete || "$PL_RESULT" == not-admitted ]]; then
      J_PHASE_OPEN=1
      if [[ "$J_401" == yes ]]; then J_LABEL="auth-expired"; else J_LABEL="phase-incomplete:$J_PHASE"; fi
      return 0
    fi
  fi
  case "$state" in
    running|waiting) J_LABEL="$state" ;;
    orphaned) J_LABEL="orphaned" ;;
    crashed)
      if [[ "$J_REPORT" == committed ]]; then J_LABEL="finished-unrecorded"
      elif [[ "$J_401" == yes ]]; then J_LABEL="auth-expired"
      else J_LABEL="vanished"; fi ;;
    finished)
      if [[ "$J_REPORT" == committed || ! "$m" =~ ^[0-9]+$ ]]; then J_LABEL="finished"
      elif [[ "$J_401" == yes ]]; then J_LABEL="auth-expired"
      else J_LABEL="finished-unrecorded"; fi ;;
    *) J_LABEL="$state" ;;
  esac
}

do_status() {
  load_units
  local rows; rows="$(project_rows)"
  [[ -n "$rows" ]] || { echo "no sandboxes of $PROJECT"; residual_footer; return 0; }
  printf '%-28s %-3s %-9s %-4s %-11s %-3s %-19s %s\n' "SANDBOX" "MS" "STATE" "UNIT" "REPORT" "401" "LABEL" "LAST OUTPUT"
  local IFS=$'\t' f waiting_on=()
  while read -r -a f; do
    judge_row "${f[@]}"
    printf '%-28s %-3s %-9s %-4s %-11s %-3s %-19s %s\n' "${f[0]}" "${f[8]}" "${f[1]}" "$J_UNIT" "$J_REPORT" "$J_401" "$J_LABEL" "$J_LAST"
    # A sandbox that finished and committed its report is work already done, and it is
    # invisible everywhere else: status prints it as one row among many and resume skips
    # `finished` outright. So it is named here until its milestone is delivered, because a
    # finished milestone nobody integrates blocks every milestone queued behind its lane.
    if [[ "$J_LABEL" == finished && "$J_REPORT" == committed && "${f[8]}" =~ ^[0-9]+$ ]] \
      && [[ -z "$(milestone_merged "${f[8]}")" ]]; then
      waiting_on+=("${f[8]}:${f[0]}")
    fi
  done <<< "$rows"
  local grade_py; grade_py="$(dirname "$SELF")/grade.py"
  if ((${#waiting_on[@]})); then
    local w lc
    echo
    echo "finished, awaiting integrate (${#waiting_on[@]}):"
    for w in "${waiting_on[@]}"; do
      printf '  milestone %-3s %s\n    %s integrate %s\n' "${w%%:*}" "${w#*:}" "$SELF" "${w#*:}"
      # Loop compliance (U6, KTD12), read from the transcripts before the supervisor integrates: a skipped
      # step, or one invoked without its outcome, is named here; integrate records it as a finding.
      lc="$(python3 "$grade_py" loop-check "${w%%:*}" --project "$REPO" --sandbox "${w#*:}" 2> /dev/null | tail -n 1 || true)"
      [[ -z "$lc" ]] || printf '    loop-check: %s\n' "${lc#verdict }"
    done
  fi
  residual_footer
  gate_in_flight_warning
}

residual_footer() {
  # status's count of the open residuals (U7): nothing when none is open.
  local nres; nres="$(python3 "$(dirname "$SELF")/grade.py" residuals list --count --project "$REPO" 2> /dev/null || true)"
  [[ "$nres" =~ ^[0-9]+$ && "$nres" != 0 ]] && { echo; echo "open residuals: $nres ($SELF residual list)"; }
  return 0
}

gate_in_flight_warning() {
  # An evidence bundle with no seal in chain.log is a gate still running. Say so, because a gate
  # ends by checking that HEAD and the tracked tree are what it gated: a commit or an edit made
  # while it runs refuses the delivery and spends the whole run. Three of milestone 13's five
  # integrate attempts died that way, twice on a commit and once on an uncommitted edit to
  # .milestones/config, each after the gate itself had passed.
  # evidence.json lands only at the end of a run, so a gate in progress is a bundle directory with
  # no seal yet. Recency separates that from one a crash abandoned: the directory is touched as
  # each step writes its log, so a stale bundle stops being a live warning.
  local d rel running=() now cutoff
  now="$(date +%s)"; cutoff=$((now - 3600))
  for d in "$LOGS"/evidence/*/; do
    [[ -d "$d" ]] || continue
    rel="${d#"$REPO"/}"; rel="${rel%/}"
    (( $(find "$d" -maxdepth 2 -newermt "@$cutoff" -print -quit 2> /dev/null | wc -l) )) || continue
    bundle_sealed "$rel" || running+=("$rel")
  done
  ((${#running[@]})) || return 0
  echo
  echo "gate in flight (${#running[@]}) -- leave the working tree alone until it reports:"
  for rel in "${running[@]}"; do echo "  $rel"; done
}

resume_command() {
  # Sets CMD (array) and NOTE_LINE for a judged row; CMD empty when none derives.
  local id="$1" container="$5" m="$9"
  [[ "$m" =~ ^[0-9]+$ ]] || m="$J_PHASE_N"
  local self_cmd=("$SELF"); [[ "$m" =~ ^[0-9]+$ ]] && self_cmd+=("$m")
  local where="the $J_PHASE phase (session ${J_PHASE_SID:--}, model ${J_PHASE_MODEL:-the session default})"
  CMD=(); NOTE_LINE=""
  case "$J_LABEL" in
    phase-incomplete:*)
      # The phase's own session, resumed by id on that phase's model, then the phases after it and
      # the gate: one command finishes the chain.
      NOTE_LINE="$where did not finish (last phase line: $J_PHASE_RESULT). --from-phase resumes that session by id on the $J_PHASE model, then runs the phases after it and the gate:"
      CMD=("${self_cmd[@]}" --sandbox "$id" --from-phase "$J_PHASE") ;;
    vanished)
      CMD=("${self_cmd[@]}" --sandbox "$id" --continue "The previous turn of milestone $m ended without a record: its container vanished (${4}). Read git status and git log in the worktree, finish the milestone's exit criteria, write $REPORT_DIR/milestone-$m.md and commit.") ;;
    auth-expired)
      local revoked_in=""; (( J_PHASE_OPEN )) && revoked_in=" in $where"
      NOTE_LINE="owner: the token this agent held was revoked$revoked_in (a 401 ends its segment; a host re-login does that). Log in again on the host before issuing:"
      if (( J_PHASE_OPEN )); then
        CMD=("${self_cmd[@]}" --sandbox "$id" --from-phase "$J_PHASE")
      else
        CMD=("${self_cmd[@]}" --sandbox "$id" --continue "The previous turn of milestone $m ended when its credentials were revoked (401). Read git status and git log in the worktree, finish the milestone's exit criteria, write $REPORT_DIR/milestone-$m.md and commit.")
      fi ;;
    finished-unrecorded)
      if [[ "$m" =~ ^[0-9]+$ ]]; then CMD=("$SELF" "$m" --sandbox "$id" --gate)
      else NOTE_LINE="no milestone tag on this record; run the gate by hand"; fi ;;
    orphaned)
      CMD=(bash -c "docker stop $(printf '%q' "$container") && agent-sandbox status --reconcile $(printf '%q' "$id")") ;;
  esac
}

do_resume() {
  load_units
  local rows; rows="$(project_rows)"
  [[ -n "$rows" ]] || { echo "no sandboxes of $PROJECT"; return 0; }
  local IFS=$'\t' f any=0
  while read -r -a f; do
    judge_row "${f[@]}"
    case "$J_LABEL" in running|waiting|finished) continue ;; esac
    any=1
    log "=== resume ${f[0]} (milestone ${f[8]}) $(date -Is): $J_LABEL ==="
    log "  evidence: ${f[3]}"
    log "  unit ${f[7]}: $J_UNIT; report: $J_REPORT; dirty files: $J_DIRTY; 401 in segment: $J_401"
    log "  last output: ${J_LAST:--}"
    [[ -n "$J_PHASE" ]] && log "  phase: $J_PHASE session=${J_PHASE_SID:--} model=${J_PHASE_MODEL:--} result=$J_PHASE_RESULT"
    resume_command "${f[@]}"
    [[ -n "$NOTE_LINE" ]] && log "  $NOTE_LINE"
    if ((${#CMD[@]} == 0)); then log "  no finishing command derives from this state"; continue; fi
    local q; q="$(printf '%q ' "${CMD[@]}")"
    log "  finish: (cd $(printf '%q' "$REPO") && ${q% })"
    # --auto-recover issues a finishing turn for one state only: a revoked token. Every other state
    # carries a diagnosis the supervisor has to read before acting, so it stays printed. The owner
    # cannot always avoid a re-login -- the app can sign them out -- so the recovery should not wait
    # for anyone to notice it. The streak keeps it from spending runs against a signed-out account.
    if (( AUTO_RECOVER && ! ISSUE )) && [[ "$J_LABEL" == auth-expired ]]; then
      local streak; streak="$(auth_failure_streak "${f[11]}")"
      if (( streak >= 2 )); then
        log "  auto-recover: not issued. $streak turns in a row were refused (401), so the fresh"
        log "  credentials were refused too and the owner is signed out. Log in on the host, then:"
        log "    $SELF resume --issue"
        continue
      fi
      log "  auto-recover: the host re-authenticated while this turn held the old token; issuing once $(date -Is)"
      # The issued driver writes its own chain.log lines; copying its output there as well would
      # write its launch line twice, and budget_state would count one finishing turn as two.
      local irc=0; (cd "$REPO" && "${CMD[@]}") 2>&1 || irc=$?
      (( irc == 0 )) || log "  auto-recover issue failed (exit $irc)"
      continue
    fi
    if (( ISSUE )); then
      log "  issuing $(date -Is)"
      local irc=0; (cd "$REPO" && "${CMD[@]}") 2>&1 || irc=$?   # its own lines reach chain.log once (above)
      (( irc == 0 )) || log "  issue failed (exit $irc)"
    fi
  done <<< "$rows"
  (( any )) || echo "nothing to resume: every sandbox of $PROJECT is running or finished"
  (( ISSUE )) || (( ! any )) || echo "(printed only; add --issue to run them)"
}

# ---------------------------------------------------------------- integrate
# `integrate <sandbox-id> [N]` merges agent-sandbox/<id> into the current branch, checks
# the unpushed range, gates it on the host in a temporary worktree, records STATUS.md and
# pushes. Every refusal and failure pushes nothing; after the merge it keeps the merge
# local and logs the pre-merge sha for a manual reset.
SANDBOX_ID_RE='^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$'   # agent-sandbox's own id rule
# Host metadata written beside a gate, never code: integrate's clean-tree checks ignore these paths
# (a trailing "/" is a directory). Defined once; the delivery guard reads the same list.
METADATA_ALLOWLIST=(.milestones/STATUS.md .milestones/events.jsonl .milestones/gate-steps.jsonl
  .milestones/grades.jsonl .milestones/acceptance/ .milestones/approvals/ .milestones/mutations/)
METADATA_EXCLUDES=()
for _p in "${METADATA_ALLOWLIST[@]}"; do METADATA_EXCLUDES+=(":(top,exclude)${_p%/}"); done
unset _p
STATUS_HEADER='| Milestone | Lane | Sandbox | Merged | Gate | Unmet criteria | Open blockers | Next action |'

# Defaults for the weakening scan, overridable in config. A glob with no "/" matches the
# file name; one ending in "/" matches that directory anywhere in the path; any other
# glob matches the path from the root or from any directory ("*" and "**" cross "/").
TEST_WEAKENING_PATTERN="${TEST_WEAKENING_PATTERN:-pytest\.mark\.(skip|skipif|xfail)|pytest\.(skip|xfail)\(|unittest\.(skip|expectedFailure)|\.skip\(|\.only\(|(^|[^A-Za-z0-9_.])(xit|xdescribe|xtest)\(|\.fixme\(|t\.Skip(Now|f)?\(|@Disabled|@Ignore}"
TEST_ASSERT_PATTERN="${TEST_ASSERT_PATTERN:-(^|[^A-Za-z0-9_])assert|expect\(|\.should|(^|[^A-Za-z0-9_])t\.(Error|Errorf|Fatal|Fatalf)\(|require\.[A-Z]}"
# Test definitions, deliberately narrow: a line that declares a test, not one that calls a helper.
TEST_DEF_PATTERN="${TEST_DEF_PATTERN:-(^|[^A-Za-z0-9_])(async +)?def +test|(^|[^A-Za-z0-9_])func +(Test|Benchmark|Example|Fuzz)[A-Z_]|(^|[^A-Za-z0-9_.])(it|test|describe|context)(\.[A-Za-z]+)? *\(|(^|[^A-Za-z0-9_])@Test($|[^A-Za-z0-9_])|(^|[^A-Za-z0-9_])function +test}"
TEST_GLOBS="${TEST_GLOBS:-tests/ test/ __tests__/ e2e/ test_*.py *_test.py conftest.py *.test.* *.spec.* *_test.go *Test.java *Tests.java}"
SNAPSHOT_GLOBS="${SNAPSHOT_GLOBS:-__snapshots__/ *.snap *-snapshots/}"
GATE_DEFINITION_GLOBS="${GATE_DEFINITION_GLOBS:-justfile Makefile package.json pyproject.toml pytest.ini setup.cfg tox.ini conftest.py vitest.config.* jest.config.* playwright.config.* .github/}"

path_matches() {
  # path_matches <path> <space-separated globs>
  local path="$1" glob
  local -
  set -f   # the globs are patterns, not file names to expand
  for glob in $2; do
    glob="${glob//\*\*/*}"
    if [[ "$glob" == */ ]]; then
      # shellcheck disable=SC2053
      [[ "/$path" == */$glob* ]] && return 0
    elif [[ "$glob" == */* ]]; then
      # shellcheck disable=SC2053
      [[ "$path" == $glob || "$path" == */$glob ]] && return 0
    else
      # shellcheck disable=SC2053
      [[ "${path##*/}" == $glob ]] && return 0
    fi
  done
  return 1
}

sandbox_record_field() {
  # A field (dotted path) of sandbox <id>'s record in agent-sandbox status --json; empty when
  # the record, the field or agent-sandbox itself is missing.
  local js
  js="$(agent-sandbox status --json 2> /dev/null)" || return 0
  if have_jq; then
    printf '%s' "$js" | jq -r --arg id "$1" --arg p "$2" '.[]? | select(.sandbox_id == $id) | getpath($p | split(".")) // empty' 2> /dev/null | head -n 1 || true
  else
    printf '%s' "$js" | python3 -c '
import json, sys
try:
    for r in json.load(sys.stdin):
        if r.get("sandbox_id") == sys.argv[1]:
            v = r
            for k in sys.argv[2].split("."): v = v.get(k) if isinstance(v, dict) else None
            if v not in (None, ""): print(v)
            break
except Exception: pass' "$1" "$2" 2> /dev/null || true
  fi
}

sandbox_milestone_tag() { sandbox_record_field "$1" tags.milestone; }

sandbox_workspace() {
  # Sandbox <id>'s worktree on the host: its record's workspace, else agent-sandbox's layout.
  local ws; ws="$(sandbox_record_field "$1" workspace)"
  [[ -n "$ws" ]] || ws="${AGENT_SANDBOX_HOME:-$HOME/agent-sandbox}/worktrees/$1"
  echo "$ws"
}

WEAKENING_KINDS="skip-marker removed-assert removed-test deleted-test snapshot"

weakening_hits() {
  # weakening_hits <base> [<head>, default HEAD]: "<kind> <path>" per hit in the diff <base>..<head>:
  #   skip-marker     an added line matching TEST_WEAKENING_PATTERN in a TEST_GLOBS file
  #   removed-assert  a removed line matching TEST_ASSERT_PATTERN in a TEST_GLOBS file
  #   removed-test    a removed line matching TEST_DEF_PATTERN in a TEST_GLOBS file
  #   deleted-test    a deleted TEST_GLOBS file
  #   snapshot        a modified or deleted SNAPSHOT_GLOBS file (a new baseline is not a change)
  #   gate-config     an added, modified or deleted GATE_DEFINITION_GLOBS file (the runner's
  #                   config or the gate recipe can narrow the suite without touching a test), or a
  #                   path a step command, GATE_SETUP or GATE_ENV names as a word (gate_named_paths)
  # The line checks are limited to test files so application code (an iterator's .skip(,
  # a production assert) and the report quoting a marker are not hits. A modified existing test
  # file is a hit only through one of these signals: a file that only gains tests and assertions
  # is no hit, because approving changes that weaken nothing trains the owner to approve on sight.
  # Fails closed: a git or reader error prints "error: <why>" as the last line and returns 1, so
  # no caller can read a failed scan as a scan with no hits.
  local base="$1" head="${2:-HEAD}" status path body removed named names rc=0 i
  local entries=()
  if ! git rev-parse --verify -q "$base^{commit}" > /dev/null; then echo "error: the scan base '$base' does not resolve to a commit"; return 1; fi
  if ! git rev-parse --verify -q "$head^{commit}" > /dev/null; then echo "error: the scan head '$head' does not resolve to a commit"; return 1; fi
  named="$(gate_named_paths)" || { echo "error: could not read the paths the gate commands name"; return 1; }
  names="$(mktemp "${TMPDIR:-/tmp}/scan-names.XXXXXX")" || { echo "error: could not create a temporary file"; return 1; }
  git -c core.quotePath=false diff --no-renames --name-status -z "$base" "$head" > "$names" || rc=$?
  if (( rc )); then rm -f "$names"; echo "error: git diff --name-status ${base:0:12} ${head:0:12} failed (exit $rc)"; return 1; fi
  mapfile -d '' -t entries < "$names" || rc=$?
  rm -f "$names"
  if (( rc )) || (( ${#entries[@]} % 2 )); then echo "error: could not read the name-status list of ${base:0:12}..${head:0:12}"; return 1; fi
  for (( i = 0; i < ${#entries[@]}; i += 2 )); do
    status="${entries[i]}"; path="${entries[i + 1]}"
    if path_matches "$path" "$SNAPSHOT_GLOBS" && [[ "$status" != A ]]; then
      echo "snapshot $path"
    fi
    if path_matches "$path" "$GATE_DEFINITION_GLOBS" || grep -qxF -- "$path" <<< "$named"; then echo "gate-config $path"; fi
    path_matches "$path" "$TEST_GLOBS" || continue
    if [[ "$status" == D ]]; then echo "deleted-test $path"; continue; fi
    rc=0
    body="$(git -c core.quotePath=false diff --no-color --no-ext-diff --no-renames --unified=0 "$base" "$head" -- ":(literal)$path" \
      | awk '/^@@/ { b = 1; next } /^diff --git / { b = 0 } b')" || rc=$?
    if (( rc )); then echo "error: git diff of $path between ${base:0:12} and ${head:0:12} failed (exit $rc)"; return 1; fi
    # grep reads a here-string, never a pipe: `sed | grep -q` under pipefail fails when grep
    # exits at its first match while sed still writes, which hides a hit in a large diff.
    if grep -Eq -- "$TEST_WEAKENING_PATTERN" <<< "$(sed -n 's/^+//p' <<< "$body")"; then echo "skip-marker $path"; fi
    removed="$(sed -n 's/^-//p' <<< "$body")"
    if grep -Eq -- "$TEST_ASSERT_PATTERN" <<< "$removed"; then echo "removed-assert $path"; fi
    if grep -Eq -- "$TEST_DEF_PATTERN" <<< "$removed"; then echo "removed-test $path"; fi
  done
}

path_blob() {
  # path_blob <commit> <path>: the object id <path> has at <commit>, "none" when it is absent.
  # Returns 1 on a git error, never "none".
  local out line meta p
  out="$(GIT_LITERAL_PATHSPECS=1 git ls-tree --full-tree -z "$1" -- "$2" | tr '\0' '\n')" || return 1
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    meta="${line%%$'\t'*}"; p="${line#*$'\t'}"
    if [[ "$p" == "$2" ]]; then
      read -r _ _ p <<< "$meta"
      [[ "$p" =~ ^[0-9a-f]{40,64}$ ]] || return 1
      echo "$p"; return 0
    fi
  done <<< "$out"
  echo none
}

# ---- owner approvals (R31): .milestones/approvals/N.md, written only by `approve`
# One entry per line, every field present, "-" where a field does not apply:
#   - approved <iso time> milestone=<N> kind=<kind> hit=<hit kind|-> path="<path>"|- blob=<object id|none|-> hash=<sha256|-> criterion=<N.c<i>|-> budget=<name|-> confirm="approve <N> <kind>"
# kinds and their fields: criterion-waiver (criterion), weakening (hit, path, blob), gate-config
# (path, blob), gate-definition (hash: the gate definition hash), budget (budget). blob is the
# path's object id at the candidate head, "none" for a deleted path. Readers take the file as
# committed at the commit they check, and ignore every line not in exactly this form.
APPROVAL_LINE_RE='^- approved ([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([+-][0-9]{2}:[0-9]{2}|Z)) milestone=([0-9]+) kind=(criterion-waiver|weakening|gate-config|gate-definition|budget) hit=([a-z-]+) path=("[^"]+"|-) blob=([0-9a-f]{40}|[0-9a-f]{64}|none|-) hash=([0-9a-f]{64}|-) criterion=([0-9]+\.c[0-9]+|-) budget=([A-Za-z0-9_.-]+|-) confirm="(approve ([0-9]+) ([a-z-]+)|-)"( by=(owner|supervisor))?( reason="[^"]*")?( comparison=([a-z-]+))?$'

approval_entries() {
  # approval_entries <n> <commit>: the valid entries of .milestones/approvals/<n>.md as committed
  # at <commit>, one per line, tab separated: kind hit path blob hash criterion budget time. Nothing
  # when the file is absent there; returns 1 on a git error.
  local n="$1" at="$2" af=".milestones/approvals/$1.md" have text line m kind hit path blob hash crit budget cn ck when by
  have="$(GIT_LITERAL_PATHSPECS=1 git ls-tree --full-tree --name-only "$at" -- "$af")" || return 1
  [[ -n "$have" ]] || return 0
  text="$(git cat-file blob "$at:$af")" || return 1
  while IFS= read -r line; do
    [[ "$line" =~ $APPROVAL_LINE_RE ]] || continue
    when="${BASH_REMATCH[1]}"; m="${BASH_REMATCH[3]}"; kind="${BASH_REMATCH[4]}"; hit="${BASH_REMATCH[5]}"; path="${BASH_REMATCH[6]}"
    blob="${BASH_REMATCH[7]}"; hash="${BASH_REMATCH[8]}"; crit="${BASH_REMATCH[9]}"; budget="${BASH_REMATCH[10]}"
    cn="${BASH_REMATCH[12]}"; ck="${BASH_REMATCH[13]}"; by="${BASH_REMATCH[15]:-owner}"
    # An owner entry carries the typed phrase; a supervisor entry carries "-" and by=supervisor.
    # A line written before this field existed has no by= and is an owner approval.
    if [[ "$by" == supervisor ]]; then
      [[ "${BASH_REMATCH[11]}" == - ]] || continue
    else
      [[ "$cn" == "$n" && "$ck" == "$kind" ]] || continue
    fi
    [[ "$m" == "$n" ]] || continue
    [[ "$path" == - ]] || path="${path:1:${#path}-2}"
    case "$kind" in
      criterion-waiver) [[ "$hit|$path|$blob|$hash|$budget" == "-|-|-|-|-" && "$crit" == "$n".c* ]] || continue ;;
      weakening)        [[ " $WEAKENING_KINDS " == *" $hit "* && "$path" != - && "$blob" != - && "$hash|$crit|$budget" == "-|-|-" ]] || continue ;;
      gate-config)      [[ "$hit" == - && "$path" != - && "$blob" != - && "$hash|$crit|$budget" == "-|-|-" ]] || continue ;;
      gate-definition)  [[ "$hit|$path|$blob|$crit|$budget" == "-|-|-|-|-" && "$hash" != - ]] || continue ;;
      budget)           [[ "$hit|$path|$blob|$hash|$crit" == "-|-|-|-|-" && "$budget" != - ]] || continue ;;
    esac
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$kind" "$hit" "$path" "$blob" "$hash" "$crit" "$budget" "$when" "$by"
  done <<< "$text"
}

HITS=""; UNAPPROVED=""; SCAN_ERROR=""
unapproved_hits() {
  # unapproved_hits <base> <head> <milestone>: HITS gets every hit weakening_hits finds in
  # <base>..<head>, UNAPPROVED the ones no owner approval covers, one "<kind> <path>" per line.
  # The one place approval is decided: a hit is approved when .milestones/approvals/<milestone>.md,
  # as committed at <head>, holds a valid entry for it (kind=weakening with hit=<kind>, or
  # kind=gate-config) naming its path at the object id the path has at <head> ("none" when
  # deleted), so a later change to the file is unapproved again. Nothing the candidate branch
  # writes (its report, a section in it) approves anything. Returns 1 with SCAN_ERROR set when
  # any read fails: an error never passes.
  local base="$1" head="$2" n="$3" out rc=0 approvals kind path blob want
  HITS=""; UNAPPROVED=""; SCAN_ERROR=""
  out="$(weakening_hits "$base" "$head")" || rc=$?
  if (( rc )); then
    SCAN_ERROR="$(grep '^error: ' <<< "$out" | tail -n 1 || true)"; SCAN_ERROR="${SCAN_ERROR#error: }"
    SCAN_ERROR="${SCAN_ERROR:-the scan exited $rc}"; return 1
  fi
  HITS="$(grep -v '^$' <<< "$out" | sort -u || true)"
  [[ -n "$HITS" ]] || return 0
  approvals="$(approval_entries "$n" "$head")" \
    || { SCAN_ERROR="could not read .milestones/approvals/$n.md at ${head:0:12}"; return 1; }
  approvals="$(cut -f1-4 <<< "$approvals")"
  while read -r kind path; do
    blob="$(path_blob "$head" "$path")" || { SCAN_ERROR="could not read the object id of $path at ${head:0:12}"; return 1; }
    if [[ "$kind" == gate-config ]]; then want="gate-config"$'\t'"-"; else want="weakening"$'\t'"$kind"; fi
    want+=$'\t'"$path"$'\t'"$blob"
    grep -qxF -- "$want" <<< "$approvals" || UNAPPROVED+="$kind $path"$'\n'
  done <<< "$HITS"
  UNAPPROVED="${UNAPPROVED%$'\n'}"
}

approve_commands() {
  # approve_commands <n>: the approve command for each "<kind> <path>" line on stdin.
  local n="$1" kind path
  while read -r kind path; do
    if [[ "$kind" == gate-config ]]; then echo "$SELF approve $n gate-config $(printf '%q' "$path")"
    else echo "$SELF approve $n weakening $kind $(printf '%q' "$path")"; fi
  done
}

self_approve_hits() {
  # self_approve_hits <n> <head> <reason>: under APPROVAL_MODE=supervisor, record an approval
  # for every "<kind> <path>" line on stdin, marked by=supervisor with its reason, and log it.
  # Returns 1 when any approval could not be written, so the caller still refuses.
  local n="$1" head="$2" why="$3" kind path rc=0
  while read -r kind path; do
    [[ -n "$kind" ]] || continue
    if [[ "$kind" == gate-config ]]; then set -- approve "$n" gate-config "$path"
    else set -- approve "$n" weakening "$kind" "$path"; fi
    if APPROVE_REASON="$kind $path, $why" "$SELF" "$@" --as supervisor --ref "$head" > /dev/null 2>&1; then
      log "  approved by the supervisor (APPROVAL_MODE=supervisor): $kind $path"
    else
      log "  could not record the supervisor's approval of $kind $path"; rc=1
    fi
  done
  return $rc
}

# ---- candidate preconditions, shared by integrate and mutate
CANDIDATE_REFUSAL=""
candidate_range_refusal() {
  # candidate_range_refusal <base> <sandbox-branch>: returns 1 with CANDIDATE_REFUSAL set when
  # the branch's own range <base>..<branch> touches .milestones/ (supervisor files come only
  # from host commits) or adds or changes a path `git check-ignore` reports ignored in the
  # host checkout (a merge would overwrite it). A git error refuses too.
  local base="$1" sbranch="$2" p rc=0 bad=() ignored=() changed ig_out listed
  CANDIDATE_REFUSAL=""
  listed="$(git -c core.quotePath=false log --no-renames --format= --name-only "$base..$sbranch" -- .milestones)" \
    || { CANDIDATE_REFUSAL="could not list the supervisor files $sbranch touches"; return 1; }
  while IFS= read -r p; do
    [[ -n "$p" ]] && bad+=("$p")
  done < <(sort -u <<< "$listed")
  if (( ${#bad[@]} )); then
    CANDIDATE_REFUSAL="$sbranch touches supervisor files under .milestones/, which only host commits may change: ${bad[*]}"; return 1
  fi
  changed="$(mktemp "${TMPDIR:-/tmp}/candidate-paths.XXXXXX")"
  git -c core.quotePath=false diff --no-renames --name-only -z --diff-filter=d "$base" "$sbranch" > "$changed" \
    || { rm -f "$changed"; CANDIDATE_REFUSAL="could not list the paths $sbranch changes"; return 1; }
  ig_out="$(git -c core.quotePath=false check-ignore -z --stdin < "$changed" | tr '\0' '\n')" || rc=$?
  rm -f "$changed"
  (( rc <= 1 )) || { CANDIDATE_REFUSAL="git check-ignore failed (exit $rc) while checking $sbranch for ignored paths"; return 1; }
  while IFS= read -r p; do
    [[ -n "$p" ]] && ignored+=("$p")
  done <<< "$ig_out"
  if (( ${#ignored[@]} )); then
    CANDIDATE_REFUSAL="$sbranch adds or changes paths ignored in this checkout, which a merge would overwrite: ${ignored[*]}"; return 1
  fi
}

status_upsert() {
  # Upsert milestone <n>'s row in .milestones/STATUS.md: Lane, Sandbox, Merged and Gate are
  # set; Unmet criteria, Open blockers and Next action of an existing row are kept.
  local sfile="$REPO/.milestones/STATUS.md" n="$1" lane="$2" id="$3" merged="$4" gate="$5" tmp
  if [[ ! -f "$sfile" ]]; then
    printf '# Milestone status\n\n%s\n|---|---|---|---|---|---|---|---|\n' "$STATUS_HEADER" > "$sfile"
  fi
  tmp="$(mktemp "$sfile.XXXXXX")"
  awk -F'|' -v n="$n" -v lane="$lane" -v id="$id" -v merged="$merged" -v gate="$gate" -v hdr="$STATUS_HEADER" '
    function t(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
    function c(s) { s = t(s); return s == "" ? "-" : s }
    { line[NR] = $0 }
    /^[ \t]*\|/ {
      last = NR
      if (t($2) == n && !done) {
        nx = c($9); if (nx ~ /^ESCALATED:/) nx = "-"
        line[NR] = "| " n " | " lane " | " id " | " merged " | " gate " | " c($7) " | " c($8) " | " nx " |"
        done = 1
      }
    }
    END {
      for (i = 1; i <= NR; i++) {
        print line[i]
        if (i == last && !done) print "| " n " | " lane " | " id " | " merged " | " gate " | - | - | - |"
      }
      if (!last) {
        print hdr
        print "|---|---|---|---|---|---|---|---|"
        print "| " n " | " lane " | " id " | " merged " | " gate " | - | - | - |"
      }
    }' "$sfile" > "$tmp"
  cat "$tmp" > "$sfile"; rm -f "$tmp"   # keep the file's own mode
}

seed_worktree() {
  # Copy each SEED_PATHS entry from the host checkout into worktree <dir>.
  local dir="$1" p
  local -
  set -f
  for p in ${SEED_PATHS:-}; do
    if [[ "$p" == /* || "/$p/" == */../* ]]; then log "  seed path '$p' skipped: not a path inside the repository"; continue; fi
    [[ -e "$REPO/$p" ]] || { log "  seed path $p absent on the host; skipped"; continue; }
    if [[ -d "$REPO/$p" ]]; then mkdir -p "$dir/$p"; cp -a "$REPO/$p/." "$dir/$p/"
    else mkdir -p "$(dirname "$dir/$p")"; cp -a "$REPO/$p" "$dir/$p"; fi
    log "  seeded $p"
  done
}

host_gate() {
  # host_gate <milestone> <sha> [where, default host-integrate]
  # Gate <sha> on the host in a temporary detached worktree seeded with SEED_PATHS copies,
  # so GATE_SETUP never writes the host files every sandbox is seeded from. The bundle is
  # written under the project's logs before the worktree is removed. Returns the gate's exit.
  local n="$1" sha="$2" where="${3:-host-integrate}" rc=0
  arm_cleanup
  INTEGRATE_TREE="$(mktemp -d "${TMPDIR:-/tmp}/integrate-$PROJECT-$n.XXXXXX")"
  GATE_NOSTART=""
  git worktree add -q --detach "$INTEGRATE_TREE/tree" "$sha" > /dev/null \
    || { GATE_NOSTART="could not add a worktree of ${sha:0:12}"; log "  $GATE_NOSTART"
         # The other path on which a gate run never starts: the bundle-level record is R5's, whether
         # the run died before gate_run or inside it.
         gate_steps_nostart "$n" "$where" "$sha" "$GATE_NOSTART" || true
         return 1; }
  seed_worktree "$INTEGRATE_TREE/tree"
  log "  host gate in $INTEGRATE_TREE/tree (timeout $GATE_TIMEOUT)"
  gate_run "$where" "$n" "$INTEGRATE_TREE/tree" "$sha" || rc=$?
  integrate_cleanup
  return "$rc"
}

regenerate_command_run() {
  # regenerate_command_run <milestone> <commit> <path>...: run REGENERATE_COMMAND over a temporary
  # detached worktree of <commit>, seeded with SEED_PATHS and with its own TMPDIR (the way the host
  # gate runs), then copy the named paths back into the checkout. Nothing runs in, or writes to,
  # the owner's checkout except that copy. 0 done, 1 the command failed, 2 it could not start.
  local n="$1" sha="$2" rc=0 rlog p src secs line
  rlog="$LOGS/integrate-$n.regenerate.log"
  shift 2
  arm_cleanup
  regenerate_tree_cleanup
  REGEN_TREE="$(mktemp -d "${TMPDIR:-/tmp}/regenerate-$PROJECT-$n.XXXXXX")" || { log "  could not create a temporary directory for the regeneration"; return 2; }
  mkdir -p "$REGEN_TREE/tmp" || { log "  could not create the regeneration's TMPDIR"; return 2; }
  git worktree add -q --detach "$REGEN_TREE/tree" "$sha" > /dev/null 2>&1 \
    || { log "  could not add a worktree of ${sha:0:12} for the regeneration"; return 2; }
  seed_worktree "$REGEN_TREE/tree"
  secs="$(to_seconds "$GATE_TIMEOUT")"
  log "  regenerating in $REGEN_TREE/tree (timeout $GATE_TIMEOUT): $REGENERATE_COMMAND"
  (cd "$REGEN_TREE/tree" && TMPDIR="$REGEN_TREE/tmp" timeout "${secs}s" bash -c "$(host_step_script "$REGENERATE_COMMAND")") \
    > "$rlog" 2>&1 < /dev/null || rc=$?
  if (( rc )); then
    log "  REGENERATE_COMMAND exited $rc (see ${rlog#"$REPO"/})"
    while IFS= read -r line; do log "    $line"; done < <(tail -n 5 "$rlog" 2> /dev/null || true)
    (( rc != 127 )) || return 2
    return 1
  fi
  for p in "$@"; do
    src="$REGEN_TREE/tree/$p"
    if [[ -d "$src" ]]; then
      rm -rf "${REPO:?}/$p"; mkdir -p "$(dirname "$REPO/$p")"; cp -a "$src" "$REPO/$p"
    elif [[ -e "$src" ]]; then
      mkdir -p "$(dirname "$REPO/$p")"; cp -a "$src" "$REPO/$p"
    else
      rm -rf "${REPO:?}/$p"
    fi
    log "  regenerated $p"
  done
  regenerate_tree_cleanup
}

GATE_REFUSED=""
sandbox_integration_gate() {
  # sandbox_integration_gate <milestone> <head> <lane> [source, default the host checkout]
  #   [where, default sandbox-integration]
  # INTEGRATE_GATE_WHERE=sandbox: a fresh sandbox of <source> (a checkout whose HEAD is
  # <head>), refused unless its worktree is at that commit, gated step by step through enter
  # and removed on every exit path. Sets GATE_REFUSED for a sandbox at another commit.
  local n="$1" head="$2" lane="$3" src="${4:-$REPO}" where="${5:-sandbox-integration}" created id ws wsha rc=0
  local purpose=integration-gate what="the merge commit" verb=integrate
  [[ "$where" != sandbox-mutate ]] || { purpose=mutation-gate; what="the commit to gate"; verb=mutate; }
  arm_cleanup
  resolve_resources "$n"
  TAGS=(--tag "milestone=$n" --tag "lane=$lane" --tag "purpose=$purpose")
  created="$LOGS/$verb-$n-sandbox-$(date +%Y%m%dT%H%M%S%N).log"
  log "  $purpose sandbox for ${head:0:12}, created from $src (log $created)"
  sandbox_call "$created" run "$src" --new "${RES[@]}" "${TAGS[@]}" --json -- true || rc=$?
  if (( rc == 3 && ADMISSION_REFUSED )); then GATE_FAILED_STEP="sandbox creation, not admitted"; return 3; fi
  id="$(json_sandbox_id "$created")"
  if [[ -z "$id" || ! "$id" =~ $SANDBOX_ID_RE || "$id" == *..* ]]; then
    log "  no valid sandbox id in $created (agent-sandbox exit $rc); nothing to remove"
    GATE_FAILED_STEP="sandbox creation"; return 1
  fi
  GATE_SANDBOX_CREATED="$id"
  log "  integration sandbox: $id"
  if (( rc )); then GATE_FAILED_STEP="sandbox creation (exit $rc)"; remove_gate_sandbox; return 1; fi
  ws="$(json_field "$created" worktree)"
  wsha=""
  [[ -z "$ws" || ! -d "$ws" ]] || wsha="$(git -C "$ws" rev-parse --verify -q HEAD 2> /dev/null || true)"
  if [[ "$wsha" != "$head" ]]; then
    GATE_REFUSED="integration sandbox $id is at ${wsha:-an unreadable HEAD}, not $what $head"
    remove_gate_sandbox; return 2
  fi
  gate_run "$where" "$n" "$ws" "$head" "$id" || rc=$?
  remove_gate_sandbox
  return "$rc"
}

do_integrate() {
  local id="$INTEGRATE_ID" n="" tag branch upstream remote pre sbranch c m ok evrel="" kept_none=""
  # The id reaches git as a ref name: check it before any git command runs.
  [[ -n "$id" ]] || die "integrate needs a sandbox id: integrate <sandbox-id> [milestone] [--evidence <bundle>]"
  [[ "$id" =~ $SANDBOX_ID_RE && "$id" != *..* ]] || die "integrate: '$id' is not a sandbox id (letters, digits, . _ -, at most 128, no '..')"
  (( ${#MILESTONES[@]} <= 1 )) || die "integrate takes one sandbox id and at most one milestone"
  if [[ -n "$ACCEPT_EVIDENCE" ]]; then
    evrel="${ACCEPT_EVIDENCE#bundle:}"; evrel="${evrel#"$REPO"/}"; evrel="${evrel%/}"
    [[ "$evrel" =~ ^logs/milestones/evidence/[A-Za-z0-9._-]+$ && "$evrel" != *..* ]] \
      || die "integrate --evidence: '$ACCEPT_EVIDENCE' is not a bundle directly under logs/milestones/evidence/"
  fi

  tag="$(sandbox_milestone_tag "$id")"
  if [[ -n "$tag" ]]; then
    [[ "$tag" =~ ^[0-9]+$ ]] || die "integrate: sandbox $id has milestone tag '$tag', not a number"
    [[ -z "${MILESTONES[0]:-}" || "${MILESTONES[0]}" == "$tag" ]] \
      || die "integrate: sandbox $id is tagged milestone $tag, not ${MILESTONES[0]}; drop the number or name the right sandbox"
    n="$tag"
  else
    n="${MILESTONES[0]:-}"
    [[ -n "$n" ]] || die "integrate: sandbox $id has no milestone tag; name the milestone: integrate $id <N>"
  fi
  require_gate
  budget_guard "$n" integrate "$id"
  sbranch="agent-sandbox/$id"
  log "=== integrate milestone $n from $sbranch: $(date -Is) ==="
  refuse() { log "integrate milestone $n refused: $*"; exit 2; }
  local gwhere="${INTEGRATE_GATE_WHERE:-host}" glabel="host gate" ewhere=host-integrate
  [[ "$gwhere" == host || "$gwhere" == sandbox ]] || refuse "INTEGRATE_GATE_WHERE=$gwhere: want host or sandbox"
  [[ "$gwhere" == host ]] || { glabel="sandbox-integration gate"; ewhere=sandbox-integration; }
  [[ -z "$evrel" ]] || { glabel="evidence $evrel"; log "  recovery: the gate run is replaced by the sealed bundle $evrel; every other check runs"; }
  # One integrate event per attempt from here on (R13): where, result, the failure class (given, or
  # grade.py's rule from failed_step / signal), and the bundle identity once there is one.
  int_event() {  # int_event pass|fail [key=value...]
    local r="$1"; shift
    local extra=()
    if (( ${#REGENERATED[@]} )); then
      extra+=("regenerated:=$(printf '%s\n' "${REGENERATED[@]}" | python3 -c 'import json, sys; print(json.dumps([l for l in sys.stdin.read().split("\n") if l]))')")
      [[ " $* " == *" signal="* ]] || extra+=(signal=regenerated)
    fi
    emit_event integrate "$n" "$(json_obj where="$ewhere" result="$r" "$@" "${extra[@]}")"
  }

  # ---- preconditions: nothing below merges until all hold
  drift_check || refuse "$DRIFT_WHY; nothing merged"
  local tracked
  tracked="$(git status --porcelain --untracked-files=no -- . "${METADATA_EXCLUDES[@]}")" || refuse "git status failed in $REPO"
  [[ -z "$tracked" ]] || refuse "the host checkout has tracked changes outside the metadata allowlist (${METADATA_ALLOWLIST[*]}); commit or stash them first"
  branch="$(git symbolic-ref --quiet --short HEAD)" || refuse "HEAD is detached; check out the integration branch"
  if [[ -n "${INTEGRATION_BRANCH:-}" && "$branch" != "$INTEGRATION_BRANCH" ]]; then
    refuse "on branch $branch, but INTEGRATION_BRANCH=$INTEGRATION_BRANCH"
  fi
  git rev-parse --quiet --verify "refs/heads/$sbranch^{commit}" > /dev/null || refuse "no branch $sbranch in $REPO"
  upstream="$(git rev-parse --quiet --verify "$branch@{upstream}")" || refuse "branch $branch has no upstream; set one with git branch -u <remote>/<branch>"
  remote="$(git config "branch.$branch.remote")"
  [[ -z "$(git rev-list "HEAD..$upstream")" ]] || refuse "branch $branch is behind its upstream; pull first"
  # The ahead rule. Every commit on the branch that its upstream lacks must be
  #   a) reachable from agent-sandbox/<id> (this sandbox's own work),
  #   b) an earlier merge of agent-sandbox/<id> (its second parent is an ancestor of that
  #      branch) or a descendant of one (fix-forward and STATUS commits on top of it), or
  #   c) a non-merge commit that changes only .milestones/ (the supervisor's STATUS.md
  #      review cells, an evaluation record).
  # Anything else is another milestone's kept merge or unrelated work, which must not be
  # pushed under this milestone's gate evidence.
  local own=()
  for m in $(git rev-list --merges "$upstream..HEAD"); do
    git merge-base --is-ancestor "$m^2" "$sbranch" && own+=("$m")
  done
  for c in $(git rev-list "$upstream..HEAD"); do
    ok=0
    if git merge-base --is-ancestor "$c" "$sbranch"; then ok=1
    else
      for m in "${own[@]}"; do git merge-base --is-ancestor "$m" "$c" && { ok=1; break; }; done
      if (( ! ok )) && [[ -z "$(git rev-list --merges -n 1 "$c^!")" ]] \
        && [[ -z "$(git diff-tree --no-commit-id --name-only -r "$c" | grep -v '^\.milestones/' || true)" ]]; then ok=1; fi
    fi
    (( ok )) || refuse "branch $branch is ahead of its upstream with $(git log -1 --format='%h %s' "$c"), which is neither $sbranch's work nor on top of its earlier merge; push or reset that first"
  done

  # ---- the sandbox's own range: what agent-sandbox/<id> brings beyond the upstream
  local base report="$REPORT_DIR/milestone-$n.md" rblob bblob
  base="$(git merge-base "$upstream" "$sbranch")" || refuse "$sbranch shares no history with the upstream of $branch"
  # Supervisor files (STATUS.md cells, evaluation-N.md, config) come only from host
  # commits, which the ahead rule's .milestones-only allowance covers; a merge writes over an
  # ignored host file (an env file, seeded data) without a word.
  candidate_range_refusal "$base" "$sbranch" || { int_event fail failure_class=report detail="$CANDIDATE_REFUSAL"; refuse "$CANDIDATE_REFUSAL"; }
  # The report the sandbox gate checked with test -s: added or changed by this range, non-empty.
  rblob="$(git rev-parse -q --verify "$sbranch:$report" 2>/dev/null || true)"
  bblob="$(git rev-parse -q --verify "$base:$report" 2>/dev/null || true)"
  if [[ -z "$rblob" || "$rblob" == "$bblob" || "$(git cat-file -s "$rblob")" == 0 ]]; then
    int_event fail failure_class=report detail="no non-empty $report beyond the upstream"
    refuse "$sbranch does not add or change a non-empty $report beyond the upstream"
  fi
  # The review phase's residuals file (U7, KTD8), parsed before anything merges: a malformed one refuses
  # with its parse error rather than dropping entries. A milestone from before the phase split has none.
  local grade_py resout
  grade_py="$(dirname "$SELF")/grade.py"
  if ! resout="$(python3 "$grade_py" residuals ingest "$n" --project "$REPO" --ref "$sbranch" --check 2>&1)"; then
    resout="$(tr '\n' ' ' <<< "$resout" | sed 's/^grade\.py: //; s/ *$//')"
    int_event fail failure_class=report detail="$resout"
    refuse "$resout"
  fi

  # ---- merge
  local merged_now=0
  if git merge-base --is-ancestor "$sbranch" HEAD; then
    pre="$upstream"
    log "  $sbranch already merged; re-checking and re-gating HEAD (nothing merged by this run)"
  elif [[ -n "$evrel" ]]; then
    # A bundle gated a commit that exists; a merge made now is a new commit no bundle can have gated.
    refuse "integrate --evidence replaces only the gate run of an existing merge, and $sbranch is not merged into $branch; run integrate $id without --evidence"
  else
    pre="$(git rev-parse HEAD)"
    log "  pre-merge $pre"
    merged_now=1
    # --no-overwrite-ignore: a second guard for the ignored-path check above.
    if ! git merge --no-ff --no-overwrite-ignore -q -m "Merge $sbranch: milestone $n (sandbox $id)" "$sbranch" > "$LOGS/integrate-$n.merge.log" 2>&1; then
      # R37: a conflict only in paths REGENERATE_ON_CONFLICT names is mechanical. Take the
      # integration branch's side, then rebuild those paths with REGENERATE_COMMAND in a temporary
      # seeded worktree of the merge. Any other conflicted path, or no command, aborts as before.
      local conflicted=() notregen=() cpath entry regen_paths=() mtree mcommit mref rrc=0
      mapfile -t conflicted < <(git diff --name-only --diff-filter=U 2> /dev/null || true)
      for cpath in "${conflicted[@]}"; do
        [[ -n "$cpath" ]] || continue
        path_matches "$cpath" "$REGENERATE_ON_CONFLICT" || notregen+=("$cpath")
      done
      merge_abort_refusal() {  # the pre-R37 refusal, with what stopped the regeneration
        git merge --abort > /dev/null 2>&1 || true
        int_event fail signal=merge-abort detail="merging $sbranch failed${1:+: $1}; see $LOGS/integrate-$n.merge.log"
        refuse "merging $sbranch hit a conflict or failed (see $LOGS/integrate-$n.merge.log); merge aborted, HEAD back at $pre${1:+; $1}"
      }
      if (( ${#conflicted[@]} == 0 )); then merge_abort_refusal ""; fi
      if (( ${#notregen[@]} )); then merge_abort_refusal "conflicted paths REGENERATE_ON_CONFLICT does not cover: ${notregen[*]}"; fi
      [[ -n "$REGENERATE_COMMAND" ]] || merge_abort_refusal "the conflicted paths (${conflicted[*]}) are regenerable, but REGENERATE_COMMAND is unset"
      log "  conflict in ${conflicted[*]}: every path is regenerable; taking $branch's side and regenerating"
      if ! git checkout --ours -- "${conflicted[@]}" > /dev/null 2>&1 || ! git add -- "${conflicted[@]}"; then
        git merge --abort > /dev/null 2>&1 || true
        int_event fail failure_class=conflict detail="could not take the integration side of ${conflicted[*]}"
        refuse "could not take $branch's side of ${conflicted[*]}; merge aborted, HEAD back at $pre"
      fi
      # The merge as a commit object, so the command runs over the merged tree without the
      # checkout leaving its pre-merge state: nothing is committed until the regeneration is in.
      mtree="$(git write-tree)" && mcommit="$(git commit-tree "$mtree" -p "$pre" -p "$(git rev-parse "$sbranch^{commit}")" \
        -m "Merge $sbranch: milestone $n (sandbox $id)")" || {
        git merge --abort > /dev/null 2>&1 || true
        int_event fail failure_class=conflict detail="could not build the resolved merge of $sbranch"
        refuse "could not build the resolved merge of $sbranch; merge aborted, HEAD back at $pre"; }
      mref="$REGEN_REF_PREFIX$n-$(date +%Y%m%dT%H%M%S)-$$"; REGEN_REFS+=("$mref")
      git update-ref "$mref" "$mcommit" > /dev/null 2>&1 || true
      # The scans that decide whether this candidate may be built at all, before its command runs.
      unapproved_hits "$upstream" "$mcommit" "$n" || {
        git merge --abort > /dev/null 2>&1 || true
        int_event fail signal=scan-refusal detail="the weakening scan failed: $SCAN_ERROR"
        refuse "the weakening scan failed: $SCAN_ERROR; merge aborted, HEAD back at $pre"; }
      if [[ -n "$UNAPPROVED" && "$APPROVAL_MODE" == supervisor ]]; then
        log "  APPROVAL_MODE=supervisor: recording the supervisor's own approval of each hit"
        if self_approve_hits "$n" "$mcommit" "integrate of milestone $n, $(date -Is)" <<< "$UNAPPROVED"; then
          unapproved_hits "$upstream" "$mcommit" "$n" || {
            git merge --abort > /dev/null 2>&1 || true
            int_event fail signal=scan-refusal detail="the weakening scan failed after self-approval: $SCAN_ERROR"
            refuse "the weakening scan failed: $SCAN_ERROR; merge aborted, HEAD back at $pre"; }
        fi
      fi
      if [[ -n "$UNAPPROVED" ]]; then
        git merge --abort > /dev/null 2>&1 || true
        int_event fail signal=scan-refusal detail="unapproved hits: $(tr '\n' ';' <<< "$UNAPPROVED")"
        log "integrate milestone $n refused: test weakening, test changes or gate-config changes with no owner approval of their current blob in .milestones/approvals/$n.md:"
        while IFS= read -r c; do log "    $c"; done <<< "$UNAPPROVED"
        log "  the owner approves each at a terminal (a report section approves nothing):"
        while IFS= read -r c; do log "    $c"; done < <(approve_commands "$n" <<< "$UNAPPROVED")
        log "  nothing merged; HEAD back at $pre"
        exit 2
      fi
      regen_paths=("${conflicted[@]}")
      local -
      set -f
      for entry in $REGENERATE_ON_CONFLICT; do
        entry="${entry%/}"
        [[ -n "$entry" && "$entry" != *[*?\[]* && "$entry" != /* && "/$entry/" != */../* && "/$entry/" != */.git/* ]] || continue
        [[ "$entry" == .milestones || "$entry" == .milestones/* ]] && continue
        [[ " ${regen_paths[*]} " == *" $entry "* ]] || regen_paths+=("$entry")
      done
      set +f
      regenerate_command_run "$n" "$mcommit" "${regen_paths[@]}" || rrc=$?
      if (( rrc )); then
        git merge --abort > /dev/null 2>&1 || true
        if (( rrc == 2 )); then
          int_event fail failure_class=environment detail="REGENERATE_COMMAND could not start"
          kept_none="the regeneration command could not start (see logs/milestones/integrate-$n.regenerate.log)"
        else
          int_event fail failure_class=conflict detail="REGENERATE_COMMAND failed"
          kept_none="the regeneration command failed (see logs/milestones/integrate-$n.regenerate.log)"
        fi
        refuse "$kept_none; merge aborted, HEAD back at $pre"
      fi
      if ! git add -A -- "${regen_paths[@]}" || ! git commit --no-verify -q -m "Merge $sbranch: milestone $n (sandbox $id)"; then
        git merge --abort > /dev/null 2>&1 || true
        int_event fail failure_class=conflict detail="could not complete the regenerated merge of $sbranch"
        refuse "could not complete the regenerated merge of $sbranch; merge aborted, HEAD back at $pre"
      fi
      REGENERATED=("${conflicted[@]}")
      log "  regenerated ${REGENERATED[*]} and completed the merge"
    fi
    log "  merged $sbranch as $(git rev-parse --short=12 HEAD)"
  fi
  local head=""   # the gated commit, taken below once nothing more will be committed
  recovery() {  # how to see or drop what stays local
    if (( merged_now )); then echo "the merge stays local. pre-merge $pre; to drop it: git reset --hard $pre"
    else echo "HEAD stays as it was (this run merged nothing); the unpushed commits: git log --oneline $upstream..HEAD"; fi
  }
  kept() {  # after the merge: a refusal or failure keeps the merge local
    log "integrate milestone $n: $*"
    log "  nothing pushed; $(recovery)"
  }
  delivery_refused() {
    log "integrate milestone $n: refused: delivery guard: $DELIVERY_WHY"
    if (( DELIVERY_APPROVE )); then
      log "  when the current gate definition is the intended one, the owner approves it at a terminal, then integrate runs again:"
      log "    $SELF approve $n gate-definition"
    fi
    log "  nothing pushed; $(recovery)"
  }

  # ---- unattended: approve the gate definition before the gate runs, so the approval commit
  # lands before the gated tree is fixed rather than after it (which would change HEAD under
  # the delivery guard's own unchanged-since-the-gate check).
  if [[ "$APPROVAL_MODE" == supervisor ]]; then
    local live_def approved_def appout
    load_gate_steps; live_def="$(gate_definition_hash)"; approved_def="$(latest_approved_gate_hash || true)"
    if [[ -n "$live_def" && "$live_def" != "$approved_def" ]]; then
      if appout="$(APPROVE_REASON="the gate definition in force for this integrate, $(date -Is)" \
           "$SELF" approve "$n" gate-definition --as supervisor 2>&1)"; then
        log "  gate definition ${live_def:0:12} approved by the supervisor (APPROVAL_MODE=supervisor)"
      else
        log "  could not record the supervisor's gate-definition approval: $(tr '\n' ' ' <<< "$appout" | cut -c1-200)"
      fi
    fi
  fi

  # ---- secret scan over everything about to be pushed (U11). Not approvable: no approval kind
  # covers a secret, and APPROVAL_MODE=supervisor records none, so the only way on is to redact it.
  local shp shw shr shm
  secret_scan "$upstream" HEAD "$n" \
    || { int_event fail signal=scan-refusal detail="the secret scan failed: $SECRET_ERROR"; kept "refused: the secret scan failed: $SECRET_ERROR"; exit 2; }
  if [[ -n "$SECRET_HITS" ]]; then
    int_event fail signal=scan-refusal detail="secret-shaped values at: $(cut -f1,2 <<< "$SECRET_HITS" | tr '\t\n' ' ;')"
    kept "refused: secret-shaped values in files this delivery adds or changes. Secrets are not approvable: no approval, under either APPROVAL_MODE, delivers one. Redact each (REDACTED) or remove it on $sbranch, then integrate again:"
    while IFS=$'\t' read -r shp shw shr shm; do log "    $shp $shw ($shr, value $shm)"; done <<< "$SECRET_HITS"
    exit 2
  fi
  log "  secret scan: no hits in ${#SECRET_PATHS[@]} file$( (( ${#SECRET_PATHS[@]} == 1 )) || echo s)"

  # ---- weakening scan over everything about to be pushed
  unapproved_hits "$upstream" HEAD "$n" || { int_event fail signal=scan-refusal detail="the weakening scan failed: $SCAN_ERROR"; kept "refused: the weakening scan failed: $SCAN_ERROR"; exit 2; }
  if [[ -n "$UNAPPROVED" && "$APPROVAL_MODE" == supervisor ]]; then
    log "  APPROVAL_MODE=supervisor: recording the supervisor's own approval of each hit"
    if self_approve_hits "$n" HEAD "integrate of milestone $n, $(date -Is)" <<< "$UNAPPROVED"; then
      unapproved_hits "$upstream" HEAD "$n" \
        || { int_event fail signal=scan-refusal detail="the weakening scan failed after self-approval: $SCAN_ERROR"; kept "refused: the weakening scan failed: $SCAN_ERROR"; exit 2; }
    fi
  fi
  if [[ -n "$HITS" ]]; then
    if [[ -n "$UNAPPROVED" ]]; then
      int_event fail signal=scan-refusal detail="unapproved hits: $(tr '\n' ';' <<< "$UNAPPROVED")"
      kept "refused: test weakening, test changes or gate-config changes with no owner approval of their current blob in .milestones/approvals/$n.md:"
      while IFS= read -r c; do log "    $c"; done <<< "$UNAPPROVED"
      log "  the owner approves each at a terminal (a report section approves nothing):"
      while IFS= read -r c; do log "    $c"; done < <(approve_commands "$n" <<< "$UNAPPROVED")
      exit 2
    fi
    log "  weakening hits all approved in .milestones/approvals/$n.md: $(tr '\n' ';' <<< "$HITS")"
  else
    log "  weakening scan: no hits in $upstream..HEAD"
  fi

  # ---- evaluation record
  local ev="EVALUATE_$n" evf=".milestones/evaluation-$n.md"
  if [[ "${!ev:-}" == 1 ]]; then
    local evcontent
    evcontent="$(git show "HEAD:$evf" 2>/dev/null)" || { int_event fail failure_class=report detail="$evf is not committed"; kept "refused: EVALUATE_$n=1 and $evf is not committed"; exit 2; }
    if grep -qi 'owner action required' <<< "$evcontent"; then
      int_event fail failure_class=report detail="$evf has an owner action left"
      kept "refused: $evf still has a line marked owner action required"; exit 2
    fi
    log "  evaluation record $evf present, no owner action left"
  fi

  # ---- the gated commit. Every approval this run records commits to .milestones/ first, so
  # the commit is taken here, once nothing else will land. Anything committed after this point
  # was never gated, which is what the unchanged check below refuses.
  head="$(git rev-parse HEAD)"

  # ---- the gate, where INTEGRATE_GATE_WHERE says; or, with --evidence, the sealed bundle in its place
  local grc=0 why="" idf=()
  GATE_FAILED_STEP=""; GATE_REFUSED=""; GATE_BUNDLE=""; GATE_NOSTART=""
  if [[ -n "$evrel" ]]; then
    if ! delivery_check "$evrel" "$n" "$head"; then
      int_event fail failure_class=report bundle="$evrel" detail="delivery guard: $DELIVERY_WHY"
      delivery_refused; exit 2
    fi
    GATE_BUNDLE="$REPO/$evrel"; GATE_TREE="$DV_TREE"; GATE_DEF="$DV_DEF"; GATE_COUNTS="$DV_COUNTS"; ewhere="$DV_WHERE"
  else
    retry_consult "$n" integrate
    if [[ "$gwhere" == sandbox ]]; then sandbox_integration_gate "$n" "$head" "$(resolve_lane "$n")" || grc=$?
    else host_gate "$n" "$head" || grc=$?; fi
    [[ -z "$GATE_REFUSED" ]] || { int_event fail failure_class=environment detail="$GATE_REFUSED"; kept "refused: $GATE_REFUSED"; exit 2; }
    [[ -z "$GATE_BUNDLE" ]] || idf=(bundle="${GATE_BUNDLE#"$REPO"/}" seal="$(seal_of "$GATE_BUNDLE")" tree="$GATE_TREE" gate_hash="$GATE_DEF")
    if (( grc )); then
      why="${GATE_FAILED_STEP:+ at $GATE_FAILED_STEP}"; (( grc != 124 )) || why+=" (timed out after $GATE_TIMEOUT)"
      if [[ -n "$GATE_BUNDLE" ]]; then int_event fail failed_step="${GATE_FAILED_STEP:-gate}" "${idf[@]}" detail="gate exit $grc"
      else int_event fail failure_class=environment detail="the gate could not start: ${GATE_NOSTART:-${GATE_FAILED_STEP:-unknown}}"; fi
      kept "$glabel FAILED$why; evidence: ${GATE_BUNDLE:-none${GATE_NOSTART:+ (could not start: $GATE_NOSTART)}}"
      exit 1
    fi
    bundle_sealed "$GATE_BUNDLE" || { int_event fail failure_class=environment "${idf[@]}" detail="the bundle does not match its seal"; kept "refused: $GATE_BUNDLE/evidence.json does not match its seal in chain.log"; exit 2; }

    # The checkout is shared: a commit or edit landing while the gate ran was never gated.
    if [[ "$(git rev-parse HEAD)" != "$head" || "$(git symbolic-ref --quiet --short HEAD || true)" != "$branch" \
          || -n "$(git status --porcelain --untracked-files=no -- . "${METADATA_EXCLUDES[@]}" || echo error)" ]]; then
      int_event fail failure_class=environment "${idf[@]}" detail="HEAD or the tracked tree changed while the gate ran"
      kept "refused: HEAD or the tracked tree changed while the $glabel ran; the gated commit is ${head:0:12}, HEAD is now $(git rev-parse --short=12 HEAD)"
      exit 2
    fi
  fi
  idf=(bundle="${GATE_BUNDLE#"$REPO"/}" seal="$(seal_of "$GATE_BUNDLE")" tree="$GATE_TREE" gate_hash="$GATE_DEF")

  # ---- the agent's own criterion-to-test declaration, bound against the bundle just sealed, so a
  # milestone that declared one delivers in this run instead of needing a second integrate. HEAD is
  # re-read afterwards because binding commits the acceptance record, which the delivery guard
  # tolerates as a METADATA_ALLOWLIST path but which moves the commit it is measured against.
  auto_bind_criteria "$n" "${GATE_BUNDLE#"$REPO"/}"
  head="$(git rev-parse HEAD)"

  # ---- acceptance: every exit criterion has evidence on this gated identity, or an owner waiver
  if ! acceptance_complete "$n" "$GATE_TREE" "$GATE_DEF"; then
    int_event fail failure_class=report "${idf[@]}" detail="acceptance incomplete ($ACCEPT_STATE)"
    acceptance_refusal "$n" "${GATE_BUNDLE#"$REPO"/}"
    log "  nothing pushed; $(recovery)"
    exit 2
  fi
  log "  acceptance: every exit criterion of milestone $n has evidence on tree ${GATE_TREE:0:12} def=${GATE_DEF:0:12}, or an owner waiver"

  # ---- the delivery guard, before anything is committed: the bundle is eligible, sealed, on an
  # approved and current definition, and HEAD is its commit plus metadata
  if ! delivery_check "$GATE_BUNDLE" "$n" "$head"; then
    int_event fail failure_class=report "${idf[@]}" detail="delivery guard: $DELIVERY_WHY"
    delivery_refused; exit 2
  fi
  int_event pass "${idf[@]}" approved_gate_hash="$DV_APPROVED" produced_by="$DV_PRODUCED" sha="$DV_SHA"

  # ---- residuals and loop compliance, into the events ledger this run commits. Neither refuses the
  # delivery: the residuals were parsed before the merge, and a loop-check miss is a finding (KTD12).
  local lcout lcrc=0 l
  if resout="$(python3 "$grade_py" residuals ingest "$n" --project "$REPO" --ref "$sbranch" --written-by driver 2>&1)"; then
    log "  ${resout#grade.py: }"
  else
    log "  could not record milestone $n's residuals: $(tr '\n' ' ' <<< "$resout")"
  fi
  lcout="$(python3 "$grade_py" loop-check "$n" --project "$REPO" --sandbox "$id" --emit --written-by driver 2>&1)" || lcrc=$?
  while IFS= read -r l; do [[ -z "$l" ]] || log "  $l"; done <<< "$lcout"
  (( lcrc != 1 )) || log "  loop-check flagged milestone $n (findings above, recorded in events.jsonl); the delivery goes on"

  # ---- STATUS.md, with the events ledger and the acceptance record, in one metadata commit
  local sha12="${DV_SHA:0:12}" lane final p cn paths=(.milestones/STATUS.md)
  lane="$(resolve_lane "$n")"
  status_upsert "$n" "$lane" "$id" "$sha12" "pass $sha12 tree=${GATE_TREE:0:12} def=${GATE_DEF:0:12} $GATE_COUNTS $(date +%Y-%m-%d)"
  # gate-steps.jsonl is named here as well as allowlisted: this commit names its paths explicitly,
  # so a file left out of the list is never committed, and the gate's own step rows -- written by
  # the integrate that is committing -- would not survive the run that produced them.
  # The grade record, written here so it rides this commit: grading was a step the supervisor had
  # to remember, and after milestone 10 it was not. A failure costs the record, never the delivery.
  if python3 "$(dirname "$SELF")/grade.py" record "$n" --project "$REPO" --accepted "$(date -Is)" --via integrate >> "$CHAIN" 2>&1; then
    log "  grade record for milestone $n written to .milestones/grades.jsonl"
  else
    log "  grade.py could not write milestone $n's grade record (see above); the delivery goes on without it"
  fi
  for p in .milestones/events.jsonl "$GATE_STEPS_LEDGER" .milestones/grades.jsonl ".milestones/acceptance/$n.json"; do
    [[ -f "$REPO/$p" ]] && ! git check-ignore -q -- "$p" && paths+=("$p")
  done
  git add -- "${paths[@]}" || { kept "refused: could not stage ${paths[*]}"; exit 2; }
  if git diff --cached --quiet -- "${paths[@]}"; then
    log "  STATUS.md row for milestone $n unchanged"
    final="$(git rev-parse HEAD)"
    [[ "$final" == "$head" ]] || { kept "refused: HEAD moved off the gated commit ${head:0:12} before the push"; exit 2; }
  else
    git commit -q -m "milestone $n: STATUS.md after a passing $glabel on $sha12" -- "${paths[@]}"
    final="$(git rev-parse HEAD)"
    log "  STATUS.md row for milestone $n committed as ${final:0:12} (${paths[*]})"
    [[ "$(git rev-parse "$final^")" == "$head" ]] \
      || { kept "refused: the STATUS.md commit ${final:0:12} does not sit on the gated commit ${head:0:12}"; exit 2; }
    cn="$(git diff-tree -r --no-commit-id --no-renames --name-only "$final")" || { kept "refused: could not read the paths of ${final:0:12}"; exit 2; }
    while IFS= read -r p; do
      [[ -z "$p" || " ${paths[*]} " == *" $p "* ]] || { kept "refused: the STATUS.md commit ${final:0:12} changes $p, which is not ${paths[*]}"; exit 2; }
    done <<< "$cn"
  fi

  # ---- the push: the delivery guard again on HEAD, then that exact sha
  local vrc=0
  verify_delivery "$GATE_BUNDLE" "$n" || vrc=$?
  if (( vrc == 2 )); then
    int_event fail failure_class=report "${idf[@]}" detail="delivery guard: $DELIVERY_WHY"
    delivery_refused; exit 2
  elif (( vrc )); then
    int_event fail failure_class=environment "${idf[@]}" detail="$DELIVERY_WHY"
    log "integrate milestone $n: $DELIVERY_WHY; the gated commit and STATUS commit stay local; $(recovery)"
    exit 1
  fi
  log "integrate milestone $n: pushed $branch to $remote as ${DELIVERED:0:12} ($DELIVERED) $(date -Is)"
}

# ---------------------------------------------------------------- mutate
# `mutate N <patch>` plants a defect in what integrate would gate and reports whether the
# gate steps reject it. Nothing touches the host checkout's HEAD, index or branches: the
# target is built in a temporary worktree, its commits are held by throwaway refs under
# MUTATE_REF_PREFIX, and every worktree, ref and sandbox it made is removed on every exit.
MUTATE_REF_PREFIX="refs/run-milestones/mutate/"

mutate_cleanup() {
  local d r
  if [[ -n "$MUTATE_TMP" ]]; then
    for d in "$MUTATE_TMP"/*/; do
      [[ -d "$d" ]] || continue
      git -C "$REPO" worktree remove --force "${d%/}" > /dev/null 2>&1 || true
    done
    rm -rf "$MUTATE_TMP"
    git -C "$REPO" worktree prune > /dev/null 2>&1 || true
    MUTATE_TMP=""
  fi
  # Only refs this run named under the prefix are deleted, never an empty or foreign name.
  for r in "${MUTATE_REFS[@]}"; do
    [[ "$r" == "$MUTATE_REF_PREFIX"?* && "$r" != *..* ]] || continue
    git -C "$REPO" update-ref -d "$r" > /dev/null 2>&1 || true
  done
  MUTATE_REFS=()
}

status_sandbox_cell() {
  # The Sandbox cell of milestone <n>'s STATUS.md row in the host checkout; empty when absent.
  local sfile="$REPO/.milestones/STATUS.md"
  [[ -f "$sfile" ]] || return 0
  awk -F'|' -v n="$1" '
    function t(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
    /^[ \t]*\|/ && t($2) == n { v = t($4); if (v != "-") print v; exit }' "$sfile"
}

patch_criterion() {
  # The first "# criterion: <text>" line before the patch's first diff header.
  awk '/^(diff --git |--- |\+\+\+ |@@ )/ { exit }
    match($0, /^#[ \t]*criterion:[ \t]*/) { v = substr($0, RLENGTH + 1); sub(/[ \t\r]+$/, "", v); if (v != "") { print v; exit } }' "$1"
}

patch_paths() {
  # Every path patch <file> names, one per line: the diff --git header, ---/+++ lines and
  # rename/copy lines, outside hunk bodies, with a/ and b/ stripped and /dev/null skipped.
  python3 - "$1" <<'PY'
import re, sys

def unq(p):
    if len(p) >= 2 and p[0] == '"' and p[-1] == '"':
        p = p[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1", "replace").decode("utf-8", "replace")
    return p

def strip(p):
    return p[2:] if p[:2] in ("a/", "b/") else p

out, old, new = set(), 0, 0
for line in open(sys.argv[1], "rb").read().decode("utf-8", "replace").splitlines():
    if old > 0 or new > 0:  # a hunk body: its lines are content, never headers
        c = line[:1]
        if c == "\\":
            continue
        if c == "-":
            old -= 1
            continue
        if c == "+":
            new -= 1
            continue
        if c == " " or line == "":
            old -= 1
            new -= 1
            continue
        old = new = 0  # a short hunk: read the line as a header
    m = re.match(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line)
    if m:
        old = int(m.group(1)) if m.group(1) is not None else 1
        new = int(m.group(2)) if m.group(2) is not None else 1
        continue
    if line.startswith(("--- ", "+++ ")):
        p = unq(line[4:].split("\t")[0])
        if p != "/dev/null":
            out.add(strip(p))
    elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
        out.add(unq(line.split(" ", 2)[2]))
    elif line.startswith("diff --git "):
        rest = line[len("diff --git "):]
        q = re.match(r'^("(?:[^"\\]|\\.)*"|\S+) ("(?:[^"\\]|\\.)*"|.+)$', rest) if rest.startswith('"') else None
        if q:
            out.update((strip(unq(q.group(1))), strip(unq(q.group(2)))))
        elif rest.startswith("a/") and rest.rfind(" b/") > 0:
            i = rest.rfind(" b/")
            out.update((rest[2:i], rest[i + 3:]))
        else:
            out.add(rest)
for p in sorted(out):
    print(p)
PY
}

gate_named_paths() {
  # The repository-relative words of every step command, GATE_SETUP, GATE_ENV, GATE_ENV_PROBE and
  # REGENERATE_COMMAND that could name a file (split as the shell would, also at "="), one per
  # line. A patch may not change a file the gate itself runs, like a check script, and a change to
  # one is a gate-config hit: the regeneration command decides what a conflicted merge delivers.
  # With arguments, the words of those commands instead, so a caller that wants a narrower set
  # (gate_content_hash: the steps only, never the regeneration command) reuses this one extractor.
  local cmds=("$@")
  (( ${#cmds[@]} )) || cmds=("${ST_CMD[@]}" "$GATE_ENV" "$GATE_ENV_PROBE" "$REGENERATE_COMMAND")
  python3 - "${cmds[@]}" <<'PY'
import posixpath, shlex, sys
out = set()
for cmd in sys.argv[1:]:
    try:
        lx = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lx.whitespace_split = True
        words = list(lx)
    except ValueError:
        words = cmd.split()
    for w in words:
        for part in w.split("="):
            part = part.strip()
            if not part or part[0] in "-$/~" or "$" in part:
                continue
            p = posixpath.normpath(part)
            if p == "." or p == ".." or p.startswith("../"):
                continue
            out.add(p)
for p in sorted(out):
    print(p)
PY
}

mutate_path_refusal() {
  # Why patch path <path> may not be changed by a mutation, given the gate-named paths in
  # <named>; nothing when it may.
  local p="$1" named="$2"
  if [[ -z "$p" || "$p" == /* ]]; then echo "not a relative path"; return; fi
  if [[ "/$p/" == */../* || "/$p/" == */./* ]]; then echo "outside the repository"; return; fi
  if [[ "/$p/" == */.git/* ]]; then echo "git's own files"; return; fi
  if [[ "$p" == .milestones || "$p" == .milestones/* ]]; then echo "a supervisor file under .milestones/"; return; fi
  if path_matches "$p" "$GATE_DEFINITION_GLOBS"; then echo "a gate definition file (GATE_DEFINITION_GLOBS)"; return; fi
  if grep -qxF -- "$p" <<< "$named"; then echo "a file a gate step, GATE_SETUP or GATE_ENV names"; fi
  return 0
}

mutate_gate() {
  # mutate_gate <milestone> <sha> <where> <label>: one gate run of <sha> on the route
  # INTEGRATE_GATE_WHERE names. host-mutate: a temporary worktree (host_gate).
  # sandbox-mutate: a fresh sandbox created from a temporary seeded worktree at <sha>,
  # removed after. Returns the run's exit; GATE_BUNDLE is empty when no bundle was written.
  local n="$1" sha="$2" where="$3" label="$4" rc=0 src
  GATE_FAILED_STEP=""; GATE_REFUSED=""; GATE_BUNDLE=""; GATE_ADMISSION=0; GATE_NOSTART=""
  if [[ "$where" == host-mutate ]]; then
    host_gate "$n" "$sha" host-mutate || rc=$?
    return "$rc"
  fi
  src="$MUTATE_TMP/src-$label"
  git worktree add -q --detach "$src" "$sha" > /dev/null 2>&1 || { log "  could not add a worktree of ${sha:0:12}"; return 1; }
  seed_worktree "$src"
  sandbox_integration_gate "$n" "$sha" "$(resolve_lane "$n")" "$src" sandbox-mutate || rc=$?
  git worktree remove --force "$src" > /dev/null 2>&1 || true
  return "$rc"
}

do_mutate() {
  local n="${MILESTONES[0]:-}" patch="$MUTATE_PATCH" ref="$MUTATE_REF" usage
  usage="mutate N <patch> [--ref REF] [--steps name,name] [--where host|sandbox] [--sandbox ID]"
  [[ "$n" =~ ^[0-9]+$ ]] || die "mutate needs a milestone number: $usage"
  [[ -n "$patch" ]] || die "mutate needs a patch file: $usage"
  [[ -f "$patch" && -r "$patch" ]] || die "mutate: no readable patch file $patch"
  [[ "$ref" != -* ]] || die "mutate: --ref '$ref' is not a ref"
  require_gate
  budget_guard "$n" mutate "${SANDBOX:-$(status_sandbox_cell "$n")}"
  arm_cleanup
  local patch_abs patch_rel
  patch_abs="$(readlink -f -- "$patch")"; patch_rel="${patch_abs#"$REPO"/}"
  log "=== mutate milestone $n with $patch_rel: $(date -Is) ==="
  merr() { log "mutate milestone $n: $*; no record written"; exit 2; }
  mrefuse() { log "mutate milestone $n refused: $*; no record written"; exit 2; }

  # --where overrides INTEGRATE_GATE_WHERE for this run only: an inconclusive verdict is re-run on
  # the other route without a config edit, which would invalidate the owner's gate-definition approval.
  local where gwhere="${MUTATE_WHERE:-${INTEGRATE_GATE_WHERE:-host}}"
  if [[ -n "$MUTATE_WHERE" ]]; then
    [[ "$MUTATE_WHERE" == host || "$MUTATE_WHERE" == sandbox ]] || merr "--where '$MUTATE_WHERE': want host or sandbox"
    log "  --where $MUTATE_WHERE for this run (INTEGRATE_GATE_WHERE=${INTEGRATE_GATE_WHERE:-host} is unchanged)"
  fi
  case "$gwhere" in
    host) where=host-mutate ;;
    sandbox) where=sandbox-mutate ;;
    *) mrefuse "INTEGRATE_GATE_WHERE=$gwhere: want host or sandbox" ;;
  esac

  # ---- the steps: all, or --steps (setup always runs when GATE_SETUP is set)
  local sel="" s k found names=()
  if [[ -n "$MUTATE_STEPS" ]]; then
    IFS=, read -r -a names <<< "$MUTATE_STEPS"
    for s in "${names[@]}"; do
      [[ -n "$s" ]] || continue
      found=0
      for k in "${!ST_NAME[@]}"; do [[ "${ST_NAME[k]}" != "$s" ]] || found=1; done
      (( found )) || merr "--steps: no gate step named '$s' (the steps: ${ST_NAME[*]})"
      [[ " $sel " == *" $s "* ]] || sel+="${sel:+ }$s"
    done
    [[ -n "$sel" ]] || merr "--steps names no step"
  fi

  # ---- the candidate: milestone N's sandbox branch
  local id cell tag sbranch
  cell="$(status_sandbox_cell "$n")"
  if [[ -n "$cell" ]]; then
    [[ -z "$SANDBOX" || "$SANDBOX" == "$cell" ]] || mrefuse "STATUS.md names sandbox $cell for milestone $n, not --sandbox $SANDBOX"
    id="$cell"
  else
    id="$SANDBOX"
  fi
  [[ -n "$id" ]] || merr "STATUS.md names no sandbox for milestone $n; name it with --sandbox ID"
  [[ "$id" =~ $SANDBOX_ID_RE && "$id" != *..* ]] || mrefuse "'$id' is not a sandbox id (letters, digits, . _ -, at most 128, no '..')"
  tag="$(sandbox_milestone_tag "$id")"
  [[ -z "$tag" || "$tag" == "$n" ]] || mrefuse "sandbox $id is tagged milestone $tag, not $n"
  sbranch="agent-sandbox/$id"
  git rev-parse --quiet --verify "refs/heads/$sbranch^{commit}" > /dev/null || merr "no branch $sbranch in $REPO"

  # ---- the target base: --ref, else the integration branch head (INTEGRATION_BRANCH, else
  # the checked-out branch). The scans run from its upstream, as integrate's do.
  local base_sha against branch=""
  if [[ -n "$ref" ]]; then
    base_sha="$(git rev-parse --quiet --verify "$ref^{commit}")" || merr "--ref $ref is not a commit"
    against="$base_sha"
  else
    branch="${INTEGRATION_BRANCH:-}"
    if [[ -z "$branch" ]]; then
      branch="$(git symbolic-ref --quiet --short HEAD)" || merr "HEAD is detached and INTEGRATION_BRANCH is unset; name the target base with --ref"
    fi
    base_sha="$(git rev-parse --quiet --verify "refs/heads/$branch^{commit}")" || merr "no integration branch $branch"
    against="$(git rev-parse --quiet --verify "$branch@{upstream}" 2> /dev/null)" || against="$base_sha"
  fi
  local mbase
  mbase="$(git merge-base "$against" "$sbranch")" || mrefuse "$sbranch shares no history with ${against:0:12}"
  candidate_range_refusal "$mbase" "$sbranch" || mrefuse "$CANDIDATE_REFUSAL"

  # ---- the patch: a cited criterion, and no path the gate or the supervisor owns
  local criterion paths named p why bad=() criterion_kind=exit-criterion appendix_file="" appendix_section=""
  criterion="$(patch_criterion "$patch_abs")"
  [[ -n "$criterion" ]] || merr "$patch_rel has no '# criterion: <exit criterion text or index>' line before its first diff; a mutation cites the exit criterion it breaks, or an appendix section as '# criterion: appendix <path> §<section>'"
  if [[ "$criterion" == appendix* ]]; then
    # An appendix contract (a tenancy guard, a data invariant) no exit criterion words can be proven
    # by mutate, and is recorded against that section: it never satisfies an exit criterion (R33).
    [[ "$criterion" =~ ^appendix[[:space:]]+([^[:space:]]+)[[:space:]]*§[[:space:]]*(.+)$ ]] \
      || merr "$patch_rel cites '$criterion'; an appendix citation reads '# criterion: appendix <path> §<section>'"
    criterion_kind=appendix
    appendix_file="${BASH_REMATCH[1]}"; appendix_section="${BASH_REMATCH[2]}"
    appendix_section="${appendix_section%"${appendix_section##*[![:space:]]}"}"
  fi
  paths="$(patch_paths "$patch_abs")" || merr "could not read the paths $patch_rel changes"
  [[ -n "$paths" ]] || merr "$patch_rel names no file"
  named="$(gate_named_paths)" || merr "could not read the paths the gate commands name"
  while IFS= read -r p; do
    why="$(mutate_path_refusal "$p" "$named")"
    [[ -z "$why" ]] || bad+=("$p ($why)")
  done <<< "$paths"
  (( ${#bad[@]} == 0 )) || mrefuse "the patch changes paths a mutation may not: ${bad[*]}"

  # ---- the target tree: a temporary merge, then the patched commit on top of it
  local build stamp target patched bref pref gitid=(-c user.name=run-milestones -c user.email=run-milestones@localhost -c commit.gpgsign=false)
  MUTATE_TMP="$(mktemp -d "${TMPDIR:-/tmp}/mutate-$PROJECT-$n.XXXXXX")"
  build="$MUTATE_TMP/build"; stamp="$(date +%Y%m%dT%H%M%S)-$$"
  git worktree add -q --detach "$build" "$base_sha" > /dev/null 2>&1 || merr "could not add a worktree of ${base_sha:0:12}"
  if git merge-base --is-ancestor "$sbranch" "$base_sha"; then
    log "  $sbranch is already in ${base_sha:0:12}; the target is that commit"
  elif ! git -C "$build" "${gitid[@]}" merge --no-ff --no-verify --no-overwrite-ignore -q \
         -m "mutate: merge $sbranch for milestone $n" "$sbranch" > "$MUTATE_TMP/merge.log" 2>&1; then
    merr "merging $sbranch into ${base_sha:0:12} failed: $(tail -n 3 "$MUTATE_TMP/merge.log" | tr '\n' ' ')"
  fi
  target="$(git -C "$build" rev-parse HEAD)"
  bref="${MUTATE_REF_PREFIX}$n-$stamp/baseline"; MUTATE_REFS+=("$bref")
  git update-ref "$bref" "$target" || merr "could not hold ${target:0:12} under $bref"
  log "  target ${target:0:12}: $sbranch merged into ${base_sha:0:12}${ref:+ (--ref $ref)}${branch:+ ($branch)}"

  if [[ "$criterion_kind" == appendix ]]; then
    # The citation has to name a file and a heading the gated tree really holds, or the record
    # would claim a contract nothing states.
    local appendix_body
    appendix_body="$(git cat-file -p "$target:$appendix_file" 2> /dev/null)" \
      || mrefuse "the citation names $appendix_file, which the target tree ${target:0:12} does not hold"
    printf '%s' "$appendix_body" | python3 -c '
import sys
want = sys.argv[1].strip().lower()
for line in sys.stdin.read().split("\n"):
    if line.lstrip().startswith("#") and want in line.lower():
        sys.exit(0)
sys.exit(1)' "$appendix_section" \
      || mrefuse "no heading in $appendix_file at ${target:0:12} holds the section '$appendix_section'"
    log "  appendix citation: $appendix_file §$appendix_section, present in the target tree"
  fi

  unapproved_hits "$against" "$target" "$n" || mrefuse "the weakening scan failed: $SCAN_ERROR"
  if [[ -n "$UNAPPROVED" ]]; then
    log "mutate milestone $n refused: test weakening, test changes or gate-config changes with no owner approval of their current blob in .milestones/approvals/$n.md:"
    while IFS= read -r p; do log "    $p"; done <<< "$UNAPPROVED"
    log "  no record written"; exit 2
  fi

  if ! git -C "$build" apply --check "$patch_abs" > "$MUTATE_TMP/apply.log" 2>&1; then
    log "mutate milestone $n: $patch_rel does not apply to ${target:0:12}:"
    while IFS= read -r p; do log "    $p"; done < "$MUTATE_TMP/apply.log"
    log "  no record written"; exit 2
  fi
  git -C "$build" apply --index "$patch_abs" > "$MUTATE_TMP/apply.log" 2>&1 \
    || merr "applying $patch_rel failed: $(tail -n 3 "$MUTATE_TMP/apply.log" | tr '\n' ' ')"
  git -C "$build" "${gitid[@]}" commit --no-verify -q -m "mutate: $patch_rel (criterion: $criterion)" > "$MUTATE_TMP/commit.log" 2>&1 \
    || merr "$patch_rel changes nothing in ${target:0:12}"
  patched="$(git -C "$build" rev-parse HEAD)"
  pref="${MUTATE_REF_PREFIX}$n-$stamp/patched"; MUTATE_REFS+=("$pref")
  git update-ref "$pref" "$patched" || merr "could not hold ${patched:0:12} under $pref"
  git worktree remove --force "$build" > /dev/null 2>&1 || true

  # ---- baseline: the selected steps on the unpatched target must pass
  local brc=0 bbundle btree bdef bseal
  GATE_SELECT="$sel"; GATE_KEEP_GOING=0
  log "  baseline run on ${target:0:12} ($where${sel:+, steps: $sel})"
  mutate_gate "$n" "$target" "$where" baseline || brc=$?
  bbundle="$GATE_BUNDLE"; btree="$GATE_TREE"; bdef="$GATE_DEF"
  [[ -z "$GATE_REFUSED" ]] || merr "baseline: $GATE_REFUSED"
  [[ -n "$bbundle" || "$brc" != 3 ]] || merr "the baseline sandbox was not admitted"
  [[ -n "$bbundle" ]] || merr "the baseline run could not start${GATE_FAILED_STEP:+ ($GATE_FAILED_STEP)}${GATE_NOSTART:+: $GATE_NOSTART}"
  (( ! GATE_ADMISSION )) || merr "a baseline step was not admitted (evidence: ${bbundle#"$REPO"/})"
  (( brc == 0 )) || merr "the baseline failed (exit $brc${GATE_FAILED_STEP:+ at $GATE_FAILED_STEP}) on the unpatched target ${target:0:12}; a mutation needs a passing baseline (evidence: ${bbundle#"$REPO"/})"
  bundle_sealed "$bbundle" || merr "the baseline bundle ${bbundle#"$REPO"/} does not match its seal"
  bseal="$(seal_of "$bbundle")"

  # ---- patched: the same steps, every one run, on the patched commit
  local prc=0 pbundle pseal pcounts
  GATE_SELECT="$sel"; GATE_KEEP_GOING=1
  log "  patched run on ${patched:0:12}"
  mutate_gate "$n" "$patched" "$where" patched || prc=$?
  GATE_SELECT=""; GATE_KEEP_GOING=0
  pbundle="$GATE_BUNDLE"; pcounts="$GATE_COUNTS"
  [[ -z "$GATE_REFUSED" ]] || merr "patched: $GATE_REFUSED"
  [[ -n "$pbundle" || "$prc" != 3 ]] || merr "the patched sandbox was not admitted"
  [[ -n "$pbundle" ]] || merr "the patched run could not start${GATE_FAILED_STEP:+ ($GATE_FAILED_STEP)}${GATE_NOSTART:+: $GATE_NOSTART}"
  (( ! GATE_ADMISSION )) || merr "a patched step was not admitted (evidence: ${pbundle#"$REPO"/})"
  bundle_sealed "$pbundle" || merr "the patched bundle ${pbundle#"$REPO"/} does not match its seal"
  [[ "$GATE_DEF" == "$bdef" ]] || merr "the gate definition changed between the baseline and patched runs"
  pseal="$(seal_of "$pbundle")"
  log "  patched run exit $prc${GATE_FAILED_STEP:+ (first failure at $GATE_FAILED_STEP)}"

  # ---- verdict (R7), record, events
  local out verdict step at live line
  out="$(python3 - "$pbundle/evidence.json" <<'PY'
import json, sys
steps = json.load(open(sys.argv[1]))["steps"]
real = ("integration", "replay")
# The whole fail family, not the bare word: a step the deadline killed mid-run is recorded
# "fail: deadline spent" and is the same failure to this verdict as any other.
fails = [s for s in steps if s["status"] == "fail" or s["status"].startswith("fail:")]
real_fail = [s for s in fails if s["kind"] in real]
real_unrun = [s for s in steps if s["kind"] in real and s["status"].startswith("not run") and s["status"] != "not run: not selected"]
if real_fail:
    print("caught", real_fail[0]["name"])
elif real_unrun:
    print("inconclusive", fails[0]["name"] if fails else "-")
elif fails:
    print("caught-static", fails[0]["name"])
else:
    print("missed", "-")
PY
)" || merr "could not read ${pbundle#"$REPO"/}/evidence.json"
  read -r verdict step <<< "$out"
  case "$verdict" in
    caught) MUTATE_EXIT=0 ;;
    caught-static|missed) MUTATE_EXIT=1 ;;
    inconclusive) MUTATE_EXIT=3 ;;
    *) merr "no verdict from ${pbundle#"$REPO"/}/evidence.json" ;;
  esac
  at="$(date -Is)"; live="$(gate_definition_hash)"
  line="mutate milestone=$n verdict=$verdict failing_step=$step exit=$MUTATE_EXIT criterion=\"${criterion//\"/\'}\" criterion_kind=$criterion_kind patch=$patch_rel sha=${target:0:12} tree=${btree:0:12} def=${bdef:0:12} where=$where baseline=${bbundle#"$REPO"/} patched=${pbundle#"$REPO"/} at=$at"
  mkdir -p "$REPO/.milestones/mutations"
  local rec_rc=0 grade events
  events="$(python3 - "$REPO/.milestones/mutations/$n.jsonl" "$n" "$id" "$patch_rel" "$criterion" "$criterion_kind" "$verdict" "$step" \
      "$sel" "$(IFS=' '; echo "${ST_NAME[*]}")" "$where" "${ref:-${branch}}" "$target" "$btree" "$patched" \
      "${bbundle#"$REPO"/}" "$bseal" "${pbundle#"$REPO"/}" "$pseal" "$bdef" "$live" "$at" "$MUTATE_EXIT" "$line" "$pcounts" \
      "$pbundle/evidence.json" <<'PY'
import json, sys
(path, n, sandbox, patch, criterion, criterion_kind, verdict, step, sel, allsteps, where, base, sha, tree, patched,
 bb, bs, pb, ps, dh, live, at, code, line, counts, pev) = sys.argv[1:]
ev = json.load(open(pev))
names = sel.split() if sel else [s for s in allsteps.split() if s != "setup"]
rec = {"milestone": int(n), "sandbox": sandbox, "patch": patch, "criterion": criterion,
       "criterion_kind": criterion_kind, "verdict": verdict,
       "failing_step": None if step == "-" else step, "steps": names, "where": where, "base": base,
       "sha": sha, "tree": tree, "patched_sha": patched, "patched_tree": ev.get("tree"),
       "baseline_bundle": bb, "baseline_seal": bs, "patched_bundle": pb, "patched_seal": ps,
       "definition_hash": dh, "produced_by": "mutate", "at": at}
with open(path, "a") as f:
    f.write(json.dumps(rec) + "\n")
change = "milestone:" + n
not_run = sum(1 for s in ev["steps"] if s["status"].startswith("not run"))
proof = {"control": "mutate", "attempt": patch, "criterion": criterion, "criterion_kind": criterion_kind,
         "expected": "caught", "observed": verdict,
         "exit_code": int(code), "outcome_line": line, "demonstrated": dh == live, "gate_hash": dh,
         "live_gate_hash": live, "sha": sha, "tree": tree, "seal": ps, "bundle": pb, "where": where,
         "dirty": bool(ev.get("dirty")), "not_run": not_run, "steps": counts, "produced_by": "mutate", "at": at}
print("control-proof\t" + json.dumps(proof))
if verdict == "caught":
    finding = {"stage": "mutate", "confirmation": "executable",
               "title": "planted defect %s (criterion %s)" % (patch, criterion), "step": step, "bundle": pb,
               "detail": "caught by step %s on %s" % (step, where), "at": at}
    print("finding\t" + json.dumps(finding))
PY
)" || rec_rc=$?
  (( rec_rc == 0 )) || merr "could not write .milestones/mutations/$n.jsonl"
  log "$line"
  grade="$(dirname "$SELF")/grade.py"
  local kind js
  while IFS=$'\t' read -r kind js; do
    [[ -n "$kind" ]] || continue
    if [[ ! -f "$grade" ]]; then log "  no grade.py beside the driver; $kind event not written"; continue; fi
    python3 "$grade" event "$kind" --change "milestone:$n" --project "$REPO" \
      --written-by driver --json "$js" >> "$CHAIN" 2>&1 \
      || log "  grade.py refused the $kind event (see chain.log); the mutation record stands"
  done <<< "$events"
}

# ---------------------------------------------------------------- accept and approve
# .milestones/acceptance/N.json, written by `accept`:
#   {"schema": 1, "milestone": N, "source": {"file": MILESTONES_FILE, "blob": <its git blob id>},
#    "criteria": [{"id": "N.c<i>", "text": "...", "evidence": null | {...}, "context": [...]}]}
# evidence of a passing step:  {"kind": "bundle", "bundle", "step", "tests", "seal", "sha", "tree",
#                               "definition_hash", "where", "recorded_at"}
# evidence of a caught mutation: {"kind": "mutation", "record": <line>, "patch", "criterion",
#                               "baseline_bundle", "baseline_seal", "patched_bundle", "patched_seal",
#                               "tree", "definition_hash", "recorded_at"}
# context: [{"source": "evaluator", "text", "at"}], reviewer-grade and never evidence. There is no
# waiver field: a criterion is waived only by a criterion-waiver approval (approve).

milestone_criteria() {
  # milestone_criteria <n>: milestone <n>'s exit criteria as a JSON array of strings, from the
  # section's paragraph that begins "Exit:" (up to a blank line or a heading), split at semicolons
  # and at sentence ends (".", "!" or "?" followed by the end or by a space and a word that does
  # not start lowercase), never inside (), [], {} or `code`. Errors go to stderr and return 1.
  local sec
  [[ -f "$REPO/$MILESTONES_FILE" ]] || { echo "no milestones file $MILESTONES_FILE" >&2; return 1; }
  sec="$(milestone_section "$1")" || { echo "could not read $MILESTONES_FILE" >&2; return 1; }
  [[ -n "$sec" ]] || { echo "no '## Milestone $1' section in $MILESTONES_FILE" >&2; return 1; }
  python3 -c '
import json, re, sys
lines = sys.stdin.read().split("\n")
start = next((i for i, l in enumerate(lines) if re.match(r"^\s*Exit:", l)), None)
if start is None:
    sys.exit("the milestone section has no paragraph beginning Exit:")
para = []
for l in lines[start:]:
    if not l.strip() or l.startswith("#"):
        break
    para.append(l.strip())
s = re.sub(r"^Exit:\s*", "", re.sub(r"\s+", " ", " ".join(para)))
out, cur, depth, code = [], "", 0, False
for i, c in enumerate(s):
    cur += c
    if c == "`":
        code = not code
    elif code:
        continue
    elif c in "([{":
        depth += 1
    elif c in ")]}":
        depth = max(0, depth - 1)
    elif depth == 0 and (c == ";" or (c in ".!?" and re.match(r"\s*$|\s+[^a-z]", s[i + 1:]))):
        out.append(cur)
        cur = ""
out.append(cur)
crit = [x for x in (re.sub(r"[\s;.!?]+$", "", x).strip() for x in out) if x]
if not crit:
    sys.exit("the Exit: paragraph holds no criterion")
print(json.dumps(crit))' <<< "$sec"
}

accept_bundle_evidence() {
  # accept_bundle_evidence <n> <bundle>#<step>:<test id>[,<test id>...]: the evidence object as JSON
  # on stdout, or the reason on stdout and 1. The bundle must be sealed now, milestone <n>'s,
  # produced by integrate (host-integrate or sandbox-integration), clean, with the step passed, the
  # step log matching its sealed sha256, and every test id in that log as a whole token.
  local n="$1" spec="$2" path rest step tests rel
  [[ "$spec" == *"#"*":"* ]] || { echo "want bundle:<bundle>#<step>:<test id>[,<test id>...]"; return 1; }
  path="${spec%%#*}"; rest="${spec#*#}"; step="${rest%%:*}"; tests="${rest#*:}"
  rel="${path#"$REPO"/}"; rel="${rel%/}"
  if [[ ! "$rel" =~ ^logs/milestones/evidence/[A-Za-z0-9._-]+$ || "$rel" == *..* ]]; then
    echo "$path is not a bundle directly under logs/milestones/evidence/"; return 1
  fi
  [[ -f "$REPO/$rel/evidence.json" ]] || { echo "no bundle $rel"; return 1; }
  bundle_sealed "$rel" || { echo "$rel/evidence.json does not match exactly one seal in chain.log (unsealed or altered)"; return 1; }
  python3 - "$REPO/$rel" "$rel" "$n" "$step" "$tests" "$(seal_of "$rel")" <<'PY'
import hashlib, json, os, re, sys
b, rel, n, step, tests, seal = sys.argv[1:]
def no(msg):
    print(msg)
    sys.exit(1)
try:
    d = json.load(open(os.path.join(b, "evidence.json")))
except Exception as e:
    no("cannot read %s/evidence.json: %s" % (rel, e))
if str(d.get("milestone")) != n:
    no("%s is milestone %s's bundle, not %s's" % (rel, d.get("milestone"), n))
if d.get("produced_by") != "integrate" or d.get("where") not in ("host-integrate", "sandbox-integration"):
    no("%s was produced by %s at %s; only an integrate bundle (host-integrate or sandbox-integration) is evidence" % (rel, d.get("produced_by"), d.get("where")))
if d.get("dirty") is not False:
    no("%s is dirty; a dirty bundle is never evidence" % rel)
ids = tests.split(",")
if any(not t.strip() for t in ids):
    no("name one or more test ids, comma separated, none empty")
st = [s for s in d.get("steps") or [] if isinstance(s, dict) and s.get("name") == step]
if len(st) != 1:
    no("%s has no step named %s (its steps: %s)" % (rel, step, " ".join(str(s.get("name")) for s in d.get("steps") or [] if isinstance(s, dict))))
s = st[0]
if s.get("status") != "pass":
    no("step %s in %s did not pass (%s)" % (step, rel, s.get("status")))
log = s.get("log") or ""
if not re.match(r"^steps/[A-Za-z0-9._-]+\.log$", log) or not os.path.isfile(os.path.join(b, log)):
    no("step %s has no log in %s" % (step, rel))
data = open(os.path.join(b, log), "rb").read()
if not s.get("log_sha256") or hashlib.sha256(data).hexdigest() != s.get("log_sha256"):
    no("the log of step %s does not match the sha256 sealed in %s/evidence.json" % (step, rel))
text = data.decode("utf-8", "replace")
missing = [t for t in ids if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(t) + r"(?![A-Za-z0-9_])", text)]
if missing:
    no("test ids absent from step %s's log: %s" % (step, ", ".join(missing)))
tree, dh = d.get("tree"), d.get("definition_hash")
if not (isinstance(tree, str) and re.match(r"^[0-9a-f]{40,64}$", tree) and isinstance(dh, str) and re.match(r"^[0-9a-f]{64}$", dh)):
    no("%s lacks a tree or a definition hash" % rel)
print(json.dumps({"kind": "bundle", "bundle": rel, "step": step, "tests": ids, "seal": seal, "sha": d.get("sha"),
                  "tree": tree, "definition_hash": dh, "where": d.get("where")}))
PY
}

accept_mutation_evidence() {
  # accept_mutation_evidence <n> <criterion id> <line number or patched seal>: the evidence object as
  # JSON on stdout, or the reason and 1. The record in .milestones/mutations/<n>.jsonl must be
  # milestone <n>'s, verdict caught, citing the criterion (its id, its index, "<id or index>: ..."
  # or its text), with both bundles sealed now at the seals the record holds.
  local n="$1" cid="$2" sel="$3" out bb bs pb ps ev
  out="$(python3 - "$REPO/.milestones/mutations/$n.jsonl" "$REPO/.milestones/acceptance/$n.json" "$n" "$cid" "$sel" <<'PY'
import json, re, sys
mf, af, n, cid, sel = sys.argv[1:]
def no(msg):
    print(msg)
    sys.exit(1)
try:
    crit = [c for c in json.load(open(af))["criteria"] if c.get("id") == cid]
    lines = open(mf).read().split("\n")
except Exception as e:
    no("cannot read the mutation records or the acceptance record: %s" % e)
if len(crit) != 1:
    no("no criterion %s in the acceptance record" % cid)
idx, text = cid.split(".c", 1)[1], crit[0].get("text")
recs = []
for i, l in enumerate(lines, 1):
    if not l.strip():
        continue
    try:
        r = json.loads(l)
    except Exception:
        r = None
    if (re.match(r"^[0-9]+$", sel) and i == int(sel)) or (re.match(r"^[0-9a-f]{64}$", sel) and isinstance(r, dict) and r.get("patched_seal") == sel):
        recs.append((i, r))
if not re.match(r"^([0-9]+|[0-9a-f]{64})$", sel):
    no("mutation:<line number of .milestones/mutations/%s.jsonl or a patched seal>" % n)
if len(recs) != 1 or not isinstance(recs[0][1], dict):
    no("mutation:%s selects %d readable records in .milestones/mutations/%s.jsonl" % (sel, len(recs), n))
line, r = recs[0]
if str(r.get("milestone")) != n:
    no("record %d is milestone %s's" % (line, r.get("milestone")))
if r.get("verdict") != "caught":
    no("record %d's verdict is %s; only a caught mutation is evidence" % (line, r.get("verdict")))
if r.get("criterion_kind") == "appendix":
    no("record %d cites an appendix section (criterion_kind=appendix); an appendix result is recorded "
       "against that section and never satisfies exit criterion %s, though it may be cited as context" % (line, cid))
c = str(r.get("criterion") or "")
if not (c in (cid, idx, text) or re.match(r"^(%s|%s)\s*[:)]" % (re.escape(cid), re.escape(idx)), c)):
    no("record %d cites criterion '%s', not %s" % (line, c, cid))
for k in ("baseline_bundle", "patched_bundle"):
    if not re.match(r"^logs/milestones/evidence/[A-Za-z0-9._-]+$", str(r.get(k))) or ".." in str(r.get(k)):
        no("record %d's %s is not a bundle path" % (line, k))
if not (re.match(r"^[0-9a-f]{40,64}$", str(r.get("tree"))) and re.match(r"^[0-9a-f]{64}$", str(r.get("definition_hash")))):
    no("record %d lacks a tree or a definition hash" % line)
ev = {"kind": "mutation", "record": line, "patch": r.get("patch"), "criterion": c,
      "baseline_bundle": r["baseline_bundle"], "baseline_seal": r.get("baseline_seal"),
      "patched_bundle": r["patched_bundle"], "patched_seal": r.get("patched_seal"),
      "tree": r["tree"], "definition_hash": r["definition_hash"]}
print("\t".join([r["baseline_bundle"], str(r.get("baseline_seal")), r["patched_bundle"], str(r.get("patched_seal")), json.dumps(ev)]))
PY
)" || { echo "$out"; return 1; }
  IFS=$'\t' read -r bb bs pb ps ev <<< "$out"
  if ! bundle_sealed "$bb" || [[ "$(seal_of "$bb")" != "$bs" ]]; then echo "the baseline bundle $bb does not match the seal the record holds"; return 1; fi
  if ! bundle_sealed "$pb" || [[ "$(seal_of "$pb")" != "$ps" ]]; then echo "the patched bundle $pb does not match the seal the record holds"; return 1; fi
  echo "$ev"
}

acceptance_init() {
  # acceptance_init <n>: write .milestones/acceptance/<n>.json from milestone <n>'s Exit paragraph,
  # printing one "  <id>  <text>" line per criterion, and log the summary. It replaces whatever is
  # there: the caller decides whether replacing is allowed. Any failure exits 2 with the reason.
  local n="$1" rel f blob crit out
  rel=".milestones/acceptance/$n.json"; f="$REPO/$rel"
  [[ -f "$REPO/$MILESTONES_FILE" ]] || die "accept: no milestones file $MILESTONES_FILE (MILESTONES_FILE in .milestones/config); nothing written"
  blob="$(git hash-object -- "$REPO/$MILESTONES_FILE")" && [[ "$blob" =~ ^[0-9a-f]{40,64}$ ]] \
    || die "accept: git hash-object $MILESTONES_FILE failed; nothing written"
  crit="$(milestone_criteria "$n" 2>&1)" || die "accept milestone $n: $crit; nothing written"
  mkdir -p "$(dirname "$f")" || die "accept: cannot create $(dirname "$rel")"
  out="$(python3 - "$f" "$n" "$MILESTONES_FILE" "$blob" "$crit" <<'PY'
import json, os, sys
f, n, src, blob, crit = sys.argv[1:]
doc = {"schema": 1, "milestone": int(n), "source": {"file": src, "blob": blob},
       "criteria": [{"id": "%s.c%d" % (n, i + 1), "text": t, "evidence": None, "context": []}
                    for i, t in enumerate(json.loads(crit))]}
with open(f + ".tmp", "w") as o:
    json.dump(doc, o, indent=2)
    o.write("\n")
os.replace(f + ".tmp", f)
for c in doc["criteria"]:
    print("  %s  %s" % (c["id"], c["text"]))
PY
)" || die "accept: could not write $rel"
  log "accept milestone $n: $rel written from $MILESTONES_FILE (blob ${blob:0:12}), $(grep -c . <<< "$out") criteria"
  echo "$out"
}

do_accept() {
  local n="${MILESTONES[0]:-}" usage rel f
  usage="accept N --init [--force] | accept N --criterion N.c<i> [--evidence bundle:<bundle>#<step>:<test id>[,<test id>...] | --evidence mutation:<line or patched seal>] [--context evaluator:<text>]"
  [[ "$n" =~ ^[0-9]+$ ]] || die "accept needs a milestone number: $usage"
  rel=".milestones/acceptance/$n.json"; f="$REPO/$rel"
  if (( ACCEPT_INIT )); then
    [[ -z "$ACCEPT_CRITERION$ACCEPT_EVIDENCE$ACCEPT_CONTEXT" ]] || die "accept --init takes no --criterion, --evidence or --context: $usage"
    if [[ -e "$f" ]] && (( ! ACCEPT_FORCE )); then
      die "accept: $rel exists; accept $n --init --force replaces it and drops its evidence and context"
    fi
    acceptance_init "$n"
    return 0
  fi

  (( ! ACCEPT_FORCE )) || die "--force belongs to accept N --init"
  [[ -n "$ACCEPT_CRITERION" ]] || die "accept: name the criterion: $usage"
  [[ -n "$ACCEPT_EVIDENCE$ACCEPT_CONTEXT" ]] || die "accept: give --evidence or --context: $usage"
  [[ "$ACCEPT_CRITERION" =~ ^$n\.c[0-9]+$ ]] || die "accept: '$ACCEPT_CRITERION' is not a criterion id of milestone $n (N.c<i>)"
  [[ -f "$f" ]] || die "accept: no $rel; run accept $n --init first"
  [[ -z "$ACCEPT_CONTEXT" || "$ACCEPT_CONTEXT" == evaluator:?* ]] || die "accept: --context is evaluator:<text>; context is recorded beside a criterion and is never evidence"
  local ev="" why
  case "$ACCEPT_EVIDENCE" in
    "") ;;
    bundle:*)   ev="$(accept_bundle_evidence "$n" "${ACCEPT_EVIDENCE#bundle:}")" || { why="$ev"; log "accept milestone $n refused for $ACCEPT_CRITERION: $why"; exit 2; } ;;
    mutation:*) ev="$(accept_mutation_evidence "$n" "$ACCEPT_CRITERION" "${ACCEPT_EVIDENCE#mutation:}")" || { why="$ev"; log "accept milestone $n refused for $ACCEPT_CRITERION: $why"; exit 2; } ;;
    *) die "accept: --evidence is bundle:<bundle>#<step>:<test ids> or mutation:<line or patched seal>" ;;
  esac
  why="$(python3 - "$f" "$n" "$ACCEPT_CRITERION" "$ev" "${ACCEPT_CONTEXT#evaluator:}" "$(date -Is)" <<'PY'
import json, os, sys
f, n, cid, ev, ctx, at = sys.argv[1:]
try:
    doc = json.load(open(f))
    crit = [c for c in doc["criteria"] if isinstance(c, dict) and c.get("id") == cid]
except Exception as e:
    print("cannot read %s: %s" % (f, e))
    sys.exit(1)
if str(doc.get("milestone")) != n or len(crit) != 1:
    print("no criterion %s in %s" % (cid, f))
    sys.exit(1)
c = crit[0]
if ev:
    e = json.loads(ev)
    e["recorded_at"] = at
    c["evidence"] = e
if ctx:
    c.setdefault("context", []).append({"source": "evaluator", "text": ctx, "at": at})
with open(f + ".tmp", "w") as o:
    json.dump(doc, o, indent=2)
    o.write("\n")
os.replace(f + ".tmp", f)
PY
)" || { log "accept milestone $n refused for $ACCEPT_CRITERION: $why"; exit 2; }
  [[ -z "$ev" ]] || log "accept milestone $n: $ACCEPT_CRITERION evidence $ACCEPT_EVIDENCE"
  [[ -z "$ACCEPT_CONTEXT" ]] || log "accept milestone $n: $ACCEPT_CRITERION evaluator context recorded (context, not evidence)"
  # R7: the verb that performs the binding records it, so the ledger says which criterion was bound,
  # against which spec version, on which candidate revision, with what evidence. The record in
  # .milestones/acceptance/N.json stays the thing acceptance_complete reads; this event decides
  # nothing and is read by nothing that decides (R11). Its criterion is the record's.
  local aev=""
  aev="$(python3 - "$f" "$ACCEPT_CRITERION" "$ev" "${ACCEPT_CONTEXT#evaluator:}" <<'PY'
import json, sys
f, cid, ev, ctx = sys.argv[1:]
try:
    doc = json.load(open(f))
except Exception:
    sys.exit(1)
crit = [c for c in doc.get("criteria") or [] if isinstance(c, dict) and c.get("id") == cid]
e = json.loads(ev) if ev else None
out = {"criterion": cid, "verdict": "evidence" if e else "unmet"}
if crit and crit[0].get("text"):
    out["criterion_text"] = crit[0]["text"]
blob = (doc.get("source") or {}).get("blob")
if blob:
    out["spec_blob"] = blob            # the spec version the criterion was judged against
if ctx:
    out["evaluator"] = ctx             # reviewer-grade context, never evidence: no status is claimed
if e:
    out["status"] = "verified"         # a criterion bound to evidence that a gate produced
    for k, v in (("tree", e.get("tree")), ("sha", e.get("sha")),
                 ("gate_hash", e.get("definition_hash")), ("where", e.get("where"))):
        if v:
            out[k] = v
    if e.get("kind") == "bundle":
        out["evidence_kind"] = "bundle-step"
        out["bundle"], out["step"] = e.get("bundle"), e.get("step")
        out["test_ids"] = e.get("tests") or []
        out["produced_by"] = "integrate"
        if e.get("seal"):
            out["seal"] = e["seal"]
    elif e.get("kind") == "mutation":
        out["evidence_kind"] = "mutation"
        out["mutation"] = e.get("patched_seal") or str(e.get("record"))
        out["bundle"] = e.get("patched_bundle")
        out["produced_by"] = "mutate"
        if e.get("patched_seal"):
            out["seal"] = e["patched_seal"]
print(json.dumps(out))
PY
)" || aev=""
  [[ -z "$aev" ]] || emit_event acceptance "$n" "$aev"
}

ACC_CRIT_STATE=""; ACC_CRIT_WHY=""; ACC_CRIT_FRESH=""
acceptance_criteria_state() {
  # acceptance_criteria_state <n>: ACC_CRIT_STATE becomes ok, missing, invalid or error for
  # .milestones/acceptance/<n>.json against milestone <n>'s Exit: paragraph as it reads now, with
  # the reason in ACC_CRIT_WHY and the freshly extracted criteria (JSON) in ACC_CRIT_FRESH. This is
  # the one comparison: acceptance_complete and the launch check both read it. It sets variables
  # rather than printing, so no caller loses them to a command substitution's subshell.
  local n="$1" f="$REPO/.milestones/acceptance/$1.json" out
  ACC_CRIT_STATE=""; ACC_CRIT_WHY=""; ACC_CRIT_FRESH=""
  ACC_CRIT_FRESH="$(milestone_criteria "$n" 2>&1)" || {
    ACC_CRIT_WHY="the exit criteria cannot be read from $MILESTONES_FILE: $ACC_CRIT_FRESH"
    ACC_CRIT_FRESH=""; ACC_CRIT_STATE=error; return 0; }
  [[ -f "$f" ]] || { ACC_CRIT_STATE=missing; return 0; }
  out="$(python3 - "$f" "$n" "$ACC_CRIT_FRESH" <<'PY'
import json, sys
f, n, fresh = sys.argv[1:]
try:
    doc = json.load(open(f))
    crit = doc["criteria"]
    have = [(c["id"], c["text"]) for c in crit]
except Exception as e:
    print("%s is not a readable acceptance record (%s)" % (f, e))
    sys.exit(0)
if str(doc.get("milestone")) != n or not crit:
    print("%s is not an acceptance record of milestone %s with criteria" % (f, n))
    sys.exit(0)
if have != [("%s.c%d" % (n, i + 1), t) for i, t in enumerate(json.loads(fresh))]:
    print("its criteria differ from the Exit paragraph in the milestones file now; accept %s --init --force re-extracts them" % n)
    sys.exit(0)
print("ok")
PY
)" || { ACC_CRIT_WHY="could not check $f"; ACC_CRIT_STATE=error; return 0; }
  [[ "$out" == ok ]] || { ACC_CRIT_WHY="$out"; ACC_CRIT_STATE=invalid; return 0; }
  ACC_CRIT_STATE=ok
}

acceptance_criterion_lines() {
  # "  <N.c<i>>: <text>" per criterion of .milestones/acceptance/<n>.json; nothing when it is absent
  # or unreadable. The brief carries these lines so the builder cites ids instead of restating text.
  local f="$REPO/.milestones/acceptance/$1.json"
  [[ -f "$f" ]] || return 0
  python3 - "$f" <<'PY'
import json, sys
try:
    doc = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(0)
for c in doc.get("criteria") or []:
    if isinstance(c, dict) and c.get("id"):
        print("  %s: %s" % (c["id"], c.get("text") or ""))
PY
}

acceptance_launch_check() {
  # acceptance_launch_check <n>: R32. The acceptance record is the single copy of milestone <n>'s
  # exit criteria, so a launch writes it when it is absent and refuses (exit 2) when it no longer
  # matches the Exit: paragraph or when no criteria extract. Nothing is launched either way.
  local n="$1" out l
  acceptance_criteria_state "$n"
  if [[ "$ACC_CRIT_STATE" == missing ]]; then
    out="$(acceptance_init "$n")" || { log "refused: milestone $n has no acceptance record and none could be written"; exit 2; }
    while IFS= read -r l; do [[ -z "$l" ]] || log "$l"; done <<< "$out"
    acceptance_criteria_state "$n"
  fi
  case "$ACC_CRIT_STATE" in
    ok) return 0 ;;
    error) log "refused: milestone $n cannot be launched: $ACC_CRIT_WHY" ;;
    *)     log "refused: milestone $n cannot be launched: .milestones/acceptance/$n.json is the single copy of its exit criteria, and $ACC_CRIT_WHY" ;;
  esac
  log "  nothing launched; the brief carries the criterion ids, so the milestone waits until the record and the spec agree"
  exit 2
}

ACCEPT_STATE=""; ACCEPT_UNMET=""; ACCEPT_IDS=""
acceptance_complete() {
  # acceptance_complete <n> <tree> <definition hash>: 0 when every criterion in
  # .milestones/acceptance/<n>.json, whose criteria still equal the Exit paragraph's, has evidence
  # recorded on <tree> (or a tree differing from it only in METADATA_ALLOWLIST paths) and exactly
  # <definition hash>, whose seals still hold, or is waived by a
  # criterion-waiver approval committed at HEAD. Otherwise 1, with ACCEPT_STATE (missing, invalid,
  # incomplete or error), ACCEPT_UNMET ("<id>: <why>" lines, or the one reason) and ACCEPT_IDS
  # (the ids that still need evidence). This is the boundary `integrate --evidence` reuses.
  local n="$1" tree="$2" def="$3" f="$REPO/.milestones/acceptance/$1.json" approvals waived fresh out kind id et a b c d trc
  ACCEPT_STATE=""; ACCEPT_UNMET=""; ACCEPT_IDS=""
  acceptance_criteria_state "$n"
  fresh="$ACC_CRIT_FRESH"
  case "$ACC_CRIT_STATE" in
    error)   ACCEPT_STATE=error; ACCEPT_UNMET="$ACC_CRIT_WHY"; return 1 ;;
    invalid) ACCEPT_STATE=invalid; ACCEPT_UNMET="$ACC_CRIT_WHY"; return 1 ;;
    missing)
      ACCEPT_STATE=missing
      ACCEPT_IDS="$(python3 -c 'import json, sys; print(" ".join("%s.c%d" % (sys.argv[1], i + 1) for i in range(len(json.loads(sys.argv[2])))))' "$n" "$fresh")"
      return 1 ;;
  esac
  approvals="$(approval_entries "$n" HEAD)" \
    || { ACCEPT_STATE=error; ACCEPT_UNMET="could not read .milestones/approvals/$n.md at HEAD"; return 1; }
  waived="$(awk -F'\t' '$1 == "criterion-waiver" { print $6 }' <<< "$approvals")"
  out="$(python3 - "$f" "$n" "$tree" "$def" "$fresh" "$waived" <<'PY'
import json, re, sys
f, n, tree, dh, fresh, waived = sys.argv[1:]
waived = set(waived.split())
try:
    # acceptance_criteria_state has already compared these criteria with the Exit paragraph.
    crit = json.load(open(f))["criteria"]
except Exception as e:
    print("invalid\t-\t%s is not a readable acceptance record (%s)" % (f, e))
    sys.exit(0)
for c in crit:
    cid, e = c["id"], c.get("evidence")
    if cid in waived:
        print("waived\t" + cid)
    elif not isinstance(e, dict):
        print("unmet\t%s\tno evidence%s" % (cid, " (evaluator context is not evidence)" if c.get("context") else ""))
    elif not isinstance(e.get("tree"), str) or not re.match(r"^[0-9a-f]{40,64}$", e.get("tree")):
        print("unmet\t%s\tits evidence names no tree" % cid)
    elif e.get("definition_hash") != dh:
        print("unmet\t%s\tits evidence has gate definition %s, the gate ran with %s" % (cid, str(e.get("definition_hash"))[:12], dh[:12]))
    elif e.get("kind") == "bundle":
        print("bundle\t%s\t%s\t%s\t%s" % (cid, e["tree"], e.get("bundle"), e.get("seal")))
    elif e.get("kind") == "mutation":
        print("mutation\t%s\t%s\t%s\t%s\t%s\t%s" % (cid, e["tree"], e.get("baseline_bundle"), e.get("baseline_seal"), e.get("patched_bundle"), e.get("patched_seal")))
    else:
        print("unmet\t%s\tunknown evidence kind %s" % (cid, e.get("kind")))
PY
)" || { ACCEPT_STATE=error; ACCEPT_UNMET="could not check $f"; return 1; }
  while IFS=$'\t' read -r kind id et a b c d; do
    case "$kind" in
      invalid) ACCEPT_STATE=invalid; ACCEPT_UNMET="$et"; return 1 ;;
      waived) ;;
      unmet) ACCEPT_UNMET+="$id: $et"$'\n'; ACCEPT_IDS+="$id " ;;
    esac
    if [[ "$kind" == bundle || "$kind" == mutation ]] && [[ "$et" != "$tree" ]]; then
      # Evidence recorded before a metadata commit (a STATUS row, an approval) still names this tree.
      trc=0; outside_metadata "$et" "$tree" || trc=$?
      if (( trc == 1 )); then
        ACCEPT_UNMET+="$id: its evidence is on tree ${et:0:12}, which differs from the gated tree ${tree:0:12} outside the metadata allowlist: $OUTSIDE_METADATA"$'\n'; ACCEPT_IDS+="$id "; continue
      elif (( trc )); then
        ACCEPT_UNMET+="$id: could not compare its evidence tree ${et:0:12} with the gated tree ${tree:0:12}"$'\n'; ACCEPT_IDS+="$id "; continue
      fi
    fi
    case "$kind" in
      invalid|waived|unmet) ;;
      bundle)
        if ! bundle_sealed "$a" || [[ "$(seal_of "$a")" != "$b" ]]; then
          ACCEPT_UNMET+="$id: its evidence bundle $a no longer matches the seal recorded"$'\n'; ACCEPT_IDS+="$id "
        fi ;;
      mutation)
        if ! bundle_sealed "$a" || [[ "$(seal_of "$a")" != "$b" ]] || ! bundle_sealed "$c" || [[ "$(seal_of "$c")" != "$d" ]]; then
          ACCEPT_UNMET+="$id: its mutation bundles no longer match the seals recorded"$'\n'; ACCEPT_IDS+="$id "
        fi ;;
      *) ACCEPT_STATE=error; ACCEPT_UNMET="unexpected acceptance check output: $kind"; return 1 ;;
    esac
  done <<< "$out"
  ACCEPT_UNMET="${ACCEPT_UNMET%$'\n'}"; ACCEPT_IDS="${ACCEPT_IDS% }"
  [[ -z "$ACCEPT_IDS" ]] || { ACCEPT_STATE=incomplete; return 1; }
}

acceptance_refusal() {
  # acceptance_refusal <n> <bundle>: integrate's refusal when acceptance_complete failed: the sealed
  # bundle and the exact commands that record evidence or ask for a waiver.
  local n="$1" rel="$2" id l
  log "integrate milestone $n: refused: acceptance incomplete ($ACCEPT_STATE); the gate passed and the merge stays local"
  log "  sealed bundle: $rel"
  case "$ACCEPT_STATE" in
    missing) log "  no .milestones/acceptance/$n.json; record the exit criteria first:"
             log "    $SELF accept $n --init" ;;
    invalid) log "  $ACCEPT_UNMET"
             log "    $SELF accept $n --init --force" ;;
    incomplete) while IFS= read -r l; do log "  unmet $l"; done <<< "$ACCEPT_UNMET" ;;
    *) log "  $ACCEPT_UNMET" ;;
  esac
  [[ -n "$ACCEPT_IDS" ]] || return 0
  log "  record evidence for each criterion (a step of this bundle that passed and the test ids its log shows), then run integrate again:"
  for id in $ACCEPT_IDS; do
    log "    $SELF accept $n --criterion $id --evidence bundle:$rel#<step>:<test id>[,<test id>...]"
  done
  log "  or a caught mutation citing the criterion: $SELF accept $n --criterion <id> --evidence mutation:<line of .milestones/mutations/$n.jsonl>"
  log "  or an owner waiver, typed by the owner at a terminal: $SELF approve $n criterion-waiver $ACCEPT_IDS"
}

approve_candidate_head() {
  # The commit whose blobs an approval binds: --ref, else the sandbox branch (--sandbox, else
  # milestone <n>'s STATUS.md Sandbox cell) when it is not merged yet, else HEAD.
  local n="$1" id="${SANDBOX:-}" h rc=0
  if [[ -n "$MUTATE_REF" ]]; then
    [[ -z "$id" ]] || { echo "approve: give --ref or --sandbox, not both" >&2; return 1; }
    git rev-parse --verify -q "$MUTATE_REF^{commit}" || { echo "approve: --ref $MUTATE_REF is not a commit" >&2; return 1; }
    return 0
  fi
  [[ -n "$id" ]] || id="$(status_sandbox_cell "$n")"
  if [[ -n "$id" ]]; then
    [[ "$id" =~ $SANDBOX_ID_RE && "$id" != *..* ]] || { echo "approve: '$id' is not a sandbox id" >&2; return 1; }
    h="$(git rev-parse --verify -q "refs/heads/agent-sandbox/$id^{commit}")" || { echo "approve: no branch agent-sandbox/$id" >&2; return 1; }
    git merge-base --is-ancestor "$h" HEAD || rc=$?
    if (( rc == 0 )); then git rev-parse --verify -q "HEAD^{commit}" || { echo "approve: HEAD does not resolve" >&2; return 1; }
    elif (( rc == 1 )); then echo "$h"
    else echo "approve: git merge-base failed (exit $rc)" >&2; return 1; fi
    return 0
  fi
  git rev-parse --verify -q "HEAD^{commit}" || { echo "approve: HEAD does not resolve" >&2; return 1; }
}

do_approve() {
  local n="${MILESTONES[0]:-}" kind="$APPROVE_KIND" usage rel f at head="" typed p h hash ids st existed=1 sha
  local items=("${APPROVE_ITEMS[@]}") entries=()
  usage="approve N criterion-waiver N.c<i>... | approve N weakening <hit kind> <path>... | approve N gate-config <path>... | approve N gate-definition | approve N budget <name>...  ([--sandbox ID | --ref REF] picks the candidate head for blob ids; --as supervisor records it without the owner, only when APPROVAL_MODE=supervisor and never for a criterion waiver)"
  [[ "$n" =~ ^[0-9]+$ && -n "$kind" ]] || die "approve needs a milestone and a kind: $usage"
  local by=owner
  if [[ "$APPROVE_AS" == supervisor ]]; then
    # The owner chose an unattended run (APPROVAL_MODE=supervisor). The supervisor records the
    # approval itself, and the entry says so: by=supervisor, confirm="-", and a reason. A criterion
    # waiver is never self-granted: acceptance still needs real evidence or the owner.
    [[ "$APPROVAL_MODE" == supervisor ]] \
      || die "approve --as supervisor refused: APPROVAL_MODE is '$APPROVAL_MODE'. Set APPROVAL_MODE=supervisor in .milestones/config to let the supervisor approve. Nothing written."
    [[ "$kind" != criterion-waiver ]] \
      || die "approve --as supervisor refused: a criterion waiver says a criterion was met without evidence, so it is the owner's. Nothing written."
    by=supervisor
    # R26, enforced for the one case a comparison verdict can reach: a self-granted budget
    # extension. A verdict is never sufficient grounds for one, so an entry whose only supporting
    # evidence would be its comparison field is refused. Weakening and gate-config approvals stay
    # unconditional under APPROVAL_MODE=supervisor; nothing puts a verdict in theirs (KTD5).
    if [[ "$kind" == budget && -n "$APPROVE_COMPARISON" ]]; then
      local why="${APPROVE_REASON//[[:space:]]/}"
      [[ -n "$why" && "$why" != "$APPROVE_COMPARISON" ]] \
        || die "approve --as supervisor refused: the only evidence for this budget extension is the comparison verdict '$APPROVE_COMPARISON', and a verdict alone never grants an attempt (R26). Give the reason the budget should extend with --reason. Nothing written."
    fi
  else
    # Consent is typed by the owner at a terminal. Nothing is read or written before this check, and
    # there is no flag or variable that stands in for it.
    [[ -t 0 ]] || die "approve refused: stdin is not a terminal. An owner approval is typed by the owner at an interactive terminal; a headless shell cannot give one. Nothing written."
  fi
  rel=".milestones/approvals/$n.md"; f="$REPO/$rel"
  at="$(date -Is)"
  [[ -z "$APPROVE_COMPARISON" || "$APPROVE_COMPARISON" =~ ^[a-z-]+$ ]] \
    || die "approve: comparison '$APPROVE_COMPARISON' is not a verdict word. Nothing written."
  entry() {
    local confirm="approve $n $kind" tail=""
    if [[ "$by" == supervisor ]]; then confirm="-"; tail=" by=supervisor reason=\"${APPROVE_REASON:-recorded by the supervisor under APPROVAL_MODE=supervisor}\""
    else tail=" by=owner"; fi
    # A budget extension carries the comparison answer consulted before it in its own field, so
    # the R26 rule above matches a structured value rather than free text.
    [[ "$kind" != budget || -z "$APPROVE_COMPARISON" ]] || tail+=" comparison=$APPROVE_COMPARISON"
    printf -- '- approved %s milestone=%s kind=%s hit=%s path=%s blob=%s hash=%s criterion=%s budget=%s confirm="%s"%s' \
      "$at" "$n" "$kind" "$1" "$2" "$3" "$4" "$5" "$6" "$confirm" "$tail"
  }
  path_ok() { [[ -n "$1" && "$1" != /* && "$1" != *'"'* && "$1" =~ ^[[:print:]]+$ && "/$1/" != */../* ]]; }
  case "$kind" in
    criterion-waiver)
      (( ${#items[@]} )) || die "approve: name the criteria: $usage"
      [[ -f "$REPO/.milestones/acceptance/$n.json" ]] || die "approve: no .milestones/acceptance/$n.json; run accept $n --init first. Nothing written."
      ids="$(python3 -c 'import json, sys; print(" ".join(c["id"] for c in json.load(open(sys.argv[1]))["criteria"]))' "$REPO/.milestones/acceptance/$n.json")" \
        || die "approve: cannot read .milestones/acceptance/$n.json. Nothing written."
      for p in "${items[@]}"; do
        [[ "$p" =~ ^$n\.c[0-9]+$ && " $ids " == *" $p "* ]] || die "approve: no criterion $p in .milestones/acceptance/$n.json (its ids: $ids). Nothing written."
        entries+=("$(entry - - - - "$p" -)")
      done ;;
    weakening|gate-config)
      local hit=-
      if [[ "$kind" == weakening ]]; then
        hit="${items[0]:-}"
        [[ " $WEAKENING_KINDS " == *" $hit "* ]] || die "approve: '$hit' is not a hit kind ($WEAKENING_KINDS). Nothing written."
        items=("${items[@]:1}")
      fi
      (( ${#items[@]} )) || die "approve: name the paths: $usage"
      head="$(approve_candidate_head "$n")" || die "approve: no candidate head. Nothing written."
      for p in "${items[@]}"; do
        path_ok "$p" || die "approve: '$p' is not a repository-relative path without quotes. Nothing written."
        h="$(path_blob "$head" "$p")" || die "approve: git could not read $p at ${head:0:12}. Nothing written."
        entries+=("$(entry "$hit" "\"$p\"" "$h" - - -)")
      done ;;
    gate-definition)
      (( ${#items[@]} == 0 )) || die "approve: gate-definition takes no items: $usage"
      require_gate
      hash="$(gate_definition_hash)"
      [[ "$hash" =~ ^[0-9a-f]{64}$ ]] || die "approve: could not compute the gate definition hash. Nothing written."
      entries+=("$(entry - - - "$hash" - -)") ;;
    budget)
      (( ${#items[@]} )) || die "approve: name the budgets: $usage"
      local bst brow seen=" "
      bst="$(budget_state "$n" 2>&1)" || die "approve: the budgets of milestone $n cannot be read: $bst. Nothing written."
      for p in "${items[@]}"; do
        [[ " $BUDGET_NAMES " == *" $p "* ]] || die "approve: '$p' is not a budget ($BUDGET_NAMES). Nothing written."
        [[ "$seen" != *" $p "* ]] || die "approve: $p is named twice; one approval allows one more attempt. Nothing written."
        seen+="$p "
        brow="$(awk -F'\t' -v b="$p" '$1 == b { print $2 " " $7 }' <<< "$bst")"
        [[ "${brow%% *}" == exhausted ]] \
          || die "approve: budget $p of milestone $n is not exhausted (${brow#* }); a budget approval is given once it is, and allows one more attempt. Nothing written."
        entries+=("$(entry - - - - - "$p")")
      done ;;
    *) die "approve: unknown kind '$kind': $usage" ;;
  esac
  git symbolic-ref -q HEAD > /dev/null || die "approve: HEAD is detached; check out the integration branch. Nothing written."
  st="$(git status --porcelain --untracked-files=all -- "$rel")" || die "approve: git status failed. Nothing written."
  [[ -z "$st" ]] || die "approve: $rel has uncommitted edits; a line not written by approve is never committed by it. Restore it (git checkout -- $rel, or remove it). Nothing written."
  echo "Milestone $n, approval of kind $kind${head:+ (blob ids at ${head:0:12})}:"
  printf '  %s\n' "${entries[@]}"
  if [[ "$by" == owner ]]; then
    echo "Type exactly: approve $n $kind"
    IFS= read -r typed || typed=""
    typed="${typed%$'\r'}"
    [[ "$typed" == "approve $n $kind" ]] || die "approve refused: the confirmation typed was not 'approve $n $kind'. Nothing written."
  fi
  git cat-file -e "HEAD:$rel" 2> /dev/null || existed=0
  mkdir -p "$(dirname "$f")" || die "approve: cannot create $(dirname "$rel"). Nothing written."
  if [[ ! -e "$f" ]]; then
    printf '# Approvals, milestone %s\n\nWritten only by run-milestones.sh approve; every line in another form is ignored.\nby=owner means the owner typed the confirmation at a terminal. by=supervisor means the\nsupervisor recorded it under APPROVAL_MODE=supervisor, which the owner chose.\n\n' "$n" > "$f" \
      || die "approve: cannot write $rel"
  fi
  printf '%s\n' "${entries[@]}" >> "$f" || die "approve: cannot write $rel"
  if ! git add -- "$rel" || ! git commit -q -m "approvals: milestone $n $kind ${APPROVE_ITEMS[*]}" -- "$rel" > /dev/null; then
    if (( existed )); then git reset -q -- "$rel" > /dev/null 2>&1; git checkout -q -- "$rel" > /dev/null 2>&1
    else git rm -q --cached -- "$rel" > /dev/null 2>&1; rm -f "$f"; fi
    die "approve: committing $rel failed; the file is restored and nothing is approved"
  fi
  sha="$(git rev-parse --short=12 HEAD)"
  log "approve milestone $n: $kind ${APPROVE_ITEMS[*]} committed in $rel as $sha$( [[ -z "$head" ]] || echo " (blobs at ${head:0:12})")"
  # One event per entry written, from the one place that writes them, so the ledger counts the
  # owner's approvals and the supervisor's own alike. A report that only saw the self-granted
  # ones would read as if the owner had approved nothing.
  local e
  for e in "${entries[@]}"; do
    emit_event approval "$n" "$(json_obj item_kind="$kind" approval="$e" granted_by="$by" \
      path="$(sed -n 's/.* path="\([^"]*\)".*/\1/p' <<< "$e")" \
      blob="$(sed -n 's/.* blob=\([^ ]*\) .*/\1/p' <<< "$e" | grep -v '^-$' || true)" \
      hash="$(sed -n 's/.* hash=\([^ ]*\) .*/\1/p' <<< "$e" | grep -v '^-$' || true)" \
      criterion="$(sed -n 's/.* criterion=\([^ ]*\) .*/\1/p' <<< "$e" | grep -v '^-$' || true)" \
      confirmed_at="$at" detail="${APPROVE_REASON:-typed by the owner at a terminal}" \
      comparison="$(sed -n 's/.* comparison=\([a-z-]*\)$/\1/p' <<< "$e")")"
  done
}

# ---------------------------------------------------------------- the comparison, consulted (U10)
# The driver asks `grade.py compare` at two points and records the answer; it never acts on it.
# Acting on a retry verdict is the supervisor's (SKILL.md's retry rule): the driver runs each gate
# step once, an attempt is a fresh invocation, and the supervisor is what decides to invoke again.
# A derived value never refuses a gate the supervisor asked for (R11, KTD4).
#
# Through uv, never through python3: compare's answer comes from duckdb, which the host's python3
# does not have, so the bare form would record `unknown` as every reason with nothing to notice.
CMP_VERDICTS="suspected-nondeterminism environment-associated step-history repeat first-observation unknown insufficient-reach"
CMP_VERDICT=""; CMP_ADVICE=""; CMP_LAYER=""; CMP_STEP=""; CMP_BUNDLE=""; CMP_TREE=""; CMP_REASON=""
CMP_ROW=""; CMP_ENGINE=""; CMP_LATEST_FAILED=""
compare_consult() {
  # compare_consult <n>: the comparison answer about milestone <n>'s latest bundle into CMP_*.
  # Every failure lands on verdict unknown with the reason, so a caller never branches on it.
  local n="$1" grade out rc=0
  CMP_VERDICT=unknown; CMP_ADVICE=unchanged; CMP_LAYER="no data"; CMP_STEP=""; CMP_BUNDLE=""; CMP_TREE=""
  CMP_ROW=unknown; CMP_ENGINE=""; CMP_LATEST_FAILED=""; CMP_REASON=""
  grade="$(dirname "$SELF")/grade.py"
  if [[ ! -f "$grade" ]]; then CMP_REASON="no grade.py beside the driver"; return 0; fi
  if ! command -v uv > /dev/null 2>&1; then CMP_REASON="uv is not on PATH, so compare could not resolve duckdb"; return 0; fi
  out="$(timeout "${COMPARE_TIMEOUT:-120}" uv run --quiet "$grade" compare "$n" --project "$REPO" --json 2> /dev/null)" || rc=$?
  if (( rc )) || [[ -z "$out" ]]; then CMP_REASON="uv run grade.py compare exited $rc"; return 0; fi
  local fields
  fields="$(python3 -c '
import json, sys
try:
    a = json.loads(sys.stdin.read())
except ValueError:
    print("unknown\tunchanged\tno data\t\t\t\tcompare printed something that is not JSON\tunknown\t\t")
    raise SystemExit
q, t, adv = a.get("question") or {}, a.get("this") or {}, a.get("advice") or {}
f = [a.get("verdict"), adv.get("retry"), a.get("layer"), q.get("step"), q.get("bundle"), t.get("tree"),
     "%s%s" % (a.get("reason") or "", ("; " + adv["why"]) if adv.get("why") else ""), adv.get("row"),
     a.get("engine"), "1" if a.get("latest_failed") else "0"]
print("\t".join(" ".join(str(x or "").split()) for x in f))' <<< "$out" 2> /dev/null)" || fields=""
  [[ -n "$fields" ]] || { CMP_REASON="compare's answer could not be read"; return 0; }
  IFS=$'\t' read -r CMP_VERDICT CMP_ADVICE CMP_LAYER CMP_STEP CMP_BUNDLE CMP_TREE CMP_REASON CMP_ROW CMP_ENGINE CMP_LATEST_FAILED <<< "$fields"
  # Only the vocabulary reaches an event or an approval entry; anything else reads as unknown.
  [[ " $CMP_VERDICTS " == *" $CMP_VERDICT "* ]] || CMP_VERDICT=unknown
  [[ " retry-once decline unchanged " == *" $CMP_ADVICE "* ]] || CMP_ADVICE=unchanged
  return 0
}

retry_consult() {
  # retry_consult <n> <gate|integrate>: at a gate attempt that follows a failed gate of milestone
  # <n>, record the comparison answer about that failure as the attempt's reason (R25). Nothing is
  # refused and nothing is counted: the event is a record, and budget_state never reads it.
  local n="$1" verb="$2"
  compare_consult "$n"
  [[ "$CMP_LATEST_FAILED" == 1 ]] || return 0
  log "  comparison before this $verb: $CMP_VERDICT ($CMP_LAYER) on ${CMP_STEP:-?} of ${CMP_BUNDLE:-?}; retry advice $CMP_ADVICE: $CMP_REASON"
  emit_event retry "$n" "$(json_obj verdict="$CMP_VERDICT" advice="$CMP_ADVICE" verb="$verb" step="$CMP_STEP" \
    bundle="$CMP_BUNDLE" tree="$CMP_TREE" layer="$CMP_LAYER" row="$CMP_ROW" reason="$CMP_REASON" engine="$CMP_ENGINE")"
}

# ---------------------------------------------------------------- events, the delivery guard and audit
json_obj() {
  # json_obj key=value... key:=<json>...: one JSON object on stdout. A key=value pair is a string; key:=
  # takes a JSON value (a number, true). Empty values, and "-" for key:=, are left out.
  python3 -c '
import json, sys
d = {}
for a in sys.argv[1:]:
    k, sep, v = a.partition("=")
    if not sep:
        continue
    if k.endswith(":"):
        if v not in ("", "-"):
            d[k[:-1]] = json.loads(v)
    elif v != "":
        d[k] = v
print(json.dumps(d))' "$@"
}

emit_event() {
  # emit_event <type> <milestone> <json object>: one grade.py event for milestone:<n> appended to
  # .milestones/events.jsonl, grade.py's own line in chain.log. A missing grade.py or a refused event
  # is logged and never fails the caller: chain.log keeps the decision either way.
  # --written-by driver names the channel on the appended line (R9). It is a claim, not an
  # authenticated identity: the driver and a direct grade.py call are both host processes running
  # the same script, and grade.py records whichever channel its caller states.
  local grade; grade="$(dirname "$SELF")/grade.py"
  if [[ ! -f "$grade" ]]; then log "  no grade.py beside the driver; $1 event not written"; return 0; fi
  python3 "$grade" event "$1" --change "milestone:$2" --project "$REPO" \
    --written-by driver --json "$3" >> "$CHAIN" 2>&1 \
    || log "  grade.py refused the $1 event for milestone $2 (see chain.log)"
  return 0
}

metadata_path() {
  # True when <path> is in METADATA_ALLOWLIST (an entry ending in "/" holds everything under it).
  local a
  for a in "${METADATA_ALLOWLIST[@]}"; do
    if [[ "$a" == */ ]]; then [[ "$1" == "$a"?* ]] && return 0
    else [[ "$1" == "$a" ]] && return 0; fi
  done
  return 1
}

OUTSIDE_METADATA=""
outside_metadata() {
  # outside_metadata <a> <b>: 0 when the trees of <a> and <b> (commits or trees) are equal or differ
  # only in METADATA_ALLOWLIST paths; 1 with OUTSIDE_METADATA naming every other path that differs;
  # 2 on a git error, which no caller reads as equal.
  local f p rc=0 list=()
  OUTSIDE_METADATA=""
  f="$(mktemp "${TMPDIR:-/tmp}/metadata-diff.XXXXXX")" || return 2
  git -c core.quotePath=false diff-tree -r --no-renames --name-only -z "$1" "$2" -- > "$f" 2> /dev/null || rc=$?
  if (( rc )); then rm -f "$f"; return 2; fi
  mapfile -d '' -t list < "$f" || rc=$?
  rm -f "$f"
  (( rc == 0 )) || return 2
  for p in "${list[@]}"; do metadata_path "$p" || OUTSIDE_METADATA+="${OUTSIDE_METADATA:+ }$p"; done
  [[ -z "$OUTSIDE_METADATA" ]] || return 1
}

latest_approved_gate_hash() {
  # The definition hash of the newest gate-definition approval committed at HEAD, in any
  # .milestones/approvals/<N>.md (the gate definition is the project's, not one milestone's). Newest is
  # by the commit that added the entry (topological order), never by the entry's time, which has
  # seconds resolution. Prints nothing when there is none; returns 1 on a git error.
  python3 - "$APPROVAL_LINE_RE" <<'PY'
import re, subprocess, sys
rx = re.compile(sys.argv[1])
def git(*a):
    return subprocess.run(["git", *a], check=True, capture_output=True).stdout.decode("utf-8", "replace")
def gate_definition(n, line):
    m = rx.match(line)
    if not m or m.group(4) != "gate-definition" or m.group(3) != n:
        return None
    # An owner entry repeats the milestone and kind in the typed phrase; a supervisor entry
    # carries "-" there and says by=supervisor. A line written before by= existed is an owner one.
    if m.group(11) == "-":
        if m.group(15) != "supervisor":
            return None
    elif m.group(12) != n or m.group(13) != "gate-definition":
        return None
    if (m.group(5), m.group(6), m.group(7), m.group(9), m.group(10)) != ("-",) * 5 or m.group(8) == "-":
        return None
    return m.group(8)
try:
    valid = {}
    for p in git("ls-tree", "-r", "--full-tree", "--name-only", "HEAD", "--", ".milestones/approvals").split("\n"):
        f = re.fullmatch(r"\.milestones/approvals/([0-9]+)\.md", p)
        if not f:
            continue
        for line in git("cat-file", "blob", "HEAD:" + p).split("\n"):
            h = gate_definition(f.group(1), line)
            if h:
                valid[(p, line)] = h
    if not valid:
        sys.exit(0)
    log = git("log", "--topo-order", "--no-color", "--no-ext-diff", "--no-renames", "--unified=0", "--format=commit %H",
              "-p", "HEAD", "--", ".milestones/approvals")
except (subprocess.CalledProcessError, OSError):
    sys.exit(1)
best, path = None, None
for line in log.split("\n"):
    if line.startswith("commit "):
        if best:
            break
        path = None
    elif line.startswith("+++ "):
        path = line[6:] if line.startswith("+++ b/") else None
    elif line.startswith("+") and path and (path, line[1:]) in valid:
        best = valid[(path, line[1:])]
if not best:
    sys.exit(1)   # entries at HEAD that no commit added: history this guard cannot read
print(best)
PY
}

DV_REL=""; DV_SHA=""; DV_TREE=""; DV_DEF=""; DV_WHERE=""; DV_PRODUCED=""; DV_COUNTS=""; DV_SEAL=""; DV_APPROVED=""
DELIVERY_WHY=""; DELIVERY_APPROVE=0
auto_bind_criteria() {
  # auto_bind_criteria <n> <bundle rel>: bind every unbound exit criterion from the milestone
  # agent's own declaration, then leave the acceptance check to judge the result.
  #
  # The agent knows which test proves which criterion, because it wrote both; milestone 13 went as
  # far as naming them test_c1_..., test_c7_.... Nothing could act on that. `accept` writes under
  # .milestones/, which integrate refuses on a candidate branch, and the sandbox holds no evidence
  # bundle, so only the supervisor can bind and only after a gate has sealed one. That made two
  # integrate runs structurally mandatory for every milestone: one to produce the bundle and refuse,
  # then a hand-written accept per criterion, then one more to deliver.
  #
  # So the agent declares the mapping in <REPORT_DIR>/milestone-<n>-acceptance.json and the driver
  # binds it here, against the bundle just sealed. This weakens nothing: the citation goes through
  # the same accept_bundle_evidence every hand-written one does, so the step must have passed and
  # each test id must appear in that step's log at its sealed sha256. An agent can declare what it
  # likes; it cannot make a failing step pass or a name appear in a log it did not write.
  #
  # The commits land in .milestones/acceptance/<n>.json, which is on METADATA_ALLOWLIST, so the
  # delivery guard already tolerates them between the gated commit and HEAD.
  local n="$1" rel="$2" decl id step tests bound=0 failed=0 why
  decl="$REPO/${REPORT_DIR:-docs/reports}/milestone-$n-acceptance.json"
  [[ -f "$decl" ]] || return 0
  local lines
  lines="$(python3 - "$decl" "$REPO/.milestones/acceptance/$n.json" "$n" <<'PY'
import json, sys
decl, acc, n = sys.argv[1:]
try:
    d = json.load(open(decl))
except Exception as e:
    print("!\tcannot read the declaration: %s" % e)
    sys.exit(0)
try:
    have = {c.get("id"): c.get("evidence") for c in json.load(open(acc)).get("criteria") or []}
except Exception as e:
    print("!\tcannot read the acceptance record: %s" % e)
    sys.exit(0)
if str(d.get("milestone")) != n:
    print("!\tthe declaration is milestone %s's, not %s's" % (d.get("milestone"), n))
    sys.exit(0)
for c in d.get("criteria") or []:
    cid, step, tests = c.get("id"), c.get("step"), c.get("tests")
    if cid not in have:
        print("!\t%s is not an exit criterion of milestone %s" % (cid, n)); continue
    if have.get(cid):
        continue
    if not step or not isinstance(tests, list) or not tests or not all(isinstance(t, str) and t.strip() for t in tests):
        print("!\t%s names no step or no tests" % cid); continue
    print("%s\t%s\t%s" % (cid, step, ",".join(t.strip() for t in tests)))
PY
)" || return 0
  [[ -n "$lines" ]] || return 0
  while IFS=$'\t' read -r id step tests; do
    [[ -n "$id" ]] || continue
    if [[ "$id" == "!" ]]; then log "  acceptance declaration: $step"; failed=1; continue; fi
    if why="$("$SELF" accept "$n" --criterion "$id" --evidence "bundle:$rel#$step:$tests" 2>&1)"; then
      bound=$((bound + 1))
    else
      failed=1
      log "  acceptance declaration refused for $id: $(tail -n 1 <<< "$why")"
    fi
  done <<< "$lines"
  (( bound )) && log "  acceptance: bound $bound criterion(s) from ${REPORT_DIR:-docs/reports}/milestone-$n-acceptance.json"
  (( failed )) && log "  acceptance: part of the declaration did not bind; the criteria it covers stay unmet"
  return 0
}

delivery_check() {
  # delivery_check <bundle> <milestone> <commit>: the delivery guard (R24) without the push. 0 when
  #   the bundle is directly under logs/milestones/evidence/ and matches its one seal in chain.log;
  #   evidence.json is milestone <n>'s, produced_by=integrate at host-integrate or sandbox-integration,
  #     verdict pass with exit 0, dirty=false, every step passed (none "not run") with its log at its
  #     sealed sha256, and its tree is its sha's tree;
  #   its definition hash is the latest owner-approved one (latest_approved_gate_hash) and the one the
  #     driver computes now (config, config.local, the steps, this driver, the MAX_* budget keys);
  #   its sha is an ancestor of <commit>, the two trees differ only in METADATA_ALLOWLIST paths, and
  #     every commit between them is a non-merge commit changing only such paths.
  # Otherwise 1 with DELIVERY_WHY (DELIVERY_APPROVE=1 when an owner gate-definition approval is what is
  # missing). Sets DV_REL, DV_SHA, DV_TREE, DV_DEF, DV_WHERE, DV_PRODUCED, DV_COUNTS, DV_SEAL, DV_APPROVED.
  local n="$2" head="$3" out live rc c
  DV_SHA=""; DV_TREE=""; DV_DEF=""; DV_WHERE=""; DV_PRODUCED=""; DV_COUNTS=""; DV_SEAL=""; DV_APPROVED=""
  DELIVERY_WHY=""; DELIVERY_APPROVE=0
  DV_REL="${1#"$REPO"/}"; DV_REL="${DV_REL%/}"
  if [[ ! "$DV_REL" =~ ^logs/milestones/evidence/[A-Za-z0-9._-]+$ || "$DV_REL" == *..* ]]; then
    DELIVERY_WHY="$1 is not a bundle directly under logs/milestones/evidence/"; return 1
  fi
  [[ -f "$REPO/$DV_REL/evidence.json" ]] || { DELIVERY_WHY="no bundle $DV_REL"; return 1; }
  bundle_sealed "$DV_REL" || { DELIVERY_WHY="$DV_REL/evidence.json does not match its seal in chain.log (unsealed, or changed after sealing)"; return 1; }
  DV_SEAL="$(seal_of "$DV_REL")"
  out="$(python3 - "$REPO/$DV_REL" "$DV_REL" "$n" <<'PY'
import hashlib, json, os, re, sys
b, rel, n = sys.argv[1:]
def no(msg):
    print(msg)
    sys.exit(1)
try:
    d = json.load(open(os.path.join(b, "evidence.json")))
except Exception as e:
    no("cannot read %s/evidence.json: %s" % (rel, e))
if not isinstance(d, dict):
    no("%s/evidence.json is not an object" % rel)
if str(d.get("milestone")) != n:
    no("%s is milestone %s's bundle, not milestone %s's" % (rel, d.get("milestone"), n))
if d.get("produced_by") != "integrate" or d.get("where") not in ("host-integrate", "sandbox-integration"):
    no("%s was produced by %s at %s; only a bundle an integrate run produced (host-integrate or sandbox-integration) is delivery evidence"
       % (rel, d.get("produced_by"), d.get("where")))
if d.get("verdict") != "pass" or d.get("exit") != 0:
    no("%s has verdict %s (exit %s); delivery needs a pass" % (rel, d.get("verdict"), d.get("exit")))
if d.get("dirty") is not False:
    no("%s is dirty; a dirty bundle is never delivery evidence" % rel)
steps = d.get("steps")
if not isinstance(steps, list) or not steps or not all(isinstance(s, dict) for s in steps):
    no("%s lists no steps" % rel)
for s in steps:
    st = str(s.get("status"))
    if st.startswith("not run"):
        no("step %s was not run (%s); a bundle with a step recorded not run is never delivery evidence" % (s.get("name"), st))
    if st != "pass":
        no("step %s did not pass (%s)" % (s.get("name"), st))
    log = s.get("log") or ""
    if not re.match(r"^steps/[A-Za-z0-9._-]+\.log$", log) or not os.path.isfile(os.path.join(b, log)) \
            or hashlib.sha256(open(os.path.join(b, log), "rb").read()).hexdigest() != s.get("log_sha256"):
        no("the log of step %s does not match the sha256 sealed in %s/evidence.json" % (s.get("name"), rel))
sha, tree, dh = d.get("sha"), d.get("tree"), d.get("definition_hash")
if not all(isinstance(x, str) for x in (sha, tree, dh)) or not re.match(r"^[0-9a-f]{40,64}$", sha) \
        or not re.match(r"^[0-9a-f]{40,64}$", tree) or not re.match(r"^[0-9a-f]{64}$", dh):
    no("%s lacks a sha, a tree or a definition hash" % rel)
c = d.get("counts") or {}
try:
    counts = " ".join("%s:%d/%d" % (k, c[k]["passed"], c[k]["total"]) for k in ("integration", "replay", "static")) \
        + " skipped:sandbox-only:%d" % c["skipped_sandbox_only"]
except Exception:
    no("%s has no step counts" % rel)
print("\t".join([sha, tree, dh, d["where"], d["produced_by"], counts]))
PY
)" || { DELIVERY_WHY="$out"; return 1; }
  IFS=$'\t' read -r DV_SHA DV_TREE DV_DEF DV_WHERE DV_PRODUCED DV_COUNTS <<< "$out"
  [[ "$(git rev-parse --verify -q "$DV_SHA^{tree}" 2> /dev/null)" == "$DV_TREE" ]] \
    || { DELIVERY_WHY="$DV_REL names commit ${DV_SHA:0:12} with tree ${DV_TREE:0:12}, which this repository does not hold as that commit's tree"; return 1; }

  # ---- identity of the gate definition: the latest owner approval, and what the gate is now
  DV_APPROVED="$(latest_approved_gate_hash)" \
    || { DELIVERY_WHY="could not read the gate-definition approvals committed at HEAD"; return 1; }
  if [[ "$APPROVAL_MODE" == supervisor && "$DV_DEF" != "$DV_APPROVED" ]]; then
    # Unattended: the supervisor approves the definition the bundle actually ran, so an installed
    # driver or an edited config does not stop the run. The entry records it as self-granted.
    local appout
    if appout="$(APPROVE_REASON="the definition the sealed bundle ran, $(date -Is)" \
         "$SELF" approve "$n" gate-definition --as supervisor 2>&1)"; then
      log "  gate definition ${DV_DEF:0:12} approved by the supervisor (APPROVAL_MODE=supervisor)"
      DV_APPROVED="$(latest_approved_gate_hash)" || DV_APPROVED=""
    else
      log "  could not record the supervisor's gate-definition approval; refusing as in owner mode: $(tr '\n' ' ' <<< "$appout" | cut -c1-300)"
    fi
  fi
  if [[ -z "$DV_APPROVED" ]]; then
    DELIVERY_APPROVE=1
    DELIVERY_WHY="no owner approval of a gate definition is committed in .milestones/approvals/; the bundle's definition is ${DV_DEF:0:12}"; return 1
  fi
  if [[ "$DV_DEF" != "$DV_APPROVED" ]]; then
    DELIVERY_APPROVE=1
    DELIVERY_WHY="stale evidence: $DV_REL ran gate definition ${DV_DEF:0:12}, not the latest owner-approved definition ${DV_APPROVED:0:12}"; return 1
  fi
  load_gate_steps
  live="$(gate_definition_hash)"
  if [[ "$DV_DEF" != "$live" ]]; then
    DELIVERY_WHY="stale evidence: $DV_REL ran gate definition ${DV_DEF:0:12}, not the current definition ${live:0:12} (config, config.local, the steps, the driver or a budget key changed since); gate again"; return 1
  fi

  # ---- identity of the tree: what is delivered is what was verified, plus metadata
  rc=0; git merge-base --is-ancestor "$DV_SHA" "$head" 2> /dev/null || rc=$?
  if (( rc == 1 )); then DELIVERY_WHY="$DV_REL gated ${DV_SHA:0:12}, which is not in the history of ${head:0:12}"; return 1
  elif (( rc )); then DELIVERY_WHY="git merge-base failed (exit $rc) comparing ${DV_SHA:0:12} with ${head:0:12}"; return 1; fi
  rc=0; outside_metadata "$DV_SHA" "$head" || rc=$?
  if (( rc == 1 )); then DELIVERY_WHY="${head:0:12} differs from the gated ${DV_SHA:0:12} outside the metadata allowlist: $OUTSIDE_METADATA"; return 1
  elif (( rc )); then DELIVERY_WHY="could not compare the trees of ${DV_SHA:0:12} and ${head:0:12}"; return 1; fi
  out="$(git rev-list "$DV_SHA..$head")" || { DELIVERY_WHY="could not list the commits between ${DV_SHA:0:12} and ${head:0:12}"; return 1; }
  for c in $out; do
    [[ -z "$(git rev-list --merges -n 1 "$c^!")" ]] \
      || { DELIVERY_WHY="merge commit ${c:0:12} sits between the gated ${DV_SHA:0:12} and ${head:0:12}"; return 1; }
    rc=0; outside_metadata "$c^" "$c" || rc=$?
    if (( rc == 1 )); then DELIVERY_WHY="commit ${c:0:12} after the gated ${DV_SHA:0:12} changes paths outside the metadata allowlist: $OUTSIDE_METADATA"; return 1
    elif (( rc )); then DELIVERY_WHY="could not read the paths commit ${c:0:12} changes"; return 1; fi
  done
}

DELIVERED=""
verify_delivery() {
  # verify_delivery <bundle> <milestone>: delivery_check against HEAD, a chain.log line naming the seal and
  # identity it checked, the push of that exact HEAD sha to the branch's upstream under GATE_TIMEOUT with
  # stdin closed, and a push event. 0 pushed (DELIVERED is the sha); 2 refused; 1 the push failed.
  # DELIVERY_WHY says why on 1 and 2.
  local n="$2" head branch remote mref prc=0 why
  DELIVERED=""
  head="$(git rev-parse --verify -q "HEAD^{commit}")" || { DELIVERY_WHY="HEAD does not resolve"; return 2; }
  branch="$(git symbolic-ref --quiet --short HEAD)" || { DELIVERY_WHY="HEAD is detached"; return 2; }
  if ! remote="$(git config "branch.$branch.remote")" || ! mref="$(git config "branch.$branch.merge")"; then
    DELIVERY_WHY="branch $branch has no upstream"; return 2
  fi
  delivery_check "$1" "$n" "$head" || return 2
  log "delivery milestone=$n push=$head evidence_sha=$DV_SHA tree=$DV_TREE gate_hash=$DV_DEF approved_gate_hash=$DV_APPROVED seal=$DV_SEAL bundle=$DV_REL where=$DV_WHERE produced_by=$DV_PRODUCED at=$(date -Is)"
  timeout "$GATE_TIMEOUT" git push -q "$remote" "$head:$mref" > "$LOGS/integrate-$n.push.log" 2>&1 </dev/null || prc=$?
  if (( prc )); then
    why="exit $prc"; (( prc != 124 )) || why="timed out after $GATE_TIMEOUT"
    DELIVERY_WHY="push failed ($why) to $remote $mref (see $LOGS/integrate-$n.push.log)"; return 1
  fi
  DELIVERED="$head"
  emit_event push "$n" "$(json_obj sha="$head" branch="$branch" remote="$remote" tree="$DV_TREE" gate_hash="$DV_DEF" \
    approved_gate_hash="$DV_APPROVED" seal="$DV_SEAL" bundle="$DV_REL" where="$DV_WHERE" produced_by="$DV_PRODUCED" evidence_sha="$DV_SHA")"
}

do_backfill() {
  # backfill: the gate-step rows of every bundle already under logs/milestones/evidence/, for the
  # runs that sealed before this ledger existed. Re-runnable by design: a row whose id the ledger
  # already holds is skipped, so running it twice moves no derived count.
  # One line per bundle on stdout:
  #   backfill <bundle> steps=<n> appended=<n> present=<n> seal=<12|none> env=<log-derived|probe>
  local ev="$LOGS/evidence" b rel seal tmp total=0 appended=0 wrote n_steps n_new n_have envsrc seal12
  [[ -d "$ev" ]] || { echo "no $ev; nothing to backfill"; return 0; }
  tmp="$(mktemp "${TMPDIR:-/tmp}/gate-steps-backfill.XXXXXX")" || die "backfill: could not create a temporary file"
  for b in "$ev"/*/; do
    b="${b%/}"
    [[ -f "$b/evidence.json" ]] || continue
    rel="${b#"$REPO"/}"
    seal="$(seal_of "$rel")"
    if ! gate_step_rows "$b/evidence.json" "$rel" "$seal" backfill > "$tmp" 2> /dev/null; then
      echo "backfill $rel SKIPPED: evidence.json is unreadable" >&2
      continue
    fi
    n_steps="$(grep -c . "$tmp" || true)"
    wrote=0
    ledger_append "$GATE_STEPS_LEDGER" "$tmp" > "$tmp.n" || true
    n_new="$(cat "$tmp.n" 2> /dev/null || true)"; [[ "$n_new" =~ ^[0-9]+$ ]] || n_new=0
    rm -f "$tmp.n"
    wrote="$n_new"; n_have=$(( n_steps - n_new ))
    envsrc="$(python3 -c '
import json, sys
srcs = sorted({(json.loads(l).get("environment") or {}).get("source") or "-" for l in open(sys.argv[1]) if l.strip()})
print(",".join(srcs) or "-")' "$tmp" 2> /dev/null || echo "-")"
    seal12="${seal:0:12}"; seal12="${seal12:-none}"
    echo "backfill $rel steps=$n_steps appended=$wrote present=$n_have seal=$seal12 env=$envsrc"
    total=$(( total + n_steps )); appended=$(( appended + wrote ))
  done
  rm -f "$tmp"
  echo "backfill: $total step rows over $(ls -d "$ev"/*/ 2> /dev/null | wc -l | tr -d ' ') bundles; $appended appended, $(( total - appended )) already in $GATE_STEPS_LEDGER"
}

do_audit() {
  # Every STATUS.md row whose Merged cell names a commit, against the delivery records: chain.log's
  # "delivery" lines and the push events whose evidence_sha starts with that cell. One line per row:
  #   milestone=<N> merged=<cell> verdict=verified|stale|unverified|pre-evidence bundle=<bundle|-> reason="..."
  # verified: a record's bundle still matches its seal, is eligible (milestone N's, integrate at
  # host-integrate or sandbox-integration, pass, clean, every step passed) and its tree equals the merged
  # commit's modulo METADATA_ALLOWLIST. stale: a record exists and one of those fails. unverified: no
  # record. pre-evidence: the Gate cell says pre-evidence or backfilled. Writes nothing; exit 0 unless
  # STATUS.md or the records cannot be read (exit 2).
  local sfile="$REPO/.milestones/STATUS.md"
  [[ -f "$sfile" && -r "$sfile" ]] || die "audit: cannot read .milestones/STATUS.md"
  python3 - "$REPO" "$sfile" "$CHAIN" "$REPO/.milestones/events.jsonl" "${METADATA_ALLOWLIST[@]}" <<'PY' || die "audit: could not read the delivery records"
import hashlib, json, os, re, subprocess, sys
root, sfile, chain, events, *allow = sys.argv[1:]
def meta(p):
    return any(p.startswith(a) and len(p) > len(a) if a.endswith("/") else p == a for a in allow)
def git(*a):
    r = subprocess.run(["git", "-C", root, *a], capture_output=True)
    return r.returncode, r.stdout.decode("utf-8", "replace")
chain_lines = open(chain, errors="replace").read().split("\n") if os.path.exists(chain) else []
records = []   # (milestone, evidence_sha, bundle, seal, tree)
rx = re.compile(r"^delivery milestone=(\d+) push=([0-9a-f]+) evidence_sha=([0-9a-f]+) tree=(\S+) gate_hash=(\S+) "
                r"approved_gate_hash=(\S+) seal=(\S+) bundle=(\S+) where=(\S+) produced_by=(\S+) at=(\S+)$")
for l in chain_lines:
    m = rx.match(l)
    if m:
        records.append((m.group(1), m.group(3), m.group(8), m.group(7), m.group(4)))
if os.path.exists(events):
    for l in open(events, errors="replace").read().split("\n"):
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("type") == "push" and isinstance(e.get("evidence_sha"), str):
            records.append((str(e.get("change_id", "")).split(":", 1)[-1], e["evidence_sha"], str(e.get("bundle")),
                            str(e.get("seal")), str(e.get("tree"))))
def seal_of(rel):
    s = [l.split(" ")[1] for l in chain_lines if l.startswith("seal ") and len(l.split(" ")) == 3 and l.split(" ")[2] == rel]
    return s[0] if len(s) == 1 else None
def check(ms, merged, rec):
    _, _, rel, seal, tree = rec
    if not re.match(r"^logs/milestones/evidence/[A-Za-z0-9._-]+$", rel) or ".." in rel:
        return "the record's bundle %s is not a bundle path" % rel
    ej = os.path.join(root, rel, "evidence.json")
    if not os.path.isfile(ej):
        return "the bundle is gone"
    if seal_of(rel) is None or hashlib.sha256(open(ej, "rb").read()).hexdigest() != seal_of(rel):
        return "evidence.json no longer matches its seal in chain.log"
    if seal_of(rel) != seal:
        return "the record's seal is not the bundle's seal in chain.log"
    try:
        d = json.load(open(ej))
    except Exception as e:
        return "evidence.json is unreadable: %s" % e
    if str(d.get("milestone")) != ms or d.get("produced_by") != "integrate" \
            or d.get("where") not in ("host-integrate", "sandbox-integration"):
        return "the bundle is not an integrate bundle of milestone %s" % ms
    if d.get("verdict") != "pass" or d.get("dirty") is not False \
            or any(not isinstance(s, dict) or s.get("status") != "pass" for s in d.get("steps") or [None]):
        return "the bundle is not a clean pass with every step run"
    if d.get("tree") != tree:
        return "the record's tree is not the bundle's"
    rc, full = git("rev-parse", "--verify", "-q", merged + "^{commit}")
    if rc:
        return "the merged commit %s is not in this repository" % merged
    rc, out = git("diff-tree", "-r", "--no-renames", "--name-only", "-z", tree, full.strip(), "--")
    if rc:
        return "cannot compare the bundle's tree with the merged commit"
    bad = [p for p in out.split("\0") if p and not meta(p)]
    if bad:
        return "the merged commit differs from the bundle's tree outside the metadata allowlist: " + " ".join(bad)
    return None
for line in open(sfile, errors="replace").read().split("\n"):
    if not line.lstrip().startswith("|"):
        continue
    cells = [c.strip() for c in line.split("|")]
    if len(cells) < 6 or not re.fullmatch(r"\d+", cells[1]):
        continue
    ms, merged, gate = cells[1], cells[4], cells[5]
    if merged in ("", "-"):
        continue
    head = "milestone=%s merged=%s" % (ms, merged)
    if re.search(r"pre-evidence|backfilled", gate, re.I):
        print('%s verdict=pre-evidence bundle=- reason="the Gate cell says %s"' % (head, gate.replace('"', "'")))
        continue
    if not re.fullmatch(r"[0-9a-f]{7,40}", merged):
        print('%s verdict=unverified bundle=- reason="the Merged cell is not a commit id"' % head)
        continue
    mine = [r for r in records if r[0] == ms and r[1].startswith(merged)]
    if not mine:
        print('%s verdict=unverified bundle=- reason="no delivery record names this commit"' % head)
        continue
    why = None
    for r in reversed(mine):
        why = check(ms, merged, r)
        if why is None:
            print('%s verdict=verified bundle=%s reason="sealed, eligible, tree matches modulo metadata"' % (head, r[2]))
            break
    else:
        print('%s verdict=stale bundle=%s reason="%s"' % (head, mine[-1][2], why.replace('"', "'")))
PY
}

# ---------------------------------------------------------------- attempt budgets (R28)
# Per milestone N, each with a config default and a _N override: MAX_FAILED_GATES (3), gate runs that
# failed, a sandbox gate or integrate's; MAX_FINISHING_TURNS (3), --continue launches; MAX_HOURS (24),
# hours since the milestone's first launch in chain.log. A count is the larger of the events.jsonl count
# and the chain.log count, so neither ledger alone resets it:
#   failed_gates     chain.log "gate FAIL ... milestone=N ... where=sandbox|host-integrate|sandbox-integration";
#                    events: integrate result=fail with a failed_step, OR finding stage=gate "gate FAIL ...".
#                    The two never describe the same failure: only the sandbox route writes the finding
#                    (emit_gate_failure_finding, R10), so this union counts each failure once.
#   finishing_turns  chain.log "=== launch continue N ..."; events: stage stage=finishing-turn
# A budget is exhausted at count >= limit. A launch, --continue, --gate, integrate or mutate of N then
# refuses (exit 2) naming the budget, count and limit, logs "budget exhausted milestone=N budget=..." in
# chain.log, appends a budget event (action=exhausted), and sets the Next action cell of N's STATUS.md
# row to "ESCALATED: <budget> exhausted (<count>/<limit>); owner approval needed: approve N budget <name>".
# That STATUS.md edit is left uncommitted in the working tree (an allowlisted path): the next passing
# integrate commits the row with the escalation cleared, and nothing commits on the owner's branch
# unasked. Sandboxes and bundles are never touched. `approve N budget <name>` is accepted only while that
# budget is exhausted, so every approval is newer than an exhaustion; each allows exactly one more
# attempt: one more failed gate or finishing turn (the limit rises by one per approval), or for
# wall_hours one more guarded command after the approval. When an approval lets an attempt through,
# a budget event action=extra-attempt names the approval and, in granted_by, the granter the approval
# entry records (owner or supervisor); when the ledgers disagree, action=warning
# records both counts. Exhaustion never runs a gate, so it never yields a pass or a Merged cell.
BUDGET_NAMES="failed_gates finishing_turns wall_hours"

budget_state() {
  # budget_state <n>: one tab-separated line per budget:
  #   name state(ok|extra|exhausted) count limit events_count chain_count display warn extra_new approval
  local n="$1" fg ft wh appr="" readable=1
  fg="$(resolve_override MAX_FAILED_GATES "$n")"; ft="$(resolve_override MAX_FINISHING_TURNS "$n")"; wh="$(resolve_override MAX_HOURS "$n")"
  if [[ ! "$fg" =~ ^[0-9]+$ || ! "$ft" =~ ^[0-9]+$ || ! "$wh" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
    echo "MAX_FAILED_GATES='$fg', MAX_FINISHING_TURNS='$ft' and MAX_HOURS='$wh' (or their _$n overrides) must be whole numbers (MAX_HOURS may have a fraction)" >&2
    return 1
  fi
  appr="$(approval_entries "$n" HEAD 2> /dev/null)" || readable=0
  # Columns 7, 8 and 9 of approval_entries: budget, time and the granter. The granter is carried
  # through so the reference says who allowed the extra attempt; budget_guard reads it back.
  python3 - "$n" "$CHAIN" "$REPO/.milestones/events.jsonl" "$fg" "$ft" "$wh" "$readable" \
      "$(awk -F'\t' '$1 == "budget" { print $7 "\t" $8 "\t" $9 }' <<< "$appr")" <<'PY'
import datetime as dt, json, re, sys
n, chain, events, fg, ft, wh, readable, appr = sys.argv[1:]
ISO = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})"
def ts(s):
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return t if t.tzinfo else t.astimezone()
try:
    lines = open(chain, errors="replace").read().split("\n")
except OSError:
    lines = []
evs = []
try:
    for l in open(events, errors="replace").read().split("\n"):
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("change_id") == "milestone:" + n:
            evs.append(e)
except OSError:
    pass
ne = re.escape(n)
fail_re = re.compile(r"^gate FAIL exit=\d+ milestone=%s .* where=(sandbox|host-integrate|sandbox-integration) " % ne)
cont_re = re.compile(r"^=== launch continue %s(?: in \S+)? as \S+: %s ===" % (ne, ISO))
launch_re = re.compile(r"^=== launch (?:milestone|continue|gate) %s(?: in \S+)? as \S+: (%s) ===" % (ne, ISO))
attempt_res = [launch_re, re.compile(r"^=== integrate milestone %s from \S+: (%s) ===" % (ne, ISO)),
               re.compile(r"^=== mutate milestone %s with .*: (%s) ===$" % (ne, ISO))]
fg_chain = sum(1 for l in lines if fail_re.match(l))
fg_ev = sum(1 for e in evs if (e.get("type") == "integrate" and e.get("result") == "fail" and e.get("failed_step"))
            or (e.get("type") == "finding" and e.get("stage") == "gate" and str(e.get("title", "")).startswith("gate FAIL")))
ft_chain = sum(1 for l in lines if cont_re.match(l))
ft_ev = sum(1 for e in evs if e.get("type") == "stage" and e.get("stage") == "finishing-turn")
launches = [t for t in (ts(m.group(1)) for m in (launch_re.match(l) for l in lines) if m) if t]
approvals = [a.split("\t") for a in appr.split("\n") if a.strip()]
def has_event(**kv):
    return any(e.get("type") == "budget" and all(e.get(k) == v for k, v in kv.items()) for e in evs)
def approval_ref(name, ks):
    # The reference names the granter, so budget_guard can attribute the extra attempt to the
    # owner or to the supervisor instead of assuming the owner. A supervisor entry is one
    # `approve --as supervisor` wrote under APPROVAL_MODE=supervisor.
    if not ks:
        return "-"
    last = ks[-1]
    by = last[2] if len(last) > 2 and last[2] else "owner"
    return ".milestones/approvals/%s.md budget=%s approval %d of %d (%s) by=%s" % (
        n, name, len(ks), len(ks), last[1], by)
def ref_base(r):
    # The reference gained its " by=<granter>" suffix when granted_by was fixed. An extra-attempt
    # event recorded under the old format names the same approval, so a milestone already in the
    # extra state must not emit a second one: both forms compare equal here.
    return re.sub(r" by=(owner|supervisor)$", "", r or "")
def has_extra_attempt(name, ref):
    return any(e.get("type") == "budget" and e.get("budget") == name and e.get("action") == "extra-attempt"
               and ref_base(e.get("approval")) == ref_base(ref) for e in evs)
out = []
for name, evc, chc, limit in (("failed_gates", fg_ev, fg_chain, int(fg)), ("finishing_turns", ft_ev, ft_chain, int(ft))):
    count, ks = max(evc, chc), [a for a in approvals if a[0] == name]
    extra = len(ks) if readable == "1" else 0
    state = "ok" if count < limit else ("extra" if count < limit + extra else "exhausted")
    ref = approval_ref(name, ks)
    warn = evc != chc and not has_event(budget=name, action="warning", events_count=evc, chain_count=chc)
    extra_new = state == "extra" and not has_extra_attempt(name, ref)
    out.append([name, state, count, limit + extra, evc, chc, "%d/%d" % (count, limit + extra), int(warn), int(extra_new), ref])
limit = float(wh)
now = dt.datetime.now().astimezone()
hours = (now - min(launches)).total_seconds() / 3600.0 if launches else 0.0
ks = [a for a in approvals if a[0] == "wall_hours"]
state = "ok"
if launches and hours >= limit:
    state = "exhausted"
    if readable == "1" and ks and ts(ks[-1][1]):
        since = ts(ks[-1][1])
        attempts = sum(1 for l in lines for r in attempt_res for m in [r.match(l)] if m and ts(m.group(1)) and ts(m.group(1)) >= since)
        state = "extra" if attempts == 0 else "exhausted"
ref = approval_ref("wall_hours", ks)
extra_new = state == "extra" and not has_extra_attempt("wall_hours", ref)
out.append(["wall_hours", state, round(hours, 2), wh, "-", "-", "%.1f/%s" % (hours, wh), 0, int(extra_new), ref])
for row in out:
    print("\t".join(str(x) for x in row))
PY
}

status_set_next() {
  # status_set_next <n> <lane> <sandbox> <text>: the Next action cell of milestone <n>'s STATUS.md row set
  # to <text>, every other cell kept; a new row "| n | lane | sandbox | - | - | - | - | text |" when absent.
  local sfile="$REPO/.milestones/STATUS.md" tmp
  if [[ ! -f "$sfile" ]]; then
    printf '# Milestone status\n\n%s\n|---|---|---|---|---|---|---|---|\n' "$STATUS_HEADER" > "$sfile"
  fi
  tmp="$(mktemp "$sfile.XXXXXX")"
  awk -F'|' -v n="$1" -v lane="$2" -v id="$3" -v nx="$4" -v hdr="$STATUS_HEADER" '
    function t(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
    function c(s) { s = t(s); return s == "" ? "-" : s }
    { line[NR] = $0 }
    /^[ \t]*\|/ {
      last = NR
      if (t($2) == n && !done) {
        line[NR] = "| " n " | " c($3) " | " c($4) " | " c($5) " | " c($6) " | " c($7) " | " c($8) " | " nx " |"
        done = 1
      }
    }
    END {
      for (i = 1; i <= NR; i++) {
        print line[i]
        if (i == last && !done) print "| " n " | " lane " | " id " | - | - | - | - | " nx " |"
      }
      if (!last) { print hdr; print "|---|---|---|---|---|---|---|---|"; print "| " n " | " lane " | " id " | - | - | - | - | " nx " |" }
    }' "$sfile" > "$tmp"
  cat "$tmp" > "$sfile"; rm -f "$tmp"
}

budget_guard() {
  # budget_guard <n> <verb> [sandbox]: returns when no budget of milestone <n> is exhausted; otherwise
  # refuses the verb with exit 2 as described above. Budgets that cannot be read refuse too.
  local n="$1" verb="$2" sb="${3:--}" out name state count limit evc chc display warn extra ref hit="" why_self=""
  out="$(budget_state "$n" 2>&1)" || { log "refused: the attempt budgets of milestone $n cannot be read: $out"; exit 2; }
  while IFS=$'\t' read -r name state count limit evc chc display warn extra ref; do
    [[ -n "$name" ]] || continue
    if [[ "$warn" == 1 ]]; then
      log "  budget $name of milestone $n: events.jsonl counts $evc, chain.log counts $chc; the larger is used"
      emit_event budget "$n" "$(json_obj budget="$name" action=warning limit:="$limit" count:="$count" events_count:="$evc" chain_count:="$chc" \
        detail="events.jsonl and chain.log disagree; the larger count is used")"
    fi
    if [[ "$state" == extra && "$extra" == 1 ]]; then
      log "  budget $name of milestone $n is at its limit; an owner approval allows one more attempt: $ref"
      # The granter comes from the approval entry itself, carried in the reference by budget_state.
      # A reference with no by= suffix is one written before this field existed: an owner approval.
      local by=owner
      [[ "$ref" != *" by=supervisor" ]] || by=supervisor
      # The comparison answer is recorded on the extension's event and read nowhere (R25, KTD4).
      compare_consult "$n"
      emit_event budget "$n" "$(json_obj budget="$name" action=extra-attempt limit:="$limit" count:="$count" approval="$ref" \
        granted_by="$by" detail="$verb allowed by the approval" comparison="$CMP_VERDICT" comparison_reason="$CMP_REASON")"
    fi
    [[ "$state" != exhausted || -n "$hit" ]] || hit="$name"$'\t'"$count"$'\t'"$limit"$'\t'"$evc"$'\t'"$chc"$'\t'"$display"
  done <<< "$out"
  [[ -n "$hit" ]] || return 0
  IFS=$'\t' read -r name count limit evc chc display <<< "$hit"
  if [[ "$APPROVAL_MODE" == supervisor ]]; then
    # The owner chose an unattended run, so the supervisor grants the extension itself and says so.
    # Bounded, though: past MAX_SELF_EXTENSIONS this milestone stops and waits for the owner. A
    # supervisor that always granted itself one more attempt would make the budget a slower loop
    # rather than a stop, and an exhausted budget would never mean anything.
    local selfmax used appr_all
    selfmax="$(resolve_override MAX_SELF_EXTENSIONS "$n")"
    [[ "$selfmax" =~ ^[0-9]+$ ]] || selfmax=2
    appr_all="$(approval_entries "$n" HEAD 2> /dev/null)" || appr_all=""
    used="$(awk -F'\t' -v b="$name" '$1 == "budget" && $7 == b && $9 == "supervisor" { c++ } END { print c+0 }' <<< "$appr_all")"
    if (( used >= selfmax )); then
      log "  budget $name of milestone $n exhausted ($display) and the supervisor has already extended it $used time(s), the limit MAX_SELF_EXTENSIONS allows"
      log "  this is a stop, not a retry: an unattended run does not extend its own budget without end"
      # One exhausted event, written by the refusal below; this only says why the mode did not save it.
      why_self="the supervisor's $used self-granted extension(s) reached MAX_SELF_EXTENSIONS=$selfmax; only the owner can allow another"
    elif compare_consult "$n" && APPROVE_COMPARISON="$CMP_VERDICT" \
         APPROVE_REASON="budget $name exhausted ($display) before $verb, $(date -Is)" \
         "$SELF" approve "$n" budget "$name" --as supervisor > /dev/null 2>&1; then
      # The comparison answer rides on the approval entry in its own field and on the event, and
      # is read by nothing that decides: the grant above rests on the budget reason, not on it.
      log "  budget $name of milestone $n exhausted ($display); the supervisor granted one more attempt, $((used + 1)) of $selfmax (APPROVAL_MODE=supervisor); comparison: $CMP_VERDICT"
      emit_event budget "$n" "$(json_obj budget="$name" action=extra-attempt limit:="$limit" count:="$count" \
        granted_by=supervisor detail="the supervisor's extension $((used + 1)) of $selfmax before $verb" \
        comparison="$CMP_VERDICT" comparison_reason="$CMP_REASON")"
      return 0
    else
      log "  could not record the supervisor's budget approval; refusing as in owner mode"
    fi
  fi
  log "refused: budget $name exhausted for milestone $n ($display): $verb refused; sandboxes and bundles are kept; owner approval needed: $SELF approve $n budget $name"
  log "budget exhausted milestone=$n budget=$name count=$count limit=$limit verb=$verb at=$(date -Is)"
  status_set_next "$n" "$(resolve_lane "$n")" "$sb" "ESCALATED: $name exhausted ($display); owner approval needed: approve $n budget $name"
  emit_event budget "$n" "$(json_obj budget="$name" action=exhausted limit:="$limit" count:="$count" events_count:="$evc" chain_count:="$chc" \
    detail="$verb refused${why_self:+; $why_self}")"
  exit 2
}

# ---------------------------------------------------------------- spend (U9)
do_spend() {
  # spend <n>: read-only, and exit 0 on every answer (R23). What budget_guard will act on for
  # milestone <n> -- budget_state's count in force and limit, with both source counts and whether
  # they disagree (R24) -- the extensions granted and by whom, read from the committed approvals
  # where budget_guard reads them, and the failed gates split by class. The split reads the failing
  # step's own failure signature (recorded, else derived from the sealed step log): a failure whose
  # signature names a version or toolchain mismatch, or a missing tool, is an environment failure
  # even where the integrate event's rule class says code. It informs; budget_guard never reads it.
  local n="$1" out selfmax appr
  echo "spend milestone $n"
  if ! out="$(budget_state "$n" 2>&1)"; then
    echo "  unknown: the attempt budgets cannot be read: $out"
    spend_phase_cost "$n"
    return 0
  fi
  selfmax="$(resolve_override MAX_SELF_EXTENSIONS "$n")"
  [[ "$selfmax" =~ ^[0-9]+$ ]] || selfmax=2
  appr="$(approval_entries "$n" HEAD 2> /dev/null)" || appr="unreadable"
  python3 - "$n" "$REPO" "$(dirname "$SELF")/grade.py" "$selfmax" "$out" "$appr" <<'PY'
import importlib.util, json, os, sys
n, repo, grade_path, selfmax, state, appr = sys.argv[1:]
try:
    spec = importlib.util.spec_from_file_location("grade_for_spend", grade_path)
    grade = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(grade)
except Exception:
    grade = None
for line in state.splitlines():
    f = line.split("\t")
    if len(f) < 10:
        continue
    name, st, count, limit, evc, chc, display = f[:7]
    src = "events.jsonl %s, chain.log %s" % (evc, chc)
    if evc == "-":
        src = "chain.log launches"
    elif evc != chc:
        src += "; they disagree, and the larger is in force"
    else:
        src += "; they agree"
    print("  %-16s in force %s (%s)  %s" % (name, display, st, src))
if appr == "unreadable":
    print("  %-16s unknown: .milestones/approvals/%s.md cannot be read at HEAD" % ("extensions", n))
else:
    rows = [a.split("\t") for a in appr.splitlines() if a.strip()]
    bud = [r for r in rows if r[0] == "budget"]
    for name in ("failed_gates", "finishing_turns", "wall_hours"):
        mine = [r for r in bud if r[6] == name]
        sup = sum(1 for r in mine if len(r) > 8 and r[8] == "supervisor")
        if mine:
            print("  %-16s %s: %d by the supervisor of MAX_SELF_EXTENSIONS=%s, %d by the owner"
                  % ("extensions", name, sup, selfmax, len(mine) - sup))
    if not bud:
        print("  %-16s none granted" % "extensions")
# The failed gates, by the predicate budget_state counts for events.jsonl, so the split's total
# is that source's count.
evs = []
try:
    for l in open(os.path.join(repo, ".milestones", "events.jsonl"), errors="replace"):
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("change_id") == "milestone:" + n:
            evs.append(e)
except OSError:
    pass
fails = [e for e in evs if (e.get("type") == "integrate" and e.get("result") == "fail" and e.get("failed_step"))
         or (e.get("type") == "finding" and e.get("stage") == "gate" and str(e.get("title", "")).startswith("gate FAIL"))]

def signature(e):
    b, stepname = e.get("bundle"), e.get("failed_step") or e.get("step")
    if not b:
        return None, None
    try:
        ev = json.load(open(os.path.join(repo, b, "evidence.json")))
    except (OSError, ValueError):
        return None, None
    stepname = stepname or ev.get("failed_step")
    for s in ev.get("steps") or []:
        if s.get("name") != stepname:
            continue
        if s.get("failure_signature"):
            return s["failure_signature"], "recorded"
        if grade is not None and s.get("log"):
            try:
                txt = open(os.path.join(repo, b, s["log"]), errors="replace").read()
            except OSError:
                return None, None
            sig = grade.failure_signature(txt)
            return (sig or None), ("log-derived" if sig else None)
    return None, None

ENV_PREFIXES = ("toolchain-mismatch: ", "missing-tool: ")
by_class, lines = {}, []
for e in fails:
    sig, src = signature(e)
    recorded = e.get("failure_class") or ("gate finding" if e.get("type") == "finding" else "unclassified")
    cls = "environment" if (recorded == "environment" or (sig or "").startswith(ENV_PREFIXES)) else \
        ("code" if recorded in ("code", "gate finding", "unclassified") else recorded)
    by_class[cls] = by_class.get(cls, 0) + 1
    lines.append("    %s  %-20s %-12s recorded %s; signature %s" % (
        e.get("at") or "-", e.get("failed_step") or e.get("step") or "-", cls, recorded,
        ("%s (%s)" % (sig, src)) if sig else "none"))
split = ", ".join("%s %d" % kv for kv in sorted(by_class.items())) or "none"
print("  %-16s %d in events.jsonl: %s" % ("failed gates", len(fails), split))
for l in lines:
    print(l)
if grade is None:
    print("  %-16s grade.py beside the driver could not be loaded; no signature was derived from a log" % "note")
PY
  spend_phase_cost "$n"
  return 0
}

spend_phase_cost() {
  # What each phase of milestone <n> has cost so far, computed as `grade.py record` would from
  # chain.log's phase lines and the sandbox transcripts, and written nowhere: before delivery there
  # is no grade record yet. A session no phase line names is `unattributed`; an unpriced model is
  # unknown, never estimated.
  python3 - "$1" "$REPO" "$(dirname "$SELF")/grade.py" <<'PY'
import argparse, importlib.util, sys
from pathlib import Path
n, repo, grade_path = sys.argv[1:]
label = "phase cost"
try:
    spec = importlib.util.spec_from_file_location("grade_for_spend_phases", grade_path)
    grade = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(grade)
    ns = argparse.Namespace(change=None, milestone=n, started=None, accepted=None, runs_dir=None,
                            merge=None, range=None, units=None, via=None)
    rec = grade.compute_record(Path(repo), ns)
except Exception as exc:
    print("  %-16s unknown: %s" % (label, str(exc) or type(exc).__name__))
    sys.exit(0)
pc = rec.get("phase_cost")
if not pc:
    print("  %-16s unknown: no transcript of milestone %s's sandboxes is readable" % (label, n))
    sys.exit(0)
money = lambda c: "unknown" if c is None else "$%.4f" % c
for name, v in pc.items():
    print("  %-16s %-12s %-9s %-16s tokens in %d, cache write %d, cache read %d, out %d%s" % (
        label, name, money(v.get("cost_usd")), v.get("model") or "model unknown", v["input"], v["cache_write"],
        v["cache_read"], v["output"], "  session %s" % v["session"] if v.get("session") else ""))
print("  %-16s %-12s %s" % (label, "total", money(rec.get("cost_usd_estimate"))))
PY
  return 0
}

# ---------------------------------------------------------------- config
config_phase_models() {
  # MODEL_<PHASE>, MODEL_<PHASE>_ID and EFFORT_<PHASE> for milestone <n>, then MODEL_CEILING.
  # A full id grade.PRICES has no key for is flagged: that milestone's whole cost would be null.
  local n="$1" ph model id priced bad grade
  grade="$(dirname "$SELF")/grade.py"
  for ph in "${PHASES[@]}"; do
    model="$(resolve_phase_model "$ph" "$n")"
    id=""; [[ -n "$model" ]] && id="$(model_full_id "$model")"
    priced=""
    if [[ -n "$id" ]]; then
      if [[ ! -f "$grade" ]]; then priced=" (grade.py beside the driver is missing: not checked against grade.PRICES)"
      elif ! python3 -c 'import importlib.util as u, sys
s = u.spec_from_file_location("grade", sys.argv[1]); g = u.module_from_spec(s); s.loader.exec_module(g)
sys.exit(0 if sys.argv[2] in g.PRICES else 1)' "$grade" "$id" 2>/dev/null; then
        priced=" (not in grade.PRICES: this milestone's cost would be null)"
      fi
    fi
    echo "MODEL_$ph=$model"
    echo "MODEL_${ph}_ID=$id$priced"
    echo "EFFORT_$ph=$(resolve_phase_effort "$ph" "$n")"
    echo "TIMEOUT_$ph=$(phase_timeout "$ph" "$n")"
  done
  bad="$(model_ceiling_violations "$n" | paste -sd, - | sed 's/,/, /g')"
  if [[ -z "$bad" ]]; then echo "MODEL_CEILING=ok"; else echo "MODEL_CEILING=refused: $bad"; fi
}

do_config() {
  # What milestone <n> resolves to, one KEY=value per line, so a launch can be checked
  # before a run is spent on it.
  local n="$1" key
  local ev="EVALUATE_$n" tv="EVALUATE_TARGET_$n"
  for key in MEMORY CPUS MODEL EFFORT; do echo "$key=$(resolve_override "$key" "$n")"; done
  config_phase_models "$n"
  echo "LANE=$(resolve_lane "$n")"
  if [[ "${!ev:-}" == 1 ]]; then echo "EVALUATE=1"; else echo "EVALUATE=0"; fi
  echo "EVALUATE_TARGET=${!tv:-}"
  echo "APPROVAL_MODE=$APPROVAL_MODE"
  echo "GATE_SETUP=$GATE_SETUP"
  echo "GATE=$GATE"
  echo "GATE_ENV=$GATE_ENV"
  echo "GATE_ENV_PROBE=$GATE_ENV_PROBE"
  echo "INTEGRATE_GATE_WHERE=$INTEGRATE_GATE_WHERE"
  for key in MAX_FAILED_GATES MAX_FINISHING_TURNS MAX_HOURS; do echo "$key=$(resolve_override "$key" "$n")"; done
  if [[ -n "$GATE" || ${#GATE_STEPS[@]} -gt 0 ]]; then
    load_gate_steps
    for key in "${!ST_NAME[@]}"; do echo "GATE_STEP=${ST_KIND[key]}|${ST_NAME[key]}|${ST_CMD[key]}${ST_ONLY[key]:+|${ST_ONLY[key]}}"; done
  fi
}

# ---------------------------------------------------------------- prompt verb
do_prompt() {
  # The prompt a launch of milestone <n> would send, built without launching: written to
  # logs/milestones/milestone-<n>.prompt and printed.
  local n="$1"
  [[ -f "$REPO/$MILESTONES_FILE" ]] || die "no milestones file $MILESTONES_FILE: set MILESTONES_FILE in .milestones/config"
  [[ -n "$(milestone_section "$n")" ]] || die "no '## Milestone $n' section in $MILESTONES_FILE"
  acceptance_launch_check "$n" >&2   # chain.log and stderr: stdout is the prompt itself
  # A launch sends three briefs, one per phase, each written to logs/milestones/milestone-<n>-<phase>.prompt;
  # the implement and review briefs name the plan path the plan handoff will give, which does not
  # exist yet. All three, each under a header line, are printed and written to milestone-<n>.prompt.
  local ph foreign
  for ph in "${PHASE_NAMES[@]}"; do
    phase_brief "$n" "$ph" > "$LOGS/milestone-$n-$ph.prompt"
    foreign="$(phase_foreign_steps "$ph" < "$LOGS/milestone-$n-$ph.prompt" | paste -sd, - | sed 's/,/, /g')"
    [[ -z "$foreign" ]] || echo "warning: the $ph brief names $foreign, owned by another phase" >&2
  done
  for ph in "${PHASE_NAMES[@]}"; do
    echo "===== the $ph phase's brief: logs/milestones/milestone-$n-$ph.prompt ====="
    cat "$LOGS/milestone-$n-$ph.prompt"
  done > "$LOGS/milestone-$n.prompt"
  cat "$LOGS/milestone-$n.prompt"
}

# ---------------------------------------------------------------- residual verb (U7)
do_residual() {
  # residual close <id> "<reason>" | residual list | residual backfill [--write] [--milestone N]: grade.py's
  # residuals actions on this project's events ledger. A close is the supervisor's decision, so its line
  # says written_by supervisor; backfill is a dry run unless --write.
  local grade_py act="${RESIDUAL_ARGS[0]:-}" rc=0
  grade_py="$(dirname "$SELF")/grade.py"
  case "$act" in
    close)
      (( ${#RESIDUAL_ARGS[@]} == 3 )) && [[ -n "${RESIDUAL_ARGS[2]// /}" ]] || die 'residual close <id> "<reason>": the id and why it is closed'
      python3 "$grade_py" residuals close "${RESIDUAL_ARGS[1]}" --reason "${RESIDUAL_ARGS[2]}" --project "$REPO" --written-by supervisor || rc=$? ;;
    list)
      (( ${#RESIDUAL_ARGS[@]} == 1 )) || die "residual list takes nothing else"
      python3 "$grade_py" residuals list --project "$REPO" || rc=$? ;;
    backfill)
      python3 "$grade_py" residuals backfill --project "$REPO" --written-by supervisor "${RESIDUAL_ARGS[@]:1}" || rc=$? ;;
    *) die 'residual close <id> "<reason>" | residual list | residual backfill [--write] [--milestone N]' ;;
  esac
  (( rc == 0 )) || exit "$rc"
}

# ---------------------------------------------------------------- dispatch
if [[ "$VERB" != mutate && -n "$MUTATE_STEPS" ]]; then die "--steps belongs to mutate"; fi
[[ -z "$VERB" || -z "$FROM_PHASE" ]] || die "--from-phase belongs to a relaunch: run-milestones.sh N --sandbox ID --from-phase <phase>"
if [[ "$VERB" != mutate && -n "$MUTATE_WHERE" ]]; then die "--where belongs to mutate"; fi
if [[ "$VERB" != mutate && "$VERB" != approve && -n "$MUTATE_REF" ]]; then die "--ref belongs to mutate and approve"; fi
if [[ "$VERB" != accept ]] && (( ACCEPT_INIT || ACCEPT_FORCE )) || [[ "$VERB" != accept && -n "$ACCEPT_CRITERION$ACCEPT_CONTEXT" ]]; then
  die "--init, --force, --criterion and --context belong to accept"
fi
if [[ "$VERB" != accept && "$VERB" != integrate && -n "$ACCEPT_EVIDENCE" ]]; then
  die "--evidence belongs to accept and integrate"
fi
if [[ "$VERB" == accept ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && -z "$SANDBOX" && ${#MILESTONES[@]} -eq 1 ]] || die "accept takes one milestone: accept N --init | accept N --criterion N.c<i> --evidence ... | --context evaluator:<text>"
  do_accept; exit 0
fi
if [[ "$VERB" == approve ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && ${#MILESTONES[@]} -eq 1 ]] || die "approve takes one milestone: approve N <kind> <item...>"
  do_approve; exit 0
fi
if [[ "$VERB" == mutate ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && ${#MILESTONES[@]} -eq 1 ]] || die "mutate takes one milestone and a patch: mutate N <patch> [--ref REF] [--steps name,name] [--sandbox ID]"
  do_mutate; exit "$MUTATE_EXIT"
fi
if [[ "$VERB" == integrate ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && -z "$SANDBOX" ]] || die "integrate takes a sandbox id and an optional milestone, nothing else"
  do_integrate; exit 0
fi
if [[ "$VERB" == config ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && ${#MILESTONES[@]} -eq 1 ]] || die "config takes one milestone, e.g. config 6"
  do_config "${MILESTONES[0]}"; exit 0
fi
if [[ "$VERB" == spend ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && -z "$SANDBOX" && ${#MILESTONES[@]} -eq 1 ]] || die "spend takes one milestone, e.g. spend 11"
  do_spend "${MILESTONES[0]}"; exit 0
fi
if [[ "$VERB" == prompt ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && -z "$SANDBOX" && ${#MILESTONES[@]} -eq 1 ]] || die "prompt takes one milestone, e.g. prompt 6"
  do_prompt "${MILESTONES[0]}"; exit 0
fi
if [[ -n "$VERB" ]]; then
  [[ -z "$INSIDE" && -z "$CONTINUE" && ${#MILESTONES[@]} -eq 0 ]] || die "$VERB takes no milestone or --continue"
  "do_$VERB"; exit 0
fi

if [[ -n "$INSIDE" ]]; then
  inside_body
  exit $?
fi

if (( ${#MILESTONES[@]} > 1 )); then
  die "one milestone per launch (asked for ${MILESTONES[*]}): the supervisor reviews between milestones, so a chain inside one unit would skip that review. Launch ${MILESTONES[0]}, review, then the next."
fi

continue_milestone() {
  # The milestone a --continue or --from-phase relaunch of $SANDBOX is for: the number given, else the
  # sandbox's milestone tag. The unit is tagged milestone=<n>, and integrate reads that tag back: never a word.
  local flag="$1" n="${MILESTONES[0]:-}" found=""
  if [[ -z "$n" ]]; then
    n="$(sandbox_milestone_tag "$SANDBOX")"
    [[ -n "$n" ]] && found=" that is a number (found \"$n\")"
    [[ "$n" =~ ^[0-9]+$ ]] || die "$flag: sandbox $SANDBOX has no milestone tag$found; name the milestone: $(basename "$SELF") N --sandbox $SANDBOX $flag ..."
  fi
  echo "$n"
}

if [[ -n "$FROM_PHASE" ]]; then
  # A phase-scoped relaunch: the phase's own session resumed by id, then the rest of the chain and the
  # gate. It is a finishing turn for the budgets, guarded like --continue.
  phase_valid "$FROM_PHASE" || die "--from-phase '$FROM_PHASE': the phases are plan, implement and review"
  [[ -z "$CONTINUE" ]] && (( ! GATE_ONLY )) || die "--from-phase is a relaunch of its own: not with --continue or --gate"
  [[ -n "$SANDBOX" ]] || die "--from-phase needs --sandbox ID: it resumes that sandbox's phase"
  n="$(continue_milestone --from-phase)"
  require_gate
  model_ceiling_check "$n"
  [[ "$FROM_PHASE" == plan ]] && brief_check "$n"   # re-planning reads the brief again; later phases do not
  budget_guard "$n" continue "$SANDBOX"
  launch_unit continue "$n"
  emit_event stage "$n" "$(json_obj stage=finishing-turn applied:=1 phase="$FROM_PHASE" note="--from-phase $FROM_PHASE launched in $SANDBOX")"
  exit 0
fi

if [[ -n "$CONTINUE" ]]; then
  [[ -n "$SANDBOX" ]] || die "--continue needs --sandbox ID"
  n="$(continue_milestone --continue)"
  model_ceiling_check "$n"
  budget_guard "$n" continue "$SANDBOX"
  launch_unit continue "$n"
  emit_event stage "$n" "$(json_obj stage=finishing-turn applied:=1 note="--continue launched in $SANDBOX")"
  exit 0
fi

((${#MILESTONES[@]})) || die "say which milestone, e.g. 6"
n="${MILESTONES[0]}"
require_gate
if (( GATE_ONLY )); then
  [[ -n "$SANDBOX" ]] || die "--gate needs --sandbox ID"
  budget_guard "$n" gate "$SANDBOX"
  retry_consult "$n" gate
  launch_unit gate "$n"
  exit 0
fi
model_ceiling_check "$n"   # the gate-only unit above runs no model; every other launch does
for d in $DEPLOY_MILESTONES; do
  [[ "$n" == "$d" && $DEPLOY == 0 ]] && die "milestone $n deploys; pass --deploy to allow it"
done
brief_check "$n"
lane="$(resolve_lane "$n")"
blocker="$(lane_blocker "$n" "$lane")"
if [[ -n "$blocker" ]]; then
  log "refused: milestone ${blocker%% *} (sandbox ${blocker#* }) in lane $lane has a STATUS.md row with nothing pushed; integrate it, or give milestone $n another lane (LANE_$n) if the two share no dataset or modules"
  exit 2
fi
budget_guard "$n" launch "${SANDBOX:--}"
acceptance_launch_check "$n"
launch_unit milestone "$n"
