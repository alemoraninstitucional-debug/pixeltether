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
USER_PREFS = "wifi_user_prefs.json"
ITEMS = ("radio", "network", "tether")


def _prefs_path():
    d = os.environ.get("PIXELTETHER_CONF_DIR")
    if d:
        return os.path.join(d, USER_PREFS)
    return nc.spath(USER_PREFS)


def user_radio_off():
    """True only when the user explicitly turned Wi-Fi off in Settings & status > Wi-Fi."""
    d = nc.read_json(_prefs_path())
    return bool(isinstance(d, dict) and d.get("radio_off") is True)


def set_user_radio_off(off):
    p = _prefs_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        nc.write_json_atomic(p, {"radio_off": bool(off), "t": int(time.time())})
    except OSError:
        pass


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
        nm_devs = broker.nm_wifi_devices()
        if nm_devs is not None and (nm_devs or broker.nm_radio_state() is not None):
            return "nmcli"
        if broker.iwd_devices():
            return "iwd"
        if nc.find_sta_ctrl():
            return "wpa"
        if broker.muos_net_present():
            return "wpa"                # muOS always runs wpa_supplicant; it may just be stopped right now
    except (broker.BrokerError, OSError):
        pass
    return "none"


def read_state():
    """{"stack", "radio", "network", "tether", ...}; None = unknown (never restored)."""
    f = _fake_path()
    if f:
        d = nc.read_json(f) or {}
        out = {k: d.get(k) for k in ("stack",) + ITEMS}
        for k in ("rfkill_soft", "rfkill_hard", "nm_radio", "nm_devices", "nm_iface", "nm_managed"):
            if k in d:
                out[k] = d[k]
        return out
    st = {"stack": stack(), "radio": None, "network": None, "tether": None,
          "rfkill_soft": None, "rfkill_hard": None}
    try:
        rf = broker.rfkill_wifi_state()
        blocked = rf.get("soft_blocked")
        hard = rf.get("hard_blocked")
        st["rfkill_soft"] = blocked
        st["rfkill_hard"] = hard
        s = st["stack"]
        if s == "connman":
            st["radio"] = bool(broker.cm_powered()) and blocked is not True and hard is not True
            st["tether"] = bool(broker.cm_tethering())
            st["network"] = _cm_current() if st["radio"] else None
        elif s == "nmcli":
            devs = broker.nm_wifi_devices() or []
            dev = broker.nm_wifi_device() or (devs[0]["device"] if devs else None)
            dev_state = next((d["state"] for d in devs if d["device"] == dev), None)
            r = broker.nm_radio_state()
            st["nm_radio"] = r
            st["nm_iface"] = dev
            st["nm_managed"] = None if dev_state is None else (dev_state != "unmanaged")
            st["nm_devices"] = devs
            st["radio"] = None if r is None else (r and blocked is not True and hard is not True
                                                  and dev_state != "unmanaged")
            usable = dev if dev_state not in ("unavailable", "unmanaged", None) else None
            ap = broker.nm_active_ap(usable) if usable else None
            st["tether"] = ap is not None
            st["tether_ref"] = ap
            cur = broker.nm_active_wifi(usable) if usable else None
            st["network"] = cur if cur and cur != ap else None
        elif s == "iwd":
            dev = broker.iwd_devices()[0]
            st["radio"] = None if blocked is None else (not blocked and hard is not True)
            st["network"] = broker.iwd_connected(dev)
        elif s == "wpa":
            st["radio"] = None if blocked is None else (not blocked and hard is not True)
            ctrl = nc.find_sta_ctrl()
            if ctrl:
                with nc.Ctrl(ctrl) as c:
                    out = c.cmd("STATUS")
                st["network"] = "wpa" if "wpa_state=COMPLETED" in out else None
            else:
                st["network"] = None              # supplicant not running (muOS service stopped)
        else:
            st["radio"] = None if blocked is None else (not blocked and hard is not True)
    except (broker.BrokerError, OSError, IndexError) as e:
        ptlog.log("wifi state: cannot read everything (%s)" % e)
    return st


def load():
    return nc.read_json(nc.spath(BASELINE)) or None


def _save(d):
    nc.ensure_state_dir()
    nc.write_json_atomic(nc.spath(BASELINE), d)


