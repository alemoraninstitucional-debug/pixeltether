/* gameplaySP
 *
 * Generic GBA Multi-Play (16-bit link cable) emulation over netplay.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License as
 * published by the Free Software Foundation; either version 2 of
 * the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 */

// Unlike serial_proto.c (which fakes game specific protocols), this module
// forwards the real SIOMLT_SEND values of every GBA, so in theory any game
// using the Multi-Play mode can work, at the cost of latency.
//
// The netplay host is always the parent (master) GBA, clients are children.
//
// Protocol ("pipelined lockstep"):
//  - Children report whether they are in Multi-Play mode (STATUS).
//  - Children push the value they will send in the next transfer (VALUE),
//    tagged with the transfer sequence number. They do so a short while
//    after the previous transfer IRQ, so the game had time to write the new
//    SIOMLT_SEND value (as it would on real hardware), and again whenever
//    SIOMLT_SEND changes before the next transfer happens.
//  - When the parent starts a transfer, it waits (polling the network) until
//    it has the VALUE for that sequence from every active child, then
//    broadcasts the result (DONE) with the four SIOMULTI values.
//  - Children apply DONE: update SIOMULTI0-3 and raise the serial IRQ.
//
// The parent only stalls if the network round-trip is longer than the time
// the game leaves between transfers.

#include "common.h"

//#define SERIALLINK_DEBUG 1
#ifdef SERIALLINK_DEBUG
  #define SLNK_LOG(...) printf(__VA_ARGS__)
#else
  #define SLNK_LOG(...)
#endif

#define NET_SERLINK_HEADER   0x474c4e4b   // GLNK

#define PKT_STATUS     1
#define PKT_VALUE      2
#define PKT_DONE       3

#define VALUE_FLAG_INITIAL   0x1    // Child has not been synced yet

#define LINK_MAX_PEERS       4
#define POLL_CYCLES       1024      // Network poll interval (~122us of GBA time)
#define HANDLER_GRACE     2048      // Time given to the game's serial IRQ handler
#define MASTER_TIMEOUT_US 250000    // Max wait for a child before giving up
#define DONE_QUEUE           8
#define FRAME_CYCLES    280896      // GBA cycles per video frame
#define PACE_US          14000      // Spread a frame over this much real time

void netpacket_send(uint16_t client_id, const void *buf, size_t len);
void netpacket_poll_receive(void);
u64 netpacket_time_usec(void);
extern u32 netplay_client_id;

static struct {
  // Master side
  u32 seq;
  struct {
    u8 present;          // Has talked to us
    u8 active;           // Is in Multi-Play mode
    u8 has_value;
    u8 initial;
    u32 vseq;
    u16 value;
  } peer[LINK_MAX_PEERS];

  // Child side
  u32 poll_acc;
  u32 grace;
  u32 next_seq;
  u8 synced;
  u8 active;
  u8 status_sent;        // 0 = never, 1 = sent inactive, 2 = sent active
  u8 value_pending;      // Must (re)send VALUE when grace expires
  u16 last_value_sent;
  u8 value_sent_valid;

  struct {
    u32 seq;
    u16 v[4];
  } doneq[DONE_QUEUE];
  u8 dq_head, dq_count;

  // Real-time pacing (children only)
  u64 frame_start_us;
  u32 frame_cycles;
} lnk;

static bool in_multi_mode(void) {
  u16 rcnt = read_ioreg(REG_RCNT);
  u16 siocnt = read_ioreg(REG_SIOCNT);
  return !(rcnt & 0x8000) && (siocnt & 0x3000) == 0x2000;
}

static void send_pkt(u16 dest, u32 type, u32 flags, u16 value, u32 seq,
                     const u16 *v4) {
  u32 pkt[5];
  size_t len = 3 * sizeof(u32);
  pkt[0] = netorder32(NET_SERLINK_HEADER);
  pkt[1] = netorder32((type << 24) | ((flags & 0xFF) << 16) | value);
  pkt[2] = netorder32(seq);
  if (v4) {
    pkt[3] = netorder32(((u32)v4[0] << 16) | v4[1]);
    pkt[4] = netorder32(((u32)v4[2] << 16) | v4[3]);
    len = sizeof(pkt);
  }
  netpacket_send(dest, pkt, len);
}

