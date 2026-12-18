"""PixelTether Network Broker: the ONLY place that runs privileged commands.

A CLOSED list of operations (OPS below). Every operation validates its parameters, builds a
fixed argv from a template and runs it. There is no function that takes a caller-supplied
command line, no shell, and nothing received from the remote console ever reaches this module
(the broker is called by linkd/ptctl on behalf of the LOCAL user only).

Privilege selection (contract section 7), see privilege():
  euid 0            -> direct
  PT_ESUDO (non-empty, validated: sudo|doas + -n/-E/--preserve-env[=LIST]) -> that wrapper
                      (always non-interactive; must pass a `true` probe)
  PT_ESUDO empty/rejected -> plain `sudo -n id -u` (absolute sudo from SYSTEM_PATH) when it really
                      yields uid 0 without a password (ArkOS/dArkOS ports call sudo directly; field
                      report RG353V). A stub sudo (ROCKNIX/AmberELEC) fails that probe.
  otherwise         -> none (callers report msg.no_root).

Elevating the whole Python process (ptctl re-exec) is the one place where Python code that may
live on a writable SD card runs as root. elevate_argv() mitigates that (resolved script path,
refuses group/world-writable backend files, isolated interpreter, scrubbed environment); the
residual risk is documented in docs/NETWORK-BROKER.md.

Test-only: PT_ALLOW_TEST=1 lets PATH and PT_* overrides through; production uses a fixed PATH.
"""
import ipaddress
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time

import contract
import ptlog

HERE = os.path.dirname(os.path.abspath(__file__))
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


class BrokerError(Exception):
    """Validation / privilege failure. key is a msg.* key."""

    def __init__(self, key, detail=""):
        Exception.__init__(self, key + (": " + detail if detail else ""))
        self.key = key
        self.detail = detail
        ptlog.log("BrokerError %s %s" % (key, detail))


def _test_mode():
    return os.environ.get("PT_ALLOW_TEST") == "1"


# ================================================================== validators
IFACE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,15}$")
AP_IFACE_RE = re.compile(r"^ptap[0-9]{1,2}$")
MAC_RE = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$", re.I)
NAME_RE = re.compile(r"^[A-Za-z0-9_.\- ]{1,32}$")
# Wi-Fi channel centre frequencies PixelTether may ever ask for: 2.4 GHz ch 1-11, 5 GHz non-DFS.
ALLOWED_FREQ = (2412, 2417, 2422, 2427, 2432, 2437, 2442, 2447, 2452, 2457, 2462,
                5180, 5200, 5220, 5240, 5745, 5765, 5785, 5805, 5825)
PROFILE_SETTINGS = {"power_save": ("on", "off")}


def v_iface(x):
    if not isinstance(x, str) or not IFACE_RE.fullmatch(x) or x in (".", ".."):
        raise BrokerError("msg.bad_args", "interface name")
    return x


def v_ap_iface(x):
    if not isinstance(x, str) or not AP_IFACE_RE.fullmatch(x):
        raise BrokerError("msg.bad_args", "ap interface name")
    return x


def v_mac(x):
    if not isinstance(x, str) or not MAC_RE.fullmatch(x):
        raise BrokerError("msg.bad_args", "mac address")
    return x.lower()


def v_ipv4(x, networks=None):
    """A dotted-quad IPv4 address inside one of the contract subnets."""
    try:
        if not isinstance(x, str) or not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", x):
            raise ValueError
        ip = ipaddress.IPv4Address(x)
    except ValueError:
        raise BrokerError("msg.bad_args", "ipv4 address")
    nets = networks or contract.ALLOWED_NETWORKS
    if not any(ip in n for n in nets):
        raise BrokerError("msg.bad_args", "address outside the PixelTether subnets")
    if any(ip == n.network_address or ip == n.broadcast_address for n in nets if ip in n):
        raise BrokerError("msg.bad_args", "network/broadcast address")
    return str(ip)


def is_usb_link_iface(iface):
    """True for the USB link interfaces WE create/use: a USB-ethernet host interface (cdc_ncm,
    cdc_ether, rndis_host, cdc_eem) or our own gadget's function interface. Nothing else may carry a
    169.254.0.0/16 address configured by us."""
    try:
        v_iface(iface)
        import net_usb
        return net_usb.is_usb_link_iface(iface)
    except Exception:
        return False


def v_cidr(x, iface=None):
    """CIDR inside the contract subnets; 169.254.N.x/24 only together with a USB link interface."""
    if not isinstance(x, str) or x.count("/") != 1:
        raise BrokerError("msg.bad_args", "cidr")
    ip, plen = x.split("/")
    if plen != str(contract.PREFIX_LEN):
        raise BrokerError("msg.bad_args", "prefix length")
    try:
        link_local = re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip) and ipaddress.IPv4Address(ip) in contract.LINKLOCAL_NETWORK
    except ValueError:
        link_local = False
    if link_local:
        if not iface or not is_usb_link_iface(iface):
            raise BrokerError("msg.bad_args", "link-local address only on the usb link interface")
        if ip.rsplit(".", 1)[1] in ("0", "255"):
            raise BrokerError("msg.bad_args", "network/broadcast address")
        return "%s/%s" % (ip, plen)
    return "%s/%s" % (v_ipv4(ip), plen)


def v_freq(x):
    if isinstance(x, bool) or not isinstance(x, int) or x not in ALLOWED_FREQ:
        raise BrokerError("msg.bad_args", "frequency not in allow-list")
    return x


def v_int(x, lo, hi, what):
    if isinstance(x, bool) or not isinstance(x, int) or not lo <= x <= hi:
        raise BrokerError("msg.bad_args", what)
    return x


def v_state_path(p):
    """Absolute path inside the PixelTether state directory (no symlink escape)."""
    import net_common as nc  # local: net_common imports this module
    if not isinstance(p, str) or "\0" in p or not os.path.isabs(p):
        raise BrokerError("msg.bad_args", "path")
    base = os.path.realpath(nc.state_dir())
    real = os.path.realpath(p)
    if os.path.dirname(real) != base:
        raise BrokerError("msg.bad_args", "path outside state dir")
    return p


# ================================================================== privilege
_AUTH_CACHE = {}
ESUDO_OK_FLAGS = {"-n", "-E", "--non-interactive", "--preserve-env"}
ESUDO_ENV_RE = re.compile(r"^--preserve-env=[A-Za-z0-9_,]{1,200}$")   # PortMaster: sudo --preserve-env=...


def parse_esudo(value):
    """Validated list for PT_ESUDO, or None. Only sudo/doas with harmless flags are accepted."""
    if not value or not value.strip():
        return None
    try:
        toks = shlex.split(value)
    except ValueError:
        return None
    if not toks or os.path.basename(toks[0]) not in ("sudo", "doas"):
        return None
    if "/" in toks[0] and os.path.dirname(toks[0]) not in ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin"):
        return None                       # a path to some other directory is not a sudo we trust
    if any(t not in ESUDO_OK_FLAGS and not ESUDO_ENV_RE.fullmatch(t) for t in toks[1:]):
        return None
    if os.path.basename(toks[0]) == "sudo" and "-n" not in toks and "--non-interactive" not in toks:
        toks.insert(1, "-n")                      # never prompt for a password
    return toks


def _plain_run(argv, timeout=8, input=None):
    """Execute a fully built argv. Private: only the operations below call it."""
    t0 = time.monotonic()
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=timeout, input=input,
                           stdin=subprocess.DEVNULL if input is None else None,
                           env=_child_env())
        res = p.returncode, p.stdout.strip()
    except subprocess.TimeoutExpired:
        res = 124, os.path.basename(argv[0]) + ": timeout"
    except OSError as e:
        res = 126, str(e)
    ptlog.log_exec([mask_text(a) for a in argv], res[0], time.monotonic() - t0, mask_text(res[1]))   # redacted
    return res


def _child_env():
    if _test_mode():
        return dict(os.environ)
    return {"PATH": SYSTEM_PATH, "LC_ALL": "C", "LANG": "C"}


def which(name):
    path = os.environ.get("PATH", "") + ":/usr/sbin:/sbin:/usr/local/sbin" if _test_mode() else SYSTEM_PATH
    return shutil.which(name, path=path)


_SUDO_WHY = []


def _sudo_n_prefix():
    """["/abs/sudo", "-n"] when a real sudo gives root without a password, else None. The probe
    (`sudo -n id -u` == 0) also rejects stub sudo scripts that merely exec their arguments."""
    _SUDO_WHY[:] = []
    exe = which("sudo")
    if not exe:
        _SUDO_WHY.append("sudo not installed")
        return None
    rc, out = _plain_run([exe, "-n", "id", "-u"], timeout=4)
    if rc == 0 and out.strip().splitlines()[-1:] == ["0"]:
        return [exe, "-n"]
    if "password" in out.lower():
        _SUDO_WHY.append("sudo needs a password")
    elif rc == 0:
        _SUDO_WHY.append("sudo is a stub: did not give uid 0")
    else:
        _SUDO_WHY.append("sudo -n id -u rc=%s" % rc)
    return None


def auth_mode(refresh=False):
    """("root"|"esudo"|"sudo-n"|"none", prefix list or None)."""
    if os.geteuid() == 0:
        return "root", []
    if os.environ.get("PT_NO_SUDO"):
        return "none", None
    if refresh or "v" not in _AUTH_CACHE:
        res = ("none", None)
        why = []
        raw = os.environ.get("PT_ESUDO", "")
        es = parse_esudo(raw)
        if not raw.strip():
            why.append("PT_ESUDO empty")
        elif not es:
            why.append("PT_ESUDO rejected (not a plain sudo/doas with harmless flags)")
        elif not which(es[0]):
            why.append("PT_ESUDO program %s not found" % es[0])
        else:
            rc, _ = _plain_run([which(es[0])] + es[1:] + ["true"], timeout=4)
            if rc == 0:
                res = ("esudo", [which(es[0])] + es[1:])
                why.append("PT_ESUDO works")
            else:
                why.append("PT_ESUDO probe failed rc=%s" % rc)
        if res[0] == "none":
            # PT_ESUDO empty or rejected: ArkOS/dArkOS launchers may not export it although their
            # user has passwordless sudo. Only a sudo that really works counts.
            pre = _sudo_n_prefix()
            if pre:
                res = ("sudo-n", pre)
                why.append("plain sudo -n works")
            else:
                why.append("no usable sudo (%s)" % (_SUDO_WHY[0] if _SUDO_WHY else "?"))
        _AUTH_CACHE["v"] = res
        ptlog.log("auth_mode=%s euid=%d prefix=%s because: %s" % (res[0], os.geteuid(), res[1], "; ".join(why)))
    return _AUTH_CACHE["v"]


def privilege():
    """(mode, prefix). Contract section 7 order: root, PT_ESUDO, sudo -n, none."""
    return auth_mode()


def can_elevate():
    return auth_mode()[0] in ("root", "esudo", "sudo-n")


def reset_cache():
    _AUTH_CACHE.clear()


# ---------------------------------------------------------------- elevation of the python process
# Filesystems that cannot store Unix owner/mode: every file reports one fixed mode (usually 0777)
# and the mount's uid. ArkOS/dArkOS keep the ports folder on the ROMS partition (exFAT/vfat), so the
# writable-bit / owner check is meaningless there and would make elevation impossible.
NO_UNIX_PERMS_FS = frozenset(("vfat", "exfat", "msdos", "ntfs", "ntfs3", "fuseblk", "fuse.exfat",
                              "fuse.ntfs-3g", "ntfs-3g", "fat", "umsdos"))
INTEGRITY_NOTES = []


def _mount_table():
    """[(mountpoint, fstype)] from /proc/self/mountinfo (or /proc/mounts). Test hook: PT_MOUNTINFO
    (honoured only with PT_ALLOW_TEST=1) names a file in either format."""
    paths = ["/proc/self/mountinfo", "/proc/mounts"]
    if _test_mode() and os.environ.get("PT_MOUNTINFO"):
        paths = [os.environ["PT_MOUNTINFO"]]
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        table = []
        for line in lines:
            parts = line.split()
            if len(parts) >= 9 and "-" in parts[6:]:         # mountinfo: "... - fstype source opts"
                try:
                    dash = parts.index("-", 6)
                    mp, fs = parts[4], parts[dash + 1]
                except (ValueError, IndexError):
                    continue
            elif len(parts) >= 3:                              # /proc/mounts: "dev mp fstype opts"
                mp, fs = parts[1], parts[2]
            else:
                continue
            mp = re.sub(r"[\\]([0-7]{3})", lambda m: chr(int(m[1], 8)), mp)
            table.append((mp, fs.lower()))
        if table:
            return table
    return []


def fs_type_of(path):
    """Filesystem type of the mount that contains path (longest mount point wins), or None."""
    real = os.path.realpath(path)
    best, fs = -1, None
    for mp, t in _mount_table():
        if (real == mp or real.startswith(mp.rstrip("/") + "/") or mp == "/") and len(mp) > best:
            best, fs = len(mp), t
    return fs


def _note(msg):
    if msg not in INTEGRITY_NOTES:
        INTEGRITY_NOTES.append(msg)
        ptlog.log(msg)


def _unsafe_mode(path):
    try:
        m = os.stat(path).st_mode
    except OSError:
        return True
    return bool(m & (stat.S_IWGRP | stat.S_IWOTH)) and not (stat.S_ISDIR(m) and m & stat.S_ISVTX)


def check_backend_integrity(root=None):
    """Return a list of problems (empty = ok): backend dir/app dir/*.py/__pycache__ must not be
    group- or world-writable and must be owned by root or the invoking user. Paths on a filesystem
    that cannot store Unix permissions (vfat/exfat/ntfs...) are skipped (and the skip is logged):
    there every file shows mode 0777 whatever its real protection."""
    root = os.path.realpath(root or HERE)
    problems = []
    dirs = [root, os.path.dirname(root)]
    pyc = os.path.join(root, "__pycache__")
    if os.path.isdir(pyc):
        dirs.append(pyc)
    files = [os.path.join(root, n) for n in sorted(os.listdir(root)) if n.endswith(".py")]
    skipped = {}

    def skip(p):
        fs = fs_type_of(p)
        if fs in NO_UNIX_PERMS_FS:
            skipped.setdefault(fs, p)
            return True
        return False

    for p in dirs + files:
        if skip(p):
            continue
        if _unsafe_mode(p):
            problems.append("group/world-writable: " + p)
            continue
        try:
            uid = os.stat(p).st_uid
        except OSError:
            continue
        if uid not in (0, os.geteuid()):
            problems.append("foreign owner (uid %d): %s" % (uid, p))
    if os.path.isdir(pyc):
        for n in os.listdir(pyc):
            q = os.path.join(pyc, n)
            if not skip(q) and _unsafe_mode(q):
                problems.append("group/world-writable: " + q)
    for fs, p in skipped.items():
        _note("integrity check skipped on %s (cannot store unix permissions): %s" % (fs, p))
    return problems


FORWARD_ENV = ("PIXELTETHER_STATUS", "PIXELTETHER_CONF_DIR", "PIXELTETHER_LOG_DIR")

# Closed list of what may run elevated: script basename -> argv validator.
# ptctl.py validates its own closed COMMANDS table; cores.py may only act on a manifest entry id.
_EID = re.compile(r"[0-9a-f]{12}")


def _cores_argv_ok(argv):
    a = list(argv)
    if a == ["_probe"] or a == ["_priv", "ovl", "up"] or a == ["_priv", "ovl", "down"]:
        return True      # _priv ovl up|down: Knulli boot-overlay activation (exact lists only)
    if len(a) in (3, 4) and a[0] == "_priv" and a[1] in ("replace", "restore") and _EID.fullmatch(a[2]):
        return len(a) == 3 or a[3] == "--force"
    return False


