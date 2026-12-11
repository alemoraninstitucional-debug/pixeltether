"""v0.8.2 Wi-Fi band (Diagnostics > Wi-Fi band: 2.4 / 5 GHz), backend side, against fixtures (local, no radio):
the read-only capability check (no 5 GHz, world domain 00, no-IR / DFS only, OK), 5 GHz room channels never DFS /
no-IR, the automatic fallback to 2.4 GHz, the searcher seeing both bands with a band per room, ptctl arguments."""
import os
import sys
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import net_wfd  # noqa: E402

MODES_AP = "\tSupported interface modes:\n\t\t * managed\n\t\t * AP\n\t\t * monitor\n"
MODES_NO_AP = "\tSupported interface modes:\n\t\t * managed\n\t\t * monitor\n"
BAND1 = ("\tBand 1:\n\t\tFrequencies:\n"
         "\t\t\t* 2412 MHz [1] (20.0 dBm)\n\t\t\t* 2437 MHz [6] (20.0 dBm)\n\t\t\t* 2462 MHz [11] (20.0 dBm)\n")


def band2(flags=None):
    flags = flags or {}
    lines = ["\tBand 2:\n\t\tFrequencies:\n"]
    for f, ch in ((5180, 36), (5200, 40), (5220, 44), (5240, 48), (5260, 52), (5500, 100), (5745, 149)):
        lines.append("\t\t\t* %d MHz [%d] (20.0 dBm)%s\n" % (f, ch, flags.get(ch, " (no IR, radar detection)"
                                                                               if ch in (52, 100) else "")))
    return "".join(lines)


def iw(modes=MODES_AP, five=True, flags=None):
    return "Wiphy phy0\n" + modes + BAND1 + (band2(flags) if five else "")


REG_ES = ("global\ncountry ES: DFS-ETSI\n\t(2400 - 2483 @ 40), (N/A, 20), (N/A)\n"
          "\t(5150 - 5250 @ 80), (N/A, 23), (N/A), NO-OUTDOOR, AUTO-BW\n"
          "\t(5250 - 5350 @ 80), (N/A, 20), (0 ms), NO-OUTDOOR, DFS, AUTO-BW\n")
REG_00 = ("global\ncountry 00: DFS-UNSET\n\t(2402 - 2472 @ 40), (6, 20), (N/A)\n"
          "\t(5170 - 5250 @ 80), (6, 20), (N/A), AUTO-BW, PASSIVE-SCAN\n")
REG_NOIR = REG_ES.replace("NO-OUTDOOR, AUTO-BW\n\t(5250", "NO-IR, AUTO-BW\n\t(5250")
REG_DFS = REG_ES.replace("(5150 - 5250 @ 80), (N/A, 23), (N/A), NO-OUTDOOR", "(5150 - 5250 @ 80), (N/A, 23), (0 ms), DFS")


class CapabilityMatrix(unittest.TestCase):
    def check(self, iw_text, reg):
        return broker.band5_room(iw_text, reg)

    def test_ok(self):
        r = self.check(iw(), REG_ES)
        self.assertEqual((r["ok"], r["reason"], r["channels"], r["country"], r["radio_5ghz"]),
                         (True, None, [36, 40, 44, 48], "ES", True))

    def test_no_5ghz_radio(self):
        r = self.check(iw(five=False), REG_ES)
        self.assertEqual((r["ok"], r["reason"], r["radio_5ghz"]), (False, "no_5ghz", False))

    def test_no_ap_mode(self):
        self.assertEqual(self.check(iw(modes=MODES_NO_AP), REG_ES)["reason"], "no_5ghz")

    def test_world_domain_00(self):
        r = self.check(iw(), REG_00)
        self.assertEqual((r["ok"], r["reason"], r["channels"]), (False, "world", []))
        self.assertEqual(r["radio_channels"], [36, 40, 44, 48], "what a real country could allow")

    def test_no_country_at_all(self):
        self.assertEqual(self.check(iw(), "global\n")["reason"], "world")

    def test_no_ir_only(self):
        noir = {36: " (no IR)", 40: " (no IR)", 44: " (no IR)", 48: " (no IR)"}
        self.assertEqual(self.check(iw(flags=noir), REG_ES)["reason"], "region")
        self.assertEqual(self.check(iw(), REG_NOIR)["reason"], "region", "NO-IR rule in iw reg get")
        self.assertEqual(self.check(iw(), REG_DFS)["reason"], "region", "DFS rule over 36-48")

    def test_some_channels_blocked(self):
        r = self.check(iw(flags={36: " (disabled)", 44: " (no IR)"}), REG_ES)
        self.assertEqual((r["ok"], r["channels"]), (True, [40, 48]))

    def test_iw_missing(self):
        r = self.check("", "")
        self.assertEqual((r["ok"], r["reason"], r["radio_5ghz"]), (False, "unknown", None))

    def test_never_dfs_or_no_ir_channels(self):
        allowed = set(broker.ROOM_5G.values())
        self.assertEqual(allowed, {36, 40, 44, 48})
        for flags in ({}, {36: " (no IR)"}, {40: " (radar detection)"}, {44: " (passive scan)"}):
            for ch in self.check(iw(flags=flags), REG_ES)["channels"]:
                self.assertIn(ch, allowed)
                self.assertNotIn(ch, flags)
        for bad in (52, 100, 149, 165, 6, True, "36", 0):
            with self.assertRaises(broker.BrokerError, msg=repr(bad)):
                broker.v_room_channel(bad)

    def test_read_only(self):
        with mock.patch.object(broker, "_exec", return_value=(0, REG_ES)) as ex, \
                mock.patch.object(broker, "_iw_list", return_value=iw()):
            broker.band5_room()
        for c in ex.call_args_list:
            self.assertEqual(c.args[0], ["iw", "reg", "get"])
            self.assertEqual(c.kwargs.get("root"), False)


