"""Shared plumbing for PixelTether network transports.

State lives in /tmp/pixeltether (mode 0700, override PT_STATE_DIR). Everything a
session changes on the system is recorded in a journal (journal.json) so that
`disconnect` (or a crash recovery) can undo it, even if the daemon is dead.

Privileged commands never run from here: every one goes through broker.py (closed list).

Test-only environment overrides (never needed in production):
  PT_STATE_DIR, PIXELTETHER_STATUS, PT_WPA_DIRS, PT_SYSFS_NET, PT_CONFIGFS,
  PT_UDC_DIR, PT_PROC_NET_ROUTE, PT_NO_SUDO, PT_LAN_LOCAL_IP, PT_PORT_*, PT_NO_PAIR.
"""
import glob
import json
import os
import re
import shutil
import signal
import socket
import stat
import time
import uuid

import broker
import contract
import ptlog

MAC_RE = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$", re.I)
IFACE_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,15}$")


class PTError(Exception):
    """Error carrying a user-facing message key (msg.*) and technical detail."""

    def __init__(self, key, detail=""):
        Exception.__init__(self, key + (": " + detail if detail else ""))
        self.key = key
        self.detail = detail
        if key != "msg.cancelled":
            ptlog.log("PTError %s %s" % (key, detail))


class Cancelled(PTError):
    def __init__(self):
        PTError.__init__(self, "msg.cancelled")


# ---------------------------------------------------------------- firmware table
# Facts per firmware. "src" says where the fact comes from. NOTHING here was
# verified on a device (see docs/KNOWN-ISSUES.md); entries are best knowledge.
FIRMWARE = {
    "muos": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant"], "netmgr": None,
             "src": "assumed, unverified: muOS drives wpa_supplicant/iw from its own shell scripts"},
    "arkos": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant"], "netmgr": "networkmanager?",
              "src": "assumed, unverified: Ubuntu-based; may use NetworkManager or plain wpa_supplicant"},
    "darkos": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant"], "netmgr": "networkmanager?",
               "src": "assumed, unverified: same base as ArkOS"},
    "rocknix": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant"], "netmgr": "connman",
                "src": "assumed, unverified: understood to use ConnMan"},
    "knulli": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant"], "netmgr": "connman",
               "src": "assumed, unverified: Batocera-derived, understood to use ConnMan"},
    "amberelec": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant"], "netmgr": "connman",
                  "src": "assumed, unverified: understood to use ConnMan"},
    "unofficialos": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant"], "netmgr": "connman",
                     "src": "assumed, unverified: understood to use ConnMan"},
    "unknown": {"wpa_dirs": ["/run/wpa_supplicant", "/var/run/wpa_supplicant", "/tmp/wpa_supplicant"],
                "netmgr": None, "src": "generic fallback"},
}
# Ordinary wpa_supplicant locations tried for every firmware.
GENERIC_WPA_DIRS = ["/run/wpa_supplicant", "/var/run/wpa_supplicant", "/tmp/wpa_supplicant"]
# Docs: kernel Documentation/usb/gadget_configfs.rst (configfs gadget layout, ncm/ecm/rndis
# functions), wpa_supplicant README-P2P (P2P_* control commands).

_fw_cache = {}


def firmware_id():
    if os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_FIRMWARE") in FIRMWARE:
        return os.environ["PT_FIRMWARE"]          # test hook: pretend to run on this firmware
    if "id" in _fw_cache:
        return _fw_cache["id"]
    fid = "unknown"
    try:
        import firmware  # packaging agent's module, optional
        d = firmware.detect()
        if isinstance(d, dict) and d.get("id") in FIRMWARE:
            fid = d["id"]
        ptlog.log("firmware detect: %s" % ({k: d.get(k) for k in ("id", "version", "cores_dir", "cores_writable")}
                                          if isinstance(d, dict) else d))
    except Exception:
        ptlog.log_exc("firmware.detect")
    _fw_cache["id"] = fid
    return fid


# ---------------------------------------------------------------- paths / files
def state_dir():
    return os.environ.get("PT_STATE_DIR") or "/tmp/pixeltether"


def status_path():
    return os.environ.get("PIXELTETHER_STATUS") or os.path.join(state_dir(), "status.json")


def spath(name):
    return os.path.join(state_dir(), name)


FRONTENDS = ("retroarch", "emulationstatio", "emulationstation", "es_frontend")   # /proc/<pid>/comm (15 chars)
PLAYER_USERS = ("ark",)                     # dArkOS: RetroArch / EmulationStation run as "ark"
_player_cache = [0.0, None]
_player_logged = [None]


def _uid_gid_of(uid):
    try:
        import pwd
        return uid, pwd.getpwuid(uid).pw_gid
    except (ImportError, KeyError):
        return uid, uid


def _frontend_uids():
    """uids of running RetroArch / EmulationStation processes that are not root."""
    out = []
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return out
    for p in pids:
        try:
            with open("/proc/%s/comm" % p) as f:
                comm = f.read().strip().lower()
            if not comm.startswith(FRONTENDS):
                continue
            uid = os.stat("/proc/" + p).st_uid
        except OSError:
            continue
        if uid and uid not in out:
            out.append(uid)
    return out


