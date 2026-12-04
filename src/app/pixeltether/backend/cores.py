#!/usr/bin/env python3
"""PixelTether core manager (v0.7): `ptctl cores install|update|set-default|restore|uninstall|info`.

JSON on stdout; exit 0 on success, 1 with {"error": "msg.key", "detail": ...} otherwise.
Python 3.7+ stdlib only. Tested only against fake firmware trees (never on a device);
every firmware mechanism marked "unverified" below comes from memory or secondary sources.

Safety model
  * Install proceeds only if the PixelTether dir, the effective RetroArch executable and the
    effective cores dir are on the SAME filesystem (realpath + st_dev + /proc/self/mountinfo
    source), none of them read-only. Otherwise nothing is touched and the user sees exactly
    msg.core_dir_not_found; the technical reason goes to the "detail" field and conf/cores/cores.log.
  * Cores are chosen by the ELF of the RetroArch the firmware launches (retroarch.py), never
    by uname -m: package layout cores/<aarch64|armhf>/<variant>/.
  * A load probe (bin/<arch>/pt_probe) must pass before success is reported / default is set.
  * Everything is journalled (conf/cores/txn.json) and rolled back on any error or crash.
  * Saves, ROMs and BIOS are never touched; user edits made after us are never overwritten.
"""
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

try:
    from . import firmware, retroarch
except ImportError:  # run as a script
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import firmware
    import retroarch

PACKAGE_VERSION = "0.7"
CORES = {
    "gpsp": {"file": "gpsp_pixeltether_libretro.so", "info": "gpsp_pixeltether_libretro.info",
             "systems": ["gba"], "short": "gpsp_pixeltether"},
    "gambatte": {"file": "gambatte_pixeltether_libretro.so", "info": "gambatte_pixeltether_libretro.info",
                 "systems": ["gb", "gbc"], "short": "gambatte_pixeltether"},
}
SYSTEM_CORE = {"gb": "gambatte", "gbc": "gambatte", "gba": "gpsp"}
# libretro database playlist names (nominative use, needed for RetroArch compatibility)
PLAYLISTS = {"gba": "Nintendo - Game Boy Advance.lpl", "gb": "Nintendo - Game Boy.lpl",
             "gbc": "Nintendo - Game Boy Color.lpl"}
ES_EXT = {"gba": ".gba", "gb": ".gb", "gbc": ".gbc"}
# muOS ROM folder name patterns (unverified: folder names are user-configurable)
MUOS_FOLDER_RE = {"gba": r"^(nintendo )?game ?boy advance$|^gba$", "gbc": r"^(nintendo )?game ?boy colou?r$|^gbc$",
                  "gb": r"^(nintendo )?game ?boy$|^gb$"}
MUOS_ROM_ROOTS = ("/mnt/mmc/ROMS", "/mnt/sdcard/ROMS", "/run/muos/storage/roms", "/mnt/union/ROMS")
RO_FSTYPES = ("squashfs", "erofs", "iso9660", "cramfs")
# per-core RetroArch ABI forced by the firmware launcher (research/FIRMWARE-ABI.md: runemu.sh, not run on a device)
CORE_ARCH_PREF = {"rocknix": {"gpsp": "armhf"}, "unofficialos": {"gpsp": "armhf"}}
LAUNCH_NOTE = "config-level verification only; a real launch cannot be verified here"


class CoreError(Exception):
    def __init__(self, key, detail=None):
        Exception.__init__(self, key)
        self.key, self.detail = key, detail


class NeedsAuth(Exception):
    def __init__(self, path):
        Exception.__init__(self, path)
        self.path = path


# ------------------------------------------------------------ injection points
def _st_dev(path):
    return os.stat(path).st_dev


def _free_bytes(path):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def _statvfs_ro(path):
    try:
        return bool(os.statvfs(path).f_flag & getattr(os, "ST_RDONLY", 1))
    except (OSError, AttributeError):
        return False


def _read_mountinfo():
    with open("/proc/self/mountinfo", "r", errors="replace") as f:
        return f.read()


def _copy_file(src, dst):
    with open(src, "rb") as s, open(dst, "xb") as d:
        shutil.copyfileobj(s, d)


def _fsync_file(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _run_probe(probe, so):
    return subprocess.run([probe, so], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
                          universal_newlines=True)


# ------------------------------------------------------------------- paths/io
def _app_dir():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _conf_dir(app_dir):
    return os.path.join(os.environ.get("PIXELTETHER_CONF_DIR") or os.path.join(app_dir, "conf"), "cores")


def _atomic_write(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp%d" % os.getpid()
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, obj):
    _atomic_write(path, (json.dumps(obj, indent=1, sort_keys=True) + "\n").encode())


def _within(path, base):
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


# -------------------------------------------------------- mount table / partition
def _unesc(s):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def parse_mountinfo(text):
    out = []
    for line in (text or "").splitlines():
        if " - " not in line:
            continue
        left, right = line.split(" - ", 1)
        a, b = left.split(), right.split()
        if len(a) < 6 or len(b) < 2:
            continue
        out.append({"id": a[0], "parent": a[1], "majmin": a[2], "root": _unesc(a[3]),
                    "mountpoint": _unesc(a[4]), "opts": set(a[5].split(",")), "fstype": b[0],
                    "source": _unesc(b[1]), "super_opts": set(b[2].split(",")) if len(b) > 2 else set()})
    return out


def locate(real, mounts):
    best = None
    for m in mounts:
        if _within(real, m["mountpoint"]) and (best is None or len(m["mountpoint"]) >= len(best["mountpoint"])):
            best = m
    return best


def describe(path, mounts):
    """Facts about the filesystem holding ``path`` (nearest existing ancestor if missing)."""
    real = os.path.realpath(path)
    probe = real
    while not os.path.exists(probe) and probe != os.path.dirname(probe):
        probe = os.path.dirname(probe)
    ent = locate(real, mounts)
    d = {"real": real, "st_dev": _st_dev(probe), "mount_id": ent["id"] if ent else None,
         "mountpoint": ent["mountpoint"] if ent else None, "source": ent["source"] if ent else None,
         "fstype": ent["fstype"] if ent else None, "ro": False, "known": ent is not None}
    if ent:
        d["ro"] = ("ro" in ent["opts"] or "ro" in ent["super_opts"] or ent["fstype"] in RO_FSTYPES)
    if _statvfs_ro(probe):
        d["ro"] = True
    return d


def _mounts():
    try:
        return parse_mountinfo(_read_mountinfo())
    except OSError:
        return []


def partition_check(named, mounts=None):
    """``named``: ordered list of (name, path); first is the reference (the port install dir).

    Returns {"ok": bool, "reason": str|None, "parts": {name: describe()}}.
    """
    mounts = _mounts() if mounts is None else mounts
    parts, ref = {}, None
    if not mounts:
        return {"ok": False, "reason": "mountinfo unavailable", "parts": parts}
    for name, path in named:
        if not path or not os.path.exists(path):
            return {"ok": False, "reason": "missing: %s (%s)" % (name, path), "parts": parts}
        d = describe(path, mounts)
        parts[name] = d
        if not d["known"]:
            return {"ok": False, "reason": "no mount entry for %s (%s)" % (name, d["real"]), "parts": parts}
        if d["ro"]:
            return {"ok": False, "reason": "read-only mount for %s (%s on %s)" % (name, d["real"], d["mountpoint"]),
                    "parts": parts}
        if ref is None:
            ref = (name, d)
            continue
        if d["st_dev"] != ref[1]["st_dev"] or d["source"] != ref[1]["source"]:
            return {"ok": False, "reason": "%s (%s, dev %s, source %s) is not on the same filesystem as %s "
                    "(dev %s, source %s)" % (name, d["real"], d["st_dev"], d["source"], ref[0],
                                             ref[1]["st_dev"], ref[1]["source"]), "parts": parts}
    return {"ok": True, "reason": None, "parts": parts}


def _public_parts(parts):
    return {k: {x: v[x] for x in ("real", "st_dev", "mount_id", "mountpoint", "source", "fstype", "ro")}
            for k, v in parts.items()}


# ------------------------------------------------------------------ context
class Ctx:
    def __init__(self, root, app_dir, arch=None):
        self.root = root
        self.app_dir = app_dir
        self.conf = _conf_dir(app_dir)
        self.arch_hint = arch
        self.fw = firmware.detect(root)
        self.ra = retroarch.detect(root, fw=self.fw, app_dir=app_dir,
                                   proc_root=os.environ.get("PIXELTETHER_PROC_ROOT"))
        self.manifest_path = os.path.join(self.conf, "manifest.json")
        self.txn_path = os.path.join(self.conf, "txn.json")
        self.log_path = os.path.join(self.conf, "cores.log")
        self.backups = os.path.join(self.conf, "backups")
        self.authorized = set()
        self.force = False
        self.rom = None
        self._mounts_cache = None
        self._ra_cache = {}

    @property
    def arch(self):
        return (self.ra.get("elf") or {}).get("arch")

    @property
    def variant(self):
        return self.ra.get("variant")

    def ra_for(self, key):
        """RetroArch that loads core ``key``. ROCKNIX/UnofficialOS force retroarch32 for names matching
        "gpsp" (research/FIRMWARE-ABI.md, runemu.sh), so gpSP gets the armhf one when it exists."""
        pref = CORE_ARCH_PREF.get(self.fw["id"], {}).get(key)
        if pref and self.arch != pref and any(c["arch"] == pref for c in self.ra.get("candidates", [])):
            if key not in self._ra_cache:
                self._ra_cache[key] = retroarch.detect(self.root, fw=self.fw, app_dir=self.app_dir,
                                                       proc_root=os.environ.get("PIXELTETHER_PROC_ROOT"),
                                                       prefer_arch=pref)
            return self._ra_cache[key]
        return self.ra

    def arch_for(self, key):
        return (self.ra_for(key).get("elf") or {}).get("arch")

    def variant_for(self, key):
        return self.ra_for(key).get("variant")

    def mounts(self):
        if self._mounts_cache is None:
            self._mounts_cache = _mounts()
        return self._mounts_cache

    def log(self, msg):
        try:
            os.makedirs(self.conf, exist_ok=True)
            with open(self.log_path, "a") as f:
                f.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg))
        except OSError:
            pass

    def manifest(self):
        m = _load(self.manifest_path, None)
        if not m:
            m = {"schema": 2, "entries": [], "defaults": {}, "configs": [], "history": []}
        m.setdefault("entries", [])
        m.setdefault("defaults", {})
        m.setdefault("configs", [])
        m.setdefault("history", [])
        return m

    def full(self, path):
        return os.path.join(self.root, path.lstrip("/"))

    # effective directories: the real RetroArch config first, firmware defaults as fallback
    def cores_dir_lexical(self):
        return self.ra.get("libretro_directory") or self.fw.get("cores_dir")

    def info_dir_lexical(self):
        return self.ra.get("libretro_info_path") or self.fw.get("core_info_dir")

    def src_dir(self, key=None):
        env = os.environ.get("PIXELTETHER_CORES_SRC")
        if env:
            return env
        arch = self.arch_for(key) if key else self.arch
        variant = self.variant_for(key) if key else self.variant
        base = os.path.join(self.app_dir, "cores", arch or "unknown")
        v = os.path.join(base, variant or "")
        return v if variant and os.path.isdir(v) else base

    def probe_path(self, key=None):
        arch = self.arch_for(key) if key else self.arch
        return os.environ.get("PIXELTETHER_PROBE") or os.path.join(self.app_dir, "bin", arch or "unknown", "pt_probe")


