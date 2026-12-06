"""v0.8.2 Wi-Fi band (Settings & status > Wi-Fi since v0.8.3) (2.4 / 5 GHz), UI side: the row (enabled / disabled with the reason, EN/ES),
the setting is persisted, the host creates its room on 5 GHz when chosen (falls back to 2.4 GHz and says so), the
room list shows the band badge, a 2.4-only searcher gets the hint. Fake ptctl (air directory for two consoles)."""
import os
import unittest
from unittest import mock

from test_ui_common import UITestCase
import test_ui_wifi_rooms as rooms_tests

from ui import input as inp
from ui.screens import CountryScreen, TransportScreen, WifiScreen
from ui.settings import Settings

A, B = inp.ACCEPT, inp.BACK


class BandRow(UITestCase):
    """Settings & status > Wi-Fi (v0.8.3): greyed out ONLY when the hardware cannot host a 5 GHz room."""
    def tools(self, lang="en", band=None):
        app = self.make_app(lang=lang)
        app.push(WifiScreen())
        self.pump(app)
        self.pump(app)
        return app

    def row(self, app):
        rows = app.screen.rows(app)
        i = [r.id for r in rows].index("wifi-band")
        return rows[i], rows[i + 1]

    def test_default_2_4_and_enabled(self):
        app = self.tools()
        r, nxt = self.row(app)
        self.assertEqual((r.text, r.enabled), ("Wi-Fi band: 2.4 GHz", True))
        self.assertNotEqual(nxt.tone, "warn")
        app = self.tools("es")
        self.assertEqual(self.row(app)[0].text, "Banda Wi-Fi: 2.4 GHz")

    def test_choose_5_checks_then_saves(self):
        app = self.tools()
        app.screen.sel_id = "wifi-band"
        self.press(app, A)
        self.assertEqual(Settings().wifi_band, "5", "persisted")
        self.assertIn("less interference and latency", app.dialog.text)
        self.assertIn("shorter range through walls", app.dialog.text)
        self.press(app, A)
        self.assertEqual(self.row(app)[0].text, "Wi-Fi band: 5 GHz")
        self.assertIn("wifi band", self.calls(keep_info=True))
        self.press(app, A, A)                              # back to 2.4 (no check needed)
        self.assertEqual(Settings().wifi_band, "2.4")

    def reply(self, reason, **kw):
        d = {"ok": False, "reason": reason, "channels": [], "country": "MX", "radio_5ghz": reason != "no_5ghz"}
        d.update(kw)
        self.scenario({"wifi band": {"reply": d}})

    def test_disabled_only_without_5ghz_hardware(self):
        for lang, expect in (("es", "Tu Wi-Fi no permite crear salas en 5 GHz"),
                             ("en", "Your Wi-Fi cannot create rooms on 5 GHz")):
            self.reply("no_5ghz")
            app = self.tools(lang)
            r, why = self.row(app)
            self.assertFalse(r.enabled)
            self.assertEqual((why.text, why.tone), (expect, "warn"))
            app.screen.sel_id = "wifi-band"
            self.press(app, A)                             # disabled: nothing happens
            self.assertEqual(Settings().wifi_band, "2.4")

    @unittest.skip("v0.8.4: rooms are 2.4 GHz only; no pending-country line")
    def test_world_domain_now_is_not_greyed_out_and_no_prompt(self):
        self.scenario({"wifi band": {"reply": {"ok": True, "reason": None, "channels": [36, 40, 44, 48],
                                               "country": "00", "radio_5ghz": True, "pending_country": None,
                                               "pending_source": None}}})
        app = self.tools("es")
        r, _ = self.row(app)
        self.assertTrue(r.enabled)
        app.screen.sel_id = "wifi-band"
        self.press(app, A)
        self.assertEqual(Settings().wifi_band, "5")
        self.assertNotIsInstance(app.screen, CountryScreen, "the country is never asked for")
        self.press(app, A)
        self.assertIn("El país Wi-Fi se busca en las redes cercanas al crear la sala; si ninguna lo indica, la sala "
                      "usa 2.4 GHz.", [x.text for x in app.screen.rows(app)])

    @unittest.skip("v0.8.4: rooms are 2.4 GHz only; no pending-country line")
    def test_pending_country_said(self):
        Settings().set_wifi_band("5")
        self.scenario({"wifi band": {"reply": {"ok": True, "reason": None, "channels": [36], "country": "00",
                                               "radio_5ghz": True, "pending_country": "MX",
                                               "pending_source": "nearby"}}})
        app = self.tools("es")
        self.assertIn("Las salas en 5 GHz usarán el país Wi-Fi MX (de redes cercanas).",
                      [x.text for x in app.screen.rows(app)])

    def test_real_country_forbids(self):
        self.reply("region")
        app = self.tools()
        r, why = self.row(app)
        self.assertEqual((r.enabled, why.text), (True, "Your Wi-Fi country (MX) does not allow rooms on 5 GHz"))
        app.screen.sel_id = "wifi-band"
        self.press(app, A)
        self.assertEqual(Settings().wifi_band, "2.4")
        self.assertEqual(app.dialog.text, "Your Wi-Fi country (MX) does not allow rooms on 5 GHz")

    def test_saved_5_but_not_possible_now_can_go_back(self):
        Settings().set_wifi_band("5")
        self.reply("no_5ghz")
        app = self.tools()
        r, why = self.row(app)
        self.assertTrue(r.enabled, "the way back to 2.4 GHz stays open")
        self.assertEqual(why.tone, "warn")


