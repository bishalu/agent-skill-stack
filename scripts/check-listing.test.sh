#!/usr/bin/env bash
# Tests for scripts/check-listing.py, and for run-eval.py's measure_listing, which runs it
# before a sweep. A fake `claude` on PATH posts a hand-written request body to the probe's
# capture endpoint and writes a hand-written debug file, so the real entry point runs end to
# end without a login, a network call or a token. Every body here is synthetic.
#
#   bash scripts/check-listing.test.sh
set -euo pipefail

R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/check-listing-test.XXXXXX")"
trap 'rm -rf "$T"' EXIT
PASSED=0
fail() { echo "FAIL: $*"; exit 1; }
ok() { PASSED=$((PASSED + 1)); echo "ok   $*"; }

mkdir -p "$T/bin" "$T/probe-tmp"
cat > "$T/bin/claude" <<'PY'
#!/usr/bin/env python3
import json, os, sys, urllib.request
args = sys.argv[1:]
if args == ["--version"]:
    print("9.9.9 (Claude Code)"); sys.exit(0)
pass1 = "--settings" in args
if os.environ.get("FAKE_CWD_LOG"):
    open(os.environ["FAKE_CWD_LOG"], "a").write(os.getcwd() + "\n")
body = open(os.environ["FAKE_BODY"], "rb").read()
req = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages", data=body, method="POST")
try:
    urllib.request.urlopen(req)
except Exception:
    pass   # the probe answers 400 by design
dbg = args[args.index("--debug-file") + 1]
if not pass1 and os.environ.get("FAKE_NO_DEBUG"):
    sys.exit(1)
with open(dbg, "w") as f:
    f.write("[DEBUG] loading\n")
    if not pass1 and os.environ.get("FAKE_OVER"):
        f.write("[WARN] " + os.environ["FAKE_OVER"] + "\n")
sys.exit(1)
PY
chmod +x "$T/bin/claude"
export PATH="$T/bin:$PATH" TMPDIR="$T/probe-tmp"

