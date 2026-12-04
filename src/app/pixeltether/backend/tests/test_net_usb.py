"""USB transport against a fake configfs/UDC/sysfs tree (simulation only; no real gadget)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import contract  # noqa: E402
import net_usb  # noqa: E402
from fakes import FakeEnv  # noqa: E402


class USBTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_TIMEOUT="2")
        self.g = os.path.join(self.fe.configfs, "usb_gadget", "pixeltether")

    def tearDown(self):
        self.fe.cleanup()

    def ctx(self):
        j = nc.Journal()
        return nc.Ctx(j), j

    def test_no_udc_is_unsupported(self):
        self.assertFalse(net_usb.gadget_capable())
        with self.assertRaises(nc.PTError) as cm:
            net_usb.ensure_gadget()
        self.assertEqual(cm.exception.key, "msg.usb_unsupported")

    def test_gadget_created_once_and_kept(self):
        self.fe.fake_udc()
        self.assertTrue(net_usb.gadget_capable())
        ifname, created = net_usb.ensure_gadget()
        self.assertEqual((ifname, created), ("usb0", True))
        self.assertTrue(os.path.islink(os.path.join(self.g, "configs", "c.1", "ncm.usb0")))
        with open(os.path.join(self.g, "UDC")) as f:
            self.assertEqual(f.read().strip(), "fake.udc")
        with open(os.path.join(self.g, "functions", "ncm.usb0", "host_addr")) as f:
            mac = f.read()
        self.assertEqual(int(mac[:2], 16) & 0x03, 0x02)       # locally administered, unicast
        marker = os.path.join(self.g, "marker")
        open(marker, "w").close()
        ifname2, created2 = net_usb.ensure_gadget()
        self.assertEqual((ifname2, created2), ("usb0", False))
        self.assertTrue(os.path.exists(marker), "existing gadget must not be recreated")

    def test_ecm_fallback_when_ncm_missing(self):
        self.fe.fake_udc()
        real = os.makedirs

        def mk(path, *a, **k):
            if str(path).endswith("ncm.usb0"):
                raise OSError("no such function")
            return real(path, *a, **k)

        with mock.patch("net_usb.os.makedirs", side_effect=mk):
            net_usb.ensure_gadget()
        self.assertTrue(os.path.islink(os.path.join(self.g, "configs", "c.1", "ecm.usb0")))

    def test_failed_creation_leaves_nothing(self):
        self.fe.fake_udc()
        with mock.patch("net_usb._bind", side_effect=nc.PTError("msg.usb_busy", "x")):
            with self.assertRaises(nc.PTError) as cm:
                net_usb.ensure_gadget()
        self.assertEqual(cm.exception.key, "msg.usb_busy")
        self.assertFalse(os.path.exists(self.g))

    def test_release_removes_gadget(self):
        self.fe.fake_udc()
        net_usb.ensure_gadget()
        self.assertTrue(net_usb.release_gadget())
        self.assertFalse(os.path.exists(self.g))
        self.assertFalse(net_usb.release_gadget())

    def test_device_side_becomes_guest_and_disconnect_keeps_gadget(self):
        self.fe.fake_udc(state="configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        ctx, j = self.ctx()
        link = net_usb.setup(ctx, "device")
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("usb", "guest", "usb0"))
        exp = contract.usb_link_addresses(contract.peer_mac(net_usb.gadget_host_mac()), net_usb.gadget_host_mac())     # link-local pair from the two MACs
        self.assertEqual((link["local_ip"], link["peer_ip"]), exp)
        me, peer = contract.peer_mac(net_usb.gadget_host_mac()), net_usb.gadget_host_mac()
        want = ".1" if me.lower() < peer.lower() else ".2"             # lower MAC gets .1 (host MAC is random per run)
        self.assertTrue(exp[0].startswith("169.254.") and exp[0].endswith(want), (exp, me, peer))
        self.assertEqual(self.fe.ip_entries(), ["usb0 %s/24" % exp[0]])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertIn("link set dev usb0 down", self.fe.log_text())
        self.assertTrue(os.path.isdir(self.g), "gadget is deliberately kept (H700 freeze note B4)")
        with open(os.path.join(self.g, "UDC")) as f:
            self.assertEqual(f.read().strip(), "fake.udc")

    def test_host_side_detected_by_driver(self):
        drv = os.path.join(self.fe.root, "drivers", "cdc_ncm")
        os.makedirs(drv)
        dev = os.path.join(self.fe.sysfs, "enx0a1b2c3d4e5f", "device")
        os.makedirs(dev)
        os.symlink(drv, os.path.join(dev, "driver"))
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))      # not a USB ethernet
        self.assertEqual(net_usb.find_host_iface(), "enx0a1b2c3d4e5f")
        ctx, j = self.ctx()
        link = net_usb.setup(ctx, "auto")
        self.assertEqual((link["role"], link["local_ip"], link["peer_ip"]), ("host", "192.168.78.1", "192.168.78.2"))
        j.undo_all()
        self.assertEqual(self.fe.ip_entries(), [])

    def test_no_peer_times_out_and_keeps_gadget(self):
        self.fe.fake_udc(state="not attached")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        os.environ["PT_USB_TIMEOUT"] = "1.2"
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_usb.setup(ctx, "device")
        self.assertEqual(cm.exception.key, "msg.peer_not_found")
        self.assertTrue(os.path.isdir(self.g))

    def test_unsupported_when_nothing_available(self):
        ctx, _ = self.ctx()
        with mock.patch("net_usb.host_net_capable", return_value=False):
            with self.assertRaises(nc.PTError) as cm:
                net_usb.setup(ctx, "auto")
        self.assertEqual(cm.exception.key, "msg.usb_unsupported")

    def test_bad_role(self):
        ctx, _ = self.ctx()
        with self.assertRaises(nc.PTError):
            net_usb.setup(ctx, "root")


if __name__ == "__main__":
    unittest.main()
