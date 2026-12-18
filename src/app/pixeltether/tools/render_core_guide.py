#!/usr/bin/env python3
"""Images for the README section "How to use the link cores": a generic, clean "Core Options" menu mock in
PixelTether's own pixel style (no real screenshots, no emulator branding) and two consoles linking.

Output: docs/screenshots/cores/{en,es}/gpsp_options.png, gpsp_connect.gif, gpsp_cancel.png, gambatte_options.gif
Usage:  render_core_guide.py [out_dir]
"""
import os
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)
import render_previews as rp  # noqa: E402  (sets sys.path / SDL env)
import render_gifs as rg  # noqa: E402

W, H = 480, 270
FPS = 10
DELAY = 100 // FPS

STR = {
    "en": {
        "menu": "Quick Menu > Core Options",
        "gba": [("Start Link Connection", "Press Left/Right to connect"), ("Link Cable Mode", "Two local GBAs"),
                ("Cable Link Input Buffer", "2 - Balanced"), ("Share my ROM for the link", "enabled")],
        "connect_now": "Connect now",
        "waiting": "Waiting for the other console... Choose Start Link Connection on the other console too. "
                   "Change this option again to cancel.",
        "receiving": "Receiving game from the other console... %d%%",
        "linked": "Cable Link connected.",
        "cancelled": "Link cancelled",
        "a": "Console A", "b": "Console B",
        "gb_show": "Show Game Link Settings", "gb_mode": "Game Link Mode",
        "disabled": "disabled", "enabled": "enabled", "off": "Not Connected", "auto": "Direct Link Auto",
        "reopen": "Reopen the Quick Menu",
        "connected": "Connected",
        "gba_title": "gpSP (GBA)", "gb_title": "Gambatte (GB / GBC)",
    },
    "es": {
        "menu": "Menú rápido > Opciones del core",
        "gba": [("Start Link Connection", "Press Left/Right to connect"), ("Link Cable Mode", "Two local GBAs"),
                ("Cable Link Input Buffer", "2 - Balanced"), ("Share my ROM for the link", "enabled")],
        "connect_now": "Connect now",
        "waiting": "Esperando a la otra consola... Elige Start Link Connection también en la otra consola. "
                   "Cambia esta opción otra vez para cancelar.",
        "receiving": "Recibiendo juego de la otra consola... %d%%",
        "linked": "Cable Link conectado.",
        "cancelled": "Enlace cancelado",
        "a": "Consola A", "b": "Consola B",
        "gb_show": "Show Game Link Settings", "gb_mode": "Game Link Mode",
        "disabled": "disabled", "enabled": "enabled", "off": "Not Connected", "auto": "Direct Link Auto",
        "reopen": "Vuelve a abrir el Menú rápido",
        "connected": "Connected",
        "gba_title": "gpSP (GBA)", "gb_title": "Gambatte (GB / GBC)",
    },
}


def wrap(s, cols):
    out, cur = [], ""
    for word in s.split():
        if cur and len(cur) + 1 + len(word) > cols:
            out.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    return out + ([cur] if cur else [])


