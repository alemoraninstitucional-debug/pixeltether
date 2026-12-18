"""LAN transport: two linkd instances discover each other by beacon on loopback addresses."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_lan  # noqa: E402
from fakes import FakeEnv, free_port, read_status_of, spawn_linkd, wait_for  # noqa: E402
import signal  # noqa: E402


class LanParseTests(unittest.TestCase):
    def test_parse_beacon(self):
        good = json.dumps({"app": "pixeltether", "v": "0.6", "name": "RG34XX", "nonce": "abc", "ip": "10.0.0.5"}).encode()
        p = net_lan._parse(good, ("10.0.0.5", 47772), "mine", "10.0.0.9")
        self.assertEqual((p["ip"], p["name"], p["nonce"]), ("10.0.0.5", "RG34XX", "abc"))
        self.assertIsNone(net_lan._parse(good, ("10.0.0.5", 1), "abc", "10.0.0.9"))      # own nonce
        self.assertIsNone(net_lan._parse(good, ("10.0.0.9", 1), "x", "10.0.0.9"))        # own address
        self.assertIsNone(net_lan._parse(b"not json", ("1.2.3.4", 1), "x", "5.6.7.8"))
        self.assertIsNone(net_lan._parse(b'{"app": "other"}', ("1.2.3.4", 1), "x", "5.6.7.8"))
        self.assertIsNone(net_lan._parse(b"[1,2]", ("1.2.3.4", 1), "x", "5.6.7.8"))


class LanTwoInstances(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.procs = []
        self.diag, self.beacon = str(free_port()), str(free_port())

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
        self.fe.cleanup()

    def inst(self, name, me, other, **extra):
        d = os.path.join(self.fe.root, name)
        os.makedirs(d)
        kw = dict(PT_STATE_DIR=d, PIXELTETHER_STATUS=os.path.join(d, "status.json"),
                  PT_PORT_DIAG=self.diag, PT_PORT_BEACON=self.beacon, PT_LAN_LOCAL_IP=me,
                  PT_LAN_BIND=me, PT_LAN_BROADCAST=other, PT_BEACON_PERIOD="0.3",
                  PT_PROBE_INTERVAL="0.2", PT_PEER_TIMEOUT="2", PT_LAN_TIMEOUT="8")
        kw.update(extra)
        e = self.fe.env(**kw)
        p = spawn_linkd(e, {"transport": "lan", "action": "start"}, d)
        self.procs.append(p)
        return e, p

    def test_discovery_verification_and_roles(self):
        a, pa = self.inst("a", "127.0.0.1", "127.0.0.2")
        b, pb = self.inst("b", "127.0.0.2", "127.0.0.1")
        self.assertTrue(wait_for(lambda: read_status_of(a).get("state") == "connected", 12))
        self.assertTrue(wait_for(lambda: read_status_of(b).get("state") == "connected", 12))
        sa, sb = read_status_of(a), read_status_of(b)
        self.assertEqual((sa["transport"], sa["peer_ip"], sb["peer_ip"]), ("lan", "127.0.0.2", "127.0.0.1"))
        self.assertEqual(sorted([sa["role"], sb["role"]]), ["guest", "host"])
        for p in (pa, pb):
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(15), 0)
        self.assertEqual(read_status_of(a)["state"], "idle")

    def test_nobody_answers(self):
        a, pa = self.inst("a", "127.0.0.1", "127.0.0.2", PT_LAN_TIMEOUT="1.5")
        self.assertEqual(pa.wait(15), 0)
        st = read_status_of(a)
        self.assertEqual((st["state"], st["message"]), ("error", "msg.peer_not_found"))

    def test_no_lan_reported(self):
        d = os.path.join(self.fe.root, "x")
        os.makedirs(d)
        e = self.fe.env(PT_STATE_DIR=d, PIXELTETHER_STATUS=os.path.join(d, "status.json"))
        e.pop("PT_LAN_LOCAL_IP", None)
        empty = os.path.join(d, "route")
        open(empty, "w").write("Iface\tDestination\n")
        e["PT_PROC_NET_ROUTE"] = empty
        # lan_local_ip() would still find an address through the UDP trick on a machine with a
        # route; force failure by pointing at an unroutable test: if it does resolve, skip.
        import net_common as nc
        old = dict(os.environ)
        os.environ.update(e)
        try:
            if nc.default_route_iface() is not None:
                self.skipTest("unexpected default route")
        finally:
            os.environ.clear()
            os.environ.update(old)
        p = spawn_linkd(e, {"transport": "lan", "action": "start"}, d)
        self.procs.append(p)
        self.assertEqual(p.wait(15), 0)
        self.assertEqual(read_status_of(e)["message"], "msg.no_lan")


if __name__ == "__main__":
    unittest.main()
