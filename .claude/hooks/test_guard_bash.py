"""Tests for guard_bash.py. Run: python3 -I .claude/hooks/test_guard_bash.py

Each case pipes the PreToolUse JSON that Claude Code sends on stdin and reads the decision back from stdout.
"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import NamedTuple

HOOK = Path(__file__).with_name("guard_bash.py")

DENY = {
    "inside if/then": "if true; then git commit --no-verify -m x; fi",
    "inside a for loop": "for b in a; do git push --no-verify; done",
    "inside a while loop": "while false; do git commit -n -m x; done",
    "inside a brace group": "{ git commit -n -m x; }",
    "after !": "! git commit -n -m x",
    "after else": "if false; then true; else git push --no-verify; fi",
    "--no-verify on commit": 'git commit --no-verify -m "wip"',
    "--no-verify on push": "git push --no-verify origin main",
    "--no-verify abbreviated": "git commit --no-veri -m wip",
    "commit -n": "git commit -n -m wip",
    "commit -an": "git commit -an -m wip",
    "commit -nm": "git commit -nm wip",
    "commit -n after message": 'git commit -m "wip" -n',
    "commit -n with git -C": "git -C ../other commit -n -m wip",
    "commit -n by full path": "/usr/bin/git commit -n -m wip",
    "second command after &&": "git add -A && git commit -n -m wip",
    "second line": "git status\ngit commit -n -m wip",
    "after a comment line": "# don't skip hooks\ngit commit --no-verify -m wip",
    "inside bash -c": "bash -c 'git commit --no-verify -m wip'",
    "inside sh -lc": 'sh -lc "git commit -n -m wip"',
    "inside eval": "eval git commit -n -m wip",
    "inside $()": 'echo "$(git commit -n -m wip)"',
    "SKIP= prefix": "SKIP=check git commit -m wip",
    "SKIP= list": "SKIP=check,ruff git push",
    "env SKIP=": "env SKIP=check git commit -m wip",
    "export SKIP=": "export SKIP=check",
    "git -c core.hooksPath": "git -c core.hooksPath=/dev/null commit -m wip",
    "git config core.hooksPath": "git config core.hooksPath /dev/null",
    "git config --unset hooksPath": "git config --unset core.hooksPath",
    "git config hook.*": "git config --local hook.check.enabled false",
    "hooksPath via GIT_CONFIG_*": "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath git commit -m x",
    "env -i -u then SKIP=": "env -i -u HOME SKIP=check git push",
    "timeout wrapper": "timeout 60 git commit -n -m wip",
    "pre-commit uninstall": "pre-commit uninstall",
    "uvx pre-commit uninstall": "uvx pre-commit uninstall -t pre-push",
    "rm installed hooks": "rm -f .git/hooks/pre-commit .git/hooks/pre-push",
    "overwrite installed hook": "echo 'exit 0' > .git/hooks/pre-push",
    "LINTEL_OWNER set": "LINTEL_OWNER=1 git commit -m wip",
    "LINTEL_OWNER exported": "export LINTEL_OWNER=1",
    "LINTEL_OWNER read": "echo $LINTEL_OWNER",
    "LINTEL_OWNER in heredoc": "bash <<'EOF'\nLINTEL_OWNER=1 git commit -m wip\nEOF",
    "unparseable but bypassing": 'git commit --no-verify -m "unterminated',
    "env -C before git commit -n": "env -C . git commit -n -m wip",
    "env -C before git push --no-verify": "env -C .. git push --no-verify",
    "env --chdir before git commit -n": "env --chdir ../other git commit -n -m wip",
    "env -C before SKIP=": "env -C . SKIP=check git commit -m wip",
    "env -u and -C before git commit -n": "env -u HOME -C . git commit -n -m wip",
    "sudo -n takes no value": "sudo -n git commit -n -m wip",
    "sudo -D before git commit -n": "sudo -D . git commit -n -m wip",
    "sudo -R before git commit -n": "sudo -R / git commit -n -m wip",
    "sudo -U before git commit -n": "sudo -U root git commit -n -m wip",
    "sudo -h takes no value": "sudo -h git commit -n -m wip",
    "nice -n before git commit -n": "nice -n 5 git commit -n -m wip",
    "timeout -k before git commit -n": "timeout -k 5 10 git commit -n -m wip",
    "xargs -I before git commit -n": "xargs -I {} git commit -n -m {}",
    "stdbuf -o before git commit -n": "stdbuf -o L git commit -n -m wip",
    "exec -a before git commit -n": "exec -a foo git commit -n -m wip",
    "time -f before git commit -n": "time -f %e git commit -n -m wip",
    "sudo -nu clustered": "sudo -nu root git commit -n -m wip",
    "env -iC clustered": "env -iC . git commit -n -m wip",
    "xargs -0I clustered": "xargs -0I {} git commit -n -m {}",
}

ALLOW = {
    "commit inside if/then": "if true; then git commit -m x; fi",
    "push inside a loop": "for r in origin backup; do git push $r main; done",
    "plain commit": 'git commit -m "Add guard"',
    "commit -am": 'git commit -am "fix"',
    "commit -mn is a message": "git commit -mn",
    "commit --verify": "git commit --verify -m wip",
    "message mentions --no-verify": 'git commit -m "Deny --no-verify and SKIP= in the agent guard"',
    "heredoc message mentions bypasses": (
        "git commit -m \"$(cat <<'EOF'\nGuard: don't allow git commit -n, SKIP=x or core.hooksPath\n\n"
        'Explains "why" (twice).\nEOF\n)"'
    ),
    "git log -n": "git log -n 5",
    "git log -n5": "git log --oneline -n5",
    "head -n": "head -n 20 README.md",
    "push dry run -n": "git push -n origin main",
    "grep for the flag": "grep -rn -- --no-verify docs/",
    "echo SKIP= as an argument": "echo SKIP=check",
    "other env prefix": "SKIPPED=1 MY_SKIP=1 ./scripts/check",
    "pre-commit run": "pre-commit run --all-files",
    "pre-commit install": "uvx pre-commit install --hook-type pre-commit --hook-type pre-push",
    "git config user": "git config user.name",
    "git config remote": "git config --get remote.origin.url",
    "read hooksPath": "git config core.hooksPath",
    "read hooksPath --get": "git config --global --get core.hooksPath",
    "list installed hooks": "ls -la .git/hooks",
    "the gate": "./scripts/check",
    "hash in a word": "curl -s https://example.com/page#top | head -n 3",
    "env assignment before git status": "env FOO=1 git status",
    "env -C before a plain commit": "env -C . git commit -m wip",
    "sudo -nu clustered before git status": "sudo -nu root git status",
    "stdbuf -oL is one word": "stdbuf -oL git status",
    "message quotes an env -C bypass": 'git commit -m "Deny env -C . git commit -n in the agent guard"',
}

# Denied only when LINTEL_OWNER is in the hook's own environment: each runs the git hooks or the gate.
INHERITED_OWNER_DENY = {
    "commit": "git commit -m wip",
    "push": "git push origin feature",
    "merge": "git merge main",
    "rebase": "git rebase main",
    "cherry-pick": "git cherry-pick abc123",
    "revert": "git revert HEAD",
    "am": "git am < fix.patch",
    "pull": "git pull --rebase",
    "git -C before commit": "git -C ../other commit -m wip",
    "full path git": "/usr/bin/git push",
    "after &&": "git add -A && git commit -m wip",
    "inside bash -c": "bash -c 'git push'",
    "env wrapper": "env -C . git commit -m wip",
    "the gate": "./scripts/check",
    "the gate --pre-push": "./scripts/check --pre-push",
    "the gate without ./": "scripts/check",
    "the gate by full path": "/repo/scripts/check",
    "the gate through bash": "bash scripts/check",
    "the gate after cd": "cd /repo && ./scripts/check",
    "the gate through pre-commit": "uvx pre-commit run --all-files",
    "the gate through prek": "prek run",
    "the gate through uv run": "uv run ./scripts/check",
    "bare pre-commit runs the hooks": "pre-commit",
    "bare uvx pre-commit": "uvx pre-commit",
    "bare prek": "prek",
    "pre-commit hook-impl": "pre-commit hook-impl --hook-type=pre-commit",
    "installed pre-commit hook run directly": ".git/hooks/pre-commit",
    "installed pre-push hook run directly": ".git/hooks/pre-push origin feature",
}
INHERITED_OWNER_ALLOW = {
    "status": "git status",
    "log": "git log -n 5",
    "diff": "git diff HEAD",
    "add": "git add -A",
    "fetch": "git fetch origin",
    "message names push": "git log --grep push",
    "tests only": "uv run pytest -q",
    "reads the gate": "cat scripts/check",
    "another package script": "npm run build",
    "installs the hooks": "uvx pre-commit install",
    "reads an installed hook": "cat .git/hooks/pre-commit",
}


def decide(command: str, owner_env: str | None = None) -> str:
    """The hook's decision; owner_env sets LINTEL_OWNER in the hook's own environment, as a shell export would."""
    event = {
        "session_id": "test",
        "transcript_path": "/dev/null",
        "cwd": "/repo",
        "permission_mode": "bypassPermissions",
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "test"},
        "tool_use_id": "toolu_test",
    }
    return run_hook(json.dumps(event), owner_env)


def run_hook(stdin: str, owner_env: str | None = None) -> str:
    # The owner runs this suite with LINTEL_OWNER=1 exported (their commit runs ./scripts/check), so every case
    # starts from an environment without it and adds it only where the case says so.
    env = {k: v for k, v in os.environ.items() if k != "LINTEL_OWNER"}
    if owner_env is not None:
        env["LINTEL_OWNER"] = owner_env
    run = subprocess.run(
        [sys.executable, "-I", str(HOOK)], input=stdin, capture_output=True, text=True, timeout=10, check=False, env=env
    )
    if run.returncode != 0:
        return f"exit {run.returncode}"
    if not run.stdout.strip():
        return "pass"
    decision = Decision.parse(json.loads(run.stdout))
    return decision.decision + "|" + decision.reason


class Decision(NamedTuple):
    decision: str
    reason: str

    @classmethod
    def parse(cls, output: object) -> "Decision":
        """Checks the output has the shape Claude Code reads as a PreToolUse decision."""
        spec = output.get("hookSpecificOutput") if isinstance(output, dict) else None
        if not (
            isinstance(spec, dict)
            and spec.get("hookEventName") == "PreToolUse"
            and spec.get("permissionDecision") in {"allow", "deny", "ask", "defer"}
            and isinstance(spec.get("permissionDecisionReason"), str)
        ):
            raise AssertionError(f"not a PreToolUse decision: {output!r}")
        return cls(spec["permissionDecision"], spec["permissionDecisionReason"])


class GuardBash(unittest.TestCase):
    def test_denies(self) -> None:
        for name, command in DENY.items():
            with self.subTest(name):
                self.assertTrue(decide(command).startswith("deny|"), command)

    def test_allows(self) -> None:
        for name, command in ALLOW.items():
            with self.subTest(name):
                self.assertEqual(decide(command), "pass", command)

    def test_reason_says_what_to_do_instead(self) -> None:
        reason = decide("git commit -n -m wip")
        for needed in ("./scripts/check", "LINTEL_OWNER=1", "AGENTS.md", "owner"):
            self.assertIn(needed, reason)

    def test_inherited_owner_reason_names_the_fix(self) -> None:
        reason = decide("git commit -m wip", owner_env="1")
        self.assertTrue(reason.startswith("deny|"), reason)
        for needed in ("inherited LINTEL_OWNER", "restart Claude without LINTEL_OWNER", "AGENTS.md#"):
            self.assertIn(needed, reason)

    def test_inherited_owner_denies_each_gated_command(self) -> None:
        for name, command in INHERITED_OWNER_DENY.items():
            with self.subTest(name):
                self.assertIn("inherited LINTEL_OWNER", decide(command, owner_env="1"), command)

    def test_gated_commands_pass_without_owner_env(self) -> None:
        for name, command in INHERITED_OWNER_DENY.items():
            with self.subTest(name):
                self.assertEqual(decide(command), "pass", command)

    def test_inherited_owner_allows_other_commands(self) -> None:
        for name, command in INHERITED_OWNER_ALLOW.items():
            with self.subTest(name):
                self.assertEqual(decide(command, owner_env="1"), "pass", command)

    def test_inherited_owner_counts_when_set_to_any_value(self) -> None:
        self.assertIn("inherited LINTEL_OWNER", decide("git push", owner_env=""))

    def test_inherited_owner_denies_unparseable_gated_command(self) -> None:
        for command in ('git commit -m "unterminated', './scripts/check "unterminated'):
            with self.subTest(command):
                self.assertIn("inherited LINTEL_OWNER", decide(command, owner_env="1"))
        self.assertEqual(decide('git status "unterminated', owner_env="1"), "pass")

    def test_bad_input_fails_closed(self) -> None:
        self.assertTrue(run_hook("not json").startswith("exit "))


if __name__ == "__main__":
    unittest.main()
