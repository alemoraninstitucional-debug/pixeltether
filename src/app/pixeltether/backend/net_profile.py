"""Wi-Fi connection modes (v0.8.2): normal | low_latency ("Optimized", the default) | turbo.

  normal       Wi-Fi power saving off during a Wi-Fi link (see below), nothing else.
  low_latency  "Optimized": power saving off + QoS marking + background scans suspended (bgscan).
  turbo        Optimized + 0.5 s keepalive (the radio kept busy). Uses more battery.
Wi-Fi power saving is turned off for EVERY Wi-Fi link (v0.10.9, the user's choice "every change that makes it
smoother, on every console"): field, RG353V / RG34XXSP (rtl8821cs) in a phone room with power saving on, the room's
data came in bursts about every 100 ms (the radio sleeps between beacons), the console lost half of its screen
refreshes waiting and the game ran at ~41 fps instead of 60; a PC model with 100 ms bursts gave 25 fps. Broker op,
verified, journaled, restored on disconnect or crash recovery. USB links never touch Wi-Fi.
  auto         kept only so an old stored preference still parses: it means low_latency (canonical()).
The UI offers the choice in a popup right after a Wi-Fi link (never for USB) and in Status.

Every setting is: read previous value -> apply -> READ BACK to verify -> journal the previous
value so disconnect / crash recovery restores it. Settings that cannot be applied or verified
are reported, never silently assumed.

Candidate settings
  power_save   `iw dev X set power_save off`, verified with `get power_save`   (broker op)
  bgscan       suspend wpa_supplicant background scans of the CURRENT network
               (SET_NETWORK <id> bgscan ""), verified with GET_NETWORK; only on the station
               interface (LAN over Wi-Fi). Where the supplicant is ConnMan/NM-owned and has no
               control socket it is "unsupported".
  qos          not a system change: the `qos` flag in status.json tells the cores to mark
               game packets (IP_TOS 0xB8 / SO_PRIORITY 6). TCP_NODELAY and socket buffers
               are core-side.
  keepalive    (turbo only, EXPERIMENTAL, extra power use) linkd probes every 0.5 s instead of
               2 s so the radio is kept busy.
Channel: non-DFS 5 GHz is preferred at P2P group creation only (net_p2p.preferred_frequency);
NEVER changed mid-session. Encryption and the regulatory domain are not reachable from here.
"""
import os

import broker
import net_common as nc

PROFILES = ("normal", "low_latency", "turbo", "auto")   # accepted ("auto" = legacy, see canonical())
VISIBLE = ("normal", "low_latency", "turbo")            # what the UI shows
DEFAULT = "low_latency"
WIFI_TRANSPORTS = ("wifi-direct", "hotspot", "lan")
JOURNAL_KINDS = ("wifi_opt", "wpa_bgscan")
TURBO_PROBE_INTERVAL = 0.5


def canonical(profile):
    """Stored/requested name -> the mode actually applied ("auto" of v0.8.1 and older -> low_latency)."""
    return DEFAULT if profile == "auto" else profile


def default_profile(transport):
    return "normal" if transport == "usb" else DEFAULT


def _bgscan(journal, iface, transport):
    """-> ("applied"|"unsupported"|"failed", changed)"""
    if transport != "lan":
        return "unsupported"
    ctrl = nc.find_sta_ctrl()
    if not ctrl or nc.ctrl_iface(ctrl) != iface:
        return "unsupported"
    try:
        with nc.Ctrl(ctrl) as c:
            import re
            m = re.search(r"^id=(\d+)$", c.cmd("STATUS"), re.M)
            if not m:
                return "unsupported"
            nid = int(m[1])
            prev = c.cmd("GET_NETWORK %d bgscan" % nid).strip().strip('"')
            if prev.startswith(("FAIL", "UNKNOWN")) or not prev:
                return "applied"               # nothing configured: background scans already off
            if not all(ch.isalnum() or ch in ":,_-" for ch in prev) or len(prev) > 40:
                return "unsupported"
            journal.add("wpa_bgscan", ctrl=ctrl, id=nid, prev=prev)
            c.cmd('SET_NETWORK %d bgscan ""' % nid)
            now = c.cmd("GET_NETWORK %d bgscan" % nid).strip().strip('"')
            if now and not now.startswith(("FAIL", "UNKNOWN")):
                c.cmd('SET_NETWORK %d bgscan "%s"' % (nid, prev))
                journal.undo_kinds(("wpa_bgscan",))
                return "failed"
            return "applied"
    except Exception:
        return "failed"


def same_radio_ifaces(iface):
    """Other network interfaces on the same Wi-Fi radio (same phy80211 in sysfs), e.g. a Realtek driver's p2p0 next to
    wlan0. Read-only."""
    base = nc.sysfs_net()
    try:
        mine = os.path.realpath(os.path.join(base, iface, "phy80211"))
        if not os.path.exists(os.path.join(base, iface, "phy80211")):
            return []
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for n in names:
        if n == iface:
            continue
        ph = os.path.join(base, n, "phy80211")
        if os.path.exists(ph) and os.path.realpath(ph) == mine:
            out.append(n)
    return out


def _power_save_off(journal, iface, res, main):
    try:
        r = broker.apply_optimizations(iface, {"power_save": "off"})
    except broker.BrokerError:
        r = {"applied": [], "unsupported": ["power_save"], "failed": []}
    for a in r["applied"]:
        if a.get("changed"):
            journal.add("wifi_opt", iface=iface, prev={a["name"]: a["prev"]})
        if main:
            res["applied"].append(a["name"])
    if main:
        res["unsupported"] += r["unsupported"]
        res["failed"] += r["failed"]


def apply(journal, iface, transport, profile):
    """Apply `profile` on the session interface. Returns the ptctl result dict (see module doc).
    The previous profile's changes are restored first, so switching is clean."""
    if profile not in PROFILES:
        raise nc.PTError("msg.bad_args", "profile")
    profile = canonical(profile)
    errors = journal.undo_kinds(JOURNAL_KINDS)
    res = {"profile": profile, "applied": [], "unsupported": [], "failed": ["restore:" + e for e in errors],
           "qos": False, "experimental": profile == "turbo", "probe_interval": None}
    wifi = transport in WIFI_TRANSPORTS
    if profile == "normal" and not wifi:
        return res
    if not iface or not nc.iface_exists(iface):
        res["unsupported"] += (["power_save"] if wifi else []) + (["bgscan"] if profile != "normal" else [])
    else:
        if wifi:                         # every Wi-Fi link: power saving off (see the module doc)
            _power_save_off(journal, iface, res, True)
            # ...on every interface of the same radio too: field, RG353V (rtl8821cs) kept p2p0 with power saving on
            # next to wlan0 off, and still had 79 ms round trips with 75 ms jitter where an RG34XXSP with the same
            # chip had 16 ms; Realtek drivers keep one power state per chip
            for other in same_radio_ifaces(iface):
                _power_save_off(journal, other, res, False)
        if profile != "normal":
            b = _bgscan(journal, iface, transport)
            res[b].append("bgscan")
    if profile == "normal":
        return res
    res["qos"] = transport not in (None, "usb")
    if profile == "turbo":
        res["probe_interval"] = TURBO_PROBE_INTERVAL
        res["applied"].append("keepalive")
    return res
