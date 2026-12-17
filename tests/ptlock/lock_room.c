/* Headless x86_64/arm64 test for ptlock phone-room lockstep mode (nes_pixeltether_libretro.so + pth_host).
 *
 * Starts an in-process relay-only pth_host lockstep server on 127.0.0.1 and forks real child processes,
 * each dlopen()ing nes_pixeltether_libretro.so (which loads stock fceumm_libretro.so from PTL_STOCK_DIR).
 * Children are forked while the parent is single-threaded (before starting the server thread) so fork()
 * is strictly async-signal-safe.
 *
 * Usage: lock_room <nes_pixeltether_libretro.so> <lock_test.nes> <lock_test_b.nes> <stock_dir> <work_dir> [frames]
 *
 * Scenarios (printing RESULT lock_room_<name>=PASS|FAIL):
 *   2p       : 2 players via status.json/session.json (peer_kind=android_host), 600 frames, equal hashes & RAM,
 *              both pads reach the game, guest SRAM stays frozen during session, 0 resyncs
 *   restore  : Player 1 presses R2 to end -> guest returns to its own game & SRAM keeps advancing
 *   full     : 3rd NES player (via PT_PHONE_TEST) refused with the room-full message (PTH_R_FULL)
 *   diffrom  : player with lock_test_b.nes refused with the different-games message (PTH_R_ROM_MISMATCH)
 *   wrongsys : NES player joining a SNES room refused with the wrong-system message (PTH_R_SYSTEM)
 *   resync   : deliberate RAM corruption in slot 1 at frame 200 -> server resyncs -> equal hashes at end */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "libretro.h"
#include "pt_host.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_proto.h"

#define MAX_CON 3

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static void msleep(int ms)
{
  if (ms <= 0) return;
  struct timespec ts = { ms / 1000, (long)(ms % 1000) * 1000000L };
  nanosleep(&ts, NULL);
}

/* ---------------------------------------------------------------- shared console state */
struct con {
  volatile int hold, r2, quit, loaded, load_failed;
  volatile uint32_t frames;
  volatile int state;
  volatile uint32_t lframe, hashes, stalls, resyncs;
  volatile int host, slot, players, is_room;
  volatile int snap_at, snap_done, snap_release;
  volatile uint32_t snap_frame, snap_hashes;
  volatile int corrupt_at, corrupted;
  volatile uint64_t snap_hash;
  uint8_t snap[16], snap_sram[2], snap_csram[2], snap_cmagic[2];
  uint8_t ram[16], sram[2], csram[2], cmagic[2];
  volatile int has_sram;
  volatile int m_p1, m_p2, m_full, m_diff, m_sys, m_ended_r2, m_room_end;
  char last[256];
  volatile int phone_test_ready;
  char phone_test[256];
  char opt_key[64], opt_val[64];
};

static struct con *C;
static int me;
static unsigned seed;
static char my_name[32];
static uint16_t cur_pad;

static void on_msg(const char *m)
{
  struct con *c = &C[me];
  if (!m) return;
  snprintf(c->last, sizeof(c->last), "%s", m);
  if (strstr(m, "Player 1")) c->m_p1++;
  if (strstr(m, "Player 2")) c->m_p2++;
  if (strstr(m, "room is full")) c->m_full++;
  if (strstr(m, "different games")) c->m_diff++;
  if (strstr(m, "wrong system")) c->m_sys++;
  if (strstr(m, "Link ended (R2)")) c->m_ended_r2++;
  if (strstr(m, "Room ended")) c->m_room_end++;
  fprintf(stderr, "[con %d osd] %s\n", me, m);
}

static bool env_cb(unsigned cmd, void *data)
{
  switch (cmd & 0xFFFFu) {
  case RETRO_ENVIRONMENT_SET_MESSAGE:
    if (data) on_msg(((const struct retro_message *)data)->msg);
    return true;
  case RETRO_ENVIRONMENT_GET_LANGUAGE:
    if (data) *(unsigned *)data = RETRO_LANGUAGE_ENGLISH;
    return true;
  case RETRO_ENVIRONMENT_GET_USERNAME:
    if (data) *(const char **)data = my_name;
    return true;
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    if (data) *(const char **)data = ".";
    return true;
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
    return true;
  case RETRO_ENVIRONMENT_GET_CAN_DUPE:
    if (data) *(bool *)data = true;
    return true;
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
  case RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE:
    return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = (struct retro_variable *)data;
    if (v && v->key && C[me].opt_key[0] && !strcmp(v->key, C[me].opt_key)) {
      v->value = C[me].opt_val;
      return true;
    }
    return false;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    if (data) *(bool *)data = false;
    return true;
  default:
    return false;
  }
}