def player_ids():
    """(uid, gid, source) of the player when we run as root on behalf of somebody else, else None.

    Files the cores read (state dir, status.json, session.json) are owned by the player, so a core
    running as the player can open session.json (0600). Order: SUDO_UID (sudo), PT_PLAYER_UID (the
    launcher; "" or "0" = root is the player), the owner of a running RetroArch / EmulationStation that
    is not root, the dArkOS user "ark", the owner of the app's conf dir. A core running as root reads
    any of them (see the trust rule in the cores), so a wrong guess never locks root out."""
    if os.geteuid() != 0:
        return None
    now = time.monotonic()
    if _player_cache[1] is not None and now - _player_cache[0] < 5.0:
        return _player_cache[1] or None
    got = None
    try:
        if os.environ.get("SUDO_UID"):
            u = int(os.environ["SUDO_UID"])
            got = (u, int(os.environ.get("SUDO_GID", u)), "SUDO_UID") if u else ()
    except ValueError:
        pass
    if got is None and os.environ.get("PT_PLAYER_UID") is not None:
        v = os.environ["PT_PLAYER_UID"].strip()
        try:
            u = int(v or "0")
            got = _uid_gid_of(u) + ("PT_PLAYER_UID",) if u else ()
        except ValueError:
            got = None
    test = os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_PLAYER_SCAN") != "1"
    if got is None and not test:
        fe = _frontend_uids()
        if fe:
            got = _uid_gid_of(fe[0]) + ("running frontend",)
    if got is None and not test:
        try:
            import pwd
            for name in PLAYER_USERS:
                try:
                    pw = pwd.getpwnam(name)
                except KeyError:
                    continue
                if pw.pw_uid:
                    got = (pw.pw_uid, pw.pw_gid, "user %s" % name)
                    break
        except ImportError:
            pass
    if got is None and not test:
        d = os.environ.get("PIXELTETHER_CONF_DIR")
        try:
            st = os.stat(d) if d else None
        except OSError:
            st = None
        if st is not None and st.st_uid:
            got = (st.st_uid, st.st_gid, "owner of the app folder")
    got = got or ()
    _player_cache[0], _player_cache[1] = now, got
    if _player_logged[0] != got:
        _player_logged[0] = got
        try:
            import ptlog
            ptlog.log("player uid: %s" % ("%d (gid %d, from %s)" % got if got else "root (no other player found)"))
        except Exception:
            pass
    return got or None


def player_candidates():
    """Every uid that may be the player (for link.sock access): player_ids() plus SUDO_UID,
    PT_PLAYER_UID and running frontends (RetroArch is the client, so its uid is always here)."""
    out = set()
    p = player_ids()
    if p:
        out.add(p[0])
    for k in ("SUDO_UID", "PT_PLAYER_UID"):
        try:
            if os.environ.get(k):
                out.add(int(os.environ[k]))
        except ValueError:
            pass
    if not (os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_PLAYER_SCAN") != "1"):
        out.update(_frontend_uids())
    return out


def _owner():
    """uid/gid the state files are chowned to: the player when we run as root for somebody else."""
    p = player_ids()
    return (p[0], p[1]) if p else None


def _chown(path):
    o = _owner()
    if o:
        try:
            os.chown(path, o[0], o[1])
        except OSError:
            pass


def ensure_state_dir():
    # contract section 2: directory 0755 so the cores (possibly another uid) can read status.json;
    # every other file in it is written 0600.
    for d in {state_dir(), os.path.dirname(status_path())}:
        os.makedirs(d, mode=0o755, exist_ok=True)
        try:
            os.chmod(d, 0o755)
        except OSError:
            pass
        _chown(d)
    return state_dir()


def write_json_atomic(path, obj, mode=0o600):
    tmp = "%s.tmp%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f)
            f.flush()
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)
    _chown(path)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------- processes
def is_root():
    return os.geteuid() == 0


_sudo_cache = {}


def sudo_ok():
    """True when a non-root user can elevate without a password (PT_ESUDO or sudo -n)."""
    return broker.sudo_available()


def which(name):
    return broker.which(name)


def pid_alive(pid, name=None):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if name:
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                if name.encode() not in f.read():
                    return False
        except OSError:
            pass
    try:
        with open("/proc/%d/stat" % pid) as f:
            if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                return False
    except (OSError, IndexError):
        pass
    return True


def sysfs_net():
    return os.environ.get("PT_SYSFS_NET") or "/sys/class/net"


def mac_of(iface):
    """"aa:bb:cc:dd:ee:ff" of the interface (lowercase) or None."""
    if iface and IFACE_RE.fullmatch(iface):
        try:
            with open(os.path.join(sysfs_net(), iface, "address")) as f:
                v = f.read().strip().lower()
            return v if contract.mac_bytes(v) else None
        except OSError:
            pass
    return None


def mac_tail(iface, n=4):
    """Last n hex digits of the interface MAC ("" when unreadable)."""
    if iface and IFACE_RE.fullmatch(iface):
        try:
            with open(os.path.join(sysfs_net(), iface, "address")) as f:
                return re.sub(r"[^0-9a-f]", "", f.read().strip().lower())[-n:]
        except OSError:
            pass
    return ""


