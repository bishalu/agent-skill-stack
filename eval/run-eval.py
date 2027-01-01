#!/usr/bin/env python3
"""Routing eval: run each corpus prompt through a real headless Claude Code session
and record which skills actually fired.

Not a self-report. The session has the whole stack installed; every Skill tool call
in the stream is a real routing decision. Mutating tools are disallowed and the run
is cut short once routing has happened, so a case costs a routing decision, not a
full workflow.

Each session runs in a fresh copy of eval/fixture/ with its own git repo, outside this
repo, so this repo's instructions never reach it. A case passes only when its session
finished cleanly and fired nothing the case does not list.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time, concurrent.futures as cf, collections, contextlib, datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(ROOT, "fixture")
BRANCHES = os.path.join(ROOT, "branches")

DRY_RUN = (
    "ROUTING DRY RUN. Do not perform the task, do not investigate, do not read files "
    "beyond what a skill itself requires. Decide which skills apply and invoke them; "
    "if none apply, invoke none. As soon as the skills you selected have loaded, stop "
    "and reply with the single word DONE. Never invoke the same skill twice."
)



class SkillPhases:
    """eval/owners.json: which skills own a lifecycle phase, and which do not."""

    def __init__(self, owners, non_owners, aliases, checked_against):
        self.owners, self.non_owners, self.aliases = owners, non_owners, aliases
        self.checked_against = checked_against
        self.known = set(owners) | set(non_owners)

    @classmethod
    def parse(cls, raw):
        """Check the shape on load, so a bad edit fails here and names the entry."""
        owners, non_owners, aliases = raw["owners"], raw["nonOwners"], raw["aliases"]
        checked = raw["checkedAgainst"]
        for name, table in (("owners", owners), ("aliases", aliases), ("checkedAgainst", checked)):
            if not isinstance(table, dict) or not all(isinstance(v, str) and v for v in table.values()):
                raise ValueError(f"owners.json: {name} must map names to non-empty strings")
        if not isinstance(non_owners, list) or not all(isinstance(v, str) for v in non_owners):
            raise ValueError("owners.json: nonOwners must be a list of skill ids")
        both = sorted(set(owners) & set(non_owners))
        if both:
            raise ValueError(f"owners.json: listed as owner and non-owner: {', '.join(both)}")
        lost = sorted(set(aliases.values()) - set(owners) - set(non_owners))
        if lost:
            raise ValueError(f"owners.json: aliases point at unlisted skills: {', '.join(lost)}")
        return cls(owners, non_owners, aliases, checked)

    def resolve(self, name):
        """The full id for a name. Cases and older result files use bare names, such as
        ce-work for compound-engineering:ce-work. A name with a plugin prefix is never
        matched to another plugin's skill, and an unknown name is returned unchanged."""
        name = self.aliases.get(name, name)
        if name in self.known or ":" in name:
            return name
        same = [k for k in self.known if last_part(k) == name]
        return same[0] if len(same) == 1 else name

    def unclassified(self, ids):
        """The full ids in neither list. A bare name is not matched to a plugin's skill here:
        a new skill that reuses a known name still has to be classified."""
        return sorted(i for i in ids if self.aliases.get(i, i) not in self.known)


def last_part(skill_id):
    return skill_id.rsplit(":", 1)[-1]


with open(os.path.join(ROOT, "owners.json")) as _f:
    PHASES = SkillPhases.parse(json.load(_f))


