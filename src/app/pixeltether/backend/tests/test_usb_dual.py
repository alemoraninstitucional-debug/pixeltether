"""Dual-interface USB cable (net_usbdual + the host plan in net_usb), against fakes.

Device: ONE configfs gadget with both FunctionFS functions (Device Link ff/4d/4c + relay ff/4d/52) in
one configuration; the first record the host sends on an interface picks relay / utun / kernel TAP.
Host: every 1d6b:0110 device is logged with its interfaces, and a host WITHOUT TUN picks the relay
interface directly (no probe, no waiting for a device fallback).
UNVERIFIED on hardware: two FunctionFS functions on a real UDC (endpoint budget)."""
import os
import queue
import struct
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_mulink as mu  # noqa: E402
import net_usb  # noqa: E402
import net_usbdual as dual  # noqa: E402
import net_usbrelay as ur  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402


def ffs_event(kind):
    return struct.pack("<8sB3x", bytes(8), kind)


def hello_rec(host=True):
    return ur.encode_record(ur.make_frame(ur.random_mac(), ur.T_HELLO, ur.hello_body(host, 1518, 1)))


def beacon_rec():
    return mu.encode_record(mu.make_beacon("02:00:00:00:00:05"))


class FakeEngine:
    made = []

    def __init__(self, *a, **kw):
        self.args, self.kw = a, kw
        self.peer_mac = "02:00:00:00:00:09"
        self.stopped = False
        FakeEngine.made.append(self)

    def start(self):
        return self

    def stop(self, join=1.0):
        self.stopped = True

    def paired(self):
        return True

    def alive(self):
        return True

    def link_up(self):
        return not self.stopped

    def utun_addresses(self):
        return ("10.0.0.1", "10.0.0.2")


class FakeTap:
    hwaddr = "02:00:00:00:00:0a"

    def __init__(self):
        self.closed = False

    def read(self):
        return b""

    def write(self, b):
        return len(b)

    def close(self):
        self.closed = True


