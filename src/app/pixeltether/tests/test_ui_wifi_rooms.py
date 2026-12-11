"""Wi-Fi rooms (v0.8.2: explicit roles instead of the automatic search): one console creates a room (its access
point stays up), the other searches and joins; the host answers "<name> wants to link. Accept?". Two simulated
consoles (fake ptctl "air" directory), the floating-Pixelthe scenes, the B / Start+Select teardown and the
Diagnostics Wi-Fi toggles.

Console A ("Alpha", id aaaa) and console B ("Beta", id bbbb) each run their own App, status file and fake backend;
a room is <id>.ap in the shared air directory, joining writes <host>.req, `pair confirm|reject` on the host answers
(tools/fake_ptctl.py air())."""
import json
import os
import sys
import unittest
from unittest import mock

from test_ui_common import FAKE, UITestCase
from test_ui_layout import RESOLUTIONS, check_canvas

from ui import buddy
from ui import input as inp
from ui import screens as S
from ui import view
from ui.app import App
from ui.backend import Backend, Worker
from ui.i18n import I18n
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import TransportScreen
from ui.settings import Settings

A, B = inp.ACCEPT, inp.BACK


class TwoConsoles(UITestCase):
    def setUp(self):
        UITestCase.setUp(self)
        self.air = os.path.join(self.tmp, "air")
        os.makedirs(self.air)
        p = mock.patch.object(S, "ptlog_info", wraps=S.ptlog_info)
        self.plog = p.start()
        self.addCleanup(p.stop)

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

    def ids(self, app):
        return [r.id for r in app.screen.rows(app) if r.kind == "item"]

    def ap(self, cid):
        p = os.path.join(self.air, cid + ".ap")
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return json.load(f)

    def choose(self, app, row_id):
        app.screen.sel_id = row_id
        app.handle(A)
        self.settle(app)

    def logged(self):
        return " | ".join(str(c.args[0]) for c in self.plog.call_args_list)

    def room(self, lang_b="en"):
        """A creates a room, B searches and sees it."""
        a, b = self.console("aaaa", "Alpha"), self.console("bbbb", "Beta", lang=lang_b)
        sa, sb = self.open_wifi(a), self.open_wifi(b)
        for app in (a, b):
            self.assertEqual(app.screen.mode, "menu", "the role choice comes first")
            self.assertEqual(self.ids(app)[:2], ["room-create", "room-search"])
        self.choose(a, "room-create")
        self.assertEqual(sa.mode, "host")
        self.assertTrue(self.ap("aaaa")["ask"], "listen --ask: the host is asked before linking")
        self.choose(b, "room-search")
        self.assertEqual(sb.mode, "search")
        self.settle(b)
        return a, b, sa, sb

    # ------------------------------------------------------------------ the two screens
    def test_choice_screen_both_languages(self):
        for lang, create, search in (("en", "Create room (be found)", "Search rooms"),
                                     ("es", "Crear sala (que te encuentren)", "Buscar salas")):
            app = self.console("aaaa", "Alpha", lang=lang)
            self.open_wifi(app)
            rows = {r.id: r for r in app.screen.rows(app) if r.kind == "item"}
            self.assertEqual((rows["room-create"].text, rows["room-search"].text), (create, search))
            self.assertTrue(rows["room-create"].enabled and rows["room-search"].enabled)
            self.assertNotIn("advanced", rows, "no automatic mode, no Advanced")

    def test_host_waits_with_its_name_and_the_hint(self):
        a = self.console("aaaa", "Alpha")
        sa = self.open_wifi(a)
        self.choose(a, "room-create")
        texts = self.texts(a)
        self.assertTrue(any(t.startswith("Waiting... I'm ") for t in texts), texts)
        self.assertIn("On the other console choose Search rooms.", texts)
        sc = sa.scene(a)
        self.assertEqual((sc["kind"], sc["mode"]), ("buddy", "look"), "Pixelthe looks around while waiting")
        self.assertIn("wifi-direct listen --ask", self.calls(keep_info=True) or ["wifi-direct listen --ask"])
        self.clock.advance(120)                       # the access point is never cycled while waiting
        self.settle(a)
        self.assertEqual(sa.mode, "host")
        self.assertIsNotNone(self.ap("aaaa"))
        self.assertIn("wifi room: create (host)", self.logged())

    def test_search_lists_the_room_with_a_floating_pixelthe(self):
        a, b, sa, sb = self.room()
        self.assertIn("Join Alpha  2.4 GHz", self.texts(b))
        self.assertEqual(sb.sel_id, "room:aaaa", "one room found: it is highlighted")
        sc = sb.scene(b)
        self.assertEqual((sc["kind"], sc["names"], sc["sel"]), ("rooms", ["Alpha"], 0))
        self.assertIn("wifi room: found Alpha", self.logged())
        self.clock.advance(TransportScreen.SCAN_GAP_S + 0.1)
        self.settle(b)
        self.assertEqual(self.texts(b).count("Join Alpha  2.4 GHz"), 1, "the list does not flicker / duplicate")

    def test_join_accept_links_both_without_a_code_screen(self):
        a, b, sa, sb = self.room()
        self.choose(b, "room:aaaa")
        self.assertTrue(any(t.startswith("Joining Alpha") for t in self.texts(b)))
        self.settle(a)
        self.assertIsNotNone(a.dialog)
        self.assertEqual(a.dialog.text, "Beta wants to link. Accept? A=Yes B=No")
        a.handle(A)
        self.settle(a)
        self.settle(b)
        for app, peer in ((a, "Beta"), (b, "Alpha")):
            self.assertEqual(app.status["state"], "connected")
            self.assertEqual(app.status["peer_name"], peer)
            # v0.8.2: both consoles are linked over Wi-Fi: each one gets the "Connection mode" popup
            self.assertEqual(type(app.screen).__name__, "LinkModeScreen")
            self.assertEqual(app.screen.sel_id, "mode:low_latency", "Optimized is highlighted the first time")
            app.handle(B)                                  # B keeps the highlighted mode
            self.settle(app)
            self.assertEqual(app.screen.mode, "progress")
            self.assertEqual(type(app.screen).__name__, "TransportScreen", "no pairing-code screen")
            self.assertEqual(app.settings.link_mode, "low_latency")
        self.assertIn("profile set low_latency", self.calls(keep_info=True))
        log = self.logged()
        for step in ("wifi room: joining Alpha", "Beta wants to link: asking the user", "wifi room: accepted Beta",
                     "wifi room: linked with"):
            self.assertIn(step, log)

    def test_decline_tells_the_guest_and_the_room_stays(self):
        a, b, sa, sb = self.room()
        self.choose(b, "room:aaaa")
        self.settle(a)
        a.handle(B)                                    # No
        self.settle(a)
        self.settle(b)
        self.assertEqual(b.dialog.text, "Alpha declined.")
        self.assertIsNone(sb.joining)
        self.assertEqual(sb.mode, "search", "the guest goes on searching")
        self.assertIn("pair reject", self.calls(keep_info=True) or ["pair reject"])
        for _ in range(2):                             # the end is noticed, then the room reopens RELAUNCH_S later
            self.clock.advance(TransportScreen.RELAUNCH_S + 0.1)
            self.settle(a)
        self.assertEqual(sa.mode, "host")
        self.assertIsNotNone(self.ap("aaaa"), "the room opens again by itself")
        self.assertIsNone(a.dialog)
        self.assertNotEqual(b.status.get("state"), "connected")

    def test_no_answer_times_out_and_the_host_question_closes(self):
        a, b, sa, sb = self.room()
        self.choose(b, "room:aaaa")
        self.settle(a)
        self.assertIsNotNone(a.dialog)
        self.clock.advance(TransportScreen.CALL_TIMEOUT_S + 1)
        self.settle(b)
        self.assertEqual(b.dialog.text, "Alpha did not answer.")
        self.assertIsNone(sb.joining)
        self.settle(a)
        self.assertIsNone(a.dialog, "the guest left: the host's question is closed")
        self.clock.advance(TransportScreen.RELAUNCH_S + 0.1)
        self.settle(a)
        self.assertIsNotNone(self.ap("aaaa"), "room open again")

    def test_cancel_join_goes_back_to_the_list(self):
        a, b, sa, sb = self.room()
        self.choose(b, "room:aaaa")
        self.assertIn("cancel-call", self.ids(b))
        self.choose(b, "cancel-call")
        self.assertIsNone(sb.joining)
        self.assertEqual(sb.mode, "search")

    def test_spanish_prompt(self):
        a, b = self.console("aaaa", "Alpha", lang="es"), self.console("bbbb", "Beta")
        sa, sb = self.open_wifi(a), self.open_wifi(b)
        self.choose(a, "room-create")
        self.choose(b, "room-search")
        self.settle(b)
        self.choose(b, "room:aaaa")
        self.settle(a)
        self.assertEqual(a.dialog.text, "Beta quiere enlazarse. ¿Aceptar? A=Sí B=No")

    def test_b_closes_the_room_and_returns_to_the_choice(self):
        a = self.console("aaaa", "Alpha")
        sa = self.open_wifi(a)
        self.choose(a, "room-create")
        a.handle(B)
        self.settle(a)
        self.assertEqual((sa.mode, sa.sel_id), ("menu", "room-create"))
        self.assertIsNone(self.ap("aaaa"), "access point down")
        self.assertIs(a.screen, sa, "still on the Wi-Fi screen")


