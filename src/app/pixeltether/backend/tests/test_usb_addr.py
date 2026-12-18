"""Own USB links use link-local 169.254.N.1/.2 derived from the two MACs (FNV-1a32), validated only on
the USB link interface; 192.168.78.x remains the fallback when the MACs cannot be read."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import broker  # noqa: E402
import contract  # noqa: E402
import net_common as nc  # noqa: E402
import net_usb  # noqa: E402
from fakes import FakeEnv  # noqa: E402


def fnv(data):
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) % (1 << 32)
    return h


class Derivation(unittest.TestCase):
    def test_fnv1a32_reference_values(self):
        self.assertEqual(contract.fnv1a32(b""), 0x811C9DC5)
        self.assertEqual(contract.fnv1a32(b"a"), 0xE40C292C)
        self.assertEqual(contract.fnv1a32(b"foobar"), 0xBF9CF968)

    def test_formula_lower_mac_gets_dot_one(self):
        a, b = "02:11:22:33:44:55", "02:11:22:33:44:54"
        n = fnv(bytes.fromhex("021122334454") + bytes.fromhex("021122334455")) % 254 + 1
        self.assertEqual(contract.usb_link_addresses(a, b), ("169.254.%d.2" % n, "169.254.%d.1" % n))
        self.assertEqual(contract.usb_link_addresses(b, a), ("169.254.%d.1" % n, "169.254.%d.2" % n))

    def test_range_and_symmetry(self):
        import random
        rnd = random.Random(7)
        for _ in range(300):
            a = ":".join("%02x" % rnd.randrange(256) for _ in range(6))
            b = ":".join("%02x" % rnd.randrange(256) for _ in range(6))
            if a == b or "00:00:00:00:00:00" in (a, b):
                continue
            x, y = contract.usb_link_addresses(a, b), contract.usb_link_addresses(b, a)
            self.assertEqual(x, (y[1], y[0]))
            n = int(x[0].split(".")[2])
            self.assertTrue(1 <= n <= 254)
            self.assertEqual({x[0].split(".")[3], x[1].split(".")[3]}, {"1", "2"})

    def test_unusable_macs(self):
        for a, b in (("", "02:00:00:00:00:01"), ("zz", "02:00:00:00:00:01"), ("02:00:00:00:00:01", "02:00:00:00:00:01"),
                     ("00:00:00:00:00:00", "02:00:00:00:00:01"), (None, None)):
            self.assertIsNone(contract.usb_link_addresses(a, b))

    def test_peer_mac_is_an_involution(self):
        m = "02:aa:bb:cc:dd:ee"
        self.assertEqual(contract.peer_mac(contract.peer_mac(m)), m)
        self.assertNotEqual(contract.peer_mac(m), m)

    def test_both_ends_agree(self):
        host_addr = "0a:1b:2c:3d:4e:5f"                    # the gadget's host_addr = the host interface MAC
        host = contract.usb_link_addresses(host_addr, contract.peer_mac(host_addr))
        guest = contract.usb_link_addresses(contract.peer_mac(host_addr), host_addr)
        self.assertEqual(host, (guest[1], guest[0]))


class Setup(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_TIMEOUT="2", PT_HOST_NET="1")
        os.makedirs(os.path.join(self.fe.root, "drv", "cdc_ncm"))
        os.symlink(os.path.join(self.fe.root, "drv", "cdc_ncm"), os.path.join(self.fe.root, "drv", "driver"))

    def tearDown(self):
        self.fe.cleanup()

    def host_iface(self, mac="02:11:22:33:44:55"):
        d = os.path.join(self.fe.sysfs, "usb0")
        os.makedirs(d)
        os.symlink(os.path.join(self.fe.root, "drv"), os.path.join(d, "device"))
        if mac:
            with open(os.path.join(d, "address"), "w") as f:
                f.write(mac + "\n")

    def test_host_side_uses_link_local_and_matches_the_gadget_side(self):
        self.host_iface()
        j = nc.Journal()
        link = net_usb.setup(nc.Ctx(j), "host")
        exp = contract.usb_link_addresses("02:11:22:33:44:55", contract.peer_mac("02:11:22:33:44:55"))
        self.assertEqual((link["local_ip"], link["peer_ip"]), exp)
        self.assertEqual(self.fe.ip_entries(), ["usb0 %s/24" % exp[0]])
        # the gadget side computes the mirror image from its own host_addr
        guest = contract.usb_link_addresses(contract.peer_mac("02:11:22:33:44:55"), "02:11:22:33:44:55")
        self.assertEqual(guest, (exp[1], exp[0]))
        j.undo_all()
        self.assertEqual(self.fe.ip_entries(), [])

    def test_unreadable_mac_falls_back_to_192_168_78(self):
        self.host_iface(mac=None)
        link = net_usb.setup(nc.Ctx(nc.Journal()), "host")
        self.assertEqual((link["local_ip"], link["peer_ip"]), ("192.168.78.1", "192.168.78.2"))

    def test_gadget_dev_addr_is_derived_from_host_addr(self):
        self.fe.fake_udc(state="configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        net_usb.ensure_gadget()
        h = net_usb.gadget_host_mac()
        fdir = os.path.join(self.fe.configfs, "usb_gadget", "pixeltether", "functions")
        dev = open(os.path.join(fdir, sorted(os.listdir(fdir))[0], "dev_addr")).read().strip()
        self.assertEqual(dev, contract.peer_mac(h))


class Validators(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        os.makedirs(os.path.join(self.fe.root, "drv", "cdc_ncm"))
        os.symlink(os.path.join(self.fe.root, "drv", "cdc_ncm"), os.path.join(self.fe.root, "drv", "driver"))
        d = os.path.join(self.fe.sysfs, "usb0")
        os.makedirs(d)
        os.symlink(os.path.join(self.fe.root, "drv"), os.path.join(d, "device"))
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))
        os.makedirs(os.path.join(self.fe.sysfs, "eth0"))

    def tearDown(self):
        self.fe.cleanup()

    def test_set_ip_link_local_only_on_the_usb_link_interface(self):
        self.assertEqual(broker.set_ip("usb0", "169.254.9.1/24")[0], 0)
        self.assertEqual(broker.del_ip("usb0", "169.254.9.1/24")[0], 0)
        for iface in ("wlan0", "eth0", "nosuch0"):
            with self.assertRaises(broker.BrokerError, msg=iface):
                broker.set_ip(iface, "169.254.9.1/24")
        for bad in ("169.254.9.0/24", "169.254.9.255/24", "169.254.9.1/16", "169.254.9.1/32", "169.253.9.1/24"):
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.set_ip("usb0", bad)

    def test_v_ipv4_and_default_cidr_stay_narrow(self):
        with self.assertRaises(broker.BrokerError):
            broker.v_ipv4("169.254.9.2")
        with self.assertRaises(broker.BrokerError):
            broker.v_cidr("169.254.9.1/24")
        self.assertEqual(broker.v_cidr("192.168.77.1/24"), "192.168.77.1/24")

    def test_route_validation_only_on_the_usb_link_interface(self):
        with open(self.fe.ip_state, "w") as f:
            f.write("usb0 169.254.9.1/24\n")
        nc.validate_route("usb0", "169.254.9.1", "169.254.9.2")
        for iface in ("wlan0", "eth0"):
            with self.assertRaises(nc.PTError):
                nc.validate_route(iface, "169.254.9.1", "169.254.9.2")

    def test_wifi_subnet_is_unchanged(self):
        self.assertEqual(contract.pair_for_role("host"), (contract.HOST, contract.GUEST))
        self.assertTrue(contract.HOST.startswith("192.168.77."))


if __name__ == "__main__":
    unittest.main()
