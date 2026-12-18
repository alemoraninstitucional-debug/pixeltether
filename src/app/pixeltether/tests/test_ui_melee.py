"""Melee in the console app: the patch manager screen (Install and update cores), the pre-launch menu, its choices,
presets, stick maths, countdown, the env file, and the layout of every Melee screen at every size in both languages."""
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

from test_ui_common import APP, UITestCase
from test_ui_layout import RESOLUTIONS, check_canvas

from ui import input as inp
from ui import melee_menu as mm
from ui import melee_screens as ms
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for

A, B, UP, DOWN, LEFT, RIGHT = inp.ACCEPT, inp.BACK, inp.UP, inp.DOWN, inp.LEFT, inp.RIGHT


class FakeSettings(object):
    def __init__(self, data=None):
        self.data = data if data is not None else {}
        self.saved = 0

    def save(self):
        self.saved += 1
        return True


class FixedRng(object):
    def randint(self, a, b):
        return 4242


class Choices(unittest.TestCase):
    def test_defaults(self):
        c = mm.clean_choices(None)
        self.assertEqual(c, {"screen": "original", "mode": "solo", "perf": "auto", "show_fps": False, "rumble": True,
                             "volume_music": 100, "volume_sfx": 100, "delay": "auto"})
        k = mm.clean_controls(None)
        self.assertEqual((k["preset"], k["deadzone"], k["range"], k["dpad_stick"], k["cstick"], k["trigger"]),
                         ("gamecube", 10, 100, False, "right", "full"))

    def test_garbage_is_cleaned(self):
        c = mm.clean_choices({"screen": "x", "mode": 7, "perf": None, "volume_music": 900, "volume_sfx": "abc",
                              "delay": 99, "show_fps": 1})
        self.assertEqual((c["screen"], c["mode"], c["perf"], c["volume_music"], c["volume_sfx"], c["delay"]),
                         ("original", "solo", "auto", 100, 100, "auto"))
        self.assertIs(c["show_fps"], True)
        k = mm.clean_controls({"deadzone": 99, "range": 1, "threshold": 500, "preset": "custom", "map": {"A": "A"}})
        self.assertEqual((k["deadzone"], k["range"], k["threshold"], k["preset"]), (30, 50, 95, "gamecube"))

    def test_preset_maps_are_complete_and_valid(self):
        for name, m in mm.PRESET_MAPS.items():
            self.assertEqual(set(m), set(mm.GC_BUTTONS), name)
            self.assertTrue(all(v in mm.SOURCES for v in m.values()), name)
        self.assertEqual(mm.PRESET_MAPS["swapped"]["A"], "B")
        self.assertEqual(mm.PRESET_MAPS["jump"]["X"], "R1")

    def test_store_persists_and_keeps_controls_per_model(self):
        s = FakeSettings()
        a = mm.Store(s, "RG351")
        a.set("screen", "adaptive")
        a.set_control("deadzone", 22)
        a.set_map(dict(mm.PRESET_MAPS["swapped"]))
        b = mm.Store(s, "RG35XX")
        self.assertEqual(b.choices["screen"], "adaptive")          # general choices are shared
        self.assertEqual((b.controls["deadzone"], b.controls["preset"]), (10, "gamecube"))   # controls are per model
        self.assertEqual((a.controls["deadzone"], a.controls["preset"]), (22, "custom"))
        again = mm.Store(s, "RG351")
        self.assertEqual((again.controls["deadzone"], again.pad_map()["A"]), (22, "B"))
        self.assertGreaterEqual(s.saved, 3)
        json.dumps(s.data)

    def test_model_from_env(self):
        os.environ["PT_MELEE_MODEL"] = "Test Pad 1"
        self.addCleanup(os.environ.pop, "PT_MELEE_MODEL", None)
        self.assertEqual(mm.console_model(), "Test Pad 1")


class LinkChoices(unittest.TestCase):
    def test_options_by_link_state(self):
        o = mm.link_options({"state": "idle"})
        self.assertEqual((o["solo"][0], o["link"], o["room"]), (True, (False, "melee.why_no_link"), (False, "melee.why_no_room")))
        o = mm.link_options({"state": "connected", "peer_kind": "console"})
        self.assertEqual((o["link"][0], o["room"]), (True, (False, "melee.why_console")))
        o = mm.link_options({"state": "connected", "peer_kind": "android_host"})
        self.assertEqual((o["link"], o["room"][0]), ((False, "melee.why_phone"), True))
        self.assertEqual(mm.link_options(None)["link"][0], False)

    def test_remembered_mode_falls_back_to_solo(self):
        none = mm.link_options({"state": "idle"})
        self.assertEqual(mm.effective_mode("link", none), "solo")
        self.assertEqual(mm.effective_mode("room", none), "solo")
        up = mm.link_options({"state": "connected"})
        self.assertEqual(mm.effective_mode("link", up), "link")
        self.assertEqual(mm.effective_mode("room", up), "solo")

    def test_auto_delay_from_round_trip(self):
        self.assertEqual(mm.auto_delay({}), 2)
        self.assertEqual(mm.auto_delay({"rtt_ms": 3.0, "jitter_ms": 0.5}), 2)
        self.assertEqual(mm.auto_delay({"rtt_ms": 60.0, "jitter_ms": 5.0}), 4)
        self.assertEqual(mm.auto_delay({"rtt_ms": 900.0}), 8)

    def test_session_hook_adds_nothing_yet(self):
        self.assertEqual(mm.link_session_env({"state": "connected"}, "guest"), {})


