/* Phone-room server regression test WITHOUT emulators (x86_64, one process): the link server over real UDP pairing
 * and TCP on 127.0.0.1, driven by the real console client (pth_client) and one raw sealed-protocol socket.
 * Covers the field report "R2 ends with: the phone closed the connection":
 *   - a pairing is NOT used up by a connection: R2 again after a refusal / a game / a hiccup reconnects with the
 *     same session (key from link.sock), a stale connection of the same console is replaced;
 *   - many pairings never fill the session table (they used to stop being stored after 8);
 *   - PT1 echo probes of the console app (same UDP port) are not pairing peers and are never answered;
 *   - every refusal reaches the console with its real reason AND the phone (PTH_EV_REFUSED), also when the console
 *     is in the middle of a big upload (no TCP reset that swallows the reason);
 *   - a real 32 MiB game + state upload; two DIFFERENT games in one room (nothing is refused, only identical
 *     sha256 are stored once); the phone's player is slot 0 even when a console joined first; room full counts it;
 *   - start with nobody ready is refused (the server says why).
 *
 *   room_sess <cache dir>        Prints RESULT room_sess=PASS/FAIL. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "pt_host.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_proto.h"

#define PAIR_PORT 47891
#define TCP_PORT 47895
#define BUILD "gpsp 2.0.0 src:feedfacecafe"

static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { fprintf(stderr, "CHECK FAILED: " __VA_ARGS__); fputc('\n', stderr); fails++; } } while (0)

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}
static void msleep(int ms) { struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L }; nanosleep(&ts, NULL); }

/* ---------------------------------------------------------------- server events */
struct evrec { int ev, slot, v; char text[200]; };
static struct evrec evs[1024];
static int nev;
static pthread_mutex_t evmu = PTHREAD_MUTEX_INITIALIZER;

static void hev(void *ctx, int e, int slot, int v, const char *text)
{
  (void)ctx;
  pthread_mutex_lock(&evmu);
  if ((e == PTH_EV_LOG || e == PTH_EV_REFUSED || e == PTH_EV_ERROR || e == PTH_EV_NOTICE) && nev < 1024) {
    evs[nev].ev = e; evs[nev].slot = slot; evs[nev].v = v;
    snprintf(evs[nev].text, sizeof(evs[nev].text), "%s", text ? text : "");
    nev++;
  }
  pthread_mutex_unlock(&evmu);
  if (e == PTH_EV_REFUSED || e == PTH_EV_ERROR || e == PTH_EV_NOTICE) fprintf(stderr, "[server] ev %d slot %d v %d %s\n", e, slot, v, text ? text : "");
}
/* events of kind e since mark whose text contains sub (and, when code >= 0, value == code) */
static int ev_count(int from, int e, int code, const char *sub)
{
  int n = 0;
  pthread_mutex_lock(&evmu);
  for (int i = from; i < nev; i++)
    if (evs[i].ev == e && (code < 0 || evs[i].v == code) && (!sub || strstr(evs[i].text, sub))) n++;
  pthread_mutex_unlock(&evmu);
  return n;
}
static int ev_mark(void) { pthread_mutex_lock(&evmu); int n = nev; pthread_mutex_unlock(&evmu); return n; }
static int ev_wait(int from, int e, int code, const char *sub, double secs)
{
  const double end = now_s() + secs;
  int n;
  while ((n = ev_count(from, e, code, sub)) == 0 && now_s() < end) msleep(10);
  return n;
}
/* wait until the server reports `want` players (and when `ready_only`, all in state 3 = C_READY) */
static int wait_players(struct pth_host *h, int want, int ready_only, double secs)
{
  const double end = now_s() + secs;
  struct pth_player_stats ps[4];
  for (;;) {
    int n = pth_host_stats(h, ps, 4);
    int ok = n == want;
    if (ok && ready_only) {
      for (int i = 0; i < n; i++) if (ps[i].state != 3) ok = 0;
    }
    if (ok) return 1;
    if (now_s() >= end) return 0;
    msleep(10);
  }
}

