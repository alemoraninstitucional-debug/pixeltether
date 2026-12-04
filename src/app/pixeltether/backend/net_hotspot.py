"""Local hotspot fallback for consoles whose Wi-Fi driver lacks P2P.

Host : creates a SECOND (virtual) AP interface `ptap0` with `iw dev <sta> interface add ...
       type __ap` (needs a driver supporting STA+AP concurrency) and runs hostapd, or a
       temporary wpa_supplicant in AP mode (mode=2), on it. We never take over the station
       interface the user is connected with: if the virtual interface cannot be created the
       result is msg.softap_unsupported.
Guest: adds a TEMPORARY network to the station supplicant through its control socket
       (ADD_NETWORK/SELECT_NETWORK, never SAVE_CONFIG) and removes it on disconnect, then
       re-enables the networks that were enabled before.
Credentials: random WPA2 passphrase (secrets), stored only in /tmp/pixeltether/hotspot.json
(mode 0600, removed on disconnect). No default passwords.
"""
import os
import re
import secrets
import time

import broker
import contract
import net_common as nc
import ptlog
from net_common import Ctrl, PTError

AP_IFACE = "ptap0"
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alike characters, easy on a D-pad
SAFE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")


def new_credentials():
    ssid = contract.P2P_NAME_PREFIX + "".join(secrets.choice(ALPHABET) for _ in range(4))
    return ssid, "".join(secrets.choice(ALPHABET) for _ in range(10))


def _check(ssid, pw):
    ptlog.add_secret(pw)
    if not SAFE.fullmatch(ssid or "") or not (8 <= len(pw or "") <= 63) or not re.fullmatch(r"[A-Za-z0-9_.-]+", pw):
        raise PTError("msg.bad_args", "ssid/passphrase characters")


def _station_iface():
    ctrl = nc.find_sta_ctrl()
    if ctrl:
        return nc.ctrl_iface(ctrl)
    for w in broker.list_interfaces()["wifi"]:
        if w["type"] == "managed":
            return w["name"]
    return None


def softap_possible():
    return bool(nc.which("iw") and (nc.which("hostapd") or nc.which("wpa_supplicant")))


def _write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    nc._chown(path)


def _start_ap(ctx, iface, ssid, pw, band):
    """Try to start an AP process on iface; returns pid or None."""
    conf = nc.spath("ap.conf")
    pidf = nc.spath("ap.pid")
    ctx.journal.add("rm", path=conf)
    ctx.journal.add("rm", path=pidf)
    if nc.which("hostapd"):
        hw, chan = ("a", 36) if band == 5 else ("g", 6)
        _write_private(conf, "interface=%s\ndriver=nl80211\nssid=%s\nhw_mode=%s\nchannel=%d\n"
                       "wpa=2\nwpa_key_mgmt=WPA-PSK\nrsn_pairwise=CCMP\nwpa_passphrase=%s\n"
                       "ieee80211n=1\nmacaddr_acl=0\n" % (iface, ssid, hw, chan, pw))
        run_ap = lambda: broker.start_hostapd(conf, pidf)
        name = "hostapd"
    else:
        freq = 5180 if band == 5 else 2437
        _write_private(conf, 'network={\n mode=2\n ssid="%s"\n key_mgmt=WPA-PSK\n psk="%s"\n'
                       ' proto=RSN\n pairwise=CCMP\n frequency=%d\n}\n' % (ssid, pw, freq))
        run_ap = lambda: broker.start_ap_supplicant(iface, conf, pidf)
        name = "wpa_supplicant"
    rc, out = run_ap()
    if rc:
        return None
    ctx.sleep(1.0)
    try:
        pid = int(open(pidf).read().strip())
    except (OSError, ValueError):
        return None
    if not nc.pid_alive(pid):
        return None
    ctx.journal.add("kill", pid=pid, name=name)
    return pid


def _take_station_iface(ctx, base):
    """No STA+AP concurrency: use the station interface itself for hostapd (opt-in, Wi-Fi Direct
    fallback). The user's Wi-Fi is lost meanwhile; every step is journaled so disconnect restores it:
    station networks re-enabled + RECONNECT, interface type back to managed, NetworkManager managing
    it again. Needs hostapd (a second wpa_supplicant on the same interface would clash)."""
    if not nc.which("hostapd"):
        raise PTError("msg.softap_unsupported", "AP on the station interface needs hostapd")
    ctrl = nc.find_sta_ctrl()
    if ctrl:
        with Ctrl(ctrl) as c:
            enabled = []
            for line in c.cmd("LIST_NETWORKS").splitlines()[1:]:
                cols = line.split("\t")
                if cols and cols[0].isdigit() and "[DISABLED]" not in line:
                    enabled.append(int(cols[0]))
            ctx.journal.add("wpa_sta", ctrl=ctrl, reenable=enabled)
            for i in enabled:
                c.cmd("DISABLE_NETWORK %d" % i)
            c.cmd("DISCONNECT")
    nc.netmgr_pause(ctx.journal, base)
    ctx.journal.add("iface_managed", iface=base)
    broker.link_set(base, False)
    return base


