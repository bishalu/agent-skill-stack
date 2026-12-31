#!/usr/bin/env python3
"""Measure the skill listing Claude Code really sends, and fail when it outgrows its budget.

Claude Code puts every model-visible skill in one listing. Past its budget (30,000 chars on
this host) it truncates descriptions in order of recent use, so a skill nobody used lately
loses its trigger. This probe reads the real listing, no estimate:

  pass 1  `claude -p` with skillListingBudgetFraction raised to 0.2, pointed at a capture
          endpoint on 127.0.0.1 that answers HTTP 400 to everything. The request body carries
          the full, untruncated listing, so every entry is measured exactly. No model request
          leaves the machine and no tokens are spent.
  pass 2  the same with the effective settings; only the CLI's own over-budget line is read
          from --debug-file.

Both passes run with --strict-mcp-config and an empty server list, so no MCP server starts.

Verdicts:
  BLOCK (exit 1)  listing over 30,000 chars, the CLI logs its over-budget warning, a Listed
                  description this repo controls is over 400 chars, or mc or the code-review
                  stub is hidden from the model. With --strict, also a bundled or
                  anthropic-skills entry with no tier in src/settings-personal.json.
  WARN  (exit 0)  listing between 24,000 and 30,000 chars: names the biggest entries and the
                  lever for each.
  PASS  (exit 0)  otherwise.
  exit 2          the probe itself failed (no listing in the request, claude missing).

The probe uses the real login, run as `env -u ANTHROPIC_API_KEY`: measured on 2.1.336, a dummy
ANTHROPIC_AUTH_TOKEN drops the claude.ai-synced anthropic-skills set and the bundled `schedule`
from the listing, so it does not measure what a session sees.

Privacy: the capture server binds a random 127.0.0.1 port, never forwards, never reads or
stores headers, and keeps bodies in memory. The debug files and the neutral cwd live in one
0700 temp directory deleted before exit. Messages print sizes and the Claude Code version,
never a request body. Skills this repo does not manage (personal skills, private plugins,
project skills) are reported as a count and a size, never by name, and the JSON records no
path.

  python3 scripts/check-listing.py                  # from a neutral cwd
  python3 scripts/check-listing.py --cwd ~/repo     # inside a project, with its .claude/skills
  python3 scripts/check-listing.py --json out.json  # also write sizes and counts
"""
import argparse, http.server, json, os, re, shutil, socketserver, subprocess, sys, tempfile, threading

from json_file import read_object
from skill_frontmatter import frontmatter_flag

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BLOCK_AT = 30000   # Claude Code's budget on this host: floor(3,000,000 x 0.01)
WARN_AT = 24000    # headroom for a monorepo's own skills and for Compound Engineering growing
DESC_MAX = 400     # a Listed description this repo controls
HEADER = "The following skills are available for use with the Skill tool:"
OVER = re.compile(r"Skill listing over budget: (\d+) skills, (\d+) chars > (\d+) budget")
ENTRY = re.compile(r"^- (\S+?)(?: \(([^)]*)\))?(?:: |$)")
LEVER = {
    "stack": "shorten its description in curation.json, or tier it name-only in src/settings-snippet.json",
    "trailofbits": "shorten it in curation.json (fork), or drop the plugin",
    "aws": "shorten it in curation.json (fork), or set disable-model-invocation there",
    "bundled": "tier it with skillOverrides in your settings.json, or install --with-tiers",
    "anthropic-skills": "tier it with skillOverrides in your settings.json, or install --with-tiers",
    "compound-engineering": "native and not trimmable here; take the room from another source",
    "frontend-design": "native plugin; take the room from another source",
    "unmanaged": "personal or project skills: move them to an opt-in R&D bucket linked per project",
}


