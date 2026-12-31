#!/usr/bin/env bash
# Link build/ into the global Claude Code config. Idempotent, and scripts/uninstall.sh undoes it.
set -euo pipefail
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
G="${CLAUDE_HOME:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}}"
# `claude plugin` follows CLAUDE_CONFIG_DIR, so without this an install into another folder would still
# change the plugins of ~/.claude. It stays unset for the default folder, because setting it changes
# where Claude Code looks for the login.
[ "$G" = "$HOME/.claude" ] || export CLAUDE_CONFIG_DIR="$G"

# --config-only rewrites the CLAUDE.md block and the managed settings and nothing else:
# no relinking, no plugin reinstall, so it is safe while a sandbox mounts the plugin caches.
# --with-tiers also merges src/settings-personal.json, and later runs remember it.
# This stack ships no hooks. The CE gate and the milestone skills moved to skills-rnd, which a
# project opts in to; --hooks is gone, and every run takes back what earlier releases wrote.
CONFIG_ONLY=0
FROM_DEV="${INSTALL_FROM_DEV:-0}"
TIERS=""
usage() { echo "usage: install.sh [--config-only] [--from-dev] [--with-tiers | --without-tiers]"; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --config-only) CONFIG_ONLY=1 ;;
    --from-dev) FROM_DEV=1 ;;
    --with-tiers|--without-tiers) TIERS="$1" ;;
    --hooks)
      echo "--hooks is gone: the CE gate moved to skills-rnd (scripts/project-settings.py apply dispatch-sandbox-agents, per project)."
      usage ;;
    *) usage ;;
  esac
  shift
done

# The checkout this runs from becomes live for every Claude Code session on the machine. So
# only a clean checkout that is already the install source may write: promote a commit by
# checking it out there. A first install records its source; --from-dev makes this checkout
# the source on purpose.
SOURCE_FILE="$G/.agent-skill-stack-source"
guard_source() {
  [ "$FROM_DEV" = 1 ] && return 0
  if git -C "$R" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
     && [ -n "$(git -C "$R" status --porcelain)" ]; then
    echo "refusing: $R has uncommitted changes, and installing makes this checkout live for every session."
    echo "   Commit them, check the commit out in the install checkout, and run install.sh there; or pass --from-dev."
    exit 1
  fi
  if [ -f "$SOURCE_FILE" ] && [ "$(cat "$SOURCE_FILE")" != "$R" ]; then
    local src; src="$(cat "$SOURCE_FILE")"
    echo "refusing: $G installs from $src, not $R."
    echo "   Promote instead: git -C $src checkout --detach <commit>, then run install.sh from $src."
    echo "   To make this checkout the install source on purpose, pass --from-dev."
    exit 1
  fi
}
record_source() { mkdir -p "$G"; printf '%s\n' "$R" > "$SOURCE_FILE"; }
guard_source

# Earlier releases registered the CE gate hook and wrote the milestone rules and auto-mode line
# globally (src/settings-retired.json). Those skills now live in skills-rnd, opted in per project.
# A hook whose script is gone makes Claude Code refuse every Bash call, so the full install takes
# them back before it removes a link, and --config-only (no link removed, maybe mid-run) only once
# the skills are gone. build.py also runs it before it deletes the install's build/.
retire_settings() {
  echo "== retired settings (milestone-supervisor, dispatch-sandbox-agents: now in skills-rnd)"
  python3 "$R/scripts/retire-settings.py" "$G" "$R/src/settings-retired.json" "$@"
}

