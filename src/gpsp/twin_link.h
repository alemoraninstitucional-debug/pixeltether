/* PixelTether twin link: deterministic Multi-Play cable between two gpSP
 * instances that share one process (each loaded in its own dlmopen
 * namespace, so each owns its globals and its dynarec caches).
 *
 * Both instances meet at "boundaries" placed on a shared emulated-cycle
 * timeline (twin cycles, counted from link start). At every boundary they
 * swap a small slot describing their serial port. Every cable decision is
 * a pure function of those slots and of twin-cycle timestamps, so the
 * outcome never depends on host thread scheduling or wall-clock time. That
 * is what allows both instances to keep their dynamic recompiler enabled,
 * and what lets two devices replay the same pair bit-for-bit. */
#ifndef TWIN_LINK_H
#define TWIN_LINK_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

#define TWIN_PORT_MAGIC     0x50545457u   /* "PTTW" */
#define TWIN_PORT_VERSION   2u

/* Wireless Adapter method: bytes of RFU packets one side hands over per boundary. */
#define TWIN_MBOX           4096u

/* Slice lengths, in GBA cycles. */
#define TWIN_SLICE_ACTIVE   1232u          /* one scanline */
#define TWIN_SLICE_IDLE     (1232u * 16u)  /* sixteen scanlines */

struct twin_slot {
  uint32_t k;          /* boundary index this slot belongs to */
  uint8_t multi;       /* port is in Multi-Play mode */
  uint8_t start;       /* parent only: a transfer was started this slice */
  uint16_t send;       /* parent: SIOMLT_SEND latched at start; child: current */
  uint64_t start_at;   /* parent only: twin cycle of the start */
  uint32_t duration;   /* parent only: transfer duration in cycles */
  uint32_t pad;
};

struct twin_mbox {
  uint32_t len;                  /* bytes used: records of {u16 len, u16 dest, data} */
  uint8_t data[TWIN_MBOX];
};

struct twin_port {
  uint32_t magic, version;
  volatile uint32_t seq[2];      /* boundaries completed by each side */
  volatile uint32_t waiting[2];  /* side is sleeping on the futex */
  volatile uint32_t abort;       /* link torn down: stop waiting */
  struct twin_slot slot[2][2];   /* [side][k & 1] */
  uint64_t exchanges;            /* statistics (side 0 only writes) */
  uint64_t spin_hits, sleeps;
  /* v2: link method. 0 = Multi-Play cable, 1 = Wireless Adapter (rfu.c):
   * the adapters' packets travel in the mailboxes and are delivered at the
   * next boundary, so every copy of a GBA receives them at the same
   * emulated instant. Set by the host before both attach. */
  uint32_t rfu;
  struct twin_mbox mbox[2][2];   /* [side][k & 1] */
};

void twin_port_init(struct twin_port *port);
void twin_port_abort(struct twin_port *port);

/* Per instance. */
void twin_attach(struct twin_port *port, unsigned side);
struct pt_link_port;
void pt_link_attach(struct pt_link_port *port, unsigned side);   /* 2-4 linked instances (pt_link_port.h) */
void twin_detach(void);          /* emulate an unplugged cable */

/* Link transcripts (phone rooms): capture on the host's linked instances, replay on the console. */
void twin_tx_capture(void *buf, size_t size);       /* NULL: stop; else records of following boundaries */
size_t twin_tx_captured(int *overflow);
void twin_replay_attach(unsigned side, unsigned nsides);
int twin_tx_feed(const void *data, size_t len);
size_t twin_tx_pending(int *err, uint64_t *records);
size_t twin_link_state(void *buf, size_t size);     /* buf NULL: size needed */
bool twin_link_state_set(const void *buf, size_t size);
bool twin_active(void);
unsigned twin_side(void);

/* Hooks used by serial.c. */
bool twin_start_transfer(uint16_t siocnt);  /* parent wrote SIOCNT.start */
uint32_t twin_next_event(void);
bool twin_update(unsigned cycles);          /* true: raise serial IRQ */
uint64_t twin_now(void);

/* Wireless Adapter method (hooks used by libretro.c / savestate.c). */
bool twin_rfu_active(void);                 /* attached with the RFU method */
bool twin_rfu_send(uint16_t client_id, const void *buf, size_t len);
void twin_rfu_set_session(int on);          /* replica: method agreed for the next attach */
bool twin_rfu_in_state(void);               /* a twin state must carry the adapter state */
extern int twin_saving;                     /* set around retro_gpsp_twin_save */

#endif
