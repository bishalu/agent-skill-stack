#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb>=1.0"]
# ///
"""Derived views over the committed ledgers and the evidence bundles.

Run it with uv, which resolves the one dependency from the inline metadata above and needs no
project file:

    uv run src/milestone-supervisor/views.py --root . timeline
    uv run src/milestone-supervisor/views.py --root . compare
    uv run src/milestone-supervisor/views.py --root . all

Every view is computed at query time and holds no state of its own (R13). Nothing here writes
anything: the two committed ledgers are the authority, and a view is a reading of them that can
be thrown away and rebuilt. Nothing here feeds `budget_guard` or `.milestones/approvals/N.md`
either; those remain the only sources for the decisions they govern. A query informs a decision
and never takes one.

No derived value is restamped with a wall clock at rebuild time (R17): there is no
`generated_at`, no `now()`, and no duration measured against the moment of the query. A view
rebuilt at two different times from unchanged ledgers is byte-identical.

Every reader is lenient per line, skips what it cannot parse, reports the skip count beside the
denominator it belongs to, and exits 0 (R18).

When duckdb cannot be imported, every verb answers `unknown` and exits 0 rather than raising:
a missing query engine is a thing the view does not know, not a crash.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------- grade.py, for the rules it already owns

def _load_grade():
    """grade.py beside this file: parse_iso, ledger_order, Chain, stream_usage and the enums.

    Imported rather than restated, so the ordering rule, the failure-class vocabulary and the
    per-message timestamp reader have exactly one implementation. grade.py imports only the
    standard library, so this import is safe on the path where duckdb is absent.
    """
    try:
        spec = importlib.util.spec_from_file_location("grade_for_views", HERE / "grade.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:  # a views run must not die because grade.py moved
        return None


grade = _load_grade()


def parse_iso(s):
    if grade is not None:
        return grade.parse_iso(s)
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, AttributeError, TypeError):
        return None
    return t if t.tzinfo else t.astimezone()


def ledger_order(records: list[dict]) -> list[dict]:
    """(at, seq), with the file position standing in for an absent seq. grade.py owns the rule."""
    if grade is not None:
        return grade.ledger_order(records)
    return list(records)


# ---------------------------------------------------------------- vocabulary

# The eight step statuses U4 settled. Anything else is out of vocabulary: reported by the
# data-quality view, counted in reach as unclassified, and never silently read as a pass.
# grade.py holds the tuple, because the report buckets by it too and two copies would drift; the
# literal here is the fallback for the path where grade.py could not be loaded at all.
STEP_STATUSES = getattr(grade, "STEP_STATUSES", None) or (
    "pass", "fail", "fail: deadline spent", "not run: censored",
    "not run: deadline spent", "not run: not selected", "not run: sandbox-only",
    "not admitted")
# The statuses that mean the step actually executed and produced an outcome.
EXECUTED_STATUSES = ("pass", "fail", "fail: deadline spent")
# Reach bucket per non-executing status. A status outside the vocabulary lands in
# not_run_unclassified: the live corpus's older bundles record a bare "not run".
REACH_BUCKET = {
    "not run: censored": "censored",
    "not run: deadline spent": "deadline_not_run",
    "not run: not selected": "not_selected",
    "not run: sandbox-only": "sandbox_only",
    "not admitted": "not_admitted",
}
REACH_KEYS = ("executed", "censored", "not_selected", "sandbox_only", "deadline_not_run",
              "not_admitted", "not_run_unclassified")

# The comparison layers, tightest first. A verdict names what was observed, never what caused it:
# two runs disagreeing under an identical recorded environment is evidence of nondeterminism
# somewhere, including in something the probe does not cover, and a digest difference is an
# association, not a cause.
LAYER_IDENTICAL = "identical"
LAYER_ENV_MOVED = "same code, environment moved"
LAYER_STEP_HISTORY = "same gate, different code"
LAYER_NO_DATA = "no data"
LAYER_ORDER = (LAYER_IDENTICAL, LAYER_ENV_MOVED, LAYER_STEP_HISTORY)
# What a group row reports: its most severe finding, most severe first. The no-data answers
# (first-observation, unknown, insufficient-reach) rank below every one of these.
GROUP_SEVERITY = ("suspected-nondeterminism", "environment-associated", "step-history", "repeat")

# R15: only bundles that tested the same bytes are compared.
COMPARABLE_PRODUCED_BY = ("gate", "integrate")

# Keys of the recorded environment that are facts about the environment, beside the probe's own
# `facts` block. `source` and `status` describe how the digest was obtained, not what the
# environment was, so they never take part in the comparison: a log-derived digest differing from
# a probe's in provenance is not a move.
ENV_TOP_KEYS = ("image", "cpus_configured", "memory_configured")

# The containment view is NOT built here. It would key on `finding.raised_stage`, which U3's
# capture only began writing: the field is empty by construction until some milestones have run
# under that capture, and a view over a field with no values is the defect KTD10 corrects. The
# capture shipped; the analysis waits on `raised_stage` acquiring values.
CONTAINMENT_WAITS_ON = "finding.raised_stage"


# ---------------------------------------------------------------- lenient readers


def read_jsonl(path: Path) -> tuple[list[dict], dict]:
    """Every parseable object in a JSONL file, with the denominator it came from (R18)."""
    src = {"path": _rel(path), "lines": 0, "parsed": 0, "skipped": 0, "present": path.is_file()}
    rows: list[dict] = []
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return rows, src
    for line in text.splitlines():
        if not line.strip():
            continue
        src["lines"] += 1
        try:
            d = json.loads(line)
        except ValueError:
            src["skipped"] += 1
            continue
        if not isinstance(d, dict):
            src["skipped"] += 1
            continue
        src["parsed"] += 1
        rows.append(d)
    return rows, src


def read_bundles(evidence_dir: Path) -> tuple[list[dict], dict]:
    """Every readable evidence.json under logs/milestones/evidence/, each tagged with its path."""
    src = {"path": _rel(evidence_dir), "lines": 0, "parsed": 0, "skipped": 0,
           "present": evidence_dir.is_dir()}
    out: list[dict] = []
    if not evidence_dir.is_dir():
        return out, src
    for d in sorted(p for p in evidence_dir.iterdir() if p.is_dir()):
        f = d / "evidence.json"
        if not f.is_file():
            continue
        src["lines"] += 1
        try:
            j = json.loads(f.read_text(errors="replace"))
        except (OSError, ValueError):
            src["skipped"] += 1
            continue
        if not isinstance(j, dict):
            src["skipped"] += 1
            continue
        src["parsed"] += 1
        j["_bundle"] = _bundle_rel(d)
        j["_name"] = d.name
        out.append(j)
    return out, src


def read_chain(path: Path) -> tuple[list[str], dict]:
    src = {"path": _rel(path), "lines": 0, "parsed": 0, "skipped": 0, "present": path.is_file()}
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return [], src
    src["lines"] = src["parsed"] = len(lines)
    return lines, src


_ROOT: Path = Path(".")


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(_ROOT))
    except ValueError:
        return str(p)


def _bundle_rel(d: Path) -> str:
    return "logs/milestones/evidence/" + d.name


# ---------------------------------------------------------------- the corpus


class Corpus:
    """Everything the views read, parsed once and de-duplicated once.

    Authority: the committed ledgers win. A step row the gate-step ledger carries is used as the
    ledger has it. A bundle on disk the ledger does not mention at all is projected at query time
    with source `bundle`, so a project whose ledger predates U4 still gets an answer, and the
    data-quality view says how many rows came from where. A bundle the ledger already covers is
    never re-projected: the derived view never competes with the ledger.
    """

    def __init__(self, root: Path, runs: Path | None = None, observation_gap_minutes: float = 5.0):
        self.root = root
        self.runs = runs
        self.gap = observation_gap_minutes
        ms = root / ".milestones"
        self.events, self.src_events = read_jsonl(ms / "events.jsonl")
        self.grades, self.src_grades = read_jsonl(ms / "grades.jsonl")
        ledger_rows, self.src_gate_steps = read_jsonl(ms / "gate-steps.jsonl")
        self.bundles, self.src_bundles = read_bundles(root / "logs" / "milestones" / "evidence")
        self.chain_lines, self.src_chain = read_chain(root / "logs" / "milestones" / "chain.log")

        self.events = ledger_order(self.events)
        self.bundle_by_rel = {b["_bundle"]: b for b in self.bundles}

        # de-duplicate on U4's step-row identity. A file that already holds duplicates must still
        # report correct denominators, so the duplicates are counted, not merely dropped.
        self.nostart = [r for r in ledger_rows if r.get("kind") == "gate-nostart"]
        raw_steps = [r for r in ledger_rows if r.get("kind") == "gate-step"]
        seen: dict[str, dict] = {}
        self.duplicate_ids: list[str] = []
        for r in ledger_order(raw_steps):
            rid = r.get("id")
            if not isinstance(rid, str):
                rid = "%s#%s#%s" % (r.get("bundle"), r.get("step_index"), r.get("source"))
            if rid in seen:
                self.duplicate_ids.append(rid)
                continue
            r = dict(r)
            r["id"] = rid
            seen[rid] = r
        self.ledger_step_rows = list(seen.values())
        self.ledger_bundles = {r.get("bundle") for r in self.ledger_step_rows if r.get("bundle")}

        self.projected_step_rows = []
        for b in self.bundles:
            if b["_bundle"] in self.ledger_bundles:
                continue
            self.projected_step_rows.extend(project_step_rows(b))
        self.step_rows = self.ledger_step_rows + self.projected_step_rows

        # bundle-level facts the step row does not carry: `selected` (a grouping key, never part
        # of a hash), `dirty` (R15) and `counts`.
        for r in self.step_rows:
            b = self.bundle_by_rel.get(r.get("bundle"))
            r["_selected"] = selected_key(b.get("selected") if b else None)
            r["_selected_known"] = b is not None
            r["_dirty"] = b.get("dirty") if b else None

    # -- sources and denominators -------------------------------------------------

    def sources(self) -> dict:
        return {"events": self.src_events, "grades": self.src_grades,
                "gate_steps": self.src_gate_steps, "bundles": self.src_bundles,
                "chain_log": self.src_chain}

    # -- derived helpers ----------------------------------------------------------

    def grade_by_change(self) -> dict:
        out = {}
        for g in self.grades:
            cid = g.get("change_id") or ("milestone:" + str(g.get("milestone")))
            out[cid] = g
        return out

    def change_ids(self) -> list[str]:
        ids = {e.get("change_id") for e in self.events if isinstance(e.get("change_id"), str)}
        ids |= set(self.grade_by_change())
        for r in self.step_rows:
            if r.get("milestone"):
                ids.add("milestone:" + str(r["milestone"]))
        return sorted(i for i in ids if i)


def selected_key(selected) -> str:
    """The `selected` set as a grouping key. Step selection is not in any hash: a step is only
    ever compared against runs that selected the same steps."""
    if selected is None:
        return "all"
    if isinstance(selected, (list, tuple)):
        return ",".join(sorted(str(s) for s in selected)) or "none"
    return str(selected)


def project_step_rows(b: dict) -> list[dict]:
    """The rows U4 would seal for a bundle the gate-step ledger does not mention.

    Same identity shape, `bundle` as the source, so a ledger row and a projection of the same
    step are never confused and the ledger always wins.
    """
    rel = b["_bundle"]
    rows = []
    for s in b.get("steps") or []:
        if not isinstance(s, dict):
            continue
        facts = s.get("environment") or {}
        status = s.get("environment_status")
        env = {"source": "probe" if (facts or status not in (None, "", "unknown")) else "none",
               "status": status or "unknown", "facts": facts}
        rows.append({
            "schema": 1, "kind": "gate-step", "source": "bundle",
            "id": "%s#%s#bundle" % (rel, s.get("index")), "bundle": rel, "seal": None,
            "milestone": str(b.get("milestone")), "where": b.get("where"),
            "produced_by": b.get("produced_by"), "sha": b.get("sha"), "tree": b.get("tree"),
            "definition_hash": b.get("definition_hash"),
            "gate_content_hash": b.get("gate_content_hash"),
            "run_verdict": b.get("verdict"), "run_exit": b.get("exit"),
            "run_started_at": b.get("started_at"), "run_finished_at": b.get("finished_at"),
            "at": b.get("finished_at") or b.get("started_at"),
            "step_index": s.get("index"), "step": s.get("name"), "step_kind": s.get("kind"),
            "sandbox_only": bool(s.get("sandbox_only")), "status": s.get("status"),
            "exit": s.get("exit"), "duration_ms": s.get("duration_ms"), "log": s.get("log"),
            "log_sha256": s.get("log_sha256"), "log_verified": None,
            "failure_signature": s.get("failure_signature"), "environment": env,
        })
    return rows


# ---------------------------------------------------------------- the environment digest


def env_digest(env) -> dict:
    """The environment facts a comparison may read, key by key.

    `source` and `status` are left out on purpose: they say how the digest was obtained, not what
    the environment was. A log-derived digest and a probe's digest of the same environment must
    compare equal.
    """
    if not isinstance(env, dict):
        return {}
    out: dict[str, str] = {}
    facts = env.get("facts")
    if isinstance(facts, dict):
        for k, v in facts.items():
            out[str(k)] = v
    for k in ENV_TOP_KEYS:
        if k in env:
            out[k] = env[k]
    return out


def env_source(env) -> str:
    if isinstance(env, dict) and env.get("source"):
        return str(env["source"])
    return "none"


def known(v) -> bool:
    """U1's rule: `unknown` is no evidence. An absent, blank or literally unknown value can
    neither establish that two environments are equal nor that one moved."""
    if v is None:
        return False
    s = str(v).strip()
    return bool(s) and s.lower() != "unknown"


def env_relation(a: dict, b: dict) -> str:
    """same | moved | unknown, read key by key.

    A key unknown on either side is no evidence for that key. A pair whose only difference is an
    unknown answers `unknown`, never `moved`: without this rule every bundle sealed before the
    probe existed would read as an environment move against every probed one.
    """
    shared = sorted(k for k in set(a) | set(b) if known(a.get(k)) and known(b.get(k)))
    if not shared:
        return "unknown"
    for k in shared:
        if str(a[k]).strip() != str(b[k]).strip():
            return "moved"
    return "same"


# ---------------------------------------------------------------- duckdb


class Engine:
    """A duckdb connection with the corpus loaded as tables.

    The ledgers and the bundles are read at query time into an in-memory database; nothing is
    persisted and no cache is kept. Lenient parsing happens in Python first, because a per-line
    skip count is part of the answer (R18) and a loader that drops bad lines silently is not.
    """

    def __init__(self, con, corpus: Corpus):
        self.con = con
        self.corpus = corpus
        self._load()

    def _load(self):
        c, k = self.con, self.corpus
        c.execute('CREATE TABLE events ("ord" INTEGER, "type" VARCHAR, change_id VARCHAR, '
                  'change_kind VARCHAR, event_at VARCHAR, seq BIGINT, raw VARCHAR)')
        _insert(c, "INSERT INTO events VALUES (?,?,?,?,?,?,?)", [
            (i, str(e.get("type") or ""), str(e.get("change_id") or ""),
             change_kind(e.get("change_id")), str(e.get("at") or ""),
             e.get("seq") if isinstance(e.get("seq"), int) and not isinstance(e.get("seq"), bool) else None,
             json.dumps(e, sort_keys=True))
            for i, e in enumerate(k.events, 1)])
        c.execute('CREATE TABLE steps (id VARCHAR, source VARCHAR, bundle VARCHAR, milestone VARCHAR, '
                  'produced_by VARCHAR, dirty BOOLEAN, tree VARCHAR, gate_content_hash VARCHAR, '
                  'definition_hash VARCHAR, step VARCHAR, step_index BIGINT, status VARCHAR, '
                  'exit_code BIGINT, duration_ms BIGINT, selected VARCHAR, env_source VARCHAR, '
                  'run_started_at VARCHAR, run_finished_at VARCHAR)')
        _insert(c, "INSERT INTO steps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (r.get("id"), r.get("source"), r.get("bundle"), str(r.get("milestone") or ""),
             r.get("produced_by"), r.get("_dirty"), r.get("tree"), r.get("gate_content_hash"),
             r.get("definition_hash"), r.get("step"), _int(r.get("step_index")), r.get("status"),
             _int(r.get("exit")), _int(r.get("duration_ms")), r.get("_selected"),
             env_source(r.get("environment")), r.get("run_started_at"), r.get("run_finished_at"))
            for r in k.step_rows])
        c.execute('CREATE TABLE bundles (bundle VARCHAR, milestone VARCHAR, produced_by VARCHAR, '
                  'dirty BOOLEAN, tree VARCHAR, gate_content_hash VARCHAR, definition_hash VARCHAR, '
                  'verdict VARCHAR, selected VARCHAR, started_at VARCHAR, finished_at VARCHAR)')
        _insert(c, "INSERT INTO bundles VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
            (b["_bundle"], str(b.get("milestone") or ""), b.get("produced_by"), b.get("dirty"),
             b.get("tree"), b.get("gate_content_hash"), b.get("definition_hash"), b.get("verdict"),
             selected_key(b.get("selected")), b.get("started_at"), b.get("finished_at"))
            for b in k.bundles])
        c.execute("CREATE TABLE grades (change_id VARCHAR, milestone VARCHAR, elapsed_minutes DOUBLE, "
                  "container_minutes DOUBLE, gate_failures BIGINT, integrate_failures BIGINT)")
        _insert(c, "INSERT INTO grades VALUES (?,?,?,?,?,?)", [
            (cid, str(g.get("milestone") or ""), _num(g.get("elapsed_minutes")),
             _num(g.get("container_minutes")), _int(g.get("gate_failures")),
             _int(g.get("integrate_failures")))
            for cid, g in sorted(k.grade_by_change().items())])

    def q(self, sql: str, params: list | None = None) -> list[dict]:
        cur = self.con.execute(sql, params or [])
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _insert(con, sql: str, rows: list) -> None:
    """An empty table is a fact, not an error: duckdb's executemany refuses an empty batch."""
    if rows:
        con.executemany(sql, rows)


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def change_kind(cid) -> str:
    if isinstance(cid, str) and ":" in cid:
        return cid.split(":", 1)[0]
    return "unknown"