class EnvFile(unittest.TestCase):
    HOST = {"state": "connected", "role": "host", "peer_ip": "192.168.77.2", "rtt_ms": 6.0, "jitter_ms": 1.0,
            "peer_kind": "console"}
    GUEST = dict(HOST, role="guest", peer_ip="192.168.77.1")
    PHONE = {"state": "connected", "role": "guest", "peer_ip": "192.168.43.1", "peer_kind": "android_host"}

    def env(self, status=None, **kw):
        ch = mm.clean_choices(kw.pop("choices", {}))
        ctl = mm.clean_controls(kw.pop("controls", {}))
        return mm.build_env(ch, ctl, status, rng=FixedRng())

    def test_solo_has_exactly_the_documented_names(self):
        e = self.env()
        self.assertEqual(set(e), {"PT_MELEE_MODE", "PT_MELEE_SCREEN", "PT_MELEE_PERF", "PT_MELEE_DEADZONE",
                                  "PT_MELEE_STICK_RANGE", "PT_MELEE_DPAD_STICK", "PT_MELEE_CSTICK", "PT_MELEE_TRIGGER",
                                  "PT_MELEE_TRIGGER_THRESHOLD", "PT_MELEE_MAP", "PT_MELEE_RUMBLE", "PT_MELEE_SHOW_FPS",
                                  "PT_MELEE_VOLUME_MUSIC", "PT_MELEE_VOLUME_SFX", "PT_MELEE_BACK"})
        self.assertEqual((e["PT_MELEE_MODE"], e["PT_MELEE_SCREEN"], e["PT_MELEE_PERF"]), ("solo", "original", "auto"))
        self.assertEqual((e["PT_MELEE_DEADZONE"], e["PT_MELEE_STICK_RANGE"], e["PT_MELEE_DPAD_STICK"]), ("10", "1.00", "0"))
        self.assertEqual((e["PT_MELEE_RUMBLE"], e["PT_MELEE_SHOW_FPS"], e["PT_MELEE_BACK"]), ("1", "0", "0"))
        self.assertEqual(e["PT_MELEE_MAP"], "")                  # GameCube-like = Aurora's own table: nothing to remap
        self.assertFalse([k for k in e if k.startswith("MELEE_")])

    def test_choices_reach_the_env(self):
        e = self.env(choices={"screen": "adaptive", "perf": "performance", "show_fps": True, "rumble": False,
                              "volume_music": 40, "volume_sfx": 70},
                     controls={"deadzone": 18, "range": 85, "dpad_stick": True, "cstick": "buttons", "trigger": "light",
                               "threshold": 45, "preset": "swapped"})
        self.assertEqual((e["PT_MELEE_SCREEN"], e["PT_MELEE_PERF"], e["PT_MELEE_SHOW_FPS"], e["PT_MELEE_RUMBLE"]),
                         ("adaptive", "performance", "1", "0"))
        self.assertEqual((e["PT_MELEE_VOLUME_MUSIC"], e["PT_MELEE_VOLUME_SFX"]), ("40", "70"))
        self.assertEqual((e["PT_MELEE_DEADZONE"], e["PT_MELEE_STICK_RANGE"], e["PT_MELEE_DPAD_STICK"],
                          e["PT_MELEE_CSTICK"], e["PT_MELEE_TRIGGER"], e["PT_MELEE_TRIGGER_THRESHOLD"]),
                         ("18", "0.85", "1", "buttons", "light", "115"))
        self.assertEqual(e["PT_MELEE_MAP"], "B=A,A=B,Y=X,X=Y")

    def test_custom_map(self):
        m = dict(mm.PRESET_MAPS["gamecube"], A="L2", Z="R2")
        e = self.env(controls={"preset": "custom", "map": m})
        self.assertEqual(e["PT_MELEE_MAP"], "L=A,R=Z")         # IN=OUT in Aurora's GameCube names
        self.assertEqual(mm.game_map(mm.PRESET_MAPS["jump"]), "Z=X,X=Z")
        self.assertNotIn("L1", mm.SOURCES)                      # Aurora reports no GameCube button for L1/L3/R3

    def test_link_host(self):
        e = self.env(self.HOST, choices={"mode": "link"})
        # the port's own lobby (Z at character select) runs the 2-console session: no MELEE_ONLINE_* from here
        self.assertEqual(e["PT_MELEE_MODE"], "link")
        for k in ("MELEE_ONLINE_ROLE", "MELEE_ONLINE_PEER", "MELEE_ONLINE_PORT", "MELEE_ONLINE_DELAY", "MELEE_TEST_SEED"):
            self.assertNotIn(k, e)

    def test_link_guest_follows_the_host(self):
        e = self.env(self.GUEST, choices={"mode": "link", "delay": 5})
        self.assertEqual(e["PT_MELEE_MODE"], "link")
        self.assertNotIn("MELEE_ONLINE_ROLE", e)
        self.assertNotIn("MELEE_ONLINE_DELAY", e)
        self.assertNotIn("MELEE_TEST_SEED", e)

    def test_room(self):
        e = self.env(self.PHONE, choices={"mode": "room"})
        self.assertEqual((e["PT_MELEE_MODE"], e["MELEE_ONLINE_ROLE"]), ("room", "room"))
        self.assertNotIn("PT_MELEE_ROOM", e)                       # TODO hook room_address() returns None for now
        self.assertNotIn("MELEE_ONLINE_PEER", e)
        self.assertIn("MELEE_ONLINE_DELAY", e)
        with mock.patch.object(mm, "room_address", return_value="192.168.43.1:47775"):
            self.assertEqual(self.env(self.PHONE, choices={"mode": "room"})["PT_MELEE_ROOM"], "192.168.43.1:47775")
        self.assertNotIn("MELEE_TEST_SEED", e)

    def test_unavailable_mode_becomes_solo(self):
        e = self.env({"state": "idle"}, choices={"mode": "link"})
        self.assertEqual(e["PT_MELEE_MODE"], "solo")
        self.assertFalse([k for k in e if k.startswith("MELEE_")])
        e = self.env(self.PHONE, choices={"mode": "link"})         # the phone is a room, not a console
        self.assertEqual(e["PT_MELEE_MODE"], "solo")

    def test_render_drops_anything_that_could_inject_shell(self):
        txt = mm.render_env({"PT_MELEE_MODE": "solo", "PT_MELEE_X": "a'; rm -rf /; '", "bad name": "1",
                             "PT_MELEE_Y": "$(whoami)", "PT_MELEE_Z": "`id`", "PT_MELEE_MAP": "A=B,B=A"})
        self.assertEqual(txt.splitlines(), ["export PT_MELEE_MODE='solo'", "export PT_MELEE_MAP='A=B,B=A'"])

    @unittest.skipUnless(os.path.exists("/bin/sh"), "needs a shell")
    def test_file_is_sourced_by_a_real_shell(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "env")
            mm.write_env_file(p, self.env(self.HOST, choices={"mode": "link"}))
            out = subprocess.run(["sh", "-c", '. "%s"; echo "$PT_MELEE_MODE $MELEE_ONLINE_ROLE $PT_MELEE_MAP"' % p],
                                 capture_output=True, text=True).stdout.strip()
            self.assertEqual(out, "link", out)                   # lobby in the game, GameCube-like preset: empty map
            mm.write_back_file(p)
            out = subprocess.run(["sh", "-c", '. "%s"; echo "$PT_MELEE_BACK"' % p], capture_output=True, text=True).stdout
            self.assertEqual(out.strip(), "1")


