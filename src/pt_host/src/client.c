/* Console side of a phone room (see pth_client.h). */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_pair.h"
#include "pth_proto.h"

#define TRING 256
#define PTH_CLIENT_MAX_IN       ((size_t)PTH_MAX_BODY * 2 + 65536)
#define PTH_CLIENT_MAX_OUT      ((size_t)40u << 20)
#define PTH_CLIENT_MAX_OUT_IDLE ((size_t)4u << 20)

struct pth_client {
  struct pth_client_cfg c;
  int fd, phase;
  struct pth_chan ch;
  uint8_t *in; size_t in_n, in_cap;
  uint8_t *out; size_t out_n, out_cap;
  uint8_t hello_body[400]; size_t hello_len;
  uint8_t need_nonce, core_sent, core_have, rom_sent, state_sent;
  char err[200];
  int pct;
  size_t up_total;
  unsigned players, slot, delay, hash_every;
  uint8_t *tx[TRING]; size_t txn[TRING], txcap[TRING]; uint32_t txf[TRING];
  unsigned pend_delay; uint32_t pend_delay_frame;
  uint8_t *rs; uint32_t rs_total, rs_got, rs_frame; int rs_ready;
  unsigned notice; char ntext[128];
  uint32_t in_first; uint16_t in_buf[16]; unsigned in_cnt;
  uint32_t in_next;            /* first frame whose input was not sent yet */
  int eof;
  int got_msg;                 /* the phone sent at least one message (it knows this pairing) */
};

static void fail(struct pth_client *c, const char *fmt, const char *a)
{
  snprintf(c->err, sizeof(c->err), fmt, a ? a : "");
  c->phase = PTH_C_FAILED;
  if (c->fd >= 0) { close(c->fd); c->fd = -1; }
}

static int qsend(struct pth_client *c, uint8_t type, const void *b, size_t n)
{
  if (c->fd < 0 || c->need_nonce || n > PTH_MAX_BODY) return -1;
  const size_t lim = c->phase == PTH_C_UPLOADING ? PTH_CLIENT_MAX_OUT : PTH_CLIENT_MAX_OUT_IDLE;
  if (c->out_n > lim || n + PTH_OVERHEAD > lim - c->out_n) return -1;
  size_t need = c->out_n + n + PTH_OVERHEAD;
  if (need > c->out_cap) {
    size_t cap = c->out_cap ? c->out_cap * 2 : 65536;
    while (cap < need) cap *= 2;
    if (cap > lim) cap = lim;
    uint8_t *p = realloc(c->out, cap);
    if (!p) return -1;
    c->out = p; c->out_cap = cap;
  }
  size_t k = pth_seal(&c->ch, type, b, n, c->out + c->out_n, c->out_cap - c->out_n);
  if (!k) return -1;
  c->out_n += k;
  return 0;
}

static void flush(struct pth_client *c)
{
  while (c->out_n && c->fd >= 0) {
    ssize_t k = send(c->fd, c->out, c->out_n, MSG_NOSIGNAL | MSG_DONTWAIT);
    if (k <= 0) break;
    memmove(c->out, c->out + k, c->out_n - (size_t)k);
    c->out_n -= (size_t)k;
  }
  if (c->out_n == 0 && c->out_cap > (1u << 20)) {
    free(c->out);
    c->out = NULL;
    c->out_cap = 0;
  }
  if (c->phase == PTH_C_UPLOADING && c->up_total > 0) {
    size_t sent = c->out_n < c->up_total ? c->up_total - c->out_n : 0;
    int p = (int)(sent * 100 / c->up_total);
    if (p > 100) p = 100;
    if (p > c->pct) c->pct = p;
  }
}

