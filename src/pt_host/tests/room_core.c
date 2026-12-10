/* Phone-room end-to-end core test (x86_64, one process): the link server (PTH1 v2, real UDP pairing +
 * TCP on 127.0.0.1) plus N REAL gpSP core .so instances running in phone-room mode, each driven by a
 * minimal fake libretro frontend (environment, video/audio/input callbacks, menu never open) through
 * retro_run. Link info is injected via PT_PHONE_TEST="host:port:sid_hex:key_hex:peer_kind" right before
 * each console's R2 press frame.
 *
 *   room_core <core.so> <rom.gba> <players> <frames> <cache dir> [--trust FILE] [--delay D] [--corrupt F]
 *             [--core2 FILE] [--rom2 FILE]
 * --core2 FILE: mixed room, the odd consoles (2nd, 4th) run FILE (another official build) and the server bundles
 *               both cores. With --trust, FILE's build must be listed or those consoles are REFUSED.
 *
 * --rom2 FILE: a DIFFERENT game for the odd consoles: every slot runs its own ROM, the server never refuses a
 *              console for its game (only identical sha256 are stored once).
 *
 * Prints RESULT room_core=PASS/FAIL/REFUSED. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <dirent.h>
#include "pt_host.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_libretro.h"
#include "libretro.h"

#define MAX_CON 4

typedef size_t (*fst_fn)(int *, uint64_t *);
typedef void (*ptst_fn)(char *, size_t);
typedef const char *(*bid_fn)(void);
typedef unsigned (*abi_fn)(void);
typedef void *(*md_fn)(unsigned);

static int resyncs_seen, refused_seen;
static char last_refusal[256];

static void hev(void *ctx, int e, int slot, int v, const char *text)
{
  (void)ctx;
  if (e == PTH_EV_RESYNC) resyncs_seen++;
  if (e == PTH_EV_LOG || e == PTH_EV_RESYNC || e == PTH_EV_ERROR || e == PTH_EV_STARTED || e == PTH_EV_ENDED || e == PTH_EV_REFUSED)
    fprintf(stderr, "[server] ev %d slot %d v %d %s\n", e, slot, v, text ? text : "");
}

/* bundled cores by build id (a mixed room has two: --core2) */
static struct { char build[64]; const char *path; } bundles[2];
static unsigned nbundles;

static const char *bundled_core_cb(void *ctx, const char *build_id)
{
  (void)ctx;
  for (unsigned i = 0; i < nbundles; i++)
    if (!strcmp(bundles[i].build, build_id)) return bundles[i].path;
  return NULL;
}

