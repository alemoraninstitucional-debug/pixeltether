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

#define TRING 256
#define SER_RING 1024
#define PTH_CLIENT_MAX_IN       ((size_t)PTH_MAX_BODY * 2 + 65536)
#define PTH_CLIENT_MAX_OUT      ((size_t)40u << 20)
#define PTH_CLIENT_MAX_OUT_IDLE ((size_t)4u << 20)

struct pth_client {
  struct pth_client_cfg c;
  int fd, phase;
  struct pth_chan ch;
  uint8_t *in; size_t in_n, in_cap;
  uint8_t *out; size_t out_n, out_cap;
  int ls_up_busy;                /* a lockstep state upload is still draining: the (larger) upload limit applies to inputs sent meanwhile */
  uint8_t hello_body[512]; size_t hello_len;
  uint8_t connecting, need_nonce, core_sent, core_have, rom_sent, state_sent;
  char err[200];
  unsigned refuse_code;
  int welcome_slot;
  int pct;
  size_t up_total;
  unsigned players, slot, delay, hash_every, active_mask;
  uint8_t *tx[TRING]; size_t txn[TRING], txcap[TRING]; uint32_t txf[TRING];
  unsigned pend_delay; uint32_t pend_delay_frame;
  uint8_t *rs; uint32_t rs_total, rs_got, rs_frame; int rs_ready;
  unsigned notice; char ntext[128];
  uint32_t in_first; uint16_t in_buf[16]; unsigned in_cnt;
  uint32_t in_next;            /* first frame whose input was not sent yet */
  int eof;
  int got_msg;                 /* the phone sent at least one message (it knows this pairing) */
  /* PTU1 side channel (pth_proto.h) */
  int ufd;
  uint64_t utok, utx, urx;
  uint8_t ukey[32];
  uint16_t hist[64]; uint32_t hist_first, hist_upto;   /* inputs sent, repeated in every PTU_INPUT */
  double u_hello_t, u_input_t;
  uint32_t delay_at_seen;      /* newest PTH_DELAY boundary taken (TCP or UDP) */
  /* lockstep mode (cfg.lockstep != 0) */
  int ls_mode;
  uint8_t ls_pad_bytes;
  uint16_t ls_fps_x100;
  uint32_t ls_req_frame; unsigned ls_req_reason; int ls_req_pending;
  char *ls_opts; uint32_t ls_opts_total, ls_opts_got; int ls_opts_ready;
  uint8_t *ls_st; uint32_t ls_st_total, ls_st_got, ls_st_frame; int ls_st_ready;
  uint8_t ls_m[TRING][4 * PTH_LS_MAX_PAD]; uint32_t ls_mf[TRING];
  uint32_t ls_in_first; uint8_t ls_in_buf[16][PTH_LS_MAX_PAD]; unsigned ls_in_cnt;
  uint8_t ls_hist[64][PTH_LS_MAX_PAD];
  /* serial relay mode (cfg.serial != 0, GB/GBC) */
  int ser_mode;
  uint8_t ser_q[SER_RING][3];  /* {kind, data, flag} */
  unsigned ser_qh, ser_qt, ser_qn;
  char ser_ptid[PTH_SER_MAX_DATA + 1];
  size_t ser_ptid_len;
  int ser_ptid_ready;
};

static void fail(struct pth_client *c, const char *fmt, const char *a)
{
  snprintf(c->err, sizeof(c->err), fmt, a ? a : "");
  c->phase = PTH_C_FAILED;
  if (c->fd >= 0) { close(c->fd); c->fd = -1; }
}