def iface_exists(iface):
    return bool(iface) and os.path.exists(os.path.join(sysfs_net(), iface))


# ---------------------------------------------------------------- wpa_supplicant control socket
class Ctrl:
    """wpa_supplicant control interface client (AF_UNIX SOCK_DGRAM), as in v0.5."""

    def __init__(self, path, monitor=False, timeout=3):
        self.path = path
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        local = os.path.join(state_dir(), "c" + uuid.uuid4().hex[:10])
        if len(local) > 100:
            local = "/tmp/ptc" + uuid.uuid4().hex[:10]
        self.local = local
        try:
            ensure_state_dir()
            self.s.bind(self.local)
            self.s.connect(path)
            self.s.settimeout(timeout)
            if monitor and self.cmd("ATTACH") != "OK":
                raise PTError("msg.p2p_unsupported", "ATTACH refused")
        except Exception:
            self.close()
            raise

    def cmd(self, c):
        broker.check_wpa_command(c)            # closed list of supplicant commands
        self.s.send(c.encode())
        return self.s.recv(65535).decode(errors="replace").strip()

    def ok(self, c):
        r = self.cmd(c)
        if r != "OK":
            raise PTError("msg.internal", c.split()[0] + ": " + r[:100])

    def event(self, timeout):
        """Next unsolicited event line (monitor mode) or ''."""
        self.s.settimeout(timeout)
        try:
            return self.s.recv(65535).decode(errors="replace")
        except socket.timeout:
            return ""

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass
        try:
            os.unlink(self.local)
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def wpa_dirs():
    env = os.environ.get("PT_WPA_DIRS")
    if env:
        return [d for d in env.split(":") if d]
    d = list(FIRMWARE.get(firmware_id(), FIRMWARE["unknown"])["wpa_dirs"])
    return d + [x for x in GENERIC_WPA_DIRS if x not in d]


def ctrl_paths():
    out = []
    for d in wpa_dirs():
        for p in glob.glob(d + "/*"):
            try:
                if stat.S_ISSOCK(os.stat(p).st_mode):
                    out.append(p)
            except OSError:
                pass
    return sorted(set(out), key=lambda p: (not os.path.basename(p).startswith("p2p-dev"), p))


def find_p2p_ctrl():
    """Control socket of a supplicant with P2P support, or None."""
    for p in ctrl_paths():
        try:
            with Ctrl(p) as c:
                if c.cmd("PING") == "PONG" and "p2p" in c.cmd("GET_CAPABILITY modes").lower():
                    return p
        except Exception:
            pass
    return None


def find_sta_ctrl():
    """Control socket of the ordinary station interface supplicant (non p2p-dev)."""
    for p in ctrl_paths():
        if os.path.basename(p).startswith(("p2p-dev", "p2p-")):
            continue
        try:
            with Ctrl(p) as c:
                if c.cmd("PING") == "PONG":
                    return p
        except Exception:
            pass
    return None


def ok_reply(r):
    return r == "OK"


def ctrl_iface(path):
    return re.sub("^p2p-dev-", "", os.path.basename(path))


# ---------------------------------------------------------------- journal (undo log)
WIFI_PREP = "wifi_prep.json"


class Journal:
    """Persistent list of undoable changes. undo_all() reverses them in LIFO order."""

    def __init__(self, path=None):
        self.path = path or spath("journal.json")
        self.ops = read_json(self.path, []) or []

    def _save(self):
        if self.ops:
            ensure_state_dir()
            write_json_atomic(self.path, self.ops)
        else:
            try:
                os.unlink(self.path)
            except OSError:
                pass

    def add(self, op, **kw):
        d = {"op": op, "tries": 0}
        d.update(kw)
        self.ops.append(d)
        ptlog.log("journal add %s %s" % (op, kw))
        self._save()

    def undo_kinds(self, kinds):
        """Undo (LIFO) only the journaled ops whose name is in kinds; others stay."""
        errors = []
        for op in reversed(list(self.ops)):
            if op["op"] not in kinds:
                continue
            try:
                _undo_one(op)
            except Exception as e:
                errors.append("%s: %s" % (op["op"], e))
            self.ops.remove(op)
        self._save()
        return errors

    def undo_since(self, mark):
        """Undo (LIFO) the ops added after the first `mark` ones; used when a backend attempt fails
        and the next one is tried. Errors are swallowed (the op is dropped): best effort."""
        errors = []
        for op in reversed(list(self.ops[mark:])):
            try:
                _undo_one(op)
            except Exception as e:
                errors.append("%s: %s" % (op["op"], e))
            self.ops.remove(op)
        self._save()
        return errors

    def undo_all(self, log=None):
        """Returns (undone_ops, errors). Failed ops are kept (max 3 tries)."""
        undone, errors, keep = [], [], []
        for op in reversed(list(self.ops)):
            try:
                _undo_one(op)
                undone.append(op["op"])
            except Exception as e:
                op["tries"] = op.get("tries", 0) + 1
                errors.append("%s: %s" % (op["op"], e))
                if op["tries"] < 3:
                    keep.append(op)
            if log:
                log("undo %s" % op["op"])
        self.ops = list(reversed(keep))
        self._save()
        return undone, errors


