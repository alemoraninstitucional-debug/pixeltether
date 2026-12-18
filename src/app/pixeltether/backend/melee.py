#!/usr/bin/env python3
"""Super Smash Bros. Melee (PortMaster port) + the PixelTether patch: `ptctl melee status|apply|remove` and
`ptctl melee-prelaunch` (docs/design/MELEE-PATCH.md).

PortMaster installs the port (launcher `Melee.sh` next to a `melee/` folder with melee.aarch64, version.txt,
melee.ini, libs.aarch64/ and assets/ for the user's own disc image). The patch replaces melee.aarch64 by our build
of the same source (the original is kept as melee.aarch64.orig) and adds ONE guarded line to Melee.sh that runs the
pre-launch menu. If the app or the menu is missing or fails, the game starts exactly as stock.

Safety
  * The patch is applied only to the upstream tag it was built for (SHA-256 of the official binary); anything
    else is refused. The download is verified (size, API digest, zip CRC, binary SHA-256 / size, ELF aarch64).
  * Files are copied, never moved; the replacement is atomic (temp file + rename); any failure after the swap
    puts the original back.
  * The disc image is never read, hashed, copied or uploaded: only its presence is checked by file name.
  * No game data is shipped. TLS verification is never disabled (updater.fetch). No personal data in requests.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile

try:
    from . import corecatalog, coreversion, updater
except ImportError:  # run as a script
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import corecatalog
    import coreversion
    import updater

COMPONENT = "melee"
TAG_RE = re.compile(r"^melee-v(\d{1,4}\.\d{1,4}\.\d{1,4})$")
BIN = "melee.aarch64"
BACKUP = BIN + ".orig"
MARKER = ".pixeltether-patch"
HELPER_DIR = "pixeltether"
HELPER = "prelaunch.sh"
LAUNCHER = "Melee.sh"
LAUNCHER_BACKUP = "Melee.sh.pixeltether-orig"
HOOK_MARK = "# PixelTether-melee-hook"
TMP_DIR = ".pixeltether-tmp"
DISC_EXT = (".iso", ".gcm", ".ciso", ".rvz")
DISC_NAME = "Melee US 1.02 (GALE01)"
MAX_PATCH_ZIP = 64 << 20
MAX_BIN = 64 << 20
ELF_AARCH64 = 183

# Official binary of the upstream tag we patch (the catalog manifest of a patch
# release carries orig_sha256 / orig_size per tag, and that is what the app really trusts).
UPSTREAM_TAG = "portmaster-20261022-f95da42"
ORIG_SIZE = 18770888
ORIG_SHA256 = "3cbff93295c385747c7999fa9f2562de3c8cb6100bef02f7b04ef2ff408581c4"  # melee.aarch64 of that tag
KNOWN_ORIGINALS = {UPSTREAM_TAG: {"size": ORIG_SIZE, "sha256": ORIG_SHA256}}

# Ports folders by firmware (the folder that holds `melee/`): ArkOS / dArkOS / AmberELEC / JELOS-family, ROCKNIX,
# Knulli / Batocera, muOS (storage 1 and 2). The app itself lives in the same folder on PortMaster installs
# (<ports>/pixeltether/), so that folder is always checked first.
PORT_ROOTS = ("/roms/ports", "/roms2/ports", "/roms/PORTS", "/storage/roms/ports", "/userdata/roms/ports",
              "/mnt/mmc/ports", "/mnt/sdcard/ports", "/mnt/mmc/ROMS/Ports", "/mnt/sdcard/ROMS/Ports",
              "/mnt/mmc/roms/ports", "/mnt/sdcard/roms/ports", "/mnt/union/ROMS/Ports", "/run/muos/storage/roms/ports",
              "/opt/system/Tools", "/home/ark/ports")
# folders where PortMaster may put the launcher script when it is not next to the port folder (muOS)
LAUNCHER_DIRS = ("/mnt/mmc/ROMS/Ports", "/mnt/sdcard/ROMS/Ports", "/mnt/mmc/ROMS/ports", "/mnt/sdcard/ROMS/ports",
                 "/run/muos/storage/roms/ports", "/roms/ports", "/roms2/ports", "/storage/roms/ports",
                 "/userdata/roms/ports", "/mnt/union/ROMS/Ports")
MUOS_APP_DIRS = ("/mnt/mmc/MUOS/application/PixelTether", "/mnt/sdcard/MUOS/application/PixelTether",
                 "/mnt/mmc/MUOS/application/pixeltether", "/mnt/sdcard/MUOS/application/pixeltether")


class MeleeError(Exception):
    def __init__(self, key, detail=""):
        Exception.__init__(self, key)
        self.key = key
        self.detail = detail


def _log(m):
    try:
        import ptlog
        ptlog.log("melee: " + m)
    except Exception:
        pass


def _test():
    return os.environ.get("PT_ALLOW_TEST") == "1"


def _root(path):
    """Absolute path under PT_MELEE_ROOT (tests only: a fake firmware tree)."""
    r = os.environ.get("PT_MELEE_ROOT") if _test() else None
    return os.path.join(r, path.lstrip("/")) if r else path


def app_dir():
    return updater.app_dir()


def conf_dir():
    return os.path.join(app_dir(), "conf")


def cache_path():
    return os.path.join(conf_dir(), "melee-patch.json")


# ------------------------------------------------------------------ finding the port
def _ports_roots():
    roots = [os.path.dirname(app_dir())]            # PortMaster install: <ports>/pixeltether/ -> <ports>
    roots += [_root(r) for r in PORT_ROOTS]
    seen, out = set(), []
    for r in roots:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _find_launcher(root, extra_dirs):
    for d in [root] + extra_dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            if n.lower() == LAUNCHER.lower() and os.path.isfile(os.path.join(d, n)):
                return os.path.join(d, n)
    return None


def _gamedir_in(root):
    try:
        names = os.listdir(root)
    except OSError:
        return None
    for n in sorted(names):
        if n.lower() == "melee":
            p = os.path.join(root, n)
            if os.path.isfile(os.path.join(p, BIN)):
                return p
    return None


def find_port():
    """{"root", "gamedir", "bin", "launcher" (or None)} of the installed port, or None."""
    extra = [_root(d) for d in LAUNCHER_DIRS]
    for root in _ports_roots():
        gd = _gamedir_in(root)
        if gd:
            return {"root": root, "gamedir": gd, "bin": os.path.join(gd, BIN),
                    "launcher": _find_launcher(root, extra)}
    return None


def read_version(gamedir):
    try:
        with open(os.path.join(gamedir, "version.txt"), "r", errors="replace") as f:
            return f.readline().strip()[:64] or None
    except OSError:
        return None


def disc_images(gamedir):
    """File names (never read or hashed) of disc images in <gamedir>/assets."""
    d = os.path.join(gamedir, "assets")
    try:
        names = os.listdir(d)
    except OSError:
        return []
    return sorted(n for n in names if n.lower().endswith(DISC_EXT) and os.path.isfile(os.path.join(d, n)))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------ cache of the patch manifests
def load_cache():
    try:
        with open(cache_path(), "r") as f:
            d = json.load(f)
        if os.path.getsize(cache_path()) > (256 << 10):
            return []
    except (OSError, ValueError):
        return []
    out = []
    for m in d.get("patches") or [] if isinstance(d, dict) else []:
        try:
            out.append(corecatalog.validate_patch(m))
        except corecatalog.ManifestError:
            continue
    return out


def save_cache(manifests):
    p = cache_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w") as f:
            json.dump({"patches": manifests}, f, indent=1, sort_keys=True)
        os.replace(p + ".tmp", p)
    except OSError:
        pass


def known_originals(manifests):
    """{sha256: upstream_tag}: the built-in table plus the manifests the app has seen."""
    out = {}
    for tag, e in KNOWN_ORIGINALS.items():
        if e.get("sha256"):
            out[e["sha256"]] = tag
    for m in manifests:
        out[m["orig_sha256"]] = m["upstream_tag"]
    return out


# ------------------------------------------------------------------ the patch marker
def read_marker(gamedir):
    p = os.path.join(gamedir, MARKER)
    try:
        if os.path.getsize(p) > 8192:
            return None
        with open(p, "r") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("schema") != 1:
        return None
    for k in ("version", "upstream_tag", "bin_sha256", "orig_sha256"):
        if not isinstance(d.get(k), str):
            return None
    return d


def _vkey(v):
    return coreversion.parse(v) or (0, 0, 0)


# ------------------------------------------------------------------ status
def status(check=False, fetcher=None):
    """The full picture for the UI. check=True asks the release list (online) for patches first; an offline
    status uses the last cached answer."""
    check_error = None
    manifests = load_cache()
    if check:
        try:
            manifests = _newest_per_tag(candidates(updater.list_releases(fetcher, 15)))
            save_cache(manifests)
        except updater.UpdateError as e:
            check_error = e.key
        except Exception as e:           # never breaks the screen
            check_error = "msg.update_failed"
            _log("check failed: %s" % e)
    port = find_port()
    out = {"component": COMPONENT, "installed": bool(port), "state": "not_installed", "port": None,
           "assets_path": None, "disc": {"present": False, "names": [], "name": DISC_NAME},
           "tag": None, "orig_known": True, "patch": None, "hook": False, "backup": False,
           "available": None, "update_available": False, "check_error": check_error,
           "app_version": _app_version()}
    avail = _best(manifests)
    if avail:
        out["available"] = {"version": avail["version"], "upstream_tag": avail["upstream_tag"],
                            "name": avail["name"], "matches_installed": False}
    if not port:
        return out
    gd = port["gamedir"]
    out["port"] = {"root": port["root"], "gamedir": gd, "launcher": port["launcher"], "version": read_version(gd)}
    out["assets_path"] = os.path.join(gd, "assets")
    names = disc_images(gd)
    out["disc"].update(present=bool(names), names=names)
    out["backup"] = os.path.isfile(os.path.join(gd, BACKUP))
    out["hook"] = bool(port["launcher"] and _has_hook(port["launcher"]))
    try:
        sha = sha256_file(port["bin"])
    except OSError:
        out["state"] = "patch_outdated"
        return out
    known = known_originals(manifests)
    marker = read_marker(gd)
    if marker and marker["bin_sha256"] == sha:
        out["state"] = "patched"
        out["tag"] = marker["upstream_tag"]
        out["patch"] = {"version": marker["version"], "upstream_tag": marker["upstream_tag"]}
        cur = [m for m in manifests if m["upstream_tag"] == marker["upstream_tag"]]
        newest = max(cur, key=lambda m: _vkey(m["version"]), default=None)
        out["update_available"] = bool(newest and _vkey(newest["version"]) > _vkey(marker["version"]))
        if avail and out["available"]:
            out["available"]["matches_installed"] = any(m["orig_sha256"] == marker["orig_sha256"] for m in manifests)
    elif sha in known:
        out["state"] = "original"
        out["tag"] = known[sha]
        if avail:
            out["available"]["matches_installed"] = any(m["orig_sha256"] == sha for m in manifests)
    elif not known and not marker and not out["backup"]:
        out["state"] = "original"             # nothing to compare with yet (offline, no release seen)
        out["orig_known"] = False
    else:
        out["state"] = "patch_outdated"        # PortMaster updated the port (or the binary is not an official one)
        if avail:
            out["available"]["matches_installed"] = any(m["orig_sha256"] == sha for m in manifests)
    return out


def _app_version():
    try:
        import contract
        return contract.APP_VERSION
    except Exception:
        return None


def _newest_per_tag(cands):
    """Manifests of the candidates, newest version per upstream tag."""
    best = {}
    for c in cands:
        m = c["man"]
        t = m["upstream_tag"]
        if t not in best or _vkey(m["version"]) > _vkey(best[t]["version"]):
            best[t] = m
    return [best[t] for t in sorted(best)]


def _best(manifests):
    return max(manifests, key=lambda m: _vkey(m["version"]), default=None)


# ------------------------------------------------------------------ the catalog: patch releases
def candidates(releases):
    """Patch releases the app can use, newest first: [{"man", "url", "size", "digest", "tag"}]. A release counts
    only with a valid manifest whose id / version match its tag, a min_app this app meets and its asset attached."""
    app = updater.parse_version(updater.installed_version()) or (0, 0, 0)
    out = []
    for r in releases:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        m = TAG_RE.match(str(r.get("tag_name") or "").strip())
        if not m:
            continue
        man = coreversion.from_release_body(r.get("body"))
        if not man or man.get("kind") != "patch" or man["core"] != COMPONENT or man["version"] != m.group(1):
            _log("check: %s skipped (no valid patch manifest)" % r.get("tag_name"))
            continue
        if _vkey(man["min_app"]) > app:
            _log("check: %s needs a newer PixelTether (min_app %s)" % (r.get("tag_name"), man["min_app"]))
            continue
        asset = next((a for a in r.get("assets") or [] if a.get("name") == man["asset"]), None)
        if not asset or not asset.get("browser_download_url"):
            _log("check: %s has no %s asset: skipped" % (r.get("tag_name"), man["asset"]))
            continue
        out.append({"man": man, "url": asset["browser_download_url"], "size": int(asset.get("size") or 0),
                    "digest": str(asset.get("digest") or ""), "tag": r["tag_name"]})
    out.sort(key=lambda c: _vkey(c["man"]["version"]), reverse=True)
    return out


# ------------------------------------------------------------------ the launcher hook
HELPER_TEMPLATE = r'''# PixelTether Melee pre-launch helper. Installed by the PixelTether Melee patch; sourced by Melee.sh.
# Anything wrong here (no app, no python, menu fails) lets the game start exactly as stock.
pt_melee_run() {
  _pt_gd="${GAMEDIR:-}"
  [ -n "$_pt_gd" ] || _pt_gd="$(cd "$(dirname "$0")" 2>/dev/null && pwd)/melee"
  _pt_app=""
  for _pt_c in "@APP@" "$_pt_gd/../pixeltether" "/mnt/mmc/MUOS/application/PixelTether" "/mnt/sdcard/MUOS/application/PixelTether"; do
    if [ -f "$_pt_c/backend/ptctl.py" ]; then _pt_app="$_pt_c"; break; fi
  done
  [ -n "$_pt_app" ] || return 0
  _pt_py="$(command -v python3 2>/dev/null)"
  [ -n "$_pt_py" ] || return 0
  _pt_env="${TMPDIR:-/tmp}/pixeltether-melee.env"
  rm -f "$_pt_env" 2>/dev/null
  "$_pt_py" "$_pt_app/backend/ptctl.py" melee-prelaunch --env-file "$_pt_env" >/dev/null 2>&1
  _pt_rc=$?
  PT_MELEE_BACK=0
  if [ -r "$_pt_env" ]; then . "$_pt_env"; fi
  if [ "$_pt_rc" = "1" ] && [ "$PT_MELEE_BACK" = "1" ]; then
    if command -v pm_finish >/dev/null 2>&1; then pm_finish; fi
    exit 0
  fi
  return 0
}
pt_melee_run
'''


def helper_text(adir=None):
    return HELPER_TEMPLATE.replace("@APP@", (adir or app_dir()).replace('"', "").replace("$", "").replace("`", ""))


def hook_line():
    return '[ -f "${GAMEDIR:-.}/%s/%s" ] && . "${GAMEDIR:-.}/%s/%s" %s' % (HELPER_DIR, HELPER, HELPER_DIR, HELPER,
                                                                              HOOK_MARK)


def _read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def _write_text(path, text, like=None):
    tmp = path + ".pt-new"
    with open(tmp, "wb") as f:
        f.write(text.encode("utf-8", "surrogateescape"))
        f.flush()
        os.fsync(f.fileno())
    try:
        shutil.copymode(like or path, tmp)
    except OSError:
        pass
    os.replace(tmp, path)


def _has_hook(launcher):
    try:
        return HOOK_MARK in _read_text(launcher)
    except OSError:
        return False


LAUNCH_RE = re.compile(r"melee\.aarch64", re.I)
SKIP_RE = re.compile(r"^\s*(#|\$?\{?ESUDO\}?\s+)?\s*(chmod|ls|cat|echo|rm|cp|mv|test|\[|if|pm_platform_helper|file)\b", re.I)


def _insert_point(lines):
    """Index of the line the hook goes before: the first non-comment line that starts the game binary (or its
    gptokeyb wrapper), never a chmod / test / helper line. None when the script has no such line."""
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or s.startswith("#") or not LAUNCH_RE.search(s) or SKIP_RE.match(s):
            continue
        return i
    return None


def hook_install(launcher):
    """Add the hook line to Melee.sh (idempotent). Keeps Melee.sh.pixeltether-orig = the script without our line.
    Returns "added" | "present" | "no_launch_line"."""
    text = _read_text(launcher)
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    if any(HOOK_MARK in ln for ln in lines):
        return "present"
    at = _insert_point(lines)
    if at is None:
        return "no_launch_line"
    bak = os.path.join(os.path.dirname(launcher), LAUNCHER_BACKUP)
    tmp = bak + ".pt-new"
    shutil.copy2(launcher, tmp)                  # a copy: Melee.sh itself stays until the rename below
    os.replace(tmp, bak)
    indent = re.match(r"\s*", lines[at]).group(0)
    lines.insert(at, indent + hook_line())
    _write_text(launcher, nl.join(lines))
    return "added"


def hook_remove(launcher):
    """Take the hook line out of Melee.sh and drop the saved copy. Returns True when the script changed."""
    try:
        text = _read_text(launcher)
    except OSError:
        text = None
    changed = False
    bak = os.path.join(os.path.dirname(launcher), LAUNCHER_BACKUP) if launcher else None
    if text is not None and HOOK_MARK in text:
        nl = "\r\n" if "\r\n" in text else "\n"
        kept = [ln for ln in text.split(nl) if HOOK_MARK not in ln]
        new = nl.join(kept)
        if "melee" not in new.lower() and bak and os.path.isfile(bak):   # garbled: the saved original wins
            new = _read_text(bak)
        _write_text(launcher, new)
        changed = True
    if bak and os.path.isfile(bak):
        try:
            os.remove(bak)
        except OSError:
            pass
    return changed


# ------------------------------------------------------------------ progress (read by the UI)
def _progress_path():
    st = os.environ.get("PIXELTETHER_STATUS") or "/tmp/pixeltether/status.json"
    return os.path.join(os.path.dirname(st), "melee-progress.json")


def _progress(phase, done=0, total=0):
    p = _progress_path()
    try:
        if phase is None:
            os.unlink(p)
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w") as f:
            json.dump({"phase": phase, "done": int(done), "total": int(total)}, f)
        os.replace(p + ".tmp", p)
    except OSError:
        pass


def read_progress():
    try:
        with open(_progress_path(), "r") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ verify the downloaded patch zip
def verify_zip(path, man):
    """The replacement binary's bytes after every check (zip CRC, safe names, one top folder at most, size and
    SHA-256 against the manifest, ELF for aarch64)."""
    want = man["files"][man["binary"]]
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise MeleeError("msg.update_bad_package", "not a zip: %s" % e)
    with z:
        try:
            bad = z.testzip()
        except Exception as e:
            raise MeleeError("msg.update_bad_package", "zip check failed: %s" % e)
        if bad:
            raise MeleeError("msg.update_bad_package", "corrupt member %s" % bad)
        member = None
        for zi in z.infolist():
            n = zi.filename
            parts = n.replace("\\", "/").split("/")
            if n.startswith("/") or "\\" in n or ".." in parts or ":" in parts[0]:
                raise MeleeError("msg.update_bad_package", "unsafe path %s" % n[:80])
            mode = (zi.external_attr >> 16) & 0o170000
            if mode and mode not in (stat.S_IFREG, stat.S_IFDIR):
                raise MeleeError("msg.update_bad_package", "link or special file %s" % n[:80])
            if parts[-1] == man["binary"] and len(parts) <= 2:
                member = zi
        if member is None:
            raise MeleeError("msg.update_bad_package", "missing %s" % man["binary"])
        if member.file_size != want["size"] or member.file_size > MAX_BIN:
            raise MeleeError("msg.update_bad_package", "%s: size does not match the manifest" % man["binary"])
        data = z.read(member)
    if len(data) != want["size"] or hashlib.sha256(data).hexdigest() != want["sha256"]:
        raise MeleeError("msg.update_bad_package", "%s does not match the manifest" % man["binary"])
    if data[:4] != b"\x7fELF" or len(data) < 20 or int.from_bytes(data[18:20], "little") != ELF_AARCH64:
        raise MeleeError("msg.update_bad_package", "%s is not an aarch64 executable" % man["binary"])
    return data


# ------------------------------------------------------------------ apply / remove
def _writable(port):
    gd = port["gamedir"]
    ok = os.access(gd, os.W_OK) and os.access(port["bin"], os.W_OK)
    if port["launcher"]:
        ok = ok and os.access(os.path.dirname(port["launcher"]), os.W_OK) and os.access(port["launcher"], os.W_OK)
    return ok


def apply(fetcher=None):
    """Download and install the patch for the installed port. Returns the new status (plus "applied"). Raises
    MeleeError; on any failure the original binary is back in place."""
    fetcher = fetcher or updater.fetch
    port = find_port()
    if not port:
        raise MeleeError("msg.melee_not_installed")
    if not _writable(port):
        raise MeleeError("msg.melee_not_writable", port["gamedir"])
    gd, binp = port["gamedir"], port["bin"]
    backup = os.path.join(gd, BACKUP)
    try:
        cur = sha256_file(binp)
    except OSError as e:
        raise MeleeError("msg.melee_not_writable", str(e)[:120])
    marker = read_marker(gd)
    ours = bool(marker and marker["bin_sha256"] == cur)
    if ours:                                    # re-apply: the original is the backup
        if not os.path.isfile(backup):
            raise MeleeError("msg.melee_no_backup")
        orig = sha256_file(backup)
    else:
        orig = cur
    _progress("check")
    try:
        cands = candidates(updater.list_releases(fetcher, 20))
    except updater.UpdateError as e:
        _progress(None)
        raise MeleeError(e.key, e.detail)
    if not cands:
        _progress(None)
        raise MeleeError("msg.melee_no_patch")
    save_cache(_newest_per_tag(cands))
    pick = next((c for c in cands if c["man"]["orig_sha256"] == orig), None)
    if pick is None:
        _progress(None)
        tags = ", ".join(sorted({c["man"]["upstream_tag"] for c in cands}))[:120]
        raise MeleeError("msg.melee_wrong_tag", "this binary is not the official one of: %s" % tags)
    man = pick["man"]
    tmpdir = os.path.join(gd, TMP_DIR)
    shutil.rmtree(tmpdir, ignore_errors=True)
    try:
        os.makedirs(tmpdir)
    except OSError as e:
        _progress(None)
        raise MeleeError("msg.melee_not_writable", str(e)[:120])
    new_tmp = os.path.join(gd, "." + BIN + ".pt-new")
    try:
        try:
            free = shutil.disk_usage(gd).free
        except OSError:
            free = None
        need = man["orig_size"] + man["files"][BIN]["size"] + pick["size"]
        if free is not None and free < need + (4 << 20):
            raise MeleeError("msg.update_no_space", "%d bytes free, about %d needed" % (free, need))
        zp = os.path.join(tmpdir, "patch.zip")
        total = pick["size"]
        _progress("download", 0, total)
        updater._on_bytes = lambda n: _progress("download", n, total)
        try:
            got = fetcher(pick["url"], zp, MAX_PATCH_ZIP, updater.ACCEPT_BIN, updater.TIMEOUT)
        except updater.UpdateError as e:
            raise MeleeError(e.key, e.detail)
        finally:
            updater._on_bytes = None
        _progress("verify", total, total)
        if pick["size"] and got["size"] != pick["size"]:
            raise MeleeError("msg.update_bad_package", "size %d, release says %d" % (got["size"], pick["size"]))
        if pick["digest"].startswith("sha256:") and got["sha256"] != pick["digest"][7:].lower():
            raise MeleeError("msg.update_bad_package", "sha256 mismatch")
        data = verify_zip(zp, man)
        _progress("install", total, total)
        # 1. the original is saved (a copy; the binary stays in place until the rename below)
        made_backup = False
        if not ours:
            if not os.path.isfile(backup) or sha256_file(backup) != orig:
                bt = backup + ".pt-new"
                shutil.copy2(binp, bt)
                os.replace(bt, backup)
                made_backup = True
        # 2. our binary: temp file, then atomic rename
        with open(new_tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(new_tmp, 0o755)
        os.replace(new_tmp, binp)
        try:
            _install_files(port, man, hashlib.sha256(data).hexdigest())
        except BaseException:
            try:                                  # back to the original
                if os.path.isfile(backup) and sha256_file(backup) == orig:
                    bt = binp + ".pt-back"
                    shutil.copy2(backup, bt)
                    os.replace(bt, binp)
            except OSError:
                pass
            if not ours:                          # a first-time apply leaves nothing of ours behind
                if made_backup:
                    try:
                        os.remove(backup)
                    except OSError:
                        pass
                shutil.rmtree(os.path.join(gd, HELPER_DIR), ignore_errors=True)
                try:
                    os.remove(os.path.join(gd, MARKER))
                except OSError:
                    pass
            raise
    except MeleeError:
        raise
    except OSError as e:
        raise MeleeError("msg.update_failed", "%s: %s" % (type(e).__name__, str(e)[:160]))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        try:
            os.unlink(new_tmp)
        except OSError:
            pass
        _progress(None)
    _log("patch %s for %s installed (%s)" % (man["version"], man["upstream_tag"], gd))
    out = status()
    out["applied"] = True
    return out


def _install_files(port, man, bin_sha):
    gd = port["gamedir"]
    hd = os.path.join(gd, HELPER_DIR)
    os.makedirs(hd, exist_ok=True)
    hp = os.path.join(hd, HELPER)
    _write_text(hp, helper_text(), None)
    os.chmod(hp, 0o755)
    mk = {"schema": 1, "version": man["version"], "upstream_tag": man["upstream_tag"], "bin_sha256": bin_sha,
          "orig_sha256": man["orig_sha256"], "app": _app_version() or ""}
    mp = os.path.join(gd, MARKER)
    with open(mp + ".tmp", "w") as f:
        json.dump(mk, f, indent=1, sort_keys=True)
    os.replace(mp + ".tmp", mp)
    if port["launcher"]:
        res = hook_install(port["launcher"])
        if res == "no_launch_line":
            _log("Melee.sh has no line that starts the game: the pre-launch menu is not hooked")
    else:
        _log("no Melee.sh found: the pre-launch menu is not hooked")


def remove():
    """Put the original binary back and delete everything the patch added (helper, marker, hook line, backup).
    The user's files (disc image, saves, config) are never touched."""
    port = find_port()
    if not port:
        raise MeleeError("msg.melee_not_installed")
    if not _writable(port):
        raise MeleeError("msg.melee_not_writable", port["gamedir"])
    gd, binp = port["gamedir"], port["bin"]
    backup = os.path.join(gd, BACKUP)
    marker = read_marker(gd)
    try:
        cur = sha256_file(binp)
    except OSError as e:
        raise MeleeError("msg.melee_not_writable", str(e)[:120])
    ours = bool(marker and marker["bin_sha256"] == cur)
    if ours and not os.path.isfile(backup):
        raise MeleeError("msg.melee_no_backup")
    restored = False
    if ours:
        bt = binp + ".pt-back"
        try:
            shutil.copy2(backup, bt)
            os.replace(bt, binp)
        except OSError as e:
            raise MeleeError("msg.update_failed", "%s: %s" % (type(e).__name__, str(e)[:160]))
        restored = True
    if port["launcher"]:
        hook_remove(port["launcher"])
    shutil.rmtree(os.path.join(gd, HELPER_DIR), ignore_errors=True)
    for n in (MARKER, BACKUP):
        try:
            os.remove(os.path.join(gd, n))
        except OSError:
            pass
    _log("patch removed (%s), original %s" % (gd, "restored" if restored else "not ours: left as it was"))
    out = status()
    out["removed"] = True
    out["restored"] = restored
    return out


