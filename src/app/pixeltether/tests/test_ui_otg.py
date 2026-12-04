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
        for lang, q, cc, otg in (("en", "What will you connect with?", "USB-C to USB-C cable", "OTG adapter + USB cable"),
                                 ("es", "¿Con qué vas a conectar?", "Cable USB-C a USB-C", "Adaptador OTG + cable USB")):
            self.scenario(caps())
            app = self.open_usb(lang)
            it = self.items(app)
            self.assertEqual(list(it), ["cable-cc", "cable-otg"])
            self.assertEqual((it["cable-cc"].text, it["cable-otg"].text), (cc, otg))
            self.assertEqual(self.texts(app)[0], q)
            self.assertTrue(any(t.startswith(app.tr("tr.usb_cable")[:20]) for t in self.texts(app)))
            self.assertEqual(self.starts(), [])

    def test_cc_flow_unchanged_and_b_returns_to_step_one(self):
        self.scenario(caps())
        app = self.open_usb()
        self.press(app, A)                                    # USB-C to USB-C
        self.assertEqual(list(self.items(app)), ["usb-give"])
        self.press(app, B)
        self.assertEqual(self.calls()[-1], "disconnect")       # waiting session stopped
        self.assertEqual(list(self.items(app)), ["cable-cc", "cable-otg"])
        self.assertEqual(app.screen.__class__.__name__, "TransportScreen")
        self.press(app, B)                                    # step one: leaves the screen
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")

    def test_choice_is_saved_and_preselected_next_time(self):
        self.scenario(caps())
        app = self.open_usb()
        self.assertEqual(app.screen.sel_id, "cable-cc")        # default
        self.press(app, DOWN, A)                               # OTG adapter
        with open(os.path.join(self.conf, "settings.json")) as f:
            self.assertEqual(json.load(f)["usb_cable"], "otg")
        app2 = self.open_usb()
        self.assertEqual(app2.screen.sel_id, "cable-otg")
        self.assertEqual(app2.screen.usb_step, "choice")
        self.press(app2, B)
        app3 = self.open_usb()
        self.assertEqual(app3.settings.usb_cable, "otg")

    def test_bad_saved_value_falls_back_to_cc(self):
        os.makedirs(self.conf)
        with open(os.path.join(self.conf, "settings.json"), "w") as f:
            json.dump({"language": "en", "usb_cable": "zzz"}, f)
        self.assertEqual(self.open_usb().screen.sel_id, "cable-cc")

    def go_otg(self, lang="en"):
        app = self.open_usb(lang)
        app.screen.sel_id = "cable-otg"
        self.press(app, A)
        return app

    def test_otg_step_items_and_argv(self):
        self.scenario(caps())
        app = self.go_otg()
        self.assertEqual(list(self.items(app)), ["usb-otg-here", "usb-otg-other"])
        self.assertIn("The console with the OTG adapter plugged in gives power and transmits on its own. "
                      "The other console receives the cable in its OTG port. Never use a USB-A to USB-A cable.",
                      self.texts(app))
        self.press(app, A)                                     # adapter on THIS console: no confirm
        self.assertIsNone(app.dialog)
        self.assertEqual(self.starts(), ["usb start --role host"])
        self.assertEqual(app.screen.scene(app)["adapter"], "left")
        self.assertEqual(app.screen.scene(app)["power"], "left")

    def test_otg_other_console_sends_receive(self):
        self.scenario(caps())
        app = self.go_otg()
        self.press(app, DOWN, A)
        self.assertEqual(self.starts(), ["usb start --role receive"])
        self.assertEqual(app.screen.scene(app)["adapter"], "right")
        self.assertNotIn("power", app.screen.scene(app))

    def test_cc_argv_receive_and_transmit(self):
        self.scenario(caps())
        app = self.open_usb()
        self.press(app, A)                                    # entering the cable screen waits as RECEIVES
        self.assertEqual(self.starts(), ["usb start --role receive"])
        self.pump(app)
        self.press(app, A)                                    # Give power: indicator says "no power": no dialog
        self.assertIsNone(app.dialog)
        self.assertEqual(self.starts()[-1], "usb start --role transmit")
        self.scenario(dict(caps(), **{"usb power": {"reply": {"vbus_out": None, "power_in": None}}}))
        app = self.open_usb()
        self.press(app, A)
        self.pump(app)
        self.press(app, A)                                    # state unreadable: asks first
        self.assertIsNotNone(app.dialog)
        self.press(app, A)
        self.assertEqual(self.starts()[-1], "usb start --role transmit")

    def test_disabled_states_from_caps(self):
        for lang, no_host, no_rx in (
                ("en", "This console cannot use a USB network adapter link (missing drivers).",
                 "This console cannot receive over USB: put the adapter on this console instead."),
                ("es", "Esta consola no puede usar el enlace con adaptador (faltan controladores).",
                 "Esta consola no puede recibir por USB: pon el adaptador en esta consola.")):
            c = caps(receive=False)
            c["caps"]["reply"]["usb_host_net"] = False
            self.scenario(c)
            app = self.go_otg(lang)
            it = self.items(app)
            self.assertFalse(it["usb-otg-here"].selectable)
            self.assertFalse(it["usb-otg-other"].selectable)
            self.assertIn(no_host, self.texts(app))
            self.assertIn(no_rx, self.texts(app))
            c = caps(receive=False)
            c["caps"]["reply"]["usb_host_net"] = True
            self.scenario(c)
            app = self.go_otg(lang)
            it = self.items(app)
            self.assertTrue(it["usb-otg-here"].selectable)
            self.assertFalse(it["usb-otg-other"].selectable)
            self.assertNotIn(no_host, self.texts(app))

    def test_old_backend_fields_missing_keeps_items_enabled(self):
        c = {"caps": {"reply": {"root": True, "sudo": False, "usb_gadget": True, "notes": []}}}
        self.scenario(c)
        app = self.go_otg()
        it = self.items(app)
        self.assertTrue(it["usb-otg-here"].selectable and it["usb-otg-other"].selectable)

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
                    for mode in ("menu", "host", "receive"):
                        if mode != "menu":
                            self.set_status(state="waiting_usb", transport="usb", role=mode)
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
