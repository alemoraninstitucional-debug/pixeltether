"""Userspace implementation of the muOS Device Link USB protocol (clean room, stdlib only).

Written from a protocol description, not from muOS code. Lets any console link to a muOS console that
runs stock Device Link, with no setup on the muOS side.

Wire protocol
  USB        vendor 1d6b, product 0110; one vendor interface class/subclass/protocol ff/4d/4c;
             bulk IN 0x81, bulk OUT 0x02; wMaxPacketSize 64 (full speed) / 512 (high speed).
  record     one USB transfer = 2-byte big-endian length + one Ethernet frame (1..1518 bytes, no FCS).
             When (len + 2) % 64 == 0 one 0x00 byte is appended so the transfer never ends on a
             zero-length packet. Receiver: reject len 0, len > 1518 or len + 2 > received; ignore
             trailing bytes.
  beacon     Ethernet frame to ff:ff:ff:ff:ff:ff, EtherType 0x88B5, payload "MUOSLINK" + version 0x01,
             zero padded to 60 bytes. There is NO MAC in the payload: the peer's MAC is the Ethernet
             SOURCE MAC. Sent every 1 s while searching and every 5 s once paired, and answered at
             once when a new peer shows up; the peer is gone after 15 s of silence (the address is
             kept). Stock muOS sends them through its TAP: here they are ordinary records of the
             USB stream, consumed by the bridge.
  bridge     both sides copy records <-> a TAP interface named usblink0 (IFF_TAP | IFF_NO_PI, MTU 1500,
             random MAC with byte0 = (b & 0xfe) | 0x02 set with SIOCSIFHWADDR).
  addresses  169.254.N.{1,2}/24, N = FNV-1a32(lowMAC || highMAC) % 254 + 1 (contract.usb_link_addresses).

Sides
  DEVICE  (this console is the USB device: RECEIVES) our own configfs gadget with a FunctionFS
          function (never the muOS gadget), v2 descriptors/strings written to ep0, then the UDC is
          bound; ep1 (IN) and ep2 (OUT) are pumped to / from the TAP.
  HOST    (TRANSMITS, or an OTG adapter) usbfs: find the device in /sys/bus/usb/devices, claim the
          interface (detaching a kernel driver when needed) and pump with USBDEVFS_BULK.

UNVERIFIED against the real kernel / muOS: everything that needs /dev/net/tun, FunctionFS and usbfs
(descriptor acceptance by the kernel, ep0 SETUP handling, ioctl layouts on 32-bit ARM, endpoint I/O
semantics, unplug behaviour). The framing, beacon, addressing, descriptor bytes and the bridge loop
are unit-tested against fakes.

Test hooks (PT_ALLOW_TEST=1): PT_MULINK_ROOT prefixes /dev, /sys/bus/usb, /proc paths.
"""
import ctypes
import fcntl
import os
import select
import struct
import threading
import time

import contract
import net_common as nc
import ptlog
from net_common import PTError

VID, PID = 0x1D6B, 0x0110
IFACE_CLASS = (0xFF, 0x4D, 0x4C)
EP_IN, EP_OUT = 0x81, 0x02
ETHERTYPE = 0x88B5
BEACON_MAGIC, BEACON_VERSION = b"MUOSLINK", 1
MAX_FRAME = 1518
IFACE = "usblink0"
GADGET = "pixeltether-mulink"          # our own configfs gadget, never the muOS one
FS_MPS, HS_MPS = 64, 512
SEARCH_PERIOD, PAIRED_PERIOD, PEER_TIMEOUT = 1.0, 5.0, 15.0


def _test():
    return os.environ.get("PT_ALLOW_TEST") == "1"


def _root():
    return (os.environ.get("PT_MULINK_ROOT") or "") if _test() else ""


def _p(path):
    return _root() + path


# ================================================================== records
def encode_record(frame):
    """2-byte big-endian length + frame (+ one 0x00 pad when (len + 2) % 64 == 0)."""
    if not 0 < len(frame) <= MAX_FRAME:
        raise ValueError("frame size")
    rec = struct.pack(">H", len(frame)) + bytes(frame)
    if len(rec) % 64 == 0:
        rec += b"\x00"
    return rec


def decode_record(data):
    """The frame inside one received USB transfer, or None when it is not a valid record."""
    if len(data) < 2:
        return None
    n = struct.unpack(">H", data[:2])[0]
    if n == 0 or n > MAX_FRAME or n + 2 > len(data):
        return None
    return bytes(data[2:2 + n])                       # trailing bytes (the pad) are ignored


# ================================================================== beacon
def make_beacon(mac):
    """Broadcast frame, src = our MAC, EtherType 0x88B5, "MUOSLINK" + 0x01, zero padded to 60 bytes."""
    raw = contract.mac_bytes(mac)
    if raw is None:
        raise ValueError("mac")
    frame = b"\xff" * 6 + raw + struct.pack(">H", ETHERTYPE) + BEACON_MAGIC + bytes([BEACON_VERSION])
    return frame.ljust(60, b"\x00")


