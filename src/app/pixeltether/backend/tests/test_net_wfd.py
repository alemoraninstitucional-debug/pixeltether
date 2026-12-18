"""Wi-Fi Direct without P2P: access-point fallback through NetworkManager / ConnMan / iwd / hostapd,
against fake nmcli, connmanctl, iwctl, hostapd, iw, ip and a fake supplicant (simulation only)."""
import hashlib
import hmac
import os
import re
import shutil
import stat
import sys
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import contract  # noqa: E402
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import net_wfd  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402
from test_ptctl_cli import CliBase, call  # noqa: E402

HOME_UUID = "11111111-2222-4333-8444-555555555555"
HOME_SVC = "wifi_dc85de828967_686f6d6577696669_managed_psk"
HOST_SSID = "PixelTether-Rocknix-1234"
HOST, GUEST = contract.HOST, contract.GUEST


def svc_id(ssid):
    return "wifi_aabbccddeeff_%s_managed_psk" % ssid.encode().hex()


class WfdBase(unittest.TestCase):
    modes = ""

    def setUp(self):
        self.fe = FakeEnv().apply(PT_WFD_BACKENDS=self.modes)
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))
        with open(os.path.join(self.fe.sysfs, "wlan0", "address"), "w") as f:
            f.write("aa:bb:cc:dd:12:34\n")
        self.fakes = []
        p = mock.patch("net_name.device_name", return_value="Rocknix")
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        for f in self.fakes:
            f.stop()
        self.fe.cleanup()

    def wpa(self, **kw):
        w = self.fe.fake_wpa(**kw)
        self.fakes.append(w)
        return w

    def ctx(self):
        j = nc.Journal()
        return nc.Ctx(j), j

    def kinds(self, j):
        return [o["op"] for o in j.ops]


