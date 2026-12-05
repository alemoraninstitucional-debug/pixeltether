#!/usr/bin/env python3
"""Generate the PixelTether artwork (SVG) into assets/.

Generic handheld silhouettes (vertical dual-stick, clamshell, horizontal, vertical compact), the
recommended OTG cable (an OTG adapter, USB-C male to USB-A female, on the console giving power and a
USB-A to USB-C cable to the other one; banner and link-otg.svg), the experimental USB-C <-> USB-C link
cable with a small hub in the middle (a nod to the classic handheld link cable with its middle
connector; logo and link-usbc.svg) and Wi-Fi waves. No brand logos or marks are drawn. Pixel text uses the
app's own Terminus 8x16 bitmap font (SIL OFL 1.1).
Usage: make_art.py [out_dir]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src/app/pixeltether/ui"))
from font_data import GLYPHS, FONT_W, FONT_H  # noqa: E402

INK = "#1c1a33"       # buttons / bezels
INK2 = "#3b3760"      # stick tops
CABLE = "#cfc8f0"
PLUG = "#8e86b8"
WIFI = "#43d1c0"
ACCENT = "#ffcf5a"
BG0, BG1 = "#1e1a3f", "#352c6e"


def pixel_text(text, x, y, px, color, center=False):
    w = len(text) * FONT_W * px
    if center:
        x -= w / 2
    rects = []
    for i, ch in enumerate(text):
        g = GLYPHS.get(ord(ch)) or GLYPHS.get(63)
        for row in range(FONT_H):
            bits = int(g[row * 2:row * 2 + 2], 16)
            col = 0
            while col < 8:
                if bits & (0x80 >> col):
                    start = col
                    while col < 8 and bits & (0x80 >> col):
                        col += 1
                    rects.append((x + (i * FONT_W + start) * px, y + row * px, (col - start) * px))
                else:
                    col += 1
    d = "".join("M%g %gh%gv%gh-%gz" % (rx, ry, rw, px, rw) for rx, ry, rw in rects)
    return '<path fill="%s" d="%s"/>' % (color, d)


def dpad(cx, cy, s=1.0):
    a, b = 12 * s, 4 * s
    return ('<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (cx - b, cy - a, 2 * b, 2 * a, 1.5 * s, INK)
            + '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (cx - a, cy - b, 2 * a, 2 * b, 1.5 * s, INK))


def abxy(cx, cy, s=1.0, color=INK):
    o, r = 9 * s, 4.6 * s
    return "".join('<circle cx="%g" cy="%g" r="%g" fill="%s"/>' % (cx + dx, cy + dy, r, color)
                   for dx, dy in ((o, 0), (-o, 0), (0, o), (0, -o)))


def stick(cx, cy, s=1.0):
    return ('<circle cx="%g" cy="%g" r="%g" fill="%s"/><circle cx="%g" cy="%g" r="%g" fill="%s"/>'
            % (cx, cy, 9 * s, INK, cx, cy, 5.5 * s, INK2))


def pills(cx, cy, s=1.0):
    return "".join('<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>'
                   % (cx + dx - 4 * s, cy, 8 * s, 3 * s, 1.5 * s, INK) for dx in (-6 * s, 6 * s))


def screen(x, y, w, h, s=1.0, art=True):
    out = ('<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x, y, w, h, 6 * s, "#15132a")
           + '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="url(#lcd)"/>'
           % (x + 6 * s, y + 6 * s, w - 12 * s, h - 12 * s, 2 * s))
    if art:  # two tiny pixel hearts linked: the "link" on screen
        p = 2.2 * s
        cx, cy = x + w / 2, y + h / 2
        heart = ["0110110", "1111111", "1111111", "0111110", "0011100", "0001000"]
        for ox in (-11 * s, 4 * s):
            for r, line in enumerate(heart):
                for c, v in enumerate(line):
                    if v == "1":
                        out += '<rect x="%g" y="%g" width="%g" height="%g" fill="#ff6b8a"/>' % (
                            cx + ox + c * p - 3.5 * p + 3.5 * s, cy - 6 * p / 2 + r * p, p, p)
    return out


def port(cx, y, s=1.0):
    return '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (cx - 6 * s, y - 2 * s, 12 * s, 4 * s, 2 * s, INK)


# Each console returns (svg, (port_x, port_y), width, height). Origin = top-left.
def vertical_dual(x, y, color, s=1.0):
    w, h = 104 * s, 178 * s
    g = '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x, y, w, h, 14 * s, color)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#ffffff" opacity=".18"/>' % (x + 4 * s, y + 4 * s, w - 8 * s, 6 * s, 3 * s)
    g += screen(x + 10 * s, y + 14 * s, 84 * s, 66 * s, s)
    g += dpad(x + 26 * s, y + 104 * s, s) + abxy(x + 78 * s, y + 104 * s, s)
    g += pills(x + w / 2, y + 122 * s, s)
    g += stick(x + 30 * s, y + 146 * s, s) + stick(x + 74 * s, y + 146 * s, s)
    g += port(x + w / 2, y + h, s)
    return g, (x + w / 2, y + h), w, h


def vertical_compact(x, y, color, s=1.0):
    w, h = 96 * s, 160 * s
    g = '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x, y, w, h, 12 * s, color)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#ffffff" opacity=".18"/>' % (x + 4 * s, y + 4 * s, w - 8 * s, 6 * s, 3 * s)
    g += screen(x + 9 * s, y + 13 * s, 78 * s, 64 * s, s)
    g += dpad(x + 26 * s, y + 108 * s, s) + abxy(x + 70 * s, y + 108 * s, s)
    g += pills(x + w / 2, y + 136 * s, s)
    g += port(x + w / 2, y + h, s)
    return g, (x + w / 2, y + h), w, h


def clamshell(x, y, color, s=1.0):
    w = 104 * s
    lid_h, hinge, base_h = 80 * s, 10 * s, 94 * s
    g = '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x, y, w, lid_h, 12 * s, color)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#ffffff" opacity=".18"/>' % (x + 4 * s, y + 4 * s, w - 8 * s, 6 * s, 3 * s)
    g += screen(x + 10 * s, y + 10 * s, 84 * s, 62 * s, s)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x + 14 * s, y + lid_h - 2 * s, w - 28 * s, hinge + 4 * s, 4 * s, INK2)
    by = y + lid_h + hinge
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x, by, w, base_h, 12 * s, color)
    g += '<rect x="%g" y="%g" width="%g" height="%g" fill="#000000" opacity=".08"/>' % (x, by, w, 8 * s)
    g += dpad(x + 26 * s, by + 34 * s, s) + abxy(x + 78 * s, by + 34 * s, s)
    g += pills(x + w / 2, by + 60 * s, s)
    g += stick(x + 30 * s, by + 72 * s, 0.8 * s) + stick(x + 74 * s, by + 72 * s, 0.8 * s)
    h = lid_h + hinge + base_h
    g += port(x + w / 2, y + h, s)
    return g, (x + w / 2, y + h), w, h


def horizontal(x, y, color, s=1.0):
    w, h = 200 * s, 104 * s
    g = '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (x, y, w, h, 26 * s, color)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#ffffff" opacity=".18"/>' % (x + 16 * s, y + 4 * s, w - 32 * s, 6 * s, 3 * s)
    g += screen(x + 52 * s, y + 12 * s, 96 * s, 76 * s, s)
    g += dpad(x + 27 * s, y + 36 * s, s) + abxy(x + 173 * s, y + 36 * s, s)
    g += stick(x + 27 * s, y + 74 * s, 0.85 * s) + stick(x + 173 * s, y + 74 * s, 0.85 * s)
    g += pills(x + w / 2, y + 94 * s, s)
    g += port(x + w / 2, y + h, s)
    return g, (x + w / 2, y + h), w, h


def usbc_plug(cx, top, s=1.0, down=True):
    """USB-C plug hanging from a port at (cx, top): metal tongue + overmold, cable leaves downward."""
    t = ('<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#d9d9e3"/>' % (cx - 5 * s, top, 10 * s, 6 * s, 2.5 * s)
         + '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (cx - 7 * s, top + 5 * s, 14 * s, 18 * s, 4 * s, PLUG)
         + '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#ffffff" opacity=".25"/>' % (cx - 5 * s, top + 8 * s, 3 * s, 12 * s, 1.5 * s))
    return t, top + 23 * s


def link_cable(a, b, s=1.0, sag=70, label=True):
    """USB-C <-> USB-C cable between two ports with a small hub at the lowest point."""
    pa, ya = usbc_plug(a[0], a[1], s)
    pb, yb = usbc_plug(b[0], b[1], s)
    low = max(ya, yb) + sag * s
    mx = (a[0] + b[0]) / 2
    path = ("M%g %g C%g %g %g %g %g %g S%g %g %g %g"
            % (a[0], ya, a[0], low, mx - 40 * s, low, mx, low, b[0], low, b[0], yb))
    g = '<path d="%s" fill="none" stroke="%s" stroke-width="%g" stroke-linecap="round"/>' % (path, "#15132a", 9 * s)
    g += '<path d="%s" fill="none" stroke="%s" stroke-width="%g" stroke-linecap="round"/>' % (path, CABLE, 5.5 * s)
    g += pa + pb
    # middle hub (the classic link cable had one): small capsule with a seam
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s" stroke="#15132a" stroke-width="%g"/>' % (
        mx - 16 * s, low - 9 * s, 32 * s, 18 * s, 9 * s, PLUG, 2 * s)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (mx - 2 * s, low - 6 * s, 4 * s, 12 * s, 2 * s, ACCENT)
    return g, low


def otg_adapter(cx, top, s=1.0):
    """OTG adapter in a port at (cx, top): USB-C male neck, the adapter body with "OTG" on it and the
    USB-A plug of the cable in its side socket. Returns (svg, (x, y) where the cable leaves)."""
    bw, bh = 31 * s, 16 * s
    bx, by = cx - 14 * s, top + 6 * s
    g = '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#d9d9e3"/>' % (cx - 3.5 * s, top - 1 * s, 7 * s, 8 * s, 1.5 * s)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s" stroke="#15132a" stroke-width="%g"/>' % (
        bx, by, bw, bh, 3.5 * s, PLUG, 1.5 * s)
    g += pixel_text("OTG", bx + bw / 2, by + 0.6 * s, 0.95 * s, "#ffffff", center=True)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#d9d9e3"/>' % (bx + bw, by + 3.5 * s, 7 * s, 9 * s, 1 * s)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="%s"/>' % (bx + bw + 6 * s, by + 2 * s, 11 * s, 12 * s, 3 * s, PLUG)
    g += '<rect x="%g" y="%g" width="%g" height="%g" rx="%g" fill="#ffffff" opacity=".25"/>' % (
        bx + bw + 7.5 * s, by + 4 * s, 2.5 * s, 8 * s, 1.2 * s)
    return g, (bx + bw + 17 * s, by + bh / 2)


def power_arrow(x0, x1, y, s=1.0):
    """Small power-direction arrow (from the console with the adapter to the other one)."""
    return ('<path d="M%g %g H%g" stroke="%s" stroke-width="%g" stroke-linecap="round"/>'
            '<path d="M%g %g L%g %g L%g %g Z" fill="%s" stroke="%s" stroke-width="%g" stroke-linejoin="round"/>'
            % (x0, y, x1 - 6 * s, ACCENT, 4 * s, x1 - 10 * s, y - 7 * s, x1, y, x1 - 10 * s, y + 7 * s,
               ACCENT, ACCENT, 2 * s))


def otg_cable(a, b, s=1.0, sag=40, width=(9, 5.5)):
    """The recommended cable: OTG adapter in port a (this console powers the cable), a USB-A to USB-C
    cable to port b. Returns (svg, lowest y)."""
    ad, (x0, y0) = otg_adapter(a[0], a[1], s)
    pb, yb = usbc_plug(b[0], b[1], s)
    low = max(y0, yb) + sag * s
    path = "M%g %g C%g %g %g %g %g %g" % (x0, y0, x0 + (b[0] - x0) * 0.35, low, b[0], low + 6 * s, b[0], yb)
    g = '<path d="%s" fill="none" stroke="#15132a" stroke-width="%g" stroke-linecap="round"/>' % (path, width[0] * s)
    g += '<path d="%s" fill="none" stroke="%s" stroke-width="%g" stroke-linecap="round"/>' % (path, CABLE, width[1] * s)
    return g + ad + pb, low


def wifi(cx, cy, s=1.0, color=WIFI, rotate=0):
    g = '<g transform="rotate(%g %g %g)">' % (rotate, cx, cy)
    for r in (14, 28, 42):
        rr = r * s
        g += ('<path d="M%g %g A%g %g 0 0 1 %g %g" fill="none" stroke="%s" stroke-width="%g" stroke-linecap="round"/>'
              % (cx - rr * 0.707, cy - rr * 0.707, rr, rr, cx + rr * 0.707, cy - rr * 0.707, color, 7 * s))
    g += '<circle cx="%g" cy="%g" r="%g" fill="%s"/></g>' % (cx, cy, 5 * s, color)
    return g


def defs():
    return ('<defs>'
            '<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="%s"/><stop offset="1" stop-color="%s"/></linearGradient>'
            '<linearGradient id="lcd" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#bff3e6"/><stop offset="1" stop-color="#7cc9d8"/></linearGradient>'
            '<pattern id="grid" width="16" height="16" patternUnits="userSpaceOnUse"><rect width="2" height="2" fill="#ffffff" opacity=".05"/></pattern>'
            '</defs>' % (BG0, BG1))


def svg(w, h, body, title):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" aria-label="%s">'
            '<title>%s</title>%s%s</svg>\n' % (w, h, w, h, title, title, defs(), body))


def bg(w, h, r=0):
    return ('<rect width="%d" height="%d" rx="%d" fill="url(#bg)"/><rect width="%d" height="%d" rx="%d" fill="url(#grid)"/>'
            % (w, h, r, w, h, r))


COL = {"vertical": "#e9e4f7", "clamshell": "#9d8cf0", "horizontal": "#5fd3c4", "compact": "#ffb38a"}


def banner():
    W, H = 1280, 560
    b = bg(W, H)
    b += pixel_text("PIXELTETHER", W / 2, 34, 7, "#15132a", center=True)  # shadow
    b += pixel_text("PIXELTETHER", W / 2 - 4, 30, 7, "#ffffff", center=True)
    b += pixel_text("Plug & Play & Transfer", W / 2, 152, 3, ACCENT, center=True)
    # OTG cable pair (left): vertical dual-stick (OTG adapter, gives power) -> clamshell
    g1, p1, _, _ = vertical_dual(130, 236, COL["vertical"])
    g2, p2, _, _ = clamshell(370, 236 - 6, COL["clamshell"])
    cab, low = otg_cable(p1, p2, 1.3, sag=18, width=(7, 4.25))
    b += g1 + g2 + cab
    b += power_arrow((p1[0] + p2[0]) / 2 - 14, (p1[0] + p2[0]) / 2 + 22, low - 30)
    b += pixel_text("OTG Cable Link", (p1[0] + p2[0]) / 2, low + 40 - 14, 2, CABLE, center=True)
    # Wi-Fi pair (right): horizontal <-> compact
    g3, p3, w3, h3 = horizontal(700, 280, COL["horizontal"])
    g4, p4, w4, h4 = vertical_compact(1040, 248, COL["compact"])
    b += g3 + g4
    mid = (700 + w3 + 1040) / 2
    b += wifi(700 + w3 + 14, 332, 0.8, rotate=90) + wifi(1040 - 14, 332, 0.8, rotate=-90)
    b += pixel_text("Wi-Fi Link", (700 + 1040 + w4) / 2, 500, 2, WIFI, center=True)
    return svg(W, H, b, "PixelTether - link two handhelds by OTG cable or Wi-Fi")


def logo():
    S = 512
    b = bg(S, S, 96)
    g1, p1, _, _ = vertical_dual(70, 108, COL["vertical"], 1.05)
    g2, p2, _, _ = vertical_dual(332, 108, COL["clamshell"], 1.05)
    cab, _ = link_cable(p1, p2, 1.05, sag=36)
    b += cab + g1 + g2
    b += wifi(256, 216, 1.3)
    return svg(S, S, b, "PixelTether logo")


def badge_usbc():
    W, H = 360, 140
    b = bg(W, H, 28)
    # horizontal cable with a plug at each end (plugs point outwards)
    y = 70
    b += '<path d="M70 %d H290" stroke="#15132a" stroke-width="10" stroke-linecap="round"/>' % y
    b += '<path d="M70 %d H290" stroke="%s" stroke-width="6" stroke-linecap="round"/>' % (y, CABLE)
    for cx, sgn in ((52, -1), (308, 1)):
        b += '<rect x="%g" y="%g" width="34" height="26" rx="7" fill="%s"/>' % (cx - 17, y - 13, PLUG)
        b += '<rect x="%g" y="%g" width="14" height="14" rx="4" fill="#d9d9e3"/>' % (cx + sgn * 17 - (14 if sgn < 0 else 0), y - 7)
    b += '<rect x="164" y="%d" width="32" height="20" rx="10" fill="%s" stroke="#15132a" stroke-width="2"/>' % (y - 10, PLUG)
    b += '<rect x="178" y="%d" width="4" height="12" rx="2" fill="%s"/>' % (y - 6, ACCENT)
    b += pixel_text("USB-C", W / 2, 96, 2, "#ffffff", center=True)
    return svg(W, H, b, "USB-C to USB-C cable link")


def badge_otg():
    """Same card as link-usbc.svg / link-wifi.svg: the recommended OTG cable."""
    W, H = 360, 140
    b = bg(W, H, 28)
    g1, p1, _, _ = vertical_compact(26, 12, COL["vertical"], 0.55)
    g2, p2, _, _ = vertical_compact(281, 12, COL["clamshell"], 0.55)
    cab, _ = otg_cable(p1, p2, 0.85, sag=8, width=(8.2, 4.7))
    b += g1 + g2 + cab
    b += pixel_text("OTG", W / 2, 22, 2, "#ffffff", center=True)
    b += power_arrow(W / 2 - 20, W / 2 + 22, 72)
    return svg(W, H, b, "OTG cable link")


def badge_wifi():
    W, H = 360, 140
    b = bg(W, H, 28)
    g1, _, _, _ = vertical_compact(26, 24, COL["vertical"], 0.55)
    g2, _, _, _ = vertical_compact(281, 24, COL["clamshell"], 0.55)
    b += g1 + g2 + wifi(96, 58, 0.7, rotate=90) + wifi(264, 58, 0.7, rotate=-90)
    b += pixel_text("Wi-Fi", W / 2, 92, 2, "#ffffff", center=True)
    return svg(W, H, b, "Wi-Fi link")


def console_card(kind, title):
    W, H = 300, 330
    b = bg(W, H, 32)
    fn = {"vertical": vertical_dual, "clamshell": clamshell, "horizontal": horizontal, "compact": vertical_compact}[kind]
    _, _, w, h = fn(0, 0, COL[kind])
    g, p, w, h = fn((W - w) / 2, 26 + (190 - h) / 2, COL[kind])
    b += g
    plug, _ = usbc_plug(p[0], p[1], 1.0)
    b += plug
    b += wifi(W - 46, 70, 0.55)
    b += pixel_text(title, W / 2, 268, 2, "#ffffff", center=True)
    return svg(W, H, b, title + " handheld (generic silhouette)")


def main(out):
    os.makedirs(os.path.join(out, "consoles"), exist_ok=True)
    files = {
        "banner.svg": banner(), "logo.svg": logo(),
        "link-usbc.svg": badge_usbc(), "link-wifi.svg": badge_wifi(), "link-otg.svg": badge_otg(),
        "consoles/vertical-dual-stick.svg": console_card("vertical", "Vertical"),
        "consoles/clamshell.svg": console_card("clamshell", "Clamshell"),
        "consoles/horizontal.svg": console_card("horizontal", "Horizontal"),
        "consoles/vertical-compact.svg": console_card("compact", "Compact"),
    }
    for name, data in files.items():
        with open(os.path.join(out, name), "w") as f:
            f.write(data)
        print("wrote", name, len(data))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "assets"))
