#include <time.h>
#include <stdio.h>
#include <stdlib.h>
/* PixelTether twin link. See twin_link.h for the design notes.
 *
 * Transfer rule (identical on every copy of the pair):
 *   - The parent (side 0) writes SIOCNT.start at twin cycle t. The value of
 *     SIOMLT_SEND is latched then; the start bit stays set.
 *   - At the end of that slice (boundary b) both sides publish their slot.
 *     The child contributes the SIOMLT_SEND it holds at b, or 0xFFFF when it
 *     is not in Multi-Play mode (cable unplugged from the game's view).
 *   - Both sides complete the transfer at max(t + duration, b): SIOMULTI0-3
 *     are written, the start/busy bit is cleared and the serial IRQ raised
 *     if enabled. The child shows the busy bit from b until completion.
 * Slices are one scanline long while either side is in Multi-Play mode and
 * sixteen scanlines otherwise; the choice is made from the exchanged slots,
 * so both sides always agree on where the next boundary is. */
#define _GNU_SOURCE
#include "common.h"
#include "twin_link.h"
#include "pt_link_port.h"

#if defined(__linux__)
#include <linux/futex.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <time.h>
#define TWIN_HAVE_FUTEX 1
#endif

#define TWIN_SPINS 1000000u          /* upper bound; the real limit is time */
#define TWIN_SPIN_NS_DEFAULT 20000u   /* 20 us before sleeping on the futex */

static uint64_t mono_ns(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
}

/* PIXELTETHER_SPIN_US overrides the spin budget (benchmarks only). */
static uint64_t twin_spin_ns(void)
{
  static uint64_t v;
  if (!v) {
    const char *e = getenv("PIXELTETHER_SPIN_US");
    unsigned long us = (e && *e) ? strtoul(e, NULL, 10) : 0;
    /* Below ~5 us the thread falls into futex sleeps every slice and CPU
     * use goes UP (bench-spin.log: 1 us = 10x the CPU of 20 us). */
    v = us ? (uint64_t)(us < 5 ? 5 : us) * 1000u : TWIN_SPIN_NS_DEFAULT;
  }
  return v;
}

extern u32 netplay_client_id, netplay_num_clients;
uint16_t serial_mul_siocnt(void);

static const uint32_t twin_rate_cycles[4] = { 31457, 7864, 5242, 2621 };

static struct {
  struct twin_port *port;
  unsigned side;
  bool on;
  uint64_t now, next_b;
  uint32_t k;
  bool pend;
  uint64_t pend_at;
  uint16_t pend_send;
  uint32_t pend_dur;
  bool cpl;
  uint64_t cpl_at;
  uint16_t v[4];
  bool rfu;                 /* Wireless Adapter method */
  struct pt_link_port *host;  /* linked instances in one host process (2-4 sides), else NULL */
  bool replay;              /* console of a phone room: outcomes come from the host's transcript */
  unsigned nsides;          /* GBAs on the cable (host / replay modes) */
  uint32_t oblen;           /* outgoing RFU packets not handed over yet */
  uint8_t ob[TWIN_MBOX * 4];
} tw;

int twin_saving;
static int twin_rfu_session;

static inline void cpu_relax(void)
{
#if defined(__aarch64__) || defined(__arm__)
  __asm__ __volatile__("yield" ::: "memory");
#elif defined(__x86_64__) || defined(__i386__)
  __asm__ __volatile__("pause" ::: "memory");
#endif
}

static void futex_wake_all(volatile uint32_t *addr)
{
#ifdef TWIN_HAVE_FUTEX
  syscall(SYS_futex, (uint32_t *)addr, FUTEX_WAKE_PRIVATE, 0x7fffffff, NULL, NULL, 0);
#else
  (void)addr;
#endif
}

static void futex_sleep(volatile uint32_t *addr, uint32_t expected)
{
#ifdef TWIN_HAVE_FUTEX
  struct timespec ts = { 0, 50 * 1000 * 1000 };   /* re-check abort regularly */
  syscall(SYS_futex, (uint32_t *)addr, FUTEX_WAIT_PRIVATE, expected, &ts, NULL, 0);
#else
  (void)addr; (void)expected;
  sched_yield();
#endif
}

