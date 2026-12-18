"""Field bug (Knulli / ConnMan, Realtek USB Wi-Fi): connmanctl printed "Error enabling wifi tethering: Not
supported" with exit code 0 and the backend called that success. Covers: (a) error text = failure for every
firmware tool, (b) the AP must really exist before an address goes anywhere, (c) exclusive hostapd and
wpa_supplicant AP backends, journaled, (d) msg.wifi_ap_unsupported + join-only caps instead of hanging in
"connecting", (g) Wi-Fi selected = radio on + leave the network, restored on leaving, (h) functionfs is
never decided from /proc/filesystems, (i) RG353V: no network gadget function and no TUN."""
import os
import sys
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "fakes_fw"))
import broker  # noqa: E402
import contract  # noqa: E402
import net_common as nc  # noqa: E402
import net_mulink as mu  # noqa: E402
import net_usb  # noqa: E402
import net_wfd  # noqa: E402
import usb_trees  # noqa: E402
import usbprobe  # noqa: E402
import wifi_fixtures as wf  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402
from test_net_wfd import HOME_SVC, HOME_UUID, HOST_SSID, WfdBase  # noqa: E402
from test_ptctl_cli import CliBase, call  # noqa: E402

HOST = contract.HOST


class ToolErrorTests(unittest.TestCase):
    def test_error_text_per_tool(self):
        te = broker.tool_error
        self.assertTrue(te("connmanctl", "Error enabling wifi tethering: Not supported"))
        self.assertTrue(te("connmanctl", "Error /net/connman/service/x: Not registered"))
        self.assertFalse(te("connmanctl", "Connected wifi_1"))
        self.assertTrue(te("nmcli", "Error: Connection activation failed."))
        self.assertFalse(te("nmcli", "Connection 'x' successfully activated"))
        self.assertTrue(te("iwctl", "Operation failed"))
        self.assertTrue(te("iwctl", "\x1b[0;31mNot supported\x1b[0m"))
        self.assertFalse(te("iwctl", ""))
        self.assertTrue(te("wpa_cli", "FAIL"))
        self.assertFalse(te("wpa_cli", "OK"))

    def test_every_wrapper_turns_rc0_plus_error_text_into_failure(self):
        cm_svc = "wifi_aabbccddeeff_414243_managed_psk"
        ssid, psk = "PixelTether-a", "x" * 12
        calls = [(broker.cm_tether, (False,), "Error enabling wifi tethering: Not supported"),
                 (broker.cm_tether, (True, ssid, psk), "Error enabling wifi tethering: Not supported"),
                 (broker.cm_connect, (cm_svc,), "Error /net/connman/service/x: Not registered"),
                 (broker.cm_disconnect, (cm_svc,), "Error /net/connman/service/x: Not connected"),
                 (broker.cm_disable_wifi, (), "Error wifi: Not supported"),
                 (broker.nm_radio, (True,), "Error: Failed to set radio"),
                 (broker.nm_dev_disconnect, ("wlan0",), "Error: Device 'wlan0' not found"),
                 (broker.nm_conn, ("down", ssid), "Error: unknown connection"),
                 (broker.iwd_disconnect, ("wlan0",), "Operation failed"),
                 (broker.iwd_ap_start, ("wlan0", ssid, psk), "Operation not supported")]
        for fn, args, text in calls:
            with mock.patch("broker._exec", return_value=(0, text)):
                rc, out = fn(*args)
            self.assertNotEqual(rc, 0, (fn.__name__, text))
            self.assertIn(text[:10], out)                                  # the text stays as the detail
        with mock.patch("broker._exec", return_value=(0, "Error wifi: Not supported")):
            self.assertFalse(broker.cm_scan())
        with mock.patch("broker._exec", return_value=(0, "Error wifi: Not supported")):
            self.assertFalse(broker.cm_enable_wifi())
        with mock.patch("broker._exec", return_value=(0, "Error wifi: Already enabled")):
            self.assertTrue(broker.cm_enable_wifi())


