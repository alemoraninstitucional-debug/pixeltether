"""Pixel-art illustrations drawn with Canvas.rect only (same look as the project README art).

Everything is defined on a unit grid and scaled by an integer unit `u`, so it is sharp at every
resolution and works with RecordCanvas in tests. No brand logos: generic handheld silhouettes,
a USB-C cable with a small hub in the middle (a nod to the classic link cable) and Wi-Fi waves.
"""
import math

# palette (shared with view.py)
BG0 = (30, 26, 63)
BG1 = (53, 44, 110)
INK = (28, 26, 51)
BEZEL = (21, 19, 42)
LCD = (158, 226, 216)
LCD2 = (124, 201, 216)
CABLE = (207, 200, 240)
PLUG = (142, 134, 184)
METAL = (217, 217, 227)
WIFI = (67, 209, 192)
AMBER = (255, 207, 90)
HEART = (255, 107, 138)
WHITE = (255, 255, 255)

# console colours (README): lavender, purple, teal, peach, plus two extra for longer lists
BODY = [(233, 228, 247), (157, 140, 240), (95, 211, 196), (255, 179, 138), (255, 207, 90), (120, 170, 255)]


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


class Sprite(object):
    """grid: list of equal-length strings. lcd: (col, row, w, h). port: column of the USB-C port."""

    def __init__(self, grid, lcd, port):
        assert len(set(len(r) for r in grid)) == 1, "ragged sprite"
        self.grid, self.lcd, self.port = grid, lcd, port
        self.w, self.h = len(grid[0]), len(grid)


VERTICAL = Sprite([
    ".BBBBBBBBBB.",
    "BhhhhhhhhhhB",
    "BSSSSSSSSSSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSSSSSSSSSSB",
    "BBBBBBBBBBBB",
    "BBDBBBBBBDBB",
    "BDDDBBBBDBDB",
    "BBDBBBBBBDBB",
    "BBBBBDBDBBBB",
    "BBKKBBBBKKBB",
    "BBKKBBBBKKBB",
    "BBBBBBBBBBBB",
    ".BBBBBBBBBB.",
], (2, 3, 8, 5), 6)

COMPACT = Sprite([
    ".BBBBBBBBBB.",
    "BhhhhhhhhhhB",
    "BSSSSSSSSSSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSSSSSSSSSSB",
    "BBBBBBBBBBBB",
    "BBDBBBBBBDBB",
    "BDDDBBBBDBDB",
    "BBDBBBBBBDBB",
    "BBBBBDBDBBBB",
    ".BBBBBBBBBB.",
], (2, 3, 8, 5), 6)

CLAMSHELL = Sprite([
    ".BBBBBBBBBB.",
    "BSSSSSSSSSSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSLLLLLLLLSB",
    "BSSSSSSSSSSB",
    ".BBBBBBBBBB.",
    "..KKKKKKKK..",
    ".BBBBBBBBBB.",
    "BBDBBBBBBDBB",
    "BDDDBBBBDBDB",
    "BBDBBBBBBDBB",
    "BBBBBDBDBBBB",
    "BBKBBBBBBKBB",
    ".BBBBBBBBBB.",
], (2, 2, 8, 5), 6)

HORIZONTAL = Sprite([
    ".BBBBBBBBBBBBBBBBBB.",
    "BBBBBSSSSSSSSSSBBBBB",
    "BBDBBSLLLLLLLLSBBDBB",
    "BDDDBSLLLLLLLLSBDBDB",
    "BBDBBSLLLLLLLLSBBDBB",
    "BBBBBSLLLLLLLLSBBBBB",
    "BKKBBSLLLLLLLLSBBKKB",
    "BKKBBSSSSSSSSSSBBKKB",
    "BBBBBBBBDBDBBBBBBBBB",
    ".BBBBBBBBBBBBBBBBBB.",
], (6, 2, 8, 5), 10)

KINDS = [VERTICAL, CLAMSHELL, HORIZONTAL, COMPACT]

