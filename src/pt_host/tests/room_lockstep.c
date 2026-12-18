/* Headless x86_64 test for pt_host lockstep rooms (PTH_KIND_LOCKSTEP).
 * Starts a relay-only pt_host server on 127.0.0.1 plus N client threads, each loading its own isolated
 * copy of the stock NES core (fceumm_libretro.so) and the generated lock_test.nes ROM.
 *
 * Usage: room_lockstep <fceumm_libretro.so> <lock_test.nes> <work_dir>
 *
 * Scenarios (each prints RESULT lockstep_<name>=PASS|FAIL):
 *   a) lockstep_2p           : 2 players, 600 frames, hashes equal at every hash point and at end
 *   b) lockstep_nes_full     : 3rd NES joiner refused with PTH_R_FULL ("room full: NES supports up to 2 players")
 *   c) lockstep_rom_mismatch : different ROM sha (plus core/bios/system/add_local policy checks) refused
 *   d) lockstep_udp_loss     : PTH_TEST_UDP_LOSS=20 (UDP-only inputs & broadcasts), 2 players 600 frames equal
 *   e) lockstep_resync       : deliberate RAM corruption in slot 1 at frame 200 -> detected, resynced, equal at end
 *   f) lockstep_n64_cap      : 4-player cap with sys_id "n64" (no core): seat 4, refuse 5th with PTH_R_FULL
 *   g) lockstep_leave        : non-slot-0 leave -> neutral pads & continue; slot-0 leave -> session ends; GBA cross-refusal
 *   h) lockstep_localkey     : pth_host_local_key (127.0.0.1 ok + 300 frames with paired peer; non-127.0.0.1 / zero key / closed room refused; static link-info)
 *   i) lockstep_generic      : generic room (sys_id NULL/"any", no_resync, cap 4, pad_bytes 8 & 16, pre-START opts blob, 300 frames, 5th refused, wrong sys refused, hash mismatch reports without resync) */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "libretro.h"
#include "pt_host.h"
#include "pt_netlink.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_proto.h"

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

static uint8_t *slurp(const char *path, size_t *out_n)
{
  FILE *f = fopen(path, "rb");
  if (!f) return NULL;
  if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return NULL; }
  long k = ftell(f);
  if (k < 0) { fclose(f); return NULL; }
  fseek(f, 0, SEEK_SET);
  uint8_t *b = malloc((size_t)k + 1);
  if (!b) { fclose(f); return NULL; }
  if (k > 0 && fread(b, 1, (size_t)k, f) != (size_t)k) { free(b); fclose(f); return NULL; }
  b[k] = 0;
  fclose(f);
  *out_n = (size_t)k;
  return b;
}

static int copy_file(const char *src, const char *dst)
{
  FILE *a = fopen(src, "rb");
  if (!a) return -1;
  FILE *b = fopen(dst, "wb");
  if (!b) { fclose(a); return -1; }
  uint8_t buf[65536];
  size_t k;
  int bad = 0;
  while ((k = fread(buf, 1, sizeof(buf), a)) > 0)
    if (fwrite(buf, 1, k, b) != k) bad = 1;
  fclose(a);
  if (fclose(b) || bad) { unlink(dst); return -1; }
  chmod(dst, 0700);
  return 0;
}

/* ---------------------------------------------------------------- isolated libretro NES core loader */
#define MAX_SLOTS 4
#define MAX_OPTS  160

struct opt_kv { char k[64]; char v[128]; };

struct nes_core {
  unsigned idx;
  void *dl;
  void (*set_env)(retro_environment_t);
  void (*set_video)(retro_video_refresh_t);
  void (*set_sample)(retro_audio_sample_t);
  void (*set_batch)(retro_audio_sample_batch_t);
  void (*set_poll)(retro_input_poll_t);
  void (*set_input)(retro_input_state_t);
  void (*init)(void);
  void (*deinit)(void);
  void (*get_system_info)(struct retro_system_info *);
  void (*set_controller_port_device)(unsigned, unsigned);
  void (*run)(void);
  size_t (*serialize_size)(void);
  bool (*serialize)(void *, size_t);
  bool (*unserialize)(const void *, size_t);
  bool (*load_game)(const struct retro_game_info *);
  void (*unload_game)(void);
  void *(*get_memory_data)(unsigned);
  size_t (*get_memory_size)(unsigned);
  char sysdir[512];
  char ident[160];
  uint16_t pad[4];
  struct opt_kv over[MAX_OPTS];
  unsigned n_over;
  int opts_dirty;
  uint8_t *ser_buf;
  size_t ser_cap;
  int loaded;
};

static struct nes_core *g_nc[MAX_SLOTS];
static pthread_mutex_t g_dl_mu = PTHREAD_MUTEX_INITIALIZER;
static void *g_seen_run[32];
static unsigned g_n_seen_run;
static unsigned g_copy_seq;

