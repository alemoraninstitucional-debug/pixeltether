/* Phone-room link server (PTH1 v2, see pth_proto.h and docs/ARCHITECTURE.md).
 * One thread: poll() over the pairing socket (UDP 47771), the listening socket (TCP 47775) and the consoles,
 * and between network events it advances the linked instances as far as every player's input allows. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include "pt_host.h"
#include "pth_crypto.h"
#include "pth_pair.h"

/* Game traffic on Wi-Fi: DSCP EF (IP_TOS 0xB8) + SO_PRIORITY 6 put the packets in the WMM voice queue (shortest
 * contention, no wait for aggregation) on Linux/Android stations and group owners; the thin-stream options make TCP
 * retransmit a lost packet after one RTO instead of backing off exponentially (Linux RTO_MIN is 200 ms: every loss
 * was a visible freeze). Best effort: an option the kernel refuses changes nothing else. */
#ifndef TCP_THIN_LINEAR_TIMEOUTS
#define TCP_THIN_LINEAR_TIMEOUTS 16
#endif
static void tune_game_socket(int fd)
{
  int one = 1, tos = 0xB8, prio = 6;
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  setsockopt(fd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
  setsockopt(fd, SOL_SOCKET, SO_PRIORITY, &prio, sizeof(prio));
  setsockopt(fd, IPPROTO_TCP, TCP_THIN_LINEAR_TIMEOUTS, &one, sizeof(one));
}

#define MAXC 8                 /* connections (4 players + joiners being refused) */
#define MAXP 8                 /* pairing peers */
#define MAXK 32                /* paired sessions kept (reused by every connection of a console, LRU) */
#define KEY_LIFE (12 * 3600.0) /* a pairing stays valid this long while the room is open */
#define NDRAIN 8               /* refused connections being closed gently (see refuse()) */
#define HRING 64
/* Highest shared delay (frames). 6 = 100 ms: field, an RG353V (rtl8821cs over SDIO) got its data up to 80-90 ms late
 * in bursts whatever its power settings; with the old cap of 4 (67 ms) it lost half of its screen refreshes and the
 * whole room ran at ~42 fps. Every published console core (gpSP 2.0.0+) accepts delays up to 8. */
#define PTH_AUTO_DELAY_MAX 4   /* 0.4.21: back to 4 (field 2026-12-12: 6 kept an RG353V room at 100 ms while its data was <=55 ms late at p95) */
#define UTR 8                  /* transcripts repeated per PTU1 datagram (at most) */
#define UTMAX 512              /* a longer transcript goes by TCP only */
#define ULS_WIN 16             /* merged lockstep frames repeated per PTU_LS_INPUTS datagram */
#define PTH_LS_RING 256        /* per-slot lockstep input ring (frames) */
#define PTH_LS_RESYNC_COOLDOWN 300u   /* minimum frames between resyncs per slot */
#define PTH_LS_MAX_RESYNCS 3u  /* repeated desync failures -> PTH_E_DESYNC */

typedef void (*cap_fn)(void *, size_t);
typedef size_t (*capd_fn)(int *);
typedef uint64_t (*hash_fn)(void);
typedef _Bool (*ovr_fn)(int, int);
typedef void (*hl_fn)(int);
typedef size_t (*ssz_fn)(void);
typedef _Bool (*sv_fn)(void *, size_t);
typedef _Bool (*ld_fn)(const void *, size_t);
typedef size_t (*ls_fn)(void *, size_t);
typedef unsigned (*abi_fn)(void);

enum { C_FREE = 0, C_PRE, C_HELLO, C_LS_WAIT, C_CORE, C_ROM, C_STATE, C_READY, C_PLAY, C_GONE };
enum { LS_RS_IDLE = 0, LS_RS_WAIT_STATE = 1, LS_RS_WAIT_ACK = 2 };

struct conn {
  int fd, st, slot;
  struct pth_chan ch;
  uint8_t *in; size_t in_n, in_cap;
  uint8_t *out; size_t out_n, out_cap;
  char name[32], build[64];
  char sid[17];                /* pairing session of this connection */
  int quiet;                   /* the reason was already reported (refusal) */
  int proto_v2;                /* 1: PTH2 (per-connection server nonce + HKDF subkey); 0: legacy PTH1 */
  uint32_t peer_addr;          /* peer IPv4 address (network byte order) captured at accept() */
  int local_only;              /* 1: authenticated with pth_host_local_key (127.0.0.1 only) */
  int gfd_lo;                  /* 1: PTU1 datagrams arrived on loopback socket h->gfd_lo */
  uint32_t link_abi;
  uint8_t core_sha[32]; uint32_t core_size;
  char core_path[512];
  FILE *up; char up_path[512]; uint32_t up_size, up_got; int up_kind;   /* 1 core, 2 rom */
  uint8_t rom_sha[32]; uint32_t rom_size; char rom_path[512];
  uint8_t *state; uint32_t state_size, state_got;
  double last_rx;
  uint8_t caps;
  double rtt_ms, jitter_ms, last_rtt_ms;
  int rtt_samples;
  /* PTU1 side channel (pth_proto.h): offered after HELLO when the console has PTH_CAP_UDP; used once an authentic
   * datagram came from the console (its address is the source of the last one) */
  uint64_t utok, utx, urx;
  uint8_t ukey[32];
  int uok;
  struct sockaddr_in uaddr;
  uint32_t utf[UTR]; uint16_t utn[UTR]; uint8_t ut[UTR][UTMAX];   /* last transcripts, repeated in each datagram */
  uint32_t ulast; double ulast_t;                                   /* newest transcript sent and when */
  /* lockstep identity & PTU1 merged-input window */
  char ls_sys[32];
  char ls_core[160];
  uint8_t ls_bios_sha[32];
  uint8_t ls_pad_bytes;
  uint8_t ls_abi_id;
  uint32_t ls_opts_ver;
  uint32_t ulsf[ULS_WIN];
  uint8_t uls[ULS_WIN][PTH_MAX_PLAYERS * PTH_LS_MAX_PAD];
};

struct peer {
  int used;
  struct sockaddr_in addr;
  struct pth_pair p;
  double next_tick, born;
  int ask_id, asked, answered, stored;
};

#define LQ 256                 /* explicit local input queue (frames) */
#define ARING 32768            /* local audio ring (stereo frames, power of two) */
#define NPEND 16
#define GBA_FRAME_S (280896.0 / 16777216.0)    /* 59.7275 fps */

/* the server device as one of the players */
struct local {
  int on;                      /* slot reserved */
  int live;                    /* its instance runs in the current game (atomic) */
  int slot;
  int explicit_in;
  char name[32];
  char build[64];
  uint8_t *rom; size_t rom_n; uint8_t rom_sha[32]; char rom_path[512];
  uint8_t *save; size_t save_n;
  uint8_t *state; size_t state_n;
  uint8_t *save_out; size_t save_out_n;       /* battery memory at the end of the last game */
  char core[512];
  uint32_t link_abi;
  uint32_t pad;                               /* atomic: current pad (paced mode) */
  uint32_t q[LQ]; uint32_t qh, qt;            /* explicit mode: qh next frame to hand to the scheduler, qt next accepted */
  double t0;                                  /* paced mode: time of frame `delay` */
  struct { char k[48], v[48]; } pend[NPEND];  /* options set before the core was open */
  unsigned npend;
  struct pth_option *opts;                    /* cached core options for lobby queries before start_game */
  int nopts;                                  /* -1: not probed yet, >=0: cached count */
  uint32_t awr, ard;                          /* audio ring counters (atomic) */
  unsigned rate;
  /* solo controls (pth_host_solo): only while the phone is the last player of the game */
  int solo_ok;                                /* atomic, set by the host thread */
  int ctl_pause, ctl_speed, ctl_reset;        /* atomic requests from the app */
  double pause_since;                         /* host thread: wall time the pause began, 0 = running */
  int cur_speed;                              /* host thread: speed the pacing is based on */
};

struct vslot { uint8_t *buf; size_t cap; unsigned w, h; uint32_t seq, frame; };
struct vframe {
  struct vslot slot[3];
  int prod, cons;
  uint32_t mail;               /* atomic: (slot_idx << 1) | dirty */
  uint32_t seq_gen;
  pthread_mutex_t cons_mu;     /* consumer-only lock; producer never blocks on this */
};

struct lockstep {
  /* 1 when cfg.sys_id is NULL / "" / "any": take system & identity from first seated player, cap 4 */
  int generic;
  /* room identity established by the first seated player */
  int ident_set;
  char core_ident[160];
  uint8_t rom_sha[32];
  uint8_t bios_sha[32];
  uint8_t pad_bytes;
  /* start handshake: P1 uploads core options + state, slots 1..N-1 ack, then PTH_START */
  int starting;
  double start_t;
  uint8_t *opts; uint32_t opts_total, opts_got; int opts_done;
  uint32_t opts_ver;
  uint8_t *st;   uint32_t st_total, st_got, st_frame; int st_done;
  unsigned ack_need_mask, ack_got_mask;
  /* running star relay */
  unsigned active_mask;
  uint32_t goal;
  uint8_t in_pad[PTH_MAX_PLAYERS][PTH_LS_RING][PTH_LS_MAX_PAD];
  uint32_t in_frame[PTH_MAX_PLAYERS][PTH_LS_RING];
  uint32_t in_upto[PTH_MAX_PLAYERS];
  /* hash comparison & coordinated resync */
  int resync_phase;
  uint32_t resync_frame;
  unsigned resync_mask, resync_ack_mask;
  double resync_t;
  uint32_t last_resync_frame[PTH_MAX_PLAYERS];
};

struct pth_host {
  FILE *rec;                    /* link recording of the current game (<cache_dir>/link.rec), see rec_open() */
  uint32_t rec_bytes;
  struct pth_host_cfg c;
  struct local lc;
  int tap[PTH_MAX_PLAYERS];
  struct vframe vf[PTH_MAX_PLAYERS];
  uintptr_t frame_cb;                    /* atomic: void (*)(void *, int) */
  uintptr_t frame_cb_ctx;                /* atomic: void * */
  int16_t aring[ARING * 2];
  pthread_mutex_t amu;
  pthread_cond_t acond;        /* CLOCK_MONOTONIC: wakes audio consumer on push_audio / wake */
  int awaiters, awake;         /* atomic */
  int ufd, lfd, stop, started, start_req, end_req;
  int gfd;                     /* PTU1: UDP on the game port (-1: TCP only) */
  int lfd_lo, gfd_lo;          /* lockstep loopback TCP/UDP on 127.0.0.1 when bind_ip is a Wi-Fi Direct address */
  int closed;                  /* 1 once pth_host_run has exited */
  /* a console comes back while the phone plays alone: the phone's game was saved (lc.state) and the session paused;
   * the next start (as soon as the console is ready, or after REJOIN_WAIT) continues it with the console */
  int rejoin;                  /* 1: a console came back (continue as soon as it is ready); 2: the phone paused to
                                  wait for players (continue when the phone says so: pth_host_start_game) */
  double rejoin_t;
  int pause_req;
  /* solo save / load state request (pth_host_solo_state): done by the host thread between frames */
  pthread_mutex_t st_mu; pthread_cond_t st_cond;
  int st_pending, st_save, st_result; char st_path[512];
  /* who sat where in the last game: a paused game continues with every console on its old cable end (field, 3 GBAs:
   * after a pause the consoles came back in another order, swapped slots 0/1, and each game believed it was the
   * other player: no link) */
  char seat_sid[PTH_MAX_PLAYERS][17], seat_name[PTH_MAX_PLAYERS][32];
  int seats_kept;
  pthread_mutex_t mu;
  struct conn cn[MAXC];
  struct peer pr[MAXP];
  int next_ask_id;
  struct { char sid[17]; uint8_t key[32]; char name[25]; int used, pth2_only, legacy_used, local_only; double t; } keys[MAXK];
  struct { int fd; double until; } drain[NDRAIN];
  /* game */
  unsigned n;                              /* players in the running game */
  int slot_conn[PTH_MAX_PLAYERS];
  void *inst[PTH_MAX_PLAYERS];
  cap_fn fn_cap[PTH_MAX_PLAYERS];
  capd_fn fn_capd[PTH_MAX_PLAYERS];
  hl_fn fn_hl[PTH_MAX_PLAYERS];
  hash_fn fn_hash[PTH_MAX_PLAYERS];
  ssz_fn fn_ssz[PTH_MAX_PLAYERS];
  sv_fn fn_sv[PTH_MAX_PLAYERS];
  ld_fn fn_ld[PTH_MAX_PLAYERS];
  ls_fn fn_ls[PTH_MAX_PLAYERS];
  struct pth_linked *L;
  uint8_t cap[PTH_MAX_PLAYERS][65536 + 4]; /* +4 prefix for zero-copy PTH_TRANSCRIPT frame header */
  uint64_t hh[PTH_MAX_PLAYERS][HRING];     /* host hashes at frames k*hash_every-1 */
  uint32_t hf[PTH_MAX_PLAYERS][HRING];
  int resync[PTH_MAX_PLAYERS];
  unsigned resyncs[PTH_MAX_PLAYERS];
  uint32_t frames[PTH_MAX_PLAYERS];
  double stall_t0[PTH_MAX_PLAYERS];
  double stall_notice_t[PTH_MAX_PLAYERS];
  uint32_t stalls[PTH_MAX_PLAYERS];
  double step_ms_sum, step_ms_max, step_ms_win_max;   /* phone CPU per emulated room frame (all instances) */
  uint32_t step_n, slow_steps;
  double stall_ms[PTH_MAX_PLAYERS];
  int delay, delay_auto;
  int pend_delay;
  uint32_t pend_delay_frame;
  int delay_up_streak, delay_dn_streak;
  uint32_t last_stall_sum;
  int thread_tid;
  char sys_id[32];
  struct lockstep ls;
};

static uint64_t now_us(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (uint64_t)t.tv_sec * 1000000ULL + (uint64_t)(t.tv_nsec / 1000);
}

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static void ev(struct pth_host *h, int e, int slot, int v, const char *fmt, ...)
{
  char b[300] = "";
  if (fmt) { va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof(b), fmt, ap); va_end(ap); }
  if (h->c.event) h->c.event(h->c.ctx, e, slot, v, b);
}
#define LOG(h, ...) ev(h, PTH_EV_LOG, -1, 0, __VA_ARGS__)
/* a reason the user must see (the phone shows PTH_EV_ERROR texts) */
#define SFAIL(h, ...) do { ev(h, PTH_EV_LOG, -1, 0, __VA_ARGS__); ev(h, PTH_EV_ERROR, -1, 0, __VA_ARGS__); } while (0)

/* ---------------------------------------------------------------- output */
static int qraw(struct conn *c, const void *d, size_t n)
{
  if (c->st == C_FREE || c->fd < 0) return -1;
  size_t need = c->out_n + n;
  if (need > (64u << 20)) return -1;
  if (need > c->out_cap) {
    size_t cap = need < 256 ? 256 : need * 2;
    uint8_t *p = realloc(c->out, cap);
    if (!p) return -1;
    c->out = p; c->out_cap = cap;
  }
  memcpy(c->out + c->out_n, d, n);
  c->out_n += n;
  return 0;
}

static int qsend(struct pth_host *h, struct conn *c, uint8_t type, const void *body, size_t n)
{
  (void)h;
  if (c->st == C_FREE || c->fd < 0) return -1;
  size_t need = c->out_n + n + PTH_OVERHEAD;
  if (need > (64u << 20)) return -1;                 /* a console that stopped reading */
  if (need > c->out_cap) {
    size_t cap = need * 2;
    uint8_t *p = realloc(c->out, cap);
    if (!p) return -1;
    c->out = p; c->out_cap = cap;
  }
  size_t k = pth_seal(&c->ch, type, body, n, c->out + c->out_n, c->out_cap - c->out_n);
  if (!k) return -1;
  c->out_n += k;
  return 0;
}

static void flush(struct conn *c)
{
  while (c->out_n && c->fd >= 0) {
    ssize_t k = send(c->fd, c->out, c->out_n, MSG_NOSIGNAL | MSG_DONTWAIT);
    if (k <= 0) return;
    memmove(c->out, c->out + k, c->out_n - (size_t)k);
    c->out_n -= (size_t)k;
  }
}

static void send_str(struct pth_host *h, struct conn *c, uint8_t type, unsigned code, const char *text)
{
  uint8_t b[300];
  struct pth_w w = { b, 0, sizeof(b), 0 };
  pth_w_u16(&w, code);
  pth_w_str(&w, text);
  qsend(h, c, type, b, w.n);
}

static void roster(struct pth_host *h)
{
  uint8_t b[256];
  struct pth_w w = { b, 0, sizeof(b), 0 };
  unsigned n = 0;
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st > C_HELLO && h->cn[i].slot >= 0) n++;
  if (h->lc.on) n++;
  pth_w_u8(&w, n);
  if (h->lc.on) {
    pth_w_u8(&w, (unsigned)h->lc.slot);
    pth_w_u8(&w, h->lc.live ? 4 : 3);
    pth_w_str(&w, h->lc.name);
  }
  for (int i = 0; i < MAXC; i++) {
    struct conn *c = &h->cn[i];
    if (c->st <= C_HELLO || c->slot < 0) continue;
    pth_w_u8(&w, (unsigned)c->slot);
    pth_w_u8(&w, c->st == C_PLAY ? 4 : c->st == C_READY ? 3 : c->st == C_GONE ? 5 : c->st == C_LS_WAIT ? 1 : 2);
    pth_w_str(&w, c->name);
  }
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st > C_HELLO) qsend(h, &h->cn[i], PTH_ROSTER, b, w.n);
  ev(h, PTH_EV_ROSTER, -1, (int)n, NULL);
}

/* ---------------------------------------------------------------- game */
static void *X(struct pth_host *h, unsigned s, const char *name)
{
  return h->c.be->ext ? h->c.be->ext(h->inst[s], name) : NULL;
}

/* newest frame of a tapped slot: wait-free triple-buffer hand-off (never blocks on GL thread) */
static void grab_video(struct pth_host *h, unsigned s, uint32_t f)
{
  const uint16_t *px;
  unsigned w, hh;
  size_t pitch;
  if (!h->c.be->video(h->inst[s], &px, &w, &hh, &pitch) || !w || !hh) return;
  struct vframe *v = &h->vf[s];
  struct vslot *sl = &v->slot[v->prod];
  const size_t need = (size_t)w * hh * 2;
  if (need > sl->cap) {
    uint8_t *b = realloc(sl->buf, need);
    if (b) { sl->buf = b; sl->cap = need; }
  }
  if (need <= sl->cap) {
    for (unsigned y = 0; y < hh; y++) memcpy(sl->buf + (size_t)y * w * 2, px + (size_t)y * pitch, (size_t)w * 2);
    sl->w = w; sl->h = hh; sl->frame = f; sl->seq = ++v->seq_gen;
    uint32_t prev = __atomic_exchange_n(&v->mail, ((uint32_t)v->prod << 1) | 1u, __ATOMIC_ACQ_REL);
    v->prod = (int)(prev >> 1);
    void (*cb)(void *, int) = (void (*)(void *, int))__atomic_load_n(&h->frame_cb, __ATOMIC_ACQUIRE);
    if (cb) cb((void *)__atomic_load_n(&h->frame_cb_ctx, __ATOMIC_RELAXED), (int)s);
  }
}

static void push_audio(struct pth_host *h, unsigned s)
{
  const int16_t *st = NULL;
  unsigned rate = 0;
  size_t n = h->c.be->audio ? h->c.be->audio(h->inst[s], &st, &rate) : 0;
  if (rate) __atomic_store_n(&h->lc.rate, rate, __ATOMIC_RELAXED);
  const uint32_t wr = h->lc.awr, rd = __atomic_load_n(&h->lc.ard, __ATOMIC_ACQUIRE);
  const size_t room = ARING - (size_t)(wr - rd);
  if (n > room) n = room;                          /* the consumer is behind: drop the newest */
  for (size_t i = 0; i < n; i++) {
    const size_t k = ((size_t)(wr + i) & (ARING - 1)) * 2;
    h->aring[k] = st[i * 2]; h->aring[k + 1] = st[i * 2 + 1];
  }
  __atomic_store_n(&h->lc.awr, wr + (uint32_t)n, __ATOMIC_SEQ_CST);
  if (n > 0 && __atomic_load_n(&h->awaiters, __ATOMIC_SEQ_CST) > 0) {
    pthread_mutex_lock(&h->amu);
    pthread_cond_signal(&h->acond);
    pthread_mutex_unlock(&h->amu);
  }
}

static void send_ping(struct pth_host *h, struct conn *c)
{
  uint8_t b[8];
  struct pth_w w = { b, 0, 8, 0 };
  pth_w_u64(&w, now_us());
  qsend(h, c, PTH_PING, b, 8);
}

static const char *slot_name(const struct pth_host *h, unsigned s)
{
  if (h->lc.live && (int)s == h->lc.slot) return h->lc.name[0] ? h->lc.name : "Phone";
  if (s < PTH_MAX_PLAYERS && h->slot_conn[s] >= 0) {
    const struct conn *c = &h->cn[h->slot_conn[s]];
    if (c->name[0]) return c->name;
  }
  return "player";
}

/* Effective room player cap: min(cfg.max_players, per-system table) for lockstep / serial; unchanged 2..4 for GBA. */
static int room_max_players(const struct pth_host *h)
{
  if (h->c.kind == PTH_KIND_LOCKSTEP) {
    int cap = h->ls.generic ? PTH_MAX_PLAYERS : pth_sys_max_players(h->sys_id, NULL);
    if (h->c.max_players > 0 && h->c.max_players < cap) return h->c.max_players;
    return cap;
  }
  if (h->c.kind == PTH_KIND_SERIAL_RELAY) {
    int cap = pth_sys_max_players(h->sys_id, NULL);
    if (cap > 2) cap = 2;
    if (h->c.max_players > 0 && h->c.max_players < cap) return h->c.max_players;
    return cap;
  }
  return h->c.max_players >= 2 && h->c.max_players <= 4 ? h->c.max_players : 4;
}

static double room_frame_s(const struct pth_host *h)
{
  if (h->c.kind == PTH_KIND_LOCKSTEP)
    return (h->c.fps > 1.0 && h->c.fps <= 240.0) ? (1.0 / h->c.fps) : (1.0 / 60.0);
  return GBA_FRAME_S;
}

/* Compute smallest shared D (1..4) avoiding stalls from worst RTT/2 + 2*jitter across active consoles. */
static int compute_adaptive_delay(struct pth_host *h, int ready_only, double *worst_rtt, double *worst_jit)
{
  double mrtt = 0.0, mjit = 0.0, mbudget = 0.0;
  int ncon = 0, nsamp = 0;
  for (int i = 0; i < MAXC; i++) {
    const struct conn *c = &h->cn[i];
    const int ok = ready_only ? (c->st == C_READY && c->slot >= 0) : (c->st == C_PLAY && c->slot >= 0);
    if (!ok) continue;
    ncon++;
    if (c->rtt_samples > 0) {
      nsamp++;
      if (c->rtt_ms > mrtt) mrtt = c->rtt_ms;
      if (c->jitter_ms > mjit) mjit = c->jitter_ms;
      /* field 2026-12-12 (RG353V, rtw88): 2x jitter kept the room at the 6-frame cap while the console's data was
       * only 23-33 ms late (p95 ~52 ms); 1.25x leaves margin for bursts and the wait-for-data step covers the rest */
      double b = c->rtt_ms * 0.5 + 1.25 * c->jitter_ms + 2.0;
      if (b > mbudget) mbudget = b;
    }
  }
  if (worst_rtt) *worst_rtt = mrtt;
  if (worst_jit) *worst_jit = mjit;
  if (ncon == 0) return 1;            /* phone solo: 1 frame minimum */
  if (nsamp == 0) return 2;           /* no RTT sample yet: safe default until first re-measure */
  const double fms = room_frame_s(h) * 1000.0;
  int d = (int)((mbudget + fms - 0.001) / fms);
  if (d < 1) d = 1;
  if (d > PTH_AUTO_DELAY_MAX) d = PTH_AUTO_DELAY_MAX;
  return d;
}