# body FILE ENTRY...  where ENTRY is "name:LEN" (a Listed entry of exactly LEN chars, built as
# "- name: xxx...") or "name" (a name-only entry, "- name").
body() { python3 - "$@" <<'PY'
import json, sys
out, specs = sys.argv[1], sys.argv[2:]
lines = []
for s in specs:
    if ":" in s and s.rsplit(":", 1)[1].isdigit():
        name, n = s.rsplit(":", 1)
        head = f"- {name}: "
        lines.append(head + "d" * (int(n) - len(head)))
    else:
        lines.append(f"- {s}")
text = ("SECRET-PREAMBLE-TEXT\n\nThe following skills are available for use with the Skill tool:\n\n"
        + "\n".join(lines) + "\n\nWhile auto mode is active: trailing text")
json.dump({"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}, open(out, "w"))
PY
}
H="$T/home"; mkdir -p "$H/skills"
check() { CLAUDE_HOME="$H" FAKE_BODY="$T/body.json" python3 "$R/scripts/check-listing.py" --json "$T/out.json" "$@" >"$T/out.txt" 2>&1; }
field() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$T/out.json" "$1"; }

# ---------------------------------------------------------------- parsing
body "$T/body.json" "claude-api:100" "loop" "simplify:50"
check || { cat "$T/out.txt"; fail "a small tiered listing did not pass"; }
[ "$(field entries)" = 3 ] || fail "3 entries parsed as $(field entries)"
[ "$(field listingChars)" = $((100 + 6 + 50 + 2)) ] || fail "total $(field listingChars), want 158"
[ "$(field claudeCodeVersion)" = 9.9.9 ] || fail "version not recorded"
grep -q 'check-listing: PASS' "$T/out.txt" || { cat "$T/out.txt"; fail "no PASS verdict"; }
ok "a 3-entry listing parses to 3 entries and its total; a name-only entry counts as '- name'"

python3 -c 'import json; json.dump({"messages": [{"role": "user", "content": "SECRET-PREAMBLE-TEXT no listing"}]}, open("'"$T"'/body.json", "w"))'
set +e; check; rc=$?; set -e
[ "$rc" = 2 ] || { cat "$T/out.txt"; fail "a body without the listing exited $rc, want 2"; }
grep -q '9.9.9' "$T/out.txt" || fail "the failure does not name the Claude Code version"
grep -q 'body sizes' "$T/out.txt" || fail "the failure does not give the body length"
! grep -q 'SECRET-PREAMBLE-TEXT' "$T/out.txt" || fail "the failure printed request body text"
ok "a body without the listing exits 2 with the version and body length, and no body text"

# ---------------------------------------------------------------- size thresholds
body "$T/body.json" "claude-api:12000" "simplify:11998"            # 12000 + 11998 + 1 = 23,999
check || { cat "$T/out.txt"; fail "23,999 chars did not pass"; }
grep -q 'check-listing: PASS' "$T/out.txt" || fail "23,999 chars is not PASS"
body "$T/body.json" "claude-api:12000" "simplify:12000"            # 24,001
check || { cat "$T/out.txt"; fail "24,001 chars blocked; it should only warn"; }
grep -q 'check-listing: WARN' "$T/out.txt" || { cat "$T/out.txt"; fail "24,001 chars is not WARN"; }
grep -q 'claude-api (bundled): tier it with skillOverrides' "$T/out.txt" || { cat "$T/out.txt"; fail "WARN does not name the largest entry and its lever"; }
body "$T/body.json" "claude-api:15000" "simplify:15000"            # 30,001
set +e; check; rc=$?; set -e
[ "$rc" = 1 ] || { cat "$T/out.txt"; fail "30,001 chars exited $rc, want 1"; }
grep -q 'over the 30,000 budget' "$T/out.txt" || fail "BLOCK does not say why"
ok "23,999 passes, 24,001 warns naming the largest entries, 30,001 blocks"

body "$T/body.json" "claude-api:100"
set +e; FAKE_OVER="Skill listing over budget: 9 skills, 31000 chars > 30000 budget — descriptions will be truncated." check; rc=$?; set -e
[ "$rc" = 1 ] || { cat "$T/out.txt"; fail "the CLI's over-budget warning exited $rc, want 1"; }
grep -q 'logged its over-budget warning' "$T/out.txt" || fail "the over-budget warning was not reported"
ok "the CLI's over-budget line blocks even when pass one is under target"

set +e; FAKE_NO_DEBUG=1 check; rc=$?; set -e
[ "$rc" = 2 ] || { cat "$T/out.txt"; fail "a second pass with no debug log exited $rc, want 2"; }
grep -q 'wrote no debug log' "$T/out.txt" || fail "the missing debug log was not reported"
ok "a second pass that writes no debug log exits 2: the over-budget line could not be checked"

# ---------------------------------------------------------------- tiers
body "$T/body.json" "frobnicate:80" "claude-api:80"
check || { cat "$T/out.txt"; fail "a bundled skill this stack has never seen blocked an ordinary install"; }
set +e; check --strict; rc=$?; set -e
[ "$rc" = 1 ] || { cat "$T/out.txt"; fail "an untiered bundled entry exited $rc, want 1"; }
grep -q 'untiered: frobnicate' "$T/out.txt" || fail "the untiered entry was not named"
! grep -q 'untiered: claude-api' "$T/out.txt" || fail "claude-api, set \"on\" in the personal tiers, was called untiered"
ok "a bundled entry with no tier blocks only under --strict; one set \"on\" passes"

# A stack skill: linked from an agent-skill-stack checkout's build/skills.
S="$T/stack"; mkdir -p "$S/build/skills/tdd"; echo '{}' > "$S/curation.json"
ln -s "$S/build/skills/tdd" "$H/skills/tdd"
body "$T/body.json" "tdd:408"                                       # "- tdd: " + 401 chars
set +e; check; rc=$?; set -e
[ "$rc" = 1 ] || { cat "$T/out.txt"; fail "a 401-char stack description exited $rc, want 1"; }
grep -q 'tdd: description is 401 chars' "$T/out.txt" || { cat "$T/out.txt"; fail "the long description was not named"; }
body "$T/body.json" "tdd:407"
check || { cat "$T/out.txt"; fail "a 400-char stack description did not pass"; }
ok "a Listed stack description of 401 chars blocks naming the skill; 400 passes"

# ---------------------------------------------------------------- privacy
mkdir -p "$H/skills/zz-private-thing"; printf -- '---\nname: zz-private-thing\n---\n' > "$H/skills/zz-private-thing/SKILL.md"
body "$T/body.json" "zz-private-thing:300" "claude-api:100"
check || { cat "$T/out.txt"; fail "a listing with one personal skill did not pass"; }
! grep -q 'zz-private-thing' "$T/out.json" || fail "a personal skill's name reached the JSON"
! grep -q 'zz-private-thing' "$T/out.txt" || fail "a personal skill's name reached the console"
python3 - "$T/out.json" "$H/skills" <<'PY' || fail "the JSON names a directory under CLAUDE_HOME/skills that the stack does not manage"
import json, os, sys
out = json.load(open(sys.argv[1]))
names = {e["name"] for e in out["managedEntries"]}
personal = {d for d in os.listdir(sys.argv[2]) if not os.path.islink(os.path.join(sys.argv[2], d))}
assert not names & personal, names & personal
assert out["bySource"]["unmanaged"] == {"entries": 1, "chars": 300}, out["bySource"]
PY
! grep -q "$H" "$T/out.json" || fail "the JSON records a path"
ok "a personal skill is counted as unmanaged and never named in the JSON or on the console"

# Skills and commands Claude Code reads from places other than CLAUDE_HOME/skills: a project
# command, a skill in a parent of the project, and a skill in a CLAUDE_CONFIG_DIR that differs
# from CLAUDE_HOME. None may be taken for bundled and named.
P="$T/proj"; mkdir -p "$P/.claude/commands" "$P/.claude/skills/zz-parent-skill" "$P/sub" "$T/cfg/skills/zz-config-skill"
echo 'a project command' > "$P/.claude/commands/zz-project-cmd.md"
body "$T/body.json" "zz-project-cmd:200" "zz-parent-skill:200" "zz-config-skill:200" "claude-api:100"
CLAUDE_CONFIG_DIR="$T/cfg" check --cwd "$P/sub" || { cat "$T/out.txt"; fail "a listing with project, parent and config-dir entries did not pass"; }
for n in zz-project-cmd zz-parent-skill zz-config-skill; do
  ! grep -q "$n" "$T/out.txt" "$T/out.json" || { cat "$T/out.txt"; fail "$n was named"; }
done
python3 -c 'import json,sys; b=json.load(open(sys.argv[1]))["bySource"]; assert b["unmanaged"]["entries"] == 3, b' "$T/out.json" \
  || fail "project, parent and config-dir entries are not all counted as unmanaged"
ok "a project command, a parent-directory skill and a CLAUDE_CONFIG_DIR skill are unmanaged and never named"

# A Trail of Bits fork skill: its description is set in curation.json, so the 400 cap holds.
mkdir -p "$H/plugins"; echo '{"plugins": {"differential-review@trailofbits-curated": [{}]}}' > "$H/plugins/installed_plugins.json"
body "$T/body.json" "differential-review:differential-review:444"   # "- differential-review:differential-review: " + 401
set +e; check; rc=$?; set -e
[ "$rc" = 1 ] || { cat "$T/out.txt"; fail "a 401-char fork description exited $rc, want 1"; }
grep -q 'differential-review:differential-review: description is 401 chars' "$T/out.txt" || { cat "$T/out.txt"; fail "the long fork description was not named"; }
rm "$H/plugins/installed_plugins.json"
ok "a Listed fork description over 400 chars blocks"

# ---------------------------------------------------------------- the code-review stub
# These rules read the repo's own src/, so they run against a copy of the script beside a copy
# of src/ and curation.json, and each case breaks one thing in the copy.
C="$T/root"; mkdir -p "$C/scripts"; cp "$R/scripts/check-listing.py" "$R/scripts/skill_frontmatter.py" "$R/scripts/json_file.py" "$C/scripts/"; cp -a "$R/src" "$R/curation.json" "$C/"
ccheck() { CLAUDE_HOME="$H" FAKE_BODY="$T/body.json" python3 "$C/scripts/check-listing.py" --json "$T/out.json" >"$T/out.txt" 2>&1; }
body "$T/body.json" "claude-api:100"
ccheck || { cat "$T/out.txt"; fail "the unbroken copy did not pass"; }
blocks_with() {   # blocks_with WHAT PATTERN: the copy now exits 1 and names PATTERN
  set +e; ccheck; local rc=$?; set -e
  [ "$rc" = 1 ] || { cat "$T/out.txt"; fail "$1 exited $rc, want 1"; }
  grep -q "$2" "$T/out.txt" || { cat "$T/out.txt"; fail "$1 did not report: $2"; }
}
python3 - "$C/src/code-review/SKILL.md" <<'PY'
import sys
start, fields, body = open(sys.argv[1]).read().split("---\n", 2)
open(sys.argv[1], "w").write(f"{start}---\n{fields}disable-model-invocation: true\n---\n{body}")
PY
blocks_with "code-review with disable-model-invocation" 'code-review is not model-invocable'
cp "$R/src/code-review/SKILL.md" "$C/src/code-review/SKILL.md"
python3 - "$C/src/settings-snippet.json" <<'PY'
import json, sys
s = json.load(open(sys.argv[1])); s["skillOverrides"]["code-review"] = "on"; json.dump(s, open(sys.argv[1], "w"))
PY
blocks_with "code-review tiered on" 'code-review must be name-only'
cp "$R/src/settings-snippet.json" "$C/src/settings-snippet.json"
sed 's/compound-engineering:ce-code-review/somewhere-else/g' "$R/src/code-review/SKILL.md" > "$C/src/code-review/SKILL.md"
blocks_with "a stub that no longer forwards" 'must forward to compound-engineering:ce-code-review'
cp "$R/src/code-review/SKILL.md" "$C/src/code-review/SKILL.md"
mkdir -p "$H/skills/code-review"
blocks_with "an installed code-review missing from the listing" 'code-review is installed but absent from the listing'
rmdir "$H/skills/code-review"
ok "code-review hidden from the model, not name-only, missing from the listing, or a stub that stops forwarding: each blocks"

# ---------------------------------------------------------------- the eval's listing gate
# run-eval.py's measure_listing runs this script from a copy of the eval fixture outside this
# repo, as the sessions will run, before any session starts, and refuses the sweep unless the
# check passes.
measure() { CLAUDE_HOME="$H" FAKE_BODY="$T/body.json" FAKE_CWD_LOG="$T/cwd.log" \
  python3 - "$R/eval/run-eval.py" "$T/measured.json" >"$T/measure.txt" 2>&1 <<'PY'
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("run_eval", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
json.dump(mod.measure_listing(), open(sys.argv[2], "w"))
PY
}
rm -f "$T/cwd.log" "$T/measured.json"
body "$T/body.json" "claude-api:100" "simplify:50"
measure || { cat "$T/measure.txt"; fail "measure_listing refused a passing listing"; }
python3 - "$T/measured.json" <<'PY' || { cat "$T/measure.txt"; fail "measure_listing did not return the check's JSON"; }
import json, sys
m = json.load(open(sys.argv[1]))
assert (m["verdict"], m["listingChars"], m["entries"], m["claudeCodeVersion"]) == ("pass", 151, 2, "9.9.9"), m
PY
case "$(sort -u "$T/cwd.log")" in
  "$R"/*) fail "the listing was measured inside this repo: $(sort -u "$T/cwd.log")" ;;
  */app) ;;
  *) fail "the listing was not measured from a copy of the eval fixture: $(sort -u "$T/cwd.log")" ;;
esac
ok "measure_listing returns the check's sizes and verdict, measured outside this repo"

for case in "over budget|claude-api:15000 simplify:15000" "untiered|frobnicate:80"; do
  rm -f "$T/measured.json"
  body "$T/body.json" ${case#*|}
  set +e; measure; rc=$?; set -e
  [ "$rc" = 1 ] || { cat "$T/measure.txt"; fail "measure_listing on a listing ${case%%|*} exited $rc, want 1"; }
  grep -q 'refusing to run the eval' "$T/measure.txt" || { cat "$T/measure.txt"; fail "measure_listing did not refuse a listing ${case%%|*}"; }
  [ ! -e "$T/measured.json" ] || fail "measure_listing returned a measurement for a listing ${case%%|*}"
done
python3 -c 'import json; json.dump({"messages": [{"role": "user", "content": "no listing"}]}, open("'"$T"'/body.json", "w"))'
set +e; measure; rc=$?; set -e
[ "$rc" = 1 ] && grep -q 'refusing to run the eval' "$T/measure.txt" || { cat "$T/measure.txt"; fail "measure_listing did not refuse when the probe itself failed"; }
ok "measure_listing refuses the sweep when the check blocks or the probe fails"

[ -z "$(ls -A "$T/probe-tmp")" ] || fail "the probe left its temp directory behind: $(ls -A "$T/probe-tmp")"
ok "the probe's temp directory is gone after every run"

echo
echo "$PASSED passed"