static void video_noop(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void sample_noop(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t batch_noop(const int16_t *d, size_t f) { (void)d; return f; }
static void poll_noop(void) {}

static bool nes_env_common(struct nes_core *nc, unsigned cmd, void *data)
{
  if (!nc) return false;
  switch (cmd & 0xFFFFu) {
  case RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
    if (data) *(unsigned *)data = 2;
    return true;
  case RETRO_ENVIRONMENT_SET_VARIABLES:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK:
    return true;
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    *(const char **)data = nc->sysdir;
    return true;
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
    return true;
  case RETRO_ENVIRONMENT_GET_CAN_DUPE:
    *(bool *)data = true;
    return true;
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
    return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = (struct retro_variable *)data;
    if (!v || !v->key) return false;
    for (unsigned i = 0; i < nc->n_over; i++) {
      if (!strcmp(nc->over[i].k, v->key)) {
        v->value = nc->over[i].v;
        return true;
      }
    }
    return false;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    *(bool *)data = nc->opts_dirty != 0;
    nc->opts_dirty = 0;
    return true;
  default:
    return false;
  }
}

static int16_t nes_input_common(struct nes_core *nc, unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  (void)idx;
  if (!nc || port >= 4 || (dev & RETRO_DEVICE_MASK) != RETRO_DEVICE_JOYPAD) return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)nc->pad[port];
  return id < 16 ? (int16_t)((nc->pad[port] >> id) & 1u) : 0;
}

#define TRAMP(i) \
  static bool env_t##i(unsigned cmd, void *data) { return nes_env_common(g_nc[i], cmd, data); } \
  static int16_t inp_t##i(unsigned p, unsigned d, unsigned x, unsigned id) { return nes_input_common(g_nc[i], p, d, x, id); }
TRAMP(0) TRAMP(1) TRAMP(2) TRAMP(3)
static bool (*const g_envs[MAX_SLOTS])(unsigned, void *) = { env_t0, env_t1, env_t2, env_t3 };
static int16_t (*const g_inps[MAX_SLOTS])(unsigned, unsigned, unsigned, unsigned) = { inp_t0, inp_t1, inp_t2, inp_t3 };

static void nes_core_apply_opts(struct nes_core *nc, const char *opts, size_t len)
{
  nc->n_over = 0;
  const char *line = opts, *end = opts ? opts + len : NULL;
  while (line && line < end && nc->n_over < MAX_OPTS) {
    const char *nl = (const char *)memchr(line, '\n', (size_t)(end - line));
    const char *eol = nl ? nl : end;
    const char *eq = (const char *)memchr(line, '=', (size_t)(eol - line));
    if (eq && eq > line && (size_t)(eq - line) < sizeof(nc->over[0].k) &&
        (size_t)(eol - eq - 1) < sizeof(nc->over[0].v)) {
      snprintf(nc->over[nc->n_over].k, sizeof(nc->over[0].k), "%.*s", (int)(eq - line), line);
      snprintf(nc->over[nc->n_over].v, sizeof(nc->over[0].v), "%.*s", (int)(eol - eq - 1), eq + 1);
      nc->n_over++;
    }
    line = nl ? nl + 1 : end;
  }
  nc->opts_dirty = 1;
}

static int nes_core_open(struct nes_core *nc, unsigned idx, const char *core_so, const char *work_dir)
{
  memset(nc, 0, sizeof(*nc));
  nc->idx = idx;
  snprintf(nc->sysdir, sizeof(nc->sysdir), "%s", work_dir);
  pthread_mutex_lock(&g_dl_mu);
  char copy_path[768];
  snprintf(copy_path, sizeof(copy_path), "%s/fceumm_copy_%u.so", work_dir, ++g_copy_seq);
  if (copy_file(core_so, copy_path)) { pthread_mutex_unlock(&g_dl_mu); return -1; }
  nc->dl = dlopen(copy_path, RTLD_NOW | RTLD_LOCAL);
  if (!nc->dl) { pthread_mutex_unlock(&g_dl_mu); return -1; }
  void *run_sym = dlsym(nc->dl, "retro_run");
  int dup = 0;
  for (unsigned i = 0; i < g_n_seen_run; i++) if (g_seen_run[i] == run_sym) dup = 1;
  if (dup) {
#if defined(__GLIBC__)
    nc->dl = dlmopen(LM_ID_NEWLM, copy_path, RTLD_NOW | RTLD_LOCAL);
    run_sym = nc->dl ? dlsym(nc->dl, "retro_run") : NULL;
#endif
  }
  if (!nc->dl || !run_sym) { pthread_mutex_unlock(&g_dl_mu); return -1; }
  if (g_n_seen_run < 32) g_seen_run[g_n_seen_run++] = run_sym;
#define SYM(f, name) (*(void **)&nc->f = dlsym(nc->dl, name))
  SYM(set_env, "retro_set_environment");
  SYM(set_video, "retro_set_video_refresh");
  SYM(set_sample, "retro_set_audio_sample");
  SYM(set_batch, "retro_set_audio_sample_batch");
  SYM(set_poll, "retro_set_input_poll");
  SYM(set_input, "retro_set_input_state");
  SYM(init, "retro_init");
  SYM(deinit, "retro_deinit");
  SYM(get_system_info, "retro_get_system_info");
  SYM(set_controller_port_device, "retro_set_controller_port_device");
  SYM(run, "retro_run");
  SYM(serialize_size, "retro_serialize_size");
  SYM(serialize, "retro_serialize");
  SYM(unserialize, "retro_unserialize");
  SYM(load_game, "retro_load_game");
  SYM(unload_game, "retro_unload_game");
  SYM(get_memory_data, "retro_get_memory_data");
  SYM(get_memory_size, "retro_get_memory_size");
#undef SYM
  if (!nc->set_env || !nc->set_video || !nc->set_sample || !nc->set_batch || !nc->set_poll || !nc->set_input ||
      !nc->init || !nc->get_system_info || !nc->run || !nc->serialize_size || !nc->serialize || !nc->unserialize ||
      !nc->load_game || !nc->get_memory_data || !nc->get_memory_size) {
    pthread_mutex_unlock(&g_dl_mu);
    return -1;
  }
  g_nc[idx] = nc;
  struct retro_system_info si;
  memset(&si, 0, sizeof(si));
  nc->get_system_info(&si);
  snprintf(nc->ident, sizeof(nc->ident), "%s %s", si.library_name ? si.library_name : "?",
           si.library_version ? si.library_version : "?");
  nc->set_env(g_envs[idx]);
  nc->set_video(video_noop);
  nc->set_sample(sample_noop);
  nc->set_batch(batch_noop);
  nc->set_poll(poll_noop);
  nc->set_input(g_inps[idx]);
  nc->init();
  pthread_mutex_unlock(&g_dl_mu);
  return 0;
}

static int nes_core_load(struct nes_core *nc, const char *rom_path, const uint8_t *rom, size_t rom_n)
{
  pthread_mutex_lock(&g_dl_mu);
  struct retro_game_info gi = { rom_path, rom, rom_n, NULL };
  bool ok = nc->load_game(&gi);
  if (ok) {
    nc->loaded = 1;
    if (nc->set_controller_port_device) {
      nc->set_controller_port_device(0, RETRO_DEVICE_JOYPAD);
      nc->set_controller_port_device(1, RETRO_DEVICE_JOYPAD);
    }
  }
  pthread_mutex_unlock(&g_dl_mu);
  return ok ? 0 : -1;
}

static uint8_t *nes_core_save(struct nes_core *nc, size_t *out_n)
{
  size_t n = nc->serialize_size();
  if (!n) return NULL;
  if (n > nc->ser_cap) {
    uint8_t *p = realloc(nc->ser_buf, n);
    if (!p) return NULL;
    nc->ser_buf = p;
    nc->ser_cap = n;
  }
  /* Zero-fill before serialize so any uninitialized padding in core state is deterministic across copies. */
  memset(nc->ser_buf, 0, n);
  if (!nc->serialize(nc->ser_buf, n)) return NULL;
  *out_n = n;
  return nc->ser_buf;
}

static uint64_t nes_core_hash(struct nes_core *nc)
{
  size_t n = 0;
  uint8_t *buf = nes_core_save(nc, &n);
  if (!buf || !n) return 0;
  uint64_t h = 0xcbf29ce484222325ULL;
  for (size_t i = 0; i < n; i++) { h ^= buf[i]; h *= 0x100000001b3ULL; }
  return h;
}

static void nes_core_close(struct nes_core *nc)
{
  pthread_mutex_lock(&g_dl_mu);
  if (nc->loaded && nc->unload_game) nc->unload_game();
  if (nc->deinit) nc->deinit();
  /* Leave shared object mapped (some cores do not survive dlclose + reload in one process). */
  g_nc[nc->idx] = NULL;
  free(nc->ser_buf);
  nc->ser_buf = NULL;
  nc->ser_cap = 0;
  nc->loaded = 0;
  pthread_mutex_unlock(&g_dl_mu);
}

/* ---------------------------------------------------------------- server event log */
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

static int srv_start_ex(struct srv *s, int kind, const char *sys_id, int max_players, double fps,
                        int no_resync, int pair_port, int tcp_port, const char *cache_dir)
{
  memset(s, 0, sizeof(*s));
  evlog_init(&s->el);
  s->pair_port = pair_port;
  s->tcp_port = tcp_port;
  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.name = "LockHost";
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
  hc.kind = kind;
  hc.sys_id = sys_id;
  hc.fps = fps;
  hc.no_resync = no_resync;
  s->h = pth_host_new(&hc);
  if (!s->h) return -1;
  pth_host_set_delay(s->h, 2);
  int mk = ev_mark(&s->el);
  if (pthread_create(&s->th, NULL, server_main, s->h)) return -1;
  return ev_wait(&s->el, mk, PTH_EV_LOG, -1, "room open:", 5.0) >= 1 ? 0 : -1;
}

static int srv_start(struct srv *s, int kind, const char *sys_id, int max_players, double fps,
                     int pair_port, int tcp_port, const char *cache_dir)
{
  return srv_start_ex(s, kind, sys_id, max_players, fps, 0, pair_port, tcp_port, cache_dir);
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

static int drive_phase(struct pth_client *c, int want, double secs)
{
  const double end = now_s() + secs;
  int ph = pth_client_phase(c);
  while (now_s() < end && ph != want && ph != PTH_C_FAILED && ph != PTH_C_ENDED)
    ph = pth_client_poll(c, 15);
  return ph;
}

static struct pth_client *connect_ls_simple(struct srv *s, const char *name, const char *sys_id,
                                            const char *core_ident, const uint8_t rom_sha[32],
                                            const uint8_t bios_sha[32], uint8_t pad_bytes)
{
  uint8_t sid[8], key[32];
  if (pair_wait(s, name, sid, key)) return NULL;
  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = "127.0.0.1";
  cc.port = s->tcp_port;
  memcpy(cc.sid, sid, 8);
  memcpy(cc.key, key, 32);
  cc.name = name;
  cc.lockstep = 1;
  cc.sys_id = sys_id;
  cc.core_ident = core_ident;
  if (rom_sha) memcpy(cc.rom_sha, rom_sha, 32);
  if (bios_sha) memcpy(cc.bios_sha, bios_sha, 32);
  cc.pad_bytes = pad_bytes;
  return pth_client_new(&cc);
}

/* ---------------------------------------------------------------- NES lockstep client thread */
#define MAX_HASH_PTS 32
static const char TEST_OPTS[] = "fceumm_region=NTSC\n";

static uint16_t make_pad(unsigned slot, uint32_t f)
{
  uint32_t x = (f * 2654435761u) ^ ((slot + 1u) * 0x9E3779B9u);
  x ^= x >> 15; x *= 0x2c1b3c6du; x ^= x >> 12;
  /* NES joypad buttons: B(0), Y(1), UP..RIGHT(4..7), A(8) — avoids START/SELECT */
  return (f % 5 < 3) ? (uint16_t)(x & 0x01F3u) : 0;
}

struct ls_client_arg {
  struct srv *s;
  unsigned tidx;
  const char *core_so, *rom_path, *work_dir;
  const uint8_t *rom; size_t rom_n;
  uint8_t rom_sha[32];
  unsigned pre_frames;
  uint32_t target_frames;
  int corrupt_at;
  int use_local_key;
  uint8_t local_sid[8];
  uint8_t local_key[32];
  volatile int *go_connect;
  volatile int *all_done;
  /* results */
  volatile int ready_flag;
  volatile int done_flag;
  volatile int failed;
  char err[200];
  unsigned slot, players, delay, K;
  unsigned got_opts, got_resyncs;
  unsigned nhashes;
  uint32_t hash_f[MAX_HASH_PTS];
  uint64_t hash_v[MAX_HASH_PTS];
  uint64_t final_hash;
  uint8_t final_ram[2048];
  size_t final_ram_n;
};

static void *ls_client_thread(void *arg)
{
  struct ls_client_arg *a = (struct ls_client_arg *)arg;
  struct nes_core nc;
  if (nes_core_open(&nc, a->tidx, a->core_so, a->work_dir)) {
    snprintf(a->err, sizeof(a->err), "nes_core_open failed");
    a->failed = 1;
    return NULL;
  }
  if (a->tidx == 0) nes_core_apply_opts(&nc, TEST_OPTS, strlen(TEST_OPTS));
  if (nes_core_load(&nc, a->rom_path, a->rom, a->rom_n)) {
    snprintf(a->err, sizeof(a->err), "nes_core_load failed");
    a->failed = 1;
    nes_core_close(&nc);
    return NULL;
  }
  for (unsigned i = 0; i < a->pre_frames; i++) nc.run();

  if (a->go_connect) {
    const double wend = now_s() + 15.0;
    while (!*a->go_connect && now_s() < wend) msleep(5);
  }
  char cname[32];
  snprintf(cname, sizeof(cname), "NesP%u", a->tidx + 1);
  uint8_t sid[8], key[32];
  if (a->use_local_key) {
    memcpy(sid, a->local_sid, 8);
    memcpy(key, a->local_key, 32);
  } else if (pair_wait(a->s, cname, sid, key)) {
    snprintf(a->err, sizeof(a->err), "pairing failed");
    a->failed = 1;
    nes_core_close(&nc);
    return NULL;
  }
  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = "127.0.0.1";
  cc.port = a->s->tcp_port;
  memcpy(cc.sid, sid, 8);
  memcpy(cc.key, key, 32);
  cc.name = cname;
  cc.lockstep = 1;
  cc.sys_id = "nes";
  cc.core_ident = nc.ident;
  memcpy(cc.rom_sha, a->rom_sha, 32);
  cc.pad_bytes = 2;
  struct pth_client *cl = pth_client_new(&cc);
  if (!cl) {
    snprintf(a->err, sizeof(a->err), "pth_client_new failed");
    a->failed = 1;
    nes_core_close(&nc);
    return NULL;
  }

  const double deadline = now_s() + 90.0;
  int started = 0, pend_rs_req = 0, corrupted = 0;
  uint32_t frame = 0, pend_rs_frame = 0;
  while (now_s() < deadline && !a->failed) {
    int ph = pth_client_poll(cl, started ? 1 : 5);
    if (ph == PTH_C_FAILED) {
      snprintf(a->err, sizeof(a->err), "client failed: %s", pth_client_error(cl));
      a->failed = 1;
      break;
    }
    if (ph == PTH_C_ENDED) {
      if (!a->done_flag) {
        snprintf(a->err, sizeof(a->err), "ended early at frame %u", frame);
        a->failed = 1;
      }
      break;
    }
    if (ph == PTH_C_READY) {
      a->ready_flag = 1;
      uint32_t rf = 0; unsigned rr = 0;
      if (pth_client_ls_state_req(cl, &rf, &rr) && rr == PTH_LS_REQ_START) {
        size_t sn = 0;
        uint8_t *st = nes_core_save(&nc, &sn);
        if (!st || !nc.unserialize(st, sn) ||
            pth_client_ls_upload_opts(cl, TEST_OPTS, strlen(TEST_OPTS)) ||
            pth_client_ls_upload_state(cl, 0, st, sn)) {
          snprintf(a->err, sizeof(a->err), "start upload failed");
          a->failed = 1;
          break;
        }
      }
      const char *op = NULL; size_t on = 0;
      if (pth_client_ls_opts(cl, &op, &on)) {
        if (on == strlen(TEST_OPTS) && !memcmp(op, TEST_OPTS, on) && !a->got_opts) {
          nes_core_apply_opts(&nc, op, on);
          /* a core applies new option values in its next retro_run (GET_VARIABLE_UPDATE), and some of them
             (region: timing) change emulation outside the savestate: let them take effect now, before Player 1's
             state is loaded, or Player 1 and this player diverge on the first frame (ptlock room mode does the
             same, docs/design/ROOM-LOCKSTEP.md) */
          nc.run();
          a->got_opts = 1;
        }
      }
      uint32_t sf = 0; const uint8_t *sp = NULL; size_t sn = 0;
      if (pth_client_ls_state(cl, &sf, &sp, &sn) && sf == 0) {
        if (!nc.unserialize(sp, sn) || pth_client_ls_state_ack(cl, 0)) {
          snprintf(a->err, sizeof(a->err), "start state load/ack failed");
          a->failed = 1;
          break;
        }
      }
      continue;
    }
    if (ph != PTH_C_PLAYING) continue;

    if (!started) {
      unsigned pb = 0, fps_x100 = 0, amask = 0;
      pth_client_start_info(cl, &a->players, &a->slot, &a->delay, &a->K);
      pth_client_ls_start_info(cl, &pb, &fps_x100, &amask);
      if (pb != 2 || a->players < 2) {
        snprintf(a->err, sizeof(a->err), "bad start info pb=%u players=%u", pb, a->players);
        a->failed = 1;
        break;
      }
      started = 1;
    }

    {
      uint32_t rf = 0; unsigned rr = 0;
      if (pth_client_ls_state_req(cl, &rf, &rr) && rr == PTH_LS_REQ_RESYNC) {
        pend_rs_req = 1;
        pend_rs_frame = rf;
      }
    }
    {
      uint32_t sf = 0; const uint8_t *sp = NULL; size_t sn = 0;
      if (pth_client_ls_state(cl, &sf, &sp, &sn) && sf > 0) {
        if (!nc.unserialize(sp, sn)) {
          snprintf(a->err, sizeof(a->err), "resync unserialize failed at frame %u", sf);
          a->failed = 1;
          break;
        }
        frame = sf + 1;
        a->got_resyncs++;
        unsigned d = pth_client_delay_at(cl, frame);
        for (uint32_t ff = pth_client_next_input(cl); ff < frame + d; ff++) {
          uint16_t b = make_pad(a->slot, ff);
          uint8_t raw[2] = { (uint8_t)(b >> 8), (uint8_t)b };
          pth_client_ls_input(cl, ff, raw, 2);
        }
        if (pth_client_ls_state_ack(cl, sf)) {
          snprintf(a->err, sizeof(a->err), "resync ack failed");
          a->failed = 1;
          break;
        }
      }
    }
    if (pend_rs_req && frame == pend_rs_frame + 1) {
      size_t sn = 0;
      uint8_t *st = nes_core_save(&nc, &sn);
      if (!st || !nc.unserialize(st, sn) || pth_client_ls_upload_state(cl, pend_rs_frame, st, sn)) {
        snprintf(a->err, sizeof(a->err), "resync state upload failed at frame %u", pend_rs_frame);
        a->failed = 1;
        break;
      }
      pend_rs_req = 0;
    }

    if (frame >= a->target_frames) {
      if (!a->done_flag) {
        a->final_hash = nes_core_hash(&nc);
        uint8_t *ram = (uint8_t *)nc.get_memory_data(RETRO_MEMORY_SYSTEM_RAM);
        size_t rsz = nc.get_memory_size(RETRO_MEMORY_SYSTEM_RAM);
        if (ram && rsz) {
          a->final_ram_n = rsz < sizeof(a->final_ram) ? rsz : sizeof(a->final_ram);
          memcpy(a->final_ram, ram, a->final_ram_n);
        }
        a->done_flag = 1;
      }
      if (*a->all_done) break;
      msleep(2);
      continue;
    }

    {
      unsigned d = pth_client_delay_at(cl, frame);
      for (uint32_t ff = pth_client_next_input(cl); ff <= frame + d; ff++) {
        uint16_t b = make_pad(a->slot, ff);
        uint8_t raw[2] = { (uint8_t)(b >> 8), (uint8_t)b };
        pth_client_ls_input(cl, ff, raw, 2);
      }
    }

    const uint8_t *mp = NULL; unsigned mnp = 0, mpb = 0;
    if (!pth_client_ls_inputs(cl, frame, &mp, &mnp, &mpb)) continue;
    for (unsigned p = 0; p < mnp && p < 4; p++)
      nc.pad[p] = (uint16_t)((uint16_t)mp[p * mpb] << 8 | mp[p * mpb + 1]);
    if (getenv("LS_DUMP") && frame < 64)
      fprintf(stderr, "DUMP slot=%u f=%u n=%u pads=%04x,%04x pre=%016llx\n", a->slot, frame, mnp, nc.pad[0], nc.pad[1],
              (unsigned long long)nes_core_hash(&nc));
    nc.run();

    if (a->corrupt_at >= 0 && a->slot == 1 && !corrupted && frame == (uint32_t)a->corrupt_at) {
      uint8_t *ram = (uint8_t *)nc.get_memory_data(RETRO_MEMORY_SYSTEM_RAM);
      size_t rsz = nc.get_memory_size(RETRO_MEMORY_SYSTEM_RAM);
      if (ram && rsz > 0x200) {
        ram[0x12] ^= 0x5A;
        ram[0x200] ^= 0xA5;
        corrupted = 1;
        fprintf(stderr, "[client slot 1] corrupted RAM at frame %u\n", frame);
      }
    }

    if ((frame + 1) % a->K == 0) {
      uint64_t hv = nes_core_hash(&nc);
      pth_client_hash(cl, frame, hv);
      if (a->nhashes < MAX_HASH_PTS) {
        a->hash_f[a->nhashes] = frame;
        a->hash_v[a->nhashes] = hv;
        a->nhashes++;
      }
    }
    frame++;

    if (pend_rs_req && frame == pend_rs_frame + 1) {
      size_t sn = 0;
      uint8_t *st = nes_core_save(&nc, &sn);
      if (!st || !nc.unserialize(st, sn) || pth_client_ls_upload_state(cl, pend_rs_frame, st, sn)) {
        snprintf(a->err, sizeof(a->err), "resync state upload failed at frame %u", pend_rs_frame);
        a->failed = 1;
        break;
      }
      pend_rs_req = 0;
    }
  }
  if (!a->done_flag && !a->failed) {
    snprintf(a->err, sizeof(a->err), "timeout at frame %u", frame);
    a->failed = 1;
  }
  pth_client_free(cl);
  nes_core_close(&nc);
  return NULL;
}

/* Shared runner for 2-player 600-frame NES lockstep scenarios (a, d, e). */
static int run_nes_2p(const char *tag, int pair_port, int tcp_port, const char *core_so,
                      const char *rom_path, const uint8_t *rom, size_t rom_n, const uint8_t rom_sha[32],
                      const char *work_dir, int corrupt_at, int require_udp)
{
  struct srv s;
  if (srv_start(&s, PTH_KIND_LOCKSTEP, "nes", 0, 60.0988, pair_port, tcp_port, work_dir)) {
    fprintf(stderr, "%s: server failed to open\n", tag);
    return 1;
  }
  volatile int go1 = 0, all_done = 0;
  struct ls_client_arg ca[2];
  memset(ca, 0, sizeof(ca));
  for (unsigned i = 0; i < 2; i++) {
    ca[i].s = &s;
    ca[i].tidx = i;
    ca[i].core_so = core_so;
    ca[i].rom_path = rom_path;
    ca[i].work_dir = work_dir;
    ca[i].rom = rom;
    ca[i].rom_n = rom_n;
    memcpy(ca[i].rom_sha, rom_sha, 32);
    ca[i].pre_frames = i == 0 ? 25 : 5;           /* different boot offsets prove start state transfer */
    ca[i].target_frames = 600;
    ca[i].corrupt_at = corrupt_at;
    ca[i].go_connect = i == 1 ? &go1 : NULL;
    ca[i].all_done = &all_done;
  }
  pthread_t th[2];
  pthread_create(&th[0], NULL, ls_client_thread, &ca[0]);
  pthread_create(&th[1], NULL, ls_client_thread, &ca[1]);

  /* Seat player 0 first so slot assignment is deterministic (thread 0 = slot 0, thread 1 = slot 1). */
  int ok_ready = wait_players(s.h, 1, 1, 15.0);
  go1 = 1;
  if (ok_ready) ok_ready = wait_players(s.h, 2, 1, 15.0);
  if (ok_ready && require_udp) {
    const double uend = now_s() + 5.0;
    while (ev_count(&s.el, 0, PTH_EV_LOG, -1, "UDP side channel up") < 2 && now_s() < uend) msleep(10);
  }
  int mk_play = ev_mark(&s.el);
  if (ok_ready) pth_host_start_game(s.h);

  const double end = now_s() + 90.0;
  while (now_s() < end && !ca[0].failed && !ca[1].failed && !(ca[0].done_flag && ca[1].done_flag))
    msleep(10);
  msleep(100);                                    /* let server process final frame-599 PTH_HASH */
  /* sampled while the game still runs: once the clients leave the game ends and the per-slot counters go away */
  struct pth_player_stats ps[4];
  int nps = pth_host_stats(s.h, ps, 4);
  unsigned srv_resyncs = 0;
  for (int i = 0; i < nps; i++) srv_resyncs += ps[i].resyncs;
  all_done = 1;
  pthread_join(th[0], NULL);
  pthread_join(th[1], NULL);
  int ev_resyncs = ev_count(&s.el, mk_play, PTH_EV_RESYNC, -1, NULL);
  int udp_up = ev_count(&s.el, 0, PTH_EV_LOG, -1, "UDP side channel up");
  srv_stop(&s);

  int fail = 0;
  if (!ok_ready || ca[0].failed || ca[1].failed || !ca[0].done_flag || !ca[1].done_flag) {
    fprintf(stderr, "%s: run failed (ready=%d c0=%d:'%s' c1=%d:'%s')\n",
            tag, ok_ready, ca[0].failed, ca[0].err, ca[1].failed, ca[1].err);
    fail = 1;
  }
  if (!ca[1].got_opts) { fprintf(stderr, "%s: slot 1 did not receive P1 core options\n", tag); fail = 1; }
  if (ca[0].final_hash == 0 || ca[0].final_hash != ca[1].final_hash) {
    fprintf(stderr, "%s: final hash mismatch (%016llx vs %016llx)\n",
            tag, (unsigned long long)ca[0].final_hash, (unsigned long long)ca[1].final_hash);
    fail = 1;
  }
  if (ca[0].final_ram_n == 0 || ca[0].final_ram_n != ca[1].final_ram_n ||
      memcmp(ca[0].final_ram, ca[1].final_ram, ca[0].final_ram_n) != 0) {
    fprintf(stderr, "%s: final NES RAM differs\n", tag);
    fail = 1;
  }
  if (ca[0].final_ram_n >= 0x18 && (ca[0].final_ram[0x16] == 0 || ca[0].final_ram[0x17] == 0)) {
    fprintf(stderr, "%s: pads did not reach both ports (p1=%02x p2=%02x)\n",
            tag, ca[0].final_ram[0x16], ca[0].final_ram[0x17]);
    fail = 1;
  }
  if (require_udp && udp_up < 2) {
    fprintf(stderr, "%s: UDP side channel up on only %d/2 clients\n", tag, udp_up);
    fail = 1;
  }
  if (corrupt_at < 0) {
    if (ca[0].nhashes < 10 || ca[0].nhashes != ca[1].nhashes) {
      fprintf(stderr, "%s: expected 10 hash points (got %u/%u)\n", tag, ca[0].nhashes, ca[1].nhashes);
      fail = 1;
    } else {
      for (unsigned i = 0; i < ca[0].nhashes; i++) {
        if (ca[0].hash_f[i] != ca[1].hash_f[i] || ca[0].hash_v[i] != ca[1].hash_v[i]) {
          fprintf(stderr, "%s: hash point %u (frame %u) differed (%016llx vs %016llx)\n",
                  tag, i, ca[0].hash_f[i], (unsigned long long)ca[0].hash_v[i], (unsigned long long)ca[1].hash_v[i]);
          fail = 1;
        }
      }
    }
    if (srv_resyncs != 0 || ev_resyncs != 0) {
      fprintf(stderr, "%s: unexpected resyncs (stats=%u ev=%d)\n", tag, srv_resyncs, ev_resyncs);
      fail = 1;
    }
  } else {
    /* Corruption at frame 200: must trigger resync and converge before frame 599. */
    if (srv_resyncs == 0 || ev_resyncs == 0 || ca[1].got_resyncs == 0) {
      fprintf(stderr, "%s: corruption not resynced (stats=%u ev=%d c1=%u)\n",
              tag, srv_resyncs, ev_resyncs, ca[1].got_resyncs);
      fail = 1;
    }
    int saw_diff = 0, last_match = 0;
    for (unsigned i = 0; i < ca[0].nhashes && i < ca[1].nhashes; i++) {
      if (ca[0].hash_f[i] == 239 && ca[1].hash_f[i] == 239 && ca[0].hash_v[i] != ca[1].hash_v[i])
        saw_diff = 1;
    }
    for (unsigned i = 0; i < ca[0].nhashes; i++) {
      if (ca[0].hash_f[i] != 599) continue;
      for (unsigned j = 0; j < ca[1].nhashes; j++)
        if (ca[1].hash_f[j] == 599 && ca[0].hash_v[i] == ca[1].hash_v[j]) last_match = 1;
    }
    if (!saw_diff || !last_match) {
      fprintf(stderr, "%s: expected mismatch at 239 (%d) and match at 599 (%d)\n", tag, saw_diff, last_match);
      fail = 1;
    }
  }
  return fail;
}

/* ---------------------------------------------------------------- scenarios b, c, f, g */
static int test_nes_full(const uint8_t rom_sha[32], const char *work_dir)
{
  int fail = 0;
  /* max_players = 4 requested, clamped to min(4, table[nes]=2) = 2 */
  struct srv s;
  if (srv_start(&s, PTH_KIND_LOCKSTEP, "nes", 4, 60.0, 47971, 47975, work_dir)) return 1;
  uint8_t zero[32] = { 0 };
  struct pth_client *c1 = connect_ls_simple(&s, "Nes1", "nes", "FCEUmm test", rom_sha, zero, 2);
  struct pth_client *c2 = connect_ls_simple(&s, "Nes2", "nes", "FCEUmm test", rom_sha, zero, 2);
  if (!c1 || drive_phase(c1, PTH_C_READY, 10) != PTH_C_READY) fail = 1;
  if (!c2 || drive_phase(c2, PTH_C_READY, 10) != PTH_C_READY) fail = 1;
  if (!wait_players(s.h, 2, 1, 5.0)) fail = 1;

  int mk = ev_mark(&s.el);
  struct pth_client *c3 = connect_ls_simple(&s, "Nes3", "nes", "FCEUmm test", rom_sha, zero, 2);
  int ph3 = c3 ? drive_phase(c3, PTH_C_READY, 10) : PTH_C_FAILED;
  if (ph3 != PTH_C_FAILED || pth_client_refuse_code(c3) != PTH_R_FULL ||
      !strstr(pth_client_error(c3), "room full: NES supports up to 2 players")) {
    fprintf(stderr, "nes_full: 3rd joiner ph=%d code=%u err='%s'\n",
            ph3, c3 ? pth_client_refuse_code(c3) : 0, c3 ? pth_client_error(c3) : "null");
    fail = 1;
  }
  if (ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_FULL, "NES supports up to 2 players", 5.0) < 1) {
    fprintf(stderr, "nes_full: missing PTH_EV_REFUSED on server\n");
    fail = 1;
  }
  pth_client_free(c3);
  pth_client_free(c2);
  pth_client_free(c1);
  srv_stop(&s);
  return fail;
}

static int test_rom_mismatch(const uint8_t rom_sha[32], const char *work_dir)
{
  int fail = 0;
  struct srv s;
  if (srv_start(&s, PTH_KIND_LOCKSTEP, "nes", 0, 60.0, 47981, 47985, work_dir)) return 1;
  uint8_t zero[32] = { 0 }, diff_rom[32], diff_bios[32];
  memcpy(diff_rom, rom_sha, 32); diff_rom[0] ^= 0xFF;
  memset(diff_bios, 0x5A, 32);

  /* Phase 1: add_local must be refused in lockstep rooms */
  {
    struct pth_local_cfg lc;
    memset(&lc, 0, sizeof(lc));
    lc.rom = diff_rom; lc.rom_size = 32; lc.name = "Phone";
    int rc = pth_host_add_local(s.h, &lc);
    if (rc != -6) { fprintf(stderr, "rom_mismatch: add_local expected -6 got %d\n", rc); fail = 1; }
  }

  struct pth_client *c1 = connect_ls_simple(&s, "Nes1", "nes", "FCEUmm 1.0", rom_sha, zero, 2);
  if (!c1 || drive_phase(c1, PTH_C_READY, 10) != PTH_C_READY || !wait_players(s.h, 1, 1, 5.0)) fail = 1;

  /* Different ROM sha -> PTH_R_ROM_MISMATCH */
  int mk = ev_mark(&s.el);
  struct pth_client *cr = connect_ls_simple(&s, "DiffRom", "nes", "FCEUmm 1.0", diff_rom, zero, 2);
  int phr = cr ? drive_phase(cr, PTH_C_READY, 10) : PTH_C_FAILED;
  if (phr != PTH_C_FAILED || pth_client_refuse_code(cr) != PTH_R_ROM_MISMATCH ||
      ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_ROM_MISMATCH, NULL, 5.0) < 1) {
    fprintf(stderr, "rom_mismatch: diff ROM ph=%d code=%u err='%s'\n",
            phr, cr ? pth_client_refuse_code(cr) : 0, cr ? pth_client_error(cr) : "null");
    fail = 1;
  }
  pth_client_free(cr);

  /* Different core -> PTH_R_CORE_MISMATCH */
  struct pth_client *cc = connect_ls_simple(&s, "DiffCore", "nes", "Nestopia 1.0", rom_sha, zero, 2);
  int phc = cc ? drive_phase(cc, PTH_C_READY, 10) : PTH_C_FAILED;
  if (phc != PTH_C_FAILED || pth_client_refuse_code(cc) != PTH_R_CORE_MISMATCH) {
    fprintf(stderr, "rom_mismatch: diff core ph=%d code=%u err='%s'\n",
            phc, cc ? pth_client_refuse_code(cc) : 0, cc ? pth_client_error(cc) : "null");
    fail = 1;
  }
  pth_client_free(cc);

  /* Different BIOS -> PTH_R_BIOS_MISMATCH */
  struct pth_client *cb = connect_ls_simple(&s, "DiffBios", "nes", "FCEUmm 1.0", rom_sha, diff_bios, 2);
  int phb = cb ? drive_phase(cb, PTH_C_READY, 10) : PTH_C_FAILED;
  if (phb != PTH_C_FAILED || pth_client_refuse_code(cb) != PTH_R_BIOS_MISMATCH) {
    fprintf(stderr, "rom_mismatch: diff bios ph=%d code=%u err='%s'\n",
            phb, cb ? pth_client_refuse_code(cb) : 0, cb ? pth_client_error(cb) : "null");
    fail = 1;
  }
  pth_client_free(cb);

  /* Wrong system (SNES client) -> PTH_R_SYSTEM */
  struct pth_client *cs = connect_ls_simple(&s, "SnesPeer", "snes", "Snes9x 1.0", rom_sha, zero, 2);
  int phs = cs ? drive_phase(cs, PTH_C_READY, 10) : PTH_C_FAILED;
  if (phs != PTH_C_FAILED || pth_client_refuse_code(cs) != PTH_R_SYSTEM) {
    fprintf(stderr, "rom_mismatch: wrong sys ph=%d code=%u err='%s'\n",
            phs, cs ? pth_client_refuse_code(cs) : 0, cs ? pth_client_error(cs) : "null");
    fail = 1;
  }
  pth_client_free(cs);

  /* GBA client (no PTH_CAP_LOCKSTEP) -> PTH_R_SYSTEM */
  {
    uint8_t sid[8], key[32], dummy[256] = { 0 };
    if (pair_wait(&s, "GbaPeer", sid, key)) fail = 1;
    else {
      struct pth_client_cfg gba;
      memset(&gba, 0, sizeof(gba));
      gba.host = "127.0.0.1"; gba.port = s.tcp_port;
      memcpy(gba.sid, sid, 8); memcpy(gba.key, key, 32);
      gba.name = "GbaPeer"; gba.build_id = "gpsp 2.0.0 src:000000000000"; gba.link_abi = 2;
      gba.rom = dummy; gba.rom_size = sizeof(dummy); gba.title = "G";
      gba.state = dummy; gba.state_size = 64;
      struct pth_client *cg = pth_client_new(&gba);
      int phg = cg ? drive_phase(cg, PTH_C_READY, 10) : PTH_C_FAILED;
      if (phg != PTH_C_FAILED || pth_client_refuse_code(cg) != PTH_R_SYSTEM) {
        fprintf(stderr, "rom_mismatch: GBA in lockstep ph=%d code=%u err='%s'\n",
                phg, cg ? pth_client_refuse_code(cg) : 0, cg ? pth_client_error(cg) : "null");
        fail = 1;
      }
      pth_client_free(cg);
    }
  }

  pth_client_free(c1);
  srv_stop(&s);
  return fail;
}

