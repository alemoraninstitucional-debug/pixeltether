"""usbfs (/dev/bus/usb/BBB/DDD) bulk I/O with plain ioctls: stdlib only, no libusb / pyusb.

Used by the host side of the userspace USB relay (net_usbrelay). Everything here works on one
device node and ONE interface number that the caller found itself (find_devices); no other
interface of the device is ever claimed or detached.

ioctls (include/uapi/linux/usbdevice_fs.h, asm-generic _IOC layout used by arm, arm64 and x86):
  USBDEVFS_BULK              _IOWR('U', 2, struct usbdevfs_bulktransfer)
  USBDEVFS_GETDRIVER         _IOW ('U', 8, struct usbdevfs_getdriver)
  USBDEVFS_CLAIMINTERFACE    _IOR ('U', 15, unsigned int)
  USBDEVFS_RELEASEINTERFACE  _IOR ('U', 16, unsigned int)
  USBDEVFS_IOCTL             _IOWR('U', 18, struct usbdevfs_ioctl)
  USBDEVFS_CLEAR_HALT        _IOR ('U', 21, unsigned int)
  USBDEVFS_DISCONNECT        _IO  ('U', 22)        (inside USBDEVFS_IOCTL, per interface)
  USBDEVFS_CONNECT           _IO  ('U', 23)        (inside USBDEVFS_IOCTL, per interface)
  USBDEVFS_DISCONNECT_CLAIM  _IOR ('U', 27, struct usbdevfs_disconnect_claim)   (Linux >= 3.15)
Struct sizes come from ctypes, so the numbers are right on 32-bit (armhf: pointer 4 bytes, bulk
struct 16 bytes) and 64-bit (arm64 / x86_64: 24 bytes) builds alike.

Test hooks (PT_ALLOW_TEST=1): PT_USBFS_ROOT (else PT_MULINK_ROOT) prefixes /dev and /sys paths.
"""
import ctypes
import errno
import fcntl
import os
import struct


# ================================================================== ioctl numbers
_IOC_NONE, _IOC_WRITE, _IOC_READ = 0, 1, 2


def _ioc(direction, typ, nr, size):
    return (direction << 30) | (size << 16) | (ord(typ) << 8) | nr


class BulkTransfer(ctypes.Structure):          # struct usbdevfs_bulktransfer
    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint), ("timeout", ctypes.c_uint),
                ("data", ctypes.c_void_p)]


class IoctlReq(ctypes.Structure):              # struct usbdevfs_ioctl
    _fields_ = [("ifno", ctypes.c_int), ("ioctl_code", ctypes.c_int), ("data", ctypes.c_void_p)]


class GetDriver(ctypes.Structure):             # struct usbdevfs_getdriver
    _fields_ = [("interface", ctypes.c_uint), ("driver", ctypes.c_char * 256)]


class DisconnectClaim(ctypes.Structure):       # struct usbdevfs_disconnect_claim
    _fields_ = [("interface", ctypes.c_uint), ("flags", ctypes.c_uint), ("driver", ctypes.c_char * 256)]


USBDEVFS_BULK = _ioc(_IOC_READ | _IOC_WRITE, "U", 2, ctypes.sizeof(BulkTransfer))
USBDEVFS_GETDRIVER = _ioc(_IOC_WRITE, "U", 8, ctypes.sizeof(GetDriver))
USBDEVFS_CLAIMINTERFACE = _ioc(_IOC_READ, "U", 15, 4)
USBDEVFS_RELEASEINTERFACE = _ioc(_IOC_READ, "U", 16, 4)
USBDEVFS_IOCTL = _ioc(_IOC_READ | _IOC_WRITE, "U", 18, ctypes.sizeof(IoctlReq))
USBDEVFS_CLEAR_HALT = _ioc(_IOC_READ, "U", 21, 4)
USBDEVFS_DISCONNECT = _ioc(_IOC_NONE, "U", 22, 0)
USBDEVFS_CONNECT = _ioc(_IOC_NONE, "U", 23, 0)
USBDEVFS_DISCONNECT_CLAIM = _ioc(_IOC_READ, "U", 27, ctypes.sizeof(DisconnectClaim))
DISCONNECT_CLAIM_EXCEPT_DRIVER = 0x02

# errnos that mean "the device is gone" (unplug, re-enumeration, role switch)
GONE = (errno.ENODEV, errno.ESHUTDOWN, errno.EPROTO, errno.EPIPE, errno.EIO, errno.ENOENT,
        getattr(errno, "EILSEQ", 84))


def ioctl_numbers():
    """{name: number} for this interpreter's pointer size (tests compare them with the C headers)."""
    return {k: v for k, v in globals().items() if k.startswith("USBDEVFS_")}