class ApOn5(unittest.TestCase):
    def run_up(self, channel, info_channels=(36, 40, 44, 48)):
        seen = []

        def checked(argv, timeout=None):
            seen.append(list(argv))
            return 0, ""
        info = {"ok": bool(info_channels), "reason": None if info_channels else "region",
                "channels": list(info_channels)}
        with mock.patch.object(broker, "_checked", side_effect=checked), \
                mock.patch.object(broker, "_exec", return_value=(0, "")), \
                mock.patch.object(broker, "band5_room", return_value=info):
            rc, out = broker.nm_ap_up("wlan0", "PixelTether-Test-1234", "secretpass1", channel)
        return rc, out, seen

    def test_band_a_and_the_channel(self):
        rc, _out, seen = self.run_up(40)
        self.assertEqual(rc, 0)
        add = seen[0]
        self.assertEqual(add[add.index("802-11-wireless.band") + 1], "a")
        self.assertEqual(add[add.index("802-11-wireless.channel") + 1], "40")

    def test_rechecked_in_the_broker(self):
        rc, out, seen = self.run_up(36, info_channels=(40,))
        self.assertEqual((rc, seen), (1, []), "a channel band5_room() does not allow is never asked for")
        self.assertIn("not usable", out)

    def test_5ghz_failure_is_not_retried_without_channel(self):
        seen = []

        def checked(argv, timeout=None):
            seen.append(list(argv))
            return 4, "Error: channel not supported"
        with mock.patch.object(broker, "_checked", side_effect=checked), \
                mock.patch.object(broker, "_exec", return_value=(0, "")), \
                mock.patch.object(broker, "band5_room", return_value={"ok": True, "reason": None, "channels": [36]}):
            rc, _ = broker.nm_ap_up("wlan0", "PixelTether-Test-1234", "secretpass1", 36)
        self.assertEqual((rc, len(seen)), (4, 1), "no channel-less retry on 5 GHz: the caller falls back to 2.4")


class Ctx(object):
    def __init__(self, wish):
        self.band_wish, self.room_band, self.room_band_note = wish, None, None
        self.journal = mock.Mock(ops=[])
        self.lines, self.st = [], {}

    def log(self, s):
        self.lines.append(s)

    def status(self, **kw):
        self.st.update(kw)