# -------------------------------------------------------------- transactions
class Txn:
    """Undo journal persisted before every step; rollback also runs after a crash (recover())."""

    def __init__(self, ctx, journal=None):
        self.ctx = ctx
        self.j = journal or {"undo": [], "cleanup": []}

    def _save(self):
        _save_json(self.ctx.txn_path, self.j)

    def undo(self, op):
        self.j["undo"].append(op)
        self._save()

    def cleanup(self, path):
        self.j["cleanup"].append(path)
        self._save()

    def rollback(self):
        for op in reversed(self.j["undo"]):
            try:
                k = op["op"]
                if k == "unlink":
                    if os.path.lexists(op["path"]):
                        os.unlink(op["path"])
                elif k == "rename":
                    if os.path.lexists(op["src"]):
                        os.replace(op["src"], op["dst"])
                elif k == "restore":
                    if op.get("backup"):
                        with open(op["backup"], "rb") as f:
                            _atomic_write(op["target"], f.read(), op.get("mode"))
                    elif os.path.lexists(op["target"]):
                        os.unlink(op["target"])
            except OSError:
                pass
        self.commit()

    def commit(self):
        for p in self.j["cleanup"]:
            try:
                os.unlink(p)
            except OSError:
                pass
        try:
            os.unlink(self.ctx.txn_path)
        except OSError:
            pass


def recover(ctx):
    j = _load(ctx.txn_path, None)
    if j and "undo" in j:
        ctx.log("recovering interrupted transaction (rollback)")
        Txn(ctx, j).rollback()
        return True
    return False


# ------------------------------------------------------------- target checks
def _spec(name):
    n = name.lower()
    for k, v in CORES.items():
        if n in (k, v["file"], v["info"]):
            return k, v
    raise CoreError("msg.core_unknown", name)


def _fail_dir(ctx, reason):
    ctx.log("core dir check failed: " + reason)
    raise CoreError("msg.core_dir_not_found", reason)


def overlay_upper(real, mounts):
    """If ``real`` is inside an overlayfs mount (ROCKNIX/UnofficialOS/AmberELEC /tmp/cores), the writable
    upperdir path holding the same location, else None. Unverified on a device."""
    ent = locate(real, mounts)
    if not ent or ent["fstype"] != "overlay":
        return None
    for o in ent["super_opts"]:
        if o.startswith("upperdir="):
            rel = os.path.relpath(real, ent["mountpoint"])
            return os.path.normpath(os.path.join(o[len("upperdir="):], rel))
    return None


def _resolve_targets(ctx, keys=None, need_info=True):
    """Run every safety check. Returns dict(cores_lex, cores_real, info_lex, info_real, parts)."""
    fw = ctx.fw
    keys = keys or sorted(CORES)
    if fw["id"] == "unknown":
        raise CoreError("msg.firmware_unsupported")
    ras = {}
    for k in keys:
        ra = ctx.ra_for(k)
        if not ra.get("found"):
            _fail_dir(ctx, "retroarch executable not found (process, launch scripts, known paths)")
        arch = (ra.get("elf") or {}).get("arch")
        if arch is None or arch == "armel":
            raise CoreError("msg.abi_incompatible", "retroarch ELF: %s" % json.dumps(ra.get("elf")))
        if ctx.arch_hint and ctx.arch_hint != arch and k not in CORE_ARCH_PREF.get(fw["id"], {}):
            raise CoreError("msg.abi_incompatible", "requested %s, retroarch ELF is %s" % (ctx.arch_hint, arch))
        ras[k] = ra
    lex = ctx.cores_dir_lexical()
    if not lex:
        raise CoreError("msg.firmware_unsupported")
    real = os.path.realpath(ctx.full(lex))
    real_root = os.path.realpath(ctx.root)
    if not _within(real, real_root):
        raise CoreError("msg.core_dir_escape", lex)
    if not os.path.isdir(real):
        _fail_dir(ctx, "cores dir missing: %s" % lex)
    upper = overlay_upper(real, ctx.mounts())
    if upper:
        ctx.log("cores dir %s is an overlay; using upperdir %s" % (real, upper))
        real = upper
    elif lex == fw.get("cores_dir") and not fw.get("cores_writable"):
        _fail_dir(ctx, "cores dir not writable (immutable image): %s" % lex)
    named = [("install_dir", ctx.app_dir)]
    for k in keys:
        if ras[k]["exe_real"] not in [p for _, p in named]:
            named.append(("retroarch:" + k if len(set(r["exe_real"] for r in ras.values())) > 1 else "retroarch",
                          ras[k]["exe_real"]))
    named.append(("cores_dir", real))
    pc = partition_check(named, ctx.mounts())
    if not pc["ok"]:
        _fail_dir(ctx, pc["reason"])
    if not os.access(real, os.W_OK):
        _fail_dir(ctx, "cores dir not writable: %s" % lex)
    res = {"cores_lex": lex, "cores_real": real, "info_lex": None, "info_real": None,
           "parts": pc["parts"], "warnings": []}
    ilex = ctx.info_dir_lexical()
    if need_info and ilex:
        ireal = os.path.realpath(ctx.full(ilex))
        if os.path.isdir(ireal) and _within(ireal, real_root):
            ic = partition_check([("install_dir", ctx.app_dir), ("info_dir", ireal)], ctx.mounts())
            if ic["ok"] and os.access(ireal, os.W_OK):
                res["info_lex"], res["info_real"] = ilex, ireal
            else:
                res["warnings"].append("info dir skipped: %s" % (ic["reason"] or "not writable"))
        else:
            res["warnings"].append("info dir missing or outside root: %s" % ilex)
    return res


def run_probe(ctx, so, key=None):
    """Load-probe one core with the pt_probe matching that core's RetroArch arch. Raises msg.core_load_failed."""
    pp = ctx.probe_path(key)
    if not os.path.isfile(pp):
        raise CoreError("msg.core_load_failed", "probe missing: %s" % pp)
    try:
        r = _run_probe(pp, so)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CoreError("msg.core_load_failed", "probe did not run: %s" % e)
    obj = None
    for line in reversed((r.stdout or "").strip().splitlines()):
        try:
            obj = json.loads(line)
            break
        except ValueError:
            continue
    if r.returncode != 0 or not isinstance(obj, dict) or not obj.get("ok") or obj.get("api_version") != 1:
        raise CoreError("msg.core_load_failed", (obj or {}).get("error") if isinstance(obj, dict) and obj.get("error")
                        else "probe rc=%s %s" % (r.returncode, (r.stderr or "")[:200]))
    return {k: obj.get(k) for k in ("api_version", "library_name", "library_version", "valid_extensions")}


# ------------------------------------------------------------------ install
def cmd_install(ctx, name=None, update=False):
    recover(ctx)
    keys = [_spec(name)[0]] if name else sorted(CORES)
    man = ctx.manifest()
    known = {e["path"]: e for e in man["entries"]}
    if update:
        installed = {e["core"] for e in man["entries"]}
        keys = [k for k in keys if k in installed]
        if not keys:
            raise CoreError("msg.core_not_installed", name or "any")
    t = _resolve_targets(ctx, keys)
    plan, unchanged = [], []
    for key in keys:
        spec = CORES[key]
        src = ctx.src_dir(key)
        if not os.path.isdir(src):
            raise CoreError("msg.abi_incompatible", "no cores in package for %s/%s" % (ctx.arch_for(key),
                                                                                     ctx.variant_for(key)))
        if not os.path.isfile(os.path.join(src, spec["file"])):
            raise CoreError("msg.core_missing_in_package", spec["file"])
        parts = [("core", spec["file"], t["cores_real"], t["cores_lex"])]
        if t["info_real"] and os.path.isfile(os.path.join(src, spec["info"])):
            parts.append(("info", spec["info"], t["info_real"], t["info_lex"]))
        same, kplan = True, []
        for kind, fn, rdir, ldir in parts:
            rel = ldir.rstrip("/") + "/" + fn
            dest = os.path.join(rdir, fn)
            if os.path.islink(dest):
                raise CoreError("msg.core_dir_escape", rel)
            if os.path.exists(dest):
                ent = known.get(rel)
                if ent is None or _sha256(dest) != ent["sha256"]:
                    raise CoreError("msg.core_exists_foreign", rel)
                if _sha256(dest) != _sha256(os.path.join(src, fn)):
                    same = False
            else:
                same = False
            kplan.append((key, kind, fn, rdir, dest, rel, src))
        if same:
            unchanged.append(key)
        else:
            plan += kplan
    changed = sorted({p[0] for p in plan})
    total = sum(os.path.getsize(os.path.join(p[6], p[2])) for p in plan)
    if plan and _free_bytes(t["cores_real"]) < total * 2:
        raise CoreError("msg.no_space", t["cores_lex"])
    txn = Txn(ctx)
    pid = os.getpid()
    try:
        staged = []
        for key, kind, fn, rdir, dest, rel, src in plan:
            srcf = os.path.join(src, fn)
            want = _sha256(srcf)
            tmp = os.path.join(rdir, ".%s.pt-tmp%d" % (fn, pid))
            txn.undo({"op": "unlink", "path": tmp})
            _copy_file(srcf, tmp)
            _fsync_file(tmp)
            if _sha256(tmp) != want:
                raise CoreError("msg.core_hash_mismatch", fn)
            staged.append((key, kind, fn, dest, rel, tmp, want))
        for key, kind, fn, dest, rel, tmp, want in staged:
            if os.path.exists(dest):
                old = dest + ".pt-old%d" % pid
                txn.cleanup(old)
                txn.undo({"op": "rename", "src": old, "dst": dest})
                os.rename(dest, old)
            txn.undo({"op": "unlink", "path": dest})
            os.rename(tmp, dest)
        probes = {}
        for key in keys:                    # changed and unchanged: success is never claimed without a load
            probes[key] = run_probe(ctx, os.path.join(t["cores_real"], CORES[key]["file"]), key)
        prev = {e["core"]: e.get("version") for e in man["entries"] if e["kind"] == "core"}
        entries = [e for e in man["entries"] if e["core"] not in changed]
        for key, kind, fn, dest, rel, tmp, want in staged:
            ent = {"core": key, "kind": kind, "path": rel, "sha256": want, "size": os.path.getsize(dest),
                   "installed": int(time.time()), "arch": ctx.arch_for(key), "variant": ctx.variant_for(key)}
            if kind == "core":
                ent["version"] = probes[key].get("library_version")
                ent["library_name"] = probes[key].get("library_name")
            entries.append(ent)
        for e in entries:                   # refresh version info of unchanged cores
            if e["core"] in probes and e["kind"] == "core":
                e["version"] = probes[e["core"]].get("library_version")
                e["library_name"] = probes[e["core"]].get("library_name")
        p = t["parts"]["cores_dir"]
        man.update({"schema": 2, "firmware": ctx.fw["id"], "fw_version": ctx.fw.get("version"),
                    "arch": ctx.arch, "variant": ctx.variant, "package_version": PACKAGE_VERSION,
                    "retroarch": {"exe": ctx.ra["exe"], "arch": ctx.arch, "glibc": ctx.ra.get("glibc"),
                                  "cfg": ctx.ra.get("cfg")},
                    "partition": {"st_dev": p["st_dev"], "mount_source": p["source"], "mount_id": p["mount_id"],
                                  "mountpoint": p["mountpoint"]},
                    "entries": sorted(entries, key=lambda e: (e["core"], e["kind"]))})
        man["history"].append({"at": int(time.time()), "action": "update" if update else "install",
                               "cores": changed, "unchanged": unchanged,
                               "versions": {k: probes[k].get("library_version") for k in probes},
                               "previous": {k: prev.get(k) for k in keys}})
        _save_json(ctx.manifest_path, man)
        txn.commit()
    except BaseException as exc:
        txn.rollback()
        if isinstance(exc, CoreError):
            raise
        if isinstance(exc, OSError):
            k2 = {errno.ENOSPC: "msg.no_space", errno.EACCES: "msg.permission_denied",
                  errno.EPERM: "msg.permission_denied", errno.EROFS: "msg.core_dir_readonly"}.get(
                exc.errno, "msg.core_install_failed")
            raise CoreError(k2, str(exc))
        raise
    sup = default_support(ctx)
    res = {"installed" if not update else "updated": changed, "unchanged": unchanged, "cores": keys,
           "files": [p[5] for p in plan], "rolled_back": False, "arch": ctx.arch, "variant": ctx.variant,
           "per_core": {k: {"arch": ctx.arch_for(k), "variant": ctx.variant_for(k)} for k in keys},
           "probe": probes, "warnings": t["warnings"], "ask_default": True,
           "default_supported": sup["supported"], "default_support": sup,
           "default_mapping": {s: SYSTEM_CORE[s] for s in ("gb", "gbc", "gba") if SYSTEM_CORE[s] in keys}}
    return res