static void video_cb(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void asample_cb(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t abatch_cb(const int16_t *d, size_t f) { (void)d; return f; }
static void poll_cb(void) {}
static int16_t input_cb(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  (void)dev; (void)idx;
  if (port) return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)cur_pad;
  return id < 16 ? (int16_t)((cur_pad >> id) & 1u) : 0;
}

static uint64_t fnv1a_state(size_t (*p_ser_sz)(void), bool (*p_ser)(void *, size_t))
{
  size_t n = p_ser_sz();
  if (!n) return 0;
  uint8_t *buf = calloc(1, n);
  if (!buf) return 0;
  uint64_t h = 0;
  if (p_ser(buf, n)) {
    h = 0xcbf29ce484222325ULL;
    for (size_t i = 0; i < n; i++) { h ^= buf[i]; h *= 0x100000001b3ULL; }
  }
  free(buf);
  return h;
}

static void child_main(int i, const char *core, const char *rom, const char *dir, int use_status_files)
{
  me = i;
  seed = 0x1234u ^ ((unsigned)(i + 1) * 0x9E3779B9u);
  snprintf(my_name, sizeof(my_name), "Nes%d", i + 1);
  if (use_status_files) {
    char st[600];
    snprintf(st, sizeof(st), "%s/status.json", dir);
    setenv("PIXELTETHER_STATUS", st, 1);
    unsetenv("PT_PHONE_TEST");
  } else {
    unsetenv("PIXELTETHER_STATUS");
    unsetenv("PT_PHONE_TEST");
  }
  if (chdir(dir) != 0) _exit(2);

  void *h = dlopen(core, RTLD_NOW | RTLD_LOCAL);
  if (!h) { fprintf(stderr, "[con %d] dlopen: %s\n", i, dlerror()); C[i].load_failed = 1; _exit(2); }
#define F(n) __typeof__(&n) p_##n = (__typeof__(&n))dlsym(h, #n)
  F(retro_set_environment); F(retro_set_video_refresh); F(retro_set_audio_sample); F(retro_set_audio_sample_batch);
  F(retro_set_input_poll); F(retro_set_input_state); F(retro_init); F(retro_load_game); F(retro_run);
  F(retro_get_memory_data); F(retro_get_memory_size); F(retro_serialize_size); F(retro_serialize);
  F(retro_unload_game); F(retro_deinit);
#undef F
  void (*p_ptl_status)(char *, size_t) = (void (*)(char *, size_t))dlsym(h, "ptl_status");
  if (!p_retro_run || !p_ptl_status) { C[i].load_failed = 1; _exit(2); }

  p_retro_set_environment(env_cb);
  p_retro_set_video_refresh(video_cb);
  p_retro_set_audio_sample(asample_cb);
  p_retro_set_audio_sample_batch(abatch_cb);
  p_retro_set_input_poll(poll_cb);
  p_retro_set_input_state(input_cb);
  p_retro_init();

  FILE *f = fopen(rom, "rb");
  if (!f) { C[i].load_failed = 1; _exit(3); }
  fseek(f, 0, SEEK_END);
  long rsz = ftell(f);
  fseek(f, 0, SEEK_SET);
  uint8_t *rbuf = rsz > 0 ? malloc((size_t)rsz) : NULL;
  if (!rbuf || fread(rbuf, 1, (size_t)rsz, f) != (size_t)rsz) { fclose(f); free(rbuf); C[i].load_failed = 1; _exit(3); }
  fclose(f);

  struct retro_game_info gi = { rom, rbuf, (size_t)rsz, NULL };
  if (!p_retro_load_game(&gi)) { free(rbuf); C[i].load_failed = 1; _exit(3); }
  free(rbuf);

  /* Keep the save memory pointer from load time (RetroArch autosave) and seed a .srm tag. */
  uint8_t *cached = (uint8_t *)p_retro_get_memory_data(RETRO_MEMORY_SAVE_RAM);
  if (cached && p_retro_get_memory_size(RETRO_MEMORY_SAVE_RAM) >= 16) {
    cached[8] = 0x5a;
    cached[9] = (uint8_t)(0xa0 + i);
    C[i].has_sram = 1;
  }
  C[i].loaded = 1;

  int phone_test_applied = 0;
  uint32_t prev_lframe = UINT32_MAX;
  while (!C[i].quit) {
    if (C[i].hold) { msleep(2); continue; }
    /* Stop driving the core at the target snapshot frame until parent finishes checking and releases/quits. */
    if (__atomic_load_n(&C[i].snap_done, __ATOMIC_ACQUIRE) &&
        !__atomic_load_n(&C[i].snap_release, __ATOMIC_ACQUIRE)) {
      msleep(2);
      continue;
    }
    if (!use_status_files && !phone_test_applied &&
        __atomic_load_n(&C[i].phone_test_ready, __ATOMIC_ACQUIRE)) {
      setenv("PT_PHONE_TEST", C[i].phone_test, 1);
      phone_test_applied = 1;
    }
    seed = seed * 1103515245u + 12345u;
    cur_pad = (uint16_t)((seed >> 16) & 0x01F3u);   /* B, Y, d-pad, A (no START/SELECT/L2/R2) */
    if ((seed >> 8) & 1) cur_pad = 0;
    if (C[i].r2) cur_pad = (uint16_t)(1u << RETRO_DEVICE_ID_JOYPAD_R2);

    p_retro_run();
    C[i].frames++;

    char s[160] = "", md[16] = "";
    int stt = 0, hst = 0;
    unsigned fr = 0, hs = 0, sl = 0, pl = 0, stls = 0, rsy = 0;
    p_ptl_status(s, sizeof(s));
    sscanf(s, "state=%d frame=%u hashes=%u host=%d mode=%15s slot=%u players=%u stalls=%u resyncs=%u",
           &stt, &fr, &hs, &hst, md, &sl, &pl, &stls, &rsy);
    C[i].state = stt;
    C[i].lframe = fr;
    C[i].hashes = hs;
    C[i].host = hst;
    C[i].is_room = !strcmp(md, "room");
    C[i].slot = (int)sl;
    C[i].players = (int)pl;
    C[i].stalls = stls;
    C[i].resyncs = rsy;

    uint8_t *ram = (uint8_t *)p_retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM);
    size_t rmem_sz = p_retro_get_memory_size(RETRO_MEMORY_SYSTEM_RAM);
    uint8_t *sr = (uint8_t *)p_retro_get_memory_data(RETRO_MEMORY_SAVE_RAM);
    size_t sram_sz = p_retro_get_memory_size(RETRO_MEMORY_SAVE_RAM);
    if (ram && rmem_sz >= 0x20) memcpy(C[i].ram, ram + 0x10, 16);
    if (sr && sram_sz >= 2) memcpy(C[i].sram, sr, 2);
    if (cached) { memcpy(C[i].csram, cached, 2); memcpy(C[i].cmagic, cached + 8, 2); }

    if (stt == 3 && C[i].corrupt_at > 0 && !C[i].corrupted && (int)fr == C[i].corrupt_at &&
        ram && rmem_sz > 0x200) {
      ram[0x12] ^= 0x5A;
      ram[0x200] ^= 0xA5;
      C[i].corrupted = 1;
      fprintf(stderr, "[con %d] corrupted NES RAM at frame %u\n", i, fr);
    }
    if (stt == 3 && C[i].snap_at > 0 && !C[i].snap_done && (int)fr >= C[i].snap_at && ram && rmem_sz >= 0x20) {
      memcpy(C[i].snap, ram + 0x10, 16);
      if (sr && sram_sz >= 2) memcpy(C[i].snap_sram, sr, 2);
      if (cached) { memcpy(C[i].snap_csram, cached, 2); memcpy(C[i].snap_cmagic, cached + 8, 2); }
      C[i].snap_frame = fr;
      C[i].snap_hashes = hs;
      C[i].snap_hash = fnv1a_state(p_retro_serialize_size, p_retro_serialize);
      __atomic_store_n(&C[i].snap_done, 1, __ATOMIC_RELEASE);
      continue;
    }

    if (stt == 3) {
      /* Short sleep during linked play keeps both processes closely paced (under the server's 2 ms stall bar). */
      struct timespec ts = { 0, fr == prev_lframe ? 200000L : 500000L };
      nanosleep(&ts, NULL);
    } else {
      msleep(2);
    }
    prev_lframe = fr;
  }
  p_retro_unload_game();
  p_retro_deinit();
  _exit(0);
}