static void cache_slot_fns(struct pth_host *h, unsigned s)
{
  h->fn_cap[s]  = (cap_fn)X(h, s, "retro_pt_link_capture");
  h->fn_capd[s] = (capd_fn)X(h, s, "retro_pt_link_captured");
  h->fn_hl[s]   = (hl_fn)X(h, s, "retro_pt_headless");
  h->fn_hash[s] = (hash_fn)X(h, s, "retro_gpsp_twin_hash");
  h->fn_ssz[s]  = (ssz_fn)X(h, s, "retro_gpsp_twin_state_size");
  h->fn_sv[s]   = (sv_fn)X(h, s, "retro_gpsp_twin_save");
  h->fn_ld[s]   = (ld_fn)X(h, s, "retro_gpsp_twin_load");
  h->fn_ls[s]   = (ls_fn)X(h, s, "retro_pt_link_state");
}

/* a frame of slot s ended: feed the taps and set the next frame's headless switch */
static void after_frame(struct pth_host *h, unsigned s, uint32_t f)
{
  const int local = __atomic_load_n(&h->lc.live, __ATOMIC_ACQUIRE) && (int)s == h->lc.slot;
  const int mode = local ? PTH_TAP_ALL : h->tap[s];
  if (mode) grab_video(h, s, f);
  if (local && h->lc.cur_speed <= 1) push_audio(h, s);       /* fast forward (solo): no sound */
  const int next_hl = (mode == PTH_TAP_ALL) ? 0 : (mode == PTH_TAP_HALF) ? (int)((f + 1) & 1) : 1;
  if (h->fn_hl[s]) h->fn_hl[s](next_hl);
  if (h->c.be->set_headless) h->c.be->set_headless(h->inst[s], next_hl, local ? 0 : 1);
}

/* ---- link recording (diagnostics): the exact start state of every instance, every accepted input and a CRC of
 * what each instance put on the cable each frame, so tools/room_replay on a PC can re-run the game and report the
 * first frame where the phone and the PC differ. Format "PTREC1": header, then 12-byte records
 * (u8 type, u8 slot, u16 0, u32 frame, u32 value), all big endian. Capped at 16 MB, overwritten each game. */
static uint32_t crc32b(const uint8_t *p, size_t n)
{
  uint32_t c = 0xFFFFFFFFu;
  while (n--) { c ^= *p++; for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u))); }
  return ~c;
}

static void rec_be32(uint8_t *b, uint32_t v) { b[0] = v >> 24; b[1] = v >> 16; b[2] = v >> 8; b[3] = v; }

static void rec_put(struct pth_host *h, char type, unsigned s, uint32_t f, uint32_t v)
{
  if (!h->rec || h->rec_bytes > (16u << 20)) return;
  uint8_t b[12] = { (uint8_t)type, (uint8_t)s, 0, 0 };
  rec_be32(b + 4, f); rec_be32(b + 8, v);
  if (fwrite(b, 1, 12, h->rec) == 12) h->rec_bytes += 12;
}

static int lin(struct pth_host *h, unsigned s, uint32_t f, uint32_t btn)
{
  int r = pth_linked_input(h->L, s, f, btn);
  if (!r) rec_put(h, 'I', s, f, btn);
  return r;
}

static void rec_close(struct pth_host *h)
{
  if (h->rec) { fclose(h->rec); h->rec = NULL; }
}

static void rec_open(struct pth_host *h)
{
  rec_close(h);
  char path[600];
  snprintf(path, sizeof(path), "%s/link.rec", h->c.cache_dir);
  h->rec = fopen(path, "wb");
  h->rec_bytes = 0;
  if (!h->rec) return;
  uint8_t b[24] = { 'P', 'T', 'R', 'E', 'C', '1', 0, 0 };
  rec_be32(b + 8, h->n); rec_be32(b + 12, (uint32_t)h->delay); rec_be32(b + 16, (uint32_t)h->c.interpreter);
  rec_be32(b + 20, h->lc.on ? (uint32_t)h->lc.slot : 0xFFu);
  fwrite(b, 1, sizeof(b), h->rec);
  for (unsigned s = 0; s < h->n; s++) {
    size_t n = h->fn_ssz[s] ? h->fn_ssz[s]() : 0;
    uint8_t *st = n ? malloc(n) : NULL;
    uint8_t hdr[4];
    if (!st || !h->fn_sv[s](st, n)) n = 0;
    /* reload what was saved (as a resync does): the frontend-side fractions restart here exactly as in a replay
     * that loads this state, so the phone and the PC start from the very same point */
    else if (h->fn_ld[s]) h->fn_ld[s](st, n);
    rec_be32(hdr, (uint32_t)n);
    fwrite(hdr, 1, 4, h->rec);
    if (n) fwrite(st, 1, n, h->rec);
    free(st);
  }
}

/* ---------------------------------------------------------------- PTU1 */
#ifdef PTH_TEST_HOOKS
static int udp_test_drop(void)                    /* tests: PTH_TEST_UDP_LOSS=<percent> drops datagrams on send */
{
  const char *e = getenv("PTH_TEST_UDP_LOSS");
  return e && (rand() % 100) < atoi(e);
}
#else
#define udp_test_drop() 0
#endif

static void udp_window(struct pth_host *h, struct conn *c, uint32_t f);
static void ls_store_input(struct pth_host *h, unsigned s, uint32_t f, const uint8_t *pad, unsigned pb);

static int conn_gfd(const struct pth_host *h, const struct conn *c)
{
  return c->gfd_lo ? h->gfd_lo : h->gfd;
}

static void udp_ls_window(struct pth_host *h, struct conn *c, uint32_t f)
{
  const int gfd = conn_gfd(h, c);
  if (gfd < 0 || !c->uok) return;
  const unsigned pb = h->ls.pad_bytes;
  const size_t elen = (size_t)h->n * pb;
  uint8_t body[PTU_MAX], out[PTU_MAX];
  struct pth_w w = { body, 0, PTU_MAX - PTU_OVERHEAD, 0 };
  if (h->pend_delay) { pth_w_u8(&w, 1); pth_w_u32(&w, h->pend_delay_frame); pth_w_u8(&w, (unsigned)h->pend_delay); }
  else pth_w_u8(&w, 0);
  pth_w_u8(&w, h->n);
  pth_w_u8(&w, pb);
  const size_t at_count = w.n;
  pth_w_u8(&w, 0);
  unsigned cnt = 0;
  for (unsigned j = 0; j < ULS_WIN; j++) {
    const uint32_t g = f - j;
    const unsigned kk = g % ULS_WIN;
    if (c->ulsf[kk] != g || w.n + 4 + elen > w.cap) break;
    pth_w_u32(&w, g);
    pth_w_bytes(&w, c->uls[kk], elen);
    cnt++;
    if (g == 0) break;
  }
  if (w.err || !cnt) return;
  body[at_count] = (uint8_t)cnt;
  const size_t n = pth_udp_seal(c->ukey, 'h', c->utok, ++c->utx, PTU_LS_INPUTS, body, w.n, out, sizeof(out));
  if (n && !udp_test_drop()) sendto(gfd, out, n, MSG_DONTWAIT, (struct sockaddr *)&c->uaddr, sizeof(c->uaddr));
  c->ulast = f; c->ulast_t = now_s();
}

static void udp_ls_inputs(struct pth_host *h, struct conn *c, uint32_t f, const uint8_t *merged, size_t mlen)
{
  if (mlen > sizeof(c->uls[0])) return;
  const unsigned k = f % ULS_WIN;
  memcpy(c->uls[k], merged, mlen);
  c->ulsf[k] = f;
  if (conn_gfd(h, c) >= 0 && c->uok) udp_ls_window(h, c, f);
}

static void udp_transcript(struct pth_host *h, struct conn *c, uint32_t f, const uint8_t *d, size_t len)
{
  if (conn_gfd(h, c) < 0 || !c->uok || len > UTMAX) return;
  const unsigned k = f % UTR;
  memcpy(c->ut[k], d, len); c->utn[k] = (uint16_t)len; c->utf[k] = f;
  udp_window(h, c, f);
}

/* one datagram with the newest transcripts up to frame f; also re-sent while the game waits (a lost LAST datagram
 * has no successor to repeat it, and the console would wait for TCP's retransmission) */
static void udp_window(struct pth_host *h, struct conn *c, uint32_t f)
{
  const int gfd = conn_gfd(h, c);
  if (gfd < 0 || !c->uok) return;
  uint8_t body[PTU_MAX], out[PTU_MAX];
  struct pth_w w = { body, 0, PTU_MAX - PTU_OVERHEAD, 0 };
  if (h->pend_delay) { pth_w_u8(&w, 1); pth_w_u32(&w, h->pend_delay_frame); pth_w_u8(&w, (unsigned)h->pend_delay); }
  else pth_w_u8(&w, 0);
  const size_t at_count = w.n;
  pth_w_u8(&w, 0);
  unsigned cnt = 0;
  for (unsigned j = 0; j < UTR; j++) {            /* newest first, consecutive frames only, as many as fit */
    const uint32_t g = f - j;
    const unsigned kk = g % UTR;
    if (c->utf[kk] != g || w.n + 6 + c->utn[kk] > w.cap) break;
    pth_w_u32(&w, g); pth_w_u16(&w, c->utn[kk]); pth_w_bytes(&w, c->ut[kk], c->utn[kk]);
    cnt++;
    if (g == 0) break;
  }
  if (w.err || !cnt) return;
  body[at_count] = (uint8_t)cnt;
  const size_t n = pth_udp_seal(c->ukey, 'h', c->utok, ++c->utx, PTU_TRANSCRIPT, body, w.n, out, sizeof(out));
  if (n && !udp_test_drop()) sendto(gfd, out, n, MSG_DONTWAIT, (struct sockaddr *)&c->uaddr, sizeof(c->uaddr));
  c->ulast = f; c->ulast_t = now_s();
}

static void udp_rx(struct pth_host *h, int fd, int is_lo)
{
  if (fd < 0) return;
  for (int guard = 0; guard < 64; guard++) {
    uint8_t buf[PTU_MAX + 1];
    struct sockaddr_in a;
    socklen_t al = sizeof(a);
    ssize_t k = recvfrom(fd, buf, sizeof(buf), MSG_DONTWAIT, (struct sockaddr *)&a, &al);
    if (k <= 0) return;
    const uint64_t tok = pth_udp_token(buf, (size_t)k);
    if (!tok) continue;
    struct conn *c = NULL;
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st >= C_HELLO && h->cn[i].utok == tok) { c = &h->cn[i]; break; }
    if (!c) continue;
    if (c->local_only && a.sin_addr.s_addr != htonl(INADDR_LOOPBACK)) continue;
    uint64_t seq; uint8_t type; const uint8_t *body; size_t bl;
    if (pth_udp_open(c->ukey, 'c', buf, (size_t)k, &seq, &type, &body, &bl) || seq <= c->urx) continue;
    c->urx = seq;
    c->uaddr = a;                                 /* replies go where the authentic datagrams come from */
    c->gfd_lo = is_lo;
    if (!c->uok) { c->uok = 1; LOG(h, "%s: UDP side channel up (inputs and transcripts also over UDP)", c->name); }
    if (type == PTU_INPUT && c->st == C_PLAY && h->L) {
      struct pth_r r = { body, bl, 0, 0 };
      uint32_t first = pth_r_u32(&r);
      unsigned cnt = pth_r_u8(&r);
      for (unsigned i = 0; i < cnt && i < 32 && !r.err; i++) {
        unsigned btn = pth_r_u16(&r);
        if (!r.err) lin(h, (unsigned)c->slot, first + i, btn);
      }
    } else if (type == PTU_LS_INPUT && c->st == C_PLAY && h->c.kind == PTH_KIND_LOCKSTEP && h->started) {
      struct pth_r r = { body, bl, 0, 0 };
      uint32_t first = pth_r_u32(&r);
      unsigned cnt = pth_r_u8(&r);
      unsigned pb = pth_r_u8(&r);
      if (!r.err && pb == h->ls.pad_bytes && cnt <= 32) {
        for (unsigned i = 0; i < cnt && !r.err; i++) {
          const uint8_t *pd = pth_r_bytes(&r, pb);
          if (!r.err) ls_store_input(h, (unsigned)c->slot, first + i, pd, pb);
        }
      }
    }
  }
}

static void on_frame(void *ctx, unsigned s, uint32_t f)
{
  struct pth_host *h = ctx;
  struct conn *c = h->slot_conn[s] >= 0 ? &h->cn[h->slot_conn[s]] : NULL;
  int ovf = 0;
  size_t len = h->fn_capd[s] ? h->fn_capd[s](&ovf) : 0;
  if (h->rec) {
    rec_put(h, 'C', s, f, crc32b(h->cap[s] + 4, len));
    rec_put(h, 'N', s, f, (uint32_t)len);
    if ((f + 1) % 60 == 0 && h->fn_hash[s]) rec_put(h, 'H', s, f, (uint32_t)h->fn_hash[s]());
  }
  h->frames[s] = f + 1;
  after_frame(h, s, f);
  const int is_local = h->lc.live && (int)s == h->lc.slot;
  if (c && c->st == C_PLAY && !h->resync[s]) {
    uint8_t *b = h->cap[s];
    b[0] = (uint8_t)(f >> 24); b[1] = (uint8_t)(f >> 16); b[2] = (uint8_t)(f >> 8); b[3] = (uint8_t)f;
#ifdef PTH_TEST_HOOKS
    if (!(c->uok && getenv("PTH_TEST_NO_TCP_TRANSCRIPT")))   /* tests: only the UDP side channel carries them */
#endif
    qsend(h, c, PTH_TRANSCRIPT, b, len + 4);
    udp_transcript(h, c, f, b + 4, len);
    flush(c);
  }
  if (h->fn_cap[s]) h->fn_cap[s](h->cap[s] + 4, 65536);
  if (is_local) return;                           /* no console copy: no transcript, no hashes, no resync */
  if (ovf) LOG(h, "slot %u: transcript overflow at frame %u", s, f);
  const unsigned K = (unsigned)(h->c.hash_every > 0 ? h->c.hash_every : 60);
  if ((f + 1) % K == 0) {
    const unsigned k = ((f + 1) / K) % HRING;
    h->hh[s][k] = h->fn_hash[s] ? h->fn_hash[s]() : 0;
    h->hf[s][k] = f;
  }
  if (h->resync[s] && c && c->st == C_PLAY) {
    /* this copy stands at the end of frame f: its state + link position go back to its console */
    h->resync[s] = 0;
    h->resyncs[s]++;
    const size_t ssz = h->fn_ssz[s] ? h->fn_ssz[s]() : 0;
    const size_t lsz = h->fn_ls[s] ? h->fn_ls[s](NULL, 0) : 0;
    uint8_t *st = malloc(ssz + lsz + 4);
    if (!st) return;
    h->fn_sv[s](st + 4, ssz);
    /* the host copy reloads its own state: both copies restart the frontend-side fractions (audio sample
     * accumulator) at this same instant, as at the session start */
    h->fn_ld[s](st + 4, ssz);
    h->fn_ls[s](st + 4 + ssz, lsz);
    st[0] = (uint8_t)(ssz >> 24); st[1] = (uint8_t)(ssz >> 16); st[2] = (uint8_t)(ssz >> 8); st[3] = (uint8_t)ssz;
    const uint32_t total = (uint32_t)(ssz + lsz + 4);
    for (uint32_t off = 0; off < total; off += PTH_CHUNK) {
      uint32_t k = total - off < PTH_CHUNK ? total - off : PTH_CHUNK;
      uint8_t *b = malloc(k + 12);
      if (!b) break;
      struct pth_w w = { b, 0, k + 12, 0 };
      pth_w_u32(&w, f); pth_w_u32(&w, total); pth_w_u32(&w, off); pth_w_bytes(&w, st + off, k);
      qsend(h, c, PTH_RESYNC, b, w.n);
      free(b);
    }
    flush(c);
    free(st);
    ev(h, PTH_EV_RESYNC, (int)s, (int)f, "%s resynchronized at frame %u", c->name, f);
  }
}

static int copy_file(const char *from, const char *to)
{
  FILE *a = fopen(from, "rb");
  if (!a) return -1;
  char tmp[600];
  snprintf(tmp, sizeof(tmp), "%s.tmp", to);
  FILE *b = fopen(tmp, "wb");
  if (!b) { fclose(a); return -1; }
  uint8_t buf[65536];
  size_t k;
  int bad = 0;
  while ((k = fread(buf, 1, sizeof(buf), a)) > 0) if (fwrite(buf, 1, k, b) != k) bad = 1;
  fclose(a);
  if (fclose(b) || bad) { unlink(tmp); return -1; }
  chmod(tmp, 0700);
  return rename(tmp, to);
}

static void ls_reset_xfer(struct pth_host *h)
{
  free(h->ls.opts); h->ls.opts = NULL;
  h->ls.opts_total = h->ls.opts_got = 0; h->ls.opts_done = 0;
  free(h->ls.st); h->ls.st = NULL;
  h->ls.st_total = h->ls.st_got = h->ls.st_frame = 0; h->ls.st_done = 0;
}

static void end_game(struct pth_host *h, unsigned reason)
{
  if (h->c.kind == PTH_KIND_LOCKSTEP) {
    if (h->ls.starting) { h->ls.starting = 0; ls_reset_xfer(h); }
    if (!h->started) return;
    for (unsigned s = 0; s < h->n; s++) {
      const struct conn *c = h->slot_conn[s] >= 0 ? &h->cn[h->slot_conn[s]] : NULL;
      LOG(h, "lockstep slot %u (%s) summary: frames=%u stalls=%u stall_ms=%.1f rtt=%.1f ms jitter=%.1f ms resyncs=%u D=%d",
          s, slot_name(h, s), h->frames[s], h->stalls[s], h->stall_ms[s],
          c ? c->rtt_ms : 0.0, c ? c->jitter_ms : 0.0, h->resyncs[s], h->delay);
    }
    for (int i = 0; i < MAXC; i++) {
      struct conn *c = &h->cn[i];
      if (c->st == C_PLAY) {
        uint8_t b[2] = { (uint8_t)(reason >> 8), (uint8_t)reason };
        qsend(h, c, PTH_END, b, 2);
        flush(c);
        c->st = C_READY;
      }
    }
    ls_reset_xfer(h);
    h->ls.resync_phase = LS_RS_IDLE;
    h->ls.resync_mask = 0;
    h->ls.resync_ack_mask = 0;
    h->started = 0;
    ev(h, PTH_EV_ENDED, -1, (int)reason, NULL);
    return;
  }
  if (h->c.kind == PTH_KIND_SERIAL_RELAY) {
    if (!h->started) return;
    for (unsigned s = 0; s < h->n; s++) {
      const struct conn *c = h->slot_conn[s] >= 0 ? &h->cn[h->slot_conn[s]] : NULL;
      LOG(h, "serial slot %u (%s) summary: frames=%u rtt=%.1f ms jitter=%.1f ms",
          s, slot_name(h, s), h->frames[s], c ? c->rtt_ms : 0.0, c ? c->jitter_ms : 0.0);
    }
    for (int i = 0; i < MAXC; i++) {
      struct conn *c = &h->cn[i];
      if (c->st == C_PLAY) {
        uint8_t b[2] = { (uint8_t)(reason >> 8), (uint8_t)reason };
        qsend(h, c, PTH_END, b, 2);
        flush(c);
        c->st = C_READY;
      }
    }
    for (int k = 0; k < PTH_MAX_PLAYERS; k++) h->slot_conn[k] = -1;
    h->started = 0;
    ev(h, PTH_EV_ENDED, -1, (int)reason, NULL);
    return;
  }
  if (!h->started) return;
  rec_close(h);
  {                                  /* a game with repeated resyncs: keep its recording apart (the next game's would
                                      * overwrite link.rec), so it can be shared and replayed on a PC */
    unsigned rs = 0;
    for (unsigned s = 0; s < h->n; s++) rs += h->resyncs[s];
    if (rs >= 3) {
      char a[600], b[600];
      snprintf(a, sizeof(a), "%s/link.rec", h->c.cache_dir);
      snprintf(b, sizeof(b), "%s/link-resync.rec", h->c.cache_dir);
      if (!copy_file(a, b)) LOG(h, "%u resyncs in this game: its recording was kept as link-resync.rec", rs);
    }
  }
  LOG(h, "phone emulation: %u room frames, step avg %.2f ms max %.2f ms, %u frames over 16.7 ms",
      h->step_n, h->step_n ? h->step_ms_sum / h->step_n : 0.0, h->step_ms_max, h->slow_steps);
  for (unsigned s = 0; s < h->n; s++) {
    const struct conn *c = h->slot_conn[s] >= 0 ? &h->cn[h->slot_conn[s]] : NULL;
    LOG(h, "slot %u (%s) summary: frames=%u stalls=%u stall_ms=%.1f rtt=%.1f ms jitter=%.1f ms resyncs=%u D=%d",
        s, slot_name(h, s), h->frames[s], h->stalls[s], h->stall_ms[s],
        c ? c->rtt_ms : 0.0, c ? c->jitter_ms : 0.0, h->resyncs[s], h->delay);
  }
  for (int i = 0; i < MAXC; i++) {
    struct conn *c = &h->cn[i];
    if (c->st == C_PLAY) {
      uint8_t b[2] = { (uint8_t)(reason >> 8), (uint8_t)reason };
      qsend(h, c, PTH_END, b, 2);
      flush(c);
      c->st = C_READY;
    }
  }
  if (h->L) { pth_linked_finish(h->L); pth_linked_free(h->L); h->L = NULL; }
  if (h->lc.live && h->inst[h->lc.slot]) {          /* keep the battery memory of the local game */
    size_t sn = 0;
    void *m = h->c.be->save_mem(h->inst[h->lc.slot], &sn);
    if (m && sn) {
      uint8_t *c = malloc(sn);
      if (c) { memcpy(c, m, sn); free(h->lc.save_out); h->lc.save_out = c; h->lc.save_out_n = sn; }
    }
  }
  __atomic_store_n(&h->lc.live, 0, __ATOMIC_RELEASE);
  pth_host_audio_wake(h);
  for (int s = 0; s < PTH_MAX_PLAYERS; s++) h->tap[s] = 0;
  for (unsigned s = 0; s < h->n; s++) if (h->inst[s]) { h->c.be->close(h->inst[s]); h->inst[s] = NULL; }
  h->started = 0;
  if (!h->rejoin) ev(h, PTH_EV_ENDED, -1, (int)reason, NULL);   /* a rejoin pause is not the end of the phone's game */
  if (!h->c.keep_content) {                 /* games are deleted unless "keep for next time" */
    for (int i = 0; i < MAXC; i++) if (h->cn[i].rom_path[0]) { unlink(h->cn[i].rom_path); h->cn[i].rom_path[0] = 0; }
  }
}

/* ---------------------------------------------------------------- lockstep star relay (PTH_KIND_LOCKSTEP) */
static void ls_send_opts(struct pth_host *h, struct conn *c)
{
  if (h->ls.opts_total == 0) {
    uint8_t b[8] = { 0 };
    qsend(h, c, PTH_LS_OPTS, b, sizeof(b));
    return;
  }
  uint8_t *b = malloc(PTH_CHUNK + 8);
  if (!b) return;
  for (uint32_t off = 0; off < h->ls.opts_total; off += PTH_CHUNK) {
    uint32_t k = h->ls.opts_total - off < PTH_CHUNK ? h->ls.opts_total - off : PTH_CHUNK;
    struct pth_w w = { b, 0, PTH_CHUNK + 8, 0 };
    pth_w_u32(&w, h->ls.opts_total);
    pth_w_u32(&w, off);
    pth_w_bytes(&w, h->ls.opts + off, k);
    qsend(h, c, PTH_LS_OPTS, b, w.n);
  }
  free(b);
}