def setup_host(ctx, ssid, pw, allow_main=False):
    _check(ssid, pw)
    if not softap_possible():
        raise PTError("msg.softap_unsupported", "need iw + hostapd or wpa_supplicant")
    base = _station_iface()
    if not base:
        raise PTError("msg.softap_unsupported", "no wireless interface")
    ctx.status(state="connecting", message="msg.connecting")
    creds = nc.spath("hotspot.json")
    ctx.journal.add("rm", path=creds)
    _write_private(creds, '{"ssid": "%s", "passphrase": "%s"}' % (ssid, pw))
    ap_if = AP_IFACE
    ctx.journal.add("iw_del", iface=AP_IFACE)
    rc, out = broker.iface_add_ap(base, AP_IFACE)
    if rc:
        if not allow_main:
            raise PTError("msg.softap_unsupported", "no concurrent AP interface: " + out[:80])
        ap_if = _take_station_iface(ctx, base)
    else:
        nc.netmgr_pause(ctx.journal, AP_IFACE)
    pid = _start_ap(ctx, ap_if, ssid, pw, 5) or _start_ap(ctx, ap_if, ssid, pw, 2)
    if not pid:
        raise PTError("msg.softap_unsupported", "AP process did not start")
    ctx.journal.add("link_down", iface=ap_if)
    nc.assign_ip(ctx.journal, ap_if, contract.HOST)
    return {"transport": "hotspot", "role": "host", "iface": ap_if, "local_ip": contract.HOST,
            "peer_ip": contract.GUEST, "peer_name": None, "extra": {"ssid": ssid}}


def scan_ssids(wait=4.0):
    """SSIDs starting with PixelTether- seen by the station supplicant."""
    ctrl = nc.find_sta_ctrl()
    if not ctrl:
        raise PTError("msg.softap_unsupported", "no station supplicant")
    with Ctrl(ctrl) as c:
        c.cmd("SCAN")
        time.sleep(wait)
        out = c.cmd("SCAN_RESULTS")
    found = []
    for line in out.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) >= 5 and cols[4].startswith(contract.P2P_NAME_PREFIX) and cols[4] not in found:
            found.append(cols[4])
    return found


def setup_guest(ctx, ssid, pw):
    _check(ssid, pw)
    ctrl = nc.find_sta_ctrl()
    if not ctrl:
        raise PTError("msg.softap_unsupported", "no station supplicant control socket")
    iface = nc.ctrl_iface(ctrl)
    ctx.status(state="connecting", message="msg.connecting")
    with Ctrl(ctrl) as c:
        before = []
        for line in c.cmd("LIST_NETWORKS").splitlines()[1:]:
            cols = line.split("\t")
            if cols and cols[0].isdigit() and "[DISABLED]" not in line:
                before.append(int(cols[0]))
        nid = c.cmd("ADD_NETWORK").strip()
        if not nid.isdigit():
            raise PTError("msg.softap_unsupported", "ADD_NETWORK: " + nid[:40])
        ctx.journal.add("wpa_net", ctrl=ctrl, id=int(nid), reenable=before)
        c.ok('SET_NETWORK %s ssid "%s"' % (nid, ssid))
        c.ok('SET_NETWORK %s psk "%s"' % (nid, pw))
        c.ok("SET_NETWORK %s key_mgmt WPA-PSK" % nid)
        c.ok("SELECT_NETWORK " + nid)
        end = time.monotonic() + float(os.environ.get("PT_JOIN_TIMEOUT", 30))
        while True:
            ctx.check()
            if "wpa_state=COMPLETED" in c.cmd("STATUS"):
                break
            if time.monotonic() > end:
                raise PTError("msg.peer_not_found", "could not join " + ssid)
            ctx.sleep(0.5)
    nc.assign_ip(ctx.journal, iface, contract.GUEST, bring_up=False)
    nc.validate_route(iface, contract.GUEST, contract.HOST)
    return {"transport": "hotspot", "role": "guest", "iface": iface, "local_ip": contract.GUEST,
            "peer_ip": contract.HOST, "peer_name": ssid, "extra": {"ssid": ssid}}
