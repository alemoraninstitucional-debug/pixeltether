"""PixelTether USB relay (net_usbrelay + usbfs), against fakes.

What runs here: the record framing (byte compatible with net_mulink), relay frames and messages,
/proc/net parsing, the usbfs ioctl numbers (compared with values printed by C programs compiled
against <linux/usbdevice_fs.h> for x86_64, arm64 and armhf), descriptor parsing and device discovery
in a fake sysfs, interface claiming with a fake ioctl (detach only our interface, re-attach on
release), and the WHOLE loopback tunnel end to end in one process: two relays joined by a
SOCK_SEQPACKET socket pair standing in for the bulk pipes (one message = one USB transfer), real
UDP/TCP programs on 127.x addresses on both sides, flow control, half close, resets, peer restart,
USB loss, FunctionFS ep0 events and the setup() flow.

UNVERIFIED (needs hardware): FunctionFS on a real UDC (descriptor acceptance, endpoint I/O, ENABLE /
DISABLE timing), usbfs on a real host controller, unplug behaviour, throughput on the consoles.
"""
import errno
import os
import socket
import struct
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_mulink as mu  # noqa: E402
import net_usbrelay as ur  # noqa: E402
import usbfs  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402

# Side A sees its programs on 127.70.0.1 and the peer on 127.70.0.2, side B on 127.71.0.x. On a console
# both sides use 127.77.0.1/.2; here they share one network stack, so they need distinct addresses.
A_LOCAL, A_PEER = "127.70.0.1", "127.70.0.2"
B_LOCAL, B_PEER = "127.71.0.1", "127.71.0.2"