# ---------------------------------------------------------------- 1. milestone timeline


def view_timeline(eng: Engine) -> dict:
    k = eng.corpus
    grades = k.grade_by_change()
    counts = {r["change_id"]: r["n"] for r in eng.q(
        "SELECT change_id, count(*) AS n FROM events GROUP BY change_id")}
    stages = defaultdict(list)
    for e in k.events:
        if e.get("type") == "stage" and e.get("change_id"):
            stages[e["change_id"]].append({"stage": e.get("stage"), "at": e.get("at")})
    windows = event_windows(k)
    observed = observed_intervals(k)
    records = run_records_state(k)
    partial = records["state"] != "read"
    rows, host = [], []
    for cid in k.change_ids():
        g = grades.get(cid)
        start, end = windows.get(cid, (None, None))
        if g:
            start = g.get("started_at") or start
            end = g.get("accepted_at") or end
        iv = merge_intervals(observed.get(cid, []), parse_iso(start), parse_iso(end))
        obs_minutes = round(sum((b - a).total_seconds() for a, b in iv) / 60.0, 4)
        elapsed = _num(g.get("elapsed_minutes")) if g else None
        container = _num(g.get("container_minutes")) if g else None
        # Without the run records only the gate runs are observed, and elapsed minus that is the
        # residual of a partial observation, not a finding: it is stated as unknown, with why (R20).
        unattributed = round(elapsed - obs_minutes, 4) if (elapsed is not None and not partial) else None
        share = round(unattributed / elapsed, 6) if (elapsed not in (None, 0) and unattributed is not None) else None
        row = {
            "change_id": cid, "kind": change_kind(cid), "grade_record": g is not None,
            "events": counts.get(cid, 0), "window_start": start, "window_end": end,
            # Elapsed wall-clock time and summed concurrent container time are separate
            # quantities: parallel milestones make the second exceed the first (R17a).
            "elapsed_wall_minutes": elapsed, "container_minutes": container,
            "container_exceeds_elapsed": (container > elapsed) if (container is not None and elapsed is not None) else None,
            # What was observed, as intervals. A gap between observations is unattributed: the
            # view states the remainder and its share and never says what was happening in it.
            "observed_minutes": obs_minutes, "observed_intervals": [
                {"from": a.isoformat(), "to": b.isoformat()} for a, b in iv],
            "observation_sources": sorted({s for s, _, _ in observed.get(cid, [])}),
            "observation_coverage": PARTIAL_COVERAGE if partial else FULL_COVERAGE,
            "unattributed_minutes": unattributed, "unattributed_share": share,
            "unattributed_reason": PARTIAL_REASON if (partial and elapsed is not None) else None,
            "stages": stages.get(cid, []),
        }
        (host if row["kind"] != "milestone" else rows).append(row)
    return {
        "view": "timeline", "engine": eng.engine_name, "sources": k.sources(),
        "denominators": {"change_ids": len(rows) + len(host), "milestones": len(rows),
                         "host_changes": len(host), "grade_records": len(grades),
                         "events_parsed": k.src_events["parsed"],
                         "events_skipped": k.src_events["skipped"]},
        # Whether the sandbox run records were read: without them the observed time covers the
        # gate runs only, and every row says so rather than presenting a missing input as zero.
        "run_records": records,
        # host:* changes are not milestones. They keep their own facet and never enter a
        # per-milestone chart.
        "host_changes": host, "rows": rows,
    }


