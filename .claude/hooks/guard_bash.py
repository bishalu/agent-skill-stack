#!/usr/bin/env -S python3 -I
"""Claude Code PreToolUse hook: deny Bash commands that skip the commit gate.

Reads the hook event JSON on stdin. Prints a deny decision, or nothing to leave the normal permission flow alone.
Matches the commands an agent types, not every spelling a determined one could build. Tests: test_guard_bash.py.
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import NamedTuple

WHY = {
    "owner": "LINTEL_OWNER is the owner's approval switch, and agents never set or read it",
    "no-verify": "--no-verify skips the git hooks",
    "commit-n": "git commit -n is --no-verify",
    "skip": "SKIP= makes pre-commit skip hooks",
    "hookspath": "changing core.hooksPath disconnects the hooks",
    "git-config-hook": "git config on hook settings changes which hooks run",
    "uninstall": "pre-commit uninstall removes the hooks",
    "hooks-dir": "writing to .git/hooks changes the installed hooks",
}
# Set when the shell that started Claude Code exported it: every git hook a command triggers inherits it.
INHERITED_OWNER = "LINTEL_OWNER" in os.environ
OWNER_GATED_GIT = {"commit", "push", "merge", "rebase", "cherry-pick", "revert", "am", "pull"}
INHERITED_OWNER_REASON = (
    "Blocked: this Claude session inherited LINTEL_OWNER from the shell that started it, so the git hooks would take "
    "this command as the owner's approval. Owner approvals are given at your own terminal: restart Claude without "
    "LINTEL_OWNER set (unset it in that shell first). See AGENTS.md#when-a-check-blocks-you."
)
HEREDOC = re.compile(r"<-?\s*\\?(['\"]?)([^\s'\"<>;&|()]+)\1")
OPS = {";", "&", "|", "(", ")"}
SUBSTITUTION = "$()"
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
ASSIGNING_BUILTINS = {"export", "declare", "typeset", "readonly", "local"}
PRE_COMMIT_NAMES = {"pre-commit", "pre_commit", "prek"}
RESERVED_WORDS = {"if", "then", "elif", "else", "while", "until", "do", "{", "!"}
WRAPPERS = {  # each wrapper, and its options that take the next word as their value
    "env": {"-u", "--unset", "-C", "--chdir"},
    "sudo": {"-u", "--user", "-g", "--group", "-D", "--chdir", "-C", "--close-from", "-p", "--prompt", "-r", "--role"}
    | {"-t", "--type", "-U", "--other-user", "-R", "--chroot", "-T", "--command-timeout"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-k", "--kill-after", "-s", "--signal"},
    "xargs": {"-I", "-n", "-s", "-a", "-d", "-E", "-L", "-P", "--arg-file", "--delimiter", "--max-args", "--max-procs"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "exec": {"-a"},
    "time": {"-f", "--format", "-o", "--output"},
    "command": set(),
    "builtin": set(),
    "nohup": set(),
}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
COMMIT_VALUE_OPTS = {
    "--message",
    "--file",
    "--author",
    "--date",
    "--template",
    "--reuse-message",
    "--reedit-message",
    "--fixup",
    "--squash",
    "--cleanup",
    "--trailer",
}
CONFIG_READS = {"--get", "--get-all", "--get-regexp", "--list", "-l"}
CONFIG_WRITES = {
    "--unset",
    "--unset-all",
    "--add",
    "--replace-all",
    "--remove-section",
    "--rename-section",
    "-e",
    "--edit",
}
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
HOOK_WRITERS = {"rm", "mv", "cp", "ln", "chmod", "truncate", "tee", "sed", "perl", "unlink", "install"}
FALLBACK = [
    ("no-verify", re.compile(r"--no-verify")),
    ("hookspath", re.compile(r"hookspath", re.I)),
    ("uninstall", re.compile(r"pre-commit\s+uninstall")),
    ("skip", re.compile(r"(^|[\s;&|(])SKIP=")),
    ("commit-n", re.compile(r"\bgit\b[^\n;&|]*\bcommit\b[^\n;&|]*\s-[A-Za-z]*n")),
]
GATE_FALLBACK = re.compile(  # what runs_gate matches, for commands the lexer cannot split
    rf"\bgit\b[^\n;&|]*\b({'|'.join(OWNER_GATED_GIT)})\b|scripts/check|\.git/hooks/"
    rf"|\b({'|'.join(PRE_COMMIT_NAMES)})\b"
)


class Lexer:
    """Splits a shell command into simple commands (lists of words), the way bash would for these checks."""

    def __init__(self, text: str) -> None:
        self.s, self.i, self.segments = text, 0, []

    def run(self, in_subst: bool = False) -> None:
        seg, word, depth, heredocs = [], None, 0, []

        def end_word() -> None:
            nonlocal word
            if word is not None:
                seg.append(word)
                word = None

        def end_seg() -> None:
            nonlocal seg
            end_word()
            if seg:
                self.segments.append(seg)
            seg = []

        s = self.s
        while self.i < len(s):
            c = s[self.i]
            self.i += 1
            if c == "\n":
                end_seg()
                for delim in heredocs:
                    self.skip_heredoc(delim)
                heredocs = []
            elif c in " \t\r":
                end_word()
            elif c == "#" and word is None:
                while self.i < len(s) and s[self.i] != "\n":
                    self.i += 1
            elif c == "'":
                end = s.find("'", self.i)
                if end < 0:
                    raise ValueError("unterminated quote")
                word = (word or "") + s[self.i : end]
                self.i = end + 1
            elif c == '"':
                word = (word or "") + self.double_quoted()
            elif c == "\\":
                word = (word or "") + s[self.i : self.i + 1]
                self.i += 1
            elif self.starts_substitution(c):
                word = (word or "") + self.substitution(c)
            elif c == "<" and s.startswith("<", self.i) and not s.startswith("<<", self.i):
                end_word()
                m = HEREDOC.match(s, self.i)
                if not m:
                    raise ValueError("bad heredoc")
                heredocs.append(m.group(2))
                self.i = m.end()
            elif c in "<>":
                end_word()
                seg.append(c)
            elif c in OPS:
                if c == "(":
                    depth += 1
                elif c == ")":
                    if in_subst and depth == 0:
                        end_seg()
                        return
                    depth -= 1
                end_seg()
            else:
                word = (word or "") + c
        if in_subst:
            raise ValueError("unterminated $(")
        end_seg()

    def double_quoted(self) -> str:
        s, out = self.s, ""
        while self.i < len(s):
            c = s[self.i]
            self.i += 1
            if c == '"':
                return out
            if c == "\\":
                out += s[self.i : self.i + 1]
                self.i += 1
            elif self.starts_substitution(c):
                out += self.substitution(c)
            else:
                out += c
        raise ValueError("unterminated double quote")

    def starts_substitution(self, c: str) -> bool:
        return c == "`" or (c == "$" and self.s.startswith("(", self.i))

    def substitution(self, c: str) -> str:
        """Lexes the commands inside `$(...)` or backticks into segments; the word keeps a placeholder."""
        if c == "`":
            self.backtick()
        else:
            self.i += 1
            self.run(in_subst=True)
        return SUBSTITUTION

    def backtick(self) -> None:
        end = self.s.find("`", self.i)
        if end < 0:
            raise ValueError("unterminated backtick")
        self.segments.extend(segments(self.s[self.i : end]))
        self.i = end + 1

    def skip_heredoc(self, delim: str) -> None:
        while self.i < len(self.s):
            end = self.s.find("\n", self.i)
            line = self.s[self.i : end if end >= 0 else len(self.s)]
            self.i = end + 1 if end >= 0 else len(self.s)
            if line.strip() == delim:
                return


def segments(text: str) -> list[list[str]]:
    lexer = Lexer(text)
    lexer.run()
    return lexer.segments


def check_assignment(token: str) -> str | None:
    name = token.split("=", 1)[0]
    if name == "SKIP":
        return "skip"
    if "hookspath" in token.lower():
        return "hookspath"
    return None


def is_hook_config_write(rest: list[str]) -> bool:
    """`git config ...` arguments that set or remove a value, as opposed to reading one."""
    names = [a for a in rest if not a.startswith("-")]
    flags = set(rest)
    is_read = bool(CONFIG_READS & flags) or names[:1] in (["get"], ["list"])
    is_bare_lookup = len(names) == 1 and not CONFIG_WRITES & flags
    return not is_read and not is_bare_lookup


def scan_short_flags(cluster: str) -> tuple[bool, bool]:
    """A `git commit` short-flag cluster such as -anm: (it sets -n, its last flag takes the next word as a value)."""
    for j, flag in enumerate(cluster[1:]):
        if flag == "n":
            return True, False
        if flag in "mFCct":
            return False, j == len(cluster) - 2
        if flag in "uS":
            return False, False
    return False, False


def git_subcommand_index(args: list[str]) -> int:
    """Where the subcommand sits in git's arguments, past git's own options such as -C <dir>."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_VALUE_OPTS else 1
    return i