/* ---------------------------------------------------------------- in-process pt_host server helpers */
struct evrec { int ev, slot, v; char text[200]; };
struct evlog {
  pthread_mutex_t mu;
  struct evrec r[2048];
  int n;
};

static void evlog_init(struct evlog *el)
{
  memset(el, 0, sizeof(*el));
  pthread_mutex_init(&el->mu, NULL);
}

static void on_host_ev(void *ctx, int e, int slot, int v, const char *text)
{
  struct evlog *el = (struct evlog *)ctx;
  if (el) {
    pthread_mutex_lock(&el->mu);
    if (el->n < 2048) {
      el->r[el->n].ev = e;
      el->r[el->n].slot = slot;
      el->r[el->n].v = v;
      snprintf(el->r[el->n].text, sizeof(el->r[el->n].text), "%s", text ? text : "");
      el->n++;
    }
    pthread_mutex_unlock(&el->mu);
  }
  if (e == PTH_EV_LOG || e == PTH_EV_REFUSED || e == PTH_EV_ERROR || e == PTH_EV_RESYNC ||
      e == PTH_EV_STARTED || e == PTH_EV_ENDED)
    fprintf(stderr, "[server] ev=%d slot=%d v=%d %s\n", e, slot, v, text ? text : "");
}

static int ev_mark(struct evlog *el)
{
  pthread_mutex_lock(&el->mu);
  int n = el->n;
  pthread_mutex_unlock(&el->mu);
  return n;
}

static int ev_count(struct evlog *el, int from, int e, int code, const char *sub)
{
  int cnt = 0;
  pthread_mutex_lock(&el->mu);
  for (int i = from; i < el->n; i++) {
    if (el->r[i].ev == e && (code < 0 || el->r[i].v == code) && (!sub || strstr(el->r[i].text, sub)))
      cnt++;
  }
  pthread_mutex_unlock(&el->mu);
  return cnt;
}

static int ev_wait(struct evlog *el, int from, int e, int code, const char *sub, double secs)
{
  const double end = now_s() + secs;
  int n;
  while ((n = ev_count(el, from, e, code, sub)) == 0 && now_s() < end) msleep(10);
  return n;
}

static void *server_main(void *arg) { pth_host_run((struct pth_host *)arg); return NULL; }

struct srv {
  struct pth_host *h;
  pthread_t th;
  struct evlog el;
  int pair_port, tcp_port;
};

static int srv_start(struct srv *s, const char *sys_id, int max_players, double fps,
                     int pair_port, int tcp_port, const char *cache_dir)
{
  memset(s, 0, sizeof(*s));
  evlog_init(&s->el);
  s->pair_port = pair_port;
  s->tcp_port = tcp_port;
  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.name = "RoomHost";
  hc.cache_dir = cache_dir;
  hc.abi = "x86_64";
  hc.bind_ip = "127.0.0.1";
  hc.pair_port = pair_port;
  hc.pth_port = tcp_port;
  hc.auto_accept = 1;
  hc.max_players = max_players;
  hc.hash_every = 60;
  hc.event = on_host_ev;
  hc.ctx = &s->el;
  hc.kind = PTH_KIND_LOCKSTEP;
  hc.sys_id = sys_id;
  hc.fps = fps;
  s->h = pth_host_new(&hc);
  if (!s->h) return -1;
  pth_host_set_delay(s->h, 2);
  int mk = ev_mark(&s->el);
  if (pthread_create(&s->th, NULL, server_main, s->h)) return -1;
  return ev_wait(&s->el, mk, PTH_EV_LOG, -1, "room open:", 5.0) >= 1 ? 0 : -1;
}

