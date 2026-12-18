"""Melee pre-launch menu: the choices, presets, stick maths, countdown and the env file (no SDL, no screens).

Opening Melee from Ports runs `ptctl melee-prelaunch` (backend/melee.py), which starts the app in pre-launch mode
(ui/runner.py --melee-prelaunch --melee-env FILE). The menu (ui/melee_screens.py) edits these choices, the app
writes FILE and exits: 0 = start the game, 1 = back to Ports. The launcher helper sources FILE, so the game gets:

  PT_MELEE_MODE=solo|link|room          PT_MELEE_SCREEN=original|adaptive      PT_MELEE_PERF=auto|quality|performance
  PT_MELEE_DEADZONE=0..30 (percent)     PT_MELEE_STICK_RANGE=0.5..1.0 (fraction of the raw throw that reads as full)
  PT_MELEE_DPAD_STICK=0|1               PT_MELEE_CSTICK=right|buttons (hold Z + X/B/Y/A)  PT_MELEE_TRIGGER=full|light
  PT_MELEE_TRIGGER_THRESHOLD=0..255     PT_MELEE_RUMBLE=0|1                    PT_MELEE_SHOW_FPS=0|1
  PT_MELEE_VOLUME_MUSIC=0..100          PT_MELEE_VOLUME_SFX=0..100
  PT_MELEE_MAP="X=Z,Z=X"  pairs IN=OUT in GameCube names (A B X Y Z L R START UP DOWN LEFT RIGHT): the button the
      port's input layer (Aurora) reports for a physical button -> the button the game gets. Aurora's fixed table:
      south A, east B, west X, north Y, R1 Z, L2 L, R2 R, Start, D-pad; L1, L3 and R3 reach no GameCube button, so they
      are not offered as sources. Local only: applied to this console's pad before it is shared.
  link:  MELEE_ONLINE_ROLE=host|join  MELEE_ONLINE_PEER=<ip>  MELEE_ONLINE_PORT=0|1 (GameCube port)  MELEE_ONLINE_DELAY=1..8
         (the delay only on the host: the guest follows it)  MELEE_TEST_SEED=<n> (the host picks it)
  room:  MELEE_ONLINE_ROLE=room    PT_MELEE_ROOM=<ip>:<port> (TODO hook room_address(); left out until it answers)
  PT_MELEE_BACK=1 alone in the file: the user chose "back to Ports".
"""
import math
import os
import random
import re

COUNTDOWN_S = 8
SCREENS = ("original", "adaptive")
MODES = ("solo", "link", "room")
PERFS = ("auto", "quality", "performance")
PRESETS = ("gamecube", "swapped", "jump", "custom")
TRIGGERS = ("full", "light")
CSTICKS = ("right", "buttons")
GC_BUTTONS = ("A", "B", "X", "Y", "Z", "L", "R", "START", "UP", "DOWN", "LEFT", "RIGHT")
SOURCES = ("A", "B", "X", "Y", "R1", "L2", "R2", "START", "UP", "DOWN", "LEFT", "RIGHT")
# physical source -> the GameCube button Aurora reports for it (aurora lib/dolphin/pad/pad.cpp default tables)
AURORA_GC = {"A": "A", "B": "B", "X": "X", "Y": "Y", "R1": "Z", "L2": "L", "R2": "R", "START": "START",
             "UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT"}
DELAYS = ("auto", 1, 2, 3, 4, 5, 6, 7, 8)
ROOM_PORT = 47775        # phone game room (contract.SERVER_PORT)
LINK_TURNS = 16.67       # ms per frame at 60 Hz