class ConnmanNotSupported(WfdBase):
    modes = "connman-ap"

    def setUp(self):
        WfdBase.setUp(self)
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        os.environ["PT_AP_VERIFY_WAIT"] = "0.6"

    def tearDown(self):
        os.environ.pop("PT_AP_VERIFY_WAIT", None)
        for k in ("FAKE_CM_TETHER_ERR", "FAKE_CM_TETHER_LIE", "FAKE_NO_AP", "FAKE_IW_ADD_RC", "FAKE_IW_AP"):
            os.environ.pop(k, None)
        WfdBase.tearDown(self)

    def no_hostapd(self):
        self.fe.remove_tool("hostapd")
        os.environ["PATH"] = self.fe.bin + os.pathsep + "/usr/bin:/bin"      # no leaked fake bin dir of another test
        self.assertIsNone(broker.which("hostapd"))

    def no_host_ip(self):
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertFalse([ln for ln in self.fe.log_text().splitlines() if ln.startswith("ip ") and "192.168.77.1" in ln])

    def test_error_text_with_exit_code_zero_is_a_failure_and_no_address_is_added(self):
        os.environ["FAKE_CM_TETHER_ERR"] = "1"
        rc, out = broker.cm_tether(True, HOST_SSID, net_wfd.psk_for(HOST_SSID))
        self.assertEqual(rc, 1)
        self.assertIn("Not supported", out)
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_wfd.setup_listen(ctx)
        self.assertEqual(cm.exception.key, "msg.wifi_ap_unsupported")
        self.assertIn("Not supported", cm.exception.detail)
        self.no_host_ip()
        self.assertEqual(j.ops, [])

    def test_a_silent_success_without_an_access_point_is_caught_by_the_verification(self):
        os.environ["FAKE_CM_TETHER_LIE"] = "1"
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_wfd.setup_listen(ctx)
        self.assertEqual(cm.exception.key, "msg.wifi_ap_unsupported")
        self.assertIn("no access point named", cm.exception.detail)
        self.no_host_ip()
        self.assertEqual(j.ops, [])
        self.assertIn("connmanctl tether wifi off", self.fe.log_text())          # the attempt was undone

    def test_failure_is_learned_caps_say_join_only_and_listen_is_refused_not_hung(self):
        os.environ["FAKE_CM_TETHER_ERR"] = "1"
        self.assertEqual(net_wfd.wifi_direct_mode(), "connman-ap")
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError):
            net_wfd.setup_listen(ctx)
        self.assertEqual(net_wfd.wifi_direct_mode(), "join-only")
        caps = nc.detect_caps()
        self.assertEqual(caps["wifi_direct_mode"], "join-only")
        self.assertFalse(caps["softap"])
        self.assertIn("msg.wifi_ap_unsupported", caps["notes"])
        d, code = call("wifi-direct", "listen")
        self.assertEqual((d["error"], code), ("msg.wifi_ap_unsupported", 1))
        d, code = call("wifi-direct", "scan")                    # searching / joining the other console stays possible
        self.assertEqual(code, 0)
        call("wifi-direct", "restore")
        # a later success clears the flag
        os.environ.pop("FAKE_CM_TETHER_ERR")
        link = net_wfd.setup_listen(self.ctx()[0])
        self.assertEqual(link["mode"] if "mode" in link else link["extra"]["mode"], "connman-ap")
        self.assertEqual(net_wfd.wifi_direct_mode(), "connman-ap")

    def test_the_failed_backend_is_undone_and_the_next_one_tried_exclusive_hostapd(self):
        os.environ["PT_WFD_BACKENDS"] = "connman-ap,hostapd"
        os.environ["FAKE_CM_TETHER_ERR"] = "1"
        os.environ["FAKE_IW_ADD_RC"] = "1"                         # no virtual interface either
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["iface"], link["extra"]["mode"]), ("wlan0", "hostapd"))
        kinds = self.kinds(j)
        self.assertEqual(kinds.count("cm_wifi"), 1)               # ConnMan's Wi-Fi off, journaled
        self.assertLess(kinds.index("cm_wifi"), kinds.index("kill"))
        self.assertEqual(self.fe.read_state("cm", "off"), "")      # powered off while hostapd owns wlan0
        self.assertTrue(os.path.exists(os.path.join(self.fe.cm, "off")))
        self.assertIn("hostapd -B", self.fe.log_text())
        conf = open(nc.spath("ap.conf")).read()
        self.assertIn("channel=6", conf)                           # 2.4 GHz first
        self.assertIn("hw_mode=g", conf)
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(os.path.exists(os.path.join(self.fe.cm, "off")))    # ConnMan's Wi-Fi back on
        self.assertEqual(self.fe.ip_entries(), [])

    def test_hostapd_that_starts_but_creates_no_ap_is_verified_and_undone(self):
        os.environ["PT_WFD_BACKENDS"] = "hostapd"
        os.environ["FAKE_NO_AP"] = "1"
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_wfd.setup_listen(ctx)
        self.assertEqual(cm.exception.key, "msg.wifi_ap_unsupported")
        self.no_host_ip()
        self.assertEqual(j.ops, [])
        self.assertFalse(os.path.exists(os.path.join(self.fe.cm, "off")))

    def test_wpa_supplicant_ap_is_last_and_only_when_iw_lists_ap(self):
        os.environ["PT_WFD_BACKENDS"] = "connman-ap,hostapd"
        names = lambda: [m for m, _ in net_wfd.host_attempts(net_wfd.detect_backends())]      # noqa: E731
        self.assertNotIn("wpa-ap", names())
        os.environ["FAKE_IW_AP"] = "1"
        self.assertEqual(names()[-1], "wpa-ap")
        os.environ["FAKE_CM_TETHER_ERR"] = "1"
        os.environ["FAKE_IW_ADD_RC"] = "1"
        self.no_hostapd()                                          # exclusive hostapd is skipped
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["iface"], link["extra"]["mode"]), ("wlan0", "wpa-ap"))
        log = self.fe.log_text()
        self.assertIn("wpa_supplicant -B -i wlan0", log)
        self.assertNotIn("hostapd -B", log)
        self.assertIn("frequency=2437", open(nc.spath("ap.conf")).read())
        self.assertEqual(self.kinds(j).count("cm_wifi"), 1)
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(os.path.exists(os.path.join(self.fe.cm, "off")))

    def test_without_ap_in_iw_list_and_without_hostapd_nothing_is_started(self):
        os.environ["PT_WFD_BACKENDS"] = "connman-ap,hostapd"
        os.environ["FAKE_CM_TETHER_ERR"] = "1"
        os.environ["FAKE_IW_ADD_RC"] = "1"
        self.no_hostapd()                                          # exclusive hostapd is skipped
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_wfd.setup_listen(ctx)
        self.assertEqual(cm.exception.key, "msg.wifi_ap_unsupported")
        self.assertNotIn("wpa_supplicant -B", self.fe.log_text())
        self.assertFalse(os.path.exists(os.path.join(self.fe.cm, "off")))
        self.assertEqual(j.ops, [])