struct pth_client *pth_client_new(const struct pth_client_cfg *cfg)
{
  struct pth_client *c = calloc(1, sizeof(*c));
  if (!c) return NULL;
  c->c = *cfg;
  c->fd = socket(AF_INET, SOCK_STREAM, 0);
  if (c->fd < 0) { fail(c, "socket", NULL); return c; }
  int one = 1;
  setsockopt(c->fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET;
  a.sin_port = htons((uint16_t)(cfg->port ? cfg->port : PTH_PORT));
  a.sin_addr.s_addr = inet_addr(cfg->host);
  if (connect(c->fd, (struct sockaddr *)&a, sizeof(a))) { fail(c, "cannot reach the phone (%s)", strerror(errno)); return c; }
  fcntl(c->fd, F_SETFL, fcntl(c->fd, F_GETFL) | O_NONBLOCK);
  uint8_t sha[32] = { 0 };
  uint64_t csize = 0;
  if (cfg->core_path) {
    extern int pth_file_sha256(const char *, uint8_t *, uint64_t *);
    if (pth_file_sha256(cfg->core_path, sha, &csize)) memset(sha, 0, 32), csize = 0;
  }
  struct pth_w w = { c->hello_body, 0, sizeof(c->hello_body), 0 };
  pth_w_u16(&w, PTH_VERSION); pth_w_str(&w, cfg->name ? cfg->name : "console"); pth_w_str(&w, cfg->build_id ? cfg->build_id : "");
  pth_w_u32(&w, cfg->link_abi); pth_w_bytes(&w, sha, 32); pth_w_u32(&w, (uint32_t)csize);
  /* caps: the console follows pth_client_delay_at every frame (phone_room.c), so the server may change D mid-game */
  pth_w_u8(&w, PTH_CAP_DYN_DELAY);
  if (w.err) { fail(c, "bad hello%s", NULL); return c; }
  c->hello_len = w.n;
  uint8_t pre[12];
  memcpy(pre, "PTH2", 4);
  memcpy(pre + 4, cfg->sid, 8);
  if (send(c->fd, pre, 12, MSG_NOSIGNAL) != 12) { fail(c, "send", NULL); return c; }
  c->need_nonce = 1;
  c->phase = PTH_C_CONNECTING;
  return c;
}

static int upload_file(struct pth_client *c, uint8_t type, const char *path)
{
  FILE *f = fopen(path, "rb");
  if (!f) return -1;
  uint8_t *b = malloc(PTH_CHUNK + 4);
  if (!b) { fclose(f); return -1; }
  uint32_t off = 0;
  size_t k;
  int rc = 0;
  while ((k = fread(b + 4, 1, PTH_CHUNK, f)) > 0) {
    if ((uint64_t)off + k > PTH_MAX_CORE) { rc = -1; break; }
    b[0] = (uint8_t)(off >> 24); b[1] = (uint8_t)(off >> 16); b[2] = (uint8_t)(off >> 8); b[3] = (uint8_t)off;
    if (qsend(c, type, b, k + 4)) { rc = -1; break; }
    off += (uint32_t)k;
  }
  free(b);
  fclose(f);
  return rc;
}

static int upload_mem(struct pth_client *c, uint8_t type, const uint8_t *d, size_t n, int with_total)
{
  uint8_t *b = malloc(PTH_CHUNK + 8);
  if (!b) return -1;
  int rc = 0;
  for (size_t off = 0; off < n; off += PTH_CHUNK) {
    size_t k = n - off < PTH_CHUNK ? n - off : PTH_CHUNK;
    struct pth_w w = { b, 0, PTH_CHUNK + 8, 0 };
    if (with_total) pth_w_u32(&w, (uint32_t)n);
    pth_w_u32(&w, (uint32_t)off);
    pth_w_bytes(&w, d + off, k);
    if (qsend(c, type, b, w.n)) { rc = -1; break; }
  }
  free(b);
  return rc;
}

static int send_state(struct pth_client *c)
{
  return upload_mem(c, PTH_STATE, c->c.state, c->c.state_size, 1);
}

static void on_msg(struct pth_client *c, uint8_t t, const uint8_t *b, size_t n)
{
  struct pth_r r = { b, n, 0, 0 };
  switch (t) {
  case PTH_WELCOME:
    if (c->phase != PTH_C_CONNECTING) return;
    c->phase = PTH_C_UPLOADING;
    c->pct = 0;
    c->up_total = 0;
    return;
  case PTH_CORE_NEED:
    if (c->phase != PTH_C_UPLOADING || c->core_sent || c->core_have) return;
    c->core_sent = 1;
    if (!c->c.core_path || upload_file(c, PTH_CORE_CHUNK, c->c.core_path)) fail(c, "the phone needs this core's Android build%s", NULL);
    else c->up_total = c->out_n;
    return;
  case PTH_CORE_HAVE: {
    if (c->phase != PTH_C_UPLOADING || c->core_have) return;
    c->core_have = 1;
    uint8_t sha[32], b2[128];
    pth_sha256(c->c.rom, c->c.rom_size, sha);
    struct pth_w w = { b2, 0, sizeof(b2), 0 };
    pth_w_bytes(&w, sha, 32); pth_w_u32(&w, (uint32_t)c->c.rom_size); pth_w_str(&w, c->c.title ? c->c.title : "");
    if (qsend(c, PTH_ROM_OFFER, b2, w.n)) fail(c, "output overflow%s", NULL);
    return;
  }
  case PTH_ROM_NEED:
    if (c->phase != PTH_C_UPLOADING || !c->core_have || c->rom_sent || c->state_sent) return;
    c->rom_sent = 1;
    if (upload_mem(c, PTH_ROM_CHUNK, c->c.rom, c->c.rom_size, 0)) { fail(c, "output overflow%s", NULL); return; }
    c->pct = 0;
    c->up_total = c->out_n;
    return;
  case PTH_ROM_HAVE:
    if (c->phase != PTH_C_UPLOADING || !c->core_have || c->state_sent) return;
    c->state_sent = 1;
    if (send_state(c)) { fail(c, "output overflow%s", NULL); return; }
    if (!c->up_total) { c->pct = 0; c->up_total = c->out_n; }
    return;
  case PTH_STATE_HAVE:
    if (c->phase != PTH_C_UPLOADING || !c->state_sent) return;
    if (qsend(c, PTH_READY, NULL, 0)) { fail(c, "output overflow%s", NULL); return; }
    c->pct = 100;
    c->up_total = 0;
    c->phase = PTH_C_READY;
    return;
  case PTH_START:
    c->players = pth_r_u8(&r); c->slot = pth_r_u8(&r); c->delay = pth_r_u8(&r); c->hash_every = pth_r_u16(&r);
    if (r.err || c->players < 1 || c->players > 4 || c->delay < 1 || c->delay > 8) { fail(c, "bad start%s", NULL); return; }
    for (int i = 0; i < TRING; i++) { c->txn[i] = 0; c->txf[i] = UINT32_MAX; }
    c->pend_delay = 0; c->pend_delay_frame = 0;
    c->phase = PTH_C_PLAYING;
    c->in_next = c->delay;                  /* frames 0..delay-1 have no buttons on both sides */
    return;
  case PTH_DELAY: {
    uint32_t at = pth_r_u32(&r);
    unsigned nd = pth_r_u8(&r);
    if (!r.err && nd >= 1 && nd <= 8) {
      c->pend_delay_frame = at;
      c->pend_delay = nd;
    }
    return;
  }
  case PTH_TRANSCRIPT: {
    uint32_t f = pth_r_u32(&r);
    if (r.err) return;
    const unsigned k = f % TRING;
    const size_t body_n = n - 4;
    if (body_n + 1 > c->txcap[k]) {
      size_t cap = body_n + 64;
      if (cap < 256) cap = 256;
      uint8_t *p = realloc(c->tx[k], cap);
      if (!p) return;
      c->tx[k] = p;
      c->txcap[k] = cap;
    }
    if (body_n) memcpy(c->tx[k], b + 4, body_n);
    c->txn[k] = body_n;
    c->txf[k] = f;
    return;
  }
  case PTH_RESYNC: {
    uint32_t f = pth_r_u32(&r), total = pth_r_u32(&r), off = pth_r_u32(&r);
    if (r.err || total < 4 || total > PTH_MAX_STATE + 4096) return;
    if (off == 0) { free(c->rs); c->rs = malloc(total); c->rs_total = total; c->rs_got = 0; c->rs_frame = f; c->rs_ready = 0; }
    if (!c->rs || f != c->rs_frame || off != c->rs_got || (uint64_t)off + (n - 12) > c->rs_total) return;
    memcpy(c->rs + off, b + 12, n - 12);
    c->rs_got += (uint32_t)(n - 12);
    if (c->rs_got == c->rs_total) c->rs_ready = 1;
    return;
  }
  case PTH_NOTICE:
    c->notice = pth_r_u16(&r);
    pth_r_str(&r, c->ntext, sizeof(c->ntext));
    return;
  case PTH_REFUSE: {
    char text[200];
    pth_r_u16(&r);
    pth_r_str(&r, text, sizeof(text));
    fail(c, "refused: %s", text);
    return;
  }
  case PTH_END:
    c->phase = PTH_C_ENDED;
    return;
  case PTH_PING: {
    if (qsend(c, PTH_PONG, b, n < 8 ? n : 8)) fail(c, "output overflow%s", NULL);
    return;
  }
  default:
    return;   /* ROSTER and future messages */
  }
}

int pth_client_poll(struct pth_client *c, int timeout_ms)
{
  if (c->fd < 0) return c->phase;
  if (c->in_cnt) {                                    /* inputs batched within one poll */
    uint8_t b[64];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u32(&w, c->in_first); pth_w_u8(&w, c->in_cnt);
    for (unsigned i = 0; i < c->in_cnt; i++) pth_w_u16(&w, c->in_buf[i]);
    if (qsend(c, PTH_INPUT, b, w.n)) { fail(c, "output overflow%s", NULL); return c->phase; }
    c->in_cnt = 0;
  }
  flush(c);
  struct pollfd pf = { c->fd, POLLIN | (c->out_n ? POLLOUT : 0), 0 };
  if (poll(&pf, 1, timeout_ms) <= 0) return c->phase;
  if (pf.revents & POLLOUT) flush(c);
  if (!(pf.revents & (POLLIN | POLLHUP | POLLERR))) return c->phase;
  for (;;) {
    if (c->in_n + 65536 > c->in_cap && c->in_cap < PTH_CLIENT_MAX_IN) {
      size_t cap = c->in_cap ? c->in_cap * 2 : 262144;
      if (cap > PTH_CLIENT_MAX_IN) cap = PTH_CLIENT_MAX_IN;
      uint8_t *p = realloc(c->in, cap);
      if (!p) { fail(c, "memory%s", NULL); return c->phase; }
      c->in = p; c->in_cap = cap;
    }
    if (c->in_n >= c->in_cap) break;                  /* parse buffered frames before reading more */
    ssize_t k = recv(c->fd, c->in + c->in_n, c->in_cap - c->in_n, MSG_DONTWAIT);
    if (k == 0) { c->eof = 1; break; }
    if (k < 0) {
      if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) c->eof = 1;   /* reset: same as a close */
      break;
    }
    c->in_n += (size_t)k;
  }
  size_t pos = 0;
  if (c->need_nonce) {
    if (c->in_n >= 4 && memcmp(c->in, "PTH2", 4) != 0) { fail(c, "bad message from the phone%s", NULL); return c->phase; }
    if (c->in_n >= 20) {
      uint8_t subkey[32];
      pth_hkdf_sha256(c->c.key, 32, c->in + 4, 16, (const uint8_t *)"PTH2 conn", 9, subkey, sizeof(subkey));
      pth_chan_init(&c->ch, subkey, 0);
      memset(subkey, 0, sizeof(subkey));
      pos = 20;
      c->need_nonce = 0;
      if (qsend(c, PTH_HELLO, c->hello_body, c->hello_len)) { fail(c, "output overflow%s", NULL); return c->phase; }
      flush(c);
    }
  }
  if (!c->need_nonce) {
    for (;;) {
      size_t used; uint8_t t; const uint8_t *body; size_t bl;
      int rc = pth_open(&c->ch, c->in + pos, c->in_n - pos, &used, &t, &body, &bl);
      if (rc < 0) { fail(c, "bad message from the phone%s", NULL); return c->phase; }
      if (rc == 0) break;
      pos += used;
      c->got_msg = 1;
      on_msg(c, t, body, bl);
      if (c->fd < 0) return c->phase;
    }
  }
  memmove(c->in, c->in + pos, c->in_n - pos);
  c->in_n -= pos;
  if (c->in_n >= PTH_CLIENT_MAX_IN) { fail(c, "input overflow%s", NULL); return c->phase; }
  if (c->eof && c->fd >= 0) {               /* after the last messages (a REFUSE says why) */
    if (c->phase == PTH_C_ENDED) { close(c->fd); c->fd = -1; }
    else if (!c->got_msg) fail(c, "the phone does not know this pairing (pair this console again in the app)%s", NULL);
    else if (c->phase == PTH_C_PLAYING) fail(c, "the phone closed the room%s", NULL);
    else if (c->phase != PTH_C_ENDED) fail(c, "the phone closed the connection before the game started%s", NULL);
    else { close(c->fd); c->fd = -1; }
    return c->phase;
  }
  flush(c);
  return c->phase;
}

