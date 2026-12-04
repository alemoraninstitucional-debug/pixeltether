"""PixelTether Network Broker: the ONLY place that runs privileged commands.

A CLOSED list of operations (OPS below). Every operation validates its parameters, builds a
fixed argv from a template and runs it. There is no function that takes a caller-supplied
command line, no shell, and nothing received from the remote console ever reaches this module
(the broker is called by linkd/ptctl on behalf of the LOCAL user only).

Privilege selection (contract section 7), see privilege():
  euid 0            -> direct
  PT_ESUDO (non-empty, validated: sudo|doas + -n/-E/--preserve-env[=LIST]) -> that wrapper
                      (always non-interactive; must pass a `true` probe)
  otherwise         -> none (callers report msg.no_root). Bare `sudo -n` is deliberately NOT tried
                      (coordinator decision from the PortMaster research: ESUDO empty = no sudo).

Elevating the whole Python process (ptctl re-exec) is the one place where Python code that may
live on a writable SD card runs as root. elevate_argv() mitigates that (resolved script path,
refuses group/world-writable backend files, isolated interpreter, scrubbed environment); the
residual risk is documented in docs/NETWORK-BROKER.md.

Test-only: PT_ALLOW_TEST=1 lets PATH and PT_* overrides through; production uses a fixed PATH.
"""
import ipaddress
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

HERE = os.path.dirname(os.path.abspath(__file__))
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


class BrokerError(Exception):
    """Validation / privilege failure. key is a msg.* key."""

    def __init__(self, key, detail=""):
        Exception.__init__(self, key + (": " + detail if detail else ""))
        self.key = key
        self.detail = detail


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


def v_cidr(x):
    if not isinstance(x, str) or x.count("/") != 1:
        raise BrokerError("msg.bad_args", "cidr")
    ip, plen = x.split("/")
    if plen != str(contract.PREFIX_LEN):
        raise BrokerError("msg.bad_args", "prefix length")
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
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=timeout, input=input,
                           stdin=subprocess.DEVNULL if input is None else None,
                           env=_child_env())
        return p.returncode, p.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, os.path.basename(argv[0]) + ": timeout"
    except OSError as e:
        return 126, str(e)


def _child_env():
    if _test_mode():
        return dict(os.environ)
    return {"PATH": SYSTEM_PATH, "LC_ALL": "C", "LANG": "C"}


def which(name):
    path = os.environ.get("PATH", "") + ":/usr/sbin:/sbin:/usr/local/sbin" if _test_mode() else SYSTEM_PATH
    return shutil.which(name, path=path)


def auth_mode(refresh=False):
    """("root"|"esudo"|"sudo-n"|"none", prefix list or None)."""
    if os.geteuid() == 0:
        return "root", []
    if os.environ.get("PT_NO_SUDO"):
        return "none", None
    if refresh or "v" not in _AUTH_CACHE:
        res = ("none", None)
        es = parse_esudo(os.environ.get("PT_ESUDO", ""))
        if es and which(es[0]):
            rc, _ = _plain_run([which(es[0])] + es[1:] + ["true"], timeout=4)
            if rc == 0:
                res = ("esudo", [which(es[0])] + es[1:])
        # No bare `sudo -n` fallback: when PortMaster's ESUDO is empty and we are not root, the
        # firmware has no usable sudo (stub sudo on ROCKNIX/AmberELEC/UnofficialOS) -> msg.no_root.
        _AUTH_CACHE["v"] = res
    return _AUTH_CACHE["v"]


def privilege():
    """(mode, prefix). Contract section 7 order: root, PT_ESUDO, sudo -n, none."""
    return auth_mode()


def can_elevate():
    return auth_mode()[0] in ("root", "esudo", "sudo-n")


def reset_cache():
    _AUTH_CACHE.clear()


# ---------------------------------------------------------------- elevation of the python process
def _unsafe_mode(path):
    try:
        m = os.stat(path).st_mode
    except OSError:
        return True
    return bool(m & (stat.S_IWGRP | stat.S_IWOTH)) and not (stat.S_ISDIR(m) and m & stat.S_ISVTX)


