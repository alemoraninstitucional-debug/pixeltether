#!/usr/bin/env python3
"""linkd: PixelTether session daemon (survives UI exit).

Started by ptctl (`linkd.py --request FILE --daemonize`): double fork + setsid, pidfile
/tmp/pixeltether/linkd.pid held with flock for the daemon's whole life.

Owns the session: runs the transport setup (journaling every system change), then keeps
the link alive: answers echo probes on UDP 47771 and sends one probe every PT_PROBE_INTERVAL
(2 s) to compute rtt / jitter / loss over a sliding window and to detect peer loss. Status is
rewritten atomically about once a second (sleep-based timers, no busy loops).

State machine: searching -> connecting -> connected <-> error (peer lost / link down).
On SIGTERM/SIGINT (ptctl disconnect) every journaled change is undone and resources freed.
The USB gadget is the one deliberate exception (see net_usb.py): kept across sessions.

v0.7 additions
  * pairing (net_pair): DH over the echo channel; state "pairing" + pair_code until both consoles
    confirmed (`ptctl pair confirm`); only then "connected" with session_id / session_key.
  * session_id / session_key are NEVER in status.json: they go to session.json (0600, next to
    status.json) ONLY while state == "connected" and are removed on every other state,
    disconnect, crash recovery (daemon start, ptctl status/disconnect) and daemon exit.
  * protection.apply on first connect, protection.restore on every exit path and at start.
  * a tiny local RPC (state_dir/rpc/*.req -> *.res, closed command list, same-user files only)
    carries ptctl pair / profile / diag requests into this process. Nothing from the network
    reaches it.

v0.8: link.sock (linksock.py) next to status.json (+ "@pixeltether-link" for the default dir) answers
the cores with the link info (peer, local address, transport, session id/key while connected) and a
reason when there is no link (not_linked / link_lost). SO_PEERCRED: root, our uid or the player.
The daemon is independent of the UI: double fork + setsid, SIGHUP ignored, so closing the app (or
its process group / session) leaves the link up; only `ptctl disconnect` (SIGTERM) ends it.

Test-only: transport "test-loopback" and PT_TEST_* overrides need PT_ALLOW_TEST=1
(PT_NO_PAIR=1 skips pairing there; PT_PROTECTION_FAKE=<file.py> replaces protection.py).
"""
import collections
import fcntl
import importlib.util
import json
import os
import secrets
import signal
import statistics
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import broker  # noqa: E402
import contract  # noqa: E402
import diag  # noqa: E402
import net_pair  # noqa: E402
import ptlog  # noqa: E402
import net_profile  # noqa: E402
import net_common as nc  # noqa: E402
from net_common import Cancelled, PTError  # noqa: E402
from net_echo import Echo  # noqa: E402


def own_display_name():
    """This console's name for the pairing hello (the room guest/host sees it); None when unknown."""
    try:
        import net_name
        return net_pair.clean_name(net_name.device_name())
    except Exception:
        return None

PIDFILE = "linkd.pid"
LOGFILE = "linkd.log"


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def allow_test():
    return os.environ.get("PT_ALLOW_TEST") == "1"


def daemon_alive():
    """(alive, pid): the daemon holds an flock on the pidfile for its whole life."""
    try:
        fd = os.open(nc.spath(PIDFILE), os.O_RDONLY)
    except OSError:
        return False, None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                pid = int(os.read(fd, 32).decode().strip() or 0)
            except ValueError:
                pid = None
            return True, pid
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False, None
    finally:
        os.close(fd)


class Stats:
    """Sliding window of probe results (rtt ms or None for lost)."""

    def __init__(self, n=20):
        self.w = collections.deque(maxlen=n)

    def add(self, rtt):
        self.w.append(rtt)

    def clear(self):
        self.w.clear()

    def values(self):
        ok = [r for r in self.w if r is not None]
        if not self.w:
            return None, None, None
        loss = 100.0 * (len(self.w) - len(ok)) / len(self.w)
        if not ok:
            return None, None, round(loss, 1)
        jit = (sum(abs(a - b) for a, b in zip(ok, ok[1:])) / (len(ok) - 1)) if len(ok) > 1 else 0.0
        return round(statistics.median(ok), 3), round(jit, 3), round(loss, 1)



# ------------------------------------------------------------------ local RPC (ptctl -> linkd)
RPC_MAX = 4096


def rpc_dir():
    return nc.spath("rpc")


def rpc_call(cmd, args=None, timeout=10.0):
    """ptctl side: ask the running daemon. Raises PTError(msg.not_connected) when there is none."""
    if not daemon_alive()[0]:
        raise PTError("msg.not_connected")
    nc.ensure_state_dir()
    d = rpc_dir()
    os.makedirs(d, mode=0o755, exist_ok=True)
    rid = uuid.uuid4().hex
    nc.write_json_atomic(os.path.join(d, rid + ".tmp"), {"cmd": cmd, "args": args or {}})
    os.replace(os.path.join(d, rid + ".tmp"), os.path.join(d, rid + ".req"))
    res = os.path.join(d, rid + ".res")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if os.path.exists(res):
            out = nc.read_json(res)
            try:
                os.unlink(res)
            except OSError:
                pass
            if out is not None:
                return out
        time.sleep(0.03)
    raise PTError("msg.internal", "linkd did not answer " + cmd)


def game_session_active():
    """True while a game/link session of a core is running. The frontend/core (or the UI) creates
    the OPTIONAL marker file <state_dir>/game_active for the duration of the game; profile changes
    are refused meanwhile (msg.session_active). Nothing writes it today: its absence is harmless
    (profile changes are then allowed, the normal case)."""
    return os.path.exists(nc.spath("game_active"))


def read_profile_pref(transport=None):
    d = nc.read_json(nc.spath("profile.pref"), {}) or {}
    p = d.get("profile")
    if transport == "usb":                  # the connection modes are for Wi-Fi links only
        return "normal"
    return net_profile.canonical(p) if p in net_profile.PROFILES else net_profile.default_profile(transport)


def write_profile_pref(profile):
    nc.ensure_state_dir()
    nc.write_json_atomic(nc.spath("profile.pref"), {"profile": net_profile.canonical(profile)})


