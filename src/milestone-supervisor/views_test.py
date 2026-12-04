"""Tests for views.py: the derived views over the committed ledgers and the evidence bundles.

Run: uv run --with pytest --with duckdb pytest -q src/milestone-supervisor/views_test.py

Every fixture is built in a temp dir. Nothing reads a live project, and every synthetic
milestone number and bundle name is deliberately out of the real range (milestone 900+,
bundles named "9xx-synthetic-...") so no later reader mistakes a fixture for a real run.
The one exception is the corpus test at the end, which is skipped unless the caller points
VIEWS_TEST_CORPUS at a *copy* of a real project.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
VIEWS = HERE / "views.py"


def _load():
    spec = importlib.util.spec_from_file_location("views", VIEWS)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["views"] = mod
    spec.loader.exec_module(mod)
    return mod


views = _load()

duckdb = pytest.importorskip("duckdb", reason="the views need duckdb; the unavailable path has its own test")


# ---------------------------------------------------------------- helpers


def make_project(tmp_path: Path, name: str = "proj") -> Path:
    root = tmp_path / name
    (root / ".milestones").mkdir(parents=True)
    (root / "logs" / "milestones" / "evidence").mkdir(parents=True)
    return root


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def step(index, name, status="pass", exit_code=0, kind="static", duration_ms=1000, log=None,
         environment=None, environment_status=None, sandbox_only=False, failure_signature=None):
    return {"index": index, "name": name, "kind": kind, "command": ["true"],
            "sandbox_only": sandbox_only, "status": status, "exit": exit_code,
            "duration_ms": duration_ms, "log": log, "log_sha256": None,
            "environment": environment, "environment_status": environment_status,
            "failure_signature": failure_signature}


def bundle(root: Path, name: str, *, milestone="900", produced_by="integrate", dirty=False,
           tree="t" * 40, gate_content_hash="g" * 64, definition_hash="d" * 64, verdict="pass",
           exit_code=0, failed_step=None, selected=None, steps=None, started_at="2026-09-17T10:00:00-05:00",
           finished_at="2026-09-17T10:10:00-05:00", counts=None, environment=None, where="sandbox-integration",
           drop: tuple[str, ...] = ()) -> Path:
    steps = steps if steps is not None else [step(1, "setup"), step(2, "engine-suite", kind="replay")]
    d = root / "logs" / "milestones" / "evidence" / name
    d.mkdir(parents=True, exist_ok=True)
    ev = {"schema": 1, "milestone": milestone, "where": where, "produced_by": produced_by,
          "dirty": dirty, "tree": tree, "sha": "s" * 40, "gate_content_hash": gate_content_hash,
          "gate_content_paths": [], "definition_hash": definition_hash, "verdict": verdict,
          "exit": exit_code, "failed_step": failed_step, "selected": selected,
          "started_at": started_at, "finished_at": finished_at,
          "counts": counts if counts is not None else {},
          "environment": environment, "seed_kept": False, "sandbox": None, "setup": "yes",
          "env": None, "timeout": 3600, "ports": None, "steps": steps}
    for k in drop:
        ev.pop(k, None)
    (d / "evidence.json").write_text(json.dumps(ev))
    return d


def ledger_rows_for(root: Path, name: str, source: str = "sealed") -> list[dict]:
    """The gate-step rows U4 would project for a bundle already written by bundle()."""
    ev = json.loads((root / "logs" / "milestones" / "evidence" / name / "evidence.json").read_text())
    rel = "logs/milestones/evidence/" + name
    rows = []
    for s in ev.get("steps") or []:
        facts = s.get("environment") or {}
        env = {"source": "probe" if facts else "none",
               "status": s.get("environment_status") or ("recorded" if facts else "unknown"),
               "facts": facts}
        rows.append({"schema": 1, "kind": "gate-step", "source": source,
                     "id": "%s#%s#%s" % (rel, s["index"], source), "bundle": rel, "seal": None,
                     "milestone": ev.get("milestone"), "where": ev.get("where"),
                     "produced_by": ev.get("produced_by"), "sha": ev.get("sha"), "tree": ev.get("tree"),
                     "definition_hash": ev.get("definition_hash"),
                     "gate_content_hash": ev.get("gate_content_hash"),
                     "run_verdict": ev.get("verdict"), "run_exit": ev.get("exit"),
                     "run_started_at": ev.get("started_at"), "run_finished_at": ev.get("finished_at"),
                     "at": ev.get("finished_at"), "step_index": s["index"], "step": s["name"],
                     "step_kind": s.get("kind"), "sandbox_only": bool(s.get("sandbox_only")),
                     "status": s.get("status"), "exit": s.get("exit"), "duration_ms": s.get("duration_ms"),
                     "log": s.get("log"), "log_sha256": s.get("log_sha256"), "log_verified": None,
                     "failure_signature": s.get("failure_signature"), "environment": env})
    return rows


def seal_bundles(root: Path, names: list[str], source: str = "sealed") -> None:
    rows: list[dict] = []
    for n in names:
        rows.extend(ledger_rows_for(root, n, source))
    for i, r in enumerate(rows, 1):
        r["seq"] = i
        r["written_at"] = "2026-09-17T10:20:00-05:00"
        r["written_by"] = "driver"
    write_jsonl(root / ".milestones" / "gate-steps.jsonl", rows)


def run(root: Path, *args: str, python: str | None = None, env: dict | None = None):
    cmd = [python or sys.executable, str(VIEWS), "--root", str(root), *args]
    e = dict(os.environ)
    e.pop("PYTHONPATH", None)
    if env:
        e.update(env)
    p = subprocess.run(cmd, capture_output=True, text=True, env=e)
    return p


def view(root: Path, *args: str) -> dict:
    p = run(root, *args)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def compare_row(out: dict, step_name: str) -> dict:
    rows = [r for r in out["rows"] if r["step"] == step_name]
    assert len(rows) == 1, f"{step_name}: {rows}"
    return rows[0]


# ---------------------------------------------------------------- the comparison layers


def test_identical_layer_disagreement_is_suspected_nondeterminism(tmp_path):
    """Same tree, same gate content, same recorded environment, different outcomes."""
    root = make_project(tmp_path)
    env = {"python": "3.11.9", "node": "20.11.0"}
    for name, status in (("900-synthetic-a", "pass"), ("900-synthetic-b", "fail")):
        bundle(root, name, verdict=status, exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "engine-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["900-synthetic-a", "900-synthetic-b"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["layer"] == "identical"
    assert row["verdict"] == "suspected-nondeterminism"
    assert row["reach"]["executed"] == 2
    assert len(row["gate_content_hash"]) == 1 and len(row["tree"]) == 1


def test_environment_moved_disagreement_is_environment_associated(tmp_path):
    """The incident pair's shape: same tree and gate content, the environment digest moved."""
    root = make_project(tmp_path)
    for name, status, env in (("901-synthetic-a", "pass", {"python": "3.11.9"}),
                              ("901-synthetic-b", "fail", {"python": "3.12.2"})):
        bundle(root, name, verdict=status, exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "component-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["901-synthetic-a", "901-synthetic-b"])
    row = compare_row(view(root, "compare"), "component-suite")
    assert row["layer"] == "same code, environment moved"
    assert row["verdict"] == "environment-associated"
    assert row["verdict"] != "suspected-nondeterminism"


def test_agreeing_pair_answers_repeat(tmp_path):
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    for name in ("902-synthetic-a", "902-synthetic-b"):
        bundle(root, name, steps=[step(1, "setup"),
                                  step(2, "engine-suite", environment=env, environment_status="recorded")])
    seal_bundles(root, ["902-synthetic-a", "902-synthetic-b"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["layer"] == "identical"
    assert row["verdict"] == "repeat"


def test_same_gate_different_code_is_step_history_not_a_flake_claim(tmp_path):
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    bundle(root, "903-synthetic-a", tree="a" * 40,
           steps=[step(1, "setup"), step(2, "engine-suite", environment=env, environment_status="recorded")])
    bundle(root, "903-synthetic-b", tree="b" * 40, verdict="fail", exit_code=1,
           steps=[step(1, "setup"), step(2, "engine-suite", status="fail", exit_code=1,
                                         environment=env, environment_status="recorded")])
    seal_bundles(root, ["903-synthetic-a", "903-synthetic-b"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["layer"] == "same gate, different code"
    assert row["verdict"] == "step-history"
    assert row["pass_rate"] == {"passed": 1, "executed": 2}


def test_censored_step_is_excluded_and_reported_as_reach(tmp_path):
    """R16: a step the run never reached is a reach count, never a nondeterminism verdict."""
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    bundle(root, "904-synthetic-a",
           steps=[step(1, "setup"), step(2, "engine-suite", environment=env, environment_status="recorded")])
    bundle(root, "904-synthetic-b", verdict="fail", exit_code=1, failed_step="setup",
           steps=[step(1, "setup", status="fail", exit_code=1),
                  step(2, "engine-suite", status="not run: censored", exit_code=None,
                       environment=env, environment_status="recorded")])
    seal_bundles(root, ["904-synthetic-a", "904-synthetic-b"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["reach"] == {"executed": 1, "censored": 1, "not_selected": 0, "sandbox_only": 0,
                            "deadline_not_run": 0, "not_admitted": 0, "not_run_unclassified": 0,
                            "total": 2}
    assert row["verdict"] == "insufficient-reach"
    assert row["verdict"] != "suspected-nondeterminism"


def test_mutate_and_dirty_bundles_are_excluded(tmp_path):
    """R15: only bundles that tested the same bytes are compared."""
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    bundle(root, "905-synthetic-gate", produced_by="gate", where="sandbox",
           steps=[step(1, "setup"), step(2, "engine-suite", environment=env, environment_status="recorded")])
    bundle(root, "905-synthetic-mutate", produced_by="mutate", where="host-mutate", verdict="fail", exit_code=1,
           steps=[step(1, "setup"), step(2, "engine-suite", status="fail", exit_code=1,
                                         environment=env, environment_status="recorded")])
    bundle(root, "905-synthetic-dirty", produced_by="integrate", dirty=True, verdict="fail", exit_code=1,
           steps=[step(1, "setup"), step(2, "engine-suite", status="fail", exit_code=1,
                                         environment=env, environment_status="recorded")])
    bundle(root, "905-synthetic-check", produced_by="check", where="local",
           steps=[step(1, "setup"), step(2, "engine-suite", environment=env, environment_status="recorded")])
    seal_bundles(root, ["905-synthetic-gate", "905-synthetic-mutate", "905-synthetic-dirty",
                        "905-synthetic-check"])
    out = view(root, "compare")
    row = compare_row(out, "engine-suite")
    assert row["reach"]["total"] == 1
    assert row["verdict"] == "first-observation"
    assert out["excluded"]["produced_by"] == 2
    assert out["excluded"]["dirty"] == 1


def test_no_gate_content_hash_and_no_definition_hash_answers_unknown(tmp_path):
    """With neither identity there is nothing to settle the gate on."""
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    for name, status in (("906-synthetic-a", "pass"), ("906-synthetic-b", "fail")):
        bundle(root, name, gate_content_hash=None, definition_hash=None, verdict=status,
               exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "engine-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["906-synthetic-a", "906-synthetic-b"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["layer"] == "no data"
    assert row["verdict"] == "unknown"
    assert row["reason"] == "missing-identity"
    assert row["gate_identity"] is None


# -- the definition_hash fallback, for the bundles sealed before gate_content_hash existed


def test_pre_u1_pair_reaches_the_environment_moved_layer_on_the_definition_hash_fallback(tmp_path):
    """Neither side has a gate_content_hash, both share a definition_hash: same gate, certainly.
    definition_hash splits runs that ran the same gate, so sharing one can only ever group runs
    gate content would also have grouped."""
    root = make_project(tmp_path)
    for name, status, env in (("932-synthetic-a", "pass", {"playwright": "1.47.0"}),
                              ("932-synthetic-b", "fail", {"playwright": "1.48.1"})):
        bundle(root, name, gate_content_hash=None, definition_hash="d" * 64, verdict=status,
               exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "component-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["932-synthetic-a", "932-synthetic-b"])
    out = view(root, "compare")
    row = compare_row(out, "component-suite")
    assert row["layer"] == "same code, environment moved"
    assert row["verdict"] == "environment-associated"
    assert row["gate_identity"] == "definition-hash-fallback"
    assert all(p["gate_identity"] == "definition-hash-fallback" for p in row["pairs"])
    q = view(root, "data-quality")
    assert q["comparison_identity"]["definition-hash-fallback"] == 2
    assert q["comparison_identity"]["content-hash"] == 0


def test_unequal_definition_hash_does_not_reach_a_comparison_layer(tmp_path):
    root = make_project(tmp_path)
    for name, status, dh, env in (("933-synthetic-a", "pass", "a" * 64, {"playwright": "1.47.0"}),
                                  ("933-synthetic-b", "fail", "b" * 64, {"playwright": "1.48.1"})):
        bundle(root, name, gate_content_hash=None, definition_hash=dh, verdict=status,
               exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "component-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["933-synthetic-a", "933-synthetic-b"])
    row = compare_row(view(root, "compare"), "component-suite")
    assert row["layer"] == "no data"
    assert row["verdict"] == "unknown"
    assert row["reason"] == "different-gate"


def test_the_fallback_does_not_fire_when_only_one_side_has_a_gate_content_hash(tmp_path):
    """The two hashes are never mixed across a pair."""
    root = make_project(tmp_path)
    for name, status, gch in (("934-synthetic-a", "pass", "g" * 64),
                              ("934-synthetic-b", "fail", None)):
        bundle(root, name, gate_content_hash=gch, definition_hash="d" * 64, verdict=status,
               exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "component-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment={"playwright": "1.47.0" if gch else "1.48.1"},
                                            environment_status="recorded")])
    seal_bundles(root, ["934-synthetic-a", "934-synthetic-b"])
    row = compare_row(view(root, "compare"), "component-suite")
    assert row["layer"] == "no data"
    assert row["verdict"] == "unknown"
    assert row["reason"] == "missing-identity"
    assert row["gate_identity"] is None


def test_a_disagreement_is_not_buried_by_an_agreeing_pair_at_a_tighter_layer(tmp_path):
    """The live corpus's exact shape: one same-tree pair repeats under an identical environment
    while a second same-tree pair disagrees with the environment moved. The tightest-layer rule
    makes the row answer `repeat`; the disagreement must still be impossible to miss."""
    root = make_project(tmp_path)
    same = {"pnpm": "12.4.1"}
    spec = (("936-synthetic-quiet-a", "pass", same, "q" * 40),
            ("936-synthetic-quiet-b", "pass", same, "q" * 40),
            ("936-synthetic-incident-a", "pass", {"pnpm": "12.4.1"}, "i" * 40),
            ("936-synthetic-incident-b", "fail", {"pnpm": "12.4.2"}, "i" * 40))
    for name, status, env, tree in spec:
        bundle(root, name, tree=tree, gate_content_hash=None, definition_hash="d" * 64,
               verdict=status, exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "component-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, [s[0] for s in spec])
    out = view(root, "compare")
    row = compare_row(out, "component-suite")
    # A group row reports its most severe finding, with a count. Tightest-layer answers one pair
    # and is wrong for summarising a group: it made this row read `repeat` while the one
    # disagreement that mattered sat only in a side list.
    assert row["layer"] == "same code, environment moved"
    assert row["verdict"] == "environment-associated"
    assert row["verdict_count"] == 1
    assert row["verdict_counts"]["repeat"] == 1
    assert row["verdict_counts"]["environment-associated"] == 1
    # KTD2's tightest-layer answer is still carried, under its own name
    assert row["tightest"]["layer"] == "identical"
    assert row["tightest"]["verdict"] == "repeat"
    # and the disagreement one layer out is still reported, named for what it is
    assert len(row["disagreements"]) == 1
    d = row["disagreements"][0]
    assert d["layer"] == "same code, environment moved"
    assert d["verdict"] == "environment-associated"
    assert "incident" in d["a"] and "incident" in d["b"]
    top = [x for x in out["disagreements"] if x["step"] == "component-suite"]
    assert len(top) == 1 and top[0]["verdict"] == "environment-associated"
    # an agreeing pair is never listed as a disagreement
    assert all(p["verdict"] == "repeat" for p in row["pairs"]
               if p["agree"] and p["layer"] == "identical")


def test_a_group_row_carries_its_most_severe_finding_in_the_stated_order(tmp_path):
    """Severity: suspected-nondeterminism, environment-associated, step-history, repeat, then the
    no-data answers. A cross-tree pair outranks an identical-layer repeat; a same-environment
    disagreement outranks everything."""
    root = make_project(tmp_path)
    env = {"node": "20.11.0"}
    spec = (("937-synthetic-a", "pass", "a" * 40), ("937-synthetic-b", "pass", "a" * 40),
            ("937-synthetic-c", "pass", "c" * 40))
    for name, status, tree in spec:
        bundle(root, name, tree=tree, steps=[step(1, "setup"), step(2, "engine-suite", status=status,
                                                                      environment=env, environment_status="recorded")])
    seal_bundles(root, [s[0] for s in spec])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["verdict"] == "step-history" and row["layer"] == "same gate, different code"
    assert row["verdict_count"] == 2
    assert row["tightest"]["verdict"] == "repeat"
    # a same-environment disagreement on the repeated tree now outranks the history
    bundle(root, "937-synthetic-d", tree="a" * 40, verdict="fail", exit_code=1,
           steps=[step(1, "setup"), step(2, "engine-suite", status="fail", exit_code=1,
                                         environment=env, environment_status="recorded")])
    seal_bundles(root, [s[0] for s in spec] + ["937-synthetic-d"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["verdict"] == "suspected-nondeterminism" and row["layer"] == "identical"
    assert row["verdict_count"] == 2
    assert row["disagreeing_pairs_at_layer"] == 2


def test_the_content_hash_wins_whenever_both_sides_carry_one(tmp_path):
    """The fallback never widens a group the gate content would have split, and never narrows
    one it would have joined: equal content hashes compare even with unequal definition hashes."""
    root = make_project(tmp_path)
    for name, status, dh, env in (("935-synthetic-a", "pass", "a" * 64, {"playwright": "1.47.0"}),
                                  ("935-synthetic-b", "fail", "b" * 64, {"playwright": "1.48.1"})):
        bundle(root, name, gate_content_hash="g" * 64, definition_hash=dh, verdict=status,
               exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "component-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["935-synthetic-a", "935-synthetic-b"])
    row = compare_row(view(root, "compare"), "component-suite")
    assert row["layer"] == "same code, environment moved"
    assert row["verdict"] == "environment-associated"
    assert row["gate_identity"] == "content-hash"


def test_missing_tree_answers_unknown(tmp_path):
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    for name, status in (("907-synthetic-a", "pass"), ("907-synthetic-b", "fail")):
        bundle(root, name, tree=None, verdict=status, exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "engine-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["907-synthetic-a", "907-synthetic-b"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["verdict"] == "unknown"


def test_an_unknown_environment_key_is_no_evidence_either_way(tmp_path):
    """U1's rule: a key unknown on either side can neither establish equality nor a move.
    A pair whose only difference is an unknown answers at the no-data layer."""
    root = make_project(tmp_path)
    bundle(root, "908-synthetic-a", steps=[step(1, "setup"),
                                           step(2, "engine-suite", environment={"python": "unknown"},
                                                environment_status="unavailable")])
    bundle(root, "908-synthetic-b", verdict="fail", exit_code=1,
           steps=[step(1, "setup"), step(2, "engine-suite", status="fail", exit_code=1,
                                         environment={"python": "3.11.9"}, environment_status="recorded")])
    seal_bundles(root, ["908-synthetic-a", "908-synthetic-b"])
    row = compare_row(view(root, "compare"), "engine-suite")
    assert row["layer"] == "no data"
    assert row["verdict"] == "unknown"
    assert row["reason"] == "environment-unknown"


def test_selected_set_is_a_grouping_key_not_part_of_the_hash(tmp_path):
    """A step is only compared against runs that selected the same steps."""
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    bundle(root, "909-synthetic-all", selected=None,
           steps=[step(1, "setup"), step(2, "engine-suite", environment=env, environment_status="recorded")])
    bundle(root, "909-synthetic-sel", selected=["engine-suite"], verdict="fail", exit_code=1,
           steps=[step(1, "setup"), step(2, "engine-suite", status="fail", exit_code=1,
                                         environment=env, environment_status="recorded")])
    seal_bundles(root, ["909-synthetic-all", "909-synthetic-sel"])
    out = view(root, "compare")
    rows = [r for r in out["rows"] if r["step"] == "engine-suite"]
    assert len(rows) == 2, rows
    assert {r["selected"] for r in rows} == {"all", "engine-suite"}
    assert all(r["verdict"] == "first-observation" for r in rows)


def test_backfilled_rows_are_usable_and_distinguishable_from_probed_ones(tmp_path):
    """A log-derived digest compares, but is never presented as a probe's answer."""
    root = make_project(tmp_path)
    bundle(root, "910-synthetic-a",
           steps=[step(1, "setup"), step(2, "engine-suite", environment={"python": "3.11.9"},
                                         environment_status="recorded")])
    bundle(root, "910-synthetic-b", verdict="fail", exit_code=1,
           steps=[step(1, "setup"), step(2, "engine-suite", status="fail", exit_code=1)])
    rows = ledger_rows_for(root, "910-synthetic-a", "sealed")
    back = ledger_rows_for(root, "910-synthetic-b", "backfill")
    for r in back:
        r["environment"] = {"source": "log-derived", "status": "recorded", "facts": {"python": "3.11.9"}}
    rows += back
    for i, r in enumerate(rows, 1):
        r["seq"] = i
    write_jsonl(root / ".milestones" / "gate-steps.jsonl", rows)
    out = view(root, "compare")
    row = compare_row(out, "engine-suite")
    assert row["layer"] == "identical"
    assert row["verdict"] == "suspected-nondeterminism"
    sources = {o["environment_source"] for o in row["observations"]}
    assert sources == {"probe", "log-derived"}
    assert out["environment_sources"]["log-derived"] == 2
    assert out["environment_sources"]["probe"] == 1


def test_duplicate_step_rows_do_not_move_the_denominators(tmp_path):
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    bundle(root, "911-synthetic-a",
           steps=[step(1, "setup"), step(2, "engine-suite", environment=env, environment_status="recorded")])
    rows = ledger_rows_for(root, "911-synthetic-a")
    write_jsonl(root / ".milestones" / "gate-steps.jsonl", rows)
    once = view(root, "compare")
    write_jsonl(root / ".milestones" / "gate-steps.jsonl", rows + rows)
    twice = view(root, "compare")
    assert once["rows"] == twice["rows"]
    assert twice["denominators"]["step_rows_after_dedup"] == once["denominators"]["step_rows_after_dedup"]
    assert twice["denominators"]["duplicate_step_row_ids"] == 2
    q = view(root, "data-quality")
    assert q["duplicate_step_row_ids"]["count"] == 2


# ---------------------------------------------------------------- cross-run vs within-run


def test_within_run_conflict_is_a_data_quality_row_not_a_comparison_verdict(tmp_path):
    """A step whose log and exit disagree is a defect, never a cross-run verdict."""
    root = make_project(tmp_path)
    bundle(root, "912-synthetic-a", verdict="pass",
           steps=[step(1, "setup"), step(2, "engine-suite", status="pass", exit_code=3)],
           counts={"static": {"passed": 9, "total": 2}})
    seal_bundles(root, ["912-synthetic-a"])
    q = view(root, "data-quality")
    kinds = {c["kind"] for c in q["within_run_conflicts"]["rows"]}
    assert "status-exit-disagreement" in kinds
    assert "counts-do-not-match-steps" in kinds
    assert q["within_run_conflicts"]["denominator"] > 0
    c = view(root, "compare")
    verdicts = {r["verdict"] for r in c["rows"]}
    assert not (verdicts & {"status-exit-disagreement", "counts-do-not-match-steps"})
    assert "conflicting" not in json.dumps(c["rows"])


def test_comparison_vocabulary_never_uses_the_rejected_names(tmp_path):
    root = make_project(tmp_path)
    env = {"python": "3.11.9"}
    for name, status in (("913-synthetic-a", "pass"), ("913-synthetic-b", "fail")):
        bundle(root, name, verdict=status, exit_code=0 if status == "pass" else 1,
               steps=[step(1, "setup"), step(2, "engine-suite", status=status,
                                            exit_code=0 if status == "pass" else 1,
                                            environment=env, environment_status="recorded")])
    seal_bundles(root, ["913-synthetic-a", "913-synthetic-b"])
    blob = json.dumps(view(root, "compare"))
    assert "contradicting" not in blob
    assert "upstream-moved" not in blob
    source = VIEWS.read_text()
    assert '"contradicting"' not in source
    assert '"upstream-moved"' not in source


# ---------------------------------------------------------------- timeline and time


def test_unattributed_remainder_is_stated_with_its_share_and_never_called_idle(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:914", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
        {"type": "push", "change_id": "milestone:914", "sha": "s" * 40, "at": "2026-09-17T20:00:00-05:00"},
    ])
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:914", "kind": "milestone", "milestone": "914",
         "started_at": "2026-09-17T10:00:00-05:00", "accepted_at": "2026-09-17T20:00:00-05:00",
         "elapsed_minutes": 600.0, "container_minutes": 900.0},
    ])
    bundle(root, "914-synthetic-a", milestone="914", started_at="2026-09-17T11:00:00-05:00",
           finished_at="2026-09-17T12:00:00-05:00")
    seal_bundles(root, ["914-synthetic-a"])
    (tmp_path / "runs").mkdir()
    out = view(root, "timeline", "--runs", str(tmp_path / "runs"))
    assert out["run_records"]["state"] == "read"
    row = [r for r in out["rows"] if r["change_id"] == "milestone:914"][0]
    assert row["elapsed_wall_minutes"] == 600.0
    assert row["container_minutes"] == 900.0
    assert row["observed_minutes"] == 60.0
    assert row["unattributed_minutes"] == 540.0
    assert row["unattributed_share"] == 0.9
    blob = json.dumps(out).lower()
    assert "idle" not in blob
    assert "idle" not in VIEWS.read_text().lower()


def test_without_run_records_the_remainder_is_not_stated_as_a_finding(tmp_path):
    """R20: a missing input is not a measured zero. Without the run records only the gate runs
    are observed, so elapsed minus observed is a residual of a partial observation: the view
    says so and states no unattributed number or share."""
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:917", "kind": "milestone", "milestone": "917",
         "started_at": "2026-09-17T10:00:00-05:00", "accepted_at": "2026-09-17T20:00:00-05:00",
         "elapsed_minutes": 600.0, "container_minutes": 900.0},
    ])
    bundle(root, "917-synthetic-a", milestone="917", started_at="2026-09-17T11:00:00-05:00",
           finished_at="2026-09-17T12:00:00-05:00")
    seal_bundles(root, ["917-synthetic-a"])
    for args, state in (((), "not supplied"), (("--runs", str(tmp_path / "absent")), "missing")):
        out = view(root, "timeline", *args)
        assert out["run_records"]["state"] == state
        row = [r for r in out["rows"] if r["change_id"] == "milestone:917"][0]
        assert row["observed_minutes"] == 60.0
        assert row["observation_coverage"] == "gate runs only"
        assert row["unattributed_minutes"] is None and row["unattributed_share"] is None
        assert row["unattributed_reason"] == "run records not supplied; observed time covers gate runs only"


def test_run_records_add_observed_intervals_and_message_timestamps_are_kept(tmp_path):
    """R17a: the per-message timestamps grade.py reads and discards are reported as intervals,
    and two concurrent containers merge on the wall clock instead of being summed."""
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:931", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
        {"type": "push", "change_id": "milestone:931", "sha": "s" * 40, "at": "2026-09-17T20:00:00-05:00"},
    ])
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:931", "kind": "milestone", "milestone": "931",
         "started_at": "2026-09-17T10:00:00-05:00", "accepted_at": "2026-09-17T20:00:00-05:00",
         "elapsed_minutes": 600.0, "container_minutes": 120.0},
    ])
    (root / "logs" / "milestones" / "chain.log").write_text(
        "=== launch milestone 931 in sandbox-synthetic as 931: 2026-09-17T10:00:00-05:00 ===\n")
    runs = tmp_path / "runs" / "sandbox-synthetic"
    runs.mkdir(parents=True)
    (runs / "run.json").write_text(json.dumps({"sandbox_id": "sandbox-synthetic", "containers": [
        {"container": "c1", "command": ["claude"], "started_at": "2026-09-17T11:00:00-05:00",
         "finished_at": "2026-09-17T12:00:00-05:00", "exit_code": 0, "status": "completed"},
        {"container": "c2", "command": ["claude"], "started_at": "2026-09-17T11:30:00-05:00",
         "finished_at": "2026-09-17T12:00:00-05:00", "exit_code": 0, "status": "completed"},
    ]}))
    proj = runs / "agent-home" / "claude" / "projects" / "-workspace"
    proj.mkdir(parents=True)
    proj.joinpath("sess.jsonl").write_text("".join(json.dumps({
        "type": "assistant", "timestamp": ts,
        "message": {"id": mid, "model": "claude-opus-5", "role": "assistant",
                    "content": [{"type": "text"}],
                    "usage": {"input_tokens": 1, "output_tokens": 1}}}) + "\n"
        for mid, ts in (("m1", "2026-09-17T14:00:00-05:00"), ("m2", "2026-09-17T14:02:00-05:00"),
                        ("m3", "2026-09-17T14:04:00-05:00"))))
    out = view(root, "timeline", "--runs", str(tmp_path / "runs"))
    row = [r for r in out["rows"] if r["change_id"] == "milestone:931"][0]
    assert row["observation_sources"] == ["agent-messages", "container"]
    # two containers overlapping on the wall clock are 60 observed minutes, not 90 summed ones
    assert row["observed_minutes"] == 64.0
    assert row["container_minutes"] == 120.0
    assert row["unattributed_minutes"] == 536.0
    assert len(row["observed_intervals"]) == 2


def test_elapsed_and_container_minutes_stay_separate_quantities(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:915", "kind": "milestone", "milestone": "915",
         "elapsed_minutes": 100.0, "container_minutes": 250.0},
    ])
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:915", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
    ])
    row = [r for r in view(root, "timeline")["rows"] if r["change_id"] == "milestone:915"][0]
    assert row["elapsed_wall_minutes"] == 100.0
    assert row["container_minutes"] == 250.0
    assert row["container_exceeds_elapsed"] is True


