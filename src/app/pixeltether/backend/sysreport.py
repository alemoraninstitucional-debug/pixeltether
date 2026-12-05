"""PixelTether full system report ("Diagnostics"): everything that helps support another console, READ-ONLY
and anonymised (MAC -> OUI:xx:xx:xx, IPs / SSIDs / serials / host / user / secrets replaced).

`ptctl diag full` returns {"summary": <usb probe summary>, "wifi": <wifi summary>, "raw": <report>}.
Standalone: `python3 sysreport.py [--out FILE]` (used by "PixelTether Diagnostics.sh", which has a shell
fallback with the same sections in the same order: SECTIONS below).

Every external command runs with a 3 s timeout; missing tools / files only leave a "(none)" line. Never read:
wpa_supplicant.conf, connman / NetworkManager settings or connection files, ROMs, saves, BIOS.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

HEADER = "Anonymised: MAC/IP/SSID/serial/host removed. Safe to share."
SECTIONS = ("device", "memory/storage", "display", "input/controllers", "audio", "power", "wifi", "usb", "kernel",
            "software", "privileges", "pixeltether")
CMD_TIMEOUT = 3.0
STACKS = ("connmand", "NetworkManager", "iwd", "wpa_supplicant", "hostapd", "dnsmasq", "udhcpc", "dhcpcd")
DEFAULT_USERS = {"root", "ark", "odroid", "pi", "muos", "batocera", "knulli", "rocknix", "user", "nobody"}
OUR_NETS = ("127.", "169.254.", "192.168.77.", "192.168.78.", "0.0.0.0", "255.")


# ------------------------------------------------------------------ redaction
MAC_RE = re.compile(r"(?<![0-9A-Fa-f])(?<![0-9A-Fa-f][:-])([0-9A-Fa-f]{2})([:-])([0-9A-Fa-f]{2})\2([0-9A-Fa-f]{2})\2"
                    r"[0-9A-Fa-f]{2}\2[0-9A-Fa-f]{2}\2[0-9A-Fa-f]{2}(?![0-9A-Fa-f])(?![:-][0-9A-Fa-f])")
MAC_DOT_RE = re.compile(r"(?<![0-9A-Fa-f.])([0-9A-Fa-f]{4})\.([0-9A-Fa-f]{2})[0-9A-Fa-f]{2}\.[0-9A-Fa-f]{4}"
                        r"(?![0-9A-Fa-f])(?!\.[0-9A-Fa-f])")
# IPv4: exactly 4 octets (each <= 255, checked in _ip4), no letter / digit / '.' / '-' glued before or after
# ("2.27.0.20170315" and "1.2.3.4.5" are versions, not addresses); a sentence-ending '.' is allowed.
IP4_RE = re.compile(r"(?<![\w.-])((?:\d{1,3}\.){3}\d{1,3})(?![\w-])(?!\.\w)")
# IPv6: the WHOLE token (compressed, full, IPv4-mapped tail); a zone id (%wlan0) and a /prefix stay outside it.
IP6_RE = re.compile(r"(?<![\w:.<])((?:[0-9A-Fa-f]{0,4}:){2,7}(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9A-Fa-f]{0,4}))"
                    r"(?![\w:])(?!\.\w)")
ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[()*+][0-9A-Za-z]|[@-Z\\-_=>78])")
CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
# kernel / firmware-provided board lines: the host name there is the board's name, kept as it is. os-release
# lines are protected through their NAME / ID / VARIANT words (see _board_tokens), not as whole lines, because a
# PRETTY_NAME can carry a user-chosen name.
KEEP_HOST_LINE_RE = re.compile(r"^\s*(?:model|compatible|firmware: id=|  \.DEVICE =|Hardware|Model)\b")
CONF_EXT = r"(?!\.(?:conf|cfg|ini|json|sh|txt|log|xml|service|info|so)\b)"
DEFAULT_HOSTS = {"batocera", "knulli", "rocknix", "jelos", "unofficialos", "amberelec", "arkos", "darkos", "muos",
                 "mustardos", "lakka", "recalbox", "retropie", "odroid", "minui", "onion", "spruce", "crossmix",
                 "trimui", "garlicos", "emuelec", "351elec", "retroarch", "localhost"}
SSID_KEY = r"(?i)\b(b?ssid|essid|ap_ssid|wifi_ssid|network_name)([\"']?[ \t]*[=:][ \t]*|[ \t]+)"
SSID_Q_RE = re.compile(SSID_KEY + r"(\"[^\"\n]*\"|'[^'\n]*')")
SSID_U_RE = re.compile(r"(?mi)" + SSID_KEY[4:] + r"(?![\"'<])([^\n]*?[^\s,}])[ \t]*$")
BSS_RE = re.compile(r"(?m)^([ \t]*BSS[ \t]+)((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})")
SERIAL_RE = re.compile(r"(?im)\b(serial(?:[ _-]?(?:number|no))?|SerialNumber|iSerial[ \t]+\d+)([\"']?[ \t]*[=:][ \t]*|[ \t]+(?=\S+[ \t]*$))"
                       r"(\S[^\n]*?)[ \t]*$")
SECRET_RE = re.compile(
    r"(?i)(\b(?:psk|passphrase|password|passwd|pass|secret|session_key|key|wpa_passphrase|wpa_psk|sae_password|"
    r"wep_key\d|private_key_passwd|token|802-11-wireless-security\.psk)\b[\"']?\s*[=:]\s*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;\"']+)")
FLAG_RE = re.compile(r"(?i)(--(?:passphrase|pass|password|psk|key)[ =])(\S+)")
HEX64_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{64}(?![0-9A-Fa-f])")
HOME_RE = re.compile(r"(/home/|/Users/)([A-Za-z0-9._-]+)")


class Redactor:
    """Consistent numbering inside one report: the same IP is always <ip-1>, the same SSID <ssid-2>, ..."""

    def __init__(self, hosts=(), users=(), keep=()):
        """keep: board / compatible / model tokens: a host name equal to one of them is the board's name, kept."""
        self.maps = {"ip": {}, "ssid": {}}
        keep = {k.lower() for k in keep if k}
        self.hosts = sorted({h for h in hosts if h and len(h) >= 3 and h.lower() not in DEFAULT_HOSTS
                             and h.lower() not in keep}, key=len, reverse=True)
        self.users = sorted({u for u in users if u and u not in DEFAULT_USERS and len(u) >= 2}, key=len, reverse=True)

    def _tag(self, kind, value):
        m = self.maps[kind]
        if value not in m:
            m[value] = "<%s-%d>" % (kind, len(m) + 1)
        return m[value]

    @staticmethod
    def _ours4(ip):
        return ip.startswith(OUR_NETS)

    def _ip4(self, m):
        ip = m.group(1)
        try:
            if any(int(x) > 255 for x in ip.split(".")):
                return ip
        except ValueError:
            return ip
        return ip if self._ours4(ip) else self._tag("ip", ip)

    def _ip6(self, m):
        s = m.group(1)
        if not re.search(r"[0-9A-Fa-f]", s) or s in ("::", "::1"):
            return s
        if "::" not in s and s.count(":") != 7 and not (s.count(":") == 6 and "." in s):
            return s
        low = s.lower()
        if re.match(r"fe[89ab][0-9a-f]:", low):          # link-local: the kind stays, the interface id goes
            return "fe80::" + self._tag("ip", low)
        return self._tag("ip", low)                      # the whole address (prefix included); "/len" stays

    def text(self, s):
        s = "" if s is None else str(s)
        s = ANSI_RE.sub("", s)
        s = CTRL_RE.sub("", s.replace("\0", ""))
        s = FLAG_RE.sub(lambda m: m.group(1) + "<secret>", s)
        s = SECRET_RE.sub(lambda m: m.group(1) + "<secret>", s)
        s = HEX64_RE.sub("<secret>", s)
        s = SSID_Q_RE.sub(lambda m: m.group(1) + m.group(2) + self._tag("ssid", m.group(3)[1:-1]), s)
        s = SSID_U_RE.sub(lambda m: m.group(1) + m.group(2) + self._tag("ssid", m.group(3).strip()), s)
        s = BSS_RE.sub(lambda m: m.group(1) + self._tag("ssid", m.group(2).split("(")[0].lower()), s)
        s = SERIAL_RE.sub(lambda m: m.group(1) + m.group(2) + "<serial>", s)
        s = MAC_RE.sub(lambda m: "%s%s%s%s%s%sxx%sxx%sxx" % (m.group(1).lower(), m.group(2), m.group(3).lower(),
                                                          m.group(2), m.group(4).lower(), m.group(2), m.group(2),
                                                          m.group(2)), s)
        s = MAC_DOT_RE.sub(lambda m: "%s.%sxx.xxxx" % (m.group(1).lower(), m.group(2).lower()), s)
        s = IP6_RE.sub(self._ip6, s)
        s = IP4_RE.sub(self._ip4, s)
        if self.hosts:
            pats = [re.compile(r"(?<![\w-])%s(?![\w-])%s" % (re.escape(h), CONF_EXT)) for h in self.hosts]
            lines = s.split("\n")
            for i, ln in enumerate(lines):
                if KEEP_HOST_LINE_RE.match(ln):
                    continue
                for p in pats:
                    ln = p.sub("<host>", ln)
                lines[i] = ln
            s = "\n".join(lines)
        s = HOME_RE.sub(lambda m: m.group(1) + (m.group(2) if m.group(2) in DEFAULT_USERS else "<user>"), s)
        for u in self.users:
            s = re.sub(r"(?<![\w.-])%s(?![\w.-])" % re.escape(u), "<user>", s)
        return s


