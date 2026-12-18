#!/usr/bin/env python3
"""ptctl: PixelTether backend CLI. One JSON object on stdout; exit 0 on success.

  status [--brief] | caps [--refresh] | perms | disconnect | rom-share on|off | name show|new
  diag probe | diag [--count N | --seconds S] [--pattern input60|cablelink|rom|savestate|bidir] [--size B]
       [--rate PPS] [--background] | diag status | diag cancel
  pair status | confirm | reject
  profile get | set normal|low_latency|turbo|auto
  protection check | apply | restore   (forwarded to protection.py)
  wifi-direct scan | connect <addr> | listen
  usb start [--role auto|host|device|receive|transmit|muos-link] | usb release | usb roles | usb probe
  usb power | usb power-off
  hotspot start | scan | join [--ssid S] --pass P|-   (`-` reads the passphrase from stdin)
  lan start [--peer IP] | lan peers
  cores <sub> ...   (forwarded to cores.main(argv), imported lazily)
  update check [--quick] | update apply   (in-app updater, updater.py; runs as the app's user)
  melee status [--check] | melee apply | melee remove   (Melee PortMaster port + PixelTether patch, melee.py)
  melee-prelaunch --env-file F   (pre-launch menu of the patched port; exit 0 start, 1 back to Ports, 3 menu failed)

Errors: exit != 0 and {"error": "msg.key", "detail": "..."}.
Network-changing commands need root: euid 0 -> direct; else the PortMaster launcher's PT_ESUDO
(validated) is used to re-run this script through broker.elevate_argv(); else msg.no_root.
Every privileged command runs through broker.py (closed list). Nothing is ever edited in sudoers.
"""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)



def _fast_usb_power(argv):
    """`usb power` is polled by the UI: sysfs reads only, none of the heavy modules (linkd, diag, ...),
    no caps, no firmware detection, no log line on success. None = not applicable / failed: the normal
    path then runs (and reports the error the usual way)."""
    if [a for a in argv if a != "--json"] != ["usb", "power"]:
        return None
    try:
        import net_usb
        out = net_usb.usb_power()
    except Exception:
        return None
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    _fast = _fast_usb_power(sys.argv[1:])
    if _fast is not None:
        sys.exit(_fast)

import broker  # noqa: E402
import contract  # noqa: E402
import diag  # noqa: E402
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import ptlog  # noqa: E402
from net_common import PTError  # noqa: E402

NEED_ROOT = {"wifi-direct", "usb", "hotspot", "lan", "disconnect", "wifi"}
READONLY_SUBS = {("lan", "peers"), ("usb", "roles"), ("usb", "power"), ("usb", "probe"), ("diag", "full"),
                 ("diag", "online")}   # everything else touches the supplicant / netlink


class Usage(Exception):
    pass


def err(key, detail="", code=1):
    d = {"error": key}
    if detail:
        d["detail"] = detail
    return d, code


def take(args, name, default=None, flag=False):
    if name in args:
        i = args.index(name)
        if flag:
            del args[i]
            return True
        if i + 1 >= len(args):
            raise Usage(name)
        v = args[i + 1]
        del args[i:i + 2]
        return v
    return False if flag else default


# ------------------------------------------------------------------ daemon control
ACTIVE_STATES = ("searching", "connecting", "pairing", "waiting_usb")   # a session that is not connected (yet)
STALE_AFTER = 600.0                                                        # seconds waiting without the app


def invalidate_caps():
    try:
        os.unlink(nc.spath("caps.json"))
    except OSError:
        pass


def stop_stale_session(keep_wifi_prep=False):
    """Every start command goes through here. A connected link is never touched (msg.already_active).
    Any session that is NOT connected (waiting_usb, searching, connecting, pairing, error, or a status
    left by a dead daemon) is stopped cleanly first: daemon, journal undo, session files. Returns an
    error pair or None."""
    alive, _pid = linkd.daemon_alive()
    st = nc.read_status()
    if alive and st["state"] == "connected":
        return err("msg.already_active")
    if alive or st["state"] in ACTIVE_STATES or nc.Journal().ops:
        ptlog.log("stopping the previous session (state=%s, daemon %s) before a new start"
                  % (st["state"], "alive" if alive else "gone"))
        undone, errors, hard = stop_daemon_and_restore(keep_wifi_prep)
        if hard:
            return err("msg.restore_failed", "; ".join(hard))
    nc.cleanup_stale_nm_profiles()          # no session of ours runs now: leftovers of a shutdown are removed
    invalidate_caps()
    return None


