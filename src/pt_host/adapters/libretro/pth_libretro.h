/* libretro adapter for pt_host (generic). */
#ifndef PTH_LIBRETRO_H
#define PTH_LIBRETRO_H
#include "pt_host.h"

struct pth_lr_cfg {
  int per_slot_copies;            /* 1: every slot opens its own copy with dlopen (Android); 0: dlmopen */
  const char *system_dir;
  const char *core_name;          /* "gpsp" */
  const char *(*option)(void *ctx, const char *key);   /* core option values */
  void (*log)(void *ctx, const char *line);
  void *ctx;
};

/* Options that can change emulation state, timing or the link are "locked" (refused while a game runs). Rule
 * (default-deny): locked when the key contains one of the hints in pth_libretro.c (serial, link, frameskip,
 * overclock, clock, cpu, bios, boot, drc, dynarec, rtc, rumble, sound_rate, sprlim, turbo, region, timing, sync,
 * overclock...); free only when it is a pure presentation option (color, filter, palette, shader, mixing,
 * border, overlay, aspect, scal); every other key is locked. */
int pth_lr_option_locked(const char *key);

struct pth_lr;
struct pth_lr *pth_lr_new(const struct pth_lr_cfg *c);
const struct pth_backend *pth_lr_backend(struct pth_lr *lr);
void pth_lr_free(struct pth_lr *lr);

#endif
