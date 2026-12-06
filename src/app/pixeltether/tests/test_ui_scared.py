"""v0.8.1: risky cable ports (R36S family, RK3326 legacy-port consoles): caution badge on the main-menu Cable
tile, and the cable warnings as a popup with a scared Pixelthe (also on every other console, without badge)."""
import unittest
from unittest import mock

from test_ui_common import UITestCase

from test_ui_layout import RESOLUTIONS, check_canvas
from test_ui_usbroles import caps
from ui import art, buddy
from ui import input as inp
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import TransportScreen

A, B = inp.ACCEPT, inp.BACK


def board(r36s=False, rk=False):
    return {"board": {"reply": {"board": {"r36s": r36s, "rk3326_legacy": rk, "family": "Anbernic RG351" if rk else "",
                                           "port": "legacy" if rk or r36s else "usb-c", "why": "test"}}}}


class Badge(UITestCase):
    def cable(self, app):
        return [r for r in app.screen.rows(app) if r.id == "cable"][0]

    def draw_counting(self, app, w=640, h=480):
        L = layout_for(app.i18n, w, h)
        c = RecordCanvas(w, h)
        with mock.patch.object(art, "caution", wraps=art.caution) as m:
            view.draw(app, c, L)
        check_canvas(self, c, L, "grid %dx%d" % (w, h))
        return m.call_count

    def test_badge_on_risky_consoles(self):
        for b in (board(rk=True), board(r36s=True)):
            self.scenario(b)
            app = self.make_app()
            self.pump(app)
            self.pump(app)
            self.assertTrue(app.risky_board)
            self.assertEqual(self.cable(app).badge, "caution")
            self.assertEqual([r.id for r in app.screen.rows(app) if r.badge], ["cable"], "only the Cable tile")
            for w, h in RESOLUTIONS:
                self.assertEqual(self.draw_counting(app, w, h), 1, "%dx%d" % (w, h))

    def test_no_badge_elsewhere(self):
        for b in (board(), {}):                              # healthy board / default fake reply
            self.scenario(b)
            app = self.make_app()
            self.pump(app)
            self.pump(app)
            self.assertFalse(app.risky_board)
            self.assertIsNone(self.cable(app).badge)
            self.assertEqual(self.draw_counting(app), 0)

    def test_board_asked_once_and_caps_update_it(self):
        self.scenario(board())
        app = self.make_app()
        for _ in range(4):
            self.pump(app)
        self.assertEqual(self.calls(keep_info=True).count("board"), 1)
        c = caps()
        c["caps"]["reply"] = dict(c["caps"]["reply"], board={"r36s": False, "rk3326_legacy": True})
        self.scenario(c)
        app.push(TransportScreen("usb"))
        self.pump(app)
        self.assertTrue(app.risky_board)


