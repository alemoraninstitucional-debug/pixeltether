"""Phone rooms (Android link server "PixelTether Room"): scan, PSK parity with WifiDirectRoom.kt,
static 192.168.49.100..249/24 joins (no DHCP, no gateway, no DNS) across nmcli / connman / iwd /
own wpa_supplicant, ping collision check, journal undo, PTC7 pairing without PT1 echo, and linkd
link_info() peer_kind / server_port. Simulation only (fakes, no radio)."""
import hashlib
import hmac
import os
import socket
import stat
import sys
import threading
import unittest
import zlib
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import contract  # noqa: E402
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import net_hotspot  # noqa: E402
import net_pair  # noqa: E402
import net_wfd  # noqa: E402
from fakes import FakeWpa, free_port, wait_for  # noqa: E402
from test_net_wfd import GUEST, HOME_SVC, HOME_UUID, HOST, HOST_SSID, WfdBase, svc_id  # noqa: E402

PHONE_NAME = "Pixel8"
PHONE_SSID = "DIRECT-PT-" + PHONE_NAME
PHONE_GW = contract.PHONE_HOST
DEFAULT_MAC = "aa:bb:cc:dd:12:34"


def expected_phone_ip(mac_str):
    raw = bytes(int(x, 16) for x in mac_str.split(":"))
    return "192.168.49.%d" % (100 + (zlib.crc32(raw) & 0xFFFFFFFF) % 150)


def next_phone_ip(ip, step=1):
    host = int(ip.rsplit(".", 1)[1])
    return "192.168.49.%d" % (100 + (host - 100 + step) % 150)


def kotlin_psk_for(ssid):
    """Exact algorithm of WifiDirectRoom.kt pskFor(ssid):
    HMAC-SHA256("PixelTether/wifi-direct-ap/v1", ssid) formatted as lowercase hex, first 16 chars."""
    digest = hmac.new(b"PixelTether/wifi-direct-ap/v1", ssid.encode("utf-8"), hashlib.sha256).digest()
    return "".join("%02x" % b for b in digest)[:16]


