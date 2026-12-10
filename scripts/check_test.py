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


def run(cwd: Path, *args: str, owner: bool = False, data: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "LINTEL_OWNER"}
    env["UV_OFFLINE"] = "1"
    if owner:
        env["LINTEL_OWNER"] = "1"
    return subprocess.run(list(args), cwd=cwd, env=env, input=data, capture_output=True, text=True, check=False)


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


def judged_names(repo: Path, ref: str, tip: str, specs: list[str]) -> set[str]:
    """Every path judged.py judges TIP on: what differs from any commit it prints."""
    done = run(repo, "python3", "-I", "scripts/gate/judged.py", ref, tip, *specs)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split(), "judged.py printed no commit"
    return {name for base in done.stdout.split() for name in git(repo, "diff", "--name-only", base, tip).stdout.split()}


def pushed_specs(repo: Path, tip: str) -> list[str]:
    """The pre-push hook's own list: each commit no remote has yet, with its parents."""
    return git(repo, "rev-list", "--parents", tip, "--not", "--remotes").stdout.splitlines()


GATE = "scripts/gate/baseline.py"
SETTINGS = ".claude/settings.json"


def tightened(repo: Path, path: str) -> str:
    """path with an owner's change on it: a new deny rule for the settings, a trailing line for gate code."""
    text = (repo / path).read_text()
    if path == SETTINGS:
        return text.replace('"Edit(.git/config)"', '"Edit(.git/config)",\n      "Edit(.env)"')
    return text + "\n"


def stale_branch_keeps_its_copy(repo: Path, path: str) -> None:
    """trunk changes path with the owner; feature, cut before that, merges trunk and keeps its own copy of path."""
    start = head(repo)
    commit_on(repo, "trunk", start, {path: tightened(repo, path)}, owner=True)
    commit_on(repo, "feature", start, {"UPDATING.md": (repo / "UPDATING.md").read_text() + "\nMore words.\n"})
    merge_in(repo, "trunk")
    git(repo, "checkout", "feature", "--", path)


@pytest.mark.parametrize(("path", "message"), [(GATE, "scripts/gate changed"), (SETTINGS, "needs the owner")])
def test_a_stale_branch_that_keeps_its_copy_over_main_s_change_is_judged(repo: Path, path: str, message: str) -> None:
    stale_branch_keeps_its_copy(repo, path)
    assert refused(git(repo, "commit", "-q", "--no-edit"), message)


def test_a_resolution_that_keeps_what_main_removed_is_judged_against_main_s_copy(repo: Path) -> None:
    start = head(repo)
    name = "scripts/merge_kept.py"
    suppressed = 'print("x")  ' + SUPPRESS_PRINT + " reason=demo; until=2099-01-01\n"
    commit_on(repo, "kept-base", start, {name: "VALUE = 0\n" + suppressed}, owner=True)
    commit_on(repo, "trunk", "kept-base", {name: "VALUE = 2\n"})
    commit_on(repo, "feature", "kept-base", {name: "VALUE = 1\n" + suppressed})
    assert git(repo, "merge", "-q", "--no-edit", "trunk").returncode != 0
    link_lintel(repo)
    (repo / name).write_text("VALUE = 3\n" + suppressed)
    git(repo, "add", name)
    assert refused(git(repo, "commit", "-q", "--no-edit"), "needs the owner")


@pytest.fixture
def remote(repo: Path, tmp_path: Path) -> Iterator[Path]:
    """A bare remote named gate, so a test can push to it through the installed pre-push hook."""
    bare = tmp_path / "remote.git"
    git(repo, "init", "-q", "--bare", str(bare))
    git(repo, "remote", "add", "gate", str(bare))
    yield bare
    git(repo, "remote", "remove", "gate")


def publish(repo: Path, remote: Path, ref: str) -> None:
    """Put ref on the remote's main without a push from repo, so no hook runs, and fetch it back."""
    git(remote, "fetch", "-q", str(repo), f"{ref}:refs/heads/main")
    git(repo, "fetch", "-q", "gate")


def forged_merge(repo: Path, *parents: str) -> str:
    """The merge the index holds, committed with these parents without the commit hook, as a push can carry it."""
    tree = git(repo, "write-tree").stdout.strip()
    git(repo, "reset", "-q")
    return git(repo, "commit-tree", tree, *(arg for p in parents for arg in ("-p", p)), "-m", "forged").stdout.strip()


def test_the_push_tier_judges_a_stale_copy_kept_over_main_s_change(repo: Path, remote: Path) -> None:
    stale_branch_keeps_its_copy(repo, GATE)
    tip = forged_merge(repo, "feature", "trunk")
    publish(repo, remote, "trunk")
    assert GATE in judged_names(repo, git(repo, "rev-parse", "feature^").stdout.strip(), tip, pushed_specs(repo, tip))