static void ls_broadcast_lobby_opts(struct pth_host *h)
{
  if (!h->ls.opts_done) return;
  h->ls.opts_ver++;
  for (int i = 0; i < MAXC; i++) {
    struct conn *o = &h->cn[i];
    if ((o->st == C_LS_WAIT || o->st == C_READY) && o->slot > 0 && o->ls_opts_ver != h->ls.opts_ver) {
      ls_send_opts(h, o);
      flush(o);
      o->ls_opts_ver = h->ls.opts_ver;
    }
  }
}

static void ls_check_empty_reset(struct pth_host *h)
{
  if (h->started || h->ls.starting) return;
  int seated = 0;
  for (int i = 0; i < MAXC; i++)
    if (h->cn[i].st > C_HELLO && h->cn[i].slot >= 0) seated++;
  if (seated == 0) {
    h->ls.ident_set = 0;
    if (h->ls.generic) h->sys_id[0] = 0;
    ls_reset_xfer(h);
  }
}

static void ls_send_state(struct pth_host *h, struct conn *c, uint32_t frame)
{
  if (!h->ls.st || !h->ls.st_total) return;
  uint8_t *b = malloc(PTH_CHUNK + 12);
  if (!b) return;
  for (uint32_t off = 0; off < h->ls.st_total; off += PTH_CHUNK) {
    uint32_t k = h->ls.st_total - off < PTH_CHUNK ? h->ls.st_total - off : PTH_CHUNK;
    struct pth_w w = { b, 0, PTH_CHUNK + 12, 0 };
    pth_w_u32(&w, frame);
    pth_w_u32(&w, h->ls.st_total);
    pth_w_u32(&w, off);
    pth_w_bytes(&w, h->ls.st + off, k);
    qsend(h, c, PTH_LS_STATE, b, w.n);
  }
  free(b);
}

static void ls_store_input(struct pth_host *h, unsigned s, uint32_t f, const uint8_t *pad, unsigned pb)
{
  if (!h->started || h->c.kind != PTH_KIND_LOCKSTEP) return;
  if (s >= h->n || !(h->ls.active_mask & (1u << s)) || pb != h->ls.pad_bytes) return;
  if (f < h->ls.goal || f >= h->ls.goal + PTH_LS_RING - 16) return;
  const unsigned k = f % PTH_LS_RING;
  if (h->ls.in_frame[s][k] == f) return;            /* keep first accepted input for (slot, frame) */
  memcpy(h->ls.in_pad[s][k], pad, pb);
  h->ls.in_frame[s][k] = f;
  while (h->ls.in_upto[s] < h->ls.goal + PTH_LS_RING - 16 &&
         h->ls.in_frame[s][h->ls.in_upto[s] % PTH_LS_RING] == h->ls.in_upto[s])
    h->ls.in_upto[s]++;
}

static void ls_advance(struct pth_host *h)
{
  if (!h->started || h->c.kind != PTH_KIND_LOCKSTEP) return;
  for (int guard = 0; guard < 16; guard++) {
    const uint32_t g = h->ls.goal;
    /* During a coordinated resync at resync_frame, broadcast up through resync_frame so P1 finishes
     * resync_frame and serializes its state, then hold frame resync_frame + 1 until every diverging slot acks. */
    if (h->ls.resync_phase != LS_RS_IDLE && g > h->ls.resync_frame) return;
    if (h->pend_delay && g >= h->pend_delay_frame) {
      int old_d = h->delay;
      h->delay = h->pend_delay;
      h->pend_delay = 0;
      LOG(h, "adaptive shared delay switched %d -> %d at frame %u", old_d, h->delay, g);
    }
    int all = 1;
    const double now = now_s();
    for (unsigned s = 0; s < h->n; s++) {
      if (!(h->ls.active_mask & (1u << s))) continue;
      if (h->ls.in_frame[s][g % PTH_LS_RING] != g) {
        all = 0;
        if (h->stall_t0[s] == 0.0) {
          h->stall_t0[s] = now;
        } else {
          double dur = now - h->stall_t0[s];
          if (dur >= 0.25 && now - h->stall_notice_t[s] >= 1.5) {
            const char *who = slot_name(h, s);
            h->stall_notice_t[s] = now;
            ev(h, PTH_EV_NOTICE, (int)s, PTH_N_WAITING, "%s", who);
            for (int i = 0; i < MAXC; i++)
              if (h->cn[i].st == C_PLAY && h->cn[i].slot != (int)s)
                send_str(h, &h->cn[i], PTH_NOTICE, PTH_N_WAITING, who);
          }
        }
      } else if (h->stall_t0[s] != 0.0) {
        double dur_ms = (now - h->stall_t0[s]) * 1000.0;
        if (dur_ms >= 2.0) { h->stalls[s]++; h->stall_ms[s] += dur_ms; }
        h->stall_t0[s] = 0.0;
      }
    }
    if (!all) return;
    const unsigned pb = h->ls.pad_bytes;
    uint8_t merged[PTH_MAX_PLAYERS * PTH_LS_MAX_PAD];
    memset(merged, 0, (size_t)h->n * pb);
    for (unsigned s = 0; s < h->n; s++) {
      if (h->ls.active_mask & (1u << s)) {
        memcpy(merged + (size_t)s * pb, h->ls.in_pad[s][g % PTH_LS_RING], pb);
        h->frames[s] = g + 1;
      }
    }
    uint8_t tb[6 + PTH_MAX_PLAYERS * PTH_LS_MAX_PAD];
    struct pth_w tw = { tb, 0, sizeof(tb), 0 };
    pth_w_u32(&tw, g);
    pth_w_u8(&tw, h->n);
    pth_w_u8(&tw, pb);
    pth_w_bytes(&tw, merged, (size_t)h->n * pb);
    for (unsigned s = 0; s < h->n; s++) {
      if (!(h->ls.active_mask & (1u << s)) || h->slot_conn[s] < 0) continue;
      struct conn *c = &h->cn[h->slot_conn[s]];
      if (c->st != C_PLAY) continue;
#ifdef PTH_TEST_HOOKS
      if (!(c->uok && getenv("PTH_TEST_NO_TCP_TRANSCRIPT")))
#endif
      qsend(h, c, PTH_LS_INPUTS, tb, tw.n);
      udp_ls_inputs(h, c, g, merged, (size_t)h->n * pb);
      flush(c);
    }
    h->ls.goal = g + 1;
  }
}

static void ls_finish_start(struct pth_host *h)
{
  h->ls.starting = 0;
  h->ls.resync_phase = LS_RS_IDLE;
  h->ls.resync_mask = 0;
  h->ls.resync_ack_mask = 0;
  ls_reset_xfer(h);
  h->ls.goal = 0;
  for (unsigned s = 0; s < h->n; s++) {
    memset(h->ls.in_frame[s], 0xFF, sizeof(h->ls.in_frame[s]));
    memset(h->ls.in_pad[s], 0, sizeof(h->ls.in_pad[s]));
    for (int f = 0; f < h->delay; f++) h->ls.in_frame[s][(unsigned)f % PTH_LS_RING] = (uint32_t)f;
    h->ls.in_upto[s] = (uint32_t)h->delay;
    h->frames[s] = 0;
    h->resync[s] = 0;
    h->resyncs[s] = 0;
    h->stall_t0[s] = 0.0;
    h->stall_notice_t[s] = 0.0;
    h->stalls[s] = 0;
    h->stall_ms[s] = 0.0;
    h->ls.last_resync_frame[s] = UINT32_MAX;
    memset(h->hf[s], 0xFF, sizeof(h->hf[s]));
  }
  h->started = 1;
  const unsigned K = (unsigned)(h->c.hash_every > 0 ? h->c.hash_every : 60);
  const unsigned fps_x100 = (unsigned)(100.0 / room_frame_s(h) + 0.5);
  for (unsigned s = 0; s < h->n; s++) {
    if (!(h->ls.active_mask & (1u << s)) || h->slot_conn[s] < 0) continue;
    struct conn *c = &h->cn[h->slot_conn[s]];
    c->ls_opts_ver = 0;
    uint8_t b[12];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u8(&w, h->n);
    pth_w_u8(&w, s);
    pth_w_u8(&w, (unsigned)h->delay);
    pth_w_u16(&w, K);
    pth_w_u8(&w, h->ls.active_mask);
    pth_w_u8(&w, h->ls.pad_bytes);
    pth_w_u16(&w, fps_x100);
    qsend(h, c, PTH_START, b, w.n);
    flush(c);
    c->st = C_PLAY;
    for (int j = 0; j < ULS_WIN; j++) c->ulsf[j] = UINT32_MAX;
    c->ulast_t = 0.0;
  }
  roster(h);
  ev(h, PTH_EV_STARTED, -1, (int)h->n, NULL);
  ls_advance(h);
}

static void ls_start_forward(struct pth_host *h)
{
  if (!h->ls.starting || !h->ls.opts_done || !h->ls.st_done) return;
  if (h->ls.ack_need_mask == 0) {
    ls_finish_start(h);
    return;
  }
  for (unsigned s = 1; s < h->n; s++) {
    if (!(h->ls.ack_need_mask & (1u << s)) || h->slot_conn[s] < 0) continue;
    struct conn *c = &h->cn[h->slot_conn[s]];
    ls_send_opts(h, c);
    ls_send_state(h, c, 0);
    flush(c);
  }
  ls_reset_xfer(h);
}

static int ls_start_game(struct pth_host *h)
{
  int order[PTH_MAX_PLAYERS], n = 0;
  const int max = room_max_players(h);
  if (h->c.no_resync) {
    int waiting = 0, seated = 0;
    for (int i = 0; i < MAXC; i++) {
      if (h->cn[i].slot < 0) continue;
      if (h->cn[i].st == C_LS_WAIT) { waiting++; seated++; }
      else if (h->cn[i].st == C_READY) seated++;
    }
    if (seated < 1) {
      SFAIL(h, "start: no player is ready");
      return -1;
    }
    if (waiting > 0) {
      h->ls.starting = 1;
      h->ls.start_t = now_s();
      return 0;
    }
  }
  for (int s = 0; s < max && s < PTH_MAX_PLAYERS; s++) {
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st == C_READY && h->cn[i].slot == s && n < max) order[n++] = i;
  }
  if (n < 1) {
    SFAIL(h, "start: no player is ready");
    return -1;
  }
  h->n = (unsigned)n;
  {
    double wrtt = 0.0, wjit = 0.0;
    if (h->delay_auto || h->delay <= 0)
      h->delay = compute_adaptive_delay(h, 1, &wrtt, &wjit);
    h->pend_delay = 0;
    h->pend_delay_frame = 0;
    h->delay_up_streak = 0;
    h->delay_dn_streak = 0;
    h->last_stall_sum = 0;
    LOG(h, "lockstep start: sys=%s players=%u pad=%u delay=%d (%s, worst_rtt=%.1f ms jitter=%.1f ms)%s",
        h->sys_id[0] ? h->sys_id : "any", h->n, (unsigned)h->ls.pad_bytes, h->delay,
        h->delay_auto ? "auto" : "fixed", wrtt, wjit, h->c.no_resync ? " no_resync" : "");
  }
  for (int k = 0; k < PTH_MAX_PLAYERS; k++) h->slot_conn[k] = -1;
  for (int k = 0; k < n; k++) {
    h->slot_conn[k] = order[k];
    h->cn[order[k]].slot = k;
  }
  if (h->c.no_resync) {
    /* Games that do their own emulation cannot upload savestates: never send PTH_LS_STATE_REQ.
     * Forward any pre-START options blob from Player 1 that a player has not received yet, then START. */
    if (h->ls.opts_done) {
      for (unsigned s = 1; s < h->n; s++) {
        if (h->slot_conn[s] < 0) continue;
        struct conn *cs = &h->cn[h->slot_conn[s]];
        if (cs->ls_opts_ver != h->ls.opts_ver) {
          ls_send_opts(h, cs);
          cs->ls_opts_ver = h->ls.opts_ver;
        }
      }
    }
    h->ls.active_mask = (1u << h->n) - 1;
    ls_finish_start(h);
    return 0;
  }
  h->ls.starting = 1;
  h->ls.start_t = now_s();
  h->ls.active_mask = (1u << h->n) - 1;
  h->ls.ack_need_mask = h->ls.active_mask & ~1u;
  h->ls.ack_got_mask = 0;
  ls_reset_xfer(h);
  struct conn *c0 = &h->cn[order[0]];
  uint8_t rb[5];
  struct pth_w rw = { rb, 0, sizeof(rb), 0 };
  pth_w_u32(&rw, 0);
  pth_w_u8(&rw, PTH_LS_REQ_START);
  qsend(h, c0, PTH_LS_STATE_REQ, rb, rw.n);
  flush(c0);
  return 0;
}

static void ls_finish_resync(struct pth_host *h)
{
  for (unsigned s = 0; s < h->n; s++) {
    if (h->ls.resync_mask & (1u << s)) {
      h->resyncs[s]++;
      h->ls.last_resync_frame[s] = h->ls.resync_frame;
      if (h->slot_conn[s] >= 0) {
        struct conn *cs = &h->cn[h->slot_conn[s]];
        send_str(h, cs, PTH_NOTICE, PTH_N_RESYNC, "resynchronized");
        flush(cs);
        ev(h, PTH_EV_RESYNC, (int)s, (int)h->ls.resync_frame, "%s resynchronized at frame %u",
           cs->name, h->ls.resync_frame);
      }
    }
    h->stall_t0[s] = 0.0;
  }
  h->ls.resync_phase = LS_RS_IDLE;
  h->ls.resync_mask = 0;
  h->ls.resync_ack_mask = 0;
  ls_advance(h);
}

static void ls_check_hash(struct pth_host *h, unsigned j, uint32_t f, unsigned k)
{
  if (!h->started || j == 0 || j >= h->n || !(h->ls.active_mask & (1u << j))) return;
  if (h->hf[0][k] != f || h->hf[j][k] != f) return;
  if (h->hh[j][k] == h->hh[0][k]) return;
  if (h->c.no_resync) {
    LOG(h, "slot %u (%s): hash mismatch at frame %u (%016llx != %016llx): no resync",
        j, slot_name(h, j), f, (unsigned long long)h->hh[j][k], (unsigned long long)h->hh[0][k]);
    ev(h, PTH_EV_NOTICE, (int)j, PTH_N_DESYNC, "%s: hash mismatch at frame %u", slot_name(h, j), f);
    /* native games show the desync on screen themselves: tell every player (no resync in this mode) */
    {
      char t[96];
      snprintf(t, sizeof t, "%s: desync at frame %u", slot_name(h, j), f);
      for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_PLAY) send_str(h, &h->cn[i], PTH_NOTICE, PTH_N_DESYNC, t);
    }
    return;
  }
  if (h->ls.last_resync_frame[j] != UINT32_MAX && f <= h->ls.last_resync_frame[j]) return;
  if (h->resyncs[j] >= PTH_LS_MAX_RESYNCS) {
    LOG(h, "slot %u (%s): persistent desync at frame %u after %u resyncs: ending game",
        j, slot_name(h, j), f, h->resyncs[j]);
    end_game(h, PTH_E_DESYNC);
    return;
  }
  if (h->ls.resync_phase != LS_RS_IDLE) {
    if (h->ls.resync_phase == LS_RS_WAIT_STATE && f < h->ls.resync_frame)
      h->ls.resync_mask |= (1u << j);
    return;
  }
  if (h->ls.last_resync_frame[j] != UINT32_MAX &&
      f < h->ls.last_resync_frame[j] + PTH_LS_RESYNC_COOLDOWN) {
    LOG(h, "slot %u (%s): hash mismatch at frame %u (resync cooldown until %u)",
        j, slot_name(h, j), f, h->ls.last_resync_frame[j] + PTH_LS_RESYNC_COOLDOWN);
    return;
  }
  if (h->slot_conn[0] < 0 || h->cn[h->slot_conn[0]].st != C_PLAY) {
    end_game(h, PTH_E_DESYNC);
    return;
  }
  const uint32_t target = h->ls.goal + 8;
  h->ls.resync_phase = LS_RS_WAIT_STATE;
  h->ls.resync_frame = target;
  h->ls.resync_mask = (1u << j);
  h->ls.resync_ack_mask = 0;
  h->ls.resync_t = now_s();
  ls_reset_xfer(h);
  struct conn *c0 = &h->cn[h->slot_conn[0]];
  uint8_t rb[5];
  struct pth_w rw = { rb, 0, sizeof(rb), 0 };
  pth_w_u32(&rw, target);
  pth_w_u8(&rw, PTH_LS_REQ_RESYNC);
  qsend(h, c0, PTH_LS_STATE_REQ, rb, rw.n);
  flush(c0);
  LOG(h, "slot %u (%s): hash mismatch at frame %u (%016llx != %016llx): resync at frame %u",
      j, slot_name(h, j), f, (unsigned long long)h->hh[j][k], (unsigned long long)h->hh[0][k], target);
}

/* the local game in the content cache under its sha256 (a console offering the same game uploads nothing) */
static int local_rom_file(struct pth_host *h)
{
  struct local *l = &h->lc;
  char hex[65];
  pth_hex_encode(l->rom_sha, 32, hex);
  snprintf(l->rom_path, sizeof(l->rom_path), "%s/content/%s.gba", h->c.cache_dir, hex);
  uint8_t sha[32];
  uint64_t sz;
  if (!pth_file_sha256(l->rom_path, sha, &sz) && sz == l->rom_n && !memcmp(sha, l->rom_sha, 32)) return 0;
  char tmp[600];
  snprintf(tmp, sizeof(tmp), "%s.local", l->rom_path);
  FILE *f = fopen(tmp, "wb");
  if (!f) return -1;
  int bad = fwrite(l->rom, 1, l->rom_n, f) != l->rom_n;
  if (fclose(f) || bad) { unlink(tmp); return -1; }
  return rename(tmp, l->rom_path);
}

/* the local player's instance in slot k of the game */
static int open_local(struct pth_host *h, int k)
{
  struct local *l = &h->lc;
  char err[256] = "", slotlib[600];
  snprintf(slotlib, sizeof(slotlib), "%s/slots/p%d_local.so", h->c.cache_dir, k);
  if (copy_file(l->core, slotlib) || pth_core_trusted(h->c.trusted, h->c.ntrusted, slotlib, h->c.abi, NULL, NULL)) {
    SFAIL(h, "start: the core of the local player is not trusted");
    return -1;
  }
  if (local_rom_file(h)) { SFAIL(h, "start: cannot store the local game"); return -1; }
  h->slot_conn[k] = -1;
  l->slot = k;
  h->inst[k] = h->c.be->open(h->c.be->ctx, (unsigned)k, slotlib, err, sizeof(err));
  if (!h->inst[k]) { SFAIL(h, "start: local slot: %s", err); return -1; }
  if (h->c.be->set_option)
    for (unsigned i = 0; i < l->npend; i++)
      if (h->c.be->set_option(h->inst[k], l->pend[i].k, l->pend[i].v))
        SFAIL(h, "start: core option %s=%s not accepted", l->pend[i].k, l->pend[i].v);
  if (h->c.be->load(h->inst[k], l->rom_path)) { SFAIL(h, "start: the local game does not load"); return -1; }
  /* battery memory: the last game's in this room (save_out starts as the opening save), so progress made in one
   * game is there in the next without reopening the room */
  const uint8_t *sv = l->save_out ? l->save_out : l->save;
  const size_t svn = l->save_out ? l->save_out_n : l->save_n;
  if (sv && svn) {
    size_t sn = 0;
    void *m = h->c.be->save_mem(h->inst[k], &sn);
    if (m && sn) memcpy(m, sv, sn < svn ? sn : svn);
  }
  ovr_fn ovr = (ovr_fn)X(h, (unsigned)k, "retro_gpsp_twin_session_overrides");
  hl_fn hl = (hl_fn)X(h, (unsigned)k, "retro_pt_headless");
  if (!ovr || !hl || !X(h, (unsigned)k, "retro_pt_link_capture")) { SFAIL(h, "start: core lacks the link API"); return -1; }
  ovr(0, h->c.interpreter);                         /* RTC pinned, like the consoles' copies */
  if (l->state) {
    ld_fn ld = (ld_fn)X(h, (unsigned)k, "retro_gpsp_twin_load");
    ssz_fn ssz = (ssz_fn)X(h, (unsigned)k, "retro_gpsp_twin_state_size");
    if (!ld || !ssz || l->state_n != ssz() || !ld(l->state, l->state_n)) { SFAIL(h, "start: local state unusable"); return -1; }
    ovr(1, h->c.interpreter);
  } else {
    /* cold boot: with an official BIOS, run until it hands over to the game so the built-in one can replace it */
    hl(1);
    for (int i = 0; i < 600 && !ovr(1, h->c.interpreter); i++) h->c.be->run(h->inst[k]);
  }
  hl(0);                                            /* the local game renders */
  if (h->c.be->set_headless) h->c.be->set_headless(h->inst[k], 0, 0);
  cache_slot_fns(h, (unsigned)k);
  h->fn_cap[k](h->cap[k] + 4, 65536);
  return 0;
}

/* ---------------------------------------------------------------- serial relay (PTH_KIND_SERIAL_RELAY, GB/GBC) */
static int ser_start_game(struct pth_host *h)
{
  int order[2], n = 0;
  const int max = room_max_players(h);
  for (int s = 0; s < max && s < 2; s++) {
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st == C_READY && h->cn[i].slot == s && n < 2) order[n++] = i;
  }
  if (n < 2) {
    SFAIL(h, "start: GB/GBC link needs 2 ready players");
    return -1;
  }
  h->n = 2;
  h->delay = 1;
  h->pend_delay = 0;
  h->pend_delay_frame = 0;
  for (int k = 0; k < PTH_MAX_PLAYERS; k++) h->slot_conn[k] = -1;
  for (int k = 0; k < 2; k++) {
    h->slot_conn[k] = order[k];
    h->cn[order[k]].slot = k;
    h->frames[k] = 0;
    h->resync[k] = 0;
    h->resyncs[k] = 0;
    h->stall_t0[k] = 0.0;
    h->stall_notice_t[k] = 0.0;
    h->stalls[k] = 0;
    h->stall_ms[k] = 0.0;
  }
  h->started = 1;
  LOG(h, "serial relay start: sys=%s p0=%s p1=%s", h->sys_id, h->cn[order[0]].name, h->cn[order[1]].name);
  for (unsigned s = 0; s < 2; s++) {
    struct conn *c = &h->cn[order[s]];
    uint8_t b[8];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u8(&w, 2);           /* players */
    pth_w_u8(&w, s);           /* slot 0 or 1 */
    pth_w_u8(&w, 1);           /* delay (unused by serial relay; client validates 1..8) */
    pth_w_u16(&w, 0);          /* hash_every (unused) */
    pth_w_u8(&w, 0x03u);       /* active_mask */
    qsend(h, c, PTH_START, b, w.n);
    flush(c);
    c->st = C_PLAY;
  }
  roster(h);
  ev(h, PTH_EV_STARTED, -1, 2, NULL);
  return 0;
}