static void srv_stop(struct srv *s)
{
  if (!s->h) return;
  pth_host_stop(s->h);
  pthread_join(s->th, NULL);
  pth_host_free(s->h);
  s->h = NULL;
  pthread_mutex_destroy(&s->el.mu);
}

static int pair_wait(struct srv *s, const char *name, uint8_t sid[8], uint8_t key[32])
{
  int mk = ev_mark(&s->el);
  if (pth_client_pair("127.0.0.1", s->pair_port, name, 5000, sid, key)) return -1;
  char want[64];
  snprintf(want, sizeof(want), "paired with %s", name);
  return ev_wait(&s->el, mk, PTH_EV_LOG, -1, want, 5.0) >= 1 ? 0 : -1;
}

static int wait_players(struct pth_host *h, int want, int ready_only, double secs)
{
  const double end = now_s() + secs;
  struct pth_player_stats ps[4];
  for (;;) {
    int n = pth_host_stats(h, ps, 4);
    int ok = (n == want);
    if (ok && ready_only) {
      for (int i = 0; i < n; i++) if (ps[i].state != 3) ok = 0;
    }
    if (ok) return 1;
    if (now_s() >= end) return 0;
    msleep(10);
  }
}

/* Write status.json + session.json (mode 0600) with peer_kind=="android_host" and server_port. */
static int write_phone_link_files(const char *dir, int tcp_port, const char *name,
                                  const uint8_t sid[8], const uint8_t key[32])
{
  char p[600], sid_hex[17], key_hex[65];
  pth_hex_encode(sid, 8, sid_hex);
  pth_hex_encode(key, 32, key_hex);
  mkdir(dir, 0700);
  chmod(dir, 0700);
  snprintf(p, sizeof(p), "%s/session.json", dir);
  unlink(p);
  FILE *f = fopen(p, "w");
  if (!f) return -1;
  fprintf(f, "{ \"session_id\": \"%s\", \"session_key\": \"%s\" }\n", sid_hex, key_hex);
  fclose(f);
  chmod(p, 0600);
  snprintf(p, sizeof(p), "%s/status.json", dir);
  f = fopen(p, "w");
  if (!f) return -1;
  fprintf(f, "{ \"version\": 2, \"state\": \"connected\", \"transport\": \"wfd\", \"role\": \"guest\", "
             "\"local_ip\": \"127.0.0.1\", \"peer_ip\": \"127.0.0.1\", \"peer_kind\": \"android_host\", "
             "\"server_port\": %d, \"local_name\": \"%s\" }\n", tcp_port, name);
  fclose(f);
  return 0;
}

static void set_phone_test_hook(int i, int tcp_port, const uint8_t sid[8], const uint8_t key[32])
{
  char sid_hex[17], key_hex[65];
  pth_hex_encode(sid, 8, sid_hex);
  pth_hex_encode(key, 32, key_hex);
  snprintf(C[i].phone_test, sizeof(C[i].phone_test), "127.0.0.1:%d:%s:%s:android_host", tcp_port, sid_hex, key_hex);
  __atomic_store_n(&C[i].phone_test_ready, 1, __ATOMIC_RELEASE);
}

/* ---------------------------------------------------------------- process / condition helpers */
static void press_r2(int i)
{
  uint32_t f0 = C[i].frames;
  C[i].r2 = 1;
  const double end1 = now_s() + 5.0;
  while (C[i].frames < f0 + 3 && now_s() < end1) msleep(5);
  C[i].r2 = 0;
  f0 = C[i].frames;
  const double end2 = now_s() + 5.0;
  while (C[i].frames < f0 + 3 && now_s() < end2) msleep(5);
}

static int wait_loaded(int n, double secs)
{
  const double end = now_s() + secs;
  while (now_s() < end) {
    int ok = 1;
    for (int i = 0; i < n; i++) {
      if (C[i].load_failed) return 0;
      if (!C[i].loaded) ok = 0;
    }
    if (ok) return 1;
    msleep(10);
  }
  return 0;
}

static void stop_children(pid_t *pids, int n)
{
  for (int i = 0; i < n; i++) { C[i].quit = 1; C[i].hold = 0; }
  msleep(200);
  for (int i = 0; i < n; i++) {
    if (pids[i] > 0) {
      int w = 0;
      if (waitpid(pids[i], &w, WNOHANG) == 0) {
        kill(pids[i], SIGTERM);
        waitpid(pids[i], &w, 0);
      }
      pids[i] = 0;
    }
  }
}

#define CHECK(failvar, cond, ...) do { \
  int _c = (cond); \
  if (!_c) (failvar) = 1; \
  printf(_c ? "ok:   " : "FAIL: "); \
  printf(__VA_ARGS__); \
  putchar('\n'); \
  fflush(stdout); \
} while (0)