void twin_port_init(struct twin_port *port)
{
  memset(port, 0, sizeof(*port));
  port->magic = TWIN_PORT_MAGIC;
  port->version = TWIN_PORT_VERSION;
}

void twin_port_abort(struct twin_port *port)
{
  __atomic_store_n(&port->abort, 1, __ATOMIC_SEQ_CST);
  futex_wake_all(&port->seq[0]);
  futex_wake_all(&port->seq[1]);
}

static inline bool reached(uint32_t seq, uint32_t want)
{
  return (int32_t)(seq - want) >= 0;
}

/* Publish our slot for boundary k and obtain the peer's. False on abort. */
static bool exchange(const struct twin_slot *mine, struct twin_slot *theirs)
{
  struct twin_port *p = tw.port;
  const unsigned s = tw.side, o = s ^ 1;
  const uint32_t want = mine->k + 1;
  unsigned spin = 0;
  uint64_t spin_deadline = 0;

  p->slot[s][mine->k & 1] = *mine;
  __atomic_store_n(&p->seq[s], want, __ATOMIC_SEQ_CST);
  if (__atomic_load_n(&p->waiting[o], __ATOMIC_SEQ_CST))
    futex_wake_all(&p->seq[s]);

  for (;;) {
    uint32_t cur = __atomic_load_n(&p->seq[o], __ATOMIC_ACQUIRE);
    if (reached(cur, want))
      break;
    if (__atomic_load_n(&p->abort, __ATOMIC_ACQUIRE))
      return false;
    /* Spin briefly (the other GBA is usually microseconds away), then
     * sleep: time-bounded, because a pause/yield costs ~1 cycle on some
     * CPUs and >100 on others. */
    if (spin < TWIN_SPINS) {
      spin++;
      cpu_relax();
      if ((spin & 31) == 0) {
        if (!spin_deadline)
          spin_deadline = mono_ns() + twin_spin_ns();
        else if (mono_ns() >= spin_deadline)
          spin = TWIN_SPINS;
      }
      continue;
    }
    __atomic_store_n(&p->waiting[s], 1, __ATOMIC_SEQ_CST);
    cur = __atomic_load_n(&p->seq[o], __ATOMIC_SEQ_CST);
    if (!reached(cur, want) && !__atomic_load_n(&p->abort, __ATOMIC_SEQ_CST)) {
      futex_sleep(&p->seq[o], cur);
      if (!s) p->sleeps++;
    }
    __atomic_store_n(&p->waiting[s], 0, __ATOMIC_SEQ_CST);
  }
  if (!s) {
    p->exchanges++;
    if (spin < TWIN_SPINS) p->spin_hits++;
  }
  *theirs = p->slot[o][mine->k & 1];
  return true;
}

static bool in_multi_mode(void)
{
  u16 rcnt = read_ioreg(REG_RCNT);
  u16 siocnt = read_ioreg(REG_SIOCNT);
  return !(rcnt & 0x8000) && (siocnt & 0x3000) == 0x2000;
}

static void refresh_id_bits(void)
{
  if (in_multi_mode())
    write_ioreg(REG_SIOCNT, (read_ioreg(REG_SIOCNT) & 0xFF83) | serial_mul_siocnt());
}

/* Developer aid: PIXELTETHER_TRACE_DIR=<dir> logs the first boundaries. */
static FILE *tw_trace;
static unsigned tw_trace_n;
void twin_attach(struct twin_port *port, unsigned side)
{
  if (tw_trace) { fclose(tw_trace); tw_trace = NULL; }
  {
    const char *dir = getenv("PIXELTETHER_TRACE_DIR");
    if (dir) {
      char path[512];
      snprintf(path, sizeof(path), "%s/side%u_%p.log", dir, side & 1, (void *)&tw);
      tw_trace = fopen(path, "w");
      tw_trace_n = 0;
      if (tw_trace) {
        extern u32 rom_cache_watermark;
        fprintf(tw_trace, "ATTACH side=%u dynarec=%d pc=%08x cpsr=%08x wm=%u\n", side & 1,
                dynarec_enable, reg[REG_PC], reg[REG_CPSR], rom_cache_watermark);
      }
    }
  }
  memset(&tw, 0, sizeof(tw));
  tw.port = port;
  tw.side = side & 1;
  tw.on = true;
  tw.next_b = TWIN_SLICE_IDLE;
  netplay_client_id = tw.side;
  netplay_num_clients = 1;
  if (port->rfu) {
    /* Wireless Adapter: the adapter state came with the twin state (every
     * copy restored the same one); the serial port is left as it is. */
    tw.rfu = true;
    serial_mode = SERIAL_MODE_RFU;
    return;
  }
  serial_mode = SERIAL_MODE_SERIAL_TWIN;
  serial_set_irq_cycles(0);
  write_ioreg(REG_SIOCNT, read_ioreg(REG_SIOCNT) & ~0x80);
  refresh_id_bits();
}