class Probe:
    """A capture endpoint on 127.0.0.1 that answers 400 and keeps request bodies in memory."""

    def __init__(self):
        bodies = self.bodies = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                bodies.append(self.rfile.read(n))
                self.send_response(400)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"type":"error","error":{"type":"invalid_request_error","message":"listing probe"}}')

            def do_GET(self):
                self.send_response(404)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def run_claude(probe, cwd, debug_file, extra):
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    env["ANTHROPIC_BASE_URL"] = probe.url
    cmd = ["claude", "-p", "listing probe", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
           "--debug-file", debug_file] + extra
    try:
        subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    except FileNotFoundError:
        die("claude is not on PATH")
    except subprocess.TimeoutExpired:
        die("claude -p did not finish within 300 s")


def die(msg):
    print("check-listing: " + msg, file=sys.stderr)
    sys.exit(2)


def find_listing(obj):
    if isinstance(obj, str):
        return obj if HEADER in obj else None
    items = obj.values() if isinstance(obj, dict) else obj if isinstance(obj, list) else ()
    for v in items:
        hit = find_listing(v)
        if hit:
            return hit
    return None


def parse_listing(bodies, version):
    """[(name, entry_text)] from the first request body that carries the listing."""
    for raw in bodies:
        try:
            text = find_listing(json.loads(raw))
        except ValueError:
            continue
        if text:
            break
    else:
        sizes = ", ".join(str(len(b)) for b in bodies) or "none"
        die(f"no skill listing in any request body (Claude Code {version}; body sizes: {sizes}). "
            "The listing header may have changed in this release.")
    lines = text[text.index(HEADER) + len(HEADER):].split("\n")[2:]
    entries = []
    for line in lines:
        if not line.strip():
            break
        m = ENTRY.match(line)
        if m:
            entries.append([m.group(1), line])
        elif entries:
            entries[-1][1] += "\n" + line   # a description that spans lines
    if not entries:
        die(f"the listing header was found but no entries followed it (Claude Code {version})")
    return [tuple(e) for e in entries]


def stack_names():
    cur = read_object(os.path.join(ROOT, "curation.json"))
    names = set()
    for v in cur.values():
        if isinstance(v, dict) and isinstance(v.get("skills"), dict) and "cloneDir" in v and "plugins" not in v:
            names |= set(v["skills"])
    src = os.path.join(ROOT, "src")
    names |= {d for d in os.listdir(src) if os.path.isfile(os.path.join(src, d, "SKILL.md"))}
    return names, cur


def classify(name, homes, cwd, plugins, cur, stack):
    """Which source an entry comes from. Only managed sources are ever named in output.

    A name with no file anywhere Claude Code reads skills from is taken to be bundled, and a
    bundled name is printed, so the search covers every config dir in play (CLAUDE_HOME,
    CLAUDE_CONFIG_DIR, ~/.claude) and the probe's cwd with each of its parents."""
    if ":" in name:
        prefix = name.split(":", 1)[0]
        if prefix == "anthropic-skills":
            return "anthropic-skills"
        markets = {key.rpartition("@")[2] for key in plugins if key.rpartition("@")[0] == prefix}
        curated = {cur[k]["marketplaceName"]: k for k in ("trailofbits", "aws")}
        for m in markets:
            if m in curated:
                return curated[m]
            if m == "compound-engineering-plugin":
                return "compound-engineering"
            if m == "claude-plugins-official" and prefix == "frontend-design":
                return "frontend-design"
        return "unmanaged"
    roots = list(homes)
    d = cwd
    while True:
        roots.append(os.path.join(d, ".claude"))
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    places = [p for r in roots for p in (os.path.join(r, "skills", name), os.path.join(r, "commands", name + ".md"))]
    found = [p for p in places if os.path.lexists(p)]
    if not found:
        return "bundled"
    p = found[0]
    if name in stack and os.path.islink(p):
        to = os.path.realpath(p)
        if to.endswith(os.sep + os.path.join("build", "skills", name)) and \
                os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(to))), "curation.json")):
            return "stack"
    return "unmanaged"


def description(entry):
    """The description part of an entry: what follows `- name: ` or `- name (alias): `."""
    m = ENTRY.match(entry)
    return entry[m.end():] if m and entry[m.end() - 2:m.end()] == ": " else ""


