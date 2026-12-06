"""Animated illustrations shown above a screen's rows (purely visual; no behaviour).

A screen returns a scene dict from Screen.scene(app); view.py reserves a few text lines at the top
of the body and calls draw(). Labels are drawn as normal text inside the panel columns, so the
overflow/overlap guarantees of the layout tests still hold.

Scene kinds:
  hero                       main menu: two consoles linked by cable + Wi-Fi
  cable  state=idle|waiting|joining|connected  p=0..1   USB Direct
  wifi   state=idle|waiting|joining|connected  p=0..1   Wi-Fi Direct, SoftAP, LAN
  peers  names=[...] sel=index|None                       consoles found, floating
  pair   code="4827"                                      pairing code between two consoles
  status link=cable|wifi connected=bool                   connection status
  buddy  mode=happy|working|success|look t0=s progress=None|0..1|-1   Pixelthe (updater, status, Wi-Fi host)
  rooms  names=[...] sel=index|None                       Wi-Fi rooms found: a floating Pixelthe per room
Common keys: label (text), tone (None|ok|warn|bad), lines (text lines requested).
"""
import math

from . import art, buddy

LINES = {"hero": 4, "cable": 5, "wifi": 5, "peers": 5, "pair": 4, "status": 4, "buddy": 8, "rooms": 6}
TONE = {None: (240, 238, 250), "ok": (110, 231, 150), "warn": (255, 207, 90), "bad": (255, 110, 130)}


