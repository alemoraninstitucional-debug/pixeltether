"""Test fakes for the network backend. Everything here is simulation: no real radio,
USB controller or kernel interface is involved.

  FakeWpa   : wpa_supplicant control socket server (AF_UNIX DGRAM) scripting the P2P_* and
              network-management commands the backend uses.
  FakeEnv   : temp tree (state dir, wpa dir, fake sysfs/configfs/udc, PATH-injected fake
              `ip`, `iw`, `hostapd`, `wpa_supplicant`) + environment variables.
  EchoPeer  : UDP echo server with optional deterministic packet loss.
"""
import os
import shutil
import socket
import stat
import tempfile
import threading
import time

# the broker's "probe for DIRECT-" fallback waits for a real scan; the fake nmcli answers at once
os.environ.setdefault("PT_NM_PROBE_WAIT_S", "0")

IP_SCRIPT = r'''#!/bin/bash
echo "ip $*" >> "$FAKE_LOG"
args="$*"
st="$FAKE_IP_STATE"
case "$args" in
  *"route show"*) [ -f "$FAKE_ROUTES" ] && cat "$FAKE_ROUTES"; exit 0;;
  *"route get"*)
    peer="${@: -1}"
    prev=""; for a in "$@"; do [ "$prev" = "get" ] && peer="$a"; prev="$a"; done
    line=$(head -n1 "$st" 2>/dev/null)
    [ -z "$line" ] && exit 2
    iface=${line%% *}; cidr=${line##* }; src=${cidr%%/*}
    echo "$peer dev $iface src $src uid 0"; exit 0;;
  *"addr add"*)
    # ip addr add CIDR dev IFACE
    cidr="$3"; iface="$5"
    echo "$iface $cidr" >> "$st"; exit 0;;
  *"addr del"*)
    cidr="$3"; iface="$5"
    grep -vx "$iface $cidr" "$st" > "$st.new" 2>/dev/null; mv "$st.new" "$st"; exit 0;;
  *"addr show"*)
    iface="${@: -1}"
    grep "^$iface " "$st" 2>/dev/null | while read i c; do echo "    inet $c scope global $i"; done; exit 0;;
  *"link set"*) exit 0;;
esac
exit 0
'''

IW_SCRIPT = r'''#!/bin/bash
echo "iw $*" >> "$FAKE_LOG"
case "$*" in
  *"survey dump"*) [ -f "$FAKE_SURVEY" ] && cat "$FAKE_SURVEY"; exit 0;;
  *"get power_save"*)
    PSF="$FAKE_PS"; [ "$2" != "wlan0" ] && PSF="$FAKE_PS.$2"     # per interface (wlan0 keeps the old file)
    [ -f "$PSF" ] || { echo "command failed: Operation not supported (-95)"; exit 161; }
    echo "Power save: $(cat "$PSF")"; exit 0;;
  *"set power_save"*)
    PSF="$FAKE_PS"; [ "$2" != "wlan0" ] && PSF="$FAKE_PS.$2"
    [ -f "$PSF" ] || exit 161
    [ -n "$FAKE_PS_STUCK" ] || echo "$5" > "$PSF"; exit 0;;
  *" link")
    [ -f "$FAKE_LINK" ] && cat "$FAKE_LINK" || echo "Not connected."; exit 0;;
  *"interface add"*)
    [ "${FAKE_IW_ADD_RC:-0}" != "0" ] && { echo "command failed: Operation not supported (-95)"; exit ${FAKE_IW_ADD_RC}; }
    mkdir -p "$FAKE_SYSFS/$5"; exit 0;;
  *" del"*) rmdir "$FAKE_SYSFS/$2" 2>/dev/null; exit 0;;
  "dev")
    if [ -n "$FAKE_IW_DEV" ] && [ -f "$FAKE_IW_DEV" ]; then cat "$FAKE_IW_DEV"; else
    printf 'phy#0\n\tInterface wlan0\n\t\ttype managed\n'; fi
    # access points that exist: "iface ssid pid" lines of $FAKE_AP (pid "-" = permanent, else must be alive)
    [ -f "$FAKE_AP" ] && while read -r i s p; do
      if [ "$p" = "-" ] || kill -0 "$p" 2>/dev/null; then
        printf '\tInterface %s\n\t\tssid %s\n\t\ttype AP\n' "$i" "$s"
      fi
    done < "$FAKE_AP"
    exit 0;;
  "reg get")
    [ -n "$FAKE_IW_REG" ] && [ -f "$FAKE_IW_REG" ] && cat "$FAKE_IW_REG"; exit 0;;
  "list")
    # a real `iw list` captured from a console (FAKE_IW_LIST=file) wins
    if [ -n "$FAKE_IW_LIST" ] && [ -f "$FAKE_IW_LIST" ]; then cat "$FAKE_IW_LIST"; exit 0; fi
    # `iw list` stays empty unless a test opts in with FAKE_IW_AP=1 (the driver lists the AP mode)
    if [ -n "$FAKE_IW_AP" ]; then
      printf 'Wiphy phy0\n\tSupported interface modes:\n\t\t * IBSS\n\t\t * managed\n\t\t * AP\n\t\t * monitor\n'
    fi
    exit 0;;
esac
exit 0
'''

