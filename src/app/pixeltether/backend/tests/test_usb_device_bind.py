"""USB cable, device side: the gadget is bound to the UDC right after the FunctionFS descriptors, without
waiting for VBUS / power_in; a UDC that appears late (role switch) is waited for; a UDC the controller
re-registered is bound again; every step is logged; the host side logs what it sees on the bus; caps count
a UDC hidden by the host / otg role. FAKE TREES ONLY - no device results."""
import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_mulink as mu  # noqa: E402
import net_usb  # noqa: E402
import net_usbrelay as ur  # noqa: E402
from fakes import FakeEnv  # noqa: E402


class LogCapture:
    def __init__(self, case):
        self.lines = []
        p = mock.patch("ptlog.log", side_effect=lambda m, *a, **k: self.lines.append(str(m)))
        p.start()
        case.addCleanup(p.stop)

    def has(self, needle):
        return any(needle in ln for ln in self.lines)


class DeviceBind(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_UDC_WAIT="3", PT_USB_SUMMARY_S="0.2")
        self.addCleanup(self.fe.cleanup)
        self.log = LogCapture(self)

    def start_relay_device(self):
        rd, wr = os.pipe()
        self.addCleanup(os.close, wr)
        pats = [mock.patch("broker.mulink_mount_ffs"), mock.patch("broker.mulink_modprobe"),
                mock.patch("broker.mulink_umount_ffs"),
                mock.patch("net_mulink.write_ffs_descriptors", return_value=rd)]
        for p in pats:
            p.start()
            self.addCleanup(p.stop)
        sess = ur.start_device(nc.Ctx(nc.Journal()))
        self.addCleanup(sess.close)
        return sess, os.path.join(net_usb.gadget_root(), "pixeltether-mulink")

    def udc_of(self, g):
        with open(os.path.join(g, "UDC")) as f:
            return f.read().strip()

    def test_binds_without_any_vbus_or_power_signal_when_the_udc_appears_late(self):
        # no extcon, no power_supply, no regulator (empty sysfs): nothing tells the device side about VBUS.
        # The UDC only shows up 0.4 s after the start (the dwc3 role switch work).
        threading.Timer(0.4, self.fe.fake_udc, kwargs={"state": "not attached"}).start()
        t0 = time.monotonic()
        sess, g = self.start_relay_device()
        self.assertEqual(self.udc_of(g), "fake.udc")
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertTrue(self.log.has("UDC fake.udc appeared"), self.log.lines)
        self.assertTrue(self.log.has("bound to UDC fake.udc"), self.log.lines)
        self.assertTrue(self.log.has("usb device (relay, no TAP)"), self.log.lines)
        self.assertIsNotNone(sess.watch)

    def test_no_udc_at_all_is_a_logged_error_not_a_silent_stall(self):
        with self.assertRaises(nc.PTError) as e, mock.patch.dict(os.environ, {"PT_USB_UDC_WAIT": "0.3"}):
            self.start_relay_device()
        self.assertIn("no UDC listed", e.exception.detail)
        self.assertTrue(self.log.has("no UDC in"), self.log.lines)

    def test_watch_logs_state_changes_events_and_rebinds_a_lost_udc(self):
        self.fe.fake_udc(state="not attached")
        sess, g = self.start_relay_device()
        sess.watch.tick()
        self.assertTrue(self.log.has("UDC fake.udc state not attached, gadget bound to fake.udc"), self.log.lines)
        with open(os.path.join(g, "UDC"), "w") as f:      # the controller re-registered: configfs unbinds us
            f.write("")
        sess.watch.tick()
        self.assertEqual(self.udc_of(g), "fake.udc")
        self.assertTrue(self.log.has("gadget lost its UDC"), self.log.lines)
        with open(os.path.join(self.fe.udc, "fake.udc", "state"), "w") as f:
            f.write("configured")
        sess.watch.tick()
        self.assertTrue(self.log.has("state configured"), self.log.lines)
        sess.handle_event(bytes(8) + bytes([ur.FFS_BIND]) + bytes(3))
        sess.handle_event(bytes(8) + bytes([ur.FFS_SUSPEND]) + bytes(3))
        self.assertTrue(self.log.has("FunctionFS event BIND"), self.log.lines)
        self.assertTrue(self.log.has("FunctionFS event SUSPEND"), self.log.lines)
        time.sleep(0.25)
        sess.watch.tick()
        self.assertTrue((self.log.has("waiting") or self.log.has("negotiating"))
                        and self.log.has("ffs_events=BIND,SUSPEND"), self.log.lines)

    def test_mulink_device_also_binds_at_once(self):
        self.fe.fake_udc()
        rd, wr = os.pipe()
        self.addCleanup(os.close, wr)
        with mock.patch("broker.mulink_mount_ffs"), mock.patch("broker.mulink_modprobe"), \
                mock.patch("broker.mulink_umount_ffs"), mock.patch("net_mulink.open_tap"), \
                mock.patch("net_mulink.write_ffs_descriptors", return_value=rd):
            sess = mu.start_device(nc.Ctx(nc.Journal()))
            self.addCleanup(sess.close)
            self.assertEqual(self.udc_of(os.path.join(net_usb.gadget_root(), "pixeltether-mulink")), "fake.udc")
        self.assertTrue(self.log.has("usb device (mulink, TAP Device Link)"), self.log.lines)


