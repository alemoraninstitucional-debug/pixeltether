"""Downloadable Wi-Fi drivers, used in memory only while the user is in Wi-Fi (v0.10.12).

Field (Anbernic RG353V, dArkOS, kernel 5.10.226, RTL8821CS over SDIO): with dArkOS' Realtek driver (8821cs v5.12)
the phone room's data arrived 40-90 ms late in bursts whatever the power settings, and the console lost about half
of its screen refreshes. With rtw88 (Linux's own driver for the chip, github.com/lwfinger/rtw88 built for that
kernel) it lost about 4%.

The catalog (wifi_drivers.json, shipped with the app) lists driver packages built for one exact kernel each (release
and vermagic, firmware family, SoC) and the chips they drive (SDIO / USB ids), with the SHA-256 of every file. The
files live in the repository's drivers/<id>/ folder. Flow:
  * Wi-Fi > Advanced shows what this console has and offers the matching package; "download" stores it in the app's
    own config folder (conf/wifi-drivers/<id>/, kept across app updates); "remove" deletes it.
  * Entering Wi-Fi from the main menu ("load"): the original module is unloaded and the package's modules inserted,
    IN MEMORY ONLY; firmware comes from /tmp through firmware_class's extra path. Nothing is installed in the system.
  * Leaving Wi-Fi or the app ("release") puts the original back, unless a link is still running (the game runs
    after the app closes): then the link daemon puts it back when the link ends. A reboot always brings the original.
  * After a crash, the next app start puts the original back (marker file in the state folder).
Every step checks the kernel, its build, the chip, the module currently loaded and each file's SHA-256 again; any
failure puts the original driver back. Switch off: settings.json "wifi_driver": "original".
"""
import json
import os
import re
import shutil
import time

import broker
import net_common as nc

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(HERE)
CATALOG_FILE = os.path.join(HERE, "wifi_drivers.json")
FW_DIR = "/tmp/pixeltether-wifi-fw"
MARKER = "wifi-driver.json"
MAX_FILE = 16 << 20
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SOCS = ("rk3566", "rk3568", "rk3326", "rk3399", "rk3588", "h700", "a133")


def _test():
    return broker._test_mode()


def _sys(p):
    root = os.environ.get("PT_SYS_ROOT") if _test() else None
    return (root or "") + p


def _read(p, limit=4096):
    try:
        with open(p, "rb") as f:
            return f.read(limit).decode("utf-8", "replace").replace("\0", " ").strip()
    except OSError:
        return None


# -------------------------------------------------------------------------------------------- catalog
def _bundled_path():
    return (os.environ.get("PT_WIFI_CATALOG") if _test() else None) or CATALOG_FILE


def _cached_path():
    return os.path.join(store_dir(), "catalog.json")


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and isinstance(data.get("packages"), list) else None
    except (OSError, ValueError):
        return None


def catalog():
    """The newest catalog: the one downloaded from the repository at the last update check (drivers added after
    this release), else the one shipped with the app. Same trust as app updates: HTTPS from the repository, and
    every file is checked against its SHA-256 before it is used."""
    bundled = _load(_bundled_path()) or {}
    data = _load(_cached_path()) or bundled
    if not data:
        return {"base_url": None, "packages": []}
    data = dict(data, base_url=bundled.get("base_url") or data.get("base_url"))   # files only from our repository
    pk = [p for p in data.get("packages") or [] if isinstance(p, dict) and ID_RE.fullmatch(str(p.get("id", "")))
          and p.get("files") and p.get("modules")
          and all(NAME_RE.fullmatch(n) for n in p["files"])
          and all(NAME_RE.fullmatch(m) for m in list(p["modules"]) + list(p.get("replaces") or []))
          and all(m + ".ko" in p["files"] for m in p["modules"])
          and all(src in p["files"] for src, _ in p.get("firmware") or [])]
    return {"base_url": data.get("base_url"), "packages": pk}