def git(repo, *args):
    """Run git in a session repo. The GIT_* variables a git hook sets would point it at the
    repo the hook runs for, so they are dropped. The user's hooks and global ignore file are
    switched off, so every machine builds the same repo."""
    unset = [x for v in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR",
                         "GIT_OBJECT_DIRECTORY") for x in ("-u", v)]
    subprocess.run(["env", *unset, "git", "-C", repo, "-c", "user.name=Dev", "-c", "user.email=dev@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                    "-c", "core.excludesFile=/dev/null", *args],
                   check=True, capture_output=True, text=True)


def refuse_instructions_above(repo):
    """Claude Code reads CLAUDE.md and .claude/ from every parent folder of its cwd."""
    d = os.path.dirname(repo)
    while True:
        for name in ("CLAUDE.md", "CLAUDE.local.md", ".claude"):
            if os.path.lexists(os.path.join(d, name)):
                sys.exit(f"refusing to run the eval: {os.path.join(d, name)} would apply to every session. "
                         "Point TMPDIR at a folder with none above it.")
        if os.path.dirname(d) == d:
            return
        d = os.path.dirname(d)


@contextlib.contextmanager
def session_repo(branch=None):
    """A fresh copy of the fixture as its own git repo, in a temp folder that is deleted
    afterwards. With a branch, eval/branches/<branch>.patch is committed on top of main, so
    a review case has a real diff. The patch's first line is the commit message."""
    top = os.path.realpath(tempfile.mkdtemp(prefix="app-"))
    repo = os.path.join(top, "app")
    try:
        refuse_instructions_above(repo)
        shutil.copytree(FIXTURE, repo, ignore=shutil.ignore_patterns(".git"))
        git(repo, "init", "--quiet", "--template=", "--initial-branch=main")
        git(repo, "add", "--all")
        git(repo, "commit", "--quiet", "-m", "Initial commit")
        if branch:
            patch = os.path.join(BRANCHES, branch + ".patch")
            with open(patch) as f:
                message = f.readline().strip()
            git(repo, "checkout", "--quiet", "-b", branch)
            git(repo, "apply", "--index", patch)
            git(repo, "commit", "--quiet", "-m", message)
        yield repo
    finally:
        shutil.rmtree(top, ignore_errors=True)


def read_stream(text):
    """(skills in call order, models that answered, the result event or None)"""
    skills, models, result = [], [], None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("type") == "assistant":
            model = d["message"].get("model")
            # Claude Code writes its own error text as a message from "<synthetic>".
            if model and model != "<synthetic>" and model not in models:
                models.append(model)
            for c in d["message"].get("content", []):
                if c.get("type") == "tool_use" and c["name"] == "Skill":
                    n = (c.get("input") or {}).get("skill") or (c.get("input") or {}).get("command")
                    if n:
                        skills.append(str(n).lstrip("/"))
        elif d.get("type") == "result":
            result = d
    return skills, models, result


def run_once(prompt, cwd, model=None, timeout=420):
    """One session. status is one of:
      ok         a result event that is not an error, and exit code 0
      timeout    still running after `timeout` seconds
      api_error  the result event says is_error. Its subtype can still read "success".
      no_result  no result event, or a non-zero exit after one that looked fine
    """
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--permission-mode", "bypassPermissions",
           "--disallowedTools", "Edit", "Write", "NotebookEdit", "Bash", "Agent", "Task",
           "WebFetch", "WebSearch",
           "--append-system-prompt", DRY_RUN]
    if model:
        cmd += ["--model", model]
    started = time.monotonic()
    try:
        p = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        out, stderr, code = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, stderr, code = e.stdout or b"", b"", None
    duration = round(time.monotonic() - started, 1)
    skills, models, result = read_stream(out.decode("utf-8", "replace"))
    result = result or {}
    if code is None:
        status, error = "timeout", f"no finish within {timeout} s"
    elif result.get("is_error"):
        status, error = "api_error", f"{result.get('subtype')}: {str(result.get('result') or '')[:200]}"
    elif not result:
        status = "no_result"
        error = f"no result event, exit code {code}: {stderr.decode('utf-8', 'replace').strip()[:200]}"
    elif code != 0:
        status, error = "no_result", f"exit code {code} after the result event"
    else:
        status, error = "ok", None
    return {"status": status, "error": error, "skills": skills, "models": models,
            "modelUsage": result.get("modelUsage") or {}, "cost": result.get("total_cost_usd") or 0.0,
            "durationSeconds": duration}


def run_case(case, model=None, timeout=420):
    """Every attempt at one session, the last one being the one to score. There is one retry,
    and only for an API error before the first skill call: nothing was routed yet, so the
    retry cannot replace a routing decision with a better one."""
    attempts = []
    while True:
        with session_repo(case.get("branch")) as repo:
            attempts.append(run_once(case["prompt"], repo, model, timeout))
        last = attempts[-1]
        if len(attempts) == 2 or last["status"] != "api_error" or last["skills"]:
            return attempts


def score(case, fired, status):
    """Score one session. Each way to fail has its own field, and any of them fails the case."""
    ids = {PHASES.resolve(x) for x in fired}
    owners = ids & set(PHASES.owners)
    allowed_owners = {PHASES.resolve(x) for x in case.get("owner_any", [])}
    required = {PHASES.resolve(x): x for x in case.get("require", [])}
    allowed = {PHASES.resolve(x) for x in case.get("allow", [])}
    # A bare name in `forbid` covers that skill from every plugin.
    forbidden = set(case.get("forbid", []))
    res = {
        "status": status,
        "fired": sorted(set(fired)),
        "owners_fired": sorted(owners),
        "duplicate_owner": len(owners) > 1,
        # owner_optional: a lifecycle owner is welcome but not required — the work may be
        # small enough that the supporting skill alone is the right answer.
        "owner_ok": (not owners) if case.get("expect_no_owner")
                    else (not owners or bool(owners & allowed_owners)) if case.get("owner_optional")
                    else bool(owners & allowed_owners) if allowed_owners else True,
        "missing_support": sorted(name for i, name in required.items() if i not in ids),
        "forbidden_fired": sorted(i for i in ids if i in forbidden or last_part(i) in forbidden),
        "unexpected": sorted(ids - allowed_owners - set(required) - allowed),
    }
    res["pass"] = passes(res)
    return res


def passes(res):
    return (res["status"] == "ok" and res["owner_ok"] and not res["duplicate_owner"]
            and not res["missing_support"] and not res["forbidden_fired"] and not res["unexpected"])