class Popup(UITestCase):
    def open_usb(self, c, lang="en"):
        self.scenario(c)
        app = self.make_app(lang=lang)
        app.push(TransportScreen("usb"))
        self.pump(app)
        return app

    def rk(self, host_only=False):
        c = caps(host_only=host_only)
        c["caps"]["reply"] = dict(c["caps"]["reply"], board={"r36s": False, "rk3326_legacy": True, "port": "legacy"})
        return c

    def layouts(self, app, label):
        got = {}
        for w, h in RESOLUTIONS + [(640, 480), (320, 240)]:
            L = layout_for(app.i18n, w, h)
            c = RecordCanvas(w, h)
            with mock.patch.object(view, "draw_scared_dialog", wraps=view.draw_scared_dialog) as m:
                view.draw(app, c, L)
            self.assertEqual(m.call_count, 1)
            check_canvas(self, c, L, "%s %dx%d" % (label, w, h))
            mode, u, lines = view.scared_layout(L, app.dialog.text)
            got[(w, h)] = mode
            if (w, h) in ((640, 480), (320, 240)):        # the whole warning is shown, nothing cut off
                self.assertEqual(" ".join(" ".join(lines).split()), " ".join(app.dialog.text.split()),
                                 "%s %dx%d" % (label, w, h))
            if (w, h) == (640, 480):                      # v0.8.2: a big Pixelthe beside the text (was ~32 px)
                self.assertEqual(mode, "side", label)
                self.assertGreaterEqual(buddy.W * u, 96, "%s: Pixelthe at least 3x the old 32 px" % label)
            if (w, h) == (320, 240):                      # above the text, still 2-3x the old size
                self.assertEqual(mode, "stack", label)
                self.assertGreaterEqual(u, 2, label)
        return got

    def test_rk3326_popup_both_languages(self):
        for lang in ("en", "es"):
            app = self.open_usb(self.rk(), lang)
            self.press(app, A)
            d = app.dialog
            self.assertEqual(d.art["kind"], "scared")
            self.assertEqual(d.text, app.tr("tr.rk3326_cable_popup"))
            self.assertEqual(d.hints, [("A", "hint.continue"), ("B", "hint.back")])
            got = self.layouts(app, "rk3326 popup " + lang)
            self.assertEqual(got[(640, 480)], "side", "Pixelthe left, text right at 640x480")
            self.assertIn(got[(320, 240)], ("side", "stack", "text"))
            before = len([c for c in self.calls() if c.startswith("usb start")])
            self.press(app, B)
            self.assertIsNone(app.dialog)
            starts = [c for c in self.calls() if c.startswith("usb start")]
            self.assertEqual(len(starts), before, "B goes back without starting")
            self.press(app, A, A)
            starts = [c for c in self.calls() if c.startswith("usb start")]
            self.assertEqual(len(starts), before + 1)
            self.assertEqual(starts[-1], "usb start --role otg")

    def test_r36s_forced_host_popup(self):
        c = caps(host_only=True)
        c["caps"]["reply"] = dict(c["caps"]["reply"], board={"r36s": True, "rk3326_legacy": True})
        app = self.open_usb(c)
        self.press(app, A)
        self.assertEqual(app.dialog.art["kind"], "scared")
        self.assertTrue(app.dialog.text.startswith(app.tr("tr.r36s_cable_popup")))
        self.layouts(app, "r36s popup")
        self.press(app, A)
        self.assertEqual([c for c in self.calls() if c.startswith("usb start")][-1], "usb start --role transmit")

    def test_same_popup_on_every_console(self):
        app = self.open_usb(caps())
        self.press(app, A)
        self.assertEqual(app.dialog.text, app.tr("tr.usb_otg_warning_dialog"))
        self.assertEqual(app.dialog.art["kind"], "scared")
        self.layouts(app, "otg popup")

    def test_small_layouts_stack_or_shrink(self):
        app = self.open_usb(self.rk())
        self.press(app, A)
        for w, h in ((640, 480), (480, 320), (320, 240)):
            L = layout_for(app.i18n, w, h)
            mode, u, lines = view.scared_layout(L, app.dialog.text)
            if mode == "side":
                self.assertLessEqual((buddy.W + 6) * u, L.content_w // 2, "Pixelthe never takes most of the width")
            self.assertTrue(lines)


class StatusPixelthe(UITestCase):
    """Pixelthe greets on the Status screen while there is no link; the link drawing takes over otherwise."""

    def test_hello_when_idle_link_drawing_otherwise(self):
        from ui.screens import StatusScreen
        for lang, word in (("en", "Hi, I'm Pixelthe!"), ("es", "¡Hola, soy Pixelthe!")):
            self.scenario({})
            app = self.make_app(lang=lang)
            app.push(StatusScreen())
            self.pump(app)
            sc = app.screen.scene(app)
            self.assertEqual((sc["kind"], sc["mode"]), ("buddy", "happy"))
            self.assertTrue(sc["label"].startswith(word))
            for w, h in RESOLUTIONS:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                with mock.patch.object(buddy, "draw", wraps=buddy.draw) as m:
                    view.draw(app, c, L)
                check_canvas(self, c, L, "status pixelthe %dx%d" % (w, h))
                if w >= 640:
                    self.assertEqual(m.call_count, 1, "%dx%d" % (w, h))
            app.status = dict(app.status, state="connected", transport="usb")
            self.assertEqual(app.screen.scene(app)["kind"], "status")


class ScaredFace(unittest.TestCase):
    def ops(self, t):
        c = RecordCanvas(200, 200)
        buddy.draw(c, 100, 10, (buddy.H + 3) * 4, 4, t, "scared")
        return c.ops

    def test_face_and_drop(self):
        self.assertIn("scared", buddy.FACES)
        self.assertEqual(len(buddy.FACES["scared"]), 8)
        colors = {o[5] for o in self.ops(0.0)}
        self.assertIn(buddy.DROP, colors, "sweat drop")

    def test_animates_with_time_and_never_jumps(self):
        a, b, c = self.ops(0.0), self.ops(1 / 14.0), self.ops(0.45)
        self.assertNotEqual(a, b, "shiver")
        self.assertNotEqual(a, c, "drop slides")
        tops = {min(o[2] for o in ops if o[5] == buddy.BODY) for ops in (a, b, c)}
        self.assertEqual(len(tops), 1, "no jump while scared")


if __name__ == "__main__":
    unittest.main()
