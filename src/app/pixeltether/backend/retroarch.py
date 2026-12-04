#!/usr/bin/env python3
"""Detect the RetroArch that the firmware really launches (stdlib only, 3.7+).

Never decides by ``uname -m``: the core ABI is taken from the ELF header of the
effective retroarch executable. Everything takes a ``root`` prefix for fake trees.
Not verified on any device; known-path lists are marked unverified in ``evidence``.
"""
import json
import os
import re
import struct
import subprocess
import sys

DEFAULT_VARIANTS = {"schema": 1, "default": "glibc2.28",
                    "variants": [{"name": "glibc2.28", "min_glibc": "2.28",
                                  "arches": ["aarch64", "armhf"]}]}
MACHINES = {183: "aarch64", 40: "arm", 62: "x86_64", 3: "x86", 8: "mips"}
# unverified: typical RetroArch locations on handheld firmwares
KNOWN_PATHS = ("/usr/bin/retroarch", "/usr/local/bin/retroarch", "/opt/retroarch/bin/retroarch",
               "/opt/retroarch/bin/retroarch32", "/usr/bin/retroarch32", "/opt/muos/bin/retroarch",
               "/opt/muos/frontend/retroarch", "/usr/local/bin/retroarch32")
LAUNCH_SCRIPTS = ("/opt/muos/script/launch/lr-general.sh", "/usr/local/bin/retroarch.sh",
                  "/usr/bin/runemu.sh", "/usr/bin/emulatorlauncher")
PATH_DIRS = ("/usr/local/bin", "/usr/bin", "/bin", "/opt/retroarch/bin", "/opt/muos/bin")


def _p(root, path):
    return os.path.join(root, path.lstrip("/"))


def _read(path, limit=1 << 20):
    try:
        with open(path, "rb") as f:
            return f.read(limit)
    except OSError:
        return None