ELEVATE_ENTRIES = {
    "ptctl.py": lambda argv: all(isinstance(x, str) for x in argv),
    "cores.py": _cores_argv_ok,
}


def elevate_argv(script, argv):
    """argv that re-runs `script argv...` as root, or raises BrokerError(msg.no_root)."""
    check = ELEVATE_ENTRIES.get(os.path.basename(os.path.realpath(script)))
    if check is None or not check(argv):
        raise BrokerError("msg.no_root", "elevation not allowed for %s" % os.path.basename(script))
    mode, prefix = auth_mode()
    if mode == "root":
        return [sys.executable, os.path.realpath(script)] + list(argv)
    if mode == "none" or not prefix:
        raise BrokerError("msg.no_root")
    real = os.path.realpath(script)
    if os.path.dirname(real) != os.path.realpath(HERE) or not real.endswith(".py"):
        raise BrokerError("msg.no_root", "script path not inside the backend directory")
    bad = check_backend_integrity()
    if bad:
        raise BrokerError("msg.no_root", "refusing to elevate: " + bad[0])
    if _test_mode():
        env = ["%s=%s" % (k, v) for k, v in os.environ.items() if k.startswith(("PT_", "PIXELTETHER_"))]
    else:
        env = ["%s=%s" % (k, os.environ[k]) for k in FORWARD_ENV if k in os.environ]
    # the UI's log directory travels through elevation only when it is a sane absolute path
    env = [e for e in env if not e.startswith("PIXELTETHER_LOG_DIR=") or ptlog.valid_dir(e.split("=", 1)[1])]
    exe = os.path.realpath(sys.executable)
    return prefix + ["env", "-i", "PATH=" + SYSTEM_PATH, "LC_ALL=C"] + env + [exe, "-I", "-B", real] + list(argv)


def sudo_available():
    return can_elevate() and auth_mode()[0] != "root"


# ================================================================== execution core
def _exec(argv, timeout=8, root=True, input=None):
    """Resolve argv[0], apply the privilege prefix when needed, run. (rc, output)."""
    exe = which(argv[0])
    if not exe:
        return 127, argv[0] + ": not found"
    full = [exe] + list(argv[1:])
    if root:
        mode, prefix = auth_mode()
        if mode == "none" and not _test_mode():
            return 126, "no privilege"
        full = (prefix or []) + full
    return _plain_run(full, timeout=timeout, input=input)


# Tools that answer rc 0 on failure and only print the error: connmanctl ("Error enabling wifi tethering: Not
# supported"), iwctl ("Operation failed", ...), nmcli ("Error: ...") and wpa_cli ("FAIL"). The output decides.
TOOL_ERROR_RE = {
    "connmanctl": re.compile(r"\berror\b", re.I),
    "nmcli": re.compile(r"\berror\b", re.I),
    "iwctl": re.compile(r"\b(error|failed|not supported|not found|invalid|no such|aborted|not available)\b", re.I),
    "wpa_cli": re.compile(r"^FAIL", re.M),
}


def tool_error(tool, out):
    """True when `out` of `tool` reports an error although the exit status was 0."""
    rx = TOOL_ERROR_RE.get(os.path.basename(tool))
    return bool(rx and rx.search(ANSI_RE.sub("", out or "")))


def _checked(argv, timeout=8, root=True, input=None):
    """_exec for ACTION commands of the tools above: an error text in the output is a failure (rc 1) even
    when the tool exited 0. The text stays as the detail."""
    rc, out = _exec(argv, timeout, root, input)
    if rc == 0 and tool_error(argv[0], out):
        rc = 1
    return rc, out


def _ok(argv, key, timeout=8, root=True):
    rc, out = _exec(argv, timeout, root)
    if rc:
        raise BrokerError(key, " ".join(argv[:3]) + ": " + out[:120])
    return out


# ================================================================== operations
# Each op: validator+builder -> runs a fixed command. Names are the closed list.
def list_interfaces():
    """{"all": [names], "wifi": [{"name","type"}]} from `ip -o link` and `iw dev`."""
    rc, out = _exec(["ip", "-o", "link", "show"], root=False)
    names = []
    if rc == 0:
        for line in out.splitlines():
            m = re.match(r"^\d+:\s+([^:@\s]+)", line)
            if m and IFACE_RE.fullmatch(m[1]):
                names.append(m[1])
    if not names:                                   # BusyBox ip without -o: the kernel's own list
        try:
            names = sorted(n for n in os.listdir(sys_root() + "/class/net") if IFACE_RE.fullmatch(n))
        except OSError:
            pass
    wifi = []
    rc, out = _exec(["iw", "dev"], root=False)
    if rc == 0:
        cur = None
        for line in out.splitlines():
            s = line.strip()
            if s.startswith("Interface "):
                cur = {"name": s.split(None, 1)[1], "type": None}
                wifi.append(cur)
            elif s.startswith("type ") and cur:
                cur["type"] = s.split(None, 1)[1]
    return {"all": names, "wifi": wifi}


def query_capabilities():
    """What the wireless stack advertises: {"iw": bool, "p2p": bool, "ap": bool, "iw_list": str}."""
    if not which("iw"):
        return {"iw": False, "p2p": False, "ap": False}
    rc, out = _exec(["iw", "list"], root=False)
    low = out.lower() if rc == 0 else ""
    return {"iw": True, "p2p": "p2p-go" in low or "p2p-client" in low, "ap": "* ap" in low or "\n\t\t * ap" in low,
            "iw_list_ok": rc == 0}


def wifi_on(iface):
    """Unblock the radio and bring the interface up. Never edits regulatory settings."""
    v_iface(iface)
    if which("rfkill"):
        _exec(["rfkill", "unblock", "wifi"])
    _ok(["ip", "link", "set", "dev", iface, "up"], "msg.internal")
    return True


def scan(iface, freq=None):
    v_iface(iface)
    argv = ["iw", "dev", iface, "scan"]
    if freq is not None:
        argv += ["freq", str(v_freq(freq))]
    rc, out = _exec(argv, timeout=15)
    return out if rc == 0 else ""


def survey(iface):
    v_iface(iface)
    rc, out = _exec(["iw", "dev", iface, "survey", "dump"], root=False)
    return (rc, out)


def link_info(iface):
    """signal/freq/width from `iw dev <if> link`; missing values are None. Read-only."""
    res = {"signal_dbm": None, "freq_mhz": None, "width_mhz": None}
    try:
        v_iface(iface)
    except BrokerError:
        return res
    rc, out = _exec(["iw", "dev", iface, "link"], root=False)
    if rc:
        return res
    m = re.search(r"signal:\s*(-?\d+)\s*dBm", out)
    if m:
        res["signal_dbm"] = int(m[1])
    m = re.search(r"freq:\s*(\d+)", out)
    if m:
        res["freq_mhz"] = int(m[1])
    m = re.search(r"(\d+)\s*MHz", out)          # from "rx/tx bitrate: ... 80MHz"
    if m:
        res["width_mhz"] = int(m[1])
    return res


def get_power_save(iface):
    """'on'|'off'|None."""
    v_iface(iface)
    rc, out = _exec(["iw", "dev", iface, "get", "power_save"], root=False)
    if rc:
        return None
    m = re.search(r"Power save:\s*(on|off)", out, re.I)
    return m[1].lower() if m else None


def set_power_save(iface, value):
    v_iface(iface)
    if value not in PROFILE_SETTINGS["power_save"]:
        raise BrokerError("msg.bad_args", "power_save value")
    return _exec(["iw", "dev", iface, "set", "power_save", value])[0] == 0


def apply_optimizations(iface, settings):
    """Closed set of Wi-Fi tweaks (settings keys must be in PROFILE_SETTINGS). Each one is read
    first (previous value), written, then READ BACK to verify. Returns
    {"applied": [{"name","prev","value"}], "unsupported": [names], "failed": [names]}.
    Encryption, channel and regulatory domain are not in the list and cannot be reached."""
    v_iface(iface)
    res = {"applied": [], "unsupported": [], "failed": []}
    for name, value in sorted(settings.items()):
        if name not in PROFILE_SETTINGS or value not in PROFILE_SETTINGS[name]:
            raise BrokerError("msg.bad_args", "optimization " + str(name))
        if name == "power_save":
            prev = get_power_save(iface)
            if prev is None:
                res["unsupported"].append(name)
                continue
            if prev == value:
                res["applied"].append({"name": name, "prev": prev, "value": value, "changed": False})
                continue
            if not set_power_save(iface, value) or get_power_save(iface) != value:
                set_power_save(iface, prev)
                res["failed"].append(name)
                continue
            res["applied"].append({"name": name, "prev": prev, "value": value, "changed": True})
    return res


def restore_optimizations(iface, prev):
    """Put back values returned by apply_optimizations (prev: {name: value}). Returns failed names."""
    v_iface(iface)
    failed = []
    for name, value in prev.items():
        if name == "power_save" and value in PROFILE_SETTINGS["power_save"]:
            if not set_power_save(iface, value):
                failed.append(name)
    return failed


# ---- addressing / routes
def addr_present(iface, cidr):
    v_iface(iface)
    rc, out = _exec(["ip", "-4", "addr", "show", "dev", iface], root=False)
    return rc == 0 and cidr.split("/")[0] in out


def iface_ipv4s(iface):
    v_iface(iface)
    rc, out = _exec(["ip", "-4", "addr", "show", "dev", iface], root=False)
    if rc:
        return []
    return re.findall(r"inet\s+(\d+\.\d+\.\d+\.\d+)", out)


def ping_answers(ip):
    """Unprivileged reachability check (not a broker op): True when 1-packet ping (1 s timeout) answers."""
    v_ipv4(ip)
    rc, _out = _exec(["ping", "-c", "1", "-W", "1", ip], timeout=3, root=False)
    return rc == 0


def set_ip(iface, cidr):
    """Add cidr (inside the contract subnets) to iface. (rc, out); 'File exists' is success."""
    v_iface(iface)
    cidr = v_cidr(cidr, iface)
    return _exec(["ip", "addr", "add", cidr, "dev", iface])


def del_ip(iface, cidr):
    v_iface(iface)
    cidr = v_cidr(cidr, iface)
    return _exec(["ip", "addr", "del", cidr, "dev", iface])


def link_set(iface, up):
    v_iface(iface)
    return _exec(["ip", "link", "set", "dev", iface, "up" if up else "down"])


def routes():
    return _ok(["ip", "-4", "route", "show", "table", "all"], "msg.route_conflict", root=False)


def route_get(peer, iface=None):
    """`ip route get`; 169.254.0.0/16 peers are accepted only together with iface == usblink0
    (muOS Device Link), where the route is also pinned to that interface."""
    if iface is None:
        return _ok(["ip", "-4", "route", "get", v_ipv4(peer)], "msg.route_conflict", root=False)
    v_iface(iface)
    import net_muos
    nets = contract.link_networks(iface, net_muos.link_iface())
    if nets == contract.ALLOWED_NETWORKS and is_usb_link_iface(iface):
        nets = (contract.LINKLOCAL_NETWORK,) + contract.ALLOWED_NETWORKS     # our own usb link
    return _ok(["ip", "-4", "route", "get", v_ipv4(peer, nets), "dev", iface],
               "msg.route_conflict", root=False)


# ---- network manager / virtual interfaces
def netmgr_list():
    if not which("nmcli"):
        return None
    rc, out = _exec(["nmcli", "-t", "-f", "DEVICE,STATE", "dev"], root=False)
    return out if rc == 0 else None


def netmgr_set_managed(iface, managed):
    v_iface(iface)
    if not which("nmcli"):
        return False
    return nm_device_set_managed(iface, managed)[0] == 0


def nm_device_set_managed(iface, managed):
    """`nmcli device set <iface> managed yes|no` (validated iface). Returns (rc, out)."""
    v_iface(iface)
    if not which("nmcli"):
        return 127, "nmcli: not found"
    return _checked(["nmcli", "device", "set", iface, "managed", "yes" if managed else "no"], timeout=15)


def nm_restart():
    """Restart NetworkManager through the system service manager (never edits NetworkManager.state)."""
    if which("systemctl"):
        res = _exec(["systemctl", "restart", "NetworkManager"], timeout=30)
    elif which("service"):
        res = _exec(["service", "NetworkManager", "restart"], timeout=30)
    elif which("rc-service"):
        res = _exec(["rc-service", "NetworkManager", "restart"], timeout=30)
    elif not _test_mode() and os.path.isfile("/etc/init.d/NetworkManager"):
        res = _exec(["/etc/init.d/NetworkManager", "restart"], timeout=30)
    else:
        res = (127, "no service manager to restart NetworkManager")
    ptlog.log("nm_restart rc=%d %s" % (res[0], (res[1] or "")[:80]))
    return res


MUOS_NET = "/opt/muos/script/init/async/S02network.sh"
WPA_CTRL_DIRS = ("/var/run/wpa_supplicant", "/run/wpa_supplicant")


def _muos_net_path():
    return os.environ.get("PT_FAKE_MUOS_NET", MUOS_NET) if _test_mode() else MUOS_NET


def muos_net_present():
    """muOS: its own network service script exists (it loads the driver, starts wpa_supplicant with the user's
    saved profiles and runs DHCP). Read-only."""
    return os.path.isfile(_muos_net_path())


def sta_ctrl_present():
    """A station wpa_supplicant control socket exists (not a p2p one). Read-only."""
    for d in ([os.environ["PT_FAKE_WPA_DIR"]] if _test_mode() and os.environ.get("PT_FAKE_WPA_DIR") else WPA_CTRL_DIRS):
        try:
            if any(not n.startswith("p2p") for n in os.listdir(d)):
                return True
        except OSError:
            pass
    return False


def muos_network_start():
    """muOS only: bring Wi-Fi back exactly as at boot with muOS' own script (`S02network.sh start`). Fixed path,
    fixed argument: nothing from the caller reaches the command. Field, RG34XXSP muOS 2606: after a room our own
    supplicant was stopped and muOS' was never started again, so Wi-Fi stayed dead."""
    p = _muos_net_path()
    if not os.path.isfile(p):
        return 127, "muOS network script missing"
    res = _exec(["/bin/sh", p, "start"], timeout=90)
    ptlog.log("muos_network_start rc=%d %s" % (res[0], (res[1] or "")[-120:]))
    return res


def iface_add_ap(base, name):
    v_iface(base)
    v_ap_iface(name)
    return _exec(["iw", "dev", base, "interface", "add", name, "type", "__ap"])


def iface_del(iface):
    v_iface(iface)
    if not (AP_IFACE_RE.fullmatch(iface) or iface.startswith("p2p-")):
        raise BrokerError("msg.bad_args", "refusing to delete interface")
    return _exec(["iw", "dev", iface, "del"])


# ---- access point processes (conf/pid files must live in the state dir)
def start_hostapd(conf, pidfile):
    return _exec(["hostapd", "-B", "-P", v_state_path(pidfile), v_state_path(conf)], timeout=10)


def start_ap_supplicant(iface, conf, pidfile):
    v_iface(iface)
    return _exec(["wpa_supplicant", "-B", "-i", iface, "-D", "nl80211", "-c", v_state_path(conf),
                  "-P", v_state_path(pidfile)], timeout=10)


def start_sta_supplicant(iface, conf, pidfile):
    """v0.8.4: a temporary station supplicant for joining a room when the firmware runs none (muOS)."""
    v_iface(iface)
    return _exec(["wpa_supplicant", "-B", "-i", iface, "-D", "nl80211,wext", "-c", v_state_path(conf),
                  "-P", v_state_path(pidfile)], timeout=10)


