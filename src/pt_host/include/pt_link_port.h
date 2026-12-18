/* pt_link_port.h: PixelTether "linked instances" extension for libretro cores (ABI shared by pt_host and the
 * cores that implement it; keep src/pt_host/include/pt_link_port.h and src/gpsp/pt_link_port.h identical).
 *
 * Several instances of one core run in ONE host process (each in its own copy of the core library). Their link
 * port (GBA: Multi-Play SIO, 2-4 GBAs) is emulated exactly: every instance stops at "boundaries" on a shared
 * emulated-cycle timeline, publishes a slot, and continues only when every active side has published the same
 * boundary. Every link decision is a pure function of the slots, so the result never depends on host
 * scheduling. While it waits, the instance calls port->wait(): the host runs the other instances meanwhile
 * (pt_host: user-space coroutines on one thread, no kernel round trip per boundary).
 *
 * Core exports (optional; a core without them cannot do linked instances):
 *   void retro_pt_link_attach(struct pt_link_port *port, unsigned side);   side 0 = parent
 *   void retro_pt_link_detach(void);                                       acts like an unplugged cable
 * Attach every instance at its frame boundary, before its first linked retro_run(). */
#ifndef PT_LINK_PORT_H
#define PT_LINK_PORT_H

#include <stdint.h>

#define PT_LINK_PORT_MAGIC   0x50544c50u   /* "PTLP" */
#define PT_LINK_PORT_VERSION 1u
#define PT_LINK_MAX_SIDES    4u

struct pt_link_slot {
  uint32_t k;          /* boundary index */
  uint8_t multi;       /* port in Multi-Play mode */
  uint8_t start;       /* parent only: a transfer started in this slice */
  uint16_t send;       /* parent: SIOMLT_SEND latched at start; child: current SIOMLT_SEND */
  uint64_t start_at;   /* parent only: link cycle of the start */
  uint32_t duration;   /* parent only: transfer duration in cycles */
  uint32_t pad;
};

struct pt_link_port {
  uint32_t magic, version;
  uint32_t nsides;                         /* 2..4 sides in this session */
  volatile uint32_t active;                /* bit s: side s takes part (cleared when a player leaves) */
  volatile uint32_t abort;                 /* session torn down: stop waiting, detach */
  volatile uint32_t seq[PT_LINK_MAX_SIDES];  /* boundaries published by each side */
  struct pt_link_slot slot[PT_LINK_MAX_SIDES][2];   /* [side][k & 1] */
  /* Called by a waiting instance (never NULL when used with pt_host). Must return after the other
   * instances had a chance to run. */
  void (*wait)(void *ctx, unsigned side);
  void *wait_ctx;
  uint64_t boundaries, transfers;          /* statistics, side 0 writes */
};

#endif
