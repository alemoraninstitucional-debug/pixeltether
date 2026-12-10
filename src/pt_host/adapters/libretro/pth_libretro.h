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

struct pth_lr;
struct pth_lr *pth_lr_new(const struct pth_lr_cfg *c);
const struct pth_backend *pth_lr_backend(struct pth_lr *lr);
void pth_lr_free(struct pth_lr *lr);

#endif