static int test_n64_cap(const uint8_t rom_sha[32], const char *work_dir)
{
  int fail = 0;
  struct srv s;
  if (srv_start(&s, PTH_KIND_LOCKSTEP, "n64", 4, 60.0, 48011, 48015, work_dir)) return 1;
  uint8_t zero[32] = { 0 };
  struct pth_client *cl[4] = { 0 };
  for (int i = 0; i < 4; i++) {
    char nm[16];
    snprintf(nm, sizeof(nm), "N64P%d", i + 1);
    cl[i] = connect_ls_simple(&s, nm, "n64", "Mupen64Plus-Next test", rom_sha, zero, 6);
    if (!cl[i] || drive_phase(cl[i], PTH_C_READY, 10) != PTH_C_READY || pth_client_slot(cl[i]) != i) {
      fprintf(stderr, "n64_cap: player %d failed to seat (slot=%d err='%s')\n",
              i, cl[i] ? pth_client_slot(cl[i]) : -1, cl[i] ? pth_client_error(cl[i]) : "null");
      fail = 1;
    }
  }
  if (!wait_players(s.h, 4, 1, 5.0)) {
    fprintf(stderr, "n64_cap: server did not report 4 ready players\n");
    fail = 1;
  }

  int mk = ev_mark(&s.el);
  struct pth_client *c5 = connect_ls_simple(&s, "N64P5", "n64", "Mupen64Plus-Next test", rom_sha, zero, 6);
  int ph5 = c5 ? drive_phase(c5, PTH_C_READY, 10) : PTH_C_FAILED;
  if (ph5 != PTH_C_FAILED || pth_client_refuse_code(c5) != PTH_R_FULL ||
      !strstr(pth_client_error(c5), "room full: N64 supports up to 4 players") ||
      ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_FULL, "N64 supports up to 4 players", 5.0) < 1) {
    fprintf(stderr, "n64_cap: 5th joiner ph=%d code=%u err='%s'\n",
            ph5, c5 ? pth_client_refuse_code(c5) : 0, c5 ? pth_client_error(c5) : "null");
    fail = 1;
  }
  pth_client_free(c5);
  for (int i = 0; i < 4; i++) pth_client_free(cl[i]);
  srv_stop(&s);
  return fail;
}

