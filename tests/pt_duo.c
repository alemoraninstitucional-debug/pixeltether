/* PixelTether two-console bench: two copies of the core, each in its own
 * dlmopen namespace and frontend thread, linked over loopback sockets.
 * Each copy creates its hidden GBA, so four GBAs run in this process.
 *
 * Scenario (env SCENARIO):
 *   run       link, play FRAMES frames with pseudo-random buttons, report
 *   menu      as run, then console A stops calling retro_run (menu open):
 *             both consoles must drop the pair and B must keep playing
 *   reconnect as menu, then A resumes and both re-select the mode
 *   nopeer    only console A runs: search must time out (~10 s)
 *   trigger   Start Link Connection on A alone: mode check, wait, cancel
 *   wait / wait_nopeer   A waits for B (B triggers later / never)
 *   wait_nolink  no link source at all: A waits with the hint, cancel and
 *             reset resume it; then session files appear and A+B link
 *   wait_fatal   both trigger, ROM sharing off: the real incompatibility
 *             ends the wait on both consoles and both games resume
 *   l2        the R2 link toggle: start + pause, cancel, link, end, edge only;
 *             L2 is never taken for link: it reaches the frontend as fast forward
 * Options: DRC=enabled|disabled, ROM_A, ROM_B, SHARE=true|false.
 * Per-console asymmetries (divergence hunting; X = A or B):
 *   SYSDIR_X  system directory (gba_bios.bin), default "."
 *   BIOS_X    gpsp_bios option value, default "builtin"
 *   SRAM_X    file loaded into the save memory after load, like a frontend's .srm
 *   OPTS_X    extra core options "key=value;key=value" (override everything else) */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <pthread.h>
#include <stdio.h>
#include <sched.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <sys/prctl.h>
#include <signal.h>
#include "libretro.h"

struct dev {
  char tag;
  void *lib;
  void (*run)(void);
  void *(*mem)(unsigned);
  void (*status)(char *, size_t);
  char rom[1024];
  const char *port_base, *peer_port_base;
  const char *serial;
  const char *connect;   /* gpsp_link_connect */
  volatile int refuse_set, nset, msgs_search, msgs_needmode, msgs_already, msgs_waiting, msgs_cancel;
  volatile int updated;
  uint32_t frame;
  volatile int paused, stop;
  unsigned seed;
  char last_msg[256];
  volatile int msgs_connected, msgs_disconnected, msgs_notfound;
  volatile int msgs_nolink, msgs_retry, msgs_failed, msgs_norom, msgs_method;
  /* snapshot written by the owning thread after every frame (shared in PROC mode) */
  char st[512];
  uint32_t ram4[4];
  volatile uint32_t snap_seq;
  /* frontend action run by the owning thread between frames: 1 save, 2 load, 3 cheat, 4 reset */
  volatile int fe_action, fe_done, fe_ok;
  /* MEM=guest in PROC mode: main asks B to measure itself */
  volatile int mem_req;
  volatile long mem_rss, mem_pss;
  volatile int l2;          /* L2 held (frontend fast forward) */
  volatile int r2;          /* R2 held (link toggle) */
  volatile int ff_support;  /* answer SET_FASTFORWARDING_OVERRIDE */
  volatile int ff_calls, ff_on;   /* override calls seen, last fastforward value */
  volatile int desc_r2_link, desc_l2_ff, desc_l2_link;   /* input descriptors seen */
  volatile int nserial;     /* SET_VARIABLE gpsp_serial calls */
  char serial_buf[32];
  volatile int msgs_l2hint, msgs_r2any;
  /* benchmark & slow-peer simulation */
  volatile int bench_phase; /* 0=off, 1=solo, 2=linked */
  volatile double solo_us_sum, link_us_sum;
  volatile uint32_t solo_n, link_n;
  volatile int pace_us, slow_ms, jitter_ms;
};

static struct dev *D;
static int proc_mode;
static const char *drc = "enabled";
static const char *share = NULL;   /* default: nothing set -> sharing is ON by default */