class NamingTests(WfdBase):
    def test_ssid_sanitized_and_at_most_32_bytes(self):
        self.assertEqual(net_wfd.make_ssid("Rg 353V!!"), "PixelTether-Rg353V")
        self.assertEqual(net_wfd.make_ssid(""), "PixelTether-console")
        self.assertEqual(net_wfd.make_ssid("Ünï ✓"), "PixelTether-n")
        self.assertEqual(net_wfd.make_ssid("a;b$(id)\n"), "PixelTether-abid")
        long = net_wfd.make_ssid("x" * 80)
        self.assertEqual(len(long.encode()), 32)
        self.assertTrue(re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", long))
        for n in ("a" * 20, "a" * 21, "my-console_1.2"):
            self.assertLessEqual(len(net_wfd.make_ssid(n).encode()), 32)
            broker.v_ssid(net_wfd.make_ssid(n))          # always acceptable to the broker

    def test_short_name_is_hostname_plus_mac_tail(self):
        self.assertEqual(net_wfd.short_name("wlan0"), "Rocknix-1234")
        with mock.patch("net_name.device_name", return_value="ROCKNIX"):
            self.assertEqual(net_wfd.short_name("wlan0"), "ROCKNIX-1234")
        with mock.patch("net_name.device_name", return_value="a-very-long-hostname-indeed"):
            self.assertEqual(net_wfd.short_name("wlan0"), "a-very-lon-1234")
        self.assertEqual(net_wfd.short_name("nosuch0"), "Rocknix")
        with mock.patch("net_name.device_name", return_value="###"):
            self.assertEqual(net_wfd.short_name(None), "console")

    def test_psk_is_deterministic_and_symmetric(self):
        want = hmac.new(b"PixelTether/wifi-direct-ap/v1", HOST_SSID.encode(), hashlib.sha256).hexdigest()[:16]
        self.assertEqual(net_wfd.psk_for(HOST_SSID), want)
        # the guest only knows the SSID it scanned: same value as the host computed
        scanned = net_wfd.ssid_of_addr(net_wfd.peer_addr(HOST_SSID))
        self.assertEqual(net_wfd.psk_for(scanned), net_wfd.psk_for(HOST_SSID))
        self.assertNotEqual(net_wfd.psk_for(HOST_SSID), net_wfd.psk_for(HOST_SSID + "x"))
        self.assertRegex(net_wfd.psk_for(HOST_SSID), r"^[0-9a-f]{16}$")
        broker.v_psk(net_wfd.psk_for(HOST_SSID))

    def test_peer_address_validation(self):
        self.assertEqual(net_wfd.ssid_of_addr("ap:" + HOST_SSID), HOST_SSID)
        self.assertEqual(net_wfd.display_name(HOST_SSID), "Rocknix-1234")
        for bad in ("ap:", "ap:HomeWifi", "ap:PixelTether-", "02:00:00:00:00:02", None, "ap:PixelTether-a b",
                    "ap:PixelTether-" + "x" * 21, HOST_SSID, "AP:" + HOST_SSID, 5):
            self.assertIsNone(net_wfd.ssid_of_addr(bad), bad)


class DetectionTests(WfdBase):
    modes = "nmcli-ap,connman-ap,iwd-ap,hostapd"

    def setUp(self):
        WfdBase.setUp(self)
        for t in ("nmcli", "connmanctl", "iwctl"):
            self.fe.install_tool(t)

    def order(self):
        return [m for m, _ in net_wfd.detect_backends()]

    def test_order_and_reported_mode(self):
        self.assertEqual(self.order(), ["nmcli-ap", "connman-ap", "iwd-ap", "hostapd"])
        self.assertEqual(net_wfd.wifi_direct_mode(), "nmcli-ap")
        c = nc.detect_caps()
        self.assertEqual((c["wifi_p2p"], c["wifi_direct_mode"]), (True, "nmcli-ap"))
        self.assertNotIn("msg.p2p_unsupported", c["notes"])

    def test_each_backend_is_used_only_when_working(self):
        self.fe.write_state("nm", "stopped", "")                      # NetworkManager installed but not running
        self.assertEqual(self.order(), ["connman-ap", "iwd-ap", "hostapd"])
        os.environ["PT_WFD_BACKENDS"] = "iwd-ap,hostapd"
        self.assertEqual(net_wfd.wifi_direct_mode(), "iwd-ap")
        os.environ["PT_WFD_BACKENDS"] = "hostapd"
        self.assertEqual(net_wfd.wifi_direct_mode(), "hostapd")
        os.environ["PT_WFD_BACKENDS"] = ""
        self.assertEqual(net_wfd.wifi_direct_mode(), "none")
        c = nc.detect_caps()
        self.assertEqual((c["wifi_p2p"], c["wifi_direct_mode"]), (False, "none"))
        self.assertIn("msg.p2p_unsupported", c["notes"])

    def test_tools_that_are_missing_are_not_detected(self):
        system_path = os.pathsep.join(p for p in os.environ["PATH"].split(os.pathsep) if p != self.fe.bin)
        if any(shutil.which(t, path=system_path) for t in ("nmcli", "connmanctl", "iwctl")):
            self.skipTest("a real network manager is installed on this machine")
        for t in ("nmcli", "connmanctl", "iwctl"):
            self.fe.remove_tool(t)
        self.assertEqual(self.order(), ["hostapd"])
        real_which = broker.which
        with mock.patch("broker.which", lambda n: None if n in ("hostapd", "wpa_supplicant") else real_which(n)):
            self.assertEqual(self.order(), [])

    def test_real_p2p_is_preferred(self):
        self.wpa(modes="AP P2P")
        self.assertEqual(net_wfd.wifi_direct_mode(), "p2p")
        c = nc.detect_caps()
        self.assertEqual((c["wifi_p2p"], c["wifi_direct_mode"]), (True, "p2p"))

    def test_perms_report_mode(self):
        import net_perms
        r = net_perms.report()
        self.assertEqual(r["wifi_direct_mode"], "nmcli-ap")
        self.assertEqual(r["wifi_direct"], "ok" if broker.auth_mode()[0] != "none" else r["wifi_direct"])

    def test_listen_uses_the_access_point_even_when_p2p_exists(self):
        """Mixed pairs: an AP is visible to P2P and non-P2P guests, real P2P only when no AP works."""
        ctx, _ = self.ctx()
        req = {"transport": "wifi-direct", "action": "listen"}
        with mock.patch("net_wfd.listen", return_value="LISTEN") as lst:
            self.assertEqual(linkd.Daemon(req).setup(ctx), "LISTEN")
        self.assertEqual(lst.call_count, 1)
        w = self.wpa(modes="AP P2P")
        os.environ["PT_WFD_BACKENDS"] = "nmcli-ap,connman-ap,iwd-ap"
        with mock.patch("net_p2p.setup_listen", return_value="P2P") as p2p:
            link = net_wfd.listen(ctx)
            self.assertEqual((link["transport"], link["role"], link["extra"]["mode"]), ("wifi-direct", "host", "nmcli-ap"))
            self.assertEqual(p2p.call_count, 0)
            self.assertFalse([c for c in w.commands if c.startswith("P2P_FIND")])
            # the AP cannot be raised -> real P2P is the fallback
            os.environ["FAKE_NM_UP_RC"] = "3"
            try:
                os.environ["PT_WFD_BACKENDS"] = "nmcli-ap"
                self.assertEqual(net_wfd.listen(ctx), "P2P")
            finally:
                os.environ.pop("FAKE_NM_UP_RC")
        self.assertEqual(self.fe.read_state("nm", "cons").strip().count("\n"), 0)   # only the first AP profile remains
        with mock.patch("net_p2p.setup_listen", return_value="P2P") as p2p:
            os.environ["PT_WFD_BACKENDS"] = ""                              # no AP backend at all: P2P
            self.assertEqual(net_wfd.listen(ctx), "P2P")

    def test_mixed_pair_p2p_host_and_non_p2p_guest(self):
        """Host console has real P2P and NetworkManager; the guest has neither P2P nor NM (ConnMan only)."""
        w = self.wpa(modes="AP P2P")
        os.environ["PT_WFD_BACKENDS"] = "nmcli-ap,connman-ap,iwd-ap"
        ctx, j = self.ctx()
        link = net_wfd.listen(ctx)                                          # host side
        ssid = link["extra"]["ssid"]
        self.assertEqual(link["extra"]["mode"], "nmcli-ap")
        self.assertEqual(ssid, HOST_SSID)
        j.undo_all()
        w.stop()
        self.fakes.remove(w)
        # --- the other console: no P2P supplicant, ConnMan only; the host's AP is in range
        os.environ["PT_WFD_BACKENDS"] = "connman-ap"
        self.fe.remove_tool("nmcli")
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n    %-24s %s\n" % (HOME_SVC, ssid, svc_id(ssid)))
        self.assertEqual(net_wfd.wifi_direct_mode(), "connman-ap")
        peers = net_wfd.scan()
        self.assertEqual(peers, [{"addr": "ap:" + ssid, "name": "Rocknix-1234", "kind": "console"}])
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        self.fe.write_state("cm", "inrange", ssid + "\n")
        ctx2, j2 = self.ctx()
        g = net_wfd.setup_connect(ctx2, peers[0]["addr"])
        self.assertEqual((g["role"], g["local_ip"], g["peer_ip"]), ("guest", GUEST, HOST))
        j2.undo_all()

    def test_host_prefers_the_virtual_ap_interface_that_keeps_home_wifi(self):
        order = net_wfd.host_attempts([("nmcli-ap", "wlan0"), ("iwd-ap", "wlan0"), ("hostapd", "wlan0")])
        self.assertEqual([m for m, _ in order], ["hostapd-virtual", "nmcli-ap", "iwd-ap", "hostapd"])
        self.assertEqual(net_wfd.host_attempts([("nmcli-ap", "wlan0")]), [("nmcli-ap", "wlan0")])

    def test_connect_dispatch_by_peer_kind(self):
        ctx, _ = self.ctx()
        self.wpa(modes="AP P2P")
        with mock.patch("net_p2p.setup_connect", return_value="P2P") as p2p, \
                mock.patch("net_wfd.setup_connect", return_value="AP") as ap:
            d = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:" + HOST_SSID})
            self.assertEqual(d.setup(ctx), "AP")
            d = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "02:00:00:00:00:02"})
            self.assertEqual(d.setup(ctx), "P2P")
        ap.assert_called_once_with(ctx, "ap:" + HOST_SSID)
        p2p.assert_called_once()