/* ---------------------------------------------------------------- scenario 1 & 2: 2P 600f + guest restore */
static int run_2p_and_restore(const char *core, const char *rom, const char *work_dir, int frames,
                              int *out_fail_2p, int *out_fail_restore)
{
  int fail_2p = 0, fail_rest = 0;
  char base[512], dirs[2][560];
  snprintf(base, sizeof(base), "%s/s_2p", work_dir);
  mkdir(base, 0700);
  chmod(base, 0700);
  memset(C, 0, MAX_CON * sizeof(*C));
  /* Child 0 has an explicit option; Child 1 has none -> verifies options-before-state transfer. */
  snprintf(C[0].opt_key, sizeof(C[0].opt_key), "fceumm_region");
  snprintf(C[0].opt_val, sizeof(C[0].opt_val), "NTSC");
  C[1].hold = 1;

  pid_t pids[2] = { 0, 0 };
  for (int i = 0; i < 2; i++) {
    snprintf(dirs[i], sizeof(dirs[i]), "%s/c%d", base, i);
    mkdir(dirs[i], 0700);
    chmod(dirs[i], 0700);
    pids[i] = fork();
    if (pids[i] == 0) child_main(i, core, rom, dirs[i], 1);
  }

  CHECK(fail_2p, wait_loaded(2, 15.0), "2p: both consoles loaded nes_pixeltether_libretro.so");
  if (fail_2p) { stop_children(pids, 2); *out_fail_2p = 1; *out_fail_restore = 1; return 1; }

  /* Start the server (max_players=0 enforces the NES cap=2 without auto-starting before
   * pth_host_start_game) and pair both consoles while console 1 is held, then let console 0
   * stay well ahead of console 1 so their pre-room game states clearly differ. */
  struct srv s;
  if (srv_start(&s, "nes", 0, 60.0988, 48111, 48115, base)) {
    fprintf(stderr, "2p: server failed to open\n");
    stop_children(pids, 2);
    *out_fail_2p = 1; *out_fail_restore = 1;
    return 1;
  }

  uint8_t sid[2][8], key[2][32];
  for (int i = 0; i < 2; i++) {
    char nm[16];
    snprintf(nm, sizeof(nm), "Nes%d", i + 1);
    if (pair_wait(&s, nm, sid[i], key[i]) ||
        write_phone_link_files(dirs[i], s.tcp_port, nm, sid[i], key[i])) {
      fail_2p = 1;
    }
  }

  {
    const double end = now_s() + 15.0;
    while (C[0].frames < 200 && now_s() < end) msleep(10);
  }
  C[1].hold = 0;
  {
    const double end = now_s() + 10.0;
    while (C[1].frames < 20 && now_s() < end) msleep(10);
  }
  unsigned a_cnt_pre = (unsigned)C[0].ram[4] | ((unsigned)C[0].ram[5] << 8);
  unsigned b_cnt_pre = (unsigned)C[1].ram[4] | ((unsigned)C[1].ram[5] << 8);
  printf("before: room P1 counter %u, P2 counter %u\n", a_cnt_pre, b_cnt_pre);
  fflush(stdout);

  /* Press R2 on console 0 first (slot 0), then console 1 (slot 1); arm snapshot before starting. */
  uint8_t a_sr1[2] = { 0, 0 }, b_sr1[2] = { 0, 0 };
  int mk_play = ev_mark(&s.el);
  if (!fail_2p) {
    press_r2(0);
    CHECK(fail_2p, wait_players(s.h, 1, 1, 10.0), "2p: console 0 auto-detected android_host and joined as ready");
    press_r2(1);
    CHECK(fail_2p, wait_players(s.h, 2, 1, 10.0), "2p: console 1 auto-detected android_host and joined as ready");
    /* Both consoles are paused in ST_WAIT here: snapshot their pre-game SRAM cleanly. */
    memcpy(a_sr1, C[0].sram, 2);
    memcpy(b_sr1, C[1].sram, 2);
    C[0].snap_at = C[1].snap_at = frames;
    mk_play = ev_mark(&s.el);
    pth_host_start_game(s.h);
  }

  /* Wait for both consoles to reach target frame and pause cleanly at that snapshot. */
  if (!fail_2p) {
    const double end = now_s() + 60.0;
    while (!(__atomic_load_n(&C[0].snap_done, __ATOMIC_ACQUIRE) &&
             __atomic_load_n(&C[1].snap_done, __ATOMIC_ACQUIRE)) && now_s() < end)
      msleep(5);
    msleep(100); /* let server process frame-(frames-1) PTH_HASH while the game is still live */
  }

  struct pth_player_stats ps[4];
  int nps = pth_host_stats(s.h, ps, 4);
  unsigned srv_resyncs = 0;
  for (int i = 0; i < nps; i++) srv_resyncs += ps[i].resyncs;
  int ev_resyncs = ev_count(&s.el, mk_play, PTH_EV_RESYNC, -1, NULL);

  CHECK(fail_2p, C[0].state == 3 && C[1].state == 3 && C[0].is_room && C[1].is_room,
        "2p: both consoles running in room mode (A: '%s' | B: '%s')", C[0].last, C[1].last);
  CHECK(fail_2p, C[0].m_p1 >= 1 && C[1].m_p2 >= 1 && C[0].slot == 0 && C[1].slot == 1,
        "2p: slot 0 is Player 1, slot 1 is Player 2");
  CHECK(fail_2p, C[0].snap_done && C[1].snap_done &&
        C[0].snap_frame == (uint32_t)frames && C[1].snap_frame == (uint32_t)frames,
        "2p: both reached and paused at linked frame %d (A=%u B=%u)", frames, C[0].snap_frame, C[1].snap_frame);
  CHECK(fail_2p, C[0].snap_hash != 0 && C[0].snap_hash == C[1].snap_hash,
        "2p: identical state hashes at frame %d (%016llx vs %016llx)", frames,
        (unsigned long long)C[0].snap_hash, (unsigned long long)C[1].snap_hash);
  CHECK(fail_2p, !memcmp(C[0].snap, C[1].snap, 16),
        "2p: identical NES RAM at frame %d (counter %u)", frames,
        (unsigned)C[0].snap[4] | ((unsigned)C[0].snap[5] << 8));
  CHECK(fail_2p, C[0].snap[6] != 0 && C[0].snap[7] != 0,
        "2p: both players' pads reached the NES game (p1=%02x p2=%02x)", C[0].snap[6], C[0].snap[7]);
  CHECK(fail_2p, C[0].snap_hashes >= (unsigned)(frames / 60) && C[1].snap_hashes >= (unsigned)(frames / 60) &&
        srv_resyncs == 0 && ev_resyncs == 0,
        "2p: periodic hashes matched on server (A=%u B=%u resyncs=%u/%d)",
        C[0].snap_hashes, C[1].snap_hashes, srv_resyncs, ev_resyncs);
  CHECK(fail_2p, !memcmp(C[1].snap_sram, b_sr1, 2) && memcmp(C[0].snap_sram, a_sr1, 2),
        "2p: guest SRAM frozen during room session (B %02x%02x, A %02x%02x -> %02x%02x)",
        C[1].snap_sram[1], C[1].snap_sram[0], a_sr1[1], a_sr1[0], C[0].snap_sram[1], C[0].snap_sram[0]);
  if (C[0].has_sram && C[1].has_sram) {
    CHECK(fail_2p, !memcmp(C[1].snap_csram, b_sr1, 2) && memcmp(C[0].snap_csram, a_sr1, 2) &&
          C[0].snap_cmagic[0] == 0x5a && C[0].snap_cmagic[1] == 0xa0 &&
          C[1].snap_cmagic[0] == 0x5a && C[1].snap_cmagic[1] == 0xa1,
          "2p: kept SRAM pointer (autosave) isolated for guest (A %02x%02x B %02x%02x)",
          C[0].snap_cmagic[0], C[0].snap_cmagic[1], C[1].snap_cmagic[0], C[1].snap_cmagic[1]);
  }

  /* ---- scenario 2: release children from frame-600 pause, end with R2 on P1, verify guest restore */
  __atomic_store_n(&C[0].snap_release, 1, __ATOMIC_RELEASE);
  __atomic_store_n(&C[1].snap_release, 1, __ATOMIC_RELEASE);
  if (C[0].state == 3 && C[1].state == 3) {
    press_r2(0);
    const double end = now_s() + 10.0;
    while (!(C[0].state == 0 && C[1].state == 0) && now_s() < end) msleep(10);
  }
  CHECK(fail_rest, C[0].state == 0 && C[1].state == 0,
        "restore: R2 on P1 ended the room on both consoles (A st=%d '%s' | B st=%d '%s')",
        C[0].state, C[0].last, C[1].state, C[1].last);
  CHECK(fail_rest, C[0].m_ended_r2 >= 1 && C[1].m_room_end >= 1,
        "restore: notices shown (A ended_r2=%d, B room_end=%d)", C[0].m_ended_r2, C[1].m_room_end);
  msleep(200);
  unsigned a_cnt = (unsigned)C[0].ram[4] | ((unsigned)C[0].ram[5] << 8);
  unsigned b_cnt = (unsigned)C[1].ram[4] | ((unsigned)C[1].ram[5] << 8);
  CHECK(fail_rest, b_cnt < a_cnt && b_cnt + 120 < a_cnt,
        "restore: guest is back in its own game (B counter %u, A counter %u)", b_cnt, a_cnt);
  uint32_t a0 = C[0].frames, b0 = C[1].frames;
  msleep(250);
  CHECK(fail_rest, C[0].frames > a0 && C[1].frames > b0,
        "restore: both consoles keep running unlinked");
  if (C[1].has_sram) {
    uint8_t c1[2];
    memcpy(c1, C[1].csram, 2);
    msleep(250);
    CHECK(fail_rest, memcmp(c1, C[1].csram, 2) != 0 && !memcmp(C[1].csram, C[1].sram, 2) &&
          C[1].cmagic[0] == 0x5a && C[1].cmagic[1] == 0xa1,
          "restore: guest's kept SRAM pointer follows guest's own game again (%02x%02x -> %02x%02x)",
          c1[1], c1[0], C[1].csram[1], C[1].csram[0]);
  }

  stop_children(pids, 2);
  srv_stop(&s);
  *out_fail_2p = fail_2p;
  *out_fail_restore = fail_rest;
  return fail_2p | fail_rest;
}