def cmd_update(ctx, name=None):
    return cmd_install(ctx, name, update=True)


def cmd_uninstall(ctx, name=None):
    recover(ctx)
    keys = [_spec(name)[0]] if name else sorted(CORES)
    man = ctx.manifest()
    if any(d.get("core") in keys for d in man["defaults"].values()):
        raise CoreError("msg.restore_default_first")
    removed, kept, missing, rest = [], [], [], []
    for e in man["entries"]:
        if e["core"] not in keys:
            rest.append(e)
            continue
        real = ctx.full(e["path"])
        if os.path.islink(real) or not os.path.exists(real):
            missing.append(e["path"])
        elif _sha256(real) != e["sha256"]:
            kept.append(e["path"])
        else:
            os.unlink(real)
            removed.append(e["path"])
    man["entries"] = rest
    man["history"].append({"at": int(time.time()), "action": "uninstall", "cores": keys})
    _save_json(ctx.manifest_path, man)
    return {"uninstalled": keys[0] if len(keys) == 1 else keys, "removed": removed, "kept_modified": kept,
            "already_missing": missing}


# ============================================================ default adapters
def _read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def _enc(text):
    return text.encode("utf-8", "surrogateescape")


def _core_file_path(ctx, spec):
    return ctx.cores_dir_lexical().rstrip("/") + "/" + spec["file"]


def _unsupported(why):
    return CoreError("msg.auto_default_unsupported", why)


class Adapter:
    name = ""
    verified_source = False
    notes = ""

    def check(self, ctx):
        """Raise msg.auto_default_unsupported when no safe method exists."""

    def systems_for(self, ctx, system):
        return [system]

    def plan(self, ctx, system, key, spec, rom):
        raise NotImplementedError

    def verify(self, ctx, system, key, spec, rom):
        raise NotImplementedError


class MuosAdapter(Adapter):
    name = "muos"
    verified_source = True
    notes = "per-ROM-folder override script (override dir, lr-general.sh: verified); folder names unverified"

    def check(self, ctx):
        da = ctx.fw["default_assign"]
        if not os.path.isfile(ctx.full(da["launcher"])):
            raise _unsupported("launcher missing")

    def systems_for(self, ctx, system):
        if system not in SYSTEM_CORE:
            return [system]
        found = []
        pat = re.compile(MUOS_FOLDER_RE[system], re.I)
        for r in MUOS_ROM_ROOTS:
            d = ctx.full(r)
            if os.path.isdir(d):
                found += [n for n in sorted(os.listdir(d)) if pat.search(n) and os.path.isdir(os.path.join(d, n))]
        return found

    def _target(self, ctx, system):
        if not re.fullmatch(r"[^/\\\x00-\x1f\x7f]+", system) or system in (".", ".."):
            raise CoreError("msg.invalid_system", system)
        return os.path.join(ctx.full(ctx.fw["default_assign"]["override_dir"]), system + ".sh")

    def plan(self, ctx, system, key, spec, rom):
        launcher = ctx.full(ctx.fw["default_assign"]["launcher"])
        anchor = 'retroarch "$@" -L "$MUOS_SHARE_DIR/core/$CORE" "$FILE"'
        try:
            src = _read_text(launcher)
        except OSError:
            raise _unsupported("launcher missing")
        if src.splitlines().count(anchor) != 1:
            raise _unsupported("launcher layout not recognised")
        new = 'retroarch "$@" -L "$MUOS_SHARE_DIR/core/%s" "$FILE"' % spec["file"]
        content = _enc(src.replace(anchor + "\n", new + "\n", 1))
        return [{"type": "file", "target": self._target(ctx, system), "new": content, "mode": 0o755}]

    def verify(self, ctx, system, key, spec, rom):
        t = self._target(ctx, system)
        try:
            txt = _read_text(t)
        except OSError:
            return {"verified_config": False, "detail": "override script missing"}
        m = re.findall(r'-L "\$MUOS_SHARE_DIR/core/([^"]+)"', txt)
        ok = bool(m) and m[-1] == spec["file"] and os.path.isfile(
            os.path.join(os.path.realpath(ctx.full(ctx.cores_dir_lexical())), spec["file"]))
        shadow = []
        if rom:       # per-game cfg (research/FIRMWARE-ABI.md: info/content/<dir>/<stem>.cfg, unverified)
            stem = os.path.splitext(os.path.basename(rom))[0]
            g = ctx.full("/opt/muos/share/info/content/%s/%s.cfg" % (os.path.basename(os.path.dirname(rom)), stem))
            if os.path.isfile(g):
                shadow.append(g)
        return {"verified_config": ok and not shadow, "_cfg_ok": ok, "effective_core": m[-1] if m else None,
                "config": t, "shadowed_by": shadow,
                "note": "muOS per-game cfg respected, never edited; mechanism unverified"}


_SYS_RE = re.compile(r"<system>.*?</system>", re.S)
_CMD_RE = re.compile(r"(<command>)(.*?)(</command>)", re.S)
_L_RE = re.compile(r"(-L\s+)(\"[^\"]*\"|'[^']*'|\S+)")


def _es_find(text, sysname):
    for m in _SYS_RE.finditer(text):
        n = re.search(r"<name>\s*([^<]*?)\s*</name>", m.group(0))
        if n and n.group(1).lower() == sysname:
            return m
    return None


def _kv_re(key, style):
    if style == "xml":
        return re.compile(r'^\s*<\w+\s+name="%s"\s+value="([^"]*)"\s*/>\s*$' % re.escape(key))
    return re.compile(r"^\s*%s\s*=\s*(.*?)\s*$" % re.escape(key))


def _kv_active(lines, key, style="kv"):
    rx = _kv_re(key, style)
    hits = []
    for i, ln in enumerate(lines):
        m = rx.match(ln.rstrip("\r\n"))
        if m:
            hits.append((i, m.group(1)))
    return hits


def _kv_line(k, v, style, ending="\n"):
    if style == "xml":
        return '<string name="%s" value="%s" />%s' % (k, v, ending)
    return "%s=%s%s" % (k, v, ending)


def _kv_edit(text, want, style="kv"):
    """Set ``want`` {key: value} in ``text`` touching only those lines. Returns (text, keys, added_nl)."""
    lines = text.splitlines(True)
    keys, added_nl = {}, False
    for k, v in sorted(want.items()):
        hits = _kv_active(lines, k, style)
        if hits and hits[-1][1] == v:
            continue
        if hits:
            i = hits[-1][0]
            orig = lines[i]
            lines[i] = _kv_line(k, v, style, orig[len(orig.rstrip("\r\n")):])
            keys[k] = {"orig_line": orig, "orig": hits[-1][1], "set": v}
        else:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
                added_nl = True
            lines.append(_kv_line(k, v, style))
            keys[k] = {"orig_line": None, "orig": None, "set": v}
    return "".join(lines), keys, added_nl


