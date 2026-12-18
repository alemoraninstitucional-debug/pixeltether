/* Phone-room test WITH A LOCAL PLAYER (x86_64, one process): the link server holds the phone's own player in
 * slot 0 (pth_host_add_local, explicit per-frame inputs from the same deterministic pad() as room_loop) plus
 * 1..3 REAL gpSP core .so consoles in phone-room mode (same fake libretro frontend as room_core).
 * Asserts: every console's hashes accepted (no resync), the local slot produced video (240x160 RGB565) and
 * audio, a spectator tap on a remote slot gives frames (on / off / every 2nd frame) without breaking the
 * hashes, a free core option changes while playing and a locked one is refused.
 *
 *   room_local <core.so> <rom.gba> <remote consoles 0..3> <frames> <cache dir> [--delay D]
 * With 0 consoles the phone plays alone (Start with nobody else in the room). The phone is always slot 0 (Player 1),
 * named in the roster from the moment it was added; in a game it stays cable end 0 and the consoles follow in
 * arrival order (start_game); the tests still look the local slot up with pth_host_local_slot().
 *
 * Prints RESULT room_local=PASS/FAIL. */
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
  if (e == PTH_EV_LOG || e == PTH_EV_RESYNC || e == PTH_EV_ERROR || e == PTH_EV_STARTED || e == PTH_EV_ENDED)
    fprintf(stderr, "[server] ev %d slot %d v %d %s\n", e, slot, v, text ? text : "");
}

