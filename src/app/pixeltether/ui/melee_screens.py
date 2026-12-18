"""Melee screens: the patch manager (Install and update cores > Super Smash Bros. Melee) and the pre-launch menu that
opens before the game starts (ui/melee_menu.py has the choices, backend/melee.py the patch)."""
import json
import os

from . import input as inp
from . import log as ptlog
from . import melee_menu as mm
from . import paths
from .screens import Screen, head, item, kv, text

log = ptlog.get("melee")

PHASES = {"check": "melee.phase_check", "download": "melee.phase_download", "verify": "melee.phase_verify",
          "install": "melee.phase_install"}


def read_progress():
    """melee-progress.json next to status.json (written by backend/melee.py while a patch is applied)."""
    p = os.path.join(os.path.dirname(paths.status_path()), "melee-progress.json")
    try:
        with open(p, "r") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------------------
class MeleePatchScreen(Screen):
    """Install and update cores > Super Smash Bros. Melee (PixelTether patch): status, the steps still to do, and
    Apply / Re-apply / Remove with a progress bar."""
    title_key = "melee.title"
    PROGRESS_EVERY = 0.25

    def __init__(self):
        Screen.__init__(self)
        self.st = None              # last `melee status`
        self.err = None             # (key, detail) of the last failed action
        self.note = None            # key of the last success
        self.working = None         # "apply" | "remove" while a long job runs
        self.progress = -1.0
        self.phase = "check"
        self.t0 = 0.0
        self._next_read = 0.0

    # -- data -------------------------------------------------------------------------
    def on_enter(self, app):
        self.t0 = app.now()
        self._status(app, check=False)

    def _status(self, app, check):
        args = ["melee", "status"] + (["--check"] if check else [])

        def cb(res):
            if res.ok and isinstance(res.data, dict):
                self.st = res.data
                if not check:
                    self._status(app, check=True)       # then the online answer (a patch published since)
            elif not check:
                self.err = (res.error or "msg.unknown_error", res.detail)
        self.poll_job(app, args, cb, 30.0 if check else 15.0)

    def on_tick(self, app):
        if self.working and app.now() >= self._next_read:
            self._next_read = app.now() + self.PROGRESS_EVERY
            pr = read_progress()
            if pr:
                self.phase = pr.get("phase") or self.phase
                tot = pr.get("total") or 0
                self.progress = min(1.0, float(pr.get("done") or 0) / tot) if tot and self.phase == "download" \
                    else (1.0 if self.phase in ("verify", "install") else -1.0)

    # -- view -------------------------------------------------------------------------
    def scene(self, app):
        if not self.working:
            return None
        if self.phase == "download" and self.progress >= 0:
            label = app.tr("melee.phase_download_pct", pct=int(self.progress * 100))
        else:
            label = app.tr(PHASES.get(self.phase, "melee.working"))
        return {"kind": "buddy", "mode": "working", "t0": self.t0, "progress": self.progress, "label": label,
                "lines": 12}

    def allow_lang(self, app):
        return not self.working

    def hints(self, app):
        return [] if self.working else [("A", "hint.select"), ("B", "hint.back"), ("D-pad", "hint.move")]

    def rows(self, app):
        t = app.tr
        st = self.st
        rows = []
        if self.working:
            return rows
        if st is None:
            rows.append(text(t("melee.checking"), "muted"))
            if self.err:
                rows.append(text(app.msg(self.err[0]), "bad"))
            return rows
        state = st.get("state")
        port = st.get("port") or {}
        patch = st.get("patch") or {}
        avail = st.get("available") or {}
        if state == "not_installed":
            rows.append(text(t("melee.st_not_installed"), "warn"))
            rows.append(text(t("melee.step_install"), None))
        else:
            tone = {"patched": "ok", "original": None, "patch_outdated": "warn"}.get(state)
            if state == "patched":
                rows.append(text(t("melee.st_patched", version=patch.get("version") or "?"), "ok"))
                if st.get("update_available"):
                    rows.append(text(t("melee.st_update", version=avail.get("version") or "?"), "warn"))
                if not st.get("hook"):
                    rows.append(text(t("melee.hook_missing"), "warn"))
            elif state == "patch_outdated":
                rows.append(text(t("melee.st_outdated"), tone))
            else:
                rows.append(text(t("melee.st_original"), tone))
            if port.get("version"):
                rows.append(kv(t("melee.k_port"), port["version"]))
            disc = st.get("disc") or {}
            rows.append(kv(t("melee.k_disc"), t("melee.disc_found") if disc.get("present") else t("melee.disc_missing")))
            if not disc.get("present"):
                rows.append(text(t("melee.step_disc", path=st.get("assets_path") or "assets"), "warn"))
            if avail and state != "patched":
                if avail.get("matches_installed"):
                    rows.append(kv(t("melee.k_patch"), avail.get("version") or "?"))
                else:
                    rows.append(text(t("melee.wrong_tag"), "warn"))
            elif not avail and state != "patched":
                rows.append(text(t("melee.no_patch"), "muted"))
        if st.get("check_error"):
            rows.append(text(t("melee.check_failed"), "muted"))
        if self.note:
            rows.append(text(t(self.note), "ok"))
        if self.err:
            rows.append(text(app.msg(self.err[0]), "bad"))
            if self.err[1]:
                rows.append(text(str(self.err[1]).strip()[:140], "muted"))
        if state == "patched":
            label = "melee.update_patch" if st.get("update_available") else "melee.reapply"
            rows.append(item("apply", t(label), enabled=bool(avail)))
            rows.append(item("remove", t("melee.remove")))
        elif state in ("original", "patch_outdated"):
            rows.append(item("apply", t("melee.apply"), enabled=bool(avail) and bool(avail.get("matches_installed"))))
        rows.append(item("check", t("melee.check")))
        return rows

    # -- actions ----------------------------------------------------------------------
    def on_accept(self, app, row):
        if row.id == "apply":
            app.ask(app.tr("melee.apply_confirm"), lambda: self._run(app, "apply"), yes_no=True)
        elif row.id == "remove":
            app.ask(app.tr("melee.remove_confirm"), lambda: self._run(app, "remove"), yes_no=True)
        elif row.id == "check":
            self.err = self.note = None
            self._status(app, check=True)

    def _run(self, app, what):
        self.err = self.note = None
        self.working = what
        self.progress = -1.0
        self.phase = "check"
        self.t0 = app.now()
        self._token += 1
        token = self._token

        def done(res):
            if token != self._token:
                return
            self.working = None
            if res.ok and isinstance(res.data, dict):
                self.st = res.data
                self.note = "melee.applied" if what == "apply" else "melee.removed"
                if what == "apply" and not res.data.get("hook"):
                    self.note = "melee.applied_no_hook"
            else:
                self.err = (res.error or "msg.unknown_error", res.detail)
                self._status(app, check=False)
        app.worker.submit(["melee", what], done, 900.0 if what == "apply" else 60.0)

    def on_back(self, app):
        if not self.working:
            app.pop()


