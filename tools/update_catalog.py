#!/usr/bin/env python3
"""updates.json: the catalog the app's updater reads (backend/updater.py, parse_catalog). Stdlib only.

It holds the newest app release and the newest release of each core: version, link, date, size and sha256 of the files
the app downloads, and the core's component manifest (min_app, systems, sha256 of every .so / .info). The publish scripts
call `add` AFTER a release is online, from what GitHub itself says about it; nobody edits the file by hand.

  update_catalog.py add <updates.json> <release.json>     release.json: `gh api repos/<repo>/releases/tags/<tag>`
  update_catalog.py show <updates.json>
Cores that are no longer made (backend/corecatalog.py, RETIRED) leave "cores" and are listed in "retired" with the ones
that took their place: the app takes them out of the consoles that have a successor. Their releases stay online.
An older release never replaces a newer one. Exit 0 also when there was nothing to change.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src", "app", "pixeltether", "backend"))
import corecatalog  # noqa: E402
import coreversion  # noqa: E402
import updater  # noqa: E402

LINK = "https://github.com/%s/releases/tag/" % updater.REPO


def assets(rel, wanted):
    out = []
    for a in rel.get("assets") or []:
        if not wanted(a["name"]):
            continue
        if not str(a.get("digest") or "").startswith("sha256:"):
            raise SystemExit("%s: GitHub gives no sha256 for %s" % (rel["tag_name"], a["name"]))
        out.append({"name": a["name"], "size": a["size"], "sha256": a["digest"][7:]})
    if not out:
        raise SystemExit("%s has none of the files the app downloads" % rel["tag_name"])
    return sorted(out, key=lambda x: x["name"])


def add(cat, rel):
    """Put a release (GitHub API object) into the catalog. False when the catalog already has it or a newer one."""
    tag = str(rel.get("tag_name") or "")
    if rel.get("draft"):
        raise SystemExit("%s is a draft" % tag)
    cat.update(schema=1, kind="updates")
    cat.setdefault("cores", {})
    entry = {"release": LINK + tag, "date": str(rel.get("published_at") or "")[:10], "prerelease": bool(rel.get("prerelease"))}
    m = updater.CORE_TAG_RE.match(tag)
    if m:
        cid, ver = m.groups()
        man = coreversion.from_release_body(rel.get("body"))
        if not man or man.get("kind") != "core" or (man["core"], man["version"]) != (cid, ver):
            raise SystemExit("%s: no valid core manifest in its notes" % tag)
        # as published: the validated copy has extra, derived fields
        raw = json.loads(coreversion.BLOCK_RE.search(rel["body"]).group(1))
        entry.update(version=ver, manifest=raw, assets=assets(rel, lambda n: n == man["asset"]))
        box, key = cat["cores"], cid
    elif tag.startswith("v") and coreversion.parse(tag[1:]):
        entry.update(version=tag[1:], assets=assets(rel, lambda n: n == "pixeltether.zip" or n.endswith(".muxapp")))
        box, key = cat, "app"
    else:
        raise SystemExit("%s is neither an app nor a core release" % tag)
    old = box.get(key)
    if old and (old == entry or coreversion.parse(old["version"]) > coreversion.parse(entry["version"])):
        return False
    box[key] = entry
    return True


def retire(cat):
    """The list of retired cores; each leaves "cores" as soon as a successor is in it."""
    for cid, by in sorted(corecatalog.RETIRED.items()):
        if any(b in cat["cores"] for b in by) and cat["cores"].pop(cid, None):
            print("%s: retired, replaced by %s" % (cid, ", ".join(b for b in by if b in cat["cores"])))
    cat["retired"] = [{"id": c, "replaced_by": list(by)} for c, by in sorted(corecatalog.RETIRED.items())]


def main(a):
    if len(a) < 2 or a[0] not in ("add", "show"):
        raise SystemExit(__doc__)
    cat = {}
    if os.path.isfile(a[1]):
        with open(a[1], encoding="utf-8") as f:
            cat = json.load(f)
    if a[0] == "add":
        for p in a[2:]:
            with open(p, encoding="utf-8") as f:
                rel = json.load(f)
            print("%s: %s" % (rel.get("tag_name"), "added" if add(cat, rel) else "already there, or older"))
        retire(cat)
        raw = (json.dumps(cat, indent=1, sort_keys=True) + "\n").encode("utf-8")
        got = updater.parse_catalog(raw)
        if got is None or len(got) != 1 + len(cat["cores"]):
            raise SystemExit("the app would not accept this catalog: nothing written")
        with open(a[1] + ".new", "wb") as f:
            f.write(raw)
        os.replace(a[1] + ".new", a[1])
    print("app %s" % cat["app"]["version"])
    for cid, e in sorted(cat["cores"].items()):
        print("%-10s %-8s needs app %-8s %s" % (cid, e["version"], e["manifest"]["min_app"], e["release"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