def parse_beacon(frame, own_mac=None):
    """The sender (Ethernet source MAC, "aa:bb:...") of a beacon, else None. A beacon is a frame of at
    least 23 bytes with EtherType 0x88B5, the magic and version 1; trailing bytes are ignored; our own
    frames (source == own MAC) do not count."""
    if len(frame) < 23 or struct.unpack(">H", frame[12:14])[0] != ETHERTYPE:
        return None
    if frame[14:22] != BEACON_MAGIC or frame[22] != BEACON_VERSION:
        return None
    src = frame[6:12]
    mac = ":".join("%02x" % b for b in src)
    if own_mac and contract.mac_bytes(own_mac) == src:
        return None
    return mac


RELAY_ETHERTYPE, RELAY_MAGIC = 0x88B6, b"PTRL"


def is_relay_frame(frame):
    """A frame of the PixelTether USB relay (net_usbrelay: EtherType 0x88B6, payload "PTRL"...)."""
    return len(frame) >= 20 and struct.unpack(">H", frame[12:14])[0] == RELAY_ETHERTYPE and frame[14:18] == RELAY_MAGIC


# ================================================================== FunctionFS descriptors (v2)
FUNCTIONFS_DESCRIPTORS_MAGIC_V2 = 3
FUNCTIONFS_STRINGS_MAGIC = 2
FUNCTIONFS_HAS_FS_DESC, FUNCTIONFS_HAS_HS_DESC = 1, 2
STRING_ID = "PixelTether Device Link"


def _interface_desc(cls=IFACE_CLASS):
    return struct.pack("<BBBBBBBBB", 9, 4, 0, 0, 2, *cls, 1)             # 2 endpoints, iInterface = string 1


def _endpoint_desc(addr, mps):
    return struct.pack("<BBBBHB", 7, 5, addr, 2, mps, 0)                  # bulk, interval 0


def descriptors_v2(cls=IFACE_CLASS):
    """Blob for ep0: header(magic, length, flags) + fs/hs descriptor counts + FS and HS descriptors.
    The endpoint numbers are a request: the UDC may renumber them (the host reads the real ones)."""
    fs = _interface_desc(cls) + _endpoint_desc(EP_IN, FS_MPS) + _endpoint_desc(EP_OUT, FS_MPS)
    hs = _interface_desc(cls) + _endpoint_desc(EP_IN, HS_MPS) + _endpoint_desc(EP_OUT, HS_MPS)
    flags = FUNCTIONFS_HAS_FS_DESC | FUNCTIONFS_HAS_HS_DESC
    body = struct.pack("<II", 3, 3) + fs + hs                              # 3 descriptors per speed
    return struct.pack("<III", FUNCTIONFS_DESCRIPTORS_MAGIC_V2, 12 + len(body), flags) + body


def strings_blob(text=STRING_ID):
    s = text.encode() + b"\x00"
    body = struct.pack("<H", 0x0409) + s
    return struct.pack("<IIII", FUNCTIONFS_STRINGS_MAGIC, 16 + len(body), 1, 1) + body


# ================================================================== ioctl numbers (asm-generic)
def _ioc(direction, typ, nr, size):
    return (direction << 30) | (size << 16) | (ord(typ) << 8) | nr


class _Bulk(ctypes.Structure):          # struct usbdevfs_bulktransfer
    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint), ("timeout", ctypes.c_uint),
                ("data", ctypes.c_void_p)]


class _IoctlReq(ctypes.Structure):      # struct usbdevfs_ioctl
    _fields_ = [("ifno", ctypes.c_int), ("ioctl_code", ctypes.c_int), ("data", ctypes.c_void_p)]


USBDEVFS_BULK = _ioc(3, "U", 2, ctypes.sizeof(_Bulk))
USBDEVFS_CLAIMINTERFACE = _ioc(2, "U", 15, 4)
USBDEVFS_RELEASEINTERFACE = _ioc(2, "U", 16, 4)
USBDEVFS_IOCTL = _ioc(3, "U", 18, ctypes.sizeof(_IoctlReq))
USBDEVFS_DISCONNECT = _ioc(0, "U", 22, 0)
TUNSETIFF = _ioc(1, "T", 202, 4)
IFF_TAP, IFF_NO_PI = 0x0002, 0x1000