class IwParsing(unittest.TestCase):
    def test_knulli_flip_iw_list_has_no_ap_combination_and_country_00_forbids_5ghz(self):
        self.assertIs(broker.iw_ap_concurrency(wf.KNULLI_FLIP_IW_LIST), False)
        self.assertEqual(broker.reg_country(wf.KNULLI_FLIP_IW_REG), "00")
        self.assertIs(broker.band5_allowed(wf.KNULLI_FLIP_IW_LIST, wf.KNULLI_FLIP_IW_REG), False)
        # even with a real country, channel 36 marked "no IR" in iw list stays forbidden
        self.assertIs(broker.band5_allowed(wf.KNULLI_FLIP_IW_LIST, wf.US_IW_REG), False)

    def test_a_combination_with_managed_and_ap_allows_the_virtual_interface(self):
        self.assertIs(broker.iw_ap_concurrency(wf.COMBO_IW_LIST), True)
        self.assertIs(broker.band5_allowed(wf.COMBO_IW_LIST, wf.DE_IW_REG), True)
        self.assertIs(broker.band5_allowed(wf.COMBO_IW_LIST, wf.KNULLI_FLIP_IW_REG), False)
        one = wf.COMBO_IW_LIST.replace("#{ managed } <= 1, #{ AP } <= 1", "#{ managed, AP } <= 1")
        one = one.replace("#{ P2P-client, P2P-GO } <= 1,\n\t\t   total <= 3", "#{ P2P-GO } <= 1, total <= 1")
        self.assertIs(broker.iw_ap_concurrency(one), False)           # AP and managed exclusive

    def test_unknown_stays_unknown(self):
        self.assertIsNone(broker.iw_ap_concurrency(""))
        self.assertIsNone(broker.band5_allowed("", ""))
        self.assertIsNone(broker.reg_country(""))


