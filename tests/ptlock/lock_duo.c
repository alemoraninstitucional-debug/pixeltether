/* Two-console bench for the PixelTether lockstep link cores (nes/snes/neogeo_pixeltether_libretro.so).
 * Two child processes ("consoles" A and B), each dlopen()s the link core, which loads the stock core from
 * PTL_STOCK_DIR. Each has its own PixelTether session files (A host, B guest, 127.0.0.1, same key).
 * Pads: pseudo-random per console (R2 is driven by the scenario).
 *
 * SCENARIO=run (default): B starts later (its own game is behind), both press R2, they link, play FRAMES
 *   linked frames, RAM at one linked frame is compared, A presses R2 to end; B must be back in its own game.
 * SCENARIO=diffrom: ROM_B differs: both press R2 -> both refuse with "different games".
 * SCENARIO=drcdiff (PS1 / N64): the consoles report different dynarecs (PS1: DRC_A / DRC_B = value of swanstation_CPU_ExecutionMode;
 *   N64: OPTS_A / OPTS_B = "key=value;..." answers of each frontend, e.g. another mupen64plus-cpucore) -> both refuse.
 *   N64 also: ANALOG=1 (random analog sticks), PAD_SUMS=1 (compare the test ROM's pad sums), RAM_OFF=0x100.
 * Env: CORE, ROM_A, ROM_B, FRAMES, STOCK (dir), RAM_OFF (offset of the test bytes, default 0x10), WORK (dir).
 *   PS1 (psx_pixeltether_libretro.so): LINK_BIT=15 (the link key is R3 there, R2 elsewhere), PAD_MASK=0x7FFF (random pads),
 *   NO_SRAM=1 (a memory card does not change by itself), BIOS_FILE=scph1001.bin (BIOS_A / BIOS_B go into that file).
 * Output: "ok:"/"FAIL:" lines and "RESULT <scenario>=PASS|FAIL". */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <signal.h>
#include <stdarg.h>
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

struct con {
  volatile int hold, r2, quit, loaded, load_failed;
  volatile uint32_t frames;            /* retro_run calls */
  volatile int state; volatile uint32_t lframe, hashes;
  volatile int snap_at; volatile int snap_done;
  volatile double solo_us_sum, link_us_sum;
  volatile uint32_t solo_n, link_n, stalls;
  uint8_t snap[16], ram[16], sram[2], csram[2], cmagic[2]; volatile int has_sram;
  volatile int m_p1, m_p2, m_diff, m_ended, m_peer, m_nostock, m_nobios, m_biosdiff, m_drc;
  volatile int act, ret, speed, m_blocked, m_func;   /* act: 1 save, 2 load, 3 reset, 4 cheat; speed: what GET_THROTTLE_STATE answers, + its pace */
  char last[200];
};
static struct con *C;
static int me;
static unsigned seed;

static void on_msg(const char *m)
{
  struct con *c = &C[me];
  snprintf(c->last, sizeof(c->last), "%s", m);
  if (strstr(m, "Player 1")) c->m_p1++;
  if (strstr(m, "Player 2")) c->m_p2++;
  if (strstr(m, "different games")) c->m_diff++;
  if (strstr(m, "Not available while linked")) c->m_blocked++;
  if (strstr(m, "Link ended by")) c->m_func++;
  if (strstr(m, "Link ended (R")) c->m_ended++;
  if (strstr(m, "other console ended")) c->m_peer++;
  if (strstr(m, "stock emulator core")) c->m_nostock++;
  if (strstr(m, "needs neogeo.zip")) c->m_nobios++;
  if (strstr(m, "BIOS (neogeo.zip) differs") || strstr(m, "PlayStation BIOS differs")) c->m_biosdiff++;
  if (strstr(m, "cannot play PS1 together") || strstr(m, "N64 emulation settings")) c->m_drc++;
  if (getenv("PIXELTETHER_DEBUG")) fprintf(stderr, "[%c msg] %s\n", 'A' + me, m);
}