class EsAdapter(Adapter):
    """ArkOS / dArkOS (EmulationStation-fcamod). Two layouts, both unverified on a device:
      * command with %CORE% (real ArkOS es_systems.cfg: -L .../%EMULATOR%/cores/%CORE%_libretro.so): the user
        choice lives in es_settings.cfg (<system>.emulator / <system>.core) and our core must be listed in
        the system's <cores>; we edit exactly those lines.
      * command with a fixed -L path: the -L argument is rewritten.
    Per-game <core> metadata in gamelist.xml is respected (never edited; reported as shadowing).
    The RetroArch playlist default_core_path is updated too (RetroArch menu only)."""
    name = "es_systems"
    notes = "es_settings.cfg + es_systems.cfg core list (or -L rewrite) + playlist default_core_path (unverified)"

    def _cfg(self, ctx):
        for p in ctx.fw["default_assign"].get("es_systems", []):
            if os.path.isfile(ctx.full(p)):
                return ctx.full(p)
        raise _unsupported("es_systems.cfg not found")

    def _settings(self, ctx):
        p = ctx.fw["default_assign"].get("es_settings")
        return ctx.full(p) if p else None

    def check(self, ctx):
        self._cfg(ctx)

    def plan(self, ctx, system, key, spec, rom):
        if system not in SYSTEM_CORE:
            raise CoreError("msg.core_system_mismatch", system)
        cfg = self._cfg(ctx)
        text = _read_text(cfg)
        m = _es_find(text, system)
        if not m:
            raise _unsupported("system %s not in es_systems.cfg" % system)
        blk = m.group(0)
        c = _CMD_RE.search(blk)
        if not c:
            raise _unsupported("no <command> for %s" % system)
        cmd = c.group(2)
        newpath = _core_file_path(ctx, spec)
        changes = []
        if "%CORE%" in cmd:
            setp = self._settings(ctx)
            if not setp:
                raise _unsupported("es_settings.cfg location unknown")
            stext = _read_text(setp) if os.path.isfile(setp) else ""
            ntext, keys, added = _kv_edit(stext, {"%s.emulator" % system: "retroarch",
                                                  "%s.core" % system: spec["short"]}, "xml")
            if keys:
                changes.append({"type": "kv", "style": "xml", "target": setp, "new": _enc(ntext), "keys": keys,
                                "added_nl": added, "created": not os.path.isfile(setp)})
            ins = None
            if spec["short"] not in re.findall(r"<core>\s*([^<]*?)\s*</core>", blk):
                cm = re.search(r"<cores>", blk)
                if not cm:
                    raise _unsupported("no <cores> list for %s in es_systems.cfg" % system)
                ins = "\n        <core>%s</core>" % spec["short"]
                newblk = blk[:cm.end()] + ins + blk[cm.end():]
                changes.append({"type": "es_core", "target": cfg, "system": system, "inserted": ins,
                                "new": _enc(text[:m.start()] + newblk + text[m.end():])})
        else:
            lm = _L_RE.search(cmd)
            if not lm:
                raise _unsupported("command for %s has no -L core argument" % system)
            if re.search(r"[<>&\"']", newpath):
                raise _unsupported("core path has XML/shell special characters")
            tok = lm.group(2)
            q = tok[0] if tok[0] in "\"'" else ('"' if " " in newpath else "")
            newcmd = cmd[:lm.start(2)] + q + newpath + q + cmd[lm.end(2):]
            newblk = blk[:c.start(2)] + newcmd + blk[c.end(2):]
            changes.append({"type": "es", "target": cfg, "new": _enc(text[:m.start()] + newblk + text[m.end():]),
                            "system": system, "orig_command": cmd, "set_command": newcmd})
        pl = PLAYLISTS.get(system)
        pdir = ctx.fw["default_assign"].get("playlist_dir")
        if pl and pdir and os.path.isfile(os.path.join(ctx.full(pdir), pl)):
            ptarget = os.path.join(ctx.full(pdir), pl)
            try:
                data = json.loads(_read_text(ptarget))
            except ValueError:
                data = None
            if isinstance(data, dict):
                data["default_core_path"] = newpath
                data["default_core_name"] = {"gpsp": "PixelTether Link (gpSP)",
                                             "gambatte": "PixelTether Link (Gambatte)"}[key]
                changes.append({"type": "file", "target": ptarget, "new": _enc(json.dumps(data, indent=2) + "\n"),
                                "mode": None})
        return changes

    def _gamelist_shadow(self, ctx, system, spec, rom, sys_path):
        if not rom:
            return []
        cands = []
        if sys_path:
            cands.append(ctx.full(sys_path.rstrip("/") + "/gamelist.xml"))
        cands.append(ctx.full("/home/ark/.emulationstation/gamelists/%s/gamelist.xml" % system))
        out = []
        base = os.path.basename(rom)
        for g in cands:
            if not os.path.isfile(g):
                continue
            for gm in re.finditer(r"<game>.*?</game>", _read_text(g), re.S):
                blk = gm.group(0)
                pm = re.search(r"<path>\s*([^<]*?)\s*</path>", blk)
                cm = re.search(r"<core>\s*([^<]*?)\s*</core>", blk)
                if pm and os.path.basename(pm.group(1)) == base and cm and cm.group(1) != spec["short"]:
                    out.append("%s: <core>%s</core> for %s" % (g, cm.group(1), base))
        return out

    def verify(self, ctx, system, key, spec, rom):
        try:
            text = _read_text(self._cfg(ctx))
        except (OSError, CoreError):
            return {"verified_config": False, "detail": "es_systems.cfg unreadable"}
        m = _es_find(text, system)
        if not m:
            return {"verified_config": False, "detail": "system block missing"}
        blk = m.group(0)
        c = _CMD_RE.search(blk)
        cmd = c.group(2) if c else ""
        ext = re.search(r"<extension>\s*([^<]*?)\s*</extension>", blk)
        exts = [e.lower() for e in (ext.group(1).split() if ext else [])]
        rom_ext = os.path.splitext(rom)[1].lower() if rom else ES_EXT[system]
        accepted = not exts or rom_ext in exts
        pth = re.search(r"<path>\s*([^<]*?)\s*</path>", blk)
        syspath = pth.group(1) if pth else None
        res = {"rom_extension_accepted": accepted, "system_path": syspath, "mode": None}
        if "%CORE%" in cmd:
            sp = self._settings(ctx)
            lines = _read_text(sp).splitlines(True) if sp and os.path.isfile(sp) else []
            emu = _kv_active(lines, "%s.emulator" % system, "xml")
            core = _kv_active(lines, "%s.core" % system, "xml")
            listed = spec["short"] in re.findall(r"<core>\s*([^<]*?)\s*</core>", blk)
            so = os.path.join(os.path.realpath(ctx.full(ctx.cores_dir_lexical())), spec["file"])
            ok = bool(emu) and emu[-1][1] == "retroarch" and bool(core) and core[-1][1] == spec["short"] \
                and listed and os.path.isfile(so) and "%ROM%" in cmd
            res.update({"mode": "es_settings", "effective_core": core[-1][1] if core else None, "listed": listed})
        else:
            lm = _L_RE.search(cmd)
            eff = lm.group(2).strip("\"'") if lm else None
            ok = bool(eff) and os.path.basename(eff) == spec["file"] and "%ROM%" in cmd
            res.update({"mode": "command", "effective_core": eff})
        shadow = self._gamelist_shadow(ctx, system, spec, rom, syspath)
        res["shadowed_by"] = shadow
        res["verified_config"] = bool(ok and accepted and not shadow)
        res["note"] = "per-game gamelist.xml <core> respected, never edited (unverified mechanism)"
        res["_cfg_ok"] = bool(ok and accepted)
        return res


class KvAdapter(Adapter):
    """Batocera family (Knulli, ROCKNIX, UnofficialOS, AmberELEC): <system>.emulator/.core keys."""
    name = "kv"
    notes = "batocera.conf / system.cfg keys <system>.emulator and <system>.core (all unverified for custom cores)"

    def _cfg(self, ctx):
        p = ctx.fw["default_assign"].get("path")
        if not p or not os.path.isfile(ctx.full(p)):
            raise _unsupported("config file missing: %s" % p)
        return ctx.full(p)

    def check(self, ctx):
        self._cfg(ctx)

    def plan(self, ctx, system, key, spec, rom):
        if system not in SYSTEM_CORE:
            raise CoreError("msg.core_system_mismatch", system)
        cfg = self._cfg(ctx)
        ntext, keys, added = _kv_edit(_read_text(cfg), {"%s.emulator" % system: "libretro",
                                                        "%s.core" % system: spec["short"]})
        if not keys:
            return []
        return [{"type": "kv", "style": "kv", "target": cfg, "new": _enc(ntext), "keys": keys, "added_nl": added}]

    def verify(self, ctx, system, key, spec, rom):
        try:
            lines = _read_text(self._cfg(ctx)).splitlines(True)
        except (OSError, CoreError):
            return {"verified_config": False, "detail": "config unreadable"}
        emu = _kv_active(lines, "%s.emulator" % system)
        core = _kv_active(lines, "%s.core" % system)
        ok = bool(emu) and emu[-1][1] == "libretro" and bool(core) and core[-1][1] == spec["short"]
        shadow = []
        if rom:
            rx = re.compile(r'^\s*%s\["%s"\]\.(core|emulator)\s*=' % (re.escape(system), re.escape(os.path.basename(rom))))
            shadow = [ln.strip() for ln in lines if rx.match(ln)]
        return {"verified_config": ok and not shadow, "_cfg_ok": ok, "effective_core": core[-1][1] if core else None,
                "shadowed_by": shadow, "note": "per-game overrides are respected and never modified"}


ADAPTERS = {"muos": MuosAdapter(), "es_systems": EsAdapter(), "kv": KvAdapter()}


def adapter_for(ctx):
    a = ADAPTERS.get(ctx.fw.get("default_assign", {}).get("adapter"))
    if a is None:
        raise _unsupported("no known default-core mechanism for firmware %s" % ctx.fw["id"])
    return a


def default_support(ctx):
    try:
        a = adapter_for(ctx)
        a.check(ctx)
        return {"supported": True, "adapter": a.name, "verified_source": a.verified_source, "notes": a.notes,
                "reason": None}
    except CoreError as e:
        return {"supported": False, "adapter": None, "verified_source": False, "reason": e.detail or e.key}


# --------------------------------------------------------- applying changes
def _target_ok(ctx, target):
    """Containment, read-only and partition checks for one config file. May raise NeedsAuth."""
    real_dir = os.path.realpath(os.path.dirname(target))
    if not _within(real_dir, os.path.realpath(ctx.root)) or os.path.islink(target):
        raise CoreError("msg.core_dir_escape", target)
    d = describe(target, ctx.mounts())
    if d["ro"] or (os.path.isdir(real_dir) and not os.access(real_dir, os.W_OK)):
        raise _unsupported("config is on a read-only mount or not writable: %s" % target)
    ref = describe(ctx.app_dir, ctx.mounts())
    same = d["st_dev"] == ref["st_dev"] and d["source"] == ref["source"]
    if not same and os.path.realpath(target) not in ctx.authorized and target not in ctx.authorized:
        raise NeedsAuth(os.path.realpath(target))