class CountdownLogic(unittest.TestCase):
    def test_runs_eight_seconds_and_stops_on_input(self):
        c = mm.Countdown()
        self.assertEqual((c.left(0), c.done(0), c.running), (None, False, False))
        c.start(100.0)
        self.assertEqual((c.left(100.0), c.left(100.4), c.left(101.0), c.left(107.2)), (8, 8, 7, 1))
        self.assertFalse(c.done(107.9))
        self.assertTrue(c.done(108.0))
        c = mm.Countdown()
        c.start(0.0)
        c.stop()
        self.assertEqual((c.left(1.0), c.done(99.0), c.running), (None, False, False))
        self.assertEqual(mm.COUNTDOWN_S, 8)


class StickMaths(unittest.TestCase):
    def test_dead_zone_and_range(self):
        self.assertEqual(mm.stick_process(0.05, 0.05, 10, 100), (0.0, 0.0))
        x, y = mm.stick_process(1.0, 0.0, 10, 100)
        self.assertAlmostEqual(x, 1.0)
        self.assertEqual(y, 0.0)
        x, y = mm.stick_process(0.55, 0.0, 10, 100)
        self.assertAlmostEqual(x, 0.5)                                   # (0.55 - 0.10) / (1 - 0.10)
        x, y = mm.stick_process(0.8, 0.0, 0, 80)                         # a stick that only reaches 80 % reads full
        self.assertAlmostEqual(x, 1.0)
        x, y = mm.stick_process(0.3, -0.3, 0, 100)
        self.assertAlmostEqual(x, 0.3)
        self.assertAlmostEqual(y, -0.3)                                  # the direction is kept
        self.assertEqual(mm.stick_process(0.0, 0.0, 0, 100), (0.0, 0.0))

    def test_dpad_vector(self):
        self.assertEqual(mm.dpad_vector({"LEFT"}), (-1.0, 0.0))
        self.assertEqual(mm.dpad_vector({"UP", "RIGHT"})[1] < 0 < mm.dpad_vector({"UP", "RIGHT"})[0], True)
        self.assertEqual(mm.dpad_vector(set()), (0.0, 0.0))

    def test_range_probe(self):
        p = mm.RangeProbe()
        for name, v in (("lx", 0.3), ("lx", 0.6), ("ly", 0.7), ("lx", 0.02), ("ly", 0.01)):
            p.feed(name, v)
            if v == 0.7:
                self.assertFalse(p.done)          # still pushed far
        self.assertTrue(p.done)                   # back at the centre after a push of hypot(0.6, 0.7) = 0.92
        self.assertEqual(p.result, 92)
        p = mm.RangeProbe()
        p.feed("lx", 0.8)
        p.feed("lx", 0.0)
        self.assertTrue(p.done)
        self.assertEqual(p.result, 80)
        p = mm.RangeProbe()
        p.feed("lx", 0.2)
        p.feed("lx", 0.0)
        self.assertFalse(p.done)                  # never far from the centre: not done
        p = mm.RangeProbe()
        p.feed("lx", 0.3)
        p.feed("ly", 0.3)
        p.feed("lx", 0.0)
        p.feed("ly", 0.0)
        self.assertFalse(p.done)
        self.assertGreaterEqual(mm.RangeProbe().result, 50)

    def test_decode_pad_events(self):
        self.assertEqual(mm.decode_pad_event(("cbutton", 9, True), True), ("button", "L1", True))
        self.assertEqual(mm.decode_pad_event(("cbutton", 13, False), True), ("button", "LEFT", False))
        self.assertEqual(mm.decode_pad_event(("jbutton", 4, True), False), ("button", "L1", True))
        self.assertIsNone(mm.decode_pad_event(("jbutton", 4, True), True))          # raw events of a controller: ignored
        k, name, v = mm.decode_pad_event(("caxis", 5, 32767), True)
        self.assertEqual((k, name), ("axis", "R2"))
        self.assertAlmostEqual(v, 1.0)
        self.assertEqual(mm.decode_pad_event(("caxis", 0, -32767), True)[1], "lx")
        self.assertIsNone(mm.decode_pad_event(None, True))