# ---------------------------------------------------------------------------------------
# Option rows shared by the pre-launch sub-screens: (id, label key, kind, key, extra)
#   enum: extra = [(value, text key)]   int: extra = (lo, hi, step, unit)   bool   action
class OptionScreen(Screen):
    SOURCE = "choices"          # "choices" | "controls": which dict of the Store the rows edit
    OPTS = []
    prelaunch = None            # the root screen (store, countdown, status)

    def __init__(self, root):
        Screen.__init__(self)
        self.root = root

    @property
    def store(self):
        return self.root.store

    def current(self, key):
        return (self.store.choices if self.SOURCE == "choices" else self.store.controls)[key]

    def value_text(self, app, opt):
        oid, label, kind, key, extra = opt
        if kind == "action":
            return None
        v = self.current(key)
        if kind == "bool":
            return app.tr("common.on") if v else app.tr("common.off")
        if kind == "int":
            return "%d%s" % (v, extra[3])
        for val, tk in extra:
            if val == v:
                return app.tr(tk)
        return str(v)

    def extra_rows(self, app):
        return []

    def rows(self, app):
        rows = []
        for opt in self.OPTS:
            oid, label, kind, key, extra = opt
            vt = self.value_text(app, opt)
            rows.append(item(oid, app.tr(label) if vt is None else "%s: %s" % (app.tr(label), vt)))
        return rows + self.extra_rows(app)

    def hints(self, app):
        return [("A", "hint.select"), ("B", "hint.back"), ("D-pad", "melee.hint_change")]

    def _opt(self, oid):
        return next((o for o in self.OPTS if o[0] == oid), None)

    def set_value(self, app, key, value):
        if self.SOURCE == "choices":
            ok = self.store.set(key, value)
        else:
            ok = self.store.set_control(key, value)
        if not ok:
            app.info(app.tr("msg.settings_not_saved"))

    def bump(self, app, opt, step):
        oid, label, kind, key, extra = opt
        v = self.current(key)
        if kind == "bool":
            self.set_value(app, key, not v)
        elif kind == "int":
            lo, hi, st, _u = extra
            self.set_value(app, key, max(lo, min(hi, v + step * st)))
        elif kind == "enum":
            vals = [e[0] for e in extra]
            i = vals.index(v) if v in vals else 0
            self.set_value(app, key, vals[(i + step) % len(vals)])

    def on_dir(self, app, action):
        if action in (inp.LEFT, inp.RIGHT):
            opt = self._opt(self.sel_id)
            if opt and opt[2] != "action":
                self.bump(app, opt, -1 if action == inp.LEFT else 1)
            return True
        return False

    def on_accept(self, app, row):
        opt = self._opt(row.id)
        if not opt:
            return
        if opt[2] == "action":
            self.action(app, opt[0])
        else:
            self.bump(app, opt, 1)

    def action(self, app, oid):
        pass


