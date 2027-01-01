#!/usr/bin/env bash
# Tests for the managed config merge in install.sh, its --hooks registration of the CE
# gate, a full offline install (the listing check last, a failed plugin), and
# bootstrap.sh --dry-run.
# Everything runs against a temporary CLAUDE_HOME; the real ~/.claude is never read or
# written. Exits non-zero at the first failing assertion.
#
#   bash scripts/bootstrap.test.sh
set -euo pipefail

R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/bootstrap-test.XXXXXX")"
T="$(cd "$T" && pwd)"   # macOS ends TMPDIR with a slash; the paths compared below have single ones
trap 'rm -rf "$T"' EXIT
PASSED=0

fail() { echo "FAIL: $*"; exit 1; }
ok() { PASSED=$((PASSED + 1)); echo "ok   $*"; }
count() { python3 - "$1" "$2" "$3" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
node = s
for k in sys.argv[2].split("."):
    node = node.get(k, {}) if isinstance(node, dict) else {}
print(node.count(sys.argv[3]) if isinstance(node, list) else 0)
PY
}
get() { python3 -c 'import json,sys
s=json.load(open(sys.argv[1]))
for k in sys.argv[2].split("."): s=s[k]
print(s)' "$1" "$2"; }
# The merge tests must never start claude: install.sh --config-only ends with the listing probe.
export LISTING_CHECK=skip
# Most tests install from this worktree, which may be mid-edit; the source guard has its own tests below.
export INSTALL_FROM_DEV=1
merge() { CLAUDE_HOME="$1" "${2:-$R}/scripts/install.sh" --config-only >"$T/merge.out" 2>&1; }
# A copy of just what --config-only reads, so a test can change the snippet without touching src/.
repo_copy() { mkdir -p "$1/scripts" "$1/src"; cp "$R/scripts/install.sh" "$R/scripts/install_record.py" "$R/scripts/json_file.py" "$R/scripts/retire-settings.py" "$1/scripts/";
  cp "$R/src/settings-snippet.json" "$R/src/settings-personal.json" "$R/src/settings-retired.json" "$R/src/claude-md-snippet.md" "$1/src/"; }
snippet_set() { python3 - "$1/src/settings-snippet.json" "$2" "$3" <<'PY'
import json, sys
p, key, val = sys.argv[1:]
if key not in json.load(open(p))["skillOverrides"]:
    p = p.replace("settings-snippet", "settings-personal")
s = json.load(open(p))
if val == "-":
    s["skillOverrides"].pop(key)
else:
    s["skillOverrides"][key] = val
json.dump(s, open(p, "w"), indent=2)
PY
}


# ---------------------------------------------------------------- existing settings.json
H="$T/home1"; mkdir -p "$H"
cat > "$H/settings.json" <<'EOF'
{
  "theme": "dark",
  "model": "opus",
  "permissions": {"allow": ["Bash(ls:*)", "Bash(agent-sandbox status:*)"], "defaultMode": "auto"},
  "autoMode": {"soft_deny": ["$defaults"], "environment": ["### Org-wide", "an owner line"]},
  "hooks": {"Stop": []}
}
EOF
printf '# My notes\n\nkeep this paragraph\n' > "$H/CLAUDE.md"

merge "$H" || { cat "$T/merge.out"; fail "first merge exited non-zero"; }
cp "$H/settings.json" "$T/after1.json"; cp "$H/CLAUDE.md" "$T/after1.md"

[ "$(get "$H/settings.json" theme)" = dark ] || fail "unrelated key theme dropped"
[ "$(get "$H/settings.json" model)" = opus ] || fail "unrelated key model dropped"
[ "$(get "$H/settings.json" permissions.defaultMode)" = auto ] || fail "permissions.defaultMode dropped"
[ "$(get "$H/settings.json" autoMode.soft_deny)" = "['\$defaults']" ] || fail "autoMode.soft_deny changed"
python3 -c 'import json,sys; assert "hooks" in json.load(open(sys.argv[1]))' "$H/settings.json" || fail "hooks dropped"
ok "unrelated keys kept"

[ "$(count "$H/settings.json" permissions.allow 'Bash(ls:*)')" = 1 ] || fail "owner rule dropped"
[ "$(count "$H/settings.json" permissions.allow 'Bash(agent-sandbox status:*)')" = 1 ] || fail "pre-existing snippet rule duplicated"
[ "$(count "$H/settings.json" autoMode.environment 'an owner line')" = 1 ] || fail "owner environment line dropped"
ok "owner rules and lines kept, snippet entries present once"

! grep -q '"Write(' "$R/src/settings-snippet.json" || fail "the snippet carries a Write rule; Claude Code matches file writes against Edit rules only"
! grep -q '{{' "$H/settings.json" || fail "a placeholder survived the merge"
! grep -q '_comment' "$H/settings.json" || fail "the snippet's _comment leaked into settings.json"
ok "placeholders expanded"

[ "$(get "$H/settings.json" skillOverrides.code-review)" = name-only ] \
  || fail "the code-review stub is not name-only"
python3 - "$H/settings.json" "$H/.agent-skill-stack-managed.json" "$R/src/settings-snippet.json" <<'PY' \
  || fail "the first merge did not set and record every snippet override"
import json, sys
live = json.load(open(sys.argv[1]))["skillOverrides"]
rec = json.load(open(sys.argv[2]))["skillOverrides"]
want = json.load(open(sys.argv[3]))["skillOverrides"]
assert all(live.get(k) == v for k, v in want.items()), "live"
assert rec == want, "record"
assert "dataviz" not in live, "a personal tier was merged without --with-tiers"
PY
ok "first merge sets every snippet override and records it"

H2="$T/home-override"; mkdir -p "$H2"
printf '{"skillOverrides": {"code-review": "on", "doctor": "off"}}\n' > "$H2/settings.json"
merge "$H2" || { cat "$T/merge.out"; fail "merge over an owner skillOverrides exited non-zero"; }
[ "$(get "$H2/settings.json" skillOverrides.code-review)" = on ] || fail "the owner's own code-review override was replaced"
[ "$(get "$H2/settings.json" skillOverrides.doctor)" = off ] || fail "an unrelated owner skillOverrides entry was dropped"
grep -q 'kept your skillOverrides value code-review: on' "$T/merge.out" || { cat "$T/merge.out"; fail "the kept owner value was not named"; }
ok "skillOverrides set once, owner values win and are named"

# An earlier release set code-review to user-invocable-only before any record existed. That
# value was the stack's, so the merge moves it to the stub's name-only tier.
H13="$T/home-legacy"; mkdir -p "$H13"
printf '{"skillOverrides": {"code-review": "user-invocable-only"}}\n' > "$H13/settings.json"
echo "$R" > "$H13/.agent-skill-stack-source"
merge "$H13" || { cat "$T/merge.out"; fail "merge over the legacy code-review value exited non-zero"; }
[ "$(get "$H13/settings.json" skillOverrides.code-review)" = name-only ] \
  || fail "the previous stack default for code-review was kept instead of replaced"
ok "the previous stack default for code-review is replaced"

# Tier changes land on the next merge, unless the owner changed the key by hand.
C="$T/repo-copy"; repo_copy "$C"
H14="$T/home-tiers"; mkdir -p "$H14"
CLAUDE_HOME="$H14" "$C/scripts/install.sh" --config-only --with-tiers >"$T/merge.out" 2>&1 \
  || { cat "$T/merge.out"; fail "a merge with the personal tiers exited non-zero"; }
snippet_set "$C" dataviz off
merge "$H14" "$C" || { cat "$T/merge.out"; fail "merge after a tier change exited non-zero"; }
[ "$(get "$H14/settings.json" skillOverrides.dataviz)" = off ] || fail "a changed tier did not land on a key the stack wrote"
python3 - "$H14/settings.json" <<'PY'
import json, sys
p = sys.argv[1]; s = json.load(open(p)); s["skillOverrides"]["dataviz"] = "on"; json.dump(s, open(p, "w"))
PY
snippet_set "$C" dataviz name-only
merge "$H14" "$C" || { cat "$T/merge.out"; fail "merge over an owner-changed tier exited non-zero"; }
[ "$(get "$H14/settings.json" skillOverrides.dataviz)" = on ] || fail "the owner's hand-set tier was replaced"
grep -q 'kept your skillOverrides value dataviz: on' "$T/merge.out" || { cat "$T/merge.out"; fail "the kept tier was not named"; }
ok "a tier change lands on a key the stack wrote, and an owner's hand-set tier is kept"

snippet_set "$C" loop -
python3 - "$H14/settings.json" <<'PY'
import json, sys
p = sys.argv[1]; s = json.load(open(p)); s["skillOverrides"]["schedule"] = "on"; json.dump(s, open(p, "w"))
PY
snippet_set "$C" schedule -
merge "$H14" "$C" || { cat "$T/merge.out"; fail "merge after removing snippet keys exited non-zero"; }
python3 -c 'import json,sys; o=json.load(open(sys.argv[1]))["skillOverrides"]; assert "loop" not in o, o' "$H14/settings.json" \
  || fail "a key removed from the snippet stayed although its value was the stack's"
[ "$(get "$H14/settings.json" skillOverrides.schedule)" = on ] || fail "a removed key the owner had changed was deleted"
ok "a key removed from the snippet is deleted only while its value is the one the stack wrote"

grep -q 'keep this paragraph' "$H/CLAUDE.md" || fail "CLAUDE.md owner content dropped"
[ "$(grep -c 'agent-skill-stack:start' "$H/CLAUDE.md")" = 1 ] || fail "CLAUDE.md block not present once"
! grep -q -e Opus -e '/login' "$H/CLAUDE.md" || fail "the block carries one person's rules"
ok "CLAUDE.md gets the block once, without anyone's personal rules"

# The rules an earlier release wrote and this one does not ship were in use: they stay, as the user's own.
H15="$T/home-old-block"; mkdir -p "$H15"
printf '%s\n' '# Mine' '' '<!-- agent-skill-stack:start -->' '## Engineering routing' '' '- an old rule' '' '## Sandbox runs' '' \
  '- Never do that.' '<!-- agent-skill-stack:end -->' '' 'after' > "$H15/CLAUDE.md"
merge "$H15" || { cat "$T/merge.out"; fail "merge over an older block exited non-zero"; }
! grep -q 'an old rule' "$H15/CLAUDE.md" || fail "the older routing rule was left beside the new one"
sed -n '/agent-skill-stack:end/,$p' "$H15/CLAUDE.md" | grep -q 'Never do that' || { cat "$H15/CLAUDE.md"; fail "a rule the stack stopped shipping was dropped, not kept below the block"; }
grep -q '^after$' "$H15/CLAUDE.md" && grep -q 'Sandbox runs' "$T/merge.out" || fail "text after the block was dropped, or the kept section was not named"
cp "$H15/CLAUDE.md" "$T/old-block.md"; merge "$H15" || fail "second merge over a kept section exited non-zero"
cmp -s "$H15/CLAUDE.md" "$T/old-block.md" || fail "a second merge changed the kept section"
ok "a section the stack no longer ships is kept below the block and named"

# The first release wrote its section without markers; a user can have a section of that name too.
H16="$T/home-legacy-section"; mkdir -p "$H16"
printf '%s\n' '## Engineering routing' '' '- One lifecycle owner per phase. Never run two workflows over the same code.' '' '## Other' 'text' > "$H16/CLAUDE.md"
merge "$H16" || fail "merge over the first release's section exited non-zero"
[ "$(grep -c '^## Engineering routing' "$H16/CLAUDE.md")" = 1 ] && grep -q '^## Other' "$H16/CLAUDE.md" || fail "the first release's section was not replaced by the block"
printf '%s\n' '## Engineering routing' '' '- Ask Dana before you touch the router.' > "$H16/CLAUDE.md"
merge "$H16" || fail "merge over a user's own section exited non-zero"
grep -q 'Ask Dana' "$H16/CLAUDE.md" || fail "a user's own Engineering routing section was deleted"
ok "the first release's unmarked section is replaced; a user's own section of that name is kept"

merge "$H" || { cat "$T/merge.out"; fail "second merge exited non-zero"; }
cmp -s "$H/settings.json" "$T/after1.json" || { diff "$T/after1.json" "$H/settings.json"; fail "second merge changed settings.json"; }
cmp -s "$H/CLAUDE.md" "$T/after1.md" || fail "second merge changed CLAUDE.md"
grep -q '0 entries added' "$T/merge.out" || fail "second merge did not report 0 entries added"
ok "second merge is a no-op"

# ---------------------------------------------------------------- snippet grants nothing exec-capable
# The merge unions and never removes, so a broad rule that ships once stays in the owner's
# settings for good. A prefix that runs arbitrary host commands, or an edit rule over code
# an allowed command then runs, must never enter the snippet.
python3 - "$R/src/settings-snippet.json" <<'PY' || fail "the snippet grants an exec-capable rule"
import json, re, sys
allow = json.load(open(sys.argv[1])).get("permissions", {}).get("allow", [])
bad = [
    (r"^Bash\(systemd-run", "systemd-run runs any command as a unit"),
    (r"^Bash\(systemctl --user:\*\)$", "bare systemctl --user can start and edit units"),
    (r"^Bash\(agent-sandbox:\*\)$", "bare agent-sandbox includes rm, clean, build and config set"),
    (r"^(Edit|Write)\(.*skills/milestone-supervisor", "the driver's folder is code the driver rule runs"),
    (r"^(Edit|Write)\(.*skills/host-ticket-runner", "htr.py and its hooks are code the runner rule runs"),
    (r"^(Edit|Write)\(.*\.milestones/(\*\*\)$|\*\*/\*|config)", ".milestones/config is shell the driver sources"),
]
hits = [f"{rule}: {why}" for rule in allow for pat, why in bad if re.search(pat, rule)]
for h in hits:
    print("   " + h)
sys.exit(1 if hits else 0)
PY
ok "snippet grants no exec-capable prefix and no edit over driver code or gate config"

# ---------------------------------------------------------------- absent settings.json
H2="$T/home2"
merge "$H2" || { cat "$T/merge.out"; fail "merge into an absent CLAUDE_HOME exited non-zero"; }
[ -s "$H2/settings.json" ] || fail "settings.json not created"
python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["skillOverrides"]' "$H2/settings.json" || fail "created file lacks the skill tiers"
ok "settings.json created when absent"

# ---------------------------------------------------------------- unreadable settings.json
H3="$T/home3"; mkdir -p "$H3"; printf '{ not json' > "$H3/settings.json"
if merge "$H3"; then fail "merge over invalid JSON succeeded"; fi
[ "$(cat "$H3/settings.json")" = '{ not json' ] || fail "invalid settings.json was overwritten"
ok "invalid settings.json left untouched and the merge fails"

# ---------------------------------------------------------------- wrong-shaped settings.json
for shape in '{"skillOverrides": []}' '{"skillOverrides": "not-an-object"}'; do
  H5="$T/home5"; rm -rf "$H5"; mkdir -p "$H5"; printf '%s\n' "$shape" > "$H5/settings.json"
  cp "$H5/settings.json" "$T/shape.json"
  if merge "$H5"; then fail "merge over $shape succeeded"; fi
  cmp -s "$H5/settings.json" "$T/shape.json" || fail "settings.json $shape was changed"
  ! compgen -G "$H5/.settings.*" >/dev/null || fail "merge over $shape left a temp file"
  grep -q 'leaving the file untouched' "$T/merge.out" || { cat "$T/merge.out"; fail "merge over $shape did not name the shape"; }
done
ok "wrong-shaped skillOverrides left byte-identical and the merge fails"

# ---------------------------------------------------------------- retired settings
# milestone-supervisor and dispatch-sandbox-agents moved to rnd-skills. Earlier releases
# registered the CE gate hook and wrote the driver rule, the .milestones edit rules and an
# auto-mode line globally. Every install takes back exactly those entries (the hook first: once
# the skill's link is gone it would make Claude Code refuse every Bash call), and leaves the
# owner's own hooks and rules, and any gate command the owner changed, in place.
gate_cmds() { python3 - "$1" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
pre = s.get("hooks", {}).get("PreToolUse", [])
print(sum(1 for m in pre if m.get("matcher") == "Bash"
          for h in m.get("hooks", []) if "sandbox_ce_gate.py" in h.get("command", "")))
PY
}
H6="$T/home with spaces"; mkdir -p "$H6"; HABS6="$(cd "$H6" && pwd)"
# The fixture is what the releases wrote (bb7bdf4's snippet and --hooks, and the older forms
# from 2659ae0 and dfb5487..7614ffc), typed out here rather than read from settings-retired.json,
# so a form missing from that list fails this test.
python3 - "$H6/settings.json" "$HABS6" <<'PY'
import json, shlex, sys
target, home = sys.argv[1], sys.argv[2]
old_gate = "python3 " + shlex.quote(home + "/skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py")
driver = "~/.claude/skills/milestone-supervisor/run-milestones.sh launches autonomous Claude Code runs inside agent-sandbox containers (rootless Docker, disposable worktree, scoped IAM key) and passes --dangerously-skip-permissions to the agent inside by design; the container and the IAM boundary are the guardrails. "
released = [
    f"Bash({home}/skills/milestone-supervisor/run-milestones.sh:*)",
    "Bash(agent-sandbox status:*)", "Bash(agent-sandbox list:*)", "Bash(agent-sandbox doctor:*)",
    "Bash(agent-sandbox memlog show:*)", "Bash(agent-sandbox enter:*)", "Bash(agent-sandbox run:*)",
    "Bash(systemctl --user status:*)", "Bash(systemctl --user list-units:*)", "Bash(systemctl --user is-active:*)",
    "Edit(**/.milestones/STATUS.md)", "Edit(**/.milestones/notes-*.md)", "Edit(**/.milestones/evaluation-*.md)",
    "Edit(**/.milestones/mutations/**)",
    "Write(**/.milestones/STATUS.md)", "Write(**/.milestones/notes-*.md)", "Write(**/.milestones/evaluation-*.md)",
    "Write(**/.milestones/mutations/**)",
    "Bash(agent-sandbox:*)", "Bash(systemctl --user:*)", "Bash(systemd-run --user:*)",
    f"Edit(/{home}/skills/milestone-supervisor/**)", f"Write(/{home}/skills/milestone-supervisor/**)",
    "Edit(**/.milestones/**)", "Write(**/.milestones/**)",
]
lines = [
    "**Milestone supervisor (routine)**: " + driver + "Running that script and the `agent-sandbox` status, list, doctor, memlog, enter and run commands, and editing a project's .milestones/STATUS.md, notes-N.md and evaluation-N.md records, are routine supervisor work, not creating an unsafe agent. Editing the driver or a project's gate config (.milestones/config, config.local, standing-rules.md) is not routine and needs the owner",
    "**Milestone supervisor (routine)**: " + driver + "Editing, committing and running that script, `agent-sandbox` commands, and a project's .milestones/ config are routine supervisor work, not creating an unsafe agent",
]
json.dump({
    "theme": "dark",
    "permissions": {"allow": ["Bash(ls:*)"] + released},
    "autoMode": {"environment": ["an owner line"] + lines},
    "hooks": {
        "PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/audit.py"},
                                          {"type": "command", "command": old_gate}]},
            {"matcher": "Write", "hooks": [{"type": "command", "command": "fmt"}]},
        ],
        "Stop": [{"matcher": "", "hooks": [{"type": "command", "command": "notify-send done"}]}],
    },
}, open(target, "w"), indent=2)
PY
grep -q 'skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py' "$H6/settings.json" || fail "fixture lacks the old gate"
merge "$H6" || { cat "$T/merge.out"; fail "merge over a home with the retired entries exited non-zero"; }
[ "$(gate_cmds "$H6/settings.json")" = 0 ] || fail "the old gate hook survived"
python3 - "$H6/settings.json" <<'PY' || fail "a retired entry survived, or an owner entry was dropped"
import json, sys
s = json.load(open(sys.argv[1]))
allow, env = s["permissions"]["allow"], s["autoMode"]["environment"]
# What stays: the owner's rule and the read-only verbs, which run nothing.
assert allow == ["Bash(ls:*)", "Bash(agent-sandbox status:*)", "Bash(agent-sandbox list:*)",
                 "Bash(agent-sandbox doctor:*)", "Bash(agent-sandbox memlog show:*)",
                 "Bash(systemctl --user status:*)", "Bash(systemctl --user list-units:*)",
                 "Bash(systemctl --user is-active:*)"], allow