def free_port(kind=socket.SOCK_DGRAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def seq_reader(sock, timeout=0.05):
    """usb_read over one end of a SOCK_SEQPACKET pair: one message = one transfer."""
    def read():
        try:
            sock.settimeout(timeout)
            data = sock.recv(70000)
        except socket.timeout:
            return b""
        except OSError:
            return None
        return data if data else None
    return read


def seq_writer(sock, tap=None):
    lock = threading.Lock()

    def write(rec):
        if tap is not None:
            tap.append(bytes(rec))
        with lock:
            sock.sendall(rec)
    return write


# ---------------------------------------------------------------- framing
class Framing(unittest.TestCase):
    def test_records_are_byte_identical_to_device_link_up_to_1518(self):
        for n in list(range(1, 200)) + [446, 510, 958, 1022, 1470, 1518]:
            f = os.urandom(n)
            self.assertEqual(ur.encode_record(f), mu.encode_record(f), n)
            self.assertEqual(ur.decode_record(ur.encode_record(f)), f)
            self.assertEqual(mu.decode_record(ur.encode_record(f)), f)

    def test_pad_rule_and_jumbo(self):
        self.assertEqual(len(ur.encode_record(b"x" * 62)), 65)          # 2 + 62 = 64 -> one 0x00 more
        self.assertEqual(len(ur.encode_record(b"x" * 510)), 513)        # 512: also a HS packet boundary
        big = os.urandom(ur.JUMBO_FRAME)
        rec = ur.encode_record(big)
        self.assertNotEqual(len(rec) % 64, 0)
        self.assertEqual(ur.decode_record(rec), big)
        self.assertIsNone(ur.decode_record(rec, ur.BASE_FRAME))        # a 1518 receiver rejects it
        with self.assertRaises(ValueError):
            ur.encode_record(b"x" * 2000, ur.BASE_FRAME)
        for bad in (b"", b"\x00", b"\x00\x00", b"\x00\x05abc"):
            self.assertIsNone(ur.decode_record(bad))


class Frames(unittest.TestCase):
    MAC = bytes.fromhex("02aabbccdd01")

    def test_layout(self):
        f = ur.make_frame(self.MAC, ur.T_UDP, b"body")
        self.assertEqual(f[:6], b"\xff" * 6)
        self.assertEqual(f[6:12], self.MAC)
        self.assertEqual(f[12:14], b"\x88\xb6")
        self.assertEqual(f[14:20], b"PTRL\x01\x10")
        self.assertEqual(ur.parse_frame(f), (self.MAC, ur.T_UDP, b"body"))

    def test_never_confused_with_device_link_beacons(self):
        beacon = mu.make_beacon("02:aa:bb:cc:dd:02")
        self.assertIsNone(ur.parse_frame(beacon))
        self.assertFalse(ur.is_relay_frame(beacon))
        hello = ur.make_frame(self.MAC, ur.T_HELLO, ur.hello_body(True, 16384, 7))
        self.assertIsNone(mu.parse_beacon(hello))
        self.assertTrue(ur.is_relay_hello(hello))
        self.assertFalse(ur.is_relay_hello(ur.make_frame(self.MAC, ur.T_UDP, b"1234")))

    def test_rejects(self):
        f = bytearray(ur.make_frame(self.MAC, ur.T_HELLO, b""))
        for i, v in ((12, 0x08), (14, ord("X")), (18, 2)):
            g = bytearray(f)
            g[i] = v
            self.assertIsNone(ur.parse_frame(bytes(g)))
        self.assertIsNone(ur.parse_frame(bytes(f[:19])))

    def test_messages(self):
        h = ur.parse_hello(ur.hello_body(True, 16384, 0x1122334455667788))
        self.assertEqual(h, {"host": True, "max_frame": 16384, "nonce": 0x1122334455667788})
        self.assertEqual(ur.parse_hello(ur.hello_body(False, 100, 1))["max_frame"], ur.BASE_FRAME)
        self.assertIsNone(ur.parse_hello(b"\x00" * 5))
        self.assertEqual(ur.parse_ports(ur.ports_body({47773, 56400}, {47772})), ({47773, 56400}, {47772}))
        self.assertEqual(ur.parse_ports(ur.ports_body(set(), set())), (set(), set()))
        self.assertIsNone(ur.parse_ports(b"\x00\x05\x00"))


class ProcNet(unittest.TestCase):
    TCP = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 01004D7F:BA9D 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1 1
   1: 00000000:DC50 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 2 1
   2: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 3 1
   3: 01004D7F:9C41 02004D7F:BA9D 01 00000000:00000000 00:00000000 00000000     0        0 4 1
   4: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 5 1
"""
    UDP = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops
   7: 01004D7F:BA9C 00000000:0000 07 00000000:00000000 00:00000000 00000000     0        0 9 2 0 0
   8: 00000000:BA9E 00000000:0000 07 00000000:00000000 00:00000000 00000000     0        0 9 2 0 0
   9: 00000000:0044 00000000:0000 07 00000000:00000000 00:00000000 00000000     0        0 9 2 0 0
"""

    def test_listeners_on_the_link_address_and_known_wildcards(self):
        if struct.pack("=I", 1) != struct.pack("<I", 1):
            self.skipTest("fixture is little-endian")
        fe = FakeEnv()
        try:
            d = os.path.join(fe.root, "net")
            os.makedirs(d)
            for n, t in (("tcp", self.TCP), ("udp", self.UDP)):
                with open(os.path.join(d, n), "w") as f:
                    f.write(t)
            tcp, udp = ur.local_ports("127.77.0.1", d, wild={56400, 47774})
            self.assertEqual(set(tcp), {47773, 56400})     # ssh (22) on 0.0.0.0, 127.0.0.1:8080 and
            self.assertEqual(set(udp), {47772, 47774})     # the established socket are not mirrored
            self.assertEqual(ur.local_ports("127.77.0.1", os.path.join(fe.root, "nothing")), ({}, {}))
        finally:
            fe.cleanup()

    def test_real_proc_sees_a_real_listener(self):
        s = socket.socket()
        s.bind((A_LOCAL, 0))
        s.listen(1)
        try:
            tcp, _ = ur.local_ports(A_LOCAL)
            self.assertIn(s.getsockname()[1], tcp)
        finally:
            s.close()


# ---------------------------------------------------------------- usbfs
C_HEADER_VALUES = {   # printed by a C program including <linux/usbdevice_fs.h> (x86_64 == arm64; armhf)
    64: {"USBDEVFS_BULK": 3222820098, "USBDEVFS_GETDRIVER": 1090802952, "USBDEVFS_CLAIMINTERFACE": 2147767567,
         "USBDEVFS_RELEASEINTERFACE": 2147767568, "USBDEVFS_IOCTL": 3222295826, "USBDEVFS_CLEAR_HALT": 2147767573,
         "USBDEVFS_DISCONNECT": 21782, "USBDEVFS_CONNECT": 21783, "USBDEVFS_DISCONNECT_CLAIM": 2164806939},
    32: {"USBDEVFS_BULK": 3222295810, "USBDEVFS_GETDRIVER": 1090802952, "USBDEVFS_CLAIMINTERFACE": 2147767567,
         "USBDEVFS_RELEASEINTERFACE": 2147767568, "USBDEVFS_IOCTL": 3222033682, "USBDEVFS_CLEAR_HALT": 2147767573,
         "USBDEVFS_DISCONNECT": 21782, "USBDEVFS_CONNECT": 21783, "USBDEVFS_DISCONNECT_CLAIM": 2164806939},
}


def dev_descriptors(cls=(0xFF, 0x4D, 0x4C), ep_attr=2):
    dev = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x200, 0, 0, 0, 64, ur.VID, ur.PID, 0x100, 1, 2, 3, 1)
    itf = struct.pack("<BBBBBBBBB", 9, 4, 0, 0, 2, cls[0], cls[1], cls[2], 0)
    eps = struct.pack("<BBBBHB", 7, 5, 0x81, ep_attr, 512, 0) + struct.pack("<BBBBHB", 7, 5, 0x02, ep_attr, 512, 0)
    body = itf + eps
    cfg = struct.pack("<BBHBBBBB", 9, 2, 9 + len(body), 1, 1, 0, 0x80, 250)
    return dev + cfg + body