def feed(repo: Path, data: str, *args: str) -> str:
    """git with data on stdin; its output, stripped."""
    done = run(repo, "git", *args, data=data)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_a_merge_that_puts_a_directory_where_main_changed_a_file_is_judged(repo: Path) -> None:
    start = head(repo)
    path = "scripts/gate/baseline_test.py"
    commit_on(repo, "trunk", start, {path: (repo / path).read_text() + "\n"}, owner=True)
    trunk = head(repo)
    git(repo, "checkout", "-q", "-f", start)
    link_lintel(repo)
    git(repo, "rm", "-q", path)
    (repo / path).mkdir()
    (repo / path / "notes.md").write_text("A directory in the gate file's place.\n")
    git(repo, "add", path)
    feature = forged_merge(repo, start)
    tree = git(repo, "rev-parse", f"{feature}^{{tree}}").stdout.strip()
    tip = git(repo, "commit-tree", tree, "-p", feature, "-p", trunk, "-m", "forged").stdout.strip()
    assert path in judged_names(repo, feature, tip, [f"{tip} {feature} {trunk}"])


def orphan_merge(repo: Path, path: str) -> str:
    """An unrelated root commit holding one file, merged with this branch, deleting path."""
    notes = feed(repo, "Notes kept apart from the code.\n", "hash-object", "-w", "--stdin")
    root_tree = feed(repo, f"100644 blob {notes}\tNOTES.md\n", "mktree")
    root = git(repo, "commit-tree", root_tree, "-m", "notes").stdout.strip()
    git(repo, "rm", "-q", "--cached", path)
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{notes},NOTES.md")
    return forged_merge(repo, root, "HEAD")


ORPHAN_DELETES = [("scripts/gate/baseline_test.py", "scripts/gate changed"), (SETTINGS, "needs the owner"),
                  (".lintel-baseline.json", "was deleted")]


@pytest.mark.parametrize("path", [path for path, _ in ORPHAN_DELETES])
def test_the_push_tier_judges_a_deletion_in_a_merge_with_an_unrelated_root(
        repo: Path, remote: Path, path: str) -> None:
    publish(repo, remote, "HEAD")
    tip = orphan_merge(repo, path)
    assert path in judged_names(repo, "4b825dc642cb6eb9a060e54bf8d69288fbee4904", tip, pushed_specs(repo, tip))


def push(repo: Path, commit: str) -> subprocess.CompletedProcess[str]:
    """Push commit as a new branch through the pre-push hook. This clone has no build/, so a push every check before
    the suites accepts stops at 'build/ is missing'."""
    return git(repo, "push", "gate", f"{commit}:refs/heads/feature")


def test_the_pre_push_hook_refuses_a_stale_copy_kept_over_main_s_change(repo: Path, remote: Path) -> None:
    stale_branch_keeps_its_copy(repo, GATE)
    tip = forged_merge(repo, "feature", "trunk")
    publish(repo, remote, "trunk")
    assert refused(push(repo, tip), "scripts/gate changed")


@pytest.mark.parametrize(("path", "message"), ORPHAN_DELETES)
def test_the_pre_push_hook_refuses_a_deletion_in_a_merge_with_an_unrelated_root(
        repo: Path, remote: Path, path: str, message: str) -> None:
    publish(repo, remote, "HEAD")
    assert refused(push(repo, orphan_merge(repo, path)), message)


def test_the_pre_push_hook_passes_a_clean_merge_of_main_to_the_suites(repo: Path, remote: Path) -> None:
    start = head(repo)
    commit_on(repo, "trunk", start, {GATE: tightened(repo, GATE)}, owner=True)
    commit_on(repo, "feature", start, {"UPDATING.md": (repo / "UPDATING.md").read_text() + "\nMore words.\n"})
    merge_in(repo, "trunk")
    merged = git(repo, "commit", "-q", "--no-edit")
    assert merged.returncode == 0, merged.stdout + merged.stderr
    publish(repo, remote, "trunk")
    done = push(repo, "HEAD")
    assert refused(done, "build/ is missing"), done.stdout + done.stderr
    assert "merges in the push" in done.stdout + done.stderr


def dated(repo: Path, of: str, parents: list[str], when: int) -> str:
    """A commit with of's tree and these parents, committed at unix time when (a skewed clock, as git allows)."""
    tree = git(repo, "rev-parse", f"{of}^{{tree}}").stdout.strip()
    stamp = f"test <test@example.com> {when} +0000"
    text = f"tree {tree}\n" + "".join(f"parent {p}\n" for p in parents) + f"author {stamp}\ncommitter {stamp}\n\n{of}\n"
    return feed(repo, text, "hash-object", "-t", "commit", "-w", "--stdin")


