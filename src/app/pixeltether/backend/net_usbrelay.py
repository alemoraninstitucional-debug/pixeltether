"""PixelTether USB relay: a USB cable link with NO kernel network support (no ECM/NCM/RNDIS, no TUN).

Pure userspace, stdlib only. Needs on the DEVICE side (RECEIVES power) configfs + the FunctionFS
function (CONFIG_USB_CONFIGFS_F_FS) and a UDC, on the HOST side (TRANSMITS power / OTG adapter)
only usbfs (/dev/bus/usb). Field case: RG353V dArkOS 5.10 has F_FS but no TUN and no network gadget.

USB layer -- identical to the PixelTether Device Link (net_mulink), so the same gadget, broker ops and
host discovery work:
  device 1d6b:0110, one interface ff/4d/4c, bulk IN 0x81 / bulk OUT 0x02 (64 FS / 512 HS);
  record = one bulk transfer = 2-byte big-endian length + one Ethernet frame, plus one 0x00 byte
  when (2 + len) % 64 == 0 so a transfer never ends on a full packet.

Frames -- Ethernet II, EtherType 0x88B6 (IEEE 802 "local experimental 2"; Device Link beacons use
0x88B5): dst = ff:ff:ff:ff:ff:ff, src = our random locally administered MAC, payload = one relay
message. A TAP-based Device Link peer hands such frames to its kernel, which drops them, so the two
protocols never confuse each other; is_relay_frame() lets net_mulink notice a relay peer.

Relay message = "PTRL" + version 0x01 + type + body (all integers big endian):
  0x01 HELLO   flags u8 (bit0 = we are the USB host), reserved u8, max_frame u16, nonce u64.
               Every 1 s while searching, every 2 s once paired; answered at once when a peer is
               new; a new nonce from a known peer means it restarted (all streams are reset). The
               peer is gone after 15 s without any frame. Frames bigger than 1518 bytes are sent
               only after the peer announced a larger max_frame (min of both sides is used).
  0x02 PORTS   n_tcp u16, n_tcp x port u16, n_udp u16, n_udp x port u16: the TCP listeners and UDP
               sockets the sender's programs have on its link address (read from /proc/net/tcp|udp).
               Sent on every change and with every HELLO. The receiver mirrors them on the peer
               address: it listens / binds there so local programs can reach them.
  0x10 UDP     sport u16, dport u16, datagram.
  0x20 OPEN    sid u32, sport u16, dport u16, window u32      (a local program connected)
  0x21 ACCEPT  sid u32, window u32                            (the target accepted)
  0x22 DATA    sid u32, bytes
  0x23 CREDIT  sid u32, n u32                                 (receiver consumed n more bytes)
  0x24 FIN     sid u32                                        (sender's side closed for writing)
  0x25 RST     sid u32                                        (abort; also the answer to a failed OPEN)
  sid: bit 31 is set when the SENDER of the message opened the stream, so both sides can number
  their own streams independently. Flow control: a side may have at most `window` (256 KiB)
  unacknowledged bytes per stream in flight; head-of-line blocking of the shared USB pipe is
  therefore bounded and one slow program never stalls the others.

Loopback tunnel -- what the cores and linkd see:
  local_ip = 127.77.0.1 (LOCAL), peer_ip = 127.77.0.2 (PEER) on BOTH consoles. Linux routes all of
  127.0.0.0/8 to lo, so nothing is configured: no address, no route, no interface.
  * UDP: the relay binds PEER:p for the PixelTether ports (47771, 47772, 47774), for every UDP port
    the peer announced and, on demand, for the source port of datagrams coming from the peer. A
    datagram a program sends from LOCAL:s to PEER:d arrives at our PEER:d socket and is sent as
    UDP(s, d); the other relay sends it from ITS PEER:s socket to ITS LOCAL:d. Ports are preserved
    end to end, so replies, address filters (gpSP "from == peer_ip") and port arithmetic
    (gpSP base+1 / base+2) work unchanged.
  * TCP: a listener a program has on LOCAL:p (any p) is announced; the other relay listens on
    PEER:p. A connection there becomes a stream; the far relay connects from PEER:sport (same
    port when free) to LOCAL:p, so accept() sees peer_ip as the source.
  * Requirement for the programs: bind the session's local_ip (127.77.0.1), never INADDR_ANY on a
    PixelTether port, because the relay itself must own PEER:p. gpSP (replica_net.c) and Gambatte
    Direct Link (pt_directlink.cpp) already bind local_ip; Gambatte's classic network serial mode
    (net_serial.cpp) binds local_ip in relay mode since this change. A wildcard listener on one of
    the known ports is still mirrored (WILD_PORTS) so it stays reachable.

Roles: USB host = "host" (Gambatte server), USB device = "guest".

utun (net_utun) -- a peer that only speaks the TAP Device Link (stock muOS, or PixelTether's net_mulink
on a console with TUN) while this console has no TUN: the relay switches IN PLACE to a userspace
TCP/IP endpoint on the same USB records (Device Link beacons, ARP, IPv4, ICMP, UDP, TCP at
169.254.N.x). The programs keep the loopback tunnel above; only the far side of the relay changes.
  device side: utun="auto" -- HELLO first; Device Link beacons and no HELLO for MULINK_ONLY_AFTER s
               -> utun (the device presents the relay; a PixelTether host answers with HELLO).
  host side:   probe_device() listens before sending anything: HELLO -> relay, beacons -> the TAP
               Device Link when TUN exists (net_mulink) else utun="now" (net_usb decides and logs).

UNVERIFIED on real hardware: FunctionFS descriptor acceptance / endpoint I/O on dwc3, usbfs ioctls on
the real kernels, unplug behaviour, throughput. Unit tests run the whole tunnel (UDP + TCP, both
directions, two relays, the record framing) over socket pairs standing in for the bulk pipes.
"""
import collections
import errno
import os
import select
import socket
import struct
import threading
import time

import contract
import ptlog

VID, PID = 0x1D6B, 0x0110
IFACE_CLASS = (0xFF, 0x4D, 0x4C)
RELAY_IFACE_CLASS = (0xFF, 0x4D, 0x52)   # "R": the relay interface of the dual-interface device
EP_IN, EP_OUT = 0x81, 0x02

