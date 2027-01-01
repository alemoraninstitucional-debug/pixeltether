"""A Vulkan driver for consoles that have none (v0.10.25): malisx2 0.8.1, MIT, from our own repository.

Offered only where everything it needs is there, which its source says (src/kbase/context.c, src/vk/mali_physical_device.c):
  - a 64-bit frontend: it is only made for aarch64;
  - ARM's own kernel driver (/dev/mali0), job manager interface 11.7 or newer. Panfrost and Panthor have no such file;
  - a Mali of architecture 7 (G31, G51, G52, G76) or 9 (G57, G68, G77, G78), by the number the kernel gives;
  - glibc 2.34 or newer, libdrm, libstdc++ and libgcc.
That is only what can be known beforehand. Once downloaded and verified it draws a triangle with this console's GPU in a
process of its own (bin/<arch>/ptvk_probe) and the picture is checked: it is kept only if it is right.

It stays in PixelTether's folders: <conf>/cores/vkdriver, and next to the cores for them alone. No system file, loader
setting or other emulator changes. Any driver the console has already goes first (src/ptvk/ptvk_driver.c looks for the
system's, ARM's libmali, every one registered in icd.d and SP Kit's): this is for where none of them draws. SP Kit's copy of the same driver goes first: where it is there, nothing is offered.
"""
import ctypes
import fcntl
import glob
import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys

try:
    from . import vulkan
except ImportError:
    import vulkan

VERSION = "0.8.1"
NAME = "malisx2 " + VERSION
BASE_URL = "https://raw.githubusercontent.com/alemoraninstitucional-debug/pixeltether/main/drivers/vulkan-malisx2-0.8.1/"
DRIVER, GBM = "malisx2_pixeltether_driver.so", "gbm_pixeltether_driver.so"
# (file in the repository, its sha256, its size, file here, sha256 once unpacked)
FILES = (
    ("libvulkan_malisx2.so.gz.driver", "b2382c848e588a5d2fe2300be7aad159269128aecc2c14de30b2928c35e63292", 5924530, DRIVER, "910481a961bbb50bfac5996ceeb0bfe95d930097383b23728f00f7709e13dd3e"),
    ("libgbm_stub.driver", "9e00fc1201ddb9f5c7c92429978fc02ab87600f5415cfc111c2bc811b4bd9e9c", 66448, GBM, "9e00fc1201ddb9f5c7c92429978fc02ab87600f5415cfc111c2bc811b4bd9e9c"),
)
SIZE = sum(f[2] for f in FILES)
ROOM = 64 << 20
ARCHES = (7, 9)
MIN_UK, MIN_GLIBC = (11, 7), (2, 34)
LIBS = ("libdrm.so.2", "libstdc++.so.6", "libgcc_s.so.1")
VERSION_CHECK = 0xC0048000              # KBASE_IOCTL_VERSION_CHECK: _IOWR(0x80, 0, {u16 major, minor})
SPKIT = "opt/muos/share/emulator/vulkan/lib"


def _root(p):
    return os.path.join(os.environ.get("PIXELTETHER_FW_ROOT") or "/", p)


def store(app_dir):
    return os.path.join(os.path.dirname(vulkan._state(app_dir)), "vkdriver")


def _failed_path(app_dir):
    return os.path.join(os.path.dirname(vulkan._state(app_dir)), "vkdriver-failed.json")


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def ready(app_dir):
    """The whole driver is in the app's store."""
    d = store(app_dir)
    try:
        return all(_sha(os.path.join(d, here)) == sha for _n, _s, _z, here, sha in FILES)
    except OSError:
        return False


# ---- what the console has
def gpu():
    """(name, product number) as the kernel says it: "Mali-G31 1 cores r0p0 0x7093"; (None, None) when it does not."""
    try:
        with open(_root("sys/class/misc/mali0/device/gpuinfo")) as f:
            t = f.read(200)
    except OSError:
        return None, None
    m = re.search(r"^(\S+).*\b0x([0-9A-Fa-f]{4})\b", t)
    return (m.group(1), int(m.group(2), 16)) if m else (None, None)