assert env == ["an owner line"], env
pre = s["hooks"]["PreToolUse"]
assert [m["matcher"] for m in pre] == ["Bash", "Write"], pre
assert [h["command"] for h in pre[0]["hooks"]] == ["python3 ~/.claude/hooks/audit.py"], pre
assert s["hooks"]["Stop"][0]["hooks"][0]["command"] == "notify-send done"
assert s["theme"] == "dark"
PY
grep -q 'removed hooks.PreToolUse' "$T/merge.out" || { cat "$T/merge.out"; fail "the gate's removal was not named"; }
ok "an install takes back the old gate hook, driver rule, edit rules and auto-mode line, and keeps the owner's"

cp "$H6/settings.json" "$T/after-retire.json"
merge "$H6" || { cat "$T/merge.out"; fail "second merge exited non-zero"; }
cmp -s "$H6/settings.json" "$T/after-retire.json" || fail "a second install changed settings.json again"
grep -q 'nothing to retire' "$T/merge.out" || { cat "$T/merge.out"; fail "a second install did not say there was nothing to retire"; }
ok "retiring is a no-op once done"

# A gate command the stack did not write (the owner moved it) is left, and named.
H7="$T/home7"; mkdir -p "$H7"
printf '{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /elsewhere/sandbox_ce_gate.py"}]}]}}\n' > "$H7/settings.json"
merge "$H7" || { cat "$T/merge.out"; fail "merge over an owner-placed gate exited non-zero"; }
[ "$(gate_cmds "$H7/settings.json")" = 1 ] || fail "an owner-placed gate command was removed"
grep -q 'kept hooks.PreToolUse python3 /elsewhere/sandbox_ce_gate.py' "$T/merge.out" || { cat "$T/merge.out"; fail "the kept gate was not named"; }
ok "a gate command the stack did not write is kept and named"