def start_daemon(req):
    r = stop_stale_session(bool(req.get("keep_prep")))
    if r:
        return r
    alive, _ = linkd.daemon_alive()
    if alive:
        return err("msg.already_active")
    nc.ensure_state_dir()
    path = nc.spath("request.json")
    nc.write_json_atomic(path, req, 0o600)
    cmd = [sys.executable, os.path.join(HERE, "linkd.py"), "--request", path, "--daemonize"]
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        return err("msg.internal", str(e))
    end = time.monotonic() + 5
    while time.monotonic() < end:
        alive, pid = linkd.daemon_alive()
        if alive and pid:
            return {"started": True, "pid": pid}, 0
        time.sleep(0.05)
    st = nc.read_status()
    return err(st["message"] if st["state"] == "error" and st["message"] else "msg.internal",
               st.get("detail") or "daemon did not start")


def stop_daemon_and_restore(keep_wifi_prep=False):
    invalidate_caps()
    undone, errors, e2 = broker.disconnect(float(os.environ.get("PT_DISCONNECT_WAIT", 15)), keep_wifi_prep)
    for n in (linkd.PIDFILE,):
        try:
            os.unlink(nc.spath(n))
        except OSError:
            pass
    linkd.protection_restore()          # every disconnect path, also when the daemon had to be killed
    nc.remove_session()
    nc.set_rom_share(True)
    s = nc.Status()
    s.set(state="error" if e2 else "idle", message="msg.restore_failed" if e2 else "msg.disconnected")
    s.flush(force=True)                  # blank status: no session_key / session_id survive
    return undone, errors, e2


def _wifi_restore():
    """The Wi-Fi exactly as it was when the app started (wifi_state baseline; Diagnostics choices kept)."""
    import wifi_state
    try:
        return wifi_state.restore(ptlog.log)
    except Exception:
        ptlog.log_exc("wifi restore")
        return []


def cmd_disconnect(args):
    undone, errors, hard = stop_daemon_and_restore()
    wifi = _wifi_restore()
    if hard:
        return err("msg.restore_failed", "; ".join(hard))
    return {"disconnected": True, "restored": undone, "wifi": wifi, "message": "msg.disconnected"}, 0


def cmd_wifi(args):
    """wifi baseline | state | restore | set radio|tether on|off (Diagnostics toggles)."""
    import wifi_state
    sub = args[0] if args else ""
    if sub == "baseline" and len(args) == 1:
        import wifi_country
        if not linkd.daemon_alive()[0] and nc.Journal().ops:
            try:
                broker.restore(nc.Journal(), ptlog.log)
            except (broker.BrokerError, PTError, OSError):
                pass
        wifi_country.learn(ptlog.log)          # app start: remember the country of the user's network
        try:
            import wifi_driver
            wifi_driver.recover(ptlog.log)     # a downloaded Wi-Fi driver left loaded by a crash: original back
        except Exception:
            ptlog.log_exc("wifi driver recover")
        return {"baseline": wifi_state.snapshot()}, 0
    if sub == "state" and len(args) == 1:
        b = wifi_state.load() or {}
        st = wifi_state.read_state()
        return {"state": st, "baseline": b.get("state"), "overrides": b.get("overrides") or {},
                "needs_repair": wifi_state.needs_repair(st),
                "user_radio_off": wifi_state.user_radio_off()}, 0
    if sub == "repair":
        rest = list(args[1:])
        iface = take(rest, "--iface", None)
        if rest:
            raise Usage("wifi repair [--iface IFACE]")
        try:
            return wifi_state.repair(iface=iface, log=ptlog.log), 0
        except (PTError, broker.BrokerError) as e:
            return err(e.key, e.detail)
    if sub == "restore" and len(args) == 1:
        return {"restored": wifi_state.restore(ptlog.log)}, 0
    if sub == "driver" and len(args) in (1, 2, 3):   # downloadable Wi-Fi drivers (wifi_driver.py)
        import wifi_driver
        act = args[1] if len(args) > 1 else "status"
        if act == "status" and len(args) <= 2:
            return wifi_driver.status(), 0
        if act == "download" and len(args) == 2:
            return wifi_driver.download(ptlog.log), 0
        if act == "remove" and len(args) == 2:
            return wifi_driver.remove(ptlog.log), 0
        if act == "load" and len(args) == 3 and args[2].isdigit():      # holder: the app's pid
            return wifi_driver.load(int(args[2]), ptlog.log), 0
        if act == "release" and len(args) == 2:
            return wifi_driver.release(ptlog.log), 0
        raise Usage("wifi driver [status|download|remove|load PID|release]")
    if sub == "band" and len(args) == 1:      # read-only: can this console create a 5 GHz room?
        import wifi_country
        return wifi_country.band_check(ptlog.log), 0
    if sub == "country" and len(args) == 1:   # Wi-Fi country: Automatic (learned) or chosen
        import wifi_country
        return {"wifi_country": wifi_country.info()}, 0
    if sub == "country" and len(args) == 3 and args[1] == "set":
        import wifi_country
        v = args[2]
        if v != "auto" and not (wifi_country.CC_RE.fullmatch(v) and v not in wifi_country.WORLD):
            return err("msg.bad_args", "country: two capital letters or auto")
        return {"wifi_country": wifi_country.set_manual(None if v == "auto" else v, ptlog.log)}, 0
    if sub == "set" and len(args) == 3 and args[1] in ("radio", "tether") and args[2] in ("on", "off"):
        try:
            st = wifi_state.set_item(args[1], args[2] == "on", ptlog.log)
        except PTError as e:
            return err(e.key, e.detail)
        except broker.BrokerError as e:
            return err(e.key, e.detail)
        return {"state": st, "item": args[1], "on": args[2] == "on"}, 0
    if sub in ("scan", "current") and len(args) == 1:      # Settings & status > Wi-Fi
        import wifi_manager
        return (wifi_manager.scan() if sub == "scan" else wifi_manager.current()), 0
    if sub in ("connect", "forget") and len(args) == 1:
        # network name and passphrase as JSON on stdin: never in argv (visible to other processes) nor logged
        import wifi_manager
        try:
            req = json.loads(sys.stdin.read(4096) or "{}")
        except ValueError:
            req = None
        if not isinstance(req, dict):
            return err("msg.bad_args", "JSON request on stdin")
        try:
            return (wifi_manager.connect(req) if sub == "connect" else wifi_manager.forget(req)), 0
        except (PTError, broker.BrokerError) as e:
            return err(e.key, e.detail)
    raise Usage("wifi baseline|state|restore|repair [--iface IFACE]|band|country [set CC|auto]|scan|current|connect|forget|"
                "set radio|tether on|off")


