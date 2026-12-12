"""muOS network keepalive is paused while a Wi-Fi link is up and resumed by the journal (simulation, Linux)."""
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import net_hotspot  # noqa: E402
from fakes import FakeEnv  # noqa: E402

SCRIPT = "/opt/muos/script/web/keepalive.sh"


def state(pid):
    with open("/proc/%d/stat" % pid) as f:
        return f.read().rsplit(")", 1)[1].split()[0]


class MuosKeepaliveTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.proc = os.environ["PT_PROC_DIR"]
        self.child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", SCRIPT])
        self.other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "/opt/muos/x.sh"])
        for p, argv in ((self.child, [sys.executable, "-c", "x", SCRIPT]), (self.other, ["sh", "/opt/muos/x.sh"])):
            os.makedirs(os.path.join(self.proc, str(p.pid)))
            with open(os.path.join(self.proc, str(p.pid), "cmdline"), "wb") as f:
                f.write(b"\0".join(a.encode() for a in argv) + b"\0")
        self.net = os.path.join(self.fe.root, "S02network.sh")
        os.environ["PT_FAKE_MUOS_NET"] = self.net
        self.logs = []

    def tearDown(self):
        os.environ.pop("PT_FAKE_MUOS_NET", None)
        for p in (self.child, self.other):
            try:
                os.kill(p.pid, 18)
            except OSError:
                pass
            p.kill()
            p.wait()
        self.fe.cleanup()

    def ctx(self):
        j = nc.Journal()
        return nc.Ctx(j, log=self.logs.append), j

    def wait_state(self, pid, want):
        for _ in range(50):
            if state(pid) in want:
                return True
            time.sleep(0.02)
        return False

    def test_found_by_exact_script_path(self):
        self.assertEqual(broker.find_procs("muos_keepalive"), [self.child.pid])

    def test_not_muos_nothing_paused(self):
        ctx, j = self.ctx()
        net_hotspot.pause_muos_keepalive(ctx)            # no S02network.sh: not muOS
        self.assertEqual(j.ops, [])
        self.assertTrue(self.wait_state(self.child.pid, "SR"))

    def test_paused_then_resumed_by_journal(self):
        open(self.net, "w").close()
        ctx, j = self.ctx()
        net_hotspot.pause_muos_keepalive(ctx)
        self.assertEqual([o["op"] for o in j.ops], ["proc_cont"])
        self.assertTrue(self.wait_state(self.child.pid, "T"), state(self.child.pid))
        self.assertTrue(self.wait_state(self.other.pid, "SR"))     # only the keepalive
        self.assertTrue(any("keepalive" in l and "paused" in l for l in self.logs), self.logs)
        j.undo_all()
        self.assertTrue(self.wait_state(self.child.pid, "SR"), state(self.child.pid))
        self.assertEqual(j.ops, [])

    def test_signal_refused_for_other_pids(self):
        with self.assertRaises(broker.BrokerError):
            broker.proc_signal(self.other.pid, "muos_keepalive", "STOP")


if __name__ == "__main__":
    unittest.main()
