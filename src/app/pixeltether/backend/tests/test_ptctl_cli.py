"""ptctl CLI: JSON contract, error keys, daemon start/stop through the real linkd (fakes only)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import ptctl  # noqa: E402
from fakes import EchoPeer, FakeEnv, free_port, wait_for  # noqa: E402

PEER = "02:00:00:00:00:02"
FIELDS = {"room_band", "room_band_note", "version", "state", "transport", "role", "iface", "local_ip", "peer_ip", "peer_name", "since",
          "rtt_ms", "jitter_ms", "loss_pct", "rom_share", "message", "daemon_pid", "updated", "capabilities",
          "session_key", "paired", "pair_code", "profile", "qos", "protection", "pair", "usb_via", "device_name", "usb_power", "usb_warning", "stale",
          "usb_attach", "usb_detected", "usb_detect_why", "peer_kind", "usb_hint"}


def call(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ptctl.main(list(argv) + ["--json"])
    return json.loads(out.getvalue()), code


class CliBase(unittest.TestCase):
    def setUp(self):
        self.port = str(free_port())
        self.fe = FakeEnv().apply(PT_PORT_DIAG=self.port, PT_PROBE_INTERVAL="0.1", PT_PEER_TIMEOUT="1.5",
                                  PT_TEST_ECHO_BIND="127.0.0.1", PT_TEST_PEER_IP="127.0.0.2",
                                  PT_CONFIRM_TIMEOUT="5")
        self.cleanup = []

    def tearDown(self):
        call("disconnect")
        for c in self.cleanup:
            c()
        self.fe.cleanup()

    def wpa(self, **kw):
        f = self.fe.fake_wpa(**kw)
        self.cleanup.append(f.stop)
        return f

    def echo(self, **kw):
        e = EchoPeer("127.0.0.2", int(self.port), **kw)
        self.cleanup.append(e.stop)
        return e


class BasicTests(CliBase):
    def test_status_idle_has_full_schema(self):
        d, code = call("status")
        self.assertEqual(code, 0)
        self.assertEqual(set(d), FIELDS)
        self.assertEqual((d["state"], d["rom_share"], d["daemon_pid"]), ("idle", True, None))
        self.assertIn("firmware", d["capabilities"])

    def test_caps_json(self):
        d, code = call("caps")
        self.assertEqual(code, 0)
        self.assertEqual(set(d), {"device_name", "root", "sudo", "wifi_p2p", "wifi_direct_mode", "usb_roles", "usb_muos_link", "usb_mulink", "usb_relay", "usb_power", "softap", "usb_gadget", "usb_host_net", "lan", "wifi_adapter", "otg_wifi_dongle", "board",
                                  "firmware", "notes"})
        self.assertTrue(all(isinstance(d[k], bool) for k in ("root", "sudo", "wifi_p2p", "softap", "usb_gadget", "usb_host_net", "lan")))

    def test_board_json(self):
        d, code = call("board")
        self.assertEqual(code, 0)
        b = d["board"]
        self.assertTrue({"r36s", "rk3326_legacy", "family", "port", "port_why"} <= set(b), b)
        self.assertIn(b["port"], ("usb-c", "legacy", "unknown"))
        self.assertIsInstance(b["rk3326_legacy"], bool)
        d, code = call("board", "extra")
        self.assertEqual((d["error"], code), ("msg.bad_args", 2))

    def test_usage_errors(self):
        d, code = call("frobnicate")
        self.assertEqual((d["error"], code), ("msg.bad_args", 2))
        d, code = call("rom-share", "maybe")
        self.assertEqual((d["error"], code), ("msg.bad_args", 2))
        d, code = call("wifi-direct", "connect", "zz:zz")
        self.assertEqual(d["error"], "msg.bad_args")

    def test_stale_status_without_daemon_is_error(self):
        s = nc.Status()
        s.set(state="connected", transport="usb", peer_ip="192.168.77.2")
        s.flush(force=True)
        d, _ = call("status")                       # root: the dead session is cleaned up at once
        self.assertEqual((d["state"], d["message"], d["cleaned_stale"], d["stale"]), ("idle", "msg.disconnected", True, False))

    def test_stale_status_without_daemon_and_without_root_is_reported_stale(self):
        s = nc.Status()
        s.set(state="waiting_usb", transport="usb")
        s.flush(force=True)
        with mock.patch("net_common.is_root", return_value=False), mock.patch("net_common.sudo_ok", return_value=False):
            d, _ = call("status", "--brief")
        self.assertEqual((d["state"], d["message"], d["stale"]), ("error", "msg.link_down", True))
        self.assertNotIn("capabilities", d)           # --brief: no caps, no device name probing

    def test_rom_share_toggle_persists_in_status_file(self):
        d, code = call("rom-share", "on")
        self.assertEqual((d, code), ({"rom_share": True}, 0))
        self.assertTrue(nc.read_json(nc.status_path())["rom_share"])
        self.assertTrue(call("status")[0]["rom_share"])
        call("rom-share", "off")
        self.assertFalse(nc.read_json(nc.status_path())["rom_share"])

    def test_not_root_and_no_sudo(self):
        with mock.patch("net_common.is_root", return_value=False), mock.patch("net_common.sudo_ok", return_value=False):
            d, code = call("lan", "start")
        self.assertEqual((d["error"], code), ("msg.no_root", 1))

    def test_unsupported_reports(self):
        with mock.patch.dict(os.environ, {"PT_WFD_BACKENDS": ""}):       # no P2P and no AP backend
            d, code = call("wifi-direct", "scan")
        self.assertEqual((d["error"], code), ("msg.p2p_unsupported", 1))
        with mock.patch("net_usb.host_net_capable", return_value=False):
            d, _ = call("usb", "start")
        self.assertEqual(d["error"], "msg.usb_unsupported")
        with mock.patch("net_hotspot.softap_possible", return_value=False):
            d, _ = call("hotspot", "start")
        self.assertEqual(d["error"], "msg.softap_unsupported")

    def test_lan_without_route(self):
        os.environ.pop("PT_LAN_LOCAL_IP", None)
        empty = os.path.join(self.fe.root, "route")
        open(empty, "w").write("Iface\n")
        os.environ["PT_PROC_NET_ROUTE"] = empty
        try:
            d, _ = call("lan", "start")
        finally:
            os.environ.pop("PT_PROC_NET_ROUTE")
        self.assertEqual(d["error"], "msg.no_lan")

    def test_diag_needs_a_session(self):
        d, code = call("diag")
        self.assertEqual((d["error"], code), ("msg.not_connected", 1))


class CoresForwardingTests(CliBase):
    def test_unavailable_when_import_fails(self):
        with mock.patch.dict(sys.modules, {"cores": None}):
            d, code = call("cores", "list")
        self.assertEqual((d, code), ({"error": "msg.cores_unavailable"}, 1))

    def test_forwards_argv_and_json(self):
        seen = {}
        stub = types.ModuleType("cores")

        def main(argv):
            seen["argv"] = argv
            return {"installed": [], "available": ["gpsp_pixeltether"]}

        stub.main = main
        with mock.patch.dict(sys.modules, {"cores": stub}):
            d, code = call("cores", "set-default", "gba", "gpsp_pixeltether")
        self.assertEqual(seen["argv"], ["set-default", "gba", "gpsp_pixeltether"])
        self.assertEqual((d["available"], code), (["gpsp_pixeltether"], 0))

    def test_stdout_json_and_exit_code_forwarded(self):
        stub = types.ModuleType("cores")

        def main(argv):
            print(json.dumps({"error": "msg.core_not_found"}))
            return 3

        stub.main = main
        with mock.patch.dict(sys.modules, {"cores": stub}):
            d, code = call("cores", "install", "x")
        self.assertEqual((d, code), ({"error": "msg.core_not_found"}, 3))


class SessionTests(CliBase):
    def test_wifi_direct_scan_via_cli(self):
        self.wpa()
        d, code = call("wifi-direct", "scan")
        self.assertEqual(code, 0)
        # real P2P peers first-class, merged with the PixelTether access point the supplicant also sees
        # v0.9: every entry carries kind ("console" here: no phone room in this scan)
        self.assertEqual([p.get("kind", "console") for p in d["peers"]], ["console", "console"])
        self.assertEqual([{k: v for k, v in p.items() if k != "kind"} for p in d["peers"]],
                         [{"addr": PEER, "name": "PixelTether-000002"},
                          {"addr": "ap:PixelTether-ab12", "name": "ab12", "band": "5"}])

    def test_connect_diag_rom_share_disconnect_cycle(self):
        w = self.wpa()
        self.echo()
        d, code = call("wifi-direct", "connect", PEER)
        self.assertEqual((code, d["started"]), (0, True))
        self.assertTrue(linkd.daemon_alive()[0])
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))
        st, _ = call("status")
        self.assertEqual((st["transport"], st["iface"], st["peer_ip"]), ("wifi-direct", "p2p-wlan0-0", "192.168.77.2"))
        # a second start while active is refused
        self.assertEqual(call("wifi-direct", "connect", PEER)[0]["error"], "msg.already_active")
        self.assertEqual(call("wifi-direct", "scan")[0]["error"], "msg.already_active")
        # rom-share reaches the status file the gpSP core reads, within ~1 s even with a live daemon
        call("rom-share", "on")
        self.assertTrue(wait_for(lambda: nc.read_json(nc.status_path())["rom_share"] is True, 3))
        diag, code = call("diag", "--count", "60")
        self.assertEqual(code, 0)
        self.assertEqual(diag["received"], 60)
        self.assertEqual(diag["loss_pct"], 0.0)
        self.assertEqual(set(diag) >= {"rtt_ms", "jitter_ms", "loss_pct", "cpu_pct"}, True)
        d, code = call("disconnect")
        self.assertEqual((code, d["disconnected"]), (0, True))
        self.assertFalse(linkd.daemon_alive()[0])
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(w.removed_groups, ["p2p-wlan0-0"])
        self.assertEqual(w.device_name, "original-name")
        st = nc.read_json(nc.status_path())
        self.assertEqual((st["state"], st["rom_share"], st["daemon_pid"]), ("idle", True, None))  # sharing back to the default (on)
        self.assertEqual(call("disconnect")[1], 0)       # idempotent

    def test_daemon_survives_ui_exit(self):
        self.fe.apply(PT_WFD_BACKENDS="")          # real P2P listen (no AP backend): waits in "searching"
        self.wpa()
        self.echo()
        # a throw-away "UI" process starts the session and exits immediately
        code = ("import sys; sys.path.insert(0, %r); import ptctl; sys.exit(ptctl.main(['wifi-direct','listen','--json']))"
                % BACKEND)
        ui = subprocess.Popen([sys.executable, "-c", code], env=self.fe.env(), stdout=subprocess.PIPE)
        out, _ = ui.communicate(timeout=20)
        self.assertEqual(json.loads(out)["started"], True)
        self.assertIsNotNone(ui.returncode)
        alive, pid = linkd.daemon_alive()
        self.assertTrue(alive)
        # truly detached: new session, re-parented away from the UI process
        with open("/proc/%d/stat" % pid) as f:
            fields = f.read().rsplit(")", 1)[1].split()
        self.assertNotEqual(int(fields[1]), ui.pid)                 # ppid
        self.assertNotEqual(int(fields[3]), os.getsid(0))           # own session (setsid), not the UI one
        self.assertNotEqual(int(fields[3]), 0)
        u1 = nc.read_json(nc.status_path())["updated"]
        self.assertTrue(wait_for(lambda: nc.read_json(nc.status_path())["updated"] > u1, 3))
        self.assertEqual(call("status")[0]["state"], "searching")
        self.assertEqual(call("disconnect")[1], 0)
        self.assertFalse(linkd.daemon_alive()[0])

    def test_hotspot_start_returns_random_credentials_and_cleans(self):
        self.wpa(name="wlan0", modes="AP")
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))
        self.echo()
        d, code = call("hotspot", "start")
        self.assertEqual(code, 0, d)
        self.assertTrue(d["ssid"].startswith("PixelTether-"))
        self.assertEqual(len(d["passphrase"]), 10)
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))
        st, _ = call("status")
        self.assertEqual(st["hotspot"]["passphrase"], d["passphrase"])
        # request file (which carried the passphrase) is gone; creds only in the 0700 state dir
        self.assertFalse(os.path.exists(os.path.join(self.fe.state, "request.json")))
        d2, _ = call("disconnect")
        self.assertTrue(d2["disconnected"])
        self.assertFalse(os.path.exists(os.path.join(self.fe.state, "hotspot.json")))
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertNotIn("hotspot", call("status")[0])

    def test_usb_start_release_cycle_keeps_gadget_until_release(self):
        self.fe.fake_udc(state="configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        self.echo()
        d, code = call("usb", "start", "--role", "device")
        self.assertEqual((code, d["started"]), (0, True))
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))
        self.assertEqual(call("usb", "release")[0]["error"], "msg.already_active")
        call("disconnect")
        gadget = os.path.join(self.fe.configfs, "usb_gadget", "pixeltether")
        self.assertTrue(os.path.isdir(gadget))
        self.assertEqual(call("usb", "release")[0], {"released": True})
        self.assertFalse(os.path.isdir(gadget))


if __name__ == "__main__":
    unittest.main()