class NmcliTests(WfdBase):
    modes = "nmcli-ap"

    def setUp(self):
        WfdBase.setUp(self)
        self.fe.install_tool("nmcli")
        self.fe.write_state("nm", "active", HOME_UUID + ":802-11-wireless:wlan0\n")

    def test_host_creates_ap_with_derived_psk_and_restores_home_wifi(self):
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("wifi-direct", "host", "wlan0"))
        self.assertEqual((link["local_ip"], link["peer_ip"]), (HOST, GUEST))
        self.assertEqual((link["extra"]["ssid"], link["extra"]["mode"]), (HOST_SSID, "nmcli-ap"))
        log = self.fe.log_text()
        self.assertIn("nmcli connection add type wifi ifname wlan0 con-name %s ssid %s 802-11-wireless.mode ap "
                      "802-11-wireless.band bg 802-11-wireless.channel 6 "
                      "802-11-wireless-security.key-mgmt wpa-psk 802-11-wireless-security.psk %s "
                      "ipv4.method manual ipv4.addresses 192.168.77.1/24" % (HOST_SSID, HOST_SSID, net_wfd.psk_for(HOST_SSID)), log)
        self.assertIn("connection.autoconnect no", log)
        self.assertIn("nmcli -w 60 connection up " + HOST_SSID + " ifname wlan0", log)
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % HOST])
        self.assertEqual(self.kinds(j), ["nm_ap"])
        self.assertEqual(j.ops[0]["prev"], HOME_UUID)
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.read_state("nm", "cons").strip(), "")
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertIn("connection down " + HOST_SSID, self.fe.log_text())
        self.assertIn("connection up uuid " + HOME_UUID, self.fe.log_text())      # user's Wi-Fi is back
        self.assertEqual(self.fe.read_state("nm", "active").strip().split(":")[0], HOME_UUID)

    def test_scan_then_join_with_fixed_guest_address_and_restore(self):
        self.fe.write_state("nm", "ssids", "HomeWifi\n%s\n\n" % HOST_SSID)
        peers = net_wfd.scan()
        self.assertEqual(peers, [{"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console", "band": "2.4"}])
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, peers[0]["addr"])
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("wifi-direct", "guest", "wlan0"))
        self.assertEqual((link["local_ip"], link["peer_ip"], link["peer_name"]), (GUEST, HOST, "Rocknix-1234"))
        cons = self.fe.read_state("nm", "cons").split()
        self.assertEqual(cons, [HOST_SSID, "wlan0", "192.168.77.2/24", "sta", net_wfd.psk_for(HOST_SSID)])
        self.assertIn("802-11-wireless.bssid AA:BB:CC:DD:EE:01", self.fe.log_text(),
                      "BSSID locked: NetworkManager leaves background scans off")
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % GUEST])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(self.fe.read_state("nm", "cons").strip(), "")
        self.assertEqual(self.fe.read_state("nm", "active").strip().split(":")[0], HOME_UUID)

    def test_join_of_a_foreign_ssid_is_refused(self):
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_wfd.setup_connect(ctx, "ap:HomeWifi")
        self.assertEqual(cm.exception.key, "msg.bad_args")
        self.assertNotIn("nmcli connection add", self.fe.log_text())

    def test_failed_activation_is_rolled_back(self):
        os.environ["FAKE_NM_UP_RC"] = "3"
        try:
            ctx, j = self.ctx()
            with self.assertRaises(nc.PTError) as cm:
                net_wfd.setup_listen(ctx)
        finally:
            os.environ.pop("FAKE_NM_UP_RC")
        self.assertEqual(cm.exception.key, "msg.wifi_ap_unsupported")      # no AP possible, no P2P to fall back on
        self.assertEqual(self.fe.read_state("nm", "cons").strip(), "")     # AP profile removed again
        self.assertEqual(j.ops, [])


