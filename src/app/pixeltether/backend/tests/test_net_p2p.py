"""Wi-Fi Direct transport against a FAKE wpa_supplicant socket and fake ip/iw (simulation only)."""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_p2p  # noqa: E402
from fakes import FakeEnv  # noqa: E402

PEER = "02:00:00:00:00:02"
SURVEY = """Survey data from wlan0
\tfrequency:\t\t\t5180 MHz
\tchannel active time:\t\t1000 ms
\tchannel busy time:\t\t800 ms
Survey data from wlan0
\tfrequency:\t\t\t5745 MHz
\tchannel active time:\t\t1000 ms
\tchannel busy time:\t\t100 ms
Survey data from wlan0
\tfrequency:\t\t\t5260 MHz
\tchannel active time:\t\t1000 ms
\tchannel busy time:\t\t0 ms
"""


class P2PTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.fakes = []

    def tearDown(self):
        for f in self.fakes:
            f.stop()
        self.fe.cleanup()

    def wpa(self, **kw):
        f = self.fe.fake_wpa(**kw)
        self.fakes.append(f)
        return f

    def ctx(self, cancelled=None):
        j = nc.Journal()
        return nc.Ctx(j, cancelled=cancelled), j

    def test_scan_lists_only_pixeltether_and_restores_name(self):
        w = self.wpa()
        peers = net_p2p.scan(duration=2)
        self.assertEqual(peers, [{"addr": PEER, "name": "PixelTether-000002"}])
        self.assertEqual(w.device_name, "original-name")
        self.assertTrue(any(c.startswith("SET device_name PixelTether-") for c in w.commands))

    def test_connect_as_group_owner_and_full_restore(self):
        w = self.wpa()
        ctx, j = self.ctx()
        link = net_p2p.setup_connect(ctx, PEER)
        self.assertEqual((link["transport"], link["role"]), ("wifi-direct", "host"))
        self.assertEqual((link["local_ip"], link["peer_ip"]), ("192.168.77.1", "192.168.77.2"))
        self.assertEqual(link["peer_name"], "PixelTether-000002")
        self.assertEqual(self.fe.ip_entries(), ["p2p-wlan0-0 192.168.77.1/24"])
        self.assertEqual(w.device_name, "original-name")  # restored right after the group formed
        connects = [c for c in w.commands if c.startswith("P2P_CONNECT")]
        self.assertIn("go_intent=10", connects[0])
        self.assertIn("freq=5180", connects[0])           # no survey -> default non-DFS channel
        # simulate the name being changed again and group present, then disconnect
        undone, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(w.removed_groups, ["p2p-wlan0-0"])
        self.assertEqual(w.device_name, "original-name")
        self.assertEqual(nc.Journal().ops, [])

    def test_guest_role_gets_dot_two(self):
        self.wpa(role="client")
        ctx, j = self.ctx()
        link = net_p2p.setup_connect(ctx, PEER)
        self.assertEqual((link["role"], link["local_ip"], link["peer_ip"]), ("guest", "192.168.77.2", "192.168.77.1"))
        j.undo_all()

    def test_prefers_least_busy_non_dfs_5ghz(self):
        w = self.wpa(name="wlan0")
        with open(self.fe.survey, "w") as f:
            f.write(SURVEY)
        self.assertEqual(net_p2p.preferred_frequency(os.path.join(self.fe.wpa, "wlan0")), 5745)  # 5260 is DFS
        ctx, j = self.ctx()
        net_p2p.setup_connect(ctx, PEER)
        self.assertIn("freq=5745", [c for c in w.commands if c.startswith("P2P_CONNECT")][0])
        j.undo_all()

    def test_falls_back_when_survey_unavailable(self):
        self.wpa(name="wlan0")
        self.assertEqual(net_p2p.preferred_frequency(os.path.join(self.fe.wpa, "wlan0")), 5180)

    def test_listen_accepts_incoming_request(self):
        w = self.wpa(role="client")
        os.environ["PT_LISTEN_TIMEOUT"] = "10"
        threading.Timer(1.0, lambda: w.inject("P2P-PROV-DISC-PBC-REQ %s name='x'" % PEER)).start()
        ctx, j = self.ctx()
        link = net_p2p.setup_listen(ctx)
        self.assertEqual(link["role"], "guest")
        self.assertTrue(any(c.startswith("P2P_CONNECT %s pbc auth" % PEER) for c in w.commands))
        self.assertTrue(any(c.startswith("SET device_name PixelTether-") for c in w.commands))
        j.undo_all()
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(w.device_name, "original-name")

    def test_group_formation_timeout_restores(self):
        w = self.wpa(form_group=False)
        os.environ["PT_P2P_TIMEOUT"] = "1.2"
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_p2p.setup_connect(ctx, PEER)
        self.assertEqual(cm.exception.key, "msg.group_failed")
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(w.device_name, "original-name")
        self.assertEqual(self.fe.ip_entries(), [])

    def test_no_p2p_capable_supplicant(self):
        self.wpa(modes="AP")
        ctx, _ = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_p2p.setup_connect(ctx, PEER)
        self.assertEqual(cm.exception.key, "msg.p2p_unsupported")

    def test_cancel_during_wait(self):
        w = self.wpa(form_group=False)
        os.environ["PT_P2P_TIMEOUT"] = "30"
        flag = {"c": False}
        threading.Timer(0.8, lambda: flag.update(c=True)).start()
        ctx, j = self.ctx(cancelled=lambda: flag["c"])
        with self.assertRaises(nc.Cancelled):
            net_p2p.setup_connect(ctx, PEER)
        j.undo_all()
        self.assertEqual(w.device_name, "original-name")

    def test_route_conflict_refuses_and_cleans(self):
        w = self.wpa()
        with open(self.fe.routes, "w") as f:
            f.write("192.168.77.0/24 dev eth0 proto kernel scope link src 192.168.77.50\n")
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_p2p.setup_connect(ctx, PEER)
        self.assertEqual(cm.exception.key, "msg.route_conflict")
        self.assertEqual(self.fe.ip_entries(), [])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(w.removed_groups, ["p2p-wlan0-0"])

    def test_refuses_when_driver_reuses_station_interface(self):
        w = self.wpa(group_iface="wlan0")
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_p2p.setup_connect(ctx, PEER)
        self.assertEqual(cm.exception.key, "msg.p2p_unsupported")
        j.undo_all()
        self.assertEqual(self.fe.ip_entries(), [])

    def test_bad_address_rejected(self):
        self.wpa()
        ctx, _ = self.ctx()
        with self.assertRaises(nc.PTError):
            net_p2p.setup_connect(ctx, "not-a-mac; rm -rf /")


if __name__ == "__main__":
    unittest.main()