static int test_leave_and_gba_refuse(const uint8_t rom_sha[32], const char *work_dir)
{
  int fail = 0;
  uint8_t zero[32] = { 0 };
  /* Part 1: 3-player N64 session — slot 2 leaves (neutral pads, others continue), then slot 0 leaves (ends). */
  struct srv s;
  if (srv_start(&s, PTH_KIND_LOCKSTEP, "n64", 0, 60.0, 48021, 48025, work_dir)) return 1;
  struct pth_client *c[3] = { 0 };
  for (int i = 0; i < 3; i++) {
    char nm[16];
    snprintf(nm, sizeof(nm), "LeaveP%d", i + 1);
    c[i] = connect_ls_simple(&s, nm, "n64", "Mupen64Plus-Next test", rom_sha, zero, 6);
    if (!c[i] || drive_phase(c[i], PTH_C_READY, 10) != PTH_C_READY) fail = 1;
  }
  if (!wait_players(s.h, 3, 1, 5.0)) fail = 1;
  pth_host_start_game(s.h);

  /* Drive start handshake with empty options + 64-byte dummy state until all 3 enter PTH_C_PLAYING. */
  uint8_t dummy_st[64];
  memset(dummy_st, 0x42, sizeof(dummy_st));
  const double send_end = now_s() + 10.0;
  while (now_s() < send_end) {
    int playing = 0;
    for (int i = 0; i < 3; i++) {
      int ph = pth_client_poll(c[i], 5);
      uint32_t rf = 0, sf = 0; unsigned rr = 0; const char *op = NULL; const uint8_t *sp = NULL; size_t on = 0, sn = 0;
      if (pth_client_ls_state_req(c[i], &rf, &rr) && rr == PTH_LS_REQ_START) {
        pth_client_ls_upload_opts(c[i], NULL, 0);
        pth_client_ls_upload_state(c[i], 0, dummy_st, sizeof(dummy_st));
      }
      if (pth_client_ls_opts(c[i], &op, &on)) { (void)op; (void)on; }
      if (pth_client_ls_state(c[i], &sf, &sp, &sn) && sf == 0) pth_client_ls_state_ack(c[i], 0);
      if (ph == PTH_C_PLAYING) playing++;
    }
    if (playing == 3) break;
  }
  for (int i = 0; i < 3; i++) if (pth_client_phase(c[i]) != PTH_C_PLAYING) fail = 1;

  /* Run frames 0..9 with all 3 players active, then drop slot 2 and run frames 10..19 with neutral pads for slot 2. */
  uint8_t pad0[6] = { 0x11, 0x22, 0x33, 0x44, 0x55, 0x66 };
  uint8_t pad1[6] = { 0x77, 0x88, 0x99, 0xAA, 0xBB, 0xCC };
  uint8_t pad2[6] = { 0xDE, 0xAD, 0xBE, 0xEF, 0x12, 0x34 };
  uint8_t zpad[6] = { 0 };
  for (uint32_t f = 0; f < 10 && !fail; f++) {
    pth_client_ls_input(c[0], f + 2, pad0, 6);
    pth_client_ls_input(c[1], f + 2, pad1, 6);
    pth_client_ls_input(c[2], f + 2, pad2, 6);
    const uint8_t *mp = NULL; unsigned mnp = 0, mpb = 0;
    const double tlim = now_s() + 5.0;
    while (!pth_client_ls_inputs(c[0], f, &mp, &mnp, &mpb) && now_s() < tlim) {
      for (int i = 0; i < 3; i++) pth_client_poll(c[i], 2);
    }
    if (!mp || mnp != 3 || mpb != 6) { fail = 1; break; }
    if (f >= 2 && (memcmp(mp, pad0, 6) || memcmp(mp + 6, pad1, 6) || memcmp(mp + 12, pad2, 6))) fail = 1;
  }

  /* Slot 2 leaves: slots 0 and 1 must continue and see neutral (zero) pads for slot 2. */
  pth_client_free(c[2]);
  c[2] = NULL;
  for (uint32_t f = 10; f < 20 && !fail; f++) {
    pth_client_ls_input(c[0], f + 2, pad0, 6);
    pth_client_ls_input(c[1], f + 2, pad1, 6);
    const uint8_t *mp0 = NULL, *mp1 = NULL; unsigned n0 = 0, b0 = 0, n1 = 0, b1 = 0;
    const double tlim = now_s() + 5.0;
    while ((!pth_client_ls_inputs(c[0], f, &mp0, &n0, &b0) || !pth_client_ls_inputs(c[1], f, &mp1, &n1, &b1)) &&
           now_s() < tlim) {
      pth_client_poll(c[0], 2);
      pth_client_poll(c[1], 2);
    }
    if (!mp0 || !mp1 || n0 != 3 || b0 != 6) { fail = 1; break; }
    if (f >= 12 && (memcmp(mp0, pad0, 6) || memcmp(mp0 + 6, pad1, 6) || memcmp(mp0 + 12, zpad, 6))) {
      fprintf(stderr, "leave: expected neutral zero pad for dropped slot 2 at frame %u\n", f);
      fail = 1;
    }
  }

  /* Slot 0 leaves: session must end (slot 1 sees PTH_C_ENDED). */
  pth_client_free(c[0]);
  c[0] = NULL;
  if (drive_phase(c[1], PTH_C_ENDED, 5.0) != PTH_C_ENDED) {
    fprintf(stderr, "leave: slot 1 did not receive PTH_END when slot 0 left (phase=%d)\n", pth_client_phase(c[1]));
    fail = 1;
  }
  pth_client_free(c[1]);
  srv_stop(&s);

  /* Part 2: lockstep client joining a GBA (PTH_KIND_LINKED) room must be refused with PTH_R_SYSTEM. */
  struct srv sg;
  if (srv_start(&sg, PTH_KIND_LINKED, "gba", 4, 0.0, 48031, 48035, work_dir)) return 1;
  struct pth_client *cl = connect_ls_simple(&sg, "NesInGba", "nes", "FCEUmm 1.0", rom_sha, zero, 2);
  int phl = cl ? drive_phase(cl, PTH_C_READY, 10) : PTH_C_FAILED;
  if (phl != PTH_C_FAILED || pth_client_refuse_code(cl) != PTH_R_SYSTEM) {
    fprintf(stderr, "leave: lockstep client in GBA room ph=%d code=%u err='%s'\n",
            phl, cl ? pth_client_refuse_code(cl) : 0, cl ? pth_client_error(cl) : "null");
    fail = 1;
  }
  pth_client_free(cl);
  srv_stop(&sg);
  return fail;
}

