#!/usr/bin/env python3
"""Materialize build/ from upstream/ + curation.json.

  build.py                         build from upstream/, which must be at the commits sources.json pins
  build.py --write-pins            build from whatever upstream/ is at, then pin it (sync.sh --update)
  build.py --skip-container-check  rebuild although Docker does not answer

Never writes to upstream/. Never writes to ~/.claude/plugins/cache. The new build is written
to build.tmp/ and swapped in when it is complete, so a build that fails leaves build/ alone.
"""
import argparse, glob, hashlib, json, os, re, shutil, subprocess, sys

from json_file import read_object
from skill_frontmatter import split_frontmatter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP = os.path.join(ROOT, "upstream")
LIVE = os.path.join(ROOT, "build")       # what an install links to
BUILD = os.path.join(ROOT, "build.tmp")   # where this run writes, until it is complete

SOURCES = json.load(open(os.path.join(ROOT, "sources.json")))["sources"]
CURATION = json.load(open(os.path.join(ROOT, "curation.json")))

deviations = []   # rows for DEVIATIONS.md
inventory = []    # rows for MANIFEST.md
plugins = []      # what install.sh installs through `claude plugin`, in order


def clone_dir(key):
    return SOURCES[key]["repo"].replace("/", "_")


def gone(path):
    return ("FATAL: %s no longer exists upstream, probably because it was renamed.\n"
            "Find its new name, update curation.json, and rebuild." % os.path.relpath(path, ROOT))


def sha(clone):
    d = os.path.join(UP, clone)
    return subprocess.check_output(["git", "-C", d, "rev-parse", "HEAD"], text=True).strip()


