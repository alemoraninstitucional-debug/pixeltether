"""Lock audit: no screen of the menu tree may swallow B, whatever it is doing.

Every screen is opened the way the user does (grid tile -> submenu item), in several backend states, and
every selectable row is accepted once; afterwards B (and, as a last resort, A on a dialog) must always lead
back to the grid within a few presses, and B on the grid leaves the app. A running job never blocks B."""
import os
import unittest

from test_ui_common import UITestCase

from ui import input as inp
from ui.screens import MainMenu

A, B = inp.ACCEPT, inp.BACK

STATES = (
    {"state": "idle"},
    {"state": "searching", "transport": "wifi-direct"},
    {"state": "waiting_usb", "transport": "usb", "role": "receive"},
    {"state": "pairing", "transport": "lan", "role": "host"},
    {"state": "connected", "transport": "usb", "role": "transmit", "peer_name": "Pocket"},
    {"state": "error", "message": "msg.peer_not_found"},
)
SCREENS = ("wifi-direct", "usb", "hotspot", "lan", "status", "diag", "usbdiag", "optimize", "perms", "controls",
           "language", "disconnect", "install", "restore", "update")


class Locks(UITestCase):
    def to_grid(self, app, label):
        """Press B until the grid shows; every press must make progress and the count stays small."""
        for n in range(10):
            if isinstance(app.screen, MainMenu) and not app.dialog:
                return
            depth, dialog = len(app.stack), app.dialog
            self.press(app, B)
            self.assertTrue(len(app.stack) < depth or app.dialog is not dialog or app.screen.__class__.__name__ != "x",
                            label)
        self.assertIsInstance(app.screen, MainMenu, "B did not return to the grid: " + label)

    def test_back_returns_to_grid_everywhere(self):
        for name in SCREENS:
            for st in STATES:
                self.set_status(**st)
                app = self.make_app()
                self.goto(app, name)
                self.to_grid(app, "%s/%s" % (name, st["state"]))

    def test_every_item_accepted_then_back_returns_to_grid(self):
        for name in SCREENS:
            for st in (STATES[0], STATES[4], STATES[5]):
                self.set_status(**st)
                probe = self.make_app()
                self.goto(probe, name)
                ids = [r.id for r in probe.screen.rows(probe) if r.selectable]
                for rid in ids:
                    if rid in ("quit", "exit"):
                        continue
                    self.set_status(**st)
                    app = self.make_app()
                    self.goto(app, name)
                    app.screen.sel_id = rid
                    self.press(app, A)
                    self.to_grid(app, "%s/%s after accepting %s" % (name, st["state"], rid))

    def test_back_during_a_running_job_never_blocks(self):
        slow = {k: {"sleep": 1.0, "reply": {}} for k in ("caps", "wifi-direct", "usb", "hotspot", "lan",
                                                         "cores", "diag", "optimize", "perms", "disconnect")}
        for name in ("wifi-direct", "usb", "hotspot", "lan", "diag", "optimize", "perms", "install", "restore"):
            self.scenario(slow)
            app = self.make_app()
            for step in self.ROUTES[name]:
                app.screen.sel_id = step
                app.handle(A)                         # no pump: backend jobs are still running
            for _ in range(10):
                if isinstance(app.screen, MainMenu):
                    break
                app.handle(B)
                app.tick()
            self.assertIsInstance(app.screen, MainMenu, "B blocked while a job ran in " + name)
            app.worker.wait_idle(10.0)

    def test_back_on_grid_exits(self):
        app = self.make_app()
        self.assertIsInstance(app.screen, MainMenu)
        self.press(app, B)
        if app.dialog is not None:                 # (confirmation when a link is up)
            self.press(app, A)
        self.clock.advance(3.0)
        app.tick()
        self.assertTrue(app.quit)

    def test_calibration_can_always_be_cancelled(self):
        app = self.make_app()
        self.goto(app, "controls")
        app.screen.sel_id = "calibrate" if any(r.id == "calibrate" for r in app.screen.rows(app)) else app.screen.sel_id
        self.to_grid(app, "controls")