FULL_COVERAGE = "gate runs, containers and agent messages"
PARTIAL_COVERAGE = "gate runs only"
PARTIAL_REASON = "run records not supplied; observed time covers gate runs only"


def run_records_state(k: Corpus) -> dict:
    if k.runs is None:
        return {"state": "not supplied", "path": None, "sandboxes": None}
    if not k.runs.is_dir():
        return {"state": "missing", "path": str(k.runs), "sandboxes": None}
    return {"state": "read", "path": str(k.runs),
            "sandboxes": sum(1 for p in k.runs.iterdir() if p.is_dir())}


def event_windows(k: Corpus) -> dict:
    out: dict[str, list] = {}
    for e in k.events:
        cid, t = e.get("change_id"), parse_iso(e.get("at"))
        if not cid or t is None:
            continue
        out.setdefault(cid, []).append(t)
    return {cid: (min(ts).isoformat(), max(ts).isoformat()) for cid, ts in out.items()}


def observed_intervals(k: Corpus) -> dict:
    """Intervals in which something was observed happening, per change id.

    Three sources: the gate runs the bundles record, and — when --runs points at the sandbox run
    records — the container start and finish times, and the per-message timestamps in the
    transcripts. grade.py's stream_usage already reads those timestamps and then discards them
    after its window check; here they are kept (R17a).

    These are intervals on the wall clock, merged where they overlap, so the total is time in
    which something was observed. It is deliberately not the same quantity as summed container
    minutes, which counts concurrent containers twice and can exceed the wall-clock window.
    Nothing between two observations is attributed to anything.
    """
    out: dict[str, list] = defaultdict(list)
    seen = set()
    for r in k.step_rows:
        b = r.get("bundle")
        if b in seen:
            continue
        seen.add(b)
        a, z = parse_iso(r.get("run_started_at")), parse_iso(r.get("run_finished_at"))
        if a is None or z is None or z < a:
            continue
        out["milestone:" + str(r.get("milestone"))].append(("gate-run", a, z))
    for cid, iv in run_record_intervals(k).items():
        out[cid].extend(iv)
    return out


