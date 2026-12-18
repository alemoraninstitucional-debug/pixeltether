#!/usr/bin/env python3
"""Mock-ups (NOT RetroArch screenshots) of what the PixelTether cores show inside a frontend:
core options and on-screen messages. Texts and values are the real ones from the cores' source
(libretro_core_options.h, replica_net.c, Gambatte libretro.cpp). Generic menu style, 640x480.
Usage: make_core_mockups.py [out_dir]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_art import pixel_text, svg, wifi, usbc_plug, screen  # noqa: E402

W, H = 640, 480
PX = 1.75          # 14 px per character
CH = 8 * PX
BGM = "#12111f"
BAR = "#2a2550"
SEL = "#3d3478"
TXT = "#e8e6f5"
DIM = "#8f8bb0"
VAL = "#7fe3d4"
NOTE = "#ffcf5a"


def frame(title, crumbs, body):
    b = '<rect width="%d" height="%d" fill="%s"/>' % (W, H, BGM)
    b += '<rect width="%d" height="34" fill="%s"/>' % (W, BAR)
    b += pixel_text(crumbs, 12, 3, PX, DIM)
    b += pixel_text(title, 12, 46, 2, TXT)
    b += '<rect y="%d" width="%d" height="22" fill="#000" opacity=".55"/>' % (H - 22, W)
    b += pixel_text("SIMULATION / SIMULACIÓN - not a RetroArch screenshot", W / 2, H - 20, 1.2, NOTE, center=True)
    return svg(W, H, b + body, title)


def options(rows, sel, y0=92):
    out = ""
    for i, (label, value) in enumerate(rows):
        y = y0 + i * 30
        if i == sel:
            out += '<rect x="6" y="%d" width="%d" height="28" rx="4" fill="%s"/>' % (y - 2, W - 12, SEL)
        out += pixel_text(label, 16, y, PX, TXT if i == sel else "#c9c6e0")
        if value:
            out += pixel_text(value, W - 16 - len(value) * CH, y, PX, VAL)
    return out


def help_text(lines, y):
    return "".join(pixel_text(t, 16, y + k * 18, 1.15, DIM) for k, t in enumerate(lines))


def gpsp_options():
    rows = [("BIOS", "Auto select"), ("Boot mode", "Boot to game"), ("Dynamic Recompiler", "enabled"),
            ("No Sprite Limit", "disabled"), ("RTC support", "auto"), ("RTC Time Source", "Deterministic"),
            ("Link Cable Mode", "Two local GBAs"), ("Cable Link Input Buffer", "2 - Balanced"),
            ("Rumble support", "auto"), ("Frameskip", "disabled")]
    body = options(rows, 6)
    body += help_text(["Two local GBAs: each console also emulates the other player's",
                       "GBA; only button presses travel over the network. Starts when",
                       "another console with the same mode is found (about 10 s)."], 398)
    return frame("Core Options - gpSP PixelTether", "Quick Menu > Core Options", body)


def gpsp_link_mode():
    rows = [("Disabled", ""), ("Automatic", ""), ("Two local GBAs", "(selected)"), ("GBA Wireless Adapter", "")]
    body = options(rows, 2, 100)
    body += help_text(["Disabled: a single GBA.", "Automatic: one GBA per console, the cable signal over the network.",
                       "Two local GBAs: replicated link, recompiler on all four GBAs."], 250)
    return frame("Link Cable Mode", "Quick Menu > Core Options > Link Cable Mode", body)


def gpsp_buffer():
    rows = [("0 - Experimental", ""), ("1 - Low Latency", ""), ("2 - Balanced", "(default)"),
            ("3 - Stable", ""), ("Automatic (Experimental)", "")]
    body = options(rows, 2, 100)
    body += help_text(["Frames of input delay for Two local GBAs. Fewer frames feel more",
                       "responsive but need a faster network. Both consoles use the larger",
                       "of their two values; Automatic measures the connection when the",
                       "link starts. Fixed for the whole session."], 270)
    return frame("Cable Link Input Buffer", "Quick Menu > Core Options > Cable Link Input Buffer", body)


def gambatte_options():
    rows = [("Internal Palette", "GB - DMG"), ("Color Correction", "GBC Only"), ("Interframe Blending", "disabled"),
            ("Audio Resampler", "Auto"), ("Show Game Link Settings", "enabled"), ("Game Link Mode", "Direct Link Auto"),
            ("Network Link Port", "56400")]
    body = options(rows, 5)
    help_text(["Game Link Mode: Not Connected / Network Server / Network Client /",
                       "Direct Link Auto. Direct Link Auto uses the connection made by",
                       "the PixelTether app: no IP address to type."], 330)
    return frame("Core Options - Gambatte PixelTether", "Quick Menu > Core Options", body)


def game_area():
    """Placeholder game screen (not a real game): a GBA-ratio panel with pixel hearts."""
    return '<rect x="80" y="60" width="480" height="320" rx="6" fill="url(#lcd)" opacity=".85"/>'


def toast(text, y, color):
    w = len(text) * 8 * 1.25 + 24
    return ('<rect x="16" y="%d" width="%g" height="26" rx="6" fill="#000" opacity=".78"/>' % (y, w)
            + pixel_text(text, 28, y + 3, 1.25, color))


def messages_es():
    b = '<rect width="%d" height="%d" fill="#000"/>' % (W, H) + game_area()
    seq = [("Buscando conexión...", DIM), ("Preparando Cable Link...", DIM), ("Cable Link conectado.", VAL),
           ("Protección Cable Link activada.", VAL), ("Cable Link desconectado. Funciones normales restauradas.", NOTE)]
    for k, (t, c) in enumerate(seq):
        b += toast(t, 120 + k * 40, c)
    b += pixel_text("Mensajes en pantalla, en orden (idioma de RetroArch: español)", W / 2, 16, 1.3, TXT, center=True)
    b += pixel_text("(the game image is a placeholder, not a real game)", W / 2, 400, 1.2, DIM, center=True)
    b += '<rect y="%d" width="%d" height="22" fill="#000" opacity=".55"/>' % (H - 22, W)
    b += pixel_text("SIMULATION / SIMULACIÓN - not a RetroArch screenshot", W / 2, H - 20, 1.2, NOTE, center=True)
    return svg(W, H, b, "On-screen messages")


def main(out):
    os.makedirs(out, exist_ok=True)
    for name, fn in (("gpsp_core_options", gpsp_options), ("gpsp_link_cable_mode", gpsp_link_mode),
                     ("gpsp_input_buffer", gpsp_buffer), ("gambatte_core_options", gambatte_options),
                     ("core_messages_es", messages_es)):
        with open(os.path.join(out, name + ".svg"), "w") as f:
            f.write(fn())
        print("wrote", name)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/root/gbl/v07/build/core-mockups")
