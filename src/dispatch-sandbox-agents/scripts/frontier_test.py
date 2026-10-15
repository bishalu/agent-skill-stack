"""Tests for frontier.py against tickets in the exact /to-tickets local format.

Run: uv run --with pytest pytest -q src/dispatch-sandbox-agents/scripts/frontier_test.py

`fixture/submission-review/issues/` is a four-ticket set covering every bucket: one
done, one ready, one waiting on an unfinished blocker, and one whose agent recorded
`## Blockers`. The mutating cases copy it to a temp directory first.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "frontier.py"
FIXTURE = HERE / "fixture" / "submission-review"


def _load():
    spec = importlib.util.spec_from_file_location("frontier", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["frontier"] = mod
    spec.loader.exec_module(mod)
    return mod


frontier = _load()


def buckets(path):
    out = frontier.frontier(frontier.issues_dir(str(path)))
    return {k: [t["n"] for t in out[k]] for k in ("ready", "blocked", "done")}


@pytest.fixture
def project(tmp_path):
    dest = tmp_path / "submission-review"
    shutil.copytree(FIXTURE, dest)
    return dest


def test_the_four_buckets_of_the_fixture():
    assert buckets(FIXTURE) == {"ready": [2], "blocked": [3, 4], "done": [1]}


def test_a_ready_ticket_carries_what_the_prompt_needs():
    ready = frontier.frontier(frontier.issues_dir(str(FIXTURE)))["ready"][0]
    assert ready["title"] == "Ingest a submission"
    assert ready["slug"] == "ingest-a-submission"
    assert ready["blocked_by"] == [1] and ready["waiting_on"] == []
    assert Path(ready["path"]).name == "02-ingest-a-submission.md"


def test_blocked_by_a_title_resolves_to_a_number():
    """04 names its blocker by title, the other form /to-tickets allows."""
    four = [t for t in frontier.frontier(frontier.issues_dir(str(FIXTURE)))["blocked"]
            if t["n"] == 4][0]
    assert four["blocked_by"] == [1]
    assert four["waiting_on"] == []          # ticket 01 is done
    assert four["blockers_recorded"] is True  # so only the ## Blockers section holds it


def test_recorded_blockers_keep_a_ticket_out_of_ready(project):
    four = project / "issues" / "04-expose-the-status-endpoint.md"
    four.write_text(four.read_text().split("## Blockers")[0])
    assert buckets(project) == {"ready": [2, 4], "blocked": [3], "done": [1]}


def test_finishing_a_ticket_opens_the_frontier(project):
    two = project / "issues" / "02-ingest-a-submission.md"
    two.write_text(two.read_text().replace("**Status:** ready-for-agent",
                                           "**Status:** done"))
    assert buckets(project) == {"ready": [3], "blocked": [4], "done": [1, 2]}


def test_the_directory_is_found_from_above_and_from_inside(project, tmp_path):
    scratch = tmp_path / "repo" / ".scratch"
    scratch.mkdir(parents=True)
    shutil.copytree(project, scratch / "submission-review")
    for start in (tmp_path / "repo", scratch / "submission-review",
                  scratch / "submission-review" / "issues"):
        assert buckets(start)["ready"] == [2]


def test_a_directory_with_no_tickets_exits_with_a_message(tmp_path):
    with pytest.raises(SystemExit) as e:
        frontier.issues_dir(str(tmp_path))
    assert "NN-<slug>.md" in str(e.value)


def test_the_cli_prints_json():
    out = subprocess.run([sys.executable, str(SCRIPT), str(FIXTURE)],
                         capture_output=True, text=True, check=True)
    assert [t["n"] for t in json.loads(out.stdout)["ready"]] == [2]


# ------------------------------------------- what a set written by several agents does


def write(issues, n, slug, title, blocked_by, status="ready-for-agent", extra=""):
    (issues / f"{n:02d}-{slug}.md").write_text(
        f"# {n:02d}: {title}\n\n**What to build:** something demoable.\n\n"
        f"**Blocked by:**{blocked_by}\n\n**Status:** {status}\n\n- [ ] It works\n{extra}")


@pytest.fixture
def issues(tmp_path):
    d = tmp_path / "set" / "issues"
    d.mkdir(parents=True)
    return d


def test_an_empty_blocked_by_does_not_absorb_the_next_line(issues):
    write(issues, 1, "settle-the-format", "Settle the format", " None")
    write(issues, 2, "use-the-format", "Use the format", "",
          extra="- [ ] Agrees with 01's output format\n")
    out = buckets(issues)
    assert out["ready"] == [1, 2], "a label left blank is no blockers, not the next line"


def test_a_digit_inside_a_word_is_not_a_ticket_number(issues):
    write(issues, 1, "build-the-client", "Build the client", " None", status="done")
    write(issues, 2, "add-oauth2", "Add OAuth2", " None")
    write(issues, 3, "roll-it-out", "Roll it out", " 01 (needs the v2 OAuth2 client)")
    out = frontier.frontier(frontier.issues_dir(str(issues)))
    three = [t for t in out["ready"] if t["n"] == 3][0]
    assert three["blocked_by"] == [1] and three["unresolved_blockers"] == []


def test_a_blocker_number_with_no_ticket_is_reported_not_dropped(issues):
    write(issues, 1, "first", "First", " None", status="done")
    write(issues, 2, "second", "Second", " 01, 99")
    out = frontier.frontier(frontier.issues_dir(str(issues)))
    assert [t["n"] for t in out["ready"]] == []
    two = out["blocked"][0]
    assert two["blocked_by"] == [1] and two["unresolved_blockers"] == ["99"]


def test_several_blockers_narrow_to_the_unfinished_ones(issues):
    write(issues, 1, "first", "First", " None", status="done")
    write(issues, 2, "second", "Second", " None")
    write(issues, 3, "third", "Third", " 01, 02")
    three = [t for t in frontier.frontier(frontier.issues_dir(str(issues)))["blocked"]
             if t["n"] == 3][0]
    assert three["blocked_by"] == [1, 2] and three["waiting_on"] == [2]


def test_a_title_reference_that_matches_nothing_is_reported(issues):
    write(issues, 1, "first", "First", " None", status="done")
    write(issues, 2, "second", "Second", " the design review in the other repo")
    two = frontier.frontier(frontier.issues_dir(str(issues)))["blocked"][0]
    assert two["unresolved_blockers"] == ["the design review in the other repo"]


def test_numbers_outrank_a_title_that_happens_to_appear(issues):
    write(issues, 1, "notify", "Notify the reviewer", " None")
    write(issues, 2, "notify-escalations", "Notify the reviewer about escalations", " None",
          status="done")
    write(issues, 3, "follow-up", "Follow up", " 02: Notify the reviewer about escalations")
    three = [t for t in frontier.frontier(frontier.issues_dir(str(issues)))["ready"]
             if t["n"] == 3][0]
    assert three["blocked_by"] == [2], "ticket 01's title is a substring, not a blocker"


def test_two_files_with_the_same_number_stop_the_run(issues):
    write(issues, 2, "one-way", "One way", " None")
    (issues / "02-another-way.md").write_text("# 02: Another way\n\n**Status:** ready\n")
    with pytest.raises(SystemExit) as e:
        frontier.frontier(frontier.issues_dir(str(issues)))
    assert "would be lost" in str(e.value)