# ------------------------------------------------------------------ simple commands
def caps_cached(force=False, ttl=60):
    p = nc.spath("caps.json")
    if not force:
        d = nc.read_json(p)
        if d and time.time() - d.get("_t", 0) < ttl:
            d.pop("_t", None)
            return d
    d = nc.detect_caps()
    try:
        nc.ensure_state_dir()
        nc.write_json_atomic(p, dict(d, _t=time.time()))
    except OSError:
        pass
    return d


def _app_seen_age():
    try:
        return max(0.0, time.time() - os.stat(nc.spath("app_seen")).st_mtime)
    except OSError:
        return None


def _touch_app_seen():
    try:
        nc.ensure_state_dir()
        with open(nc.spath("app_seen"), "w") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def _clean_dead_session():
    """linkd is gone but the status still says searching / waiting / connected: undo what it left
    (journal, session files, status). Root directly, else through the validated elevation. True = done."""
    try:
        if nc.is_root():
            stop_daemon_and_restore()
            _wifi_restore()
            return True
        if nc.sudo_ok():
            cmd = broker.elevate_argv(os.path.abspath(__file__), ["disconnect"])
            return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=40).returncode == 0
    except Exception:
        ptlog.log_exc("clean dead session")
    return False


def cmd_status(args):
    args = list(args)
    brief = take(args, "--brief", flag=True)
    if args:
        raise Usage("status [--brief]")
    st = nc.read_status()
    alive, pid = linkd.daemon_alive()
    age = _app_seen_age()
    stale = False
    if alive:
        st["daemon_pid"] = pid
        # waiting for a cable / peer for more than 10 minutes while no app looked at it
        stale = st["state"] in ACTIVE_STATES and (age is None or age > STALE_AFTER)
    elif st["state"] in ACTIVE_STATES + ("connected",):
        ptlog.log("status: daemon is gone but the status says %s: cleaning up" % st["state"])
        if _clean_dead_session():
            st = nc.read_status()
            st["cleaned_stale"] = True
        else:
            nc.scrub_status()
            st.update(state="error", message="msg.link_down", daemon_pid=None, rtt_ms=None, jitter_ms=None,
                      paired=False, pair_code=None)
            stale = True
    st["stale"] = stale
    _touch_app_seen()
    st["session_key"] = None            # the key lives only in session.json (0600), never printed
    if brief:
        return st, 0
    if st.get("transport") == "hotspot" and st.get("role") == "host":
        h = nc.read_json(nc.spath("hotspot.json"))
        if h:
            st["hotspot"] = h
    st["capabilities"] = caps_cached()
    import net_name
    st["device_name"] = net_name.device_name()
    try:
        import net_usb
        st["usb_power"] = net_usb.usb_power()
    except Exception:
        ptlog.log_exc("status usb_power")
    return st, 0


def cmd_board(args):
    """board: R36S / RK3326 legacy-port facts and the port type (read-only, fast; used by the main menu)."""
    if args:
        raise Usage("board")
    import board
    out = {"board": board.info()}
    try:
        import wifi_driver
        out["wifi_driver"] = wifi_driver.status()   # v0.10.12: downloadable Wi-Fi driver for this console
    except Exception:
        ptlog.log_exc("wifi driver status")
    return out, 0


