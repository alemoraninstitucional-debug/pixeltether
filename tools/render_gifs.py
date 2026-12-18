#!/usr/bin/env python3
"""Render the README pictures of Pixelthe, the PixelTether mascot (the bouncing purple handheld of the update
dialog), with the app's own drawing code: ui/buddy.py (sprite, faces, bounce) and ui/art.py (palette, plugs,
OTG adapter, bolt, Wi-Fi waves). Standard library only: a tiny GIF89a (LZW) encoder and a PNG writer.

    python3 tools/render_gifs.py [outdir]        (default: assets/)

Outputs (transparent background, crisp pixels, looping GIFs; each must stay under 300 KB):
  pixelthe.gif              Pixelthe bouncing (ui/buddy.py draw(), mode "happy")
  pixelthe-scared.gif       scared Pixelthe of the cable warnings (mode "scared": shiver + sweat drop)
  pixelthe-logo.png         logo: Pixelthe with a USB cable curling out of its port (README header)
  pixelthe-logo-512.png     the same, 512 x 512 (social preview)
  pixelthe-logo.gif         small animated logo
  cable-otg-dc.gif          OTG gives power -> DC receives; OTG to OTG crossed out
  cable-otg-adapter.gif     OTG adapter + USB-A to USB-C cable into the other console's DC port
  l2-ingame.gif             in game: R2 on both consoles, "Waiting...", then linked and playing
  wifi-rooms.gif            Wi-Fi rooms found: floating Pixelthes (mode "float"), the selected room glows + sparkles
Same input, same bytes: no clock, no randomness.
"""
import math
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src", "app", "pixeltether"))
from ui import art, buddy  # noqa: E402

LIMIT = 300 * 1024
VERIFY = "--verify" in sys.argv
RED = (255, 110, 130)
TEAL = art.WIFI
WHITE = art.WHITE


