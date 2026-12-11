/* Security regression suite for findings 1-9 (x86_64, no emulator .so required):
 *   1. test_f1_resync_int_overflow                 (client.c pth_client_resync 32-bit wraparound)
 *   2. test_f2_client_caps_and_oneshot_upload      (client.c in/out caps + one-shot upload triggers)
 *   3. test_f3_pairing_hijack_and_sid_binding      (pair.c key freeze + server.c PTH_EV_ASK/answer sid binding)
 *   4. test_f4_preamble_no_kick_and_pth2_replay    (server.c/client.c PTH2 server nonce + HKDF subkey, no pre-auth kick, legacy PTH1 one-time compat)
 *   5. test_f5_state_total_zero_no_crash           (server.c PTH_STATE total==0 div-by-zero)
 *   6. test_f6_ptc7_unauth_fail_and_pr_table_lock  (pair.c/pt_netlink.c/server.c invalid PTC7 + pr[MAXP] eviction)
 *   7. test_f7_udp_echo_storm_blocked              (pt_netlink.c ignores PT1/PTD1 from echo port / <=1024)
 *   8. test_f8_pth_r_str_rejects_non_ascii         (proto.c pth_r_str rejects 0x80..0xFF + server refuses)
 *   9. test_f9_hash_uint32_max_no_resync_flood     (server.c PTH_HASH frame=UINT32_MAX / future / duplicate)
 *
 *   room_sec <cache dir>        Prints per-test lines and RESULT room_sec=PASS/FAIL. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "pt_host.h"
#include "pt_netlink.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_pair.h"
#include "pth_proto.h"

#define BUILD "gpsp 2.0.0 src:deadbeefcafe"

static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { fprintf(stderr, "CHECK FAILED: " __VA_ARGS__); fputc('\n', stderr); fails++; } } while (0)

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static void msleep(int ms)
{
  struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L };
  nanosleep(&ts, NULL);
}

static uint8_t *make_rom(size_t n, unsigned seed)
{
  uint8_t *r = malloc(n);
  uint32_t x = seed * 2654435761u + 1;
  for (size_t i = 0; i < n; i++) { x = x * 1664525u + 1013904223u; r[i] = (uint8_t)(x >> 24); }
  memset(r + 0xA0, 'A' + (int)(seed % 20), 12);
  r[0xB2] = 0x96;
  uint8_t c = 0;
  for (unsigned i = 0xA0; i <= 0xBC; i++) c = (uint8_t)(c - r[i]);
  r[0xBD] = (uint8_t)(c - 0x19);
  return r;
}

static int listen_tcp(int *port_out)
{
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  int one = 1;
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET;
  a.sin_addr.s_addr = inet_addr("127.0.0.1");
  a.sin_port = 0;
  if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || listen(fd, 8)) { close(fd); return -1; }
  socklen_t al = sizeof(a);
  getsockname(fd, (struct sockaddr *)&a, &al);
  *port_out = ntohs(a.sin_port);
  return fd;
}

static int send_all(int fd, const void *buf, size_t n)
{
  const uint8_t *p = buf;
  size_t off = 0;
  while (off < n) {
    ssize_t k = send(fd, p + off, n - off, MSG_NOSIGNAL);
    if (k < 0 && errno == EINTR) continue;
    if (k <= 0) return -1;
    off += (size_t)k;
  }
  return 0;
}

static int recv_exact(int fd, void *buf, size_t n, int timeout_ms)
{
  uint8_t *p = buf;
  size_t off = 0;
  const double end = now_s() + timeout_ms / 1000.0;
  while (off < n && now_s() < end) {
    struct pollfd pf = { fd, POLLIN, 0 };
    int ms = (int)((end - now_s()) * 1000.0);
    if (ms < 1) ms = 1;
    if (poll(&pf, 1, ms) <= 0) continue;
    ssize_t k = recv(fd, p + off, n - off, 0);
    if (k <= 0) return -1;
    off += (size_t)k;
  }
  return off == n ? 0 : -1;
}

static int send_sealed(int fd, struct pth_chan *ch, uint8_t type, const void *body, size_t blen)
{
  uint8_t *out = malloc(blen + PTH_OVERHEAD);
  if (!out) return -1;
  size_t k = pth_seal(ch, type, body, blen, out, blen + PTH_OVERHEAD);
  int rc = k ? send_all(fd, out, k) : -1;
  free(out);
  return rc;
}

static int recv_sealed(int fd, struct pth_chan *ch, uint8_t *type, uint8_t *body_out, size_t cap, size_t *blen_out, int timeout_ms)
{
  uint8_t hdr[4];
  if (recv_exact(fd, hdr, 4, timeout_ms)) return -1;
  uint32_t len = (uint32_t)hdr[0] << 24 | (uint32_t)hdr[1] << 16 | (uint32_t)hdr[2] << 8 | hdr[3];
  if (len < 28 || len > PTH_MAX_BODY + 28) return -1;
  uint8_t *frame = malloc(4 + len);
  if (!frame) return -1;
  memcpy(frame, hdr, 4);
  if (recv_exact(fd, frame + 4, len, timeout_ms)) { free(frame); return -1; }
  size_t used = 0, bl = 0;
  const uint8_t *bp = NULL;
  int rc = pth_open(ch, frame, 4 + len, &used, type, &bp, &bl);
  if (rc == 1 && *type == PTH_PING) {      /* RTT probes may arrive at any point (adaptive delay): not a reply */
    free(frame);
    return recv_sealed(fd, ch, type, body_out, cap, blen_out, timeout_ms);
  }
  if (rc == 1) {
    if (body_out && cap) { size_t c = bl < cap ? bl : cap; memcpy(body_out, bp, c); }
    if (blen_out) *blen_out = bl;
  }
  free(frame);
  return rc == 1 ? 0 : -1;
}

/* Complete PTH2 server side on an accepted fd; derives subkey and reads PTH_HELLO. */
static int fake_srv_handshake(int cfd, const uint8_t key[32], struct pth_chan *ch)
{
  uint8_t pre[12];
  if (recv_exact(cfd, pre, 12, 3000) || memcmp(pre, "PTH2", 4)) return -1;
  uint8_t chal[20], subkey[32];
  memcpy(chal, "PTH2", 4);
  pth_random(chal + 4, 16);
  pth_hkdf_sha256(key, 32, chal + 4, 16, (const uint8_t *)"PTH2 conn", 9, subkey, 32);
  pth_chan_init(ch, subkey, 1);
  if (send_all(cfd, chal, 20)) return -1;
  uint8_t t = 0, body[512];
  size_t bl = 0;
  if (recv_sealed(cfd, ch, &t, body, sizeof(body), &bl, 3000) || t != PTH_HELLO) return -1;
  return 0;
}

/* ---------------------------------------------------------------- Finding 1 */
struct f1_ctx { int lfd; uint8_t key[32]; int ok; };

static void *f1_server(void *arg)
{
  struct f1_ctx *x = arg;
  int cfd = accept(x->lfd, NULL, NULL);
  if (cfd < 0) return NULL;
  struct pth_chan ch;
  if (fake_srv_handshake(cfd, x->key, &ch)) { close(cfd); return NULL; }
  uint8_t wb[32];
  struct pth_w w = { wb, 0, sizeof(wb), 0 };
  pth_w_u16(&w, PTH_VERSION); pth_w_u8(&w, 0); pth_w_u8(&w, 2); pth_w_str(&w, "Phone");
  send_sealed(cfd, &ch, PTH_WELCOME, wb, w.n);
  send_sealed(cfd, &ch, PTH_CORE_HAVE, NULL, 0);
  uint8_t t = 0, b[1024]; size_t bl = 0;
  recv_sealed(cfd, &ch, &t, b, sizeof(b), &bl, 3000);   /* ROM_OFFER */
  send_sealed(cfd, &ch, PTH_ROM_HAVE, NULL, 0);
  recv_sealed(cfd, &ch, &t, b, sizeof(b), &bl, 3000);   /* STATE */
  send_sealed(cfd, &ch, PTH_STATE_HAVE, NULL, 0);
  recv_sealed(cfd, &ch, &t, b, sizeof(b), &bl, 3000);   /* READY */
  uint8_t sb[8] = { 2, 0, 2, 0, 60, 3 };
  send_sealed(cfd, &ch, PTH_START, sb, 6);

  /* Send 3 malicious resyncs (0xFFFFFFFC, 0xFFFFFFFF, 13) then 1 valid resync (ssz=8 of total=16). */
  const uint32_t bad_ssz[] = { 0xFFFFFFFCu, 0xFFFFFFFFu, 13u, 8u };
  for (unsigned i = 0; i < 4; i++) {
    uint8_t rb[12 + 16];
    memset(rb, 0x42, sizeof(rb));
    struct pth_w rw = { rb, 0, sizeof(rb), 0 };
    pth_w_u32(&rw, 10 + i); pth_w_u32(&rw, 16); pth_w_u32(&rw, 0);
    pth_w_u32(&rw, bad_ssz[i]);
    pth_w_bytes(&rw, "0123456789ab", 12);
    send_sealed(cfd, &ch, PTH_RESYNC, rb, rw.n);
    /* wait for client ping/pong sync via small pause so client consumes one resync at a time */
    msleep(80);
  }
  x->ok = 1;
  msleep(200);
  close(cfd);
  return NULL;
}

