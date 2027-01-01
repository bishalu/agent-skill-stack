"""Tests for sync.sh and build.py, run in a small copy of this repo whose upstreams are local git repos.

Run: uv run --with pytest pytest -q scripts/sync_test.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest
from json_file import read_list, read_object

HERE = Path(__file__).resolve().parent
SKILL = "---\nname: {name}\ndescription: {text}\n---\n\nBody of {name}.\n"


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", "-C", str(repo), *identity, *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def commit(repo: Path, files: dict[str, str]) -> str:
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    return git(repo, "rev-parse", "HEAD")


class Stack(NamedTuple):
    root: Path
    upstreams: dict[str, Path]
    pins: dict[str, str]
    bin: Path

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PATH": f"{self.bin}:/usr/bin:/bin", "CLAUDE_HOME": str(self.root.parent / "home")}
        return subprocess.run(["bash", str(self.root / "scripts" / "sync.sh"), *args], capture_output=True, text=True,
                              check=False, env=env)

    def pinned(self) -> dict[str, str]:
        return {key: s["pinnedSha"] for key, s in read_object(self.root / "sources.json")["sources"].items()}

    def built(self, path: str) -> str:
        return (self.root / "build" / path).read_text(encoding="utf-8")


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    """A repo with one source of each kind: a whole plugin, copied skills, and a trimmed plugin."""
    market = json.dumps({"name": "up", "plugins": [{"name": "cloud", "source": "./plugins/cloud"}]})
    contents = {
        "compound-engineering": {"LICENSE": "MIT\n", ".claude-plugin/plugin.json": '{"version": "1.0.0"}\n',
                                 "skills/ce-work/SKILL.md": SKILL.format(name="ce-work", text="v1")},
        "craft": {"LICENSE": "MIT, somebody\n", "skills/type/SKILL.md": SKILL.format(name="type", text="v1")},
        "aws": {"LICENSE": "Apache\n", ".claude-plugin/marketplace.json": market,
                "plugins/cloud/skills/storage/SKILL.md": SKILL.format(name="storage", text="v1"),
                "plugins/cloud/skills/unused/SKILL.md": SKILL.format(name="unused", text="v1")},
    }
    how = {"compound-engineering": "native-plugin", "craft": "vendored-skill", "aws": "forked-local-marketplace"}
    upstreams, pins, sources = {}, {}, {}
    for key, files in contents.items():
        repo = tmp_path / "remote" / key
        repo.mkdir(parents=True)
        git(repo, "init", "-q")
        upstreams[key], pins[key] = repo, commit(repo, files)
        name = "EveryInc/compound-engineering-plugin" if key == "compound-engineering" else f"up/{key}"
        sources[key] = {"repo": name, "url": repo.as_uri(), "license": "MIT", "authors": "somebody",
                        "install": how[key], "pinnedSha": pins[key]}
    plugin = {"class": "PASSIVE", "domain": "cloud", "includeSkills": ["storage"], "skills": {"storage": {
        "reason": "shorter", "frontmatter": {"description": "ours"}}}}
    curation = {
        "compound-engineering": {"marketplaceName": "ce-local", "buildDir": "marketplace-ce"},
        "craft": {"cloneDir": "up_craft", "skills": {"type": {
            "path": "skills/type", "class": "PASSIVE", "domain": "type", "reason": "Unmodified."}}},
        "aws": {"cloneDir": "up_aws", "marketplaceName": "aws-curated", "buildDir": "marketplace-aws",
                "note": "trimmed", "plugins": {"cloud": plugin}, "excluded": {}},
        **{key: {"excluded": {}, "note": ""} for key in ("mattpocock", "vercel", "trailofbits")},
    }
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    for name in ("sync.sh", "sync.py", "build.py", "render-docs.py", "skill_frontmatter.py", "json_file.py",
                 "retire-settings.py"):
        shutil.copy(HERE / name, root / "scripts" / name)
    write(root, {"sources.json": json.dumps({"$comment": "c", "sources": sources}, indent=2),
                 "curation.json": json.dumps(curation), ".gitignore": "upstream/\nbuild/\nbuild.tmp/\nbuild.old/\n"
                                                                     "__pycache__/\n",
                 "README.md": "<!-- BEGIN counts -->\n<!-- END counts -->\n", "src/settings-retired.json": "{}"})
    (tmp_path / "bin").mkdir()
    git(root, "init", "-q")
    return Stack(root, upstreams, pins, tmp_path / "bin")


def synced(stack: Stack) -> None:
    """The state of a checkout after its first sync, committed."""
    run = stack.run()
    assert run.returncode == 0, run.stdout + run.stderr
    commit(stack.root, {})


def test_a_sync_stays_on_the_pin_when_upstream_is_newer(stack: Stack) -> None:
    commit(stack.upstreams["craft"], {"skills/type/SKILL.md": SKILL.format(name="type", text="v2")})
    synced(stack)
    assert "v1" in stack.built("skills/type/SKILL.md")
    assert stack.pinned() == stack.pins


def test_a_second_sync_changes_no_tracked_file(stack: Stack) -> None:
    synced(stack)
    assert stack.run().returncode == 0
    assert git(stack.root, "status", "--porcelain") == ""


def test_the_readme_counts_what_was_built(stack: Stack) -> None:
    synced(stack)
    assert "That's 3 skills, 1 of them from" in (stack.root / "README.md").read_text(encoding="utf-8")


def test_an_update_moves_every_pin_to_what_it_built(stack: Stack) -> None:
    synced(stack)
    new = {key: commit(repo, {"NEWS": "2\n"}) for key, repo in stack.upstreams.items()}
    run = stack.run("--update")
    assert run.returncode == 0, run.stdout + run.stderr
    assert stack.pinned() == new


def test_an_update_of_one_source_leaves_the_others(stack: Stack) -> None:
    synced(stack)
    new = {key: commit(repo, {"NEWS": "2\n"}) for key, repo in stack.upstreams.items()}
    assert stack.run("--update", "craft").returncode == 0
    assert stack.pinned() == {**stack.pins, "craft": new["craft"]}


@pytest.mark.parametrize(("source", "old", "new"), [
    ("craft", "skills/type", "skills/typography"),
    ("aws", "plugins/cloud/skills/storage", "plugins/cloud/skills/object-storage"),
])
def test_an_update_that_meets_a_renamed_skill_changes_nothing(stack: Stack, source: str, old: str, new: str) -> None:
    synced(stack)
    git(stack.upstreams[source], "mv", old, new)
    commit(stack.upstreams[source], {})
    run = stack.run("--update")
    assert run.returncode == 1
    assert old in run.stderr
    assert "no longer exists upstream" in run.stderr
    assert "Traceback" not in run.stderr
    assert "v1" in stack.built("skills/type/SKILL.md")
    assert git(stack.root, "status", "--porcelain") == ""
    assert stack.run().returncode == 0   # the clones went back to the pins


SERVER = json.dumps({"mcpServers": {"cloud": {"command": "uvx", "args": ["cloud-proxy@latest"]}}})


@pytest.mark.parametrize(("path", "package"), [
    (".mcp.json", "cloud-proxy@latest"), (".mcp.json", "cloud-proxy"), (".mcp.json", "@scope/cloud-proxy"),
    (".claude-plugin/plugin.json", "cloud-proxy@latest"),
])
def test_a_plugin_server_without_a_fixed_version_is_refused(stack: Stack, path: str, package: str) -> None:
    synced(stack)
    commit(stack.upstreams["aws"], {f"plugins/cloud/{path}": SERVER.replace("cloud-proxy@latest", package)})
    run = stack.run("--update")
    assert run.returncode == 1
    assert f"marketplace-aws/plugins/cloud/{path}" in run.stderr
    assert stack.pinned() == stack.pins


@pytest.mark.parametrize("path", ["skills/storage/notes.md", "hooks/guard.py"])
def test_a_change_to_any_plugin_file_changes_its_fingerprint(stack: Stack, path: str) -> None:
    synced(stack)
    before = read_list(stack.root / "build" / "plugins.json")[1]["fingerprint"]
    commit(stack.upstreams["aws"], {f"plugins/cloud/{path}": "new\n"})
    assert stack.run("--update").returncode == 0
    assert read_list(stack.root / "build" / "plugins.json")[1]["fingerprint"] != before


def test_an_update_that_cannot_reach_one_source_changes_nothing(stack: Stack) -> None:
    synced(stack)
    commit(stack.upstreams["compound-engineering"], {"NEWS": "2\n"})
    stack.upstreams["aws"].rename(stack.upstreams["aws"].with_name("gone"))
    assert stack.run("--update").returncode == 1
    clone = stack.root / "upstream" / "EveryInc_compound-engineering-plugin"
    assert git(clone, "rev-parse", "HEAD") == stack.pins["compound-engineering"]
    assert git(stack.root, "status", "--porcelain") == ""


def test_an_update_whose_docs_cannot_be_written_changes_nothing(stack: Stack) -> None:
    synced(stack)
    git(stack.upstreams["compound-engineering"], "mv", "skills", "abilities")
    commit(stack.upstreams["compound-engineering"], {})
    assert stack.run("--update").returncode == 1
    assert git(stack.root, "status", "--porcelain") == ""
    assert "v1" in stack.built("marketplace-ce/skills/ce-work/SKILL.md")


def test_a_plugin_server_is_pinned_from_the_curation(stack: Stack) -> None:
    commit(stack.upstreams["aws"], {"plugins/cloud/.mcp.json": SERVER})
    path = stack.root / "curation.json"
    entry = '"includeSkills": ["storage"]'
    pin = '"serverPins": {"cloud-proxy@latest": "cloud-proxy==2.0.3"}, "serverPinsReason": "r", '
    path.write_text(path.read_text(encoding="utf-8").replace(entry, pin + entry), encoding="utf-8")
    run = stack.run("--update")
    assert run.returncode == 0, run.stderr
    assert '"cloud-proxy==2.0.3"' in stack.built("marketplace-aws/plugins/cloud/.mcp.json")


def test_a_build_away_from_the_pins_is_refused(stack: Stack) -> None:
    synced(stack)
    clone = stack.root / "upstream" / "up_craft"
    commit(clone, {"skills/type/SKILL.md": SKILL.format(name="type", text="local")})
    run = subprocess.run(["python3", str(stack.root / "scripts" / "build.py")], capture_output=True, text=True,
                         check=False)
    assert run.returncode == 1
    assert "up/craft is at" in run.stderr
    assert "v1" in stack.built("skills/type/SKILL.md")


def test_an_edited_clone_is_refused(stack: Stack) -> None:
    synced(stack)
    write(stack.root / "upstream" / "up_craft", {"skills/type/SKILL.md": "edited"})
    run = stack.run()
    assert run.returncode == 1
    assert "local changes" in run.stderr


def test_the_whole_plugin_is_built_from_its_pin_and_listed_first(stack: Stack) -> None:
    commit(stack.upstreams["compound-engineering"], {"skills/ce-work/SKILL.md": SKILL.format(name="ce-work", text="v2")})
    synced(stack)
    assert "v1" in stack.built("marketplace-ce/skills/ce-work/SKILL.md")
    listed = read_list(stack.root / "build" / "plugins.json")
    assert [(p["plugin"], p["marketplace"]) for p in listed] == [
        ("compound-engineering", "ce-local"), ("cloud", "aws-curated")]
    assert listed[0]["fingerprint"] == stack.pins["compound-engineering"][:16]


def test_a_copied_skill_carries_its_licence(stack: Stack) -> None:
    synced(stack)
    assert stack.built("skills/type/LICENSE") == "MIT, somebody\n"


def test_a_stopped_docker_blocks_a_rebuild_until_told_otherwise(stack: Stack) -> None:
    synced(stack)
    write(stack.bin, {"docker": "#!/bin/sh\nexit 1\n"})
    (stack.bin / "docker").chmod(0o755)
    refused = stack.run()
    assert refused.returncode == 1
    assert "Docker did not answer" in refused.stderr
    assert stack.run("--skip-container-check").returncode == 0


def test_an_unknown_source_is_named(stack: Stack) -> None:
    run = stack.run("--update", "nope")
    assert run.returncode == 2
    assert "no source called nope" in run.stderr


def test_a_router_that_names_a_missing_workflow_is_refused(stack: Stack) -> None:
    synced(stack)
    write(stack.root, {"src/router/SKILL.md": SKILL.format(name="router", text="Use `ce-work`, then `ce-gone`.")})
    run = stack.run()
    assert run.returncode != 0
    assert "src/router/SKILL.md names ce-gone" in run.stderr
    assert not (stack.root / "build" / "skills" / "router").exists()


def test_the_manifest_names_every_skill(stack: Stack) -> None:
    curation = read_object(stack.root / "curation.json")
    curation["aws"]["plugins"]["cloud"]["includeSkills"].append("unused")
    write(stack.root, {"curation.json": json.dumps(curation)})
    synced(stack)
    manifest = (stack.root / "MANIFEST.md").read_text(encoding="utf-8")
    assert [name for name in ("ce-work", "type", "storage", "unused") if f"`{name}`" not in manifest] == []