# ---- USB gadget runtime plumbing
def _configfs_path(path):
    if not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,100}", path):
        raise BrokerError("msg.bad_args", "configfs path")
    if path != "/sys/kernel/config" and not _test_mode():
        raise BrokerError("msg.bad_args", "configfs path")
    return path


USB_MODULES = ("libcomposite", "usb_f_ecm", "usb_f_ncm", "usb_f_rndis", "usb_f_fs")


def usb_modprobe(module):
    """modprobe one USB gadget module from the closed list. A failure is not an error (the module may be
    built in or absent): (rc, output)."""
    if module not in USB_MODULES:
        raise BrokerError("msg.bad_args", "module")
    return _exec(["modprobe", "-q", module], timeout=10)


def fs_type_present(name):
    """Is `name` listed in /proc/filesystems? True when that file cannot be read (no claim)."""
    try:
        with open(os.path.join(proc_dir(), "filesystems")) as f:
            return any(line.split()[-1:] == [name] for line in f)
    except OSError:
        return True


def configfs_mounted(path):
    """True when configfs is mounted at path (mountinfo), or the directory already holds entries."""
    _configfs_path(path)
    src = os.environ.get("PT_MOUNTINFO") if _test_mode() and os.environ.get("PT_MOUNTINFO") else "/proc/self/mountinfo"
    try:
        with open(src) as f:
            for line in f:
                head, sep, tail = line.partition(" - ")
                parts = head.split()
                if sep and len(parts) >= 5 and parts[4] == path and tail.split()[:1] == ["configfs"]:
                    return True
    except OSError:
        pass
    try:
        return bool(os.listdir(path))
    except OSError:
        return False


def configfs_mount(path):
    """Mount the virtual configfs at the standard location when it is not mounted (not a remount).
    Returns True only when THIS call mounted it (the caller journals that and unmounts on restore)."""
    _configfs_path(path)
    if configfs_mounted(path):
        return False
    if not os.path.isdir(path) or not fs_type_present("configfs"):
        return False
    rc, _out = _exec(["mount", "-t", "configfs", "none", path], timeout=5)
    return rc == 0 and configfs_mounted(path)


def configfs_umount(path):
    """Undo of configfs_mount: only when no gadget is defined any more (never pulls a kept gadget away)."""
    _configfs_path(path)
    try:
        if os.listdir(os.path.join(path, "usb_gadget")):
            return 1, "gadgets still defined: configfs stays mounted"
    except OSError:
        pass
    return _exec(["umount", path], timeout=5)


def usb_prepare_configfs(path):
    """modprobe libcomposite (runtime only) and mount configfs at the standard location."""
    _configfs_path(path)
    _exec(["modprobe", "libcomposite"], timeout=10)
    if not os.path.isdir(path) or not os.listdir(path):
        _exec(["mount", "-t", "configfs", "none", path], timeout=5)


# ---- muOS-protocol USB link (net_mulink): FunctionFS mount, modules, usbfs device node. Exact arguments only.
MULINK_MODULES = ("libcomposite", "usb_f_fs", "tun")


FFS_MOUNTS = {"mulink-ffs": "mulink", "relay-ffs": "ptrelay"}     # mount dir -> FunctionFS instance


def v_ffs_mount(path):
    """The FunctionFS mount points PixelTether uses: <state dir>/mulink-ffs (Device Link function) and
    <state dir>/relay-ffs (relay function of the dual-interface gadget); no other path. Returns the
    instance name (the "ffs.<name>" function in our gadget)."""
    import net_common as nc
    for d, inst in FFS_MOUNTS.items():
        if isinstance(path, str) and path == os.path.join(nc.state_dir(), d) and ".." not in path.split("/"):
            return inst
    raise BrokerError("msg.bad_args", "functionfs mount point")


def mulink_modprobe(module):
    if module not in MULINK_MODULES:
        raise BrokerError("msg.bad_args", "module")
    return _exec(["modprobe", "-q", module], timeout=10)


def mulink_mount_ffs(mnt):
    inst = v_ffs_mount(mnt)
    try:
        with open(os.environ.get("PT_MOUNTINFO") if _test_mode() and os.environ.get("PT_MOUNTINFO") else "/proc/self/mountinfo") as f:
            if any(" %s " % mnt in line for line in f):
                return                                    # already mounted
    except OSError:
        pass
    _ok(["mount", "-t", "functionfs", inst, mnt], "msg.usb_unsupported", timeout=10)


def mulink_umount_ffs(mnt):
    v_ffs_mount(mnt)
    return _exec(["umount", mnt], timeout=10)


def usb_devnode(bus, dev):
    """/dev/bus/usb/BBB/DDD for a bus/device number pair we found ourselves (integers only)."""
    for x in (bus, dev):
        if isinstance(x, bool) or not isinstance(x, int) or not 1 <= x <= 999:
            raise BrokerError("msg.bad_args", "usb bus/device number")
    root = os.environ.get("PT_MULINK_ROOT", "") if _test_mode() else ""
    path = "%s/dev/bus/usb/%03d/%03d" % (root, bus, dev)
    if not os.path.exists(path):
        raise BrokerError("msg.usb_unsupported", "no such usb device node")
    return path


# ---- USB role control (receive = device / transmit = host) and the muOS gadget daemon
# Only these sysfs/debugfs attributes may ever be written, each with a closed value set. Regulator and
# GPIO files are refused by name, whatever a symlink resolves to.
def sys_root():
    if _test_mode() and os.environ.get("PT_SYS_ROOT"):
        return os.environ["PT_SYS_ROOT"]
    return "/sys"


# kind, glob suffixes under sys_root(), value to RECEIVE (device), value to TRANSMIT (host)
ROLE_KINDS = (
    ("usb_role", ("/class/usb_role/*/role",), "device", "host"),
    ("rk_otg_mode", ("/devices/platform/*/*usb2-phy*/otg_mode", "/devices/platform/*usb2-phy*/otg_mode"),
     "peripheral", "host"),
    ("musb", ("/devices/platform/*/musb-hdrc*/mode", "/devices/platform/*/*/musb-hdrc*/mode"),
     "peripheral", "host"),
    ("dwc_debugfs", ("/kernel/debug/usb/*/mode",), "device", "host"),
    # Allwinner BSP usb manager (sunxi_usb): usbc0/otg_role = null|host|device. ASSUMED from the BSP layout;
    # not seen on hardware yet (the RG35XX-H diag will show the real path). Only the role is written: the
    # manager switches the AXP drivevbus regulator itself, we never touch it.
    ("sunxi_otg_role", ("/devices/platform/soc*/usbc0/otg_role", "/devices/platform/soc*/*/usbc0/otg_role",
                        "/devices/platform/usbc0/otg_role", "/bus/platform/devices/*usbc0*/otg_role"),
     "device", "host"),
)
ROLE_VALUES = {"role": ("host", "device", "none"), "otg_mode": ("otg", "peripheral", "host"),
               "mode": ("host", "peripheral", "device", "otg"), "otg_role": ("null", "host", "device")}
ROLE_DENY_RE = re.compile(r"regulator|gpio", re.I)
# sysfs attributes whose READ handler acts: on the Allwinner BSP "otg manager" (usbc0) reading usb_host /
# usb_device / usb_null switches the USB role (host_chose / device_chose / null_chose) and can hang the console;
# hw_scan_debug is its debug knob. Never opened (read or write) by any module; listing their names is fine.
ACTION_ON_READ = frozenset(("usb_host", "usb_device", "usb_null", "hw_scan_debug"))


def read_safe(path):
    """False for an attribute whose read handler acts (ACTION_ON_READ): callers must not open it."""
    return os.path.basename(os.path.realpath(path)) not in ACTION_ON_READ and \
        os.path.basename(path) not in ACTION_ON_READ
PAUSABLE_PROCS = ("usb_gadgetd", "muos_keepalive")
# processes found by their script path (a shell script's comm is "sh" or a truncated name): name -> exact path
PAUSABLE_SCRIPTS = {"muos_keepalive": "/opt/muos/script/web/keepalive.sh"}
UDC_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


_ROLE_MEMO = {}


def role_paths():
    """[(kind, path, receive_value, transmit_value)] of the role switches that exist on this console.
    Remembered for 5 s per process (about 10 sysfs/debugfs globs; caps and `usb power` used to run them
    several times per call). Tests see a fresh scan unless PT_ROLE_MEMO=1."""
    root = sys_root()
    if not _test_mode() or os.environ.get("PT_ROLE_MEMO") == "1":
        m = _ROLE_MEMO.get(root)
        if m and time.monotonic() - m[0] < 5.0 and all(os.path.isfile(x[1]) for x in m[1]):
            return list(m[1])
        out = _role_paths_scan()
        _ROLE_MEMO[root] = (time.monotonic(), list(out))
        return out
    return _role_paths_scan()


def _role_paths_scan():
    import glob as _glob
    out, seen = [], set()
    for kind, suffixes, rx, tx in ROLE_KINDS:
        for suf in suffixes:
            for p in sorted(_glob.glob(sys_root() + suf)):
                if kind == "rk_otg_mode" and usb_role_read(p) is None:
                    continue         # the host-only phy of a Rockchip BSP kernel reads UNKNOWN: never ours
                real = os.path.realpath(p)
                if os.path.isfile(p) and real not in seen:   # /sys/bus/platform/devices/* are links: once
                    seen.add(real)
                    out.append((kind, p, rx, tx))
    return out


def v_role_path(p):
    """A role attribute: matches a known glob, resolves inside /sys (incl. debugfs), no regulator/gpio."""
    import fnmatch
    if not isinstance(p, str) or "\0" in p or not os.path.isabs(p) or ".." in p.split("/"):
        raise BrokerError("msg.bad_args", "role path")
    root = os.path.realpath(sys_root())
    real = os.path.realpath(p)
    if not real.startswith(root + "/") or ROLE_DENY_RE.search(real[len(root):]) \
            or ROLE_DENY_RE.search(p[len(sys_root()):]):
        raise BrokerError("msg.bad_args", "role path outside /sys or forbidden")
    if not read_safe(p):
        raise BrokerError("msg.bad_args", "attribute acts when read: never opened")
    if os.path.basename(real) not in ROLE_VALUES:
        raise BrokerError("msg.bad_args", "role attribute")
    if not any(fnmatch.fnmatchcase(p, sys_root() + suf) for _k, sufs, _r, _t in ROLE_KINDS for suf in sufs):
        raise BrokerError("msg.bad_args", "not a known role attribute")
    return p


def usb_role_read(path):
    """Current role string ("host", "device", "peripheral", "otg", "none") or None. Read-only."""
    v_role_path(path)
    try:
        with open(path) as f:
            txt = f.read().strip()
    except OSError:
        return None
    m = re.search(r"\[(\w+)\]", txt)            # "[otg] peripheral host" style
    val = m[1] if m else (txt.split() or [""])[0]
    attr = os.path.basename(os.path.realpath(path))
    if attr == "otg_role" and val.startswith("usb_"):
        val = val[4:]                            # some sunxi BSPs print usb_null / usb_host / usb_device
    return val if val in ROLE_VALUES[attr] else None


def usb_role_write(path, value):
    """Write one validated role value. Returns (rc, message); never touches anything else."""
    v_role_path(path)
    if value not in ROLE_VALUES[os.path.basename(os.path.realpath(path))]:
        raise BrokerError("msg.bad_args", "role value")
    if os.path.basename(os.path.realpath(path)) == "otg_mode" and usb_role_read(path) is None:
        raise BrokerError("msg.bad_args", "phy without a controllable role (UNKNOWN): never written")
    t0 = time.monotonic()
    if os.path.basename(os.path.realpath(path)) == "otg_role":
        res = _role_write_child(path, value)          # sunxi store handler switches the role synchronously
        if res[0] == 0:
            res = _otg_role_recheck(path, value)
    else:
        res = _role_write(path, value)
    ptlog.log("usb_role_write %s=%s rc=%d %dms %s" % (path, value, res[0], int((time.monotonic() - t0) * 1000), res[1]))
    return res


def _otg_role_recheck(path, value):
    """The Allwinner BSP usb manager thread (CONFIG_USB_SUNXI_USB_MANAGER) polls ID / VBUS and may put otg_role
    back on its own after a manual write: read otg_role again PT_OTG_ROLE_RECHECK s (2) later and report a revert
    as a failure. otg_role is a plain attribute (never one of ACTION_ON_READ)."""
    try:
        wait = max(0.0, min(10.0, float(os.environ.get("PT_OTG_ROLE_RECHECK", "2"))))
    except ValueError:
        wait = 2.0
    time.sleep(wait)
    try:
        with open(path) as f:
            now = f.read().strip()
    except OSError as e:
        return (0, "re-read failed: %s" % e)
    if now.replace("usb_", "") != value:
        ptlog.log("usb_role_write %s: reverted to %r %.1fs after writing %r (BSP usb manager)" % (path, now, wait, value))
        return (1, "otg_role reverted to %s by the usb manager %.0f s after the write" % (now, wait))
    return (0, "")


def _role_write(path, value):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_TRUNC)
        try:
            os.write(fd, (value + "\n").encode())
        finally:
            os.close(fd)
        return (0, "")
    except OSError as e:
        return (1, str(e))


def role_write_timeout():
    try:
        return max(0.5, min(30.0, float(os.environ.get("PT_ROLE_WRITE_TIMEOUT", "8"))))
    except ValueError:
        return 8.0


def _role_write_child(path, value):
    """The Allwinner BSP otg_role store handler runs the whole host/device switch (hcd/udc bring-up) in the
    writer's context and may block: write from a forked child and wait at most role_write_timeout(). On a
    timeout the child is left to finish (a task blocked in the kernel cannot be killed); the app goes on and
    reports the failure instead of freezing."""
    try:
        pid = os.fork()
    except OSError as e:
        return (1, "fork: %s" % e)
    if pid == 0:                                           # child: one write, nothing else
        rc = 1
        try:
            rc = _role_write(path, value)[0]
        finally:
            os._exit(rc)
    end = time.monotonic() + role_write_timeout()
    while True:
        try:
            done, status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return (1, "role write child lost")
        if done:
            code = os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (status >> 8)
            return (0, "") if code == 0 else (1, "write failed (child exit %s)" % code)
        if time.monotonic() >= end:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
            return (1, "timed out after %.1fs (the kernel is still switching the role)" % role_write_timeout())
        time.sleep(0.02)


def proc_dir():
    if _test_mode() and os.environ.get("PT_PROC_DIR"):
        return os.environ["PT_PROC_DIR"]
    return "/proc"


def find_procs(name):
    """PIDs whose /proc/<pid>/comm equals name (name must be on the pausable list)."""
    if name not in PAUSABLE_PROCS:
        raise BrokerError("msg.bad_args", "process not allowed")
    pids = []
    try:
        entries = os.listdir(proc_dir())
    except OSError:
        return pids
    script = PAUSABLE_SCRIPTS.get(name)
    if script and _test_mode() and os.environ.get("PT_MUOS_ROOT"):
        script = os.environ["PT_MUOS_ROOT"] + script
    for n in entries:
        if n.isdigit():
            try:
                if script:                      # an argument of the command line is exactly that script
                    with open(os.path.join(proc_dir(), n, "cmdline"), "rb") as f:
                        if script.encode() in f.read().split(b"\0"):
                            pids.append(int(n))
                    continue
                with open(os.path.join(proc_dir(), n, "comm")) as f:
                    if f.read().strip() == name:
                        pids.append(int(n))
            except OSError:
                pass
    return sorted(pids)