def snapshot(force=False):
    """App start: remember the Wi-Fi state. Not while a session of ours (or a crashed journal)
    still holds the Wi-Fi: the previous baseline is kept then."""
    import linkd
    alive = linkd.daemon_alive()[0]
    prep = nc.Journal(nc.spath(nc.WIFI_PREP)).ops
    jops = nc.Journal().ops
    if (alive or prep or jops) and not force and load():
        ptlog.log("wifi baseline: a session / Wi-Fi preparation is active, the launch baseline is kept")
        return load()
    st = read_state()
    if st.get("radio") is True and not _fake_path():
        set_user_radio_off(False)
    ov = {"radio": False} if (not _fake_path() and user_radio_off() and st.get("radio") is False) else {}
    d = {"state": st, "overrides": ov, "t": int(time.time())}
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
    if on:
        if broker.rfkill_wifi_blocked() is True:
            broker.rfkill_wifi(False)
        if s == "connman":
            broker.cm_enable_wifi()
        elif s == "nmcli":
            broker.nm_radio(True)
            for dev in broker.nm_wifi_devices() or []:
                if dev["state"] in ("unmanaged", "unavailable"):
                    broker.nm_device_set_managed(dev["device"], True)
                if nc.iface_exists(dev["device"]):
                    broker.link_set(dev["device"], True)
        return
    if s == "connman":
        broker.cm_disable_wifi()
    elif s == "nmcli":
        broker.nm_radio(False)
    else:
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
        ctrl = nc.find_sta_ctrl()
        if not ctrl and broker.muos_net_present():
            broker.muos_network_start()           # muOS reconnects its saved profiles by itself
            return
        if not ctrl:
            raise nc.PTError("msg.wifi_system_settings", "no wpa_supplicant control socket to reconnect")
        with nc.Ctrl(ctrl) as c:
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
    if s == "none" and want.get("stack") not in (None, "none"):
        s = want.get("stack")
    done = []
    try:
        need_on = (cur.get("radio") is False or cur.get("rfkill_soft") is True
                   or (s == "nmcli" and (cur.get("nm_radio") is False or cur.get("nm_managed") is False)))
        if want.get("radio") is True and need_on:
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
            # Never leave Wi-Fi off unless the user turned it off in the Wi-Fi section on purpose
            # (PT_WIFI_FAKE unit tests still exercise the launch-off baseline path directly).
            if _fake_path() or ov.get("radio") is False or user_radio_off():
                _set_radio(s, False)
                done.append("radio off")
            else:
                log("wifi restore: keeping Wi-Fi on (user did not turn it off in PixelTether)")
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
        set_user_radio_off(False)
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
        set_user_radio_off(not on)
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


def needs_repair(st=None):
    """True when rfkill is soft-blocked or NM radio is disabled (or NM wifi device is
    unavailable/unmanaged) while the user did NOT turn Wi-Fi off in the app."""
    if user_radio_off():
        return False
    if _fake_path():
        st = st if st is not None else read_state()
        return bool(st.get("rfkill_soft") is True or st.get("nm_radio") is False)
    try:
        import linkd
        if linkd.daemon_alive()[0] or nc.Journal(nc.spath(nc.WIFI_PREP)).ops:
            return False
    except Exception:
        pass
    st = st if st is not None else read_state()
    if st.get("rfkill_hard") is True:
        return False
    if st.get("rfkill_soft") is True or st.get("nm_radio") is False:
        return True
    try:
        if broker.muos_net_present() and not broker.sta_ctrl_present():
            return True                           # muOS Wi-Fi service stopped (left so by an older version)
    except (broker.BrokerError, OSError):
        pass
    devs = st.get("nm_devices") or []
    if devs and all(d.get("state") in ("unavailable", "unmanaged") for d in devs):
        return True
    return False


def repair(iface=None, log=None):
    """Unblock rfkill, enable NM radio, set Wi-Fi device managed and bring link up (restarting
    NetworkManager only if NM still refuses). Clears user_radio_off and updates baseline."""
    log = log or ptlog.log
    import linkd
    if linkd.daemon_alive()[0]:
        raise nc.PTError("msg.already_active", "a link or room is using the Wi-Fi")
    res = broker.wifi_repair(iface)
    set_user_radio_off(False)
    after = read_state()
    if res.get("repaired"):
        b = load() or {"state": after, "overrides": {}, "t": int(time.time())}
        b["state"]["radio"] = True
        if after.get("stack") and after.get("stack") != "none":
            b["state"]["stack"] = after["stack"]
        if b.get("overrides", {}).get("radio") is False:
            b["overrides"]["radio"] = True
        _save(b)
    log("wifi repair: repaired=%s nm_restarted=%s hard_blocked=%s steps=%s"
        % (res.get("repaired"), res.get("nm_restarted"), res.get("hard_blocked"), res.get("steps")))
    out = dict(res)
    out["state"] = after
    out["needs_repair"] = needs_repair(after)
    out["user_radio_off"] = user_radio_off()
    return out