HEART_ICON = [".H.H.", "HHHHH", ".HHH.", "..H.."]


def blit(c, x, y, u, grid, colors):
    """Draw a character grid; consecutive equal cells in a row become one rect."""
    for ry, row in enumerate(grid):
        cx = 0
        n = len(row)
        while cx < n:
            ch = row[cx]
            start = cx
            while cx < n and row[cx] == ch:
                cx += 1
            col = colors.get(ch)
            if col is not None:
                c.rect(x + start * u, y + ry * u, (cx - start) * u, u, col)


def console(c, sp, x, y, u, body, lcd="heart", phase=0.0, glow=None):
    """Draw console sprite `sp` with top-left (x, y). lcd: heart | dots | blank | off."""
    if glow:
        c.rect(x - u, y - u, (sp.w + 2) * u, (sp.h + 2) * u, glow)
    colors = {"B": body, "h": mix(body, WHITE, 0.35), "S": BEZEL, "L": LCD, "D": INK, "K": mix(INK, WHITE, 0.15)}
    if lcd == "off":
        colors["L"] = mix(BEZEL, LCD, 0.25)
    blit(c, x, y, u, sp.grid, colors)
    lx, ly, lw, lh = sp.lcd
    if lcd != "off":                       # lower half of the screen a bit darker: gradient look
        c.rect(x + lx * u, y + (ly + lh - 2) * u, lw * u, 2 * u, LCD2)
    ox, oy = x + (lx + (lw - 5) // 2) * u, y + (ly + max(0, (lh - 4) // 2)) * u
    if lcd == "heart":
        blit(c, ox + (u // 2 if lw % 2 == 0 else 0), oy, u, HEART_ICON, {"H": HEART})
    elif lcd == "dots":
        k = int(phase * 3) % 4
        for i in range(3):
            col = INK if i < k else mix(LCD, INK, 0.3)
            c.rect(x + (lx + 1 + i * 2) * u + u // 2, y + (ly + lh // 2) * u, u, u, col)
    return x + sp.port * u, y + sp.h * u          # port position (left unit of the 2-unit port)


BOLT = ["..XX.", ".XX..", "XXXX.", "..XX.", ".XX.."]


def bolt(c, x, y, u, phase=0.0):
    """Small amber lightning bolt (5x5 units) meaning 'this console gives power'; it breathes slowly."""
    k = 0.8 + 0.2 * math.sin(phase * 3.0)
    blit(c, x, y, u, BOLT, {"X": mix(INK, AMBER, k)})


CAUTION_YELLOW = (255, 221, 0)      # brighter than AMBER: stays visible on a selected (amber) icon
CAUTION = ["....K....", "...KYK...", "...KYK...", "..KYDYK..", "..KYDYK..", ".KYYDYYK.", ".KYYYYYK.",
           "KYYYDYYYK", "KKKKKKKKK"]


def caution(c, x, y, u):
    """Yellow caution triangle (9x9 units) with an ink "!": badge for consoles whose cable port is risky."""
    blit(c, x, y, u, CAUTION, {"K": INK, "Y": CAUTION_YELLOW, "D": INK})


OTG = ["MMMM", "XDDX", "XXXX"]


def otg_adapter(c, x, y, u):
    """Short USB-A socket block (4x3 units): the OTG adapter plugged into a console's USB-C plug."""
    blit(c, x, y, u, OTG, {"M": METAL, "X": PLUG, "D": INK})


def plug_down(c, px, py, u):
    """USB-C plug hanging from a port at (px, py): returns the cable start (x, y)."""
    c.rect(px, py, 2 * u, u, METAL)
    c.rect(px - u // 2, py + u, 3 * u, 3 * u, PLUG)
    c.rect(px, py + 2 * u, max(1, u // 2), u, mix(PLUG, WHITE, 0.4))
    return px + u, py + 4 * u


def plug_side(c, x, y, u, facing):
    """Horizontal plug whose metal tip points `facing` (+1 right, -1 left); (x, y) = cable end."""
    if facing > 0:
        c.rect(x, y - u, 3 * u, 3 * u, PLUG)
        c.rect(x + 3 * u, y - u // 2, u, 2 * u, METAL)
    else:
        c.rect(x - 3 * u, y - u, 3 * u, 3 * u, PLUG)
        c.rect(x - 4 * u, y - u // 2, u, 2 * u, METAL)


def hub(c, cx, cy, u, lit=False, phase=0.0):
    c.rect(cx - 3 * u, cy - u, 6 * u, 3 * u, PLUG)
    c.rect(cx - 2 * u, cy - 2 * u, 4 * u, u, PLUG)
    c.rect(cx - 2 * u, cy + 2 * u, 4 * u, u, PLUG)
    c.rect(cx - u // 2, cy - u, u, 3 * u, AMBER if lit else mix(PLUG, AMBER, 0.4))
    if lit:                               # little sparkles around the hub
        k = int(phase * 4) % 2
        for dx, dy in ((-6, -4), (6, -4), (-7, 2), (7, 2)) if k == 0 else ((-5, -5), (5, -5), (-8, 0), (8, 0)):
            sx, sy = cx + dx * u, cy + dy * u
            c.rect(sx, sy - u, u, 3 * u, AMBER)
            c.rect(sx - u, sy, 3 * u, u, AMBER)


def hline(c, x0, x1, y, u, color=CABLE):
    if x1 < x0:
        x0, x1 = x1, x0
    c.rect(x0, y, x1 - x0 + u, u, color)


def vline(c, x, y0, y1, u, color=CABLE):
    if y1 < y0:
        y0, y1 = y1, y0
    c.rect(x, y0, u, y1 - y0 + u, color)


def waves(c, cx, cy, u, facing, level, color=WIFI, dim=None):
    """Wi-Fi arcs around (cx, cy) opening towards `facing` (+1 right, -1 left, 0 up).
    `level` 0..3 = how many arcs are lit (others dim)."""
    dim = dim or mix(BG1, color, 0.3)
    c.rect(cx - u // 2, cy - u // 2, u, u, color)
    base = {1: 0.0, -1: math.pi, 0: -math.pi / 2}[facing]
    for i, r in enumerate((3, 5, 7)):
        col = color if i < level else dim
        seen = set()
        for k in range(-6, 7):
            a = base + k * (math.pi / 4) / 6
            p = (int(round(math.cos(a) * r)), int(round(math.sin(a) * r)))
            if p not in seen:
                seen.add(p)
                c.rect(cx + p[0] * u - u // 2, cy + p[1] * u - u // 2, u, u, col)


# ------------------------------------------------------------------ menu icons (7x7)
ICONS = {
    "wifi-direct": [".......", ".XXXXX.", "X.....X", "..XXX..", ".X...X.", "...X...", "......."],
    "usb": [".XXXXX.", ".X...X.", ".XXXXX.", "XXXXXXX", "XXXXXXX", "...X...", "...X..."],
    "hotspot": ["X.....X", ".X...X.", "..X.X..", "...X...", "...X...", "..XXX..", ".XXXXX."],
    "lan": ["..XXX..", "..XXX..", "...X...", "XXXXXXX", "X..X..X", "XX.X.XX", "XX.X.XX"],
    "status": [".......", ".....X.", ".....X.", "...X.X.", "...X.X.", ".X.X.X.", ".X.X.X."],
    "optimize": ["....XX.", "...XX..", "..XX...", ".XXXXX.", "...XX..", "..XX...", ".XX...."],
    "diag": ["..XXX..", ".X...X.", ".X...X.", ".X...X.", "..XXX..", "....XX.", ".....XX"],
    "install-cores": [".X.X.X.", "XXX.XXX", "XXX.XXX", "X.....X", "XX...XX", "XXX.XXX", "XXXXXXX"],
    "update-cores": ["..XXXX.", ".X...X.", "X...XXX", "X......", "X.....X", ".X...X.", "..XXX.."],
    "default-cores": ["...X...", "...X...", "XXXXXXX", ".XXXXX.", "..XXX..", ".XX.XX.", "X.....X"],
    "restore-cores": [".X.....", "XXXXX..", ".X...X.", "......X", "......X", ".....X.", "..XXX.."],
    "perms": ["..XXX..", ".X...X.", ".X...X.", "XXXXXXX", "XXX.XXX", "XXX.XXX", "XXXXXXX"],
    "language": ["..XXX..", ".X.X.X.", "XXXXXXX", "X..X..X", "XXXXXXX", ".X.X.X.", "..XXX.."],
    "controls": [".XXXXX.", "X.....X", "X.X.XXX", "X..XXXX", "X.X.XXX", "X.....X", ".XXXXX."],
    "pwr-on": [".....XX", "....XX.", "...XX..", "..XXXXX", ".XXXX..", "..XX...", ".XX...."],
    "pwr-off": ["..XXX..", ".X...X.", "X.....X", "X.....X", "X.....X", ".X...X.", "..XXX.."],
    "pwr-unknown": [".XXXXX.", "X.....X", "....XX.", "...XX..", "...X...", ".......", "...X..."],
    "name": ["XXXXXXX", "X.....X", "X.XX..X", "X.XX.XX", "X.....X", "X.XXXXX", "XXXXXXX"],
    "disconnect": ["X.....X", ".X...X.", "..X.X..", "...X...", "..X.X..", ".X...X.", "X.....X"],
    "exit": ["XXXX...", "X..X...", "X..X.X.", "X..XXXX", "X..X.X.", "X..X...", "XXXX..."],
    "wifi-scan": ["..XXX..", ".X...X.", ".X...X.", ".X...X.", "..XXX..", "....X..", ".....XX"],
}
_BARS = (2, 3, 5, 7)
_LOCK = [".XX.", "X..X", "X..X", "XXXX", "XXXX", "XXXX", "...."]
for _n in range(5):                 # signal bars (0-4), with a padlock for secured networks: sig3 / sig3l
    _g = []
    for _r in range(7):
        _g.append("".join("X" if _k == 0 and ((_b < _n and _r >= 7 - _BARS[_b]) or (_n == 0 and _b == 0 and _r == 6))
                          else "." for _b in range(4) for _k in (0, 1))[:7])
    ICONS["sig%d" % _n] = _g
    ICONS["sig%dl" % _n] = [_g[_r] + "." + _LOCK[_r] for _r in range(7)]


def icon(c, name, x, y, u, color):
    g = ICONS.get(name)
    if g:
        blit(c, x, y, u, g, {"X": color})
        return True
    return False


def logo(c, x, y, s):
    """Header mark in a 16s x 16s cell: two tiny handhelds joined by a cable."""
    g = [
        "................",
        "................",
        ".AAAAA....CCCCC.",
        ".ALLLA....CLLLC.",
        ".ALLLA....CLLLC.",
        ".AAAAA....CCCCC.",
        ".ADADA....CDCDC.",
        ".AAAAA....CCCCC.",
        "...W........W...",
        "...W........W...",
        "...WWWWWWWWWW...",
        "......YYYY......",
    ]
    blit(c, x, y + 2 * s, s, g, {"A": BODY[0], "C": BODY[1], "L": LCD, "D": INK, "W": CABLE, "Y": AMBER})


def background(c, x, y, w, h, bands=24):
    """Vertical gradient BG0 -> BG1 plus a few fixed pixel 'stars'."""
    step = max(1, h // bands)
    yy = 0
    i = 0
    while yy < h:
        c.rect(x, y + yy, w, min(step, h - yy), mix(BG0, BG1, i / float(max(1, bands - 1))))
        yy += step
        i += 1
    star = mix(BG1, WHITE, 0.25)
    sz = max(1, min(w, h) // 160)
    for k in range(28):
        sx = (k * 97 + 13) % 997 * w // 997
        sy = (k * 61 + 7) % 991 * h // 991
        c.rect(x + sx, y + sy, sz, sz, star)