merge_config() {
echo "== global routing invariant"
# The block is delimited, so a changed rule replaces the old one instead of stacking a second copy.
python3 - "$G/CLAUDE.md" "$R/src/claude-md-snippet.md" "$G/.agent-skill-stack-managed.json" <<'PY'
import json, os, pathlib, sys

target, source = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
block = source.read_text().strip()
record_path = pathlib.Path(sys.argv[3])
record = json.loads(record_path.read_text())
START, END = "<!-- agent-skill-stack:start -->", "<!-- agent-skill-stack:end -->"
HEADING = "## Engineering routing"
# How each rule of the first release began. It wrote its section without markers.
FIRST_RELEASE = ("- One lifecycle owner per phase.", "- Compound Engineering (`ce-*`) is the default owner",
                 "- Matt Pocock, Vercel, and Trail of Bits skills augment", "- For non-trivial engineering work, consult the",
                 "- Methodology, frontend, security, and infrastructure skills", "- A reference or knowledge skill firing")
lines = target.read_text().splitlines() if target.exists() else []

def section_end(start):
    """Where the bullet list under the heading at `start` ends."""
    i = start + 1
    while i < len(lines) and (lines[i].startswith("- ") or not lines[i].strip()):
        i += 1
    return i

what, yours = "appended to", []
if START in lines and END in lines[lines.index(START):]:
    a = lines.index(START); b = lines.index(END, a)
    # Sections an earlier release wrote and this one does not ship stay in the file, below the block.
    keep, old = False, lines[a + 1:b]
    if "block" in record:
        # Anything in the block that the last install did not write is the owner's.
        wrote = set(record["block"].splitlines())
        yours = [line for line in old if not line.strip() or line not in wrote]
        old = []
    for line in old:
        if line.startswith("## "):
            keep = line not in block.splitlines()
        if keep:
            yours.append(line)
    lines[a:b + 1] = [START]
    what = "updated"
else:
    for i, line in enumerate(lines):
        rules = [r for r in lines[i + 1:section_end(i)] if r.strip()]
        if line.strip() == HEADING and rules and all(r.startswith(FIRST_RELEASE) for r in rules):
            lines[i:section_end(i)] = [START, ""]
            what = "migrated"
            break
if START not in lines:
    while lines and not lines[-1].strip():
        lines.pop()
    lines += ([""] if lines else []) + [START]
at = lines.index(START)
tail = "\n".join(yours).strip("\n")
lines[at:at + 1] = block.splitlines() + (["", *tail.splitlines()] if tail else [])
record["block"] = block
record_tmp = record_path.with_name(record_path.name + ".tmp")
record_tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
os.replace(record_tmp, record_path)
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text("\n".join(lines).rstrip("\n") + "\n")
print("   " + what + " " + str(target))
if tail:
    print("   these lines in the block are not the stack's, so they are now below it:")
    for line in tail.splitlines():
        if line.strip():
            print("     " + line[:100])
PY

echo "== managed settings"
# Lists are unioned and the autoMode environment lines appended only when missing, so a rerun
# changes nothing and the owner's other keys and rules are never dropped. skillOverrides is
# managed (the skill listing tiers): every value written is recorded in
# $CLAUDE_HOME/.agent-skill-stack-managed.json, and a later run updates or removes a key only
# while its live value still equals that record. A key the owner changed is left and named.
# The write is a rename, because a running Claude Code session reads this file.
python3 - "$G/settings.json" "$R/src/settings-snippet.json" "$G" "$R/src/settings-personal.json" <<'PY'
import json, os, pathlib, sys, tempfile

target, source, home = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]), os.path.abspath(sys.argv[3])
raw = source.read_text().replace("{{CLAUDE_HOME_ABS}}", "/" + home).replace("{{CLAUDE_HOME}}", home)
snippet = json.loads(raw)
snippet.pop("_comment", None)
if json.loads((pathlib.Path(home) / ".agent-skill-stack-managed.json").read_text())["personalTiers"]:
    snippet["skillOverrides"].update(json.loads(pathlib.Path(sys.argv[4]).read_text())["skillOverrides"])
settings = json.loads(target.read_text()) if target.exists() and target.read_text().strip() else {}

added = 0
def union(dst, key, items):
    global added
    have = dst.setdefault(key, [])
    if not isinstance(have, list):
        sys.exit(f"   {target}: {key} is not a list; leaving the file untouched")
    for item in items:
        if item not in have:
            have.append(item)
            added += 1

state_path = pathlib.Path(home) / ".agent-skill-stack-managed.json"
state = json.loads(state_path.read_text()) if state_path.exists() else {}
managed = state.get("skillOverrides", {})
# Values earlier releases of this stack set before the record existed. A live value still equal
# to one of them was the stack's, not the owner's, so it is managed like a recorded one.
if state.pop("older", False):
    for key, was in {"code-review": "user-invocable-only"}.items():
        managed.setdefault(key, was)
recorded, kept = {}, []

