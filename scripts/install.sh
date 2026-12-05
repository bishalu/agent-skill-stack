#!/usr/bin/env bash
# Link build/ into the global Claude Code config. Idempotent.
set -euo pipefail
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
G="${CLAUDE_HOME:-$HOME/.claude}"

# --config-only rewrites the CLAUDE.md block and the managed settings and nothing else:
# no relinking, no plugin reinstall, so it is safe while a sandbox mounts the plugin caches.
# This stack ships no hooks. The CE gate and the milestone skills moved to skills-rnd, which a
# project opts in to; --hooks is gone, and every run takes back what earlier releases wrote.
CONFIG_ONLY=0
FROM_DEV="${INSTALL_FROM_DEV:-0}"
usage() { echo "usage: install.sh [--config-only] [--from-dev]"; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --config-only) CONFIG_ONLY=1 ;;
    --from-dev) FROM_DEV=1 ;;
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
# Taken back before any link is removed: a hook whose script is gone makes Claude Code refuse
# every Bash call. Only entries still equal to what the stack wrote go; the rest are named.
retire_settings() {
echo "== retired settings (milestone-supervisor, dispatch-sandbox-agents: now in skills-rnd)"
python3 - "$G/settings.json" "$R/src/settings-retired.json" "$G" <<'PY'
import json, os, pathlib, shlex, sys, tempfile

target, source, given = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
if not target.exists() or not target.read_text().strip():
    print("   nothing to retire")
    sys.exit(0)
raw = target.read_text()
try:
    settings = json.loads(raw)
except ValueError:
    sys.exit(f"   {target}: not valid JSON; leaving the file untouched")
if not isinstance(settings, dict):
    sys.exit(f"   {target}: the top level is not an object; leaving the file untouched")
# --hooks wrote $G as given; the managed merge writes it absolute. Either spelling is the stack's.
homes = {given, os.path.abspath(given)}
expand = lambda s: [s.replace("{{CLAUDE_HOME}}", h) for h in homes]
retired = json.loads(source.read_text())
gone, kept = [], []

for event, by_matcher in retired.get("hooks", {}).items():
    matchers = {m: {f"{exe} {shlex.quote(p)}" for exe, paths in by_exe.items() for x in paths for p in expand(x)}
                for m, by_exe in by_matcher.items()}
    have = settings.get("hooks", {}).get(event, []) if isinstance(settings.get("hooks"), dict) else []
    if not isinstance(have, list):
        continue
    for m in list(have):
        if not isinstance(m, dict) or not isinstance(m.get("hooks"), list):
            continue
        commands = matchers.get(m.get("matcher"), [])
        keep = []
        for h in m["hooks"]:
            cmd = str(h.get("command", "")) if isinstance(h, dict) else ""
            if cmd in commands:
                gone.append(f"hooks.{event} {cmd}")
            else:
                if "sandbox_ce_gate.py" in cmd:
                    kept.append(f"hooks.{event} {cmd} (not what the stack wrote; if its script is gone, "
                                "every Bash call is refused until you remove it)")
                keep.append(h)
        if len(keep) != len(m["hooks"]):
            m["hooks"] = keep
            if not keep:
                have.remove(m)

for section in ("permissions", "autoMode"):
    for key, items in retired.get(section, {}).items():
        have = settings.get(section, {}).get(key) if isinstance(settings.get(section), dict) else None
        if not isinstance(have, list):
            continue
        for item in {e for x in items for e in expand(x)}:
            while item in have:
                have.remove(item)
                gone.append(f"{section}.{key} {item[:90]}")

for line in gone:
    print(f"   removed {line}")
for line in kept:
    print(f"   kept {line}")
if not gone:
    print("   nothing to retire")
    sys.exit(0)
fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".settings.", suffix=".json")
try:
    with os.fdopen(fd, "w") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, target.stat().st_mode & 0o777)
    os.replace(tmp, target)
