"""utun: a userspace TCP/IP endpoint on the muOS Device Link wire, for consoles WITHOUT /dev/net/tun.

Pure Python, stdlib only (3.7+). It is the far end of a kernel TAP: the other console (stock muOS
Device Link, or PixelTether's net_mulink on a console with TUN) keeps its usblink0 TAP and its kernel
TCP/IP stack; this console speaks Ethernet / ARP / IPv4 / ICMP / UDP / TCP itself on the USB records.

Wire  the Device Link format of net_mulink: one bulk transfer = 2-byte big-endian length + one
      Ethernet frame (<= 1518 bytes), beacons (EtherType 0x88B5, "MUOSLINK" + 1) from our MAC.
Addr  169.254.N.x/24 from both MACs (contract.usb_link_addresses), exactly like the TAP side; the
      peer address is also learned from its ARP packets when it differs.
Apps  the programs see the relay's loopback tunnel, unchanged: local_ip 127.77.0.1, peer_ip
      127.77.0.2 (status.json "usb_via": "relay"). The stack is plugged into net_usbrelay.Relay in
      place of the relay-to-relay messages: Relay hands it UDP datagrams and stream events (OPEN /
      ACCEPT / DATA / CREDIT / FIN / RST) and the stack answers with the same events, so every
      socket, port mirror and flow control rule of the relay is reused as it is.

  relay T_UDP(s, d, data)          -> UDP local_ip:s -> peer_ip:d
  UDP peer_ip:s -> local_ip:d      -> Relay._udp_deliver(s, d): from 127.77.0.2:s to 127.77.0.1:d
  relay T_OPEN (a program connected to 127.77.0.2:p)   -> TCP active open local_ip:s -> peer_ip:p
  TCP SYN peer_ip:s -> local_ip:p  -> Relay T_OPEN: the relay connects 127.77.0.2:s -> 127.77.0.1:p,
                                      SYN-ACK on its ACCEPT, RST on its RST

Protocols: Ethernet II; ARP (reply, request, cache, queue while resolving); IPv4 (header checksum,
fragments rejected on receive, fragmented on send above the 1500 MTU, no options sent); ICMP echo
reply; UDP (checksum); TCP: active and passive open, MSS option (no window scale / SACK / timestamps
offered, so the peer uses none), in-order data with cumulative ACK, out-of-order segments held
(up to the window, 64 segments) and answered with a duplicate ACK, retransmission with RTO (RFC 6298 estimator, Karn, exponential backoff),
fast retransmit after three duplicate ACKs, Reno-style congestion window, receive window from the
relay credit, zero-window probes, FIN / RST, a short TIME_WAIT.

Single threaded: every method runs on the relay loop thread (frames come through Relay.inq).
"""
import collections
import os
import struct
import sys
import time

import contract
import ptlog

ETH_IP, ETH_ARP = 0x0800, 0x0806
DL_ETHERTYPE = 0x88B5
P_ICMP, P_TCP, P_UDP = 1, 6, 17
MTU = 1500
MSS = MTU - 40
FIN, SYN, RST, PSH, ACK = 0x01, 0x02, 0x04, 0x08, 0x10
BCAST = b"\xff" * 6

SNDBUF = 64 * 1024              # bytes the relay may hand us per stream before we CREDIT them back
MAX_WINDOW = 65535              # no window scaling
RTO_INIT, RTO_MIN, RTO_MAX = 1.0, 0.2, 30.0
SYN_RETRIES, DATA_RETRIES = 6, 10
TIME_WAIT = 3.0
ARP_RETRY, ARP_TTL, ARP_QUEUE = 1.0, 300.0, 128
STATS_PERIOD = 10.0
LINK_PREFIX = 24
OOO_MAX = 64                    # out-of-order segments held per connection


# ================================================================== helpers
def ones(data):
    """16-bit one's complement sum of `data`, folded, as a big-endian value."""
    if len(data) & 1:
        data = bytes(data) + b"\0"
    s = sum(memoryview(bytes(data)).cast("H"))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    if sys.byteorder == "little":
        s = ((s & 0xFF) << 8) | (s >> 8)
    return s


def checksum(data):
    return (~ones(data)) & 0xFFFF


def sadd(a, n):
    return (a + n) & 0xFFFFFFFF


def sdiff(a, b):
    """a - b in sequence space (signed)."""
    d = (a - b) & 0xFFFFFFFF
    return d - 0x100000000 if d & 0x80000000 else d


def ip_bytes(ip):
    return bytes(int(x) for x in ip.split("."))


def ip_str(raw):
    return ".".join(str(b) for b in raw)


def mac_str(raw):
    return ":".join("%02x" % b for b in raw)


def pseudo(src, dst, proto, length):
    return src + dst + struct.pack(">BBH", 0, proto, length)


def build_ipv4(src, dst, proto, payload, ident, ttl=64, flags_frag=0):
    hdr = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), ident, flags_frag, ttl, proto, 0, src, dst)
    return hdr[:10] + struct.pack(">H", checksum(hdr)) + hdr[12:] + payload


def parse_ipv4(pkt):
    """dict of an IPv4 packet, or a string with the reason it is dropped."""
    if len(pkt) < 20:
        return "short"
    vihl = pkt[0]
    ihl = (vihl & 0x0F) * 4
    if vihl >> 4 != 4 or ihl < 20 or len(pkt) < ihl:
        return "header"
    total = struct.unpack(">H", pkt[2:4])[0]
    if total < ihl or total > len(pkt):
        return "length"
    if ones(pkt[:ihl]) != 0xFFFF:
        return "ip_checksum"
    ff = struct.unpack(">H", pkt[6:8])[0]
    if ff & 0x2000 or ff & 0x1FFF:
        return "fragment"
    return {"proto": pkt[9], "src": bytes(pkt[12:16]), "dst": bytes(pkt[16:20]), "ttl": pkt[8],
            "payload": bytes(pkt[ihl:total])}


