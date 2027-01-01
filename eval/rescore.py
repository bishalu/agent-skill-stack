#!/usr/bin/env python3
"""Re-score stored eval runs without running any sessions. The `fired` skill list per run is
the raw observation; scoring is derived, so it can be corrected after the fact.

Two ways to score:

  python3 eval/rescore.py eval/results/x.json [corpus.jsonl] [--out rescored.json]
      Against the cases as they are now. A case edited since the run is judged by its new
      expectations, and a case removed since is named and left out.

  python3 eval/rescore.py --as-recorded eval/results/*.json [--out scores.json]
      Against the expectations recorded with each run, so later edits to a case change
      nothing. The rule is the current one: a session passes only when it finished cleanly,
      fired nothing unexpected, and fired at most one owner from eval/owners.json.
      eval/results/corrected-scores.json is written this way.

A stored file is evidence and is only read. --out refuses any existing file that this script
did not write.
"""
import argparse, json, os, sys, importlib.util

ROOT = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("re_", os.path.join(ROOT, "run-eval.py"))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

MARK = "rescoredFrom"   # a key only this script writes, so it can tell its own output from a stored run


def load(path):
    with open(path) as f:
        return json.load(f)


def refuse_overwrite(ap, out):
    """Exit unless `out` is a new file or an earlier rescore."""
    if not os.path.lexists(out):
        return
    try:
        old = load(out)
    except (OSError, ValueError):
        old = None
    if not isinstance(old, dict) or MARK not in old:
        ap.error(f"refusing --out {out}: it exists and is not a rescore. A stored run stays as recorded")


def stored_status(run):
    """The session's status. Runs stored before `status` existed carry only `error`, and any
    error there means the session did not finish cleanly."""
    error = run.get("error")
    if run.get("status", "ok") != "ok":
        return run["status"]
    if error is None:
        return "ok"
    return "timeout" if error == "timeout" else "api_error"


def as_recorded(run):
    """The stored verdict fields under the current pass rule. The owner count is taken again
    from the raw `fired` list, because eval/owners.json lists more owners than older runs knew.
    A session first scored as a failure stays one."""
    ids = {mod.PHASES.resolve(x) for x in run["fired"]}
    res = {**run, "status": stored_status(run)}
    res["duplicate_owner"] = run["duplicate_owner"] or len(ids & set(mod.PHASES.owners)) > 1
    res["pass"] = run["pass"] and mod.passes(res)
    return res


def recorded_scores(paths):
    """Original and corrected scores for each stored run, with every session that changed."""
    runs = []
    for path in paths:
        agg = load(path)
        if MARK in agg:   # a rescore, which the glob in the usage above also matches
            print(f"  skipped {os.path.basename(path)}: a rescore, not a stored run")
            continue
        before = after = total = dup = 0
        changed = []
        for r in agg["results"]:
            for n, run in enumerate(r["runs_detail"], 1):
                new = as_recorded(run)
                total += 1; before += run["pass"]; after += new["pass"]; dup += new["duplicate_owner"]
                if new["pass"] != run["pass"]:
                    changed.append({"id": r["id"], "run": n, "fired": run["fired"], "reason": mod.why_failed(new)})
        runs.append({"file": os.path.basename(path), "ranAt": agg["ranAt"], "sessions": total,
                     "originalPassed": before, "correctedPassed": after, "duplicateOwnerRuns": dup,
                     "changed": changed})
    return {MARK: "the stored runs named below, by eval/rescore.py --as-recorded", "runs": runs}


def against_corpus(results, corpus):
    agg = load(results)
    with open(corpus) as f:
        cases = {c["id"]: c for c in (json.loads(l) for l in f if l.strip())}
    dup = passed = total = 0
    # A case removed from the corpus since the run was stored keeps its stored scores and is
    # left out of the totals, not scored against an expectation that no longer exists.
    retired = [r["id"] for r in agg["results"] if r["id"] not in cases]
    live = [r for r in agg["results"] if r["id"] in cases]
    for r in live:
        c = cases[r["id"]]
        new = [{**run, **mod.score(c, run["fired"], stored_status(run))} for run in r["runs_detail"]]
        r["runs_detail"] = new
        r["passed"] = sum(1 for s in new if s["pass"])
        r["duplicate_owner_runs"] = sum(1 for s in new if s["duplicate_owner"])
        dup += r["duplicate_owner_runs"]; passed += r["passed"]; total += len(new)
    agg["passRate"] = round(passed / max(1, total), 3); agg["duplicateOwnerRuns"] = dup
    for r in live:
        mark = "ok  " if r["passed"] == len(r["runs_detail"]) else "FAIL"
        print(f"  {mark} {r['passed']}/{len(r['runs_detail'])}  {r['id']:<26} dup:{r['duplicate_owner_runs']}"
              f"  {[s['fired'] for s in r['runs_detail']]}")
        for s in r["runs_detail"]:
            if not s["pass"]:
                print(f"         {mod.why_failed(s)}")
    if retired:
        print(f"\nretired, not rescored: {', '.join(retired)}")
    print(f"\npass {passed}/{total} = {agg['passRate']:.0%}   duplicate-owner runs {dup}")
    return {MARK: os.path.basename(results), **agg}


def main():
    ap = argparse.ArgumentParser(description="Re-score stored eval runs without running sessions. "
                                             "Reads the stored files and never writes them.")
    ap.add_argument("paths", nargs="+", metavar="FILE",
                    help="a stored run, then optionally a corpus; with --as-recorded, any number of stored runs")
    ap.add_argument("--as-recorded", action="store_true",
                    help="keep the expectations stored with each run instead of the current cases")
    ap.add_argument("--out", help="also write the scores here; must not be an existing stored run")
    a = ap.parse_args()
    if not a.as_recorded and len(a.paths) > 2:
        ap.error("give one stored run and at most one corpus, or --as-recorded with several stored runs")
    if a.out:
        refuse_overwrite(ap, a.out)

    if a.as_recorded:
        out = recorded_scores(a.paths)
        for r in out["runs"]:
            print(f"  {r['file']:<52} {r['originalPassed']}/{r['sessions']} -> {r['correctedPassed']}/{r['sessions']}"
                  f"   dup:{r['duplicateOwnerRuns']}")
            for c in r["changed"]:
                print(f"       {c['id']} run{c['run']}: {c['reason']}")
    else:
        out = against_corpus(a.paths[0], a.paths[1] if len(a.paths) == 2 else os.path.join(ROOT, "corpus.jsonl"))
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(out, f, indent=2)
            f.write("\n")
        print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