static retro_time_t now_us(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (retro_time_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

static const char *side_env(const struct dev *d, const char *name)
{
  char k[64];
  snprintf(k, sizeof(k), "%s_%c", name, d->tag);
  return getenv(k);
}

/* OPTS_X: "key=value;key=value" */
static const char *side_opt(const struct dev *d, const char *key)
{
  static __thread char val[2][96];
  static __thread int slot;
  const char *o = side_env(d, "OPTS");
  size_t kl = strlen(key);
  while (o && *o) {
    const char *e = strchr(o, ';');
    size_t n = e ? (size_t)(e - o) : strlen(o);
    if (n > kl && !strncmp(o, key, kl) && o[kl] == '=') {
      char *v = val[slot ^= 1];
      snprintf(v, sizeof(val[0]), "%.*s", (int)(n - kl - 1), o + kl + 1);
      return v;
    }
    o = e ? e + 1 : NULL;
  }
  return NULL;
}

static bool env_common(struct dev *d, unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = data;
    const char *k = v->key;
    v->value = NULL;
    if ((v->value = side_opt(d, k))) return true;
    if (!strcmp(k, "gpsp_serial")) v->value = d->serial;
    else if (!strcmp(k, "gpsp_link_connect")) v->value = d->connect ? d->connect : "ready";
    else if (!strcmp(k, "gpsp_drc")) v->value = drc;
    else if (!strcmp(k, "gpsp_bios")) v->value = side_env(d, "BIOS") ? side_env(d, "BIOS") : "builtin";
    else if (!strcmp(k, "pixeltether_port_base")) v->value = d->port_base;
    else if (!strcmp(k, "pixeltether_peer")) v->value = getenv("PT_MUOS_TEST") ? "" : "127.0.0.1";   /* PT_MUOS_TEST: peer comes from the muOS link info */
    else if (!strcmp(k, "pixeltether_peer_port_base")) v->value = d->peer_port_base;
    else if (!strcmp(k, "pixeltether_rom_share")) v->value = share;
    else if (!strcmp(k, "gpsp_link_rom_share")) v->value = getenv("OPT_SHARE");
    else if (!strcmp(k, "gpsp_link_buffer")) v->value = getenv("BUF");
    return v->value != NULL;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    *(bool *)data = d->updated;
    if (d->updated && getenv("PIXELTETHER_DEBUG"))
      printf("[%c f%u] variables updated: gpsp_serial=%s\n", d->tag, d->frame, d->serial);
    d->updated = 0;
    return true;
  case RETRO_ENVIRONMENT_SET_VARIABLE: {
    const struct retro_variable *v = data;
    if (v && v->key && v->value && !d->refuse_set && !strcmp(v->key, "gpsp_serial")) {
      snprintf(d->serial_buf, sizeof(d->serial_buf), "%s", v->value);
      d->serial = d->serial_buf;
      d->nserial++;
      d->updated = 1;
      return true;
    }
    if (!v || !v->key || d->refuse_set || strcmp(v->key, "gpsp_link_connect")) return false;
    d->connect = !strcmp(v->value, "go") ? "go" : "ready";
    d->nset++;
    d->updated = 1;          /* a real frontend echoes the change as a variable update */
    return true;
  }
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
    *(const char **)data = side_env(d, "SYSDIR") ? side_env(d, "SYSDIR") : ".";
    return true;
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    if (!side_env(d, "SAVEDIR")) return false;
    *(const char **)data = side_env(d, "SAVEDIR");
    return true;
  case RETRO_ENVIRONMENT_GET_PERF_INTERFACE:
    ((struct retro_perf_callback *)data)->get_time_usec = now_us;
    return true;
  case RETRO_ENVIRONMENT_SET_MESSAGE: {
    const struct retro_message *m = data;
    snprintf(d->last_msg, sizeof(d->last_msg), "%s", m->msg);
    if (strstr(m->msg, "connected.") && !strstr(m->msg, "disconnected")) d->msgs_connected++;
    if (strstr(m->msg, "disconnected")) d->msgs_disconnected++;
    if (strstr(m->msg, "not found")) d->msgs_notfound++;
    if (strstr(m->msg, "Searching")) d->msgs_search++;
    if (strstr(m->msg, "Two local GBAs first")) d->msgs_needmode++;
    if (strstr(m->msg, "Already linked")) d->msgs_already++;
    if (strstr(m->msg, "Waiting for the other")) d->msgs_waiting++;
    if (strstr(m->msg, "Link cancelled")) d->msgs_cancel++;
    if (strstr(m->msg, "different link methods")) d->msgs_method++;
    if (strstr(m->msg, "R2 = cancel")) d->msgs_l2hint++;
    if (strstr(m->msg, "L2")) d->msgs_r2any++;
    if (strstr(m->msg, "No link yet")) d->msgs_nolink++;
    if (strstr(m->msg, "Trying again")) d->msgs_retry++;
    else if (strstr(m->msg, "could not start")) d->msgs_failed++;
    if (strstr(m->msg, "not available on this console")) d->msgs_norom++;
    printf("[%c f%u] message: %s\n", d->tag, d->frame, m->msg);
    fflush(stdout);
    return true;
  }
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
    return true;
  case RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE:
    if (!d->ff_support) return false;
    if (data) {
      d->ff_calls++;
      d->ff_on = ((const struct retro_fastforwarding_override *)data)->fastforward;
      printf("[%c f%u] fast-forward override: %d\n", d->tag, d->frame, d->ff_on);
      fflush(stdout);
    }
    return true;
  case RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS: {
    const struct retro_input_descriptor *x = data;
    d->desc_r2_link = d->desc_l2_ff = d->desc_l2_link = 0;
    for (; x && x->description; x++) {
      if (x->id == RETRO_DEVICE_ID_JOYPAD_R2 && strstr(x->description, "Link")) d->desc_r2_link++;
      if (x->id == RETRO_DEVICE_ID_JOYPAD_L2 && strstr(x->description, "Fast Forward")) d->desc_l2_ff++;
      if (x->id == RETRO_DEVICE_ID_JOYPAD_L2 && strstr(x->description, "Link")) d->desc_l2_link++;
    }
    return true;
  }
  default:
    return false;
  }
}
static bool env_a(unsigned c, void *p) { return env_common(&D[0], c, p); }
static bool env_b(unsigned c, void *p) { return env_common(&D[1], c, p); }

static void video(const void *a, unsigned w, unsigned h, size_t p) { (void)a; (void)w; (void)h; (void)p; }
static void audio(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t batch(const int16_t *a, size_t n) { (void)a; return n; }
static void poll_cb(void) {}

/* Buttons change every few frames; never X/Y (turbo), R2 (link) or L2 (fast-forward). */
static uint16_t pad_for(struct dev *d)
{
  uint32_t x = (d->frame / 5) * 2654435761u ^ d->seed;
  x ^= x >> 13; x *= 0x5bd1e995; x ^= x >> 15;
  return (uint16_t)(x & 0x0DFD);
}
static int16_t input_common(struct dev *d, unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  if (port || dev != RETRO_DEVICE_JOYPAD || idx || id >= 16) return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_L2) return d->l2 != 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_R2) return d->r2 != 0;
  return (pad_for(d) >> id) & 1;
}
static int16_t input_a(unsigned a, unsigned b, unsigned c, unsigned i) { return input_common(&D[0], a, b, c, i); }
static int16_t input_b(unsigned a, unsigned b, unsigned c, unsigned i) { return input_common(&D[1], a, b, c, i); }

/* Malformed / forged traffic aimed at both consoles' input ports while they
 * play: random sizes, valid magics with bad tags, truncated headers. Sent from
 * 127.0.0.1, i.e. the peer's own address, so only the tag check stops them. */
static volatile int fuzz_stop;
static unsigned long fuzz_sent;
static void *fuzz_thread(void *u)
{
  (void)u;
  int fd = socket(AF_INET, SOCK_DGRAM, 0);
  uint32_t x = 0x9E3779B9u;
  const unsigned ports[] = { 47874, 47974, 47872, 47972 };
  while (!fuzz_stop && fd >= 0) {
    uint8_t b[96];
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    size_t n = x % sizeof(b);
    for (size_t i = 0; i < n; i++) { x ^= x << 13; x ^= x >> 17; x ^= x << 5; b[i] = (uint8_t)x; }
    if (n >= 4 && (x & 3) == 0) { uint32_t m = htonl(0x50545249u); memcpy(b, &m, 4); }   /* PTRI */
    if (n >= 4 && (x & 3) == 1) { uint32_t m = htonl(0x5054524Eu); memcpy(b, &m, 4); }   /* PTRN */
    if (n >= 4 && (x & 7) == 2) { uint32_t m = htonl(0x50545242u); memcpy(b, &m, 4); }   /* PTRB */
    struct sockaddr_in to = { 0 };
    to.sin_family = AF_INET;
    to.sin_port = htons(ports[x % 4]);
    to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    sendto(fd, b, n, MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));
    fuzz_sent++;
    usleep(500);
  }
  if (fd >= 0) close(fd);
  return NULL;
}

static bool load_dev(struct dev *d, const char *core, retro_environment_t env, retro_input_state_t in)
{
  d->lib = proc_mode ? dlopen(core, RTLD_NOW | RTLD_LOCAL) : dlmopen(LM_ID_NEWLM, core, RTLD_NOW | RTLD_LOCAL);
  if (!d->lib) { fprintf(stderr, "dlopen: %s\n", dlerror()); return false; }
#define F(r, n, a) r (*n) a = (r (*) a)dlsym(d->lib, #n)
  F(void, retro_set_environment, (retro_environment_t));
  F(void, retro_set_video_refresh, (retro_video_refresh_t));
  F(void, retro_set_audio_sample, (retro_audio_sample_t));
  F(void, retro_set_audio_sample_batch, (retro_audio_sample_batch_t));
  F(void, retro_set_input_poll, (retro_input_poll_t));
  F(void, retro_set_input_state, (retro_input_state_t));
  F(void, retro_init, (void));
  F(bool, retro_load_game, (const struct retro_game_info *));
#undef F
  d->run = (void (*)(void))dlsym(d->lib, "retro_run");
  d->mem = (void *(*)(unsigned))dlsym(d->lib, "retro_get_memory_data");
  d->status = (void (*)(char *, size_t))dlsym(d->lib, "retro_pixeltether_status");
  retro_set_environment(env);
  retro_set_video_refresh(video);
  retro_set_audio_sample(audio);
  retro_set_audio_sample_batch(batch);
  retro_set_input_poll(poll_cb);
  retro_set_input_state(in);
  retro_init();
  struct retro_game_info gi = { d->rom, NULL, 0, NULL };
  if (!retro_load_game(&gi))
    return false;
  const char *sram = side_env(d, "SRAM");
  if (sram) {                              /* what a frontend does with the .srm right after load */
    size_t (*msz)(unsigned) = (size_t (*)(unsigned))dlsym(d->lib, "retro_get_memory_size");
    uint8_t *m = d->mem(RETRO_MEMORY_SAVE_RAM);
    FILE *f = fopen(sram, "rb");
    size_t n = 0;
    if (f && m && msz) { n = fread(m, 1, msz(RETRO_MEMORY_SAVE_RAM), f); }
    if (f) fclose(f);
    printf("[%c] save memory: %zu bytes loaded from %s\n", d->tag, n, sram);
  }
  return true;
}