class JoinOnly(UITestCase):
    CAPS = {"root": True, "sudo": False, "wifi_p2p": True, "wifi_direct_mode": "join-only", "softap": False,
            "usb_gadget": True, "usb_host_net": False, "lan": True, "firmware": "muos", "notes": []}

    def test_create_disabled_with_the_reason_and_search_starts(self):
        for lang, why in (("en", "This chip can only join"), ("es", "Este chip solo puede unirse")):
            self.scenario({"caps": {"reply": self.CAPS}})
            app = self.make_app(lang=lang)
            app.push(TransportScreen("wifi-direct"))
            self.pump(app)
            self.pump(app)
            self.assertEqual(app.screen.mode, "search", "join-only: straight to the search")
            app.screen.on_back(app)
            rows = {r.id: r for r in app.screen.rows(app) if r.kind == "item"}
            self.assertFalse(rows["room-create"].enabled)
            self.assertTrue(rows["room-search"].enabled)
            self.assertTrue(any(r.text.startswith(why) for r in app.screen.rows(app) if r.kind == "text"))


class RoomScenes(UITestCase):
    """Layout of the role choice, host waiting and rooms scenes at every resolution (640x480 / 320x240 too)."""

    def screen(self, mode, found=(), sel=None, lang="en"):
        app = self.make_app(lang=lang)
        scr = TransportScreen("wifi-direct")
        app.push(scr)
        self.pump(app)
        scr.mode = mode
        scr.found = {pid: {"name": n, "addr": "ap:x-" + pid, "seen": 0.0} for pid, n in found}
        if sel:
            scr.sel_id = "room:" + sel
        return app

    def draw_all(self, app, label):
        calls = []
        for w, h in RESOLUTIONS + [(640, 480), (320, 240)]:
            L = layout_for(app.i18n, w, h)
            c = RecordCanvas(w, h)
            with mock.patch.object(buddy, "draw", wraps=buddy.draw) as m:
                view.draw(app, c, L)
            check_canvas(self, c, L, "%s %dx%d" % (label, w, h))
            calls.append(((w, h), [cl.args[6] if len(cl.args) > 6 else cl.kwargs.get("mode") for cl in m.call_args_list]))
        return dict(calls)

    def test_rooms_float(self):
        for lang in ("en", "es"):
            app = self.screen("search", [("aaaa", "Alpha"), ("cccc", "Gamma")], "aaaa", lang)
            got = self.draw_all(app, "rooms " + lang)
            for res in ((640, 480), (320, 240)):
                self.assertEqual(got[res], ["float", "float"], "%s: one floating Pixelthe per room" % (res,))

    def test_host_and_empty_search(self):
        app = self.screen("host")
        got = self.draw_all(app, "host")
        self.assertEqual(got[(640, 480)], ["look"])
        app = self.screen("search")
        got = self.draw_all(app, "search empty")
        self.assertEqual(got[(640, 480)], ["look"])