static void test_f1_resync_int_overflow(void)
{
  int f0 = fails, port = 0;
  struct f1_ctx ctx;
  memset(&ctx, 0, sizeof(ctx));
  ctx.lfd = listen_tcp(&port);
  pth_random(ctx.key, 32);
  pthread_t th;
  pthread_create(&th, NULL, f1_server, &ctx);

  uint8_t rom[256] = { 0 }, st[64] = { 0 };
  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = "127.0.0.1"; cc.port = port;
  memset(cc.sid, 0x11, 8); memcpy(cc.key, ctx.key, 32);
  cc.name = "Con1"; cc.build_id = BUILD; cc.link_abi = 2;
  cc.rom = rom; cc.rom_size = sizeof(rom); cc.title = "T";
  cc.state = st; cc.state_size = sizeof(st);
  struct pth_client *cl = pth_client_new(&cc);

  int got_valid = 0, got_bad = 0;
  const double end = now_s() + 5.0;
  while (now_s() < end && !got_valid) {
    pth_client_poll(cl, 15);
    uint32_t rf = 0; const uint8_t *sp = NULL, *lp = NULL; size_t sn = 0, ln = 0;
    if (pth_client_resync(cl, &rf, &sp, &sn, &lp, &ln)) {
      if (rf < 13) got_bad++;
      else {
        CHECK(rf == 13 && sn == 8 && ln == 4 && lp == sp + 8,
              "f1 valid resync fields rf=%u sn=%zu ln=%zu", rf, sn, ln);
        got_valid = 1;
      }
    }
  }
  CHECK(got_bad == 0, "f1 overflow/oversized resync bypassed bounds check (%d times)", got_bad);
  CHECK(got_valid == 1, "f1 valid resync still accepted");
  pth_client_free(cl);
  pthread_join(th, NULL);
  close(ctx.lfd);
  printf("test_f1_resync_int_overflow: %s\n", fails == f0 ? "PASS" : "FAIL");
}

/* ---------------------------------------------------------------- Finding 2 */
struct f2a_ctx { int lfd; uint8_t key[32]; size_t rom_chunks, state_chunks; };

static void *f2a_server(void *arg)
{
  struct f2a_ctx *x = arg;
  int cfd = accept(x->lfd, NULL, NULL);
  if (cfd < 0) return NULL;
  struct pth_chan ch;
  if (fake_srv_handshake(cfd, x->key, &ch)) { close(cfd); return NULL; }
  uint8_t wb[32];
  struct pth_w w = { wb, 0, sizeof(wb), 0 };
  pth_w_u16(&w, PTH_VERSION); pth_w_u8(&w, 0); pth_w_u8(&w, 2); pth_w_str(&w, "Phone");
  send_sealed(cfd, &ch, PTH_WELCOME, wb, w.n);
  send_sealed(cfd, &ch, PTH_CORE_HAVE, NULL, 0);
  uint8_t t = 0, b[1024]; size_t bl = 0;
  recv_sealed(cfd, &ch, &t, b, sizeof(b), &bl, 3000);   /* ROM_OFFER */
  /* Spam 50 PTH_ROM_NEED + 50 PTH_ROM_HAVE + duplicate PTH_WELCOME without draining first */
  uint8_t zero4[4] = { 0 };
  for (int i = 0; i < 50; i++) send_sealed(cfd, &ch, PTH_ROM_NEED, zero4, 4);
  for (int i = 0; i < 50; i++) send_sealed(cfd, &ch, PTH_ROM_HAVE, NULL, 0);
  send_sealed(cfd, &ch, PTH_WELCOME, wb, w.n);
  send_sealed(cfd, &ch, PTH_ROM_NEED, zero4, 4);
  msleep(100);
  /* Now drain all client frames and count chunks: must be exactly 1x ROM (8 chunks of 64 KiB = 512 KiB) + 1x state (1 chunk) */
  uint8_t *chunk = malloc(PTH_MAX_BODY);
  const double end = now_s() + 5.0;
  while (now_s() < end) {
    if (recv_sealed(cfd, &ch, &t, chunk, PTH_MAX_BODY, &bl, 300) != 0) break;
    if (t == PTH_ROM_CHUNK) x->rom_chunks++;
    else if (t == PTH_STATE) x->state_chunks++;
  }
  free(chunk);
  close(cfd);
  return NULL;
}

struct f2b_ctx { int lfd; uint8_t key[32]; volatile int stop; };

static void *f2b_server(void *arg)
{
  struct f2b_ctx *x = arg;
  int cfd = accept(x->lfd, NULL, NULL);
  if (cfd < 0) return NULL;
  struct pth_chan ch;
  if (fake_srv_handshake(cfd, x->key, &ch)) { close(cfd); return NULL; }
  /* Stream > 4 MiB of continuous garbage/oversize frames so recv() never hits EAGAIN before parsing */
  uint8_t junk[65536];
  memset(junk, 0x77, sizeof(junk));
  for (int i = 0; i < 80 && !x->stop; i++) {
    if (send_all(cfd, junk, sizeof(junk))) break;
  }
  close(cfd);
  return NULL;
}

static void test_f2_client_caps_and_oneshot_upload(void)
{
  int f0 = fails;
  /* Part A: 50x PTH_ROM_NEED + 50x PTH_ROM_HAVE + dup WELCOME must upload ROM once and state once */
  {
    int port = 0;
    struct f2a_ctx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.lfd = listen_tcp(&port);
    pth_random(ctx.key, 32);
    pthread_t th;
    pthread_create(&th, NULL, f2a_server, &ctx);

    const size_t rom_n = 8 * PTH_CHUNK;
    uint8_t *rom = make_rom(rom_n, 1);
    uint8_t st[4096] = { 1 };
    struct pth_client_cfg cc;
    memset(&cc, 0, sizeof(cc));
    cc.host = "127.0.0.1"; cc.port = port;
    memset(cc.sid, 0x22, 8); memcpy(cc.key, ctx.key, 32);
    cc.name = "Con2"; cc.build_id = BUILD; cc.link_abi = 2;
    cc.rom = rom; cc.rom_size = rom_n; cc.title = "T";
    cc.state = st; cc.state_size = sizeof(st);
    struct pth_client *cl = pth_client_new(&cc);
    const double end = now_s() + 3.0;
    while (now_s() < end && pth_client_phase(cl) != PTH_C_FAILED) pth_client_poll(cl, 20);
    pth_client_free(cl);
    pthread_join(th, NULL);
    close(ctx.lfd);
    free(rom);
    CHECK(ctx.rom_chunks == 8, "f2 ROM uploaded once (expected 8 chunks, got %zu)", ctx.rom_chunks);
    CHECK(ctx.state_chunks == 1, "f2 state uploaded once (expected 1 chunk, got %zu)", ctx.state_chunks);
  }
  /* Part B: continuous stream without EAGAIN is bounded by c->in cap and fails promptly */
  {
    int port = 0;
    struct f2b_ctx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.lfd = listen_tcp(&port);
    pth_random(ctx.key, 32);
    pthread_t th;
    pthread_create(&th, NULL, f2b_server, &ctx);

    uint8_t rom[256] = { 0 }, st[64] = { 0 };
    struct pth_client_cfg cc;
    memset(&cc, 0, sizeof(cc));
    cc.host = "127.0.0.1"; cc.port = port;
    memset(cc.sid, 0x23, 8); memcpy(cc.key, ctx.key, 32);
    cc.name = "Con2b"; cc.build_id = BUILD; cc.link_abi = 2;
    cc.rom = rom; cc.rom_size = sizeof(rom); cc.title = "T";
    cc.state = st; cc.state_size = sizeof(st);
    struct pth_client *cl = pth_client_new(&cc);
    const double t0 = now_s();
    while (now_s() - t0 < 5.0 && pth_client_phase(cl) != PTH_C_FAILED) pth_client_poll(cl, 20);
    CHECK(pth_client_phase(cl) == PTH_C_FAILED, "f2 continuous stream rejected cleanly (phase %d)", pth_client_phase(cl));
    CHECK(now_s() - t0 < 4.0, "f2 bounded poll time");
    ctx.stop = 1;
    pth_client_free(cl);
    pthread_join(th, NULL);
    close(ctx.lfd);
  }
  printf("test_f2_client_caps_and_oneshot_upload: %s\n", fails == f0 ? "PASS" : "FAIL");
}

