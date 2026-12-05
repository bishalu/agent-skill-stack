"""Tests for scripts/check: real commits through the installed hooks, in a throwaway clone of this commit.

    python3 -m pytest scripts/check_test.py
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "AKIA" + "Z4OQPLM3XNVXY7HA"
SUPPRESS_PRINT = "# no" + "qa: T201"


def run(cwd: Path, *args: str, owner: bool = False) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "LINTEL_OWNER"}
    env["UV_OFFLINE"] = "1"
    if owner:
        env["LINTEL_OWNER"] = "1"
    return subprocess.run(list(args), cwd=cwd, env=env, capture_output=True, text=True, check=False)


def git(cwd: Path, *args: str, owner: bool = False) -> subprocess.CompletedProcess[str]:
    return run(cwd, "git", *args, owner=owner)


def link_lintel(tree: Path) -> None:
    """The gate's own way of providing lintel: the checkout's .lint-config, linked in."""
    link = tree / ".lint-config"
    if not link.is_symlink():
        link.rmdir()
        link.symlink_to((ROOT / ".lint-config").resolve())
        git(tree, "update-index", "--skip-worktree", ".lint-config")


def head(cwd: Path) -> str:
    return git(cwd, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture(scope="module")
def clone(tmp_path_factory: pytest.TempPathFactory) -> Path:
    lintel = (ROOT / ".lint-config").resolve()
    if not (lintel / "python").is_dir():
        pytest.fail("lintel is missing. Run: git submodule update --init")
    repo = tmp_path_factory.mktemp("check") / "repo"
    assert git(ROOT, "clone", "-q", "--no-hardlinks", str(ROOT), str(repo)).returncode == 0
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "test")
    link_lintel(repo)
    common = Path(git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
    if (common / "lintel-tools").is_dir():
        (repo / ".git" / "lintel-tools").symlink_to(common / "lintel-tools")
    installed = run(repo, "./scripts/check", "--install")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    git(repo, "checkout", "-q", "-B", "start")
    return repo


@pytest.fixture
def repo(clone: Path) -> Path:
    git(clone, "reset", "-q", "--hard")
    git(clone, "clean", "-qfd")
    git(clone, "checkout", "-q", "-f", "start")
    link_lintel(clone)
    return clone


def append(path: Path, text: str) -> None:
    with path.open("a") as f:
        f.write(text)


def refused(done: subprocess.CompletedProcess[str], message: str) -> bool:
    return done.returncode != 0 and message in done.stdout + done.stderr


def test_commit_a_with_a_secret_is_refused(repo: Path) -> None:
    before = head(repo)
    append(repo / "UPDATING.md", f'\naws_key = "{FAKE_KEY}"\n')
    assert refused(git(repo, "commit", "-qam", "key"), "gitleaks found a secret")
    assert head(repo) == before


def test_a_path_commit_with_a_secret_is_refused(repo: Path) -> None:
    append(repo / "UPDATING.md", f'\naws_key = "{FAKE_KEY}"\n')
    assert refused(git(repo, "commit", "-qm", "key", "--", "UPDATING.md"), "gitleaks found a secret")


def test_unstaged_work_is_neither_checked_nor_touched(repo: Path) -> None:
    append(repo / "UPDATING.md", "\nMore words.\n")
    git(repo, "add", "UPDATING.md")
    append(repo / "scripts" / "build.py", 'print("unstaged")\n')
    unstaged = (repo / "scripts" / "build.py").read_bytes()
    done = git(repo, "commit", "-qm", "doc")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (repo / "scripts" / "build.py").read_bytes() == unstaged


def test_a_commit_in_a_linked_worktree_is_gated_there(repo: Path, tmp_path: Path) -> None:
    main_head = head(repo)
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    link_lintel(wt)
    append(wt / "UPDATING.md", f'\naws_key = "{FAKE_KEY}"\n')
    assert refused(git(wt, "commit", "-qam", "key"), "gitleaks found a secret")
    git(wt, "checkout", "-q", "UPDATING.md")
    append(wt / "UPDATING.md", "\nMore words.\n")
    done = git(wt, "commit", "-qam", "doc")
    assert done.returncode == 0, done.stdout + done.stderr
    assert git(wt, "log", "-1", "--format=%s").stdout.strip() == "doc"
    assert head(repo) == main_head
    git(repo, "worktree", "remove", "--force", str(wt))
    git(repo, "branch", "-q", "-D", "side")


def test_a_linked_worktree_without_lintel_uses_the_main_worktree_s_copy(repo: Path, tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "no-lintel", str(wt))
    append(wt / "UPDATING.md", "\nMore words.\n")
    done = git(wt, "commit", "-qam", "doc")
    assert done.returncode == 0, done.stdout + done.stderr
    git(wt, "update-index", "--cacheinfo", "160000," + "1" * 40 + ",.lint-config")
    append(wt / "UPDATING.md", "\nEven more words.\n")
    git(wt, "add", "UPDATING.md")
    assert refused(git(wt, "commit", "-qm", "doc"), "git submodule update --init .lint-config")
    git(repo, "worktree", "remove", "--force", str(wt))
    git(repo, "branch", "-q", "-D", "no-lintel")


def test_a_change_to_the_gate_needs_the_owner(repo: Path) -> None:
    append(repo / "scripts" / "gate" / "baseline.py", "\n")
    git(repo, "add", "scripts/gate/baseline.py")
    assert refused(git(repo, "commit", "-qm", "gate"), "scripts/gate changed")
    done = git(repo, "commit", "-qm", "gate", owner=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_missing_gate_blocks_the_hook(repo: Path) -> None:
    (repo / "scripts" / "check").unlink()
    append(repo / "UPDATING.md", "\nMore words.\n")
    git(repo, "add", "UPDATING.md")
    assert refused(git(repo, "commit", "-qm", "doc"), "scripts/check is missing")


def commit_on(repo: Path, branch: str, start: str, files: dict[str, str], owner: bool = False) -> None:
    git(repo, "checkout", "-q", "-B", branch, start)
    link_lintel(repo)
    for name, text in files.items():
        (repo / name).write_text(text)
        git(repo, "add", name)
    done = git(repo, "commit", "-qm", branch, owner=owner)
    assert done.returncode == 0, done.stdout + done.stderr


def test_merging_main_in_judges_only_what_the_merge_changes(repo: Path) -> None:
    start = head(repo)
    gate_code = (repo / "scripts" / "gate" / "baseline.py").read_text() + "\n"
    reviewed = {"scripts/gate/baseline.py": gate_code,
                "scripts/merge_probe.py": 'print("x")  ' + SUPPRESS_PRINT + ' reason=demo; until=2099-01-01\n'}
    commit_on(repo, "trunk", start, reviewed, owner=True)
    commit_on(repo, "feature", start, {"scripts/merge_probe.py": "VALUE = 1\n"})
    commit_on(repo, "clean", start, {"UPDATING.md": (repo / "UPDATING.md").read_text() + "\nMore words.\n"})
    assert git(repo, "merge", "-q", "--no-ff", "--no-commit", "trunk").returncode == 0
    merged = git(repo, "commit", "-q", "--no-edit")
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert len(git(repo, "rev-list", "--parents", "-n1", "HEAD").stdout.split()) == 3
    git(repo, "checkout", "-q", "-f", "feature")
    link_lintel(repo)
    assert git(repo, "merge", "-q", "--no-edit", "trunk").returncode != 0
    (repo / "scripts" / "merge_probe.py").write_text('VALUE = 1\nprint("x")  ' + SUPPRESS_PRINT + "\n")
    git(repo, "add", "scripts/merge_probe.py")
    assert refused(git(repo, "commit", "-q", "--no-edit", owner=True), "lacks `reason=")
