"""Backend log: location, rotation, redaction, what gets logged, forwarding through elevation."""
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import ptctl  # noqa: E402
import ptlog  # noqa: E402
from fakes import FakeEnv  # noqa: E402

PSK = "0123456789abcdef"


class LogBase(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.logdir = os.path.join(self.fe.root, "logs")
        os.makedirs(self.logdir)
        self.fe.apply(PIXELTETHER_LOG_DIR=self.logdir)
        ptlog._secrets.clear()

    def tearDown(self):
        ptlog._secrets.clear()
        self.fe.cleanup()

    def text(self):
        try:
            with open(os.path.join(self.logdir, "backend.log")) as f:
                return f.read()
        except OSError:
            return ""


class RedactionTests(unittest.TestCase):
    def test_argv_values_after_secret_keys(self):
        cases = [
            (["nmcli", "connection", "add", "802-11-wireless-security.psk", PSK, "ipv4.method", "manual"], PSK),
            (["iwctl", "--passphrase", PSK, "station", "wlan0", "connect", "PixelTether-x"], PSK),
            (["connmanctl", "tether", "wifi", "on", "PixelTether-x", PSK], PSK),
            (["iwctl", "ap", "wlan0", "start", "PixelTether-x", PSK], PSK),
            (["ptctl", "hotspot", "join", "--pass", "hunter2hunter2"], "hunter2hunter2"),
        ]
        for argv, secret in cases:
            out = ptlog.redact_argv(argv)
            self.assertNotIn(secret, out, argv)
            self.assertIn("***", out)
        self.assertIn("PixelTether-x", ptlog.redact_argv(cases[2][0]))     # the SSID stays readable

    def test_text_forms(self):
        for line in ('psk="abcdefgh1234"', "Passphrase = abcdefgh1234", "wpa_passphrase=abcdefgh1234",
                     "SET_NETWORK 1 psk \"abcdefgh1234\"", "password: abcdefgh1234", '{"session_key": "abcdefgh1234"}',
                     "--passphrase abcdefgh1234"):
            self.assertNotIn("abcdefgh1234", ptlog.redact_text(line), line)
        self.assertEqual(ptlog.redact_text("rc=0 wlan0 up"), "rc=0 wlan0 up")

    def test_registered_secrets_are_masked_everywhere(self):
        ptlog.add_secret("s3cr3t-value")
        try:
            self.assertEqual(ptlog.redact_text("x s3cr3t-value y"), "x *** y")
        finally:
            ptlog._secrets.clear()


class LocationTests(LogBase):
    def test_log_dir_env_is_used_and_validated(self):
        self.assertEqual(ptlog.log_path(), os.path.join(self.logdir, "backend.log"))
        self.assertFalse(ptlog.valid_dir("/x" + chr(0) + "y"))
        for bad in ("relative/dir", "/x\ny", "/a/../b", "", "/"):
            with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": bad}):
                self.assertEqual(ptlog.log_path(), os.path.join(self.fe.state, "broker.log"), repr(bad))
        os.environ.pop("PIXELTETHER_LOG_DIR")
        self.assertEqual(ptlog.log_path(), os.path.join(self.fe.state, "broker.log"))

    def test_missing_directory_is_created_and_failures_never_raise(self):
        d = os.path.join(self.logdir, "new", "deeper")
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": d}):
            ptlog.log("hello")
        self.assertIn("hello", open(os.path.join(d, "backend.log")).read())
        with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": "/proc/definitely/not/writable"}):
            ptlog.log("must not raise")

    def test_rotation_keeps_two_files(self):
        p = os.path.join(self.logdir, "backend.log")
        with open(p, "w") as f:
            f.write("x" * (ptlog.MAX_BYTES + 10))
        ptlog.log("fresh line")
        self.assertTrue(os.path.exists(p + ".1"))
        self.assertGreater(os.path.getsize(p + ".1"), ptlog.MAX_BYTES)
        self.assertIn("fresh line", self.text())
        self.assertLess(os.path.getsize(p), 1000)


class WhatIsLoggedTests(LogBase):
    def test_every_broker_command_is_logged_redacted_with_rc_and_duration(self):
        self.fe.install_tool("nmcli")
        rc, out = broker.nm_ap_up("wlan0", "PixelTether-Rocknix-1234", PSK)
        self.assertEqual(rc, 0)
        t = self.text()
        self.assertIn("exec", t)
        self.assertIn("nmcli connection add type wifi ifname wlan0 con-name PixelTether-Rocknix-1234", t)
        self.assertIn("802-11-wireless-security.psk ***", t)
        self.assertNotIn(PSK, t)
        self.assertRegex(t, r"rc=0 \d+ms")
        self.assertIn("out=", t)
        self.assertIn("Connection 'PixelTether-Rocknix-1234' added", t)          # output head

    def test_output_head_is_truncated_and_redacted(self):
        ptlog.log_exec(["x"], 1, 0.5, "A" * 1000 + " psk=zzzzzzzzzz")
        line = self.text().strip().splitlines()[-1]
        self.assertLess(len(line), 600)
        self.assertNotIn("zzzzzzzzzz", line)

    def test_journal_add_and_undo_are_logged(self):
        j = nc.Journal()
        j.add("ip_addr", iface="usb0", cidr="192.168.78.1/24")
        j.undo_all()
        t = self.text()
        self.assertIn("journal add ip_addr", t)
        self.assertIn("journal undo ok ip_addr", t)
        j.add("bogus")
        j.undo_all()
        self.assertIn("journal undo FAILED bogus", self.text())

    def test_errors_are_logged_with_key_and_detail(self):
        nc.PTError("msg.softap_unsupported", "need iw")
        broker.BrokerError("msg.bad_args", "ssid")
        t = self.text()
        self.assertIn("PTError msg.softap_unsupported need iw", t)
        self.assertIn("BrokerError msg.bad_args ssid", t)

    def test_auth_mode_decision_is_explained(self):
        sudo = os.path.join(self.fe.bin, "sudo")
        with open(sudo, "w") as f:
            f.write("#!/bin/bash\necho 'sudo: a password is required'; exit 1\n")
        os.chmod(sudo, 0o755)
        real_which = broker.which
        os.environ.pop("PT_NO_SUDO", None)
        broker.reset_cache()
        try:
            with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(os.environ, {"PT_ESUDO": "bash -c id"}), \
                    mock.patch("broker.which", lambda n: sudo if n == "sudo" else real_which(n)):
                self.assertEqual(broker.auth_mode()[0], "none")
        finally:
            broker.reset_cache()
        t = self.text()
        self.assertIn("auth_mode=none", t)
        self.assertIn("PT_ESUDO rejected", t)
        self.assertIn("sudo needs a password", t)

    def test_exfat_integrity_skip_is_logged(self):
        import tempfile
        d = os.path.realpath(tempfile.mkdtemp(prefix="ptlg"))
        try:
            be = os.path.join(d, "app", "backend")
            os.makedirs(be)
            open(os.path.join(be, "ptctl.py"), "w").close()
            mi = os.path.join(d, "mi")
            with open(mi, "w") as f:
                f.write("22 1 8:2 / / rw - ext4 /dev/root rw\n40 22 8:3 / %s rw - exfat /dev/x rw\n" % d)
            broker.INTEGRITY_NOTES[:] = []
            with mock.patch.dict(os.environ, {"PT_MOUNTINFO": mi}):
                broker.check_backend_integrity(be)
            self.assertIn("integrity check skipped on exfat", self.text())
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)

    def test_caps_and_firmware_are_logged(self):
        nc._fw_cache.clear()
        nc.detect_caps()
        t = self.text()
        self.assertIn("caps:", t)
        self.assertIn("wifi_direct_mode", t)
        self.assertIn("usb_roles", t)
        self.assertIn("firmware detect", t)