def refresh_catalog(log=None, fetcher=None):
    """Update check: download drivers/catalog.json from the repository; kept only if it parses and is valid."""
    base = (_load(_bundled_path()) or {}).get("base_url")
    if not base:
        return False
    import updater
    fetch = fetcher or updater.fetch
    os.makedirs(store_dir(), exist_ok=True)
    tmp = _cached_path() + ".part"
    try:
        fetch(base.rstrip("/") + "/catalog.json", dest=tmp, limit=1 << 20, accept=updater.ACCEPT_BIN, timeout=15)
        data = _load(tmp)
        if data is None:
            raise ValueError("not a catalog")
        os.replace(tmp, _cached_path())
    except Exception as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        (log or (lambda m: None))("wifi driver: catalog not refreshed (%s)" % str(e)[:120])
        return False
    (log or (lambda m: None))("wifi driver: catalog refreshed (%d packages)" % len(data["packages"]))
    return True


def package(pid):
    for p in catalog()["packages"]:
        if p["id"] == pid:
            return p
    return None


def _conf():
    return os.environ.get("PIXELTETHER_CONF_DIR") or os.path.join(APP_DIR, "conf")


def store_dir(pid=None):
    d = os.path.join(_conf(), "wifi-drivers")
    return os.path.join(d, pid) if pid else d


def pref():
    """settings.json "wifi_driver": "auto" (default: use a downloaded driver in Wi-Fi) or "original" (never)."""
    try:
        with open(os.path.join(_conf(), "settings.json"), encoding="utf-8") as f:
            v = json.load(f).get("wifi_driver")
    except (OSError, ValueError, AttributeError):
        v = None
    return "original" if v == "original" else "auto"


# -------------------------------------------------------------------------------------------- this console
def _kernel_release():
    if _test() and os.environ.get("PT_FAKE_UNAME_R"):
        return os.environ["PT_FAKE_UNAME_R"]
    return os.uname().release


def loaded_modules():
    try:
        return set(os.listdir(_sys("/sys/module")))
    except OSError:
        return set()


def _ids(base, vfile, dfile):
    out = set()
    try:
        names = os.listdir(base)
    except OSError:
        return out
    for n in names:
        v, d = _read(os.path.join(base, n, vfile), 16), _read(os.path.join(base, n, dfile), 16)
        if v and d:
            out.add("%s:%s" % (v.lower().replace("0x", "").zfill(4), d.lower().replace("0x", "").zfill(4)))
    return out


def chips():
    """{"sdio": {"024c:c821", ...}, "usb": {...}}: every SDIO function and USB device, with or without a driver."""
    return {"sdio": _ids(_sys("/sys/bus/sdio/devices"), "vendor", "device"),
            "usb": _ids(_sys("/sys/bus/usb/devices"), "idVendor", "idProduct")}


def _soc():
    comp = _read(_sys("/proc/device-tree/compatible")) or ""
    for s in SOCS:
        if s in comp:
            return s
    return None


def _firmware():
    if _test() and os.environ.get("PT_FAKE_FIRMWARE"):
        return os.environ["PT_FAKE_FIRMWARE"]
    try:
        import firmware
        return firmware.detect().get("id")
    except Exception:
        return None


def _kernel_vermagic(prefer):
    """vermagic of a loadable module of the running kernel (the one being replaced first)."""
    cands = list(prefer) + sorted(m for m in loaded_modules() if os.path.exists(_sys("/sys/module/%s/initstate" % m)))
    for m in cands[:8]:
        vm = broker.module_vermagic(m)
        if vm:
            return vm.strip()
    return None


def _compatible():
    return _read(_sys("/proc/device-tree/compatible")) or ""


_KSYMS = {}


def _kallsyms():
    """Names in /proc/kallsyms (addresses are hidden to non-root; names are enough): tells kernel builds of the same
    release apart (e.g. NL80211_TESTMODE changes struct cfg80211_ops)."""
    if "names" not in _KSYMS:
        names = set()
        try:
            with open(_sys("/proc/kallsyms"), "rb") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 3:
                        names.add(parts[2].decode("ascii", "replace"))
        except OSError:
            pass
        _KSYMS["names"] = names
    return _KSYMS["names"]


def _app_version():
    try:
        import contract
        return tuple(int(x) for x in contract.APP_VERSION.split(".")[:3])
    except Exception:
        return (0, 0, 0)


def _gates_ok(p):
    """Extra checks of newer catalog entries (v0.10.13 format; older apps never match them: their "kernel" field
    carries a suffix no running kernel has)."""
    need = p.get("needs_app")
    if need:
        try:
            if tuple(int(x) for x in str(need).split(".")[:3]) > _app_version():
                return False
        except ValueError:
            return False
    dt = p.get("dt_any")
    if dt and not any(s in _compatible() for s in dt):
        return False
    if p.get("kallsyms_present") or p.get("kallsyms_absent"):
        names = _kallsyms()
        if not names:
            return False
        if any(n not in names for n in p.get("kallsyms_present") or []):
            return False
        if any(n in names for n in p.get("kallsyms_absent") or []):
            return False
    return True