static const char *exe = "/proc/self/exe";
static const char *bundled_cb(void *ctx, const char *build_id) { (void)ctx; return strcmp(build_id, BUILD) ? NULL : exe; }
static void *server_main(void *h) { pth_host_run(h); return NULL; }

/* ---------------------------------------------------------------- data */
static uint8_t *make_rom(size_t n, unsigned seed, int valid)
{
  uint8_t *r = malloc(n);
  uint32_t x = seed * 2654435761u + 1;
  for (size_t i = 0; i < n; i++) { x = x * 1664525u + 1013904223u; r[i] = (uint8_t)(x >> 24); }
  memset(r + 0xA0, 'A' + (int)(seed % 20), 12);
  r[0xB2] = valid ? 0x96 : 0x00;
  uint8_t c = 0;
  for (unsigned i = 0xA0; i <= 0xBC; i++) c = (uint8_t)(c - r[i]);
  r[0xBD] = (uint8_t)(c - 0x19);
  return r;
}

static const char *CACHE;

struct console {
  struct pth_client *c;
  uint8_t *rom, *state;
  size_t rom_n, state_n;
  uint8_t sid[8], key[32];
};

static int pair_console(struct console *k, const char *name)
{
  int mk = ev_mark();
  if (pth_client_pair("127.0.0.1", PAIR_PORT, name, 5000, k->sid, k->key)) return -1;
  char want[64];
  snprintf(want, sizeof(want), "paired with %s", name);
  return ev_wait(mk, PTH_EV_LOG, -1, want, 5.0) >= 1 ? 0 : -1;
}

static void open_client(struct console *k, const char *name, const char *build, unsigned abi, uint8_t *rom, size_t rom_n)
{
  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = "127.0.0.1"; cc.port = TCP_PORT;
  memcpy(cc.sid, k->sid, 8); memcpy(cc.key, k->key, 32);
  cc.name = name; cc.build_id = build; cc.link_abi = abi;
  k->rom = rom; k->rom_n = rom_n;
  if (!k->state) { k->state_n = 300000; k->state = calloc(1, k->state_n); }
  cc.rom = rom; cc.rom_size = rom_n; cc.title = "TEST";
  cc.state = k->state; cc.state_size = k->state_n;
  k->c = pth_client_new(&cc);
}

/* poll until the phase is `want`, or the client failed / ended; returns the phase */
static int drive(struct pth_client *c, int want, double secs)
{
  const double end = now_s() + secs;
  int ph = pth_client_phase(c);
  while (now_s() < end && ph != want && ph != PTH_C_FAILED && ph != PTH_C_ENDED) ph = pth_client_poll(c, 20);
  return ph;
}

static void close_client(struct console *k) { if (k->c) pth_client_free(k->c); k->c = NULL; }

