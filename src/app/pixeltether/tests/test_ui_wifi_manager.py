"""v0.8.3 Settings & status > Wi-Fi, UI side: the on-screen keyboard (navigation, layouts, password masking,
every printable ASCII character reachable, fits 320x240 and 640x480 in EN/ES, gamepad buttons), the network list,
joining with the password sent on stdin only (never in argv), precise errors, forget, the optional Wi-Fi country
(never prompted). Fake ptctl."""
import json
import os
import unittest

from test_ui_common import UITestCase
from test_ui_layout import RESOLUTIONS, check_canvas

from ui import input as inp
from ui import keyboard as K
from ui import view
from ui.i18n import I18n
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import CountryScreen, NetworksScreen, ToolsMenu, WifiAdvancedScreen, WifiScreen

A, B, U, D, L_, R = inp.ACCEPT, inp.BACK, inp.UP, inp.DOWN, inp.LEFT, inp.RIGHT


def type_text(app, s):
    """Type s on the on-screen keyboard with the D-pad, A and Y only (like a player would)."""
    kb = app.screen.kb
    for ch in s:
        for _ in range(len(K.LAYOUTS)):
            hit = [(r, c) for r, row in enumerate(kb.rows()[:-1]) for c, k in enumerate(row) if k == ch]
            if hit or ch == " ":
                break
            app.handle(inp.LANG)
        if ch == " ":
            target = (len(kb.rows()) - 1, K.SPECIAL.index("space"))
        else:
            target = hit[0]
        guard = 0
        while (kb.row, kb.col) != target and guard < 60:
            if kb.row != target[0]:
                app.handle(D if kb.row < target[0] else U)
            else:
                app.handle(R if kb.col < target[1] else L_)
            guard += 1
        app.handle(A)


class KeyboardModel(unittest.TestCase):
    def test_every_printable_ascii_reachable(self):
        chars = set("".join("".join(rows) for rows in K.KEYS.values())) | {" "}
        self.assertEqual(chars, {chr(c) for c in range(32, 127)})

    def test_navigation_wraps_and_special_row(self):
        kb = K.Keyboard()
        self.assertEqual(kb.key(), "q")
        kb.move(L_)
        self.assertEqual(kb.key(), "p", "wraps left")
        for _ in range(3):
            kb.move(D)
        self.assertTrue(kb.special_row())
        self.assertEqual(kb.key(), "ok", "col 9 -> the last special key")
        kb.move(D)
        self.assertEqual((kb.row, kb.key()), (0, "9"))
        kb.next_layout(), kb.next_layout(), kb.next_layout()
        kb.row = 4
        kb.col = 9
        kb._clamp()
        self.assertEqual(kb.key(), "ok")

    def test_layouts_and_masking(self):
        kb = K.Keyboard(secret=True, min_len=8)
        kb.type("a")
        kb.next_layout()
        kb.row, kb.col = 1, 0
        kb.press()
        self.assertEqual((kb.text, kb.display(), kb.name), ("aQ", "**", "ABC"))
        kb.toggle_shown()
        self.assertEqual(kb.display(), "aQ")
        kb.backspace()
        self.assertEqual(kb.text, "a")
        self.assertFalse(kb.can_submit())
        plain = K.Keyboard()
        plain.toggle_shown()
        self.assertEqual(plain.display(), "", "a name is always shown")
        long = K.Keyboard(max_len=3)
        for ch in "abcd":
            long.type(ch)
        self.assertEqual(long.text, "abc")

    def test_fits_320x240_and_640x480_both_languages(self):
        for lang in ("en", "es"):
            i18n = I18n(lang=lang)
            for w, h in [(320, 240), (640, 480)] + list(RESOLUTIONS):
                L = layout_for(i18n, w, h)
                self.assertTrue(K.fits(L, i18n.tr), (lang, w, h))