def run_record_intervals(k: Corpus) -> dict:
    """Container runs and agent-message spans from the sandbox run records, attributed to the
    milestone that owned the sandbox at the time (chain.log decides the owner, as grade.py's
    container accounting already does)."""
    if k.runs is None or grade is None or not k.runs.is_dir():
        return {}
    chain = grade.Chain("\n".join(k.chain_lines))
    add: dict[str, list] = defaultdict(list)
    for sandbox in sorted(p for p in k.runs.iterdir() if p.is_dir()):
        try:
            data = json.loads((sandbox / "run.json").read_text(errors="replace"))
        except (OSError, ValueError):
            data = {}
        for c in (data.get("containers") or []):
            if not isinstance(c, dict):
                continue
            a, z = parse_iso(c.get("started_at")), parse_iso(c.get("finished_at"))
            if a is None or z is None or z <= a:
                continue
            owner = chain.owner_at(sandbox.name, a)
            if owner:
                add["milestone:" + str(owner)].append(("container", a, z))
        try:
            msgs = grade.stream_usage(sandbox / "agent-home" / "claude" / "projects")
        except Exception:
            continue
        times = sorted(t for t in (m.get("ts") for m in msgs.values()) if t is not None)
        for a, z in cluster(times, k.gap):
            owner = chain.owner_at(sandbox.name, a)
            if owner:
                add["milestone:" + str(owner)].append(("agent-messages", a, z))
    return add


def cluster(times: list, gap_minutes: float) -> list[tuple]:
    """Consecutive observations into intervals. A gap wider than the threshold ends an interval
    and the time in it stays unattributed."""
    out, start, prev = [], None, None
    for t in times:
        if start is None:
            start = prev = t
            continue
        if (t - prev).total_seconds() > gap_minutes * 60.0:
            out.append((start, prev))
            start = t
        prev = t
    if start is not None:
        out.append((start, prev))
    return [(a, b) for a, b in out if b > a]


def merge_intervals(intervals: list, lo, hi) -> list[tuple]:
    got = []
    for _, a, b in sorted(intervals, key=lambda x: (x[1], x[2])):
        if lo is not None and b < lo:
            continue
        if hi is not None and a > hi:
            continue
        a = max(a, lo) if lo is not None else a
        b = min(b, hi) if hi is not None else b
        if b > a:
            got.append((a, b))
    merged: list[list] = []
    for a, b in got:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


# ---------------------------------------------------------------- 2. layered step comparison


def comparable_rows(k: Corpus) -> tuple[list[dict], dict]:
    """R15's filter, with the reason each bundle was dropped.

    produced_by outside gate|integrate goes first, then dirty, so the three counts partition the
    bundles and a denominator can be asserted against them.
    """
    excluded = {"produced_by": 0, "dirty": 0, "unreadable": 0}
    keep_bundle: dict[str, bool] = {}
    for b in sorted({r.get("bundle") for r in k.step_rows if r.get("bundle")}):
        ev = k.bundle_by_rel.get(b)
        rows = [r for r in k.step_rows if r.get("bundle") == b]
        produced = ev.get("produced_by") if ev else (rows[0].get("produced_by") if rows else None)
        dirty = ev.get("dirty") if ev else None
        if produced not in COMPARABLE_PRODUCED_BY:
            excluded["produced_by"] += 1
            keep_bundle[b] = False
        elif dirty is not False:
            # Not-false covers both a dirty run and a bundle whose dirty flag cannot be read. A
            # run whose cleanliness is unknown did not demonstrably test the same bytes.
            if dirty is True:
                excluded["dirty"] += 1
            else:
                excluded["unreadable"] += 1
            keep_bundle[b] = False
        else:
            keep_bundle[b] = True
    return [r for r in k.step_rows if keep_bundle.get(r.get("bundle"))], excluded


def view_compare(eng: Engine) -> dict:
    k = eng.corpus
    rows, excluded = comparable_rows(k)
    by_id = {r["id"]: r for r in rows}
    # The grouping itself is a query: one group per (step, selected set).
    eng.con.execute("CREATE OR REPLACE TEMP TABLE comparable AS SELECT * FROM steps WHERE id IN "
                    "(SELECT unnest(?::VARCHAR[]))", [sorted(by_id) or [""]])
    groups = eng.q("SELECT step, selected, count(*) AS n FROM comparable "
                   "WHERE step IS NOT NULL GROUP BY step, selected ORDER BY step, selected")
    env_sources: dict[str, int] = defaultdict(int)
    for r in rows:
        env_sources[env_source(r.get("environment"))] += 1
    out_rows = []
    for g in groups:
        members = [by_id[r["id"]] for r in eng.q(
            "SELECT id FROM comparable WHERE step = ? AND selected = ? ORDER BY id",
            [g["step"], g["selected"]])]
        out_rows.append(compare_group(g["step"], g["selected"], members))
    return {
        "view": "compare", "engine": eng.engine_name, "sources": k.sources(),
        "denominators": {
            "step_rows_read": len(k.ledger_step_rows) + len(k.duplicate_ids) + len(k.projected_step_rows),
            "step_rows_after_dedup": len(k.step_rows),
            "duplicate_step_row_ids": len(k.duplicate_ids),
            "step_rows_from_ledger": len(k.ledger_step_rows),
            "step_rows_projected_from_bundles": len(k.projected_step_rows),
            "step_rows_comparable": len(rows),
            "gate_nostart_rows": len(k.nostart),
            "comparison_groups": len(out_rows),
        },
        "excluded": excluded,
        "environment_sources": dict(sorted(env_sources.items())),
        # Every disagreement at the identical or environment-moved layer, across every group, so
        # a reader never has to walk the rows to find the one thing that most needs finding.
        "disagreements": [dict(p, step=r["step"], selected=r["selected"])
                          for r in out_rows for p in r["disagreements"]],
        "rows": out_rows,
    }


