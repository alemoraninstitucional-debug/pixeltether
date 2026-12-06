"""v0.8.2 Diagnostics > Wi-Fi band (2.4 / 5 GHz), UI side: the row (enabled / disabled with the reason, EN/ES),
the setting is persisted, the host creates its room on 5 GHz when chosen (falls back to 2.4 GHz and says so), the
room list shows the band badge, a 2.4-only searcher gets the hint. Fake ptctl (air directory for two consoles)."""
import os
import unittest
from unittest import mock

from test_ui_common import UITestCase
import test_ui_wifi_rooms as rooms_tests

from ui import input as inp
from ui.screens import ToolsMenu, TransportScreen
from ui.settings import Settings

A, B = inp.ACCEPT, inp.BACK


class BandRow(UITestCase):
    def tools(self, lang="en", band=None):
        app = self.make_app(lang=lang)
        app.push(ToolsMenu())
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

    def disabled(self, reason, lang, expect):
        self.scenario({"wifi band": {"reply": {"ok": False, "reason": reason, "channels": [], "country": "00",
                                               "radio_5ghz": reason != "no_5ghz"}}})
        app = self.tools(lang)
        r, why = self.row(app)
        self.assertFalse(r.enabled, reason)
        self.assertEqual((why.text, why.tone), (expect, "warn"))
        app.screen.sel_id = "wifi-band"
        self.press(app, A)                                 # disabled: nothing happens
        self.assertEqual(Settings().wifi_band, "2.4")

    def test_disabled_no_5ghz(self):
        self.disabled("no_5ghz", "es", "Tu Wi-Fi no soporta 5 GHz")
        self.disabled("no_5ghz", "en", "Your Wi-Fi does not support 5 GHz")

    def test_disabled_region(self):
        self.disabled("region", "es", "Tu región Wi-Fi no permite crear una sala en 5 GHz")
        self.disabled("region", "en", "Your Wi-Fi region does not allow creating a room on 5 GHz")

    def test_saved_5_but_not_possible_now_can_go_back(self):
        Settings().set_wifi_band("5")
        self.scenario({"wifi band": {"reply": {"ok": False, "reason": "region", "channels": [], "radio_5ghz": True}}})
        app = self.tools()
        r, why = self.row(app)
        self.assertTrue(r.enabled, "the way back to 2.4 GHz stays open")
        self.assertEqual(why.tone, "warn")


class RoomsOnBands(rooms_tests.TwoConsoles):
    def test_host_on_5ghz_badge_and_hint(self):
        Settings().set_wifi_band("5")
        a, b, sa, sb = self.room()
        self.assertEqual(self.ap("aaaa")["band"], "5")
        self.assertIn("Room on 5 GHz.", self.texts(a))
        self.assertIn("Some consoles only see 2.4 GHz: if they cannot find you, change the band in Diagnostics.",
                      self.texts(a))
        self.assertIn("Join Alpha  5 GHz", self.texts(b))

    def test_default_room_is_2_4_with_badge(self):
        a, b, sa, sb = self.room(lang_b="es")
        self.assertEqual(self.ap("aaaa")["band"], "2.4")
        self.assertIn("Unirse a Alpha  2.4 GHz", self.texts(b))

    def test_fallback_said_on_screen(self):
        Settings().set_wifi_band("5")
        with mock.patch.dict(os.environ, {"PT_FAKE_BAND5_FAIL": "failed"}):
            a, b, sa, sb = self.room()
        self.assertEqual(self.ap("aaaa")["band"], "2.4")
        self.assertIn("Room on 2.4 GHz (5 GHz: radio refused).", self.texts(a))
        self.assertIn("Join Alpha  2.4 GHz", self.texts(b), "the link is not failed by the band")

    def test_searcher_without_5ghz_gets_the_hint(self):
        Settings().set_wifi_band("5")
        with mock.patch.dict(os.environ, {"PT_FAKE_RADIO5": "0"}):
            a, b, sa, sb = self.room()
            self.assertFalse(any(t.startswith("Join Alpha") for t in self.texts(b)), "a 2.4-only radio sees nothing")
            self.assertNotIn("This console only sees 2.4 GHz", " ".join(self.texts(b)))
            self.clock.advance(TransportScreen.HINT_24_S + 1)
            self.settle(b)
            self.assertIn("This console only sees 2.4 GHz: if you cannot find the room, set the other console to "
                          "2.4 GHz in Diagnostics.", self.texts(b))


def load_tests(loader, tests, pattern):
    """Only this file's tests (RoomsOnBands reuses the two-console helpers, not their tests)."""
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(BandRow))
    for name in sorted(n for n in RoomsOnBands.__dict__ if n.startswith("test_")):
        suite.addTest(RoomsOnBands(name))
    return suite


if __name__ == "__main__":
    unittest.main()