def test_a_milestone_with_events_and_no_grade_record_renders(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:916", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
        {"type": "stage", "change_id": "milestone:916", "stage": "build", "at": "2026-09-17T11:00:00-05:00"},
    ])
    row = [r for r in view(root, "timeline")["rows"] if r["change_id"] == "milestone:916"][0]
    assert row["grade_record"] is False
    assert row["elapsed_wall_minutes"] is None
    assert row["container_minutes"] is None
    assert row["unattributed_minutes"] is None
    assert row["events"] == 2


def test_host_changes_get_a_kind_and_their_own_facet(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "host:synthetic-work", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
        {"type": "stage", "change_id": "milestone:917", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
    ])
    out = view(root, "timeline")
    assert {r["change_id"] for r in out["rows"]} == {"milestone:917"}
    assert all(r["kind"] == "milestone" for r in out["rows"])
    assert {r["change_id"] for r in out["host_changes"]} == {"host:synthetic-work"}
    assert out["denominators"]["host_changes"] == 1


# ---------------------------------------------------------------- attempts, approvals, cost


def test_attempt_sequence_carries_the_class_and_its_source(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "integrate", "change_id": "milestone:918", "where": "host-integrate", "result": "fail",
         "failure_class": "environment", "failure_class_source": "rule", "at": "2026-09-17T10:00:00-05:00"},
        {"type": "integrate", "change_id": "milestone:918", "where": "host-integrate", "result": "fail",
         "at": "2026-09-17T11:00:00-05:00"},
        {"type": "integrate", "change_id": "milestone:918", "where": "sandbox-integration", "result": "pass",
         "at": "2026-09-17T12:00:00-05:00"},
    ])
    out = view(root, "attempts")
    rows = [r for r in out["rows"] if r["change_id"] == "milestone:918"]
    assert [r["attempt"] for r in rows] == [1, 2, 3]
    assert [r["result"] for r in rows] == ["fail", "fail", "pass"]
    assert rows[0]["failure_class"] == "environment"
    assert rows[1]["failure_class"] is None
    assert rows[1]["failure_class_source"] == "unclassified"