def proc_signal(pid, name, sig):
    """SIGSTOP / SIGCONT to a pausable muOS process (usb_gadgetd, the gadget daemon; muos_keepalive, the network
    keepalive script): pause, never kill."""
    v_int(pid, 2, 4194304, "pid")
    if sig not in ("STOP", "CONT") or pid not in find_procs(name):
        raise BrokerError("msg.bad_args", "process signal")
    try:
        os.kill(pid, signal.SIGSTOP if sig == "STOP" else signal.SIGCONT)
    except OSError as e:
        return 1, str(e)
    ptlog.log("proc_signal %s %s pid=%d" % (sig, name, pid))
    return 0, ""


def usb_udc_write(gadget_dir, value):
    """Bind ("<udc name>") or unbind ("") a configfs gadget: gadget_dir must be a direct child of
    <configfs>/usb_gadget. Returns (rc, message)."""
    import net_usb
    root = os.path.realpath(os.path.join(net_usb.configfs(), "usb_gadget"))
    if not isinstance(gadget_dir, str) or "\0" in gadget_dir or os.path.dirname(os.path.realpath(gadget_dir)) != root:
        raise BrokerError("msg.bad_args", "gadget directory")
    if value != "" and (not isinstance(value, str) or not UDC_NAME_RE.fullmatch(value)):
        raise BrokerError("msg.bad_args", "udc name")
    try:
        with open(os.path.join(gadget_dir, "UDC"), "w") as f:
            f.write(value + "\n")
        res = (0, "")
    except OSError as e:
        res = (1, str(e))
    ptlog.log("usb_udc_write %s UDC=%r rc=%d %s" % (gadget_dir, value, res[0], res[1]))
    return res


# ---- wpa_supplicant control commands (the P2P part of the closed list)
WPA_ALLOWED = [re.compile(p) for p in (
    r"^(ATTACH|PING|STATUS|LIST_NETWORKS|ADD_NETWORK|SCAN|SCAN_RESULTS|RECONNECT|P2P_STOP_FIND|P2P_CANCEL)$",
    r"^DISCONNECT$",                                # AP on the station interface: release it first
    r"^DISABLE_NETWORK \d{1,3}$",
    r"^GET_CAPABILITY modes$",
    r"^GET device_name$",
    r"^SET device_name [^\x00-\x1f\x7f]{0,64}$",
    r"^P2P_FIND( \d{1,3})?$",
    r"^P2P_PEER (FIRST|NEXT-([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}|([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2})$",
    r"^P2P_CONNECT ([0-9a-f]{2}:){5}[0-9a-f]{2} pbc( auth)? go_intent=([0-9]|1[0-5])( freq=\d{4})?$",
    r"^P2P_GROUP_REMOVE [A-Za-z0-9_.-]{1,15}$",
    r"^(REMOVE_NETWORK|ENABLE_NETWORK|SELECT_NETWORK) \d{1,3}$",
    r"^SET_NETWORK \d{1,3} ssid \"[A-Za-z0-9_.-]{1,32}\"$",
    r"^SET_NETWORK \d{1,3} psk \"[A-Za-z0-9_.-]{8,63}\"$",
    r"^SET_NETWORK \d{1,3} key_mgmt WPA-PSK$",
    r"^(GET_NETWORK|SET_NETWORK) \d{1,3} bgscan( \"[A-Za-z0-9:,_-]{0,40}\")?$",
    # the user's own networks (Settings & status > Wi-Fi, wifi_manager.py): through the socket, never argv
    r"^SET_NETWORK \d{1,3} ssid (\"[\x20\x21\x23-\x7e]{1,32}\"|([0-9a-f]{2}){1,32})$",
    r"^SET_NETWORK \d{1,3} psk (\"[\x20-\x7e]{8,63}\"|[0-9a-fA-F]{64})$",
    r"^SET_NETWORK \d{1,3} key_mgmt (WPA-PSK|SAE|NONE)$",
    r"^SET_NETWORK \d{1,3} (ieee80211w 2|scan_ssid 1)$",
    r"^SAVE_CONFIG$",
)]


def check_wpa_command(cmd):
    """Raise BrokerError unless cmd is on the closed list of supplicant control commands."""
    if not isinstance(cmd, str) or not any(r.fullmatch(cmd) for r in WPA_ALLOWED):
        raise BrokerError("msg.bad_args", "supplicant command not allowed: " + str(cmd)[:20])
    if "P2P_CONNECT" in cmd and "freq=" in cmd:
        v_freq(int(cmd.rsplit("freq=", 1)[1]))
    return cmd


def p2p_find(ctrl, seconds):
    v_int(seconds, 1, 600, "find seconds")
    return ctrl.cmd("P2P_FIND %d" % seconds)


def p2p_group_remove(ctrl, iface):
    return ctrl.cmd("P2P_GROUP_REMOVE " + v_iface(iface))


def p2p_pair(ctrl, mac, go_intent=10, auth=False, freq=None):
    cmd = "P2P_CONNECT %s pbc%s go_intent=%d" % (v_mac(mac), " auth" if auth else "",
                                                 v_int(go_intent, 0, 15, "go_intent"))
    if freq is not None:
        cmd += " freq=%d" % v_freq(freq)
    return ctrl.cmd(cmd)


# ---- "Wi-Fi Direct without P2P": access-point link through the firmware's own network manager
# Every operation below only ever touches an SSID that starts with contract.P2P_NAME_PREFIX (the
# ones PixelTether creates) plus, for the restore path, the connection that was active before.
SSID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
PSK_RE = re.compile(r"^[A-Za-z0-9_.-]{8,63}$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
CM_SERVICE_RE = re.compile(r"^wifi_[0-9a-f]{12}_([0-9a-f]{2,128}|hidden)_(managed|adhoc)(_[a-z0-9]{2,12})?$")
KNOWN_SSID_RE = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_. -]{0,31}$")   # a previous (user) network, restore only
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


ROOM_PREFIXES = (contract.P2P_NAME_PREFIX, contract.PHONE_PREFIX)


def _is_room_ssid(x):
    return isinstance(x, str) and bool(SSID_RE.fullmatch(x)) and any(
        x.startswith(p) and len(x) > len(p) for p in ROOM_PREFIXES)


def v_ssid(x):
    """A PixelTether room SSID: console (PixelTether-) or phone server (DIRECT-PT-) + [A-Za-z0-9_.-], <= 32 B."""
    if not _is_room_ssid(x):
        raise BrokerError("msg.bad_args", "ssid")
    return x


def v_psk(x):
    if not isinstance(x, str) or not PSK_RE.fullmatch(x):
        raise BrokerError("msg.bad_args", "passphrase")
    return x


def v_uuid(x):
    if not isinstance(x, str) or not UUID_RE.fullmatch(x):
        raise BrokerError("msg.bad_args", "uuid")
    return x


def v_cm_service(x):
    if not isinstance(x, str) or not CM_SERVICE_RE.fullmatch(x):
        raise BrokerError("msg.bad_args", "connman service id")
    return x


def v_known_ssid(x):
    if not isinstance(x, str) or not KNOWN_SSID_RE.fullmatch(x):
        raise BrokerError("msg.bad_args", "network name")
    return x


def _clean(out):
    return ANSI_RE.sub("", out or "")


def _host_cidr():
    return "%s/%d" % (contract.HOST, contract.PREFIX_LEN)


def _guest_cidr():
    return "%s/%d" % (contract.GUEST, contract.PREFIX_LEN)


