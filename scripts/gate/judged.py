#!/usr/bin/env python3
"""The commits scripts/check judges a change against, so a merge is judged only on its own edits.

    python3 -I scripts/gate/judged.py REF TIP 'COMMIT PARENT...' ['COMMIT PARENT...' ...]

Prints one or more commits, one per line, each with parent REF (a commit, or the empty tree) and TIP's tree, except
that every path one of the listed commits changed itself takes the copy it must be compared with (or is absent where
that copy has none). Checking TIP against each of them judges exactly those paths.

What a commit changed itself: with one parent, every path that differs from it. A merge brings in what its parents
moved since their merge base (the empty tree for unrelated histories), so a path is not its change when it equals the
copy of every parent that moved it, or the copy git's own conflict-free merge of two parents gives. Any other path is
its change, so taking back a parent's copy that parent never moved (a stale branch's, or unrelated history's) is
judged like an edit.

The copy a path is compared with: for a merge, each parent that moved it and whose copy the merge does not keep
(every parent when none moved it), never REF, which can be the very copy a merge took back over the other side's
change. For a single-parent commit, REF's and its parent's: REF can be a stale branch's copy that a clean merge of
main replaced and a later commit put back. For a root commit, REF's. A path with several such copies (a conflict
resolution that differs from both sides, an octopus, or a path more than one pushed commit changed) is judged against
every one: the first commit printed takes each path's first copy, the next its second, and so on, so no copy goes
unchecked. Exits non-zero, printing nothing on stdout, when git cannot answer.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def git(*args: str, env: dict[str, str] | None = None, ok: tuple[int, ...] = (0,), data: bytes | None = None) -> bytes:
    run = subprocess.run(["git", *args], capture_output=True, input=data, env=env, check=False)
    if run.returncode not in ok:
        sys.exit(f"judged.py: git {' '.join(args)} failed: {run.stderr.decode(errors='replace').strip()}")
    return run.stdout


def paths(*args: str) -> set[bytes]:
    return {p for p in git(*args, "-z").split(b"\0") if p}


def differences(a: str, b: str) -> set[bytes]:
    return paths("diff", "--name-only", "--no-renames", a, b)


def own(commit: str, parents: list[str], ref: str) -> dict[bytes, list[str]]:
    """Each path commit changed itself, with the commits (or REF, maybe the empty tree) whose copies it is judged on."""
    if not parents:
        return {path: [ref] for path in paths("ls-tree", "-r", "--name-only", commit)}
    diffs = [differences(parent, commit) for parent in parents]
    if len(parents) == 1:
        return {path: [ref, parents[0]] for path in diffs[0]}
    base = git("merge-base", "--octopus", *parents, ok=(0, 1)).decode().strip() or EMPTY_TREE
    moved = [differences(base, parent) for parent in parents]
    clean: set[bytes] = set()
    if len(parents) == 2 and base != EMPTY_TREE:
        out = git("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", *parents, ok=(0, 1))
        tree, *conflicted = out.split(b"\0")
        # A file git moved aside to NAME~PARENT (a directory in its way) is absent from its merge under NAME, as if
        # cleanly deleted, so NAME is no clean change. A file it renamed is absent under its old name, and is one.
        aside = re.compile(rb"(.+)~(?:" + b"|".join(re.escape(p.encode()) for p in parents) + rb")(?:_\d+)?")
        names = set(conflicted) | paths("ls-tree", "-r", "--name-only", tree.decode())
        moved_aside = {found[1] for name in names if (found := aside.fullmatch(name))}
        clean = (moved[0] | moved[1]) - set(conflicted) - moved_aside - differences(tree.decode(), commit)
    changed: dict[bytes, list[str]] = {}
    for path in set().union(*diffs) - clean:
        movers = [i for i, m in enumerate(moved) if path in m] or range(len(parents))
        if against := [parents[i] for i in movers if path in diffs[i]]:
            changed[path] = against
    return changed


def entry(treeish: str, path: bytes) -> bytes:
    """path's index line at treeish, or the line that removes it where treeish has no such file."""
    found = git("ls-tree", "-z", "--full-tree", treeish, "--", path.decode("utf-8", "surrogateescape")).rstrip(b"\0")
    if found.endswith(b"\t" + path) and not found.startswith(b"040000 "):  # a directory there is no copy of the file
        return found
    return b"0 " + b"0" * 40 + b"\t" + path


def judged_commit(ref: str, tip: str, entries: list[bytes]) -> str:
    """A commit with parent ref and tip's tree, with entries written over it."""
    fd, index = tempfile.mkstemp(prefix="judged-index-")
    os.close(fd)
    os.unlink(index)
    env = {**os.environ, "GIT_INDEX_FILE": index}
    try:
        git("read-tree", tip, env=env)
        if entries:
            git("update-index", "-z", "--index-info", env=env, data=b"\0".join(entries) + b"\0")
        tree = git("write-tree", env=env).decode().strip()
    finally:
        if os.path.exists(index):
            os.unlink(index)
    parent = ["-p", ref] if git("cat-file", "-t", ref).strip() == b"commit" else []  # the empty tree: a first push
    return git("commit-tree", tree, *parent, "-m", "scripts/check: the changes being judged").decode().strip()


def main(argv: list[str]) -> None:
    if len(argv) < 3:
        sys.exit(__doc__)
    ref, tip, *specs = argv
    against: dict[bytes, list[str]] = {}
    for spec in specs:
        commit, *parents = spec.split()
        for path, copies in own(commit, parents, ref).items():
            against.setdefault(path, []).extend(copies)
    copies = {path: list(dict.fromkeys(entry(treeish, path) for treeish in treeishes))
              for path, treeishes in sorted(against.items())}
    rounds = max((len(c) for c in copies.values()), default=1)
    commits = [judged_commit(ref, tip, [c[min(i, len(c) - 1)] for c in copies.values()]) for i in range(rounds)]
    sys.stdout.write("".join(f"{commit}\n" for commit in commits))


if __name__ == "__main__":
    main(sys.argv[1:])