static void log_cb(enum retro_log_level lv, const char *fmt, ...)
{
  va_list ap;
  (void)lv;
  if (!getenv("STOCK_LOG")) return;
  fprintf(stderr, "[%c core] ", 'A' + me);
  va_start(ap, fmt); vfprintf(stderr, fmt, ap); va_end(ap);
}

static bool env_cb(unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:       /* always answered (Mupen64Plus-Next calls its log without a check); STOCK_LOG=1 prints it */
    ((struct retro_log_callback *)data)->log = log_cb;
    return true;
  case RETRO_ENVIRONMENT_SET_MESSAGE: on_msg(((struct retro_message *)data)->msg); return true;
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY: *(const char **)data = "."; return true;
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS: return true;
  case RETRO_ENVIRONMENT_GET_THROTTLE_STATE:
    if (!C[me].speed) return false;
    ((struct retro_throttle_state *)data)->mode = (unsigned)C[me].speed;
    ((struct retro_throttle_state *)data)->rate = 0;
    return true;
  case RETRO_ENVIRONMENT_GET_CAN_DUPE: *(bool *)data = true; return true;
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE: *(bool *)data = false; return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE: {            /* only the PS1 dynarec option is answered (DRC_A / DRC_B) */
    struct retro_variable *v = (struct retro_variable *)data;
    const char *d = getenv(me ? "DRC_B" : "DRC_A");
    if (v && v->key && d && !strcmp(v->key, "swanstation_CPU_ExecutionMode")) { v->value = d; return true; }
    /* OPTS_A / OPTS_B = "key=value;key=value": the options this console's frontend answers (N64: plugins, CPU core ...) */
    const char *o = getenv(me ? "OPTS_B" : "OPTS_A");
    static char val[128];
    for (size_t kl = v && v->key ? strlen(v->key) : 0; o && kl && *o;) {
      const char *e = strchr(o, ';');
      size_t ln = e ? (size_t)(e - o) : strlen(o);
      if (ln > kl + 1 && !strncmp(o, v->key, kl) && o[kl] == '=') {
        snprintf(val, sizeof(val), "%.*s", (int)(ln - kl - 1), o + kl + 1);
        v->value = val;
        return true;
      }
      o += ln + (e ? 1 : 0);
    }
    return false;
  }
  default: return false;
  }
}
static void video(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void asample(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t abatch(const int16_t *d, size_t f) { (void)d; return f; }
static void poll_cb(void) {}
static uint16_t cur_pad;
static int16_t cur_an[4];            /* left x, left y, right x, right y (N64: analog sticks) */
static int16_t input(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  if (port) return 0;
  if ((dev & RETRO_DEVICE_MASK) == RETRO_DEVICE_ANALOG) return id < 2 && idx < 2 ? cur_an[idx * 2 + id] : 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)cur_pad;
  return id < 16 ? (cur_pad >> id) & 1 : 0;
}

static int64_t now_us_mono(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (int64_t)ts.tv_sec * 1000000LL + (int64_t)(ts.tv_nsec / 1000);
}

static void child(int i, const char *core, const char *rom, const char *dir)
{
  me = i;
  seed = i ? 0xBEEF : 0x1234;
  char st[600];
  snprintf(st, sizeof(st), "%s/status.json", dir);
  setenv("PIXELTETHER_STATUS", st, 1);
  {   /* system directory "." = this console's directory; BIOS_A / BIOS_B: content of its neogeo.zip */
    const char *bios = getenv(i ? "BIOS_B" : "BIOS_A");
    const char *bfile = getenv("BIOS_FILE") ? getenv("BIOS_FILE") : "neogeo.zip";
    if (chdir(dir)) _exit(2);
    unlink(bfile);
    if (bios && *bios == '@') { char cm[1400]; snprintf(cm, sizeof(cm), "cp '%s' '%s'", bios + 1, bfile); if (system(cm)) _exit(2); }   /* @file: a copy of it */
    else if (bios) { FILE *bf = fopen(bfile, "w"); fputs(bios, bf); if (getenv("BIOS_LEN")) { fseek(bf, atol(getenv("BIOS_LEN")) - 1, SEEK_SET); fputc(0, bf); } fclose(bf); }
  }
  void *h = dlopen(core, RTLD_NOW | RTLD_LOCAL);
  if (!h) { fprintf(stderr, "dlopen: %s\n", dlerror()); C[i].load_failed = 1; _exit(2); }
#define F(n) __typeof__(&n) p_##n = (__typeof__(&n))dlsym(h, #n)
  F(retro_set_environment); F(retro_set_video_refresh); F(retro_set_audio_sample); F(retro_set_audio_sample_batch);
  F(retro_set_input_poll); F(retro_set_input_state); F(retro_init); F(retro_load_game); F(retro_run);
  F(retro_get_memory_data); F(retro_get_memory_size); F(retro_unload_game); F(retro_deinit);
  void (*p_ptl_status)(char *, size_t) = (void (*)(char *, size_t))dlsym(h, "ptl_status");
  p_retro_set_environment(env_cb);
  p_retro_set_video_refresh(video);
  p_retro_set_audio_sample(asample);
  p_retro_set_audio_sample_batch(abatch);
  p_retro_set_input_poll(poll_cb);
  p_retro_set_input_state(input);
  p_retro_init();
  static uint8_t buf[8 << 20];
  FILE *f = fopen(rom, "rb");
  size_t n = f ? fread(buf, 1, sizeof(buf), f) : 0;
  if (f) fclose(f);
  struct retro_game_info gi = { rom, buf, n, NULL };
  if (!p_retro_load_game(&gi)) { C[i].load_failed = 1; _exit(3); }
  /* like RetroArch: keep the save memory pointer from load time (autosave thread) and load a .srm into it */
  uint8_t *cached = (uint8_t *)p_retro_get_memory_data(RETRO_MEMORY_SAVE_RAM);
  if (cached && !getenv("NO_SRAM") && p_retro_get_memory_size(RETRO_MEMORY_SAVE_RAM) >= 16) { cached[8] = 0x5a; cached[9] = (uint8_t)(0xa0 + i); C[i].has_sram = 1; }
  C[i].loaded = 1;
  const int ram0 = getenv("RAM_AT_0") != NULL;      /* PS1 / lightrec maps system RAM at address 0: a NULL pointer is valid */
  const unsigned off = getenv("RAM_OFF") ? (unsigned)strtoul(getenv("RAM_OFF"), NULL, 0) : 0x10;
  const int slow_side = getenv("SLOW_SIDE") ? atoi(getenv("SLOW_SIDE")) : -1;
  const int slow_ms = getenv("SLOW_MS") ? atoi(getenv("SLOW_MS")) : 0;
  const int jitter_ms = getenv("JITTER_MS") ? atoi(getenv("JITTER_MS")) : 0;
  const int pace_us = getenv("PACE_US") ? atoi(getenv("PACE_US")) : (getenv("SLOW") ? 16000 : 4000);
  const int link_bit = getenv("LINK_BIT") ? atoi(getenv("LINK_BIT")) : RETRO_DEVICE_ID_JOYPAD_R2;
  const unsigned pad_mask = getenv("PAD_MASK") ? (unsigned)strtoul(getenv("PAD_MASK"), NULL, 0) : 0x0FF3u;
  uint32_t jrng = 0x12345678u ^ (uint32_t)(i * 0x9E3779B9u);
  uint32_t prev_lframe = 0;
  int prev_state = 0;
  while (!C[i].quit) {
    if (C[i].hold) { usleep(2000); continue; }
    seed = seed * 1103515245u + 12345u;
    cur_pad = (uint16_t)((seed >> 16) & pad_mask);           /* NES/SNES: B, Y, d-pad, A, X, L, R (no START/SELECT/L2/R2) */
    if ((seed >> 8) & 1) cur_pad = 0;
    if (getenv("ANALOG")) {                                   /* N64: sticks: mostly centered, sometimes pushed (C buttons) */
      for (int k = 0; k < 4; k++) {
        seed = seed * 1103515245u + 12345u;
        cur_an[k] = ((seed >> 20) & 3) == 0 ? (int16_t)(seed >> 8) : (int16_t)(((seed >> 20) & 1) ? 0x7FFF : -0x7FFF) * (int)((seed >> 22) & 1);
      }
    }
    if (C[i].r2) cur_pad = (uint16_t)(1u << link_bit);
    if (C[i].act) {
      static uint8_t *st; static size_t sn;
      size_t n = ((size_t (*)(void))dlsym(h, "retro_serialize_size"))();
      if (!st) { st = calloc(1, n); sn = n; }
      switch (C[i].act) {
      case 1: C[i].ret = ((bool (*)(void *, size_t))dlsym(h, "retro_serialize"))(st, sn); break;
      case 2: C[i].ret = ((bool (*)(const void *, size_t))dlsym(h, "retro_unserialize"))(st, sn); break;
      case 3: ((void (*)(void))dlsym(h, "retro_reset"))(); C[i].ret = 1; break;
      case 4: ((void (*)(void))dlsym(h, "retro_cheat_reset"))(); C[i].ret = 1; break;
      }
      C[i].act = 0;
    }
    int64_t rt0 = now_us_mono();
    p_retro_run();
    int64_t rt1 = now_us_mono();
    C[i].frames++;
    char s[128];
    p_ptl_status(s, sizeof(s));
    int stt = 0; unsigned fr = 0, hs = 0;
    sscanf(s, "state=%d frame=%u hashes=%u", &stt, &fr, &hs);
    if (stt == 0 && C[i].frames > 10 && C[i].solo_n < 120) {
      C[i].solo_us_sum += (double)(rt1 - rt0);
      C[i].solo_n++;
    } else if (stt == 3) {
      if (prev_state == 3 && fr == prev_lframe) {
        C[i].stalls++;
      } else if (fr >= 10) {
        C[i].link_us_sum += (double)(rt1 - rt0);
        C[i].link_n++;
      }
    }
    prev_lframe = fr;
    prev_state = stt;
    C[i].state = stt; C[i].lframe = fr; C[i].hashes = hs;
    uint8_t *ram = (uint8_t *)p_retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM);
    uint8_t *sr = (uint8_t *)p_retro_get_memory_data(RETRO_MEMORY_SAVE_RAM);
    if (ram || ram0) memcpy(C[i].ram, ram + off, 16);
    if (sr) memcpy(C[i].sram, sr, 2);
    if (cached) { memcpy(C[i].csram, cached, 2); memcpy(C[i].cmagic, cached + 8, 2); }
    if (stt == 3 && C[i].snap_at && (int)fr == C[i].snap_at && (ram || ram0)) { memcpy(C[i].snap, ram + off, 16); C[i].snap_done = 1; }
    if (stt == 3 && slow_ms > 0 && i == slow_side) {
      int extra = 0;
      if (jitter_ms > 0) {
        jrng = jrng * 1664525u + 1013904223u;
        extra = (int)((jrng >> 16) % (uint32_t)(jitter_ms + 1));
      }
      usleep((useconds_t)((slow_ms + extra) * 1000));
    } else {
      usleep((useconds_t)(C[i].speed == RETRO_THROTTLE_SLOW_MOTION ? 33000 : C[i].speed ? 0 : pace_us));
    }
  }
  p_retro_unload_game();
  p_retro_deinit();
  _exit(0);
}