def main():
    ap = argparse.ArgumentParser(description="Measure the real Claude Code skill listing and check it "
                                             "against the stack's budget and tiers.")
    ap.add_argument("--cwd", help="measure inside this project, including its .claude/skills")
    ap.add_argument("--strict", action="store_true",
                    help="also fail on a bundled skill without a tier in src/settings-personal.json")
    ap.add_argument("--json", help="also write sizes, counts and verdict to this file")
    a = ap.parse_args()

    home = os.path.abspath(os.path.expanduser(os.environ.get("CLAUDE_HOME") or "~/.claude"))
    homes = list(dict.fromkeys(os.path.abspath(os.path.expanduser(h)) for h in
                               (home, os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude", "~/.claude")))
    try:
        version = subprocess.run(["claude", "--version"], capture_output=True, text=True,
                                 timeout=60).stdout.strip().split(" ")[0] or "unknown"
    except (FileNotFoundError, subprocess.TimeoutExpired):
        die("claude is not on PATH")

    tmp = tempfile.mkdtemp(prefix="check-listing.")   # mkdtemp creates it 0700
    probe = Probe()
    try:
        cwd = os.path.abspath(os.path.expanduser(a.cwd)) if a.cwd else os.path.join(tmp, "cwd")
        os.makedirs(cwd, exist_ok=True)
        pass1, dbg = os.path.join(tmp, "pass1.log"), os.path.join(tmp, "pass2.log")
        run_claude(probe, cwd, pass1, ["--settings", '{"skillListingBudgetFraction":0.2}'])
        entries = parse_listing(probe.bodies, version)
        probe.bodies.clear()
        run_claude(probe, cwd, dbg, [])
        try:
            log = open(dbg, encoding="utf-8", errors="replace").read()
        except FileNotFoundError:
            log = ""
        if not log:
            # Without the log the CLI's own over-budget line cannot be checked: fail, do not pass.
            die(f"Claude Code {version} wrote no debug log on the second pass, so its over-budget warning "
                "could not be checked")
        over = OVER.search(log)
    finally:
        probe.bodies.clear()
        probe.close()
        shutil.rmtree(tmp, ignore_errors=True)

    stack, cur = stack_names()
    snippet = read_object(os.path.join(ROOT, "src", "settings-snippet.json"))
    tiers = dict(snippet.get("skillOverrides", {}))
    if a.strict:
        personal = read_object(os.path.join(ROOT, "src", "settings-personal.json"))
        tiers.update(personal.get("skillOverrides", {}))
    ipath = os.path.join(home, "plugins", "installed_plugins.json")
    plugins = read_object(ipath).get("plugins", {}) if os.path.exists(ipath) else {}

    rows = []
    for name, entry in entries:
        src = classify(name, homes, cwd, plugins, cur, stack)
        tier = tiers.get(name) or (tiers.get(name.split(":", 1)[1]) if name.startswith("anthropic-skills:") else None)
        rows.append(dict(name=name, source=src, chars=len(entry), tier=tier, desc=description(entry)))
    total = sum(r["chars"] for r in rows) + max(0, len(rows) - 1)

    blocks, warns = [], []
    if total > BLOCK_AT:
        blocks.append(f"listing is {total:,} chars, over the {BLOCK_AT:,} budget")
    if over:
        blocks.append(f"Claude Code logged its over-budget warning: {over.group(1)} skills, "
                      f"{int(over.group(2)):,} chars > {int(over.group(3)):,} budget")
    for r in rows:
        if a.strict and r["source"] in ("bundled", "anthropic-skills") and not r["tier"]:
            blocks.append(f"untiered: {r['name']} ({r['source']}): give it a skillOverrides value in "
                          "src/settings-personal.json (\"on\" keeps it Listed)")
        if r["source"] in ("bundled", "anthropic-skills", "stack") and r["tier"] == "name-only" and r["desc"]:
            warns.append(f"{r['name']} is name-only in this stack's settings but listed with its description: "
                         "the owner's settings.json overrides it, or install.sh --config-only has not run")
        if r["source"] in ("stack", "trailofbits", "aws") and len(r["desc"]) > DESC_MAX:
            blocks.append(f"{r['name']}: description is {len(r['desc'])} chars, over {DESC_MAX}: shorten it in curation.json "
                          "(or in its src/ SKILL.md)")
    # Two first-party skills must stay model-invocable and name-only. mc is typed mid-sentence,
    # and the harness then needs the model to call the Skill tool, which disable-model-invocation
    # blocks. code-review is called by name from /implement and /implement-spec and forwards to
    # ce-code-review; hidden from the model, that call dead-ends.
    for name in ("mc", "code-review"):
        for path in (os.path.join(ROOT, "src", name, "SKILL.md"), os.path.join(ROOT, "build", "skills", name, "SKILL.md")):
            if frontmatter_flag(path, "disable-model-invocation") == "true" or frontmatter_flag(path, "user-invocable") == "false":
                blocks.append(f"{name} is not model-invocable ({os.path.relpath(path, ROOT)} hides it from the model)")
        if tiers.get(name) != "name-only":
            blocks.append(f"{name} must be name-only in src/settings-snippet.json skillOverrides")
        if os.path.lexists(os.path.join(home, "skills", name)) and not any(r["name"] == name for r in rows):
            blocks.append(f"{name} is installed but absent from the listing, so the model cannot load it")
    stub = os.path.join(ROOT, "src", "code-review", "SKILL.md")
    if not os.path.isfile(stub) or "compound-engineering:ce-code-review" not in open(stub, encoding="utf-8").read():
        blocks.append("src/code-review/SKILL.md must forward to compound-engineering:ce-code-review")
    if WARN_AT < total <= BLOCK_AT:
        warns.append(f"listing is {total:,} chars, over the {WARN_AT:,} target (budget {BLOCK_AT:,})")

    by_source = {}
    for r in rows:
        s = by_source.setdefault(r["source"], dict(entries=0, chars=0))
        s["entries"] += 1
        s["chars"] += r["chars"]

    print(f"skill listing: {len(rows)} entries, {total:,} chars (target {WARN_AT:,}, budget {BLOCK_AT:,}), "
          f"Claude Code {version}")
    for src, s in sorted(by_source.items(), key=lambda kv: -kv[1]["chars"]):
        print(f"   {src:22} {s['entries']:3} entries {s['chars']:7,} chars")
    if blocks or warns:
        movable = sorted((r for r in rows if r["source"] != "compound-engineering"), key=lambda r: -r["chars"])
        unmanaged = [r for r in movable if r["source"] == "unmanaged"]
        named = [r for r in movable if r["source"] != "unmanaged"][:5]
        print("   largest entries you can move:")
        for r in named:
            print(f"     {r['chars']:5,}  {r['name']} ({r['source']}): {LEVER[r['source']]}")
        if unmanaged:
            print(f"     {sum(r['chars'] for r in unmanaged):5,}  {len(unmanaged)} unmanaged entries: {LEVER['unmanaged']}")
    for w in warns:
        print("WARN  " + w)
    for b in blocks:
        print("BLOCK " + b)
    verdict = "block" if blocks else "warn" if warns else "pass"
    print(f"check-listing: {verdict.upper()}")

    if a.json:
        out = dict(claudeCodeVersion=version, verdict=verdict, listingChars=total, entries=len(rows),
                   target=WARN_AT, budget=BLOCK_AT,
                   cliOverBudget=dict(skills=int(over.group(1)), chars=int(over.group(2)), budget=int(over.group(3))) if over else None,
                   bySource=by_source,
                   managedEntries=[dict(name=r["name"], source=r["source"], chars=r["chars"], tier=r["tier"])
                                   for r in rows if r["source"] != "unmanaged"],
                   blocks=blocks, warnings=warns)
        os.makedirs(os.path.dirname(os.path.abspath(a.json)), exist_ok=True)
        with open(a.json, "w") as f:
            json.dump(out, f, indent=2)
            f.write("\n")
    sys.exit(1 if blocks else 0)


if __name__ == "__main__":
    main()