/* ---------------------------------------------------------------- shared server harness for F3/F4/F5/F6/F8/F9 */
struct ask_rec { int ask_id; char sid[17]; char name[64]; };
struct ev_rec { int ev, slot, v; char text[256]; };

struct srv_harness {
  struct pth_host *H;
  pthread_t th;
  int pair_port, tcp_port;
  pthread_mutex_t mu;
  struct ask_rec asks[64];
  int nasks;
  struct ev_rec evs[512];
  int nevs;
};

static const char *g_exe = "/proc/self/exe";
static const char *bundled_cb(void *ctx, const char *build_id) { (void)ctx; return strcmp(build_id, BUILD) ? NULL : g_exe; }

static void harness_ev(void *ctx, int e, int slot, int v, const char *text)
{
  struct srv_harness *sh = ctx;
  pthread_mutex_lock(&sh->mu);
  if (e == PTH_EV_ASK && sh->nasks < 64 && text) {
    const char *bar = strchr(text, '|');
    struct ask_rec *a = &sh->asks[sh->nasks++];
    memset(a, 0, sizeof(*a));
    a->ask_id = slot;
    if (bar && (size_t)(bar - text) == 16) {
      memcpy(a->sid, text, 16);
      snprintf(a->name, sizeof(a->name), "%s", bar + 1);
    } else {
      snprintf(a->name, sizeof(a->name), "%s", text);
    }
  }
  if (sh->nevs < 512) {
    sh->evs[sh->nevs].ev = e; sh->evs[sh->nevs].slot = slot; sh->evs[sh->nevs].v = v;
    snprintf(sh->evs[sh->nevs].text, sizeof(sh->evs[sh->nevs].text), "%s", text ? text : "");
    sh->nevs++;
  }
  pthread_mutex_unlock(&sh->mu);
}

static void *host_thr(void *h) { pth_host_run(h); return NULL; }

static int harness_wait_ev(struct srv_harness *sh, int ev, const char *sub, double secs)
{
  const double end = now_s() + secs;
  while (now_s() < end) {
    pthread_mutex_lock(&sh->mu);
    for (int i = 0; i < sh->nevs; i++) {
      if (sh->evs[i].ev == ev && (!sub || strstr(sh->evs[i].text, sub))) {
        pthread_mutex_unlock(&sh->mu);
        return 1;
      }
    }
    pthread_mutex_unlock(&sh->mu);
    msleep(10);
  }
  return 0;
}

static int harness_wait_asks(struct srv_harness *sh, int want, double secs)
{
  const double end = now_s() + secs;
  while (now_s() < end) {
    pthread_mutex_lock(&sh->mu);
    int n = sh->nasks;
    pthread_mutex_unlock(&sh->mu);
    if (n >= want) return n;
    msleep(10);
  }
  pthread_mutex_lock(&sh->mu);
  int n = sh->nasks;
  pthread_mutex_unlock(&sh->mu);
  return n;
}

static struct srv_harness *harness_start(const char *cache, int pair_port, int tcp_port, int auto_accept,
                                         const struct pth_backend *be, struct pth_trusted_core *tc)
{
  struct srv_harness *sh = calloc(1, sizeof(*sh));
  pthread_mutex_init(&sh->mu, NULL);
  sh->pair_port = pair_port; sh->tcp_port = tcp_port;
  memset(tc, 0, sizeof(*tc));
  uint64_t sz = 0;
  pth_file_sha256(g_exe, tc->sha256, &sz);
  tc->size = (uint32_t)sz; tc->link_abi = 2;
  snprintf(tc->abi, sizeof(tc->abi), "x86_64");
  snprintf(tc->build_id, sizeof(tc->build_id), "%s", BUILD);
  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.be = be; hc.name = "SecPhone"; hc.cache_dir = cache; hc.abi = "x86_64"; hc.bind_ip = "127.0.0.1";
  hc.pair_port = pair_port; hc.pth_port = tcp_port; hc.auto_accept = auto_accept; hc.max_players = 4; hc.hash_every = 60;
  hc.trusted = tc; hc.ntrusted = 1; hc.bundled_core = bundled_cb; hc.event = harness_ev; hc.ctx = sh;
  sh->H = pth_host_new(&hc);
  pthread_create(&sh->th, NULL, host_thr, sh->H);
  harness_wait_ev(sh, PTH_EV_LOG, "room open:", 5.0);
  return sh;
}

static void harness_stop(struct srv_harness *sh)
{
  pth_host_stop(sh->H);
  pthread_join(sh->th, NULL);
  pth_host_free(sh->H);
  pthread_mutex_destroy(&sh->mu);
  free(sh);
}

static int udp_socket(void)
{
  int fd = socket(AF_INET, SOCK_DGRAM, 0);
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET; a.sin_addr.s_addr = inet_addr("127.0.0.1"); a.sin_port = 0;
  bind(fd, (struct sockaddr *)&a, sizeof(a));
  return fd;
}

static struct sockaddr_in addr_127(int port)
{
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET; a.sin_addr.s_addr = inet_addr("127.0.0.1"); a.sin_port = htons((uint16_t)port);
  return a;
}

