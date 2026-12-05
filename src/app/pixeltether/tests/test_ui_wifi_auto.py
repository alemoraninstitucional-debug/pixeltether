"""Wi-Fi automatic search with two simulated consoles (fake ptctl "air" directory), the B / Start+Select
teardown and the Diagnostics Wi-Fi toggles.

Console A ("Alpha", id aaaa) and console B ("Beta", id bbbb) each run their own App, status file and
fake backend; announcing writes <id>.ap into the shared air directory, scanning lists the others', joining
or declining writes both status files (tools/fake_ptctl.py air())."""
import json
import os
import random
import sys
import unittest

from test_ui_common import FAKE, UITestCase

from ui import input as inp
from ui.app import App
from ui.backend import Backend, Worker
from ui.i18n import I18n
from ui.screens import TransportScreen
from ui.settings import Settings

A, B = inp.ACCEPT, inp.BACK


class TwoConsoles(UITestCase):
    def setUp(self):
        UITestCase.setUp(self)
        self.air = os.path.join(self.tmp, "air")
        os.makedirs(self.air)

    def console(self, cid, name, lang="en"):
        status = os.path.join(self.tmp, "status-%s.json" % cid)
        with open(status, "w") as f:
            json.dump({"state": "idle"}, f)
        argv = ["env", "PT_FAKE_AIR=" + self.air, "PT_FAKE_ID=" + cid, "PT_FAKE_NAME=" + name,
                "PT_FAKE_STATUS=" + status, sys.executable, FAKE]
        worker = Worker(Backend(argv))
        self.addCleanup(worker.stop)
        app = App(I18n(lang=lang), Settings(), worker, status_path=status, clock=self.clock,
                  wall=lambda: self.wall)
        app.status_file = status
        return app

    def open_wifi(self, app):
        scr = TransportScreen("wifi-direct")
        scr.rng = random.Random(1)
        app.push(scr)
        self.settle(app)
        return scr

    def settle(self, app, n=3):
        for _ in range(n):
            self.assertTrue(app.worker.wait_idle(10))
            app.refresh_status()
            app.tick()
        self.assertTrue(app.worker.wait_idle(10))
        app.tick()

    def texts(self, app):
        return [r.text for r in app.screen.rows(app) if r.text]

    def ap(self, cid):
        p = os.path.join(self.air, cid + ".ap")
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return json.load(f)

    def two(self):
        a, b = self.console("aaaa", "Alpha"), self.console("bbbb", "Beta")
        sb = self.open_wifi(b)                 # B scans (nothing yet), then announces
        self.assertEqual(sb.mode, "auto")
        self.assertIsNotNone(self.ap("bbbb"), "B is visible")
        sa = self.open_wifi(a)                 # A scans: finds B
        self.assertIn("Found: Beta", self.texts(a))
        self.assertNotIn("search", [r.id for r in a.screen.rows(a)], "no search / wait choice")
        return a, b, sa, sb

    def end_window(self, app, scr):
        self.clock.advance(max(0.0, scr.phase_end - self.clock.t) + 0.1)
        self.settle(app)

    def test_found_request_accept_links_both_without_a_code_screen(self):
        a, b, sa, sb = self.two()
        a.screen.sel_id = "found:bbbb"
        a.handle(A)
        self.settle(a)
        self.assertEqual(self.ap("aaaa")["call"], "bbbb", "A asks B (the id travels in the SSID)")
        self.assertTrue(any(t.startswith("Asking Beta to link") for t in self.texts(a)))
        self.end_window(b, sb)                 # B's announcement window ends: B scans and sees the request
        self.assertIsNotNone(b.dialog)
        self.assertEqual(b.dialog.text, "Alpha wants to link. Accept? A=Yes B=No")
        b.handle(A)                            # Yes
        self.settle(b)
        self.settle(a)
        for app, peer in ((a, "Beta"), (b, "Alpha")):
            self.assertEqual(app.status["state"], "connected")
            self.assertEqual(app.status["peer_name"], peer)
            self.assertEqual(app.screen.mode, "progress")
            self.assertEqual(type(app.screen).__name__, "TransportScreen", "no pairing-code screen")

    def test_decline_tells_the_asking_console(self):
        a, b, sa, sb = self.two()
        a.screen.sel_id = "found:bbbb"
        a.handle(A)
        self.settle(a)
        self.end_window(b, sb)
        self.assertEqual(b.dialog.text, "Alpha wants to link. Accept? A=Yes B=No")
        b.handle(B)                            # No
        self.settle(b)
        self.settle(a)
        self.assertIsNotNone(a.dialog)
        self.assertEqual(a.dialog.text, "Beta declined.")
        self.assertIsNone(sa.calling)
        self.assertIsNone(b.dialog, "the declining console just goes on searching")
        self.assertIsNone(self.ap("bbbb")["call"], "B announces again, asking nobody")
        self.assertEqual(sb.mode, "auto")
        self.assertNotEqual(a.status.get("state"), "connected")

    def test_no_answer_times_out(self):
        a, b, sa, sb = self.two()
        b.handle(B)                            # B leaves: nobody will answer
        self.settle(b)
        with open(os.path.join(self.air, "bbbb.ap"), "w") as f:      # its last announcement still listed
            json.dump({"id": "bbbb", "name": "Beta", "call": None, "status": b.status_file}, f)
        a.screen.sel_id = "found:bbbb"
        a.handle(A)
        self.settle(a)
        self.clock.advance(TransportScreen.CALL_TIMEOUT_S + 1)
        self.settle(a)
        self.assertEqual(a.dialog.text, "Beta did not answer.")
        self.assertIsNone(sa.calling)

    def test_both_ask_each_other_lower_id_joins(self):
        a, b, sa, sb = self.two()
        self.end_window(b, sb)                 # B scans again and finds A too
        self.assertIn("Found: Alpha", self.texts(b))
        b.screen.sel_id = "found:aaaa"
        b.handle(A)
        self.settle(b)
        a.screen.sel_id = "found:bbbb"
        a.handle(A)
        self.settle(a)
        self.assertEqual((self.ap("aaaa")["call"], self.ap("bbbb")["call"]), ("bbbb", "aaaa"))
        self.end_window(a, sa)                 # A scans: B asks A while A asks B -> aaaa < bbbb: A joins
        self.assertIsNone(a.dialog, "both consented: no question")
        self.settle(b)
        self.assertEqual((a.status["state"], b.status["state"]), ("connected", "connected"))

    def test_spanish_prompt(self):
        a, b = self.console("aaaa", "Alpha"), self.console("bbbb", "Beta", lang="es")
        sb = self.open_wifi(b)
        self.open_wifi(a)
        a.screen.sel_id = "found:bbbb"
        a.handle(A)
        self.settle(a)
        self.end_window(b, sb)
        self.assertEqual(b.dialog.text, "Alpha quiere enlazar. ¿Aceptar? A=Sí B=No")