static int test_localkey(const char *core_so, const char *rom_path, const uint8_t *rom, size_t rom_n,
                         const uint8_t rom_sha[32], const char *work_dir)
{
  int fail = 0;
  struct srv s;
  if (srv_start(&s, PTH_KIND_LOCKSTEP, "nes", 0, 60.0988, 48041, 48045, work_dir)) {
    fprintf(stderr, "lockstep_localkey: server failed to open\n");
    return 1;
  }
  uint8_t lsid[8] = { 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88 };
  uint8_t lkey[32];
  for (int i = 0; i < 32; i++) lkey[i] = (uint8_t)(0xA0 + i);
  uint8_t zsid[8] = { 0 }, zkey[32] = { 0 };

  if (pth_host_local_key(NULL, lsid, lkey) == 0 ||
      pth_host_local_key(s.h, NULL, lkey) == 0 ||
      pth_host_local_key(s.h, lsid, NULL) == 0 ||
      pth_host_local_key(s.h, zsid, lkey) == 0 ||
      pth_host_local_key(s.h, lsid, zkey) == 0) {
    fprintf(stderr, "lockstep_localkey: API accepted NULL or all-zero sid/key\n");
    fail = 1;
  }
  if (pth_host_local_key(s.h, lsid, lkey) != 0) {
    fprintf(stderr, "lockstep_localkey: pth_host_local_key failed\n");
    srv_stop(&s);
    return 1;
  }

  /* Verify static link-info server (pt_nl_open_static) publishes expected fields without leaking key in status. */
  {
    char nldir[600], err[200] = "", doc[1400] = "", st[768] = "";
    char sidhex[17], keyhex[65];
    pth_hex_encode(lsid, 8, sidhex);
    pth_hex_encode(lkey, 32, keyhex);
    snprintf(nldir, sizeof(nldir), "%s/nl_static", work_dir);
    struct pt_nl_static_cfg sc;
    memset(&sc, 0, sizeof(sc));
    sc.peer_ip = "127.0.0.1";
    sc.server_port = s.tcp_port;
    sc.role = "guest";
    sc.peer_kind = "android_host";
    sc.peer_name = "LockHost";
    sc.local_name = "Phone";
    sc.sid = lsid;
    sc.key = lkey;
    sc.sock_dir = nldir;
    sc.abstract = 0;
    struct pt_nl *nl = pt_nl_open_static(&sc, err, sizeof(err));
    if (!nl) {
      fprintf(stderr, "lockstep_localkey: pt_nl_open_static failed: %s\n", err);
      fail = 1;
    } else {
      pt_nl_link_info(nl, doc, sizeof(doc));
      pt_nl_status(nl, st, sizeof(st));
      if (!strstr(doc, "\"state\": \"connected\"") || !strstr(doc, "\"role\": \"guest\"") ||
          !strstr(doc, "\"peer_kind\": \"android_host\"") || !strstr(doc, "\"peer_ip\": \"127.0.0.1\"") ||
          !strstr(doc, "\"server_port\": 48045") || !strstr(doc, "\"peer_name\": \"LockHost\"") ||
          !strstr(doc, sidhex) || !strstr(doc, keyhex)) {
        fprintf(stderr, "lockstep_localkey: bad static link_info: %s\n", doc);
        fail = 1;
      }
      if (strstr(st, keyhex) || strstr(st, "session_key")) {
        fprintf(stderr, "lockstep_localkey: static status leaked session_key\n");
        fail = 1;
      }
      pt_nl_close(nl);
    }
  }

  /* A connection presenting the local key from a non-127.0.0.1 source address (127.0.0.2) must be refused. */
  {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd >= 0) {
      struct sockaddr_in src, dst;
      memset(&src, 0, sizeof(src));
      src.sin_family = AF_INET;
      src.sin_addr.s_addr = inet_addr("127.0.0.2");
      src.sin_port = 0;
      memset(&dst, 0, sizeof(dst));
      dst.sin_family = AF_INET;
      dst.sin_addr.s_addr = inet_addr("127.0.0.1");
      dst.sin_port = htons((uint16_t)s.tcp_port);
      if (bind(fd, (struct sockaddr *)&src, sizeof(src)) == 0 &&
          connect(fd, (struct sockaddr *)&dst, sizeof(dst)) == 0) {
        uint8_t pre[12];
        memcpy(pre, "PTH2", 4);
        memcpy(pre + 4, lsid, 8);
        if (send(fd, pre, sizeof(pre), MSG_NOSIGNAL) == (ssize_t)sizeof(pre)) {
          struct pollfd pf = { fd, POLLIN, 0 };
          uint8_t rep[32];
          int pr = poll(&pf, 1, 2000);
          ssize_t rr = pr > 0 ? recv(fd, rep, sizeof(rep), 0) : -1;
          if (pr <= 0 || rr > 0) {
            fprintf(stderr, "lockstep_localkey: non-127.0.0.1 peer was not closed (pr=%d rr=%zd)\n", pr, rr);
            fail = 1;
          }
        }
      }
      close(fd);
    }
  }

  /* Seat local-key client (from 127.0.0.1, no pairing) as P1 and normal paired client as P2; play 300 frames. */
  volatile int go1 = 0, all_done = 0;
  struct ls_client_arg ca[2];
  memset(ca, 0, sizeof(ca));
  for (unsigned i = 0; i < 2; i++) {
    ca[i].s = &s;
    ca[i].tidx = i;
    ca[i].core_so = core_so;
    ca[i].rom_path = rom_path;
    ca[i].work_dir = work_dir;
    ca[i].rom = rom;
    ca[i].rom_n = rom_n;
    memcpy(ca[i].rom_sha, rom_sha, 32);
    ca[i].pre_frames = i == 0 ? 25 : 5;
    ca[i].target_frames = 300;
    ca[i].corrupt_at = -1;
    ca[i].use_local_key = (i == 0);
    if (i == 0) {
      memcpy(ca[i].local_sid, lsid, 8);
      memcpy(ca[i].local_key, lkey, 32);
    }
    ca[i].go_connect = i == 1 ? &go1 : NULL;
    ca[i].all_done = &all_done;
  }
  pthread_t th[2];
  pthread_create(&th[0], NULL, ls_client_thread, &ca[0]);
  pthread_create(&th[1], NULL, ls_client_thread, &ca[1]);

  int ok_ready = wait_players(s.h, 1, 1, 15.0);
  go1 = 1;
  if (ok_ready) ok_ready = wait_players(s.h, 2, 1, 15.0);
  int mk_play = ev_mark(&s.el);
  if (ok_ready) pth_host_start_game(s.h);

  const double end = now_s() + 90.0;
  while (now_s() < end && !ca[0].failed && !ca[1].failed && !(ca[0].done_flag && ca[1].done_flag))
    msleep(10);
  msleep(100);
  struct pth_player_stats ps[4];
  int nps = pth_host_stats(s.h, ps, 4);
  unsigned srv_resyncs = 0;
  for (int i = 0; i < nps; i++) srv_resyncs += ps[i].resyncs;
  all_done = 1;
  pthread_join(th[0], NULL);
  pthread_join(th[1], NULL);
  int ev_resyncs = ev_count(&s.el, mk_play, PTH_EV_RESYNC, -1, NULL);

  /* Close room and verify pth_host_local_key refuses after room is closed. */
  pth_host_stop(s.h);
  pthread_join(s.th, NULL);
  if (pth_host_local_key(s.h, lsid, lkey) == 0) {
    fprintf(stderr, "lockstep_localkey: pth_host_local_key accepted after room closed\n");
    fail = 1;
  }
  pth_host_free(s.h);
  s.h = NULL;
  pthread_mutex_destroy(&s.el.mu);

  if (!ok_ready || ca[0].failed || ca[1].failed || !ca[0].done_flag || !ca[1].done_flag) {
    fprintf(stderr, "lockstep_localkey: run failed (ready=%d c0=%d:'%s' c1=%d:'%s')\n",
            ok_ready, ca[0].failed, ca[0].err, ca[1].failed, ca[1].err);
    fail = 1;
  }
  if (ca[0].slot != 0 || ca[1].slot != 1) {
    fprintf(stderr, "lockstep_localkey: unexpected slots (%u, %u)\n", ca[0].slot, ca[1].slot);
    fail = 1;
  }
  if (!ca[1].got_opts) {
    fprintf(stderr, "lockstep_localkey: slot 1 did not receive P1 core options\n");
    fail = 1;
  }
  if (ca[0].final_hash == 0 || ca[0].final_hash != ca[1].final_hash) {
    fprintf(stderr, "lockstep_localkey: final hash mismatch (%016llx vs %016llx)\n",
            (unsigned long long)ca[0].final_hash, (unsigned long long)ca[1].final_hash);
    fail = 1;
  }
  if (ca[0].final_ram_n == 0 || ca[0].final_ram_n != ca[1].final_ram_n ||
      memcmp(ca[0].final_ram, ca[1].final_ram, ca[0].final_ram_n) != 0) {
    fprintf(stderr, "lockstep_localkey: final NES RAM differs\n");
    fail = 1;
  }
  if (ca[0].final_ram_n >= 0x18 && (ca[0].final_ram[0x16] == 0 || ca[0].final_ram[0x17] == 0)) {
    fprintf(stderr, "lockstep_localkey: pads did not reach both ports (p1=%02x p2=%02x)\n",
            ca[0].final_ram[0x16], ca[0].final_ram[0x17]);
    fail = 1;
  }
  if (ca[0].nhashes < 5 || ca[0].nhashes != ca[1].nhashes) {
    fprintf(stderr, "lockstep_localkey: expected 5 hash points (got %u/%u)\n", ca[0].nhashes, ca[1].nhashes);
    fail = 1;
  } else {
    for (unsigned i = 0; i < ca[0].nhashes; i++) {
      if (ca[0].hash_f[i] != ca[1].hash_f[i] || ca[0].hash_v[i] != ca[1].hash_v[i]) {
        fprintf(stderr, "lockstep_localkey: hash point %u (frame %u) differed\n", i, ca[0].hash_f[i]);
        fail = 1;
      }
    }
  }
  if (srv_resyncs != 0 || ev_resyncs != 0) {
    fprintf(stderr, "lockstep_localkey: unexpected resyncs (stats=%u ev=%d)\n", srv_resyncs, ev_resyncs);
    fail = 1;
  }
  return fail;
}