bool twin_rfu_active(void) { return tw.on && tw.rfu; }

void twin_rfu_set_session(int on) { twin_rfu_session = on; }

bool twin_rfu_in_state(void)
{
  return twin_saving && (tw.on ? tw.rfu : twin_rfu_session != 0);
}

/* An adapter packet (rfu.c -> netpacket_send) while attached with the RFU
 * method: queued, handed over at the next boundary. A full queue drops the
 * packet, the same way on every copy (radio loss; the game retries). */
bool twin_rfu_send(uint16_t client_id, const void *buf, size_t len)
{
  if (!tw.on || !tw.rfu)
    return false;
  if (len > 1024 || tw.oblen + 4 + len > sizeof(tw.ob))
    return true;
  tw.ob[tw.oblen++] = (uint8_t)len;
  tw.ob[tw.oblen++] = (uint8_t)(len >> 8);
  tw.ob[tw.oblen++] = (uint8_t)client_id;
  tw.ob[tw.oblen++] = (uint8_t)(client_id >> 8);
  memcpy(&tw.ob[tw.oblen], buf, len);
  tw.oblen += (uint32_t)len;
  return true;
}

/* Whole records that fit in one mailbox go now; the rest waits. */
static void rfu_fill_mbox(struct twin_mbox *mb)
{
  uint32_t n = 0;
  while (n + 4 <= tw.oblen) {
    uint32_t rec = 4u + (tw.ob[n] | (tw.ob[n + 1] << 8));
    if (n + rec > TWIN_MBOX)
      break;
    n += rec;
  }
  memcpy(mb->data, tw.ob, n);
  mb->len = n;
  memmove(tw.ob, tw.ob + n, tw.oblen - n);
  tw.oblen -= n;
}

static void rfu_deliver(const struct twin_mbox *mb, unsigned from)
{
  uint32_t n = 0, len = mb->len > TWIN_MBOX ? 0 : mb->len;
  while (n + 4 <= len) {
    uint32_t plen = mb->data[n] | (mb->data[n + 1] << 8);
    uint16_t dest = (uint16_t)(mb->data[n + 2] | (mb->data[n + 3] << 8));
    if (n + 4 + plen > len)
      break;
    if (dest == 0xFFFF || dest == tw.side)
      rfu_net_receive(&mb->data[n + 4], plen, (uint16_t)from);
    n += 4 + plen;
  }
}

/* The other GBA is gone: behave like a cable that was just pulled out. A
 * transfer in flight finishes with 0xFFFF from the missing side so the game
 * sees a normal disconnection instead of a hung SIOCNT. */
void twin_detach(void)
{
  if (!tw.on)
    return;
  if (tw.rfu) {
    /* Out of range: the adapter keeps working, the other one is gone. */
    const unsigned other = tw.side ^ 1;
    memset(&tw, 0, sizeof(tw));
    twin_rfu_session = 0;
    netplay_client_id = 0;
    netplay_num_clients = 0;
    rfu_peer_gone(other);
    return;
  }
  const bool busy = tw.pend || tw.cpl;
  const u16 own = tw.pend ? tw.pend_send : read_ioreg(REG_SIOMLT_SEND);
  memset(&tw, 0, sizeof(tw));
  serial_mode = SERIAL_MODE_SERIAL_GENERIC;
  netplay_client_id = 0;
  netplay_num_clients = 0;
  seriallink_reset();
  refresh_id_bits();
  if (busy && in_multi_mode()) {
    write_ioreg(REG_SIOMULTI0, own);
    write_ioreg(REG_SIOMULTI1, 0xFFFF);
    write_ioreg(REG_SIOMULTI2, 0xFFFF);
    write_ioreg(REG_SIOMULTI3, 0xFFFF);
    write_ioreg(REG_SIOCNT, read_ioreg(REG_SIOCNT) | 0x80);
    serial_set_irq_cycles(64);   /* serial.c clears the bit and raises IRQ */
  }
}

