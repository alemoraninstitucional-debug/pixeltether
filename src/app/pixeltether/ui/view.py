"""Drawing of the app state onto a Canvas. Everything is word-wrapped to the layout columns."""
from . import art, buddy, scenes
from .layout import wrap
from .screens import short_name

BG = (30, 26, 63)
HEADER = (22, 19, 48)
PANEL = (38, 33, 80)
PANEL_HI = (55, 47, 112)
SELECT = (78, 64, 160)
LINE = (67, 209, 192)
ACCENT = (94, 234, 212)
AMBER = (255, 207, 90)
TEXT = (240, 238, 250)
MUTED = (160, 154, 200)
OK = (110, 231, 150)
BAD = (255, 110, 130)
KEY_COLORS = {"A": (110, 231, 150), "B": (255, 110, 130), "X": (120, 170, 255), "Y": (255, 207, 90)}
TONES = {None: TEXT, "ok": OK, "warn": AMBER, "bad": BAD, "muted": MUTED}
STATE_COLORS = {"idle": MUTED, "searching": AMBER, "connecting": AMBER, "pairing": AMBER,
                "waiting_usb": AMBER, "connected": OK, "error": BAD}


def hint_items(app, hints, cols):
    """[(role, badge, label)] that fit on one line: least important hints are dropped first.
    role is the abstract key ('A' accept, 'B' back, ...); badge is what is printed (the button
    the user calibrated, see Pad.label)."""
    items = [(b, app.pad.label(b, app.tr), app.tr(k)) for b, k in hints]
    while items:
        if len("  ".join("%s %s" % (b, lab) for _, b, lab in items)) <= cols:
            return items
        items.pop()
    return []


LANG_HINT = {"en": "hint.lang_en", "es": "hint.lang_es"}


def screen_hints(app, scr):
    """The screen's hints plus "Y <other language>" (before the D-pad hint, which is dropped first)."""
    hints = list(scr.hints(app))
    if scr.allow_lang(app) and not app.pad.capturing:
        at = next((i for i, h in enumerate(hints) if h[0] == "D-pad"), len(hints))
        hints.insert(at, ("Y", LANG_HINT[app.other_language()]))
    return hints


def hint_parts(app, hints, cols):
    """[(button, label)] that fit on one line: least important hints are dropped first."""
    return [(b, lab) for _, b, lab in hint_items(app, hints, cols)]


def hint_text(app, hints, cols):
    """'A Select  B Back  D-pad Move', dropping the least important hints until it fits."""
    return "  ".join("%s %s" % p for p in hint_parts(app, hints, cols))


def draw_logo(c, x, y, s, phase_on=True):
    """Original mark: two handheld silhouettes joined by a cable (16s x 16s cell)."""
    art.logo(c, x, y, s)