AP_SCRIPT = r'''#!/bin/bash
# fake hostapd / wpa_supplicant -B -P PIDFILE ...: starts a long sleeper named like us and (unless
# FAKE_NO_AP is set: the radio cannot really do it) registers the AP it would create in $FAKE_AP
echo "$(basename $0) $*" >> "$FAKE_LOG"
pidf=""; iface=""; conf=""
while [ $# -gt 0 ]; do
  case "$1" in -P) pidf="$2";; -i) iface="$2";; esac
  [ -f "$1" ] && grep -q 'ssid=' "$1" 2>/dev/null && conf="$1"
  shift
done
( exec -a "$(basename $0)" sleep 300 ) >/dev/null 2>&1 &
echo $! > "$pidf"
if [ -z "$FAKE_NO_AP" ] && [ -n "$conf" ] && [ -n "$FAKE_AP" ]; then
  ssid=$(sed -n 's/^[[:space:]]*ssid=//p' "$conf" | head -1 | tr -d '"')
  ci=$(sed -n 's/^interface=//p' "$conf" | head -1)
  echo "${ci:-${iface:-wlan0}} $ssid $(cat "$pidf")" >> "$FAKE_AP"
fi
exit 0
'''

RFKILL_SCRIPT = r'''#!/bin/bash
# fake rfkill: the soft/hard block of the Wi-Fi radio are $FAKE_RFKILL and $FAKE_RFKILL_HARD
echo "rfkill $*" >> "$FAKE_LOG"
case "$1" in
  list)
    soft=$([ -f "$FAKE_RFKILL" ] && echo yes || echo no)
    hard=$([ -n "$FAKE_RFKILL_HARD" ] && [ -f "$FAKE_RFKILL_HARD" ] && echo yes || echo no)
    printf '0: phy0: Wireless LAN\n\tSoft blocked: %s\n\tHard blocked: %s\n' "$soft" "$hard"
    exit 0;;
  block) : > "$FAKE_RFKILL"; exit 0;;
  unblock) rm -f "$FAKE_RFKILL"; exit 0;;
esac
exit 0
'''

PING_SCRIPT = r'''#!/bin/bash
# fake ping: exits 0 (answers) only for IPs listed one per line in $FAKE_PING_BUSY
echo "ping $*" >> "$FAKE_LOG"
ip="${@: -1}"
if [ -n "$FAKE_PING_BUSY" ] && [ -f "$FAKE_PING_BUSY" ] && grep -qx "$ip" "$FAKE_PING_BUSY" 2>/dev/null; then
  exit 0
fi
exit 1
'''


