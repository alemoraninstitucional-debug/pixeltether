"""linkd on loopback (127.0.0.1 <-> 127.0.0.2) and with fake supplicant. Simulation only."""
import os
import signal
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
from fakes import (EchoPeer, FakeEnv, cpu_ticks, free_port, read_status_of, spawn_linkd, wait_for)  # noqa: E402


class Base(unittest.TestCase):
    INTERVAL = "0.1"

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.port = str(free_port())
        self.procs, self.peers, self.fakes = [], [], []
        self.common = {"PT_PROBE_INTERVAL": self.INTERVAL, "PT_PEER_TIMEOUT": "1.0", "PT_CONFIRM_TIMEOUT": "3",
                       "PT_PORT_DIAG": self.port}

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
        for e in self.peers + self.fakes:
            e.stop()
        self.fe.cleanup()

    def inst(self, name, **extra):
        """env for one linkd instance with its own state dir."""
        d = os.path.join(self.fe.root, name)
        os.makedirs(d, exist_ok=True)
        e = self.fe.env(PT_STATE_DIR=d, PIXELTETHER_STATUS=os.path.join(d, "status.json"), **dict(self.common, **extra))
        e["_dir"] = d
        return e

    def start(self, env, **req):
        base = {"transport": "test-loopback", "action": "start", "local": "127.0.0.1", "peer": "127.0.0.2"}
        base.update(req)
        clean = {k: v for k, v in env.items() if k != "_dir"}
        p = spawn_linkd(clean, base, env["_dir"])
        self.procs.append(p)
        return p

    def status(self, env):
        return read_status_of(env)

    def wait_state(self, env, state, timeout=10):
        return wait_for(lambda: self.status(env).get("state") == state, timeout)

    def stop(self, p):
        p.send_signal(signal.SIGTERM)
        return p.wait(15)


class StatusTests(Base):
    def test_transitions_searching_connecting_connected_idle(self):
        env = self.inst("a")
        marker = os.path.join(env["_dir"], "marker")
        seen = []
        p = self.start(env, marker=marker)
        end = time.monotonic() + 3
        while time.monotonic() < end:           # peer absent: must stay 'connecting'
            s = self.status(env).get("state")
            if s and (not seen or seen[-1] != s):
                seen.append(s)
            time.sleep(0.02)
        self.assertEqual(seen[-1], "connecting")
        self.assertIn(seen[0], ("searching", "connecting"))
        self.assertTrue(os.path.exists(marker))
        peer = EchoPeer("127.0.0.2", int(self.port))
        self.peers.append(peer)
        self.assertTrue(self.wait_state(env, "connected"))
        st = self.status(env)
        self.assertEqual((st["transport"], st["role"], st["peer_ip"], st["local_ip"]), ("lan", "host", "127.0.0.2", "127.0.0.1"))
        self.assertEqual(st["daemon_pid"], p.pid)
        self.assertIsNotNone(st["since"])
        self.assertEqual(st["message"], "msg.connected")
        self.assertLess(st["rtt_ms"], 50)
        self.assertEqual(st["loss_pct"], 0.0)
        self.assertEqual(self.stop(p), 0)
        st = self.status(env)
        self.assertEqual((st["state"], st["message"], st["daemon_pid"], st["peer_ip"]), ("idle", "msg.disconnected", None, None))
        self.assertFalse(os.path.exists(marker), "disconnect must undo what the session changed")
        self.assertFalse(os.path.exists(os.path.join(env["_dir"], "linkd.pid")))
        self.assertFalse(os.path.exists(os.path.join(env["_dir"], "journal.json")))

    def test_confirm_timeout_reports_peer_not_found(self):
        env = self.inst("a", PT_CONFIRM_TIMEOUT="1")
        self.start(env)
        self.assertTrue(self.wait_state(env, "error", 6))
        self.assertEqual(self.status(env)["message"], "msg.peer_not_found")

    def test_second_daemon_refused_while_first_runs(self):
        env = self.inst("a")
        p1 = self.start(env)
        wait_for(lambda: self.status(env).get("daemon_pid"))
        p2 = self.start(env)
        self.assertEqual(p2.wait(10), 3)
        self.assertIsNone(p1.poll())

    def test_crash_leftovers_are_undone_by_next_start(self):
        env = self.inst("a")
        marker = os.path.join(env["_dir"], "marker")
        journal = os.path.join(env["_dir"], "journal.json")
        p = self.start(env, marker=marker)
        self.assertTrue(wait_for(lambda: os.path.exists(marker) and os.path.exists(journal)))
        p.kill()
        p.wait()
        self.assertTrue(os.path.exists(marker))
        self.assertTrue(os.path.exists(journal))
        p2 = self.start(env)
        self.assertTrue(wait_for(lambda: not os.path.exists(marker) and not os.path.exists(journal)))
        self.assertFalse(os.path.exists(marker))
        self.assertFalse(os.path.exists(journal))
        self.assertEqual(self.stop(p2), 0)

    def test_link_down_when_interface_vanishes(self):
        os.makedirs(os.path.join(self.fe.sysfs, "ptx0"))
        peer = EchoPeer("127.0.0.2", int(self.port))
        self.peers.append(peer)
        env = self.inst("a")
        p = self.start(env, iface="ptx0")
        self.assertTrue(self.wait_state(env, "connected"))
        os.rmdir(os.path.join(self.fe.sysfs, "ptx0"))
        self.assertTrue(self.wait_state(env, "error", 5))
        self.assertEqual(self.status(env)["message"], "msg.link_down")
        self.stop(p)


