"""Input: SDL events -> abstract actions (GameController, joystick, keyboard).

Actions: up down left right accept back exit_combo quit (+ capture, only while calibrating).

Default buttons (until calibrated): ACCEPT = the SDL GameController "A" button, BACK = "B". SDL
resolves these from the gamecontrollerdb mapping PortMaster supplies per device, so on a
PortMaster-configured console "A" is the button printed A. Raw joystick (no mapping): 0 / 1.
START always accepts, SELECT+START opens the exit prompt. The Controls screen (ui/screens.py
ControlsScreen) lets the user press the physical ACCEPT and BACK buttons; they are saved in
settings (see ui/pad.py) and then replace the defaults for that device.

Root cause of the "A is not accept" bug: an opened SDL GameController ALSO delivers the raw
joystick events of the same device, and the old mapper treated raw button 0/1 and hat/axes as
A/B/D-pad on top of the mapped cbutton events (double presses, wrong button on east-A
pads where raw numbering and SDL's positional A/B differ). Raw events of devices opened as
controllers are now ignored (selected by the SDL instance id of the event).
"""
import os
import struct

from . import sdl
from .pad import Pad

UP, DOWN, LEFT, RIGHT = "up", "down", "left", "right"
ACCEPT, BACK, EXIT_COMBO, QUIT = "accept", "back", "exit_combo", "quit"
LANG = "lang"            # Y button (or the Y key): toggle the language
STOP = "stop"            # X button (or the X key): stop a waiting / searching session (main grid)
CAPTURE = "capture"      # a physical face button was pressed while Pad.capturing (see ui/pad.py)
START, SELECT = "start", "select"   # only while Pad.raw_keys (on-screen keyboard): Start confirms, Select cancels
DIRECTIONS = (UP, DOWN, LEFT, RIGHT)

# SDL_GameControllerButton
C_A, C_B, C_X, C_Y, C_BACK, C_START = 0, 1, 2, 3, 4, 6
C_DPAD = {11: UP, 12: DOWN, 13: LEFT, 14: RIGHT}
# Raw joystick fallback (unmapped devices): common handheld layout
J_A, J_B, J_X, J_Y = 0, 1, 2, 3
J_SELECT = (6, 8)
J_START = (7, 9)
HAT = {1: UP, 2: RIGHT, 4: DOWN, 8: LEFT}
# Keyboard
K_RETURN, K_KP_ENTER, K_SPACE, K_ESCAPE, K_BACKSPACE, K_Y, K_X = 13, 0x40000058, 32, 27, 8, 121, 120
K_RIGHT, K_LEFT, K_DOWN, K_UP = 0x4000004F, 0x40000050, 0x40000051, 0x40000052
KEYS = {K_RETURN: ACCEPT, K_KP_ENTER: ACCEPT, K_SPACE: ACCEPT, K_ESCAPE: BACK,
        K_BACKSPACE: BACK, K_Y: LANG, K_X: STOP, K_UP: UP, K_DOWN: DOWN, K_LEFT: LEFT, K_RIGHT: RIGHT}

AXIS_THRESHOLD = 16000
REPEAT_DELAY = 0.40
REPEAT_RATE = 0.12


def decode(raw):
    """Decode a raw 56-byte SDL_Event into an abstract tuple or None.
    ('key', sym, down) ('cbutton', n, down) ('jbutton', n, down) ('jhat', value)
    ('jaxis', axis, value) ('caxis', axis, value) ('quit',) ('resize',) ('device',)"""
    t = struct.unpack_from("<I", raw, 0)[0]
    if t == sdl.EV_QUIT:
        return ("quit",)
    if t == sdl.EV_WINDOW:
        return ("resize",) if raw[12] in (5, 6) else None
    if t in (sdl.EV_KEYDOWN, sdl.EV_KEYUP):
        if raw[13]:       # OS key repeat: InputMapper does its own repeat
            return None
        sym = struct.unpack_from("<i", raw, 20)[0]
        return ("key", sym, t == sdl.EV_KEYDOWN)
    if t in (sdl.EV_CTRLBUTTONDOWN, sdl.EV_CTRLBUTTONUP):
        return ("cbutton", raw[12], t == sdl.EV_CTRLBUTTONDOWN)
    if t in (sdl.EV_JOYBUTTONDOWN, sdl.EV_JOYBUTTONUP):
        return ("jbutton", raw[12], t == sdl.EV_JOYBUTTONDOWN)
    if t == sdl.EV_JOYHAT:
        return ("jhat", raw[13])
    if t in (sdl.EV_JOYAXIS, sdl.EV_CTRLAXIS):
        return ("jaxis" if t == sdl.EV_JOYAXIS else "caxis", raw[12],
                struct.unpack_from("<h", raw, 16)[0])
    if t in (sdl.EV_JOYADDED, sdl.EV_CTRLADDED):
        return ("device",)
    return None


def which_of(raw):
    """SDL instance id of the device that produced a joystick/controller event, else None."""
    t = struct.unpack_from("<I", raw, 0)[0]
    if sdl.EV_JOYAXIS <= t <= sdl.EV_CTRLBUTTONUP and t != sdl.EV_JOYADDED:
        return struct.unpack_from("<i", raw, 8)[0]
    return None