finally:
    if os.path.exists(tmp):
        os.unlink(tmp)
PY
}

merge_config() {
echo "== global routing invariant"
# The block is delimited, so a changed rule replaces the old one instead of stacking
# a second copy underneath it.
python3 - "$G/CLAUDE.md" "$R/src/claude-md-snippet.md" <<'PY'
import pathlib, sys

target, source = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
block = source.read_text().strip()
START, END = "<!-- agent-skill-stack:start -->", "<!-- agent-skill-stack:end -->"
lines = target.read_text().splitlines() if target.exists() else []

# Drop any previous copy: the delimited block, or an undelimited legacy section left
# by an older installer. Line processing rather than a regex, so no escaping traps.
out, skipping, what = [], None, "appended"
for line in lines:
    if skipping == "delimited":
        if line.strip() == END:
            skipping = None
        continue
    if skipping == "legacy":
        if line.startswith("- ") or not line.strip():
            continue
        skipping = None
    if line.strip() == START:
        skipping, what = "delimited", "updated"
        continue
    if line.strip() == "## Engineering routing":
        skipping, what = "legacy", "migrated"
        continue
    out.append(line)

text = "\n".join(out).rstrip("\n")
text = (text + "\n\n" if text.strip() else "") + block + "\n"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(text)
print("   " + what + " " + str(target))
PY

echo "== managed settings"
# Lists are unioned and the autoMode environment lines appended only when missing, so a rerun
# changes nothing and the owner's other keys and rules are never dropped. skillOverrides is
# managed (the skill listing tiers): every value written is recorded in
# $CLAUDE_HOME/.agent-skill-stack-managed.json, and a later run updates or removes a key only
# while its live value still equals that record. A key the owner changed is left and named.
# The write is a rename, because a running Claude Code session reads this file.
python3 - "$G/settings.json" "$R/src/settings-snippet.json" "$G" <<'PY'
import json, os, pathlib, sys, tempfile

target, source, home = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), os.path.abspath(sys.argv[3])
raw = source.read_text().replace("{{CLAUDE_HOME_ABS}}", "/" + home).replace("{{CLAUDE_HOME}}", home)
snippet = json.loads(raw)
snippet.pop("_comment", None)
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
state["skillOverrides"] = recorded
# Renamed into place like settings.json: a truncated record would stop every later merge.
state_tmp = state_path.with_name(state_path.name + ".tmp")
state_tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
os.replace(state_tmp, state_path)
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
  if ! python3 "$R/scripts/check-listing.py"; then
    echo "   The install itself finished. Fix what BLOCK names, then rerun install.sh --config-only."
    return 1
  fi
}

retire_settings
if [ "$CONFIG_ONLY" = 1 ]; then
  merge_config
  check_listing || exit 1
  record_source
  exit 0
fi

[ -d "$R/build" ] || { echo "build/ missing — run scripts/build.py first"; exit 1; }

mkdir -p "$G/skills"
echo "== linking standalone skills into $G/skills"
for d in "$R"/build/skills/*/; do
  n="$(basename "$d")"
  t="$G/skills/$n"
  if [ -L "$t" ]; then rm "$t"
  elif [ -e "$t" ]; then
    # Out of skills/, not beside the link: a moved-aside copy left there still has its
    # SKILL.md and would load as a second skill of the same name.
    mkdir -p "$G/skills-archive"
    mv "$t" "$G/skills-archive/$n.pre-stack.$(date +%Y%m%d%H%M%S)"
    echo "   moved your existing $n to $G/skills-archive/"
  fi
  ln -s "${d%/}" "$t"
  echo "   $n"
done
# A skill dropped from curation.json leaves its link behind, pointing into a build/ that no
# longer has it. Remove only links that point at an agent-skill-stack build (a checkout with a
# curation.json) and whose skill this build does not ship; any other link is the owner's.
for t in "$G"/skills/*; do
  [ -L "$t" ] || continue
  n="$(basename "$t")"; to="$(readlink "$t")"
  case "$to" in */build/skills/"$n") ;; *) continue ;; esac
  [ -f "${to%/build/skills/*}/curation.json" ] || continue
  [ -d "$R/build/skills/$n" ] && continue
  rm "$t"
  echo "   removed $n (no longer in this stack)"
