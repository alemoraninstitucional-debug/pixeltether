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
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "pt_host.h"
#include "pth_crypto.h"
#include "pth_pair.h"

#define MAXC 8                 /* connections (4 players + joiners being refused) */
#define MAXP 8                 /* pairing peers */
#define MAXK 32                /* paired sessions kept (reused by every connection of a console, LRU) */
#define KEY_LIFE (12 * 3600.0) /* a pairing stays valid this long while the room is open */
#define NDRAIN 8               /* refused connections being closed gently (see refuse()) */
#define HRING 64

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

enum { C_FREE = 0, C_PRE, C_HELLO, C_CORE, C_ROM, C_STATE, C_READY, C_PLAY, C_GONE };

struct conn {
  int fd, st, slot;
  struct pth_chan ch;
  uint8_t *in; size_t in_n, in_cap;
  uint8_t *out; size_t out_n, out_cap;
  char name[32], build[64];
  char sid[17];                /* pairing session of this connection */
  int quiet;                   /* the reason was already reported (refusal) */
  uint32_t link_abi;
  uint8_t core_sha[32]; uint32_t core_size;
  char core_path[512];
  FILE *up; char up_path[512]; uint32_t up_size, up_got; int up_kind;   /* 1 core, 2 rom */
  uint8_t rom_sha[32]; uint32_t rom_size; char rom_path[512];
  uint8_t *state; uint32_t state_size, state_got;
  double last_rx;
};

struct peer {
  int used;
  struct sockaddr_in addr;
  struct pth_pair p;
  double next_tick, born;
  int asked, answered, stored;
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
  uint32_t awr, ard;                          /* audio ring counters (atomic) */
  unsigned rate;
};

struct vframe { pthread_mutex_t mu; uint8_t *buf; size_t cap; unsigned w, h; uint32_t seq, frame; };

struct pth_host {
  struct pth_host_cfg c;
  struct local lc;
  int tap[PTH_MAX_PLAYERS];
  struct vframe vf[PTH_MAX_PLAYERS];
  int16_t aring[ARING * 2];
  int ufd, lfd, stop, started, start_req, end_req;
  pthread_mutex_t mu;
  struct conn cn[MAXC];
  struct peer pr[MAXP];
  struct { char sid[17]; uint8_t key[32]; char name[25]; int used; double t; } keys[MAXK];
  struct { int fd; double until; } drain[NDRAIN];
  /* game */
  unsigned n;                              /* players in the running game */
  int slot_conn[PTH_MAX_PLAYERS];
  void *inst[PTH_MAX_PLAYERS];
  struct pth_linked *L;
  uint8_t cap[PTH_MAX_PLAYERS][65536];
  uint64_t hh[PTH_MAX_PLAYERS][HRING];     /* host hashes at frames k*hash_every-1 */
  uint32_t hf[PTH_MAX_PLAYERS][HRING];
  int resync[PTH_MAX_PLAYERS];
  unsigned resyncs[PTH_MAX_PLAYERS];
  uint32_t frames[PTH_MAX_PLAYERS];
  int delay;
};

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
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st >= C_HELLO && h->cn[i].slot >= 0) n++;
  if (h->lc.on) n++;
  pth_w_u8(&w, n);
  if (h->lc.on) {
    pth_w_u8(&w, (unsigned)h->lc.slot);
    pth_w_u8(&w, h->lc.live ? 4 : 3);
    pth_w_str(&w, h->lc.name);
  }
  for (int i = 0; i < MAXC; i++) {
    struct conn *c = &h->cn[i];
    if (c->st < C_HELLO || c->slot < 0) continue;
    pth_w_u8(&w, (unsigned)c->slot);
    pth_w_u8(&w, c->st == C_PLAY ? 4 : c->st == C_READY ? 3 : c->st == C_GONE ? 5 : 2);
    pth_w_str(&w, c->name);
  }
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st >= C_HELLO) qsend(h, &h->cn[i], PTH_ROSTER, b, w.n);
  ev(h, PTH_EV_ROSTER, -1, (int)n, NULL);
}

/* ---------------------------------------------------------------- game */
static void *X(struct pth_host *h, unsigned s, const char *name)
{
  return h->c.be->ext ? h->c.be->ext(h->inst[s], name) : NULL;
}