# ------------------------------------------------------------------ the pre-launch menu process
PRELAUNCH_CODE = ("import sys; sys.path.insert(0, %r); from ui import runner; "
                  "sys.exit(runner.main(['--melee-prelaunch', '--melee-env', %r]))")


def prelaunch_argv(env_file):
    if _test() and os.environ.get("PT_MELEE_PRELAUNCH_CMD"):
        return [os.environ["PT_MELEE_PRELAUNCH_CMD"], env_file]
    return [sys.executable, "-c", PRELAUNCH_CODE % (app_dir(), env_file)]


def prelaunch(env_file, timeout=3600):
    """Run the pre-launch UI. Returns (result dict, exit code): 0 = start the game, 1 = back to Ports, 3 = the
    menu could not run (the launcher then starts the game as stock)."""
    env = dict(os.environ)
    env.update(PIXELTETHER_NO_UPDATE_CHECK="1", PIXELTETHER_NO_SPLASH="1")
    try:
        os.unlink(env_file)
    except OSError:
        pass
    try:
        rc = subprocess.call(prelaunch_argv(env_file), env=env, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        _log("pre-launch menu did not run: %s" % e)
        return {"error": "msg.melee_menu_failed", "detail": str(e)[:120]}, 3
    if rc == 0:
        return {"start": True, "env_file": env_file}, 0
    if rc == 1:
        return {"start": False, "env_file": env_file}, 1
    _log("pre-launch menu exited %s" % rc)
    return {"error": "msg.melee_menu_failed", "detail": "exit %s" % rc}, 3


# ------------------------------------------------------------------ ptctl entry
def main(argv):
    """`melee status [--check] | apply | remove`. Returns (dict, exit code)."""
    args = list(argv)
    sub = args[0] if args else "status"
    try:
        if sub == "status" and set(args[1:]) <= {"--check"}:
            return status(check="--check" in args), 0
        if sub == "apply" and len(args) == 1:
            return apply(), 0
        if sub == "remove" and len(args) == 1:
            return remove(), 0
    except MeleeError as e:
        _log("%s: %s %s" % (sub, e.key, e.detail))
        return {"error": e.key, "detail": e.detail}, 1
    return {"error": "msg.bad_args", "detail": "usage: melee status [--check] | apply | remove"}, 2


if __name__ == "__main__":
    out, code = main(sys.argv[1:])
    print(json.dumps(out))
    sys.exit(code)