# ================================================================== paths
def _root():
    if os.environ.get("PT_ALLOW_TEST") != "1":
        return ""
    return os.environ.get("PT_USBFS_ROOT") or os.environ.get("PT_MULINK_ROOT") or ""


def _p(path):
    return _root() + path


def devnode(bus, dev):
    return _p("/dev/bus/usb/%03d/%03d" % (bus, dev))


def present():
    """usbfs usable at all: /dev/bus/usb and /sys/bus/usb/devices exist."""
    return os.path.isdir(_p("/dev/bus/usb")) and os.path.isdir(_p("/sys/bus/usb/devices"))


# ================================================================== descriptors
def parse_descriptors(raw):
    """Interfaces of a raw descriptor dump (what reading /dev/bus/usb/BBB/DDD returns: the device
    descriptor followed by every configuration with its interface / endpoint descriptors).
    Returns {"vid", "pid", "interfaces": [{"ifno", "alt", "class": (c, s, p), "eps": {addr: (attr, mps)}}]}
    or None when the dump is not a device descriptor."""
    raw = bytes(raw)
    if len(raw) < 18 or raw[1] != 1 or raw[0] < 18:
        return None
    vid, pid = struct.unpack("<HH", raw[8:12])
    out = {"vid": vid, "pid": pid, "interfaces": []}
    i, cur = raw[0], None
    while i + 2 <= len(raw):
        ln, typ = raw[i], raw[i + 1]
        if ln < 2 or i + ln > len(raw):
            break
        if typ == 4 and ln >= 9:                       # interface
            cur = {"ifno": raw[i + 2], "alt": raw[i + 3], "class": (raw[i + 5], raw[i + 6], raw[i + 7]), "eps": {}}
            out["interfaces"].append(cur)
        elif typ == 5 and ln >= 7 and cur is not None:  # endpoint
            addr, attr, mps = raw[i + 2], raw[i + 3], struct.unpack("<H", raw[i + 4:i + 6])[0]
            cur["eps"][addr] = (attr & 3, mps & 0x7FF)
        i += ln
    return out


def _rd(*parts):
    try:
        with open(os.path.join(*parts)) as f:
            return f.read().strip().lower()
    except OSError:
        return ""


def find_devices(vid, pid, iface_class, eps=(0x81, 0x02)):
    """Every attached device vid:pid with an interface of class/subclass/protocol `iface_class` whose
    endpoints `eps` are bulk. [{"bus", "dev", "ifno", "devnode", "sysname", "mps"}], sorted by sysfs
    name. sysfs is read first; a device whose sysfs interface attributes are missing is checked by
    parsing the descriptors of its device node instead."""
    base = _p("/sys/bus/usb/devices")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    found = []
    for n in names:
        if ":" in n or _rd(base, n, "idVendor") != "%04x" % vid or _rd(base, n, "idProduct") != "%04x" % pid:
            continue
        try:
            bus, dev = int(_rd(base, n, "busnum")), int(_rd(base, n, "devnum"))
        except ValueError:
            continue
        hit = None
        try:
            ifaces = sorted(i for i in os.listdir(os.path.join(base, n)) if i.startswith(n + ":"))
        except OSError:
            ifaces = []
        for i in ifaces:
            try:
                cls = tuple(int(_rd(base, n, i, k) or "-1", 16)
                            for k in ("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol"))
            except ValueError:
                continue
            if cls != tuple(iface_class):
                continue
            if all(os.path.isdir(os.path.join(base, n, i, "ep_%02x" % ep))
                   and _rd(base, n, i, "ep_%02x" % ep, "bmAttributes") in ("", "02") for ep in eps):
                mps = _rd(base, n, i, "ep_%02x" % eps[0], "wMaxPacketSize")
                hit = {"ifno": int(_rd(base, n, i, "bInterfaceNumber") or "0", 16),
                       "mps": int(mps, 16) if mps else None}
                break
        if hit is None and not ifaces:                  # no interface dirs: parse the node's descriptors
            try:
                with open(devnode(bus, dev), "rb") as f:
                    d = parse_descriptors(f.read(4096))
            except OSError:
                d = None
            for itf in (d or {}).get("interfaces", []):
                if itf["class"] == tuple(iface_class) and all(itf["eps"].get(ep, (0,))[0] == 2 for ep in eps):
                    hit = {"ifno": itf["ifno"], "mps": itf["eps"][eps[0]][1]}
                    break
        if hit:
            hit.update(bus=bus, dev=dev, devnode=devnode(bus, dev), sysname=n)
            found.append(hit)
    return found