class PhoneRoomScanAndPskTests(WfdBase):
    modes = "nmcli-ap"

    def test_phone_prefix_and_validation(self):
        self.assertEqual(net_wfd.PHONE_PREFIX, "DIRECT-PT-")
        self.assertEqual(net_wfd.ssid_of_addr("ap:" + PHONE_SSID), PHONE_SSID)
        self.assertEqual(net_wfd.display_name(PHONE_SSID), PHONE_NAME)
        # dots in a phone room name must not be parsed as a console call suffix
        dotted = "DIRECT-PT-Pixel.8"
        self.assertEqual(net_wfd.ssid_of_addr("ap:" + dotted), dotted)
        self.assertEqual(net_wfd.display_name(dotted), "Pixel.8")
        self.assertEqual(net_wfd.split_call(dotted), (dotted, None))
        self.assertIsNone(net_wfd.mac_tail_of(dotted))
        # max 32 bytes: 10 ("DIRECT-PT-") + 22 chars
        max_ssid = "DIRECT-PT-" + "a" * 22
        self.assertEqual(len(max_ssid), 32)
        self.assertEqual(net_wfd.ssid_of_addr("ap:" + max_ssid), max_ssid)
        broker.v_ssid(max_ssid)
        for bad in ("ap:DIRECT-PT-", "ap:DIRECT-PT-a b", "ap:DIRECT-PT-a;id",
                    "ap:DIRECT-PT-" + "x" * 23, "ap:DIRECT-XY-Phone"):
            self.assertIsNone(net_wfd.ssid_of_addr(bad), bad)
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.v_ssid(bad[3:])

    def test_psk_matches_kotlin_algorithm(self):
        for ssid in (PHONE_SSID, "DIRECT-PT-Phone", "DIRECT-PT-My_Room.1-2", "DIRECT-PT-" + "Z" * 22):
            expected = kotlin_psk_for(ssid)
            got = net_wfd.psk_for(ssid)
            self.assertEqual(got, expected, ssid)
            self.assertEqual(len(got), 16)
            broker.v_psk(got)

    def test_nmcli_scan_returns_phone_as_server_and_console_unchanged(self):
        self.fe.install_tool("nmcli")
        self.fe.write_state("nm", "ssids", "HomeWifi\n%s\n%s\nDIRECT-PT-\n" % (HOST_SSID, PHONE_SSID))
        peers = net_wfd.scan()
        self.assertEqual(peers, [
            {"addr": "ap:" + PHONE_SSID, "name": PHONE_NAME, "kind": "server", "band": "2.4"},
            {"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console", "band": "2.4"},
        ])

    def test_connman_iwd_and_iw_scans_return_phone_room_as_server(self):
        # ConnMan
        os.environ["PT_WFD_BACKENDS"] = "connman-ap"
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services",
                            "*AO HomeWifi             %s\n    %-20s %s\n    %-20s %s\n"
                            % (HOME_SVC, HOST_SSID, svc_id(HOST_SSID), PHONE_SSID, svc_id(PHONE_SSID)))
        self.assertEqual(net_wfd.scan(), [
            {"addr": "ap:" + PHONE_SSID, "name": PHONE_NAME, "kind": "server"},
            {"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console"},
        ])
        # iwd
        os.environ["PT_WFD_BACKENDS"] = "iwd-ap"
        self.fe.install_tool("iwctl")
        self.fe.write_state("iwd", "nets", "HomeNet\n%s\n%s\n" % (HOST_SSID, PHONE_SSID))
        self.assertEqual(net_wfd.scan(), [
            {"addr": "ap:" + PHONE_SSID, "name": PHONE_NAME, "kind": "server"},
            {"addr": "ap:" + HOST_SSID, "name": "Rocknix-1234", "kind": "console"},
        ])
        # raw iw scan
        iw_out = ("BSS 00:11:22:33:44:55(on wlan0)\n\tfreq: 2437\n\tSSID: %s\n"
                  "BSS 00:11:22:33:44:66(on wlan0)\n\tfreq: 2412\n\tSSID: %s\n"
                  "BSS 00:11:22:33:44:77(on wlan0)\n\tfreq: 2412\n\tSSID: HomeWifi\n") % (HOST_SSID, PHONE_SSID)
        self.assertEqual(broker.iw_scan_rooms("wlan0", iw_out), [[PHONE_SSID, 2412], [HOST_SSID, 2437]])


class PhoneRoomStaticAddressTests(WfdBase):
    modes = "nmcli-ap"

    def test_same_mac_always_gives_same_address_in_range(self):
        want = expected_phone_ip(DEFAULT_MAC)
        host = int(want.rsplit(".", 1)[1])
        self.assertTrue(100 <= host <= 249, want)
        self.assertEqual(net_wfd.phone_static_ip("wlan0"), want)
        self.assertEqual(net_wfd.phone_static_ip("wlan0"), want)
        # case-insensitive MAC text produces the exact same 6 MAC bytes and IP
        with open(os.path.join(self.fe.sysfs, "wlan0", "address"), "w") as f:
            f.write(DEFAULT_MAC.upper() + "\n")
        self.assertEqual(net_wfd.phone_static_ip("wlan0"), want)
        other = "02:11:22:33:44:55"
        with open(os.path.join(self.fe.sysfs, "wlan0", "address"), "w") as f:
            f.write(other + "\n")
        want_other = expected_phone_ip(other)
        self.assertTrue(100 <= int(want_other.rsplit(".", 1)[1]) <= 249)
        self.assertEqual(net_wfd.phone_static_ip("wlan0"), want_other)
        self.assertEqual(net_wfd.phone_static_ip("wlan0"), want_other)

    def test_answering_address_is_skipped_wraps_and_caps_at_ten_tries(self):
        base = expected_phone_ip(DEFAULT_MAC)
        ip1 = next_phone_ip(base, 1)
        ip2 = next_phone_ip(base, 2)
        self.fe.set_ping_busy([base, ip1])
        logs = []
        j = nc.Journal()
        ctx = nc.Ctx(j, log=logs.append)
        chosen = net_wfd.choose_phone_ip(ctx, "wlan0")
        self.assertEqual(chosen, ip2)
        self.assertTrue(any(ip2 in m for m in logs), logs)
        ping_lines = [ln for ln in self.fe.log_text().splitlines() if ln.startswith("ping ")]
        self.assertEqual(ping_lines, [
            "ping -c 1 -W 1 " + base,
            "ping -c 1 -W 1 " + ip1,
            "ping -c 1 -W 1 " + ip2,
        ])

        # wrapping inside .100-.249: .249 -> .100
        self.fe.set_ping_busy(["192.168.49.249"])
        with mock.patch("net_wfd.phone_static_ip", return_value="192.168.49.249"):
            self.assertEqual(net_wfd.choose_phone_ip(ctx, "wlan0"), "192.168.49.100")

        # capped at 10 tries even when every candidate answers
        busy = [next_phone_ip(base, i) for i in range(12)]
        self.fe.set_ping_busy(busy)
        before = len([ln for ln in self.fe.log_text().splitlines() if ln.startswith("ping ")])
        chosen = net_wfd.choose_phone_ip(ctx, "wlan0")
        after = len([ln for ln in self.fe.log_text().splitlines() if ln.startswith("ping ")])
        self.assertEqual(after - before, 10)
        self.assertEqual(chosen, next_phone_ip(base, 9))

    def test_no_dhcp_broker_ops_and_validators(self):
        for name in ("dhcp_acquire", "dhcp_release", "ping_answers"):
            self.assertNotIn(name, broker.OPS)
        for bad in ("8.8.8.8", "192.168.1.5", "192.168.49.0", "192.168.49.255"):
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.ping_answers(bad)
        psk = kotlin_psk_for(PHONE_SSID)
        for bad in ("10.0.0.5/24", "192.168.49.100/16", "192.168.49.0/24"):
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.nm_wifi_join("wlan0", PHONE_SSID, psk, cidr=bad)
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.cm_provision(PHONE_SSID, psk, cidr=bad)