# ================================================================== the bridge (USB records <-> TAP frames)
class Bridge:
    """Three threads: USB -> TAP, TAP -> USB, beacons. The IO ends are plain callables so the loop runs
    unchanged on real endpoints, usbfs, a TAP fd or the fakes of the tests.

      usb_read()  -> bytes (b"" when idle) or None when the link is gone
      usb_write(b)           tap_read() -> frame bytes (b"" idle) or None     tap_write(frame)
    """

    def __init__(self, usb_read, usb_write, tap_read, tap_write, mac, clock=time.monotonic,
                 search_period=SEARCH_PERIOD, paired_period=PAIRED_PERIOD, timeout=PEER_TIMEOUT):
        self.usb_read, self.usb_write, self.tap_read, self.tap_write = usb_read, usb_write, tap_read, tap_write
        self.mac = mac
        self.clock = clock
        self.periods = (search_period, paired_period)
        self.timeout = timeout
        self.peer_mac = None
        self.peer_seen = None
        self.error = None
        self.dead = False
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.wlock = threading.Lock()
        self.threads = []
        self.frames_in = self.frames_out = self.bad = 0
        self.beacons_in = self.beacons_out = 0
        self.relay_peer = False               # the other end speaks the PixelTether USB relay (net_usbrelay)

    # ---- state
    def alive(self):
        """Paired: a beacon from the peer within the last 15 s."""
        with self.lock:
            return (not self.dead and self.peer_seen is not None
                    and self.clock() - self.peer_seen <= self.timeout)

    paired = alive

    def stats(self):
        """Record counters for the log (muOS peer detection): beacons and other frames each way."""
        return {"beacons_in": self.beacons_in, "beacons_out": self.beacons_out, "frames_in": self.frames_in,
                "frames_out": self.frames_out, "bad_records": self.bad, "peer_mac": self.peer_mac}

    def link_up(self):
        """The USB side still works. A silent peer (15 s without beacon) is only "waiting": the
        address stays, a returning peer is picked up again."""
        return not self.dead

    def _fail(self, exc):
        if not self.stopping.is_set():
            self.error = exc
            ptlog.log("mulink bridge stopped: %r" % (exc,))
        self.dead = True
        self.stopping.set()

    def _send(self, record):
        with self.wlock:                      # records of the beacon and TAP threads must not interleave
            self.usb_write(record)

    # ---- threads
    def _usb_to_tap(self):
        try:
            while not self.stopping.is_set():
                data = self.usb_read()
                if data is None:
                    raise ConnectionError("usb link gone")
                if not data:
                    continue
                frame = decode_record(data)           # one USB transfer = one record
                if frame is None:
                    self.bad += 1
                    continue
                peer = parse_beacon(frame, self.mac)
                if peer is None and is_relay_frame(frame):
                    self.relay_peer = True            # PixelTether USB relay on the other end: setup switches
                    continue
                if peer is not None:
                    with self.lock:
                        fresh = (self.peer_seen is None or self.clock() - self.peer_seen > self.timeout
                                 or peer != self.peer_mac)
                        self.peer_mac, self.peer_seen = peer, self.clock()
                        self.beacons_in += 1
                    if fresh:                         # answer a new peer at once (no ping-pong: only when it was new)
                        ptlog.log("mulink: beacon from %s (MUOSLINK v%d, %d bytes): answered" % (
                            peer, BEACON_VERSION, len(frame)))
                        self._send(encode_record(make_beacon(self.mac)))
                        self.beacons_out += 1
                else:
                    self.tap_write(frame)
                    self.frames_in += 1
        except Exception as e:
            self._fail(e)

    def _tap_to_usb(self):
        try:
            while not self.stopping.is_set():
                frame = self.tap_read()
                if frame is None:
                    raise ConnectionError("tap gone")
                if frame:
                    self._send(encode_record(frame[:MAX_FRAME]))
                    self.frames_out += 1
        except Exception as e:
            self._fail(e)

    def _beacons(self):
        try:
            while not self.stopping.is_set():
                self._send(encode_record(make_beacon(self.mac)))
                self.beacons_out += 1
                self.stopping.wait(self.periods[1] if self.alive() else self.periods[0])
        except Exception as e:
            self._fail(e)

    def start(self):
        for fn in (self._usb_to_tap, self._tap_to_usb, self._beacons):
            t = threading.Thread(target=fn, daemon=True, name="mulink-" + fn.__name__)
            t.start()
            self.threads.append(t)
        return self

    def stop(self, join=1.0):
        self.stopping.set()
        for t in self.threads:
            t.join(join)


# ================================================================== IO ends
def fd_reader(fd, size=4096, timeout=0.2):
    """usb_read / tap_read over a pollable fd (pipes, sockets, the TAP, ...): b"" on idle."""
    def read():
        try:
            if not select.select([fd], [], [], timeout)[0]:
                return b""
            data = os.read(fd, size)
        except OSError:
            return None
        return data if data else None
    return read


def fd_writer(fd):
    def write(data):
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
    return write


def blocking_reader(fd, size=16384):
    """FunctionFS endpoint reads block until a transfer completes (no poll): the pump thread is a
    daemon and unblocks with an error once the gadget is unbound."""
    def read():
        try:
            data = os.read(fd, size)
        except OSError:
            return None
        return data
    return read


