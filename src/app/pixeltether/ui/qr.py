"""QR code encoding and rendering onto a Canvas (uses vendored Project Nayuki qrcodegen)."""
from .layout import wrap

QUIET = 4                   # ISO 18004 quiet zone in modules on each side
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
TEXT = (240, 238, 250)
BAD = (255, 110, 130)


def encode(url):
    """Encode `url` with ECC LOW. Returns QrCode or None on any failure (never raises)."""
    if not isinstance(url, str) or not url:
        return None
    try:
        from .vendor.qrcodegen import QrCode
        return QrCode.encode_text(url, QrCode.Ecc.LOW)
    except Exception:
        return None


def qr_layout(L, top, qr_size, caption):
    """Choose the largest integer module scale that fits the screen (320x240 to 1280x720+).
    Compares stacked (QR centered above caption) and side-by-side (QR left, caption right),
    picking whichever yields the larger integer module size (stacked on ties). Returns dict or None."""
    if not qr_size or qr_size <= 0:
        return None
    total = qr_size + 2 * QUIET
    by = L.body_y + top * L.lh + L.pad
    bw = L.content_w - 2 * L.pad
    bh = L.body_h - top * L.lh - 2 * L.pad
    if bw <= 0 or bh <= 0:
        return None

    # Candidate 1: stacked (QR centered above caption)
    stack_lines = wrap(caption, L.cols)
    stack_cap_h = len(stack_lines) * L.lh
    gap = L.pad
    stack_avail_h = bh - stack_cap_h - gap
    s_stack = min(bw, stack_avail_h) // total if stack_avail_h > 0 else 0

    # Candidate 2: side-by-side (QR left, wrapped caption right)
    s_side = 0
    side_lines = []
    max_s = min(bw, bh) // total
    for s in range(max_s, 0, -1):
        qpx = total * s
        rem_w = bw - qpx - 2 * L.pad
        cols = rem_w // L.cw
        if cols < 12:
            continue
        lines = wrap(caption, cols)
        if len(lines) * L.lh <= bh:
            s_side = s
            side_lines = lines
            break

    if s_stack >= 1 and s_stack >= s_side:
        qpx = total * s_stack
        group_h = qpx + gap + stack_cap_h
        qx = L.content_x + (L.content_w - qpx) // 2
        qy = by + max(0, (bh - group_h) // 2)
        return {
            "mode": "stack",
            "scale": s_stack,
            "total": total,
            "qpx": qpx,
            "qx": qx,
            "qy": qy,
            "cx": None,
            "cy": qy + qpx + gap,
            "lines": stack_lines,
        }
    if s_side >= 1:
        qpx = total * s_side
        cap_h = len(side_lines) * L.lh
        cap_w = max((L.text_w(ln) for ln in side_lines), default=0)
        group_w = qpx + 2 * L.pad + cap_w
        qx = L.content_x + max(L.pad, (L.content_w - group_w) // 2)
        qy = by + max(0, (bh - qpx) // 2)
        cx = qx + qpx + 2 * L.pad
        cy = by + max(0, (bh - cap_h) // 2)
        return {
            "mode": "side",
            "scale": s_side,
            "total": total,
            "qpx": qpx,
            "qx": qx,
            "qy": qy,
            "cx": cx,
            "cy": cy,
            "lines": side_lines,
        }
    return None


def _draw_error(c, L, top, msg):
    by = L.body_y + top * L.lh + L.pad
    bh = L.body_h - top * L.lh - 2 * L.pad
    lines = wrap(msg, L.cols)[:max(1, bh // L.lh)]
    cy = by + max(0, (bh - len(lines) * L.lh) // 2)
    for i, ln in enumerate(lines):
        tx = L.content_x + (L.content_w - L.text_w(ln)) // 2
        c.text(tx, cy + i * L.lh + (L.lh - L.ch) // 2, ln, BAD, L.s)


def draw(app, c, L, scr, top):
    """Draw `scr.qr` (black modules on a 4-module white quiet zone) and its caption, or an error."""
    qr = getattr(scr, "qr", None)
    if qr is None:
        _draw_error(c, L, top, app.tr("usbdiag.qr_error"))
        return
    caption = app.tr(getattr(scr, "caption_key", "usbdiag.qr_caption"))
    plan = qr_layout(L, top, qr.get_size(), caption)
    if plan is None:
        _draw_error(c, L, top, app.tr("usbdiag.qr_error"))
        return
    s = plan["scale"]
    qx, qy, qpx = plan["qx"], plan["qy"], plan["qpx"]
    c.rect(qx, qy, qpx, qpx, WHITE)
    size = qr.get_size()
    ox = qx + QUIET * s
    oy = qy + QUIET * s
    for my in range(size):
        mx = 0
        while mx < size:
            if qr.get_module(mx, my):
                start = mx
                while mx < size and qr.get_module(mx, my):
                    mx += 1
                c.rect(ox + start * s, oy + my * s, (mx - start) * s, s, BLACK)
            else:
                mx += 1
    cy = plan["cy"]
    for i, ln in enumerate(plan["lines"]):
        tx = (L.content_x + (L.content_w - L.text_w(ln)) // 2) if plan["cx"] is None else plan["cx"]
        c.text(tx, cy + i * L.lh + (L.lh - L.ch) // 2, ln, TEXT, L.s)