class MeasurementTests(Base):
    INTERVAL = "0.05"

    def test_loss_percentage(self):
        self.peers.append(EchoPeer("127.0.0.2", int(self.port), drop_every=4))   # 25 % dropped
        env = self.inst("a", PT_STATS_WINDOW="40")
        self.start(env)
        self.assertTrue(self.wait_state(env, "connected"))
        time.sleep(4.5)
        loss = self.status(env)["loss_pct"]
        self.assertIsNotNone(loss)
        self.assertTrue(15 <= loss <= 35, loss)
        self.assertEqual(self.status(env)["state"], "connected")   # 25 % loss is not 'peer lost'

    def test_rtt_and_jitter_from_delays(self):
        self.peers.append(EchoPeer("127.0.0.2", int(self.port), delays=[0.010, 0.030]))
        env = self.inst("a")
        self.start(env)
        self.assertTrue(self.wait_state(env, "connected"))
        time.sleep(3)
        st = self.status(env)
        self.assertTrue(15 <= st["rtt_ms"] <= 45, st["rtt_ms"])        # median of 10/30 ms mix
        self.assertTrue(10 <= st["jitter_ms"] <= 30, st["jitter_ms"])  # alternating +-20 ms
        self.assertEqual(st["loss_pct"], 0.0)


class TwoInstanceTests(Base):
    def pair(self):
        a = self.inst("a")
        b = self.inst("b")
        self.ma, self.mb = os.path.join(a["_dir"], "m"), os.path.join(b["_dir"], "m")
        self.pa = self.start(a, local="127.0.0.1", peer="127.0.0.2", role="host", marker=self.ma)
        self.pb = self.start(b, local="127.0.0.2", peer="127.0.0.1", role="guest", marker=self.mb)
        self.a, self.b = a, b
        return a, b

    def test_both_connect_and_report_roles(self):
        a, b = self.pair()
        self.assertTrue(self.wait_state(a, "connected"))
        self.assertTrue(self.wait_state(b, "connected"))
        self.assertEqual((self.status(a)["role"], self.status(b)["role"]), ("host", "guest"))
        self.assertEqual(self.status(a)["peer_ip"], "127.0.0.2")

    def test_peer_loss_detected_then_recovers_and_disconnect_restores(self):
        a, b = self.pair()
        self.assertTrue(self.wait_state(a, "connected"))
        self.assertTrue(self.wait_state(b, "connected"))
        self.stop(self.pb)                                   # peer goes away
        self.assertTrue(self.wait_state(a, "error", 6))
        st = self.status(a)
        self.assertEqual(st["message"], "msg.peer_lost")
        self.assertIsNone(st["rtt_ms"])
        self.assertEqual(self.status(a)["daemon_pid"], self.pa.pid)  # daemon keeps running
        self.assertIsNone(self.pa.poll())
        self.pb = self.start(b, local="127.0.0.2", peer="127.0.0.1", role="guest", marker=self.mb)
        self.assertTrue(self.wait_state(a, "connected", 8))   # recovers by itself
        self.assertEqual(self.status(a)["message"], "msg.connected")
        self.stop(self.pa)
        self.stop(self.pb)
        self.assertFalse(os.path.exists(self.ma) or os.path.exists(self.mb))

    def test_gives_up_and_frees_resources_after_long_peer_loss(self):
        a = self.inst("a", PT_PEER_GIVEUP="1.5")
        b = self.inst("b")
        ma = os.path.join(a["_dir"], "m")
        pa = self.start(a, marker=ma)
        pb = self.start(b, local="127.0.0.2", peer="127.0.0.1")
        self.assertTrue(self.wait_state(a, "connected"))
        self.stop(pb)
        self.assertEqual(pa.wait(15), 0)                     # daemon ended by itself
        st = self.status(a)
        self.assertEqual((st["state"], st["message"], st["daemon_pid"]), ("error", "msg.peer_lost", None))
        self.assertFalse(os.path.exists(ma))