def compare_group(step_name: str, selected: str, members: list[dict]) -> dict:
    """The answer for one step, at the tightest layer that has data.

    Decision order, exactly:
      1. split the group into executed observations and the ones the run never reached (R16);
      2. an observation missing `tree` or `gate_content_hash` cannot take part;
      3. pair the remaining observations and classify each pair:
         same tree and same gate content  -> the environment decides, key by key:
             same  -> identical
             moved -> same code, environment moved
             unknown -> no data (an unknown key is no evidence either way)
         same gate content, different tree -> same gate, different code
         different gate content           -> not comparable, no layer
      4. each pair's verdict names what it observed (pair_verdict);
      5. the row reports the most severe pair verdict in GROUP_SEVERITY's order, with how many
         pairs said it; KTD2's tightest-layer answer is kept beside it as `tightest`, because it
         answers one pair and would let an agreeing pair bury a disagreement in a group summary.
    """
    reach = {kk: 0 for kk in REACH_KEYS}
    executed, unreached = [], []
    for m in members:
        st = m.get("status")
        if st in EXECUTED_STATUSES:
            reach["executed"] += 1
            executed.append(m)
        else:
            reach[REACH_BUCKET.get(st, "not_run_unclassified")] += 1
            unreached.append(m)
    reach["total"] = len(members)

    observations = [{
        "id": m["id"], "bundle": m.get("bundle"), "source": m.get("source"),
        "milestone": m.get("milestone"), "tree": m.get("tree"),
        "gate_content_hash": m.get("gate_content_hash"),
        "definition_hash": m.get("definition_hash"),
        # The run's own start, so a reader ordering observations in time reads the record rather
        # than the timestamp inside a bundle's directory name.
        "run_started_at": m.get("run_started_at"),
        "environment_source": env_source(m.get("environment")),
        "environment_digest": env_digest(m.get("environment")),
        "status": m.get("status"), "exit": m.get("exit"),
        "outcome": "pass" if m.get("status") == "pass" else "fail",
        # What the failing step's own record says went wrong, and where its log is: the retry
        # rule declines an environment-associated retry only when this names a version or
        # toolchain mismatch.
        "failure_signature": m.get("failure_signature"), "log": m.get("log"),
    } for m in sorted(executed, key=lambda x: x["id"])]

    # The members the run never produced an outcome for, listed rather than only counted. `reach`
    # says how many; this says which, so a reader (and the report's step-by-run matrix) can draw a
    # cell that did not run as its own state instead of leaving a hole where a cell should be. It
    # takes no part in any pair or verdict: a step with no outcome is not an observation.
    # `exit` is carried because it is the one field that separates the two runs that share the
    # status "not run: deadline spent" -- a step the deadline was already spent on when it was
    # reached records exit 124, and a step the halt swept up after it never started and records
    # none. R6 keeps that difference; dropping it here would lose it again.
    unreached_rows = [{
        "id": m["id"], "bundle": m.get("bundle"), "source": m.get("source"),
        "milestone": m.get("milestone"), "status": m.get("status"), "exit": m.get("exit"),
        "reach_bucket": REACH_BUCKET.get(m.get("status"), "not_run_unclassified"),
        "in_vocabulary": m.get("status") in STEP_STATUSES,
        "tree": m.get("tree"), "gate_content_hash": m.get("gate_content_hash"),
        "definition_hash": m.get("definition_hash"),
        "run_started_at": m.get("run_started_at"),
    } for m in sorted(unreached, key=lambda x: x["id"])]

    answer = {
        "step": step_name, "selected": selected,
        "tree": sorted({o["tree"] for o in observations if o["tree"]}),
        "gate_content_hash": sorted({o["gate_content_hash"] for o in observations
                                     if o["gate_content_hash"]}),
        "definition_hash": sorted({o["definition_hash"] for o in observations if o["definition_hash"]}),
        "reach": reach,
        "pass_rate": {"passed": sum(1 for o in observations if o["outcome"] == "pass"),
                      "executed": len(observations)},
        "observations": observations,
        "unreached": unreached_rows,
    }

    identified = [o for o in observations
                  if o["tree"] and (o["gate_content_hash"] or o["definition_hash"])]
    pairs = []
    for i in range(len(identified)):
        for j in range(i + 1, len(identified)):
            a, b = identified[i], identified[j]
            pairs.append(classify_pair(a, b))
    for p in pairs:
        p["verdict"] = pair_verdict(p)
    answer["pairs"] = pairs
    # A disagreement at the identical or environment-moved layer is the finding this view exists
    # to surface. Every such pair is listed here with its own layer and verdict, and the same list
    # is collected view-wide.
    answer["disagreements"] = [p for p in pairs
                               if p["layer"] in (LAYER_IDENTICAL, LAYER_ENV_MOVED) and not p["agree"]]
    counts: dict[str, int] = defaultdict(int)
    for p in pairs:
        counts[p["verdict"]] += 1
    answer["verdict_counts"] = dict(sorted(counts.items()))

    # KTD2's tightest-layer answer, kept under its own name. It is the right answer for one pair
    # and the wrong one for a group: a group holding an agreeing pair at the identical layer
    # reads `repeat` there even when a second pair disagreed one layer out.
    tightest = None
    for layer in LAYER_ORDER:
        here = [p for p in pairs if p["layer"] == layer]
        if not here:
            continue
        disagreeing = [p for p in here if not p["agree"]]
        if layer == LAYER_STEP_HISTORY:
            verdict = "step-history"
        elif disagreeing:
            verdict = "suspected-nondeterminism" if layer == LAYER_IDENTICAL else "environment-associated"
        else:
            verdict = "repeat"
        tightest = {"layer": layer, "verdict": verdict, "pairs_at_layer": len(here),
                    "disagreeing_pairs_at_layer": len(disagreeing)}
        break

    # The group row carries its most severe finding and how many pairs said it. Severity is
    # GROUP_SEVERITY's order; the no-data answers rank below all of it and are decided below.
    for verdict in GROUP_SEVERITY:
        said = [p for p in pairs if p["verdict"] == verdict]
        if not said:
            continue
        layer = said[0]["layer"] if verdict != "repeat" else next(
            lay for lay in LAYER_ORDER if any(p["layer"] == lay for p in said))
        here = [p for p in pairs if p["layer"] == layer]
        answer.update({"layer": layer, "verdict": verdict, "verdict_count": len(said),
                       "pairs_at_layer": len(here),
                       "disagreeing_pairs_at_layer": sum(1 for p in here if not p["agree"]),
                       "gate_identity": one_identity(said), "tightest": tightest})
        return answer

    # No layer has a pair. Say which kind of nothing it is.
    answer["tightest"] = None
    answer["verdict_count"] = 0
    answer["layer"] = LAYER_NO_DATA
    answer["pairs_at_layer"] = 0
    answer["disagreeing_pairs_at_layer"] = 0
    # No layer was reached, but the pairs may still have been settled on an identity: knowing
    # they ran different gates is itself an answer the identity produced.
    answer["gate_identity"] = one_identity(pairs)
    unreached_n = reach["censored"] + reach["deadline_not_run"] + reach["not_run_unclassified"]
    reasons = sorted({p["reason"] for p in pairs})
    if not identified and observations:
        answer.update({"verdict": "unknown", "reason": "missing-identity"})
    elif len(observations) < 2 and unreached_n:
        answer.update({"verdict": "insufficient-reach", "reason": "rarely-reached"})
    elif len(observations) == 1:
        answer.update({"verdict": "first-observation", "reason": "seen-once"})
    elif not observations:
        answer.update({"verdict": "unknown", "reason": "no-executed-observation"})
    elif len(reasons) == 1:
        answer.update({"verdict": "unknown", "reason": reasons[0]})
    elif reasons:
        answer.update({"verdict": "unknown", "reason": "mixed: " + ", ".join(reasons)})
    else:
        answer.update({"verdict": "unknown", "reason": "missing-identity"})
    return answer


def pair_verdict(p: dict) -> str:
    """What one pair on its own says. The layer decides the vocabulary; agreement decides which
    word in it. A pair that reached no layer says `unknown`, and its reason says why."""
    if p["layer"] == LAYER_STEP_HISTORY:
        return "step-history"
    if p["layer"] == LAYER_NO_DATA:
        return "unknown"
    if p["agree"]:
        return "repeat"
    return "suspected-nondeterminism" if p["layer"] == LAYER_IDENTICAL else "environment-associated"


def one_identity(pairs: list[dict]) -> str | None:
    """The identity a set of pairs agreed on, "mixed" when they used both, None when none did."""
    got = sorted({p["gate_identity"] for p in pairs if p.get("gate_identity")})
    return got[0] if len(got) == 1 else ("mixed" if got else None)


def gate_identity(a: dict, b: dict) -> tuple[bool | None, str | None]:
    """Did this pair run the same gate, and on which identity was that settled?

    `gate_content_hash` is the identity. When BOTH sides lack one — every bundle sealed before
    U2 — an equal `definition_hash` stands in, and only then.

    Why that direction is sound and the other is not. definition_hash concatenates the driver's
    own bytes and both config files whole, so it changes on every install and every unrelated
    config edit: it SPLITS runs that ran the same gate. Splitting is an under-grouping error. So
    two bundles sharing a definition_hash certainly ran the same gate content — the fallback can
    only ever group runs that gate content would also have grouped, never runs it would have
    separated. The reverse move, keying on definition_hash generally, is unsound for exactly the
    same reason: it would split pairs the content hash joins, and it is NOT what this does. When
    either side carries a gate_content_hash, that hash decides and definition_hash is ignored;
    when only one side carries one, the pair is not comparable at all, because the two hashes are
    never mixed across a pair.

    Returns (same_gate, identity) where identity is "content-hash", "definition-hash-fallback",
    or None when the pair carries no usable identity.
    """
    ga, gb = a["gate_content_hash"], b["gate_content_hash"]
    if ga and gb:
        return ga == gb, "content-hash"
    if ga or gb:
        return None, None  # one side has the identity and the other does not: never mix them
    da, db = a["definition_hash"], b["definition_hash"]
    if da and db:
        return da == db, "definition-hash-fallback"
    return None, None


def classify_pair(a: dict, b: dict) -> dict:
    same_tree = a["tree"] == b["tree"]
    same_gate, identity = gate_identity(a, b)
    agree = a["outcome"] == b["outcome"]
    pair = {"a": a["id"], "b": b["id"], "agree": agree, "gate_identity": identity,
            "environment_sources": sorted({a["environment_source"], b["environment_source"]})}
    if same_gate is None:
        pair.update({"layer": LAYER_NO_DATA, "reason": "missing-identity"})
        return pair
    if not same_gate:
        pair.update({"layer": LAYER_NO_DATA, "reason": "different-gate"})
        return pair
    if not same_tree:
        pair.update({"layer": LAYER_STEP_HISTORY, "reason": "same-gate-different-tree"})
        return pair
    rel = env_relation(a["environment_digest"], b["environment_digest"])
    if rel == "same":
        pair.update({"layer": LAYER_IDENTICAL, "reason": "environment-equal-on-every-known-key"})
    elif rel == "moved":
        pair.update({"layer": LAYER_ENV_MOVED, "reason": "environment-digest-differs"})
    else:
        pair.update({"layer": LAYER_NO_DATA, "reason": "environment-unknown"})
    return pair


