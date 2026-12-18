"""Physical button identity: connected devices, the calibrated ACCEPT/BACK buttons, footer labels.

Shared by the InputMapper (which button is accept/back), the App (saving the calibration) and the
view (footer badge text). No SDL calls here: render.SDLCanvas fills `devices`.

A binding is {"kind": "c"|"j", "id": n}: "c" = SDL GameController button id (0 south, 1 east,
2 west, 3 north: positional, whatever is printed on the plastic), "j" = raw joystick button number.
Saved in settings.json under "controls":
  {"mode": "custom", "accept": binding, "back": binding, "guid": "<SDL GUID>", "name": "<device>"}
  {"mode": "default"}      # user chose to keep the default A/B (calibration not asked again)
"""
import os

# SDL_GameControllerType values that tell us how the faces are printed (A east vs A south)
_SWAP_STYLE = (5, 11, 12, 13)       # east-A families: Switch Pro, Joy-Con left/right/pair
_XBOX = (1, 2, 8, 9, 10)          # Xbox 360/One, Luna, Stadia, Shield: A south, B east
POSITION = {0: "pad.pos.south", 1: "pad.pos.east", 2: "pad.pos.west", 3: "pad.pos.north"}
FACE_NAMES = ("A", "B", "X", "Y")


def mapping_has(mapping, names):
    """True when an SDL mapping string defines every one of the given elements (e.g. 'dpup')."""
    if not mapping:
        return True               # unknown mapping: assume complete (never double up)
    have = set(p.split(":")[0] for p in mapping.split(",") if ":" in p)
    return all(n in have for n in names)


def _valid(b):
    return (isinstance(b, dict) and b.get("kind") in ("c", "j")
            and isinstance(b.get("id"), int) and not isinstance(b.get("id"), bool) and 0 <= b["id"] < 256)


class Pad(object):
    def __init__(self, controls=None):
        self.devices = {}          # SDL instance id -> {"guid", "name", "controller": bool, "type": int}
        self.active = None         # instance id of the device used last
        self.capturing = False     # Controls screen waits for a face button (mapper emits CAPTURE)
        self.raw_keys = False      # on-screen keyboard shown: the mapper emits START / SELECT of their own
        self.last_capture = None   # {"kind", "id", "which"}
        self.bindings = None       # {"a": binding, "b": binding} when calibrated
        self.guid = None
        self.name = None
        self.load(controls)

    # -- settings -----------------------------------------------------------------------
    def load(self, controls):
        self.bindings, self.guid, self.name = None, None, None
        if isinstance(controls, dict) and controls.get("mode") == "custom":
            a, b = controls.get("accept"), controls.get("back")
            if _valid(a) and _valid(b) and (a["kind"], a["id"]) != (b["kind"], b["id"]):
                self.bindings = {"a": {"kind": a["kind"], "id": a["id"]},
                                 "b": {"kind": b["kind"], "id": b["id"]}}
                self.guid = controls.get("guid") or None
                self.name = controls.get("name") or None

    def make_controls(self, accept, back):
        """Settings dict for a calibration; accept/back are captures ({"kind","id","which"})."""
        info = self.devices.get(accept.get("which")) or {}
        d = {"mode": "custom",
             "accept": {"kind": accept["kind"], "id": accept["id"]},
             "back": {"kind": back["kind"], "id": back["id"]}}
        if info.get("guid"):
            d["guid"] = info["guid"]
        if info.get("name"):
            d["name"] = info["name"]
        return d

    @property
    def calibrated(self):
        return self.bindings is not None

    # -- devices ------------------------------------------------------------------------
    def is_controller(self, which):
        return bool((self.devices.get(which) or {}).get("controller"))

    def raw_nav_ok(self, kind, which):
        """May raw hat ('jhat') / raw axis ('jaxis') events of this device navigate? Only when it is a
        plain joystick, or a controller whose mapping lacks the D-pad / left stick (then the raw
        events are the only source, so no double moves). Raw buttons are never used on controllers."""
        info = self.devices.get(which)
        if not info or not info.get("controller"):
            return True
        return not info.get("dpad", True) if kind == "jhat" else not info.get("stick", True)

    def device(self, which=None):
        which = self.active if which is None else which
        if which in self.devices:
            return self.devices[which]
        return next(iter(self.devices.values()), None) if self.devices else None

    def _applies(self, which):
        """The calibration belongs to the device it was made on (GUID); unknown device -> yes."""
        if not self.guid or which is None:
            return True
        info = self.devices.get(which)
        return not info or not info.get("guid") or info["guid"] == self.guid

    # -- roles --------------------------------------------------------------------------
    def role(self, kind, n, which=None):
        """(role, calibrated) of a face button: role is 'a' (accept), 'b' (back) or None."""
        if self.bindings and self._applies(which):
            for r in ("a", "b"):
                if self.bindings[r]["kind"] == kind and self.bindings[r]["id"] == n:
                    return r, True
            return None, True
        if kind == "c":
            return {0: "a", 1: "b"}.get(n), False
        return {0: "a", 1: "b"}.get(n), False        # raw joystick default: 0 / 1

    # -- footer label -------------------------------------------------------------------
    def label(self, role, tr):
        """Text of the footer badge for role 'A' (accept) / 'B' (back); other labels pass through."""
        if role not in ("A", "B"):
            return role
        r = role.lower()
        if not self.bindings:
            return role                      # defaults: SDL labels A / B
        b = self.bindings[r]
        if b["kind"] == "c" and b["id"] in POSITION:
            info = self.device() or {}
            t = info.get("type", 0)
            if t in _SWAP_STYLE or t in _XBOX:
                n = b["id"]
                if t in _SWAP_STYLE and os.environ.get("SDL_GAMECONTROLLER_USE_BUTTON_LABELS") == "0":
                    n = {0: 1, 1: 0, 2: 3, 3: 2}[n]          # labels hint off: SDL ids are positional
                return FACE_NAMES[n]
            return tr(POSITION[b["id"]])        # unknown layout: say where it is
        return tr("pad.raw", n=b["id"])