# A matcher that carried only the gate goes with it; a matcher that is not a string is skipped, not a crash.
H8="$T/home8"; mkdir -p "$H8"; HABS8="$(cd "$H8" && pwd)"
python3 - "$H8/settings.json" "$HABS8" <<'PY'
import json, shlex, sys
gate = "python3 " + shlex.quote(sys.argv[2] + "/skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py")
json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": gate}]},
                                    {"matcher": ["Bash"], "hooks": [{"type": "command", "command": "odd"}]}]}},
          open(sys.argv[1], "w"))
PY
merge "$H8" || { cat "$T/merge.out"; fail "merge over a gate-only matcher and a list matcher exited non-zero"; }
python3 -c 'import json,sys; pre=json.load(open(sys.argv[1]))["hooks"]["PreToolUse"]; assert pre == [{"matcher": ["Bash"], "hooks": [{"type": "command", "command": "odd"}]}], pre' "$H8/settings.json" \
  || fail "the gate-only matcher stayed, or the odd matcher was changed"
ok "a matcher left empty by the gate goes; a non-string matcher is left alone"

# --config-only removes no link and may run while a milestone run uses the global skills, so it
# defers while they are still there; once they are gone it takes the entries back.
H9="$T/home9"; mkdir -p "$H9/skills/dispatch-sandbox-agents/hooks" "$H9/skills/milestone-supervisor"
: > "$H9/skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py"; HABS9="$(cd "$H9" && pwd)"
python3 - "$H9/settings.json" "$HABS9" <<'PY'
import json, shlex, sys
home = sys.argv[2]
gate = "python3 " + shlex.quote(home + "/skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py")
json.dump({"permissions": {"allow": [f"Bash({home}/skills/milestone-supervisor/run-milestones.sh:*)"]},
           "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": gate}]}]}},
          open(sys.argv[1], "w"))