class Usbfs:
    """Bulk IO through /dev/bus/usb/BBB/DDD with USBDEVFS_BULK (host side)."""

    def __init__(self, fd, ifno, timeout_ms=500, ep_in=EP_IN, ep_out=EP_OUT):
        self.fd, self.ifno, self.timeout_ms = fd, ifno, timeout_ms
        self.ep_in, self.ep_out = ep_in, ep_out

    def _bulk(self, ep, buf, size):
        req = _Bulk(ep, size, self.timeout_ms, ctypes.cast(buf, ctypes.c_void_p))
        return fcntl.ioctl(self.fd, USBDEVFS_BULK, req, True)

    def read(self):
        buf = ctypes.create_string_buffer(4096)
        try:
            n = self._bulk(self.ep_in, buf, 4096)
        except OSError as e:
            if e.errno == 110:                  # ETIMEDOUT: idle, try again (also lets stop() be noticed)
                return b""
            return None                         # ENODEV / ESHUTDOWN / EPROTO: unplugged
        return buf.raw[:n]

    def write(self, data):
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        while True:
            try:
                n = self._bulk(self.ep_out, buf, len(data))
            except OSError as e:
                if e.errno == 110:
                    continue
                raise
            if n != len(data):
                raise OSError("short bulk write")
            return

    def claim(self):
        try:
            fcntl.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, struct.pack("I", self.ifno))
        except OSError:
            req = _IoctlReq(self.ifno, USBDEVFS_DISCONNECT, None)         # a kernel driver holds it: detach
            fcntl.ioctl(self.fd, USBDEVFS_IOCTL, req, True)
            fcntl.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, struct.pack("I", self.ifno))

    def release(self):
        try:
            fcntl.ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, struct.pack("I", self.ifno))
        except OSError:
            pass


SIOCSIFHWADDR, SIOCSIFMTU = 0x8924, 0x8922
ARPHRD_ETHER = 1


def random_mac():
    """Random per run, locally administered unicast: byte0 = (b & 0xfe) | 0x02."""
    b = bytearray(os.urandom(6))
    b[0] = (b[0] & 0xFE) | 0x02
    return ":".join("%02x" % x for x in b)


class Tap:
    """TAP interface (IFF_TAP | IFF_NO_PI, MTU 1500) on a /dev/net/tun fd."""

    def __init__(self, fd, name, hwaddr):
        self.fd, self.name, self.hwaddr = fd, name, hwaddr
        self.read = fd_reader(fd, 2048)
        self.write = fd_writer(fd)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


def open_tap(name=IFACE):
    fd = os.open(_p("/dev/net/tun"), os.O_RDWR)
    mac = random_mac()
    try:
        if not _root():                          # the fake tree has a plain file instead of a tun device
            import socket
            fcntl.ioctl(fd, TUNSETIFF, struct.pack("16sH22x", name.encode(), IFF_TAP | IFF_NO_PI))
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                fcntl.ioctl(s, SIOCSIFHWADDR, struct.pack("16sH6s16x", name.encode(), ARPHRD_ETHER, contract.mac_bytes(mac)))
                fcntl.ioctl(s, SIOCSIFMTU, struct.pack("16si20x", name.encode(), 1500))
            finally:
                s.close()
    except OSError as e:
        os.close(fd)
        raise PTError("msg.usb_unsupported", "TAP %s: %s" % (name, e))
    return Tap(fd, name, mac)


# ================================================================== host side: find the device
def find_host_device():
    """{"bus","dev","ifno","ep_in","ep_out"} of the Device Link interface (ff/4d/4c) of a 1d6b:0110 device,
    with the endpoint addresses the device really has, or None."""
    import usbfs
    try:
        found = usbfs.find_link(VID, PID, IFACE_CLASS)
    except Exception:
        found = None
    if found:
        return found
    base = _p("/sys/bus/usb/devices")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None

    def rd(*parts):
        try:
            with open(os.path.join(base, *parts)) as f:
                return f.read().strip().lower()
        except OSError:
            return ""
    for n in names:
        if ":" in n or rd(n, "idVendor") != "%04x" % VID or rd(n, "idProduct") != "%04x" % PID:
            continue
        try:
            bus, dev = int(rd(n, "busnum")), int(rd(n, "devnum"))
        except ValueError:
            continue
        n_ifaces = len([i for i in os.listdir(os.path.join(base, n)) if i.startswith(n + ":")])
        for i in sorted(os.listdir(os.path.join(base, n))):
            if not i.startswith(n + ":"):
                continue
            cls = tuple(int(rd(n, i, k) or "0", 16) for k in ("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol"))
            if cls == IFACE_CLASS and all(os.path.isdir(os.path.join(base, n, i, "ep_%02x" % ep))
                                          and rd(n, i, "ep_%02x" % ep, "bmAttributes") in ("", "02")
                                          for ep in (EP_IN, EP_OUT)):       # both bulk endpoints present
                ifno = int(rd(n, i, "bInterfaceNumber") or "0", 16)
                return {"bus": bus, "dev": dev, "ifno": ifno, "n_ifaces": n_ifaces}
    return None