def _backup(ctx, txn, target, bid):
    existed = os.path.lexists(target)
    bpath = None
    meta = {"existed": existed, "backup": None, "mode": None}
    if existed:
        os.makedirs(ctx.backups, exist_ok=True)
        bpath = os.path.join(ctx.backups, bid + ".bak")
        shutil.copy2(target, bpath)
        _fsync_file(bpath)
        meta.update({"backup": bpath, "orig_sha256": _sha256(target), "mode": os.stat(target).st_mode & 0o777})
    txn.undo({"op": "restore", "target": target, "backup": bpath, "mode": meta["mode"]})
    return meta


def _apply_change(ctx, txn, ch, system, idx):
    target = ch["target"]
    _target_ok(ctx, target)
    bid = "%s-%d-%d" % (re.sub(r"[^A-Za-z0-9_.-]", "_", system), idx, int(time.time() * 1000))
    meta = _backup(ctx, txn, target, bid)
    mode = ch.get("mode") if ch.get("mode") is not None else meta["mode"]
    os.makedirs(os.path.dirname(target), exist_ok=True)
    _atomic_write(target, ch["new"], mode)
    rec = {"type": ch["type"], "target": os.path.relpath(target, ctx.root), "existed": meta["existed"],
           "backup": os.path.basename(meta["backup"]) if meta["backup"] else None,
           "orig_sha256": meta.get("orig_sha256"), "mode": meta["mode"], "sha_after": _sha_bytes(ch["new"])}
    for k in ("keys", "added_nl", "system", "orig_command", "set_command", "style", "inserted", "created"):
        if k in ch:
            rec[k] = ch[k]
    return rec


def _restore_change(ctx, rec, force=False):
    """Undo one recorded change; refuses (msg.default_modified) if the user changed it since."""
    target = os.path.join(ctx.root, rec["target"])
    t = rec["type"]
    if t == "file":
        if os.path.exists(target) and _sha256(target) != rec["sha_after"] and not force:
            raise CoreError("msg.default_modified", rec["target"])
        if rec["existed"]:
            bak = os.path.join(ctx.backups, rec["backup"] or "")
            if not os.path.isfile(bak) or _sha256(bak) != rec["orig_sha256"]:
                raise CoreError("msg.backup_missing")
            with open(bak, "rb") as f:
                _atomic_write(target, f.read(), rec.get("mode"))
        elif os.path.exists(target):
            os.unlink(target)
    elif t == "es":
        if not os.path.exists(target):
            return
        text = _read_text(target)
        m = _es_find(text, rec["system"])
        c = _CMD_RE.search(m.group(0)) if m else None
        if not c or c.group(2) != rec["set_command"]:
            if force:
                return
            raise CoreError("msg.default_modified", rec["target"])
        blk = m.group(0)
        newblk = blk[:c.start(2)] + rec["orig_command"] + blk[c.end(2):]
        _atomic_write(target, _enc(text[:m.start()] + newblk + text[m.end():]), rec.get("mode"))
    elif t == "es_core":
        if not os.path.exists(target):
            return
        text = _read_text(target)
        m = _es_find(text, rec["system"])
        if m and rec["inserted"] in m.group(0):
            blk = m.group(0).replace(rec["inserted"], "", 1)
            _atomic_write(target, _enc(text[:m.start()] + blk + text[m.end():]), rec.get("mode"))
    elif t == "kv":
        if not os.path.exists(target):
            return
        style = rec.get("style", "kv")
        lines = _read_text(target).splitlines(True)
        todo = []
        for k, v in rec["keys"].items():
            hits = _kv_active(lines, k, style)
            if not hits or hits[-1][1] != v["set"]:
                if force:
                    continue
                raise CoreError("msg.default_modified", "%s: %s" % (rec["target"], k))
            todo.append((hits[-1][0], v))
        for i, v in sorted(todo, key=lambda x: -x[0]):
            if v["orig_line"] is None:
                del lines[i]
            else:
                lines[i] = v["orig_line"]
        if rec.get("added_nl") and lines and lines[-1].endswith("\n"):
            lines[-1] = lines[-1][:-1]
        if rec.get("created") and not "".join(lines).strip():
            os.unlink(target)
        else:
            _atomic_write(target, _enc("".join(lines)), rec.get("mode"))


def _synthetic_rom(ctx, system):
    base = "/roms/" + system
    if ctx.fw["default_assign"].get("adapter") == "es_systems":
        try:
            m = _es_find(_read_text(ADAPTERS["es_systems"]._cfg(ctx)), system)
            pth = re.search(r"<path>\s*([^<]*?)\s*</path>", m.group(0)) if m else None
            base = pth.group(1).rstrip("/") if pth else base
        except (OSError, CoreError):
            pass
    return "%s/pixeltether_test%s" % (base, ES_EXT.get(system, ".gba"))


def cmd_set_default(ctx, system=None, name=None):
    recover(ctx)
    ad = adapter_for(ctx)
    ad.check(ctx)
    man = ctx.manifest()
    if system is None:
        jobs = [(s, SYSTEM_CORE[s]) for s in ("gb", "gbc", "gba")]
    else:
        if name is None:
            raise CoreError("msg.bad_args", "set-default [<system> <core>]")
        jobs = [(system.lower() if system.lower() in SYSTEM_CORE else system, _spec(name)[0])]
    unresolved, plans = [], []
    for sysid, key in jobs:
        spec = CORES[key]
        if not any(e["core"] == key and e["kind"] == "core" for e in man["entries"]):
            raise CoreError("msg.core_not_installed", key)
        if sysid in SYSTEM_CORE and sysid not in spec["systems"]:
            raise CoreError("msg.core_system_mismatch", sysid)
        targets = ad.systems_for(ctx, sysid) if system is None else [sysid]
        if not targets:
            unresolved.append({"system": sysid, "reason": "no ROM folder found"})
        for tname in targets:
            if tname in man["defaults"]:
                raise CoreError("msg.default_already_set", tname)
            canon = sysid if sysid in SYSTEM_CORE else tname
            rom = ctx.rom if system is not None else None
            plans.append((tname, canon, key, spec, rom, ad.plan(ctx, tname if ad.name == "muos" else canon,
                                                                 key, spec, rom)))
    for p in plans:                      # authorization / read-only pass before anything is written
        for ch in p[5]:
            _target_ok(ctx, ch["target"])
    probed = {}                          # the load probe must pass before any default is set
    cores_real = os.path.realpath(ctx.full(ctx.cores_dir_lexical()))
    for key in sorted({p[2] for p in plans}):
        probed[key] = run_probe(ctx, os.path.join(cores_real, CORES[key]["file"]), key)
    txn = Txn(ctx)
    results = []
    try:
        for tname, canon, key, spec, rom, changes in plans:
            changes = ad.plan(ctx, tname if ad.name == "muos" else canon, key, spec, rom)   # re-plan: file changed
            recs = [_apply_change(ctx, txn, ch, tname, i) for i, ch in enumerate(changes)]
            ver = ad.verify(ctx, tname if ad.name == "muos" else canon, key, spec, rom or _synthetic_rom(ctx, canon))
            if not ver.get("verified_config", False) and not ver.get("shadowed_by") or not ver.get("_cfg_ok", True):
                raise _unsupported("verification failed after write: %s" % json.dumps(ver, default=str))
            man["defaults"][tname] = {"core": key, "adapter": ad.name, "canonical": canon, "changes": recs,
                                      "created": int(time.time()), "order": time.time_ns()}
            results.append({"system": tname, "canonical": canon, "default": key, "adapter": ad.name,
                            "backup": next((r["backup"] for r in recs if r["backup"]), None),
                            "changes": [r["target"] for r in recs], "verified_config": bool(ver.get("verified_config")),
                            "verification": ver, "launch_verified": False, "launch_note": LAUNCH_NOTE})
        man["configs"] = []
        for s, d in sorted(man["defaults"].items()):
            for c in d["changes"]:
                orig = {k: v["orig"] for k, v in c["keys"].items()} if "keys" in c else (
                    {"command": c["orig_command"]} if "orig_command" in c else None)
                man["configs"].append({"system": s, "adapter": d["adapter"], "target": c["target"], "type": c["type"],
                                       "backup": c["backup"], "original_sha256": c.get("orig_sha256"),
                                       "original_values": orig})
        man["history"].append({"at": int(time.time()), "action": "set-default",
                               "systems": [r["system"] for r in results]})
        _save_json(ctx.manifest_path, man)
        txn.commit()
    except BaseException:
        txn.rollback()
        raise
    out = {"defaults": results, "unresolved": unresolved, "probe": probed, "warnings": [],
           "default_supported": True,
           "verified_config": all(x["verified_config"] for x in results) if results else False,
           "launch_verified": False, "launch_note": LAUNCH_NOTE}
    if len(results) == 1:
        out.update({"system": results[0]["system"], "default": results[0]["default"],
                    "backup": results[0]["backup"], "adapter": ad.name,
                    "verified_config": results[0]["verified_config"]})
    return out


def _snap(ctx, target, tag):
    os.makedirs(ctx.backups, exist_ok=True)
    p = os.path.join(ctx.backups, ".undo-%s-%d.bak" % (re.sub(r"[^A-Za-z0-9_.-]", "_", tag), time.time_ns()))
    shutil.copy2(target, p)
    return p


def cmd_restore(ctx, system=None):
    recover(ctx)
    man = ctx.manifest()
    names = sorted(man["defaults"], key=lambda n: -man["defaults"][n].get("order", 0))   # newest first
    if system is not None:
        names = [s for s in names if s in (system, system.lower())
                 or man["defaults"][s].get("canonical") == system.lower()]
        if not names:
            raise CoreError("msg.default_not_set", system)
    restored = []
    txn = Txn(ctx)
    try:
        for s in names:
            for rec in reversed(man["defaults"][s]["changes"]):
                target = os.path.join(ctx.root, rec["target"])
                snap = _snap(ctx, target, s) if os.path.exists(target) else None
                if snap:
                    txn.cleanup(snap)
                txn.undo({"op": "restore", "target": target, "backup": snap, "mode": rec.get("mode")})
                _restore_change(ctx, rec, ctx.force)
            restored.append(s)
            del man["defaults"][s]
        man["configs"] = [c for c in man["configs"] if c["system"] not in restored]
        man["history"].append({"at": int(time.time()), "action": "restore", "systems": restored})
        _save_json(ctx.manifest_path, man)
        txn.commit()
    except BaseException:
        txn.rollback()
        raise
    return {"restored": restored, "system": restored[0] if len(restored) == 1 else None, "warnings": [],
            "unchanged": [s for s in sorted(ctx.manifest()["defaults"]) if s not in restored]}


