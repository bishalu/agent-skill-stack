#!/usr/bin/env python3
"""Which local tickets are ready to dispatch, which are blocked, which are done.

    python3 frontier.py <path>        # an issues/ directory, or any directory above one

Reads the one-file-per-ticket format `/to-tickets` writes to
`.scratch/<slug>/issues/NN-<slug>.md` and prints JSON on stdout:

    {"issues_dir": "...", "ready": [...], "blocked": [...], "done": [...]}

A ticket is **ready** when every ticket it is blocked by is done and no agent has
recorded a `## Blockers` section in it. Done is `**Status:** done`, the one value
`references/ticket-prompt.md` tells the agent to write.
"""
import glob, json, os, re, sys

TICKET = re.compile(r"^(\d+)-(.+)\.md$")
HEADING = re.compile(r"^#\s+(?:\d+\s*[:.]\s*)?(.+?)\s*$", re.M)
BLOCKERS = re.compile(r"^##+\s+Blockers\b", re.M | re.I)


def field(text, name):
    m = re.search(rf"^\*\*{name}:\*\*\s*(.*)$", text, re.M | re.I)
    return (m.group(1) if m else "").strip()


def issues_dir(start):
    for cand in [start, os.path.join(start, "issues"),
                 *sorted(glob.glob(os.path.join(start, ".scratch", "*", "issues"))),
                 *sorted(glob.glob(os.path.join(start, "*", "issues")))]:
        if os.path.isdir(cand) and any(TICKET.match(f) for f in os.listdir(cand)):
            return cand
    sys.exit(f"frontier: no ticket files named NN-<slug>.md under {start}")


def read(d):
    """Every ticket in the directory, keyed by number, blockers still unresolved."""
    tickets = {}
    for name in sorted(os.listdir(d)):
        m = TICKET.match(name)
        if not m:
            continue
        text = open(os.path.join(d, name), encoding="utf-8").read()
        title = HEADING.search(text)
        tickets[int(m.group(1))] = dict(
            n=int(m.group(1)), slug=m.group(2), path=os.path.join(d, name),
            title=title.group(1) if title else m.group(2),
            status=field(text, "Status") or "unknown",
            blocked_by_raw=field(text, "Blocked by"),
            blockers_recorded=bool(BLOCKERS.search(text)))
    for t in tickets.values():
        raw = t["blocked_by_raw"]
        # Numbers win. Failing those, another ticket's title naming this one's blocker
        # counts, which is the other form /to-tickets allows. "None" means none.
        t["done"] = t["status"].lower().startswith("done")
        if not raw or raw.lower().startswith("none"):
            t["blocked_by"] = []
            continue
        nums = [int(x) for x in re.findall(r"\d+", raw) if int(x) in tickets]
        titles = [o["n"] for o in tickets.values()
                  if o["n"] != t["n"] and o["title"].lower() in raw.lower()]
        t["blocked_by"] = sorted(set(nums) | set(titles))
    return tickets


def frontier(d):
    tickets = read(d)
    out = dict(issues_dir=d, ready=[], blocked=[], done=[])
    for t in sorted(tickets.values(), key=lambda x: x["n"]):
        t["waiting_on"] = [n for n in t["blocked_by"] if not tickets[n]["done"]]
        if t["done"]:
            out["done"].append(t)
        elif t["waiting_on"] or t["blockers_recorded"]:
            out["blocked"].append(t)
        else:
            out["ready"].append(t)
    return out


if __name__ == "__main__":
    start = sys.argv[1] if len(sys.argv) > 1 else "."
    print(json.dumps(frontier(issues_dir(os.path.abspath(start))), indent=2))