class PhoneRoomNmcliJoinTests(WfdBase):
    modes = "nmcli-ap"

    def setUp(self):
        WfdBase.setUp(self)
        self.fe.install_tool("nmcli")
        self.fe.write_state("nm", "active", HOME_UUID + ":802-11-wireless:wlan0\n")

    def test_nmcli_join_uses_manual_never_default_ignore_auto_dns_and_restores(self):
        want_ip = expected_phone_ip(DEFAULT_MAC)
        logs = []
        j = nc.Journal()
        ctx = nc.Ctx(j, log=logs.append)
        link = net_wfd.setup_connect(ctx, "ap:" + PHONE_SSID)
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("wifi-direct", "guest", "wlan0"))
        self.assertEqual((link["local_ip"], link["peer_ip"], link["peer_name"], link["peer_kind"]),
                         (want_ip, PHONE_GW, PHONE_NAME, "android_host"))
        self.assertTrue(100 <= int(want_ip.rsplit(".", 1)[1]) <= 249)
        self.assertTrue(any(want_ip in m for m in logs), logs)
        log = self.fe.log_text()
        add_lines = [ln for ln in log.splitlines() if ln.startswith("nmcli connection add ")]
        self.assertEqual(len(add_lines), 1, add_lines)
        self.assertIn("con-name %s ssid %s" % (PHONE_SSID, PHONE_SSID), add_lines[0])
        self.assertIn("802-11-wireless-security.psk %s" % kotlin_psk_for(PHONE_SSID), add_lines[0])
        self.assertIn("ipv4.method manual", add_lines[0])
        self.assertIn("ipv4.addresses %s/24" % want_ip, add_lines[0])
        self.assertIn("ipv4.never-default yes", add_lines[0])
        self.assertIn("ipv4.ignore-auto-dns yes", add_lines[0])
        self.assertIn("ipv6.method ignore", add_lines[0])
        self.assertNotIn("ipv4.gateway", add_lines[0])
        self.assertNotIn("ipv4.method auto", add_lines[0])
        self.assertNotIn("192.168.77.", add_lines[0])
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % want_ip])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.ip_entries(), [])
        self.assertEqual(self.fe.read_state("nm", "cons").strip(), "")
        self.assertEqual(self.fe.read_state("nm", "active").strip().split(":")[0], HOME_UUID)

    def test_nmcli_join_skips_answering_address(self):
        base = expected_phone_ip(DEFAULT_MAC)
        nxt = next_phone_ip(base, 1)
        self.fe.set_ping_busy([base])
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + PHONE_SSID)
        self.assertEqual((link["local_ip"], link["peer_ip"]), (nxt, PHONE_GW))
        self.assertIn("ipv4.addresses %s/24" % nxt, self.fe.log_text())
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % nxt])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.fe.ip_entries(), [])

    def test_console_room_join_unchanged(self):
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + HOST_SSID)
        self.assertEqual((link["local_ip"], link["peer_ip"], link["peer_name"]), (GUEST, HOST, "Rocknix-1234"))
        self.assertNotIn("peer_kind", link)
        log = self.fe.log_text()
        self.assertIn("ipv4.method manual ipv4.addresses 192.168.77.2/24", log)
        self.assertNotIn("ipv4.never-default", log)
        self.assertNotIn("ipv4.ignore-auto-dns", log)
        j.undo_all()


