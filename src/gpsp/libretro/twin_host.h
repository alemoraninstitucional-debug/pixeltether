#ifndef TWIN_HOST_H
#define TWIN_HOST_H

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "libretro.h"

#if defined(GPSP_ENABLE_TWIN) && defined(__linux__) && defined(__GLIBC__)
#define GPSP_TWIN 1
#endif

enum twin_mode {
  TWIN_MODE_LOCAL = 1,     /* developer bench: hidden GBA driven by pad 2 */
  TWIN_MODE_REPLICA = 2,   /* hidden GBA driven by the remote player */
};

/* What the hidden instance must load. */
struct twin_shadow_spec {
  const char *rom_path;      /* local file, or /proc/self/fd/N of a memfd */
  const void *state;         /* serialized state to restore, or NULL */
  size_t state_size;
  const void *own_state;     /* replica: state the visible GBA restores too */
  size_t own_state_size;
  unsigned visible_side;     /* 0 = parent (session host), 1 = child */
  unsigned input_delay;      /* frames of lockstep input delay */
  unsigned rfu;              /* link method: 1 = Wireless Adapter, 0 = cable */
};

/* Network side of a replica session (implemented by replica_net.c). */
struct twin_net_hooks {
  void *ctx;
  void (*send_input)(void *ctx, unsigned side, uint32_t frame, uint16_t mask);
  void (*send_hash)(void *ctx, unsigned side, uint32_t frame, uint64_t hash);
};

#ifdef GPSP_TWIN
bool twin_host_open(enum twin_mode mode, const struct twin_shadow_spec *spec,
                    retro_environment_t frontend_env,
                    const struct twin_net_hooks *net);
void twin_host_close(const char *reason);
bool twin_host_active(void);
/* The last open failed because the hidden GBA could not run the engine its
 * owner runs (no JIT cache): the session must use the interpreter. */
bool twin_host_engine_failed(void);
int retro_gpsp_twin_engine(void);
void twin_host_frame_begin(void);      /* before the visible retro_run body */
void twin_host_frame_end(void);        /* after it */
void twin_host_push_remote(unsigned side, uint32_t frame, uint16_t mask);
void twin_host_remote_hash(unsigned side, uint32_t frame, uint64_t hash);
void twin_host_poll(void);              /* net thread, every few ms */
bool twin_host_failed(void);
const char *twin_host_reason(void);
void twin_host_stats(char *buf, size_t len);
#endif

/* Exported by every instance (the prefix keeps them in link.T). */
void retro_gpsp_twin_attach(void *port, unsigned side);
void retro_gpsp_twin_detach(void);
void retro_gpsp_twin_set_pad_hook(uint32_t (*hook)(uint32_t));
size_t retro_gpsp_twin_state_size(void);
bool retro_gpsp_twin_save(void *data, size_t size);
bool retro_gpsp_twin_load(const void *data, size_t size);
uint64_t retro_gpsp_twin_hash(void);
uint32_t retro_gpsp_twin_frame(void);

#endif
