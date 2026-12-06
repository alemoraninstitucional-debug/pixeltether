"""ptctl v0.7 commands: pair, profile, diag, perms, usb waiting_usb, privilege elevation (fakes only)."""
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import contract  # noqa: E402
import net_common as nc  # noqa: E402
import net_usb  # noqa: E402
import ptctl  # noqa: E402
from fakes import wait_for  # noqa: E402
from test_ptctl_cli import CliBase, call  # noqa: E402

CAPS = ("wifi_direct", "softap", "usb_gadget", "ip_config", "qos", "powersave", "cores_dir_access",
        "default_core_support")


class Connected(CliBase):
    def connect(self, **kw):
        self.echo()
        d, code = call("_test-loopback", "--local", "127.0.0.1", "--peer", "127.0.0.2")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))


class PermsTests(CliBase):
    def test_perms_report_shape(self):
        d, code = call("perms")
        self.assertEqual(code, 0)
        for k in ("firmware", "version", "arch", "retroarch_elf", "euid", "user", "net_manager", "auth") + CAPS:
            self.assertIn(k, d)
        for k in CAPS:
            self.assertRegex(d[k], r"^(ok|missing:.+)$", k)
        self.assertIn(d["auth"], ("root", "esudo", "sudo-n", "none"))
        self.assertEqual(d["euid"], os.geteuid())

    def test_perms_without_privilege(self):
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(os.environ, {"PT_ESUDO": ""}),                 mock.patch("broker._sudo_n_prefix", return_value=None):
            import broker
            broker.reset_cache()
            os.environ.pop("PT_NO_SUDO", None)
            d, _ = call("perms")
            broker.reset_cache()
        self.assertEqual(d["auth"], "none")
        self.assertTrue(d["wifi_direct"].startswith("missing:root"))
        self.assertTrue(d["ip_config"].startswith("missing:root"))

    def test_perms_usb_gadget_reason(self):
        d, _ = call("perms")
        self.assertEqual(d["usb_gadget"], "missing:no_udc")
        self.fe.fake_udc()
        d, _ = call("perms")
        self.assertEqual(d["usb_gadget"], "ok")


class PairProfileTests(CliBase):
    def test_pair_status_without_session(self):
        d, code = call("pair", "status")
        self.assertEqual(code, 0)
        self.assertEqual(d, {"state": "none", "code": None, "local_confirmed": False, "authenticated": False,
                             "seconds_left": None, "error": None})
        self.assertEqual(call("pair", "confirm")[0]["error"], "msg.not_connected")
        self.assertEqual(call("pair", "reject")[0]["error"], "msg.not_connected")
        self.assertEqual(call("pair", "frobnicate")[1], 2)

    def test_profile_offline_stores_preference(self):
        d, code = call("profile", "get")
        self.assertEqual((code, d["profile"], d["session_active"]), (0, "low_latency", False))   # Optimized: the default
        d, code = call("profile", "set", "turbo")
        self.assertEqual((code, d["profile"], d["applied"], d["unsupported"], d["failed"]), (0, "turbo", [], [], []))
        self.assertEqual(call("profile", "get")[0]["profile"], "turbo")
        self.assertEqual(call("profile", "set", "warp")[0]["error"], "msg.bad_args")
        open(os.path.join(self.fe.state, "game_active"), "w").close()
        self.assertEqual(call("profile", "set", "normal")[0], {"error": "msg.session_active"})
        self.assertEqual(call("profile", "get")[0]["session_active"], True)

    def test_pair_and_profile_over_a_live_session(self):
        self.echo()
        call("_test-loopback")
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))
        d, code = call("profile", "get")
        self.assertEqual((code, d), (0, {"profile": "low_latency", "pref": "low_latency", "session_active": False}))
        d, code = call("profile", "set", "low_latency")
        self.assertEqual(code, 0)
        self.assertEqual(set(d) >= {"profile", "applied", "unsupported", "failed"}, True)
        self.assertEqual(call("profile", "get")[0]["profile"], "low_latency")
        # test-loopback runs without pairing
        self.assertEqual(call("pair", "confirm")[0]["error"], "msg.not_connected")