def test_approvals_by_granter_and_kind(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "approval", "change_id": "milestone:919", "item_kind": "weakening",
         "approval": ".milestones/approvals/919.md", "granted_by": "owner", "at": "2026-09-17T10:00:00-05:00"},
        {"type": "approval", "change_id": "milestone:919", "item_kind": "budget",
         "approval": ".milestones/approvals/919.md", "granted_by": "supervisor",
         "at": "2026-09-17T11:00:00-05:00"},
        {"type": "approval", "change_id": "milestone:919", "item_kind": "budget",
         "approval": ".milestones/approvals/919.md", "at": "2026-09-17T12:00:00-05:00"},
    ])
    out = view(root, "approvals")
    got = {(r["granted_by"], r["item_kind"]): r["count"] for r in out["rows"]}
    assert got[("owner", "weakening")] == 1
    assert got[("supervisor", "budget")] == 1
    assert got[("unrecorded", "budget")] == 1
    assert out["denominators"]["approval_events"] == 3


def test_cost_split_is_attempts_and_container_minutes_never_dollars(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "integrate", "change_id": "milestone:920", "where": "host-integrate", "result": "fail",
         "at": "2026-09-17T10:00:00-05:00"},
        {"type": "integrate", "change_id": "milestone:920", "where": "host-integrate", "result": "pass",
         "at": "2026-09-17T11:00:00-05:00"},
    ])
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:920", "kind": "milestone", "milestone": "920",
         "container_minutes": 120.0, "cost_usd_estimate": 42.0},
    ])
    bundle(root, "920-synthetic-a", milestone="920",
           steps=[step(1, "setup", duration_ms=60000), step(2, "engine-suite", duration_ms=60000)])
    seal_bundles(root, ["920-synthetic-a"])
    out = view(root, "cost-split")
    row = [r for r in out["rows"] if r["change_id"] == "milestone:920"][0]
    assert row["attempts"] == {"first_pass": 1, "rework": 1, "total": 2}
    assert row["gate_step_minutes"]["total"] == 2.0
    assert row["milestone_container_minutes"] == 120.0
    assert row["milestone_container_minutes_apportioned"] is None
    blob = json.dumps(out)
    assert "usd" not in blob.lower() and "dollar" not in blob.lower() and "cost_usd" not in blob
    # a record from before phase lines carries no per-phase spend, and the row says unknown
    assert row["phase_cost"] is None