class MeleeOptionsScreen(OptionScreen):
    title_key = "melee.options"
    OPTS = [("perf", "melee.o_perf", "enum", "perf",
             [("auto", "melee.perf_auto"), ("quality", "melee.perf_quality"), ("performance", "melee.perf_performance")]),
            ("fps", "melee.o_fps", "bool", "show_fps", None),
            ("rumble", "melee.o_rumble", "bool", "rumble", None),
            ("music", "melee.o_music", "int", "volume_music", (0, 100, 10, "%")),
            ("sfx", "melee.o_sfx", "int", "volume_sfx", (0, 100, 10, "%")),
            ("delay", "melee.o_delay", "enum", "delay",
             [(d, "melee.delay_auto" if d == "auto" else "melee.delay_%d" % d) for d in mm.DELAYS])]

    def extra_rows(self, app):
        return [text(app.tr("melee.delay_note"), "muted")]


class MeleeSticksScreen(OptionScreen):
    title_key = "melee.sticks"
    SOURCE = "controls"
    OPTS = [("deadzone", "melee.o_deadzone", "int", "deadzone", (0, 30, 1, "%")),
            ("range", "melee.o_range", "int", "range", (50, 100, 5, "%")),
            ("calibrate", "melee.o_calibrate", "action", None, None),
            ("dpad", "melee.o_dpad", "bool", "dpad_stick", None),
            ("cstick", "melee.o_cstick", "enum", "cstick",
             [("right", "melee.cstick_right"), ("buttons", "melee.cstick_buttons")]),
            ("trigger", "melee.o_trigger", "enum", "trigger",
             [("full", "melee.trigger_full"), ("light", "melee.trigger_light")]),
            ("threshold", "melee.o_threshold", "int", "threshold", (5, 95, 5, "%")),
            ("test", "melee.o_test", "action", None, None)]

    def action(self, app, oid):
        if oid == "calibrate":
            app.push(MeleeCalibrateScreen(self.root))
        elif oid == "test":
            app.push(MeleePadTestScreen(self.root))


class MeleeControlsScreen(OptionScreen):
    title_key = "melee.controls"
    SOURCE = "controls"
    OPTS = [("preset", "melee.o_preset", "enum", "preset",
             [("gamecube", "melee.preset_gamecube"), ("swapped", "melee.preset_swapped"),
              ("jump", "melee.preset_jump"), ("custom", "melee.preset_custom")]),
            ("remap", "melee.o_remap", "action", None, None),
            ("test", "melee.o_test", "action", None, None)]

    def bump(self, app, opt, step):
        if opt[0] == "preset":
            vals = [e[0] for e in opt[4]]
            nxt = vals[(vals.index(self.current("preset")) + step) % len(vals)]
            if nxt == "custom" and not self.store.controls.get("map"):
                app.push(MeleeRemapScreen(self.root))        # Custom with nothing mapped yet: map the buttons first
                return
        OptionScreen.bump(self, app, opt, step)

    def extra_rows(self, app):
        c = self.store.controls
        mp = mm.effective_map(c)
        return [text(app.tr("melee.map_line", pairs=" ".join("%s=%s" % (k, mp[k]) for k in mm.GC_BUTTONS)), "muted")]

    def action(self, app, oid):
        if oid == "remap":
            app.push(MeleeRemapScreen(self.root))
        elif oid == "test":
            app.push(MeleePadTestScreen(self.root))


