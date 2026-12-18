"""The user's own Wi-Fi (Settings & status > Wi-Fi), v0.8.3, stdlib only.

Scan, connect, show the current connection and forget networks through the firmware's own tool, so the
system's Wi-Fi settings see what is saved here: NetworkManager (dArkOS / ArkOS), ConnMan (ROCKNIX, Knulli,
AmberELEC), iwd, or a plain wpa_supplicant (muOS) over its control socket. No credential store of ours.
Unsupported setups answer "supported": false and the UI says to use the system's Wi-Fi settings.

Privacy: the passphrase arrives on stdin (ptctl), is never put in argv, never logged; network names are
masked in broker.log (broker.masked) and this module logs only "a network" / its length. A network joined
here becomes the Wi-Fi baseline (wifi_state.set_network): leaving a room brings the user back to it.
Nothing here has run on real hardware yet (fixtures only)."""
import re
import time

import broker
import net_common as nc
import ptlog
import wifi_state

SUPPORTED = ("nmcli", "connman", "iwd", "wpa")
CONNECT_WAIT = 30.0
DHCP_WAIT = 15.0


class WifiError(nc.PTError):
    pass


def _tag(ssid):
    return "a network (%d chars)" % len(ssid or "")


def bars(signal):
    """0-4 bars from a percentage (0-100) or dBm (negative)."""
    if signal is None:
        return 0
    pct = max(0, min(100, 2 * (signal + 100))) if signal < 0 else min(100, signal)
    return 0 if pct < 10 else 1 if pct < 35 else 2 if pct < 55 else 3 if pct < 75 else 4


def band(freq):
    if not freq:
        return None
    return "2.4" if 2400 <= freq < 2500 else "5" if 4900 <= freq < 5900 else "6" if freq >= 5925 else None


def station_iface(s=None):
    """The station interface of the stack in use."""
    s = s or wifi_state.stack()
    try:
        if s == "nmcli":
            dev = broker.nm_wifi_device()
            if dev:
                return dev
            devs = broker.nm_wifi_devices() or []
            return devs[0]["device"] if devs else None
        if s == "iwd":
            devs = broker.iwd_devices()
            return devs[0] if devs else None
        ctrl = nc.find_sta_ctrl()
        if ctrl:
            return nc.ctrl_iface(ctrl)
        for d in broker.iw_dev_phys():
            if d.get("type") == "managed" and d["name"] != "ptap0":
                return d["name"]
    except (broker.BrokerError, OSError):
        pass
    return None


def _busy():
    """A link / room of ours holds the radio: the user's Wi-Fi is not changed under it."""
    try:
        import linkd
        if linkd.daemon_alive()[0]:
            return True
    except Exception:
        pass
    return bool(nc.Journal(nc.spath(nc.WIFI_PREP)).ops)


# ------------------------------------------------------------------ wpa_supplicant (control socket)
def wpa_unescape(s):
    """wpa_supplicant prints SSIDs printf-escaped (\\xNN, \\\\, \\", \\n ...)."""
    out, i, b = bytearray(), 0, s.encode("utf-8", "surrogateescape")
    while i < len(b):
        c = b[i]
        if c == 0x5C and i + 1 < len(b):
            n = chr(b[i + 1])
            if n == "x" and i + 3 < len(b) + 1 and re.fullmatch(r"[0-9a-fA-F]{2}", b[i + 2:i + 4].decode("ascii", "replace")):
                out.append(int(b[i + 2:i + 4], 16))
                i += 4
                continue
            out.append({"n": 10, "r": 13, "t": 9, "e": 27}.get(n, ord(n)))
            i += 2
            continue
        out.append(c)
        i += 1
    return out.decode("utf-8", "replace")


def wpa_parse_scan(text):
    nets = []
    for line in (text or "").splitlines()[1:]:
        p = line.split("\t")
        if len(p) < 5 or not p[4]:
            continue
        nets.append({"ssid": wpa_unescape(p[4]), "freq": int(p[1]) if p[1].isdigit() else None,
                     "signal": int(p[2]) if re.fullmatch(r"-?\d+", p[2]) else None,
                     "security": broker.sec_kind(p[3].replace("[ESS]", "").replace("[WPS]", "")),
                     "current": False})
    return nets