# ================================================================== capabilities
def _functionfs():
    """FunctionFS support WITHOUT /proc/filesystems: f_fs registers the "functionfs" filesystem lazily,
    when the first ffs function instance is created, so a kernel with it built in correctly lists
    nothing there until functions/ffs.<x> exists. Decided by a usb_f_fs module, the kernel config
    (CONFIG_USB_F_FS / CONFIG_USB_CONFIGFS_F_FS, y or m) or, without a readable config, by creating
    functions/ffs.<x> in a scratch gadget and removing it; unknown (not root / no configfs yet) counts
    as possible: a wrong "possible" fails with a clear message at start, a wrong "no" hides the feature."""
    import glob
    if (os.path.isdir(_p("/sys/module/usb_f_fs"))
            or glob.glob(_p("/lib/modules/*/kernel/drivers/usb/gadget/function/usb_f_fs.ko*"))):
        return True
    # Built in without CONFIG_USB_FUNCTIONFS (Rockchip BSP kernels): the "functionfs" filesystem type only
    # shows in /proc/filesystems once an ffs function instance exists (create_gadget makes it before the
    # mount), so the F_FS function drivers in the kernel config count (y or m).
    import usbprobe
    cfg = usbprobe.kernel_config()
    if cfg is not None:
        return bool(usbprobe.kernel_has(cfg, "USB_F_FS") or usbprobe.kernel_has(cfg, "USB_CONFIGFS_F_FS"))
    return _ffs_scratch_probe()


def _ffs_scratch_probe():
    import net_usb
    root = net_usb.gadget_root()
    if not (os.path.isdir(root) and os.access(root, os.W_OK)):
        return True                                       # cannot try: unknown counts as possible
    g = os.path.join(root, "ptprobe")
    try:
        os.mkdir(g)
    except OSError:
        return True
    ok = False
    fdir = os.path.join(g, "functions")
    try:
        os.makedirs(fdir, exist_ok=True)               # real configfs creates it with the gadget
        os.mkdir(os.path.join(fdir, "ffs.ptprobe"))
        ok = True
        os.rmdir(os.path.join(fdir, "ffs.ptprobe"))
    except OSError:
        pass
    for d in (fdir, g):                                # real configfs removes its default groups itself
        try:
            os.rmdir(d)
        except OSError:
            pass
    return ok


def tun_possible():
    """/dev/net/tun exists or the kernel config has TUN (y or m: modprobe tun creates the node)."""
    if os.path.exists(_p("/dev/net/tun")):
        return True
    import usbprobe
    cfg = usbprobe.kernel_config()
    return cfg is None or usbprobe.kernel_has(cfg, "TUN")


def caps():
    """caps block usb_mulink: {"device": bool, "host": bool, "missing": [...]}."""
    import net_usb
    if nc.firmware_id() == "muos":                # muOS has its own Device Link: never ours there
        return {"device": False, "host": False, "missing": ["muos-native"]}
    tun = os.path.exists(_p("/dev/net/tun"))
    ffs = _functionfs()
    udc = bool(net_usb.gadget_possible())         # also true while configfs is not mounted yet (mounted at start)
                                                  # and while the host role hides the UDC (the device role brings it)
    usbfs = os.path.isdir(_p("/dev/bus/usb")) and os.path.isdir(_p("/sys/bus/usb/devices"))
    missing = [m for m, ok in (("tun", tun), ("functionfs", ffs), ("udc", udc), ("usbfs", usbfs)) if not ok]
    return {"device": tun and ffs and udc, "host": tun and usbfs, "missing": missing}


def usable(side):
    c = caps()
    return bool(c["device" if side == "device" else "host"])


# ================================================================== running sessions
MARKER = "mulink.active"


def marker_path():
    return nc.spath(MARKER)


def owns_iface(iface):
    """True while OUR bridge owns usblink0 (lets the broker accept a link-local address on it)."""
    return iface == IFACE and os.path.exists(marker_path())


class Session:
    """A running link as setup() and linkd see it: own MAC, learned peer MAC, USB-level state."""

    def __init__(self, tap, closers=(), bridge=None, mac=None, n_ifaces=None):
        self.tap, self.closers, self.bridge = tap, list(closers), bridge
        self.mac = mac or (bridge.mac if bridge else None) or tap.hwaddr
        self._peer = None
        self.n_ifaces = n_ifaces          # host side: interfaces of the peer's gadget (1 = stock Device Link)

    @property
    def peer_mac(self):
        if self.bridge is not None and self.bridge.peer_mac:
            self._peer = self.bridge.peer_mac
        return self._peer

    def link_up(self):
        """The USB side works. (A peer silent for 15 s is only "waiting"; the address stays.)"""
        return self.bridge is not None and self.bridge.link_up()

    def close(self):
        if self.bridge is not None:
            self.bridge.stop()
        for fn in reversed(self.closers):
            try:
                fn()
            except Exception:
                ptlog.log_exc("mulink close")
        self.tap.close()