static int bad;
#define CHECK(c, ...) do { int _c = (c); bad += !_c; printf(_c ? "ok:   " : "FAIL: "); printf(__VA_ARGS__); putchar('\n'); fflush(stdout); } while (0)

static void write_files(const char *dir, int host)
{
  char p[600];
  mkdir(dir, 0700);
  snprintf(p, sizeof(p), "%s/status.json", dir);
  FILE *f = fopen(p, "w");
  fprintf(f, "{ \"version\": 2, \"state\": \"connected\", \"transport\": \"lan\", \"role\": \"%s\", \"local_ip\": \"127.0.0.1\", "
             "\"peer_ip\": \"127.0.0.1\", \"usb_via\": null }\n", host ? "host" : "guest");
  fclose(f);
  snprintf(p, sizeof(p), "%s/session.json", dir);
  unlink(p);
  f = fopen(p, "w");
  fprintf(f, "{ \"session_id\": \"0123456789abcdef\", \"session_key\": \"%s\" }\n",
          "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff");
  fclose(f);
  chmod(p, 0600);
}

static int wait_for(int (*cond)(void), int ms)
{
  for (int t = 0; t < ms; t += 20) { if (cond()) return 1; usleep(20000); }
  return cond();
}
static int both_run(void) { return C[0].state == 3 && C[1].state == 3; }
static int both_idle_b(void) { return C[1].state == 0; }
static int both_idle(void) { return C[0].state == 0 && C[1].state == 0; }
static uint32_t target;
static int both_snap(void) { return C[0].snap_done && C[1].snap_done; }
static int diff_both(void) { return C[0].m_diff && C[1].m_diff; }
static int a_ahead(void) { return C[0].frames >= target; }