def build_tcp(src, dst, sport, dport, seq, ack, flags, window, data=b"", mss=None):
    opts = struct.pack(">BBH", 2, 4, mss) if mss else b""
    off = (20 + len(opts)) // 4
    hdr = struct.pack(">HHIIBBHHH", sport, dport, seq, ack, off << 4, flags, window, 0, 0) + opts
    seg = hdr + data
    c = checksum(pseudo(src, dst, P_TCP, len(seg)) + seg)
    return seg[:16] + struct.pack(">H", c) + seg[18:]


def parse_tcp(src, dst, seg):
    if len(seg) < 20:
        return None
    if ones(pseudo(src, dst, P_TCP, len(seg)) + seg) != 0xFFFF:
        return "checksum"
    sport, dport, seq, ack, off, flags, window = struct.unpack(">HHIIBBH", seg[:16])
    hl = (off >> 4) * 4
    if hl < 20 or hl > len(seg):
        return None
    mss = None
    opts = seg[20:hl]
    i = 0
    while i < len(opts):
        k = opts[i]
        if k == 0:
            break
        if k == 1:
            i += 1
            continue
        if i + 1 >= len(opts) or opts[i + 1] < 2:
            break
        ln = opts[i + 1]
        if k == 2 and ln == 4 and i + 4 <= len(opts):
            mss = struct.unpack(">H", opts[i + 2:i + 4])[0]
        i += ln
    return {"sport": sport, "dport": dport, "seq": seq, "ack": ack, "flags": flags, "window": window,
            "mss": mss, "data": bytes(seg[hl:])}


def build_udp(src, dst, sport, dport, data):
    seg = struct.pack(">HHHH", sport, dport, 8 + len(data), 0) + data
    c = checksum(pseudo(src, dst, P_UDP, len(seg)) + seg) or 0xFFFF
    return seg[:6] + struct.pack(">H", c) + seg[8:]


def arp_packet(op, smac, sip, tmac, tip):
    return struct.pack(">HHBBH6s4s6s4s", 1, ETH_IP, 6, 4, op, smac, sip, tmac, tip)


# ================================================================== TCP control block
class Tcb:
    __slots__ = ("key", "lport", "rport", "state", "iss", "irs", "snd_una", "snd_nxt", "snd_max", "snd_wnd",
                 "data_base", "buf", "fin_out", "fin_sent", "fin_seq", "fin_acked", "fin_in", "rcv_nxt",
                 "relay_credit", "adv_wnd", "mss", "cwnd", "ssthresh", "dupacks", "rto", "srtt", "rttvar",
                 "rtt_seq", "rtt_t", "rto_at", "retries", "persist_at", "tw_at", "dead", "opened",
                 "bytes_in", "bytes_out", "retx", "passive", "ooo")

    def __init__(self, key, lport, rport, iss, passive):
        self.key, self.lport, self.rport, self.iss, self.passive = key, lport, rport, iss, passive
        self.state = "CLOSED"
        self.irs = self.rcv_nxt = 0
        self.snd_una = self.snd_nxt = self.snd_max = iss
        self.snd_wnd = 0
        self.data_base = sadd(iss, 1)
        self.buf = bytearray()
        self.fin_out = self.fin_sent = self.fin_acked = self.fin_in = False
        self.fin_seq = None
        self.relay_credit = 0
        self.adv_wnd = 0
        self.mss = 536
        self.cwnd = 10 * MSS
        self.ssthresh = 1 << 30
        self.dupacks = 0
        self.rto, self.srtt, self.rttvar = RTO_INIT, None, None
        self.rtt_seq = self.rtt_t = None
        self.rto_at = self.persist_at = self.tw_at = None
        self.retries = 0
        self.dead = False
        self.opened = time.monotonic()
        self.bytes_in = self.bytes_out = self.retx = 0
        self.ooo = {}                                  # seq -> (data, fin) held beyond a hole

    def name(self):
        return "%s:%d" % ("in" if self.passive else "out", self.lport) + "->%d" % self.rport


