/* pt_host: portable link-server library of PixelTether (phone rooms).
 *
 * Model (0.1.0, "linked instances"): every console runs and renders its own game. The host runs one
 * headless copy of every player's game, linked locally (pt_link_port.h, exact Multi-Play cable), driven by
 * the players' inputs. For each frame it sends each console only the transcript of ITS copy's cable
 * outcomes; the console replays them at the same emulated cycles, so its own copy behaves exactly like the
 * host's. No video or audio crosses the network (the codec interface stays only as a future option).
 *
 * No libretro, RetroArch, SDL or Android dependency: emulators are reached through struct pth_backend
 * (adapters/libretro/pth_libretro.c implements it for libretro cores), the network through POSIX sockets.
 * The Android app (NDK) and the test harness wrap it.
 *
 * Session kinds: PTH_KIND_LINKED (0.1.0). PTH_KIND_SHARED (one instance, several controller ports) is
 * reserved and will be redesigned on the same input/transcript principle. */
#ifndef PT_HOST_H
#define PT_HOST_H
#include <stddef.h>
#include <stdint.h>
#include "pt_link_port.h"
#include "pth_proto.h"

#define PTH_MAX_PLAYERS 4

/* ---------------------------------------------------------------- emulator backend (adapter) */
struct pth_backend {
  void *ctx;
  /* a fresh instance for slot idx (0..3) of the core library at core_path (each slot may use another build) */
  void *(*open)(void *ctx, unsigned idx, const char *core_path, char *err, size_t errlen);
  int (*load)(void *inst, const char *path);                          /* content file (host-side cache) */
  size_t (*state_size)(void *inst);
  int (*save_state)(void *inst, void *buf, size_t size);
  int (*load_state)(void *inst, const void *buf, size_t size);
  void *(*save_mem)(void *inst, size_t *size);                        /* battery save memory */
  void (*reset)(void *inst);
  void (*set_input)(void *inst, unsigned port, uint32_t buttons);
  void (*run)(void *inst);                                            /* one frame */
  int (*video)(void *inst, const uint16_t **px, unsigned *w, unsigned *h, size_t *pitch_px);
  size_t (*audio)(void *inst, const int16_t **stereo, unsigned *rate);
  int (*link_attach)(void *inst, struct pt_link_port *port, unsigned side);   /* -1: not supported */
  void (*link_detach)(void *inst);
  void (*close)(void *inst);
  const char *(*core_build)(void *inst);  /* build id of this instance's core */
  const char *(*core_name)(void *ctx);
  void *(*ext)(void *inst, const char *symbol);   /* core-specific extension (retro_pt_*), NULL if absent */
};

/* ---------------------------------------------------------------- linked instances scheduler */
/* All instances run on the calling thread (one coroutine each) and meet at the cable's boundaries.
 * Inputs are per frame: an instance starts frame f only when its input for f is known. A step can need the
 * input of frame goal+1 (an instance whose frame ended just before a boundary another one is waiting at
 * must start its next frame to pass it): pth_linked_step then returns PTH_NEED_INPUT. */
enum { PTH_STEP_DONE = 0, PTH_NEED_INPUT = 1, PTH_STEP_STUCK = -1 };
struct pth_linked;
/* on_frame: instance `side` just finished frame `frame` (0-based); it is stopped at its frame end. */
struct pth_linked *pth_linked_new(const struct pth_backend *be, void **inst, unsigned n,
                                  void (*on_frame)(void *ctx, unsigned side, uint32_t frame), void *ctx);
int pth_linked_start(struct pth_linked *L);                     /* attach every instance (all at a frame start) */
int pth_linked_input(struct pth_linked *L, unsigned side, uint32_t frame, uint32_t buttons);  /* -1: too far ahead */
uint32_t pth_linked_input_upto(const struct pth_linked *L, unsigned side);   /* frames with a known input */
int pth_linked_step(struct pth_linked *L);                      /* every active side completes one more frame */
uint32_t pth_linked_goal(const struct pth_linked *L);           /* frames every active side has completed */
int pth_linked_drop(struct pth_linked *L, unsigned side);       /* player left: unplug, run to its frame end */
int pth_linked_finish(struct pth_linked *L);                    /* end: every instance stopped at a frame end */
const struct pt_link_port *pth_linked_port(const struct pth_linked *L);
void pth_linked_free(struct pth_linked *L);
#define PTH_INPUT_RING 64