class PhoneRoomConnmanIwdJoinTests(WfdBase):
    modes = "connman-ap"

    def test_connman_join_uses_static_provisioning_without_gateway(self):
        want_ip = expected_phone_ip(DEFAULT_MAC)
        self.fe.install_tool("connmanctl")
        self.fe.write_state("cm", "services", "*AO HomeWifi         %s\n" % HOME_SVC)
        self.fe.write_state("cm", "inrange", PHONE_SSID + "\n")
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + PHONE_SSID)
        self.assertEqual((link["role"], link["local_ip"], link["peer_ip"], link["peer_kind"]),
                         ("guest", want_ip, PHONE_GW, "android_host"))
        cfg = os.path.join(self.fe.connman_dir, "pixeltether-%s.config" % PHONE_SSID)
        text = open(cfg).read()
        self.assertEqual(stat.S_IMODE(os.stat(cfg).st_mode), 0o600)
        ipv4_lines = [ln for ln in text.splitlines() if ln.startswith("IPv4")]
        self.assertEqual(ipv4_lines, ["IPv4 = %s/255.255.255.0" % want_ip])
        self.assertEqual(ipv4_lines[0].count("/"), 1)         # address/netmask only: no gateway field
        self.assertNotIn("dhcp", text.lower())
        self.assertNotIn("192.168.77.", text)
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % want_ip])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(os.path.exists(cfg))
        self.assertEqual(self.fe.ip_entries(), [])

    def test_iwd_join_sets_static_ip_and_restores(self):
        want_ip = expected_phone_ip(DEFAULT_MAC)
        os.environ["PT_WFD_BACKENDS"] = "iwd-ap"
        self.fe.install_tool("iwctl")
        self.fe.write_state("iwd", "cur", "HomeNet\n")
        ctx, j = self.ctx()
        link = net_wfd.setup_connect(ctx, "ap:" + PHONE_SSID)
        self.assertEqual((link["role"], link["local_ip"], link["peer_ip"], link["peer_kind"]),
                         ("guest", want_ip, PHONE_GW, "android_host"))
        log = self.fe.log_text()
        self.assertIn("iwctl --passphrase %s station wlan0 connect %s" % (kotlin_psk_for(PHONE_SSID), PHONE_SSID), log)
        self.assertIn("ip addr add %s/24 dev wlan0" % want_ip, log)
        self.assertIn("ip_addr", self.kinds(j))
        self.assertIn("iwd_join", self.kinds(j))
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % want_ip])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertIn("ip addr del %s/24 dev wlan0" % want_ip, self.fe.log_text())
        self.assertEqual(self.fe.read_state("iwd", "known").strip(), "")
        self.assertEqual(self.fe.read_state("iwd", "cur").strip(), "HomeNet")
        self.assertEqual(self.fe.ip_entries(), [])