class Fallback(unittest.TestCase):
    def host(self, wish, info, results):
        calls = []

        def up(iface, ssid, psk, channel5=None):
            calls.append(channel5)
            return results.pop(0)
        ctx = Ctx(wish)
        import wifi_country
        fix = {"before": "ES", "after": "ES", "country": None, "source": "current", "applied": False,
               "reason": None, "detail": ""}
        with mock.patch.object(broker, "nm_active_wifi", return_value=None), \
                mock.patch.object(wifi_country, "phy_of", return_value="phy0"), \
                mock.patch.object(wifi_country, "ensure_for_room", return_value=fix), \
                mock.patch.object(broker, "band5_room", return_value=info), \
                mock.patch.object(broker, "nm_ap_up", side_effect=up), \
                mock.patch.object(net_wfd.net_hotspot, "verify_ap"), \
                mock.patch.object(net_wfd, "_ensure_ip"):
            net_wfd._host_nmcli(ctx, "wlan0", "PixelTether-Test-1234", "secretpass1")
        return ctx, calls

    OK = {"ok": True, "reason": None, "channels": [40, 44]}

    def test_5ghz_room(self):
        ctx, calls = self.host("5", self.OK, [(0, "")])
        self.assertEqual((ctx.room_band, ctx.room_band_note, calls), ("5", None, [40]))
        self.assertIn("wifi room: on 5 GHz channel 40", ctx.lines)

    def test_5ghz_fails_then_2_4_and_said_in_the_log(self):
        ctx, calls = self.host("5", self.OK, [(4, "no"), (0, "")])
        self.assertEqual((ctx.room_band, ctx.room_band_note, calls), ("2.4", "failed", [40, None]))
        self.assertTrue(any("falling back to 2.4 GHz" in s for s in ctx.lines))

    def test_region_does_not_try_5ghz(self):
        ctx, calls = self.host("5", {"ok": False, "reason": "region", "channels": []}, [(0, "")])
        self.assertEqual((ctx.room_band, ctx.room_band_note, calls), ("2.4", "region", [None]))

    def test_default_2_4_never_looks_at_5ghz(self):
        ctx, calls = self.host(None, self.OK, [(0, "")])
        self.assertEqual((ctx.room_band, ctx.room_band_note, calls), ("2.4", None, [None]))

    def test_link_not_failed_by_the_band(self):
        ctx = Ctx("5")
        ctx.check = lambda: None

        def hoster(c, iface, ssid, psk):
            c.room_band, c.room_band_note = "2.4", "failed"
            return iface
        with mock.patch.object(net_wfd, "detect_backends", return_value=[("nmcli-ap", "wlan0")]), \
                mock.patch.dict(net_wfd.HOSTERS, {"nmcli-ap": hoster}), \
                mock.patch.object(net_wfd, "clear_ap_unsupported"):
            link = net_wfd.setup_listen(ctx)
        self.assertEqual(link["role"], "host")
        self.assertEqual((ctx.st["room_band"], ctx.st["room_band_note"]), ("2.4", "failed"))

    def test_other_backends_report_the_band_honestly(self):
        ctx = Ctx("5")
        ctx.check = lambda: None
        with mock.patch.object(net_wfd, "detect_backends", return_value=[("connman-ap", "wlan0")]), \
                mock.patch.dict(net_wfd.HOSTERS, {"connman-ap": lambda c, i, s, p: i}), \
                mock.patch.object(net_wfd, "clear_ap_unsupported"):
            net_wfd.setup_listen(ctx)
        self.assertEqual((ctx.st["room_band"], ctx.st["room_band_note"]), (None, "backend"))


NMCLI_SCAN = ("PixelTether-Alpha-a1b2:2437 MHz\nPixelTether-Beta-c3d4:5180 MHz\nHomeWifi:5500 MHz\n"
              "PixelTether-Alpha-a1b2:2437 MHz\n")
IW_SCAN = ("BSS 00:11:22:33:44:55(on wlan0)\n\tfreq: 5200\n\tSSID: PixelTether-Gamma-e5f6\n"
           "BSS 00:11:22:33:44:66(on wlan0)\n\tfreq: 2412\n\tSSID: PixelTether-Delta-0708\n"
           "BSS 00:11:22:33:44:77(on wlan0)\n\tfreq: 2412\n\tSSID: Neighbour\n")