class FakeWpa:
    """Scriptable wpa_supplicant control interface."""

    def __init__(self, path, sysfs=None, mac="02:00:00:00:00:01", peers=None, group_iface="p2p-wlan0-0",
                 role="GO", form_group=True, modes="AP P2P"):
        self.path, self.sysfs, self.mac = path, sysfs, mac
        self.peers = peers if peers is not None else [("02:00:00:00:00:02", "PixelTether-000002"),
                                                      ("02:00:00:00:00:09", "SomeTV")]
        self.group_iface, self.role, self.form_group, self.modes = group_iface, role, form_group, modes
        self.device_name = "original-name"
        self.commands = []
        self.monitors = set()
        self.removed_groups = []
        self.networks = {0: True}     # id -> enabled
        self.next_net = 1
        self.assoc = False
        self.group_on_auth = True
        self.sock = None
        self.stop_flag = False

    def start(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        s.bind(self.path)
        s.settimeout(0.1)
        self.sock = s
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stop_flag = True
        self.thread.join(2)
        self.sock.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def _loop(self):
        while not self.stop_flag:
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            cmd = data.decode()
            self.commands.append(cmd)
            reply = self.handle(cmd, addr)
            if reply is not None and addr:
                try:
                    self.sock.sendto(reply.encode(), addr)
                except OSError:
                    pass

    def inject(self, event):
        for m in list(self.monitors):
            try:
                self.sock.sendto(("<3>" + event).encode(), m)
            except OSError:
                self.monitors.discard(m)

    def _group_started(self):
        if self.sysfs:
            os.makedirs(os.path.join(self.sysfs, self.group_iface), exist_ok=True)
        self.inject("P2P-GROUP-STARTED %s %s ssid=\"DIRECT-xx\" freq=5180" % (self.group_iface, self.role))

    def handle(self, cmd, addr):
        if cmd == "PING":
            return "PONG"
        if cmd == "ATTACH":
            self.monitors.add(addr)
            return "OK"
        if cmd == "GET_CAPABILITY modes":
            return self.modes
        if cmd == "GET device_name":
            return self.device_name
        if cmd.startswith("SET device_name "):
            self.device_name = cmd[len("SET device_name "):]
            return "OK"
        if cmd == "STATUS":
            return "wpa_state=%s\np2p_device_address=%s" % ("COMPLETED" if self.assoc else "DISCONNECTED", self.mac)
        if cmd in ("P2P_STOP_FIND", "P2P_CANCEL") or cmd.startswith("P2P_FIND"):
            return "OK"
        if cmd == "P2P_PEER FIRST":
            return self._peer(0)
        if cmd.startswith("P2P_PEER NEXT-"):
            addr_ = cmd.split("NEXT-")[1]
            idx = [p[0] for p in self.peers].index(addr_) if addr_ in [p[0] for p in self.peers] else -1
            return self._peer(idx + 1)
        if cmd.startswith("P2P_PEER "):
            a = cmd.split()[1]
            for p in self.peers:
                if p[0] == a:
                    return "%s\ndevice_name=%s" % p
            return "FAIL"
        if cmd.startswith("P2P_CONNECT "):
            auth = " auth" in cmd
            if self.form_group and (not auth or self.group_on_auth):
                threading.Timer(0.15, self._group_started).start()
            return "OK"
        if cmd.startswith("P2P_GROUP_REMOVE "):
            iface = cmd.split()[1]
            self.removed_groups.append(iface)
            if self.sysfs:
                shutil.rmtree(os.path.join(self.sysfs, iface), ignore_errors=True)
            return "OK"
        if cmd == "SCAN":
            return "OK"
        if cmd == "SCAN_RESULTS":
            return ("bssid / frequency / signal level / flags / ssid\n"
                    "aa:bb:cc:dd:ee:01\t5180\t-40\t[WPA2-PSK-CCMP]\tPixelTether-ab12\n"
                    "aa:bb:cc:dd:ee:02\t2412\t-60\t[WPA2-PSK-CCMP]\tHomeWifi")
        if cmd == "LIST_NETWORKS":
            lines = ["network id / ssid / bssid / flags"]
            for i, en in sorted(self.networks.items()):
                lines.append("%d\tnet%d\tany\t%s" % (i, i, "" if en else "[DISABLED]"))
            return "\n".join(lines)
        if cmd == "ADD_NETWORK":
            i = self.next_net
            self.next_net += 1
            self.networks[i] = True
            return str(i)
        if cmd.startswith("SET_NETWORK "):
            return "OK"
        if cmd.startswith("SELECT_NETWORK "):
            sel = int(cmd.split()[1])
            for i in self.networks:
                self.networks[i] = i == sel
            self.assoc = True
            return "OK"
        if cmd.startswith("REMOVE_NETWORK "):
            self.networks.pop(int(cmd.split()[1]), None)
            return "OK"
        if cmd.startswith("ENABLE_NETWORK "):
            i = int(cmd.split()[1])
            if i in self.networks:
                self.networks[i] = True
            return "OK"
        if cmd.startswith("DISABLE_NETWORK "):
            i = int(cmd.split()[1])
            if i in self.networks:
                self.networks[i] = False
            return "OK"
        if cmd in ("RECONNECT", "DISCONNECT"):
            return "OK"
        return "UNKNOWN COMMAND"

    def _peer(self, idx):
        if idx >= len(self.peers):
            return "FAIL"
        a, n = self.peers[idx]
        return "%s\ndevice_name=%s" % (a, n)


class EchoPeer:
    """UDP echo server on (ip, port); drop_every=N drops every Nth packet."""

    def __init__(self, ip, port, drop_every=0, delays=None):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind((ip, port))
        self.s.settimeout(0.1)
        self.delays = list(delays or [])   # seconds, cycled per reply
        self.drop_every, self.n, self.stop_flag = drop_every, 0, False
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def _loop(self):
        while not self.stop_flag:
            try:
                d, a = self.s.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                return
            self.n += 1
            if self.drop_every and self.n % self.drop_every == 0:
                continue
            if self.delays:
                time.sleep(self.delays[self.n % len(self.delays)])
            self.s.sendto(d, a)

    def stop(self):
        self.stop_flag = True
        self.t.join(2)
        self.s.close()


class FakeEnv:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="pt")
        j = lambda *a: os.path.join(self.root, *a)
        self.state, self.wpa, self.bin = j("state"), j("wpa"), j("bin")
        self.sysfs, self.configfs, self.udc = j("sysfs"), j("configfs"), j("udc")
        for d in (self.wpa, self.bin, self.sysfs, os.path.join(self.configfs, "usb_gadget"), self.udc):
            os.makedirs(d)
        self.log, self.ip_state = j("fake.log"), j("ip.state")
        self.routes, self.survey, self.ping_busy = j("routes"), j("survey"), j("ping.busy")
        for p in (self.log, self.ip_state):
            open(p, "w").close()
        for name, text in (("ip", IP_SCRIPT), ("iw", IW_SCRIPT), ("hostapd", AP_SCRIPT), ("wpa_supplicant", AP_SCRIPT),
                           ("rfkill", RFKILL_SCRIPT), ("ping", PING_SCRIPT)):
            p = os.path.join(self.bin, name)
            with open(p, "w") as f:
                f.write(text)
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        # modprobe / mount / umount never reach the host: they only append their argv to FAKE_CMDS
        self.cmds = j("cmds.log")
        open(self.cmds, "w").close()
        extra = {"mount": 'if [ "$2" = configfs ]; then mkdir -p "$4/usb_gadget"; fi\n',      # the kernel shows usb_gadget
                 "umount": 'rmdir "$1/usb_gadget" 2>/dev/null\n'}
        for name in ("modprobe", "mount", "umount"):
            p = os.path.join(self.bin, name)
            with open(p, "w") as f:
                f.write('#!/bin/sh\necho "%s $*" >> "$FAKE_CMDS"\n' % name + extra.get(name, "") + "exit 0\n")
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        self.nm, self.cm, self.iwd, self.connman_dir = j("nm"), j("cm"), j("iwd"), j("connman")
        os.makedirs(self.connman_dir)
        self.vars = {
            "FAKE_NM": self.nm, "FAKE_CM": self.cm, "FAKE_IWD": self.iwd, "CONNMAN_DIR": self.connman_dir,
            "PT_CONNMAN_DIR": self.connman_dir, "PT_WFD_SCAN_WAIT": "0", "PT_JOIN_TIMEOUT": "6",
            "PT_STATE_DIR": self.state, "PT_WPA_DIRS": self.wpa, "PT_SYSFS_NET": self.sysfs,
            "PT_CONFIGFS": self.configfs, "PT_UDC_DIR": self.udc, "PT_NO_SUDO": "1",
            "FAKE_LOG": self.log, "FAKE_CMDS": self.cmds, "FAKE_IP_STATE": self.ip_state, "FAKE_ROUTES": self.routes,
            "FAKE_AP": j("ap.state"), "FAKE_RFKILL": j("rfkill.state"), "FAKE_RFKILL_HARD": j("rfkill.hard"), "FAKE_PING_BUSY": self.ping_busy,
            "FAKE_SURVEY": self.survey, "FAKE_SYSFS": self.sysfs, "FAKE_PS": j("ps"), "FAKE_LINK": j("link"),
            "PATH": self.bin + os.pathsep + os.environ.get("PATH", ""),
            "PT_ALLOW_TEST": "1", "PT_NO_PAIR": "1", "PT_SCAN_SECONDS": "2", "PT_P2P_TIMEOUT": "5",
            "PIXELTETHER_STATUS": j("state", "status.json"),
            "PIXELTETHER_CONF_DIR": j("conf"), "PT_MULINK_ROOT": j("mulink"),
            "PT_PROC_DIR": j("emptyproc"), "PT_SYS_ROOT": j("emptysys"),       # empty trees: never the host's real ones
        }
        for d in (j("emptyproc"), j("emptysys")):
            os.makedirs(d)
        self._old = {}

    def apply(self, **extra):
        for k, v in dict(self.vars, **extra).items():
            self._old.setdefault(k, os.environ.get(k))
            os.environ[k] = v
        return self

    def env(self, **extra):
        e = dict(os.environ)
        e.update(self.vars)
        e.update(extra)
        return e

    def cleanup(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.root, ignore_errors=True)

    def ip_entries(self):
        with open(self.ip_state) as f:
            return [l.strip() for l in f if l.strip()]

    def set_power_save(self, value="on"):
        with open(self.vars["FAKE_PS"], "w") as fh:
            fh.write(value + "\n")

    def power_save(self):
        try:
            with open(self.vars["FAKE_PS"]) as fh:
                return fh.read().strip()
        except OSError:
            return None

    def set_link(self, text):
        with open(self.vars["FAKE_LINK"], "w") as fh:
            fh.write(text)

    def set_ping_busy(self, ips):
        with open(self.ping_busy, "w") as fh:
            fh.write("\n".join(ips) + ("\n" if ips else ""))

    def log_text(self):
        with open(self.log) as f:
            return f.read()

    def install_tool(self, name):
        """Put a fake nmcli / connmanctl / iwctl on PATH (they start absent)."""
        from fakes.netmgrs import SCRIPTS
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write(SCRIPTS[name])
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        return p

    def remove_tool(self, name):
        try:
            os.unlink(os.path.join(self.bin, name))
        except OSError:
            pass

    def read_state(self, kind, name, default=""):
        try:
            with open(os.path.join(getattr(self, kind), name)) as f:
                return f.read()
        except OSError:
            return default

    def write_state(self, kind, name, text):
        d = getattr(self, kind)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "w") as f:
            f.write(text)

    def fake_wpa(self, name="wlan0", **kw):
        return FakeWpa(os.path.join(self.wpa, name), sysfs=self.sysfs, **kw).start()

    def fake_udc(self, name="fake.udc", state=""):
        os.makedirs(os.path.join(self.udc, name), exist_ok=True)
        if state:
            with open(os.path.join(self.udc, name, "state"), "w") as f:
                f.write(state)


def wait_for(pred, timeout=10.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


# ---------------------------------------------------------------- process helpers for linkd tests
def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def spawn_linkd(env, req, workdir):
    """Start linkd in the foreground (as a child we can signal) with a request dict."""
    import json
    import subprocess
    import sys
    path = os.path.join(workdir, "req-%d.json" % int(time.time() * 1000000))
    with open(path, "w") as f:
        json.dump(req, f)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    log = open(os.path.join(workdir, "linkd.out"), "a")
    proc = subprocess.Popen([sys.executable, os.path.join(here, "linkd.py"), "--request", path],
                            env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL)
    log.close()
    return proc


def read_status_of(env):
    import json
    try:
        with open(env["PIXELTETHER_STATUS"]) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def cpu_ticks(pid):
    """utime+stime of a process in clock ticks (from /proc)."""
    with open("/proc/%d/stat" % pid) as f:
        parts = f.read().rsplit(")", 1)[1].split()
    return int(parts[11]) + int(parts[12])
