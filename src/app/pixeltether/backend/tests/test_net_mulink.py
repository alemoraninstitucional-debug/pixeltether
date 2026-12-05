"""muOS Device Link protocol in userspace (net_mulink), against fakes.

UNVERIFIED on real hardware / kernel: /dev/net/tun, FunctionFS (descriptor acceptance, ep0 SETUP
handling), usbfs ioctls, endpoint I/O and unplug behaviour. What is tested here: record framing
(including the 64-byte padding case), beacons, FNV addressing, descriptor bytes, ioctl numbers, the
bridge loop (a fake device and a fake host exchange frames over pipes), device discovery in a fake
sysfs, caps, broker op validation and the setup flow with fake IO ends."""
import errno
import os
import queue
import random
import struct
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import broker  # noqa: E402
import contract  # noqa: E402
import net_common as nc  # noqa: E402
import net_mulink as mu  # noqa: E402
import net_usb  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402

MAC_A, MAC_B = "02:aa:bb:cc:dd:01", "02:aa:bb:cc:dd:02"


class Framing(unittest.TestCase):
    def test_record_layout(self):
        f = bytes(range(60))
        rec = mu.encode_record(f)
        self.assertEqual(rec[:2], struct.pack(">H", 60))
        self.assertEqual(rec[2:], f)

    def test_padding_when_length_plus_two_is_a_multiple_of_64(self):
        for n in (62, 126, 190, 510, 1470):                 # n + 2 = 64, 128, 192, 512, 1472
            rec = mu.encode_record(b"x" * n)
            self.assertEqual(len(rec), n + 3, n)
            self.assertEqual(rec[-1], 0)
        for n in (60, 61, 63, 64, 1514, 1518):
            self.assertEqual(len(mu.encode_record(b"x" * n)), n + 2, n)

    def test_size_limits(self):
        for bad in (b"", b"x" * 1519):
            with self.assertRaises(ValueError):
                mu.encode_record(bad)
        mu.encode_record(b"x" * 1518)

    def test_decode_roundtrip_including_the_padded_sizes(self):
        for n in (1, 60, 62, 63, 126, 510, 1470, 1518):
            f = bytes((i * 7 + n) % 256 for i in range(n))
            self.assertEqual(mu.decode_record(mu.encode_record(f)), f, n)

    def test_decode_rejects_and_ignores_trailing_bytes(self):
        good = mu.encode_record(b"a" * 70)
        self.assertEqual(mu.decode_record(good + b"junk"), b"a" * 70)             # trailing bytes ignored
        for bad in (b"", b"\x00", b"\x00\x00" + b"x" * 10, struct.pack(">H", 1519) + b"x" * 1600,
                    struct.pack(">H", 100) + b"x" * 50):                         # 0, > 1518, len + 2 > received
            self.assertIsNone(mu.decode_record(bad))


STOCK_BEACON = (b"\xff" * 6 + bytes.fromhex("02aabbccdd01") + b"\x88\xb5" + b"MUOSLINK" + b"\x01").ljust(60, b"\x00")


class Beacons(unittest.TestCase):
    def test_byte_exact_stock_beacon(self):
        self.assertEqual(mu.make_beacon(MAC_A), STOCK_BEACON)
        self.assertEqual(len(STOCK_BEACON), 60)

    def test_no_mac_in_the_payload(self):
        b = mu.make_beacon(MAC_A)
        self.assertEqual(b[14:23], b"MUOSLINK\x01")
        self.assertEqual(b[23:], bytes(37))                     # everything after the version is padding
        self.assertNotIn(bytes.fromhex("02aabbccdd01"), b[14:])

    def test_peer_mac_is_the_ethernet_source(self):
        self.assertEqual(mu.parse_beacon(STOCK_BEACON), MAC_A)
        self.assertEqual(mu.parse_beacon(STOCK_BEACON, own_mac=MAC_B), MAC_A)
        self.assertIsNone(mu.parse_beacon(STOCK_BEACON, own_mac=MAC_A))          # our own frame

    def test_accepts_short_and_trailing(self):
        short = STOCK_BEACON[:23]                                # the minimum: 14 + 8 + 1
        self.assertEqual(mu.parse_beacon(short), MAC_A)
        self.assertEqual(mu.parse_beacon(STOCK_BEACON + b"trailing"), MAC_A)
        self.assertIsNone(mu.parse_beacon(STOCK_BEACON[:22]))

    def test_rejects(self):
        for off, val in ((12, b"\x08\x00"), (14, b"MUOSLINX"), (22, b"\x02"), (22, b"\x00")):
            bad = bytearray(STOCK_BEACON)
            bad[off:off + len(val)] = val
            self.assertIsNone(mu.parse_beacon(bytes(bad)), (off, val))
        self.assertIsNone(mu.parse_beacon(b"\x00" * 10))

    def test_a_beacon_record_survives_the_framing(self):
        self.assertEqual(mu.decode_record(mu.encode_record(mu.make_beacon(MAC_A))), STOCK_BEACON)