/* newest frame of a tapped slot: copied tightly (RGB565) under the slot's own lock */
static void grab_video(struct pth_host *h, unsigned s, uint32_t f)
{
  const uint16_t *px;
  unsigned w, hh;
  size_t pitch;
  if (!h->c.be->video(h->inst[s], &px, &w, &hh, &pitch) || !w || !hh) return;
  struct vframe *v = &h->vf[s];
  pthread_mutex_lock(&v->mu);
  const size_t need = (size_t)w * hh * 2;
  if (need > v->cap) {
    uint8_t *b = realloc(v->buf, need);
    if (b) { v->buf = b; v->cap = need; }
  }
  if (need <= v->cap) {
    for (unsigned y = 0; y < hh; y++) memcpy(v->buf + (size_t)y * w * 2, px + (size_t)y * pitch, (size_t)w * 2);
    v->w = w; v->h = hh; v->frame = f; v->seq++;
  }
  pthread_mutex_unlock(&v->mu);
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
  __atomic_store_n(&h->lc.awr, wr + (uint32_t)n, __ATOMIC_RELEASE);
}

/* a frame of slot s ended: feed the taps and set the next frame's headless switch */
static void after_frame(struct pth_host *h, unsigned s, uint32_t f)
{
  const int local = __atomic_load_n(&h->lc.live, __ATOMIC_ACQUIRE) && (int)s == h->lc.slot;
  const int mode = local ? PTH_TAP_ALL : h->tap[s];
  if (mode) grab_video(h, s, f);
  if (local) push_audio(h, s);
  hl_fn hl = (hl_fn)X(h, s, "retro_pt_headless");
  if (hl) hl(mode == PTH_TAP_ALL ? 0 : mode == PTH_TAP_HALF ? (int)((f + 1) & 1) : 1);
}

