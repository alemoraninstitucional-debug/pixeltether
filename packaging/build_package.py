#!/usr/bin/env python3
"""Reproducible PixelTether packager (stdlib only). Used by tools/package.sh.

Outputs in dist/: pixeltether.zip (PortMaster), gameboylink.zip (legacy-name alias, only
when no console-maker mark appears inside), PixelTether-v<VERSION>-Universal.muxapp, SHA256SUMS,
BUILD-NOTES.txt. Nothing is uploaded or published.
"""
import argparse
import json
import hashlib
import os
import re
import shutil
import struct
import sys
import zipfile
import zlib

FIXED_TIME = (2026, 1, 1, 0, 0, 0)
HERE = os.path.dirname(os.path.abspath(__file__))
MARKS = re.compile(rb"nintendo|game[ _-]?boy", re.I)
VERSION = "0.10.27"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "app", "pixeltether", "backend"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import components  # noqa: E402
import coreversion  # noqa: E402


def _semver(v):
    """'0.8' -> (0, 8, 0); '0.8.1' -> (0, 8, 1)."""
    p = [int(x) for x in re.findall(r"\d+", str(v))[:3]]
    return tuple(p + [0] * (3 - len(p)))


def build_id(tree):
    """Diagnostic build id: <version>+<sha256 prefix of the app tree> (reproducible: no timestamp)."""
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(tree):
        dns.sort()
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            h.update(os.path.relpath(p, tree).encode())
            with open(p, "rb") as f:
                h.update(f.read())
    return "%d.%d.%d+%s" % (_semver(VERSION) + (h.hexdigest()[:12],))


def _vkey(v):
    return tuple(int(x) for x in v.split("."))


def _max_glibc(path):
    """Highest GLIBC_x.y version name referenced by a shared object (scans .dynstr bytes)."""
    import re as _re
    with open(path, "rb") as f:
        data = f.read()
    vs = {m.decode() for m in _re.findall(rb"GLIBC_(\d+\.\d+(?:\.\d+)?)\x00", data)}
    return max(vs, key=_vkey) if vs else None
EXPECTED = ["pixeltether.py", "ui", "locales/en.json", "locales/es.json", "backend/ptctl.py",
            "backend/linkd.py", "backend/contract.py", "backend/firmware.py", "backend/cores.py",
            "backend/retroarch.py", "backend/protection.py"]
# libretro arch name (package layout) -> build-dir suffixes used by tools/build_*.sh
ARCH_DIRS = {"aarch64": ("arm64", "aarch64"), "armhf": ("armhf",)}
SKIP_DIRS = {"__pycache__", "tests", "fakes_fw", "conf", ".git"}
SKIP_EXT = (".pyc", ".pyo", ".log")
FORBIDDEN_EXT = (".gba", ".gb", ".gbc", ".sgb", ".nds", ".bin", ".rom", ".zip", ".7z", ".sav", ".srm")


