#!/usr/bin/env python3
"""Animated GIFs of the app for the README, drawn by the real UI code (ui/view.py) with a fake
backend and a simulated connection (no real console, no real network). Pure stdlib GIF encoder.
Usage: render_gifs.py [out_dir] [WxH]      default: docs/screenshots 640x480
"""
import os
import struct
import sys
import tempfile

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)
import render_previews as rp  # noqa: E402  (sets sys.path / SDL env)

FPS = 10
PEERS = [{"addr": "aa:bb:cc:00:11:%02x" % i, "name": n}
         for i, n in enumerate(["R36S", "Miyoo-Flip", "RG35XXH", "RG34XX", "Console-Blue"])]


# ------------------------------------------------------------------ GIF encoder
def _lzw(data, min_size):
    clear, eoi = 1 << min_size, (1 << min_size) + 1
    out, acc, nacc = bytearray(), 0, 0
    size, table, nxt = min_size + 1, None, 0

    def reset():
        return {bytes((i,)): i for i in range(clear)}, eoi + 1, min_size + 1

    def emit(code):
        nonlocal acc, nacc
        acc |= code << nacc
        nacc += size
        while nacc >= 8:
            out.append(acc & 255)
            acc >>= 8
            nacc -= 8
    table, nxt, size = reset()
    emit(clear)
    w = b""
    for b in data:
        wc = w + bytes((b,))
        if wc in table:
            w = wc
            continue
        emit(table[w])
        if nxt < 4000:
            table[wc] = nxt
            nxt += 1
            if nxt > (1 << size) and size < 12:
                size += 1
        else:
            emit(clear)
            table, nxt, size = reset()
        w = bytes((b,))
    if w:
        emit(table[w])
    emit(eoi)
    if nacc:
        out.append(acc & 255)
    return bytes(out)


def _sub_blocks(b):
    return b"".join(bytes((len(b[i:i + 255]),)) + b[i:i + 255] for i in range(0, len(b), 255)) + b"\x00"


def write_gif(path, w, h, frames):
    """frames: list of (bgra bytes, delay_cs). Global palette; only the changed box is stored."""
    pix = []
    count = {}
    for data, _ in frames:
        mv = memoryview(data).cast("I")
        px = [v & 0xFFFFFF for v in mv]
        pix.append(px)
        for v in set(px):
            count[v] = count.get(v, 0) + 1
    colors = sorted(count, key=lambda v: -count[v])
    pal = colors[:256]
    index = {v: i for i, v in enumerate(pal)}
    if len(colors) > 256:                    # nearest palette colour for the rare ones
        def near(v):
            r, g, b = v >> 16 & 255, v >> 8 & 255, v & 255
            return min(range(len(pal)), key=lambda i: ((pal[i] >> 16 & 255) - r) ** 2
                       + ((pal[i] >> 8 & 255) - g) ** 2 + ((pal[i] & 255) - b) ** 2)
        for v in colors[256:]:
            index[v] = near(v)
    bits = max(1, (len(pal) - 1).bit_length())
    palbytes = bytearray()
    for v in pal + [0] * ((1 << bits) - len(pal)):
        palbytes += bytes((v >> 16 & 255, v >> 8 & 255, v & 255))   # BGRA int -> R,G,B
    out = bytearray(b"GIF89a" + struct.pack("<HHBBB", w, h, 0x80 | (bits - 1), 0, 0) + palbytes)
    out += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"         # loop forever
    prev = None
    # merge identical consecutive frames into longer delays
    merged = []
    for px, (_, delay) in zip(pix, frames):
        if merged and merged[-1][0] == px:
            merged[-1][1] += delay
        else:
            merged.append([px, delay])
    for px, delay in merged:
        if prev is None:
            x0, y0, x1, y1 = 0, 0, w - 1, h - 1
        else:
            rows = [y for y in range(h) if px[y * w:(y + 1) * w] != prev[y * w:(y + 1) * w]]
            if not rows:
                x0 = y0 = x1 = y1 = 0
            else:
                y0, y1 = rows[0], rows[-1]
                x0, x1 = w, 0
                for y in rows:
                    a, b = px[y * w:(y + 1) * w], prev[y * w:(y + 1) * w]
                    l = next(i for i in range(w) if a[i] != b[i])
                    r = next(i for i in range(w - 1, -1, -1) if a[i] != b[i])
                    x0, x1 = min(x0, l), max(x1, r)
        prev = px
        sw, sh = x1 - x0 + 1, y1 - y0 + 1
        data = bytes(index[px[y * w + x]] for y in range(y0, y1 + 1) for x in range(x0, x1 + 1))
        out += b"\x21\xf9\x04" + struct.pack("<BHBB", 0x04, delay, 0, 0)   # disposal: keep
        out += b"\x2c" + struct.pack("<HHHHB", x0, y0, sw, sh, 0)
        mcs = max(2, bits)
        out += bytes((mcs,)) + _sub_blocks(_lzw(data, mcs))
    out += b"\x3b"
    with open(path, "wb") as f:
        f.write(out)
    return len(out), len(merged), len(pal), len(colors)


