"""Start-up splash (about 1.4 s, any button skips it): Pixelthe drops in and hops, the PixelTether name types itself
in under it, a few sparkles pop, then the main menu. Same idea as the phone app's intro (IntroView.kt), drawn with the
console UI's own pixel art and font; it never waits for anything and nothing runs behind it that the user would miss.
Started only by the real launcher (runner.py), so UI tests and previews see the menu directly."""
from . import art, buddy, font

DURATION = 1.4
NAME = "PixelTether"
TITLE = (240, 238, 250)
ACCENT = (94, 234, 212)
AMBER = (255, 207, 90)


def _ease_out(p):
    p = max(0.0, min(1.0, p))
    return 1.0 - (1.0 - p) * (1.0 - p)


def draw(c, L, t):
    """Frame of the splash at t seconds since it started."""
    art.background(c, 0, 0, L.w, L.h)
    s = max(1, L.s)
    title_scale = max(2, 2 * s)
    title_w = len(NAME) * font.CELL_W * title_scale
    title_h = font.CELL_H * title_scale
    band = int(L.h * 0.55)                                  # Pixelthe's band; the name goes under it
    u = buddy.fit_unit(band, L.w, s, "happy", False)
    top = (L.h - band - title_h - 4 * s) // 2
    if u:
        # 0 - 0.45 s: drops in from above the screen; then hops in place with sparkles
        drop = 1.0 - _ease_out(t / 0.45)
        off = int(drop * (top + band))
        buddy.draw(c, L.w // 2, top - off, band, u, max(0.0, t - 0.45), mode="happy",
                   sparkles=0 if t < 0.45 else None)
    # 0.35 - 1.0 s: the name types itself in, a mint cursor block after the last letter
    shown = int(len(NAME) * max(0.0, min(1.0, (t - 0.35) / 0.65)))
    if shown:
        tx = (L.w - title_w) // 2
        ty = top + band + 2 * s
        c.text(tx, ty, NAME[:shown], TITLE, title_scale)
        if shown < len(NAME):
            cw = font.CELL_W * title_scale
            c.rect(tx + shown * cw, ty, max(2, cw // 2), title_h, ACCENT)
        else:
            # a thin pixel underline once the name is complete (mint with an amber centre, like the headers)
            uy = ty + title_h + s
            c.rect(tx, uy, title_w, max(1, s), ACCENT)
            c.rect(tx + title_w // 2 - 3 * s, uy, 6 * s, max(1, s), AMBER)