# NetworkManager
def nm_wifi_devices():
    """[{"device", "state"}] of ALL Wi-Fi devices of a RUNNING NetworkManager (including unavailable /
    unmanaged), or None when NetworkManager is missing / not running. Read-only."""
    if not which("nmcli"):
        return None
    rc, out = _exec(["nmcli", "-t", "-f", "RUNNING", "general"], root=False)
    if rc or _clean(out).strip() != "running":
        return None
    rc, out = _exec(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"], root=False)
    if rc:
        return None
    devs = []
    for line in out.splitlines():
        p = _clean(line).split(":")
        if len(p) >= 3 and p[1] == "wifi" and IFACE_RE.fullmatch(p[0]):
            devs.append({"device": p[0], "state": p[2].strip()})
    return devs


def nm_wifi_device():
    """Name of a usable Wi-Fi device of a RUNNING NetworkManager, else None. Read-only."""
    devs = nm_wifi_devices()
    if not devs:
        return None
    for d in devs:
        if d["state"] not in ("unavailable", "unmanaged"):
            return d["device"]
    return None


def nm_active_wifi(iface):
    """UUID of the Wi-Fi connection currently active on iface (to bring back later), or None."""
    v_iface(iface)
    rc, out = _exec(["nmcli", "-t", "-f", "UUID,TYPE,DEVICE", "connection", "show", "--active"], root=False)
    if rc:
        return None
    for line in out.splitlines():
        p = line.split(":")
        if len(p) >= 3 and p[1] == "802-11-wireless" and p[2] == iface and UUID_RE.fullmatch(p[0]):
            return p[0]
    return None


# The room (AP) asks NetworkManager for a fixed 2.4 GHz channel that is never DFS and is allowed in every
# regulatory domain, so the guest finds it at once and no radar check delays it. Radios that cannot (an AP + station
# combination already tied to another channel, old NetworkManager) get one retry without it: NM picks the channel.
AP_FIXED_CHANNEL = ["802-11-wireless.band", "bg", "802-11-wireless.channel", "6"]
# 5 GHz rooms (v0.8.2, Diagnostics > Wi-Fi band): only UNII-1 channels 36/40/44/48, never DFS, and only the ones
# band5_room() found usable (no "no IR", no radar, not disabled, a real country set). Never changes the domain.
ROOM_5G = {5180: 36, 5200: 40, 5220: 44, 5240: 48}


def v_room_channel(ch):
    if ch is None:
        return None
    if not isinstance(ch, int) or isinstance(ch, bool) or ch not in ROOM_5G.values():
        raise BrokerError("msg.bad_args", "5 GHz room channel")
    return ch


MAC_RE = re.compile(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}")


def nm_bssid_of(iface, ssid):
    """BSSID of the strongest AP named `ssid` in NetworkManager's last scan (read-only, no rescan), or None."""
    v_iface(iface)
    rc, out = _exec(["nmcli", "-t", "-f", "SSID,BSSID,SIGNAL", "device", "wifi", "list", "ifname", iface], root=False)
    if rc:
        return None
    best, best_sig = None, -1
    for line in (out or "").splitlines():
        parts = re.split(r"(?<!\\):", line)
        if len(parts) != 3:
            continue
        name, bssid, sig = (x.replace("\\:", ":") for x in parts)
        if name != ssid or not MAC_RE.fullmatch(bssid):
            continue
        try:
            sv = int(sig)
        except ValueError:
            sv = 0
        if sv > best_sig:
            best, best_sig = bssid.upper(), sv
    return best


def _nm_add_once(iface, ssid, psk, cidr, ap, fixed, channel5=None, phone=False):
    _exec(["nmcli", "connection", "delete", ssid], timeout=15)            # stale leftover, may not exist
    argv = ["nmcli", "connection", "add", "type", "wifi", "ifname", iface, "con-name", ssid, "ssid", ssid]
    if not ap:
        # a locked BSSID makes NetworkManager leave wpa_supplicant's background scan off (nm-supplicant-config.c:
        # "if (nm_setting_wireless_get_bssid(s_wifi)) return TRUE"). Field, RG353V dArkOS in a phone room: 2 s
        # freezes every ~20 s from background scans looking for the user's saved networks.
        bssid = nm_bssid_of(iface, ssid)
        if bssid:
            argv += ["802-11-wireless.bssid", bssid]
        # NetworkManager applies its own Wi-Fi power saving per connection (default: on) and may switch it back on
        # after PixelTether's `iw ... power_save off`: this temporary connection asks for it off (2 = disable).
        # Field: with power saving on, a phone room's data came in ~100 ms bursts and the game ran at ~41 fps.
        argv += ["802-11-wireless.powersave", "2"]
    if ap:
        if channel5:
            fixed_args = ["802-11-wireless.band", "a", "802-11-wireless.channel", str(channel5)]
        else:
            fixed_args = AP_FIXED_CHANNEL if fixed else []
        argv += ["802-11-wireless.mode", "ap"] + fixed_args
    argv += ["802-11-wireless-security.key-mgmt", "wpa-psk", "802-11-wireless-security.psk", psk,
             "ipv4.method", "manual", "ipv4.addresses", cidr]
    if phone:
        argv += ["ipv4.never-default", "yes", "ipv4.ignore-auto-dns", "yes"]
    argv += ["ipv6.method", "ignore", "connection.autoconnect", "no"]
    rc, out = _checked(argv, timeout=20)
    if rc:
        return rc, out
    return _checked(["nmcli", "-w", "60", "connection", "up", ssid, "ifname", iface], timeout=75)


def _nm_add(iface, ssid, psk, cidr, ap, channel5=None, phone=False):
    v_iface(iface)
    v_ssid(ssid)
    v_psk(psk)
    cidr = v_cidr(cidr)
    if channel5:                         # 5 GHz: exactly that channel or nothing (the caller falls back to 2.4)
        info = band5_room()
        if channel5 not in info["channels"]:
            return 1, "5 GHz channel %d not usable here (%s)" % (channel5, info["reason"] or "not allowed")
        return _nm_add_once(iface, ssid, psk, cidr, True, True, channel5)
    rc, out = _nm_add_once(iface, ssid, psk, cidr, ap, ap, phone=phone)
    if rc and ap:
        _exec(["nmcli", "connection", "delete", ssid], timeout=15)
        rc, out = _nm_add_once(iface, ssid, psk, cidr, ap, False, phone=phone)
    return rc, out


def nm_ap_up(iface, ssid, psk, channel5=None):
    """Create (autoconnect off) and activate an AP connection with the fixed host address. (rc, out).
    channel5: a 5 GHz room channel (36/40/44/48, re-checked against band5_room()); None = 2.4 GHz channel 6."""
    return _nm_add(iface, ssid, psk, _host_cidr(), True, v_room_channel(channel5))


def nm_wifi_join(iface, ssid, psk, cidr=None):
    """Create and activate a station connection with a static address (fixed guest address for console
    rooms, or a validated CIDR in the contract subnets for phone rooms; no DHCP, no gateway)."""
    if cidr is not None:
        cidr = v_cidr(cidr)
        phone = ipaddress.IPv4Address(cidr.split("/", 1)[0]) in contract.PHONE_NETWORK
        return _nm_add(iface, ssid, psk, cidr, False, phone=phone)
    return _nm_add(iface, ssid, psk, _guest_cidr(), False)


def nm_our_profiles():
    """Read-only: names of NetworkManager Wi-Fi connections that PixelTether creates (name = a valid
    PixelTether SSID, autoconnect off). [] when nmcli is missing; None when NetworkManager is not running."""
    if not which("nmcli"):
        return []
    rc, out = _exec(["nmcli", "-t", "-f", "NAME,TYPE,AUTOCONNECT", "connection", "show"], root=False)
    if rc:
        return None if NM_NOT_RUNNING_RE.search(out or "") else []
    names = []
    for line in out.splitlines():
        p = line.rsplit(":", 2)
        if len(p) != 3 or p[1] != "802-11-wireless" or p[2].strip().lower() not in ("no", "false"):
            continue
        try:
            names.append(v_ssid(p[0].replace("\\:", ":")))
        except BrokerError:
            continue
    return names


NM_NOT_RUNNING_RE = re.compile(r"NetworkManager is not running|could not create NMClient|NetworkManager.{0,40}not running", re.I)


def nm_conn(action, ref):
    """action: down|delete on one of OUR connections (ref = ssid); up on a previous one (ref = uuid)."""
    if action == "up":
        return _checked(["nmcli", "-w", "30", "connection", "up", "uuid", v_uuid(ref)], timeout=45)
    if action in ("down", "delete"):
        return _checked(["nmcli", "connection", action, v_ssid(ref)], timeout=20)
    raise BrokerError("msg.bad_args", "nmcli action")


def nm_list_ssids(iface):
    """SSIDs (PixelTether ones only) in range. Triggers a rescan, hence privileged."""
    return sorted({s for s, _f in nm_list_rooms(iface)})


def nm_list_rooms(iface):
    """[[ssid, MHz or None]] of PixelTether SSIDs in range (every band the radio scans). Privileged (rescan).

    A normal scan only hears a phone room if one of its beacons lands while the radio listens on that channel,
    and field reports say a room open for a long time took very long to show up. So, when a scan finds no room,
    one more scan asks for it by name: probe requests for "DIRECT-", the Wi-Fi Direct wildcard every group owner
    (all PixelTether phone rooms) must answer, then the list again without a new scan."""
    v_iface(iface)
    found = _nm_rooms_from(_checked(["nmcli", "-t", "-f", "SSID,FREQ", "device", "wifi", "list", "ifname", iface,
                                     "--rescan", "yes"], timeout=30))
    if not found:
        rc, _out = _checked(["nmcli", "device", "wifi", "rescan", "ifname", iface, "ssid", "DIRECT-"], timeout=15)
        if rc == 0:
            time.sleep(NM_PROBE_WAIT_S)
            found = _nm_rooms_from(_checked(["nmcli", "-t", "-f", "SSID,FREQ", "device", "wifi", "list",
                                             "ifname", iface, "--rescan", "no"], timeout=15))
    return sorted([s, f] for s, f in found.items())


NM_PROBE_WAIT_S = float(os.environ.get("PT_NM_PROBE_WAIT_S", "3.5"))   # a 2.4 + 5 GHz active scan


def _nm_rooms_from(res):
    rc, out = res
    if rc:
        return {}
    found = {}
    for line in out.splitlines():
        ssid, _sep, freq = line.strip().rpartition(":")
        if not _sep:
            ssid, freq = line.strip(), ""
        if not _is_room_ssid(ssid):
            continue
        m = re.match(r"^(\d{4})", freq.strip())
        found.setdefault(ssid, int(m[1]) if m else None)
    return found


# ConnMan
def cm_wifi_present():
    """True when connmanctl exists and ConnMan knows a Wi-Fi technology. Read-only."""
    if not which("connmanctl"):
        return False
    rc, out = _exec(["connmanctl", "technologies"], root=False)
    return rc == 0 and re.search(r"Type\s*=\s*wifi", out) is not None


def cm_enable_wifi():
    rc, out = _checked(["connmanctl", "enable", "wifi"])
    return rc == 0 or "already" in out.lower()


def cm_disable_wifi():
    """`connmanctl disable wifi` (the radio is released for hostapd). (rc, out); "already" counts as done."""
    rc, out = _checked(["connmanctl", "disable", "wifi"])
    return (0, out) if rc and "already" in out.lower() else (rc, out)


def cm_powered():
    """True when ConnMan's wifi technology is Powered. Read-only."""
    rc, out = _exec(["connmanctl", "technologies"], root=False)
    if rc:
        return False
    for block in re.split(r"\n(?=/net/connman/technology/)", out):
        if re.search(r"Type\s*=\s*wifi", block):
            return re.search(r"Powered\s*=\s*True", block) is not None
    return False


def _rfkill_parse_text(out):
    """Parse `rfkill list` output into [{"id", "name", "type", "soft", "hard"}]."""
    entries, cur = [], None
    for line in (out or "").splitlines():
        m = re.match(r"^(\d+):\s*([^:]+):\s*(.+?)\s*$", line)
        if m:
            cur = {"id": m.group(1), "name": m.group(2).strip(), "type": m.group(3).strip(),
                   "soft": None, "hard": None}
            entries.append(cur)
        elif cur is not None:
            ms = re.search(r"soft blocked:\s*(yes|no)", line, re.I)
            if ms:
                cur["soft"] = ms.group(1).lower() == "yes"
            mh = re.search(r"hard blocked:\s*(yes|no)", line, re.I)
            if mh:
                cur["hard"] = mh.group(1).lower() == "yes"
    return entries


def rfkill_wifi_state():
    """{"present", "soft_blocked", "hard_blocked", "entries"} for Wi-Fi rfkill switches. Read-only."""
    entries = []
    if which("rfkill"):
        rc, out = _exec(["rfkill", "list", "wifi"], root=False)
        if rc == 0 and out.strip():
            entries = _rfkill_parse_text(out)
    if not entries:
        base = os.path.join(sys_root(), "class", "rfkill")
        try:
            names = sorted(os.listdir(base))
        except OSError:
            names = []
        for n in names:
            d = os.path.join(base, n)
            try:
                rtype = open(os.path.join(d, "type")).read().strip().lower()
            except OSError:
                continue
            if rtype != "wlan":
                continue
            try:
                name = open(os.path.join(d, "name")).read().strip()
            except OSError:
                name = n
            try:
                soft = open(os.path.join(d, "soft")).read().strip() == "1"
            except OSError:
                soft = None
            try:
                hard = open(os.path.join(d, "hard")).read().strip() == "1"
            except OSError:
                hard = None
            entries.append({"id": n, "name": name, "type": "Wireless LAN", "soft": soft, "hard": hard})
    if not entries:
        return {"present": False, "soft_blocked": None, "hard_blocked": None, "entries": []}
    softs = [e["soft"] for e in entries if e["soft"] is not None]
    hards = [e["hard"] for e in entries if e["hard"] is not None]
    return {"present": True,
            "soft_blocked": any(softs) if softs else None,
            "hard_blocked": any(hards) if hards else None,
            "entries": entries}


def rfkill_wifi_blocked():
    """True/False: soft block state of the wifi radio (`rfkill list wifi`); None without rfkill. Read-only."""
    if not which("rfkill"):
        return None
    rc, out = _exec(["rfkill", "list", "wifi"], root=False)
    if rc or "soft blocked" not in out.lower():
        return None
    return re.search(r"soft blocked:\s*yes", out, re.I) is not None


def rfkill_wifi(block):
    """`rfkill block|unblock wifi`. (rc, out)."""
    return _exec(["rfkill", "block" if block else "unblock", "wifi"])


def wifi_repair(iface=None):
    """Unblock Wi-Fi rfkill, turn NetworkManager radio on, mark Wi-Fi device managed, and bring the
    link up. Only if NetworkManager still refuses (and no hard block exists): restart NetworkManager
    via the service manager and re-apply. Never edits NetworkManager.state directly."""
    if iface is not None:
        v_iface(iface)
    steps = []
    nm_restarted = False

    def discover_ifaces():
        if iface is not None:
            return [iface]
        found = []
        devs = nm_wifi_devices()
        if devs:
            for d in devs:
                if d["device"] not in found:
                    found.append(d["device"])
        try:
            for w in list_interfaces().get("wifi") or []:
                n = w.get("name")
                if n and IFACE_RE.fullmatch(n) and n != "ptap0" and not n.startswith("p2p-") and n not in found:
                    found.append(n)
        except BrokerError:
            pass
        return found

    ifaces = discover_ifaces()

    def apply_once():
        nonlocal ifaces
        if which("rfkill"):
            rc, _ = rfkill_wifi(False)
            steps.append("rfkill unblock wifi" + ("" if rc == 0 else " (rc=%d)" % rc))
        nm_up = nm_wifi_devices() is not None or nm_radio_state() is not None
        if nm_up:
            rc, _ = nm_radio(True)
            steps.append("nmcli radio wifi on" + ("" if rc == 0 else " (rc=%d)" % rc))
        elif cm_wifi_present():
            ok = cm_enable_wifi()
            steps.append("connmanctl enable wifi" + ("" if ok else " (failed)"))
        if not ifaces:
            ifaces = discover_ifaces()
        for dev in ifaces:
            if nm_up:
                rc, _ = nm_device_set_managed(dev, True)
                steps.append("nmcli device set %s managed yes" % dev + ("" if rc == 0 else " (rc=%d)" % rc))
            rc, _ = link_set(dev, True)
            steps.append("ip link set dev %s up" % dev + ("" if rc == 0 else " (rc=%d)" % rc))

    apply_once()
    muos_started = False
    if muos_net_present() and not sta_ctrl_present():
        rc, _ = muos_network_start()
        muos_started = rc == 0
        steps.append("muOS network service start" + ("" if rc == 0 else " (rc=%d)" % rc))
    rf = rfkill_wifi_state()
    nm_rad = nm_radio_state()
    nm_devs = nm_wifi_devices()
    nm_present = nm_devs is not None or nm_rad is not None
    nm_still_bad = (nm_present and not rf.get("hard_blocked")
                    and (nm_rad is False or (nm_devs and all(d["state"] in ("unavailable", "unmanaged") for d in nm_devs))))
    if nm_still_bad:
        rc, _ = nm_restart()
        nm_restarted = rc == 0
        steps.append("restart NetworkManager" + ("" if rc == 0 else " (rc=%d)" % rc))
        if nm_restarted:
            wait = 0.05 if _test_mode() else 0.5
            for _ in range(6):
                time.sleep(wait)
                if nm_wifi_devices() is not None:
                    break
            apply_once()
            rf = rfkill_wifi_state()
            nm_rad = nm_radio_state()
            nm_devs = nm_wifi_devices()
    hard = bool(rf.get("hard_blocked"))
    if hard:
        repaired = False
    elif nm_present:
        repaired = (rf.get("soft_blocked") is not True and nm_rad is not False
                    and not (nm_devs and all(d["state"] in ("unavailable", "unmanaged") for d in nm_devs)))
    elif muos_net_present():
        repaired = rf.get("soft_blocked") is not True and sta_ctrl_present()
    else:
        repaired = rf.get("soft_blocked") is not True
    return {"repaired": repaired, "hard_blocked": hard, "nm_restarted": nm_restarted, "muos_started": muos_started,
            "iface": ifaces[0] if ifaces else None, "ifaces": ifaces, "steps": steps,
            "rfkill": rf, "nm_radio": nm_rad, "nm_devices": nm_devs}


def nm_radio_state():
    """True/False: `nmcli radio wifi` enabled/disabled; None when NetworkManager is not usable. Read-only."""
    if not which("nmcli"):
        return None
    rc, out = _exec(["nmcli", "radio", "wifi"], root=False)
    if rc or _clean(out).strip() not in ("enabled", "disabled"):
        return None
    return _clean(out).strip() == "enabled"


def nm_radio(on):
    return _checked(["nmcli", "radio", "wifi", "on" if on else "off"], timeout=15)


def nm_dev_disconnect(iface):
    return _checked(["nmcli", "device", "disconnect", v_iface(iface)], timeout=20)


def cm_tether_saved(on):
    """`connmanctl tether wifi on|off` with ConnMan's own saved tethering settings (the user's hotspot)."""
    return _checked(["connmanctl", "tether", "wifi", "on" if on else "off"], timeout=25)


def nm_active_ap(iface):
    """UUID of an active access-point (hotspot) connection on iface that is not one of ours, else None. Read-only."""
    v_iface(iface)
    rc, out = _exec(["nmcli", "-t", "-f", "UUID,TYPE,DEVICE,NAME", "connection", "show", "--active"], root=False)
    if rc:
        return None
    for line in out.splitlines():
        p = line.split(":", 3)
        if len(p) < 4 or p[1] != "802-11-wireless" or p[2] != iface or not UUID_RE.fullmatch(p[0]):
            continue
        if p[3].startswith(ROOM_PREFIXES):
            continue
        rc2, mode = _exec(["nmcli", "-g", "802-11-wireless.mode", "connection", "show", "uuid", p[0]], root=False)
        if rc2 == 0 and _clean(mode).strip() == "ap":
            return p[0]
    return None


def nm_conn_uuid(action, uuid):
    """up|down of the user's own connection by UUID (their hotspot, restored as it was at launch)."""
    if action not in ("up", "down"):
        raise BrokerError("msg.bad_args", "nmcli action")
    return _checked(["nmcli", "-w", "30", "connection", action, "uuid", v_uuid(uuid)], timeout=45)


def cm_tethering():
    """True when ConnMan's wifi technology reports Tethering = True. Read-only."""
    rc, out = _exec(["connmanctl", "technologies"], root=False)
    return rc == 0 and re.search(r"Tethering\s*=\s*True", out) is not None


def iw_aps():
    """[{"name","ssid"}] of the interfaces `iw dev` shows with type AP. Read-only."""
    rc, out = _exec(["iw", "dev"], root=False)
    res, cur = [], None
    if rc:
        return res
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("Interface "):
            cur = {"name": s.split(None, 1)[1], "ssid": None, "type": None}
            res.append(cur)
        elif cur is not None and s.startswith("ssid "):
            cur["ssid"] = s[5:].strip()
        elif cur is not None and s.startswith("type "):
            cur["type"] = s[5:].strip()
    return [{"name": x["name"], "ssid": x["ssid"]} for x in res if x["type"] == "AP"]


def iw_supports_ap():
    """True when `iw list` lists AP under "Supported interface modes". Read-only."""
    rc, out = _exec(["iw", "list"], root=False)
    if rc:
        return False
    m = re.search(r"Supported interface modes:\s*\n((?:\s+\*.*\n?)+)", out)
    return bool(m and re.search(r"\*\s*AP\b(?!/)", m[1]))


def _iw_list():
    rc, out = _exec(["iw", "list"], root=False)
    return out if rc == 0 else ""


COMBO_GROUP_RE = re.compile(r"#\{\s*([^}]*)\}\s*<=\s*(\d+)")
COMBO_TOTAL_RE = re.compile(r"total\s*<=\s*(\d+)")


def iw_ap_concurrency(text=None):
    """Can the driver run an AP NEXT TO the station interface (a second, virtual interface)? From `iw list`
    "valid interface combinations": True when one combination allows managed + AP with total >= 2. False
    when `iw list` describes the wiphy (has "Supported interface modes") but lists no such combination,
    e.g. no combinations block at all (Realtek rtl8733bu on the Miyoo Flip). None when unknown (iw
    missing, empty output). Read-only."""
    text = _iw_list() if text is None else text
    if "Supported interface modes" not in text:
        return None
    m = re.search(r"valid interface combinations:\s*\n((?:[ \t]+.*\n?)+)", text)
    if not m:
        return False
    for combo in re.finditer(r"\*\s*(#\{.*?total\s*<=\s*\d+)", m[1], re.S):   # a combination may wrap lines
        line = combo[1]
        total = COMBO_TOTAL_RE.search(line)
        if not total or int(total[1]) < 2:
            continue
        groups = [([x.strip() for x in g.split(",")], int(n)) for g, n in COMBO_GROUP_RE.findall(line)]
        sta = [i for i, (names, n) in enumerate(groups) if "managed" in names]
        ap = [i for i, (names, n) in enumerate(groups) if "AP" in names]
        if any(a != s or groups[a][1] >= 2 for a in ap for s in sta):
            return True
    return False


def iw_wiphys(text=None):
    """{"phy0": set(modes), ...} from `iw list`: the "Supported interface modes" of EACH wiphy. Read-only."""
    text = _iw_list() if text is None else text
    out, cur, inmodes = {}, None, False
    for line in text.splitlines():
        m = re.match(r"^Wiphy (\S+)", line)
        if m:
            cur, inmodes = m[1], False
            out[cur] = set()
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.startswith("Supported interface modes:"):
            inmodes = True
            continue
        if inmodes:
            mm = re.match(r"^\*\s*(\S+)", s)
            if mm and line.startswith("\t\t"):
                out[cur].add(mm[1])
                continue
            inmodes = False
    return out


def iw_dev_phys():
    """[{"name", "phy", "type"}] from `iw dev` (phy#N headers). Read-only."""
    rc, out = _exec(["iw", "dev"], root=False)
    res, phy = [], None
    if rc:
        return res
    for line in out.splitlines():
        s = line.strip()
        m = re.match(r"^phy#(\d+)", s)
        if m:
            phy = "phy" + m[1]
        elif s.startswith("Interface "):
            res.append({"name": s.split(None, 1)[1], "phy": phy, "type": None})
        elif s.startswith("type ") and res:
            res[-1]["type"] = s[5:].strip()
    return res


WORLD_COUNTRIES = ("00", "99")
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")


def v_country(cc, allow_world=False):
    """A regulatory country for `iw reg set`: two capital letters, or "00" (the world domain) when allowed."""
    if isinstance(cc, str) and (COUNTRY_RE.fullmatch(cc) or (allow_world and cc == "00")):
        return cc
    raise BrokerError("msg.bad_args", "bad Wi-Fi country code")


def reg_blocks(text):
    """`iw reg get` split into {"global": text, "phy0": text, ...}: newer kernels list self-managed wiphys
    (their own country) after the global domain as "phy#N (self-managed)" blocks. Read-only parsing."""
    out, cur = {"global": []}, "global"
    for line in (text or "").splitlines():
        m = re.match(r"^phy#(\d+)", line)
        if m:
            cur = "phy" + m[1]
            out[cur] = []
            continue
        if line.strip() == "global":
            cur = "global"
            continue
        out[cur].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def reg_country(text=None, phy=None):
    """The regulatory country from `iw reg get` ("00" = world), None when unknown. With phy: that wiphy's own
    country when it is self-managed (listed as phy#N), else the global one. Read-only."""
    if text is None:
        rc, text = _exec(["iw", "reg", "get"], root=False)
        if rc:
            return None
    blocks = reg_blocks(text)
    part = blocks.get(phy) if phy and phy in blocks else blocks.get("global", text)
    m = re.search(r"^country (\w\w):", part, re.M) or re.search(r"^country (\w\w):", text, re.M)
    return m[1] if m else None


def reg_set(cc):
    """`iw reg set <CC>`: a user regulatory hint (root). Only wifi_country.py asks for it, with a country the
    user chose (Wi-Fi country) or one learned from the user's own network, and only while the domain is the
    world domain; "00" puts the world domain back (journal undo). Rooms still use only the ROOM_5G channels
    band5_room() allows: never DFS / radar / no-IR. (rc, out)."""
    return _exec(["iw", "reg", "set", v_country(cc, allow_world=True)])


COUNTRY_IE_RE = re.compile(r"^\s*Country:\s*([A-Za-z]{2})\b", re.M)
COUNTRY_IE7_RE = re.compile(r"Unknown IE \(7\):\s*([0-9a-fA-F]{2})\s+([0-9a-fA-F]{2})")


def scan_countries(text):
    """{country: number of BSSes} from `iw dev X scan [dump]`: the Country element (IE 7) the access points
    advertise ("Country: MX  Environment: ...", or a raw "Unknown IE (7): 4d 58 20 ..."). XX / 00 / 99 are
    not countries. Read-only parsing."""
    counts = {}
    for block in re.split(r"(?m)^BSS ", text or "")[1:]:
        m = COUNTRY_IE_RE.search(block)
        cc = m[1].upper() if m else None
        if not cc:
            u = COUNTRY_IE7_RE.search(block)
            if u:
                try:
                    cc = bytes([int(u[1], 16), int(u[2], 16)]).decode("ascii").upper()
                except (ValueError, UnicodeDecodeError):
                    cc = None
        if cc and COUNTRY_RE.fullmatch(cc) and cc != "XX":
            counts[cc] = counts.get(cc, 0) + 1
    return counts


def nearby_countries(iface, active=False):
    """Countries advertised by the access points around (scan_countries). First the kernel's cached results
    (`iw dev X scan dump`, read-only); active=True and nothing found: one normal scan (`iw dev X scan`; passive
    on the channels the world domain does not allow to probe). {"counts": {...}, "bss": n, "how": str}."""
    v_iface(iface)
    rc, out = _exec(["iw", "dev", iface, "scan", "dump"], root=False)
    if rc:
        rc, out = _exec(["iw", "dev", iface, "scan", "dump"])
    text = out if rc == 0 else ""
    how = "scan dump"
    if active and not scan_countries(text):
        text, how = scan(iface), "scan"
    return {"counts": scan_countries(text), "bss": len(re.findall(r"(?m)^BSS ", text)), "how": how}


def room_country(iface, ssid):
    """Read-only: the country a room's access point advertises (Country element), from the kernel's cached scan
    results (`iw dev X scan dump`); None when it advertises none / was not seen."""
    v_iface(iface)
    if not isinstance(ssid, str) or not (0 < len(ssid) <= 32):
        raise BrokerError("msg.bad_args", "ssid")
    rc, out = _exec(["iw", "dev", iface, "scan", "dump"], root=False)
    if rc:
        rc, out = _exec(["iw", "dev", iface, "scan", "dump"])
    for block in re.split(r"(?m)^BSS ", out if rc == 0 else "")[1:]:
        if re.search(r"(?m)^\s*SSID: %s\s*$" % re.escape(ssid), block):
            c = scan_countries("BSS " + block)
            if c:
                return sorted(c)[0]
    return None


def iw_phy_texts(text):
    """`iw list` split per wiphy: {"phy0": text, "phy1": text}. The order is the driver's (the RG35XX-H lists
    phy1 first). Read-only parsing."""
    out, cur = {}, None
    for line in (text or "").splitlines(True):
        m = re.match(r"^Wiphy (\S+)", line)
        if m:
            cur = m[1]
            out[cur] = ""
        if cur is not None:
            out[cur] += line
    return out


def band5_allowed(iw_text=None, reg_text=None):
    """May WE start a transmitter (AP / GO) on 5 GHz channel 36? False when the regulatory domain is the world
    domain 00 / 99 (every 5 GHz rule is NO-IR / PASSIVE-SCAN), when the 5170-5250 rule says NO-IR, or when
    `iw list` marks 5180 MHz "no IR" / "disabled" / "passive scan" or does not list it. True when a country
    is set and channel 36 is usable. None when nothing is known (iw missing). Never changes the domain."""
    iw_text = _iw_list() if iw_text is None else iw_text
    if reg_text is None:
        rc, reg_text = _exec(["iw", "reg", "get"], root=False)
        reg_text = "" if rc else reg_text
    country = reg_country(reg_text)
    freqs = re.findall(r"\*\s*(\d{4}(?:\.\d)?) MHz \[(\d+)\](.*)", iw_text)
    if country is None and not freqs:
        return None
    if country in ("00", "99"):
        return False
    for line in reg_text.splitlines():
        r = re.match(r"\s*\((\d+)\s*-\s*(\d+)\s*@", line)
        if r and int(r[1]) <= 5170 and int(r[2]) >= 5190 and re.search(r"NO-IR|PASSIVE-SCAN", line):
            return False
    if freqs:
        ch36 = [rest for f, ch, rest in freqs if ch == "36" and f.startswith("5180")]
        if not ch36 or re.search(r"(?i)no IR|disabled|passive scan|no ibss", ch36[0]):
            return False
    return country is not None


FREQ_LINE_RE = re.compile(r"\*\s*(\d{4})(?:\.\d)? MHz \[(\d+)\](.*)")
BAD_CHANNEL_RE = re.compile(r"(?i)no IR|disabled|passive scan|no ibss|radar")
BAD_RULE_RE = re.compile(r"NO-IR|PASSIVE-SCAN|DFS")


def band5_room(iw_text=None, reg_text=None, phy=None):
    """Can THIS console create a room on 5 GHz? Read-only (`iw list`, `iw reg get`); never changes anything.
    phy: the wiphy that will host the room (the AP interface's); only its bands / modes count (two-radio
    consoles: RG35XX-H phy0 + phy1). Without phy, or when it is not in `iw list`, every wiphy counts.
    {"ok": bool, "reason": None | "no_5ghz" | "world" | "region" | "unknown", "channels": [36, ...],
     "radio_channels": [...], "country": "ES" | ..., "radio_5ghz": bool | None, "phy": str | None,
     "self_managed": bool, "detail": str}.
    no_5ghz: the radio lists no 5 GHz frequency or has no AP mode. world: world domain 00/99 or no country.
    region: a real country, but every one of 36/40/44/48 is no-IR / radar (DFS) / passive / disabled in
    `iw list` or covered by a NO-IR / PASSIVE-SCAN / DFS rule in `iw reg get`. unknown: iw is missing.
    radio_channels: the room channels the radio lists that are not disabled / radar (what a real country
    could allow; world-domain "no IR" flags are ignored there)."""
    iw_text = _iw_list() if iw_text is None else iw_text
    if reg_text is None:
        rc, reg_text = _exec(["iw", "reg", "get"], root=False)
        reg_text = "" if rc else reg_text
    phys = iw_phy_texts(iw_text)
    used = phy if phy in phys else None
    text = phys[used] if used else (iw_text or "")
    blocks = reg_blocks(reg_text)
    self_managed = bool(used and used in blocks)
    rtext = blocks[used] if self_managed else blocks.get("global", reg_text)
    country = reg_country(reg_text, used)
    freqs = {}
    for f, _ch, rest in FREQ_LINE_RE.findall(text):
        freqs.setdefault(int(f), rest)
    res = {"ok": False, "reason": None, "channels": [], "radio_channels": [], "country": country,
           "radio_5ghz": None, "phy": used, "self_managed": self_managed, "detail": ""}
    where = used or ("all wiphys" if phy is None else "all wiphys (%s not in iw list)" % phy)
    if not (iw_text or "").strip():
        res["reason"], res["detail"] = "unknown", "iw list gave nothing (iw missing?)"
        return res
    res["radio_5ghz"] = any(5000 <= f < 5900 for f in freqs)
    modes = iw_wiphys(text)
    ap = any("AP" in m for m in modes.values())
    res["radio_channels"] = [ch for f, ch in sorted(ROOM_5G.items())
                             if f in freqs and not re.search(r"(?i)disabled|radar", freqs[f])]
    if not res["radio_5ghz"] or not ap:
        res["reason"] = "no_5ghz"
        res["detail"] = "%s: %s" % (where, "no 5 GHz frequency" if not res["radio_5ghz"] else "no AP mode")
        return res
    if country is None or country in WORLD_COUNTRIES:
        res["reason"] = "world"
        res["detail"] = "%s: regulatory domain %s%s" % (where, country or "unknown",
                                                         " (self-managed)" if self_managed else "")
        return res
    rules = []
    for line in rtext.splitlines():
        r = re.match(r"\s*\((\d+)\s*-\s*(\d+)\s*@", line)
        if r:
            rules.append((int(r[1]), int(r[2]), bool(BAD_RULE_RE.search(line))))
    for f, ch in sorted(ROOM_5G.items()):
        if f not in freqs or BAD_CHANNEL_RE.search(freqs[f]):
            continue
        cover = [bad for lo, hi, bad in rules if lo <= f - 10 and hi >= f + 10]
        if not cover or any(cover):          # not allowed by any rule, or a no-IR / DFS rule: never
            continue
        res["channels"].append(ch)
    res["ok"] = bool(res["channels"])
    res["reason"] = None if res["ok"] else "region"
    res["detail"] = "%s: country %s, channels %s" % (where, country, res["channels"] or "none usable")
    return res


def cm_services():
    """[{"flags","name","id"}] from `connmanctl services` (Wi-Fi services only). Read-only."""
    rc, out = _exec(["connmanctl", "services"], root=False)
    res = []
    if rc:
        return res
    for line in out.splitlines():
        toks = line.split()
        if not toks or not CM_SERVICE_RE.fullmatch(toks[-1]):
            continue
        res.append({"flags": line[:4].strip(), "name": line[4:].rsplit(None, 1)[0].strip() if len(toks) > 1 else "",
                    "id": toks[-1]})
    return res


def cm_scan():
    return _checked(["connmanctl", "scan", "wifi"], timeout=25)[0] == 0


def cm_tether(on, ssid=None, psk=None):
    """`connmanctl tether wifi on <ssid> <psk>` / `off`. (rc, out)."""
    if on:
        return _checked(["connmanctl", "tether", "wifi", "on", v_ssid(ssid), v_psk(psk)], timeout=25)
    return _checked(["connmanctl", "tether", "wifi", "off"], timeout=15)


def cm_connect(service):
    return _checked(["connmanctl", "connect", v_cm_service(service)], timeout=45)


def cm_disconnect(service):
    return _checked(["connmanctl", "disconnect", v_cm_service(service)], timeout=20)


def connman_dir():
    if _test_mode() and os.environ.get("PT_CONNMAN_DIR"):
        return os.environ["PT_CONNMAN_DIR"]
    return "/var/lib/connman"


def _cm_file(ssid):
    return os.path.join(connman_dir(), "pixeltether-%s.config" % v_ssid(ssid))


def cm_provision(ssid, psk, cidr=None):
    """Write a ConnMan provisioning file (connman-service.config(5)) so a service for our SSID exists
    with the passphrase and a static IPv4 address (fixed guest address for console rooms, or a
    validated CIDR in the contract subnets for phone rooms; no gateway, no DHCP). Refuses read-only
    or missing directories. Mode 0600 (it holds the passphrase)."""
    v_ssid(ssid)
    v_psk(psk)
    ip = v_cidr(cidr).split("/", 1)[0] if cidr is not None else contract.GUEST
    d = connman_dir()
    if not os.path.isdir(d) or not os.access(d, os.W_OK):
        raise BrokerError("msg.softap_unsupported", "connman provisioning directory not writable")
    path = _cm_file(ssid)
    tmp = path + ".tmp"
    text = ("[service_pixeltether]\nType = wifi\nName = %s\nSecurity = psk\nPassphrase = %s\n"
            "IPv4 = %s/255.255.255.0\n" % (ssid, psk, ip))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)
    return path


