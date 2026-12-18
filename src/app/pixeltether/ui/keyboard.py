"""On-screen keyboard (v0.8.3): gamepad driven, reusable (Wi-Fi passwords and names now, room names later).

D-pad moves, A types the key, B deletes, X shows / hides a password (hidden by default), Y switches the layout
(abc -> ABC -> 123 -> #+=), Start confirms, Select cancels. Every printable ASCII character is reachable.
Drawn on the character grid of the layout, so it fits 320x240 and 640x480 alike (ui/tests/test_ui_keyboard.py).
Keyboard is the pure model (no SDL); KeyboardScreen puts it on screen; draw() paints it."""
from . import input as inp
from .screens import Screen

LAYOUTS = ("abc", "ABC", "123", "sym")
LAYOUT_LABEL = {"abc": "abc", "ABC": "ABC", "123": "123", "sym": "#+="}
KEYS = {
    "abc": ["1234567890", "qwertyuiop", "asdfghjkl@", "zxcvbnm-_."],
    "ABC": ["1234567890", "QWERTYUIOP", "ASDFGHJKL@", "ZXCVBNM-_."],
    "123": ["1234567890", "-/:;()$&@\"", ".,?!'_#%+=", "*<>[]{}^~|"],
    "sym": ["!\"#$%&'()*", "+,-./:;<=>", "?@[\\]^_`{|", "}~"],
}
SPECIAL = ("layout", "space", "del", "show", "ok")
KEY_W = 3                                  # columns per character key