class KeyboardScreenTests(UITestCase):
    def open_kb(self, lang="en", secret=True):
        app = self.make_app(lang=lang)
        self.done = []
        app.push(K.KeyboardScreen("Password for Casa", lambda a, t: self.done.append(t), secret=secret, min_len=8))
        return app

    def test_buttons(self):
        app = self.open_kb()
        self.assertTrue(app.pad.raw_keys, "Start / Select reach the keyboard")
        m = inp.InputMapper(pad=app.pad)
        self.assertEqual(m.feed(("cbutton", inp.C_START, True), 0), [inp.START])
        self.assertEqual(m.feed(("cbutton", inp.C_BACK, True), 0), [inp.SELECT])
        type_text(app, "Ab1 !")
        self.assertEqual(app.screen.kb.text, "Ab1 !")
        app.handle(B)
        self.assertEqual(app.screen.kb.text, "Ab1 ")
        self.assertEqual(app.screen.kb.display(), "****")
        app.handle(inp.STOP)                                     # X: show
        self.assertEqual(app.screen.kb.display(), "Ab1 ")
        app.handle(inp.START)
        self.assertIn("8", app.dialog.text, "too short: said, not submitted")
        app.handle(A)
        type_text(app, "xyzw")
        app.handle(inp.START)
        self.assertEqual(self.done, ["Ab1 xyzw"])
        self.assertFalse(isinstance(app.screen, K.KeyboardScreen))
        self.assertFalse(app.pad.raw_keys, "normal buttons again")
        m = inp.InputMapper(pad=app.pad)
        self.assertEqual(m.feed(("cbutton", inp.C_START, True), 0), [A])

    def test_select_cancels(self):
        app = self.open_kb()
        type_text(app, "abc")
        app.handle(inp.SELECT)
        self.assertEqual(self.done, [])
        self.assertNotIsInstance(app.screen, K.KeyboardScreen)

    def test_drawn_inside_every_size(self):
        for lang in ("en", "es"):
            app = self.open_kb(lang)
            type_text(app, "secret pass")
            for w, h in [(320, 240), (640, 480)]:
                L = layout_for(app.i18n, w, h)
                for row in range(5):
                    app.screen.kb.row = row
                    app.screen.kb._clamp()
                    c = RecordCanvas(w, h)
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "keyboard %s %dx%d" % (lang, w, h))
                    drawn = [t[3] for t in c.texts()]
                    self.assertIn("*" * 11 + "_", drawn)
                    self.assertNotIn("secret", " ".join(drawn), "hidden by default")


