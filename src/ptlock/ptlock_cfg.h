/* Per-system settings of the PixelTether lockstep link core (one build per system). */
#ifndef PTLOCK_CFG_H
#define PTLOCK_CFG_H

/* N64VK: the N64 link core around the Vulkan emulator (src/ptvk). An N64 in everything but the names below, the
 * emulator's option names and its button layout. N64GL: the same emulator again, on OpenGL ES; the two link with each other. */
#ifdef PTL_SYS_N64GL
#define PTL_SYS_N64VK
#endif
#ifdef PTL_SYS_N64VK
#define PTL_SYS_N64
#endif
/* PSXVK / PSXGL: the same PlayStation emulator (src/ptvk, SwanStation) on Vulkan and on OpenGL ES; they link with each other. */
#if defined(PTL_SYS_PSXVK) || defined(PTL_SYS_PSXGL)
#define PTL_SYS_PSX
#endif

#if defined(PTL_SYS_NES)
#define PTL_ID "nes"
#define PTL_NAME "FCEUmm"
#define PTL_STOCK_CANDIDATES "fceumm_libretro.so", "nestopia_libretro.so"
#define PTL_STOCK_HINT "fceumm_libretro.so or nestopia_libretro.so"
#define PTL_EXTENSIONS "nes|fds|unf|unif"
#elif defined(PTL_SYS_SNES)
#define PTL_ID "snes"
#define PTL_NAME "Snes9x"
#define PTL_STOCK_CANDIDATES "snes9x_libretro.so", "snes9x2010_libretro.so", "snes9x2005_libretro.so"
#define PTL_STOCK_HINT "snes9x_libretro.so, snes9x2010 or snes9x2005"
#define PTL_EXTENSIONS "smc|sfc|swc|fig|bs|st"
#elif defined(PTL_SYS_NEOGEO)
#define PTL_ID "neogeo"
#define PTL_NAME "FBNeo"
#define PTL_STOCK_CANDIDATES "fbneo_libretro.so", "geolith_libretro.so"
#define PTL_STOCK_HINT "fbneo_libretro.so or geolith_libretro.so"
#define PTL_EXTENSIONS "zip|neo"
#define PTL_BIOS_FILE "neogeo.zip"
#elif defined(PTL_SYS_PSXGL)
#define PTL_ID "psxgl"
#define PTL_LINK_SYS "psx"
#define PTL_NAME "SwanStation OpenGL"
#define PTL_STOCK_CANDIDATES "psxgl_pixeltether_stock.so"
#define PTL_STOCK_HINT "psxgl_pixeltether_stock.so"
#define PTL_EXTENSIONS "cue|bin|img|iso|chd|pbp|m3u|exe"
#elif defined(PTL_SYS_PSXVK)
#define PTL_ID "psxvk"
#define PTL_LINK_SYS "psx"      /* what rooms know it as; 1.4 and older psx cores were another emulator: "another core" */
#define PTL_NAME "SwanStation Vulkan"
#define PTL_STOCK_CANDIDATES "psxvk_pixeltether_stock.so"
#define PTL_STOCK_HINT "psxvk_pixeltether_stock.so"
#define PTL_EXTENSIONS "cue|bin|img|iso|chd|pbp|m3u|exe"
#elif defined(PTL_SYS_N64GL)
#define PTL_ID "n64gl"
#define PTL_LINK_SYS "n64"
#define PTL_NAME "Parallel N64 OpenGL"
#define PTL_STOCK_CANDIDATES "n64gl_pixeltether_stock.so"
#define PTL_STOCK_HINT "n64gl_pixeltether_stock.so"
#define PTL_EXTENSIONS "n64|z64|v64|zip"
#elif defined(PTL_SYS_N64VK)
#define PTL_ID "n64vk"
#define PTL_LINK_SYS "n64"      /* what rooms and the other console know it as: another N64 emulator is "another core" */
#define PTL_NAME "Parallel N64 Vulkan"
#define PTL_STOCK_CANDIDATES "n64vk_pixeltether_stock.so"
#define PTL_STOCK_HINT "n64vk_pixeltether_stock.so"
#define PTL_EXTENSIONS "n64|z64|v64|zip"
#elif defined(PTL_SYS_N64)
#define PTL_ID "n64"
#define PTL_NAME "Mupen64Plus-Next"
#define PTL_STOCK_CANDIDATES "mupen64plus_next_libretro.so", "mupen64plus_next_gles3_libretro.so"
#define PTL_STOCK_HINT "mupen64plus_next_libretro.so"
#define PTL_EXTENSIONS "n64|z64|v64|zip"
#else
#error "define PTL_SYS_NES, PTL_SYS_SNES, PTL_SYS_NEOGEO, PTL_SYS_PSXVK, PTL_SYS_PSXGL, PTL_SYS_N64, PTL_SYS_N64VK or PTL_SYS_N64GL"
#endif
#ifndef PTL_LINK_SYS
#define PTL_LINK_SYS PTL_ID
#endif
#ifdef PTL_SYS_N64VK
#define N64_OPT "parallel-n64-"
#define N64_LINK_MAP "enabled"      /* parallel-n64-alt-map: every N64 button on a button of its own */
#else
#define N64_OPT "mupen64plus-"
#define N64_LINK_MAP "False"
#endif

#endif