class InputMapper(object):
    def __init__(self, swap_ab=None, pad=None):
        if swap_ab is None:
            swap_ab = os.environ.get("PIXELTETHER_SWAP_AB") == "1"
        self.swap_ab = swap_ab       # developer override; only affects the default (uncalibrated) mapping
        self.pad = pad if pad is not None else Pad()
        self.select_down = False
        self.held = None          # (direction, next_repeat_time)
        self._axis = {0: 0, 1: 0}
        self._hat = None

    def _press(self, name, now):
        if name in DIRECTIONS:
            self.held = (name, now + REPEAT_DELAY)
        return [name]

    def _release(self, name):
        if self.held and self.held[0] == name:
            self.held = None

    def _face(self, kind, n, which):
        """Role ('a'/'b'/None) of a face button: calibrated binding, else the default A/B."""
        role, calibrated = self.pad.role(kind, n, which)
        if self.swap_ab and not calibrated and role in ("a", "b"):
            role = "b" if role == "a" else "a"
        return role

    def _capture(self, down, kind, n, which, is_face):
        if down and is_face and self.pad.capturing:
            self.pad.last_capture = {"kind": kind, "id": n, "which": which}
            return True
        return False

    def _button(self, role, down, now):
        """role: 'a', 'b', 'select', 'start'."""
        if role == "select":
            self.select_down = down
            if down and self.pad.capturing:
                return [BACK]          # B cannot cancel while its button is being captured
            if down and getattr(self.pad, "raw_keys", False):
                return [SELECT]
            return []
        if not down:
            return []
        if role == "a":
            return [ACCEPT]
        if role == "b":
            return [BACK]
        if role == "start":
            if self.select_down:
                return [EXIT_COMBO]
            return [START] if getattr(self.pad, "raw_keys", False) else [ACCEPT]
        return []

    def _direction_change(self, new, old, now):
        out = []
        if old and old != new:
            self._release(old)
        if new and new != old:
            out += self._press(new, now)
        return out

    def feed(self, ev, now, which=None):
        """which: SDL instance id of the source device (inp.which_of(raw)); None when unknown."""
        if ev is None:
            return []
        kind = ev[0]
        if kind in ("cbutton", "jbutton", "jhat", "jaxis", "caxis") and which is not None:
            self.pad.active = which
            if kind == "jbutton" and self.pad.is_controller(which):
                return []             # the same press also arrives as a controller event
            if kind in ("jhat", "jaxis") and not self.pad.raw_nav_ok(kind, which):
                return []             # mapped D-pad/stick: the controller events do the navigation
        if kind == "quit":
            return [QUIT]
        if kind == "key":
            act = KEYS.get(ev[1])
            if act is None:
                return []
            if act in DIRECTIONS:
                if ev[2]:
                    return self._press(act, now)
                self._release(act)
                return []
            return [act] if ev[2] else []
        if kind == "cbutton":
            n, down = ev[1], ev[2]
            if n in C_DPAD:
                if down:
                    return self._press(C_DPAD[n], now)
                self._release(C_DPAD[n])
                return []
            if self._capture(down, "c", n, which, n in (C_A, C_B, C_X, C_Y)):
                return [CAPTURE]
            role = {C_BACK: "select", C_START: "start"}.get(n) or self._face("c", n, which)
            if role is None and n in (C_X, C_Y):
                return ([STOP] if n == C_X else [LANG]) if down else []   # unless the calibration gave it to accept/back
            return self._button(role, down, now) if role else []
        if kind == "jbutton":
            n, down = ev[1], ev[2]
            if self._capture(down, "j", n, which, n not in J_SELECT + J_START):
                return [CAPTURE]
            role = ("select" if n in J_SELECT else "start" if n in J_START else self._face("j", n, which))
            if role is None and n in (J_X, J_Y):
                return ([STOP] if n == J_X else [LANG]) if down else []   # raw-joystick fallback: buttons 2 / 3
            return self._button(role, down, now) if role else []
        if kind == "jhat":
            new = HAT.get(ev[1])
            old, self._hat = self._hat, new
            return self._direction_change(new, old, now)
        if kind in ("jaxis", "caxis"):
            axis, val = ev[1], ev[2]
            if axis not in self._axis:
                return []
            old_dir = self._axis_dir()
            self._axis[axis] = val
            return self._direction_change(self._axis_dir(), old_dir, now)
        return []

    def _axis_dir(self):
        x, y = self._axis[0], self._axis[1]
        if abs(y) >= abs(x) and abs(y) > AXIS_THRESHOLD:
            return DOWN if y > 0 else UP
        if abs(x) > AXIS_THRESHOLD:
            return RIGHT if x > 0 else LEFT
        return None

    def tick(self, now):
        """Auto-repeat for held directions."""
        if self.held and now >= self.held[1]:
            self.held = (self.held[0], now + REPEAT_RATE)
            return [self.held[0]]
        return []