bool twin_active(void) { return tw.on; }
unsigned twin_side(void) { return tw.side; }
uint64_t twin_now(void) { return tw.now; }

bool twin_start_transfer(uint16_t siocnt)
{
  if (!tw.on || tw.side != 0 || tw.pend || tw.cpl)
    return false;
  tw.pend = true;
  tw.pend_at = tw.now;
  if (tw_trace)
    fprintf(tw_trace, "START now=%llu pc=%08x\n", (unsigned long long)tw.now, reg[REG_PC]);
  tw.pend_send = read_ioreg(REG_SIOMLT_SEND);
  /* Two units of transfer time, also with 3-4 GBAs. Field (Four Swords, 3 players, phone room recording replayed on
   * a PC): with 3 units the parent never joined its own lobby (0 of 1706 packets) and every player lost its place;
   * up to 2.75 units it joined (1939 of 3668). The game runs on real 4-GBA cables, so the real transfer cannot grow
   * by a whole unit per GBA the way this model did; 2 units is what 2-player games have always used here. */
  tw.pend_dur = twin_rate_cycles[siocnt & 3] * 2;
  return true;
}

uint32_t twin_next_event(void)
{
  if (!tw.on)
    return ~0U;
  uint64_t t = tw.next_b;
  if (tw.cpl && tw.cpl_at < t)
    t = tw.cpl_at;
  if (t <= tw.now)
    return 1;
  t -= tw.now;
  return t > 0x7FFFFFFF ? 0x7FFFFFFF : (uint32_t)t;
}

static void host_boundary(void);
static void replay_boundary(void);

static void boundary(void)
{
  struct twin_slot mine, theirs;
  if (tw.host) {
    host_boundary();
    return;
  }
  if (tw.replay) {
    replay_boundary();
    return;
  }
  memset(&mine, 0, sizeof(mine));
  mine.k = tw.k;
  mine.multi = tw.rfu ? 0 : in_multi_mode();
  if (tw.rfu) {
    /* "multi" = adapter in use: short slices keep the radio latency low. */
    rfu_fill_mbox(&tw.port->mbox[tw.side][tw.k & 1]);
    mine.multi = rfu_active() || tw.oblen || tw.port->mbox[tw.side][tw.k & 1].len;
    mine.send = 0xFFFF;
  } else if (tw.side == 0 && tw.pend) {
    mine.start = 1;
    mine.send = tw.pend_send;
    mine.start_at = tw.pend_at;
    mine.duration = tw.pend_dur;
  } else {
    mine.send = read_ioreg(REG_SIOMLT_SEND);
  }

  if (!exchange(&mine, &theirs)) {
    twin_detach();
    return;
  }
  if (tw_trace && tw_trace_n++ < 20000)
    fprintf(tw_trace, "k=%u now=%llu nb=%llu pc=%08x ticks=%u ex=%d m=%u/%u s=%04x/%04x st=%u/%u at=%llu\n",
            mine.k, (unsigned long long)tw.now, (unsigned long long)tw.next_b, reg[REG_PC],
            (unsigned)cpu_ticks, (int)execute_cycles, mine.multi, theirs.multi, mine.send, theirs.send,
            mine.start, theirs.start, (unsigned long long)(mine.start ? mine.start_at : theirs.start_at));

  const struct twin_slot *P = tw.side ? &theirs : &mine;
  const struct twin_slot *C = tw.side ? &mine : &theirs;
  const uint64_t bt = tw.next_b;

  if (tw.rfu) {
    /* The peer cannot reuse this mailbox before we publish boundary k + 1. */
    rfu_deliver(&tw.port->mbox[tw.side ^ 1][mine.k & 1], tw.side ^ 1);
    if (!tw.on)
      return;
  } else if (P->start) {
    uint64_t done = P->start_at + P->duration;
    if (done < bt)
      done = bt;
    const bool child_in = C->multi != 0;
    if (tw.side == 0 || child_in) {
      tw.cpl = true;
      tw.cpl_at = done;
      tw.v[0] = P->send;
      tw.v[1] = child_in ? C->send : 0xFFFF;
      tw.v[2] = 0xFFFF;
      tw.v[3] = 0xFFFF;
    }
    if (tw.side == 0)
      tw.pend = false;
    else if (child_in)
      write_ioreg(REG_SIOCNT, read_ioreg(REG_SIOCNT) | 0x80);
  }

  tw.k++;
  tw.next_b += (P->multi || C->multi) ? TWIN_SLICE_ACTIVE : TWIN_SLICE_IDLE;
}


