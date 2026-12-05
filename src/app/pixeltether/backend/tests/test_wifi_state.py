"""Wi-Fi launch baseline (wifi_state), the Diagnostics override, the "ptctl wifi" commands and the
automatic-search SSID (net_wfd call marker). The system is a JSON file (PT_WIFI_FAKE)."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_wfd  # noqa: E402
import ptctl  # noqa: E402
import wifi_state  # noqa: E402
from fakes import FakeEnv  # noqa: E402


class Baseline(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)
        self.sys = os.path.join(self.fe.root, "wifi.json")
        p = mock.patch.dict(os.environ, {"PT_WIFI_FAKE": self.sys})
        p.start()
        self.addCleanup(p.stop)
        self.logs = []

    def system(self, **kw):
        d = {"stack": "nmcli", "radio": True, "network": "home-uuid", "tether": False}
        d.update(kw)
        with open(self.sys, "w") as f:
            json.dump(d, f)

    def now(self):
        with open(self.sys) as f:
            return json.load(f)

    def test_snapshot_then_restore_radio_on_and_network(self):
        self.system()
        wifi_state.snapshot()
        self.system(network=None)                         # Wi-Fi screen: network left
        done = wifi_state.restore(self.logs.append)
        self.assertEqual(done, ["network reconnected"])
        self.assertEqual(self.now()["network"], "home-uuid")
        self.assertTrue(any("launch state" in m for m in self.logs), self.logs)

    def test_radio_off_at_launch_is_off_again(self):
        for stack in ("connman", "nmcli", "iwd", "wpa"):
            self.system(stack=stack, radio=False, network=None)
            wifi_state.snapshot()
            self.system(stack=stack, radio=True, network=None)   # opening Wi-Fi switched it on
            self.assertEqual(wifi_state.restore(self.logs.append), ["radio off"], stack)
            self.assertIs(self.now()["radio"], False)

    def test_users_tethering_comes_back(self):
        self.system(stack="connman", network=None, tether=True)
        wifi_state.snapshot()
        self.system(stack="connman", network=None, tether=False)   # our AP replaced it
        self.assertEqual(wifi_state.restore(self.logs.append), ["tethering on"])
        self.assertIs(self.now()["tether"], True)

    def test_nothing_changed_nothing_done(self):
        self.system()
        wifi_state.snapshot()
        self.assertEqual(wifi_state.restore(self.logs.append), [])
        self.assertTrue(any("nothing to change" in m for m in self.logs))

    def test_diagnostics_choice_becomes_the_baseline(self):
        self.system()
        wifi_state.snapshot()
        wifi_state.set_item("radio", False, self.logs.append)       # Diagnostics: Wi-Fi off
        self.assertIs(self.now()["radio"], False)
        self.assertTrue(any("new baseline" in m for m in self.logs), self.logs)
        self.system(radio=True, network=None)                       # a Wi-Fi link switched it on again
        self.assertEqual(wifi_state.restore(self.logs.append), ["radio off"], "the choice is kept, not the launch state")
        self.assertIn("Diagnostics choices (radio)", self.logs[-1])
        wifi_state.set_item("radio", True, self.logs.append)          # (tethering needs the radio)
        wifi_state.set_item("tether", True, self.logs.append)
        self.system(radio=True, network=None, tether=False)
        self.assertIn("tethering on", wifi_state.restore(self.logs.append))

    def test_snapshot_keeps_the_launch_state_while_a_session_runs(self):
        self.system()
        wifi_state.snapshot()
        nc.Journal(nc.spath(nc.WIFI_PREP)).add("wifi_assoc", tool="nmcli", ref="home-uuid")
        self.system(network=None)
        b = wifi_state.snapshot()
        self.assertEqual(b["state"]["network"], "home-uuid")

    def test_ptctl_wifi_commands(self):
        self.system()
        d, rc = ptctl.cmd_wifi(["baseline"])
        self.assertEqual((rc, d["baseline"]["state"]["radio"]), (0, True))
        d, rc = ptctl.cmd_wifi(["set", "tether", "on"])
        self.assertEqual((rc, d["on"]), (0, True))
        d, rc = ptctl.cmd_wifi(["state"])
        self.assertEqual(d["overrides"], {"tether": True})
        with self.assertRaises(ptctl.Usage):
            ptctl.cmd_wifi(["set", "radio", "maybe"])

    def test_disconnect_restores_the_baseline(self):
        self.system()
        wifi_state.snapshot()
        self.system(network=None)
        d, rc = ptctl.cmd_disconnect([])
        self.assertEqual(rc, 0)
        self.assertEqual(d["wifi"], ["network reconnected"])

    def test_wifi_direct_restore_restores_too(self):
        self.system(radio=False, network=None)
        wifi_state.snapshot()
        self.system(radio=True, network=None)
        d, rc = ptctl.cmd_wifi_direct(["restore"])
        self.assertEqual((rc, d["wifi"]), (0, ["radio off"]))


class CallSsid(unittest.TestCase):
    def test_call_marker_fits_and_parses(self):
        for name in ("blue123-ab12", "violet123-ab12", "console"):
            s = net_wfd.make_ssid(name, "cd34")
            self.assertLessEqual(len(s), 32, s)
            self.assertTrue(net_wfd.SSID_RE.fullmatch(s), s)
            base, call = net_wfd.split_call(s)
            self.assertEqual(call, "cd34")
            self.assertEqual(net_wfd.ssid_of_addr(net_wfd.peer_addr(s)), s)
        s = net_wfd.make_ssid("blue123-ab12", "cd34")
        self.assertEqual((net_wfd.display_name(s), net_wfd.peer_id(s)), ("blue123", "ab12"))
        plain = net_wfd.make_ssid("blue123-ab12")
        self.assertEqual(net_wfd.split_call(plain), (plain, None))
        self.assertEqual(net_wfd.peer_id(plain), "ab12")
        self.assertEqual(net_wfd.make_ssid("blue123-ab12", "bad!"), plain, "invalid ids are not carried")

    def test_scan_reports_id_and_call(self):
        ssids = [net_wfd.make_ssid("blue123-ab12", "cd34"), net_wfd.make_ssid("red456-ef56")]
        with mock.patch.object(net_wfd, "_scan_ssids", return_value=ssids), \
                mock.patch.object(net_wfd, "p2p_available", return_value=False):
            peers = net_wfd.scan()
        got = {p["name"]: (p.get("id") or p.get("mac_tail"), p.get("calling")) for p in peers}
        self.assertEqual(got, {"blue123": ("ab12", "cd34"), "red456": ("ef56", None)})


class AutoArgs(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)

    def test_listen_call_and_connect_flags_reach_linkd(self):
        reqs = []
        with mock.patch.object(ptctl, "start_daemon", side_effect=lambda r: reqs.append(r) or ({"started": True}, 0)), \
                mock.patch.object(ptctl, "stop_stale_session", return_value=None), \
                mock.patch("net_wfd.wifi_direct_mode", return_value="ap"):
            ptctl.cmd_wifi_direct(["listen", "--call", "cd34"])
            ptctl.cmd_wifi_direct(["listen", "--auto"])
            ptctl.cmd_wifi_direct(["connect", "ap:" + net_wfd.make_ssid("blue123-ab12", "cd34"), "--decline"])
            ptctl.cmd_wifi_direct(["connect", "ap:" + net_wfd.make_ssid("blue123-ab12"), "--auto"])
            d, rc = ptctl.cmd_wifi_direct(["listen", "--call", "x y"])
        self.assertEqual(rc, 1)
        self.assertEqual(reqs[0], {"transport": "wifi-direct", "action": "listen", "call": "cd34", "keep_prep": True})
        self.assertEqual(reqs[1], {"transport": "wifi-direct", "action": "listen", "keep_prep": True})
        self.assertTrue(reqs[2]["decline"] and reqs[2]["keep_prep"])
        self.assertEqual((reqs[3].get("keep_prep"), reqs[3].get("decline")), (True, None))


if __name__ == "__main__":
    unittest.main()