# ---------------------------------------------------------------------------------------
class MeleeUI(UITestCase):
    def setUp(self):
        UITestCase.setUp(self)
        os.environ["PT_MELEE_MODEL"] = "Test Console"
        self.env_file = os.path.join(self.tmp, "melee.env")

    def prelaunch(self, **status):
        if status:
            self.set_status(**status)
        app = self.make_app()
        scr = app.start_melee_prelaunch(self.env_file, rng=FixedRng())
        return app, scr

    def env_text(self):
        with open(self.env_file) as f:
            return f.read()

    def saved(self):
        with open(os.path.join(self.conf, "settings.json")) as f:
            return json.load(f)["melee"]

    def ids(self, app):
        return [r.id for r in app.screen.rows(app) if r.selectable]


class PatchScreenUI(MeleeUI):
    def open(self, app):
        app.screen.sel_id = "cores"
        self.press(app, A)
        app.screen.sel_id = "melee"
        self.press(app, A)
        self.assertIsInstance(app.screen, ms.MeleePatchScreen)
        self.pump(app)

    def test_row_in_the_cores_menu_is_a_separate_option(self):
        app = self.make_app()
        app.screen.sel_id = "cores"
        self.press(app, A)
        rows = {r.id: r.text for r in app.screen.rows(app) if r.kind == "item"}
        self.assertEqual(rows["melee"], "Super Smash Bros. Melee (PixelTether patch)")
        self.assertIn("install-cores", rows)
        self.assertNotEqual(rows["install-cores"], rows["melee"])
        app = self.make_app(lang="es")
        app.screen.sel_id = "cores"
        self.press(app, A)
        self.assertIn("parche PixelTether", [r.text for r in app.screen.rows(app) if r.id == "melee"][0])

    def test_not_installed_says_install_from_portmaster(self):
        self.scenario({"melee status": {"reply": {"component": "melee", "installed": False, "state": "not_installed",
                                                  "port": None, "disc": {"present": False, "names": []},
                                                  "available": None}}})
        app = self.make_app()
        self.open(app)
        txt = " ".join(r.text for r in app.screen.rows(app))
        self.assertIn("Install Melee from PortMaster first", txt)
        self.assertNotIn("apply", [r.id for r in app.screen.rows(app)])

    def test_original_asks_for_the_disc_image_with_the_path(self):
        app = self.make_app()
        self.open(app)
        txt = " ".join(r.text for r in app.screen.rows(app))
        self.assertIn("Copy your own Melee US 1.02 (GALE01) disc image into /roms/ports/melee/assets", txt)
        self.assertIn("apply", self.ids(app))
        self.assertIn("melee status", self.calls())
        self.assertIn("melee status --check", self.calls())

    def test_spanish(self):
        app = self.make_app(lang="es")
        self.open(app)
        txt = " ".join(r.text for r in app.screen.rows(app))
        self.assertIn("Copia tu propia imagen de disco de Melee US 1.02 (GALE01) en /roms/ports/melee/assets", txt)

    def test_apply_asks_runs_and_shows_patched(self):
        app = self.make_app()
        self.open(app)
        app.screen.sel_id = "apply"
        self.press(app, A)
        self.assertIsNotNone(app.dialog)
        self.press(app, A)                                      # yes
        self.assertIn("melee apply", self.calls())
        self.assertIsNone(app.screen.working)
        self.assertEqual(app.screen.st["state"], "patched")
        txt = " ".join(r.text for r in app.screen.rows(app))
        self.assertIn("Patch applied.", txt)
        self.assertEqual([i for i in self.ids(app) if i in ("apply", "remove")], ["apply", "remove"])
        apply_row = [r for r in app.screen.rows(app) if r.id == "apply"][0]
        self.assertEqual(apply_row.text, "Re-apply patch")

    def test_apply_declined_runs_nothing(self):
        app = self.make_app()
        self.open(app)
        app.screen.sel_id = "apply"
        self.press(app, A, B)
        self.assertNotIn("melee apply", self.calls())

    def test_remove_confirms_and_runs(self):
        from tools import fake_ptctl as F
        self.scenario({"melee status": {"reply": F.MELEE_PATCHED}})
        app = self.make_app()
        self.open(app)
        app.screen.sel_id = "remove"
        self.press(app, A, A)
        self.assertIn("melee remove", self.calls())
        self.assertEqual(app.screen.st["state"], "original")
        self.assertIn("Patch removed.", " ".join(r.text for r in app.screen.rows(app)))

    def test_error_is_shown_and_nothing_else_changes(self):
        self.scenario({"melee apply": {"reply": {"error": "msg.melee_wrong_tag", "detail": "x"}, "exit": 1}})
        app = self.make_app()
        self.open(app)
        app.screen.sel_id = "apply"
        self.press(app, A, A)
        txt = " ".join(r.text for r in app.screen.rows(app))
        self.assertIn("not for the installed version", txt)
        self.assertEqual(app.screen.st["state"], "original")

    def test_no_matching_patch_disables_apply(self):
        from tools import fake_ptctl as F
        st = dict(F.MELEE_ORIGINAL, available=dict(F.MELEE_ORIGINAL["available"], matches_installed=False))
        self.scenario({"melee status": {"reply": st}})
        app = self.make_app()
        self.open(app)
        self.assertNotIn("apply", self.ids(app))
        self.assertIn("no patch for this version", " ".join(r.text for r in app.screen.rows(app)))

    def test_back_leaves(self):
        app = self.make_app()
        self.open(app)
        self.press(app, B)
        self.assertEqual(type(app.screen).__name__, "CoresMenu")