/* ---------------------------------------------------------------- scenario 3: 3rd NES player refused (room full) */
static int run_room_full(const char *core, const char *rom, const char *work_dir)
{
  int fail = 0;
  char base[512], dirs[3][560];
  snprintf(base, sizeof(base), "%s/s_full", work_dir);
  mkdir(base, 0700);
  memset(C, 0, MAX_CON * sizeof(*C));

  pid_t pids[3] = { 0, 0, 0 };
  for (int i = 0; i < 3; i++) {
    snprintf(dirs[i], sizeof(dirs[i]), "%s/c%d", base, i);
    mkdir(dirs[i], 0700);
    pids[i] = fork();
    if (pids[i] == 0) child_main(i, core, rom, dirs[i], 0);
  }
  CHECK(fail, wait_loaded(3, 15.0), "full: 3 NES consoles loaded");
  if (fail) { stop_children(pids, 3); return 1; }

  /* max_players=0 uses the NES per-system cap (2) and keeps players seated in C_READY (no auto-start). */
  struct srv s;
  if (srv_start(&s, "nes", 0, 60.0988, 48121, 48125, base)) {
    stop_children(pids, 3);
    return 1;
  }

  for (int i = 0; i < 3; i++) {
    char nm[16];
    uint8_t sid[8], key[32];
    snprintf(nm, sizeof(nm), "Nes%d", i + 1);
    if (pair_wait(&s, nm, sid, key)) fail = 1;
    else set_phone_test_hook(i, s.tcp_port, sid, key);
  }

  press_r2(0);
  CHECK(fail, wait_players(s.h, 1, 1, 10.0), "full: player 1 seated");
  press_r2(1);
  CHECK(fail, wait_players(s.h, 2, 1, 10.0), "full: player 2 seated");

  int mk = ev_mark(&s.el);
  press_r2(2);
  {
    const double end = now_s() + 10.0;
    while (!(C[2].m_full >= 1 && C[2].state == 0) && now_s() < end) msleep(10);
  }
  CHECK(fail, C[2].m_full >= 1 && C[2].state == 0,
        "full: 3rd NES player refused with room-full message (st=%d '%s')", C[2].state, C[2].last);
  CHECK(fail, ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_FULL, "NES supports up to 2 players", 5.0) >= 1,
        "full: server logged PTH_EV_REFUSED (PTH_R_FULL)");
  uint32_t f0 = C[2].frames;
  msleep(150);
  CHECK(fail, C[2].frames > f0 && wait_players(s.h, 2, 1, 2.0),
        "full: refused 3rd console keeps running solo and players 1-2 stay ready");

  stop_children(pids, 3);
  srv_stop(&s);
  return fail;
}

