"""Drawing of the app state onto a Canvas. Everything is word-wrapped to the layout columns."""
from .layout import wrap

BG = (12, 18, 28)
HEADER = (20, 30, 46)
PANEL = (24, 36, 54)
PANEL_HI = (30, 46, 68)
SELECT = (36, 84, 112)
LINE = (70, 200, 170)
ACCENT = (94, 234, 190)
AMBER = (255, 184, 76)
TEXT = (228, 234, 242)
MUTED = (132, 148, 170)
OK = (96, 224, 128)
BAD = (255, 104, 104)
TONES = {None: TEXT, "ok": OK, "warn": AMBER, "bad": BAD, "muted": MUTED}
STATE_COLORS = {"idle": MUTED, "searching": AMBER, "connecting": AMBER, "pairing": AMBER,
                "waiting_usb": AMBER, "connected": OK, "error": BAD}


def hint_text(app, hints, cols):
    """'A Select  B Back  D-pad Move', dropping the least important hints until it fits."""
    parts = ["%s %s" % (b, app.tr(k)) for b, k in hints]
    while parts:
        s = "  ".join(parts)
        if len(s) <= cols:
            return s
        parts.pop()
    return ""


def draw_logo(c, x, y, s, phase_on=True):
    """Original mark: two handheld silhouettes joined by a tether (16s x 16s cell)."""
    c.rect(x, y + 3 * s, 4 * s, 9 * s, ACCENT)
    c.rect(x + 10 * s, y + 3 * s, 4 * s, 9 * s, AMBER)
    c.rect(x + s, y + 4 * s, 2 * s, 3 * s, BG)
    c.rect(x + 11 * s, y + 4 * s, 2 * s, 3 * s, BG)
    c.rect(x + 4 * s, y + 7 * s, 6 * s, 2 * s, TEXT)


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
    s = hint_text(app, hints, cols)
    if s:
        c.text(L.margin, L.footer_y + (L.footer_h - L.ch) // 2 + L.s // 2, s, MUTED, L.s)


def build_lines(L, rows, sel_id):
    """Rows -> visual lines. Returns (lines, first_line_of_selected, last_line_of_selected)."""
    lines, first, last = [], None, None
    for r in rows:
        if r.kind == "kv":
            full = "%s: %s" % (r.label, r.text)
            wrapped = L.wrap(full)
            split = len(r.label) + 1
        else:
            wrapped = L.wrap(r.text)
            split = 0
        is_sel = r.kind == "item" and r.id == sel_id
        for k, w in enumerate(wrapped):
            if is_sel:
                first = len(lines) if first is None else first
                last = len(lines)
            lines.append({"text": w, "row": r, "sel": is_sel, "split": split if k == 0 else 0})
    return lines, first, last


def draw_body(app, c, L):
    scr = app.screen
    t = app.tr
    c.rect(L.content_x, L.body_y, L.content_w, L.body_h, PANEL)
    title = scr.title(app) if scr.show_title else None
    top = 0
    if title:
        c.rect(L.content_x, L.body_y, L.content_w, L.lh, PANEL_HI)
        c.text(L.text_x, L.line_y(0), title, ACCENT, L.s)
        top = 1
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
    sel_ids = [r.id for r in rows if r.selectable]
    if scr.sel_id not in sel_ids:
        scr.sel_id = sel_ids[0] if sel_ids else None
    lines, first, last = build_lines(L, rows, scr.sel_id)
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
            c.rect(L.content_x + L.s, L.body_y + y_slot * L.lh, L.s * 2, L.lh, ACCENT)
        ty = L.line_y(y_slot)
        s = ln["text"]
        if r.kind == "head":
            c.text(L.text_x, ty, s, AMBER, L.s)
        elif r.kind == "kv" and ln["split"] and len(s) >= ln["split"]:
            c.text(L.text_x, ty, s[:ln["split"]], MUTED, L.s)
            c.text(L.text_x + L.cw * ln["split"], ty, s[ln["split"]:], TEXT, L.s)
        elif r.kind == "item":
            color = TEXT if r.enabled else MUTED
            c.text(L.text_x, ty, s, color, L.s)
        else:
            c.text(L.text_x, ty, s, TONES.get(r.tone, TEXT), L.s)
    if len(lines) > avail:      # scrollbar in the right padding
        track_y, track_h = L.body_y + top * L.lh, avail * L.lh
        w = L.pad
        x = L.content_x + L.content_w - w
        c.rect(x, track_y, w, track_h, BG)
        th = max(L.s * 2, track_h * avail // len(lines))
        ty = track_y + (track_h - th) * scr.scroll // max(1, maxscroll)
        c.rect(x, ty, w, th, ACCENT)


def draw_dialog(c, L, text_s, color=TEXT):
    """Centered panel replacing the body (so no text can overlap)."""
    lines = wrap(text_s, L.cols - 2)[:max(1, L.body_lines - 2)]
    h = (len(lines) + 2) * L.lh
    y = L.body_y + max(0, (L.body_h - h) // 2)
    c.rect(L.content_x, L.body_y, L.content_w, L.body_h, BG)
    c.rect(L.content_x, y, L.content_w, h, AMBER)
    c.rect(L.content_x + L.s * 2, y + L.s * 2, L.content_w - L.s * 4, h - L.s * 4, PANEL_HI)
    for i, ln in enumerate(lines):
        tx = L.content_x + (L.content_w - L.text_w(ln)) // 2
        c.text(tx, y + (i + 1) * L.lh + (L.lh - L.ch) // 2, ln, color, L.s)


def draw(app, c, L):
    c.rect(0, 0, L.w, L.h, BG)
    draw_header(app, c, L)
    if app.exit_at is not None:
        draw_dialog(c, L, app.exit_text, OK)
        draw_footer(app, c, L, [])
    elif app.dialog:
        draw_dialog(c, L, app.dialog.text)
        if app.dialog.kind == "confirm" and app.dialog.yes_no:
            draw_footer(app, c, L, [("A", "hint.yes"), ("B", "hint.no")])
        elif app.dialog.kind == "confirm":
            draw_footer(app, c, L, [("A", "hint.confirm"), ("B", "hint.cancel")])
        else:
            draw_footer(app, c, L, [("A", "hint.ok")])
    else:
        draw_body(app, c, L)
        scr = app.screen
        hints = [("B", "hint.cancel")] if scr.busy else scr.hints(app)
        draw_footer(app, c, L, hints)