def redact(text, hosts=(), users=(), keep=()):
    return Redactor(hosts, users, keep).text(text)


# ------------------------------------------------------------------ helpers (read-only)
def _test():
    return os.environ.get("PT_ALLOW_TEST") == "1"


def _root(path):
    """Paths outside /sys and /proc: below PT_DIAG_ROOT in tests."""
    r = os.environ.get("PT_DIAG_ROOT") if _test() else None
    return (r.rstrip("/") + path) if r else path


def _sys(rel=""):
    try:
        import broker
        base = broker.sys_root()
    except Exception:
        base = "/sys"
    return base + rel


def _proc(rel=""):
    base = os.environ.get("PT_PROC_DIR") if _test() and os.environ.get("PT_PROC_DIR") else "/proc"
    return base + rel


# sysfs attributes whose READ handler acts (Allwinner BSP usb manager switches the USB role and can
# hang the console): never opened, by name, anywhere in the probe or the report.
try:
    from broker import ACTION_ON_READ
except Exception:                                   # standalone copy without the broker: same set
    ACTION_ON_READ = frozenset(("usb_host", "usb_device", "usb_null", "hw_scan_debug"))


def _rd(path, limit=4000):
    if os.path.basename(path) in ACTION_ON_READ:
        return ""
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace").replace("\0", " ").strip()
    except OSError:
        return ""