done

echo "== plugins"
# One plugin that fails to (re)install must not stop the run: the config merge, the listing
# check and the source record still matter. Each failure is named, the run finishes, and it
# exits non-zero at the end with the plugins to retry.
FAILED_PLUGINS=""
plugin_failed() {
  echo "   $1: install FAILED; continuing, and retried by the next install.sh run"
  FAILED_PLUGINS="$FAILED_PLUGINS $1"
}
claude plugin marketplace add EveryInc/compound-engineering-plugin >/dev/null 2>&1 || \
  claude plugin marketplace update compound-engineering-plugin >/dev/null 2>&1 || true
claude plugin install compound-engineering@compound-engineering-plugin --scope user -y \
  || plugin_failed compound-engineering@compound-engineering-plugin
# frontend-design, from Anthropic's official marketplace, installs natively and unmodified
# like Compound: one Listed skill that owns visual design direction.
claude plugin marketplace add anthropics/claude-plugins-official >/dev/null 2>&1 || \
  claude plugin marketplace update claude-plugins-official >/dev/null 2>&1 || true
claude plugin install frontend-design@claude-plugins-official --scope user -y \
  || plugin_failed frontend-design@claude-plugins-official

claude plugin marketplace add "$R/build/marketplace" >/dev/null 2>&1 || \
  claude plugin marketplace update trailofbits-curated >/dev/null 2>&1 || true
claude plugin marketplace add "$R/build/marketplace-aws" >/dev/null 2>&1 || \
  claude plugin marketplace update aws-curated >/dev/null 2>&1 || true
# Claude Code caches a plugin by version. An edited fork keeps its upstream version, so
# neither install nor update re-copies it. Reinstall exactly the plugins whose SKILL.md
# fingerprint changed since the last install.
STATE="$R/.install-state.json"
# A fork is uninstalled before its reinstall. Once one reinstall has failed, the CLI may be what
# is broken, so the remaining changed forks keep the version they have and are retried next run.
FORK_FAILED=0
for entry in $(python3 -c "
import json
c=json.load(open('$R/curation.json'))
for k in ('trailofbits','aws'):
    for p in c[k]['plugins']:
        print(f\"{p}|{c[k]['marketplaceName']}|{c[k]['buildDir']}\")"); do
  p=${entry%%|*}; rest=${entry#*|}; mkt=${rest%%|*}; bdir=${rest##*|}
  now=$(python3 -c "import json;print(json.load(open('$R/build/$bdir/fingerprints.json'))['$p'])")
  was=$(python3 -c "
import json,os
s='$STATE'
print(json.load(open(s)).get('$p','') if os.path.exists(s) else '')" )
  if [ "$now" = "$was" ] && claude plugin list 2>/dev/null | grep -q "$p@$mkt"; then
    echo "   $p unchanged"
  elif [ "$FORK_FAILED" = 1 ]; then
    echo "   $p: changed, but not reinstalled after an earlier failure; it keeps its current version"
    FAILED_PLUGINS="$FAILED_PLUGINS $p@$mkt"
  else
    claude plugin uninstall "$p@$mkt" >/dev/null 2>&1 || true
    if claude plugin install "$p@$mkt" --scope user -y >/dev/null; then
      echo "   $p installed"
    else
      plugin_failed "$p@$mkt"
      FORK_FAILED=1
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
a = json.load(open(f"{root}/build/marketplace/fingerprints.json"))
a.update(json.load(open(f"{root}/build/marketplace-aws/fingerprints.json")))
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
echo "Done. Restart Claude Code to pick up the new plugins."