class RoomsOnBands(rooms_tests.TwoConsoles):
    @unittest.skip("v0.8.4: rooms are 2.4 GHz only; no pending-country line")
    def test_host_on_5ghz_badge_and_hint(self):
        Settings().set_wifi_band("5")
        a, b, sa, sb = self.room()
        self.assertEqual(self.ap("aaaa")["band"], "5")
        self.assertIn("Room on 5 GHz.", self.texts(a))
        self.assertIn("Some consoles only see 2.4 GHz: if they cannot find you, change the band in Settings & status > Wi-Fi.",
                      self.texts(a))
        self.assertIn("Join Alpha  5 GHz", self.texts(b))

    def test_default_room_is_2_4_with_badge(self):
        a, b, sa, sb = self.room(lang_b="es")
        self.assertEqual(self.ap("aaaa")["band"], "2.4")
        self.assertIn("Unirse a Alpha  2.4 GHz", self.texts(b))

    @unittest.skip("v0.8.4: rooms are 2.4 GHz only; no pending-country line")
    def test_fallback_said_on_screen(self):
        Settings().set_wifi_band("5")
        with mock.patch.dict(os.environ, {"PT_FAKE_BAND5_FAIL": "failed"}):
            a, b, sa, sb = self.room()
        self.assertEqual(self.ap("aaaa")["band"], "2.4")
        self.assertIn("Room on 2.4 GHz (5 GHz: radio refused).", self.texts(a))
        self.assertIn("Join Alpha  2.4 GHz", self.texts(b), "the link is not failed by the band")

    @unittest.skip("v0.8.4: rooms are 2.4 GHz only; no pending-country line")
    def test_searcher_without_5ghz_gets_the_hint(self):
        Settings().set_wifi_band("5")
        with mock.patch.dict(os.environ, {"PT_FAKE_RADIO5": "0"}):
            a, b, sa, sb = self.room()
            self.assertFalse(any(t.startswith("Join Alpha") for t in self.texts(b)), "a 2.4-only radio sees nothing")
            self.assertNotIn("This console only sees 2.4 GHz", " ".join(self.texts(b)))
            self.clock.advance(TransportScreen.HINT_24_S + 1)
            self.settle(b)
            self.assertIn("This console only sees 2.4 GHz: if you cannot find the room, set the other console to "
                          "2.4 GHz in Settings & status > Wi-Fi.", self.texts(b))


def load_tests(loader, tests, pattern):
    """Only this file's tests (RoomsOnBands reuses the two-console helpers, not their tests)."""
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(BandRow))
    for name in sorted(n for n in RoomsOnBands.__dict__ if n.startswith("test_")):
        suite.addTest(RoomsOnBands(name))
    return suite


if __name__ == "__main__":
    unittest.main()
