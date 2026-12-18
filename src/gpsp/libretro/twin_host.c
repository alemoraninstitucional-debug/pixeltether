/* PixelTether twin host: owns the hidden GBA of a linked pair.
 *
 * The visible instance (the one the frontend loaded) creates a second copy
 * of this very library in a fresh dlmopen namespace. Each copy therefore has
 * its own globals, memory map and dynamic recompiler caches; nothing of the
 * emulated machine is shared. The two copies only talk through a
 * struct twin_port (twin_link.c), at cycle-defined boundaries.
 *
 * The hidden copy runs in its own thread, gated by the twin port: it can be
 * at most one slice ahead of the visible GBA, and it sleeps (futex) when it
 * has to wait, so an open frontend menu costs no CPU. */
#define _GNU_SOURCE
#include <link.h>
#include <unistd.h>
#include <elf.h>
#ifdef __GLIBC__
#include <gnu/libc-version.h>   /* glibc only: the twin is off on bionic (Android) */
#endif
#include "twin_host.h"
#include "replica_net.h"

#ifdef GPSP_TWIN
#include <dlfcn.h>
#include <sys/mman.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <dirent.h>
#include <sys/stat.h>
#include "../twin_link.h"
#include "../gpsp_config.h"

const char *replica_shadow_option(const char *key);
bool replica_dump_dir(char *out, size_t len);
void replica_log_line(const char *fmt, ...);
uint64_t retro_gpsp_twin_hash_of(const void *state);
size_t retro_gpsp_twin_state_used(const void *state, size_t *bson_len);
size_t retro_gpsp_twin_machine_size(void);

#define PADQ        512
#define HASH_EVERY  60
#define HASH_SLOTS  64

struct padq {
  pthread_mutex_t m;
  pthread_cond_t c;
  uint32_t frame[PADQ];
  uint16_t mask[PADQ];
  uint8_t valid[PADQ];
};

struct hash_rec {
  uint32_t frame;
  uint64_t hash;
  uint8_t have;
};

static struct {
  void *lib;
  void (*init)(void), (*deinit)(void), (*run)(void), (*unload)(void);
  bool (*load)(const struct retro_game_info *);
  void (*set_env)(retro_environment_t);
  void (*set_video)(retro_video_refresh_t);
  void (*set_audio)(retro_audio_sample_t);
  void (*set_batch)(retro_audio_sample_batch_t);
  void (*set_poll)(retro_input_poll_t);
  void (*set_input)(retro_input_state_t);
  void (*attach)(void *, unsigned);
  void (*set_hook)(uint32_t (*)(uint32_t));
  bool (*tload)(const void *, size_t);
  uint64_t (*thash)(void);
  int (*tengine)(void);
  bool (*tsave)(void *, size_t);
  void (*jit_region)(void *, size_t, void **);
  void (*ctype_init)(void);        /* the namespace libc's __ctype_init */
  void *hole;                      /* reservation next to the copy */
  size_t hole_size;

  enum twin_mode mode;
  retro_environment_t frontend_env;
  struct twin_net_hooks net;
  struct twin_port port;
  pthread_t thread;
  pthread_mutex_t run_lock;
  bool thread_up, initialized, loaded, open;
  volatile int quit;
  volatile int failed;
  bool engine_failed;
  char reason[96];

  unsigned vis_side, delay;
  uint32_t frame[2];               /* next frame number per side */
  struct padq q[2];
  volatile uint32_t pad2;          /* local mode: frontend pad 2 */
  struct hash_rec mine[2][HASH_SLOTS], theirs[2][HASH_SLOTS];
  pthread_mutex_t hash_lock;
  uint32_t hash_checks;
  uint32_t shadow_frames;
} th = { .run_lock = PTHREAD_MUTEX_INITIALIZER, .hash_lock = PTHREAD_MUTEX_INITIALIZER };

/* ---- input queues ------------------------------------------------------ */

static void padq_init(struct padq *q)
{
  memset(q, 0, sizeof(*q));
  pthread_mutex_init(&q->m, NULL);
  pthread_cond_init(&q->c, NULL);
}

static void padq_destroy(struct padq *q)
{
  pthread_mutex_destroy(&q->m);
  pthread_cond_destroy(&q->c);
}

static void padq_put(struct padq *q, uint32_t f, uint16_t mask)
{
  const unsigned i = f % PADQ;
  pthread_mutex_lock(&q->m);
  if (!(q->valid[i] && q->frame[i] == f)) {   /* first copy wins: duplicates are ignored */
    q->frame[i] = f;
    q->mask[i] = mask;
    q->valid[i] = 1;
    pthread_cond_broadcast(&q->c);
  }
  pthread_mutex_unlock(&q->m);
}

