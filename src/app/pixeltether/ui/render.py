"""Canvases: SDLCanvas (window or offscreen surface) and RecordCanvas (tests)."""
import ctypes
import os
import sys

from . import font, sdl
from .pad import mapping_has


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


class FrameCanvas(Canvas):
    """Keeps what a frame draws and passes it on to `out` only when it is not what is on the screen already: a menu nobody
    touches is the same frame over and over, and drawing it is nearly all the app costs."""

    def __init__(self, out):
        self.out = out
        self.ops = []
        self.shown = None

    w = property(lambda self: self.out.w)
    h = property(lambda self: self.out.h)

    def clear(self, color):
        self.ops.append(("clear", color))

    def rect(self, x, y, w, h, color):
        self.ops.append(("rect", x, y, w, h, color))

    def text(self, x, y, s, color, scale=1):
        self.ops.append(("text", x, y, s, color, scale))

    def present(self, force=False):
        """Ends the frame. True when it changed what was there. force: on the screen again even so."""
        ops, self.ops = self.ops, []
        changed = ops != self.shown
        if changed or force:
            out = self.out
            for op in ops:
                getattr(out, op[0])(*op[1:])
            out.present()
            self.shown = ops
        return changed


class SDLCanvas(Canvas):
    def __init__(self, offscreen=None, windowed=None, title="PixelTether"):
        """offscreen=(w, h): software surface, no window. windowed=(w, h): normal window.
        Neither: fullscreen at the display's current mode (device)."""
        self.lib = sdl.bind()
        self.window = None
        self.surface = None
        self.joysticks = []
        self.sdl_version = None
        self.mapping_source = None      # where the gamecontrollerdb came from (for the log)
        self.devices = {}       # SDL instance id -> {"guid", "name", "controller", "type"} (ui/pad.py)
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
        self.sdl_version = self._version()
        self._make_atlas()
        self._rect = sdl.Rect()
        self._src = sdl.Rect(0, 0, font.CELL_W, font.CELL_H)
        self._dst = sdl.Rect()
        self.refresh_size()

    # -- setup ------------------------------------------------------------------------
    def _version(self):
        try:
            v = (ctypes.c_uint8 * 3)()
            self.lib.SDL_GetVersion(v)
            return "%d.%d.%d" % tuple(v)
        except (AttributeError, ctypes.ArgumentError):
            return None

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
        # SDL itself reads SDL_GAMECONTROLLERCONFIG_FILE and SDL_GAMECONTROLLERCONFIG when the
        # GameController subsystem starts (the PortMaster launcher exports both). Only when neither
        # is set do we add the first mapping database we can find (muOS / PortMaster locations).
        # (a file that is missing or empty, like PortMaster's /tmp/gamecontrollerdb.txt when no line
        # matched this device, counts as not set)
        f = os.environ.get("SDL_GAMECONTROLLERCONFIG_FILE")
        try:
            f_ok = bool(f) and os.path.getsize(f) > 0
        except OSError:
            f_ok = False
        explicit = f_ok or os.environ.get("SDL_GAMECONTROLLERCONFIG")
        if f_ok:
            self.mapping_source = "env SDL_GAMECONTROLLERCONFIG_FILE=%s" % f
        elif os.environ.get("SDL_GAMECONTROLLERCONFIG"):
            self.mapping_source = "env SDL_GAMECONTROLLERCONFIG"
        elif f:
            self.mapping_source = "SDL_GAMECONTROLLERCONFIG_FILE=%s is missing/empty" % f
        lib.SDL_InitSubSystem(sdl.INIT_JOYSTICK | sdl.INIT_GAMECONTROLLER)
        if not explicit:
            from .pad_db import find_db
            db = find_db()
            if db:
                rw = lib.SDL_RWFromFile(db.encode(), b"rb")
                if rw:
                    n = lib.SDL_GameControllerAddMappingsFromRW(rw, 1)
                    self.mapping_source = "file %s (%s mappings added)" % (db, n)
        if not self.mapping_source or self.mapping_source.startswith("SDL_GAMECONTROLLERCONFIG_FILE="):
            self.mapping_source = (self.mapping_source + "; " if self.mapping_source else "") +                 "none found: SDL built-in mappings only"
        for i in range(max(0, lib.SDL_NumJoysticks())):
            is_ctrl = bool(lib.SDL_IsGameController(i))
            h = lib.SDL_GameControllerOpen(i) if is_ctrl else lib.SDL_JoystickOpen(i)
            if h:
                self.joysticks.append(h)
                self._register(i, is_ctrl)

    def _register(self, i, is_ctrl):
        """Remember instance id, GUID, name and type of device index i (for Pad)."""
        lib = self.lib
        try:
            which = lib.SDL_JoystickGetDeviceInstanceID(i)
            buf = ctypes.create_string_buffer(64)
            lib.SDL_JoystickGetGUIDString(lib.SDL_JoystickGetDeviceGUID(i), buf, 64)
            name = lib.SDL_JoystickNameForIndex(i)
            typ = lib.SDL_GameControllerTypeForIndex(i) if is_ctrl else 0
            mapping = None
            if is_ctrl:
                p = lib.SDL_GameControllerMappingForDeviceIndex(i)
                if p:
                    mapping = ctypes.string_at(p).decode("utf-8", "replace")
                    lib.SDL_free(p)
        except (AttributeError, ctypes.ArgumentError):
            return
        if which >= 0:
            self.devices[which] = {"guid": buf.value.decode("ascii", "replace"),
                                   "name": (name or b"").decode("utf-8", "replace"),
                                   "controller": is_ctrl, "type": typ,
                                   "mapping_source": (self.mapping_source or "sdl") if is_ctrl
                                   else "none (raw joystick)",
                                   "dpad": mapping_has(mapping, ("dpup", "dpdown", "dpleft", "dpright")),
                                   "stick": mapping_has(mapping, ("leftx", "lefty"))}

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
