"""Tests for scripts/check: real commits through the installed hooks, in a throwaway clone of this commit.

    python3 -m pytest scripts/check_test.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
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


def merge_in(repo: Path, branch: str) -> None:
    """Start a merge of branch and stop before committing it, as `git merge --no-commit` does."""
    git(repo, "merge", "-q", "--no-ff", "--no-commit", branch)
    link_lintel(repo)


def test_a_merge_that_takes_back_a_stale_copy_is_judged(repo: Path) -> None:
    start = head(repo)
    gate = "scripts/gate/baseline.py"
    commit_on(repo, "trunk", start, {gate: (repo / gate).read_text() + "\n"}, owner=True)
    commit_on(repo, "stale", start, {"UPDATING.md": (repo / "UPDATING.md").read_text() + "\nMore words.\n"})
    git(repo, "checkout", "-q", "-B", "feature", "trunk")
    merge_in(repo, "stale")
    git(repo, "checkout", "stale", "--", gate)
    assert refused(git(repo, "commit", "-q", "--no-edit"), "scripts/gate changed")


def before_the_claude_settings(repo: Path) -> str:
    """The last commit before .claude/settings.json existed: older history a merge can take a copy back from."""
    added = git(repo, "log", "--diff-filter=A", "--format=%H", "-1", "--", ".claude/settings.json").stdout.strip()
    return added + "^"


def test_a_forged_merge_with_an_ancestor_is_judged(repo: Path) -> None:
    git(repo, "rm", "-q", "--cached", ".claude/settings.json")
    ancestor = before_the_claude_settings(repo)
    merge_head = Path(git(repo, "rev-parse", "--git-path", "MERGE_HEAD").stdout.strip())
    (repo / merge_head).write_text(git(repo, "rev-parse", ancestor).stdout)
    done = git(repo, "commit", "-qm", "forged")
    assert done.returncode != 0, done.stdout + done.stderr
    assert ".claude/settings.json" in done.stdout + done.stderr


def test_merging_main_into_a_file_both_sides_edited_needs_no_owner(repo: Path) -> None:
    start = head(repo)
    lines = [f"VALUE_{i} = {i}\n" for i in range(30)]
    commit_on(repo, "both-base", start, {"scripts/merge_both.py": "".join(lines)})
    commit_on(repo, "trunk", "both-base", {"scripts/merge_both.py": "".join(lines) + 'print("x")  ' + SUPPRESS_PRINT
              + " reason=demo; until=2099-01-01\n"}, owner=True)
    commit_on(repo, "feature", "both-base", {"scripts/merge_both.py": "VALUE_ZERO = 0\n" + "".join(lines[1:])})
    merge_in(repo, "trunk")
    done = git(repo, "commit", "-q", "--no-edit")
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_conflict_resolution_in_a_non_ascii_file_is_judged(repo: Path) -> None:
    start = head(repo)
    name = "scripts/naïve.py"
    commit_on(repo, "trunk", start, {name: "VALUE = 2\n"})
    commit_on(repo, "feature", start, {name: "VALUE = 1\n"})
    git(repo, "merge", "-q", "--no-edit", "trunk")
    link_lintel(repo)
    (repo / name).write_text('VALUE = 1\nprint("x")  ' + SUPPRESS_PRINT + "\n")
    git(repo, "add", name)
    assert refused(git(repo, "commit", "-q", "--no-edit", owner=True), "lacks `reason=")


def test_the_push_tier_judges_a_merge_with_older_history(repo: Path) -> None:
    ancestor = before_the_claude_settings(repo)
    git(repo, "rm", "-q", "--cached", ".claude/settings.json")
    tree = git(repo, "write-tree").stdout.strip()
    git(repo, "reset", "-q")
    tip = git(repo, "commit-tree", tree, "-p", "HEAD", "-p", ancestor, "-m", "forged").stdout.strip()
    base = run(repo, "python3", "-I", "scripts/gate/judged.py", "HEAD", tip, f"{tip} {head(repo)} "
               + git(repo, "rev-parse", ancestor).stdout.strip())
    assert base.returncode == 0, base.stderr
    judged = git(repo, "diff", "--name-only", base.stdout.strip(), tip).stdout.split()
    assert judged == [".claude/settings.json"]


def lintel_copy(tmp_path: Path) -> Path:
    """A clone of the pinned lintel, so a test can dirty it without touching this checkout's."""
    copy = tmp_path / "lintel"
    git(ROOT, "clone", "-q", "--no-hardlinks", str((ROOT / ".lint-config").resolve()), str(copy))
    git(copy, "checkout", "-q", "--detach", git(ROOT, "rev-parse", "HEAD:.lint-config").stdout.strip())
    return copy


@pytest.fixture
def main_lintel(repo: Path, tmp_path: Path) -> Iterator[Path]:
    """Point the main worktree's .lint-config at a clone of the pinned lintel, and back afterwards."""
    copy = lintel_copy(tmp_path)
    link = repo / ".lint-config"
    link.unlink()
    link.symlink_to(copy)
    yield copy
    link.unlink()
    link.symlink_to((ROOT / ".lint-config").resolve())


def test_a_linked_worktree_refuses_a_dirty_main_lintel(repo: Path, tmp_path: Path, main_lintel: Path) -> None:
    lintel = main_lintel
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "dirty-lintel", str(wt))
    append(lintel / "python" / "baseline_guard.py", "\n# edited\n")
    append(wt / "UPDATING.md", "\nMore words.\n")
    assert refused(git(wt, "commit", "-qam", "doc"), "git submodule update --init .lint-config")
    git(repo, "worktree", "remove", "--force", str(wt))
    git(repo, "branch", "-q", "-D", "dirty-lintel")


def test_a_linked_worktree_refuses_a_main_lintel_that_is_not_a_repository(
        repo: Path, tmp_path: Path, main_lintel: Path) -> None:
    plain = repo / "plain-lintel"
    shutil.copytree(main_lintel, plain, ignore=shutil.ignore_patterns(".git"))
    link = repo / ".lint-config"
    link.unlink()
    link.symlink_to(plain)
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "plain-lintel", str(wt))
    git(wt, "update-index", "--cacheinfo", "160000," + head(repo) + ",.lint-config")
    append(wt / "UPDATING.md", "\nMore words.\n")
    git(wt, "add", "UPDATING.md")
    assert refused(git(wt, "commit", "-qm", "doc", owner=True), "git submodule update --init .lint-config")
    git(repo, "worktree", "remove", "--force", str(wt))
    git(repo, "branch", "-q", "-D", "plain-lintel")
    shutil.rmtree(plain)
