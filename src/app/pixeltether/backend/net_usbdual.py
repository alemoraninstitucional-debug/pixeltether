"""Dual-interface USB device: BOTH cable transports in one USB configuration (stdlib only).

The device side (this console RECEIVES power) presents one configfs gadget 1d6b:0110 with two
FunctionFS functions in ONE configuration:
  interface "mulink"  ff/4d/4c  the muOS Device Link (stock muOS hosts, PixelTether hosts with TUN)
  interface "ptrelay" ff/4d/52  the PixelTether USB relay (PixelTether hosts, with or without TUN)
The host opens the interface it can speak; the device stays SILENT on both until the host sends the
first record on one of them (a device must not queue IN transfers on an interface nobody reads), and
the first interface that carries traffic decides:
  ptrelay interface                      -> net_usbrelay.Relay (loopback tunnel 127.77.0.1/.2)
  mulink interface, relay HELLO in it    -> Relay (an older PixelTether host that only knew ff/4d/4c)
  mulink interface, Device Link frames   -> kernel TAP + net_mulink.Bridge when TUN exists,
                                            else the relay in utun mode (userspace TCP/IP, net_utun)
The other interface stays open and unused. If the UDC cannot carry two functions (not enough
endpoints), start_device() fails and net_usb falls back to the single-interface chain (Device Link
with TUN / ECM / relay), whose relay turns into utun by itself when the host only beacons.

UNVERIFIED on hardware: two FunctionFS functions on dwc3 / musb / sunxi UDCs (endpoint budget),
stock muOS host behaviour with a second interface present. Unit-tested with fake FunctionFS files.
"""
import os
import select
import threading
import time

import contract
import net_common as nc
import net_mulink as ml
import net_usbrelay as ur
import ptlog
from net_common import PTError

RELAY_FN = "ptrelay"
RELAY_STRING = "PixelTether Relay"
FN_LABEL = {"mulink": "Device Link ff/4d/4c", RELAY_FN: "relay ff/4d/52"}


def relay_mount():
    return os.path.join(nc.state_dir(), "relay-ffs")


def prepend(first, read):
    """usb_read that returns `first` once, then reads on."""
    box = [first]

    def r():
        if box:
            return box.pop()
        return read()
    return r


class Function:
    """One FunctionFS function: ep0 events; its endpoints are opened on ENABLE."""

    def __init__(self, name, mnt, ep0, open_eps):
        self.name, self.mnt, self.ep0, self.open_eps = name, mnt, ep0, open_eps
        self.enabled = False
        self.read = self.write = None
        self.closers = []
        self.events = []

    def close_eps(self):
        for fn in self.closers:
            try:
                fn()
            except Exception:
                pass
        self.closers, self.read, self.write = [], None, None