def test_cost_split_carries_each_measured_phase_cost_and_still_apportions_nothing(tmp_path):
    root = make_project(tmp_path)
    phase_cost = {
        "plan": {"input": 100, "cache_write": 1000, "cache_read": 20000, "output": 500,
                 "cost_usd": 0.03, "model": "claude-opus-5", "session": "s-plan"},
        "implement": {"input": 250, "cache_write": 4000, "cache_read": 170000, "output": 4000,
                      "cost_usd": 0.0845, "model": "claude-sonnet-5", "session": "s-impl"},
        "review": {"input": 40, "cache_write": 700, "cache_read": 35000, "output": 1200,
                   "cost_usd": None, "model": None, "session": "s-rev"},
    }
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "integrate", "change_id": "milestone:922", "where": "host-integrate", "result": "pass",
         "at": "2026-09-17T11:00:00-05:00"},
    ])
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:922", "kind": "milestone", "milestone": "922",
         "container_minutes": 90.0, "cost_usd_estimate": None, "phase_cost": phase_cost},
    ])
    out = view(root, "cost-split")
    row = [r for r in out["rows"] if r["change_id"] == "milestone:922"][0]
    # measured per phase in the grade record, carried as it is: an unknown stays unknown
    assert row["phase_cost"] == phase_cost
    assert row["phase_cost"]["review"]["cost_usd"] is None
    # the attempts are still never apportioned a share of anything
    assert row["milestone_container_minutes_apportioned"] is None
    assert out["apportionment"]["milestone_container_minutes_apportioned"] is None