PRESET_MAPS = {
    # GameCube-like: face buttons as printed, Z on the right shoulder, the triggers on L2 / R2
    "gamecube": {"A": "A", "B": "B", "X": "X", "Y": "Y", "Z": "R1", "L": "L2", "R": "R2", "START": "START",
                 "UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT"},
    # the two pairs of face buttons swapped (A/B and X/Y)
    "swapped": {"A": "B", "B": "A", "X": "Y", "Y": "X", "Z": "R1", "L": "L2", "R": "R2", "START": "START",
                "UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT"},
    # jump (X) on the right shoulder, Z on the west button: jump without leaving the stick hand's thumb off A/B
    "jump": {"A": "A", "B": "B", "X": "R1", "Y": "Y", "Z": "X", "L": "L2", "R": "R2", "START": "START",
             "UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT"},
}

DEFAULTS = {"screen": "original", "mode": "solo", "perf": "auto", "show_fps": False, "rumble": True,
            "volume_music": 100, "volume_sfx": 100, "delay": "auto"}
CONTROL_DEFAULTS = {"preset": "gamecube", "map": None, "deadzone": 10, "range": 100, "dpad_stick": False,
                    "cstick": "right", "trigger": "full", "threshold": 30}

SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.,=:/+ -]{0,200}$")
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,40}$")


# ------------------------------------------------------------------ saved choices
def console_model():
    """This console's model name (device tree), used to keep the controls per model."""
    if os.environ.get("PT_MELEE_MODEL"):
        return os.environ["PT_MELEE_MODEL"][:64]
    for p in ("/proc/device-tree/model", "/sys/firmware/devicetree/base/model"):
        try:
            with open(p, "rb") as f:
                m = f.read(128).replace(b"\x00", b"").decode("utf-8", "replace").strip()
            if m:
                return m[:64]
        except OSError:
            continue
    return "unknown"


def _clamp(v, lo, hi, default):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _pick(v, allowed, default):
    return v if v in allowed else default


def valid_map(m):
    """A custom map {GC button: source} or None when it is not a complete valid one."""
    if not isinstance(m, dict) or set(m) != set(GC_BUTTONS):
        return None
    if not all(isinstance(v, str) and v in SOURCES for v in m.values()):
        return None
    return {k: m[k] for k in GC_BUTTONS}


def game_map(mp):
    """{GC target: physical source} -> the game's PT_MELEE_MAP: "IN=OUT" pairs in Aurora's GameCube names; identity
    pairs and sources Aurora does not report are left out (a missing button keeps its own meaning)."""
    pairs = []
    for target in GC_BUTTONS:
        src = AURORA_GC.get(mp.get(target))
        if src and src != target:
            pairs.append("%s=%s" % (src, target))
    return ",".join(pairs)


def effective_map(controls):
    """{GC button: source} the controls stand for: the preset's map, or the user's own for Custom."""
    c = controls
    if c.get("preset") == "custom" and c.get("map"):
        return dict(c["map"])
    return dict(PRESET_MAPS.get(c.get("preset"), PRESET_MAPS["gamecube"]))


def clean_choices(raw):
    raw = raw if isinstance(raw, dict) else {}
    d = dict(DEFAULTS)
    d["screen"] = _pick(raw.get("screen"), SCREENS, d["screen"])
    d["mode"] = _pick(raw.get("mode"), MODES, d["mode"])
    d["perf"] = _pick(raw.get("perf"), PERFS, d["perf"])
    d["show_fps"] = bool(raw.get("show_fps", d["show_fps"]))
    d["rumble"] = bool(raw.get("rumble", d["rumble"]))
    d["volume_music"] = _clamp(raw.get("volume_music"), 0, 100, d["volume_music"])
    d["volume_sfx"] = _clamp(raw.get("volume_sfx"), 0, 100, d["volume_sfx"])
    d["delay"] = raw.get("delay") if raw.get("delay") in DELAYS else "auto"
    return d