def check_backend_integrity(root=None):
    """Return a list of problems (empty = ok): backend dir/app dir/*.py/__pycache__ must not be
    group- or world-writable and must be owned by root or the invoking user."""
    root = os.path.realpath(root or HERE)
    problems = []
    dirs = [root, os.path.dirname(root)]
    pyc = os.path.join(root, "__pycache__")
    if os.path.isdir(pyc):
        dirs.append(pyc)
    files = [os.path.join(root, n) for n in sorted(os.listdir(root)) if n.endswith(".py")]
    for p in dirs + files:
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
            if _unsafe_mode(q):
                problems.append("group/world-writable: " + q)
    return problems


FORWARD_ENV = ("PIXELTETHER_STATUS", "PIXELTETHER_CONF_DIR")

# Closed list of what may run elevated: script basename -> argv validator.
# ptctl.py validates its own closed COMMANDS table; cores.py may only act on a manifest entry id.
_EID = re.compile(r"[0-9a-f]{12}")


def _cores_argv_ok(argv):
    a = list(argv)
    if a == ["_probe"]:
        return True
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


def set_ip(iface, cidr):
    """Add cidr (inside the contract subnets) to iface. (rc, out); 'File exists' is success."""
    v_iface(iface)
    cidr = v_cidr(cidr)
    return _exec(["ip", "addr", "add", cidr, "dev", iface])


def del_ip(iface, cidr):
    v_iface(iface)
    cidr = v_cidr(cidr)
    return _exec(["ip", "addr", "del", cidr, "dev", iface])


def link_set(iface, up):
    v_iface(iface)
    return _exec(["ip", "link", "set", "dev", iface, "up" if up else "down"])


def routes():
    return _ok(["ip", "-4", "route", "show", "table", "all"], "msg.route_conflict", root=False)


def route_get(peer):
    return _ok(["ip", "-4", "route", "get", v_ipv4(peer)], "msg.route_conflict", root=False)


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
    return _exec(["nmcli", "dev", "set", iface, "managed", "yes" if managed else "no"])[0] == 0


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


# ---- USB gadget runtime plumbing
def usb_prepare_configfs(path):
    """modprobe libcomposite (runtime only) and mount configfs at the standard location."""
    if not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,100}", path):
        raise BrokerError("msg.bad_args", "configfs path")
    if path != "/sys/kernel/config" and not _test_mode():
        raise BrokerError("msg.bad_args", "configfs path")
    _exec(["modprobe", "libcomposite"], timeout=10)
    if not os.path.isdir(path) or not os.listdir(path):
        _exec(["mount", "-t", "configfs", "none", path], timeout=5)


# ---- wpa_supplicant control commands (the P2P part of the closed list)
WPA_ALLOWED = [re.compile(p) for p in (
    r"^(ATTACH|PING|STATUS|LIST_NETWORKS|ADD_NETWORK|SCAN|SCAN_RESULTS|RECONNECT|P2P_STOP_FIND|P2P_CANCEL)$",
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


# ---- journal restore / disconnect
def restore(journal=None, log=None):
    """Undo every journaled change. Returns (undone, errors)."""
    import net_common as nc
    return (journal or nc.Journal()).undo_all(log)


def disconnect(wait=15.0):
    """Stop linkd (SIGTERM, then SIGKILL) and restore the system. (undone, errors, hard_errors)."""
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
    undone, e2 = restore()
    return undone, errors + e2, e2


# ================================================================== the closed list
OPS = {
    "list_interfaces": list_interfaces, "query_capabilities": query_capabilities, "wifi_on": wifi_on,
    "scan": scan, "survey": survey, "link_info": link_info, "p2p_find": p2p_find,
    "p2p_group_remove": p2p_group_remove, "p2p_pair": p2p_pair, "set_ip": set_ip, "del_ip": del_ip,
    "link_set": link_set, "routes": routes, "route_get": route_get,
    "apply_optimizations": apply_optimizations, "restore_optimizations": restore_optimizations,
    "stats": None, "restore": restore, "disconnect": disconnect,
    "usb_prepare_configfs": usb_prepare_configfs, "iface_add_ap": iface_add_ap, "iface_del": iface_del,
    "start_hostapd": start_hostapd, "start_ap_supplicant": start_ap_supplicant,
    "netmgr_set_managed": netmgr_set_managed, "get_power_save": get_power_save,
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