class Usbfs(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.root = os.environ["PT_MULINK_ROOT"]

    def tearDown(self):
        self.fe.cleanup()

    def put(self, rel, data, mode="w"):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, mode) as f:
            f.write(data)

    def device(self, name, bus, dev, vid="1d6b", pid="0110", cls=("ff", "4d", "4c"), ifno="00", ifaces=True):
        d = "sys/bus/usb/devices/" + name
        for k, v in (("idVendor", vid), ("idProduct", pid), ("busnum", bus), ("devnum", dev)):
            self.put("%s/%s" % (d, k), v + "\n")
        if ifaces:
            for k, v in zip(("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol"), cls):
                self.put("%s/%s:1.0/%s" % (d, name, k), v + "\n")
            self.put("%s/%s:1.0/bInterfaceNumber" % (d, name), ifno + "\n")
            for ep in ("81", "02"):
                self.put("%s/%s:1.0/ep_%s/bmAttributes" % (d, name, ep), "02\n")
            self.put("%s/%s:1.0/ep_81/wMaxPacketSize" % (d, name), "0200\n")

    def test_ioctl_numbers_match_the_c_headers(self):
        bits = 64 if struct.calcsize("P") == 8 else 32
        self.assertEqual(usbfs.ioctl_numbers(), C_HEADER_VALUES[bits])

    def test_32bit_layout_matches_armhf(self):
        bulk32, ioctl32 = 16, 12        # 3 x u32 + 4-byte pointer; 2 x int + 4-byte pointer
        self.assertEqual(usbfs._ioc(3, "U", 2, bulk32), C_HEADER_VALUES[32]["USBDEVFS_BULK"])
        self.assertEqual(usbfs._ioc(3, "U", 18, ioctl32), C_HEADER_VALUES[32]["USBDEVFS_IOCTL"])

    def test_parse_descriptors(self):
        d = usbfs.parse_descriptors(dev_descriptors())
        self.assertEqual((d["vid"], d["pid"]), (ur.VID, ur.PID))
        self.assertEqual(d["interfaces"][0]["class"], (0xFF, 0x4D, 0x4C))
        self.assertEqual(d["interfaces"][0]["eps"], {0x81: (2, 512), 0x02: (2, 512)})
        self.assertIsNone(usbfs.parse_descriptors(b"\x09\x02" + bytes(20)))
        self.assertEqual(usbfs.parse_descriptors(dev_descriptors()[:18] + b"\x00\x00")["interfaces"], [])

    def test_find_devices(self):
        self.assertEqual(usbfs.find_devices(ur.VID, ur.PID, ur.IFACE_CLASS), [])
        self.device("1-1", "1", "2", cls=("02", "06", "00"))              # same ids, other class: no
        self.device("1-2", "1", "5", vid="18d1")                           # other vendor: no
        self.device("2-1", "2", "7", ifno="00")
        got = usbfs.find_devices(ur.VID, ur.PID, ur.IFACE_CLASS)
        self.assertEqual([(g["bus"], g["dev"], g["ifno"], g["mps"]) for g in got], [(2, 7, 0, 512)])
        self.assertTrue(got[0]["devnode"].endswith("/dev/bus/usb/002/007"))

    def test_ffs_device_present(self):
        self.assertFalse(ur.ffs_device_present())
        self.device("2-1", "2", "7")
        self.assertTrue(ur.ffs_device_present())

    def test_find_devices_falls_back_to_the_node_descriptors(self):
        self.device("3-1", "3", "4", ifaces=False)
        self.put("dev/bus/usb/003/004", dev_descriptors(), "wb")
        got = usbfs.find_devices(ur.VID, ur.PID, ur.IFACE_CLASS)
        self.assertEqual([(g["bus"], g["dev"], g["ifno"]) for g in got], [(3, 4, 0)])
        self.put("dev/bus/usb/003/004", dev_descriptors(ep_attr=3), "wb")   # interrupt endpoints: no
        self.assertEqual(usbfs.find_devices(ur.VID, ur.PID, ur.IFACE_CLASS), [])

    def fake_ioctl(self, claim_busy=False, driver="foo", dc_supported=True):
        calls = []

        def ioctl(fd, req, arg, mutate=False):
            calls.append(req)
            if req == usbfs.USBDEVFS_CLAIMINTERFACE:
                if claim_busy and usbfs.USBDEVFS_DISCONNECT not in seen and usbfs.USBDEVFS_DISCONNECT_CLAIM not in seen:
                    raise OSError(errno.EBUSY, "busy")
                self.assertEqual(struct.unpack("I", arg)[0], 3)
                return 0
            if req == usbfs.USBDEVFS_GETDRIVER:
                self.assertEqual(arg.interface, 3)
                if not driver:
                    raise OSError(errno.ENODATA, "none")
                arg.driver = driver.encode()
                return 0
            if req == usbfs.USBDEVFS_DISCONNECT_CLAIM:
                if not dc_supported:
                    raise OSError(errno.ENOTTY, "old kernel")
                self.assertEqual((arg.interface, arg.flags, arg.driver), (3, 2, b"usbfs"))
                seen.add(req)
                return 0
            if req == usbfs.USBDEVFS_IOCTL:
                self.assertEqual(arg.ifno, 3)                       # only ever OUR interface
                seen.add(arg.ioctl_code)
                calls.append(("sub", arg.ioctl_code))
                return 0
            return 0
        seen = set()
        return ioctl, calls

    def test_claim_without_a_driver(self):
        ioctl, calls = self.fake_ioctl()
        d = usbfs.UsbfsDevice(-1, 3, ioctl=ioctl)
        d.claim()
        self.assertEqual(calls, [usbfs.USBDEVFS_CLAIMINTERFACE])
        self.assertIsNone(d.detached)
        d.release()
        self.assertEqual(calls[-1], usbfs.USBDEVFS_RELEASEINTERFACE)

    def test_claim_detaches_only_our_interface_and_release_reattaches(self):
        ioctl, calls = self.fake_ioctl(claim_busy=True)
        d = usbfs.UsbfsDevice(-1, 3, ioctl=ioctl)
        d.claim()
        self.assertIn(usbfs.USBDEVFS_DISCONNECT_CLAIM, calls)
        self.assertEqual(d.detached, "foo")
        d.release()
        self.assertIn(("sub", usbfs.USBDEVFS_CONNECT), calls)
        self.assertIsNone(d.detached)

    def test_claim_on_an_old_kernel_uses_disconnect_then_claim(self):
        ioctl, calls = self.fake_ioctl(claim_busy=True, dc_supported=False)
        d = usbfs.UsbfsDevice(-1, 3, ioctl=ioctl)
        d.claim()
        self.assertIn(("sub", usbfs.USBDEVFS_DISCONNECT), calls)
        self.assertEqual(calls[-1], usbfs.USBDEVFS_CLAIMINTERFACE)

    def test_another_usbfs_program_is_not_kicked_out(self):
        ioctl, calls = self.fake_ioctl(claim_busy=True, driver="usbfs")
        d = usbfs.UsbfsDevice(-1, 3, ioctl=ioctl)
        with self.assertRaises(OSError):
            d.claim()
        self.assertNotIn(usbfs.USBDEVFS_DISCONNECT_CLAIM, calls)

    def test_bulk_read_write(self):
        def ioctl(fd, req, arg, mutate=False):
            self.assertEqual(req, usbfs.USBDEVFS_BULK)
            if arg.ep == 0x81:
                ctypes_buf = (usbfs.ctypes.c_char * arg.len).from_address(arg.data)
                ctypes_buf[:3] = b"abc"
                return 3
            self.assertEqual(arg.ep, 0x02)
            self.assertEqual(arg.timeout, 3000)
            return arg.len
        d = usbfs.UsbfsDevice(-1, 0, ioctl=ioctl)
        self.assertEqual(d.read(), b"abc")
        d.write(b"hello")
        for e, want in ((errno.ETIMEDOUT, b""), (errno.ENODEV, None), (errno.EPROTO, None)):
            d.ioctl = mock.Mock(side_effect=OSError(e, "x"))
            self.assertEqual(d.read(), want)
        d.ioctl = mock.Mock(side_effect=OSError(errno.ETIMEDOUT, "x"))
        with self.assertRaises(OSError):                 # a write timeout is never retried
            d.write(b"x")
        self.assertEqual(d.ioctl.call_count, 1)
        d.ioctl = mock.Mock(return_value=2)
        with self.assertRaises(OSError):
            d.write(b"hello")