class PtctlTests(LogBase):
    def run_main(self, *argv):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = ptctl.main(list(argv) + ["--json"])
        return code, json.loads(out.getvalue()), err.getvalue()

    def test_failure_prints_one_line_summary_on_stderr(self):
        code, out, err = self.run_main("wifi-direct", "connect", "zz:zz")
        self.assertNotEqual(code, 0)
        self.assertEqual(err.strip(), "ptctl wifi-direct: msg.bad_args peer address")
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("ptctl result code=", self.text())

    def test_success_prints_nothing_on_stderr(self):
        code, out, err = self.run_main("rom-share", "off")
        self.assertEqual((code, err), (0, ""))

    def test_summary_never_contains_a_passphrase(self):
        with mock.patch("ptctl.cmd_hotspot", side_effect=nc.PTError("msg.internal", "psk=topsecret123 failed")):
            with mock.patch.dict(ptctl.COMMANDS, {"hotspot": ptctl.cmd_hotspot}):
                code, out, err = self.run_main("hotspot", "join", "--pass", "topsecret123")
        self.assertNotIn("topsecret123", err)
        self.assertNotIn("topsecret123", self.text())

    def test_uncaught_exception_is_logged_with_traceback(self):
        boom = mock.Mock(side_effect=RuntimeError("kaboom"))
        with mock.patch.dict(ptctl.COMMANDS, {"rom-share": boom}):
            code, out, err = self.run_main("rom-share", "on")
        self.assertEqual(out["error"], "msg.internal")
        t = self.text()
        self.assertIn("EXCEPTION in ptctl rom-share", t)
        self.assertIn("RuntimeError: kaboom", t)
        self.assertIn("Traceback", t)


class ForwardingTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        os.environ.pop("PT_NO_SUDO", None)
        broker.reset_cache()

    def tearDown(self):
        broker.reset_cache()
        self.fe.cleanup()

    def argv(self, test_mode):
        with mock.patch("broker.os.geteuid", return_value=1000), \
                mock.patch.dict(os.environ, {"PT_ESUDO": "sudo", "PT_ALLOW_TEST": "1" if test_mode else "0"}), \
                mock.patch("broker.check_backend_integrity", return_value=[]), \
                mock.patch("broker.auth_mode", return_value=("esudo", ["/usr/bin/sudo", "-n"])):
            return broker.elevate_argv(os.path.join(BACKEND, "ptctl.py"), ["status"])

    def test_log_dir_is_forwarded_through_elevation(self):
        self.assertIn("PIXELTETHER_LOG_DIR", broker.FORWARD_ENV)
        for test_mode in (False, True):
            with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": "/mnt/sdcard/pixeltether/logs"}):
                self.assertIn("PIXELTETHER_LOG_DIR=/mnt/sdcard/pixeltether/logs", self.argv(test_mode))

    def test_invalid_log_dir_is_not_forwarded(self):
        for bad in ("relative", "/x\ny", "/a/../etc"):
            for test_mode in (False, True):
                with mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": bad}):
                    argv = self.argv(test_mode)
                self.assertFalse([a for a in argv if a.startswith("PIXELTETHER_LOG_DIR")], repr(bad))


if __name__ == "__main__":
    unittest.main()