static int start_game(struct pth_host *h)
{
  if (h->c.kind == PTH_KIND_LOCKSTEP) return ls_start_game(h);
  if (h->c.kind == PTH_KIND_SERIAL_RELAY) return ser_start_game(h);
  int order[PTH_MAX_PLAYERS], n = 0;
  /* cable ends in slot order: the phone's own player is Player 1 (it holds slot 0 from add_local) and the consoles
   * follow in the order they arrived (their slots); without the phone, the consoles alone in arrival order.
   * (The user's choice, 0.4.12. Earlier the phone went last because a console that joined while already waiting in
   * the game's link screen as player 1 clashed with it, field Four Swords "communication error": consoles should
   * press R2 before entering the game's multiplayer menu.) */
  int local_placed = 0;
  for (int s = 0; s < PTH_MAX_PLAYERS; s++) {
    if (h->lc.on && h->lc.slot == s && !local_placed && n < PTH_MAX_PLAYERS) { order[n++] = -1; local_placed = 1; }
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st == C_READY && h->cn[i].slot == s && n < PTH_MAX_PLAYERS) order[n++] = i;
  }
  if (h->lc.on && !local_placed && n < PTH_MAX_PLAYERS) {   /* -1: the local player; Player 1 if its slot was odd */
    memmove(order + 1, order, (size_t)n * sizeof(order[0]));
    order[0] = -1; n++;
  }
  /* one player alone (the phone, or a single console) is a game with an unconnected cable: nothing is linked
   * and the console replays its own game (its core stays unlinked, as this instance does) */
  if (n < 1) {
    SFAIL(h, "start: no player is ready");
    return -1;
  }
  if (!h->c.be) {
    SFAIL(h, "start: no emulator backend");
    return -1;
  }
  h->n = (unsigned)n;
  {
    double wrtt = 0.0, wjit = 0.0;
    if (h->delay_auto || h->delay <= 0)
      h->delay = compute_adaptive_delay(h, 1, &wrtt, &wjit);
    h->pend_delay = 0;
    h->pend_delay_frame = 0;
    h->delay_up_streak = 0;
    h->delay_dn_streak = 0;
    h->last_stall_sum = 0;
    LOG(h, "start_game: players=%u delay=%d (%s, worst_rtt=%.1f ms jitter=%.1f ms)",
        h->n, h->delay, h->delay_auto ? "auto" : "fixed", wrtt, wjit);
  }
  char err[256];
  memset(h->seat_sid, 0, sizeof(h->seat_sid));
  memset(h->seat_name, 0, sizeof(h->seat_name));
  h->seats_kept = 1;
  for (int k = 0; k < n; k++) {
    if (order[k] < 0) { if (open_local(h, k)) goto fail; continue; }
    struct conn *c = &h->cn[order[k]];
    char slotlib[600];
    snprintf(slotlib, sizeof(slotlib), "%s/slots/p%d_%08x.so", h->c.cache_dir, k,
             (unsigned)(c->core_sha[0] << 24 | c->core_sha[1] << 16 | c->core_sha[2] << 8 | c->core_sha[3]));
    const struct pth_trusted_core *t = NULL;
    /* the copy that gets loaded is hashed again: nothing unverified is ever opened */
    if (copy_file(c->core_path, slotlib) ||
        pth_core_trusted(h->c.trusted, h->c.ntrusted, slotlib, h->c.abi, c->build, &t)) {
      SFAIL(h, "start: core for %s is not trusted", c->name);
      goto fail;
    }
    h->slot_conn[k] = order[k];
    c->slot = k;
    if (k < PTH_MAX_PLAYERS) {
      snprintf(h->seat_sid[k], sizeof(h->seat_sid[k]), "%s", c->sid);
      snprintf(h->seat_name[k], sizeof(h->seat_name[k]), "%s", c->name);
    }
    h->inst[k] = h->c.be->open(h->c.be->ctx, (unsigned)k, slotlib, err, sizeof(err));
    if (!h->inst[k] || h->c.be->load(h->inst[k], c->rom_path)) { SFAIL(h, "start: slot %d: %s", k, err); goto fail; }
    ovr_fn ovr = (ovr_fn)X(h, (unsigned)k, "retro_gpsp_twin_session_overrides");
    ld_fn ld = (ld_fn)X(h, (unsigned)k, "retro_gpsp_twin_load");
    ssz_fn ssz = (ssz_fn)X(h, (unsigned)k, "retro_gpsp_twin_state_size");
    hl_fn hl = (hl_fn)X(h, (unsigned)k, "retro_pt_headless");
    if (!ovr || !ld || !ssz || !hl || !X(h, (unsigned)k, "retro_pt_link_capture")) { SFAIL(h, "start: core lacks the link API"); goto fail; }
    ovr(0, h->c.interpreter);                      /* RTC pinned first: the console's state brings its base */
    if (c->state_size != ssz() || !ld(c->state, c->state_size)) { SFAIL(h, "start: %s: state unusable", c->name); goto fail; }
    ovr(1, h->c.interpreter);                      /* built-in BIOS like the console (PC is in the game now) */
    hl(1);
    if (h->tap[k]) hl(0);                          /* a spectator tap on this slot */
    if (h->c.be->set_headless) h->c.be->set_headless(h->inst[k], h->tap[k] ? 0 : 1, 1);
    cache_slot_fns(h, (unsigned)k);
    h->fn_cap[k](h->cap[k] + 4, 65536);
  }
  rec_open(h);                                      /* start states of every instance, before frame 0 */
  h->L = pth_linked_new(h->c.be, h->inst, h->n, on_frame, h);
  if (!h->L || pth_linked_start(h->L)) goto fail;
  for (unsigned s = 0; s < h->n; s++) {
    for (int f = 0; f < h->delay; f++) lin(h, s, (uint32_t)f, 0);
    h->frames[s] = 0;
    h->resync[s] = 0;
    h->stall_t0[s] = 0.0;
    h->stall_notice_t[s] = 0.0;
    h->stalls[s] = 0;
    h->step_ms_sum = h->step_ms_max = 0.0; h->step_n = h->slow_steps = 0;
    h->stall_ms[s] = 0.0;
    memset(h->hf[s], 0xFF, sizeof(h->hf[s]));
  }
  for (unsigned s = 0; s < h->n; s++) {            /* fresh video taps */
    struct vframe *v = &h->vf[s];
    pthread_mutex_lock(&v->cons_mu);
    for (int i = 0; i < 3; i++) { v->slot[i].w = v->slot[i].h = 0; v->slot[i].seq = 0; }
    v->prod = 0; v->cons = 1; v->seq_gen = 0;
    __atomic_store_n(&v->mail, (2u << 1) | 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&v->cons_mu);
  }
  if (h->lc.on) {
    struct local *l = &h->lc;
    __atomic_store_n(&l->ard, __atomic_load_n(&l->awr, __ATOMIC_RELAXED), __ATOMIC_RELEASE);
    __atomic_store_n(&l->qh, (uint32_t)h->delay, __ATOMIC_RELEASE);
    __atomic_store_n(&l->qt, (uint32_t)h->delay, __ATOMIC_RELEASE);
    l->t0 = now_s();
    l->pause_since = 0.0;
    l->cur_speed = 1;
    __atomic_store_n(&l->solo_ok, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&l->ctl_pause, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&l->ctl_speed, 1, __ATOMIC_RELEASE);
    __atomic_store_n(&l->ctl_reset, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&l->live, 1, __ATOMIC_RELEASE);
  }
  h->started = 1;
  if (h->rejoin) {                                  /* the phone's saved game was loaded: back to normal starts */
    h->rejoin = 0;
    free(h->lc.state); h->lc.state = NULL; h->lc.state_n = 0;
    LOG(h, "the phone's game continues with %u player(s)", h->n);
  }
  for (unsigned s = 0; s < h->n; s++) {
    if (h->slot_conn[s] < 0) continue;              /* the local player has no connection */
    struct conn *c = &h->cn[h->slot_conn[s]];
    uint8_t b[8];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u8(&w, h->n); pth_w_u8(&w, s); pth_w_u8(&w, (unsigned)h->delay);
    pth_w_u16(&w, (unsigned)(h->c.hash_every > 0 ? h->c.hash_every : 60));
    pth_w_u8(&w, (1u << h->n) - 1);
    qsend(h, c, PTH_START, b, w.n);
    flush(c);
    c->st = C_PLAY;
    for (int j = 0; j < UTR; j++) c->utf[j] = UINT32_MAX;
  }
  roster(h);
  ev(h, PTH_EV_STARTED, -1, (int)h->n, NULL);
  return 0;
fail:
  for (int k = 0; k < n; k++) if (h->inst[k]) { h->c.be->close(h->inst[k]); h->inst[k] = NULL; }
  if (h->L) { pth_linked_free(h->L); h->L = NULL; }
  return -1;
}

/* hand the local player's inputs to the scheduler */
static void feed_local(struct pth_host *h)
{
  struct local *l = &h->lc;
  if (!__atomic_load_n(&l->live, __ATOMIC_ACQUIRE) || !h->L) return;
  const unsigned s = (unsigned)l->slot;
  if (l->explicit_in) {
    const uint32_t qt = __atomic_load_n(&l->qt, __ATOMIC_ACQUIRE);
    while (l->qh != qt && !lin(h, s, l->qh, l->q[l->qh % LQ]))
      __atomic_store_n(&l->qh, l->qh + 1, __ATOMIC_RELEASE);
    return;
  }
  const double t = now_s();
  if (__atomic_load_n(&l->solo_ok, __ATOMIC_ACQUIRE) && __atomic_load_n(&l->ctl_pause, __ATOMIC_ACQUIRE)) {
    if (l->pause_since == 0.0) l->pause_since = t;   /* paused (phone alone): no input, the game holds */
    return;
  }
  if (l->pause_since != 0.0) { l->t0 += t - l->pause_since; l->pause_since = 0.0; }
  int speed = __atomic_load_n(&l->solo_ok, __ATOMIC_ACQUIRE) ? __atomic_load_n(&l->ctl_speed, __ATOMIC_ACQUIRE) : 1;
  if (speed < 1 || speed > PTH_SOLO_SPEED_MAX) speed = 1;
  const double period = GBA_FRAME_S / (double)speed;
  if (speed != l->cur_speed) {                        /* re-base the pacing on the new frame time */
    const uint32_t F0 = pth_linked_input_upto(h->L, s);
    l->t0 = t - (double)((int64_t)F0 - h->delay) * period;
    l->cur_speed = speed;
  }
  /* paced: the input of frame F is sampled at t0 + (F - delay) frame times, i.e. `delay` frames of input delay.
   * Never queue further than h->frames[s] + delay ahead of the emulated frame (same window as remote consoles)
   * so slower consoles or host stalls cannot build up 64 frames of local lag; re-baselining t0 only adjusts
   * wall-clock pacing and never skips or duplicates an emulated frame F. */
  const uint32_t max_F = h->frames[s] + (uint32_t)h->delay;
  for (int guard = 0; guard < 8; guard++) {
    const uint32_t F = pth_linked_input_upto(h->L, s);
    double due = l->t0 + (double)((int64_t)F - h->delay) * period;
    if (F > max_F) {
      if (t > due) l->t0 += t - due;
      break;
    }
    if (t - due > 0.25) { l->t0 += t - due; due = t; }         /* the host was stalled: do not fast-forward */
    if (t < due) break;
    if (lin(h, s, F, __atomic_load_n(&l->pad, __ATOMIC_ACQUIRE) & 0xFFFF)) break;
    __atomic_store_n(&l->qt, F + 1, __ATOMIC_RELEASE);
  }
}

/* solo save / load state of the phone's own instance (libretro serialize), host thread, between frames */
static int solo_state_io(struct pth_host *h, int save, const char *path)
{
  const unsigned s = (unsigned)h->lc.slot;
  size_t (*ssz)(void) = (size_t (*)(void))X(h, s, "retro_serialize_size");
  bool (*ser)(void *, size_t) = (bool (*)(void *, size_t))X(h, s, "retro_serialize");
  bool (*unser)(const void *, size_t) = (bool (*)(const void *, size_t))X(h, s, "retro_unserialize");
  if (!ssz || !ser || !unser) return -1;
  const size_t n = ssz();
  if (n == 0 || n > (64u << 20)) return -1;
  uint8_t *buf = malloc(n);
  if (!buf) return -1;
  int rc = -1;
  if (save) {
    if (ser(buf, n)) {
      char tmp[540];
      snprintf(tmp, sizeof(tmp), "%s.tmp", path);
      FILE *f = fopen(tmp, "wb");
      if (f) {
        const int okw = fwrite(buf, 1, n, f) == n;
        if (fclose(f) == 0 && okw && rename(tmp, path) == 0) rc = 0; else remove(tmp);
      }
    }
  } else {
    FILE *f = fopen(path, "rb");
    if (f) {
      const size_t got = fread(buf, 1, n, f);
      fclose(f);
      if (got == n && unser(buf, n)) rc = 0;
    }
  }
  free(buf);
  LOG(h, "the phone %s a state (alone in the room): %s", save ? "saved" : "loaded", rc == 0 ? "ok" : "failed");
  return rc;
}

static void advance(struct pth_host *h)
{
  if (h->c.kind == PTH_KIND_LOCKSTEP) { ls_advance(h); return; }
  if (h->c.kind == PTH_KIND_SERIAL_RELAY) return;
  if (!h->started || !h->L) return;
  for (int guard = 0; guard < 8; guard++) {
    const uint32_t g = pth_linked_goal(h->L);
    if (h->pend_delay && g >= h->pend_delay_frame) {
      int old_d = h->delay;
      h->delay = h->pend_delay;
      h->pend_delay = 0;
      if (h->lc.live && !h->lc.explicit_in)
        h->lc.t0 += (double)(h->delay - old_d) * GBA_FRAME_S;
      LOG(h, "adaptive shared delay switched %d -> %d at frame %u", old_d, h->delay, g);
    }
    {
      /* solo controls only while the phone's own slot is the only one still in the game */
      const unsigned act = pth_linked_port(h->L)->active;
      int ok = h->lc.live && !h->rejoin && act == (1u << (unsigned)h->lc.slot);
      for (int i = 0; ok && i < MAXC; i++)
        if (h->cn[i].st == C_PLAY) ok = 0;
      if (__atomic_load_n(&h->lc.solo_ok, __ATOMIC_RELAXED) != ok) {
        __atomic_store_n(&h->lc.solo_ok, ok, __ATOMIC_RELEASE);
        if (!ok) {                                   /* someone else in the game: normal play again */
          __atomic_store_n(&h->lc.ctl_pause, 0, __ATOMIC_RELEASE);
          __atomic_store_n(&h->lc.ctl_speed, 1, __ATOMIC_RELEASE);
        }
      }
      pthread_mutex_lock(&h->st_mu);
      if (h->st_pending) {
        h->st_result = ok ? solo_state_io(h, h->st_save, h->st_path) : -1;
        h->st_pending = 0;
        pthread_cond_broadcast(&h->st_cond);
      }
      pthread_mutex_unlock(&h->st_mu);
      if (ok && __atomic_exchange_n(&h->lc.ctl_reset, 0, __ATOMIC_ACQ_REL)) {
        void (*rst)(void) = (void (*)(void))X(h, (unsigned)h->lc.slot, "retro_reset");
        if (rst) { rst(); LOG(h, "the phone reset its game (alone in the room)"); }
      }
    }
    feed_local(h);
    int all = 1;
    const unsigned active = pth_linked_port(h->L)->active;
    const double now = now_s();
    for (unsigned s = 0; s < h->n; s++) {
      if (!(active & (1u << s))) continue;
      if (pth_linked_input_upto(h->L, s) <= g) {
        all = 0;
        if ((int)s == h->lc.slot && h->lc.pause_since != 0.0) continue;   /* the phone paused on purpose */
        if (h->stall_t0[s] == 0.0) {
          h->stall_t0[s] = now;
        } else {
          double dur = now - h->stall_t0[s];
          if (dur >= 0.25 && now - h->stall_notice_t[s] >= 1.5) {
            const char *who = slot_name(h, s);
            h->stall_notice_t[s] = now;
            ev(h, PTH_EV_NOTICE, (int)s, PTH_N_WAITING, "%s", who);
            for (int i = 0; i < MAXC; i++)
              if (h->cn[i].st == C_PLAY && h->cn[i].slot != (int)s)
                send_str(h, &h->cn[i], PTH_NOTICE, PTH_N_WAITING, who);
          }
        }
      } else if (h->stall_t0[s] != 0.0) {
        double dur_ms = (now - h->stall_t0[s]) * 1000.0;
        if (dur_ms >= 2.0) { h->stalls[s]++; h->stall_ms[s] += dur_ms; }
        h->stall_t0[s] = 0.0;
      }
    }
    if (!all) return;
    const double st0 = now_s();
    int rc = pth_linked_step(h->L);
    {
      const double ms = (now_s() - st0) * 1000.0;
      if (rc != PTH_NEED_INPUT) {
        h->step_ms_sum += ms; h->step_n++;
        if (ms > h->step_ms_max) h->step_ms_max = ms;
        if (ms > GBA_FRAME_S * 1000.0) h->slow_steps++;     /* the phone itself could not keep 60 fps */
      }
    }
    if (rc == PTH_NEED_INPUT) return;
    if (rc == PTH_STEP_STUCK) { LOG(h, "scheduler stuck at frame %u", g); end_game(h, PTH_E_ERROR); return; }
  }
}

/* ---------------------------------------------------------------- rejoin */
#define REJOIN_WAIT 60.0
static int rejoin_pause(struct pth_host *h, const char *who, int manual)
{
  struct local *l = &h->lc;
  const unsigned k = (unsigned)l->slot;
  if (h->rejoin || !h->inst[k] || !h->fn_ssz[k] || !h->fn_sv[k]) return -1;
  const size_t n = h->fn_ssz[k]();
  uint8_t *st = n ? malloc(n) : NULL;
  if (!st || !h->fn_sv[k](st, n)) { free(st); return -1; }
  free(l->state); l->state = st; l->state_n = n;
  if (manual) LOG(h, "the phone paused its game to wait for players (saved; it continues when the phone resumes)");
  else LOG(h, "%s comes back: the phone's game is saved and continues with it as soon as it is ready", who);
  h->rejoin = manual ? 2 : 1; h->rejoin_t = now_s();
  if (manual) ev(h, PTH_EV_PAUSED, -1, 0, NULL);
  else ev(h, PTH_EV_NOTICE, -1, PTH_N_WAITING, "%s", who);
  end_game(h, PTH_E_HOST);
  return 0;
}

/* the paused phone game continues: everybody connected is ready (or the one coming back gave up / took too long) */
static void rejoin_check(struct pth_host *h, int force)
{
  if (!h->rejoin || h->started || h->rejoin == 2) return;     /* a phone pause waits for the phone */
  int busy = 0;
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st != C_FREE && h->cn[i].st != C_READY) busy++;
  if (!busy || force || now_s() - h->rejoin_t > REJOIN_WAIT) __atomic_store_n(&h->start_req, 1, __ATOMIC_RELEASE);
}

/* ---------------------------------------------------------------- console messages */
static void drop_conn(struct pth_host *h, struct conn *c, const char *why)
{
  if (c->st == C_FREE) return;
  const int was_st = c->st, was_slot = c->slot;
  char was_name[32];
  snprintf(was_name, sizeof(was_name), "%s", c->name);
  LOG(h, "console %s left (%s)", c->name[0] ? c->name : "?", why);
  if (!c->quiet && c->st > C_HELLO && c->st < C_READY && strcmp(why, "bye") && strcmp(why, "room closed") && strncmp(why, "replaced", 8))
    ev(h, PTH_EV_ERROR, c->slot, 0, "%s: connection lost before the game (%s)", c->name[0] ? c->name : "console", why);
  if (h->c.kind == PTH_KIND_LOCKSTEP) {
    if (h->started && was_st == C_PLAY && was_slot >= 0 && was_slot < (int)h->n) {
      h->slot_conn[was_slot] = -1;
      h->ls.active_mask &= ~(1u << (unsigned)was_slot);
      h->ls.resync_mask &= ~(1u << (unsigned)was_slot);
      h->ls.resync_ack_mask &= ~(1u << (unsigned)was_slot);
      for (int i = 0; i < MAXC; i++)
        if (&h->cn[i] != c && h->cn[i].st == C_PLAY)
          send_str(h, &h->cn[i], PTH_NOTICE, PTH_N_PLAYER_LEFT, was_name);
    } else if (h->ls.starting && !h->c.no_resync && was_slot >= 0 && was_slot < (int)h->n) {
      h->slot_conn[was_slot] = -1;
      h->ls.active_mask &= ~(1u << (unsigned)was_slot);
      h->ls.ack_need_mask &= ~(1u << (unsigned)was_slot);
      h->ls.ack_got_mask &= ~(1u << (unsigned)was_slot);
    }
    if (c->fd >= 0) close(c->fd);
    if (c->up) { fclose(c->up); unlink(c->up_path); }
    free(c->in); free(c->out); free(c->state);
    memset(c, 0, sizeof(*c));
    c->fd = -1; c->slot = -1;
    if (h->started && was_st == C_PLAY && was_slot >= 0 && was_slot < (int)h->n) {
      if (was_slot == 0) {
        end_game(h, PTH_E_HOST);
        ls_check_empty_reset(h);
      } else {
        if (h->ls.resync_phase == LS_RS_WAIT_ACK &&
            (h->ls.resync_ack_mask & h->ls.resync_mask) == h->ls.resync_mask)
          ls_finish_resync(h);
        ls_advance(h);
      }
    } else if (h->ls.starting) {
      if (h->c.no_resync) {
        if (was_slot == 0) {
          h->ls.starting = 0;
          ls_reset_xfer(h);
          ls_check_empty_reset(h);
          SFAIL(h, "start aborted: Player 1 left");
        } else {
          int waiting = 0, ready = 0;
          for (int i = 0; i < MAXC; i++) {
            if (h->cn[i].st == C_LS_WAIT && h->cn[i].slot >= 0) waiting++;
            else if (h->cn[i].st == C_READY && h->cn[i].slot >= 0) ready++;
          }
          if (waiting == 0) {
            if (ready > 0) ls_start_game(h);
            else { h->ls.starting = 0; ls_reset_xfer(h); ls_check_empty_reset(h); }
          }
        }
      } else if (was_slot >= 0 && was_slot < (int)h->n) {
        if (was_slot == 0) {
          h->ls.starting = 0;
          ls_reset_xfer(h);
          ls_check_empty_reset(h);
          SFAIL(h, "start aborted: Player 1 left");
        } else if (h->ls.opts_done && h->ls.st_done &&
                   (h->ls.ack_got_mask & h->ls.ack_need_mask) == h->ls.ack_need_mask) {
          ls_finish_start(h);
        }
      }
    } else if (!h->started && !h->ls.starting) {
      if (was_slot == 0) ls_reset_xfer(h);
      ls_check_empty_reset(h);
    }
    roster(h);
    return;
  }
  if (h->c.kind == PTH_KIND_SERIAL_RELAY) {
    const int was_playing = h->started && was_st == C_PLAY && was_slot >= 0 && was_slot < (int)h->n;
    if (was_playing) {
      h->slot_conn[was_slot] = -1;
      for (int i = 0; i < MAXC; i++) {
        if (&h->cn[i] != c && h->cn[i].st == C_PLAY) {
          send_str(h, &h->cn[i], PTH_NOTICE, PTH_N_PLAYER_LEFT, was_name);
          flush(&h->cn[i]);
        }
      }
    }
    if (c->fd >= 0) close(c->fd);
    if (c->up) { fclose(c->up); unlink(c->up_path); }
    free(c->in); free(c->out); free(c->state);
    memset(c, 0, sizeof(*c));
    c->fd = -1; c->slot = -1;
    /* A 2-player serial link cannot run with one end unplugged: notify the remaining player via PTH_END. */
    if (was_playing) end_game(h, PTH_E_HOST);
    roster(h);
    return;
  }
  if (h->started && c->st == C_PLAY && c->slot >= 0 && h->L) {
    pth_linked_drop(h->L, (unsigned)c->slot);      /* the others see an unplugged cable (0xFFFF) */
    h->slot_conn[c->slot] = -1;
    for (int i = 0; i < MAXC; i++) if (&h->cn[i] != c && h->cn[i].st == C_PLAY) send_str(h, &h->cn[i], PTH_NOTICE, PTH_N_PLAYER_LEFT, c->name);
  }
  if (c->fd >= 0) close(c->fd);
  if (c->up) { fclose(c->up); unlink(c->up_path); }
  free(c->in); free(c->out); free(c->state);
  memset(c, 0, sizeof(*c));
  c->fd = -1; c->slot = -1;
  int left = 0;
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_PLAY) left++;
  /* the phone's own game lives in this room: while the phone plays, a console leaving only unplugs its cable
   * end and the phone keeps its game (field: the phone lost its game every time the console left). Without the
   * phone, a game needs two consoles. */
  if (h->started && !h->lc.live && left < (h->n >= 2 ? 2 : 1)) end_game(h, PTH_E_HOST);
  rejoin_check(h, 0);
  roster(h);
}

/* Tell the console why, then close WITHOUT a reset: closing a socket that still has unread data (a console
 * in the middle of a 32 MiB upload) makes TCP send RST, and a reset can swallow the REFUSE the console has not
 * read yet. So: send, half-close (FIN after the REFUSE), and keep reading and discarding until the console
 * closes (or a few seconds pass). Also reported to the phone (PTH_EV_REFUSED). */
