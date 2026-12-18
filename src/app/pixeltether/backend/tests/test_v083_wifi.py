"""v0.8.3 Settings & status > Wi-Fi (fixtures, no radio): scan parsing per backend (NetworkManager, ConnMan, iwd,
wpa_supplicant, iw dump), the connect commands per backend with the passphrase never in argv nor in the log,
precise result messages, the Wi-Fi baseline update, unsupported setups."""
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import ptlog  # noqa: E402
import wifi_manager as wm  # noqa: E402
import wifi_state  # noqa: E402

SECRET = "s3cr3t pass\"word!"
SSID = "Casa Pérez:5G"
UUID = "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"

NM_SCAN = ("*:Casa Pérez\\:5G:82:WPA2:5180 MHz\n"
           " :Casa Pérez\\:5G:40:WPA2:2437 MHz\n"
           " :Cafe Libre:55:--:2412 MHz\n"
           " :Office:30:WPA3:5745 MHz\n"
           " :Mixed:70:WPA2 WPA3:2462 MHz\n"
           " :Corp:66:WPA2 802.1X:2412 MHz\n"
           " ::50:WPA2:2412 MHz\n"
           " :PixelTether-Alpha-a1b2:90:WPA2:2437 MHz\n")
NM_SAVED = "Casa Pérez\\:5G:%s:802-11-wireless\nWired:11111111-2222-3333-4444-555555555555:802-3-ethernet\n" % UUID
CM_SERVICES = ("*AO Casa Perez          wifi_001122334455_4361736120506572657a_managed_psk\n"
               "    Cafe Libre          wifi_001122334455_43616665204c69627265_managed_none\n"
               "                        wifi_001122334455_hidden_managed_psk\n"
               "    Corp                wifi_001122334455_436f7270_managed_ieee8021x\n")
CM_DETAIL = {"wifi_001122334455_4361736120506572657a_managed_psk": "  Strength = 81\n",
             "wifi_001122334455_43616665204c69627265_managed_none": "  Strength = 33\n"}
IWD_NETS = ("                               Available networks\n"
            "--------------------------------------------------------------------------------\n"
            "      Network name                      Security            Signal\n"
            "--------------------------------------------------------------------------------\n"
            "  \x1b[1;90m> \x1b[0m  Casa Perez                        psk                 -4500\n"
            "      Cafe Libre                        open                -78\n"
            "      Office                            8021x               -60\n")
WPA_SCAN = ("bssid / frequency / signal level / flags / ssid\n"
            "00:11:22:33:44:55\t5200\t-48\t[WPA2-PSK-CCMP][ESS]\tCasa P\\xc3\\xa9rez:5G\n"
            "00:11:22:33:44:56\t2412\t-80\t[ESS]\tCafe Libre\n"
            "00:11:22:33:44:57\t2437\t-60\t[RSN-SAE-CCMP][ESS]\tSolo3\n"
            "00:11:22:33:44:58\t2437\t-60\t[WPA2-PSK-CCMP][ESS]\t\n")
