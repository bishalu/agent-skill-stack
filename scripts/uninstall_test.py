"""Install into a stranger's Claude config folder, uninstall, and compare. A fake `claude` keeps the plugin lists.

Run: uv run --with pytest pytest -q scripts/uninstall_test.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest
from json_file import read_object

REPO = Path(__file__).resolve().parent.parent
CE = "compound-engineering@compound-engineering-plugin"
FORK = "differential-review@trailofbits-curated"

# Adds and removes entries the way Claude Code does, in the folder CLAUDE_CONFIG_DIR names.
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
home = os.environ["CLAUDE_CONFIG_DIR"]
args = sys.argv[1:]
def edit(name, change):
    path = os.path.join(home, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = json.load(open(path)) if os.path.exists(path) else {}
    change(data)
    json.dump(data, open(path, "w"))
if args[:3] == ["plugin", "marketplace", "add"]:
    path = args[3]
    manifest = os.path.join(path, ".claude-plugin", "marketplace.json")
    local = os.path.isfile(manifest)
    name = json.load(open(manifest))["name"] if local else "compound-engineering-plugin"
    source = {"source": "directory", "path": path} if local else {"source": "github", "repo": path}
    edit("plugins/known_marketplaces.json", lambda d: d.update({name: {"source": source}}))
elif args[:3] == ["plugin", "marketplace", "remove"]:
    edit("plugins/known_marketplaces.json", lambda d: d.pop(args[3]))
elif args[:2] == ["plugin", "install"]:
    if args[2] in (os.environ.get("FAKE_FAIL", "") + " " + os.environ.get("FAKE_FAIL_INSTALL", "")).split():
        sys.exit(1)
    edit("plugins/installed_plugins.json", lambda d: d.setdefault("plugins", {}).update({args[2]: [{}]}))
    edit("settings.json", lambda d: d.setdefault("enabledPlugins", {}).update({args[2]: True}))
elif args[:2] == ["plugin", "disable"]:
    edit("settings.json", lambda d: d["enabledPlugins"].update({args[2]: False}))
elif args[:2] == ["plugin", "uninstall"]:
    if args[2] in os.environ.get("FAKE_FAIL", "").split():
        sys.exit(1)
    edit("plugins/installed_plugins.json", lambda d: d.setdefault("plugins", {}).pop(args[2], None))
    edit("settings.json", lambda d: d.setdefault("enabledPlugins", {}).pop(args[2], None))
elif args[:2] == ["plugin", "list"]:
    path = os.path.join(home, "plugins", "installed_plugins.json")
    print("\n".join(json.load(open(path))["plugins"]) if os.path.exists(path) else "")
'''


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def snapshot(home: Path) -> dict[str, object]:
    """What Claude Code would see: parsed settings, CLAUDE.md, each skill, the plugins and marketplaces."""
    out: dict[str, object] = {}
    for name in ("settings.json", "plugins/installed_plugins.json", "plugins/known_marketplaces.json"):
        value = read_object(home / name) if (home / name).exists() else {}
        out[name] = value.get("plugins", value)
    out["CLAUDE.md"] = (home / "CLAUDE.md").read_text(encoding="utf-8") if (home / "CLAUDE.md").exists() else None
    skills = sorted((home / "skills").iterdir()) if (home / "skills").is_dir() else []
    out["skills"] = {s.name: str(s.readlink()) if s.is_symlink() else (s / "SKILL.md").read_text(encoding="utf-8")
                     for s in skills}
    return out


class Machine(NamedTuple):
    root: Path
    home: Path
    env: dict[str, str]

    def run(self, script: str, *args: str, fail: str = "", fail_install: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(self.root / "scripts" / script), *args], capture_output=True, text=True,
                              check=False, env={**self.env, "FAKE_FAIL": fail, "FAKE_FAIL_INSTALL": fail_install})

    def install(self, *args: str) -> str:
        run = self.run("install.sh", *args)
        assert run.returncode == 0, run.stdout + run.stderr
        return run.stdout

    def uninstall(self, *args: str) -> str:
        run = self.run("uninstall.sh", *args)
        assert run.returncode == 0, run.stdout + run.stderr
        return run.stdout


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    root, home = tmp_path / "stack", tmp_path / "home" / ".claude"
    shutil.copytree(REPO / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO / "src", root / "src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(REPO / "curation.json", root)
    for skill in ("tdd", "grilling", "frontend-design"):
        (root / "build" / "skills" / skill).mkdir(parents=True)
        (root / "build" / "skills" / skill / "SKILL.md").write_text("ours\n", encoding="utf-8")
    plugins = []
    for key, folder in ((CE, "marketplace-ce"), (FORK, "marketplace")):
        plugin, _, market = key.partition("@")
        write_json(root / "build" / folder / ".claude-plugin" / "marketplace.json", {"name": market})
        plugins.append({"plugin": plugin, "marketplace": market, "dir": folder, "fingerprint": "1"})
    (root / "build" / "plugins.json").write_text(json.dumps(plugins), encoding="utf-8")
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    fake.write_text(FAKE_CLAUDE, encoding="utf-8")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "HOME": str(tmp_path / "elsewhere"),
           "CLAUDE_HOME": str(home), "LISTING_CHECK": "skip", "INSTALL_FROM_DEV": "1"}
    env.pop("CLAUDE_CONFIG_DIR", None)
    return Machine(root, home, env)


def lived_in(home: Path) -> None:
    """A folder someone already uses: their settings, notes, a skill of their own, and a link we also ship."""
    write_json(home / "settings.json", {"theme": "dark", "skillOverrides": {"doctor": "off"},
                                        "enabledPlugins": {"keep-me@elsewhere": True}})
    (home / "CLAUDE.md").write_text("# My notes\n\nkeep this\n", encoding="utf-8")
    (home / "skills" / "grilling").mkdir(parents=True)
    (home / "skills" / "grilling" / "SKILL.md").write_text("mine\n", encoding="utf-8")
    (home / "skills" / "tdd").symlink_to("../my-tdd")
    write_json(home / "plugins" / "installed_plugins.json", {"plugins": {"keep-me@elsewhere": [{}]}})
    write_json(home / "plugins" / "known_marketplaces.json", {"elsewhere": {"source": {"source": "github", "repo": "a/b"}}})


def test_a_lived_in_folder_comes_back_as_it_was(machine: Machine) -> None:
    lived_in(machine.home)
    before = snapshot(machine.home)
    machine.install()
    assert snapshot(machine.home) != before
    machine.uninstall()
    assert snapshot(machine.home) == before
    assert not list(machine.home.glob(".agent-skill-stack*"))


def test_an_empty_folder_is_left_without_our_files(machine: Machine) -> None:
    machine.install()
    machine.uninstall()
    assert sorted(p.name for p in machine.home.iterdir()) == ["backups", "plugins"]


def test_edits_made_after_the_install_survive(machine: Machine) -> None:
    lived_in(machine.home)
    machine.install()
    settings = read_object(machine.home / "settings.json")
    settings["theme"], settings["skillOverrides"]["grilling"] = "light", "on"
    write_json(machine.home / "settings.json", settings)
    with (machine.home / "CLAUDE.md").open("a", encoding="utf-8") as f:
        f.write("\nadded later\n")
    out = machine.uninstall()
    assert read_object(machine.home / "settings.json") == {
        "theme": "light", "enabledPlugins": {"keep-me@elsewhere": True}, "skillOverrides": {"doctor": "off", "grilling": "on"}}
    assert (machine.home / "CLAUDE.md").read_text(encoding="utf-8") == "# My notes\n\nkeep this\n\nadded later\n"
    assert "kept skillOverrides grilling: on, which you changed" in out


def test_a_plugin_you_already_had_stays_and_its_marketplace_goes_back(machine: Machine) -> None:
    github = {"source": {"source": "github", "repo": "EveryInc/compound-engineering-plugin"}}
    write_json(machine.home / "settings.json", {"enabledPlugins": {CE: False}})
    write_json(machine.home / "plugins" / "installed_plugins.json", {"plugins": {CE: [{}]}})
    write_json(machine.home / "plugins" / "known_marketplaces.json", {"compound-engineering-plugin": github})
    before = snapshot(machine.home)
    machine.install()
    machine.uninstall()
    assert snapshot(machine.home) == before


@pytest.mark.parametrize("installs", [1, 2])
def test_your_plugin_comes_back_when_a_reinstall_lost_it(machine: Machine, installs: int) -> None:
    write_json(machine.home / "settings.json", {"enabledPlugins": {CE: True}})
    write_json(machine.home / "plugins" / "installed_plugins.json", {"plugins": {CE: [{}]}})
    before = snapshot(machine.home)["plugins/installed_plugins.json"]
    for _ in range(installs):
        assert machine.run("install.sh", fail_install=CE).returncode == 1
    assert CE not in read_object(machine.home / "plugins" / "installed_plugins.json")["plugins"]
    assert f"reinstalled your own {CE}" in machine.uninstall()
    assert snapshot(machine.home)["plugins/installed_plugins.json"] == before


def test_a_plugin_you_switched_off_stays_off_through_an_update(machine: Machine) -> None:
    machine.install()
    settings = read_object(machine.home / "settings.json")
    settings["enabledPlugins"][FORK] = False
    write_json(machine.home / "settings.json", settings)
    plugins = machine.root / "build" / "plugins.json"
    plugins.write_text(plugins.read_text(encoding="utf-8").replace('"1"', '"2"'), encoding="utf-8")
    assert "differential-review left switched off" in machine.install()
    assert read_object(machine.home / "settings.json")["enabledPlugins"] == {CE: True, FORK: False}


def test_settings_you_had_already_chosen_stay_yours(machine: Machine) -> None:
    mine = {"code-review": "user-invocable-only", "init": "name-only"}
    write_json(machine.home / "settings.json", {"skillOverrides": mine})
    machine.install()
    assert read_object(machine.home / "settings.json")["skillOverrides"]["code-review"] == "user-invocable-only"
    machine.uninstall()
    assert read_object(machine.home / "settings.json") == {"skillOverrides": mine}


@pytest.mark.parametrize("installs", [1, 2])
def test_lines_you_add_inside_the_routing_block_are_kept(machine: Machine, installs: int) -> None:
    machine.install()
    path = machine.home / "CLAUDE.md"
    end = "<!-- agent-skill-stack:end -->"
    path.write_text(path.read_text(encoding="utf-8").replace(end, f"- my rule\n\n## Mine\n\ntext\n{end}"), encoding="utf-8")
    for _ in range(installs - 1):
        machine.install()
    machine.uninstall()
    assert path.read_text(encoding="utf-8") == "- my rule\n\n## Mine\n\ntext\n"


def test_a_linked_settings_file_stays_a_link(machine: Machine, tmp_path: Path) -> None:
    dotfiles = tmp_path / "dotfiles" / "settings.json"
    write_json(dotfiles, {"theme": "dark"})
    machine.home.mkdir(parents=True)
    (machine.home / "settings.json").symlink_to(dotfiles)
    machine.install()
    assert "skillOverrides" in read_object(dotfiles)
    machine.uninstall()
    assert (machine.home / "settings.json").is_symlink()
    assert read_object(dotfiles) == {"theme": "dark"}


def test_a_skill_an_older_install_moved_comes_back(machine: Machine) -> None:
    for stamp, text in (("20260801000000", "older"), ("20260901000000", "mine")):
        moved = machine.home / "skills-archive" / f"grilling.pre-stack.{stamp}"
        moved.mkdir(parents=True)
        (moved / "SKILL.md").write_text(text, encoding="utf-8")
    (machine.home / ".agent-skill-stack-source").write_text(str(machine.root), encoding="utf-8")
    machine.install()
    machine.uninstall()
    assert (machine.home / "skills" / "grilling" / "SKILL.md").read_text(encoding="utf-8") == "mine"
    assert [p.name for p in (machine.home / "skills-archive").iterdir()] == ["grilling.pre-stack.20260801000000"]


def test_a_checkout_that_moved_is_relinked_and_still_undone(machine: Machine) -> None:
    lived_in(machine.home)
    before = snapshot(machine.home)
    machine.install()
    moved = machine._replace(root=machine.root.rename(machine.root.with_name("it's moved")))
    moved.install()
    assert (machine.home / "skills" / "grilling").resolve() == moved.root / "build" / "skills" / "grilling"
    assert FORK in read_object(machine.home / "plugins" / "installed_plugins.json")["plugins"]
    moved.uninstall()
    assert snapshot(machine.home) == before


def test_an_install_that_failed_halfway_can_be_undone(machine: Machine) -> None:
    lived_in(machine.home)
    before = snapshot(machine.home)
    assert machine.run("install.sh", fail=FORK).returncode == 1
    machine.uninstall()
    assert snapshot(machine.home) == before


def test_a_failed_uninstall_says_so_and_can_be_retried(machine: Machine) -> None:
    lived_in(machine.home)
    before = snapshot(machine.home)
    machine.install()
    run = machine.run("uninstall.sh", fail=FORK)
    assert run.returncode == 1
    assert f"claude plugin uninstall {FORK}" in run.stdout
    machine.uninstall()
    assert snapshot(machine.home) == before


def test_the_dry_run_changes_nothing(machine: Machine) -> None:
    lived_in(machine.home)
    machine.install()
    before = snapshot(machine.home)
    assert "would have removed the routing block" in machine.uninstall("--dry-run")
    assert snapshot(machine.home) == before


def test_installing_twice_still_undoes_to_the_start(machine: Machine) -> None:
    lived_in(machine.home)
    before = snapshot(machine.home)
    machine.install()
    machine.install()
    machine.uninstall()
    assert snapshot(machine.home) == before


def test_the_backup_is_the_original_and_only_the_owner_can_read_it(machine: Machine) -> None:
    lived_in(machine.home)
    machine.install()
    backup = Path(read_object(machine.home / ".agent-skill-stack-managed.json")["backup"])
    assert read_object(backup / "settings.json")["theme"] == "dark"
    assert "agent-skill-stack" not in (backup / "CLAUDE.md").read_text(encoding="utf-8")
    assert (backup.stat().st_mode & 0o777, (backup / "settings.json").stat().st_mode & 0o777) == (0o700, 0o600)


def test_personal_tiers_are_opt_in_remembered_and_removable(machine: Machine) -> None:
    def tiers() -> dict:
        return dict(read_object(machine.home / "settings.json")["skillOverrides"])

    machine.install()
    assert "dataviz" not in tiers()
    machine.install("--with-tiers")
    machine.install()
    assert tiers()["dataviz"] == "name-only"
    machine.install("--without-tiers")
    assert "dataviz" not in tiers()


def test_an_older_install_keeps_its_tiers_and_its_unknown_plugins(machine: Machine) -> None:
    write_json(machine.home / "settings.json", {"skillOverrides": {"dataviz": "name-only"}})
    write_json(machine.home / ".agent-skill-stack-managed.json", {"skillOverrides": {"dataviz": "name-only"}})
    write_json(machine.home / "plugins" / "installed_plugins.json", {"plugins": {CE: [{}], FORK: [{}]}})
    machine.install()
    assert read_object(machine.home / "settings.json")["skillOverrides"]["dataviz"] == "name-only"
    out = machine.uninstall("--dry-run")
    assert CE in out.partition("no record of who added them")[2]
    machine.uninstall()
    assert snapshot(machine.home)["plugins/installed_plugins.json"] == {CE: [{}]}


def test_an_older_installs_ticket_runner_link_goes_and_other_links_stay(machine: Machine) -> None:
    skills = machine.home / "skills"
    skills.mkdir(parents=True)
    old = machine.root / "build" / "skills" / "host-ticket-runner"
    skills.joinpath("host-ticket-runner").symlink_to(old)
    skills.joinpath("mine").symlink_to("/somewhere/mine")
    machine.install()
    assert not skills.joinpath("host-ticket-runner").is_symlink()
    assert skills.joinpath("mine").is_symlink()


def test_anthropics_own_frontend_design_plugin_is_not_doubled(machine: Machine) -> None:
    write_json(machine.home / "plugins" / "installed_plugins.json",
               {"plugins": {"frontend-design@claude-plugins-official": [{}]}})
    assert "you have Anthropic's plugin" in machine.install()
    assert not (machine.home / "skills" / "frontend-design").exists()


def test_settings_that_do_not_parse_stop_the_install_before_it_writes(machine: Machine) -> None:
    machine.home.mkdir(parents=True)
    (machine.home / "settings.json").write_text("{ not json", encoding="utf-8")
    assert machine.run("install.sh").returncode == 1
    assert [p.name for p in machine.home.iterdir()] == ["settings.json"]