# ---------------------------------------------------------------------- info
def cmd_info(ctx):
    man = ctx.manifest()
    ra = ctx.ra
    warnings = list(ra.get("warnings", []))
    try:
        t = _resolve_targets(ctx)
        part = {"ok": True, "reason": None, "parts": _public_parts(t["parts"])}
        warnings += t["warnings"]
    except CoreError as e:
        part = {"ok": False, "reason": e.detail or e.key, "error": e.key}
    src = ctx.src_dir()
    defaults = man["defaults"]
    out = []
    for name, spec in sorted(CORES.items()):
        entries = [e for e in man["entries"] if e["core"] == name]
        mod = [e["path"] for e in entries
               if os.path.isfile(ctx.full(e["path"])) and _sha256(ctx.full(e["path"])) != e["sha256"]]
        out.append({"name": name, "file": spec["file"], "systems": spec["systems"],
                    "available": os.path.isfile(os.path.join(src, spec["file"])), "installed": bool(entries),
                    "version": next((e.get("version") for e in entries if e["kind"] == "core"), None),
                    "modified": mod,
                    "defaults": [s for s, d in sorted(defaults.items()) if d.get("core") == name]})
    pause = firmware.retroarch_menu_pause(ctx.root)
    if pause["value"] is False:
        warnings.append("msg.menu_pause_off")
    elf = ra.get("elf") or {}
    return {"firmware": ctx.fw["id"], "version": ctx.fw["version"], "arch": ctx.arch, "variant": ctx.variant,
            "retroarch": {"found": ra.get("found"), "exe": ra.get("exe"), "source": ra.get("source"),
                          "elf": {k: elf.get(k) for k in ("bits", "machine", "endian", "interp", "arch")}
                          if elf else None,
                          "glibc": ra.get("glibc"), "libc": ra.get("libc"), "cfg": ra.get("cfg"),
                          "libretro_directory": ra.get("libretro_directory"),
                          "libretro_info_path": ra.get("libretro_info_path"),
                          "candidates": ra.get("candidates")},
            "cores_dir": ctx.cores_dir_lexical(), "core_info_dir": ctx.info_dir_lexical(),
            "partition": part,
            "package": {"src_dir": src, "probe": os.path.isfile(ctx.probe_path()), "version": PACKAGE_VERSION},
            "cores": out, "defaults": {s: {"core": d["core"], "adapter": d["adapter"]} for s, d in defaults.items()},
            "default_support": default_support(ctx), "default_supported": default_support(ctx)["supported"],
            "per_core": {k: {"arch": ctx.arch_for(k), "variant": ctx.variant_for(k),
                             "retroarch": ctx.ra_for(k).get("exe")} for k in sorted(CORES)},
            "menu_pause_libretro": pause, "warnings": warnings,
            "unverified": list(ra.get("unverified", [])) + ([] if ctx.fw["id"] == "muos" else
                                                            ["firmware paths and default-core mechanism"])}


# ===================================================================== replace stock cores
# "Replace system cores" (user decision 2026-12-03): overrides the same-partition rule for THIS mode only.
# Every stock gpSP/Gambatte core found on any mounted partition is replaced by our build (same name, same
# path, same mode/owner) after validation; originals are kept in conf/core-backups/<sha256>.so and
# recorded in conf/core-replace.json so they can always be restored. Never remounts, never touches
# ROMs/BIOS/saves, never touches our own package. Tested on fake trees only.
import fnmatch

SCAN_BUDGET_S = 20.0
SCAN_PATTERNS = {"gpsp": "gpsp*.so", "gambatte": "gambatte*.so"}      # matched on lower-cased basename
OUR_PREFIXES = ("gpsp_pixeltether", "gambatte_pixeltether")
LIBNAME = {"gpsp": "gpsp", "gambatte": "gambatte"}                 # substring of probe library_name, lowercase
PSEUDO_FS = frozenset(("proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "ramfs", "cgroup", "cgroup2", "debugfs",
                       "tracefs", "securityfs", "configfs", "fusectl", "mqueue", "pstore", "bpf", "autofs",
                       "binfmt_misc", "hugetlbfs", "rpc_pipefs", "nsfs"))
SKIP_DIRS = frozenset(("roms", "bios", "saves", "states", "savestates", "screenshots", "music", "videos",
                       "media", "movies", "pictures", "thumbnails"))
MAX_NON_SO = 500
KNOWN_CORE_DIRS = ("/usr/lib/libretro", "/usr/lib32/libretro", "/usr/lib64/libretro", "/usr/lib/aarch64-linux-gnu/libretro",
                   "/usr/lib/arm-linux-gnueabihf/libretro", "/opt/retroarch/cores", "/opt/retroarch/cores32",
                   "/opt/retroarch32/cores", "/opt/muos/share/core", "/mnt/mmc/MUOS/core", "/storage/.config/retroarch/cores",
                   "/home/ark/.config/retroarch/cores", "/home/ark/.config/retroarch32/cores", "/userdata/cores",
                   "/usr/share/retroarch/cores", "/opt/amberelec/cores", "/opt/unofficialos/cores")


def _clock():
    return time.monotonic()


def _can_write(path):
    return os.access(path, os.W_OK)


def _priv_argv(args):
    """argv that runs `cores.py <args>` privileged through the network broker's closed elevation path
    (root / PT_ESUDO), or None. broker.py owns privilege selection; nothing else runs privileged."""
    try:
        import broker
        return broker.elevate_argv(os.path.abspath(__file__), args)
    except Exception:
        return None


def _rconf(ctx):
    return os.path.dirname(ctx.conf)


def _rpaths(rc):
    return os.path.join(rc, "core-replace.json"), os.path.join(rc, "core-backups")


def _name_core(name):
    n = name.lower()
    for key, pat in sorted(SCAN_PATTERNS.items()):
        if fnmatch.fnmatchcase(n, pat):
            return key
    return None


def _shipped(app_dir):
    """{sha256: path} of every core we ship in the package (cores/**/*.so)."""
    out = {}
    for base, _, files in os.walk(os.path.join(app_dir, "cores")):
        for fn in files:
            if fn.endswith(".so"):
                p = os.path.join(base, fn)
                try:
                    out[_sha256(p)] = p
                except OSError:
                    pass
    return out


def _pkg_core(ctx, key, arch):
    """Package binary of core ``key`` for ELF arch ``arch`` (variant of the system's RetroArch first)."""
    fn = CORES[key]["file"]
    env = os.environ.get("PIXELTETHER_CORES_SRC")
    if env:
        p = os.path.join(env, fn)
        return p if os.path.isfile(p) else None
    base = os.path.join(ctx.app_dir, "cores", arch)
    if not os.path.isdir(base):
        return None
    subs = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))
    for d in ([ctx.variant] if ctx.variant in subs else []) + subs + [""]:
        p = os.path.join(base, d, fn)
        if os.path.isfile(p):
            return p
    return None


def _probe_json(pp, so):
    if not os.path.isfile(pp):
        return None, "probe missing"
    try:
        r = _run_probe(pp, so)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, "probe did not run: %s" % e
    for line in reversed((r.stdout or "").strip().splitlines()):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and r.returncode == 0 and obj.get("ok") and obj.get("api_version") == 1:
            return obj, None
        return None, (obj.get("error") if isinstance(obj, dict) else None) or "probe rc=%s" % r.returncode
    return None, "probe rc=%s" % r.returncode


def _probe_path_arch(ctx, arch):
    return os.environ.get("PIXELTETHER_PROBE") or os.path.join(ctx.app_dir, "bin", arch or "unknown", "pt_probe")


def _scan_dirs(ctx, mounts):
    """Phase 1/2 directories: libretro_directory of every retroarch.cfg, then known firmware core dirs."""
    out = []

    def add(lex):
        if lex:
            p = os.path.realpath(ctx.full(lex))
            if os.path.isdir(p) and p not in out:
                out.append(p)
    for ra in [ctx.ra] + [ctx.ra_for(k) for k in sorted(CORES)]:
        add(ra.get("libretro_directory"))
        for c in ra.get("candidates", []):
            add(c.get("libretro_directory"))
    add(ctx.fw.get("cores_dir"))
    for d in KNOWN_CORE_DIRS:
        add(d)
    return out


def _lower_dirs(mounts):
    out = []
    for m in mounts:
        if m["fstype"] == "overlay":
            for o in m["super_opts"]:
                if o.startswith("lowerdir="):
                    out += [os.path.realpath(x) for x in o[len("lowerdir="):].split(":") if x]
    return out


def _write_progress(ctx, **kw):
    try:
        _save_json(os.path.join(ctx.conf, "scan-progress.json"), kw)
    except OSError:
        pass


def _eval_hit(ctx, real, key, mounts, shipped, app_real, app_dev):
    item = {"path": real, "name": os.path.basename(real), "core": key, "arch": None, "writable": False,
            "reason": None, "sha256": None, "is_ours": False, "outside_app_partition": False,
            "needs_priv": False, "mountpoint": None}
    try:
        st = os.stat(real)
        item["sha256"] = _sha256(real)
        item["size"] = st.st_size
    except OSError as e:
        item["reason"] = "no_permission"
        item["detail"] = str(e)
        return item
    low = item["name"].lower()
    if (low.startswith(OUR_PREFIXES) or _within(real, app_real) or item["sha256"] in shipped):
        item["is_ours"], item["reason"] = True, "ours"
        return item
    d = describe(real, mounts) if mounts else None
    item["mountpoint"] = d["mountpoint"] if d else None
    item["outside_app_partition"] = _st_dev(real) != app_dev
    nk = "not_a_%s_core" % key
    elf = retroarch.read_elf(real)
    if not elf or not elf.get("arch"):
        item["reason"] = nk
        item["detail"] = "not a usable ELF"
        return item
    item["arch"] = elf["arch"]
    obj, err = _probe_json(_probe_path_arch(ctx, elf["arch"]), real)
    if obj is None:
        item["reason"] = "no_probe" if err == "probe missing" else "load_failed"
        item["detail"] = err
        return item
    if LIBNAME[key] not in str(obj.get("library_name") or "").lower():
        item["reason"] = nk
        item["detail"] = "library_name=%s" % obj.get("library_name")
        return item
    if not _pkg_core(ctx, key, elf["arch"]):
        item["reason"] = "no_package_binary"
        return item
    if d is None:
        item["reason"] = "mountinfo_unavailable"
        return item
    if d["ro"] or d["fstype"] in RO_FSTYPES:
        item["reason"] = "read_only"
        return item
    if os.lstat(real).st_nlink > 1:
        item["reason"] = "hardlinked"
        return item
    if _can_write(real) and _can_write(os.path.dirname(real)):
        item["writable"] = True
    elif _priv_argv(["_probe"]) is not None:
        item["writable"], item["needs_priv"] = True, True
    else:
        item["reason"] = "no_permission"
    return item