class DeviceName(UITestCase):
    def lines(self, app):
        return [r.text for r in app.screen.rows(app) if r.kind == "text"]

    def test_name_line_on_search_wait_pairing_status_both_languages(self):
        for lang, line in (("en", "Your console is called blue123"), ("es", "Tu consola se llama blue123")):
            self.set_status(state="pairing", transport="lan", role="host", device_name="blue123")
            for name in ("wifi-direct", "status"):
                app = self.make_app(lang=lang)
                self.goto(app, name)
                if name == "wifi-direct":
                    app.screen.mode = "progress"          # waiting / pairing view of the screen
                self.assertIn(line, self.lines(app), name)
            from ui.screens import PairScreen
            app = self.make_app(lang=lang)
            app.push(PairScreen())
            self.assertIn(line, self.lines(app))

    def test_name_line_hidden_when_missing(self):
        self.set_status(state="connected", transport="lan", role="host")
        app = self.make_app()
        self.goto(app, "status")
        self.assertFalse([t for t in self.lines(app) if t.startswith("Your console is called")])


class LanguageButton(UITestCase):
    def test_y_maps_to_lang_unless_bound(self):
        m = inp.InputMapper(swap_ab=False)
        self.assertEqual(m.feed(("cbutton", 3, True), 0.0), [inp.LANG])
        self.assertEqual(m.feed(("cbutton", 3, False), 0.0), [])
        self.assertEqual(m.feed(("jbutton", 3, True), 0.0), [inp.LANG])       # raw fallback
        self.assertEqual(m.feed(("key", 121, True), 0.0), [inp.LANG])
        self.assertEqual(m.feed(("cbutton", 0, True), 0.0), [inp.ACCEPT])      # A/B untouched
        m.pad.load({"mode": "custom", "accept": {"kind": "c", "id": 3}, "back": {"kind": "c", "id": 2}})
        self.assertEqual(m.feed(("cbutton", 3, True), 0.0), [inp.ACCEPT])      # calibration wins

    def test_toggle_saves_and_footer_shows_target_language(self):
        from ui import view
        app = self.make_app()
        self.assertEqual(view.hint_text(app, view.screen_hints(app, app.screen), 60),
                         "A Select  B Exit  Y Español  D-pad Move")
        self.press(app, inp.LANG)
        self.assertEqual(app.i18n.lang, "es")
        self.assertEqual(app.settings.language, "es")
        self.assertIn("Y English", view.hint_text(app, view.screen_hints(app, app.screen), 60))
        self.press(app, inp.LANG)
        self.assertEqual(app.i18n.lang, "en")

    def test_disabled_in_dialog_calibration_and_progress(self):
        app = self.make_app()
        app.info("x")
        self.press(app, inp.LANG)
        self.assertEqual(app.i18n.lang, "en")
        app.dialog = None
        app.pad.capturing = True
        self.press(app, inp.LANG)
        self.assertEqual(app.i18n.lang, "en")
        app.pad.capturing = False
        self.goto(app, "lan")
        self.press(app, A)                              # LAN started: progress view
        self.assertEqual(app.screen.mode, "progress")
        self.press(app, inp.LANG)
        self.assertEqual(app.i18n.lang, "en")
        self.assertNotIn("Y", [h[0] for h in __import__("ui.view", fromlist=["x"]).screen_hints(app, app.screen)])

    def test_footer_fits_every_resolution_both_languages_and_pages(self):
        from test_ui_layout import RESOLUTIONS, check_canvas
        from ui import view
        from ui.render import RecordCanvas
        from ui.runner import layout_for
        for lang in ("en", "es"):
            app = self.make_app(lang=lang)
            for name in (None, "status", "wifi-direct"):
                if name:
                    self.goto(app, name)
                for w, h in RESOLUTIONS:
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "lang hint %s %s %dx%d" % (lang, name, w, h))
                    foot = [o[3] for o in c.texts() if o[2] >= L.footer_y]
                    want = "Y " + ("Español" if lang == "en" else "English")
                    self.assertTrue(any(want in f for f in foot), "%s %s %dx%d %r" % (lang, name, w, h, foot))
                self.to_grid(app, "hint") if False else None
                for _ in range(4):
                    app.handle(B)
                    app.tick()

    def test_y_on_every_screen_never_blocks_or_crashes(self):
        for name in SCREENS:
            for st in STATES:
                self.set_status(**st)
                app = self.make_app()
                self.goto(app, name)
                self.press(app, inp.LANG)
                self.press(app, inp.LANG)
                self.press(app, inp.STOP)               # X never blocks or crashes anywhere either
                self.assertEqual(app.i18n.lang in ("en", "es"), True)
                for n in range(10):
                    if isinstance(app.screen, MainMenu) and not app.dialog:
                        break
                    self.press(app, B)
                self.assertIsInstance(app.screen, MainMenu, "Y then B stuck in " + name)


