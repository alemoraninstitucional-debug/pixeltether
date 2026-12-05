"""utun (net_utun): the userspace TCP/IP endpoint on the Device Link wire, and the transport negotiation.

What runs here (no root, no TUN): the packet builders / checksums; the stack driven frame by frame
against a fake relay (beacon pairing and addresses, ARP request / reply / queue, ICMP echo, IPv4
fragment and checksum rejection, UDP both ways, TCP passive and active open with the MSS option,
in-order delivery, out-of-order drop with a duplicate ACK, receive window from the relay credit,
RTO retransmission with backoff, fast retransmit, FIN / RST); two relays in utun mode joined by a
SOCK_SEQPACKET pair (real programs, TCP both ways with 5 % loss and reordering, UDP); the relay's
automatic switch on a beacon-only peer; the host's listen-first probe and plan.

The kernel-TAP side (a REAL usblink0 with the normal net_mulink bridge in another network namespace)
runs in tools/t_utun.sh (root): ping, bulk TCP, UDP, gpSP and Gambatte links, loss / reorder.
"""
import os
import random
import socket
import struct
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import contract  # noqa: E402
import net_mulink as mu  # noqa: E402
import net_usb  # noqa: E402
import net_usbrelay as ur  # noqa: E402
import net_utun as ut  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402

A_LOCAL, A_PEER = "127.72.0.1", "127.72.0.2"
B_LOCAL, B_PEER = "127.73.0.1", "127.73.0.2"
PEER_MAC = bytes.fromhex("02aabbccdd01")