def _ip_addr_present(iface, cidr):
    return broker.addr_present(iface, cidr)


def _undo_one(op):
    """Undo one journaled change, logging the outcome (never the secrets: ptlog redacts)."""
    try:
        _undo_one_raw(op)
    except Exception as e:
        ptlog.log("journal undo FAILED %s %s: %s" % (op.get("op"), _brief(op), e))
        raise
    ptlog.log("journal undo ok %s %s" % (op.get("op"), _brief(op)))


def _brief(op):
    return {k: v for k, v in op.items() if k not in ("op", "tries")}


def capture_wifi_orig(iface=None):
    """Snapshot the original rfkill + NetworkManager radio + device-managed state BEFORE any change."""
    rf = None
    try:
        rf = broker.rfkill_wifi_state().get("soft_blocked")
    except (broker.BrokerError, OSError):
        pass
    nm_rad = None
    nm_managed = None
    dev = iface
    try:
        devs = broker.nm_wifi_devices()
        if devs is not None:
            nm_rad = broker.nm_radio_state()
            match = (next((d for d in devs if d["device"] == dev), None) if dev
                     else (devs[0] if devs else None))
            if match is not None:
                dev = match["device"]
                nm_managed = match["state"] != "unmanaged"
    except (broker.BrokerError, OSError):
        pass
    return {"rfkill_blocked": rf, "nm_radio": nm_rad, "iface": dev, "nm_managed": nm_managed}


def _iface_is_down(iface):
    try:
        with open(os.path.join(sysfs_net(), iface, "operstate")) as f:
            return f.read().strip().lower() == "down"
    except OSError:
        return False


def _restore_wifi_orig(orig, force_up=False):
    """Restore original unblocked rfkill, enabled NM radio, managed device and link-up state."""
    if not isinstance(orig, dict):
        return
    needed_up = bool(force_up)
    if orig.get("rfkill_blocked") is False:
        try:
            if broker.rfkill_wifi_blocked() is True:
                broker.rfkill_wifi(False)
                needed_up = True
        except (broker.BrokerError, OSError):
            pass
    iface = orig.get("iface")
    if orig.get("nm_radio") is True:
        try:
            if broker.nm_radio_state() is False:
                broker.nm_radio(True)
                needed_up = True
        except (broker.BrokerError, OSError):
            pass
    if iface and orig.get("nm_managed") is True:
        try:
            devs = broker.nm_wifi_devices()
            if devs is not None:
                cur = next((d for d in devs if d["device"] == iface), None)
                if cur is None or cur["state"] in ("unmanaged", "unavailable"):
                    broker.nm_device_set_managed(iface, True)
                    needed_up = True
        except (broker.BrokerError, OSError):
            pass
    if iface and (needed_up or (orig.get("nm_radio") is True and _iface_is_down(iface))):
        try:
            if iface_exists(iface):
                broker.link_set(iface, True)
        except (broker.BrokerError, OSError):
            pass