class Keyboard(object):
    def __init__(self, text="", secret=False, max_len=63, min_len=0):
        self.text = text or ""
        self.secret = secret
        self.shown = not secret
        self.max_len, self.min_len = max_len, min_len
        self.layout = 0
        self.row, self.col = 1, 0

    # -- geometry -----------------------------------------------------------------------
    @property
    def name(self):
        return LAYOUTS[self.layout]

    def rows(self):
        return KEYS[self.name] + [SPECIAL]

    def _clamp(self):
        self.col = max(0, min(self.col, len(self.rows()[self.row]) - 1))

    def key(self):
        return self.rows()[self.row][self.col]

    def special_row(self):
        return self.row == len(self.rows()) - 1

    def move(self, d):
        rows = self.rows()
        n = len(rows)
        if d in (inp.UP, inp.DOWN):
            was_special = self.special_row()
            self.row = (self.row + (-1 if d == inp.UP else 1)) % n
            if was_special and not self.special_row():
                self.col = self.col * 2
            elif self.special_row() and not was_special:
                self.col = min(len(SPECIAL) - 1, self.col // 2)
        elif d in (inp.LEFT, inp.RIGHT):
            w = len(rows[self.row])
            self.col = (self.col + (-1 if d == inp.LEFT else 1)) % w
        self._clamp()

    # -- editing ------------------------------------------------------------------------
    def type(self, ch):
        if len(self.text) < self.max_len:
            self.text += ch

    def backspace(self):
        self.text = self.text[:-1]

    def toggle_shown(self):
        if self.secret:
            self.shown = not self.shown

    def next_layout(self):
        self.layout = (self.layout + 1) % len(LAYOUTS)
        self._clamp()

    def press(self):
        """Type the selected key; "ok" when the OK key was pressed."""
        k = self.key()
        if not self.special_row():
            self.type(k)
        elif k == "layout":
            self.next_layout()
        elif k == "space":
            self.type(" ")
        elif k == "del":
            self.backspace()
        elif k == "show":
            self.toggle_shown()
        elif k == "ok":
            return "ok"
        return None

    def display(self):
        return self.text if self.shown else "*" * len(self.text)

    def can_submit(self):
        return len(self.text) >= self.min_len


def special_labels(kb, tr):
    nxt = LAYOUTS[(kb.layout + 1) % len(LAYOUTS)]
    return [LAYOUT_LABEL[nxt], tr("kb.space"), tr("kb.del"), tr("kb.hide") if kb.shown else tr("kb.show"),
            tr("kb.ok")]


def special_widths(kb, tr):
    return [len(s) + 2 for s in special_labels(kb, tr)]


LINES = 7                                   # field, gap, 4 key rows, special row (below the title)


def fits(L, tr, kb=None):
    """Does the keyboard fit this layout in every layout / show state? (rows, columns)"""
    kb = kb or Keyboard(secret=True)
    widths = []
    for shown in (False, True):
        kb.shown = shown
        widths.append(sum(special_widths(kb, tr)))
    return L.body_lines >= LINES + 1 and L.cols >= max(10 * KEY_W, max(widths))


class KeyboardScreen(Screen):
    """A text entry screen. on_done(app, text) runs after the screen is closed with Start / OK."""
    keyboard = True

    def __init__(self, title, on_done, secret=False, min_len=0, max_len=63, text=""):
        Screen.__init__(self)
        self._title = title
        self.on_done = on_done
        self.kb = Keyboard(text, secret, max_len, min_len)

    def title(self, app):
        return self._title

    def allow_lang(self, app):
        return False                            # Y switches the keyboard layout here

    def hints(self, app):
        return [("A", "kb.h_type"), ("Start", "kb.h_ok"), ("B", "kb.h_del"), ("Select", "kb.h_cancel"),
                ("Y", "kb.h_layout")] + ([("X", "kb.h_show")] if self.kb.secret else [])

    def on_key(self, app, action):
        kb = self.kb
        if action in inp.DIRECTIONS:
            kb.move(action)
        elif action == inp.ACCEPT:
            if kb.press() == "ok":
                self.submit(app)
        elif action == inp.BACK:
            kb.backspace()
        elif action == inp.STOP:
            kb.toggle_shown()
        elif action == inp.LANG:
            kb.next_layout()
        elif action == inp.START:
            self.submit(app)
        elif action == inp.SELECT:
            app.pop()

    def submit(self, app):
        if not self.kb.can_submit():
            app.info(app.tr("kb.too_short", n=self.kb.min_len))
            return
        text = self.kb.text
        app.pop()
        self.on_done(app, text)


def draw(app, c, L, scr, top):
    """Paint the keyboard below the title (body line `top`)."""
    from .view import ACCENT, AMBER, MUTED, PANEL_HI, SELECT, TEXT
    kb, tr = scr.kb, app.tr
    grid_w = 10 * KEY_W
    x0 = L.text_x + max(0, (L.cols - grid_w) // 2) * L.cw
    # the field
    y = L.body_y + top * L.lh
    c.rect(L.text_x, y + L.s, L.cols * L.cw, L.lh - 2 * L.s, PANEL_HI)
    shown = kb.display()
    room = L.cols - 2
    shown = shown[-room:] if len(shown) > room else shown
    c.text(L.text_x + L.cw // 2, L.line_y(top), shown + "_", TEXT, L.s)
    info = LAYOUT_LABEL[kb.name] + (" " + ("*" if not kb.shown else tr("kb.visible")) if kb.secret else "")
    c.text(L.text_x + (L.cols - len(info)) * L.cw, L.line_y(top + 1), info, MUTED, L.s)
    rows = kb.rows()
    for r, keys in enumerate(rows[:-1]):
        line = top + 2 + r
        for i, ch in enumerate(keys):
            kx = x0 + i * KEY_W * L.cw
            sel = (r == kb.row and i == kb.col)
            if sel:
                c.rect(kx, L.body_y + line * L.lh, KEY_W * L.cw, L.lh, SELECT)
                c.rect(kx, L.body_y + line * L.lh + L.lh - L.s * 2, KEY_W * L.cw, L.s * 2, AMBER)
            c.text(kx + L.cw, L.line_y(line), ch, AMBER if sel else TEXT, L.s)
    line = top + 2 + len(rows) - 1
    labels, widths = special_labels(kb, tr), special_widths(kb, tr)
    sx = L.text_x + max(0, (L.cols - sum(widths)) // 2) * L.cw
    for i, (lab, w) in enumerate(zip(labels, widths)):
        sel = kb.special_row() and kb.col == i
        c.rect(sx + L.s, L.body_y + line * L.lh + L.s, w * L.cw - 2 * L.s, L.lh - 2 * L.s, SELECT if sel else PANEL_HI)
        if sel:
            c.rect(sx + L.s, L.body_y + line * L.lh + L.lh - L.s * 2, w * L.cw - 2 * L.s, L.s, AMBER)
        c.text(sx + L.cw, L.line_y(line), lab, AMBER if sel else (ACCENT if SPECIAL[i] == "ok" else TEXT), L.s)
        sx += w * L.cw
