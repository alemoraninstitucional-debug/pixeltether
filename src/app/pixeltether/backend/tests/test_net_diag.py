"""diag.py: parameters, bounded-memory statistics, UDP/TCP runners on loopback (fakes only).

PT_BENCH_1M=1 additionally runs the 1 000 000 packet loopback measurement (slow, opt-in).
"""
import os
import random
import socket
import subprocess
import sys
import threading
import time
import tracemalloc
import unittest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import diag  # noqa: E402
import net_common as nc  # noqa: E402
from fakes import EchoPeer, FakeEnv, free_port  # noqa: E402


def run_udp(port, **kw):
    params = diag.parse_params(**kw)
    return diag.UdpRun("127.0.0.1", "127.0.0.1", port, params, threading.Event()).run()


class ParamTests(unittest.TestCase):
    def test_defaults_and_limits(self):
        p = diag.parse_params()
        self.assertEqual((p["count"], p["pattern"], p["size"], p["rate"]), (400, "input60", 32, 60))
        for n in (400, 10000, 100000, 1000000):
            self.assertEqual(diag.parse_params(count=n)["count"], n)
        self.assertEqual(diag.parse_params(seconds=30)["seconds"], 30.0)
        self.assertEqual(diag.parse_params(pattern="cablelink")["rate"], 0)
        self.assertEqual(diag.parse_params(pattern="rom")["size"], 4 * 1024 * 1024)

    def test_rejects_bad_parameters(self):
        bad = [dict(count=0), dict(count=1000001), dict(count=-5), dict(seconds=0), dict(seconds=99999),
               dict(count=10, seconds=10), dict(pattern="flood"), dict(size=4), dict(size=1401),
               dict(pattern="rom", size=33 * 1024 * 1024), dict(pattern="savestate", size=1024 * 1024 + 1),
               dict(rate=-1), dict(rate=10 ** 7), dict(count="abc")]
        for kw in bad:
            with self.assertRaises(nc.PTError, msg=str(kw)):
                diag.parse_params(**kw)

    def test_old_5000_cap_is_gone(self):
        self.assertEqual(diag.parse_params(count=250000)["count"], 250000)


class StatsTests(unittest.TestCase):
    def test_histogram_percentiles_within_a_few_percent(self):
        rnd = random.Random(7)
        vals = [int(rnd.lognormvariate(8, 0.8)) + 1 for _ in range(20000)]    # microseconds
        st = diag.Stats()
        for v in vals:
            st.add_s(v / 1e6)
        s = sorted(vals)
        sm = st.summary_ms()
        for key, q in (("p50_ms", 0.5), ("p95_ms", 0.95), ("p99_ms", 0.99), ("p999_ms", 0.999)):
            exact = s[min(len(s) - 1, int(q * len(s)))] / 1000.0
            self.assertLess(abs(sm[key] - exact) / exact, 0.07, key)
        self.assertEqual(sm["min_ms"], round(min(vals) / 1000.0, 3))
        self.assertEqual(sm["max_ms"], round(max(vals) / 1000.0, 3))
        self.assertAlmostEqual(sm["mean_ms"], sum(vals) / len(vals) / 1000.0, delta=0.01)

    def test_histogram_is_bounded(self):
        h = diag.Hist()
        for v in (0, 1, 31, 32, 10 ** 6, 10 ** 12, 2 ** 60):
            h.add(v)
        self.assertEqual(len(h.c), 640)
        self.assertEqual(h.n, 7)

    def test_rfc3550_jitter(self):
        st = diag.Stats()
        for i in range(400):
            st.add_s(0.001 if i % 2 == 0 else 0.002)          # |D| = 1 ms always
        self.assertAlmostEqual(st.summary_ms()["jitter_ms"], 1.0, delta=0.02)
        flat = diag.Stats()
        for _ in range(100):
            flat.add_s(0.003)
        self.assertEqual(flat.summary_ms()["jitter_ms"], 0.0)

    def test_empty_stats(self):
        self.assertIsNone(diag.Stats().summary_ms()["p50_ms"])

    def test_ring_is_bounded(self):
        r = diag.Ring(100)
        for i in range(10000):
            r.add(i)
        self.assertEqual(len(r.q), 100)
        self.assertEqual(len(r.s), 100)
        self.assertIn(9999, r)
        self.assertNotIn(0, r)


