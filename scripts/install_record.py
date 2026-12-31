#!/usr/bin/env python3
"""Keep a record of what install.sh changes in a Claude config folder, so uninstall.sh can undo it.

  install_record.py begin HOME REPO [--with-tiers | --without-tiers]   back up, then start or upgrade the record
  install_record.py links HOME REPO                                    link the built skills
  install_record.py plugin HOME PLUGIN@MARKETPLACE                     note a plugin about to be installed
  install_record.py marketplace HOME NAME                              note a marketplace about to be added
  install_record.py tiers HOME                                         print "yes" if personal tiers are on
  install_record.py uninstall HOME REPO [--dry-run] [--include-unknown]

HOME is the Claude config folder, normally ~/.claude. The record is HOME/.agent-skill-stack-managed.json.
Each change is recorded before it is made, so an install that stops halfway can be undone too.

An install made before this record existed left no history of the plugins it added. Those are marked
unknown, and uninstall keeps and names them unless it gets --include-unknown.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import json_file

RECORD = ".agent-skill-stack-managed.json"
SOURCE = ".agent-skill-stack-source"
START, END = "<!-- agent-skill-stack:start -->", "<!-- agent-skill-stack:end -->"
OWN_MARKETPLACES = ("trailofbits-curated", "aws-curated")   # names only this stack's build uses
SHARED_PLUGINS = ("compound-engineering@compound-engineering-plugin", "frontend-design@claude-plugins-official")
SCHEMA = 2


def say(line: str) -> None:
    sys.stdout.write(line + "\n")


def read_object(path: Path) -> dict:
    """A JSON object, or {} when the file is absent. Anything else stops the run with the file untouched."""
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        return {}
    try:
        return json_file.read_object(path)
    except json_file.ShapeError as e:
        sys.exit(f"   {e}; leaving it untouched")


def write_object(path: Path, value: dict) -> None:
    """Renamed into place: a running Claude Code session reads settings.json, and half a record is no record."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if path.exists():
        tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)


def load(home: Path) -> dict:
    record = read_object(home / RECORD)
    if record.get("schema") != SCHEMA:
        sys.exit(f"   {home / RECORD} was not started; run install.sh")
    return record


def installed_plugins(home: Path) -> set[str]:
    plugins = read_object(home / "plugins" / "installed_plugins.json").get("plugins", {})
    return set(plugins) if isinstance(plugins, dict) else set()


def marketplaces(home: Path) -> dict:
    return read_object(home / "plugins" / "known_marketplaces.json")


# ---------------------------------------------------------------- install
def back_up(home: Path) -> str:
    """Copy the files install.sh edits, once, before the first edit. Settings can hold secrets: owner-only."""
    folder = home / "backups" / "agent-skill-stack" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder.mkdir(parents=True, mode=0o700)
    folder.chmod(0o700)
    for name in ("CLAUDE.md", "settings.json", RECORD):
        if (home / name).exists():
            shutil.copy2(home / name, folder / name)
            (folder / name).chmod(0o600)
    return str(folder)


def begin(home: Path, repo: Path, *, with_tiers: bool | None) -> None:
    home.mkdir(parents=True, exist_ok=True)
    record = read_object(home / RECORD)
    read_object(home / "settings.json")   # stop here if it cannot be parsed, before anything is written
    personal = read_object(repo / "src" / "settings-personal.json").get("skillOverrides", {})
    if record.get("schema") != SCHEMA:
        older = (home / RECORD).exists() or (home / SOURCE).exists()
        have = installed_plugins(home)
        own = [p for p in sorted(have) if p.rpartition("@")[2] in OWN_MARKETPLACES] if older else []
        record.update(
            schema=SCHEMA, backup=back_up(home), links={}, archived=[], plugins=own,
            marketplaces={m: None for m in OWN_MARKETPLACES if older and m in marketplaces(home)},
            unknown=[p for p in SHARED_PLUGINS if older and p in have],
            created=[] if older else [n for n in ("CLAUDE.md", "settings.json", "skills") if not (home / n).exists()],
            personalTiers=bool(set(personal) & set(record.get("skillOverrides", {}))),
        )
        say(f"== backed up your settings to {record['backup']}")
    if with_tiers is not None:
        record["personalTiers"] = with_tiers
    write_object(home / RECORD, record)


def stack_link(link: Path) -> bool:
    """Whether a link in skills/ points into a build of this stack, in this checkout or another."""
    to = Path(os.path.normpath(link.parent / link.readlink()))
    return to.parts[-3:] == ("build", "skills", link.name) and (to.parents[2] / "curation.json").is_file()