def _mark(journal):
    nc.ensure_state_dir()
    with open(marker_path(), "w") as f:
        f.write(str(os.getpid()))
    journal.add("rm", path=marker_path())


# ---- device side
FFS_BIND, FFS_UNBIND, FFS_ENABLE, FFS_DISABLE, FFS_SETUP, FFS_SUSPEND, FFS_RESUME = range(7)
FFS_EVENT_NAMES = ("BIND", "UNBIND", "ENABLE", "DISABLE", "SETUP", "SUSPEND", "RESUME")


def ffs_event_name(kind):
    return FFS_EVENT_NAMES[kind] if 0 <= kind < len(FFS_EVENT_NAMES) else "type%d" % kind


class DeviceSession(Session):
    """FunctionFS side. Frames flow after ENABLE; DISABLE / UNBIND / SUSPEND stop the bridge (the link
    is then down and the session goes back to waiting), ENABLE / RESUME start it again."""

    def __init__(self, tap, closers, ep0_fd, open_eps):
        Session.__init__(self, tap, closers)
        self.ep0, self.open_eps = ep0_fd, open_eps
        self.enabled = False
        self.eps_closers = []
        self.lock = threading.Lock()
        self.stop_ev = threading.Event()
        self.thread = threading.Thread(target=self._events, daemon=True, name="mulink-ep0")

    def start(self):
        self.thread.start()
        return self

    def link_up(self):
        return self.enabled and self.bridge is not None and self.bridge.link_up()

    def _enable(self):
        with self.lock:
            if self.enabled and self.bridge is not None and not self.bridge.dead:
                return
            self._drop_bridge()
            usb_read, usb_write, self.eps_closers = self.open_eps()
            self.bridge = Bridge(usb_read, usb_write, self.tap.read, self.tap.write, self.mac).start()
            self.enabled = True

    def _drop_bridge(self):
        _ = self.peer_mac                          # remember the peer across a re-enumeration
        if self.bridge is not None:
            self.bridge.stop(0.2)
        for fn in self.eps_closers:
            try:
                fn()
            except Exception:
                ptlog.log_exc("mulink ep close")
        self.eps_closers, self.bridge = [], None

    def _disable(self):
        with self.lock:
            self.enabled = False
            self._drop_bridge()

    def handle_event(self, ev):
        """One 12-byte usb_functionfs_event: 8 bytes (a SETUP request) + type byte + 3 pad."""
        kind = ev[8]
        w = getattr(self, "watch", None)
        if kind != FFS_SETUP or not getattr(self, "_setup_logged", False):
            if w is not None:
                w.event(ffs_event_name(kind))
            else:
                ptlog.log("usb device (mulink): FunctionFS event %s" % ffs_event_name(kind))
            self._setup_logged = getattr(self, "_setup_logged", False) or kind == FFS_SETUP
        if kind in (FFS_ENABLE, FFS_RESUME):
            self._enable()
        elif kind in (FFS_DISABLE, FFS_UNBIND, FFS_SUSPEND):
            self._disable()
        elif kind == FFS_SETUP:                    # no control requests of our own: acknowledge with an empty reply
            try:
                if ev[0] & 0x80:
                    os.write(self.ep0, b"")        # device-to-host: empty data
                else:
                    os.read(self.ep0, 0)           # host-to-device: empty data
            except OSError:
                pass

    def _events(self):
        while not self.stop_ev.is_set():
            try:
                if not select.select([self.ep0], [], [], 0.2)[0]:
                    continue
                data = os.read(self.ep0, 12 * 8)
            except (OSError, ValueError) as e:
                if not self.stop_ev.is_set():
                    ptlog.log("usb device (mulink): ep0 event reader stopped: %s" % e)
                return
            if not data:
                ptlog.log("usb device (mulink): ep0 closed")
                return
            for k in range(0, len(data) - 11, 12):
                try:
                    self.handle_event(data[k:k + 12])
                except Exception:
                    ptlog.log_exc("mulink ffs event")

    def close(self):
        self.stop_ev.set()
        self._disable()
        Session.close(self)


def ffs_mount():
    return os.path.join(nc.state_dir(), "mulink-ffs")