class UdpTests(unittest.TestCase):
    def setUp(self):
        self.port = free_port()
        self.peers = []

    def tearDown(self):
        for p in self.peers:
            p.stop()

    def peer(self, **kw):
        e = EchoPeer("127.0.0.1", self.port, **kw)
        self.peers.append(e)
        return e

    def test_cablelink_400_clean(self):
        self.peer()
        r = run_udp(self.port, count=400, pattern="cablelink")
        self.assertEqual((r["sent"], r["received"], r["lost"], r["dup"], r["reorder"]), (400, 400, 0, 0, 0))
        self.assertEqual(r["loss_pct"], 0.0)
        for k in ("min_ms", "p50_ms", "p95_ms", "p99_ms", "p999_ms", "max_ms", "jitter_ms", "mean_ms"):
            self.assertIsNotNone(r[k], k)
        self.assertLessEqual(r["min_ms"], r["p50_ms"])
        self.assertLessEqual(r["p50_ms"], r["p99_ms"])
        self.assertLessEqual(r["p99_ms"], r["max_ms"])
        self.assertGreater(r["throughput_kbps"], 0)
        self.assertGreater(r["pps"], 0)
        self.assertIn("cpu_pct", r)

    def test_loss_is_counted(self):
        self.peer(drop_every=10)
        r = run_udp(self.port, count=200, pattern="bidir", size=64)
        self.assertEqual(r["sent"], 200)
        self.assertAlmostEqual(r["loss_pct"], 10.0, delta=1.5)
        self.assertEqual(r["received"] + r["lost"], 200)

    def test_input60_is_paced_and_small(self):
        self.peer()
        t0 = time.monotonic()
        r = run_udp(self.port, count=30, pattern="input60")       # 60 Hz -> about 0.5 s
        dt = time.monotonic() - t0
        self.assertEqual(r["received"], 30)
        self.assertGreater(dt, 0.35)
        self.assertLess(dt, 1.5)
        self.assertEqual(r["size"], 32)

    def test_seconds_mode(self):
        self.peer()
        t0 = time.monotonic()
        r = run_udp(self.port, seconds=1, pattern="input60", rate=200)
        self.assertGreater(time.monotonic() - t0, 0.9)
        self.assertGreater(r["sent"], 120)
        self.assertEqual(r["lost"], 0)

    def test_duplicates_and_reordering_are_detected(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", self.port))
        sock.settimeout(0.05)
        stop = []

        def serve():
            held = None
            n = 0
            while not stop:
                try:
                    d, a = sock.recvfrom(2048)
                except socket.timeout:
                    if held:
                        sock.sendto(held[0], held[1])
                        held = None
                    continue
                n += 1
                if n % 10 == 0:
                    sock.sendto(d, a)
                    sock.sendto(d, a)                        # duplicate
                elif n % 10 == 5:
                    held = (d, a)                            # swap with the next packet
                elif held:
                    sock.sendto(d, a)
                    sock.sendto(held[0], held[1])
                    held = None
                else:
                    sock.sendto(d, a)
        t = threading.Thread(target=serve, daemon=True)
        t.start()
        try:
            r = run_udp(self.port, count=100, pattern="bidir", size=64)
        finally:
            stop.append(1)
            t.join(2)
            sock.close()
        self.assertGreaterEqual(r["dup"], 8)
        self.assertGreaterEqual(r["reorder"], 5)
        self.assertEqual(r["lost"], 0)

    def test_cancel_stops_quickly(self):
        self.peer()
        cancel = threading.Event()
        params = diag.parse_params(seconds=30, pattern="input60")
        run = diag.UdpRun("127.0.0.1", "127.0.0.1", self.port, params, cancel)
        threading.Timer(0.4, cancel.set).start()
        t0 = time.monotonic()
        with self.assertRaises(diag.Cancel):
            run.run()
        self.assertLess(time.monotonic() - t0, 2)

    def test_memory_does_not_grow_with_packet_count(self):
        self.peer()
        tracemalloc.start()
        try:
            run_udp(self.port, count=20000, pattern="cablelink")
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 2 * 1024 * 1024, "peak %d bytes for 20k packets" % peak)