int pth_client_phase(const struct pth_client *c) { return c->phase; }
const char *pth_client_error(const struct pth_client *c) { return c->err; }
int pth_client_upload_percent(const struct pth_client *c) { return c->pct; }

int pth_client_start_info(const struct pth_client *c, unsigned *players, unsigned *slot, unsigned *delay, unsigned *hash_every)
{
  if (c->phase != PTH_C_PLAYING && c->phase != PTH_C_ENDED) return -1;
  *players = c->players; *slot = c->slot; *delay = c->delay; *hash_every = c->hash_every;
  return 0;
}

unsigned pth_client_delay_at(struct pth_client *c, uint32_t frame)
{
  if (c->pend_delay && frame >= c->pend_delay_frame) {
    c->delay = c->pend_delay;
    c->pend_delay = 0;
  }
  return c->delay;
}

int pth_client_transcript(struct pth_client *c, uint32_t f, const uint8_t **d, size_t *n)
{
  const unsigned k = f % TRING;
  if (c->txf[k] != f || !c->tx[k]) return 0;
  *d = c->tx[k];
  *n = c->txn[k];
  return 1;
}

int pth_client_resync(struct pth_client *c, uint32_t *frame, const uint8_t **st, size_t *sn, const uint8_t **ls, size_t *ln)
{
  if (!c->rs_ready || !c->rs || c->rs_total < 4) { c->rs_ready = 0; return 0; }
  const uint32_t ssz = (uint32_t)c->rs[0] << 24 | (uint32_t)c->rs[1] << 16 | (uint32_t)c->rs[2] << 8 | (uint32_t)c->rs[3];
  if (ssz > c->rs_total - 4) { c->rs_ready = 0; return 0; }
  c->rs_ready = 0;
  *frame = c->rs_frame;
  *st = c->rs + 4; *sn = ssz;
  *ls = c->rs + 4 + ssz; *ln = c->rs_total - 4 - ssz;
  return 1;
}

