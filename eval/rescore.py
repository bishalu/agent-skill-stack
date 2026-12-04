#!/usr/bin/env python3
"""Re-score a stored eval run against the current corpus and OWNERS set, without
re-running any sessions. The `fired` skill list per run is the raw observation;
scoring is derived, so it can be corrected after the fact.

The stored file is evidence and is only read. The rescore is printed; --out also writes
it as JSON to another path, and is refused when that path is the stored file itself.

  python3 eval/rescore.py eval/results/x.json [corpus.jsonl] [--out rescored.json]
"""
import argparse, json, os, sys, importlib.util

ROOT = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("re_", os.path.join(ROOT, "run-eval.py"))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)


def same_file(a, b):
    if os.path.realpath(a) == os.path.realpath(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def main():
    ap = argparse.ArgumentParser(description="Re-score a stored eval run without running sessions. "
                                             "Reads the stored file and never writes it.")
    ap.add_argument("results", help="a stored run, e.g. eval/results/final-corpus.json")
    ap.add_argument("corpus", nargs="?", default=os.path.join(ROOT, "corpus.jsonl"))
    ap.add_argument("--out", help="also write the rescored run here; must not be the stored file")
    a = ap.parse_args()
    if a.out and same_file(a.out, a.results):
        ap.error(f"refusing --out {a.out}: it is the stored run being scored, which stays as recorded")

    agg = json.load(open(a.results))
    cases = {json.loads(l)["id"]: json.loads(l) for l in open(a.corpus) if l.strip()}
    dup = passed = total = 0
    # A case removed from the corpus since the run was stored keeps its stored scores and is
    # left out of the totals, not scored against an expectation that no longer exists.
    retired = [r["id"] for r in agg["results"] if r["id"] not in cases]
    live = [r for r in agg["results"] if r["id"] in cases]
    for r in live:
        c = cases[r["id"]]
        new = []
        for run in r["runs_detail"]:
            s = mod.score(c, run["fired"]); s["error"] = run.get("error"); new.append(s)
        r["runs_detail"] = new
        r["passed"] = sum(1 for s in new if s["pass"])
        r["duplicate_owner_runs"] = sum(1 for s in new if s["duplicate_owner"])
        dup += r["duplicate_owner_runs"]; passed += r["passed"]; total += len(new)
    agg["passRate"] = round(passed / max(1, total), 3); agg["duplicateOwnerRuns"] = dup
    for r in live:
        mark = "ok  " if r["passed"] == len(r["runs_detail"]) else "FAIL"
        print(f"  {mark} {r['passed']}/{len(r['runs_detail'])}  {r['id']:<26} dup:{r['duplicate_owner_runs']}"
              f"  {[s['fired'] for s in r['runs_detail']]}")
    if retired:
        print(f"\nretired, not rescored: {', '.join(retired)}")
    print(f"\npass {passed}/{total} = {agg['passRate']:.0%}   duplicate-owner runs {dup}")
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(agg, f, indent=2)
        print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