/* ---------------------------------------------------------------- raw sealed socket (mid-upload refusal) */
static int raw_midstream_refusal(const uint8_t sid[8], const uint8_t key[32], char *reason, size_t rl)
{
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET; a.sin_port = htons(TCP_PORT); a.sin_addr.s_addr = inet_addr("127.0.0.1");
  if (connect(fd, (struct sockaddr *)&a, sizeof(a))) return -1;
  fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
  struct pth_chan ch;
  pth_chan_init(&ch, key, 0);
  uint8_t pre[12];
  memcpy(pre, "PTH1", 4); memcpy(pre + 4, sid, 8);
  send(fd, pre, 12, 0);
  uint8_t b[400], *out = NULL;
  size_t out_n = 0, out_cap = 0, sent = 0;
#define QUEUE(type, body, blen) do { \
    if (out_n + (blen) + PTH_OVERHEAD > out_cap) { out_cap = (out_n + (blen) + PTH_OVERHEAD) * 2; out = realloc(out, out_cap); } \
    out_n += pth_seal(&ch, (type), (body), (blen), out + out_n, out_cap - out_n); } while (0)
  struct pth_w w = { b, 0, sizeof(b), 0 };
  uint8_t zero[32] = { 0 };
  pth_w_u16(&w, PTH_VERSION); pth_w_str(&w, "RawConsole"); pth_w_str(&w, BUILD); pth_w_u32(&w, 2); pth_w_bytes(&w, zero, 32); pth_w_u32(&w, 0);
  QUEUE(PTH_HELLO, b, w.n);
  uint8_t in[65536 * 4];
  size_t in_n = 0;
  int stage = 0, rc = -2, closed = 0;
  reason[0] = 0;
  const double end = now_s() + 20;
  while (now_s() < end && !closed) {
    while (sent < out_n) {
      ssize_t k = send(fd, out + sent, out_n - sent, MSG_NOSIGNAL);
      if (k <= 0) break;
      sent += (size_t)k;
    }
    struct pollfd pf = { fd, POLLIN | (sent < out_n ? POLLOUT : 0), 0 };
    poll(&pf, 1, 20);
    ssize_t k = recv(fd, in + in_n, sizeof(in) - in_n, MSG_DONTWAIT);
    if (k == 0) closed = 1;
    else if (k < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) closed = 1;
    else if (k > 0) in_n += (size_t)k;
    size_t pos = 0;
    for (;;) {
      size_t used, bl; uint8_t t; const uint8_t *body;
      int o = pth_open(&ch, in + pos, in_n - pos, &used, &t, &body, &bl);
      if (o <= 0) break;
      pos += used;
      if (t == PTH_CORE_HAVE && stage == 0) {                     /* offer a 9 MiB game, then answer ROM_NEED with a bad stream */
        uint8_t ob[128];
        struct pth_w o2 = { ob, 0, sizeof(ob), 0 };
        pth_w_bytes(&o2, zero, 32); pth_w_u32(&o2, 9u << 20); pth_w_str(&o2, "RAW");
        QUEUE(PTH_ROM_OFFER, ob, o2.n);
        stage = 1;
      } else if (t == PTH_ROM_NEED && stage == 1) {
        static uint8_t chunk[PTH_CHUNK + 4];
        memset(chunk, 0x5a, sizeof(chunk));
        for (unsigned i = 0; i < 128; i++) {                      /* 8 MiB; the very first chunk has a wrong offset */
          uint32_t off = i == 0 ? 7 : i * PTH_CHUNK;
          chunk[0] = (uint8_t)(off >> 24); chunk[1] = (uint8_t)(off >> 16); chunk[2] = (uint8_t)(off >> 8); chunk[3] = (uint8_t)off;
          QUEUE(PTH_ROM_CHUNK, chunk, sizeof(chunk));
        }
        stage = 2;
      } else if (t == PTH_REFUSE) {
        struct pth_r r = { body, bl, 0, 0 };
        rc = (int)pth_r_u16(&r);
        pth_r_str(&r, reason, rl);
      }
    }
    if (pos) { memmove(in, in + pos, in_n - pos); in_n -= pos; }
  }
  close(fd);
  free(out);
  return rc;
}

static int count_games(void)
{
  char d[700];
  snprintf(d, sizeof(d), "%s/content", CACHE);
  DIR *dp = opendir(d);
  struct dirent *de;
  int n = 0;
  while (dp && (de = readdir(dp))) { size_t l = strlen(de->d_name); if (l > 4 && !strcmp(de->d_name + l - 4, ".gba")) n++; }
  if (dp) closedir(dp);
  return n;
}