# ---------------------------------------------------------------- 3. attempt sequence


def view_attempts(eng: Engine) -> dict:
    k = eng.corpus
    rows = []
    per: dict[str, int] = defaultdict(int)
    for e in k.events:
        cid = e.get("change_id")
        if not cid:
            continue
        if e.get("type") == "integrate":
            kind, result = "integrate", e.get("result")
        elif e.get("type") == "finding" and e.get("stage") == "gate" \
                and str(e.get("title") or "").startswith("gate FAIL"):
            kind, result = "gate", "fail"
        else:
            continue
        per[cid] += 1
        fc = e.get("failure_class")
        rows.append({
            "change_id": cid, "kind_of_change": change_kind(cid), "attempt": per[cid],
            "at": e.get("at"), "attempt_kind": kind, "where": e.get("where"), "result": result,
            "failure_class": fc if isinstance(fc, str) else None,
            "failure_class_source": (grade.failure_class_source(e) if grade else
                                     (e.get("failure_class_source") or "unclassified")),
            "failed_step": e.get("failed_step") or e.get("step"), "bundle": e.get("bundle"),
        })
    classes = eng.q("SELECT json_extract_string(raw, '$.failure_class') AS failure_class, count(*) AS n "
                    "FROM events WHERE \"type\" = 'integrate' AND json_extract_string(raw, '$.result') = 'fail' "
                    "GROUP BY 1 ORDER BY 1")
    return {"view": "attempts", "engine": eng.engine_name, "sources": k.sources(),
            "denominators": {"attempts": len(rows), "changes": len(per),
                             "events_parsed": k.src_events["parsed"],
                             "events_skipped": k.src_events["skipped"]},
            "failure_classes": classes, "rows": rows}


# ---------------------------------------------------------------- 4. approvals


def view_approvals(eng: Engine) -> dict:
    k = eng.corpus
    buckets: dict[tuple, list] = defaultdict(list)
    total = 0
    for e in k.events:
        if e.get("type") != "approval":
            continue
        total += 1
        granter = e.get("granted_by") or "unrecorded"
        buckets[(str(granter), str(e.get("item_kind") or "unrecorded"))].append(e)
    rows = [{"granted_by": g, "item_kind": kind, "count": len(v),
             "change_ids": sorted({str(x.get("change_id")) for x in v}),
             "approvals": sorted({str(x.get("approval")) for x in v if x.get("approval")})}
            for (g, kind), v in sorted(buckets.items())]
    return {"view": "approvals", "engine": eng.engine_name, "sources": k.sources(),
            "denominators": {"approval_events": total, "granter_kind_pairs": len(rows),
                             "events_parsed": k.src_events["parsed"],
                             "events_skipped": k.src_events["skipped"]},
            "rows": rows}


# ---------------------------------------------------------------- 5. first pass against rework


def view_cost_split(eng: Engine) -> dict:
    """Reported in attempts and container minutes; money only where it was measured.

    The committed ledgers carry no per-attempt spend: the grade record's estimate is a
    per-milestone total, and apportioning it across attempts would invent a number. So the total
    is stated, the apportionment is explicitly null, and the split that can be measured — gate
    step time, which the step rows carry per run — is reported instead. Beside it, each row
    carries the grade record's phase_cost as it is: that is measured per phase from each phase's
    own session transcripts, never apportioned, and null for a record without it.
    """
    k = eng.corpus
    attempts = view_attempts(eng)["rows"]
    grades = k.grade_by_change()
    per_change: dict[str, dict] = {}
    first_seen: dict[tuple, bool] = {}
    for a in attempts:
        cid = a["change_id"]
        r = per_change.setdefault(cid, {"first_pass": 0, "rework": 0})
        key = (cid, a["attempt_kind"])
        if key not in first_seen:
            first_seen[key] = True
            r["first_pass"] += 1
        else:
            r["rework"] += 1
    # bundle order per milestone decides first pass from rework for the measured gate time
    order: dict[str, list[str]] = defaultdict(list)
    dur = eng.q("SELECT milestone, bundle, min(run_started_at) AS started, "
                "sum(coalesce(duration_ms, 0)) AS ms, count(*) AS steps FROM steps "
                "GROUP BY milestone, bundle ORDER BY milestone, started, bundle")
    per_bundle: dict[str, dict] = {}
    for d in dur:
        order[d["milestone"]].append(d["bundle"])
        per_bundle[d["bundle"]] = d
    rows = []
    for cid in sorted(set(per_change) | {"milestone:" + m for m in order} | set(grades)):
        if change_kind(cid) != "milestone":
            continue
        att = per_change.get(cid, {"first_pass": 0, "rework": 0})
        m = cid.split(":", 1)[1]
        fp = rw = 0.0
        for i, b in enumerate(order.get(m, [])):
            mins = round((per_bundle[b]["ms"] or 0) / 60000.0, 4)
            if i == 0:
                fp += mins
            else:
                rw += mins
        g = grades.get(cid)
        rows.append({
            "change_id": cid,
            "attempts": {"first_pass": att["first_pass"], "rework": att["rework"],
                         "total": att["first_pass"] + att["rework"]},
            "gate_runs": {"first_pass": 1 if order.get(m) else 0,
                          "rework": max(0, len(order.get(m, [])) - 1),
                          "total": len(order.get(m, []))},
            "gate_step_minutes": {"first_pass": round(fp, 4), "rework": round(rw, 4),
                                  "total": round(fp + rw, 4)},
            "milestone_container_minutes": _num(g.get("container_minutes")) if g else None,
            "milestone_container_minutes_apportioned": None,
            # measured per phase in the grade record (grade.py phase_cost), carried as it is
            "phase_cost": g.get("phase_cost") if g else None,
        })
    return {"view": "cost-split", "engine": eng.engine_name, "sources": k.sources(),
            "denominators": {"changes": len(rows), "attempts": len(attempts),
                             "bundles_with_step_time": len(per_bundle)},
            "apportionment": {
                "milestone_container_minutes_apportioned": None,
                "why": "the committed ledgers carry no per-attempt spend or per-attempt container "
                       "time; a per-milestone total split across attempts would be a number the "
                       "ledgers never recorded",
            },
            "rows": rows}


# ---------------------------------------------------------------- acceptance, with deviations


def view_acceptance(eng: Engine) -> dict:
    k = eng.corpus
    accepted = [e for e in k.events if e.get("type") == "acceptance"]
    by_seq: dict[int, dict] = {}
    rows = []
    for i, e in enumerate(accepted, 1):
        seq = e.get("seq") if isinstance(e.get("seq"), int) and not isinstance(e.get("seq"), bool) else None
        row = {
            "change_id": e.get("change_id"), "criterion": e.get("criterion"),
            "verdict": e.get("verdict"), "status": e.get("status"), "at": e.get("at"), "seq": seq,
            "order": i, "criterion_text": e.get("criterion_text"),
            "evidence_kind": e.get("evidence_kind"), "step": e.get("step"),
            "applicability": e.get("applicability"),
            "applicability_reason": e.get("applicability_reason"),
            "supersedes_seq": e.get("supersedes_seq"),
            "deviation": e.get("deviation"), "deviation_rationale": e.get("deviation_rationale"),
            "deviation_approval": e.get("deviation_approval"),
            "current": False, "superseded_by_seq": None,
        }
        rows.append(row)
        if seq is not None:
            by_seq[seq] = row
    # A row that supersedes another names it; the earlier row is kept and marked, never erased.
    # A no-longer-applicable row says the criterion stopped applying from then on. It does not
    # unmake the evidence recorded before it.
    for r in rows:
        s = r.get("supersedes_seq")
        if isinstance(s, int) and s in by_seq:
            by_seq[s]["superseded_by_seq"] = r["seq"]
    latest: dict[tuple, dict] = {}
    for r in rows:
        latest[(r["change_id"], r["criterion"])] = r
    for r in latest.values():
        r["current"] = True
    for r in rows:
        if r["superseded_by_seq"] is not None:
            r["current"] = False
    deviations = [r for r in rows if r.get("deviation")]
    counts = eng.q("SELECT json_extract_string(raw, '$.verdict') AS verdict, count(*) AS n "
                   "FROM events WHERE \"type\" = 'acceptance' GROUP BY 1 ORDER BY 1")
    return {"view": "acceptance", "engine": eng.engine_name, "sources": k.sources(),
            "denominators": {"acceptance_events": len(rows), "criteria": len(latest),
                             "deviations": len(deviations),
                             "superseded": sum(1 for r in rows if r["superseded_by_seq"] is not None)},
            "verdicts": counts, "deviations": deviations, "rows": rows}


