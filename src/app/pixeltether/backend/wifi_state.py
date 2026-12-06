"""Wi-Fi baseline: the Wi-Fi state when the app started, restored exactly when a link is left (stdlib only).

At launch the app calls `ptctl wifi baseline`: radio on/off, the network the console is on and the
user's own tethering / hotspot on/off are written to wifi_baseline.json (state dir). Opening Wi-Fi
switches the radio on and leaves the network (net_wfd.prepare_wifi, journaled); leaving it stops our
link and access point (journals) and then restore() puts back the baseline:
  radio off at launch -> off again; radio on -> on, and the launch network reconnected;
  the user's own tethering that was on -> on again (off when it was off).
The Diagnostics toggles (`ptctl wifi set radio|tether on|off`) apply at once and become the baseline
of that item ("override"): leaving keeps what the user chose there.
Stacks: ConnMan (connmanctl), NetworkManager (nmcli), iwd (iwctl) and a plain wpa_supplicant (control
socket); rfkill for the radio where the stack has no switch of its own. Everything through broker.py.
Unknown items (None) are never touched. Test hook: PT_WIFI_FAKE=<json file> replaces the system
(PT_ALLOW_TEST=1 only): {"radio": bool, "network": str|null, "tether": bool|null, "stack": str}.
"""
import json
import os
import time

import broker
import net_common as nc
import ptlog

BASELINE = "wifi_baseline.json"
ITEMS = ("radio", "network", "tether")


def _fake_path():
    if os.environ.get("PT_ALLOW_TEST") == "1":
        return os.environ.get("PT_WIFI_FAKE") or None
    return None


def _cm_current():
    import net_wfd
    return net_wfd._cm_current(skip_prefix=True)


def stack():
    f = _fake_path()
    if f:
        return (nc.read_json(f) or {}).get("stack", "fake")
    try:
        if broker.cm_wifi_present():
            return "connman"
        if broker.nm_wifi_device():
            return "nmcli"
        if broker.iwd_devices():
            return "iwd"
        if nc.find_sta_ctrl():
            return "wpa"
    except (broker.BrokerError, OSError):
        pass
    return "none"


def read_state():
    """{"stack", "radio", "network", "tether"}; None = unknown (never restored)."""
    f = _fake_path()
    if f:
        d = nc.read_json(f) or {}
        return {k: d.get(k) for k in ("stack",) + ITEMS}
    st = {"stack": stack(), "radio": None, "network": None, "tether": None}
    try:
        blocked = broker.rfkill_wifi_blocked()
        s = st["stack"]
        if s == "connman":
            st["radio"] = bool(broker.cm_powered()) and blocked is not True
            st["tether"] = bool(broker.cm_tethering())
            st["network"] = _cm_current() if st["radio"] else None
        elif s == "nmcli":
            dev = broker.nm_wifi_device()
            r = broker.nm_radio_state()
            st["radio"] = None if r is None else (r and blocked is not True)
            ap = broker.nm_active_ap(dev) if dev else None
            st["tether"] = ap is not None
            st["tether_ref"] = ap
            cur = broker.nm_active_wifi(dev) if dev else None
            st["network"] = cur if cur and cur != ap else None
        elif s == "iwd":
            dev = broker.iwd_devices()[0]
            st["radio"] = None if blocked is None else not blocked
            st["network"] = broker.iwd_connected(dev)
        elif s == "wpa":
            st["radio"] = None if blocked is None else not blocked
            ctrl = nc.find_sta_ctrl()
            with nc.Ctrl(ctrl) as c:
                out = c.cmd("STATUS")
            st["network"] = "wpa" if "wpa_state=COMPLETED" in out else None
        else:
            st["radio"] = None if blocked is None else not blocked
    except (broker.BrokerError, OSError, IndexError) as e:
        ptlog.log("wifi state: cannot read everything (%s)" % e)
    return st


def load():
    return nc.read_json(nc.spath(BASELINE)) or None


def _save(d):
    nc.ensure_state_dir()
    nc.write_json_atomic(nc.spath(BASELINE), d)


def snapshot(force=False):
    """App start: remember the Wi-Fi state. Not while a session of ours runs (its Wi-Fi is not the
    user's): the previous baseline is kept then."""
    import linkd
    alive = linkd.daemon_alive()[0]
    prep = nc.Journal(nc.spath(nc.WIFI_PREP)).ops
    if (alive or prep) and not force and load():
        ptlog.log("wifi baseline: a session / Wi-Fi preparation is active, the launch baseline is kept")
        return load()
    st = read_state()
    d = {"state": st, "overrides": {}, "t": int(time.time())}
    _save(d)
    ptlog.log("wifi baseline at launch: stack=%s radio=%s network=%s tether=%s" % (
        st.get("stack"), st.get("radio"), "yes" if st.get("network") else "none", st.get("tether")))
    return d