def cmd_scan(ctx, budget=None):
    """Find stock gpSP/Gambatte cores on every mounted partition. Pure read-only."""
    budget = float(os.environ.get("PIXELTETHER_SCAN_BUDGET") or SCAN_BUDGET_S) if budget is None else budget
    t0 = _clock()
    mounts = ctx.mounts()
    app_real = os.path.realpath(ctx.app_dir)
    app_dev = _st_dev(app_real)
    shipped = _shipped(ctx.app_dir)
    for e in _rload(_rconf(ctx))["entries"]:             # never treat a file we installed as an original
        shipped.setdefault(e.get("our_sha256"), e.get("ours_src"))
    seen, hits, truncated, ndirs = set(), [], False, 0
    state = {"last": t0}

    def over():
        return _clock() - t0 > budget

    def consider(path):
        key = _name_core(os.path.basename(path))
        if not key or not os.path.isfile(path):
            return
        real = os.path.realpath(path)
        try:
            ident = (_st_dev(real), os.stat(real).st_ino)
        except OSError:
            return
        if ident in seen:
            return
        seen.add(ident)
        hits.append((real, key))

    def progress(where):
        now = _clock()
        if now - state["last"] >= 0.5:
            state["last"] = now
            _write_progress(ctx, phase="walk", dirs=ndirs, found=len(hits), at=where, elapsed_s=round(now - t0, 1))

    # phases 1+2: configured and known core directories (flat listing)
    for d in _scan_dirs(ctx, mounts):
        if over():
            truncated = True
            break
        try:
            for fn in sorted(os.listdir(d)):
                consider(os.path.join(d, fn))
        except OSError:
            continue
    # phase 3: bounded walk per mount, never leaving the filesystem
    lowers = _lower_dirs(mounts)
    real_root = os.path.realpath(ctx.root)
    starts = [real_root]
    for m in mounts:
        mp = os.path.realpath(m["mountpoint"])
        if m["fstype"] not in PSEUDO_FS and _within(mp, real_root) and mp not in starts and os.path.isdir(mp):
            starts.append(mp)
    for start in starts:
        if truncated or over():
            truncated = True
            break
        sdev = _st_dev(start)
        for base, dirs, files in os.walk(start, topdown=True, followlinks=False):
            if over():
                truncated = True
                break
            ndirs += 1
            progress(base)
            nso = [f for f in files if not f.lower().endswith(".so")]
            if len(nso) > MAX_NON_SO:
                dirs[:] = []
                continue
            keep = []
            for dn in dirs:
                p = os.path.join(base, dn)
                if dn.lower() in SKIP_DIRS or os.path.islink(p):
                    continue
                rp = os.path.realpath(p)
                if _within(rp, app_real) or any(_within(rp, lw) for lw in lowers):
                    continue
                try:
                    if _st_dev(p) != sdev:
                        continue
                except OSError:
                    continue
                keep.append(dn)
            dirs[:] = keep
            for fn in files:
                if fn.lower().endswith(".so"):
                    consider(os.path.join(base, fn))
    found = [_eval_hit(ctx, real, key, mounts, shipped, app_real, app_dev) for real, key in hits]
    found.sort(key=lambda f: f["path"])
    el = round(_clock() - t0, 2)
    _write_progress(ctx, phase="done", dirs=ndirs, found=len(found), elapsed_s=el)
    return {"found": found, "elapsed_s": el, "truncated": truncated, "dirs_scanned": ndirs,
            "app_partition": mountpoint_of(app_real, mounts)}


def mountpoint_of(path, mounts):
    m = locate(os.path.realpath(path), mounts)
    return m["mountpoint"] if m else None


# ------------------------------------------------------------ replace manifest
def _rload(rc):
    m = _load(_rpaths(rc)[0], None) or {}
    m.setdefault("schema", 1)
    m.setdefault("entries", [])
    return m


def _rsave(rc, m):
    _save_json(_rpaths(rc)[0], m)


def _hex64(s):
    return isinstance(s, str) and re.fullmatch(r"[0-9a-f]{64}", s) is not None


def _check_entry(rc, e):
    """Closed-operation validation: privileged code only ever acts on what passes this."""
    app = os.path.dirname(rc)
    rp = e.get("realpath")
    if not (isinstance(rp, str) and os.path.isabs(rp) and _name_core(os.path.basename(rp)) is not None
            and _hex64(e.get("sha256")) and _hex64(e.get("our_sha256"))):
        raise CoreError("msg.replace_failed", "invalid manifest entry")
    if e.get("ours_src") and not _within(os.path.realpath(e["ours_src"]), os.path.realpath(os.path.join(app, "cores"))):
        raise CoreError("msg.replace_failed", "source outside package")


def _install_file(src, dst, mode, uid, gid, mtime=None):
    """tmp in the same dir + fsync + rename; keeps mode/owner. Never leaves a partial file at ``dst``."""
    d = os.path.dirname(dst)
    tmp = os.path.join(d, ".%s.pt%d" % (os.path.basename(dst), os.getpid()))
    try:
        _copy_file(src, tmp)
        os.chmod(tmp, mode)
        try:
            os.chown(tmp, uid, gid)
        except PermissionError:
            if os.stat(tmp).st_uid != uid or os.stat(tmp).st_gid != gid:
                raise
        if mtime is not None:
            os.utime(tmp, (mtime, mtime))
        _fsync_file(tmp)
        os.rename(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _cur_sha(path):
    try:
        return _sha256(path)
    except OSError:
        return None


def _do_replace(rc, e):
    _check_entry(rc, e)
    if _cur_sha(e["realpath"]) != e["sha256"]:
        raise CoreError("msg.replace_failed", "file changed during the run: %s" % e["realpath"])
    if _cur_sha(e["ours_src"]) != e["our_sha256"]:
        raise CoreError("msg.core_hash_mismatch", e["ours_src"])
    _install_file(e["ours_src"], e["realpath"], e["mode"], e["uid"], e["gid"])
    if _cur_sha(e["realpath"]) != e["our_sha256"]:
        raise CoreError("msg.core_hash_mismatch", e["realpath"])
    return "replaced"


def _do_restore(rc, e, force=False):
    _check_entry(rc, e)
    cur = _cur_sha(e["realpath"])
    if cur == e["sha256"]:
        return "unchanged"
    if cur != e["our_sha256"] and not force:
        return "replaced_by_other"
    bk = os.path.join(_rpaths(rc)[1], e["sha256"] + ".so")
    if _cur_sha(bk) != e["sha256"]:
        raise CoreError("msg.backup_missing", bk)
    _install_file(bk, e["realpath"], e["mode"], e["uid"], e["gid"], e.get("mtime"))
    if _cur_sha(e["realpath"]) != e["sha256"]:
        raise CoreError("msg.restore_originals_failed", "verify failed: %s" % e["realpath"])
    return "restored"


def _via(ctx, rc, op, e, force=False):
    """Run replace/restore of one recorded entry directly, or through the privileged closed op."""
    fn = (lambda: _do_replace(rc, e)) if op == "replace" else (lambda: _do_restore(rc, e, force))
    if _can_write(e["realpath"]) and _can_write(os.path.dirname(e["realpath"])):
        return fn()
    argv = _priv_argv(["_priv", op, e["eid"]] + (["--force"] if force else []))
    if argv is None:
        raise CoreError("msg.no_root", e["realpath"])
    try:
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, universal_newlines=True)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise CoreError("msg.replace_failed", "privileged step did not run: %s" % ex)
    try:
        obj = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        obj = {}
    if r.returncode != 0 or not obj.get("ok"):
        raise CoreError(obj.get("error") or "msg.replace_failed", obj.get("detail"))
    return obj["result"]


def _priv_main(argv, out):
    """`cores.py _priv replace|restore <eid> [--force]`: the ONLY privileged entry. Acts on a manifest entry
    only: no paths, commands or content come from the command line."""
    try:
        if len(argv) < 2 or argv[0] not in ("replace", "restore") or not re.fullmatch(r"[0-9a-f]{12}", argv[1]):
            raise CoreError("msg.bad_args", "_priv")
        rc = os.path.dirname(_conf_dir(_app_dir()))
        e = next((x for x in _rload(rc)["entries"] if x.get("eid") == argv[1]), None)
        if e is None:
            raise CoreError("msg.replace_failed", "unknown entry")
        res = _do_replace(rc, e) if argv[0] == "replace" else _do_restore(rc, e, "--force" in argv)
        out.write(json.dumps({"ok": True, "result": res}) + "\n")
        return 0
    except CoreError as ex:
        out.write(json.dumps({"ok": False, "error": ex.key, "detail": ex.detail}) + "\n")
    except OSError as ex:
        out.write(json.dumps({"ok": False, "error": "msg.replace_failed", "detail": str(ex)}) + "\n")
    return 1


def _drop_backup_if_unused(rc, m, sha):
    if any(x.get("sha256") == sha for x in m["entries"]):
        return
    try:
        os.unlink(os.path.join(_rpaths(rc)[1], sha + ".so"))
    except OSError:
        pass


def _recover_replace(ctx, rc):
    """A crash between 'entry written' and 'verified' leaves state=pending: settle it from the file's sha."""
    m = _rload(rc)
    changed = False
    for e in list(m["entries"]):
        if e.get("state") != "pending":
            continue
        cur = _cur_sha(e["realpath"])
        if cur == e["our_sha256"]:
            e["state"] = "replaced"
        else:
            if cur != e["sha256"]:
                ctx.log("pending replace of %s found a third-party file (sha %s)" % (e["realpath"], cur))
            m["entries"].remove(e)
            _drop_backup_if_unused(rc, m, e["sha256"])
        changed = True
    if changed:
        _rsave(rc, m)


