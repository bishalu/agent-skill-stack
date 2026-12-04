#!/usr/bin/env bash
# Tests for scripts/check-listing.py. A fake `claude` on PATH posts a hand-written request body
# to the probe's capture endpoint and writes a hand-written debug file, so the real entry point
# runs end to end without a login, a network call or a token. Every body here is synthetic.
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
body = open(os.environ["FAKE_BODY"], "rb").read()
req = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages", data=body, method="POST")
try:
    urllib.request.urlopen(req)
except Exception:
    pass   # the probe answers 400 by design
dbg = args[args.index("--debug-file") + 1]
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
check() { CLAUDE_HOME="$H" FAKE_BODY="$T/body.json" python3 "$R/scripts/check-listing.py" --json "$T/out.json" >"$T/out.txt" 2>&1; }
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
grep -q 'claude-api (bundled): tier it in src/settings-snippet.json' "$T/out.txt" || { cat "$T/out.txt"; fail "WARN does not name the largest entry and its lever"; }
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

# ---------------------------------------------------------------- tiers
body "$T/body.json" "frobnicate:80" "claude-api:80"
set +e; check; rc=$?; set -e
[ "$rc" = 1 ] || { cat "$T/out.txt"; fail "an untiered bundled entry exited $rc, want 1"; }
grep -q 'untiered: frobnicate' "$T/out.txt" || fail "the untiered entry was not named"
! grep -q 'untiered: claude-api' "$T/out.txt" || fail "claude-api, set \"on\" in the snippet, was called untiered"
ok "a bundled entry with no snippet key blocks as untiered; one set \"on\" passes"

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

[ -z "$(ls -A "$T/probe-tmp")" ] || fail "the probe left its temp directory behind: $(ls -A "$T/probe-tmp")"
ok "the probe's temp directory is gone after every run"

echo
echo "$PASSED passed"
