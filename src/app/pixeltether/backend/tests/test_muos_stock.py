"""Stock muOS Device Link peer (muOS with Device Link on, PixelTether NOT running): recognised from its
beacons and the absence of any PixelTether datagram, linked without pairing, with the session key the
muOS side's cores derive from the addresses. A peer that runs PixelTether pairs the normal way.
linkd on loopback; the Device Link beacons are simulated by a file (transport test-loopback, muos_beacons)."""
import json
import os
import struct
import sys
import unittest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import contract  # noqa: E402
import net_mulink as ml  # noqa: E402
from fakes import wait_for  # noqa: E402
from test_net_linkd import Base  # noqa: E402
from test_net_linkd_v07 import sess  # noqa: E402


class DerivedSession(unittest.TestCase):
    def test_same_bytes_as_the_cores(self):
        # vector from the cores' pt_muos_link.h (pt_muos_fill), compiled and run on 169.254.77.2 / .1
        want = ("4a9d08275280be33", "4de1b23cee8df8710d1f8c320d28d9c5c96239111e34a27d4230369fd08901c0")
        self.assertEqual(contract.muos_link_session("169.254.77.2", "169.254.77.1"), want)
        self.assertEqual(contract.muos_link_session("169.254.77.1", "169.254.77.2"), want, "same on both consoles")
        self.assertIsNone(contract.muos_link_session("169.254.77.1", "169.254.77.1"))
        self.assertIsNone(contract.muos_link_session("x", "169.254.77.1"))


class BridgeRecords(unittest.TestCase):
    def test_beacons_are_counted_and_answered(self):
        import queue
        import time
        inq, out = queue.Queue(), []

        def usb_read():
            try:
                return inq.get(timeout=0.05)
            except queue.Empty:
                return b""
        br = ml.Bridge(usb_read, out.append, lambda: b"", lambda f: None, "02:00:00:00:00:01",
                       search_period=10, paired_period=10).start()
        self.addCleanup(br.stop)
        inq.put(ml.encode_record(ml.make_beacon("02:00:00:00:00:02")))
        self.assertTrue(wait_for(lambda: br.alive() and br.stats()["beacons_out"] >= 2, 3))
        st = br.stats()
        self.assertEqual((st["beacons_in"], st["peer_mac"]), (1, "02:00:00:00:00:02"))
        frames = [ml.decode_record(r) for r in out]
        self.assertTrue(all(struct.unpack(">H", f[12:14])[0] == ml.ETHERTYPE for f in frames))
        time.sleep(0.05)


class StockMuos(Base):
    def beacons(self, env, on=True):
        p = os.path.join(env["_dir"], "beacons")
        if on:
            open(p, "w").close()
        elif os.path.exists(p):
            os.unlink(p)
        return p

    def log(self, env):
        try:
            with open(os.path.join(env["_dir"], "linkd.log")) as f:
                return f.read()
        except OSError:
            return ""

    def test_stock_muos_links_without_pairing_with_the_derived_key(self):
        env = self.inst("a", PT_NO_PAIR="0", PT_MUOS_STOCK_WAIT="1", PT_PEER_TIMEOUT="2")
        self.start(env, muos_beacons=self.beacons(env))
        self.assertTrue(self.wait_state(env, "connected", 12), self.status(env))
        st = self.status(env)
        self.assertEqual((st["peer_kind"], st["paired"], st["pair_code"]), ("muos", True, None))
        self.assertEqual(st["usb_via"], "mulink")
        sid, key = contract.muos_link_session("127.0.0.1", "127.0.0.2")
        s = sess(env)
        self.assertEqual((s["session_id"], s["session_key"]), (sid, key))
        self.assertIn("stock muOS Device Link: no PixelTether pairing", self.log(env))
        self.beacons(env, on=False)                    # the cable / muOS link goes away: beacons stop
        self.assertTrue(wait_for(lambda: self.status(env).get("message") == "msg.peer_lost", 12), self.status(env))
        self.assertIsNone(sess(env), "no key once the link is lost")

    def test_no_beacons_no_decision(self):
        env = self.inst("a", PT_NO_PAIR="0", PT_MUOS_STOCK_WAIT="0.5")
        self.beacons(env, on=False)
        self.start(env, muos_beacons=os.path.join(env["_dir"], "beacons"))
        self.assertFalse(wait_for(lambda: self.status(env).get("state") == "connected", 3))
        self.assertIsNone(self.status(env).get("peer_kind"))

    def test_pixeltether_on_muos_pairs_normally(self):
        a = self.inst("a", PT_NO_PAIR="0", PT_MUOS_STOCK_WAIT="4")
        b = self.inst("b", PT_NO_PAIR="0", PT_MUOS_STOCK_WAIT="4")
        self.start(a, muos_beacons=self.beacons(a), local="127.0.0.1", peer="127.0.0.2", role="host")
        self.start(b, muos_beacons=self.beacons(b), local="127.0.0.2", peer="127.0.0.1", role="guest")
        for e in (a, b):
            self.assertTrue(self.wait_state(e, "connected", 15), self.status(e))
            self.assertEqual(self.status(e)["peer_kind"], "pixeltether")
        self.assertNotEqual(sess(a)["session_key"], contract.muos_link_session("127.0.0.1", "127.0.0.2")[1],
                            "a paired session has its own DH key")
        self.assertEqual(sess(a)["session_key"], sess(b)["session_key"])
        self.assertIn("PixelTether answers on the Device Link: normal pairing", self.log(a))

    def test_pixeltether_started_later_on_the_muos_console_switches_to_pairing(self):
        a = self.inst("a", PT_NO_PAIR="0", PT_MUOS_STOCK_WAIT="1")
        self.start(a, muos_beacons=self.beacons(a), local="127.0.0.1", peer="127.0.0.2", role="host")
        self.assertTrue(wait_for(lambda: self.status(a).get("peer_kind") == "muos", 12))
        b = self.inst("b", PT_NO_PAIR="0", PT_MUOS_STOCK_WAIT="30")
        self.start(b, muos_beacons=self.beacons(b), local="127.0.0.2", peer="127.0.0.1", role="guest")
        self.assertTrue(wait_for(lambda: self.status(a).get("peer_kind") == "pixeltether", 12), self.status(a))
        for e in (a, b):
            self.assertTrue(self.wait_state(e, "connected", 15), self.status(e))
        self.assertEqual(sess(a)["session_key"], sess(b)["session_key"])
        self.assertIn("switching to PixelTether pairing", self.log(a))


if __name__ == "__main__":
    unittest.main()