def wpa_parse_list(text):
    """[{"id", "ssid", "flags"}] from LIST_NETWORKS."""
    out = []
    for line in (text or "").splitlines()[1:]:
        p = line.split("\t")
        if len(p) >= 2 and p[0].isdigit():
            out.append({"id": int(p[0]), "ssid": wpa_unescape(p[1]), "flags": p[3] if len(p) > 3 else ""})
    return out


def _wpa():
    ctrl = nc.find_sta_ctrl()
    if not ctrl and broker.muos_net_present():
        broker.muos_network_start()               # muOS: start its own Wi-Fi service, then manage it
        for _ in range(20):
            ctrl = nc.find_sta_ctrl()
            if ctrl:
                break
            time.sleep(0.5)
    if not ctrl:
        raise WifiError("msg.wifi_system_settings", "no wpa_supplicant control socket")
    return nc.Ctrl(ctrl)


def _q(v):
    """A wpa_supplicant string value: quoted text, or hex for names with quotes / non-ASCII."""
    if all(32 <= ord(ch) < 127 for ch in v) and '"' not in v:
        return '"%s"' % v
    return v.encode("utf-8").hex()


def _wpa_scan():
    with _wpa() as c:
        c.cmd("SCAN")
        time.sleep(4)
        nets = wpa_parse_scan(c.cmd("SCAN_RESULTS"))
        saved = wpa_parse_list(c.cmd("LIST_NETWORKS"))
    for n in nets:
        n["saved"] = any(s["ssid"] == n["ssid"] for s in saved)
        n["current"] = any(s["ssid"] == n["ssid"] and "CURRENT" in s["flags"] for s in saved)
    return nets


def _wpa_connect(ssid, secret, kind, hidden, sleep=time.sleep):
    with _wpa() as c:
        before = wpa_parse_list(c.cmd("LIST_NETWORKS"))
        old = [s for s in before if s["ssid"] == ssid]
        if old:
            nid, new = old[0]["id"], False
        else:
            r = c.cmd("ADD_NETWORK").strip()
            if not r.isdigit():
                raise WifiError("msg.wifi_connect_failed", "ADD_NETWORK " + r[:20])
            nid, new = int(r), True
            c.ok("SET_NETWORK %d ssid %s" % (nid, _q(ssid)))
            if hidden:
                c.ok("SET_NETWORK %d scan_ssid 1" % nid)
        if new or secret is not None:
            if kind == "open":
                c.ok("SET_NETWORK %d key_mgmt NONE" % nid)
            else:
                c.ok("SET_NETWORK %d key_mgmt %s" % (nid, "SAE" if kind == "sae" else "WPA-PSK"))
                if kind == "sae":
                    c.cmd("SET_NETWORK %d ieee80211w 2" % nid)
                if secret is not None:
                    c.ok("SET_NETWORK %d psk %s" % (nid, secret if len(secret) == 64 and "\"" not in secret
                                                  and re.fullmatch(r"[0-9a-fA-F]{64}", secret) else '"%s"' % secret))
        c.ok("SELECT_NETWORK %d" % nid)
        state, end = "", time.monotonic() + CONNECT_WAIT
        wrong = False
        while time.monotonic() < end:
            st = c.cmd("STATUS")
            state = (re.search(r"^wpa_state=(\S+)", st, re.M) or [None, ""])[1]
            if state == "COMPLETED":
                break
            flags = [s["flags"] for s in wpa_parse_list(c.cmd("LIST_NETWORKS")) if s["id"] == nid]
            if flags and "TEMP-DISABLED" in flags[0]:
                wrong = True
                break
            sleep(0.5)
        for s in before:                     # SELECT_NETWORK disabled the others: back as they were
            if s["id"] != nid and "DISABLED" not in s["flags"]:
                c.cmd("ENABLE_NETWORK %d" % s["id"])
        if state != "COMPLETED":
            if new:
                c.cmd("REMOVE_NETWORK %d" % nid)
            raise WifiError("msg.wifi_wrong_password" if wrong else "msg.wifi_timeout", "wpa_state=%s" % state)
        saved = c.cmd("SAVE_CONFIG").strip() == "OK"
    return saved


def _wpa_forget(ssid):
    with _wpa() as c:
        ids = [s["id"] for s in wpa_parse_list(c.cmd("LIST_NETWORKS")) if s["ssid"] == ssid]
        for i in ids:
            c.cmd("REMOVE_NETWORK %d" % i)
        if ids:
            c.cmd("SAVE_CONFIG")
    return bool(ids)