/* ---------------------------------------------------------------- scenario 4: different ROM refused */
static int run_diffrom(const char *core, const char *rom_a, const char *rom_b, const char *work_dir)
{
  int fail = 0;
  char base[512], dirs[2][560];
  snprintf(base, sizeof(base), "%s/s_diff", work_dir);
  mkdir(base, 0700);
  memset(C, 0, MAX_CON * sizeof(*C));

  pid_t pids[2] = { 0, 0 };
  for (int i = 0; i < 2; i++) {
    snprintf(dirs[i], sizeof(dirs[i]), "%s/c%d", base, i);
    mkdir(dirs[i], 0700);
    pids[i] = fork();
    if (pids[i] == 0) child_main(i, core, i == 0 ? rom_a : rom_b, dirs[i], 0);
  }
  CHECK(fail, wait_loaded(2, 15.0), "diffrom: 2 NES consoles loaded different ROMs");
  if (fail) { stop_children(pids, 2); return 1; }

  struct srv s;
  if (srv_start(&s, "nes", 0, 60.0988, 48131, 48135, base)) {
    stop_children(pids, 2);
    return 1;
  }

  for (int i = 0; i < 2; i++) {
    char nm[16];
    uint8_t sid[8], key[32];
    snprintf(nm, sizeof(nm), "Nes%d", i + 1);
    if (pair_wait(&s, nm, sid, key)) fail = 1;
    else set_phone_test_hook(i, s.tcp_port, sid, key);
  }

  press_r2(0);
  CHECK(fail, wait_players(s.h, 1, 1, 10.0), "diffrom: player 1 seated with lock_test.nes");

  int mk = ev_mark(&s.el);
  press_r2(1);
  {
    const double end = now_s() + 10.0;
    while (!(C[1].m_diff >= 1 && C[1].state == 0) && now_s() < end) msleep(10);
  }
  CHECK(fail, C[1].m_diff >= 1 && C[1].state == 0,
        "diffrom: player 2 refused with different-games message (st=%d '%s')", C[1].state, C[1].last);
  CHECK(fail, ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_ROM_MISMATCH, NULL, 5.0) >= 1,
        "diffrom: server logged PTH_EV_REFUSED (PTH_R_ROM_MISMATCH)");
  uint32_t f0 = C[1].frames;
  msleep(150);
  CHECK(fail, C[1].frames > f0, "diffrom: refused player 2 keeps running solo");

  stop_children(pids, 2);
  srv_stop(&s);
  return fail;
}

/* ---------------------------------------------------------------- scenario 5: wrong system refused */
static int run_wrongsys(const char *core, const char *rom, const char *work_dir)
{
  int fail = 0;
  char base[512], dir0[560];
  snprintf(base, sizeof(base), "%s/s_sys", work_dir);
  mkdir(base, 0700);
  memset(C, 0, MAX_CON * sizeof(*C));

  snprintf(dir0, sizeof(dir0), "%s/c0", base);
  mkdir(dir0, 0700);
  pid_t pids[1] = { fork() };
  if (pids[0] == 0) child_main(0, core, rom, dir0, 0);

  CHECK(fail, wait_loaded(1, 15.0), "wrongsys: NES console loaded");
  if (fail) { stop_children(pids, 1); return 1; }

  /* Room is configured for SNES; NES core must be refused with PTH_R_SYSTEM. */
  struct srv s;
  if (srv_start(&s, "snes", 0, 60.0988, 48141, 48145, base)) {
    stop_children(pids, 1);
    return 1;
  }

  uint8_t sid[8], key[32];
  if (pair_wait(&s, "Nes1", sid, key)) fail = 1;
  else set_phone_test_hook(0, s.tcp_port, sid, key);

  int mk = ev_mark(&s.el);
  press_r2(0);
  {
    const double end = now_s() + 10.0;
    while (!(C[0].m_sys >= 1 && C[0].state == 0) && now_s() < end) msleep(10);
  }
  CHECK(fail, C[0].m_sys >= 1 && C[0].state == 0,
        "wrongsys: NES player in SNES room refused with wrong-system message (st=%d '%s')",
        C[0].state, C[0].last);
  CHECK(fail, ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_SYSTEM, NULL, 5.0) >= 1,
        "wrongsys: server logged PTH_EV_REFUSED (PTH_R_SYSTEM)");

  stop_children(pids, 1);
  srv_stop(&s);
  return fail;
}