static void on_frame(void *ctx, unsigned s, uint32_t f)
{
  struct pth_host *h = ctx;
  struct conn *c = h->slot_conn[s] >= 0 ? &h->cn[h->slot_conn[s]] : NULL;
  int ovf = 0;
  capd_fn got = (capd_fn)X(h, s, "retro_pt_link_captured");
  size_t len = got ? got(&ovf) : 0;
  h->frames[s] = f + 1;
  after_frame(h, s, f);
  const int is_local = h->lc.live && (int)s == h->lc.slot;
  if (c && c->st == C_PLAY) {
    uint8_t *b = malloc(len + 4);
    if (b) {
      b[0] = f >> 24; b[1] = f >> 16; b[2] = f >> 8; b[3] = f;
      memcpy(b + 4, h->cap[s], len);
      qsend(h, c, PTH_TRANSCRIPT, b, len + 4);
      free(b);
    }
  }
  ((cap_fn)X(h, s, "retro_pt_link_capture"))(h->cap[s], sizeof(h->cap[s]));
  if (is_local) return;                           /* no console copy: no transcript, no hashes, no resync */
  if (ovf) LOG(h, "slot %u: transcript overflow at frame %u", s, f);
  const unsigned K = (unsigned)(h->c.hash_every > 0 ? h->c.hash_every : 60);
  if ((f + 1) % K == 0) {
    const unsigned k = ((f + 1) / K) % HRING;
    h->hh[s][k] = ((hash_fn)X(h, s, "retro_gpsp_twin_hash"))();
    h->hf[s][k] = f;
  }
  if (h->resync[s] && c && c->st == C_PLAY) {
    /* this copy stands at the end of frame f: its state + link position go back to its console */
    h->resync[s] = 0;
    h->resyncs[s]++;
    const size_t ssz = ((ssz_fn)X(h, s, "retro_gpsp_twin_state_size"))();
    const size_t lsz = ((ls_fn)X(h, s, "retro_pt_link_state"))(NULL, 0);
    uint8_t *st = malloc(ssz + lsz + 4);
    if (!st) return;
    ((sv_fn)X(h, s, "retro_gpsp_twin_save"))(st + 4, ssz);
    /* the host copy reloads its own state: both copies restart the frontend-side fractions (audio sample
     * accumulator) at this same instant, as at the session start */
    ((ld_fn)X(h, s, "retro_gpsp_twin_load"))(st + 4, ssz);
    ((ls_fn)X(h, s, "retro_pt_link_state"))(st + 4 + ssz, lsz);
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

static void end_game(struct pth_host *h, unsigned reason)
{
  if (!h->started) return;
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
  for (int s = 0; s < PTH_MAX_PLAYERS; s++) h->tap[s] = 0;
  for (unsigned s = 0; s < h->n; s++) if (h->inst[s]) { h->c.be->close(h->inst[s]); h->inst[s] = NULL; }
  h->started = 0;
  ev(h, PTH_EV_ENDED, -1, (int)reason, NULL);
  if (!h->c.keep_content) {                 /* games are deleted unless "keep for next time" */
    for (int i = 0; i < MAXC; i++) if (h->cn[i].rom_path[0]) { unlink(h->cn[i].rom_path); h->cn[i].rom_path[0] = 0; }
  }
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
  if (l->save) {
    size_t sn = 0;
    void *m = h->c.be->save_mem(h->inst[k], &sn);
    if (m && sn) memcpy(m, l->save, sn < l->save_n ? sn : l->save_n);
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
  ((cap_fn)X(h, (unsigned)k, "retro_pt_link_capture"))(h->cap[k], sizeof(h->cap[k]));
  return 0;
}

static int start_game(struct pth_host *h)
{
  int order[PTH_MAX_PLAYERS], n = 0;
  for (int s = 0; s < PTH_MAX_PLAYERS; s++) {
    if (h->lc.on && h->lc.slot == s) order[n++] = -1;       /* -1: the local player */
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st == C_READY && h->cn[i].slot == s && n < PTH_MAX_PLAYERS) order[n++] = i;
  }
  /* the phone alone is a game (no cable partner); a console alone has nothing to link (its core replays a
   * link of >= 2 sides), so it needs the phone or another console */
  if (n < 1 || (n < 2 && !h->lc.on)) {
    if (n == 1) SFAIL(h, "start: one console alone has nothing to link: add the phone as a player or wait for another console");
    else SFAIL(h, "start: no player is ready");
    return -1;
  }
  h->n = (unsigned)n;
  h->delay = h->delay ? h->delay : 2;
  char err[256];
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
    ((cap_fn)X(h, (unsigned)k, "retro_pt_link_capture"))(h->cap[k], sizeof(h->cap[k]));
  }
  h->L = pth_linked_new(h->c.be, h->inst, h->n, on_frame, h);
  if (!h->L || pth_linked_start(h->L)) goto fail;
  for (unsigned s = 0; s < h->n; s++) {
    for (int f = 0; f < h->delay; f++) pth_linked_input(h->L, s, (uint32_t)f, 0);
    h->frames[s] = 0;
    h->resync[s] = 0;
    memset(h->hf[s], 0xFF, sizeof(h->hf[s]));
  }
  for (unsigned s = 0; s < h->n; s++) {            /* fresh video taps */
    pthread_mutex_lock(&h->vf[s].mu);
    h->vf[s].w = h->vf[s].h = 0;
    pthread_mutex_unlock(&h->vf[s].mu);
  }
  if (h->lc.on) {
    struct local *l = &h->lc;
    __atomic_store_n(&l->ard, __atomic_load_n(&l->awr, __ATOMIC_RELAXED), __ATOMIC_RELEASE);
    __atomic_store_n(&l->qh, (uint32_t)h->delay, __ATOMIC_RELEASE);
    __atomic_store_n(&l->qt, (uint32_t)h->delay, __ATOMIC_RELEASE);
    l->t0 = now_s();
    __atomic_store_n(&l->live, 1, __ATOMIC_RELEASE);
  }
  h->started = 1;
  for (unsigned s = 0; s < h->n; s++) {
    if (h->slot_conn[s] < 0) continue;              /* the local player has no connection */
    struct conn *c = &h->cn[h->slot_conn[s]];
    uint8_t b[8];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u8(&w, h->n); pth_w_u8(&w, s); pth_w_u8(&w, (unsigned)h->delay);
    pth_w_u16(&w, (unsigned)(h->c.hash_every > 0 ? h->c.hash_every : 60));
    pth_w_u8(&w, (1u << h->n) - 1);
    qsend(h, c, PTH_START, b, w.n);
    c->st = C_PLAY;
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
    while (l->qh != qt && !pth_linked_input(h->L, s, l->qh, l->q[l->qh % LQ]))
      __atomic_store_n(&l->qh, l->qh + 1, __ATOMIC_RELEASE);
    return;
  }
  /* paced: the input of frame F is sampled at t0 + (F - delay) frame times, i.e. `delay` frames of input delay */
  const double t = now_s();
  for (int guard = 0; guard < 8; guard++) {
    const uint32_t F = pth_linked_input_upto(h->L, s);
    double due = l->t0 + (double)((int64_t)F - h->delay) * GBA_FRAME_S;
    if (t - due > 0.25) { l->t0 += t - due; due = t; }         /* the host was stalled: do not fast-forward */
    if (t < due || pth_linked_input(h->L, s, F, __atomic_load_n(&l->pad, __ATOMIC_RELAXED) & 0xFFFF)) break;
  }
}

static void advance(struct pth_host *h)
{
  if (!h->started || !h->L) return;
  for (int guard = 0; guard < 8; guard++) {
    feed_local(h);
    int all = 1;
    const uint32_t g = pth_linked_goal(h->L);
    for (unsigned s = 0; s < h->n; s++)
      if ((pth_linked_port(h->L)->active & (1u << s)) && pth_linked_input_upto(h->L, s) <= g) all = 0;
    if (!all) return;
    int rc = pth_linked_step(h->L);
    if (rc == PTH_NEED_INPUT) return;
    if (rc == PTH_STEP_STUCK) { LOG(h, "scheduler stuck at frame %u", g); end_game(h, PTH_E_ERROR); return; }
  }
}

/* ---------------------------------------------------------------- console messages */
static void drop_conn(struct pth_host *h, struct conn *c, const char *why)
{
  if (c->st == C_FREE) return;
  LOG(h, "console %s left (%s)", c->name[0] ? c->name : "?", why);
  if (!c->quiet && c->st < C_READY && strcmp(why, "bye") && strcmp(why, "room closed") && strncmp(why, "replaced", 8))
    ev(h, PTH_EV_ERROR, c->slot, 0, "%s: connection lost before the game (%s)", c->name[0] ? c->name : "console", why);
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
  if (h->started && left + (h->lc.live ? 1 : 0) < (h->n >= 2 ? 2 : 1)) end_game(h, PTH_E_HOST);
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

static int free_slot(struct pth_host *h)
{
  const int max = h->c.max_players >= 2 && h->c.max_players <= 4 ? h->c.max_players : 4;
  for (int s = 0; s < max; s++) {
    int used = h->lc.on && h->lc.slot == s;
    for (int i = 0; i < MAXC; i++) if (h->cn[i].st >= C_HELLO && h->cn[i].slot == s) used = 1;
    if (!used) return s;
  }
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
    if (r.err || ver != PTH_VERSION) return refuse(h, c, PTH_R_VERSION, "protocol version");
    if (h->started) return refuse(h, c, PTH_R_STARTED, "game already started");
    if (name[0]) snprintf(c->name, sizeof(c->name), "%s", name);
    memcpy(c->core_sha, sha, 32);
    for (int i = 0; i < MAXC; i++) {           /* every slot needs the same link rules */
      struct conn *o = &h->cn[i];
      if (o != c && o->st > C_HELLO && o->link_abi != c->link_abi)
        return refuse(h, c, PTH_R_LINK_ABI, "link protocol differs from the other players' core");
    }
    if (h->lc.on && h->lc.link_abi != c->link_abi)
      return refuse(h, c, PTH_R_LINK_ABI, "link protocol differs from the other players' core");
    c->slot = free_slot(h);
    if (c->slot < 0) return refuse(h, c, PTH_R_FULL, "room full");
    uint8_t wb[64];
    struct pth_w w = { wb, 0, sizeof(wb), 0 };
    pth_w_u16(&w, PTH_VERSION); pth_w_u8(&w, (unsigned)c->slot); pth_w_u8(&w, (unsigned)(h->c.max_players ? h->c.max_players : 4));
    pth_w_str(&w, h->c.name ? h->c.name : "phone");
    qsend(h, c, PTH_WELCOME, wb, w.n);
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
    const int kind = t == PTH_CORE_CHUNK ? 1 : 2;
    if (!c->up || c->up_kind != kind || (kind == 1 ? c->st != C_CORE : c->st != C_ROM))
      return refuse(h, c, PTH_R_BAD_ROM, "unexpected upload");
    uint32_t off = pth_r_u32(&r);
    size_t k = n - 4;
    if (r.err || off != c->up_got || (uint64_t)off + k > c->up_size || fwrite(b + 4, 1, k, c->up) != k)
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
    if (c->st != C_STATE) return refuse(h, c, PTH_R_BAD_STATE, "unexpected state");
    uint32_t total = pth_r_u32(&r), off = pth_r_u32(&r);
    size_t k = n - 8;
    if (r.err || total > PTH_MAX_STATE || off != c->state_got || (uint64_t)off + k > total)
      return refuse(h, c, PTH_R_BAD_STATE, "bad state chunk");
    if (!c->state) { c->state = malloc(total); c->state_size = total; if (!c->state) return refuse(h, c, PTH_R_BAD_STATE, "memory"); }
    if (total != c->state_size) return refuse(h, c, PTH_R_BAD_STATE, "state size changed");
    memcpy(c->state + off, b + 8, k);
    c->state_got += (uint32_t)k;
    ev(h, PTH_EV_PROGRESS, c->slot, (int)((uint64_t)c->state_got * 100 / total), "state");
    if (c->state_got == total) qsend(h, c, PTH_STATE_HAVE, NULL, 0);
    return;
  }
  case PTH_READY:
    if (c->st != C_STATE || !c->state || c->state_got != c->state_size) return refuse(h, c, PTH_R_BAD_STATE, "not ready");
    c->st = C_READY;
    roster(h);
    {
      int ready = 0;
      for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_READY) ready++;
      if (h->c.auto_accept && h->c.max_players && ready + (h->lc.on ? 1 : 0) >= h->c.max_players) h->start_req = 1;
    }
    return;
  case PTH_INPUT: {
    if (c->st != C_PLAY || !h->L) return;
    uint32_t first = pth_r_u32(&r);
    unsigned cnt = pth_r_u8(&r);
    for (unsigned i = 0; i < cnt && !r.err; i++) {
      unsigned btn = pth_r_u16(&r);
      if (!r.err) pth_linked_input(h->L, (unsigned)c->slot, first + i, btn);
    }
    return;
  }
  case PTH_HASH: {
    if (c->st != C_PLAY) return;
    uint32_t f = pth_r_u32(&r);
    uint64_t hv = pth_r_u64(&r);
    const unsigned K = (unsigned)(h->c.hash_every > 0 ? h->c.hash_every : 60);
    const unsigned k = ((f + 1) / K) % HRING;
    if (r.err || c->slot < 0) return;
    if (h->hf[c->slot][k] == f && h->hh[c->slot][k] != hv && !h->resync[c->slot]) {
      LOG(h, "%s: hash mismatch at frame %u: resync", c->name, f);
      h->resync[c->slot] = 1;
    }
    return;
  }
  case PTH_PONG:
    return;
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
    if (memcmp(c->in, "PTH1", 4)) return drop_conn(h, c, "bad preamble");
    char sid[17];
    pth_hex_encode(c->in + 4, 8, sid);
    int found = -1;
    const double tn = now_s();
    for (int i = 0; i < MAXK; i++)
      if (h->keys[i].used && tn - h->keys[i].t > KEY_LIFE) h->keys[i].used = 0;
    for (int i = 0; i < MAXK; i++) if (h->keys[i].used && !strcmp(h->keys[i].sid, sid)) found = i;
    if (found < 0) {
      /* nothing sealed can be said without the key: the phone shows why */
      ev(h, PTH_EV_ERROR, -1, 0, "a console tried to join without a valid pairing: pair it again from its app");
      c->quiet = 1;
      return drop_conn(h, c, "unknown session (not paired)");
    }
    /* A pairing is NOT used up by a connection: the console presses R2 again after a refusal, a game or a Wi-Fi
     * hiccup and reconnects with the same session. A stale connection of the same console is replaced. */
    for (int i = 0; i < MAXC; i++)
      if (&h->cn[i] != c && h->cn[i].st >= C_HELLO && !strcmp(h->cn[i].sid, sid)) drop_conn(h, &h->cn[i], "replaced by a new connection of the same console");
    snprintf(c->sid, sizeof(c->sid), "%s", sid);
    pth_chan_init(&c->ch, h->keys[found].key, 1);
    snprintf(c->name, sizeof(c->name), "%s", h->keys[found].name);
    h->keys[found].t = tn;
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
  if (!p) {
    if (!freep) {                              /* table full: the oldest finished pairing makes room */
      for (int i = 0; i < MAXP; i++) {
        struct peer *q = &h->pr[i];
        const int done = q->stored || q->p.state == PTH_PAIR_REJECTED || q->p.state == PTH_PAIR_FAILED;
        if (done && (!freep || q->born < freep->born)) freep = q;
      }
      if (!freep) return;
    }
    p = freep;
    memset(p, 0, sizeof(*p));
    if (pth_pair_init(&p->p, h->c.name, h->c.auto_accept)) return;
    p->used = 1; p->addr = a; p->born = now_s();
  }
  size_t r = pth_pair_on_message(&p->p, buf, (size_t)k, out);
  if (r) sendto(h->ufd, out, r, 0, (struct sockaddr *)&p->addr, sizeof(p->addr));
  if (p->p.state == PTH_PAIR_PENDING && !p->asked) {
    p->asked = 1;
    if (h->c.auto_accept) pth_pair_confirm(&p->p);
    else ev(h, PTH_EV_ASK, (int)(p - h->pr), 0, "%s", p->p.peer_name[0] ? p->p.peer_name : "?");
  }
  p->next_tick = 0;                         /* answer at once */
}