def create_gadget(functions=("mulink",)):
    """Our own configfs gadget (1d6b:0110) with FunctionFS functions in ONE configuration: "mulink"
    (the Device Link interface) and, for the dual-interface device, "ptrelay" (the relay interface).
    Returns the gadget path."""
    import net_usb
    g = os.path.join(net_usb.gadget_root(), GADGET)
    if os.path.isdir(g):
        net_usb._teardown(g)
    w = net_usb._w
    os.makedirs(g)
    try:
        w(os.path.join(g, "idVendor"), "0x%04x" % VID)
        w(os.path.join(g, "idProduct"), "0x%04x" % PID)
        w(os.path.join(g, "bcdUSB"), "0x0200")
        os.makedirs(os.path.join(g, "strings", "0x409"))
        w(os.path.join(g, "strings", "0x409", "serialnumber"), "pixeltether")
        w(os.path.join(g, "strings", "0x409", "manufacturer"), "PixelTether")
        w(os.path.join(g, "strings", "0x409", "product"), "PixelTether Device Link")
        cfg = os.path.join(g, "configs", "c.1")
        os.makedirs(os.path.join(cfg, "strings", "0x409"))
        w(os.path.join(cfg, "strings", "0x409", "configuration"), "PixelTether link")
        w(os.path.join(cfg, "MaxPower"), "500")
        for name in functions:
            fn = os.path.join(g, "functions", "ffs." + name)
            os.makedirs(fn)
            os.symlink(fn, os.path.join(cfg, "ffs." + name))
    except OSError as e:
        net_usb._teardown(g)
        raise PTError("msg.usb_unsupported", "configfs: %s" % e)
    return g


def release_device(g, mnt, mnt2=None):
    """Unbind the UDC, unmount FunctionFS (both mounts of the dual gadget), remove the gadget (this
    order: the function dir is busy while mounted)."""
    import broker
    import net_usb
    if os.path.isdir(g):
        try:
            net_usb._w(os.path.join(g, "UDC"), "\n")
        except OSError:
            pass
    for m in (mnt, mnt2):
        if not m:
            continue
        try:
            broker.mulink_umount_ffs(m)
        except broker.BrokerError:
            pass
    net_usb._teardown(g)


def write_ffs_descriptors(mnt, cls=IFACE_CLASS, text=STRING_ID):
    """Open ep0, write descriptors then strings (this order; the kernel then creates ep1 / ep2) and
    return the fd, which stays open for the events."""
    t0 = time.monotonic()
    fd = os.open(os.path.join(mnt, "ep0"), os.O_RDWR)
    try:
        d, s = descriptors_v2(cls), strings_blob(text)
        os.write(fd, d)
        os.write(fd, s)
    except OSError as e:
        ptlog.log("usb device: writing FunctionFS descriptors to %s/ep0 failed: %s" % (mnt, e))
        os.close(fd)
        raise
    ptlog.log("usb device: FunctionFS descriptors (%d bytes) and strings (%d bytes) written to %s/ep0 in %d ms"
              % (len(d), len(s), mnt, (time.monotonic() - t0) * 1000))
    return fd


def _open_ffs_eps(mnt):
    def open_eps():
        ep_in = os.open(os.path.join(mnt, "ep1"), os.O_WRONLY)            # device -> host (bulk IN 0x81)
        ep_out = os.open(os.path.join(mnt, "ep2"), os.O_RDONLY)           # host -> device (bulk OUT 0x02)
        return blocking_reader(ep_out), fd_writer(ep_in), [lambda: os.close(ep_out), lambda: os.close(ep_in)]
    return open_eps


def start_device(ctx):
    """DEVICE side: gadget + FunctionFS + TAP. The bridge starts on the first ENABLE event."""
    import broker
    import net_usb
    for mod in ("libcomposite", "usb_f_fs"):
        try:
            broker.mulink_modprobe(mod)
        except broker.BrokerError:
            pass
    net_usb.release_gadget()                                   # our ECM/NCM gadget would hold the UDC
    g = create_gadget()
    mnt = ffs_mount()
    os.makedirs(mnt, mode=0o700, exist_ok=True)
    ctx.journal.add("mulink_ffs", gadget=g, mnt=mnt)
    tap = ep0 = None
    ptlog.log("usb device (mulink, TAP Device Link): gadget %s, mounting FunctionFS at %s" % (g, mnt))
    try:
        broker.mulink_mount_ffs(mnt)
        ep0 = write_ffs_descriptors(mnt)
        tap = open_tap(IFACE)
        net_usb._bind(g)                     # right away: never waits for VBUS / power_in
    except (broker.BrokerError, OSError, PTError) as e:
        if tap:
            tap.close()
        if ep0 is not None:
            os.close(ep0)
        raise PTError("msg.usb_unsupported", "FunctionFS/TAP/bind: %s" % (e.detail if isinstance(e, PTError) else e))
    sess = DeviceSession(tap, [lambda: release_device(g, mnt), lambda: os.close(ep0)], ep0, _open_ffs_eps(mnt))
    sess.watch = net_usb.DeviceWatch(g, "mulink", status=ctx.status)
    return sess.start()