def _undo_one_raw(op):
    k = op["op"]
    if k == "ip_addr":
        if iface_exists(op["iface"]):
            rc, out = broker.del_ip(op["iface"], op["cidr"])
            if rc and "Cannot assign" not in out and _ip_addr_present(op["iface"], op["cidr"]):
                raise PTError("msg.restore_failed", out)
    elif k == "link_down":
        if iface_exists(op["iface"]):
            rc, out = broker.link_set(op["iface"], False)
            if rc:
                raise PTError("msg.internal", "link down: " + out[:100])
    elif k == "p2p_group":
        if os.path.exists(op["ctrl"]):
            with Ctrl(op["ctrl"]) as c:
                c.cmd("P2P_STOP_FIND")
                c.cmd("P2P_CANCEL")
                if op.get("iface"):
                    r = broker.p2p_group_remove(c, op["iface"])
                    if r != "OK" and iface_exists(op["iface"]):
                        raise PTError("msg.restore_failed", "group remove: " + r[:60])
    elif k == "wpa_set":
        if os.path.exists(op["ctrl"]):
            with Ctrl(op["ctrl"]) as c:
                c.ok("SET %s %s" % (op["key"], op["value"]))
        else:
            raise PTError("msg.restore_failed", "supplicant gone")
    elif k == "wifi_driver":             # the bundled Wi-Fi driver was swapped in for a link (wifi_driver.py)
        rc, out = broker.wifi_driver_swap(op["id"], "restore")
        if rc:
            raise PTError("msg.restore_failed", "wifi driver: " + out[-100:])
    elif k == "wpa_net":
        if os.path.exists(op["ctrl"]):
            with Ctrl(op["ctrl"]) as c:
                c.cmd("REMOVE_NETWORK %s" % op["id"])
                for i in op.get("reenable", []):
                    c.cmd("ENABLE_NETWORK %s" % i)
                if op.get("reenable"):
                    c.cmd("RECONNECT")
    elif k == "kill":
        pid = op["pid"]
        if pid_alive(pid, op.get("name")):
            os.kill(pid, signal.SIGTERM)
            for _ in range(30):
                if not pid_alive(pid, op.get("name")):
                    break
                time.sleep(0.1)
            if pid_alive(pid, op.get("name")):
                os.kill(pid, signal.SIGKILL)
    elif k == "rm":
        try:
            os.unlink(op["path"])
        except FileNotFoundError:
            pass
        except IsADirectoryError:
            shutil.rmtree(op["path"], ignore_errors=True)
    elif k == "iw_del":
        if iface_exists(op["iface"]):
            rc, out = broker.iface_del(op["iface"])
            if rc:
                raise PTError("msg.internal", "iw del: " + out[:100])
    elif k == "netmgr":
        _restore_wifi_orig(op.get("orig"), force_up=True)
        if broker.which("nmcli"):
            rc, out = broker.nm_device_set_managed(op["iface"], True)
            if rc and not broker.NM_NOT_RUNNING_RE.search(out or ""):
                ptlog.log("netmgr restore %s: %s" % (op["iface"], (out or "")[:80]))
        if iface_exists(op["iface"]):
            broker.link_set(op["iface"], True)
    elif k == "wifi_opt":
        failed = broker.restore_optimizations(op["iface"], op["prev"]) if iface_exists(op["iface"]) else []
        if failed:
            raise PTError("msg.restore_failed", "profile: " + ",".join(failed))
    elif k == "wpa_bgscan":
        if os.path.exists(op["ctrl"]):
            with Ctrl(op["ctrl"]) as c:
                c.cmd('SET_NETWORK %d bgscan "%s"' % (int(op["id"]), op["prev"]))
    elif k == "wpa_sta":                 # station networks disabled so hostapd could use the interface
        if os.path.exists(op["ctrl"]):
            with Ctrl(op["ctrl"]) as c:
                for i in op.get("reenable", []):
                    c.cmd("ENABLE_NETWORK %s" % i)
                c.cmd("RECONNECT")
    elif k == "iface_managed":           # hostapd used the station interface itself
        _restore_wifi_orig(op.get("orig"), force_up=False)
        if iface_exists(op["iface"]):
            broker.iface_set_managed(op["iface"])
            broker.link_set(op["iface"], True)
    elif k == "nm_ap":                   # NetworkManager AP/station connection of ours + previous Wi-Fi
        broker.nm_conn("down", op["ssid"])
        rc, out = broker.nm_conn("delete", op["ssid"])
        if rc and broker.NM_NOT_RUNNING_RE.search(out or ""):
            # shutdown: NetworkManager went away before us. Not an error: the profile (autoconnect off) is
            # deleted by cleanup_stale_nm_profiles() at the next start.
            defer_nm_cleanup(op["ssid"])
            ptlog.log("nm_ap: NetworkManager is not running; deleting %s deferred to the next start" % op["ssid"])
            return
        if rc and not re.search(r"not found|unknown|no such|does not exist", out, re.I):
            raise PTError("msg.restore_failed", "nmcli delete: " + out[:80])
        _restore_wifi_orig(op.get("orig"))
        if op.get("prev"):
            broker.nm_conn("up", op["prev"])             # best effort: the user's own Wi-Fi comes back
    elif k == "cm_tether":
        broker.cm_tether(False)            # fails harmlessly when tethering never came up
        if op.get("prev"):
            broker.cm_connect(op["prev"])
    elif k == "cm_join":
        if op.get("service"):
            broker.cm_disconnect(op["service"])
        broker.cm_unprovision(op["ssid"])
        if op.get("prev"):
            broker.cm_connect(op["prev"])
    elif k == "usb_role":                # role switch (receive/transmit): put the original role back
        if op.get("prev"):
            rc, out = broker.usb_role_write(op["path"], op["prev"])
            if rc:
                raise PTError("msg.restore_failed", "usb role: " + out[:80])
    elif k == "wifi_radio":              # the radio was off when Wi-Fi was selected: off again
        # Never leave Wi-Fi off unless the user turned it off in the Wi-Fi section on purpose
        # (standalone prepare_wifi + undo_all without a launch baseline still restores as journaled).
        import wifi_state
        b = wifi_state.load()
        if b is not None and not wifi_state.user_radio_off() and (b.get("overrides") or {}).get("radio") is not False:
            ptlog.log("wifi_radio undo: keeping Wi-Fi on (not turned off by the user)")
            return
        t = op.get("tool")
        if t == "connman":
            broker.cm_disable_wifi()
        elif t == "nmcli":
            broker.nm_radio(False)
        elif t == "rfkill":
            broker.rfkill_wifi(True)
    elif k == "wifi_orig":               # original rfkill + NM radio + device-managed state captured before Wi-Fi use
        _restore_wifi_orig(op)
    elif k == "wifi_assoc":              # the network the console was on when Wi-Fi was selected: back on it
        _restore_wifi_orig(op.get("orig"))
        t = op.get("tool")
        if t == "connman":
            broker.cm_connect(op["ref"])
        elif t == "nmcli":
            broker.nm_conn("up", op["ref"])
        elif t == "iwd":
            broker.iwd_reconnect(op["iface"], op["ref"])
        elif t == "wpa" and op.get("ctrl") and os.path.exists(op["ctrl"]):
            with Ctrl(op["ctrl"]) as c:
                c.cmd("RECONNECT")
    elif k == "regdomain":               # Wi-Fi country set for a 5 GHz room (wifi_country.py): domain back
        prev = op.get("prev")
        prev = prev if isinstance(prev, str) and re.fullmatch(r"[A-Z]{2}|00", prev) else "00"
        rc, out = broker.reg_set(prev)
        if rc:
            raise PTError("msg.restore_failed", "iw reg set %s: %s" % (prev, (out or "")[:80]))
    elif k == "cm_wifi":                 # ConnMan's Wi-Fi was switched off for an exclusive access point: back on
        broker.cm_enable_wifi()
    elif k == "configfs_mount":          # we mounted configfs ourselves: unmount it (not when a gadget is kept)
        broker.configfs_umount(op["path"])
    elif k == "mulink_ffs":              # our FunctionFS gadget of the muOS-protocol link
        import net_mulink
        net_mulink.release_device(op["gadget"], op["mnt"], op.get("mnt2"))
    elif k == "proc_cont":               # muOS usb_gadgetd was paused (SIGSTOP): resume it
        if op["pid"] in broker.find_procs(op["name"]):
            broker.proc_signal(op["pid"], op["name"], "CONT")
    elif k == "udc_foreign":             # another gadget (muOS) lost the controller: give it back
        broker.usb_udc_write(op["ours"], "")
        rc, out = broker.usb_udc_write(op["gadget"], op["udc"])
        if rc:
            raise PTError("msg.restore_failed", "udc rebind: " + out[:80])
    elif k == "iwd_ap":
        rc, out = broker.iwd_ap_stop(op["iface"])
        if rc:
            raise PTError("msg.restore_failed", "iwctl Mode station: " + out[:80])
        if op.get("prev"):
            broker.iwd_reconnect(op["iface"], op["prev"])
    elif k == "iwd_join":
        broker.iwd_disconnect(op["iface"])
        broker.iwd_forget(op["ssid"])
        if op.get("prev"):
            broker.iwd_reconnect(op["iface"], op["prev"])
    else:
        raise PTError("msg.internal", "unknown journal op " + k)