# ---------------------------------------------------------------- acceptance deviations


def test_acceptance_surfaces_a_deviation_and_keeps_a_superseded_row(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "acceptance", "change_id": "milestone:921", "criterion": "c1", "verdict": "evidence",
         "criterion_text": "the engine replays", "seq": 1, "at": "2026-09-17T10:00:00-05:00"},
        {"type": "acceptance", "change_id": "milestone:921", "criterion": "c2", "verdict": "evidence",
         "deviation": "ran the smaller corpus", "deviation_rationale": "the large one needs a GPU",
         "deviation_approval": ".milestones/approvals/921.md", "seq": 2,
         "at": "2026-09-17T10:05:00-05:00"},
        {"type": "acceptance", "change_id": "milestone:921", "criterion": "c1", "verdict": "waived",
         "applicability": "no-longer-applicable", "applicability_reason": "the screen was cut",
         "supersedes_seq": 1, "seq": 3, "at": "2026-09-17T11:00:00-05:00"},
    ])
    out = view(root, "acceptance")
    devs = out["deviations"]
    assert len(devs) == 1 and devs[0]["criterion"] == "c2"
    assert devs[0]["deviation"] == "ran the smaller corpus"
    assert devs[0]["deviation_approval"] == ".milestones/approvals/921.md"
    c1 = [r for r in out["rows"] if r["criterion"] == "c1"]
    assert len(c1) == 2, "a no-longer-applicable row does not erase the earlier one"
    latest = [r for r in c1 if r["current"]]
    assert len(latest) == 1 and latest[0]["applicability"] == "no-longer-applicable"
    superseded = [r for r in c1 if not r["current"]]
    assert len(superseded) == 1 and superseded[0]["verdict"] == "evidence"
    assert superseded[0]["superseded_by_seq"] == 3