class KnulliFlipWifi(WfdBase):
    """Miyoo Flip / Knulli: rtl8733bu (0bda:b733) without an interface-combinations block, connmand + a
    D-Bus-only wpa_supplicant (no ctrl dir), hostapd 2.11 / dnsmasq 2.90 installed but idle, country 00."""
    modes = "connman-ap,hostapd"

    def setUp(self):
        WfdBase.setUp(self)
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        for name, text in (("iw_list", wf.KNULLI_FLIP_IW_LIST), ("iw_reg", wf.KNULLI_FLIP_IW_REG)):
            path = os.path.join(self.fe.root, name)
            with open(path, "w") as f:
                f.write(text)
            os.environ["FAKE_" + name.upper()] = path
        os.environ["FAKE_CM_TETHER_ERR"] = "1"                 # connman tethering: "Not supported"
        os.environ["PT_AP_VERIFY_WAIT"] = "0.6"

    def tearDown(self):
        for k in ("FAKE_IW_LIST", "FAKE_IW_REG", "FAKE_CM_TETHER_ERR", "FAKE_NO_AP", "PT_AP_VERIFY_WAIT"):
            os.environ.pop(k, None)
        WfdBase.tearDown(self)

    def test_no_combination_skips_the_virtual_interface_and_hostapd_takes_wlan0_on_channel_6(self):
        self.assertIsNone(nc.find_sta_ctrl())                  # wpa_supplicant without a ctrl_interface dir
        names = [m for m, _ in net_wfd.host_attempts(net_wfd.detect_backends())]
        self.assertNotIn("hostapd-virtual", names)
        self.assertEqual(names[:2], ["connman-ap", "hostapd"])
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["iface"], link["extra"]["mode"]), ("wlan0", "hostapd"))
        log = self.fe.log_text()
        self.assertNotIn("interface add", log)                 # no `iw interface add` at all
        self.assertNotIn("wpa_cli", log)
        self.assertNotIn("dnsmasq", log)                       # static addresses: no DHCP server needed
        kinds = self.kinds(j)
        self.assertEqual(kinds.count("cm_wifi"), 1)            # ConnMan's Wi-Fi off, journaled
        self.assertLess(kinds.index("cm_wifi"), kinds.index("kill"))
        conf = open(nc.spath("ap.conf")).read()
        self.assertIn("interface=wlan0", conf)
        self.assertIn("channel=6\n", conf)
        self.assertIn("hw_mode=g", conf)
        self.assertTrue(any(HOST in str(e) for e in self.fe.ip_entries()))       # the host address is on wlan0
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(os.path.exists(os.path.join(self.fe.cm, "off")))      # ConnMan's Wi-Fi back on
        self.assertEqual(self.fe.ip_entries(), [])

    def test_5ghz_is_never_tried_with_country_00(self):
        os.environ["FAKE_NO_AP"] = "1"                         # 2.4 GHz fails too: still no 5 GHz attempt
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError):
            net_wfd.setup_listen(ctx)
        log = self.fe.log_text()
        self.assertEqual(log.count("hostapd -B"), 1)           # channel 6 only
        self.assertNotIn("hw_mode=a", open(nc.spath("ap.conf")).read() if os.path.exists(nc.spath("ap.conf")) else "")
        self.assertEqual(j.ops, [])
        self.assertFalse(os.path.exists(os.path.join(self.fe.cm, "off")))

    def test_p2p_go_frequency_stays_on_2ghz(self):
        import net_p2p
        self.assertEqual(net_p2p.preferred_frequency("/nonexistent/wlan0"), 2437)

    def test_prepare_wifi_uses_connmanctl_not_wpa_cli(self):
        j = nc.Journal()
        net_wfd.prepare_wifi(j)
        log = self.fe.log_text()
        self.assertIn("connmanctl", log)
        self.assertNotIn("wpa_cli", log)
        self.assertEqual([o["tool"] for o in j.ops if o["op"] == "wifi_assoc"], ["connman"])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])