def set_aside(home: Path, record: dict, path: Path) -> None:
    """Move the user's own skill out of the way, noting how to put it back."""
    if path.is_symlink():
        record["archived"].append({"name": path.name, "link": str(path.readlink())})
        write_object(home / RECORD, record)
        path.unlink()
        say(f"   set aside your own link {path.name}; uninstall.sh puts it back")
        return
    # Out of skills/, not beside the link: a copy left there still has its SKILL.md and would
    # load as a second skill of the same name.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    to = home / "skills-archive" / f"{path.name}.pre-stack.{stamp}"
    record["archived"].append({"name": path.name, "path": str(to)})
    write_object(home / RECORD, record)
    to.parent.mkdir(exist_ok=True)
    path.rename(to)
    say(f"   moved your existing {path.name} to {to.parent}/")


def links(home: Path, repo: Path) -> None:
    record = load(home)
    skills = home / "skills"
    skills.mkdir(exist_ok=True)
    built = {d.name: d for d in sorted((repo / "build" / "skills").iterdir()) if d.is_dir()}
    if "frontend-design@claude-plugins-official" in installed_plugins(home) and "frontend-design" in built:
        del built["frontend-design"]
        say("   frontend-design: you have Anthropic's plugin, so the pinned copy is not linked")
    say(f"== linking skills into {skills}")
    for name, target in built.items():
        link = skills / name
        if link.is_symlink() and stack_link(link):
            link.unlink()
        elif link.is_symlink() or link.exists():
            set_aside(home, record, link)
        record["links"][name] = str(target)
        write_object(home / RECORD, record)
        link.symlink_to(target)
        say(f"   {name}")
    # A skill this build no longer ships leaves its link behind. Any link that does not point into a
    # build of this stack is the user's own.
    for link in sorted(skills.iterdir()):
        if link.is_symlink() and link.name not in built and stack_link(link):
            link.unlink()
            record["links"].pop(link.name, None)
            say(f"   removed {link.name} (no longer in this stack)")
    write_object(home / RECORD, record)


def note_plugin(home: Path, key: str) -> None:
    record = load(home)
    if key not in installed_plugins(home) and key not in record["plugins"]:
        record["plugins"].append(key)
        write_object(home / RECORD, record)


def note_marketplace(home: Path, name: str) -> None:
    record = load(home)
    if name not in record["marketplaces"]:
        known = marketplaces(home).get(name)
        record["marketplaces"][name] = known.get("source") if isinstance(known, dict) else None
        write_object(home / RECORD, record)


# ---------------------------------------------------------------- uninstall
class Undo:
    """Undo one install, or with dry=True only say what would be undone."""

    def __init__(self, home: Path, record: dict, *, dry: bool) -> None:
        self.home, self.record, self.dry = home, record, dry
        self.failed: list[str] = []

    def did(self, line: str) -> None:
        say(f"   {'would have ' if self.dry else ''}{line}")

    def claude_md(self) -> None:
        path = self.home / "CLAUDE.md"
        if not path.exists():
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        marks = [line.strip() for line in lines]
        if START not in marks or END not in marks:
            return
        first, last = marks.index(START), marks.index(END)
        before, after = "\n".join(lines[:first]).rstrip("\n"), "\n".join(lines[last + 1:]).strip("\n")
        text = "\n\n".join(part for part in (before, after) if part.strip())
        self.did(f"removed the routing block from {path}")
        if self.dry:
            return
        if text or "CLAUDE.md" not in self.record["created"]:
            path.write_text(text + "\n" if text else "", encoding="utf-8")
        else:
            path.unlink()

    def settings(self) -> None:
        path = self.home / "settings.json"
        settings = read_object(path)
        live, ours = settings.get("skillOverrides"), self.record.get("skillOverrides", {})
        if not isinstance(live, dict) or not ours:
            return
        mine = [k for k, value in ours.items() if live.get(k) == value]
        for key in sorted(set(ours) & set(live) - set(mine)):
            say(f"   kept skillOverrides {key}: {live[key]}, which you changed")
        self.did(f"removed {len(mine)} skillOverrides from {path}")
        if self.dry:
            return
        for key in mine:
            del live[key]
        if not live:
            del settings["skillOverrides"]
        if settings or "settings.json" not in self.record["created"]:
            write_object(path, settings)
        else:
            path.unlink()

    def skills(self) -> None:
        folder = self.home / "skills"
        removed = 0
        for name, target in self.record["links"].items():
            link = folder / name
            if link.is_symlink() and str(link.readlink()) == target:
                removed += 1
                if not self.dry:
                    link.unlink()
        self.did(f"removed {removed} skill links from {folder}")
        for item in self.record["archived"]:
            back = folder / item["name"]
            if not self.dry and (back.is_symlink() or back.exists()):
                say(f"   kept {back}, so your earlier copy stays at {item.get('path', item.get('link'))}")
                continue
            if "path" in item and not Path(item["path"]).exists():
                continue
            self.did(f"put back your own {item['name']}")
            if self.dry:
                continue
            if "link" in item:
                back.symlink_to(item["link"])
            else:
                Path(item["path"]).rename(back)
        for empty in (["skills"] if "skills" in self.record["created"] else []) + ["skills-archive"]:
            if not self.dry and (self.home / empty).is_dir() and not any((self.home / empty).iterdir()):
                (self.home / empty).rmdir()

    def claude(self, *args: str, done: str) -> bool:
        if self.dry:
            self.did(done)
            return True
        try:
            ok = subprocess.run(["claude", "plugin", *args], capture_output=True, check=False).returncode == 0
        except FileNotFoundError:
            ok = False
        if ok:
            self.did(done)
        else:
            self.failed.append(f"claude plugin {' '.join(args)}")
        return ok

    def plugins(self, *, include_unknown: bool) -> None:
        have = installed_plugins(self.home)
        for key in [*self.record["plugins"], *(self.record["unknown"] if include_unknown else [])]:
            if key in have:
                self.claude("uninstall", key, done=f"uninstalled {key}")
        if self.record["unknown"] and not include_unknown:
            say("   kept, because an older install left no record of who added them (--include-unknown removes them):")
            for key in self.record["unknown"]:
                say(f"     {key}")
        known = marketplaces(self.home)
        for name, was in self.record["marketplaces"].items():
            if name not in known:
                continue
            if was is None:
                self.claude("marketplace", "remove", name, done=f"removed the marketplace {name}")
                continue
            origin = next((was[k] for k in ("repo", "path", "url") if isinstance(was, dict) and k in was), None)
            if origin is None:
                say(f"   {name}: could not tell where it came from before; add it again with claude plugin marketplace add")
            else:
                self.claude("marketplace", "add", origin, done=f"pointed the marketplace {name} back at {origin}")


