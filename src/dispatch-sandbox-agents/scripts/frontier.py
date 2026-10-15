#!/usr/bin/env python3
"""Which local tickets are ready to dispatch, which are blocked, which are done.

    python3 frontier.py <path>        # an issues/ directory, or any directory above one

Reads the one-file-per-ticket format `/to-tickets` writes to
`.scratch/<slug>/issues/NN-<slug>.md` and prints JSON on stdout:
`{"issues_dir": ..., "ready": [...], "blocked": [...], "done": [...]}`.

**Ready** means every ticket this one is blocked by is done, every reference in its
`**Blocked by:**` line resolved to a real ticket, and no agent has recorded a
`## Blockers` section in it. Done is `**Status:** done`, the one value
`references/ticket-prompt.md` tells the agent to write. Anything this file cannot read
keeps its ticket out of `ready` and says why, because over-blocking costs a wait and
under-blocking dispatches a ticket whose dependency has not landed.
"""
import glob, json, os, re, sys

TICKET = re.compile(r"^(\d+)-(.+)\.md$")
HEADING = re.compile(r"^#\s+(?:\d+\s*[:.]\s*)?(.+?)\s*$", re.M)
BLOCKERS = re.compile(r"^##+\s+Blockers\b", re.M | re.I)
# A ticket number, not a digit inside a word: `01,` and `02:` count, `v2` and `2FA` do not.
NUMBER = re.compile(r"(?<![\w.])\d+(?!\w)")


def field(text, name):
    """The rest of the line after `**<name>:**`. Stays on that line: a label with no
    value is empty, never the next line of the file."""
    m = re.search(rf"^\*\*{name}:\*\*[ \t]*(.*)$", text, re.M | re.I)
    return (m.group(1) if m else "").strip()


def issues_dir(start):
    for cand in [start, os.path.join(start, "issues"),
                 *sorted(glob.glob(os.path.join(start, ".scratch", "*", "issues"))),
                 *sorted(glob.glob(os.path.join(start, "*", "issues")))]:
        if os.path.isdir(cand) and any(TICKET.match(f) for f in os.listdir(cand)):
            return cand
    sys.exit(f"frontier: no ticket files named NN-<slug>.md under {start}")


def read(d):
    tickets = {}
    for name in sorted(os.listdir(d)):
        m = TICKET.match(name)
        if not m:
            continue
        n = int(m.group(1))
        if n in tickets:
            sys.exit(f"frontier: two ticket files numbered {n} in {d}, so one would be lost")
        text = open(os.path.join(d, name), encoding="utf-8").read()
        title = HEADING.search(text)
        tickets[n] = dict(
            n=n, slug=m.group(2), path=os.path.join(d, name),
            title=title.group(1) if title else m.group(2),
            status=field(text, "Status") or "unknown",
            blocked_by_raw=field(text, "Blocked by"),
            blockers_recorded=bool(BLOCKERS.search(text)))
    for t in tickets.values():
        t["done"] = t["status"].lower().startswith("done")
        t["blocked_by"], t["unresolved_blockers"] = [], []
        raw = t["blocked_by_raw"]
        if not raw or raw.lower().startswith("none"):
            continue
        # Numbers win. Failing those, another ticket's title named in the line counts,
        # which is the other form /to-tickets allows. A reference matching neither is
        # reported rather than dropped.
        nums = {int(x) for x in NUMBER.findall(raw)}
        if nums:
            t["blocked_by"] = sorted(nums & set(tickets))
            t["unresolved_blockers"] = [str(x) for x in sorted(nums - set(tickets))]
        else:
            t["blocked_by"] = sorted(o["n"] for o in tickets.values()
                                     if o["n"] != t["n"] and o["title"].lower() in raw.lower())
            if not t["blocked_by"]:
                t["unresolved_blockers"] = [raw]
    return tickets


def frontier(d):
    tickets = read(d)
    out = dict(issues_dir=d, ready=[], blocked=[], done=[])
    for t in sorted(tickets.values(), key=lambda x: x["n"]):
        t["waiting_on"] = [n for n in t["blocked_by"] if not tickets[n]["done"]]
        if t["done"]:
            out["done"].append(t)
        elif t["waiting_on"] or t["unresolved_blockers"] or t["blockers_recorded"]:
            out["blocked"].append(t)
        else:
            out["ready"].append(t)
    return out


if __name__ == "__main__":
    start = sys.argv[1] if len(sys.argv) > 1 else "."
    print(json.dumps(frontier(issues_dir(os.path.abspath(start))), indent=2))
