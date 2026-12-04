"""Logging: redaction, setup (never crashes), backend call records, excepthooks."""
import logging
import os
import sys
import threading
import unittest
from unittest import mock

from test_ui_common import UITestCase  # noqa: F401  (sets sys.path)

from ui import log as ptlog
from ui.backend import Backend

SECRETS = ("hunter2pass", "abcdef0123456789", "SESSIONKEY99", "482913")


class RedactTest(unittest.TestCase):
    def check(self, text):
        out = ptlog.redact(text)
        for s in SECRETS:
            self.assertNotIn(s, out, text)
        return out

    def test_key_value_forms(self):
        self.check("passphrase=hunter2pass")
        self.check("password: hunter2pass")
        self.check("psk=abcdef0123456789 ssid=Foo")
        self.check("session_key=SESSIONKEY99")
        self.check("pair code: 482913")
        self.check("code=482913, next")
        self.check('{"passphrase": "hunter2pass", "ssid": "x"}')
        self.check("{'psk': 'abcdef0123456789'}")
        self.check("token=SESSIONKEY99&x=1")

    def test_keeps_context(self):
        out = ptlog.redact('{"passphrase": "hunter2pass", "ssid": "PixelNet"}')
        self.assertIn("PixelNet", out)
        self.assertIn("passphrase", out)
        self.assertIn("ssid=foo", ptlog.redact("psk=abcdef0123456789 ssid=foo"))

    def test_cli_flags(self):
        self.check("hotspot join --pass hunter2pass --ssid X")
        self.check("run --psk abcdef0123456789")
        args = ptlog.redact_args(["hotspot", "join", "--ssid", "X", "--pass", "hunter2pass", "--code=482913"])
        joined = " ".join(args)
        for s in SECRETS:
            self.assertNotIn(s, joined)
        self.assertIn("X", args)
        self.assertEqual(args[args.index("--pass") + 1], ptlog.REDACTED)

    def test_clip(self):
        s = ptlog.clip("a\n" * 400, 50)
        self.assertLessEqual(len(s), 50 + 12)
        self.assertNotIn("\n", s)
        self.assertEqual(ptlog.redact(None), "")


class LogTestCase(UITestCase):
    def setUp(self):
        UITestCase.setUp(self)
        self.addCleanup(self._reset)

    def _reset(self):
        lg = logging.getLogger(ptlog.ROOT)
        for h in list(lg.handlers):
            lg.removeHandler(h)
            h.close()
        lg._pt_ready = False


class SetupTest(LogTestCase):
    def test_file_and_stderr(self):
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": self.tmp}):
            lg = ptlog.setup(force=True)
            ptlog.get("t").info("hello %s", "world")
            for h in lg.handlers:
                h.flush()
        path = os.path.join(self.tmp, ptlog.FILE_NAME)
        self.assertEqual(ptlog.log_path(), path)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("hello world", text)
        self.assertIn("INFO", text)
        self.assertIn("pixeltether.t", text)
        kinds = [type(h).__name__ for h in lg.handlers]
        self.assertIn("StreamHandler", kinds)
        self.assertIn("RotatingFileHandler", kinds)
        rot = [h for h in lg.handlers if hasattr(h, "maxBytes")][0]
        self.assertEqual(rot.backupCount, 1)
        self.assertLessEqual(rot.maxBytes, 600 * 1024)

    def test_debug_level(self):
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": self.tmp, "PIXELTETHER_DEBUG": "1"}):
            self.assertEqual(ptlog.setup(force=True).level, logging.DEBUG)
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": self.tmp, "PIXELTETHER_DEBUG": "0"}):
            self.assertEqual(ptlog.setup(force=True).level, logging.INFO)

    def test_unwritable_dir_does_not_crash(self):
        blocker = os.path.join(self.tmp, "file")
        open(blocker, "w").close()
        bad = os.path.join(blocker, "sub")               # a directory below a regular file
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": bad}):
            with mock.patch.object(ptlog, "_writable_dir", return_value=False):
                lg = ptlog.setup(force=True)
                self.assertIsNone(ptlog.log_path())
            ptlog.get("t").error("still works")           # stderr only
            ptlog.log_environment()
            ptlog.log_session()
        self.assertTrue(lg.handlers)
        # unwritable env dir falls back to another writable dir
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": bad}):
            self.assertNotEqual(ptlog.log_dir(), bad)

    def test_broken_file_handler_never_raises(self):
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": self.tmp}):
            with mock.patch("logging.handlers.RotatingFileHandler", side_effect=OSError("disk")):
                lg = ptlog.setup(force=True)
        lg.info("x")

    def test_startup_report(self):
        class C(object):
            w, h, sdl_version, window = 640, 480, "2.30.0", True
            mapping_source = "env SDL_GAMECONTROLLERCONFIG_FILE=/x/db.txt"
            devices = {3: {"name": "Pad", "guid": "0300aa", "type": 1, "controller": True,
                           "dpad": False, "stick": True, "mapping_source": "file /x"}}

        class L(object):
            s, cols, body_lines, header_two_line = 3, 40, 9, False

        class S(object):
            controls = {"mode": "custom", "accept": {"kind": "c", "id": 1}}
        with self.assertLogs("pixeltether.startup", level="INFO") as cm:
            ptlog.log_environment()
            ptlog.log_session(C(), S(), None, L(), "en")
        text = "\n".join(cm.output)
        for needle in ("PixelTether", "Python", "euid=", "SDL 2.30.0", "640x480", "scale=3",
                       "controller #3", "guid=0300aa", "raw-hat-fallback", "language: en",
                       "controls calibration", "PT_ESUDO"):
            self.assertIn(needle, text)

    def test_esudo_value_never_logged(self):
        with mock.patch.dict(os.environ, {"PT_ESUDO": "sudo -S hunter2pass"}):
            with self.assertLogs("pixeltether.startup", level="INFO") as cm:
                ptlog.log_environment()
        self.assertNotIn("hunter2pass", "\n".join(cm.output))
        self.assertIn("PT_ESUDO set", "\n".join(cm.output))