static void make_gc_pad(unsigned slot, uint32_t f, uint8_t out[8])
{
  uint32_t x = (f * 2654435761u) ^ ((slot + 1u) * 0x9E3779B9u);
  x ^= x >> 13; x *= 0x2c1b3c6du; x ^= x >> 15;
  out[0] = (uint8_t)(x >> 24);
  out[1] = (uint8_t)(x >> 16);
  out[2] = (uint8_t)(x >> 8);
  out[3] = (uint8_t)x;
  out[4] = (uint8_t)((f + slot * 17u) & 0xFFu);
  out[5] = (uint8_t)((f * 3u + slot * 31u) & 0xFFu);
  out[6] = (uint8_t)((f * 5u + slot * 7u) & 0xFFu);
  out[7] = (uint8_t)((0x80u ^ (f + slot)) & 0xFFu);
}

static int test_generic(const uint8_t rom_sha[32], const char *work_dir)
{
  int fail = 0;
  uint8_t zero[32] = { 0 };
  struct srv s;
  if (srv_start_ex(&s, PTH_KIND_LOCKSTEP, NULL, 0, 60.0, 1, 48051, 48055, work_dir)) {
    fprintf(stderr, "lockstep_generic: server failed to open\n");
    return 1;
  }

  char rsys[32] = "sentinel";
  if (pth_host_room_sys(s.h, rsys, sizeof(rsys)) != 0 || rsys[0] != 0) {
    fprintf(stderr, "lockstep_generic: expected empty room_sys before join, got '%s'\n", rsys);
    fail = 1;
  }

  struct pth_client *c[4] = { 0 };
  c[0] = connect_ls_simple(&s, "MeleeP1", "melee", "melee-native 1.0", rom_sha, zero, 8);
  if (!c[0] || drive_phase(c[0], PTH_C_READY, 10) != PTH_C_READY || pth_client_slot(c[0]) != 0 ||
      !wait_players(s.h, 1, 1, 5.0)) {
    fprintf(stderr, "lockstep_generic: P1 failed to seat (err='%s')\n", c[0] ? pth_client_error(c[0]) : "null");
    fail = 1;
  }
  if (pth_host_room_sys(s.h, rsys, sizeof(rsys)) <= 0 || strcmp(rsys, "melee") != 0) {
    fprintf(stderr, "lockstep_generic: expected room_sys 'melee', got '%s'\n", rsys);
    fail = 1;
  }

  /* Different system ("nes") must be refused with PTH_R_SYSTEM */
  {
    int mk = ev_mark(&s.el);
    struct pth_client *c_nes = connect_ls_simple(&s, "NesWrong", "nes", "FCEUmm 1.0", rom_sha, zero, 2);
    int ph = c_nes ? drive_phase(c_nes, PTH_C_READY, 10) : PTH_C_FAILED;
    if (!c_nes || ph != PTH_C_FAILED || pth_client_refuse_code(c_nes) != PTH_R_SYSTEM ||
        !strstr(pth_client_error(c_nes), "melee") ||
        ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_SYSTEM, "melee", 5.0) < 1) {
      fprintf(stderr, "lockstep_generic: nes client ph=%d code=%u err='%s'\n",
              ph, c_nes ? pth_client_refuse_code(c_nes) : 0, c_nes ? pth_client_error(c_nes) : "null");
      fail = 1;
    }
    pth_client_free(c_nes);
  }

  /* Differing pad_bytes (6 vs P1's 8) and >16 pad_bytes must be refused */
  {
    struct pth_client *cp = connect_ls_simple(&s, "BadPad6", "melee", "melee-native 1.0", rom_sha, zero, 6);
    int ph = cp ? drive_phase(cp, PTH_C_READY, 10) : PTH_C_FAILED;
    if (!cp || ph != PTH_C_FAILED || pth_client_refuse_code(cp) != PTH_R_CORE_MISMATCH) {
      fprintf(stderr, "lockstep_generic: diff pad_bytes ph=%d code=%u err='%s'\n",
              ph, cp ? pth_client_refuse_code(cp) : 0, cp ? pth_client_error(cp) : "null");
      fail = 1;
    }
    pth_client_free(cp);

    struct pth_client *cb = connect_ls_simple(&s, "BadPad17", "melee", "melee-native 1.0", rom_sha, zero, 17);
    int phb = cb ? drive_phase(cb, PTH_C_READY, 10) : PTH_C_FAILED;
    if (!cb || phb != PTH_C_FAILED || pth_client_refuse_code(cb) != PTH_R_VERSION) {
      fprintf(stderr, "lockstep_generic: pad_bytes 17 ph=%d code=%u err='%s'\n",
              phb, cb ? pth_client_refuse_code(cb) : 0, cb ? pth_client_error(cb) : "null");
      fail = 1;
    }
    pth_client_free(cb);
  }

  /* Seat P2 before P1 uploads the generic options/seed blob, then seat P3 and P4 after,
   * verifying both already-seated broadcast and on-join delivery strictly before START. */
  c[1] = connect_ls_simple(&s, "MeleeP2", "melee", "melee-native 1.0", rom_sha, zero, 8);
  if (!c[1] || drive_phase(c[1], PTH_C_READY, 10) != PTH_C_READY || pth_client_slot(c[1]) != 1) {
    fprintf(stderr, "lockstep_generic: P2 failed to seat (err='%s')\n", c[1] ? pth_client_error(c[1]) : "null");
    fail = 1;
  }

  static const uint8_t opts_blob[] = {
    's', 'e', 'e', 'd', '=', 0xDE, 0xAD, 0xBE, 0xEF, 0x00,
    's', 'a', 'v', 'e', '=', 0x01, 0x02, 0x03, 0x04, '!'
  };
  if (c[0] && pth_client_ls_upload_opts(c[0], opts_blob, sizeof(opts_blob)) != 0) {
    fprintf(stderr, "lockstep_generic: P1 options blob upload failed\n");
    fail = 1;
  }
  int got_opts[4] = { 0, 0, 0, 0 };
  {
    const double oend = now_s() + 5.0;
    while (!got_opts[1] && now_s() < oend && c[0] && c[1]) {
      pth_client_poll(c[0], 5);
      pth_client_poll(c[1], 5);
      const char *op = NULL; size_t on = 0;
      if (pth_client_ls_opts(c[1], &op, &on)) {
        if (on == sizeof(opts_blob) && memcmp(op, opts_blob, sizeof(opts_blob)) == 0) got_opts[1] = 1;
        else { fprintf(stderr, "lockstep_generic: P2 got corrupted opts blob (len=%zu)\n", on); fail = 1; break; }
      }
    }
  }

  for (int i = 2; i < 4; i++) {
    char nm[16];
    snprintf(nm, sizeof(nm), "MeleeP%d", i + 1);
    c[i] = connect_ls_simple(&s, nm, "melee", "melee-native 1.0", rom_sha, zero, 8);
    if (!c[i] || drive_phase(c[i], PTH_C_READY, 10) != PTH_C_READY || pth_client_slot(c[i]) != i) {
      fprintf(stderr, "lockstep_generic: P%d failed to seat (slot=%d err='%s')\n",
              i + 1, c[i] ? pth_client_slot(c[i]) : -1, c[i] ? pth_client_error(c[i]) : "null");
      fail = 1;
    }
  }
  if (!wait_players(s.h, 4, 1, 5.0)) {
    fprintf(stderr, "lockstep_generic: server did not report 4 ready players\n");
    fail = 1;
  }

  /* Verify P2, P3, P4 all received P1's options blob BEFORE START while still in PTH_C_READY */
  {
    const double oend = now_s() + 5.0;
    while (!(got_opts[1] && got_opts[2] && got_opts[3]) && now_s() < oend) {
      for (int i = 0; i < 4; i++) if (c[i]) pth_client_poll(c[i], 5);
      for (int i = 1; i < 4; i++) {
        if (!c[i] || got_opts[i]) continue;
        const char *op = NULL; size_t on = 0;
        if (pth_client_ls_opts(c[i], &op, &on)) {
          if (on == sizeof(opts_blob) && memcmp(op, opts_blob, sizeof(opts_blob)) == 0) got_opts[i] = 1;
          else { fprintf(stderr, "lockstep_generic: P%d got corrupted opts blob (len=%zu)\n", i + 1, on); fail = 1; }
        }
      }
    }
    for (int i = 1; i < 4; i++) {
      if (!got_opts[i]) {
        fprintf(stderr, "lockstep_generic: P%d did not receive P1 options blob before START\n", i + 1);
        fail = 1;
      }
      if (c[i] && pth_client_phase(c[i]) != PTH_C_READY) {
        fprintf(stderr, "lockstep_generic: P%d not in PTH_C_READY before START (phase=%d)\n", i + 1, pth_client_phase(c[i]));
        fail = 1;
      }
    }
  }

  /* 5th player must be refused (room full, cap 4) */
  {
    int mk = ev_mark(&s.el);
    struct pth_client *c5 = connect_ls_simple(&s, "MeleeP5", "melee", "melee-native 1.0", rom_sha, zero, 8);
    int ph5 = c5 ? drive_phase(c5, PTH_C_READY, 10) : PTH_C_FAILED;
    if (!c5 || ph5 != PTH_C_FAILED || pth_client_refuse_code(c5) != PTH_R_FULL ||
        !strstr(pth_client_error(c5), "room full: melee supports up to 4 players") ||
        ev_wait(&s.el, mk, PTH_EV_REFUSED, PTH_R_FULL, "melee supports up to 4 players", 5.0) < 1) {
      fprintf(stderr, "lockstep_generic: 5th joiner ph=%d code=%u err='%s'\n",
              ph5, c5 ? pth_client_refuse_code(c5) : 0, c5 ? pth_client_error(c5) : "null");
      fail = 1;
    }
    pth_client_free(c5);
  }

  /* Let PTU1 UDP side channel register before starting */
  {
    const double uend = now_s() + 3.0;
    while (ev_count(&s.el, 0, PTH_EV_LOG, -1, "UDP side channel up") < 4 && now_s() < uend) {
      for (int i = 0; i < 4; i++) if (c[i]) pth_client_poll(c[i], 5);
    }
  }

  /* Start game: no PTH_LS_STATE_REQ and no savestate upload */
  int mk_play = ev_mark(&s.el);
  pth_host_start_game(s.h);
  {
    const double send_end = now_s() + 10.0;
    while (now_s() < send_end) {
      int playing = 0;
      for (int i = 0; i < 4; i++) {
        if (!c[i]) continue;
        int ph = pth_client_poll(c[i], 5);
        uint32_t rf = 0, sf = 0; unsigned rr = 0; const uint8_t *sp = NULL; size_t sn = 0;
        if (pth_client_ls_state_req(c[i], &rf, &rr)) {
          fprintf(stderr, "lockstep_generic: unexpected PTH_LS_STATE_REQ on slot %d (reason=%u)\n", i, rr);
          fail = 1;
        }
        if (pth_client_ls_state(c[i], &sf, &sp, &sn)) {
          fprintf(stderr, "lockstep_generic: unexpected PTH_LS_STATE on slot %d (frame=%u)\n", i, sf);
          fail = 1;
        }
        if (ph == PTH_C_PLAYING) playing++;
      }
      if (playing == 4) break;
    }
    for (int i = 0; i < 4; i++) {
      if (!c[i] || pth_client_phase(c[i]) != PTH_C_PLAYING) {
        fprintf(stderr, "lockstep_generic: slot %d did not enter PTH_C_PLAYING (phase=%d)\n",
                i, c[i] ? pth_client_phase(c[i]) : -1);
        fail = 1;
      } else {
        unsigned players = 0, slot = 99, delay = 0, K = 0, pb = 0, fps_x100 = 0, amask = 0;
        pth_client_start_info(c[i], &players, &slot, &delay, &K);
        pth_client_ls_start_info(c[i], &pb, &fps_x100, &amask);
        if (players != 4 || slot != (unsigned)i || pb != 8 || amask != 0x0Fu) {
          fprintf(stderr, "lockstep_generic: bad start info slot %d (p=%u s=%u pb=%u mask=0x%x)\n",
                  i, players, slot, pb, amask);
          fail = 1;
        }
      }
    }
  }

  /* Play 300 frames with 8-byte pads; inject a hash mismatch on slot 2 at frame 119 */
  const uint8_t zero_frame[4 * 8] = { 0 };
  for (uint32_t f = 0; f < 300 && !fail; f++) {
    for (int i = 0; i < 4; i++) {
      unsigned d = pth_client_delay_at(c[i], f);
      for (uint32_t ff = pth_client_next_input(c[i]); ff <= f + d; ff++) {
        uint8_t pad[8];
        make_gc_pad((unsigned)i, ff, pad);
        pth_client_ls_input(c[i], ff, pad, 8);
      }
    }
    const uint8_t *mp[4] = { 0 };
    unsigned mnp[4] = { 0 }, mpb[4] = { 0 };
    const double tlim = now_s() + 5.0;
    for (;;) {
      int got = 0;
      for (int i = 0; i < 4; i++) {
        if (pth_client_ls_inputs(c[i], f, &mp[i], &mnp[i], &mpb[i])) got++;
      }
      if (got == 4 || now_s() >= tlim) break;
      for (int i = 0; i < 4; i++) pth_client_poll(c[i], 2);
    }
    for (int i = 0; i < 4; i++) {
      uint32_t rf = 0, sf = 0; unsigned rr = 0; const uint8_t *sp = NULL; size_t sn = 0;
      if (pth_client_ls_state_req(c[i], &rf, &rr)) {
        fprintf(stderr, "lockstep_generic: unexpected mid-game STATE_REQ on slot %d at frame %u\n", i, f);
        fail = 1;
      }
      if (pth_client_ls_state(c[i], &sf, &sp, &sn)) {
        fprintf(stderr, "lockstep_generic: unexpected mid-game STATE on slot %d at frame %u\n", i, f);
        fail = 1;
      }
      if (!mp[i] || mnp[i] != 4 || mpb[i] != 8) {
        fprintf(stderr, "lockstep_generic: missing merged inputs on slot %d at frame %u\n", i, f);
        fail = 1;
        break;
      }
      if (i > 0 && memcmp(mp[i], mp[0], 4 * 8) != 0) {
        fprintf(stderr, "lockstep_generic: merged inputs differ on slot %d at frame %u\n", i, f);
        fail = 1;
        break;
      }
    }
    if (!fail) {
      if (f < 2) {
        if (memcmp(mp[0], zero_frame, sizeof(zero_frame)) != 0) {
          fprintf(stderr, "lockstep_generic: expected zero delay frame %u\n", f);
          fail = 1;
        }
      } else {
        for (unsigned sl = 0; sl < 4; sl++) {
          uint8_t exp[8];
          make_gc_pad(sl, f, exp);
          if (memcmp(mp[0] + sl * 8, exp, 8) != 0) {
            fprintf(stderr, "lockstep_generic: wrong pad bytes for slot %u at frame %u\n", sl, f);
            fail = 1;
            break;
          }
        }
      }
    }
    if (!fail && (f + 1) % 60 == 0) {
      uint64_t hv = 0x1122334400000000ULL | (uint64_t)f;
      for (int i = 0; i < 4; i++) {
        uint64_t hsend = (f == 119 && i == 2) ? (hv ^ 0x55AA55AA55AA55AAULL) : hv;
        pth_client_hash(c[i], f, hsend);
      }
    }
  }

  /* Flush final hashes and verify hash mismatch was reported without triggering any resync */
  {
    const double hend = now_s() + 5.0;
    unsigned told = 0; /* players that received the PTH_N_DESYNC notice */
    while (now_s() < hend) {
      for (int i = 0; i < 4; i++) if (c[i]) {
        pth_client_poll(c[i], 5);
        char nt[128];
        if (pth_client_notice(c[i], nt, sizeof nt) == PTH_N_DESYNC && strstr(nt, "119")) told |= 1u << i;
      }
      if (ev_count(&s.el, mk_play, PTH_EV_LOG, -1, "hash mismatch at frame 119") >= 1 &&
          ev_count(&s.el, mk_play, PTH_EV_NOTICE, PTH_N_DESYNC, "119") >= 1 && told == 0xF)
        break;
    }
    if (told != 0xF) {
      fprintf(stderr, "lockstep_generic: desync notice reached players mask %x, expected f\n", told);
      fail = 1;
    }
    for (int i = 0; i < 4; i++) {
      if (!c[i]) continue;
      uint32_t rf = 0, sf = 0; unsigned rr = 0; const uint8_t *sp = NULL; size_t sn = 0;
      if (pth_client_ls_state_req(c[i], &rf, &rr) || pth_client_ls_state(c[i], &sf, &sp, &sn)) {
        fprintf(stderr, "lockstep_generic: hash mismatch triggered resync state traffic on slot %d\n", i);
        fail = 1;
      }
      if (pth_client_phase(c[i]) != PTH_C_PLAYING) {
        fprintf(stderr, "lockstep_generic: slot %d left PLAYING unexpectedly (phase=%d)\n", i, pth_client_phase(c[i]));
        fail = 1;
      }
    }
    struct pth_player_stats ps[4];
    int nps = pth_host_stats(s.h, ps, 4);
    if (nps != 4) {
      fprintf(stderr, "lockstep_generic: expected 4 players in stats, got %d\n", nps);
      fail = 1;
    }
    for (int i = 0; i < nps; i++) {
      if (ps[i].frame < 300 || ps[i].resyncs != 0) {
        fprintf(stderr, "lockstep_generic: bad stats slot %d (frame=%u resyncs=%u)\n",
                ps[i].slot, ps[i].frame, ps[i].resyncs);
        fail = 1;
      }
    }
    if (ev_count(&s.el, mk_play, PTH_EV_LOG, -1, "hash mismatch at frame 119") < 1 ||
        ev_count(&s.el, mk_play, PTH_EV_NOTICE, PTH_N_DESYNC, "119") < 1) {
      fprintf(stderr, "lockstep_generic: hash mismatch at frame 119 was not logged/emitted\n");
      fail = 1;
    }
    if (ev_count(&s.el, mk_play, PTH_EV_RESYNC, -1, NULL) != 0) {
      fprintf(stderr, "lockstep_generic: hash mismatch triggered PTH_EV_RESYNC\n");
      fail = 1;
    }
    if (ev_count(&s.el, mk_play, PTH_EV_ENDED, -1, NULL) != 0) {
      fprintf(stderr, "lockstep_generic: game ended unexpectedly on hash mismatch\n");
      fail = 1;
    }
    if (ev_count(&s.el, 0, PTH_EV_LOG, -1, "UDP side channel up") < 4) {
      fprintf(stderr, "lockstep_generic: UDP side channel not up on all 4 clients\n");
      fail = 1;
    }
  }

  for (int i = 0; i < 4; i++) pth_client_free(c[i]);
  /* Once all players disconnect, generic room must reset its detected system id back to empty */
  {
    const double cend = now_s() + 3.0;
    while (now_s() < cend && pth_host_room_sys(s.h, rsys, sizeof(rsys)) != 0) msleep(10);
    if (rsys[0] != 0) {
      fprintf(stderr, "lockstep_generic: room_sys did not reset after empty (still '%s')\n", rsys);
      fail = 1;
    }
  }
  srv_stop(&s);

  /* Also verify cfg.sys_id = "any" and pad_bytes = 16 (max supported pad size) */
  struct srv s2;
  if (srv_start_ex(&s2, PTH_KIND_LOCKSTEP, "any", 4, 60.0, 1, 48061, 48065, work_dir)) {
    fprintf(stderr, "lockstep_generic: 'any' server failed to open\n");
    return 1;
  }
  struct pth_client *ca = connect_ls_simple(&s2, "Pad16P1", "pad16", "native16 1.0", rom_sha, zero, 16);
  if (!ca || drive_phase(ca, PTH_C_READY, 10) != PTH_C_READY || !wait_players(s2.h, 1, 1, 5.0)) {
    fprintf(stderr, "lockstep_generic: pad_bytes=16 client failed (err='%s')\n", ca ? pth_client_error(ca) : "null");
    fail = 1;
  }
  if (pth_host_room_sys(s2.h, rsys, sizeof(rsys)) <= 0 || strcmp(rsys, "pad16") != 0) {
    fprintf(stderr, "lockstep_generic: 'any' room expected 'pad16', got '%s'\n", rsys);
    fail = 1;
  }
  struct pth_client *cb = connect_ls_simple(&s2, "OtherSys", "nes", "FCEUmm 1.0", rom_sha, zero, 2);
  int phb = cb ? drive_phase(cb, PTH_C_READY, 10) : PTH_C_FAILED;
  if (!cb || phb != PTH_C_FAILED || pth_client_refuse_code(cb) != PTH_R_SYSTEM) {
    fprintf(stderr, "lockstep_generic: 'any' room did not refuse 'nes' (ph=%d code=%u)\n",
            phb, cb ? pth_client_refuse_code(cb) : 0);
    fail = 1;
  }
  pth_client_free(cb);
  pth_client_free(ca);
  srv_stop(&s2);
  return fail;
}