class DualSession:
    """Both functions of the gadget; the engine (Relay / Bridge) of the interface the host chose."""

    def __init__(self, funcs, tun, mac=None, closers=(), make_tap=None, log=None):
        self.funcs = {f.name: f for f in funcs}
        self.tun = tun
        self.mac = mac or ur.random_mac()
        self.closers = list(closers)
        self.make_tap = make_tap or (lambda: ml.open_tap(ml.IFACE))
        self.log = log or ptlog.log
        self.lock = threading.RLock()
        self.kind = None            # None | "relay" | "mulink-tap" | "utun"
        self.chosen = None          # the Function the host talks on
        self.engine = None          # Relay or Bridge
        self.tap = None
        self.stop_ev = threading.Event()
        self.threads = []
        self._peer = None
        self.watch = None

    # ---- lifecycle
    def start(self):
        for f in self.funcs.values():
            t = threading.Thread(target=self._events, args=(f,), daemon=True, name="dual-ep0-" + f.name)
            t.start()
            self.threads.append(t)
        return self

    def close(self):
        self.stop_ev.set()
        with self.lock:
            self._drop_engine()
            for f in self.funcs.values():
                f.close_eps()
                f.enabled = False
        for fn in reversed(self.closers):
            try:
                fn()
            except Exception:
                ptlog.log_exc("dual close")

    # ---- ep0
    def _events(self, f):
        while not self.stop_ev.is_set():
            try:
                if not select.select([f.ep0], [], [], 0.2)[0]:
                    continue
                data = os.read(f.ep0, 12 * 8)
            except (OSError, ValueError) as e:
                if not self.stop_ev.is_set():
                    self.log("usb device (dual): %s ep0 reader stopped: %s" % (f.name, e))
                return
            if not data:
                return
            for k in range(0, len(data) - 11, 12):
                try:
                    self.handle_event(f, data[k:k + 12])
                except Exception:
                    ptlog.log_exc("dual ffs event")

    def handle_event(self, f, ev):
        kind = ev[8]
        name = ml.ffs_event_name(kind)
        f.events.append(name)
        del f.events[:-8]
        if kind != ml.FFS_SETUP:
            if self.watch is not None:
                self.watch.event("%s:%s" % (f.name, name))
            else:
                self.log("usb device (dual): %s FunctionFS event %s" % (f.name, name))
        if kind in (ml.FFS_ENABLE, ml.FFS_RESUME):
            self._enable(f)
        elif kind in (ml.FFS_DISABLE, ml.FFS_UNBIND, ml.FFS_SUSPEND):
            self._disable(f)
        elif kind == ml.FFS_SETUP:
            try:
                if ev[0] & 0x80:
                    os.write(f.ep0, b"")
                else:
                    os.read(f.ep0, 0)
            except OSError:
                pass

    def _enable(self, f):
        with self.lock:
            if f.enabled:
                return
            f.close_eps()
            f.read, f.write, f.closers = f.open_eps()
            f.enabled = True
        t = threading.Thread(target=self._listen, args=(f,), daemon=True, name="dual-listen-" + f.name)
        t.start()

    def _disable(self, f):
        with self.lock:
            if f is self.chosen:
                self.log("usb device (dual): the host left the %s interface: link down" % FN_LABEL[f.name])
                self._drop_engine()
            f.enabled = False
            f.close_eps()

    # ---- the host's first record decides
    def _listen(self, f):
        read = f.read
        while not self.stop_ev.is_set() and f.enabled and read is f.read:
            data = read()
            if data is None:
                return
            if not data:
                continue
            if self._choose(f, data):
                return
            # another interface was chosen first: this one stays unused (traffic ignored)

    def _choose(self, f, data):
        with self.lock:
            if self.kind is not None:
                return f is self.chosen
            frame = ur.decode_record(data, ur.JUMBO_FRAME)
            if f.name == RELAY_FN or (frame is not None and ur.is_relay_frame(frame)):
                kind = "relay"
            elif self.tun:
                kind = "mulink-tap"
            else:
                kind = "utun"
            what = ("relay HELLO" if frame is not None and ur.is_relay_hello(frame) else
                    "Device Link beacon" if frame is not None and ml.parse_beacon(frame) else "a frame")
            reader = prepend(data, f.read)
            try:
                if kind == "relay":
                    self.engine = ur.Relay(reader, f.write, False, mac=self.mac, name="relay-device").start()
                elif kind == "utun":
                    self.engine = ur.Relay(reader, f.write, False, mac=self.mac, name="relay-device",
                                           utun="now").start()
                else:
                    self.tap = self.make_tap()
                    self.engine = ml.Bridge(reader, f.write, self.tap.read, self.tap.write, self.tap.hwaddr).start()
            except Exception as e:
                self.log("usb device (dual): cannot start %s on the %s interface: %r" % (kind, FN_LABEL[f.name], e))
                self._drop_engine()
                return True
            self.kind, self.chosen = kind, f
            self.log("usb device (dual): the host opened the %s interface and sent %s -> %s%s" % (
                FN_LABEL[f.name], what, {"relay": "USB relay", "utun": "utun (no TUN here)",
                                          "mulink-tap": "kernel TAP Device Link"}[kind],
                "" if f.name == RELAY_FN else " (TUN %s)" % ("yes" if self.tun else "no")))
            return True

    def _drop_engine(self):
        _ = self.peer_mac
        if self.engine is not None:
            try:
                self.engine.stop(0.2)
            except Exception:
                pass
        if self.tap is not None:
            self.tap.close()
        self.engine = self.tap = self.kind = self.chosen = None

    # ---- what setup / linkd see
    @property
    def peer_mac(self):
        e = self.engine
        if e is not None and e.peer_mac:
            self._peer = e.peer_mac if isinstance(e.peer_mac, str) else ur.mac_str(e.peer_mac)
        return self._peer

    @property
    def tap_mac(self):
        return self.tap.hwaddr if self.tap is not None else None

    def paired(self):
        e = self.engine
        if e is None:
            return False
        if self.kind == "mulink-tap":
            return bool(e.alive())
        if not e.paired():
            return False
        return self.kind != "utun" or e.utun_addresses()[0] is not None

    def link_up(self):
        e = self.engine
        if e is None:
            return not self.stop_ev.is_set()          # waiting for the host: still fine
        return e.link_up()

    def peer_kind(self):
        return {"relay": "relay", "utun": "utun"}.get(self.kind, self.kind)

    def utun_addresses(self):
        e = self.engine
        return e.utun_addresses() if self.kind == "utun" and e is not None else (None, None)

    def attached(self):
        return any(f.enabled for f in self.funcs.values())