# ------------------------------------------------------------------ canvas (the subset of Canvas the art uses)
class Canvas(object):
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.px = [None] * (w * h)

    def rect(self, x, y, w, h, color):
        x, y, w, h = int(x), int(y), int(w), int(h)
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.w, x + w), min(self.h, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        color = tuple(int(v) for v in color[:3])
        row = [color] * (x1 - x0)
        for yy in range(y0, y1):
            self.px[yy * self.w + x0:yy * self.w + x1] = row


# ------------------------------------------------------------------ 3x5 pixel font, outlined (readable on light and dark)
GLYPHS = {
    "A": ".#. #.# ### #.# #.#", "B": "##. #.# ##. #.# ##.", "C": ".## #.. #.. #.. .##", "D": "##. #.# #.# #.# ##.",
    "E": "### #.. ##. #.. ###", "F": "### #.. ##. #.. #..", "G": ".## #.. #.# #.# .##", "H": "#.# #.# ### #.# #.#",
    "I": "### .#. .#. .#. ###", "K": "#.# #.# ##. #.# #.#", "L": "#.. #.. #.. #.. ###", "M": "#.# ### ### #.# #.#",
    "N": "##. #.# #.# #.# #.#", "O": ".#. #.# #.# #.# .#.", "P": "##. #.# ##. #.. #..", "R": "##. #.# ##. #.# #.#",
    "S": ".## #.. .#. ..# ##.", "T": "### .#. .#. .#. .#.", "U": "#.# #.# #.# #.# ###", "V": "#.# #.# #.# #.# .#.",
    "W": "#.# #.# ### ### #.#", "X": "#.# #.# .#. #.# #.#", "Y": "#.# #.# .#. .#. .#.", "0": "### #.# #.# #.# ###",
    "2": "##. ..# .#. #.. ###", "5": "### #.. ##. ..# ##.", ".": "... ... ... ... .#.", "!": ".#. .#. .#. ... .#.",
    "-": "... ... ### ... ...", ">": "#.. .#. ..# .#. #..", "/": "..# ..# .#. #.. #..", "+": "... .#. ### .#. ...",
    "=": "... ### ... ### ...", "?": "##. ..# .#. ... .#.", " ": "... ... ... ... ...",
}
FONT = {k: v.replace(" ", "") for k, v in GLYPHS.items()}
for _k, _v in FONT.items():
    assert len(_v) == 15, _k


def text_w(s, f):
    return (len(s) * 4 - 1) * f


def text(c, x, y, s, f, color, outline=art.INK):
    """Centred-capable pixel text: f = pixel size; a 1-pixel ink outline keeps it readable on any page."""
    for pass_ in (0, 1):
        for i, ch in enumerate(s.upper()):
            g = FONT.get(ch, FONT["?"])
            gx = x + i * 4 * f
            for r in range(5):
                for k in range(3):
                    if g[r * 3 + k] == "#":
                        if pass_ == 0:
                            c.rect(gx + k * f - f, y + r * f - f, 3 * f, 3 * f, outline)
                        else:
                            c.rect(gx + k * f, y + r * f, f, f, color)


def text_c(c, cx, y, s, f, color):
    text(c, cx - text_w(s, f) // 2, y, s, f, color)


# ------------------------------------------------------------------ Pixelthe pieces (ui/buddy.py sprite and faces)
def colors_for(body):
    return dict(buddy.COLORS, B=body, h=art.mix(body, WHITE, 0.35))


def pixelthe(c, x, y, u, body=None, face="happy"):
    """Pixelthe standing with its top-left corner at (x, y); returns its bottom port (px, py)."""
    col = colors_for(body or buddy.BODY)
    buddy._blit(c, buddy.RUNS, x, y, u, u, col)
    buddy._blit(c, buddy.FACE_RUNS[face], x + buddy.LCD_AT[0] * u, y + buddy.LCD_AT[1] * u, u, u, col)
    return x + (buddy.W // 2 - 1) * u, y + buddy.H * u


def shadow(c, cx, y, u, k=1.0):
    sw = int(buddy.W * u * 0.85 * k)
    c.rect(cx - sw // 2, y + u // 2, sw, u, buddy.SHADOW)


def hop(i, n, h):
    """units lifted at frame i of n (one bounce per loop)"""
    return int(round(h * max(0.0, math.sin(math.pi * 2 * i / n))))


def cells(c, u, pts, color=art.CABLE):
    """Unit-grid polyline (Bresenham between the points), one unit thick."""
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            c.rect(x0 * u, y0 * u, u, u, color)
            if (x0, y0) == (x1, y1):
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy


def heart(c, x, y, u, color=art.HEART):
    art.blit(c, x, y, u, art.HEART_ICON, {"H": color})


def star(c, x, y, u, k, color):
    buddy._spark(c, x, y, u, k, color)


def cross(c, cx, cy, u, n, color=RED):
    for i in range(-n, n + 1):
        c.rect(cx + i * u - u, cy + i * u - u, 2 * u, 2 * u, color)
        c.rect(cx + i * u - u, cy - i * u - u, 2 * u, 2 * u, color)


def link_button(c, x, y, u, pressed):
    """The R2 shoulder button: amber and lowered when pressed."""
    dy = u if pressed else 0
    body = art.AMBER if pressed else art.mix(art.PLUG, WHITE, 0.25)
    c.rect(x + u, y + dy, 9 * u, u, art.INK)
    c.rect(x, y + u + dy, 11 * u, 6 * u, art.INK)
    c.rect(x + u, y + u + dy, 9 * u, 5 * u, body)
    f = max(1, u - 1)
    text(c, x + (11 * u - text_w("R2", f)) // 2, y + u + dy + (5 * u - 5 * f) // 2, "R2", f, art.INK, outline=body)


# ------------------------------------------------------------------ encoders
def lzw(data, mcs):
    """GIF LZW: codes LSB first, code size grows at the same point as in the decoder, clear when full."""
    clear, eoi = 1 << mcs, (1 << mcs) + 1
    out = bytearray()
    acc = nbits = 0

    def put(code, size):
        nonlocal acc, nbits
        acc |= code << nbits
        nbits += size
        while nbits >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nbits -= 8
    table, nxt, cs = {}, eoi + 1, mcs + 1
    put(clear, cs)
    w = data[0]
    for k in data[1:]:
        code = table.get((w, k))
        if code is not None:
            w = code
            continue
        put(w, cs)
        if nxt >= (1 << cs) and cs < 12:
            cs += 1
        if nxt < 4096:
            table[(w, k)] = nxt
            nxt += 1
        else:
            put(clear, cs)
            table, nxt, cs = {}, eoi + 1, mcs + 1
        w = k
    put(w, cs)
    if nxt >= (1 << cs) and cs < 12:
        cs += 1
    put(eoi, cs)
    if nbits:
        out.append(acc & 0xFF)
    return bytes(out)


def unlzw(data, mcs):
    """Decoder (only for --verify): returns the index list."""
    clear, eoi = 1 << mcs, (1 << mcs) + 1
    pos, out = 0, []
    cs, tbl, prev = mcs + 1, None, None
    while True:
        code = 0
        for b in range(cs):
            code |= ((data[(pos + b) >> 3] >> ((pos + b) & 7)) & 1) << b
        pos += cs
        if code == clear:
            tbl, cs, prev = [[i] for i in range(clear)] + [None, None], mcs + 1, None
            continue
        if code == eoi:
            return out
        if prev is None:
            entry = tbl[code]
        else:
            entry = tbl[code] if code < len(tbl) else prev + [prev[0]]
            if len(tbl) < 4096:
                tbl.append(prev + [entry[0]])
                if len(tbl) == (1 << cs) and cs < 12:
                    cs += 1
        out += entry
        prev = entry


def write_gif(path, frames, delays):
    """frames: Canvas list (same size); None pixels are transparent (index 0)."""
    w, h = frames[0].w, frames[0].h
    pal = [None]
    index = {None: 0}
    for f in frames:
        for p in f.px:
            if p not in index:
                index[p] = len(pal)
                pal.append(p)
    assert len(pal) <= 256, "too many colours (%d)" % len(pal)
    bits = max(2, (len(pal) - 1).bit_length())
    size = 1 << bits
    out = bytearray(b"GIF89a" + struct.pack("<HHBBB", w, h, 0x80 | 0x70 | (bits - 1), 0, 0))
    for p in pal + [None] * (size - len(pal)):
        out += bytes(p or (0, 0, 0))
    out += b"\x21\xFF\x0BNETSCAPE2.0\x03\x01\x00\x00\x00"           # loop forever
    for f, d in zip(frames, delays):
        out += b"\x21\xF9\x04" + struct.pack("<BHBB", 0x08 | 0x01, d, 0, 0)   # restore to background, transparent 0
        out += b"\x2C" + struct.pack("<HHHHB", 0, 0, w, h, 0)
        idx = [index[p] for p in f.px]
        data = lzw(idx, bits)
        if VERIFY:
            assert unlzw(data, bits) == idx, "LZW round trip failed: %s" % path
        out.append(bits)
        for i in range(0, len(data), 255):
            blk = data[i:i + 255]
            out += bytes([len(blk)]) + blk
        out += b"\x00"
    out += b"\x3B"
    with open(path, "wb") as fh:
        fh.write(out)
    return len(out)


def write_png(path, cv):
    raw = bytearray()
    for y in range(cv.h):
        raw.append(0)
        for p in cv.px[y * cv.w:(y + 1) * cv.w]:
            raw += bytes(p) + b"\xff" if p else b"\x00\x00\x00\x00"

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", cv.w, cv.h, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(data)
    return len(data)


# ------------------------------------------------------------------ pictures
def pic_bounce():
    """Pixelthe bouncing: ui/buddy.draw() itself, mode happy, one exact period."""
    u = 4
    period = buddy.MOTION["happy"][0]
    n = 25
    gh = buddy.needed_units("happy", False) * u
    frames = []
    for i in range(n):
        c = Canvas((buddy.W + 14) * u, gh + 2 * u)
        buddy.draw(c, c.w // 2, u, gh, u, i * period / n, "happy")
        frames.append(c)
    return frames, [int(round(100 * period / n))] * n


def pic_scared():
    """Scared Pixelthe (the cable warning popup): ui/buddy.draw() mode scared, one sweat-drop period."""
    u = 4
    period = buddy.MOTION["scared"][0]
    n = 18
    gh = (buddy.H + 3) * u
    frames = []
    for i in range(n):
        c = Canvas((buddy.W + 8) * u, gh + 2 * u)
        buddy.draw(c, c.w // 2 - u, u, gh, u, i * period / n, "scared")
        frames.append(c)
    return frames, [int(round(100 * period / n))] * n


def pic_rooms():
    """The Wi-Fi rooms list (v0.8.2): one floating Pixelthe per room found, ui/buddy.draw() mode float, the
    selected one on a soft glow with sparkles (as ui/scenes.py _rooms draws it). One exact float period."""
    u = 4
    period = buddy.MOTION["float"][0]
    n = 24
    gh = buddy.needed_units("float", False) * u
    slot = (buddy.W + 14) * u
    glow = art.mix(art.BG1, art.AMBER, 0.22)
    frames = []
    for i in range(n):
        t = i * period / n
        c = Canvas(2 * slot, gh + 2 * u)
        c.rect(u, 0, slot - 2 * u, gh + 2 * u, glow)
        buddy.draw(c, slot // 2, u, gh, u, t, "float", sparkles=2)
        buddy.draw(c, slot + slot // 2, u, gh, u, t + 0.8, "float", sparkles=0)
        frames.append(c)
    return frames, [int(round(100 * period / n))] * n


def logo(c, ox, oy, u, lift=0, beat=0.0):
    """Pixelthe with a USB-C cable curling out of its port, a heart and two sparkles (units: 44 x 34)."""
    shadow(c, ox + 12 * u, oy + 26 * u, u, 1.0 - 0.3 * (lift > 0))
    px, py = pixelthe(c, ox + 4 * u, oy + (2 - lift) * u, u)
    sx, sy = art.plug_down(c, px, py, u)                 # USB-C plug in its port, the cable starts below it
    gx, gy = (sx - ox) // u, (sy - oy) // u
    path = [(gx, gy), (gx, 30), (gx + 2, 32), (gx + 14, 32), (gx + 17, 31), (gx + 19, 29), (gx + 20, 26),
            (gx + 20, 24), (gx + 19, 22), (gx + 17, 21), (gx + 15, 22), (gx + 15, 24), (gx + 17, 25),
            (gx + 22, 25), (gx + 25, 23), (gx + 26, 20), (gx + 26, 17)]
    cells(c, u, [(x + ox // u, y + oy // u) for x, y in path])     # ox, oy are multiples of u
    tx, ty = ox + (gx + 25) * u, oy + 13 * u               # plug at the cable end, metal tip up
    c.rect(tx, ty, 3 * u, 4 * u, art.PLUG)
    c.rect(tx + u // 2, ty - u, 2 * u, u, art.METAL)
    c.rect(tx + u, ty + u, max(1, u // 2), u, art.mix(art.PLUG, WHITE, 0.4))
    k = 1 if beat < 0.5 else 0
    heart(c, ox + (37 - k) * u, oy + (4 - k) * u, u + k)
    star(c, ox + 25 * u, oy + 3 * u, u, 0.5 + 0.5 * math.sin(beat * math.pi * 2), art.AMBER)
    star(c, ox + 41 * u, oy + 24 * u, u, 0.5 + 0.5 * math.cos(beat * math.pi * 2), TEAL)


def pic_logo(u, size=None):
    w, h = 44 * u, 35 * u
    c = Canvas(size or w, size or h)
    logo(c, (c.w - w) // 2 // u * u, (c.h - h) // 2 // u * u, u)
    return c


def pic_logo_anim():
    u, n = 3, 16
    frames = []
    for i in range(n):
        c = Canvas(44 * u, 35 * u)
        logo(c, 0, 0, u, lift=hop(i, n, 1.4), beat=i / n)
        frames.append(c)
    return frames, [9] * n


def two(c, u, lx, rx, y, lbody, rbody, lface, rface, llift=0, rlift=0):
    shadow(c, lx + 8 * u, y + 24 * u, u)
    shadow(c, rx + 8 * u, y + 24 * u, u)
    lp = pixelthe(c, lx, y - llift * u, u, lbody, lface)
    rp = pixelthe(c, rx, y - rlift * u, u, rbody, rface)
    return lp, rp


def flow(c, u, x0, x1, y, i, color=art.AMBER):
    """power travelling along a horizontal cable from x0 to x1"""
    span = x1 - x0
    for k in range(4):
        x = x0 + ((k * span // 4) + i * 2 * u) % span
        c.rect(x - u // 2, y - u // 2, 2 * u, 2 * u, color)


def pic_otg_dc():
    u = 3
    W, H = 132 * u, 64 * u
    frames, delays = [], []
    for phase, n in (("ok", 24), ("bad", 16)):
        for i in range(n):
            c = Canvas(W, H)
            lx, rx, y = 18 * u, 98 * u, 12 * u
            bad = phase == "bad"
            (lpx, lpy), (rpx, rpy) = two(c, u, lx, rx, y, buddy.BODY, art.BODY[2],
                                         "working" if bad else "happy", "working" if bad else "success")
            ax, ay = art.plug_down(c, lpx, lpy, u)
            bx, by = art.plug_down(c, rpx, rpy, u)
            yb = ay + 3 * u
            art.vline(c, ax, ay, yb, u)
            art.vline(c, bx, by, yb, u)
            art.hline(c, ax, bx, yb, u)
            art.bolt(c, lpx - 8 * u, lpy + u, u, i * 0.3)
            if bad:
                art.bolt(c, rpx + 4 * u, rpy + u, u, i * 0.3 + 1)
                if i % 8 < 6:
                    cross(c, (ax + bx) // 2, yb, u, 5)
                text_c(c, W // 2, 2 * u, "NEVER OTG TO OTG", 2, RED)
                text_c(c, lx + 8 * u, yb + 5 * u, "OTG", 2, art.AMBER)
                text_c(c, rx + 8 * u, yb + 5 * u, "OTG", 2, art.AMBER)
                text_c(c, W // 2, yb + 11 * u, "BOTH PUSH 5V", 2, RED)
            else:
                flow(c, u, ax, bx, yb, i)
                text_c(c, W // 2, 2 * u, "OTG GIVES POWER > DC RECEIVES", 2, TEAL)
                text_c(c, lx + 8 * u, yb + 5 * u, "OTG", 2, art.AMBER)
                text_c(c, rx + 8 * u, yb + 5 * u, "DC", 2, TEAL)
                if i % 12 < 8:
                    heart(c, rx + 6 * u, y - 6 * u, u)
            frames.append(c)
            delays.append(8)
    return frames, delays


def pic_adapter():
    u = 3
    W, H = 132 * u, 70 * u
    frames = []
    n = 24
    for i in range(n):
        c = Canvas(W, H)
        lx, rx, y = 18 * u, 98 * u, 12 * u
        (lpx, lpy), (rpx, rpy) = two(c, u, lx, rx, y, buddy.BODY, art.BODY[3], "happy", "success")
        ax, ay = art.plug_down(c, lpx, lpy, u)               # the OTG adapter's USB-C plug
        art.otg_adapter(c, ax - 2 * u, ay, u)                # USB-A socket block
        c.rect(ax - u, ay + 3 * u, 2 * u, 2 * u, art.METAL)  # USB-A plug of the cable
        c.rect(ax - 2 * u, ay + 5 * u, 4 * u, 2 * u, art.PLUG)
        ay2 = ay + 7 * u
        bx, by = art.plug_down(c, rpx, rpy, u)
        yb = ay2 + 2 * u
        art.vline(c, ax, ay2, yb, u)
        art.vline(c, bx, by, yb, u)
        art.hline(c, ax, bx, yb, u)
        flow(c, u, ax, bx, yb, i)
        art.bolt(c, lpx - 8 * u, lpy + u, u, i * 0.3)
        text_c(c, W // 2, 2 * u, "OTG GIVES POWER > DC", 2, TEAL)
        text(c, ax + 4 * u, ay + u, "OTG ADAPTER", 2, art.AMBER)
        text_c(c, (ax + bx) // 2, yb + 4 * u, "USB-A TO USB-C CABLE", 2, WHITE)
        text_c(c, lx + 8 * u, yb + 11 * u, "OTG", 2, art.AMBER)
        text_c(c, rx + 8 * u, yb + 11 * u, "DC", 2, TEAL)
        frames.append(c)
    return frames, [8] * n


def pic_l2():
    u = 3
    W, H = 132 * u, 62 * u
    frames, delays = [], []
    steps = ([("solo", i) for i in range(10)] + [("a", i) for i in range(14)] + [("b", i) for i in range(8)]
             + [("linked", i) for i in range(22)])
    for st, i in steps:
        c = Canvas(W, H)
        lx, rx, y = 22 * u, 94 * u, 22 * u
        lface = {"solo": "happy", "a": "working", "b": "working", "linked": "success"}[st]
        rface = {"solo": "happy", "a": "happy", "b": "working", "linked": "success"}[st]
        lh = hop(i, 10, 2) if st in ("solo", "linked") else 0
        rh = hop(i + 5, 10, 2) if st in ("solo", "a", "linked") else 0
        two(c, u, lx, rx, y, buddy.BODY, art.BODY[2], lface, rface, lh, rh)
        link_button(c, lx - 4 * u, y - 9 * u, u, st == "a" and i < 4)
        link_button(c, rx - 4 * u, y - 9 * u, u, st == "b" and i < 4)
        if st == "solo":
            text_c(c, W // 2, 2 * u, "PRESS R2 ON BOTH CONSOLES", 2, TEAL)
        elif st == "a":
            text_c(c, W // 2, 2 * u, "WAITING" + "." * (1 + i // 3 % 3), 2, art.AMBER)
            text_c(c, lx + 8 * u, y + 27 * u, "PAUSED", 2, art.AMBER)
            text_c(c, lx + 8 * u, y + 33 * u, "R2 = CANCEL", 2, WHITE)
        elif st == "b":
            text_c(c, W // 2, 2 * u, "R2 ON THE OTHER ONE TOO", 2, art.AMBER)
        else:
            text_c(c, W // 2, 2 * u, "LINKED! PLAYING TOGETHER", 2, TEAL)
            lvl = 1 + i % 3
            art.waves(c, lx + 22 * u, y + 10 * u, u, 1, lvl)
            art.waves(c, rx - 6 * u, y + 10 * u, u, -1, lvl)
            if i % 6 < 4:
                heart(c, W // 2 - 2 * u, y + 2 * u - (i % 6) * u, u)
        frames.append(c)
        delays.append(10)
    return frames, delays


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("--")]
    out = args[0] if args else os.path.join(HERE, "..", "assets")
    os.makedirs(out, exist_ok=True)
    sizes = {}
    for name, fn in (("pixelthe.gif", pic_bounce), ("pixelthe-scared.gif", pic_scared),
                     ("pixelthe-logo.gif", pic_logo_anim),
                     ("cable-otg-dc.gif", pic_otg_dc), ("cable-otg-adapter.gif", pic_adapter),
                     ("l2-ingame.gif", pic_l2), ("wifi-rooms.gif", pic_rooms)):
        frames, delays = fn()
        sizes[name] = write_gif(os.path.join(out, name), frames, delays)
    sizes["pixelthe-logo.png"] = write_png(os.path.join(out, "pixelthe-logo.png"), pic_logo(4))
    sizes["pixelthe-logo-512.png"] = write_png(os.path.join(out, "pixelthe-logo-512.png"), pic_logo(11, 512))
    bad = 0
    for k in sorted(sizes):
        flag = "" if sizes[k] < LIMIT else "  TOO BIG (limit 300 KB)"
        bad |= bool(flag)
        print("%-24s %7d bytes%s" % (k, sizes[k], flag))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