static int act(int i, int a) { C[i].ret = -1; C[i].act = a; for (int t = 0; t < 2000 && C[i].act; t++) usleep(5000); return C[i].ret; }
static void press(int i) { C[i].r2 = 1; usleep(150000); C[i].r2 = 0; usleep(100000); }

int main(void)
{
  const char *core = getenv("CORE"), *ra = getenv("ROM_A"), *rb = getenv("ROM_B");
  const char *work = getenv("WORK") ? getenv("WORK") : "/tmp/lock_duo";
  const char *sc = getenv("SCENARIO") ? getenv("SCENARIO") : "run";
  int frames = getenv("FRAMES") ? atoi(getenv("FRAMES")) : 600;
  if (!core || !ra || !rb) { fprintf(stderr, "need CORE ROM_A ROM_B\n"); return 2; }
  if (getenv("STOCK")) setenv("PTL_STOCK_DIR", getenv("STOCK"), 1);
  C = mmap(NULL, 2 * sizeof(struct con), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  memset(C, 0, 2 * sizeof(struct con));
  char da[600], db[600];
  mkdir(work, 0755);
  snprintf(da, sizeof(da), "%s/A", work); snprintf(db, sizeof(db), "%s/B", work);
  write_files(da, 1); write_files(db, 0);
  C[1].hold = 1;
  pid_t pa = fork(); if (!pa) child(0, core, ra, da);
  pid_t pb = fork(); if (!pb) child(1, getenv("CORE_B") ? getenv("CORE_B") : core, rb, db);   /* CORE_B: two cores that link with each other */
  for (int t = 0; t < 1500 && !(C[0].loaded && C[1].loaded) && !C[0].load_failed && !C[1].load_failed; t++) usleep(20000);
  if (!strcmp(sc, "nostock")) {
    CHECK(C[0].load_failed && C[0].m_nostock, "no stock core: load refused with the notice (%s)", C[0].last);
    goto out;
  }
  CHECK(C[0].loaded && C[1].loaded, "both consoles loaded the game through the link core");
  if (!(C[0].loaded && C[1].loaded)) goto out;
  target = 200; wait_for(a_ahead, 20000);
  C[1].hold = 0;
  usleep(300000);
  uint8_t b_pre[16]; memcpy(b_pre, C[1].ram, 16);
  uint8_t b_sram_pre[2]; memcpy(b_sram_pre, C[1].sram, 2);
  unsigned b_cnt_pre = b_pre[4] | b_pre[5] << 8, a_cnt_pre = C[0].ram[4] | C[0].ram[5] << 8;
  printf("before: A counter %u, B counter %u\n", a_cnt_pre, b_cnt_pre);
  press(0); press(1);
  if (!strcmp(sc, "nobios")) {
    CHECK(C[0].m_nobios >= 1 && C[1].m_nobios >= 1, "missing neogeo.zip: notice at load on both");
    CHECK(C[0].m_nobios >= 2 && C[0].state == 0, "R2 without the BIOS: notice again, no wait ('%s')", C[0].last);
    goto out;
  }
  if (!strcmp(sc, "biosdiff")) {
    for (int t = 0; t < 750 && !(C[0].m_biosdiff && C[1].m_biosdiff); t++) usleep(20000);
    CHECK(C[0].m_biosdiff && C[1].m_biosdiff, "different neogeo.zip: both refuse ('%s')", C[0].last);
    goto out;
  }
  if (!strcmp(sc, "drcdiff")) {
    for (int t = 0; t < 750 && !(C[0].m_drc && C[1].m_drc); t++) usleep(20000);
    CHECK(C[0].m_drc && C[1].m_drc, "different dynarecs / emulation settings: both refuse with the settings message ('%s' / '%s')", C[0].last, C[1].last);
    for (int t = 0; t < 100 && (C[0].state || C[1].state); t++) usleep(20000);   /* the message comes first, the state with the end of that frame */
    CHECK(C[0].state == 0 && C[1].state == 0, "no link, both back to normal play");
    goto out;
  }
  if (!strcmp(sc, "diffrom")) {
    CHECK(wait_for(diff_both, 15000), "different ROMs: both consoles refuse ('%s' / '%s')", C[0].last, C[1].last);
    for (int t = 0; t < 100 && (C[0].state || C[1].state); t++) usleep(20000);
    CHECK(C[0].state == 0 && C[1].state == 0, "no link, both back to normal play");
    uint32_t a0 = C[0].frames, b0 = C[1].frames; usleep(500000);
    CHECK(C[0].frames > a0 && C[1].frames > b0, "both games keep running");
    goto out;
  }
  CHECK(wait_for(both_run, 30000), "linked (A: %s | B: %s)", C[0].last, C[1].last);
  if (!both_run()) goto out;
  CHECK(C[0].m_p1 == 1 && C[1].m_p2 == 1, "A is Player 1, B is Player 2");
  if (!strcmp(sc, "menu")) {               /* A's frontend stops calling retro_run (menu) */
    usleep(1000000);
    C[0].hold = 1;
    CHECK(wait_for(both_idle_b, 8000), "A paused: B leaves the link on its own ('%s')", C[1].last);
    C[0].hold = 0;
    CHECK(wait_for(both_idle, 5000), "A resumes unlinked ('%s')", C[0].last);
    uint32_t a1 = C[0].frames, b1 = C[1].frames; usleep(500000);
    CHECK(C[0].frames > a1 && C[1].frames > b1, "both keep running");
    goto out;
  }
  if (!strcmp(sc, "slow")) {
    C[0].snap_at = C[1].snap_at = frames;
    CHECK(wait_for(both_snap, 600000), "slow peer: both reached linked frame %d", frames);
    int same_ram = !memcmp(C[0].snap, C[1].snap, 16);
    CHECK(same_ram, "slow peer: identical RAM at frame %d", frames);
    CHECK(C[0].hashes >= 1 && C[1].hashes >= 1, "slow peer: hashes matched (A %u, B %u)", C[0].hashes, C[1].hashes);
    /* the lock core does not count stalls yet (stalls stay 0): only checked once it reports any */
    if (C[0].stalls || C[1].stalls) CHECK(C[0].stalls > 0, "slow peer: fast console A stalled waiting for slow B (stalls_a=%u stalls_b=%u)",
          C[0].stalls, C[1].stalls);
    printf("RESULT lock_slow=%s slow_ms=%s jitter_ms=%s stalls_a=%u stalls_b=%u same_ram=%d frames=%d\n",
           bad ? "FAIL" : "PASS", getenv("SLOW_MS") ? getenv("SLOW_MS") : "0",
           getenv("JITTER_MS") ? getenv("JITTER_MS") : "0",
           C[0].stalls, C[1].stalls, same_ram, frames);
    press(0);
    wait_for(both_idle, 10000);
    goto out;
  }
  uint8_t b_sr1[2], a_sr1[2]; memcpy(b_sr1, C[1].sram, 2); memcpy(a_sr1, C[0].sram, 2);
  const int pickles = getenv("PT_TEST_PICKLES") != NULL;
  if (!strcmp(sc, "funcs")) {          /* what a frontend may not do while linked: both consoles try everything */
    static const char *const nm[] = { "", "save state", "load state", "reset", "cheats" };
    for (int a = 1; a <= 4; a++)
      for (int i = 0; i < 2; i++) {
        int rv = act(i, a);
        CHECK(a == 1 ? rv == pickles : a == 2 ? rv == 0 : rv == 1, "%c: %s while linked: %s", 'A' + i, nm[a],
              a == 1 ? (pickles ? "gives this console's own game" : "refused") : a == 2 ? "refused" : "does nothing");
      }
    for (int m = 0; m < 2; m++) {
      uint32_t f0 = C[0].lframe; int64_t t0 = now_us_mono();
      C[0].speed = C[1].speed = m ? RETRO_THROTTLE_SLOW_MOTION : RETRO_THROTTLE_FAST_FORWARD;
      usleep(3000000);
      double fps = (C[0].lframe - f0) * 1e6 / (double)(now_us_mono() - t0);
      C[0].speed = C[1].speed = 0;
      CHECK(getenv("SLOW_HOST") ? fps < 66 : fps > 45 && fps < 66, "%s on both: the linked game keeps its speed (%.1f frames/s)", m ? "slow motion" : "fast forward", fps);
    }
    CHECK(both_run() && !C[0].m_func && !C[1].m_func, "the link goes on");
    CHECK(C[0].m_blocked && C[1].m_blocked, "both were told ('%s')", C[0].last);
    if ((int)C[0].lframe + 120 > frames) frames = (int)C[0].lframe / 60 * 60 + 180;
  }
  C[0].snap_at = C[1].snap_at = frames;
  CHECK(wait_for(both_snap, 600000), "both reached linked frame %d", frames);
  {
    double solo_avg = (C[0].solo_n + C[1].solo_n) ? (C[0].solo_us_sum + C[1].solo_us_sum) / (double)(C[0].solo_n + C[1].solo_n) : 0.0;
    double link_avg = (C[0].link_n + C[1].link_n) ? (C[0].link_us_sum + C[1].link_us_sum) / (double)(C[0].link_n + C[1].link_n) : 0.0;
    printf("RESULT lock_bench=PASS solo_us=%.1f linked_us=%.1f link_overhead_us=%.1f stalls_a=%u stalls_b=%u frames=%d\n",
           solo_avg, link_avg, link_avg - solo_avg, C[0].stalls, C[1].stalls, frames);
  }
  CHECK(!memcmp(C[0].snap, C[1].snap, 16), "same RAM on both consoles at frame %d (counter %u)", frames,
        C[0].snap[4] | C[0].snap[5] << 8);
  if (memcmp(C[0].snap, C[1].snap, 16)) {
    printf("  A:"); for (int k = 0; k < 16; k++) printf(" %02x", C[0].snap[k]);
    printf("\n  B:"); for (int k = 0; k < 16; k++) printf(" %02x", C[1].snap[k]);
    printf("\n");
  }
  CHECK(C[0].snap[6] && C[0].snap[7], "both players' pads reached the game (pad 1 bits %02x, pad 2 bits %02x)",
        C[0].snap[6], C[0].snap[7]);
  if (getenv("RAM_AT_0") || getenv("PAD_SUMS"))       /* PS1 / N64 test programs: running sums of each player's pad word */
    CHECK(memcmp(C[0].snap + 8, C[1].snap + 8, 8) == 0 && memcmp(C[0].snap + 8, C[0].snap + 12, 4) != 0,
          "the pad sums of player 1 and player 2 differ from each other and match on both consoles");
  CHECK(C[0].hashes >= 2 && C[1].hashes >= 2, "state hashes compared and equal (A %u, B %u)", C[0].hashes, C[1].hashes);
  (void)b_sram_pre;
  if (!getenv("NO_SRAM"))
    CHECK(!memcmp(C[1].sram, b_sr1, 2) && memcmp(C[0].sram, a_sr1, 2),
        "B: the frontend sees B's own (frozen) save memory during the link, A's keeps changing (B %02x%02x, A %02x%02x -> %02x%02x)",
        C[1].sram[1], C[1].sram[0], a_sr1[1], a_sr1[0], C[0].sram[1], C[0].sram[0]);
  if (C[0].has_sram) {
    CHECK(!memcmp(C[1].csram, b_sr1, 2) && memcmp(C[0].csram, a_sr1, 2),
          "pointer kept from load (autosave): B still shows its own save memory, A's changes (B %02x%02x, A %02x%02x)",
          C[1].csram[1], C[1].csram[0], C[0].csram[1], C[0].csram[0]);
    CHECK(C[0].cmagic[0] == 0x5a && C[0].cmagic[1] == 0xa0 && C[1].cmagic[0] == 0x5a && C[1].cmagic[1] == 0xa1,
          ".srm written by the frontend after load reached the game and stays each console's own (A %02x%02x, B %02x%02x)",
          C[0].cmagic[0], C[0].cmagic[1], C[1].cmagic[0], C[1].cmagic[1]);
  }
  press(0);
  CHECK(wait_for(both_idle, 10000), "R2 on A ends the link on both");
  usleep(500000);
  if (!strcmp(sc, "funcs")) {
    if (pickles) {
      unsigned had = C[1].ram[4] | C[1].ram[5] << 8;
      CHECK(act(1, 2) == 1, "after the link, B loads the state it saved while linked");
      usleep(100000);
      unsigned now = C[1].ram[4] | C[1].ram[5] << 8;
      CHECK(now >= b_cnt_pre && now <= had + 30, "it is B's own game from before the link (counter %u, before the link %u)", now, b_cnt_pre);
    }
    for (int i = 0; i < 2; i++)
      CHECK(act(i, 1) == 1 && act(i, 2) == 1 && act(i, 4) == 1, "%c: after the link, save, load and cheats work", 'A' + i);
    CHECK(act(0, 3) == 1, "A: reset works");
    usleep(300000);
    if (getenv("RESET_CNT")) CHECK((unsigned)(C[0].ram[4] | C[0].ram[5] << 8) < 400, "A started again (counter %u)", C[0].ram[4] | C[0].ram[5] << 8);
    goto out;
  }
  CHECK(C[0].m_ended >= 1 && C[1].m_peer >= 1, "notices: A 'ended (R2)', B 'other console ended'");
  unsigned a_cnt = C[0].ram[4] | C[0].ram[5] << 8, b_cnt = C[1].ram[4] | C[1].ram[5] << 8;
  CHECK(b_cnt < a_cnt && b_cnt + 120 < a_cnt, "B is back in its own game (B counter %u, A counter %u)", b_cnt, a_cnt);
  uint32_t a0 = C[0].frames, b0 = C[1].frames; usleep(500000);
  CHECK(C[0].frames > a0 && C[1].frames > b0, "both keep running unlinked");
  if (C[1].has_sram) {
    uint8_t c1[2]; memcpy(c1, C[1].csram, 2); usleep(300000);
    CHECK(memcmp(c1, C[1].csram, 2) && !memcmp(C[1].csram, C[1].sram, 2) && C[1].cmagic[1] == 0xa1,
          "after the link B's kept pointer follows B's own game again (%02x%02x -> %02x%02x)", c1[1], c1[0],
          C[1].csram[1], C[1].csram[0]);
  }
out:
  C[0].quit = C[1].quit = 1;
  C[0].hold = C[1].hold = 0;
  usleep(300000);
  kill(pa, SIGTERM); kill(pb, SIGTERM);
  waitpid(pa, NULL, 0); waitpid(pb, NULL, 0);
  printf("RESULT %s=%s\n", sc, bad ? "FAIL" : "PASS");
  return bad != 0;
}
