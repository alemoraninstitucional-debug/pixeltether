"""Button identity: east-A / south-A layouts, raw joystick, calibration, START, footer labels."""
import json
import os
import unittest

from test_ui_common import UITestCase

from ui import input as inp
from ui import pad as padmod
from ui import pad_db, view
from ui.layout import Layout
from ui.render import RecordCanvas
from ui.runner import layout_for

A, B = inp.ACCEPT, inp.BACK
CTRL, RAW = 7, 8       # SDL instance ids used by the tests
GUID_EAST = "03000000aaaa0000bbbb000000000000"


def press(m, kind, n, which=None, now=0):
    out = m.feed((kind, n, True), now, which)
    m.feed((kind, n, False), now, which)
    return out


def calibrate(m, accept, back, which=CTRL):
    """Drive a calibration through the mapper like the Controls screen does. Returns pad controls."""
    pad = m.pad
    pad.capturing = True
    assert press(m, accept[0], accept[1], which) == [inp.CAPTURE]
    cap_a = dict(pad.last_capture)
    assert press(m, back[0], back[1], which) == [inp.CAPTURE]
    cap_b = dict(pad.last_capture)
    pad.capturing = False
    return pad.make_controls(cap_a, cap_b)


class Layouts(unittest.TestCase):
    def mapper(self, controls=None, ctype=0):
        pad = padmod.Pad(controls)
        pad.devices = {CTRL: {"guid": GUID_EAST, "name": "Pad", "controller": True, "type": ctype},
                       RAW: {"guid": "raw", "name": "Raw", "controller": False, "type": 0}}
        return inp.InputMapper(swap_ab=False, pad=pad)

    def test_south_a_layout_default(self):
        """Xbox-style pad: SDL A (south) accepts, SDL B (east) goes back."""
        m = self.mapper()
        self.assertEqual(press(m, "cbutton", inp.C_A, CTRL), [A])
        self.assertEqual(press(m, "cbutton", inp.C_B, CTRL), [B])
        self.assertEqual(press(m, "cbutton", inp.C_X, CTRL), [inp.STOP])

    def test_east_a_layout_calibrated(self):
        """Nintendo-style pad whose mapping is wrong: the user presses the physical A (east,
        SDL id 1) for ACCEPT and the physical B (south, id 0) for BACK."""
        m = self.mapper()
        controls = calibrate(m, ("cbutton", 1), ("cbutton", 0))
        m.pad.load(controls)
        self.assertEqual(press(m, "cbutton", 1, CTRL), [A])
        self.assertEqual(press(m, "cbutton", 0, CTRL), [B])
        self.assertEqual(press(m, "cbutton", 2, CTRL), [inp.STOP])

    def test_xbox_layout_calibrated_to_other_buttons(self):
        m = self.mapper()
        m.pad.load(calibrate(m, ("cbutton", 0), ("cbutton", 2)))      # south accepts, west backs
        self.assertEqual(press(m, "cbutton", 0, CTRL), [A])
        self.assertEqual(press(m, "cbutton", 2, CTRL), [B])
        self.assertEqual(press(m, "cbutton", 1, CTRL), [])             # old default B is nothing now

    def test_raw_joystick_default_and_calibrated(self):
        m = self.mapper()
        self.assertEqual(press(m, "jbutton", 0, RAW), [A])
        self.assertEqual(press(m, "jbutton", 1, RAW), [B])
        m.pad.load(calibrate(m, ("jbutton", 3), ("jbutton", 2), RAW))
        self.assertEqual(m.pad.bindings["a"], {"kind": "j", "id": 3})
        self.assertEqual(press(m, "jbutton", 3, RAW), [A])
        self.assertEqual(press(m, "jbutton", 2, RAW), [B])
        self.assertEqual(press(m, "jbutton", 0, RAW), [])

    def test_raw_events_of_a_game_controller_are_ignored(self):
        """An opened controller also sends raw joystick events: they must not act twice."""
        m = self.mapper()
        self.assertEqual(press(m, "jbutton", 0, CTRL), [])
        self.assertEqual(press(m, "jbutton", 1, CTRL), [])
        self.assertEqual(m.feed(("jhat", 1), 0, CTRL), [])
        self.assertEqual(m.feed(("jaxis", 1, 30000), 0, CTRL), [])
        self.assertEqual(m.feed(("caxis", 1, 30000), 0, CTRL), [inp.DOWN])

    def test_select_calibration_needs_face_buttons_only(self):
        m = self.mapper()
        m.pad.capturing = True
        self.assertEqual(press(m, "cbutton", inp.C_START, CTRL), [A])      # START accepts, never captured
        self.assertEqual(press(m, "cbutton", 11, CTRL), [inp.UP])          # D-pad still navigates
        self.assertEqual(press(m, "jbutton", 7, RAW), [A])                 # raw START