def netmgr_pause(journal, iface):
    """Ask NetworkManager (only if present and managing iface) to leave iface alone.

    ConnMan (ROCKNIX/Knulli/AmberELEC) has no runtime per-interface unmanage command; we do
    not edit its config (assumed, unverified: it ignores interfaces it did not create).
    """
    out = broker.netmgr_list()
    if out is None:
        return False
    for line in out.splitlines():
        parts = line.split(":")
        if parts[0] == iface and len(parts) > 1 and parts[1] != "unmanaged":
            orig = capture_wifi_orig(iface)
            orig["iface"] = iface
            orig["nm_managed"] = True
            journal.add("netmgr", manager="networkmanager", iface=iface, orig=orig)
            if broker.netmgr_set_managed(iface, False):
                return True
            journal.ops.pop()
            journal._save()
            return False
    return False


# ---------------------------------------------------------------- IP helpers
def assign_ip(journal, iface, local, bring_up=True, network=None, exclusive=False):
    """Add local/24 to iface (journaled). Refuses on route conflict (fail closed).

    exclusive=True (USB): refuse when the interface already carries any other IPv4 address,
    so addresses configured by the firmware itself (e.g. a native device-link) stay untouched.
    """
    network = network or contract.NETWORK
    try:
        routes = broker.routes()
    except broker.BrokerError as e:
        raise PTError("msg.route_conflict", e.detail)
    if contract.route_conflicts(routes, iface, network):
        raise PTError("msg.route_conflict", str(network))
    if exclusive:
        foreign = [a for a in broker.iface_ipv4s(iface) if a != local]
        if foreign:
            raise PTError("msg.route_conflict", "%s already has %s (left untouched)" % (iface, foreign[0]))
    try:
        if bring_up:
            rc, out = broker.link_set(iface, True)
            if rc:
                raise PTError("msg.internal", "ip link up: " + out[:100])
        cidr = "%s/%d" % (local, contract.PREFIX_LEN)
        journal.add("ip_addr", iface=iface, cidr=cidr)
        rc, out = broker.set_ip(iface, cidr)
    except broker.BrokerError as e:
        raise PTError(e.key, e.detail)
    if rc and "File exists" not in out:
        raise PTError("msg.internal", "ip addr add: " + out[:100])
    return cidr


def validate_route(iface, local, peer):
    try:
        lines = (broker.route_get(peer, iface) if peer.startswith("169.254.")
                 else broker.route_get(peer)).splitlines()
    except broker.BrokerError as e:
        raise PTError("msg.route_conflict", e.detail)
    f = lines[0].split() if lines else []
    if "dev" not in f or "src" not in f or f[f.index("dev") + 1] != iface or f[f.index("src") + 1] != local:
        raise PTError("msg.route_conflict", "route to peer not via " + iface)


def bind_device(sock, iface):
    """Best effort SO_BINDTODEVICE (needs root): keeps a socket on the session interface."""
    if not iface or not hasattr(socket, "SO_BINDTODEVICE"):
        return False
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode())
        return True
    except OSError:
        return False


def default_route_iface():
    path = os.environ.get("PT_PROC_NET_ROUTE") or "/proc/net/route"
    try:
        with open(path) as f:
            for line in f.read().splitlines()[1:]:
                p = line.split()
                if len(p) > 3 and p[1] == "00000000" and int(p[3], 16) & 2:
                    return p[0]
    except (OSError, ValueError):
        pass
    return None