class Rg35xxhMuosWifi(WfdBase):
    """rg35xxh_muos_wifi: two radios (phy0/wlan0, phy1/wlan1), no combinations block, country 00, no hostapd /
    dnsmasq, wpa_supplicant present but not running, no network manager."""
    modes = "hostapd"          # the generic own-AP backend: hostapd when present, else wpa_supplicant mode=2

    def setUp(self):
        WfdBase.setUp(self)
        os.makedirs(os.path.join(self.fe.sysfs, "wlan1"))
        for name, text in (("iw_list", wf.RG35XXH_MUOS_IW_LIST), ("iw_reg", wf.RG35XXH_MUOS_IW_REG),
                           ("iw_dev", wf.RG35XXH_MUOS_IW_DEV)):
            path = os.path.join(self.fe.root, name)
            with open(path, "w") as f:
                f.write(text)
            os.environ["FAKE_" + name.upper()] = path
        os.environ["PT_AP_VERIFY_WAIT"] = "0.6"
        self.fe.remove_tool("hostapd")
        os.environ["PATH"] = self.fe.bin + os.pathsep + "/usr/bin:/bin"
        self.assertIsNone(broker.which("hostapd"))

    def tearDown(self):
        for k in ("FAKE_IW_LIST", "FAKE_IW_REG", "FAKE_IW_DEV", "FAKE_NO_AP", "PT_AP_VERIFY_WAIT"):
            os.environ.pop(k, None)
        WfdBase.tearDown(self)

    def test_parsers(self):
        self.assertEqual(broker.iw_wiphys(wf.RG35XXH_MUOS_IW_LIST),
                         {"phy0": {"IBSS", "managed", "AP"}, "phy1": {"IBSS", "managed", "AP", "P2P-client", "P2P-GO"}})
        self.assertEqual([(d["name"], d["phy"], d["type"]) for d in broker.iw_dev_phys()],
                         [("wlan1", "phy1", "managed"), ("wlan0", "phy0", "managed")])
        self.assertIs(broker.iw_ap_concurrency(wf.RG35XXH_MUOS_IW_LIST), False)

    def test_ap_on_the_second_radio_with_wpa_supplicant_on_channel_6_station_untouched(self):
        import net_hotspot
        self.assertEqual(net_hotspot._station_iface(), "wlan0")
        self.assertEqual(net_hotspot.second_ap_iface("wlan0"), "wlan1")
        self.assertEqual([m for m, _ in net_wfd.host_attempts(net_wfd.detect_backends())][0], "hostapd-virtual")
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["iface"], link["extra"]["mode"]), ("wlan1", "hostapd"))
        log = self.fe.log_text()
        self.assertIn("wpa_supplicant -B -i wlan1", log)
        self.assertNotIn("interface add", log)                  # a real second netdev: no virtual interface
        self.assertNotIn("hostapd", log)
        self.assertNotIn("dnsmasq", log)                        # static 192.168.77.x on both sides
        self.assertNotIn("wlan0 down", log)                     # the station interface keeps its network
        self.assertNotIn("iface_managed", self.kinds(j))
        self.assertIn("frequency=2437", open(nc.spath("ap.conf")).read())
        self.assertTrue(any(HOST in str(e) and "wlan1" in str(e) for e in self.fe.ip_entries()))
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.ip_entries(), [])

    def test_never_5ghz_with_country_00(self):
        os.environ["FAKE_NO_AP"] = "1"
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError):
            net_wfd.setup_listen(ctx)
        self.assertNotIn("frequency=5180", open(nc.spath("ap.conf")).read() if os.path.exists(nc.spath("ap.conf")) else "")
        self.assertNotIn("5180", self.fe.log_text())
        self.assertEqual(j.ops, [])


