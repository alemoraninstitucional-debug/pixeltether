"""In-app updater, UI side: automatic quiet check at launch, manual check (Status & diagnostics), the offer with
the bouncing console, the install screen (progress, success jump, restart exit code), the first start after
an update, and the drawing of the buddy at every layout."""
import json
import os
import unittest

from test_ui_common import UITestCase

from ui import buddy, update, view
from ui.log import app_version as ptlog_version
from ui import input as inp
from ui.backend import Result
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import CoresActionScreen, StatusScreen, ToolsMenu, UpdateScreen

A, B = inp.ACCEPT, inp.BACK
NEW = {"current": "0.8.0", "latest": "0.8.1", "tag": "v0.8.1", "date": "2026-12-20", "update": True,
       "variant": "portmaster", "build_id": "0.8.0+0123456789ab"}
SAME = dict(NEW, latest="0.8.0", tag="v0.8.0", update=False)
RESOLUTIONS = [(320, 240), (480, 320), (640, 480), (720, 720), (1280, 720)]


class FakeBackend(object):
    def __init__(self, res):
        self.res = res
        self.calls = []

    def call(self, args, timeout):
        self.calls.append((list(args), timeout))
        return self.res


class Base(UITestCase):
    def pump(self, app, timeout=10.0):
        self.assertTrue(app.worker.wait_idle(timeout), "backend jobs did not finish")
        app.tick()

    def press(self, app, *actions):
        for a in actions:
            app.handle(a)
            self.pump(app)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [ln.strip() for ln in f if ln.strip() and ln.strip() not in ("wifi state", "usb power", "cores info", "board",
                                                                         "cores tidy", "cores census", "cores check", "wifi band")]

    def open_tools_update(self, app):
        app.screen.sel_id = "tools"
        self.press(app, A)
        self.assertIsInstance(app.screen, ToolsMenu)
        app.screen.sel_id = "update"
        self.press(app, A)

    def auto(self, app, res):
        be = FakeBackend(res)
        t = update.auto_check(app, backend=be)
        t.join(5)
        app.tick()
        return be


class Entries(Base):
    def test_status_and_diagnostics_has_check_for_update(self):
        app = self.make_app()
        app.screen.sel_id = "tools"
        self.press(app, A)
        rows = {r.id: r.text for r in app.screen.rows(app)}
        self.assertEqual(rows.get("update"), "Check for update")
        es = self.make_app(lang="es")
        es.push(ToolsMenu())
        self.assertIn("Buscar actualización", [r.text for r in es.screen.rows(es)])

    def test_connection_status_shows_full_version_and_the_entry(self):
        app = self.make_app()
        app.push(StatusScreen())
        rows = app.screen.rows(app)
        self.assertTrue(any(r.label == "Version" and r.text.startswith(ptlog_version()) for r in rows),
                        [(r.label, r.text) for r in rows])
        self.assertIn("update", [r.id for r in app.screen.rows(app)])


class ManualCheck(Base):
    def test_up_to_date_is_always_answered(self):
        self.scenario({"update check": {"reply": SAME}})
        app = self.make_app()
        self.open_tools_update(app)
        self.assertEqual(app.dialog.text, "You are up to date (0.8.0).")
        self.assertEqual(self.calls(), ["update check"])

    def test_offline_gives_a_clear_message(self):
        self.scenario({"update check": {"exit": 1, "reply": {"error": "msg.update_offline", "detail": "no route"}}})
        app = self.make_app(lang="es")
        self.open_tools_update(app)
        self.assertIn("Sin conexión a internet", app.dialog.text)

    def test_newer_version_is_offered_with_the_buddy(self):
        self.scenario({"update check": {"reply": NEW}})
        app = self.make_app()
        self.open_tools_update(app)
        self.assertEqual(app.dialog.text, "New version 0.8.1 available (2026-12-20). Update?")
        self.assertEqual(app.dialog.art["kind"], "buddy")
        self.assertTrue(app.dialog.yes_no)

    def test_later_declines_without_calls(self):
        self.scenario({"update check": {"reply": NEW}})
        app = self.make_app()
        self.open_tools_update(app)
        self.press(app, B)
        self.assertIsNone(app.dialog)
        self.assertIn("0.8.1", app.update_declined)
        self.assertEqual(self.calls(), ["update check"])