# ---------------------------------------------------------------------------------------
class RawScreen(Screen):
    """A screen that reads the pad itself (pad test, calibration, remap): face buttons are captured by the app so
    they do not navigate; SELECT leaves; directions never move a selection."""

    def __init__(self, root):
        Screen.__init__(self)
        self.root = root
        self.held = set()           # canonical names of the buttons held
        self.axes = {}              # lx ly rx ry L2 R2 -> -1..1 / 0..1

    def on_enter(self, app):
        app.pad.capturing = True
        app.pad.last_capture = None
        self.sel_id = None

    def on_leave(self, app):
        app.pad.capturing = False

    def hints(self, app):
        return [("SELECT", "hint.back")]

    def on_dir(self, app, action):
        return True

    def on_capture(self, app, cap):
        pass

    def on_accept(self, app, row):
        if row.id == "done":
            self.on_back(app)

    def on_back(self, app):
        app.pad.capturing = False
        app.pop()

    def on_raw(self, app, ev, which):
        ctl = app.pad.is_controller(which) if which is not None else True
        if ev and ev[0] == "jhat":
            names = {1: "UP", 2: "RIGHT", 4: "DOWN", 8: "LEFT"}
            self.held = {n for n in self.held if n not in names.values()} | {n for b, n in names.items() if ev[1] & b}
            return
        d = mm.decode_pad_event(ev, ctl)
        if not d:
            return
        if d[0] == "button" and d[1] != "SELECT":
            (self.held.add if d[2] else self.held.discard)(d[1])
            if d[2]:
                self.button_down(app, d[1])
        elif d[0] == "axis":
            self.axes[d[1]] = d[2]
            self.axis(app, d[1], d[2])

    def button_down(self, app, name):
        pass

    def axis(self, app, name, value):
        pass


class MeleePadTestScreen(RawScreen):
    """Live view of the pad: the buttons, and the main stick raw and as the game will get it."""
    title_key = "melee.pad_test"

    def main_stick(self):
        c = self.root.store.controls
        if c["dpad_stick"] and {"UP", "DOWN", "LEFT", "RIGHT"} & self.held:
            return mm.dpad_vector(self.held)
        return mm.stick_process(self.axes.get("lx", 0.0), self.axes.get("ly", 0.0), c["deadzone"], c["range"])

    def rows(self, app):
        t = app.tr
        c = self.root.store.controls
        mp = mm.effective_map(c)
        src_of = {v: k for k, v in mp.items()}
        seen = sorted(self.held, key=lambda n: mm.SOURCES.index(n) if n in mm.SOURCES else 99)
        game = [src_of[n] for n in seen if n in src_of]
        lx, ly = self.axes.get("lx", 0.0), self.axes.get("ly", 0.0)
        gx, gy = self.main_stick()
        l2, r2 = self.axes.get("L2", 0.0), self.axes.get("R2", 0.0)
        th = c["threshold"] / 100.0
        rows = [text(t("melee.pad_help"), "muted"),
                kv(t("melee.k_buttons"), " ".join(seen) or "-"),
                kv(t("melee.k_game"), " ".join(game) or "-"),
                kv(t("melee.k_raw"), "x %+d  y %+d" % (round(lx * 100), round(ly * 100))),
                kv(t("melee.k_result"), "x %+d  y %+d" % (round(gx * 100), round(gy * 100))),
                kv(t("melee.k_triggers"), "L2 %d%%  R2 %d%%" % (round(l2 * 100), round(r2 * 100)))]
        if c["trigger"] == "light":
            rows.append(kv(t("melee.k_shield"), t("melee.shield_light") if max(l2, r2) >= th else "-"))
        return rows