def runs_gate(words: list[str]) -> bool:
    """Whether a simple command runs the git hooks or the gate, whose owner checks pass on an inherited LINTEL_OWNER."""
    if not words:
        return False
    cmd, args = os.path.basename(words[0]), words[1:]
    operands = [a for a in args if not a.startswith("-")]
    if cmd == "git":
        i = git_subcommand_index(args)
        return i < len(args) and args[i] in OWNER_GATED_GIT
    if cmd in SHELLS:  # bash scripts/check
        return runs_gate(operands[:1])
    if cmd == "uvx" or (cmd in ("uv", "pipx") and operands[:1] == ["run"]):  # uvx pre-commit, uv run ./scripts/check
        return runs_gate(operands[0 if cmd == "uvx" else 1 :])
    if cmd in PRE_COMMIT_NAMES:  # with no subcommand, pre-commit runs the hooks
        return operands[:1] in ([], ["run"], ["hook-impl"])
    return words[0] == "scripts/check" or words[0].endswith("/scripts/check") or ".git/hooks/" in words[0]


def check_git(args: list[str]) -> str | None:
    i = git_subcommand_index(args)
    if "hookspath" in " ".join(args[:i]).lower():
        return "hookspath"
    sub, rest = (args[i], args[i + 1 :]) if i < len(args) else ("", [])
    if sub == "config" and any("hook" in a.lower() for a in rest) and is_hook_config_write(rest):
        return "git-config-hook"
    skip_next = False
    for a in rest:
        if skip_next:
            skip_next = False
            continue
        if a == "--":
            break
        if len(a) >= 6 and "--no-verify".startswith(a):
            return "no-verify"
        if sub != "commit":
            continue
        if a in COMMIT_VALUE_OPTS:
            skip_next = True
        elif re.fullmatch(r"-[A-Za-z]+", a):
            sets_n, skip_next = scan_short_flags(a)
            if sets_n:
                return "commit-n"
    return None