void seriallink_reset(void) {
  SLNK_LOG("seriallink: reset\n");
  memset(&lnk, 0, sizeof(lnk));
}

void seriallink_peer_gone(u16 client_id) {
  if (client_id < LINK_MAX_PEERS)
    memset(&lnk.peer[client_id], 0, sizeof(lnk.peer[client_id]));
}

void seriallink_net_receive(const void *buf, size_t len, uint16_t client_id) {
  const u32 *p = (const u32*)buf;
  u32 hdr, type, flags, seq;
  u16 value;

  if (len < 3 * sizeof(u32) || netorder32(p[0]) != NET_SERLINK_HEADER)
    return;

  hdr = netorder32(p[1]);
  type = hdr >> 24;
  flags = (hdr >> 16) & 0xFF;
  value = hdr & 0xFFFF;
  seq = netorder32(p[2]);

  if (!netplay_client_id) {
    // We are the parent: messages from children.
    if (client_id == 0 || client_id >= LINK_MAX_PEERS)
      return;
    lnk.peer[client_id].present = 1;
    switch (type) {
    case PKT_STATUS:
      lnk.peer[client_id].active = value ? 1 : 0;
      if (!value)
        lnk.peer[client_id].has_value = 0;
      break;
    case PKT_VALUE:
      lnk.peer[client_id].active = 1;
      lnk.peer[client_id].has_value = 1;
      lnk.peer[client_id].initial = (flags & VALUE_FLAG_INITIAL) ? 1 : 0;
      lnk.peer[client_id].vseq = seq;
      lnk.peer[client_id].value = value;
      SLNK_LOG("seriallink: M got value %04x seq %u from %u\n", value, seq, client_id);
      break;
    };
  } else {
    // We are a child: only listen to the parent.
    if (client_id != 0)
      return;
    if (type == PKT_DONE && len >= 5 * sizeof(u32) && lnk.dq_count < DONE_QUEUE) {
      u32 slot = (lnk.dq_head + lnk.dq_count) % DONE_QUEUE;
      u32 a = netorder32(p[3]), b = netorder32(p[4]);
      lnk.doneq[slot].seq = seq;
      lnk.doneq[slot].v[0] = a >> 16;
      lnk.doneq[slot].v[1] = a & 0xFFFF;
      lnk.doneq[slot].v[2] = b >> 16;
      lnk.doneq[slot].v[3] = b & 0xFFFF;
      lnk.dq_count++;
    }
  }
}

static bool peer_ready(u32 i) {
  if (!lnk.peer[i].active)
    return true;     // Not plugged in (from the game's point of view).
  return lnk.peer[i].has_value &&
         (lnk.peer[i].initial || lnk.peer[i].vseq == lnk.seq);
}

// Parent starts a transfer: gather all values, publish them.
void seriallink_master_send(void) {
  u16 v[4] = { read_ioreg(REG_SIOMLT_SEND), 0xFFFF, 0xFFFF, 0xFFFF };
  u64 start = netpacket_time_usec();
  u32 i;

  for (;;) {
    bool ready = true;
    netpacket_poll_receive();
    for (i = 1; i < LINK_MAX_PEERS; i++)
      ready = ready && peer_ready(i);
    if (ready)
      break;
    if (netpacket_time_usec() - start > MASTER_TIMEOUT_US) {
      SLNK_LOG("seriallink: M timeout on seq %u\n", lnk.seq);
      break;
    }
  }

  for (i = 1; i < LINK_MAX_PEERS; i++) {
    if (lnk.peer[i].active && lnk.peer[i].has_value) {
      v[i] = lnk.peer[i].value;
      lnk.peer[i].has_value = 0;
      lnk.peer[i].initial = 0;
    }
  }

  write_ioreg(REG_SIOMULTI0, v[0]);
  write_ioreg(REG_SIOMULTI1, v[1]);
  write_ioreg(REG_SIOMULTI2, v[2]);
  write_ioreg(REG_SIOMULTI3, v[3]);

  SLNK_LOG("seriallink: M done seq %u: %04x %04x %04x %04x\n",
           lnk.seq, v[0], v[1], v[2], v[3]);
  send_pkt(RETRO_NETPACKET_BROADCAST, PKT_DONE, 0, 0, lnk.seq, v);
  lnk.seq++;
}

