/* Per-system settings of the PixelTether lockstep link core (one build per system). */
#ifndef PTLOCK_CFG_H
#define PTLOCK_CFG_H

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
#else
#error "define PTL_SYS_NES, PTL_SYS_SNES or PTL_SYS_NEOGEO"
#endif

#endif
