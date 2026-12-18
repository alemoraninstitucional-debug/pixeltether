"""Stale NetworkManager profiles of PixelTether: deleted at the next start; "NetworkManager is not running"
during an undo (shutdown) defers the delete instead of failing. Mocks only."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import broker  # noqa: E402
import net_common as nc  # noqa: E402
from fakes import FakeEnv  # noqa: E402

LIST = ("PixelTether-RG353V-ab12:802-11-wireless:no\n"
        "HomeWifi:802-11-wireless:yes\n"
        "PixelTether-Flip-cd34:802-11-wireless:yes\n"          # autoconnect on: not one we made, left alone
        "Wired connection 1:802-3-ethernet:yes\n")


class NmCleanup(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)

    def test_only_our_autoconnect_off_profiles(self):
        with mock.patch("broker.which", return_value="/usr/bin/nmcli"), \
                mock.patch("broker._exec", return_value=(0, LIST)):
            self.assertEqual(broker.nm_our_profiles(), ["PixelTether-RG353V-ab12"])

    def test_not_running_is_none(self):
        with mock.patch("broker.which", return_value="/usr/bin/nmcli"), \
                mock.patch("broker._exec", return_value=(8, "Error: NetworkManager is not running.")):
            self.assertIsNone(broker.nm_our_profiles())

    def test_cleanup_deletes_and_logs(self):
        logs = []
        with mock.patch("broker.nm_our_profiles", return_value=["PixelTether-RG353V-ab12"]), \
                mock.patch("broker.nm_conn", return_value=(0, "")) as conn:
            done = nc.cleanup_stale_nm_profiles(log=logs.append)
        conn.assert_called_once_with("delete", "PixelTether-RG353V-ab12")
        self.assertEqual(done, ["PixelTether-RG353V-ab12"])
        self.assertIn("deleted stale NetworkManager profile PixelTether-RG353V-ab12", logs[0])

    def test_undo_while_nm_is_down_is_deferred_not_an_error(self):
        with mock.patch("broker.nm_conn", return_value=(8, "Error: NetworkManager is not running.")):
            nc._undo_one_raw({"op": "nm_ap", "ssid": "PixelTether-RG353V-ab12", "prev": None})
        d = nc.read_json(nc.spath("nm_deferred.json"))
        self.assertEqual(d["ssids"], ["PixelTether-RG353V-ab12"])


if __name__ == "__main__":
    unittest.main()