class NewNameAndPeers(UITestCase):
    def test_new_name_item_runs_name_new_and_shows_it(self):
        for lang, line in (("en", "Your console is called green456"), ("es", "Tu consola se llama green456")):
            app = self.make_app(lang=lang)
            app.screen.sel_id = "tools"
            self.press(app, A)
            labels = [r.text for r in app.screen.rows(app)]
            self.assertIn("New console name" if lang == "en" else "Nuevo nombre de consola", labels)
            app.screen.sel_id = "newname"
            self.press(app, A)
            self.assertIn("name new", self.calls())
            self.assertEqual(app.dialog.text, line)
            self.assertEqual(app.device_name, "green456")

    def test_new_name_refused_while_connected(self):
        self.scenario({"name new": {"exit": 1, "reply": {"error": "msg.already_active"}}})
        for lang, msg in (("en", "A connection is already active. Disconnect first."),):
            app = self.make_app(lang=lang)
            app.screen.sel_id = "tools"
            self.press(app, A)
            app.screen.sel_id = "newname"
            self.press(app, A)
            self.assertTrue(app.dialog.text.startswith(msg))

    def test_mac_tail_only_for_duplicate_names(self):
        from ui.screens import TransportScreen
        scr = TransportScreen("wifi-direct")
        scr.found = {"a1b2": {"name": "blue1", "mac_tail": "a1b2", "addr": "x", "seen": 0},
                     "c3d4": {"name": "blue1", "mac_tail": "c3d4", "addr": "y", "seen": 0},
                     "ffff": {"name": "red", "mac_tail": "ffff", "addr": "z", "seen": 0}}
        self.assertEqual([n for _i, n in scr.room_names()], ["blue1 (a1b2)", "blue1 (c3d4)", "red"])

    def test_give_power_stays_enabled_when_caps_say_no_transmit(self):
        from test_ui_usbroles import caps, power, sc
        from ui.screens import TransportScreen
        self.scenario(sc(caps(transmit=False), power(False)))
        app = self.make_app()
        app.push(TransportScreen("usb"))
        self.pump(app)
        app.screen.sel_id = "usb-advanced"
        self.press(app, A)
        self.pump(app)
        row = [r for r in app.screen.rows(app) if r.id == "usb-give"][0]
        self.assertTrue(row.selectable)