class DeviceGadget(unittest.TestCase):
    """start_device with fake FunctionFS mounts: both functions, one configuration."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.fe.fake_udc()

    def tearDown(self):
        self.fe.cleanup()

    def test_both_functions_in_one_configuration(self):
        for m in (mu.ffs_mount(), dual.relay_mount()):
            os.makedirs(m)
            for ep in ("ep0", "ep1", "ep2"):
                open(os.path.join(m, ep), "w").close()
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("broker.mulink_mount_ffs"), mock.patch("broker.mulink_modprobe"), \
                mock.patch("broker.mulink_umount_ffs"):
            sess = dual.start_device(ctx)
        try:
            g = os.path.join(net_usb.gadget_root(), mu.GADGET)
            self.assertEqual(open(os.path.join(g, "UDC")).read().strip(), "fake.udc")
            self.assertEqual(open(os.path.join(g, "idVendor")).read(), "0x1d6b")
            self.assertEqual(open(os.path.join(g, "idProduct")).read(), "0x0110")
            self.assertEqual(os.listdir(os.path.join(g, "configs")), ["c.1"], "one configuration")
            for fn in ("ffs.mulink", "ffs." + dual.RELAY_FN):
                self.assertTrue(os.path.isdir(os.path.join(g, "functions", fn)), fn)
                self.assertTrue(os.path.islink(os.path.join(g, "configs", "c.1", fn)), fn)
            self.assertEqual(open(os.path.join(mu.ffs_mount(), "ep0"), "rb").read(),
                             mu.descriptors_v2() + mu.strings_blob())
            self.assertEqual(open(os.path.join(dual.relay_mount(), "ep0"), "rb").read(),
                             mu.descriptors_v2(ur.RELAY_IFACE_CLASS) + mu.strings_blob(dual.RELAY_STRING))
            op = ctx.journal.ops[0]
            self.assertEqual((op["op"], op["mnt"], op["mnt2"]), ("mulink_ffs", mu.ffs_mount(), dual.relay_mount()))
            self.assertEqual(sorted(sess.funcs), ["mulink", dual.RELAY_FN])
            self.assertFalse(sess.paired())
            self.assertTrue(sess.link_up(), "waiting for the host is fine")
            self.assertFalse(sess.attached())
        finally:
            sess.close()
        self.assertFalse(os.path.isdir(g), "released on close")


class Choose(unittest.TestCase):
    """The first record on an interface decides; the device never speaks first."""

    def setUp(self):
        FakeEngine.made = []
        self.logs = []
        self.queues = {}
        self.taps = []
        self.p = [mock.patch.object(ur, "Relay", FakeEngine), mock.patch.object(mu, "Bridge", FakeEngine)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for s in getattr(self, "sessions", []):
            s.close()
        for p in self.p:
            p.stop()

    def make(self, tun):
        def eps(name):
            def open_eps():
                q = queue.Queue()
                self.queues[name] = q

                def read():
                    try:
                        item = q.get(timeout=0.05)
                    except queue.Empty:
                        return b""
                    return item
                return read, (lambda b: len(b)), [lambda: q.put(None)]
            return open_eps
        funcs = [dual.Function(n, "/x", -1, eps(n)) for n in ("mulink", dual.RELAY_FN)]

        def tap():
            t = FakeTap()
            self.taps.append(t)
            return t
        s = dual.DualSession(funcs, tun, make_tap=tap, log=self.logs.append)
        self.sessions = getattr(self, "sessions", []) + [s]
        return s

    def enable(self, s, name):
        s.handle_event(s.funcs[name], ffs_event(mu.FFS_ENABLE))
        self.assertTrue(s.attached())

    def test_relay_interface_hello_runs_the_relay(self):
        for tun in (False, True):
            s = self.make(tun)
            self.enable(s, "mulink")
            self.enable(s, dual.RELAY_FN)
            self.assertIsNone(s.kind, "silent until the host talks")
            self.queues[dual.RELAY_FN].put(hello_rec())
            self.assertTrue(wait_for(lambda: s.kind == "relay", 3))
            self.assertIs(s.chosen, s.funcs[dual.RELAY_FN])
            self.assertNotIn("utun", FakeEngine.made[-1].kw)
            self.assertTrue(s.paired())
            self.assertEqual(s.peer_kind(), "relay")
            self.assertTrue(any("relay ff/4d/52" in m and "USB relay" in m for m in self.logs), self.logs)

    def test_device_link_beacons_without_tun_run_utun(self):
        s = self.make(False)
        self.enable(s, "mulink")
        self.enable(s, dual.RELAY_FN)
        self.queues["mulink"].put(beacon_rec())
        self.assertTrue(wait_for(lambda: s.kind == "utun", 3))
        self.assertEqual(FakeEngine.made[-1].kw.get("utun"), "now")
        self.assertEqual(s.utun_addresses(), ("10.0.0.1", "10.0.0.2"))
        self.assertEqual(s.peer_kind(), "utun")
        self.assertTrue(any("Device Link beacon" in m and "utun (no TUN here)" in m and "TUN no" in m
                            for m in self.logs), self.logs)
        self.assertEqual(self.taps, [])

    def test_device_link_beacons_with_tun_run_the_kernel_tap(self):
        s = self.make(True)
        self.enable(s, "mulink")
        self.queues["mulink"].put(beacon_rec())
        self.assertTrue(wait_for(lambda: s.kind == "mulink-tap", 3))
        self.assertEqual(len(self.taps), 1)
        self.assertEqual(s.tap_mac, FakeTap.hwaddr)
        self.assertTrue(s.paired())

    def test_older_relay_host_on_the_device_link_interface(self):
        s = self.make(True)
        self.enable(s, "mulink")
        self.queues["mulink"].put(hello_rec())
        self.assertTrue(wait_for(lambda: s.kind == "relay", 3))
        self.assertIs(s.chosen, s.funcs["mulink"])
        self.assertEqual(self.taps, [], "a relay HELLO never opens the TAP")

    def test_the_other_interface_stays_unused_and_leaving_resets(self):
        s = self.make(False)
        self.enable(s, "mulink")
        self.enable(s, dual.RELAY_FN)
        self.queues[dual.RELAY_FN].put(hello_rec())
        self.assertTrue(wait_for(lambda: s.kind == "relay", 3))
        self.queues["mulink"].put(beacon_rec())                      # traffic on the other one: ignored
        self.assertFalse(wait_for(lambda: s.kind != "relay", 0.5))
        self.assertEqual(len(FakeEngine.made), 1)
        first = FakeEngine.made[0]
        s.handle_event(s.funcs[dual.RELAY_FN], ffs_event(mu.FFS_DISABLE))   # the host left (unplug)
        self.assertIsNone(s.kind)
        self.assertTrue(first.stopped)
        self.assertTrue(any("left the relay ff/4d/52 interface" in m for m in self.logs), self.logs)
        self.enable(s, dual.RELAY_FN)                                 # plugged again: decides again
        self.queues[dual.RELAY_FN].put(hello_rec())
        self.assertTrue(wait_for(lambda: s.kind == "relay", 3))
        self.assertEqual(len(FakeEngine.made), 2)


class HostPicks(unittest.TestCase):
    """The host logs every 1d6b:0110 device with its interfaces and decides from them."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.root = os.environ["PT_MULINK_ROOT"]

    def tearDown(self):
        self.fe.cleanup()

    def put(self, rel, data):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(data)

    def device(self, name="1-1", classes=(("ff", "4d", "4c"), ("ff", "4d", "52"))):
        d = "sys/bus/usb/devices/" + name
        for k, v in (("idVendor", "1d6b"), ("idProduct", "0110"), ("busnum", "1"), ("devnum", "4")):
            self.put("%s/%s" % (d, k), v + "\n")
        for n, cls in enumerate(classes):
            i = "%s/%s:1.%d" % (d, name, n)
            for k, v in zip(("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol"), cls):
                self.put("%s/%s" % (i, k), v + "\n")
            self.put("%s/bInterfaceNumber" % i, "%02x\n" % n)
            for ep in ("%02x" % (0x81 + n), "%02x" % (0x01 + n)):
                self.put("%s/ep_%s/bmAttributes" % (i, ep), "02\n")

    def plan(self, kinds, probe=None):
        logs = []
        side = AssertionError("must not listen first") if probe is None else None
        with mock.patch("net_usbrelay.probe_device", side_effect=side, return_value=probe), \
                mock.patch("ptlog.log", side_effect=logs.append):
            return net_usb._host_plan(kinds), logs

    def test_host_without_tun_picks_the_relay_interface(self):
        self.device()
        plan, logs = self.plan(["relay"])
        self.assertEqual(plan, ["relay"])
        line = [m for m in logs if "1d6b:0110" in m]
        self.assertEqual(len(line), 1, logs)
        self.assertIn("if0 ff/4d/4c Device Link eps 81/01", line[0])
        self.assertIn("if1 ff/4d/52 PixelTether relay eps 82/02", line[0])
        self.assertTrue(any("transport decision" in m and "relay interface" in m and "TUN no" in m
                            and m.endswith("-> relay") for m in logs), logs)

    def test_host_with_tun_also_prefers_the_relay_interface(self):
        self.device()
        plan, logs = self.plan(["mulink", "relay"])
        self.assertEqual(plan, ["relay"])
        self.assertTrue(any("TUN yes" in m for m in logs), logs)

    def test_stock_device_link_device_is_listened_to(self):
        self.device(classes=(("ff", "4d", "4c"),))
        plan, logs = self.plan(["relay"], probe="mulink")
        self.assertEqual(plan, ["utun"], "no TUN: userspace stack, not a wait for a device fallback")
        self.assertTrue(any("Device Link interface only" in m for m in logs), logs)

    def test_relay_only_device_without_usbfs_is_reported(self):
        self.device(classes=(("ff", "4d", "52"),))
        plan, logs = self.plan(["mulink"])
        self.assertEqual(plan, [])
        self.assertTrue(any("relay cannot run here" in m for m in logs), logs)

    def test_every_link_device_is_logged_and_none_means_listen(self):
        self.device("1-1")
        self.device("2-1", classes=(("02", "06", "00"),))
        plan, logs = self.plan(["relay"])
        self.assertEqual(plan, ["relay"])
        self.assertEqual(sum("1d6b:0110" in m for m in logs), 2, logs)
        self.assertEqual(net_usb.host_iface_plan(["relay"], set())[0], None)
        self.assertEqual(net_usb.host_iface_plan(["relay"], {(2, 6, 0)})[0], [])



class TypecDiagnostics(unittest.TestCase):
    """`ptctl diag full` / the USB probe show the Type-C roles read-only."""

    def test_typec_lines(self):
        import tempfile
        import usbprobe
        root = tempfile.mkdtemp(prefix="pttc")
        base = os.path.join(root, "class", "typec")
        os.makedirs(os.path.join(base, "port0"))
        os.makedirs(os.path.join(base, "port0-partner"))
        for k, v in (("data_role", "[host] device"), ("power_role", "[source] sink"), ("port_type", "dual")):
            with open(os.path.join(base, "port0", k), "w") as f:
                f.write(v + chr(10))
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_SYS_ROOT": root}):
            self.assertEqual(usbprobe.typec_lines(),
                             ["port0: data_role=[host] device power_role=[source] sink port_type=dual partner=yes"])
        import shutil
        shutil.rmtree(root)

if __name__ == "__main__":
    unittest.main()