// Child side periodic update. Returns true if a serial IRQ must be raised.
bool seriallink_update(unsigned cycles) {
  bool irq = false;
  bool active;

  if (!netplay_client_id)
    return false;   // Parent is driven by SIOCNT writes.

  lnk.frame_cycles += cycles;
  lnk.poll_acc += cycles;
  if (lnk.poll_acc >= POLL_CYCLES) {
    lnk.poll_acc = 0;
    netpacket_poll_receive();

    // Pace emulation to real time while linked. Otherwise the frame would be
    // emulated in a couple of ms and we would sleep (vsync) for the rest of
    // the frame, unable to answer the parent, stalling it.
    if (lnk.active && lnk.frame_start_us) {
      u64 target = lnk.frame_start_us +
        (u64)MIN(lnk.frame_cycles, FRAME_CYCLES) * PACE_US / FRAME_CYCLES;
      while (!lnk.dq_count && netpacket_time_usec() < target)
        netpacket_poll_receive();
    }
  }

  active = in_multi_mode();
  if (active != (lnk.status_sent == 2)) {
    send_pkt(0, PKT_STATUS, 0, active ? 1 : 0, 0, NULL);
    lnk.status_sent = active ? 2 : 1;
    lnk.value_pending = active;
    lnk.value_sent_valid = 0;
    lnk.grace = HANDLER_GRACE;   // Report the initial value right away.
  }
  lnk.active = active;

  if (lnk.dq_count) {
    // Apply a finished transfer (one at a time, leaving time to the handler).
    if (!lnk.synced || lnk.grace >= HANDLER_GRACE) {
      u32 s = lnk.dq_head;
      lnk.dq_head = (lnk.dq_head + 1) % DONE_QUEUE;
      lnk.dq_count--;
      lnk.next_seq = lnk.doneq[s].seq + 1;
      lnk.synced = 1;
      lnk.grace = 0;
      lnk.value_pending = 1;
      lnk.value_sent_valid = 0;

      if (active) {
        u16 siocnt = read_ioreg(REG_SIOCNT);
        serial_diag_xfer();
        write_ioreg(REG_SIOMULTI0, lnk.doneq[s].v[0]);
        write_ioreg(REG_SIOMULTI1, lnk.doneq[s].v[1]);
        write_ioreg(REG_SIOMULTI2, lnk.doneq[s].v[2]);
        write_ioreg(REG_SIOMULTI3, lnk.doneq[s].v[3]);
        write_ioreg(REG_SIOCNT, siocnt & ~0x80);   // Transfer finished
        irq = (siocnt & 0x4000) != 0;
        SLNK_LOG("seriallink: C applied seq %u\n", lnk.doneq[s].seq);
      }
      return irq;
    }
  }

  if (lnk.grace < HANDLER_GRACE)
    lnk.grace += cycles;

  if (active && lnk.grace >= HANDLER_GRACE) {
    u16 cur = read_ioreg(REG_SIOMLT_SEND);
    if (lnk.value_pending || !lnk.value_sent_valid || cur != lnk.last_value_sent) {
      send_pkt(0, PKT_VALUE, lnk.synced ? 0 : VALUE_FLAG_INITIAL, cur,
               lnk.next_seq, NULL);
      lnk.last_value_sent = cur;
      lnk.value_sent_valid = 1;
      lnk.value_pending = 0;
    }
  }

  return false;
}

// Called at the start of every emulated frame.
void seriallink_frame_begin(void) {
  lnk.frame_start_us = netpacket_time_usec();
  lnk.frame_cycles = 0;
}

// Children need to be woken up regularly to poll the network.
u32 seriallink_next_event(void) {
  if (netplay_client_id)
    return POLL_CYCLES;
  return ~0U;
}