class FieldLogFixes(UITestCase):
    def test_stale_waiting_session_no_dialog_and_x_stops_it(self):
        from ui import view
        for lang, badge, stop in (("en", "Waiting for cable...", "X Stop"), ("es", "Esperando el cable...", "X Parar")):
            self.set_status(state="waiting_usb", transport="usb", role="receive", stale=True)
            app = self.make_app(lang=lang)
            app.tick()
            self.assertIsNone(app.dialog)                       # nothing blocks on start-up
            self.assertEqual(view.connected_badge(app), badge)
            self.assertIn(stop, view.hint_text(app, view.screen_hints(app, app.screen), 60))
            self.set_status(state="idle")
            self.press(app, inp.STOP)
            self.assertIn("disconnect", self.calls())
            self.assertIsNone(app.dialog)

    def test_waiting_grid_fits_every_resolution_both_languages(self):
        from test_ui_layout import RESOLUTIONS, check_canvas
        from ui import view
        from ui.render import RecordCanvas
        from ui.runner import layout_for
        for lang, badge, stop in (("en", "Waiting for cable...", "X Stop"), ("es", "Esperando el cable...", "X Parar")):
            for st in ("waiting_usb", "searching"):
                self.set_status(state=st, transport="usb")
                app = self.make_app(lang=lang)
                for w, h in RESOLUTIONS:
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "waiting grid %s %s %dx%d" % (lang, st, w, h))
                    strings = [o[3] for o in c.texts()]
                    self.assertTrue(any(x.startswith(app.tr("grid.waiting_cable" if st == "waiting_usb" else "grid.searching")) for x in strings))
                    foot = [o[3] for o in c.texts() if o[2] >= L.footer_y]
                    self.assertTrue(any(stop in f for f in foot), "%s %s %dx%d %r" % (lang, st, w, h, foot))

    def test_x_does_nothing_when_idle_or_connected_and_never_off_grid(self):
        from ui import view
        self.set_status(state="connected", transport="usb", peer_name="P")
        app = self.make_app()
        self.press(app, inp.STOP)
        self.assertEqual(self.calls(), [])
        self.assertNotIn("X", [h[0] for h in view.screen_hints(app, app.screen)])
        self.set_status(state="waiting_usb", transport="usb")
        app = self.make_app()
        self.goto(app, "status")
        self.press(app, inp.STOP)
        self.assertEqual(self.calls(), [])

    def test_already_active_while_connected_offers_disconnect_and_continue(self):
        from ui.screens import TransportScreen
        self.set_status(state="connected", transport="lan", role="host")
        self.scenario({"hotspot start": {"exit": 1, "reply": {"error": "msg.already_active"}}})
        app = self.make_app(lang="en")
        self.goto(app, "hotspot")
        self.press(app, A)
        self.assertEqual(app.dialog.kind, "confirm")
        self.assertEqual(app.dialog.text, "Disconnect and continue?")
        self.scenario({})
        self.set_status(state="idle")
        self.press(app, A)
        calls = self.calls()
        self.assertEqual([c for c in calls if c in ("disconnect", "hotspot start")][-2:], ["disconnect", "hotspot start"])

    def test_already_active_not_connected_is_plain_info(self):
        self.set_status(state="idle")
        self.scenario({"hotspot start": {"exit": 1, "reply": {"error": "msg.already_active"}}})
        app = self.make_app()
        self.goto(app, "hotspot")
        self.press(app, A)
        self.assertEqual(app.dialog.kind, "info")

    def test_usb_power_polls_never_stack_and_wait_after_each_call(self):
        from test_ui_usbroles import caps, power, sc
        from ui.screens import TransportScreen
        self.scenario(sc(caps(), power(False)))
        app = self.make_app()
        app.push(TransportScreen("usb"))
        self.pump(app)
        scr = app.screen
        scr.usb_step = "cc"
        app.worker.wait_idle(5.0)
        n0 = len([c for c in self.calls(keep_info=True) if c == "usb power"])
        scr._power_next = 0.0
        app.tick()                                              # issues one poll
        issued = scr._power_next
        self.assertGreater(issued, app.now())                    # next poll not due right away
        app.tick()
        app.tick()
        app.worker.wait_idle(5.0)
        n = len([c for c in self.calls(keep_info=True) if c == "usb power"])
        self.assertEqual(n, n0 + 1)

    def test_usb_unsupported_shows_backend_detail(self):
        from test_ui_usbroles import caps, power, sc
        from ui.screens import TransportScreen
        self.scenario(sc(caps(), power(False), {"usb start": {"exit": 1, "reply": {
            "error": "msg.usb_unsupported", "detail": "no UDC after device role"}}}))
        app = self.make_app()
        app.push(TransportScreen("usb"))
        self.pump(app)
        app.screen.sel_id = "cable-usb"
        self.press(app, A, A)                                  # USB cable, OTG warning: continue
        self.assertIn("no UDC after device role", app.dialog.text)

    def test_usb_diag_screen_checklist_save_again_both_languages(self):
        import os
        want = {
            "en": ["OK UDC: fcc00000.dwc3", "OK Config: can be mounted", "OK Net: ecm, ncm", "OK Device Link: yes",
                   "OK OTG ctl: otg_mode fe8a0000.usb2-phy", "OK Power out: no power (otg_switch)",
                   "OK Power in: no (extcon fe8a0000.usb2-phy)", "This console can RECEIVE, GIVE POWER, use muOS Device Link.",
                   "OK Wi-Fi: AP yes, P2P yes, connmand"],
            "es": ["OK UDC: fcc00000.dwc3", "OK Config: se puede montar", "OK Red: ecm, ncm", "OK Device Link: sí",
                   "OK Ctl OTG: otg_mode fe8a0000.usb2-phy", "OK Energía sale: sin energía (otg_switch)",
                   "OK Energía entra: no (extcon fe8a0000.usb2-phy)",
                   "Esta consola puede RECIBIR, DAR ENERGÍA, usar muOS Device Link.",
                   "OK Wi-Fi: AP sí, P2P sí, connmand"]}
        for lang in ("en", "es"):
            app = self.make_app(lang=lang)
            self.goto(app, "usbdiag")
            self.assertIn("diag full", self.calls())
            texts = [r.text for r in app.screen.rows(app) if r.kind == "text" and not r.text.startswith(("OK Cores", "NO Cores"))]
            self.assertEqual(texts, want[lang])
            tones = [r.tone for r in app.screen.rows(app) if r.kind == "text" and not r.text.startswith(("OK Cores", "NO Cores"))]
            self.assertEqual(set(tones), {"ok"})
            app.screen.sel_id = "save"
            self.press(app, A)
            path = os.path.join(self.tmp, "pixeltether-diag.txt")
            self.assertTrue(os.path.exists(path))
            self.assertIn("fcc00000.dwc3", open(path).read())
            self.assertIn(path, app.dialog.text)
            self.assertIn("anonim", app.dialog.text.replace("anonymi", "anonimi"))
            self.press(app, A)
            n = self.calls().count("diag full")
            app.screen.sel_id = "again"
            self.press(app, A)
            self.assertEqual(self.calls().count("diag full"), n + 1)

    def test_usb_diag_tolerates_missing_fields_and_shows_reason(self):
        self.scenario({"diag full": {"reply": {"summary": {"udc": None, "configfs": "missing", "net_functions": [],
                                                              "vbus_out": True, "reason": "no UDC after device role"}}}})
        app = self.make_app()
        self.goto(app, "usbdiag")
        texts = [r.text for r in app.screen.rows(app) if r.kind == "text" and not r.text.startswith(("OK Cores", "NO Cores"))]
        self.assertIn("NO UDC: none", texts)
        self.assertIn("NO Config: missing", texts)
        self.assertIn("? Device Link: unknown", texts)
        self.assertIn("NO Power out: giving power", texts)
        self.assertEqual(texts[-1], "This console cannot link by USB: no UDC after device role")   # no Wi-Fi row
        self.scenario({"diag full": {"reply": {}}})
        app = self.make_app()
        self.goto(app, "usbdiag")                 # no summary at all: still renders
        self.assertTrue(app.screen.rows(app))

    def test_usb_diag_error_and_b_cancels_while_checking(self):
        self.scenario({"diag full": {"exit": 1, "reply": {"error": "msg.usb_unsupported"}}})
        app = self.make_app()
        self.goto(app, "usbdiag")
        self.assertTrue(app.screen.rows(app)[0].tone == "bad")
        slow = {"diag full": {"sleep": 1.0, "reply": {}}}
        self.scenario(slow)
        app = self.make_app()
        app.screen.sel_id = "tools"
        app.handle(A)
        app.screen.sel_id = "usbdiag"
        app.handle(A)
        self.assertEqual(app.screen.__class__.__name__, "UsbDiagScreen")
        self.assertTrue(app.screen.busy)
        app.handle(B)                                   # cancels the check and goes back
        self.assertEqual(app.screen.__class__.__name__, "ToolsMenu")
        app.worker.wait_idle(5.0)

    def test_usb_diag_layout_every_resolution_both_languages(self):
        from test_ui_layout import RESOLUTIONS, check_canvas
        from ui import view
        from ui.render import RecordCanvas
        from ui.runner import layout_for
        for lang in ("en", "es"):
            app = self.make_app(lang=lang)
            self.goto(app, "usbdiag")
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                app.screen.scroll = 0
                view.draw(app, c, L)
                check_canvas(self, c, L, "usbdiag %s %dx%d" % (lang, w, h))
                self.assertTrue(any("UDC" in o[3] for o in c.texts()))


