"""USB Direct: cable question (step 1) and the OTG adapter flow (step 2b)."""
import json
import os
import unittest

from test_ui_common import UITestCase

from test_ui_layout import RESOLUTIONS, check_canvas
from test_ui_usbroles import caps
from ui import input as inp
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import StatusScreen, TransportScreen

A, B, DOWN = inp.ACCEPT, inp.BACK, inp.DOWN


class Otg(UITestCase):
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

    def test_step_one_question_and_items(self):
        for lang, q, otg, cc, rec in (
                ("en", "What will you connect with?", "OTG adapter + USB-A to C data cable (recommended)",
                 "USB-C to USB-C cable (experimental)",
                 "Recommended: OTG adapter on one console plus a USB-A to C data cable to the other. "
                 "Each console detects its role by itself."),
                ("es", "¿Con qué vas a conectar?", "Adaptador OTG + cable de datos USB-A a C (recomendado)",
                 "Cable USB-C a USB-C (experimental)",
                 "Recomendado: adaptador OTG en una consola y un cable de datos USB-A a C hasta la otra. "
                 "Cada consola detecta su papel sola.")):
            self.scenario(caps())
            app = self.open_usb(lang)
            it = self.items(app)
            self.assertEqual(list(it), ["cable-otg", "cable-cc"], "OTG first: the main option")
            self.assertEqual((it["cable-otg"].text, it["cable-cc"].text), (otg, cc))
            self.assertEqual(self.texts(app)[0], q)
            self.assertIn(rec, self.texts(app))
            self.assertTrue(any(t.startswith(app.tr("tr.usb_cable")[:20]) for t in self.texts(app)))
            self.assertEqual(self.starts(), [])

    def test_cc_flow_unchanged_and_b_returns_to_step_one(self):
        self.scenario(caps())
        app = self.open_usb()
        app.screen.sel_id = "cable-cc"
        app.settings.set_cc_experimental_ok()   # (the one-time experimental notice: test_ui_otg)
        self.press(app, A)                                    # USB-C to USB-C
        self.assertEqual(list(self.items(app)), ["usb-give"])
        self.press(app, B)
        self.assertEqual(self.calls()[-1], "disconnect")       # waiting session stopped
        self.assertEqual(list(self.items(app)), ["cable-otg", "cable-cc"])
        self.assertEqual(app.screen.__class__.__name__, "TransportScreen")
        self.press(app, B)                                    # step one: leaves the screen
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")

    def test_choice_is_saved_and_preselected_next_time(self):
        self.scenario(caps())
        app = self.open_usb()
        self.assertEqual(app.screen.sel_id, "cable-otg")       # default: the recommended cable
        self.press(app, DOWN, A)                               # USB-C to USB-C
        self.press(app, A)                                     # experimental notice: Yes
        with open(os.path.join(self.conf, "settings.json")) as f:
            self.assertEqual(json.load(f)["usb_cable"], "cc")
        self.press(app, B)
        app2 = self.open_usb()
        self.assertEqual(app2.screen.sel_id, "cable-cc")
        self.assertEqual(app2.screen.usb_step, "choice")

    def test_bad_saved_value_falls_back_to_otg(self):
        os.makedirs(self.conf)
        with open(os.path.join(self.conf, "settings.json"), "w") as f:
            json.dump({"language": "en", "usb_cable": "zzz"}, f)
        self.assertEqual(self.open_usb().screen.sel_id, "cable-otg")

    def go_otg(self, lang="en"):
        app = self.open_usb(lang)
        app.screen.sel_id = "cable-otg"
        self.press(app, A)
        return app

    def test_otg_starts_with_the_detected_role_no_question(self):
        self.scenario(caps())
        app = self.go_otg()
        self.assertIsNone(app.dialog)
        self.assertEqual(self.starts(), ["usb start --role otg"])
        self.assertEqual(app.screen.mode, "progress")
        for lang, det, line, adapter, power in (
                ("en", "host", "This console is powering the cable (the OTG adapter is here).", "left", "left"),
                ("en", "device", "This console is receiving (the other console powers the cable).", "right", None),
                ("es", "host", "Esta consola alimenta el cable (el adaptador OTG está aquí).", "left", "left"),
                ("es", "device", "Esta consola recibe (la otra consola alimenta el cable).", "right", None)):
            self.scenario(caps())
            app = self.go_otg(lang)
            self.set_status(state="waiting_usb", transport="usb", usb_detected=det)
            app.refresh_status()
            self.assertIn(line, self.texts(app))
            sc = app.screen.scene(app)
            self.assertEqual(sc.get("adapter"), adapter)
            self.assertEqual(sc.get("power"), power)

    def test_negotiating_and_no_contact_tip(self):
        for lang, neg, tip in (("en", "Cable connected, negotiating...", "No USB contact detected. Check"),
                               ("es", "Cable conectado, negociando...", "No se detecta contacto USB. Comprueba")):
            self.scenario(caps())
            app = self.go_otg(lang)
            self.set_status(state="waiting_usb", transport="usb", usb_detected="device", usb_attach="none")
            app.refresh_status()
            self.assertFalse(any(t.startswith(tip) for t in self.texts(app)), "not before 15 s")
            app.screen.started = app.now() - 16
            self.assertTrue(any(t.startswith(tip) for t in self.texts(app)), self.texts(app))
            self.set_status(state="waiting_usb", transport="usb", usb_detected="device", usb_attach="configured")
            app.refresh_status()
            self.assertIn(neg, self.texts(app))
            self.assertEqual(app.screen.scene(app).get("label"), neg, "the caption says it too")
            self.assertFalse(any(t.startswith(tip) for t in self.texts(app)), "contact: no tip")

    def test_cc_no_contact_tip_after_15_s(self):
        for lang, tip in (("en", "No USB contact detected. Try a USB OTG adapter on the console giving power plus "
                                 "a normal USB-A to C data cable, or swap roles."),
                          ("es", "No se detecta contacto USB. Prueba un adaptador OTG USB en la consola que da "
                                 "corriente y un cable de datos USB-A a C normal, o intercambia los papeles.")):
            self.scenario(caps())
            app = self.open_usb(lang)
            app.screen.sel_id = "cable-cc"
            app.settings.set_cc_experimental_ok()
            self.press(app, A)
            self.pump(app)
            self.set_status(state="waiting_usb", transport="usb", usb_attach="none")
            app.refresh_status()
            self.assertNotIn(tip, self.texts(app))
            app.screen.started = app.now() - 16
            self.assertIn(tip, self.texts(app))

    def test_cc_experimental_label_and_one_time_dialog(self):
        for lang, label, notice in (
                ("en", "USB-C to USB-C cable (experimental)",
                 "Experimental: still in development and may not work on all consoles. It switches the USB port "
                 "role; if something fails, disconnect to restore it. The OTG adapter is recommended."),
                ("es", "Cable USB-C a USB-C (experimental)",
                 "Experimental: todavía en desarrollo y puede no funcionar en todas las consolas. Cambia el modo "
                 "del puerto USB; si algo falla, desconecta para restaurarlo. Se recomienda el adaptador OTG.")):
            import shutil
            shutil.rmtree(self.conf, ignore_errors=True)
            self.scenario(caps())
            n0 = len(self.starts())
            app = self.open_usb(lang)
            self.assertEqual(self.items(app)["cable-cc"].text, label)
            app.screen.sel_id = "cable-cc"
            self.press(app, A)
            self.assertIsNotNone(app.dialog)
            self.assertEqual(app.dialog.text, notice)
            self.assertEqual(len(self.starts()), n0, "nothing starts before the confirmation")
            self.press(app, B)                                 # No: stays on the choice, nothing started
            self.assertIsNone(app.dialog)
            self.assertEqual(app.screen.usb_step, "choice")
            self.assertEqual(len(self.starts()), n0)
            self.press(app, A)                                 # asked again (not confirmed yet)
            self.assertEqual(app.dialog.text, notice)
            self.press(app, A)                                 # Yes: the cable screen starts waiting
            self.assertIsNone(app.dialog)
            self.assertEqual(self.starts()[-1], "usb start --role receive")
            self.assertEqual(app.screen.usb_step, "cc")
            self.press(app, B)
            app2 = self.open_usb(lang)                         # one-time: not shown again
            app2.screen.sel_id = "cable-cc"
            self.press(app2, A)
            self.assertIsNone(app2.dialog)
            self.assertEqual(app2.screen.usb_step, "cc")
            self.press(app2, B)

    def test_cc_argv_receive_and_transmit(self):
        self.scenario(caps())
        app = self.open_usb()
        app.screen.sel_id = "cable-cc"
        app.settings.set_cc_experimental_ok()   # (the one-time experimental notice: test_ui_otg)
        self.press(app, A)                                    # entering the cable screen waits as RECEIVES
        self.assertEqual(self.starts(), ["usb start --role receive"])
        self.pump(app)
        self.press(app, A)                                    # Give power: indicator says "no power": no dialog
        self.assertIsNone(app.dialog)
        self.assertEqual(self.starts()[-1], "usb start --role transmit")
        self.scenario(dict(caps(), **{"usb power": {"reply": {"vbus_out": None, "power_in": None}}}))
        app = self.open_usb()
        app.screen.sel_id = "cable-cc"
        app.settings.set_cc_experimental_ok()   # (the one-time experimental notice: test_ui_otg)
        self.press(app, A)
        self.pump(app)
        self.press(app, A)                                    # state unreadable: asks first
        self.assertIsNotNone(app.dialog)
        self.press(app, A)
        self.assertEqual(self.starts()[-1], "usb start --role transmit")

    def test_status_label_for_host(self):
        for lang, host, rx in (("en", "Transmits (OTG adapter)", "Receives"), ("es", "Transmite (adaptador OTG)", "Recibe")):
            self.set_status(state="connected", transport="usb", role="host")
            app = self.make_app(lang=lang)
            app.push(StatusScreen())
            kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
            self.assertEqual(kv[app.tr("status.usb_role")], host)
            self.set_status(state="connected", transport="usb", role="receive")
            app.refresh_status()
            kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
            self.assertEqual(kv[app.tr("status.usb_role")], rx)

    def test_layout_every_resolution_both_languages(self):
        for lang in ("en", "es"):
            for variant in (caps(), caps(transmit=False, receive=False), {}):
                for step in ("choice", "cc", "otg"):
                    self.scenario(variant)
                    app = self.open_usb(lang)
                    app.screen.usb_step = step
                    for mode in ("menu", "host", "receive", "otg"):
                        if mode != "menu":
                            self.set_status(state="waiting_usb", transport="usb", role=mode,
                                            usb_detected="host", usb_attach="configured")
                            app.refresh_status()
                            app.screen.mode, app.screen.usb_role = "progress", mode
                            app.screen.usb_cable = "otg"
                        for w, h in RESOLUTIONS:
                            L = layout_for(app.i18n, w, h)
                            c = RecordCanvas(w, h)
                            app.screen.scroll = 0
                            view.draw(app, c, L)
                            check_canvas(self, c, L, "otg %s %s %s %dx%d" % (lang, step, mode, w, h))


if __name__ == "__main__":
    unittest.main()