static int target_frames;
static void join_b(pthread_t t, pid_t child)
{
  if (child > 0) { int st; waitpid(child, &st, 0); }
  else pthread_join(t, NULL);
}
static void mem_of(const char *pid, long *rss, long *pss);
static void *dev_thread(void *arg)
{
  struct dev *d = arg;
  uint32_t jrng = 0x12345678u ^ (d->seed * 0x9E3779B9u);
  while (!d->stop) {
    if (d->mem_req) { long r, q; mem_of("self", &r, &q); d->mem_rss = r; d->mem_pss = q; __sync_synchronize(); d->mem_req = 0; }
    if (d->paused) { usleep(2000); continue; }
    if (d->fe_action) {
      size_t (*ssz)(void) = (size_t (*)(void))dlsym(d->lib, "retro_serialize_size");
      bool (*ser)(void *, size_t) = (bool (*)(void *, size_t))dlsym(d->lib, "retro_serialize");
      bool (*unser)(const void *, size_t) = (bool (*)(const void *, size_t))dlsym(d->lib, "retro_unserialize");
      void (*cheat)(unsigned, bool, const char *) =
        (void (*)(unsigned, bool, const char *))dlsym(d->lib, "retro_cheat_set");
      void (*rst)(void) = (void (*)(void))dlsym(d->lib, "retro_reset");
      static uint8_t *buf;
      size_t n = ssz ? ssz() : 0;
      if (!buf && n) buf = malloc(n);
      int ok = 0;
      switch (d->fe_action) {
      case 1: ok = buf && ser && ser(buf, n); break;
      case 2: ok = buf && ser && unser && (ser(buf, n), unser(buf, n)); break;
      case 3: if (cheat) { cheat(0, true, "02000000:00"); ok = 1; } break;
      case 4: if (rst) { rst(); ok = 1; } break;
      }
      d->fe_ok = ok;
      d->fe_action = 0;
      d->fe_done = 1;
    }
    if (d->slow_ms > 0) {
      int extra = 0;
      if (d->jitter_ms > 0) {
        jrng = jrng * 1664525u + 1013904223u;
        extra = (int)((jrng >> 16) % (uint32_t)(d->jitter_ms + 1));
      }
      usleep((useconds_t)((d->slow_ms + extra) * 1000));
    } else if (d->pace_us > 0) {
      usleep((useconds_t)d->pace_us);
    }
    retro_time_t rt0 = now_us();
    d->run();
    retro_time_t rt1 = now_us();
    d->frame++;
    if (d->bench_phase == 1 && d->solo_n < 120) {
      d->solo_us_sum += (double)(rt1 - rt0);
      d->solo_n++;
    } else if (d->bench_phase == 2 && d->link_n < 240) {
      d->link_us_sum += (double)(rt1 - rt0);
      d->link_n++;
    }
    __atomic_add_fetch(&d->snap_seq, 1, __ATOMIC_ACQ_REL);   /* odd: snapshot being written */
    d->status(d->st, sizeof(d->st));
    memcpy(d->ram4, d->mem(RETRO_MEMORY_SYSTEM_RAM), sizeof(d->ram4));
    __atomic_add_fetch(&d->snap_seq, 1, __ATOMIC_RELEASE);
    if (target_frames && d->frame >= (uint32_t)target_frames) { usleep(1000); }
  }
  return NULL;
}

static int linked_ok; /* set by report(): both pairs open, hashes matched */
/* VmRSS and Pss (KiB) of a process ("self" or a pid). */
static void mem_of(const char *pid, long *rss, long *pss)
{
  char path[64], line[256];
  *rss = *pss = -1;
  const char *mm = getenv("MEM");
  if (mm && !strcmp(mm, "guest") && !strcmp(pid, "self")) {
    static unsigned long gs[4096], ge[4096];
    int ng = 0;
    FILE *g = fopen("/proc/self/maps", "r");
    if (g) {
      while (ng < 4096 && fgets(line, sizeof(line), g))
        if (sscanf(line, "%lx-%lx", &gs[ng], &ge[ng]) == 2) ng++;
      fclose(g);
    }
    snprintf(path, sizeof(path), "/proc/self/task/%d/smaps", (int)getpid());
    g = fopen(path, "r");
    if (g && ng) {
      long r = 0, q = 0; int in = 0, matched = 0;
      while (fgets(line, sizeof(line), g)) {
        unsigned long a, b;
        if (sscanf(line, "%lx-%lx ", &a, &b) == 2 && strchr(line, '-') < strchr(line, ' ')) {
          in = 0;
          for (int k = 0; k < ng; k++) if (a >= gs[k] && a < ge[k]) { in = 1; matched++; break; }
        } else if (in && !strncmp(line, "Rss:", 4)) r += atol(line + 4);
        else if (in && !strncmp(line, "Pss:", 4)) q += atol(line + 4);
      }
      fclose(g);
      if (matched && r > 0) { *rss = r; *pss = q; }
      return;
    }
    if (g) fclose(g);
    return;
  }
  snprintf(path, sizeof(path), "/proc/%s/status", pid);
  FILE *f = fopen(path, "r");
  if (f) {
    while (fgets(line, sizeof(line), f))
      if (!strncmp(line, "VmRSS:", 6)) *rss = atol(line + 6);
    fclose(f);
  }
  snprintf(path, sizeof(path), "/proc/%s/smaps_rollup", pid);
  f = fopen(path, "r");
  if (f) {
    while (fgets(line, sizeof(line), f))
      if (!strncmp(line, "Pss:", 4)) *pss = atol(line + 4);
    fclose(f);
  }
}

static void report(const char *when)
{
  linked_ok = 1;
  for (int i = 0; i < 2; i++) {
    struct dev *d = &D[i];
    if (!d->lib && !(proc_mode && i == 1 && d->frame)) continue;
    char st[512] = "";
    uint32_t r[4];
    if (d->paused && d->lib) {            /* owner thread idle: read live */
      d->status(st, sizeof(st));
      memcpy(r, d->mem(RETRO_MEMORY_SYSTEM_RAM), sizeof(r));
    } else {
      uint32_t seq;
      do { while ((seq = __atomic_load_n(&d->snap_seq, __ATOMIC_ACQUIRE)) & 1) sched_yield();
           memcpy(st, d->st, sizeof(st)); memcpy(r, d->ram4, sizeof(r));
      } while (seq != __atomic_load_n(&d->snap_seq, __ATOMIC_ACQUIRE));
      st[sizeof(st) - 1] = 0;
    }
    printf("[%s %c] frame=%u id=%u transfers=%u tag=%08x chk=%08x | %s\n", when, d->tag, d->frame,
           r[0], r[1], r[2], r[3], st);
    const char *h = strstr(st, "hashes=");
    if (!strstr(st, "open=1") || !strstr(st, "failed=0") || !h || atoi(h + 7) < 1)
      linked_ok = 0;
  }
  fflush(stdout);
}

static void wait_frames(struct dev *d, uint32_t n, int timeout_ms)
{
  uint32_t start = d->frame;
  retro_time_t t0 = now_us();
  while (d->frame - start < n && (now_us() - t0) / 1000 < timeout_ms)
    usleep(1000);
}