class FallThroughTests(WfdBase):
    modes = "nmcli-ap,connman-ap"

    def test_next_backend_is_tried_after_a_failure(self):
        self.fe.install_tool("nmcli")
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        os.environ["FAKE_NM_UP_RC"] = "3"
        try:
            ctx, j = self.ctx()
            link = net_wfd.setup_listen(ctx)
        finally:
            os.environ.pop("FAKE_NM_UP_RC")
        self.assertEqual(link["extra"]["mode"], "connman-ap")
        self.assertEqual(self.kinds(j), ["cm_tether", "ip_addr"])         # nothing left of the nmcli attempt
        self.assertEqual(self.fe.read_state("nm", "cons").strip(), "")
        _, errors = j.undo_all()
        self.assertEqual(errors, [])


class ConnmanTests(WfdBase):
    modes = "connman-ap"

    def setUp(self):
        WfdBase.setUp(self)
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)

    def test_host_tethers_sets_fixed_ip_and_restores(self):
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["role"], link["iface"], link["local_ip"]), ("host", "tether", HOST))
        self.assertEqual(self.fe.read_state("cm", "tether").strip(), "%s %s" % (HOST_SSID, net_wfd.psk_for(HOST_SSID)))
        self.assertIn("connmanctl tether wifi on %s %s" % (HOST_SSID, net_wfd.psk_for(HOST_SSID)), self.fe.log_text())
        self.assertEqual(self.fe.ip_entries(), ["tether %s/24" % HOST])
        self.assertEqual(self.kinds(j), ["cm_tether", "ip_addr"])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.read_state("cm", "tether"), "")           # tether off
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertIn("connmanctl tether wifi off", self.fe.log_text())
        self.assertEqual(self.fe.read_state("cm", "connected").split(), [HOME_SVC])   # home Wi-Fi reconnected

    def test_scan_lists_prefixed_services_only(self):
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n    %-20s %s\n"
                            % (HOME_SVC, HOST_SSID, svc_id(HOST_SSID)))
        self.assertEqual(net_wfd.scan(), [{"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console"}])

    def test_guest_uses_provisioning_file_and_removes_it(self):
        self.fe.write_state("cm", "inrange", HOST_SSID + "\n")
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + HOST_SSID)
        self.assertEqual((link["role"], link["iface"], link["local_ip"], link["peer_ip"]), ("guest", "wlan0", GUEST, HOST))
        cfg = os.path.join(self.fe.connman_dir, "pixeltether-%s.config" % HOST_SSID)
        text = open(cfg).read()
        self.assertEqual(stat.S_IMODE(os.stat(cfg).st_mode), 0o600)
        for line in ("[service_pixeltether]", "Type = wifi", "Name = " + HOST_SSID,
                     "Passphrase = " + net_wfd.psk_for(HOST_SSID), "IPv4 = 192.168.77.2/255.255.255.0"):
            self.assertIn(line, text.splitlines())
        sid = svc_id(HOST_SSID).replace("aabbccddeeff", "001122334455")
        self.assertEqual(self.fe.read_state("cm", "connected").split(), [sid])
        self.assertIn("connmanctl scan wifi", self.fe.log_text())
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % GUEST])
        self.assertEqual(self.kinds(j), ["cm_join"])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(os.path.exists(cfg))
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(self.fe.read_state("cm", "disconnected").split(), [sid])
        self.assertEqual(self.fe.read_state("cm", "connected").split(), [sid, HOME_SVC])   # home reconnected

    def test_guest_gives_up_when_the_ap_is_never_seen_and_cleans_the_file(self):
        os.environ["PT_JOIN_TIMEOUT"] = "0.5"
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_wfd.setup_connect(ctx, "ap:" + HOST_SSID)
        self.assertEqual(cm.exception.key, "msg.peer_not_found")
        self.assertEqual(os.listdir(self.fe.connman_dir), [])
        self.assertEqual(j.ops, [])

    def test_provisioning_refuses_unwritable_directory(self):
        with mock.patch.dict(os.environ, {"PT_CONNMAN_DIR": os.path.join(self.fe.root, "missing")}):
            with self.assertRaises(broker.BrokerError):
                broker.cm_provision(HOST_SSID, net_wfd.psk_for(HOST_SSID))
        ro = os.path.join(self.fe.root, "ro")
        os.makedirs(ro, mode=0o555)
        if os.geteuid() != 0:                       # root ignores directory permissions
            with mock.patch.dict(os.environ, {"PT_CONNMAN_DIR": ro}):
                with self.assertRaises(broker.BrokerError):
                    broker.cm_provision(HOST_SSID, net_wfd.psk_for(HOST_SSID))

    def test_provisioning_dir_is_fixed_in_production(self):
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "0"}):
            self.assertEqual(broker.connman_dir(), "/var/lib/connman")