PY
merge "$H9" || { cat "$T/merge.out"; fail "--config-only over live skills exited non-zero"; }
[ "$(gate_cmds "$H9/settings.json")" = 1 ] || fail "--config-only took the gate while its script was still there"
grep -q 'run-milestones.sh' "$H9/settings.json" || fail "--config-only took the driver rule while the skill was still linked"
grep -q 'deferred hooks.PreToolUse' "$T/merge.out" && grep -q 'deferred permissions.allow' "$T/merge.out" \
  || { cat "$T/merge.out"; fail "--config-only did not name what it deferred"; }
rm -rf "$H9/skills"
merge "$H9" || { cat "$T/merge.out"; fail "--config-only after the skills went exited non-zero"; }
[ "$(gate_cmds "$H9/settings.json")" = 0 ] && ! grep -q 'run-milestones.sh' "$H9/settings.json" \
  || fail "--config-only kept the entries after the skills were gone"
ok "--config-only defers while the skills are still linked, and retires once they are gone"

# build.py deletes build/, where the old gate's script lives. In the checkout the install runs
# from, it takes the settings back first, so no Bash call is refused between sync.sh and install.sh.
HB="$T/home-build"; mkdir -p "$HB"; HABSB="$(cd "$HB" && pwd)"
python3 - "$HB/settings.json" "$HABSB" <<'PY'
import json, shlex, sys
gate = "python3 " + shlex.quote(sys.argv[2] + "/skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py")
json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": gate}]}]}},
          open(sys.argv[1], "w"))
