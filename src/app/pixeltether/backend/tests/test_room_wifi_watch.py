"""linkd.RoomWifiWatch: a console that left the phone room's Wi-Fi is put back on it (simulation, fake supplicant)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import linkd  # noqa: E402
from fakes import FakeEnv, FakeWpa, wait_for  # noqa: E402

SSID = "DIRECT-PT-V2408A"


class RoomWpa(FakeWpa):
    """STATUS says whether the station is on the room; another program can move it to the home network."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.on = (SSID, 1)              # (ssid, network id) or None while disconnected
        self.selected = []

    def handle(self, cmd, addr):
        if cmd == "STATUS":
            if self.on is None:
                return "wpa_state=DISCONNECTED"
            return "wpa_state=COMPLETED\nid=%d\nssid=%s" % (self.on[1], self.on[0])
        if cmd.startswith("SELECT_NETWORK "):
            self.selected.append(int(cmd.split()[1]))
            self.on = (SSID, int(cmd.split()[1]))
            return "OK"
        return super().handle(cmd, addr)


class StubJournal:
    def __init__(self, ops):
        self.ops = ops


class StubDaemon:
    def __init__(self, ops):
        self.journal = StubJournal(ops)
        self.lines = []

    def log(self, m):
        self.lines.append(m)


class RoomWifiWatchTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.w = RoomWpa(os.path.join(self.fe.wpa, "wlan0"), sysfs=self.fe.sysfs).start()
        self.ops = [{"op": "wifi_orig"}, {"op": "wpa_net", "ctrl": self.w.path, "id": 1, "reenable": [0]}]
        self.link = {"iface": None, "local_ip": None, "extra": {"ssid": SSID, "mode": "hostapd", "kind": "server"}}

    def tearDown(self):
        self.w.stop()
        self.fe.cleanup()

    def test_only_for_the_supplicant_path(self):
        d = StubDaemon(self.ops)
        self.assertIsNone(linkd.RoomWifiWatch.for_link(d, dict(self.link, extra={"ssid": SSID, "mode": "nmcli-ap"})))
        self.assertIsNone(linkd.RoomWifiWatch.for_link(StubDaemon([]), self.link))
        self.assertIsNotNone(linkd.RoomWifiWatch.for_link(d, self.link))

    def test_on_room_does_nothing(self):
        d = StubDaemon(self.ops)
        w = linkd.RoomWifiWatch.for_link(d, self.link)
        for t in range(5):
            w.tick(100.0 + t * 2.1)
        self.assertEqual(self.w.selected, [])
        self.assertEqual(d.lines, [])

    def test_moved_to_home_network_is_put_back_and_logged(self):
        d = StubDaemon(self.ops)
        w = linkd.RoomWifiWatch.for_link(d, self.link)
        w.tick(100.0)
        self.w.on = ("CLARO2_842697", 0)          # another program chose the home network
        w.tick(102.1)
        self.assertEqual(self.w.selected, [1])
        self.assertTrue(any("left the phone room" in l and "ssid=CLARO2_842697" in l and "id=0" in l for l in d.lines), d.lines)
        w.tick(104.2)
        self.assertTrue(any("back on the phone room" in l for l in d.lines), d.lines)
        self.assertEqual(w.losses, 1)

    def test_disconnected_retries_every_4_s(self):
        d = StubDaemon(self.ops)
        w = linkd.RoomWifiWatch.for_link(d, self.link)
        self.w.on = None
        orig = self.w.handle

        def handle(cmd, addr):
            r = orig(cmd, addr)
            if cmd.startswith("SELECT_NETWORK "):
                self.w.on = None             # the room is gone: selecting it does not bring it back
            return r
        self.w.handle = handle
        for t in range(6):
            w.tick(100.0 + t * 2.0)
        self.assertEqual(self.w.selected, [1, 1, 1])     # t=100, 104, 108
        self.assertEqual(sum("left the phone room" in l for l in d.lines), 1)

    def test_supplicant_gone_is_logged_not_fatal(self):
        d = StubDaemon(self.ops)
        w = linkd.RoomWifiWatch.for_link(d, self.link)
        self.w.stop()
        w.tick(100.0)
        self.assertTrue(any("left the phone room" in l for l in d.lines), d.lines)
        self.assertEqual(self.w.selected, [])            # nothing to select through: no command sent
        self.w = RoomWpa(os.path.join(self.fe.wpa, "wlan0b"), sysfs=self.fe.sysfs).start()   # for tearDown


if __name__ == "__main__":
    unittest.main()