def lan_local_ip():
    """Our address on the default route (no packet is sent by UDP connect)."""
    if os.environ.get("PT_LAN_LOCAL_IP"):
        return os.environ["PT_LAN_LOCAL_IP"]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


# ---------------------------------------------------------------- stale NetworkManager profiles
def _nm_deferred_path():
    return spath("nm_deferred.json")


def defer_nm_cleanup(ssid):
    try:
        d = read_json(_nm_deferred_path())
        lst = d.get("ssids", []) if isinstance(d, dict) else []
        if ssid not in lst:
            lst.append(ssid)
        ensure_state_dir()
        write_json_atomic(_nm_deferred_path(), {"ssids": lst}, 0o600)
    except (OSError, ValueError, TypeError):
        pass


def cleanup_stale_nm_profiles(log=None):
    """At start (no session of ours running): delete NetworkManager Wi-Fi profiles PixelTether created
    (PixelTether-* names, autoconnect off) that an interrupted undo left behind, e.g. when NetworkManager
    stopped before us at shutdown. Returns the deleted names. Never touches any other profile."""
    log = log or ptlog.log
    try:
        names = broker.nm_our_profiles()
    except Exception:
        ptlog.log_exc("nm stale profiles")
        return []
    if names is None:                     # NetworkManager not running: try again next time
        return []
    done = []
    for n in names:
        try:
            rc, out = broker.nm_conn("delete", n)
        except broker.BrokerError as e:
            log("stale NetworkManager profile %s: not deleted (%s)" % (n, e))
            continue
        if rc:
            log("stale NetworkManager profile %s: delete failed: %s" % (n, (out or "")[:80]))
        else:
            done.append(n)
            log("deleted stale NetworkManager profile %s (left by an interrupted session)" % n)
    try:
        os.unlink(_nm_deferred_path())
    except OSError:
        pass
    return done


# ---------------------------------------------------------------- capabilities
def detect_caps():
    notes = []
    root, sudo = is_root(), False
    if not root:
        sudo = sudo_ok()
        if not sudo:
            notes.append("msg.no_root")
    else:
        sudo = sudo_ok() if not os.environ.get("PT_NO_SUDO") else False
    import net_wfd  # local: avoid import cycle
    import net_usb as _nu
    try:
        adapters = _nu.wifi_adapters()
    except Exception:
        ptlog.log_exc("wifi_adapters")
        adapters = None
    if adapters == []:
        alt = net_wfd._wifi_iface()            # the Wi-Fi tools see one sysfs did not show (e.g. no wireless/ dir)
        if alt:
            adapters = [{"iface": alt, "driver": None, "usb_dev": None, "usb_id": None}]
    if adapters:
        ptlog.log("wifi adapters: %s" % ", ".join("%s (driver %s%s)" % (a["iface"], a["driver"] or "?",
                  ", USB %s at %s" % (a["usb_id"], a["usb_dev"]) if a["usb_dev"] else "") for a in adapters))
    if adapters == []:
        notes.append("msg.no_wifi_adapter")    # R36S: no built-in Wi-Fi, a USB adapter goes in the OTG port
    try:
        otg_dongles = [d[0] for d in _nu.otg_wifi_dongles()]
    except Exception:
        otg_dongles = []
    wfd_mode = net_wfd.wifi_direct_mode()      # "p2p" or an access-point fallback keeps Wi-Fi Direct on offer
    p2p = wfd_mode != "none"
    if not p2p and adapters != []:           # (no adapter at all: msg.no_wifi_adapter says it)
        notes.append("msg.p2p_unsupported")
    softap = bool(which("iw") and (which("hostapd") or which("wpa_supplicant")))
    if wfd_mode == "join-only":                # every AP backend failed here: it can join, not create
        softap = False
        notes.append("msg.wifi_ap_unsupported")
    from net_usb import gadget_possible, host_net_capable  # local: avoid import cycle
    gadget, hostnet = gadget_possible(), host_net_capable()   # a UDC hidden by the host role still counts
    import net_muos
    try:
        muos_link = net_muos.caps()
    except Exception:
        ptlog.log_exc("usb_muos_link")
        muos_link = {"available": False, "enabled": False, "cable": None, "iface": None}
    if not gadget and not hostnet and not muos_link["available"]:
        notes.append("msg.usb_unsupported")
    lan = default_route_iface() is not None
    if not lan:
        notes.append("msg.no_lan")
    import net_name
    caps = {"device_name": net_name.device_name(), "root": root, "sudo": sudo, "wifi_p2p": p2p, "wifi_direct_mode": wfd_mode,
            "softap": softap, "usb_gadget": gadget,
            "usb_host_net": hostnet, "usb_muos_link": muos_link, "lan": lan, "firmware": firmware_id(), "notes": notes,
            "wifi_adapter": None if adapters is None else bool(adapters), "otg_wifi_dongle": otg_dongles}
    try:
        import board
        caps["board"] = board.info()            # R36S family: cable / Wi-Fi advice
    except Exception:
        ptlog.log_exc("board")
        caps["board"] = {"r36s": False, "why": "error"}
    try:
        import net_usb
        caps["usb_roles"] = net_usb.usb_roles()
    except Exception:
        ptlog.log_exc("usb_roles")
        caps["usb_roles"] = {"receive": False, "transmit": False, "how": None}
    try:
        import net_mulink
        caps["usb_mulink"] = net_mulink.caps()
    except Exception:
        ptlog.log_exc("usb_mulink")
        caps["usb_mulink"] = {"device": False, "host": False, "missing": ["error"]}
    try:
        import net_usbrelay
        caps["usb_relay"] = net_usbrelay.caps()
    except Exception:
        ptlog.log_exc("usb_relay")
        caps["usb_relay"] = {"device": False, "host": False, "missing": ["error"]}
    try:
        caps["usb_power"] = net_usb.usb_power()
    except Exception:
        ptlog.log_exc("usb_power")
        caps["usb_power"] = {"vbus_out": None, "power_in": None, "out_source": None, "in_source": None,
                             "in_otg_specific": False, "role": None}
    ptlog.log("caps: %s" % caps)
    return caps