static void *server_main(void *h) { pth_host_run(h); return NULL; }

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static retro_time_t perf_time_usec(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (retro_time_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}
static retro_perf_tick_t perf_counter(void) { return 0; }
static uint64_t perf_features(void) { return 0; }
static void perf_noop(struct retro_perf_counter *c) { (void)c; }
static void perf_log(void) {}

static uint16_t pad(unsigned s, uint32_t f, unsigned D)
{
  if (f < D) return 0;                                /* frames before the first sent input: no buttons */
  uint32_t x = (f * 2654435761u) ^ (s * 0x9E3779B9u);
  x ^= x >> 15; x *= 0x2c1b3c6du; x ^= x >> 12;
  return (f % 7 < 3) ? (uint16_t)(x & 0x3FF) : 0;
}

static uint8_t *slurp(const char *p, size_t *n)
{
  FILE *f = fopen(p, "rb");
  if (!f) return NULL;
  fseek(f, 0, SEEK_END);
  long k = ftell(f);
  fseek(f, 0, SEEK_SET);
  if (k < 0) { fclose(f); return NULL; }
  uint8_t *b = malloc((size_t)k + 1);
  if (b && fread(b, 1, (size_t)k, f) != (size_t)k) { free(b); b = NULL; }
  fclose(f);
  *n = (size_t)k;
  return b;
}

struct core_console {
  unsigned idx;
  char name[32];
  char cache_dir[512];
  char env_val[256];
  void *h;
  void (*init)(void);
  void (*deinit)(void);
  bool (*load_game)(const struct retro_game_info *);
  void (*unload_game)(void);
  void (*run)(void);
  md_fn mem_data;
  fst_fn feed_status;
  ptst_fn pt_status;
  bid_fn build_id;
  abi_fn link_abi;
  /* fake frontend state */
  uint32_t buttons;
  int video_real;
  int ff_inhibited;
  int saw_ff_inhibit;
  int saw_progress;
  char last_msg[256];
  /* test tracking */
  uint32_t played;
  uint32_t stalls;
  unsigned hashes;
  unsigned feed_err;
  int done, bad, exited_early;
};

static struct core_console *cur_con[MAX_CON];

static void fe_log(struct core_console *c, enum retro_log_level level, const char *fmt, va_list ap)
{
  if (level < RETRO_LOG_WARN) return;
  char b[480];
  vsnprintf(b, sizeof(b), fmt, ap);
  size_t n = strlen(b);
  while (n && (b[n - 1] == '\n' || b[n - 1] == '\r')) b[--n] = 0;
  fprintf(stderr, "[console %u core] %s\n", c ? c->idx : 0, b);
}

static bool fe_env(struct core_console *c, unsigned cmd, void *data)
{
  switch (cmd & 0xFFFF) {
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
    *(const char **)data = "/tmp";
    return true;
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    *(const char **)data = c->cache_dir;
    return true;
  case RETRO_ENVIRONMENT_GET_USERNAME:
    *(const char **)data = c->name;
    return true;
  case RETRO_ENVIRONMENT_GET_LANGUAGE:
    *(unsigned *)data = RETRO_LANGUAGE_ENGLISH;
    return true;
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
    return true;
  case RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE:
    if (data) {
      const struct retro_fastforwarding_override *o = (const struct retro_fastforwarding_override *)data;
      c->ff_inhibited = o->inhibit_toggle ? 1 : 0;
      if (c->ff_inhibited) c->saw_ff_inhibit = 1;
    }
    return true;
  case RETRO_ENVIRONMENT_GET_THROTTLE_STATE: {
    struct retro_throttle_state *ts = (struct retro_throttle_state *)data;
    ts->mode = RETRO_THROTTLE_NONE;
    ts->rate = 0.0f;
    return true;
  }
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
    return true;
  case RETRO_ENVIRONMENT_GET_CAN_DUPE:
    *(bool *)data = true;
    return true;
  case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
    *(int *)data = 3;
    return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE:
    return false;
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    *(bool *)data = false;
    return true;
  case RETRO_ENVIRONMENT_GET_MESSAGE_INTERFACE_VERSION:
    *(unsigned *)data = 0;
    return true;
  case RETRO_ENVIRONMENT_SET_MESSAGE: {
    const struct retro_message *m = (const struct retro_message *)data;
    if (m && m->msg && strcmp(c->last_msg, m->msg)) {
      snprintf(c->last_msg, sizeof(c->last_msg), "%s", m->msg);
      if (strstr(c->last_msg, "sending the game")) c->saw_progress = 1;
      fprintf(stderr, "[console %u osd] %s\n", c->idx, c->last_msg);
    }
    return true;
  }
  case RETRO_ENVIRONMENT_GET_PERF_INTERFACE: {
    struct retro_perf_callback *p = (struct retro_perf_callback *)data;
    p->get_time_usec = perf_time_usec;
    p->get_cpu_features = perf_features;
    p->get_perf_counter = perf_counter;
    p->perf_register = perf_noop;
    p->perf_start = perf_noop;
    p->perf_stop = perf_noop;
    p->perf_log = perf_log;
    return true;
  }
  default:
    return false;
  }
}

static int16_t fe_input(struct core_console *c, unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  (void)idx;
  if (port != 0 || (dev & RETRO_DEVICE_MASK) != RETRO_DEVICE_JOYPAD) return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)(c->buttons & 0xFFFF);
  return id < 16 ? (int16_t)((c->buttons >> id) & 1) : 0;
}