/* Lockstep never invents input: wait for the real value or give up on quit. */
static bool padq_get(struct padq *q, uint32_t f, uint16_t *mask)
{
  const unsigned i = f % PADQ;
  bool ok = false;
  pthread_mutex_lock(&q->m);
  while (!th.quit) {
    if (q->valid[i] && q->frame[i] == f) {
      *mask = q->mask[i];
      q->valid[i] = 0;
      ok = true;
      break;
    }
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_nsec += 20 * 1000 * 1000;
    if (ts.tv_nsec >= 1000000000) { ts.tv_sec++; ts.tv_nsec -= 1000000000; }
    pthread_cond_timedwait(&q->c, &q->m, &ts);
  }
  pthread_mutex_unlock(&q->m);
  return ok;
}

static void padq_wake(struct padq *q)
{
  pthread_mutex_lock(&q->m);
  pthread_cond_broadcast(&q->c);
  pthread_mutex_unlock(&q->m);
}

/* ---- failure handling -------------------------------------------------- */

static void mark_failed(const char *why)
{
  if (!__atomic_exchange_n(&th.failed, 1, __ATOMIC_SEQ_CST))
    snprintf(th.reason, sizeof(th.reason), "%s", why);
  th.quit = 1;
  twin_port_abort(&th.port);
  padq_wake(&th.q[0]);
  padq_wake(&th.q[1]);
}

/* ---- divergence checks ------------------------------------------------- */

/* Field diagnostic: every hashed state of the last two checks is kept, per
 * GBA, so the FIRST divergence can be written out (both GBAs, that check and
 * the previous one) for tools/pt_divdiff.py. The buffers live as long as the
 * core: a dump may still be writing while the pair is torn down. */
#define DIV_KEEP 2
static struct {
  uint8_t *buf[2][DIV_KEEP];
  uint32_t frame[2][DIV_KEEP];
  volatile uint8_t ok[2][DIV_KEEP];
  size_t size;
  volatile int pending, done;
  unsigned side;
  uint32_t frame_div;
  uint64_t mine, theirs;
  char why[96];
  int64_t deadline_ms;     /* fail anyway after this, even if a GBA has not reached the frame */
} dv;

