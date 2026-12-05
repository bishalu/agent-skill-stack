#!/usr/bin/env python3
"""baseline: lintel's ast-grep findings and shellcheck's warnings may not grow, file by file and rule by rule.

The baseline is .lintel-baseline.json, {file: {rule: count}} of what each file had when lintel was adopted:
ast-grep findings of error severity (rule ids such as validate-external-data) and shellcheck findings at warning
severity or above (rule ids such as SC2034). Nothing is suppressed inline, so source files stay untouched.
eval/fixture/ is deliberate bait code for the routing eval and is never scanned.

  check FILE...         fail when a file has more findings of a rule than the baseline allows (fix the code), or
                        fewer (run `prune` so the baseline shrinks with it)
  prune FILE...         lower the baseline to what FILE... have now; it never raises a count
  guard --base REF [--head REF]
                        fail when the baseline grew between two versions, unless LINTEL_OWNER=1
  write                 rescan every tracked file and rewrite the baseline; needs LINTEL_OWNER=1

--root DIR runs against another copy of the tree (the gate's temporary worktree). Output names the file, line
and rule only, never the matched text.

Usage: python3 -I scripts/gate/baseline.py <command> [--root DIR] ...
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

BASELINE = ".lintel-baseline.json"
AST_GREP_PIN = "ast-grep-cli==0.51.3"
SHELLCHECK_PIN = "shellcheck-py==0.11.0.1"
AST_GREP = ["uvx", "--offline", "-q", "--from", AST_GREP_PIN, "ast-grep"]
SHELLCHECK = ["uvx", "--offline", "-q", "--from", SHELLCHECK_PIN, "shellcheck", "-S", "warning"]
SKIP = ("eval/fixture/", ".lint-config/")
SHELL_SHEBANG = re.compile(rb"#!.*\b(?:ba|da|k|z)?sh\b")
HELP = "See AGENTS.md#baselines"
INSTALL = "Run: ./scripts/check --install"
Counts = dict[str, dict[str, int]]
Found = dict[tuple[str, str], list[int]]


class Finding(NamedTuple):
    file: str
    rule: str
    line: int

    @classmethod
    def validate_python(cls, raw: object) -> Finding | None:
        """One line of `ast-grep scan --json=stream`; None for a finding below error severity."""
        rng = raw.get("range") if isinstance(raw, dict) else None
        start = rng.get("start") if isinstance(rng, dict) else None
        if not (isinstance(raw, dict) and isinstance(start, dict) and isinstance(start.get("line"), int)
                and isinstance(raw.get("file"), str) and isinstance(raw.get("ruleId"), str)):
            raise ValueError(f"unexpected ast-grep output; is {AST_GREP_PIN} installed? {INSTALL}")
        if raw.get("severity") != "error":
            return None
        return cls(raw["file"].removeprefix("./"), raw["ruleId"], start["line"] + 1)


class ShellcheckReport:
    @staticmethod
    def validate_python(raw: object) -> list[Finding]:
        """The object `shellcheck -f json1` prints."""
        comments = raw.get("comments") if isinstance(raw, dict) else None
        if not isinstance(comments, list) or not all(
                isinstance(c, dict) and isinstance(c.get("file"), str) and isinstance(c.get("line"), int)
                and isinstance(c.get("code"), int) for c in comments):
            raise ValueError(f"unexpected shellcheck output; is {SHELLCHECK_PIN} installed? {INSTALL}")
        return [Finding(c["file"].removeprefix("./"), f"SC{c['code']}", c["line"]) for c in comments]


class Baseline:
    @staticmethod
    def validate_python(raw: object) -> Counts:
        """The {file: {rule: count}} object in .lintel-baseline.json."""
        if not isinstance(raw, dict) or not all(
                isinstance(rules, dict) and all(isinstance(n, int) for n in rules.values()) for rules in raw.values()):
            raise ValueError(f"{BASELINE} must map each file to {{rule: count}}. Restore it: git checkout HEAD -- "
                             f"{BASELINE}. {HELP}")
        return {str(file): {str(rule): n for rule, n in rules.items()} for file, rules in raw.items()}


def run(cmd: list[str], root: Path, tool: str) -> str:
    done = subprocess.run(cmd, cwd=root, capture_output=True, text=True, check=False)
    if done.returncode not in (0, 1) or (done.returncode == 1 and not done.stdout):
        sys.stdout.write(f"{tool} did not run ({done.stderr.strip()[:300]}). {INSTALL}\n")
        sys.exit(2)
    return done.stdout


def is_shell(root: Path, path: str) -> bool:
    if path.endswith((".sh", ".bash")):
        return True
    if Path(path).suffix:
        return False
    with open(root / path, "rb") as f:
        return bool(SHELL_SHEBANG.match(f.readline()))


def scannable(root: Path, paths: list[str]) -> list[str]:
    return [p for p in paths if not p.startswith(SKIP) and (root / p).is_file()]


def scan(root: Path, paths: list[str]) -> Found:
    """The line numbers of each (file, rule) finding under root."""
    paths = scannable(root, paths)
    found: Found = {}
    if not paths:
        return found
    findings: list[Finding] = []
    config = root / "sgconfig.yml" if (root / "sgconfig.yml").exists() else Path.cwd() / "sgconfig.yml"
    for line in run([*AST_GREP, "scan", "-c", str(config), "--json=stream", *paths], root, "ast-grep").splitlines():
        finding = Finding.validate_python(json.loads(line))
        if finding:
            findings.append(finding)
    shell = [p for p in paths if is_shell(root, p)]
    if shell:
        findings += ShellcheckReport.validate_python(json.loads(run([*SHELLCHECK, "-f", "json1", *shell], root,
                                                                       "shellcheck") or "{}"))
    for f in findings:
        found.setdefault((f.file, f.rule), []).append(f.line)
    return found


def parse(text: str) -> Counts:
    return Baseline.validate_python(json.loads(text or "{}"))


def load(root: Path) -> Counts:
    try:
        return parse((root / BASELINE).read_text())
    except FileNotFoundError:
        return {}


def save(root: Path, baseline: Counts) -> None:
    kept = {f: dict(sorted(r.items())) for f, r in sorted(baseline.items()) if any(r.values())}
    (root / BASELINE).write_text(json.dumps(kept, indent=1) + "\n")


def check(root: Path, files: list[str]) -> int:
    baseline = load(root)
    found = scan(root, files)
    rules_found: dict[str, set[str]] = {}
    for file, rule in found:
        rules_found.setdefault(file, set()).add(rule)
    grew: list[str] = []
    shrank: set[str] = set()
    for file in scannable(root, files):
        allowed = baseline.get(file, {})
        for rule in sorted(set(allowed) | rules_found.get(file, set())):
            lines, before = found.get((file, rule), []), allowed.get(rule, 0)
            if len(lines) > before:
                grew.append(f"{file}: {rule} {before} -> {len(lines)} (lines {', '.join(map(str, lines))})")
            elif len(lines) < before:
                shrank.add(file)
    if grew:
        sys.stdout.write("lintel and shellcheck findings above the baseline:\n  " + "\n  ".join(grew) + "\n"
                         "Fix the code: an ast-grep rule's message links its README; for an SCxxxx rule see "
                         f"https://www.shellcheck.net/wiki/<rule>. {HELP}\n")
    if shrank:
        names = " ".join(sorted(shrank))
        sys.stdout.write(f"Findings went down in {names}, so the baseline shrinks with them. Run:\n"
                         f"  python3 -I scripts/gate/baseline.py prune {names} && git add {BASELINE}\n{HELP}\n")
    return 1 if grew or shrank else 0


def prune(root: Path, files: list[str]) -> int:
    baseline = load(root)
    found = scan(root, files)
    for file in files:
        if file in baseline:
            baseline[file] = {rule: min(n, len(found.get((file, rule), []))) for rule, n in baseline[file].items()}
    save(root, baseline)
    return 0


def owner() -> bool:
    """LINTEL_OWNER=1, the owner's approval switch (lintel python/README.md#owner-approval)."""
    return "LINTEL_OWNER" in os.environ and os.environ["LINTEL_OWNER"] == "1"