class Wire(unittest.TestCase):
    def test_descriptor_bytes(self):
        d = mu.descriptors_v2()
        magic, length, flags, nfs, nhs = struct.unpack("<IIIII", d[:20])
        self.assertEqual((magic, length, flags, nfs, nhs), (3, len(d), 3, 3, 3))
        intf = bytes([9, 4, 0, 0, 2, 0xFF, 0x4D, 0x4C, 1])
        fs = intf + bytes([7, 5, 0x81, 2, 0x40, 0x00, 0]) + bytes([7, 5, 0x02, 2, 0x40, 0x00, 0])
        hs = intf + bytes([7, 5, 0x81, 2, 0x00, 0x02, 0]) + bytes([7, 5, 0x02, 2, 0x00, 0x02, 0])
        self.assertEqual(d[20:], fs + hs)

    def test_strings_bytes(self):
        s = mu.strings_blob()
        magic, length, count, langs = struct.unpack("<IIII", s[:16])
        self.assertEqual((magic, length, count, langs), (2, len(s), 1, 1))
        self.assertEqual(struct.unpack("<H", s[16:18])[0], 0x0409)
        self.assertEqual(s[18:], b"PixelTether Device Link\x00")

    @unittest.skipUnless(struct.calcsize("P") == 8, "ioctl layout asserted for 64-bit")
    def test_ioctl_numbers_64bit(self):
        self.assertEqual(mu.USBDEVFS_CLAIMINTERFACE, 0x8004550F)
        self.assertEqual(mu.USBDEVFS_RELEASEINTERFACE, 0x80045510)
        self.assertEqual(mu.USBDEVFS_DISCONNECT, 0x5516)
        self.assertEqual(mu.USBDEVFS_BULK, 0xC0185502)
        self.assertEqual(mu.USBDEVFS_IOCTL, 0xC0105512)
        self.assertEqual(mu.TUNSETIFF, 0x400454CA)

    def test_address_vectors_computed_independently(self):
        # FNV-1a32 over lowMAC||highMAC (6 raw bytes each, memcmp order), % 254 + 1, lower MAC -> .1
        self.assertEqual(contract.fnv1a32(bytes.fromhex("020000000001020000000002")), 0x4BABD2E8)
        self.assertEqual(contract.usb_link_addresses("02:00:00:00:00:01", "02:00:00:00:00:02"),
                         ("169.254.159.1", "169.254.159.2"))
        # byte order matters: 02:a1... < 0e:00... in memcmp order, whatever the argument order
        self.assertEqual(contract.usb_link_addresses("0e:00:00:00:00:01", "02:a1:b2:c3:d4:e5"),
                         ("169.254.50.2", "169.254.50.1"))
        self.assertEqual(contract.usb_link_addresses("02:a1:b2:c3:d4:e5", "0e:00:00:00:00:01"),
                         ("169.254.50.1", "169.254.50.2"))

    def test_tap_mac_rule(self):
        for _ in range(50):
            raw = contract.mac_bytes(mu.random_mac())
            self.assertEqual(raw[0] & 0x03, 0x02)               # locally administered, unicast

    def test_addresses_use_the_shared_fnv_code(self):
        a = contract.usb_link_addresses(MAC_A, MAC_B)
        b = contract.usb_link_addresses(MAC_B, MAC_A)
        self.assertEqual(a, (b[1], b[0]))
        self.assertTrue(a[0].endswith(".1") and a[1].endswith(".2"))      # MAC_A is the lower one


# ---------------------------------------------------------------- loopback: fake device <-> fake host
class FakeTap:
    hwaddr = MAC_A

    def __init__(self):
        self.out = queue.Queue()       # frames the "kernel" wants to send
        self.got = queue.Queue()       # frames delivered to the "kernel"

    def read(self):
        try:
            return self.out.get(timeout=0.05)
        except queue.Empty:
            return b""

    def write(self, frame):
        self.got.put(frame)