class DiagTests(Connected):
    def test_diag_requires_a_session_and_validates(self):
        self.assertEqual(call("diag")[0]["error"], "msg.not_connected")
        self.assertEqual(call("diag", "--count", "0")[0]["error"], "msg.bad_args")
        self.assertEqual(call("diag", "--pattern", "flood")[0]["error"], "msg.bad_args")
        self.assertEqual(call("diag", "--count", "10", "--seconds", "5")[0]["error"], "msg.bad_args")
        self.assertEqual(call("diag", "status")[0]["state"], "none")
        self.assertEqual(call("diag", "cancel")[0]["error"], "msg.not_connected")

    def test_blocking_diag_returns_ui_shape_and_legacy_fields(self):
        self.connect()
        d, code = call("diag", "--count", "300", "--pattern", "cablelink")
        self.assertEqual(code, 0, d)
        self.assertEqual((d["state"], d["sent"], d["total"]), ("done", 300, 300))
        self.assertEqual(set(d["result"]), {"min", "p50", "p95", "p99", "p999", "max", "jitter", "loss_pct", "dup",
                                            "reorder", "throughput", "cpu", "signal_dbm", "freq_mhz", "width_mhz"})
        self.assertEqual((d["received"], d["loss_pct"]), (300, 0.0))
        for k in ("rtt_ms", "jitter_ms", "cpu_pct"):
            self.assertIn(k, d)
        st, _ = call("diag", "status")
        self.assertEqual((st["state"], st["result"]["loss_pct"]), ("done", 0.0))

    def test_background_status_cancel(self):
        self.connect()
        d, code = call("diag", "--seconds", "30", "--pattern", "input60", "--background")
        self.assertEqual((code, d["started"], d["state"]), (0, True, "running"))
        self.assertTrue(wait_for(lambda: call("diag", "status")[0].get("sent", 0) > 3, 5))
        st, _ = call("diag", "status")
        self.assertEqual(st["state"], "running")
        self.assertGreater(st["elapsed_s"], 0)
        self.assertEqual(call("diag", "--count", "10")[0]["error"], "msg.diag_busy")
        self.assertTrue(call("diag", "cancel")[0]["cancelling"])
        self.assertTrue(wait_for(lambda: call("diag", "status")[0]["state"] == "cancelled", 6))
        self.assertEqual(call("diag", "status")[0]["error"], "msg.diag_cancelled")

    def test_never_auto_starts(self):
        self.connect()
        time.sleep(1)
        self.assertEqual(call("diag", "status")[0]["state"], "none")

    def test_status_never_shows_session_key(self):
        self.connect()
        st, _ = call("status")
        self.assertIsNone(st["session_key"])
        self.assertNotIn("session_key", nc.read_json(nc.status_path()))
        with open(nc.session_path()) as f:
            self.assertRegex(json.load(f)["session_key"], r"^[0-9a-f]{64}$")


class UsbWaitingTests(CliBase):
    def test_waiting_usb_until_cable_then_connected_on_usb_subnet(self):
        self.fe.fake_udc(state="not attached")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        self.echo()
        d, code = call("usb", "start", "--role", "device")
        self.assertEqual((code, d["started"]), (0, True))
        self.assertEqual(d["state"], "waiting_usb")
        self.assertEqual(d["message"], "msg.waiting_usb")
        st, _ = call("status")
        self.assertEqual((st["state"], st["message"]), ("waiting_usb", "msg.waiting_usb"))
        self.fe.fake_udc(state="configured")                      # cable plugged, host enumerated us
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))
        st, _ = call("status")
        exp = contract.usb_link_addresses(contract.peer_mac(net_usb.gadget_host_mac()), net_usb.gadget_host_mac())
        self.assertEqual((st["local_ip"], st["peer_ip"]), exp)
        self.assertEqual(self.fe.ip_entries(), ["usb0 %s/24" % exp[0]])
        call("disconnect")
        self.assertEqual(self.fe.ip_entries(), [])

    def test_unsupported_reports_reason(self):
        with mock.patch("net_usb.host_net_capable", return_value=False):
            d, code = call("usb", "start")
        self.assertEqual((code, d["error"]), (1, "msg.usb_unsupported"))
        self.assertEqual(d["detail"], "no UDC after device role")

    def test_foreign_ipv4_on_the_interface_is_left_alone(self):
        self.fe.fake_udc(state="configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        with open(self.fe.ip_state, "w") as f:
            f.write("usb0 10.55.0.1/24\n")                          # firmware's own device-link address
        d, code = call("usb", "start", "--role", "device")
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "error", 15))
        self.assertEqual(call("status")[0]["message"], "msg.route_conflict")
        self.assertEqual(self.fe.ip_entries(), ["usb0 10.55.0.1/24"])    # untouched, not even brought down
        self.assertNotIn("link set dev usb0 down", self.fe.log_text())


class ElevationTests(unittest.TestCase):
    def test_non_root_without_esudo_is_no_root_and_never_runs_sudo(self):
        with mock.patch("net_common.is_root", return_value=False), mock.patch("net_common.sudo_ok", return_value=False), \
                mock.patch("os.execvp") as ex:
            d, code = call("disconnect")
        self.assertEqual((d["error"], code), ("msg.no_root", 1))
        ex.assert_not_called()

    def test_elevation_uses_the_broker_argv(self):
        with mock.patch("net_common.is_root", return_value=False), mock.patch("net_common.sudo_ok", return_value=True), \
                mock.patch("broker.elevate_argv", return_value=["/usr/bin/sudo", "-n", "x"]) as el, \
                mock.patch("os.execvp") as ex:
            call("disconnect")
        el.assert_called_once()
        ex.assert_called_once_with("/usr/bin/sudo", ["/usr/bin/sudo", "-n", "x"])

    def test_refusal_to_elevate_is_reported(self):
        import broker
        with mock.patch("net_common.is_root", return_value=False), mock.patch("net_common.sudo_ok", return_value=True), \
                mock.patch("broker.elevate_argv", side_effect=broker.BrokerError("msg.no_root", "refusing to elevate: x")), \
                mock.patch("os.execvp") as ex:
            d, code = call("disconnect")
        self.assertEqual((d["error"], code), ("msg.no_root", 1))
        self.assertIn("refusing", d["detail"])
        ex.assert_not_called()


if __name__ == "__main__":
    unittest.main()