static int64_t mono_ms(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static void div_alloc(void)
{
  const size_t n = retro_gpsp_twin_state_size();
  if (dv.size == n)
    return;
  for (unsigned s = 0; s < 2; s++)
    for (unsigned k = 0; k < DIV_KEEP; k++) {
      free(dv.buf[s][k]);
      dv.buf[s][k] = malloc(n);
      dv.ok[s][k] = 0;
    }
  dv.size = n;
}

/* Serialize a GBA into its slot and hash that very image. */
static uint64_t state_hash(unsigned s, uint32_t frame, bool (*save)(void *, size_t),
                           uint64_t (*fallback)(void))
{
  const unsigned k = (frame / HASH_EVERY) % DIV_KEEP;
  uint8_t *b = dv.buf[s][k];
  if (b && dv.size) {
    __atomic_store_n(&dv.ok[s][k], 0, __ATOMIC_RELEASE);
    if (save(b, dv.size)) {
      /* tests only (tools/t_divdump.sh): PIXELTETHER_TEST_DIVERGE=<frame> alters
       * one byte of the hidden GBA's save memory image at that check */
      const char *td = getenv("PIXELTETHER_TEST_DIVERGE");
      if (td && s != th.vis_side && frame == (uint32_t)atoi(td))
        b[retro_gpsp_twin_machine_size() + 0x10] ^= 0x5A;   /* in the save memory */
      dv.frame[s][k] = frame;
      __atomic_store_n(&dv.ok[s][k], 1, __ATOMIC_RELEASE);
      return retro_gpsp_twin_hash_of(b);
    }
  }
  return fallback();
}

static void div_write(const char *dir, unsigned s, uint32_t f, const char *role, FILE *info)
{
  for (unsigned k = 0; k < DIV_KEEP; k++) {
    if (!__atomic_load_n(&dv.ok[s][k], __ATOMIC_ACQUIRE) || dv.frame[s][k] != f)
      continue;
    char path[600];
    size_t bson = 0;
    retro_gpsp_twin_state_used(dv.buf[s][k], &bson);
    snprintf(path, sizeof(path), "%s/gba%u_%s_f%u.bin", dir, s, role, f);
    FILE *o = fopen(path, "wb");
    if (!o)
      return;
    /* BSON document (no padding), then the save memory */
    size_t ok = fwrite(dv.buf[s][k], 1, bson, o);
    ok += fwrite(dv.buf[s][k] + retro_gpsp_twin_machine_size(), 1, dv.size - retro_gpsp_twin_machine_size(), o);
    fclose(o);
    if (info)
      fprintf(info, "gba%u_%s_f%u.bin: gba %u (%s) at frame %u, %zu bytes, fnv64 %016llx\n", s, role, f,
              s, !strcmp(role, "vis") ? "played on this console" : "hidden copy of the other console's GBA",
              f, ok, (unsigned long long)retro_gpsp_twin_hash_of(dv.buf[s][k]));
    return;
  }
}

/* First divergence of this core load: both GBAs at that check and the one before. */
static void div_dump(void)
{
  char dir[512];
  if (__atomic_exchange_n(&dv.done, 1, __ATOMIC_SEQ_CST))
    return;
  if (!dv.size || !replica_dump_dir(dir, sizeof(dir)))
    return;
  DIR *d = opendir(dir);                  /* replace an older dump: our own files only */
  if (d) {
    struct dirent *e;
    while ((e = readdir(d))) {
      const size_t n = strlen(e->d_name);
      if ((!strncmp(e->d_name, "gba", 3) && n > 4 && !strcmp(e->d_name + n - 4, ".bin")) ||
          !strcmp(e->d_name, "info.txt")) {
        char p[800];
        snprintf(p, sizeof(p), "%s/%s", dir, e->d_name);
        unlink(p);
      }
    }
    closedir(d);
  }
  char ip[600];
  snprintf(ip, sizeof(ip), "%s/info.txt", dir);
  FILE *info = fopen(ip, "w");
  if (info) {
    fprintf(info, "PixelTether gpSP divergence dump\n"
            "reason: divergence: gba %u frame %u\n"
            "this console plays gba %u; gba %u here is its hidden copy of the other console's GBA\n"
            "hash at frame %u: this console %016llx, other console %016llx\n"
            "compare with the other console's dump: python3 tools/pt_divdiff.py <this dir> <other dir>\n",
            dv.side, dv.frame_div, th.vis_side, th.vis_side ^ 1, dv.frame_div,
            (unsigned long long)dv.mine, (unsigned long long)dv.theirs);
  }
  const uint32_t f = dv.frame_div;
  for (unsigned s = 0; s < 2; s++) {
    const char *role = s == th.vis_side ? "vis" : "hid";
    div_write(dir, s, f, role, info);
    if (f >= HASH_EVERY)
      div_write(dir, s, f - HASH_EVERY, role, info);
  }
  if (info)
    fclose(info);
  replica_log_line("divergence dump written to %s", dir);
}

static bool slot_has(unsigned s, uint32_t f)
{
  for (unsigned k = 0; k < DIV_KEEP; k++)
    if (__atomic_load_n(&dv.ok[s][k], __ATOMIC_ACQUIRE) && dv.frame[s][k] == f)
      return true;
  return false;
}

/* A divergence is pending: dump once both GBAs have the failing check (or
 * the deadline passed), then end the pair. Any thread. */
static void div_check(void)
{
  if (!__atomic_load_n(&dv.pending, __ATOMIC_ACQUIRE) || th.failed)
    return;
  if (!(slot_has(0, dv.frame_div) && slot_has(1, dv.frame_div)) && mono_ms() < dv.deadline_ms)
    return;
  div_dump();
  mark_failed(dv.why);
}

void twin_host_poll(void)
{
  if (th.open)
    div_check();
}

static void record_hash(struct hash_rec table[2][HASH_SLOTS], unsigned side,
                        uint32_t frame, uint64_t hash)
{
  struct hash_rec *r = &table[side][(frame / HASH_EVERY) % HASH_SLOTS];
  r->frame = frame;
  r->hash = hash;
  r->have = 1;
}

static void compare_hash(unsigned side, uint32_t frame)
{
  const unsigned i = (frame / HASH_EVERY) % HASH_SLOTS;
  struct hash_rec *a = &th.mine[side][i], *b = &th.theirs[side][i];
  if (a->have && b->have && a->frame == frame && b->frame == frame) {
    th.hash_checks++;
    if (a->hash != b->hash) {
      char why[96];
      snprintf(why, sizeof(why), "divergence: gba %u frame %u", side, frame);
      if (!dv.pending && dv.size && !dv.done) {
        /* first divergence: let the other GBA of this console reach the same
         * check (a few frames at most) so the dump has both, then fail */
        dv.side = side;
        dv.frame_div = frame;
        dv.mine = a->hash;
        dv.theirs = b->hash;
        snprintf(dv.why, sizeof(dv.why), "%s", why);
        dv.deadline_ms = mono_ms() + 1000;
        __atomic_store_n(&dv.pending, 1, __ATOMIC_RELEASE);
      } else if (!dv.pending)
        mark_failed(why);
    }
  }
}

static void local_hash(unsigned side, uint32_t frame, uint64_t hash)
{
  pthread_mutex_lock(&th.hash_lock);
  record_hash(th.mine, side, frame, hash);
  compare_hash(side, frame);
  pthread_mutex_unlock(&th.hash_lock);
  if (th.net.send_hash)
    th.net.send_hash(th.net.ctx, side, frame, hash);
  div_check();
}

void twin_host_remote_hash(unsigned side, uint32_t frame, uint64_t hash)
{
  if (!th.open || side > 1)
    return;
  pthread_mutex_lock(&th.hash_lock);
  record_hash(th.theirs, side, frame, hash);
  compare_hash(side, frame);
  pthread_mutex_unlock(&th.hash_lock);
  div_check();
}

/* ---- pad hooks (called from the respective instance's update_input) ----- */

uint32_t gpsp_frontend_pad(unsigned port);

static uint32_t visible_pad_hook(uint32_t local_mask)
{
  const unsigned s = th.vis_side;
  if (th.mode == TWIN_MODE_LOCAL) {
    th.pad2 = gpsp_frontend_pad(1);
    th.frame[s]++;
    return local_mask;
  }
  const uint32_t f = th.frame[s]++;
  const uint32_t due = f + th.delay;
  padq_put(&th.q[s], due, (uint16_t)local_mask);
  if (th.net.send_input)
    th.net.send_input(th.net.ctx, s, due, (uint16_t)local_mask);
  uint16_t m = 0;
  if (!padq_get(&th.q[s], f, &m))
    return 0;
  return m;
}

static uint32_t shadow_pad_hook(uint32_t ignored)
{
  (void)ignored;
  const unsigned s = th.vis_side ^ 1;
  if (th.mode == TWIN_MODE_LOCAL) {
    th.frame[s]++;
    return th.pad2;
  }
  const uint32_t f = th.frame[s]++;
  uint16_t m = 0;
  if (!padq_get(&th.q[s], f, &m))
    return 0;
  return m;
}

void twin_host_push_remote(unsigned side, uint32_t frame, uint16_t mask)
{
  if (th.open && side < 2 && side != th.vis_side)
    padq_put(&th.q[side], frame, mask);
}

/* ---- hidden instance environment -------------------------------------- */

static retro_time_t twin_time_usec(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (retro_time_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

static uint64_t perf_features(void) { return 0; }
static retro_perf_tick_t perf_counter(void) { return 0; }
static void perf_noop(struct retro_perf_counter *c) { (void)c; }
static void perf_log(void) {}

static bool shadow_env(unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *var = data;
    if (!var || !var->key)
      return false;
    if (!strcmp(var->key, "gpsp_internal_shadow")) { var->value = "enabled"; return true; }
    if (!strcmp(var->key, "gpsp_serial")) { var->value = "mul_generic"; return true; }
    if (!strcmp(var->key, "gpsp_rtc_time_source")) { var->value = "deterministic"; return true; }
    if (!strcmp(var->key, "gpsp_frameskip")) { var->value = "disabled"; return true; }
    if (th.mode == TWIN_MODE_REPLICA) {
      /* The hidden GBA belongs to the other player: use their options. */
      const char *v = replica_shadow_option(var->key);
      if (v) { var->value = v; return true; }
    }
    /* Everything else follows the visible instance, so both GBAs run with
     * the same emulation settings (including the recompiler). */
    return th.frontend_env && th.frontend_env(cmd, data);
  }
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
    return th.frontend_env && th.frontend_env(cmd, data);
  case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
    *(int *)data = 0;
    return true;
  case RETRO_ENVIRONMENT_GET_PERF_INTERFACE: {
    struct retro_perf_callback *p = data;
    p->get_time_usec = twin_time_usec;
    p->get_cpu_features = perf_features;
    p->get_perf_counter = perf_counter;
    p->perf_register = perf_noop;
    p->perf_start = perf_noop;
    p->perf_stop = perf_noop;
    p->perf_log = perf_log;
    return true;
  }
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
    return true;
  default:
    /* No saves, no messages, no rumble, no netplay for the hidden GBA. */
    return false;
  }
}

static void silent_video(const void *d, unsigned w, unsigned h, size_t p)
{ (void)d; (void)w; (void)h; (void)p; }
static void silent_audio(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t silent_batch(const int16_t *d, size_t n) { (void)d; return n; }
static void silent_poll(void) {}
static int16_t silent_input(unsigned a, unsigned b, unsigned c, unsigned d)
{ (void)a; (void)b; (void)c; (void)d; return 0; }

/* Developer aid: PIXELTETHER_DUMP_DIR=<dir> writes every hashed state of
 * the first 300 frames so a divergence can be diffed field by field. */
static void debug_dump(const char *role, unsigned side, uint32_t frame,
                       bool (*save)(void *, size_t))
{
  const char *dir = getenv("PIXELTETHER_DUMP_DIR");
  if (!dir || frame > 300)
    return;
  const size_t n = retro_gpsp_twin_state_size();
  void *buf = malloc(n);
  if (buf && save(buf, n)) {
    char path[512];
    snprintf(path, sizeof(path), "%s/%s_s%u_f%u.bin", dir, role, side, frame);
    FILE *f = fopen(path, "wb");
    if (f) { fwrite(buf, 1, n, f); fclose(f); }
  }
  free(buf);
}

/* ---- hidden instance thread -------------------------------------------- */

static void *shadow_main(void *unused)
{
  (void)unused;
  if (th.ctype_init)
    th.ctype_init();    /* this thread's ctype TLS in the copy's own libc */
  const unsigned s = th.vis_side ^ 1;
  while (!th.quit) {
    th.run();
    th.shadow_frames++;
    const uint32_t done = th.frame[s];      /* frames completed so far */
    if (th.mode == TWIN_MODE_REPLICA && done <= 64 && !th.quit)
      debug_dump("hid", s, done, th.tsave);
    if (th.mode == TWIN_MODE_REPLICA && done % HASH_EVERY == 0 && !th.quit)
      local_hash(s, done, state_hash(s, done, th.tsave, th.thash));
  }
  return NULL;
}

/* ---- lifecycle --------------------------------------------------------- */

/* glibc < 2.34 never reuses a dlmopen namespace: each LM_ID_NEWLM is new and
 * the static TLS surplus is exhausted after ~10 of them ("cannot allocate
 * memory in static TLS block", reproduced with tests/pt_nsloop.c on glibc
 * 2.28). There the hidden copy is parked between sessions instead of closed.
 * PIXELTETHER_PARK=1|0 forces either behaviour (tests). */
#ifndef MAP_FIXED_NOREPLACE
#define MAP_FIXED_NOREPLACE 0x100000
#endif
static void *parked_lib;
static void *parked_hole;          /* JIT range of the parked copy, PROT_NONE */

/* Post-load image of the writable, file-backed data of the hidden copy
 * (everything after RELRO): restored when parking. */
static struct { uintptr_t addr; size_t len; void *copy; } pristine[4];
static unsigned npristine;

static bool lib_phdrs(void *lib, struct link_map **lmo, const ElfW(Phdr) **pho, unsigned *n)
{
  struct link_map *lm = NULL;
  if (dlinfo(lib, RTLD_DI_LINKMAP, &lm) || !lm)
    return false;
  const ElfW(Ehdr) *eh = (const ElfW(Ehdr) *)lm->l_addr;
  if (memcmp(eh->e_ident, ELFMAG, SELFMAG))
    return false;
  *lmo = lm;
  *pho = (const ElfW(Phdr) *)(lm->l_addr + eh->e_phoff);
  *n = eh->e_phnum;
  return true;
}

static void snapshot_data(void *lib)
{
  struct link_map *lm;
  const ElfW(Phdr) *ph;
  unsigned n;
  const uintptr_t pg = (uintptr_t)sysconf(_SC_PAGESIZE);
  uintptr_t relro_end = 0;
  for (unsigned i = 0; i < npristine; i++)
    free(pristine[i].copy);
  npristine = 0;
  if (!lib_phdrs(lib, &lm, &ph, &n))
    return;
  for (unsigned i = 0; i < n; i++)
    if (ph[i].p_type == PT_GNU_RELRO)
      relro_end = (lm->l_addr + ph[i].p_vaddr + ph[i].p_memsz) & ~(pg - 1);
  for (unsigned i = 0; i < n && npristine < 4; i++) {
    if (ph[i].p_type != PT_LOAD || !(ph[i].p_flags & PF_W) || !ph[i].p_filesz)
      continue;
    uintptr_t a = lm->l_addr + ph[i].p_vaddr, b = a + ph[i].p_filesz;
    if (relro_end > a)
      a = relro_end < b ? relro_end : b;       /* read-only after relocation */
    if (b <= a)
      continue;
    void *c = malloc(b - a);
    if (!c)
      continue;
    memcpy(c, (void *)a, b - a);
    pristine[npristine].addr = a;
    pristine[npristine].len = b - a;
    pristine[npristine].copy = c;
    npristine++;
  }
}

static size_t restore_data(void)
{
  size_t n = 0;
  for (unsigned i = 0; i < npristine; i++) {
    memcpy((void *)pristine[i].addr, pristine[i].copy, pristine[i].len);
    n += pristine[i].len;
  }
  return n;
}
static bool must_park(void)
{
  const char *e = getenv("PIXELTETHER_PARK");
  if (e && *e)
    return *e == '1';
  /* Every glibc: a dlclose()d namespace keeps its libc heap (leak per session), and
   * glibc < 2.34 cannot even reuse namespaces. */
  return true;
}

/* Return the parked copy's zero-initialised memory (.bss, which also holds
 * the static JIT cache) to the kernel: MADV_DONTNEED on private anonymous
 * pages makes them read back as zeros, i.e. exactly the state after a fresh
 * load. File-backed .data is left alone (it holds relocated pointers). */
static size_t scrub_bss(void *lib)
{
  struct link_map *lm = NULL;
  if (dlinfo(lib, RTLD_DI_LINKMAP, &lm) || !lm)
    return 0;
  const ElfW(Ehdr) *eh = (const ElfW(Ehdr) *)lm->l_addr;
  if (memcmp(eh->e_ident, ELFMAG, SELFMAG))
    return 0;
  const ElfW(Phdr) *ph = (const ElfW(Phdr) *)(lm->l_addr + eh->e_phoff);
  const uintptr_t pg = (uintptr_t)sysconf(_SC_PAGESIZE);
  size_t freed = 0;
  for (unsigned i = 0; i < eh->e_phnum; i++) {
    if (ph[i].p_type != PT_LOAD || !(ph[i].p_flags & PF_W) || ph[i].p_memsz <= ph[i].p_filesz)
      continue;
    uintptr_t b0 = lm->l_addr + ph[i].p_vaddr + ph[i].p_filesz;
    uintptr_t b1 = lm->l_addr + ph[i].p_vaddr + ph[i].p_memsz;
    uintptr_t a0 = (b0 + pg - 1) & ~(pg - 1);
    uintptr_t a1 = (b1 + pg - 1) & ~(pg - 1);
    memset((void *)b0, 0, (a0 < b1 ? a0 : b1) - b0);       /* partial first page */
    if (a1 > a0 && !madvise((void *)a0, a1 - a0, MADV_DONTNEED))
      freed += a1 - a0;
  }
  int (*trim)(size_t) = (int (*)(size_t))dlsym(lib, "malloc_trim");
  if (trim)
    trim(0);
  return freed;
}

/* Give back the part of the reservation the copy's JIT cache did not take
 * (the cache itself is unmapped by the copy's retro_deinit). */
static void release_hole(void)
{
  if (!th.hole)
    return;
  void *used = NULL;
  if (th.jit_region)
    th.jit_region(NULL, 0, &used);
  const uintptr_t h0 = (uintptr_t)th.hole, h1 = h0 + th.hole_size;
  const uintptr_t u0 = (uintptr_t)used;
  if (used && u0 >= h0 && u0 < h1) {
    const size_t jit = ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE;
    if (u0 > h0)
      munmap(th.hole, u0 - h0);
    if (u0 + jit < h1)
      munmap((void *)(u0 + jit), h1 - (u0 + jit));
  } else {
    munmap(th.hole, th.hole_size);
  }
  th.hole = NULL;
}

static void destroy(void)
{
  release_hole();
  if (th.thread_up) {
    th.quit = 1;
    twin_port_abort(&th.port);
    padq_wake(&th.q[0]);
    padq_wake(&th.q[1]);
    pthread_join(th.thread, NULL);
    th.thread_up = false;
  }
  retro_gpsp_twin_set_pad_hook(NULL);
  retro_gpsp_twin_detach();
  if (th.loaded)
    th.unload();
  void *jit_used = NULL;
  if (th.initialized && th.jit_region)
    th.jit_region(NULL, 0, &jit_used);
  if (th.initialized)
    th.deinit();               /* unmaps the copy's JIT cache */
  if (th.lib) {
    if (must_park()) {
      const size_t jit = ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE;
      if (jit_used && !parked_hole) {
        void *r = mmap(jit_used, jit, PROT_NONE,
                       MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED_NOREPLACE, -1, 0);
        if (r == jit_used)
          parked_hole = r;
        else if (r != MAP_FAILED)
          munmap(r, jit);      /* kernel < 4.17 treated it as a hint elsewhere */
      }
      size_t n = scrub_bss(th.lib);
      size_t d = restore_data();
      parked_lib = th.lib;
      if (getenv("PIXELTETHER_DEBUG"))
        fprintf(stderr, "[twin] hidden GBA parked, %zu KiB returned, %zu KiB data restored\n",
                n >> 10, d >> 10);
    } else
      dlclose(th.lib);
  }
  padq_destroy(&th.q[0]);
  padq_destroy(&th.q[1]);
  th.lib = NULL;
  th.loaded = th.initialized = th.open = false;
}

bool twin_host_open(enum twin_mode mode, const struct twin_shadow_spec *spec,
                    retro_environment_t frontend_env,
                    const struct twin_net_hooks *net)
{
  Dl_info self;
  if (th.open || !spec || !spec->rom_path)
    return false;

  memset(&th.port, 0, sizeof(th.port));
  memset(th.mine, 0, sizeof(th.mine));
  memset(th.theirs, 0, sizeof(th.theirs));
  th.lib = NULL;
  th.thread_up = th.initialized = th.loaded = false;
  th.quit = 0;
  th.failed = 0;
  th.reason[0] = 0;
  th.mode = mode;
  th.frontend_env = frontend_env;
  memset(&th.net, 0, sizeof(th.net));
  if (net)
    th.net = *net;
  th.vis_side = spec->visible_side & 1;
  th.delay = spec->input_delay;
  th.frame[0] = th.frame[1] = 0;
  th.pad2 = 0;
  th.hash_checks = 0;
  th.engine_failed = false;
  th.shadow_frames = 0;
  if (mode == TWIN_MODE_REPLICA)
    div_alloc();
  dv.pending = 0;
  for (unsigned s = 0; s < 2; s++)
    for (unsigned k = 0; k < DIV_KEEP; k++)
      dv.ok[s][k] = 0;
  padq_init(&th.q[0]);
  padq_init(&th.q[1]);
  th.open = true;   /* destroy() is valid from here on */

  if (!dladdr((const void *)twin_host_open, &self) || !self.dli_fname) {
    snprintf(th.reason, sizeof(th.reason), "dladdr failed");
    goto fail;
  }
  {
    /* The recompiler's cache must sit within branch range of the copy's
     * code (+/-128 MB on ARM64). Keep a hole reserved while the copy is
     * mapped, so the loader places it right next to the hole, then free the
     * hole for the cache. Works with top-down and legacy bottom-up layouts. */
    th.hole = NULL;
    if (parked_lib) {                /* reuse the namespace of a parked copy */
      th.lib = parked_lib;
      parked_lib = NULL;
      if (parked_hole) {             /* its cache goes back where it was */
        th.hole = parked_hole;
        th.hole_size = ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE;
        parked_hole = NULL;
      }
    } else {
      th.hole_size = 64u << 20;
      th.hole = mmap(NULL, th.hole_size, PROT_NONE,
                     MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
      if (th.hole == MAP_FAILED)
        th.hole = NULL;
      th.lib = dlmopen(LM_ID_NEWLM, self.dli_fname, RTLD_NOW | RTLD_LOCAL);
      if (th.lib && must_park())
        snapshot_data(th.lib);            /* pristine image for later parking */
      if (th.lib) {
        /* one malloc arena in the copy's libc: threads made by the main libpthread
         * never release theirs there, so each session would add a 64 MiB arena */
        int (*mo)(int, int) = (int (*)(int, int))dlsym(th.lib, "mallopt");
        if (mo)
          mo(-8 /* M_ARENA_MAX */, 1);
      }
    }
  }
  if (!th.lib) {
    snprintf(th.reason, sizeof(th.reason), "dlmopen: %.80s", dlerror());
    goto fail;
  }
#define RESOLVE(m, s) do { *(void **)&th.m = dlsym(th.lib, s); \
    if (!th.m) { snprintf(th.reason, sizeof(th.reason), "missing %s", s); goto fail; } } while (0)
  RESOLVE(init, "retro_init");
  RESOLVE(deinit, "retro_deinit");
  RESOLVE(run, "retro_run");
  RESOLVE(unload, "retro_unload_game");
  RESOLVE(load, "retro_load_game");
  RESOLVE(set_env, "retro_set_environment");
  RESOLVE(set_video, "retro_set_video_refresh");
  RESOLVE(set_audio, "retro_set_audio_sample");
  RESOLVE(set_batch, "retro_set_audio_sample_batch");
  RESOLVE(set_poll, "retro_set_input_poll");
  RESOLVE(set_input, "retro_set_input_state");
  RESOLVE(attach, "retro_gpsp_twin_attach");
  RESOLVE(set_hook, "retro_gpsp_twin_set_pad_hook");
  RESOLVE(tload, "retro_gpsp_twin_load");
  RESOLVE(thash, "retro_gpsp_twin_hash");
  RESOLVE(tengine, "retro_gpsp_twin_engine");
  RESOLVE(tsave, "retro_gpsp_twin_save");
  RESOLVE(jit_region, "retro_gpsp_twin_jit_region");
#undef RESOLVE
  th.ctype_init = (void (*)(void))dlsym(th.lib, "__ctype_init");
  if (getenv("PIXELTETHER_DEBUG")) {
    struct link_map *lm_ = NULL;
    if (!dlinfo(th.lib, RTLD_DI_LINKMAP, &lm_) && lm_)
      fprintf(stderr, "[twin] hidden copy base %#lx (%s)\n", (unsigned long)lm_->l_addr,
              th.hole ? "hole" : "no hole");
  }

  th.set_env(shadow_env);
  th.set_video(silent_video);
  th.set_audio(silent_audio);
  th.set_batch(silent_batch);
  th.set_poll(silent_poll);
  th.set_input(silent_input);
  if (th.hole)
    th.jit_region(th.hole, th.hole_size, NULL);
  th.init();
  release_hole();
  th.initialized = true;
  {
    struct retro_game_info gi = { spec->rom_path, NULL, 0, NULL };
    if (!th.load(&gi)) {
      snprintf(th.reason, sizeof(th.reason), "hidden GBA could not load the ROM");
      goto fail;
    }
  }
  th.loaded = true;

  /* Replica: every copy starts from the very same serialized states, the
   * visible GBA included, so all dynarec caches start empty and evolve
   * identically on both devices. */
  if (spec->state && !th.tload(spec->state, spec->state_size)) {
    snprintf(th.reason, sizeof(th.reason), "hidden GBA rejected the state");
    goto fail;
  }
  /* Both copies of a GBA must run the same engine, or they drift apart.
   * Its owner announced the engine it really runs (gpsp_drc option). */
  if (mode == TWIN_MODE_REPLICA) {
    const char *want = replica_shadow_option("gpsp_drc");
    const int want_drc = want && !strcmp(want, "enabled");
    if (th.tengine() != want_drc) {
      th.engine_failed = true;
      snprintf(th.reason, sizeof(th.reason), "hidden GBA cannot run the %s",
               want_drc ? "recompiler" : "interpreter");
      goto fail;
    }
  }
  if (spec->own_state && !retro_gpsp_twin_load(spec->own_state, spec->own_state_size)) {
    snprintf(th.reason, sizeof(th.reason), "visible GBA rejected its state");
    goto fail;
  }

  for (unsigned f = 0; mode == TWIN_MODE_REPLICA && f < th.delay; f++) {
    padq_put(&th.q[0], f, 0);
    padq_put(&th.q[1], f, 0);
  }

  twin_port_init(&th.port);
  th.port.rfu = spec->rfu ? 1u : 0u;
  th.attach(&th.port, th.vis_side ^ 1);
  th.set_hook(shadow_pad_hook);
  retro_gpsp_twin_attach(&th.port, th.vis_side);
  retro_gpsp_twin_set_pad_hook(visible_pad_hook);

  if (mode == TWIN_MODE_REPLICA) {
    debug_dump("vis", th.vis_side, 0, retro_gpsp_twin_save);
    debug_dump("hid", th.vis_side ^ 1, 0, th.tsave);
  }
  if (pthread_create(&th.thread, NULL, shadow_main, NULL)) {
    snprintf(th.reason, sizeof(th.reason), "thread creation failed");
    goto fail;
  }
  th.thread_up = true;
  return true;

fail:
  {
    char keep[96];
    snprintf(keep, sizeof(keep), "%s", th.reason);
    destroy();
    snprintf(th.reason, sizeof(th.reason), "%s", keep);
  }
  return false;
}

/* Safe from any thread: waits until the visible GBA is between frames. */
void twin_host_close(const char *reason)
{
  if (!th.open)
    return;
  if (reason && !th.failed)
    mark_failed(reason);
  else {
    th.quit = 1;
    twin_port_abort(&th.port);
  }
  pthread_mutex_lock(&th.run_lock);
  if (th.open)
    destroy();
  pthread_mutex_unlock(&th.run_lock);
}

bool twin_host_active(void) { return th.open; }
bool twin_host_engine_failed(void) { return th.engine_failed; }
bool twin_host_failed(void) { return th.failed != 0; }
const char *twin_host_reason(void) { return th.reason; }

void twin_host_frame_begin(void)
{
  pthread_mutex_lock(&th.run_lock);
}

void twin_host_frame_end(void)
{
  if (th.open && th.mode == TWIN_MODE_REPLICA && !th.quit) {
    const unsigned s = th.vis_side;
    const uint32_t done = th.frame[s];
    if (done <= 64)
      debug_dump("vis", s, done, retro_gpsp_twin_save);
    if (done % HASH_EVERY == 0)
      local_hash(s, done, state_hash(s, done, retro_gpsp_twin_save, retro_gpsp_twin_hash));
  }
  /* The cable was cut from inside the frame (abort or divergence): finish
   * tearing the pair down now that the visible GBA is between frames. */
  if (th.open && (th.quit || !twin_active()))
    destroy();
  pthread_mutex_unlock(&th.run_lock);
}

void twin_host_stats(char *buf, size_t len)
{
  snprintf(buf, len, "open=%d mode=%d side=%u frames=%u/%u shadow=%u exch=%llu spin=%llu sleeps=%llu hashes=%u failed=%d reason=%s",
           th.open, th.mode, th.vis_side, th.frame[0], th.frame[1], th.shadow_frames,
           (unsigned long long)th.port.exchanges, (unsigned long long)th.port.spin_hits,
           (unsigned long long)th.port.sleeps, th.hash_checks, th.failed, th.reason);
}
#endif
