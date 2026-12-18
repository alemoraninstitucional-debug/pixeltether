"""Pixelthe, the PixelTether mascot: a small happy handheld that bounces (squash and stretch, shadow,
sparkles). Named "Pixelthe" in the texts; also drawn by tools/render_gifs.py for the README.

Shown above "New version X.Y.Z available. Update?" (mode happy), during the download/install with a
progress bar (mode working: a small hop and a focused face) and after a successful install (mode success:
an extra-high jump with more sparkles). Mode scared (cable warnings): wide eyes, a small "o" mouth, a sweat
drop sliding down and a slight shiver, no jump. Mode float (Wi-Fi rooms found): bobs gently up and down in
the air with a couple of sparkles. Mode look (host waiting for a room guest): a small bob while the eyes
glance left and right. Pixel art in the palette of art.py, drawn with Canvas.rect only.
Everything is time-based (seconds since t0), so the speed does not depend on the frame rate. Sprite runs
are precomputed at import: a frame only does arithmetic and rect calls.
"""
import math

from . import art

GRID = [
    ".BBBBBBBBBBBBBB.",
    "BhhhhhhhhhhhhhhB",
    "BBSSSSSSSSSSSSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSLLLLLLLLLLSBB",
    "BBSSSSSSSSSSSSBB",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBBBBBBBBBBB",
    "BBBDBBBBBBBBKBBB",
    "BBDDDBBBBBBKBKBB",
    "BBBDBBBBBBBBKBBB",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBDDBDDBBBBB",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBBBBBDBDBDB",
    "BBBBBBBBBBBBBBBB",
    "BBBBBBBBBBBBBBBB",
    ".BBBBBBBBBBBBBB.",
]
LCD_AT = (3, 3)          # face origin inside GRID (the face is 10 x 8 units)

FACES = {
    "happy": [
        "..........",
        "..X....X..",
        ".X.X..X.X.",
        "..........",
        ".P......P.",
        "..X....X..",
        "...XXXX...",
        "..........",
    ],
    "working": [
        "..........",
        "........W.",
        ".XX....XX.",
        "..........",
        "..........",
        "....XX....",
        "....XX....",
        "..........",
    ],
    "scared": [
        "..........",
        ".XXX..XXX.",
        ".X.X..X.X.",
        ".XXX..XXX.",
        "..........",
        "....XX....",
        "...X..X...",
        "....XX....",
    ],
    "success": [
        "..........",
        "..X....X..",
        ".XXX..XXX.",
        "..X....X..",
        ".P......P.",
        "..XXXXXX..",
        "...XXXX...",
        "..........",
    ],
    # look: waiting for a room, the eyes glance left, centre, right (chosen by time in draw)
    "look_l": [
        "..........",
        "..........",
        "XX....XX..",
        "XX....XX..",
        ".P......P.",
        "..........",
        "...XXXX...",
        "..........",
    ],
    "look_c": [
        "..........",
        "..........",
        ".XX....XX.",
        ".XX....XX.",
        ".P......P.",
        "..........",
        "...XXXX...",
        "..........",
    ],
    "look_r": [
        "..........",
        "..........",
        "..XX....XX",
        "..XX....XX",
        ".P......P.",
        "..........",
        "...XXXX...",
        "..........",
    ],
}
FACES["float"] = FACES["happy"]

W, H = len(GRID[0]), len(GRID)
BODY = art.BODY[1]
COLORS = {"B": BODY, "h": art.mix(BODY, art.WHITE, 0.35), "S": art.BEZEL, "L": art.LCD, "D": art.INK,
          "K": art.mix(art.INK, art.WHITE, 0.15), "X": art.INK, "P": art.mix(art.HEART, art.LCD, 0.25),
          "W": art.WIFI}
SHADOW = art.mix(art.BG0, art.INK, 0.6)
SPARK = (art.AMBER, art.WIFI, art.HEART, art.WHITE)
BAR_BG = art.mix(art.BG0, art.INK, 0.5)
BAR_FG = art.WIFI
BAR_EDGE = art.mix(art.BG1, art.WHITE, 0.3)

# motion per mode: (period s, jump height in units, sparkles)
MOTION = {"happy": (1.25, 9.0, 3), "working": (0.8, 2.5, 0), "success": (0.9, 18.0, 4), "scared": (0.9, 0.0, 0),
          "float": (2.4, 4.0, 2), "look": (2.8, 2.0, 0)}
FLOATING = ("float", "look")   # gentle sine bob in the air, no squash (rooms list / waiting host)
LOOK_ORDER = ("look_c", "look_l", "look_c", "look_r")
DROP = art.mix(art.WIFI, art.WHITE, 0.45)      # sweat drop (scared)
GAP_BAR = 3            # units between the shadow and the progress bar
BAR_UNITS = 3


def _runs(grid):
    out = []
    for row in grid:
        runs = []
        i, n = 0, len(row)
        while i < n:
            ch, s = row[i], i
            while i < n and row[i] == ch:
                i += 1
            if ch != ".":
                runs.append((s, i, ch))
        out.append(tuple(runs))
    return tuple(out)


RUNS = _runs(GRID)
FACE_RUNS = {k: _runs(v) for k, v in FACES.items()}
for _r in GRID:
    assert len(_r) == W, "ragged buddy sprite"