def lines_for(scene, L, top):
    """Text lines to reserve for `scene` (0 = do not draw it: too little room)."""
    if not scene:
        return 0
    want = scene.get("lines") or LINES.get(scene.get("kind"), 4)
    if L.w >= 640:        # roomy screens: the illustration takes about half of the body (text goes below it)
        want = max(want, (L.body_lines + 1) // 2)
    reserve = 3 if (L.w >= 1600 and L.body_lines <= 9) else 4      # lines kept for the text below
    k = min(want, L.body_lines - top - reserve)
    return k if k >= 3 else 0


def _label(c, L, y, text, tone):
    if not text:
        return
    s = text[:L.cols]
    x = L.text_x + (L.cols * L.cw - L.text_w(s)) // 2
    c.text(x, y + (L.lh - L.ch) // 2, s, TONE.get(tone, TONE[None]), L.s)


def _pair_geometry(L, x, w, gy, gh, units_h, gap_units, right=art.COMPACT, left=art.VERTICAL):
    """Unit size and origins for two consoles side by side, bottoms aligned."""
    units_w = left.w + gap_units + right.w
    u = max(0, min(gh // units_h, (w - 2 * L.pad) // (units_w + 2)))
    if u < 1:
        return None
    x0 = x + (w - units_w * u) // 2
    y0 = gy + (gh - units_h * u) // 2
    lx, ly = x0, y0
    rx, ry = x0 + (left.w + gap_units) * u, y0 + (left.h - right.h) * u
    return u, (lx, ly), (rx, ry)


def _badge(c, L, y, badge):
    """Pinned status badge (icon + text, tone colour) on the last line of the scene: never scrolls."""
    col = TONE.get(badge.get("tone"), TONE[None])
    u = max(1, L.ch // 8)
    s = badge["text"][:L.cols - 3]
    total = 7 * u + L.cw + L.text_w(s)
    x0 = L.text_x + (L.cols * L.cw - total) // 2
    art.icon(c, badge["icon"], x0, y + (L.lh - 7 * u) // 2, u, col)
    c.text(x0 + 7 * u + L.cw, y + (L.lh - L.ch) // 2, s, col, L.s)


def draw(c, L, scene, x, y, w, k, now):
    kind = scene.get("kind")
    label = scene.get("label")
    badge = scene.get("badge")
    show_label = label is not None and not (badge and k < 4)     # tight scene: the badge wins over the label
    nb = 1 if badge else 0
    gh = (k - nb - (1 if show_label or kind == "peers" else 0)) * L.lh - L.pad
    gy = y + L.pad // 2
    label_y = y + (k - 1 - nb) * L.lh
    if kind == "rooms" and scene.get("names"):
        gh = (k - nb - 2) * L.lh - L.pad                 # one line for the names, one for the label
    fn = {"hero": _hero, "cable": _cable, "wifi": _wifi, "peers": _peers, "pair": _pair, "status": _status,
          "buddy": _buddy, "rooms": _rooms}.get(kind)
    if fn:
        fn(c, L, scene, x, gy, w, gh, now, label_y)
    if kind != "peers" and show_label:
        _label(c, L, label_y, label, scene.get("tone"))
    if badge:
        _badge(c, L, y + (k - 1) * L.lh, badge)


# ------------------------------------------------------------------ cable (USB-C)
def _cable_drawing(c, u, left, right, state, p, now, lpos, rpos, power=None, adapter=None):
    lcd = {"idle": "blank", "waiting": "dots", "joining": "dots", "connected": "heart"}[state]
    if state == "connected" and p < 1:
        lcd = "dots"
    lp = art.console(c, left, lpos[0], lpos[1], u, art.BODY[0], lcd, now)
    rp = art.console(c, right, rpos[0], rpos[1], u, art.BODY[1], lcd, now + 0.4)
    ax, ay = art.plug_down(c, lp[0], lp[1], u)
    bx, by = art.plug_down(c, rp[0], rp[1], u)
    ax -= u // 2
    bx -= u // 2
    if power == "left" and state != "idle":      # this console gives power: amber bolt beside its plug
        art.bolt(c, ax - 7 * u, ay - 3 * u, u, now)
    if adapter == "left":                        # OTG adapter on this console's plug (inside the gap)
        art.otg_adapter(c, ax + 2 * u, ay - 3 * u, u)
    elif adapter == "right":
        art.otg_adapter(c, bx - 5 * u, by - 3 * u, u)
    yb = max(ay, by) + 2 * u
    art.vline(c, ax, ay, yb, u)
    art.vline(c, bx, by, yb, u)
    mid = (ax + bx) // 2
    if state == "connected" and p >= 1:
        art.hline(c, ax, bx, yb, u)
        art.hub(c, mid, yb, u, lit=True, phase=now)
        return
    if state == "idle":
        g = 5 * u
    elif state == "waiting":
        g = int((4 + 1.5 * math.sin(now * 3.0)) * u)
    else:                                   # joining / connected animation: plugs slide together
        g = int(4 * u * (1 - min(1.0, p)))
    xl, xr = mid - g - 4 * u, mid + g + 4 * u
    art.hline(c, ax, xl, yb, u)
    art.hline(c, bx, xr, yb, u)
    art.plug_side(c, xl, yb, u, +1)
    art.plug_side(c, xr, yb, u, -1)


def _cable(c, L, sc, x, gy, w, gh, now, label_y):
    geo = _pair_geometry(L, x, w, gy, gh, art.VERTICAL.h + 7, 20)
    if geo:
        u, lpos, rpos = geo
        _cable_drawing(c, u, art.VERTICAL, art.COMPACT, sc.get("state", "idle"), sc.get("p", 1.0), now, lpos, rpos,
                       sc.get("power"), sc.get("adapter"))


# ------------------------------------------------------------------ Wi-Fi
def _wifi(c, L, sc, x, gy, w, gh, now, label_y):
    geo = _pair_geometry(L, x, w, gy, gh, art.VERTICAL.h + 1, 20)
    if not geo:
        return
    u, lpos, rpos = geo
    state = sc.get("state", "idle")
    lcd = {"idle": "blank", "waiting": "dots", "joining": "dots", "connected": "heart"}[state]
    art.console(c, art.VERTICAL, lpos[0], lpos[1], u, art.BODY[0], lcd, now)
    art.console(c, art.COMPACT, rpos[0], rpos[1], u, art.BODY[2], lcd, now + 0.4)
    cy = lpos[1] + 6 * u
    if state == "connected":
        level = 3
    elif state == "idle":
        level = 0
    else:
        level = int(now * (6 if state == "joining" else 3)) % 4
    if state == "connected":
        # one shared signal between the two consoles: no overlapping arcs
        mid = (lpos[0] + art.VERTICAL.w * u + rpos[0]) // 2
        art.waves(c, mid, cy + 5 * u, u, 0, 3)
        art.hub(c, mid, cy + 9 * u, u, lit=True, phase=now)
        return
    art.waves(c, lpos[0] + (art.VERTICAL.w + 2) * u, cy, u, +1, level)
    art.waves(c, rpos[0] - 2 * u, cy, u, -1, level)


# ------------------------------------------------------------------ hero (main menu)
def _hero(c, L, sc, x, gy, w, gh, now, label_y):
    geo = _pair_geometry(L, x, w, gy, gh, art.VERTICAL.h + 7, 22, right=art.CLAMSHELL)
    if not geo:
        return
    u, lpos, rpos = geo
    _cable_drawing(c, u, art.VERTICAL, art.CLAMSHELL, "connected", 1.0, now, lpos, rpos)
    level = int(now * 2) % 4
    art.waves(c, (lpos[0] + art.VERTICAL.w * u + rpos[0]) // 2, lpos[1] + 9 * u, u, 0, max(1, level))


# ------------------------------------------------------------------ pairing
def _pair(c, L, sc, x, gy, w, gh, now, label_y):
    code = str(sc.get("code") or "")
    geo = _pair_geometry(L, x, w, gy, gh, art.VERTICAL.h + 1, 28)
    if not geo:
        return
    u, lpos, rpos = geo
    art.console(c, art.VERTICAL, lpos[0], lpos[1], u, art.BODY[0], "heart" if code else "dots", now)
    art.console(c, art.COMPACT, rpos[0], rpos[1], u, art.BODY[1], "heart" if code else "dots", now)
    if not code:
        return
    gap_x0 = lpos[0] + art.VERTICAL.w * u
    gap_w = rpos[0] - gap_x0
    s = " ".join(code)
    for scale in (L.s * 3, L.s * 2, L.s):
        tw = len(s) * L.cw // L.s * scale
        th = L.ch // L.s * scale
        if tw <= gap_w - 2 * u and th <= gh:
            break
    tx = gap_x0 + (gap_w - tw) // 2
    ty = gy + (gh - th) // 2
    c.rect(tx - u, ty - u, tw + 2 * u, th + 2 * u, art.mix(art.BG0, art.AMBER, 0.18))
    c.text(tx, ty, s, art.AMBER, scale)


# ------------------------------------------------------------------ status
def _status(c, L, sc, x, gy, w, gh, now, label_y):
    connected = bool(sc.get("connected"))
    if sc.get("link") == "cable":
        geo = _pair_geometry(L, x, w, gy, gh, art.VERTICAL.h + 7, 20)
        if geo:
            u, lpos, rpos = geo
            _cable_drawing(c, u, art.VERTICAL, art.COMPACT, "connected" if connected else "idle", 1.0, now, lpos, rpos)
    else:
        _wifi(c, L, dict(sc, state="connected" if connected else "idle"), x, gy, w, gh, now, label_y)


# ------------------------------------------------------------------ buddy (updater)
def _buddy(c, L, sc, x, gy, w, gh, now, label_y):
    mode = sc.get("mode") or "happy"
    bar = "progress" in sc
    u = buddy.fit_unit(gh, w, L.s, mode, bar)
    if u:
        buddy.draw(c, x + w // 2, gy, gh, u, now - float(sc.get("t0") or 0.0), mode,
                   sc.get("progress"), bar, w)


# ------------------------------------------------------------------ rooms (Wi-Fi: floating Pixelthes)
ROOM_GLOW = art.mix(art.BG1, art.AMBER, 0.22)


def _rooms(c, L, sc, x, gy, w, gh, now, label_y):
    """One floating Pixelthe per room found, its console name below; the selected room glows and sparkles.
    No room yet: one Pixelthe looking around (searching)."""
    names = list(sc.get("names") or [])
    t = now - float(sc.get("t0") or 0.0)
    if not names:
        u = buddy.fit_unit(gh, w, L.s, "look", False)
        if u:
            buddy.draw(c, x + w // 2, gy, gh, u, t, "look", w=w)
        return
    sel = sc.get("sel")
    longest = max(len(s) for s in names)
    n = next((m for m in (3, 2) if m <= len(names) and L.cols // m - 1 >= longest), 1)
    first = 0 if sel is None else max(0, min(sel - 1, len(names) - n))
    names = names[first:first + n]
    sel = None if sel is None else sel - first
    if sel is not None and not 0 <= sel < n:
        sel = None
    slot_cols = max(1, L.cols // n)
    slot_px = slot_cols * L.cw
    u = min(buddy.fit_unit(gh, slot_px, L.s, "float", False), gh // buddy.needed_units("float", False))
    name_y = label_y - L.lh
    for i, name in enumerate(names):
        sx0 = L.text_x + i * slot_px
        cx = sx0 + slot_px // 2
        if u >= 1:
            if i == sel:                       # soft glow panel behind the selected room
                c.rect(sx0 + L.cw // 2, gy, slot_px - L.cw, gh + L.lh, ROOM_GLOW)
            buddy.draw(c, cx, gy, gh, u, t + i * 0.8, "float", w=slot_px, sparkles=2 if i == sel else 0)
        s = name[:max(1, slot_cols - 1)]
        tx = sx0 + (slot_px - L.text_w(s)) // 2
        c.text(tx, name_y + (L.lh - L.ch) // 2, s, art.AMBER if i == sel else TONE[None], L.s)


# ------------------------------------------------------------------ peers (floating consoles)
def _peers(c, L, sc, x, gy, w, gh, now, label_y):
    names = list(sc.get("names") or [])
    sel = sc.get("sel")
    if not names:
        _wifi(c, L, {"state": "waiting"}, x, gy, w, gh, now, label_y)
        return
    # as many consoles as fit with their whole name (max 4); the window follows the selection
    longest = max(len(s) for s in names)
    n = next((m for m in (4, 3, 2) if m <= len(names) and L.cols // m - 1 >= longest), 1)
    first = 0 if sel is None else max(0, min(sel - 1, len(names) - n))
    names = names[first:first + n]
    sel = None if sel is None else sel - first
    if sel is not None and not 0 <= sel < n:
        sel = None
    slot_cols = max(1, L.cols // n)
    slot_px = slot_cols * L.cw
    tallest = max(art.KINDS[i % 4].h for i in range(n)) + 4
    widest = max(art.KINDS[i % 4].w for i in range(n)) + 3
    u = max(0, min(gh // tallest, slot_px // widest))
    for i, name in enumerate(names):
        sp = art.KINDS[i % 4]
        cx = L.text_x + i * slot_px + slot_px // 2
        if u >= 1:
            dy = int(round(math.sin(now * 2.2 + i * 1.3) * 1.2 * u))
            sx = cx - sp.w * u // 2
            sy = gy + (gh - sp.h * u) // 2 + dy
            glow = art.mix(art.BG1, art.AMBER, 0.55) if i == sel else None
            art.console(c, sp, sx, sy, u, art.BODY[i % len(art.BODY)], "heart" if i == sel else "blank", now, glow)
            # shadow under the floating console
            c.rect(cx - sp.w * u // 3, gy + gh - u, 2 * sp.w * u // 3, u, art.mix(art.BG0, art.INK, 0.6))
        s = name[:max(1, slot_cols - 1)]
        tx = L.text_x + i * slot_px + (slot_px - L.text_w(s)) // 2
        col = art.AMBER if i == sel else TONE[None]
        c.text(tx, label_y + (L.lh - L.ch) // 2, s, col, L.s)