void pth_client_input(struct pth_client *c, uint32_t frame, uint16_t buttons)
{
  if (c->in_cnt && (c->in_first + c->in_cnt != frame || c->in_cnt >= 16)) {
    uint8_t b[64];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u32(&w, c->in_first); pth_w_u8(&w, c->in_cnt);
    for (unsigned i = 0; i < c->in_cnt; i++) pth_w_u16(&w, c->in_buf[i]);
    qsend(c, PTH_INPUT, b, w.n);
    c->in_cnt = 0;
  }
  if (!c->in_cnt) c->in_first = frame;
  c->in_buf[c->in_cnt++] = buttons;
  c->in_next = frame + 1;
  pth_client_poll(c, 0);                            /* goes out at once */
}

void pth_client_hash(struct pth_client *c, uint32_t frame, uint64_t hash)
{
  uint8_t b[12];
  struct pth_w w = { b, 0, sizeof(b), 0 };
  pth_w_u32(&w, frame); pth_w_u64(&w, hash);
  qsend(c, PTH_HASH, b, w.n);
}

uint32_t pth_client_next_input(const struct pth_client *c) { return c->in_next; }

unsigned pth_client_notice(struct pth_client *c, char *text, size_t cap)
{
  unsigned n = c->notice;
  if (n && text && cap) snprintf(text, cap, "%s", c->ntext);
  c->notice = 0;
  return n;
}