class PhoneRoomOwnSupplicantJoinTests(WfdBase):
    """muOS path: no network manager, no pre-existing station supplicant; PixelTether starts its own
    wpa_supplicant and assigns the static 192.168.49.<100 + crc32(MAC bytes) % 150>/24 address via
    set_ip (no DHCP), journaled and removed on link end."""
    modes = "hostapd"

    def start_own_sta_socket(self):
        """Pre-bind a FakeWpa at <state>/sta/wlan0 so _own_station() talks to it after starting fake wpa_supplicant."""
        self.assertIsNone(nc.find_sta_ctrl(), "no pre-existing station supplicant (muOS path)")
        sta_dir = os.path.join(self.fe.state, "sta")
        os.makedirs(sta_dir, exist_ok=True)
        w = FakeWpa(os.path.join(sta_dir, "wlan0"), sysfs=self.fe.sysfs, modes="AP").start()
        self.fakes.append(w)
        return w

    def test_own_supplicant_sets_static_ip_and_removes_on_undo(self):
        w = self.start_own_sta_socket()
        want_ip = expected_phone_ip(DEFAULT_MAC)
        logs = []
        j = nc.Journal()
        ctx = nc.Ctx(j, log=logs.append)
        link = net_wfd.setup_connect(ctx, "ap:" + PHONE_SSID)
        self.assertEqual((link["transport"], link["role"], link["iface"]), ("wifi-direct", "guest", "wlan0"))
        self.assertEqual((link["local_ip"], link["peer_ip"], link["peer_name"], link["peer_kind"]),
                         (want_ip, PHONE_GW, PHONE_NAME, "android_host"))
        self.assertTrue(100 <= int(want_ip.rsplit(".", 1)[1]) <= 249)
        self.assertTrue(any(want_ip in m for m in logs), logs)
        log = self.fe.log_text()
        self.assertIn("wpa_supplicant -B -i wlan0", log)
        self.assertIn("ip addr add %s/24 dev wlan0" % want_ip, log)
        for tool in ("udhcpc", "dhclient", "dhcpcd"):
            self.assertNotIn(tool, log)
        self.assertIn('SET_NETWORK 1 ssid "%s"' % PHONE_SSID, w.commands)
        self.assertIn('SET_NETWORK 1 psk "%s"' % kotlin_psk_for(PHONE_SSID), w.commands)
        self.assertIn("ip_addr", self.kinds(j))
        self.assertIn("kill", self.kinds(j))
        self.assertNotIn("dhcp", self.kinds(j))
        self.assertEqual(self.fe.ip_entries(), ["wlan0 %s/24" % want_ip])
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertIn("ip addr del %s/24 dev wlan0" % want_ip, self.fe.log_text())
        self.assertEqual(self.fe.ip_entries(), [])

    def test_station_supplicant_scan_includes_phone_room_only_for_wfd(self):
        w = self.wpa(modes="AP")
        orig = w.handle

        def with_phone(cmd, addr):
            if cmd == "SCAN_RESULTS":
                return (orig(cmd, addr) + "\naa:bb:cc:dd:ee:03\t2437\t-45\t[WPA2-PSK-CCMP]\t" + PHONE_SSID)
            return orig(cmd, addr)
        w.handle = with_phone
        # SoftAP scan stays PixelTether-* only
        self.assertEqual(net_hotspot.scan_ssids(wait=0.0), ["PixelTether-ab12"])
        # Wi-Fi room scan sees both, phone room first as kind "server"
        self.assertEqual(net_wfd.scan(), [
            {"addr": "ap:" + PHONE_SSID, "name": PHONE_NAME, "kind": "server", "band": "2.4"},
            {"addr": "ap:PixelTether-ab12", "name": "ab12", "kind": "console", "band": "5"},
        ])


class FakePhonePair:
    """Minimal UDP PTC7 peer mimicking src/pt_host/src/server.c: auto-confirms PTC7, ignores PT1 echo probes
    unless echo_pt1=True (console-style phone room, pt_netlink.c)."""

    def __init__(self, ip, port, name="Pixel8", kind=None, echo_pt1=False):
        self.pr = net_pair.Pairing(auto=True, name=name, kind=kind)
        self.echo_pt1 = echo_pt1
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.s.bind((ip, port))
        self.s.settimeout(0.05)
        self.stop_flag = False
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def _loop(self):
        peer_addr = None
        while not self.stop_flag:
            try:
                data, addr = self.s.recvfrom(2048)
            except socket.timeout:
                if peer_addr and self.pr.local_ok:
                    for d in self.pr.tick():
                        self.s.sendto(d, peer_addr)
                continue
            except OSError:
                return
            if self.echo_pt1 and contract.is_probe(data):
                self.s.sendto(data, addr)
                continue
            if not data.startswith(net_pair.MAGIC):
                continue                          # server.c does not echo PT1 probes
            peer_addr = addr
            for r in self.pr.on_message(data):
                self.s.sendto(r, addr)
            if self.pr.local_ok:
                for d in self.pr.tick():
                    self.s.sendto(d, addr)

    def stop(self):
        self.stop_flag = True
        self.t.join(2)
        self.s.close()