def detect():
    return {"firmware": _firmware(), "soc": _soc(), "kernel": _kernel_release(), "chips": chips(),
            "loaded": loaded_modules()}


def _chip_of(pkg, det):
    have = det["chips"].get(pkg.get("bus"), set())
    for i in pkg.get("ids") or []:
        if i.lower() in have:
            return i.lower()
    return None


def match(det=None):
    """(package, None) for this console, else (None, reason): no_catalog, no_package (nothing for this firmware, SoC,
    kernel and chip), kernel_build (same release, another build)."""
    det = det or detect()
    pks = catalog()["packages"]
    if not pks:
        return None, "no_catalog"
    why = "no_package"
    act = active()
    for p in pks:
        if det["kernel"] != (p.get("kernel_release") or p.get("kernel")) or not _chip_of(p, det):
            continue
        if p.get("os") and det["firmware"] not in p["os"]:
            continue
        if p.get("soc") and det["soc"] not in p["soc"]:
            continue
        if not _gates_ok(p):
            continue
        if act == p["id"]:
            return p, None
        rep = [m for m in p.get("replaces") or [] if m in det["loaded"]]
        vm = _kernel_vermagic(rep)
        if vm is None or vm != p.get("vermagic"):
            why = "kernel_build"
            continue
        return p, None
    return None, why


def _files_ok(pkg, d):
    for name, want in (pkg.get("files") or {}).items():
        if broker.file_sha256(os.path.join(d, name)) != want:
            return False
    return bool(pkg.get("files"))


def downloaded(pkg):
    return _files_ok(pkg, store_dir(pkg["id"]))


# -------------------------------------------------------------------------------------------- state
def _marker_path():
    return os.path.join(nc.state_dir(), MARKER)


def marker():
    try:
        with open(_marker_path()) as f:
            m = json.load(f)
        return m if isinstance(m, dict) and package(m.get("id")) else None
    except (OSError, ValueError):
        return None


def _write_marker(m):
    nc.ensure_state_dir()
    tmp = _marker_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(m, f)
    os.replace(tmp, _marker_path())


def _clear_marker():
    try:
        os.unlink(_marker_path())
    except OSError:
        pass


def active():
    """Id of the package loaded now (marker written and its last module in the kernel), else None."""
    m = marker()
    if m and package(m["id"])["modules"][-1] in loaded_modules():
        return m["id"]
    return None


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def status():
    det = detect()
    p, why = match(det)
    out = {"firmware": det["firmware"], "soc": det["soc"], "kernel": det["kernel"],
           "chips": {k: sorted(v)[:12] for k, v in det["chips"].items()},
           "pref": pref(), "active": active(), "available": None, "reason": why}
    if p:
        out["available"] = {"id": p["id"], "name": p.get("name") or p["id"], "status": p.get("status", "untested"),
                            "size": int(p.get("size") or 0), "downloaded": downloaded(p), "chip": _chip_of(p, det)}
    return out


# -------------------------------------------------------------------------------------------- actions
def download(log=None, fetcher=None):
    log = log or (lambda m: None)
    p, why = match()
    if not p:
        return {"ok": False, "reason": why}
    base = catalog().get("base_url")
    if not base:
        return {"ok": False, "reason": "no_catalog"}
    import updater
    fetch = fetcher or updater.fetch
    d = store_dir(p["id"])
    tmp = d + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        for name, want in p["files"].items():
            url = "%s/%s/%s" % (base.rstrip("/"), p["id"], name)
            fetch(url, dest=os.path.join(tmp, name), limit=MAX_FILE, accept=updater.ACCEPT_BIN)
            if broker.file_sha256(os.path.join(tmp, name)) != want:
                raise ValueError("%s: SHA-256 does not match the catalog" % name)
        shutil.rmtree(d, ignore_errors=True)
        os.replace(tmp, d)
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        log("wifi driver: download of %s failed: %s" % (p["id"], e))
        return {"ok": False, "reason": "download", "detail": str(e)[:160]}
    log("wifi driver: %s downloaded (%d files)" % (p["id"], len(p["files"])))
    return {"ok": True, "id": p["id"]}


