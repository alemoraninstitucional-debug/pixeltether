"""Responsive layout: pure geometry, no SDL. Integer font scaling chosen from the real size."""
from .font import CELL_H, CELL_W

MAX_CONTENT_COLS = 60
MAX_SCALE = 8


def metrics(s):
    return {
        "cw": CELL_W * s, "ch": CELL_H * s, "margin": 4 * s, "pad": 2 * s,
        "lh": CELL_H * s + 2 * s,
    }


def header_lines(w, s, header_cols):
    """1 when logo+title+tagline+indicator fit on one line, else 2 (tagline on its own line)."""
    m = metrics(s)
    return 1 if (w - 2 * m["margin"]) // m["cw"] >= header_cols else 2


def choose_scale(w, h, nrows, min_cols, header_cols=0):
    """Largest integer scale at which `nrows` single-line rows and `min_cols` columns fit."""
    for s in range(MAX_SCALE, 0, -1):
        m = metrics(s)
        header = m["ch"] * header_lines(w, s, header_cols) + 2 * m["pad"]
        footer = m["ch"] + 2 * m["pad"]
        body_h = h - header - footer - 2 * m["pad"]
        content_w = min(w - 2 * m["margin"], MAX_CONTENT_COLS * m["cw"])
        cols = (content_w - 2 * m["pad"]) // m["cw"]
        if body_h // m["lh"] >= nrows and cols >= min_cols:
            return s
    return 1


def wrap(text, cols):
    """Word-wrap to `cols` columns; words longer than a line are hard-broken."""
    cols = max(1, cols)
    out = []
    for para in str(text).split("\n"):
        line = ""
        for word in para.split(" "):
            while len(word) > cols:
                if line:
                    out.append(line)
                    line = ""
                out.append(word[:cols])
                word = word[cols:]
            if not line:
                line = word
            elif len(line) + 1 + len(word) <= cols:
                line += " " + word
            else:
                out.append(line)
                line = word
        out.append(line)
    return out


class Layout:
    def __init__(self, w, h, nrows=9, min_cols=28, header_cols=38):
        self.w, self.h = int(w), int(h)
        self.s = choose_scale(self.w, self.h, nrows, min_cols, header_cols)
        m = metrics(self.s)
        self.cw, self.ch, self.margin, self.pad, self.lh = m["cw"], m["ch"], m["margin"], m["pad"], m["lh"]
        self.header_two_line = header_lines(self.w, self.s, header_cols) == 2
        self.header_h = self.ch * (2 if self.header_two_line else 1) + 2 * self.pad
        self.footer_h = self.ch + 2 * self.pad
        self.footer_y = self.h - self.footer_h
        self.content_w = min(self.w - 2 * self.margin, MAX_CONTENT_COLS * self.cw)
        self.content_x = (self.w - self.content_w) // 2
        self.cols = (self.content_w - 2 * self.pad) // self.cw       # text columns in a panel
        self.body_y = self.header_h + self.pad
        self.body_h = self.footer_y - self.pad - self.body_y
        self.body_lines = max(1, self.body_h // self.lh)
        self.text_x = self.content_x + self.pad

    def text_w(self, text):
        return len(text) * self.cw

    def wrap(self, text, cols=None):
        return wrap(text, self.cols if cols is None else cols)

    def line_y(self, i):
        return self.body_y + i * self.lh + (self.lh - self.ch) // 2

    def header_plan(self, title, tagline, state_text):
        """Decide what fits on the single header line. Returns dict of booleans."""
        total = (self.w - 2 * self.margin) // self.cw
        logo, gap = 2, 1
        base = logo + len(title)
        plan = {"tagline": False, "state_text": False, "dot": True, "line2": self.header_two_line}
        if self.header_two_line:
            plan["tagline"] = total >= len(tagline)
            if state_text and total >= base + gap + len(state_text) + 2:
                plan["state_text"] = True
        elif total >= base + gap + len(tagline) + 2:
            plan["tagline"] = True
            if state_text and total >= base + gap + len(tagline) + 2 + len(state_text) + 1:
                plan["state_text"] = True
        elif total < base + 2:
            plan["dot"] = False
        return plan
