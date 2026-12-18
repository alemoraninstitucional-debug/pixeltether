"""USB Direct on muOS: Device Link replaces the cable / role / OTG steps."""
import unittest

from test_ui_common import UITestCase

from test_ui_layout import RESOLUTIONS, check_canvas
from ui import input as inp
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import StatusScreen, TransportScreen

A, B = inp.ACCEPT, inp.BACK


def caps(enabled=True, available=True):
    return {"caps": {"reply": {"root": True, "sudo": False, "usb_gadget": False, "usb_host_net": False,
                               "notes": [], "usb_roles": {"receive": False, "transmit": False, "how": "muos-link"},
                               "usb_muos_link": {"available": available, "enabled": enabled,
                                                 "cable": "disconnected", "iface": "usb0"}}}}


class MuosLink(UITestCase):
    def open_usb(self, lang="en"):
        app = self.make_app(lang=lang)
        app.push(TransportScreen("usb"))
        self.pump(app)
        return app

    def items(self, app):
        return {r.id: r for r in app.screen.rows(app) if r.kind == "item"}

    def texts(self, app):
        return [r.text for r in app.screen.rows(app) if r.kind == "text"]

    def test_steps_skipped_and_text_shown(self):
        for lang, info, label in (
                ("en", "muOS links the two consoles itself with its Device Link. On both consoles: Configuration > Connectivity > Device Link > USB Cable = Enabled. Connect a USB-C data cable; muOS decides which console gives power.",
                 "Connect with muOS Device Link"),
                ("es", "muOS une las dos consolas con su propio Device Link. En las dos consolas: Configuración > Conectividad > Device Link > USB Cable = Activado. Conecta un cable USB-C de datos; muOS decide qué consola da la energía.",
                 "Conectar con Device Link de muOS")):
            self.scenario(caps())
            app = self.open_usb(lang)
            it = self.items(app)
            self.assertEqual(list(it), ["usb-muos"])
            self.assertEqual(it["usb-muos"].text, label)
            self.assertTrue(it["usb-muos"].selectable)             # even though gadget/host caps are False
            self.assertIn(info, self.texts(app))
            self.assertNotIn("msg.usb_unsupported", app.screen.problems())

    def test_argv_and_plain_scene(self):
        self.scenario(caps())
        app = self.open_usb()
        self.press(app, A)
        self.assertIsNone(app.dialog)
        self.assertEqual([c for c in self.calls() if c.startswith("usb")], ["usb start --role muos-link"])
        self.set_status(state="waiting_usb", transport="usb", role="host", usb_via="muos-link")
        app.refresh_status()
        sc = app.screen.scene(app)
        self.assertNotIn("power", sc)
        self.assertNotIn("adapter", sc)

    def test_disabled_when_device_link_off(self):
        for lang, warn in (("en", "Device Link is off on this console: enable USB Cable in muOS first."),
                           ("es", "Device Link está apagado en esta consola: activa USB Cable en muOS primero.")):
            self.scenario(caps(enabled=False))
            app = self.open_usb(lang)
            self.assertFalse(self.items(app)["usb-muos"].selectable)
            self.assertIn(warn, self.texts(app))
            self.press(app, A)
            self.assertEqual([c for c in self.calls() if c.startswith("usb")], [])

    def test_other_firmware_keeps_the_normal_steps(self):
        self.scenario(caps(available=False))
        app = self.open_usb()
        self.assertEqual(list(self.items(app)), ["cable-usb", "usb-advanced"])

    def test_back_leaves_the_screen(self):
        self.scenario(caps())
        app = self.open_usb()
        self.press(app, B)
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")

    def test_status_label(self):
        for lang, label, val in (("en", "USB link", "muOS Device Link"), ("es", "Enlace USB", "Device Link de muOS")):
            self.set_status(state="connected", transport="usb", role="host", usb_via="muos-link")
            app = self.make_app(lang=lang)
            app.push(StatusScreen())
            kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
            self.assertEqual(kv[label], val)
            self.assertNotIn(app.tr("status.role"), kv)
            self.assertNotIn(app.tr("status.usb_role"), kv)

    def test_error_keys_translated(self):
        expect = {
            "msg.muos_link_disabled": ("Device Link is off. In muOS:", "Device Link está apagado. En muOS:"),
            "msg.muos_link_failed": ("muOS Device Link failed.", "Falló el Device Link de muOS."),
            "msg.muos_link_unsupported": ("This console does not support muOS Device Link over USB. Use Wi-Fi Direct.",
                                          "Esta consola no admite el Device Link de muOS por USB. Usa Wi-Fi Direct."),
            "msg.muos_link_active": ("muOS Device Link is using the USB port.", "El Device Link de muOS está usando el puerto USB."),
        }
        for key, (en, es) in expect.items():
            for lang, want in (("en", en), ("es", es)):
                self.scenario(dict(caps(), **{"usb start --role muos-link": {
                    "reply": {"error": key, "detail": "cable=failed"}, "exit": 2}}))
                app = self.open_usb(lang)
                self.press(app, A)
                self.assertTrue(app.dialog.text.startswith(want), app.dialog.text)

    def test_layout_every_resolution_both_languages(self):
        for lang in ("en", "es"):
            for enabled in (True, False):
                self.scenario(caps(enabled=enabled))
                app = self.open_usb(lang)
                for w, h in RESOLUTIONS:
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    app.screen.scroll = 0
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "muos %s %s %dx%d" % (lang, enabled, w, h))


if __name__ == "__main__":
    unittest.main()