static const char *bundled_core_cb(void *ctx, const char *build_id)
{
  (void)build_id;
  return (const char *)ctx;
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

/* field repro tooling (off unless set): PT_PAD_SCRIPT = file of "slot from to mask" lines (slot -1 = every slot)
 * replacing the random pads; PT_DUMP_DIR + PT_DUMP_EVERY = PPM frames of the local slot (L_*) and consoles (C<s>_*) */
static struct { int slot; uint32_t a, b; uint16_t m; } scr[512];
static int nscr = -1;
static const char *dump_dir;
static unsigned dump_every;
static void script_load(void)
{
  if (nscr >= 0) return;
  nscr = 0;
  const char *pth = getenv("PT_PAD_SCRIPT");
  FILE *fp = pth ? fopen(pth, "r") : NULL;
  if (fp) {
    int sl; unsigned a, b, m;
    while (nscr < 512 && fscanf(fp, "%d %u %u %x", &sl, &a, &b, &m) == 4) {
      scr[nscr].slot = sl; scr[nscr].a = a; scr[nscr].b = b; scr[nscr].m = (uint16_t)m; nscr++;
    }
    fclose(fp);
    fprintf(stderr, "pad script: %d lines\n", nscr);
  }
  dump_dir = getenv("PT_DUMP_DIR");
  dump_every = getenv("PT_DUMP_EVERY") ? (unsigned)atoi(getenv("PT_DUMP_EVERY")) : 0;
}
static void dump_ppm(const char *tag, uint32_t f, const void *px, unsigned w, unsigned h, size_t pitch)
{
  if (!dump_dir || !dump_every || f % dump_every) return;
  char path[512];
  snprintf(path, sizeof(path), "%s/%s_%06u.ppm", dump_dir, tag, f);
  FILE *fp = fopen(path, "wb");
  if (!fp) return;
  fprintf(fp, "P6\n%u %u\n255\n", w, h);
  for (unsigned y = 0; y < h; y++) {
    const uint16_t *row = (const uint16_t *)((const uint8_t *)px + y * pitch);
    for (unsigned x = 0; x < w; x++) {
      unsigned v = row[x];
      uint8_t rgb[3] = { (uint8_t)((v >> 11) << 3), (uint8_t)(((v >> 5) & 63) << 2), (uint8_t)((v & 31) << 3) };
      fwrite(rgb, 1, 3, fp);
    }
  }
  fclose(fp);
}

static const char *env_opt(void *ctx, const char *key)
{
  (void)ctx;
  char k[96];
  snprintf(k, sizeof(k), "PT_OPT_%s", key ? key : "");
  return getenv(k);
}

/* the phone's player is Player 1 (cable end 0) and the consoles follow in arrival order (server start_game) */
#define LSLOT(h) (pth_host_local_slot(h) < 0 ? 0 : pth_host_local_slot(h))
#define RSLOT(h) (LSLOT(h) == 0 ? 1 : 0)              /* the first console's slot (spectator tap tests) */

static uint16_t pad(unsigned s, uint32_t f, unsigned D)
{
  script_load();
  if (nscr > 0) {
    if (f < D) return 0;
    uint16_t m = 0;
    for (int i = 0; i < nscr; i++)
      if ((scr[i].slot < 0 || scr[i].slot == (int)s) && f >= scr[i].a && f < scr[i].b) m |= scr[i].m;
    return m;
  }
  if (f < D) return 0;                                /* frames before the first sent input: no buttons */
  uint32_t x = (f * 2654435761u) ^ (s * 0x9E3779B9u);
  x ^= x >> 15; x *= 0x2c1b3c6du; x ^= x >> 12;
  return (f % 7 < 3) ? (uint16_t)(x & 0x3FF) : 0;
}

/* ---- local player helpers */
static int lfail, paced;
#define CHECK(cond, ...) do { if (!(cond)) { fprintf(stderr, "CHECK FAILED: " __VA_ARGS__); fputc('\n', stderr); lfail = 1; } } while (0)

static unsigned long audio_total;
static unsigned audio_rate;
static uint32_t local_seq, spec_seq, spec_n, spec_off_seq, half_seq0, half_frame0;
static unsigned lw, lh, sw, sh;
static int phase, opt_done;
static unsigned nrem;                    /* remote consoles */
static uint8_t vbuf[512 * 512 * 2];
static int16_t abuf[8192 * 2];

static void drain_local(struct pth_host *H, unsigned D, uint32_t maxplayed, uint8_t *dummy)
{
  (void)dummy;
  const int64_t nf = pth_host_local_next_frame(H);
  if (nf < 0) return;
  if (paced) pth_host_local_pad(H, pad(0, maxplayed + D, D));      /* sampled and paced by the scheduler */
  else
    for (uint32_t F = (uint32_t)nf; F < maxplayed + D + 40; F++)
      if (pth_host_local_input(H, F, pad(0, F, D))) break;
  size_t k;
  while ((k = pth_host_audio_read(H, abuf, 8192)) > 0) audio_total += k;
  audio_rate = pth_host_audio_rate(H);
  struct pth_frame_info fi;
  memset(&fi, 0, sizeof(fi));
  fi.seq = local_seq;
  if (pth_host_frame(H, LSLOT(H), vbuf, sizeof(vbuf), &fi) == 1) { local_seq = fi.seq; lw = fi.w; lh = fi.h; CHECK(fi.fmt == PTH_PIX_RGB565 && fi.pitch == fi.w * 2, "local frame format");
    dump_ppm("L", fi.seq, vbuf, fi.w, fi.h, fi.pitch); }
  /* spectator tap on remote slot 1: on until 200, off 200..300, every 2nd frame from 300 */
  if (nrem && phase == 0 && maxplayed >= 2) { CHECK(pth_host_set_tap(H, RSLOT(H), PTH_TAP_ALL) == 0, "tap on"); phase = 1; }
  if (nrem && phase == 1 && maxplayed >= 200) { CHECK(pth_host_set_tap(H, RSLOT(H), PTH_TAP_OFF) == 0, "tap off");
    struct pth_frame_info lf;                          /* the newest frame grabbed before the switch */
    memset(&lf, 0, sizeof(lf)); lf.seq = spec_seq;
    if (pth_host_frame(H, RSLOT(H), vbuf, sizeof(vbuf), &lf) == 1) { spec_seq = lf.seq; spec_n++; }
    spec_off_seq = spec_seq; phase = 2; }
  if (nrem && phase == 2 && maxplayed >= 300) {
    CHECK(spec_seq == spec_off_seq, "frames kept coming after the tap was switched off (%u vs %u)", spec_seq, spec_off_seq);
    struct pth_player_stats ps[4];
    int m = pth_host_stats(H, ps, 4);
    for (int i = 0; i < m; i++) if (ps[i].slot == 1) half_frame0 = ps[i].frame;
    CHECK(pth_host_set_tap(H, RSLOT(H), PTH_TAP_HALF) == 0, "tap half");
    half_seq0 = spec_seq; phase = 3;
  }
  if (nrem && phase >= 1) {
    struct pth_frame_info sf;
    memset(&sf, 0, sizeof(sf));
    sf.seq = spec_seq;
    if (pth_host_frame(H, RSLOT(H), vbuf, sizeof(vbuf), &sf) == 1) { spec_seq = sf.seq; spec_n++; sw = sf.w; sh = sf.h; }
  }
  if (!opt_done && maxplayed >= 100) {
    struct pth_option o[128];
    const int no = pth_host_core_options(H, o, 128);
    CHECK(no > 5, "core options listed: %d", no);
    const struct pth_option *lock = NULL, *freeo = NULL, *pre = NULL;
    for (int i = 0; i < no; i++) {
      fprintf(stderr, "[option] %-26s %s cur=%s def=%s [%s]%s\n", o[i].key, o[i].desc, o[i].cur, o[i].def, o[i].values, o[i].locked ? " LOCKED" : "");
      if (!strcmp(o[i].key, "gpsp_drc") || !strcmp(o[i].key, "gpsp_serial")) lock = &o[i];
      if (!strcmp(o[i].key, "gpsp_frame_mixing")) freeo = &o[i];
      if (!strcmp(o[i].key, "gpsp_color_correction")) pre = &o[i];
    }
    CHECK(pre && !strcmp(pre->cur, "enabled"), "option set before the game was applied at open");
    CHECK(lock && lock->locked, "a link / engine option is locked");
    CHECK(freeo && !freeo->locked, "frame mixing is free");
    if (lock) {
      const char *alt = strcmp(lock->cur, "disabled") ? "disabled" : "enabled";
      int rc = pth_host_set_core_option(H, lock->key, alt);
      CHECK(rc == -2, "locked option refused while playing (rc %d)", rc);
    }
    CHECK(pth_host_set_core_option(H, "no_such_option", "x") == -1, "unknown key");
    if (freeo) {
      CHECK(pth_host_set_core_option(H, freeo->key, "bogus") == -1, "bad value");
      CHECK(pth_host_set_core_option(H, freeo->key, "enabled") == 0, "free option accepted");
      struct pth_option o2[128];
      const int n2 = pth_host_core_options(H, o2, 128);
      int ok = 0;
      for (int i = 0; i < n2; i++) if (!strcmp(o2[i].key, "gpsp_frame_mixing") && !strcmp(o2[i].cur, "enabled")) ok = 1;
      CHECK(ok, "free option reads back");
    }
    opt_done = 1;
  }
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
  uint32_t boot_frames;          /* frames with video since power-on (pad script clock) */
  uint32_t stalls;
  unsigned hashes;
  unsigned feed_err;
  int done, bad, exited_early;
  uint32_t target_frames;
  int delay_D, corrupt_at, slow_ms, jitter_ms;
  double t0, tplay;
};

static uint32_t rd32_le(const uint8_t *p, size_t off)
{
  return (uint32_t)p[off] | ((uint32_t)p[off + 1] << 8) | ((uint32_t)p[off + 2] << 16) | ((uint32_t)p[off + 3] << 24);
}

static void sleep_ms(int ms)
{
  if (ms <= 0) return;
  struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L };
  nanosleep(&ts, NULL);
}

static int vsync_mode;                            /* --vsync: consoles run like a real frontend (one retro_run per
                                                     60 Hz screen refresh; a frame without its data is a lost refresh) */