class IwdTests(WfdBase):
    modes = "iwd-ap"

    def setUp(self):
        WfdBase.setUp(self)
        self.fe.install_tool("iwctl")
        self.fe.write_state("iwd", "cur", "HomeNet\n")

    def test_host_sets_ap_mode_and_restores_station_mode(self):
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["role"], link["iface"], link["local_ip"]), ("host", "wlan0", HOST))
        self.assertEqual(self.fe.read_state("iwd", "mode").strip(), "ap")
        self.assertEqual(self.fe.read_state("iwd", "ap").strip(), "%s %s" % (HOST_SSID, net_wfd.psk_for(HOST_SSID)))
        self.assertIn("iwctl device wlan0 set-property Mode ap", self.fe.log_text())
        self.assertIn("iwctl ap wlan0 start %s %s" % (HOST_SSID, net_wfd.psk_for(HOST_SSID)), self.fe.log_text())
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % HOST])
        self.assertEqual(self.kinds(j), ["iwd_ap", "ip_addr"])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.read_state("iwd", "mode").strip(), "station")
        self.assertEqual(self.fe.read_state("iwd", "ap"), "")
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(self.fe.read_state("iwd", "cur").strip(), "HomeNet")          # reconnected

    def test_scan_strips_terminal_colours(self):
        self.fe.write_state("iwd", "nets", "HomeNet\n%s\nOther\n" % HOST_SSID)
        self.assertEqual(net_wfd.scan(), [{"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console"}])

    def test_guest_joins_with_passphrase_and_forgets_the_profile(self):
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + HOST_SSID)
        self.assertEqual((link["role"], link["iface"], link["local_ip"]), ("guest", "wlan0", GUEST))
        self.assertIn("iwctl --passphrase %s station wlan0 connect %s" % (net_wfd.psk_for(HOST_SSID), HOST_SSID),
                      self.fe.log_text())
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % GUEST])
        self.assertIn(HOST_SSID, self.fe.read_state("iwd", "known"))
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.read_state("iwd", "known").strip(), "")               # iwd profile forgotten
        self.assertEqual(self.fe.read_state("iwd", "cur").strip(), "HomeNet")
        self.assertEqual(self.fe.ip_entries(), [])