class FloatingPixelthe(unittest.TestCase):
    def ops(self, mode, t, sparkles=None):
        c = RecordCanvas(300, 300)
        buddy.draw(c, 150, 10, buddy.needed_units(mode, False) * 4, 4, t, mode, sparkles=sparkles)
        return c.ops

    def top(self, ops):
        return min(o[2] for o in ops if o[5] == buddy.BODY)

    def widths(self, ops):
        return {o[3] for o in ops if o[5] == buddy.BODY and o[3] > 4 * 4}

    def test_float_bobs_gently_without_squash(self):
        tops = [self.top(self.ops("float", i * 0.2)) for i in range(13)]
        self.assertGreater(max(tops) - min(tops), 4 * 2, "it moves up and down")
        self.assertLessEqual(max(tops) - min(tops), int(buddy.MOTION["float"][1] * 4) + 1, "gently")
        steps = [abs(a - b) for a, b in zip(tops, tops[1:])]
        self.assertLessEqual(max(steps), 4 * 2, "smooth: no jumps between frames 0.2 s apart")
        self.assertEqual(len(set().union(*[self.widths(self.ops("float", i * 0.3)) for i in range(8)])),
                         len(self.widths(self.ops("float", 0.0))), "no squash / stretch")

    def test_selected_room_sparkles(self):
        colors = set()
        for i in range(10):
            colors |= {o[5] for o in self.ops("float", i * 0.1, sparkles=2)}
        self.assertTrue(colors & set(buddy.SPARK))
        plain = set()
        for i in range(10):
            plain |= {o[5] for o in self.ops("float", i * 0.1, sparkles=0)}
        self.assertFalse(plain & {buddy.SPARK[0], buddy.SPARK[1]} - set(buddy.COLORS.values()))

    def test_look_glances_around(self):
        faces = {tuple(sorted(o for o in self.ops("look", t) if o[5] == buddy.COLORS["X"])) for t in (0.0, 1.0, 2.0, 3.0)}
        self.assertGreaterEqual(len(faces), 3, "eyes centre / left / right")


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

    def test_start_select_with_a_link_keeps_it_for_play(self):
        self.set_status(state="connected", transport="wifi-direct")
        app = self.make_app()
        n = len(self.calls())
        app.handle(inp.EXIT_COMBO)
        self.assertIsNone(app.dialog)
        self.pump(app)
        self.assertEqual(app.exit_text, "Connection will remain active.")   # short notice, then the app quits
        self.assertIsNotNone(app.exit_at)
        self.assertNotIn("disconnect", self.calls()[n:])
        self.assertNotIn("wifi-direct restore", self.calls()[n:])


class DiagnosticsWifiToggles(UITestCase):
    def test_rows_and_toggle(self):
        for lang, radio, tether in (("en", "Wi-Fi: ON", "Tethering / hotspot: OFF"),
                                    ("es", "Wi-Fi: SÍ", "Anclaje / punto de acceso: NO")):
            app = self.make_app(lang=lang)
            app.screen.sel_id = "tools"
            self.press(app, A)
            app.screen.sel_id = "wifi"                     # Settings & status > Wi-Fi (v0.8.3)
            self.press(app, A)
            self.pump(app)
            texts = [r.text for r in app.screen.rows(app)]
            self.assertIn(radio, texts)
            self.assertIn(tether, texts)
            app.screen.sel_id = "wifi-radio"
            self.press(app, A)
            self.assertIn("wifi set radio off", self.calls())
            self.assertIs(app.screen.wifi["radio"], False)


if __name__ == "__main__":
    unittest.main()