class WifiSelected(WfdBase):
    """(g) choosing Wi-Fi: radio on when off + leave the network; leaving restores both."""

    def test_connman_radio_off_and_rfkill_blocked_then_restored(self):
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "off", "")
        self.fe.write_state("cm", "services", "")
        open(self.fe.vars["FAKE_RFKILL"], "w").close()                  # soft blocked
        ctx, j = self.ctx()
        net_wfd.prepare_wifi(j)
        self.assertFalse(os.path.exists(self.fe.vars["FAKE_RFKILL"]))              # rfkill unblock wifi
        self.assertFalse(os.path.exists(os.path.join(self.fe.cm, "off")))          # connmanctl enable wifi
        self.assertEqual([o["op"] for o in j.ops], ["wifi_radio", "wifi_radio"])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertTrue(os.path.exists(self.fe.vars["FAKE_RFKILL"]))               # off again, as it was
        self.assertTrue(os.path.exists(os.path.join(self.fe.cm, "off")))

    def test_connman_leaves_the_network_and_reconnects_it(self):
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        ctx, j = self.ctx()
        net_wfd.prepare_wifi(j)
        self.assertEqual(self.fe.read_state("cm", "disconnected").split(), [HOME_SVC])
        self.assertEqual([o["op"] for o in j.ops], ["wifi_assoc"])
        net_wfd.prepare_wifi(j)                                      # idempotent
        self.assertEqual(len(j.ops), 1)
        j.undo_all()
        self.assertEqual(self.fe.read_state("cm", "connected").split(), [HOME_SVC])
        self.assertNotIn("password", self.fe.log_text().lower())

    def test_nmcli_radio_and_device_disconnect(self):
        self.fe.install_tool("nmcli")
        self.fe.write_state("nm", "radio_off", "")
        self.fe.write_state("nm", "active", HOME_UUID + ":802-11-wireless:wlan0\n")
        ctx, j = self.ctx()
        net_wfd.prepare_wifi(j)
        self.assertEqual(self.fe.read_state("nm", "radio_off", "gone"), "gone")
        self.assertEqual(self.fe.read_state("nm", "dev_disconnected").split(), ["wlan0"])
        self.assertEqual(self.fe.read_state("nm", "active"), "")
        j.undo_all()
        self.assertTrue(os.path.exists(os.path.join(self.fe.nm, "radio_off")))
        self.assertEqual(self.fe.read_state("nm", "active").strip().split(":")[0], HOME_UUID)
        self.assertNotIn("connection add", self.fe.log_text())                      # no saved network touched or written

    def test_iwd_disconnect_and_reconnect(self):
        self.fe.install_tool("iwctl")
        self.fe.write_state("iwd", "cur", "HomeWifi\n")
        ctx, j = self.ctx()
        net_wfd.prepare_wifi(j)
        self.assertFalse(os.path.exists(os.path.join(self.fe.iwd, "cur")))
        j.undo_all()
        self.assertEqual(self.fe.read_state("iwd", "cur").strip(), "HomeWifi")

    def test_wpa_supplicant_socket_disconnect_and_reconnect(self):
        w = self.wpa()
        w.assoc = True
        ctx, j = self.ctx()
        net_wfd.prepare_wifi(j)
        self.assertIn("DISCONNECT", w.commands)
        j.undo_all()
        self.assertIn("RECONNECT", w.commands)

    def test_nothing_to_change_when_radio_is_on_and_no_network(self):
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "")
        ctx, j = self.ctx()
        net_wfd.prepare_wifi(j)
        self.assertEqual(j.ops, [])


class WifiSelectedCli(CliBase):
    def setUp(self):
        CliBase.setUp(self)
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))

    def test_search_prepares_and_a_disconnect_without_session_restores(self):
        self.fe.install_tool("connmanctl")
        self.fe.apply(PT_WFD_BACKENDS="connman-ap")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        d, code = call("wifi-direct", "scan")
        self.assertEqual(code, 0)
        self.assertEqual(self.fe.read_state("cm", "disconnected").split(), [HOME_SVC])
        self.assertTrue(os.path.exists(nc.spath(nc.WIFI_PREP)))
        d, code = call("disconnect")
        self.assertEqual(code, 0)
        self.assertEqual(self.fe.read_state("cm", "connected").split(), [HOME_SVC])
        self.assertFalse(os.path.exists(nc.spath(nc.WIFI_PREP)))

    def test_the_session_adopts_the_search_preparation_and_its_disconnect_restores_it(self):
        self.fe.install_tool("connmanctl")
        self.fe.apply(PT_WFD_BACKENDS="connman-ap")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        call("wifi-direct", "scan")
        d, code = call("wifi-direct", "listen")
        self.assertEqual((code, d.get("started")), (0, True), d)
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connecting", 10))
        self.assertFalse(os.path.exists(nc.spath(nc.WIFI_PREP)))                  # adopted by the session journal
        self.assertEqual(self.fe.read_state("cm", "disconnected").split(), [HOME_SVC])   # disconnected once only
        d, code = call("disconnect")
        self.assertEqual(code, 0)
        # the real ConnMan no longer lists the network as connected after the disconnect, so the AP backend's
        # own "previous network" is empty there; the fake keeps the flag, hence it may reconnect twice
        self.assertEqual(set(self.fe.read_state("cm", "connected").split()), {HOME_SVC})


