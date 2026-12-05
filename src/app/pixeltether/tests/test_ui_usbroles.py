"""USB Direct, USB-C cable: wait as RECEIVES on entering, one "Give power" item, power indicator."""
import unittest

from test_ui_common import UITestCase

from test_ui_layout import RESOLUTIONS, check_canvas
from ui import input as inp
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import TransportScreen

A, B, DOWN = inp.ACCEPT, inp.BACK, inp.DOWN
CAPS = {"root": True, "sudo": False, "wifi_p2p": True, "softap": True, "usb_gadget": True,
        "usb_host_net": True, "lan": True, "notes": []}


def caps(**roles):
    c = dict(CAPS)
    if roles:
        c["usb_roles"] = dict({"receive": True, "transmit": True, "how": "usb_role"}, **roles)
    return {"caps": {"reply": c}}


def power(vbus, power_in=False):
    return {"usb power": {"reply": {"vbus_out": vbus, "power_in": power_in, "role": "device"}}}


def sc(*parts):
    d = {}
    for p in parts:
        d.update(p)
    return d


class UsbRoles(UITestCase):
    def open_usb(self, lang="en"):
        app = self.make_app(lang=lang)
        app.push(TransportScreen("usb"))
        self.pump(app)
        app.screen.sel_id = "cable-cc"     # (the OTG cable is the default / first option)
        app.settings.set_cc_experimental_ok()   # (the one-time experimental notice: test_ui_otg)
        self.press(app, A)                 # step 1: "USB-C to USB-C cable": starts waiting at once
        self.pump(app)                     # first `usb power` poll
        return app

    def rows(self, app):
        return {r.id: r for r in app.screen.rows(app) if r.kind == "item"}

    def starts(self):
        return [c for c in self.calls() if c.startswith("usb start")]

    def test_entering_waits_as_receives_and_shows_one_item(self):
        for lang, steps, give in (
                ("en", ("1. Open Cable on BOTH consoles.", "2. Plug the cable into the OTG ports.",
                        "3. On ONE console only, press Give power."), "Give power (this console)"),
                ("es", ("1. Abre Cable en AMBAS consolas.", "2. Conecta el cable en los puertos OTG.",
                        "3. Solo en UNA consola, pulsa Dar energía."), "Dar energía (esta consola)")):
            self.scenario(sc(caps(), power(False)))
            app = self.open_usb(lang)
            self.assertEqual(self.starts()[-1], "usb start --role receive")
            self.assertIsNone(app.dialog)
            self.assertTrue(app.screen.cc_active)
            rows = self.rows(app)
            self.assertEqual(list(rows), ["usb-give"])
            self.assertEqual(rows["usb-give"].text, give)
            self.assertTrue(rows["usb-give"].selectable)
            texts = [r.text for r in app.screen.rows(app) if r.kind == "text"]
            for line in steps:
                self.assertIn(line, texts)
            self.assertEqual(app.screen.scene(app)["state"], "waiting")

    def test_indicator_states(self):
        for vbus, key, tone in ((True, "usb.power_on", "warn"), (False, "usb.power_off", "ok"),
                                (None, "usb.power_unknown", None)):
            self.scenario(sc(caps(), power(vbus)))
            app = self.open_usb()
            b = app.screen.scene(app)["badge"]
            self.assertEqual(b["text"], app.tr(key))
            self.assertEqual(b["tone"], tone)
            self.assertNotIn(app.tr(key), [r.text for r in app.screen.rows(app)])    # pinned in the scene, not a row
        es = self.make_app(lang="es")
        self.assertEqual([es.tr(k) for k in ("usb.power_on", "usb.power_off", "usb.power_unknown")],
                         ["Puerto OTG: dando energía", "Puerto OTG: sin energía", "Puerto OTG: desconocido"])
        self.assertEqual([app.tr(k) for k in ("usb.power_on", "usb.power_off", "usb.power_unknown")],
                         ["OTG port: giving power", "OTG port: no power", "OTG port: unknown"])

    def test_old_backend_without_usb_power_hides_indicator(self):
        self.scenario(sc(caps(), {"usb power": {"reply": {"error": "msg.unknown_error"}, "exit": 2}}))
        app = self.open_usb()
        app.screen._power_next = 0.0
        self.pump(app)
        self.pump(app)
        self.assertIsNone(app.screen.power_state())
        self.assertNotIn("badge", app.screen.scene(app))
        self.assertEqual(list(self.rows(app)), ["usb-give"])

    def test_power_off_item_only_when_port_gives_power_and_no_session(self):
        self.scenario(sc(caps(), power(True)))
        app = self.make_app()
        app.push(TransportScreen("usb"))
        self.pump(app)
        app.screen.usb_step = "cc"                 # (no session started from here)
        self.pump(app)
        self.pump(app)
        self.assertEqual(app.screen.power_state(), "on")
        self.assertIn("usb-power-off", self.rows(app))
        self.set_status(state="waiting_usb", transport="usb")
        app.refresh_status()
        self.assertNotIn("usb-power-off", self.rows(app))
        self.set_status(state="idle")
        app.refresh_status()
        self.scenario(sc(caps(), power(True), {"usb power-off": {"reply": {"vbus_out": False, "power_in": False}}}))
        app.screen.sel_id = "usb-power-off"
        self.press(app, A)
        self.assertIn("usb power-off", self.calls(keep_info=True))
        self.assertEqual(app.screen.power_state(), "off")

    def test_indicator_is_drawn_at_every_resolution_language_and_state(self):
        for lang in ("en", "es"):
            for vbus, key in ((True, "usb.power_on"), (False, "usb.power_off"), (None, "usb.power_unknown")):
                self.scenario(sc(caps(), power(vbus)))
                app = self.open_usb(lang)
                want = app.tr(key)
                for sel in (None, "usb-give"):                 # also with the selection on the last item
                    app.screen.sel_id = sel
                    for w, h in RESOLUTIONS:
                        L = layout_for(app.i18n, w, h)
                        c = RecordCanvas(w, h)
                        view.draw(app, c, L)
                        strings = [o[3] for o in c.texts()]
                        self.assertIn(want, strings, "%s %s %dx%d" % (lang, key, w, h))
                        check_canvas(self, c, L, "badge %s %s %dx%d" % (lang, key, w, h))

    def test_give_power_without_dialog_when_readable(self):
        self.scenario(sc(caps(), power(False, False)))
        app = self.open_usb()
        self.press(app, A)
        self.assertIsNone(app.dialog)
        self.assertEqual(self.starts()[-1], "usb start --role transmit")
        self.assertEqual(app.screen.mode, "progress")
        self.assertEqual(app.screen.scene(app)["power"], "left")

    def test_give_power_asks_when_unreadable_and_recommends_receive_or_adapter(self):
        for lang, line in (("en", "The power state cannot be read on this console: choose RECEIVES or use an OTG adapter."),
                           ("es", "No se puede leer el estado de energía en esta consola: elige RECIBE o usa un adaptador OTG.")):
            for pw, unreadable in ((power(None), True), (power(False, None), False)):
                self.scenario(sc(caps(), pw))
                app = self.open_usb(lang)
                before = self.starts()
                self.press(app, A)
                self.assertIsNotNone(app.dialog)
                self.assertEqual(self.starts(), before)
                if unreadable:
                    self.assertIn(line, app.dialog.text)
                self.press(app, B)                              # No: nothing sent
                self.assertEqual(self.starts(), before)
                self.press(app, A, A)
                self.assertEqual(self.starts()[-1], "usb start --role transmit")

    def test_refusal_because_power_is_incoming(self):
        for lang, msg in (("en", "The other console is already giving power: no need to press it here."),
                          ("es", "La otra consola ya está dando energía: no hace falta pulsarlo aquí.")):
            self.scenario(sc(caps(), power(False, False), {"usb start --role transmit": {
                "reply": {"error": "msg.usb_power_incoming"}, "exit": 2}}))
            app = self.open_usb(lang)
            self.press(app, A)
            self.assertEqual(app.dialog.text, msg)
            self.assertEqual(app.screen.mode, "menu")
            self.assertTrue(app.screen.cc_active)

    def test_connected_switches_to_progress_and_back_stops_waiting(self):
        self.scenario(sc(caps(), power(False)))
        app = self.open_usb()
        self.set_status(state="connected", transport="usb", role="receive", peer_name="Pocket")
        app.refresh_status()
        self.pump(app)
        self.pump(app)
        self.assertEqual(app.screen.mode, "progress")
        self.assertFalse(app.screen.cc_active)
        self.set_status(state="idle")
        app = self.open_usb()
        self.press(app, B)                                      # to the cable choice: waiting session stopped
        self.assertEqual(self.calls()[-1], "disconnect")
        self.assertFalse(app.screen.cc_active)

    def test_leaving_screen_stops_waiting_and_polling(self):
        self.scenario(sc(caps(), power(False)))
        app = self.open_usb()
        self.press(app, B, B)
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")
        self.assertEqual(self.calls().count("disconnect"), 1)
        n = len(self.calls(keep_info=True))
        for _ in range(5):
            self.pump(app)
        self.assertEqual(len(self.calls(keep_info=True)), n)    # nothing polled once the screen is left

    def test_usb_warning_dialog_shown_once(self):
        for lang, msg in (("en", "Both consoles were giving power on USB. This console stopped. Unplug the cable and choose RECEIVES on one console."),
                          ("es", "Ambas consolas daban energía por USB. Esta consola se detuvo. Desconecta el cable y elige RECIBE en una consola.")):
            self.set_status(state="idle", usb_warning="msg.usb_both_powered")
            app = self.make_app(lang=lang)
            app.refresh_status()
            self.pump(app)
            self.assertEqual(app.dialog.text, msg)
            app.dialog = None
            self.pump(app)
            app.refresh_status()
            self.pump(app)
            self.assertIsNone(app.dialog)                       # not repeated

    def test_error_keys_are_translated(self):
        expect = {
            "msg.usb_power_present": ("Power is already coming in through the USB port",
                                      "Ya llega energía por el puerto USB"),
            "msg.usb_cannot_transmit": ("This console cannot transmit over USB. Choose RECEIVES here.",
                                        "Esta consola no puede transmitir por USB. Elige RECIBE aquí."),
            "msg.usb_role_failed": ("Could not change the USB port role. The port was restored.",
                                    "No se pudo cambiar el papel del puerto USB. Se dejó como estaba."),
            "msg.usb_vbus_stuck": ("This console keeps giving power on its USB port.",
                                   "Esta consola sigue dando energía por su puerto USB."),
            "msg.usb_power_unknown": ("Cannot tell if the other console gives power.",
                                      "No se puede saber si la otra consola da energía."),
        }
        for key, (en, es) in expect.items():
            for lang, want in (("en", en), ("es", es)):
                self.scenario(sc(caps(), power(False), {"usb start --role transmit": {
                    "reply": {"error": key, "detail": "AC, typec/port0"}, "exit": 2}}))
                app = self.open_usb(lang)
                self.press(app, A)
                self.assertTrue(app.dialog.text.startswith(want), app.dialog.text)
                self.assertEqual(app.screen.mode, "menu")

    def test_status_shows_usb_role_only_for_usb_links(self):
        self.set_status(state="connected", transport="usb", role="transmit")
        app = self.make_app()
        from ui.screens import StatusScreen
        app.push(StatusScreen())
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual(kv["USB role"], "Transmits")
        self.set_status(state="connected", transport="wifi-direct", role="host")
        app.refresh_status()
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertNotIn("USB role", kv)
        self.assertEqual(kv["Role"], "Host")
        es = self.make_app(lang="es")
        self.set_status(state="connected", transport="usb", role="receive")
        es.refresh_status()
        es.push(StatusScreen())
        kv = {r.label: r.text for r in es.screen.rows(es) if r.kind == "kv"}
        self.assertEqual(kv["Papel USB"], "Recibe")

    def test_layout_every_resolution_both_languages(self):
        for lang in ("en", "es"):
            for vbus in (True, False, None):
                for variant in (sc(caps(), power(vbus)), sc(caps(transmit=False), power(vbus))):
                    self.scenario(variant)
                    app = self.open_usb(lang)
                    for status in (None, "transmit"):
                        if status:
                            self.set_status(state="waiting_usb", transport="usb", role="transmit")
                            app.refresh_status()
                            app.screen.mode, app.screen.usb_role = "progress", "transmit"
                        for w, h in RESOLUTIONS:
                            L = layout_for(app.i18n, w, h)
                            c = RecordCanvas(w, h)
                            app.screen.scroll = 0
                            view.draw(app, c, L)
                            check_canvas(self, c, L, "usbcable %s %s %s %dx%d" % (lang, vbus, status, w, h))
        # the confirm dialog (state unreadable) fits too
        for lang in ("en", "es"):
            self.scenario(sc(caps(), power(None)))
            app = self.open_usb(lang)
            self.press(app, A)
            self.assertIsNotNone(app.dialog)
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "usbcable dialog %s %dx%d" % (lang, w, h))


if __name__ == "__main__":
    unittest.main()