class StartAndExit(Layouts):
    def test_start_accepts_with_any_calibration(self):
        m = self.mapper()
        m.pad.load(calibrate(m, ("cbutton", 3), ("cbutton", 2)))
        self.assertEqual(press(m, "cbutton", inp.C_START, CTRL), [A])
        self.assertEqual(press(m, "jbutton", 9, RAW), [A])

    def test_select_start_still_exit_combo(self):
        m = self.mapper()
        m.pad.load(calibrate(m, ("cbutton", 3), ("cbutton", 2)))
        m.feed(("cbutton", inp.C_BACK, True), 0, CTRL)
        self.assertEqual(m.feed(("cbutton", inp.C_START, True), 0, CTRL), [inp.EXIT_COMBO])

    def test_calibration_of_another_device_does_not_apply(self):
        m = self.mapper()
        controls = calibrate(m, ("cbutton", 1), ("cbutton", 0))
        controls["guid"] = "someotherdevice"
        m.pad.load(controls)
        self.assertEqual(press(m, "cbutton", inp.C_A, CTRL), [A])      # defaults again
        self.assertEqual(press(m, "cbutton", inp.C_B, CTRL), [B])


class Calibration(UITestCase):
    def settings_file(self):
        with open(os.path.join(self.conf, "settings.json")) as f:
            return json.load(f)

    def test_screen_flow_persists_and_reloads(self):
        app = self.make_app()
        app.pad.devices = {CTRL: {"guid": GUID_EAST, "name": "RG Pad", "controller": True, "type": 0}}
        m = inp.InputMapper(swap_ab=False, pad=app.pad)
        app.start_controls(first_run=True)
        self.assertEqual(app.screen.__class__.__name__, "ControlsScreen")
        self.assertTrue(app.pad.capturing)
        self.assertEqual(app.screen.rows(app)[0].text, "Press the button you want to use to ACCEPT.")
        for ev in (("cbutton", 1, True), ("cbutton", 1, False)):
            for act in m.feed(ev, 0, CTRL):
                app.handle(act)
        self.assertEqual(app.screen.step, "back")
        for ev in (("cbutton", 1, True), ("cbutton", 1, False)):        # same button again: refused
            for act in m.feed(ev, 0, CTRL):
                app.handle(act)
        self.assertEqual(app.screen.step, "back")
        self.assertTrue(app.screen.same)
        for ev in (("cbutton", 0, True), ("cbutton", 0, False)):
            for act in m.feed(ev, 0, CTRL):
                app.handle(act)
        self.assertEqual(app.screen.step, "done")
        self.assertFalse(app.pad.capturing)
        saved = self.settings_file()["controls"]
        self.assertEqual(saved, {"mode": "custom", "accept": {"kind": "c", "id": 1},
                                 "back": {"kind": "c", "id": 0}, "guid": GUID_EAST, "name": "RG Pad"})
        self.assertEqual(self.settings_file()["language"], "en")
        # "restart": a new app + pad read the saved buttons
        app2 = self.make_app()
        self.assertTrue(app2.pad.calibrated)
        m2 = inp.InputMapper(swap_ab=False, pad=app2.pad)
        self.assertEqual(press(m2, "cbutton", 1), [A])
        self.assertEqual(press(m2, "cbutton", 0), [B])
        # the done row closes the screen with the NEW accept button
        app.handle(A)
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")

    def test_start_uses_defaults_and_is_remembered(self):
        app = self.make_app()
        app.start_controls(first_run=True)
        app.handle(A)                                  # START / keyboard Enter = "use default buttons"
        self.assertEqual(self.settings_file()["controls"], {"mode": "default"})
        self.assertFalse(app.pad.calibrated)
        self.assertFalse(app.pad.capturing)
        self.assertEqual(self.make_app().settings.controls, {"mode": "default"})

    def test_back_cancels_without_saving(self):
        app = self.make_app()
        app.start_controls()
        app.handle(B)
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")
        self.assertFalse(app.pad.capturing)
        self.assertIsNone(app.settings.controls)

    def test_reachable_from_status_and_diagnostics(self):
        app = self.make_app()
        self.goto(app, "controls")
        self.assertEqual(app.screen.__class__.__name__, "ControlsScreen")
        self.assertTrue(app.pad.capturing)
        app.handle(B)                                    # back to the submenu
        self.assertEqual(app.screen.__class__.__name__, "ToolsMenu")

    def test_no_first_run_prompt_and_language_has_no_controls_row(self):
        app = self.make_app()
        self.assertEqual(app.screen.__class__.__name__, "MainMenu")
        self.assertIsNone(app.settings.controls)
        self.goto(app, "language")
        self.assertEqual([r.id for r in app.screen.rows(app)], ["en", "es"])

    def test_select_cancels_calibration_when_buttons_are_being_captured(self):
        pad = padmod.Pad()
        pad.capturing = True
        m = inp.InputMapper(swap_ab=False, pad=pad)
        self.assertEqual(m.feed(("cbutton", inp.C_BACK, True), 0), [B])
        self.assertEqual(m.feed(("cbutton", inp.C_BACK, False), 0), [])
        pad.capturing = False
        self.assertEqual(m.feed(("cbutton", inp.C_BACK, True), 0), [])

    def test_corrupt_saved_controls_ignored(self):
        os.makedirs(self.conf)
        for junk in ({"mode": "custom"}, {"mode": "custom", "accept": {"kind": "c", "id": 1},
                                          "back": {"kind": "c", "id": 1}}, {"mode": "x"}, "oops"):
            with open(os.path.join(self.conf, "settings.json"), "w") as f:
                json.dump({"language": "en", "controls": junk}, f)
            app = self.make_app()
            self.assertFalse(app.pad.calibrated, junk)


