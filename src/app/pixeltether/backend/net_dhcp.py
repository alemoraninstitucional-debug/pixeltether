"""One-lease DHCP server for a console's own Wi-Fi room, so a PHONE can join it like a console does.

A console that hosts a room (AP "PixelTether-<name>", fixed address contract.HOST) has no DHCP: the guest console
sets the fixed guest address contract.GUEST itself. Android cannot set a static address on a network an app asks
for (WifiNetworkSpecifier), so without DHCP a phone gets no IPv4 address in the room. This server answers DHCP on
the room interface only, and only with that same guest address: for the host nothing changes (the guest is at
contract.GUEST whether it is a console or a phone), the pairing and every core work as for two consoles.

Deliberately minimal (RFC 2131 subset): DISCOVER -> OFFER, REQUEST for the guest address -> ACK, any other REQUEST ->
NAK, everything else ignored. Mask /24, server id and router = the host (Android 10 reads the room's address from
the router when it has no DHCP server field), lease 1 h, no DNS. Packets are parsed defensively (fixed header
size, bounded options walk); nothing in them is executed or logged verbatim. Runs only while the room is open:
started and stopped by linkd around the hosted session.
"""
import socket
import struct
import threading

import ptlog

SERVER_PORT = 67
CLIENT_PORT = 68
MAGIC = b"\x63\x82\x53\x63"
LEASE_S = 3600
DISCOVER, OFFER, REQUEST, DECLINE, ACK, NAK, RELEASE, INFORM = 1, 2, 3, 4, 5, 6, 7, 8
HDR = 236                        # fixed BOOTP header before the magic cookie


def parse(data):
    """dict of the fields we use, or None when it is not a client BOOTREQUEST we can answer."""
    if len(data) < HDR + 4 or data[0] != 1 or data[1] != 1 or data[2] != 6 or data[HDR:HDR + 4] != MAGIC:
        return None
    opts = {}
    i, n = HDR + 4, len(data)
    while i < n:
        code = data[i]
        if code == 255:
            break
        if code == 0:
            i += 1
            continue
        if i + 1 >= n:
            return None
        ln = data[i + 1]
        if i + 2 + ln > n:
            return None
        opts.setdefault(code, bytes(data[i + 2:i + 2 + ln]))
        i += 2 + ln
    mt = opts.get(53)
    if not mt or len(mt) != 1:
        return None
    req = opts.get(50)
    sid = opts.get(54)
    return {"xid": bytes(data[4:8]), "flags": bytes(data[10:12]), "ciaddr": bytes(data[12:16]),
            "giaddr": bytes(data[24:28]), "chaddr": bytes(data[28:44]), "type": mt[0],
            "requested": socket.inet_ntoa(req) if req and len(req) == 4 else None,
            "server_id": socket.inet_ntoa(sid) if sid and len(sid) == 4 else None}


def build(msg, mtype, yiaddr, server_ip):
    """BOOTREPLY for a parsed request."""
    yi = socket.inet_aton(yiaddr) if yiaddr else b"\0\0\0\0"
    sip = socket.inet_aton(server_ip)
    head = struct.pack("!BBBB4s2s2s4s4s4s4s16s", 2, 1, 6, 0, msg["xid"], b"\0\0", msg["flags"],
                       msg["ciaddr"] if mtype != NAK else b"\0\0\0\0", yi, b"\0\0\0\0", msg["giaddr"], msg["chaddr"])
    head += b"\0" * (HDR - len(head))                      # sname + file
    opts = bytes([53, 1, mtype, 54, 4]) + sip
    if mtype != NAK:
        opts += bytes([51, 4]) + struct.pack("!I", LEASE_S)
        opts += bytes([1, 4]) + socket.inet_aton("255.255.255.0")
        opts += bytes([3, 4]) + sip
    return head + MAGIC + opts + b"\xff"


def answer(msg, server_ip, lease_ip):
    """(reply type, address) for a request, or None to stay silent."""
    if msg is None:
        return None
    t = msg["type"]
    if t == DISCOVER:
        return OFFER, lease_ip
    if t == REQUEST:
        if msg["server_id"] and msg["server_id"] != server_ip:
            return None                                    # the client chose another server: not ours
        want = msg["requested"] or (socket.inet_ntoa(msg["ciaddr"]) if msg["ciaddr"] != b"\0\0\0\0" else None)
        return (ACK, lease_ip) if want == lease_ip else (NAK, None)
    return None


class LeaseServer:
    """Answers DHCP on one interface in a thread until stop()."""

    def __init__(self, iface, server_ip, lease_ip, log=None):
        self.iface, self.server_ip, self.lease_ip = iface, server_ip, lease_ip
        self.log = log or (lambda s: None)
        self.sock = None
        self.thread = None
        self.quit = threading.Event()
        self.leased = False

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.SOL_SOCKET, 25, self.iface.encode() + b"\0")     # SO_BINDTODEVICE: the room only
            s.bind(("0.0.0.0", SERVER_PORT))
            s.settimeout(0.5)
        except OSError as e:
            s.close()
            self.log("room dhcp: not started on %s (%s): phones cannot join this room" % (self.iface, e))
            return False
        self.sock = s
        self.thread = threading.Thread(target=self._run, name="room-dhcp", daemon=True)
        self.thread.start()
        self.log("room dhcp: answering on %s with %s for a phone" % (self.iface, self.lease_ip))
        return True

    def _run(self):
        while not self.quit.is_set():
            try:
                data, _src = self.sock.recvfrom(1500)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                msg = parse(data)
                res = answer(msg, self.server_ip, self.lease_ip)
                if res is None:
                    continue
                mtype, addr = res
                self.sock.sendto(build(msg, mtype, addr, self.server_ip), ("255.255.255.255", CLIENT_PORT))
                if mtype == ACK and not self.leased:
                    self.leased = True
                    self.log("room dhcp: %s leased to a phone" % self.lease_ip)
            except Exception:
                ptlog.log_exc("room dhcp")

    def stop(self):
        self.quit.set()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        if self.thread is not None:
            self.thread.join(2)
        self.sock = self.thread = None