# ---------------------------------------------------------------- status file
STATES = ("idle", "searching", "connecting", "pairing", "waiting_usb", "connected", "error")


def blank_status():
    import net_name
    return {"version": 1, "device_name": net_name.device_name(), "state": "idle", "transport": None, "role": None, "iface": None,
            "local_ip": None, "peer_ip": None, "peer_name": None, "since": None, "rtt_ms": None,
            "jitter_ms": None, "loss_pct": None, "rom_share": True, "message": None,
            "daemon_pid": None, "updated": time.time(),
            # v0.7 (contract sections 2 and 3)
            "usb_via": None, "usb_power": None, "usb_warning": None, "usb_hint": None, "usb_attach": None, "usb_detected": None, "usb_detect_why": None, "peer_kind": None, "paired": False, "pair_code": None, "profile": "normal", "qos": False, "room_band": None, "room_band_note": None,
            "protection": {"applied": False, "suspended": [], "refused": []},
            "pair": {"state": "none", "code": None, "local_confirmed": False, "authenticated": False,
                     "seconds_left": None, "error": None, "peer_confirmed": False, "peer_name": None}}


def rom_share_flag():
    try:
        with open(spath("rom_share")) as f:
            return f.read().strip() == "1"
    except OSError:
        return False


def set_rom_share(on):
    ensure_state_dir()
    p = spath("rom_share")
    if on:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("1")
        _chown(p)
    else:
        try:
            os.unlink(p)
        except OSError:
            pass


class Status:
    def __init__(self, initial=None):
        self.d = blank_status()
        if initial:
            self.d.update(initial)
        self.last = 0.0
        self.dirty = True

    def set(self, **kw):
        for k, v in kw.items():
            if self.d.get(k) != v:
                self.d[k] = v
                self.dirty = True

    def flush(self, force=False, period=1.0):
        now = time.time()
        rs = rom_share_flag()
        if rs != self.d["rom_share"]:
            self.d["rom_share"] = rs
            self.dirty = True
        if not (force or self.dirty or now - self.last >= period):
            return
        self.d["updated"] = now
        ensure_state_dir()
        write_json_atomic(status_path(), self.d, 0o644)
        self.last, self.dirty = now, False


def session_path():
    """session.json lives next to status.json (the cores read both from the same directory)."""
    return os.path.join(os.path.dirname(status_path()), "session.json")


def write_session(session_id, key_hex):
    """{"session_id", "session_key"} on one line: tmp created O_CREAT|O_EXCL 0600, fsync, rename,
    owned by the uid/gid that launched the app (SUDO_UID/SUDO_GID under root, else ourselves)."""
    path = session_path()
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    tmp = "%s.tmp%d" % (path, os.getpid())
    try:
        os.unlink(tmp)
    except OSError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps({"session_id": session_id, "session_key": key_hex}) + "\n")
            f.flush()
            os.fsync(f.fileno())
            o = _owner()
            if o:
                try:
                    os.fchown(f.fileno(), o[0], o[1])
                except OSError:
                    pass
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def remove_session():
    try:
        os.unlink(session_path())
    except OSError:
        pass


def scrub_status():
    """Remove session secrets left behind by a dead daemon."""
    remove_session()


def read_status():
    d = blank_status()
    d.update(read_json(status_path(), {}) or {})
    return d


class Ctx:
    """What a transport needs from the daemon (also used standalone by ptctl scan)."""

    def __init__(self, journal, status=None, cancelled=None, log=None, echo=None):
        self.journal = journal
        self._status = status
        self._cancelled = cancelled or (lambda: False)
        self._log = log or (lambda m: None)
        self.echo = echo  # object with open(ip) and probe(ip, timeout) set by linkd

    def status(self, **kw):
        if self._status is not None:
            self._status.set(**kw)
            self._status.flush()

    def cancelled(self):
        return self._cancelled()

    def check(self):
        if self._cancelled():
            raise Cancelled()
        if self._status is not None:
            self._status.flush()   # liveness: refreshed about once a second while searching

    def log(self, m):
        self._log(m)

    def sleep(self, secs):
        """Cancellable sleep in small slices (no busy loop)."""
        end = time.monotonic() + secs
        while True:
            self.check()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.25, left))