class IdleCpuTests(Base):
    INTERVAL = "2.0"

    def test_idle_cpu_is_negligible(self):
        self.peers.append(EchoPeer("127.0.0.2", int(self.port)))
        env = self.inst("a", PT_PEER_TIMEOUT="10")
        p = self.start(env)
        self.assertTrue(self.wait_state(env, "connected", 8))
        time.sleep(1)
        t0, c0 = time.monotonic(), cpu_ticks(p.pid)
        time.sleep(6)
        used = (cpu_ticks(p.pid) - c0) / os.sysconf("SC_CLK_TCK")
        pct = 100 * used / (time.monotonic() - t0)
        print("linkd idle CPU over 6 s: %.3f %% (%d ticks)" % (pct, cpu_ticks(p.pid) - c0))
        self.assertLess(pct, 1.0)
        # status refreshed about once a second
        u1 = self.status(env)["updated"]
        time.sleep(1.3)
        self.assertGreater(self.status(env)["updated"], u1)


class P2PInDaemonTests(Base):
    def test_full_p2p_session_in_daemon_and_restore(self):
        w = self.fe.fake_wpa()
        self.fakes.append(w)
        self.peers.append(EchoPeer("127.0.0.2", int(self.port)))
        env = self.inst("a", PT_TEST_ECHO_BIND="127.0.0.1", PT_TEST_PEER_IP="127.0.0.2")
        req = {"transport": "wifi-direct", "action": "connect", "peer": "02:00:00:00:00:02"}
        clean = {k: v for k, v in env.items() if k != "_dir"}
        p = spawn_linkd(clean, req, env["_dir"])
        self.procs.append(p)
        self.assertTrue(self.wait_state(env, "connected", 15))
        st = self.status(env)
        self.assertEqual((st["transport"], st["role"], st["iface"], st["local_ip"], st["peer_ip"]),
                         ("wifi-direct", "host", "p2p-wlan0-0", "192.168.77.1", "192.168.77.2"))
        self.assertEqual(self.fe.ip_entries(), ["p2p-wlan0-0 192.168.77.1/24"])
        self.assertEqual(self.stop(p), 0)
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(w.removed_groups, ["p2p-wlan0-0"])
        self.assertEqual(w.device_name, "original-name")
        self.assertEqual(self.status(env)["state"], "idle")
        self.assertFalse(os.path.exists(os.path.join(env["_dir"], "journal.json")))

    def test_setup_failure_ends_in_error_with_everything_restored(self):
        w = self.fe.fake_wpa(form_group=False)
        self.fakes.append(w)
        env = self.inst("a", PT_P2P_TIMEOUT="1")
        clean = {k: v for k, v in env.items() if k != "_dir"}
        p = spawn_linkd(clean, {"transport": "wifi-direct", "action": "connect", "peer": "02:00:00:00:00:02"}, env["_dir"])
        self.procs.append(p)
        self.assertEqual(p.wait(15), 0)
        st = self.status(env)
        self.assertEqual((st["state"], st["message"], st["daemon_pid"]), ("error", "msg.group_failed", None))
        self.assertEqual(w.device_name, "original-name")


if __name__ == "__main__":
    unittest.main()