# ---- host side
def start_host(ctx, found=None):
    """HOST side: claim the device found in /sys/bus/usb/devices and bridge it."""
    import broker
    found = found or find_host_device()
    if not found:
        return None
    path = broker.usb_devnode(found["bus"], found["dev"])
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError as e:
        raise PTError("msg.usb_busy", "cannot open %s: %s" % (path, e))
    io = Usbfs(fd, found["ifno"], ep_in=found.get("ep_in") or EP_IN, ep_out=found.get("ep_out") or EP_OUT)
    ptlog.log("usb host (mulink): opened %s interface %d, endpoints in %02x / out %02x" % (
        path, found["ifno"], io.ep_in, io.ep_out))
    try:
        io.claim()
    except OSError as e:
        os.close(fd)
        raise PTError("msg.usb_busy", "cannot claim the interface: %s" % e)
    try:
        tap = open_tap(IFACE)
    except PTError:
        io.release()
        os.close(fd)
        raise
    br = Bridge(io.read, io.write, tap.read, tap.write, tap.hwaddr).start()
    if found.get("n_ifaces") is not None:
        ptlog.log("usb host (mulink): the peer gadget has %d interface(s)%s" % (
            found["n_ifaces"], " (only Device Link: maybe stock muOS)" if found["n_ifaces"] == 1 else ""))
    return Session(tap, [io.release, lambda: os.close(fd)], bridge=br, n_ifaces=found.get("n_ifaces"))


# ================================================================== setup (called by net_usb.setup)
def _link_local(addr):
    import ipaddress
    try:
        return ipaddress.IPv4Address(addr) in contract.LINKLOCAL_NETWORK
    except ValueError:
        return False


def setup(ctx, side, hotplug=False, tick=None):
    """Wait for / open the cable, bridge it to usblink0, learn the peer MAC from its beacon (the Ethernet
    source MAC), assign 169.254.N.x and return the link. side: "device" (RECEIVES) or "host"
    (TRANSMITS / OTG adapter)."""
    import broker
    import ipaddress
    import net_usb
    limit = net_usb.wait_limit(hotplug)
    end = None if limit is None else time.monotonic() + limit
    poll = float(os.environ.get("PT_USB_POLL", 1.0)) if _test() else 1.0
    sess = None
    ctx.status(state="waiting_usb", message="msg.waiting_usb")
    try:
        if side == "device":
            sess = start_device(ctx)
        while True:
            ctx.check()
            if tick:
                tick()
            if getattr(sess, "watch", None) is not None:
                sess.watch.tick()
            if side == "host":
                if sess is not None and not sess.link_up():
                    sess.close()                                # unplugged before pairing: look again
                    sess = None
                if sess is None:
                    sess = start_host(ctx)                      # None until the device shows up (scan every poll)
            if sess is not None and getattr(getattr(sess, "bridge", None), "relay_peer", False):
                import net_usbrelay                     # the peer runs the userspace relay: net_usb switches
                raise PTError("msg.usb_unsupported", net_usbrelay.RELAY_PEER_DETAIL)
            if sess is not None and sess.peer_mac:
                break
            if end is not None and time.monotonic() >= end:
                raise PTError("msg.peer_not_found", "no muOS Device Link peer on USB")
            ctx.sleep(min(poll, 0.2) if sess is not None else poll)
        ctx.status(state="connecting", message="msg.connecting")
        return finish_link(ctx, side, sess.mac, sess.peer_mac, sess.link_up, sess.close,
                           bridge=sess.bridge, n_ifaces=sess.n_ifaces)
    except BaseException:
        if sess is not None:
            sess.close()
        raise


def finish_link(ctx, side, mac, peer_mac, link_up, close, bridge=None, n_ifaces=None):
    """usblink0 is bridged and the peer's MAC known: assign 169.254.N.x (journaled) and return the link."""
    import broker
    import ipaddress
    import net_usb
    local, peer = contract.usb_link_addresses(mac, peer_mac) or (None, None)
    if not local:
        raise PTError("msg.usb_unsupported", "cannot derive link addresses")
    have = broker.iface_ipv4s(IFACE)
    foreign = [a for a in have if not _link_local(a)]
    if foreign:                                             # somebody else's address: leave it alone
        raise PTError("msg.route_conflict", "%s already has %s (left untouched)" % (IFACE, foreign[0]))
    _mark(ctx.journal)
    ctx.journal.add("link_down", iface=IFACE)
    if local not in have:
        nc.assign_ip(ctx.journal, IFACE, local, network=ipaddress.IPv4Network(local + "/24", strict=False))
    ctx.log("mulink: %s side, peer %s, %s <-> %s" % (side, peer_mac, local, peer))
    link = {"transport": "usb", "role": "host" if local.endswith(".1") else "guest", "iface": IFACE,
            "local_ip": local, "peer_ip": peer, "peer_name": None, "usb_via": "mulink",
            "alive": link_up, "close": close, "guard": net_usb.both_powered}
    if bridge is not None:            # linkd: a peer that only beacons (stock muOS Device Link) is recognised
        link["muos_peer"] = {"beacons": bridge.alive, "stats": bridge.stats, "n_ifaces": n_ifaces}
    return link
