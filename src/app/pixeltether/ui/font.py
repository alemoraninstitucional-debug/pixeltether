"""Embedded 8x16 bitmap font (Terminus, SIL OFL 1.1) covering ASCII + Spanish.

The font is monospaced, so text metrics are trivial and identical on every backend:
width = len(text) * 8 * scale, height = 16 * scale.
"""
from .font_data import FONT_H, FONT_W, GLYPHS

CELL_W = FONT_W
CELL_H = FONT_H
ATLAS_COLS = 16
FALLBACK = ord("?")

_codes = sorted(GLYPHS)
INDEX = {cp: i for i, cp in enumerate(_codes)}
_rows = {cp: bytes.fromhex(h) for cp, h in GLYPHS.items()}


def supported(ch):
    return ord(ch) in GLYPHS


def sanitize(text):
    """Replace characters the font cannot draw so layout == what is drawn."""
    return "".join(c if ord(c) in GLYPHS else "?" for c in text)


def text_width(text, scale=1):
    return len(text) * CELL_W * scale


def glyph_index(ch):
    return INDEX.get(ord(ch), INDEX[FALLBACK])


def glyph_rows(ch):
    return _rows.get(ord(ch), _rows[FALLBACK])


def atlas():
    """Return (width, height, ARGB8888 little-endian bytes) with white glyphs on transparent."""
    n = len(_codes)
    rows_n = (n + ATLAS_COLS - 1) // ATLAS_COLS
    w, h = ATLAS_COLS * CELL_W, rows_n * CELL_H
    buf = bytearray(w * h * 4)
    for cp, idx in INDEX.items():
        gx, gy = (idx % ATLAS_COLS) * CELL_W, (idx // ATLAS_COLS) * CELL_H
        for ry, bits in enumerate(_rows[cp]):
            for rx in range(CELL_W):
                if bits & (0x80 >> rx):
                    o = ((gy + ry) * w + gx + rx) * 4
                    buf[o:o + 4] = b"\xff\xff\xff\xff"
    return w, h, bytes(buf)