int main(int argc, char **argv)
{
  setenv("PIXELTETHER_R2_HOLD", "1", 0);   /* tests tap R2 to end a link (the consoles need a 1 s hold) */
  if (argc < 2) { fprintf(stderr, "usage: room_sess <cache dir>\n"); return 2; }
  CACHE = argv[1];
  mkdir(CACHE, 0700);

  struct pth_trusted_core tc;
  memset(&tc, 0, sizeof(tc));
  uint64_t sz = 0;
  pth_file_sha256(exe, tc.sha256, &sz);
  tc.size = (uint32_t)sz; tc.link_abi = 2;
  snprintf(tc.abi, sizeof(tc.abi), "x86_64");
  snprintf(tc.build_id, sizeof(tc.build_id), "%s", BUILD);

  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.be = NULL;                                        /* no game starts here that needs an emulator */
  hc.name = "TestPhone"; hc.cache_dir = CACHE; hc.abi = "x86_64"; hc.bind_ip = "127.0.0.1";
  hc.pair_port = PAIR_PORT; hc.pth_port = TCP_PORT; hc.auto_accept = 1; hc.max_players = 4; hc.hash_every = 60;
  hc.trusted = &tc; hc.ntrusted = 1; hc.bundled_core = bundled_cb; hc.event = hev;
  struct pth_host *H = pth_host_new(&hc);
  int mk = ev_mark(), ph;
  pthread_t th;
  pthread_create(&th, NULL, server_main, H);
  CHECK(ev_wait(mk, PTH_EV_LOG, -1, "room open:", 5.0) >= 1, "server opened room ports");

  uint8_t *romA = make_rom(1u << 20, 1, 1), *romB = make_rom(1u << 20, 2, 1);
  struct console A = { 0 }, B = { 0 }, C = { 0 }, D = { 0 };

  /* ---- 1. a pairing survives its connections (R2 again), a stale connection is replaced */
  CHECK(!pair_console(&A, "ConA"), "pair A");
  open_client(&A, "ConA", BUILD, 2, romA, 1u << 20);
  ph = drive(A.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "first connection reaches READY (phase %d: %s)", ph, pth_client_error(A.c));
  CHECK(wait_players(H, 1, 1, 5.0), "server sees first connection READY");
  close_client(&A);
  CHECK(wait_players(H, 0, 0, 5.0), "server dropped first connection");
  open_client(&A, "ConA", BUILD, 2, romA, 1u << 20);
  ph = drive(A.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "second connection with the SAME pairing reaches READY (phase %d: %s)", ph, pth_client_error(A.c));
  CHECK(wait_players(H, 1, 1, 5.0), "server sees second connection READY");
  struct console A2 = A;
  A2.c = NULL;
  open_client(&A2, "ConA", BUILD, 2, romA, 1u << 20);      /* the console pressed R2 again without the first one being closed */
  ph = drive(A2.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "third connection replaces the stale one (phase %d: %s)", ph, pth_client_error(A2.c));
  {
    const double end = now_s() + 5;
    ph = pth_client_phase(A.c);
    while (now_s() < end && ph != PTH_C_FAILED && ph != PTH_C_ENDED) ph = pth_client_poll(A.c, 20);
    CHECK(ph == PTH_C_FAILED || ph == PTH_C_ENDED, "the replaced connection was closed");
  }
  close_client(&A); close_client(&A2);
  CHECK(wait_players(H, 0, 0, 5.0), "server dropped replaced/replacement connections");

  /* ---- 2. many pairings do not fill the session table */
  static struct console many[12];
  int okp = 0;
  for (int i = 0; i < 12; i++) { char nm[16]; snprintf(nm, sizeof(nm), "Many%d", i); okp += !pair_console(&many[i], nm); }
  CHECK(okp == 12, "12 pairings (%d)", okp);
  open_client(&many[11], "Many11", BUILD, 2, romA, 1u << 20);
  ph = drive(many[11].c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "newest of 12 unused pairings works (%s)", pth_client_error(many[11].c));
  close_client(&many[11]);
  CHECK(wait_players(H, 0, 0, 5.0), "server dropped Many11");
  open_client(&many[0], "Many0", BUILD, 2, romA, 1u << 20);
  ph = drive(many[0].c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "oldest of 12 unused pairings still works (%s)", pth_client_error(many[0].c));
  close_client(&many[0]);
  CHECK(wait_players(H, 0, 0, 5.0), "server dropped Many0");

  /* ---- 3. PT1 echo probes are not pairing peers and are never answered */
  {
    int sk[24];
    struct sockaddr_in a;
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(PAIR_PORT); a.sin_addr.s_addr = inet_addr("127.0.0.1");
    for (int i = 0; i < 24; i++) {
      sk[i] = socket(AF_INET, SOCK_DGRAM, 0);
      uint8_t probe[15] = { 'P', 'T', '1', 0, 0, 0, (uint8_t)i, 9, 9, 9, 9, 9, 9, 9, 9 };
      sendto(sk[i], probe, sizeof(probe), 0, (struct sockaddr *)&a, sizeof(a));
    }
    msleep(1300);
    int answered = 0;
    for (int i = 0; i < 24; i++) { uint8_t t[64]; if (recv(sk[i], t, sizeof(t), MSG_DONTWAIT) > 0) answered++; close(sk[i]); }
    CHECK(answered == 0, "PT1 probes were answered %d times (a pairing hello went to a console that only probed)", answered);
    struct console P = { 0 };
    CHECK(!pair_console(&P, "AfterProbes"), "pairing still works after a flood of PT1 probes");
  }

  /* ---- 4. refusals: the console reads the real reason, the phone gets PTH_EV_REFUSED */
  mk = ev_mark();
  CHECK(!pair_console(&B, "ConB"), "pair B");
  open_client(&B, "ConB", "gpsp 9.9.9 src:000000000000", 2, romA, 1u << 20);
  ph = drive(B.c, PTH_C_READY, 10);
  CHECK(ph == PTH_C_FAILED && strstr(pth_client_error(B.c), "refused:") && strstr(pth_client_error(B.c), "trusted"),
        "unknown build: console error '%s'", pth_client_error(B.c));
  CHECK(ev_wait(mk, PTH_EV_REFUSED, PTH_R_CORE, "trusted", 5.0) == 1 && ev_count(mk, PTH_EV_REFUSED, PTH_R_CORE, "trusted") == 1, "phone told about the core refusal");
  close_client(&B);

  uint8_t *big = calloc(1, 33u << 20);
  memcpy(big, romA, 0xC0);
  mk = ev_mark();
  open_client(&B, "ConB", BUILD, 2, big, 33u << 20);
  ph = drive(B.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_FAILED && strstr(pth_client_error(B.c), "32 MiB"), "game over 32 MiB: console error '%s'", pth_client_error(B.c));
  CHECK(ev_wait(mk, PTH_EV_REFUSED, PTH_R_TOO_BIG, "32 MiB", 5.0) == 1 && ev_count(mk, PTH_EV_REFUSED, PTH_R_TOO_BIG, "32 MiB") == 1, "phone told about the size refusal");
  close_client(&B);
  free(big);

  uint8_t *badrom = make_rom(300000, 77, 0);
  mk = ev_mark();
  open_client(&B, "ConB", BUILD, 2, badrom, 300000);
  ph = drive(B.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_FAILED && strstr(pth_client_error(B.c), "not a GBA game"), "bad header: console error '%s'", pth_client_error(B.c));
  CHECK(ev_wait(mk, PTH_EV_REFUSED, PTH_R_BAD_ROM, "GBA", 5.0) == 1 && ev_count(mk, PTH_EV_REFUSED, PTH_R_BAD_ROM, "GBA") == 1, "phone told about the header refusal");
  close_client(&B);
  free(badrom);

  mk = ev_mark();
  {
    char reason[200];
    struct console R = { 0 };
    CHECK(!pair_console(&R, "RawCon"), "pair raw console");
    int code = raw_midstream_refusal(R.sid, R.key, reason, sizeof(reason));
    CHECK(code == PTH_R_BAD_ROM && strstr(reason, "bad upload chunk"),
          "refusal in the middle of an 8 MiB upload still reaches the console (code %d '%s')", code, reason);
    CHECK(ev_wait(mk, PTH_EV_REFUSED, PTH_R_BAD_ROM, "bad upload chunk", 5.0) == 1 && ev_count(mk, PTH_EV_REFUSED, PTH_R_BAD_ROM, "bad upload chunk") == 1, "phone told about the mid-upload refusal");
  }

  /* an unknown pairing: nothing sealed can be said to the console, but the phone says it, and the console's
   * client explains it (not just "closed") */
  mk = ev_mark();
  {
    struct console U = { 0 };
    memset(U.sid, 0x42, 8); memset(U.key, 0x17, 32);
    open_client(&U, "Stranger", BUILD, 2, romA, 1u << 20);
    ph = drive(U.c, PTH_C_READY, 10);
    CHECK(ph == PTH_C_FAILED && strstr(pth_client_error(U.c), "pairing"), "unknown pairing: console error '%s'", pth_client_error(U.c));
    CHECK(ev_wait(mk, PTH_EV_ERROR, -1, "valid pairing", 5.0) == 1 && ev_count(mk, PTH_EV_ERROR, -1, "valid pairing") == 1, "phone told about the unknown pairing");
    close_client(&U);
  }
  CHECK(wait_players(H, 0, 0, 5.0), "server idle after refusals");

  /* ---- 5. a real 32 MiB game and its state, within the limits */
  {
    const size_t n32 = PTH_MAX_ROM;
    uint8_t *r32 = make_rom(n32, 5, 1);
    struct console L = { 0 };
    CHECK(!pair_console(&L, "Big32"), "pair Big32");
    L.state_n = PTH_MAX_STATE - 1024; L.state = calloc(1, L.state_n);
    const double t0 = now_s();
    open_client(&L, "Big32", BUILD, 2, r32, n32);
    ph = drive(L.c, PTH_C_READY, 90);
    CHECK(ph == PTH_C_READY, "32 MiB game + ~2 MiB state reach READY (phase %d: %s)", ph, pth_client_error(L.c));
    printf("32 MiB upload: %.1f s on loopback\n", now_s() - t0);
    uint8_t sha[32];
    pth_sha256(r32, n32, sha);
    char hex[65], path[800];
    pth_hex_encode(sha, 32, hex);
    snprintf(path, sizeof(path), "%s/content/%s.gba", CACHE, hex);
    struct stat st;
    CHECK(!stat(path, &st) && (size_t)st.st_size == n32, "32 MiB game stored on the phone");
    close_client(&L);
    free(r32); free(L.state);
    CHECK(wait_players(H, 0, 0, 5.0), "server dropped Big32");
  }

  /* ---- 6. different games in one room: nothing refused, identical sha256 stored once */
  mk = ev_mark();
  const int games0 = count_games();
  CHECK(!pair_console(&A, "GameA") && !pair_console(&B, "GameB") && !pair_console(&C, "GameC"), "pair three consoles");
  open_client(&A, "GameA", BUILD, 2, romA, 1u << 20);
  ph = drive(A.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "console A (game A) READY");
  open_client(&B, "GameB", BUILD, 2, romB, 1u << 20);
  ph = drive(B.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "console B with ANOTHER game READY, not refused (%s)", pth_client_error(B.c));
  open_client(&C, "GameC", BUILD, 2, romA, 1u << 20);
  ph = drive(C.c, PTH_C_READY, 20);
  CHECK(ph == PTH_C_READY, "console C with game A READY (%s)", pth_client_error(C.c));
  CHECK(wait_players(H, 3, 1, 5.0), "server sees all three consoles READY");
  CHECK(ev_count(mk, PTH_EV_REFUSED, -1, NULL) == 0, "no refusal in a room of different games");
  CHECK(ev_wait(mk, PTH_EV_NOTICE, -1, "different games", 5.0) >= 1, "a notice (not a refusal) tells that games differ");
  {
    char t[128];
    unsigned nc = pth_client_notice(B.c, t, sizeof(t));
    const double end = now_s() + 3.0;
    while (!nc && now_s() < end) { pth_client_poll(B.c, 20); nc = pth_client_notice(B.c, t, sizeof(t)); }
    CHECK(nc == PTH_N_ROM_DIFFERS, "console B got the notice");
  }
  CHECK(count_games() - games0 <= 1, "games A and B stored once each (%d new files)", count_games() - games0);

  /* ---- 7. the phone's own player is slot 0 even when consoles joined first; the room counts it */
  {
    struct pth_player_stats ps[4];
    int n = pth_host_stats(H, ps, 4), c0 = -1;
    for (int i = 0; i < n; i++) if (ps[i].slot == 0) c0 = i;
    CHECK(c0 >= 0, "a console holds slot 0 before the phone plays");
    struct pth_local_cfg lc;
    memset(&lc, 0, sizeof(lc));
    lc.rom = romA; lc.rom_size = 1u << 20; lc.name = "ThisPhone"; lc.core_path = exe;
    uint8_t *junk = calloc(1, 4096);
    struct pth_local_cfg jc = lc;
    jc.rom = junk; jc.rom_size = 4096;
    CHECK(pth_host_add_local(H, &jc) == -5, "a file that is not a GBA game: -5");
    free(junk);
    CHECK(pth_host_add_local(H, &lc) == 0, "add_local -> slot 0 with consoles already in the room");
    n = pth_host_stats(H, ps, 4);
    int seen[4] = { 0 }, okl = 0, okb = 1;
    for (int i = 0; i < n; i++) {
      if (ps[i].slot >= 0 && ps[i].slot < 4) seen[ps[i].slot]++;
      if (ps[i].slot == 0 && !strcmp(ps[i].name, "ThisPhone")) okl = 1;
      if (strcmp(ps[i].build, BUILD) != 0) okb = 0;
    }
    CHECK(n == 4 && okl && seen[0] == 1 && seen[1] == 1 && seen[2] == 1 && seen[3] == 1,
          "phone is Player 1 (n=%d), consoles moved to slots 2-4 without clashes", n);
    CHECK(okb, "pth_host_stats reports each player's core build id");
    mk = ev_mark();
    CHECK(!pair_console(&D, "GameD"), "pair D");
    open_client(&D, "GameD", BUILD, 2, romB, 1u << 20);
    ph = drive(D.c, PTH_C_READY, 10);
    CHECK(ph == PTH_C_FAILED && strstr(pth_client_error(D.c), "room full"), "room with the phone + 3 consoles is full: '%s'", pth_client_error(D.c));
    close_client(&D);
    CHECK(pth_host_remove_local(H) == 0, "remove_local");
  }

  /* ---- 8. nobody ready: the phone says why (no emulator needed: refused before anything opens). One console alone
   * is a valid game now (tools/t_room.sh single runs it with the real core) */
  close_client(&A); close_client(&B); close_client(&C);
  CHECK(wait_players(H, 0, 0, 5.0), "server dropped A, B, C before empty start");
  mk = ev_mark();
  pth_host_start_game(H);
  CHECK(ev_wait(mk, PTH_EV_ERROR, -1, "start:", 5.0) >= 1, "start with nobody ready: reason shown to the phone");

  pth_host_stop(H);
  pthread_join(th, NULL);
  pth_host_free(H);
  free(romA); free(romB);
  printf("RESULT room_sess=%s\n", fails ? "FAIL" : "PASS");
  return fails != 0;
}
