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
    managed = [w["name"] for w in broker.list_interfaces()["wifi"] if w["type"] == "managed"]
    if len(managed) > 1:          # several radios (`iw dev` lists phy#1 first): the one in use, else wlan0 first

        def in_use(n):
            try:
                return bool(broker.link_info(n).get("freq_mhz") or broker.iface_ipv4s(n))
            except broker.BrokerError:
                return False
        managed = sorted(managed, key=lambda n: (not in_use(n), n))
    return managed[0] if managed else None


def second_ap_iface(base):
    """A REAL second Wi-Fi interface on ANOTHER radio (e.g. RG35XX-H rtl8821cs: phy0/wlan0 + phy1/wlan1) whose
    wiphy lists AP, in managed mode, not associated and without an IPv4 address: the AP goes there and the
    station interface keeps the home network. No `iw interface add` is needed. None when there is none."""
    try:
        devs = broker.iw_dev_phys()
        modes = broker.iw_wiphys()
    except broker.BrokerError:
        return None
    phy_of = {d["name"]: d["phy"] for d in devs}
    for d in devs:
        n = d["name"]
        if n == base or d["type"] != "managed" or not d["phy"] or d["phy"] == phy_of.get(base):
            continue
        if "AP" not in modes.get(d["phy"], set()) or not nc.IFACE_RE.fullmatch(n) or n == AP_IFACE:
            continue
        try:
            if broker.iface_ipv4s(n) or broker.link_info(n).get("freq_mhz"):
                continue
        except broker.BrokerError:
            continue
        return n
    return None


def softap_possible():
    return bool(nc.which("iw") and (nc.which("hostapd") or nc.which("wpa_supplicant")))


def _write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    nc._chown(path)


def ap_exists(ssid):
    """`iw dev` shows an interface of type AP with our SSID."""
    return any(a["ssid"] == ssid for a in broker.iw_aps())


def verify_ap(ctx, ssid, tether=False, seconds=None):
    """After ANY AP backend reported success: the access point must really exist (an interface of type AP
    with our SSID in `iw dev`, or ConnMan's Tethering property True) within ~8 s; otherwise
    msg.softap_unsupported and the caller undoes the attempt and tries the next backend. Without `iw`
    (and no tether property) the AP cannot be verified and is accepted."""
    have_iw = bool(nc.which("iw"))
    if not have_iw and not tether:
        return
    end = time.monotonic() + (seconds if seconds is not None else float(os.environ.get("PT_AP_VERIFY_WAIT", 8)))
    while True:
        if tether and broker.cm_tethering():
            return
        if have_iw and ap_exists(ssid):
            return
        if time.monotonic() >= end:
            raise PTError("msg.softap_unsupported", "no access point named %s appeared (iw dev shows none)" % ssid)
        ctx.sleep(0.5)


def _start_ap(ctx, iface, ssid, pw, band, prefer=None):
    """Try to start an AP process on iface; returns pid or None. prefer: "hostapd" | "wpa_supplicant"
    (default: hostapd when present, else wpa_supplicant)."""
    conf = nc.spath("ap.conf")
    pidf = nc.spath("ap.pid")
    use_hostapd = bool(nc.which("hostapd")) and prefer != "wpa_supplicant"
    if (prefer == "hostapd" and not use_hostapd) or (not use_hostapd and not nc.which("wpa_supplicant")):
        return None
    ctx.journal.add("rm", path=conf)
    ctx.journal.add("rm", path=pidf)
    if use_hostapd:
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


def _take_station_iface(ctx, base, engine="hostapd"):
    """No STA+AP concurrency: use the station interface itself (opt-in, Wi-Fi Direct fallback). The
    user's Wi-Fi is lost meanwhile; every step is journaled so disconnect restores it: ConnMan's Wi-Fi
    switched on again, station networks re-enabled + RECONNECT, interface type back to managed,
    NetworkManager managing it again. engine "hostapd" needs the hostapd binary; "wpa_supplicant" needs
    the binary and an AP entry in `iw list` "Supported interface modes"."""
    if engine == "hostapd" and not nc.which("hostapd"):
        raise PTError("msg.softap_unsupported", "AP on the station interface needs hostapd")
    if engine == "wpa_supplicant":
        if not nc.which("wpa_supplicant"):
            raise PTError("msg.softap_unsupported", "wpa_supplicant not found")
        if not broker.iw_supports_ap():           # out-of-tree drivers often list none: try, verify_ap decides
            ptlog.log("iw list shows no AP mode: trying the wpa_supplicant AP anyway (verified afterwards)")
    connman = broker.cm_wifi_present()
    if connman:                       # ConnMan owns wlan0: switch its Wi-Fi off (journaled), back on at restore
        ctx.journal.add("cm_wifi")
        rc, out = broker.cm_disable_wifi()
        if rc:
            raise PTError("msg.softap_unsupported", "connmanctl disable wifi: " + out[:80])
    ctrl = None if connman else nc.find_sta_ctrl()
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
    orig = nc.capture_wifi_orig(base)
    nc.netmgr_pause(ctx.journal, base)
    ctx.journal.add("iface_managed", iface=base, orig=orig)
    broker.link_set(base, False)
    return base