static void pair_tick(struct pth_host *h)
{
  const double t = now_s();
  for (int i = 0; i < MAXP; i++) {
    struct peer *p = &h->pr[i];
    if (!p->used) continue;
    if (p->p.state == PTH_PAIR_CONFIRMED && !p->stored) {
      p->stored = 1;
      ev(h, PTH_EV_LOG, -1, 0, "paired with %s", p->p.peer_name[0] ? p->p.peer_name : "?");
      int j = -1, old = -1;                       /* the same session, else a free entry, else the least recently used */
      for (int i = 0; i < MAXK; i++) {
        if (h->keys[i].used && !strcmp(h->keys[i].sid, p->p.sid)) { j = i; break; }
        if (!h->keys[i].used) { if (j < 0) j = i; }
        else if (old < 0 || h->keys[i].t < h->keys[old].t) old = i;
      }
      if (j < 0) j = old;
      h->keys[j].used = 1;
      h->keys[j].t = t;
      snprintf(h->keys[j].sid, sizeof(h->keys[j].sid), "%s", p->p.sid);
      memcpy(h->keys[j].key, p->p.key, 32);
      snprintf(h->keys[j].name, sizeof(h->keys[j].name), "%s", p->p.peer_name[0] ? p->p.peer_name : "console");
    }
    if (p->p.state == PTH_PAIR_CONFIRMED && p->stored && t - p->born > 10) p->used = 0;   /* answered its retransmissions */
    if (p->p.state == PTH_PAIR_REJECTED || p->p.state == PTH_PAIR_FAILED || t - p->born > 120) {
      if (t - p->born > 10) p->used = 0;
    }
    if (p->used && t >= p->next_tick) {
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
  h->ufd = h->lfd = -1;
  pthread_mutex_init(&h->mu, NULL);
  for (int i = 0; i < MAXC; i++) { h->cn[i].fd = -1; h->cn[i].slot = -1; }
  for (int i = 0; i < NDRAIN; i++) h->drain[i].fd = -1;
  for (int i = 0; i < PTH_MAX_PLAYERS; i++) { h->slot_conn[i] = -1; pthread_mutex_init(&h->vf[i].mu, NULL); }
  char d[600];
  const char *sub[] = { "", "/content", "/cores", "/slots" };
  for (int i = 0; i < 4; i++) { snprintf(d, sizeof(d), "%s%s", cfg->cache_dir, sub[i]); mkdir(d, 0700); }
  return h;
}

static int bind_sock(struct pth_host *h, int type, int port)
{
  int fd = socket(AF_INET, type, 0);
  if (fd < 0) return -1;
  int one = 1;
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET;
  a.sin_port = htons((uint16_t)port);
  a.sin_addr.s_addr = h->c.bind_ip ? inet_addr(h->c.bind_ip) : htonl(INADDR_ANY);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || (type == SOCK_STREAM && listen(fd, 8))) { close(fd); return -1; }
  fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
  return fd;
}

int pth_host_run(struct pth_host *h)
{
  h->ufd = bind_sock(h, SOCK_DGRAM, h->c.pair_port ? h->c.pair_port : PTH_PAIR_PORT);
  h->lfd = bind_sock(h, SOCK_STREAM, h->c.pth_port ? h->c.pth_port : PTH_PORT);
  if (h->ufd < 0 || h->lfd < 0) { ev(h, PTH_EV_ERROR, -1, errno, "cannot open the room ports"); return -1; }
  LOG(h, "room open: pairing udp %d, game tcp %d", h->c.pair_port ? h->c.pair_port : PTH_PAIR_PORT,
      h->c.pth_port ? h->c.pth_port : PTH_PORT);
  double last_ping = now_s();
  while (!__atomic_load_n(&h->stop, __ATOMIC_ACQUIRE)) {
    struct pollfd pf[2 + MAXC];
    int map[2 + MAXC], np = 0;
    pf[np].fd = h->ufd; pf[np].events = POLLIN; map[np++] = -1;
    pf[np].fd = h->lfd; pf[np].events = POLLIN; map[np++] = -2;
    for (int i = 0; i < MAXC; i++)
      if (h->cn[i].st != C_FREE) { pf[np].fd = h->cn[i].fd; pf[np].events = POLLIN | (h->cn[i].out_n ? POLLOUT : 0); map[np++] = i; }
    poll(pf, (nfds_t)np, h->started ? 2 : 50);
    pthread_mutex_lock(&h->mu);
    for (int k = 0; k < np; k++) {
      if (!pf[k].revents) continue;
      if (map[k] == -1) pair_rx(h);
      else if (map[k] == -2) {
        int fd = accept(h->lfd, NULL, NULL);
        if (fd >= 0) {
          int slot = -1;
          for (int i = 0; i < MAXC; i++) if (h->cn[i].st == C_FREE) { slot = i; break; }
          if (slot < 0) close(fd);
          else {
            int one = 1, ka = 15, ki = 5, kc = 3;
            setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
            setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));       /* a console that vanished frees its slot */
            setsockopt(fd, IPPROTO_TCP, TCP_KEEPIDLE, &ka, sizeof(ka));
            setsockopt(fd, IPPROTO_TCP, TCP_KEEPINTVL, &ki, sizeof(ki));
            setsockopt(fd, IPPROTO_TCP, TCP_KEEPCNT, &kc, sizeof(kc));
            fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
            struct conn *c = &h->cn[slot];
            memset(c, 0, sizeof(*c));
            c->fd = fd; c->st = C_PRE; c->slot = -1; c->last_rx = now_s();
          }
        }
      } else {
        struct conn *c = &h->cn[map[k]];
        if (pf[k].revents & (POLLIN | POLLHUP | POLLERR)) on_readable(h, c);
      }
    }
    pair_tick(h);
    drain_run(h);
    if (h->start_req && !h->started) { h->start_req = 0; start_game(h); }
    if (h->end_req) { h->end_req = 0; end_game(h, PTH_E_HOST); }
    advance(h);
    const double t = now_s();
    for (int i = 0; i < MAXC; i++) {
      struct conn *c = &h->cn[i];
      if (c->st == C_FREE) continue;
      /* silence limits: playing 10 s; a console still connecting / uploading (a slow Wi-Fi, 32 MiB game) 120 s;
       * a ready console waits for START as long as its core keeps answering pings (its frontend menu stops them) */
      const double lim = c->st == C_PLAY ? 10.0 : c->st == C_READY ? 1800.0 : c->st == C_PRE ? 20.0 : 120.0;
      if (t - c->last_rx > lim) {
        char why[80];
        snprintf(why, sizeof(why), "no data from the console for %.0f s", lim);
        if (c->st >= C_HELLO && c->st < C_PLAY) refuse(h, c, PTH_R_TIMEOUT, why);
        else drop_conn(h, c, "timeout");
        continue;
      }
      if (t - last_ping > 1.0 && c->st >= C_HELLO) {
        uint8_t b[8];
        struct pth_w w = { b, 0, 8, 0 };
        pth_w_u64(&w, (uint64_t)(t * 1000));
        qsend(h, c, PTH_PING, b, 8);
      }
      flush(c);
    }
    if (t - last_ping > 1.0) last_ping = t;
    pthread_mutex_unlock(&h->mu);
  }
  pthread_mutex_lock(&h->mu);
  end_game(h, PTH_E_HOST);
  for (int i = 0; i < MAXC; i++) if (h->cn[i].st != C_FREE) drop_conn(h, &h->cn[i], "room closed");
  close(h->ufd); close(h->lfd);
  h->ufd = h->lfd = -1;
  for (int i = 0; i < NDRAIN; i++) if (h->drain[i].fd >= 0) { close(h->drain[i].fd); h->drain[i].fd = -1; }
  pthread_mutex_unlock(&h->mu);
  return 0;
}