/* ---- link transcripts ------------------------------------------------------------------------------
 * A phone room runs every player's GBA on the phone (linked instances, host_boundary) and each console
 * runs its own GBA again, locally. The console's cable outcomes come from its slot's transcript: one
 * record per boundary, captured on the phone, replayed on the console at the same boundary (same twin
 * cycle), so both copies of that GBA see the same SIOCNT / SIOMULTI values at the same instants.
 *
 * Record (little endian):
 *   0x80 | (n-1) << 2 | f   n (1..32) plain boundaries with flags f (bits 0-1 below)
 *   f (bit 7 clear)          one boundary, bits:
 *     0  next slice is short (some GBA in Multi-Play)
 *     1  this GBA was in Multi-Play at the boundary (verified by the replay)
 *     2  transfer completion scheduled: u32 delta (completion - boundary), u16 v[4] (SIOMULTI0-3)
 *     3  this GBA's started transfer was consumed (parent only; verified)
 *     4  unplugged: this GBA left the room or the session ended
 */
enum { TX_ACTIVE = 1, TX_MULTI = 2, TX_CPL = 4, TX_START = 8, TX_GONE = 16 };
#define TX_RING (1u << 16)

static struct {
  uint8_t *cap;               /* capture buffer set by the host (NULL: not capturing) */
  size_t cap_len, cap_size;
  int cap_ovf;
  long run_at;                /* offset of the last run byte, -1: none */
  uint8_t ring[TX_RING];      /* replay feed */
  uint32_t head, tail;        /* head - tail = bytes pending */
  unsigned run_left, run_f;
  int err;                    /* 1 starved, 2 mismatch, 3 bad record, 4 feed overflow */
  uint64_t records;
} tx;

static void tx_put(unsigned f, uint32_t delta, const uint16_t *v)
{
  if (!tx.cap)
    return;
  if (!(f & ~3u)) {
    if (tx.run_at >= 0 && (size_t)tx.run_at == tx.cap_len - 1) {
      uint8_t *b = &tx.cap[tx.run_at];
      if ((*b & 3u) == f && ((*b >> 2) & 31u) < 31u) {
        *b += 4;
        return;
      }
    }
    if (tx.cap_len + 1 > tx.cap_size) { tx.cap_ovf = 1; return; }
    tx.run_at = (long)tx.cap_len;
    tx.cap[tx.cap_len++] = (uint8_t)(0x80u | f);
    return;
  }
  const size_t need = 1 + ((f & TX_CPL) ? 12 : 0);
  if (tx.cap_len + need > tx.cap_size) { tx.cap_ovf = 1; return; }
  uint8_t *o = &tx.cap[tx.cap_len];
  *o++ = (uint8_t)f;
  if (f & TX_CPL) {
    for (unsigned i = 0; i < 4; i++) *o++ = (uint8_t)(delta >> (8 * i));
    for (unsigned c = 0; c < 4; c++) { *o++ = (uint8_t)v[c]; *o++ = (uint8_t)(v[c] >> 8); }
  }
  tx.cap_len += need;
  tx.run_at = -1;
}

void twin_tx_capture(void *buf, size_t size)
{
  tx.cap = (uint8_t *)buf;
  tx.cap_size = buf ? size : 0;
  tx.cap_len = 0;
  tx.cap_ovf = 0;
  tx.run_at = -1;
}

size_t twin_tx_captured(int *overflow)
{
  if (overflow) *overflow = tx.cap_ovf;
  return tx.cap_len;
}