class WifiSection(UITestCase):
    def wifi(self, lang="en"):
        app = self.make_app(lang=lang)
        app.push(ToolsMenu())
        app.screen.sel_id = "wifi"
        self.press(app, A)
        self.pump(app)
        return app

    def texts(self, app):
        return [r.text for r in app.screen.rows(app)]

    def test_section_rows(self):
        app = self.wifi("es")
        self.assertIsInstance(app.screen, WifiScreen)
        t = self.texts(app)
        for want in ("Conexión", "Casa", "192.168.1.40", "Wi-Fi: SÍ", "Buscar redes", "Olvidar red: Casa", "Salas",
                     "Banda Wi-Fi: 2.4 GHz", "Avanzado"):
            self.assertTrue(any(want in x for x in t), (want, t))

    def test_scan_list_icons_and_badges(self):
        app = self.wifi()
        app.screen.sel_id = "wifi-scan"
        self.press(app, A)
        self.assertIsInstance(app.screen, NetworksScreen)
        rows = [r for r in app.screen.rows(app) if r.id and r.id.startswith("net:")]
        self.assertEqual([(r.text, r.icon) for r in rows],
                         [("Casa  5 GHz  connected", "sig3l"), ("Vecino 2.4  2.4 GHz", "sig4l"),
                          ("Cafe Libre  2.4 GHz", "sig2"), ("Oficina  5 GHz", "sig1l")])
        self.assertIn("Other network...", self.texts(app))

    def join(self, pw):
        app = self.wifi()
        app.screen.sel_id = "wifi-scan"
        self.press(app, A)
        app.screen.sel_id = "net:1"
        self.press(app, A)
        self.assertIsInstance(app.screen, K.KeyboardScreen)
        self.assertEqual(app.screen.title(app), "Password for Vecino 2.4")
        type_text(app, pw)
        app.handle(inp.START)
        self.pump(app)
        return app

    def test_join_secured_password_on_stdin_only(self):
        app = self.join("hunter2 xyz")
        self.assertEqual(app.dialog.text, "Connected to Vecino 2.4 (192.168.1.41).")
        self.assertIn("wifi connect", self.calls())
        self.assertNotIn("hunter2", open(self.log).read(), "never in argv")
        sent = [json.loads(x) for x in open(self.log + ".stdin")]
        self.assertEqual(sent[-1], {"ssid": "Vecino 2.4", "password": "hunter2 xyz", "security": "psk"})
        app.handle(A)
        self.assertIsInstance(app.screen, WifiScreen, "back to the Wi-Fi section")

    def test_wrong_password_precise(self):
        app = self.join("wrongpass1")
        self.assertIn("Wrong password.", app.dialog.text)

    def test_open_network_joins_directly(self):
        app = self.wifi()
        app.screen.sel_id = "wifi-scan"
        self.press(app, A)
        app.screen.sel_id = "net:2"
        self.press(app, A)
        sent = [json.loads(x) for x in open(self.log + ".stdin")]
        self.assertEqual(sent[-1], {"ssid": "Cafe Libre", "password": None, "security": "open"})

    def test_enterprise_network_said(self):
        app = self.wifi("es")
        app.screen.sel_id = "wifi-scan"
        self.press(app, A)
        app.screen.sel_id = "net:3"
        self.press(app, A)
        self.assertIn("usa la configuración Wi-Fi de tu sistema", app.dialog.text)

    def test_other_network(self):
        app = self.wifi()
        app.screen.sel_id = "wifi-scan"
        self.press(app, A)
        app.screen.sel_id = "other"
        self.press(app, A)
        self.assertEqual(app.screen.title(app), "Network name")
        type_text(app, "Hidden")
        app.handle(inp.START)
        self.assertTrue(app.screen.kb.secret)
        type_text(app, "12345678")
        app.handle(inp.START)
        self.pump(app)
        sent = [json.loads(x) for x in open(self.log + ".stdin")]
        self.assertEqual(sent[-1], {"ssid": "Hidden", "password": "12345678", "hidden": True, "security": "psk"})

    def test_forget(self):
        app = self.wifi()
        app.screen.sel_id = "wifi-forget"
        self.press(app, A)
        self.assertIn("Forget Casa?", app.dialog.text)
        self.press(app, A)
        self.assertEqual(app.dialog.text, "Casa forgotten.")
        self.assertEqual(json.loads(open(self.log + ".stdin").read().splitlines()[-1]), {"ssid": "Casa"})

    def test_repair_wifi_item_en_and_es(self):
        app = self.wifi("en")
        self.assertIn("Repair Wi-Fi", self.texts(app))
        app.screen.sel_id = "wifi-repair"
        self.press(app, A)
        self.assertIn("wifi repair", self.calls())
        self.assertEqual(app.dialog.text, "Wi-Fi repaired.")

        self.scenario({"wifi repair": {"reply": {"repaired": True, "hard_blocked": False, "nm_restarted": True}}})
        app_es = self.wifi("es")
        self.assertIn("Reparar Wi-Fi", self.texts(app_es))
        app_es.screen.sel_id = "wifi-repair"
        self.press(app_es, A)
        self.assertEqual(app_es.dialog.text, "Wi-Fi reparado (servicio de red reiniciado).")

        self.scenario({"wifi repair": {"reply": {"repaired": False, "hard_blocked": True, "nm_restarted": False}}})
        app_hb = self.wifi("en")
        app_hb.screen.sel_id = "wifi-repair"
        self.press(app_hb, A)
        self.assertIn("hardware switch", app_hb.dialog.text)

    def test_startup_auto_check_offers_repair_when_blocked_not_user_off(self):
        self.scenario({"wifi state": {"reply": {
            "state": {"stack": "nmcli", "radio": False, "rfkill_soft": True, "nm_radio": False},
            "baseline": None, "overrides": {}, "needs_repair": True, "user_radio_off": False}}})
        app = self.make_app(lang="en")
        app.tick()
        self.pump(app)
        self.assertIsNotNone(app.dialog)
        self.assertEqual(app.dialog.kind, "confirm")
        self.assertIn("Repair Wi-Fi", app.dialog.text)
        self.press(app, A)
        self.assertIn("wifi repair", self.calls())
        self.assertEqual(app.dialog.text, "Wi-Fi repaired.")

    def test_startup_auto_check_silent_when_user_turned_wifi_off(self):
        self.scenario({"wifi state": {"reply": {
            "state": {"stack": "nmcli", "radio": False, "rfkill_soft": True, "nm_radio": False},
            "baseline": None, "overrides": {"radio": False}, "needs_repair": False, "user_radio_off": True}}})
        app = self.make_app(lang="en")
        app.tick()
        self.pump(app)
        self.assertIsNone(app.dialog)
        self.assertNotIn("wifi repair", self.calls())

    def test_unsupported_firmware(self):
        self.scenario({"wifi current": {"reply": {"stack": "none", "supported": False, "iface": None, "ssid": None}}})
        app = self.wifi("es")
        t = self.texts(app)
        self.assertIn("Usa la configuración Wi-Fi de tu sistema.", t)
        self.assertNotIn("Buscar redes", t)

    def test_country_override_is_optional_under_advanced(self):
        app = self.wifi("es")
        self.assertFalse(any("País Wi-Fi" in x for x in self.texts(app)), "not in the main Wi-Fi list")
        app.screen.sel_id = "wifi-adv"
        self.press(app, A)
        self.assertIsInstance(app.screen, WifiAdvancedScreen)
        self.pump(app)
        self.assertIn("País Wi-Fi: Automático (MX, de tu red Wi-Fi)", self.texts(app))
        app.screen.sel_id = "country"
        self.press(app, A)
        self.assertIsInstance(app.screen, CountryScreen)
        self.assertEqual(app.screen.rows(app)[1].text, "Automático (recomendado)  *")
        app.screen.sel_id = "cc:CL"
        self.press(app, A)
        self.assertIn("wifi country set CL", self.calls())
        self.assertEqual(app.dialog.text, "País Wi-Fi: Chile (CL), elegido.")


if __name__ == "__main__":
    unittest.main()