static void refuse(struct pth_host *h, struct conn *c, unsigned code, const char *text)
{
  ev(h, PTH_EV_REFUSED, c->slot, (int)code, "%s: %s", c->name[0] ? c->name : "console", text);
  send_str(h, c, PTH_REFUSE, code, text);
  for (int i = 0; i < 50 && c->out_n && c->fd >= 0; i++) {
    flush(c);
    if (c->out_n) { struct pollfd pf = { c->fd, POLLOUT, 0 }; poll(&pf, 1, 20); }
  }
  if (c->fd >= 0) {
    shutdown(c->fd, SHUT_WR);
    int k = 0;
    while (k < NDRAIN && h->drain[k].fd >= 0) k++;
    if (k < NDRAIN) { h->drain[k].fd = c->fd; h->drain[k].until = now_s() + 8.0; c->fd = -1; }
  }
  c->quiet = 1;
  drop_conn(h, c, text);
}

static void drain_run(struct pth_host *h)
{
  const double t = now_s();
  for (int i = 0; i < NDRAIN; i++) {
    if (h->drain[i].fd < 0) continue;
    uint8_t buf[16384];
    ssize_t k = recv(h->drain[i].fd, buf, sizeof(buf), MSG_DONTWAIT);
    while (k > 0) k = recv(h->drain[i].fd, buf, sizeof(buf), MSG_DONTWAIT);
    if (k == 0 || (k < 0 && errno != EAGAIN && errno != EINTR) || t > h->drain[i].until) {
      close(h->drain[i].fd);
      h->drain[i].fd = -1;
    }
  }
}

static void hexsha(const uint8_t *s, char out[65]) { pth_hex_encode(s, 32, out); }

static int slot_used(struct pth_host *h, int s)
{
  if (h->lc.on && h->lc.slot == s) return 1;
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st > C_HELLO && h->cn[i].slot == s) return 1;
  return 0;
}

/* the slot of a console joining: while a paused game waits (rejoin) a console gets back its old seat and the other
 * seats of that game stay reserved for their consoles; otherwise the first free one */
static int seat_for(struct pth_host *h, const struct conn *c)
{
  const int max = room_max_players(h);
  if (h->rejoin && h->seats_kept) {
    for (int s = 0; s < max && s < PTH_MAX_PLAYERS; s++)
      if ((h->seat_sid[s][0] && !strcmp(h->seat_sid[s], c->sid)) ||
          (!h->seat_sid[s][0] && h->seat_name[s][0] && !strcmp(h->seat_name[s], c->name)))
        if (!slot_used(h, s)) return s;
    for (int s = 0; s < max && s < PTH_MAX_PLAYERS; s++)
      if (!slot_used(h, s) && !h->seat_sid[s][0] && !h->seat_name[s][0]) return s;
  }
  for (int s = 0; s < max; s++) if (!slot_used(h, s)) return s;
  return -1;
}


static void need_rom_or_state(struct pth_host *h, struct conn *c)
{
  c->st = C_ROM;   /* the console sends ROM_OFFER next */
  (void)h;
}

static void on_msg(struct pth_host *h, struct conn *c, uint8_t t, const uint8_t *b, size_t n)
{
  struct pth_r r = { b, n, 0, 0 };
  char tmp[600], hex[65];
  switch (t) {
  case PTH_HELLO: {
    if (c->st != C_HELLO) return refuse(h, c, PTH_R_VERSION, "unexpected hello");
    unsigned ver = pth_r_u16(&r);
    char name[32];
    pth_r_str(&r, name, sizeof(name));
    pth_r_str(&r, c->build, sizeof(c->build));
    c->link_abi = pth_r_u32(&r);
    const uint8_t *sha = pth_r_bytes(&r, 32);
    c->core_size = pth_r_u32(&r);
    c->caps = (r.i < r.n) ? (uint8_t)pth_r_u8(&r) : 0;
    if (c->caps & (PTH_CAP_LOCKSTEP | PTH_CAP_SERIAL)) {
      pth_r_str(&r, c->ls_sys, sizeof(c->ls_sys));
      pth_r_str(&r, c->ls_core, sizeof(c->ls_core));
      const uint8_t *rsha = pth_r_bytes(&r, 32);
      const uint8_t *bsha = pth_r_bytes(&r, 32);
      c->ls_pad_bytes = (uint8_t)pth_r_u8(&r);
      c->ls_abi_id = (r.i < r.n) ? (uint8_t)pth_r_u8(&r) : 0;
      if (!r.err) {
        memcpy(c->rom_sha, rsha, 32);
        memcpy(c->ls_bios_sha, bsha, 32);
      }
    }
    if (r.err || ver != PTH_VERSION) return refuse(h, c, PTH_R_VERSION, "protocol version");
    int ki = -1;
    const double tn = now_s();
    for (int i = 0; i < MAXK; i++)
      if (h->keys[i].used && !strcmp(h->keys[i].sid, c->sid)) { ki = i; break; }
    if (ki < 0 || (!h->keys[ki].local_only && tn - h->keys[ki].t > KEY_LIFE))
      return refuse(h, c, PTH_R_VERSION, "pairing expired");
    if (h->keys[ki].local_only && c->peer_addr != htonl(INADDR_LOOPBACK))
      return refuse(h, c, PTH_R_VERSION, "local key refused");
    if (!c->proto_v2) {
      if (h->keys[ki].pth2_only || h->keys[ki].legacy_used)
        return refuse(h, c, PTH_R_VERSION, "legacy session cannot be reused; pair again or update core");
      h->keys[ki].legacy_used = 1;
    } else {
      h->keys[ki].pth2_only = 1;
    }
    h->keys[ki].t = tn;
    if (h->c.kind == PTH_KIND_LOCKSTEP) {
      const char *slabel = NULL;
      const int eff_max = room_max_players(h);
      pth_sys_max_players(h->sys_id, &slabel);
      if (name[0]) snprintf(c->name, sizeof(c->name), "%s", name);
      if (!(c->caps & PTH_CAP_LOCKSTEP)) {
        char msg[128];
        snprintf(msg, sizeof(msg), "wrong system: this room is for %s", slabel);
        return refuse(h, c, PTH_R_SYSTEM, msg);
      }
      if ((h->sys_id[0] || h->ls.ident_set) && strcmp(c->ls_sys, h->sys_id) != 0) {
        char msg[128];
        snprintf(msg, sizeof(msg), "wrong system: this room is for %s", slabel);
        return refuse(h, c, PTH_R_SYSTEM, msg);
      }
      if (c->ls_pad_bytes < 1 || c->ls_pad_bytes > PTH_LS_MAX_PAD)
        return refuse(h, c, PTH_R_VERSION, "unsupported controller pad size");
      if (h->started || h->ls.starting) {
        int seated = 0, same_sid = 0;
        for (int i = 0; i < MAXC; i++) {
          if (&h->cn[i] != c && h->cn[i].st > C_HELLO && h->cn[i].slot >= 0) {
            seated++;
            if (!strcmp(h->cn[i].sid, c->sid)) same_sid = 1;
          }
        }
        if (!same_sid && seated >= eff_max) {
          char msg[128];
          snprintf(msg, sizeof(msg), "room full: %s supports up to %d players", slabel, eff_max);
          return refuse(h, c, PTH_R_FULL, msg);
        }
        return refuse(h, c, PTH_R_STARTED, "game already started");
      }
      for (int i = 0; i < MAXC; i++)
        if (&h->cn[i] != c && h->cn[i].st >= C_HELLO && !strcmp(h->cn[i].sid, c->sid))
          drop_conn(h, &h->cn[i], "replaced by a new connection of the same console");
      int slot = seat_for(h, c);
      if (slot < 0) {
        char msg[128];
        snprintf(msg, sizeof(msg), "room full: %s supports up to %d players", slabel, eff_max);
        return refuse(h, c, PTH_R_FULL, msg);
      }
      if (h->ls.ident_set) {
        if (strcmp(c->ls_core, h->ls.core_ident) != 0) {
          /* PS1 encodes the active dynarec + arch as " [drc:...]" after the core version: give a clear message
           * when both players run the exact same emulator build but incompatible dynarecs / architectures. */
          const char *da = strstr(h->ls.core_ident, " [drc:");
          const char *db = strstr(c->ls_core, " [drc:");
          if (da && db && (size_t)(da - h->ls.core_ident) == (size_t)(db - c->ls_core) &&
              memcmp(h->ls.core_ident, c->ls_core, (size_t)(da - h->ls.core_ident)) == 0) {
            /* N64: " [drc:<device>/<cpu core>/<RDP>/<RSP>/<hash of the other options>]" (Mupen64Plus-Next reads them at load) */
            if (!strcmp(h->sys_id, "n64"))
              return refuse(h, c, PTH_R_CORE_MISMATCH,
                            "N64 players need the same kind of device and the same N64 emulation settings (dynarec, RDP / RSP plugin, framebuffer options)");
            return refuse(h, c, PTH_R_CORE_MISMATCH,
                          "a 32-bit and a 64-bit device cannot play PS1 together: use the same kind of device");
          }
          return refuse(h, c, PTH_R_CORE_MISMATCH, "core mismatch: all players need the same emulator core and version");
        }
        if (memcmp(c->rom_sha, h->ls.rom_sha, 32) != 0)
          return refuse(h, c, PTH_R_ROM_MISMATCH, "ROM mismatch: all players must use the exact same ROM file");
        if (memcmp(c->ls_bios_sha, h->ls.bios_sha, 32) != 0)
          return refuse(h, c, PTH_R_BIOS_MISMATCH, "BIOS mismatch: all players must use the exact same BIOS");
        if (c->ls_pad_bytes != h->ls.pad_bytes)
          return refuse(h, c, PTH_R_CORE_MISMATCH, "controller pad size differs from Player 1");
      } else {
        h->ls.ident_set = 1;
        snprintf(h->ls.core_ident, sizeof(h->ls.core_ident), "%s", c->ls_core);
        memcpy(h->ls.rom_sha, c->rom_sha, 32);
        memcpy(h->ls.bios_sha, c->ls_bios_sha, 32);
        h->ls.pad_bytes = c->ls_pad_bytes;
        if (!h->sys_id[0]) snprintf(h->sys_id, sizeof(h->sys_id), "%s", c->ls_sys);
        if (h->ls.generic && h->sys_id[0])
          LOG(h, "lockstep room identity set by %s: sys=%s pad=%u", c->name, h->sys_id, (unsigned)h->ls.pad_bytes);
      }
      snprintf(c->build, sizeof(c->build), "%.*s", (int)sizeof(c->build) - 1, c->ls_core);
      c->slot = slot;
      c->ls_opts_ver = 0;
      uint8_t wb[64];
      struct pth_w w = { wb, 0, sizeof(wb), 0 };
      pth_w_u16(&w, PTH_VERSION); pth_w_u8(&w, (unsigned)c->slot); pth_w_u8(&w, (unsigned)eff_max);
      pth_w_str(&w, h->c.name ? h->c.name : "phone");
      qsend(h, c, PTH_WELCOME, wb, w.n);
      if ((c->caps & PTH_CAP_UDP) && (h->gfd >= 0 || h->gfd_lo >= 0)) {
        uint64_t tok = 0;
        while (!tok) if (pth_random(&tok, sizeof(tok))) break;
        if (tok) {
          c->utok = tok; c->utx = 0; c->urx = 0; c->uok = 0;
          for (int j = 0; j < ULS_WIN; j++) c->ulsf[j] = UINT32_MAX;
          pth_udp_key(c->ch.key, c->ukey);
          uint8_t ub[16];
          struct pth_w uw = { ub, 0, sizeof(ub), 0 };
          pth_w_u64(&uw, tok); pth_w_u16(&uw, (unsigned)(h->c.pth_port ? h->c.pth_port : PTH_PORT));
          qsend(h, c, PTH_UDP, ub, uw.n);
        }
      }
      send_ping(h, c);
      c->st = C_LS_WAIT;
      roster(h);
      if (h->c.no_resync && h->ls.opts_done && c->slot > 0) {
        ls_send_opts(h, c);
        c->ls_opts_ver = h->ls.opts_ver;
      }
      flush(c);
      return;
    }
    if (h->c.kind == PTH_KIND_SERIAL_RELAY) {
      const char *slabel = NULL;
      const int eff_max = room_max_players(h);
      pth_sys_max_players(h->sys_id, &slabel);
      if (name[0]) snprintf(c->name, sizeof(c->name), "%s", name);
      if (!(c->caps & PTH_CAP_SERIAL)) {
        char msg[128];
        snprintf(msg, sizeof(msg), "wrong system: this room is for %s", slabel);
        return refuse(h, c, PTH_R_SYSTEM, msg);
      }
      if (h->sys_id[0] && strcmp(c->ls_sys, h->sys_id) != 0) {
        char msg[128];
        snprintf(msg, sizeof(msg), "wrong system: this room is for %s", slabel);
        return refuse(h, c, PTH_R_SYSTEM, msg);
      }
      if (h->started) {
        int seated = 0, same_sid = 0;
        for (int i = 0; i < MAXC; i++) {
          if (&h->cn[i] != c && h->cn[i].st > C_HELLO && h->cn[i].slot >= 0) {
            seated++;
            if (!strcmp(h->cn[i].sid, c->sid)) same_sid = 1;
          }
        }
        if (!same_sid && seated >= eff_max) {
          char msg[128];
          snprintf(msg, sizeof(msg), "room full: %s supports up to %d players", slabel, eff_max);
          return refuse(h, c, PTH_R_FULL, msg);
        }
        return refuse(h, c, PTH_R_STARTED, "game already started");
      }
      for (int i = 0; i < MAXC; i++)
        if (&h->cn[i] != c && h->cn[i].st >= C_HELLO && !strcmp(h->cn[i].sid, c->sid))
          drop_conn(h, &h->cn[i], "replaced by a new connection of the same console");
      int slot = seat_for(h, c);
      if (slot < 0) {
        char msg[128];
        snprintf(msg, sizeof(msg), "room full: %s supports up to %d players", slabel, eff_max);
        return refuse(h, c, PTH_R_FULL, msg);
      }
      if (c->ls_core[0]) snprintf(c->build, sizeof(c->build), "%.*s", (int)sizeof(c->build) - 1, c->ls_core);
      c->slot = slot;
      uint8_t wb[64];
      struct pth_w w = { wb, 0, sizeof(wb), 0 };
      pth_w_u16(&w, PTH_VERSION); pth_w_u8(&w, (unsigned)c->slot); pth_w_u8(&w, (unsigned)eff_max);
      pth_w_str(&w, h->c.name ? h->c.name : "phone");
      qsend(h, c, PTH_WELCOME, wb, w.n);
      /* GB/GBC games are linked between two independent cartridges (e.g. Pokemon Red <-> Blue):
       * never refuse a different ROM; emit a notice only. */
      {
        static const uint8_t zero_sha[32] = { 0 };
        if (memcmp(c->rom_sha, zero_sha, 32) != 0) {
          for (int i = 0; i < MAXC; i++) {
            struct conn *o = &h->cn[i];
            if (o != c && o->st > C_HELLO && o->slot >= 0 &&
                memcmp(o->rom_sha, zero_sha, 32) != 0 && memcmp(o->rom_sha, c->rom_sha, 32) != 0) {
              send_str(h, c, PTH_NOTICE, PTH_N_ROM_DIFFERS,
                       "different games in this room: each player runs their own");
              send_str(h, o, PTH_NOTICE, PTH_N_ROM_DIFFERS,
                       "different games in this room: each player runs their own");
              flush(o);
              ev(h, PTH_EV_NOTICE, c->slot, PTH_N_ROM_DIFFERS, "different games");
              break;
            }
          }
        }
      }
      send_ping(h, c);
      c->st = C_LS_WAIT;
      roster(h);
      flush(c);
      return;
    }
    if (c->caps & (PTH_CAP_LOCKSTEP | PTH_CAP_SERIAL))
      return refuse(h, c, PTH_R_SYSTEM, "wrong system: this room is for GBA");
    if (h->started) {
      int others = 0;
      for (int i = 0; i < MAXC; i++) if (&h->cn[i] != c && h->cn[i].st == C_PLAY) others++;
      /* the phone plays alone (its consoles left): save its game, pause, and continue it with the one coming back
       * (field: a console that left could never come back, "game already started") */
      if (!h->lc.live || others || rejoin_pause(h, name[0] ? name : "console", 0))
        return refuse(h, c, PTH_R_STARTED, "game already started");
    }
    /* A pairing is NOT used up by a PTH2 connection: the console presses R2 again after a refusal, a game or a Wi-Fi
     * hiccup and reconnects with the same session. Evict a stale connection of the same console ONLY after seq==0
     * (PTH_HELLO) has been authenticated under the per-connection subkey. */
    for (int i = 0; i < MAXC; i++)
      if (&h->cn[i] != c && h->cn[i].st >= C_HELLO && !strcmp(h->cn[i].sid, c->sid))
        drop_conn(h, &h->cn[i], "replaced by a new connection of the same console");
    if (name[0]) snprintf(c->name, sizeof(c->name), "%s", name);
    memcpy(c->core_sha, sha, 32);
    for (int i = 0; i < MAXC; i++) {           /* every slot needs the same link rules */
      struct conn *o = &h->cn[i];
      if (o != c && o->st > C_HELLO && o->link_abi != c->link_abi)
        return refuse(h, c, PTH_R_LINK_ABI, "link protocol differs from the other players' core");
    }
    if (h->lc.on && h->lc.link_abi != c->link_abi)
      return refuse(h, c, PTH_R_LINK_ABI, "link protocol differs from the other players' core");
    c->slot = seat_for(h, c);
    if (c->slot < 0) return refuse(h, c, PTH_R_FULL, "room full");
    uint8_t wb[64];
    struct pth_w w = { wb, 0, sizeof(wb), 0 };
    pth_w_u16(&w, PTH_VERSION); pth_w_u8(&w, (unsigned)c->slot); pth_w_u8(&w, (unsigned)(h->c.max_players ? h->c.max_players : 4));
    pth_w_str(&w, h->c.name ? h->c.name : "phone");
    qsend(h, c, PTH_WELCOME, wb, w.n);
    if ((c->caps & PTH_CAP_UDP) && h->gfd >= 0) {     /* PTU1 side channel for this connection */
      uint64_t tok = 0;
      while (!tok) if (pth_random(&tok, sizeof(tok))) break;
      if (tok) {
        c->utok = tok; c->utx = 0; c->urx = 0; c->uok = 0;
        for (int j = 0; j < UTR; j++) c->utf[j] = UINT32_MAX;
        pth_udp_key(c->ch.key, c->ukey);
        uint8_t ub[16];
        struct pth_w uw = { ub, 0, sizeof(ub), 0 };
        pth_w_u64(&uw, tok); pth_w_u16(&uw, (unsigned)(h->c.pth_port ? h->c.pth_port : PTH_PORT));
        qsend(h, c, PTH_UDP, ub, uw.n);
      }
    }
    send_ping(h, c);   /* measure RTT early so adaptive D is known before START */
    /* the core: a cached / bundled trusted build, else the console's Android twin (if its hash is listed) */
    const char *bund = h->c.bundled_core ? h->c.bundled_core(h->c.ctx, c->build) : NULL;
    hexsha(c->core_sha, hex);
    snprintf(tmp, sizeof(tmp), "%s/cores/%s.so", h->c.cache_dir, hex);
    if (bund && !pth_core_trusted(h->c.trusted, h->c.ntrusted, bund, h->c.abi, c->build, NULL)) {
      snprintf(c->core_path, sizeof(c->core_path), "%s", bund);
    } else if (!pth_core_trusted(h->c.trusted, h->c.ntrusted, tmp, h->c.abi, c->build, NULL)) {
      snprintf(c->core_path, sizeof(c->core_path), "%s", tmp);
    } else {
      const struct pth_trusted_core *te = pth_trust_find(h->c.trusted, h->c.ntrusted, c->core_sha, h->c.abi, c->build);
      if (!te || te->size != c->core_size)
        return refuse(h, c, PTH_R_CORE, "core build not in the trusted list of official builds");
      snprintf(c->up_path, sizeof(c->up_path), "%s.part%d", tmp, (int)(c - h->cn));   /* per console */
      c->up = fopen(c->up_path, "wb");
      if (!c->up) return refuse(h, c, PTH_R_CORE, "cannot store the core");
      c->up_kind = 1; c->up_size = c->core_size; c->up_got = 0;
      c->st = C_CORE;
      qsend(h, c, PTH_CORE_NEED, NULL, 0);
      LOG(h, "%s: core %s needed (%u bytes)", c->name, c->build, c->core_size);
      roster(h);
      return;
    }
    qsend(h, c, PTH_CORE_HAVE, NULL, 0);
    need_rom_or_state(h, c);
    roster(h);
    return;
  }
  case PTH_CORE_CHUNK:
  case PTH_ROM_CHUNK: {
    if (h->c.kind != PTH_KIND_LINKED) return refuse(h, c, PTH_R_VERSION, "no ROM/core transfer in this room");
    const int kind = t == PTH_CORE_CHUNK ? 1 : 2;
    if (!c->up || c->up_kind != kind || (kind == 1 ? c->st != C_CORE : c->st != C_ROM))
      return refuse(h, c, PTH_R_BAD_ROM, "unexpected upload");
    uint32_t off = pth_r_u32(&r);
    size_t k = n - 4;
    if (r.err || !c->up_size || !k || off != c->up_got || (uint64_t)off + k > c->up_size || fwrite(b + 4, 1, k, c->up) != k)
      return refuse(h, c, PTH_R_BAD_ROM, "bad upload chunk");
    c->up_got += (uint32_t)k;
    ev(h, PTH_EV_PROGRESS, c->slot, (int)((uint64_t)c->up_got * 100 / c->up_size), kind == 1 ? "core" : "game");
    if (c->up_got < c->up_size) return;
    fclose(c->up); c->up = NULL;
    uint8_t sha[32];
    uint64_t sz;
    if (pth_file_sha256(c->up_path, sha, &sz) || sz != c->up_size ||
        memcmp(sha, kind == 1 ? c->core_sha : c->rom_sha, 32)) {
      unlink(c->up_path);
      return refuse(h, c, kind == 1 ? PTH_R_CORE : PTH_R_BAD_ROM, "upload does not match its sha256");
    }
    hexsha(sha, hex);
    if (kind == 1) {
      snprintf(tmp, sizeof(tmp), "%s/cores/%s.so", h->c.cache_dir, hex);
      rename(c->up_path, tmp);
      if (pth_core_trusted(h->c.trusted, h->c.ntrusted, tmp, h->c.abi, c->build, NULL)) {
        unlink(tmp);
        return refuse(h, c, PTH_R_CORE, "core build not in the trusted list of official builds");
      }
      snprintf(c->core_path, sizeof(c->core_path), "%s", tmp);
      qsend(h, c, PTH_CORE_HAVE, NULL, 0);
      LOG(h, "%s: core %s received and verified", c->name, c->build);
      need_rom_or_state(h, c);
    } else {
      /* header check on the stored file */
      FILE *f = fopen(c->up_path, "rb");
      uint8_t hd[0xC0];
      int ok = f && fread(hd, 1, sizeof(hd), f) == sizeof(hd) && !pth_gba_header_ok(hd, c->rom_size);
      if (f) fclose(f);
      snprintf(tmp, sizeof(tmp), "%s/content/%s.gba", h->c.cache_dir, hex);
      if (!ok) { unlink(c->up_path); return refuse(h, c, PTH_R_BAD_ROM, "not a GBA game (header check)"); }
      rename(c->up_path, tmp);
      snprintf(c->rom_path, sizeof(c->rom_path), "%s", tmp);
      qsend(h, c, PTH_ROM_HAVE, NULL, 0);
      c->st = C_STATE;
    }
    return;
  }
  case PTH_ROM_OFFER: {
    if (h->c.kind != PTH_KIND_LINKED) return refuse(h, c, PTH_R_VERSION, "no ROM transfer in this room");
    if (c->st != C_ROM) return refuse(h, c, PTH_R_BAD_ROM, "unexpected game offer");
    const uint8_t *sha = pth_r_bytes(&r, 32);
    uint32_t size = pth_r_u32(&r);
    char title[64];
    pth_r_str(&r, title, sizeof(title));
    if (r.err) return refuse(h, c, PTH_R_BAD_ROM, "bad offer");
    if (size > PTH_MAX_ROM || size < 0xC0) return refuse(h, c, PTH_R_TOO_BIG, "game larger than 32 MiB");
    memcpy(c->rom_sha, sha, 32);
    c->rom_size = size;
    if (h->lc.on && memcmp(h->lc.rom_sha, c->rom_sha, 32)) {
      send_str(h, c, PTH_NOTICE, PTH_N_ROM_DIFFERS, "different games in this room (version or region): each player runs their own");
      ev(h, PTH_EV_NOTICE, c->slot, PTH_N_ROM_DIFFERS, "different games");
    }
    for (int i = 0; i < MAXC; i++) {
      struct conn *o = &h->cn[i];
      if (o != c && o->rom_path[0] && memcmp(o->rom_sha, c->rom_sha, 32)) {
        send_str(h, c, PTH_NOTICE, PTH_N_ROM_DIFFERS, "different games in this room (version or region): each player runs their own");
        ev(h, PTH_EV_NOTICE, c->slot, PTH_N_ROM_DIFFERS, "different games");
        break;
      }
    }
    hexsha(c->rom_sha, hex);
    snprintf(tmp, sizeof(tmp), "%s/content/%s.gba", h->c.cache_dir, hex);
    uint8_t s2[32];
    uint64_t sz;
    if (!pth_file_sha256(tmp, s2, &sz) && sz == size && !memcmp(s2, c->rom_sha, 32)) {   /* dedupe by sha256 */
      snprintf(c->rom_path, sizeof(c->rom_path), "%s", tmp);
      qsend(h, c, PTH_ROM_HAVE, NULL, 0);
      c->st = C_STATE;
      return;
    }
    snprintf(c->up_path, sizeof(c->up_path), "%s/content/%s.part%d", h->c.cache_dir, hex, (int)(c - h->cn));
    c->up = fopen(c->up_path, "wb");
    if (!c->up) return refuse(h, c, PTH_R_BAD_ROM, "cannot store the game");
    c->up_kind = 2; c->up_size = size; c->up_got = 0;
    uint8_t ob[4] = { 0, 0, 0, 0 };
    qsend(h, c, PTH_ROM_NEED, ob, 4);
    return;
  }
  case PTH_STATE: {
    if (h->c.kind != PTH_KIND_LINKED) return refuse(h, c, PTH_R_BAD_STATE, "unexpected GBA state in this room");
    if (c->st != C_STATE) return refuse(h, c, PTH_R_BAD_STATE, "unexpected state");
    uint32_t total = pth_r_u32(&r), off = pth_r_u32(&r);
    size_t k = n - 8;
    if (r.err || !total || !k || total > PTH_MAX_STATE || off != c->state_got || (uint64_t)off + k > total)
      return refuse(h, c, PTH_R_BAD_STATE, "bad state chunk");
    if (!c->state) { c->state = malloc(total); c->state_size = total; if (!c->state) return refuse(h, c, PTH_R_BAD_STATE, "memory"); }
    if (total != c->state_size) return refuse(h, c, PTH_R_BAD_STATE, "state size changed");
    memcpy(c->state + off, b + 8, k);
    c->state_got += (uint32_t)k;
    ev(h, PTH_EV_PROGRESS, c->slot, (int)((uint64_t)c->state_got * 100 / total), "state");
    if (c->state_got == total) {
      qsend(h, c, PTH_STATE_HAVE, NULL, 0);
      send_ping(h, c); /* second RTT sample for jitter before START */
    }
    return;
  }
  case PTH_READY:
    if (h->c.kind == PTH_KIND_LOCKSTEP) {
      if (c->st != C_LS_WAIT) return refuse(h, c, PTH_R_BAD_STATE, "not ready");
      c->st = C_READY;
      send_ping(h, c);
      roster(h);
      if (h->c.no_resync && h->ls.starting && !h->started) {
        int waiting = 0;
        for (int i = 0; i < MAXC; i++)
          if (h->cn[i].st == C_LS_WAIT && h->cn[i].slot >= 0) waiting++;
        if (waiting == 0) {
          ls_start_game(h);
          return;
        }
      }
      int ready = 0;
      for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_READY) ready++;
      if (h->c.auto_accept && h->c.max_players && !h->started && !h->ls.starting && ready >= room_max_players(h))
        __atomic_store_n(&h->start_req, 1, __ATOMIC_RELEASE);
      return;
    }
    if (h->c.kind == PTH_KIND_SERIAL_RELAY) {
      if (c->st != C_LS_WAIT) return refuse(h, c, PTH_R_BAD_STATE, "not ready");
      c->st = C_READY;
      send_ping(h, c);
      roster(h);
      flush(c);
      int ready = 0;
      for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_READY) ready++;
      if (h->c.auto_accept && h->c.max_players && !h->started && ready >= room_max_players(h))
        __atomic_store_n(&h->start_req, 1, __ATOMIC_RELEASE);
      return;
    }
    if (c->st != C_STATE || !c->state || c->state_got != c->state_size) return refuse(h, c, PTH_R_BAD_STATE, "not ready");
    c->st = C_READY;
    roster(h);
    rejoin_check(h, 0);
    {
      int ready = 0;
      for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_READY) ready++;
      if (h->c.auto_accept && h->c.max_players && h->rejoin != 2 && ready + (h->lc.on ? 1 : 0) >= h->c.max_players)
        __atomic_store_n(&h->start_req, 1, __ATOMIC_RELEASE);
    }
    return;
  case PTH_INPUT: {
    if (c->st != C_PLAY || !h->L) return;
    uint32_t first = pth_r_u32(&r);
    unsigned cnt = pth_r_u8(&r);
    for (unsigned i = 0; i < cnt && !r.err; i++) {
      unsigned btn = pth_r_u16(&r);
      if (!r.err) lin(h, (unsigned)c->slot, first + i, btn);
    }
    return;
  }
  case PTH_LS_OPTS_UP: {
    if (h->c.kind != PTH_KIND_LOCKSTEP) return;
    const int lobby_opts = h->c.no_resync && !h->started &&
                           c->slot == 0 && (c->st == C_LS_WAIT || c->st == C_READY);
    const int start_opts = !h->c.no_resync && h->ls.starting && !h->ls.opts_done &&
                           c->slot == 0 && h->slot_conn[0] == (int)(c - h->cn);
    if (!lobby_opts && !start_opts) return;
    uint32_t total = pth_r_u32(&r), off = pth_r_u32(&r);
    size_t k = n >= 8 ? n - 8 : 0;
    if (r.err || total > PTH_LS_MAX_OPTS) return refuse(h, c, PTH_R_BAD_STATE, "bad lockstep options");
    if (total == 0) {
      if (off != 0 || k != 0) return refuse(h, c, PTH_R_BAD_STATE, "bad lockstep options");
      free(h->ls.opts); h->ls.opts = NULL;
      h->ls.opts_total = 0; h->ls.opts_got = 0; h->ls.opts_done = 1;
      if (lobby_opts) ls_broadcast_lobby_opts(h);
      else ls_start_forward(h);
      return;
    }
    if (off == 0 && lobby_opts) { h->ls.opts_done = 0; h->ls.opts_got = 0; }
    if (!k || off != h->ls.opts_got || (uint64_t)off + k > total)
      return refuse(h, c, PTH_R_BAD_STATE, "bad lockstep options chunk");
    if (off == 0) {
      free(h->ls.opts);
      h->ls.opts = malloc(total);
      if (!h->ls.opts) return refuse(h, c, PTH_R_BAD_STATE, "memory");
      h->ls.opts_total = total; h->ls.opts_got = 0;
    } else if (!h->ls.opts || total != h->ls.opts_total) {
      return refuse(h, c, PTH_R_BAD_STATE, "lockstep options size changed");
    }
    memcpy(h->ls.opts + off, b + 8, k);
    h->ls.opts_got += (uint32_t)k;
    if (h->ls.opts_got == h->ls.opts_total) {
      h->ls.opts_done = 1;
      if (lobby_opts) ls_broadcast_lobby_opts(h);
      else ls_start_forward(h);
    }
    return;
  }
  case PTH_LS_STATE_UP: {
    if (h->c.kind != PTH_KIND_LOCKSTEP || h->c.no_resync || c->slot != 0 || h->slot_conn[0] != (int)(c - h->cn)) return;
    uint32_t frame = pth_r_u32(&r), total = pth_r_u32(&r), off = pth_r_u32(&r);
    size_t k = n >= 12 ? n - 12 : 0;
    const int for_start = h->ls.starting && !h->ls.st_done && frame == 0;
    const int for_resync = h->started && h->ls.resync_phase == LS_RS_WAIT_STATE && frame == h->ls.resync_frame;
    if (!for_start && !for_resync) return;
    if (r.err || !total || !k || total > PTH_LS_MAX_STATE || off != h->ls.st_got || (uint64_t)off + k > total) {
      if (for_start) { h->ls.starting = 0; ls_reset_xfer(h); refuse(h, c, PTH_R_BAD_STATE, "bad lockstep state"); }
      else { ls_reset_xfer(h); end_game(h, PTH_E_DESYNC); }
      return;
    }
    if (off == 0) {
      free(h->ls.st);
      h->ls.st = malloc(total);
      if (!h->ls.st) {
        if (for_start) { h->ls.starting = 0; ls_reset_xfer(h); }
        else { ls_reset_xfer(h); end_game(h, PTH_E_ERROR); }
        return;
      }
      h->ls.st_total = total; h->ls.st_got = 0; h->ls.st_frame = frame;
    } else if (!h->ls.st || total != h->ls.st_total || frame != h->ls.st_frame) {
      if (for_start) { h->ls.starting = 0; ls_reset_xfer(h); refuse(h, c, PTH_R_BAD_STATE, "lockstep state size changed"); }
      else { ls_reset_xfer(h); end_game(h, PTH_E_DESYNC); }
      return;
    }
    memcpy(h->ls.st + off, b + 12, k);
    h->ls.st_got += (uint32_t)k;
    if (h->ls.st_got == h->ls.st_total) {
      h->ls.st_done = 1;
      if (for_start) {
        ls_start_forward(h);
      } else {
        if (h->ls.resync_mask == 0) {
          ls_reset_xfer(h);
          ls_finish_resync(h);
        } else {
          for (unsigned s = 1; s < h->n; s++) {
            if (!(h->ls.resync_mask & (1u << s)) || h->slot_conn[s] < 0) continue;
            struct conn *cs = &h->cn[h->slot_conn[s]];
            ls_send_state(h, cs, h->ls.resync_frame);
            flush(cs);
          }
          ls_reset_xfer(h);
          h->ls.resync_phase = LS_RS_WAIT_ACK;
          h->ls.resync_ack_mask = 0;
          h->ls.resync_t = now_s();
        }
      }
    }
    return;
  }
  case PTH_LS_STATE_ACK: {
    if (h->c.kind != PTH_KIND_LOCKSTEP || h->c.no_resync || c->slot < 1 || c->slot >= (int)h->n) return;
    uint32_t frame = pth_r_u32(&r);
    if (r.err) return;
    const unsigned bit = 1u << (unsigned)c->slot;
    if (h->ls.starting && frame == 0 && (h->ls.ack_need_mask & bit)) {
      h->ls.ack_got_mask |= bit;
      if ((h->ls.ack_got_mask & h->ls.ack_need_mask) == h->ls.ack_need_mask)
        ls_finish_start(h);
    } else if (h->started && h->ls.resync_phase == LS_RS_WAIT_ACK && frame == h->ls.resync_frame &&
               (h->ls.resync_mask & bit)) {
      h->ls.resync_ack_mask |= bit;
      if ((h->ls.resync_ack_mask & h->ls.resync_mask) == h->ls.resync_mask)
        ls_finish_resync(h);
    }
    return;
  }
  case PTH_LS_INPUT: {
    if (h->c.kind != PTH_KIND_LOCKSTEP || c->st != C_PLAY || !h->started) return;
    uint32_t first = pth_r_u32(&r);
    unsigned cnt = pth_r_u8(&r);
    unsigned pb = pth_r_u8(&r);
    if (r.err || pb != h->ls.pad_bytes || cnt > 32) return;
    for (unsigned i = 0; i < cnt && !r.err; i++) {
      const uint8_t *pd = pth_r_bytes(&r, pb);
      if (!r.err) ls_store_input(h, (unsigned)c->slot, first + i, pd, pb);
    }
    return;
  }
  case PTH_SER_DATA: {
    if (h->c.kind != PTH_KIND_SERIAL_RELAY || !h->started || c->st != C_PLAY) return;
    if (c->slot < 0 || c->slot > 1 || n < 1 || n - 1 > PTH_SER_MAX_DATA) return;
    const uint8_t kind = b[0];
    const size_t dn = n - 1;
    if (kind == PTH_SER_CABLE || kind == PTH_SER_IR) {
      if (dn < 2 || (dn & 1u) != 0) return;
    } else if (kind != PTH_SER_PTID) {
      return;
    }
    const int other_slot = 1 - c->slot;
    const int oci = h->slot_conn[other_slot];
    if (oci < 0) return;
    struct conn *o = &h->cn[oci];
    if (o->st != C_PLAY) return;
    /* Forward immediately, in order, with no pacing: Gambatte waits synchronously for replies. */
    if (qsend(h, o, PTH_SER_RELAY, b, n) == 0) flush(o);
    if (kind == PTH_SER_CABLE) h->frames[c->slot] += (uint32_t)(dn / 2);
    return;
  }
  case PTH_HASH: {
    if (h->c.kind == PTH_KIND_SERIAL_RELAY) return;
    if (c->st != C_PLAY) return;
    uint32_t f = pth_r_u32(&r);
    uint64_t hv = pth_r_u64(&r);
    const unsigned K = (unsigned)(h->c.hash_every > 0 ? h->c.hash_every : 60);
    if (r.err || c->slot < 0 || c->slot >= (int)h->n) return;
    if (h->c.kind == PTH_KIND_LOCKSTEP) {
      if (!h->started || f == UINT32_MAX || f >= h->ls.goal || (f + 1) % K != 0) return;
      const unsigned s = (unsigned)c->slot;
      const unsigned k = ((f + 1) / K) % HRING;
      if (h->hf[s][k] == f) return;                /* duplicate hash for this slot/frame */
      h->hh[s][k] = hv;
      h->hf[s][k] = f;
      if (s == 0) {
        for (unsigned j = 1; j < h->n && h->started; j++) ls_check_hash(h, j, f, k);
      } else {
        ls_check_hash(h, s, f, k);
      }
      return;
    }
    if (f == UINT32_MAX || f >= h->frames[c->slot] || (f + 1) % K != 0) return;
    const unsigned k = ((f + 1) / K) % HRING;
    if (h->hf[c->slot][k] == f && h->hh[c->slot][k] != hv && !h->resync[c->slot]) {
      LOG(h, "%s: hash mismatch at frame %u: resync", c->name, f);
      h->hf[c->slot][k] = UINT32_MAX;
      h->resync[c->slot] = 1;
    }
    return;
  }
  case PTH_PONG: {
    uint64_t sent_us = pth_r_u64(&r);
    uint64_t cur_us = now_us();
    if (!r.err && sent_us > 0 && cur_us >= sent_us) {
      double sample = (double)(cur_us - sent_us) / 1000.0;
      if (sample >= 0.0 && sample < 5000.0) {
        if (c->rtt_samples == 0) {
          c->rtt_ms = sample;
          c->jitter_ms = 0.0;
        } else {
          double diff = sample - c->last_rtt_ms;
          if (diff < 0.0) diff = -diff;
          c->jitter_ms += (diff - c->jitter_ms) * 0.25;
          c->rtt_ms = c->rtt_ms * 0.75 + sample * 0.25;
        }
        c->last_rtt_ms = sample;
        c->rtt_samples++;
      }
    }
    return;
  }
  case PTH_BYE:
    drop_conn(h, c, "bye");
    return;
  default:
    refuse(h, c, PTH_R_VERSION, "unknown message");
  }
}