def cm_unprovision(ssid):
    try:
        os.unlink(_cm_file(ssid))
        return True
    except FileNotFoundError:
        return False


# iwd
def iwd_devices():
    """Device names iwd manages (`iwctl device list`), [] when iwd is absent/not running. Read-only."""
    if not which("iwctl"):
        return []
    rc, out = _exec(["iwctl", "device", "list"], root=False)
    if rc:
        return []
    names = []
    for line in _clean(out).splitlines():
        p = line.split()
        if len(p) >= 4 and p[0] != "Name" and IFACE_RE.fullmatch(p[0]) and p[-1] in ("station", "ap", "ad-hoc"):
            names.append(p[0])
    return names


def iwd_ap_start(iface, ssid, psk):
    v_iface(iface)
    v_ssid(ssid)
    v_psk(psk)
    rc, out = _checked(["iwctl", "device", iface, "set-property", "Mode", "ap"], timeout=15)
    if rc:
        return rc, out
    return _checked(["iwctl", "ap", iface, "start", ssid, psk], timeout=25)


def iwd_ap_stop(iface):
    v_iface(iface)
    _exec(["iwctl", "ap", iface, "stop"], timeout=15)
    return _checked(["iwctl", "device", iface, "set-property", "Mode", "station"], timeout=15)


