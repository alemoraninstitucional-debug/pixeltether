"""Wi-Fi Direct for every console: real P2P when the driver has it, otherwise an access-point link.

The UI keeps calling the same `wifi-direct scan | connect <addr> | listen`; results keep their shape
(peers [{"name","addr"}], transport "wifi-direct", states, local_ip/peer_ip = HOST/GUEST). When P2P is
unavailable the "peer" is a PixelTether access point:

  listen (host) : AP with SSID  PixelTether-<short name>  and a PSK derived from that SSID, fixed IP HOST.
  scan  (guest) : SSIDs with the prefix -> peers {"name": <short name>, "addr": "ap:<ssid>"}, merged
                  with real P2P peers when the wpa_supplicant has P2P.
  connect ap:.. : join that SSID with the derived PSK, fixed IP GUEST.

The derived PSK only keeps strangers off the air; every session is still authenticated by the pairing
(DH + HMAC) in net_pair. Anybody running PixelTether can compute it by design (the joiner must).

Backends, in order, each used only when detected (this is what the firmwares' own Wi-Fi tools use):
  nmcli-ap    NetworkManager   (ROCKNIX wifictl, ArkOS/dArkOS Ubuntu base)
  connman-ap  ConnMan tether / provisioning file (Knulli, Batocera, AmberELEC, JELOS)
  iwd-ap      iwd Mode=ap / iwctl station connect
  hostapd     hostapd or a wpa_supplicant mode=2 network (virtual AP interface, or the station interface
              itself when the driver has no STA+AP concurrency: home Wi-Fi is lost during the link and
              restored on disconnect); joining uses the station supplicant control socket.
Every change is journaled first and undone by `ptctl disconnect` (net_common.Journal), so the user's
previous Wi-Fi comes back. All privileged commands run through broker.py (closed operation list).

Test hook (PT_ALLOW_TEST=1 only): PT_WFD_BACKENDS=nmcli-ap,hostapd limits the detected backends.
"""
import hashlib
import hmac
import os
import re
import socket
import time
import zlib

import broker
import contract
import net_common as nc
import net_hotspot
import ptlog
from net_common import PTError

PREFIX = contract.P2P_NAME_PREFIX
PHONE_PREFIX = contract.PHONE_PREFIX
AP_PREFIX = "ap:"
PSK_KEY = b"PixelTether/wifi-direct-ap/v1"
SSID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
ORDER = ("nmcli-ap", "connman-ap", "iwd-ap", "hostapd")
AP_FLAG = "ap_unsupported.json"


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


# ================================================================== naming / key derivation
def sanitize(name):
    return re.sub(r"[^A-Za-z0-9_.-]", "", name or "")


def short_name(iface=None):
    """Console's short name: the random device name (net_name, <= 10 chars, lowercase ASCII) + last 4
    hex digits of the Wi-Fi MAC, so two consoles that drew the same name still get different SSIDs."""
    import net_name
    host = sanitize(net_name.device_name())[:10]
    mac = nc.mac_tail(iface)
    return "-".join(p for p in (host, mac) if p) or "console"


CALL_SEP = "."                 # "PixelTether-blue123-ab12.cd34": blue123 (ab12) is calling the console cd34
CALL_RE = re.compile(r"^[0-9a-z]{1,10}$")


def make_ssid(name, call=None):
    """PREFIX + sanitized name, at most 32 bytes (ASCII only, so bytes == characters). With `call` (the
    id of the console being asked to link, see peer_id) the SSID carries ".<id>" so that console can
    show "<name> wants to link" while scanning; the name is shortened to make room, the id is kept."""
    room = 32 - len(PREFIX.encode())
    name = sanitize(name) or "console"
    if call and CALL_RE.fullmatch(call):
        room -= len(CALL_SEP) + len(call)
        import net_name
        base, tail = net_name.strip_mac_tail(name)
        name = (base[:room - len(tail) - 1] + "-" + tail) if tail else name[:room]
        return PREFIX + name[:room] + CALL_SEP + call
    return PREFIX + name[:room]


def is_phone_room(ssid):
    return isinstance(ssid, str) and ssid.startswith(PHONE_PREFIX) and len(ssid) > len(PHONE_PREFIX) \
        and bool(SSID_RE.fullmatch(ssid))


def is_console_room(ssid):
    return isinstance(ssid, str) and ssid.startswith(PREFIX) and len(ssid) > len(PREFIX) \
        and bool(SSID_RE.fullmatch(ssid))


def is_room_ssid(ssid):
    return is_console_room(ssid) or is_phone_room(ssid)