class AutoCheck(Base):
    def test_quiet_when_offline_or_up_to_date(self):
        app = self.make_app()
        be = self.auto(app, Result(False, error="msg.update_offline", detail="no route"))
        self.assertEqual(be.calls[0][0], ["update", "check", "--quick"])
        self.assertLessEqual(be.calls[0][1], 30)          # own thread; slow handheld Wi-Fi needs more than 8 s
        self.assertIsNone(app.dialog)
        app2 = self.make_app()
        self.auto(app2, Result(True, SAME))
        self.assertIsNone(app2.dialog)

    def test_offers_once_per_launch(self):
        app = self.make_app()
        be = self.auto(app, Result(True, NEW))
        self.assertIn("0.8.1", app.dialog.text)
        self.press(app, B)                                  # later
        self.assertIsNone(update.auto_check(app, backend=be))   # one automatic check per launch
        app.update_auto_result = Result(True, NEW)          # even a late duplicate result is not shown again
        app.tick()
        self.assertIsNone(app.dialog)
        self.assertEqual(len(be.calls), 1)

    def test_waits_until_no_other_dialog_is_open(self):
        app = self.make_app()
        app.info("something else")
        self.auto(app, Result(True, NEW))
        self.assertEqual(app.dialog.text, "something else")
        self.press(app, A)
        app.tick()
        self.assertIn("0.8.1", app.dialog.text)

    def test_never_runs_in_the_job_queue(self):
        app = self.make_app()
        self.auto(app, Result(True, SAME))
        self.assertEqual(self.calls(), [])                  # nothing went through the (serial) worker


class Install(Base):
    def offer(self, app, data=NEW):
        update.offer(app, data)

    def test_success_jumps_then_restarts_with_exit_77(self):
        self.scenario({"update apply": {"reply": {"installed": True, "from": "0.8.0", "to": "0.8.1",
                                                  "verified": "size, zip CRC", "cores_changed": False}}})
        app = self.make_app()
        self.offer(app)
        app.handle(A)
        self.assertIsInstance(app.screen, UpdateScreen)
        self.assertEqual(app.screen.scene(app)["mode"], "working")
        self.pump(app)
        scr = app.screen
        self.assertEqual(scr.state, "success")
        self.assertEqual(scr.scene(app)["mode"], "success")
        self.assertEqual(scr.label(app), "Updated to 0.8.1!")
        self.assertFalse(app.quit)
        self.clock.advance(UpdateScreen.SUCCESS_SECONDS + 0.1)
        app.tick()
        self.assertEqual(app.exit_code, update.RESTART_EXIT)
        self.assertIn("restarts", app.exit_text)
        self.clock.advance(2.0)
        app.tick()
        self.assertTrue(app.quit)

    def test_failure_leaves_the_screen_and_says_nothing_changed(self):
        self.scenario({"update apply": {"exit": 1, "reply": {"error": "msg.update_bad_package", "detail": "crc"}}})
        app = self.make_app()
        self.offer(app)
        self.press(app, A)
        self.assertNotIsInstance(app.screen, UpdateScreen)
        self.assertIn("failed its checks", app.dialog.text)
        self.assertIn("not changed", app.dialog.text)
        self.assertEqual(app.exit_code, 0)

    def test_progress_file_drives_the_bar(self):
        app = self.make_app()
        scr = UpdateScreen()
        scr.t0 = app.now()
        with open(update.progress_path(), "w") as f:
            json.dump({"phase": "download", "done": 300, "total": 1200}, f)
        scr.on_tick(app)
        self.assertAlmostEqual(scr.progress, 0.25)
        self.assertEqual(scr.label(app), "Downloading... 25%")
        os.remove(update.progress_path())

    def test_b_does_not_interrupt_the_install(self):
        app = self.make_app()
        scr = UpdateScreen()
        app.stack.append(scr)
        scr.on_back(app)
        self.assertIs(app.screen, scr)

    def test_not_while_linked(self):
        self.set_status(state="connected", transport="wifi-direct", daemon_pid=os.getpid())
        app = self.make_app()
        app.refresh_status()
        update.start_apply(app)
        self.assertEqual(app.dialog.text, "Disconnect the link first, then update.")