int main(int argc, char **argv)
{
  if (argc < 4) {
    fprintf(stderr, "usage: room_lockstep <fceumm_libretro.so> <lock_test.nes> <work_dir>\n");
    return 2;
  }
  const char *core_so = argv[1], *rom_path = argv[2], *work_dir = argv[3];
  mkdir(work_dir, 0700);
  size_t rom_n = 0;
  uint8_t *rom = slurp(rom_path, &rom_n);
  if (!rom || !rom_n) {
    fprintf(stderr, "cannot read ROM %s\n", rom_path);
    return 2;
  }
  uint8_t rom_sha[32];
  pth_sha256(rom, rom_n, rom_sha);

  int any_fail = 0, f;

  /* a) 2 players, 600 frames */
  f = run_nes_2p("lockstep_2p", 47961, 47965, core_so, rom_path, rom, rom_n, rom_sha, work_dir, -1, 0);
  printf("RESULT lockstep_2p=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* b) 3rd NES joiner refused with room-full reason */
  f = test_nes_full(rom_sha, work_dir);
  printf("RESULT lockstep_nes_full=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* c) different ROM sha (+ core/bios/system/add_local) refused */
  f = test_rom_mismatch(rom_sha, work_dir);
  printf("RESULT lockstep_rom_mismatch=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* d) PTH_TEST_UDP_LOSS=20 (UDP-only inputs & merged broadcasts), 2 players 600 frames */
  setenv("PTH_TEST_UDP_LOSS", "20", 1);
  setenv("PTH_TEST_NO_TCP_INPUT", "1", 1);
  setenv("PTH_TEST_NO_TCP_TRANSCRIPT", "1", 1);
  f = run_nes_2p("lockstep_udp_loss", 47991, 47995, core_so, rom_path, rom, rom_n, rom_sha, work_dir, -1, 1);
  unsetenv("PTH_TEST_UDP_LOSS");
  unsetenv("PTH_TEST_NO_TCP_INPUT");
  unsetenv("PTH_TEST_NO_TCP_TRANSCRIPT");
  printf("RESULT lockstep_udp_loss=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* e) deliberate RAM corruption in slot 1 at frame 200 -> detected and resynced */
  f = run_nes_2p("lockstep_resync", 48001, 48005, core_so, rom_path, rom, rom_n, rom_sha, work_dir, 200, 0);
  printf("RESULT lockstep_resync=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* f) 4-player cap check with sys_id "n64" (no core): seat 4, refuse 5th */
  f = test_n64_cap(rom_sha, work_dir);
  printf("RESULT lockstep_n64_cap=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* g) slot leave behavior (non-slot-0 neutral pads & continue; slot-0 ends) + lockstep-in-GBA refusal */
  f = test_leave_and_gba_refuse(rom_sha, work_dir);
  printf("RESULT lockstep_leave=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* h) local key (127.0.0.1 auth + 300 frames with paired client; non-127.0.0.1 / zero key / closed room refused) */
  f = test_localkey(core_so, rom_path, rom, rom_n, rom_sha, work_dir);
  printf("RESULT lockstep_localkey=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  /* i) generic open lockstep room (sys_id NULL/"any", no_resync, cap 4, pad_bytes 8 & 16, opts blob, no-resync hash mismatch) */
  f = test_generic(rom_sha, work_dir);
  printf("RESULT lockstep_generic=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  free(rom);
  return any_fail ? 1 : 0;
}