class HostapdTests(WfdBase):
    modes = "hostapd"

    def setUp(self):
        WfdBase.setUp(self)
        self.w = self.wpa(modes="AP")

    def test_host_on_a_virtual_interface_when_concurrency_works(self):
        ctx, j = self.ctx()
        link = net_wfd.setup_listen(ctx)
        self.assertEqual((link["iface"], link["extra"]["mode"]), ("ptap0", "hostapd"))
        self.assertEqual(self.w.networks, {0: True})                      # station untouched
        _, errors = j.undo_all()
        self.assertEqual(errors, [])

    def test_host_on_the_station_interface_without_concurrency(self):
        os.environ["FAKE_IW_ADD_RC"] = "1"
        try:
            ctx, j = self.ctx()
            link = net_wfd.setup_listen(ctx)
        finally:
            os.environ.pop("FAKE_IW_ADD_RC")
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("wifi-direct", "host", "wlan0"))
        self.assertEqual((link["local_ip"], link["peer_ip"]), (HOST, GUEST))
        self.assertEqual(self.w.networks, {0: False})                     # home Wi-Fi released meanwhile
        self.assertIn("DISCONNECT", self.w.commands)
        conf = open(os.path.join(self.fe.state, "ap.conf")).read()
        self.assertIn("interface=wlan0", conf)
        self.assertIn("ssid=" + HOST_SSID, conf)
        self.assertIn("wpa_passphrase=" + net_wfd.psk_for(HOST_SSID), conf)
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % HOST])
        pid = int(open(os.path.join(self.fe.state, "ap.pid")).read())
        self.assertTrue(nc.pid_alive(pid, "hostapd"))
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(nc.pid_alive(pid, "hostapd"))
        self.assertEqual(self.w.networks, {0: True})                      # previous Wi-Fi restored
        self.assertIn("RECONNECT", self.w.commands)
        self.assertIn("iw dev wlan0 set type managed", self.fe.log_text())
        self.assertEqual(self.fe.ip_entries(), [])
        for n in ("hotspot.json", "ap.conf", "ap.pid"):
            self.assertFalse(os.path.exists(os.path.join(self.fe.state, n)), n)

    def test_main_interface_needs_hostapd_not_a_second_supplicant(self):
        real_which = broker.which
        hide_hostapd = lambda name: None if name == "hostapd" else real_which(name)      # noqa: E731
        try:
            os.environ["FAKE_IW_ADD_RC"] = "1"
            ctx, j = self.ctx()
            with mock.patch("broker.which", hide_hostapd):
                with self.assertRaises(nc.PTError):
                    net_wfd.setup_listen(ctx)
        finally:
            os.environ.pop("FAKE_IW_ADD_RC", None)
        self.assertEqual(self.w.networks, {0: True})

    def test_guest_joins_through_the_supplicant_socket(self):
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + HOST_SSID)
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("wifi-direct", "guest", "wlan0"))
        self.assertEqual((link["local_ip"], link["peer_ip"], link["peer_name"]), (GUEST, HOST, "Rocknix-1234"))
        self.assertIn('SET_NETWORK 1 psk "%s"' % net_wfd.psk_for(HOST_SSID), self.w.commands)
        self.assertEqual(self.w.networks, {0: False, 1: True})
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.w.networks, {0: True})
        self.assertEqual(self.fe.ip_entries(), [])

    def test_socket_join_works_even_without_hostapd_backend(self):
        """Backend 5: a station supplicant control socket is enough to join."""
        os.environ["PT_WFD_BACKENDS"] = ""
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + HOST_SSID)
        self.assertEqual(link["role"], "guest")
        j.undo_all()

    def test_scan_via_supplicant(self):
        self.assertEqual(net_wfd.scan(), [{"addr": "ap:PixelTether-ab12", "name": "ab12", "kind": "console", "band": "5"}])