# ---------------------------------------------------------------- 6. data quality


RE_CHAIN_GATE_FAIL = re.compile(r"^gate FAIL exit=\d+ milestone=(\S+) ")
RE_CHAIN_GATE_FAIL_BUDGETED = re.compile(
    r"^gate FAIL exit=\d+ milestone=(\S+) .* where=(?:sandbox|host-integrate|sandbox-integration) ")


def comparison_identity_summary(eng: Engine) -> dict:
    """Which identity each comparison group was settled on.

    A group resolved by the definition_hash fallback is counted separately from one resolved by
    a gate_content_hash, so nobody has to guess how much of an answer rests on the weaker key.
    """
    rows = view_compare(eng)["rows"]
    counts = {"content-hash": 0, "definition-hash-fallback": 0, "mixed": 0, "unresolved": 0}
    for r in rows:
        counts[r.get("gate_identity") or "unresolved"] += 1
    return {"denominator": len(rows), **counts,
            "groups_answering_at_a_layer": sum(1 for r in rows if r["layer"] != LAYER_NO_DATA),
            "groups_on_missing_identity": sum(1 for r in rows
                                              if r.get("reason") == "missing-identity")}


def view_data_quality(eng: Engine) -> dict:
    k = eng.corpus

    # -- the three-way attempt-count reconciliation. Each source's count is reported and the
    # disagreement is named; no source is declared the winner, because they measure three
    # different things and the view has no standing to pick one.
    chain_raw: dict[str, int] = defaultdict(int)
    chain_budget: dict[str, int] = defaultdict(int)
    for line in k.chain_lines:
        m = RE_CHAIN_GATE_FAIL.match(line)
        if m:
            chain_raw[m.group(1)] += 1
        m = RE_CHAIN_GATE_FAIL_BUDGETED.match(line)
        if m:
            chain_budget[m.group(1)] += 1
    ev_budget: dict[str, int] = defaultdict(int)
    for e in k.events:
        cid = e.get("change_id")
        if not isinstance(cid, str) or not cid.startswith("milestone:"):
            continue
        n = cid.split(":", 1)[1]
        if e.get("type") == "integrate" and e.get("result") == "fail" and e.get("failed_step"):
            ev_budget[n] += 1
        elif e.get("type") == "finding" and e.get("stage") == "gate" \
                and str(e.get("title") or "").startswith("gate FAIL"):
            ev_budget[n] += 1
    grade_fail: dict[str, tuple] = {}
    for cid, g in k.grade_by_change().items():
        if not cid.startswith("milestone:"):
            continue
        gf, integ = _int(g.get("gate_failures")), _int(g.get("integrate_failures"))
        total = None if (gf is None and integ is None) else (gf or 0) + (integ or 0)
        grade_fail[cid.split(":", 1)[1]] = (total, gf, integ)
    names = sorted(set(chain_raw) | set(chain_budget) | set(ev_budget) | set(grade_fail))
    recon = []
    for n in names:
        chain = chain_raw.get(n, 0)
        gr, gf, integ = grade_fail.get(n, (None, None, None))
        bud = max(ev_budget.get(n, 0), chain_budget.get(n, 0))
        seen = {v for v in (chain, gr, bud) if v is not None}
        recon.append({"milestone": n, "chain_log": chain, "grade_record": gr,
                      # the two components, because a reader comparing against a figure quoted
                      # elsewhere needs to see which of them was quoted
                      "grade_gate_failures": gf, "grade_integrate_failures": integ,
                      "budget_guard": bud,
                      "chain_log_matching_budget_pattern": chain_budget.get(n, 0),
                      "events_matching_budget_rule": ev_budget.get(n, 0),
                      "agrees": len(seen) <= 1,
                      "note": None if len(seen) <= 1 else
                      "three sources, three questions: chain_log counts every logged gate failure "
                      "whatever its route, grade_record counts the failures the grade pass "
                      "attributed, and budget_guard counts only the routes its own pattern matches. "
                      "The view reports all three and names the disagreement; it does not pick one"})

    # -- conflicting evidence within one run. This is a data-quality defect, never a comparison
    # verdict: a disagreement across runs and a disagreement inside one run are different facts.
    conflicts, checks = [], 0
    for r in k.step_rows:
        checks += 1
        st, ex = r.get("status"), r.get("exit")
        if not isinstance(ex, int) or isinstance(ex, bool):
            continue
        if st == "pass" and ex != 0:
            conflicts.append({"kind": "status-exit-disagreement", "id": r["id"], "bundle": r.get("bundle"),
                              "step": r.get("step"), "status": st, "exit": ex,
                              "detail": "the step is recorded pass with a non-zero exit"})
        elif st in ("fail", "fail: deadline spent") and ex == 0:
            conflicts.append({"kind": "status-exit-disagreement", "id": r["id"], "bundle": r.get("bundle"),
                              "step": r.get("step"), "status": st, "exit": ex,
                              "detail": "the step is recorded a failure with exit 0"})
    for b in k.bundles:
        checks += 1
        counts = b.get("counts")
        if not isinstance(counts, dict):
            continue
        actual: dict[str, dict] = defaultdict(lambda: {"passed": 0, "total": 0})
        for s in b.get("steps") or []:
            if not isinstance(s, dict) or s.get("sandbox_only") and s.get("status") == "not run: sandbox-only":
                continue
            kind = str(s.get("kind") or "unknown")
            actual[kind]["total"] += 1
            if s.get("status") == "pass":
                actual[kind]["passed"] += 1
        for kind, want in sorted(counts.items()):
            if not isinstance(want, dict):
                continue
            got = actual.get(kind)
            if got is None or got["passed"] != want.get("passed") or got["total"] != want.get("total"):
                conflicts.append({"kind": "counts-do-not-match-steps", "bundle": b["_bundle"],
                                  "step_kind": kind, "recorded": want,
                                  "from_steps": got or {"passed": 0, "total": 0},
                                  "detail": "the bundle's counts block disagrees with its own steps"})

    vocab: dict[str, int] = defaultdict(int)
    out_of: dict[str, int] = defaultdict(int)
    for r in k.step_rows:
        st = r.get("status")
        key = st if isinstance(st, str) else "null"
        if st in STEP_STATUSES:
            vocab[key] += 1
        else:
            out_of[key] += 1

    missing_identity = [{"bundle": b["_bundle"], "tree": bool(b.get("tree")),
                         "gate_content_hash": bool(b.get("gate_content_hash"))}
                        for b in k.bundles if not b.get("tree") or not b.get("gate_content_hash")]

    views_lines = len(Path(__file__).read_text().splitlines())
    return {
        "view": "data-quality", "engine": eng.engine_name, "sources": k.sources(),
        "denominators": {
            "step_rows_after_dedup": len(k.step_rows), "bundles": len(k.bundles),
            "events_parsed": k.src_events["parsed"], "grades_parsed": k.src_grades["parsed"],
            "chain_log_lines": k.src_chain["lines"],
            "unparseable_lines": {"events": k.src_events["skipped"], "grades": k.src_grades["skipped"],
                                  "gate_steps": k.src_gate_steps["skipped"],
                                  "bundles": k.src_bundles["skipped"]},
        },
        "duplicate_step_row_ids": {"count": len(k.duplicate_ids),
                                   "denominator": len(k.step_rows) + len(k.duplicate_ids),
                                   "ids": sorted(set(k.duplicate_ids))},
        "attempt_reconciliation": {"denominator": len(recon), "rows": recon,
                                   "disagreeing": sum(1 for r in recon if not r["agrees"])},
        "within_run_conflicts": {"denominator": checks, "count": len(conflicts), "rows": conflicts},
        "step_status_vocabulary": {"denominator": len(k.step_rows), "in_vocabulary": dict(sorted(vocab.items())),
                                   "out_of_vocabulary": dict(sorted(out_of.items()))},
        "gate_nostart": {"count": len(k.nostart),
                         "rows": [{"milestone": r.get("milestone"), "where": r.get("where"),
                                   "reason": r.get("reason"), "at": r.get("at"), "id": r.get("id")}
                                  for r in k.nostart]},
        "bundles_missing_comparison_identity": {"denominator": len(k.bundles),
                                                "count": len(missing_identity),
                                                "rows": missing_identity},
        "step_row_sources": {"ledger": len(k.ledger_step_rows),
                             "projected_from_bundles": len(k.projected_step_rows)},
        "comparison_identity": comparison_identity_summary(eng),
        "machinery_series": {
            "views_py_lines": views_lines,
            "note": "views.py joined the machinery line count in the milestone this landed in, so "
                    "that milestone's machinery_lines steps up once as a one-off; the step is the "
                    "new file, not code growth in the existing ones",
        },
        "deferred": {
            "containment": "not built: it would key on %s, which U3's capture only began writing "
                           "and which has no values yet" % CONTAINMENT_WAITS_ON,
        },
    }


