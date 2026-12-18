"""Random device name: format, persistence in the app's own config dir, use in SSID / beacons / CLI."""
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_lan  # noqa: E402
import net_name  # noqa: E402
import net_wfd  # noqa: E402
from fakes import FakeEnv  # noqa: E402
from test_ptctl_cli import call  # noqa: E402


class NameTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))
        with open(os.path.join(self.fe.sysfs, "wlan0", "address"), "w") as f:
            f.write("aa:bb:cc:dd:12:34\n")
        net_name._memo.clear()

    def tearDown(self):
        self.fe.cleanup()

    def conf_file(self):
        return os.path.join(os.environ["PIXELTETHER_CONF_DIR"], "device_name")

    def test_word_lists_and_shape(self):
        self.assertGreaterEqual(len(net_name.COLOURS_AND_FRUITS), 40)
        self.assertGreaterEqual(len(net_name.ANIMALS), 40)
        for w in net_name.WORDS:
            self.assertRegex(w, r"^[a-z]{3,7}$")
        for _ in range(300):
            n = net_name.generate()
            self.assertRegex(n, r"^[a-z]{3,7}[0-9]{2,3}$")
            self.assertLessEqual(len(n), 10)
            self.assertTrue(net_name.valid(n))

    def test_names_are_spread_out(self):
        names = {net_name.generate() for _ in range(500)}
        self.assertGreater(len(names), 480)          # ~79 000 possible names: collisions are rare

    def test_first_run_creates_and_persists_in_the_config_dir(self):
        self.assertFalse(os.path.exists(self.conf_file()))
        n = net_name.device_name()
        self.assertTrue(net_name.valid(n))
        self.assertEqual(open(self.conf_file()).read().strip(), n)
        net_name._memo.clear()
        self.assertEqual(net_name.device_name(), n)       # stable across runs
        self.assertTrue(self.conf_file().startswith(self.fe.root))      # never a firmware path

    def test_invalid_stored_name_is_replaced(self):
        os.makedirs(os.path.dirname(self.conf_file()))
        with open(self.conf_file(), "w") as f:
            f.write("Evil Name; rm -rf /\n")
        n = net_name.device_name()
        self.assertTrue(net_name.valid(n))

    def test_read_only_config_dir_keeps_a_process_name(self):
        with mock.patch("net_name._store", return_value=False):
            n = net_name.device_name()
        self.assertTrue(net_name.valid(n))

    def test_cli_show_and_new(self):
        d, code = call("name", "show")
        self.assertEqual(code, 0)
        n1 = d["device_name"]
        self.assertEqual(call("name", "show")[0]["device_name"], n1)
        d, code = call("name", "new")
        self.assertEqual(code, 0)
        self.assertNotEqual(d["device_name"], n1)
        self.assertEqual(d["previous"], n1)
        self.assertEqual(call("name", "show")[0]["device_name"], d["device_name"])
        self.assertEqual(call("caps")[0]["device_name"], d["device_name"])     # cache dropped
        self.assertEqual(call("status")[0]["device_name"], d["device_name"])

    def test_new_refused_while_a_link_is_up(self):
        n1 = call("name", "show")[0]["device_name"]
        with mock.patch("linkd.daemon_alive", return_value=(True, 123)):
            d, code = call("name", "new")
        self.assertEqual((d["error"], code), ("msg.already_active", 1))
        self.assertEqual(call("name", "show")[0]["device_name"], n1)

    def test_bad_usage(self):
        self.assertEqual(call("name", "frob")[0]["error"], "msg.bad_args")

    def test_caps_and_status_carry_the_name(self):
        n = net_name.device_name()
        self.assertEqual(nc.detect_caps()["device_name"], n)
        self.assertEqual(nc.blank_status()["device_name"], n)

    def test_ssid_host_part_uses_the_name(self):
        n = net_name.device_name()
        sn = net_wfd.short_name("wlan0")
        self.assertEqual(sn, n + "-1234")
        ssid = net_wfd.make_ssid(sn)
        self.assertTrue(ssid.startswith("PixelTether-" + n))
        self.assertTrue(ssid.isascii() and ssid == ssid.strip())
        self.assertEqual(net_wfd.display_name(ssid), n)
        self.assertEqual(net_wfd.mac_tail_of(ssid), "1234")
        self.assertEqual(net_wfd.display_name("PixelTether-Rocknix-1234"), "Rocknix-1234")   # not a device name

    def test_beacons_carry_the_name_and_mac_tail(self):
        n = net_name.device_name()
        b = json.loads(net_lan._beacon("abc", "10.0.0.5", "wlan0").decode())
        self.assertEqual((b["name"], b["mac_tail"]), (n, "1234"))
        p = net_lan._parse(json.dumps(b).encode(), ("10.0.0.7", 1), "other", "10.0.0.9")
        self.assertEqual((p["name"], p["mac_tail"]), (n, "1234"))
        self.assertNotIn("mac_tail", net_lan._beacon("abc", "10.0.0.5").decode())             # no iface: no tail

    def test_strip_mac_tail(self):
        self.assertEqual(net_name.strip_mac_tail("blue123-ab12"), ("blue123", "ab12"))
        self.assertEqual(net_name.strip_mac_tail("blue123"), ("blue123", None))


if __name__ == "__main__":
    unittest.main()