static void on_readable(struct pth_host *h, struct conn *c)
{
  if (c->in_n + 65536 > c->in_cap) {
    size_t cap = c->in_cap ? c->in_cap * 2 : 262144;
    if (cap > PTH_MAX_BODY * 2 + 65536) cap = PTH_MAX_BODY * 2 + 65536;
    if (cap <= c->in_n) return drop_conn(h, c, "input overflow");
    uint8_t *p = realloc(c->in, cap);
    if (!p) return drop_conn(h, c, "memory");
    c->in = p; c->in_cap = cap;
  }
  ssize_t k = recv(c->fd, c->in + c->in_n, c->in_cap - c->in_n, MSG_DONTWAIT);
  if (k == 0 || (k < 0 && errno != EAGAIN && errno != EINTR)) return drop_conn(h, c, "connection closed");
  if (k < 0) return;
  c->in_n += (size_t)k;
  c->last_rx = now_s();
  size_t pos = 0;
  if (c->st == C_PRE) {
    if (c->in_n < 12) return;
    const int is_v2 = !memcmp(c->in, "PTH2", 4);
    const int is_v1 = !is_v2 && !memcmp(c->in, "PTH1", 4);
    if (!is_v2 && !is_v1) return drop_conn(h, c, "bad preamble");
    char sid[17];
    pth_hex_encode(c->in + 4, 8, sid);
    int found = -1;
    const double tn = now_s();
    for (int i = 0; i < MAXK; i++)
      if (h->keys[i].used && !h->keys[i].local_only && tn - h->keys[i].t > KEY_LIFE) h->keys[i].used = 0;
    for (int i = 0; i < MAXK; i++) if (h->keys[i].used && !strcmp(h->keys[i].sid, sid)) found = i;
    if (found < 0) {
      /* nothing sealed can be said without the key: the phone shows why */
      ev(h, PTH_EV_ERROR, -1, 0, "a console tried to join without a valid pairing: pair it again from its app");
      c->quiet = 1;
      return drop_conn(h, c, "unknown session (not paired)");
    }
    if (h->keys[found].local_only && c->peer_addr != htonl(INADDR_LOOPBACK)) {
      LOG(h, "refused local key from non-loopback address");
      c->quiet = 1;
      return drop_conn(h, c, "local key refused (non-loopback)");
    }
    if (is_v1 && h->keys[found].pth2_only) {
      c->quiet = 1;
      return drop_conn(h, c, "legacy preamble refused for PTH2 pairing");
    }
    snprintf(c->sid, sizeof(c->sid), "%s", sid);
    snprintf(c->name, sizeof(c->name), "%s", h->keys[found].name);
    c->proto_v2 = is_v2;
    c->local_only = h->keys[found].local_only;
    if (is_v2) {
      uint8_t nonce[16], subkey[32], chal[20];
      if (pth_random(nonce, sizeof(nonce))) return drop_conn(h, c, "no random source");
      pth_hkdf_sha256(h->keys[found].key, 32, nonce, sizeof(nonce),
                      (const uint8_t *)"PTH2 conn", 9, subkey, sizeof(subkey));
      pth_chan_init(&c->ch, subkey, 1);
      memset(subkey, 0, sizeof(subkey));
      memcpy(chal, "PTH2", 4);
      memcpy(chal + 4, nonce, sizeof(nonce));
      if (qraw(c, chal, sizeof(chal))) return drop_conn(h, c, "memory");
      flush(c);
    } else {
      pth_chan_init(&c->ch, h->keys[found].key, 1);
    }
    c->st = C_HELLO;
    pos = 12;
  }
  for (;;) {
    size_t used;
    uint8_t t;
    const uint8_t *body;
    size_t bl;
    int rc = pth_open(&c->ch, c->in + pos, c->in_n - pos, &used, &t, &body, &bl);
    if (rc < 0) return drop_conn(h, c, "bad message (authentication)");
    if (rc == 0) break;
    pos += used;
    on_msg(h, c, t, body, bl);
    if (c->st == C_FREE) return;
  }
  memmove(c->in, c->in + pos, c->in_n - pos);
  c->in_n -= pos;
}

/* ---------------------------------------------------------------- pairing (UDP) */
static int valid_hello_dgram(const uint8_t *buf, size_t k, char nonce_out[17])
{
  const char *js = (const char *)buf + 4;
  size_t jn = k - 4;
  char t[4], proto[16], nonce[20], khex[PTH_DH_LEN * 2 + 2];
  uint8_t nb[8], y[PTH_DH_LEN];
  if (pth_json_str(js, jn, "t", t, sizeof(t)) || strcmp(t, "h")) return 0;
  if (pth_json_str(js, jn, "p", proto, sizeof(proto)) || strcmp(proto, "pt7")) return 0;
  if (pth_json_str(js, jn, "n", nonce, sizeof(nonce)) || strlen(nonce) != 16) return 0;
  if (pth_json_str(js, jn, "k", khex, sizeof(khex)) || strlen(khex) != PTH_DH_LEN * 2) return 0;
  if (pth_hex_decode(nonce, 16, nb, 8) || pth_hex_decode(khex, PTH_DH_LEN * 2, y, PTH_DH_LEN)) return 0;
  if (!pth_dh_valid_public(y)) return 0;
  if (nonce_out) memcpy(nonce_out, nonce, 17);
  return 1;
}

static void pair_rx(struct pth_host *h)
{
  uint8_t buf[PTH_PAIR_DGRAM + 1], out[PTH_PAIR_DGRAM];
  struct sockaddr_in a;
  socklen_t al = sizeof(a);
  ssize_t k = recvfrom(h->ufd, buf, sizeof(buf), MSG_DONTWAIT, (struct sockaddr *)&a, &al);
  if (k <= 0 || k > PTH_PAIR_DGRAM) return;
  if (k < 4 || memcmp(buf, "PTC7", 4)) return;    /* PT1 echo probes of the console app are not pairing peers */
  struct peer *p = NULL, *freep = NULL;
  for (int i = 0; i < MAXP; i++) {
    if (h->pr[i].used && h->pr[i].addr.sin_addr.s_addr == a.sin_addr.s_addr && h->pr[i].addr.sin_port == a.sin_port) p = &h->pr[i];
    if (!h->pr[i].used && !freep) freep = &h->pr[i];
  }
  if (p && (p->stored || p->p.state == PTH_PAIR_REJECTED || p->p.state == PTH_PAIR_FAILED)) {
    char nonce[17];
    if (valid_hello_dgram(buf, (size_t)k, nonce) && strcmp(nonce, p->p.peer_nonce) != 0) {
      freep = p;
      p = NULL;
    }
  }
  if (!p) {
    if (!valid_hello_dgram(buf, (size_t)k, NULL)) return;
    if (!freep) {                              /* table full: oldest finished, else oldest unconfirmed makes room */
      for (int i = 0; i < MAXP; i++) {
        struct peer *q = &h->pr[i];
        const int done = q->stored || q->p.state == PTH_PAIR_REJECTED || q->p.state == PTH_PAIR_FAILED;
        if (done && (!freep || q->born < freep->born)) freep = q;
      }
      if (!freep) {
        for (int i = 0; i < MAXP; i++) {
          struct peer *q = &h->pr[i];
          if (!q->p.local_ok && !q->stored && (!freep || q->born < freep->born)) freep = q;
        }
      }
      if (!freep) {
        for (int i = 0; i < MAXP; i++) {
          struct peer *q = &h->pr[i];
          if (!q->stored && (!freep || q->born < freep->born)) freep = q;
        }
      }
      if (!freep) return;
    }
    p = freep;
    memset(p, 0, sizeof(*p));
    if (pth_pair_init(&p->p, h->c.name, h->c.auto_accept)) return;
    p->used = 1; p->addr = a; p->born = now_s();
    p->ask_id = ++h->next_ask_id;
    if (p->ask_id <= 0) p->ask_id = h->next_ask_id = 1;
  }
  size_t r = pth_pair_on_message(&p->p, buf, (size_t)k, out);
  if (r) sendto(h->ufd, out, r, 0, (struct sockaddr *)&p->addr, sizeof(p->addr));
  if (p->p.state == PTH_PAIR_PENDING && !p->asked) {
    p->asked = 1;
    if (h->c.auto_accept) pth_pair_confirm(&p->p);
    else ev(h, PTH_EV_ASK, p->ask_id, 0, "%s|%s", p->p.sid, p->p.peer_name[0] ? p->p.peer_name : "?");
    p->next_tick = 0;                         /* answer at once */
  }
}