def setup_host(ctx, ssid, pw, allow_main=False, engine=None, virtual=True):
    """engine: None (hostapd when present, else wpa_supplicant) | "hostapd" | "wpa_supplicant".
    virtual=False skips the second interface and takes the station interface directly. 2.4 GHz channel 6
    is tried first (every handheld radio has it), 5 GHz channel 36 second, and only when broker.band5_allowed()
    (a country is set and channel 36 is not no-IR: never with the world domain 00)."""
    _check(ssid, pw)
    if not softap_possible():
        raise PTError("msg.softap_unsupported", "need iw + hostapd or wpa_supplicant")
    base = _station_iface()
    if not base:
        raise PTError("msg.softap_unsupported", "no wireless interface")
    ctx.status(state="connecting", message="msg.connecting")
    orig = nc.capture_wifi_orig(base)
    if orig.get("rfkill_blocked") is False or orig.get("nm_radio") is True or orig.get("nm_managed") is True:
        ctx.journal.add("wifi_orig", **orig)
    creds = nc.spath("hotspot.json")
    ctx.journal.add("rm", path=creds)
    _write_private(creds, '{"ssid": "%s", "passphrase": "%s"}' % (ssid, pw))
    ap_if = AP_IFACE
    second = second_ap_iface(base)
    if second:                                       # another radio: no virtual iface, station untouched
        ptlog.log("AP on the second Wi-Fi interface %s (%s keeps its network)" % (second, base))
        nc.netmgr_pause(ctx.journal, second)
        ap_if, virtual = second, None
    elif virtual and broker.iw_ap_concurrency() is False:      # iw list: no AP + managed combination
        if not allow_main:
            raise PTError("msg.softap_unsupported", "no concurrent AP interface: iw list has no AP+managed "
                          "interface combination")
        virtual = False
    if virtual is None:
        pass
    elif virtual:
        ctx.journal.add("iw_del", iface=AP_IFACE)
        rc, out = broker.iface_add_ap(base, AP_IFACE)
        if rc:
            if not allow_main:
                raise PTError("msg.softap_unsupported", "no concurrent AP interface: " + out[:80])
            ap_if = _take_station_iface(ctx, base, engine or "hostapd")
        else:
            nc.netmgr_pause(ctx.journal, AP_IFACE)
    else:
        ap_if = _take_station_iface(ctx, base, engine or "hostapd")
    want5 = getattr(ctx, "band_wish", None) == "5"
    ok5 = False
    if want5:
        import wifi_country
        phy = wifi_country.phy_of(ap_if)
        fix = wifi_country.ensure_for_room(ctx.journal, phy, ptlog.log, scan_iface=base)   # 00: country back
        info = broker.band5_room(phy=phy)
        ok5 = 36 in info["channels"]                     # channel 36: usable, not no-IR / DFS, real country
        why = None if ok5 else (wifi_country.room_reason(fix, info) or "region")
        ctx.room_band_note = why
        ptlog.log("wifi room: 5 GHz check on %s (%s): regdomain %s -> %s, country %s (%s), %s"
                  % (ap_if, phy or "phy ?", fix["before"], fix["after"], fix["country"] or "-",
                     fix["source"] or "none", "channel 36" if ok5 else "%s (%s)" % (why, info.get("detail"))))
    pid, band = None, None
    if want5 and ok5:                                    # Diagnostics > Wi-Fi band = 5 GHz: tried first
        pid = _start_ap(ctx, ap_if, ssid, pw, 5, engine)
        band = "5" if pid else None
        if not pid:
            ptlog.log("5 GHz room did not start: falling back to 2.4 GHz")
    if not pid:
        pid = _start_ap(ctx, ap_if, ssid, pw, 2, engine)
        band = "2.4" if pid else None
    if not pid and not want5 and broker.band5_allowed() is True:   # never on 5 GHz with country 00 / no-IR
        pid = _start_ap(ctx, ap_if, ssid, pw, 5, engine)
        band = "5" if pid else None
    ctx.room_band = band
    if not pid:
        raise PTError("msg.softap_unsupported", "AP process did not start")
    verify_ap(ctx, ssid)               # the AP must really exist before an address goes anywhere
    ctx.journal.add("link_down", iface=ap_if)
    nc.assign_ip(ctx.journal, ap_if, contract.HOST)
    return {"transport": "hotspot", "role": "host", "iface": ap_if, "local_ip": contract.HOST,
            "peer_ip": contract.GUEST, "peer_name": None, "extra": {"ssid": ssid}}


