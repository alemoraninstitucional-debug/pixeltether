/* Console side of a phone room (PTH1 v2): connects to the link server, uploads core / game / state, then
 * exchanges inputs, transcripts and hashes. Portable C (POSIX sockets), no emulator dependency: gpSP's
 * libretro core and the loopback test both use it. Single-threaded: call pth_client_poll often. */
#ifndef PTH_CLIENT_H
#define PTH_CLIENT_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum pth_cphase { PTH_C_CONNECTING = 0, PTH_C_UPLOADING, PTH_C_READY, PTH_C_PLAYING, PTH_C_ENDED, PTH_C_FAILED };

struct pth_client_cfg {
  const char *host;            /* server IPv4 address */
  int port;                    /* 0 = 47775 */
  uint8_t sid[8], key[32];     /* from PTC7 pairing */
  const char *name, *build_id;
  uint32_t link_abi;
  const char *core_path;       /* the Android twin of this core (uploaded only when the server asks), or NULL */
  const uint8_t *rom; size_t rom_size; const char *title;
  const uint8_t *state; size_t state_size;   /* twin state saved at L2 (RTC pinned, built-in BIOS) */
  /* lockstep mode (set lockstep = 1; GBA fields link_abi/core_path/rom/title/state are unused) */
  int lockstep;
  const char *sys_id;          /* "nes", "snes", "neogeo", "psx", "n64" */
  const char *core_ident;      /* "<library_name> <library_version>" */
  uint8_t rom_sha[32];
  uint8_t bios_sha[32];        /* all-zero when system has no BIOS */
  uint8_t pad_bytes;           /* 1..PTH_LS_MAX_PAD (16); 0 defaults to 2 */
  uint8_t abi_id;              /* 0 = auto host ABI, 1 = aarch64, 2 = armhf, 3 = x86_64 */
  /* serial relay mode (set serial = 1 for GB/GBC; sys_id defaults to "gb"; uses core_ident/rom_sha/abi_id) */
  int serial;
};

struct pth_client;
struct pth_client *pth_client_new(const struct pth_client_cfg *cfg);
int pth_client_poll(struct pth_client *c, int timeout_ms);       /* returns the phase */
int pth_client_phase(const struct pth_client *c);
const char *pth_client_error(const struct pth_client *c);        /* refusal / failure text */
unsigned pth_client_refuse_code(const struct pth_client *c);     /* PTH_R_* code from PTH_REFUSE, 0 if none */
int pth_client_slot(const struct pth_client *c);                 /* assigned slot after WELCOME/START, -1 before */
int pth_client_upload_percent(const struct pth_client *c);
/* after START */
int pth_client_start_info(const struct pth_client *c, unsigned *players, unsigned *slot, unsigned *delay,
                          unsigned *hash_every);
/* effective shared input delay at emulated frame `frame` (applies any pending PTH_DELAY update at its boundary) */
unsigned pth_client_delay_at(struct pth_client *c, uint32_t frame);
/* the transcript of frame f: 1 = available (pointer valid until the next poll), 0 = not yet */
int pth_client_transcript(struct pth_client *c, uint32_t f, const uint8_t **data, size_t *len);
/* a resync is complete: this console's state at the end of *frame (+ link position); consume once */
int pth_client_resync(struct pth_client *c, uint32_t *frame, const uint8_t **state, size_t *state_len,
                      const uint8_t **link, size_t *link_len);
/* inputs go in frame order without gaps; after a resync to frame g the console sends (and later applies) the
 * inputs of every frame from pth_client_next_input() up to g + delay */
void pth_client_input(struct pth_client *c, uint32_t frame, uint16_t buttons);
uint32_t pth_client_next_input(const struct pth_client *c);
void pth_client_hash(struct pth_client *c, uint32_t frame, uint64_t hash);
unsigned pth_client_notice(struct pth_client *c, char *text, size_t cap);   /* last notice code, 0 = none */
/* --- lockstep room API (cfg.lockstep != 0) */
/* extra START fields for lockstep rooms (pad_bytes, fps_x100, active_mask); 0 ok, -1 before START */
int pth_client_ls_start_info(const struct pth_client *c, unsigned *pad_bytes, unsigned *fps_x100,
                             unsigned *active_mask);
/* P1 (slot 0): server requested options+state (reason=PTH_LS_REQ_START, at_frame=0) or resync state
 * (reason=PTH_LS_REQ_RESYNC, at_frame>0). Returns 1 once (consume once), 0 if none pending. */
int pth_client_ls_state_req(struct pth_client *c, uint32_t *at_frame, unsigned *reason);
/* P1 (slot 0): upload core options ("key=value\n", len may be 0) and serialized state for `frame` */
int pth_client_ls_upload_opts(struct pth_client *c, const void *opts, size_t len);
int pth_client_ls_upload_state(struct pth_client *c, uint32_t frame, const void *state, size_t len);
/* Slots 1..N-1: P1's options arrived (before START). Returns 1 once (consume once). */
int pth_client_ls_opts(struct pth_client *c, const char **opts, size_t *len);
/* Slots 1..N-1: P1's start (frame=0) or resync (frame>0) state arrived. Returns 1 once (consume once). */
int pth_client_ls_state(struct pth_client *c, uint32_t *frame, const uint8_t **state, size_t *len);
/* Slots 1..N-1: acknowledge state installation for `frame` (0=start, >0=resync). */
int pth_client_ls_state_ack(struct pth_client *c, uint32_t frame);
/* Send local pad (`pad_bytes` bytes) for `frame` (PTU1 UDP + TCP fallback). */
void pth_client_ls_input(struct pth_client *c, uint32_t frame, const void *pad, size_t pad_bytes);
/* Read merged pads of frame `f` (`*nplayers * *pad_bytes` bytes, slots 0..N-1). 1 = available, 0 = not yet. */
int pth_client_ls_inputs(struct pth_client *c, uint32_t f, const uint8_t **pads, unsigned *nplayers,
                         unsigned *pad_bytes);
/* --- serial relay API (cfg.serial != 0, GB/GBC) */
/* Send a serial relay payload (PTH_SER_CABLE / PTH_SER_IR: 2-byte {data, flag} frames; PTH_SER_PTID: text)
 * immediately over TCP. Returns 0 on success, -1 on error / not playing. */
int pth_client_ser_send(struct pth_client *c, uint8_t kind, const void *data, size_t len);
/* Pop one queued 2-byte {data, flag} serial/IR frame received from the peer. Returns 1 if popped, 0 if empty. */
int pth_client_ser_recv(struct pth_client *c, uint8_t *kind, uint8_t frame[2]);
/* Consume peer identity text (PTH_SER_PTID) once if received. Returns 1 if available, 0 otherwise. */
int pth_client_ser_ptid(struct pth_client *c, const char **text, size_t *len);
/* Underlying TCP socket fd (-1 when closed), e.g. for watchdog shutdown() from another thread. */
int pth_client_fd(const struct pth_client *c);
void pth_client_free(struct pth_client *c);

/* PTC7 pairing with the server (tests / tools; on consoles the app pairs): blocking, auto-confirm. */
int pth_client_pair(const char *host, int port, const char *name, int timeout_ms, uint8_t sid[8], uint8_t key[32]);

#ifdef __cplusplus
}
#endif

#endif