/* ---------------------------------------------------------------- Finding 3 */
static void test_f3_pairing_hijack_and_sid_binding(const char *base_cache)
{
  int f0 = fails;
  char cache[512];
  snprintf(cache, sizeof(cache), "%s/f3", base_cache);
  mkdir(cache, 0700);
  struct pth_trusted_core tc;
  struct srv_harness *sh = harness_start(cache, 47911, 47915, 0, NULL, &tc);
  struct sockaddr_in srv = addr_127(47911);

  /* 3a: Spoofed hello from same ip:port while !local_ok MUST NOT overwrite victim's peer_pub/sid/key */
  int vfd = udp_socket();
  struct pth_pair victim, attacker;
  pth_pair_init(&victim, "Victim1", 1);
  pth_pair_init(&attacker, "Attacker1", 1);
  uint8_t out[2][PTH_PAIR_DGRAM], rbuf[PTH_PAIR_DGRAM + 1], reply[PTH_PAIR_DGRAM];
  pth_pair_tick(&victim, out);
  sendto(vfd, out[0], victim.lens[0], 0, (struct sockaddr *)&srv, sizeof(srv));
  CHECK(harness_wait_asks(sh, 1, 3.0) == 1, "f3a server asked for Victim1");
  struct ask_rec a0;
  pthread_mutex_lock(&sh->mu); a0 = sh->asks[0]; pthread_mutex_unlock(&sh->mu);
  CHECK(strlen(a0.sid) == 16 && !strcmp(a0.name, "Victim1"), "f3a ask bound to sid '%s' name '%s'", a0.sid, a0.name);

  /* Victim receives server's hello so victim derives the same sid */
  {
    struct pollfd pf = { vfd, POLLIN, 0 };
    if (poll(&pf, 1, 1000) > 0) {
      ssize_t k = recv(vfd, rbuf, sizeof(rbuf), 0);
      if (k > 0) pth_pair_on_message(&victim, rbuf, (size_t)k, reply);
    }
  }
  CHECK(!strcmp(victim.sid, a0.sid), "f3a victim sid matches PTH_EV_ASK sid");

  /* Now attacker spoofs Victim1's ip:port (sends through vfd) with attacker's DH key BEFORE user accepts */
  pth_pair_tick(&attacker, out);
  sendto(vfd, out[0], attacker.lens[0], 0, (struct sockaddr *)&srv, sizeof(srv));
  msleep(150);

  /* User accepts Victim1 by sid -> ONLY Victim1 must confirm */
  CHECK(pth_host_answer_sid(sh->H, a0.sid, 1) == 0, "f3a answer_sid for victim succeeds");
  const double end = now_s() + 3.0;
  while (now_s() < end && victim.state != PTH_PAIR_CONFIRMED) {
    struct pollfd pf = { vfd, POLLIN, 0 };
    if (poll(&pf, 1, 50) > 0) {
      ssize_t k = recv(vfd, rbuf, sizeof(rbuf), 0);
      if (k > 0) {
        size_t r = pth_pair_on_message(&victim, rbuf, (size_t)k, reply);
        if (r) sendto(vfd, reply, r, 0, (struct sockaddr *)&srv, sizeof(srv));
        /* Also feed server messages to attacker to ensure attacker CANNOT confirm */
        pth_pair_on_message(&attacker, rbuf, (size_t)k, reply);
      }
    }
    size_t m = pth_pair_tick(&victim, out);
    for (size_t j = 0; j < m; j++) sendto(vfd, out[j], victim.lens[j], 0, (struct sockaddr *)&srv, sizeof(srv));
  }
  CHECK(victim.state == PTH_PAIR_CONFIRMED, "f3a victim completed pairing after spoofed hello");
  CHECK(attacker.state != PTH_PAIR_CONFIRMED, "f3a attacker did NOT hijack confirmation");
  close(vfd);

  /* 3b: Eviction of victim2 slot by 10 attacker hellos -> answering victim2's old sid/ask_id MUST fail (-1) */
  int v2fd = udp_socket();
  struct pth_pair victim2;
  pth_pair_init(&victim2, "Victim2", 1);
  pth_pair_tick(&victim2, out);
  sendto(v2fd, out[0], victim2.lens[0], 0, (struct sockaddr *)&srv, sizeof(srv));
  int nbefore = harness_wait_asks(sh, 2, 3.0);
  CHECK(nbefore >= 2, "f3b server asked for Victim2");
  struct ask_rec a2;
  pthread_mutex_lock(&sh->mu); a2 = sh->asks[1]; pthread_mutex_unlock(&sh->mu);

  int afds[10];
  struct pth_pair ap[10];
  for (int i = 0; i < 10; i++) {
    afds[i] = udp_socket();
    char nm[16]; snprintf(nm, sizeof(nm), "Flood%d", i);
    pth_pair_init(&ap[i], nm, 1);
    pth_pair_tick(&ap[i], out);
    sendto(afds[i], out[0], ap[i].lens[0], 0, (struct sockaddr *)&srv, sizeof(srv));
    msleep(15);
  }
  CHECK(harness_wait_asks(sh, 12, 3.0) >= 12, "f3b flood hellos processed (evicting Victim2's unconfirmed slot)");

  /* Stale answer for Victim2 MUST fail (not confirm the attacker now occupying Victim2's slot index!) */
  CHECK(pth_host_answer_sid(sh->H, a2.sid, 1) == -1, "f3b stale answer_sid rejected after slot eviction");
  CHECK(pth_host_answer(sh->H, a2.ask_id, 1) == -1, "f3b stale answer(ask_id) rejected after slot eviction");
  /* Confirm none of the 10 flood attackers received a confirm */
  msleep(200);
  int any_confirmed = 0;
  for (int i = 0; i < 10; i++) {
    for (;;) {
      ssize_t k = recv(afds[i], rbuf, sizeof(rbuf), MSG_DONTWAIT);
      if (k <= 0) break;
      if (memmem(rbuf, (size_t)k, "\"t\":\"c\"", 7)) any_confirmed++;
    }
    close(afds[i]);
  }
  close(v2fd);
  CHECK(any_confirmed == 0, "f3b zero flood attackers received confirm (%d)", any_confirmed);

  harness_stop(sh);
  printf("test_f3_pairing_hijack_and_sid_binding: %s\n", fails == f0 ? "PASS" : "FAIL");
}

/* ---------------------------------------------------------------- Finding 4, 5, 8 */
static int tcp_connect(int port)
{
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  struct sockaddr_in a = addr_127(port);
  if (connect(fd, (struct sockaddr *)&a, sizeof(a))) { close(fd); return -1; }
  return fd;
}

static int raw_pth2_connect_and_hello(int port, const uint8_t sid[8], const uint8_t key[32],
                                      const char *name, const char *build,
                                      struct pth_chan *ch_out, uint8_t *nonce_out,
                                      uint8_t *hello_wire_out, size_t *hello_wire_len)
{
  int fd = tcp_connect(port);
  if (fd < 0) return -1;
  uint8_t pre[12], chal[20], subkey[32];
  memcpy(pre, "PTH2", 4); memcpy(pre + 4, sid, 8);
  if (send_all(fd, pre, 12) || recv_exact(fd, chal, 20, 3000) || memcmp(chal, "PTH2", 4)) { close(fd); return -1; }
  if (nonce_out) memcpy(nonce_out, chal + 4, 16);
  pth_hkdf_sha256(key, 32, chal + 4, 16, (const uint8_t *)"PTH2 conn", 9, subkey, 32);
  pth_chan_init(ch_out, subkey, 0);
  uint8_t hb[400], zero[32] = { 0 };
  struct pth_w w = { hb, 0, sizeof(hb), 0 };
  pth_w_u16(&w, PTH_VERSION); pth_w_str(&w, name); pth_w_str(&w, build);
  pth_w_u32(&w, 2); pth_w_bytes(&w, zero, 32); pth_w_u32(&w, 0);
  uint8_t wire[512];
  size_t k = pth_seal(ch_out, PTH_HELLO, hb, w.n, wire, sizeof(wire));
  if (!k || send_all(fd, wire, k)) { close(fd); return -1; }
  if (hello_wire_out && hello_wire_len) { memcpy(hello_wire_out, wire, k); *hello_wire_len = k; }
  return fd;
}