class BackendLogTest(LogTestCase):
    def py(self, code):
        return Backend([sys.executable, "-c", code])

    def test_failure_logs_error_key(self):
        with self.assertLogs("pixeltether.backend", level="INFO") as cm:
            res = self.py("import sys; sys.stderr.write('boom psk=abcdef0123456789'); sys.exit(3)").call(
                ["hotspot", "join", "--pass", "hunter2pass"])
        self.assertFalse(res.ok)
        text = "\n".join(cm.output)
        self.assertIn(res.error, text)
        self.assertIn("FAILED", text)
        self.assertIn("boom", text)                       # stderr tail is kept
        self.assertIn("hotspot join", text)
        for s in SECRETS:
            self.assertNotIn(s, text)

    def test_backend_error_key_from_json(self):
        code = "import json,sys; print(json.dumps({'error':'msg.no_permission','detail':'need root'})); sys.exit(1)"
        with self.assertLogs("pixeltether.backend", level="INFO") as cm:
            self.py(code).call(["perms", "apply"])
        text = "\n".join(cm.output)
        self.assertIn("error=msg.no_permission", text)
        self.assertIn("need root", text)

    def test_ok_call_logged_with_duration(self):
        with self.assertLogs("pixeltether.backend", level="INFO") as cm:
            res = self.py("print('{\"a\": 1}')").call(["status"])
        self.assertTrue(res.ok)
        self.assertIn("backend ok: status", "\n".join(cm.output))
        self.assertIn(" ms)", "\n".join(cm.output))

    def test_timeout_and_bad_json(self):
        with self.assertLogs("pixeltether.backend", level="INFO") as cm:
            res = self.py("import time; time.sleep(5)").call(["x"], timeout=0.3)
        self.assertEqual(res.error, "msg.timeout")
        self.assertIn("TIMEOUT", "\n".join(cm.output))
        with self.assertLogs("pixeltether.backend", level="INFO") as cm:
            res = self.py("print('not json at all')").call(["x"])
        self.assertEqual(res.error, "msg.bad_reply")
        self.assertIn("not json at all", "\n".join(cm.output))

    def test_missing_backend(self):
        with self.assertLogs("pixeltether.backend", level="INFO") as cm:
            res = Backend(["/nonexistent/ptctl"]).call(["status"])
        self.assertEqual(res.error, "msg.backend_missing")
        self.assertIn("cannot start backend", "\n".join(cm.output))


class HooksTest(LogTestCase):
    def test_excepthooks(self):
        old_sys, old_thr = sys.excepthook, getattr(threading, "excepthook", None)
        self.addCleanup(setattr, sys, "excepthook", old_sys)
        if old_thr:
            self.addCleanup(setattr, threading, "excepthook", old_thr)
        ptlog.install_excepthooks()
        with self.assertLogs("pixeltether.crash", level="CRITICAL") as cm:
            try:
                raise ValueError("kaboom")
            except ValueError:
                with mock.patch.object(sys, "__excepthook__"):
                    # the installed hook chains to the previous one: silence it
                    ptlog_prev = sys.excepthook
                    with mock.patch("sys.stderr"):
                        ptlog_prev(*sys.exc_info())
        self.assertIn("kaboom", "\n".join(cm.output))
        if hasattr(threading, "excepthook"):
            def boom():
                raise RuntimeError("in thread")
            with self.assertLogs("pixeltether.crash", level="CRITICAL") as cm:
                t = threading.Thread(target=boom, name="tt")
                t.start()
                t.join()
            self.assertIn("in thread", "\n".join(cm.output))


if __name__ == "__main__":
    unittest.main()
