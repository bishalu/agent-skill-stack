"""Tests for scripts/gate/baseline.py against a throwaway git repo that uses this checkout's lintel rules.

    python3 -m pytest scripts/gate/baseline_test.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "baseline.py"
LINTEL = HERE.parent.parent / ".lint-config"
BASELINE = ".lintel-baseline.json"
UNUSED_VAR = "#!/usr/bin/env bash\nunused=1\n"
PARSE = "import json\n\n\ndef f(s):\n    return json.loads(s)\n"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def gate(repo: Path, *args: str, owner: bool = False) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "LINTEL_OWNER"}
    if owner:
        env["LINTEL_OWNER"] = "1"
    return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], cwd=repo, env=env,
                          capture_output=True, text=True, check=False)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    if not (LINTEL / "rules").is_dir():
        pytest.fail("lintel is missing. Run: git submodule update --init")
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "test@example.com")
    git(r, "config", "user.name", "test")
    (r / ".lint-config").symlink_to(LINTEL)
    (r / "sgconfig.yml").write_text("ruleDirs:\n  - .lint-config/rules\n")
    (r / "run.sh").write_text(UNUSED_VAR)
    (r / "load.py").write_text(PARSE)
    (r / "eval" / "fixture").mkdir(parents=True)
    (r / "eval" / "fixture" / "bait.py").write_text(PARSE)
    git(r, "add", "sgconfig.yml", "run.sh", "load.py", "eval/fixture/bait.py")
    assert gate(r, "write", owner=True).returncode == 0
    git(r, "add", BASELINE)
    git(r, "commit", "-q", "-m", "baseline")
    return r


def has_counts(repo: Path, expected: dict[str, dict[str, int]]) -> bool:
    return (repo / BASELINE).read_text() == json.dumps(expected, indent=1) + "\n"


def test_write_records_shellcheck_and_ast_grep_but_not_the_fixture(repo: Path) -> None:
    assert has_counts(repo, {"load.py": {"validate-external-data": 1}, "run.sh": {"SC2034": 1}})


def test_a_file_at_its_baseline_passes(repo: Path) -> None:
    assert gate(repo, "check", "run.sh", "load.py", "eval/fixture/bait.py").returncode == 0


def test_one_more_shellcheck_finding_fails_naming_file_rule_and_line(repo: Path) -> None:
    (repo / "run.sh").write_text(UNUSED_VAR + "other=2\n")
    out = gate(repo, "check", "run.sh")
    assert out.returncode == 1
    assert "run.sh: SC2034 1 -> 2 (lines 2, 3)" in out.stdout
    assert "AGENTS.md#baselines" in out.stdout


def test_one_more_ast_grep_finding_fails(repo: Path) -> None:
    (repo / "load.py").write_text(PARSE + "\n\ndef g(s):\n    return json.loads(s)\n")
    out = gate(repo, "check", "load.py")
    assert out.returncode == 1
    assert "load.py: validate-external-data 1 -> 2" in out.stdout


def test_a_new_file_with_a_finding_fails(repo: Path) -> None:
    (repo / "new.sh").write_text(UNUSED_VAR)
    assert gate(repo, "check", "new.sh").returncode == 1


def test_one_fewer_asks_for_prune_and_prune_shrinks_the_baseline(repo: Path) -> None:
    (repo / "run.sh").write_text("#!/usr/bin/env bash\necho ok\n")
    out = gate(repo, "check", "run.sh")
    assert out.returncode == 1
    assert "baseline.py prune run.sh" in out.stdout
    assert gate(repo, "prune", "run.sh").returncode == 0
    assert has_counts(repo, {"load.py": {"validate-external-data": 1}})
    assert gate(repo, "check", "run.sh").returncode == 0


def test_guard_refuses_a_grown_baseline_without_the_owner(repo: Path) -> None:
    (repo / BASELINE).write_text(json.dumps({"load.py": {"validate-external-data": 2}, "run.sh": {"SC2034": 1}}))
    git(repo, "add", BASELINE)
    git(repo, "commit", "-q", "-m", "raise")
    out = gate(repo, "guard", "--base", "HEAD~1", "--head", "HEAD")
    assert out.returncode == 1
    assert "load.py: validate-external-data 1 -> 2" in out.stdout
    assert gate(repo, "guard", "--base", "HEAD~1", "--head", "HEAD", owner=True).returncode == 0


def test_guard_refuses_a_deleted_baseline(repo: Path) -> None:
    git(repo, "rm", "-q", BASELINE)
    git(repo, "commit", "-q", "-m", "drop")
    out = gate(repo, "guard", "--base", "HEAD~1", "--head", "HEAD")
    assert out.returncode == 1
    assert "was deleted" in out.stdout


def test_write_needs_the_owner(repo: Path) -> None:
    assert gate(repo, "write").returncode == 1


def test_a_malformed_baseline_says_how_to_restore_it(repo: Path) -> None:
    (repo / BASELINE).write_text('{"run.sh": ["SC2034"]}')
    out = gate(repo, "check", "run.sh")
    assert out.returncode != 0
    assert f"git checkout HEAD -- {BASELINE}" in out.stderr + out.stdout


def test_an_extensionless_script_with_a_shell_shebang_is_shellchecked(repo: Path) -> None:
    (repo / "tool").write_text(UNUSED_VAR)
    out = gate(repo, "check", "tool")
    assert out.returncode == 1
    assert "tool: SC2034 0 -> 1" in out.stdout