def draw_spinner(c, x, y, size, phase, color=ACCENT):
    d = max(1, size // 4)
    pts = [(1, 0), (2, 0), (3, 1), (3, 2), (2, 3), (1, 3), (0, 2), (0, 1)]
    for i, (px, py) in enumerate(pts):
        age = (phase - i) % 8
        shade = max(0.2, 1.0 - age * 0.12)
        col = tuple(int(BG[k] + (color[k] - BG[k]) * shade) for k in range(3))
        c.rect(x + px * d, y + py * d, d - max(1, d // 4), d - max(1, d // 4), col)


def draw_header(app, c, L):
    t = app.tr
    c.rect(0, 0, L.w, L.header_h, HEADER)
    c.rect(0, L.header_h - L.s, L.w, L.s, LINE)
    state = app.status.get("state") or "idle"
    state_text = t("state." + state)
    plan = L.header_plan(t("app.title"), t("app.tagline"), state_text)
    y = L.pad if plan["line2"] else (L.header_h - L.ch) // 2
    x = L.margin
    draw_logo(c, x, y, L.s)
    x += 2 * L.cw
    title = t("app.title")
    c.text(x, y, title, TEXT, L.s)
    x += L.text_w(title) + L.cw
    if plan["tagline"]:
        if plan["line2"]:
            c.text(L.margin, y + L.ch, t("app.tagline"), MUTED, L.s)
        else:
            c.text(x, y, t("app.tagline"), MUTED, L.s)
    right = L.w - L.margin
    if plan["state_text"]:
        right -= L.text_w(state_text)
        c.text(right, y, state_text, STATE_COLORS.get(state, MUTED), L.s)
        right -= L.cw
    if plan["dot"]:
        d = L.ch // 2
        c.rect(right - d, y + (L.ch - d) // 2, d, d, STATE_COLORS.get(state, MUTED))


def draw_footer(app, c, L, hints):
    c.rect(0, L.footer_y, L.w, L.footer_h, HEADER)
    c.rect(0, L.footer_y, L.w, L.s, LINE)
    cols = (L.w - 2 * L.margin) // L.cw
    ty = L.footer_y + (L.footer_h - L.ch) // 2 + L.s // 2
    items = hint_items(app, hints, cols)
    x = L.margin
    for i, (role, btn, label) in enumerate(items):      # coloured button badges behind the key letters
        if i:
            x += 2 * L.cw
        kw = L.text_w(btn)
        c.rect(x - L.s * 2, ty - L.s, kw + L.s * 4, L.ch + L.s, KEY_COLORS.get(role, PANEL_HI))
        x += kw + L.cw + L.text_w(label)
    s = "  ".join("%s %s" % (b, lab) for _, b, lab in items)
    if s:
        c.text(L.margin, ty, s, TEXT, L.s)


ICON_COLS = 3


def build_lines(L, rows, sel_id):
    """Rows -> visual lines. Returns (lines, first_line_of_selected, last_line_of_selected)."""
    lines, first, last = [], None, None
    for r in rows:
        if r.kind == "kv":
            full = "%s: %s" % (r.label, r.text)
            wrapped = L.wrap(full)
            split = len(r.label) + 1
        else:
            wrapped = L.wrap(r.text, L.cols - ICON_COLS) if getattr(r, "icon", None) else L.wrap(r.text)
            split = 0
        is_sel = r.kind == "item" and r.id == sel_id
        indent = ICON_COLS if getattr(r, "icon", None) else 0
        for k, w in enumerate(wrapped):
            if is_sel:
                first = len(lines) if first is None else first
                last = len(lines)
            lines.append({"text": w, "row": r, "sel": is_sel, "split": split if k == 0 else 0,
                          "indent": indent, "icon": r.icon if (indent and k == 0) else None})
    return lines, first, last


def tile_label(r, inner):
    """The tile text, or its short form when one of its words would have to be broken."""
    if getattr(r, "short", None) and any(len(w) > inner for w in r.text.split()):
        return r.short
    return r.text


def grid_geometry(L, rows, cols, badge):
    """(tile_w, tile_h, gap, inner_cols, nlines, nrows) of the main-menu grid."""
    nr = (len(rows) + cols - 1) // cols
    gap = 2 * L.pad
    badge_h = L.lh if badge else 0
    tile_h = (L.body_h - badge_h - gap * (nr + 1)) // nr
    tile_w = (L.content_w - gap * (cols + 1)) // cols
    inner = max(4, (tile_w - 2 * L.pad) // L.cw)
    nlines = max(len(wrap(tile_label(r, inner), inner)) for r in rows)
    return tile_w, tile_h, gap, inner, nlines, nr


def connected_badge(app):
    """Text for the small status badge of the grid: connected peer, or a waiting / searching session
    that can be stopped with X; None when idle."""
    st = app.status
    state = st.get("state") or "idle"
    if state == "connected":
        name = st.get("peer_name")
        return app.tr("grid.connected", name=short_name(name, 0) if name else app.tr("state.connected"))
    if state == "waiting_usb":
        return app.tr("grid.waiting_cable")
    if state == "searching":
        return app.tr("grid.searching")
    return None


def badge_color(app):
    return OK if (app.status.get("state") or "idle") == "connected" else AMBER


def draw_grid(app, c, L):
    """Main menu: big tiles with an icon and a label. Only the selected tile moves (bob + 4-frame
    wiggle of its icon), driven by the clock: nothing is drawn differently between frames otherwise."""
    scr = app.screen
    rows = scr.rows(app)
    cols = scr.COLS
    badge = connected_badge(app)
    tw, th, gap, inner, nlines, nr = grid_geometry(L, rows, cols, badge)
    sel_ids = [r.id for r in rows]
    if scr.sel_id not in sel_ids:
        scr.sel_id = sel_ids[0]
    frame = int(app.now() * 5) % 4
    for idx, r in enumerate(rows):
        row, col = divmod(idx, cols)
        n_row = min(cols, len(rows) - row * cols)                  # a short last row is centred
        x = L.content_x + gap + col * (tw + gap) + (cols - n_row) * (tw + gap) // 2
        y = L.body_y + gap + row * (th + gap)
        sel = r.id == scr.sel_id
        if sel:
            c.rect(x - L.s, y - L.s, tw + 2 * L.s, th + 2 * L.s, AMBER if frame % 2 == 0 else ACCENT)
        c.rect(x, y, tw, th, SELECT if sel else PANEL_HI)
        lines = wrap(tile_label(r, inner), inner)
        text_h = nlines * L.lh
        ah = th - text_h - 2 * L.pad                      # height left for the icon
        u = min(ah // 8, (tw - 2 * L.pad) // 8)
        if u >= 1:
            step = u // 3                                  # wiggle amplitude (0 for tiny icons)
            dx = (0, 1, 0, -1)[frame] * step if sel else 0
            dy = (0, -1, 0, 0)[frame] * step if sel else 0
            ix = x + (tw - 7 * u) // 2 + dx
            iy = y + L.pad + (ah - 7 * u) // 2 + dy
            art.icon(c, r.icon, ix, iy, u, AMBER if sel else ACCENT)
            if getattr(r, "badge", None) == "caution":    # risky cable port (R36S / RK3326 legacy family)
                bu = max(1, min(u * 4 // 7, (th - 2 * L.pad) // 27))     # tile corner, clear of the icon
                art.caution(c, x + tw - L.pad - 9 * bu - L.s, y + L.pad + L.s, bu)
        ty0 = y + th - L.pad - text_h
        for i, ln in enumerate(lines):
            c.text(x + (tw - L.text_w(ln)) // 2, ty0 + i * L.lh + (L.lh - L.ch) // 2, ln,
                   TEXT if sel else MUTED, L.s)
    if badge:
        s = badge[:L.cols]
        c.text(L.content_x + (L.content_w - L.text_w(s)) // 2, L.body_y + L.body_h - L.lh + (L.lh - L.ch) // 2,
               s, badge_color(app), L.s)


def draw_body(app, c, L):
    scr = app.screen
    t = app.tr
    c.rect(L.content_x - L.s, L.body_y - L.s, L.content_w + 2 * L.s, L.body_h + 2 * L.s, PANEL_HI)
    c.rect(L.content_x, L.body_y, L.content_w, L.body_h, PANEL)
    if getattr(scr, "grid", False):
        draw_grid(app, c, L)
        return
    title = scr.title(app) if scr.show_title else None
    top = 0
    if title:
        c.rect(L.content_x, L.body_y, L.content_w, L.lh, PANEL_HI)
        c.rect(L.content_x, L.body_y + L.lh - L.s, L.content_w, L.s, LINE)
        c.text(L.text_x, L.line_y(0), title, ACCENT, L.s)
        top = 1
    scene = scr.scene(app) if hasattr(scr, "scene") else None
    k = scenes.lines_for(scene, L, top)
    if k:
        scenes.draw(c, L, scene, L.content_x, L.body_y + top * L.lh, L.content_w, k, app.now())
        top += k
    if getattr(scr, "keyboard", False) and not scr.busy:
        from . import keyboard
        keyboard.draw(app, c, L, scr, top)
        return
    if getattr(scr, "qr_view", False) and not scr.busy:
        from . import qr
        qr.draw(app, c, L, scr, top)
        return
    avail = max(1, L.body_lines - top)
    spin_phase = int(app.now() * 10) % 8
    if title and scr.spinning(app) and not scr.busy:
        sz = L.ch
        draw_spinner(c, L.content_x + L.content_w - L.pad - sz, L.body_y + (L.lh - sz) // 2, sz, spin_phase)
    if scr.busy:
        draw_spinner(c, L.text_x, L.body_y + top * L.lh + (L.lh - L.ch) // 2, L.ch, spin_phase)
        for i, ln in enumerate(L.wrap(scr.busy, L.cols - 2)[:avail]):
            c.text(L.text_x + 2 * L.cw, L.line_y(top + i), ln, MUTED, L.s)
        return
    rows = scr.rows(app)
    if k:
        rows = [r for r in rows if not getattr(r, "in_scene", False)]
    sel_ids = [r.id for r in rows if r.selectable]
    if scr.sel_id not in sel_ids:
        scr.sel_id = sel_ids[0] if sel_ids else None
    lines, first, last = build_lines(L, rows, scr.sel_id)
    more = len(lines) > avail and avail >= 3     # keep the last slot for the "more" arrows
    if more:
        avail -= 1
    maxscroll = max(0, len(lines) - avail)
    if first is not None and scr.follow:
        if first < scr.scroll:
            scr.scroll = first
        if last >= scr.scroll + avail:
            scr.scroll = last - avail + 1
        # keep section heads above the first item visible when it is near the top
        if first <= avail - 1:
            scr.scroll = 0
    scr.scroll = max(0, min(scr.scroll, maxscroll))
    visible = lines[scr.scroll:scr.scroll + avail]
    for i, ln in enumerate(visible):
        y_slot = top + i
        r = ln["row"]
        if ln["sel"]:
            c.rect(L.content_x + L.s, L.body_y + y_slot * L.lh, L.content_w - 2 * L.s, L.lh, SELECT)
            c.rect(L.content_x + L.s, L.body_y + y_slot * L.lh, L.s * 2, L.lh, AMBER)
        ty = L.line_y(y_slot)
        s = ln["text"]
        if ln.get("icon"):
            iu = max(1, L.ch // 9)
            col = AMBER if ln["sel"] else (ACCENT if r.enabled else MUTED)
            if r.kind == "text" and r.tone:
                col = TONES.get(r.tone, TEXT)            # status icons take the colour of their line
            art.icon(c, ln["icon"], L.text_x + (2 * L.cw - 7 * iu) // 2, ty + (L.ch - 7 * iu) // 2, iu, col)
        tx0 = L.text_x + ln.get("indent", 0) * L.cw
        if r.kind == "head":
            c.text(tx0, ty, s, AMBER, L.s)
        elif r.kind == "kv" and ln["split"] and len(s) >= ln["split"]:
            c.text(tx0, ty, s[:ln["split"]], MUTED, L.s)
            c.text(tx0 + L.cw * ln["split"], ty, s[ln["split"]:], TEXT, L.s)
        elif r.kind == "item":
            color = TEXT if r.enabled else MUTED
            c.text(tx0, ty, s, color, L.s)
        else:
            c.text(tx0, ty, s, TONES.get(r.tone, TEXT), L.s)
    if len(lines) > avail:      # scrollbar in the right padding
        track_y, track_h = L.body_y + top * L.lh, avail * L.lh
        w = L.pad
        x = L.content_x + L.content_w - w
        c.rect(x, track_y, w, track_h, BG)
        th = max(L.s * 2, track_h * avail // len(lines))
        ty = track_y + (track_h - th) * scr.scroll // max(1, maxscroll)
        c.rect(x, ty, w, th, ACCENT)
    if more:
        draw_more(c, L, L.body_y + (top + avail) * L.lh, scr.scroll > 0, scr.scroll < maxscroll, app.now())


def draw_more(c, L, y, up, down, now):
    """Bobbing chevrons in the last body slot: the list continues above / below."""
    u = max(1, L.ch // 10)
    bob = u if int(now * 3) % 2 else 0
    cx = L.content_x + L.content_w // 2
    cy = y + L.lh // 2
    for dirn, on, dx in ((-1, up, -4 * u), (1, down, 4 * u)):
        col = AMBER if on else PANEL_HI
        for i in range(3):
            w = (5 - 2 * i) * u if dirn > 0 else (1 + 2 * i) * u
            yy = cy - 2 * u + i * u + (bob if (on and dirn > 0) else 0) - (bob if (on and dirn < 0) else 0)
            c.rect(cx + dx - w // 2, yy, w, u, col)


def draw_dialog(c, L, text_s, color=TEXT, y=None):
    """Centered panel replacing the body (so no text can overlap)."""
    lines = wrap(text_s, L.cols - 2)[:max(1, L.body_lines - 2)]
    h = (len(lines) + 2) * L.lh
    if y is None:
        y = L.body_y + max(0, (L.body_h - h) // 2)
        c.rect(L.content_x, L.body_y, L.content_w, L.body_h, BG)
    c.rect(L.content_x, y, L.content_w, h, AMBER)
    c.rect(L.content_x + L.s * 2, y + L.s * 2, L.content_w - L.s * 4, h - L.s * 4, PANEL_HI)
    for i, ln in enumerate(lines):
        tx = L.content_x + (L.content_w - L.text_w(ln)) // 2
        c.text(tx, y + (i + 1) * L.lh + (L.lh - L.ch) // 2, ln, color, L.s)


def draw_buddy_dialog(c, L, text_s, color, sc, now):
    """Dialog with the bouncing console above its text (update offer). The text keeps its full panel; the
    console only gets the room left above it, or is left out when there is none."""
    lines = wrap(text_s, L.cols - 2)[:max(1, L.body_lines - 2)]
    th = (len(lines) + 2) * L.lh
    room = L.body_h - th - L.pad
    mode = sc.get("mode") or "happy"
    c.rect(L.content_x, L.body_y, L.content_w, L.body_h, BG)
    u = buddy.fit_unit(room, L.content_w, L.s, mode, False) if room > 0 else 0
    if not u:
        draw_dialog(c, L, text_s, color, L.body_y + max(0, (L.body_h - th) // 2))
        return False
    gh = min(room, buddy.needed_units(mode, False) * u)
    top = L.body_y + max(0, (L.body_h - th - gh - L.pad) // 2)
    buddy.draw(c, L.content_x + L.content_w // 2, top, gh, u, now - float(sc.get("t0") or 0.0), mode,
               w=L.content_w)
    draw_dialog(c, L, text_s, color, top + gh + L.pad)
    return True


SCARED_GH = buddy.H + 3          # band height of the scared Pixelthe, in units (no jump)


def scared_layout(L, text_s):
    """How the scared-Pixelthe warning fits: ("side", u, lines) a big Pixelthe left / text right (roomy screens,
    e.g. 640x480), ("stack", u, lines) Pixelthe above the text in one panel (small screens, e.g. 320x240), or
    ("text", 0, lines). The text always wraps whole; Pixelthe shrinks before anything is cut."""
    s = max(1, L.s)
    max_lines = max(1, L.body_lines - 2)
    side_lines = max(1, (L.body_h - 4 * L.s - 2 * L.pad) // L.lh)    # the side panel uses the whole body height
    inner_w = L.content_w - 4 * L.s
    if s >= 2:                                    # beside the text: 3-4 layout units per sprite pixel
        for u in range(4 * s, 3 * s - 1, -1):
            sw = (buddy.W + 6) * u
            sh = (buddy.H + 4) * u
            cols = (inner_w - sw - 3 * L.pad) // L.cw - 1
            if cols < 18 or sh > L.body_h - 2 * L.pad or sw > L.content_w * 2 // 5:
                continue
            lines = wrap(text_s, cols)
            if len(lines) <= side_lines:
                return "side", u, lines
    lines = wrap(text_s, L.cols - 2)
    for u in range(3 * s, 0, -1):                 # above the text, as big as the text leaves room for
        if stack_height(L, u, len(lines)) <= L.body_h and (buddy.W + 6) * u <= L.content_w:
            return "stack", u, lines
    return "text", 0, lines[:max_lines]


def stack_height(L, u, n):
    """Panel height of the stacked scared popup: frame, Pixelthe band, gap, n text lines, frame."""
    return 4 * L.s + 2 * L.pad + SCARED_GH * u + L.pad + n * L.lh


def draw_scared_dialog(c, L, text_s, color, sc, now):
    """Warning popup with a scared Pixelthe on the left and the text on the right (stacked or text only when
    the screen is too small). Returns the layout used."""
    mode, u, lines = scared_layout(L, text_s)
    t = now - float(sc.get("t0") or 0.0)
    c.rect(L.content_x, L.body_y, L.content_w, L.body_h, BG)
    if mode == "stack":                           # one panel: Pixelthe on top, the whole text below
        gh = SCARED_GH * u
        h = stack_height(L, u, len(lines))
        y = L.body_y + max(0, (L.body_h - h) // 2)
        c.rect(L.content_x, y, L.content_w, h, AMBER)
        c.rect(L.content_x + L.s * 2, y + L.s * 2, L.content_w - L.s * 4, h - L.s * 4, PANEL_HI)
        cx = L.content_x + L.content_w // 2
        buddy.draw(c, cx, y + 2 * L.s + L.pad, gh, u, t, "scared", w=L.content_w)
        ty = y + 2 * L.s + L.pad + gh + L.pad
        for i, ln in enumerate(lines):
            c.text(L.content_x + (L.content_w - L.text_w(ln)) // 2, ty + i * L.lh + (L.lh - L.ch) // 2, ln, color, L.s)
        return mode
    if mode == "text":
        draw_dialog(c, L, text_s, color, L.body_y + max(0, (L.body_h - (len(lines) + 2) * L.lh) // 2))
        return mode
    sw, gh = (buddy.W + 6) * u, (buddy.H + 3) * u
    h = min(L.body_h, max(len(lines) * L.lh + 4 * L.s + 2 * L.pad, (len(lines) + 2) * L.lh, gh + 2 * L.pad + 4 * L.s))
    y = L.body_y + max(0, (L.body_h - h) // 2)
    c.rect(L.content_x, y, L.content_w, h, AMBER)
    c.rect(L.content_x + L.s * 2, y + L.s * 2, L.content_w - L.s * 4, h - L.s * 4, PANEL_HI)
    x0 = L.content_x + 2 * L.s + L.pad
    buddy.draw(c, x0 + sw // 2, y + (h - gh) // 2, gh, u, t, "scared", w=sw)
    tx = x0 + sw + L.pad
    ty = y + (h - len(lines) * L.lh) // 2
    for i, ln in enumerate(lines):
        c.text(tx, ty + i * L.lh + (L.lh - L.ch) // 2, ln, color, L.s)
    return mode


def draw(app, c, L):
    if getattr(app, "splash_active", None) and app.splash_active():
        from . import splash
        splash.draw(c, L, app.now() - app.splash_t0)
        return
    art.background(c, 0, 0, L.w, L.h)
    draw_header(app, c, L)
    if app.exit_at is not None:
        draw_dialog(c, L, app.exit_text, OK)
        draw_footer(app, c, L, [])
    elif app.dialog:
        tone = getattr(app.dialog, "tone", None)
        sc = getattr(app.dialog, "art", None)
        if sc and sc.get("kind") == "buddy":
            draw_buddy_dialog(c, L, app.dialog.text, BAD if tone == "warn" else TEXT, sc, app.now())
        elif sc and sc.get("kind") == "scared":
            draw_scared_dialog(c, L, app.dialog.text, BAD if tone == "warn" else TEXT, sc, app.now())
        else:
            draw_dialog(c, L, app.dialog.text, BAD if tone == "warn" else TEXT)
        if getattr(app.dialog, "hints", None):
            draw_footer(app, c, L, app.dialog.hints)
        elif app.dialog.kind == "confirm" and app.dialog.yes_no:
            draw_footer(app, c, L, [("A", "hint.yes"), ("B", "hint.no")])
        elif app.dialog.kind == "confirm":
            draw_footer(app, c, L, [("A", "hint.confirm"), ("B", "hint.cancel")])
        else:
            draw_footer(app, c, L, [("A", "hint.ok")])
    else:
        draw_body(app, c, L)
        scr = app.screen
        hints = [("B", "hint.cancel")] if scr.busy else screen_hints(app, scr)
        draw_footer(app, c, L, hints)