# ------------------------------------------------------------------ protection hooks (contract section 6)
def _protection_module():
    if allow_test() and os.environ.get("PT_PROTECTION_FAKE"):
        try:
            spec = importlib.util.spec_from_file_location("pt_protection_fake", os.environ["PT_PROTECTION_FAKE"])
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            return m, None
        except Exception:
            return None, None
    try:
        import protection
    except Exception:
        return None, None
    ctx = None
    try:
        import cores
        ctx = cores.Ctx(os.environ.get("PIXELTETHER_FW_ROOT") or "/", cores._app_dir())
    except Exception:
        pass
    return protection, ctx


def protection_call(name, log=None):
    """protection.apply / protection.restore, never raising. Returns the status block
    {"applied", "suspended", "refused"}; a missing module means nothing applied."""
    blank = {"applied": False, "suspended": [], "refused": []}
    mod, ctx = _protection_module()
    fn = getattr(mod, name, None) if mod else None
    if fn is None:
        return blank
    try:
        r = fn(ctx)
    except Exception as e:
        if log:
            log("protection.%s failed: %r" % (name, e))
        return dict(blank, refused=["error"]) if name == "apply" else blank
    if not isinstance(r, dict):
        return blank
    return {"applied": bool(r.get("applied")) and name == "apply",
            "suspended": list(r.get("suspended") or []), "refused": list(r.get("refused") or [])}


def protection_restore(log=None):
    return protection_call("restore", log)


def pair_required():
    return not (allow_test() and os.environ.get("PT_NO_PAIR") == "1")


class RoomWifiWatch:
    """Phone room joined through the station supplicant (muOS): field, RG34XXSP on muOS 2606: about 55 s after
    joining, every game, the console left the phone's Wi-Fi ("console left (timeout)" in the room log) and only
    came back when the PixelTether app was opened again; linkd noticed nothing (a phone room answers no heartbeat).
    Every 2 s this reads the supplicant STATUS (read-only). When the console is no longer on the room it logs what
    the supplicant says (state, SSID, network id: a disconnect, or another program choosing another network),
    selects the room's network again (the network PixelTether added and journaled) and puts the room address
    back if it was removed, so the game can continue within the room's 10 s silence limit."""

    PERIOD = 2.0
    RESELECT_EVERY = 4.0

    def __init__(self, daemon, ctrl, nid, ssid, iface, local_ip):
        self.d, self.ctrl, self.nid, self.ssid = daemon, ctrl, nid, ssid
        self.iface, self.local_ip = iface, local_ip
        self.next_at = 0.0
        self.lost_at = None
        self.last_select = 0.0
        self.last_note = None
        self.losses = 0

    @classmethod
    def for_link(cls, daemon, link):
        extra = link.get("extra") or {}
        if extra.get("mode") != "hostapd" or not extra.get("ssid"):
            return None
        for op in reversed(daemon.journal.ops):
            if op.get("op") == "wpa_net" and op.get("ctrl") and isinstance(op.get("id"), int):
                return cls(daemon, op["ctrl"], op["id"], extra["ssid"], link.get("iface"), link.get("local_ip"))
        return None

    def _status(self):
        try:
            with nc.Ctrl(self.ctrl, timeout=1) as c:
                out = c.cmd("STATUS")
        except Exception as e:
            return {"error": "%s: %s" % (type(e).__name__, str(e)[:80])}
        st = {}
        for line in out.splitlines():
            k, sep, v = line.partition("=")
            if sep:
                st[k.strip()] = v.strip()
        return st

    def tick(self, now):
        if now < self.next_at:
            return
        self.next_at = now + self.PERIOD
        st = self._status()
        on_room = st.get("wpa_state") == "COMPLETED" and st.get("ssid") == self.ssid
        if on_room:
            if self.lost_at is not None:
                self.d.log("wifi watch: back on the phone room after %.1f s" % (now - self.lost_at))
                self.lost_at = None
                self.last_note = None
            self._ensure_ip()
            return
        note = "wpa_state=%s ssid=%s id=%s%s" % (st.get("wpa_state", "?"), st.get("ssid", "-"), st.get("id", "-"),
                                                  (" " + st["error"]) if "error" in st else "")
        if self.lost_at is None:
            self.lost_at = now
            self.losses += 1
            self.d.log("wifi watch: the console left the phone room (%s), loss %d" % (note, self.losses))
            self.last_note = note
        elif note != self.last_note:
            self.d.log("wifi watch: still off the phone room (%s)" % note)
            self.last_note = note
        if "error" not in st and now - self.last_select >= self.RESELECT_EVERY:
            self.last_select = now
            try:
                with nc.Ctrl(self.ctrl, timeout=1) as c:
                    r = c.cmd("SELECT_NETWORK %d" % self.nid)
                self.d.log("wifi watch: selected the phone room network again (%s)" % r[:20])
            except Exception as e:
                self.d.log("wifi watch: could not select the phone room network: %s" % str(e)[:80])

    def _ensure_ip(self):
        if not self.iface or not self.local_ip:
            return
        try:
            if self.local_ip in broker.iface_ipv4s(self.iface):
                return
            rc, out = broker.set_ip(self.iface, "%s/%d" % (self.local_ip, contract.PREFIX_LEN))
            self.d.log("wifi watch: room address %s was gone from %s, added again (rc %s)" % (self.local_ip, self.iface, rc))
        except Exception as e:
            self.d.log("wifi watch: room address check failed: %s" % str(e)[:80])


class RoomGoneWatch:
    """Phone room: the phone closed the room (or its group is gone). Field 2026-12-12: after the room closed the
    console still said "connected" until Settings > Disconnect. Every 5 s a ping to the phone (read-only); after
    20 s without an answer and without the room's network, the link ends by itself (Wi-Fi restored)."""

    PERIOD = 5.0
    GONE_AFTER = 20.0

    def __init__(self, daemon, peer_ip, iface):
        self.d, self.peer_ip, self.iface = daemon, peer_ip, iface
        self.next_at = 0.0
        self.fail_since = None

    def tick(self, now):
        if now < self.next_at or not self.peer_ip:
            return False
        self.next_at = now + self.PERIOD
        try:
            ok = broker.ping_answers(self.peer_ip)
        except Exception:
            ok = False
        if ok:
            self.fail_since = None
            return False
        if self.fail_since is None:
            self.fail_since = now
            return False
        if now - self.fail_since >= self.GONE_AFTER:
            self.d.log("phone room: no answer from the phone for %.0f s: the room is closed, ending the link"
                       % (now - self.fail_since))
            return True
        return False


