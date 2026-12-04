"""Minimal SDL2 binding through ctypes (libSDL2-2.0.so.0)."""
import ctypes
import ctypes.util

INIT_VIDEO = 0x20
INIT_JOYSTICK = 0x200
INIT_GAMECONTROLLER = 0x2000

WINDOW_FULLSCREEN_DESKTOP = 0x1001
WINDOW_SHOWN = 0x4
WINDOW_HIDDEN = 0x8
WINDOWPOS_UNDEFINED = 0x1FFF0000
RENDERER_SOFTWARE = 1
RENDERER_ACCELERATED = 2
RENDERER_PRESENTVSYNC = 4
PIXELFORMAT_ARGB8888 = 0x16362004
TEXTUREACCESS_STATIC = 0
BLENDMODE_BLEND = 1

EV_QUIT = 0x100
EV_WINDOW = 0x200
EV_KEYDOWN = 0x300
EV_KEYUP = 0x301
EV_JOYAXIS = 0x600
EV_JOYHAT = 0x602
EV_JOYBUTTONDOWN = 0x603
EV_JOYBUTTONUP = 0x604
EV_JOYADDED = 0x605
EV_CTRLAXIS = 0x650
EV_CTRLBUTTONDOWN = 0x651
EV_CTRLBUTTONUP = 0x652
EV_CTRLADDED = 0x653


class SDLError(RuntimeError):
    pass


class Rect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("w", ctypes.c_int), ("h", ctypes.c_int)]


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_uint8 * 16)]


class DisplayMode(ctypes.Structure):
    _fields_ = [("format", ctypes.c_uint32), ("w", ctypes.c_int), ("h", ctypes.c_int),
                ("refresh_rate", ctypes.c_int), ("driverdata", ctypes.c_void_p)]


def load_library():
    names = ["libSDL2-2.0.so.0", "libSDL2.so", "libSDL2-2.0.so", "SDL2.dll", "libSDL2-2.0.0.dylib"]
    found = ctypes.util.find_library("SDL2")
    if found:
        names.append(found)
    last = None
    for n in names:
        try:
            return ctypes.CDLL(n)
        except OSError as e:
            last = e
    raise SDLError("cannot load libSDL2-2.0.so.0 (%s)" % last)


def bind():
    lib = load_library()
    vp, i, u32, cs = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_char_p
    sig = {
        "SDL_Init": (i, [u32]), "SDL_InitSubSystem": (i, [u32]), "SDL_Quit": (None, []),
        "SDL_GetError": (cs, []), "SDL_SetHint": (i, [cs, cs]),
        "SDL_CreateWindow": (vp, [cs, i, i, i, i, u32]), "SDL_DestroyWindow": (None, [vp]),
        "SDL_GetCurrentDisplayMode": (i, [i, ctypes.POINTER(DisplayMode)]),
        "SDL_GetWindowSize": (None, [vp, ctypes.POINTER(i), ctypes.POINTER(i)]),
        "SDL_CreateRenderer": (vp, [vp, i, u32]), "SDL_CreateSoftwareRenderer": (vp, [vp]),
        "SDL_DestroyRenderer": (None, [vp]),
        "SDL_CreateRGBSurfaceWithFormat": (vp, [u32, i, i, i, u32]), "SDL_FreeSurface": (None, [vp]),
        "SDL_GetRendererOutputSize": (i, [vp, ctypes.POINTER(i), ctypes.POINTER(i)]),
        "SDL_SetRenderDrawColor": (i, [vp, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8]),
        "SDL_RenderFillRect": (i, [vp, ctypes.POINTER(Rect)]), "SDL_RenderClear": (i, [vp]),
        "SDL_RenderPresent": (None, [vp]),
        "SDL_CreateTexture": (vp, [vp, u32, i, i, i]), "SDL_DestroyTexture": (None, [vp]),
        "SDL_UpdateTexture": (i, [vp, ctypes.POINTER(Rect), ctypes.c_char_p, i]),
        "SDL_SetTextureBlendMode": (i, [vp, i]),
        "SDL_SetTextureColorMod": (i, [vp, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8]),
        "SDL_RenderCopy": (i, [vp, vp, ctypes.POINTER(Rect), ctypes.POINTER(Rect)]),
        "SDL_RenderReadPixels": (i, [vp, ctypes.POINTER(Rect), u32, vp, i]),
        "SDL_PollEvent": (i, [vp]), "SDL_NumJoysticks": (i, []),
        "SDL_IsGameController": (i, [i]), "SDL_GameControllerOpen": (vp, [i]),
        "SDL_JoystickOpen": (vp, [i]), "SDL_ShowCursor": (i, [i]),
        "SDL_GetTicks": (u32, []), "SDL_Delay": (None, [u32]),
        "SDL_RWFromFile": (vp, [cs, cs]),
        "SDL_GameControllerAddMappingsFromRW": (i, [vp, i]),
    }
    # Older SDL2 builds on some firmwares lack these: optional
    optional = {
        "SDL_JoystickGetDeviceGUID": (GUID, [i]), "SDL_JoystickGetGUIDString": (None, [GUID, cs, i]),
        "SDL_JoystickNameForIndex": (cs, [i]), "SDL_JoystickGetDeviceInstanceID": (i, [i]),
        "SDL_GameControllerTypeForIndex": (i, [i]),
        "SDL_GameControllerMappingForDeviceIndex": (vp, [i]), "SDL_free": (None, [vp]),
        "SDL_GetVersion": (None, [vp]),
    }
    for name, (res, args) in sig.items():
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = res, args
    for name, (res, args) in optional.items():
        try:
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, args
        except AttributeError:
            pass
    return lib


def err(lib):
    e = lib.SDL_GetError()
    return e.decode("utf-8", "replace") if e else "unknown SDL error"
