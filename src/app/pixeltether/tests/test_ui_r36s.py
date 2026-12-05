"""v0.8.1: R36S advice (cable: it must give power, never R36S to R36S, the OTG port holds the cable or the Wi-Fi
adapter; Wi-Fi: a USB adapter is the only way), the host-only cable option (forced host behind one explicit
confirmation), and the "the cable keeps dropping" hint on the Cable screen."""
import os
import unittest
from unittest import mock

from test_ui_common import UITestCase

from test_ui_layout import RESOLUTIONS, check_canvas
from test_ui_usbroles import caps
from test_ui_wifi_adapter import CAPS as NO_WIFI
from ui import input as inp
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import TransportScreen

A, B = inp.ACCEPT, inp.BACK


def r36s_caps(r36s=True, host_only=False):
    c = caps(host_only=host_only)
    c["caps"]["reply"] = dict(c["caps"]["reply"], board={"r36s": r36s, "why": "test"})
    return c


class Cable(UITestCase):
    def open_usb(self, lang="en"):
        app = self.make_app(lang=lang)
        app.push(TransportScreen("usb"))
        self.pump(app)
        return app

    def items(self, app):
        return {r.id: r for r in app.screen.rows(app) if r.kind == "item"}

    def texts(self, app):
        return [r.text for r in app.screen.rows(app) if r.kind == "text"]

    def starts(self):
        return [c for c in self.calls() if c.startswith("usb start")]

    def test_r36s_dialog_then_forced_host(self):
        for lang, head, never in (("en", "R36S: its DC port only charges", "Never R36S to R36S by cable."),
                                  ("es", "R36S: su puerto DC solo carga", "Nunca R36S con R36S por cable.")):
            self.scenario(r36s_caps())
            app = self.open_usb(lang)
            it = self.items(app)
            self.assertEqual(it["cable-usb"].text, app.tr("tr.usb_cable_give"))
            self.assertIn(app.tr("tr.r36s_cable_short"), self.texts(app))
            self.press(app, A)
            d = app.dialog
            self.assertTrue(d.text.startswith(head), d.text)
            self.assertIn(never, d.text)
            self.assertIn(app.tr("tr.usb_host_only_confirm"), d.text, "the explicit 'gives power' confirmation")
            self.assertIn("OTG", d.text)
            self.assertEqual((d.tone, d.hints), ("warn", [("A", "hint.continue"), ("B", "hint.back")]))
            for w, h in RESOLUTIONS:                      # readable at 640x480 and the smaller layouts
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "r36s dialog %s %dx%d" % (lang, w, h))
            n = len(self.starts())
            self.press(app, B)                            # back: nothing started
            self.assertIsNone(app.dialog)
            self.assertEqual(len(self.starts()), n)
            self.press(app, A, A)                         # continue: the forced-host flow (transmit), no 2nd question
            self.assertEqual(self.starts()[-1], "usb start --role transmit")
            self.assertIsNone(app.dialog)
            self.assertEqual(app.screen.mode, "progress")
            self.assertEqual(app.screen.power_role(app), "give")

    def test_host_only_without_r36s_uses_the_otg_warning(self):
        self.scenario(r36s_caps(r36s=False, host_only=True))
        app = self.open_usb()
        self.press(app, A)
        self.assertTrue(app.dialog.text.startswith(app.tr("tr.usb_otg_warning_dialog")))
        self.assertIn(app.tr("tr.usb_host_only_confirm"), app.dialog.text)
        self.assertNotIn("R36S", app.dialog.text)
        self.press(app, A)
        self.assertEqual(self.starts()[-1], "usb start --role transmit")

    def test_other_consoles_keep_the_automatic_cable(self):
        self.scenario(r36s_caps(r36s=False))
        app = self.open_usb()
        self.assertEqual(self.items(app)["cable-usb"].text, app.tr("tr.usb_cable_auto"))
        self.press(app, A)
        self.assertEqual(app.dialog.text, app.tr("tr.usb_otg_warning_dialog"))
        self.press(app, A)
        self.assertEqual(self.starts()[-1], "usb start --role otg")

    def test_advanced_receive_disabled_on_host_only(self):
        self.scenario(r36s_caps())
        app = self.open_usb()
        app.screen.sel_id = "usb-advanced"
        self.press(app, A)
        self.pump(app)
        self.assertFalse(self.items(app)["usb-receive"].enabled)

    def test_host_no_power_error_is_explained(self):
        for lang in ("en", "es"):
            self.scenario(r36s_caps())
            app = self.open_usb(lang)
            self.press(app, A, A)
            self.set_status(state="error", transport="usb", message="msg.usb_host_no_power")
            app.refresh_status()
            self.assertIn(app.tr("msg.usb_host_no_power"), self.texts(app))
            self.assertIn("OTG", app.tr("msg.usb_host_no_power"))

    def test_cable_drop_hint_on_the_cable_screen(self):
        for lang, start in (("en", "The cable keeps dropping. Try it the other way round"),
                            ("es", "El cable se corta una y otra vez. Prueba al revés")):
            self.scenario(caps())
            app = self.open_usb(lang)
            self.press(app, A, A)
            for state in ("waiting_usb", "connected", "searching"):
                self.set_status(state=state, transport="usb", usb_hint="msg.usb_cable_drops", usb_detected="host")
                app.refresh_status()
                rows = [r for r in app.screen.rows(app) if r.kind == "text" and r.text.startswith(start)]
                self.assertEqual(len(rows), 1, state)
                self.assertEqual(rows[0].tone, "warn")
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "drop hint %s %dx%d" % (lang, w, h))
            self.set_status(state="waiting_usb", transport="usb", usb_hint=None)
            app.refresh_status()
            self.assertFalse([t for t in self.texts(app) if t.startswith(start)])