def remove(log=None):
    if marker():
        release(log, force=True)
    for n in os.listdir(store_dir()) if os.path.isdir(store_dir()) else []:
        if n != "catalog.json":
            shutil.rmtree(os.path.join(store_dir(), n), ignore_errors=True)
    (log or (lambda m: None))("wifi driver: downloaded drivers removed")
    return {"ok": True}


def _iface_up():
    try:
        return any(os.path.isdir(os.path.join(nc.sysfs_net(), n, "wireless")) for n in os.listdir(nc.sysfs_net()))
    except OSError:
        return False


def step(phase):
    """driver-progress.json next to status.json: what is being done, for the app's driver screen. Never fails."""
    p = os.path.join(os.path.dirname(os.environ.get("PIXELTETHER_STATUS") or "/tmp/pixeltether/status.json"), "driver-progress.json")
    try:
        if phase is None:
            os.unlink(p)
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w") as f:
            json.dump({"phase": phase}, f)
        os.replace(p + ".tmp", p)
    except OSError:
        pass


def _wait_iface(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not _iface_up():
        time.sleep(0.5)
    return _iface_up()


def load(holder=None, log=None):
    """Entering Wi-Fi: swap to the downloaded driver for this console. Never raises; not loaded keeps the original."""
    log = log or (lambda m: None)
    try:
        if pref() == "original":
            return {"loaded": False, "reason": "original"}
        p, why = match()
        if not p:
            return {"loaded": False, "reason": why}
        if active() == p["id"]:
            _write_marker({"id": p["id"], "holder": holder})
            return {"loaded": True, "id": p["id"], "already": True}
        if not downloaded(p):
            return {"loaded": False, "reason": "not_downloaded"}
        _write_marker({"id": p["id"], "holder": holder})     # first: a crash mid-swap is undone at the next start
        step("load")
        rc, out = broker.wifi_driver_swap(p["id"], "load")
        if rc:
            _clear_marker()
            log("wifi driver: %s failed (%s): original driver back" % (p["id"], out[-160:]))
            return {"loaded": False, "reason": "failed", "detail": out[-160:]}
        step("validate")
        up = _wait_iface(25)
        time.sleep(0 if _test() else 4)                  # NetworkManager / the supplicant pick the interface up
        if not up:
            log("wifi driver: %s loaded, but no Wi-Fi interface came up in 25 s" % p["id"])
        log("wifi driver: %s loaded (in memory; the original comes back when leaving Wi-Fi)" % p["id"])
        return {"loaded": True, "id": p["id"]}
    except Exception as e:  # pragma: no cover - a driver problem must never block Wi-Fi
        log("wifi driver: skipped (%s)" % e)
        return {"loaded": False, "reason": "error"}
    finally:
        step(None)


def _restore(m, log):
    rc, out = broker.wifi_driver_swap(m["id"], "restore")
    _clear_marker()
    log("wifi driver: original driver back%s" % ("" if rc == 0 else " (%s)" % out[-120:]))
    return rc == 0


def release(log=None, force=False):
    """Leaving Wi-Fi / the app: original driver back now, or when the running link ends."""
    log = log or (lambda m: None)
    m = marker()
    if not m:
        return {"restored": False, "loaded": False}
    if not force:
        import linkd
        if linkd.daemon_alive()[0]:
            m["holder"] = None
            _write_marker(m)
            log("wifi driver: kept while the link runs; the original comes back when it ends")
            return {"restored": False, "loaded": True, "deferred": True}
    try:
        step("restore")
        ok = _restore(m, log)
        step("validate")
        up = _wait_iface(15)
        if not up:
            log("wifi driver: the original driver shows no Wi-Fi interface yet")
        return {"restored": ok, "loaded": False}
    finally:
        step(None)


def after_link(log=None):
    """Link daemon end: put the original back unless the app is still in Wi-Fi (it holds the driver)."""
    m = marker()
    if m and not (m.get("holder") and _alive(m["holder"])):
        _restore(m, log or (lambda s: None))


def recover(log=None):
    """App start: a driver left loaded by a crash (no link, no live holder) goes back to the original."""
    m = marker()
    if not m:
        return False
    import linkd
    if linkd.daemon_alive()[0] or (m.get("holder") and _alive(m["holder"])):
        return False
    return _restore(m, log or (lambda s: None))