static void pair_tick(struct pth_host *h)
{
  const double t = now_s();
  for (int i = 0; i < MAXP; i++) {
    struct peer *p = &h->pr[i];
    if (!p->used) continue;
    if (p->p.state == PTH_PAIR_CONFIRMED && !p->stored) {
      p->stored = 1;
      int j = -1, old = -1;                       /* the same session, else a free entry, else the least recently used */
      for (int k = 0; k < MAXK; k++) {
        if (h->keys[k].used && !h->keys[k].local_only && !strcmp(h->keys[k].sid, p->p.sid)) { j = k; break; }
        if (!h->keys[k].used) { if (j < 0) j = k; }
        else if (!h->keys[k].local_only && (old < 0 || h->keys[k].t < h->keys[old].t)) old = k;
      }
      if (j < 0) j = old;
      if (j >= 0) {
        h->keys[j].used = 1;
        h->keys[j].pth2_only = 0;
        h->keys[j].legacy_used = 0;
        h->keys[j].local_only = 0;
        h->keys[j].t = t;
        snprintf(h->keys[j].sid, sizeof(h->keys[j].sid), "%s", p->p.sid);
        memcpy(h->keys[j].key, p->p.key, 32);
        snprintf(h->keys[j].name, sizeof(h->keys[j].name), "%s", p->p.peer_name[0] ? p->p.peer_name : "console");
      }
      ev(h, PTH_EV_LOG, -1, 0, "paired with %s", p->p.peer_name[0] ? p->p.peer_name : "?");
      uint8_t out[2][PTH_PAIR_DGRAM];
      size_t m = pth_pair_tick(&p->p, out);
      for (size_t k = 0; k < m; k++) sendto(h->ufd, out[k], p->p.lens[k], 0, (struct sockaddr *)&p->addr, sizeof(p->addr));
    }
    if (p->p.state == PTH_PAIR_CONFIRMED && p->stored && t - p->born > 10) p->used = 0;   /* answered its retransmissions */
    if (p->p.state == PTH_PAIR_REJECTED || p->p.state == PTH_PAIR_FAILED || t - p->born > 120) {
      if (t - p->born > 10) p->used = 0;
    }
    if (p->used && !p->stored && t >= p->next_tick) {
      uint8_t out[2][PTH_PAIR_DGRAM];
      size_t m = pth_pair_tick(&p->p, out);
      for (size_t j = 0; j < m; j++) sendto(h->ufd, out[j], p->p.lens[j], 0, (struct sockaddr *)&p->addr, sizeof(p->addr));
      p->next_tick = t + 0.5;
    }
  }
}

/* ---------------------------------------------------------------- API */
struct pth_host *pth_host_new(const struct pth_host_cfg *cfg)
{
  struct pth_host *h = calloc(1, sizeof(*h));
  if (!h) return NULL;
  h->c = *cfg;
  if (cfg->kind == PTH_KIND_LOCKSTEP && (!cfg->sys_id || !cfg->sys_id[0] || !strcmp(cfg->sys_id, "any"))) {
    h->ls.generic = 1;
    h->sys_id[0] = 0;
  } else if (cfg->sys_id && *cfg->sys_id) {
    snprintf(h->sys_id, sizeof(h->sys_id), "%s", cfg->sys_id);
  } else if (cfg->kind == PTH_KIND_LINKED) {
    snprintf(h->sys_id, sizeof(h->sys_id), "gba");
  } else if (cfg->kind == PTH_KIND_SERIAL_RELAY) {
    snprintf(h->sys_id, sizeof(h->sys_id), "gb");
  }
  h->delay_auto = 1;
  h->delay = 0;
  h->ufd = h->lfd = h->gfd = h->lfd_lo = h->gfd_lo = -1;
  pthread_mutex_init(&h->mu, NULL);
  pthread_mutex_init(&h->st_mu, NULL);
  pthread_cond_init(&h->st_cond, NULL);
  pthread_mutex_init(&h->amu, NULL);
  {
    pthread_condattr_t cattr;
    pthread_condattr_init(&cattr);
    pthread_condattr_setclock(&cattr, CLOCK_MONOTONIC);
    pthread_cond_init(&h->acond, &cattr);
    pthread_condattr_destroy(&cattr);
  }
  for (int i = 0; i < MAXC; i++) { h->cn[i].fd = -1; h->cn[i].slot = -1; }
  for (int i = 0; i < NDRAIN; i++) h->drain[i].fd = -1;
  for (int i = 0; i < PTH_MAX_PLAYERS; i++) {
    h->slot_conn[i] = -1;
    h->vf[i].prod = 0; h->vf[i].cons = 1; h->vf[i].mail = (2u << 1) | 0u;
    pthread_mutex_init(&h->vf[i].cons_mu, NULL);
  }
  if (cfg->cache_dir && *cfg->cache_dir) {
    char d[600];
    const char *sub[] = { "", "/content", "/cores", "/slots" };
    for (int i = 0; i < 4; i++) { snprintf(d, sizeof(d), "%s%s", cfg->cache_dir, sub[i]); mkdir(d, 0700); }
  }
  return h;
}

static int bind_sock_ip(const char *ip, int type, int port)
{
  int fd = socket(AF_INET, type, 0);
  if (fd < 0) return -1;
  int one = 1;
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET;
  a.sin_port = htons((uint16_t)port);
  a.sin_addr.s_addr = (ip && *ip) ? inet_addr(ip) : htonl(INADDR_ANY);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || (type == SOCK_STREAM && listen(fd, 8))) { close(fd); return -1; }
  fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
  return fd;
}

static int bind_sock(struct pth_host *h, int type, int port)
{
  return bind_sock_ip(h->c.bind_ip, type, port);
}

/*
 * Field (0.4.7, "cannot reach the phone (Connection refused)"): pairing (UDP) still answered but the game port refused
 * every console. When the Wi-Fi Direct group's address goes away (group dropped or re-created), Android's netd
 * destroys the TCP sockets bound to it (SOCK_DESTROY), listening ones included; UDP sockets stay. The listener is then
 * in CLOSE state for good. Checked every second (and on any poll error): a socket that no longer listens is reopened
 * on the same address and port, retrying while the address is not back yet.
 */
static void listener_check(struct pth_host *h, int broken)
{
  const int port = h->c.pth_port ? h->c.pth_port : PTH_PORT;
  if (h->lfd >= 0 && !broken) {
    int on = 0;
    socklen_t ol = sizeof(on);
    if (getsockopt(h->lfd, SOL_SOCKET, SO_ACCEPTCONN, &on, &ol) == 0 && on) return;
    broken = 1;
  }
  if (h->lfd >= 0 && broken) {
    close(h->lfd);
    h->lfd = -1;
    ev(h, PTH_EV_LOG, -1, 0, "game port %d stopped listening (the phone's Wi-Fi reset it): reopening", port);
  }
  if (h->lfd < 0) {
    h->lfd = bind_sock(h, SOCK_STREAM, port);
    if (h->lfd >= 0) ev(h, PTH_EV_LOG, -1, 0, "game port %d open again", port);
  }
}

static void accept_conn(struct pth_host *h, int lfd, int is_lo)
{
  struct sockaddr_in pa;
  socklen_t pal = sizeof(pa);
  int fd = accept(lfd, (struct sockaddr *)&pa, &pal);
  if (fd < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR && errno != ECONNABORTED &&
      errno != EMFILE && errno != ENFILE && errno != ENOBUFS && errno != ENOMEM) {
    if (!is_lo) listener_check(h, 1);
    return;
  }
  if (fd < 0) return;
  int slot = -1;
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_FREE) { slot = i; break; }
  if (slot < 0) {
    /* evict oldest unauthenticated connection (C_PRE / C_HELLO) if table is full */
    double oldest = 0;
    for (int i = 0; i < MAXC; i++) {
      if ((h->cn[i].st == C_PRE || h->cn[i].st == C_HELLO) && (slot < 0 || h->cn[i].last_rx < oldest)) {
        slot = i; oldest = h->cn[i].last_rx;
      }
    }
    if (slot >= 0) drop_conn(h, &h->cn[slot], "evicted unauthenticated");
  }
  if (slot < 0) { close(fd); return; }
  int one = 1, ka = 15, ki = 5, kc = 3;
  tune_game_socket(fd);
  setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));       /* a console that vanished frees its slot */
  setsockopt(fd, IPPROTO_TCP, TCP_KEEPIDLE, &ka, sizeof(ka));
  setsockopt(fd, IPPROTO_TCP, TCP_KEEPINTVL, &ki, sizeof(ki));
  setsockopt(fd, IPPROTO_TCP, TCP_KEEPCNT, &kc, sizeof(kc));
  fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
  struct conn *c = &h->cn[slot];
  memset(c, 0, sizeof(*c));
  c->fd = fd; c->st = C_PRE; c->slot = -1; c->last_rx = now_s();
  c->peer_addr = (pal >= sizeof(pa) && pa.sin_family == AF_INET) ? pa.sin_addr.s_addr : 0;
}

int pth_host_run(struct pth_host *h)
{
#ifdef __ANDROID__
  setpriority(PRIO_PROCESS, 0, -8); /* THREAD_PRIORITY_URGENT_DISPLAY */
#endif
  __atomic_store_n(&h->thread_tid, (int)syscall(SYS_gettid), __ATOMIC_RELEASE);
  const int pport = h->c.pair_port ? h->c.pair_port : PTH_PAIR_PORT;
  const int gport = h->c.pth_port ? h->c.pth_port : PTH_PORT;
  h->ufd = bind_sock(h, SOCK_DGRAM, pport);
  h->lfd = bind_sock(h, SOCK_STREAM, gport);
  if (h->ufd < 0 || h->lfd < 0) {
    if (h->ufd >= 0) close(h->ufd);
    if (h->lfd >= 0) close(h->lfd);
    h->ufd = h->lfd = -1;
    pthread_mutex_lock(&h->mu);
    h->closed = 1;
    pthread_mutex_unlock(&h->mu);
    ev(h, PTH_EV_ERROR, -1, errno, "cannot open the room ports");
    return -1;
  }
  h->gfd = bind_sock(h, SOCK_DGRAM, gport);   /* PTU1; TCP only if it fails */
  if (h->gfd >= 0) {
    int tos = 0xB8, prio = 6;
    setsockopt(h->gfd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
    setsockopt(h->gfd, SOL_SOCKET, SO_PRIORITY, &prio, sizeof(prio));
  } else LOG(h, "UDP game port unavailable: inputs and transcripts go by TCP only");
  /* Lockstep / serial relay room bound to a non-loopback address (e.g. Android Wi-Fi Direct 192.168.49.1):
   * also listen on 127.0.0.1 so the phone's own core can join its room locally without exposing the room on LAN/WAN. */
  if ((h->c.kind == PTH_KIND_LOCKSTEP || h->c.kind == PTH_KIND_SERIAL_RELAY) &&
      h->c.bind_ip && h->c.bind_ip[0] &&
      inet_addr(h->c.bind_ip) != htonl(INADDR_LOOPBACK)) {
    h->lfd_lo = bind_sock_ip("127.0.0.1", SOCK_STREAM, gport);
    if (h->c.kind == PTH_KIND_LOCKSTEP) {
      h->gfd_lo = bind_sock_ip("127.0.0.1", SOCK_DGRAM, gport);
      if (h->gfd_lo >= 0) {
        int tos = 0xB8, prio = 6;
        setsockopt(h->gfd_lo, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
        setsockopt(h->gfd_lo, SOL_SOCKET, SO_PRIORITY, &prio, sizeof(prio));
      }
    }
    if (h->lfd_lo < 0) LOG(h, "loopback game port 127.0.0.1:%d unavailable", gport);
  }
  LOG(h, "room open: pairing udp %d, game tcp %d", pport, gport);
  double last_ping = now_s(), last_lcheck = last_ping;
  while (!__atomic_load_n(&h->stop, __ATOMIC_ACQUIRE)) {
    struct pollfd pf[5 + MAXC];
    int map[5 + MAXC], np = 0;
    pthread_mutex_lock(&h->mu);
    const int started = h->started || h->ls.starting;
    pf[np].fd = h->ufd; pf[np].events = POLLIN; map[np++] = -1;
    pf[np].fd = h->lfd; pf[np].events = POLLIN; map[np++] = -2;
    pf[np].fd = h->gfd; pf[np].events = POLLIN; map[np++] = -3;
    if (h->lfd_lo >= 0) { pf[np].fd = h->lfd_lo; pf[np].events = POLLIN; map[np++] = -4; }
    if (h->gfd_lo >= 0) { pf[np].fd = h->gfd_lo; pf[np].events = POLLIN; map[np++] = -5; }
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st != C_FREE) { pf[np].fd = h->cn[i].fd; pf[np].events = POLLIN | (h->cn[i].out_n ? POLLOUT : 0); map[np++] = i; }
    pthread_mutex_unlock(&h->mu);
    poll(pf, (nfds_t)np, started ? 1 : 50);
    pthread_mutex_lock(&h->mu);
    for (int k = 0; k < np; k++) {
      if (!pf[k].revents) continue;
      if (map[k] == -1) pair_rx(h);
      else if (map[k] == -3) udp_rx(h, h->gfd, 0);
      else if (map[k] == -5) udp_rx(h, h->gfd_lo, 1);
      else if (map[k] == -2) {
        if (pf[k].revents & (POLLERR | POLLHUP | POLLNVAL)) { listener_check(h, 1); continue; }
        accept_conn(h, h->lfd, 0);
      } else if (map[k] == -4) {
        if (pf[k].revents & (POLLERR | POLLHUP | POLLNVAL)) {
          close(h->lfd_lo);
          h->lfd_lo = bind_sock_ip("127.0.0.1", SOCK_STREAM, gport);
          continue;
        }
        accept_conn(h, h->lfd_lo, 1);
      } else {
        struct conn *c = &h->cn[map[k]];
        if (c->st == C_FREE || c->fd != pf[k].fd) continue;
        if (pf[k].revents & (POLLIN | POLLHUP | POLLERR)) on_readable(h, c);
      }
    }
    pair_tick(h);
    drain_run(h);
    rejoin_check(h, 0);
    if (__atomic_exchange_n(&h->start_req, 0, __ATOMIC_ACQ_REL) && !h->started && !h->ls.starting) start_game(h);
    if (__atomic_exchange_n(&h->pause_req, 0, __ATOMIC_ACQ_REL) && h->started && h->lc.live) rejoin_pause(h, "phone", 1);
    if (__atomic_exchange_n(&h->end_req, 0, __ATOMIC_ACQ_REL)) {
      if (!h->started && h->rejoin) {             /* ended while paused: the phone's game ends here */
        h->rejoin = 0;
        free(h->lc.state); h->lc.state = NULL; h->lc.state_n = 0;
        ev(h, PTH_EV_ENDED, -1, (int)PTH_E_HOST, NULL);
      } else end_game(h, PTH_E_HOST);
    }
    advance(h);
    const double t = now_s();
    if (h->c.kind == PTH_KIND_LOCKSTEP) {
      if (h->ls.starting && t - h->ls.start_t > 30.0) {
        h->ls.starting = 0;
        if (!h->c.no_resync) ls_reset_xfer(h);
        SFAIL(h, h->c.no_resync ? "lockstep start timed out waiting for players to be ready"
                                : "lockstep start timed out waiting for options/state/ack");
      }
      if (h->started && h->ls.resync_phase != LS_RS_IDLE && t - h->ls.resync_t > 30.0) {
        LOG(h, "lockstep resync timed out at frame %u", h->ls.resync_frame);
        end_game(h, PTH_E_DESYNC);
      }
    }
    if (t - last_lcheck >= 1.0) { last_lcheck = t; listener_check(h, 0); }
    for (int i = 0; i < MAXC; i++) {
      struct conn *c = &h->cn[i];
      if (c->st == C_FREE) continue;
      /* silence limits: playing 10 s; a console still connecting / uploading (a slow Wi-Fi, 32 MiB game) 120 s;
       * a ready console waits for START as long as its core keeps answering pings (its frontend menu stops them) */
      const double lim = c->st == C_PLAY ? 10.0 : c->st == C_READY ? 1800.0 : (c->st == C_PRE || c->st == C_HELLO) ? 20.0 : 120.0;
      if (t - c->last_rx > lim) {
        char why[80];
        snprintf(why, sizeof(why), "no data from the console for %.0f s", lim);
        if (c->st > C_HELLO && c->st < C_PLAY) refuse(h, c, PTH_R_TIMEOUT, why);
        else drop_conn(h, c, "timeout");
        continue;
      }
      if (c->uok && c->st == C_PLAY && conn_gfd(h, c) >= 0 && c->ulast_t > 0 && t - c->ulast_t > 0.02) {
        if (h->c.kind == PTH_KIND_LOCKSTEP) {
          if (c->ulsf[c->ulast % ULS_WIN] == c->ulast) udp_ls_window(h, c, c->ulast);
        } else if (c->utf[c->ulast % UTR] == c->ulast) {
          udp_window(h, c, c->ulast);                 /* nothing new for 20 ms: repeat the newest window */
        }
      }
      if (t - last_ping > 1.0 && c->st > C_HELLO) {
        send_ping(h, c);
      }
      flush(c);
    }
    if (t - last_ping > 1.0) {
      last_ping = t;
      if (h->started && h->delay_auto && !h->pend_delay && h->c.kind != PTH_KIND_SERIAL_RELAY &&
          (h->c.kind == PTH_KIND_LOCKSTEP ? (h->ls.resync_phase == LS_RS_IDLE) : (h->L != NULL))) {
        int all_dyn = 1, any_con = 0;
        for (int i = 0; i < MAXC; i++) {
          if (h->cn[i].st == C_PLAY) {
            any_con = 1;
            if (!(h->cn[i].caps & PTH_CAP_DYN_DELAY)) all_dyn = 0;
          }
        }
        if (any_con && all_dyn) {
          double wrtt = 0.0, wjit = 0.0;
          int want_d = compute_adaptive_delay(h, 0, &wrtt, &wjit);
          uint32_t stall_sum = 0;
          for (unsigned s = 0; s < h->n; s++) stall_sum += h->stalls[s];
          uint32_t new_stalls = stall_sum - h->last_stall_sum;
          h->last_stall_sum = stall_sum;
          /* stalls alone never raise D: a console that is slow to emulate (CPU) stalls at any D, and a bigger D only
           * adds input lag to everyone (field, RG353V at 15 ms/frame: D crept 2 -> 4). D follows the network budget. */
          if (want_d > h->delay) {
            h->delay_up_streak++;
            h->delay_dn_streak = 0;
          } else if (want_d < h->delay) {
            h->delay_dn_streak++;
            h->delay_up_streak = 0;
          } else {
            h->delay_up_streak = 0;
            h->delay_dn_streak = 0;
          }
          if ((want_d > h->delay && h->delay_up_streak >= 2) ||
              (want_d < h->delay && h->delay_dn_streak >= 6)) {
            uint32_t at = (h->c.kind == PTH_KIND_LOCKSTEP ? h->ls.goal : pth_linked_goal(h->L)) + 16;
            uint8_t db[5];
            struct pth_w dw = { db, 0, sizeof(db), 0 };
            pth_w_u32(&dw, at);
            pth_w_u8(&dw, (unsigned)want_d);
            h->pend_delay = want_d;
            h->pend_delay_frame = at;
            h->delay_up_streak = h->delay_dn_streak = 0;
            for (int i = 0; i < MAXC; i++)
              if (h->cn[i].st == C_PLAY) { qsend(h, &h->cn[i], PTH_DELAY, db, dw.n); flush(&h->cn[i]); }
            LOG(h, "adaptive shared delay scheduled: %d -> %d at frame %u (rtt=%.1f ms jitter=%.1f ms stalls=%u)",
                h->delay, want_d, at, wrtt, wjit, new_stalls);
          }
        }
      }
    }
    pthread_mutex_unlock(&h->mu);
  }
  __atomic_store_n(&h->thread_tid, 0, __ATOMIC_RELEASE);
  pthread_mutex_lock(&h->mu);
  end_game(h, PTH_E_HOST);
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st != C_FREE) drop_conn(h, &h->cn[i], "room closed");
  close(h->ufd); if (h->lfd >= 0) close(h->lfd);
  if (h->gfd >= 0) close(h->gfd);
  if (h->lfd_lo >= 0) close(h->lfd_lo);
  if (h->gfd_lo >= 0) close(h->gfd_lo);
  h->ufd = h->lfd = h->gfd = h->lfd_lo = h->gfd_lo = -1;
  h->closed = 1;
  for (int i = 0; i < NDRAIN; i++) if (h->drain[i].fd >= 0) { close(h->drain[i].fd); h->drain[i].fd = -1; }
  pthread_mutex_unlock(&h->mu);
  return 0;
}

void pth_host_stop(struct pth_host *h)
{
  __atomic_store_n(&h->stop, 1, __ATOMIC_RELEASE);
  pth_host_audio_wake(h);
}

static int answer_peer(struct pth_host *h, struct peer *p, int accept)
{
  if (!p || !p->used || !p->asked || p->answered || p->p.state != PTH_PAIR_PENDING) return -1;
  p->answered = 1;
  if (accept) {
    int rc = pth_pair_confirm(&p->p);
    p->next_tick = 0;
    return rc;
  }
  uint8_t out[PTH_PAIR_DGRAM];
  size_t k = pth_pair_reject(&p->p, out);
  if (k) sendto(h->ufd, out, k, 0, (struct sockaddr *)&p->addr, sizeof(p->addr));
  return 0;
}