# ================================================================== the stack
class Stack:
    """The userspace endpoint. `relay` is the net_usbrelay.Relay it is plugged into (it provides
    usb_write, mac, peer_seen / peer_mac, _udp_deliver and _on_stream_msg)."""

    def __init__(self, relay, clock=None):
        import net_mulink
        import net_usbrelay
        self.ml, self.ur = net_mulink, net_usbrelay
        self.relay = relay
        self.clock = clock or relay.clock
        self.mac = bytes(relay.mac)
        self.mac_s = mac_str(self.mac)
        self.peer_mac = None
        self.local_ip = self.peer_ip = None          # bytes
        self.arp = {}                                # ip bytes -> (mac bytes, time)
        self.arp_wait = collections.deque()          # (dst ip, ethertype, payload) while resolving
        self.arp_next = 0.0
        self.tcbs = {}                               # (lport, rport) -> Tcb
        self.by_key = {}                             # relay stream key -> Tcb
        self.next_sid = 1
        self.ident = struct.unpack(">H", os.urandom(2))[0]
        self.stats = collections.Counter()
        self.next_stats = self.clock() + STATS_PERIOD
        self.log = ptlog.log
        self.debug = os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_UTUN_DEBUG") == "1"

    # ---------------------------------------------------------------- addresses
    def _addresses(self, peer):
        got = contract.usb_link_addresses(self.mac_s, mac_str(peer))
        if not got:
            return
        old = (self.local_ip, self.peer_ip)
        self.local_ip, self.peer_ip = ip_bytes(got[0]), ip_bytes(got[1])
        if old != (self.local_ip, self.peer_ip):
            self.log("utun: peer %s, addresses %s (us) <-> %s (peer)" % (mac_str(peer), got[0], got[1]))

    def addresses(self):
        """(local_ip, peer_ip) as strings, or (None, None) before the peer's beacon."""
        if not self.local_ip:
            return None, None
        return ip_str(self.local_ip), ip_str(self.peer_ip)

    def _is_ours(self, dst):
        if not self.local_ip:
            return False
        if dst == self.local_ip or dst == b"\xff\xff\xff\xff":
            return True
        net = self.local_ip[:3]
        return dst == net + b"\xff" or dst == b"\xa9\xfe\xff\xff"     # subnet / 169.254.255.255 broadcast

    # ---------------------------------------------------------------- frames out
    def _eth(self, dst_mac, ethertype, payload):
        frame = dst_mac + self.mac + struct.pack(">H", ethertype) + payload
        if len(frame) < 60:
            frame = frame.ljust(60, b"\0")
        self.relay.usb_write(self.ml.encode_record(frame))
        self.stats["tx_frames"] += 1

    def beacon(self):
        self.relay.usb_write(self.ml.encode_record(self.ml.make_beacon(self.mac_s)))
        self.stats["tx_beacons"] += 1

    def _resolved(self, ip):
        e = self.arp.get(ip)
        if e and self.clock() - e[1] < ARP_TTL:
            return e[0]
        return None

    def _arp_request(self, ip):
        self._eth(BCAST, ETH_ARP, arp_packet(1, self.mac, self.local_ip, b"\0" * 6, ip))
        self.stats["arp_requests"] += 1
        self.arp_next = self.clock() + ARP_RETRY

    def _ip_out(self, proto, payload, dst=None):
        dst = dst or self.peer_ip
        if not dst or not self.local_ip:
            self.stats["tx_no_address"] += 1
            return
        mac = self._resolved(dst)
        if mac is None:
            if len(self.arp_wait) >= ARP_QUEUE:
                self.arp_wait.popleft()
                self.stats["arp_queue_drop"] += 1
            self.arp_wait.append((dst, proto, payload))
            if self.clock() >= self.arp_next:
                self._arp_request(dst)
            return
        self._send_ip(mac, dst, proto, payload)

    def _send_ip(self, mac, dst, proto, payload):
        self.ident = (self.ident + 1) & 0xFFFF
        if 20 + len(payload) <= MTU:
            self._eth(mac, ETH_IP, build_ipv4(self.local_ip, dst, proto, payload, self.ident,
                                              flags_frag=0x4000 if proto == P_TCP else 0))
            return
        step = (MTU - 20) & ~7                     # fragments: the receiving kernel reassembles
        for off in range(0, len(payload), step):
            part = payload[off:off + step]
            more = 0x2000 if off + step < len(payload) else 0
            self._eth(mac, ETH_IP, build_ipv4(self.local_ip, dst, proto, part, self.ident,
                                              flags_frag=more | (off // 8)))
        self.stats["tx_fragmented"] += 1

    # ---------------------------------------------------------------- frames in
    def on_frame(self, frame):
        self.stats["rx_frames"] += 1
        if len(frame) < 14:
            self.stats["rx_short"] += 1
            return
        etype = struct.unpack(">H", frame[12:14])[0]
        if etype == DL_ETHERTYPE:
            return self._on_beacon(frame)
        dst = frame[0:6]
        if dst != self.mac and dst != BCAST:
            self.stats["rx_not_ours"] += 1
            return
        if etype == ETH_ARP:
            return self._on_arp(frame[6:12], frame[14:])
        if etype == ETH_IP:
            return self._on_ip(frame[6:12], frame[14:])
        if etype == self.ur.ETHERTYPE:
            self.stats["rx_relay_frame"] += 1
            return
        self.stats["rx_other_%04x" % etype] += 1

    def _on_beacon(self, frame):
        peer = self.ml.parse_beacon(frame, self.mac_s)
        if peer is None:
            return
        raw = bytes(frame[6:12])
        r = self.relay
        with r.lock:
            fresh = (r.peer_seen is None or self.clock() - r.peer_seen > r.timeout or raw != self.peer_mac)
            r.peer_seen = self.clock()
            r.peer_mac = raw
        self.stats["rx_beacons"] += 1
        if raw != self.peer_mac:
            if self.peer_mac is not None:
                self.log("utun: the peer changed (%s -> %s): resetting connections" % (mac_str(self.peer_mac), peer))
                self.reset()
            self.peer_mac = raw
            self.arp.clear()
            self._addresses(raw)
        if fresh:
            self.beacon()                              # answer a new peer at once

    def _on_arp(self, src_mac, pkt):
        if len(pkt) < 28:
            return
        htype, ptype, hlen, plen, op, smac, sip, tmac, tip = struct.unpack(">HHBBH6s4s6s4s", pkt[:28])
        if htype != 1 or ptype != ETH_IP or hlen != 6 or plen != 4 or not self.local_ip:
            return
        self.stats["rx_arp"] += 1
        if sip != b"\0\0\0\0" and sip[:2] == b"\xa9\xfe" and smac == self.peer_mac and sip != self.peer_ip \
                and sip != self.local_ip:
            self.log("utun: the peer uses %s (expected %s): following it" % (ip_str(sip), ip_str(self.peer_ip or b"\0" * 4)))
            self.peer_ip = sip
        if op == 1 and smac == self.peer_mac and sip[:2] == b"\xa9\xfe" and tip[:2] == b"\xa9\xfe" \
                and tip not in (self.local_ip, sip) and not self.tcbs:
            self.log("utun: the peer looks for us at %s (derived %s): answering there"
                     % (ip_str(tip), ip_str(self.local_ip)))
            self.local_ip = tip
        known = sip in self.arp
        if sip != b"\0\0\0\0" and (known or tip == self.local_ip):
            had = self._resolved(sip)
            self.arp[sip] = (smac, self.clock())
            if had != smac:
                self.log("utun: ARP resolved %s -> %s" % (ip_str(sip), mac_str(smac)))
            self._flush_arp_wait()
        if op == 1 and tip == self.local_ip:
            self._eth(smac, ETH_ARP, arp_packet(2, self.mac, self.local_ip, smac, sip))
            self.stats["arp_replies"] += 1

    def _flush_arp_wait(self):
        keep = collections.deque()
        while self.arp_wait:
            dst, proto, payload = self.arp_wait.popleft()
            mac = self._resolved(dst)
            if mac is None:
                keep.append((dst, proto, payload))
            else:
                self._send_ip(mac, dst, proto, payload)
        self.arp_wait = keep

    def _on_ip(self, src_mac, pkt):
        ip = parse_ipv4(pkt)
        if isinstance(ip, str):
            self.stats["rx_ip_" + ip] += 1
            return
        if not self._is_ours(ip["dst"]):
            self.stats["rx_ip_not_ours"] += 1
            return
        if ip["src"] == self.peer_ip and src_mac == self.peer_mac:
            fresh = self._resolved(ip["src"]) is None
            self.arp[ip["src"]] = (src_mac, self.clock())          # traffic from the peer keeps the entry
            if fresh:
                self.log("utun: ARP resolved %s -> %s (from traffic)" % (ip_str(ip["src"]), mac_str(src_mac)))
                self._flush_arp_wait()
        proto = ip["proto"]
        if proto == P_ICMP:
            self._on_icmp(ip)
        elif proto == P_UDP:
            self._on_udp(ip)
        elif proto == P_TCP:
            if ip["dst"] != self.local_ip:
                return
            self._on_tcp(ip)
        else:
            self.stats["rx_ip_proto_%d" % proto] += 1

    def _on_icmp(self, ip):
        p = ip["payload"]
        if len(p) < 8 or ones(p) != 0xFFFF:
            self.stats["rx_icmp_bad"] += 1
            return
        if p[0] == 8 and ip["dst"] == self.local_ip:           # echo request -> echo reply
            rep = b"\x00\x00\x00\x00" + p[4:]
            rep = rep[:2] + struct.pack(">H", checksum(rep)) + rep[4:]
            self._ip_out(P_ICMP, rep, ip["src"])
            self.stats["icmp_echo"] += 1

    def _on_udp(self, ip):
        p = ip["payload"]
        if len(p) < 8:
            return
        sport, dport, ln, c = struct.unpack(">HHHH", p[:8])
        if ln < 8 or ln > len(p):
            self.stats["rx_udp_bad"] += 1
            return
        p = p[:ln]
        if c and ones(pseudo(ip["src"], ip["dst"], P_UDP, ln) + p) != 0xFFFF:
            self.stats["rx_udp_checksum"] += 1
            return
        self.stats["udp_in"] += 1
        self.relay._udp_deliver(sport, dport, p[8:])

    # ---------------------------------------------------------------- relay events in
    def from_relay(self, mtype, body):
        """What the relay would have sent to the far relay."""
        ur = self.ur
        if mtype == ur.T_UDP:
            if len(body) >= 4:
                sport, dport = struct.unpack(">HH", body[:4])
                if self.local_ip:
                    self._ip_out(P_UDP, build_udp(self.local_ip, self.peer_ip, sport, dport, body[4:]))
                    self.stats["udp_out"] += 1
                else:
                    self.stats["udp_out_no_peer"] += 1
            return
        if mtype in (ur.T_HELLO, ur.T_PORTS) or len(body) < 4:
            return
        sid = struct.unpack(">I", body[:4])[0]
        key = ("m", sid & ~ur.OPENER) if sid & ur.OPENER else ("p", sid)
        rest = body[4:]
        if mtype == ur.T_OPEN:
            if len(rest) >= 8:
                sport, dport, window = struct.unpack(">HHI", rest[:8])
                self._active_open(key, sport, dport, window)
            return
        t = self.by_key.get(key)
        if t is None or t.dead:
            return
        if mtype == ur.T_ACCEPT:
            if t.state == "OPENING" and len(rest) >= 4:
                t.relay_credit += struct.unpack(">I", rest[:4])[0]
                t.state = "SYN_RCVD"
                self._send_synack(t)
        elif mtype == ur.T_DATA:
            t.buf += rest
            self._output(t)
        elif mtype == ur.T_CREDIT:
            if len(rest) >= 4:
                before = self._rcv_window(t)
                t.relay_credit += struct.unpack(">I", rest[:4])[0]
                if t.state == "ESTAB" and before < min(t.mss, MAX_WINDOW // 4) <= self._rcv_window(t):
                    self._ack(t)                       # window update after a (nearly) closed window
        elif mtype == ur.T_FIN:
            t.fin_out = True
            self._output(t)
        elif mtype == ur.T_RST:
            self._seg(t, RST | ACK, t.snd_max)         # (while OPENING: the refusal of the peer's SYN)
            self._kill(t, "refused by the program" if t.state == "OPENING" else "reset by the program",
                       notify=False)

    def _relay_msg(self, t, mtype, body=b""):
        self.relay._on_stream_msg(mtype, t.key, body)

    # ---------------------------------------------------------------- TCP: open / close
    def _new_tcb(self, key, lport, rport, passive):
        old = self.tcbs.get((lport, rport))
        if old is not None:
            if old.state != "TIME_WAIT":
                self._seg(old, RST | ACK, old.snd_nxt)
                self._kill(old, "replaced by a new connection", notify=True)
            else:
                self._remove(old)
        t = Tcb(key, lport, rport, struct.unpack(">I", os.urandom(4))[0], passive)
        self.tcbs[(lport, rport)] = t
        self.by_key[key] = t
        return t

    def _active_open(self, key, sport, dport, window):
        if not self.local_ip or not self.peer_mac:
            self.relay._on_stream_msg(self.ur.T_RST, key, b"")
            self.stats["tcp_open_no_peer"] += 1
            return
        t = self._new_tcb(key, sport, dport, False)
        t.relay_credit = window
        t.state = "SYN_SENT"
        self._send_syn(t)
        self.log("utun: TCP connect %s:%d -> %s:%d" % (ip_str(self.local_ip), sport, ip_str(self.peer_ip), dport))
        self.stats["tcp_active"] += 1

    def _send_syn(self, t):
        self._seg(t, SYN, t.iss, mss=MSS)
        t.snd_nxt = t.snd_max = sadd(t.iss, 1)
        if t.rtt_seq is None and t.retries == 0:
            t.rtt_seq, t.rtt_t = t.snd_nxt, self.clock()
        t.rto_at = self.clock() + t.rto

    def _send_synack(self, t):
        self._seg(t, SYN | ACK, t.iss, mss=MSS)
        t.snd_nxt = t.snd_max = sadd(t.iss, 1)
        if t.rtt_seq is None and t.retries == 0:
            t.rtt_seq, t.rtt_t = t.snd_nxt, self.clock()
        t.rto_at = self.clock() + t.rto

    def _passive_open(self, ip, s):
        lport, rport = s["dport"], s["sport"]
        key = ("p", self.next_sid)
        self.next_sid = (self.next_sid % 0x7FFFFFFF) + 1
        t = self._new_tcb(key, lport, rport, True)
        t.irs = s["seq"]
        t.rcv_nxt = sadd(s["seq"], 1)
        t.mss = min(MSS, s["mss"] or 536)
        t.snd_wnd = s["window"]
        t.state = "OPENING"                            # until the relay's program accepted
        self.log("utun: TCP accept %s:%d -> %s:%d" % (ip_str(ip["src"]), rport, ip_str(self.local_ip), lport))
        self.stats["tcp_passive"] += 1
        self._relay_msg(t, self.ur.T_OPEN, struct.pack(">HHI", rport, lport, SNDBUF))

    def _kill(self, t, why, notify):
        if t.dead:
            return
        t.dead = True
        self._remove(t)
        self.log("utun: TCP %s closed: %s (in %d B, out %d B, %d retransmits)" % (t.name(), why, t.bytes_in,
                                                                                    t.bytes_out, t.retx))
        if notify:
            self._relay_msg(t, self.ur.T_RST)

    def _remove(self, t):
        if self.tcbs.get((t.lport, t.rport)) is t:
            del self.tcbs[(t.lport, t.rport)]
        if self.by_key.get(t.key) is t:
            del self.by_key[t.key]

    def reset(self):
        for t in list(self.tcbs.values()):
            if t.state != "TIME_WAIT":
                self._seg(t, RST | ACK, t.snd_max)
            self._kill(t, "link reset", notify=t.state != "TIME_WAIT")
        self.arp_wait.clear()

    # ---------------------------------------------------------------- TCP: segments out
    def _rcv_window(self, t):
        return max(0, min(MAX_WINDOW, t.relay_credit))

    def _seg(self, t, flags, seq, data=b"", mss=None):
        if not self.local_ip:
            return
        wnd = self._rcv_window(t)
        t.adv_wnd = wnd
        ack = t.rcv_nxt if flags & ACK else 0
        self._ip_out(P_TCP, build_tcp(self.local_ip, self.peer_ip, t.lport, t.rport, seq, ack, flags, wnd,
                                      bytes(data), mss))
        self.stats["tcp_seg_out"] += 1

    def _ack(self, t):
        self._seg(t, ACK, t.snd_max)

    def _output(self, t):
        if t.dead or t.state not in ("ESTAB",):
            return
        now = self.clock()
        while True:
            off = sdiff(t.snd_nxt, t.data_base)
            if off < 0 or off > len(t.buf) or (t.fin_sent and sdiff(t.snd_nxt, t.fin_seq) > 0):
                break
            avail = len(t.buf) - off
            inflight = sdiff(t.snd_nxt, t.snd_una)
            room = min(t.snd_wnd, t.cwnd) - inflight
            if avail > 0:
                if room <= 0:
                    if t.snd_wnd == 0 and inflight == 0 and t.persist_at is None:
                        t.persist_at = now + t.rto
                    break
                n = min(avail, room, t.mss)
                self._send_data(t, t.snd_nxt, off, n)
                continue
            if t.fin_out and not t.fin_sent:
                t.fin_sent, t.fin_seq = True, t.snd_nxt
                self._seg(t, FIN | ACK, t.snd_nxt)
                self._advance(t, 1)
            break

    def _send_data(self, t, seq, off, n, retx=False):
        flags = ACK | (PSH if off + n == len(t.buf) else 0)
        self._seg(t, flags, seq, bytes(t.buf[off:off + n]))
        if not retx:
            fresh = sdiff(sadd(seq, n), t.snd_max) > 0
            if fresh:
                if t.rtt_seq is None:
                    t.rtt_seq, t.rtt_t = sadd(seq, n), self.clock()
                t.bytes_out += n
            else:
                t.retx += 1
                self.stats["tcp_resent_segs"] += 1
            self._advance(t, n)

    def _advance(self, t, n):
        t.snd_nxt = sadd(t.snd_nxt, n)
        if sdiff(t.snd_nxt, t.snd_max) > 0:
            t.snd_max = t.snd_nxt
        if t.rto_at is None:
            t.rto_at = self.clock() + t.rto
        t.persist_at = None

    # ---------------------------------------------------------------- TCP: segments in
    def _on_tcp(self, ip):
        s = parse_tcp(ip["src"], ip["dst"], ip["payload"])
        if s is None or s == "checksum":
            self.stats["rx_tcp_bad"] += 1
            if self.debug:
                self.log("utun dbg bad tcp segment %r" % (s,))
            return
        self.stats["tcp_seg_in"] += 1
        if self.debug:
            tt = self.tcbs.get((s["dport"], s["sport"]))
            self.log("utun dbg in %d->%d flags %02x seq %d ack %d len %d win %d | %s" % (
                s["sport"], s["dport"], s["flags"], s["seq"], s["ack"], len(s["data"]), s["window"],
                "rcv_nxt %d snd_una %d snd_max %d" % (tt.rcv_nxt, tt.snd_una, tt.snd_max) if tt else "no tcb"))
        t = self.tcbs.get((s["dport"], s["sport"]))
        f = s["flags"]
        if t is None:
            if f & RST:
                return
            if f & SYN and not f & ACK:
                return self._passive_open(ip, s)
            self._rst_reply(s)
            return
        if t.state == "TIME_WAIT" and f & SYN and not f & ACK and sdiff(s["seq"], t.rcv_nxt) > 0:
            self._remove(t)                            # the peer reuses the port pair: a new connection
            return self._passive_open(ip, s)
        if t.state == "OPENING":
            if f & RST:
                self._kill(t, "reset by the peer while opening", notify=True)
            return                                     # SYN repeated while the program accepts
        if t.state == "SYN_SENT":
            return self._in_syn_sent(t, s)
        if f & SYN:
            if t.state == "SYN_RCVD" and not f & ACK:
                self._seg(t, SYN | ACK, t.iss, mss=MSS)    # the peer missed our SYN-ACK
            else:
                self._ack(t)                           # a repeated SYN-ACK: our ACK was lost
            return
        if f & RST:
            if 0 <= sdiff(s["seq"], t.rcv_nxt) <= max(self._rcv_window(t), 1):
                self.stats["tcp_rst_in"] += 1
                self._kill(t, "reset by the peer", notify=t.state != "TIME_WAIT")
            return
        if not f & ACK:
            return
        if t.state == "SYN_RCVD":
            if sdiff(s["ack"], sadd(t.iss, 1)) != 0:
                self._rst_reply(s)
                return
            t.state = "ESTAB"
            self._rtt_sample(t, s["ack"])
            t.snd_una = s["ack"]
            t.snd_wnd = s["window"]
            t.rto_at, t.retries = None, 0
            self.log("utun: TCP %s established" % t.name())
        self._in_ack(t, s)
        if t.dead:
            return
        self._in_data(t, s)
        if t.dead:
            return
        self._output(t)
        self._maybe_done(t)

    def _rst_reply(self, s):
        if not self.local_ip:
            return
        if s["flags"] & ACK:
            seq, ack, fl = s["ack"], 0, RST
        else:
            seq, ack = 0, sadd(s["seq"], len(s["data"]) + (1 if s["flags"] & SYN else 0) + (1 if s["flags"] & FIN else 0))
            fl = RST | ACK
        self._ip_out(P_TCP, build_tcp(self.local_ip, self.peer_ip, s["dport"], s["sport"], seq, ack, fl, 0))
        self.stats["tcp_rst_out"] += 1

    def _in_syn_sent(self, t, s):
        f = s["flags"]
        if f & ACK and sdiff(s["ack"], sadd(t.iss, 1)) != 0:
            if not f & RST:
                self._rst_reply(s)
            return
        if f & RST:
            if f & ACK:
                self.stats["tcp_refused"] += 1
                self._kill(t, "refused by the peer", notify=True)
            return
        if not (f & SYN and f & ACK):
            return
        t.irs, t.rcv_nxt = s["seq"], sadd(s["seq"], 1)
        t.mss = min(MSS, s["mss"] or 536)
        self._rtt_sample(t, s["ack"])
        t.snd_una, t.snd_wnd = s["ack"], s["window"]
        t.state = "ESTAB"
        t.rto_at, t.retries = None, 0
        self.log("utun: TCP %s established (mss %d)" % (t.name(), t.mss))
        self._ack(t)
        self._relay_msg(t, self.ur.T_ACCEPT, struct.pack(">I", SNDBUF))
        if not t.dead:
            self._output(t)

    def _rtt_sample(self, t, ack):
        if t.rtt_seq is None or sdiff(ack, t.rtt_seq) < 0:
            return
        r = max(0.0, self.clock() - t.rtt_t)
        t.rtt_seq = None
        if t.srtt is None:
            t.srtt, t.rttvar = r, r / 2
        else:
            t.rttvar = 0.75 * t.rttvar + 0.25 * abs(t.srtt - r)
            t.srtt = 0.875 * t.srtt + 0.125 * r
        t.rto = min(RTO_MAX, max(RTO_MIN, t.srtt + max(0.01, 4 * t.rttvar)))

    def _in_ack(self, t, s):
        ack = s["ack"]
        if sdiff(ack, t.snd_max) > 0:
            self._ack(t)                               # acks something never sent
            return
        acked = sdiff(ack, t.snd_una)
        if acked > 0:
            if sdiff(ack, t.snd_nxt) > 0:
                t.snd_nxt = ack                        # after a go-back: the peer had it already
            data_acked = max(0, min(sdiff(ack, t.data_base), len(t.buf)))
            if data_acked:
                del t.buf[:data_acked]
                t.data_base = sadd(t.data_base, data_acked)
            if t.fin_sent and sdiff(ack, t.fin_seq) > 0:
                t.fin_acked = True
            t.snd_una = ack
            self._rtt_sample(t, ack)
            t.retries = 0
            if t.dupacks >= 3:
                t.cwnd = t.ssthresh                    # leave fast recovery
            t.dupacks = 0
            if t.cwnd < t.ssthresh:
                t.cwnd += min(acked, t.mss)
            else:
                t.cwnd += max(1, t.mss * t.mss // max(1, t.cwnd))
            t.rto_at = None if t.snd_una == t.snd_max else self.clock() + t.rto
            t.snd_wnd = s["window"]
            if t.snd_wnd:
                t.persist_at = None
            if data_acked and not t.fin_out:                 # (no CREDIT once the program closed)
                self._relay_msg(t, self.ur.T_CREDIT, struct.pack(">I", data_acked))
            return
        if acked == 0:
            inflight = sdiff(t.snd_max, t.snd_una)
            if not s["data"] and not s["flags"] & (SYN | FIN) and inflight > 0 and s["window"] == t.snd_wnd:
                t.dupacks += 1
                if t.dupacks == 3:
                    self._fast_retransmit(t, inflight)
                elif t.dupacks > 3:
                    t.cwnd += t.mss                    # inflate during recovery
            t.snd_wnd = s["window"]
            if t.snd_wnd:
                t.persist_at = None

    def _fast_retransmit(self, t, inflight):
        t.ssthresh = max(inflight // 2, 2 * t.mss)
        t.cwnd = t.ssthresh + 3 * t.mss
        self._retransmit_first(t)
        t.retx += 1
        self.stats["tcp_fast_retx"] += 1

    def _retransmit_first(self, t):
        off = sdiff(t.snd_una, t.data_base)
        t.rtt_seq = None                               # Karn: no sample from a retransmitted segment
        if 0 <= off < len(t.buf):
            n = min(t.mss, len(t.buf) - off)
            self._send_data(t, t.snd_una, off, n, retx=True)
        elif t.fin_sent and t.snd_una == t.fin_seq:
            self._seg(t, FIN | ACK, t.fin_seq)

    def _in_data(self, t, s):
        data, f, seq = s["data"], s["flags"], s["seq"]
        fin = bool(f & FIN)
        if not data and not fin:
            return
        if t.fin_in:
            self._ack(t)                               # a repeated FIN
            return
        d = sdiff(t.rcv_nxt, seq)
        if d > 0 and d >= len(data) + (1 if fin else 0):   # wholly old
            self.stats["tcp_dup_seg"] += 1
            self._ack(t)
            return
        if d < 0:
            # A hole before it: duplicate ACK (the sender's fast retransmit) and hold the segment
            # when it fits the window, so the hole's retransmission is acknowledged together with
            # it (the peer offers no SACK; dropping would force it to resend everything after the hole).
            if -d + len(data) <= self._rcv_window(t) and len(t.ooo) < OOO_MAX:
                t.ooo[seq] = (bytes(data), fin)
                self.stats["tcp_ooo_held"] += 1
            else:
                self.stats["tcp_ooo_drop"] += 1
            self._ack(t)
            return
        out = bytearray()
        got_fin = self._accept_in_order(t, data[d:] if d > 0 else data, fin, out)
        while t.ooo and not got_fin:                   # held segments that are now in order
            nxt = None
            for sq in list(t.ooo):
                dd, ff = t.ooo[sq]
                k = sdiff(t.rcv_nxt, sq)
                if k >= len(dd) + (1 if ff else 0):
                    del t.ooo[sq]                      # already covered
                elif k >= 0:
                    nxt = sq
                    break
            if nxt is None:
                break
            dd, ff = t.ooo.pop(nxt)
            before = t.rcv_nxt
            got_fin = self._accept_in_order(t, dd[sdiff(t.rcv_nxt, nxt):], ff, out)
            if t.rcv_nxt == before and not got_fin:
                break                                  # the window is full
        if got_fin:
            t.ooo.clear()
        self._ack(t)
        if out:
            self._relay_msg(t, self.ur.T_DATA, bytes(out))
        if got_fin and not t.dead:
            self._relay_msg(t, self.ur.T_FIN)

    def _accept_in_order(self, t, data, fin, out):
        """Take in-order bytes (up to the receive window) into `out`; True when the FIN was taken."""
        room = self._rcv_window(t)
        if len(data) > room:
            data = data[:room]
            fin = False
            self.stats["tcp_window_trim"] += 1
        if data:
            t.rcv_nxt = sadd(t.rcv_nxt, len(data))
            t.relay_credit -= len(data)
            t.bytes_in += len(data)
            out += data
        if fin:
            t.rcv_nxt = sadd(t.rcv_nxt, 1)
            t.fin_in = True
        return fin

    def _maybe_done(self, t):
        if t.dead or t.state == "TIME_WAIT":
            return
        if t.fin_in and t.fin_acked:
            t.state = "TIME_WAIT"
            t.tw_at = self.clock() + TIME_WAIT
            t.rto_at = t.persist_at = None
            self.log("utun: TCP %s finished (in %d B, out %d B, %d retransmits)" % (t.name(), t.bytes_in,
                                                                                     t.bytes_out, t.retx))
            if self.by_key.get(t.key) is t:
                del self.by_key[t.key]

    # ---------------------------------------------------------------- timers
    def tick(self, now):
        """Timers; returns the next deadline (monotonic seconds)."""
        nxt = self.next_stats
        if now >= self.next_stats:
            self._log_stats()
            self.next_stats = now + STATS_PERIOD
            nxt = self.next_stats
        if self.arp_wait and now >= self.arp_next:
            dst = self.arp_wait[0][0]
            self._arp_request(dst)
        if self.arp_wait:
            nxt = min(nxt, self.arp_next)
        for t in list(self.tcbs.values()):
            if t.dead:
                continue
            if t.tw_at is not None:
                if now >= t.tw_at:
                    self._remove(t)
                    continue
                nxt = min(nxt, t.tw_at)
                continue
            if t.persist_at is not None and now >= t.persist_at:
                t.persist_at = None
                off = sdiff(t.snd_nxt, t.data_base)
                if t.state == "ESTAB" and 0 <= off < len(t.buf) and sdiff(t.snd_nxt, t.snd_una) == 0:
                    self._send_data(t, t.snd_nxt, off, 1)       # zero-window probe
                    self.stats["tcp_probe"] += 1
            if t.rto_at is not None and now >= t.rto_at:
                self._on_rto(t, now)
                if t.dead:
                    continue
            for d in (t.rto_at, t.persist_at):
                if d is not None:
                    nxt = min(nxt, d)
        return nxt

    def _on_rto(self, t, now):
        t.retries += 1
        limit = SYN_RETRIES if t.state in ("SYN_SENT", "SYN_RCVD") else DATA_RETRIES
        if t.retries > limit:
            self._seg(t, RST | ACK, t.snd_max)
            self._kill(t, "no answer after %d retransmits" % (t.retries - 1), notify=True)
            return
        t.rto = min(RTO_MAX, t.rto * 2)
        t.rtt_seq = None
        t.retx += 1
        self.stats["tcp_rto"] += 1
        self.log("utun: TCP %s retransmit #%d (%s, rto %.2fs)" % (t.name(), t.retries, t.state, t.rto))
        if t.state == "SYN_SENT":
            self._seg(t, SYN, t.iss, mss=MSS)
        elif t.state == "SYN_RCVD":
            self._seg(t, SYN | ACK, t.iss, mss=MSS)
        else:
            inflight = sdiff(t.snd_max, t.snd_una)
            t.ssthresh = max(inflight // 2, 2 * t.mss)
            t.cwnd = t.mss
            t.dupacks = 0
            t.snd_nxt = t.snd_una                      # go back: resend from the first unacknowledged byte
            if t.fin_sent and sdiff(t.snd_una, t.fin_seq) <= 0:
                t.fin_sent = False
            off = sdiff(t.snd_una, t.data_base)
            if 0 <= off < len(t.buf):
                self._send_data(t, t.snd_una, off, min(t.mss, len(t.buf) - off))
            elif t.fin_out and off == len(t.buf):
                t.fin_sent, t.fin_seq = True, t.snd_una
                self._seg(t, FIN | ACK, t.snd_una)
                self._advance(t, 1)
        t.rto_at = now + t.rto

    def _log_stats(self):
        st = self.stats
        open_ = sum(1 for t in self.tcbs.values() if t.state != "TIME_WAIT")
        self.log("utun stats: peer %s, %s <-> %s, rx %d tx %d frames, tcp %d open, in %d / out %d segs, "
                 "rto %d, fast retx %d, ooo drop %d, udp in %d / out %d, icmp %d, arp req %d / rep %d, drops %s"
                 % (mac_str(self.peer_mac) if self.peer_mac else "-", *(self.addresses()),
                    st["rx_frames"], st["tx_frames"], open_, st["tcp_seg_in"], st["tcp_seg_out"], st["tcp_rto"],
                    st["tcp_fast_retx"], st["tcp_ooo_drop"], st["udp_in"], st["udp_out"], st["icmp_echo"],
                    st["arp_requests"], st["arp_replies"],
                    ",".join("%s=%d" % (k, v) for k, v in sorted(st.items())
                             if k.startswith("rx_ip_") or k in ("rx_tcp_bad", "rx_udp_checksum", "arp_queue_drop")) or "0"))
        for t in list(self.tcbs.values())[:8]:
            if t.state == "TIME_WAIT":
                continue
            self.log("utun tcp %s: %s, in %d B, out %d B, unacked %d, queued %d, peer wnd %d, our wnd %d, "
                     "rto %.2fs, %d retransmits%s" % (
                         t.name(), t.state, t.bytes_in, t.bytes_out, max(0, sdiff(t.snd_max, t.snd_una)),
                         len(t.buf), t.snd_wnd, self._rcv_window(t), t.rto, t.retx,
                         ", fin in" if t.fin_in else ""))