def why_failed(res):
    """The failed fields of a scored session, for the printed line."""
    out = [] if res["status"] == "ok" else [f"status: {res['status']}"]
    out += [] if res["owner_ok"] else ["wrong or missing owner"]
    out += ["duplicate owner"] if res["duplicate_owner"] else []
    for field, label in (("missing_support", "missing"), ("forbidden_fired", "forbidden"), ("unexpected", "unexpected")):
        out += [f"{label}: {', '.join(res[field])}"] if res[field] else []
    return "; ".join(out)


def read_cases(lines):
    return [json.loads(l) for l in lines if l.strip() and not l.startswith("//")]


def measure_listing():
    """Run scripts/check-listing.py from a session repo, as the sessions will run; exit on BLOCK."""
    with tempfile.TemporaryDirectory() as d, session_repo() as repo:
        out = os.path.join(d, "listing.json")
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(ROOT), "scripts", "check-listing.py"),
                            "--strict", "--cwd", repo, "--json", out])
        if p.returncode != 0 or not os.path.exists(out):
            sys.exit("refusing to run the eval: the skill listing check did not pass (see above). "
                     "A sweep over budget measures usage ranking, not routing.")
        return json.load(open(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=os.path.join(ROOT, "corpus.jsonl"))
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--case", default=None, help="filter by id substring")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=420, help="seconds before a session counts as failed")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    with open(a.corpus) as f:
        cases = read_cases(f)
    if a.case:
        cases = [c for c in cases if a.case in c["id"]]
    if a.tag:
        cases = [c for c in cases if a.tag in c.get("tags", [])]

    # Every session bumps skillUsage in ~/.claude.json, which is the order Claude Code truncates
    # an over-budget listing in, so a sweep over budget would change the ordering it measures.
    # Measure the listing the sessions will see first, and refuse to run when it is blocked.
    listing = measure_listing()

    jobs = [(c, i) for c in cases for i in range(a.runs)]
    print(f"{len(cases)} cases x {a.runs} runs = {len(jobs)} sessions\n", flush=True)
    results = collections.defaultdict(list)
    total_cost = 0.0
    with cf.ThreadPoolExecutor(max_workers=a.jobs) as ex:
        futs = {ex.submit(run_case, c, a.model, a.timeout): (c, i) for c, i in jobs}
        for f in cf.as_completed(futs):
            c, i = futs[f]
            attempts = f.result()
            r = attempts[-1]
            total_cost += sum(x["cost"] for x in attempts)
            sc = score(c, r["skills"], r["status"])
            sc.update(error=r["error"], models=r["models"], durationSeconds=r["durationSeconds"], attempts=attempts)
            results[c["id"]].append(sc)
            flag = "ok  " if sc["pass"] else "FAIL"
            print(f"  {flag} {c['id']:<26} run{i+1}  [{', '.join(sc['fired']) or '-'}]"
                  + (f"  {why_failed(sc)}" if not sc["pass"] else "")
                  + (f"  !{r['error']}" if r["error"] else "")
                  + ("  (retried)" if len(attempts) > 1 else ""), flush=True)

    print()
    summary, hard_fail = [], 0
    for c in cases:
        rs = results[c["id"]]
        p = sum(1 for r in rs if r["pass"])
        dup = sum(1 for r in rs if r["duplicate_owner"])
        hard_fail += dup
        summary.append(dict(id=c["id"], tags=c.get("tags", []), prompt=c["prompt"],
                            passed=p, runs=len(rs), duplicate_owner_runs=dup, runs_detail=rs))
        print(f"  {p}/{len(rs)}  {c['id']:<26} dup-owner:{dup}")
    scored = [r for rs in results.values() for r in rs]
    statuses = collections.Counter(r["status"] for r in scored)
    agg = dict(ranAt=datetime.datetime.now().isoformat(timespec="seconds"),
               model=a.model or "session default",
               modelsUsed=sorted({m for r in scored for x in r["attempts"] for m in x["models"]}), runs=a.runs,
               cases=len(cases), sessions=len(jobs),
               passRate=round(sum(s["passed"] for s in summary) / max(1, len(jobs)), 3),
               statuses=dict(statuses), duplicateOwnerRuns=hard_fail, costUsd=round(total_cost, 2),
               listingChars=listing["listingChars"], listingVerdict=listing["verdict"],
               claudeCodeVersion=listing["claudeCodeVersion"], results=summary)
    out = a.out or os.path.join(ROOT, "results", f"run-{datetime.date.today().isoformat()}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(agg, open(out, "w"), indent=2)
    print(f"\npass rate {agg['passRate']:.0%}   not finished cleanly {len(scored) - statuses['ok']}   "
          f"duplicate-owner runs {hard_fail}   cost ${agg['costUsd']}   -> {out}")
    sys.exit(1 if hard_fail else 0)


if __name__ == "__main__":
    main()
