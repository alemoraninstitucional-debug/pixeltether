"""Canvases: SDLCanvas (window or offscreen surface) and RecordCanvas (tests)."""
import ctypes
import os
import sys

from . import font, sdl


class Canvas(object):
    """Drawing interface used by the views."""
    w = 0
    h = 0

    def rect(self, x, y, w, h, color):
        raise NotImplementedError

    def text(self, x, y, s, color, scale=1):
        raise NotImplementedError


class RecordCanvas(Canvas):
    """Records draw calls; used by layout/overflow tests."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.ops = []

    def rect(self, x, y, w, h, color):
        self.ops.append(("rect", x, y, w, h, color))

    def text(self, x, y, s, color, scale=1):
        self.ops.append(("text", x, y, s, color, scale))

    def texts(self):
        return [o for o in self.ops if o[0] == "text"]

    def text_boxes(self):
        """(x0, y0, x1, y1, string) for every text op."""
        return [(o[1], o[2], o[1] + font.text_width(o[3], o[5]), o[2] + font.CELL_H * o[5], o[3])
                for o in self.texts()]


class SDLCanvas(Canvas):
    def __init__(self, offscreen=None, windowed=None, title="PixelTether"):
        """offscreen=(w, h): software surface, no window. windowed=(w, h): normal window.
        Neither: fullscreen at the display's current mode (device)."""
        self.lib = sdl.bind()
        self.window = None
        self.surface = None
        self.joysticks = []
        lib = self.lib
        lib.SDL_SetHint(b"SDL_RENDER_SCALE_QUALITY", b"0")
        if lib.SDL_Init(sdl.INIT_VIDEO) != 0:
            raise sdl.SDLError("SDL_Init(video) failed: " + sdl.err(lib))
        if offscreen:
            w, h = offscreen
            self.surface = lib.SDL_CreateRGBSurfaceWithFormat(0, w, h, 32, sdl.PIXELFORMAT_ARGB8888)
            if not self.surface:
                raise sdl.SDLError("surface: " + sdl.err(lib))
            self.renderer = lib.SDL_CreateSoftwareRenderer(self.surface)
        else:
            if windowed:
                w, h = windowed
                flags = sdl.WINDOW_SHOWN
            else:
                dm = sdl.DisplayMode()
                if lib.SDL_GetCurrentDisplayMode(0, ctypes.byref(dm)) != 0:
                    raise sdl.SDLError("display mode: " + sdl.err(lib))
                w, h = dm.w, dm.h
                flags = sdl.WINDOW_FULLSCREEN_DESKTOP | sdl.WINDOW_SHOWN
            self.window = lib.SDL_CreateWindow(title.encode(), sdl.WINDOWPOS_UNDEFINED,
                                               sdl.WINDOWPOS_UNDEFINED, w, h, flags)
            if not self.window:
                raise sdl.SDLError("window: " + sdl.err(lib))
            self.renderer = lib.SDL_CreateRenderer(self.window, -1, sdl.RENDERER_ACCELERATED)
            if not self.renderer:
                self.renderer = lib.SDL_CreateRenderer(self.window, -1, sdl.RENDERER_SOFTWARE)
            lib.SDL_ShowCursor(0)
        if not self.renderer:
            raise sdl.SDLError("renderer: " + sdl.err(lib))
        self._make_atlas()
        self._rect = sdl.Rect()
        self._src = sdl.Rect(0, 0, font.CELL_W, font.CELL_H)
        self._dst = sdl.Rect()
        self.refresh_size()

    # -- setup ------------------------------------------------------------------------
    def _make_atlas(self):
        lib = self.lib
        aw, ah, pix = font.atlas()
        self.atlas_tex = lib.SDL_CreateTexture(self.renderer, sdl.PIXELFORMAT_ARGB8888,
                                               sdl.TEXTUREACCESS_STATIC, aw, ah)
        if not self.atlas_tex:
            raise sdl.SDLError("atlas: " + sdl.err(lib))
        lib.SDL_UpdateTexture(self.atlas_tex, None, pix, aw * 4)
        lib.SDL_SetTextureBlendMode(self.atlas_tex, sdl.BLENDMODE_BLEND)

    def open_controllers(self):
        """Open every joystick: as a GameController when SDL has a mapping, else raw joystick."""
        lib = self.lib
        lib.SDL_InitSubSystem(sdl.INIT_JOYSTICK | sdl.INIT_GAMECONTROLLER)
        db = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gamecontrollerdb.txt")
        if os.path.exists(db):
            rw = lib.SDL_RWFromFile(db.encode(), b"rb")
            if rw:
                lib.SDL_GameControllerAddMappingsFromRW(rw, 1)
        for i in range(max(0, lib.SDL_NumJoysticks())):
            h = lib.SDL_GameControllerOpen(i) if lib.SDL_IsGameController(i) else lib.SDL_JoystickOpen(i)
            if h:
                self.joysticks.append(h)

    def refresh_size(self):
        w, h = ctypes.c_int(), ctypes.c_int()
        self.lib.SDL_GetRendererOutputSize(self.renderer, ctypes.byref(w), ctypes.byref(h))
        self.w, self.h = w.value, h.value
        return self.w, self.h

    # -- drawing ----------------------------------------------------------------------
    def rect(self, x, y, w, h, color):
        if w <= 0 or h <= 0:
            return
        r = self._rect
        r.x, r.y, r.w, r.h = int(x), int(y), int(w), int(h)
        self.lib.SDL_SetRenderDrawColor(self.renderer, color[0], color[1], color[2], 255)
        self.lib.SDL_RenderFillRect(self.renderer, ctypes.byref(r))

    def text(self, x, y, s, color, scale=1):
        lib = self.lib
        lib.SDL_SetTextureColorMod(self.atlas_tex, color[0], color[1], color[2])
        src, dst = self._src, self._dst
        dst.w, dst.h = font.CELL_W * scale, font.CELL_H * scale
        dst.y = int(y)
        for i, ch in enumerate(s):
            if ch == " ":
                continue
            idx = font.glyph_index(ch)
            src.x = (idx % font.ATLAS_COLS) * font.CELL_W
            src.y = (idx // font.ATLAS_COLS) * font.CELL_H
            dst.x = int(x) + i * dst.w
            lib.SDL_RenderCopy(self.renderer, self.atlas_tex, ctypes.byref(src), ctypes.byref(dst))

    def clear(self, color):
        self.lib.SDL_SetRenderDrawColor(self.renderer, color[0], color[1], color[2], 255)
        self.lib.SDL_RenderClear(self.renderer)

    def present(self):
        self.lib.SDL_RenderPresent(self.renderer)

    def read_pixels(self):
        """Return (w, h, bytes) in BGRA byte order (ARGB8888 little-endian)."""
        w, h = self.refresh_size()
        buf = ctypes.create_string_buffer(w * h * 4)
        if self.lib.SDL_RenderReadPixels(self.renderer, None, sdl.PIXELFORMAT_ARGB8888, buf, w * 4) != 0:
            raise sdl.SDLError("read pixels: " + sdl.err(self.lib))
        return w, h, buf.raw

    # -- events / timing --------------------------------------------------------------
    def poll_events(self):
        buf = ctypes.create_string_buffer(64)
        out = []
        while self.lib.SDL_PollEvent(buf):
            out.append(buf.raw)
        return out

    def delay(self, ms):
        self.lib.SDL_Delay(int(ms))

    def close(self):
        lib = self.lib
        try:
            lib.SDL_DestroyTexture(self.atlas_tex)
            lib.SDL_DestroyRenderer(self.renderer)
            if self.window:
                lib.SDL_DestroyWindow(self.window)
            if self.surface:
                lib.SDL_FreeSurface(self.surface)
            lib.SDL_Quit()
        except Exception as e:  # pragma: no cover
            sys.stderr.write("pixeltether: SDL shutdown: %s\n" % e)