class LeaveTearsDown(UITestCase):
    def test_b_on_wifi_restores_at_once(self):
        app = self.make_app()
        self.goto(app, "wifi-direct")
        self.set_status(state="searching", transport="wifi-direct")
        app.refresh_status()
        app.handle(B)
        self.assertEqual(type(app.screen).__name__, "MainMenu")
        self.assertEqual(app.status["state"], "idle", "no lingering in-progress indicator")
        self.pump(app)
        self.assertEqual(self.calls()[-1], "wifi-direct restore")

    def test_b_on_cable_waiting_disconnects(self):
        app = self.make_app()
        self.goto(app, "usb")
        app.screen.sel_id = "cable-usb"
        self.press(app, A, A)
        self.set_status(state="waiting_usb", transport="usb")
        app.refresh_status()
        self.press(app, B)
        self.assertEqual(type(app.screen).__name__, "MainMenu")
        self.assertEqual(self.calls()[-1], "disconnect")

    def test_b_with_an_established_link_keeps_it(self):
        for kind in ("usb", "wifi-direct"):
            app = self.make_app()
            self.goto(app, kind)
            self.set_status(state="connected", transport=kind, peer_name="Other")
            app.refresh_status()
            n = len(self.calls())
            app.handle(B)
            self.assertIsNone(app.dialog, "no question")
            self.pump(app)
            self.assertEqual(type(app.screen).__name__, "MainMenu")
            self.assertNotIn("disconnect", self.calls()[n:])
            self.assertNotIn("wifi-direct restore", self.calls()[n:])
            self.assertEqual(app.status["state"], "connected")

    def test_disconnect_row_ends_the_cable_link_without_a_question(self):
        app = self.make_app()
        self.goto(app, "usb")
        app.screen.sel_id = "cable-usb"
        self.press(app, A, A)
        self.set_status(state="connected", transport="usb", peer_name="Other")
        app.refresh_status()
        ids = [r.id for r in app.screen.rows(app) if getattr(r, "id", None)]
        self.assertIn("link-disconnect", ids)
        n = len(self.calls())
        app.screen.sel_id = "link-disconnect"
        app.handle(A)
        self.assertIsNone(app.dialog)
        self.pump(app)
        self.assertEqual(type(app.screen).__name__, "MainMenu")
        self.assertIn("disconnect", self.calls()[n:])

    def test_start_select_closes_an_attempt_then_quits(self):
        app = self.make_app()
        self.goto(app, "wifi-direct")
        app.handle(inp.EXIT_COMBO)                           # no question
        self.assertIsNone(app.dialog)
        self.assertEqual(app.exit_text, "Closing the link and restoring Wi-Fi...")
        self.pump(app)
        self.assertTrue(app.quit)
        self.assertIn("wifi-direct restore", self.calls())

    def test_start_select_with_a_link_disconnects_without_a_question(self):
        self.set_status(state="connected", transport="wifi-direct")
        app = self.make_app()
        app.handle(inp.EXIT_COMBO)
        self.assertIsNone(app.dialog)
        self.pump(app)
        self.assertTrue(app.quit)
        self.assertEqual(self.calls()[-1], "disconnect")


class DiagnosticsWifiToggles(UITestCase):
    def test_rows_and_toggle(self):
        for lang, radio, tether in (("en", "Wi-Fi: ON", "Tethering / hotspot: OFF"),
                                    ("es", "Wi-Fi: SÍ", "Anclaje / punto de acceso: NO")):
            app = self.make_app(lang=lang)
            app.screen.sel_id = "tools"
            self.press(app, A)
            self.pump(app)
            texts = [r.text for r in app.screen.rows(app)]
            self.assertIn(radio, texts)
            self.assertIn(tether, texts)
            app.screen.sel_id = "wifi-radio"
            self.press(app, A)
            self.assertEqual(self.calls()[-1], "wifi set radio off")
            self.assertIs(app.screen.wifi["radio"], False)


if __name__ == "__main__":
    unittest.main()