void pth_client_free(struct pth_client *c)
{
  if (!c) return;
  if (c->fd >= 0) {
    if (!c->need_nonce) { qsend(c, PTH_BYE, NULL, 0); flush(c); }
    close(c->fd);
  }
  for (int i = 0; i < TRING; i++) free(c->tx[i]);
  free(c->in); free(c->out); free(c->rs);
  memset(c->ch.key, 0, sizeof(c->ch.key));
  memset(c->c.key, 0, sizeof(c->c.key));
  free(c);
}

/* ---------------------------------------------------------------- pairing helper */
static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

int pth_client_pair(const char *host, int port, const char *name, int timeout_ms, uint8_t sid[8], uint8_t key[32])
{
  int fd = socket(AF_INET, SOCK_DGRAM, 0);
  if (fd < 0) return -1;
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET;
  a.sin_port = htons((uint16_t)(port ? port : PTH_PAIR_PORT));
  a.sin_addr.s_addr = inet_addr(host);
  struct pth_pair p;
  if (pth_pair_init(&p, name, 1)) { close(fd); return -1; }
  const double end = now_s() + timeout_ms / 1000.0;
  double next = 0;
  int rc = -1;
  while (now_s() < end) {
    if (now_s() >= next) {
      uint8_t out[2][PTH_PAIR_DGRAM];
      size_t m = pth_pair_tick(&p, out);
      for (size_t j = 0; j < m; j++) sendto(fd, out[j], p.lens[j], 0, (struct sockaddr *)&a, sizeof(a));
      next = now_s() + 0.3;
    }
    struct pollfd pf = { fd, POLLIN, 0 };
    if (poll(&pf, 1, 50) > 0) {
      uint8_t buf[PTH_PAIR_DGRAM + 1], out[PTH_PAIR_DGRAM];
      ssize_t k = recv(fd, buf, sizeof(buf), 0);
      if (k > 0) {
        size_t r = pth_pair_on_message(&p, buf, (size_t)k, out);
        if (r) sendto(fd, out, r, 0, (struct sockaddr *)&a, sizeof(a));
        if (p.state == PTH_PAIR_PENDING) pth_pair_confirm(&p);
      }
    }
    if (p.state == PTH_PAIR_CONFIRMED) {
      /* one more round so the server sees our confirm too */
      uint8_t out[2][PTH_PAIR_DGRAM];
      size_t m = pth_pair_tick(&p, out);
      for (size_t j = 0; j < m; j++) sendto(fd, out[j], p.lens[j], 0, (struct sockaddr *)&a, sizeof(a));
      struct timespec ts = { 0, 300000000 };
      nanosleep(&ts, NULL);
      m = pth_pair_tick(&p, out);
      for (size_t j = 0; j < m; j++) sendto(fd, out[j], p.lens[j], 0, (struct sockaddr *)&a, sizeof(a));
      pth_hex_decode(p.sid, 16, sid, 8);
      memcpy(key, p.key, 32);
      rc = 0;
      break;
    }
    if (p.state == PTH_PAIR_REJECTED || p.state == PTH_PAIR_FAILED) break;
  }
  close(fd);
  return rc;
}
