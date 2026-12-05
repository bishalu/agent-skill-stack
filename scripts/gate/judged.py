#!/usr/bin/env python3
"""The commit scripts/check judges a change against, so a merge is judged only on its own edits.

    python3 -I scripts/gate/judged.py REF TIP 'COMMIT PARENT...' ['COMMIT PARENT...' ...]

Prints a commit whose parent is REF (a commit, or the empty tree) and whose tree is TIP's, except that every path one of the listed commits changed
itself keeps REF's content (or is absent where REF has none). Checking TIP against it judges exactly those paths.

What a commit changed itself: with one parent, every path that differs from it. A merge brings in what its parents
moved since their merge base (the empty tree for unrelated histories), so a path is not its change when it equals the
copy of every parent that moved it, or the copy git's own conflict-free merge of two parents gives. Any other path is
its change, so taking back a parent's copy that parent never moved (a stale branch's, or unrelated history's) is
judged like an edit. Exits non-zero, printing nothing on stdout, when git cannot answer.
"""

from __future__ import annotations

import os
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


def own(commit: str, parents: list[str]) -> set[bytes]:
    if not parents:
        return paths("ls-tree", "-r", "--name-only", commit)
    diffs = [differences(parent, commit) for parent in parents]
    if len(parents) == 1:
        return diffs[0]
    base = git("merge-base", "--octopus", *parents, ok=(0, 1)).decode().strip() or EMPTY_TREE
    moved = [differences(base, parent) for parent in parents]
    clean: set[bytes] = set()
    if len(parents) == 2 and base != EMPTY_TREE:
        out = git("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", *parents, ok=(0, 1))
        tree, *conflicted = out.split(b"\0")
        clean = (moved[0] | moved[1]) - set(conflicted) - differences(tree.decode(), commit)
    changed = set()
    for path in set().union(*diffs) - clean:
        movers = [i for i, m in enumerate(moved) if path in m] or range(len(parents))
        if any(path in diffs[i] for i in movers):
            changed.add(path)
    return changed


def main(argv: list[str]) -> None:
    if len(argv) < 3:
        sys.exit(__doc__)
    ref, tip, *specs = argv
    judged: set[bytes] = set()
    for spec in specs:
        commit, *parents = spec.split()
        judged |= own(commit, parents)
    fd, index = tempfile.mkstemp(prefix="judged-index-")
    os.close(fd)
    os.unlink(index)
    env = {**os.environ, "GIT_INDEX_FILE": index}
    try:
        git("read-tree", tip, env=env)
        entries = []
        for path in sorted(judged):
            entry = git("ls-tree", "-z", "--full-tree", ref, "--", path.decode("utf-8", "surrogateescape")).rstrip(b"\0")
            entries.append(entry if entry.endswith(b"\t" + path) else b"0 " + b"0" * 40 + b"\t" + path)
        if entries:
            git("update-index", "-z", "--index-info", env=env, data=b"\0".join(entries) + b"\0")
        tree = git("write-tree", env=env).decode().strip()
    finally:
        if os.path.exists(index):
            os.unlink(index)
    parent = ["-p", ref] if git("cat-file", "-t", ref).strip() == b"commit" else []  # the empty tree: a first push
    sys.stdout.write(git("commit-tree", tree, *parent, "-m", "scripts/check: the changes being judged").decode())


if __name__ == "__main__":
    main(sys.argv[1:])