def rk_caps(host_only=False, r36s=False):
    c = caps(host_only=host_only)
    c["caps"]["reply"] = dict(c["caps"]["reply"], board={"r36s": r36s, "rk3326_legacy": True, "family": "Anbernic RG351",
                                                         "port": "legacy", "why": "test"})
    return c


class RK3326Family(UITestCase):
    """RK3326 legacy-port consoles (RG351, ODROID-GO, ...): the possible 5 V on 5 V risk before any cable start."""

    def open_usb(self, lang="en"):
        app = self.make_app(lang=lang)
        app.push(TransportScreen("usb"))
        self.pump(app)
        return app

    def test_auto_cable_warns_first(self):
        for lang, part in (("en", "possibly damage the ports"), ("es", "posiblemente dañar los puertos")):
            self.scenario(rk_caps())
            app = self.open_usb(lang)
            texts = [r.text for r in app.screen.rows(app) if r.kind == "text"]
            self.assertIn(app.tr("tr.rk3326_cable_short"), texts)
            self.press(app, A)
            d = app.dialog.text
            self.assertEqual(d, app.tr("tr.rk3326_cable_popup"))
            self.assertIn(part, d)
            self.assertIn("Wi-Fi", d)
            self.assertIn("OTG", d)
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "rk3326 dialog %s %dx%d" % (lang, w, h))
            self.press(app, A)
            self.assertEqual([c for c in self.calls() if c.startswith("usb start")][-1], "usb start --role otg")

    def test_host_only_rk3326_dialog(self):
        self.scenario(rk_caps(host_only=True))
        app = self.open_usb()
        self.press(app, A)
        self.assertTrue(app.dialog.text.startswith(app.tr("tr.rk3326_cable_popup")))
        self.assertIn(app.tr("tr.usb_host_only_confirm"), app.dialog.text)

    def test_r36s_keeps_its_own_dialog(self):
        self.scenario(rk_caps(r36s=True))
        app = self.open_usb()
        self.press(app, A)
        self.assertTrue(app.dialog.text.startswith(app.tr("tr.r36s_cable_popup")))

    def test_no_warning_elsewhere(self):
        self.scenario(caps())
        app = self.open_usb()
        texts = [r.text for r in app.screen.rows(app) if r.kind == "text"]
        self.assertNotIn(app.tr("tr.rk3326_cable_short"), texts)
        self.press(app, A)
        self.assertEqual(app.dialog.text, app.tr("tr.usb_otg_warning_dialog"))


class PortTypeRow(UITestCase):
    def test_port_type_row_both_languages(self):
        for pt, en, es, tone in (("legacy", "! Port type: legacy wiring (no CC controller)",
                                  "! Tipo de puerto: cableado heredado (sin controlador CC)", "warn"),
                                 ("usb-c", "OK Port type: USB-C with negotiation",
                                  "OK Tipo de puerto: USB-C con negociación", "ok"),
                                 ("unknown", "? Port type: unknown", "? Tipo de puerto: desconocido", None)):
            for lang, want in (("en", en), ("es", es)):
                self.scenario({"diag full": {"reply": {"summary": {"udc": ["ff300000.usb"], "port_type": pt,
                                                                      "port_why": "test"}}}})
                app = self.make_app(lang=lang)
                app.push(__import__("ui.screens", fromlist=["x"]).UsbDiagScreen())
                self.pump(app)
                rows = [r for r in app.screen.rows(app) if r.kind == "text" and "Port type" in r.text or
                        r.kind == "text" and "Tipo de puerto" in r.text]
                self.assertEqual([r.text for r in rows], [want], (pt, lang))
                self.assertEqual(rows[0].tone, tone)


class Wifi(UITestCase):
    def setUp(self):
        UITestCase.setUp(self)
        self.sysroot = os.path.join(self.tmp, "sys")
        os.makedirs(os.path.join(self.sysroot, "class", "net", "lo"))
        p = mock.patch.dict(os.environ, {"PT_UI_SYS_ROOT": self.sysroot})
        p.start()
        self.addCleanup(p.stop)

    def open_wifi(self, c, lang="en"):
        self.scenario({"caps": {"reply": c}})
        app = self.make_app(lang=lang)
        app.push(TransportScreen("wifi-direct"))
        self.pump(app)
        return app

    def texts(self, app):
        return [r.text for r in app.screen.rows(app) if r.text]

    def test_r36s_line_with_no_adapter(self):
        for lang, part in (("en", "only way to link two R36S"), ("es", "única forma de enlazar dos R36S")):
            app = self.open_wifi(dict(NO_WIFI, board={"r36s": True}), lang)
            t = self.texts(app)
            self.assertIn(app.tr("msg.no_wifi_adapter"), t)
            line = app.tr("msg.r36s_wifi")
            self.assertIn(line, t)
            self.assertIn(part, line)
            self.assertIn("OTG", line)
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "r36s wifi %s %dx%d" % (lang, w, h))

    def test_no_r36s_line_elsewhere(self):
        app = self.open_wifi(dict(NO_WIFI, board={"r36s": False}))
        self.assertNotIn(app.tr("msg.r36s_wifi"), self.texts(app))
        app = self.open_wifi(dict(NO_WIFI, wifi_adapter=True, board={"r36s": True}))
        self.assertNotIn(app.tr("msg.r36s_wifi"), self.texts(app), "an adapter is present: no line")


if __name__ == "__main__":
    unittest.main()
