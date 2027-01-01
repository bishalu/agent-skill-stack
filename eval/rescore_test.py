"""Tests for eval/rescore.py: a rescore never changes the stored result it reads.

Run: uv run --with pytest pytest -q eval/rescore_test.py

The result files under eval/results/ are evidence, so rescore.py prints by default and
writes only to an explicit --out that is not a stored run. The fixtures are synthetic corpus
and results files in a temp directory; the last tests read the committed runs. No session runs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESCORE = HERE / "rescore.py"
RESULTS = HERE / "results"
CORRECTED = RESULTS / "corrected-scores.json"

CORPUS = [
    # A required skill the stored run did not fire: the stored "pass" is stale and the rescore fails it.
    {"id": "needs-tdd", "owner_any": ["ce-work"], "require": ["tdd"]},
    {"id": "plain-work", "owner_any": ["ce-work"]},
]


def stored_run(fired, passed=True):
    return {"fired": fired, "owners_fired": ["ce-work"], "duplicate_owner": False, "owner_ok": True,
            "missing_support": [], "forbidden_fired": [], "unexpected": [], "pass": passed, "error": None}


def result(case_id, runs):
    return {"id": case_id, "tags": [], "prompt": "p", "passed": sum(r["pass"] for r in runs),
            "runs": len(runs), "duplicate_owner_runs": 0, "runs_detail": runs}


def write_fixture(tmp_path):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("".join(json.dumps(c) + "\n" for c in CORPUS))
    agg = {"ranAt": "2026-01-01T00:00:00", "passRate": 1.0, "duplicateOwnerRuns": 0, "results": [
        result("needs-tdd", [stored_run(["ce-work"]), stored_run(["ce-work", "tdd"])]),
        result("plain-work", [stored_run(["ce-work"])]),
        # Removed from the corpus since this run was stored.
        result("retired-case", [stored_run(["ce-plan"], passed=False)]),
    ]}
    stored = tmp_path / "run.json"
    stored.write_text(json.dumps(agg, indent=2))
    return stored, corpus


def rescore(*args):
    return subprocess.run([sys.executable, str(RESCORE), *map(str, args)], capture_output=True, text=True)


def test_default_prints_the_rescore_and_leaves_the_stored_file_byte_identical(tmp_path):
    stored, corpus = write_fixture(tmp_path)
    before, mtime = stored.read_bytes(), stored.stat().st_mtime_ns
    p = rescore(stored, corpus)
    assert p.returncode == 0, p.stderr
    assert "FAIL 1/2  needs-tdd" in p.stdout
    assert "pass 2/3 = 67%" in p.stdout
    assert stored.read_bytes() == before
    assert stored.stat().st_mtime_ns == mtime
    assert sorted(os.listdir(tmp_path)) == ["corpus.jsonl", "run.json"]


def test_out_writes_the_rescore_to_another_path_and_not_the_input(tmp_path):
    stored, corpus = write_fixture(tmp_path)
    before = stored.read_bytes()
    out = tmp_path / "rescored" / "run.json"
    p = rescore(stored, corpus, "--out", out)
    assert p.returncode == 0, p.stderr
    assert stored.read_bytes() == before
    agg = json.loads(out.read_text())
    assert agg["passRate"] == round(2 / 3, 3)
    tdd = next(r for r in agg["results"] if r["id"] == "needs-tdd")
    assert tdd["passed"] == 1
    assert tdd["runs_detail"][0]["missing_support"] == ["tdd"]


def test_out_equal_to_the_input_is_refused_and_nothing_is_written(tmp_path):
    stored, corpus = write_fixture(tmp_path)
    before = stored.read_bytes()
    os.symlink(stored, tmp_path / "alias.json")
    os.link(stored, tmp_path / "hard.json")
    for same in (stored, tmp_path / "." / "run.json", tmp_path / "alias.json", tmp_path / "hard.json"):
        p = rescore(stored, corpus, "--out", same)
        assert p.returncode == 2, (same, p.stdout, p.stderr)
        assert "refusing" in p.stderr
        assert stored.read_bytes() == before


def test_a_retired_case_is_named_left_out_of_the_totals_and_keeps_its_stored_scores(tmp_path):
    stored, corpus = write_fixture(tmp_path)
    out = tmp_path / "out.json"
    p = rescore(stored, corpus, "--out", out)
    assert p.returncode == 0, p.stderr
    assert "retired, not rescored: retired-case" in p.stdout
    assert "retired-case" not in p.stdout.split("retired, not rescored")[0]
    assert "pass 2/3" in p.stdout   # 3 live runs; the retired case's run is not counted
    original = json.loads(stored.read_text())
    keep = lambda agg: next(r for r in agg["results"] if r["id"] == "retired-case")
    assert keep(json.loads(out.read_text())) == keep(original)


# ---------------------------------------------------------------- the stricter pass rule

def one_run(tmp_path, case, **run):
    """A corpus and a stored run of one session, first scored as a pass."""
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(json.dumps({"id": "only", **case}) + "\n")
    stored = tmp_path / "run.json"
    session = {**stored_run([]), "owners_fired": [], **run}
    stored.write_text(json.dumps({"ranAt": "2026-01-01T00:00:00", "results": [result("only", [session])]}))
    return stored, corpus


def both_ways(stored, corpus):
    """The printed output of scoring against the corpus, and of scoring as recorded."""
    runs = [rescore(stored, corpus), rescore("--as-recorded", stored)]
    assert [p.returncode for p in runs] == [0, 0], [p.stderr for p in runs]
    return [p.stdout for p in runs]


def test_a_stored_error_is_a_failure_even_when_it_says_success(tmp_path):
    for error, status in (("timeout", "timeout"), ("success", "api_error")):
        now, recorded = both_ways(*one_run(tmp_path, {"expect_no_owner": True}, error=error))
        assert "pass 0/1" in now
        assert "1/1 -> 0/1" in recorded
        assert f"status: {status}" in now
        assert f"status: {status}" in recorded


def test_a_stored_status_other_than_ok_is_a_failure(tmp_path):
    now, recorded = both_ways(*one_run(tmp_path, {"expect_no_owner": True}, status="no_result"))
    assert "status: no_result" in now
    assert "status: no_result" in recorded


def test_an_unexpected_skill_fails_and_is_named(tmp_path):
    now, recorded = both_ways(*one_run(tmp_path, {"owner_any": ["ce-work"]}, fired=["ce-work", "surprise"],
                                       unexpected=["surprise"]))
    assert "pass 0/1" in now
    assert "unexpected: surprise" in now
    assert "only run1: unexpected: surprise" in recorded


def test_an_owner_the_old_scorer_did_not_know_counts_as_a_duplicate(tmp_path):
    case = {"owner_any": ["ce-debug"], "allow": ["ce-optimize"]}
    now, recorded = both_ways(*one_run(tmp_path, case, fired=["ce-debug", "ce-optimize"]))
    assert "duplicate-owner runs 1" in now
    assert "only run1: duplicate owner" in recorded


def test_old_bare_names_and_full_ids_score_the_same(tmp_path):
    case = {"owner_any": ["ce-work"], "require": ["differential-review"]}
    for fired in (["ce-work", "differential-review"],
                  ["compound-engineering:ce-work", "differential-review:differential-review"]):
        now, recorded = both_ways(*one_run(tmp_path, case, fired=fired))
        assert "pass 1/1" in now
        assert "1/1 -> 1/1" in recorded


def test_as_recorded_ignores_later_edits_to_a_case(tmp_path):
    stored, corpus = write_fixture(tmp_path)
    assert "pass 2/3" in rescore(stored, corpus).stdout      # needs-tdd requires tdd now
    assert "3/4 -> 3/4" in rescore("--as-recorded", stored).stdout   # it did not when this ran


def test_out_refuses_any_stored_run_and_may_replace_an_earlier_rescore(tmp_path):
    stored, corpus = write_fixture(tmp_path)
    other = tmp_path / "other-run.json"
    other.write_bytes(stored.read_bytes())
    for args in ((stored, corpus), ("--as-recorded", stored)):
        for target in (other, corpus):
            before = target.read_bytes()
            p = rescore(*args, "--out", target)
            assert p.returncode == 2
            assert "refusing" in p.stderr
            assert target.read_bytes() == before
        out = tmp_path / "out.json"
        assert [rescore(*args, "--out", out).returncode for _ in range(2)] == [0, 0]


# ---------------------------------------------------------------- the committed scores

def test_the_committed_corrected_scores_match_the_stored_runs(tmp_path):
    names = [line.split('"')[3] for line in CORRECTED.read_text().splitlines() if line.strip().startswith('"file":')]
    stored = [RESULTS / n for n in names]
    before = [p.read_bytes() for p in stored]
    out = tmp_path / "scores.json"
    p = rescore("--as-recorded", *stored, "--out", out)
    assert p.returncode == 0, p.stderr
    assert out.read_text() == CORRECTED.read_text()
    assert [p.read_bytes() for p in stored] == before


def test_the_table_in_routing_eval_shows_the_original_and_corrected_scores():
    rows = [line.split("|") for line in (HERE.parent / "ROUTING-EVAL.md").read_text().splitlines()]
    table = {tuple(c.split()[0] for c in r[2:5]) for r in rows if len(r) == 7 and r[2].strip().isdigit()}
    sweeps = ("final-corpus", "final-heldout", "reconsolidation-corpus", "reconsolidation-heldout")
    printed = rescore("--as-recorded", *(RESULTS / f"{s}.json" for s in sweeps)).stdout
    scores = [line.split()[1:4:2] for line in printed.splitlines() if " -> " in line]
    assert table == {(old.split("/")[1], old.split("/")[0], new.split("/")[0]) for old, new in scores}
    assert table == {("52", "52", "50"), ("44", "44", "39"), ("41", "39", "39"), ("32", "31", "29")}