def free_port(kind=socket.SOCK_DGRAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ================================================================== helpers
class Helpers(unittest.TestCase):
    def test_ipv4_header_checksum_known_value(self):
        hdr = bytes.fromhex("450000730000400040110000c0a80001c0a800c7")
        self.assertEqual(ut.checksum(hdr), 0xB861)
        pkt = ut.build_ipv4(bytes([192, 168, 0, 1]), bytes([192, 168, 0, 199]), 17, b"x" * 95, 0, flags_frag=0x4000)
        self.assertEqual(pkt[10:12], b"\xb8\x61")
        self.assertEqual(ut.ones(pkt[:20]), 0xFFFF)

    def test_odd_length_and_sequence_space(self):
        self.assertEqual(ut.checksum(b"\x01"), (~0x0100) & 0xFFFF)
        self.assertEqual(ut.sdiff(5, 0xFFFFFFFE), 7)
        self.assertEqual(ut.sdiff(0xFFFFFFFE, 5), -7)
        self.assertEqual(ut.sadd(0xFFFFFFFF, 2), 1)

    def test_parse_rejects(self):
        src, dst = bytes([169, 254, 9, 1]), bytes([169, 254, 9, 2])
        good = ut.build_ipv4(src, dst, 17, b"y" * 20, 7)
        self.assertIsInstance(ut.parse_ipv4(good), dict)
        bad = bytearray(good)
        bad[10] ^= 1
        self.assertEqual(ut.parse_ipv4(bytes(bad)), "ip_checksum")
        self.assertEqual(ut.parse_ipv4(ut.build_ipv4(src, dst, 17, b"y" * 20, 7, flags_frag=0x2000)), "fragment")
        self.assertEqual(ut.parse_ipv4(ut.build_ipv4(src, dst, 17, b"y" * 24, 7, flags_frag=3)), "fragment")
        self.assertEqual(ut.parse_ipv4(b"\x45" + b"\0" * 10), "short")

    def test_tcp_and_udp_round_trip(self):
        src, dst = bytes([169, 254, 9, 1]), bytes([169, 254, 9, 2])
        seg = ut.build_tcp(src, dst, 1000, 2000, 0xFFFFFFF0, 77, ut.SYN | ut.ACK, 4096, b"", mss=1460)
        p = ut.parse_tcp(src, dst, seg)
        self.assertEqual((p["sport"], p["dport"], p["seq"], p["ack"], p["mss"], p["window"]),
                         (1000, 2000, 0xFFFFFFF0, 77, 1460, 4096))
        self.assertEqual(ut.parse_tcp(src, bytes([169, 254, 9, 3]), seg), "checksum")   # pseudo header is covered
        u = ut.build_udp(src, dst, 5, 6, b"hello")
        self.assertEqual(ut.ones(ut.pseudo(src, dst, 17, len(u)) + u), 0xFFFF)


# ================================================================== the stack against a fake relay
class FakeRelay:
    def __init__(self):
        self.mac = bytes.fromhex("02112233440a")
        self.now = 1000.0
        self.clock = lambda: self.now
        self.lock = threading.Lock()
        self.peer_seen = self.peer_mac = None
        self.timeout = 15.0
        self.out = []                      # frames we sent
        self.udp = []                      # (sport, dport, data) delivered to the programs
        self.msgs = []                     # (mtype, key, body) stream events to the relay

    def usb_write(self, rec):
        self.out.append(mu.decode_record(rec))

    def _udp_deliver(self, sport, dport, data):
        self.udp.append((sport, dport, data))

    def _on_stream_msg(self, mtype, key, body):
        self.msgs.append((mtype, key, body))


class StackTest(unittest.TestCase):
    def setUp(self):
        self.r = FakeRelay()
        logs = []
        self.logs = logs
        with mock.patch("ptlog.log", side_effect=logs.append):
            self.s = ut.Stack(self.r)
        self.s.log = logs.append
        self.s.on_frame(mu.make_beacon(ut.mac_str(PEER_MAC)))
        loc, peer = contract.usb_link_addresses(ut.mac_str(self.r.mac), ut.mac_str(PEER_MAC))
        self.lip, self.pip = ut.ip_bytes(loc), ut.ip_bytes(peer)
        self.r.out.clear()

    # ---- peer side frame builders
    def eth(self, etype, payload, dst=None):
        return (dst or self.r.mac) + PEER_MAC + struct.pack(">H", etype) + payload

    def ip(self, proto, payload, **kw):
        return self.eth(ut.ETH_IP, ut.build_ipv4(self.pip, self.lip, proto, payload, 1, **kw))

    def tcp(self, sport, dport, seq, ack, flags, data=b"", window=65535, mss=None):
        return self.ip(ut.P_TCP, ut.build_tcp(self.pip, self.lip, sport, dport, seq, ack, flags, window, data, mss))

    def arp_reply(self):
        return self.eth(ut.ETH_ARP, ut.arp_packet(2, PEER_MAC, self.pip, self.r.mac, self.lip))

    def sent_tcp(self):
        out = []
        for f in self.r.out:
            if struct.unpack(">H", f[12:14])[0] == ut.ETH_IP:
                ip = ut.parse_ipv4(f[14:])
                if ip["proto"] == ut.P_TCP:
                    out.append(ut.parse_tcp(ip["src"], ip["dst"], ip["payload"]))
        self.r.out.clear()
        return out

    # ---- tests
    def test_beacon_pairs_and_derives_the_device_link_addresses(self):
        self.assertEqual(self.r.peer_mac, PEER_MAC)
        self.assertIsNotNone(self.r.peer_seen)
        self.assertEqual(self.s.addresses(), (ut.ip_str(self.lip), ut.ip_str(self.pip)))
        self.assertTrue(any("addresses" in m for m in self.logs))
        r2 = FakeRelay()
        s2 = ut.Stack(r2)
        s2.log = lambda m: None
        s2.on_frame(mu.make_beacon(ut.mac_str(PEER_MAC)))
        self.assertEqual(mu.parse_beacon(r2.out[0]), ut.mac_str(r2.mac))      # a new peer is answered at once

    def test_arp_request_is_answered(self):
        self.s.on_frame(self.eth(ut.ETH_ARP, ut.arp_packet(1, PEER_MAC, self.pip, b"\0" * 6, self.lip), dst=ut.BCAST))
        f = self.r.out[-1]
        self.assertEqual(f[:6], PEER_MAC)
        op, smac, sip = struct.unpack(">H6s4s", f[20:32])
        self.assertEqual((op, smac, sip), (2, self.r.mac, self.lip))
        self.assertTrue(any("ARP resolved" in m for m in self.logs))

    def test_packets_wait_for_arp(self):
        self.s.from_relay(ur.T_UDP, struct.pack(">HH", 47774, 47774) + b"hi")
        self.assertEqual(struct.unpack(">H", self.r.out[-1][12:14])[0], ut.ETH_ARP)       # request first
        self.r.out.clear()
        self.s.on_frame(self.arp_reply())
        ip = ut.parse_ipv4(self.r.out[-1][14:])
        self.assertEqual((ip["proto"], ip["dst"], ip["payload"][8:]), (ut.P_UDP, self.pip, b"hi"))
        self.assertEqual(struct.unpack(">HH", ip["payload"][:4]), (47774, 47774))

    def test_icmp_echo_reply(self):
        self.s.on_frame(self.arp_reply())
        req = b"\x08\x00\x00\x00\x12\x34\x00\x01" + b"ping"
        req = req[:2] + struct.pack(">H", ut.checksum(req)) + req[4:]
        self.s.on_frame(self.ip(ut.P_ICMP, req))
        ip = ut.parse_ipv4(self.r.out[-1][14:])
        self.assertEqual(ip["payload"][0], 0)
        self.assertEqual(ip["payload"][4:], req[4:])
        self.assertEqual(ut.ones(ip["payload"]), 0xFFFF)

    def test_udp_in_and_fragments_rejected(self):
        u = ut.build_udp(self.pip, self.lip, 47772, 47773, b"beacon")
        self.s.on_frame(self.ip(ut.P_UDP, u))
        self.assertEqual(self.r.udp, [(47772, 47773, b"beacon")])
        self.s.on_frame(self.ip(ut.P_UDP, u, flags_frag=0x2000))
        self.assertEqual(len(self.r.udp), 1)
        self.assertEqual(self.s.stats["rx_ip_fragment"], 1)
        bad = bytearray(u)
        bad[-1] ^= 0xFF
        self.s.on_frame(self.ip(ut.P_UDP, bytes(bad)))
        self.assertEqual(self.s.stats["rx_udp_checksum"], 1)

    def test_big_udp_is_fragmented_on_send(self):
        self.s.on_frame(self.arp_reply())
        self.s.from_relay(ur.T_UDP, struct.pack(">HH", 1, 2) + b"z" * 3000)
        frags = [f for f in self.r.out if struct.unpack(">H", f[12:14])[0] == ut.ETH_IP]
        self.assertEqual(len(frags), 3)
        self.assertTrue(all(len(f) - 14 <= ut.MTU for f in frags))

    def passive(self, sport=40000, dport=47773):
        self.s.on_frame(self.arp_reply())
        self.s.on_frame(self.tcp(sport, dport, 1000, 0, ut.SYN, mss=1200))
        mtype, key, body = self.r.msgs[-1]
        self.assertEqual(mtype, ur.T_OPEN)
        self.assertEqual(struct.unpack(">HH", body[:4]), (sport, dport))
        self.assertEqual(self.sent_tcp(), [])                   # no SYN-ACK before the program accepted
        self.s.from_relay(ur.T_ACCEPT, struct.pack(">II", key[1], 4000))
        synack = self.sent_tcp()[-1]
        self.assertEqual(synack["flags"], ut.SYN | ut.ACK)
        self.assertEqual((synack["ack"], synack["mss"]), (1001, ut.MSS))
        self.s.on_frame(self.tcp(sport, dport, 1001, ut.sadd(synack["seq"], 1), ut.ACK))
        return key, ut.sadd(synack["seq"], 1)

    def test_passive_open_in_order_data_and_out_of_order_hold(self):
        key, iss1 = self.passive()
        self.s.on_frame(self.tcp(40000, 47773, 1001, iss1, ut.ACK | ut.PSH, b"a" * 100))
        self.assertEqual(self.r.msgs[-1], (ur.T_DATA, key, b"a" * 100))
        self.assertEqual(self.sent_tcp()[-1]["ack"], 1101)
        self.s.on_frame(self.tcp(40000, 47773, 1201, iss1, ut.ACK, b"c" * 100))        # hole 1101..1200
        dup = self.sent_tcp()[-1]
        self.assertEqual(dup["ack"], 1101)                                            # duplicate ACK
        self.assertEqual(self.r.msgs[-1][2], b"a" * 100)                              # nothing delivered yet
        self.assertEqual(self.s.stats["tcp_ooo_held"], 1)
        self.s.on_frame(self.tcp(40000, 47773, 1101, iss1, ut.ACK, b"b" * 150))      # fills and overlaps
        self.assertEqual(self.r.msgs[-1], (ur.T_DATA, key, b"b" * 150 + b"c" * 50))
        self.assertEqual(self.sent_tcp()[-1]["ack"], 1301)                            # one cumulative ACK

    def test_out_of_order_beyond_the_window_is_dropped(self):
        key, iss1 = self.passive()                                                    # window 4000
        self.s.on_frame(self.tcp(40000, 47773, 4501, iss1, ut.ACK, b"z" * 1000))
        self.assertEqual(self.s.stats["tcp_ooo_drop"], 1)

    def test_receive_window_follows_the_relay_credit(self):
        key, iss1 = self.passive()
        self.s.on_frame(self.tcp(40000, 47773, 1001, iss1, ut.ACK, b"x" * 3000))
        ack = self.sent_tcp()[-1]
        self.assertEqual((ack["ack"], ack["window"]), (4001, 1000))
        self.s.on_frame(self.tcp(40000, 47773, 4001, iss1, ut.ACK, b"y" * 1500))         # only 1000 fit
        self.assertEqual(self.sent_tcp()[-1]["window"], 0)
        self.assertEqual(self.s.stats["tcp_window_trim"], 1)
        self.s.from_relay(ur.T_CREDIT, struct.pack(">II", key[1], 4000))
        upd = self.sent_tcp()[-1]
        self.assertEqual((upd["ack"], upd["window"]), (5001, 4000))                     # window update

    def test_peer_fin_and_program_fin_close_cleanly(self):
        key, iss1 = self.passive()
        self.s.on_frame(self.tcp(40000, 47773, 1001, iss1, ut.ACK | ut.FIN))
        self.assertEqual(self.r.msgs[-1][0], ur.T_FIN)
        self.assertEqual(self.sent_tcp()[-1]["ack"], 1002)
        self.s.from_relay(ur.T_FIN, struct.pack(">I", key[1]))
        fin = self.sent_tcp()[-1]
        self.assertTrue(fin["flags"] & ut.FIN)
        self.s.on_frame(self.tcp(40000, 47773, 1002, ut.sadd(fin["seq"], 1), ut.ACK))
        self.assertEqual(self.s.tcbs[(47773, 40000)].state, "TIME_WAIT")
        self.r.now += ut.TIME_WAIT + 1
        self.s.tick(self.r.now)
        self.assertEqual(self.s.tcbs, {})

    def test_refused_by_the_program_resets_the_peer(self):
        self.s.on_frame(self.arp_reply())
        self.s.on_frame(self.tcp(40001, 1, 5000, 0, ut.SYN))
        key = self.r.msgs[-1][1]
        self.s.from_relay(ur.T_RST, struct.pack(">I", key[1]))
        rst = self.sent_tcp()[-1]
        self.assertTrue(rst["flags"] & ut.RST and rst["ack"] == 5001)
        self.assertEqual(self.s.tcbs, {})

    def active(self):
        self.s.on_frame(self.arp_reply())
        self.s.from_relay(ur.T_OPEN, struct.pack(">IHHI", 7 | ur.OPENER, 50000, 47773, 256 * 1024))
        syn = self.sent_tcp()[-1]
        self.assertEqual((syn["flags"], syn["mss"], syn["dport"]), (ut.SYN, ut.MSS, 47773))
        return syn

    def test_active_open_retransmits_the_syn_with_backoff_then_gives_up(self):
        syn = self.active()
        rtos = []
        t = self.s.tcbs[(50000, 47773)]
        for _ in range(ut.SYN_RETRIES):
            self.r.now = t.rto_at + 0.01
            self.s.on_frame(self.arp_reply())                 # keep the ARP entry fresh
            self.s.tick(self.r.now)
            again = self.sent_tcp()[-1]
            self.assertEqual((again["flags"], again["seq"]), (ut.SYN, syn["seq"]))
            rtos.append(t.rto)
        self.assertEqual(rtos[:3], [2.0, 4.0, 8.0])
        self.r.now = t.rto_at + 0.01
        self.s.tick(self.r.now)
        self.assertEqual(self.r.msgs[-1][0], ur.T_RST)                    # the program sees a reset
        self.assertTrue(any("retransmit #1" in m for m in self.logs))

    def test_active_open_data_ack_and_fast_retransmit(self):
        syn = self.active()
        iss1 = ut.sadd(syn["seq"], 1)
        self.s.on_frame(self.tcp(47773, 50000, 9000, iss1, ut.SYN | ut.ACK, mss=1000))
        self.assertEqual(self.r.msgs[-1], (ur.T_ACCEPT, ("m", 7), struct.pack(">I", ut.SNDBUF)))
        self.sent_tcp()
        self.s.from_relay(ur.T_DATA, struct.pack(">I", 7 | ur.OPENER) + b"d" * 5000)
        segs = self.sent_tcp()
        self.assertEqual([len(s["data"]) for s in segs], [1000] * 5)                    # the peer's MSS
        self.s.on_frame(self.tcp(47773, 50000, 9001, ut.sadd(iss1, 1000), ut.ACK))
        self.assertEqual(self.r.msgs[-1], (ur.T_CREDIT, ("m", 7), struct.pack(">I", 1000)))
        for _ in range(3):                                                            # segment 2 lost
            self.s.on_frame(self.tcp(47773, 50000, 9001, ut.sadd(iss1, 1000), ut.ACK))
        rt = self.sent_tcp()[-1]
        self.assertEqual((rt["seq"], len(rt["data"])), (ut.sadd(iss1, 1000), 1000))
        self.assertEqual(self.s.stats["tcp_fast_retx"], 1)
        self.s.on_frame(self.tcp(47773, 50000, 9001, ut.sadd(iss1, 5000), ut.ACK))
        t = self.s.tcbs[(50000, 47773)]
        self.assertEqual((len(t.buf), t.rto_at), (0, None))

    def test_rto_goes_back_and_resends(self):
        syn = self.active()
        iss1 = ut.sadd(syn["seq"], 1)
        self.s.on_frame(self.tcp(47773, 50000, 9000, iss1, ut.SYN | ut.ACK, mss=1460))
        self.s.from_relay(ur.T_DATA, struct.pack(">I", 7 | ur.OPENER) + b"e" * 3000)
        self.sent_tcp()
        self.r.now += 5
        self.s.tick(self.r.now)
        rt = self.sent_tcp()
        self.assertEqual([(s["seq"], len(s["data"])) for s in rt], [(iss1, 1460)])       # cwnd 1 MSS
        self.assertEqual(self.s.stats["tcp_rto"], 1)
        self.s.on_frame(self.tcp(47773, 50000, 9001, ut.sadd(iss1, 1460), ut.ACK))
        nxt = self.sent_tcp()
        self.assertEqual(nxt[0]["seq"], ut.sadd(iss1, 1460))
        self.assertTrue(all(s["ack"] == 9001 for s in nxt))
        pure = ut.parse_tcp  # noqa: F841
        self.s.on_frame(self.tcp(47773, 50000, 9001, ut.sadd(iss1, 1460), ut.ACK, b"r" * 10))
        ack = self.sent_tcp()[-1]                    # a pure ACK carries snd_max, never an old sequence
        self.assertEqual(ack["seq"], ut.sadd(iss1, 3000))

    def test_peer_reset_reaches_the_program(self):
        syn = self.active()
        iss1 = ut.sadd(syn["seq"], 1)
        self.s.on_frame(self.tcp(47773, 50000, 9000, iss1, ut.SYN | ut.ACK))
        self.s.on_frame(self.tcp(47773, 50000, 9001, iss1, ut.RST))
        self.assertEqual(self.r.msgs[-1][0], ur.T_RST)
        self.assertEqual(self.s.tcbs, {})

    def test_refused_connection_resets_the_program(self):
        syn = self.active()
        self.s.on_frame(self.tcp(47773, 50000, 0, ut.sadd(syn["seq"], 1), ut.RST | ut.ACK))
        self.assertEqual(self.r.msgs[-1][0], ur.T_RST)

    def test_segment_without_connection_gets_a_reset(self):
        self.s.on_frame(self.arp_reply())
        self.s.on_frame(self.tcp(1234, 4321, 77, 88, ut.ACK, b"zz"))
        rst = self.sent_tcp()[-1]
        self.assertEqual((rst["flags"], rst["seq"]), (ut.RST, 88))


# ================================================================== two relays in utun mode, real programs
class Lossy:
    def __init__(self, sock, loss, reorder, seed):
        self.s, self.loss, self.reorder = sock, loss, reorder
        self.rnd = random.Random(seed)
        self.lock = threading.Lock()
        self.held = None

    def read(self):
        try:
            self.s.settimeout(0.05)
            d = self.s.recv(70000)
        except socket.timeout:
            with self.lock:                     # an idle pipe releases a held-back record (reorder, not loss)
                if self.held is not None:
                    h, self.held = self.held, None
                    try:
                        self.s.sendall(h)
                    except OSError:
                        pass
            return b""
        except OSError:
            return None
        return d or None

    def write(self, rec):
        with self.lock:
            r = self.rnd.random()
            if r < self.loss:
                return
            if r < self.loss + self.reorder and self.held is None:
                self.held = bytes(rec)
                return
            self.s.sendall(rec)
            if self.held is not None:
                h, self.held = self.held, None
                self.s.sendall(h)


class UtunTunnel(unittest.TestCase):
    LOSS = 0.0

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.x, self.y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        for s in (self.x, self.y):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        self.tport, self.uport = free_port(socket.SOCK_STREAM), free_port()
        ports = ({self.tport}, {self.uport})
        self.ia = Lossy(self.x, self.LOSS, self.LOSS, 3)
        self.ib = Lossy(self.y, self.LOSS, self.LOSS, 4)
        self.a = ur.Relay(self.ia.read, self.ia.write, True, local=A_LOCAL, peer=A_PEER, udp_ports=[], wild=(),
                          utun="now", utun_ports=ports, name="utun-A").start()
        self.b = ur.Relay(self.ib.read, self.ib.write, False, local=B_LOCAL, peer=B_PEER, udp_ports=[], wild=(),
                          utun="now", utun_ports=ports, name="utun-B").start()
        self.socks = []
        self.assertTrue(wait_for(lambda: self.a.paired() and self.b.paired(), 10))

    def tearDown(self):
        for s in self.socks:
            s.close()
        for r in (self.a, self.b):
            r.stop()
        self.x.close()
        self.y.close()
        self.fe.cleanup()

    def sock(self, kind, addr):
        s = socket.socket(socket.AF_INET, kind)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(addr)
        s.settimeout(30)
        self.socks.append(s)
        return s

    def test_addresses_mirror_each_other_and_no_relay_frames(self):
        self.assertEqual(self.a.utun_addresses(), tuple(reversed(self.b.utun_addresses())))
        self.assertEqual(self.a.peer_kind(), "utun")
        self.assertEqual(self.a.stats["tx_01"], 0)                     # never a relay HELLO

    def test_tcp_both_ways_large(self):
        ls = self.sock(socket.SOCK_STREAM, (B_LOCAL, self.tport))
        ls.listen(1)
        c = self.sock(socket.SOCK_STREAM, (A_LOCAL, 0))
        c.connect((A_PEER, self.tport))
        srv, addr = ls.accept()
        self.socks.append(srv)
        self.assertEqual(addr[0], B_PEER)
        data = os.urandom(2 * 1024 * 1024)
        back = bytearray()

        def echo():
            while True:
                d = srv.recv(65536)
                if not d:
                    srv.shutdown(socket.SHUT_WR)
                    return
                srv.sendall(d)
        th = threading.Thread(target=echo, daemon=True)
        th.start()
        sender = threading.Thread(target=lambda: (c.sendall(data), c.shutdown(socket.SHUT_WR)), daemon=True)
        sender.start()
        while True:
            d = c.recv(65536)
            if not d:
                break
            back += d
        self.assertEqual(bytes(back), data)

    def test_udp_ports_preserved(self):
        ua = self.sock(socket.SOCK_DGRAM, (A_LOCAL, self.uport))
        ub = self.sock(socket.SOCK_DGRAM, (B_LOCAL, self.uport))
        got = None
        for _ in range(20):                    # the first datagram may wait for ARP / be lost
            ua.sendto(b"ping", (A_PEER, self.uport))
            ub.settimeout(0.3)
            try:
                got = ub.recvfrom(100)
                break
            except socket.timeout:
                continue
        self.assertEqual(got, (b"ping", (B_PEER, self.uport)))

    def test_refused_port(self):
        c = self.sock(socket.SOCK_STREAM, (A_LOCAL, 0))
        c.connect((A_PEER, self.tport))         # the local listener of the relay accepts first ...
        c.settimeout(10)
        try:                                    # ... and the reset from the far side closes it
            self.assertEqual(c.recv(10), b"")
        except ConnectionResetError:
            pass
        self.assertTrue(wait_for(lambda: self.a.stats.get("tcp_rst_in", 0) >= 1 or not self.a.streams, 5))


class UtunTunnelLossy(UtunTunnel):
    LOSS = 0.05

    def test_addresses_mirror_each_other_and_no_relay_frames(self):
        pass

    def test_refused_port(self):
        pass


# ================================================================== negotiation
class AutoSwitch(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.x, self.y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)

    def tearDown(self):
        self.x.close()
        self.y.close()
        self.fe.cleanup()

    def read(self, sock):
        def read():
            try:
                sock.settimeout(0.05)
                return sock.recv(70000) or None
            except socket.timeout:
                return b""
            except OSError:
                return None
        return read

    def test_beacon_only_peer_turns_the_relay_into_utun(self):
        r = ur.Relay(self.read(self.x), self.x.sendall, False, local=A_LOCAL, peer=A_PEER, udp_ports=[], wild=(),
                     search_period=0.05, utun="auto", utun_ports=(set(), set())).start()
        try:
            with mock.patch.object(ur, "MULINK_ONLY_AFTER", 0.3):
                end = time.monotonic() + 3
                while time.monotonic() < end and r.stack is None:
                    self.y.send(mu.encode_record(mu.make_beacon(ut.mac_str(PEER_MAC))))
                    time.sleep(0.05)
            self.assertIsNotNone(r.stack)
            self.assertEqual(r.peer_kind(), "utun")
            self.y.send(mu.encode_record(mu.make_beacon(ut.mac_str(PEER_MAC))))
            self.assertTrue(wait_for(lambda: r.paired() and r.utun_addresses()[0], 3))
            self.y.settimeout(1)
            seen_beacon = False
            for _ in range(50):                 # after the switch: Device Link beacons, no more HELLO
                f = ur.decode_record(self.y.recv(70000))
                if mu.parse_beacon(f) == ut.mac_str(r.mac):
                    seen_beacon = True
                    break
            self.assertTrue(seen_beacon)
        finally:
            r.stop()

    def test_off_keeps_the_old_report(self):
        r = ur.Relay(self.read(self.x), self.x.sendall, True, local=A_LOCAL, peer=A_PEER, udp_ports=[], wild=(),
                     search_period=0.05).start()
        try:
            with mock.patch.object(ur, "MULINK_ONLY_AFTER", 0.2):
                end = time.monotonic() + 0.8
                while time.monotonic() < end:
                    self.y.send(mu.encode_record(mu.make_beacon(ut.mac_str(PEER_MAC))))
                    time.sleep(0.05)
                self.assertEqual(r.peer_kind(), "mulink")
            self.assertIsNone(r.stack)
        finally:
            r.stop()


class HostProbe(unittest.TestCase):
    def feed(self, frames):
        recs = [mu.encode_record(f) for f in frames]
        return lambda: recs.pop(0) if recs else b""

    def test_probe_tells_relay_and_device_link_apart(self):
        hello = ur.make_frame(ur.random_mac(), ur.T_HELLO, ur.hello_body(False, 1518, 1))
        beacon = mu.make_beacon("02:00:00:00:00:05")
        self.assertEqual(ur.probe_device(1.0, read=self.feed([b"\x00" * 60, hello])), "relay")
        self.assertEqual(ur.probe_device(1.0, read=self.feed([beacon])), "mulink")
        self.assertIsNone(ur.probe_device(0.2, read=self.feed([])))
        self.assertIsNone(ur.probe_device(1.0, read=lambda: None))          # unplugged

    def test_plan(self):
        p = net_usb.host_ffs_plan
        self.assertEqual(p(["mulink", "relay"], "relay"), ["relay"])            # TUN host speaks relay to a relay device
        self.assertEqual(p(["mulink", "relay"], "mulink"), ["mulink"])          # TUN host: kernel TAP preferred
        self.assertEqual(p(["relay"], "mulink"), ["utun"])                     # no TUN: userspace stack
        self.assertEqual(p(["relay"], "relay"), ["relay"])
        self.assertEqual(p(["mulink", "relay"], None), ["mulink", "relay"])    # nothing heard: old order
        self.assertEqual(p(["mulink"], "relay"), ["mulink"])

    def test_link_dict_names_the_stack(self):
        sess = mock.Mock(peer_kind=lambda: "utun")
        d = ur.link_dict("host", sess)
        self.assertEqual((d["usb_via"], d["usb_stack"], d["local_ip"], d["peer_ip"]),
                         ("relay", "utun", ur.LOCAL_ADDR, ur.PEER_ADDR))
        self.assertEqual(ur.link_dict("host", mock.Mock(peer_kind=lambda: "relay"))["usb_stack"], "relay")

    def test_utun_ports_cover_linkd_gpsp_and_gambatte(self):
        tcp, udp = ur.utun_ports()
        self.assertTrue({contract.DIAG_PORT, contract.SESSION_PORT, contract.GAMBATTE_PORT} <= tcp)
        self.assertTrue({contract.DIAG_PORT, contract.BEACON_PORT, contract.INPUT_PORT} <= udp)


class HostChain(unittest.TestCase):
    """_setup_host_any: listen first, then run the planned kind; the decision is logged."""

    def test_host_follows_the_device(self):
        logs = []
        ran = []
        with mock.patch("net_usbrelay.probe_device", return_value="mulink"), \
                mock.patch("ptlog.log", side_effect=logs.append):
            plan = net_usb._host_plan(["relay"])
        self.assertEqual(plan, ["utun"])
        self.assertTrue(any("transport decision" in m and "utun" in m for m in logs))
        ctx = mock.Mock()
        ctx.journal.ops = []
        with mock.patch("net_usbrelay.setup", side_effect=lambda *a, **k: ran.append(k) or {"usb_via": "relay"}):
            got = net_usb._run_ffs(ctx, ["utun"], "host", False, None, [])
        self.assertEqual(ran, [{"utun": "now"}])
        self.assertEqual(got["usb_via"], "relay")


if __name__ == "__main__":
    unittest.main()