/* ---------------------------------------------------------------- scenario 6: mid-game resync */
static int run_resync(const char *core, const char *rom, const char *work_dir, int frames)
{
  int fail = 0;
  const int rs_frames = frames < 360 ? 360 : frames;
  char base[512], dirs[2][560];
  snprintf(base, sizeof(base), "%s/s_rs", work_dir);
  mkdir(base, 0700);
  memset(C, 0, MAX_CON * sizeof(*C));
  C[1].corrupt_at = 200;

  pid_t pids[2] = { 0, 0 };
  for (int i = 0; i < 2; i++) {
    snprintf(dirs[i], sizeof(dirs[i]), "%s/c%d", base, i);
    mkdir(dirs[i], 0700);
    pids[i] = fork();
    if (pids[i] == 0) child_main(i, core, rom, dirs[i], 0);
  }
  CHECK(fail, wait_loaded(2, 15.0), "resync: 2 NES consoles loaded");
  if (fail) { stop_children(pids, 2); return 1; }

  struct srv s;
  if (srv_start(&s, "nes", 0, 60.0988, 48151, 48155, base)) {
    stop_children(pids, 2);
    return 1;
  }

  for (int i = 0; i < 2; i++) {
    char nm[16];
    uint8_t sid[8], key[32];
    snprintf(nm, sizeof(nm), "Nes%d", i + 1);
    if (pair_wait(&s, nm, sid, key)) fail = 1;
    else set_phone_test_hook(i, s.tcp_port, sid, key);
  }

  press_r2(0);
  CHECK(fail, wait_players(s.h, 1, 1, 10.0), "resync: player 1 seated");
  press_r2(1);
  CHECK(fail, wait_players(s.h, 2, 1, 10.0), "resync: player 2 seated");

  C[0].snap_at = C[1].snap_at = rs_frames;
  int mk_play = ev_mark(&s.el);
  pth_host_start_game(s.h);

  if (!fail) {
    const double end = now_s() + 60.0;
    while (!(__atomic_load_n(&C[0].snap_done, __ATOMIC_ACQUIRE) &&
             __atomic_load_n(&C[1].snap_done, __ATOMIC_ACQUIRE)) && now_s() < end)
      msleep(5);
    msleep(100); /* let server process frame-(rs_frames-1) PTH_HASH while the game is still live */
  }

  struct pth_player_stats ps[4];
  int nps = pth_host_stats(s.h, ps, 4);
  unsigned srv_resyncs = 0;
  for (int i = 0; i < nps; i++) srv_resyncs += ps[i].resyncs;
  int ev_resyncs = ev_count(&s.el, mk_play, PTH_EV_RESYNC, -1, NULL);

  CHECK(fail, C[0].state == 3 && C[1].state == 3, "resync: both running in room mode");
  CHECK(fail, C[1].corrupted == 1 && srv_resyncs >= 1 && ev_resyncs >= 1 && C[1].resyncs >= 1,
        "resync: slot 1 corruption triggered resync (srv=%u ev=%d client=%u)",
        srv_resyncs, ev_resyncs, C[1].resyncs);
  CHECK(fail, C[0].snap_done && C[1].snap_done &&
        C[0].snap_frame == (uint32_t)rs_frames && C[1].snap_frame == (uint32_t)rs_frames &&
        C[0].snap_hash != 0 && C[0].snap_hash == C[1].snap_hash,
        "resync: hashes converged at frame %d (%016llx vs %016llx, A=%u B=%u)", rs_frames,
        (unsigned long long)C[0].snap_hash, (unsigned long long)C[1].snap_hash,
        C[0].snap_frame, C[1].snap_frame);
  CHECK(fail, !memcmp(C[0].snap, C[1].snap, 16), "resync: NES RAM converged at frame %d", rs_frames);

  stop_children(pids, 2);
  srv_stop(&s);
  return fail;
}

int main(int argc, char **argv)
{
  if (argc < 6) {
    fprintf(stderr, "usage: lock_room <nes_pixeltether_libretro.so> <lock_test.nes> <lock_test_b.nes> <stock_dir> <work_dir> [frames]\n");
    return 2;
  }
  const char *core = argv[1], *rom_a = argv[2], *rom_b = argv[3], *stock_dir = argv[4], *work_dir = argv[5];
  const int frames = argc >= 7 ? atoi(argv[6]) : 600;
  setenv("PTL_STOCK_DIR", stock_dir, 1);
  mkdir(work_dir, 0700);
  chmod(work_dir, 0700);

  C = mmap(NULL, MAX_CON * sizeof(struct con), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  if (C == MAP_FAILED) { perror("mmap"); return 2; }

  int any_fail = 0, f2p = 0, frest = 0, f;

  run_2p_and_restore(core, rom_a, work_dir, frames, &f2p, &frest);
  printf("RESULT lock_room_2p=%s\n", f2p ? "FAIL" : "PASS");
  printf("RESULT lock_room_restore=%s\n", frest ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f2p | frest;

  f = run_room_full(core, rom_a, work_dir);
  printf("RESULT lock_room_full=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  f = run_diffrom(core, rom_a, rom_b, work_dir);
  printf("RESULT lock_room_diffrom=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  f = run_wrongsys(core, rom_a, work_dir);
  printf("RESULT lock_room_wrongsys=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  f = run_resync(core, rom_a, work_dir, frames);
  printf("RESULT lock_room_resync=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  munmap(C, MAX_CON * sizeof(struct con));
  return any_fail ? 1 : 0;
}