class HostScan(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_SUMMARY_S="0")
        self.addCleanup(self.fe.cleanup)
        self.log = LogCapture(self)
        self.bus = os.path.join(os.environ["PT_SYS_ROOT"], "bus", "usb", "devices")

    def dev(self, name, vid, pid, ifaces=()):
        d = os.path.join(self.bus, name)
        os.makedirs(d)
        for f, v in (("idVendor", vid), ("idProduct", pid)):
            with open(os.path.join(d, f), "w") as fh:
                fh.write(v + "\n")
        for i, (cls, sub) in enumerate(ifaces):
            di = os.path.join(self.bus, "%s:1.%d" % (name, i))
            os.makedirs(di)
            for f, v in (("bInterfaceClass", cls), ("bInterfaceSubClass", sub)):
                with open(os.path.join(di, f), "w") as fh:
                    fh.write(v + "\n")

    def test_scan_lists_devices_ffs_peer_and_cdc_interfaces(self):
        os.makedirs(os.path.join(self.bus, "usb1"))                      # root hub: not counted
        self.dev("1-1", "1d6b", "0110")
        self.dev("2-1", "0bda", "8152", [("02", "06"), ("0a", "00")])
        s = net_usb.usb_bus_summary()
        self.assertEqual(s["devices"], [("1-1", "1d6b:0110"), ("2-1", "0bda:8152")])
        self.assertEqual(s["ffs"], ["1-1"])
        self.assertEqual(s["cdc_net"], ["2-1:1.0(ecm)"])
        net_usb.HostScanLog("host").tick()
        line = [ln for ln in self.log.lines if ln.startswith("usb host:")][-1]
        self.assertIn("2 device(s) on the bus 1-1=1d6b:0110,2-1=0bda:8152", line)
        self.assertIn("FunctionFS 1d6b:0110=1-1", line)
        self.assertIn("CDC ECM/NCM interfaces=2-1:1.0(ecm)", line)

    def test_empty_bus_is_logged_too(self):
        net_usb.HostScanLog("host").tick()
        self.assertTrue(any("0 device(s) on the bus -" in ln for ln in self.log.lines), self.log.lines)


class CapsHiddenUdc(unittest.TestCase):
    """dwc3 / Rockchip: no /sys/class/udc entry while the port is in the host (or otg) role."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)

    def test_no_udc_and_nothing_known_is_missing(self):
        self.assertFalse(net_usb.gadget_possible())
        self.assertIn("udc", ur.caps()["missing"])

    def test_remembered_udc_counts(self):
        self.fe.fake_udc()
        self.assertTrue(net_usb.udc_possible()[0])                       # seen now: remembered
        os.rmdir(os.path.join(self.fe.udc, "fake.udc"))                   # host role: the UDC is hidden
        ok, why = net_usb.udc_possible()
        self.assertTrue(ok)
        self.assertIn("seen earlier: fake.udc", why)
        self.assertTrue(net_usb.gadget_possible())
        self.assertNotIn("udc", ur.caps()["missing"])
        self.assertFalse(net_usb.gadget_capable())                        # binding still needs the real UDC

    def test_bound_dwc3_driver_counts(self):
        d = os.path.join(os.environ["PT_SYS_ROOT"], "bus", "platform", "drivers", "dwc3")
        os.makedirs(d)
        os.symlink("/nonexistent/fcc00000.dwc3", os.path.join(d, "fcc00000.dwc3"))
        ok, why = net_usb.udc_possible()
        self.assertTrue(ok)
        self.assertIn("dwc3", why)


if __name__ == "__main__":
    unittest.main()