# ---------------------------------------------------------------------- ELF
def read_elf(path):
    """ELF class/machine/interp from the header. None when not a usable ELF."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if len(head) < 52 or head[:4] != b"\x7fELF":
                return None
            bits = {1: 32, 2: 64}.get(head[4])
            en = {1: "<", 2: ">"}.get(head[5])
            if not bits or not en:
                return None
            if bits == 64 and len(head) < 64:
                return None
            mach = struct.unpack(en + "H", head[18:20])[0]
            if bits == 64:
                phoff = struct.unpack(en + "Q", head[32:40])[0]
                flags = struct.unpack(en + "I", head[48:52])[0]
                phentsize, phnum = struct.unpack(en + "HH", head[54:58])
            else:
                phoff = struct.unpack(en + "I", head[28:32])[0]
                flags = struct.unpack(en + "I", head[36:40])[0]
                phentsize, phnum = struct.unpack(en + "HH", head[42:46])
            interp = None
            if phnum and 0 < phentsize <= 128 and phnum < 128:
                f.seek(phoff)
                tbl = f.read(phentsize * phnum)
                for i in range(phnum):
                    ph = tbl[i * phentsize:(i + 1) * phentsize]
                    if len(ph) < phentsize:
                        break
                    if struct.unpack(en + "I", ph[:4])[0] != 3:      # PT_INTERP
                        continue
                    if bits == 64:
                        off, size = struct.unpack(en + "Q", ph[8:16])[0], struct.unpack(en + "Q", ph[32:40])[0]
                    else:
                        off, size = struct.unpack(en + "I", ph[4:8])[0], struct.unpack(en + "I", ph[16:20])[0]
                    if 0 < size < 256:
                        f.seek(off)
                        interp = f.read(size).split(b"\0")[0].decode("ascii", "replace")
                    break
    except (OSError, struct.error):
        return None
    machine = MACHINES.get(mach, "unknown(%d)" % mach)
    arch = None
    if machine == "aarch64" and bits == 64:
        arch = "aarch64"
    elif machine == "arm" and bits == 32:
        hard = bool(flags & 0x400) or bool(interp and "armhf" in interp)
        soft = bool(flags & 0x200) or bool(interp and interp.endswith("ld-linux.so.3"))
        arch = "armhf" if hard and not (soft and not flags & 0x400) else ("armel" if soft else None)
    elif machine == "x86_64" and bits == 64:
        arch = "x86_64"
    return {"bits": bits, "machine": machine, "endian": "little" if en == "<" else "big",
            "interp": interp, "flags": flags, "arch": arch}


# -------------------------------------------------------------------- glibc
def parse_ldd_version(text):
    """glibc version from `ldd --version` output, or None (musl prints no glibc)."""
    first = (text or "").strip().splitlines()[:1]
    if not first:
        return None
    m = re.search(r"\)\s+(\d+\.\d+)", first[0]) or re.search(r"(\d+\.\d+)\s*$", first[0])
    return m.group(1) if m else None


def _version_key(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except (ValueError, AttributeError):
        return (0,)


def _libc_dirs(interp, arch):
    dirs = []
    if interp:
        dirs.append(os.path.dirname(interp))
    multi = {"aarch64": "aarch64-linux-gnu", "armhf": "arm-linux-gnueabihf", "x86_64": "x86_64-linux-gnu"}.get(arch)
    if multi:
        dirs += ["/lib/" + multi, "/usr/lib/" + multi]
    dirs += ["/lib", "/usr/lib", "/lib64", "/usr/lib64", "/lib32", "/usr/lib32"]
    seen = []
    for d in dirs:
        if d not in seen:
            seen.append(d)
    return seen


def glibc_version(root, interp, arch, run=None):
    """(version|None, libc kind, evidence). Order: libc-X.Y.so name, libc.so.6 string, ldd."""
    if interp and "musl" in interp:
        return None, "musl", "interp is musl"
    for d in _libc_dirs(interp, arch):
        cand = _p(root, d + "/libc.so.6")
        if not os.path.exists(cand):
            continue
        real = os.path.realpath(cand)
        m = re.search(r"libc-(\d+\.\d+)\.so$", os.path.basename(real))
        if m:
            return m.group(1), "glibc", "libc.so.6 -> %s" % os.path.basename(real)
        data = _read(real, 12 << 20) or b""
        m = re.search(rb"GNU C Library[^\n]{0,120}?release version (\d+\.\d+)", data)
        if m:
            return m.group(1).decode(), "glibc", "string in %s" % d + "/libc.so.6"
    if run is not None:
        try:
            out = run(["ldd", "--version"])
        except Exception:
            out = None
        v = parse_ldd_version(out)
        if v:
            return v, "glibc", "ldd --version"
    return None, "unknown", "libc.so.6 not found"


# ---------------------------------------------------------------------- cfg
def parse_cfg(text):
    d = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        d[k.strip()] = v.strip().strip('"')
    return d


def resolve_cfg_path(val, root, exe, cfg_path):
    """RetroArch path semantics: ':' = app dir, '~' = home, 'default' = unset."""
    if not val or val == "default":
        return None
    if val.startswith(":"):
        base = os.path.dirname(exe) if exe else "/"
        return os.path.normpath(base + "/" + val[1:].lstrip("/\\"))
    if val.startswith("~"):
        home = os.environ.get("HOME", "/root") if root in ("/", "") else "/root"
        return os.path.normpath(home + val[1:])
    if val.startswith("/"):
        return val
    base = os.path.dirname(cfg_path) if cfg_path else "/"
    return os.path.normpath(os.path.join(base, val))


# ----------------------------------------------------------------- variants
def load_variants(app_dir=None):
    cands = []
    if os.environ.get("PIXELTETHER_VARIANTS"):
        cands.append(os.environ["PIXELTETHER_VARIANTS"])
    if app_dir:
        cands += [os.path.join(app_dir, "cores", "variants.json"), os.path.join(app_dir, "variants.json"),
                  os.path.join(app_dir, "..", "..", "..", "packaging", "variants.json")]
    for c in cands:
        try:
            with open(c) as f:
                d = json.load(f)
            if isinstance(d.get("variants"), list) and d.get("default"):
                return d
        except (OSError, ValueError, AttributeError):
            continue
    return DEFAULT_VARIANTS


def pick_variant(variants, arch, glibc):
    """(name, warnings). Highest min_glibc not above the system glibc; default when unknown."""
    default = variants.get("default")
    warns = []
    if not glibc:
        return default, ["glibc_unknown"]
    best = None
    for v in variants["variants"]:
        if v.get("arches") and arch not in v["arches"]:
            continue
        if _version_key(v.get("min_glibc", "0")) > _version_key(glibc):
            continue
        mx = v.get("max_glibc")
        if mx and _version_key(glibc) > _version_key(mx):
            continue
        if best is None or _version_key(v.get("min_glibc", "0")) > _version_key(best.get("min_glibc", "0")):
            best = v
    if best is None:
        return default, ["glibc_older_than_every_variant"]
    return best["name"], warns


# ------------------------------------------------------------------ detect
def _proc_candidates(proc_root):
    out = []
    try:
        pids = [p for p in os.listdir(proc_root) if p.isdigit()]
    except OSError:
        return out
    for pid in sorted(pids, key=int):
        base = os.path.join(proc_root, pid)
        raw = _read(os.path.join(base, "cmdline"), 65536)
        if not raw:
            continue
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]
        if not argv or not os.path.basename(argv[0]).startswith("retroarch"):
            continue
        try:
            exe = os.readlink(os.path.join(base, "exe"))
        except OSError:
            exe = argv[0]
        out.append({"path": exe, "source": "process", "argv": argv})
    return out


def _script_candidates(root, scripts):
    out = []
    for s in scripts:
        data = _read(_p(root, s))
        if not data:
            continue
        txt = data.decode("utf-8", "replace")
        found = re.findall(r"(?<![\w./-])((?:/[\w.+-]+)+/retroarch(?:32)?)(?![\w.-])", txt)
        for f in found:
            out.append({"path": f, "source": "launch_script:" + s, "script": txt})
        if not found and re.search(r"(?m)^\s*(?:exec\s+|sudo\s+)?retroarch(?:32)?\s", txt):
            for d in PATH_DIRS:
                if os.path.isfile(_p(root, d + "/retroarch")):
                    out.append({"path": d + "/retroarch", "source": "launch_script:%s (PATH)" % s, "script": txt})
                    break
    return out


def _follow_wrapper(root, path, depth=0):
    """If ``path`` is a shell wrapper, return the retroarch ELF it points to."""
    data = _read(_p(root, path), 4096)
    if not data or not data.startswith(b"#!") or depth > 1:
        return None
    m = re.search(rb"((?:/[\w.+-]+)+/retroarch(?:32)?)\b", data)
    if m and m.group(1).decode() != path:
        return m.group(1).decode()
    return None


def _rawcfg_from_script(script):
    m = re.search(r"RA_CONF=\"?([^\s\"]+)", script or "")
    return m.group(1) if m else None


def detect(root="/", fw=None, app_dir=None, proc_root=None, run=None, prefer_arch=None):
    """Return the effective RetroArch description (see module doc)."""
    root = root or "/"
    if proc_root is None and root == "/":
        proc_root = "/proc"
    cands = []
    if proc_root:
        for pc in _proc_candidates(proc_root):
            if root != "/" and pc["path"].startswith(root.rstrip("/") + "/"):   # fake trees: exe link has host path
                pc["path"] = pc["path"][len(root.rstrip("/")):]
            cands.append(pc)
    scripts = list(LAUNCH_SCRIPTS)
    if fw and fw.get("launch_scripts"):
        scripts = list(fw["launch_scripts"]) + scripts
    cands += _script_candidates(root, scripts)
    cands += [{"path": k, "source": "known_path (unverified)"} for k in KNOWN_PATHS]
    seen, usable = set(), []
    for c in cands:
        path = c["path"]
        real = os.path.realpath(_p(root, path)) if root != "/" or not path.startswith("/proc") else path
        if real in seen:
            continue
        if not os.path.isfile(real):
            continue
        elf = read_elf(real)
        if elf is None:
            tgt = _follow_wrapper(root, path)
            if tgt:
                real2 = os.path.realpath(_p(root, tgt))
                elf = read_elf(real2) if os.path.isfile(real2) else None
                if elf:
                    c = dict(c, path=tgt, source=c["source"] + " (wrapper)")
                    real = real2
        if elf is None:
            continue
        seen.add(real)
        usable.append((c, real, elf))
    res = {"found": False, "exe": None, "exe_real": None, "source": None, "elf": None, "glibc": None,
           "libc": None, "libc_evidence": None, "cfg": None, "cfg_source": None,
           "libretro_directory": None, "libretro_info_path": None, "libretro_directory_raw": None,
           "libretro_info_path_raw": None, "candidates": [], "variant": None, "warnings": [],
           "unverified": []}
    res["candidates"] = [{"path": c["path"], "source": c["source"], "arch": e["arch"]} for c, _, e in usable]
    if not usable:
        res["warnings"].append("retroarch_not_found")
        return res
    pick = usable[0]
    if prefer_arch:
        for u in usable:
            if u[2]["arch"] == prefer_arch:
                pick = u
                break
    c, real, elf = pick
    res.update({"found": True, "exe": c["path"], "exe_real": real, "source": c["source"], "elf": elf})
    if "known_path" in c["source"]:
        res["unverified"].append("retroarch path came from a known-path guess")
    glibc, libc, ev = glibc_version(root, elf["interp"], elf["arch"], run)
    res.update({"glibc": glibc, "libc": libc, "libc_evidence": ev})
    # active retroarch.cfg
    argv = c.get("argv") or []
    cfg = None
    for i, a in enumerate(argv):
        if a in ("-c", "--config") and i + 1 < len(argv):
            cfg, res["cfg_source"] = argv[i + 1], "process cmdline"
    if not cfg:
        sc = _rawcfg_from_script(c.get("script"))
        if sc and "$" not in sc and os.path.isfile(_p(root, sc)):
            cfg, res["cfg_source"] = sc, "launch script RA_CONF"
    if not cfg:
        names = list((fw or {}).get("retroarch_cfg", [])) + [os.path.dirname(c["path"]) + "/retroarch.cfg"]
        for n in names:
            if os.path.isfile(_p(root, n)):
                cfg, res["cfg_source"] = n, "firmware default path"
                break
    if cfg:
        res["cfg"] = cfg
        data = _read(_p(root, cfg), 4 << 20)
        kv = parse_cfg(data.decode("utf-8", "replace") if data else "")
        for key in ("libretro_directory", "libretro_info_path"):
            raw = kv.get(key)
            res[key + "_raw"] = raw
            res[key] = resolve_cfg_path(raw, root, c["path"], cfg)
    if res["cfg"] is None:
        res["warnings"].append("retroarch_cfg_not_found")
    if elf["arch"] is None:
        res["warnings"].append("abi_unsupported")
    res["variant"], vw = pick_variant(load_variants(app_dir), elf["arch"], glibc)
    res["warnings"] += vw
    return res


def main(argv):
    root = argv[0] if argv else "/"
    print(json.dumps(detect(root), indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