def pipe_pair():
    """A SEQPACKET socket pair keeps one write = one message, like one USB transfer: ((a_rd, a_wr), (b_rd, b_wr))."""
    import socket
    x, y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    fx, fy = x.detach(), y.detach()
    return (fx, fx), (fy, fy)


class Loopback(unittest.TestCase):
    dev = host = None
    fds = ()

    def make(self, **kw):
        (ar, aw), (br, bw) = pipe_pair()
        self.fds = [ar, br]
        self.ta, self.tb = FakeTap(), FakeTap()
        kw = dict(dict(search_period=0.05, paired_period=0.1), **kw)
        self.dev = mu.Bridge(mu.fd_reader(ar, 4096, 0.05), mu.fd_writer(aw), self.ta.read, self.ta.write, MAC_A, **kw)
        self.host = mu.Bridge(mu.fd_reader(br, 4096, 0.05), mu.fd_writer(bw), self.tb.read, self.tb.write, MAC_B, **kw)
        self.dev.start()
        self.host.start()

    def tearDown(self):
        for b in (self.dev, self.host):
            if b:
                b.stop()
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass

    def test_beacons_pair_the_sides_and_frames_cross_both_ways(self):
        self.make()
        self.assertTrue(wait_for(lambda: self.dev.alive() and self.host.alive(), 5))
        self.assertEqual((self.dev.peer_mac, self.host.peer_mac), (MAC_B, MAC_A))
        frames = [b"\x01" * 60, b"\x02" * 62, b"\x03" * 126, b"\x04" * 1518, b"\x05" * 510]
        for f in frames:
            self.ta.out.put(f)                  # device -> host
            self.tb.out.put(f[::-1])            # host -> device
        got_b = [self.tb.got.get(timeout=3) for _ in frames]
        got_a = [self.ta.got.get(timeout=3) for _ in frames]
        self.assertEqual(got_b, frames)
        self.assertEqual(got_a, [f[::-1] for f in frames])

    def test_a_new_peer_is_answered_at_once_but_there_is_no_ping_pong(self):
        sent, now = [], [0.0]
        br = mu.Bridge(lambda: b"", lambda d: sent.append(d), lambda: b"", lambda f: None, MAC_B,
                       clock=lambda: now[0], search_period=99, paired_period=99)
        beacon = mu.encode_record(STOCK_BEACON)
        chunks = [beacon, beacon, beacon]
        br.usb_read = lambda: chunks.pop(0) if chunks else None
        br.stopping.clear()
        br._usb_to_tap()                                     # runs until the reader reports "gone"
        replies = [d for d in sent if mu.decode_record(d) and mu.parse_beacon(mu.decode_record(d))]
        self.assertEqual(len(replies), 1)                    # only the first (new) beacon is answered
        self.assertEqual(mu.decode_record(replies[0]), mu.make_beacon(MAC_B))
        self.assertEqual(br.peer_mac, MAC_A)

    def test_a_peer_that_returns_after_the_timeout_is_answered_again(self):
        sent, now = [], [0.0]
        br = mu.Bridge(lambda: b"", lambda d: sent.append(d), lambda: b"", lambda f: None, MAC_B,
                       clock=lambda: now[0], search_period=99, paired_period=99)
        beacon = mu.encode_record(STOCK_BEACON)
        seq = [beacon, "late", beacon]

        def rd():
            if not seq:
                return None
            v = seq.pop(0)
            if v == "late":
                now[0] = 20.0
                return b""
            return v
        br.usb_read = rd
        br._usb_to_tap()
        self.assertEqual(len(sent), 2)

    def test_a_silent_peer_is_waiting_but_the_link_stays_up(self):
        now = [0.0]
        br = mu.Bridge(lambda: b"", lambda d: None, lambda: b"", lambda f: None, MAC_A, clock=lambda: now[0])
        br.peer_seen, br.peer_mac = 0.0, MAC_B
        now[0] = 16.0
        self.assertFalse(br.alive())                          # 15 s without a beacon: back to waiting
        self.assertTrue(br.link_up())                         # ... but nothing is torn down

    def test_frames_that_are_not_records_are_dropped(self):
        self.make()
        os.write(self.fds[0], b"\x00\x00garbage")             # not a record
        self.assertTrue(wait_for(lambda: self.host.bad > 0, 3))
        self.assertTrue(self.tb.got.empty())

    def test_beacons_are_not_forwarded_to_the_tap(self):
        self.make()
        self.assertTrue(wait_for(lambda: self.dev.alive(), 5))
        time.sleep(0.3)
        self.assertTrue(self.ta.got.empty() and self.tb.got.empty())

    def test_both_sides_learn_the_same_addresses(self):
        self.make()
        self.assertTrue(wait_for(lambda: self.dev.alive() and self.host.alive(), 5))
        a = contract.usb_link_addresses(self.dev.mac, self.dev.peer_mac)
        b = contract.usb_link_addresses(self.host.mac, self.host.peer_mac)
        self.assertEqual(a, (b[1], b[0]))

    def test_beacon_period_slows_down_once_paired(self):
        sent = []
        clock = [100.0]
        br = mu.Bridge(lambda: b"", lambda d: sent.append(d), lambda: b"", lambda f: None, MAC_A,
                       clock=lambda: clock[0], search_period=0.05, paired_period=0.5)
        br.peer_seen = clock[0]
        self.assertTrue(br.alive())
        self.assertEqual(br.periods, (0.05, 0.5))

    def test_peer_times_out_after_15_seconds(self):
        now = [0.0]
        br = mu.Bridge(lambda: b"", lambda d: None, lambda: b"", lambda f: None, MAC_A, clock=lambda: now[0])
        self.assertFalse(br.alive())
        br.peer_seen = 0.0
        now[0] = 14.9
        self.assertTrue(br.alive())
        now[0] = 15.1
        self.assertFalse(br.alive())

    def test_usb_gone_marks_the_bridge_dead(self):
        calls = {"n": 0}

        def rd():
            calls["n"] += 1
            return b"" if calls["n"] < 3 else None
        br = mu.Bridge(rd, lambda d: None, lambda: b"", lambda f: None, MAC_A, search_period=0.05).start()
        self.assertTrue(wait_for(lambda: br.dead, 3))
        self.assertFalse(br.alive())
        br.stop()
        self.dev = self.host = br           # for tearDown
        self.fds = []

    def test_relay_frames_mark_a_relay_peer_and_never_reach_the_tap(self):
        import struct
        hello = bytes(6 * [255]) + bytes.fromhex(MAC_B.replace(":", "")) + struct.pack(">H", mu.RELAY_ETHERTYPE) + mu.RELAY_MAGIC + bytes([1, 1]) + bytes(40)
        self.assertTrue(mu.is_relay_frame(hello))
        self.assertFalse(mu.is_relay_frame(hello[:12] + struct.pack(">H", 0x88B5) + hello[14:]))
        feed = [mu.encode_record(hello)]
        tapped = []
        br = mu.Bridge(lambda: feed.pop() if feed else b"", lambda d: None, lambda: b"", tapped.append, MAC_A,
                       search_period=0.05).start()
        self.assertTrue(wait_for(lambda: br.relay_peer, 3))
        self.assertEqual(tapped, [])
        br.stop()
        self.dev = self.host = br           # for tearDown
        self.fds = []