class MeleeCalibrateScreen(RawScreen):
    """Outer range: turn the main stick once, let go; the largest push seen becomes "full"."""
    title_key = "melee.calibrate"

    def __init__(self, root):
        RawScreen.__init__(self, root)
        self.probe = mm.RangeProbe()
        self.saved = None

    def axis(self, app, name, value):
        if self.saved is not None:
            return
        was = self.probe.done
        self.probe.feed(name, value)
        if self.probe.done and not was:
            self.saved = self.probe.result
            self.root.store.set_control("range", self.saved)
            app.pad.capturing = False               # A / B work as accept / back again for the "OK" row
            self.sel_id = "done"

    def rows(self, app):
        t = app.tr
        if self.saved is not None:
            return [text(t("melee.cal_done", pct=self.saved), "ok"), item("done", t("hint.ok"))]
        rows = [text(t("melee.cal_help")),
                kv(t("melee.k_peak"), "%d%%" % round(min(1.0, self.probe.peak) * 100))]
        return rows

    def hints(self, app):
        return [("A", "hint.ok")] if self.saved is not None else [("SELECT", "hint.cancel")]

    def on_enter(self, app):
        RawScreen.on_enter(self, app)
        self.sel_id = None


GC_NAMES = {"A": "melee.gc_A", "B": "melee.gc_B", "X": "melee.gc_X", "Y": "melee.gc_Y", "Z": "melee.gc_Z",
            "L": "melee.gc_L", "R": "melee.gc_R", "START": "melee.gc_START", "UP": "melee.gc_UP", "DOWN": "melee.gc_DOWN",
            "LEFT": "melee.gc_LEFT", "RIGHT": "melee.gc_RIGHT"}


class MeleeRemapScreen(RawScreen):
    """Custom controls: press the physical button for each GameCube button in turn."""
    title_key = "melee.remap"
    AXIS_ON = 0.6

    def __init__(self, root):
        RawScreen.__init__(self, root)
        self.step = 0
        self.map = {}
        self.dup = None
        self._trig_on = set()
        self._t = 0.0

    def assign(self, app, src):
        if src in self.map.values():
            self.dup = src
            return
        self.dup = None
        self.map[mm.GC_BUTTONS[self.step]] = src
        self.step += 1
        if self.step >= len(mm.GC_BUTTONS):
            if not self.root.store.set_map(dict(self.map)):
                app.info(app.tr("msg.settings_not_saved"))
            app.pad.capturing = False               # A / B work as accept / back again for the "OK" row
            self.sel_id = "done"

    def button_down(self, app, name):
        if self.step < len(mm.GC_BUTTONS) and name in mm.SOURCES:
            self.assign(app, name)

    def axis(self, app, name, value):
        if name in ("L2", "R2"):
            if value >= self.AXIS_ON and name not in self._trig_on:
                self._trig_on.add(name)
                if self.step < len(mm.GC_BUTTONS):
                    self.assign(app, name)
            elif value < 0.3:
                self._trig_on.discard(name)

    def on_accept(self, app, row):
        if row.id == "done":
            self.on_back(app)

    def rows(self, app):
        t = app.tr
        if self.step >= len(mm.GC_BUTTONS):
            return [text(t("melee.remap_done"), "ok"),
                    text(" ".join("%s=%s" % (k, self.map[k]) for k in mm.GC_BUTTONS), "muted"),
                    item("done", t("hint.ok"))]
        gc = mm.GC_BUTTONS[self.step]
        rows = [text(t("melee.remap_press", name=t(GC_NAMES[gc]), n=self.step + 1, total=len(mm.GC_BUTTONS)))]
        if self.dup:
            rows.append(text(t("melee.remap_dup", src=self.dup), "warn"))
        if self.map:
            rows.append(text(" ".join("%s=%s" % (k, self.map[k]) for k in mm.GC_BUTTONS if k in self.map), "muted"))
        return rows

    def hints(self, app):
        return [("A", "hint.ok")] if self.step >= len(mm.GC_BUTTONS) else [("SELECT", "hint.cancel")]


# ---------------------------------------------------------------------------------------
class MeleeModeScreen(Screen):
    """Play mode: Solo / Link with a console (2P) / Phone game room (up to 4P); the last two greyed, with the
    reason, when there is no link or room."""
    title_key = "melee.mode"
    NAMES = {"solo": "melee.mode_solo", "link": "melee.mode_link", "room": "melee.mode_room"}

    def __init__(self, root):
        Screen.__init__(self)
        self.root = root

    def on_enter(self, app):
        self.sel_id = self.root.mode(app)

    def rows(self, app):
        opts = mm.link_options(app.status)
        cur = self.root.mode(app)
        rows = []
        for m in mm.MODES:
            ok, why = opts[m]
            rows.append(item(m, app.tr(self.NAMES[m]) + ("  *" if m == cur else ""), enabled=ok))
            if not ok:
                rows.append(text(app.tr(why), "muted"))
            elif m == "link":
                rows.append(text(app.tr("melee.link_lobby_hint"), "muted"))
        return rows

    def on_accept(self, app, row):
        if not self.root.store.set("mode", row.id):
            app.info(app.tr("msg.settings_not_saved"))
        app.pop()