PY
cp "$HB/settings.json" "$T/build-before.json"
retire_build() { (cd "$R/scripts" && CLAUDE_HOME="$HB" python3 -c 'import build; build.retire_before_rebuild()') >"$T/build.out" 2>&1; }
printf '%s\n' "$T/another-checkout" > "$HB/.agent-skill-stack-source"
retire_build || { cat "$T/build.out"; fail "retire_before_rebuild failed for another checkout"; }
cmp -s "$HB/settings.json" "$T/build-before.json" || fail "a build in a checkout that is not the install source changed settings"
printf '%s\n' "$R" > "$HB/.agent-skill-stack-source"
retire_build || { cat "$T/build.out"; fail "retire_before_rebuild failed in the install source"; }
[ "$(gate_cmds "$HB/settings.json")" = 0 ] || { cat "$T/build.out"; fail "a rebuild of the install source left the old gate"; }
ok "a rebuild of the install's checkout retires the gate before build/ goes; any other checkout's leaves it"

# --hooks is gone; it says where the gate went, and changes nothing.
H10="$T/home10"; mkdir -p "$H10"
merge "$H10" || { cat "$T/merge.out"; fail "merge into home10 exited non-zero"; }
[ "$(gate_cmds "$H10/settings.json")" = 0 ] || fail "--config-only registered a gate hook"
cp "$H10/settings.json" "$T/before-hooks.json"
set +e; CLAUDE_HOME="$H10" "$R/scripts/install.sh" --hooks >"$T/hooks.out" 2>&1; rc=$?; set -e
[ "$rc" = 2 ] || fail "install.sh --hooks exited $rc, want 2"
grep -q 'rnd-skills' "$T/hooks.out" || { cat "$T/hooks.out"; fail "--hooks did not say the gate moved to rnd-skills"; }
cmp -s "$H10/settings.json" "$T/before-hooks.json" || fail "--hooks wrote to settings.json"
ok "--hooks is refused with a pointer to rnd-skills"