def clean_controls(raw):
    raw = raw if isinstance(raw, dict) else {}
    d = dict(CONTROL_DEFAULTS)
    d["preset"] = _pick(raw.get("preset"), PRESETS, d["preset"])
    d["map"] = valid_map(raw.get("map"))
    if d["preset"] == "custom" and d["map"] is None:
        d["preset"] = "gamecube"
    d["deadzone"] = _clamp(raw.get("deadzone"), 0, 30, d["deadzone"])
    d["range"] = _clamp(raw.get("range"), 50, 100, d["range"])
    d["dpad_stick"] = bool(raw.get("dpad_stick", d["dpad_stick"]))
    d["cstick"] = _pick(raw.get("cstick"), CSTICKS, d["cstick"])
    d["trigger"] = _pick(raw.get("trigger"), TRIGGERS, d["trigger"])
    d["threshold"] = _clamp(raw.get("threshold"), 5, 95, d["threshold"])
    return d


class Store(object):
    """The remembered choices, in the app's own settings (settings.json "melee"): general choices once, the
    controls per console model."""

    def __init__(self, settings, model=None):
        self.settings = settings
        self.model = model or console_model()
        data = settings.data.get("melee") if isinstance(settings.data.get("melee"), dict) else {}
        self.choices = clean_choices(data.get("choices"))
        ctl = data.get("controls") if isinstance(data.get("controls"), dict) else {}
        self.controls = clean_controls(ctl.get(self.model))

    def save(self):
        data = self.settings.data.get("melee") if isinstance(self.settings.data.get("melee"), dict) else {}
        ctl = data.get("controls") if isinstance(data.get("controls"), dict) else {}
        ctl = dict(ctl)
        ctl[self.model] = dict(self.controls)
        for k in sorted(ctl)[:-16]:               # a few models at most
            if k != self.model:
                del ctl[k]
        self.settings.data["melee"] = {"choices": dict(self.choices), "controls": ctl}
        return self.settings.save()

    def set(self, key, value):
        self.choices = clean_choices(dict(self.choices, **{key: value}))
        return self.save()

    def set_control(self, key, value):
        self.controls = clean_controls(dict(self.controls, **{key: value}))
        return self.save()

    def set_map(self, mapping):
        self.controls = clean_controls(dict(self.controls, preset="custom", map=mapping))
        return self.save()

    def pad_map(self):
        return effective_map(self.controls)


# ------------------------------------------------------------------ the link: what can be played
def link_options(status):
    """{mode: (available, reason key or None)} from the link daemon's status."""
    st = status or {}
    up = st.get("state") == "connected"
    phone = st.get("peer_kind") == "android_host"
    out = {"solo": (True, None)}
    if not up:
        out["link"] = (False, "melee.why_no_link")
        out["room"] = (False, "melee.why_no_room")
    elif phone:
        out["link"] = (False, "melee.why_phone")
        out["room"] = (True, None)
    else:
        out["link"] = (True, None)
        out["room"] = (False, "melee.why_console")
    return out


def effective_mode(mode, options):
    """The remembered mode when it can be played now, else Solo."""
    return mode if mode in options and options[mode][0] else "solo"


def auto_delay(status):
    """Online input delay in frames from the measured round trip (host only); 2 when nothing was measured."""
    st = status or {}
    try:
        rtt = float(st.get("rtt_ms"))
        jit = float(st.get("jitter_ms") or 0.0)
    except (TypeError, ValueError):
        return 2
    return max(1, min(8, int(math.ceil((rtt / 2.0 + jit) / LINK_TURNS)) + 1))


def link_session_env(status, role):
    """TODO: how the host's seed (and the host's save) reaches the guest over our link. Until the link carries it
    this adds nothing, so a guest starts without MELEE_TEST_SEED and the port's own session negotiation applies."""
    return {}


def room_address(status):
    """TODO: the phone game room's "<ip>:<port>" for PT_MELEE_ROOM (the room's own address lookup is not wired to the
    link status yet). None = PT_MELEE_ROOM is left out and the game finds the room by itself."""
    return None