def uninstall(home: Path, repo: Path, *, dry: bool, include_unknown: bool) -> None:
    record = read_object(home / RECORD)
    if record.get("schema") != SCHEMA:
        sys.exit(f"{home} has no install record. If an older version of this stack installed it, run install.sh once "
                 "to start one, then uninstall.")
    say(f"== {'what would be removed' if dry else 'removing agent-skill-stack'} from {home}")
    undo = Undo(home, record, dry=dry)
    undo.claude_md()
    undo.settings()
    undo.skills()
    undo.plugins(include_unknown=include_unknown)
    say(f"   your settings from before the install: {record['backup']}")
    if dry:
        return
    (repo / ".install-state.json").unlink(missing_ok=True)
    (home / SOURCE).unlink(missing_ok=True)
    if undo.failed:
        # What is already undone must not be undone again by the retry.
        record.update(links={}, archived=[], skillOverrides={}, created=[])
        write_object(home / RECORD, record)
        say("\nFAILED: these commands did not work, so their plugins are still there. Rerun uninstall.sh to retry:")
        for command in undo.failed:
            say(f"   {command}")
        sys.exit(1)
    (home / RECORD).unlink()
    say("\nDone. Restart Claude Code.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    parsers = {}
    for name, extra in (("begin", "repo"), ("links", "repo"), ("plugin", "name"), ("marketplace", "name"),
                        ("tiers", None), ("uninstall", "repo")):
        parsers[name] = sub.add_parser(name)
        parsers[name].add_argument("home", type=Path)
        if extra:
            parsers[name].add_argument(extra)
    tiers = parsers["begin"].add_mutually_exclusive_group()
    tiers.add_argument("--with-tiers", dest="with_tiers", action="store_true", default=None)
    tiers.add_argument("--without-tiers", dest="with_tiers", action="store_false")
    parsers["uninstall"].add_argument("--dry-run", action="store_true")
    parsers["uninstall"].add_argument("--include-unknown", action="store_true")
    args = ap.parse_args()
    home = Path(os.path.abspath(args.home))
    if args.command == "begin":
        begin(home, Path(args.repo), with_tiers=args.with_tiers)
    elif args.command == "links":
        links(home, Path(args.repo))
    elif args.command == "plugin":
        note_plugin(home, args.name)
    elif args.command == "marketplace":
        note_marketplace(home, args.name)
    elif args.command == "tiers":
        say("yes" if load(home)["personalTiers"] else "no")
    else:
        uninstall(home, Path(args.repo), dry=args.dry_run, include_unknown=args.include_unknown)


if __name__ == "__main__":
    main()