# ---------------------------------------------------------------- R17, R18 and the dependency


def test_a_rebuild_at_another_wall_clock_time_is_byte_identical(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:922", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
    ])
    bundle(root, "922-synthetic-a", milestone="922")
    seal_bundles(root, ["922-synthetic-a"])
    first = run(root, "all").stdout
    second = run(root, "all", env={"TZ": "Asia/Tokyo"}).stdout
    assert first == second
    assert first.strip()
    assert "generated_at" not in first


def test_a_truncated_line_is_skipped_counted_and_reported(tmp_path):
    root = make_project(tmp_path)
    ev = root / ".milestones" / "events.jsonl"
    ev.write_text(json.dumps({"type": "stage", "change_id": "milestone:923", "stage": "plan",
                              "at": "2026-09-17T10:00:00-05:00"}) + "\n"
                  + '{"type": "stage", "change_id": "milestone:92' + "\n"
                  + json.dumps({"type": "stage", "change_id": "milestone:923", "stage": "build",
                                "at": "2026-09-17T11:00:00-05:00"}) + "\n")
    p = run(root, "data-quality")
    assert p.returncode == 0, p.stderr
    q = json.loads(p.stdout)
    src = q["sources"]["events"]
    assert src["lines"] == 3 and src["parsed"] == 2 and src["skipped"] == 1
    t = view(root, "timeline")
    assert t["sources"]["events"]["skipped"] == 1
    row = [r for r in t["rows"] if r["change_id"] == "milestone:923"][0]
    assert row["events"] == 2