for section, lists in snippet.items():
    dst = settings.setdefault(section, {})
    if not isinstance(dst, dict):
        sys.exit(f"   {target}: {section} is not an object; leaving the file untouched")
    for key, items in lists.items():
        if section == "skillOverrides":
            live = dst.get(key)
            if key not in dst or (key in managed and live == managed[key] and live != items):
                dst[key] = items
                added += 1
            elif live != items:
                kept.append(f"{key}: {live} (the stack sets {items})")
                continue
            elif key not in managed:
                continue   # the owner had already chosen the same value, so it stays theirs
            recorded[key] = items
        elif isinstance(items, str):
            if key not in dst:
                dst[key] = items
                added += 1
        else:
            union(dst, key, items)

# A tier the snippet no longer carries is removed, but only where it is still the value
# install.sh wrote.
overrides = settings.get("skillOverrides", {})
for key, was in managed.items():
    if key in recorded:
        continue
    if overrides.get(key) == was:
        del overrides[key]
        added += 1
    elif key in overrides:
        kept.append(f"{key}: {overrides[key]} (no longer set by the stack)")
for line in kept:
    print(f"   kept your skillOverrides value {line}")

state["skillOverrides"] = recorded
# Renamed into place like settings.json: a truncated record would stop every later merge.
state_tmp = state_path.with_name(state_path.name + ".tmp")
state_tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
os.replace(state_tmp, state_path)
target.parent.mkdir(parents=True, exist_ok=True)
fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".settings.", suffix=".json")
try:
    with os.fdopen(fd, "w") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if target.exists():
        os.chmod(tmp, target.stat().st_mode & 0o777)
    os.replace(tmp, target)
finally:
    # After the rename tmp is gone; after a failed write it is removed here.
    if os.path.exists(tmp):
        os.unlink(tmp)
print(f"   {added} entr{'y' if added == 1 else 'ies'} added to {target}")
PY
}

# Last step of every install that changes what the model sees: measure the real listing
# (scripts/check-listing.py). It runs after the plugins and the overrides, so it sees the
# Compound Engineering release just installed. LISTING_CHECK=skip is for offline runs and the
# merge tests, which must never start claude.
check_listing() {
  if [ "${LISTING_CHECK:-}" = skip ]; then
    echo "== skill listing: not measured (LISTING_CHECK=skip)"
    return 0
  fi
  echo "== skill listing"
  local strict=""
  [ "$(python3 "$R/scripts/install_record.py" tiers "$G")" = no ] || strict=--strict
  if ! CLAUDE_HOME="$G" python3 "$R/scripts/check-listing.py" ${strict:+"$strict"}; then
    echo "   The install itself finished. Fix what BLOCK names, then rerun install.sh --config-only."
    return 1
  fi
}

# Before anything is written: a copy of the files this edits, and the record uninstall.sh works from.
begin_record() { python3 "$R/scripts/install_record.py" begin "$G" "$R" ${TIERS:+"$TIERS"}; }

if [ "$CONFIG_ONLY" = 1 ]; then
  begin_record
  retire_settings --if-gone
  merge_config
  check_listing || exit 1
  record_source
  exit 0
fi

[ -f "$R/build/plugins.json" ] || { echo "build/ is missing or from an older version: run scripts/sync.sh first"; exit 1; }
begin_record
retire_settings

python3 "$R/scripts/install_record.py" links "$G" "$R"

echo "== plugins"
# One plugin that fails to (re)install must not stop the run: the config merge, the listing
# check and the source record still matter. Each failure is named, the run finishes, and it
# exits non-zero at the end with the plugins to retry.
FAILED_PLUGINS=""
plugin_failed() {
  echo "   $1: install FAILED; continuing, and retried by the next install.sh run"
  FAILED_PLUGINS="$FAILED_PLUGINS $1"
}
# Every marketplace is a folder in this checkout's build/, so an install gets the versions it was built from.
MARKETPLACES="$(python3 -c '
import json, sys
for m in dict.fromkeys((p["marketplace"], p["dir"]) for p in json.load(open(sys.argv[1]))): print("|".join(m))' "$R/build/plugins.json")"
for entry in $MARKETPLACES; do
  mkt=${entry%%|*}; dir="$R/build/${entry##*|}"
  python3 "$R/scripts/install_record.py" marketplace "$G" "$mkt"
  claude plugin marketplace add "$dir" >/dev/null 2>&1 || claude plugin marketplace update "$mkt" >/dev/null 2>&1 || true