static inline uint8_t rx_byte(void) { return tx.ring[tx.tail++ & (TX_RING - 1)]; }

int twin_tx_feed(const void *data, size_t len)
{
  const uint8_t *d = (const uint8_t *)data;
  if (len > TX_RING - (tx.head - tx.tail)) { tx.err = 4; return -1; }
  for (size_t i = 0; i < len; i++)
    tx.ring[tx.head++ & (TX_RING - 1)] = d[i];
  return 0;
}

/* pending bytes (+ boundaries of a started run); err: see tx.err */
size_t twin_tx_pending(int *err, uint64_t *records)
{
  if (err) *err = tx.err;
  if (records) *records = tx.records;
  return (size_t)(tx.head - tx.tail) + tx.run_left;
}

/* next record; false when the feed has none */
static bool rx_next(unsigned *f, uint32_t *delta, uint16_t *v)
{
  if (tx.run_left) {
    tx.run_left--;
    *f = tx.run_f;
    return true;
  }
  if (tx.head == tx.tail)
    return false;
  const uint8_t b = tx.ring[tx.tail & (TX_RING - 1)];
  if (b & 0x80) {
    tx.tail++;
    tx.run_f = b & 3u;
    tx.run_left = (b >> 2) & 31u;
    *f = tx.run_f;
    return true;
  }
  const uint32_t need = 1 + ((b & TX_CPL) ? 12 : 0);
  if (tx.head - tx.tail < need)
    return false;
  if (b & ~31u) { tx.err = 3; return false; }
  tx.tail++;
  *f = b;
  if (b & TX_CPL) {
    uint32_t d = 0;
    for (unsigned i = 0; i < 4; i++) d |= (uint32_t)rx_byte() << (8 * i);
    *delta = d;
    for (unsigned c = 0; c < 4; c++) { uint16_t lo = rx_byte(); v[c] = lo | (uint16_t)(rx_byte() << 8); }
  }
  return true;
}

static void replay_boundary(void)
{
  unsigned f = 0;
  uint32_t delta = 0;
  uint16_t v[4] = { 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF };
  const bool own_multi = in_multi_mode();
  if (!rx_next(&f, &delta, v)) {
    if (!tx.err) tx.err = 1;          /* starved: transcript out of step (the host gates whole frames) */
    twin_detach();
    return;
  }
  tx.records++;
  if (f & TX_GONE) {
    twin_detach();
    return;
  }
  if (!!(f & TX_MULTI) != own_multi || (tw.side == 0 && !!(f & TX_START) != tw.pend))
    tx.err = 2;                       /* diverged: the host resynchronizes this GBA */
  const uint64_t bt = tw.next_b;
  if (f & TX_CPL) {
    tw.cpl = true;
    tw.cpl_at = bt + delta;
    memcpy(tw.v, v, sizeof(tw.v));
    if (tw.side != 0)
      write_ioreg(REG_SIOCNT, read_ioreg(REG_SIOCNT) | 0x80);
  }
  if (f & TX_START)
    tw.pend = false;
  tw.k++;
  tw.next_b += (f & TX_ACTIVE) ? TWIN_SLICE_ACTIVE : TWIN_SLICE_IDLE;
}

/* Console side of a phone room: this GBA is player `side` of `nsides`; call at the frame where the host
 * attached its instance (same machine state, same frame). Clears the feed. */
void twin_replay_attach(unsigned side, unsigned nsides)
{
  if (nsides < 1 || nsides > PT_LINK_MAX_SIDES || side >= nsides)
    return;
  memset(&tw, 0, sizeof(tw));
  tx.head = tx.tail = 0;
  tx.run_left = 0;
  tx.err = 0;
  tx.records = 0;
  if (nsides == 1)
    return;                 /* alone in the room: an unconnected cable, no link (as the host instance, never attached) */
  tw.replay = true;
  tw.nsides = nsides;
  tw.side = side;
  tw.on = true;
  tw.next_b = TWIN_SLICE_IDLE;
  netplay_client_id = side;
  netplay_num_clients = nsides - 1;
  serial_mode = SERIAL_MODE_SERIAL_TWIN;
  serial_set_irq_cycles(0);
  write_ioreg(REG_SIOCNT, read_ioreg(REG_SIOCNT) & ~0x80);
  refresh_id_bits();
}