static void test_f4_f5_f8_server_tcp(const char *base_cache)
{
  int f0 = fails;
  char cache[512];
  snprintf(cache, sizeof(cache), "%s/f458", base_cache);
  mkdir(cache, 0700);
  struct pth_trusted_core tc;
  struct srv_harness *sh = harness_start(cache, 47921, 47925, 1, NULL, &tc);

  uint8_t *rom = make_rom(65536, 9);
  uint8_t state[256] = { 1 };

  /* ---- Finding 4a: unauthenticated TCP preamble MUST NOT kick active player */
  uint8_t sidA[8], keyA[32];
  CHECK(!pth_client_pair("127.0.0.1", 47921, "PlayerA", 5000, sidA, keyA), "f4 pair PlayerA");
  msleep(100);
  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = "127.0.0.1"; cc.port = 47925;
  memcpy(cc.sid, sidA, 8); memcpy(cc.key, keyA, 32);
  cc.name = "PlayerA"; cc.build_id = BUILD; cc.link_abi = 2;
  cc.rom = rom; cc.rom_size = 65536; cc.title = "T";
  cc.state = state; cc.state_size = sizeof(state);
  struct pth_client *clA = pth_client_new(&cc);
  const double end = now_s() + 5.0;
  while (now_s() < end && pth_client_phase(clA) != PTH_C_READY && pth_client_phase(clA) != PTH_C_FAILED)
    pth_client_poll(clA, 20);
  CHECK(pth_client_phase(clA) == PTH_C_READY, "f4a PlayerA reached READY (%s)", pth_client_error(clA));

  /* Attacker sends cleartext PTH2 + sidA + bogus frame, AND PTH1 + sidA */
  {
    int afd = tcp_connect(47925);
    uint8_t pre[12], chal[20], bogus[40];
    memcpy(pre, "PTH2", 4); memcpy(pre + 4, sidA, 8);
    send_all(afd, pre, 12);
    CHECK(recv_exact(afd, chal, 20, 2000) == 0 && !memcmp(chal, "PTH2", 4), "f4a server sent PTH2 nonce");
    memset(bogus, 0xAA, sizeof(bogus));
    bogus[0] = 0; bogus[1] = 0; bogus[2] = 0; bogus[3] = 28;
    send_all(afd, bogus, 32);
    msleep(100);
    close(afd);

    /* Also try legacy PTH1 downgrade against a PTH2 pairing */
    int dfd = tcp_connect(47925);
    memcpy(pre, "PTH1", 4); memcpy(pre + 4, sidA, 8);
    send_all(dfd, pre, 12);
    struct pth_chan ch_dg;
    pth_chan_init(&ch_dg, keyA, 0);
    uint8_t hb[200], z32[32] = { 0 };
    struct pth_w w = { hb, 0, sizeof(hb), 0 };
    pth_w_u16(&w, PTH_VERSION); pth_w_str(&w, "Down"); pth_w_str(&w, BUILD);
    pth_w_u32(&w, 2); pth_w_bytes(&w, z32, 32); pth_w_u32(&w, 0);
    send_sealed(dfd, &ch_dg, PTH_HELLO, hb, w.n);
    uint8_t tmp[16];
    struct pollfd pf = { dfd, POLLIN, 0 };
    CHECK(poll(&pf, 1, 1000) > 0 && recv(dfd, tmp, sizeof(tmp), 0) <= 0, "f4c PTH1 downgrade closed for PTH2 pairing");
    close(dfd);
  }
  msleep(100);
  pth_client_poll(clA, 50);
  struct pth_player_stats ps[4];
  int np = pth_host_stats(sh->H, ps, 4);
  CHECK(pth_client_phase(clA) == PTH_C_READY && np == 1 && ps[0].state == 3,
        "f4a PlayerA stayed READY (not kicked by unauth preamble or downgrade)");

  /* ---- Finding 4b: PTH2 stream replay MUST fail (fresh random server nonce each accept) */
  {
    uint8_t sidR[8], keyR[32], nonce1[16], nonce2[16], rec_hello[512];
    size_t rec_len = 0;
    CHECK(!pth_client_pair("127.0.0.1", 47921, "ReplayCon", 5000, sidR, keyR), "f4b pair ReplayCon");
    msleep(100);
    struct pth_chan ch1;
    int fd1 = raw_pth2_connect_and_hello(47925, sidR, keyR, "ReplayCon", BUILD, &ch1, nonce1, rec_hello, &rec_len);
    CHECK(fd1 >= 0 && rec_len > 0, "f4b initial PTH2 hello sent");
    uint8_t t = 0, b[256]; size_t bl = 0;
    CHECK(recv_sealed(fd1, &ch1, &t, b, sizeof(b), &bl, 3000) == 0 && t == PTH_WELCOME, "f4b initial PTH2 welcomed");

    /* Replay exact recorded PTH_HELLO on a new TCP connection */
    int fd2 = tcp_connect(47925);
    uint8_t pre[12], chal2[20];
    memcpy(pre, "PTH2", 4); memcpy(pre + 4, sidR, 8);
    send_all(fd2, pre, 12);
    CHECK(recv_exact(fd2, chal2, 20, 2000) == 0 && !memcmp(chal2, "PTH2", 4), "f4b second PTH2 nonce received");
    memcpy(nonce2, chal2 + 4, 16);
    CHECK(memcmp(nonce1, nonce2, 16) != 0, "f4b server generated fresh random nonce");
    send_all(fd2, rec_hello, rec_len);
    struct pollfd pf = { fd2, POLLIN, 0 };
    uint8_t tmp[64];
    CHECK(poll(&pf, 1, 1000) > 0 && recv(fd2, tmp, sizeof(tmp), 0) <= 0, "f4b replayed PTH2 stream dropped");
    close(fd2);
    /* Original connection fd1 must STILL be alive (not kicked by replay) */
    CHECK(recv_sealed(fd1, &ch1, &t, b, sizeof(b), &bl, 2000) == 0 && t == PTH_CORE_HAVE, "f4b original conn still alive");
    close(fd1);
  }

  /* ---- Finding 4d: Legacy PTH1 works once for old consoles; replay/reuse is refused clearly */
  {
    uint8_t sidL[8], keyL[32];
    CHECK(!pth_client_pair("127.0.0.1", 47921, "OldCon", 5000, sidL, keyL), "f4d pair OldCon");
    msleep(100);
    struct pth_chan ch1;
    pth_chan_init(&ch1, keyL, 0);
    uint8_t pre[12], hb[200], z32[32] = { 0 }, wire[300];
    memcpy(pre, "PTH1", 4); memcpy(pre + 4, sidL, 8);
    struct pth_w w = { hb, 0, sizeof(hb), 0 };
    pth_w_u16(&w, PTH_VERSION); pth_w_str(&w, "OldCon"); pth_w_str(&w, BUILD);
    pth_w_u32(&w, 2); pth_w_bytes(&w, z32, 32); pth_w_u32(&w, 0);
    size_t wl = pth_seal(&ch1, PTH_HELLO, hb, w.n, wire, sizeof(wire));

    int fd1 = tcp_connect(47925);
    send_all(fd1, pre, 12);
    send_all(fd1, wire, wl);
    uint8_t t = 0, b[256]; size_t bl = 0;
    CHECK(recv_sealed(fd1, &ch1, &t, b, sizeof(b), &bl, 3000) == 0 && t == PTH_WELCOME, "f4d legacy PTH1 first connect works");

    /* Replaying the exact same PTH1 stream must be REFUSED cleanly without kicking fd1 */
    int fd2 = tcp_connect(47925);
    struct pth_chan ch2;
    pth_chan_init(&ch2, keyL, 0);
    send_all(fd2, pre, 12);
    send_all(fd2, wire, wl);
    CHECK(recv_sealed(fd2, &ch2, &t, b, sizeof(b), &bl, 3000) == 0 && t == PTH_REFUSE, "f4d legacy PTH1 replay refused clearly");
    close(fd2);
    CHECK(recv_sealed(fd1, &ch1, &t, b, sizeof(b), &bl, 2000) == 0 && t == PTH_CORE_HAVE, "f4d first legacy conn survived replay");
    close(fd1);
  }
  pth_client_free(clA);
  msleep(50);
  printf("test_f4_preamble_no_kick_and_pth2_replay: %s\n", fails == f0 ? "PASS" : "FAIL");

  /* ---- Finding 5: PTH_STATE with total == 0 MUST NOT crash (SIGFPE), must refuse cleanly */
  int f5_0 = fails;
  {
    uint8_t sid5[8], key5[32];
    CHECK(!pth_client_pair("127.0.0.1", 47921, "ZeroSt", 5000, sid5, key5), "f5 pair ZeroSt");
    msleep(100);
    struct pth_chan ch;
    int fd = raw_pth2_connect_and_hello(47925, sid5, key5, "ZeroSt", BUILD, &ch, NULL, NULL, NULL);
    CHECK(fd >= 0, "f5 connected");
    uint8_t t = 0, b[256]; size_t bl = 0;
    /* drain WELCOME, CORE_HAVE, ROSTER */
    int got_ch = 0;
    while (!got_ch && recv_sealed(fd, &ch, &t, b, sizeof(b), &bl, 2000) == 0) if (t == PTH_CORE_HAVE) got_ch = 1;
    CHECK(got_ch, "f5 got CORE_HAVE");
    /* Offer cached rom (same sha as PlayerA's uploaded rom -> server immediately sends PTH_ROM_HAVE and enters C_STATE) */
    uint8_t sha[32], ob[128];
    pth_sha256(rom, 65536, sha);
    struct pth_w ow = { ob, 0, sizeof(ob), 0 };
    pth_w_bytes(&ow, sha, 32); pth_w_u32(&ow, 65536); pth_w_str(&ow, "ROM");
    send_sealed(fd, &ch, PTH_ROM_OFFER, ob, ow.n);
    int got_rh = 0;
    while (!got_rh && recv_sealed(fd, &ch, &t, b, sizeof(b), &bl, 2000) == 0) if (t == PTH_ROM_HAVE) got_rh = 1;
    CHECK(got_rh, "f5 got ROM_HAVE");
    /* Send 8-byte PTH_STATE with total=0, off=0 */
    uint8_t zst[8] = { 0 };
    send_sealed(fd, &ch, PTH_STATE, zst, 8);
    int got_ref = 0; unsigned code = 0;
    while (!got_ref && recv_sealed(fd, &ch, &t, b, sizeof(b), &bl, 2000) == 0) {
      if (t == PTH_REFUSE) { struct pth_r rr = { b, bl, 0, 0 }; code = pth_r_u16(&rr); got_ref = 1; }
    }
    CHECK(got_ref && code == PTH_R_BAD_STATE, "f5 total==0 refused with PTH_R_BAD_STATE (got=%d code=%u)", got_ref, code);
    close(fd);
  }
  printf("test_f5_state_total_zero_no_crash: %s\n", fails == f5_0 ? "PASS" : "FAIL");

  /* ---- Finding 8: pth_r_str rejects malformed/4-byte UTF-8 and controls & server refuses PTH_HELLO */
  int f8_0 = fails;
  {
    const uint8_t bad1[] = { 4, 'A', 0xFF, 'B', 'C' };
    const uint8_t bad2[] = { 4, 0xF0, 0x9F, 0x98, 0x80 };
    const uint8_t bad3[] = { 2, 'a', 0x80 };
    const uint8_t bad4[] = { 2, 'a', 0x7F };
    const uint8_t bad5[] = { 2, 'a', 0x1F };
    const uint8_t bad6[] = { 3, 'a', 0xC0, 0x80 };          /* overlong NUL */
    const uint8_t bad7[] = { 4, 'a', 0xED, 0xA0, 0x80 };    /* surrogate */
    const uint8_t bad8[] = { 2, 'a', 0xC3 };                /* truncated */
    const uint8_t bad9[] = { 3, 'a', 0xC2, 0x85 };          /* C1 control NEL */
    const uint8_t ok2[]  = { 8, 'P', 'o', 'k', 0xC3, 0xA9, 'm', 'o', 'n' };
    const uint8_t ok1[]  = { 10, 'P', 'l', 'a', 'y', 'e', 'r', ' ', '-', '1', '~' };
    const uint8_t *bads[] = { bad1, bad2, bad3, bad4, bad5, bad6, bad7, bad8, bad9 };
    const size_t blens[] = { sizeof(bad1), sizeof(bad2), sizeof(bad3), sizeof(bad4), sizeof(bad5),
                             sizeof(bad6), sizeof(bad7), sizeof(bad8), sizeof(bad9) };
    for (unsigned i = 0; i < 9; i++) {
      struct pth_r r = { bads[i], blens[i], 0, 0 };
      char out[32] = "X";
      CHECK(pth_r_str(&r, out, sizeof(out)) == -1 && r.err == 1 && out[0] == 0, "f8 unit bad[%u] rejected", i);
    }
    {
      struct pth_r r = { ok1, sizeof(ok1), 0, 0 };
      char out[32] = "";
      CHECK(pth_r_str(&r, out, sizeof(out)) == 0 && !r.err && !strcmp(out, "Player -1~"), "f8 unit printable ASCII ok");
    }
    {
      struct pth_r r = { ok2, sizeof(ok2), 0, 0 };
      char out[32] = "";
      CHECK(pth_r_str(&r, out, sizeof(out)) == 0 && !r.err && !strcmp(out, "Pok\xC3\xA9mon"), "f8 unit 2-byte UTF-8 ok");
    }
    /* Integration: console sends PTH_HELLO with 0xFF in name and 4-byte UTF-8 in build_id -> server refuses */
    const char *bad_names[2] = { "Bad\xFFName", "OkName" };
    const char *bad_builds[2] = { BUILD, "gpsp \xF0\x9F\x98\x80" };
    for (int i = 0; i < 2; i++) {
      uint8_t sid8[8], key8[32];
      CHECK(!pth_client_pair("127.0.0.1", 47921, "UtfTest", 5000, sid8, key8), "f8 pair %d", i);
      msleep(80);
      struct pth_chan ch;
      int fd = raw_pth2_connect_and_hello(47925, sid8, key8, bad_names[i], bad_builds[i], &ch, NULL, NULL, NULL);
      CHECK(fd >= 0, "f8 connected %d", i);
      uint8_t t = 0, b[256]; size_t bl = 0;
      CHECK(recv_sealed(fd, &ch, &t, b, sizeof(b), &bl, 2000) == 0 && t == PTH_REFUSE, "f8 server refused non-ASCII hello %d (got t=0x%02x)", i, t);
      close(fd);
    }
  }
  printf("test_f8_pth_r_str_rejects_non_ascii: %s\n", fails == f8_0 ? "PASS" : "FAIL");

  free(rom);
  harness_stop(sh);
}