def yaml_scalar(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return json.dumps(str(v), ensure_ascii=False)   # JSON strings are valid YAML flow scalars


def apply_overrides(path, overrides, origin):
    """Rewrite only the named frontmatter keys, byte-preserving everything else."""
    if not overrides:
        return []
    if not os.path.isfile(path):
        sys.exit(gone(path))
    text = open(path, encoding="utf-8").read()
    entries, body, had = split_frontmatter(text)
    if not had:
        sys.exit(f"FATAL: no frontmatter in {path}")
    before = {k: v for k, v in entries}
    seen, out = set(), []
    for k, raw in entries:
        if k in overrides:
            out.append(f"{k}: {yaml_scalar(overrides[k])}")
            seen.add(k)
        else:
            out.append(raw)
    for k, v in overrides.items():
        if k not in seen:
            out.append(f"{k}: {yaml_scalar(v)}")
    open(path, "w", encoding="utf-8").write("---\n" + "\n".join(out) + "\n---" + body)
    return [(k, before.get(k, "(absent upstream)"), overrides[k], origin) for k in overrides]


def write_provenance(dest, **kw):
    with open(os.path.join(dest, ".provenance.json"), "w") as f:
        json.dump(kw, f, indent=2)


def copytree(src, dst, skip=()):
    def ignore(d, names):
        # __pycache__ appears under src/ the moment a local skill's tests run, and a
        # stale .pyc is not something to ship into ~/.claude/skills.
        return [n for n in names if n in skip or n in (".git", "__pycache__")]
    shutil.copytree(src, dst, ignore=ignore)


def copy_license(src, top, dest):
    """Put the licence that covers src into dest: the nearest one from src up to the clone's root."""
    if any(n.upper().startswith("LICENSE") for n in os.listdir(dest)):
        return
    d = src
    while True:
        for n in sorted(os.listdir(d)):
            if n.upper().startswith("LICENSE") and os.path.isfile(os.path.join(d, n)):
                shutil.copy(os.path.join(d, n), os.path.join(dest, n))
                return
        if os.path.realpath(d) == os.path.realpath(top):
            return
        d = os.path.dirname(d)


# ---------------------------------------------------------------- vendored skills
def build_vendored(vendor):
    cfg = CURATION[vendor]
    clone = cfg["cloneDir"]
    head = sha(clone)
    src_meta = SOURCES[vendor]
    for name, s in cfg["skills"].items():
        src = os.path.join(UP, clone, s["path"])
        if not os.path.isdir(src):
            sys.exit(gone(src))
        dest = os.path.join(BUILD, "skills", name)
        inc = s.get("include")
        if inc:
            # Skill lives at a repo root alongside CI, docs, and eval fixtures — take only
            # what the skill itself loads.
            os.makedirs(dest)
            for item in inc:
                a, b = os.path.join(src, item), os.path.join(dest, item)
                if os.path.isdir(a):
                    copytree(a, b)
                elif os.path.exists(a):
                    shutil.copy(a, b)
                else:
                    sys.exit(gone(a))
        else:
            copytree(src, dest)
        skill_md = os.path.join(dest, "SKILL.md")
        rows = apply_overrides(skill_md, s.get("frontmatter", {}), f"{vendor}/{name}")
        for k, old, new, origin in rows:
            deviations.append(dict(skill=name, vendor=vendor, key=k, old=old, new=new,
                                   reason=s["reason"], cls=s["class"]))
        write_provenance(dest, source_repo=src_meta["repo"], source_path=s["path"],
                         upstream_sha=head, license=src_meta["license"],
                         authors=src_meta["authors"], invocation_class=s["class"],
                         modified_keys=sorted(s.get("frontmatter", {}).keys()),
                         reason=s["reason"])
        copy_license(src, os.path.join(UP, clone), dest)
        inventory.append(dict(name=name, vendor=vendor, cls=s["class"], domain=s["domain"],
                              install="vendored skill → ~/.claude/skills",
                              modified=bool(s.get("frontmatter"))))


# ---------------------------------------------------------------- native plugin, at its pin
def build_native(key):
    """Export the plugin's pinned commit, unmodified, as a marketplace that lives in this checkout.

    Installing from GitHub would take whatever is newest that day.
    """
    cfg = CURATION[key]
    head = sha(clone_dir(key))
    mkt = os.path.join(BUILD, cfg["buildDir"])
    os.makedirs(mkt)
    archive = subprocess.run(["git", "-C", os.path.join(UP, clone_dir(key)), "archive", "--format=tar", head],
                             capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", mkt], input=archive.stdout, check=True)
    plugins.append(dict(plugin=key, marketplace=cfg["marketplaceName"], dir=cfg["buildDir"], fingerprint=head[:16]))


def server_files(plugin_dir):
    return [os.path.join(plugin_dir, n) for n in (".mcp.json", "mcp.json", "plugin.json")
            if os.path.isfile(os.path.join(plugin_dir, n))]


def pin_servers(plugin_dir, pname, key, p):
    """Swap an unpinned MCP server package for the release curation.json names."""
    for old, new in p.get("serverPins", {}).items():
        hits = 0
        for path in server_files(plugin_dir):
            text = open(path, encoding="utf-8").read()
            hits += text.count(json.dumps(old))
            open(path, "w", encoding="utf-8").write(text.replace(json.dumps(old), json.dumps(new)))
        if not hits:
            sys.exit(f"FATAL: {pname} no longer starts {old}: update serverPins in curation.json")
        deviations.append(dict(skill=pname + " (MCP server)", vendor=key, key="args", old=old, new=new,
                               reason=p["serverPinsReason"], cls=p["class"]))


def refuse_unpinned_servers():
    """No built plugin may start a server from whatever release is newest that day."""
    for dp, _, _ in os.walk(BUILD):
        for path in server_files(dp):
            top = read_object(path)
            servers = top.get("mcpServers", {} if path.endswith("plugin.json") else top)
            for name, server in servers.items() if isinstance(servers, dict) else ():
                words = [str(w) for w in (server.get("command", ""), *server.get("args", []))]
                fetches = os.path.basename(words[0]) in ("uvx", "uv", "npx", "npm", "pnpm", "bunx", "pipx")
                if any("@latest" in w for w in words) or (
                        fetches and not any(re.search(r"(==|[^/]@)v?\d", w) for w in words[1:])):
                    sys.exit(f"FATAL: {os.path.relpath(path, BUILD)} starts the server {name} without a fixed version. "
                             "Pin it with serverPins in curation.json.")


# ---------------------------------------------------------------- forked ToB marketplace
def build_fork(key):
    cfg = CURATION[key]
    clone = cfg["cloneDir"]
    head = sha(clone)
    mkt = os.path.join(BUILD, cfg["buildDir"])
    os.makedirs(os.path.join(mkt, "plugins"))
    up_mkt = json.load(open(os.path.join(UP, clone, ".claude-plugin", "marketplace.json")))
    by_name = {p["name"]: p for p in up_mkt["plugins"]}
    entries = []
    for pname, p in cfg["plugins"].items():
        src = os.path.join(UP, clone, "plugins", pname)
        if not os.path.isdir(src):
            sys.exit(gone(src))
        dest = os.path.join(mkt, "plugins", pname)
        skip = ("evals", "tests") + tuple(p.get("excludePaths", ()))
        copytree(src, dest, skip=skip)   # non-runtime fixtures; keeps the fork small
        keep = p.get("includeSkills")
        if keep:
            # Trim a large first-party plugin to the skills this environment actually uses.
            # Everything dropped is listed in curation.json with the reason.
            sdir = os.path.join(dest, "skills")
            for s in keep:
                if not os.path.isdir(os.path.join(sdir, s)):
                    sys.exit(gone(os.path.join(src, "skills", s)))
            for s in sorted(os.listdir(sdir)):
                if s not in keep:
                    shutil.rmtree(os.path.join(sdir, s))
        pin_servers(dest, pname, key, p)
        for sname, s in p.get("skills", {}).items():
            skill_md = os.path.join(dest, "skills", sname, "SKILL.md")
            rows = apply_overrides(skill_md, s.get("frontmatter", {}), f"trailofbits/{pname}:{sname}")
            for k, old, new, origin in rows:
                deviations.append(dict(skill=sname, vendor=key, key=k, old=old, new=new,
                                       reason=s["reason"], cls=s.get("class", p["class"])))
            inventory.append(dict(name=sname, vendor=key, cls=s.get("class", p["class"]), domain=p["domain"],
                                  install=f"forked plugin {pname} → local marketplace",
                                  modified=bool(s.get("frontmatter"))))
        for sname in keep or ():
            if sname not in p.get("skills", {}):
                inventory.append(dict(name=sname, vendor=key, cls=p["class"], domain=p["domain"],
                                      install=f"forked plugin {pname} → local marketplace", modified=False))
        if not p.get("skills"):
            inventory.append(dict(name=pname + " (commands only)", vendor=key, cls=p["class"],
                                  domain=p["domain"], install=f"forked plugin {pname} → local marketplace",
                                  modified=False))
        write_provenance(dest, source_repo=SOURCES[key]["repo"],
                         source_path=f"plugins/{pname}", upstream_sha=head,
                         license=SOURCES[key]["license"],
                         authors=SOURCES[key]["authors"],
                         invocation_class=p["class"], fork_reason=cfg["note"])
        e = dict(by_name.get(pname, {"name": pname, "description": ""}))
        e["source"] = f"./plugins/{pname}"
        pd = p.get("pluginDescription")
        if pd:
            # Trimming a plugin's skills makes its own blurb inaccurate; keep them in step.
            e["description"] = pd
            mf = os.path.join(dest, ".claude-plugin", "plugin.json")
            if os.path.exists(mf):
                man = json.load(open(mf)); man["description"] = pd
                json.dump(man, open(mf, "w"), indent=2)
            mf2 = os.path.join(dest, "plugin.json")
            if os.path.exists(mf2):
                man = json.load(open(mf2)); man["description"] = pd
                json.dump(man, open(mf2, "w"), indent=2)
            deviations.append(dict(skill=pname + " (plugin manifest)", vendor=key,
                                   key="description", old=by_name.get(pname, {}).get("description", ""),
                                   new=pd, reason=p.get("pluginDescriptionReason", ""), cls=p["class"]))
        entries.append(e)
    # Claude Code caches a plugin by version, so an edited fork at an unchanged version
    # is never re-copied. Fingerprint every file, so a changed hook or reference reaches the
    # user too; install.sh reinstalls only the plugins whose fingerprint moved.
    for pname in cfg["plugins"]:
        h = hashlib.sha256()
        pdir = os.path.join(mkt, "plugins", pname)
        for dp, _, files in sorted(os.walk(pdir)):
            for f in sorted(files):
                if f != ".provenance.json" and os.path.isfile(os.path.join(dp, f)):
                    h.update(os.path.relpath(os.path.join(dp, f), pdir).encode() + b"\0")
                    h.update(open(os.path.join(dp, f), "rb").read())
        plugins.append(dict(plugin=pname, marketplace=cfg["marketplaceName"], dir=cfg["buildDir"],
                            fingerprint=h.hexdigest()[:16]))

    os.makedirs(os.path.join(mkt, ".claude-plugin"))
    json.dump({
        "name": cfg["marketplaceName"],
        "owner": {"name": "Local curated fork of Trail of Bits skills"},
        "metadata": {
            "description": ("Curated, routing-adjusted fork of selected Trail of Bits security plugins. "
                            f"Original work by {SOURCES[key]['authors']}, {SOURCES[key]['license']}. "
                            f"Forked from {SOURCES[key]['repo']} @ {head}."),
            "version": "1.0.0",
        },
        "plugins": entries,
    }, open(os.path.join(mkt, ".claude-plugin", "marketplace.json"), "w"), indent=2)
    lic = os.path.join(UP, clone, "LICENSE")
    if os.path.exists(lic):
        shutil.copy(lic, os.path.join(mkt, "LICENSE"))
    open(os.path.join(mkt, "NOTICE.md"), "w").write(
        "# NOTICE\n\nThe plugins in this directory are a fork of "
        f"[{SOURCES[key]['repo']}]({SOURCES[key]['url']}) at commit `{head}`, "
        f"by {SOURCES[key]['authors']}, licensed {SOURCES[key]['license']}.\n\n"
        "Changes from upstream are limited to SKILL.md frontmatter (`description`, "
        "`disable-model-invocation`), a plugin's own description, the version of the server a "
        "plugin starts, the removal of non-runtime `evals/` and `tests/` "
        "directories, and where noted the removal of skills this environment does not use. "
        "Every change is listed in ../../DEVIATIONS.md. Skill bodies are unmodified.\n\n"
        f"This fork inherits {SOURCES[key]['license']}.\n")


# ------------------------------------------------------------ local skills
# Every directory under src/ carrying a SKILL.md, not one hardcoded name. This
# used to know about engineering-router alone, so adding a second locally
# authored skill meant editing the builder — and two of them sat outside the
# stack entirely, unversioned, until someone asked whether they were tracked.
LOCAL_META = {
    "engineering-router": dict(cls="PASSIVE", domain="routing"),
    "verify-site":        dict(cls="CONDITIONAL", domain="verification"),
    "design-transfer":    dict(cls="CONDITIONAL", domain="design"),
    "mc":                 dict(cls="CONDITIONAL", domain="decisions as multiple choice"),
    "code-review":        dict(cls="CONDITIONAL", domain="code review (forwards to ce-code-review)"),
    "correct":            dict(cls="MANUAL", domain="repeated agent mistakes into checks"),
}


def build_local():
    src_root = os.path.join(ROOT, "src")
    for name in sorted(os.listdir(src_root)):
        d = os.path.join(src_root, name)
        if not os.path.isfile(os.path.join(d, "SKILL.md")):
            continue
        copytree(d, os.path.join(BUILD, "skills", name))
        meta = LOCAL_META.get(name, dict(cls="CONDITIONAL", domain="uncategorised"))
        inventory.append(dict(name=name, vendor="this repo", cls=meta["cls"],
                              domain=meta["domain"],
                              install="local skill -> ~/.claude/skills", modified=False))

def refuse_unknown_owners():
    """This repo's skills name Compound Engineering's skills. Stop when one is gone from the pinned version."""
    built = {os.path.basename(os.path.dirname(f)) for f in
             glob.glob(os.path.join(BUILD, CURATION["compound-engineering"]["buildDir"], "**", "skills", "*", "SKILL.md"),
                       recursive=True)}
    for path in sorted(glob.glob(os.path.join(ROOT, "src", "**", "*.md"), recursive=True)):
        with open(path) as f:
            named = set(re.findall(r"`(?:compound-engineering:)?(ce-[a-z-]+[a-z]|lfg)`", f.read()))
        if named - built:
            sys.exit(f"{os.path.relpath(path, ROOT)} names {', '.join(sorted(named - built))}, which the pinned "
                     "Compound Engineering does not have. Update that file, then build again.")


def containers_mounting_build():
    """Running containers with a bind mount under build/, as [(name, source), ...].

    main() replaces build/. Sandboxes bind-mount build/skills/<skill> directly --
    28 of them in one observed container -- so removing it pulls the directory out from under a
    live mount while an agent is working in it. Docker that is installed but does not answer is
    reported as unknown, and refuses too. With no build/ there is nothing to pull away, and with
    no docker command there is no container, so neither asks Docker.
    """
    if not os.path.isdir(LIVE) or shutil.which("docker") is None:
        return []
    try:
        names = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                               capture_output=True, text=True, timeout=20)
    except Exception as e:
        return [("Docker did not answer: %s" % e, "")]
    if names.returncode != 0:
        return [("Docker did not answer: %s" % names.stderr.strip()[:120], "")]
    hits = []
    for name in [n for n in names.stdout.split("\n") if n.strip()]:
        try:
            out = subprocess.run(
                ["docker", "inspect", name, "--format",
                 "{{range .Mounts}}{{.Source}}\n{{end}}"],
                capture_output=True, text=True, timeout=20)
        except Exception:
            continue
        for src in out.stdout.split("\n"):
            src = src.strip()
            if src and (src == LIVE or src.startswith(LIVE + os.sep)):
                hits.append((name, src))
                break
    return hits


def retire_before_rebuild():
    """Take back the gate hook and milestone rules before build/ goes, in the install's own checkout.

    Earlier releases registered a CE gate hook whose script lives under build/ (through
    $CLAUDE_HOME/skills). This release builds no such skill, so once build/ is deleted that hook
    would make Claude Code refuse every Bash call, including the install.sh that would remove it.
    Only the checkout $CLAUDE_HOME installs from (.agent-skill-stack-source) does this.
    """
    # install.sh's own default, ${CLAUDE_HOME:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}}
    home = next((os.environ[k] for k in ("CLAUDE_HOME", "CLAUDE_CONFIG_DIR") if k in os.environ and os.environ[k]),
                os.path.join(os.path.expanduser("~"), ".claude"))
    try:
        src = open(os.path.join(home, ".agent-skill-stack-source")).read().strip()
    except OSError:
        return
    if not src or os.path.realpath(src) != os.path.realpath(ROOT):
        return
    print("== retired settings, before build/ is replaced (scripts/retire-settings.py)")
    rc = subprocess.call([sys.executable, os.path.join(ROOT, "scripts", "retire-settings.py"), home,
                          os.path.join(ROOT, "src", "settings-retired.json")])
    if rc != 0:
        sys.exit(f"refusing to rebuild: could not retire the old settings in {home}/settings.json (exit {rc})")


def check_pins():
    """Refuse to build from a commit sources.json does not name: the docs and the build would disagree."""
    moved = []
    for key, s in SOURCES.items():
        d = os.path.join(UP, clone_dir(key))
        if not os.path.isdir(os.path.join(d, ".git")):
            moved.append("%s is not fetched" % s["repo"])
        elif sha(clone_dir(key)) != s["pinnedSha"]:
            moved.append("%s is at %s, pinned at %s" % (s["repo"], sha(clone_dir(key))[:12], s["pinnedSha"][:12]))
    if moved:
        sys.exit("refusing to build: upstream/ is not at the pinned commits:\n  " + "\n  ".join(moved)
                 + "\nRun scripts/sync.sh to check the pins out, or scripts/sync.sh --update to move them.")


def swap_in():
    """Replace build/ with the finished build.tmp/."""
    old = os.path.join(ROOT, "build.old")
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(LIVE):
        os.rename(LIVE, old)
    os.rename(BUILD, LIVE)
    shutil.rmtree(old, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="Build build/ from upstream/ and curation.json.")
    ap.add_argument("--write-pins", action="store_true", help="pin the commits upstream/ is at now")
    ap.add_argument("--skip-container-check", action="store_true",
                    help="rebuild although Docker does not answer; only when no sandbox uses build/")
    args = ap.parse_args()
    if not args.write_pins:
        check_pins()
    mounted = [] if args.skip_container_check else containers_mounting_build()
    if mounted:
        print("refusing to rebuild: a running container is using build/, or Docker could not say", file=sys.stderr)
        for name, src in mounted:
            print("  %s  %s" % (name, src or ""), file=sys.stderr)
        print("\nRebuilding replaces build/, which would pull these directories out from under a live\n"
              "mount. Wait until the containers exit, then build. If Docker is only stopped and no\n"
              "sandbox is running, pass --skip-container-check.", file=sys.stderr)
        sys.exit(3)
    shutil.rmtree(BUILD, ignore_errors=True)
    os.makedirs(os.path.join(BUILD, "skills"))
    build_local()
    for how, build_one in (("native-plugin", build_native), ("vendored-skill", build_vendored),
                           ("forked-local-marketplace", build_fork)):
        for key in SOURCES:
            if SOURCES[key]["install"] == how:
                build_one(key)
    refuse_unpinned_servers()
    refuse_unknown_owners()

    json.dump({"inventory": inventory, "deviations": deviations},
              open(os.path.join(BUILD, "build-report.json"), "w"), indent=2)
    json.dump(plugins, open(os.path.join(BUILD, "plugins.json"), "w"), indent=2)
    # The docs describe this build, so a build they cannot be written for is not swapped in.
    if subprocess.call([sys.executable, os.path.join(ROOT, "scripts", "render-docs.py"), BUILD]) != 0:
        sys.exit("refusing to swap the build in: render-docs.py failed")
    retire_before_rebuild()
    swap_in()
    if args.write_pins:
        for key, s in SOURCES.items():
            s["pinnedSha"] = sha(clone_dir(key))
        path = os.path.join(ROOT, "sources.json")
        comment = json.load(open(path))["$comment"]
        json.dump({"$comment": comment, "sources": SOURCES}, open(path, "w"), indent=2)
    print(f"built {len(inventory)} curated skills, {len(deviations)} frontmatter deviations")
    for d in deviations:
        print(f"  {d['vendor']}/{d['skill']}: {d['key']}")


if __name__ == "__main__":
    main()