def cmd_caps(args):
    """Cached for 60 s (start / disconnect / name new drop the cache); --refresh forces a fresh probe."""
    return caps_cached(force="--refresh" in args), 0


def cmd_name(args):
    """name show | name new: the random device name (stored in the app's own config dir)."""
    import net_name
    sub = args[0] if args else "show"
    if sub == "show" and len(args) <= 1:
        return {"device_name": net_name.device_name()}, 0
    if sub == "new" and len(args) == 1:
        if linkd.daemon_alive()[0]:
            return err("msg.already_active", "a link is up: disconnect first")
        old = net_name.device_name()
        n = net_name.new_name()
        try:
            os.unlink(nc.spath("caps.json"))        # the cached caps carry the old name
        except OSError:
            pass
        return {"device_name": n, "previous": old}, 0
    raise Usage("name show|new")


def cmd_rom_share(args):
    if len(args) != 1 or args[0] not in ("on", "off"):
        raise Usage("rom-share on|off")
    on = args[0] == "on"
    nc.set_rom_share(on)
    st = nc.read_status()
    st["rom_share"] = on
    nc.ensure_state_dir()
    nc.write_json_atomic(nc.status_path(), st)   # daemon converges from the flag file anyway
    return {"rom_share": on}, 0


def _pop_int(args, name):
    v = take(args, name)
    return v if v is not False else None


def _diag_view(d):
    out = dict(d)
    out.pop("params", None)
    r = out.get("result")
    det = out.get("detail") or {}
    if r:                                  # flat legacy fields next to the UI block
        out.update(rtt_ms=det.get("rtt_ms"), jitter_ms=r["jitter"], loss_pct=r["loss_pct"], cpu_pct=r["cpu"],
                   p95_ms=r["p95"], count=det.get("count"), received=det.get("received"))
    return out


def cmd_diag(args):
    sub = args[0] if args and args[0] in ("status", "cancel", "probe", "full", "online") else None
    if sub:
        args = args[1:]
    if sub == "online":                     # quick TCP check to github.com:443 (no personal data sent)
        import sysreport
        return {"online": sysreport.has_internet()}, 0
    if sub == "full":                       # read-only, anonymised full system report (Tools > Diagnostics)
        import sysreport
        d = sysreport.full()
        ptlog.log("diag full: usb=%s wifi=%s" % (json.dumps(d["summary"], sort_keys=True)[:600],
                                                 json.dumps(d["wifi"], sort_keys=True)))
        return d, 0
    if sub == "probe":                      # no link needed: the USB facts for "Advanced diagnostics"
        import usbprobe
        return {"usb_probe": usbprobe.log_probe("diag")}, 0
    if sub == "status":
        d = diag.read_status()
        alive = linkd.daemon_alive()[0]
        if d.get("state") == "running" and not alive:
            d = dict(d, state="error", error="msg.link_down")
        return _diag_view(d), 0
    if sub == "cancel":
        if not linkd.daemon_alive()[0]:
            return err("msg.not_connected")
        return linkd.rpc_call("diag.cancel"), 0
    count = _pop_int(args, "--count")
    seconds = _pop_int(args, "--seconds")
    pattern = take(args, "--pattern", "input60")
    size = _pop_int(args, "--size")
    rate = _pop_int(args, "--rate")
    background = take(args, "--background", flag=True)
    if args:
        raise Usage("diag [--count N|--seconds S] [--pattern P] [--size B] [--rate R] [--background]")
    params = diag.parse_params(count, seconds, pattern, size, rate)
    if not linkd.daemon_alive()[0]:
        return err("msg.not_connected")
    r = linkd.rpc_call("diag.start", {k: params[k] for k in ("count", "seconds", "pattern", "size", "rate")})
    if "error" in r:
        return r, 1
    if background:
        return {"started": True, "state": "running", "pattern": params["pattern"]}, 0
    try:
        while True:
            time.sleep(0.2)
            d = diag.read_status()
            if d.get("state") != "running":
                break
            if not linkd.daemon_alive()[0]:
                return err("msg.link_down", "daemon ended during the diagnostic")
    except KeyboardInterrupt:
        try:
            linkd.rpc_call("diag.cancel", timeout=3)
        except PTError:
            pass
        return err("msg.diag_cancelled")
    if d.get("state") == "cancelled":
        return dict(_diag_view(d), error="msg.diag_cancelled"), 1
    if d.get("state") == "error":
        return err(d.get("error", "msg.internal"), d.get("detail", "")), 1
    return _diag_view(d), 0