# ---------------------------------------------------------------- host side: discovery and usbfs
class HostSide(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.root = os.environ["PT_MULINK_ROOT"]

    def tearDown(self):
        self.fe.cleanup()

    def put(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def device(self, name, vid, pid, bus, dev, cls=("ff", "4d", "4c"), ifno="00", eps=True):
        d = "sys/bus/usb/devices/" + name
        for k, v in (("idVendor", vid), ("idProduct", pid), ("busnum", bus), ("devnum", dev)):
            self.put("%s/%s" % (d, k), v + "\n")
        for k, v in zip(("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol"), cls):
            self.put("%s/%s:1.0/%s" % (d, name, k), v + "\n")
        self.put("%s/%s:1.0/bInterfaceNumber" % (d, name), ifno + "\n")
        if eps:
            for ep in ("81", "02"):
                self.put("%s/%s:1.0/ep_%s/bmAttributes" % (d, name, ep), "02\n")

    def test_nothing_plugged(self):
        self.assertIsNone(mu.find_host_device())

    def test_finds_the_vendor_interface(self):
        self.device("1-1", "1d6b", "0104", "1", "3")                      # a plain Linux gadget: not ours
        self.device("1-2", "1d6b", "0110", "1", "7", cls=("08", "06", "50"))   # right ids, wrong class
        self.assertIsNone(mu.find_host_device())
        self.device("1-4", "1d6b", "0110", "1", "8", eps=False)           # no bulk endpoints
        self.assertIsNone(mu.find_host_device())
        self.device("1-3", "1d6b", "0110", "2", "9")
        got = mu.find_host_device()
        self.assertEqual({k: got[k] for k in ("bus", "dev", "ifno")}, {"bus": 2, "dev": 9, "ifno": 0})

    def test_devnode_is_only_built_from_numbers_we_found(self):
        self.put("dev/bus/usb/002/009", "")
        self.assertTrue(broker.usb_devnode(2, 9).endswith("/dev/bus/usb/002/009"))
        for bad in (("../..", 1), (1, "9"), (0, 1), (1, 1000), (True, 1), (1, 99)):
            with self.assertRaises(broker.BrokerError, msg=str(bad)):
                broker.usb_devnode(*bad)

    def test_claim_detaches_a_kernel_driver_when_needed(self):
        calls = []

        def ioctl(fd, req, arg=0, mut=True):
            calls.append(req)
            if req == mu.USBDEVFS_CLAIMINTERFACE and calls.count(req) == 1:
                raise OSError(errno.EBUSY, "busy")
            return 0
        with mock.patch("net_mulink.fcntl.ioctl", side_effect=ioctl):
            mu.Usbfs(5, 0).claim()
        self.assertEqual(calls, [mu.USBDEVFS_CLAIMINTERFACE, mu.USBDEVFS_IOCTL, mu.USBDEVFS_CLAIMINTERFACE])

    def test_bulk_read_write_and_error_mapping(self):
        seen = []

        def ioctl(fd, req, arg=0, mut=True):
            seen.append((req, arg.ep))
            return 5
        io = mu.Usbfs(5, 0)
        with mock.patch("net_mulink.fcntl.ioctl", side_effect=ioctl):
            self.assertEqual(len(io.read()), 5)
            io.write(b"hello")
        self.assertEqual(seen, [(mu.USBDEVFS_BULK, 0x81), (mu.USBDEVFS_BULK, 0x02)])
        with mock.patch("net_mulink.fcntl.ioctl", side_effect=OSError(errno.ETIMEDOUT, "t")):
            self.assertEqual(io.read(), b"")                # idle: the timeout loop goes round again
        with mock.patch("net_mulink.fcntl.ioctl", side_effect=OSError(errno.ENODEV, "gone")):
            self.assertIsNone(io.read())                    # unplugged


# ---------------------------------------------------------------- capabilities / device side files
class Caps(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.root = os.environ["PT_MULINK_ROOT"]

    def tearDown(self):
        self.fe.cleanup()

    def touch(self, rel, text=""):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def test_empty_tree_reports_what_is_missing(self):
        self.assertEqual(mu.caps(), {"device": False, "host": False, "missing": ["tun", "udc", "usbfs"]})

    def test_host_needs_tun_and_usbfs(self):
        self.touch("dev/net/tun")
        os.makedirs(os.path.join(self.root, "dev/bus/usb"))
        os.makedirs(os.path.join(self.root, "sys/bus/usb/devices"))
        c = mu.caps()
        self.assertEqual((c["host"], c["device"]), (True, False))
        self.assertEqual(c["missing"], ["udc"])

    def test_device_needs_tun_functionfs_and_a_udc(self):
        self.touch("dev/net/tun")
        self.touch("proc/filesystems", "nodev\tproc\nnodev\tfunctionfs\n")
        self.fe.fake_udc()
        c = mu.caps()
        self.assertEqual((c["device"], c["host"]), (True, False))
        self.assertEqual(c["missing"], ["usbfs"])

    def test_muos_is_never_ours(self):
        with mock.patch.dict(os.environ, {"PT_FIRMWARE": "muos"}):
            self.assertEqual(mu.caps(), {"device": False, "host": False, "missing": ["muos-native"]})

    def test_caps_report_carries_it(self):
        self.assertEqual(set(nc.detect_caps()["usb_mulink"]), {"device", "host", "missing"})


class DeviceSide(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.fe.fake_udc()

    def tearDown(self):
        self.fe.cleanup()

    def test_gadget_is_our_own_with_the_muos_ids(self):
        g = mu.create_gadget()
        self.assertEqual(os.path.basename(g), "pixeltether-mulink")
        self.assertEqual(open(os.path.join(g, "idVendor")).read(), "0x1d6b")
        self.assertEqual(open(os.path.join(g, "idProduct")).read(), "0x0110")
        self.assertTrue(os.path.isdir(os.path.join(g, "functions", "ffs.mulink")))
        self.assertTrue(os.path.islink(os.path.join(g, "configs", "c.1", "ffs.mulink")))
        self.assertNotIn("mulink", os.listdir(os.path.join(self.fe.configfs, "usb_gadget")))     # never the muOS dir

    def test_descriptors_and_strings_go_to_ep0_in_order(self):
        mnt = os.path.join(self.fe.root, "ffs")
        os.makedirs(mnt)
        open(os.path.join(mnt, "ep0"), "w").close()
        fd = mu.write_ffs_descriptors(mnt)
        os.close(fd)
        self.assertEqual(open(os.path.join(mnt, "ep0"), "rb").read(), mu.descriptors_v2() + mu.strings_blob())

    def test_start_device_binds_journals_and_releases(self):
        mnt = mu.ffs_mount()
        os.makedirs(mnt)
        for ep in ("ep0", "ep1", "ep2"):
            open(os.path.join(mnt, ep), "w").close()
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("broker.mulink_mount_ffs"), mock.patch("broker.mulink_modprobe"), \
                mock.patch("broker.mulink_umount_ffs"), mock.patch("net_mulink.open_tap", return_value=FakeTap()):
            sess = mu.start_device(ctx)
        g = os.path.join(net_usb.gadget_root(), "pixeltether-mulink")
        self.assertEqual(open(os.path.join(g, "UDC")).read().strip(), "fake.udc")
        self.assertEqual(open(os.path.join(g, "configs", "c.1", "MaxPower")).read(), "500")
        self.assertEqual(open(os.path.join(g, "strings", "0x409", "manufacturer")).read(), "PixelTether")
        self.assertEqual(open(os.path.join(g, "strings", "0x409", "product")).read(), "PixelTether Device Link")
        self.assertFalse(sess.link_up())                               # nothing flows before ENABLE
        self.assertEqual(ctx.journal.ops[0]["op"], "mulink_ffs")
        sess.stop_ev.set()
        sess.closers[0]()                                              # release_device
        self.assertFalse(os.path.isdir(g))

    def test_our_ecm_gadget_is_released_first(self):
        net_usb.ensure_gadget()
        ecm = os.path.join(net_usb.gadget_root(), "pixeltether")
        self.assertTrue(os.path.isdir(ecm))
        mnt = mu.ffs_mount()
        os.makedirs(mnt)
        for ep in ("ep0", "ep1", "ep2"):
            open(os.path.join(mnt, ep), "w").close()
        with mock.patch("broker.mulink_mount_ffs"), mock.patch("broker.mulink_modprobe"), \
                mock.patch("net_mulink.open_tap", return_value=FakeTap()):
            sess = mu.start_device(nc.Ctx(nc.Journal()))
        sess.stop_ev.set()
        self.assertFalse(os.path.isdir(ecm))

    def test_broker_ops_are_exact(self):
        self.assertTrue({"mulink_modprobe", "mulink_mount_ffs", "mulink_umount_ffs", "usb_devnode"} <= set(broker.OPS))
        for bad in ("/mnt", "/etc", mu.ffs_mount() + "/..", mu.ffs_mount() + "x", "", None):
            with self.assertRaises(broker.BrokerError, msg=str(bad)):
                broker.mulink_mount_ffs(bad)
            with self.assertRaises(broker.BrokerError, msg=str(bad)):
                broker.mulink_umount_ffs(bad)
        with self.assertRaises(broker.BrokerError):
            broker.mulink_modprobe("dwc2")
        with self.assertRaises(broker.BrokerError):
            broker.mulink_modprobe("usb_f_fs; reboot")


def ffs_event(kind, request=bytes(8)):
    return struct.pack("<8sB3x", request, kind)


class FfsEvents(unittest.TestCase):
    """DeviceSession reacting to usb_functionfs_event records on ep0 (fake ep0 = a socket pair)."""

    def setUp(self):
        import socket
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.ep0, self.test_end = a.detach(), b
        self.opened, self.closed = [], []
        self.ep_pair = None
        self.tap = FakeTap()
        self.sess = mu.DeviceSession(self.tap, [], self.ep0, self.open_eps).start()

    def open_eps(self):
        import socket
        x, y = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        fx, fy = x.detach(), y.detach()
        self.ep_pair = fy
        self.opened.append(fx)
        return mu.fd_reader(fx, 4096, 0.05), mu.fd_writer(fx), [lambda: self.closed.append(fx)]

    def tearDown(self):
        self.sess.stop_ev.set()
        self.sess._disable()
        self.test_end.close()

    def send(self, kind, request=bytes(8)):
        self.test_end.send(ffs_event(kind, request))

    def test_nothing_flows_before_enable(self):
        self.assertFalse(self.sess.link_up())
        self.assertIsNone(self.sess.bridge)
        self.assertEqual(self.opened, [])

    def test_enable_starts_the_bridge_and_disable_stops_it(self):
        self.send(mu.FFS_ENABLE)
        self.assertTrue(wait_for(lambda: self.sess.link_up(), 3))
        self.assertEqual(len(self.opened), 1)
        # the first thing on the wire is our beacon
        self.assertTrue(wait_for(lambda: self._rd_beacon(), 3))
        self.send(mu.FFS_DISABLE)
        self.assertTrue(wait_for(lambda: not self.sess.link_up(), 3))
        self.assertTrue(wait_for(lambda: len(self.closed) == 1, 3))
        self.assertIsNone(self.sess.bridge)

    def _rd_beacon(self):
        import select as sel
        if not sel.select([self.ep_pair], [], [], 0.1)[0]:
            return False
        data = os.read(self.ep_pair, 4096)
        fr = mu.decode_record(data)
        return fr is not None and mu.parse_beacon(fr) == self.tap.hwaddr

    def test_suspend_stops_and_resume_restarts(self):
        self.send(mu.FFS_ENABLE)
        self.assertTrue(wait_for(lambda: self.sess.link_up(), 3))
        self.send(mu.FFS_SUSPEND)
        self.assertTrue(wait_for(lambda: not self.sess.link_up(), 3))
        self.send(mu.FFS_RESUME)
        self.assertTrue(wait_for(lambda: self.sess.link_up(), 3))
        self.assertEqual(len(self.opened), 2)

    def test_unbind_stops(self):
        self.send(mu.FFS_ENABLE)
        self.assertTrue(wait_for(lambda: self.sess.link_up(), 3))
        self.send(mu.FFS_UNBIND)
        self.assertTrue(wait_for(lambda: not self.sess.link_up(), 3))

    def test_peer_mac_survives_a_re_enumeration(self):
        self.send(mu.FFS_ENABLE)
        self.assertTrue(wait_for(lambda: self.sess.link_up(), 3))
        os.write(self.ep_pair, mu.encode_record(mu.make_beacon(MAC_B)))
        self.assertTrue(wait_for(lambda: self.sess.peer_mac == MAC_B, 3))
        self.send(mu.FFS_DISABLE)
        self.assertTrue(wait_for(lambda: not self.sess.link_up(), 3))
        self.assertEqual(self.sess.peer_mac, MAC_B)

    def test_setup_requests_are_acknowledged_with_an_empty_reply(self):
        import select as sel
        self.send(mu.FFS_SETUP, bytes([0x80, 6, 0, 1, 0, 0, 8, 0]))             # device-to-host request
        self.assertTrue(sel.select([self.test_end], [], [], 2)[0])              # an empty write came back
        self.assertEqual(self.test_end.recv(10), b"")
        self.send(mu.FFS_SETUP, bytes([0x00, 9, 1, 0, 0, 0, 0, 0]))             # host-to-device, no data
        self.send(mu.FFS_ENABLE)                                                # still alive afterwards
        self.assertTrue(wait_for(lambda: self.sess.link_up(), 3))

    def test_several_events_in_one_read(self):
        self.test_end.send(ffs_event(mu.FFS_BIND) + ffs_event(mu.FFS_ENABLE))
        self.assertTrue(wait_for(lambda: self.sess.link_up(), 3))


# ---------------------------------------------------------------- the whole setup flow with fake ends
class FakePeer:
    """The other console: a Bridge over the far ends of two pipes, with its own fake tap."""

    def __init__(self, mac, rd, wr):
        self.tap = FakeTap()
        self.bridge = mu.Bridge(mu.fd_reader(rd, 4096, 0.05), mu.fd_writer(wr), self.tap.read, self.tap.write, mac,
                                search_period=0.05, paired_period=0.2).start()


class SetupFlow(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_POLL="0.1", PT_USB_TIMEOUT="5")
        os.makedirs(os.path.join(self.fe.sysfs, "usblink0"))
        with open(os.path.join(self.fe.sysfs, "usblink0", "address"), "w") as f:
            f.write(MAC_A + "\n")
        self.fds, self.peers, self.sessions = [], [], []

    def tearDown(self):
        for p in self.peers:
            p.bridge.stop()
        for s in self.sessions:
            s.bridge.stop()
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fe.cleanup()

    def wire(self, our_mac=MAC_A, peer_mac=MAC_B):
        (ar, aw), (br, bw) = pipe_pair()
        self.fds += [ar, aw, br, bw]
        tap = FakeTap()
        bridge = mu.Bridge(mu.fd_reader(ar, 4096, 0.05), mu.fd_writer(aw), tap.read, tap.write, our_mac,
                           search_period=0.05, paired_period=0.2).start()
        sess = mu.Session(mock.Mock(hwaddr=our_mac), [], bridge=bridge)
        self.sessions.append(sess)
        self.peers.append(FakePeer(peer_mac, br, bw))
        return sess, tap

    def test_host_side_pairs_assigns_link_local_and_cleans_up(self):
        sess, tap = self.wire()
        j = nc.Journal()
        ctx = nc.Ctx(j)
        with mock.patch("net_mulink.start_host", return_value=sess):
            link = mu.setup(ctx, "host")
        exp = contract.usb_link_addresses(MAC_A, MAC_B)
        self.assertEqual((link["local_ip"], link["peer_ip"], link["usb_via"], link["iface"], link["transport"]),
                         (exp[0], exp[1], "mulink", "usblink0", "usb"))
        self.assertEqual(link["role"], "host")                       # MAC_A is the lower one -> .1
        self.assertEqual(self.fe.ip_entries(), ["usblink0 %s/24" % exp[0]])
        self.assertTrue(mu.owns_iface("usblink0"))
        self.assertTrue(link["alive"]())
        # records of the session flow to the peer's TAP
        tap.out.put(b"\x07" * 100)
        self.assertEqual(self.peers[0].tap.got.get(timeout=3), b"\x07" * 100)
        link["close"]()
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertFalse(mu.owns_iface("usblink0"))

    def test_link_local_is_refused_on_usblink0_when_we_do_not_own_it(self):
        with self.assertRaises(broker.BrokerError):
            broker.set_ip("usblink0", "169.254.9.1/24")

    def test_waits_with_waiting_usb_until_the_device_shows_up(self):
        sess, _tap = self.wire()
        states = []
        rec = mock.Mock()
        rec.set.side_effect = lambda **kw: states.append(kw.get("state"))
        ctx = nc.Ctx(nc.Journal(), status=rec)
        calls = {"n": 0}

        def start_host(c):
            calls["n"] += 1
            return sess if calls["n"] > 3 else None             # cable plugged on the 4th look
        with mock.patch("net_mulink.start_host", side_effect=start_host):
            link = mu.setup(ctx, "host")
        self.assertEqual(states[0], "waiting_usb")
        self.assertIn("connecting", states)
        self.assertEqual(link["usb_via"], "mulink")

    def test_no_peer_times_out(self):
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("net_mulink.start_host", return_value=None), mock.patch.dict(os.environ, {"PT_USB_TIMEOUT": "0.6"}):
            with self.assertRaises(nc.PTError) as e:
                mu.setup(ctx, "host")
        self.assertEqual(e.exception.key, "msg.peer_not_found")

    def test_usb_setup_prefers_mulink_then_falls_back_to_ecm(self):
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("net_mulink.usable", return_value=True), mock.patch("net_mulink.setup", return_value={"x": 1}) as s, \
                mock.patch("net_usbrelay.ffs_device_present", return_value=True):     # the device is on the port
            self.assertEqual(net_usb.setup(ctx, "host"), {"x": 1})
            self.assertEqual(s.call_args[0][1], "host")
        with mock.patch("net_mulink.usable", return_value=True), mock.patch("net_mulink.setup", return_value={"x": 1}) as s:
            self.fe.fake_udc()
            with mock.patch("net_usb.prepare_receive"),                     mock.patch("net_usb.net_gadget_detail", return_value="no ecm"):     # ECM/NCM would come first
                self.assertEqual(net_usb.setup(ctx, "receive"), {"x": 1})
            self.assertEqual(s.call_args[0][1], "device")
        with mock.patch("net_mulink.usable", return_value=False), mock.patch("net_mulink.setup") as s, \
                mock.patch.dict(os.environ, {"PT_USB_TIMEOUT": "0.5"}):
            with self.assertRaises(nc.PTError):                  # old ECM/NCM path: nothing plugged -> timeout
                net_usb.setup(ctx, "host")
            s.assert_not_called()

    def test_never_used_on_muos(self):
        ctx = nc.Ctx(nc.Journal())
        with mock.patch.dict(os.environ, {"PT_FIRMWARE": "muos"}), mock.patch("net_mulink.setup") as s:
            self.assertFalse(mu.usable("host"))
            try:
                net_usb.setup(ctx, "host")
            except nc.PTError:
                pass
            s.assert_not_called()


if __name__ == "__main__":
    unittest.main()