def _bulk_pair(eps):
    """(in, out) addresses of the first bulk IN and bulk OUT endpoint of {addr: (attr, mps)}."""
    ins = sorted(a for a, (t, _m) in eps.items() if t == 2 and a & 0x80)
    outs = sorted(a for a, (t, _m) in eps.items() if t == 2 and not a & 0x80)
    return (ins[0] if ins else None), (outs[0] if outs else None)


def link_interfaces(vid, pid):
    """Every attached vid:pid device with ALL its interfaces and their real bulk endpoint addresses
    (the gadget's UDC numbers the endpoints, so they are read, never assumed):
    [{"bus", "dev", "devnode", "sysname", "interfaces": [{"ifno", "class": (c, s, p), "ep_in", "ep_out",
    "mps"}]}]. sysfs first, the device node's descriptors when sysfs has no interface directories."""
    base = _p("/sys/bus/usb/devices")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for n in names:
        if ":" in n or _rd(base, n, "idVendor") != "%04x" % vid or _rd(base, n, "idProduct") != "%04x" % pid:
            continue
        try:
            bus, dev = int(_rd(base, n, "busnum")), int(_rd(base, n, "devnum"))
        except ValueError:
            continue
        itfs = []
        try:
            dirs = sorted(i for i in os.listdir(os.path.join(base, n)) if i.startswith(n + ":"))
        except OSError:
            dirs = []
        for i in dirs:
            try:
                cls = tuple(int(_rd(base, n, i, k) or "-1", 16)
                            for k in ("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol"))
                ifno = int(_rd(base, n, i, "bInterfaceNumber") or "0", 16)
            except ValueError:
                continue
            eps = {}
            try:
                for e in os.listdir(os.path.join(base, n, i)):
                    if e.startswith("ep_") and len(e) == 5:
                        attr = _rd(base, n, i, e, "bmAttributes") or "02"
                        mps = _rd(base, n, i, e, "wMaxPacketSize") or "0"
                        eps[int(e[3:], 16)] = (int(attr, 16) & 3, int(mps, 16))
            except (OSError, ValueError):
                pass
            ep_in, ep_out = _bulk_pair(eps)
            itfs.append({"ifno": ifno, "class": cls, "ep_in": ep_in, "ep_out": ep_out,
                         "mps": eps.get(ep_in, (0, None))[1] if ep_in is not None else None})
        if not dirs:
            try:
                with open(devnode(bus, dev), "rb") as f:
                    d = parse_descriptors(f.read(4096))
            except OSError:
                d = None
            for itf in (d or {}).get("interfaces", []):
                if itf.get("alt"):
                    continue
                ep_in, ep_out = _bulk_pair(itf["eps"])
                itfs.append({"ifno": itf["ifno"], "class": itf["class"], "ep_in": ep_in, "ep_out": ep_out,
                             "mps": itf["eps"].get(ep_in, (0, None))[1] if ep_in is not None else None})
        out.append({"bus": bus, "dev": dev, "devnode": devnode(bus, dev), "sysname": n,
                    "interfaces": sorted(itfs, key=lambda x: x["ifno"])})
    return out


def describe(dev, names=None):
    """One log line for a link_interfaces() device: "4-1 (bus 4 dev 3): if0 ff/4d/4c Device Link
    eps 81/02, if1 ff/4d/52 relay eps 82/01"."""
    names = names or {}
    parts = []
    for i in dev["interfaces"]:
        c = i["class"]
        tag = names.get(tuple(c))
        parts.append("if%d %02x/%02x/%02x%s eps %s/%s" % (
            i["ifno"], c[0] & 0xFF, c[1] & 0xFF, c[2] & 0xFF, " " + tag if tag else "",
            "%02x" % i["ep_in"] if i["ep_in"] is not None else "-",
            "%02x" % i["ep_out"] if i["ep_out"] is not None else "-"))
    return "%s (bus %d dev %d): %s" % (dev["sysname"], dev["bus"], dev["dev"], ", ".join(parts) or "no interfaces")


def find_link(vid, pid, iface_class):
    """The first device / interface of class `iface_class` with a bulk IN and OUT endpoint:
    {"bus", "dev", "devnode", "sysname", "ifno", "ep_in", "ep_out", "mps"} or None."""
    for d in link_interfaces(vid, pid):
        for i in d["interfaces"]:
            if tuple(i["class"]) == tuple(iface_class) and i["ep_in"] is not None and i["ep_out"] is not None:
                return {"bus": d["bus"], "dev": d["dev"], "devnode": d["devnode"], "sysname": d["sysname"],
                        "ifno": i["ifno"], "ep_in": i["ep_in"], "ep_out": i["ep_out"], "mps": i["mps"],
                        "n_ifaces": len(d["interfaces"])}
    return None


