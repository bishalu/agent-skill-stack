#!/usr/bin/env python3
"""Check every upstream out at its pinned commit, then build.

  scripts/sync.sh                      check out the commits pinned in sources.json, then rebuild build/
  scripts/sync.sh --update             move every source to its newest commit, rebuild, then pin what was built
  scripts/sync.sh --update aws vercel  the same, for the named sources only

A normal run gives the same build every time. If an update does not build, the pins, the generated
docs and the old build/ stay as they were. Nothing in upstream/ is ever edited.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from json_file import read_object

ROOT = Path(__file__).resolve().parent.parent


def say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def git(clone: Path, *args: str) -> str:
    run = subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, check=False)
    if run.returncode != 0:
        sys.exit(f"sync: git {args[0]} failed in {clone}:\n{run.stderr.strip()}")
    return run.stdout.strip()


def load_sources() -> dict[str, dict[str, str]]:
    """The url, clone folder and pin of each source, checked before anything is fetched."""
    path = ROOT / "sources.json"
    sources = read_object(path).get("sources")
    if not isinstance(sources, dict) or not sources:
        sys.exit(f"sync: {path} has no sources")
    out = {}
    for key, source in sources.items():
        fields = {f: source.get(f) if isinstance(source, dict) else None for f in ("repo", "url", "pinnedSha")}
        missing = [f for f, value in fields.items() if not isinstance(value, str) or not value]
        if missing:
            sys.exit(f"sync: {path}: {key} has no {', '.join(missing)}")
        out[key] = fields
    return out


def clone_of(source: dict[str, str]) -> Path:
    return ROOT / "upstream" / source["repo"].replace("/", "_")


def prepare(clone: Path, url: str) -> None:
    if not (clone / ".git").is_dir():
        clone.mkdir(parents=True, exist_ok=True)
        git(clone, "init", "--quiet")
        git(clone, "remote", "add", "origin", url)
    elif git(clone, "status", "--porcelain"):
        sys.exit(f"sync: {clone} has local changes. Nothing in upstream/ should be edited: move them out, then rerun.")


def has_commit(clone: Path, sha: str) -> bool:
    return subprocess.run(["git", "-C", str(clone), "cat-file", "-e", f"{sha}^{{commit}}"],
                          capture_output=True, check=False).returncode == 0


def checkout(clone: Path, sha: str) -> None:
    if not has_commit(clone, sha):
        git(clone, "fetch", "--quiet", "--depth", "1", "origin", sha)
    git(clone, "checkout", "--quiet", "--detach", sha)


def newest(clone: Path) -> str:
    git(clone, "fetch", "--quiet", "--depth", "1", "origin", "HEAD")
    return git(clone, "rev-parse", "FETCH_HEAD")


def build(*args: str) -> bool:
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "build.py"), *args], check=False).returncode == 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", help="move to the newest upstream commits and pin them")
    ap.add_argument("--skip-container-check", action="store_true",
                    help="rebuild although Docker does not answer; only when no sandbox uses build/")
    ap.add_argument("source", nargs="*", help="with --update: the sources to move (default: all)")
    args = ap.parse_args()

    sources = load_sources()
    unknown = [s for s in args.source if s not in sources]
    if unknown:
        ap.error(f"no source called {', '.join(unknown)}; sources.json has {', '.join(sources)}")
    if args.source and not args.update:
        ap.error("naming a source needs --update; without it every source goes to its pin")

    moving = (args.source or list(sources)) if args.update else []
    options = ["--skip-container-check"] if args.skip_container_check else []
    moved: list[str] = []
    done = False
    try:
        for key, source in sources.items():
            clone = clone_of(source)
            prepare(clone, source["url"])
            sha = newest(clone) if key in moving else source["pinnedSha"]
            if sha != source["pinnedSha"]:
                moved.append(key)
            checkout(clone, sha)
            say(f"  {source['repo']:45s} {sha[:12]}" + (f"  (was {source['pinnedSha'][:12]})" if key in moved else ""))
        done = build(*options, *(["--write-pins"] if args.update else []))
    finally:
        if args.update and not done:
            for key in moved:
                checkout(clone_of(sources[key]), sources[key]["pinnedSha"])
            say("\nThe update did not finish, so nothing changed: the pins and build/ are the ones you had.")
    if not done:
        sys.exit(1)
    if args.update:
        say("\nUpdated and rebuilt. Read `git diff`, run the tests, commit, then run scripts/install.sh.")
    else:
        say("\nBuilt from the pinned commits. Next: scripts/install.sh")


if __name__ == "__main__":
    main()