LOCAL_ADDR, PEER_ADDR = "127.77.0.1", "127.77.0.2"
ETHERTYPE = 0x88B6
MAGIC, VERSION = b"PTRL", 1
BROADCAST = b"\xff" * 6
BASE_FRAME = 1518                  # what every Device Link implementation accepts
JUMBO_FRAME = 16384                # ours, used once both sides announced it
WINDOW = 256 * 1024                # per stream and direction; CREDIT is sent after window/8 bytes
SEARCH_PERIOD, PAIRED_PERIOD, PEER_TIMEOUT = 1.0, 2.0, 15.0
SCAN_PERIOD = 0.1
FLOW_IDLE = 120.0                  # on-demand UDP sockets idle this long are closed
MULINK_ONLY_AFTER = 5.0            # Device Link beacons but no HELLO for this long: TAP-only peer

T_HELLO, T_PORTS, T_UDP = 0x01, 0x02, 0x10
T_OPEN, T_ACCEPT, T_DATA, T_CREDIT, T_FIN, T_RST = 0x20, 0x21, 0x22, 0x23, 0x24, 0x25
OPENER = 0x80000000
HDR = 14 + 6                       # Ethernet header + "PTRL" + version + type


def static_udp_ports():
    """UDP ports of the peer the relay always serves (linkd diag/pairing, gpSP beacon and inputs)."""
    return sorted({contract.peer_port(n) for n in ("DIAG", "BEACON", "INPUT")})


def utun_ports():
    """(tcp, udp) ports the utun endpoint listens / binds on the peer address for the local programs
    (there is no PORTS announcement from a TAP peer): linkd, gpSP and Gambatte, ours and the peer's.
    Tests add ports with PT_UTUN_TCP / PT_UTUN_UDP (comma lists, PT_ALLOW_TEST=1 only)."""
    names_tcp, names_udp = ("DIAG", "SESSION", "GAMBATTE", "GAMBATTE_ID"), ("DIAG", "BEACON", "INPUT")
    tcp = {contract.port(n) for n in names_tcp} | {contract.peer_port(n) for n in names_tcp}
    udp = {contract.port(n) for n in names_udp} | {contract.peer_port(n) for n in names_udp}
    if os.environ.get("PT_ALLOW_TEST") == "1":
        for var, dst in (("PT_UTUN_TCP", tcp), ("PT_UTUN_UDP", udp)):
            for p in (os.environ.get(var) or "").split(","):
                if p.strip().isdigit():
                    dst.add(int(p))
    return tcp, udp


def wild_ports():
    """Ports whose INADDR_ANY sockets are mirrored too (the PixelTether port table)."""
    return {contract.port(n) for n in ("DIAG", "BEACON", "SESSION", "INPUT", "GAMBATTE", "GAMBATTE_ID")}


# ================================================================== records (same as net_mulink)
def encode_record(frame, max_frame=JUMBO_FRAME):
    if not 0 < len(frame) <= max_frame:
        raise ValueError("frame size")
    rec = struct.pack(">H", len(frame)) + bytes(frame)
    if len(rec) % 64 == 0:
        rec += b"\x00"
    return rec


def decode_record(data, max_frame=JUMBO_FRAME):
    if len(data) < 2:
        return None
    n = struct.unpack(">H", bytes(data[:2]))[0]
    if n == 0 or n > max_frame or n + 2 > len(data):
        return None
    return bytes(data[2:2 + n])


# ================================================================== frames and messages
def random_mac():
    b = bytearray(os.urandom(6))
    b[0] = (b[0] & 0xFE) | 0x02
    return bytes(b)


def mac_str(raw):
    return ":".join("%02x" % x for x in raw)


def make_frame(src, mtype, body=b"", dst=BROADCAST):
    return dst + src + struct.pack(">H", ETHERTYPE) + MAGIC + bytes([VERSION, mtype]) + bytes(body)


def parse_frame(frame):
    """(src_mac_bytes, type, body) of a relay frame, else None."""
    if len(frame) < HDR or struct.unpack(">H", frame[12:14])[0] != ETHERTYPE:
        return None
    if frame[14:18] != MAGIC or frame[18] != VERSION:
        return None
    return bytes(frame[6:12]), frame[19], bytes(frame[20:])


def is_relay_frame(frame):
    """True for a relay frame (any type). The hook net_mulink can use to notice a relay peer."""
    return parse_frame(frame) is not None


def is_relay_hello(frame):
    p = parse_frame(frame)
    return p is not None and p[1] == T_HELLO


def hello_body(host, max_frame, nonce):
    return struct.pack(">BBHQ", 1 if host else 0, 0, max_frame, nonce)


def parse_hello(body):
    if len(body) < 12:
        return None
    flags, _r, mf, nonce = struct.unpack(">BBHQ", body[:12])
    return {"host": bool(flags & 1), "max_frame": max(BASE_FRAME, mf), "nonce": nonce}


def ports_body(tcp, udp):
    tcp, udp = sorted(tcp), sorted(udp)
    return (struct.pack(">H", len(tcp)) + b"".join(struct.pack(">H", p) for p in tcp)
            + struct.pack(">H", len(udp)) + b"".join(struct.pack(">H", p) for p in udp))


def parse_ports(body):
    try:
        n = struct.unpack(">H", body[:2])[0]
        tcp = set(struct.unpack(">%dH" % n, body[2:2 + 2 * n]))
        o = 2 + 2 * n
        m = struct.unpack(">H", body[o:o + 2])[0]
        udp = set(struct.unpack(">%dH" % m, body[o + 2:o + 2 + 2 * m]))
    except struct.error:
        return None
    return tcp, udp


# ================================================================== /proc/net scanning
def _hex_ip(h):
    return socket.inet_ntoa(struct.pack("=I", int(h, 16)))


def scan_proc(path, want_state=None):
    """[(ip, port, state)] of the IPv4 sockets in a /proc/net/{tcp,udp} file."""
    out = []
    try:
        with open(path) as f:
            next(f, None)
            for line in f:
                p = line.split()
                if len(p) < 4 or ":" not in p[1]:
                    continue
                h, port = p[1].split(":")
                st = int(p[3], 16)
                if want_state is not None and st != want_state:
                    continue
                out.append((_hex_ip(h), int(port, 16), st))
    except (OSError, ValueError):
        pass
    return out


def local_ports(local, proc_net="/proc/net", wild=()):
    """(tcp_listeners, udp_sockets): {port: address} of the sockets bound to `local`, plus the
    INADDR_ANY ones on a port in `wild`."""
    def pick(entries):
        got = {}
        for ip, port, _st in entries:
            if ip == local or (ip == "0.0.0.0" and port in wild):
                got.setdefault(port, local)
        return got
    return (pick(scan_proc(os.path.join(proc_net, "tcp"), 0x0A)),
            pick(scan_proc(os.path.join(proc_net, "udp"))))