class Daemon:
    def __init__(self, req):
        self.req = req
        self.stop = False
        self.status = nc.Status({"transport": None if req.get("transport") == "test-loopback" else req.get("transport")})
        if req.get("transport") == "test-loopback":
            self.status.set(transport="lan")
        self.journal = nc.Journal()
        self.echo = Echo()
        self.lockfd = None
        self.pairing = None
        self.paired = False
        self.session_id = None
        self.key_hex = None
        self.fail_key = None
        self.diag = None
        self.sink = None
        self.link = None
        self.probe_override = None
        self.connected_once = False
        self.ever_linked = False         # link.sock: "link_lost" (was linked) vs "not_linked"
        self.session_written = False
        self.linksock = None

    # ------------------------------------------------------------ link info for the cores
    def link_info(self):
        """link.sock reply (called from the link.sock thread: reads only)."""
        d = dict(self.status.d)
        state = d.get("state")
        linked = state == "connected"
        reason = "linked" if linked else ("link_lost" if self.ever_linked or d.get("message") in (
            "msg.peer_lost", "msg.link_down") else "not_linked")
        out = {"service": "linkd", "pid": os.getpid(), "state": state, "reason": reason,
               "message": d.get("message")}
        for k in ("role", "transport", "usb_via", "usb_stack", "local_ip", "peer_ip", "peer_name", "qos",
                  "rom_share", "profile"):
            out[k] = d.get(k)
        is_android = d.get("peer_kind") == "android_host"
        out["peer_kind"] = "android_host" if is_android else "console"
        if is_android:
            out["server_port"] = contract.SERVER_PORT
        sid, key = self.session_id, self.key_hex
        if linked and self.session_written and sid and key:
            out["session_id"], out["session_key"] = sid, key
        return out

    def start_linksock(self):
        try:
            import linksock
            srv = linksock.LinkInfoServer(self.link_info, lambda m: self.log("link.sock: " + m))
            if srv.start():
                self.linksock = srv
        except Exception:
            ptlog.log_exc("link.sock start")

    def stop_linksock(self):
        if self.linksock:
            self.linksock.stop()
            self.linksock = None

    # ------------------------------------------------------------ plumbing
    def log(self, msg):
        ptlog.log("linkd: %s" % msg)
        try:
            p = nc.spath(LOGFILE)
            if os.path.exists(p) and os.path.getsize(p) > 65536:
                os.replace(p, p + ".1")
            with open(p, "a") as f:
                f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))   # never a key or passphrase
        except OSError:
            pass

    def _sig(self, signum, frame):
        if signum in (signal.SIGTERM, signal.SIGINT):
            self.stop = True

    def lock(self):
        nc.ensure_state_dir()
        fd = os.open(nc.spath(PIDFILE), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        nc._chown(nc.spath(PIDFILE))
        self.lockfd = fd
        return True

    # ------------------------------------------------------------ transports
    def setup(self, ctx):
        r = self.req
        t, a = r.get("transport"), r.get("action")
        if t == "wifi-direct":
            import net_p2p
            import net_wfd
            net_wfd.prepare_wifi(ctx.journal, ctx.log)      # radio on, network left; restored on disconnect
            # Real P2P is preferred; without it (or for an "ap:<ssid>" peer found by the scan) the
            # same commands fall back to an access-point link with identical result shapes.
            if a == "listen":
                return net_wfd.listen(ctx, r.get("call"), r.get("band"))   # AP when any AP backend works (visible to all guests)
            if net_wfd.ssid_of_addr(r.get("peer")):
                return net_wfd.setup_connect(ctx, r.get("peer"))
            return net_p2p.setup_connect(ctx, r.get("peer"))
        if t == "usb":
            import net_usb
            return net_usb.setup(ctx, r.get("role"), hotplug=True)
        if t == "hotspot":
            import net_hotspot
            if a == "join":
                return net_hotspot.setup_guest(ctx, r.get("ssid"), r.get("passphrase"))
            return net_hotspot.setup_host(ctx, r.get("ssid"), r.get("passphrase"))
        if t == "lan":
            import net_lan
            return net_lan.setup(ctx, r.get("peer_ip"))
        if t == "test-loopback" and allow_test():
            ctx.echo.open(r["local"])
            if r.get("marker"):
                self.journal.add("rm", path=r["marker"])
                with open(r["marker"], "w") as f:
                    f.write("x")
            link = {"transport": "lan", "role": r.get("role", "host"), "iface": r.get("iface"),
                    "local_ip": r["local"], "peer_ip": r["peer"], "peer_name": "test"}
            if r.get("muos_beacons"):        # simulated Device Link: the peer "beacons" while this file exists
                bf = r["muos_beacons"]
                link.update(transport="usb", usb_via="mulink", peer_name=None, muos_peer={
                    "beacons": lambda: os.path.exists(bf), "n_ifaces": 1,
                    "stats": lambda: {"beacons_in": 1 if os.path.exists(bf) else 0, "simulated": True}})
            return link
        raise PTError("msg.bad_args", "unknown transport")

    # ------------------------------------------------------------ main
    def run(self):
        if not self.lock():
            return 3
        signal.signal(signal.SIGTERM, self._sig)
        signal.signal(signal.SIGINT, self._sig)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        signal.signal(signal.SIGUSR1, self._sig)
        # a previous session may have left things behind (crash): undo first
        self.journal.undo_all(self.log)
        # Wi-Fi prepared by the search (radio on, network left): a Wi-Fi session adopts it so its own
        # disconnect restores it; any other transport restores it right now
        prep = nc.Journal(nc.spath(nc.WIFI_PREP))
        if prep.ops:
            if self.req.get("transport") == "wifi-direct" and self.req.get("keep_prep"):
                pass        # automatic search: the Wi-Fi screen restores it when it is left (wifi-direct restore)
            elif self.req.get("transport") == "wifi-direct":
                self.journal.ops.extend(prep.ops)
                self.journal._save()
                prep.ops = []
                prep._save()
            else:
                prep.undo_all(self.log)
        protection_restore(self.log)
        nc.remove_session()
        nc.set_rom_share(True)
        try:
            os.makedirs(rpc_dir(), mode=0o755, exist_ok=True)
            nc._chown(rpc_dir())
        except OSError:
            pass
        self.status.set(state="searching", daemon_pid=os.getpid(), message="msg.searching")
        self.status.flush(force=True)
        self.start_linksock()
        ctx = nc.Ctx(self.journal, self.status, self._cancel_or_role_change, self.log, self.echo)
        final = ("idle", "msg.disconnected")
        fail_detail = None
        try:
            if self.req.get("transport") == "usb":
                self.run_usb(ctx)
            else:
                link = self.setup(ctx)
                self.serve(link)
            if self.fail_key:
                final = ("error", self.fail_key)
            elif self.giveup:
                final = ("error", "msg.peer_lost")
        except Cancelled:
            pass
        except PTError as e:
            self.log("setup failed: %s" % e)
            final = ("error", e.key)
            fail_detail = e.detail or None
            if self.req.get("transport") == "usb":
                import usbprobe
                usbprobe.log_probe("usb setup failed: %s %s" % (e.key, e.detail))
        except Exception as e:  # never leave a half-configured system
            self.log("unexpected: %r" % (e,))
            ptlog.log_exc("linkd")
            final = ("error", "msg.internal")
        finally:
            self.shutdown_session()
            self._wait_nm()
            undone, errors = self.journal.undo_all(self.log)
            for e in errors:
                self.log("restore error: " + e)
            if errors:
                final = ("error", "msg.restore_failed")
            if self.req.get("transport") == "wifi-direct" and not self.req.get("keep_prep"):
                try:
                    import wifi_state
                    wifi_state.restore(self.log)
                except Exception:
                    ptlog.log_exc("linkd wifi restore")
            protection_restore(self.log)
            try:
                import wifi_driver
                wifi_driver.after_link(self.log)          # a downloaded Wi-Fi driver nobody holds: original back
            except Exception:
                ptlog.log_exc("linkd wifi driver")
            nc.remove_session()
            nc.set_rom_share(True)
            self.status.set(state=final[0], message=final[1], transport=None, role=None, iface=None,
                            local_ip=None, peer_ip=None, peer_name=None, since=None, rtt_ms=None,
                            jitter_ms=None, loss_pct=None, daemon_pid=None, rom_share=True, usb_warning=None, usb_hint=None, usb_power=None, usb_via=None,
                            paired=False, pair_code=None, profile="normal", qos=False, peer_kind=None,
                            protection={"applied": False, "suspended": [], "refused": []},
                            pair=nc.blank_status()["pair"])
            if final[0] == "error" and fail_detail:
                self.status.set(detail=fail_detail)        # why (never a secret): shown in the UI error
            self.status.flush(force=True)
            self.stop_linksock()
            try:
                os.unlink(nc.spath(PIDFILE))
            except OSError:
                pass
        return 0

    giveup = False
    unplugged = False
    pending_role = None
    _link_up_at = None

    def _cancel_or_role_change(self):
        """Ctx.cancelled: stop, or a `usb start --role ...` arrived for the running USB session (the
        wait loops of net_usb call ctx.check() about once a second, so rpc is polled here too).
        OTG cable: while waiting, the ID pin is watched too; when it flips the side the setup runs
        again on the other side (both stay possible while unplugged)."""
        if self.stop:
            return True
        if self.req.get("transport") == "usb":
            self.poll_rpc()
            if self.pending_role is None and self.req.get("role") == "otg":
                self.otg_watch()
        return self.pending_role is not None

    otg_host_lost = 0
    host_gone_at = None          # monotonic time of the last "usb link gone" while this side was the host
    drop_hint = None             # "msg.usb_cable_drops" once the enumerate-and-vanish pattern was seen
    _drops = None
    REENUM_SECONDS = 5.0         # after a link gone as host: wait this long for the peer to come back
    LOST_POLLS = 3               # ~1 poll/s with no host signal before presenting our gadget again
    LOST_POLLS_AFTER_GONE = 5    # ... and right after a link gone as host (debounce: no side flapping)

    @property
    def drops(self):
        if self._drops is None:
            import net_usb
            self._drops = net_usb.DropWatch()
        return self._drops

    def note_drop(self, now, where):
        """The peer vanished while this side was the host: count it; at the pattern, show the hint."""
        if self.drops.gone(now):
            n = self.drops.count(now)
            self.drop_hint = "msg.usb_cable_drops"
            self.log("usb: power-drop suspicion (hypothesis, not measured): the other console enumerated and "
                     "vanished within %.0f s %d times in %.0f s while this console was the host giving power (%s); "
                     "hint shown: swap the cable direction so the other console gives power"
                     % (self.drops.QUICK, n, self.drops.WINDOW, where))
            self.status.set(usb_hint=self.drop_hint)
            self.status.flush(force=True)

    def otg_watch(self):
        st = self.status.d
        if st.get("state") not in ("searching", "waiting_usb") or st.get("usb_attach") == "configured":
            self.otg_host_lost = 0
            return
        import net_usb
        host, why = net_usb.id_pin_host()
        side = st.get("usb_detected")
        now = time.monotonic()
        if host:
            self.drops.up(now)
        if side == "device" and host:
            self.log("usb otg: the ID pin now makes this console the host (%s): switching sides" % why)
            self.pending_role = "otg"
        elif side == "host" and not host:
            self.otg_host_lost += 1
            recent = self.host_gone_at is not None and now - self.host_gone_at < 30.0
            need = self.LOST_POLLS_AFTER_GONE if recent else self.LOST_POLLS
            if self.otg_host_lost >= need:               # no host signal for ~need s: present the gadget again
                self.log("usb otg: no host signal for %d s (%s): presenting our gadget again" % (need, why))
                self.note_drop(now, "vanished before the link came up")
                self.pending_role = "otg"
                self.otg_host_lost = 0
        else:
            self.otg_host_lost = 0

    def wait_reenumerate(self):
        """After a "usb link gone" while host (OTG cable): give the peer REENUM_SECONDS to come back on the
        bus before this side tears down and presents its own gadget (no flapping between the sides)."""
        import net_usb
        secs = _f("PT_USB_REENUM_S", self.REENUM_SECONDS)
        t0 = time.monotonic()
        while not self.stop and self.pending_role is None:
            host, why = net_usb.id_pin_host()
            if host:
                self.log("usb otg: the other console is back on the bus after %.1f s (%s): staying host"
                         % (time.monotonic() - t0, why))
                return True
            if time.monotonic() - t0 >= secs:
                break
            self.poll_rpc()
            time.sleep(0.5)
        self.log("usb otg: the other console did not come back within %.0f s after the link was lost" % secs)
        return False

    def run_usb(self, ctx):
        """USB hot-plug: once the user picked an option keep waiting for the cable (waiting_usb), link
        the moment it is plugged, go back to waiting_usb on unplug and link again on replug. Every
        round starts from the journal state before it, so roles/addresses are restored on unplug and
        the TRANSMIT power check runs again before the host role is set."""
        while not self.stop:
            mark = len(self.journal.ops)
            self.pending_role = None
            link = None
            try:
                link = self.setup(ctx)
            except Cancelled:
                if self.pending_role is None:
                    raise
            if link is not None:
                self.unplugged = False
                host_round = link.get("role") == "host"
                if host_round:
                    self.drops.up(time.monotonic(), restart=True)
                self.serve(link)
                if self.stop or self.fail_key or self.giveup:
                    return
                if self.pending_role is None and not self.unplugged:
                    return
                if self.unplugged and host_round:
                    now = time.monotonic()
                    self.host_gone_at = now
                    self.note_drop(now, "link lost %.0f s after it came up" % (now - (self._link_up_at or now)))
            if self.pending_role is not None:        # `usb start --role X` on the running session
                role, self.pending_role = self.pending_role, None
                self.log("usb: switching this session to %s" % role)
                self.reset_after_unplug(mark)
                if role == "transmit":               # stop the gadget cleanly before becoming host
                    import net_usb
                    net_usb.release_gadget()
                self.req["role"] = role
                continue
            self.log("usb cable unplugged: waiting for it again")
            self.reset_after_unplug(mark)
            if (self.req.get("role") == "otg" and self.host_gone_at is not None
                    and time.monotonic() - self.host_gone_at < 2.0):
                self.wait_reenumerate()          # debounce: the setup below decides the side again

    def reset_after_unplug(self, mark):
        self.shutdown_session()
        protection_restore(self.log)
        nc.remove_session()
        nc.set_rom_share(True)
        self.session_written = False
        self.connected_once = False
        self.pairing, self.paired, self.session_id, self.key_hex = None, False, None, None
        self.diag = None
        self.link = None
        for e in self.journal.undo_since(mark):
            self.log("restore error: " + e)
        self.status.set(state="waiting_usb", message="msg.waiting_usb", role=None, iface=None, local_ip=None,
                        peer_ip=None, peer_name=None, since=None, rtt_ms=None, jitter_ms=None, loss_pct=None,
                        rom_share=True, paired=False, pair_code=None, profile="normal", qos=False,
                        usb_via=None, usb_warning=None, usb_hint=self.drop_hint, peer_kind=None, protection={"applied": False, "suspended": [], "refused": []},
                        pair=nc.blank_status()["pair"])
        self.status.flush(force=True)

    def shutdown_session(self):
        close = (self.link or {}).get("close")          # usb: stop the muOS-protocol bridge threads
        if close:
            try:
                close()
            except Exception:
                ptlog.log_exc("link close")
        self.key_hex = None
        if self.diag:
            self.diag.stop()
        if self.sink:
            self.sink.close()
            self.sink = None
        self.echo.diag_ok = False
        self.echo.close()

    # ------------------------------------------------------------ session establishment
    def start_session_services(self, bind, target, iface):
        """Called once pairing is done and the peer answered: diag service, protection, profile."""
        self.echo.diag_ok = True
        self.diag = diag.Manager(bind, target, iface)
        try:
            self.sink = diag.Sink(bind, target, iface=iface)
        except OSError as e:
            self.log("diag sink unavailable: %s" % e)
        st = self.status
        st.set(protection=protection_call("apply", self.log))
        prof = read_profile_pref(self.link["transport"])
        res = net_profile.apply(self.journal, iface, self.link["transport"], prof)
        self.profile_result = res
        self.probe_override = res.get("probe_interval")
        st.set(profile=prof, qos=res["qos"])

    profile_result = None

    def pair_view(self, now, since):
        """status.pair: pairing.view() + seconds left while the user is asked."""
        left = None
        if since is not None:
            left = max(0, int(_f("PT_PAIR_TIMEOUT", 120.0) - (now - since)))
        return self.pairing.view(left)

    # ------------------------------------------------------------ RPC handlers
    def poll_rpc(self):
        d = rpc_dir()
        try:
            names = [n for n in os.listdir(d) if n.endswith(".req")]
        except OSError:
            return
        owners = {0, os.geteuid()}
        try:
            owners.add(os.stat(nc.state_dir()).st_uid)
        except OSError:
            pass
        for n in names[:8]:
            p = os.path.join(d, n)
            try:
                if os.lstat(p).st_uid not in owners or os.path.getsize(p) > RPC_MAX:
                    os.unlink(p)
                    continue
                req = nc.read_json(p)
                os.unlink(p)
            except OSError:
                continue
            try:
                out = self.handle_rpc(req)
            except PTError as e:
                out = {"error": e.key, "detail": e.detail}
            except Exception as e:
                out = {"error": "msg.internal", "detail": type(e).__name__}
            try:
                nc.write_json_atomic(os.path.join(d, n[:-4] + ".res"), out)
            except OSError:
                pass

    def handle_rpc(self, req):
        if not isinstance(req, dict) or not isinstance(req.get("args", {}), dict):
            return {"error": "msg.bad_args"}
        cmd, args = req.get("cmd"), req.get("args", {})
        st = self.status
        if cmd == "usb.current":
            return {"role": self.req.get("role") if self.req.get("transport") == "usb" else None,
                    "pending": self.pending_role, "state": st.d.get("state")}
        if cmd == "usb.role":
            if self.req.get("transport") != "usb" or args.get("role") not in ("transmit", "receive", "otg"):
                return {"error": "msg.bad_args", "detail": "usb.role"}
            if args["role"] == self.req.get("role") and self.pending_role is None:
                # the same option again (or the screen re-entered): never tear down a session that is
                # waiting, enumerating or already linked; only a DIFFERENT role restarts it
                self.log("usb: %s requested again: keeping the running session (state %s)"
                         % (args["role"], st.d.get("state")))
                return {"ok": True, "role": args["role"], "kept": True}
            self.pending_role = args["role"]
            return {"ok": True, "role": args["role"]}
        if cmd == "pair.confirm":
            if not self.pairing or self.pairing.state != "pending":
                return {"error": "msg.not_connected", "detail": "no pairing waiting"}
            self.pairing.confirm()
            self.pump_pairing(time.monotonic(), force=True)
            return self.pairing.view()
        if cmd == "pair.reject":
            if not self.pairing or self.pairing.finished_bad or self.paired:
                return {"error": "msg.not_connected", "detail": "no pairing waiting"}
            for dgram in self.pairing.reject() * 3:
                self.echo.send_ctrl(dgram, self.target)
            self.fail_key = "msg.pair_rejected"
            self.stop = True
            return self.pairing.view()
        if cmd == "profile.get":
            return {"profile": st.d["profile"], "pref": read_profile_pref(), "session_active": game_session_active()}
        if cmd == "profile.set":
            p = args.get("profile")
            if p not in net_profile.PROFILES:
                return {"error": "msg.bad_args", "detail": "profile"}
            p = net_profile.canonical(p)
            if game_session_active():
                return {"error": "msg.session_active"}
            write_profile_pref(p)
            if st.d["state"] != "connected" or not self.paired:
                return {"profile": p, "applied": [], "unsupported": [], "failed": [], "pending": True}
            res = net_profile.apply(self.journal, self.link.get("iface"), self.link["transport"], p)
            self.profile_result = res
            self.probe_override = res.get("probe_interval")
            st.set(profile=p, qos=res["qos"])
            return {"profile": p, "applied": res["applied"], "unsupported": res["unsupported"],
                    "failed": res["failed"], "qos": res["qos"], "experimental": res["experimental"]}
        if cmd == "diag.start":
            if st.d["state"] != "connected" or not self.diag:
                return {"error": "msg.not_connected"}
            params = diag.parse_params(args.get("count"), args.get("seconds"), args.get("pattern", "input60"),
                                       args.get("size"), args.get("rate"))
            self.diag.start(params)
            return {"started": True, "params": params}
        if cmd == "diag.status":
            return self.diag.status() if self.diag else {"state": "none"}
        if cmd == "diag.cancel":
            if self.diag and self.diag.running:
                self.diag.cancel.set()
                return {"cancelling": True}
            return {"cancelling": False}
        return {"error": "msg.bad_args", "detail": "unknown command"}

    # ------------------------------------------------------------ pairing pump
    def pump_pairing(self, now, force=False):
        """Send hello/confirm datagrams (every 0.5 s while unpaired) and process incoming ones."""
        pr = self.pairing
        if pr is None:
            return
        for data, ip in self.echo.ctrl[:]:
            for r in pr.on_message(data):
                self.echo.send_ctrl(r, self.target)
        del self.echo.ctrl[:]
        if (force or now >= self.next_hello) and not self.paired:
            for d in pr.tick():
                self.echo.send_ctrl(d, self.target)
            self.next_hello = now + 0.5

    next_hello = 0.0
    target = None

    # ------------------------------------------------------------ stock muOS Device Link peer
    # A muOS console with Device Link on and PixelTether NOT running bridges usblink0 and beacons
    # (MUOSLINK, answered by net_mulink.Bridge) but never answers the PixelTether echo / pairing
    # datagrams. After PT_MUOS_STOCK_WAIT seconds of beacons without any PixelTether datagram the peer is
    # taken as stock muOS: no pairing (nobody to pair with), "connected" while its beacons keep coming,
    # and the session key published for our cores is the one the muOS side's cores derive from the two
    # link addresses (contract.muos_link_session, cores' pt_muos_link.h). A PixelTether datagram later
    # (the app was opened on the muOS console) switches to the normal pairing.
    def muos_stock_begin(self, link, why):
        mp0 = link.get("muos_peer") or {}
        lo, pe = link["local_ip"], link["peer_ip"]
        if mp0.get("wire"):                       # utun: programs use loopback, muOS derives from the wire
            try:
                w = mp0["wire"]()
                if w and w[0] and w[1]:
                    lo, pe = w
            except Exception:
                pass
        ids = contract.muos_link_session(lo, pe)
        if ids is None:
            self.log("muos peer: cannot derive the Device Link session from %s / %s" % (lo, pe))
            return False
        mp = link["muos_peer"]
        self.peer_kind = "muos"
        self.pairing = None
        self.paired = True
        self.session_id, self.key_hex = ids
        self.log("muos peer: %s; records %s; peer gadget interfaces %s -> stock muOS Device Link: no PixelTether "
                 "pairing, linked through Device Link (cores use the address-derived Device Link session)"
                 % (why, mp["stats"](), mp.get("n_ifaces") if mp.get("n_ifaces") is not None else "unknown"))
        self.status.set(peer_kind="muos", peer_name=self.status.d.get("peer_name") or "muOS",
                        pair_code=None, pair=nc.blank_status()["pair"])
        return True

    def muos_stock_end(self, link, why):
        """PixelTether answered from the muOS console: pair the normal way."""
        self.log("muos peer: %s: PixelTether runs there too, switching to PixelTether pairing" % why)
        self.peer_kind = "pixeltether"
        self.paired, self.session_id, self.key_hex = False, None, None
        if self.session_written:
            nc.remove_session()
            self.session_written = False
        if pair_required():
            self.pairing = net_pair.Pairing(auto=True)
        else:
            self.paired = True
            self.session_id, self.key_hex = secrets.token_hex(8), secrets.token_hex(32)
        self.status.set(peer_kind="pixeltether", state="connecting", message="msg.connecting")

    def _wait_nm(self, limit=None):
        """Field 2026-12-12 (dArkOS): NetworkManager was restarting when the link ended, every nmcli step of the
        restore failed and the console stayed off the home network. Wait for it (up to 20 s) when it is installed."""
        used = any(o.get("op") == "nm_ap" or o.get("tool") == "nmcli" for o in self.journal.ops)
        if not used or not nc.which("nmcli") or broker._test_mode():
            return                                   # only when this link went through NetworkManager
        end = time.monotonic() + (limit if limit is not None else _f("PT_NM_WAIT", 20.0))
        while broker.nm_wifi_devices() is None and time.monotonic() < end:
            time.sleep(1.0)
        if broker.nm_wifi_devices() is None:
            self.log("restore: NetworkManager did not answer within the wait; restoring anyway")

    def _is_phone_room(self, link=None):
        if self.peer_kind == "android_host":
            return True
        if isinstance(link, dict):
            if link.get("peer_kind") == "android_host":
                return True
            ssid = (link.get("extra") or {}).get("ssid")
            if isinstance(ssid, str) and ssid.startswith(contract.PHONE_PREFIX):
                return True
        peer = self.req.get("peer")
        return isinstance(peer, str) and peer.startswith("ap:" + contract.PHONE_PREFIX)

    def serve(self, link):
        """The session on an established link. A console hosting its own Wi-Fi room (AP mode) also answers DHCP
        there with the guest address, so a phone can join the room the way a console does (net_dhcp)."""
        self._dhcp = None
        try:
            return self._serve(link)
        finally:
            if self._dhcp is not None:
                self._dhcp.stop()
                self._dhcp = None

    def _room_dhcp(self, link):
        """started after the session status is published (nothing waits on it)"""
        if link.get("role") == "host" and link.get("transport") == "wifi-direct" and link.get("iface") \
                and str((link.get("extra") or {}).get("ssid") or "").startswith(contract.P2P_NAME_PREFIX):
            import net_dhcp
            d = net_dhcp.LeaseServer(link["iface"], link["local_ip"], link["peer_ip"], self.log)
            if d.start():
                self._dhcp = d

    def _serve(self, link):
        st = self.status
        self.link = link
        local, peer = link["local_ip"], link["peer_ip"]
        prof0 = "normal"
        st.set(state="connecting", transport=link["transport"], role=link["role"], iface=link.get("iface"),
               local_ip=local, peer_ip=peer, peer_name=link.get("peer_name"), message="msg.connecting",
               usb_via=link.get("usb_via"), peer_kind=link.get("peer_kind"),
               profile=prof0, qos=False)
        st.flush(force=True)
        self._room_dhcp(link)
        bind, target = local, peer
        if allow_test():
            bind = os.environ.get("PT_TEST_ECHO_BIND", bind)
            target = os.environ.get("PT_TEST_PEER_IP", target)
        self.target = target
        self.echo.iface = link.get("iface")
        self.echo.open(bind)
        self.echo.allowed = {target}
        if pair_required():
            # Wi-Fi: choosing a room (connect) is the guest's consent; a room created with listen --ask waits
            # for its host to answer "<name> wants to link. Accept?" (pair.confirm / pair.reject)
            self.pairing = net_pair.Pairing(auto=link["transport"] in ("wifi-direct", "usb")
                                            and not self.req.get("decline") and not self.req.get("ask"),
                                            name=own_display_name())
        else:
            self.paired = True
            self.session_id = secrets.token_hex(8)
            self.key_hex = secrets.token_hex(32)
        interval = _f("PT_PROBE_INTERVAL", 2.0)
        ptimeout = _f("PT_PROBE_TIMEOUT", min(1.0, max(0.25, interval * 0.9)))
        peer_timeout = _f("PT_PEER_TIMEOUT", 10.0)
        confirm_timeout = _f("PT_CONFIRM_TIMEOUT", 60.0)
        if link.get("peer_wait") and not (allow_test() and os.environ.get("PT_CONFIRM_TIMEOUT")):
            confirm_timeout = max(confirm_timeout, float(link["peer_wait"]))   # AP host waits for the guest to join
        giveup_after = _f("PT_PEER_GIVEUP", 600.0)
        muos = link.get("muos_peer")
        stock_wait = _f("PT_MUOS_STOCK_WAIT", 8.0)
        self.peer_kind = link.get("peer_kind")
        is_phone = self._is_phone_room(link)
        pt_heard = False                         # any PixelTether datagram (echo reply / pairing) from the peer
        if muos:
            self.log("muos peer: Device Link (mulink) link; waiting up to %.0fs for PixelTether on the other "
                     "console before treating it as stock muOS" % stock_wait)
        pair_timeout = _f("PT_PAIR_TIMEOUT", 120.0)
        version_wait = _f("PT_PAIR_VERSION_WAIT", 15.0)
        stats = Stats(int(_f("PT_STATS_WINDOW", 20)))
        t0 = time.monotonic()
        next_probe = t0
        last_reply = None
        confirmed = False
        first_reach = None
        pending_since = None
        err_since = None
        iface = link.get("iface")
        alive = link.get("alive")
        guard = link.get("guard")
        next_guard = 0.0
        grace = _f("PT_USB_UNPLUG_GRACE", 1.0)
        down_since = None
        self._link_up_at = t0
        hint_clear = _f("PT_USB_HINT_CLEAR_S", 60.0)
        rwatch = RoomWifiWatch.for_link(self, link) if self._is_phone_room(link) else None
        gone = RoomGoneWatch(self, link.get("peer_ip"), iface) if self._is_phone_room(link) else None
        while not self.stop:
            now = time.monotonic()
            if rwatch is not None:
                rwatch.tick(now)
            if gone is not None and gone.tick(now):
                self.giveup = True
                break
            if alive is not None:            # usb: the cable going away ends this round (hot-plug loop)
                if alive():
                    down_since = None
                elif down_since is None:
                    down_since = now
                elif now - down_since >= grace:
                    self.unplugged = True
                    break
            if guard is not None and now >= next_guard:      # usb: never keep both ports giving power
                next_guard = now + 1.0
                try:
                    import net_usb
                    if guard(self.journal):
                        if st.d.get("usb_warning") != "msg.usb_both_powered":
                            self.log("usb: both consoles were giving power; switched this one to the device role")
                        st.set(usb_warning="msg.usb_both_powered")
                    st.set(usb_power=net_usb.usb_power())
                except Exception:
                    ptlog.log_exc("usb guard")
            self.poll_rpc()
            if self.stop or self.pending_role is not None:
                break
            if now >= next_probe:
                self.echo.send_probe(target)
                next_probe = now + (self.probe_override or interval)
            for r in self.echo.serve(max(0.01, min(next_probe - now, 0.25))):
                now = time.monotonic()
                if self.peer_kind == "muos":
                    self.muos_stock_end(link, "echo reply")
                pt_heard = True
                last_reply = now
                if not confirmed:
                    confirmed = True
                    first_reach = now
                    stats.clear()
                stats.add(r)
            now = time.monotonic()
            # ---- muOS Device Link peer: PixelTether or stock?
            if self.echo.ctrl:
                if self.peer_kind == "muos":
                    self.muos_stock_end(link, "pairing datagram")
                pt_heard = True
                if not self.pairing:
                    del self.echo.ctrl[:]
            if muos and self.peer_kind is None:
                if pt_heard:
                    self.peer_kind = "pixeltether"
                    self.log("muos peer: PixelTether answers on the Device Link: normal pairing (records %s)"
                             % (muos["stats"](),))
                    st.set(peer_kind="pixeltether")
                elif now - t0 >= stock_wait and muos["beacons"]():
                    self.muos_stock_begin(link, "beacons for %.0fs and no PixelTether datagram" % (now - t0))
            if self.peer_kind == "muos":
                if muos["beacons"]():
                    last_reply = now
                    if not confirmed:
                        confirmed, first_reach = True, now
            # ---- pairing
            if self.pairing:
                self.pump_pairing(now)
                pr = self.pairing
                if pr.finished_bad:
                    self.fail_key = pr.error
                    break
                if pr.peer_kind == "console" and self.peer_kind == "android_host":
                    self.peer_kind = "console"
                    st.set(peer_kind="console")
                    self.log("pairing: phone room advertises console-style link (peer_kind=console)")
                if pr.state == "pending" and self.req.get("decline"):
                    # "<name> wants to link" answered No: tell the caller (authenticated reject), then stop
                    for dgram in pr.reject() * 3:
                        self.echo.send_ctrl(dgram, self.target)
                    self.log("pairing: declined the link the other console asked for")
                    self.fail_key = "msg.link_declined_sent"
                    break
                if pr.state == "pending" and pending_since is None:
                    pending_since = now
                    if pr.peer_name and not st.d.get("peer_name"):
                        st.set(peer_name=pr.peer_name)        # the AP host learns its guest's name here
                    self.log("pairing: %s from %s%s" % ("asking the user" if not pr.auto else "automatic",
                                                         pr.peer_name or "a console without a name",
                                                         " (room host: waits for Accept)" if self.req.get("ask") else ""))
                if pr.done and not self.paired:
                    self.paired = True
                    self.session_id, self.key_hex = pr.session_id, pr.key_hex()
                if pr.state == "waiting" and first_reach is not None and now - first_reach > version_wait:
                    self.fail_key = "msg.version_mismatch"       # peer answers probes but never says pt7
                    break
                if not self.paired and ((pending_since is not None and now - pending_since > pair_timeout)
                                        or (is_phone and now - t0 > pair_timeout)):
                    self.fail_key = "msg.phone_pair_timeout" if is_phone else "msg.pair_timeout"
                    break
                st.set(pair=self.pair_view(now, pending_since if not self.paired else None))
                st.set(pair_code=pr.code if not self.paired else None)
            # ---- connection state
            if self.peer_kind == "android_host" and self.paired and not confirmed:
                confirmed, first_reach = True, now
            reach = (last_reply is not None and now - last_reply <= peer_timeout) or (
                self.peer_kind == "android_host" and self.paired and last_reply is None)
            if reach and self.paired and st.d["state"] != "connected" and (not iface or nc.iface_exists(iface)):
                self.ever_linked = True
                if not self.connected_once:
                    self.connected_once = True
                    st.set(since=time.time())
                    self.start_session_services(bind, target, iface)
                st.set(state="connected", message="msg.connected")
                err_since = None
            if (self.drop_hint and st.d["state"] == "connected" and first_reach is not None
                    and now - first_reach >= hint_clear):
                self.log("usb: the link held for %.0f s: cable-drop hint cleared" % hint_clear)
                self.drop_hint = None
                self.drops.clear()
                st.set(usb_hint=None)
            elif self.pairing and not self.paired and self.pairing.state == "pending" and st.d["state"] in ("connecting", "pairing"):
                st.set(state="pairing", message="msg.connecting")
            now = time.monotonic()
            for _ in range(self.echo.expire(ptimeout)):
                if confirmed:
                    stats.add(None)
            rtt, jit, loss = stats.values()
            if self.peer_kind == "muos" or (self.peer_kind == "android_host" and last_reply is None):
                rtt = jit = loss = None          # no echo service on stock muOS or phone link server
            no_peer_msg = "msg.phone_pair_timeout" if is_phone else "msg.peer_not_found"
            if iface and not nc.iface_exists(iface) and st.d["state"] != "error":
                st.set(state="error", message="msg.link_down", rtt_ms=None)
                err_since = now
            elif confirmed and last_reply is not None and now - last_reply > peer_timeout and st.d["state"] == "connected":
                st.set(state="error", message="msg.peer_lost", rtt_ms=None)
                err_since = now
            elif not confirmed and now - t0 > confirm_timeout and st.d["message"] != no_peer_msg:
                st.set(state="error", message=no_peer_msg)
                err_since = now
            if st.d["state"] == "error":
                rtt = jit = None   # stale numbers must not look like a working link
            st.set(rtt_ms=rtt, jitter_ms=jit, loss_pct=loss)
            # the key is published ONLY while connected
            st.set(paired=self.paired)
            if st.d["state"] == "connected" and self.key_hex:
                if not self.session_written:
                    nc.write_session(self.session_id, self.key_hex)
                    self.session_written = True
            elif self.session_written:
                nc.remove_session()
                self.session_written = False
            if err_since is not None and now - err_since > giveup_after:
                self.giveup = True
                self.log("peer gone for %ds, releasing" % giveup_after)
                break
            st.flush()


def daemonize(logpath):
    if os.fork():
        os._exit(0)
    os.setsid()
    if os.fork():
        os._exit(0)
    os.chdir("/")
    nullfd = os.open(os.devnull, os.O_RDONLY)
    logfd = os.open(logpath, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(nullfd, 0)
    os.dup2(logfd, 1)
    os.dup2(logfd, 2)


def main(argv):
    req_path = None
    fg = True
    i = 0
    while i < len(argv):
        if argv[i] == "--request":
            req_path = argv[i + 1]
            i += 1
        elif argv[i] == "--daemonize":
            fg = False
        i += 1
    if not req_path:
        sys.stderr.write("usage: linkd.py --request FILE [--daemonize]\n")
        return 2
    with open(req_path) as f:
        req = json.load(f)
    try:
        os.unlink(req_path)  # may hold a passphrase
    except OSError:
        pass
    nc.ensure_state_dir()
    if not fg:
        daemonize(nc.spath(LOGFILE))
    return Daemon(req).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
