"""v0.8.3 Wi-Fi country for 5 GHz rooms (fixtures, no radio): the field sequence MX -> 00 at the disconnect
(RG353V dArkOS), the chosen country, a driver that ignores `iw reg set`, restore at teardown and after a crash,
validation, and the per-wiphy check of two-radio consoles (RG35XX-H: `iw list` starts at phy1)."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import net_wfd  # noqa: E402
import wifi_country  # noqa: E402

AP = "\tSupported interface modes:\n\t\t * managed\n\t\t * AP\n"
B24 = "\tBand 1:\n\t\tFrequencies:\n\t\t\t* 2412 MHz [1] (20.0 dBm)\n\t\t\t* 2437 MHz [6] (20.0 dBm)\n"


def b5(flag=""):
    return ("\tBand 2:\n\t\tFrequencies:\n" + "".join("\t\t\t* %d MHz [%d] (20.0 dBm)%s\n" % (f, c, flag)
            for f, c in ((5180, 36), (5200, 40), (5220, 44), (5240, 48))) +
            "\t\t\t* 5260 MHz [52] (20.0 dBm) (no IR, radar detection)\n")


REG_MX = ("global\ncountry MX: DFS-FCC\n\t(2402 - 2472 @ 40), (N/A, 30), (N/A)\n"
          "\t(5170 - 5250 @ 80), (N/A, 17), (N/A), AUTO-BW\n"
          "\t(5250 - 5330 @ 80), (N/A, 24), (0 ms), DFS, AUTO-BW\n")
REG_00 = ("global\ncountry 00: DFS-UNSET\n\t(2402 - 2472 @ 40), (6, 20), (N/A)\n"
          "\t(5170 - 5250 @ 80), (6, 20), (N/A), AUTO-BW, PASSIVE-SCAN\n")
REG_ES = REG_MX.replace("country MX: DFS-FCC", "country ES: DFS-ETSI")


class Radio(object):
    """`iw reg get` / `iw reg set` / `iw list` of one console. obey=False: the kernel keeps 00 (no crda)."""

    def __init__(self, reg, obey=True, flags_follow=True, dump="", scan=""):
        self.reg, self.obey, self.flags_follow, self.sets = reg, obey, flags_follow, []
        self.dump, self.scan, self.scans = dump, scan, []

    def iw_list(self):
        world = "country 00" in self.reg or not self.flags_follow
        return "Wiphy phy0\n" + AP + B24 + b5(" (no IR)" if world else "")

    def exec_(self, argv, root=True, **kw):
        if argv[:3] == ["iw", "reg", "get"]:
            return 0, self.reg
        if argv[:3] == ["iw", "reg", "set"]:
            self.sets.append(argv[3])
            if self.obey:
                self.reg = {"MX": REG_MX, "ES": REG_ES}.get(argv[3], REG_00)
            return 0, ""
        if argv[:2] == ["iw", "dev"] and argv[3:] == ["scan", "dump"]:
            return 0, self.dump
        if argv[:2] == ["iw", "dev"] and argv[3:] == ["scan"]:
            self.scans.append(argv[2])
            return 0, self.scan
        if argv[:2] == ["iw", "dev"]:
            return 0, "phy#0\n\tInterface wlan0\n\t\ttype managed\n"
        return 1, "not faked"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"PIXELTETHER_CONF_DIR": os.path.join(self.tmp, "conf"),
                                                "PT_STATE_DIR": os.path.join(self.tmp, "state")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def radio(self, r):
        p1 = mock.patch.object(broker, "_exec", side_effect=r.exec_)
        p2 = mock.patch.object(broker, "_iw_list", side_effect=r.iw_list)
        p3 = mock.patch.object(wifi_country, "time", mock.Mock(time=lambda: 1000))
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)

    def host(self, results=None):
        """Raise a room with Wi-Fi band = 5 GHz through the nmcli backend (dArkOS)."""
        calls, lines = [], []
        results = list(results or [(0, "")])

        class Ctx(object):
            band_wish, room_band, room_band_note = "5", None, None
            journal = nc.Journal()

            def log(self, s):
                lines.append(s)

        def up(iface, ssid, psk, channel5=None):
            calls.append(channel5)
            return results.pop(0)
        ctx = Ctx()
        with mock.patch.object(broker, "nm_active_wifi", return_value="Home"), \
                mock.patch.object(broker, "nm_ap_up", side_effect=up), \
                mock.patch.object(net_wfd.net_hotspot, "verify_ap"), \
                mock.patch.object(net_wfd, "_ensure_ip"), \
                mock.patch.object(wifi_country, "ensure_for_room",
                                  side_effect=lambda j, p, log, **kw: self.real_ensure(j, p, log, wait=0.0, **kw)):
            net_wfd._host_nmcli(ctx, "wlan0", "PixelTether-Test-1234", "secretpass1")
        return ctx, calls, lines

    real_ensure = staticmethod(wifi_country.ensure_for_room)


def scan_text(*countries):
    out = []
    for i, cc in enumerate(countries):
        out.append("BSS 00:11:22:33:44:%02x(on wlan0)\n\tfreq: 2437\n\tSSID: Net%d\n" % (i, i))
        if cc:
            out.append("\tCountry: %s\tEnvironment: Indoor/Outdoor\n\t\tChannels [1 - 11] @ 30 dBm\n" % cc)
    return "".join(out)


class NearbyParsing(unittest.TestCase):
    def test_country_ie(self):
        self.assertEqual(broker.scan_countries(scan_text("MX", "MX", "US", None)), {"MX": 2, "US": 1})
        self.assertEqual(broker.scan_countries(scan_text(None, None)), {})
        self.assertEqual(broker.scan_countries(""), {})
        raw = "BSS 00:11:22:33:44:55(on wlan0)\n\tSSID: X\n\tUnknown IE (7): 45 53 20 01 0d 14\n"
        self.assertEqual(broker.scan_countries(raw), {"ES": 1}, "raw IE 7")
        junk = scan_text("XX", "00") + "BSS 1(on wlan0)\n\tCountry: 9Z\n"
        self.assertEqual(broker.scan_countries(junk), {})

    def test_majority_never_arbitrary(self):
        self.assertEqual(wifi_country.majority({"MX": 2, "US": 1}), ("MX", 2))
        self.assertEqual(wifi_country.majority({"MX": 1}), ("MX", 1))
        self.assertEqual(wifi_country.majority({"MX": 1, "US": 1}), (None, 0), "a tie is no evidence")
        self.assertEqual(wifi_country.majority({}), (None, 0))

    def test_dump_first_then_one_scan(self):
        r = Radio(REG_00, dump=scan_text("CL"), scan=scan_text("AR"))
        with mock.patch.object(broker, "_exec", side_effect=r.exec_):
            self.assertEqual(broker.nearby_countries("wlan0", active=True)["counts"], {"CL": 1})
            r.dump = ""
            self.assertEqual(broker.nearby_countries("wlan0", active=False)["counts"], {})
            self.assertEqual(r.scans, [])
            self.assertEqual(broker.nearby_countries("wlan0", active=True)["counts"], {"AR": 1})
            self.assertEqual(r.scans, ["wlan0"])


class SourceOrder(Base):
    def test_override_then_learned_then_nearby(self):
        self.radio(Radio(REG_00))
        d = {"nearby": "US", "nearby_at": 1000}
        self.assertEqual(wifi_country.chosen(d), ("US", "nearby"))
        d["learned"] = "MX"
        self.assertEqual(wifi_country.chosen(d), ("MX", "learned"))
        d["manual"] = "CL"
        self.assertEqual(wifi_country.chosen(d), ("CL", "manual"))
        old = {"nearby": "US", "nearby_at": 1000 - wifi_country.NEARBY_MAX_AGE - 1}
        self.assertEqual(wifi_country.chosen(old), (None, None), "a stale nearby country is not used")

    def test_nothing_known_no_scan_when_learned(self):
        r = Radio(REG_MX, scan=scan_text("US"))
        self.radio(r)
        wifi_country.learn()
        r.reg = REG_00
        ctx, calls, _ = self.host()
        self.assertEqual((r.sets, r.scans), (["MX"], []))


class FieldSequence(Base):
    def test_mx_learned_then_00_at_the_disconnect_room_on_5ghz(self):
        r = Radio(REG_MX)
        self.radio(r)
        self.assertEqual(wifi_country.learn(), "MX", "Diagnostics / app start / prepare: learned while connected")
        r.reg = REG_00                                   # nmcli device disconnect wlan0: the hint is dropped
        self.assertEqual(broker.band5_room()["reason"], "world", "the field bug: 5 GHz refused after the drop")
        ctx, calls, lines = self.host()
        self.assertEqual(r.sets, ["MX"])
        self.assertEqual((ctx.room_band, ctx.room_band_note, calls), ("5", None, [36]))
        self.assertEqual([o for o in ctx.journal.ops if o["op"] == "regdomain"][0]["prev"], "00")
        self.assertTrue(any("regdomain 00 -> MX, country MX (learned)" in s for s in lines), lines)
        ctx.journal.undo_all()                           # room teardown
        self.assertEqual(r.sets, ["MX", "00"])
        self.assertIn("country 00", r.reg)

    def test_without_a_known_country_precise_reason(self):
        r = Radio(REG_00)
        self.radio(r)
        ctx, calls, lines = self.host()
        self.assertEqual((r.sets, ctx.room_band, ctx.room_band_note, calls), ([], "2.4", "no_country", [None]))
        self.assertEqual(r.scans, ["wlan0"], "one normal scan for the nearby networks' country first")
        self.assertTrue(any("no nearby network advertises one" in s for s in lines), lines)

    def test_country_from_nearby_networks_when_nothing_learned(self):
        r = Radio(REG_00, scan=scan_text("MX", "MX", "US", None))
        self.radio(r)
        ctx, calls, lines = self.host()
        self.assertEqual((r.sets, ctx.room_band, calls), (["MX"], "5", [36]))
        self.assertEqual(wifi_country.info(current=False)["nearby"], "MX")
        self.assertTrue(any("country MX (nearby)" in s for s in lines), lines)
        ctx.journal.undo_all()
        self.assertEqual(r.sets, ["MX", "00"])

    def test_real_country_untouched(self):
        r = Radio(REG_MX)
        self.radio(r)
        ctx, calls, _ = self.host()
        self.assertEqual((r.sets, ctx.room_band, calls), ([], "5", [36]))
        self.assertFalse([o for o in ctx.journal.ops if o["op"] == "regdomain"])


class Manual(Base):
    def test_chosen_country_wins_over_the_learned_one(self):
        r = Radio(REG_MX)
        self.radio(r)
        wifi_country.learn()
        info = wifi_country.set_manual("ES")
        self.assertEqual((info["mode"], info["manual"], info["learned"]), ("manual", "ES", "MX"))
        r.reg = REG_00
        ctx, calls, _ = self.host()
        self.assertEqual((r.sets, ctx.room_band), (["ES"], "5"))
        self.assertEqual(wifi_country.set_manual(None)["mode"], "auto")
        self.assertEqual(wifi_country.chosen(), ("MX", "learned"))

    def test_rg35xx_world_domain_is_not_greyed_out(self):
        r = Radio(REG_00)
        self.radio(r)
        with mock.patch.object(net_wfd, "room_iface", return_value=("wlan0", "hostapd", "wlan0")), \
                mock.patch.object(broker, "link_info", return_value={}):
            res = wifi_country.band_check()
            self.assertEqual((res["ok"], res["pending_country"]), (True, None),
                             "not greyed out because the domain is 00 now: the room looks around")
            wifi_country.set_manual("MX")
            res = wifi_country.band_check()
        self.assertEqual((res["ok"], res["pending_country"], res["channels"], res["assoc"]),
                         (True, "MX", [36, 40, 44, 48], False))
        self.assertEqual(r.sets, [], "the Diagnostics check never changes the domain")


class DriverIgnores(Base):
    def test_kernel_keeps_00(self):
        r = Radio(REG_00, obey=False)
        self.radio(r)
        wifi_country.set_manual("MX")
        ctx, calls, lines = self.host()
        self.assertEqual((r.sets, ctx.room_band, ctx.room_band_note, calls), (["MX"], "2.4", "ignored", [None]))
        self.assertTrue(any("still 00" in s for s in lines), lines)
        ctx.journal.undo_all()
        self.assertEqual(r.sets, ["MX", "00"], "restored even when it did not take effect")

    def test_domain_set_but_driver_keeps_no_ir_flags(self):
        r = Radio(REG_00, flags_follow=False)
        self.radio(r)
        wifi_country.set_manual("MX")
        ctx, calls, _ = self.host()
        self.assertEqual((ctx.room_band, ctx.room_band_note), ("2.4", "ignored"))


class Restore(Base):
    def test_crash_recovery_from_the_persisted_journal(self):
        r = Radio(REG_00)
        self.radio(r)
        wifi_country.set_manual("MX")
        j = nc.Journal()
        wifi_country.ensure_for_room(j, None, lambda s: None, wait=0.0)
        self.assertIn("country MX", r.reg)
        self.assertIsNone(wifi_country.learn(), "our own hint is never learned")
        nc.Journal().undo_all()                          # next start after a crash: the file is replayed
        self.assertEqual(r.sets, ["MX", "00"])
        self.assertEqual(nc.Journal().ops, [])


ROOM_DUMP = ("BSS 36:05:57:2d:f0:fb(on wlan0)\n\tfreq: 5180\n\tSSID: DIRECT-PT-V2457\n"
             "\tCountry: MX\tEnvironment: Indoor/Outdoor\n"
             "BSS 98:77:e7:84:26:9a(on wlan0)\n\tfreq: 2412\n\tSSID: Home\n\tCountry: ES\tEnvironment: Indoor\n")


class JoinPhoneRoom(Base):
    """Field 2026-12-12 (RG353V, rtw88): joined at 80 MHz under the world domain, the phone's beacons brought its
    country (20 MHz there) and 60 s later the kernel left the channel, every minute. The room's own country is
    set before joining (the fake radio knows MX / ES)."""

    def join(self, r, ssid="DIRECT-PT-V2457"):
        import net_wfd
        ctx = mock.MagicMock()
        ctx.journal = nc.Journal()
        with mock.patch.object(wifi_country, "phy_of", return_value=None):
            net_wfd._country_for_join(ctx, "wlan0", ssid, wait=0.0)
        return ctx

    def test_room_country_set_before_joining_and_world_after(self):
        r = Radio(REG_00, dump=ROOM_DUMP)
        self.radio(r)
        wifi_country.set_manual("ES")                    # the user's choice is not what the room uses
        ctx = self.join(r)
        self.assertEqual(r.sets, ["MX"])
        self.assertIn("country MX", r.reg)
        ctx.journal.undo_all()                           # link end
        self.assertEqual(r.sets, ["MX", "00"])

    def test_room_without_country_or_domain_already_set_changes_nothing(self):
        r = Radio(REG_00, dump=ROOM_DUMP)
        self.radio(r)
        self.join(r, ssid="DIRECT-PT-Other")
        self.assertEqual(r.sets, [])
        r2 = Radio(REG_MX, dump=ROOM_DUMP)                 # already the room's country
        self.radio(r2)
        self.join(r2)
        self.assertEqual(r2.sets, [])

    def test_other_country_left_by_the_home_network_is_replaced(self):
        # field: the domain was MX (the home router's beacons) when joining a room advertising another country
        r = Radio(REG_ES, dump=ROOM_DUMP)
        self.radio(r)
        ctx = self.join(r)
        self.assertEqual(r.sets, ["MX"])
        ctx.journal.undo_all()
        self.assertEqual(r.sets, ["MX", "00"])           # the kernel's own rules afterwards


class Validation(Base):
    def test_codes(self):
        for bad in ("mx", "MEX", "00", "99", "", "M1", "ES;", 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                wifi_country.set_manual(bad)
        for bad in ("mx", "99", "MEX", "-a", 36):
            with self.assertRaises(broker.BrokerError, msg=repr(bad)):
                broker.reg_set(bad)
        with mock.patch.object(broker, "_exec", return_value=(0, "")) as ex:
            broker.reg_set("00")
            broker.reg_set("MX")
        self.assertEqual([c.args[0] for c in ex.call_args_list], [["iw", "reg", "set", "00"], ["iw", "reg", "set", "MX"]])

    def test_ptctl_country(self):
        import ptctl
        out, code = ptctl.cmd_wifi(["country", "set", "es"])
        self.assertEqual((code, out["error"]), (1, "msg.bad_args"))
        out, code = ptctl.cmd_wifi(["country", "set", "00"])
        self.assertEqual(out["error"], "msg.bad_args")
        with mock.patch.object(broker, "_exec", return_value=(0, REG_00)):
            out, code = ptctl.cmd_wifi(["country", "set", "CL"])
            self.assertEqual((code, out["wifi_country"]["manual"], out["wifi_country"]["current"]), (0, "CL", "00"))
            out, code = ptctl.cmd_wifi(["country", "set", "auto"])
            self.assertEqual(out["wifi_country"]["mode"], "auto")

    def test_learn_ignores_world_and_bad_files(self):
        self.assertIsNone(wifi_country.learn(reg_text=REG_00))
        os.makedirs(os.path.join(self.tmp, "conf"))
        with open(os.path.join(self.tmp, "conf", "wifi_country.json"), "w") as f:
            f.write('{"manual": "00", "learned": "x;rm"}')
        self.assertEqual(wifi_country.chosen(), (None, None))


IW_RG35XXH = ("Wiphy phy1\n" + AP + B24 + b5() + "Wiphy phy0\n" + AP + B24)
REG_SELF = REG_MX + "\nphy#1 (self-managed)\ncountry 00: DFS-UNSET\n\t(2402 - 2472 @ 40), (6, 20), (N/A)\n"


class PerPhy(unittest.TestCase):
    def test_both_wiphys_parsed_and_the_hosting_one_used(self):
        self.assertEqual(sorted(broker.iw_phy_texts(IW_RG35XXH)), ["phy0", "phy1"])
        self.assertEqual(broker.band5_room(IW_RG35XXH, REG_MX, phy="phy1")["channels"], [36, 40, 44, 48])
        r = broker.band5_room(IW_RG35XXH, REG_MX, phy="phy0")
        self.assertEqual((r["reason"], r["phy"]), ("no_5ghz", "phy0"))
        with mock.patch.object(net_wfd, "room_iface", return_value=("wlan0", "hostapd", "wlan0")), \
                mock.patch.object(wifi_country, "phy_of", return_value="phy0"), \
                mock.patch.object(wifi_country, "learn"), mock.patch.object(broker, "link_info", return_value={}), \
                mock.patch.object(broker, "_iw_list", return_value=IW_RG35XXH), \
                mock.patch.object(broker, "_exec", return_value=(0, REG_00)):
            res = wifi_country.band_check()
        self.assertEqual((res["ok"], res["reason"]), (False, "no_5ghz"), "greyed out only without 5 GHz AP hardware")
        self.assertIn("no 5 GHz frequency", r["detail"])

    def test_merged_check_no_longer_mixes_radios(self):
        mixed = "Wiphy phy0\n" + B24 + b5() + "\tSupported interface modes:\n\t\t * managed\n" + "Wiphy phy1\n" + AP + B24
        self.assertEqual(broker.band5_room(mixed, REG_MX, phy="phy1")["reason"], "no_5ghz")
        self.assertEqual(broker.band5_room(mixed, REG_MX, phy="phy0")["detail"], "phy0: no AP mode")

    def test_self_managed_wiphy_country(self):
        self.assertEqual(broker.reg_country(REG_SELF), "MX")
        self.assertEqual(broker.reg_country(REG_SELF, "phy1"), "00")
        r = broker.band5_room(IW_RG35XXH, REG_SELF, phy="phy1")
        self.assertEqual((r["reason"], r["self_managed"]), ("world", True))

    def test_room_iface_second_radio(self):
        with mock.patch.object(net_wfd, "detect_backends", return_value=[("hostapd", "wlan0")]), \
                mock.patch.object(net_wfd, "_virtual_ap_possible", return_value=False), \
                mock.patch.object(net_wfd, "_wpa_ap_possible", return_value=False), \
                mock.patch.object(net_wfd.net_hotspot, "second_ap_iface", return_value="wlan1"):
            self.assertEqual(net_wfd.room_iface(), ("wlan1", "hostapd", "wlan0"))


if __name__ == "__main__":
    unittest.main()