def scan_ssids(wait=4.0):
    """SSIDs starting with PixelTether- seen by the station supplicant."""
    return [s for s, _f in scan_rooms(wait)]


def scan_rooms(wait=4.0, include_phone=False):
    """[(ssid, MHz or None)] of room SSIDs seen by the station supplicant (SCAN_RESULTS column 2)."""
    ctrl = nc.find_sta_ctrl()
    if not ctrl:
        raise PTError("msg.softap_unsupported", "no station supplicant")
    with Ctrl(ctrl) as c:
        c.cmd("SCAN")
        time.sleep(wait)
        out = c.cmd("SCAN_RESULTS")
    prefixes = (contract.P2P_NAME_PREFIX, contract.PHONE_PREFIX) if include_phone else (contract.P2P_NAME_PREFIX,)
    found, seen = [], set()
    for line in out.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) >= 5 and cols[4].startswith(prefixes) and cols[4] not in seen:
            seen.add(cols[4])
            found.append((cols[4], int(cols[1]) if cols[1].isdigit() else None))
    return found


def _own_station(ctx):
    """v0.8.4: no station supplicant runs (muOS): start our own on the station interface, private control
    directory under the state dir, journaled (killed and its files removed on any exit). Driver nl80211,
    else wext (out-of-tree Realtek drivers). Returns its control socket path."""
    if not nc.which("wpa_supplicant"):
        raise PTError("msg.peer_not_found", "no station supplicant and no wpa_supplicant binary")
    iface = _station_iface()
    if not iface:
        raise PTError("msg.peer_not_found", "no wireless interface")
    cdir, conf, pidf = nc.spath("sta"), nc.spath("sta.conf"), nc.spath("sta.pid")
    ctx.journal.add("rm", path=conf)
    ctx.journal.add("rm", path=pidf)
    _write_private(conf, "ctrl_interface=%s\nupdate_config=0\n" % cdir)
    rc, out = broker.start_sta_supplicant(iface, conf, pidf)
    if rc:
        raise PTError("msg.peer_not_found", "wpa_supplicant (station): " + (out or "")[:100])
    path = os.path.join(cdir, iface)
    end = time.monotonic() + 6
    pid = None
    while time.monotonic() < end:
        try:
            pid = int(open(pidf).read().strip())
        except (OSError, ValueError):
            pid = None
        if pid and os.path.exists(path):
            break
        ctx.sleep(0.3)
    if pid:
        ctx.journal.add("kill", pid=pid, name="wpa_supplicant")
    if not pid or not os.path.exists(path):
        raise PTError("msg.peer_not_found", "own station supplicant did not come up on %s" % iface)
    ptlog.log("join: own station wpa_supplicant on %s (pid %d)" % (iface, pid))
    return path


def pause_muos_keepalive(ctx):
    """muOS 2606 runs a network keepalive (script/web/keepalive.sh, started when its Wi-Fi connects): every 20 s it
    checks the link and after 3 failed checks reconnects the user's saved profile, restarting wpa_supplicant. Field,
    RG34XXSP: 64 s after joining a phone room the supplicant was replaced and the console was back off the room,
    every game. While PixelTether's Wi-Fi link is up the keepalive is paused (SIGSTOP, never killed, no muOS file
    touched); the journal resumes it (SIGCONT) when the link ends, also after a crash (next start undoes the journal)."""
    if not broker.muos_net_present():
        return
    for pid in broker.find_procs("muos_keepalive"):
        ctx.journal.add("proc_cont", pid=pid, name="muos_keepalive")
        rc, out = broker.proc_signal(pid, "muos_keepalive", "STOP")
        ctx.log("muOS network keepalive (pid %d) paused while linked%s" % (pid, "" if rc == 0 else ": " + out[:60]))


def setup_guest(ctx, ssid, pw, assign=True):
    _check(ssid, pw)
    ctrl = nc.find_sta_ctrl() or _own_station(ctx)
    iface = nc.ctrl_iface(ctrl)
    ctx.status(state="connecting", message="msg.connecting")
    orig = nc.capture_wifi_orig(iface)
    if orig.get("rfkill_blocked") is False or orig.get("nm_radio") is True or orig.get("nm_managed") is True:
        ctx.journal.add("wifi_orig", **orig)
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
    pause_muos_keepalive(ctx)
    if not assign:
        return {"transport": "hotspot", "role": "guest", "iface": iface, "local_ip": None,
                "peer_ip": None, "peer_name": ssid, "extra": {"ssid": ssid}}
    nc.assign_ip(ctx.journal, iface, contract.GUEST, bring_up=False)
    nc.validate_route(iface, contract.GUEST, contract.HOST)
    return {"transport": "hotspot", "role": "guest", "iface": iface, "local_ip": contract.GUEST,
            "peer_ip": contract.HOST, "peer_name": ssid, "extra": {"ssid": ssid}}