void pth_host_stop(struct pth_host *h) { __atomic_store_n(&h->stop, 1, __ATOMIC_RELEASE); }

int pth_host_answer(struct pth_host *h, int peer, int accept)
{
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  if (peer >= 0 && peer < MAXP && h->pr[peer].used) {
    struct peer *p = &h->pr[peer];
    if (accept) rc = pth_pair_confirm(&p->p);
    else {
      uint8_t out[PTH_PAIR_DGRAM];
      size_t k = pth_pair_reject(&p->p, out);
      if (k) sendto(h->ufd, out, k, 0, (struct sockaddr *)&p->addr, sizeof(p->addr));
      rc = 0;
    }
  }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_start_game(struct pth_host *h) { h->start_req = 1; return 0; }
int pth_host_end_game(struct pth_host *h) { h->end_req = 1; return 0; }

int pth_host_stats(struct pth_host *h, struct pth_player_stats *out, int max)
{
  pthread_mutex_lock(&h->mu);
  int n = 0;
  for (int i = 0; i < MAXC && n < max; i++) {
    struct conn *c = &h->cn[i];
    if (c->st < C_HELLO || c->slot < 0) continue;
    struct pth_player_stats *s = &out[n++];
    memset(s, 0, sizeof(*s));
    s->slot = c->slot;
    s->state = c->st == C_PLAY ? 4 : c->st == C_READY ? 3 : c->st >= C_CORE ? 2 : 1;
    snprintf(s->name, sizeof(s->name), "%s", c->name);
    if (h->started && c->slot < (int)h->n) {
      s->frame = h->frames[c->slot];
      s->resyncs = h->resyncs[c->slot];
      s->lead = h->L ? pth_linked_goal(h->L) : 0;
    }
    s->delay = (unsigned)h->delay;
  }
  if (h->lc.on && n < max) {
    struct pth_player_stats *s = &out[n++];
    memset(s, 0, sizeof(*s));
    s->slot = h->lc.slot;
    s->state = h->lc.live ? 4 : 3;
    snprintf(s->name, sizeof(s->name), "%s", h->lc.name);
    if (h->lc.live) {
      s->frame = h->frames[h->lc.slot];
      s->lead = h->L ? pth_linked_goal(h->L) : 0;
    }
    s->delay = (unsigned)h->delay;
  }
  pthread_mutex_unlock(&h->mu);
  return n;
}

void pth_host_set_delay(struct pth_host *h, int d) { if (d >= 1 && d <= 4 && !h->started) h->delay = d; }

/* ---------------------------------------------------------------- local player API */
static void local_clear(struct pth_host *h)
{
  struct local *l = &h->lc;
  if (l->on && !h->c.keep_content && l->rom_path[0]) unlink(l->rom_path);
  free(l->rom); free(l->save); free(l->state); free(l->save_out);
  memset(l, 0, sizeof(*l));
}

static uint8_t *dup_n(const uint8_t *p, size_t n)
{
  uint8_t *d = n ? malloc(n) : NULL;
  if (d) memcpy(d, p, n);
  return d;
}

int pth_host_add_local(struct pth_host *h, const struct pth_local_cfg *cfg)
{
  if (!h || !cfg || !cfg->rom) return -1;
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
      if (h->cn[i].st >= C_HELLO && h->cn[i].slot >= 0) { used++; if (h->cn[i].slot == 0) mover = i; }
    if (used >= max) goto out;
    if (mover >= 0) {                                  /* a console joined first: it moves to the next free slot */
      for (int s = 1; s < max; s++) {
        int taken = 0;
        for (int i = 0; i < MAXC; i++) if (h->cn[i].st >= C_HELLO && h->cn[i].slot == s) taken = 1;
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
  snprintf(l->core, sizeof(l->core), "%s", core);
  l->link_abi = te->link_abi;
  l->explicit_in = cfg->explicit_input != 0;
  l->slot = slot;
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

void pth_host_local_pad(struct pth_host *h, uint32_t buttons) { __atomic_store_n(&h->lc.pad, buttons, __ATOMIC_RELAXED); }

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
  if (h->lc.on) { memcpy(sha, h->lc.rom_sha, 32); rc = 0; }
  for (int i = 0; i < MAXC && rc; i++)
    if (h->cn[i].rom_path[0]) { memcpy(sha, h->cn[i].rom_sha, 32); rc = 0; }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_set_tap(struct pth_host *h, int slot, int mode)
{
  if (slot < 0 || slot >= PTH_MAX_PLAYERS || mode < PTH_TAP_OFF || mode > PTH_TAP_HALF) return -1;
  pthread_mutex_lock(&h->mu);
  int rc = 0;
  if (h->started && slot >= (int)h->n) rc = -1;
  else if (!(h->lc.live && slot == h->lc.slot)) {
    h->tap[slot] = mode;
    hl_fn hl = h->started ? (hl_fn)X(h, (unsigned)slot, "retro_pt_headless") : NULL;
    if (hl) hl(mode ? 0 : 1);
  }
  pthread_mutex_unlock(&h->mu);
  return rc;
}

int pth_host_frame(struct pth_host *h, int slot, void *buf, size_t cap, struct pth_frame_info *fi)
{
  if (slot < 0 || slot >= PTH_MAX_PLAYERS || !buf || !fi) return -1;
  struct vframe *v = &h->vf[slot];
  int rc = -1;
  pthread_mutex_lock(&v->mu);
  if (v->w && v->seq == fi->seq) rc = 0;
  else if (v->w && (size_t)v->w * v->h * 2 <= cap) {
    memcpy(buf, v->buf, (size_t)v->w * v->h * 2);
    fi->seq = v->seq; fi->frame = v->frame; fi->w = v->w; fi->h = v->h; fi->pitch = (size_t)v->w * 2;
    fi->fmt = PTH_PIX_RGB565;
    rc = 1;
  }
  pthread_mutex_unlock(&v->mu);
  return rc;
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

unsigned pth_host_audio_rate(const struct pth_host *h) { return __atomic_load_n(&h->lc.rate, __ATOMIC_RELAXED); }

#define MAXOPT 128
int pth_host_core_options(struct pth_host *h, struct pth_option *out, int max)
{
  pthread_mutex_lock(&h->mu);
  int rc = -1;
  if (h->lc.live && h->inst[h->lc.slot] && h->c.be->options) rc = h->c.be->options(h->inst[h->lc.slot], out, max);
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
    if (i == l->npend) {
      if (l->npend >= NPEND) goto out;
      l->npend++;
      snprintf(l->pend[i].k, sizeof(l->pend[i].k), "%s", key);
    }
    snprintf(l->pend[i].v, sizeof(l->pend[i].v), "%s", value);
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
  local_clear(h);
  for (int i = 0; i < PTH_MAX_PLAYERS; i++) { free(h->vf[i].buf); pthread_mutex_destroy(&h->vf[i].mu); }
  pthread_mutex_destroy(&h->mu);
  free(h);
}