def iwd_join(iface, ssid, psk):
    v_iface(iface)
    return _checked(["iwctl", "--passphrase", v_psk(psk), "station", iface, "connect", v_ssid(ssid)], timeout=60)


def iwd_connected(iface):
    """Name of the network the station is connected to (restore), or None. Read-only."""
    v_iface(iface)
    rc, out = _exec(["iwctl", "station", iface, "show"], root=False)
    if rc:
        return None
    m = re.search(r"^\s*Connected network\s+(.+?)\s*$", _clean(out), re.M)
    if m and KNOWN_SSID_RE.fullmatch(m[1]):
        return m[1]
    return None


def iwd_disconnect(iface):
    return _checked(["iwctl", "station", v_iface(iface), "disconnect"], timeout=15)


def iwd_forget(ssid):
    """iwd stores a passphrase profile for every network joined with --passphrase: drop ours."""
    return _checked(["iwctl", "known-networks", v_ssid(ssid), "forget"], timeout=15)


def iwd_reconnect(iface, name):
    return _checked(["iwctl", "station", v_iface(iface), "connect", v_user_ssid(name)], timeout=45)


def iwd_scan(iface):
    """PixelTether SSIDs in range through iwd."""
    v_iface(iface)
    _exec(["iwctl", "station", iface, "scan"], timeout=15)
    rc, out = _exec(["iwctl", "station", iface, "get-networks"], timeout=15)
    if rc:
        return []
    found = set()
    for tok in re.findall(r"[A-Za-z0-9_.-]{1,32}", _clean(out)):
        if _is_room_ssid(tok):
            found.add(tok)
    return sorted(found)


# plain interface helpers for the hostapd-on-the-station-interface path
def iface_set_managed(iface):
    """Give an interface back to station mode after hostapd used it (`iw dev X set type managed`)."""
    v_iface(iface)
    _exec(["ip", "link", "set", "dev", iface, "down"])
    return _exec(["iw", "dev", iface, "set", "type", "managed"])


def iw_scan_ssids(iface):
    """PixelTether SSIDs from a raw `iw dev X scan` (last-resort scan)."""
    return sorted({s for s, _f in iw_scan_rooms(iface)})


def iw_scan_rooms(iface, text=None):
    """[[ssid, MHz or None]] from a raw `iw dev X scan` (BSS blocks: "freq: 5180" then "SSID: ...")."""
    out = scan(iface) if text is None else text
    found, freq = {}, None
    for line in out.splitlines():
        if line.startswith("BSS "):
            freq = None
        m = re.match(r"^\s*freq:\s*(\d{4})", line)
        if m:
            freq = int(m[1])
        m = re.match(r"^\s*SSID:\s*(\S+)\s*$", line)
        if m and _is_room_ssid(m[1]):
            found.setdefault(m[1], freq)
    return sorted([s, f] for s, f in found.items())


# ---- journal restore / disconnect
def restore(journal=None, log=None):
    """Undo every journaled change. Returns (undone, errors). The Wi-Fi preparation of a search that
    never became a session (radio switched on, network left) is restored too."""
    import net_common as nc
    undone, errors = (journal or nc.Journal()).undo_all(log)
    if journal is None:
        u2, e2 = nc.Journal(nc.spath(nc.WIFI_PREP)).undo_all(log)
        undone, errors = list(undone) + list(u2), list(errors) + list(e2)
    return undone, errors


def disconnect(wait=15.0, keep_wifi_prep=False):
    """Stop linkd (SIGTERM, then SIGKILL) and restore the system. (undone, errors, hard_errors).
    keep_wifi_prep: the Wi-Fi preparation of the Wi-Fi screen (radio on, network left) stays (the
    automatic search stops one announcement and goes on scanning)."""
    import linkd
    import net_common as nc
    errors = []
    alive, pid = linkd.daemon_alive()
    if alive and pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        end = time.monotonic() + wait
        while time.monotonic() < end and linkd.daemon_alive()[0]:
            time.sleep(0.05)
        if linkd.daemon_alive()[0]:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            time.sleep(0.3)
            errors.append("daemon had to be killed")
    import net_common as nc2
    undone, e2 = restore(nc2.Journal()) if keep_wifi_prep else restore()
    return undone, errors + e2, e2


# ================================================================== the user's own Wi-Fi (Settings & status > Wi-Fi)
# Scan / connect / forget the user's networks with the firmware's own tool, so the system's Wi-Fi settings see
# them. Secrets NEVER go to argv (other processes can read it) nor to the log: nmcli gets a 0600 passwd-file
# deleted right after, ConnMan a 0600 provisioning file, iwd its own 0600 .psk profile, wpa_supplicant the
# control socket (wifi_manager.py). Network names are masked in broker.log while an operation runs (masked()).
_MASK = []


class masked(object):
    """with masked(ssid, secret): every exec logged meanwhile shows <net> instead of these values (and their hex
    form, which ConnMan service ids and wpa_supplicant use)."""

    def __init__(self, *values):
        self.values = []
        for v in values:
            if isinstance(v, str) and v:
                self.values += [v, v.encode("utf-8").hex()]

    def __enter__(self):
        _MASK.extend(self.values)
        return self

    def __exit__(self, *exc):
        for v in self.values:
            if v in _MASK:
                _MASK.remove(v)
        return False


def mask_text(s):
    if not _MASK or not isinstance(s, str):
        return s
    for v in sorted(set(_MASK), key=len, reverse=True):
        if len(v) >= 2:
            s = s.replace(v, "<net>")
    return s


def v_user_ssid(x):
    """A network name typed or picked by the user: 1-32 UTF-8 bytes, no control characters, not starting with
    "-" (never mistaken for an option)."""
    if not isinstance(x, str) or not x or len(x.encode("utf-8")) > 32 or re.search(r"[\x00-\x1f\x7f]", x) \
            or x.startswith("-"):
        raise BrokerError("msg.bad_args", "network name")
    return x


def v_user_secret(x):
    """WPA/WPA2/WPA3 passphrase: 8-63 printable ASCII characters, or a 64-hex-digit PSK."""
    if isinstance(x, str) and (re.fullmatch(r"[0-9a-fA-F]{64}", x)
                               or (8 <= len(x) <= 63 and all(32 <= ord(ch) <= 126 for ch in x))):
        return x
    raise BrokerError("msg.wifi_bad_password", "8-63 printable ASCII characters")


def sec_kind(text):
    """open | psk | sae | wep | eap from a tool's security text (nmcli SECURITY, wpa flags, iwd, ConnMan)."""
    t = (text or "").upper()
    if not t.strip() or t.strip() in ("--", "NONE", "OPEN", "[ESS]"):
        return "open"
    if "802.1X" in t or "EAP" in t or "8021X" in t:
        return "eap"
    if ("SAE" in t or "WPA3" in t) and not re.search(r"WPA2|WPA1|\bWPA\b|PSK(?!-SAE)", t.replace("WPA3", "")):
        return "sae"
    if "WEP" in t and "WPA" not in t and "PSK" not in t:
        return "wep"
    if re.search(r"WPA|PSK|RSN|SAE", t):
        return "psk"
    return "open" if "ESS" in t else "psk"


def _write_secret_file(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)
    return path


def _nm_split(line):
    """nmcli -t -e yes: fields split on ":" with "\\:" and "\\\\" escaped."""
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur, esc = cur + ch, False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def uw_nm_scan(iface, text=None):
    """[{"ssid", "signal" (0-100), "security", "freq", "current"}] from `nmcli device wifi list --rescan yes`."""
    if text is None:
        v_iface(iface)
        rc, text = _checked(["nmcli", "-t", "-e", "yes", "-f", "IN-USE,SSID,SIGNAL,SECURITY,FREQ", "device", "wifi",
                             "list", "ifname", iface, "--rescan", "yes"], timeout=30)
        if rc:
            return None
    nets = []
    for line in text.splitlines():
        p = _nm_split(line.rstrip("\n"))
        if len(p) < 5 or not p[1]:
            continue
        f = re.match(r"\s*(\d{4})", p[4])
        nets.append({"ssid": p[1], "signal": int(p[2]) if p[2].strip().isdigit() else None,
                     "security": sec_kind(p[3]), "freq": int(f[1]) if f else None, "current": p[0].strip() == "*"})
    return nets


def uw_nm_saved(text=None):
    """[{"name", "uuid"}] of the user's NetworkManager Wi-Fi profiles (ours, PixelTether-*, excluded)."""
    if text is None:
        rc, text = _exec(["nmcli", "-t", "-e", "yes", "-f", "NAME,UUID,TYPE", "connection", "show"], root=False)
        if rc:
            return []
    out = []
    for line in text.splitlines():
        p = _nm_split(line)
        if len(p) >= 3 and p[2] == "802-11-wireless" and UUID_RE.fullmatch(p[1]) \
                and not p[0].startswith(contract.P2P_NAME_PREFIX):
            out.append({"name": p[0], "uuid": p[1]})
    return out


def uw_nm_connect(iface, ssid, secret=None, kind="psk", hidden=False):
    """Join a network with NetworkManager; the profile is the normal system one (autoconnect on). The secret
    goes through a 0600 passwd-file (deleted right after), never argv. A profile created here is deleted again
    when the activation fails. (rc, out)."""
    v_iface(iface)
    v_user_ssid(ssid)
    if secret is not None:
        v_user_secret(secret)
    if kind not in ("open", "psk", "sae"):
        raise BrokerError("msg.wifi_unsupported_security", kind)
    prof = [p for p in uw_nm_saved() if p["name"] == ssid]
    created = None
    if prof:
        ref = prof[0]["uuid"]
    else:
        argv = ["nmcli", "connection", "add", "type", "wifi", "con-name", ssid, "ifname", iface, "ssid", ssid,
                "connection.autoconnect", "yes"]
        if kind != "open":
            argv += ["wifi-sec.key-mgmt", "sae" if kind == "sae" else "wpa-psk"]
        if hidden:
            argv += ["802-11-wireless.hidden", "yes"]
        rc, out = _checked(argv, timeout=20)
        m = re.search(r"\(([0-9a-fA-F-]{36})\)", out or "")
        if rc or not m:
            return (rc or 1), out
        ref = created = m[1]
    argv = ["nmcli", "-w", "40", "connection", "up", "uuid", ref]
    pw = None
    if secret is not None:
        import net_common as nc
        nc.ensure_state_dir()
        pw = _write_secret_file(nc.spath("nm-passwd-%d" % os.getpid()), "802-11-wireless-security.psk:%s\n" % secret)
        argv += ["passwd-file", pw]
    try:
        rc, out = _checked(argv, timeout=55)
    finally:
        if pw:
            try:
                os.unlink(pw)
            except OSError:
                pass
    if rc and created:
        _exec(["nmcli", "connection", "delete", "uuid", created], timeout=15)
    return rc, out


def uw_nm_forget(uuid):
    return _checked(["nmcli", "connection", "delete", "uuid", v_uuid(uuid)], timeout=20)


def uw_cm_scan(text=None, details=None):
    """[{"ssid", "signal", "security", "freq", "current", "saved", "id"}] from ConnMan (scan, services, then the
    details of up to 30 services: Strength / Security)."""
    if text is None:
        _checked(["connmanctl", "scan", "wifi"], timeout=25)
        rc, text = _exec(["connmanctl", "services"], root=False)
        if rc:
            return None
    nets = []
    for line in text.splitlines():
        toks = line.split()
        if not toks or not CM_SERVICE_RE.fullmatch(toks[-1]) or toks[-1].split("_")[2] == "hidden":
            continue
        sid, flags = toks[-1], line[:4]
        name = line[4:].rsplit(None, 1)[0].strip() if len(toks) > 1 else ""
        if not name or name.startswith(contract.P2P_NAME_PREFIX):
            continue
        nets.append({"ssid": name, "signal": None, "security": sec_kind(sid.split("_managed_")[-1].replace("none", "")),
                     "freq": None, "current": "O" in flags or "R" in flags, "saved": "*" in flags, "id": sid})
    for n in nets[:30]:
        if details is not None:
            out = details.get(n["id"], "")
        else:
            rc, out = _exec(["connmanctl", "services", n["id"]], root=False)
            out = "" if rc else out
        m = re.search(r"^\s*Strength\s*=\s*(\d+)", out, re.M)
        if m:
            n["signal"] = int(m[1])
    return nets


def _cm_user_file(ssid):
    return os.path.join(connman_dir(), "pixeltether-wifi-%s.config" % v_user_ssid(ssid).encode("utf-8").hex()[:48])


def uw_cm_provision(ssid, secret, hidden=False):
    """ConnMan provisioning file (connman-service.config(5), mode 0600) for the user's network: SSID in hex,
    the passphrase, DHCP. ConnMan keeps it as the saved network; forgetting deletes it."""
    v_user_ssid(ssid)
    v_user_secret(secret)
    d = connman_dir()
    if not os.path.isdir(d) or not os.access(d, os.W_OK):
        raise BrokerError("msg.wifi_system_settings", "connman provisioning directory not writable")
    text = "[service_pixeltether_wifi]\nType = wifi\nSSID = %s\nPassphrase = %s\n%s" % (
        ssid.encode("utf-8").hex(), secret, "Hidden = true\n" if hidden else "")
    return _write_secret_file(_cm_user_file(ssid), text)


def uw_cm_forget(ssid, service=None):
    if service:
        _checked(["connmanctl", "config", v_cm_service(service), "--remove"], timeout=15)
    try:
        os.unlink(_cm_user_file(ssid))
    except FileNotFoundError:
        pass
    return 0, ""


def iwd_dir():
    if _test_mode() and os.environ.get("PT_IWD_DIR"):
        return os.environ["PT_IWD_DIR"]
    return "/var/lib/iwd"


def iwd_profile_name(ssid):
    """iwd's file name for a network: the SSID when it is only [A-Za-z0-9 _-], else "=" + hex (iwd.network(5))."""
    v_user_ssid(ssid)
    return ssid if re.fullmatch(r"[A-Za-z0-9 _-]+", ssid) else "=" + ssid.encode("utf-8").hex()


def uw_iwd_scan(iface, text=None, known=None):
    """[{"ssid", "signal" (dBm), "security", "current", "saved"}] from `iwctl station X get-networks rssi-dbms`."""
    if text is None:
        v_iface(iface)
        _exec(["iwctl", "station", iface, "scan"], timeout=15)
        time.sleep(3)
        rc, text = _exec(["iwctl", "station", iface, "get-networks", "rssi-dbms"], timeout=15)
        if rc:
            return None
        rc, kout = _exec(["iwctl", "known-networks", "list"], timeout=15)
        known = set()
        for line in _clean(kout).splitlines()[4:] if not rc else []:
            p = re.split(r"\s{2,}", line.strip())
            if p and p[0]:
                known.add(p[0])
    nets = []
    for line in _clean(text).splitlines():
        s = line.rstrip()
        cur = bool(re.match(r"^\s*>", s))
        p = [x for x in re.split(r"\s{2,}", s.strip().lstrip(">").strip()) if x]
        if len(p) < 3 or p[0] in ("Network name", "Available networks") or set(p[0]) <= set("-"):
            continue
        m = re.match(r"^-?\d+$", p[-1].strip())
        sig = int(p[-1]) if m else None
        if sig is not None and abs(sig) > 300:
            sig //= 100                                        # some iwctl versions print dBm * 100
        nets.append({"ssid": p[0], "signal": sig, "security": sec_kind(p[1] if p[1] != "open" else ""),
                     "freq": None, "current": cur, "saved": p[0] in (known or set())})
    return nets