class Labels(UITestCase):
    def tr(self, app):
        return app.tr

    def test_default_labels_a_b(self):
        app = self.make_app()
        self.assertEqual(view.hint_text(app, [("A", "hint.select"), ("B", "hint.back")], 40),
                         "A Select  B Back")

    def test_printed_label_when_layout_known_else_position(self):
        pad = padmod.Pad({"mode": "custom", "accept": {"kind": "c", "id": 1}, "back": {"kind": "c", "id": 3}})
        app = self.make_app()
        pad.devices = {1: {"guid": "g", "name": "x", "controller": True, "type": 5}}     # east-A family
        self.assertEqual((pad.label("A", app.tr), pad.label("B", app.tr)), ("B", "Y"))
        os.environ["SDL_GAMECONTROLLER_USE_BUTTON_LABELS"] = "0"                      # ids are positional
        self.assertEqual((pad.label("A", app.tr), pad.label("B", app.tr)), ("A", "X"))
        del os.environ["SDL_GAMECONTROLLER_USE_BUTTON_LABELS"]
        pad.devices = {1: {"guid": "g", "name": "x", "controller": True, "type": 1}}     # south-A family
        self.assertEqual((pad.label("A", app.tr), pad.label("B", app.tr)), ("B", "Y"))
        pad.devices = {1: {"guid": "g", "name": "x", "controller": True, "type": 0}}     # unknown
        self.assertEqual((pad.label("A", app.tr), pad.label("B", app.tr)), ("Right", "Top"))
        es = self.make_app(lang="es")
        self.assertEqual(pad.label("A", es.tr), "Der.")

    def test_raw_calibrated_label(self):
        pad = padmod.Pad({"mode": "custom", "accept": {"kind": "j", "id": 4}, "back": {"kind": "j", "id": 5}})
        self.assertEqual(pad.label("A", self.make_app().tr), "Btn4")

    def test_footer_is_one_text_op_with_calibrated_labels(self):
        app = self.make_app()
        app.pad.load({"mode": "custom", "accept": {"kind": "c", "id": 1}, "back": {"kind": "c", "id": 0}})
        app.pad.devices = {1: {"guid": "g", "name": "x", "controller": True, "type": 0}}
        for w, h in ((320, 240), (640, 480), (1280, 720)):
            L = layout_for(app.i18n, w, h)
            c = RecordCanvas(w, h)
            view.draw(app, c, L)
            footer = [t for t in c.texts() if t[2] >= L.footer_y]
            self.assertEqual(len(footer), 1)
            self.assertTrue(footer[0][3].startswith("Right Select"), footer[0][3])


