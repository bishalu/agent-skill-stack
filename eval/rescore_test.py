"""Tests for eval/rescore.py: a rescore never changes the stored result it reads.

Run: uv run --with pytest pytest -q eval/rescore_test.py

The result files under eval/results/ are evidence, so rescore.py prints by default and
writes only to an explicit --out that is not the file it read. Every fixture here is a
synthetic corpus and results file in a temp directory; no session runs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESCORE = HERE / "rescore.py"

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