def uw_iwd_connect(iface, ssid, secret=None, hidden=False):
    """iwd: the passphrase goes to iwd's own profile (/var/lib/iwd/<name>.psk, 0600), then `iwctl station X
    connect[-hidden] <ssid>` (no secret in argv)."""
    v_iface(iface)
    v_user_ssid(ssid)
    if secret is not None:
        v_user_secret(secret)
        d = iwd_dir()
        if not os.path.isdir(d) or not os.access(d, os.W_OK):
            raise BrokerError("msg.wifi_system_settings", "iwd profile directory not writable")
        _write_secret_file(os.path.join(d, iwd_profile_name(ssid) + ".psk"), "[Security]\nPassphrase=%s\n" % secret)
        time.sleep(0.5)                                        # iwd watches its directory
    return _checked(["iwctl", "station", iface, "connect-hidden" if hidden else "connect", ssid], timeout=45)


def uw_iwd_forget(ssid):
    return _checked(["iwctl", "known-networks", v_user_ssid(ssid), "forget"], timeout=15)


def uw_link(iface):
    """{"ssid", "signal_dbm", "freq_mhz"} of the station from `iw dev X link`. Read-only."""
    res = {"ssid": None, "signal_dbm": None, "freq_mhz": None}
    v_iface(iface)
    rc, out = _exec(["iw", "dev", iface, "link"], root=False)
    if rc or "Not connected" in out:
        return res
    m = re.search(r"^\s*SSID:\s?(.*)$", out, re.M)
    res["ssid"] = m[1] if m else None
    m = re.search(r"signal:\s*(-?\d+)", out)
    res["signal_dbm"] = int(m[1]) if m else None
    m = re.search(r"freq:\s*(\d+)", out)
    res["freq_mhz"] = int(m[1]) if m else None
    return res


def uw_iw_dump(iface, text=None):
    """[{"ssid", "freq", "signal" (dBm), "security"}] from `iw dev X scan dump` (kernel cache; read-only): the
    band and signal for tools that do not give them (ConnMan, iwd)."""
    if text is None:
        v_iface(iface)
        rc, text = _exec(["iw", "dev", iface, "scan", "dump"], root=False)
        if rc:
            rc, text = _exec(["iw", "dev", iface, "scan", "dump"])
        if rc:
            return []
    out = []
    for block in re.split(r"(?m)^BSS ", text or "")[1:]:
        m = re.search(r"^\s*SSID:\s?(.*)$", block, re.M)
        if not m or not m[1]:
            continue
        f = re.search(r"^\s*freq:\s*(\d+)", block, re.M)
        s = re.search(r"^\s*signal:\s*(-?\d+)", block, re.M)
        sec = "SAE" if re.search(r"Authentication suites:.*SAE", block) and not re.search(
            r"Authentication suites:.*PSK", block) else ("PSK" if re.search(r"^\s*(RSN|WPA):", block, re.M)
                                                        else ("WEP" if "Privacy" in block else ""))
        out.append({"ssid": m[1], "freq": int(f[1]) if f else None, "signal": int(s[1]) if s else None,
                    "security": sec_kind(sec)})
    return out


def uw_dhcp(iface):
    """One DHCP lease for the station when nothing else asked for one (plain wpa_supplicant firmwares):
    udhcpc -n -q (quit after the lease), else dhcpcd -1. (rc, out)."""
    v_iface(iface)
    if which("udhcpc"):
        return _exec(["udhcpc", "-i", iface, "-n", "-q", "-t", "4", "-T", "3"], timeout=25)
    if which("dhcpcd"):
        return _exec(["dhcpcd", "-1", "-4", iface], timeout=25)
    return 127, "no DHCP client"


# ================================================================== temporary Wi-Fi driver swap (wifi_driver.py)
def file_sha256(path):
    """Read-only: hex SHA-256 of a file, None when unreadable."""
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def module_vermagic(name):
    """Read-only: vermagic of an installed kernel module (modinfo), None when unknown."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name or ""):
        raise BrokerError("msg.bad_args", "module name")
    rc, out = _exec(["modinfo", "-F", "vermagic", name], root=False)
    return out.strip() if rc == 0 and out.strip() else None


def wifi_driver_swap(pkg_id, action):
    """Load a downloaded Wi-Fi driver package in place of the console's own module ("load") or put the original back
    ("restore"). Closed: pkg_id must be in the app's catalog (wifi_driver.catalog()), every file must match its
    SHA-256, only the package's module names are removed or inserted, and the firmware is read from a folder in /tmp
    (firmware_class's runtime extra path, restored afterwards). Nothing is installed: a reboot always brings the
    original back."""
    import wifi_driver
    import net_common as nc  # local: net_common imports this module
    pkg = wifi_driver.package(pkg_id)
    if pkg is None or action not in ("load", "restore"):
        raise BrokerError("msg.bad_args", "wifi driver")
    d = wifi_driver.store_dir(pkg["id"])
    fwdir = (os.environ.get("PT_WIFI_FW_DIR") if _test_mode() else None) or wifi_driver.FW_DIR
    fwparam = (os.environ.get("PT_SYS_ROOT", "") if _test_mode() else "") + "/sys/module/firmware_class/parameters/path"
    keep = os.path.join(nc.state_dir(), "wifi-driver-swap.json")   # what "load" changed: firmware path, modules

    def kept():
        try:
            with open(keep) as f:
                k = json.load(f)
            return k if isinstance(k, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_kept(k):
        nc.ensure_state_dir()
        with open(keep, "w") as f:
            json.dump(k, f)
    log = []

    def run(argv, timeout=20):
        rc, out = _exec(argv, timeout=timeout)
        log.append("%s %s rc=%d %s" % (os.path.basename(argv[0]), os.path.basename(argv[1]) if len(argv) > 1 else "",
                                         rc, (out or "").strip()[-80:]))
        return rc

    def ifaces_down():
        try:
            for n in os.listdir(nc.sysfs_net()):
                if os.path.isdir(os.path.join(nc.sysfs_net(), n, "wireless")) and IFACE_RE.fullmatch(n):
                    _exec(["ip", "link", "set", n, "down"], timeout=5)
        except OSError:
            pass

    def set_fwpath(value):
        _exec(["tee", fwparam], timeout=5, input=value)

    # mac80211 (rtw88) gives up on the room after a few missed beacons (field: the phone's short off-channel gaps
    # -> "beacon loss" -> a 5-7 s reconnect); more patience while the downloaded driver is loaded (runtime module
    # parameters, put back on restore; a reboot resets them too)
    m80211 = (os.environ.get("PT_SYS_ROOT", "") if _test_mode() else "") + "/sys/module/mac80211/parameters"
    tolerant = {"beacon_loss_count": "30", "probe_wait_ms": "1500", "max_probe_tries": "10", "max_nullfunc_tries": "10"}

    def m80211_read():
        out = {}
        for k in tolerant:
            try:
                with open(os.path.join(m80211, k)) as f:
                    v = f.read().strip()
                if re.fullmatch(r"\d{1,6}", v):
                    out[k] = v
            except OSError:
                pass
        return out

    def m80211_write(vals):
        for k, v in vals.items():
            if k in tolerant and re.fullmatch(r"\d{1,6}", str(v)):
                _exec(["tee", os.path.join(m80211, k)], timeout=5, input=str(v))

    def restore():
        ifaces_down()
        loaded = wifi_driver.loaded_modules()
        for m in reversed(pkg["modules"]):
            if m in loaded:
                run(["rmmod", m])
        k = kept()
        rc = 0
        for m in k.get("unloaded") or []:
            if m in (pkg.get("replaces") or []):
                rc = run(["modprobe", m], timeout=30) or rc
        if "fw" in k:
            set_fwpath(k["fw"] or "")
        if isinstance(k.get("mac80211"), dict):
            m80211_write(k["mac80211"])
        try:
            os.unlink(keep)
        except OSError:
            pass
        shutil.rmtree(fwdir, ignore_errors=True)
        return rc

    if action == "restore":
        rc = restore()
        ptlog.log("wifi_driver_swap restore %s: %s" % (pkg_id, "; ".join(log)))
        return rc, "; ".join(log)
    for name, want in pkg["files"].items():
        if file_sha256(os.path.join(d, name)) != want:
            return 1, "file %s does not match its SHA-256" % name
    try:                                              # firmware from /tmp: nothing written under /lib/firmware
        shutil.rmtree(fwdir, ignore_errors=True)
        for src, dst in pkg.get("firmware") or []:
            out = os.path.normpath(os.path.join(fwdir, dst))
            if not out.startswith(fwdir + os.sep):
                return 1, "bad firmware path"
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copyfile(os.path.join(d, src), out)
        prev = ""
        try:
            with open(fwparam) as f:
                prev = f.read().strip()
        except OSError:
            pass
        k = kept()
        k.setdefault("fw", prev)
        k.setdefault("unloaded", [])
        save_kept(k)
    except OSError as e:
        return 1, "firmware staging: %s" % e
    if pkg.get("firmware"):
        set_fwpath(fwdir)
    ifaces_down()
    loaded = wifi_driver.loaded_modules()
    for m in pkg.get("replaces") or []:
        if m in loaded:
            if run(["rmmod", m]):
                restore()
                return 1, "; ".join(log)
            k["unloaded"].append(m)
            save_kept(k)
    for m in pkg["modules"]:
        if m in wifi_driver.loaded_modules():
            continue
        if run(["insmod", os.path.join(d, m + ".ko")]):
            restore()
            ptlog.log("wifi_driver_swap load %s FAILED: %s" % (pkg_id, "; ".join(log)))
            return 1, "; ".join(log)
    k = kept()
    if "mac80211" not in k:
        k["mac80211"] = m80211_read()
        save_kept(k)
    m80211_write(tolerant)
    log.append("mac80211 patience %s" % ",".join("%s=%s" % kv for kv in sorted(tolerant.items())))
    ptlog.log("wifi_driver_swap load %s: %s" % (pkg_id, "; ".join(log)))
    return 0, "; ".join(log)


# ================================================================== the closed list
OPS = {
    "list_interfaces": list_interfaces, "query_capabilities": query_capabilities, "wifi_on": wifi_on,
    "scan": scan, "survey": survey, "link_info": link_info, "p2p_find": p2p_find,
    "p2p_group_remove": p2p_group_remove, "p2p_pair": p2p_pair, "set_ip": set_ip, "del_ip": del_ip,
    "link_set": link_set, "routes": routes, "route_get": route_get,
    "apply_optimizations": apply_optimizations, "restore_optimizations": restore_optimizations,
    "stats": None, "restore": restore, "disconnect": disconnect,
    "usb_prepare_configfs": usb_prepare_configfs, "usb_modprobe": usb_modprobe, "configfs_mount": configfs_mount,
    "configfs_umount": configfs_umount, "configfs_mounted": configfs_mounted, "iface_add_ap": iface_add_ap, "iface_del": iface_del,
    "start_hostapd": start_hostapd, "start_ap_supplicant": start_ap_supplicant,
    "netmgr_set_managed": netmgr_set_managed, "nm_device_set_managed": nm_device_set_managed,
    "nm_restart": nm_restart, "wifi_repair": wifi_repair, "muos_network_start": muos_network_start, "get_power_save": get_power_save,
    # Wi-Fi Direct without P2P (access-point link)
    "nm_wifi_devices": nm_wifi_devices, "nm_wifi_device": nm_wifi_device, "nm_active_wifi": nm_active_wifi, "nm_ap_up": nm_ap_up,
    "nm_wifi_join": nm_wifi_join, "nm_conn": nm_conn, "nm_list_ssids": nm_list_ssids, "nm_list_rooms": nm_list_rooms, "nm_our_profiles": nm_our_profiles,
    "cm_wifi_present": cm_wifi_present, "cm_enable_wifi": cm_enable_wifi, "cm_services": cm_services,
    "cm_scan": cm_scan, "cm_tether": cm_tether, "cm_connect": cm_connect, "cm_disconnect": cm_disconnect,
    "cm_provision": cm_provision, "cm_unprovision": cm_unprovision,
    "iwd_devices": iwd_devices, "iwd_ap_start": iwd_ap_start, "iwd_ap_stop": iwd_ap_stop,
    "iwd_join": iwd_join, "iwd_connected": iwd_connected, "iwd_disconnect": iwd_disconnect,
    "iwd_forget": iwd_forget, "iwd_reconnect": iwd_reconnect, "iwd_scan": iwd_scan,
    "iface_set_managed": iface_set_managed, "iw_scan_ssids": iw_scan_ssids, "iw_scan_rooms": iw_scan_rooms,
    "cm_powered": cm_powered, "rfkill_wifi_state": rfkill_wifi_state,
    "rfkill_wifi_blocked": rfkill_wifi_blocked, "rfkill_wifi": rfkill_wifi,
    "nm_radio_state": nm_radio_state, "nm_radio": nm_radio, "nm_dev_disconnect": nm_dev_disconnect,
    "cm_disable_wifi": cm_disable_wifi, "cm_tethering": cm_tethering, "iw_aps": iw_aps, "iw_supports_ap": iw_supports_ap,
    "iw_ap_concurrency": iw_ap_concurrency, "iw_wiphys": iw_wiphys, "iw_dev_phys": iw_dev_phys, "reg_country": reg_country, "band5_allowed": band5_allowed, "band5_room": band5_room, "reg_set": reg_set, "uw_nm_scan": uw_nm_scan, "uw_nm_saved": uw_nm_saved, "uw_nm_connect": uw_nm_connect,
    "uw_nm_forget": uw_nm_forget, "uw_cm_scan": uw_cm_scan, "uw_cm_provision": uw_cm_provision, "uw_cm_forget": uw_cm_forget,
    "uw_iwd_scan": uw_iwd_scan, "uw_iwd_connect": uw_iwd_connect, "uw_iwd_forget": uw_iwd_forget, "uw_link": uw_link,
    "uw_iw_dump": uw_iw_dump, "uw_dhcp": uw_dhcp, "nearby_countries": nearby_countries, "scan_countries": scan_countries,
    # USB role choice
    "usb_role_read": usb_role_read, "usb_role_write": usb_role_write, "proc_signal": proc_signal,
    "usb_udc_write": usb_udc_write,
    # muOS-protocol USB link
    "mulink_modprobe": mulink_modprobe, "mulink_mount_ffs": mulink_mount_ffs,
    "mulink_umount_ffs": mulink_umount_ffs, "usb_devnode": usb_devnode,
    # temporary Wi-Fi driver swap of a known console (wifi_driver.SPECS, SHA-256 checked)
    "file_sha256": file_sha256, "module_vermagic": module_vermagic, "wifi_driver_swap": wifi_driver_swap,
    "room_country": room_country,
}


def stats(iface):
    """Interface counters from sysfs (no command is run) plus link_info."""
    v_iface(iface)
    import net_common as nc
    d = {}
    base = os.path.join(nc.sysfs_net(), iface, "statistics")
    for k in ("rx_bytes", "tx_bytes", "rx_packets", "tx_packets", "rx_errors", "tx_errors", "rx_dropped",
              "tx_dropped"):
        try:
            with open(os.path.join(base, k)) as f:
                d[k] = int(f.read().strip())
        except (OSError, ValueError):
            d[k] = None
    d.update(link_info(iface))
    return d


OPS["stats"] = stats


def call(op, *args, **kw):
    """Dispatch by name; unknown names are refused (closed list)."""
    fn = OPS.get(op)
    if fn is None:
        raise BrokerError("msg.bad_args", "unknown broker operation")
    return fn(*args, **kw)