def test_every_count_asserts_its_denominator(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:924", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
    ])
    out = view(root, "all")
    for name, v in out["views"].items():
        assert "denominators" in v, name
        assert "sources" in v, name
        for s in v["sources"].values():
            assert set(s) >= {"lines", "parsed", "skipped"}, name


def test_duckdb_unavailable_answers_unknown_and_exits_zero(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:925", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
    ])
    blocker = tmp_path / "blocker"
    blocker.mkdir()
    (blocker / "duckdb.py").write_text("raise ImportError('duckdb is not installed here')\n")
    for verb in ("timeline", "compare", "attempts", "approvals", "cost-split", "data-quality",
                 "acceptance", "all"):
        p = run(root, verb, env={"PYTHONPATH": str(blocker)})
        assert p.returncode == 0, (verb, p.stderr)
        out = json.loads(p.stdout)
        assert out["engine"] == "unavailable", verb
        assert out["answer"] == "unknown", verb
        assert "duckdb" in out["reason"]


def test_null_is_never_coerced_to_zero(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:926", "kind": "milestone", "milestone": "926",
         "elapsed_minutes": None, "container_minutes": None},
    ])
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:926", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
    ])
    row = [r for r in view(root, "timeline")["rows"] if r["change_id"] == "milestone:926"][0]
    assert row["elapsed_wall_minutes"] is None
    assert row["container_minutes"] is None
    assert row["unattributed_share"] is None