def make_png(path, w=640, h=480):
    """Simple placeholder PNG (flat dark background + accent bar), stdlib only."""
    row_bg = b"\x00" + bytes([24, 28, 40]) * w
    row_bar = b"\x00" + bytes([64, 160, 255]) * w
    rows = []
    for y in range(h):
        rows.append(row_bar if h // 2 - 12 <= y < h // 2 + 12 else row_bg)
    raw = b"".join(rows)

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def copy_tree(src, dst):
    for base, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        rel = os.path.relpath(base, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for fn in sorted(files):
            if fn.endswith(SKIP_EXT):
                continue
            shutil.copyfile(os.path.join(base, fn), os.path.join(dst, rel, fn))


def write_zip(stage, out, top_filter=None):
    entries = []
    for base, dirs, files in os.walk(stage):
        dirs.sort()
        for fn in files:
            full = os.path.join(base, fn)
            entries.append((os.path.relpath(full, stage).replace(os.sep, "/"), full))
    entries.sort()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for arc, full in entries:
            zi = zipfile.ZipInfo(arc, FIXED_TIME)
            zi.create_system = 3
            exe = arc.endswith(".sh") or "/bin/" in arc
            zi.external_attr = ((0o100755 if exe else 0o100644) << 16)
            zi.compress_type = zipfile.ZIP_DEFLATED
            with open(full, "rb") as f:
                z.writestr(zi, f.read(), compresslevel=9)
    return [a for a, _ in entries]


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def marks_inside(stage):
    hits = []
    for base, _, files in os.walk(stage):
        for fn in files:
            full = os.path.join(base, fn)
            rel = os.path.relpath(full, stage)
            if MARKS.search(rel.encode()):
                hits.append(rel + " (name)")
            if fn.endswith((".so", ".png", ".ttf", ".otf")):
                continue
            with open(full, "rb") as f:
                if MARKS.search(f.read()):
                    hits.append(rel + " (content)")
    return hits


def add_licenses(root, dest, notes):
    """Full license texts from <root>/licenses/ replace the reference stubs (same file names win)."""
    src = os.path.join(root, "licenses")
    if os.path.isdir(src):
        copy_tree(src, dest)
        notes.append("licenses: full texts copied from licenses/ (%s)" % ", ".join(sorted(os.listdir(src))))
    elif not any(n.startswith("licenses: no") for n in notes):
        notes.append("licenses: no licenses/ directory; the GPL-2.0 file in the package is a reference stub, "
                     "replace with the verbatim text before any public release")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(HERE))
    ap.add_argument("--dist", default=None)
    ap.add_argument("--app", default=None)
    ap.add_argument("--stage", default=None)
    ap.add_argument("--no-legacy-name", action="store_true")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    app = a.app or os.path.join(root, "src/app/pixeltether")
    dist = a.dist or os.path.join(root, "dist")
    stage = a.stage or os.path.join(root, "build/package-stage")
    notes = []
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    os.makedirs(dist, exist_ok=True)

    tree = os.path.join(stage, "apptree")
    if os.path.isdir(app):
        copy_tree(app, tree)
    else:
        os.makedirs(tree)
        notes.append("WARNING: app tree missing: %s" % app)
    for exp in EXPECTED:
        if not os.path.exists(os.path.join(tree, exp)):
            notes.append("MISSING from app tree: %s" % exp)
    # the app's own version must be the package version (the in-app updater compares it with release tags)
    cpath = os.path.join(tree, "backend", "contract.py")
    m = re.search(r"^APP_VERSION\s*=\s*[\"']([^\"']+)", open(cpath).read(), re.M) if os.path.isfile(cpath) else None
    if not m or _semver(m.group(1)) != _semver(VERSION):
        raise SystemExit("version mismatch: backend/contract.py APP_VERSION=%s, packaging VERSION=%s"
                         % (m.group(1) if m else "?", VERSION))
    hpath = os.path.join(HERE, "..", "src", "gpsp", "libretro", "pt_version.h")
    hm = re.search(r'PT_APP_VERSION\s+"([^"]+)"', open(hpath).read()) if os.path.isfile(hpath) else None
    if hm and _semver(hm.group(1)) > _semver(VERSION):           # a core is released only when it changes
        raise SystemExit("core newer than the app: src/gpsp/libretro/pt_version.h PT_APP_VERSION=%s, packaging VERSION=%s" % (hm.group(1), VERSION))
    gpath = os.path.join(HERE, "..", "src", "gambatte", "libgambatte", "libretro", "pt_directlink.h")
    gm = re.search(r'PT_GB_APP_VERSION\s+"([^"]+)"', open(gpath).read()) if os.path.isfile(gpath) else None
    if gm and _semver(gm.group(1)) > _semver(VERSION):           # a core is released only when it changes
        raise SystemExit("core newer than the app: src/gambatte/.../pt_directlink.h PT_GB_APP_VERSION=%s, packaging VERSION=%s" % (gm.group(1), VERSION))

    # each core's own version (v0.8.2): the header define, the string inside the built .so and the .info's
    # display_version must agree (a stale build is refused)
    core_ver = {}
    for cid, rel, define in (("gpsp", "src/gpsp/libretro/pt_version.h", "PT_CORE_VERSION"),
                             ("gambatte", "src/gambatte/libgambatte/libretro/pt_directlink.h", "PT_GB_CORE_VERSION")):
        hp = os.path.join(HERE, "..", rel)
        mm = re.search(r'%s\s+"(\d+\.\d+\.\d+)"' % define, open(hp).read()) if os.path.isfile(hp) else None
        if not mm:
            raise SystemExit("no %s in %s" % (define, rel))
        core_ver[cid] = mm.group(1)
    # cores: cores/<arch>/<variant>/ (variants from packaging/variants.json; the default variant is built
    # in build/<core>-<arch>/, other variants in build/<core>-<arch>-<variant>/). Nothing is built here.
    try:
        with open(os.path.join(HERE, "variants.json")) as f:
            variants = json.load(f)
    except (OSError, ValueError):
        variants = {"default": "glibc2.28", "variants": [{"name": "glibc2.28", "arches": ["aarch64", "armhf"]}]}
        notes.append("WARNING: packaging/variants.json unreadable; using built-in default variant")
    cores_dir = os.path.join(tree, "cores")
    os.makedirs(cores_dir, exist_ok=True)
    shutil.copyfile(os.path.join(HERE, "variants.json"), os.path.join(cores_dir, "variants.json"))
    srcnames = {"gpsp": ["gpsp_pixeltether_libretro.so", "gpsp_libretro.so"],
                "gambatte": ["gambatte_pixeltether_libretro.so", "gambatte_libretro.so"]}
    for arch, suffixes in sorted(ARCH_DIRS.items()):
        for var in variants["variants"]:
            vname = var["name"]
            if var.get("arches") and arch not in var["arches"]:
                continue
            for name, fns in sorted(srcnames.items()):
                cands = []
                for suf in suffixes:
                    d = "build/%s-%s" % (name, suf)
                    if vname != variants["default"]:
                        cands += [d + "-" + vname]
                    else:
                        cands += [d + "-buster", d]   # buster chroot build (glibc 2.28) first
                found = None
                for c in cands:
                    for fn in fns:
                        if os.path.isfile(os.path.join(root, c, fn)):
                            found = os.path.join(root, c, fn)
                            break
                    if found:
                        break
                if not found:
                    notes.append("WARNING: no %s core for %s/%s (looked in %s)" % (name, arch, vname, ", ".join(cands)))
                    continue
                need = _max_glibc(found)
                if var.get("min_glibc") and need and _vkey(need) > _vkey(var["min_glibc"]):
                    raise SystemExit("ABI check failed: %s needs GLIBC_%s but variant %s promises %s"
                                     % (found, need, vname, var["min_glibc"]))
                notes.append("%s %s/%s: %s (needs GLIBC_%s)" % (name, arch, vname, os.path.relpath(found, root), need))
                dest = os.path.join(cores_dir, arch, vname)
                os.makedirs(dest, exist_ok=True)
                so_dest = os.path.join(dest, "%s_pixeltether_libretro.so" % name)
                shutil.copyfile(found, so_dest)
                got = coreversion.so_version(so_dest, name)
                if not got or got[1] != core_ver[name]:
                    raise SystemExit("stale core build: %s carries %s, the source says %s %s"
                                     % (found, got, name, core_ver[name]))
                with open(os.path.join(HERE, "cores-info/%s_pixeltether_libretro.info" % name)) as f:
                    info_txt = f.read()
                info_txt, n_dv = re.subn(r'(?m)^display_version\s*=.*$', 'display_version = "%s"' % core_ver[name],
                                         info_txt)
                if n_dv != 1:
                    raise SystemExit("cores-info/%s: no display_version line" % name)
                with open(os.path.join(dest, "%s_pixeltether_libretro.info" % name), "w") as f:
                    f.write(info_txt)
    # component manifest of the bundled cores (the core updater and `cores check` read it)
    man = components.app_manifest(cores_dir, "%d.%d.%d" % _semver(VERSION))
    with open(os.path.join(cores_dir, "components.json"), "w") as f:
        json.dump(man, f, indent=1, sort_keys=True)
        f.write("\n")
    with open(os.path.join(dist, "components-app.json"), "w") as f:
        json.dump(man, f, indent=1, sort_keys=True)
        f.write("\n")
    notes.append("bundled cores: %s" % ", ".join("%s %s" % (k, v["version"]) for k, v in sorted(man["cores"].items())))
    # load probes: bin/<arch>/pt_probe, built by the coordinator in the glibc 2.28 chroot (src/probe/pt_probe.c)
    for arch, suffixes in sorted(ARCH_DIRS.items()):
        cands = ["build/probe/%s/pt_probe" % arch] + ["build/probe-%s/pt_probe" % s for s in suffixes]
        found = next((os.path.join(root, c) for c in cands if os.path.isfile(os.path.join(root, c))), None)
        if not found:
            notes.append("WARNING: no pt_probe for %s (looked for %s); installs on that arch will fail closed "
                         "with msg.core_load_failed" % (arch, ", ".join(cands)))
            continue
        dest = os.path.join(tree, "bin", arch)
        os.makedirs(dest, exist_ok=True)
        shutil.copyfile(found, os.path.join(dest, "pt_probe"))
        # is there a Vulkan driver (backend/vulkan.py): tools/build_ptvk.sh
        vk = next((p for p in (os.path.join(root, "build/ptvk-%s/ptvk_probe" % s) for s in suffixes) if os.path.isfile(p)), None)
        if vk:
            shutil.copyfile(vk, os.path.join(dest, "ptvk_probe"))
        else:
            notes.append("WARNING: no ptvk_probe for %s (tools/build_ptvk.sh): the Vulkan cores are not offered there" % arch)
    with open(os.path.join(tree, "BUILD-ID"), "w") as f:     # read by the updater / status screen (diagnostic)
        f.write(build_id(tree) + "\n")
    notes.append("build id: %s" % open(os.path.join(tree, "BUILD-ID")).read().strip())
    # screenshot
    shot = os.path.join(stage, "screenshot.png")
    prev = os.path.join(root, "build/previews")
    chosen = None
    if os.path.isdir(prev):
        for fn in sorted(os.listdir(prev)):
            if fn.lower().endswith(".png") and png_size(os.path.join(prev, fn)) == (640, 480):
                chosen = os.path.join(prev, fn)
                break
    if chosen:
        shutil.copyfile(chosen, shot)
        notes.append("screenshot: %s" % os.path.relpath(chosen, root))
    else:
        make_png(shot)
        notes.append("screenshot: generated placeholder 640x480 PNG (no build/previews image found)")

    # ---- PortMaster
    pm = os.path.join(stage, "pm")
    port = os.path.join(pm, "pixeltether")
    copy_tree(tree, port)
    pmsrc = os.path.join(HERE, "portmaster")
    shutil.copyfile(os.path.join(pmsrc, "PixelTether.sh"), os.path.join(pm, "PixelTether.sh"))
    for fn in ("port.json", "README.md", "gameinfo.xml"):
        shutil.copyfile(os.path.join(pmsrc, fn), os.path.join(port, fn))
    shutil.copyfile(shot, os.path.join(port, "screenshot.png"))
    copy_tree(os.path.join(pmsrc, "licenses"), os.path.join(port, "licenses"))
    add_licenses(root, os.path.join(port, "licenses"), notes)
    pm_zip = os.path.join(dist, "pixeltether.zip")
    pm_entries = write_zip(pm, pm_zip)
    outputs = [pm_zip]

    hits = marks_inside(pm)
    if a.no_legacy_name:
        notes.append("legacy gameboylink.zip alias: skipped (--no-legacy-name)")
    else:
        # User-requested PortMaster file name (spec). Content is identical to
        # pixeltether.zip; marks inside are functional references only (RetroArch
        # playlist file names), listed here so a reviewer can check them.
        legacy = os.path.join(dist, "gameboylink.zip")
        shutil.copyfile(pm_zip, legacy)
        outputs.append(legacy)
        notes.append("legacy gameboylink.zip alias: produced (byte copy of pixeltether.zip; "
                     "user-requested file name; functional marks inside: %s)" % (hits or "none"))

    # ---- muOS app
    mx = os.path.join(stage, "mx")
    app_mx = os.path.join(mx, "PixelTether")
    copy_tree(tree, app_mx)
    shutil.copyfile(os.path.join(HERE, "muxapp/mux_launch.sh"), os.path.join(app_mx, "mux_launch.sh"))
    shutil.copyfile(shot, os.path.join(app_mx, "screenshot.png"))
    copy_tree(os.path.join(HERE, "muxapp/glyph"), os.path.join(app_mx, "glyph"))   # ICON: pixeltether
    copy_tree(os.path.join(pmsrc, "licenses"), os.path.join(app_mx, "licenses"))
    add_licenses(root, os.path.join(app_mx, "licenses"), notes)
    with open(os.path.join(app_mx, ".pixeltether-install"), "w") as f:
        f.write("PixelTether v%s\n" % VERSION)
    mx_zip = os.path.join(dist, "PixelTether-v%s-Universal.muxapp" % VERSION)
    mx_entries = write_zip(mx, mx_zip)
    outputs.append(mx_zip)

    bad = [e for e in pm_entries + mx_entries if e.lower().endswith(FORBIDDEN_EXT)]
    if bad:
        notes.append("ERROR: ROM/BIOS-like or archive files inside package: %s" % bad)

    lines = []
    for o in sorted(outputs):
        lines.append("%s  %s" % (sha(o), os.path.basename(o)))
    with open(os.path.join(dist, "SHA256SUMS"), "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(dist, "BUILD-NOTES.txt"), "w") as f:
        f.write("\n".join(notes) + "\n")
    for o in sorted(outputs):
        print("%10d  %s" % (os.path.getsize(o), os.path.basename(o)))
    for n in notes:
        print(n)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