/* Link position, carried with a resync (a gpSP savestate does not hold it). */
#define TWIN_LS_MAGIC 0x50544c53u   /* "PTLS" */
struct twin_link_state {
  uint32_t magic, k, side, nsides;
  uint64_t now, next_b, pend_at, cpl_at;
  uint32_t pend_dur, flags;
  uint16_t pend_send, v[4], pad;
};

size_t twin_link_state(void *buf, size_t size)
{
  struct twin_link_state ls;
  if (!buf)
    return sizeof(ls);
  if (size < sizeof(ls))
    return 0;
  memset(&ls, 0, sizeof(ls));
  ls.magic = TWIN_LS_MAGIC;
  ls.k = tw.k; ls.side = tw.side; ls.nsides = tw.nsides;
  ls.now = tw.now; ls.next_b = tw.next_b; ls.pend_at = tw.pend_at; ls.cpl_at = tw.cpl_at;
  ls.pend_dur = tw.pend_dur;
  ls.flags = (tw.on ? 1u : 0) | (tw.pend ? 2u : 0) | (tw.cpl ? 4u : 0);
  ls.pend_send = tw.pend_send;
  memcpy(ls.v, tw.v, sizeof(ls.v));
  memcpy(buf, &ls, sizeof(ls));
  return sizeof(ls);
}

/* Console: continue in replay mode from a host instance's link position. */
bool twin_link_state_set(const void *buf, size_t size)
{
  struct twin_link_state ls;
  if (!buf || size != sizeof(ls))
    return false;
  memcpy(&ls, buf, sizeof(ls));
  if (ls.magic == TWIN_LS_MAGIC && !(ls.flags & 1) && ls.nsides == 0) {
    twin_replay_attach(0, 1);   /* the host instance was never linked (one player alone) */
    return true;
  }
  if (ls.magic != TWIN_LS_MAGIC || !(ls.flags & 1) || ls.nsides < 2 || ls.nsides > PT_LINK_MAX_SIDES ||
      ls.side >= ls.nsides)
    return false;
  /* Preserve REG_SIOCNT across attach (a resync can land while a transfer is in flight with bit 0x80 set;
   * clearing 0x80 here while the host keeps it set would diverge on the very next frame). */
  const u16 saved_siocnt = read_ioreg(REG_SIOCNT);
  twin_replay_attach(ls.side, ls.nsides);
  write_ioreg(REG_SIOCNT, saved_siocnt);
  refresh_id_bits();
  tw.k = ls.k; tw.now = ls.now; tw.next_b = ls.next_b;
  tw.pend = (ls.flags & 2) != 0; tw.pend_at = ls.pend_at; tw.pend_send = ls.pend_send; tw.pend_dur = ls.pend_dur;
  tw.cpl = (ls.flags & 4) != 0; tw.cpl_at = ls.cpl_at;
  memcpy(tw.v, ls.v, sizeof(tw.v));
  return true;
}

/* ---- linked instances in one process (pt_link_port.h) ----------------------------------------------- */
static inline bool host_side_on(const struct pt_link_port *p, unsigned s)
{
  return s < p->nsides && (__atomic_load_n(&p->active, __ATOMIC_ACQUIRE) & (1u << s));
}