class Searcher(unittest.TestCase):
    def test_nmcli_scan_keeps_the_frequency(self):
        with mock.patch.object(broker, "_checked", return_value=(0, NMCLI_SCAN)) as ch:
            rooms = broker.nm_list_rooms("wlan0")
        self.assertEqual(rooms, [["PixelTether-Alpha-a1b2", 2437], ["PixelTether-Beta-c3d4", 5180]])
        self.assertIn("SSID,FREQ", ch.call_args.args[0])
        with mock.patch.object(broker, "_checked", return_value=(0, NMCLI_SCAN)):
            self.assertEqual(broker.nm_list_ssids("wlan0"), ["PixelTether-Alpha-a1b2", "PixelTether-Beta-c3d4"])

    def test_found_rooms_need_no_probe(self):
        with mock.patch.object(broker, "_checked", return_value=(0, NMCLI_SCAN)) as ch:
            broker.nm_list_rooms("wlan0")
        self.assertEqual(ch.call_count, 1)

    def test_nothing_found_probes_for_direct_rooms(self):
        """a phone room not heard in a normal scan: one probe scan for the Wi-Fi Direct wildcard, then the list"""
        phone = "DIRECT-PT-V2408A:5765 MHz\nOffice:2412 MHz\n"
        replies = [(0, "Office:2412 MHz\n"), (0, ""), (0, phone)]
        with mock.patch.object(broker, "_checked", side_effect=replies) as ch, \
                mock.patch.object(broker.time, "sleep") as sl:
            rooms = broker.nm_list_rooms("wlan0")
        self.assertEqual(rooms, [["DIRECT-PT-V2408A", 5765]])
        cmds = [c.args[0] for c in ch.call_args_list]
        self.assertEqual(cmds[1], ["nmcli", "device", "wifi", "rescan", "ifname", "wlan0", "ssid", "DIRECT-"])
        self.assertEqual(cmds[2][-2:], ["--rescan", "no"])
        sl.assert_called_once()

    def test_failed_probe_is_not_waited_for(self):
        replies = [(0, ""), (1, "Error: scanning not allowed")]
        with mock.patch.object(broker, "_checked", side_effect=replies) as ch, \
                mock.patch.object(broker.time, "sleep") as sl:
            self.assertEqual(broker.nm_list_rooms("wlan0"), [])
        self.assertEqual(ch.call_count, 2)
        sl.assert_not_called()

    def test_iw_scan_keeps_the_frequency(self):
        self.assertEqual(broker.iw_scan_rooms("wlan0", IW_SCAN),
                         [["PixelTether-Delta-0708", 2412], ["PixelTether-Gamma-e5f6", 5200]])

    def test_finds_both_bands_with_a_badge(self):
        net_wfd.SCAN_FREQ.clear()
        with mock.patch.object(net_wfd, "p2p_available", return_value=False), \
                mock.patch.object(net_wfd, "detect_backends", return_value=[("nmcli-ap", "wlan0")]), \
                mock.patch.object(broker, "nm_list_rooms", return_value=[["PixelTether-Alpha-a1b2", 2437],
                                                                          ["PixelTether-Beta-c3d4", 5180]]):
            peers = net_wfd.scan()
        self.assertEqual(sorted((p["name"][:4], p.get("band")) for p in peers), [("Alph", "2.4"), ("Beta", "5")])

    def test_band_of(self):
        self.assertEqual([net_wfd.band_of(f) for f in (2412, 2484, 5180, 5825, None, 6000)],
                         ["2.4", "2.4", "5", "5", None, None])


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        import ptctl
        with mock.patch.object(ptctl, "stop_stale_session", return_value=None), \
                mock.patch.object(net_wfd, "wifi_direct_mode", return_value="ap"), \
                mock.patch.object(ptctl, "start_daemon", side_effect=lambda req: (req, 0)) as sd:
            out, code = ptctl.cmd_wifi_direct(list(args))
        return out, code, sd

    def test_listen_band(self):
        out, code, _ = self.run_cli("listen", "--ask", "--band", "5")
        self.assertEqual((code, out.get("band"), out.get("ask")), (0, None, True))   # v0.8.4: rooms 2.4 GHz
        out, code, _ = self.run_cli("listen", "--band", "5")
        self.assertEqual((code, out.get("band")), (0, "5"))
        out, code, _ = self.run_cli("listen", "--ask", "--band", "2.4")
        self.assertEqual((code, "band" in out), (0, False))
        out, code, sd = self.run_cli("listen", "--band", "6")
        self.assertEqual(out.get("error"), "msg.bad_args")
        self.assertFalse(sd.called)

    def test_wifi_band_is_read_only(self):
        import ptctl
        with mock.patch.object(broker, "band5_room", return_value={"ok": False, "reason": "region", "channels": [],
                                                                   "country": "00", "radio_5ghz": True}), \
                mock.patch.object(net_wfd, "room_iface", return_value=("wlan0", "nmcli-ap", "wlan0")), \
                mock.patch.object(broker, "_exec", return_value=(1, "")), \
                mock.patch.object(broker, "reg_set") as rs:
            out, code = ptctl.cmd_wifi(["band"])
        self.assertFalse(rs.called)
        self.assertEqual((code, out["reason"]), (0, "region"))


if __name__ == "__main__":
    unittest.main()