def cmd_pair(args):
    sub = args[0] if args else ""
    if sub == "status":
        p = (nc.read_status().get("pair") or {}) if linkd.daemon_alive()[0] else {}
        return {"state": p.get("state", "none"), "code": p.get("code"),
                "local_confirmed": bool(p.get("local_confirmed")), "authenticated": bool(p.get("authenticated")),
                "seconds_left": p.get("seconds_left"), "error": p.get("error")}, 0
    if sub in ("confirm", "reject") and len(args) == 1:
        r = linkd.rpc_call("pair." + sub)
        if "error" in r:
            return r, 1
        return {"state": r.get("state"), "code": r.get("code"), "local_confirmed": bool(r.get("local_confirmed")),
                "authenticated": bool(r.get("authenticated")), "seconds_left": r.get("seconds_left"),
                "error": r.get("error")}, 0
    raise Usage("pair status|confirm|reject")


def cmd_profile(args):
    import net_profile
    sub = args[0] if args else ""
    alive = linkd.daemon_alive()[0]
    if sub == "get" and len(args) == 1:
        if alive:
            return linkd.rpc_call("profile.get"), 0
        return {"profile": linkd.read_profile_pref(), "session_active": linkd.game_session_active()}, 0
    if sub == "set" and len(args) == 2:
        if args[1] not in net_profile.PROFILES:
            return err("msg.bad_args", "profile")
        if alive:
            r = linkd.rpc_call("profile.set", {"profile": args[1]})
            return r, 1 if "error" in r else 0
        if linkd.game_session_active():
            return err("msg.session_active")
        linkd.write_profile_pref(args[1])      # applied (and verified) when the next session connects
        return {"profile": net_profile.canonical(args[1]), "applied": [], "unsupported": [], "failed": [], "pending": True}, 0
    raise Usage("profile get | set normal|low_latency|turbo   (auto: legacy name of low_latency)")


def cmd_perms(args):
    import net_perms
    return net_perms.report(), 0


def cmd_protection(args):
    try:
        import protection
    except Exception:
        return err("msg.protection_refused", "protection module unavailable")
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rv = protection.main(list(args), out=buf)
    except SystemExit as e:
        rv = e.code if isinstance(e.code, int) else 0
    except Exception as e:
        return err("msg.internal", "protection: %s" % e)
    try:
        obj = json.loads(buf.getvalue().strip())
        if isinstance(obj, dict):
            return obj, 1 if "error" in obj else (rv if isinstance(rv, int) else 0)
    except ValueError:
        pass
    return err("msg.internal", buf.getvalue()[:200])