def loopback_ok(addrs=(LOCAL_ADDR, PEER_ADDR)):
    """Both link addresses usable on lo (true wherever lo has the usual 127.0.0.1/8)."""
    for a in addrs:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind((a, 0))
        except OSError:
            return False
        finally:
            s.close()
    return True


# ================================================================== streams
class Stream:
    __slots__ = ("key", "sock", "state", "credit", "out", "unreported", "local_eof", "peer_eof",
                 "shut", "dport")

    def __init__(self, key, sock, state, credit=0, dport=0):
        self.key, self.sock, self.state, self.credit, self.dport = key, sock, state, credit, dport
        self.out = bytearray()
        self.unreported = 0
        self.local_eof = self.peer_eof = self.shut = False


def _abort(sock):
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


# ================================================================== the relay
class Relay:
    """Two threads: USB reader (records -> queue) and the loop (sockets, timers, all USB writes).

      usb_read()  -> bytes of one transfer, b"" when idle, None when the USB side is gone
      usb_write(record)   (blocking; raises when the USB side is gone)
    """

    def __init__(self, usb_read, usb_write, host, mac=None, local=LOCAL_ADDR, peer=PEER_ADDR,
                 udp_ports=None, wild=None, proc_net="/proc/net", max_frame=JUMBO_FRAME, window=WINDOW,
                 clock=time.monotonic, search_period=SEARCH_PERIOD, paired_period=PAIRED_PERIOD,
                 timeout=PEER_TIMEOUT, scan_period=SCAN_PERIOD, name="relay", utun="off", utun_ports=None):
        self.usb_read, self.usb_write, self.host = usb_read, usb_write, host
        self.mac = mac or random_mac()
        self.local, self.peer = local, peer
        self.static_udp = list(static_udp_ports() if udp_ports is None else udp_ports)
        self.wild = set(wild_ports() if wild is None else wild)
        self.proc_net = proc_net
        self.own_max = max_frame
        self.window = window
        self.clock = clock
        self.periods = (search_period, paired_period)
        self.timeout, self.scan_period = timeout, scan_period
        self.name = name
        self.nonce = struct.unpack(">Q", os.urandom(8))[0]
        # peer state
        self.peer_mac = None
        self.peer_nonce = None
        self.peer_seen = None
        self.peer_max = BASE_FRAME
        self.mulink_seen = None           # first Device Link (TAP) beacon from the cable
        # sockets
        self.udp = {}                     # port -> socket bound to (peer, port)
        self.udp_kind = {}                # port -> "static" | "mirror" | "flow"
        self.udp_used = {}
        self.udp_src = {}                 # local source port -> local address it came from
        self.listeners = {}               # port -> listening socket on (peer, port)
        self.tcp_target = {}              # port -> local address of our own listener
        self.streams = {}                 # ("m"|"p", n) -> Stream
        self.by_fd = {}
        self.next_sid = 1
        self.my_ports = (None, None)      # last announced (tcp, udp)
        # threads
        self.inq = collections.deque()
        self.wake_r, self.wake_w = os.pipe()
        for fd in (self.wake_r, self.wake_w):
            os.set_blocking(fd, False)
        self.stopping = threading.Event()
        self.dead = False
        self.error = None
        self.threads = []
        self.lock = threading.Lock()
        self.stats = collections.Counter()
        # utun: "off" | "auto" (switch when the peer only speaks the TAP Device Link) | "now"
        self.utun = utun
        self.utun_ports = utun_ports
        self.stack = None

    # ---------------------------------------------------------------- state
    def paired(self):
        with self.lock:
            return (not self.dead and self.peer_seen is not None
                    and self.clock() - self.peer_seen <= self.timeout)

    alive = paired

    def link_up(self):
        return not self.dead

    def peer_kind(self):
        """"relay" once a HELLO came, "utun" once the userspace stack runs (or is about to), "mulink"
        when only Device Link beacons came for a while and utun is off, else None."""
        if self.stack is not None:
            return "utun"
        if self.peer_nonce is not None:
            return "relay"
        if self._tap_only_peer():
            return "utun" if self.utun != "off" else "mulink"
        return None

    def _tap_only_peer(self):
        return self.mulink_seen is not None and self.clock() - self.mulink_seen >= MULINK_ONLY_AFTER

    # ---------------------------------------------------------------- utun
    def _go_utun(self, reason):
        """Become a userspace TCP/IP endpoint on the Device Link wire (no relay frames any more)."""
        import net_utun
        if self.stack is not None:
            return
        ptlog.log("%s: switching to utun (userspace TCP/IP on the Device Link wire): %s" % (self.name, reason))
        with self.lock:
            self.peer_seen = None
            self.peer_mac = None
        self.stack = net_utun.Stack(self)
        self.periods = (SEARCH_PERIOD, 5.0)            # Device Link beacon periods
        tcp, udp = self.utun_ports if self.utun_ports is not None else utun_ports()
        self._mirror(set(tcp), set(udp) | set(self.static_udp))
        self.stats["utun"] = 1

    def _tick(self, now):
        """Timers of the loop: the auto switch and the stack. The next deadline or None."""
        if self.stack is None and self.utun == "auto" and self.peer_nonce is None and self._tap_only_peer():
            self._go_utun("the peer sends Device Link beacons but no relay HELLO for %.0f s" % MULINK_ONLY_AFTER)
        if self.stack is not None:
            return self.stack.tick(now)
        return None

    def utun_addresses(self):
        """(local, peer) link-local addresses of the utun endpoint, else (None, None)."""
        return self.stack.addresses() if self.stack is not None else (None, None)

    def eff_max(self):
        return min(self.own_max, self.peer_max) if self.peer_nonce is not None else BASE_FRAME

    def _fail(self, exc):
        if not self.stopping.is_set():
            self.error = exc
            ptlog.log("%s stopped: %r" % (self.name, exc))
        self.dead = True
        self.stopping.set()
        self._wake()

    def _wake(self):
        try:
            os.write(self.wake_w, b"\0")
        except OSError:
            pass

    # ---------------------------------------------------------------- USB out
    def send(self, mtype, body=b""):
        if self.stack is not None:
            return self.stack.from_relay(mtype, body)
        frame = make_frame(self.mac, mtype, body)
        self.usb_write(encode_record(frame, max(self.eff_max(), len(frame)) if mtype == T_HELLO else self.eff_max()))
        self.stats["tx_%02x" % mtype] += 1

    def _hello(self):
        if self.stack is not None:
            return self.stack.beacon()
        self.send(T_HELLO, hello_body(self.host, self.own_max, self.nonce))
        self._announce(force=True)

    def _announce(self, force=False):
        tcp, udp = local_ports(self.local, self.proc_net, self.wild)
        self.tcp_target = tcp
        cur = (frozenset(tcp), frozenset(udp))
        if force or cur != self.my_ports:
            self.my_ports = cur
            self.send(T_PORTS, ports_body(tcp, udp))

    # ---------------------------------------------------------------- threads
    def _reader(self):
        try:
            while not self.stopping.is_set():
                data = self.usb_read()
                if data is None:
                    raise ConnectionError("usb link gone")
                if not data:
                    continue
                frame = decode_record(data, self.own_max)
                if frame is None:
                    self.stats["bad_record"] += 1
                    continue
                self.inq.append(frame)
                self._wake()
        except Exception as e:
            self._fail(e)

    def start(self):
        for a in (self.local, self.peer):
            if not loopback_ok((a,)):
                raise OSError(errno.EADDRNOTAVAIL, "loopback address %s unavailable" % a)
        for p in self.static_udp:
            self._udp_open(p, "static")
        if self.utun == "now":
            self._go_utun("the USB device sends Device Link beacons")
        for fn in (self._reader, self._loop):
            t = threading.Thread(target=fn, daemon=True, name="%s-%s" % (self.name, fn.__name__.strip("_")))
            t.start()
            self.threads.append(t)
        return self

    def stop(self, join=1.0):
        self.stopping.set()
        self._wake()
        for t in self.threads:
            if t is not threading.current_thread():
                t.join(join)
        self._close_all()

    def _close_all(self):
        for st in list(self.streams.values()):
            _abort(st.sock)
        self.streams.clear()
        self.by_fd.clear()
        for d in (self.listeners, self.udp):
            for s in d.values():
                try:
                    s.close()
                except OSError:
                    pass
            d.clear()
        for fd in (self.wake_r, self.wake_w):
            try:
                os.close(fd)
            except OSError:
                pass
        self.wake_r = self.wake_w = -1

    # ---------------------------------------------------------------- main loop
    def _loop(self):
        next_hello = 0.0
        next_scan = 0.0
        next_gc = self.clock() + 5.0
        try:
            while not self.stopping.is_set():
                now = self.clock()
                if now >= next_hello:
                    self._hello()
                    next_hello = now + self.periods[1 if self.paired() else 0]
                if now >= next_scan:
                    self._announce()
                    next_scan = now + self.scan_period
                if now >= next_gc:
                    self._gc(now)
                    next_gc = now + 5.0
                next_tick = self._tick(now)
                rl, wl = [self.wake_r], []
                rl += list(self.udp.values()) + list(self.listeners.values())
                for st in self.streams.values():
                    if st.state == "connecting":
                        wl.append(st.sock)
                    elif st.state == "open":
                        if not st.local_eof and st.credit > 0:
                            rl.append(st.sock)
                        if st.out:
                            wl.append(st.sock)
                wait = max(0.0, min(next_hello, next_scan, next_tick if next_tick is not None else next_scan)
                           - self.clock())
                try:
                    r, w, _ = select.select(rl, wl, [], min(wait, 0.25))
                except (OSError, ValueError):
                    self._prune_closed()
                    continue
                if self.wake_r in r:
                    try:
                        while os.read(self.wake_r, 4096):
                            pass
                    except OSError:
                        pass
                while self.inq:
                    self._on_frame(self.inq.popleft())
                for s in r:
                    if s == self.wake_r:
                        continue
                    self._on_readable(s)
                for s in w:
                    self._on_writable(s)
        except Exception as e:
            ptlog.log_exc("%s loop" % self.name)
            self._fail(e)

    def _prune_closed(self):
        for st in list(self.streams.values()):
            if st.sock.fileno() < 0:
                self._drop(st)

    def _gc(self, now):
        for p in [p for p, k in self.udp_kind.items() if k == "flow" and now - self.udp_used.get(p, 0) > FLOW_IDLE]:
            self._udp_close(p)

    # ---------------------------------------------------------------- inbound frames
    def _on_frame(self, frame):
        if self.stack is not None:
            return self.stack.on_frame(frame)
        p = parse_frame(frame)
        if p is None:
            import net_mulink
            if net_mulink.parse_beacon(frame, mac_str(self.mac)):
                if self.mulink_seen is None:
                    self.mulink_seen = self.clock()
                self.stats["mulink_beacon"] += 1
            else:
                self.stats["foreign_frame"] += 1
            return
        src, mtype, body = p
        if src == self.mac:
            return
        with self.lock:
            self.peer_seen = self.clock()
        self.stats["rx_%02x" % mtype] += 1
        if mtype == T_HELLO:
            h = parse_hello(body)
            if h is None:
                return
            fresh = self.peer_nonce != h["nonce"] or self.peer_mac != src
            if fresh and self.peer_nonce is not None:
                ptlog.log("%s: peer restarted, resetting streams" % self.name)
                self._reset_peer_state()
            self.peer_mac, self.peer_nonce, self.peer_max = src, h["nonce"], h["max_frame"]
            if fresh:
                self._hello()                         # answer a new peer at once (only then: no ping-pong)
        elif mtype == T_PORTS:
            got = parse_ports(body)
            if got:
                self._mirror(*got)
        elif mtype == T_UDP and len(body) >= 4:
            sport, dport = struct.unpack(">HH", body[:4])
            self._udp_deliver(sport, dport, body[4:])
        elif mtype in (T_OPEN, T_ACCEPT, T_DATA, T_CREDIT, T_FIN, T_RST) and len(body) >= 4:
            sid = struct.unpack(">I", body[:4])[0]
            key = ("p" if sid & OPENER else "m", sid & ~OPENER)
            self._on_stream_msg(mtype, key, body[4:])

    def _reset_peer_state(self):
        for st in list(self.streams.values()):
            self._drop(st, abort=True)
        self._mirror(set(), set())

    # ---------------------------------------------------------------- UDP
    def _udp_open(self, port, kind):
        if port in self.udp:
            if kind != "flow" and self.udp_kind.get(port) == "flow":
                self.udp_kind[port] = kind
            return self.udp[port]
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((self.peer, port))
        except OSError as e:
            s.close()
            self.stats["udp_bind_fail"] += 1
            ptlog.log("%s: cannot bind udp %s:%d: %s" % (self.name, self.peer, port, e))
            return None
        s.setblocking(False)
        self.udp[port], self.udp_kind[port], self.udp_used[port] = s, kind, self.clock()
        return s

    def _udp_close(self, port):
        s = self.udp.pop(port, None)
        self.udp_kind.pop(port, None)
        self.udp_used.pop(port, None)
        if s:
            s.close()

    def _udp_deliver(self, sport, dport, data):
        s = self._udp_open(sport, "flow")
        if s is None:
            self.stats["udp_drop"] += 1
            return
        self.udp_used[sport] = self.clock()
        try:
            s.sendto(data, (self.udp_src.get(dport, self.local), dport))
            self.stats["udp_in"] += 1
        except OSError:
            self.stats["udp_drop"] += 1

    def _udp_readable(self, port, s):
        while True:
            try:
                data, addr = s.recvfrom(65535)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return
            self.udp_used[port] = self.clock()
            if not addr[0].startswith("127."):
                continue
            if addr[0] != self.local:
                if len(self.udp_src) > 1024:
                    self.udp_src.clear()
                self.udp_src[addr[1]] = addr[0]       # a program bound elsewhere on lo: answer it there
            else:
                self.udp_src.pop(addr[1], None)
            if HDR + 4 + len(data) > self.eff_max():
                self.stats["udp_too_big"] += 1
                continue
            self.send(T_UDP, struct.pack(">HH", addr[1], port) + data)
            self.stats["udp_out"] += 1

    # ---------------------------------------------------------------- mirroring
    def _mirror(self, tcp, udp):
        for p in list(self.listeners):
            if p not in tcp:
                self.listeners.pop(p).close()
        for p in tcp:
            if p in self.listeners:
                continue
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((self.peer, p))
                s.listen(8)
            except OSError as e:
                s.close()
                self.stats["tcp_listen_fail"] += 1
                ptlog.log("%s: cannot listen on %s:%d: %s" % (self.name, self.peer, p, e))
                continue
            s.setblocking(False)
            self.listeners[p] = s
        for p, k in list(self.udp_kind.items()):
            if k == "mirror" and p not in udp:
                self.udp_kind[p] = "flow"             # still in use for a while; collected when idle
                self.udp_used[p] = self.clock()
        for p in udp:
            self._udp_open(p, "mirror")

    # ---------------------------------------------------------------- TCP
    def _sid_wire(self, st):
        n = st.key[1]
        return n | OPENER if st.key[0] == "m" else n

    def _smsg(self, mtype, st, body=b""):
        self.send(mtype, struct.pack(">I", self._sid_wire(st)) + body)

    def _add(self, st):
        self.streams[st.key] = st
        self.by_fd[st.sock.fileno()] = st

    def _drop(self, st, abort=False, notify=False):
        if notify:
            try:
                self._smsg(T_RST, st)
            except Exception:
                pass
        self.streams.pop(st.key, None)
        for fd, x in list(self.by_fd.items()):
            if x is st:
                del self.by_fd[fd]
        if abort:
            _abort(st.sock)
        else:
            try:
                st.sock.close()
            except OSError:
                pass

    def _accept(self, port, ls):
        try:
            c, addr = ls.accept()
        except OSError:
            return
        c.setblocking(False)
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        n = self.next_sid
        self.next_sid = (self.next_sid % 0x7FFFFFFF) + 1
        st = Stream(("m", n), c, "opening", 0, port)
        self._add(st)
        self._smsg(T_OPEN, st, struct.pack(">HHI", addr[1], port, self.window))
        self.stats["tcp_open_out"] += 1

    def _on_stream_msg(self, mtype, key, body):
        st = self.streams.get(key)
        if mtype == T_OPEN:
            if key[0] != "p" or st is not None or len(body) < 8:
                return
            sport, dport, window = struct.unpack(">HHI", body[:8])
            self._connect_local(key, sport, dport, window)
            return
        if st is None:
            if mtype not in (T_RST, T_CREDIT):        # a late CREDIT for a closed stream is harmless
                tmp = Stream(key, None, "gone")
                try:
                    self._smsg(T_RST, tmp)
                except Exception:
                    pass
            return
        if mtype == T_ACCEPT and st.state == "opening" and len(body) >= 4:
            st.credit += struct.unpack(">I", body[:4])[0]
            st.state = "open"
        elif mtype == T_DATA:
            st.out += body
            self._flush(st)
        elif mtype == T_CREDIT and len(body) >= 4:
            st.credit += struct.unpack(">I", body[:4])[0]
        elif mtype == T_FIN:
            st.peer_eof = True
            self._flush(st)
        elif mtype == T_RST:
            self.stats["tcp_rst_in"] += 1
            self._drop(st, abort=True)

    def _connect_local(self, key, sport, dport, window):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((self.peer, sport))
        except OSError:
            s.bind((self.peer, 0))
        s.setblocking(False)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        st = Stream(key, s, "connecting", window, dport)
        self._add(st)
        rc = s.connect_ex((self.tcp_target.get(dport, self.local), dport))
        if rc not in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY):
            self.stats["tcp_connect_fail"] += 1
            self._drop(st, abort=True, notify=True)
        self.stats["tcp_open_in"] += 1

    def _flush(self, st):
        if st.out and st.state == "open":
            try:
                n = st.sock.send(st.out)
            except (BlockingIOError, InterruptedError):
                n = 0
            except OSError:
                self._drop(st, abort=True, notify=True)
                return
            if n:
                del st.out[:n]
                st.unreported += n
                if st.unreported >= max(1, self.window // 8):
                    self._smsg(T_CREDIT, st, struct.pack(">I", st.unreported))
                    st.unreported = 0
        if not st.out and st.peer_eof and not st.shut and st.state == "open":
            try:
                st.sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            st.shut = True
        if st.shut and st.local_eof:
            self._drop(st)

    def _on_readable(self, s):
        for port, us in self.udp.items():
            if us is s:
                return self._udp_readable(port, s)
        for port, ls in self.listeners.items():
            if ls is s:
                return self._accept(port, ls)
        st = self.by_fd.get(s.fileno()) if s.fileno() >= 0 else None
        if st is None or st.key not in self.streams or st.state != "open" or st.credit <= 0:
            return
        chunk = self.eff_max() - HDR - 4
        try:
            data = s.recv(min(st.credit, chunk))
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            self._drop(st, abort=True, notify=True)
            return
        if not data:
            st.local_eof = True
            self._smsg(T_FIN, st)
            if st.shut:
                self._drop(st)
            return
        st.credit -= len(data)
        self._smsg(T_DATA, st, data)
        self.stats["tcp_bytes_out"] += len(data)

    def _on_writable(self, s):
        st = self.by_fd.get(s.fileno()) if s.fileno() >= 0 else None
        if st is None or st.key not in self.streams:
            return
        if st.state == "connecting":
            err = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if err:
                self.stats["tcp_connect_fail"] += 1
                self._drop(st, abort=True, notify=True)
                return
            st.state = "open"
            self._smsg(T_ACCEPT, st, struct.pack(">I", self.window))
            self._flush(st)
        else:
            self._flush(st)


# ================================================================== sessions
class HostSession:
    """USB host side: one claimed usbfs interface carrying a Relay."""

    def __init__(self, io, relay):
        self.io, self.relay = io, relay

    @property
    def peer_mac(self):
        return mac_str(self.relay.peer_mac) if self.relay.peer_mac else None

    def paired(self):
        return self.relay.paired()

    def link_up(self):
        return self.relay.link_up()

    def peer_kind(self):
        return self.relay.peer_kind()

    def utun_addresses(self):
        return self.relay.utun_addresses()

    def close(self):
        self.relay.stop()
        self.io.close()


FFS_BIND, FFS_UNBIND, FFS_ENABLE, FFS_DISABLE, FFS_SETUP, FFS_SUSPEND, FFS_RESUME = range(7)
FFS_EVENT_NAMES = ("BIND", "UNBIND", "ENABLE", "DISABLE", "SETUP", "SUSPEND", "RESUME")


def ffs_event_name(kind):
    return FFS_EVENT_NAMES[kind] if 0 <= kind < len(FFS_EVENT_NAMES) else "type%d" % kind


class DeviceSession:
    """USB device side (FunctionFS). The relay runs between ENABLE/RESUME and DISABLE/UNBIND/SUSPEND;
    the peer MAC is remembered across a re-enumeration."""

    def __init__(self, ep0_fd, open_eps, make_relay, closers=()):
        self.ep0, self.open_eps, self.make_relay = ep0_fd, open_eps, make_relay
        self.closers = list(closers)
        self.relay = None
        self.eps_closers = []
        self.enabled = False
        self._peer = None
        self._kind = None
        self.lock = threading.Lock()
        self.stop_ev = threading.Event()
        self.thread = threading.Thread(target=self._events, daemon=True, name="relay-ep0")

    def start(self):
        self.thread.start()
        return self

    @property
    def peer_mac(self):
        r = self.relay
        if r is not None and r.peer_mac:
            self._peer = mac_str(r.peer_mac)
        return self._peer

    def paired(self):
        r = self.relay
        return self.enabled and r is not None and r.paired()

    def link_up(self):
        r = self.relay
        return self.enabled and r is not None and r.link_up()

    def peer_kind(self):
        r = self.relay
        if r is not None:
            self._kind = r.peer_kind() or self._kind
        return self._kind

    def utun_addresses(self):
        r = self.relay
        return r.utun_addresses() if r is not None else (None, None)

    def _enable(self):
        with self.lock:
            if self.enabled and self.relay is not None and not self.relay.dead:
                return
            self._drop()
            usb_read, usb_write, self.eps_closers = self.open_eps()
            self.relay = self.make_relay(usb_read, usb_write).start()
            self.enabled = True

    def _drop(self):
        _ = self.peer_mac
        if self.relay is not None:
            self.relay.stop(0.2)
        for fn in self.eps_closers:
            try:
                fn()
            except Exception:
                ptlog.log_exc("relay ep close")
        self.eps_closers, self.relay = [], None

    def _disable(self):
        with self.lock:
            self.enabled = False
            self._drop()

    def handle_event(self, ev):
        kind = ev[8]
        w = getattr(self, "watch", None)
        if kind != FFS_SETUP or not getattr(self, "_setup_logged", False):
            if w is not None:
                w.event(ffs_event_name(kind))
            else:
                ptlog.log("usb device (relay): FunctionFS event %s" % ffs_event_name(kind))
            self._setup_logged = getattr(self, "_setup_logged", False) or kind == FFS_SETUP
        if kind in (FFS_ENABLE, FFS_RESUME):
            self._enable()
        elif kind in (FFS_DISABLE, FFS_UNBIND, FFS_SUSPEND):
            self._disable()
        elif kind == FFS_SETUP:                    # no control requests of our own: empty reply
            try:
                if ev[0] & 0x80:
                    os.write(self.ep0, b"")
                else:
                    os.read(self.ep0, 0)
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
                    ptlog.log("usb device (relay): ep0 event reader stopped: %s" % e)
                return
            if not data:
                ptlog.log("usb device (relay): ep0 closed")
                return
            for k in range(0, len(data) - 11, 12):
                try:
                    self.handle_event(data[k:k + 12])
                except Exception:
                    ptlog.log_exc("relay ffs event")

    def close(self):
        self.stop_ev.set()
        self._disable()
        for fn in reversed(self.closers):
            try:
                fn()
            except Exception:
                ptlog.log_exc("relay close")


# ================================================================== capabilities
def _test():
    return os.environ.get("PT_ALLOW_TEST") == "1"


def ffs_mkdir_probe():
    """True / False when a throw-away gadget with an ffs function can / cannot be created in configfs
    (also registers a lazily registered "functionfs" filesystem); None when it cannot be tried (no
    configfs usb_gadget dir or no permission). Everything created is removed again."""
    import net_usb
    root = net_usb.gadget_root()
    if not os.path.isdir(root):
        return None
    g = os.path.join(root, "pixeltether-ffsprobe")
    fn = os.path.join(g, "functions", "ffs.ptprobe")
    try:
        os.mkdir(g)                    # configfs creates functions/, configs/, strings/ by itself
    except FileExistsError:
        pass
    except OSError:
        return None
    try:
        os.makedirs(fn)
        os.rmdir(fn)
        return True
    except OSError:
        return False
    finally:
        net_usb._rmdir(g)


def functionfs_capable(probe=False):
    """F_FS in the kernel: /proc/filesystems, the module, CONFIG_USB_F_FS / USB_CONFIGFS_F_FS in
    /proc/config.gz (net_mulink._functionfs) or, with probe=True and nothing else known, a test mkdir."""
    import net_mulink
    if net_mulink._functionfs():
        return True
    if probe:
        return bool(ffs_mkdir_probe())
    return False


def caps(probe=False):
    """{"device": bool, "host": bool, "missing": [...]}: what the relay can do on this console.
    No TUN and no network gadget needed."""
    import net_common as nc
    import net_usb
    if nc.firmware_id() == "muos":                 # muOS owns its port (Device Link): never ours
        return {"device": False, "host": False, "missing": ["muos-native"]}
    import usbfs
    ffs = functionfs_capable(probe)
    udc = bool(net_usb.gadget_possible())          # a UDC hidden by the host / otg role still counts
    host = usbfs.present()
    lo = loopback_ok()
    missing = [m for m, ok in (("functionfs", ffs), ("udc", udc), ("usbfs", host), ("loopback", lo)) if not ok]
    return {"device": ffs and udc and lo, "host": host and lo, "missing": missing}


def usable(side, probe=False):
    c = caps(probe)
    return bool(c["device" if side == "device" else "host"])


# ================================================================== start the sides
def _make_relay(host, mac, utun="auto"):
    def make(usb_read, usb_write):
        return Relay(usb_read, usb_write, host, mac=mac, name="relay-%s" % ("host" if host else "device"),
                     utun=utun)
    return make


def _ffs_reader(fd, size=JUMBO_FRAME + 64):
    def read():
        try:
            data = os.read(fd, size)       # blocks until one transfer arrives; fails once disabled
        except OSError:
            return None
        return data or None
    return read


def _ffs_writer(fd):
    def write(data):
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
    return write


def _open_ffs_eps(mnt):
    def open_eps():
        ep_in = os.open(os.path.join(mnt, "ep1"), os.O_WRONLY)       # device -> host (bulk IN 0x81)
        ep_out = os.open(os.path.join(mnt, "ep2"), os.O_RDONLY)      # host -> device (bulk OUT 0x02)
        return _ffs_reader(ep_out), _ffs_writer(ep_in), [lambda: os.close(ep_out), lambda: os.close(ep_in)]
    return open_eps


def start_device(ctx, utun="auto"):
    """DEVICE side: our own gadget (the Device Link one: 1d6b:0110, ffs.mulink, same broker ops and
    journal entry) without any TAP. The relay starts on the first ENABLE event."""
    import broker
    import net_mulink
    import net_usb
    from net_common import PTError
    for mod in ("libcomposite", "usb_f_fs"):
        try:
            broker.mulink_modprobe(mod)
        except broker.BrokerError:
            pass
    net_usb.release_gadget()                                   # our ECM/NCM gadget would hold the UDC
    g = net_mulink.create_gadget()                             # creating ffs.mulink registers functionfs
    try:
        ms = os.path.join(g, "max_speed")                      # no SuperSpeed descriptors: stay high speed
        if os.path.exists(ms):
            net_usb._w(ms, "high-speed")
    except OSError:
        pass
    mnt = net_mulink.ffs_mount()
    os.makedirs(mnt, mode=0o700, exist_ok=True)
    ctx.journal.add("mulink_ffs", gadget=g, mnt=mnt)
    ep0 = None
    ptlog.log("usb device (relay, no TAP): gadget %s, mounting FunctionFS at %s" % (g, mnt))
    try:
        broker.mulink_mount_ffs(mnt)
        ep0 = net_mulink.write_ffs_descriptors(mnt)
        net_usb._bind(g)                     # right away: never waits for VBUS / power_in
    except (broker.BrokerError, OSError, PTError) as e:
        if ep0 is not None:
            os.close(ep0)
        raise PTError("msg.usb_unsupported", "relay FunctionFS/bind: %s" % (e.detail if isinstance(e, PTError) else e))
    mac = random_mac()
    sess = DeviceSession(ep0, _open_ffs_eps(mnt), _make_relay(False, mac, utun),
                         [lambda: net_mulink.release_device(g, mnt), lambda: os.close(ep0)])
    sess.watch = net_usb.DeviceWatch(g, "relay", status=ctx.status)
    return sess.start()


def _open_host(found=None, iface_class=None):
    """(io, found) of the claimed relay / Device Link interface on usbfs, or (None, None). Without
    `iface_class`: the relay interface (ff/4d/52) when the device has one, else the Device Link one."""
    import broker
    import usbfs
    from net_common import PTError
    if found is None:
        for cls in ((iface_class,) if iface_class else (RELAY_IFACE_CLASS, IFACE_CLASS)):
            found = usbfs.find_link(VID, PID, cls)
            if found:
                break
    if not found:
        return None, None
    try:
        path = broker.usb_devnode(found["bus"], found["dev"])
    except broker.BrokerError as e:
        raise PTError("msg.usb_busy", e.detail)
    try:
        io = usbfs.UsbfsDevice.open(path, found["ifno"], ep_in=found.get("ep_in") or EP_IN,
                                    ep_out=found.get("ep_out") or EP_OUT)
    except OSError as e:
        raise PTError("msg.usb_busy", "cannot open %s: %s" % (path, e))
    try:
        io.claim()
    except OSError as e:
        io.close()
        raise PTError("msg.usb_busy", "cannot claim the interface: %s" % e)
    ptlog.log("usb host: opened %s interface %d, endpoints in %02x / out %02x" % (
        path, found["ifno"], io.ep_in, io.ep_out))
    return io, found


def classify_frames(frames):
    """"relay" when a relay HELLO is among the frames, "mulink" for a Device Link beacon, else None."""
    import net_mulink
    kind = None
    for f in frames:
        if is_relay_hello(f):
            return "relay"
        if kind is None and net_mulink.parse_beacon(f) is not None:
            kind = "mulink"
    return kind


def probe_device(seconds=3.0, found=None, read=None, iface_class=IFACE_CLASS):
    """HOST side, before sending anything: listen to the device and tell what it speaks. A relay
    device sends HELLO, a TAP Device Link device (stock muOS / net_mulink) sends beacons, both every
    second while searching. Returns "relay" | "mulink" | None (nothing heard / no device)."""
    io = None
    if read is None:
        io, found = _open_host(found, iface_class)
        if io is None:
            return None
        read = io.read
    end = time.monotonic() + seconds
    seen = collections.Counter()
    try:
        while time.monotonic() < end:
            data = read()
            if data is None:
                break
            if not data:
                continue
            frame = decode_record(data, JUMBO_FRAME)
            if frame is None:
                seen["bad"] += 1
                continue
            kind = classify_frames([frame])
            if kind:
                ptlog.log("usb host: the device speaks %s (%s)" % (kind, "relay HELLO" if kind == "relay"
                                                                    else "Device Link beacon"))
                return kind
            seen["other"] += 1
    finally:
        if io is not None:
            io.close()
    ptlog.log("usb host: nothing identifying from the device in %.1f s (%s)" % (
        seconds, ", ".join("%s=%d" % kv for kv in sorted(seen.items())) or "silent"))
    return None


def start_host(ctx, found=None, utun="auto", iface_class=None):
    """HOST side: claim our interface of the device found on usbfs and run the relay on it (the relay
    interface of a dual-interface device when there is one, unless `iface_class` says otherwise)."""
    from net_common import PTError
    io, found = _open_host(found, iface_class)
    if io is None:
        return None
    if io.detached:
        ptlog.log("relay: detached kernel driver %s from interface %d" % (io.detached, found["ifno"]))
    try:
        relay = _make_relay(True, random_mac(), utun)(io.read, io.write).start()
    except OSError as e:
        io.close()
        raise PTError("msg.usb_unsupported", "relay: %s" % e)
    return HostSession(io, relay)


# ================================================================== setup (called by net_usb.setup)
MULINK_PEER_DETAIL = "relay: the other console only speaks the TAP Device Link"
RELAY_PEER_DETAIL = "mulink: the other console uses the PixelTether USB relay"   # raised by the net_mulink hook


def ffs_device_present():
    """True when a Device Link / relay device (1d6b:0110, ff/4d/4c, bulk 0x81/0x02) is attached to one of
    our host ports: lets the host side wait for it and for an ECM/NCM interface at the same time."""
    import usbfs
    return bool(usbfs.find_link(VID, PID, RELAY_IFACE_CLASS) or usbfs.find_link(VID, PID, IFACE_CLASS))


def link_dict(side, sess, guard=None):
    """The programs always see the loopback tunnel ("usb_via": "relay"), also over utun; "usb_stack"
    tells which far side runs: "relay" (a PixelTether relay) or "utun" (a TAP Device Link peer)."""
    kind = sess.peer_kind() if hasattr(sess, "peer_kind") else None
    link = {"transport": "usb", "role": "host" if side == "host" else "guest", "iface": None,
            "local_ip": LOCAL_ADDR, "peer_ip": PEER_ADDR, "peer_name": None, "usb_via": "relay",
            "usb_stack": "utun" if kind == "utun" else "relay",
            "alive": sess.link_up, "close": sess.close, "guard": guard}
    if kind == "utun":
        # The far side is a TAP Device Link (stock muOS, or PixelTether on a TUN console): linkd waits for
        # PixelTether there and otherwise treats it as stock muOS. Its beacons keep paired() true; the
        # Device Link session is derived from the WIRE addresses (what the muOS side's cores see).
        def _stats():
            try:
                lo, pe = sess.utun_addresses()
            except Exception:
                lo, pe = None, None
            return {"utun": True, "peer_mac": getattr(sess, "peer_mac", None), "wire": [lo, pe]}
        link["muos_peer"] = {"beacons": sess.paired, "stats": _stats, "n_ifaces": None,
                             "wire": sess.utun_addresses}
    return link


def setup(ctx, side, hotplug=False, tick=None, utun="auto", iface_class=None):
    """Wait for / open the cable, run the relay until the peer's HELLO arrives (or, over utun, its
    Device Link beacon) and return the link. side: "device" (RECEIVES) or "host" (TRANSMITS / OTG
    adapter). utun: "auto" | "now" (host: the device was heard beaconing) | "off"."""
    import net_usb
    from net_common import PTError
    if not loopback_ok():
        raise PTError("msg.usb_unsupported", "relay: loopback addresses %s/%s unavailable" % (LOCAL_ADDR, PEER_ADDR))
    limit = net_usb.wait_limit(hotplug)
    end = None if limit is None else time.monotonic() + limit
    poll = float(os.environ.get("PT_USB_POLL", 1.0)) if _test() else 1.0
    sess = None
    ctx.status(state="waiting_usb", message="msg.waiting_usb")
    try:
        if side == "device":
            sess = start_device(ctx, utun) if utun != "auto" else start_device(ctx)
        while True:
            ctx.check()
            if tick:
                tick()
            if getattr(sess, "watch", None) is not None:
                sess.watch.tick()
            if side == "host":
                if sess is not None and not sess.link_up():
                    sess.close()                                # unplugged / re-enumerated: look again
                    sess = None
                if sess is None:
                    kw = {}
                    if utun != "auto":
                        kw["utun"] = utun
                    if iface_class:
                        kw["iface_class"] = iface_class
                    sess = start_host(ctx, **kw)
            if sess is not None and sess.paired():
                if sess.peer_kind() != "utun" or _utun_ready(sess):
                    break
            if sess is not None and sess.peer_kind() == "mulink":
                ptlog.log("usb %s (relay): the peer is a stock muOS Device Link (TAP only); this console has no "
                          "TUN, so it cannot speak it" % side)
                raise PTError("msg.usb_peer_tap_only", MULINK_PEER_DETAIL)     # stock muOS / no relay there
            if end is not None and time.monotonic() >= end:
                raise PTError("msg.peer_not_found", "no PixelTether relay peer on USB")
            ctx.sleep(min(poll, 0.2) if sess is not None else poll)
    except BaseException:
        if sess is not None:
            sess.close()
        raise
    ctx.status(state="connecting", message="msg.connecting")
    if sess.peer_kind() == "utun":
        lo, pe = sess.utun_addresses()
        ctx.log("utun: %s side, TAP Device Link peer %s, wire %s <-> %s, programs %s <-> %s"
                % (side, sess.peer_mac, lo, pe, LOCAL_ADDR, PEER_ADDR))
    else:
        ctx.log("relay: %s side, peer %s, %s <-> %s" % (side, sess.peer_mac, LOCAL_ADDR, PEER_ADDR))
    return link_dict(side, sess, net_usb.both_powered)


def _utun_ready(sess):
    try:
        return sess.utun_addresses()[0] is not None
    except Exception:
        return True