# ------------------------------------------------------------------ public
def classify(out):
    """A precise message key from the tool's output."""
    t = (out or "").lower()
    if re.search(r"secrets were required|no secrets|invalid-key|invalid key|invalid passphrase|wrong password|"
                 r"psk.*(invalid|not valid)|authentication|4-way|handshake|auth-failed", t):
        return "msg.wifi_wrong_password"
    if re.search(r"no network with ssid|not found|out of range|no suitable|ssid-not-found|not available", t):
        return "msg.wifi_out_of_range"
    if re.search(r"ip configuration|ip-config|dhcp|no ip|ip4", t):
        return "msg.wifi_dhcp"
    if re.search(r"timeout|timed out|took too long", t):
        return "msg.wifi_timeout"
    return "msg.wifi_connect_failed"


def scan():
    s = wifi_state.stack()
    res = {"stack": s, "supported": s in SUPPORTED, "networks": []}
    if not res["supported"]:
        return res
    iface = station_iface(s)
    nets = None
    if s == "nmcli" and iface:
        nets = broker.uw_nm_scan(iface)
        saved = {p["name"] for p in broker.uw_nm_saved()}
        for n in nets or []:
            n["saved"] = n["ssid"] in saved
    elif s == "connman":
        nets = broker.uw_cm_scan()
    elif s == "iwd" and iface:
        nets = broker.uw_iwd_scan(iface)
    elif s == "wpa":
        nets = _wpa_scan()
    nets = nets or []
    if iface and any(n.get("freq") is None or n.get("signal") is None for n in nets):
        dump = {}
        for d in broker.uw_iw_dump(iface):
            if d["ssid"] not in dump or (d["signal"] or -999) > (dump[d["ssid"]]["signal"] or -999):
                dump[d["ssid"]] = d
        for n in nets:
            d = dump.get(n["ssid"])
            if d:
                n["freq"] = n.get("freq") or d["freq"]
                if n.get("signal") is None:
                    n["signal"] = d["signal"]
    best = {}
    for n in nets:                                      # one row per name: the strongest BSS
        if n["ssid"].startswith("PixelTether-"):
            continue
        n["bars"], n["band"] = bars(n.get("signal")), band(n.get("freq"))
        n["secure"] = n.get("security") != "open"
        k = n["ssid"]
        if k not in best or n["bars"] > best[k]["bars"] or (n.get("current") and not best[k].get("current")):
            n["current"] = n.get("current") or (best.get(k) or {}).get("current", False)
            best[k] = n
    res["networks"] = sorted(best.values(), key=lambda n: (not n.get("current"), -n["bars"], n["ssid"].lower()))
    for n in res["networks"]:
        n.pop("id", None)
    res["iface"] = iface
    ptlog.log("wifi networks: %d found (%s on %s)" % (len(res["networks"]), s, iface or "?"))
    return res


def current():
    s = wifi_state.stack()
    iface = station_iface(s)
    out = {"stack": s, "supported": s in SUPPORTED, "iface": iface, "ssid": None, "ip": None, "bars": 0,
           "band": None, "signal": None}
    if not iface:
        return out
    try:
        link = broker.uw_link(iface)
        ips = broker.iface_ipv4s(iface)
    except broker.BrokerError:
        return out
    out.update(ssid=link["ssid"], signal=link["signal_dbm"], bars=bars(link["signal_dbm"]),
               band=band(link["freq_mhz"]), ip=ips[0] if ips else None)
    out["saved"] = bool(out["ssid"])
    return out


def _wait_ip(iface, ssid, wait=None, sleep=time.sleep):
    end = time.monotonic() + (DHCP_WAIT if wait is None else wait)
    while True:
        link = broker.uw_link(iface)
        ips = broker.iface_ipv4s(iface)
        if link["ssid"] == ssid and ips:
            return ips[0]
        if time.monotonic() >= end:
            return None
        sleep(0.5)