# ---------------------------------------------------------------- the tunnel, end to end
class Tunnel(unittest.TestCase):
    """Relay A (127.70.0.x) <-> SOCK_SEQPACKET 'bulk pipe' <-> relay B (127.71.0.x)."""

    PERIODS = dict(search_period=0.05, paired_period=0.2, scan_period=0.02)

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.static = free_port()
        self.wire_ab, self.wire_ba = [], []
        self.a_end, self.b_end = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        for s in (self.a_end, self.b_end):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        self.a = self.relay(self.a_end, True, A_LOCAL, A_PEER, self.wire_ab)
        self.b = self.relay(self.b_end, False, B_LOCAL, B_PEER, self.wire_ba)
        self.socks = []
        self.assertTrue(wait_for(lambda: self.a.paired() and self.b.paired(), 5))

    def relay(self, end, host, local, peer, tap=None, **kw):
        args = dict(self.PERIODS, mac=None, local=local, peer=peer, udp_ports=[self.static], wild=(),
                    name="relay-" + ("A" if host else "B"))
        args.update(kw)
        return ur.Relay(seq_reader(end), seq_writer(end, tap), host, **args).start()

    def tearDown(self):
        for s in self.socks:
            try:
                s.close()
            except OSError:
                pass
        for r in (self.a, self.b):
            r.stop()
        for s in (self.a_end, self.b_end):
            s.close()
        self.fe.cleanup()

    def sock(self, kind, addr):
        s = socket.socket(socket.AF_INET, kind)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(addr)
        s.settimeout(5)
        self.socks.append(s)
        return s

    def udp_pair(self):
        """A program on each side; B's port is announced to A."""
        pa, pb = free_port(), free_port()
        ua, ub = self.sock(socket.SOCK_DGRAM, (A_LOCAL, pa)), self.sock(socket.SOCK_DGRAM, (B_LOCAL, pb))
        self.assertTrue(wait_for(lambda: pb in self.a.udp and pa in self.b.udp, 5))
        return ua, ub, pa, pb

    def listener_b(self):
        lb = self.sock(socket.SOCK_STREAM, (B_LOCAL, 0))
        lb.listen(4)
        port = lb.getsockname()[1]
        self.assertTrue(wait_for(lambda: port in self.a.listeners, 5))
        return lb, port

    def connect_a(self, port):
        c = socket.socket()
        c.bind((A_LOCAL, 0))
        c.settimeout(5)
        c.connect((A_PEER, port))
        self.socks.append(c)
        return c

    def test_pairing_and_jumbo_negotiation(self):
        self.assertEqual(self.a.peer_kind(), "relay")
        self.assertEqual(self.b.peer_kind(), "relay")
        self.assertEqual(self.a.peer_mac, self.b.mac)
        self.assertEqual(self.a.eff_max(), ur.JUMBO_FRAME)

    def test_every_record_on_the_wire_is_a_valid_device_link_record(self):
        ua, ub, pa, pb = self.udp_pair()
        ua.sendto(b"q" * 1000, (A_PEER, pb))
        ub.recvfrom(2000)
        for rec in self.wire_ab + self.wire_ba:
            self.assertNotEqual(len(rec) % 64, 0)
            frame = ur.decode_record(rec)
            self.assertIsNotNone(frame)
            if len(frame) <= ur.BASE_FRAME:
                self.assertEqual(mu.decode_record(rec), frame)
            self.assertIsNotNone(ur.parse_frame(frame))

    def test_udp_both_ways_with_ports_and_peer_address_preserved(self):
        ua, ub, pa, pb = self.udp_pair()
        ua.sendto(b"ping", (A_PEER, pb))
        data, frm = ub.recvfrom(100)
        self.assertEqual((data, frm), (b"ping", (B_PEER, pa)))      # from peer_ip, same source port
        ub.sendto(b"pong", frm)
        self.assertEqual(ua.recvfrom(100), (b"pong", (A_PEER, pb)))
        for i in range(50):                                          # a burst, in order
            ua.sendto(b"%03d" % i, (A_PEER, pb))
        self.assertEqual([ub.recvfrom(10)[0] for _ in range(50)], [b"%03d" % i for i in range(50)])

    def test_static_udp_port_works_before_any_announcement(self):
        ua = self.sock(socket.SOCK_DGRAM, (A_LOCAL, 0))
        ub = self.sock(socket.SOCK_DGRAM, (B_LOCAL, self.static))
        ua.sendto(b"beacon", (A_PEER, self.static))                  # sent at once, no wait for PORTS
        self.assertEqual(ub.recvfrom(100)[0], b"beacon")

    def test_reply_to_an_ephemeral_source_port(self):
        ub = self.sock(socket.SOCK_DGRAM, (B_LOCAL, self.static))
        ua = self.sock(socket.SOCK_DGRAM, (A_LOCAL, 0))               # like linkd's probe socket
        ua.sendto(b"probe", (A_PEER, self.static))
        data, frm = ub.recvfrom(100)
        ub.sendto(b"echo", frm)
        self.assertEqual(ua.recvfrom(100), (b"echo", (A_PEER, self.static)))

    def test_oversized_datagram_is_dropped_not_fragmented(self):
        ua, ub, pa, pb = self.udp_pair()
        ua.sendto(b"x" * 20000, (A_PEER, pb))
        ua.sendto(b"after", (A_PEER, pb))
        self.assertEqual(ub.recvfrom(30000)[0], b"after")
        self.assertEqual(self.a.stats["udp_too_big"], 1)

    def test_tcp_connect_accept_sees_peer_ip_and_echo(self):
        lb, port = self.listener_b()
        c = self.connect_a(port)
        s, frm = lb.accept()
        self.socks.append(s)
        self.assertEqual(frm[0], B_PEER)                             # accept() filter on peer_ip holds
        self.assertEqual(frm[1], c.getsockname()[1])                 # source port kept when free
        self.assertEqual(c.getpeername(), (A_PEER, port))
        c.sendall(b"hello")
        self.assertEqual(s.recv(100), b"hello")
        s.sendall(b"world")
        self.assertEqual(c.recv(100), b"world")

    def test_large_transfer_with_flow_control(self):
        lb, port = self.listener_b()
        c = self.connect_a(port)
        s, _ = lb.accept()
        self.socks.append(s)
        blob = os.urandom(4 * 1024 * 1024 + 123)
        t = threading.Thread(target=c.sendall, args=(blob,), daemon=True)
        t.start()
        got = bytearray()
        s.settimeout(20)
        while len(got) < len(blob):
            d = s.recv(65536)
            self.assertTrue(d)
            got += d
        t.join(10)
        self.assertEqual(bytes(got), blob)
        self.assertGreater(self.b.stats["tx_23"], 0)                 # CREDIT messages flowed back

    def test_a_stalled_reader_does_not_block_other_traffic(self):
        lb, port = self.listener_b()
        c = self.connect_a(port)
        s, _ = lb.accept()                                           # B never reads this stream
        self.socks.append(s)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        c.setblocking(False)
        sent = 0
        end = time.monotonic() + 3
        while time.monotonic() < end:
            try:
                sent += c.send(b"z" * 65536)
            except BlockingIOError:
                time.sleep(0.05)
        self.assertLess(sent, 64 * 1024 * 1024)                     # the window stopped the sender
        ua, ub, pa, pb = self.udp_pair()
        ua.sendto(b"still alive", (A_PEER, pb))
        self.assertEqual(ub.recvfrom(100)[0], b"still alive")
        lb2 = self.sock(socket.SOCK_STREAM, (B_LOCAL, 0))
        lb2.listen(1)
        p2 = lb2.getsockname()[1]
        self.assertTrue(wait_for(lambda: p2 in self.a.listeners, 5))
        c2 = self.connect_a(p2)
        s2, _ = lb2.accept()
        self.socks.append(s2)
        c2.sendall(b"second stream")
        self.assertEqual(s2.recv(100), b"second stream")

    def test_many_streams_interleaved(self):
        lb, port = self.listener_b()
        pairs = []
        for i in range(6):
            c = self.connect_a(port)
            s, _ = lb.accept()
            self.socks.append(s)
            pairs.append((c, s))
        for i, (c, s) in enumerate(pairs):
            c.sendall(b"A%d" % i * 1000)
            s.sendall(b"B%d" % i * 1000)
        for i, (c, s) in enumerate(pairs):
            for sock, want in ((s, b"A%d" % i * 1000), (c, b"B%d" % i * 1000)):
                got = b""
                while len(got) < len(want):
                    got += sock.recv(65536)
                self.assertEqual(got, want)

    def test_half_close_and_cleanup(self):
        lb, port = self.listener_b()
        c = self.connect_a(port)
        s, _ = lb.accept()
        self.socks.append(s)
        c.sendall(b"request")
        c.shutdown(socket.SHUT_WR)
        got = b""
        while True:
            d = s.recv(100)
            if not d:
                break
            got += d
        self.assertEqual(got, b"request")                            # EOF reached B
        s.sendall(b"response after FIN")                             # B can still answer
        self.assertEqual(c.recv(100), b"response after FIN")
        s.close()
        self.assertEqual(c.recv(100), b"")
        c.close()
        self.assertTrue(wait_for(lambda: not self.a.streams and not self.b.streams, 5))

    def test_connection_to_a_port_nobody_listens_on_is_refused(self):
        lb, port = self.listener_b()
        lb.close()
        self.assertTrue(wait_for(lambda: port not in self.a.listeners, 5))
        c = socket.socket()
        c.settimeout(5)
        self.socks.append(c)
        with self.assertRaises(ConnectionRefusedError):
            c.connect((A_PEER, port))

    def test_listener_gone_between_announce_and_connect_resets(self):
        lb, port = self.listener_b()
        with mock.patch.object(self.a, "_mirror"):                   # A keeps its stale listener
            lb.close()
            time.sleep(0.2)
            c = self.connect_a(port)
            self.assertTrue(wait_for(lambda: self.b.stats["tcp_connect_fail"] >= 1, 5))
            with self.assertRaises((ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
                c.recv(10) or c.send(b"x") or c.recv(10)
        self.assertTrue(wait_for(lambda: not self.a.streams and not self.b.streams, 5))

    def test_peer_restart_resets_streams(self):
        lb, port = self.listener_b()
        c = self.connect_a(port)
        s, _ = lb.accept()
        self.socks.append(s)
        self.b.stop()
        self.b = self.relay(self.b_end, False, B_LOCAL, B_PEER)    # same cable, new process: new nonce
        self.assertTrue(wait_for(lambda: not self.a.streams, 5))
        with self.assertRaises((ConnectionResetError, ConnectionAbortedError)):
            c.recv(10)
        self.assertTrue(wait_for(lambda: self.a.paired() and port in self.a.listeners, 5))

    def test_usb_gone(self):
        alive = []
        self.b_end.shutdown(socket.SHUT_RDWR)
        self.assertTrue(wait_for(lambda: self.a.dead and self.b.dead, 5))
        alive.append(self.a.link_up())
        self.assertEqual(alive, [False])
        self.assertFalse(self.a.paired())


class PeerKinds(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.x, self.y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)

    def tearDown(self):
        self.x.close()
        self.y.close()
        self.fe.cleanup()

    def test_a_tap_only_device_link_peer_is_recognised(self):
        r = ur.Relay(seq_reader(self.x), seq_writer(self.x), True, local=A_LOCAL, peer=A_PEER, udp_ports=[],
                     wild=(), search_period=0.05).start()
        try:
            with mock.patch.object(ur, "MULINK_ONLY_AFTER", 0.3):
                end = time.monotonic() + 1.0
                while time.monotonic() < end:
                    self.y.send(mu.encode_record(mu.make_beacon("02:00:00:00:00:09")))
                    time.sleep(0.05)
                self.assertEqual(r.peer_kind(), "mulink")
            self.assertFalse(r.paired())
            self.y.settimeout(1)
            frame = ur.decode_record(self.y.recv(70000))
            self.assertTrue(ur.is_relay_hello(frame))                 # what the hook in net_mulink would see
        finally:
            r.stop()

    def test_a_base_frame_peer_never_gets_jumbo_frames(self):
        a = ur.Relay(seq_reader(self.x), seq_writer(self.x), True, local=A_LOCAL, peer=A_PEER, udp_ports=[],
                     wild=(), search_period=0.05, scan_period=0.02).start()
        tap = []
        b = ur.Relay(seq_reader(self.y), seq_writer(self.y, tap), False, local=B_LOCAL, peer=B_PEER, udp_ports=[],
                     wild=(), max_frame=ur.BASE_FRAME, search_period=0.05, scan_period=0.02).start()
        try:
            self.assertTrue(wait_for(lambda: a.paired() and b.paired(), 5))
            self.assertEqual(a.eff_max(), ur.BASE_FRAME)
            lb = socket.socket()
            lb.bind((B_LOCAL, 0))
            lb.listen(1)
            port = lb.getsockname()[1]
            self.assertTrue(wait_for(lambda: port in a.listeners, 5))
            c = socket.create_connection((A_PEER, port), 5)
            s, _ = lb.accept()
            blob = os.urandom(200000)
            c.sendall(blob)
            got = b""
            s.settimeout(5)
            while len(got) < len(blob):
                got += s.recv(65536)
            self.assertEqual(got, blob)
            for sock in (c, s, lb):
                sock.close()
        finally:
            a.stop()
            b.stop()


# ---------------------------------------------------------------- FunctionFS device side
def ffs_event(kind, request=bytes(8)):
    return bytes(request) + bytes([kind, 0, 0, 0])


class DeviceEvents(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.ep0, self.test_end = a.detach(), b
        self.hosts = []
        self.closed = []
        self.sess = ur.DeviceSession(self.ep0, self.open_eps, self.make_relay,
                                     [lambda: self.closed.append("gadget")]).start()

    def make_relay(self, usb_read, usb_write):
        return ur.Relay(usb_read, usb_write, False, local=B_LOCAL, peer=B_PEER, udp_ports=[], wild=(),
                        search_period=0.05, paired_period=0.2)

    def open_eps(self):
        x, y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        host = ur.Relay(seq_reader(y), seq_writer(y), True, local=A_LOCAL, peer=A_PEER, udp_ports=[], wild=(),
                        search_period=0.05, paired_period=0.2).start()
        self.hosts.append((host, y))
        return seq_reader(x), seq_writer(x), [x.close]

    def tearDown(self):
        self.sess.close()
        for h, y in self.hosts:
            h.stop()
            y.close()
        self.test_end.close()
        os.close(self.ep0)
        self.fe.cleanup()

    def send(self, *kinds):
        self.test_end.send(b"".join(ffs_event(k) for k in kinds))

    def test_nothing_before_enable_then_pairs(self):
        time.sleep(0.2)
        self.assertFalse(self.sess.link_up())
        self.assertIsNone(self.sess.relay)
        self.send(ur.FFS_BIND, ur.FFS_ENABLE)                       # several events in one read
        self.assertTrue(wait_for(self.sess.paired, 5))
        self.assertEqual(self.sess.peer_mac, ur.mac_str(self.hosts[0][0].mac))

    def test_disable_stops_and_enable_restarts_keeping_the_peer(self):
        self.send(ur.FFS_ENABLE)
        self.assertTrue(wait_for(self.sess.paired, 5))
        first = self.sess.peer_mac
        self.send(ur.FFS_DISABLE)
        self.assertTrue(wait_for(lambda: not self.sess.link_up(), 5))
        self.assertEqual(self.sess.peer_mac, first)                 # remembered across re-enumeration
        self.send(ur.FFS_SUSPEND, ur.FFS_RESUME)
        self.assertTrue(wait_for(self.sess.paired, 5))
        self.send(ur.FFS_UNBIND)
        self.assertTrue(wait_for(lambda: not self.sess.link_up(), 5))

    def test_setup_requests_get_an_empty_reply(self):
        with mock.patch("os.write") as w, mock.patch("os.read") as r:
            self.sess.handle_event(ffs_event(ur.FFS_SETUP, b"\x80" + bytes(7)))
            self.sess.handle_event(ffs_event(ur.FFS_SETUP, b"\x00" + bytes(7)))
        w.assert_called_once_with(self.ep0, b"")
        r.assert_called_once_with(self.ep0, 0)

    def test_close_runs_the_closers(self):
        self.send(ur.FFS_ENABLE)
        self.assertTrue(wait_for(self.sess.paired, 5))
        self.sess.close()
        self.assertEqual(self.closed, ["gadget"])
        self.assertIsNone(self.sess.relay)


class DeviceStart(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.fe.fake_udc()

    def tearDown(self):
        self.fe.cleanup()

    def test_gadget_without_tap_journaled_and_released(self):
        import net_usb
        ctx = nc.Ctx(nc.Journal())
        real_create = mu.create_gadget

        def create():
            g = real_create()
            with open(os.path.join(g, "max_speed"), "w") as f:     # the kernel provides it
                f.write("super-speed\n")
            return g
        rd, wr = os.pipe()
        with mock.patch("broker.mulink_mount_ffs") as mnt, mock.patch("broker.mulink_modprobe"), \
                mock.patch("broker.mulink_umount_ffs"), mock.patch("net_mulink.open_tap") as tap, \
                mock.patch("net_mulink.create_gadget", side_effect=create), \
                mock.patch("net_mulink.write_ffs_descriptors", return_value=rd) as desc:
            sess = ur.start_device(ctx)
            g = os.path.join(net_usb.gadget_root(), "pixeltether-mulink")
            self.assertTrue(os.path.isdir(os.path.join(g, "functions", "ffs.mulink")))
            with open(os.path.join(g, "max_speed")) as f:
                self.assertEqual(f.read().strip(), "high-speed")
            with open(os.path.join(g, "UDC")) as f:
                self.assertEqual(f.read().strip(), "fake.udc")
            tap.assert_not_called()                                 # no /dev/net/tun anywhere
            mnt.assert_called_once_with(mu.ffs_mount())
            desc.assert_called_once_with(mu.ffs_mount())
            self.assertEqual(ctx.journal.ops[0]["op"], "mulink_ffs")
            sess.close()
            self.assertFalse(os.path.isdir(g))
        os.close(wr)


# ---------------------------------------------------------------- setup() and caps
class FakeSession:
    """What setup() needs from a session: a relay wired to a peer relay over a socket pair."""

    def __init__(self, host):
        self.x, self.y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        me, other = (A_LOCAL, A_PEER), (B_LOCAL, B_PEER)
        self.relay = ur.Relay(seq_reader(self.x), seq_writer(self.x), host, local=me[0], peer=me[1],
                              udp_ports=[], wild=(), search_period=0.05).start()
        self.peer = ur.Relay(seq_reader(self.y), seq_writer(self.y), not host, local=other[0], peer=other[1],
                             udp_ports=[], wild=(), search_period=0.05).start()
        self.closed = False

    peer_mac = property(lambda self: ur.mac_str(self.relay.peer_mac) if self.relay.peer_mac else None)

    def paired(self):
        return self.relay.paired()

    def link_up(self):
        return self.relay.link_up()

    def peer_kind(self):
        return self.relay.peer_kind()

    def close(self):
        self.closed = True
        self.relay.stop()
        self.peer.stop()
        self.x.close()
        self.y.close()


class Setup(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_POLL="0.05", PT_USB_TIMEOUT="5")
        self.sessions = []

    def tearDown(self):
        for s in self.sessions:
            if not s.closed:
                s.close()
        self.fe.cleanup()

    def test_host_side_waits_for_the_device_and_returns_the_relay_link(self):
        sess = FakeSession(True)
        self.sessions.append(sess)
        states = []
        rec = mock.Mock()
        rec.set.side_effect = lambda **kw: states.append(kw.get("state"))
        ctx = nc.Ctx(nc.Journal(), status=rec)
        calls = {"n": 0}

        def start_host(c):
            calls["n"] += 1
            return sess if calls["n"] > 2 else None
        with mock.patch("net_usbrelay.start_host", side_effect=start_host):
            link = ur.setup(ctx, "host")
        self.assertEqual(states[0], "waiting_usb")
        self.assertIn("connecting", states)
        self.assertEqual({k: link[k] for k in ("transport", "role", "iface", "local_ip", "peer_ip", "usb_via")},
                         {"transport": "usb", "role": "host", "iface": None, "local_ip": "127.77.0.1",
                          "peer_ip": "127.77.0.2", "usb_via": "relay"})
        self.assertTrue(link["alive"]())
        self.assertTrue(callable(link["guard"]))
        link["close"]()
        self.assertTrue(sess.closed)

    def test_device_side_is_guest(self):
        sess = FakeSession(False)
        self.sessions.append(sess)
        with mock.patch("net_usbrelay.start_device", return_value=sess):
            link = ur.setup(nc.Ctx(nc.Journal()), "device")
        self.assertEqual((link["role"], link["usb_via"]), ("guest", "relay"))

    def test_host_reopens_after_an_unplug_before_pairing(self):
        dead = mock.Mock(paired=lambda: False, link_up=lambda: False, peer_kind=lambda: None, closed=False)
        good = FakeSession(True)
        self.sessions.append(good)
        seq = [dead, good]
        with mock.patch("net_usbrelay.start_host", side_effect=lambda c: seq.pop(0) if seq else good):
            link = ur.setup(nc.Ctx(nc.Journal()), "host")
        dead.close.assert_called_once()
        self.assertEqual(link["usb_via"], "relay")

    def test_tap_only_peer_is_reported(self):
        tap_only = mock.Mock(paired=lambda: False, link_up=lambda: True, peer_kind=lambda: "mulink", closed=False)
        with mock.patch("net_usbrelay.start_host", return_value=tap_only):
            with self.assertRaises(nc.PTError) as e:
                ur.setup(nc.Ctx(nc.Journal()), "host")
        self.assertEqual((e.exception.key, e.exception.detail), ("msg.usb_peer_tap_only", ur.MULINK_PEER_DETAIL))
        tap_only.close.assert_called_once()

    def test_no_peer_times_out(self):
        with mock.patch("net_usbrelay.start_host", return_value=None), \
                mock.patch.dict(os.environ, {"PT_USB_TIMEOUT": "0.4"}):
            with self.assertRaises(nc.PTError) as e:
                ur.setup(nc.Ctx(nc.Journal()), "host")
        self.assertEqual(e.exception.key, "msg.peer_not_found")

    def test_cancel_closes_the_session(self):
        sess = mock.Mock(paired=lambda: False, link_up=lambda: True, peer_kind=lambda: None, closed=False)
        flag = {"n": 0}

        def cancelled():
            flag["n"] += 1
            return flag["n"] > 3
        with mock.patch("net_usbrelay.start_host", return_value=sess):
            with self.assertRaises(nc.Cancelled):
                ur.setup(nc.Ctx(nc.Journal(), cancelled=cancelled), "host")
        sess.close.assert_called_once()


class Caps(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.root = os.environ["PT_MULINK_ROOT"]

    def tearDown(self):
        self.fe.cleanup()

    def test_nothing_on_an_empty_tree(self):
        with mock.patch("net_mulink._functionfs", return_value=False):
            c = ur.caps()
        self.assertEqual((c["device"], c["host"]), (False, False))
        self.assertTrue({"functionfs", "udc", "usbfs"} <= set(c["missing"]))

    def test_no_tun_needed(self):
        for d in ("dev/bus/usb", "sys/bus/usb/devices"):
            os.makedirs(os.path.join(self.root, d))
        self.fe.fake_udc()
        with mock.patch("net_mulink._functionfs", return_value=True):
            c = ur.caps()
        self.assertFalse(os.path.exists(os.path.join(self.root, "dev/net/tun")))
        self.assertEqual((c["device"], c["host"], c["missing"]), (True, True, []))
        self.assertFalse(mu.caps()["device"])                       # the TAP Device Link could not

    def test_mkdir_probe_finds_lazily_registered_functionfs(self):
        import net_usb
        self.fe.fake_udc()
        with mock.patch("net_mulink._functionfs", return_value=False):
            self.assertFalse(ur.functionfs_capable())
            self.assertTrue(ur.functionfs_capable(probe=True))      # plain dirs: mkdir works in the fake
            self.assertTrue(ur.caps(probe=True)["device"])
        self.assertEqual(os.listdir(net_usb.gadget_root()), [])     # nothing left behind
        with mock.patch("os.mkdir", side_effect=[None, OSError(errno.ENOENT, "no ffs")]), \
                mock.patch("os.rmdir"):
            self.assertFalse(ur.ffs_mkdir_probe())

    def test_never_on_muos(self):
        with mock.patch.dict(os.environ, {"PT_FIRMWARE": "muos"}):
            self.assertEqual(ur.caps()["missing"], ["muos-native"])
            self.assertFalse(ur.usable("host"))
            self.assertFalse(ur.usable("device"))


if __name__ == "__main__":
    unittest.main()