# ------------------------------------------------------------------ scripted animations
class Film(object):
    def __init__(self, lang, tmp, canvas, status=None):
        from ui.app import App
        from ui.backend import Backend, Worker
        from ui.i18n import I18n
        from ui.settings import Settings
        import json
        self.t = 100.0
        self.spath = os.path.join(tmp, "status.json")
        with open(self.spath, "w") as f:
            json.dump(status or {"state": "idle"}, f)
        scn = os.path.join(tmp, "scenario.json")
        with open(scn, "w") as f:
            json.dump({}, f)
        os.environ["PT_FAKE_SCENARIO"] = scn
        self.worker = Worker(Backend([sys.executable, rp.FAKE]))
        self.app = App(I18n(lang=lang), Settings(os.path.join(tmp, "conf", "settings.json")), self.worker,
                       status_path=self.spath, clock=lambda: self.t, wall=lambda: rp.WALL)
        self.canvas = canvas
        self.frames = []

    def settle(self):
        self.worker.wait_idle()

    def status(self, st):
        self.app.status = dict(st)

    def shoot(self, seconds):
        from ui import view
        from ui.runner import layout_for
        for _ in range(max(1, int(round(seconds * FPS)))):
            layout = layout_for(self.app.i18n, *self.canvas.refresh_size())
            view.draw(self.app, self.canvas, layout)
            cw, ch, px = self.canvas.read_pixels()
            self.frames.append((bytes(px), 100 // FPS))
            self.t += 1.0 / FPS
        return cw, ch

    def close(self):
        self.worker.stop()


def film_menu(f):
    """Grid main menu: the D-pad walks the tiles (the selected one bobs), a submenu opens, then a
    connection appears as a badge."""
    from ui import input as inp
    f.shoot(1.2)
    for action in (inp.RIGHT, inp.RIGHT, inp.DOWN, inp.LEFT, inp.LEFT):
        f.app.handle(action)
        f.shoot(0.8)
    f.app.handle(inp.ACCEPT)                            # Cores submenu
    f.shoot(1.2)
    f.app.handle(inp.BACK)
    f.app.screen.sel_id = "cable"
    f.status(dict(rp.CONNECTED, device_name="blue123"))
    f.shoot(1.2)
    return f.shoot(1.0)


def film_usb(f):
    """Cable: one option, "USB cable"; the OTG to OTG warning (A continues); "Waiting for the other
    console..." with the port rule; the detected role as plain information ("Giving power"); "cable
    connected, negotiating..."; then linked."""
    from ui import screens as S
    f.app.screen.sel_id = "cable"
    f.shoot(1.0)
    f.app.push(S.TransportScreen("usb"))
    f.settle()
    sc = f.app.screen
    sc.sel_id = "cable-usb"
    f.shoot(1.8)                                        # one option: USB cable, the port rule below
    f.app.ask(f.app.tr("tr.usb_otg_warning_dialog"), lambda: None, tone="warn",
              hints=[("A", "hint.continue"), ("B", "hint.back")])
    f.shoot(2.2)                                        # WARNING: never OTG to OTG (A continues)
    f.app.dialog = None
    sc.usb_role = "otg"
    sc.mode, sc.action_key = "progress", "tr.starting"
    f.status(dict(rp.WAITING_USB, usb_attach="none"))
    sc.sel_id = "cancel"
    f.shoot(1.8)                                        # waiting for the other console
    f.status(dict(rp.WAITING_USB, usb_detected="host", usb_attach="none"))
    f.shoot(1.8)                                        # detected: giving power
    f.status(dict(rp.WAITING_USB, usb_detected="host", usb_attach="configured"))
    f.shoot(1.6)                                        # cable connected, negotiating...
    f.status(dict(rp.CONNECTED, transport="usb", iface="usb0", peer_name="RG35XXH"))
    sc.sel_id = "open-status"
    return f.shoot(3.0)                                 # linked


def film_wifi(f):
    """Wi-Fi rooms (v0.8.2), seen from the console that searches: the role choice (Create room / Search rooms),
    the rooms appear one by one as floating Pixelthes, A joins one (the room host is asked "Accept?"), linked."""
    from ui import screens as S
    f.shoot(0.8)
    f.app.push(S.TransportScreen("wifi-direct"))
    f.settle()
    sc = f.app.screen
    sc.sel_id = "room-create"
    f.shoot(1.2)                                        # the role choice
    sc.sel_id = "room-search"
    f.shoot(1.0)
    sc.mode, sc.sel_id, sc.next_scan = "search", None, 1e12    # scripted: no real scans
    f.shoot(1.6)                                        # searching rooms (Pixelthe looks around)
    now = f.app.now()
    for i, p in enumerate(PEERS[:3]):
        sc.found["%04x" % (0xa1 + i)] = {"name": p["name"], "addr": "ap:x%d" % i, "seen": now, "mac_tail": None}
        sc.sel_id = "room:" + sc.rooms()[0][0]
        f.shoot(0.7)
    sc.sel_id = "room:00a2"
    f.shoot(1.4)                                        # Join Miyoo-Flip selected
    sc.joining, sc.join_until, sc.sel_id = "00a2", f.app.now() + 60, "cancel-call"
    f.shoot(2.0)                                        # calling Miyoo-Flip... (it answers "Accept?")
    sc.joining, sc.mode = None, "progress"
    sc.action_key, sc.sel_id = "tr.connecting", "cancel"
    f.status(dict(rp.CONNECTING, transport="wifi-direct", peer_name="Miyoo-Flip"))
    f.shoot(1.2)
    f.status(dict(rp.CONNECTED, peer_name="Miyoo-Flip"))
    sc.sel_id = "open-status"
    return f.shoot(3.0)


FILMS = [("menu", film_menu, None), ("usb", film_usb, None), ("wifi", film_wifi, None)]


def main(argv):
    from ui.render import SDLCanvas
    out = argv[0] if argv else os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(TOOLS)))), "docs", "screenshots")
    w, h = (int(v) for v in (argv[1] if len(argv) > 1 else "640x480").split("x"))
    os.makedirs(out, exist_ok=True)
    canvas = SDLCanvas(offscreen=(w, h))
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for lang in rp.LANGS:
                for name, fn, status in FILMS:
                    f = Film(lang, tmp, canvas, status)
                    try:
                        cw, ch = fn(f)
                    finally:
                        f.close()
                    path = os.path.join(out, "%s_%s.gif" % (lang, name))
                    size, n, pal, ncol = write_gif(path, cw, ch, f.frames)
                    print("%s %d KiB, %d frames, %d colours (%d seen)" % (path, size // 1024, n, pal, ncol))
    finally:
        canvas.close()


if __name__ == "__main__":
    main(sys.argv[1:])