def connect(req, log=None):
    """req: {"ssid", "password" (or None), "security": open|psk|sae (from the scan), "hidden": bool}.
    Returns {"connected", "ssid", "ip", "saved"} or raises WifiError with a precise message key."""
    log = log or ptlog.log
    ssid, secret = req.get("ssid"), req.get("password") or None
    kind, hidden = req.get("security") or ("psk" if secret else "open"), bool(req.get("hidden"))
    broker.v_user_ssid(ssid)
    if kind in ("wep", "eap"):
        raise WifiError("msg.wifi_unsupported_security", kind)
    if kind not in ("open", "psk", "sae"):
        raise WifiError("msg.bad_args", "security")
    if secret is not None:
        broker.v_user_secret(secret)
    if _busy():
        raise WifiError("msg.already_active", "a link or room is using the Wi-Fi")
    s = wifi_state.stack()
    if s not in SUPPORTED:
        raise WifiError("msg.wifi_system_settings", s)
    iface = station_iface(s)
    if not iface:
        raise WifiError("msg.wifi_system_settings", "no station interface")
    log("wifi connect: %s, %s, %s%s via %s" % (_tag(ssid), kind, "passphrase given" if secret else "no passphrase",
                                              ", hidden" if hidden else "", s))
    st = wifi_state.read_state()
    if st.get("radio") is False:
        wifi_state._set_radio(s, True)
        wifi_state.set_user_radio_off(False)
        iface = station_iface(s) or iface
    saved_ok = True
    with broker.masked(ssid, secret):
        if s == "nmcli":
            rc, out = broker.uw_nm_connect(iface, ssid, secret, kind, hidden)
            if rc:
                raise WifiError(classify(out), "nmcli rc %d" % rc)
        elif s == "connman":
            if kind != "open" and secret is None:
                raise WifiError("msg.wifi_wrong_password", "passphrase required")
            if secret is not None:
                broker.uw_cm_provision(ssid, secret, hidden)
            svc = None
            for _ in range(10):
                svc = [n for n in (broker.uw_cm_scan() or []) if n["ssid"] == ssid]
                if svc:
                    break
                time.sleep(1)
            if not svc:
                if secret is not None:
                    broker.uw_cm_forget(ssid)
                raise WifiError("msg.wifi_out_of_range", "no connman service")
            rc, out = broker.cm_connect(svc[0]["id"])
            if rc and "already connected" not in (out or "").lower():
                if secret is not None:
                    broker.uw_cm_forget(ssid, svc[0]["id"])
                raise WifiError(classify(out), "connmanctl rc %d" % rc)
        elif s == "iwd":
            rc, out = broker.uw_iwd_connect(iface, ssid, secret, hidden)
            if rc:
                raise WifiError(classify(out), "iwctl rc %d" % rc)
        else:
            saved_ok = _wpa_connect(ssid, secret, kind, hidden)
        ip = _wait_ip(iface, ssid)
        if ip is None and s == "wpa" and broker.uw_link(iface)["ssid"] == ssid:
            broker.uw_dhcp(iface)
            ip = _wait_ip(iface, ssid, 5.0)
    if ip is None:
        on = broker.uw_link(iface)["ssid"] == ssid
        raise WifiError("msg.wifi_dhcp" if on else "msg.wifi_timeout", "associated" if on else "not associated")
    after = wifi_state.read_state()
    wifi_state.set_network(after.get("network"), log)
    log("wifi connect: connected to %s, %s" % (_tag(ssid), "saved in the system settings" if saved_ok
                                                 else "joined (the system configuration is not writable)"))
    return {"connected": True, "ssid": ssid, "ip": ip, "saved": saved_ok}


def forget(req, log=None):
    log = log or ptlog.log
    ssid = broker.v_user_ssid(req.get("ssid"))
    if _busy():
        raise WifiError("msg.already_active", "a link or room is using the Wi-Fi")
    s = wifi_state.stack()
    if s not in SUPPORTED:
        raise WifiError("msg.wifi_system_settings", s)
    was = current().get("ssid") == ssid
    with broker.masked(ssid):
        if s == "nmcli":
            done = False
            for p in broker.uw_nm_saved():
                if p["name"] == ssid:
                    broker.uw_nm_forget(p["uuid"])
                    done = True
        elif s == "connman":
            svc = [n for n in (broker.uw_cm_scan() or []) if n["ssid"] == ssid]
            broker.uw_cm_forget(ssid, svc[0]["id"] if svc else None)
            done = True
        elif s == "iwd":
            rc, _out = broker.uw_iwd_forget(ssid)
            done = rc == 0
        else:
            done = _wpa_forget(ssid)
    if was:
        wifi_state.set_network(None, log)
    log("wifi forget: %s %s" % (_tag(ssid), "removed" if done else "was not saved"))
    return {"forgotten": done, "ssid": ssid}