/* ---------------------------------------------------------------- Finding 6 */
static void test_f6_ptc7_unauth_fail_and_pr_table_lock(const char *base_cache)
{
  int f0 = fails;

  /* 6a: pair.c drops invalid hellos & bad-MAC confirms without failing (both PENDING and CONFIRMED) */
  {
    struct pth_pair a, b;
    uint8_t out[2][PTH_PAIR_DGRAM], rep[PTH_PAIR_DGRAM];
    pth_pair_init(&a, "ConA", 0);
    pth_pair_init(&b, "ConB", 0);
    pth_pair_tick(&b, out);
    pth_pair_on_message(&a, out[0], b.lens[0], rep);
    pth_pair_on_message(&b, rep, strlen((char *)rep), rep);
    CHECK(a.state == PTH_PAIR_PENDING && b.state == PTH_PAIR_PENDING, "f6a both reached PENDING");

    const char *bad_p = "PTC7{\"t\":\"h\",\"p\":\"x\"}";
    const char *bad_c = "PTC7{\"t\":\"c\",\"m\":\"00000000000000000000000000000000\"}";
    char bad_y[700];
    snprintf(bad_y, sizeof(bad_y), "PTC7{\"t\":\"h\",\"p\":\"pt7\",\"n\":\"0011223344556677\",\"k\":\"%0511d1\"}", 0);
    pth_pair_on_message(&a, (const uint8_t *)bad_p, strlen(bad_p), rep);
    pth_pair_on_message(&a, (const uint8_t *)bad_c, strlen(bad_c), rep);
    pth_pair_on_message(&a, (const uint8_t *)bad_y, strlen(bad_y), rep);
    CHECK(a.state == PTH_PAIR_PENDING, "f6a invalid PTC7 did not fail PENDING (state=%d)", a.state);

    /* Complete pairing to CONFIRMED */
    pth_pair_confirm(&a);
    pth_pair_confirm(&b);
    size_t ma = pth_pair_tick(&a, out);
    for (size_t i = 0; i < ma; i++) pth_pair_on_message(&b, out[i], a.lens[i], rep);
    size_t mb = pth_pair_tick(&b, out);
    for (size_t i = 0; i < mb; i++) pth_pair_on_message(&a, out[i], b.lens[i], rep);
    CHECK(a.state == PTH_PAIR_CONFIRMED && b.state == PTH_PAIR_CONFIRMED, "f6a both reached CONFIRMED");

    /* Spoofed PTC7 after CONFIRMED must NOT mutate state */
    pth_pair_on_message(&a, (const uint8_t *)bad_p, strlen(bad_p), rep);
    pth_pair_on_message(&a, (const uint8_t *)bad_c, strlen(bad_c), rep);
    uint8_t rej[PTH_PAIR_DGRAM];
    size_t rl = pth_pair_reject(&b, rej);
    pth_pair_on_message(&a, rej, rl, rep);
    CHECK(a.state == PTH_PAIR_CONFIRMED, "f6a CONFIRMED immune to bad hello/bad MAC/reject (state=%d)", a.state);
  }

  /* 6b: pt_netlink.c stays connected under spoofed PTC7 after ST_CONNECTED */
  {
    char d1[512], d2[512], err[200] = "", st[768] = "";
    snprintf(d1, sizeof(d1), "%s/f6_h", base_cache);
    snprintf(d2, sizeof(d2), "%s/f6_g", base_cache);
    struct pt_nl_cfg ch = { "127.0.0.2", "127.0.0.3", "host", "H6", NULL, 47933, d1, 0, 1, NULL };
    struct pt_nl_cfg cg = { "127.0.0.3", "127.0.0.2", "guest", "G6", NULL, 47933, d2, 0, 1, NULL };
    struct pt_nl *H = pt_nl_open(&ch, err, sizeof(err));
    struct pt_nl *G = pt_nl_open(&cg, err, sizeof(err));
    CHECK(H && G, "f6b open pt_nl pair (%s)", err);
    if (H && G) {
      int conn = 0;
      for (int i = 0; i < 300; i++) {
        pt_nl_status(H, st, sizeof(st));
        if (strstr(st, "\"state\": \"connected\"")) { conn = 1; break; }
        msleep(20);
      }
      CHECK(conn, "f6b pt_nl reached connected");
      /* Spoof PTC7 from guest IP 127.0.0.3 to host 127.0.0.2:47933 */
      int sfd = socket(AF_INET, SOCK_DGRAM, 0);
      struct sockaddr_in loc, dst;
      memset(&loc, 0, sizeof(loc)); loc.sin_family = AF_INET; loc.sin_addr.s_addr = inet_addr("127.0.0.3"); loc.sin_port = 0;
      bind(sfd, (struct sockaddr *)&loc, sizeof(loc));
      memset(&dst, 0, sizeof(dst)); dst.sin_family = AF_INET; dst.sin_addr.s_addr = inet_addr("127.0.0.2"); dst.sin_port = htons(47933);
      const char *bad_p = "PTC7{\"t\":\"h\",\"p\":\"x\"}";
      const char *bad_c = "PTC7{\"t\":\"c\",\"m\":\"00000000000000000000000000000000\"}";
      sendto(sfd, bad_p, strlen(bad_p), 0, (struct sockaddr *)&dst, sizeof(dst));
      sendto(sfd, bad_c, strlen(bad_c), 0, (struct sockaddr *)&dst, sizeof(dst));
      close(sfd);
      msleep(250);
      pt_nl_status(H, st, sizeof(st));
      CHECK(strstr(st, "\"state\": \"connected\"") != NULL, "f6b pt_nl still connected after spoofed PTC7: %s", st);
    }
    pt_nl_close(G);
    pt_nl_close(H);
  }

  /* 6c: 12 unconfirmed valid PTC7 hellos + 12 invalid hellos do NOT lock h->pr[8] */
  {
    char cache[512];
    snprintf(cache, sizeof(cache), "%s/f6_srv", base_cache);
    mkdir(cache, 0700);
    struct pth_trusted_core tc;
    struct srv_harness *sh = harness_start(cache, 47931, 47935, 1, NULL, &tc);
    struct sockaddr_in srv = addr_127(47931);
    uint8_t out[2][PTH_PAIR_DGRAM];
    int fds[12];
    for (int i = 0; i < 12; i++) {
      fds[i] = udp_socket();
      const char *bad = "PTC7{\"t\":\"h\",\"p\":\"x\"}";
      sendto(fds[i], bad, strlen(bad), 0, (struct sockaddr *)&srv, sizeof(srv));
      struct pth_pair p;
      pth_pair_init(&p, "Flood", 0);
      pth_pair_tick(&p, out);
      sendto(fds[i], out[0], p.lens[0], 0, (struct sockaddr *)&srv, sizeof(srv));
    }
    msleep(100);
    uint8_t sid[8], key[32];
    CHECK(!pth_client_pair("127.0.0.1", 47931, "LegitAfterFlood", 5000, sid, key),
          "f6c legit console still pairs after 12-port flood (pr[MAXP] not locked)");
    for (int i = 0; i < 12; i++) close(fds[i]);
    harness_stop(sh);
  }

  printf("test_f6_ptc7_unauth_fail_and_pr_table_lock: %s\n", fails == f0 ? "PASS" : "FAIL");
}