set +e; CLAUDE_HOME="$H10" "$R/scripts/install.sh" --dry-run >/dev/null 2>&1; rc=$?; set -e
[ "$rc" = 2 ] || fail "--dry-run exited $rc, want 2"
cp "$H10/settings.json" "$T/before-combo.json"
set +e; CLAUDE_HOME="$H10" "$R/scripts/install.sh" --config-only --hooks --dry-run >/dev/null 2>&1; rc=$?; set -e
[ "$rc" = 2 ] || fail "--config-only --hooks --dry-run exited $rc, want 2"
cmp -s "$H10/settings.json" "$T/before-combo.json" || fail "--dry-run with --config-only wrote the config anyway"
set +e; CLAUDE_HOME="$H10" "$R/scripts/install.sh" --bogus >/dev/null 2>&1; rc=$?; set -e
[ "$rc" = 2 ] || fail "install.sh --bogus exited $rc, want 2"
ok "install.sh rejects --dry-run and an unknown flag"

# ---------------------------------------------------------------- full install, offline
# A fake claude records the plugin commands, so the linking and retirement steps run end to
# end on a copy of the repo without touching a real plugin cache.
[ -d "$R/build/skills" ] || fail "build/ missing; run scripts/build.py before this test"
FR="$T/full-repo"; mkdir -p "$FR"; cp -a "$R/scripts" "$R/src" "$R/build" "$R/curation.json" "$FR/"
FB="$T/fake-bin"; mkdir -p "$FB"
# FAKE_CLAUDE_FAIL names plugin keys whose `claude plugin install` fails.
cat > "$FB/claude" <<'SH'
#!/usr/bin/env bash
echo "$*" >> "$FAKE_CLAUDE_LOG"
if [ "${1:-}" = plugin ] && [ "${2:-}" = install ]; then
  for k in ${FAKE_CLAUDE_FAIL:-}; do
    if [ "${3:-}" = "$k" ]; then echo "fake: $k failed to install" >&2; exit 1; fi
  done
fi
exit 0
SH
chmod +x "$FB/claude"
# The listing check is replaced by a stub that logs, into the same log as the fake claude,
# whether the config merge had already run and whether the install source was recorded yet.
# The real check-listing.py starts claude; the stub never does.
cat > "$FR/scripts/check-listing.py" <<'PY'
#!/usr/bin/env python3
import os, sys
home = os.environ["CLAUDE_HOME"]
md = os.path.join(home, "CLAUDE.md")
merged = os.path.exists(md) and "agent-skill-stack:start" in open(md).read()
src = os.path.exists(os.path.join(home, ".agent-skill-stack-source"))
open(os.environ["FAKE_CLAUDE_LOG"], "a").write(f"check-listing merged={int(merged)} source={int(src)}\n")
sys.exit(int(os.environ.get("FAKE_LISTING_RC", "0")))
PY
HF="$T/home-full"; mkdir -p "$HF/skills/verify-site" "$HF/plugins"
printf -- '---\nname: verify-site\n---\nthe owner copy\n' > "$HF/skills/verify-site/SKILL.md"
OLD="$T/old-stack"; mkdir -p "$OLD/build/skills/vercel-optimize"; echo '{}' > "$OLD/curation.json"
ln -s "$OLD/build/skills/vercel-optimize" "$HF/skills/vercel-optimize"
mkdir -p "$OLD/build/skills/dispatch-sandbox-agents/hooks"; : > "$OLD/build/skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py"
ln -s "$OLD/build/skills/dispatch-sandbox-agents" "$HF/skills/dispatch-sandbox-agents"
python3 - "$HF/settings.json" "$HF" <<'PY'
import json, shlex, sys
gate = "python3 " + shlex.quote(sys.argv[2] + "/skills/dispatch-sandbox-agents/hooks/sandbox_ce_gate.py")
json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": gate}]}]}},
          open(sys.argv[1], "w"))
PY
mkdir -p "$T/owner-skill"; ln -s "$T/owner-skill" "$HF/skills/owner-skill"
printf '{"plugins": {"fp-check@trailofbits-curated": [{}], "differential-review@trailofbits-curated": [{}], "keep-me@elsewhere": [{}]}}\n' \
  > "$HF/plugins/installed_plugins.json"
PATH="$FB:$PATH" FAKE_CLAUDE_LOG="$T/claude.log" CLAUDE_HOME="$HF" "$FR/scripts/install.sh" >"$T/full.out" 2>&1 \
  || { cat "$T/full.out"; fail "a full install with a fake claude exited non-zero"; }
[ "$(readlink "$HF/skills/verify-site")" = "$FR/build/skills/verify-site" ] || fail "verify-site is not linked to the build"
[ -z "$(find "$HF/skills" -mindepth 1 -maxdepth 1 ! -type l)" ] || fail "a real directory is left in skills/: $(find "$HF/skills" -mindepth 1 -maxdepth 1 ! -type l)"
compgen -G "$HF/skills-archive/verify-site.pre-stack.*/SKILL.md" >/dev/null || fail "the owner's verify-site was not moved to skills-archive/"
ok "linking over a real verify-site directory archives it outside skills/, so only the link loads"

