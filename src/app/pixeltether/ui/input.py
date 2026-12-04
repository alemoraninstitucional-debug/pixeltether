"""Input: SDL events -> abstract actions (GameController, joystick, keyboard).

Actions: up down left right accept back exit_combo quit.
A/START accept, B back, SELECT+START exit prompt. SDL GameController gives positional/
label-resolved A/B; set PIXELTETHER_SWAP_AB=1 if a handheld mapping has them reversed.
"""
import os
import struct

from . import sdl

UP, DOWN, LEFT, RIGHT = "up", "down", "left", "right"
ACCEPT, BACK, EXIT_COMBO, QUIT = "accept", "back", "exit_combo", "quit"
DIRECTIONS = (UP, DOWN, LEFT, RIGHT)

# SDL_GameControllerButton
C_A, C_B, C_BACK, C_START = 0, 1, 4, 6
C_DPAD = {11: UP, 12: DOWN, 13: LEFT, 14: RIGHT}
# Raw joystick fallback (unmapped devices): common handheld layout
J_A, J_B = 0, 1
J_SELECT = (6, 8)
J_START = (7, 9)
HAT = {1: UP, 2: RIGHT, 4: DOWN, 8: LEFT}
# Keyboard
K_RETURN, K_KP_ENTER, K_SPACE, K_ESCAPE, K_BACKSPACE = 13, 0x40000058, 32, 27, 8
K_RIGHT, K_LEFT, K_DOWN, K_UP = 0x4000004F, 0x40000050, 0x40000051, 0x40000052
KEYS = {K_RETURN: ACCEPT, K_KP_ENTER: ACCEPT, K_SPACE: ACCEPT, K_ESCAPE: BACK,
        K_BACKSPACE: BACK, K_UP: UP, K_DOWN: DOWN, K_LEFT: LEFT, K_RIGHT: RIGHT}

AXIS_THRESHOLD = 16000
REPEAT_DELAY = 0.40
REPEAT_RATE = 0.12


def decode(raw):
    """Decode a raw 56-byte SDL_Event into an abstract tuple or None.
    ('key', sym, down) ('cbutton', n, down) ('jbutton', n, down) ('jhat', value)
    ('jaxis', axis, value) ('quit',) ('resize',) ('device',)"""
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
        return ("jaxis", raw[12], struct.unpack_from("<h", raw, 16)[0])
    if t in (sdl.EV_JOYADDED, sdl.EV_CTRLADDED):
        return ("device",)
    return None


class InputMapper(object):
    def __init__(self, swap_ab=None):
        if swap_ab is None:
            swap_ab = os.environ.get("PIXELTETHER_SWAP_AB") == "1"
        self.swap_ab = swap_ab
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

    def _button(self, role, down, now):
        """role: 'a', 'b', 'select', 'start'."""
        if self.swap_ab and role in ("a", "b"):
            role = "b" if role == "a" else "a"
        if role == "select":
            self.select_down = down
            return []
        if not down:
            return []
        if role == "a":
            return [ACCEPT]
        if role == "b":
            return [BACK]
        if role == "start":
            return [EXIT_COMBO] if self.select_down else [ACCEPT]
        return []

    def _direction_change(self, new, old, now):
        out = []
        if old and old != new:
            self._release(old)
        if new and new != old:
            out += self._press(new, now)
        return out

    def feed(self, ev, now):
        if ev is None:
            return []
        kind = ev[0]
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
            role = {C_A: "a", C_B: "b", C_BACK: "select", C_START: "start"}.get(n)
            return self._button(role, down, now) if role else []
        if kind == "jbutton":
            n, down = ev[1], ev[2]
            role = ("a" if n == J_A else "b" if n == J_B else
                    "select" if n in J_SELECT else "start" if n in J_START else None)
            return self._button(role, down, now) if role else []
        if kind == "jhat":
            new = HAT.get(ev[1])
            old, self._hat = self._hat, new
            return self._direction_change(new, old, now)
        if kind == "jaxis":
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