class PhoneRoomLinkInfoAndPairingTests(WfdBase):
    def test_link_info_carries_peer_kind_and_server_port(self):
        d = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:" + HOST_SSID})
        d.status.set(state="connected", transport="wifi-direct", role="guest",
                     local_ip=GUEST, peer_ip=HOST, peer_name="Rocknix-1234")
        info = d.link_info()
        self.assertEqual(info["peer_kind"], "console")
        self.assertNotIn("server_port", info)
        for k in ("service", "pid", "state", "reason", "message", "role", "transport", "local_ip", "peer_ip",
                  "peer_name", "qos", "rom_share", "profile"):
            self.assertIn(k, info)

        # phone room
        d.status.set(local_ip="192.168.49.142", peer_ip=PHONE_GW, peer_name=PHONE_NAME, peer_kind="android_host")
        d.session_id = "0123456789abcdef"
        d.key_hex = "ab" * 32
        d.session_written = True
        info = d.link_info()
        self.assertEqual(info["peer_kind"], "android_host")
        self.assertEqual(info["server_port"], 47775)
        self.assertEqual((info["peer_ip"], info["local_ip"], info["peer_name"], info["reason"]),
                         (PHONE_GW, "192.168.49.142", PHONE_NAME, "linked"))
        self.assertEqual((info["session_id"], info["session_key"]), ("0123456789abcdef", "ab" * 32))

    def test_ptc7_pairing_against_phone_without_pt1_echo(self):
        port = free_port()
        phone = FakePhonePair("127.0.0.2", port, name=PHONE_NAME)
        self.addCleanup(phone.stop)
        d = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:" + PHONE_SSID})
        link = {"transport": "wifi-direct", "role": "guest", "iface": None, "local_ip": "127.0.0.1",
                "peer_ip": "127.0.0.2", "peer_name": PHONE_NAME, "peer_kind": "android_host"}
        env_patch = mock.patch.dict(os.environ, {"PT_PORT_DIAG": str(port), "PT_NO_PAIR": "0",
                                                 "PT_PROBE_INTERVAL": "0.2", "PT_PROTECTION_FAKE": "/nonexistent"})
        with env_patch:
            t = threading.Thread(target=d.serve, args=(link,), daemon=True)
            t.start()
            try:
                self.assertTrue(wait_for(lambda: d.status.d.get("state") == "connected" and d.session_written, 10),
                                d.status.d)
                info = d.link_info()
                self.assertEqual(info["reason"], "linked")
                self.assertEqual(info["peer_kind"], "android_host")
                self.assertEqual(info["server_port"], 47775)
                self.assertEqual(info["session_id"], phone.pr.session_id)
                self.assertEqual(info["session_key"], phone.pr.key_hex())
                self.assertEqual(d.status.d["peer_kind"], "android_host")
            finally:
                d.stop = True
                t.join(5)
                d.shutdown_session()
                nc.remove_session()

    def test_phone_room_pair_timeout_uses_phone_message_and_console_keeps_pair_timeout(self):
        # Silent phone room: never answers before pairing timeout -> msg.phone_pair_timeout
        port = free_port()
        d = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:" + PHONE_SSID})
        link = {"transport": "wifi-direct", "role": "guest", "iface": None, "local_ip": "127.0.0.1",
                "peer_ip": "127.0.0.2", "peer_name": PHONE_NAME, "peer_kind": "android_host",
                "extra": {"ssid": PHONE_SSID}}
        env_patch = mock.patch.dict(os.environ, {"PT_PORT_DIAG": str(port), "PT_NO_PAIR": "0",
                                                 "PT_PAIR_TIMEOUT": "0.3", "PT_CONFIRM_TIMEOUT": "5.0",
                                                 "PT_PROBE_INTERVAL": "0.1", "PT_PROTECTION_FAKE": "/nonexistent"})
        with env_patch:
            t = threading.Thread(target=d.serve, args=(link,), daemon=True)
            t.start()
            try:
                t.join(5)
                self.assertFalse(t.is_alive())
                self.assertEqual(d.fail_key, "msg.phone_pair_timeout")
            finally:
                d.stop = True
                t.join(2)
                d.shutdown_session()
                nc.remove_session()

        # Console room with peer that opens pairing (pending) and never confirms -> msg.pair_timeout
        port2 = free_port()
        unconfirmed = FakePhonePair("127.0.0.2", port2, name="ConsoleHost")
        unconfirmed.pr = net_pair.Pairing(auto=False, name="ConsoleHost")
        self.addCleanup(unconfirmed.stop)
        d2 = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:" + HOST_SSID})
        link2 = {"transport": "wifi-direct", "role": "guest", "iface": None, "local_ip": "127.0.0.1",
                 "peer_ip": "127.0.0.2", "peer_name": "ConsoleHost", "extra": {"ssid": HOST_SSID}}
        env_patch2 = mock.patch.dict(os.environ, {"PT_PORT_DIAG": str(port2), "PT_NO_PAIR": "0",
                                                  "PT_PAIR_TIMEOUT": "0.3", "PT_CONFIRM_TIMEOUT": "5.0",
                                                  "PT_PROBE_INTERVAL": "0.1", "PT_PROTECTION_FAKE": "/nonexistent"})
        with env_patch2:
            t2 = threading.Thread(target=d2.serve, args=(link2,), daemon=True)
            t2.start()
            try:
                t2.join(5)
                self.assertFalse(t2.is_alive())
                self.assertEqual(d2.fail_key, "msg.pair_timeout")
            finally:
                d2.stop = True
                t2.join(2)
                d2.shutdown_session()
                nc.remove_session()

    def test_console_style_phone_room_flips_peer_kind_to_console_and_tracks_echo(self):
        port = free_port()
        phone = FakePhonePair("127.0.0.2", port, name=PHONE_NAME, kind="console", echo_pt1=True)
        self.addCleanup(phone.stop)
        d = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:" + PHONE_SSID})
        link = {"transport": "wifi-direct", "role": "guest", "iface": None, "local_ip": "127.0.0.1",
                "peer_ip": "127.0.0.2", "peer_name": PHONE_NAME, "peer_kind": "android_host",
                "extra": {"ssid": PHONE_SSID}}
        env_patch = mock.patch.dict(os.environ, {"PT_PORT_DIAG": str(port), "PT_NO_PAIR": "0",
                                                 "PT_PROBE_INTERVAL": "0.15", "PT_PEER_TIMEOUT": "1.0",
                                                 "PT_PROTECTION_FAKE": "/nonexistent"})
        with env_patch:
            t = threading.Thread(target=d.serve, args=(link,), daemon=True)
            t.start()
            try:
                self.assertTrue(wait_for(lambda: d.status.d.get("state") == "connected" and d.session_written, 10),
                                d.status.d)
                info = d.link_info()
                self.assertEqual(info["reason"], "linked")
                self.assertEqual(info["peer_kind"], "console")
                self.assertNotIn("server_port", info)
                self.assertEqual(info["role"], "guest")
                self.assertEqual(info["session_id"], phone.pr.session_id)
                self.assertEqual(info["session_key"], phone.pr.key_hex())
                self.assertEqual(d.status.d["peer_kind"], "console")
                self.assertIsNotNone(d.status.d["rtt_ms"])
                phone.stop()
                self.assertTrue(wait_for(lambda: d.status.d.get("state") == "error"
                                         and d.status.d.get("message") == "msg.peer_lost", 8), d.status.d)
            finally:
                d.stop = True
                t.join(5)
                d.shutdown_session()
                nc.remove_session()

    def test_unknown_pk_in_hello_is_ignored(self):
        a, b = net_pair.Pairing(), net_pair.Pairing()
        # inject an unknown "pk" value into b's hello
        h = b.hello().decode()
        bad_hello = (h[:-1] + ',"pk":"muos"}').encode()
        a.on_message(bad_hello)
        self.assertEqual(a.state, "pending")
        self.assertIsNone(a.peer_kind)


if __name__ == "__main__":
    unittest.main()
