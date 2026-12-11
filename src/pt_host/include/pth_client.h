/* Console side of a phone room (PTH1 v2): connects to the link server, uploads core / game / state, then
 * exchanges inputs, transcripts and hashes. Portable C (POSIX sockets), no emulator dependency: gpSP's
 * libretro core and the loopback test both use it. Single-threaded: call pth_client_poll often. */
#ifndef PTH_CLIENT_H
#define PTH_CLIENT_H
#include <stddef.h>
#include <stdint.h>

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
};

struct pth_client;
struct pth_client *pth_client_new(const struct pth_client_cfg *cfg);
int pth_client_poll(struct pth_client *c, int timeout_ms);       /* returns the phase */
int pth_client_phase(const struct pth_client *c);
const char *pth_client_error(const struct pth_client *c);        /* refusal / failure text */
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
void pth_client_free(struct pth_client *c);

/* PTC7 pairing with the server (tests / tools; on consoles the app pairs): blocking, auto-confirm. */
int pth_client_pair(const char *host, int port, const char *name, int timeout_ms, uint8_t sid[8], uint8_t key[32]);

#endif