/* ---------------------------------------------------------------- room server */
struct pth_host;

enum pth_event {
  PTH_EV_LOG = 1,          /* text */
  PTH_EV_ASK = 2,          /* a console wants to join: answer pth_host_answer(peer, 1/0); text = its name */
  PTH_EV_ROSTER = 3,       /* players changed */
  PTH_EV_PROGRESS = 4,     /* upload progress: slot, value = percent, text = "game" / "state" / "core" */
  PTH_EV_STARTED = 5,
  PTH_EV_ENDED = 6,
  PTH_EV_NOTICE = 7,       /* value = notice code, text */
  PTH_EV_ERROR = 8,
  PTH_EV_RESYNC = 9,       /* slot was resynchronized (hash mismatch) */
};

/* Native code trust (docs/ARCHITECTURE.md "Core trust"): the host loads a core library only when its
 * sha256 is in this list. The app fills it from the list bundled in the APK and from the official core
 * release manifests it fetched over verified TLS. */
struct pth_trusted_core {
  char build_id[64];       /* "gpsp 2.0.0 src:0123456789ab" */
  char abi[16];            /* "arm64-v8a", "x86_64" */
  uint8_t sha256[32];
  uint32_t size;
  uint32_t link_abi;       /* retro_pt_link_abi(): SIO rules; every slot of a room must match */
};

struct pth_host_cfg {
  const struct pth_backend *be;
  const char *name;            /* host name shown on the consoles (pairing "nm") */
  const char *cache_dir;       /* private directory: content/, cores/<build>/, states/ */
  const char *abi;             /* ABI of this host's cores ("arm64-v8a") */
  const char *bind_ip;         /* NULL = any */
  int pair_port, pth_port;     /* 0 = defaults 47771 / 47775 */
  int keep_content;            /* "Guardar para la próxima": keep games after the room closes */
  int auto_accept;             /* tests only: accept every console */
  int max_players;             /* 2..4 */
  int hash_every;              /* frames between hash checks (default 60) */
  int interpreter;             /* run the host copies without the dynamic recompiler */
  const struct pth_trusted_core *trusted;
  unsigned ntrusted;
  /* a core library the host already carries (APK) for a trusted build: path or NULL */
  const char *(*bundled_core)(void *ctx, const char *build_id);
  void (*event)(void *ctx, int ev, int slot, int value, const char *text);
  void *ctx;
};

struct pth_player_stats {
  int slot, state;             /* 0 empty, 1 joined, 2 uploading, 3 ready, 4 playing, 5 gone */
  char name[32];
  uint32_t frame;              /* frames this player's copy has run */
  uint32_t lead;               /* host frames ahead of the transcript the console consumed (queue) */
  double rtt_ms;
  unsigned resyncs, delay;
};

struct pth_host *pth_host_new(const struct pth_host_cfg *cfg);
int pth_host_run(struct pth_host *h);        /* until pth_host_stop (blocking; its own thread) */
void pth_host_stop(struct pth_host *h);
int pth_host_answer(struct pth_host *h, int slot, int accept);   /* thread safe */
int pth_host_start_game(struct pth_host *h);                     /* thread safe: request Start */
int pth_host_end_game(struct pth_host *h);                       /* thread safe: request End */
int pth_host_stats(struct pth_host *h, struct pth_player_stats *out, int max);   /* thread safe */
void pth_host_free(struct pth_host *h);

/* trust check of a core file: 0 = trusted (entry returned), -1 = not in the list / unreadable */
int pth_core_trusted(const struct pth_trusted_core *list, unsigned n, const char *path, const char *abi,
                     const char *build_id, const struct pth_trusted_core **entry);
int pth_file_sha256(const char *path, uint8_t out[32], uint64_t *size);
const struct pth_trusted_core *pth_trust_find(const struct pth_trusted_core *list, unsigned n, const uint8_t sha[32],
                                              const char *abi, const char *build_id);
void pth_host_set_delay(struct pth_host *h, int delay);   /* input delay D (1-4) for the next game; default 2 */
/* parse "sha256hex size link_abi abi build id..." lines (# comments); returns entries read */
unsigned pth_trust_parse(const char *text, struct pth_trusted_core *out, unsigned max);

#endif