def _ls(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _which(name):
    if _test() and not os.environ.get("PT_DIAG_CMDS"):
        return None
    return shutil.which(name, path=os.environ.get("PATH", "") + ":/usr/sbin:/sbin:/usr/local/sbin:/usr/libexec")


def _run(argv, limit=200):
    """stdout+stderr lines of a command (3 s timeout), [] when missing / not allowed (tests)."""
    exe = _which(argv[0]) if not os.path.isabs(argv[0]) else (argv[0] if os.path.exists(argv[0]) else None)
    if _test() and not os.environ.get("PT_DIAG_CMDS"):
        return []
    if not exe:
        return []
    try:
        p = subprocess.run([exe] + list(argv[1:]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=CMD_TIMEOUT, env=dict(os.environ, LC_ALL="C", LANG="C", TERM="dumb"))
        out = ANSI_RE.sub("", p.stdout.decode("utf-8", "replace"))
        return [CTRL_RE.sub("", x) for x in out.splitlines()[:limit]]
    except subprocess.TimeoutExpired:
        return ["(%s: timed out after %ds)" % (argv[0], CMD_TIMEOUT)]
    except Exception as e:
        return ["(%s: %s)" % (argv[0], type(e).__name__)]


def _procs():
    """{comm: pid} of running processes (from /proc/*/comm; command lines are never read)."""
    out = {}
    for p in _ls(_proc()):
        if p.isdigit():
            c = _rd(_proc("/%s/comm" % p), 64)
            if c:
                out.setdefault(c, int(p))
    return out


def _rd_nul_list(path, limit=1000):
    try:
        with open(path, "rb") as f:
            raw = f.read(limit)
    except OSError:
        return []
    return [x.decode("utf-8", "replace").strip() for x in raw.split(b"\0") if x.strip()]


def _compatible():
    """The device-tree compatible list (NUL separated in the file)."""
    return _rd_nul_list(_proc("/device-tree/compatible")) or _rd_nul_list(_sys("/firmware/devicetree/base/compatible"))


def _board_tokens():
    """Words of the compatible list and the model ("anbernic,rg353v" -> anbernic, rg353v): never a host to hide."""
    words = set()
    model = _rd_nul_list(_proc("/device-tree/model")) or _rd_nul_list(_sys("/firmware/devicetree/base/model"))
    for ln in _rd(_root("/etc/os-release"), 4000).splitlines():
        k, _, v = ln.partition("=")
        if k.strip() in ("NAME", "ID", "ID_LIKE", "VARIANT_ID"):
            model.append(v.strip().strip('"'))
    for item in _compatible() + model:
        words.add(item)
        words.update(w for w in re.split(r"[,\s/]+", item) if w)
    return words


def _kv_file(path, keys_only=True, limit=40):
    """key names of a key=value file (values dropped)."""
    out = []
    for ln in _rd(path, 20000).splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            out.append(ln.split("=", 1)[0].strip())
    return out[:limit]


# ------------------------------------------------------------------ sections
def sec_device():
    L = []
    L.append("model: " + (_rd(_proc("/device-tree/model"), 200) or _rd(_sys("/firmware/devicetree/base/model"), 200) or "-"))
    L.append("compatible: " + (", ".join(_compatible()) or "-"))
    L.append("devicetree base: " + ("present" if os.path.isdir(_sys("/firmware/devicetree/base")) else "absent"))
    for ln in _rd(_proc("/cpuinfo"), 60000).splitlines():
        k = ln.split(":", 1)[0].strip()
        if k in ("Hardware", "CPU implementer", "CPU part", "model name", "Revision", "Serial", "Model"):
            if ln not in L:
                L.append(ln.strip())
    L.append("nproc: %s" % (os.cpu_count() or "-"))
    try:
        u = os.uname()
        L.append("uname: %s %s %s %s %s" % (u.sysname, u.nodename, u.release, u.version, u.machine))
    except Exception:
        pass
    L.append("version: " + (_rd(_proc("/version"), 400) or "-"))
    L += ["os-release: " + x for x in _rd(_root("/etc/os-release"), 2000).splitlines()[:6]]
    try:
        import firmware
        fw = firmware.detect(os.environ.get("PT_DIAG_ROOT", "/") if _test() else "/")
        L.append("firmware: id=%s version=%s cores_dir=%s" % (fw.get("id"), fw.get("version"), fw.get("cores_dir")))
        L += ["  evidence: %s" % e for e in (fw.get("evidence") or [])[:6]]
    except Exception as e:
        L.append("firmware: error %s" % type(e).__name__)
    L.append("hostname: " + ("<host>" if _rd(_root("/etc/hostname"), 100) else "-"))
    boot = [os.path.basename(p) for p in glob.glob(_root("/boot/*.ini")) + glob.glob(_root("/boot/*.txt"))]
    L.append("/boot names: " + (", ".join(sorted(boot)) or "-"))
    mu = _root("/opt/muos/config")
    if os.path.isdir(mu):
        L.append("muOS config device files: " + (", ".join(_ls(os.path.join(mu, "device")) or _ls(mu))[:400] or "-"))
        for f in ("device.txt", "device/board/name", "device/board/home"):
            v = _rd(os.path.join(mu, f), 80)
            if v and "home" not in f:
                L.append("  %s = %s" % (f, v.splitlines()[0]))
    for conf in ("/userdata/system/batocera.conf", "/userdata/system/knulli.conf"):
        p = _root(conf)
        if os.path.isfile(p):
            keys = [k for k in _kv_file(p, limit=400) if re.search(r"model|board|device|system\.", k, re.I)]
            L.append("%s keys: %s" % (conf, ", ".join(keys[:30]) or "-"))
    ark = [m for m in ("/home/ark/.config/.DEVICE", "/home/ark/.config/.VERSION", "/home/ark/.config/.OS",
                       "/usr/share/plymouth/themes/text.plymouth", "/opt/system/Advanced") if os.path.exists(_root(m))]
    L.append("ArkOS/dArkOS markers: " + (", ".join(ark) or "-"))
    v = _rd(_root("/home/ark/.config/.DEVICE"), 80)
    if v:
        L.append("  .DEVICE = " + v.splitlines()[0])
    for f in ("/storage/.config/system", "/storage/.config/device", "/etc/hostname_default"):
        if os.path.exists(_root(f)):
            L.append("ROCKNIX-like id file present: %s" % f)
    sid = _rd(_root("/storage/.config/system/configs/system.cfg"), 20000)
    if sid:
        L.append("  system.cfg keys: " + ", ".join(k for k in _kv_file(_root("/storage/.config/system/configs/system.cfg"))
                                                 if re.search(r"device|model|board", k, re.I))[:200])
    return L


def sec_memory():
    L = _rd(_proc("/meminfo"), 4000).splitlines()[:6]
    df = _run(["df", "-h"])
    L += df[:30] if df else ["df: (none)"]
    mounts = []
    for ln in _rd(_proc("/mounts"), 60000).splitlines():
        p = ln.split()
        if len(p) >= 4 and p[2] not in ("proc", "sysfs", "devpts", "cgroup", "cgroup2", "debugfs", "tracefs",
                                        "securityfs", "pstore", "bpf", "mqueue", "hugetlbfs", "fusectl"):
            ro = "ro" if "ro" in p[3].split(",") else "rw"
            mounts.append("mount %s %s %s %s" % (p[0], p[1], p[2], ro))
    return L + (mounts[:60] or ["mounts: (none)"])


def sec_display():
    L = []
    fb = _sys("/class/graphics/fb0")
    if os.path.isdir(fb):
        L.append("fb0: virtual_size=%s bits_per_pixel=%s rotate=%s name=%s" % (
            _rd(fb + "/virtual_size", 40), _rd(fb + "/bits_per_pixel", 10), _rd(fb + "/rotate", 10) or "-",
            _rd(fb + "/name", 40) or "-"))
    L += _run(["fbset", "-s"])[:12]
    for c in _ls(_sys("/class/drm")):
        d = _sys("/class/drm/" + c)
        if os.path.exists(d + "/status"):
            modes = _rd(d + "/modes", 2000).split()
            L.append("drm %s: status=%s enabled=%s modes=%s" % (c, _rd(d + "/status", 20), _rd(d + "/enabled", 20),
                                                               ", ".join(modes[:8]) or "-"))
    for k in ("SDL_VIDEODRIVER", "SDL_VIDEO_EGL_DRIVER", "SDL_RENDER_DRIVER", "DISPLAY", "WAYLAND_DISPLAY",
              "SDL_ROTATION", "PT_ROTATE"):
        if os.environ.get(k):
            L.append("env %s=%s" % (k, os.environ[k]))
    for p in ("/sys/class/backlight",):
        L.append("backlight: " + (", ".join(_ls(_sys("/class/backlight"))) or "-"))
    return L


def sec_input():
    L = []
    for blk in _rd(_proc("/bus/input/devices"), 60000).split("\n\n"):
        name = re.search(r'N: Name="([^"]*)"', blk)
        ids = re.search(r"I: Bus=(\w+) Vendor=(\w+) Product=(\w+) Version=(\w+)", blk)
        hs = re.search(r"H: Handlers=(.*)", blk)
        if name:
            L.append("input %s bus=%s vid=%s pid=%s ver=%s handlers=%s" % (
                name.group(1), *(ids.groups() if ids else ("-",) * 4), hs.group(1).strip() if hs else "-"))
    L.append("by-id: " + (", ".join(_ls(_root("/dev/input/by-id"))) or "-"))
    gc = os.environ.get("SDL_GAMECONTROLLERCONFIG", "")
    L.append("SDL_GAMECONTROLLERCONFIG: %s" % ("set (%d lines)" % len(gc.splitlines()) if gc else "unset"))
    for ln in gc.splitlines()[:3]:
        L.append("  guid %s name %s" % (ln.split(",")[0][:32], (ln.split(",") + ["", ""])[1][:40]))
    gcf = os.environ.get("SDL_GAMECONTROLLERCONFIG_FILE")
    if gcf:
        L.append("SDL_GAMECONTROLLERCONFIG_FILE=%s" % gcf)
    seen = _app_log_lines(r"(?i)controller|joystick|guid|gamepad", 6)
    L += ["app log: " + x for x in seen]
    names = []
    for d in ("/usr/share/retroarch/autoconfig", "/opt/muos/share/retroarch/autoconfig",
              "/home/ark/.config/retroarch/autoconfig", "/storage/.config/retroarch/autoconfig",
              "/usr/share/libretro/autoconfig", "/userdata/system/configs/retroarch/inputs"):
        for sub, _dirs, files in os.walk(_root(d)):
            names += [os.path.join(sub, f).replace(_root(d), d) for f in files if f.endswith(".cfg")]
            if len(names) > 200:
                break
    L.append("retroarch autoconfig: %d files" % len(names))
    L += ["  " + n for n in sorted(names)[:40]]
    return L


def sec_audio():
    L = _run(["aplay", "-l"])[:20]
    return L + (["/proc/asound/cards:"] + _rd(_proc("/asound/cards"), 3000).splitlines()[:20])


def sec_power():
    L = []
    base = _sys("/class/power_supply")
    for n in _ls(base):
        d = os.path.join(base, n)
        L.append("supply %s type=%s online=%s status=%s capacity=%s" % (
            n, _rd(d + "/type", 20) or "-", _rd(d + "/online", 4) or "-", _rd(d + "/status", 20) or "-",
            _rd(d + "/capacity", 6) or "-"))
    rb = _sys("/class/regulator")
    for n in _ls(rb):
        nm = _rd(os.path.join(rb, n, "name"), 60)
        if nm:
            L.append("regulator %s state=%s" % (nm, _rd(os.path.join(rb, n, "state"), 20) or "-"))
    return L


IW_KEEP = ("Wiphy", "Band ", "Supported interface modes", "software interface modes", "valid interface combinations",
           "Frequencies", "interface combinations are not supported", "Device supports AP-side u-APSD")


def filter_iw_list(lines):
    """`iw list` reduced to: interface modes, software modes, valid combinations, bands + channels."""
    out, keep = [], False
    for ln in lines:
        s = ln.strip()
        if s.startswith(IW_KEEP):
            out.append(ln.rstrip())
            keep = s.startswith(("Supported interface modes", "software interface modes", "Frequencies",
                                 "valid interface combinations"))
        elif keep and (s.startswith(("* ", "#{", "<=")) or "total <=" in s):
            out.append(ln.rstrip())
        else:
            keep = False
    return out


def iw_modes(lines):
    """{"modes": [...], "ap": bool|None, "p2p_go": bool|None, "p2p_client": bool|None} from `iw list`."""
    modes, cur = [], False
    for ln in lines:
        s = ln.strip()
        if s.startswith("Supported interface modes"):
            cur = True
            continue
        if cur and s.startswith("* "):
            modes.append(s[2:].strip())
        elif cur:
            cur = False
    if not lines:
        return {"modes": [], "ap": None, "p2p_go": None, "p2p_client": None}
    return {"modes": modes, "ap": "AP" in modes, "p2p_go": "P2P-GO" in modes, "p2p_client": "P2P-client" in modes}


def wifi_ifaces():
    out = []
    base = _sys("/class/net")
    for n in _ls(base):
        d = os.path.join(base, n)
        if not (os.path.isdir(d + "/wireless") or os.path.exists(d + "/phy80211")):
            continue
        dev = d + "/device"
        drv = os.path.basename(os.path.realpath(dev + "/driver")) if os.path.exists(dev + "/driver") else "-"
        ids = "%s:%s" % (_rd(dev + "/vendor", 10) or _rd(dev + "/idVendor", 10) or "-",
                         _rd(dev + "/device", 10) or _rd(dev + "/idProduct", 10) or "-")
        out.append({"iface": n, "driver": drv, "modalias": _rd(dev + "/modalias", 120) or "-", "ids": ids,
                    "phy": os.path.basename(os.path.realpath(d + "/phy80211")) if os.path.exists(d + "/phy80211") else "-"})
    return out


def stacks():
    procs = _procs()
    out = []
    for s in STACKS:
        exe = _which(s) or next((p for p in ("/usr/libexec/iwd", "/usr/lib/iwd/iwd") if s == "iwd" and os.path.exists(p)), None)
        ver = "-"
        if exe:
            flag = {"wpa_supplicant": "-v", "hostapd": "-v", "dhcpcd": "--version", "dnsmasq": "--version",
                    "connmand": "--version", "NetworkManager": "--version", "iwd": "--version"}.get(s)
            if flag:
                v = [x for x in _run([exe, flag], 5) if x.strip()]
                ver = v[0][:80] if v else "-"
        out.append({"name": s, "path": exe or "-", "running": s in procs, "version": ver})
    return out


def wifi_summary(iwl=None, st=None):
    iwl = _run(["iw", "list"], 4000) if iwl is None else iwl
    st = stacks() if st is None else st
    m = iw_modes(iwl)
    in_use = [s["name"] for s in st if s["running"]]
    mgr = next((n for n in ("connmand", "NetworkManager", "iwd") if n in in_use), None)
    stack = mgr or ("wpa_supplicant" if "wpa_supplicant" in in_use else None)
    return {"ap": m["ap"], "p2p": (m["p2p_go"] and m["p2p_client"]) if m["p2p_go"] is not None else None,
            "p2p_go": m["p2p_go"], "p2p_client": m["p2p_client"], "stack": stack, "running": in_use,
            "ifaces": [w["iface"] for w in wifi_ifaces()], "wpa_ctrl": wpa_ctrl(in_use),
            "ap_concurrency": _iw_concurrency(iwl), "reg_country": _reg_country()}


def wpa_ctrl(in_use):
    """"socket" (a wpa_supplicant ctrl_interface socket exists), "dbus-only" (it runs without one: ConnMan /
    NetworkManager talk to it over D-Bus; we use their tools then), None (not running)."""
    if "wpa_supplicant" not in in_use:
        return None
    try:
        import net_common
        socks = [d for d in net_common.wpa_dirs() if os.path.isdir(d) and _ls(d)]
    except Exception:
        socks = [d for d in ("/var/run/wpa_supplicant", "/run/wpa_supplicant") if os.path.isdir(d) and _ls(d)]
    return "socket" if socks else "dbus-only"


def _iw_concurrency(iwl):
    try:
        import broker
        return broker.iw_ap_concurrency("\n".join(iwl) if isinstance(iwl, list) else (iwl or ""))
    except Exception:
        return None


def _reg_country():
    try:
        import broker
        return broker.reg_country("\n".join(_run(["iw", "reg", "get"], 60)))
    except Exception:
        return None


def sec_wifi(state):
    L = []
    for w in wifi_ifaces():
        L.append("iface %s driver=%s ids=%s modalias=%s phy=%s" % (w["iface"], w["driver"], w["ids"], w["modalias"], w["phy"]))
    iwl = _run(["iw", "list"], 4000)
    L.append("-- iw list (filtered)")
    L += filter_iw_list(iwl) or ["(iw missing or no wiphy)"]
    L.append("-- iw dev")
    L += [x for x in _run(["iw", "dev"], 60) if not re.match(r"\s*(txpower|ssid)\b", x)] or ["(none)"]
    L.append("-- iw reg get")
    L += _run(["iw", "reg", "get"], 30) or ["(none)"]
    L.append("-- rfkill")
    for r in _ls(_sys("/class/rfkill")):
        d = _sys("/class/rfkill/" + r)
        L.append("%s name=%s type=%s soft=%s hard=%s" % (r, _rd(d + "/name", 40), _rd(d + "/type", 20),
                                                        _rd(d + "/soft", 4), _rd(d + "/hard", 4)))
    drivers = {w["driver"] for w in wifi_ifaces() if w["driver"] != "-"}
    pat = re.compile(r"(?i)firmware|wlan|cfg80211|" + "|".join(re.escape(d) for d in drivers) if drivers else r"(?i)firmware|wlan|cfg80211")
    dm = [x for x in _dmesg() if pat.search(x)][-30:]
    L.append("-- dmesg (wifi / firmware, last 30)")
    L += dm or ["(none)"]
    st = stacks()
    L.append("-- network stacks")
    for s in st:
        L.append("%s path=%s running=%s version=%s" % (s["name"], s["path"], s["running"], s["version"]))
    try:
        import net_common
        L.append("wpa_supplicant ctrl dirs: " + ", ".join("%s [%s]" % (d, ", ".join(_ls(d))) for d in net_common.wpa_dirs()
                                                            if os.path.isdir(d)))
    except Exception:
        L.append("wpa_supplicant ctrl dirs: -")
    ws = wifi_summary(iwl, st)
    state["wifi"] = ws
    L.append("verdict: AP=%s P2P-GO=%s P2P-client=%s stack=%s wpa_ctrl=%s AP+STA=%s country=%s"
             % (ws["ap"], ws["p2p_go"], ws["p2p_client"], ws["stack"], ws["wpa_ctrl"], ws["ap_concurrency"],
                ws["reg_country"]))
    return L


def _dmesg():
    if _test():
        f = os.environ.get("PT_DMESG_FILE")
        return _rd(f, 200000).splitlines() if f else []
    return _run(["dmesg"], 20000)


def _usb_devices():
    out = []
    base = _sys("/bus/usb/devices")
    for n in _ls(base):
        d = os.path.join(base, n)
        v, p = _rd(d + "/idVendor", 8), _rd(d + "/idProduct", 8)
        if not (v and p):
            continue
        drv = sorted({os.path.basename(os.path.realpath(os.path.join(d, i, "driver")))
                      for i in _ls(d) if i.startswith(n + ":") and os.path.exists(os.path.join(d, i, "driver"))})
        out.append("%s %s:%s class=%s product=%s drivers=%s" % (n, v, p, _rd(d + "/bDeviceClass", 4) or "-",
                                                               _rd(d + "/product", 60) or "-", ",".join(drv) or "-"))
    return out


def sec_usb(state):
    import usbprobe
    d = usbprobe.probe()
    s = usbprobe.summary(d)
    state["usb"] = s
    return usbprobe.report_text(d, s).splitlines() + ["== lsusb-like =="] + (_usb_devices() or ["(none)"])


KCONF_RE = re.compile(r"^(# )?CONFIG_(?:(?:NET|WIRELESS|CFG80211|CFG80211_WEXT|NL80211_TESTMODE|MAC80211|TUN|BRIDGE|"
                      r"VETH|PACKET|UNIX|NETFILTER|NF_TABLES|USB_USBNET|USB_GADGET|USB_LIBCOMPOSITE|USB_ROLE_SWITCH|"
                      r"USB_OTG|USB_ETH|USB_ETH_RNDIS|USB_ETH_EEM)(?=[= ])|(?:USB_NET_|USB_CONFIGFS|USB_F_|"
                      r"USB_FUNCTIONFS|USB_DWC2|USB_DWC3|USB_MUSB|USB_SUNXI|USB_OTG_)\w*)")
KCONF_DROP_RE = re.compile(r"CONFIG_(?:NET_VENDOR_|NETFILTER_XT_|IP_NF_|IP6_NF_)|DEBUG")


def sec_kernel():
    L = []
    try:
        import usbprobe
        cfg = usbprobe.kernel_config()
    except Exception:
        cfg = None
    if cfg is None:
        try:
            import gzip
            with gzip.open(_proc("/config.gz"), "rt") as f:
                cfg = f.read().splitlines()
        except Exception:
            cfg = None
    if isinstance(cfg, list):
        L += [x for x in cfg if KCONF_RE.match(x) and not KCONF_DROP_RE.search(x)][:400]
    else:
        L.append("/proc/config.gz not readable")
    mods = sorted(ln.split()[0] for ln in _rd(_proc("/modules"), 200000).splitlines() if ln.split())
    L.append("modules loaded (%d): %s" % (len(mods), " ".join(mods) or "-"))
    return L


def _sha12(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:12]
    except OSError:
        return "-"


def sec_software():
    L = ["python: %s" % sys.version.split()[0]]
    for m in ("ctypes", "ssl", "sqlite3", "zlib", "json"):
        try:
            __import__(m)
            L.append("python module %s: ok" % m)
        except Exception as e:
            L.append("python module %s: missing (%s)" % (m, type(e).__name__))
    sdl = None
    try:
        import ctypes.util
        sdl = ctypes.util.find_library("SDL2") if not _test() else None
    except Exception:
        pass
    libs = []
    for d in ("/usr/lib", "/usr/lib64", "/usr/lib/aarch64-linux-gnu", "/usr/lib/arm-linux-gnueabihf", "/lib"):
        libs += [os.path.basename(p) for p in glob.glob(_root(d) + "/libSDL2-2.0.so*")]
    L.append("SDL2: %s %s" % (sdl or "-", ", ".join(sorted(set(libs))) or ""))
    pm = [p for p in ("/roms/ports/PortMaster", "/mnt/mmc/MUOS/PortMaster", "/storage/roms/ports/PortMaster",
                      "/userdata/roms/ports/PortMaster", "/opt/system/Tools/PortMaster", "/roms2/ports/PortMaster")
          if os.path.isdir(_root(p))]
    for p in pm:
        L.append("PortMaster: %s version=%s" % (p, _rd(_root(p) + "/version", 40) or "-"))
    if not pm:
        L.append("PortMaster: not found")
    ra = None
    try:
        import retroarch
        for p in retroarch.KNOWN_PATHS:
            if os.path.isfile(_root(p)):
                ra = p
                break
    except Exception:
        pass
    ra = ra or _which("retroarch")
    L.append("retroarch: %s" % (ra or "-"))
    if ra:
        L += ["  " + x for x in _run([_root(ra), "--version"], 4)[:3]]
    L += sec_cores()
    try:
        import ptctl
        info, _code = ptctl.cmd_cores(["info"])
        L.append("pixeltether cores info: " + json.dumps(info, sort_keys=True, default=str)[:3000])
    except Exception as e:
        L.append("pixeltether cores info: error %s" % type(e).__name__)
    return L


# ------------------------------------------------------------------ cores: ours or not, which build
# Strings only our core builds contain (gpsp: the core option label and the status export; gambatte: its log text).
CORE_MARKERS = (b"Start Link Connection", b"retro_pixeltether_status", b"PixelTether")
# sha256[:12] of the cores shipped with the current release (v0.8); the app's own bundled cores are added at run time
RELEASE_CORES = {"252bc182ae53": "gpsp aarch64", "978c2adf7286": "gambatte aarch64",
                 "b20345e536f4": "gpsp armhf", "0eccd2c1e2a1": "gambatte armhf"}
CORE_NAME_RE = re.compile(r"(gpsp|gambatte)\w*_libretro\.so$")
CORE_DIRS = ("/usr/lib/libretro", "/opt/muos/share/core", "/home/ark/.config/retroarch/cores", "/tmp/cores",
             "/opt/retroarch/cores", "/root/.config/retroarch/cores", "/usr/share/libretro/cores",
             "/storage/.config/retroarch/cores", "/userdata/system/cores", "/userdata/system/pixeltether/cores")
RA_CFGS = ("/home/ark/.config/retroarch/retroarch.cfg", "/root/.config/retroarch/retroarch.cfg",
           "/storage/.config/retroarch/retroarch.cfg", "/userdata/system/configs/retroarch/retroarchcustom.cfg",
           "/opt/muos/share/info/config/retroarch.cfg", "/run/muos/storage/info/config/retroarch.cfg")
OVL_RUN = "/run/pixeltether-ovl"
OVL_HOOK_MARK = "# >>> PixelTether cores overlay >>>"


def core_marker(path):
    """True / False: the file contains one of our marker strings; None: unreadable."""
    try:
        with open(path, "rb") as f:
            data = f.read(32 << 20)
    except OSError:
        return None
    return any(m in data for m in CORE_MARKERS)


def _current_shas():
    app = os.path.dirname(HERE)
    return set(RELEASE_CORES) | {_sha12(p) for p in glob.glob(os.path.join(app, "cores", "*", "*", "*.so"))}


def core_verdict(path, current=None):
    """(sha12, "pixeltether=yes" | "pixeltether=yes (older build)" | "pixeltether=no" | "pixeltether=unreadable").
    No build id is embedded in the cores: "older build" = our marker but not a hash of the current release."""
    current = _current_shas() if current is None else current
    sha, mk = _sha12(path), core_marker(path)
    if mk is None:
        return sha, "pixeltether=unreadable"
    if not mk:
        return sha, "pixeltether=no"
    return sha, "pixeltether=yes" if sha in current else "pixeltether=yes (older build)"


def _ra_core_dirs():
    """libretro_directory of every RetroArch config found ("~" = that config's home; ":" = RetroArch's dir)."""
    out = []
    cfgs = list(RA_CFGS)
    home = os.environ.get("HOME")
    if home:
        cfgs.append(os.path.join(home, ".config/retroarch/retroarch.cfg"))
    try:
        import firmware
        fw = firmware.detect(os.environ.get("PT_DIAG_ROOT", "/") if _test() else "/")
        cfgs += list(fw.get("retroarch_cfg") or [])
        if fw.get("cores_dir"):
            out.append((fw["cores_dir"], "firmware cores_dir"))
    except Exception:
        pass
    for c in dict.fromkeys(cfgs):
        for ln in _rd(_root(c), 400000).splitlines():
            m = re.match(r'\s*libretro_directory\s*=\s*"?([^"]*)"?\s*$', ln)
            if not m or not m[1] or m[1] == "default" or m[1].startswith(":"):
                continue
            d = m[1]
            if d.startswith("~"):
                h = c.split("/.config/")[0] if "/.config/" in c else (home or "")
                d = h + d[1:]
            out.append((d, "libretro_directory in " + c))
    return out


def _mounts_now():
    try:
        import cores
        return cores.parse_mountinfo(_rd(_proc("/self/mountinfo"), 400000))
    except Exception:
        return []


def overlay_state():
    """Our Knulli/Batocera cores overlay: {"ours": [...], "foreign": [...], "tmpfs": bool, "hook": bool} or None."""
    try:
        import cores
        st = cores._ovl_state(os.environ.get("PT_DIAG_ROOT", "/") if _test() else "/", _mounts_now())
    except Exception:
        st = {"ours": [], "foreign": [], "tmpfs": False}
    if not (st["ours"] or st["tmpfs"] or os.path.isdir(_root(OVL_RUN))):
        return None
    st["hook"] = OVL_HOOK_MARK in _rd(_root("/userdata/system/custom.sh"), 400000)
    return st


def sec_cores():
    L = []
    ovl = overlay_state()
    if ovl:
        L.append("cores overlay: OURS (tmpfs %s, mounted on %s): NOT persistent, gone after a reboot; boot hook in "
                 "/userdata/system/custom.sh: %s" % (OVL_RUN, ", ".join({"lib": "/usr/lib/libretro",
                 "info": "/usr/share/libretro/info"}[n] for n in ovl["ours"]) or "nothing (tmpfs only)",
                                                     "yes" if ovl["hook"] else "no"))
        if ovl["foreign"]:
            L.append("  another overlay is mounted on: %s" % ", ".join(ovl["foreign"]))
    dirs = [(d, "known path") for d in CORE_DIRS] + _ra_core_dirs()
    home = os.environ.get("HOME")
    if home:
        dirs.append((os.path.join(home, ".config/retroarch/cores"), "$HOME"))
    current = _current_shas()
    seen = set()
    for d, why in dirs:
        real = os.path.realpath(_root(d))
        if real in seen or not os.path.isdir(real):
            continue
        seen.add(real)
        found = [f for f in _ls(real) if CORE_NAME_RE.match(f)]
        tag = " [our tmpfs overlay, non-persistent]" if d == "/usr/lib/libretro" and ovl and "lib" in ovl["ours"] else ""
        L.append("cores dir %s (%s)%s: %d gpsp/gambatte" % (d, why, tag, len(found)))
        for f in found:
            p = os.path.join(real, f)
            sha, v = core_verdict(p, current)
            L.append("  %s size=%d sha256=%s %s" % (f, os.path.getsize(p), sha, v))
    conf = os.environ.get("PIXELTETHER_CONF_DIR") or os.path.join(os.path.dirname(HERE), "conf")
    for bdir, pat in ((os.path.join(conf, "backups"), "*.bak"),
                      (os.path.join(os.path.dirname(conf), "core-backups"), "*.so")):
        files = sorted(glob.glob(os.path.join(bdir, pat)))
        if files:
            L.append("installer core backups %s: %d" % (bdir, len(files)))
        for p in files[:20]:
            sha, v = core_verdict(p, current)
            L.append("  %s size=%d sha256=%s %s" % (os.path.basename(p), os.path.getsize(p), sha, v))
    return L


def sec_privileges():
    L = ["euid: %d" % os.geteuid()]
    try:
        import broker
        L.append("sudo -n (PT_ESUDO or sudo): %s" % broker.sudo_available())
    except Exception as e:
        L.append("sudo: error %s" % type(e).__name__)
    es = os.environ.get("PT_ESUDO")
    L.append("PT_ESUDO: %s" % ((es.split()[0] + " " + " ".join(f for f in es.split()[1:] if f.startswith("-")))
                               if es else "unset"))
    app = os.path.dirname(HERE)
    for d in (app, os.path.join(app, "conf"), os.environ.get("PT_STATE_DIR") or "/tmp/pixeltether"):
        L.append("writable %s: %s" % (d, os.access(d, os.W_OK) if os.path.exists(d) else "missing"))
    return L


def _app_log_lines(pattern=None, n=50):
    out = []
    try:
        import ptlog
        paths = [ptlog.log_path()]
    except Exception:
        paths = []
    d = os.environ.get("PIXELTETHER_LOG_DIR")
    app = os.path.dirname(HERE)
    for cand in ([d] if d else []) + [app, "/tmp/pixeltether"]:
        paths.append(os.path.join(cand, "pixeltether.log"))
    for p in paths:
        lines = _rd(p, 400000).splitlines()
        if pattern:
            lines = [x for x in lines if re.search(pattern, x)]
        out += lines[-n:]
    return out[-n:] if pattern else out


def sec_pixeltether():
    L = []
    try:
        import contract
        L.append("app version: %s" % contract.APP_VERSION)
    except Exception:
        L.append("app version: -")
    conf = os.environ.get("PIXELTETHER_CONF_DIR") or os.path.join(os.path.dirname(HERE), "conf")
    try:
        with open(os.path.join(conf, "settings.json")) as f:
            st = json.load(f)
        st = {k: v for k, v in st.items() if not re.search(r"key|pass|secret|token|psk", k, re.I)}
        L.append("settings: " + json.dumps(st, sort_keys=True)[:1500])
    except Exception:
        L.append("settings: -")
    logs = []
    try:
        import ptlog
        logs.append(ptlog.log_path())
    except Exception:
        pass
    app = os.path.dirname(HERE)
    for cand in [os.environ.get("PIXELTETHER_LOG_DIR"), app, os.path.join(app, "logs"), "/tmp/pixeltether"]:
        if cand:
            logs += [os.path.join(cand, n) for n in ("backend.log", "pixeltether.log", "log.txt")]
    done = set()
    for p in logs:
        real = os.path.realpath(p)
        if real in done or not os.path.isfile(real):
            continue
        done.add(real)
        L.append("-- %s (last 50)" % p)
        L += _rd(real, 400000).splitlines()[-50:] or ["(empty)"]
    if not done:
        L.append("-- logs: none found")
    L += sec_link_ipc()
    try:
        import net_common
        caps = net_common.detect_caps()
        L.append("caps: " + json.dumps(caps, sort_keys=True, default=str))
    except Exception as e:
        L.append("caps: error %s" % type(e).__name__)
    return L


HEX_SECRET_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")


def _owner_mode(path):
    try:
        st = os.lstat(path)
    except OSError:
        return "absent"
    import stat as _st
    kind = "socket" if _st.S_ISSOCK(st.st_mode) else "dir" if _st.S_ISDIR(st.st_mode) else \
        "symlink" if _st.S_ISLNK(st.st_mode) else "file"
    return "%s uid %d gid %d mode %04o" % (kind, st.st_uid, st.st_gid, st.st_mode & 0o7777)


def sec_link_ipc():
    """How the cores reach the link (owners / modes of the state files, link.sock answer without the
    session, player uid) and the always-on core logs core-gpsp.log / core-gambatte.log. Never a key:
    session.json is only stat()ed and long hex strings are masked."""
    L = []
    try:
        import net_common as nc
        dirs = [os.path.dirname(nc.status_path())]
        p = nc.player_ids()
        L.append("player uid: %s; our euid %d" % ("%d (from %s)" % (p[0], p[2]) if p else "none (root / ourselves)",
                                                  os.geteuid()))
    except Exception as e:
        dirs = []
        L.append("player uid: error %s" % type(e).__name__)
    for d in ["/tmp/pixeltether", "/run/pixeltether"]:
        if d not in dirs:
            dirs.append(d)
    for d in dirs:
        if not os.path.isdir(d):
            continue
        L.append("-- link files in %s: %s" % (d, _owner_mode(d)))
        for n in ("status.json", "session.json", "link.sock", "linkd.pid"):
            L.append("   %s: %s" % (n, _owner_mode(os.path.join(d, n))))
        try:
            import linksock
            r = linksock.query(os.path.join(d, "link.sock"), timeout=1.0)
        except Exception:
            r = None
        if r is None:
            L.append("   link.sock answer: none (no linkd listening)")
        else:
            safe = {k: v for k, v in r.items() if not k.startswith("session")}
            safe["session"] = "present" if r.get("session_key") else "absent"
            L.append("   link.sock answer: " + json.dumps(safe, sort_keys=True)[:600])
        for n in ("core-gpsp.log", "core-gambatte.log"):
            for suffix in ("", ".1"):
                path = os.path.join(d, n + suffix)
                if not os.path.isfile(path):
                    continue
                lines = _rd(path, 70000).splitlines()
                L.append("-- %s (last %d of %d)" % (path, min(60, len(lines)), len(lines)))
                L += [HEX_SECRET_RE.sub("<hex>", x) for x in lines[-60:]] or ["(empty)"]
                break
        path = os.path.join(d, "linkd.log")
        if os.path.isfile(path):
            lines = _rd(path, 70000).splitlines()
            L.append("-- %s (last 40)" % path)
            L += [HEX_SECRET_RE.sub("<hex>", x) for x in lines[-40:]]
    return L


def _identity():
    hosts, users = set(), set()
    for p in (_root("/etc/hostname"),):
        h = _rd(p, 100).strip()
        if h:
            hosts.add(h)
    try:
        hosts.add(os.uname().nodename)
    except Exception:
        pass
    try:
        import net_name
        hosts.add(net_name.device_name())
    except Exception:
        pass
    for k in ("USER", "LOGNAME", "SUDO_USER"):
        if os.environ.get(k):
            users.add(os.environ[k])
    try:
        import pwd
        users.add(pwd.getpwuid(os.geteuid()).pw_name)
    except Exception:
        pass
    return hosts, users


def build():
    """(raw report text, {"usb": summary, "wifi": summary})."""
    state = {}
    t0 = time.monotonic()
    parts = []
    funcs = {"device": sec_device, "memory/storage": sec_memory, "display": sec_display,
             "input/controllers": sec_input, "audio": sec_audio, "power": sec_power,
             "wifi": lambda: sec_wifi(state), "usb": lambda: sec_usb(state), "kernel": sec_kernel,
             "software": sec_software, "privileges": sec_privileges, "pixeltether": sec_pixeltether}
    for name in SECTIONS:
        try:
            lines = funcs[name]() or ["(none)"]
        except Exception as e:
            lines = ["(section failed: %s %s)" % (type(e).__name__, str(e)[:120])]
        parts.append("##### %s" % name)
        parts += [str(x) for x in lines]
        parts.append("")
    hosts, users = _identity()
    body = Redactor(hosts, users, _board_tokens()).text("\n".join(parts))
    head = [HEADER, "PixelTether diagnostics %s  (%.1f s)" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                                             time.monotonic() - t0), ""]
    return "\n".join(head) + "\n" + body, state


def full():
    raw, state = build()
    return {"summary": state.get("usb") or {}, "wifi": state.get("wifi") or {}, "raw": raw}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    out = None
    if argv[:1] == ["--out"] and len(argv) > 1:
        out = argv[1]
    raw, _ = build()
    if out:
        with open(out, "w") as f:
            f.write(raw + "\n")
        print("Saved: %s" % out)
    else:
        sys.stdout.write(raw + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