# ------------------------------------------------------------------ the env file
def build_env(choices, controls, status=None, options=None, rng=None):
    """{NAME: value} for the game. choices / controls: clean_choices / clean_controls results."""
    st = status or {}
    options = options if options is not None else link_options(st)
    mode = effective_mode(choices["mode"], options)
    c = clean_controls(controls)
    mp = effective_map(c)
    env = {"PT_MELEE_MODE": mode, "PT_MELEE_SCREEN": choices["screen"], "PT_MELEE_PERF": choices["perf"],
           "PT_MELEE_DEADZONE": str(c["deadzone"]), "PT_MELEE_STICK_RANGE": "%.2f" % (c["range"] / 100.0),
           "PT_MELEE_DPAD_STICK": "1" if c["dpad_stick"] else "0", "PT_MELEE_CSTICK": c["cstick"],
           "PT_MELEE_TRIGGER": c["trigger"], "PT_MELEE_TRIGGER_THRESHOLD": str(int(round(c["threshold"] * 255 / 100.0))),
           "PT_MELEE_MAP": game_map(mp),
           "PT_MELEE_RUMBLE": "1" if choices["rumble"] else "0",
           "PT_MELEE_SHOW_FPS": "1" if choices["show_fps"] else "0",
           "PT_MELEE_VOLUME_MUSIC": str(choices["volume_music"]), "PT_MELEE_VOLUME_SFX": str(choices["volume_sfx"]),
           "PT_MELEE_BACK": "0"}
    if mode == "room" and st.get("peer_ip"):
        env["MELEE_ONLINE_ROLE"] = "room"
        addr = room_address(st)
        if addr:
            env["PT_MELEE_ROOM"] = addr
        d = choices["delay"]
        env["MELEE_ONLINE_DELAY"] = str(auto_delay(st) if d == "auto" else d)
        env.update(link_session_env(st, "room"))
    elif mode == "link" and st.get("peer_ip"):
        # Two linked consoles share one network, so the port's own lobby finds the other one (Z on the character
        # select screen: host / join); it also hands the host's seed and save to the guest. Starting the session
        # straight from here (MELEE_ONLINE_ROLE=host|join, MELEE_ONLINE_PORT=0|1) needs that seed and save carried over
        # our link first: link_session_env() is that hook and stays empty until it does.
        extra = link_session_env(st, "host" if st.get("role") == "host" else "join")
        if extra:
            env.update(extra)
    return env


def render_env(env):
    """The text of the env file: `export NAME='value'`, one per line. Anything with an odd name or value is dropped,
    so nothing can inject shell code through a setting."""
    lines = []
    for k, v in env.items():
        v = str(v)
        if NAME_RE.match(k) and SAFE_VALUE.match(v):
            lines.append("export %s='%s'" % (k, v))
    return "\n".join(lines) + "\n"


def write_env_file(path, env):
    tmp = "%s.tmp%d" % (path, os.getpid())
    with open(tmp, "w") as f:
        f.write(render_env(env))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_back_file(path):
    write_env_file(path, {"PT_MELEE_BACK": "1"})


# ------------------------------------------------------------------ countdown
class Countdown(object):
    """The auto-start timer: runs from `start`, any input stops it for good, `done` when it ran out."""

    def __init__(self, seconds=COUNTDOWN_S):
        self.seconds = seconds
        self.t0 = None
        self.stopped = False

    def start(self, now):
        self.t0 = now
        self.stopped = False

    def stop(self):
        self.stopped = True

    @property
    def running(self):
        return self.t0 is not None and not self.stopped

    def left(self, now):
        """Whole seconds still shown (8 .. 1), 0 when over; None when not running."""
        if not self.running:
            return None
        return max(0, int(math.ceil(self.seconds - (now - self.t0))))

    def done(self, now):
        return self.running and now - self.t0 >= self.seconds


# ------------------------------------------------------------------ pad events and stick maths
SDL_C_BUTTONS = {0: "A", 1: "B", 2: "X", 3: "Y", 4: "SELECT", 6: "START", 7: "L3", 8: "R3", 9: "L1", 10: "R1",
                 11: "UP", 12: "DOWN", 13: "LEFT", 14: "RIGHT"}