[ ! -e "$HF/skills/vercel-optimize" ] && [ ! -L "$HF/skills/vercel-optimize" ] || fail "a link to a skill the build dropped survived"
[ -L "$HF/skills/owner-skill" ] || fail "the owner's own link was removed"
grep -q 'fp-check@trailofbits-curated uninstalled' "$T/full.out" || { cat "$T/full.out"; fail "a dropped curated plugin was not uninstalled"; }
! grep -q 'uninstall keep-me@elsewhere' "$T/claude.log" || fail "a plugin from another marketplace was uninstalled"
[ ! -L "$HF/skills/dispatch-sandbox-agents" ] || fail "the moved skill's link survived a full install"
[ "$(gate_cmds "$HF/settings.json")" = 0 ] || fail "a full install left the old gate hook"
retired_at=$(grep -n 'removed hooks.PreToolUse' "$T/full.out" | cut -d: -f1)
unlinked_at=$(grep -n 'removed dispatch-sandbox-agents (no longer in this stack)' "$T/full.out" | cut -d: -f1)
[ -n "$retired_at" ] && [ -n "$unlinked_at" ] && [ "$retired_at" -lt "$unlinked_at" ] \
  || { cat "$T/full.out"; fail "a full install did not retire the gate before it removed the link"; }
ok "a dropped skill's link and a dropped curated plugin are retired; the owner's link and plugins stay"

# ---------------------------------------------------------------- install runs the listing check last
grep -q 'skill listing: not measured (LISTING_CHECK=skip)' "$T/full.out" || { cat "$T/full.out"; fail "LISTING_CHECK=skip was not reported"; }
! grep -q '^check-listing' "$T/claude.log" || fail "LISTING_CHECK=skip still ran the listing check"
ok "LISTING_CHECK=skip skips the listing check and says so"

full() {   # full HOME [install.sh args]: a fresh log, the fake claude, and the listing check on
  rm -f "$T/claude.log"
  PATH="$FB:$PATH" FAKE_CLAUDE_LOG="$T/claude.log" LISTING_CHECK= CLAUDE_HOME="$1" "$FR/scripts/install.sh" "${@:2}" >"$T/full.out" 2>&1
}
HG="$T/home-guard"; mkdir -p "$HG"
full "$HG" || { cat "$T/full.out"; fail "a full install with the listing check on exited non-zero"; }
[ "$(tail -n 1 "$T/claude.log")" = "check-listing merged=1 source=0" ] \
  || { cat "$T/claude.log"; fail "the listing check did not run last, after the config merge and before the source record"; }
[ "$(cat "$HG/.agent-skill-stack-source")" = "$FR" ] || fail "a passing listing check did not let the install record its source"
HG2="$T/home-guard2"; mkdir -p "$HG2"
full "$HG2" --config-only || { cat "$T/full.out"; fail "--config-only with the listing check on exited non-zero"; }
[ "$(cat "$T/claude.log")" = "check-listing merged=1 source=0" ] || { cat "$T/claude.log"; fail "--config-only did not end with the listing check"; }
HG3="$T/home-guard3"; mkdir -p "$HG3"
set +e; FAKE_LISTING_RC=1 full "$HG3"; rc=$?; set -e
[ "$rc" = 1 ] || { cat "$T/full.out"; fail "a blocking listing check let the install exit $rc, want 1"; }
grep -q 'Fix what BLOCK names' "$T/full.out" || { cat "$T/full.out"; fail "a blocking listing check did not say what to do"; }
[ ! -e "$HG3/.agent-skill-stack-source" ] || fail "the install recorded its source although the listing check blocked"
ok "install.sh and --config-only run the listing check last, and a blocking check fails the install"

# ---------------------------------------------------------------- a plugin that fails to install
# One failed plugin must not stop the run: the rest of the plugins, the config merge, the
# listing check and the source record all still happen, and the run exits 1 at the end naming
# what failed and how to retry.
HP="$T/home-plugin-fail"; mkdir -p "$HP"
set +e
FAKE_CLAUDE_FAIL="compound-engineering@compound-engineering-plugin differential-review@trailofbits-curated" full "$HP"; rc=$?
set -e
[ "$rc" = 1 ] || { cat "$T/full.out"; fail "a failed plugin install exited $rc, want 1"; }
for k in compound-engineering@compound-engineering-plugin differential-review@trailofbits-curated; do
  grep -q "^   $k: install FAILED" "$T/full.out" || { cat "$T/full.out"; fail "the failure of $k was not reported where it happened"; }
  sed -n '/^FAILED: /,$p' "$T/full.out" | grep -q "^   $k\$" || { cat "$T/full.out"; fail "the closing summary does not name $k"; }
done
grep -q "^Retry them with: $FR/scripts/install.sh --from-dev " "$T/full.out" || { cat "$T/full.out"; fail "the summary does not give the retry command, with the --from-dev the run used"; }
! grep -q '^Done\.' "$T/full.out" || fail "a run with a failed plugin still said Done"
[ -L "$HP/skills/frontend-design" ] || fail "frontend-design is not linked from the build"
# After the first fork fails, the remaining changed forks are neither uninstalled nor reinstalled.
for k in supply-chain-risk-auditor@trailofbits-curated aws-core@aws-curated; do
  ! grep -q -E "^plugin (un)?install $k( |\$)" "$T/claude.log" || { cat "$T/claude.log"; fail "$k was touched after an earlier fork failed"; }
  grep -q "^   ${k%@*}: changed, but not reinstalled" "$T/full.out" || { cat "$T/full.out"; fail "$k was not reported as kept"; }
  sed -n '/^FAILED: /,$p' "$T/full.out" | grep -q "^   $k\$" || { cat "$T/full.out"; fail "the closing summary does not name $k for retry"; }