#define T(i)                                                                                    \
  static void clog##i(enum retro_log_level l, const char *fmt, ...)                             \
  { va_list ap; va_start(ap, fmt); fe_log(cur_con[i], l, fmt, ap); va_end(ap); }                \
  static bool cenv##i(unsigned cmd, void *data) {                                               \
    if ((cmd & 0xFFFF) == RETRO_ENVIRONMENT_GET_LOG_INTERFACE) {                                \
      ((struct retro_log_callback *)data)->log = clog##i; return true;                          \
    }                                                                                           \
    return fe_env(cur_con[i], cmd, data);                                                       \
  }                                                                                             \
  static void cvideo##i(const void *d, unsigned w, unsigned h, size_t p)                        \
  { (void)w; (void)h; (void)p; cur_con[i]->video_real = (d != NULL); }                          \
  static void caudio##i(int16_t l, int16_t r) { (void)l; (void)r; }                             \
  static size_t cbatch##i(const int16_t *d, size_t f) { (void)d; return f; }                    \
  static int16_t cinput##i(unsigned port, unsigned dev, unsigned idx, unsigned id)              \
  { return fe_input(cur_con[i], port, dev, idx, id); }

T(0) T(1) T(2) T(3)
static bool (*const cenvs[MAX_CON])(unsigned, void *) = { cenv0, cenv1, cenv2, cenv3 };
static void (*const cvideos[MAX_CON])(const void *, unsigned, unsigned, size_t) = { cvideo0, cvideo1, cvideo2, cvideo3 };
static void (*const caudios[MAX_CON])(int16_t, int16_t) = { caudio0, caudio1, caudio2, caudio3 };
static size_t (*const cbatches[MAX_CON])(const int16_t *, size_t) = { cbatch0, cbatch1, cbatch2, cbatch3 };
static int16_t (*const cinputs[MAX_CON])(unsigned, unsigned, unsigned, unsigned) = { cinput0, cinput1, cinput2, cinput3 };
static void cpoll(void) {}

static void *must_sym(void *h, const char *name)
{
  void *p = dlsym(h, name);
  if (!p) { fprintf(stderr, "core lacks %s\n", name); exit(2); }
  return p;
}

static int open_console(struct core_console *c, unsigned s, const char *core, const char *rom,
                        const uint8_t *rom_b, size_t rom_n, const char *cache)
{
  memset(c, 0, sizeof(*c));
  c->idx = s;
  snprintf(c->name, sizeof(c->name), "Console%u", s + 1);
  snprintf(c->cache_dir, sizeof(c->cache_dir), "%s", cache);
  cur_con[s] = c;

  /* Per-console file copy + dlopen: each console owns its globals and shares the process environ
   * so setenv("PT_PHONE_TEST", ...) before each console's R2 press is visible to phone_room.c. */
  size_t cn = 0;
  uint8_t *cb = slurp(core, &cn);
  char ccore[600];
  snprintf(ccore, sizeof(ccore), "%s/console%u.so", cache, s);
  FILE *cf = fopen(ccore, "wb");
  if (!cb || !cf || fwrite(cb, 1, cn, cf) != cn) {
    fprintf(stderr, "copy core %s -> %s failed\n", core, ccore);
    if (cf) fclose(cf);
    free(cb);
    return -1;
  }
  fclose(cf);
  free(cb);
  chmod(ccore, 0700);

  c->h = dlopen(ccore, RTLD_NOW | RTLD_LOCAL);
  if (!c->h) { fprintf(stderr, "dlopen %s: %s\n", ccore, dlerror()); return -1; }

  void (*set_env)(retro_environment_t) = must_sym(c->h, "retro_set_environment");
  void (*set_video)(retro_video_refresh_t) = must_sym(c->h, "retro_set_video_refresh");
  void (*set_audio)(retro_audio_sample_t) = must_sym(c->h, "retro_set_audio_sample");
  void (*set_batch)(retro_audio_sample_batch_t) = must_sym(c->h, "retro_set_audio_sample_batch");
  void (*set_poll)(retro_input_poll_t) = must_sym(c->h, "retro_set_input_poll");
  void (*set_input)(retro_input_state_t) = must_sym(c->h, "retro_set_input_state");
  c->init = must_sym(c->h, "retro_init");
  c->deinit = must_sym(c->h, "retro_deinit");
  c->load_game = must_sym(c->h, "retro_load_game");
  c->unload_game = must_sym(c->h, "retro_unload_game");
  c->run = must_sym(c->h, "retro_run");
  c->mem_data = must_sym(c->h, "retro_get_memory_data");
  c->feed_status = must_sym(c->h, "retro_pt_link_feed_status");
  c->pt_status = must_sym(c->h, "retro_pixeltether_status");
  c->build_id = must_sym(c->h, "retro_pt_build_id");
  c->link_abi = must_sym(c->h, "retro_pt_link_abi");

  set_env(cenvs[s]);
  set_video(cvideos[s]);
  set_audio(caudios[s]);
  set_batch(cbatches[s]);
  set_poll(cpoll);
  set_input(cinputs[s]);
  c->init();

  struct retro_game_info gi = { rom, rom_b, rom_n, NULL };
  if (!c->load_game(&gi)) { fprintf(stderr, "console %u: retro_load_game failed\n", s); return -1; }
  return 0;
}