class P2pMergeTests(WfdBase):
    modes = "nmcli-ap"

    def test_scan_merges_real_p2p_peers_and_ap_peers(self):
        self.fe.install_tool("nmcli")
        self.fe.write_state("nm", "ssids", HOST_SSID + "\n")
        self.wpa(modes="AP P2P")
        peers = net_wfd.scan(duration=2)
        self.assertIn({"addr": "02:00:00:00:00:02", "name": "PixelTether-000002", "kind": "console"}, peers)
        self.assertIn({"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console", "band": "2.4"}, peers)
        for p in peers:
            self.assertLessEqual(set(p), {"addr", "name", "kind", "band"})


class CliEndToEnd(CliBase):
    """The UI's commands unchanged: ptctl wifi-direct listen / scan / connect through the real linkd."""

    def setUp(self):
        CliBase.setUp(self)
        self.fe.apply(PT_WFD_BACKENDS="nmcli-ap")
        self.fe.install_tool("nmcli")
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))
        self.fe.write_state("nm", "active", HOME_UUID + ":802-11-wireless:wlan0\n")

    def test_listen_as_access_point_and_disconnect(self):
        d, code = call("wifi-direct", "listen")
        self.assertEqual((code, d["started"]), (0, True), d)
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connecting", 10))
        st, _ = call("status")
        self.assertEqual((st["transport"], st["role"], st["iface"], st["local_ip"], st["peer_ip"]),
                         ("wifi-direct", "host", "wlan0", HOST, GUEST))
        self.assertEqual(st["capabilities"]["wifi_direct_mode"], "nmcli-ap")
        self.assertTrue(st["capabilities"]["wifi_p2p"])
        cons = self.fe.read_state("nm", "cons").split()
        self.assertTrue(cons[0].startswith("PixelTether-"))
        self.assertEqual((cons[3], cons[4]), ("ap", net_wfd.psk_for(cons[0])))
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % HOST])
        d, code = call("disconnect")
        self.assertEqual((code, d["disconnected"]), (0, True))
        self.assertEqual(self.fe.read_state("nm", "cons").strip(), "")
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(self.fe.read_state("nm", "active").strip().split(":")[0], HOME_UUID)

    def test_scan_connect_guest_reaches_connected(self):
        self.fe.write_state("nm", "ssids", HOST_SSID + "\n")
        d, code = call("wifi-direct", "scan")
        self.assertEqual((code, d["peers"]), (0, [{"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console", "band": "2.4"}]))
        self.echo()
        d, code = call("wifi-direct", "connect", "ap:" + HOST_SSID)
        self.assertEqual((code, d["started"]), (0, True), d)
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))
        st, _ = call("status")
        self.assertEqual((st["transport"], st["role"], st["iface"], st["local_ip"], st["peer_ip"], st["peer_name"]),
                         ("wifi-direct", "guest", "wlan0", GUEST, HOST, "Rocknix-1234"))
        self.assertEqual(call("wifi-direct", "connect", "ap:" + HOST_SSID)[0]["error"], "msg.already_active")
        d, code = call("disconnect")
        self.assertEqual((code, d["disconnected"]), (0, True))
        self.assertEqual(self.fe.read_state("nm", "cons").strip(), "")
        self.assertEqual(self.fe.ip_entries(), [])

    def test_bad_ap_address_is_refused_before_anything_runs(self):
        for bad in ("ap:HomeWifi", "ap:", "ap:PixelTether-a;b"):
            d, code = call("wifi-direct", "connect", bad)
            self.assertEqual(d["error"], "msg.bad_args", bad)
        self.assertNotIn("nmcli connection add", self.fe.log_text())

    def test_no_backend_at_all_is_reported_as_unsupported(self):
        os.environ["PT_WFD_BACKENDS"] = ""
        for sub in (["scan"], ["listen"], ["connect", "ap:" + HOST_SSID]):
            d, code = call("wifi-direct", *sub)
            self.assertEqual((d["error"], code), ("msg.p2p_unsupported", 1), sub)


if __name__ == "__main__":
    unittest.main()