done
[ "$(tail -n 1 "$T/claude.log")" = "check-listing merged=1 source=0" ] || { cat "$T/claude.log"; fail "the listing check did not run after a failed plugin"; }
[ "$(cat "$HP/.agent-skill-stack-source")" = "$FR" ] || fail "the source was not recorded after a failed plugin"
python3 - "$HP/.agent-skill-stack-plugins.json" <<'PY' || fail "the install record kept the failed plugin, so the next run would skip it"
import json, sys
s = json.load(open(sys.argv[1]))
assert not {"differential-review", "supply-chain-risk-auditor", "aws-core"} & set(s), s
PY
full "$HP" || { cat "$T/full.out"; fail "the retry exited non-zero"; }
for p in differential-review supply-chain-risk-auditor aws-core; do
  grep -q "^   $p installed" "$T/full.out" || { cat "$T/full.out"; fail "the retry did not reinstall $p"; }
done
python3 -c 'import json,sys; assert "differential-review" in json.load(open(sys.argv[1]))' "$HP/.agent-skill-stack-plugins.json" \
  || fail "the retry did not record the reinstalled plugin"
grep -q '^Done\.' "$T/full.out" || fail "the retry did not finish with Done"
ok "a failed plugin install is reported, later forks are left alone, the run finishes and exits 1 naming them, and the retry installs them"

# ---------------------------------------------------------------- bootstrap.sh --dry-run
H4="$T/home4"; mkdir -p "$H4"; echo '{"theme":"light"}' > "$H4/settings.json"
before="$(find "$H4" -type f -exec sha256sum {} + | sort)"
set +e
CLAUDE_HOME="$H4" AGENT_SANDBOX_DIR="$T/no-sandbox" "$R/scripts/bootstrap.sh" --dry-run >"$T/dry.out" 2>&1
rc=$?
set -e
[ "$rc" = 0 ] || { tail -20 "$T/dry.out"; fail "--dry-run exited $rc"; }
for n in 1 2 3 4 5 6; do grep -q "^== phase $n:" "$T/dry.out" || fail "--dry-run did not print phase $n"; done
[ "$before" = "$(find "$H4" -type f -exec sha256sum {} + | sort)" ] || fail "--dry-run changed CLAUDE_HOME"
[ ! -e "$T/no-sandbox" ] || fail "--dry-run created the agent-sandbox directory"
grep -q "would run: git clone https://github.com/bishalu/agent-sandbox.git" "$T/dry.out" || fail "--dry-run did not show the clone"
grep -q "Logins only the owner can do" "$T/dry.out" || fail "--dry-run did not print the login checklist"
ok "--dry-run exits 0, prints every phase, changes nothing"

CLAUDE_HOME="$H4" AGENT_SANDBOX_DIR="$T/no-sandbox" "$R/scripts/bootstrap.sh" --dry-run --phase 3 >"$T/p3.out" 2>&1 || fail "--phase 3 exited non-zero"
grep -q '^== phase 3:' "$T/p3.out" || fail "--phase 3 did not run phase 3"
! grep -q '^== phase [124-6]:' "$T/p3.out" || fail "--phase 3 ran other phases"
ok "--phase selects phases"

set +e; "$R/scripts/bootstrap.sh" --bogus >/dev/null 2>&1; rc=$?; set -e
[ "$rc" = 2 ] || fail "unknown argument exited $rc, want 2"
ok "unknown argument exits 2"

# ---------------------------------------------------------------- install source guard
# install.sh makes its checkout live for every session, so a dirty checkout, or one that is not
# the recorded install source, is refused without --from-dev.
src_repo() { repo_copy "$1"; git -C "$1" init -q; git -C "$1" add -A;
  git -C "$1" -c user.name=t -c user.email=t@example.invalid commit -qm init; }
HS="$T/home-source"; mkdir -p "$HS"; SA="$T/src-a"; SB="$T/src-b"; src_repo "$SA"; src_repo "$SB"
gmerge() { INSTALL_FROM_DEV=0 CLAUDE_HOME="$1" "$2/scripts/install.sh" --config-only ${3:-} >"$T/guard.out" 2>&1; }
gmerge "$HS" "$SA" || { cat "$T/guard.out"; fail "first install from a clean checkout refused"; }
[ "$(cat "$HS/.agent-skill-stack-source")" = "$SA" ] || fail "first install did not record its source"
set +e; gmerge "$HS" "$SB"; rc=$?; set -e
[ "$rc" = 1 ] && grep -q "installs from $SA" "$T/guard.out" || fail "install from a second checkout was not refused"
echo dirty >> "$SA/src/claude-md-snippet.md"
set +e; gmerge "$HS" "$SA"; rc=$?; set -e
[ "$rc" = 1 ] && grep -q "uncommitted changes" "$T/guard.out" || fail "install from a dirty checkout was not refused"
gmerge "$HS" "$SB" --from-dev || { cat "$T/guard.out"; fail "--from-dev did not allow a deliberate switch"; }
[ "$(cat "$HS/.agent-skill-stack-source")" = "$SB" ] || fail "--from-dev did not make the checkout the source"
ok "install refuses a dirty or non-source checkout; --from-dev switches on purpose"

echo
echo "$PASSED passed"