# ------------------------------------------------------------------ transports
def cmd_wifi_direct(args):
    sub = args.pop(0) if args else ""
    import net_wfd

    def valid_peer(a):
        return nc.MAC_RE.fullmatch(a) or net_wfd.ssid_of_addr(a)

    flags = {a for a in args if a in ("--auto", "--decline", "--ask")}
    args = [a for a in args if a not in flags]
    band = None
    if sub == "listen" and "--band" in args:            # Diagnostics > Wi-Fi band: --band 5 | --band 2.4
        i = args.index("--band")
        band = args[i + 1] if i + 1 < len(args) else None
        if band not in ("5", "2.4"):
            return err("msg.bad_args", "band")
        args = args[:i] + args[i + 2:]
    call = None
    if sub == "listen" and args[:1] == ["--call"]:
        if len(args) != 2 or not net_wfd.CALL_RE.fullmatch(args[1]):
            return err("msg.bad_args", "call id")
        call, args = args[1], []
    if sub == "connect" and (len(args) != 1 or not valid_peer(args[0])):
        return err("msg.bad_args", "peer address")
    if sub == "stop":                   # automatic search: end one announcement, keep the Wi-Fi preparation
        _u, _e, hard = stop_daemon_and_restore(keep_wifi_prep=True)
        return ({"stopped": True}, 0) if not hard else err("msg.restore_failed", "; ".join(hard))
    if sub == "listen" and "--ask" in flags:
        band = None                    # v0.8.4: rooms are 2.4 GHz only (reliability over speed)
        alive, pid = linkd.daemon_alive()
        st = nc.read_status()
        prev = nc.read_json(nc.spath("request.json"), {}) or {}
        if alive and prev.get("action") == "listen" and prev.get("ask") and st["state"] not in ("connected", "error"):
            ptlog.log("listen: the room is already %s (daemon %s alive): kept, not restarted"
                      % (st["state"] or "starting", pid))
            return {"started": False, "pid": pid, "already": True}, 0
    if sub in ("scan", "connect", "listen"):
        # (Wi-Fi to Wi-Fi: the radio-on / network-left preparation stays, no reconnect in between)
        r = stop_stale_session(keep_wifi_prep=True)            # a session that is not connected is stopped first
        if r:
            return r
    # Wi-Fi Direct = real P2P when the supplicant has it, otherwise an access-point link (net_wfd).
    mode = net_wfd.wifi_direct_mode() if sub in ("scan", "connect", "listen") else None
    if mode == "none":
        return err("msg.p2p_unsupported")
    if sub == "listen" and mode == "join-only":
        # proven earlier: no access point can be created here; the UI shows msg.wifi_ap_unsupported
        return err("msg.wifi_ap_unsupported", net_wfd.ap_unsupported() or "")
    if sub == "scan":
        # Wi-Fi selected: radio on + leave the current network (kept in wifi_prep.json: the session that
        # follows adopts it, a disconnect or the next non-Wi-Fi start restores it)
        net_wfd.prepare_wifi(nc.Journal(nc.spath(nc.WIFI_PREP)), ptlog.log)
        try:
            me = net_wfd.own_id()
        except Exception:
            me = None
        try:
            radio5 = broker.band5_room().get("radio_5ghz")
        except Exception:
            radio5 = None
        return {"peers": net_wfd.scan(), "self_id": me, "radio_5ghz": radio5}, 0
    if sub == "connect":
        peer = args[0] if net_wfd.ssid_of_addr(args[0]) else args[0].lower()
        req = {"transport": "wifi-direct", "action": "connect", "peer": peer}
        if "--auto" in flags:
            req["keep_prep"] = True
        if "--decline" in flags:
            req.update(decline=True, keep_prep=True)
        return start_daemon(req)
    if sub == "listen":
        req = {"transport": "wifi-direct", "action": "listen"}
        if band == "5":
            req["band"] = "5"
        if call:
            req["call"] = call
        if "--auto" in flags or call:
            req["keep_prep"] = True
        if "--ask" in flags:            # a room: the host answers "<name> wants to link. Accept?"; the Wi-Fi
            req.update(ask=True, keep_prep=True)    # preparation stays for the next listen (room kept)
        return start_daemon(req)
    if sub == "restore":                # leaving Wi-Fi without a session: network back, radio as it was
        alive = linkd.daemon_alive()[0]
        if alive and nc.read_status().get("state") != "connected":
            stop_daemon_and_restore()                 # leaving the screen ends an attempt at once
        _u, errors = nc.Journal(nc.spath(nc.WIFI_PREP)).undo_all(ptlog.log)
        try:
            import wifi_driver
            wifi_driver.release(ptlog.log)            # downloaded Wi-Fi driver: original back (or at the link's end)
        except Exception:
            ptlog.log_exc("wifi driver release")
        wifi = _wifi_restore()
        return ({"restored": True, "wifi": wifi}, 0) if not errors else err("msg.restore_failed", "; ".join(errors))
    raise Usage("wifi-direct scan|connect <addr> [--auto|--decline]|listen [--ask] [--call <id>] [--auto] "
                "[--band 5|2.4]|stop|restore")


def cmd_usb(args):
    sub = args[0] if args else ""
    try:
        out, code = _cmd_usb(args)
    except (PTError, broker.BrokerError) as e:
        if sub == "start":
            _log_probe("usb start failed: %s %s" % (e.key, e.detail))
        raise
    if sub == "start" and code != 0 and isinstance(out, dict):
        _log_probe("usb start failed: %s %s" % (out.get("error"), out.get("detail", "")))
    return out, code


def _log_probe(why):
    try:
        import usbprobe
        usbprobe.log_probe(why)
    except Exception:
        ptlog.log_exc("usb probe")