def test_a_nostart_row_carries_its_reason_and_no_steps(tmp_path):
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "gate-steps.jsonl", [
        {"schema": 1, "kind": "gate-nostart", "source": "sealed", "id": "nostart:927:sandbox:x:1",
         "milestone": "927", "where": "sandbox", "bundle": None, "seal": None, "sha": "s" * 40,
         "reason": "the sandbox had no report", "at": "2026-09-17T10:00:00-05:00", "seq": 1},
    ])
    out = view(root, "compare")
    assert out["rows"] == []
    assert out["denominators"]["gate_nostart_rows"] == 1
    q = view(root, "data-quality")
    assert q["gate_nostart"]["count"] == 1
    assert q["gate_nostart"]["rows"][0]["reason"] == "the sandbox had no report"


# ---------------------------------------------------------------- data quality


def test_three_way_attempt_reconciliation_reports_all_three_and_picks_no_winner(tmp_path):
    """Milestone 10's real shape: chain 3, grade 2, budget_guard 0."""
    root = make_project(tmp_path)
    chain = "\n".join(
        "gate FAIL exit=1 milestone=928 sha=abc where=host setup=yes at=2026-09-17T1%d:00:00-05:00" % i
        for i in range(3)) + "\n"
    (root / "logs" / "milestones" / "chain.log").write_text(chain)
    write_jsonl(root / ".milestones" / "grades.jsonl", [
        {"change_id": "milestone:928", "kind": "milestone", "milestone": "928",
         "gate_failures": 2, "integrate_failures": 0},
    ])
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "integrate", "change_id": "milestone:928", "where": "host", "result": "fail",
         "at": "2026-09-17T10:00:00-05:00"},
    ])
    q = view(root, "data-quality")
    row = [r for r in q["attempt_reconciliation"]["rows"] if r["milestone"] == "928"][0]
    assert row["chain_log"] == 3
    assert row["grade_record"] == 2
    assert row["grade_gate_failures"] == 2
    assert row["grade_integrate_failures"] == 0
    assert row["budget_guard"] == 0
    # budget_guard's own pattern does not match this milestone's route label, which is why it
    # reads zero where the chain log reads three
    assert row["chain_log_matching_budget_pattern"] == 0
    assert row["events_matching_budget_rule"] == 0
    assert row["agrees"] is False
    assert "winner" not in row
    assert q["attempt_reconciliation"]["denominator"] >= 1


def test_out_of_vocabulary_step_status_is_reported(tmp_path):
    root = make_project(tmp_path)
    bundle(root, "929-synthetic-a", verdict="fail", exit_code=1,
           steps=[step(1, "setup", status="fail", exit_code=1),
                  step(2, "engine-suite", status="not run", exit_code=None)])
    seal_bundles(root, ["929-synthetic-a"])
    q = view(root, "data-quality")
    assert q["step_status_vocabulary"]["out_of_vocabulary"]["not run"] == 1
    assert q["step_status_vocabulary"]["denominator"] == 2


def test_machinery_lines_counts_views_py_and_the_step_is_noted(tmp_path):
    import importlib.util as iu
    spec = iu.spec_from_file_location("grade_for_views", HERE / "grade.py")
    grade = iu.module_from_spec(spec)
    spec.loader.exec_module(grade)
    assert "views.py" in grade.MACHINERY_FILES
    total = grade.machinery_lines()
    assert total is not None and total > len(VIEWS.read_text().splitlines())
    root = make_project(tmp_path)
    write_jsonl(root / ".milestones" / "events.jsonl", [
        {"type": "stage", "change_id": "milestone:930", "stage": "plan", "at": "2026-09-17T10:00:00-05:00"},
    ])
    q = view(root, "data-quality")
    note = q["machinery_series"]
    assert note["views_py_lines"] == len(VIEWS.read_text().splitlines())
    assert "one-off" in note["note"]


def test_the_containment_view_is_absent_and_says_what_it_waits_on(tmp_path):
    root = make_project(tmp_path)
    p = run(root, "containment")
    assert p.returncode == 2
    assert "raised_stage" in p.stderr
    assert "raised_stage" in VIEWS.read_text()


def test_pep_723_metadata_declares_duckdb():
    src = VIEWS.read_text()
    assert "# /// script" in src
    assert "# ///" in src
    block = src.split("# /// script", 1)[1].split("# ///", 1)[0]
    assert "duckdb" in block
    assert "dependencies" in block


# ---------------------------------------------------------------- the live corpus, on a copy


CORPUS = os.environ.get("VIEWS_TEST_CORPUS")


@pytest.mark.skipif(not CORPUS, reason="set VIEWS_TEST_CORPUS to a copy of a real project")
def test_the_plans_arithmetic_over_a_corpus_copy():
    """The plan's bundle figures, recomputed rather than asserted. Reports what it measures."""
    root = Path(CORPUS)
    out = view(root, "bundle-arithmetic")
    print(json.dumps(out, indent=2))
    assert out["bundles_on_disk"] == 16, out["bundles_on_disk"]
    assert out["comparable_bundles"] + out["excluded"]["produced_by"] + out["excluded"]["dirty"] \
        == out["bundles_on_disk"]
    assert out["same_tree_pairs"] == 2
    assert sorted(out["same_tree_groups"], key=lambda g: g["tree"])[0]["bundles"]
    assert out["largest_definition_hash_group"]["size"] == 4
    assert out["largest_tree_group"]["size"] == 2