class RawNavigationFallback(unittest.TestCase):
    HANDHELD = "a:b0,b:b1,x:b2,y:b3,back:b4,start:b6,guid:x,name:Pad,"

    def mapper(self, mapping):
        pad = padmod.Pad()
        pad.devices = {CTRL: {"guid": "g", "name": "Pad", "controller": True, "type": 0,
                              "dpad": padmod.mapping_has(mapping, ("dpup", "dpdown", "dpleft", "dpright")),
                              "stick": padmod.mapping_has(mapping, ("leftx", "lefty"))}}
        return inp.InputMapper(swap_ab=False, pad=pad)

    def test_mapping_has(self):
        self.assertTrue(padmod.mapping_has(None, ("dpup",)))
        self.assertFalse(padmod.mapping_has(self.HANDHELD, ("dpup", "dpdown")))
        self.assertTrue(padmod.mapping_has(self.HANDHELD + "dpup:h0.1,dpdown:h0.4,", ("dpup", "dpdown")))

    def test_mapping_without_dpad_and_stick_uses_raw_hat_and_axis(self):
        m = self.mapper(self.HANDHELD)
        self.assertEqual(m.feed(("jhat", 4), 0, CTRL), [inp.DOWN])
        self.assertEqual(m.feed(("jhat", 0), 0, CTRL), [])
        self.assertEqual(m.feed(("jaxis", 0, 30000), 0, CTRL), [inp.RIGHT])
        self.assertEqual(press(m, "jbutton", 0, CTRL), [])             # raw buttons never
        self.assertEqual(press(m, "cbutton", inp.C_A, CTRL), [A])

    def test_mapping_with_dpad_and_stick_ignores_raw_hat_and_axis(self):
        m = self.mapper(self.HANDHELD + "dpup:h0.1,dpdown:h0.4,dpleft:h0.8,dpright:h0.2,leftx:a0,lefty:a1,")
        self.assertEqual(m.feed(("jhat", 4), 0, CTRL), [])
        self.assertEqual(m.feed(("jaxis", 1, 30000), 0, CTRL), [])
        self.assertEqual(m.feed(("cbutton", 12, True), 0, CTRL), [inp.DOWN])    # no double move
        self.assertEqual(m.feed(("caxis", 0, -30000), 0, CTRL), [inp.LEFT])

    def test_dpad_only_missing(self):
        m = self.mapper(self.HANDHELD + "leftx:a0,lefty:a1,")
        self.assertEqual(m.feed(("jhat", 1), 0, CTRL), [inp.UP])
        self.assertEqual(m.feed(("jaxis", 1, 30000), 0, CTRL), [])


class DbDiscovery(unittest.TestCase):
    def test_find_db_prefers_controlfolder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "gamecontrollerdb.txt"), "w").close()
            self.assertEqual(pad_db.find_db({"controlfolder": d, "HOME": d}, candidates=()),
                             os.path.join(d, "gamecontrollerdb.txt"))
            self.assertIsNone(pad_db.find_db({"HOME": d}, candidates=("/nonexistent/x",)))


if __name__ == "__main__":
    unittest.main()