class BulkTests(unittest.TestCase):
    def test_savestate_and_rom_transfers_to_sink(self):
        port = free_port()
        sink = diag.Sink("127.0.0.1", "127.0.0.1", port)
        try:
            for pat, size in (("savestate", 100000), ("rom", 600000)):
                params = diag.parse_params(count=3, pattern=pat, size=size)
                r = diag.BulkRun("127.0.0.1", "127.0.0.1", port, params, threading.Event()).run()
                self.assertEqual((r["sent"], r["received"], r["lost"]), (3, 3, 0), pat)
                self.assertEqual(r["metric"], "transfer_ms")
                self.assertGreater(r["throughput_kbps"], 0)
        finally:
            sink.close()

    def test_sink_ignores_other_peers_and_oversize(self):
        port = free_port()
        sink = diag.Sink("127.0.0.1", "127.0.0.9", port)            # only 127.0.0.9 is the peer
        try:
            params = diag.parse_params(count=2, pattern="savestate", size=1000)
            r = diag.BulkRun("127.0.0.1", "127.0.0.1", port, params, threading.Event()).run()
            self.assertEqual((r["received"], r["lost"]), (0, 2))
        finally:
            sink.close()
        sink = diag.Sink("127.0.0.1", "127.0.0.1", port)
        try:
            s = socket.create_connection(("127.0.0.1", port), 3)
            s.sendall(diag.BULK_MAGIC + (64 * 1024 * 1024).to_bytes(4, "big"))   # above the 32 MiB cap
            s.settimeout(2)
            self.assertEqual(s.recv(10), b"")                                    # closed, nothing read
            s.close()
        finally:
            sink.close()


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.port = free_port()
        self.peer = EchoPeer("127.0.0.1", self.port)

    def tearDown(self):
        self.peer.stop()
        self.fe.cleanup()

    def wait(self, m, states, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if m.status()["state"] in states:
                return True
            time.sleep(0.05)
        return False

    def test_run_publishes_ui_shaped_result_with_link_info(self):
        self.fe.set_link("Connected to x\n\tfreq: 5200\n\tsignal: -52 dBm\n\trx bitrate: 100 MBit/s 40MHz\n")
        m = diag.Manager("127.0.0.1", "127.0.0.1", "wlan0", self.port)
        m.start(diag.parse_params(count=100, pattern="cablelink"))
        self.assertTrue(self.wait(m, ("done",)))
        s = m.status()
        self.assertEqual((s["sent"], s["total"]), (100, 100))
        self.assertEqual(set(s["result"]), {"min", "p50", "p95", "p99", "p999", "max", "jitter", "loss_pct", "dup",
                                            "reorder", "throughput", "cpu", "signal_dbm", "freq_mhz", "width_mhz"})
        self.assertEqual((s["result"]["signal_dbm"], s["result"]["freq_mhz"], s["result"]["width_mhz"]),
                         (-52, 5200, 40))
        self.assertEqual(nc.read_json(diag.diag_file())["state"], "done")     # `diag status` source

    def test_second_start_is_refused_and_cancel_works(self):
        m = diag.Manager("127.0.0.1", "127.0.0.1", None, self.port)
        m.start(diag.parse_params(seconds=30, pattern="input60"))
        with self.assertRaises(nc.PTError):
            m.start(diag.parse_params(count=10))
        m.cancel.set()
        self.assertTrue(self.wait(m, ("cancelled",), 5))
        self.assertEqual(m.status()["error"], "msg.diag_cancelled")

    def test_missing_link_info_is_null(self):
        m = diag.Manager("127.0.0.1", "127.0.0.1", None, self.port)
        m.start(diag.parse_params(count=20, pattern="cablelink"))
        self.assertTrue(self.wait(m, ("done",)))
        self.assertIsNone(m.status()["result"]["signal_dbm"])


@unittest.skipUnless(os.environ.get("PT_BENCH_1M") == "1", "set PT_BENCH_1M=1 for the 1 000 000 packet run")
class Bench1M(unittest.TestCase):
    def test_one_million_packets_loopback(self):
        port = free_port()
        code = ("import socket,sys\ns=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)\n"
                "s.bind(('127.0.0.1',%d))\nwhile True:\n d,a=s.recvfrom(2048)\n s.sendto(d,a)\n" % port)
        srv = subprocess.Popen([sys.executable, "-c", code])
        time.sleep(0.5)
        try:
            t0 = time.monotonic()
            r = run_udp(port, count=1000000, pattern="cablelink")
            wall = time.monotonic() - t0
            with open("/proc/self/status") as f:
                rss = [l for l in f if l.startswith("VmHWM")][0].split()[1]
            print("1M cablelink loopback: wall %.1f s, sent %d recv %d loss %.3f%% p50 %.3f p99 %.3f max %.3f ms, "
                  "cpu %.1f%%, VmHWM %s kB" % (wall, r["sent"], r["received"], r["loss_pct"], r["p50_ms"], r["p99_ms"],
                                               r["max_ms"], r["cpu_pct"], rss))
            self.assertEqual(r["sent"], 1000000)
        finally:
            srv.kill()


if __name__ == "__main__":
    unittest.main()
