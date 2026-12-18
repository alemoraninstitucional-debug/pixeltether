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

#ifdef __cplusplus
extern "C" {
#endif

#define PTH_MAX_PLAYERS 4

enum pth_kind {
  PTH_KIND_LINKED = 0,       /* GBA cable link (default when cfg is zero-initialized) */
  PTH_KIND_LOCKSTEP = 1,     /* NES / SNES / Neo Geo / PS1 / N64 star lockstep relay */
  PTH_KIND_SERIAL_RELAY = 2, /* GB / GBC 2-player serial + IR frame relay */
};

/* ---------------------------------------------------------------- emulator backend (adapter) */
/* One core option (a libretro variable) of an instance. values = "a|b|c". */
struct pth_option {
  char key[48];
  char desc[96];
  char values[512];
  char cur[48];            /* value in use */
  char def[48];            /* the core's declared default */
  int locked;              /* 1: changes emulation timing / state / the link: refused while a game runs */
};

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
  /* optional: the core's options (libretro variables) of this instance; returns the count (<= max) */
  int (*options)(void *inst, struct pth_option *out, int max);
  /* optional: set one option; 0 = ok (the core sees it through GET_VARIABLE_UPDATE), -1 unknown key / bad value */
  int (*set_option)(void *inst, const char *key, const char *value);
  /* optional: toggle video/audio capture on headless instances (saves copies/mixing on non-local slots) */
  void (*set_headless)(void *inst, int video_off, int audio_off);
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
  PTH_EV_ASK = 2,          /* a console wants to join: answer pth_host_answer_sid(sid, 1/0); text = "<sid>|<name>" */
  PTH_EV_ROSTER = 3,       /* players changed */
  PTH_EV_PROGRESS = 4,     /* upload progress: slot, value = percent, text = "game" / "state" / "core" */
  PTH_EV_STARTED = 5,
  PTH_EV_ENDED = 6,
  PTH_EV_NOTICE = 7,       /* value = notice code, text */
  PTH_EV_ERROR = 8,
  PTH_EV_RESYNC = 9,       /* slot was resynchronized (hash mismatch) */
  PTH_EV_PAUSED = 11,      /* the phone paused its game to wait for players (pth_host_pause_for_players) */
  PTH_EV_REFUSED = 10,     /* a console was refused: slot, value = PTH_R_* code, text = "<console>: <reason>" (also sent to it) */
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
  /* lockstep / serial relay room configuration (leave zeroed for GBA PTH_KIND_LINKED) */
  int kind;                    /* PTH_KIND_LOCKSTEP (1), PTH_KIND_SERIAL_RELAY (2), or PTH_KIND_LINKED (0) */
  const char *sys_id;          /* "nes", "snes", "neogeo", "psx", "n64", "gb", or NULL/"any" for generic lockstep */
  double fps;                  /* lockstep frame rate in Hz (0 = default 60.0) */
  int no_resync;               /* lockstep: no savestate upload / no PTH_LS_STATE_REQ; hash mismatch logs/events only */
};

/* ---------------------------------------------------------------- local player (the phone itself)
 * The server device can be one of the players. Its instance runs inside the linked set like the uploaded ones
 * (same scheduler, same input delay), but it is NOT headless: video and audio are produced.
 *
 * Slot numbers are the ones of pth_host_stats() (while a game runs they are 0..n-1 in roster order).
 * Video: pixels exactly as the core gives them, after conversion to RGB565 when the core uses another format
 *        (gpSP: RGB565, 240x160), copied tightly (pitch = width * 2) by pth_host_frame().
 * Audio: interleaved stereo int16 at pth_host_audio_rate() Hz (gpSP: 32768 or 65536 Hz), local slot only. */
#define PTH_PIX_RGB565 0

struct pth_local_cfg {
  const uint8_t *rom; size_t rom_size;      /* the game (copied) */
  const uint8_t *save; size_t save_size;    /* optional battery save (SRAM / flash / EEPROM image) */
  const uint8_t *state; size_t state_size;  /* optional twin state (same format as a console's upload); NULL = cold boot */
  const char *name;                         /* display name in the roster */
  const char *core_path;                    /* optional trusted core library; NULL = a bundled trusted build */
  int explicit_input;                       /* 1: inputs only through pth_host_local_input(frame) (tests), unpaced;
                                               0: the scheduler samples the pad set by pth_host_local_pad(), paced to
                                               real time (59.7275 fps) with the same input delay as consoles */
};

