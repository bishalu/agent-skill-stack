"""Tests for the offline HTML report: `grade.py report --html`.

Run: uv run --with pytest --with duckdb pytest -q src/milestone-supervisor/report_test.py

Every fixture is a views envelope built here, or a temp project, so nothing reads a live
project and no test needs duckdb. The one exception is the corpus test at the end, which is
skipped unless the caller points REPORT_TEST_CORPUS at a *copy* of a real project.

The properties asserted are the ones the report exists to keep true:
  - it opens with no network: no fetchable external reference of any kind (R19);
  - a panel with no rows says so and names the producer it waits on, and null is never
    drawn as zero (R20);
  - the unattributed remainder states its share and is never called idle (R20);
  - one malformed view degrades its own panel and the file still renders (R21);
  - each of the eight step statuses lands in its named matrix bucket, and the four buckets
    differ in a channel that is not hue, so the matrix survives monochrome and a
    colour-vision deficiency (R20a);
  - a cell in a comparable pair carries the layer, the reach count and both hashes, and
    that detail is reachable by keyboard and by click, not hover alone (R20a);
  - criterion outcomes are counts with denominators, critical criteria are listed one by
    one, and no single percentage stands in for fidelity (R20b);
  - the theme is read from project configuration and the default carries no brand (R22).
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
GRADE = HERE / "grade.py"


def _load():
    spec = importlib.util.spec_from_file_location("grade_report", GRADE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["grade_report"] = mod
    spec.loader.exec_module(mod)
    return mod


grade = _load()


# ---------------------------------------------------------------- helpers


def make_project(tmp_path: Path, config: str = "", name: str = "proj") -> Path:
    root = tmp_path / name
    (root / ".milestones").mkdir(parents=True)
    (root / "logs" / "milestones" / "evidence").mkdir(parents=True)
    (root / "logs" / "milestones" / "chain.log").write_text("")
    (root / ".milestones" / "config").write_text(config)
    return root


def envelope(view: str, rows=None, **extra) -> dict:
    body = {"view": view, "engine": "duckdb 1.5.5",
            "sources": {"events": {"path": ".milestones/events.jsonl", "lines": 0, "parsed": 0,
                                   "skipped": 0, "present": True}},
            "denominators": {}, "rows": rows if rows is not None else []}
    body.update(extra)
    return body


def observation(oid, bundle, status="pass", *, milestone="900", tree="t" * 40,
                gch="g" * 64, dh="d" * 64, started="2026-09-17T10:00:00-05:00"):
    return {"id": oid, "bundle": bundle, "source": "bundle", "milestone": milestone,
            "tree": tree, "gate_content_hash": gch, "definition_hash": dh,
            "run_started_at": started, "environment_source": "probe",
            "environment_digest": {}, "status": status,
            "exit": 0 if status == "pass" else (124 if "deadline" in status else 1),
            "outcome": "pass" if status == "pass" else "fail"}


def unreached(oid, bundle, status, *, exit_code=None, milestone="900",
              started="2026-09-17T10:00:00-05:00"):
    return {"id": oid, "bundle": bundle, "source": "bundle", "milestone": milestone,
            "status": status, "exit": exit_code,
            "reach_bucket": "not_run_unclassified", "in_vocabulary": status in grade.STEP_STATUSES,
            "tree": "t" * 40, "gate_content_hash": "g" * 64, "definition_hash": "d" * 64,
            "run_started_at": started}


def compare_row(step, observations, unreached_rows=(), *, layer="same gate, different code",
                verdict="step-history", disagreements=()):
    ex = len(observations)
    return {"step": step, "selected": "all", "tree": ["t" * 40], "gate_content_hash": ["g" * 64],
            "definition_hash": ["d" * 64],
            "reach": {"executed": ex, "censored": 0, "not_selected": 0, "sandbox_only": 0,
                      "deadline_not_run": 0, "not_admitted": 0,
                      "not_run_unclassified": len(unreached_rows),
                      "total": ex + len(unreached_rows)},
            "pass_rate": {"passed": sum(1 for o in observations if o["outcome"] == "pass"),
                          "executed": ex},
            "observations": list(observations), "unreached": list(unreached_rows),
            "pairs": [], "disagreements": list(disagreements), "layer": layer,
            "verdict": verdict, "pairs_at_layer": 0, "disagreeing_pairs_at_layer": 0,
            "gate_identity": "content-hash"}


def views_all(**overrides) -> dict:
    """A complete `views.py all` envelope, with named views replaced."""
    base = {v: envelope(v) for v in ("timeline", "compare", "attempts", "approvals",
                                     "cost-split", "acceptance", "data-quality",
                                     "bundle-arithmetic")}
    base.update(overrides)
    return {"view": "all", "engine": "duckdb 1.5.5", "sources": {},
            "denominators": {"views": len(base)}, "views": base}


def a_full_corpus() -> dict:
    """One of everything, so every panel has rows to draw."""
    obs = [observation("b1#1", "ev/b1", "pass"), observation("b2#1", "ev/b2", "fail")]
    return views_all(
        compare=envelope("compare", [compare_row("setup", obs)],
                         denominators={"step_rows_comparable": 2, "comparison_groups": 1},
                         excluded={"produced_by": 0, "dirty": 0, "unreadable": 0},
                         environment_sources={"probe": 2}, disagreements=[]),
        timeline=envelope("timeline", [
            {"change_id": "milestone:900", "kind": "milestone", "grade_record": True,
             "events": 4, "window_start": "2026-09-17T09:00:00-05:00",
             "window_end": "2026-09-17T12:00:00-05:00", "elapsed_wall_minutes": 180.0,
             "container_minutes": 60.0, "container_exceeds_elapsed": False,
             "observed_minutes": 30.0, "observed_intervals": [], "observation_sources": ["events"],
             "unattributed_minutes": 150.0, "unattributed_share": 0.8333, "stages": []},
            {"change_id": "milestone:901", "kind": "milestone", "grade_record": False,
             "events": 2, "window_start": "2026-09-17T13:00:00-05:00",
             "window_end": "2026-09-17T14:00:00-05:00", "elapsed_wall_minutes": None,
             "container_minutes": None, "container_exceeds_elapsed": None,
             "observed_minutes": 12.0, "observed_intervals": [], "observation_sources": ["events"],
             "unattributed_minutes": None, "unattributed_share": None, "stages": []}],
            denominators={"milestones": 2, "grade_records": 1}, host_changes=[]),
        attempts=envelope("attempts", [
            {"change_id": "milestone:900", "kind_of_change": "milestone", "attempt": 1,
             "at": "2026-09-17T10:00:00-05:00", "attempt_kind": "integrate", "where": "sandbox",
             "result": "fail", "failure_class": "code", "failure_class_source": "given",
             "failed_step": "setup", "bundle": "ev/b1"},
            {"change_id": "milestone:900", "kind_of_change": "milestone", "attempt": 2,
             "at": "2026-09-17T11:00:00-05:00", "attempt_kind": "integrate", "where": "sandbox",
             "result": "pass", "failure_class": None, "failure_class_source": "unclassified",
             "failed_step": None, "bundle": "ev/b2"}],
            denominators={"attempts": 2, "changes": 1},
            failure_classes=[{"failure_class": "code", "n": 1}]),
        approvals=envelope("approvals", [
            {"granted_by": "supervisor", "item_kind": "budget", "count": 2,
             "change_ids": ["milestone:900"], "approvals": ["- approved budget"]},
            {"granted_by": "owner", "item_kind": "weakening", "count": 1,
             "change_ids": ["milestone:900"], "approvals": ["- approved weakening"]}],
            denominators={"approval_events": 3, "granter_kind_pairs": 2}),
        **{"cost-split": envelope("cost-split", [
            {"change_id": "milestone:900",
             "attempts": {"first_pass": 1, "rework": 1, "total": 2},
             "gate_runs": {"first_pass": 1, "rework": 1, "total": 2},
             "gate_step_minutes": {"first_pass": 5.0, "rework": 15.0, "total": 20.0},
             "milestone_container_minutes": 60.0,
             "milestone_container_minutes_apportioned": None}],
            denominators={"changes": 1},
            apportionment={"milestone_container_minutes_apportioned": None, "why": "no per-attempt spend"}),
           "data-quality": envelope("data-quality", [], denominators={"step_rows_after_dedup": 2},
                                    duplicate_step_row_ids={"count": 0, "denominator": 2, "ids": []},
                                    attempt_reconciliation={"denominator": 1, "rows": [], "disagreeing": 0},
                                    within_run_conflicts={"denominator": 2, "count": 0, "rows": []},
                                    step_status_vocabulary={"denominator": 2, "in_vocabulary": {"pass": 1, "fail": 1},
                                                            "out_of_vocabulary": {}},
                                    gate_nostart={"count": 0, "rows": []},
                                    bundles_missing_comparison_identity={"denominator": 2, "count": 0, "rows": []})},
        acceptance=envelope("acceptance", [
            {"change_id": "milestone:900", "criterion": "900.c1", "verdict": "evidence",
             "status": "verified", "at": "2026-09-17T11:00:00-05:00", "seq": 1, "order": 1,
             "criterion_text": "the thing works", "evidence_kind": "bundle-step", "step": "setup",
             "applicability": "applies", "applicability_reason": None, "supersedes_seq": None,
             "deviation": None, "deviation_rationale": None, "deviation_approval": None,
             "current": True, "superseded_by_seq": None, "critical": True},
            {"change_id": "milestone:900", "criterion": "900.c2", "verdict": "unmet",
             "status": "partial", "at": "2026-09-17T11:05:00-05:00", "seq": 2, "order": 2,
             "criterion_text": "the other thing", "evidence_kind": None, "step": None,
             "applicability": "applies", "applicability_reason": None, "supersedes_seq": None,
             "deviation": None, "deviation_rationale": None, "deviation_approval": None,
             "current": True, "superseded_by_seq": None}],
            denominators={"acceptance_events": 2, "criteria": 2, "deviations": 0, "superseded": 0},
            verdicts=[{"verdict": "evidence", "n": 1}, {"verdict": "unmet", "n": 1}],
            deviations=[]),
    )


def render(views: dict, root: Path | None = None, **kw) -> str:
    theme, theme_src = grade.report_theme(root) if root is not None else (grade.theme_defaults(), {})
    return grade.build_html(views, theme, theme_sources=theme_src, **kw)


# ---------------------------------------------------------------- R19: it opens offline


FETCHABLE = re.compile(
    r"""(?:\b(?:src|href|srcset|data|poster|action|formaction|xlink:href)\s*=\s*["']\s*"""
    r"""(?P<attr>[^"']*)|@import\s+(?P<imp>[^;]{0,200})|url\(\s*(?P<url>[^)]{0,400})\))""",
    re.IGNORECASE)
SCHEME = re.compile(r"(?:https?:|ftp:|//[A-Za-z0-9])", re.IGNORECASE)


def external_refs(html: str) -> list[str]:
    """Every reference in the file that a browser could turn into a network request."""
    out = []
    for m in FETCHABLE.finditer(html):
        ref = (m.group("attr") or m.group("imp") or m.group("url") or "").strip()
        if ref.startswith("data:"):
            continue
        if SCHEME.search(ref):
            out.append(ref[:120])
    out += [m.group(0) for m in re.finditer(r"https?://[^\s\"'<>]{1,120}", html)]
    return out


def test_the_file_carries_no_reference_a_browser_could_fetch():
    html = render(a_full_corpus())
    assert external_refs(html) == []
    assert "cdn" not in html.lower()


def test_every_panel_renders_over_a_full_corpus():
    html = render(a_full_corpus())
    for pid in grade.PANELS:
        assert 'data-panel="%s"' % pid in html, pid
    assert html.count('<section class="panel"') == len(grade.PANELS)
    meta = report_meta(html)
    assert meta["panels"] == list(grade.PANELS)
    assert [p["state"] for p in meta["panel_state"].values()].count("degraded") == 0


def test_the_matrix_opens_the_page():
    html = render(a_full_corpus())
    first = re.search(r'data-panel="([a-z-]+)"', html).group(1)
    assert first == "step-by-run"


def report_meta(html: str) -> dict:
    m = re.search(r'<script type="application/json" id="report-meta">(.*?)</script>', html, re.S)
    assert m, "the report carries no machine-readable meta island"
    return json.loads(m.group(1))


# ---------------------------------------------------------------- R20: states, producers, nulls


def test_a_panel_with_no_rows_names_the_producer_it_waits_on():
    html = render(views_all())
    meta = report_meta(html)
    for pid, st in meta["panel_state"].items():
        assert st["state"] in ("empty", "ok"), (pid, st)
    assert meta["panel_state"]["containment"]["state"] == "empty"
    assert meta["panel_state"]["containment"]["producer"] == "finding.raised_stage"
    assert "finding.raised_stage" in html
    # and every other empty panel names its own producer too
    for pid, st in meta["panel_state"].items():
        if st["state"] == "empty":
            assert st["producer"], pid


def test_the_containment_panel_computes_no_metric():
    html = render(a_full_corpus())
    meta = report_meta(html)
    assert meta["panel_state"]["containment"]["state"] == "empty"
    assert meta["panel_state"]["containment"]["producer"] == "finding.raised_stage"
    assert "raised_stage" in html


def test_every_panel_states_its_decision_its_row_count_and_its_window():
    html = render(a_full_corpus())
    meta = report_meta(html)
    for pid in grade.PANELS:
        st = meta["panel_state"][pid]
        assert st["decision"], pid
        assert isinstance(st["rows"], int), pid
        assert st["window"], pid
        assert 'data-rows="%d"' % st["rows"] in html


def test_a_null_is_never_drawn_as_zero():
    html = render(a_full_corpus())
    meta = report_meta(html)
    j = meta["journey"]
    known = [r for r in j["rows"] if r["change_id"] == "milestone:900"][0]
    unknown = [r for r in j["rows"] if r["change_id"] == "milestone:901"][0]
    assert known["unattributed_minutes"] == 150.0
    assert unknown["unattributed_minutes"] is None
    assert unknown["bands"] == []            # nothing is drawn where nothing is known
    assert unknown["state"] == "unknown"
    assert 'data-unattributed="unknown"' in html
    assert 'data-unattributed="0"' not in html


def test_the_unattributed_band_states_its_share_and_is_never_called_idle():
    html = render(a_full_corpus())
    assert "unattributed" in html
    assert "0.833" in html or "83.3" in html
    assert not re.search(r"\bidle\b", html, re.I)
    # This file is excluded from its own scan: a test that the word never appears has to name
    # the word once to look for it. Everything the report is built from is scanned.
    for f in (GRADE, HERE / "views.py", HERE / "report_assets" / "report.css",
              HERE / "report_assets" / "report.js", HERE / "report_assets" / "MANIFEST.json"):
        assert f.is_file(), f
        assert not re.search(r"\bidle\b", f.read_text(), re.I), f


def test_a_band_derived_by_subtraction_says_so():
    meta = report_meta(render(a_full_corpus()))
    bands = [r for r in meta["journey"]["rows"] if r["change_id"] == "milestone:900"][0]["bands"]
    residual = [b for b in bands if b["residual"]]
    assert len(residual) == 1
    assert residual[0]["key"] == "unattributed"
    assert abs(residual[0]["share"] - 0.8333) < 1e-3


# ---------------------------------------------------------------- R21: one bad chart, one bad panel


def test_a_malformed_view_degrades_its_own_panel_and_the_file_still_renders():
    bad = views_all(timeline={"view": "timeline", "rows": "not a list"})
    html = render(bad)
    meta = report_meta(html)
    assert meta["panel_state"]["journey"]["state"] == "degraded"
    assert meta["panel_state"]["journey"]["reason"]
    assert meta["panel_state"]["step-by-run"]["state"] in ("ok", "empty")
    assert html.count('<section class="panel"') == len(grade.PANELS)
    assert 'data-state="degraded"' in html


def test_a_views_run_that_answers_nothing_still_produces_every_panel():
    out = {"view": "all", "engine": "unavailable", "answer": "unknown",
           "reason": "duckdb is unavailable: No module named 'duckdb'",
           "sources": {}, "denominators": {},
           "views": {v: {"view": v, "engine": "unavailable", "answer": "unknown",
                         "reason": "duckdb is unavailable", "sources": {}, "denominators": {},
                         "rows": []}
                     for v in ("timeline", "compare", "attempts", "approvals", "cost-split",
                               "acceptance", "data-quality", "bundle-arithmetic")}}
    html = render(out)
    meta = report_meta(html)
    assert meta["engine"] == "unavailable"
    assert html.count('<section class="panel"') == len(grade.PANELS)
    for pid in grade.PANELS:
        assert meta["panel_state"][pid]["state"] in ("empty", "unavailable")
    assert "duckdb is unavailable" in html
    assert external_refs(html) == []


# ---------------------------------------------------------------- the matrix's four buckets


def test_each_of_the_eight_step_statuses_lands_in_its_named_bucket():
    want = {
        ("pass", 0): "ran-and-passed",
        ("fail", 1): "ran-and-failed",
        ("fail: deadline spent", 124): "ran-and-failed",
        ("not run: deadline spent", 124): "ran-and-failed",   # reached; the deadline was gone
        ("not run: deadline spent", None): "did-not-run",     # never reached
        ("not run: censored", None): "did-not-run",
        ("not run: not selected", None): "did-not-run",
        ("not run: sandbox-only", None): "did-not-run",
        ("not admitted", None): "did-not-run",
    }
    for (status, exit_code), bucket in want.items():
        assert grade.cell_bucket(status, exit_code, False) == bucket, (status, exit_code)
    # every status in the vocabulary is placed; none falls through unnamed
    for status in grade.STEP_STATUSES:
        assert grade.cell_bucket(status, None, False) in grade.MATRIX_BUCKETS
    # a disagreeing pair overrides, whatever the status
    assert grade.cell_bucket("pass", 0, True) == "contradiction"
    # out of vocabulary is bucketed honestly, not guessed into a pass
    assert grade.cell_bucket("not run", None, False) == "did-not-run"


def test_the_out_of_vocabulary_status_is_marked_rather_than_guessed():
    rows = [compare_row("setup",
                        [observation("b1#1", "ev/b1", "pass")],
                        [unreached("b2#1", "ev/b2", "not run")])]
    html = render(views_all(compare=envelope("compare", rows,
                                             denominators={"step_rows_comparable": 2},
                                             excluded={"produced_by": 0, "dirty": 0, "unreadable": 0},
                                             disagreements=[])))
    meta = report_meta(html)
    cells = meta["matrix"]["cells"]
    odd = [c for c in cells if c["status"] == "not run"][0]
    assert odd["bucket"] == "did-not-run"
    assert odd["in_vocabulary"] is False
    assert meta["matrix"]["out_of_vocabulary"] == 1
    assert "out of vocabulary" in html


def test_every_one_of_the_eight_statuses_renders_a_cell_in_its_bucket():
    obs = [observation("b1#1", "ev/b1", "pass"),
           observation("b2#1", "ev/b2", "fail"),
           observation("b3#1", "ev/b3", "fail: deadline spent")]
    un = [unreached("b4#1", "ev/b4", "not run: deadline spent", exit_code=124),
          unreached("b5#1", "ev/b5", "not run: deadline spent"),
          unreached("b6#1", "ev/b6", "not run: censored"),
          unreached("b7#1", "ev/b7", "not run: not selected"),
          unreached("b8#1", "ev/b8", "not run: sandbox-only"),
          unreached("b9#1", "ev/b9", "not admitted")]
    html = render(views_all(compare=envelope(
        "compare", [compare_row("setup", obs, un)],
        denominators={"step_rows_comparable": 9},
        excluded={"produced_by": 0, "dirty": 0, "unreadable": 0}, disagreements=[])))
    meta = report_meta(html)
    by_status = {}
    for c in meta["matrix"]["cells"]:
        by_status.setdefault((c["status"], c["exit"]), c["bucket"])
    assert by_status[("pass", 0)] == "ran-and-passed"
    assert by_status[("fail", 1)] == "ran-and-failed"
    assert by_status[("fail: deadline spent", 124)] == "ran-and-failed"
    assert by_status[("not run: deadline spent", 124)] == "ran-and-failed"
    assert by_status[("not run: deadline spent", None)] == "did-not-run"
    assert by_status[("not run: censored", None)] == "did-not-run"
    assert by_status[("not run: not selected", None)] == "did-not-run"
    assert by_status[("not run: sandbox-only", None)] == "did-not-run"
    assert by_status[("not admitted", None)] == "did-not-run"
    # a did-not-run cell is a drawn state, not a hole
    dnr = [c for c in meta["matrix"]["cells"] if c["bucket"] == "did-not-run"]
    assert dnr and all(c["glyph"] for c in dnr)
    assert 'data-bucket="did-not-run"' in html


def test_the_four_buckets_differ_in_a_channel_that_is_not_hue():
    meta = report_meta(render(a_full_corpus()))
    enc = meta["bucket_encoding"]
    assert set(enc) == set(grade.MATRIX_BUCKETS)
    lum = {k: grade.relative_luminance(grade.srgb(v["fill"]))
           for k, v in enc.items() if v["fill"] != "none"}
    # pass against fail is carried by fill lightness, so a monochrome print keeps them apart
    ratio = grade.contrast_ratio(grade.srgb(enc["ran-and-passed"]["fill"]),
                                 grade.srgb(enc["ran-and-failed"]["fill"]))
    assert ratio >= 3.0, (ratio, lum)
    assert abs(lum["ran-and-passed"] - lum["ran-and-failed"]) >= 0.25, lum
    # did-not-run is hollow: no fill at all, and a dashed edge
    assert enc["did-not-run"]["fill"] == "none"
    assert enc["did-not-run"]["dashed"] is True
    # contradiction is marked, not merely coloured
    assert enc["contradiction"]["mark"]
    assert enc["contradiction"]["glyph"]
    # and every bucket's glyph differs, so the cells read with no colour at all
    assert len({v["glyph"] for v in enc.values()}) == len(grade.MATRIX_BUCKETS)


def assert_buckets_survive_cvd(enc):
    """Hue is confirmation, never the carrier: collapse the hue channels and they still differ."""
    for sim in ("protanopia", "deuteranopia", "tritanopia", "achromatopsia"):
        a = grade.simulate_cvd(grade.srgb(enc["ran-and-passed"]["fill"]), sim)
        b = grade.simulate_cvd(grade.srgb(enc["ran-and-failed"]["fill"]), sim)
        assert grade.contrast_ratio(a, b) >= 3.0, (sim, a, b)


def test_the_buckets_stay_apart_under_a_simulated_colour_vision_deficiency():
    assert_buckets_survive_cvd(report_meta(render(a_full_corpus()))["bucket_encoding"])


@pytest.mark.parametrize("pass_hex,fail_hex,bg_hex", [
    ("#32d583", "#f97066", "#000000"),   # a green and a red that sit close in luminance
    ("#00ff00", "#ff0000", "#ffffff"),   # the pair a deuteranope loses entirely
    ("#1570ef", "#f97066", "#14161d"),
    ("#888888", "#888888", "#ffffff"),   # no hue difference at all to lean on
])
def test_the_buckets_stay_apart_whatever_hues_a_theme_gives_them(tmp_path, pass_hex, fail_hex, bg_hex):
    root = make_project(tmp_path, 'REPORT_THEME_BG="%s"\nREPORT_THEME_PASS="%s"\n'
                                  'REPORT_THEME_FAIL="%s"\n' % (bg_hex, pass_hex, fail_hex))
    enc = report_meta(render(views_all(), root))["bucket_encoding"]
    assert_buckets_survive_cvd(enc)
    assert grade.contrast_ratio(grade.srgb(enc["ran-and-passed"]["fill"]),
                                grade.srgb(enc["ran-and-failed"]["fill"])) >= 3.0
    for k, v in enc.items():
        if v["fill"] != "none":
            assert grade.contrast_ratio(grade.srgb(v["ink"]), grade.srgb(v["fill"])) >= 4.5, (k, v)


def test_a_cell_in_a_comparable_pair_carries_the_layer_the_reach_and_both_hashes():
    html = render(a_full_corpus())
    meta = report_meta(html)
    cell = meta["matrix"]["cells"][0]
    assert cell["layer"] == "same gate, different code"
    assert cell["reach"] == {"executed": 2, "total": 2}
    assert cell["gate_content_hash"] == "g" * 64
    assert cell["definition_hash"] == "d" * 64
    assert 'data-layer="same gate, different code"' in html
    assert 'data-gate-content-hash="%s"' % ("g" * 64) in html
    assert 'data-definition-hash="%s"' % ("d" * 64) in html
    assert 'data-reach="2 of 2 executed"' in html


def test_the_cell_detail_is_reachable_by_keyboard_and_by_click_not_hover_alone():
    html = render(a_full_corpus())
    cells = re.findall(r"<g class=\"cell\"[^>]*>", html)
    assert cells
    for c in cells:
        assert 'tabindex="0"' in c, c
        assert 'role="button"' in c, c
        assert "aria-label=" in c, c
    js = re.search(r"<script>(?!.*application/json)(.*?)</script>", html, re.S).group(1)
    assert 'addEventListener("click"' in js or "addEventListener('click'" in js
    assert 'addEventListener("keydown"' in js or "addEventListener('keydown'" in js
    css = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    assert ":focus" in css
    assert not re.search(r"\.cell:hover\s*\+?\s*[^{]*\{[^}]*display\s*:\s*block", css), \
        "the detail must not be hover-only"


def test_the_panel_count_does_not_grow_for_the_refinements():
    assert len(grade.PANELS) == 9
    assert "criteria" in grade.PANELS
    html = render(a_full_corpus())
    assert html.count('<section class="panel"') == 9


def test_the_matrix_says_what_r15_excluded_rather_than_hiding_it():
    html = render(views_all(compare=envelope(
        "compare", [compare_row("setup", [observation("b1#1", "ev/b1", "pass")])],
        denominators={"step_rows_read": 10, "step_rows_comparable": 1},
        excluded={"produced_by": 2, "dirty": 3, "unreadable": 1}, disagreements=[])))
    meta = report_meta(html)
    assert meta["matrix"]["excluded"] == {"produced_by": 2, "dirty": 3, "unreadable": 1}
    assert "dirty" in html


# ---------------------------------------------------------------- the vocabulary it must not break


def test_the_report_never_says_contradicting_or_upstream_moved():
    html = render(a_full_corpus())
    for banned in ("contradicting", "upstream-moved", "upstream moved"):
        assert banned not in html.lower(), banned
    for f in (GRADE, HERE / "report_assets" / "report.css", HERE / "report_assets" / "report.js"):
        if f.is_file():
            for banned in ("contradicting", "upstream-moved"):
                assert banned not in f.read_text().lower(), (f, banned)


def test_cross_run_disagreement_and_within_run_conflict_keep_their_own_words():
    dis = {"a": "b1#1", "b": "b2#1", "agree": False, "layer": "same code, environment moved",
           "verdict": "environment-associated", "reason": "environment-digest-differs",
           "gate_identity": "content-hash", "environment_sources": ["probe"],
           "step": "setup", "selected": "all"}
    obs = [observation("b1#1", "ev/b1", "pass"), observation("b2#1", "ev/b2", "fail")]
    html = render(views_all(
        compare=envelope("compare", [compare_row("setup", obs, disagreements=[dis])],
                         denominators={"step_rows_comparable": 2},
                         excluded={"produced_by": 0, "dirty": 0, "unreadable": 0},
                         disagreements=[dis]),
        **{"data-quality": envelope("data-quality", [],
                                    denominators={"step_rows_after_dedup": 2},
                                    within_run_conflicts={"denominator": 2, "count": 1, "rows": [
                                        {"kind": "status-exit-disagreement", "id": "b1#1",
                                         "bundle": "ev/b1", "step": "setup", "status": "pass",
                                         "exit": 3, "detail": "the step is recorded pass with a non-zero exit"}]},
                                    duplicate_step_row_ids={"count": 0, "denominator": 2, "ids": []},
                                    attempt_reconciliation={"denominator": 0, "rows": [], "disagreeing": 0},
                                    step_status_vocabulary={"denominator": 2, "in_vocabulary": {"pass": 2},
                                                            "out_of_vocabulary": {}},
                                    gate_nostart={"count": 0, "rows": []},
                                    bundles_missing_comparison_identity={"denominator": 2, "count": 0, "rows": []})}))
    meta = report_meta(html)
    matrix = re.search(r'data-panel="step-by-run".*?</section>', html, re.S).group(0)
    dq = re.search(r'data-panel="data-quality".*?</section>', html, re.S).group(0)
    assert "cross-run disagreement" in matrix
    assert "conflicting evidence within one run" not in matrix
    assert "conflicting evidence within one run" in dq
    assert "cross-run disagreement" not in dq
    assert meta["matrix"]["disagreements"] == 1
    assert [c["bucket"] for c in meta["matrix"]["cells"]].count("contradiction") == 2


def test_an_empty_disagreement_list_is_not_drawn_as_a_failure():
    """The live corpus records no environment, so nothing disagrees. That is a state, not a fault."""
    html = render(a_full_corpus())
    meta = report_meta(html)
    assert meta["matrix"]["disagreements"] == 0
    assert [c["bucket"] for c in meta["matrix"]["cells"]].count("contradiction") == 0
    assert "no cross-run disagreement" in html
    assert meta["panel_state"]["step-by-run"]["state"] == "ok"


# ---------------------------------------------------------------- R20b: criteria


def test_criterion_outcomes_are_counts_with_denominators():
    html = render(a_full_corpus())
    meta = report_meta(html)
    c = meta["criteria"]
    assert c["denominator"] == 2
    assert c["counts"]["evidence"] == 1
    assert c["counts"]["unmet"] == 1
    assert "1 of 2" in html
    panel = re.search(r'data-panel="criteria".*?</section>', html, re.S).group(0)
    assert "%" not in panel, "no single percentage stands in for fidelity to the spec"


def test_criteria_marked_critical_are_listed_one_by_one():
    meta = report_meta(render(a_full_corpus()))
    c = meta["criteria"]
    assert [x["criterion"] for x in c["critical"]] == ["900.c1"]
    assert c["critical_marker_present"] is True


def test_when_nothing_is_marked_critical_the_panel_names_the_producer():
    v = a_full_corpus()
    for r in v["views"]["acceptance"]["rows"]:
        r.pop("critical", None)
    html = render(v)
    meta = report_meta(html)
    assert meta["criteria"]["critical_marker_present"] is False
    assert meta["criteria"]["critical_producer"] == "acceptance.critical"
    assert "acceptance.critical" in html
    # an unmet criterion is still named one by one: a count must not swallow it
    assert "900.c2" in html


# ---------------------------------------------------------------- R22: the theme


def test_the_default_theme_carries_no_project_brand(tmp_path):
    t = grade.theme_defaults()
    brand = {"#1570ef", "#f4f4ec", "#14161d", "#1ae8ce", "#aafe2a", "#32d583", "#f97066",
             "#6938ef", "#d717e7", "#c155ed", "#12b5c9", "#6b85ff"}
    for k, v in t.items():
        assert str(v).lower() not in brand, (k, v)
    for word in ("vibeset", "azeret", "degular", "hanken", "geist"):
        assert word not in json.dumps(t).lower(), word
    html = render(views_all(), make_project(tmp_path))
    low = html.lower()
    for word in ("vibeset", "azeret", "degular", "hanken", "geist"):
        assert word not in low, word
    for b in brand:
        assert b not in low, b


def test_the_theme_is_read_from_project_configuration(tmp_path):
    # The values are quoted because .milestones/config is read as shell assignments: an
    # unquoted # opens a comment, so a bare hex colour would parse as an empty value.
    cfg = ('REPORT_THEME_BG="#101014"\n'
           'REPORT_THEME_SURFACE="#1b1b22"\n'
           'REPORT_THEME_TEXT="#f0f0e8"\n'
           'REPORT_THEME_MUTED="#9a9aa2"\n'
           'REPORT_THEME_LINE="#33333c"\n'
           'REPORT_THEME_ACCENT="#4f8cff"\n'
           'REPORT_THEME_PASS="#32d583"\n'
           'REPORT_THEME_FAIL="#f97066"\n'
           'REPORT_THEME_NAME="a project"\n')
    root = make_project(tmp_path, cfg)
    theme, src = grade.report_theme(root)
    assert theme["bg"] == "#101014"
    assert theme["accent"] == "#4f8cff"
    assert src["bg"] == "config"
    assert src["radius"] == "default"
    html = render(views_all(), root)
    assert "#101014" in html
    assert "a project" in html
    meta = report_meta(html)
    assert meta["theme_sources"]["bg"] == "config"


def test_a_font_vendored_in_the_project_is_inlined_and_an_absent_one_falls_back(tmp_path):
    root = make_project(tmp_path, 'REPORT_THEME_MONO_FONT_FILE="web/ds/fonts/x.woff2"\n'
                                  'REPORT_THEME_MONO_FONT_FAMILY="Some Face"\n')
    f = root / "web" / "ds" / "fonts"
    f.mkdir(parents=True)
    (f / "x.woff2").write_bytes(b"wOF2fake")
    html = render(views_all(), root)
    assert "@font-face" in html
    assert "data:font/woff2;base64," in html
    assert "Some Face" in html
    assert external_refs(html) == []
    # and with the file gone, the report still opens and falls back to a local monospace
    (f / "x.woff2").unlink()
    html2 = render(views_all(), root)
    assert "@font-face" not in html2
    assert "ui-monospace" in html2
    assert report_meta(html2)["font"]["state"] == "absent"


def test_the_theme_takes_no_value_that_is_not_a_colour(tmp_path):
    root = make_project(tmp_path, 'REPORT_THEME_BG="url(http://x/y)"\nREPORT_THEME_TEXT="#112233"\n')
    theme, src = grade.report_theme(root)
    assert theme["bg"] == grade.theme_defaults()["bg"]
    assert src["bg"] == "rejected"
    assert theme["text"] == "#112233"
    assert external_refs(render(views_all(), root)) == []


# ---------------------------------------------------------------- the contrast floor


def test_every_text_and_background_pair_clears_the_stated_contrast_floor():
    html = render(a_full_corpus())
    meta = report_meta(html)
    assert meta["contrast"]["floor"] == 4.5
    assert meta["contrast"]["pairs"]
    for p in meta["contrast"]["pairs"]:
        ratio = grade.contrast_ratio(grade.srgb(p["ink"]), grade.srgb(p["ground"]))
        assert abs(ratio - p["ratio"]) < 0.05, p
        assert ratio >= meta["contrast"]["floor"], p


def test_the_contrast_floor_holds_for_a_configured_theme(tmp_path):
    root = make_project(tmp_path, ('REPORT_THEME_BG="#000000"\nREPORT_THEME_SURFACE="#0b0b0a"\n'
                                   'REPORT_THEME_TEXT="#f4f4ec"\nREPORT_THEME_MUTED="#8e8e89"\n'
                                   'REPORT_THEME_LINE="#2a2a28"\nREPORT_THEME_ACCENT="#1570ef"\n'
                                   'REPORT_THEME_PASS="#32d583"\nREPORT_THEME_FAIL="#f97066"\n'))
    meta = report_meta(render(views_all(), root))
    for p in meta["contrast"]["pairs"]:
        assert grade.contrast_ratio(grade.srgb(p["ink"]), grade.srgb(p["ground"])) >= 4.5, p
    assert_buckets_survive_cvd(meta["bucket_encoding"])


def test_the_bucket_inks_are_chosen_for_contrast_not_assumed():
    meta = report_meta(render(a_full_corpus()))
    for k, v in meta["bucket_encoding"].items():
        if v["fill"] == "none":
            continue
        assert grade.contrast_ratio(grade.srgb(v["ink"]), grade.srgb(v["fill"])) >= 4.5, (k, v)


# ---------------------------------------------------------------- the CLI


def test_report_html_writes_a_file_and_says_where(tmp_path, capsys):
    root = make_project(tmp_path)
    views_json = tmp_path / "views.json"
    views_json.write_text(json.dumps(a_full_corpus()))
    rc = grade.main(["report", "--project", str(root), "--html",
                     "--views-json", str(views_json)])
    assert rc == 0
    out = root / "logs" / "milestones" / "report.html"
    assert out.is_file()
    html = out.read_text()
    assert html.startswith("<!doctype html>")
    assert external_refs(html) == []
    assert str(out) in capsys.readouterr().out


def test_report_html_honours_an_explicit_out_path(tmp_path):
    root = make_project(tmp_path)
    views_json = tmp_path / "views.json"
    views_json.write_text(json.dumps(views_all()))
    dest = tmp_path / "sub" / "r.html"
    assert grade.main(["report", "--project", str(root), "--html",
                       "--views-json", str(views_json), "--out", str(dest)]) == 0
    assert dest.is_file()


def test_report_without_html_is_unchanged(tmp_path, capsys):
    root = make_project(tmp_path)
    assert grade.main(["report", "--project", str(root)]) == 0
    out = capsys.readouterr().out
    assert "<!doctype html>" not in out
    assert not (root / "logs" / "milestones" / "report.html").exists()


def test_a_malformed_views_json_still_produces_a_file(tmp_path):
    root = make_project(tmp_path)
    bad = tmp_path / "views.json"
    bad.write_text("{not json")
    assert grade.main(["report", "--project", str(root), "--html", "--views-json", str(bad)]) == 0
    html = (root / "logs" / "milestones" / "report.html").read_text()
    meta = report_meta(html)
    assert meta["engine"] == "error"
    assert html.count('<section class="panel"') == len(grade.PANELS)


def test_grade_py_still_imports_only_the_standard_library():
    src = GRADE.read_text()
    third_party = re.findall(r"^\s*(?:import|from)\s+(duckdb|vega|jinja2|numpy|pandas)\b",
                             src, re.M)
    assert third_party == []


def test_the_report_runs_views_as_a_subprocess_and_never_imports_it():
    src = GRADE.read_text()
    assert "views.py" in src
    assert not re.search(r"^\s*import\s+views\b", src, re.M)
    assert "subprocess" in src


def test_the_end_to_end_cli_runs_views_itself(tmp_path):
    """No --views-json: grade.py shells out to views.py and renders whatever comes back."""
    root = make_project(tmp_path)
    rc = subprocess.run([sys.executable, str(GRADE), "report", "--project", str(root), "--html"],
                        capture_output=True, text=True, timeout=600)
    assert rc.returncode == 0, rc.stderr
    html = (root / "logs" / "milestones" / "report.html").read_text()
    assert html.count('<section class="panel"') == len(grade.PANELS)
    assert external_refs(html) == []


# ---------------------------------------------------------------- the vendored assets


def test_the_vendored_assets_are_pinned_and_local():
    man = HERE / "report_assets" / "MANIFEST.json"
    assert man.is_file()
    m = json.loads(man.read_text())
    assert "third_party" in m and isinstance(m["third_party"], list)
    for a in m["third_party"]:
        assert a.get("version"), a
        assert (HERE / "report_assets" / a["file"]).is_file(), a
    assert m["local_files"]
    for f in m["local_files"]:
        assert (HERE / "report_assets" / f).is_file(), f
    for f in (HERE / "report_assets").glob("*"):
        if f.suffix in (".css", ".js"):
            assert external_refs(f.read_text()) == [], f


# ---------------------------------------------------------------- over a copy of a real project


CORPUS = os.environ.get("REPORT_TEST_CORPUS")


@pytest.mark.skipif(not CORPUS, reason="set REPORT_TEST_CORPUS to a copy of a real project")
def test_the_report_over_a_corpus_copy(tmp_path):
    root = Path(CORPUS)
    dest = tmp_path / "report.html"
    assert grade.main(["report", "--project", str(root), "--html", "--out", str(dest)]) == 0
    html = dest.read_text()
    meta = report_meta(html)
    print(json.dumps({k: meta[k] for k in ("engine", "panel_state", "contrast")}, indent=2)[:4000])
    assert external_refs(html) == []
    assert html.count('<section class="panel"') == len(grade.PANELS)
    assert not re.search(r"\bidle\b", html, re.I)
    assert meta["panel_state"]["containment"]["producer"] == "finding.raised_stage"
    for p in meta["contrast"]["pairs"]:
        assert grade.contrast_ratio(grade.srgb(p["ink"]), grade.srgb(p["ground"])) >= 4.5, p


# ---------------------------------------------------------------- the run records the journey needs


def test_without_run_records_the_journey_says_so_instead_of_drawing_zero():
    tl = envelope("timeline", [
        {"change_id": "milestone:910", "kind": "milestone", "grade_record": True, "events": 3,
         "window_start": "2026-09-17T09:00:00-05:00", "window_end": "2026-09-19T12:00:00-05:00",
         "elapsed_wall_minutes": 3658.0, "container_minutes": 400.0, "container_exceeds_elapsed": False,
         "observed_minutes": 0.0, "observed_intervals": [], "observation_sources": [],
         "observation_coverage": "gate runs only",
         "unattributed_minutes": None, "unattributed_share": None,
         "unattributed_reason": "run records not supplied; observed time covers gate runs only",
         "stages": []}], denominators={"milestones": 1, "grade_records": 1}, host_changes=[],
        run_records={"state": "not supplied", "path": None, "sandboxes": None})
    html = render(views_all(timeline=tl))
    assert "run records not supplied; observed time covers gate runs only" in html
    assert "observed 0 min" not in html
    assert "a share of" not in html
    row = report_meta(html)["journey"]["rows"][0]
    assert row["bands"] == [] and row["state"] == "partial-observation"


def test_report_html_reads_the_run_records_from_the_default_place(tmp_path, monkeypatch):
    home = tmp_path / "ash"
    (home / "runs").mkdir(parents=True)
    root = tmp_path / "proj"
    (root / ".milestones").mkdir(parents=True)
    monkeypatch.setenv("AGENT_SANDBOX_HOME", str(home))
    seen = {}

    def fake_run_views(r, runs=None, gap=None, verb="all", timeout=900):
        seen["runs"] = runs
        return views_all()

    monkeypatch.setattr(grade, "run_views", fake_run_views)
    rc = grade.main(["report", "--html", "--project", str(root), "--out", str(tmp_path / "r.html")])
    assert rc == 0
    assert str(seen["runs"]) == str(home / "runs")
    # an absent default is not passed, and the views then say the records were not supplied
    monkeypatch.setenv("AGENT_SANDBOX_HOME", str(tmp_path / "nowhere"))
    grade.main(["report", "--html", "--project", str(root), "--out", str(tmp_path / "r.html")])
    assert seen["runs"] is None