def _cmd_usb(args):
    sub = args.pop(0) if args else ""
    import net_usb
    if sub == "release":
        if linkd.daemon_alive()[0]:
            return err("msg.already_active")
        invalidate_caps()
        return {"released": net_usb.release_gadget()}, 0
    if sub == "power":                 # read-only, sysfs only: the UI polls it (normally the fast path)
        return net_usb.usb_power(), 0
    if sub == "probe":                 # read-only diagnostics dump, also written to the log
        import usbprobe
        return usbprobe.full_probe(), 0
    if sub == "power-off":             # device role, no link: the port stops giving power
        if linkd.daemon_alive()[0]:
            return err("msg.already_active")
        invalidate_caps()
        return net_usb.power_off(nc.Journal()), 0
    if sub == "roles":                 # read-only: what this console can do and the power state
        return {"usb_roles": net_usb.usb_roles(), "power": net_usb.power_state()}, 0
    if sub != "start":
        raise Usage("usb start|release|roles|power|power-off|probe")
    role = take(args, "--role", "auto")
    if role not in ("auto", "host", "device", "receive", "transmit", "muos-link", "otg"):
        return err("msg.bad_args", "role")
    import net_muos
    gadget_detail = None
    if role == "muos-link":
        # muOS Device Link owns the cable: never our gadget / role switch, never a muOS setting write
        try:
            net_muos.preflight()
        except nc.PTError as e:
            return err(e.key, e.detail)
    elif net_muos.owns_usb():
        return err("msg.muos_link_active", "muOS Device Link owns the USB port: use --role muos-link")
    else:
        # None = gadget mode works or can still be brought up by the preparation the daemon runs
        # (configfs mount, modprobe, device role); else exactly what is missing
        gadget_detail = net_usb.gadget_unavailable_detail()
        if gadget_detail and not net_usb.host_link_capable():
            return err("msg.usb_unsupported", gadget_detail)
    if role in ("transmit", "receive", "otg") and linkd.daemon_alive()[0] and nc.read_status().get("transport") == "usb":
        # the same option pressed again / the screen re-entered: keep the running session as it is (its
        # gadget may be enumerated or linked); no power re-check, no teardown
        try:
            cur = linkd.rpc_call("usb.current", timeout=3.0)
        except PTError:
            cur = None
        if isinstance(cur, dict) and cur.get("role") == role and not cur.get("pending"):
            ptlog.log("usb start --role %s: already the running session (%s): kept" % (role, cur.get("state")))
            return {"ok": True, "role": role, "kept": True, "state": cur.get("state")}, 0
    if role == "transmit":             # refuse BEFORE starting anything when power is present / unknown
        if not net_usb.host_link_capable():
            return err("msg.usb_unsupported", "no usb ethernet host drivers and no usbfs")
        net_usb.check_transmit()
    if role in ("receive", "device") and gadget_detail:
        return err("msg.usb_unsupported", gadget_detail)
    if role == "otg" and gadget_detail and not net_usb.host_link_capable():
        return err("msg.usb_unsupported", gadget_detail)
    if linkd.daemon_alive()[0] and role in ("transmit", "receive", "otg") and nc.read_status().get("transport") == "usb":
        # in-place switch of the running USB session (power was re-checked above for transmit: a
        # refusal leaves the receive session running)
        return linkd.rpc_call("usb.role", {"role": role}), 0
    r, code = start_daemon({"transport": "usb", "action": "start", "role": role})
    if code == 0:                      # report "waiting_usb" as soon as the daemon got that far
        end = time.monotonic() + float(os.environ.get("PT_USB_START_WAIT", 6.0))
        st = nc.read_status()
        while time.monotonic() < end and st["state"] in ("idle", "searching") and linkd.daemon_alive()[0]:
            time.sleep(0.1)
            st = nc.read_status()
        if st["state"] == "error" and st.get("message") and not linkd.daemon_alive()[0]:
            return err(st["message"], st.get("detail") or "usb setup failed")
        r["state"] = st["state"]
        if st["state"] == "waiting_usb":
            r["message"] = "msg.waiting_usb"
    return r, code


def cmd_hotspot(args):
    sub = args.pop(0) if args else ""
    import net_hotspot
    if sub == "scan":
        return {"ssids": net_hotspot.scan_ssids()}, 0
    if sub == "start":
        if not net_hotspot.softap_possible():
            return err("msg.softap_unsupported")
        ssid, pw = net_hotspot.new_credentials()
        r, code = start_daemon({"transport": "hotspot", "action": "start", "ssid": ssid, "passphrase": pw})
        if code == 0:
            r.update(ssid=ssid, passphrase=pw)
        return r, code
    if sub == "join":
        ssid = take(args, "--ssid")
        pw = take(args, "--pass")
        if pw == "-":
            pw = sys.stdin.readline().strip()
        if not pw:
            return err("msg.bad_args", "passphrase")
        if not ssid:
            found = net_hotspot.scan_ssids()
            if not found:
                return err("msg.peer_not_found", "no PixelTether hotspot in range")
            ssid = found[0]
        return start_daemon({"transport": "hotspot", "action": "join", "ssid": ssid, "passphrase": pw})
    raise Usage("hotspot start|scan|join")


def cmd_lan(args):
    sub = args.pop(0) if args else ""
    import net_lan
    if sub == "peers":
        return {"peers": net_lan.discover()}, 0
    if sub != "start":
        raise Usage("lan start|peers")
    if not (nc.default_route_iface() or os.environ.get("PT_LAN_LOCAL_IP")):
        return err("msg.no_lan")
    req = {"transport": "lan", "action": "start"}
    peer = take(args, "--peer")
    if peer:
        req["peer_ip"] = peer
    return start_daemon(req)


def cmd_test_loopback(args):
    """Hidden, only with PT_ALLOW_TEST=1: a transport that changes nothing on the system."""
    if os.environ.get("PT_ALLOW_TEST") != "1":
        raise Usage("unknown command")
    req = {"transport": "test-loopback", "action": "start", "local": take(args, "--local", "127.0.0.1"),
           "peer": take(args, "--peer", "127.0.0.2"), "role": take(args, "--role", "host")}
    m = take(args, "--marker")
    if m:
        req["marker"] = m
    return start_daemon(req)


