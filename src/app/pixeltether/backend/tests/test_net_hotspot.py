"""Hotspot fallback against fake hostapd/iw/ip and a fake supplicant (simulation only)."""
import json
import os
import stat
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_hotspot  # noqa: E402
from fakes import FakeEnv  # noqa: E402

SSID, PW = "PixelTether-ab12", "abcdefgh23"


class HotspotTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.w = self.fe.fake_wpa("wlan0", modes="AP")
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))

    def tearDown(self):
        self.w.stop()
        self.fe.cleanup()

    def ctx(self):
        j = nc.Journal()
        return nc.Ctx(j), j

    def test_credentials_random_and_valid(self):
        seen = set()
        for _ in range(60):
            ssid, pw = net_hotspot.new_credentials()
            self.assertTrue(ssid.startswith("PixelTether-"))
            self.assertEqual(len(pw), 10)
            self.assertTrue(set(pw) <= set(net_hotspot.ALPHABET))
            seen.add(pw)
        self.assertGreater(len(seen), 55)

    def test_host_with_hostapd_and_full_restore(self):
        ctx, j = self.ctx()
        link = net_hotspot.setup_host(ctx, SSID, PW)
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("hotspot", "host", "ptap0"))
        self.assertEqual(self.fe.ip_entries(), ["ptap0 192.168.77.1/24"])
        log = self.fe.log_text()
        self.assertIn("iw dev wlan0 interface add ptap0 type __ap", log)
        self.assertIn("hostapd -B -P", log)
        creds = os.path.join(self.fe.state, "hotspot.json")
        self.assertEqual(stat.S_IMODE(os.stat(creds).st_mode), 0o600)
        self.assertEqual(json.load(open(creds))["passphrase"], PW)
        conf = os.path.join(self.fe.state, "ap.conf")
        self.assertEqual(stat.S_IMODE(os.stat(conf).st_mode), 0o600)
        self.assertIn("wpa=2", open(conf).read())
        pid = int(open(os.path.join(self.fe.state, "ap.pid")).read())
        self.assertTrue(nc.pid_alive(pid, "hostapd"))
        self.assertTrue(os.path.isdir(os.path.join(self.fe.sysfs, "ptap0")))
        # undo everything
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(nc.pid_alive(pid, "hostapd"))
        for n in ("hotspot.json", "ap.conf", "ap.pid"):
            self.assertFalse(os.path.exists(os.path.join(self.fe.state, n)), n)
        self.assertFalse(os.path.exists(os.path.join(self.fe.sysfs, "ptap0")))
        self.assertEqual(self.fe.ip_entries(), [])

    def test_wpa_supplicant_ap_mode_when_no_hostapd(self):
        os.unlink(os.path.join(self.fe.bin, "hostapd"))
        if nc.which("hostapd"):
            self.skipTest("real hostapd installed")
        ctx, j = self.ctx()
        net_hotspot.setup_host(ctx, SSID, PW)
        conf = open(os.path.join(self.fe.state, "ap.conf")).read()
        self.assertIn("mode=2", conf)
        self.assertIn('ssid="%s"' % SSID, conf)
        self.assertIn("wpa_supplicant -B -i ptap0", self.fe.log_text())
        _, errors = j.undo_all()
        self.assertEqual(errors, [])

    def test_no_concurrent_ap_support_reported(self):
        os.environ["FAKE_IW_ADD_RC"] = "1"
        try:
            ctx, j = self.ctx()
            with self.assertRaises(nc.PTError) as cm:
                net_hotspot.setup_host(ctx, SSID, PW)
            self.assertEqual(cm.exception.key, "msg.softap_unsupported")
            _, errors = j.undo_all()
            self.assertEqual(errors, [])
            self.assertFalse(os.path.exists(os.path.join(self.fe.state, "hotspot.json")))
        finally:
            os.environ.pop("FAKE_IW_ADD_RC", None)

    def test_rejects_weak_or_unsafe_credentials(self):
        ctx, _ = self.ctx()
        for ssid, pw in ((SSID, "short"), (SSID, 'bad"quote12'), ("a b", PW), ("", PW)):
            with self.assertRaises(nc.PTError):
                net_hotspot.setup_host(ctx, ssid, pw)

    def test_guest_join_is_temporary_and_restored(self):
        ctx, j = self.ctx()
        link = net_hotspot.setup_guest(ctx, SSID, PW)
        self.assertEqual((link["role"], link["local_ip"], link["peer_ip"]), ("guest", "192.168.77.2", "192.168.77.1"))
        self.assertEqual(self.w.networks, {0: False, 1: True})   # SELECT_NETWORK disabled the user's network
        self.assertEqual(self.fe.ip_entries(), ["wlan0 192.168.77.2/24"])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.w.networks, {0: True})             # temp network removed, old one back
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertFalse([c for c in self.w.commands if c.startswith("SAVE_CONFIG")], "never saves config")

    def test_scan_finds_only_pixeltether_ssids(self):
        self.assertEqual(net_hotspot.scan_ssids(wait=0.05), [SSID])


if __name__ == "__main__":
    unittest.main()