class PrelaunchUI(MeleeUI):
    def test_opens_on_start_with_the_countdown_running(self):
        app, scr = self.prelaunch()
        self.assertIs(app.screen, scr)
        self.assertEqual(scr.sel_id, "start")
        rows = app.screen.rows(app)
        self.assertEqual(rows[0].text, "Starting in 8 s. Press any button for options.")
        self.assertEqual(self.ids(app), ["start", "mode", "screen", "controls", "sticks", "options", "ports"])

    def test_nothing_else_runs_in_this_mode(self):
        app, scr = self.prelaunch()
        for _ in range(3):
            self.clock.advance(2.0)
            app.tick()
            self.pump(app)
        self.assertEqual(self.calls(keep_info=True), [])           # no board / cores / wifi / update jobs

    def test_auto_starts_after_eight_seconds_with_the_remembered_choices(self):
        app, scr = self.prelaunch()
        scr.store.set("screen", "adaptive")
        scr.store.set_control("deadzone", 14)
        self.clock.advance(7.0)
        app.tick()
        self.assertFalse(app.quit)
        self.assertEqual(scr.countdown.left(app.now()), 1)
        self.clock.advance(1.5)
        app.tick()
        self.assertTrue(app.quit)
        self.assertEqual(app.exit_code, 0)
        txt = self.env_text()
        self.assertIn("export PT_MELEE_SCREEN='adaptive'", txt)
        self.assertIn("export PT_MELEE_DEADZONE='14'", txt)
        self.assertIn("export PT_MELEE_MODE='solo'", txt)
        self.assertIn("export PT_MELEE_BACK='0'", txt)

    def test_any_button_stops_the_countdown(self):
        app, scr = self.prelaunch()
        self.clock.advance(3.0)
        app.tick()
        app.handle(DOWN)
        self.clock.advance(60.0)
        app.tick()
        self.assertFalse(app.quit)
        self.assertEqual(app.screen.rows(app)[0].kind, "item")      # the countdown line is gone
        self.assertFalse(os.path.exists(self.env_file))

    def test_raw_event_stops_the_countdown_too(self):
        app, scr = self.prelaunch()
        app.feed_raw(("caxis", 0, 20000), None)
        self.clock.advance(20.0)
        app.tick()
        self.assertFalse(app.quit)

    def test_start_game_item_starts(self):
        app, scr = self.prelaunch()
        self.press(app, A)
        self.assertTrue(app.quit)
        self.assertEqual(app.exit_code, 0)
        self.assertIn("export PT_MELEE_MODE='solo'", self.env_text())

    def test_b_goes_back_to_ports(self):
        app, scr = self.prelaunch()
        self.press(app, B)
        self.assertTrue(app.quit)
        self.assertEqual(app.exit_code, 1)
        self.assertEqual(self.env_text().strip(), "export PT_MELEE_BACK='1'")

    def test_back_to_ports_item_and_exit_combo(self):
        app, scr = self.prelaunch()
        app.screen.sel_id = "ports"
        self.press(app, A)
        self.assertEqual((app.quit, app.exit_code), (True, 1))
        app, scr = self.prelaunch()
        app.handle(inp.EXIT_COMBO)
        self.assertEqual((app.quit, app.exit_code), (True, 1))
        app, scr = self.prelaunch()
        app.handle(inp.QUIT)
        self.assertEqual((app.quit, app.exit_code), (True, 1))

    def test_unwritable_env_file_exits_with_3_so_the_game_starts_as_stock(self):
        app = self.make_app()
        scr = app.start_melee_prelaunch(os.path.join(self.tmp, "no", "such", "dir", "env"))
        self.press(app, A)
        self.assertEqual((app.quit, app.exit_code), (True, 3))

    def test_screen_format_toggles_and_persists(self):
        app, scr = self.prelaunch()
        self.assertEqual(scr.store.choices["screen"], "original")
        self.assertIn("Original 4:3", [r.text for r in app.screen.rows(app) if r.id == "screen"][0])
        app.screen.sel_id = "screen"
        self.press(app, RIGHT)
        self.assertEqual(self.saved()["choices"]["screen"], "adaptive")
        txt = [r.text for r in app.screen.rows(app)]
        self.assertTrue(any("Adaptive (EXPERIMENTAL)" in t for t in txt))
        self.assertTrue(any(t.startswith("EXPERIMENTAL: widens the view") for t in txt))
        self.press(app, A)                                      # A also changes it
        self.assertEqual(scr.store.choices["screen"], "original")
        # a new run remembers
        self.press(app, RIGHT)
        app2, scr2 = self.prelaunch()
        self.assertEqual(scr2.store.choices["screen"], "adaptive")

    def test_mode_screen_grays_out_with_the_reason(self):
        app, scr = self.prelaunch(state="idle")
        app.screen.sel_id = "mode"
        self.press(app, A)
        self.assertIsInstance(app.screen, ms.MeleeModeScreen)
        rows = app.screen.rows(app)
        by = {r.id: r for r in rows if r.kind == "item"}
        self.assertEqual((by["solo"].enabled, by["link"].enabled, by["room"].enabled), (True, False, False))
        txt = [r.text for r in rows if r.kind == "text"]
        self.assertTrue(any("No console linked" in t for t in txt))
        self.assertTrue(any("No phone game room" in t for t in txt))
        self.assertEqual(self.ids(app), ["solo"])
        self.press(app, A)
        self.assertIsInstance(app.screen, type(scr))
        self.assertIn("Solo", [r.text for r in app.screen.rows(app) if r.id == "mode"][0])

    def test_link_with_a_console(self):
        app, scr = self.prelaunch(state="connected", transport="lan", role="host", peer_ip="192.168.77.2")
        app.screen.sel_id = "mode"
        self.press(app, A)
        self.assertEqual(self.ids(app), ["solo", "link"])
        app.screen.sel_id = "link"
        self.press(app, A)
        self.assertEqual(scr.store.choices["mode"], "link")
        self.assertIn("Link with a console (2P)", [r.text for r in app.screen.rows(app) if r.id == "mode"][0])
        app.screen.sel_id = "start"
        self.press(app, A)
        txt = self.env_text()
        self.assertIn("export PT_MELEE_MODE='link'", txt)
        self.assertNotIn("MELEE_ONLINE_ROLE", txt)               # the port's own lobby runs the 2-console session

    def test_phone_room(self):
        app, scr = self.prelaunch(state="connected", transport="wifi-direct", role="guest", peer_ip="192.168.43.1",
                                  peer_kind="android_host")
        app.screen.sel_id = "mode"
        self.press(app, A)
        self.assertEqual(self.ids(app), ["solo", "room"])
        app.screen.sel_id = "room"
        self.press(app, A)
        app.screen.sel_id = "start"
        self.press(app, A)
        self.assertIn("export PT_MELEE_MODE='room'", self.env_text())

    def test_remembered_link_is_solo_when_the_link_is_gone(self):
        app, scr = self.prelaunch(state="connected", role="host", peer_ip="192.168.77.2")
        scr.store.set("mode", "link")
        self.set_status(state="idle")
        app.refresh_status()
        self.assertIn("Solo", [r.text for r in app.screen.rows(app) if r.id == "mode"][0])
        self.assertEqual(scr.store.choices["mode"], "link")        # remembered for the next time the link is up
        app.screen.sel_id = "start"
        self.press(app, A)
        self.assertIn("export PT_MELEE_MODE='solo'", self.env_text())

    def test_sticks_and_triggers_screen(self):
        app, scr = self.prelaunch()
        app.screen.sel_id = "sticks"
        self.press(app, A)
        self.assertIsInstance(app.screen, ms.MeleeSticksScreen)
        app.screen.sel_id = "deadzone"
        self.press(app, RIGHT, RIGHT)
        self.assertEqual(scr.store.controls["deadzone"], 12)
        self.press(app, LEFT)
        self.assertEqual(scr.store.controls["deadzone"], 11)
        for _ in range(30):
            self.press(app, RIGHT)
        self.assertEqual(scr.store.controls["deadzone"], 30)       # 0..30
        for _ in range(40):
            self.press(app, LEFT)
        self.assertEqual(scr.store.controls["deadzone"], 0)
        app.screen.sel_id = "dpad"
        self.press(app, A)
        self.assertTrue(scr.store.controls["dpad_stick"])
        app.screen.sel_id = "cstick"
        self.press(app, A)
        self.assertEqual(scr.store.controls["cstick"], "buttons")
        app.screen.sel_id = "trigger"
        self.press(app, RIGHT)
        self.assertEqual(scr.store.controls["trigger"], "light")
        app.screen.sel_id = "threshold"
        self.press(app, RIGHT)
        self.assertEqual(scr.store.controls["threshold"], 35)
        self.assertEqual(self.saved()["controls"]["Test Console"]["deadzone"], 0)

    def test_up_down_still_move_between_rows_while_left_right_change(self):
        app, scr = self.prelaunch()
        app.screen.sel_id = "sticks"
        self.press(app, A)
        app.screen.sel_id = "deadzone"
        self.press(app, DOWN)
        self.assertEqual(app.screen.sel_id, "range")

    def test_options_screen(self):
        app, scr = self.prelaunch()
        app.screen.sel_id = "options"
        self.press(app, A)
        self.assertIsInstance(app.screen, ms.MeleeOptionsScreen)
        want = {"perf": ("perf", "quality"), "fps": ("show_fps", True), "rumble": ("rumble", False)}
        for oid, (key, val) in want.items():
            app.screen.sel_id = oid
            self.press(app, A)
            self.assertEqual(scr.store.choices[key], val, oid)
        app.screen.sel_id = "music"
        self.press(app, LEFT, LEFT)
        self.assertEqual(scr.store.choices["volume_music"], 80)
        app.screen.sel_id = "delay"
        self.press(app, A)
        self.assertEqual(scr.store.choices["delay"], 1)
        self.press(app, LEFT, LEFT)
        self.assertEqual(scr.store.choices["delay"], 8)            # wraps: auto, 1 .. 8
        txt = [r.text for r in app.screen.rows(app)]
        self.assertIn("Online input delay: 8 frames", txt)

    def test_controls_presets_and_custom_remap_flow(self):
        app, scr = self.prelaunch()
        app.screen.sel_id = "controls"
        self.press(app, A)
        self.assertIsInstance(app.screen, ms.MeleeControlsScreen)
        app.screen.sel_id = "preset"
        self.press(app, A)
        self.assertEqual(scr.store.controls["preset"], "swapped")
        self.assertEqual(scr.store.pad_map()["A"], "B")
        self.press(app, A)
        self.assertEqual(scr.store.controls["preset"], "jump")
        self.press(app, A)                                      # Custom with no map yet: the remap opens first
        self.assertIsInstance(app.screen, ms.MeleeRemapScreen)
        self.assertEqual(scr.store.controls["preset"], "jump")
        order = [("cbutton", 0, "A"), ("cbutton", 1, "B"), ("cbutton", 2, "X"), ("cbutton", 3, "Y"),
                 ("cbutton", 10, "R1"), ("caxis", 4, "L2"), ("caxis", 5, "R2"), ("cbutton", 6, "START"),
                 ("cbutton", 11, "UP"), ("cbutton", 12, "DOWN"), ("cbutton", 13, "LEFT"), ("cbutton", 14, "RIGHT")]
        for kind, n, name in order[:5]:
            app.feed_raw((kind, n, True))
        app.feed_raw(("cbutton", 9, True))                      # L1 reaches no GameCube button: ignored
        self.assertEqual(app.screen.step, 5)
        app.feed_raw(("caxis", 4, 30000))
        app.feed_raw(("caxis", 4, 0))
        self.assertIn("(7/12)", app.screen.rows(app)[0].text)
        self.assertIn("R (trigger)", app.screen.rows(app)[0].text)
        app.feed_raw(("cbutton", 10, True))                     # R1 is taken already
        self.assertIn("R1 is already used", " ".join(r.text for r in app.screen.rows(app)))
        self.assertEqual(app.screen.step, 6)
        app.feed_raw(("caxis", 5, 30000))                       # a trigger axis counts as a button
        app.feed_raw(("caxis", 5, 0))
        for kind, n, name in order[7:]:
            app.feed_raw((kind, n, True))
        self.assertEqual(app.screen.step, 12)
        self.assertEqual(scr.store.controls["preset"], "custom")
        m = scr.store.pad_map()
        self.assertEqual((m["A"], m["Z"], m["L"], m["R"], m["START"], m["RIGHT"]), ("A", "R1", "L2", "R2", "START", "RIGHT"))
        self.assertFalse(app.pad.capturing)                     # A / B are accept / back again for the OK row
        self.assertIn("done", self.ids(app))
        self.press(app, A)
        self.assertIsInstance(app.screen, ms.MeleeControlsScreen)
        self.assertIn("PT_MELEE_MAP", mm.build_env(scr.store.choices, scr.store.controls))
        self.assertEqual(mm.build_env(scr.store.choices, scr.store.controls)["PT_MELEE_MAP"], "")

    def test_remap_can_be_cancelled_with_select_and_changes_nothing(self):
        app, scr = self.prelaunch()
        app.push(ms.MeleeRemapScreen(scr))
        app.feed_raw(("cbutton", 0, True))
        app.handle(B)                                           # SELECT arrives as BACK while buttons are captured
        self.assertIs(app.screen, scr)
        self.assertEqual(scr.store.controls["preset"], "gamecube")
        self.assertFalse(app.pad.capturing)

    def test_face_buttons_do_not_navigate_while_the_pad_is_read(self):
        app, scr = self.prelaunch()
        app.push(ms.MeleePadTestScreen(scr))
        self.assertTrue(app.pad.capturing)
        app.handle(inp.CAPTURE)
        self.assertIsInstance(app.screen, ms.MeleePadTestScreen)

    def test_pad_test_shows_raw_and_processed_stick(self):
        app, scr = self.prelaunch()
        scr.store.set_control("deadzone", 20)
        app.push(ms.MeleePadTestScreen(scr))
        app.feed_raw(("cbutton", 0, True))
        app.feed_raw(("cbutton", 10, True))
        app.feed_raw(("caxis", 0, 10000))                       # 30 %: raw, then through the 20 % dead zone
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual(kv["Pressed"], "A R1")
        self.assertEqual(kv["Game sees"], "A Z")
        self.assertEqual(kv["Stick raw"], "x +31  y +0")
        self.assertEqual(kv["Stick in game"], "x +13  y +0")
        app.feed_raw(("cbutton", 0, False))
        app.feed_raw(("caxis", 0, 3000))                        # 9 %: inside the dead zone
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual((kv["Pressed"], kv["Stick in game"]), ("R1", "x +0  y +0"))

    def test_pad_test_dpad_as_stick(self):
        app, scr = self.prelaunch()
        scr.store.set_control("dpad_stick", True)
        app.push(ms.MeleePadTestScreen(scr))
        app.feed_raw(("cbutton", 14, True))
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual(kv["Stick in game"], "x +100  y +0")
        app.feed_raw(("cbutton", 14, False))
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual(kv["Stick in game"], "x +0  y +0")

    def test_pad_test_raw_joystick_numbering_and_hat(self):
        app, scr = self.prelaunch()
        app.pad.devices = {7: {"controller": False, "guid": "x", "name": "raw pad", "type": 0}}
        app.push(ms.MeleePadTestScreen(scr))
        app.feed_raw(("jbutton", 1, True), 7)
        app.feed_raw(("jhat", 2), 7)
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual(kv["Pressed"], "B RIGHT")

    def test_calibration_saves_the_range_when_the_stick_comes_back(self):
        app, scr = self.prelaunch()
        app.push(ms.MeleeCalibrateScreen(scr))
        for ev in (("caxis", 0, 15000), ("caxis", 1, 15000), ("caxis", 1, 0), ("caxis", 0, 26000)):
            app.feed_raw(ev)
        self.assertEqual(scr.store.controls["range"], 100)
        app.feed_raw(("caxis", 0, 1000))                        # back near the centre: done
        self.assertEqual(scr.store.controls["range"], 79)
        self.assertIn("a push of 79%", " ".join(r.text for r in app.screen.rows(app)))
        self.assertEqual(self.saved()["controls"]["Test Console"]["range"], 79)

    def test_controls_are_kept_per_console_model(self):
        app, scr = self.prelaunch()
        scr.store.set_control("deadzone", 25)
        os.environ["PT_MELEE_MODEL"] = "Other Console"
        app2, scr2 = self.prelaunch()
        self.assertEqual(scr2.store.controls["deadzone"], 10)
        os.environ["PT_MELEE_MODEL"] = "Test Console"
        app3, scr3 = self.prelaunch()
        self.assertEqual(scr3.store.controls["deadzone"], 25)

    def test_runner_parses_the_prelaunch_flags(self):
        with open(os.path.join(APP, "ui", "runner.py")) as f:
            src = f.read()
        self.assertIn('"--melee-prelaunch" in argv', src)
        self.assertIn('"--melee-env"', src)