def cmd_cores(args):
    try:
        import cores
    except Exception:
        return err("msg.cores_unavailable")
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rv = cores.main(list(args))
    except SystemExit as e:
        rv = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except Exception as e:
        return err("msg.internal", "cores: %s" % e)
    if isinstance(rv, dict):
        return rv, 1 if "error" in rv else 0
    code = rv if isinstance(rv, int) else 0
    text = buf.getvalue().strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj, code
    except ValueError:
        pass
    return ({"output": text} if code == 0 else {"error": "msg.internal", "detail": text[:200]}), code


def cmd_update(args):
    try:
        import updater
    except Exception as e:
        return err("msg.internal", "updater: %s" % e)
    out, code = updater.main(list(args))
    if args[:1] == ["check"] and isinstance(out, dict):
        try:                                   # v0.10.12: newest Wi-Fi driver catalog (drivers added after a release)
            import wifi_driver
            wifi_driver.refresh_catalog(ptlog.log)
            out["wifi_driver"] = wifi_driver.status()
        except Exception:
            ptlog.log_exc("wifi driver catalog")
    return out, code


def cmd_melee(args):
    """melee status [--check] | apply | remove: the Melee PortMaster port + the PixelTether patch (melee.py)."""
    try:
        import melee
    except Exception as e:
        return err("msg.internal", "melee: %s" % e)
    return melee.main(list(args))


def cmd_melee_prelaunch(args):
    """melee-prelaunch --env-file F: the pre-launch menu (UI) before the game starts. Exit 0 start, 1 back to
    Ports, 3 the menu could not run (the launcher then starts the game as stock)."""
    args = list(args)
    f = take(args, "--env-file")
    if not f or args:
        raise Usage("melee-prelaunch --env-file F")
    try:
        import melee
    except Exception as e:
        return err("msg.internal", "melee: %s" % e, 3)
    return melee.prelaunch(f)


COMMANDS = {"melee": cmd_melee, "melee-prelaunch": cmd_melee_prelaunch, "status": cmd_status, "caps": cmd_caps, "board": cmd_board, "diag": cmd_diag, "pair": cmd_pair, "profile": cmd_profile,
            "perms": cmd_perms, "protection": cmd_protection, "disconnect": cmd_disconnect,
            "rom-share": cmd_rom_share, "name": cmd_name, "wifi-direct": cmd_wifi_direct, "wifi": cmd_wifi, "usb": cmd_usb,
            "hotspot": cmd_hotspot, "lan": cmd_lan, "cores": cmd_cores, "update": cmd_update, "_test-loopback": cmd_test_loopback}


def run_cmd(argv):
    args = [a for a in argv if a != "--json"]
    if not args:
        raise Usage("command required")
    cmd, rest = args[0], args[1:]
    if cmd not in COMMANDS:
        raise Usage("unknown command " + cmd)
    try:
        return COMMANDS[cmd](rest)
    except PTError as e:
        return err(e.key, e.detail)
    except broker.BrokerError as e:
        return err(e.key, e.detail)


def reexec_elevated(argv):
    """Re-run this script as root through the broker (validated PT_ESUDO). Returns an error pair
    only when it cannot; on success the process is replaced."""
    try:
        cmd = broker.elevate_argv(os.path.abspath(__file__), argv)
    except broker.BrokerError as e:
        return err(e.key, e.detail)
    try:
        os.execvp(cmd[0], cmd)
    except OSError as e:
        return err("msg.no_root", "cannot execute %s: %s" % (cmd[0], e))
    return err("msg.no_root", "elevation did not start")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    plain = [a for a in argv if a != "--json"]
    cmd = plain[0] if plain else ""
    sub = plain[1] if len(plain) > 1 else ""
    ptlog.log("ptctl %s (euid=%d)" % (ptlog.redact_argv(["ptctl"] + plain), os.geteuid()))
    if cmd in NEED_ROOT and (cmd, sub) not in READONLY_SUBS and not nc.is_root():
        if nc.sudo_ok():
            out, code = reexec_elevated(argv)
        else:
            out, code = err("msg.no_root")
    else:
        try:
            out, code = run_cmd(argv)
        except Usage as e:
            out, code = err("msg.bad_args", "usage: " + str(e), 2)
        except Exception as e:
            ptlog.log_exc("ptctl " + cmd)
            out, code = err("msg.internal", "%s: %s" % (type(e).__name__, e))
    if code != 0 and isinstance(out, dict) and out.get("error"):
        line = "ptctl %s: %s %s" % (cmd or "?", out["error"], out.get("detail", ""))
        line = ptlog.redact_text(line).replace("\n", " ").replace("\r", " ").strip()[:400]
        ptlog.log("ptctl result code=%s %s" % (code, line))
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