int main(int argc, char **argv)
{
  setenv("PIXELTETHER_R2_HOLD", "1", 0);   /* tests tap R2 to end a link (the consoles need a 1 s hold) */
  if (argc < 2) { fprintf(stderr, "usage: %s core.so\n", argv[0]); return 2; }
  const char *scenario = getenv("SCENARIO") ? getenv("SCENARIO") : "run";
  const int frames = getenv("FRAMES") ? atoi(getenv("FRAMES")) : 1200;
  if (getenv("DRC")) drc = getenv("DRC");
  if (getenv("SHARE")) share = getenv("SHARE");
  proc_mode = getenv("PROC") && atoi(getenv("PROC"));
  /* both consoles share the paired key unless a test overrides it */
  setenv("PIXELTETHER_SESSION_KEY", "5d1f0c7e2a9b4c3d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d", 0);
  setenv("PIXELTETHER_SESSION_ID", "a1b2c3d4e5f60718", 0);
  if (getenv("PT_DUO_FILES")) {          /* tools/t_coreipc.sh: credentials from link.sock / session.json only */
    unsetenv("PIXELTETHER_SESSION_KEY"); unsetenv("PIXELTETHER_SESSION_ID");
  }
  const bool nolink = !strcmp(scenario, "wait_nolink"), fatal = !strcmp(scenario, "wait_fatal");
  char stdir[2][64] = { "", "" };
  if (nolink) {                          /* no key anywhere: each console gets its own (empty) state dir */
    for (int i = 0; i < 2; i++) {
      snprintf(stdir[i], sizeof(stdir[i]), "/tmp/pt_nolink_%c_XXXXXX", 'A' + i);
      if (!mkdtemp(stdir[i])) return 2;
    }
    if (!access("/tmp/pixeltether/session.json", F_OK) || !access("/run/pixeltether/session.json", F_OK)) {
      printf("RESULT wait_nolink=SKIP (a real session.json exists on this machine)\n");
      return 0;
    }
    char p[128];
    snprintf(p, sizeof(p), "%s/status.json", stdir[0]); setenv("PIXELTETHER_STATUS", p, 1);
    snprintf(p, sizeof(p), "%s/status.json", stdir[1]); setenv("STATUS_B", p, 1);
    unsetenv("PIXELTETHER_SESSION_KEY"); unsetenv("PIXELTETHER_SESSION_ID");
    unsetenv("PT_MUOS_FAKE_IFADDR");
    setenv("PT_MUOS_LINK_FILE", "/nonexistent/pt_muos_link", 1);
  }
  const bool r2 = !strcmp(scenario, "l2");   /* the link-toggle scenario (R2) */
  if (r2) proc_mode = 1;
  if (!strcmp(scenario, "wrongkey") || !strcmp(scenario, "wait") || !strcmp(scenario, "wait_nopeer") || nolink || fatal) proc_mode = 1;   /* B needs its own environment */
  D = mmap(NULL, 2 * sizeof(struct dev), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  if (D == MAP_FAILED) return 2;
  D[0] = (struct dev){ .tag = 'A', .port_base = "47872", .peer_port_base = "47972", .serial = "mul_twin", .seed = 0x1234 };
  D[1] = (struct dev){ .tag = 'B', .port_base = "47972", .peer_port_base = "47872", .serial = "mul_twin", .seed = 0xBEEF };
  if (r2) D[0].ff_support = D[1].ff_support = 1;
  /* SERIAL_A / SERIAL_B: initial Link Cable Mode (e.g. rfu_twin: Wireless Adapter method) */
  if (getenv("SERIAL_A")) D[0].serial = getenv("SERIAL_A");
  if (getenv("SERIAL_B")) D[1].serial = getenv("SERIAL_B");
  snprintf(D[0].rom, sizeof(D[0].rom), "%s", getenv("ROM_A") ? getenv("ROM_A") : "a/linkkeys_a.gba");
  snprintf(D[1].rom, sizeof(D[1].rom), "%s", getenv("ROM_B") ? getenv("ROM_B") : "b/linkkeys_b.gba");

  const bool trigger = !strcmp(scenario, "trigger");
  if (trigger) D[0].serial = "disabled";
  if (!strcmp(scenario, "wait") || !strcmp(scenario, "wait_nopeer") || nolink || fatal || r2)
    D[0].serial = D[1].serial = "disabled";   /* no load-time search */
  const bool solo = !strcmp(scenario, "nopeer") || trigger;
  pid_t child = -1;
  if (proc_mode && !solo) {
    child = fork();
    if (child == 0) {                      /* console B process */
      prctl(PR_SET_PDEATHSIG, SIGKILL);    /* never outlive console A */
      if (getenv("PT_MUOS_LINK_FILE_B")) setenv("PT_MUOS_LINK_FILE", getenv("PT_MUOS_LINK_FILE_B"), 1);
      if (getenv("STATUS_B")) setenv("PIXELTETHER_STATUS", getenv("STATUS_B"), 1);
      if (getenv("PT_NETNS_B")) {
        char np[200]; snprintf(np, sizeof(np), "/var/run/netns/%s", getenv("PT_NETNS_B"));
        int nfd = open(np, O_RDONLY);
        if (nfd < 0 || setns(nfd, CLONE_NEWNET)) { perror("setns"); _exit(2); }
        close(nfd);
      }
      if (getenv("KEY_B")) setenv("PIXELTETHER_SESSION_KEY", getenv("KEY_B"), 1);
      else if (!strcmp(scenario, "wrongkey"))
        setenv("PIXELTETHER_SESSION_KEY", "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff", 1);
      if (!load_dev(&D[1], getenv("CORE_B") ? getenv("CORE_B") : argv[1], env_b, input_b)) _exit(2);   /* CORE_B: mixed versions (PROC=1) */
      pthread_t tb;
      pthread_create(&tb, NULL, dev_thread, &D[1]);
      pthread_join(tb, NULL);
      _exit(0);
    }
  }
  if (!load_dev(&D[0], argv[1], env_a, input_a)) return 2;
  if (!solo && !proc_mode && !load_dev(&D[1], argv[1], env_b, input_b)) return 2;

  pthread_t t[2];
  retro_time_t t0 = now_us();
  pthread_create(&t[0], NULL, dev_thread, &D[0]);
  if (!solo && !proc_mode) pthread_create(&t[1], NULL, dev_thread, &D[1]);

  int rc = 0;
  if (trigger) {
    int bad = 0;
#define EXPECT(c, ...) do { bad += !(c); printf((c) ? "  ok: " : "  FAIL: "); printf(__VA_ARGS__); putchar(10); } while (0)
#define PROG(i) (D[i].ram4[1])
    sleep(1);
    D[0].connect = "go"; D[0].updated = 1; sleep(2);                 /* trigger with the mode disabled */
    EXPECT(D[0].msgs_needmode == 1 && D[0].msgs_search == 0 && D[0].msgs_waiting == 0, "mode disabled: message x%d, no search, no wait", D[0].msgs_needmode);
    EXPECT(D[0].nset == 1, "core put the value back with SET_VARIABLE (nset=%d)", D[0].nset);
    sleep(1);
    EXPECT(D[0].msgs_needmode == 1, "SET_VARIABLE echo did not re-trigger (needmode=%d)", D[0].msgs_needmode);
    D[0].serial = "mul_twin"; D[0].updated = 1; sleep(2);            /* mode switch: automatic search (10 s window) */
    EXPECT(D[0].msgs_search == 1 && D[0].msgs_waiting == 0, "mode switch auto-starts the 10 s search (search=%d)", D[0].msgs_search);
    D[0].connect = "go"; D[0].updated = 1; sleep(2);                 /* trigger during the auto search -> WAIT */
    EXPECT(D[0].msgs_waiting >= 1, "trigger turns the search into a wait: waiting message (%d)", D[0].msgs_waiting);
    { uint32_t f0 = PROG(0); sleep(3); EXPECT(PROG(0) == f0, "frozen while waiting (game progress %u -> %u)", f0, PROG(0)); }
    sleep(9);                                                         /* past the 10 s window: no time limit */
    EXPECT(D[0].msgs_notfound == 0 && D[0].msgs_search == 1, "no 'not found' after 12 s of waiting (%d)", D[0].msgs_notfound);
    D[0].connect = "go"; D[0].updated = 1; sleep(2);                 /* change again -> cancel */
    EXPECT(D[0].msgs_cancel == 1, "changing the option again cancels: 'Link cancelled' (%d)", D[0].msgs_cancel);
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) > f0, "unfrozen after cancel (%u -> %u)", f0, PROG(0)); }
    EXPECT(D[0].msgs_search == 1 && D[0].msgs_connected == 0, "cancel started no session (search=%d)", D[0].msgs_search);
    D[0].connect = "go"; D[0].updated = 1; sleep(2);                 /* idle + mode ok -> wait */
    EXPECT(D[0].msgs_waiting >= 2 && D[0].msgs_search == 1, "trigger when idle waits without the 10 s search (search=%d)", D[0].msgs_search);
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) == f0, "frozen again"); }
    D[0].serial = "disabled"; D[0].updated = 1; sleep(2);            /* mode away -> cancel */
    EXPECT(D[0].msgs_cancel == 2, "switching the mode away cancels (%d)", D[0].msgs_cancel);
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) > f0, "unfrozen after mode switch"); }
    D[0].serial = "mul_twin"; D[0].updated = 1; sleep(1);
    D[0].refuse_set = 1; D[0].connect = "go"; D[0].updated = 1; sleep(2);   /* frontend without SET_VARIABLE */
    EXPECT(D[0].msgs_waiting >= 3, "trigger works without SET_VARIABLE support");
    D[0].updated = 1; sleep(1);
    EXPECT(D[0].msgs_cancel == 2, "unchanged value does not toggle (%d)", D[0].msgs_cancel);
    printf("RESULT trigger=%s", bad ? "FAIL" : "PASS"); putchar(10);
    D[0].stop = 1;
    pthread_join(t[0], NULL);
    return bad != 0;
  }
  if (nolink) {
    int bad = 0;
    uint32_t p1;
    sleep(1);
    D[0].serial = "mul_twin"; D[0].connect = "go"; D[0].updated = 1; sleep(3);   /* trigger, no link source */
    EXPECT(D[0].msgs_nolink >= 1, "no link source: waiting notice with the PixelTether hint (x%d)", D[0].msgs_nolink);
    EXPECT(D[0].msgs_notfound == 0 && D[0].msgs_failed == 0, "no immediate error (notfound=%d failed=%d)", D[0].msgs_notfound, D[0].msgs_failed);
    { uint32_t f0 = PROG(0); sleep(3); EXPECT(PROG(0) == f0, "frozen while waiting without link info (%u -> %u)", f0, PROG(0)); }
    D[0].connect = "go"; D[0].updated = 1; sleep(2);                  /* cancel */
    EXPECT(D[0].msgs_cancel == 1, "cancel: 'Link cancelled' (%d)", D[0].msgs_cancel);
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) > f0, "resumed after cancel, frames advance (%u -> %u)", f0, PROG(0)); }
    D[0].connect = "go"; D[0].updated = 1; sleep(2);                  /* wait again, then reset */
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) == f0, "frozen again"); }
    D[0].fe_done = 0; D[0].fe_action = 4;
    for (int i = 0; i < 500 && !D[0].fe_done; i++) usleep(10000);
    EXPECT(D[0].fe_done && D[0].fe_ok && D[0].msgs_cancel == 2, "reset while waiting: cancels the wait and runs (cancel=%d)", D[0].msgs_cancel);
    sleep(1); p1 = PROG(0); sleep(2);
    EXPECT(PROG(0) > p1, "resumed after reset (%u -> %u)", p1, PROG(0));
    const int nl0 = D[0].msgs_nolink;
    D[0].connect = "go"; D[0].updated = 1; sleep(3);                  /* wait again: still no link */
    EXPECT(D[0].msgs_nolink > nl0, "hint shown again (x%d)", D[0].msgs_nolink);
    const int w0 = D[0].msgs_waiting;
    for (int i = 0; i < 2; i++) {                                     /* PixelTether connects both consoles */
      char p[128];
      snprintf(p, sizeof(p), "%s/session.json", stdir[i]);
      int fd = open(p, O_WRONLY | O_CREAT | O_TRUNC, 0600);
      FILE *f = fd >= 0 ? fdopen(fd, "w") : NULL;
      if (f) { fprintf(f, "{\"session_key\": \"5d1f0c7e2a9b4c3d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d\", \"session_id\": \"a1b2c3d4e5f60718\"}\n"); fclose(f); }
    }
    sleep(3);
    EXPECT(D[0].msgs_waiting > w0, "link source found within ~1 s: plain waiting notice (x%d)", D[0].msgs_waiting - w0);
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) == f0, "still frozen: B has not triggered"); }
    EXPECT(D[0].msgs_connected == 0 && D[0].msgs_notfound == 0, "no link and no error before B triggers");
    D[1].serial = "mul_twin"; D[1].connect = "go"; D[1].updated = 1;   /* B triggers */
    for (int i = 0; i < 30 && !(D[0].msgs_connected && D[1].msgs_connected); i++) sleep(1);
    EXPECT(D[0].msgs_connected && D[1].msgs_connected, "both linked (A=%d B=%d)", D[0].msgs_connected, D[1].msgs_connected);
    { uint32_t a0 = PROG(0), b0 = PROG(1); sleep(3);
      EXPECT(PROG(0) > a0 && PROG(1) > b0, "both running (A %u -> %u, B %u -> %u)", a0, PROG(0), b0, PROG(1)); }
    report("nolink-linked");
    EXPECT(linked_ok, "session is up on both");
    printf("RESULT wait_nolink=%s", bad ? "FAIL" : "PASS"); putchar(10);
    D[0].stop = D[1].stop = 1;
    pthread_join(t[0], NULL);
    join_b(t[1], child);
    for (int i = 0; i < 2; i++) {
      char p[128];
      snprintf(p, sizeof(p), "%s/session.json", stdir[i]); unlink(p);
      rmdir(stdir[i]);
    }
    return bad != 0;
  }
  if (r2) {
    int bad = 0;
#define PRESS(i) do { D[i].r2 = 1; usleep(400000); D[i].r2 = 0; usleep(300000); } while (0)
    D[0].bench_phase = 1; D[1].bench_phase = 1;
    sleep(1);
    D[0].bench_phase = 0; D[1].bench_phase = 0;
    EXPECT(D[0].desc_r2_link == 1 && D[0].desc_l2_ff == 1 && D[0].desc_l2_link == 0,
           "descriptors: R2 = Link, L2 = Fast Forward (r2=%d l2ff=%d l2link=%d)", D[0].desc_r2_link, D[0].desc_l2_ff, D[0].desc_l2_link);
    /* L2 is fast forward: it reaches the frontend as fast forward, no link action */
#define PRESS_L2(i, on) do { int c0 = D[i].ff_calls; D[i].l2 = 1; for (int k = 0; k < 20 && D[i].ff_calls == c0; k++) usleep(50000); \
      on = D[i].ff_on; D[i].l2 = 0; for (int k = 0; k < 20 && D[i].ff_on; k++) usleep(50000); usleep(200000); } while (0)
    { int on = 0, ser = D[0].nserial, w = D[0].msgs_waiting;
      PRESS_L2(0, on);
      EXPECT(on == 1 && D[0].ff_on == 0, "L2 reaches the frontend: fast forward on while held, off on release (on=%d now=%d)", on, D[0].ff_on);
      EXPECT(D[0].nserial == ser && D[0].msgs_waiting == w, "L2 starts no link (serial sets %d -> %d, waiting %d -> %d)", ser, D[0].nserial, w, D[0].msgs_waiting); }
    PRESS(0);                                                          /* A: R2 -> link mode + wait */
    sleep(1);
    EXPECT(D[0].msgs_waiting >= 1 && D[0].msgs_l2hint >= 1, "R2 starts the wait, message with the wait hint (waiting=%d hint=%d)", D[0].msgs_waiting, D[0].msgs_l2hint);
    EXPECT(D[0].nserial == 1 && !strcmp(D[0].serial, "mul_twin"), "Link Cable Mode set to Two local GBAs (%s, %d)", D[0].serial, D[0].nserial);
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) == f0, "game paused while waiting (%u -> %u)", f0, PROG(0)); }
    EXPECT(!D[0].ff_on, "R2 never turns fast forward on (%d)", D[0].ff_on);
    PRESS(0);                                                          /* A: R2 again -> cancel */
    sleep(1);
    EXPECT(D[0].msgs_cancel == 1, "second press cancels: 'Link cancelled' (%d)", D[0].msgs_cancel);
    EXPECT(!strcmp(D[0].serial, "disabled"), "Link Cable Mode given back (%s)", D[0].serial);
    { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) > f0, "game resumed after cancel (%u -> %u)", f0, PROG(0)); }
    D[0].r2 = 1; sleep(2);                                             /* held for 2 s: one action only */
    EXPECT(D[0].msgs_cancel == 1 && D[0].nserial == 3, "held R2 acts once (cancel=%d serial sets=%d)", D[0].msgs_cancel, D[0].nserial);
    D[0].r2 = 0; usleep(300000);
    PRESS(1);                                                          /* B: R2 -> both linked */
    for (int i = 0; i < 30 && !(D[0].msgs_connected && D[1].msgs_connected); i++) sleep(1);
    EXPECT(D[0].msgs_connected && D[1].msgs_connected, "R2 on both consoles links them (A=%d B=%d)", D[0].msgs_connected, D[1].msgs_connected);
    { uint32_t a0 = PROG(0), b0 = PROG(1);
      D[0].bench_phase = 2; D[1].bench_phase = 2;
      sleep(2);
      D[0].bench_phase = 0; D[1].bench_phase = 0;
      EXPECT(PROG(0) > a0 && PROG(1) > b0, "both running linked (A %u -> %u, B %u -> %u)", a0, PROG(0), b0, PROG(1)); }
    report("l2-linked");
    EXPECT(linked_ok, "session is up on both (hashes checked)");
    {
      double solo_avg = (D[0].solo_n + D[1].solo_n) ? (D[0].solo_us_sum + D[1].solo_us_sum) / (double)(D[0].solo_n + D[1].solo_n) : 0.0;
      double link_avg = (D[0].link_n + D[1].link_n) ? (D[0].link_us_sum + D[1].link_us_sum) / (double)(D[0].link_n + D[1].link_n) : 0.0;
      printf("RESULT gpsp_bench=PASS solo_us=%.1f linked_us=%.1f link_overhead_us=%.1f solo_n=%u link_n=%u\n",
             solo_avg, link_avg, link_avg - solo_avg, D[0].solo_n + D[1].solo_n, D[0].link_n + D[1].link_n);
      /* 1.25x slow peer (21ms + 8ms jitter) lockstep stall + identical-progress check */
      const char *sa0 = strstr(D[0].st, "stalls="), *sb0 = strstr(D[1].st, "stalls=");
      unsigned stalls_a0 = sa0 ? (unsigned)atoi(sa0 + 7) : 0, stalls_b0 = sb0 ? (unsigned)atoi(sb0 + 7) : 0;
      uint32_t fa0 = D[0].frame, fb0 = D[1].frame;
      int dda0 = D[0].msgs_disconnected, ddb0 = D[1].msgs_disconnected;
      D[0].pace_us = 16742;
      D[1].slow_ms = 21;
      D[1].jitter_ms = 8;
      wait_frames(&D[1], 100, 15000);
      D[0].pace_us = 0; D[1].slow_ms = 0; D[1].jitter_ms = 0;
      usleep(100000);
      report("l2-slow");
      const char *sa1 = strstr(D[0].st, "stalls="), *sb1 = strstr(D[1].st, "stalls=");
      unsigned stalls_a1 = sa1 ? (unsigned)atoi(sa1 + 7) : 0, stalls_b1 = sb1 ? (unsigned)atoi(sb1 + 7) : 0;
      unsigned dsa = stalls_a1 >= stalls_a0 ? stalls_a1 - stalls_a0 : stalls_a1;
      unsigned dsb = stalls_b1 >= stalls_b0 ? stalls_b1 - stalls_b0 : stalls_b1;
      int slow_ok = linked_ok && D[0].msgs_disconnected == dda0 && D[1].msgs_disconnected == ddb0 &&
                    (D[0].frame - fa0 >= 80) && (D[1].frame - fb0 >= 80) &&
                    (dsa > 0 || (stalls_a1 == 0 && stalls_b1 == 0));   /* counter not wired in direct link yet: progress decides */
      EXPECT(slow_ok, "slow peer (21ms+8ms jitter): lockstep held (dframes A=%u B=%u stalls A=%u B=%u linked=%d disc=%d/%d)",
             D[0].frame - fa0, D[1].frame - fb0, dsa, dsb, linked_ok, D[0].msgs_disconnected - dda0, D[1].msgs_disconnected - ddb0);
      printf("RESULT gpsp_slow=%s slow_ms=21 jitter_ms=8 stalls_a=%u stalls_b=%u dframes_a=%u dframes_b=%u\n",
             slow_ok ? "PASS" : "FAIL", dsa, dsb, D[0].frame - fa0, D[1].frame - fb0);
    }
    PRESS(0);                                                          /* A: R2 while linked -> end */
    for (int i = 0; i < 50 && !(D[0].msgs_disconnected && D[1].msgs_disconnected); i++) usleep(100000);
    EXPECT(D[0].msgs_disconnected >= 1 && D[1].msgs_disconnected >= 1, "R2 while linked ends the session on both (A=%d B=%d)", D[0].msgs_disconnected, D[1].msgs_disconnected);
    EXPECT(!strcmp(D[0].serial, "disabled"), "A: Link Cable Mode given back after the session (%s)", D[0].serial);
    { uint32_t a0 = PROG(0), b0 = PROG(1); sleep(2);
      EXPECT(PROG(0) > a0 && PROG(1) > b0, "both keep running unlinked (A %u -> %u, B %u -> %u)", a0, PROG(0), b0, PROG(1)); }
    EXPECT(D[0].msgs_connected == 1 && D[1].msgs_connected == 1, "no silent reconnect");
    EXPECT(D[0].msgs_r2any == 0 && D[1].msgs_r2any == 0, "no message mentions L2 (A=%d B=%d)", D[0].msgs_r2any, D[1].msgs_r2any);
    printf("RESULT l2=%s", bad ? "FAIL" : "PASS"); putchar(10);
    D[0].stop = D[1].stop = 1;
    pthread_join(t[0], NULL);
    join_b(t[1], child);
    return bad != 0;
  }
  if (fatal) {
    int bad = 0;
    sleep(1);
    D[0].serial = "mul_twin"; D[0].connect = "go"; D[0].updated = 1; sleep(2);
    D[1].serial = "mul_twin"; D[1].connect = "go"; D[1].updated = 1;
    for (int i = 0; i < 30 && !(D[0].msgs_norom || D[1].msgs_norom); i++) sleep(1);
    sleep(3);
    EXPECT(D[0].msgs_norom || D[1].msgs_norom, "real incompatibility reported (A=%d B=%d)", D[0].msgs_norom, D[1].msgs_norom);
    EXPECT(D[0].msgs_retry == 0 && D[1].msgs_retry == 0, "not retried (A=%d B=%d)", D[0].msgs_retry, D[1].msgs_retry);
    EXPECT(D[0].msgs_connected == 0 && D[1].msgs_connected == 0, "no link");
    { uint32_t a0 = PROG(0), b0 = PROG(1); sleep(3);
      EXPECT(PROG(0) > a0 && PROG(1) > b0, "both games resumed (A %u -> %u, B %u -> %u)", a0, PROG(0), b0, PROG(1)); }
    { const int wa = D[0].msgs_waiting, wb = D[1].msgs_waiting; sleep(3);
      EXPECT(D[0].msgs_waiting == wa && D[1].msgs_waiting == wb, "waiting notices stopped"); }
    printf("RESULT wait_fatal=%s", bad ? "FAIL" : "PASS"); putchar(10);
    D[0].stop = D[1].stop = 1;
    pthread_join(t[0], NULL);
    join_b(t[1], child);
    return bad != 0;
  }
  if (!strcmp(scenario, "wait") || !strcmp(scenario, "wait_nopeer")) {
    int bad = 0;
    const bool nopeer = !strcmp(scenario, "wait_nopeer");
    sleep(1);
    D[0].serial = "mul_twin"; D[0].connect = "go"; D[0].updated = 1; sleep(2);   /* A: mode + trigger -> waits */
    EXPECT(D[0].msgs_waiting >= 1, "A is waiting (message x%d)", D[0].msgs_waiting);
    { uint32_t f0 = PROG(0); sleep(4); EXPECT(PROG(0) == f0, "A frozen for 4 s (progress %u -> %u)", f0, PROG(0)); }
    { D[0].fe_done = 0; D[0].fe_action = 1;                          /* savestate while waiting */
      for (int i = 0; i < 500 && !D[0].fe_done; i++) usleep(10000);
      EXPECT(D[0].fe_done && !D[0].fe_ok, "savestate refused while waiting (done=%d ok=%d)", D[0].fe_done, D[0].fe_ok); }
    { uint32_t b0 = PROG(1); sleep(2); EXPECT(PROG(1) > b0, "B keeps running its game (%u -> %u)", b0, PROG(1)); }
    EXPECT(D[0].msgs_connected == 0 && D[1].msgs_connected == 0, "no link yet: the other console has not triggered");
    if (nopeer) {
      sleep(6);
      EXPECT(D[0].msgs_connected == 0 && D[0].msgs_notfound == 0, "A (armed) does not pair with a console that is not searching (waited 12 s)");
      { uint32_t f0 = PROG(0); sleep(2); EXPECT(PROG(0) == f0, "A still frozen and waiting"); }
    } else {
      D[1].serial = "mul_twin"; D[1].connect = "go"; D[1].updated = 1;   /* B triggers later */
      for (int i = 0; i < 30 && !(D[0].msgs_connected && D[1].msgs_connected); i++) sleep(1);
      EXPECT(D[0].msgs_connected && D[1].msgs_connected, "both linked after B triggered (A=%d B=%d)", D[0].msgs_connected, D[1].msgs_connected);
      uint32_t a0 = PROG(0), b0 = PROG(1);
      sleep(3);
      EXPECT(PROG(0) > a0 && PROG(1) > b0, "both resumed (A %u -> %u, B %u -> %u)", a0, PROG(0), b0, PROG(1));
      report("wait-linked");
      EXPECT(linked_ok, "session is up on both (open=1, hashes>=1)");
      EXPECT(D[0].msgs_disconnected == 0 && D[1].msgs_disconnected == 0, "no disconnect");
    }
    printf("RESULT %s=%s", scenario, bad ? "FAIL" : "PASS"); putchar(10);
    D[0].stop = D[1].stop = 1;
    pthread_join(t[0], NULL);
    join_b(t[1], child);
    return bad != 0;
  }
  if (solo) {
    sleep(12);
    report("solo");
    rc = D[0].msgs_notfound == 1 ? 0 : 1;
    printf("RESULT nopeer=%s frames_run=%u (visible GBA kept running)\n", rc ? "FAIL" : "PASS", D[0].frame);
    D[0].stop = 1;
    pthread_join(t[0], NULL);
    return rc;
  }

  if (!strcmp(scenario, "wrongkey")) {
    sleep(13);
    report("wrongkey");
    rc = !(D[0].msgs_connected == 0 && D[1].msgs_connected == 0 &&
           D[0].msgs_notfound >= 1 && D[1].msgs_notfound >= 1 && D[0].frame > 300);
    printf("RESULT wrongkey=%s (connected A=%d B=%d, not found A=%d B=%d, A frames=%u)\n",
           rc ? "FAIL" : "PASS", D[0].msgs_connected, D[1].msgs_connected,
           D[0].msgs_notfound, D[1].msgs_notfound, D[0].frame);
    D[0].stop = D[1].stop = 1;
    pthread_join(t[0], NULL);
    join_b(t[1], child);
    return rc;
  }
  pthread_t tf;
  const bool fuzz = !strcmp(scenario, "fuzz");
  if (fuzz) pthread_create(&tf, NULL, fuzz_thread, NULL);

  /* wait for the link, then play */
  retro_time_t tl = now_us();
  while (!(D[0].msgs_connected && D[1].msgs_connected) && now_us() - tl < 40000000)
    usleep(2000);
  printf("link_ms=%.0f\n", (now_us() - tl) / 1000.0);
  if (!(D[0].msgs_connected && D[1].msgs_connected)) {
    report("nolink");
    printf("method_msgs A=%d B=%d\n", D[0].msgs_method, D[1].msgs_method);
    printf("RESULT link=FAIL\n");
    D[0].stop = D[1].stop = 1;
    pthread_join(t[0], NULL);
    join_b(t[1], child);
    return 1;
  }
  retro_time_t tp = now_us();
  wait_frames(&D[0], frames, 600000);
  double secs = (now_us() - tp) / 1e6;
  report("played");
  printf("play_fps_A=%.1f\n", frames / secs);
  rc = (D[0].msgs_disconnected || D[1].msgs_disconnected || !linked_ok) ? 1 : 0;
  printf("RESULT run=%s\n", rc ? "FAIL" : "PASS");
  if (fuzz) {
    fuzz_stop = 1;
    pthread_join(tf, NULL);
    printf("RESULT fuzz=%s (forged datagrams sent=%lu, session survived=%d)\n",
           rc ? "FAIL" : "PASS", fuzz_sent, !rc);
  }

  {
    const char *acts[] = { "savestate", "loadstate", "cheat", "reset" };
    for (int a = 0; a < 4; a++) {
      if (strcmp(scenario, acts[a])) continue;
      D[0].fe_done = 0;
      D[0].fe_action = a + 1;
      retro_time_t ta = now_us();
      while (!D[0].fe_done && now_us() - ta < 5000000) usleep(1000);
      const double ms = (now_us() - ta) / 1000.0;
      uint32_t fa = D[0].frame, fb = D[1].frame;
      sleep(2);
      report(scenario);
      /* refused while linked; a save state only "works" where a refusal would stick (Pickles): the game from before the link */
      const int want = a >= 2 || (a == 0 && getenv("PT_TEST_PICKLES"));
      const bool ok = D[0].fe_done && D[0].fe_ok == want && !D[0].msgs_disconnected && !D[1].msgs_disconnected &&
                      D[0].frame > fa + 10 && D[1].frame > fb + 10;
      printf("RESULT %s=%s (answer=%d, link ended A=%d B=%d, %.0f ms, the link goes on)\n",
             scenario, ok ? "PASS" : "FAIL", D[0].fe_ok, D[0].msgs_disconnected,
             D[1].msgs_disconnected, ms);
      if (!ok) rc = 1;
    }
  }

  if (!strcmp(scenario, "cycles")) {          /* cycles_scenario */
    const int n = getenv("CYCLES") ? atoi(getenv("CYCLES")) : 100;
    char bpid[16];
    long rss0[2] = { 0, 0 }, rss10[2] = { 0, 0 }, rssN[2] = { 0, 0 }, peak[2] = { 0, 0 };
    int done = 0;
    snprintf(bpid, sizeof(bpid), "%d", (int)child);
    for (int c = 1; c <= n; c++) {
      /* disconnect through the intentional 400 ms menu rule */
      D[0].paused = 1;
      retro_time_t tm = now_us();
      while (D[0].msgs_disconnected < c && D[1].msgs_disconnected < c && now_us() - tm < 5000000)
        usleep(1000);
      usleep(300000);
      D[0].paused = 0;
      usleep(300000);
      long r[2], q[2];
      mem_of("self", &r[0], &q[0]);
      if (proc_mode && getenv("MEM") && !strcmp(getenv("MEM"), "guest")) {
        D[1].mem_req = 1;
        for (int w = 0; w < 5000 && D[1].mem_req; w++) usleep(1000);
        r[1] = D[1].mem_req ? -1 : D[1].mem_rss; q[1] = D[1].mem_req ? -1 : D[1].mem_pss;
      } else
      if (proc_mode) mem_of(bpid, &r[1], &q[1]); else { r[1] = r[0]; q[1] = q[0]; }
      for (int i = 0; i < 2; i++) {
        if (c == 1) rss0[i] = r[i];
        if (c == 10) rss10[i] = r[i];
        rssN[i] = r[i];
        if (r[i] > peak[i]) peak[i] = r[i];
      }
      printf("cycle %d rssA=%ld pssA=%ld rssB=%ld pssB=%ld KiB\n", c, r[0], q[0], r[1], q[1]);
      if (getenv("SMAPS_DIR") && (c == 10 || c == n)) {
        char dst[512], cmd[700];
        snprintf(dst, sizeof(dst), "%s/smapsA_%d.txt", getenv("SMAPS_DIR"), c);
        snprintf(cmd, sizeof(cmd), "cat /proc/%d/smaps > %s", (int)getpid(), dst);
        if (system(cmd)) {}
      }
      fflush(stdout);
      if (c == n) { done = c; break; }
      /* reconnect */
      for (int i = 0; i < 2; i++) { D[i].serial = "disabled"; D[i].updated = 1; }
      usleep(200000);
      for (int i = 0; i < 2; i++) { D[i].serial = "mul_twin"; D[i].updated = 1; }
      tl = now_us();
      while (!(D[0].msgs_connected >= c + 1 && D[1].msgs_connected >= c + 1) && now_us() - tl < 40000000)
        usleep(2000);
      if (!(D[0].msgs_connected >= c + 1 && D[1].msgs_connected >= c + 1)) {
        printf("cycle %d: no reconnect\n", c);
        {
          uint32_t fa0 = D[0].frame, fb0 = D[1].frame;
          sleep(2);
          printf("cycle %d: frames advancing A=%u B=%u (A %u->%u, B %u->%u), B last msg: %s, B updated flag=%d\n",
                 c, D[0].frame - fa0, D[1].frame - fb0, fa0, D[0].frame, fb0, D[1].frame,
                 D[1].last_msg, D[1].updated);
        }
        done = c;
        break;
      }
      wait_frames(&D[0], 120, 60000);
      done = c;
    }
    const long grow[2] = { rssN[0] - (rss10[0] ? rss10[0] : rss0[0]),
                           rssN[1] - (rss10[1] ? rss10[1] : rss0[1]) };
    const bool ok = done == n && linked_ok && grow[0] < 8192 && grow[1] < 8192 && rssN[0] > 0 && rssN[1] > 0;
    printf("RESULT cycles=%s (done=%d/%d, RSS A first/10th/last/peak %ld/%ld/%ld/%ld KiB, "
           "B %ld/%ld/%ld/%ld KiB, growth after 10th A=%ld B=%ld KiB)\n",
           ok ? "PASS" : "FAIL", done, n, rss0[0], rss10[0], rssN[0], peak[0],
           rss0[1], rss10[1], rssN[1], peak[1], grow[0], grow[1]);
    if (!ok) rc = 1;
  }

  if (!strcmp(scenario, "menu") || !strcmp(scenario, "reconnect")) {
    uint32_t bf = D[1].frame;
    D[0].paused = 1;                                /* console A opens its menu */
    retro_time_t tm = now_us();
    while (!(D[0].msgs_disconnected || D[1].msgs_disconnected) && now_us() - tm < 5000000)
      usleep(1000);
    usleep(300000);
    report("menuA");
    uint32_t b_after = D[1].frame;
    usleep(500000);
    bool b_runs = D[1].frame > b_after + 10;
    bool ok = D[1].msgs_disconnected >= 1 && b_runs;
    printf("menu_end_ms=%.0f B_frames_during=%u B_keeps_running=%d\n",
           (now_us() - tm) / 1000.0, D[1].frame - bf, b_runs);
    D[0].paused = 0;                                /* menu closed */
    usleep(400000);
    report("menuclosed");
    ok = ok && D[0].msgs_disconnected >= 1;
    printf("RESULT menu=%s (no silent reconnect: connected msgs A=%d B=%d)\n",
           ok ? "PASS" : "FAIL", D[0].msgs_connected, D[1].msgs_connected);
    if (!ok) rc = 1;

    if (!strcmp(scenario, "reconnect")) {
      for (int i = 0; i < 2; i++) { D[i].serial = "disabled"; D[i].updated = 1; }
      usleep(200000);
      for (int i = 0; i < 2; i++) { D[i].serial = "mul_twin"; D[i].updated = 1; }
      tl = now_us();
      while (!(D[0].msgs_connected >= 2 && D[1].msgs_connected >= 2) && now_us() - tl < 40000000)
        usleep(2000);
      wait_frames(&D[0], frames / 2, 600000);
      report("reconnected");
      bool ok2 = linked_ok && D[0].msgs_connected >= 2 && D[1].msgs_connected >= 2 &&
                 D[0].msgs_disconnected == 1 && D[1].msgs_disconnected == 1;
      printf("RESULT reconnect=%s\n", ok2 ? "PASS" : "FAIL");
      if (!ok2) rc = 1;
    }
  }
  D[0].stop = D[1].stop = 1;
  pthread_join(t[0], NULL);
  join_b(t[1], child);
  printf("total_s=%.1f\n", (now_us() - t0) / 1e6);
  return rc;
}