int pth_host_answer_sid(struct pth_host *h, const char *sid, int accept)
{
  if (!h || !sid || strlen(sid) != 16) return -1;
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  for (int i = 0; i < MAXP; i++) {
    if (h->pr[i].used && h->pr[i].p.have_key && !strcmp(h->pr[i].p.sid, sid)) {
      rc = answer_peer(h, &h->pr[i], accept);
      break;
    }
  }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_answer(struct pth_host *h, int ask_id, int accept)
{
  if (!h || ask_id <= 0) return -1;
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  for (int i = 0; i < MAXP; i++) {
    if (h->pr[i].used && h->pr[i].ask_id == ask_id) {
      rc = answer_peer(h, &h->pr[i], accept);
      break;
    }
  }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_local_key(struct pth_host *h, const uint8_t sid[8], const uint8_t key[32])
{
  if (!h || !sid || !key) return -1;
  int zsid = 1, zkey = 1;
  for (int i = 0; i < 8; i++) if (sid[i]) { zsid = 0; break; }
  for (int i = 0; i < 32; i++) if (key[i]) { zkey = 0; break; }
  if (zsid || zkey) return -1;
  char sidhex[17];
  pth_hex_encode(sid, 8, sidhex);
  pthread_mutex_lock(&h->mu);
  if (__atomic_load_n(&h->stop, __ATOMIC_ACQUIRE) || h->closed) {
    pthread_mutex_unlock(&h->mu);
    return -1;
  }
  int j = -1, old = -1;
  for (int k = 0; k < MAXK; k++) {
    if (h->keys[k].used && h->keys[k].local_only && !strcmp(h->keys[k].sid, sidhex)) { j = k; break; }
    if (!h->keys[k].used) { if (j < 0) j = k; }
    else if (!h->keys[k].local_only && (old < 0 || h->keys[k].t < h->keys[old].t)) old = k;
  }
  if (j < 0) j = old >= 0 ? old : 0;
  h->keys[j].used = 1;
  h->keys[j].pth2_only = 1;
  h->keys[j].legacy_used = 0;
  h->keys[j].local_only = 1;
  h->keys[j].t = now_s();
  snprintf(h->keys[j].sid, sizeof(h->keys[j].sid), "%s", sidhex);
  memcpy(h->keys[j].key, key, 32);
  snprintf(h->keys[j].name, sizeof(h->keys[j].name), "%s", (h->c.name && h->c.name[0]) ? h->c.name : "Phone");
  pthread_mutex_unlock(&h->mu);
  return 0;
}

int pth_host_start_game(struct pth_host *h) { __atomic_store_n(&h->start_req, 1, __ATOMIC_RELEASE); return 0; }
int pth_host_end_game(struct pth_host *h) { __atomic_store_n(&h->end_req, 1, __ATOMIC_RELEASE); return 0; }
int pth_host_pause_for_players(struct pth_host *h) { __atomic_store_n(&h->pause_req, 1, __ATOMIC_RELEASE); return 0; }

int pth_host_solo_state(struct pth_host *h, int save, const char *path)
{
  if (!path || !path[0] || strlen(path) >= sizeof(h->st_path) || !__atomic_load_n(&h->lc.solo_ok, __ATOMIC_ACQUIRE))
    return -1;
  pthread_mutex_lock(&h->st_mu);
  if (h->st_pending) { pthread_mutex_unlock(&h->st_mu); return -1; }
  snprintf(h->st_path, sizeof(h->st_path), "%s", path);
  h->st_save = save ? 1 : 0;
  h->st_result = -1;
  h->st_pending = 1;
  struct timespec dl;
  clock_gettime(CLOCK_REALTIME, &dl);
  dl.tv_sec += 3;
  while (h->st_pending)
    if (pthread_cond_timedwait(&h->st_cond, &h->st_mu, &dl) == ETIMEDOUT) break;
  int rc = h->st_pending ? -1 : h->st_result;
  h->st_pending = 0;                                  /* a late request is dropped */
  pthread_mutex_unlock(&h->st_mu);
  return rc;
}

int pth_host_solo(struct pth_host *h, int op, int value)
{
  struct local *l = &h->lc;
  if (op == PTH_SOLO_QUERY) return __atomic_load_n(&l->solo_ok, __ATOMIC_ACQUIRE) ? 1 : 0;
  if (!__atomic_load_n(&l->solo_ok, __ATOMIC_ACQUIRE)) return -1;
  switch (op) {
  case PTH_SOLO_PAUSE: __atomic_store_n(&l->ctl_pause, value ? 1 : 0, __ATOMIC_RELEASE); return 0;
  case PTH_SOLO_SPEED:
    if (value < 1 || value > PTH_SOLO_SPEED_MAX) return -1;
    __atomic_store_n(&l->ctl_speed, value, __ATOMIC_RELEASE); return 0;
  case PTH_SOLO_RESET: __atomic_store_n(&l->ctl_reset, 1, __ATOMIC_RELEASE); return 0;
  default: return -1;
  }
}

int pth_host_stats(struct pth_host *h, struct pth_player_stats *out, int max)
{
  pthread_mutex_lock(&h->mu);
  int n = 0;
  for (int i = 0; i < MAXC && n < max; i++) {
    struct conn *c = &h->cn[i];
    if (c->st <= C_HELLO || c->slot < 0) continue;
    struct pth_player_stats *s = &out[n++];
    memset(s, 0, sizeof(*s));
    s->slot = c->slot;
    s->state = c->st == C_PLAY ? 4 : c->st == C_READY ? 3 : c->st >= C_CORE ? 2 : 1;
    snprintf(s->name, sizeof(s->name), "%s", c->name);
    snprintf(s->build, sizeof(s->build), "%s", c->build);
    if (h->started && c->slot < (int)h->n) {
      s->frame = h->frames[c->slot];
      s->resyncs = h->resyncs[c->slot];
      s->lead = h->c.kind == PTH_KIND_LOCKSTEP ? h->ls.goal : (h->L ? pth_linked_goal(h->L) : 0);
      s->stalls = h->stalls[c->slot];
      s->stall_ms = h->stall_ms[c->slot];
    }
    s->rtt_ms = c->rtt_ms;
    s->jitter_ms = c->jitter_ms;
    s->delay = (unsigned)h->delay;
  }
  if (h->lc.on && n < max) {
    struct pth_player_stats *s = &out[n++];
    memset(s, 0, sizeof(*s));
    s->slot = h->lc.slot;
    s->state = h->lc.live ? 4 : 3;
    snprintf(s->name, sizeof(s->name), "%s", h->lc.name);
    snprintf(s->build, sizeof(s->build), "%s", h->lc.build);
    if (h->lc.live) {
      s->frame = h->frames[h->lc.slot];
      s->lead = h->c.kind == PTH_KIND_LOCKSTEP ? h->ls.goal : (h->L ? pth_linked_goal(h->L) : 0);
      s->stalls = h->stalls[h->lc.slot];
      s->stall_ms = h->stall_ms[h->lc.slot];
    }
    s->delay = (unsigned)h->delay;
  }
  pthread_mutex_unlock(&h->mu);
  return n;
}

void pth_host_set_delay(struct pth_host *h, int d)
{
  if (!h || h->started || h->ls.starting) return;
  if (d == 0) { h->delay_auto = 1; h->delay = 0; }
  else if (d >= 1 && d <= PTH_AUTO_DELAY_MAX) { h->delay_auto = 0; h->delay = d; }
}

int pth_host_thread_id(const struct pth_host *h)
{
  return h ? __atomic_load_n((int *)(uintptr_t)&h->thread_tid, __ATOMIC_ACQUIRE) : 0;
}

/* ---------------------------------------------------------------- local player API */
static void local_clear(struct pth_host *h)
{
  struct local *l = &h->lc;
  if (l->on && !h->c.keep_content && l->rom_path[0]) unlink(l->rom_path);
  free(l->rom); free(l->save); free(l->state); free(l->save_out); free(l->opts);
  memset(l, 0, sizeof(*l));
  l->nopts = -1;
}

static uint8_t *dup_n(const uint8_t *p, size_t n)
{
  uint8_t *d = n ? malloc(n) : NULL;
  if (d) memcpy(d, p, n);
  return d;
}

int pth_host_local_slot(struct pth_host *h)
{
  if (!h) return -1;
  pthread_mutex_lock(&h->mu);
  const int r = h->lc.on ? h->lc.slot : -1;
  pthread_mutex_unlock(&h->mu);
  return r;
}

int pth_host_add_local(struct pth_host *h, const struct pth_local_cfg *cfg)
{
  if (!h) return -1;
  if (h->c.kind != PTH_KIND_LINKED) return -6;        /* Phase 1 lockstep rooms are relay-only */
  if (!cfg || !cfg->rom) return -1;
  if (cfg->rom_size < 0xC0 || cfg->rom_size > PTH_MAX_ROM || pth_gba_header_ok(cfg->rom, cfg->rom_size))
    return -5;                                        /* not a GBA game (size 0xC0..32 MiB, header check) */
  if (cfg->state && (!cfg->state_size || cfg->state_size > PTH_MAX_STATE)) return -1;
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  struct local *l = &h->lc;
  const struct pth_trusted_core *te = NULL;
  char core[512] = "";
  if (h->started || l->on) goto out;
  rc = -2;
  if (cfg->core_path && *cfg->core_path) {
    if (!pth_core_trusted(h->c.trusted, h->c.ntrusted, cfg->core_path, h->c.abi, NULL, &te))
      snprintf(core, sizeof(core), "%s", cfg->core_path);
  } else {
    for (unsigned i = 0; i < h->c.ntrusted && !te; i++) {
      const struct pth_trusted_core *t = &h->c.trusted[i];
      const char *b = h->c.bundled_core && !strcmp(t->abi, h->c.abi) ? h->c.bundled_core(h->c.ctx, t->build_id) : NULL;
      if (b && !pth_core_trusted(h->c.trusted, h->c.ntrusted, b, h->c.abi, t->build_id, &te))
        snprintf(core, sizeof(core), "%s", b);
    }
  }
  if (!te) goto out;
  rc = -3;
  for (int i = 0; i < MAXC; i++)
    if (h->cn[i].st > C_HELLO && h->cn[i].link_abi != te->link_abi) goto out;
  rc = -4;
  const int slot = 0;                                  /* the phone's player is always Player 1 */
  {
    const int max = h->c.max_players >= 2 && h->c.max_players <= 4 ? h->c.max_players : 4;
    int used = 0, mover = -1;
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st > C_HELLO && h->cn[i].slot >= 0) { used++; if (h->cn[i].slot == 0) mover = i; }
    if (used >= max) goto out;
    if (mover >= 0) {                                  /* a console joined first: it moves to the next free slot */
      for (int s = 1; s < max; s++) {
        int taken = 0;
        for (int i = 0; i < MAXC; i++) if (h->cn[i].st > C_HELLO && h->cn[i].slot == s) taken = 1;
        if (!taken) { h->cn[mover].slot = s; break; }
      }
    }
  }
  memset(l, 0, sizeof(*l));
  l->rom = dup_n(cfg->rom, cfg->rom_size); l->rom_n = cfg->rom_size;
  l->save = dup_n(cfg->save, cfg->save ? cfg->save_size : 0); l->save_n = l->save ? cfg->save_size : 0;
  l->state = dup_n(cfg->state, cfg->state ? cfg->state_size : 0); l->state_n = l->state ? cfg->state_size : 0;
  l->save_out = dup_n(cfg->save, cfg->save ? cfg->save_size : 0); l->save_out_n = l->save_out ? cfg->save_size : 0;
  rc = -1;
  if (!l->rom || (cfg->state && !l->state)) { local_clear(h); goto out; }
  pth_sha256(l->rom, l->rom_n, l->rom_sha);
  snprintf(l->name, sizeof(l->name), "%s", cfg->name && *cfg->name ? cfg->name : "Phone");
  snprintf(l->build, sizeof(l->build), "%s", te->build_id);
  snprintf(l->core, sizeof(l->core), "%s", core);
  l->link_abi = te->link_abi;
  l->explicit_in = cfg->explicit_input != 0;
  l->slot = slot;
  l->nopts = -1;
  if (local_rom_file(h)) { local_clear(h); goto out; }
  l->on = 1;
  rc = slot;
  roster(h);
out:
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_remove_local(struct pth_host *h)
{
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  if (!h->started && h->lc.on) { local_clear(h); roster(h); rc = 0; }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_local_input(struct pth_host *h, uint32_t frame, uint32_t buttons)
{
  struct local *l = &h->lc;
  if (!__atomic_load_n(&l->live, __ATOMIC_ACQUIRE) || !l->explicit_in) return -1;
  const uint32_t qt = __atomic_load_n(&l->qt, __ATOMIC_RELAXED), qh = __atomic_load_n(&l->qh, __ATOMIC_ACQUIRE);
  if (frame < qt) return 0;
  if (frame != qt || qt - qh >= LQ) return -1;
  l->q[qt % LQ] = buttons & 0xFFFF;
  __atomic_store_n(&l->qt, qt + 1, __ATOMIC_RELEASE);
  return 0;
}

int64_t pth_host_local_next_frame(const struct pth_host *h)
{
  return __atomic_load_n(&h->lc.live, __ATOMIC_ACQUIRE) ? (int64_t)__atomic_load_n(&h->lc.qt, __ATOMIC_ACQUIRE) : -1;
}

void pth_host_local_pad(struct pth_host *h, uint32_t buttons) { __atomic_store_n(&h->lc.pad, buttons, __ATOMIC_RELEASE); }

size_t pth_host_local_save(struct pth_host *h, void *buf, size_t cap)
{
  pthread_mutex_lock(&h->mu);
  size_t n = 0;
  const void *src = NULL;
  if (h->lc.on && h->lc.live && h->inst[h->lc.slot]) src = h->c.be->save_mem(h->inst[h->lc.slot], &n);
  else if (h->lc.on) { src = h->lc.save_out; n = h->lc.save_out_n; }
  if (!src) n = 0;
  if (src && buf) memcpy(buf, src, n < cap ? n : cap);
  pthread_mutex_unlock(&h->mu);
  return n;
}

int pth_host_room_game(struct pth_host *h, uint8_t sha[32])
{
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  if (h->c.kind == PTH_KIND_LOCKSTEP) {
    if (h->ls.ident_set) { memcpy(sha, h->ls.rom_sha, 32); rc = 0; }
  } else if (h->c.kind == PTH_KIND_SERIAL_RELAY) {
    static const uint8_t zero[32] = { 0 };
    for (int i = 0; i < MAXC && rc; i++)
      if (h->cn[i].st > C_HELLO && h->cn[i].slot >= 0 && memcmp(h->cn[i].rom_sha, zero, 32) != 0) {
        memcpy(sha, h->cn[i].rom_sha, 32);
        rc = 0;
      }
  } else {
    if (h->lc.on) { memcpy(sha, h->lc.rom_sha, 32); rc = 0; }
    for (int i = 0; i < MAXC && rc; i++)
      if (h->cn[i].rom_path[0]) { memcpy(sha, h->cn[i].rom_sha, 32); rc = 0; }
  }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_room_sys(struct pth_host *h, char *out, size_t cap)
{
  if (!h || !out || !cap) return 0;
  pthread_mutex_lock(&h->mu);
  int n = snprintf(out, cap, "%s", h->sys_id);
  pthread_mutex_unlock(&h->mu);
  if (n < 0) { out[0] = 0; return 0; }
  return (size_t)n < cap ? n : (int)(cap - 1);
}

int pth_host_set_tap(struct pth_host *h, int slot, int mode)
{
  if (slot < 0 || slot >= PTH_MAX_PLAYERS || mode < PTH_TAP_OFF || mode > PTH_TAP_HALF) return -1;
  pthread_mutex_lock(&h->mu);
  int rc = 0;
  if (h->started && slot >= (int)h->n) rc = -1;
  else if (!(h->lc.live && slot == h->lc.slot)) {
    h->tap[slot] = mode;
    if (h->started && h->fn_hl[slot]) h->fn_hl[slot](mode ? 0 : 1);
    if (h->started && h->c.be->set_headless) h->c.be->set_headless(h->inst[slot], mode ? 0 : 1, 1);
  }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

void pth_host_set_frame_cb(struct pth_host *h, void (*cb)(void *ctx, int slot), void *ctx)
{
  if (!h) return;
  if (!cb) {
    __atomic_store_n(&h->frame_cb, (uintptr_t)0, __ATOMIC_RELEASE);
    __atomic_store_n(&h->frame_cb_ctx, (uintptr_t)0, __ATOMIC_RELAXED);
  } else {
    __atomic_store_n(&h->frame_cb_ctx, (uintptr_t)ctx, __ATOMIC_RELEASE);
    __atomic_store_n(&h->frame_cb, (uintptr_t)cb, __ATOMIC_RELEASE);
  }
}

int pth_host_frame(struct pth_host *h, int slot, void *buf, size_t cap, struct pth_frame_info *fi)
{
  if (slot < 0 || slot >= PTH_MAX_PLAYERS || !buf || !fi) return -1;
  struct vframe *v = &h->vf[slot];
  int rc = -1;
  pthread_mutex_lock(&v->cons_mu);
  if (__atomic_load_n(&v->mail, __ATOMIC_ACQUIRE) & 1u) {
    uint32_t prev = __atomic_exchange_n(&v->mail, ((uint32_t)v->cons << 1) | 0u, __ATOMIC_ACQ_REL);
    v->cons = (int)(prev >> 1);
  }
  const struct vslot *sl = &v->slot[v->cons];
  if (sl->w && sl->seq == fi->seq) rc = 0;
  else if (sl->w && sl->buf && (size_t)sl->w * sl->h * 2 <= cap) {
    memcpy(buf, sl->buf, (size_t)sl->w * sl->h * 2);
    fi->seq = sl->seq; fi->frame = sl->frame; fi->w = sl->w; fi->h = sl->h; fi->pitch = (size_t)sl->w * 2;
    fi->fmt = PTH_PIX_RGB565;
    rc = 1;
  }
  pthread_mutex_unlock(&v->cons_mu);
  return rc;
}

size_t pth_host_audio_queued(const struct pth_host *h)
{
  const struct local *l = &h->lc;
  const uint32_t rd = __atomic_load_n((uint32_t *)(uintptr_t)&l->ard, __ATOMIC_ACQUIRE);
  const uint32_t wr = __atomic_load_n((uint32_t *)(uintptr_t)&l->awr, __ATOMIC_ACQUIRE);
  return (size_t)(wr - rd);
}

size_t pth_host_audio_discard(struct pth_host *h, size_t frames)
{
  struct local *l = &h->lc;
  const uint32_t rd = l->ard, wr = __atomic_load_n(&l->awr, __ATOMIC_ACQUIRE);
  size_t avail = (size_t)(wr - rd);
  if (frames > avail) frames = avail;
  __atomic_store_n(&l->ard, rd + (uint32_t)frames, __ATOMIC_RELEASE);
  return frames;
}

void pth_host_audio_wake(struct pth_host *h)
{
  if (!h) return;
  pthread_mutex_lock(&h->amu);
  __atomic_store_n(&h->awake, 1, __ATOMIC_RELEASE);
  pthread_cond_broadcast(&h->acond);
  pthread_mutex_unlock(&h->amu);
}

size_t pth_host_audio_read(struct pth_host *h, int16_t *dst, size_t max_frames)
{
  struct local *l = &h->lc;
  const uint32_t rd = l->ard, wr = __atomic_load_n(&l->awr, __ATOMIC_ACQUIRE);
  size_t n = (size_t)(wr - rd);
  if (n > max_frames) n = max_frames;
  for (size_t i = 0; i < n; i++) {
    const size_t k = ((size_t)(rd + i) & (ARING - 1)) * 2;
    dst[i * 2] = h->aring[k]; dst[i * 2 + 1] = h->aring[k + 1];
  }
  __atomic_store_n(&l->ard, rd + (uint32_t)n, __ATOMIC_RELEASE);
  return n;
}

size_t pth_host_audio_read_wait(struct pth_host *h, int16_t *dst, size_t max_frames, int timeout_ms)
{
  if (!h || !dst || !max_frames) return 0;
  size_t n = pth_host_audio_read(h, dst, max_frames);
  if (n > 0 || timeout_ms <= 0) return n;
  pthread_mutex_lock(&h->amu);
  __atomic_add_fetch(&h->awaiters, 1, __ATOMIC_SEQ_CST);
  if (pth_host_audio_queued(h) == 0 && !__atomic_load_n(&h->stop, __ATOMIC_ACQUIRE) &&
      !__atomic_load_n(&h->awake, __ATOMIC_ACQUIRE)) {
    struct timespec dl;
    clock_gettime(CLOCK_MONOTONIC, &dl);
    int64_t ns = (int64_t)dl.tv_nsec + (int64_t)timeout_ms * 1000000LL;
    dl.tv_sec += (time_t)(ns / 1000000000LL);
    dl.tv_nsec = (long)(ns % 1000000000LL);
    while (pth_host_audio_queued(h) == 0 && !__atomic_load_n(&h->stop, __ATOMIC_ACQUIRE) &&
           !__atomic_load_n(&h->awake, __ATOMIC_ACQUIRE)) {
      if (pthread_cond_timedwait(&h->acond, &h->amu, &dl) == ETIMEDOUT) break;
    }
  }
  __atomic_store_n(&h->awake, 0, __ATOMIC_RELAXED);
  __atomic_sub_fetch(&h->awaiters, 1, __ATOMIC_RELAXED);
  pthread_mutex_unlock(&h->amu);
  return pth_host_audio_read(h, dst, max_frames);
}

unsigned pth_host_audio_rate(const struct pth_host *h) { return __atomic_load_n(&h->lc.rate, __ATOMIC_RELAXED); }

#define MAXOPT 128
static void probe_local_options(struct pth_host *h)
{
  struct local *l = &h->lc;
  l->nopts = 0;
  if (!l->on || h->started || !h->c.be || !h->c.be->open || !h->c.be->options || !h->c.be->close) return;
  char slotlib[600], err[256] = "";
  snprintf(slotlib, sizeof(slotlib), "%s/slots/p_probe.so", h->c.cache_dir);
  if (copy_file(l->core, slotlib) || pth_core_trusted(h->c.trusted, h->c.ntrusted, slotlib, h->c.abi, NULL, NULL))
    return;
  void *inst = h->c.be->open(h->c.be->ctx, 0, slotlib, err, sizeof(err));
  if (!inst) return;
  struct pth_option *o = malloc(sizeof(*o) * MAXOPT);
  if (o) {
    int n = h->c.be->options(inst, o, MAXOPT);
    if (n > 0) {
      free(l->opts);
      l->opts = o;
      l->nopts = n;
    } else {
      free(o);
    }
  }
  h->c.be->close(inst);
}

static void local_pend_put(struct local *l, const char *key, const char *value)
{
  unsigned i;
  for (i = 0; i < l->npend; i++) if (!strcmp(l->pend[i].k, key)) break;
  if (i == l->npend) {
    if (l->npend >= NPEND) return;
    l->npend++;
    snprintf(l->pend[i].k, sizeof(l->pend[i].k), "%s", key);
  }
  snprintf(l->pend[i].v, sizeof(l->pend[i].v), "%s", value);
}

int pth_host_core_options(struct pth_host *h, struct pth_option *out, int max)
{
  if (!h || !out || max <= 0) return -1;
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  if (h->lc.live && h->inst[h->lc.slot] && h->c.be->options) {
    rc = h->c.be->options(h->inst[h->lc.slot], out, max);
  } else if (h->lc.on && h->c.be && h->c.be->options) {
    struct local *l = &h->lc;
    if (l->nopts < 0) probe_local_options(h);
    if (l->opts && l->nopts > 0) {
      int n = l->nopts < max ? l->nopts : max;
      memcpy(out, l->opts, sizeof(*out) * (size_t)n);
      for (int i = 0; i < n; i++) {
        out[i].locked = 0; /* all options can be set before the game starts */
        for (unsigned j = 0; j < l->npend; j++)
          if (!strcmp(out[i].key, l->pend[j].k)) {
            snprintf(out[i].cur, sizeof(out[i].cur), "%s", l->pend[j].v);
            break;
          }
      }
      rc = n;
    }
  }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_set_core_option(struct pth_host *h, const char *key, const char *value)
{
  if (!key || !value || strlen(key) >= 48 || strlen(value) >= 48) return -1;
  pthread_mutex_lock(&h->mu);
  struct local *l = &h->lc;
  int rc = -3;
  if (!l->on) goto out;
  if (!l->live) {                                  /* the core is not open yet: kept, applied at its start */
    rc = -1;
    unsigned i;
    for (i = 0; i < l->npend; i++) if (!strcmp(l->pend[i].k, key)) break;
    if (i == l->npend && l->npend >= NPEND) goto out;
    local_pend_put(l, key, value);
    rc = 0;
    goto out;
  }
  rc = -1;
  void *inst = h->inst[l->slot];
  if (!inst || !h->c.be->options || !h->c.be->set_option) goto out;
  struct pth_option *o = malloc(sizeof(*o) * MAXOPT);
  if (!o) goto out;
  const int n = h->c.be->options(inst, o, MAXOPT);
  for (int i = 0; i < n; i++)
    if (!strcmp(o[i].key, key)) {
      rc = o[i].locked ? -2 : h->c.be->set_option(inst, key, value);
      if (rc == 0) local_pend_put(l, key, value);
      break;
    }
  free(o);
out:
  pthread_mutex_unlock(&h->mu);
  return rc;
}

void pth_host_free(struct pth_host *h)
{
  if (!h) return;
  memset(h->keys, 0, sizeof(h->keys));
  local_clear(h);
  ls_reset_xfer(h);
  for (int i = 0; i < PTH_MAX_PLAYERS; i++) {
    for (int k = 0; k < 3; k++) free(h->vf[i].slot[k].buf);
    pthread_mutex_destroy(&h->vf[i].cons_mu);
  }
  pthread_cond_destroy(&h->acond);
  pthread_mutex_destroy(&h->amu);
  pthread_mutex_destroy(&h->mu);
  pthread_mutex_destroy(&h->st_mu);
  pthread_cond_destroy(&h->st_cond);
  free(h);
}