enum { PTH_TAP_OFF = 0, PTH_TAP_ALL = 1, PTH_TAP_HALF = 2 };   /* PTH_TAP_HALF: render every 2nd frame (saves CPU) */

struct pth_frame_info {
  uint32_t seq;            /* in: last sequence the caller has (0 = none); out: sequence of the copied frame */
  uint32_t frame;          /* emulated frame number of the copy */
  unsigned w, h;
  size_t pitch;            /* bytes per row of the copy (w * 2) */
  int fmt;                 /* PTH_PIX_* */
};

struct pth_player_stats {
  int slot, state;             /* 0 empty, 1 joined, 2 uploading, 3 ready, 4 playing, 5 gone */
  char name[32];
  uint32_t frame;              /* frames this player's copy has run */
  uint32_t lead;               /* host frames ahead of the transcript the console consumed (queue) */
  double rtt_ms;
  unsigned resyncs, delay;
  char build[64];              /* core build id (e.g. "gpsp 2.2.0 src:...") */
  double jitter_ms;
  unsigned stalls;
  double stall_ms;
};

struct pth_host *pth_host_new(const struct pth_host_cfg *cfg);
int pth_host_run(struct pth_host *h);        /* until pth_host_stop (blocking; its own thread) */
void pth_host_stop(struct pth_host *h);
int pth_host_answer(struct pth_host *h, int ask_id, int accept);           /* thread safe: monotonic ask id */
int pth_host_answer_sid(struct pth_host *h, const char *sid, int accept);  /* thread safe: bound to 16-hex pairing sid */
/* Register a locally generated (sid, key) pair in-process (never over the network) so this device's own client
 * can authenticate over 127.0.0.1 without PTC7 pairing. Connections using this key are accepted from 127.0.0.1
 * only. Thread safe. Returns 0 on success, -1 on bad arguments (NULL, all-zero sid/key) or closed room. */
int pth_host_local_key(struct pth_host *h, const uint8_t sid[8], const uint8_t key[32]);
int pth_host_start_game(struct pth_host *h);                     /* thread safe: request Start */
int pth_host_end_game(struct pth_host *h);                       /* thread safe: request End */
/* thread safe: the phone's game pauses (saved) and the room takes players again; pth_host_start_game continues it
 * from there with everybody who is ready; pth_host_end_game ends it */
int pth_host_pause_for_players(struct pth_host *h);
/* Solo controls: only while the phone's own player is the last one in the game (every console left, or the phone
 * plays alone). Thread safe. QUERY: 1 allowed now, 0 not. PAUSE value 1/0; SPEED value 1..PTH_SOLO_SPEED_MAX
 * (fast forward, no sound above 1); RESET (the core's retro_reset). -1 when not allowed (a console still plays):
 * pause and speed go back to normal by themselves as soon as another player is in the game. */
enum { PTH_SOLO_QUERY = 0, PTH_SOLO_PAUSE = 1, PTH_SOLO_SPEED = 2, PTH_SOLO_RESET = 3 };
#define PTH_SOLO_SPEED_MAX 4
int pth_host_solo(struct pth_host *h, int op, int value);
/* Solo save (save=1) / load (0) state of the phone's own game to / from a file (libretro serialize), done between
 * frames; waits up to 3 s. 0 ok, -1 not allowed (not alone) / failed. */
int pth_host_solo_state(struct pth_host *h, int save, const char *path);
int pth_host_stats(struct pth_host *h, struct pth_player_stats *out, int max);   /* thread safe */
void pth_host_free(struct pth_host *h);

/* trust check of a core file: 0 = trusted (entry returned), -1 = not in the list / unreadable */
int pth_core_trusted(const struct pth_trusted_core *list, unsigned n, const char *path, const char *abi,
                     const char *build_id, const struct pth_trusted_core **entry);
int pth_file_sha256(const char *path, uint8_t out[32], uint64_t *size);
const struct pth_trusted_core *pth_trust_find(const struct pth_trusted_core *list, unsigned n, const uint8_t sha[32],
                                              const char *abi, const char *build_id);