# ================================================================== the device
class UsbfsDevice:
    """One claimed interface of one usbfs device node; bulk transfers on two endpoints.

    read()  -> bytes of one transfer, b"" on timeout (idle), None once the device is gone.
    write(data)  -> one transfer; OSError when gone or not accepted within write_timeout_ms.
    """

    def __init__(self, fd, ifno, ep_in=0x81, ep_out=0x02, timeout_ms=500, read_size=65536, ioctl=None,
                 write_timeout_ms=3000):
        self.fd, self.ifno, self.ep_in, self.ep_out = fd, ifno, ep_in, ep_out
        self.timeout_ms, self.read_size, self.write_timeout_ms = timeout_ms, read_size, write_timeout_ms
        self.ioctl = ioctl or fcntl.ioctl
        self.claimed = False
        self.detached = None             # name of the kernel driver we detached from OUR interface
        self._rbuf = ctypes.create_string_buffer(read_size)

    @classmethod
    def open(cls, path, ifno, **kw):
        return cls(os.open(path, os.O_RDWR | getattr(os, "O_CLOEXEC", 0)), ifno, **kw)

    # ---- interface ownership
    def driver(self):
        """Name of the kernel driver bound to our interface, or None."""
        req = GetDriver(self.ifno, b"")
        try:
            self.ioctl(self.fd, USBDEVFS_GETDRIVER, req, True)
        except OSError:
            return None                  # ENODATA: no driver
        return req.driver.decode("ascii", "replace") or None

    def claim(self):
        """Claim our interface. A kernel driver bound to it (never to any other interface) is detached
        first; it is re-attached by release()."""
        try:
            self.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, struct.pack("I", self.ifno))
            self.claimed = True
            return
        except OSError as e:
            if e.errno != errno.EBUSY:
                raise
        name = self.driver()
        if name == "usbfs":
            raise OSError(errno.EBUSY, "interface %d is claimed by another program" % self.ifno)
        try:                             # atomic: disconnect any driver except usbfs, then claim
            dc = DisconnectClaim(self.ifno, DISCONNECT_CLAIM_EXCEPT_DRIVER, b"usbfs")
            self.ioctl(self.fd, USBDEVFS_DISCONNECT_CLAIM, dc, True)
        except OSError as e:
            if e.errno not in (errno.ENOTTY, errno.EINVAL):
                raise
            req = IoctlReq(self.ifno, USBDEVFS_DISCONNECT, None)          # older kernels: two steps
            self.ioctl(self.fd, USBDEVFS_IOCTL, req, True)
            self.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, struct.pack("I", self.ifno))
        self.detached = name
        self.claimed = True

    def release(self):
        if self.claimed:
            try:
                self.ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, struct.pack("I", self.ifno))
            except OSError:
                pass
            self.claimed = False
        if self.detached:                # give our interface back to the driver it had
            try:
                self.ioctl(self.fd, USBDEVFS_IOCTL, IoctlReq(self.ifno, USBDEVFS_CONNECT, None), True)
            except OSError:
                pass
            self.detached = None

    def clear_halt(self, ep):
        try:
            self.ioctl(self.fd, USBDEVFS_CLEAR_HALT, struct.pack("I", ep))
        except OSError:
            pass

    def close(self):
        self.release()
        try:
            os.close(self.fd)
        except OSError:
            pass

    # ---- bulk
    def _bulk(self, ep, buf, size, timeout_ms):
        req = BulkTransfer(ep, size, timeout_ms, ctypes.cast(buf, ctypes.c_void_p))
        return self.ioctl(self.fd, USBDEVFS_BULK, req, True)

    def read(self):
        try:
            n = self._bulk(self.ep_in, self._rbuf, self.read_size, self.timeout_ms)
        except OSError as e:
            if e.errno in (errno.ETIMEDOUT, errno.EINTR, errno.EAGAIN):
                return b""               # idle; lets the caller notice stop()
            return None
        return self._rbuf.raw[:n]

    def write(self, data):
        """One bulk OUT transfer. A timeout is NOT retried: part of the transfer may already be on the
        wire, and a resend would splice two records together. The caller treats it as a broken link
        (the session is closed and the device opened again)."""
        data = bytes(data)
        buf = ctypes.create_string_buffer(data, len(data))
        n = self._bulk(self.ep_out, buf, len(data), self.write_timeout_ms)
        if n != len(data):
            raise OSError(errno.EIO, "short bulk write (%d of %d)" % (n, len(data)))