class AfterUpdate(Base):
    def write_flag(self, cores):
        os.makedirs(self.conf, exist_ok=True)
        with open(os.path.join(self.conf, update.FLAG), "w") as f:
            json.dump({"from": "0.8.0", "to": "0.8.1", "cores_changed": cores}, f)

    def test_new_cores_are_offered_never_installed(self):
        self.write_flag(True)
        app = self.make_app()
        app.tick()
        self.assertIn("new link cores", app.dialog.text)
        self.assertEqual(self.calls(), [])                  # nothing installed by itself
        app.handle(A)
        self.assertIsInstance(app.screen, CoresActionScreen)
        self.assertFalse(os.path.exists(os.path.join(self.conf, update.FLAG)))

    def test_same_cores_just_say_updated(self):
        self.write_flag(False)
        app = self.make_app()
        app.tick()
        self.assertEqual(app.dialog.text, "PixelTether was updated to 0.8.1.")


class Drawing(Base):
    def frame(self, app, w, h):
        c = RecordCanvas(w, h)
        view.draw(app, c, layout_for(app.i18n, w, h))
        return c

    def test_offer_dialog_renders_and_animates(self):
        app = self.make_app()
        update.offer(app, NEW)
        body = buddy.COLORS["B"]
        for w, h in RESOLUTIONS:
            c1 = self.frame(app, w, h)
            texts = " ".join(o[3] for o in c1.texts())
            self.assertIn("0.8.1", texts, (w, h))
            for x0, y0, x1, y1, s in c1.text_boxes():          # readable: every text inside the screen
                self.assertTrue(0 <= x0 and x1 <= w and 0 <= y0 and y1 <= h, (w, h, s))
            sprite = [o for o in c1.ops if o[0] == "rect" and o[5] == body]
            if w >= 480:
                self.assertTrue(sprite, (w, h))
                top_text = min(b[1] for b in c1.text_boxes() if "0.8.1" in b[4] or "New" in b[4])
                self.assertLessEqual(max(o[2] + o[4] for o in sprite), top_text, (w, h))   # console above text
            self.clock.advance(0.35)
            c2 = self.frame(app, w, h)
            self.assertNotEqual([o for o in c1.ops if o[0] == "rect"], [o for o in c2.ops if o[0] == "rect"],
                                "animation did not advance at %dx%d" % (w, h))

    def test_install_screen_draws_buddy_and_bar(self):
        app = self.make_app()
        scr = UpdateScreen()
        scr.t0 = app.now()
        scr.progress = 0.5
        app.stack.append(scr)
        c = self.frame(app, 640, 480)
        self.assertTrue([o for o in c.ops if o[0] == "rect" and o[5] == buddy.BAR_FG])
        self.assertTrue([o for o in c.ops if o[0] == "rect" and o[5] == buddy.COLORS["B"]])

    def test_motion_is_time_based(self):
        h0, sx0, sy0 = buddy.motion(0.0, "happy")
        hm, _, _ = buddy.motion(buddy.MOTION["happy"][0] * 0.36, "happy")
        self.assertEqual(h0, 0.0)
        self.assertGreater(hm, 0.9)                          # top of the jump
        _, sxl, syl = buddy.motion(buddy.MOTION["happy"][0] * 0.86, "happy")
        self.assertGreater(sxl, 1.1)                         # squash on landing
        self.assertLess(syl, 0.9)
        period = buddy.MOTION["happy"][0]
        self.assertTrue(1.0 <= period <= 1.5)
        for a, b in zip(buddy.motion(0.2, "happy"), buddy.motion(0.2 + period, "happy")):
            self.assertAlmostEqual(a, b, places=6)
        self.assertGreater(buddy.MOTION["success"][1], buddy.MOTION["happy"][1])     # extra-high happy jump

    def test_shadow_shrinks_in_the_air(self):
        def shadow_w(t):
            c = RecordCanvas(640, 480)
            buddy.draw(c, 320, 0, 200, 4, t, "happy")
            return max(o[3] for o in c.ops if o[5] == buddy.SHADOW)
        period = buddy.MOTION["happy"][0]
        self.assertLess(shadow_w(period * 0.36), shadow_w(0.0))


if __name__ == "__main__":
    unittest.main()