done
# Claude Code caches a plugin by version. An edited fork keeps its upstream version, so
# neither install nor update re-copies it. Reinstall exactly the plugins whose fingerprint
# changed since the last install.
STATE="$G/.agent-skill-stack-plugins.json"
# A fork is uninstalled before its reinstall. Once one reinstall has failed, the CLI may be what
# is broken, so the remaining changed forks keep the version they have and are retried next run.
FORK_FAILED=0
PLUGINS="$(python3 -c '
import json, sys
for p in json.load(open(sys.argv[1])): print("|".join((p["plugin"], p["marketplace"], p["fingerprint"])))' "$R/build/plugins.json")"
for entry in $PLUGINS; do
  p=${entry%%|*}; rest=${entry#*|}; mkt=${rest%%|*}; now=${rest##*|}
  was="$(python3 -c '
import json, os, sys
print(json.load(open(sys.argv[1])).get(sys.argv[2], "") if os.path.exists(sys.argv[1]) else "")' "$STATE" "$p")"
  if [ "$now" = "$was" ] && claude plugin list 2>/dev/null | grep -q "$p@$mkt"; then
    echo "   $p unchanged"
  elif [ "$FORK_FAILED" = 1 ]; then
    echo "   $p: changed, but not reinstalled after an earlier failure; it keeps its current version"
    FAILED_PLUGINS="$FAILED_PLUGINS $p@$mkt"
  else
    python3 "$R/scripts/install_record.py" plugin "$G" "$p@$mkt"
    # The plain form is for a Claude Code without --keep-data.
    claude plugin uninstall "$p@$mkt" --keep-data >/dev/null 2>&1 || claude plugin uninstall "$p@$mkt" >/dev/null 2>&1 || true
    if claude plugin install "$p@$mkt" --scope user -y >/dev/null; then
      echo "   $p installed"
      if [ "$(python3 "$R/scripts/install_record.py" disabled "$G" "$p@$mkt")" = yes ]; then
        claude plugin disable "$p@$mkt" --scope user >/dev/null 2>&1 || true
        echo "   $p left switched off, as you had it"
      fi
    else
      plugin_failed "$p@$mkt"
      [ "$p" = compound-engineering ] || FORK_FAILED=1
    fi
  fi
done
# A plugin dropped from curation.json stays installed until something uninstalls it. Only the
# two curated marketplaces this repo builds are touched.
for gone in $(python3 - "$R/curation.json" "$G/plugins/installed_plugins.json" <<'PY'
import json, os, sys
c = json.load(open(sys.argv[1]))
want = {f"{p}@{c[k]['marketplaceName']}" for k in ("trailofbits", "aws") for p in c[k]["plugins"]}
mkts = {c[k]["marketplaceName"] for k in ("trailofbits", "aws")}
have = json.load(open(sys.argv[2])).get("plugins", {}) if os.path.exists(sys.argv[2]) else {}
for key in sorted(have):
    if key.rpartition("@")[2] in mkts and key not in want:
        print(key)
PY
); do
  claude plugin uninstall "$gone" >/dev/null 2>&1 && echo "   $gone uninstalled (dropped from curation.json)" \
    || echo "   $gone: uninstall failed; remove it with: claude plugin uninstall $gone"
done
# A plugin that failed is left out of the record, so the next run reinstalls it.
python3 - "$R" "$STATE" $FAILED_PLUGINS <<'PY'
import json, sys
root, state, failed = sys.argv[1], sys.argv[2], {k.partition("@")[0] for k in sys.argv[3:]}
a = {p["plugin"]: p["fingerprint"] for p in json.load(open(f"{root}/build/plugins.json"))}
json.dump({p: fp for p, fp in a.items() if p not in failed}, open(state, "w"), indent=2)
PY

merge_config
LISTING_OK=1
check_listing || LISTING_OK=0
if [ "$LISTING_OK" = 1 ]; then record_source; fi
echo
if [ -n "$FAILED_PLUGINS" ]; then
  echo "FAILED: the rest of the install finished, but these plugins did not install:"
  for k in $FAILED_PLUGINS; do echo "   $k"; done
  retry="$R/scripts/install.sh"; [ "$FROM_DEV" = 1 ] && retry="$retry --from-dev"
  echo "Retry them with: $retry   (a rerun installs each of them again)"
  exit 1
fi
[ "$LISTING_OK" = 1 ] || exit 1
echo "Done. Restart Claude Code to pick up the new plugins. To undo this install: $R/scripts/uninstall.sh"
