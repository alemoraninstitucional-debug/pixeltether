"""contract.py, journal, status file, caps (fakes only)."""
import json
import os
import stat
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import contract  # noqa: E402
import net_common as nc  # noqa: E402
from fakes import FakeEnv  # noqa: E402

FIELDS = {"room_band", "room_band_note", "version", "state", "transport", "role", "iface", "local_ip", "peer_ip", "peer_name", "since",
          "rtt_ms", "jitter_ms", "loss_pct", "rom_share", "message", "daemon_pid", "updated",
          "paired", "pair_code", "profile", "qos", "protection", "pair", "usb_via", "device_name", "usb_power", "usb_warning",
          "usb_attach", "usb_detected", "usb_detect_why", "peer_kind", "usb_hint"}


class ContractTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual((contract.HOST, contract.GUEST), ("192.168.77.1", "192.168.77.2"))
        self.assertEqual((contract.DIAG_PORT, contract.GAMBATTE_PORT, contract.BEACON_PORT,
                          contract.SESSION_PORT, contract.INPUT_PORT), (47771, 56400, 47772, 47773, 47774))

    def test_pair_for_role(self):
        self.assertEqual(contract.pair_for_role("GO"), ("192.168.77.1", "192.168.77.2"))
        self.assertEqual(contract.pair_for_role("client"), ("192.168.77.2", "192.168.77.1"))
        with self.assertRaises(ValueError):
            contract.pair_for_role("x")

    def test_route_conflicts(self):
        r = "default via 192.168.1.1 dev wlan0\n192.168.1.0/24 dev wlan0 src 192.168.1.5\n"
        self.assertFalse(contract.route_conflicts(r, "p2p-wlan0-0"))
        self.assertTrue(contract.route_conflicts(r + "192.168.77.0/24 dev eth0\n", "p2p-wlan0-0"))
        self.assertFalse(contract.route_conflicts("192.168.77.0/24 dev p2p-wlan0-0\n", "p2p-wlan0-0"))
        self.assertTrue(contract.route_conflicts("local 192.168.77.9 dev lo\n", "p2p-wlan0-0"))
        self.assertTrue(contract.route_conflicts("192.168.0.0/16 dev tun0\n", "p2p-wlan0-0"))  # overlaps
        self.assertFalse(contract.route_conflicts("garbage line\n", "x"))

    def test_probe_format(self):
        p = contract.make_probe(7)
        self.assertTrue(contract.is_probe(p))
        self.assertEqual(len(p), 15)
        self.assertFalse(contract.is_probe(b"hello"))


class CommonTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()

    def tearDown(self):
        self.fe.cleanup()

    def test_status_atomic_schema_and_modes(self):
        s = nc.Status()
        s.set(state="searching", transport="lan")
        s.flush(force=True)
        self.assertEqual(stat.S_IMODE(os.stat(self.fe.state).st_mode), 0o755)    # contract section 2
        self.assertEqual(stat.S_IMODE(os.stat(nc.status_path()).st_mode), 0o644)
        d = nc.read_json(nc.status_path())
        self.assertEqual(set(d), FIELDS)
        self.assertEqual((d["state"], d["version"]), ("searching", 1))
        self.assertFalse([n for n in os.listdir(self.fe.state) if ".tmp" in n])

    def test_session_file_0600_atomic_owner_and_removal(self):
        from unittest import mock
        p = nc.session_path()
        self.assertEqual(os.path.dirname(p), os.path.dirname(nc.status_path()))
        nc.ensure_state_dir()
        open(p + ".tmp%d" % os.getpid(), "w").close()            # stale tmp must not break O_EXCL
        sid, key = "0123456789abcdef", "ab" * 32
        with mock.patch("net_common._owner", return_value=(os.getuid(), os.getgid())):
            nc.write_session(sid, key)
        st = os.stat(p)
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid), (0o600, os.getuid(), os.getgid()))
        raw = open(p).read()
        self.assertEqual(raw.count("\n"), 1)
        self.assertEqual(json.loads(raw), {"session_id": sid, "session_key": key})
        self.assertFalse([n for n in os.listdir(os.path.dirname(p)) if ".tmp" in n])
        s = nc.Status()
        s.set(state="connected")
        s.flush(force=True)
        self.assertNotIn(key, open(nc.status_path()).read())
        nc.remove_session()
        self.assertFalse(os.path.exists(p))
        nc.remove_session()                                       # idempotent

    def test_rom_share_flag_reaches_status(self):
        s = nc.Status()
        nc.set_rom_share(True)
        s.flush(force=True)
        self.assertTrue(nc.read_json(nc.status_path())["rom_share"])
        nc.set_rom_share(False)
        s.flush(force=True)
        self.assertFalse(nc.read_json(nc.status_path())["rom_share"])

    def test_journal_lifo_persistence_and_retry_limit(self):
        order = []
        j = nc.Journal()
        a, b = os.path.join(self.fe.root, "a"), os.path.join(self.fe.root, "b")
        open(a, "w").close()
        open(b, "w").close()
        j.add("rm", path=a)
        j.add("rm", path=b)
        j2 = nc.Journal()                      # reloaded from disk (crash recovery)
        self.assertEqual([o["path"] for o in j2.ops], [a, b])
        undone, errors = j2.undo_all()
        self.assertEqual((undone, errors), (["rm", "rm"], []))
        self.assertFalse(os.path.exists(a) or os.path.exists(b))
        self.assertFalse(os.path.exists(nc.spath("journal.json")))
        j3 = nc.Journal()
        j3.add("bogus")
        for _ in range(3):
            _, errors = j3.undo_all()
            self.assertTrue(errors)
        self.assertEqual(j3.ops, [])           # gave up after 3 tries instead of failing forever

    def test_firmware_table_covers_all_ids_and_cites_source(self):
        for fid in ("muos", "arkos", "darkos", "rocknix", "knulli", "amberelec", "unofficialos", "unknown"):
            self.assertIn("src", nc.FIRMWARE[fid])
            self.assertTrue(nc.FIRMWARE[fid]["wpa_dirs"])

    def test_caps(self):
        os.environ["PT_WFD_BACKENDS"] = ""          # no AP fallback either: Wi-Fi Direct really unavailable
        c = nc.detect_caps()
        self.assertEqual(set(c), {"device_name", "root", "sudo", "wifi_p2p", "wifi_direct_mode", "usb_roles", "usb_muos_link", "usb_mulink", "usb_relay", "usb_power", "softap", "usb_gadget", "usb_host_net", "lan", "wifi_adapter", "otg_wifi_dongle", "board",
                                  "firmware", "notes"})
        self.assertFalse(c["wifi_p2p"])
        self.assertEqual(c["wifi_direct_mode"], "none")
        self.assertIn("msg.p2p_unsupported", c["notes"])
        w = self.fe.fake_wpa("p2p-dev-wlan0")
        self.fe.fake_udc()
        route = os.path.join(self.fe.root, "route")
        with open(route, "w") as f:
            f.write("Iface\tDestination\tGateway\tFlags\n" "wlan0\t00000000\t0101A8C0\t0003\n")
        os.environ["PT_PROC_NET_ROUTE"] = route
        try:
            c = nc.detect_caps()
        finally:
            os.environ.pop("PT_PROC_NET_ROUTE")
            os.environ.pop("PT_WFD_BACKENDS", None)
            w.stop()
        self.assertTrue(c["wifi_p2p"])
        self.assertEqual(c["wifi_direct_mode"], "p2p")
        self.assertTrue(c["usb_gadget"])
        self.assertTrue(c["lan"])
        self.assertEqual(c["firmware"], "unknown")

    def test_missing_binary_does_not_raise(self):
        import broker
        self.assertEqual(broker._exec(["definitely-not-a-binary"], root=False)[0], 127)


if __name__ == "__main__":
    unittest.main()
