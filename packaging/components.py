#!/usr/bin/env python3
"""Component manifests (v0.8.2), stdlib only. See src/app/pixeltether/backend/corecatalog.py / coreversion.py.

  components.py app <cores dir of the app tree> <app version> <out.json>
      kind "app": the bundled cores' versions (read from each .so) and per-arch sha256 / size of .so and .info
      (default variant). Written into the app package (cores/components.json) and into the app release notes.
  components.py core <id> <core dir> <min_app> <asset name> <out.json>
      kind "core": one core zip's manifest (core dir = <arch>/<id>_pixeltether_libretro.so + the .info).
      Built-in metadata from corecatalog.BUILTIN_META, or <core dir>/core-meta.json for a new core.
  components.py notes <manifest.json>
      prints the fenced block the updater reads from release notes.
  components.py check-so <so> <id> <version>
      exit 1 unless the .so carries "PixelTether-core <id> <version>" (a stale build is refused).
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src", "app", "pixeltether", "backend"))
import corecatalog  # noqa: E402
import coreversion  # noqa: E402


def fileinfo(p):
    with open(p, "rb") as f:
        b = f.read()
    return {"sha256": hashlib.sha256(b).hexdigest(), "size": len(b)}


def app_manifest(cores_dir, app_version):
    with open(os.path.join(cores_dir, "variants.json")) as f:
        default = json.load(f)["default"]
    out = {"schema": 1, "kind": "app", "app": app_version, "cores": {}}
    for arch in sorted(os.listdir(cores_dir)):
        d = os.path.join(cores_dir, arch, default)
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith("_pixeltether_libretro.so"):
                continue
            cid = fn[:-len("_pixeltether_libretro.so")]
            v = coreversion.so_version(os.path.join(d, fn), cid)
            if not v:
                raise SystemExit("%s/%s carries no PixelTether-core version string (stale build?)" % (arch, fn))
            c = out["cores"].setdefault(cid, {"version": v[1], "files": {}})
            if c["version"] != v[1]:
                raise SystemExit("%s: different versions per arch (%s / %s)" % (cid, c["version"], v[1]))
            c["files"][arch] = {"so": fileinfo(os.path.join(d, fn)),
                                "info": fileinfo(os.path.join(d, cid + "_pixeltether_libretro.info"))}
    if coreversion.validate(out) is None:
        raise SystemExit("app manifest does not validate")
    return out


def core_manifest(cid, core_dir, min_app, asset):
    meta = corecatalog.BUILTIN_META.get(cid)
    if meta is None:
        with open(os.path.join(core_dir, "core-meta.json")) as f:
            meta = json.load(f)
        if not meta.get("stock"):               # muOS lists our core beside this one: without it nobody could choose it
            raise SystemExit("%s: core-meta.json names no stock core" % cid)
    so, info = "%s_pixeltether_libretro.so" % cid, "%s_pixeltether_libretro.info" % cid
    files, ver = {}, None
    for arch in sorted(os.listdir(core_dir)):
        p = os.path.join(core_dir, arch, so)
        if not os.path.isfile(p):
            continue
        v = coreversion.so_version(p, cid)
        if not v or (ver and v[1] != ver):
            raise SystemExit("%s: missing or inconsistent version string" % p)
        ver = v[1]
        files[arch] = {"so": fileinfo(p), "info": fileinfo(os.path.join(core_dir, info))}
        # lockstep cores 1.4.0+: the pinned stock emulator (same build on every console and phone, no "different core")
        sp = os.path.join(core_dir, arch, "%s_pixeltether_stock.so" % cid)
        if os.path.isfile(sp):
            files[arch]["stock"] = fileinfo(sp)
    m = dict(meta)
    m.update({"schema": 1, "kind": "core", "core": cid, "version": ver, "min_app": min_app, "asset": asset,
              "so": so, "info": info, "files": files})
    if any("stock" in f for f in files.values()):
        m["stock_so"] = "%s_pixeltether_stock.so" % cid
    try:
        corecatalog.validate_core(m, len(json.dumps(m)))
    except corecatalog.ManifestError as e:
        raise SystemExit("core manifest does not validate: %s" % e)
    return m


def main(a):
    if a[0] == "app":
        m, out = app_manifest(a[1], a[2]), a[3]
    elif a[0] == "core":
        m, out = core_manifest(a[1], a[2], a[3], a[4]), a[5]
    elif a[0] == "notes":
        with open(a[1]) as f:
            m = json.load(f)
        print("```json pixeltether-components\n%s\n```" % json.dumps(m, sort_keys=True, separators=(",", ":")))
        return 0
    elif a[0] == "check-so":
        v = coreversion.so_version(a[1], a[2])
        if not v or v[1] != a[3]:
            print("%s: carries %s, expected %s %s" % (a[1], v, a[2], a[3]))
            return 1
        return 0
    else:
        raise SystemExit(__doc__)
    with open(out, "w") as f:
        json.dump(m, f, indent=1, sort_keys=True)
        f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