def kernel_interface():
    """(major, minor) of the Mali driver in the kernel, or None. Any program that draws asks the same."""
    p = _root("dev/mali0")
    try:
        fd = os.open(p, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISCHR(os.fstat(fd).st_mode):
            return None
        return struct.unpack("HH", fcntl.ioctl(fd, VERSION_CHECK, struct.pack("HH", 11, 36)))
    except OSError:
        return None
    finally:
        os.close(fd)


def glibc():
    try:
        m = re.search(r"(\d+)\.(\d+)", os.confstr("CS_GNU_LIBC_VERSION") or "")
    except (OSError, ValueError):
        m = None
    return (int(m.group(1)), int(m.group(2))) if m else None


def missing_libs():
    if sys.maxsize < 2 ** 32:           # a 32-bit Python cannot tell about 64-bit libraries: the drawing test will
        return []
    out = []
    for n in LIBS:
        try:
            ctypes.CDLL(n)
        except OSError:
            out.append(n)
    return out


def check(app_dir, arch):
    """{"offer": bool, "why": why not, "facts"...}. Changes nothing."""
    name, product = gpu()
    uk, libc = kernel_interface(), glibc()
    out = {"offer": False, "why": None, "name": NAME, "size": SIZE, "gpu": name, "kernel": os.uname()[2],
           "mali_interface": "%d.%d" % uk if uk else None, "glibc": "%d.%d" % libc if libc else None}
    if arch != "aarch64":
        out["why"] = "arch"
    elif glob.glob(os.path.join(_root(SPKIT), "libvulkan_malisx2*.so")):
        out["why"] = "spkit"
    elif ready(app_dir):
        out["why"] = "installed"
    elif not uk or uk[0] != MIN_UK[0] or uk < MIN_UK:
        out["why"] = "kernel"
    elif product is None or product >> 12 not in ARCHES:
        out["why"] = "gpu"
    elif not libc or libc < MIN_GLIBC:
        out["why"] = "glibc"
    elif missing_libs():
        out["why"] = "libs"
    elif not os.path.isfile(vulkan.probe_path(app_dir, arch)):
        out["why"] = "probe"
    elif _failed(app_dir) == _here():
        out["why"] = "failed_before"
    else:
        try:
            os.makedirs(os.path.dirname(store(app_dir)), exist_ok=True)
            if shutil.disk_usage(os.path.dirname(store(app_dir))).free < ROOM:
                out["why"] = "space"
        except OSError:
            out["why"] = "space"
    out["offer"] = out["why"] is None
    return out


def _here():
    return {"driver": VERSION, "kernel": os.uname()[2]}


def _failed(app_dir):
    try:
        with open(_failed_path(app_dir)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---- download, test, keep
def install(app_dir, arch, fetch, accept, log=lambda m: None):
    """{"ok": bool, "reason", "gpu"}. Downloads, verifies, draws with it, and only then keeps it."""
    c = check(app_dir, arch)
    if not c["offer"]:
        return {"ok": c["why"] == "installed", "reason": c["why"]}
    d = store(app_dir)
    tmp = d + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        os.makedirs(tmp)
        for name, sha, size, here, out_sha in FILES:
            p = os.path.join(tmp, name)
            fetch(BASE_URL + name, dest=p, limit=size, accept=accept)
            if _sha(p) != sha:
                raise ValueError("%s: SHA-256 does not match" % name)
            q = os.path.join(tmp, here)
            if ".gz" in name:
                with gzip.open(p, "rb") as src, open(q, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                os.unlink(p)
            else:
                os.rename(p, q)
            if _sha(q) != out_sha:
                raise ValueError("%s: SHA-256 does not match once unpacked" % name)
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        log("vulkan driver: download failed: %s" % (getattr(e, "detail", None) or e))
        return {"ok": False, "reason": "download", "detail": str(getattr(e, "detail", None) or e)[:160],
                "error": getattr(e, "key", None)}
    got = vulkan.probe(app_dir, arch, tmp, log)
    if not got or os.path.dirname(got[0]) != tmp:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            with open(_failed_path(app_dir), "w") as f:
                json.dump(_here(), f)
        except OSError:
            pass
        log("vulkan driver: %s does not draw right on this console: removed" % NAME)
        return {"ok": False, "reason": "draws_wrong"}
    shutil.rmtree(d, ignore_errors=True)
    os.rename(tmp, d)
    log("vulkan driver: %s kept; it drew right: %s" % (NAME, got[1]))
    vulkan.detect(app_dir, arch)
    return {"ok": True, "reason": None, "gpu": got[1]}


# ---- next to the cores
def place(app_dir, cores_dir):
    """Copy the driver next to the cores, where the Vulkan ones look for it. True when it is there."""
    if not ready(app_dir):
        return False
    for _n, _s, _z, here, sha in FILES:
        dst = os.path.join(cores_dir, here)
        if os.path.isfile(dst) and not os.path.islink(dst) and _sha(dst) == sha:
            continue
        tmp = os.path.join(cores_dir, ".%s.pt-tmp%d" % (here, os.getpid()))
        try:
            shutil.copyfile(os.path.join(store(app_dir), here), tmp)
            if _sha(tmp) != sha:
                raise OSError("bad copy of %s" % here)
            with open(tmp, "rb") as f:
                os.fsync(f.fileno())
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return True


def have(app_dir):
    """This app put a driver here, this version of it or the one of another version of the app. SP Kit's is never that."""
    return os.path.isfile(os.path.join(store(app_dir), DRIVER))


def ours(app_dir):
    """{file name: SHA-256s} of the copies that are this app's: what it has in its store now, and this version's."""
    out = {here: {sha} for _n, _s, _z, here, sha in FILES}
    for here in out:
        p = os.path.join(store(app_dir), here)
        if os.path.isfile(p):
            out[here].add(_sha(p))
    return out


def forget(app_dir):
    """Take the driver out of the app's store. conf/ goes from version to version of the app, so this is the only way out."""
    d, gone = store(app_dir), []
    for p in (d, d + ".part"):
        if os.path.isdir(p) and not os.path.islink(p):
            gone += [os.path.join(p, n) for n in sorted(os.listdir(p))]
            shutil.rmtree(p)
    return gone


def unplace(cores_dir, known=None):
    """Take our copies (and nothing else of that name) out of a cores folder. ``known``: ours()."""
    gone = []
    for _n, _s, _z, here, sha in FILES:
        p = os.path.join(cores_dir, here)
        if os.path.isfile(p) and not os.path.islink(p) and _sha(p) in (known or {}).get(here, {sha}):
            os.unlink(p)
            gone.append(p)
    return gone