def text_c(c, x, y, w, s, col, scale=1):
    from ui import font
    c.text(x + (w - font.text_width(s, scale)) // 2, y, s, col, scale)


def bg(c):
    from ui import art
    art.background(c, 0, 0, W, H)


def header(c, title):
    from ui import view
    c.rect(0, 0, W, 28, view.HEADER)
    c.rect(0, 27, W, 1, view.LINE)
    c.text(12, 6, title, view.ACCENT, 1)


def options_list(c, lang, items, sel, title=None, y0=40):
    """items: [(label, value)]. The selected row is highlighted; values are right-aligned."""
    from ui import font, view
    s = STR[lang]
    header(c, title or s["menu"])
    c.rect(8, 36, W - 16, 4 + 28 * len(items), view.PANEL)
    for i, (label, value) in enumerate(items):
        y = y0 + 2 + i * 28
        on = i == sel
        if on:
            c.rect(10, y, W - 20, 26, view.SELECT)
            c.rect(10, y, 3, 26, view.AMBER)
        c.text(20, y + 5, label, view.TEXT if on else view.MUTED, 1)
        vcol = view.AMBER if on else view.ACCENT
        c.text(W - 20 - font.text_width(value, 1), y + 5, value, vcol, 1)


def footer_note(c, s, col=None):
    from ui import view
    c.rect(0, H - 28, W, 28, view.HEADER)
    c.rect(0, H - 28, W, 1, view.LINE)
    text_c(c, 0, H - 22, W, s, col or view.TEXT, 1)


# ------------------------------------------------------------------ console panels (the two linked consoles)
def game_screen(c, x, y, w, h, t, frozen=False, tone=0):
    """A tiny made-up game (a block hopping over a floor), clearly not any real game."""
    sky = (120, 190, 210) if tone == 0 else (150, 140, 215)
    c.rect(x, y, w, h, sky)
    c.rect(x, y + h - 22, w, 22, (70, 150, 120))
    for k in range(5):
        px = x + w - ((k * 61 + (0 if frozen else int(t * 30))) % (w + 24))
        l, r = max(x, px), min(x + w, px + 24)
        if r > l:
            c.rect(l, y + 14 + (k % 3) * 12, r - l, 6, (235, 240, 250))
    ph = 0 if frozen else (t * 2.2) % 1.0
    hop = int(abs(((ph * 2) % 2) - 1) * 0 + (1 - (2 * ph - 1) ** 2) * 26)
    c.rect(x + w // 2 - 8, y + h - 22 - 16 - hop, 16, 16, (255, 190, 90))
    c.rect(x + w // 2 - 3, y + h - 22 - 12 - hop, 3, 3, (28, 26, 51))


def console_panel(c, lang, x, y, w, h, name, body, t, frozen, lines, tone, status=None):
    from ui import art, view
    c.rect(x, y, w, h, body)
    c.rect(x + 6, y + 6, w - 12, h - 12, art.BEZEL)
    sh = 64
    game_screen(c, x + 12, y + 30, w - 24, sh, t, frozen, tone)
    c.text(x + 12, y + 8, name, art.WHITE, 1)
    if frozen:
        c.rect(x + 12, y + 30, w - 24, sh, (0, 0, 0))                    # frozen: dim the picture
        c.rect(x + 12, y + 30, w - 24, sh, (40, 36, 80))
        game_screen(c, x + 12, y + 30, w - 24, sh, t, True, tone)
        for yy in range(y + 30, y + 30 + sh, 4):                         # scanlines mark the freeze
            c.rect(x + 12, yy, w - 24, 1, (30, 28, 60))
    ty = y + 30 + sh + 8
    for ln, col in lines:
        c.text(x + 12, ty, ln, col, 1)
        ty += 16
    if status:
        text_c(c, x, y + h - 26, w, status[0], status[1], 1)


def sample_t(f):
    return f / float(FPS)


# ------------------------------------------------------------------ pictures
def pic_gpsp_options(c, lang):
    s = STR[lang]
    bg(c)
    options_list(c, lang, s["gba"], 0)
    footer_note(c, s["gba_title"])


def pic_gpsp_cancel(c, lang):
    from ui import view
    s = STR[lang]
    bg(c)
    header(c, s["menu"])
    pw = (W - 36) // 2
    console_panel(c, lang, 12, 40, pw, 200, s["a"], (233, 228, 247), 3.0, True,
                  [(l, view.MUTED) for l in wrap(s["cancelled"], 25)], 0, None)
    console_panel(c, lang, 24 + pw, 40, pw, 200, s["b"], (157, 140, 240), 3.0, False, [], 1, None)
    footer_note(c, s["cancelled"], view.AMBER)


def frames_gpsp_connect(c, lang):
    from ui import view
    s = STR[lang]
    pw = (W - 36) // 2
    out = []
    total = 72
    for f in range(total):
        t = f / float(FPS)
        bg(c)
        header(c, "%s  -  %s" % (s["gba_title"], s["gba"][0][0]))
        a_frozen = 10 <= f
        a_lines, b_lines, a_status, b_status = [], [], None, None
        a_val = s["gba"][0][1] if f < 10 else s["connect_now"]
        b_val = s["gba"][0][1] if f < 28 else s["connect_now"]
        if f < 10:
            a_lines = [(l, view.AMBER) for l in wrap(a_val, 24)]
        elif f < 50:
            a_lines = [(l, view.AMBER) for l in wrap(s["waiting"], 24)]
        if f < 28:
            b_lines = [(l, view.ACCENT) for l in wrap(b_val, 24)]
        elif f < 36:
            b_lines = [(l, view.AMBER) for l in wrap(b_val, 24)]
        elif f < 50:
            pct = min(100, int(45 * (f - 36) / 7.0)) if f < 43 else min(100, 45 + int(55 * (f - 43) / 6.0))
            b_lines = [(l, view.AMBER) for l in wrap(s["receiving"] % pct, 24)]
            b_frozen_now = True
        linked = f >= 50
        if linked:
            a_status = (s["linked"], view.OK)
            b_status = (s["linked"], view.OK)
        b_frozen = 28 <= f < 50
        a_frozen = 10 <= f < 50
        console_panel(c, lang, 12, 38, pw, 224, s["a"], (233, 228, 247), t, a_frozen, a_lines, 0, a_status)
        console_panel(c, lang, 24 + pw, 38, pw, 224, s["b"], (157, 140, 240), t, b_frozen, b_lines, 1, b_status)
        out.append(bytes(_read(c)))
    return out


def _read(c):
    cw, ch, px = c.read_pixels()
    return px


def frames_gambatte(c, lang):
    from ui import view
    s = STR[lang]
    seq = []
    one = [(s["gb_show"], s["disabled"])]
    one_on = [(s["gb_show"], s["enabled"])]
    two_off = [(s["gb_show"], s["enabled"]), (s["gb_mode"], s["off"])]
    two_on = [(s["gb_show"], s["enabled"]), (s["gb_mode"], s["auto"])]
    plan = [(one, 0, None, None, 12), (one_on, 0, None, None, 8), (one_on, 0, s["reopen"], view.AMBER, 10),
            (two_off, 1, None, None, 8), (two_on, 1, None, None, 8), (two_on, 1, s["connected"], view.OK, 16)]
    for items, sel, note, col, n in plan:
        for _ in range(n):
            bg(c)
            options_list(c, lang, items, sel)
            footer_note(c, note or s["gb_title"], col)
            seq.append(bytes(_read(c)))
    return seq


def main(argv):
    from ui.render import SDLCanvas
    out = argv[0] if argv else os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(TOOLS)))), "docs", "screenshots", "cores")
    c = SDLCanvas(offscreen=(W, H))
    try:
        for lang in ("en", "es"):
            d = os.path.join(out, lang)
            os.makedirs(d, exist_ok=True)
            for name, fn in (("gpsp_options", pic_gpsp_options), ("gpsp_cancel", pic_gpsp_cancel)):
                fn(c, lang)
                cw, ch, px = c.read_pixels()
                rp.write_png(os.path.join(d, name + ".png"), cw, ch, px)
            for name, fn in (("gpsp_connect", frames_gpsp_connect), ("gambatte_options", frames_gambatte)):
                frames = [(f, DELAY) for f in fn(c, lang)]
                path = os.path.join(d, name + ".gif")
                size, n, pal, ncol = rg.write_gif(path, W, H, frames)
                print("%s %d KiB, %d frames, %d colours" % (path, size // 1024, n, pal))
    finally:
        c.close()


if __name__ == "__main__":
    main(sys.argv[1:])