# ---------------------------------------------------------------- the plan's own arithmetic


def view_bundle_arithmetic(eng: Engine) -> dict:
    """The bundle figures, grouped rather than asserted.

    The plan states its figures came from reading every evidence.json and grouping. This runs
    that grouping so the arithmetic is checkable.
    """
    k = eng.corpus
    on_disk = eng.q("SELECT count(*) AS n FROM bundles")[0]["n"]
    excluded = {"produced_by": 0, "dirty": 0, "unreadable": 0}
    comparable = []
    for b in k.bundles:
        if b.get("produced_by") not in COMPARABLE_PRODUCED_BY:
            excluded["produced_by"] += 1
        elif b.get("dirty") is True:
            excluded["dirty"] += 1
        elif b.get("dirty") is not False:
            excluded["unreadable"] += 1
        else:
            comparable.append(b)
    rels = sorted(b["_bundle"] for b in comparable)
    trees = eng.q("SELECT tree, count(*) AS n, list(bundle ORDER BY bundle) AS bundles FROM bundles "
                  "WHERE bundle IN (SELECT unnest(?::VARCHAR[])) GROUP BY tree ORDER BY n DESC, tree",
                  [rels or [""]])
    defs = eng.q("SELECT definition_hash, count(*) AS n, list(bundle ORDER BY bundle) AS bundles "
                 "FROM bundles GROUP BY definition_hash ORDER BY n DESC, definition_hash")
    groups = [{"tree": t["tree"], "size": t["n"], "bundles": list(t["bundles"])}
              for t in trees if t["n"] > 1]
    pairs = sum(t["n"] * (t["n"] - 1) // 2 for t in trees)
    with_gch = sum(1 for b in k.bundles if b.get("gate_content_hash"))
    return {
        "view": "bundle-arithmetic", "engine": eng.engine_name, "sources": k.sources(),
        "denominators": {"bundles": on_disk, "readable": k.src_bundles["parsed"],
                         "unreadable": k.src_bundles["skipped"]},
        "bundles_on_disk": on_disk,
        "comparable_bundles": len(comparable),
        "excluded": excluded,
        "distinct_trees": len(trees),
        "same_tree_pairs": pairs,
        "same_tree_groups": groups,
        "largest_tree_group": ({"tree": trees[0]["tree"], "size": trees[0]["n"]} if trees else None),
        "largest_definition_hash_group": ({"definition_hash": defs[0]["definition_hash"],
                                           "size": defs[0]["n"], "bundles": list(defs[0]["bundles"])}
                                          if defs else None),
        "definition_hash_groups": [{"definition_hash": d["definition_hash"], "size": d["n"]}
                                   for d in defs],
        "bundles_with_gate_content_hash": with_gch,
        "rows": [{"bundle": b["_bundle"], "milestone": str(b.get("milestone")),
                  "produced_by": b.get("produced_by"), "dirty": b.get("dirty"),
                  "tree": b.get("tree"), "gate_content_hash": b.get("gate_content_hash"),
                  "definition_hash": b.get("definition_hash"), "verdict": b.get("verdict"),
                  "selected": selected_key(b.get("selected"))}
                 for b in sorted(k.bundles, key=lambda x: x["_bundle"])],
    }


# ---------------------------------------------------------------- the CLI


VIEWS = {
    "timeline": view_timeline,
    "compare": view_compare,
    "attempts": view_attempts,
    "approvals": view_approvals,
    "cost-split": view_cost_split,
    "acceptance": view_acceptance,
    "data-quality": view_data_quality,
    "bundle-arithmetic": view_bundle_arithmetic,
}


def unavailable(name: str, reason: str) -> dict:
    """The answer when the query engine is not here. `unknown` is an answer; a traceback is not."""
    body = {"view": name, "engine": "unavailable", "answer": "unknown", "reason": reason,
            "sources": {}, "denominators": {}, "rows": []}
    if name == "all":
        body["views"] = {v: {"view": v, "engine": "unavailable", "answer": "unknown",
                             "reason": reason, "sources": {}, "denominators": {}, "rows": []}
                         for v in sorted(VIEWS)}
    return body


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="views.py",
        description="Derived views over .milestones/events.jsonl, .milestones/gate-steps.jsonl, "
                    ".milestones/grades.jsonl and logs/milestones/evidence/. Reads only; writes "
                    "nothing; feeds no decision.")
    ap.add_argument("--root", default=".", help="the project root (default: the working directory)")
    ap.add_argument("--runs", default=None,
                    help="the sandbox run records, for the per-message timestamps the timeline "
                         "reports as observed intervals (default: not read)")
    ap.add_argument("--observation-gap-minutes", type=float, default=5.0,
                    help="a gap wider than this ends an observed interval; the time in it stays "
                         "unattributed (default: 5)")
    ap.add_argument("--indent", type=int, default=2, help="JSON indent (default: 2)")
    ap.add_argument("verb", choices=sorted(VIEWS) + ["all", "containment"],
                    help="the view to compute; `all` computes every one")
    return ap


def main(argv: list[str] | None = None) -> int:
    global _ROOT
    args = parser().parse_args(argv)
    if args.verb == "containment":
        sys.stderr.write(
            "containment is not built: it would key on %s, which U3's capture only began writing, "
            "so the field has no values yet. A view over a field that is empty by construction "
            "reports a shape rather than a fact. The capture shipped; the analysis waits.\n"
            % CONTAINMENT_WAITS_ON)
        return 2
    root = Path(args.root).resolve()
    _ROOT = root
    try:
        import duckdb  # noqa: F401  the query engine, declared in the PEP 723 block above
    except Exception as exc:
        print(json.dumps(unavailable(args.verb, "duckdb is unavailable: %s" % exc),
                         indent=args.indent, sort_keys=False))
        return 0
    corpus = Corpus(root, Path(args.runs).resolve() if args.runs else None,
                    args.observation_gap_minutes)
    try:
        eng = Engine(duckdb.connect(), corpus)
    except Exception as exc:
        # The engine is here but would not answer. That is a different thing from the dependency
        # being absent, and it says so rather than borrowing the absent-dependency wording.
        body = unavailable(args.verb, "the duckdb query engine failed: %s" % exc)
        body["engine"] = "error"
        if "views" in body:
            for v in body["views"].values():
                v["engine"] = "error"
        print(json.dumps(body, indent=args.indent, sort_keys=False))
        return 0
    eng.engine_name = "duckdb %s" % getattr(duckdb, "__version__", "unknown")
    if args.verb == "all":
        out = {"view": "all", "engine": eng.engine_name, "sources": corpus.sources(),
               "denominators": {"views": len(VIEWS)},
               "views": {name: fn(eng) for name, fn in sorted(VIEWS.items())}}
    else:
        out = VIEWS[args.verb](eng)
    print(json.dumps(out, indent=args.indent, sort_keys=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