def _backup_original(rc, src, sha):
    bdir = _rpaths(rc)[1]
    os.makedirs(bdir, exist_ok=True)
    dst = os.path.join(bdir, sha + ".so")
    if os.path.exists(dst):                       # never overwrite an existing backup (same sha = same bytes)
        if _cur_sha(dst) != sha:
            raise CoreError("msg.replace_failed", "existing backup does not match its name: %s" % dst)
        return False
    tmp = dst + ".tmp%d" % os.getpid()
    try:
        if os.path.exists(tmp):
            os.unlink(tmp)
        _copy_file(src, tmp)
        os.chmod(tmp, 0o600)
        _fsync_file(tmp)
        if _cur_sha(tmp) != sha:
            raise CoreError("msg.replace_failed", "backup verify failed: %s" % src)
        os.rename(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def _eid(real, sha):
    return hashlib.sha1(("%s\0%s" % (real, sha)).encode()).hexdigest()[:12]


def cmd_replace(ctx, core=None):
    """Replace every validated stock gpSP/Gambatte core by ours. Idempotent; all-or-nothing per run."""
    if core is not None and core not in CORES:
        raise CoreError("msg.core_unknown", core)
    rc = _rconf(ctx)
    _recover_replace(ctx, rc)
    scan = cmd_scan(ctx)
    found = [f for f in scan["found"] if core is None or f["core"] == core]
    targets = [f for f in found if f["reason"] is None and f["writable"] and not f["is_ours"]]
    skipped = [{"path": f["path"], "core": f["core"], "reason": f["reason"]} for f in found
               if f["reason"] not in (None, "ours")]
    already = [f["path"] for f in found if f["is_ours"] and f["reason"] == "ours" and _is_ours_installed(rc, f)]
    if already and not targets:
        raise CoreError("msg.cores_already_installed", ", ".join(already))
    for f in targets:
        if f["outside_app_partition"] and f["path"] not in ctx.authorized:
            raise NeedsAuth(f["path"])
    res = {"replaced": [], "skipped": skipped, "already_ours": already, "unchanged": already, "truncated": scan["truncated"],
           "elapsed_s": scan["elapsed_s"], "warnings": [], "fallback": []}
    if not targets:
        res["fallback"] = sorted({f["core"] for f in found if f["reason"] not in (None, "ours")}) if found else []
        return res
    # ours: packaged binary per (core, arch), load-probed once before anything is touched
    ours = {}
    for f in targets:
        k = (f["core"], f["arch"])
        if k not in ours:
            src = _pkg_core(ctx, f["core"], f["arch"])
            obj, err = _probe_json(_probe_path_arch(ctx, f["arch"]), src)
            if obj is None:
                raise CoreError("msg.core_load_failed", "package %s: %s" % (src, err))
            ours[k] = (src, _sha256(src))
    new_backup = sum(f["size"] for f in targets
                     if _cur_sha(os.path.join(_rpaths(rc)[1], f["sha256"] + ".so")) != f["sha256"])
    os.makedirs(rc, exist_ok=True)
    if _free_bytes(rc) < new_backup + (1 << 20):
        raise CoreError("msg.no_space", rc)
    for f in targets:
        if _free_bytes(os.path.dirname(f["path"])) < os.path.getsize(ours[(f["core"], f["arch"])][0]) + (1 << 20):
            raise CoreError("msg.no_space", f["path"])
    m = _rload(rc)
    done, created = [], []
    try:
        for f in targets:
            src, osha = ours[(f["core"], f["arch"])]
            st = os.stat(f["path"])
            e = {"eid": _eid(f["path"], f["sha256"]), "path": f["path"], "realpath": f["path"],
                 "basename": os.path.basename(f["path"]), "st_dev": st.st_dev, "sha256": f["sha256"],
                 "size": st.st_size, "mode": st.st_mode & 0o7777, "uid": st.st_uid, "gid": st.st_gid,
                 "mtime": st.st_mtime, "firmware": ctx.fw["id"], "arch": f["arch"], "core": f["core"],
                 "our_sha256": osha, "ours_src": src, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "state": "pending"}
            if _backup_original(rc, f["path"], f["sha256"]):
                created.append(f["sha256"])
            m["entries"] = [x for x in m["entries"] if x["eid"] != e["eid"]] + [e]
            _rsave(rc, m)
            done.append(e)
            _via(ctx, rc, "replace", e)
            e["state"] = "replaced"
            _rsave(rc, m)
            ctx.log("replaced %s (%s, %s) original sha %s" % (f["path"], f["core"], f["arch"], f["sha256"]))
        # firmware update replaced our file: the older original (and its backup) is kept, marked superseded
        for old in m["entries"]:
            if old not in done and any(old["realpath"] == d["realpath"] for d in done):
                old["superseded"] = True
        _rsave(rc, m)
    except Exception as ex:
        failed = []
        for e in reversed(done):
            try:
                _via(ctx, rc, "restore", e, True)
            except Exception as rex:                                  # keep going: restore as much as possible
                failed.append("%s: %s" % (e["realpath"], getattr(rex, "key", rex)))
                continue
            m["entries"] = [x for x in m["entries"] if x["eid"] != e["eid"]]
        for sha in created:
            _drop_backup_if_unused(rc, m, sha)
        try:
            _rsave(rc, m)
        except OSError:
            pass
        ctx.log("replace failed (%s); rollback %s" % (ex, "incomplete: " + "; ".join(failed) if failed else "complete"))
        detail = "%s%s" % (getattr(ex, "detail", None) or getattr(ex, "key", None) or ex,
                           " | rollback incomplete: " + "; ".join(failed) if failed else "")
        key = ex.key if isinstance(ex, CoreError) and ex.key != "msg.core_load_failed" else "msg.replace_failed"
        raise CoreError(key, detail)
    res["replaced"] = [{"path": e["realpath"], "core": e["core"], "arch": e["arch"], "original_sha256": e["sha256"],
                        "sha256": e["our_sha256"]} for e in done]
    return res


def _is_ours_installed(rc, f):
    """A stock-named file that already holds our core (shipped sha or the sha recorded for the path)."""
    return not f["name"].lower().startswith(OUR_PREFIXES)


def _entry_state(e):
    cur = _cur_sha(e["realpath"])
    if cur == e["our_sha256"]:
        return "replaced", cur
    if cur == e["sha256"]:
        return "original", cur
    return ("missing" if cur is None else "replaced_by_other"), cur


def cmd_replaced(ctx):
    rc = _rconf(ctx)
    out = []
    for e in _rload(rc)["entries"]:
        st, cur = _entry_state(e)
        if e.get("superseded"):
            st = "superseded"
        out.append({"path": e["realpath"], "name": e["basename"], "core": e["core"], "arch": e["arch"],
                    "firmware": e["firmware"], "state": st, "original_sha256": e["sha256"],
                    "our_sha256": e["our_sha256"], "current_sha256": cur, "time": e["time"],
                    "reinstall": st in ("replaced_by_other", "missing") and st != "missing"})
    return {"entries": out, "count": len(out)}


def _match_entry(e, path):
    p = os.path.realpath(path)
    return path in (e["path"], e["realpath"]) or p == e["realpath"]


def cmd_restore_originals(ctx, path=None, force=False, discard=False):
    rc = _rconf(ctx)
    _recover_replace(ctx, rc)
    m = _rload(rc)
    sel = [e for e in m["entries"] if (path is None or _match_entry(e, path)) and (discard or not e.get("superseded"))]
    if path is not None and not sel:
        raise CoreError("msg.core_not_installed", path)
    res = {"restored": [], "unchanged": [], "replaced_by_other": [], "discarded": [], "failed": [], "remaining": 0}
    for e in sel:
        try:
            if discard:
                res["discarded"].append(e["realpath"])
                m["entries"].remove(e)
                _drop_backup_if_unused(rc, m, e["sha256"])
                continue
            r = _via(ctx, rc, "restore", e, force)
        except CoreError as ex:
            res["failed"].append({"path": e["realpath"], "error": ex.key, "detail": ex.detail})
            continue
        except OSError as ex:
            res["failed"].append({"path": e["realpath"], "error": "msg.restore_originals_failed", "detail": str(ex)})
            continue
        if r == "replaced_by_other":
            res["replaced_by_other"].append({"path": e["realpath"], "current_sha256": _cur_sha(e["realpath"])})
            continue
        res["restored" if r == "restored" else "unchanged"].append(e["realpath"])
        m["entries"].remove(e)
        _drop_backup_if_unused(rc, m, e["sha256"])
        ctx.log("restored original %s (%s)" % (e["realpath"], r))
    _rsave(rc, m)
    res["remaining"] = len([e for e in m["entries"] if not e.get("superseded")])
    res["superseded_kept"] = [e["realpath"] for e in m["entries"] if e.get("superseded")]
    if res["failed"] and not (res["restored"] or res["unchanged"] or res["discarded"] or res["replaced_by_other"]):
        raise CoreError("msg.restore_originals_failed", res["failed"][0]["detail"] or res["failed"][0]["error"])
    return res


# --------------------------------------------------------------------- main
def _opt(argv, flag, multi=False):
    vals = []
    while flag in argv:
        i = argv.index(flag)
        if i + 1 >= len(argv):
            raise CoreError("msg.bad_args", flag)
        vals.append(argv[i + 1])
        del argv[i:i + 2]
    return vals if multi else (vals[-1] if vals else None)


def main(argv, root=None, app_dir=None, arch=None, out=None):
    out = out or sys.stdout
    argv = [a for a in list(argv) if a != "--json"]
    if argv and argv[0] == "_priv":
        return _priv_main(argv[1:], out)
    try:
        root = _opt(argv, "--root") or root or os.environ.get("PIXELTETHER_FW_ROOT") or "/"
        auth = _opt(argv, "--authorize", True)
        rom = _opt(argv, "--rom")
        core, rpath = _opt(argv, "--core"), _opt(argv, "--path")
        force, discard = "--force" in argv, "--discard" in argv
        argv = [a for a in argv if a not in ("--force", "--discard")]
        if not argv:
            raise CoreError("msg.bad_args", "cores install|update|set-default|restore|uninstall|info")
        ctx = Ctx(root, app_dir or _app_dir(), arch)
        ctx.authorized = set(auth) | {os.path.realpath(a) for a in auth}
        ctx.rom, ctx.force = rom, force
        sub, args = argv[0], argv[1:]
        if sub in ("scan", "replace", "restore-originals", "replaced"):
            if args:
                raise CoreError("msg.bad_args", sub)
            if sub == "scan":
                res = cmd_scan(ctx)
            elif sub == "replace":
                res = cmd_replace(ctx, core)
            elif sub == "replaced":
                res = cmd_replaced(ctx)
            else:
                res = cmd_restore_originals(ctx, rpath, force, discard)
            out.write(json.dumps(res, sort_keys=True) + "\n")
            return 0
        table = {"info": (cmd_info, 0, 0), "list": (cmd_info, 0, 0), "install": (cmd_install, 0, 1),
                 "update": (cmd_update, 0, 1), "uninstall": (cmd_uninstall, 0, 1),
                 "set-default": (cmd_set_default, 0, 2), "restore": (cmd_restore, 0, 1),
                 "restore-default": (cmd_restore, 1, 1)}
        if sub not in table or not table[sub][1] <= len(args) <= table[sub][2] or (
                sub == "set-default" and len(args) == 1):
            raise CoreError("msg.bad_args", sub)
        res = table[sub][0](ctx, *args)
        out.write(json.dumps(res, sort_keys=True) + "\n")
        return 0
    except NeedsAuth as e:
        out.write(json.dumps({"needs_authorization": e.path}) + "\n")
        return 1
    except CoreError as e:
        out.write(json.dumps({"error": e.key, "detail": e.detail}) + "\n")
        return 1
    except OSError as e:
        out.write(json.dumps({"error": "msg.core_install_failed", "detail": str(e)}) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