# ---------------------------------------------------------------------------------------
class MeleePrelaunchScreen(Screen):
    """The menu before the game starts. Auto-start after COUNTDOWN_S with the remembered choices; any button stops
    the countdown; Start game launches; B (or Start+Select) goes back to Ports."""
    title_key = "melee.prelaunch_title"
    SCREEN_NAMES = {"original": "melee.screen_original", "adaptive": "melee.screen_adaptive"}

    def __init__(self, env_file, store=None, rng=None):
        Screen.__init__(self)
        self.env_file = env_file
        self.store = store
        self.rng = rng
        self.countdown = mm.Countdown()
        self.finished = None        # "start" | "back" | "failed"

    def on_enter(self, app):
        if self.store is None:
            self.store = mm.Store(app.settings)
        self.sel_id = "start"
        self.countdown.start(app.now())

    # -- state ------------------------------------------------------------------------
    def mode(self, app):
        return mm.effective_mode(self.store.choices["mode"], mm.link_options(app.status))

    def touch(self, app=None):
        """Any button / stick movement: the countdown stops for good."""
        self.countdown.stop()

    def on_tick(self, app):
        if self.finished is None and self.countdown.done(app.now()) and not app.dialog \
                and app.screen is self:
            log.info("pre-launch: auto start")
            self.finish(app, "start")

    def finish(self, app, how):
        """Write the env file and leave the app: exit code 0 = start the game, 1 = back to Ports."""
        if self.finished:
            return
        self.countdown.stop()
        try:
            if how == "start":
                env = mm.build_env(self.store.choices, self.store.controls, app.status, rng=self.rng)
                mm.write_env_file(self.env_file, env)
                app.exit_code = 0
            else:
                mm.write_back_file(self.env_file)
                app.exit_code = 1
        except OSError as e:
            log.error("pre-launch: cannot write %s: %s", self.env_file, e)
            how = "failed"
            app.exit_code = 3
        self.finished = how
        log.info("pre-launch: %s", how)
        app.quit = True

    # -- view -------------------------------------------------------------------------
    def hints(self, app):
        return [("A", "hint.select"), ("B", "melee.hint_ports"), ("D-pad", "melee.hint_change")]

    def rows(self, app):
        t = app.tr
        rows = []
        left = self.countdown.left(app.now())
        if left is not None:
            rows.append(text(t("melee.auto_start", n=left), "ok"))
        rows.append(item("start", t("melee.start")))
        mode = self.mode(app)
        rows.append(item("mode", "%s: %s" % (t("melee.o_mode"), t(MeleeModeScreen.NAMES[mode]))))
        scr = self.store.choices["screen"]
        rows.append(item("screen", "%s: %s" % (t("melee.o_screen"), t(self.SCREEN_NAMES[scr]))))
        rows.append(text(t("melee.screen_note_adaptive" if scr == "adaptive" else "melee.screen_note_original"),
                         "warn" if scr == "adaptive" else "muted"))
        rows.append(item("controls", t("melee.controls")))
        rows.append(item("sticks", t("melee.sticks")))
        rows.append(item("options", t("melee.options")))
        rows.append(item("ports", t("melee.back_ports")))
        return rows

    # -- input ------------------------------------------------------------------------
    def on_dir(self, app, action):
        if action in (inp.LEFT, inp.RIGHT) and self.sel_id == "screen":
            vals = ("original", "adaptive")
            self.store.set("screen", vals[(vals.index(self.store.choices["screen"]) + 1) % 2])
            return True
        if action in (inp.LEFT, inp.RIGHT):
            return True
        return False

    def on_accept(self, app, row):
        i = row.id
        if i == "start":
            self.finish(app, "start")
        elif i == "mode":
            app.push(MeleeModeScreen(self))
        elif i == "screen":
            self.on_dir(app, inp.RIGHT)
        elif i == "controls":
            app.push(MeleeControlsScreen(self))
        elif i == "sticks":
            app.push(MeleeSticksScreen(self))
        elif i == "options":
            app.push(MeleeOptionsScreen(self))
        elif i == "ports":
            self.finish(app, "back")

    def on_back(self, app):
        self.finish(app, "back")