static unsigned parse_u(const char *s, const char *key)
{
  const char *p = strstr(s, key);
  if (!p) return 0;
  return (unsigned)strtoul(p + strlen(key), NULL, 10);
}

int main(int argc, char **argv)
{
  const char *trust_file = NULL, *core2 = NULL, *rom2 = NULL;
  int D = 2, corrupt_at = -1;
  char *pos[8];
  int np = 0;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--trust") && i + 1 < argc) trust_file = argv[++i];
    else if (!strcmp(argv[i], "--delay") && i + 1 < argc) D = atoi(argv[++i]);
    else if (!strcmp(argv[i], "--core2") && i + 1 < argc) core2 = argv[++i];
    else if (!strcmp(argv[i], "--rom2") && i + 1 < argc) rom2 = argv[++i];
    else if (!strcmp(argv[i], "--corrupt") && i + 1 < argc) corrupt_at = atoi(argv[++i]);
    else if (np < 8) pos[np++] = argv[i];
  }
  if (np < 5) { fprintf(stderr, "usage: room_core <core.so> <rom.gba> <players> <frames> <cache dir> [--delay D] [--corrupt F] [--trust FILE]\n"); return 2; }
  const char *core = pos[0], *rom = pos[1], *cache = pos[4];
  const unsigned n = (unsigned)atoi(pos[2]);
  const uint32_t frames = (uint32_t)atoi(pos[3]);
  if (n < 1 || n > MAX_CON) { fprintf(stderr, "players must be 1..4\n"); return 2; }

  size_t rom_n = 0;
  uint8_t *rom_b = slurp(rom, &rom_n);
  if (!rom_b) { fprintf(stderr, "cannot read rom %s\n", rom); return 2; }
  size_t rom2_n = 0;
  uint8_t *rom2_b = rom2 ? slurp(rom2, &rom2_n) : NULL;
  if (rom2 && !rom2_b) { fprintf(stderr, "cannot read rom %s\n", rom2); return 2; }
  mkdir(cache, 0700);

  struct core_console C[MAX_CON];
  for (unsigned s = 0; s < n; s++) {
    if (open_console(&C[s], s, (core2 && (s & 1)) ? core2 : core, (rom2 && (s & 1)) ? rom2 : rom,
                     (rom2 && (s & 1)) ? rom2_b : rom_b, (rom2 && (s & 1)) ? rom2_n : rom_n, cache)) return 2;
    /* each console runs some normal frames before pressing R2 */
    for (unsigned k = 0; k < 30 + 7 * s; k++) C[s].run();
  }
  const char *build = C[0].build_id();
  const unsigned link_abi = C[0].link_abi();

  /* trusted list */
  struct pth_trusted_core trusted[8];
  unsigned nt = 0;
  if (trust_file) {
    size_t tn = 0;
    char *txt = (char *)slurp(trust_file, &tn);
    if (txt) { txt[tn] = 0; nt = pth_trust_parse(txt, trusted, 8); free(txt); }
  } else {
    uint64_t sz = 0;
    memset(&trusted[0], 0, sizeof(trusted[0]));
    pth_file_sha256(core, trusted[0].sha256, &sz);
    trusted[0].size = (uint32_t)sz;
    trusted[0].link_abi = link_abi;
    snprintf(trusted[0].abi, sizeof(trusted[0].abi), "x86_64");
    snprintf(trusted[0].build_id, sizeof(trusted[0].build_id), "%s", build);
    nt = 1;
    if (core2) {
      memset(&trusted[1], 0, sizeof(trusted[1]));
      pth_file_sha256(core2, trusted[1].sha256, &sz);
      trusted[1].size = (uint32_t)sz;
      trusted[1].link_abi = C[1].link_abi();
      snprintf(trusted[1].abi, sizeof(trusted[1].abi), "x86_64");
      snprintf(trusted[1].build_id, sizeof(trusted[1].build_id), "%s", C[1].build_id());
      nt = 2;
    }
  }
  snprintf(bundles[0].build, sizeof(bundles[0].build), "%s", build);
  bundles[0].path = core;
  nbundles = 1;
  if (core2) {
    snprintf(bundles[1].build, sizeof(bundles[1].build), "%s", C[1].build_id());
    bundles[1].path = core2;
    nbundles = 2;
  }
  fprintf(stderr, "[test] builds: %s%s%s\n", build, core2 ? " + " : "", core2 ? C[1].build_id() : "");

  const int pair_port = 47881;
  const int pth_port = 47885;
  struct pth_lr_cfg lc = { 0, "/tmp", "gpsp", NULL, NULL, NULL };
  struct pth_lr *lr = pth_lr_new(&lc);
  const struct pth_backend *be = pth_lr_backend(lr);

  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.be = be; hc.name = "TestPhone"; hc.cache_dir = cache; hc.abi = "x86_64"; hc.bind_ip = "127.0.0.1";
  hc.pair_port = pair_port; hc.pth_port = pth_port; hc.auto_accept = 1; hc.max_players = (int)n; hc.hash_every = 60;
  hc.trusted = trusted; hc.ntrusted = nt;
  hc.bundled_core = bundled_core_cb; hc.ctx = NULL;
  hc.event = hev;
  struct pth_host *H = pth_host_new(&hc);
  pth_host_set_delay(H, D);
  pthread_t th;
  pthread_create(&th, NULL, server_main, H);
  {
    struct timespec ts = { 0, 200000000 };
    nanosleep(&ts, NULL);
  }

  /* Pair all consoles with the phone server first, then press R2 on one frame per console. */
  for (unsigned s = 0; s < n; s++) {
    uint8_t sid[8], key[32];
    char sid_hex[17], key_hex[65];
    if (pth_client_pair("127.0.0.1", pair_port, C[s].name, 5000, sid, key)) {
      printf("RESULT room_core=FAIL pairing %u\n", s);
      return 1;
    }
    pth_hex_encode(sid, 8, sid_hex);
    pth_hex_encode(key, 32, key_hex);
    snprintf(C[s].env_val, sizeof(C[s].env_val), "127.0.0.1:%d:%s:%s:android_host", pth_port, sid_hex, key_hex);
  }
  for (unsigned s = 0; s < n; s++) {
    setenv("PT_PHONE_TEST", C[s].env_val, 1);
    C[s].buttons = 1u << RETRO_DEVICE_ID_JOYPAD_R2;
    C[s].video_real = 0;
    C[s].run();
    C[s].buttons = 0;
    unsetenv("PT_PHONE_TEST");
    if (!C[s].ff_inhibited) {
      fprintf(stderr, "console %u: phone mode did not start on R2 (%s)\n", s, C[s].last_msg);
      C[s].bad = 1;
      C[s].done = 1;
    }
  }

  const double t0 = now_s();
  double tplay = 0;
  unsigned done = 0;
  for (unsigned s = 0; s < n; s++) if (C[s].done) done++;

  double t_ref = 0;
  while (done < n && now_s() - t0 < 300) {
    int progress = 0;
    /* a refused console never starts the game: the others wait for it, so end the test shortly after */
    if (refused_seen && !t_ref) t_ref = now_s();
    if (t_ref && now_s() - t_ref > 2) break;
    for (unsigned s = 0; s < n; s++) {
      struct core_console *c = &C[s];
      if (c->done) continue;
      c->buttons = pad(s, c->played + (uint32_t)D, (uint32_t)D);
      c->video_real = 0;
      c->run();
      if (!c->ff_inhibited) {
        c->exited_early = 1;
        if (strstr(c->last_msg, "refused:")) {
          snprintf(last_refusal, sizeof(last_refusal), "%s", c->last_msg);
          refused_seen++;
        } else {
          fprintf(stderr, "console %u: phone mode ended early at frame %u (%s)\n", s, c->played, c->last_msg);
          c->bad = 1;
        }
        c->done = 1;
        done++;
        continue;
      }
      if (c->video_real) {
        if (!tplay) tplay = now_s();
        if (corrupt_at >= 0 && s == 0 && c->played == (uint32_t)corrupt_at) {
          uint8_t *ram = c->mem_data(RETRO_MEMORY_SYSTEM_RAM);
          if (ram) ram[0x3F000] ^= 0x5A;
        }
        c->played++;
        progress = 1;
        if (c->played >= frames) { c->done = 1; done++; }
      } else if (tplay) {
        c->stalls++;
      }
    }
    if (!progress) {
      struct timespec ts = { 0, 1000000 };
      nanosleep(&ts, NULL);
    }
  }
  const double dt = now_s() - (tplay ? tplay : t0);
  int games_on_phone = 0;                    /* distinct games the phone holds while the room plays */
  {
    char cd[700];
    snprintf(cd, sizeof(cd), "%s/content", cache);
    DIR *d = opendir(cd);
    struct dirent *de;
    while (d && (de = readdir(d))) { size_t l = strlen(de->d_name); if (l > 4 && !strcmp(de->d_name + l - 4, ".gba")) games_on_phone++; }
    if (d) closedir(d);
  }

  /* Give the server thread a moment to verify the final hashes before teardown. */
  {
    struct timespec ts = { 0, 50000000 };
    nanosleep(&ts, NULL);
  }

  struct pth_player_stats ps[4];
  int k = pth_host_stats(H, ps, 4);
  unsigned srv_resyncs = 0;
  for (int i = 0; i < k; i++) srv_resyncs += ps[i].resyncs;

  int bad = 0;
  if (!refused_seen && (unsigned)k < n) {
    fprintf(stderr, "server reported %d players, expected %u\n", k, n);
    bad = 1;
  }
  for (int i = 0; i < k && !refused_seen && corrupt_at < 0; i++) {
    if (ps[i].frame < frames) {
      fprintf(stderr, "server slot %d ran only %u frames (expected >= %u)\n", ps[i].slot, ps[i].frame, frames);
      bad = 1;
    }
  }
  for (unsigned s = 0; s < n; s++) {
    struct core_console *c = &C[s];
    char st[256] = "";
    int ferr = 0;
    uint64_t recs = 0;
    size_t left = c->feed_status(&ferr, &recs);
    c->pt_status(st, sizeof(st));
    unsigned reported_frame = parse_u(st, "frame=");
    c->hashes = parse_u(st, "hashes=");
    c->feed_err = parse_u(st, "feed_err=");
    if (!refused_seen) {
      if (ferr || left || c->feed_err) {
        fprintf(stderr, "console %u: feed err=%d left=%zu phone_feed_err=%u\n", s, ferr, left, c->feed_err);
        c->bad = 1;
      }
      if (recs == 0 && n >= 2) {      /* one console alone: unconnected cable, nothing to replay */
        fprintf(stderr, "console %u: no link transcript records replayed\n", s);
        c->bad = 1;
      }
      if (c->hashes < reported_frame / 60 || (corrupt_at < 0 && reported_frame < frames)) {
        fprintf(stderr, "console %u: frame=%u expected >= %u hashes, got %u (%s)\n",
                s, reported_frame, reported_frame / 60, c->hashes, st);
        c->bad = 1;
      }
      if (!c->saw_ff_inhibit) {
        fprintf(stderr, "console %u: fast-forward was never inhibited\n", s);
        c->bad = 1;
      }
    }
    if (c->bad) bad = 1;
    printf("console %u: frames %u stalls %u hashes %u recs %llu%s\n",
           s, c->played, c->stalls, c->hashes, (unsigned long long)recs, c->bad ? " BAD" : "");
  }

  /* Verify clean R2 toggle exit + normal play restoration on every active console. */
  if (!refused_seen && !bad) {
    for (unsigned s = 0; s < n; s++) {
      struct core_console *c = &C[s];
      if (!c->ff_inhibited) continue;
      c->buttons = 1u << RETRO_DEVICE_ID_JOYPAD_R2;
      c->run();
      c->buttons = 0;
      if (c->ff_inhibited) {
        fprintf(stderr, "console %u: R2 did not end phone room / release fast-forward inhibit\n", s);
        bad = 1;
      }
      for (int f = 0; f < 3; f++) {
        c->video_real = 0;
        c->run();
        if (!c->video_real) {
          fprintf(stderr, "console %u: normal play did not resume after phone room\n", s);
          bad = 1;
          break;
        }
      }
    }
  }

  if (rom2 && !refused_seen && n >= 2) {
    uint8_t a[32], b[32];
    pth_sha256(rom_b, rom_n, a); pth_sha256(rom2_b, rom2_n, b);
    if (!memcmp(a, b, 32)) { fprintf(stderr, "--rom2 is the same game as the first ROM\n"); bad = 1; }
    if (games_on_phone != 2) { fprintf(stderr, "the phone holds %d games, expected 2 (one per distinct ROM)\n", games_on_phone); bad = 1; }
  } else if (!refused_seen) {
    if (games_on_phone != 1) { fprintf(stderr, "the phone holds %d games, expected 1 (identical games are stored once)\n", games_on_phone); bad = 1; }
  }
  printf("room_core: players=%u frames=%u delay=%d %.0f fps per console, server resyncs %u, refused %d%s%s\n",
         n, frames, D, dt > 0 ? frames / dt : 0.0, srv_resyncs, refused_seen,
         refused_seen ? ": " : "", last_refusal);

  pth_host_stop(H);
  pthread_join(th, NULL);
  for (unsigned s = 0; s < n; s++) {
    C[s].unload_game();
    C[s].deinit();
  }
  pth_host_free(H);
  pth_lr_free(lr);
  free(rom_b);

  if (refused_seen) {
    printf("RESULT room_core=REFUSED\n");
    return 0;
  }
  if (bad || done < n) {
    printf("RESULT room_core=FAIL\n");
    return 1;
  }
  if (corrupt_at >= 0 && !srv_resyncs) {
    printf("RESULT room_core=FAIL corruption not resynchronized\n");
    return 1;
  }
  if (corrupt_at < 0 && srv_resyncs) {
    printf("RESULT room_core=FAIL unexpected resync\n");
    return 1;
  }
  printf("RESULT room_core=PASS\n");
  return 0;
}