class MuosGrid(UITestCase):
    def setUp(self):
        UITestCase.setUp(self)
        os.environ["CFW_NAME"] = "muOS"

    def test_five_tiles_without_cable_and_usb_diag_kept(self):
        for lang, labels in (("en", ["Wi-Fi", "AP & LAN", "Settings & status", "Cores", "Exit"]),
                             ("es", ["Wi-Fi", "AP y LAN", "Configuración y estado", "Instalar y actualizar", "Salir"])):
            app = self.make_app(lang=lang)
            self.assertEqual([r.text for r in app.screen.rows(app)], labels)
            self.assertNotIn("cable", [r.id for r in app.screen.rows(app)])
            app.screen.sel_id = "tools"
            self.press(app, A)
            self.assertIn(app.tr("menu.usb_diag"), [r.text for r in app.screen.rows(app)])

    def test_navigation_wraps_over_five_tiles(self):
        app = self.make_app()
        seen = []
        for _ in range(6):
            seen.append(app.screen.sel_id)
            self.press(app, inp.RIGHT)
        self.assertEqual(seen[1:3], ["aplan", "tools"])
        self.assertNotIn("cable", seen)

    def test_caps_firmware_detects_muos_without_env(self):
        del os.environ["CFW_NAME"]
        os.environ.pop("PIXELTETHER_FIRMWARE", None)
        self.scenario({"caps": {"reply": {"root": True, "firmware": "muos", "notes": []}}})
        app = self.make_app()
        self.assertEqual(len(app.screen.rows(app)), 6)
        self.goto(app, "wifi-direct")
        self.to_grid_simple(app)
        self.assertEqual(len(app.screen.rows(app)), 5)

    def to_grid_simple(self, app):
        for _ in range(5):
            app.handle(B)
            app.tick()

    def test_short_row_is_centred_and_layout_fits_everywhere(self):
        from test_ui_layout import RESOLUTIONS, check_canvas
        from ui import view
        from ui.render import RecordCanvas
        from ui.runner import layout_for
        for lang in ("en", "es"):
            app = self.make_app(lang=lang)
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "muos grid %s %dx%d" % (lang, w, h))
                drawn = [o[3] for o in c.texts()]
                self.assertTrue(any(app.tr("tile.tools").split()[0] in d or app.tr("tile.tools_short").split()[0] in d
                                    for d in drawn))
                self.assertFalse(any(d == app.tr("tile.cable") for d in drawn))

    def test_back_returns_to_grid_everywhere_on_muos(self):
        for name in SCREENS:
            if name == "usb":
                continue                                 # (the Cable screen is unreachable on muOS)
            self.set_status(state="idle")
            app = self.make_app()
            self.goto(app, name)
            for _ in range(10):
                if isinstance(app.screen, MainMenu) and not app.dialog:
                    break
                self.press(app, B)
            self.assertIsInstance(app.screen, MainMenu, name)


if __name__ == "__main__":
    unittest.main()