/* --- local player (thread safe unless noted) */
/* Reserve slot 0 for the local player: the phone is always Player 1 (a console that already took slot 0 moves
 * to the next free one). Not while a game runs. Returns 0, or
 * -1 bad arguments / game running / local already added, -2 no trusted core available, -3 link rules differ
 * from a console already in the room, -4 room full, -5 not a GBA game (size 0xC0..32 MiB or header check),
 * -6 not supported in this room kind (Phase 1 lockstep rooms are relay-only). The game is also stored in the content cache, so a console
 * that offers the same game uploads nothing; with a local player and no console game yet, the room's game is
 * the local one (pth_host_room_game). */
int pth_host_add_local(struct pth_host *h, const struct pth_local_cfg *cfg);
/* the phone's own player's slot right now (-1: none). The phone is Player 1 (slot 0) and the consoles follow in
 * arrival order (start_game); callers still re-read it after PTH_EV_STARTED instead of keeping add_local's result. */
int pth_host_local_slot(struct pth_host *h);
int pth_host_remove_local(struct pth_host *h);                  /* not while a game runs */
/* explicit mode: input for emulated frame `frame` (frames 0..delay-1 are zero-filled by the host, so the first
 * call uses frame = pth_host_local_next_frame()). In order, no gaps. 0 ok, -1 too far ahead / gap / no game. */
int pth_host_local_input(struct pth_host *h, uint32_t frame, uint32_t buttons);
int64_t pth_host_local_next_frame(const struct pth_host *h);    /* -1 until the game runs */
void pth_host_local_pad(struct pth_host *h, uint32_t buttons);  /* paced mode: current pad (libretro joypad bits) */
/* the battery save of the local instance (live while playing, the last one after the game): copies up to cap
 * bytes, returns the full size (0 = none) */
size_t pth_host_local_save(struct pth_host *h, void *buf, size_t cap);
/* sha256 of the room's game (local one, else the first console's); 0 = known, -1 = none yet */
int pth_host_room_game(struct pth_host *h, uint8_t sha[32]);
/* active system id of the room (e.g. "gba", "nes", or the first player's sys_id in a generic room; "" if unset) */
int pth_host_room_sys(struct pth_host *h, char *out, size_t cap);
/* --- video / audio taps */
int pth_host_set_tap(struct pth_host *h, int slot, int mode);   /* the local slot is always tapped; resets at game end */
/* optional callback invoked on the server thread when a new tapped video frame is published to the triple buffer */
void pth_host_set_frame_cb(struct pth_host *h, void (*cb)(void *ctx, int slot), void *ctx);
/* copy the newest frame of a tapped slot into buf (cap bytes). 1 = new frame copied, 0 = nothing newer than
 * fi->seq, -1 = not tapped / no frame / buffer too small */
int pth_host_frame(struct pth_host *h, int slot, void *buf, size_t cap, struct pth_frame_info *fi);
size_t pth_host_audio_read(struct pth_host *h, int16_t *dst, size_t max_frames);   /* stereo frames; lock-free */
/* wait up to timeout_ms (CLOCK_MONOTONIC) for local audio frames; returns stereo frames copied */
size_t pth_host_audio_read_wait(struct pth_host *h, int16_t *dst, size_t max_frames, int timeout_ms);
size_t pth_host_audio_queued(const struct pth_host *h);         /* currently queued stereo frames */
size_t pth_host_audio_discard(struct pth_host *h, size_t frames); /* discard oldest stereo frames */
void pth_host_audio_wake(struct pth_host *h);
unsigned pth_host_audio_rate(const struct pth_host *h);         /* Hz, 0 before the first frame */
/* --- core options of the local instance (in lobby once local player added, and while a game runs) */
int pth_host_core_options(struct pth_host *h, struct pth_option *out, int max);   /* count, -1 no local player */
/* 0 ok; -1 unknown key / value not allowed; -2 locked while a game runs; -3 no local player.
 * Before the game starts the setting is kept and applied when the core opens (locked ones included). */
int pth_host_set_core_option(struct pth_host *h, const char *key, const char *value);

void pth_host_set_delay(struct pth_host *h, int delay);   /* input delay D: 0 = adaptive shared (default), 1-4 = fixed */
int pth_host_thread_id(const struct pth_host *h);         /* Linux tid of pth_host_run thread, 0 if not running */
/* parse "sha256hex size link_abi abi build id..." lines (# comments); returns entries read */
unsigned pth_trust_parse(const char *text, struct pth_trusted_core *out, unsigned max);

#ifdef __cplusplus
}
#endif

#endif