RAW_BUTTONS = {0: "A", 1: "B", 2: "X", 3: "Y", 4: "L1", 5: "R1", 6: "SELECT", 7: "START", 8: "SELECT", 9: "START",
               10: "L3", 11: "R3"}
TRIGGER_AXES = {4: "L2", 5: "R2"}
AXIS_FULL = 32767.0
TRIGGER_ON = 0.5          # fraction of an analog trigger's travel that counts as pressed in the pad test


def decode_pad_event(ev, controller):
    """('button', NAME, down) | ('axis', name, value -1..1) | None, from an input.decode() tuple.
    controller: the device is opened as an SDL GameController (else raw joystick numbering)."""
    if not ev:
        return None
    k = ev[0]
    if controller and k == "cbutton":
        n = SDL_C_BUTTONS.get(ev[1])
        return ("button", n, ev[2]) if n else None
    if not controller and k == "jbutton":
        n = RAW_BUTTONS.get(ev[1])
        return ("button", n, ev[2]) if n else None
    if controller and k == "caxis":
        if ev[1] in TRIGGER_AXES:
            return ("axis", TRIGGER_AXES[ev[1]], max(0.0, ev[2] / AXIS_FULL))
        name = {0: "lx", 1: "ly", 2: "rx", 3: "ry"}.get(ev[1])
        return ("axis", name, max(-1.0, min(1.0, ev[2] / AXIS_FULL))) if name else None
    if not controller and k == "jaxis":
        name = {0: "lx", 1: "ly", 2: "rx", 3: "ry"}.get(ev[1])
        return ("axis", name, max(-1.0, min(1.0, ev[2] / AXIS_FULL))) if name else None
    if not controller and k == "jhat":
        return ("hat", ev[1], True)
    return None


def stick_process(x, y, deadzone, full_range):
    """Radial dead zone and outer range: (x, y) in -1..1 -> the vector the game gets, still -1..1.
    deadzone / full_range in percent: a push shorter than the dead zone reads 0, a push of `full_range` percent of
    the raw throw reads full."""
    mag = math.hypot(x, y)
    dz, rng = max(0.0, deadzone / 100.0), max(0.05, full_range / 100.0)
    if mag <= dz or mag == 0:
        return 0.0, 0.0
    hi = max(rng, dz + 0.01)
    scaled = min(1.0, (mag - dz) / (hi - dz))
    return x / mag * scaled, y / mag * scaled


def dpad_vector(held):
    """The main-stick vector of the D-pad when it stands in for the stick: held = set of UP DOWN LEFT RIGHT."""
    x = (1 if "RIGHT" in held else 0) - (1 if "LEFT" in held else 0)
    y = (1 if "DOWN" in held else 0) - (1 if "UP" in held else 0)
    if x and y:
        x, y = x * 0.7071, y * 0.7071
    return float(x), float(y)


class RangeProbe(object):
    """Outer-range calibration: the user turns the stick once and lets go. Done when the stick is back near the
    centre after having travelled far; the result is the largest push seen, as a percent."""
    FAR = 0.55
    HOME = 0.12

    def __init__(self):
        self.x = self.y = 0.0
        self.peak = 0.0
        self.done = False

    def feed(self, name, value):
        if self.done:
            return
        if name == "lx":
            self.x = value
        elif name == "ly":
            self.y = value
        else:
            return
        mag = math.hypot(self.x, self.y)
        self.peak = max(self.peak, mag)
        if self.peak >= self.FAR and mag <= self.HOME:
            self.done = True

    @property
    def result(self):
        """Percent for PT_MELEE_STICK_RANGE (50..100): a full push of a stick that reaches `peak` reads full."""
        return max(50, min(100, int(round(min(self.peak, 1.0) * 100))))
