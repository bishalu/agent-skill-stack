#!/usr/bin/env python3
"""Take back the settings earlier releases wrote for milestone-supervisor and dispatch-sandbox-agents.

Usage: retire-settings.py CLAUDE_HOME RETIRED_JSON [--if-gone]

Those skills moved to rnd-skills, which a project opts in to. Earlier releases registered the CE
gate hook in CLAUDE_HOME/settings.json and wrote the driver rule, the .milestones/ edit rules, the
agent-sandbox launch verbs and an auto-mode line there (RETIRED_JSON lists every form a release
wrote). Only an entry still equal to what the stack wrote goes; a gate command the owner changed
is kept and named.

A hook whose script is gone makes Claude Code refuse every Bash call, so this runs before the
script can go: install.sh calls it before it removes a skill's link, and build.py before it
deletes build/ in the checkout the install runs from.

--if-gone (install.sh --config-only, which removes no link and may run while a milestone run
still uses the global skills): retire the gate hook only once its script is gone, and the
milestone rules only once CLAUDE_HOME/skills/milestone-supervisor no longer resolves. Whatever
is still in use is named as deferred, for the full install that removes the links.

Exit codes: 0 done (or nothing to do), 1 the settings file is unreadable or wrong-shaped (left
untouched), 2 bad usage.
"""
from __future__ import annotations

import json
import os
import pathlib
import shlex
import sys
import tempfile


def say(line: str) -> None:
    sys.stdout.write(line + "\n")


def expand(s: str, homes: set[str]) -> set[str]:
    # {{CLAUDE_HOME_ABS}} was "/" + the absolute home, for Edit/Write path rules (//abs/path).
    return {s.replace("{{CLAUDE_HOME_ABS}}", "/" + os.path.abspath(h)).replace("{{CLAUDE_HOME}}", h) for h in homes}


class Shape(ValueError):
    pass


class TopLevel:
    """The one check every JSON read here needs before it is used: a top-level object."""

    @staticmethod
    def parse(value: object, what: str) -> dict:
        if not isinstance(value, dict):
            raise Shape(f"{what}: the top level is not an object")
        return value


class Tally:
    def __init__(self) -> None:
        self.gone: list[str] = []
        self.kept: list[str] = []
        self.deferred: list[str] = []


def retire_hooks(settings: dict, retired: dict, homes: set[str], if_gone: bool, t: Tally) -> None:
    hooks = settings.get("hooks")
    for event, by_matcher in retired.get("hooks", {}).items():
        # matcher -> {command: script path}, each command as --hooks wrote it: interpreter + quoted path
        matchers = {m: {f"{exe} {shlex.quote(p)}": p for exe, paths in by_exe.items()
                        for x in paths for p in expand(x, homes)}
                    for m, by_exe in by_matcher.items()}
        have = hooks.get(event, []) if isinstance(hooks, dict) else []
        if not isinstance(have, list):
            continue
        for m in list(have):
            if not isinstance(m, dict) or not isinstance(m.get("hooks"), list):
                continue
            matcher = m.get("matcher")
            commands = matchers.get(matcher, {}) if isinstance(matcher, str) else {}
            keep = [h for h in m["hooks"] if keep_hook(h, commands, event, if_gone, t)]
            if len(keep) != len(m["hooks"]):
                m["hooks"] = keep
                if not keep:
                    have.remove(m)


def keep_hook(h: object, commands: dict, event: str, if_gone: bool, t: Tally) -> bool:
    cmd = str(h.get("command", "")) if isinstance(h, dict) else ""
    if cmd in commands and not (if_gone and os.path.exists(commands[cmd])):
        t.gone.append(f"hooks.{event} {cmd}")
        return False
    if cmd in commands:
        t.deferred.append(f"hooks.{event} {cmd} (its script is still there)")
    elif "sandbox_ce_gate.py" in cmd:
        t.kept.append(f"hooks.{event} {cmd} (not what the stack wrote; if its script is gone, "
                      "every Bash call is refused until you remove it)")
    return True


def retire_lists(settings: dict, retired: dict, homes: set[str], supervisor_live: bool, t: Tally) -> None:
    for section in ("permissions", "autoMode"):
        for key, items in retired.get(section, {}).items():
            body = settings.get(section)
            have = body.get(key) if isinstance(body, dict) else None
            if not isinstance(have, list):
                continue
            for item in sorted({e for x in items for e in expand(x, homes)}):
                if item not in have:
                    continue
                if supervisor_live:
                    t.deferred.append(f"{section}.{key} {item[:90]} (milestone-supervisor is still linked)")
                    continue
                while item in have:
                    have.remove(item)
                    t.gone.append(f"{section}.{key} {item[:90]}")


def write(target: pathlib.Path, settings: dict) -> None:
    target = target.resolve()   # a link into a dotfiles repo stays a link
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


def main(argv: list[str]) -> int:
    args = [a for a in argv if a != "--if-gone"]
    if_gone = len(args) != len(argv)
    if len(args) != 2:
        sys.stderr.write(__doc__.strip().splitlines()[2] + "\n")
        return 2
    given, source = args
    target = pathlib.Path(given, "settings.json")
    if not target.exists() or not target.read_text().strip():
        say("   nothing to retire")
        return 0
    try:
        settings = TopLevel.parse(json.loads(target.read_text()), str(target))
    except Shape as e:
        say(f"   {e}; leaving the file untouched")
        return 1
    except ValueError:
        say(f"   {target}: not valid JSON; leaving the file untouched")
        return 1
    # --hooks wrote $CLAUDE_HOME as given; the managed merge wrote it absolute. Either is the stack's.
    homes = {given, os.path.abspath(given)}
    retired = TopLevel.parse(json.loads(pathlib.Path(source).read_text()), source)
    supervisor_live = if_gone and os.path.exists(os.path.join(given, "skills", "milestone-supervisor"))
    t = Tally()
    retire_hooks(settings, retired, homes, if_gone, t)
    retire_lists(settings, retired, homes, supervisor_live, t)
    for line in t.gone:
        say(f"   removed {line}")
    for line in t.kept:
        say(f"   kept {line}")
    for line in t.deferred:
        say(f"   deferred {line}; the full install.sh, which removes the links, takes it back")
    if not t.gone and not t.deferred:
        say("   nothing to retire")
    if t.gone:
        write(target, settings)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