def split_call(ssid):
    """(ssid without the call part, called id or None)."""
    if is_phone_room(ssid):
        return ssid, None
    body = ssid[len(PREFIX):] if ssid.startswith(PREFIX) else ssid
    if CALL_SEP in body:
        base, call = body.rsplit(CALL_SEP, 1)
        if CALL_RE.fullmatch(call) and base:
            return PREFIX + base, call
    return ssid, None


def peer_id(ssid):
    """Stable id of the console behind an SSID: its MAC tail, else its name."""
    base = split_call(ssid)[0]
    return mac_tail_of(base) or display_name(base)


def own_id():
    """This console's id as the others see it in its SSID."""
    backends = detect_backends()
    return peer_id(make_ssid(short_name(backends[0][1] if backends else _wifi_iface())))


def psk_for(ssid):
    """Deterministic WPA2 passphrase (16 hex chars) both consoles compute from the SSID."""
    psk = hmac.new(PSK_KEY, ssid.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    ptlog.add_secret(psk)                     # masked in every log line
    return psk


def peer_addr(ssid):
    return AP_PREFIX + ssid


def ssid_of_addr(addr):
    """SSID for an "ap:<ssid>" peer address, or None when it is not (or not a valid) AP address."""
    if not isinstance(addr, str) or not addr.startswith(AP_PREFIX):
        return None
    ssid = addr[len(AP_PREFIX):]
    if not is_room_ssid(ssid):
        return None
    return ssid


def display_name(ssid):
    """Name shown in peer lists: for phone rooms the part after PHONE_PREFIX; for consoles the device
    name without the MAC tail the SSID carries."""
    if is_phone_room(ssid):
        return ssid[len(PHONE_PREFIX):]
    import net_name
    return net_name.strip_mac_tail(split_call(ssid)[0][len(PREFIX):])[0]


def mac_tail_of(ssid):
    if is_phone_room(ssid):
        return None
    import net_name
    return net_name.strip_mac_tail(split_call(ssid)[0][len(PREFIX):])[1]


# ================================================================== detection
def _allowed(mode):
    if os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_WFD_BACKENDS") is not None:
        return mode in os.environ["PT_WFD_BACKENDS"].split(",")
    return True


def _wifi_iface():
    try:
        w = broker.list_interfaces()["wifi"]
    except broker.BrokerError:
        return None
    for x in w:
        if x["type"] == "managed":
            return x["name"]
    return w[0]["name"] if w else None


def detect_nmcli():
    return broker.nm_wifi_device()


def detect_connman():
    return (_wifi_iface() or "wlan0") if broker.cm_wifi_present() else None


def detect_iwd():
    devs = broker.iwd_devices()
    return devs[0] if devs else None


def detect_hostapd():
    if not net_hotspot.softap_possible():
        return None
    return net_hotspot._station_iface()


DETECTORS = {"nmcli-ap": detect_nmcli, "connman-ap": detect_connman, "iwd-ap": detect_iwd,
             "hostapd": detect_hostapd}


def detect_backends():
    """[(mode, wifi interface)] of the AP backends that are present, in preference order."""
    found = []
    for mode in ORDER:
        if not _allowed(mode):
            continue
        try:
            iface = DETECTORS[mode]()
        except (broker.BrokerError, PTError, OSError):
            iface = None
        if iface and nc.IFACE_RE.fullmatch(iface):
            found.append((mode, iface))
    return found


def p2p_available():
    return nc.find_p2p_ctrl() is not None


def ap_unsupported():
    """The reason (str) when this console already proved it cannot create an access point (all backends
    failed in the last PT_AP_FLAG_TTL seconds, 15 min), else None."""
    d = nc.read_json(nc.spath(AP_FLAG))
    if isinstance(d, dict) and time.time() - d.get("t", 0) < _f("PT_AP_FLAG_TTL", 900):
        return str(d.get("reason") or "no access point backend worked")
    return None


def mark_ap_unsupported(reason):
    try:
        nc.ensure_state_dir()
        nc.write_json_atomic(nc.spath(AP_FLAG), {"t": time.time(), "reason": reason[:300]}, 0o644)
    except OSError:
        pass


def clear_ap_unsupported():
    try:
        os.unlink(nc.spath(AP_FLAG))
    except OSError:
        pass


def wifi_direct_mode():
    """"p2p" | "nmcli-ap" | "connman-ap" | "iwd-ap" | "hostapd" | "join-only" | "none" (what Wi-Fi Direct
    will use). "join-only": no P2P and every access-point backend failed on this console (it can still
    join the other console's access point, but not create one)."""
    if p2p_available():
        return "p2p"
    found = detect_backends()
    if found and ap_unsupported():
        return "join-only"
    return found[0][0] if found else "none"


# ================================================================== journal helpers
def _set_op_field(journal, **kw):
    journal.ops[-1].update(kw)
    journal._save()


def _ensure_ip(ctx, iface, local, peer, bring_up, network=None):
    """The backend normally configured the fixed address itself; add it only when it is missing."""
    if local not in broker.iface_ipv4s(iface):
        nc.assign_ip(ctx.journal, iface, local, bring_up=bring_up, network=network)
    nc.validate_route(iface, local, peer)


def _wait_ip(ctx, iface, local, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if local in broker.iface_ipv4s(iface):
            return True
        ctx.sleep(0.5)
    return local in broker.iface_ipv4s(iface)


def _fail(what, out):
    return PTError("msg.softap_unsupported", "%s: %s" % (what, (out or "")[:100]))


# ================================================================== host side
def _host_nmcli(ctx, iface, ssid, psk):
    orig = nc.capture_wifi_orig(iface)
    prev = broker.nm_active_wifi(iface)
    ctx.journal.add("nm_ap", iface=iface, ssid=ssid, prev=prev, orig=orig)
    rc, out = 1, ""
    if getattr(ctx, "band_wish", None) == "5":          # Settings & status > Wi-Fi band = 5 GHz
        import wifi_country
        phy = wifi_country.phy_of(iface)
        fix = wifi_country.ensure_for_room(ctx.journal, phy, ctx.log, scan_iface=iface)   # 00 after the disconnect
        info = broker.band5_room(phy=phy)
        why = wifi_country.room_reason(fix, info)
        ctx.log("wifi room: 5 GHz check on %s (%s): regdomain %s -> %s, country %s (%s), %s"
                % (iface, phy or "phy ?", fix["before"], fix["after"], fix["country"] or "-", fix["source"] or "none",
                   "channels %s" % info["channels"] if not why else "%s (%s)" % (why, info.get("detail"))))
        if not why:
            ch = info["channels"][0]
            rc, out = broker.nm_ap_up(iface, ssid, psk, ch)
            if rc:
                ctx.room_band_note = "failed"
                ctx.log("wifi room: 5 GHz (channel %d) did not start (%s): falling back to 2.4 GHz"
                        % (ch, (out or "").strip()[:80]))
            else:
                ctx.room_band = "5"
                ctx.log("wifi room: on 5 GHz channel %d" % ch)
        else:
            ctx.room_band_note = why
            ctx.log("wifi room: 5 GHz not possible here (%s): 2.4 GHz" % why)
    if rc:
        rc, out = broker.nm_ap_up(iface, ssid, psk)
        if not rc:
            ctx.room_band = "2.4"
    if rc:
        raise _fail("nmcli", out)
    net_hotspot.verify_ap(ctx, ssid)
    _ensure_ip(ctx, iface, contract.HOST, contract.GUEST, False)
    return iface


def _cm_current(skip_prefix=True):
    for s in broker.cm_services():
        if ("O" in s["flags"] or "R" in s["flags"]) and not (skip_prefix and is_room_ssid(s["name"])):
            return s["id"]
    return None


def _host_connman(ctx, iface, ssid, psk):
    broker.cm_enable_wifi()
    ctx.journal.add("cm_tether", prev=_cm_current())
    rc, out = broker.cm_tether(True, ssid, psk)
    if rc:                 # connmanctl exits 0 on "Error enabling wifi tethering: Not supported": rc is 1 here
        raise _fail("connmanctl tether", out)
    net_hotspot.verify_ap(ctx, ssid, tether=True)
    # ConnMan puts the access point on its own bridge ("tether") when it has created one.
    end = time.monotonic() + 6
    while not nc.iface_exists("tether") and time.monotonic() < end:
        ctx.sleep(0.3)
    link_if = "tether" if nc.iface_exists("tether") else iface
    _ensure_ip(ctx, link_if, contract.HOST, contract.GUEST, True)
    return link_if


def _host_iwd(ctx, iface, ssid, psk):
    ctx.journal.add("iwd_ap", iface=iface, prev=broker.iwd_connected(iface))
    rc, out = broker.iwd_ap_start(iface, ssid, psk)
    if rc:
        raise _fail("iwctl", out)
    net_hotspot.verify_ap(ctx, ssid)
    _ensure_ip(ctx, iface, contract.HOST, contract.GUEST, True)
    return iface


def _host_hostapd(ctx, iface, ssid, psk):
    """hostapd on the station interface itself (ConnMan's Wi-Fi switched off first when it owns it)."""
    link = net_hotspot.setup_host(ctx, ssid, psk, allow_main=True, engine="hostapd" if nc.which("hostapd") else None)
    return link["iface"]


def _host_wpa_ap(ctx, iface, ssid, psk):
    """wpa_supplicant mode=2 with our own config on the station interface (only when `iw list` says AP)."""
    return net_hotspot.setup_host(ctx, ssid, psk, allow_main=True, engine="wpa_supplicant", virtual=False)["iface"]


def _host_hostapd_virtual(ctx, iface, ssid, psk):
    """hostapd/wpa_supplicant AP on a second virtual interface: the home Wi-Fi stays connected."""
    return net_hotspot.setup_host(ctx, ssid, psk, allow_main=False)["iface"]


HOSTERS = {"nmcli-ap": _host_nmcli, "connman-ap": _host_connman, "iwd-ap": _host_iwd, "hostapd": _host_hostapd,
           "hostapd-virtual": _host_hostapd_virtual, "wpa-ap": _host_wpa_ap}


def room_iface():
    """(AP interface, backend, station interface) the first host attempt would use, for the read-only 5 GHz
    check: the second radio when hostapd / wpa_supplicant can put the room there (RG35XX-H wlan1), else the
    station interface (nmcli / ConnMan / iwd, or a virtual AP on the same wiphy). (None, None, None)."""
    att = host_attempts(detect_backends())
    if not att:
        return None, None, None
    mode, iface = att[0]
    if mode in ("hostapd", "hostapd-virtual", "wpa-ap"):
        second = net_hotspot.second_ap_iface(iface)
        if second:
            return second, mode, iface
    return iface, mode, iface


def host_attempts(backends):
    """Order of host attempts: the virtual-interface AP first (keeps home Wi-Fi), then the network
    managers, and the station interface itself (loses home Wi-Fi) last."""
    hp = [i for m, i in backends if m == "hostapd"]
    att = [("hostapd-virtual", hp[0])] if hp and _virtual_ap_possible() else []
    att += [(m, i) for m, i in backends if m != "hostapd"]
    att += [("hostapd", hp[0])] if hp else []
    base = hp[0] if hp else (backends[0][1] if backends else None)
    if base and nc.which("wpa_supplicant") and _wpa_ap_possible():      # last: wpa_supplicant AP (mode=2)
        att.append(("wpa-ap", base))
    return att


def _virtual_ap_possible():
    """False only when `iw list` describes the radio and has no AP + managed combination (no "valid interface
    combinations" block: single interface): then `iw interface add` is not even tried. Unknown: tried."""
    try:
        if broker.iw_ap_concurrency() is not False:
            return True
        import net_hotspot
        return net_hotspot.second_ap_iface(net_hotspot._station_iface()) is not None
    except broker.BrokerError:
        return True


def _wpa_ap_possible():
    try:
        if any("AP" in m for m in broker.iw_wiphys().values()):        # any radio (RG35XX-H: two wiphys)
            return True
        return broker.iw_supports_ap()
    except broker.BrokerError:
        return False


def prepare_wifi(journal, log=None):
    """The user chose Wi-Fi: the radio is switched on when it was off and the console leaves whatever
    network it is on (firmware tools only: connmanctl / nmcli / iwctl / the supplicant socket, rfkill;
    no password is written, no saved network is touched). Everything is journaled so leaving Wi-Fi
    restores it: the previous network reconnected, the radio off again when it was off. Idempotent."""
    if any(o["op"] in ("wifi_radio", "wifi_assoc", "wifi_orig") for o in journal.ops):
        return
    log = log or (lambda m: None)
    import wifi_country
    import wifi_state
    wifi_country.learn(log)                # still on the user's network: its country, before the disconnect
    orig = nc.capture_wifi_orig()
    base = wifi_state.load()
    base_on = bool(base and (base.get("state") or {}).get("radio") is True
                   and (base.get("overrides") or {}).get("radio") is not False)
    if base_on:
        orig["rfkill_blocked"] = False
        if orig.get("nm_radio") is not None:
            orig["nm_radio"] = True
        if orig.get("nm_managed") is not None:
            orig["nm_managed"] = True
    connman = broker.cm_wifi_present()
    nm = None if connman else broker.nm_wifi_device()
    if broker.rfkill_wifi_blocked():
        if not base_on:
            journal.add("wifi_radio", tool="rfkill")
        broker.rfkill_wifi(False)
    try:
        if connman:
            if not broker.cm_powered():
                if not base_on:
                    journal.add("wifi_radio", tool="connman")
                broker.cm_enable_wifi()
        elif broker.nm_radio_state() is False:
            if not base_on:
                journal.add("wifi_radio", tool="nmcli")
            rc, out = broker.nm_radio(True)
            if rc:
                log("nmcli radio wifi on: %s" % out[:80])
        if not connman and not nm:
            if orig.get("iface") and orig.get("nm_managed") is False and base_on:
                broker.nm_device_set_managed(orig["iface"], True)
            nm = broker.nm_wifi_device()
        # leave the current network
        iface = _wifi_iface() or "wlan0"
        if connman:
            cur = _cm_current(skip_prefix=False)
            if cur:
                journal.add("wifi_assoc", tool="connman", ref=cur)
                broker.cm_disconnect(cur)
        elif nm:
            prev = broker.nm_active_wifi(nm)
            if prev:
                journal.add("wifi_assoc", tool="nmcli", iface=nm, ref=prev, orig=orig)
                broker.nm_dev_disconnect(nm)
            elif orig.get("nm_radio") is True:
                journal.add("wifi_orig", rfkill_blocked=orig.get("rfkill_blocked"),
                            nm_radio=orig.get("nm_radio"), iface=nm, nm_managed=orig.get("nm_managed"))
        elif broker.iwd_devices():
            dev = broker.iwd_devices()[0]
            prev = broker.iwd_connected(dev)
            if prev:
                journal.add("wifi_assoc", tool="iwd", iface=dev, ref=prev)
                broker.iwd_disconnect(dev)
        else:
            ctrl = nc.find_sta_ctrl()
            if ctrl:
                with nc.Ctrl(ctrl) as c:
                    if "wpa_state=COMPLETED" in c.cmd("STATUS"):
                        # the interface of THAT supplicant (not the room's second radio)
                        journal.add("wifi_assoc", tool="wpa", ctrl=ctrl, iface=nc.ctrl_iface(ctrl))
                        c.cmd("DISCONNECT")
    except (broker.BrokerError, OSError) as e:
        log("wifi prepare: %s" % e)


def listen(ctx, call=None, band=None):
    """Host entry point (linkd, which prepared Wi-Fi first: radio on, network left). `call`: the id of
    the console this one asks to link (carried in the SSID). band: "5" = try a 5 GHz room first (Diagnostics >
    Wi-Fi band); it falls back to 2.4 GHz by itself, never fails the link because of the band."""
    ctx.band_wish = "5" if band == "5" else None
    return _listen_ap(ctx, call)


def _listen_ap(ctx, call=None):
    """An access point whenever ANY AP backend works, because an AP is visible to P2P and non-P2P
    guests alike; real P2P listen only when no AP backend works."""
    import net_p2p
    if detect_backends():
        try:
            return setup_listen(ctx, call)
        except nc.Cancelled:
            raise
        except PTError as e:
            if not p2p_available():
                raise
            ctx.log("no access point could be raised (%s): falling back to real P2P" % e)
    elif p2p_available():
        return net_p2p.setup_listen(ctx)
    else:
        return setup_listen(ctx)                      # raises msg.p2p_unsupported
    return net_p2p.setup_listen(ctx)


def setup_listen(ctx, call=None):
    """Host: raise an access point named after this console and wait (linkd) for the other console."""
    backends = detect_backends()
    if not backends:
        raise PTError("msg.p2p_unsupported", "no P2P and no access-point backend")
    ctx.status(state="searching", message="msg.searching")
    ssid = make_ssid(short_name(backends[0][1]), call)
    if call:
        ctx.log("wifi-direct: announcing %s, asking the console %s to link" % (ssid, call))
    psk = psk_for(ssid)
    errors = []
    for mode, iface in host_attempts(backends):
        ctx.check()
        mark = len(ctx.journal.ops)
        ctx.room_band, ctx.room_band_note = None, None
        try:
            link_if = HOSTERS[mode](ctx, iface, ssid, psk)
        except (PTError, broker.BrokerError) as e:
            if isinstance(e, nc.Cancelled):
                raise
            ctx.log("wifi-direct ap backend %s failed: %s" % (mode, e))
            errors.append("%s: %s" % (mode, e))
            ctx.journal.undo_since(mark)
            continue
        wish = getattr(ctx, "band_wish", None)
        if wish == "5" and ctx.room_band != "5":
            note = ctx.room_band_note or ("backend" if ctx.room_band is None else "failed")
            ctx.room_band_note = note
            ctx.log("wifi room: asked for 5 GHz, room is on %s (%s)" % (ctx.room_band or "the backend's band", note))
        ctx.status(room_band=ctx.room_band, room_band_note=ctx.room_band_note if wish else None)
        ctx.status(state="connecting", message="msg.connecting")
        clear_ap_unsupported()
        return {"transport": "wifi-direct", "role": "host", "iface": link_if, "local_ip": contract.HOST,
                "peer_ip": contract.GUEST, "peer_name": None, "peer_wait": _f("PT_LISTEN_TIMEOUT", 180),
                "extra": {"ssid": ssid, "mode": "hostapd" if mode.startswith("hostapd") else mode}}
    reason = "; ".join(errors)[:300]
    mark_ap_unsupported(reason)
    raise PTError("msg.wifi_ap_unsupported", reason)


# ================================================================== guest side
PHONE_IP_MIN = 100
PHONE_IP_SPAN = 150              # 192.168.49.100 .. 192.168.49.249
PHONE_IP_TRIES = 10


def phone_static_ip(iface):
    """Deterministic static IPv4 in 192.168.49.100..249 from the station interface MAC bytes."""
    raw = contract.mac_bytes(nc.mac_of(iface))
    seed = raw if raw is not None else (iface or "console").encode("ascii", "replace")
    host = PHONE_IP_MIN + (zlib.crc32(seed) & 0xFFFFFFFF) % PHONE_IP_SPAN
    return "192.168.49.%d" % host


def choose_phone_ip(ctx, iface):
    """Pick a static 192.168.49.100..249 address from `iface`'s MAC bytes, skipping any address
    that answers a 1-packet ping (wrapping inside .100-.249, at most 10 tries), then log it."""
    base_ip = phone_static_ip(iface)
    start = int(base_ip.rsplit(".", 1)[1]) - PHONE_IP_MIN
    chosen = base_ip
    for step in range(PHONE_IP_TRIES):
        if ctx is not None:
            ctx.check()
        cand = "192.168.49.%d" % (PHONE_IP_MIN + (start + step) % PHONE_IP_SPAN)
        if not broker.ping_answers(cand):
            chosen = cand
            break
        ptlog.log("wifi-direct: phone room address %s answered ping; trying next" % cand)
        chosen = cand
    msg = "wifi-direct: phone room static address %s/%d on %s" % (chosen, contract.PREFIX_LEN, iface)
    ptlog.log(msg)
    if ctx is not None:
        ctx.log(msg)
    return chosen


def _join_nmcli(ctx, iface, ssid, psk, phone=False):
    orig = nc.capture_wifi_orig(iface)
    prev = broker.nm_active_wifi(iface)
    ctx.journal.add("nm_ap", iface=iface, ssid=ssid, prev=prev, orig=orig)
    if phone:
        local_ip = choose_phone_ip(ctx, iface)
        cidr = "%s/%d" % (local_ip, contract.PREFIX_LEN)
        rc, out = broker.nm_wifi_join(iface, ssid, psk, cidr=cidr)
        if rc:
            raise PTError("msg.peer_not_found", "nmcli: " + out[:100])
        _ensure_ip(ctx, iface, local_ip, contract.PHONE_HOST, False, network=contract.PHONE_NETWORK)
        return iface, local_ip, contract.PHONE_HOST
    rc, out = broker.nm_wifi_join(iface, ssid, psk)
    if rc:
        raise PTError("msg.peer_not_found", "nmcli: " + out[:100])
    _ensure_ip(ctx, iface, contract.GUEST, contract.HOST, False)
    return iface


def _join_connman(ctx, iface, ssid, psk, phone=False):
    broker.cm_enable_wifi()
    ctx.journal.add("cm_join", ssid=ssid, service=None, prev=_cm_current())
    local_ip = choose_phone_ip(ctx, iface) if phone else contract.GUEST
    peer_ip = contract.PHONE_HOST if phone else contract.HOST
    network = contract.PHONE_NETWORK if phone else contract.NETWORK
    cidr = "%s/%d" % (local_ip, contract.PREFIX_LEN) if phone else None
    broker.cm_provision(ssid, psk, cidr=cidr)
    end = time.monotonic() + _f("PT_JOIN_TIMEOUT", 30)
    service = None
    while service is None:
        ctx.check()
        broker.cm_scan()
        for s in broker.cm_services():
            if s["name"] == ssid:
                service = s["id"]
                break
        if service is None:
            if time.monotonic() > end:
                raise PTError("msg.peer_not_found", "ConnMan did not see " + ssid)
            ctx.sleep(1.5)
    _set_op_field(ctx.journal, service=service)
    rc, out = broker.cm_connect(service)
    if rc and "already" not in out.lower() and "in progress" not in out.lower():   # autoconnect started it
        raise PTError("msg.peer_not_found", "connmanctl: " + out[:100])
    _wait_ip(ctx, iface, local_ip, _f("PT_JOIN_TIMEOUT", 30))
    _ensure_ip(ctx, iface, local_ip, peer_ip, False, network=network)
    return (iface, local_ip, peer_ip) if phone else iface


def _join_iwd(ctx, iface, ssid, psk, phone=False):
    ctx.journal.add("iwd_join", iface=iface, ssid=ssid, prev=broker.iwd_connected(iface))
    rc, out = broker.iwd_join(iface, ssid, psk)
    if rc:
        raise PTError("msg.peer_not_found", "iwctl: " + out[:100])
    if phone:
        local_ip = choose_phone_ip(ctx, iface)
        _ensure_ip(ctx, iface, local_ip, contract.PHONE_HOST, False, network=contract.PHONE_NETWORK)
        return iface, local_ip, contract.PHONE_HOST
    _ensure_ip(ctx, iface, contract.GUEST, contract.HOST, False)
    return iface


def _join_wpa(ctx, iface, ssid, psk, phone=False):
    """Temporary network in the station supplicant (net_hotspot.setup_guest)."""
    if phone:
        link_if = net_hotspot.setup_guest(ctx, ssid, psk, assign=False)["iface"]
        local_ip = choose_phone_ip(ctx, link_if)
        nc.assign_ip(ctx.journal, link_if, local_ip, bring_up=False, network=contract.PHONE_NETWORK)
        nc.validate_route(link_if, local_ip, contract.PHONE_HOST)
        return link_if, local_ip, contract.PHONE_HOST
    return net_hotspot.setup_guest(ctx, ssid, psk)["iface"]


JOINERS = {"nmcli-ap": _join_nmcli, "connman-ap": _join_connman, "iwd-ap": _join_iwd, "hostapd": _join_wpa}


def _auth_refused(e):
    t = str(e).lower()
    return "password" in t or "secrets" in t or "wps button" in t or "4-way" in t


def _country_for_join(ctx, iface, ssid, wait=2.0):
    """Before joining a room: the country the room's own access point advertises, set first whenever the
    console's domain differs (world domain, or another country left by the user's home network or a hint). Field 2026-12-12, RG353V with rtw88 (a driver that follows the kernel's regulatory rules) on
    a phone room at 5180 MHz: it associated at 80 MHz under the world domain, then took the phone's country (SV:
    20 MHz only in that band) from the beacons, and 60 s later (cfg80211's REG_ENFORCE_GRACE_MS) the kernel left
    the channel ("deauthenticating ... by local choice, Reason 3"); back on the world domain it joined at 80 MHz
    again: a 5-7 s freeze every 61 s. With the room's country set first (what the kernel adopts anyway after
    joining) it associates at a width that country allows and nothing changes later. Journaled ("regdomain": the
    world domain comes back when the link ends)."""
    if not iface:
        return
    try:
        import wifi_country
        cc = broker.room_country(iface, ssid)
        phy = wifi_country.phy_of(iface)
        before = broker.reg_country(phy=phy)
        if not cc or cc in wifi_country.WORLD or before == cc:
            ctx.log("wifi country before the join: room advertises %s, domain %s: unchanged" % (cc or "none", before))
            return
        ctx.journal.add("regdomain", prev="00", country=cc)
        broker.reg_set(cc)
        end, after = time.monotonic() + wait, before
        while True:
            after = broker.reg_country(phy=phy)
            if after == cc or time.monotonic() >= end:
                break
            time.sleep(0.2)
        ctx.log("wifi country before the join: room advertises %s, domain %s -> %s" % (cc, before, after))
    except Exception as e:  # never blocks a join
        ctx.log("wifi country before the join: skipped (%s)" % str(e)[:100])


def setup_connect(ctx, addr):
    ssid = ssid_of_addr(addr)
    if not ssid:
        raise PTError("msg.bad_args", "peer address")
    phone = is_phone_room(ssid)
    psk = psk_for(ssid)
    ctx.status(state="searching", message="msg.searching")
    backends = list(detect_backends())
    if not any(m == "hostapd" for m, _ in backends):
        ctrl = nc.find_sta_ctrl()
        if ctrl:
            backends.append(("hostapd", nc.ctrl_iface(ctrl)))                # supplicant socket join
        elif nc.which("wpa_supplicant"):
            backends.append(("hostapd", None))      # v0.8.4: our own station supplicant (muOS runs none)
    if not backends:
        raise PTError("msg.p2p_unsupported", "no access-point backend")
    errors = []
    auth_retry = False
    for mode, iface in backends:
        ctx.check()
        mark = len(ctx.journal.ops)
        try:
            ctx.status(state="connecting", message="msg.connecting")
            _country_for_join(ctx, iface, ssid)
            if phone:
                link_if, local_ip, peer_ip = JOINERS[mode](ctx, iface, ssid, psk, phone=True)
            else:
                link_if = JOINERS[mode](ctx, iface, ssid, psk)
        except (PTError, broker.BrokerError) as e:
            if isinstance(e, nc.Cancelled):
                raise
            ctx.log("wifi-direct join via %s failed: %s" % (mode, e))
            errors.append("%s: %s" % (mode, e))
            ctx.journal.undo_since(mark)
            if phone and _auth_refused(e) and not auth_retry:
                # field: a phone room opened again under the same name was refused once ("a password is required")
                # and worked only under another name; one fresh scan and one more try
                auth_retry = True
                ctx.log("wifi-direct: the room refused the key; fresh scan and one more try in 3 s")
                time.sleep(0 if broker._test_mode() else 3)
                try:
                    _scan_ssids()
                except Exception:
                    pass
                backends.insert(backends.index((mode, iface)) + 1, (mode, iface))
            continue
        if phone:
            return {"transport": "wifi-direct", "role": "guest", "iface": link_if, "local_ip": local_ip,
                    "peer_ip": peer_ip, "peer_name": display_name(ssid), "peer_kind": "android_host",
                    "extra": {"ssid": ssid, "mode": mode, "kind": "server"}}
        return {"transport": "wifi-direct", "role": "guest", "iface": link_if, "local_ip": contract.GUEST,
                "peer_ip": contract.HOST, "peer_name": display_name(ssid),
                "extra": {"ssid": ssid, "mode": mode}}
    raise PTError("msg.peer_not_found", "; ".join(errors)[:200])


# ================================================================== scan
SCAN_FREQ = {}          # ssid -> MHz of the last scan that saw it (the band badge in the room list)


def band_of(mhz):
    if not mhz:
        return None
    return "5" if 4900 <= mhz < 5900 else "2.4" if 2400 <= mhz < 2500 else None


def _keep(rooms):
    """[(ssid, MHz)] -> [ssid], the frequencies remembered in SCAN_FREQ."""
    out = []
    for ssid, mhz in rooms:
        if mhz:
            SCAN_FREQ[ssid] = mhz
        out.append(ssid)
    return out


def _scan_ssids():
    """PixelTether SSIDs in range, asking each detected backend in turn (first one that finds some wins)."""
    SCAN_FREQ.clear()                     # only this scan's frequencies (the band badge)
    wait = _f("PT_WFD_SCAN_WAIT", 3)
    tried_wpa = False
    for mode, iface in detect_backends():
        found = []
        try:
            if mode == "nmcli-ap":
                found = _keep(broker.nm_list_rooms(iface))
            elif mode == "connman-ap":
                broker.cm_enable_wifi()
                broker.cm_scan()
                found = [s["name"] for s in broker.cm_services() if is_room_ssid(s["name"])]
            elif mode == "iwd-ap":
                found = broker.iwd_scan(iface)
            elif mode == "hostapd":
                tried_wpa = True
                found = _keep(net_hotspot.scan_rooms(wait=wait, include_phone=True)) if nc.find_sta_ctrl() else []
                if not found:
                    found = _keep(broker.iw_scan_rooms(iface))
        except (PTError, broker.BrokerError, OSError):
            found = []
        if found:
            return found
        if mode == "iwd-ap" and wait:
            time.sleep(wait)
    if not tried_wpa and nc.find_sta_ctrl():
        try:
            return _keep(net_hotspot.scan_rooms(wait=wait, include_phone=True))
        except (PTError, OSError):
            pass
    return []


def scan(duration=None, ctx=None):
    """Peers for the UI: real P2P peers (when available) merged with PixelTether access points and phone rooms."""
    import net_p2p
    peers = []
    if p2p_available():
        try:
            peers = [dict(p, kind="console") for p in net_p2p.scan(duration)]
        except PTError:
            peers = []
    seen = {p["addr"] for p in peers}
    for ssid in _scan_ssids():
        a = peer_addr(ssid)
        if a not in seen and ssid_of_addr(a):
            seen.add(a)
            phone = is_phone_room(ssid)
            peer = {"addr": a, "name": display_name(ssid), "kind": "server" if phone else "console"}
            if band_of(SCAN_FREQ.get(ssid)):
                peer["band"] = band_of(SCAN_FREQ.get(ssid))     # "5" | "2.4": the badge in the room list
            if not phone:
                if split_call(ssid)[1]:          # "<name> asks <id> to link" (automatic Wi-Fi search)
                    peer.update(id=peer_id(ssid), calling=split_call(ssid)[1])
                if mac_tail_of(ssid):
                    peer["mac_tail"] = mac_tail_of(ssid)      # lets the UI tell two equal names apart
            peers.append(peer)
    return sorted(peers, key=lambda p: (0 if p.get("kind") == "server" else 1, p["name"], p["addr"]))
