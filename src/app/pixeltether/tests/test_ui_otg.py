"""Cable screen: one option, "USB cable" (automatic: the ID pin / the peer decides who gives power), the port
rule and the OTG adapter note, the detected role as plain information, the stock muOS peer, the Wi-Fi
adapter occupying the OTG port. Manual roles only under Advanced (test_ui_usbroles)."""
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

RULE = {"en": "If one end goes into a console's DC (charging) port, the other end must go into the other console's OTG port.",
        "es": "Si un extremo va al puerto DC (carga) de una consola, el otro debe ir al puerto OTG de la otra consola."}
NOTE = {"en": "You can also use an OTG adapter with a USB-A to USB-C cable: the OTG adapter (USB-A side) goes in the "
              "OTG port; the USB-C end of the cable goes in the other console's DC (charging) port.",
        "es": "También puedes usar un adaptador OTG con un cable USB-A a USB-C: el adaptador OTG (lado USB-A) va en el "
              "puerto OTG; el extremo USB-C del cable va en el puerto DC (carga) de la otra consola."}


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

    def go(self, lang="en"):
        app = self.open_usb(lang)
        self.assertEqual(app.screen.sel_id, "cable-usb")
        self.press(app, A)
        self.assertEqual(app.dialog.text, app.tr("tr.usb_otg_warning_dialog"))
        self.press(app, A)                                     # Continue
        return app

    def test_otg_warning_dialog_every_time_a_continues_b_goes_back(self):
        for lang, start in (("en", "WARNING: never connect OTG to OTG"), ("es", "ADVERTENCIA: nunca conectes OTG con OTG")):
            self.scenario(caps())
            app = self.open_usb(lang)
            for attempt in range(2):                           # every selection, not only the first
                n = len(self.starts())
                self.press(app, A)
                d = app.dialog
                self.assertIsNotNone(d, attempt)
                self.assertTrue(d.text.startswith(start), d.text)
                self.assertIn("DC", d.text)
                self.assertEqual(d.tone, "warn")
                self.assertEqual(d.hints, [("A", "hint.continue"), ("B", "hint.back")])
                self.press(app, B)                             # Back: nothing started
                self.assertIsNone(app.dialog)
                self.assertEqual(len(self.starts()), n)
                self.assertEqual(app.screen.mode, "menu")
            self.press(app, A, A)                              # Continue: starts at once
            self.assertEqual(self.starts()[-1], "usb start --role otg")
            self.press(app, B)
            app.screen.mode, app.screen.sel_id = "menu", "cable-usb"
            app = self.open_usb(lang)
            self.press(app, A)
            self.assertIsNotNone(app.dialog, "asked again on the next selection")
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "otg warning %s %dx%d" % (lang, w, h))

    def test_warning_line_in_the_help_and_while_waiting(self):
        for lang in ("en", "es"):
            self.scenario(caps())
            app = self.open_usb(lang)
            warn = app.tr("tr.usb_otg_warning")
            rows = [r for r in app.screen.rows(app) if r.kind == "text" and r.text == warn]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].tone, "bad", "highlighted")
            self.press(app, A, A)
            self.set_status(state="waiting_usb", transport="usb")
            app.refresh_status()
            self.assertIn(warn, self.texts(app))

    def test_otg_to_otg_refusal_message(self):
        for lang, msg in (("en", "Power is coming in from the other console: this looks like OTG to OTG. Unplug and connect OTG to DC."),
                          ("es", "Llega energía desde la otra consola: parece una conexión OTG con OTG. Desconecta y conecta OTG a DC.")):
            self.scenario(dict(caps(), **{"usb start": {"exit": 1, "reply": {"error": "msg.usb_otg_to_otg",
                                                                             "detail": "power in: power_supply/usb"}}}))
            app = self.go(lang)
            self.assertTrue(app.dialog.text.startswith(msg), app.dialog.text)

    def test_one_option_rule_and_note_no_experimental(self):
        for lang, label, adv in (("en", "USB cable", "Advanced (diagnostics)"),
                                 ("es", "Cable USB", "Avanzado (diagnóstico)")):
            self.scenario(caps())
            n = len(self.starts())
            app = self.open_usb(lang)
            it = self.items(app)
            self.assertEqual(list(it), ["cable-usb", "usb-advanced"])
            self.assertEqual((it["cable-usb"].text, it["usb-advanced"].text), (label, adv))
            self.assertIn(RULE[lang], self.texts(app))
            self.assertIn(NOTE[lang], self.texts(app))
            self.assertFalse(any("xperimental" in t for t in self.texts(app)))
            self.assertEqual(len(self.starts()), n, "nothing starts before USB cable is chosen")

    def test_usb_cable_starts_automatic_mode_without_any_question(self):
        self.scenario(caps())
        app = self.go()
        self.assertIsNone(app.dialog)
        self.assertEqual(self.starts(), ["usb start --role otg"])
        self.assertEqual(app.screen.mode, "progress")

    def test_waiting_then_detected_role_as_plain_information(self):
        for lang, wait, give, recv in (("en", "Waiting for the other console...", "Giving power", "Receiving power"),
                                       ("es", "Esperando a la otra consola...", "Dando energía", "Recibiendo energía")):
            self.scenario(caps())
            app = self.go(lang)
            self.set_status(state="waiting_usb", transport="usb")
            app.refresh_status()
            texts = self.texts(app)
            self.assertIn(wait, texts)
            self.assertIn(RULE[lang], texts, "the port rule under the waiting line")
            self.assertIn(NOTE[lang], texts)
            self.assertNotIn(give, texts)
            self.assertEqual(app.screen.scene(app)["label"], wait)
            for det, line, power in (("host", give, "left"), ("device", recv, None)):
                self.set_status(state="waiting_usb", transport="usb", usb_detected=det)
                app.refresh_status()
                self.assertIn(line, self.texts(app))
                sc = app.screen.scene(app)
                self.assertEqual(sc.get("power"), power)
                self.assertNotIn("adapter", sc, "the adapter is not required: not drawn")
            self.assertEqual([i for i in self.items(app)], ["cancel"], "no role questions")

    def test_negotiating_and_no_contact_tip(self):
        for lang, neg, tip in (("en", "Cable connected, negotiating...", "No USB contact detected. Check the ports"),
                               ("es", "Cable conectado, negociando...", "No se detecta contacto USB. Revisa los puertos")):
            self.scenario(caps())
            app = self.go(lang)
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

    def test_stock_muos_peer_is_shown_without_pairing(self):
        for lang, line in (("en", "Linked with muOS (Device Link)"), ("es", "Enlazada con muOS (Device Link)")):
            self.scenario(caps())
            app = self.go(lang)
            self.set_status(state="connected", transport="usb", usb_via="mulink", peer_kind="muos", peer_name="muOS",
                            paired=True)
            app.refresh_status()
            texts = self.texts(app)
            self.assertIn(line, texts)
            self.assertIn(app.tr("cores.muos_peer_note"), texts)
            self.assertNotIn("open-pair", self.items(app))

    def test_wifi_dongle_in_the_otg_port_note(self):
        for lang, note in (("en", "The OTG port is in use by a Wi-Fi adapter; unplug it to use the cable."),
                           ("es", "El puerto OTG está ocupado por un adaptador Wi-Fi; desconéctalo para usar el cable.")):
            c = caps()
            c["caps"]["reply"] = dict(c["caps"]["reply"], otg_wifi_dongle=["1-1"])
            self.scenario(c)
            app = self.open_usb(lang)
            self.assertIn(note, self.texts(app))
            self.press(app, A, A)                              # USB cable, OTG warning: continue
            self.assertEqual(app.dialog.text, note)
            self.assertEqual(self.starts()[-1], "usb start --role otg", "it still waits (unplug the adapter, plug the cable)")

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
                for step in ("choice", "advanced"):
                    self.scenario(variant)
                    app = self.open_usb(lang)
                    app.screen.usb_step = step
                    for mode, det, peer in (("menu", None, None), ("otg", "host", None), ("otg", "device", None),
                                            ("otg", None, "muos"), ("receive", None, None)):
                        if mode != "menu":
                            st = "connected" if peer else "waiting_usb"
                            self.set_status(state=st, transport="usb", usb_detected=det, peer_kind=peer,
                                            usb_attach="configured" if det == "host" else "none")
                            app.refresh_status()
                            app.screen.mode, app.screen.usb_role = "progress", mode
                        for w, h in RESOLUTIONS:
                            L = layout_for(app.i18n, w, h)
                            c = RecordCanvas(w, h)
                            app.screen.scroll = 0
                            view.draw(app, c, L)
                            check_canvas(self, c, L, "cable %s %s %s %s %dx%d" % (lang, step, mode, det, w, h))


if __name__ == "__main__":
    unittest.main()