def motion(t, mode):
    """(height 0..1 of the jump, squash: x scale, y scale) at t seconds."""
    period, _, _ = MOTION.get(mode, MOTION["happy"])
    p = (t % period) / period
    if mode in FLOATING:                       # floating: smooth up/down, always in the air, no squash
        return 0.5 - 0.5 * math.cos(2.0 * math.pi * p), 1.0, 1.0
    air = 0.72
    if p < air:
        q = p / air
        h = math.sin(math.pi * q)
        v = math.cos(math.pi * q)              # vertical speed: stretch while fast, round at the top
        st = 0.10 * abs(v)
        return h, 1.0 - st * 0.6, 1.0 + st
    q = (p - air) / (1.0 - air)                # on the ground: squash, then spring back
    k = math.sin(math.pi * q)
    return 0.0, 1.0 + 0.22 * k, 1.0 - 0.20 * k


def needed_units(mode, bar):
    _, jump, _ = MOTION.get(mode, MOTION["happy"])
    return H + int(jump) + 3 + ((GAP_BAR + BAR_UNITS) if bar else 0)


def fit_unit(gh, w, s, mode, bar):
    """Unit size: 2 * layout scale (the sprite is then 32 x 48 logical px), smaller when space is short.
    0 = does not fit (the caller then shows the text only)."""
    want = 2 * max(1, s)
    u = min(want, gh // needed_units(mode, bar), w // (W + 12))
    return u if u >= 1 else 0


def _blit(c, runs, x0, y0, cw, chh, colors):
    for j, row in enumerate(runs):
        y = y0 + int(j * chh)
        yh = y0 + int((j + 1) * chh) - y
        if yh <= 0:
            continue
        for s, e, ch in row:
            xs = x0 + int(s * cw)
            c.rect(xs, y, x0 + int(e * cw) - xs, yh, colors[ch])


def _spark(c, x, y, u, k, color):
    """Four-point star, k = 0..1 size."""
    a = int(k * 2.0 + 0.5)
    c.rect(x, y, u, u, color)
    if a:
        c.rect(x - a * u, y, a * u, u, color)
        c.rect(x + u, y, a * u, u, color)
        c.rect(x, y - a * u, u, a * u, color)
        c.rect(x, y + u, u, a * u, color)


def draw(c, cx, top, gh, u, t, mode="happy", progress=None, has_bar=False, w=None, sparkles=None):
    """Draw the buddy centred on cx inside the band [top, top + gh). progress: None (no bar), 0..1, or -1
    (bar with an unknown amount: a sliding block). sparkles: override the mode's sparkle count."""
    _, jump, nspark = MOTION.get(mode, MOTION["happy"])
    if sparkles is not None:
        nspark = sparkles
    bar_h = (GAP_BAR + BAR_UNITS) * u if has_bar else 0
    room = gh // u - H - 3 - (GAP_BAR + BAR_UNITS if has_bar else 0)
    jump = max(0.0, min(jump, float(room)))
    ground = top + gh - bar_h - 2 * u                 # feet line (the shadow sits just below it)
    h, sx, sy = (0.0, 1.0, 1.0) if mode == "scared" else motion(t, mode)
    lift = int(h * jump * u)
    cw, chh = u * sx, u * sy
    bw, bh = W * cw, H * chh
    x0 = int(cx - bw / 2)
    if mode == "scared":                              # slight shiver: one step left / right, 14 times a second
        x0 += (1 if int(t * 14) % 2 else -1) * max(1, u // 2)
    y0 = int(ground - bh) - lift
    # shadow: shrinks while in the air
    sw = int(W * u * (0.85 - 0.45 * h))
    c.rect(cx - sw // 2, ground + u // 2, sw, u, SHADOW)
    c.rect(cx - sw // 2 + u, ground + u // 2 + u, max(0, sw - 2 * u), max(1, u // 2), SHADOW)
    _blit(c, RUNS, x0, y0, cw, chh, COLORS)
    fx = x0 + int(LCD_AT[0] * cw)
    fy = y0 + int(LCD_AT[1] * chh)
    face = mode
    if mode == "look":                                # glance around: centre, left, centre, right
        face = LOOK_ORDER[int(t / 0.9) % len(LOOK_ORDER)]
    _blit(c, FACE_RUNS.get(face, FACE_RUNS["happy"]), fx, fy, cw, chh, COLORS)
    if mode == "scared":                              # sweat drop sliding down beside the head
        p = (t % MOTION["scared"][0]) / MOTION["scared"][0]
        dx_, dy_ = x0 + int(bw) + u // 2, y0 + 2 * u + int(p * 5 * u)
        c.rect(dx_ + u // 2, dy_, u, u, DROP)
        c.rect(dx_, dy_ + u, 2 * u, 2 * u, DROP)
    # sparkles popping around it
    for i in range(nspark):
        ph = (t * 0.9 + i * 0.37) % 1.0
        if ph < 0.45:
            k = math.sin(math.pi * ph / 0.45)
            side = -1 if i % 2 == 0 else 1
            sx_ = cx + side * int((W * 0.5 + 3 + (i // 2) * 3) * u)
            sy_ = y0 + int((2 + (i % 3) * 5) * u)
            _spark(c, sx_, sy_, u, k, SPARK[i % len(SPARK)])
    if has_bar:
        bw_px = min(W * u * 3, (w or W * u * 3 + 4 * u) - 4 * u)
        bx = cx - bw_px // 2
        by = ground + bar_h - BAR_UNITS * u
        c.rect(bx - u, by - u, bw_px + 2 * u, BAR_UNITS * u + 2 * u, BAR_EDGE)
        c.rect(bx, by, bw_px, BAR_UNITS * u, BAR_BG)
        if progress is not None and progress >= 0:
            c.rect(bx, by, int(bw_px * min(1.0, progress)), BAR_UNITS * u, BAR_FG)
        else:                                            # unknown amount: a block slides back and forth
            blk = bw_px // 4
            pos = (math.sin(t * 3.0) + 1.0) / 2.0
            c.rect(bx + int((bw_px - blk) * pos), by, blk, BAR_UNITS * u, BAR_FG)
    return y0, lift