def _set_radio(s, on):
    f = _fake_path()
    if f:
        d = nc.read_json(f) or {}
        d["radio"] = on
        if not on:
            d["network"], d["tether"] = None, False
        nc.write_json_atomic(f, d)
        return
    if on and broker.rfkill_wifi_blocked():
        broker.rfkill_wifi(False)
    if s == "connman":
        broker.cm_enable_wifi() if on else broker.cm_disable_wifi()
    elif s == "nmcli":
        broker.nm_radio(on)
    elif not on:
        broker.rfkill_wifi(True)


def _connect(s, ref):
    f = _fake_path()
    if f:
        d = nc.read_json(f) or {}
        d["network"] = ref
        nc.write_json_atomic(f, d)
        return
    if s == "connman":
        broker.cm_connect(ref)
    elif s == "nmcli":
        broker.nm_conn("up", ref)
    elif s == "iwd":
        broker.iwd_reconnect(broker.iwd_devices()[0], ref)
    elif s == "wpa":
        with nc.Ctrl(nc.find_sta_ctrl()) as c:
            c.cmd("RECONNECT")


def _set_tether(s, on, ref=None):
    f = _fake_path()
    if f:
        d = nc.read_json(f) or {}
        d["tether"] = on
        nc.write_json_atomic(f, d)
        return True
    if s == "connman":
        broker.cm_tether_saved(on)
        return True
    if s == "nmcli" and ref:
        broker.nm_conn_uuid("up" if on else "down", ref)
        return True
    return False                       # iwd / wpa / hostapd: the user's own AP is not managed here


def restore(log=None):
    """Put the launch baseline back (after our journals were undone). Returns the list of changes."""
    log = log or ptlog.log
    b = load()
    if not b:
        return []
    want, ov = b.get("state") or {}, b.get("overrides") or {}
    cur = read_state()
    s = cur.get("stack")
    done = []
    try:
        if want.get("radio") is True and cur.get("radio") is False:
            _set_radio(s, True)
            done.append("radio on")
            cur = read_state()
        if want.get("radio") is not False:
            if want.get("tether") is True and cur.get("tether") is False:
                if _set_tether(s, True, want.get("tether_ref")):
                    done.append("tethering on")
            elif want.get("tether") is False and cur.get("tether") is True:
                if _set_tether(s, False, cur.get("tether_ref")):
                    done.append("tethering off")
            if want.get("network") and cur.get("network") != want["network"] and not want.get("tether"):
                _connect(s, want["network"])
                done.append("network reconnected")
        if want.get("radio") is False and cur.get("radio") is True:
            _set_radio(s, False)
            done.append("radio off")
    except (broker.BrokerError, OSError) as e:
        log("wifi restore: %s" % e)
        done.append("error: %s" % e)
    log("wifi restore to the %s: %s" % ("launch state" if not ov else "launch state + Diagnostics choices (%s)"
                                        % ", ".join(sorted(ov)), ", ".join(done) or "nothing to change"))
    return done


def set_network(ref, log=None):
    """Settings & status > Wi-Fi: the network the user joined (ref: the stack's reference, as read_state()
    gives it) or forgot (None) becomes the baseline network: leaving a room brings the console back to it."""
    log = log or ptlog.log
    b = load() or {"state": read_state(), "overrides": {}, "t": int(time.time())}
    b["state"]["network"] = ref
    if ref:
        b["state"]["radio"] = True
    b.setdefault("overrides", {})["network"] = bool(ref)
    _save(b)
    log("settings: Wi-Fi network %s by the user; it is the new baseline (kept on exit)"
        % ("joined" if ref else "forgotten"))
    return b


def set_item(item, on, log=None):
    """Diagnostics toggle: apply now and make it the baseline of that item (kept on exit)."""
    log = log or ptlog.log
    if item not in ("radio", "tether"):
        raise nc.PTError("msg.bad_args", "wifi set radio|tether on|off")
    b = load() or {"state": read_state(), "overrides": {}, "t": int(time.time())}
    cur = read_state()
    s = cur.get("stack")
    if item == "radio":
        _set_radio(s, on)
    elif not _set_tether(s, on, cur.get("tether_ref") or b["state"].get("tether_ref")):
        raise nc.PTError("msg.wifi_tether_unmanaged", s)
    after = read_state()
    b["state"][item] = on
    if item == "radio" and not on:
        b["state"]["network"] = None
    if item == "tether" and after.get("tether_ref"):
        b["state"]["tether_ref"] = after["tether_ref"]
    b.setdefault("overrides", {})[item] = on
    _save(b)
    log("diagnostics: Wi-Fi %s set %s by the user; it is the new baseline (kept on exit)"
        % ("radio" if item == "radio" else "tethering", "on" if on else "off"))
    return after