static void *console_thread_main(void *arg)
{
  struct core_console *c = (struct core_console *)arg;
  uint32_t rng = 0x12345678u ^ ((c->idx + 1) * 0x9E3779B9u);
  double next_vs = now_s();
  while (!c->done && now_s() - c->t0 < 300) {
    if (vsync_mode) {                               /* wait for the next refresh, whatever the last frame did */
      next_vs += 1.0 / 60.0;
      double w = next_vs - now_s();
      if (w > 0) { struct timespec ts = { 0, (long)(w * 1e9) }; nanosleep(&ts, NULL); } else next_vs = now_s();
      c->buttons = pad(c->idx + 1, c->played + (uint32_t)c->delay_D, (uint32_t)c->delay_D);
      c->video_real = 0;
      c->run();
      if (!c->ff_inhibited) { c->exited_early = 1; fprintf(stderr, "console %u: ended early (%s)\n", c->idx, c->last_msg); c->bad = 1; c->done = 1; break; }
      if (c->video_real) {
        if (c->tplay == 0.0) c->tplay = now_s();
        c->played++;
        if (c->played >= c->target_frames) { c->done = 1; break; }
      } else if (c->tplay != 0.0) c->stalls++;
      continue;
    }
    if (c->slow_ms > 0) {
      int extra = 0;
      if (c->jitter_ms > 0) {
        rng = rng * 1664525u + 1013904223u;
        extra = (int)((rng >> 16) % (uint32_t)(c->jitter_ms + 1));
      }
      sleep_ms(c->slow_ms + extra);
    }
    c->buttons = pad(c->idx + 1, c->played + (uint32_t)c->delay_D, (uint32_t)c->delay_D);
    c->video_real = 0;
    c->run();
    if (!c->ff_inhibited) {
      c->exited_early = 1;
      if (strstr(c->last_msg, "refused:")) {
        snprintf(last_refusal, sizeof(last_refusal), "%s", c->last_msg);
        __atomic_add_fetch(&refused_seen, 1, __ATOMIC_RELAXED);
      } else {
        fprintf(stderr, "console %u: phone mode ended early at frame %u (%s)\n", c->idx, c->played, c->last_msg);
        c->bad = 1;
      }
      c->done = 1;
      break;
    }
    if (c->video_real) {
      if (c->tplay == 0.0) c->tplay = now_s();
      if (c->corrupt_at >= 0 && c->idx == 0 && c->played == (uint32_t)c->corrupt_at) {
        uint8_t *ram = c->mem_data(RETRO_MEMORY_SYSTEM_RAM);
        if (ram) ram[0x3F000] ^= 0x5A;
      }
      c->played++;
      if (c->played >= c->target_frames) { c->done = 1; break; }
      if (c->slow_ms <= 0) sleep_ms(16);
    } else if (c->tplay != 0.0) {
      c->stalls++;
      if (c->slow_ms <= 0) sleep_ms(1);
    } else {
      sleep_ms(1);
    }
  }
  return NULL;
}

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
  case RETRO_ENVIRONMENT_GET_VARIABLE: {          /* PT_OPT_<key>=value mirrors a console's option file */
    struct retro_variable *v = data;
    char k[96];
    snprintf(k, sizeof(k), "PT_OPT_%s", v->key ? v->key : "");
    v->value = getenv(k);
    return v->value != NULL;
  }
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
  { cur_con[i]->video_real = (d != NULL); if (d) cur_con[i]->boot_frames++;                    \
    if (d) { char tg[8]; snprintf(tg, sizeof(tg), "C%d", i); dump_ppm(tg, cur_con[i]->played, d, w, h, p); } } \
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
  setenv("PIXELTETHER_R2_HOLD", "1", 0);   /* tests tap R2 to end a link (the consoles need a 1 s hold) */
  const char *trust_file = NULL;
  int D = 2, corrupt_at = -1, boot_mode = 0, slow_idx = -1, slow_ms = 0, jitter_ms = 0;
  char *pos[8];
  int np = 0;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--trust") && i + 1 < argc) trust_file = argv[++i];
    else if (!strcmp(argv[i], "--delay") && i + 1 < argc) D = atoi(argv[++i]);
    else if (!strcmp(argv[i], "--corrupt") && i + 1 < argc) corrupt_at = atoi(argv[++i]);
    else if (!strcmp(argv[i], "--paced")) paced = 1;
    else if (!strcmp(argv[i], "--vsync")) { paced = 1; vsync_mode = 1; }
    else if (!strcmp(argv[i], "--boot")) boot_mode = 1;
    else if (!strcmp(argv[i], "--slow") && i + 1 < argc) {
      const char *a = argv[++i];
      const char *col = strchr(a, ':');
      if (col) { slow_idx = atoi(a); slow_ms = atoi(col + 1); }
      else { slow_idx = 0; slow_ms = atoi(a); }
    }
    else if (!strcmp(argv[i], "--jitter") && i + 1 < argc) jitter_ms = atoi(argv[++i]);
    else if (np < 8) pos[np++] = argv[i];
  }
  if (np < 5) { fprintf(stderr, "usage: room_core <core.so> <rom.gba> <players> <frames> <cache dir> [--delay D] [--corrupt F] [--trust FILE]\n"); return 2; }
  const char *core = pos[0], *rom = pos[1], *cache = pos[4];
  const unsigned n = (unsigned)atoi(pos[2]);
  const uint32_t frames = (uint32_t)atoi(pos[3]);
  if (n > 3) { fprintf(stderr, "remote consoles must be 0..3\n"); return 2; }
  nrem = n;

  size_t rom_n = 0;
  uint8_t *rom_b = slurp(rom, &rom_n);
  if (!rom_b) { fprintf(stderr, "cannot read rom %s\n", rom); return 2; }
  mkdir(cache, 0700);

  struct core_console C[MAX_CON];
  for (unsigned s = 0; s < n; s++) {
    if (open_console(&C[s], s, core, rom, rom_b, rom_n, cache)) return 2;
    /* each console runs some normal frames before pressing R2 (unless --boot starts all from frame 0) */
    if (!boot_mode) {
      /* PT_PRE_FRAMES=N: the console plays N frames on its own before pressing R2, with the pad script lines of
       * slot 9 (boot clock), e.g. to reach a game's link screen before joining the room (field case) */
      const unsigned pre = getenv("PT_PRE_FRAMES") ? (unsigned)atoi(getenv("PT_PRE_FRAMES")) : 30 + 7 * s;
      for (unsigned k = 0; k < pre; k++) {
        if (getenv("PT_PRE_FRAMES")) C[s].buttons = pad(9, k, 0);
        C[s].run();
      }
      C[s].buttons = 0;
    }
  }
  const char *build;
  unsigned link_abi;
  if (n) { build = C[0].build_id(); link_abi = C[0].link_abi(); }
  else {                                                /* phone alone: identity of the core file itself (never run here) */
    void *h0 = dlopen(core, RTLD_NOW | RTLD_LOCAL);
    bid_fn b0 = h0 ? (bid_fn)dlsym(h0, "retro_pt_build_id") : NULL;
    abi_fn a0 = h0 ? (abi_fn)dlsym(h0, "retro_pt_link_abi") : NULL;
    if (!b0 || !a0) { fprintf(stderr, "core lacks build id / link abi\n"); return 2; }
    build = b0(); link_abi = a0();
  }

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
  }

  const int pair_port = 47881;
  const int pth_port = 47885;
  struct pth_lr_cfg lc = { 0, "/tmp", "gpsp", env_opt, NULL, NULL };
  struct pth_lr *lr = pth_lr_new(&lc);
  const struct pth_backend *be = pth_lr_backend(lr);

  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.be = be; hc.name = "TestPhone"; hc.cache_dir = cache; hc.abi = "x86_64"; hc.bind_ip = "127.0.0.1";
  hc.pair_port = pair_port; hc.pth_port = pth_port; hc.auto_accept = 1; hc.max_players = (int)n + 1; hc.hash_every = 60;
  hc.trusted = trusted; hc.ntrusted = nt;
  hc.bundled_core = bundled_core_cb; hc.ctx = (void *)core;
  hc.event = hev;
  struct pth_host *H = pth_host_new(&hc);
  pth_host_set_delay(H, D);
  {
    struct pth_local_cfg lcfg;
    memset(&lcfg, 0, sizeof(lcfg));
    lcfg.rom = rom_b; lcfg.rom_size = rom_n; lcfg.name = "ThisPhone"; lcfg.core_path = core; lcfg.explicit_input = !paced;
    const int ls = pth_host_add_local(H, &lcfg);
    if (ls != 0) { printf("RESULT room_local=FAIL add_local -> %d\n", ls); return 1; }
    {
      struct pth_option lo[128];
      const int nlo = pth_host_core_options(H, lo, 128);
      CHECK(nlo > 5, "lobby core options available before start: %d", nlo);
      int any_locked = 0;
      for (int i = 0; i < nlo; i++) if (lo[i].locked) any_locked = 1;
      CHECK(!any_locked, "lobby core options are unlocked before start");
    }
    CHECK(pth_host_set_core_option(H, "gpsp_color_correction", "enabled") == 0, "option before the game");
    {
      struct pth_option lo[128];
      const int nlo = pth_host_core_options(H, lo, 128);
      int ok = 0;
      for (int i = 0; i < nlo; i++)
        if (!strcmp(lo[i].key, "gpsp_color_correction") && !strcmp(lo[i].cur, "enabled")) ok = 1;
      CHECK(ok, "lobby option reflects pre-game change");
    }
    uint8_t sha[32];
    CHECK(pth_host_room_game(H, sha) == 0, "room game is the local one");
    /* Player 1 is the phone from the room's opening, under its own name (never "free") */
    struct pth_player_stats ps0[4];
    const int m0 = pth_host_stats(H, ps0, 4);
    CHECK(m0 == 1 && ps0[0].slot == 0 && !strcmp(ps0[0].name, "ThisPhone") && ps0[0].state == 3,
          "phone is Player 1 right after add_local (%d entries, slot %d, '%s')", m0, m0 ? ps0[0].slot : -1, m0 ? ps0[0].name : "");
    CHECK(pth_host_add_local(H, &lcfg) == -1, "a second local player is refused");
  }
  pthread_t th;
  pthread_create(&th, NULL, server_main, H);
  {
    struct timespec ts = { 0, 200000000 };
    nanosleep(&ts, NULL);
  }

  if (n == 0) {
    pth_host_start_game(H);                  /* nobody else: the phone starts its game alone */
    const double ts0 = now_s();
    int lf = 0;
    while (now_s() - ts0 < 120 && lf < (int)frames) {
      struct pth_player_stats q[4];
      const int m = pth_host_stats(H, q, 4);
      for (int i = 0; i < m; i++) if (q[i].slot == LSLOT(H)) lf = (int)q[i].frame;
      drain_local(H, (unsigned)D, (uint32_t)lf, NULL);
      struct timespec ts = { 0, 1000000 };
      nanosleep(&ts, NULL);
    }
    drain_local(H, (unsigned)D, (uint32_t)frames, NULL);
    struct pth_player_stats q[4];
    const int m = pth_host_stats(H, q, 4);
    int alone = 0, lfr = 0;
    for (int i = 0; i < m; i++) if (q[i].slot == LSLOT(H)) { lfr = (int)q[i].frame; alone = !strcmp(q[i].name, "ThisPhone"); }
    CHECK(m == 1 && alone, "phone-only game: %d players", m);
    CHECK(lfr >= (int)frames, "phone alone ran %d frames", lfr);
    CHECK(local_seq >= frames && lw == 240 && lh == 160, "local video: %u frames, %ux%u", local_seq, lw, lh);
    CHECK(audio_total > (unsigned long)frames * 400, "audio samples %lu", audio_total);
    CHECK(opt_done, "options checked");
    printf("local alone: %d frames, video %u frames %ux%u, audio %lu samples\n", lfr, local_seq, lw, lh, audio_total);
    pth_host_stop(H);
    pthread_join(th, NULL);
    pth_host_free(H);
    pth_lr_free(lr);
    free(rom_b);
    printf("RESULT room_local=%s\n", lfail ? "FAIL" : "PASS");
    return lfail;
  }

  /* Pair all consoles with the phone server first, then press R2 on one frame per console. */
  for (unsigned s = 0; s < n; s++) {
    uint8_t sid[8], key[32];
    char sid_hex[17], key_hex[65];
    if (pth_client_pair("127.0.0.1", pair_port, C[s].name, 5000, sid, key)) {
      printf("RESULT room_local=FAIL pairing %u\n", s);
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
  int64_t max_local_lag = 0;
  for (unsigned s = 0; s < n; s++) if (C[s].done) done++;

  if (slow_ms > 0 || vsync_mode) {
    pthread_t cth[MAX_CON];
    int spawned[MAX_CON] = { 0 };
    for (unsigned s = 0; s < n; s++) {
      C[s].target_frames = frames;
      C[s].delay_D = D;
      C[s].corrupt_at = corrupt_at;
      C[s].slow_ms = ((int)s == slow_idx) ? slow_ms : 0;
      C[s].jitter_ms = ((int)s == slow_idx) ? jitter_ms : 0;
      C[s].t0 = t0;
      C[s].tplay = 0.0;
      if (!C[s].done && pthread_create(&cth[s], NULL, console_thread_main, &C[s]) == 0) spawned[s] = 1;
    }
    while (now_s() - t0 < 300) {
      unsigned nd = 0;
      uint32_t mp = 0;
      for (unsigned s = 0; s < n; s++) {
        uint32_t pl = __atomic_load_n(&C[s].played, __ATOMIC_RELAXED);
        if (pl > mp) mp = pl;
        if (__atomic_load_n(&C[s].done, __ATOMIC_RELAXED)) nd++;
      }
      drain_local(H, (unsigned)D, mp, NULL);
      if (paced) {
        int64_t nf = pth_host_local_next_frame(H);
        struct pth_player_stats qs[4];
        int qm = pth_host_stats(H, qs, 4);
        for (int i = 0; i < qm; i++)
          if (qs[i].slot == LSLOT(H) && nf >= 0 && nf - (int64_t)qs[i].frame > max_local_lag)
            max_local_lag = nf - (int64_t)qs[i].frame;
      }
      if (nd >= n) break;
      sleep_ms(2);
    }
    for (unsigned s = 0; s < n; s++) {
      if (spawned[s]) pthread_join(cth[s], NULL);
      if (C[s].tplay > 0.0 && (!tplay || C[s].tplay < tplay)) tplay = C[s].tplay;
    }
    done = 0;
    for (unsigned s = 0; s < n; s++) if (C[s].done) done++;
  } else {
    while (done < n && now_s() - t0 < 300) {
      int progress = 0;
      {
        uint32_t mp = 0;
        for (unsigned s = 0; s < n; s++) if (C[s].played > mp) mp = C[s].played;
        drain_local(H, (unsigned)D, mp, NULL);
      }
      for (unsigned s = 0; s < n; s++) {
        struct core_console *c = &C[s];
        if (c->done) continue;
        c->buttons = pad(s + 1, c->played + (uint32_t)D, (uint32_t)D);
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
  }
  const double dt = now_s() - (tplay ? tplay : t0);

  /* Give the server thread a moment to verify the final hashes before teardown. */
  {
    struct timespec ts = { 0, 50000000 };
    nanosleep(&ts, NULL);
  }

  int bad = 0;
  drain_local(H, (unsigned)D, frames, NULL);
  struct pth_player_stats ps[4];
  int k = pth_host_stats(H, ps, 4);
  int local_frames = 0;
  for (int i = 0; i < k; i++) if (ps[i].slot == 1 && phase == 3) {
    const double run = (double)ps[i].frame - half_frame0, got = (double)spec_seq - half_seq0;
    fprintf(stderr, "half-rate tap: %.0f host frames, %.0f tapped\n", run, got);
    CHECK(run > 100 && got > run * 0.4 && got < run * 0.6, "every-2nd-frame tap ratio");
  }
  for (int i = 0; i < k; i++) if (ps[i].slot == LSLOT(H)) local_frames = (int)ps[i].frame;
  for (int i = 0; i < k; i++) {
    if (ps[i].slot == LSLOT(H)) CHECK(!strcmp(ps[i].name, "ThisPhone"), "the local slot is the phone, not '%s'", ps[i].name);
    else CHECK(!strncmp(ps[i].name, "Console", 7) && ps[i].slot != LSLOT(H), "consoles take the other slots: slot %d '%s'", ps[i].slot, ps[i].name);
  }
  if (paced) CHECK(dt > frames / 59.7275 * 0.9, "paced mode ran at real time (%.1f s for %u frames)", dt, frames);
  CHECK(phase == 3, "tap phases ran (%d)", phase);
  CHECK(opt_done, "options checked");
  CHECK(local_frames >= (int)frames, "local slot ran %d frames", local_frames);
  CHECK(local_seq >= frames && lw == 240 && lh == 160, "local video: %u frames, %ux%u", local_seq, lw, lh);
  CHECK(audio_rate == 32768 || audio_rate == 65536, "audio rate %u", audio_rate);
  CHECK(audio_total > (unsigned long)frames * (audio_rate / 60) * 8 / 10, "audio samples %lu", audio_total);
  CHECK(spec_n > 100 && sw == 240 && sh == 160, "spectator frames %u (%ux%u)", spec_n, sw, sh);
  printf("local: video %u frames %ux%u, audio %lu samples @%u Hz, spectator %u frames\n", local_seq, lw, lh, audio_total, audio_rate, spec_n);
  if (lfail) bad = 1;
  unsigned srv_resyncs = 0;
  for (int i = 0; i < k; i++) srv_resyncs += ps[i].resyncs;

  if (!refused_seen && (unsigned)k < n + 1) {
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
      if (recs == 0) {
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

  /* --boot: check siomulti EWRAM on all remote consoles (the phone = end 0, consoles = cable ends 1..n) */
  if (boot_mode && !refused_seen && n >= 1) {
    const unsigned total = n + 1;
    uint32_t xfers0 = 0, efr0 = 0;
    for (unsigned s = 0; s < n; s++) {
      const unsigned slot = s + 1;                   /* console s is cable end s+1; the phone is end 0 */
      const uint8_t *ram = (const uint8_t *)C[s].mem_data(RETRO_MEMORY_SYSTEM_RAM);
      if (!ram) { fprintf(stderr, "console %u: no EWRAM\n", s); bad = 1; continue; }
      const uint32_t child = rd32_le(ram, 0x00);
      const uint32_t xfers = rd32_le(ram, 0x04);
      const uint32_t errs  = rd32_le(ram, 0x08);
      const uint32_t efr   = rd32_le(ram, 0x0C);
      const uint32_t ownid = rd32_le(ram, 0x10);
      uint32_t sw[4];
      for (unsigned j = 0; j < 4; j++) sw[j] = rd32_le(ram, 0x20 + 4 * j);
      fprintf(stderr, "[siomulti] console=%u slot=%u child=%u id=%u xfers=%u errs=%u efr=%u words=%05x,%05x,%05x,%05x\n",
              s, slot, child, ownid, xfers, errs, efr, sw[0], sw[1], sw[2], sw[3]);
      if (child != (slot ? 1u : 0u)) { fprintf(stderr, "console %u: siomulti child=%u expected %u\n", s, child, slot ? 1u : 0u); bad = 1; }
      if (ownid != slot) { fprintf(stderr, "console %u: siomulti own_id=%u expected %u\n", s, ownid, slot); bad = 1; }
      if (errs != 0) { fprintf(stderr, "console %u: siomulti errors=%u (expected 0)\n", s, errs); bad = 1; }
      if (xfers < frames) { fprintf(stderr, "console %u: siomulti xfers=%u too low\n", s, xfers); bad = 1; }
      if (efr < frames - 2 || efr > frames) { fprintf(stderr, "console %u: siomulti frames=%u expected ~%u\n", s, efr, frames); bad = 1; }
      if (s == 0) { xfers0 = xfers; efr0 = efr; }
      else {
        if (xfers != xfers0) { fprintf(stderr, "console %u: xfers=%u != console0 %u\n", s, xfers, xfers0); bad = 1; }
        if (efr != efr0) { fprintf(stderr, "console %u: efr=%u != console0 %u\n", s, efr, efr0); bad = 1; }
      }
      for (unsigned j = 0; j < 4; j++) {
        if (j < total) {
          if (!(sw[j] & 0x10000u) || ((sw[j] >> 12) & 0xFu) != j) {
            fprintf(stderr, "console %u: slot %u word=%05x missing/wrong ID\n", s, j, sw[j]);
            bad = 1;
          }
        } else if (sw[j] != 0) {
          fprintf(stderr, "console %u: unconnected slot %u saw word=%05x\n", s, j, sw[j]);
          bad = 1;
        }
      }
    }
  }
  if (slow_ms >= 22 && !refused_seen && n >= 2) {
    int fast_stalled = 0;
    for (unsigned s = 0; s < n; s++)
      if ((int)s != slow_idx && C[s].stalls > 0) fast_stalled = 1;
    if (!fast_stalled) {
      fprintf(stderr, "slow test: fast console never stalled while waiting on slow console %d\n", slow_idx);
      bad = 1;
    }
  }
  if (slow_ms >= 22 && paced && !refused_seen) {
    fprintf(stderr, "paced slow test: max_local_lag=%lld (limit=%d)\n", (long long)max_local_lag, D + 2);
    if (max_local_lag > D + 2) {
      fprintf(stderr, "paced local input queue grew unbounded under slow console: %lld > %d\n", (long long)max_local_lag, D + 2);
      bad = 1;
    }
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

  /* Every console has left (R2 above): the phone's own game must go on, alone (field: the phone lost its game
   * whenever the console left the room). */
  if (!refused_seen && !bad && n == 1) {   /* one console: a run of n >= 2 does the seats check below (glibc TLS per game) */
    int lf0 = -1, lf1 = -1;
    const double tl = now_s();
    while (now_s() - tl < 20) {
      struct pth_player_stats q[4];
      const int m = pth_host_stats(H, q, 4);
      int cur = -1;
      for (int i = 0; i < m; i++) if (q[i].slot == LSLOT(H)) cur = (int)q[i].frame;
      if (lf0 < 0) lf0 = cur;
      lf1 = cur;
      if (lf0 >= 0 && cur >= lf0 + 120) break;
      drain_local(H, (unsigned)D, (uint32_t)(cur < 0 ? 0 : cur) + 4, NULL);
      struct timespec ts = { 0, 1000000 };
      nanosleep(&ts, NULL);
    }
    fprintf(stderr, "after the consoles left: phone frame %d -> %d\n", lf0, lf1);
    if (lf0 < 0 || lf1 < lf0 + 120) {
      fprintf(stderr, "the phone's game stopped when the consoles left (%d -> %d)\n", lf0, lf1);
      bad = 1;
    }
    /* alone now: the phone's solo controls (reset, save / load state, speed, pause) are allowed */
    if (!bad) {
      char sp[256];
      snprintf(sp, sizeof(sp), "/tmp/pth-solo-%d.state", (int)getpid());
      int q1 = pth_host_solo(H, PTH_SOLO_QUERY, 0);
      int sv = -1, ld = -1, rs = -1, spd = -1, bad_spd = 0, ps = -1;
      for (int tries = 0; tries < 50 && q1 != 1; tries++) {   /* set by the host thread on its next round */
        struct timespec ts = { 0, 20000000 };
        nanosleep(&ts, NULL);
        q1 = pth_host_solo(H, PTH_SOLO_QUERY, 0);
      }
      struct pth_player_stats q[4];
      int cur = 0;
      for (int i = 0, m = pth_host_stats(H, q, 4); i < m; i++) if (q[i].slot == LSLOT(H)) cur = (int)q[i].frame;
      drain_local(H, (unsigned)D, (uint32_t)cur + 4, NULL);
      sv = pth_host_solo_state(H, 1, sp);
      ld = pth_host_solo_state(H, 0, sp);
      rs = pth_host_solo(H, PTH_SOLO_RESET, 0);
      spd = pth_host_solo(H, PTH_SOLO_SPEED, 4);
      bad_spd = pth_host_solo(H, PTH_SOLO_SPEED, 9);
      pth_host_solo(H, PTH_SOLO_SPEED, 1);
      ps = pth_host_solo(H, PTH_SOLO_PAUSE, 1);
      pth_host_solo(H, PTH_SOLO_PAUSE, 0);
      struct stat stt;
      const long ssize = stat(sp, &stt) == 0 ? (long)stt.st_size : -1;
      remove(sp);
      int cur2 = cur;                                   /* the game goes on after a reset */
      const double tz = now_s();
      while (now_s() - tz < 10 && cur2 < cur + 60) {
        for (int i = 0, m = pth_host_stats(H, q, 4); i < m; i++) if (q[i].slot == LSLOT(H)) cur2 = (int)q[i].frame;
        drain_local(H, (unsigned)D, (uint32_t)cur2 + 4, NULL);
        struct timespec ts = { 0, 1000000 };
        nanosleep(&ts, NULL);
      }
      fprintf(stderr, "solo controls: query %d save %d (%ld bytes) load %d reset %d speed4 %d speed9 %d pause %d, "
              "frames %d -> %d\n", q1, sv, ssize, ld, rs, spd, bad_spd, ps, cur, cur2);
      if (q1 != 1 || sv != 0 || ssize <= 0 || ld != 0 || rs != 0 || spd != 0 || bad_spd != -1 || ps != 0 ||
          cur2 < cur + 60) {
        fprintf(stderr, "solo controls failed while the phone played alone\n");
        bad = 1;
      }
    }
  }

  /* ...and a console that left can come back while the phone plays alone: R2 again, the room saves the phone's
   * game, takes the console in and both play on (field: "game already started" kept it out for good) */
  if (!refused_seen && !bad && n == 1) {   /* one console: a run of n >= 2 does the seats check below (glibc TLS per game) */
    struct core_console *c = &C[0];
    setenv("PT_PHONE_TEST", c->env_val, 1);           /* the same session, as linkd keeps serving it */
    c->buttons = 1u << RETRO_DEVICE_ID_JOYPAD_R2;
    c->run();
    c->buttons = 0;
    unsetenv("PT_PHONE_TEST");
    unsigned real = 0;
    const double tr = now_s();
    while (now_s() - tr < 60 && real < 120) {
      struct pth_player_stats q[4];
      const int m = pth_host_stats(H, q, 4);
      int cur = 0;
      for (int i = 0; i < m; i++) if (q[i].slot == LSLOT(H)) cur = (int)q[i].frame;
      drain_local(H, (unsigned)D, (uint32_t)cur + 4, NULL);
      c->video_real = 0;
      c->run();
      if (c->ff_inhibited && c->video_real) real++;
      struct timespec ts = { 0, 1000000 };
      nanosleep(&ts, NULL);
    }
    struct pth_player_stats q[4];
    const int m = pth_host_stats(H, q, 4);
    int both = 0;
    for (int i = 0; i < m; i++) if (q[i].state == 4) both++;
    fprintf(stderr, "console 0 came back: %u frames in the room, %d players playing\n", real, both);
    const int qback = pth_host_solo(H, PTH_SOLO_QUERY, 0);
    const int rsback = pth_host_solo(H, PTH_SOLO_RESET, 0);
    if (qback != 0 || rsback != -1) {
      fprintf(stderr, "solo controls still allowed with a console in the game (query %d reset %d)\n", qback, rsback);
      bad = 1;
    }
    if (real < 120 || both < 2) {
      fprintf(stderr, "a console could not come back while the phone played alone\n");
      bad = 1;
    }
  }

  /* "Pause and wait for players" on the phone: the session pauses (the console is told the game ended), the
   * console joins again with R2, and Resume on the phone continues with both */
  if (!refused_seen && !bad && n == 1) {   /* one console: a run of n >= 2 does the seats check below (glibc TLS per game) */
    struct core_console *c = &C[0];
    pth_host_pause_for_players(H);
    double tp = now_s();
    while (now_s() - tp < 10 && c->ff_inhibited) { c->video_real = 0; c->run(); struct timespec ts = { 0, 2000000 }; nanosleep(&ts, NULL); }
    int ended = !c->ff_inhibited;
    setenv("PT_PHONE_TEST", c->env_val, 1);
    c->buttons = 1u << RETRO_DEVICE_ID_JOYPAD_R2;
    c->run();
    c->buttons = 0;
    unsetenv("PT_PHONE_TEST");
    int ready = 0;
    tp = now_s();
    while (now_s() - tp < 30 && !ready) {                    /* the console uploads; the room must NOT start alone */
      c->run();
      struct pth_player_stats q[4];
      const int m = pth_host_stats(H, q, 4);
      for (int i = 0; i < m; i++) if (q[i].slot != LSLOT(H) && q[i].state == 3) ready = 1;
      struct timespec ts = { 0, 2000000 };
      nanosleep(&ts, NULL);
    }
    pth_host_start_game(H);                                   /* Resume */
    unsigned real = 0;
    tp = now_s();
    while (now_s() - tp < 60 && real < 120) {
      struct pth_player_stats q[4];
      const int m = pth_host_stats(H, q, 4);
      int cur = 0;
      for (int i = 0; i < m; i++) if (q[i].slot == LSLOT(H)) cur = (int)q[i].frame;
      drain_local(H, (unsigned)D, (uint32_t)cur + 4, NULL);
      c->video_real = 0;
      c->run();
      if (c->ff_inhibited && c->video_real) real++;
      struct timespec ts = { 0, 1000000 };
      nanosleep(&ts, NULL);
    }
    fprintf(stderr, "phone pause: console ended %d, ready %d, after Resume %u frames together\n", ended, ready, real);
    if (!ended || !ready || real < 120) {
      fprintf(stderr, "pause and wait for players did not work\n");
      bad = 1;
    }
  }

  /* Seats are kept across a pause (field, 3 GBAs: after a pause the consoles came back in the other order, swapped
   * cable ends and every game believed it was another player). The first game seated the phone on slot 0 and
   * Console1..N on slots 1..N; the phone pauses; the consoles come back in REVERSE order; each must get its old slot back,
   * and the game continues with all of them. (One round only: on the PC every game loads N+1 cores with dlmopen
   * and glibc runs out of static TLS after a few 4-player games.) */
  if (!refused_seen && !bad && n >= 2) {
    int slot_a[8], slot_b[8], ok_seats = 1;
    for (unsigned s = 0; s < n; s++) slot_a[s] = (int)s + 1;      /* the phone is Player 1 */
    for (int round = 1; round < 2 && !bad; round++) {
      pth_host_pause_for_players(H);
      double tp = now_s();
      for (;;) {                                               /* every console sees the session end */
        int any = 0;
        for (unsigned s = 0; s < n; s++) { C[s].video_real = 0; C[s].run(); if (C[s].ff_inhibited) any = 1; }
        if (!any || now_s() - tp > 10) break;
        struct timespec ts = { 0, 2000000 };
        nanosleep(&ts, NULL);
      }
      for (unsigned k = 0; k < n; k++) {                       /* round 0 in order, round 1 reversed */
        unsigned s = round == 0 ? k : n - 1 - k;
        setenv("PT_PHONE_TEST", C[s].env_val, 1);
        C[s].buttons = 1u << RETRO_DEVICE_ID_JOYPAD_R2;
        C[s].run();
        C[s].buttons = 0;
        unsetenv("PT_PHONE_TEST");
        int ready = 0;
        tp = now_s();
        while (now_s() - tp < 30 && !ready) {                  /* ready before the next one presses R2 */
          for (unsigned t = 0; t < n; t++) C[t].run();
          struct pth_player_stats q[4];
          const int m = pth_host_stats(H, q, 4);
          for (int i = 0; i < m; i++) if (!strcmp(q[i].name, C[s].name) && q[i].state == 3) ready = 1;
          struct timespec ts = { 0, 2000000 };
          nanosleep(&ts, NULL);
        }
        if (!ready) { fprintf(stderr, "seats: %s not ready (round %d)\n", C[s].name, round); bad = 1; }
      }
      struct pth_player_stats q[4];
      const int m = pth_host_stats(H, q, 4);
      for (unsigned s = 0; s < n; s++) {
        int sl = -1;
        for (int i = 0; i < m; i++) if (!strcmp(q[i].name, C[s].name)) sl = q[i].slot;
        slot_b[s] = sl;
      }
      pth_host_start_game(H);                                  /* Resume */
      unsigned real = 0, rs[8] = { 0 };
      tp = now_s();
      while (now_s() - tp < 60 && real < 60) {
        struct pth_player_stats qq[4];
        const int mm = pth_host_stats(H, qq, 4);
        int cur = 0;
        for (int i = 0; i < mm; i++) if (qq[i].slot == LSLOT(H)) cur = (int)qq[i].frame;
        drain_local(H, (unsigned)D, (uint32_t)cur + 4, NULL);
        real = 1000000;
        for (unsigned s = 0; s < n; s++) {
          C[s].video_real = 0; C[s].run();
          if (C[s].ff_inhibited && C[s].video_real) rs[s]++;
          if (rs[s] < real) real = rs[s];                      /* the console that played the least */
        }
        struct timespec ts = { 0, 1000000 };
        nanosleep(&ts, NULL);
      }
      if (real < 60) {
        fprintf(stderr, "seats: round %d played %u frames together (", round, real);
        for (unsigned s = 0; s < n; s++) fprintf(stderr, "%s%s %u ff=%d", s ? ", " : "", C[s].name, rs[s], C[s].ff_inhibited);
        struct pth_player_stats qq[4];
        const int mm = pth_host_stats(H, qq, 4);
        for (int i = 0; i < mm; i++) fprintf(stderr, "; slot %d %s st %d frame %u", qq[i].slot, qq[i].name, qq[i].state, qq[i].frame);
        fprintf(stderr, ")\n");
        bad = 1;
      }
    }
    for (unsigned s = 0; s < n && !bad; s++) {
      fprintf(stderr, "seats: %s slot %d before the pause, %d after coming back in reverse order\n",
              C[s].name, slot_a[s], slot_b[s]);
      if (slot_a[s] != slot_b[s] || slot_a[s] < 0) ok_seats = 0;
    }
    if (!ok_seats) { fprintf(stderr, "seats were not kept across a pause\n"); bad = 1; }
  }

  printf("room_local: players=%u frames=%u delay=%d %.0f fps per console, server resyncs %u, refused %d%s%s\n",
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
    printf("RESULT room_local=REFUSED\n");
    return 0;
  }
  if (bad || done < n) {
    printf("RESULT room_local=FAIL\n");
    return 1;
  }
  if (corrupt_at >= 0 && !srv_resyncs) {
    printf("RESULT room_local=FAIL corruption not resynchronized\n");
    return 1;
  }
  if (corrupt_at < 0 && srv_resyncs) {
    printf("RESULT room_local=FAIL unexpected resync\n");
    return 1;
  }
  printf("RESULT room_local=PASS\n");
  return 0;
}
