import json
import os
import stat
import sys
import time
import unittest

from test_ui_common import FAKE, UITestCase

from ui.backend import Backend, Worker, read_status


class BackendTests(UITestCase):
    def backend(self):
        return Backend([sys.executable, FAKE])

    def test_ok_reply_and_json_flag(self):
        res = self.backend().call(["wifi-direct", "scan"])
        self.assertTrue(res.ok)
        self.assertEqual(len(res.data["peers"]), 2)
        self.assertEqual(self.calls(), ["wifi-direct scan"])   # fake strips --json: it was passed

    def test_command_line_has_json_last(self):
        self.assertEqual(self.backend().command(["diag", "--count", "400"])[-4:],
                         ["diag", "--count", "400", "--json"])

    def test_error_exit_maps_to_message_key(self):
        self.scenario({"usb start": {"exit": 1, "reply": {"error": "msg.no_root", "detail": "uid 1000"}}})
        res = self.backend().call(["usb", "start"])
        self.assertFalse(res.ok)
        self.assertEqual((res.error, res.detail), ("msg.no_root", "uid 1000"))

    def test_nonzero_without_json_is_unknown_error(self):
        res = Backend([sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"]).call(["x"])
        self.assertEqual(res.error, "msg.unknown_error")
        self.assertIn("boom", res.detail)

    def test_bad_json_and_missing_backend(self):
        res = Backend([sys.executable, "-c", "print('not json')"]).call(["x"])
        self.assertEqual(res.error, "msg.bad_reply")
        res = Backend(["/nonexistent/ptctl"]).call(["x"])
        self.assertEqual(res.error, "msg.backend_missing")

    def test_timeout_kills_and_reports(self):
        self.scenario({"diag": {"sleep": 5, "reply": {}}})
        t0 = time.time()
        res = self.backend().call(["diag"], timeout=0.6)
        self.assertLess(time.time() - t0, 3.0)
        self.assertEqual(res.error, "msg.timeout")

    def test_lingering_child_holding_stdout_does_not_block(self):
        # ptctl exits at once but leaves a daemon that inherited stdout (like linkd could).
        code = ("import subprocess,sys,json;"
                "subprocess.Popen([sys.executable,'-c','import time;time.sleep(4)']);"
                "print(json.dumps({'started':True}))")
        t0 = time.time()
        res = Backend([sys.executable, "-c", code]).call(["x"], timeout=10)
        self.assertTrue(res.ok)
        self.assertLess(time.time() - t0, 3.0)


class WorkerTests(UITestCase):
    def test_ui_thread_never_blocks_and_result_is_delivered(self):
        self.scenario({"diag": {"sleep": 1.0, "reply": {"rtt_ms": 1}}})
        w = Worker(Backend([sys.executable, FAKE]))
        self.addCleanup(w.stop)
        got = []
        t0 = time.time()
        w.submit(["diag"], got.append, 10)
        self.assertLess(time.time() - t0, 0.2)       # submit is instant
        t1 = time.time()
        self.assertEqual(w.poll(), 0)
        self.assertLess(time.time() - t1, 0.1)       # poll is instant
        self.assertTrue(w.busy)
        self.assertTrue(w.wait_idle(10))
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].ok)

    def test_timeout_in_worker_reaches_callback_and_worker_survives(self):
        self.scenario({"diag": {"sleep": 5, "reply": {}}})
        w = Worker(Backend([sys.executable, FAKE]))
        self.addCleanup(w.stop)
        got = []
        w.submit(["diag"], got.append, 0.5)
        w.submit(["caps"], got.append, 10)
        self.assertTrue(w.wait_idle(15))
        self.assertEqual([r.error for r in got], ["msg.timeout", None])
        self.assertTrue(got[1].ok)

    def test_cancelled_screen_ignores_late_result(self):
        self.scenario({"caps": {"sleep": 0.6, "reply": {"root": True}}})
        app = self.make_app()
        app.screen.sel_id = "cable"; app.handle("accept")  # Cable tile -> USB screen loads caps
        self.assertTrue(app.screen.busy)
        stack_len = len(app.stack)
        app.handle("back")                                  # cancel while busy
        self.assertEqual(len(app.stack), stack_len - 1)
        self.assertTrue(app.worker.wait_idle(10))
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")

    def test_status_reader(self):
        self.assertIsNone(read_status(self.status_path))
        self.set_status(state="connected")
        self.assertEqual(read_status(self.status_path)["state"], "connected")
        with open(self.status_path, "w") as f:
            f.write("{broken")
        self.assertIsNone(read_status(self.status_path))


if __name__ == "__main__":
    unittest.main()