IW_DUMP = ("BSS 00:11:22:33:44:55(on wlan0)\n\tfreq: 5200\n\tsignal: -48.00 dBm\n\tSSID: Casa Perez\n"
           "\tRSN:\t * Version: 1\n\t\t * Authentication suites: PSK\n"
           "BSS 00:11:22:33:44:56(on wlan0)\n\tfreq: 2412\n\tsignal: -80.00 dBm\n\tSSID: Cafe Libre\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for d in ("state", "conf", "connman", "iwd"):
            os.makedirs(os.path.join(self.tmp, d))
        self.env = mock.patch.dict(os.environ, {"PT_STATE_DIR": os.path.join(self.tmp, "state"),
                                                "PIXELTETHER_CONF_DIR": os.path.join(self.tmp, "conf"),
                                                "PT_CONNMAN_DIR": os.path.join(self.tmp, "connman"),
                                                "PT_IWD_DIR": os.path.join(self.tmp, "iwd"), "PT_ALLOW_TEST": "1"})
        self.env.start()
        self.argvs = []

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def logtext(self):
        try:
            return open(ptlog.log_path(), encoding="utf-8").read()
        except OSError:
            return ""

    def assert_secret_hidden(self):
        for a in self.argvs:
            self.assertFalse(any(SECRET in str(x) for x in a), a)
        log = self.logtext()
        self.assertNotIn(SECRET, log)
        self.assertNotIn("s3cr3t", log)
        self.assertNotIn("Pérez", log, "network names are masked in the log")


class Parsing(unittest.TestCase):
    def test_nmcli(self):
        nets = broker.uw_nm_scan("wlan0", NM_SCAN)
        self.assertEqual(nets[0], {"ssid": SSID, "signal": 82, "security": "psk", "freq": 5180, "current": True})
        kinds = {n["ssid"]: n["security"] for n in nets}
        self.assertEqual((kinds["Cafe Libre"], kinds["Office"], kinds["Mixed"], kinds["Corp"]),
                         ("open", "sae", "psk", "eap"))
        self.assertEqual(broker.uw_nm_saved(NM_SAVED), [{"name": SSID, "uuid": UUID}])

    def test_connman(self):
        nets = broker.uw_cm_scan(CM_SERVICES, CM_DETAIL)
        self.assertEqual([(n["ssid"], n["security"], n["signal"], n["saved"], n["current"]) for n in nets],
                         [("Casa Perez", "psk", 81, True, True), ("Cafe Libre", "open", 33, False, False),
                          ("Corp", "eap", None, False, False)])

    def test_iwd(self):
        nets = broker.uw_iwd_scan("wlan0", IWD_NETS, known={"Casa Perez"})
        self.assertEqual([(n["ssid"], n["security"], n["signal"], n["current"], n["saved"]) for n in nets],
                         [("Casa Perez", "psk", -45, True, True), ("Cafe Libre", "open", -78, False, False),
                          ("Office", "eap", -60, False, False)])
        self.assertEqual(broker.iwd_profile_name("Casa Perez"), "Casa Perez")
        self.assertEqual(broker.iwd_profile_name("Café"), "=" + "Café".encode().hex())

    def test_wpa(self):
        nets = wm.wpa_parse_scan(WPA_SCAN)
        self.assertEqual([(n["ssid"], n["freq"], n["security"]) for n in nets],
                         [(SSID, 5200, "psk"), ("Cafe Libre", 2412, "open"), ("Solo3", 2437, "sae")])

    def test_iw_dump_and_bars(self):
        d = broker.uw_iw_dump("wlan0", IW_DUMP)
        self.assertEqual([(x["ssid"], x["freq"], x["signal"], x["security"]) for x in d],
                         [("Casa Perez", 5200, -48, "psk"), ("Cafe Libre", 2412, -80, "open")])
        self.assertEqual([wm.bars(v) for v in (None, 5, 30, 50, 70, 90, -97, -48)], [0, 0, 1, 2, 3, 4, 0, 4])
        self.assertEqual([wm.band(f) for f in (2412, 5180, None, 6100)], ["2.4", "5", None, "6"])

    def test_scan_merged_sorted_one_row_per_name(self):
        with mock.patch.object(wifi_state, "stack", return_value="connman"), \
                mock.patch.object(wm, "station_iface", return_value="wlan0"), \
                mock.patch.object(broker, "uw_cm_scan", return_value=broker.uw_cm_scan(CM_SERVICES, CM_DETAIL)), \
                mock.patch.object(broker, "uw_iw_dump", return_value=broker.uw_iw_dump("wlan0", IW_DUMP)):
            res = wm.scan()
        self.assertTrue(res["supported"])
        self.assertEqual([(n["ssid"], n["band"], n["bars"], n["secure"]) for n in res["networks"]],
                         [("Casa Perez", "5", 4, True), ("Cafe Libre", "2.4", 1, False), ("Corp", None, 0, True)])
        self.assertNotIn("id", res["networks"][0])

    def test_unsupported_setup(self):
        with mock.patch.object(wifi_state, "stack", return_value="none"):
            self.assertEqual(wm.scan()["supported"], False)
            with self.assertRaises(nc.PTError) as cm:
                wm.connect({"ssid": "Home", "password": "12345678", "security": "psk"})
        self.assertEqual(cm.exception.key, "msg.wifi_system_settings")

    def test_messages(self):
        self.assertEqual(wm.classify("Error: Connection activation failed: Secrets were required, but not provided"),
                         "msg.wifi_wrong_password")
        self.assertEqual(wm.classify("Error: No network with SSID 'x' found."), "msg.wifi_out_of_range")
        self.assertEqual(wm.classify("Error: ... IP configuration could not be reserved"), "msg.wifi_dhcp")
        self.assertEqual(wm.classify("Error: Timeout expired (40 seconds)"), "msg.wifi_timeout")
        self.assertEqual(wm.classify("Error: Invalid key"), "msg.wifi_wrong_password")

    def test_validation(self):
        for bad in ("", "-o", "a\nb", "x" * 33, None):
            with self.assertRaises(broker.BrokerError):
                broker.v_user_ssid(bad)
        for bad in ("short", "x" * 64, "ñandú1234", None):
            with self.assertRaises(broker.BrokerError):
                broker.v_user_secret(bad)
        self.assertEqual(broker.v_user_secret("a" * 64), "a" * 64)


class Connect(Base):
    def fake_link(self, ssid=SSID, ip="192.168.1.50"):
        return [mock.patch.object(broker, "uw_link", return_value={"ssid": ssid, "signal_dbm": -50, "freq_mhz": 5180}),
                mock.patch.object(broker, "iface_ipv4s", return_value=[ip] if ip else []),
                mock.patch.object(wm, "_busy", return_value=False),
                mock.patch.object(wm, "station_iface", return_value="wlan0")]

    def run_with(self, patches, fn):
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return fn()

    def test_nmcli_passwd_file_never_argv(self):
        seen_files = []

        def checked(argv, timeout=8, root=True, input=None):
            self.argvs.append(list(argv))
            broker._plain_run(["echo", SSID])                    # logged while masked: <net>, not the name
            if "passwd-file" in argv:
                p = argv[argv.index("passwd-file") + 1]
                seen_files.append((p, open(p).read(), stat.S_IMODE(os.stat(p).st_mode)))
                return 0, "Connection successfully activated"
            if argv[:3] == ["nmcli", "connection", "add"]:
                return 0, "Connection '%s' (%s) successfully added." % (SSID, UUID)
            return 0, ""
        state = {"stack": "nmcli", "radio": True, "network": UUID, "tether": False}
        res = self.run_with(self.fake_link() + [
            mock.patch.object(wifi_state, "stack", return_value="nmcli"),
            mock.patch.object(wifi_state, "read_state", return_value=state),
            mock.patch.object(broker, "uw_nm_saved", return_value=[]),
            mock.patch.object(broker, "_checked", side_effect=checked)],
            lambda: wm.connect({"ssid": SSID, "password": SECRET, "security": "psk"}))
        self.assertEqual((res["connected"], res["ip"]), (True, "192.168.1.50"))
        add = self.argvs[0]
        self.assertEqual(add[add.index("wifi-sec.key-mgmt") + 1], "wpa-psk")
        self.assertEqual(add[add.index("connection.autoconnect") + 1], "yes")
        self.assertEqual(self.argvs[1][:6], ["nmcli", "-w", "40", "connection", "up", "uuid"])
        p, content, mode = seen_files[0]
        self.assertEqual((content, mode), ("802-11-wireless-security.psk:%s\n" % SECRET, 0o600))
        self.assertFalse(os.path.exists(p), "deleted right after")
        self.assert_secret_hidden()
        b = wifi_state.load()
        self.assertEqual((b["state"]["network"], b["overrides"]["network"]), (UUID, True), "the new baseline")

    def test_nmcli_wrong_password_deletes_the_new_profile(self):
        def checked(argv, timeout=8, root=True, input=None):
            self.argvs.append(list(argv))
            if argv[:3] == ["nmcli", "connection", "add"]:
                return 0, "Connection 'x' (%s) successfully added." % UUID
            if "up" in argv:
                return 4, "Error: Connection activation failed: Secrets were required, but not provided."
            return 0, ""
        execs = []
        with self.assertRaises(nc.PTError) as cm:
            self.run_with(self.fake_link() + [
                mock.patch.object(wifi_state, "stack", return_value="nmcli"),
                mock.patch.object(wifi_state, "read_state", return_value={"radio": True}),
                mock.patch.object(broker, "uw_nm_saved", return_value=[]),
                mock.patch.object(broker, "_exec", side_effect=lambda a, *k, **kw: execs.append(a) or (0, "")),
                mock.patch.object(broker, "_checked", side_effect=checked)],
                lambda: wm.connect({"ssid": SSID, "password": SECRET, "security": "psk"}))
        self.assertEqual(cm.exception.key, "msg.wifi_wrong_password")
        self.assertIn(["nmcli", "connection", "delete", "uuid", UUID], execs)
        self.assertEqual(os.listdir(os.path.join(self.tmp, "state")).count("nm-passwd-%d" % os.getpid()), 0)
        self.assert_secret_hidden()

    def test_iwd_psk_profile(self):
        def checked(argv, timeout=8, root=True, input=None):
            self.argvs.append(list(argv))
            return 0, ""
        self.run_with(self.fake_link() + [
            mock.patch.object(wifi_state, "stack", return_value="iwd"),
            mock.patch.object(wifi_state, "read_state", return_value={"radio": True, "network": SSID}),
            mock.patch.object(broker.time, "sleep"),
            mock.patch.object(broker, "_checked", side_effect=checked)],
            lambda: wm.connect({"ssid": SSID, "password": SECRET, "security": "psk"}))
        f = os.path.join(self.tmp, "iwd", broker.iwd_profile_name(SSID) + ".psk")
        self.assertEqual(open(f).read(), "[Security]\nPassphrase=%s\n" % SECRET)
        self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)
        self.assertEqual(self.argvs, [["iwctl", "station", "wlan0", "connect", SSID]])
        self.assert_secret_hidden()

    def test_connman_provisioning_file(self):
        svc = {"ssid": SSID, "id": "wifi_001122334455_%s_managed_psk" % SSID.encode().hex(), "security": "psk"}

        def checked(argv, timeout=8, root=True, input=None):
            self.argvs.append(list(argv))
            return 0, ""
        self.run_with(self.fake_link() + [
            mock.patch.object(wifi_state, "stack", return_value="connman"),
            mock.patch.object(wifi_state, "read_state", return_value={"radio": True, "network": svc["id"]}),
            mock.patch.object(broker, "uw_cm_scan", return_value=[svc]),
            mock.patch.object(broker, "_checked", side_effect=checked)],
            lambda: wm.connect({"ssid": SSID, "password": SECRET, "security": "psk"}))
        files = os.listdir(os.path.join(self.tmp, "connman"))
        self.assertEqual(len(files), 1)
        f = os.path.join(self.tmp, "connman", files[0])
        self.assertIn("Passphrase = %s\n" % SECRET, open(f).read())
        self.assertIn("SSID = %s\n" % SSID.encode().hex(), open(f).read())
        self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)
        self.assertEqual(self.argvs, [["connmanctl", "connect", svc["id"]]])
        self.assert_secret_hidden()

    def test_wpa_socket_only(self):
        sent = []

        class FakeCtrl(object):
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def cmd(self, c):
                broker.check_wpa_command(c)
                sent.append(c)
                if c == "LIST_NETWORKS":
                    return "network id / ssid / bssid / flags\n0\tOld\tany\t[DISABLED]\n1\tHome\tany\t"
                if c == "ADD_NETWORK":
                    return "2"
                if c == "STATUS":
                    return "wpa_state=COMPLETED\nssid=x"
                return "OK"

            def ok(self, c):
                assert self.cmd(c) == "OK"
        res = self.run_with(self.fake_link() + [
            mock.patch.object(wifi_state, "stack", return_value="wpa"),
            mock.patch.object(wifi_state, "read_state", return_value={"radio": True, "network": "wpa"}),
            mock.patch.object(nc, "find_sta_ctrl", return_value="/x/wlan0"),
            mock.patch.object(nc, "Ctrl", FakeCtrl)],
            lambda: wm.connect({"ssid": SSID, "password": SECRET, "security": "psk"}))
        self.assertTrue(res["saved"])
        self.assertIn("SET_NETWORK 2 ssid %s" % SSID.encode().hex(), sent)
        self.assertIn('SET_NETWORK 2 psk "%s"' % SECRET, sent)
        self.assertIn("ENABLE_NETWORK 1", sent, "the other enabled network is enabled again")
        self.assertNotIn("ENABLE_NETWORK 0", sent, "a disabled one stays disabled")
        self.assertEqual(sent[-1], "SAVE_CONFIG")
        self.assert_secret_hidden()

    def test_dhcp_failure_and_timeout(self):
        with self.assertRaises(nc.PTError) as cm:
            self.run_with(self.fake_link(ssid="Open", ip=None) + [
                mock.patch.object(wifi_state, "stack", return_value="iwd"),
                mock.patch.object(wifi_state, "read_state", return_value={"radio": True}),
                mock.patch.object(wm, "DHCP_WAIT", 0.0),
                mock.patch.object(broker, "_checked", return_value=(0, ""))],
                lambda: wm.connect({"ssid": "Open", "security": "open"}))
        self.assertEqual(cm.exception.key, "msg.wifi_dhcp")

    def test_busy_link_refused(self):
        with mock.patch.object(wm, "_busy", return_value=True):
            with self.assertRaises(nc.PTError) as cm:
                wm.connect({"ssid": "Home", "password": "12345678", "security": "psk"})
        self.assertEqual(cm.exception.key, "msg.already_active")

    def test_ptctl_reads_stdin(self):
        import ptctl
        got = []
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps({"ssid": SSID, "password": SECRET}))), \
                mock.patch.object(wm, "connect", side_effect=lambda r: got.append(r) or {"connected": True}):
            out, code = ptctl.cmd_wifi(["connect"])
        self.assertEqual((code, got[0]["password"]), (0, SECRET))
        with mock.patch.object(sys, "stdin", io.StringIO("nope")):
            out, code = ptctl.cmd_wifi(["connect"])
        self.assertEqual(out["error"], "msg.bad_args")

    def test_forget_clears_the_baseline_network(self):
        wifi_state._save({"state": {"radio": True, "network": UUID}, "overrides": {}})
        calls = []
        with mock.patch.object(wifi_state, "stack", return_value="nmcli"), \
                mock.patch.object(wm, "_busy", return_value=False), \
                mock.patch.object(wm, "current", return_value={"ssid": SSID}), \
                mock.patch.object(broker, "uw_nm_saved", return_value=[{"name": SSID, "uuid": UUID}]), \
                mock.patch.object(broker, "_checked", side_effect=lambda a, **k: calls.append(a) or (0, "")):
            res = wm.forget({"ssid": SSID})
        self.assertTrue(res["forgotten"])
        self.assertEqual(calls, [["nmcli", "connection", "delete", "uuid", UUID]])
        self.assertIsNone(wifi_state.load()["state"]["network"])


if __name__ == "__main__":
    unittest.main()