def git_show(ref: str, path: str) -> str | None:
    shown = subprocess.run(["git", "show", f"{ref}:{path}"], capture_output=True, text=True, check=False)
    return shown.stdout if shown.returncode == 0 else None


def guard(base: str, head: str | None) -> int:
    old_text = git_show(base, BASELINE)
    new_text = git_show(head, BASELINE) if head else (Path(BASELINE).read_text() if Path(BASELINE).exists() else None)
    if old_text is None and new_text is None:
        return 0
    if new_text is None:
        sys.stdout.write(f"{BASELINE} was deleted. Restore it: git checkout {base} -- {BASELINE}\n{HELP}\n")
        return 1
    old, new = parse(old_text or ""), parse(new_text)
    grown = [f"{f}: {r} {old.get(f, {}).get(r, 0)} -> {n}" for f, rules in new.items() for r, n in rules.items()
             if n > old.get(f, {}).get(r, 0)]
    if not grown:
        return 0
    if owner():
        sys.stdout.write("".join(f"LINTEL_OWNER=1 allowed: {BASELINE} {g}\n" for g in grown))
        return 0
    sys.stdout.write(f"{BASELINE} grew, which needs the owner (LINTEL_OWNER=1):\n  " + "\n  ".join(grown) + "\n"
                     f"Fix the code instead of raising the baseline. {HELP}\n")
    return 1


def write(root: Path) -> int:
    if not owner():
        sys.stdout.write(f"Rewriting {BASELINE} needs the owner (LINTEL_OWNER=1). {HELP}\n")
        return 1
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout.decode()
    baseline: Counts = {}
    total = 0
    for (file, rule), lines in scan(root, [p for p in out.split("\0") if p]).items():
        baseline.setdefault(file, {})[rule] = len(lines)
        total += len(lines)
    save(root, baseline)
    sys.stdout.write(f"{BASELINE}: {total} findings in {len(baseline)} files\n")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["check", "prune", "guard", "write"])
    parser.add_argument("files", nargs="*")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--head")
    args = parser.parse_intermixed_args()
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True)
    os.chdir(top.stdout.strip())
    root = (args.root or Path.cwd()).resolve()
    if args.command == "check":
        return check(root, args.files)
    if args.command == "prune":
        return prune(root, args.files)
    if args.command == "guard":
        return guard(args.base, args.head)
    return write(root)


if __name__ == "__main__":
    sys.exit(main())