/* ---------------------------------------------------------------- Finding 7 */
static void test_f7_udp_echo_storm_blocked(const char *base_cache)
{
  int f0 = fails;
  char dir[512], err[200] = "";
  snprintf(dir, sizeof(dir), "%s/f7", base_cache);
  const int port = 47941;
  struct pt_nl_cfg ch = { "127.0.0.2", "127.0.0.3", "host", "H7", NULL, port, dir, 0, 1, NULL };
  struct pt_nl *H = pt_nl_open(&ch, err, sizeof(err));
  CHECK(H != NULL, "f7 open pt_nl host (%s)", err);
  if (!H) return;

  /* Socket bound to peer IP at the SAME port (47941) -> simulates spoofed port-47771 echo storm */
  int s_same = socket(AF_INET, SOCK_DGRAM, 0);
  int one = 1;
  setsockopt(s_same, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in sa_same, dst;
  memset(&sa_same, 0, sizeof(sa_same));
  sa_same.sin_family = AF_INET; sa_same.sin_addr.s_addr = inet_addr("127.0.0.3"); sa_same.sin_port = htons((uint16_t)port);
  CHECK(bind(s_same, (struct sockaddr *)&sa_same, sizeof(sa_same)) == 0, "f7 bind peer same port");
  memset(&dst, 0, sizeof(dst));
  dst.sin_family = AF_INET; dst.sin_addr.s_addr = inet_addr("127.0.0.2"); dst.sin_port = htons((uint16_t)port);

  /* Complete pairing via s_same (PTC7 comes from port 47941) + answer host's probe so diag_ok becomes 1 */
  struct pth_pair gp;
  pth_pair_init(&gp, "G7", 1);
  uint8_t out[2][PTH_PAIR_DGRAM], rbuf[2048], rep[PTH_PAIR_DGRAM];
  const double end = now_s() + 5.0;
  double next_tx = 0;
  int connected = 0;
  while (now_s() < end && !connected) {
    if (now_s() >= next_tx) {
      size_t m = pth_pair_tick(&gp, out);
      for (size_t i = 0; i < m; i++) sendto(s_same, out[i], gp.lens[i], 0, (struct sockaddr *)&dst, sizeof(dst));
      next_tx = now_s() + 0.15;
    }
    struct pollfd pf = { s_same, POLLIN, 0 };
    if (poll(&pf, 1, 20) > 0) {
      struct sockaddr_in from; socklen_t fl = sizeof(from);
      ssize_t k = recvfrom(s_same, rbuf, sizeof(rbuf), 0, (struct sockaddr *)&from, &fl);
      if (k == 15 && !memcmp(rbuf, "PT1", 3)) sendto(s_same, rbuf, (size_t)k, 0, (struct sockaddr *)&from, fl);
      else if (k >= 4 && !memcmp(rbuf, "PTC7", 4)) {
        size_t r = pth_pair_on_message(&gp, rbuf, (size_t)k, rep);
        if (r) sendto(s_same, rep, r, 0, (struct sockaddr *)&dst, sizeof(dst));
      }
    }
    char st[768];
    pt_nl_status(H, st, sizeof(st));
    if (strstr(st, "\"state\": \"connected\"")) connected = 1;
  }
  CHECK(connected, "f7 host reached connected (diag_ok=1)");

  /* Drain anything queued on s_same, then send PT1 & PTD1 from source port == port */
  while (recv(s_same, rbuf, sizeof(rbuf), MSG_DONTWAIT) > 0) {}
  uint8_t pt1[15] = { 'P','T','1', 0,0,0,7, 1,2,3,4,5,6,7,8 };
  uint8_t ptd1[64] = { 'P','T','D','1', 0,0,0,1 };
  sendto(s_same, pt1, sizeof(pt1), 0, (struct sockaddr *)&dst, sizeof(dst));
  sendto(s_same, ptd1, sizeof(ptd1), 0, (struct sockaddr *)&dst, sizeof(dst));
  int echoed_same = 0;
  const double wend = now_s() + 0.25;
  while (now_s() < wend) {
    struct pollfd pf = { s_same, POLLIN, 0 };
    if (poll(&pf, 1, 30) > 0) {
      ssize_t k = recv(s_same, rbuf, sizeof(rbuf), MSG_DONTWAIT);
      if ((k == 15 && !memcmp(rbuf, pt1, 15)) || (k == 64 && !memcmp(rbuf, ptd1, 64))) echoed_same++;
    }
  }
  CHECK(echoed_same == 0, "f7 PT1/PTD1 from source port==n->port NOT echoed (%d)", echoed_same);

  /* Ephemeral source port (>1024 and != port) MUST still be echoed for both PT1 and PTD1 */
  int s_eph = socket(AF_INET, SOCK_DGRAM, 0);
  struct sockaddr_in sa_eph;
  memset(&sa_eph, 0, sizeof(sa_eph));
  sa_eph.sin_family = AF_INET; sa_eph.sin_addr.s_addr = inet_addr("127.0.0.3"); sa_eph.sin_port = 0;
  bind(s_eph, (struct sockaddr *)&sa_eph, sizeof(sa_eph));
  sendto(s_eph, pt1, sizeof(pt1), 0, (struct sockaddr *)&dst, sizeof(dst));
  sendto(s_eph, ptd1, sizeof(ptd1), 0, (struct sockaddr *)&dst, sizeof(dst));
  int got_pt1 = 0, got_ptd1 = 0;
  const double eend = now_s() + 1.0;
  while (now_s() < eend && !(got_pt1 && got_ptd1)) {
    struct pollfd pf = { s_eph, POLLIN, 0 };
    if (poll(&pf, 1, 50) > 0) {
      ssize_t k = recv(s_eph, rbuf, sizeof(rbuf), MSG_DONTWAIT);
      if (k == 15 && !memcmp(rbuf, pt1, 15)) got_pt1 = 1;
      if (k == 64 && !memcmp(rbuf, ptd1, 64)) got_ptd1 = 1;
    }
  }
  CHECK(got_pt1 && got_ptd1, "f7 ephemeral port still receives PT1 (%d) and PTD1 (%d) echo", got_pt1, got_ptd1);

  close(s_eph);
  close(s_same);
  pt_nl_close(H);
  printf("test_f7_udp_echo_storm_blocked: %s\n", fails == f0 ? "PASS" : "FAIL");
}

/* ---------------------------------------------------------------- Finding 9 (stub backend) */
static _Bool stub_ovr(int a, int b) { (void)a; (void)b; return 1; }
static _Bool stub_ld(const void *p, size_t n) { (void)p; return n == 64; }
static _Bool stub_sv(void *p, size_t n) { memset(p, 0xAB, n); return 1; }
static size_t stub_ssz(void) { return 64; }
static uint64_t stub_hash(void) { return 0x1122334455667788ULL; }
static void stub_hl(int on) { (void)on; }
static void stub_cap(void *b, size_t n) { (void)b; (void)n; }
static size_t stub_capd(int *ovf) { if (ovf) *ovf = 0; return 0; }
static size_t stub_ls(void *b, size_t n) { if (b && n >= 8) memset(b, 0xCD, 8); return 8; }

static void *be_open(void *ctx, unsigned idx, const char *p, char *e, size_t el) { (void)ctx; (void)p; (void)e; (void)el; return (void *)(uintptr_t)(idx + 1); }
static int be_load(void *inst, const char *p) { (void)inst; (void)p; return 0; }
static void be_set_in(void *inst, unsigned port, uint32_t btn) { (void)inst; (void)port; (void)btn; }
static void be_run(void *inst) { (void)inst; }
static int be_video(void *inst, const uint16_t **px, unsigned *w, unsigned *h, size_t *p) { (void)inst; (void)px; (void)w; (void)h; (void)p; return 0; }
static int be_attach(void *inst, struct pt_link_port *port, unsigned side) { (void)inst; (void)port; (void)side; return 0; }
static void be_detach(void *inst) { (void)inst; }
static void be_close(void *inst) { (void)inst; }
static void *be_ext(void *inst, const char *sym)
{
  (void)inst;
  if (!strcmp(sym, "retro_gpsp_twin_session_overrides")) return (void *)stub_ovr;
  if (!strcmp(sym, "retro_gpsp_twin_load")) return (void *)stub_ld;
  if (!strcmp(sym, "retro_gpsp_twin_save")) return (void *)stub_sv;
  if (!strcmp(sym, "retro_gpsp_twin_state_size")) return (void *)stub_ssz;
  if (!strcmp(sym, "retro_gpsp_twin_hash")) return (void *)stub_hash;
  if (!strcmp(sym, "retro_pt_headless")) return (void *)stub_hl;
  if (!strcmp(sym, "retro_pt_link_capture")) return (void *)stub_cap;
  if (!strcmp(sym, "retro_pt_link_captured")) return (void *)stub_capd;
  if (!strcmp(sym, "retro_pt_link_state")) return (void *)stub_ls;
  return NULL;
}

static void test_f9_hash_uint32_max_no_resync_flood(const char *base_cache)
{
  int f0 = fails;
  char cache[512];
  snprintf(cache, sizeof(cache), "%s/f9", base_cache);
  mkdir(cache, 0700);
  struct pth_backend be;
  memset(&be, 0, sizeof(be));
  be.open = be_open; be.load = be_load; be.set_input = be_set_in; be.run = be_run;
  be.video = be_video; be.link_attach = be_attach; be.link_detach = be_detach;
  be.close = be_close; be.ext = be_ext;

  struct pth_trusted_core tc;
  struct srv_harness *sh = harness_start(cache, 47951, 47955, 1, &be, &tc);
  uint8_t sid[8], key[32];
  CHECK(!pth_client_pair("127.0.0.1", 47951, "HashCon", 5000, sid, key), "f9 pair HashCon");
  msleep(100);

  uint8_t *rom = make_rom(4096, 3);
  uint8_t st[64] = { 0 };
  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = "127.0.0.1"; cc.port = 47955;
  memcpy(cc.sid, sid, 8); memcpy(cc.key, key, 32);
  cc.name = "HashCon"; cc.build_id = BUILD; cc.link_abi = 2;
  cc.rom = rom; cc.rom_size = 4096; cc.title = "T";
  cc.state = st; cc.state_size = 64;
  struct pth_client *cl = pth_client_new(&cc);
  const double end = now_s() + 5.0;
  while (now_s() < end && pth_client_phase(cl) != PTH_C_READY && pth_client_phase(cl) != PTH_C_FAILED)
    pth_client_poll(cl, 20);
  CHECK(pth_client_phase(cl) == PTH_C_READY, "f9 client READY");

  pth_host_start_game(sh->H);
  while (now_s() < end && pth_client_phase(cl) != PTH_C_PLAYING && pth_client_phase(cl) != PTH_C_FAILED)
    pth_client_poll(cl, 20);
  CHECK(pth_client_phase(cl) == PTH_C_PLAYING, "f9 client PLAYING");
  {   /* the shared delay D is adaptive (picked from RTT before START): inputs start at frame D, the loops below
       * begin at frame 2, so fill frames D..1 when the measured link gave D = 1 */
    unsigned pl = 0, sl = 0, dd = 2, he = 0;
    pth_client_start_info(cl, &pl, &sl, &dd, &he);
    for (uint32_t f = dd; f < 2; f++) pth_client_input(cl, f, 0);
  }

  /* Advance 20 frames while spamming PTH_HASH(0xFFFFFFFF, bad) and future frame 59 -> ZERO resyncs! */
  for (uint32_t f = 2; f < 22; f++) {
    pth_client_hash(cl, UINT32_MAX, 0xDEADBEEFCAFEBABEULL);
    pth_client_hash(cl, 59u, 0xDEADBEEFCAFEBABEULL);
    pth_client_input(cl, f, 0);
    msleep(5);
  }
  for (int i = 0; i < 10; i++) pth_client_poll(cl, 10);
  struct pth_player_stats ps[4];
  int np = pth_host_stats(sh->H, ps, 4);
  CHECK(np == 1 && ps[0].resyncs == 0, "f9 UINT32_MAX & future PTH_HASH caused %u resyncs (expected 0)", np ? ps[0].resyncs : 99);

  /* Advance past frame 60, then send mismatched hash for frame 59 TWICE -> exactly ONE resync */
  for (uint32_t f = 22; f < 66; f++) {
    pth_client_input(cl, f, 0);
    msleep(2);
  }
  pth_client_hash(cl, 59u, 0xBADBADBADBADBAD0ULL);
  pth_client_poll(cl, 20);
  pth_client_input(cl, 66, 0);
  msleep(50);
  pth_client_hash(cl, 59u, 0xBADBADBADBADBAD0ULL);
  pth_client_poll(cl, 20);
  pth_client_input(cl, 67, 0);
  pth_client_input(cl, 68, 0);
  msleep(100);
  for (int i = 0; i < 10; i++) pth_client_poll(cl, 10);
  np = pth_host_stats(sh->H, ps, 4);
  CHECK(np == 1 && ps[0].resyncs == 1, "f9 legitimate mismatch triggers once (got %u resyncs)", np ? ps[0].resyncs : 99);

  pth_client_free(cl);
  free(rom);
  harness_stop(sh);
  printf("test_f9_hash_uint32_max_no_resync_flood: %s\n", fails == f0 ? "PASS" : "FAIL");
}

int main(int argc, char **argv)
{
  if (argc < 2) { fprintf(stderr, "usage: room_sec <cache dir>\n"); return 2; }
  mkdir(argv[1], 0700);
  test_f1_resync_int_overflow();
  test_f2_client_caps_and_oneshot_upload();
  test_f3_pairing_hijack_and_sid_binding(argv[1]);
  test_f4_f5_f8_server_tcp(argv[1]);
  test_f6_ptc7_unauth_fail_and_pr_table_lock(argv[1]);
  test_f7_udp_echo_storm_blocked(argv[1]);
  test_f9_hash_uint32_max_no_resync_flood(argv[1]);
  printf("RESULT room_sec=%s\n", fails ? "FAIL" : "PASS");
  return fails != 0;
}
