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
import copy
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
try:
    from . import corecatalog, coreversion, vkdriver, vulkan
except ImportError:
    import corecatalog
    import coreversion
    import vkdriver
    import vulkan

PACKAGE_VERSION = "0.8"
CORES = {
    "gpsp": {"file": "gpsp_pixeltether_libretro.so", "info": "gpsp_pixeltether_libretro.info",
             "systems": ["gba"], "short": "gpsp_pixeltether", "stock": "gpsp_libretro.so",
             "label": "PixelTether Link (gpSP)"},
    "gambatte": {"file": "gambatte_pixeltether_libretro.so", "info": "gambatte_pixeltether_libretro.info",
                 "systems": ["gb", "gbc"], "short": "gambatte_pixeltether", "stock": "gambatte_libretro.so",
                 "label": "PixelTether Link (Gambatte)"},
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
# per-core RetroArch ABI forced by the firmware launcher (docs/COMPATIBILITY.md: runemu.sh, not run on a device)
CORE_ARCH_PREF = {"rocknix": {"gpsp": "armhf"}, "unofficialos": {"gpsp": "armhf"}}
LAUNCH_NOTE = "config-level verification only; a real launch cannot be verified here"
# the built-in tables; Ctx() puts them back and adds the downloaded cores of its app (backend/corecatalog.py)
_BUILTIN = copy.deepcopy((CORES, SYSTEM_CORE, PLAYLISTS, ES_EXT, MUOS_FOLDER_RE))
REPLACEABLE = ("gambatte", "gpsp")          # stock-name Replace / install-missing: built-in cores only
OUR_NAME_RE = re.compile(r"^\.?[a-z0-9][a-z0-9_-]{0,23}_pixeltether")


def _ours_name(fn):
    """Our naming convention (<id>_pixeltether...): PixelTether's own files, built-in or downloaded cores."""
    return bool(OUR_NAME_RE.match(fn.lower()))


def load_catalog(app_dir):
    """Reset the core tables to the built-in cores, then add the downloaded ones (cores/catalog/<id>.json,
    validated) whose files this app carries. Returns the added ids."""
    for tbl, orig in zip((CORES, SYSTEM_CORE, PLAYLISTS, ES_EXT, MUOS_FOLDER_RE), _BUILTIN):
        tbl.clear()
        tbl.update(copy.deepcopy(orig))
    try:
        return corecatalog.merge_into(sys.modules[__name__], app_dir)
    except Exception:            # a broken catalog never breaks the built-in cores
        return []


class CoreError(Exception):
    def __init__(self, key, detail=None):
        Exception.__init__(self, key)
        self.key, self.detail = key, detail


class NeedsAuth(Exception):
    def __init__(self, path, dirs=None):
        Exception.__init__(self, path)
        self.path = path
        self.dirs = dirs          # cores replace: every folder that needs the user's yes (asked once)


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
        self.catalog = load_catalog(app_dir)
        self.fw = firmware.detect(root)
        self.ra = retroarch.detect(root, fw=self.fw, app_dir=app_dir,
                                   proc_root=os.environ.get("PIXELTETHER_PROC_ROOT"))
        self.manifest_path = os.path.join(self.conf, "manifest.json")
        self.txn_path = os.path.join(self.conf, "txn.json")
        self.log_path = os.path.join(self.conf, "cores.log")
        self.backups = os.path.join(self.conf, "backups")
        self.authorized = set()
        self.auth_fs = set()           # (st_dev, mount source) of filesystems the user authorized in this run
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
        "gpsp" (docs/COMPATIBILITY.md, runemu.sh), so gpSP gets the armhf one when it exists."""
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
            m = {"schema": 2, "entries": [], "defaults": {}, "configs": [], "history": [], "registrations": {}}
        m.setdefault("entries", [])
        m.setdefault("defaults", {})
        m.setdefault("configs", [])
        m.setdefault("history", [])
        m.setdefault("registrations", {})
        return m

    def full(self, path):
        return os.path.join(self.root, path.lstrip("/"))

    # effective directories: the real RetroArch config first, firmware defaults as fallback
    def cores_dir_lexical(self):
        return self.ra.get("libretro_directory") or self.fw.get("cores_dir")

    def info_dir_lexical(self):
        return self.ra.get("libretro_info_path") or self.fw.get("core_info_dir")

    def core_install(self):
        return self.fw.get("core_install") or {}

    def core_dir_lex(self, spec=None):
        """Directory (lexical) where OUR core file really is: the manifest entry first (the install may have gone to
        a persistent dir instead of the runtime dir), else the RetroArch cores dir."""
        for e in self.manifest()["entries"]:
            if e["kind"] == "core" and (spec is None or os.path.basename(e["path"]) == spec["file"]):
                return os.path.dirname(e["path"])
        return self.cores_dir_lexical()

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


# Filesystems that live in memory: whatever is written there is gone after a power off.
VOLATILE_FSTYPES = ("tmpfs", "ramfs", "rootfs", "devtmpfs")
_RAM_DISK_RE = re.compile(r"/dev/(zram|ram)\d")


def persistence(path, mounts, _depth=0):
    """(True, None) when what is written under ``path`` survives a reboot, else (False, reason). Symlinks are resolved
    first; an overlay persists only if its upperdir does. What cannot be confirmed is never called persistent."""
    real = os.path.realpath(path)
    ent = locate(real, mounts)
    if ent is None:
        return False, "no mount entry for %s" % real
    if ent["fstype"] in VOLATILE_FSTYPES or _RAM_DISK_RE.match(ent["source"] or ""):
        return False, "%s is in memory (%s on %s)" % (real, ent["fstype"], ent["mountpoint"])
    if ent["fstype"] == "overlay":
        # the upperdir itself: a folder nobody wrote to yet does not exist inside it
        upper = overlay_upper(ent["mountpoint"], [ent])
        if not upper or _depth >= 4 or not os.path.isdir(upper) or locate(os.path.realpath(upper), mounts) is ent:
            return False, "cannot confirm where the overlay on %s keeps its files (upperdir %s)" % (
                ent["mountpoint"], upper)
        ok, why = persistence(upper, mounts, _depth + 1)
        return ok, None if ok else "overlay on %s: %s" % (ent["mountpoint"], why)
    return True, None


# muOS ports with a read-only image (R36S / R35S port, 2606.0) mount a tmpfs folder of links over
# /opt/muos/share/core at every boot: /usr/libexec/muos-cores links the image's cores and the ones in its permanent
# folder (p3=<storage>/MUOS/port/core), started by /etc/init.d/S91muos-runtime. Stock muOS (2612 included) has none.
MUOS_LINKER = "/usr/libexec/muos-cores"
MUOS_BOOT_DIRS = ("/etc/init.d", "/opt/muos/script/init")
_LINKER_P3_RE = re.compile(r"(?:^|[\s;])p3=(/[^\s;\"'$`]+/port/core)(?=[\s;]|$)", re.M)
_LINKER_DEST_RE = re.compile(r"(?:^|[\s;])dest=(/[^\s;\"'$`]+)(?=[\s;]|$)", re.M)


def _script_code(path):
    """Text of a shell script without its comment lines ('' when unreadable or not executable)."""
    try:
        if not os.path.isfile(path) or not os.access(path, os.X_OK):
            return ""
        with open(path, errors="replace") as f:
            return "".join(ln for ln in f.read(1 << 20).splitlines(True) if not ln.lstrip().startswith("#"))
    except OSError:
        return ""


def boot_core_dir(ctx):
    """Permanent cores folder (lexical) this muOS links into its cores dir at every boot, or None. Only believed when
    the firmware's own linker names the folder and that cores dir, AND a boot script runs it."""
    if ctx.fw.get("id") != "muos":
        return None
    code = _script_code(ctx.full(MUOS_LINKER))
    p3, dest = _LINKER_P3_RE.search(code), _LINKER_DEST_RE.search(code)
    if not p3 or not dest or dest.group(1).rstrip("/") != (ctx.fw.get("cores_dir") or "").rstrip("/"):
        return None
    if ".." in p3.group(1).split("/"):
        return None
    run = re.compile(r"(?:^|[\s;&|])%s\s+setup\b" % re.escape(MUOS_LINKER), re.M)
    for d in MUOS_BOOT_DIRS:
        try:
            names = sorted(os.listdir(ctx.full(d)))
        except OSError:
            continue
        if any(re.match(r"S\d", n) and run.search(_script_code(os.path.join(ctx.full(d), n))) for n in names):
            return p3.group(1)
    return None


def _run_linker(ctx):
    """The firmware's own "rebuild the links" command; never run from a fake tree."""
    if os.path.realpath(ctx.root) != "/":
        return False
    try:
        return subprocess.run([MUOS_LINKER, "refresh"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _refresh_links(ctx, files=()):
    """Rebuild muOS's core links now. True when every file of ``files`` (real paths) is reachable from the cores dir;
    else the links appear at the next boot."""
    ok = _run_linker(ctx)
    view = ctx.full(ctx.fw["cores_dir"])
    seen = all(os.path.realpath(os.path.join(view, os.path.basename(f))) == os.path.realpath(f) for f in files)
    ctx.log("muOS core links refreshed: rc ok=%s, all linked=%s" % (ok, seen))
    return ok and seen


def _boot_links_target(ctx, why, mounts, real_root):
    """(lexical, real) permanent folder to use because the cores dir is not persistent (``why``). Raises
    msg.core_dir_not_persistent when this firmware has none: nothing is installed or assigned then."""
    def refuse(reason):
        ctx.log("cores dir is not persistent: %s" % reason)
        raise CoreError("msg.core_dir_not_persistent", reason)
    pd = boot_core_dir(ctx)
    if not pd:
        refuse(why)
    real = os.path.realpath(ctx.full(pd))
    if not _within(real, real_root):
        raise CoreError("msg.core_dir_escape", pd)
    ok, why2 = persistence(real, mounts)
    if not ok:
        refuse("%s; permanent folder: %s" % (why, why2))
    ctx.log("cores dir: %s; using the permanent folder muOS links at boot: %s" % (why, pd))
    return pd, real


def _readonly_needs_overlay(ctx, why):
    ctx.log("cores not installable: " + why)
    raise CoreError("msg.cores_readonly_needs_overlay", why)


def _resolve_targets(ctx, keys=None, need_info=True):
    """Run every safety check. Returns dict(cores_lex, cores_real, info_lex, info_real, parts, strategy, ...).

    Strategies (firmware["core_install"]["strategy"]):
      dir             writable directory: dir + RetroArch exe + app on one filesystem (unchanged rule). It must survive
                      a reboot (persistence()); when it does not (muOS ports that rebuild it in memory at boot) the
                      cores go to the permanent folder that muOS links at boot, or the install is refused.
      overlay         ROCKNIX-like /tmp/cores overlay: write through the merged mount (never the upperdir, never a
                      remount); the upperdir is what persists. The RetroArch exe lives on the read-only image so it
                      is not part of the same-filesystem rule; a cores filesystem different from the port's needs the
                      user's authorization (NeedsAuth) instead of being refused. Without an overlay mount the core
                      goes to the persistent upper dir and is active after the next reboot.
      boot_overlay    Knulli/Batocera: cores + .info in OVL_SRC (user data), loaded through a custom.sh boot overlay.
      readonly_image  refused with msg.cores_readonly_needs_overlay (nothing writable is loaded).
    """
    fw = ctx.fw
    keys = keys or sorted(CORES)
    if fw["id"] == "unknown":
        raise CoreError("msg.firmware_unsupported")
    ci = ctx.core_install()
    strat = ci.get("strategy") or "dir"
    if strat == "readonly_image":
        _readonly_needs_overlay(ctx, "%s: %s" % (ci.get("blocker") or "cores are inside the read-only image",
                                                 ctx.cores_dir_lexical()))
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
    mounts = ctx.mounts()
    out = {"strategy": strat, "persistent": True, "active_after_reboot": False, "write_via": "direct"}
    if strat == "boot_overlay":
        real = os.path.realpath(ctx.full(OVL_SRC))
        if not _within(real, real_root):
            raise CoreError("msg.core_dir_escape", OVL_SRC)
        anc = real
        while not os.path.exists(anc) and anc != os.path.dirname(anc):
            anc = os.path.dirname(anc)
        pc = partition_check([("install_dir", ctx.app_dir), ("cores_dir", anc)], mounts)
        if not pc["ok"]:
            reason = pc["reason"] or ""
            if "is not on the same filesystem" in reason and pc["parts"].get("cores_dir"):
                if anc not in ctx.authorized and real not in ctx.authorized:
                    raise NeedsAuth(real)
                pd0 = pc["parts"]["cores_dir"]
                ctx.auth_fs.add((pd0["st_dev"], pd0["source"]))
            else:
                _fail_dir(ctx, reason)
        if not os.access(anc, os.W_OK):
            _fail_dir(ctx, "cores dir not writable: %s" % OVL_SRC)
        out.update({"write_via": "boot_overlay"})
        res = {"cores_lex": OVL_SRC, "cores_real": real, "info_lex": OVL_SRC, "info_real": real,
               "parts": pc["parts"], "warnings": [], "persist_real": real}
        res.update(out)
        return res
    upper = overlay_upper(real, mounts) if os.path.isdir(real) else None
    if strat == "overlay":
        if upper:
            out["write_via"] = "overlay"
            persist_real = upper
            if not os.path.isdir(persist_real):
                _readonly_needs_overlay(ctx, "overlay upperdir missing: %s" % persist_real)
        else:                       # runtime dir not an overlay mount (yet): use the persistent upper dir
            pd = ci.get("persist_dir")
            pdr = os.path.realpath(ctx.full(pd)) if pd else None
            if not pdr or not os.path.isdir(pdr) or not _within(pdr, real_root):
                _readonly_needs_overlay(ctx, "%s is not an overlay mount and no persistent dir (%s)" % (lex, pd))
            ctx.log("cores dir %s is not an overlay mount; using persistent dir %s (active after reboot)" % (real, pdr))
            real, lex, persist_real = pdr, pd, pdr
            out.update({"active_after_reboot": True, "write_via": "persistent_dir"})
        if upper and describe(real, mounts)["ro"]:
            _readonly_needs_overlay(ctx, "the overlay mount of %s is read-only" % lex)
        named = [("install_dir", ctx.app_dir), ("cores_dir", persist_real)]
        pc = partition_check(named, mounts)
        if not pc["ok"]:
            reason = pc["reason"] or ""
            if reason.startswith("read-only"):
                _readonly_needs_overlay(ctx, reason)
            if "is not on the same filesystem" in reason and pc["parts"].get("cores_dir"):
                if persist_real not in ctx.authorized and real not in ctx.authorized:
                    raise NeedsAuth(persist_real)
                ctx.log("cores filesystem differs from the port's; authorized by the user: %s" % persist_real)
                pd0 = pc["parts"]["cores_dir"]
                ctx.auth_fs.add((pd0["st_dev"], pd0["source"]))
            else:
                _fail_dir(ctx, reason)
        if not os.access(real, os.W_OK):
            _readonly_needs_overlay(ctx, "cores dir not writable: %s" % lex)
        out["persistent"] = persistence(persist_real, mounts)[0]
        if not out["persistent"]:
            out["active_after_reboot"] = False
        res = {"cores_lex": lex, "cores_real": real, "info_lex": None, "info_real": None, "parts": pc["parts"],
               "warnings": [], "persist_real": persist_real}
        res.update(out)
        ilex = ctx.info_dir_lexical()
        if need_info and ilex:
            ireal = os.path.realpath(ctx.full(ilex))
            if ilex == lex or ireal == real or out["active_after_reboot"] and ilex == ci.get("runtime_dir"):
                res["info_lex"], res["info_real"] = lex, real           # RetroArch reads .info from the cores dir
            elif os.path.isdir(ireal) and _within(ireal, real_root) and os.access(ireal, os.W_OK):
                res["info_lex"], res["info_real"] = ilex, ireal
            else:
                res["warnings"].append("info dir missing, outside root or not writable: %s" % ilex)
        return res
    # ---- strategy "dir" (muOS, ArkOS, dArkOS, unknown layouts): unchanged same-filesystem rule
    if not os.path.isdir(real):
        _fail_dir(ctx, "cores dir missing: %s" % lex)
    keep, why = persistence(real, mounts) if mounts else (True, None)      # no mount table: refused just below
    if not keep:
        lex, real = _boot_links_target(ctx, why, mounts, real_root)
        upper = None
        out["write_via"] = "boot_links"
    if upper:
        ctx.log("cores dir %s is an overlay; writing through the merged mount, persisted in %s" % (real, upper))
        out["write_via"] = "overlay"
    elif keep and lex == fw.get("cores_dir") and not fw.get("cores_writable"):
        _fail_dir(ctx, "cores dir not writable (immutable image): %s" % lex)
    # The cores dir only has to be a known, writable mount. It does NOT have to share a filesystem with
    # the RetroArch binary or with PixelTether (dArkOS: /opt/retroarch on one partition, the real cores dir
    # /home/ark/.config/retroarch/cores on another, the port on the ROMs partition).
    # A cores dir on another filesystem than PixelTether needs the user's consent once (same rule as the
    # overlay strategies); the RetroArch binary may live anywhere.
    anc = upper or real
    while (upper or not keep) and not os.path.exists(anc) and anc != os.path.dirname(anc):
        anc = os.path.dirname(anc)              # created by the install (permanent folder) or by the first write (upperdir)
    named = [("install_dir", ctx.app_dir), ("cores_dir", anc)]
    if upper and describe(real, mounts)["ro"]:
        _fail_dir(ctx, "read-only mount for cores_dir (overlay %s)" % real)
    pc = partition_check(named, mounts)
    if not pc["ok"]:
        reason = pc["reason"] or ""
        if "is not on the same filesystem" in reason and pc["parts"].get("cores_dir"):
            target = upper or real
            if target not in ctx.authorized and real not in ctx.authorized:
                raise NeedsAuth(target)
            ctx.log("cores dir on another filesystem than the port; authorized by the user: %s" % target)
            pd0 = pc["parts"]["cores_dir"]
            ctx.auth_fs.add((pd0["st_dev"], pd0["source"]))
        else:
            _fail_dir(ctx, reason)
    ctx.log("cores dir %s on %s (%s); retroarch %s" % (
        real, pc["parts"]["cores_dir"]["mountpoint"], pc["parts"]["cores_dir"]["source"],
        ", ".join(sorted({r["exe_real"] for r in ras.values()}))))
    if not os.access(real if os.path.isdir(real) else anc, os.W_OK):
        _fail_dir(ctx, "cores dir not writable: %s" % lex)
    res = {"cores_lex": lex, "cores_real": real, "info_lex": None, "info_real": None,
           "parts": pc["parts"], "warnings": [], "persist_real": upper or real}
    res.update(out)
    ilex = ctx.info_dir_lexical()
    if need_info and ilex:
        ireal = os.path.realpath(ctx.full(ilex))
        if os.path.isdir(ireal) and _within(ireal, real_root):
            ic = partition_check([("info_dir", ireal)], mounts)
            ikeep, iwhy = persistence(ireal, mounts)
            if not ikeep:                           # it would be missing after every reboot; the core works without it
                res["warnings"].append("info dir skipped: %s" % iwhy)
            elif ic["ok"] and os.access(ireal, os.W_OK):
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
    tmpd = None
    try:
        if ctx.core_install().get("strategy") == "boot_overlay":   # /userdata may be noexec: probe a copy in /tmp
            import tempfile
            tmpd = tempfile.mkdtemp(prefix="ptprobe")
            cp = os.path.join(tmpd, os.path.basename(so))
            shutil.copyfile(so, cp)
            so = cp
        r = _run_probe(pp, so)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CoreError("msg.core_load_failed", "probe did not run: %s" % e)
    finally:
        if tmpd:
            shutil.rmtree(tmpd, ignore_errors=True)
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
OUR_MARKER = b"PixelTether"


def older_ours(path, kind):
    """A file at our own core / info name that a PixelTether build wrote (an older version, installed
    before the manifest knew it, e.g. by a previous package): the core is an ELF shared object and both
    carry the "PixelTether" marker (core strings / info display name). Anything else stays foreign.
    Pinned stock emulators are unmodified upstream builds and always recorded in the manifest, so an
    untracked file at that name is never assumed to be ours."""
    if kind == "stock":
        return False
    try:
        with open(path, "rb") as f:
            head = f.read(4)
            if kind == "core" and head != b"\x7fELF":
                return False
            f.seek(0)
            tail = b""
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    return False
                if OUR_MARKER in tail + chunk:
                    return True
                tail = chunk[-len(OUR_MARKER):]
    except OSError:
        return False


# ------------------------------------------------------------------ leftovers of older versions (v0.8.2)
# Our own core / info files in a core or info folder that the current install does not use: older builds left
# where an earlier version put them (v0.7 wrote the muOS .info to /opt/muos/share/info/core_info, v0.8 writes it to
# /opt/muos/share/emulator/retroarch/info: the v0.7 copy stayed), copies a changed target folder left behind, and
# interrupted temp files. A file is removed only when it is provably ours: our name pattern AND (a sha the
# manifest recorded / the package ships, or older_ours(): ELF + "PixelTether" marker, .info with the marker).
# Stock-named files (Replace) are never looked at here; foreign files are reported, never touched.
OUR_FILE_RE = re.compile(r"^\.?([a-z0-9][a-z0-9_-]{0,23}?)_pixeltether[0-9A-Za-z_.-]*?\.(so|info)"
                         r"(\.pt-(?:tmp|old|rm)\d+)?$")
KNOWN_INFO_DIRS = ("/opt/muos/share/info/core_info", "/opt/muos/share/emulator/retroarch/info",
                   "/usr/share/libretro/info", "/usr/lib/libretro", "/opt/retroarch/info",
                   "/home/ark/.config/retroarch/cores", "/home/ark/.config/retroarch32/cores",
                   "/storage/.config/retroarch/cores", "/userdata/cores", "/tmp/cores")


def _tidy_dirs(ctx):
    """Every core / info folder this firmware or an earlier version could have used (flat listings only)."""
    out = []

    def add(lex):
        if lex:
            p = os.path.realpath(ctx.full(lex))
            if os.path.isdir(p) and p not in out:
                out.append(p)
    for d in _scan_dirs(ctx, ctx.mounts()):        # (already real paths under the root)
        if d not in out:
            out.append(d)
    for ra in [ctx.ra] + [ctx.ra_for(k) for k in sorted(CORES)]:
        add(ra.get("libretro_info_path"))
        for c in ra.get("candidates", []):
            add(c.get("libretro_info_path"))
    add(ctx.fw.get("core_info_dir"))
    for d in ctx.fw.get("core_info_dirs") or []:
        add(d)
    for d in KNOWN_INFO_DIRS:
        add(d)
    add(OVL_SRC)
    add(boot_core_dir(ctx))
    for e in ctx.manifest()["entries"]:            # wherever an install really went
        add(os.path.dirname(e["path"]))
    return out


def _view_of_installed(ctx, real, sha, installed_shas, mounts):
    """A file that shows an installed file through an overlay / tmpfs mount (Knulli, ROCKNIX): same name and
    content as the installed one on another mount. Never a duplicate: removing it would remove the install."""
    if sha not in installed_shas:
        return False
    d = describe(real, mounts) if mounts else None
    return bool(d and d["fstype"] in ("overlay", "tmpfs"))


def census(ctx, keys=None):
    """Our core / info files in every core and info folder: installed (the manifest's current entries), leftovers
    (ours, unused: removable) and foreign (our name but not provably ours: never touched)."""
    keys = sorted(keys or CORES)
    man = ctx.manifest()
    mounts = ctx.mounts()
    installed, inst_sha = {}, set()
    for e in man["entries"]:
        real = os.path.realpath(ctx.full(e["path"]))
        if os.path.isfile(real) and not os.path.islink(ctx.full(e["path"])) and _sha256(real) == e["sha256"]:
            installed[real] = e
            inst_sha.add(e["sha256"])
    known_sha = set(inst_sha) | set(_shipped(ctx.app_dir))
    for h in man.get("history") or []:
        known_sha.update(x for x in (h.get("sha256s") or []) if isinstance(x, str))
    recorded = {os.path.realpath(ctx.full(e["path"])) for e in man["entries"]}
    out = {"installed": [], "leftovers": [], "foreign": [], "views": [], "modified": []}
    for d in _tidy_dirs(ctx):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for fn in names:
            m = OUR_FILE_RE.match(fn)
            if not m or m.group(1).lower() not in keys:
                continue
            p = os.path.join(d, fn)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            real = os.path.realpath(p)
            kind = "stock" if "_pixeltether_stock.so" in fn.lower() else (
                "core" if m.group(2).lower() == "so" else "info")
            item = {"path": real, "core": m.group(1).lower(), "kind": kind}
            if real in installed:
                out["installed"].append(item)
                continue
            if real in recorded:            # our install path, changed since: `cores check` reports it, repair
                out["modified"].append(item)
                continue
            try:
                sha = _sha256(real)
            except OSError:
                continue
            if _view_of_installed(ctx, real, sha, inst_sha, mounts):
                out["views"].append(item)
                continue
            if sha in known_sha or older_ours(real, kind):
                dd = describe(real, mounts) if mounts else None
                item["removable"] = not (dd and (dd["ro"] or dd["fstype"] in RO_FSTYPES)) and _can_write(d)
                out["leftovers"].append(item)
            else:
                out["foreign"].append(item)
    seen = set()
    for k in ("installed", "leftovers", "foreign", "views", "modified"):   # one entry per file (folders may alias)
        out[k] = [x for x in out[k] if not (x["path"] in seen or seen.add(x["path"]))]
    out["count"] = len([x for x in out["installed"] + out["leftovers"] + out["modified"] if x["kind"] == "core"])
    out["bak_cores"] = _bak_cores(ctx)
    return out


def _bak_cores(ctx):
    """Core / info copies inside <app>/.bak (the updater's previous version): ours by location."""
    bak = os.path.join(ctx.app_dir, ".bak")
    found = []
    if os.path.isdir(bak) and not os.path.islink(bak):
        for base, dirs, files in os.walk(bak, followlinks=False):
            found += [os.path.join(base, f) for f in sorted(files) if f.endswith((".so", ".info"))]
    return found


def tidy(ctx, keys=None):
    """Remove our leftovers (census) and the core copies in <app>/.bak. Journaled: a crash or error rolls the
    renames back; each removal is logged. Running it again changes nothing."""
    recover(ctx)
    c = census(ctx, keys)
    removed, skipped = [], []
    txn = Txn(ctx)
    pid = os.getpid()
    try:
        for it in c["leftovers"]:
            if not it.get("removable"):
                skipped.append({"path": it["path"], "reason": "read_only"})
                continue
            tmp = it["path"] + ".pt-rm%d" % pid
            txn.undo({"op": "rename", "src": tmp, "dst": it["path"]})
            os.rename(it["path"], tmp)
            txn.cleanup(tmp)
            removed.append(it["path"])
            ctx.log("cores tidy: removed leftover %s %s %s (older PixelTether copy, not the installed one)"
                    % (it["core"], it["kind"], it["path"]))
        txn.commit()
    except BaseException as exc:
        txn.rollback()
        ctx.log("cores tidy failed (%s): rolled back" % exc)
        if isinstance(exc, OSError):
            raise CoreError("msg.permission_denied" if exc.errno in (errno.EACCES, errno.EPERM) else
                            "msg.core_install_failed", str(exc))
        raise
    bak_removed = []
    for p in c["bak_cores"]:
        try:
            os.unlink(p)
            bak_removed.append(p)
        except OSError as e:
            skipped.append({"path": p, "reason": str(e)[:80]})
    if bak_removed:
        ctx.log("cores tidy: removed %d core/info copies from the previous version kept in %s"
                % (len(bak_removed), os.path.join(ctx.app_dir, ".bak")))
    return {"removed": removed, "bak_removed": bak_removed, "skipped": skipped, "foreign": c["foreign"],
            "installed": c["installed"],
            "count": c["count"] - len([p for p in removed if p.endswith(".so")
                                       and "_pixeltether_stock.so" not in os.path.basename(p).lower()])}


CHECK_REPAIR = ("missing", "corrupt", "modified", "outdated", "differs")


def check(ctx, keys=None):
    """Offline check of the installed PixelTether cores against the ones the app carries (cheap: a few sha256).
    Per core: bundled / installed version (the "PixelTether-core <id> X.Y.Z" string) and a state:
    ok, not_installed, missing (recorded, file gone), corrupt (changed since install and no readable version /
    not an ELF), modified (changed since install), outdated (as installed, older than the app's copy),
    differs (as installed, not the app's copy), plus duplicates (older copies, see census). Never writes."""
    man = ctx.manifest()
    old, have = corecatalog.retired(ctx.app_dir), {e["core"] for e in man["entries"]}
    keys = sorted(keys or (k for k in CORES if k in have or not any(by in CORES for by in old.get(k, ()))))
    cen = census(ctx, keys)
    mounts, boot_dir = ctx.mounts(), boot_core_dir(ctx)
    out = {}
    for key in keys:
        spec = CORES[key]
        try:
            src = os.path.join(ctx.src_dir(key), spec["file"])
        except (TypeError, CoreError):
            src = None
        bver = bsha = None
        if src and os.path.isfile(src):
            v = coreversion.so_version(src, key)
            bver, bsha = (v[1] if v else None), _sha256(src)
        item = {"core": key, "name": spec.get("name") or coreversion.label(key), "bundled": bver,
                "installed": None, "state": "not_installed", "path": None, "builtin": key in corecatalog.BUILTIN_IDS}
        ents = [e for e in man["entries"] if e["core"] == key]
        core_e = next((e for e in ents if e["kind"] == "core"), None)
        if core_e:
            real = os.path.realpath(ctx.full(core_e["path"]))
            item["path"] = core_e["path"]
            if not os.path.isfile(real):
                item["state"] = "missing"
            else:
                sha = _sha256(real)
                v = coreversion.so_version(real, key)
                item["installed"] = v[1] if v else None
                try:
                    with open(real, "rb") as f:
                        elf = f.read(4) == b"\x7fELF"
                except OSError:
                    elf = False
                if sha == bsha:
                    item["state"] = "ok"
                elif sha != core_e["sha256"]:
                    item["state"] = "corrupt" if (not elf or v is None) else "modified"
                elif bver and (v is None or coreversion.parse(v[1]) < coreversion.parse(bver)):
                    item["state"] = "outdated"
                else:
                    item["state"] = "differs"
            for ie in (e for e in ents if e["kind"] in ("info", "stock")):
                rp = os.path.realpath(ctx.full(ie["path"]))
                if item["state"] == "ok" and (not os.path.isfile(rp) or _sha256(rp) != ie["sha256"]):
                    item["state"] = "modified"
            stock_fn = spec.get("stock_so")
            want_stock = ((spec.get("files") or {}).get(ctx.arch_for(key)) or {}).get("stock")
            if item["state"] == "ok" and stock_fn and src and (want_stock or not spec.get("files")):
                ssrc = os.path.join(os.path.dirname(src), stock_fn)
                if os.path.isfile(ssrc):
                    se = next((e for e in ents if e["kind"] == "stock"), None)
                    if se is None or _sha256(ssrc) != se["sha256"]:
                        item["state"] = "outdated"
        reg = registrar_for(ctx)
        if core_e and reg is not None and reg.reverify and item["state"] != "missing":
            try:                        # e.g. a dArkOS update rewrote es_systems.cfg: `install` re-adds the entry
                item["registration"] = "missing" if reg.plan(ctx, [key], man) else "ok"
            except (CoreError, OSError):
                item["registration"] = None
        lib = spec.get("label")
        if core_e and item["state"] == "ok" and lib in RA_CORE_OPTS:
            # v0.10.17: cores installed before their handheld options existed (N64 ran very slowly): Repair adds them
            try:
                item["core_options"] = "missing" if any(p["target"].endswith(".opt")
                                                        for p in _ra_tune_plan(ctx, {lib})) else "ok"
            except (CoreError, OSError):
                item["core_options"] = None
        if core_e and item["state"] != "missing" and mounts:       # still there, but would it survive a reboot?
            item["persistent"] = persistence(ctx.full(core_e["path"]), mounts)[0]
        item["duplicates"] = sorted(x["path"] for x in cen["leftovers"] if x["core"] == key)
        item["needs_repair"] = (item["state"] in CHECK_REPAIR or bool(item["duplicates"])
                                or item.get("registration") == "missing" or item.get("core_options") == "missing"
                                or (item.get("persistent") is False and boot_dir is not None))
        out[key] = item
    res = {"cores": out, "needs_repair": any(i["needs_repair"] for i in out.values()),
           "missing": sorted(k for k, i in out.items() if i["state"] == "missing"),
           "bak_cores": cen["bak_cores"], "count": cen["count"]}
    ctx.log("cores check: %s" % ", ".join("%s %s (app %s) %s%s" % (k, i["installed"] or "-", i["bundled"] or "-",
                                                                  i["state"], " +%d dup" % len(i["duplicates"])
                                                                  if i["duplicates"] else "")
                                         for k, i in sorted(out.items())))
    return res


def cmd_check(ctx):
    return check(ctx)


def cmd_census(ctx):
    return census(ctx)


def cmd_tidy(ctx):
    return tidy(ctx)


def cmd_install(ctx, name=None, update=False):
    recover(ctx)
    if any(m["requires"] for m in corecatalog.load(ctx.app_dir).values()):     # a driver may have come or gone
        ctx.log("cores install: Vulkan driver: %s" % (vulkan.detect(ctx.app_dir, ctx.arch)["gpu"] or "none"))
        ctx.catalog = load_catalog(ctx.app_dir)
    retired = _retire_muos_overrides(ctx)
    keys = [_spec(name)[0]] if name else sorted(CORES)
    man = ctx.manifest()
    old = corecatalog.retired(ctx.app_dir)
    keys = [k for k in keys if name or not any(by in CORES for by in old.get(k, ()))]     # the successor goes in, not it
    known = {e["path"]: e for e in man["entries"]}
    if update:
        installed = {e["core"] for e in man["entries"]}
        keys = [k for k in keys if k in installed]
        if not keys:
            raise CoreError("msg.core_not_installed", name or "any")
    t = _resolve_targets(ctx, keys)
    reg_plans, reg_warn = _plan_registrations(ctx, keys, man)
    hook = None
    if t["strategy"] == "boot_overlay":
        hook = plan_hook(ctx, man)
        if hook is not None:
            try:
                _target_ok(ctx, hook["target"])
            except CoreError as e:
                if e.key == "msg.auto_default_unsupported":
                    raise CoreError("msg.core_dir_readonly", e.detail)
                raise
    plan, unchanged, replaced = [], [], set()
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
        stock_fn = spec.get("stock_so")
        arch_files = (spec.get("files") or {}).get(ctx.arch_for(key)) or {}
        want_stock = arch_files.get("stock")
        if stock_fn and os.path.isfile(os.path.join(src, stock_fn)) and (want_stock or not spec.get("files")):
            # Pinned stock emulator for lockstep cores: lives next to the link core so every firmware
            # runs the exact same emulator build and reports the same library_name / library_version.
            parts.append(("stock", stock_fn, t["cores_real"], t["cores_lex"]))
        same, kplan, existed = True, [], False
        for kind, fn, rdir, ldir in parts:
            srcf = os.path.join(src, fn)
            src_sha = _sha256(srcf)
            if kind == "stock" and want_stock:
                if src_sha != want_stock["sha256"] or os.path.getsize(srcf) != want_stock["size"]:
                    raise CoreError("msg.core_hash_mismatch", fn)
            rel = ldir.rstrip("/") + "/" + fn
            dest = os.path.join(rdir, fn)
            if os.path.islink(dest):
                raise CoreError("msg.core_dir_escape", rel)
            if os.path.exists(dest):
                if kind == "core":
                    existed = True
                ent = known.get(rel)
                if ent is None or _sha256(dest) != ent["sha256"]:
                    if _sha256(dest) == src_sha:
                        ctx.log("cores install: %s is already this build (not in the manifest yet): recorded" % rel)
                        same = False
                    elif ent is not None and not update:       # install = the one-action repair; update refuses
                        ctx.log("cores install: %s changed since we installed it (modified or corrupt): replaced" % rel)
                        same = False
                    elif older_ours(dest, kind):
                        ctx.log("cores install: %s is an older PixelTether build: updated" % rel)
                        same = False
                    else:
                        raise CoreError("msg.core_exists_foreign", rel)
                elif _sha256(dest) != src_sha:
                    same = False
            else:
                same = False
            kplan.append((key, kind, fn, rdir, dest, rel, src))
        if same:
            unchanged.append(key)
        else:
            plan += kplan
            if existed:
                replaced.add(key)
    changed = sorted({p[0] for p in plan})
    total = sum(os.path.getsize(os.path.join(p[6], p[2])) for p in plan)
    if t["strategy"] == "boot_overlay" or t["write_via"] == "boot_links":
        os.makedirs(t["cores_real"], mode=0o755, exist_ok=True)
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
            if t["strategy"] == "boot_overlay":
                os.chmod(tmp, 0o644)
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
        registered = _apply_registrations(ctx, txn, man, reg_plans)
        ra_names = {probes[k].get("library_name") for k in keys if probes.get(k) and probes[k].get("library_name")}
        ra_tuned = _ra_tune_apply(ctx, txn, man, ra_names)
        if hook is not None:
            rec = _apply_change(ctx, txn, hook, "boot_overlay", 0)
            man["registrations"]["boot_overlay"] = {"adapter": "boot_overlay", "cores": sorted(CORES),
                                                    "changes": [rec], "created": int(time.time())}
        prev = {e["core"]: e.get("version") for e in man["entries"] if e["kind"] == "core"}
        prev_names = {e["core"]: e.get("library_name") for e in man["entries"] if e["kind"] == "core"}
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
                               "sha256s": sorted({p[6] for p in staged}),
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
    if any(CORES[k].get("requires") for k in keys):
        try:                            # the driver the app brought, if it did (vkdriver.py): next to the cores that use it
            if vkdriver.place(ctx.app_dir, t["cores_real"]):
                ctx.log("cores install: the Vulkan driver %s is next to the cores" % vkdriver.NAME)
        except OSError as e:
            ctx.log("cores install: the Vulkan driver could not be copied: %s" % e)
    try:                                # one core + one info per core: older copies of ours go (never fatal)
        td = tidy(ctx)
    except Exception as e:
        ctx.log("cores tidy after install failed: %s" % (getattr(e, "detail", None) or e))
        td = {"removed": [], "bak_removed": []}
    if t["write_via"] == "boot_links" and not _refresh_links(
            ctx, [os.path.join(t["cores_real"], CORES[k]["file"]) for k in keys]):
        t["active_after_reboot"] = True
    sup = default_support(ctx)
    ci = ctx.core_install()
    warnings = list(t["warnings"]) + reg_warn
    overlay_active = None
    if t["strategy"] == "boot_overlay":
        overlay_active, why = ovl_refresh(ctx)        # mount now so no reboot is needed; the hook covers the next boot
        if not overlay_active:
            t["active_after_reboot"] = True
    if t["active_after_reboot"]:
        warnings.append("msg.cores_active_after_reboot")
    if registered and ci.get("frontend_restart"):
        warnings.append("msg.cores_restart_frontend")
    if update:
        split = {"updated": changed}
    else:                               # "Install and update": a core that was already there was replaced (updated)
        split = {"installed": [k for k in changed if k not in replaced],
                 "updated": [k for k in changed if k in replaced]}
    res = {"unchanged": unchanged, "cores": keys,
           "files": [p[5] for p in plan], "rolled_back": False, "arch": ctx.arch, "variant": ctx.variant,
           "per_core": {k: {"arch": ctx.arch_for(k), "variant": ctx.variant_for(k)} for k in keys},
           "probe": probes, "warnings": warnings, "ask_default": True,
           "strategy": t["strategy"], "persistent": t["persistent"], "active_after_reboot": t["active_after_reboot"],
           "registered": registered, "register_mechanism": ci.get("register"), "overlay_active": overlay_active,
           "boot_hook": OVL_CUSTOM if t["strategy"] == "boot_overlay" else None,
           "needs_frontend_restart": bool(registered and ci.get("frontend_restart")),
           "install_plan": install_plan(ctx, t),
           "default_supported": sup["supported"], "default_support": sup,
           "default_mapping": {s: SYSTEM_CORE[s] for s in sorted(SYSTEM_CORE) if SYSTEM_CORE[s] in keys}}
    res.update(split)
    res["ra_overrides"] = ra_tuned
    if retired:
        res["muos_overrides_retired"] = retired
        res["warnings"].append("msg.muos_overrides_retired")
    res["leftovers_removed"] = td["removed"] + td["bak_removed"]
    for k in keys:                      # a core whose name changed (psxvk 1.5): the frontend looks for its saves in another folder
        old, new = prev_names.get(k), probes[k].get("library_name")
        if old and new and old != new:
            ctx.log("%s is now called %s: %d saves copied" % (old, new, _copy_saves(ctx, {old}, k, new, k)))
    res.update(_retire_cores(ctx))
    res.update(_auto_default(ctx, keys))
    res["ask_default"] = False          # decided here: the UI no longer asks
    return res


def _retire_cores(ctx):
    """Cores that are no longer made (corecatalog.retired) leave the console once a successor is installed: files,
    frontend entries and defaults, as `uninstall` does, and the app's copy. The saves are copied to the successor's
    folders first. One muOS still opens games with stays, and the user is told for which folders. Never fails the install."""
    gone, kept = [], []
    for cid, by in sorted(corecatalog.retired(ctx.app_dir).items()):
        try:
            man = ctx.manifest()
            new = [e for e in man["entries"] if e["kind"] == "core" and e["core"] in by and os.path.isfile(ctx.full(e["path"]))]
            if not new:
                continue
            had = [e for e in man["entries"] if e["core"] == cid]
            carried = cid in CORES
            CORES.setdefault(cid, corecatalog.retired_spec(cid))
            what = {"core": cid, "name": CORES[cid].get("name") or cid,
                    "by": sorted(CORES[e["core"]].get("name") or e["core"] for e in new if e["core"] in CORES)}
            used = muos_assignments(ctx, [cid])
            if used:
                kept.append(dict(what, folders=used[:6]))
                ctx.log("retired core %s kept: muOS still opens games with it: %s" % (cid, ", ".join(used)))
                continue
            if had:
                names = {e.get("library_name") for e in had if e.get("library_name")} | {CORES[cid]["label"]}
                what["saves"] = sum(_copy_saves(ctx, names, cid, e.get("library_name"), e["core"]) for e in new)
                for s in sorted(s for s, d in man["defaults"].items() if d.get("core") == cid):
                    cmd_restore(ctx, s)                 # the successor is assigned right after this
                cmd_uninstall(ctx, cid)
            if had or carried:
                corecatalog.forget(ctx.app_dir, cid)
                gone.append(what)
                ctx.log("retired core %s removed, replaced by %s" % (cid, ", ".join(what["by"])))
        except (CoreError, NeedsAuth, OSError) as e:
            kept.append({"core": cid, "name": cid, "by": list(by), "folders": []})
            ctx.log("retired core %s kept: %s" % (cid, getattr(e, "detail", None) or getattr(e, "path", None) or e))
    if gone:
        ctx.catalog = load_catalog(ctx.app_dir)
    return dict({"retired_cores": gone} if gone else {}, **({"retired_kept": kept} if kept else {}))


PICKLES_SAVES = "/run/muos/storage/pickles/sram"      # <core file name without _libretro.so>/<game folder>/<game>.srm


def _copy_saves(ctx, old_names, old_id, new_name, new_id):
    """Battery saves / memory cards of the games played with an old core, where the frontend keeps them in a folder per
    core: a copy for the new one (same format). Nothing is moved or overwritten. Returns how many were copied."""
    pairs = [(ctx.full("%s/%s_pixeltether" % (PICKLES_SAVES, old_id)), ctx.full("%s/%s_pixeltether" % (PICKLES_SAVES, new_id)))]
    for cfg in _ra_cfg_files(ctx) if new_name else ():
        try:
            m = re.search(r'^\s*savefile_directory\s*=\s*"([^"]*)"', _read_text(cfg), re.M)
        except OSError:
            continue
        v = m.group(1).strip() if m else ""
        if not v or v.lower() == "default" or v[0] in "~:":
            continue
        top = ctx.full(v)
        try:
            subs = [top] + [os.path.join(top, d) for d in sorted(os.listdir(top))]       # also "sort by content folder"
        except OSError:
            continue
        pairs += [(os.path.join(d, o), os.path.join(d, new_name)) for d in subs for o in sorted(old_names) if o != new_name]
    n = 0
    for src, dst in dict.fromkeys(pairs):
        if not os.path.isdir(src) or os.path.islink(src):
            continue
        for base, _dirs, files in os.walk(src):
            for fn in sorted(files):
                a, b = os.path.join(base, fn), os.path.join(dst, os.path.relpath(base, src), fn)
                if not fn.lower().endswith(".srm") or os.path.islink(a) or os.path.lexists(b):
                    continue
                tmp = b + ".pt-tmp%d" % os.getpid()
                try:
                    os.makedirs(os.path.dirname(b), exist_ok=True)
                    shutil.copy2(a, tmp)
                    os.rename(tmp, b)
                    n += 1
                except OSError as e:
                    ctx.log("save %s not copied: %s" % (fn, e))
                    if os.path.exists(tmp):
                        os.unlink(tmp)
    if n:
        ctx.log("%d save(s) of %s copied for %s" % (n, old_id, new_id))
    return n


def _replaced_in_place(ctx, key):
    """True when the stock core of ``key`` was replaced under its original file name (frontend already uses ours)."""
    try:
        return any(e.get("core") == key and _entry_state(e)[0] == "replaced"
                   for e in _rload(_rconf(ctx))["entries"] if not e.get("superseded"))
    except (OSError, KeyError):
        return False


def _auto_default(ctx, keys):
    """Assign the default core for cores installed under a PixelTether-specific name, unless the stock core was
    replaced in place (nothing to assign then). Never fails the install."""
    out = {"default_assigned": False, "default_reason": None, "default_systems": []}
    if getattr(ctx, "no_default", False):
        out["default_reason"] = "disabled"
        return out
    inplace = [k for k in keys if _replaced_in_place(ctx, k)]
    todo = [k for k in keys if k not in inplace]
    if not todo:
        out["default_reason"] = "replaced_in_place"
        return out
    sup = default_support(ctx)
    if not sup["supported"]:
        out["default_reason"] = "unsupported: %s" % sup["reason"]
        return out
    try:
        r = cmd_set_default(ctx, only=set(todo))
    except NeedsAuth as e:
        out.update({"default_reason": "needs_authorization", "default_needs_authorization": e.path})
        return out
    except CoreError as e:
        out["default_reason"] = "failed: %s %s" % (e.key, e.detail or "")
        return out
    man = ctx.manifest()
    mine = sorted(s for s, d in man["defaults"].items() if d.get("core") in todo)
    out["default_systems"] = mine
    out["default_assigned"] = bool(mine)
    out["default_reason"] = ("assigned" if r["defaults"] else "already_assigned") if mine else "no_system_found"
    if r.get("unresolved"):
        out["default_unresolved"] = r["unresolved"]
    return out


def cmd_update(ctx, name=None):
    return cmd_install(ctx, name, update=True)


def cmd_uninstall(ctx, name=None):
    recover(ctx)
    keys = [_spec(name)[0]] if name else sorted(CORES)
    man = ctx.manifest()
    used = muos_assignments(ctx, [k for k in keys if any(e["core"] == k for e in man["entries"])])
    if used:                    # muOS's own files, never edited here: the user picks another core first
        ctx.log("uninstall refused, muOS still assigns the core: %s" % ", ".join(used))
        raise CoreError("msg.core_still_assigned", ", ".join(used[:4]) + (" ..." if len(used) > 4 else ""))
    for s_, d_ in sorted(man["defaults"].items()):            # defaults WE assigned on install are undone here
        if d_.get("core") in keys and d_.get("auto"):
            cmd_restore(ctx, s_)
    man = ctx.manifest()
    if any(d.get("core") in keys for d in man["defaults"].values()):
        raise CoreError("msg.restore_default_first")
    remaining = {e["core"] for e in man["entries"] if e["core"] not in keys}
    boot = ctx.core_install().get("strategy") == "boot_overlay"
    gone_names = {e.get("library_name") for e in man["entries"] if e["core"] in keys and e.get("library_name")}
    ra_undone = _ra_tune_undo(ctx, man, gone_names) if man.get("ra_tuning") else []
    unregistered = _unregister(ctx, man, keys, drop_hook=not remaining)
    if unregistered:
        _save_json(ctx.manifest_path, man)
    if ctx.core_install().get("register") == MuosManifestRegistrar.name:
        for n in _muos_sweep(ctx, keys):
            if n not in unregistered:
                unregistered.append(n)
    overlay_unmounted = None
    if boot:
        try:
            overlay_unmounted = bool(_ovl_request(ctx, "down")["unmounted"])
        except (CoreError, OSError) as e:
            ctx.log("overlay unmount failed: %s" % (getattr(e, "detail", None) or e))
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
    if not any(CORES.get(e["core"], {}).get("requires") for e in rest):        # nobody left to use it
        for d in sorted({os.path.dirname(ctx.full(e["path"])) for e in man["entries"]}):
            try:
                removed += vkdriver.unplace(d, vkdriver.ours(ctx.app_dir))
            except OSError as e:
                ctx.log("uninstall: the Vulkan driver stays in %s: %s" % (d, e))
    man["entries"] = rest
    man["history"].append({"at": int(time.time()), "action": "uninstall", "cores": keys})
    _save_json(ctx.manifest_path, man)
    try:                                # copies of ours from older versions go too
        leftovers = tidy(ctx, keys)
        removed += leftovers["removed"]
    except Exception as e:
        ctx.log("cores tidy after uninstall failed: %s" % (getattr(e, "detail", None) or e))
    pd = boot_core_dir(ctx)
    if pd and any(os.path.dirname(p) == pd for p in removed):
        _refresh_links(ctx)                                 # no dangling links in muOS's cores dir
    if boot:
        try:
            os.rmdir(ctx.full(OVL_SRC))                 # only when empty: never delete anything we do not own
        except OSError:
            pass
        if remaining:
            ovl_refresh(ctx)
    return {"uninstalled": keys[0] if len(keys) == 1 else keys, "removed": removed, "kept_modified": kept,
            "already_missing": missing, "unregistered": unregistered, "overlay_unmounted": overlay_unmounted,
            "ra_overrides_removed": ra_undone}


VK_LEFT = ("vulkan-n64.txt", "vulkan-n64.txt.new", "vulkan-psx.txt", "vulkan-psx.txt.new", "meter-n64.txt", "meter-psx.txt")


def _vk_left(ctx):
    """What the Vulkan cores themselves wrote while playing (src/ptvk/ptvk.c, our_file): <system folder>/PixelTether."""
    gone = []
    for cfg in _ra_cfg_files(ctx):
        try:
            m = re.search(r'^\s*system_directory\s*=\s*"([^"]*)"', _read_text(cfg), re.M)
        except OSError:
            continue
        v = m.group(1).strip() if m else ""
        if not v or v.lower() == "default" or v[0] in "~:":
            continue
        d = os.path.join(ctx.full(v), "PixelTether")
        if os.path.islink(d) or not os.path.isdir(d):
            continue
        for p in (os.path.join(d, n) for n in VK_LEFT):
            if os.path.isfile(p) and not os.path.islink(p):
                os.unlink(p)
                gone.append(p)
        if not os.listdir(d):
            os.rmdir(d)
    return gone


def cmd_remove_driver(ctx):
    """The Vulkan driver this app brought goes, and with it the Vulkan cores this app installed and all that came with
    them: defaults, menu entries, RetroArch settings, the downloaded copies. Only files this app put there (its store, its
    manifest): SP Kit's driver and cores are its own to remove. Games and saves stay. All or nothing is decided first."""
    recover(ctx)
    if not vkdriver.have(ctx.app_dir):
        raise CoreError("msg.vkdriver_not_ours")
    man = ctx.manifest()
    down = {k for k, m in corecatalog.load(ctx.app_dir).items() if m["requires"]}
    vk = sorted({e["core"] for e in man["entries"]} & ({k for k in CORES if CORES[k].get("requires")} | down))
    used = muos_assignments(ctx, vk)
    if used:
        raise CoreError("msg.vkdriver_still_used", ", ".join(used[:4]) + (" ..." if len(used) > 4 else ""))
    dirs = {os.path.dirname(ctx.full(e["path"])) for e in man["entries"]}
    known, removed = vkdriver.ours(ctx.app_dir), []
    for s_, d_ in sorted(man["defaults"].items()):      # also one the player chose: its core is about to go
        if d_.get("core") in vk:
            cmd_restore(ctx, s_)
    for k in vk:
        removed += cmd_uninstall(ctx, k)["removed"]
    names = {k: CORES[k].get("name") or k for k in vk}
    for d in sorted(dirs):
        removed += vkdriver.unplace(d, known)
    removed += _vk_left(ctx)
    for k in sorted(set(vk) | down):
        removed += corecatalog.forget(ctx.app_dir, k)
    removed += vkdriver.forget(ctx.app_dir)         # last: until here a second try still knows it is ours
    left = vulkan.detect(ctx.app_dir, ctx.arch)
    ctx.catalog = load_catalog(ctx.app_dir)
    ctx.log("vulkan driver removed, with %s; %d files" % (", ".join(vk) or "no core", len(removed)))
    return {"driver_removed": True, "cores_removed": [names[k] for k in vk], "removed": removed, "other_driver": left["gpu"]}


# ------------------------------------------------------------------ RetroArch low-latency overrides (our cores only)
# RetroArch "core override" files (<config dir>/<library_name>/<library_name>.cfg) change settings for ONE core.
# Keys we add, only when the file does not set them already: smaller audio queue and no threaded video, both of
# which add input lag (field, dArkOS RG353V: audio_latency 128, video_threaded true). Never run-ahead: it breaks the
# lockstep link. Every retroarch.cfg found (the detected one plus a bounded search of the usual roots: dArkOS keeps
# retroarch and retroarch32 apart) gets them. Undone on uninstall (byte-identical restore of an existing file).
RA_TUNE = (("audio_latency", "64"), ("video_threaded", "false"))
RA_ROOTS = ("/home", "/root/.config", "/userdata/system/configs", "/userdata/system/.config", "/storage/.config",
            "/opt/muos/share/info/config", "/mnt/mmc/MUOS", "/etc/retroarch")
# Core options (<config dir>/<library_name>/<library_name>.opt) some link cores need to be playable on handhelds,
# added only for keys the file does not set already and undone on uninstall like RA_TUNE. N64: the values muOS ships for
# Mupen64Plus-Next on its H700 handhelds (MustardOS/internal share/info/config/Mupen64Plus-Next/Mupen64Plus-Next.opt):
# 320x240 internal resolution, GLideN64 threaded renderer, dynarec + HLE RSP, frame duping. Our link core has its own
# library name, so it never saw muOS's file and ran with the slow defaults (640x480, no threaded renderer). Every
# console gets the same values, which the N64 link identity also needs (load-time options must match).
RA_CORE_OPTS = {
    "PixelTether Link (Mupen64Plus-Next)": (
        ("mupen64plus-43screensize", "320x240"), ("mupen64plus-169screensize", "640x360"),
        ("mupen64plus-aspect", "4:3"), ("mupen64plus-cpucore", "dynamic_recompiler"),
        ("mupen64plus-rdp-plugin", "gliden64"), ("mupen64plus-rsp-plugin", "hle"),
        ("mupen64plus-ThreadedRenderer", "True"), ("mupen64plus-FrameDuping", "True"),
        ("mupen64plus-Framerate", "Original"), ("mupen64plus-virefresh", "Auto"),
        ("mupen64plus-CountPerOp", "0"), ("mupen64plus-CountPerOpDenomPot", "0"),
        ("mupen64plus-BilinearMode", "standard"), ("mupen64plus-HybridFilter", "False"),
        ("mupen64plus-MultiSampling", "0"), ("mupen64plus-FXAA", "0"),
        ("mupen64plus-EnableNativeResFactor", "0"), ("mupen64plus-EnableNativeResTexrects", "Disabled"),
        ("mupen64plus-EnableFBEmulation", "True"), ("mupen64plus-EnableCopyColorToRDRAM", "Sync"),
        ("mupen64plus-EnableCopyDepthToRDRAM", "Software"), ("mupen64plus-EnableCopyAuxToRDRAM", "False"),
        ("mupen64plus-EnableLegacyBlending", "True"), ("mupen64plus-EnableLODEmulation", "True"),
        ("mupen64plus-EnableN64DepthCompare", "False"), ("mupen64plus-EnableHWLighting", "False"),
        ("mupen64plus-EnableFragmentDepthWrite", "False"), ("mupen64plus-EnableShadersStorage", "True"),
        ("mupen64plus-EnableTextureCache", "True"), ("mupen64plus-EnableEnhancedTextureStorage", "True"),
        ("mupen64plus-MaxTxCacheSize", "8000"), ("mupen64plus-txFilterMode", "None"),
        ("mupen64plus-txEnhancementMode", "None"), ("mupen64plus-txHiresEnable", "False"),
        ("mupen64plus-DitheringPattern", "False"), ("mupen64plus-DitheringQuantization", "False"),
        ("mupen64plus-RDRAMImageDitheringMode", "False"), ("mupen64plus-BackgroundMode", "OnePiece"),
        ("mupen64plus-CorrectTexrectCoords", "Off"), ("mupen64plus-EnableOverscan", "Enabled"),
        ("mupen64plus-GLideN64IniBehaviour", "late"), ("mupen64plus-alt-map", "False"),
        ("mupen64plus-pak1", "rumble"), ("mupen64plus-astick-deadzone", "15"),
        ("mupen64plus-astick-sensitivity", "100")),
    # PlayStation: muOS's PCSX-ReARMed speed values (dynarec, frame duping, 57% CPU clock, simple SPU interpolation,
    # no NEON enhancement). Not the keys the link core forces for determinism (cd_readahead, spu_thread, drc_thread,
    # gpu_thread_rendering, frameskip_type, multitap): those stay the link core's own.
    "PixelTether Link (PCSX-ReARMed)": (
        ("pcsx_rearmed_drc", "enabled"), ("pcsx_rearmed_duping_enable", "enabled"),
        ("pcsx_rearmed_psxclock", "57"), ("pcsx_rearmed_spu_interpolation", "simple"),
        ("pcsx_rearmed_neon_enhancement_enable", "disabled"), ("pcsx_rearmed_neon_interlace_enable_v2", "auto"),
        ("pcsx_rearmed_gpu_slow_llists", "auto"), ("pcsx_rearmed_dithering", "enabled"),
        ("pcsx_rearmed_icache_emulation", "disabled"), ("pcsx_rearmed_show_bios_bootlogo", "disabled")),
    # Neo Geo: muOS's FBNeo audio values (44.1 kHz, 4-point interpolation) and no frameskip (it would break lockstep
    # timing anyway). Not the UNIBIOS mode muOS picks: it needs a UniBIOS inside the user's neogeo.zip.
    "PixelTether Link (FBNeo)": (
        ("fbneo-samplerate", "44100"), ("fbneo-sample-interpolation", "4-point 3rd order"),
        ("fbneo-fm-interpolation", "4-point 3rd order"), ("fbneo-frameskip-type", "disabled"),
        ("fbneo-fixed-frameskip", "0"), ("fbneo-cpu-speed-adjust", "100%"), ("fbneo-lowpass-filter", "disabled")),
}
RA_SKIP_DIRS = {"cores", "assets", "shaders", "overlays", "playlists", "thumbnails", "database", "saves", "states",
                "cheats", "filters", "autoconfig", "system", "downloads", "logs", "screenshots", "records"}


def _ra_cfg_files(ctx):
    found = []
    det = (ctx.ra or {}).get("cfg") if hasattr(ctx, "ra") else None
    if det and os.path.isfile(ctx.full(det)):
        found.append(os.path.realpath(ctx.full(det)))
    for r in RA_ROOTS:
        top = ctx.full(r)
        if not os.path.isdir(top):
            continue
        base = top.rstrip(os.sep).count(os.sep)
        for d, dirs, files in os.walk(top):
            if d.count(os.sep) - base >= 4:
                dirs[:] = []
            dirs[:] = [x for x in dirs if x not in RA_SKIP_DIRS and not os.path.islink(os.path.join(d, x))]
            if "retroarch.cfg" in files:
                found.append(os.path.realpath(os.path.join(d, "retroarch.cfg")))
    out = []
    for f in found:
        if f not in out:
            out.append(f)
    return out


def _ra_override_dir(ctx, cfg):
    try:
        text = _read_text(cfg)
    except OSError:
        return None
    m = re.search(r'^\s*rgui_config_directory\s*=\s*"([^"]*)"', text, re.M)
    v = m.group(1).strip() if m else ""
    if not v or v.lower() == "default":
        return os.path.join(os.path.dirname(cfg), "config")
    if v.startswith(":"):
        return os.path.join(os.path.dirname(cfg), v[1:].lstrip("/"))
    if v.startswith("~"):
        return None                                   # home of another user: left alone
    return ctx.full(v) if os.path.isabs(v) else os.path.join(os.path.dirname(cfg), v)


def _ra_tune_plan(ctx, names):
    """File changes adding RA_TUNE to the core override of each library name in ``names``."""
    plans = []
    for cfg in _ra_cfg_files(ctx):
        odir = _ra_override_dir(ctx, cfg)
        if not odir:
            continue
        for n in sorted(names):
            if not n or "/" in n or n in (".", ".."):
                continue
            for ext, pairs, note in ((".cfg", RA_TUNE, "lower input lag for this core only"),
                                     (".opt", RA_CORE_OPTS.get(n, ()), "core options for handhelds (muOS values)")):
                if not pairs:
                    continue
                target = os.path.join(odir, n, n + ext)
                old = _read_text(target) if os.path.isfile(target) else ""
                have = set(re.findall(r'^\s*([A-Za-z0-9_.-]+)\s*=', old, re.M))
                add = ["%s = \"%s\"" % (k, v) for k, v in pairs if k not in have]
                if not add:
                    continue
                # .opt files are rewritten by RetroArch with key = "value" lines only: no comment line there
                head = "" if old or ext == ".opt" else "# PixelTether: %s (remove the file to undo)\n" % note
                new = old + ("" if not old or old.endswith("\n") else "\n") + head + "\n".join(add) + "\n"
                plans.append({"type": "file", "target": target, "new": _enc(new), "mode": 0o644, "core_name": n})
    return plans


def _ra_tune_apply(ctx, txn, man, names):
    done = []
    try:
        plans = _ra_tune_plan(ctx, names)
    except Exception as e:                          # never fails the install
        ctx.log("RetroArch overrides skipped: %s" % e)
        return done
    for i, ch in enumerate(plans):
        try:
            rec = _apply_change(ctx, txn, ch, "ra-tune", i)
        except (CoreError, OSError) as e:
            ctx.log("RetroArch override %s skipped: %s" % (ch["target"], getattr(e, "detail", None) or e))
            continue
        rec["core_name"] = ch["core_name"]
        man.setdefault("ra_tuning", []).append(rec)
        done.append(rec["target"])
    return done


def _ra_tune_undo(ctx, man, names):
    keep, undone = [], []
    for rec in man.get("ra_tuning", []):
        if rec.get("core_name") not in names:
            keep.append(rec)
            continue
        try:
            _restore_change(ctx, rec)
            undone.append(rec["target"])
        except (CoreError, OSError) as e:          # edited by the user since: theirs now
            ctx.log("RetroArch override %s kept: %s" % (rec["target"], getattr(e, "detail", None) or e))
    man["ra_tuning"] = keep
    return undone


# ============================================================ default adapters
def _read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def _enc(text):
    return text.encode("utf-8", "surrogateescape")


def _core_file_path(ctx, spec):
    return ctx.core_dir_lex(spec).rstrip("/") + "/" + spec["file"]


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


MUOS_PICKLES = ("/opt/muos/frontend/module/muxretro",       # 2612
                "/opt/muos/frontend/muxretro", "/opt/muos/script/launch/mu-general.sh")
# Where muOS keeps the user's per-folder / per-game choices (core.cfg, <game>.cfg next to .gov/.con/.rac). READ ONLY:
# PixelTether never writes, moves or deletes anything in there.
MUOS_CONTENT_DIR = "/opt/muos/share/info/content"


def muos_assignments(ctx, keys):
    """muOS core assignments (paths under info/content, without .cfg) that name one of our cores. Never writes."""
    top = ctx.full(MUOS_CONTENT_DIR)
    if ctx.fw.get("id") != "muos" or not keys or not os.path.isdir(top):
        return []
    files = {CORES[k]["file"] for k in keys}
    names = {_muos_key(CORES[k]) for k in keys}
    out = []
    for base, _dirs, fns in os.walk(top):
        for fn in sorted(fns):
            p = os.path.join(base, fn)
            if not fn.endswith(".cfg") or os.path.islink(p):
                continue
            try:
                with open(p, errors="replace") as f:
                    lines = [x.strip() for x in f.read(1 << 16).splitlines()]
            except OSError:
                continue
            if any(x in files or re.sub(r"^(mu|lr)-", "", x.lower()) in names for x in lines):
                out.append(os.path.relpath(p, top)[:-4])
    return sorted(out)


def muos_has_pickles(ctx):
    """muOS 2606+ ships its own libretro frontend (Pickles, launch/mu-general.sh -> frontend/muxretro)."""
    return ctx.fw.get("id") == "muos" and any(os.path.exists(ctx.full(p)) for p in MUOS_PICKLES)


def _retire_muos_overrides(ctx):
    """Remove the per-folder override scripts older versions wrote on muOS (they force RetroArch) once the firmware
    has Pickles. Only our own unmodified records are undone; a script the user edited stays. Never fails install."""
    if not muos_has_pickles(ctx):
        return []
    man = ctx.manifest()
    names = [s for s, d in sorted(man["defaults"].items()) if d.get("adapter") == "muos"]
    done = []
    for s in names:
        try:
            done += cmd_restore(ctx, s)["restored"]
        except CoreError as e:
            ctx.log("muOS override %s kept: %s %s" % (s, e.key, e.detail or ""))
    if done:
        ctx.log("muOS Pickles: retired override scripts %s" % ", ".join(done))
    return done


class MuosAdapter(Adapter):
    name = "muos"
    verified_source = True
    notes = "per-ROM-folder override script (override dir, lr-general.sh: verified); folder names unverified"

    def check(self, ctx):
        da = ctx.fw["default_assign"]
        if not os.path.isfile(ctx.full(da["launcher"])):
            raise _unsupported("launcher missing")
        if muos_has_pickles(ctx):
            # muOS 2606+: the override script is a copy of lr-general.sh, so it would force RetroArch even when the
            # user picked Pickles. The user chooses the PixelTether core in muOS' own core assignment instead.
            raise _unsupported("muOS Pickles: choose the PixelTether core in muOS core assignment")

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
            os.path.join(os.path.realpath(ctx.full(ctx.core_dir_lex(spec))), spec["file"]))
        shadow = []
        if rom:       # per-game cfg (docs/COMPATIBILITY.md: info/content/<dir>/<stem>.cfg, unverified)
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


def _es_find_all(text, sysname):
    """Every <system> block named ``sysname`` (dArkOS lists two named "snes": SuFami Turbo, then the real SNES)."""
    out = []
    for m in _SYS_RE.finditer(text):
        n = re.search(r"<name>\s*([^<]*?)\s*</name>", m.group(0))
        if n and n.group(1).lower() == sysname:
            out.append(m)
    return out


def _es_pick(text, sysname):
    """The block to use: the only one, or among several the one whose <path> ends in /<sysname>/ (case-insensitive),
    else the first."""
    found = _es_find_all(text, sysname)
    if len(found) > 1:
        for m in found:
            p = re.search(r"<path>\s*([^<]*?)\s*</path>", m.group(0))
            if p and (p.group(1).rstrip("/") + "/").lower().endswith("/%s/" % sysname.lower()):
                return m
    return found[0] if found else None


def _es_find(text, sysname):
    return _es_pick(text, sysname)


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
                data["default_core_name"] = CORES[key]["label"]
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
            so = os.path.join(os.path.realpath(ctx.full(ctx.core_dir_lex(spec))), spec["file"])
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

    @staticmethod
    def _emulator(ctx):
        """Value of <system>.emulator: ROCKNIX/UnofficialOS/AmberELEC name the RetroArch emulator "retroarch"
        (runemu.sh/runemu.py `case ${EMULATOR} in retroarch`), Batocera/Knulli "libretro"."""
        return ctx.fw["default_assign"].get("emulator") or "libretro"

    def plan(self, ctx, system, key, spec, rom):
        if system not in SYSTEM_CORE:
            raise CoreError("msg.core_system_mismatch", system)
        cfg = self._cfg(ctx)
        ntext, keys, added = _kv_edit(_read_text(cfg), {"%s.emulator" % system: self._emulator(ctx),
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
        ok = bool(emu) and emu[-1][1] == self._emulator(ctx) and bool(core) and core[-1][1] == spec["short"]
        reg = registrar_for(ctx)
        if ok and reg is not None:          # the frontend ignores a <system>.core that is not in its core list
            ok = reg.verify(ctx, system, [key])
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


# ===================================================== registration (selectable in the frontend)
# Installing the .so makes a core LOADABLE (RetroArch "Load core", -L path). To make it SELECTABLE in the
# firmware's own game menu, the frontend needs a core entry. Only user-writable files are written, each with
# a backup and an undo record in manifest["registrations"]; uninstall removes them again. Never system files.
#   es_overlay     ROCKNIX / UnofficialOS / AmberELEC (and Knulli, not reachable): es_systems_pixeltether_<system>.cfg
#                  in the user ES dir. ES-next SystemData::loadAdditionnalConfig REPLACES each tag of a same-named
#                  system with the one in the file, so the file carries the system's full <emulators> block (copied
#                  from the effective es_systems.cfg) plus our <core>. (Unverified on a device.)
#   muos_manifest  muOS: user system definition <store>/info/manifest/core/<namespace>/<system>.json replaces the
#                  image's definition of that system (script/var/manifest.sh); it is a copy of it with one extra
#                  libretro entry cloned from the stock gpSP/Gambatte entry. (Schema read from frontend coredb.c.)
REG_UNSUPPORTED = "msg.core_register_unsupported"


def _reg_unsupported(why):
    return CoreError(REG_UNSUPPORTED, why)


class Registrar:
    name = ""
    reverify = False          # True: a plan is never skipped because the manifest remembers it (the file is the truth)

    def merged(self, prev, p, recs):
        """(cores, changes) to record for plan ``p`` applied as ``recs`` when the manifest already holds ``prev``."""
        return p["cores"], recs

    def plan(self, ctx, keys, man):
        """[{name, cores, changes}] for the systems that list one of ``keys``; raises CoreError(REG_UNSUPPORTED)."""
        raise NotImplementedError

    def verify(self, ctx, name, cores):
        raise NotImplementedError

    def support(self, ctx):
        """(supported, reason) without planning writes."""
        try:
            self.plan(ctx, sorted(CORES), {"registrations": {}})
            return True, None
        except CoreError as e:
            return False, e.detail or e.key


class EsOverlayRegistrar(Registrar):
    name = "es_overlay"
    TEMPLATE = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!-- Generated by PixelTether: adds the PixelTether core to this system\'s emulator list.\n'
                '     Remove it from the PixelTether menu (Uninstall cores), or delete this file. -->\n'
                '<systemList>\n  <system>\n    <name>%s</name>\n    %s\n  </system>\n</systemList>\n')

    def _user_dir(self, ctx):
        return ctx.full(ctx.core_install().get("es_user_dir") or "/nonexistent")

    def _target(self, ctx, system):
        return os.path.join(self._user_dir(ctx), "es_systems_pixeltether_%s.cfg" % system)

    def _texts(self, ctx):
        ci = ctx.core_install()
        base = next((ctx.full(p) for p in ci.get("es_base", []) if os.path.isfile(ctx.full(p))), None)
        if not base:
            raise _reg_unsupported("es_systems.cfg not found")
        texts = [_read_text(base)]
        ud = self._user_dir(ctx)
        if os.path.isdir(ud):             # other user es_systems_*.cfg files are merged later: they win
            for fn in sorted(os.listdir(ud)):
                p = os.path.join(ud, fn)
                if (fn.startswith("es_systems_") and fn.endswith(".cfg") and not fn.startswith("es_systems_pixeltether_")
                        and os.path.isfile(p) and os.path.realpath(p) != os.path.realpath(base)):
                    texts.append(_read_text(p))
        return texts

    @staticmethod
    def _add_core(emus, emulator, short):
        if re.search(r"<core(\s[^>]*)?>\s*%s\s*</core>" % re.escape(short), emus):
            return emus
        m = re.search(r'<emulator\s+name="%s"[^>]*>' % re.escape(emulator), emus)
        if not m:
            raise _reg_unsupported('emulator "%s" not in the system definition' % emulator)
        end = emus.find("</emulator>", m.end())
        if end < 0:
            raise _reg_unsupported("malformed <emulator>")
        cm = re.search(r"<cores>", emus[m.end():end])
        pos = m.end() + cm.end() if cm else m.end()
        return emus[:pos] + "\n          <core>%s</core>" % short + emus[pos:]

    def plan(self, ctx, keys, man):
        ci = ctx.core_install()
        emulator = ci.get("emulator") or "retroarch"
        texts = self._texts(ctx)
        systems = {}
        for k in keys:
            for s in CORES[k]["systems"]:
                systems.setdefault(s, []).append(k)
        out, skipped = [], []
        for system, ks in sorted(systems.items()):
            emus = None
            for t in texts:                                  # later definitions replace earlier ones
                m = _es_find(t, system)
                e = re.search(r"<emulators>.*?</emulators>", m.group(0), re.S) if m else None
                if e:
                    emus = e.group(0)
            if emus is None:
                skipped.append(system)
                continue
            for k in ks:
                emus = self._add_core(emus, emulator, CORES[k]["short"])
            content = self.TEMPLATE % (system, emus)
            out.append({"name": system, "cores": ks, "changes": [
                {"type": "file", "target": self._target(ctx, system), "new": _enc(content), "mode": 0o644}]})
        if not out:
            raise _reg_unsupported("no gba/gb/gbc system with <emulators> in es_systems.cfg (%s)" % ", ".join(skipped))
        return out

    def verify(self, ctx, name, cores):
        try:
            txt = _read_text(self._target(ctx, name))
        except OSError:
            return False
        return all(re.search(r"<core(\s[^>]*)?>\s*%s\s*</core>" % re.escape(CORES[k]["short"]), txt) for k in cores)


def _muos_key(spec):
    """muOS core list key for one of our cores: lowercase like every stock key ("gpsp", "genesis plus gx"); muOS
    builds the launch name from it (content cfg "mu-<key>"), so "PixelTether Link (gpSP)" never launched (field,
    muOS 2606). The display name stays the label."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+ -]", " ", spec["label"].lower())).strip()


def _muos_put(lr, spec, src_ent):
    """Put our entry under _muos_key in ``lr``; an older entry of ours under another key (the label) is moved.
    Under its key already, only the name shown may change: the key is what the player's folders point at.
    Returns True when ``lr`` changed."""
    want, f, title = _muos_key(spec), spec["file"], spec.get("title") or spec["label"]
    mine = [kk for kk, v in lr.items() if isinstance(v, dict) and v.get("core") == f]
    if mine == [want]:
        if lr[want].get("name") == title:
            return False
        lr[want]["name"] = title
        return True
    ent = copy.deepcopy(lr[mine[0]] if mine else src_ent)
    for kk in mine:
        del lr[kk]
    ent["name"], ent["core"] = title, f
    ent.pop("extra", None)
    lr[want] = ent
    return True


class MuosManifestRegistrar(Registrar):
    name = "muos_manifest"
    reverify = True
    SINGLE_NAME = "core.json"

    @staticmethod
    def _index(base, user):
        """system key -> (path, namespace, is_user); user definitions win (manifest.sh CORE_MANIFEST_FILE)."""
        idx = {}
        for top, is_user in ((base, False), (user, True)):
            if not os.path.isdir(top):
                continue
            for ns in sorted(os.listdir(top)):
                d = os.path.join(top, ns)
                if not os.path.isdir(d):
                    continue
                for fn in sorted(os.listdir(d)):
                    if fn.endswith(".json") and not fn.startswith("."):
                        key = fn[:-5]
                        if is_user or key not in idx:
                            idx[key] = (os.path.join(d, fn), ns, is_user)
        return idx

    @classmethod
    def _iter_systems(cls, node, path=()):
        """Yield (key_path_tuple, system_dict) for every system definition (dict with a 'libretro' dict)
        inside a single-file core.json (supports flat {system: {...}}, namespaced {ns: {system: {...}}},
        or wrapped {systems: {...}} layouts)."""
        if not isinstance(node, dict):
            return
        if isinstance(node.get("libretro"), dict):
            yield path, node
            return
        for k in sorted(node):
            v = node[k]
            if isinstance(v, dict):
                for item in cls._iter_systems(v, path + (k,)):
                    yield item

    def _dirs(self, ctx):
        ci = ctx.core_install()
        return ctx.full(ci["manifest_base"]), ctx.full(ci["manifest_user"])

    def _file_paths(self, ctx):
        ci = ctx.core_install()
        base_f = ci.get("manifest_file_base") or (ci["manifest_base"].rstrip("/") + ".json")
        user_f = ci.get("manifest_file_user") or (ci["manifest_user"].rstrip("/") + ".json")
        return ctx.full(base_f), ctx.full(user_f)

    def _single_source(self, ctx):
        """muOS 2606 keeps every system in one core.json (user file first, then stock). Before it, and again from
        2612 on, there is one JSON per system: a user core.json left over from 2606 is not read by those."""
        base_f, user_f = self._file_paths(ctx)
        stock_single = os.path.isfile(base_f)
        if os.path.isfile(user_f) and (stock_single or not self._index(self._dirs(ctx)[0], "")):
            return user_f, True
        if stock_single:
            return base_f, False
        return None, False

    def _plan_single(self, ctx, keys, src):
        _base_f, user_f = self._file_paths(ctx)
        try:
            data = json.loads(_read_text(src))
        except (OSError, ValueError):
            raise _reg_unsupported("invalid core manifest: %s" % src)
        if not isinstance(data, dict):
            raise _reg_unsupported("invalid core manifest: %s" % src)
        added, hit_cores, already = [], set(), False
        for path, sysdef in self._iter_systems(data):
            lr = sysdef.get("libretro")
            if not isinstance(lr, dict):
                continue
            for k in keys:
                spec = CORES[k]
                stock = spec.get("stock")
                if not stock:
                    continue
                src_ent = next((v for v in lr.values() if isinstance(v, dict) and v.get("core") == stock), None)
                if src_ent is None:
                    continue
                if not _muos_put(lr, spec, src_ent):
                    already = True
                    continue
                added.append([k, list(path), _muos_key(spec), spec["file"]])
                hit_cores.add(k)
        if not added and not already:
            raise _reg_unsupported("no system definition lists a matching stock core in %s" % src)
        if not added:
            return []
        return [{"name": self.SINGLE_NAME, "cores": sorted(hit_cores), "changes": [
            {"type": "muos_core_json", "target": user_f, "mode": 0o644,
             "new": _enc(json.dumps(data, indent=4, ensure_ascii=False) + "\n"), "added": added}]}]

    def plan(self, ctx, keys, man):
        src, _is_user = self._single_source(ctx)
        if src is not None:
            return self._plan_single(ctx, keys, src)
        base, user = self._dirs(ctx)
        if not os.path.isdir(base):
            raise _reg_unsupported("core manifest dir missing: %s" % base)
        out, already = [], False
        for sysname, (path, ns, is_user) in sorted(self._index(base, user).items()):
            try:
                data = json.loads(_read_text(path))
            except ValueError:
                continue
            lr = data.get("libretro") if isinstance(data, dict) else None
            if not isinstance(lr, dict):
                continue
            hit = []
            for k in keys:
                spec = CORES[k]
                if not spec.get("stock"):
                    continue
                src_ent = next((v for v in lr.values() if isinstance(v, dict) and v.get("core") == spec["stock"]), None)
                if src_ent is None:
                    continue
                if not _muos_put(lr, spec, src_ent):
                    already = True
                    continue
                hit.append(k)
            if hit:
                target = os.path.join(user, ns, sysname + ".json")
                out.append({"name": sysname, "cores": hit, "changes": [
                    {"type": "file", "target": target, "mode": 0o644,
                     "new": _enc(json.dumps(data, indent=4, ensure_ascii=False) + "\n")}]})
        if not out and not already:
            raise _reg_unsupported("no system definition lists the stock gpSP/Gambatte core in %s" % base)
        return out

    def merged(self, prev, p, recs):
        if p["name"] != self.SINGLE_NAME or not prev.get("changes") or not recs:
            return p["cores"], recs
        prev_rec = dict(prev["changes"][0])
        new_rec = recs[0]
        new_keys = {(a[0], tuple(a[1]), a[2]) for a in new_rec.get("added", [])}
        old_added = [a for a in prev_rec.get("added", []) if (a[0], tuple(a[1]), a[2]) not in new_keys]
        prev_rec["added"] = old_added + list(new_rec.get("added", []))
        prev_rec["sha_after"] = new_rec["sha_after"]
        return sorted(set(prev.get("cores", [])) | set(p["cores"])), [prev_rec]

    def verify(self, ctx, name, cores):
        if name == self.SINGLE_NAME:
            _base_f, user_f = self._file_paths(ctx)
            if not os.path.isfile(user_f):
                return False
            try:
                data = json.loads(_read_text(user_f))
            except (OSError, ValueError):
                return False
            if not isinstance(data, dict):
                return False
            lrs = [sysdef["libretro"] for _p, sysdef in self._iter_systems(data)
                   if isinstance(sysdef.get("libretro"), dict)]
            return all(any(isinstance(lr.get(_muos_key(CORES[k])), dict)
                           and lr[_muos_key(CORES[k])].get("core") == CORES[k]["file"]
                           for lr in lrs) for k in cores)
        base, user = self._dirs(ctx)
        ent = self._index(base, user).get(name)
        if not ent or not ent[2]:
            return False
        try:
            lr = json.loads(_read_text(ent[0])).get("libretro", {})
        except (OSError, ValueError, AttributeError):
            return False
        return all(isinstance(lr.get(_muos_key(CORES[k])), dict) and lr[_muos_key(CORES[k])].get("core") == CORES[k]["file"]
                   for k in cores)

    def unregister(self, ctx, txn, reg, keys):
        """Uninstall. One JSON per system: the file goes back to what it was when nobody changed it since; otherwise it
        stays and _muos_sweep takes only our entries out of it.
        Single-file core.json uninstall: remove ONLY our entries for ``keys``. When all of our
        entries are gone, restore the pre-existing user file byte-identical (or unlink it if we created
        it and no user edits remain)."""
        base_f, _user_f = self._file_paths(ctx)
        per_system = [r for r in reg.get("changes", []) if r.get("type") == "file"]
        if per_system:
            reg["cores"] = [c for c in reg.get("cores", []) if c not in keys]
            for rec in per_system if not reg["cores"] else []:
                target = os.path.join(ctx.root, rec["target"])
                bak = os.path.join(ctx.backups, rec.get("backup") or "")
                if not os.path.isfile(target) or _sha256(target) != rec["sha_after"] or (
                        rec.get("existed") and (not os.path.isfile(bak) or _sha256(bak) != rec["orig_sha256"])):
                    continue
                snap = _snap(ctx, target, "reg-" + self.name)
                txn.cleanup(snap)
                txn.undo({"op": "restore", "target": target, "backup": snap, "mode": rec.get("mode")})
                _restore_change(ctx, rec)
            return
        for rec in list(reg.get("changes", [])):
            if rec.get("type") != "muos_core_json":
                continue
            target = os.path.join(ctx.root, rec["target"])
            to_remove = [a for a in rec.get("added", []) if a[0] in keys]
            remaining_added = [a for a in rec.get("added", []) if a[0] not in keys]
            remaining_cores = [c for c in reg.get("cores", []) if c not in keys]
            if os.path.isfile(target):
                snap = _snap(ctx, target, "reg-" + self.name)
                txn.cleanup(snap)
                txn.undo({"op": "restore", "target": target, "backup": snap, "mode": rec.get("mode")})
                unchanged = _sha256(target) == rec.get("sha_after")
                if not remaining_added and not remaining_cores and unchanged:
                    if rec.get("existed"):
                        bak = os.path.join(ctx.backups, rec["backup"] or "")
                        if not os.path.isfile(bak) or _sha256(bak) != rec.get("orig_sha256"):
                            raise CoreError("msg.backup_missing")
                        with open(bak, "rb") as f:
                            _atomic_write(target, f.read(), rec.get("mode"))
                    else:
                        os.unlink(target)
                else:
                    try:
                        data = json.loads(_read_text(target))
                    except (OSError, ValueError):
                        if not ctx.force:
                            raise CoreError("msg.default_modified", rec["target"])
                        data = None
                    if isinstance(data, dict):
                        for a in to_remove:
                            node = data
                            for seg in a[1]:
                                node = node.get(seg) if isinstance(node, dict) else None
                            lr = node.get("libretro") if isinstance(node, dict) else None
                            if isinstance(lr, dict):
                                lbl, core_file = a[2], a[3]
                                if isinstance(lr.get(lbl), dict) and lr[lbl].get("core") == core_file:
                                    del lr[lbl]
                                else:
                                    for k2 in [k2 for k2, v2 in lr.items()
                                               if isinstance(v2, dict) and v2.get("core") == core_file]:
                                        del lr[k2]
                        drop_created = False
                        if not remaining_added and not remaining_cores and not rec.get("existed"):
                            try:
                                stock = json.loads(_read_text(base_f)) if os.path.isfile(base_f) else None
                                drop_created = stock is not None and data == stock
                            except (OSError, ValueError):
                                drop_created = False
                        if drop_created:
                            os.unlink(target)
                        else:
                            new_bytes = _enc(json.dumps(data, indent=4, ensure_ascii=False) + "\n")
                            _atomic_write(target, new_bytes, rec.get("mode"))
                            rec["sha_after"] = _sha_bytes(new_bytes)
            rec["added"] = remaining_added
        reg["changes"] = [r for r in reg.get("changes", []) if r.get("added")]
        reg["cores"] = [c for c in reg.get("cores", []) if c not in keys]


def _es_ra_cores(blk):
    """(start, end) of the inside of <cores> of the <emulator name="retroarch"> in a <system> block, else None
    (retroarch32 and the other emulators are never touched)."""
    em = re.search(r'<emulator\s+name="retroarch"[^>]*>', blk)
    end = blk.find("</emulator>", em.end()) if em else -1
    if end < 0:
        return None
    cm = re.search(r"<cores>", blk[em.end():end])
    if not cm:
        return None
    a = em.end() + cm.end()
    b = blk.find("</cores>", a, end)
    return (a, b) if b >= 0 else None


def _es_listed(inner, short):
    return re.search(r"<core(\s[^>]*)?>\s*%s\s*</core>" % re.escape(short), inner) is not None


def _es_unlist(text, system, short, inserted):
    """``text`` without the <core>short</core> line we added to the retroarch list of ``system`` (nothing else)."""
    m = _es_find(text, system)
    span = _es_ra_cores(m.group(0)) if m else None
    if not span:
        return text
    blk = m.group(0)
    inner = blk[span[0]:span[1]]
    if inserted and inserted in inner:
        inner = inner.replace(inserted, "", 1)
    else:                                  # re-indented since: still our line by name
        inner = re.sub(r"\r?\n[ \t]*<core(?:\s[^>]*)?>\s*%s\s*</core>" % re.escape(short), "", inner, count=1)
    return text[:m.start()] + blk[:span[0]] + inner + blk[span[1]:] + text[m.end():]


class EsSystemsCfgRegistrar(Registrar):
    """ArkOS / dArkOS: our <core> as the LAST entry of the <emulator name="retroarch"> list of each system in the
    es_systems.cfg EmulationStation reads (the same file choice as EsAdapter), so it is selectable. One "file"-like
    change for the whole file, journaled like the others. Undo removes only our lines from the CURRENT file."""
    name = "es_systems_cfg"
    reverify = True

    def _cfg(self, ctx):
        try:
            return ADAPTERS["es_systems"]._cfg(ctx)
        except CoreError as e:
            raise _reg_unsupported(e.detail or e.key)

    def plan(self, ctx, keys, man):
        cfg = self._cfg(ctx)
        text = _read_text(cfg)
        added, covered = [], set()
        for k in keys:
            short = CORES[k]["short"]
            for system in CORES[k]["systems"]:
                m = _es_find(text, system)
                span = _es_ra_cores(m.group(0)) if m else None
                if not span:
                    continue
                covered.add(k)
                blk = m.group(0)
                inner = blk[span[0]:span[1]]
                if _es_listed(inner, short):
                    continue
                last = inner.rfind("</core>")
                if last >= 0:                      # after the last entry, same indent / line ending
                    pos = span[0] + last + len("</core>")
                    ls = blk.rfind("\n", 0, span[0] + last) + 1
                    indent = re.match(r"[ \t]*", blk[ls:]).group(0)
                    sep = "\r\n" if blk[max(ls - 2, 0):ls] == "\r\n" else "\n"
                else:
                    pos = span[0]
                    ls = blk.rfind("\n", 0, span[0]) + 1
                    indent = re.match(r"[ \t]*", blk[ls:]).group(0) + "  "
                    sep = "\r\n" if blk[max(ls - 2, 0):ls] == "\r\n" else "\n"
                ins = "%s%s<core>%s</core>" % (sep, indent, short)
                text = text[:m.start()] + blk[:pos] + ins + blk[pos:] + text[m.end():]
                added.append([k, system, short, ins])
        if not covered:
            raise _reg_unsupported("no system with a retroarch <cores> list in %s" % cfg)
        if not added:
            return []
        return [{"name": self.name, "cores": sorted({a[0] for a in added}), "changes": [
            {"type": "es_cores", "target": cfg, "new": _enc(text), "added": added, "mode": None}]}]

    def merged(self, prev, p, recs):
        new = {(a[0], a[1], a[2]) for r in recs for a in r.get("added", [])}
        old = []
        for r in prev.get("changes", []):         # entries re-added now (the file was rewritten meanwhile) are replaced
            r = dict(r, added=[a for a in r.get("added", []) if (a[0], a[1], a[2]) not in new])
            if r["added"]:
                old.append(r)
        return sorted(set(prev.get("cores", [])) | set(p["cores"])), old + recs

    def verify(self, ctx, name, cores):
        try:
            text = _read_text(self._cfg(ctx))
        except (OSError, CoreError):
            return False
        hit = False
        for k in cores:
            for system in CORES[k]["systems"]:
                m = _es_find(text, system)
                span = _es_ra_cores(m.group(0)) if m else None
                if not span:
                    continue
                hit = True
                if not _es_listed(m.group(0)[span[0]:span[1]], CORES[k]["short"]):
                    return False
        return hit

    def unregister(self, ctx, txn, reg, keys):
        """Remove only our lines of ``keys`` from the current file(s); forget them in the record ``reg``."""
        by = {}
        for rec in reg["changes"]:
            for a in rec.get("added", []):
                if a[0] in keys:
                    by.setdefault((rec["target"], rec.get("mode")), []).append(a)
        for (rel, mode), items in sorted(by.items(), key=lambda x: x[0][0]):
            target = os.path.join(ctx.root, rel)
            if not os.path.isfile(target):
                continue
            snap = _snap(ctx, target, "reg-" + self.name)
            txn.cleanup(snap)
            txn.undo({"op": "restore", "target": target, "backup": snap, "mode": mode})
            text = _read_text(target)
            for a in items:
                text = _es_unlist(text, a[1], a[2], a[3])
            _atomic_write(target, _enc(text), mode)
        for rec in reg["changes"]:
            rec["added"] = [a for a in rec.get("added", []) if a[0] not in keys]
        reg["changes"] = [r for r in reg["changes"] if r["added"]]
        reg["cores"] = [c for c in reg.get("cores", []) if c not in keys]


REGISTRARS = {"es_overlay": EsOverlayRegistrar(), "muos_manifest": MuosManifestRegistrar(),
              "es_systems_cfg": EsSystemsCfgRegistrar()}


def _muos_sweep(ctx, keys):
    """Take our entries for ``keys`` out of every user core definition of muOS, whoever wrote the file (muOS itself
    splits a 2606 core.json into one file per system when it is updated). Nothing else in them changes; a file that
    then says the same as the image's goes away, so that system follows muOS updates again. Returns the systems."""
    reg = MuosManifestRegistrar()
    base, user = reg._dirs(ctx)
    base_f, user_f = reg._file_paths(ctx)
    files = {CORES[k]["file"] for k in keys}
    stock = {k: v[0] for k, v in reg._index(base, "").items()}
    todo = [(k, v[0], stock.get(k)) for k, v in sorted(reg._index("", user).items())]
    if os.path.isfile(user_f):
        todo.append((reg.SINGLE_NAME, user_f, base_f))
    done = []
    txn = Txn(ctx)
    try:
        for name, path, ref in todo:
            try:
                data = json.loads(_read_text(path))
                ref_data = json.loads(_read_text(ref)) if ref and os.path.isfile(ref) else None
            except (OSError, ValueError):
                continue
            ref_sys = dict(reg._iter_systems(ref_data)) if ref_data is not None else {}
            hit = False
            for where, sysdef in list(reg._iter_systems(data)):
                lr = sysdef["libretro"]
                gone = [kk for kk, v in lr.items() if isinstance(v, dict) and v.get("core") in files]
                for kk in gone:
                    del lr[kk]
                    hit = True
                if gone and sysdef.get("default") in gone:      # never leave a default without its core
                    was = (ref_sys.get(where) or {}).get("default")
                    sysdef["default"] = was if was in lr or not lr else sorted(lr)[0]
            if not hit:
                continue
            if os.path.islink(path):
                ctx.log("muOS definition %s is a link: left as it is" % path)
                continue
            snap = _snap(ctx, path, "reg-sweep")
            mode = os.stat(path).st_mode & 0o777
            txn.cleanup(snap)
            txn.undo({"op": "restore", "target": path, "backup": snap, "mode": mode})
            if ref_data is not None and data == ref_data:
                os.unlink(path)
            else:
                _atomic_write(path, _enc(json.dumps(data, indent=4, ensure_ascii=False) + "\n"), mode)
            done.append(name)
        txn.commit()
    except BaseException:
        txn.rollback()
        raise
    return done


def registrar_for(ctx):
    return REGISTRARS.get(ctx.core_install().get("register"))


def _plan_registrations(ctx, keys, man):
    """Plan + pre-check every registration write (read-only/authorization) before anything is touched.
    Returns (plans, warnings). NeedsAuth propagates (nothing written yet)."""
    reg = registrar_for(ctx)
    if reg is None:
        return [], []
    try:
        plans = [p for p in reg.plan(ctx, keys, man)
                 if reg.reverify or not (man["registrations"].get(p["name"]) and
                                         set(p["cores"]) <= set(man["registrations"][p["name"]].get("cores", [])))]
        for p in plans:
            for ch in p["changes"]:
                _target_ok(ctx, ch["target"])
    except CoreError as e:
        if e.key not in (REG_UNSUPPORTED, "msg.auto_default_unsupported", "msg.core_dir_escape"):
            raise
        ctx.log("registration skipped: %s %s" % (e.key, e.detail))
        return [], [REG_UNSUPPORTED]
    return plans, []


def _apply_registrations(ctx, txn, man, plans):
    reg = registrar_for(ctx)
    names = []
    for p in plans:
        recs = [_apply_change(ctx, txn, ch, "reg-" + p["name"], i) for i, ch in enumerate(p["changes"])]
        prev = man["registrations"].get(p["name"])
        cores, recs = reg.merged(prev, p, recs) if prev else (p["cores"], recs)
        man["registrations"][p["name"]] = {"adapter": reg.name, "cores": cores, "changes": recs,
                                           "created": int(time.time())}
        if not reg.verify(ctx, p["name"], p["cores"]):
            raise CoreError("msg.core_install_failed", "registration verification failed: %s" % p["name"])
        names.append(p["name"])
    return names


def _unregister(ctx, man, keys, drop_hook=True):
    """Undo (and forget) every registration that mentions one of ``keys``. Refuses if the user edited the file.
    The boot hook serves every core, so it goes only with the last one (``drop_hook``)."""
    names = [n for n, r in sorted(man["registrations"].items()) if set(r.get("cores", [])) & set(keys)
             and (n != "boot_overlay" or drop_hook)]
    if not names:
        return []
    txn = Txn(ctx)
    try:
        for n in names:
            reg = man["registrations"][n]
            if reg.get("adapter") in (EsSystemsCfgRegistrar.name, MuosManifestRegistrar.name):
                REGISTRARS[reg["adapter"]].unregister(ctx, txn, reg, set(keys))
                if not reg["cores"]:
                    del man["registrations"][n]
                continue
            for rec in reversed(reg["changes"]):
                target = os.path.join(ctx.root, rec["target"])
                snap = _snap(ctx, target, "reg-" + n) if os.path.exists(target) else None
                if snap:
                    txn.cleanup(snap)
                txn.undo({"op": "restore", "target": target, "backup": snap, "mode": rec.get("mode")})
                _restore_change(ctx, rec, ctx.force)
            del man["registrations"][n]
        txn.commit()
    except BaseException:
        txn.rollback()
        raise
    return names


def install_plan(ctx, t=None, err=None):
    """Per-firmware install report for caps/UI: which strategy applies, whether it persists, how cores get selected."""
    ci = ctx.core_install()
    reg = registrar_for(ctx)
    plan = {"strategy": ci.get("strategy"), "can_install": t is not None, "blocker": None, "blocker_detail": None,
            "needs_authorization": None, "target_dir": None, "persist_dir": None, "persistent": None,
            "active_after_reboot": False, "write_via": None, "register": ci.get("register"),
            "register_supported": None, "register_reason": None, "needs_frontend_restart": False,
            "select_via": ci.get("select_via"), "set_default_supported": default_support(ctx)["supported"]}
    if t is not None:
        root_real = os.path.realpath(ctx.root)
        pd = t["persist_real"]
        plan.update({"target_dir": t["cores_lex"],
                     "persist_dir": "/" + os.path.relpath(pd, root_real) if _within(pd, root_real) else pd,
                     "persistent": t["persistent"], "active_after_reboot": t["active_after_reboot"],
                     "write_via": t["write_via"]})
    if ci.get("strategy") == "boot_overlay":
        st = _ovl_state(ctx.root, ctx.mounts())
        try:
            txt = _read_text(ctx.full(OVL_CUSTOM))
        except OSError:
            txt = ""
        plan.update({"boot_hook": OVL_CUSTOM, "boot_hook_present": _block_span(txt) is not None,
                     "overlay_active": len(st["ours"]) == len(OVL_TARGETS)})
    if isinstance(err, CoreError):
        plan["blocker"], plan["blocker_detail"] = err.key, err.detail
    elif isinstance(err, NeedsAuth):
        plan["needs_authorization"] = err.path
    if reg is not None:
        ok, why = reg.support(ctx) if ctx.fw["id"] != "unknown" else (False, None)
        plan["register_supported"], plan["register_reason"] = ok, why
        plan["needs_frontend_restart"] = bool(ok and ci.get("frontend_restart"))
    return plan


# ================================================= boot_overlay (Knulli / Batocera)
# configgen runs `retroarch -L /usr/lib/libretro/<core>_libretro.so` and needs
# /usr/share/libretro/info/<core>_libretro.info; both directories are on the read-only squashfs. So our cores live in
# OVL_SRC (user data, persistent) and a marked block in /userdata/system/custom.sh (S99userservices runs
# `bash /userdata/system/custom.sh start|stop`) mounts a NEW overlay over both directories at boot. The overlay's upper
# and work dirs are on a small tmpfs (/userdata may be exFAT/vfat, which cannot hold an overlay upper). Never a
# remount, never a write into the squashfs. Privileged work is the closed op `cores.py _priv ovl up|down`: it takes no
# paths, only these constants, and the real mount executor refuses any argv that is not exactly one of the three
# shapes built from them. Unverified on a device.
OVL_BEGIN = "# >>> PixelTether cores overlay >>>"
OVL_END = "# <<< PixelTether cores overlay <<<"
OVL_SRC = "/userdata/system/pixeltether/cores"
OVL_RUN = "/run/pixeltether-ovl"
OVL_CUSTOM = "/userdata/system/custom.sh"
OVL_TARGETS = (("lib", "/usr/lib/libretro", ".so"), ("info", "/usr/share/libretro/info", ".info"))
OVL_TMPFS_OPTS = "size=64m,mode=0755"


def _ovl_opts(name, target):
    return "lowerdir=%s,upperdir=%s/upper/%s,workdir=%s/work/%s" % (target, OVL_RUN, name, OVL_RUN, name)


def _is_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _ovl_exec(argv):
    """The ONLY place that runs mount/umount. Accepts exactly: tmpfs on OVL_RUN, overlay on a fixed target with the
    fixed options, umount of a fixed target or OVL_RUN. Anything else (including fake-root paths) is refused."""
    a = list(argv)
    ok = False
    if a == ["mount", "-t", "tmpfs", "-o", OVL_TMPFS_OPTS, "tmpfs", OVL_RUN]:
        ok = True
    for n, t, _ in OVL_TARGETS:
        if a == ["mount", "-t", "overlay", "overlay", "-o", _ovl_opts(n, t), t] or a == ["umount", t]:
            ok = True
    if a == ["umount", OVL_RUN]:
        ok = True
    if not ok:
        raise CoreError("msg.cores_active_after_reboot", "refused mount operation: %s" % " ".join(a))
    r = subprocess.run(a, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, universal_newlines=True)
    if r.returncode != 0:
        raise CoreError("msg.cores_active_after_reboot", "%s: %s" % (" ".join(a), (r.stderr or "").strip()[:200]))


def _ovl_state(root, mounts=None):
    """{'tmpfs': bool, 'ours': [names], 'foreign': [names]} for the fixed targets, from the mount table."""
    mounts = _mounts() if mounts is None else mounts
    run = os.path.realpath(os.path.join(root, OVL_RUN.lstrip("/")))
    st = {"tmpfs": any(m["fstype"] == "tmpfs" and m["mountpoint"] == run for m in mounts), "ours": [], "foreign": []}
    for n, t, _ in OVL_TARGETS:
        tgt = os.path.realpath(os.path.join(root, t.lstrip("/")))
        up = os.path.join(run, "upper", n)
        top = [m for m in mounts if m["mountpoint"] == tgt]
        if top and top[-1]["fstype"] == "overlay":
            ours = ("upperdir=%s" % up) in top[-1]["super_opts"]
            st["ours" if ours else "foreign"].append(n)
    return st


def ovl_apply(op, root="/"):
    """up: tmpfs + upper/work + copy cores + overlay mounts (skips what is already ours). down: unmount only ours."""
    if op not in ("up", "down"):
        raise CoreError("msg.bad_args", "ovl")
    root = os.path.realpath(root)
    p = lambda x: os.path.join(root, x.lstrip("/"))   # noqa: E731
    st = _ovl_state(root)
    res = {"op": op, "mounted": [], "unmounted": [], "skipped": []}
    if op == "down":
        for n, t, _ in reversed(OVL_TARGETS):
            if n in st["ours"]:
                _ovl_exec(["umount", t] if root == "/" else ["umount", p(t)])
                res["unmounted"].append(n)
        st = _ovl_state(root)
        if st["tmpfs"] and not st["ours"]:
            _ovl_exec(["umount", OVL_RUN] if root == "/" else ["umount", p(OVL_RUN)])
        return res
    src = p(OVL_SRC)
    if not os.path.isdir(src):
        raise CoreError("msg.core_not_installed", "no cores in %s" % OVL_SRC)
    run = p(OVL_RUN)
    if not st["tmpfs"]:
        os.makedirs(run, exist_ok=True)
        _ovl_exec(["mount", "-t", "tmpfs", "-o", OVL_TMPFS_OPTS, "tmpfs", OVL_RUN] if root == "/" else
                  ["mount", "-t", "tmpfs", "-o", OVL_TMPFS_OPTS, "tmpfs", run])
    res["refreshed"] = []
    for n, t, ext in OVL_TARGETS:
        if n in st["ours"]:
            res["skipped"].append(n)
            res["refreshed"] += _ovl_sync(src, _ovl_write_dir(root, n, t), ext)
            continue
        if n in st["foreign"]:
            raise CoreError("msg.cores_active_after_reboot", "another overlay is mounted on %s" % t)
        up, wk = os.path.join(run, "upper", n), os.path.join(run, "work", n)
        os.makedirs(up, exist_ok=True)
        os.makedirs(wk, exist_ok=True)
        for fn in os.listdir(up):                       # stale copies of cores uninstalled meanwhile
            if _ours_name(fn):
                os.unlink(os.path.join(up, fn))
        for fn in sorted(os.listdir(src)):
            if not fn.startswith(".") and fn.endswith(ext) and _ours_name(fn):
                shutil.copyfile(os.path.join(src, fn), os.path.join(up, fn))
                os.chmod(os.path.join(up, fn), 0o644)
        opts = _ovl_opts(n, t)
        if root != "/":
            opts = "lowerdir=%s,upperdir=%s,workdir=%s" % (p(t), up, wk)
        _ovl_exec(["mount", "-t", "overlay", "overlay", "-o", opts, t if root == "/" else p(t)])
        res["mounted"].append(n)
    return res


def _ovl_write_dir(root, name, target):
    """Where a refreshed copy is written while our overlay is mounted: through the merged mount (the kernel copies
    it up into the tmpfs upper dir); never into the upper dir behind the mounted overlay's back."""
    return target if root == "/" else os.path.join(root, target.lstrip("/"))


def _ovl_sync(src, merged, ext):
    """Our files in ``merged`` whose sha differs from the persistent copy in ``src``: replaced (tmp + rename in
    the same dir, 0644). Returns the refreshed names. Only our prefixed names are ever written."""
    out = []
    for fn in sorted(os.listdir(src)):
        if not (not fn.startswith(".") and fn.endswith(ext) and _ours_name(fn)):
            continue
        s, d = os.path.join(src, fn), os.path.join(merged, fn)
        want = _sha256(s)
        if os.path.isfile(d) and not os.path.islink(d) and _sha256(d) == want:
            continue
        tmp = os.path.join(merged, ".%s.pt-new%d" % (fn, os.getpid()))
        try:
            shutil.copyfile(s, tmp)
            os.chmod(tmp, 0o644)
            if _sha256(tmp) != want:
                raise CoreError("msg.core_hash_mismatch", fn)
            os.rename(tmp, d)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        out.append(fn)
    return out


def _ovl_request(ctx, op):
    """Run ovl up/down: directly when we are root (ports run as root on Knulli) or on a fake tree, else through the
    broker's closed elevation path (`cores.py _priv ovl <op>`)."""
    if ctx.root != "/" or _is_root():
        return ovl_apply(op, ctx.root)
    argv = _priv_argv(["_priv", "ovl", op])
    if argv is None:
        raise CoreError("msg.no_root", "ovl")
    try:
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90, universal_newlines=True)
        obj = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
        raise CoreError("msg.cores_active_after_reboot", "privileged step did not run: %s" % e)
    if r.returncode != 0 or not obj.get("ok"):
        raise CoreError(obj.get("error") or "msg.cores_active_after_reboot", obj.get("detail"))
    return obj["result"]


def _priv_root():
    return "/"


def _priv_ovl(argv):
    if argv not in (["up"], ["down"]):
        raise CoreError("msg.bad_args", "_priv ovl up|down")
    return ovl_apply(argv[0], _priv_root())


def ovl_block():
    """The text inserted into custom.sh (a subshell: nothing leaks into the user's script)."""
    calls = "\n".join("  pt_mount %s %s %s" % (n, t, e.lstrip(".")) for n, t, e in OVL_TARGETS)
    downs = "\n".join("  pt_umount %s %s" % (n, t) for n, t, _ in reversed(OVL_TARGETS))
    return """%(b)s
# Managed by PixelTether: mounts a new overlay over the read-only core folders so PixelTether cores can load.
# Remove it from the PixelTether menu (Uninstall cores). Editing inside these markers blocks that removal.
(
  pt_src="%(src)s"
  pt_run="%(run)s"
  pt_is() { grep -q " $1 overlay .*upperdir=$pt_run/upper/$2[, ]" /proc/mounts 2>/dev/null; }
  pt_mount() {
    pt_is "$2" "$1" && return 0
    mkdir -p "$pt_run/upper/$1" "$pt_run/work/$1" || return 0
    cp -f "$pt_src"/*_pixeltether*."$3" "$pt_run/upper/$1/" 2>/dev/null
    mount -t overlay overlay -o "lowerdir=$2,upperdir=$pt_run/upper/$1,workdir=$pt_run/work/$1" "$2"
  }
  pt_umount() { pt_is "$2" "$1" && umount "$2"; }
  case "$1" in
    stop)
%(downs)s
      grep -q " $pt_run tmpfs " /proc/mounts && ! grep -q "upperdir=$pt_run/" /proc/mounts && umount "$pt_run"
      ;;
    *)
      [ -d "$pt_src" ] || exit 0
      grep -q " $pt_run tmpfs " /proc/mounts || { mkdir -p "$pt_run" && mount -t tmpfs -o %(tmpfs)s tmpfs "$pt_run"; } || exit 0
%(calls)s
      ;;
  esac
)
%(e)s
""" % {"b": OVL_BEGIN, "e": OVL_END, "src": OVL_SRC, "run": OVL_RUN, "calls": calls, "downs": downs,
       "tmpfs": OVL_TMPFS_OPTS}


def _block_span(text):
    a = text.find(OVL_BEGIN)
    b = text.find(OVL_END, a + 1) if a >= 0 else -1
    if a < 0 or b < 0:
        return None
    end = b + len(OVL_END)
    if text[end:end + 1] == "\n":
        end += 1
    return a, end


def plan_hook(ctx, man):
    """Change that puts the marked block into custom.sh (creating it with a shebang), idempotent. None = up to date."""
    target = ctx.full(OVL_CUSTOM)
    block = ovl_block()
    created = not os.path.lexists(target)
    text = "" if created else _read_text(target)
    span = _block_span(text)
    if span:
        if text[span[0]:span[1]] == block:
            return None
        new = text[:span[0]] + block + text[span[1]:]
    elif created:
        new = "#!/bin/bash\n" + block
    elif text.startswith("#!"):
        nl = text.find("\n") + 1 or len(text)
        new = text[:nl] + ("\n" if not text[:nl].endswith("\n") else "") + block + text[nl:]
    else:
        new = block + text
    ch = {"type": "block", "target": target, "new": _enc(new), "block_sha": _sha_bytes(_enc(block)),
          "created": created}
    if created:
        ch["mode"] = 0o755
    return ch


def _restore_block(ctx, rec, target, force):
    if not os.path.exists(target):
        return
    text = _read_text(target)
    span = _block_span(text)
    if span is None:
        return                                           # user already removed it
    if _sha_bytes(_enc(text[span[0]:span[1]])) != rec["block_sha"] and not force:
        raise CoreError("msg.default_modified", rec["target"])
    rest = text[:span[0]] + text[span[1]:]
    if rec.get("created") and rest.strip() in ("", "#!/bin/bash"):
        os.unlink(target)
    else:
        _atomic_write(target, _enc(rest), rec.get("mode"))


def ovl_refresh(ctx):
    """Activate now (down then up so updated cores are copied). Returns (active, detail)."""
    try:
        try:
            _ovl_request(ctx, "down")
        except (CoreError, OSError) as e:             # busy (RetroArch has a core open): "up" refreshes in place
            ctx.log("overlay down failed, refreshing in place: %s" % (getattr(e, "detail", None) or e))
        _ovl_request(ctx, "up")
    except (CoreError, OSError) as e:
        ctx.log("overlay activation failed: %s" % (getattr(e, "detail", None) or e))
        return False, getattr(e, "detail", None) or str(e)
    return True, None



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
    covered = (d["st_dev"], d["source"]) in ctx.auth_fs      # same filesystem as an already authorized cores dir
    if not same and not covered and os.path.realpath(target) not in ctx.authorized and target not in ctx.authorized:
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
    for k in ("keys", "added_nl", "system", "orig_command", "set_command", "style", "inserted", "created", "block_sha",
              "added"):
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
    elif t == "block":
        _restore_block(ctx, rec, target, force)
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
    elif t == "es_cores":                   # EsSystemsCfgRegistrar: only our <core> lines, from the file as it is now
        if not os.path.exists(target):
            return
        text = _read_text(target)
        for a in rec.get("added", []):
            text = _es_unlist(text, a[1], a[2], a[3])
        _atomic_write(target, _enc(text), rec.get("mode"))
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


def cmd_set_default(ctx, system=None, name=None, only=None):
    """``only`` (set by install/update): restrict to those core keys, skip systems already assigned, mark the
    records ``auto`` so uninstall may undo them by itself."""
    recover(ctx)
    ad = adapter_for(ctx)
    ad.check(ctx)
    man = ctx.manifest()
    if system is None:
        jobs = [(s, SYSTEM_CORE[s]) for s in sorted(SYSTEM_CORE)]
        if only is not None:
            jobs = [j for j in jobs if j[1] in only]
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
                if only is not None:
                    continue
                raise CoreError("msg.default_already_set", tname)
            canon = sysid if sysid in SYSTEM_CORE else tname
            rom = ctx.rom if system is not None else None
            plans.append((tname, canon, key, spec, rom, ad.plan(ctx, tname if ad.name == "muos" else canon,
                                                                 key, spec, rom)))
    for p in plans:                      # authorization / read-only pass before anything is written
        for ch in p[5]:
            _target_ok(ctx, ch["target"])
    probed = {}                          # the load probe must pass before any default is set
    for key in sorted({p[2] for p in plans}):
        cores_real = os.path.realpath(ctx.full(ctx.core_dir_lex(CORES[key])))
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
                                      "created": int(time.time()), "order": time.time_ns(),
                                      "auto": only is not None}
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
    t, perr = None, None
    try:
        t = _resolve_targets(ctx)
        part = {"ok": True, "reason": None, "parts": _public_parts(t["parts"])}
        warnings += t["warnings"]
    except CoreError as e:
        perr = e
        part = {"ok": False, "reason": e.detail or e.key, "error": e.key}
    except NeedsAuth as e:                # info never asks: report that the install would need the user's yes
        perr = e
        part = {"ok": False, "reason": "needs authorization: %s" % e.path, "error": "needs_authorization"}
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
                    "registered": [n for n, r in sorted(man["registrations"].items()) if name in r.get("cores", [])],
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
            "partition": part, "install_plan": install_plan(ctx, t, perr),
            "package": {"src_dir": src, "probe": os.path.isfile(ctx.probe_path()), "version": PACKAGE_VERSION},
            "vulkan_driver_ours": vkdriver.have(ctx.app_dir),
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


def _eval_hit(ctx, real, key, mounts, shipped, app_real, app_dev, current=None):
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
    if (_ours_name(low) or _within(real, app_real) or item["sha256"] in shipped):
        item["is_ours"], item["reason"] = True, "ours"
        item["current"] = current is None or item["sha256"] in current or _within(real, app_real)
        if not item["current"]:                       # an older build of ours: can it be updated in place?
            d = describe(real, mounts) if mounts else None
            item["mountpoint"] = d["mountpoint"] if d else None
            elf = retroarch.read_elf(real)
            item["arch"] = elf.get("arch") if elf else None
            item["writable"] = bool(d and not d["ro"] and d["fstype"] not in RO_FSTYPES
                                    and os.lstat(real).st_nlink == 1 and _can_write(real)
                                    and _can_write(os.path.dirname(real)))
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
    current = _shipped(ctx.app_dir)
    shipped = dict(current)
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
    found = [_eval_hit(ctx, real, key, mounts, shipped, app_real, app_dev, current) for real, key in hits]
    found.sort(key=lambda f: f["path"])
    el = round(_clock() - t0, 2)
    _write_progress(ctx, phase="done", dirs=ndirs, found=len(found), elapsed_s=el)
    res = {"found": found, "elapsed_s": el, "truncated": truncated, "dirs_scanned": ndirs,
           "app_partition": mountpoint_of(app_real, mounts), "cores_folder": None}
    try:
        folder, why = cores_folder(ctx, mounts, budget=max(0.0, budget - el))
        if folder:
            res["cores_folder"] = {"path": folder, "why": why, "cores": folder_cores(ctx, folder),
                                   "writable": _can_write(folder)}
            ctx.log("cores folder: %s (%s)" % (folder, why))
    except Exception as ex:
        ctx.log("cores folder lookup failed: %s" % ex)
    return res


def _so_count(d):
    try:
        return len([f for f in os.listdir(d) if f.endswith("_libretro.so")])
    except OSError:
        return 0


def cores_folder(ctx, mounts=None, budget=None):
    """(path, why): the folder where RetroArch's *_libretro.so files actually live. Order: libretro_directory of
    every retroarch.cfg, the firmware's cores dir, known paths (the first that holds *_libretro.so files), then a
    bounded walk of every mounted partition (the directory with the most of them), then the first configured
    or known directory that exists. (None, why) when there is none."""
    mounts = ctx.mounts() if mounts is None else mounts
    budget = float(os.environ.get("PIXELTETHER_SCAN_BUDGET") or SCAN_BUDGET_S) if budget is None else budget
    dirs = _scan_dirs(ctx, mounts)
    cfg = {os.path.realpath(ctx.full(x)) for x in [ctx.ra.get("libretro_directory")] +
           [ctx.ra_for(k).get("libretro_directory") for k in sorted(CORES)] if x}
    fwd = os.path.realpath(ctx.full(ctx.fw["cores_dir"])) if ctx.fw.get("cores_dir") else None
    for d in dirs:
        n = _so_count(d)
        if n:
            src = "retroarch.cfg libretro_directory" if d in cfg else "firmware cores dir" if d == fwd else "known path"
            return d, "%s: %d *_libretro.so" % (src, n)
    t0 = _clock()
    app_real = os.path.realpath(ctx.app_dir)
    real_root = os.path.realpath(ctx.root)
    starts = [real_root] + [os.path.realpath(m["mountpoint"]) for m in mounts
                            if m["fstype"] not in PSEUDO_FS and _within(os.path.realpath(m["mountpoint"]), real_root)]
    best, seen = (0, None), set()
    for start in starts:
        if start in seen or not os.path.isdir(start) or _clock() - t0 > budget:
            continue
        seen.add(start)
        sdev = _st_dev(start)
        for base, sub, files in os.walk(start, topdown=True, followlinks=False):
            if _clock() - t0 > budget:
                break
            n = len([f for f in files if f.endswith("_libretro.so")])
            if n > best[0] and not _within(os.path.realpath(base), app_real):
                best = (n, base)
            keep = []
            for dn in sub:
                p = os.path.join(base, dn)
                if dn.lower() in SKIP_DIRS or os.path.islink(p) or _within(os.path.realpath(p), app_real):
                    continue
                try:
                    if _st_dev(p) != sdev:
                        continue
                except OSError:
                    continue
                keep.append(dn)
            sub[:] = keep
    if best[1]:
        return os.path.realpath(best[1]), "partition search: %d *_libretro.so" % best[0]
    if dirs:
        return dirs[0], "no *_libretro.so anywhere: first configured/known cores dir"
    return None, "no cores folder found (retroarch.cfg, firmware, known paths, partitions)"


def folder_cores(ctx, folder, rc=None):
    """{core: "missing" | "ours" | "ours_old" | "present"} for gpsp_libretro.so / gambatte_libretro.so in
    `folder`. "present" = a stock (or unknown) core: the Replace flow handles it, with a backup."""
    current = _shipped(ctx.app_dir)
    older = {e.get("our_sha256") for e in _rload(rc or _rconf(ctx))["entries"]}
    out = {}
    for k in REPLACEABLE:
        p = os.path.join(folder, CORES[k]["stock"])
        if not os.path.lexists(p):
            out[k] = "missing"
            continue
        sha = _cur_sha(p)
        out[k] = "ours" if sha in current else "ours_old" if sha in older else "present"
    return out


def _folder_arch(ctx, key, folder):
    elf = (ctx.ra_for(key).get("elf") or {})
    if elf.get("arch"):
        return elf["arch"]
    try:
        for f in sorted(os.listdir(folder)):
            if f.endswith("_libretro.so"):
                e = retroarch.read_elf(os.path.join(folder, f))
                if e and e.get("arch"):
                    return e["arch"]
    except OSError:
        pass
    return None


def cmd_install_missing(ctx):
    """Install our gpSP / Gambatte under the stock names in the real cores folder where they are MISSING.
    Present cores are left alone (Replace handles them, with a backup). Each file is recorded in the replace
    manifest as "installed" (no original): Restore originals removes it again."""
    rc = _rconf(ctx)
    _recover_replace(ctx, rc)
    folder, why = cores_folder(ctx)
    if not folder:
        raise CoreError("msg.core_dir_not_found", why)
    ctx.log("install-missing: cores folder %s (%s)" % (folder, why))
    keep, gone = persistence(folder, ctx.mounts()) if ctx.mounts() else (True, None)
    if not keep:
        raise CoreError("msg.core_dir_not_persistent", gone)
    st = folder_cores(ctx, folder, rc)
    missing = [k for k in REPLACEABLE if st[k] == "missing"]
    res = {"folder": folder, "why": why, "cores": st, "installed": [], "present": [
        {"core": k, "path": os.path.join(folder, CORES[k]["stock"]), "state": st[k]} for k in REPLACEABLE
        if st[k] != "missing"]}
    if not missing:
        return res
    if not (_can_write(folder)):
        raise CoreError("msg.no_root", "cores folder not writable: %s" % folder)
    d = describe(folder, ctx.mounts()) if ctx.mounts() else None
    if d and (d["ro"] or d["fstype"] in RO_FSTYPES):
        raise CoreError("msg.core_dir_not_found", "read-only cores folder: %s" % folder)
    plan = []
    for k in missing:
        arch = _folder_arch(ctx, k, folder)
        src = _pkg_core(ctx, k, arch) if arch else None
        if not src:
            raise CoreError("msg.abi_incompatible", "no packaged %s core for arch %s" % (k, arch))
        obj, err = _probe_json(_probe_path_arch(ctx, arch), src)
        if obj is None:
            raise CoreError("msg.core_load_failed", "package %s: %s" % (src, err))
        plan.append((k, arch, src, _sha256(src)))
    fst = os.stat(folder)
    m = _rload(rc)
    done = []
    try:
        for k, arch, src, osha in plan:
            dst = os.path.join(folder, CORES[k]["stock"])
            e = {"eid": _eid(dst, osha), "path": dst, "realpath": dst, "basename": CORES[k]["stock"],
                 "st_dev": fst.st_dev, "sha256": osha, "size": os.path.getsize(src), "mode": 0o644,
                 "uid": fst.st_uid, "gid": fst.st_gid, "mtime": None, "firmware": ctx.fw["id"], "arch": arch,
                 "core": k, "our_sha256": osha, "ours_src": src, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "state": "pending", "installed": True}
            m["entries"] = [x for x in m["entries"] if x["eid"] != e["eid"]] + [e]
            _rsave(rc, m)
            done.append(e)
            if os.path.lexists(dst):
                raise CoreError("msg.replace_failed", "appeared during the run: %s" % dst)
            _install_file(src, dst, 0o644, fst.st_uid, fst.st_gid)
            if _cur_sha(dst) != osha:
                raise CoreError("msg.core_hash_mismatch", dst)
            e["state"] = "replaced"
            _rsave(rc, m)
            ctx.log("installed %s (%s, %s) where no core existed" % (dst, k, arch))
            res["installed"].append({"core": k, "path": dst, "arch": arch})
    except Exception as ex:
        for e in done:
            if _cur_sha(e["realpath"]) == e["our_sha256"]:
                try:
                    os.unlink(e["realpath"])
                except OSError:
                    pass
            m["entries"] = [x for x in m["entries"] if x["eid"] != e["eid"]]
        try:
            _rsave(rc, m)
        except OSError:
            pass
        ctx.log("install-missing failed (%s); rolled back" % ex)
        if isinstance(ex, CoreError):
            raise
        raise CoreError("msg.core_install_failed", str(ex))
    return res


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


def _do_upgrade(rc, e):
    """Our older build at a replaced stock path -> the build we ship now. The entry already carries the new
    our_sha256 / ours_src and the old ones as prev_*; the stock sha256 and its backup are never touched."""
    _check_entry(rc, e)
    if not _hex64(e.get("prev_our_sha256")):
        raise CoreError("msg.replace_failed", "invalid manifest entry")
    if _cur_sha(e["realpath"]) != e["prev_our_sha256"]:
        raise CoreError("msg.replace_failed", "file changed during the run: %s" % e["realpath"])
    if _cur_sha(e["ours_src"]) != e["our_sha256"]:
        raise CoreError("msg.core_hash_mismatch", e["ours_src"])
    _install_file(e["ours_src"], e["realpath"], e["mode"], e["uid"], e["gid"])
    if _cur_sha(e["realpath"]) != e["our_sha256"]:
        raise CoreError("msg.core_hash_mismatch", e["realpath"])
    return "updated"


def _settle_upgrade(e):
    """An entry left in state "upgrading": keep whichever of our builds the file now holds."""
    if e.get("state") != "upgrading":
        return False
    cur = _cur_sha(e["realpath"])
    if cur != e["our_sha256"]:                         # not installed (or a third party wrote it): previous build
        e["our_sha256"], e["ours_src"] = e["prev_our_sha256"], e.get("prev_ours_src")
    e.pop("prev_our_sha256", None)
    e.pop("prev_ours_src", None)
    e["state"] = "replaced"
    return True


def _do_restore(rc, e, force=False):
    _check_entry(rc, e)
    cur = _cur_sha(e["realpath"])
    if e.get("installed"):                     # nothing was there before us: undo = remove our file
        if cur is None:
            return "unchanged"
        if cur != e["our_sha256"] and not force:
            return "replaced_by_other"
        os.unlink(e["realpath"])
        return "removed"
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
    fn = {"replace": lambda: _do_replace(rc, e), "upgrade": lambda: _do_upgrade(rc, e),
          "restore": lambda: _do_restore(rc, e, force)}[op]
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
        if argv and argv[0] == "ovl":
            out.write(json.dumps({"ok": True, "result": _priv_ovl(argv[1:])}) + "\n")
            return 0
        if len(argv) < 2 or argv[0] not in ("replace", "upgrade", "restore") or not re.fullmatch(r"[0-9a-f]{12}", argv[1]):
            raise CoreError("msg.bad_args", "_priv")
        rc = os.path.dirname(_conf_dir(_app_dir()))
        e = next((x for x in _rload(rc)["entries"] if x.get("eid") == argv[1]), None)
        if e is None:
            raise CoreError("msg.replace_failed", "unknown entry")
        res = {"replace": lambda: _do_replace(rc, e), "upgrade": lambda: _do_upgrade(rc, e),
               "restore": lambda: _do_restore(rc, e, "--force" in argv)}[argv[0]]()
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
        if _settle_upgrade(e):
            changed = True
            continue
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
    if core is not None and core not in REPLACEABLE:
        raise CoreError("msg.core_unknown", core)
    rc = _rconf(ctx)
    _recover_replace(ctx, rc)
    scan = cmd_scan(ctx)
    found = [f for f in scan["found"] if core is None or f["core"] == core]
    targets = [f for f in found if f["reason"] is None and f["writable"] and not f["is_ours"]]
    skipped = [{"path": f["path"], "core": f["core"], "reason": f["reason"]} for f in found
               if f["reason"] not in (None, "ours")]
    already = [f["path"] for f in found if f["is_ours"] and f["reason"] == "ours" and f.get("current", True)
               and _is_ours_installed(rc, f)]
    # our OLDER builds: a replaced stock path (manifest entry: upgrade, stock backup untouched) or any other copy of
    # ours (prefixed name / untracked: refreshed in place). Never a file whose sha is neither stock nor ours.
    live = {(e["realpath"], e["our_sha256"]): e for e in _rload(rc)["entries"] if not e.get("superseded")}
    stale = [f for f in found if f["is_ours"] and not f.get("current", True)]
    upgrades = [f for f in stale if (f["path"], f["sha256"]) in live]
    for f in upgrades:
        f["arch"] = live[(f["path"], f["sha256"])]["arch"]          # the arch recorded when it was replaced
    refresh = [f for f in stale if f not in upgrades and f.get("arch") and f.get("writable")]
    for f in stale:
        if f in upgrades or f in refresh:
            continue
        skipped.append({"path": f["path"], "core": f["core"], "reason": "ours_older_not_writable"
                        if f.get("arch") else "ours_older_unknown_arch"})
    for f in upgrades + refresh:
        f["src"] = _pkg_core(ctx, f["core"], f["arch"])
    for f in [x for x in upgrades + refresh if not x["src"]]:
        skipped.append({"path": f["path"], "core": f["core"], "reason": "no_package_binary"})
    upgrades = [f for f in upgrades if f["src"]]
    refresh = [f for f in refresh if f["src"]]
    if already and not targets and not upgrades and not refresh:
        raise CoreError("msg.cores_already_installed", ", ".join(already))
    # one authorization per folder, all asked at once (not one dialog per file)
    need = [f["path"] for f in targets + upgrades + refresh if f.get("outside_app_partition")
            and f["path"] not in ctx.authorized and os.path.dirname(f["path"]) not in ctx.authorized]
    if need:
        dirs = sorted({os.path.dirname(p) for p in need})
        ctx.log("cores replace: %d file(s) in %d folder(s) need the user's authorization: %s"
                % (len(need), len(dirs), ", ".join(dirs)))
        raise NeedsAuth(need[0], dirs)
    res = {"replaced": [], "updated": [], "skipped": skipped, "already_ours": already, "unchanged": already,
           "truncated": scan["truncated"], "elapsed_s": scan["elapsed_s"], "warnings": [], "fallback": []}
    if not (targets or upgrades or refresh):
        res["fallback"] = sorted({f["core"] for f in found if f["reason"] not in (None, "ours")}) if found else []
        return res
    # ours: packaged binary per (core, arch), load-probed once before anything is touched
    ours = {}
    for f in targets + upgrades + refresh:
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
    for f in targets + upgrades + refresh:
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
    res["updated"] = _update_ours(ctx, rc, m, live, upgrades, refresh, ours, res["warnings"])
    if (upgrades or refresh) and not res["updated"] and not done:
        raise CoreError("msg.replace_failed", "; ".join(res["warnings"]) or "update failed")
    return res


def _update_ours(ctx, rc, m, live, upgrades, refresh, ours, warnings):
    """Older builds of ours -> the build we ship now. Replaced stock paths go through the manifest entry (closed
    privileged op, stock backup untouched); other copies of ours are rewritten in place (same mode/owner, atomic,
    verified). One failure does not stop the others; it is reported in warnings."""
    out = []
    for f in upgrades:
        src, osha = ours[(f["core"], f["arch"])]
        e = next(x for x in m["entries"] if x["eid"] == live[(f["path"], f["sha256"])]["eid"])
        old = e["our_sha256"]
        e.update({"prev_our_sha256": old, "prev_ours_src": e.get("ours_src"), "our_sha256": osha, "ours_src": src,
                  "state": "upgrading"})
        _rsave(rc, m)
        try:
            _via(ctx, rc, "upgrade", e)
        except (CoreError, OSError) as ex:
            warnings.append("%s: %s" % (f["path"], getattr(ex, "detail", None) or getattr(ex, "key", None) or ex))
        _settle_upgrade(e)
        _rsave(rc, m)
        if e["our_sha256"] == osha:
            out.append({"path": f["path"], "core": f["core"], "arch": f["arch"], "previous_sha256": old,
                        "sha256": osha, "original_sha256": e["sha256"]})
            ctx.log("updated %s to the current PixelTether core (was %s)" % (f["path"], old[:12]))
    for f in refresh:
        src, osha = ours[(f["core"], f["arch"])]
        try:
            st = os.stat(f["path"])
            if _cur_sha(f["path"]) != f["sha256"]:
                raise CoreError("msg.replace_failed", "file changed during the run")
            _install_file(src, f["path"], st.st_mode & 0o7777, st.st_uid, st.st_gid)
            if _cur_sha(f["path"]) != osha:
                raise CoreError("msg.core_hash_mismatch", f["path"])
        except (CoreError, OSError) as ex:
            warnings.append("%s: %s" % (f["path"], getattr(ex, "detail", None) or getattr(ex, "key", None) or ex))
            continue
        _refresh_install_manifest(ctx, f["path"], osha)
        out.append({"path": f["path"], "core": f["core"], "arch": f["arch"], "previous_sha256": f["sha256"],
                    "sha256": osha, "original_sha256": None})
        ctx.log("updated %s to the current PixelTether core (was %s)" % (f["path"], f["sha256"][:12]))
    return out


def _refresh_install_manifest(ctx, real, sha):
    """A refreshed copy that the named install tracks: its recorded sha follows, so a later install/update does
    not take it for a foreign file."""
    try:
        man = _load_json(ctx.manifest_path, None)
    except Exception:
        return
    if not isinstance(man, dict):
        return
    hit = False
    for e in man.get("entries") or []:
        p = os.path.realpath(os.path.join(ctx.root, str(e.get("path", "")).lstrip("/")))
        if p == os.path.realpath(real) and e.get("kind") == "core":
            e["sha256"], e["size"], hit = sha, os.path.getsize(real), True
    if hit:
        _save_json(ctx.manifest_path, man)


def _is_ours_installed(rc, f):
    """A stock-named file that already holds our core (shipped sha or the sha recorded for the path)."""
    return not _ours_name(f["name"])


def _entry_state(e):
    cur = _cur_sha(e["realpath"])
    if e.get("installed"):
        return ("installed" if cur == e["our_sha256"] else "missing" if cur is None else "replaced_by_other"), cur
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
        if r == "removed":
            res.setdefault("removed", []).append(e["realpath"])
        res["restored" if r in ("restored", "removed") else "unchanged"].append(e["realpath"])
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
        ctx.no_default = "--no-default" in argv
        argv = [a for a in argv if a != "--no-default"]
        sub, args = argv[0], argv[1:]
        if sub in ("scan", "replace", "restore-originals", "replaced", "install-missing"):
            if args:
                raise CoreError("msg.bad_args", sub)
            if sub == "scan":
                res = cmd_scan(ctx)
            elif sub == "install-missing":
                res = cmd_install_missing(ctx)
            elif sub == "replace":
                res = cmd_replace(ctx, core)
            elif sub == "replaced":
                res = cmd_replaced(ctx)
            else:
                res = cmd_restore_originals(ctx, rpath, force, discard)
            out.write(json.dumps(res, sort_keys=True) + "\n")
            return 0
        table = {"info": (cmd_info, 0, 0), "list": (cmd_info, 0, 0), "install": (cmd_install, 0, 1),
                 "census": (cmd_census, 0, 0), "tidy": (cmd_tidy, 0, 0), "check": (cmd_check, 0, 0),
                 "update": (cmd_update, 0, 1), "uninstall": (cmd_uninstall, 0, 1),
                 "remove-driver": (cmd_remove_driver, 0, 0),
                 "set-default": (cmd_set_default, 0, 2), "restore": (cmd_restore, 0, 1),
                 "restore-default": (cmd_restore, 1, 1)}
        if sub not in table or not table[sub][1] <= len(args) <= table[sub][2] or (
                sub == "set-default" and len(args) == 1):
            raise CoreError("msg.bad_args", sub)
        res = table[sub][0](ctx, *args)
        out.write(json.dumps(res, sort_keys=True) + "\n")
        return 0
    except NeedsAuth as e:
        d = {"needs_authorization": e.path}
        if e.dirs:
            d["authorize_dirs"] = e.dirs
        out.write(json.dumps(d) + "\n")
        return 1
    except CoreError as e:
        out.write(json.dumps({"error": e.key, "detail": e.detail}) + "\n")
        return 1
    except OSError as e:
        out.write(json.dumps({"error": "msg.core_install_failed", "detail": str(e)}) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