def test_the_pre_push_hook_judges_from_the_oldest_pushed_commit_whatever_the_dates(repo: Path, remote: Path) -> None:
    """A gate edit with a later date than a child of it must not become the base the push is judged from."""
    start = head(repo)
    publish(repo, remote, start)
    commit_on(repo, "p", start, {GATE: tightened(repo, GATE)}, owner=True)
    commit_on(repo, "q", "p", {"UPDATING.md": (repo / "UPDATING.md").read_text() + "\nMore words.\n"})
    commit_on(repo, "s", "p", {"CONCEPTS.md": (repo / "CONCEPTS.md").read_text() + "\nMore words.\n"})
    git(repo, "checkout", "-q", "-B", "m", "q")
    assert git(repo, "merge", "-q", "--no-edit", "s").returncode == 0
    gate_edit = dated(repo, "p", [start], 1_900_000_000)
    after = dated(repo, "q", [gate_edit], 1_900_000_100)
    long_ago = dated(repo, "s", [gate_edit], 946_684_800)
    tip = dated(repo, "m", [after, long_ago], 1_900_000_200)
    done = push(repo, tip)
    assert f"pushed commits {gate_edit[:7]}.." in done.stdout + done.stderr, done.stdout + done.stderr
    assert refused(done, "scripts/gate changed"), done.stdout + done.stderr


def test_the_pre_push_hook_refuses_a_stale_copy_restored_after_a_clean_merge_of_main(repo: Path, remote: Path) -> None:
    """The stale branch merges main cleanly, then a plain commit puts its old gate file back over main's change."""
    start = head(repo)
    commit_on(repo, "trunk", start, {GATE: tightened(repo, GATE)}, owner=True)
    commit_on(repo, "feature", start, {"UPDATING.md": (repo / "UPDATING.md").read_text() + "\nMore words.\n"})
    merge_in(repo, "trunk")
    merged = git(repo, "commit", "-q", "--no-edit")
    assert merged.returncode == 0, merged.stdout + merged.stderr
    git(repo, "checkout", start, "--", GATE)
    tip = forged_merge(repo, "HEAD")
    publish(repo, remote, "trunk")
    done = push(repo, tip)
    assert refused(done, "scripts/gate changed"), done.stdout + done.stderr


@pytest.mark.parametrize("renamer", ["trunk", "feature"])
def test_merging_main_where_one_side_renamed_a_gate_file_the_other_edited_needs_no_owner(
        repo: Path, renamer: str) -> None:
    start = head(repo)
    old, new = "scripts/gate/rename_probe.py", "scripts/gate/renamed_probe.py"
    lines = [f"VALUE_{i} = {i}\n" for i in range(30)]
    commit_on(repo, "rename-base", start, {old: "".join(lines)}, owner=True)
    edited = {old: "VALUE_ZERO = 0\n" + "".join(lines[1:])}
    git(repo, "checkout", "-q", "-B", renamer, "rename-base")
    git(repo, "mv", old, new)
    assert git(repo, "commit", "-qm", "rename", owner=True).returncode == 0
    commit_on(repo, "feature" if renamer == "trunk" else "trunk", "rename-base", edited, owner=True)
    git(repo, "checkout", "-q", "-f", "feature")
    merge_in(repo, "trunk")
    assert (repo / new).read_text().startswith("VALUE_ZERO = 0\n") and not (repo / old).exists()
    done = git(repo, "commit", "-q", "--no-edit")
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_push_of_a_gated_branch_from_an_ungated_checkout_is_refused(
        repo: Path, remote: Path, tmp_path: Path) -> None:
    added = git(repo, "log", "--diff-filter=A", "--format=%H", "-1", "--", "scripts/check").stdout.strip()
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "--detach", str(wt), added + "^")
    assert refused(git(wt, "push", "gate", "start:refs/heads/gated"), "Push it from a worktree on a branch")
    append(wt / "README.md", "\nMore words.\n")
    assert git(wt, "commit", "-qam", "doc").returncode == 0
    done = git(wt, "push", "gate", "HEAD:refs/heads/ungated")
    assert done.returncode == 0, done.stdout + done.stderr
    git(repo, "worktree", "remove", "--force", str(wt))


OLD_PRE_PUSH = (  # what earlier installs wrote: a push from a checkout whose HEAD has no scripts/check skipped the gate
    '#!/usr/bin/env bash\n# Installed by ./scripts/check --install. A branch whose HEAD has no scripts/check is not gated.'
    '\nroot="$(git rev-parse --show-toplevel)"\ngit cat-file -e HEAD:scripts/check 2>/dev/null || exit 0\n'
    '[ -x "$root/scripts/check" ] || { echo "scripts/check is missing or not executable, so this pre-push is not '
    'checked. Restore it: git checkout HEAD -- scripts/check. See AGENTS.md#hooks"; exit 1; }\n'
    'exec "$root/scripts/check" --pre-push\n'
)


def test_an_out_of_date_pre_push_hook_blocks_the_gate(repo: Path) -> None:
    hook = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push").stdout.strip())
    current = hook.read_text()
    try:
        hook.write_text(OLD_PRE_PUSH)
        append(repo / "README.md", "\nMore words.\n")
        assert refused(git(repo, "commit", "-qam", "doc"), "The pre-push hook is out of date")
    finally:
        hook.write_text(current)
    done = git(repo, "commit", "-qam", "doc")
    assert done.returncode == 0, done.stdout + done.stderr