def takes_value(option: str, value_opts: set[str]) -> bool:
    """Whether a wrapper option, alone or ending a short-option cluster such as -nu, takes the next word."""
    if option in value_opts:
        return True
    if not re.fullmatch(r"-[A-Za-z0-9]{2,}", option):
        return False
    for j, flag in enumerate(option[1:]):
        if "-" + flag in value_opts:
            return j == len(option) - 2
    return False


def check_segment(seg: list[str]) -> str | None:
    i, wrapper = 0, None
    while i < len(seg):
        word = seg[i]
        if ASSIGN.match(word):
            found = check_assignment(word)
            if found:
                return found
        elif word in RESERVED_WORDS:
            pass
        elif os.path.basename(word) in WRAPPERS:
            wrapper = os.path.basename(word)
        elif wrapper and (word.startswith("-") or word[:1].isdigit()):
            if takes_value(word, WRAPPERS[wrapper]):
                i += 1
        else:
            break
        i += 1
    cmd, args = (os.path.basename(seg[i]), seg[i + 1 :]) if i < len(seg) else ("", [])
    if INHERITED_OWNER and runs_gate(seg[i:]):
        return "inherited-owner"
    if cmd in ASSIGNING_BUILTINS:
        return next((f for f in map(check_assignment, filter(ASSIGN.match, args)) if f), None)
    if cmd in SHELLS:
        flag = next((n for n, a in enumerate(args) if re.fullmatch(r"-[a-z]*c[a-z]*", a)), None)
        return check_command(args[flag + 1]) if flag is not None and flag + 1 < len(args) else None
    if cmd == "eval":
        return check_command(" ".join(args))
    if cmd == "git":
        found = check_git(args)
        if found:
            return found
    words = [os.path.basename(w) for w in seg[i:]]
    if PRE_COMMIT_NAMES & set(words) and "uninstall" in words:
        return "uninstall"
    for n, w in enumerate(seg):
        if ".git/hooks" in w and (cmd in HOOK_WRITERS or (n > 0 and seg[n - 1] == ">")):
            return "hooks-dir"
    return None


def check_command(command: str) -> str | None:
    try:
        segs = segments(command)
    except ValueError:
        if INHERITED_OWNER and GATE_FALLBACK.search(command):
            return "inherited-owner"
        return next((name for name, pattern in FALLBACK if pattern.search(command)), None)
    return next((f for f in map(check_segment, segs) if f), None)


class Event(NamedTuple):
    command: str

    @classmethod
    def parse(cls, data: object) -> Event:
        """Reads the Bash command from a PreToolUse event; any other shape is an error, so the call is blocked."""
        tool_input = data.get("tool_input") if isinstance(data, dict) else None
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not isinstance(command, str):
            raise ValueError(f"not a Bash PreToolUse event: {data!r:.200}")
        return cls(command)


def main() -> None:
    command = Event.parse(json.load(sys.stdin)).command
    found = "owner" if "LINTEL_OWNER" in command else check_command(command)
    if not found:
        return
    if found == "inherited-owner":
        reason = INHERITED_OWNER_REASON
    else:
        reason = (
            f"Blocked: {WHY[found]}. Every commit and push must pass ./scripts/check, run by the pre-commit hooks. "
            "Fix what the check reports instead. If an exception is truly needed, stop and ask the owner: "
            "they make that commit from their own terminal with LINTEL_OWNER=1. See AGENTS.md."
        )
    decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
    sys.stdout.write(json.dumps({"hookSpecificOutput": decision}) + "\n")


if __name__ == "__main__":
    main()