static int qsend(struct pth_client *c, uint8_t type, const void *b, size_t n)
{
#ifdef PTH_TEST_HOOKS
  if ((type == PTH_INPUT || type == PTH_LS_INPUT) && c->ufd >= 0 && getenv("PTH_TEST_NO_TCP_INPUT")) return 0;   /* tests: inputs by UDP only */
#endif
  if (c->fd < 0 || c->need_nonce || n > PTH_MAX_BODY) return -1;
  const size_t lim = (c->phase == PTH_C_UPLOADING || (c->ls_mode && (type == PTH_LS_STATE_UP || c->ls_up_busy)))
                     ? PTH_CLIENT_MAX_OUT : PTH_CLIENT_MAX_OUT_IDLE;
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
  if (c->out_n == 0) c->ls_up_busy = 0;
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
  c->ufd = -1;
  c->welcome_slot = -1;
  c->ls_mode = cfg->lockstep != 0;
  c->ser_mode = (!c->ls_mode && cfg->serial != 0);
  c->ls_pad_bytes = cfg->pad_bytes ? cfg->pad_bytes : 2;
  c->need_nonce = 1;
  for (int i = 0; i < TRING; i++) { c->txf[i] = UINT32_MAX; c->ls_mf[i] = UINT32_MAX; }
  c->fd = socket(AF_INET, SOCK_STREAM, 0);
  if (c->fd < 0) { fail(c, "socket", NULL); return c; }
  tune_game_socket(c->fd);
  if (c->ser_mode) fcntl(c->fd, F_SETFL, fcntl(c->fd, F_GETFL) | O_NONBLOCK);
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET;
  a.sin_port = htons((uint16_t)(cfg->port ? cfg->port : PTH_PORT));
  a.sin_addr.s_addr = inet_addr(cfg->host);
  int crc = connect(c->fd, (struct sockaddr *)&a, sizeof(a));
  if (crc != 0) {
    if (c->ser_mode && errno == EINPROGRESS) {
      c->connecting = 1;
    } else {
      fail(c, "cannot reach the phone (%s)", strerror(errno));
      return c;
    }
  }
  if (!c->ser_mode) fcntl(c->fd, F_SETFL, fcntl(c->fd, F_GETFL) | O_NONBLOCK);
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
  if (c->ls_mode || c->ser_mode) {
    uint8_t abi = cfg->abi_id;
    if (!abi) {
#if defined(__aarch64__)
      abi = 1;
#elif defined(__arm__)
      abi = 2;
#elif defined(__x86_64__)
      abi = 3;
#endif
    }
    if (c->ls_mode) {
      pth_w_u8(&w, PTH_CAP_DYN_DELAY | PTH_CAP_UDP | PTH_CAP_LOCKSTEP);
      pth_w_str(&w, cfg->sys_id ? cfg->sys_id : "");
    } else {
      pth_w_u8(&w, PTH_CAP_SERIAL);
      pth_w_str(&w, (cfg->sys_id && cfg->sys_id[0]) ? cfg->sys_id : "gb");
    }
    pth_w_str(&w, cfg->core_ident ? cfg->core_ident : "");
    pth_w_bytes(&w, cfg->rom_sha, 32);
    pth_w_bytes(&w, cfg->bios_sha, 32);
    pth_w_u8(&w, c->ls_mode ? c->ls_pad_bytes : 0);
    pth_w_u8(&w, abi);
  } else {
    pth_w_u8(&w, PTH_CAP_DYN_DELAY | PTH_CAP_UDP);
  }
  if (w.err) { fail(c, "bad hello%s", NULL); return c; }
  c->hello_len = w.n;
  if (!c->connecting) {
    uint8_t pre[12];
    memcpy(pre, "PTH2", 4);
    memcpy(pre + 4, cfg->sid, 8);
    if (send(c->fd, pre, 12, MSG_NOSIGNAL) != 12) { fail(c, "send", NULL); return c; }
  }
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

/* a transcript from TCP or UDP: kept unless that ring entry already holds this frame or a newer one (the other
 * transport's late copy must not overwrite it) */
static void store_transcript(struct pth_client *c, uint32_t f, const uint8_t *d, size_t body_n)
{
  if (c->phase != PTH_C_PLAYING) return;
  const unsigned k = f % TRING;
  if (c->txf[k] != UINT32_MAX && c->txf[k] >= f) return;
  if (body_n + 1 > c->txcap[k]) {
    size_t cap = body_n + 64;
    if (cap < 256) cap = 256;
    uint8_t *p = realloc(c->tx[k], cap);
    if (!p) return;
    c->tx[k] = p;
    c->txcap[k] = cap;
  }
  if (body_n) memcpy(c->tx[k], d, body_n);
  c->txn[k] = body_n;
  c->txf[k] = f;
}

static void store_ls_inputs(struct pth_client *c, uint32_t f, unsigned np, unsigned pb, const uint8_t *d)
{
  if (c->phase != PTH_C_PLAYING || np != c->players || pb != c->ls_pad_bytes) return;
  const unsigned k = f % TRING;
  if (c->ls_mf[k] != UINT32_MAX && c->ls_mf[k] >= f) return;
  memcpy(c->ls_m[k], d, (size_t)np * pb);
  c->ls_mf[k] = f;
}

#ifdef PTH_TEST_HOOKS
static int udp_test_drop(void)                    /* tests: PTH_TEST_UDP_LOSS=<percent> drops datagrams on send */
{
  const char *e = getenv("PTH_TEST_UDP_LOSS");
  return e && (rand() % 100) < atoi(e);
}
#else
#define udp_test_drop() 0
#endif

static void udp_send(struct pth_client *c, uint8_t type, const void *body, size_t n)
{
  uint8_t out[PTU_MAX];
  const size_t k = pth_udp_seal(c->ukey, 'c', c->utok, ++c->utx, type, body, n, out, sizeof(out));
  if (k && !udp_test_drop()) send(c->ufd, out, k, MSG_DONTWAIT | MSG_NOSIGNAL);
}

/* PTU1: a UDP socket "connected" to the phone's game port; the phone learns our address from the first datagram */
static void udp_open(struct pth_client *c, uint64_t tok, unsigned port)
{
  int fd = socket(AF_INET, SOCK_DGRAM, 0);
  if (fd < 0) return;
  int tos = 0xB8, prio = 6;
  setsockopt(fd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
  setsockopt(fd, SOL_SOCKET, SO_PRIORITY, &prio, sizeof(prio));
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET;
  a.sin_port = htons((uint16_t)(port ? port : PTH_PORT));
  a.sin_addr.s_addr = inet_addr(c->c.host);
  if (connect(fd, (struct sockaddr *)&a, sizeof(a))) { close(fd); return; }
  fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
  c->ufd = fd;
  c->utok = tok; c->utx = 0; c->urx = 0;
  pth_udp_key(c->ch.key, c->ukey);
  for (int i = 0; i < 3; i++) udp_send(c, PTU_HELLO, NULL, 0);
  c->u_hello_t = 0;
}

static void udp_send_inputs(struct pth_client *c)
{
  if (c->ufd < 0 || c->hist_upto <= c->hist_first) return;
  uint32_t first = c->hist_upto - c->hist_first > 32 ? c->hist_upto - 32 : c->hist_first;
  uint8_t b[8 + 64];
  struct pth_w w = { b, 0, sizeof(b), 0 };
  pth_w_u32(&w, first); pth_w_u8(&w, c->hist_upto - first);
  for (uint32_t f = first; f < c->hist_upto; f++) pth_w_u16(&w, c->hist[f % 64]);
  if (!w.err) udp_send(c, PTU_INPUT, b, w.n);
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  c->u_input_t = ts.tv_sec + ts.tv_nsec / 1e9;
}

static void udp_send_ls_inputs(struct pth_client *c)
{
  if (c->ufd < 0 || c->hist_upto <= c->hist_first || !c->ls_pad_bytes) return;
  uint32_t first = c->hist_upto - c->hist_first > 32 ? c->hist_upto - 32 : c->hist_first;
  uint8_t b[6 + 32 * PTH_LS_MAX_PAD];
  struct pth_w w = { b, 0, sizeof(b), 0 };
  pth_w_u32(&w, first);
  pth_w_u8(&w, (unsigned)(c->hist_upto - first));
  pth_w_u8(&w, c->ls_pad_bytes);
  for (uint32_t f = first; f < c->hist_upto; f++)
    pth_w_bytes(&w, c->ls_hist[f % 64], c->ls_pad_bytes);
  if (!w.err) udp_send(c, PTU_LS_INPUT, b, w.n);
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  c->u_input_t = ts.tv_sec + ts.tv_nsec / 1e9;
}

static void udp_rx(struct pth_client *c)
{
  for (int guard = 0; guard < 64; guard++) {
    uint8_t buf[PTU_MAX + 1];
    ssize_t k = recv(c->ufd, buf, sizeof(buf), MSG_DONTWAIT);
    if (k <= 0) return;
    uint64_t seq; uint8_t type; const uint8_t *body; size_t bl;
    if (pth_udp_token(buf, (size_t)k) != c->utok) continue;
    if (pth_udp_open(c->ukey, 'h', buf, (size_t)k, &seq, &type, &body, &bl) || seq <= c->urx) continue;
    c->urx = seq;
    if (c->phase != PTH_C_PLAYING) continue;
    if (type == PTU_TRANSCRIPT && !c->ls_mode) {
      struct pth_r r = { body, bl, 0, 0 };
      if (pth_r_u8(&r) & 1) {
        uint32_t at = pth_r_u32(&r);
        unsigned nd = pth_r_u8(&r);
        if (!r.err && nd >= 1 && nd <= 8 && at >= c->delay_at_seen && !(c->pend_delay == 0 && nd == c->delay && at == c->delay_at_seen)) {
          c->pend_delay_frame = at; c->pend_delay = nd; c->delay_at_seen = at;
        }
      }
      unsigned cnt = pth_r_u8(&r);
      for (unsigned i = 0; i < cnt && !r.err; i++) {
        uint32_t f = pth_r_u32(&r);
        unsigned len = pth_r_u16(&r);
        const uint8_t *d = pth_r_bytes(&r, len);
        if (!r.err) store_transcript(c, f, d, len);
      }
    } else if (type == PTU_LS_INPUTS && c->ls_mode) {
      struct pth_r r = { body, bl, 0, 0 };
      if (pth_r_u8(&r) & 1) {
        uint32_t at = pth_r_u32(&r);
        unsigned nd = pth_r_u8(&r);
        if (!r.err && nd >= 1 && nd <= 8 && at >= c->delay_at_seen && !(c->pend_delay == 0 && nd == c->delay && at == c->delay_at_seen)) {
          c->pend_delay_frame = at; c->pend_delay = nd; c->delay_at_seen = at;
        }
      }
      unsigned np = pth_r_u8(&r);
      unsigned pb = pth_r_u8(&r);
      unsigned cnt = pth_r_u8(&r);
      if (!r.err && np <= 4 && pb <= PTH_LS_MAX_PAD) {
        for (unsigned i = 0; i < cnt && !r.err; i++) {
          uint32_t f = pth_r_u32(&r);
          const uint8_t *d = pth_r_bytes(&r, (size_t)np * pb);
          if (!r.err) store_ls_inputs(c, f, np, pb, d);
        }
      }
    }
  }
}

static void on_msg(struct pth_client *c, uint8_t t, const uint8_t *b, size_t n)
{
  struct pth_r r = { b, n, 0, 0 };
  switch (t) {
  case PTH_WELCOME: {
    if (c->phase != PTH_C_CONNECTING) return;
    unsigned ver = pth_r_u16(&r);
    unsigned slot = pth_r_u8(&r);
    unsigned maxp = pth_r_u8(&r);
    (void)ver; (void)maxp;
    if (!r.err) c->welcome_slot = (int)slot;
    if (c->ls_mode || c->ser_mode) {
      if (qsend(c, PTH_READY, NULL, 0)) { fail(c, "output overflow%s", NULL); return; }
      c->pct = 100;
      c->up_total = 0;
      c->phase = PTH_C_READY;
      return;
    }
    c->phase = PTH_C_UPLOADING;
    c->pct = 0;
    c->up_total = 0;
    return;
  }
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
    c->active_mask = (r.i < r.n) ? pth_r_u8(&r) : ((1u << c->players) - 1);
    if (c->ls_mode && r.i < r.n) {
      c->ls_pad_bytes = (uint8_t)pth_r_u8(&r);
      c->ls_fps_x100 = (uint16_t)pth_r_u16(&r);
    }
    if (r.err || c->players < 1 || c->players > 4 || c->delay < 1 || c->delay > 8) { fail(c, "bad start%s", NULL); return; }
    if (c->ls_mode && c->ls_pad_bytes != 2 && c->ls_pad_bytes != 6 && c->ls_pad_bytes != 10) {
      fail(c, "bad start pad_bytes%s", NULL); return;
    }
    for (int i = 0; i < TRING; i++) { c->txn[i] = 0; c->txf[i] = UINT32_MAX; c->ls_mf[i] = UINT32_MAX; }
    c->pend_delay = 0; c->pend_delay_frame = 0;
    c->ls_in_cnt = 0;
    c->ser_qh = c->ser_qt = c->ser_qn = 0;
    c->ser_ptid_len = 0; c->ser_ptid_ready = 0;
    c->phase = PTH_C_PLAYING;
    c->in_next = c->delay;                  /* frames 0..delay-1 have no buttons on both sides */
    c->hist_first = c->hist_upto = c->delay;
    c->delay_at_seen = 0;
    return;
  case PTH_DELAY: {
    uint32_t at = pth_r_u32(&r);
    unsigned nd = pth_r_u8(&r);
    if (!r.err && nd >= 1 && nd <= 8 && at >= c->delay_at_seen) {
      c->pend_delay_frame = at;
      c->pend_delay = nd;
      c->delay_at_seen = at;
    }
    return;
  }
  case PTH_TRANSCRIPT: {
    uint32_t f = pth_r_u32(&r);
    if (r.err) return;
    store_transcript(c, f, b + 4, n - 4);
    return;
  }
  case PTH_UDP: {
    uint64_t tok = pth_r_u64(&r);
    unsigned port = pth_r_u16(&r);
    if (!r.err && tok && c->ufd < 0) udp_open(c, tok, port);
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
  case PTH_LS_STATE_REQ: {
    if (!c->ls_mode) return;
    uint32_t at = pth_r_u32(&r);
    unsigned reason = pth_r_u8(&r);
    if (r.err) return;
    c->ls_req_frame = at;
    c->ls_req_reason = reason;
    c->ls_req_pending = 1;
    return;
  }
  case PTH_LS_OPTS: {
    if (!c->ls_mode) return;
    uint32_t total = pth_r_u32(&r), off = pth_r_u32(&r);
    size_t k = n >= 8 ? n - 8 : 0;
    if (r.err || total > PTH_LS_MAX_OPTS) return;
    if (total == 0) {
      if (off != 0 || k != 0) return;
      free(c->ls_opts);
      c->ls_opts = calloc(1, 1);
      c->ls_opts_total = 0; c->ls_opts_got = 0; c->ls_opts_ready = 1;
      return;
    }
    if (!k || (uint64_t)off + k > total) return;
    if (off == 0) {
      free(c->ls_opts);
      c->ls_opts = malloc(total + 1);
      if (!c->ls_opts) return;
      c->ls_opts_total = total; c->ls_opts_got = 0; c->ls_opts_ready = 0;
    }
    if (!c->ls_opts || off != c->ls_opts_got || total != c->ls_opts_total) return;
    memcpy(c->ls_opts + off, b + 8, k);
    c->ls_opts_got += (uint32_t)k;
    if (c->ls_opts_got == c->ls_opts_total) {
      c->ls_opts[c->ls_opts_total] = 0;
      c->ls_opts_ready = 1;
    }
    return;
  }
  case PTH_LS_STATE: {
    if (!c->ls_mode) return;
    uint32_t f = pth_r_u32(&r), total = pth_r_u32(&r), off = pth_r_u32(&r);
    size_t k = n >= 12 ? n - 12 : 0;
    if (r.err || !total || !k || total > PTH_LS_MAX_STATE || (uint64_t)off + k > total) return;
    if (off == 0) {
      free(c->ls_st);
      c->ls_st = malloc(total);
      if (!c->ls_st) return;
      c->ls_st_total = total; c->ls_st_got = 0; c->ls_st_frame = f; c->ls_st_ready = 0;
    }
    if (!c->ls_st || f != c->ls_st_frame || off != c->ls_st_got || total != c->ls_st_total) return;
    memcpy(c->ls_st + off, b + 12, k);
    c->ls_st_got += (uint32_t)k;
    if (c->ls_st_got == c->ls_st_total) c->ls_st_ready = 1;
    return;
  }
  case PTH_LS_INPUTS: {
    if (!c->ls_mode) return;
    uint32_t f = pth_r_u32(&r);
    unsigned np = pth_r_u8(&r);
    unsigned pb = pth_r_u8(&r);
    const uint8_t *d = pth_r_bytes(&r, (size_t)np * pb);
    if (!r.err && np <= 4 && pb <= PTH_LS_MAX_PAD) store_ls_inputs(c, f, np, pb, d);
    return;
  }
  case PTH_SER_RELAY: {
    if (!c->ser_mode || c->phase != PTH_C_PLAYING || n < 1) return;
    uint8_t kind = b[0];
    const uint8_t *d = b + 1;
    size_t dn = n - 1;
    if (dn > PTH_SER_MAX_DATA) return;
    if (kind == PTH_SER_PTID) {
      if (dn > 0) memcpy(c->ser_ptid, d, dn);
      c->ser_ptid[dn] = 0;
      c->ser_ptid_len = dn;
      c->ser_ptid_ready = 1;
      return;
    }
    if ((kind == PTH_SER_CABLE || kind == PTH_SER_IR) && dn >= 2 && (dn & 1u) == 0) {
      for (size_t i = 0; i < dn; i += 2) {
        if (c->ser_qn >= SER_RING) { fail(c, "serial queue overflow%s", NULL); return; }
        c->ser_q[c->ser_qt][0] = kind;
        c->ser_q[c->ser_qt][1] = d[i];
        c->ser_q[c->ser_qt][2] = d[i + 1];
        c->ser_qt = (c->ser_qt + 1) % SER_RING;
        c->ser_qn++;
      }
    }
    return;
  }
  case PTH_REFUSE: {
    char text[200];
    c->refuse_code = pth_r_u16(&r);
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
  if (c->connecting) {
    struct pollfd pf = { c->fd, POLLOUT, 0 };
    if (poll(&pf, 1, timeout_ms) <= 0) return c->phase;
    int err = 0; socklen_t el = sizeof(err);
    if (getsockopt(c->fd, SOL_SOCKET, SO_ERROR, &err, &el) || err) {
      fail(c, "cannot reach the phone (%s)", strerror(err ? err : ECONNREFUSED));
      return c->phase;
    }
    uint8_t pre[12];
    memcpy(pre, "PTH2", 4);
    memcpy(pre + 4, c->c.sid, 8);
    if (send(c->fd, pre, 12, MSG_NOSIGNAL) != 12) { fail(c, "send%s", NULL); return c->phase; }
    c->connecting = 0;
    timeout_ms = 0;
  }
  if (c->ufd >= 0) {
    udp_rx(c);
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    const double t = ts.tv_sec + ts.tv_nsec / 1e9;
    /* our address for the phone: every 0.25 s until the game runs, then once a second (inputs carry it anyway) */
    if (t - c->u_hello_t > (c->phase == PTH_C_PLAYING ? 1.0 : 0.25)) { c->u_hello_t = t; udp_send(c, PTU_HELLO, NULL, 0); }
    /* waiting with no new input for 20 ms (the room waits on us, or our last datagram was lost): repeat it */
    if (c->phase == PTH_C_PLAYING && c->u_input_t > 0 && t - c->u_input_t > 0.02) {
      if (c->ls_mode) udp_send_ls_inputs(c);
      else udp_send_inputs(c);
    }
  }
  if (c->in_cnt) {                                    /* inputs batched within one poll */
    uint8_t b[64];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u32(&w, c->in_first); pth_w_u8(&w, c->in_cnt);
    for (unsigned i = 0; i < c->in_cnt; i++) pth_w_u16(&w, c->in_buf[i]);
    if (qsend(c, PTH_INPUT, b, w.n)) { fail(c, "output overflow%s", NULL); return c->phase; }
    c->in_cnt = 0;
  }
  if (c->ls_in_cnt) {
    uint8_t b[6 + 16 * PTH_LS_MAX_PAD];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u32(&w, c->ls_in_first);
    pth_w_u8(&w, c->ls_in_cnt);
    pth_w_u8(&w, c->ls_pad_bytes);
    for (unsigned i = 0; i < c->ls_in_cnt; i++) pth_w_bytes(&w, c->ls_in_buf[i], c->ls_pad_bytes);
    if (qsend(c, PTH_LS_INPUT, b, w.n)) { fail(c, "output overflow%s", NULL); return c->phase; }
    c->ls_in_cnt = 0;
  }
  flush(c);
  struct pollfd pfs[2] = { { c->fd, POLLIN | (c->out_n ? POLLOUT : 0), 0 }, { c->ufd, POLLIN, 0 } };
  if (poll(pfs, c->ufd >= 0 ? 2 : 1, timeout_ms) <= 0) return c->phase;
  if (c->ufd >= 0 && (pfs[1].revents & POLLIN)) udp_rx(c);   /* a transcript by UDP wakes the waiting core too */
  struct pollfd pf = pfs[0];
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
unsigned pth_client_refuse_code(const struct pth_client *c) { return c->refuse_code; }
int pth_client_slot(const struct pth_client *c)
{
  return (c->phase == PTH_C_PLAYING || c->phase == PTH_C_ENDED) ? (int)c->slot : c->welcome_slot;
}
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
  if (frame == c->hist_upto) {                      /* PTU1 history: in order, no gaps (as the inputs themselves) */
    c->hist[frame % 64] = buttons;
    c->hist_upto = frame + 1;
  } else if (frame > c->hist_upto || frame < c->hist_first) {
    c->hist_first = frame; c->hist[frame % 64] = buttons; c->hist_upto = frame + 1;
  }
  udp_send_inputs(c);                               /* the last 32 frames: a lost datagram is filled by the next */
  pth_client_poll(c, 0);                            /* goes out at once (TCP too: the fallback) */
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

int pth_client_ls_start_info(const struct pth_client *c, unsigned *pad_bytes, unsigned *fps_x100,
                             unsigned *active_mask)
{
  if (!c->ls_mode || (c->phase != PTH_C_PLAYING && c->phase != PTH_C_ENDED)) return -1;
  if (pad_bytes) *pad_bytes = c->ls_pad_bytes;
  if (fps_x100) *fps_x100 = c->ls_fps_x100;
  if (active_mask) *active_mask = c->active_mask;
  return 0;
}

int pth_client_ls_state_req(struct pth_client *c, uint32_t *at_frame, unsigned *reason)
{
  if (!c->ls_mode || !c->ls_req_pending) return 0;
  c->ls_req_pending = 0;
  if (at_frame) *at_frame = c->ls_req_frame;
  if (reason) *reason = c->ls_req_reason;
  return 1;
}

int pth_client_ls_upload_opts(struct pth_client *c, const void *opts, size_t len)
{
  if (!c->ls_mode || len > PTH_LS_MAX_OPTS || (len && !opts)) return -1;
  if (len == 0) {
    uint8_t b[8] = { 0 };
    if (qsend(c, PTH_LS_OPTS_UP, b, sizeof(b))) return -1;
    flush(c);
    return 0;
  }
  int rc = upload_mem(c, PTH_LS_OPTS_UP, (const uint8_t *)opts, len, 1);
  if (!rc) flush(c);
  return rc;
}

int pth_client_ls_upload_state(struct pth_client *c, uint32_t frame, const void *state, size_t len)
{
  if (!c->ls_mode || !state || !len || len > PTH_LS_MAX_STATE) return -1;
  uint8_t *b = malloc(PTH_CHUNK + 12);
  if (!b) return -1;
  int rc = 0;
  const uint8_t *d = (const uint8_t *)state;
  c->ls_up_busy = 1;      /* an N64 state is ~16 MiB: it drains over many polls while the inputs of the running game keep being queued */
  for (size_t off = 0; off < len; off += PTH_CHUNK) {
    size_t k = len - off < PTH_CHUNK ? len - off : PTH_CHUNK;
    struct pth_w w = { b, 0, PTH_CHUNK + 12, 0 };
    pth_w_u32(&w, frame);
    pth_w_u32(&w, (uint32_t)len);
    pth_w_u32(&w, (uint32_t)off);
    pth_w_bytes(&w, d + off, k);
    if (qsend(c, PTH_LS_STATE_UP, b, w.n)) { rc = -1; break; }
  }
  free(b);
  if (!rc) flush(c);
  return rc;
}

int pth_client_ls_opts(struct pth_client *c, const char **opts, size_t *len)
{
  if (!c->ls_mode || !c->ls_opts_ready) return 0;
  c->ls_opts_ready = 0;
  if (opts) *opts = c->ls_opts ? c->ls_opts : "";
  if (len) *len = c->ls_opts_total;
  return 1;
}

int pth_client_ls_state(struct pth_client *c, uint32_t *frame, const uint8_t **state, size_t *len)
{
  if (!c->ls_mode || !c->ls_st_ready || !c->ls_st) return 0;
  c->ls_st_ready = 0;
  if (frame) *frame = c->ls_st_frame;
  if (state) *state = c->ls_st;
  if (len) *len = c->ls_st_total;
  return 1;
}

int pth_client_ls_state_ack(struct pth_client *c, uint32_t frame)
{
  if (!c->ls_mode) return -1;
  uint8_t b[4];
  struct pth_w w = { b, 0, sizeof(b), 0 };
  pth_w_u32(&w, frame);
  if (qsend(c, PTH_LS_STATE_ACK, b, w.n)) return -1;
  flush(c);
  return 0;
}

void pth_client_ls_input(struct pth_client *c, uint32_t frame, const void *pad, size_t pad_bytes)
{
  if (!c->ls_mode || !pad || pad_bytes != c->ls_pad_bytes || pad_bytes > PTH_LS_MAX_PAD) return;
  if (c->ls_in_cnt && (c->ls_in_first + c->ls_in_cnt != frame || c->ls_in_cnt >= 16)) {
    uint8_t b[6 + 16 * PTH_LS_MAX_PAD];
    struct pth_w w = { b, 0, sizeof(b), 0 };
    pth_w_u32(&w, c->ls_in_first);
    pth_w_u8(&w, c->ls_in_cnt);
    pth_w_u8(&w, c->ls_pad_bytes);
    for (unsigned i = 0; i < c->ls_in_cnt; i++) pth_w_bytes(&w, c->ls_in_buf[i], c->ls_pad_bytes);
    qsend(c, PTH_LS_INPUT, b, w.n);
    c->ls_in_cnt = 0;
  }
  if (!c->ls_in_cnt) c->ls_in_first = frame;
  memcpy(c->ls_in_buf[c->ls_in_cnt++], pad, pad_bytes);
  c->in_next = frame + 1;
  if (frame == c->hist_upto) {
    memcpy(c->ls_hist[frame % 64], pad, pad_bytes);
    c->hist_upto = frame + 1;
  } else if (frame > c->hist_upto || frame < c->hist_first) {
    c->hist_first = frame;
    memcpy(c->ls_hist[frame % 64], pad, pad_bytes);
    c->hist_upto = frame + 1;
  }
  udp_send_ls_inputs(c);
  pth_client_poll(c, 0);
}

int pth_client_ls_inputs(struct pth_client *c, uint32_t f, const uint8_t **pads, unsigned *nplayers,
                         unsigned *pad_bytes)
{
  if (!c->ls_mode) return 0;
  const unsigned k = f % TRING;
  if (c->ls_mf[k] != f) return 0;
  if (pads) *pads = c->ls_m[k];
  if (nplayers) *nplayers = c->players;
  if (pad_bytes) *pad_bytes = c->ls_pad_bytes;
  return 1;
}

int pth_client_ser_send(struct pth_client *c, uint8_t kind, const void *data, size_t len)
{
  if (!c || !c->ser_mode || c->phase != PTH_C_PLAYING || c->fd < 0) return -1;
  if (len > PTH_SER_MAX_DATA || (len && !data)) return -1;
  if (kind == PTH_SER_CABLE || kind == PTH_SER_IR) {
    if (len < 2 || (len & 1u) != 0) return -1;
  } else if (kind != PTH_SER_PTID) {
    return -1;
  }
  uint8_t b[1 + PTH_SER_MAX_DATA];
  b[0] = kind;
  if (len) memcpy(b + 1, data, len);
  if (qsend(c, PTH_SER_DATA, b, 1 + len)) return -1;
  flush(c);
  return 0;
}

int pth_client_ser_recv(struct pth_client *c, uint8_t *kind, uint8_t frame[2])
{
  if (!c || !c->ser_mode || !c->ser_qn) return 0;
  if (kind) *kind = c->ser_q[c->ser_qh][0];
  if (frame) {
    frame[0] = c->ser_q[c->ser_qh][1];
    frame[1] = c->ser_q[c->ser_qh][2];
  }
  c->ser_qh = (c->ser_qh + 1) % SER_RING;
  c->ser_qn--;
  return 1;
}

int pth_client_ser_ptid(struct pth_client *c, const char **text, size_t *len)
{
  if (!c || !c->ser_mode || !c->ser_ptid_ready) return 0;
  c->ser_ptid_ready = 0;
  if (text) *text = c->ser_ptid;
  if (len) *len = c->ser_ptid_len;
  return 1;
}

int pth_client_fd(const struct pth_client *c)
{
  return c ? c->fd : -1;
}

void pth_client_free(struct pth_client *c)
{
  if (!c) return;
  if (c->fd >= 0) {
    if (!c->need_nonce) { qsend(c, PTH_BYE, NULL, 0); flush(c); }
    close(c->fd);
  }
  if (c->ufd >= 0) close(c->ufd);
  memset(c->ukey, 0, sizeof(c->ukey));
  for (int i = 0; i < TRING; i++) free(c->tx[i]);
  free(c->in); free(c->out); free(c->rs); free(c->ls_opts); free(c->ls_st);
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