static void host_boundary(void)
{
  struct pt_link_port *p = tw.host;
  struct pt_link_slot mine;
  const uint32_t k = tw.k, want = k + 1;
  memset(&mine, 0, sizeof(mine));
  mine.k = k;
  mine.multi = in_multi_mode();
  if (tw.side == 0 && tw.pend) {
    mine.start = 1;
    mine.send = tw.pend_send;
    mine.start_at = tw.pend_at;
    mine.duration = tw.pend_dur;
  } else {
    mine.send = read_ioreg(REG_SIOMLT_SEND);
  }
  p->slot[tw.side][k & 1] = mine;
  __atomic_store_n(&p->seq[tw.side], want, __ATOMIC_RELEASE);
  for (;;) {
    bool all = true;
    for (unsigned s = 0; s < p->nsides; s++)
      if (s != tw.side && host_side_on(p, s) && !reached(__atomic_load_n(&p->seq[s], __ATOMIC_ACQUIRE), want))
        all = false;
    if (all)
      break;
    if (__atomic_load_n(&p->abort, __ATOMIC_ACQUIRE) || !host_side_on(p, tw.side)) {
      tx_put(TX_GONE, 0, NULL);
      twin_detach();                 /* session over, or this player left: unplugged cable */
      return;
    }
    if (p->wait)
      p->wait(p->wait_ctx, tw.side);
    else
      cpu_relax();
  }
  if (tw.side == 0)
    p->boundaries++;

  const uint64_t bt = tw.next_b;
  bool any_multi = mine.multi;
  for (unsigned s = 0; s < p->nsides; s++)
    if (s != tw.side && host_side_on(p, s) && p->slot[s][k & 1].multi)
      any_multi = true;
  const struct pt_link_slot *P = host_side_on(p, 0) ? &p->slot[0][k & 1] : NULL;
  unsigned f = (any_multi ? TX_ACTIVE : 0) | (mine.multi ? TX_MULTI : 0);
  if (P && P->start) {
    uint64_t done = P->start_at + P->duration;
    if (done < bt)
      done = bt;
    if (tw.side == 0 || mine.multi) {
      tw.cpl = true;
      tw.cpl_at = done;
      tw.v[0] = P->send;
      for (unsigned c = 1; c < 4; c++) {
        const struct pt_link_slot *C = &p->slot[c][k & 1];
        tw.v[c] = (host_side_on(p, c) && C->multi) ? C->send : 0xFFFF;
      }
      f |= TX_CPL;
    }
    if (tw.side == 0) {
      tw.pend = false;
      p->transfers++;
      f |= TX_START;
    } else if (mine.multi)
      write_ioreg(REG_SIOCNT, read_ioreg(REG_SIOCNT) | 0x80);
  }
  tx_put(f, (f & TX_CPL) ? (uint32_t)(tw.cpl_at - bt) : 0, tw.v);
  tw.k++;
  tw.next_b += any_multi ? TWIN_SLICE_ACTIVE : TWIN_SLICE_IDLE;
}

void pt_link_attach(struct pt_link_port *port, unsigned side)
{
  if (!port || port->magic != PT_LINK_PORT_MAGIC || port->version != PT_LINK_PORT_VERSION ||
      port->nsides < 2 || port->nsides > PT_LINK_MAX_SIDES || side >= port->nsides)
    return;
  memset(&tw, 0, sizeof(tw));
  tw.host = port;
  tw.nsides = port->nsides;
  tw.side = side;
  tw.on = true;
  tw.next_b = TWIN_SLICE_IDLE;
  netplay_client_id = side;
  netplay_num_clients = port->nsides - 1;
  serial_mode = SERIAL_MODE_SERIAL_TWIN;
  serial_set_irq_cycles(0);
  write_ioreg(REG_SIOCNT, read_ioreg(REG_SIOCNT) & ~0x80);
  refresh_id_bits();
}

static bool complete(void)
{
  tw.cpl = false;
  if (!in_multi_mode())
    return false;
  serial_diag_xfer();
  write_ioreg(REG_SIOMULTI0, tw.v[0]);
  write_ioreg(REG_SIOMULTI1, tw.v[1]);
  write_ioreg(REG_SIOMULTI2, tw.v[2]);
  write_ioreg(REG_SIOMULTI3, tw.v[3]);
  u16 siocnt = read_ioreg(REG_SIOCNT);
  write_ioreg(REG_SIOCNT, siocnt & ~0x80);
  return (siocnt & 0x4000) != 0;
}

bool twin_update(unsigned cycles)
{
  bool irq = false;
  if (!tw.on)
    return false;
  if (tw_trace && tw_trace_n++ < 20000)
    fprintf(tw_trace, "U now=%llu +%u pc=%08x ex=%d vc=%d\n", (unsigned long long)tw.now, cycles,
            reg[REG_PC], (int)execute_cycles, 0);
  tw.now += cycles;
  while (tw.on) {
    const uint64_t tc = tw.cpl ? tw.cpl_at : ~0ULL;
    if (tc <= tw.next_b && tw.now >= tc)
      irq |= complete();
    else if (tw.now >= tw.next_b)
      boundary();
    else
      break;
  }
  return irq;
}
