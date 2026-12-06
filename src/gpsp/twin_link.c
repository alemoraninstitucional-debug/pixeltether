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

static void boundary(void)
{
  struct twin_slot mine, theirs;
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