class MeleeLayout(MeleeUI):
    def screens(self):
        out = []
        for lang in ("en", "es"):
            for status in ({}, dict(state="connected", transport="lan", role="host", peer_ip="192.168.77.2"),
                           dict(state="connected", role="guest", peer_ip="192.168.43.1", peer_kind="android_host")):
                self.set_status(**status) if status else None
                app = self.make_app(lang=lang)
                scr = app.start_melee_prelaunch(self.env_file)
                out.append(("%s/root" % lang, app))
                for cls in (ms.MeleeModeScreen, ms.MeleeControlsScreen, ms.MeleeSticksScreen, ms.MeleeOptionsScreen,
                            ms.MeleePadTestScreen, ms.MeleeCalibrateScreen, ms.MeleeRemapScreen):
                    app = self.make_app(lang=lang)
                    root = app.start_melee_prelaunch(self.env_file)
                    root.countdown.stop()
                    app.push(cls(root))
                    out.append(("%s/%s" % (lang, cls.__name__), app))
        return out

    def test_every_melee_screen_fits_every_size_and_language(self):
        n = 0
        for label, app in self.screens():
            for w, h in RESOLUTIONS:
                app.screen.scroll = 0
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "%s %dx%d" % (label, w, h))
                n += 1
        self.assertGreater(n, 100)

    def test_patch_screen_states_fit_every_size_and_language(self):
        from tools import fake_ptctl as F
        for state in (F.MELEE_ORIGINAL, F.MELEE_PATCHED, dict(F.MELEE_ORIGINAL, state="patch_outdated", available=None),
                      dict(F.MELEE_ORIGINAL, update_available=True, state="patched", patch={"version": "1.0.0"}),
                      {"installed": False, "state": "not_installed", "port": None, "available": None,
                       "disc": {"present": False}}):
            self.scenario({"melee status": {"reply": state}})
            for lang in ("en", "es"):
                app = self.make_app(lang=lang)
                app.push(ms.MeleePatchScreen())
                self.pump(app)
                for w, h in RESOLUTIONS:
                    app.screen.scroll = 0
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "patch %s %s %dx%d" % (state.get("state"), lang, w, h))

    def test_working_screen_shows_progress(self):
        app = self.make_app()
        scr = ms.MeleePatchScreen()
        app.push(scr)
        self.pump(app)
        scr.working, scr.phase, scr.progress, scr.t0 = "apply", "download", 0.42, app.now()
        for w, h in RESOLUTIONS:
            L = layout_for(app.i18n, w, h)
            c = RecordCanvas(w, h)
            view.draw(app, c, L)
            check_canvas(self, c, L, "working %dx%d" % (w, h))
        self.assertIn("42%", scr.scene(app)["label"])


class Locales(unittest.TestCase):
    def test_every_melee_key_used_exists_in_both_languages(self):
        keys = set()
        for fn in ("melee_screens.py", "melee_menu.py"):
            with open(os.path.join(APP, "ui", fn), encoding="utf-8") as f:
                keys |= set(re.findall(r"""["']((?:melee\.|msg\.melee_)[a-z_\-.0-9]*)["']""", f.read()))
        keys |= {"melee.gc_" + b for b in mm.GC_BUTTONS}
        keys |= {"melee.delay_%d" % n for n in range(1, 9)}
        keys |= {"melee.perf_" + p for p in mm.PERFS}
        keys |= {"msg.melee_" + k for k in ("not_installed", "not_writable", "no_backup", "wrong_tag", "no_patch",
                                           "menu_failed")}
        for code in ("en", "es"):
            with open(os.path.join(APP, "locales", code + ".json"), encoding="utf-8") as f:
                t = json.load(f)
            missing = sorted(k for k in keys if k not in t and not k.endswith(("_", ".")))
            self.assertEqual(missing, [], code)


if __name__ == "__main__":
    unittest.main()