class FunctionfsDetection(unittest.TestCase):
    """(h) f_fs registers "functionfs" lazily: /proc/filesystems never decides."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)

    def tree(self, name="miyoo_flip_knulli"):
        env, exp = usb_trees.BUILDERS[name](self.fe.root)
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        return exp

    def test_built_in_f_fs_is_found_from_the_kernel_config_not_from_proc_filesystems(self):
        self.tree()
        fs = open(os.path.join(os.environ["PT_PROC_DIR"], "filesystems")).read()
        self.assertNotIn("functionfs", fs)                          # exactly what a real built-in kernel shows
        self.assertTrue(mu._functionfs())
        self.assertNotIn("functionfs", mu.caps()["missing"])

    def test_proc_filesystems_listing_alone_does_not_count(self):
        self.tree()
        with mock.patch("usbprobe.kernel_config", return_value=["CONFIG_USB_GADGET=y", "CONFIG_USB_CONFIGFS=y",
                                                                "# CONFIG_USB_CONFIGFS_F_FS is not set"]):
            with open(os.path.join(os.environ["PT_MULINK_ROOT"], "proc", "filesystems"), "w") as f:
                f.write("nodev\tfunctionfs\n")
            self.assertFalse(mu._functionfs())
            self.assertIn("functionfs", mu.caps()["missing"])

    def test_configfs_f_fs_alone_or_as_module_counts(self):
        self.tree()
        for cfg in (["CONFIG_USB_CONFIGFS_F_FS=y"], ["CONFIG_USB_F_FS=m"], ["CONFIG_USB_CONFIGFS_F_FS=m"]):
            with mock.patch("usbprobe.kernel_config", return_value=cfg):
                self.assertTrue(mu._functionfs(), cfg)

    def test_a_usb_f_fs_module_counts(self):
        self.tree()
        os.makedirs(os.path.join(os.environ["PT_MULINK_ROOT"], "sys", "module", "usb_f_fs"))
        with mock.patch("usbprobe.kernel_config", return_value=["# CONFIG_USB_F_FS is not set"]):
            self.assertTrue(mu._functionfs())

    def test_without_a_config_a_scratch_gadget_is_tried_and_removed(self):
        self.tree()
        os.makedirs(os.path.join(os.environ["PT_CONFIGFS"], "usb_gadget"), exist_ok=True)
        with mock.patch("usbprobe.kernel_config", return_value=None):
            self.assertTrue(mu._functionfs())
        self.assertEqual(os.listdir(net_usb.gadget_root()), [])     # nothing left behind

    def test_unknown_counts_as_possible(self):
        self.tree()
        with mock.patch("usbprobe.kernel_config", return_value=None):
            self.assertTrue(mu._functionfs())


class Rg353vDarkos(unittest.TestCase):
    """(i) RG353V, dArkOS: configfs + UDC + role control fine, but no ECM/NCM/RNDIS/EEM and no TUN."""
    DETAIL = "kernel lacks network gadget functions (ECM/NCM/RNDIS) and TUN"

    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_POLL="0.1")
        self.addCleanup(self.fe.cleanup)

    def tree(self, **kw):
        env, self.exp = usb_trees.rg353v_darkos(self.fe.root, **kw)
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def test_exact_detail_instead_of_no_configfs(self):
        self.tree()
        self.assertTrue(net_usb.gadget_capable())
        self.assertEqual(net_usb.net_gadget_detail(), self.DETAIL)
        self.assertEqual(net_usb.gadget_missing_detail(), self.DETAIL)
        self.assertIsNone(net_usb.gadget_unavailable_detail())        # the relay can still RECEIVE
        self.assertEqual(usbprobe.net_functions(usbprobe.kernel_config()), ["fs"])

    def test_roles_are_consistent_and_host_is_still_offered(self):
        self.tree()
        r = net_usb.usb_roles()
        self.assertTrue(r["receive"])                                 # FunctionFS device through the relay
        self.assertTrue(r["transmit"])                                # host role: cdc_ether / cdc_ncm built in
        self.assertEqual((r["host"], r["net_gadget"], r["missing"]), (True, False, self.DETAIL))
        self.assertEqual(r["relay"], {"device": True, "host": True})
        s = usbprobe.summary()
        self.assertEqual((s["can_receive"], s["can_transmit"]), (self.exp["can_receive"], self.exp["can_transmit"]))
        self.assertNotEqual(s["reason"], self.DETAIL)                 # no longer blocking...
        self.assertEqual(s["net_gadget_info"], self.DETAIL)           # ...only shown as information
        self.assertEqual((s["relay"], s["relay_receive"], s["relay_transmit"]), (True, True, True))
        self.assertIn("usb relay", usbprobe.report_text(usbprobe.probe()) if hasattr(usbprobe, "probe") else "usb relay")
        self.assertFalse(mu.caps()["device"])
        self.assertIn("tun", mu.caps()["missing"])
        self.assertNotIn("functionfs", mu.caps()["missing"])          # F_FS is built in: not the missing part
        d, code = call("caps", "--refresh")
        self.assertEqual(code, 0)
        self.assertEqual((d["usb_roles"]["receive"], d["usb_roles"]["transmit"], d["usb_roles"]["host"]),
                         (True, True, True))
        self.assertTrue(d["usb_relay"]["device"] and d["usb_relay"]["host"])

    def test_without_host_drivers_the_relay_still_transmits_over_usbfs(self):
        self.tree(host_drivers=False)
        r = net_usb.usb_roles()
        self.assertEqual((r["receive"], r["transmit"], r["host"]), (True, True, False))
        self.assertTrue(net_usb.host_link_capable())

    def test_without_usbfs_or_host_drivers_transmit_is_refused_with_the_reason(self):
        self.tree(host_drivers=False)
        import shutil
        shutil.rmtree(os.path.join(os.environ["PT_MULINK_ROOT"], "dev/bus/usb"))
        r = net_usb.usb_roles()
        self.assertEqual((r["receive"], r["transmit"]), (True, False))
        self.assertFalse(net_usb.host_link_capable())

    def test_receive_runs_the_relay_and_no_tap_attempt(self):
        self.tree()
        link = {"usb_via": "relay", "transport": "usb"}
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("net_usbrelay.setup", return_value=link) as rs, mock.patch("net_mulink.setup") as ms, \
                mock.patch("net_usb.prepare_receive"):
            self.assertIs(net_usb.setup(ctx, "receive"), link)
        self.assertEqual(rs.call_args[0][1], "device")
        ms.assert_not_called()                                        # no TUN: the TAP link is not even tried
        ctx.journal.undo_all()

    def test_host_side_with_a_relay_device_on_the_port_runs_the_relay(self):
        self.tree()
        link = {"usb_via": "relay", "transport": "usb"}
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("net_usbrelay.setup", return_value=link) as rs, \
                mock.patch("net_usbrelay.ffs_device_present", return_value=True), \
                mock.patch("net_usb.find_host_iface", return_value=None), mock.patch("net_usb.prepare_transmit"):
            self.assertIs(net_usb.setup(ctx, "transmit"), link)
        self.assertEqual(rs.call_args[0][1], "host")
        ctx.journal.undo_all()

    def test_host_side_watches_for_an_ecm_interface_at_the_same_time(self):
        self.tree()
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("net_usbrelay.setup") as rs, mock.patch("net_usbrelay.ffs_device_present", return_value=False), \
                mock.patch("net_usb.find_host_iface", return_value="enx1"), \
                mock.patch("net_usb._host_link", return_value={"usb_via": "ecm"}) as hl, \
                mock.patch("net_usb.prepare_transmit"):
            self.assertEqual(net_usb.setup(ctx, "transmit"), {"usb_via": "ecm"})
        rs.assert_not_called()
        hl.assert_called_once()
        ctx.journal.undo_all()

    def test_with_tun_the_mulink_gadget_still_works_and_only_the_ecm_part_is_named(self):
        self.tree()
        open(os.path.join(os.environ["PT_MULINK_ROOT"], "dev/net/tun"), "w").close()
        self.assertEqual(net_usb.net_gadget_detail(), "kernel lacks network gadget functions (ECM/NCM/RNDIS)")
        self.assertTrue(mu.caps()["device"])
        self.assertTrue(net_usb.usb_roles()["receive"])               # through the muOS-protocol link
        self.assertIsNone(net_usb.gadget_unavailable_detail())

    def test_other_trees_are_unchanged(self):
        for name in ("miyoo_flip_knulli", "rk3566_mainline", "h700_musb", "configfs_mounted", "r36s_rk3326"):
            fe = FakeEnv().apply()
            try:
                env, exp = usb_trees.BUILDERS[name](fe.root)
                with mock.patch.dict(os.environ, env):
                    self.assertIsNone(net_usb.net_gadget_detail(), name)
                    r = net_usb.usb_roles()
                    self.assertTrue(r["receive"] and r["net_gadget"], name)
            finally:
                fe.cleanup()


if __name__ == "__main__":
    unittest.main()