# ================================================================== start / setup
def usable():
    """Both functions need FunctionFS + a UDC + the loopback addresses (the relay's needs)."""
    try:
        return bool(ur.caps(probe=True)["device"])
    except Exception:
        return False


def start_device(ctx):
    import broker
    import net_usb
    for mod in ("libcomposite", "usb_f_fs"):
        try:
            broker.mulink_modprobe(mod)
        except broker.BrokerError:
            pass
    net_usb.release_gadget()
    g = ml.create_gadget(("mulink", RELAY_FN))
    try:
        ms = os.path.join(g, "max_speed")
        if os.path.exists(ms):
            net_usb._w(ms, "high-speed")
    except OSError:
        pass
    m1, m2 = ml.ffs_mount(), relay_mount()
    for m in (m1, m2):
        os.makedirs(m, mode=0o700, exist_ok=True)
    ctx.journal.add("mulink_ffs", gadget=g, mnt=m1, mnt2=m2)
    ep0s = []
    tun = os.path.exists(ml._p("/dev/net/tun"))
    ptlog.log("usb device (dual): gadget %s with two interfaces: Device Link ff/4d/4c (%s) + relay ff/4d/52"
              % (g, "kernel TAP" if tun else "utun, no TUN"))
    try:
        broker.mulink_mount_ffs(m1)
        broker.mulink_mount_ffs(m2)
        ep0s.append(ml.write_ffs_descriptors(m1))
        ep0s.append(ml.write_ffs_descriptors(m2, ur.RELAY_IFACE_CLASS, RELAY_STRING))
        net_usb._bind(g)
    except (broker.BrokerError, OSError, PTError) as e:
        for fd in ep0s:
            os.close(fd)
        raise PTError("msg.usb_unsupported", "dual FunctionFS/bind: %s" % (e.detail if isinstance(e, PTError) else e))
    funcs = [Function("mulink", m1, ep0s[0], ml._open_ffs_eps(m1)),
             Function(RELAY_FN, m2, ep0s[1], ur._open_ffs_eps(m2))]
    closers = [lambda: ml.release_device(g, m1, m2)] + [(lambda fd=fd: os.close(fd)) for fd in ep0s]
    sess = DualSession(funcs, tun, closers=closers)
    sess.watch = net_usb.DeviceWatch(g, "dual", status=ctx.status)
    return sess.start()


def setup(ctx, side="device", hotplug=False, tick=None):
    """DEVICE side: present both interfaces, wait for the host to talk on one, return the link."""
    import net_usb
    if side != "device":
        raise PTError("msg.bad_args", "dual: device side only")
    limit = net_usb.wait_limit(hotplug)
    end = None if limit is None else time.monotonic() + limit
    poll = float(os.environ.get("PT_USB_POLL", 1.0)) if os.environ.get("PT_ALLOW_TEST") == "1" else 1.0
    ctx.status(state="waiting_usb", message="msg.waiting_usb")
    sess = start_device(ctx)
    try:
        while True:
            ctx.check()
            if tick:
                tick()
            if sess.watch is not None:
                sess.watch.tick()
            if sess.paired():
                break
            if end is not None and time.monotonic() >= end:
                raise PTError("msg.peer_not_found", "no USB host talked on either interface")
            ctx.sleep(min(poll, 0.2))
        ctx.status(state="connecting", message="msg.connecting")
        if sess.kind == "mulink-tap":
            link = ml.finish_link(ctx, "device", sess.tap_mac, sess.peer_mac, sess.link_up, sess.close,
                                  bridge=getattr(sess, "engine", None))
        else:
            link = ur.link_dict("device", sess, net_usb.both_powered)
            lo, pe = sess.utun_addresses()
            ctx.log("dual: device side, %s on the %s interface, peer %s%s" % (
                sess.kind, FN_LABEL[sess.chosen.name], sess.peer_mac,
                ", wire %s <-> %s" % (lo, pe) if lo else ""))
    except BaseException:
        sess.close()
        raise
    return link
