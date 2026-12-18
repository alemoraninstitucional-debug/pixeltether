/* room_serial.c: Phase 4 phone-room GB/GBC serial relay integration test.
 *
 * Runs real gambatte_pixeltether_libretro.so instances (pre-forked in isolated processes BEFORE
 * pth_host_run starts its thread, so fork() always happens single-threaded) against a real
 * PTH_KIND_SERIAL_RELAY pth_host server on 127.0.0.1.
 *
 * Scenarios:
 *   serial_2p       : 2 real Gambatte instances running DIFFERENT ROMs (link_master.gb / link_slave.gb)
 *                     auto-detecting peer_kind="android_host" from status.json + session.json;
 *                     >= 300 lossless transfers, SRAM mirrored, connected + different-game notices,
 *                     and watchdog stall disconnect -> peer notified & cable unplugged (0xFF).
 *   serial_ir       : 2 real Gambatte instances running ir_tx.gbc / ir_rx.gbc with IR enabled over
 *                     the serial relay (IR pulses + cable bytes in the same session).
 *   serial_full     : 3rd real Gambatte joiner refused with PTH_R_FULL ("room full") while 2 players
 *                     continue undisturbed; pth_host_add_local returns -6.
 *   serial_wrongsys : NES lockstep client & GBA client refused from GB serial room (PTH_R_SYSTEM);
 *                     real Gambatte instances refused from NES lockstep room (EN) and GBA room (ES).
 *   serial_localkey : phone loopback client via pth_host_local_key (127.0.0.1 only, 127.0.0.2 refused)
 *                     + 1 paired console running link_master.gb / link_slave.gb.
 *
 * usage: room_serial <gambatte_pixeltether_libretro.so> <romdir> <workdir>
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "libretro.h"
#include "pt_host.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_proto.h"

/* ---------------------------------------------------------------- helpers */
static long long now_ms(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (long long)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL;
}

static void msleep(int ms)
{
  struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L };
  nanosleep(&ts, NULL);
}

static unsigned expected_byte(unsigned role, unsigned n)
{
  return role == 'M' ? 0x80u + (n % 127u) : (n % 127u) + 1u;
}

/* ---------------------------------------------------------------- worker (child process) */
typedef struct { char key[96]; char val[64]; } Opt;
static Opt g_opts[32];
static int g_nopts, g_dirty;
static unsigned g_lang;
static int g_in = -1, g_out = -1;
static unsigned long g_runs;
static char g_dir[512];
static unsigned char *g_ram;

static void (*p_set_env)(retro_environment_t);
static void (*p_init)(void);
static void (*p_set_video)(retro_video_refresh_t);
static void (*p_set_as)(retro_audio_sample_t);
static void (*p_set_asb)(retro_audio_sample_batch_t);
static void (*p_set_poll)(retro_input_poll_t);
static void (*p_set_state)(retro_input_state_t);
static bool (*p_load)(const struct retro_game_info *);
static void (*p_run)(void);
static void *(*p_mem)(unsigned);
static size_t (*p_memsize)(unsigned);
static void (*p_unload)(void);
static void (*p_deinit)(void);

static void w_emit(const char *fmt, ...)
{
  char b[600];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(b, sizeof(b) - 2, fmt, ap);
  va_end(ap);
  if (n < 0) return;
  if (n > (int)sizeof(b) - 2) n = (int)sizeof(b) - 2;
  b[n++] = '\n';
  ssize_t r = write(g_out, b, (size_t)n);
  (void)r;
}

static void w_set_opt(const char *k, const char *v)
{
  for (int i = 0; i < g_nopts; i++) {
    if (!strcmp(g_opts[i].key, k)) {
      snprintf(g_opts[i].val, sizeof(g_opts[i].val), "%s", v);
      g_dirty = 1;
      return;
    }
  }
  if (g_nopts >= 32) return;
  snprintf(g_opts[g_nopts].key, sizeof(g_opts[0].key), "%s", k);
  snprintf(g_opts[g_nopts].val, sizeof(g_opts[0].val), "%s", v);
  g_nopts++;
  g_dirty = 1;
}

static void w_log_cb(enum retro_log_level lvl, const char *fmt, ...)
{
  char b[440];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, sizeof(b), fmt, ap);
  va_end(ap);
  fprintf(stderr, "[gb %d] %s", (int)lvl, b);
  if (strstr(b, "PixelTether link:")) {
    size_t n = strlen(b);
    while (n && (b[n - 1] == '\n' || b[n - 1] == '\r')) b[--n] = 0;
    w_emit("L %.320s", b);
  }
}

static bool w_env_cb(unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = data;
    for (int i = 0; i < g_nopts; i++) {
      if (!strcmp(g_opts[i].key, v->key)) { v->value = g_opts[i].val; return true; }
    }
    v->value = NULL;
    return false;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    *(bool *)data = g_dirty ? true : false;
    g_dirty = 0;
    return true;
  case RETRO_ENVIRONMENT_SET_MESSAGE:
    w_emit("M %s", ((struct retro_message *)data)->msg);
    return true;
  case RETRO_ENVIRONMENT_SET_MESSAGE_EXT:
    w_emit("M %s", ((struct retro_message_ext *)data)->msg);
    return true;
  case RETRO_ENVIRONMENT_GET_LANGUAGE:
    *(unsigned *)data = g_lang;
    return true;
  case RETRO_ENVIRONMENT_GET_CAN_DUPE:
    *(bool *)data = true;
    return true;
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
  case RETRO_ENVIRONMENT_SET_VARIABLES:
    return true;
  case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
    ((struct retro_log_callback *)data)->log = w_log_cb;
    return true;
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    *(const char **)data = g_dir;
    return true;
  default:
    return false;
  }
}

static void w_video_cb(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void w_as_cb(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t w_asb_cb(const int16_t *d, size_t f) { (void)d; return f; }
static void w_poll_cb(void) {}
static int16_t w_state_cb(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  (void)port; (void)dev; (void)idx; (void)id;
  return 0;
}

static void w_dump(const char *tag)
{
  unsigned ok   = (unsigned)g_ram[1] | ((unsigned)g_ram[2] << 8);
  unsigned bad  = (unsigned)g_ram[3] | ((unsigned)g_ram[4] << 8);
  unsigned none = (unsigned)g_ram[5] | ((unsigned)g_ram[6] << 8);
  unsigned sum  = (unsigned)g_ram[9] | ((unsigned)g_ram[0xA] << 8);
  unsigned fr   = (unsigned)g_ram[0xC] | ((unsigned)g_ram[0xD] << 8);
  unsigned pre  = (unsigned)g_ram[0x11] | ((unsigned)g_ram[0x12] << 8);
  int ringbad = -1, sumok = -1;
  if (bad == 0 && (g_ram[0] == 'M' || g_ram[0] == 'S')) {
    ringbad = 0;
    unsigned lo = ok > 256u ? ok - 256u : 0u;
    for (unsigned n = lo; n < ok; n++) {
      if (g_ram[0x100 + (n & 255u)] != expected_byte(g_ram[0], n)) ringbad++;
    }
    unsigned s0 = 0;
    for (unsigned n = 0; n < ok; n++) s0 += expected_byte(g_ram[0], n);
    unsigned s1 = s0 + expected_byte(g_ram[0], ok);
    sumok = ((s0 & 0xFFFFu) == sum || (s1 & 0xFFFFu) == sum) ? 1 : 0;
  }
  size_t sn = p_memsize ? p_memsize(RETRO_MEMORY_SAVE_RAM) : 0;
  unsigned char *sd = p_mem ? p_mem(RETRO_MEMORY_SAVE_RAM) : NULL;
  unsigned sram = (sd && sn >= 2) ? ((unsigned)sd[0] | ((unsigned)sd[1] << 8)) : 0xFFFFu;
  w_emit("R %s role=%c ok=%u bad=%u none=%u sum=%u fr=%u runs=%lu ringbad=%d sumok=%d pre=%u sram=%u",
         tag, g_ram[0] ? (char)g_ram[0] : '?', ok, bad, none, sum, fr, g_runs, ringbad, sumok, pre, sram);
}

static char w_cbuf[1536];
static size_t w_clen;

static int w_read_cmd(char *out, size_t cap, int timeout_ms)
{
  for (;;) {
    char *nl = memchr(w_cbuf, '\n', w_clen);
    if (nl) {
      size_t n = (size_t)(nl - w_cbuf);
      if (n >= cap) n = cap - 1;
      memcpy(out, w_cbuf, n);
      out[n] = 0;
      size_t rem = w_clen - (size_t)(nl - w_cbuf) - 1;
      memmove(w_cbuf, nl + 1, rem);
      w_clen = rem;
      return 1;
    }
    struct pollfd p = { g_in, POLLIN, 0 };
    int r = poll(&p, 1, timeout_ms);
    if (r <= 0) return 0;
    ssize_t n = read(g_in, w_cbuf + w_clen, sizeof(w_cbuf) - w_clen);
    if (n <= 0) _exit(0);
    w_clen += (size_t)n;
    timeout_ms = 0;
  }
}

static void *w_sym(void *dl, const char *name)
{
  void *p = dlsym(dl, name);
  if (!p) { w_emit("E missing %s", name); _exit(2); }
  return p;
}

static void worker_main(int in_fd, int out_fd)
{
  g_in = in_fd;
  g_out = out_fd;
  signal(SIGPIPE, SIG_IGN);

  /* Wait for INIT\t<core>\t<rom>\t<dir>\t<lang>\t<ir>\t<envk>\t<envv> before touching the core */
  char cmd[1400];
  for (;;) {
    if (!w_read_cmd(cmd, sizeof(cmd), 1000)) continue;
    if (!strcmp(cmd, "QUIT")) { w_emit("R bye"); _exit(0); }
    if (!strncmp(cmd, "INIT\t", 5)) break;
  }

  char *fields[8] = {0};
  int nf = 0;
  char *cur = cmd + 5;
  while (nf < 7 && cur) {
    fields[nf++] = cur;
    char *tab = strchr(cur, '\t');
    if (!tab) break;
    *tab = 0;
    cur = tab + 1;
  }
  if (nf < 7) { w_emit("E bad_init"); _exit(2); }

  const char *core_so = fields[0];
  const char *rom_path = fields[1];
  const char *workdir = fields[2];
  int lang_es = atoi(fields[3]);
  int ir_on = atoi(fields[4]);
  const char *envk = fields[5];
  const char *envv = fields[6];

  snprintf(g_dir, sizeof(g_dir), "%s", workdir);
  mkdir(g_dir, 0700);
  g_lang = lang_es ? RETRO_LANGUAGE_SPANISH : RETRO_LANGUAGE_ENGLISH;

  unsetenv("PT_PHONE_TEST");
  unsetenv("PIXELTETHER_STATUS");
  if (!strcmp(envk, "STATUS")) setenv("PIXELTETHER_STATUS", envv, 1);
  else if (!strcmp(envk, "PHONE")) setenv("PT_PHONE_TEST", envv, 1);

  w_set_opt("gambatte_gb_link_mode", "Direct Link Auto");
  w_set_opt("gambatte_gb_hwmode", "Auto");
  w_set_opt("gambatte_pt_ir", ir_on ? "enabled" : "disabled");
  w_set_opt("gambatte_pt_cable", "enabled");

  void *dl = dlopen(core_so, RTLD_NOW | RTLD_LOCAL);
  if (!dl) { w_emit("E dlopen %s", dlerror()); _exit(2); }

#define LOAD_SYM(dst, name) do { void *_sym = w_sym(dl, (name)); memcpy(&(dst), &_sym, sizeof(dst)); } while (0)
  LOAD_SYM(p_set_env,   "retro_set_environment");
  LOAD_SYM(p_init,      "retro_init");
  LOAD_SYM(p_set_video, "retro_set_video_refresh");
  LOAD_SYM(p_set_as,    "retro_set_audio_sample");
  LOAD_SYM(p_set_asb,   "retro_set_audio_sample_batch");
  LOAD_SYM(p_set_poll,  "retro_set_input_poll");
  LOAD_SYM(p_set_state, "retro_set_input_state");
  LOAD_SYM(p_load,      "retro_load_game");
  LOAD_SYM(p_run,       "retro_run");
  LOAD_SYM(p_mem,       "retro_get_memory_data");
  LOAD_SYM(p_memsize,   "retro_get_memory_size");
  LOAD_SYM(p_unload,    "retro_unload_game");
  LOAD_SYM(p_deinit,    "retro_deinit");
#undef LOAD_SYM

  p_set_env(w_env_cb);
  p_init();
  p_set_video(w_video_cb);
  p_set_as(w_as_cb);
  p_set_asb(w_asb_cb);
  p_set_poll(w_poll_cb);
  p_set_state(w_state_cb);

  FILE *f = fopen(rom_path, "rb");
  if (!f) { w_emit("E open_rom %s", rom_path); _exit(2); }
  static unsigned char rom_buf[65536];
  size_t rn = fread(rom_buf, 1, sizeof(rom_buf), f);
  fclose(f);

  struct retro_game_info gi = { rom_path, rom_buf, rn, NULL };
  if (!p_load(&gi)) { w_emit("E load_game"); _exit(2); }
  g_ram = p_mem(RETRO_MEMORY_SYSTEM_RAM);
  if (!g_ram) { w_emit("E no_ram"); _exit(2); }
  g_dirty = 0;
  w_emit("R loaded");

  for (;;) {
    if (!w_read_cmd(cmd, sizeof(cmd), 0)) {
      p_run();
      g_runs++;
      usleep(500);
      continue;
    }
    unsigned a = 0, b = 0;
    if (!strcmp(cmd, "QUIT")) {
      p_unload();
      p_deinit();
      dlclose(dl);
      w_emit("R bye");
      _exit(0);
    } else if (sscanf(cmd, "RUN_OK %u %u", &a, &b) == 2) {
      long long end = now_ms() + (long long)b;
      unsigned ok;
      do {
        p_run();
        g_runs++;
        usleep(500);
        ok = (unsigned)g_ram[1] | ((unsigned)g_ram[2] << 8);
      } while (ok < a && now_ms() < end);
      w_dump(ok >= a ? "reached" : "timeout");
    } else if (sscanf(cmd, "RUN_MS %u", &a) == 1) {
      long long end = now_ms() + (long long)a;
      while (now_ms() < end) {
        p_run();
        g_runs++;
        usleep(500);
      }
      w_dump("ran");
    } else if (sscanf(cmd, "STALL %u", &a) == 1) {
      msleep((int)a); /* no retro_run -> triggers 400 ms watchdog */
      w_dump("stalled");
    } else if (!strcmp(cmd, "DUMP")) {
      w_dump("dump");
    }
  }
}

/* ---------------------------------------------------------------- parent-side worker handle */
typedef struct {
  pid_t pid;
  int to, from;
  char lbuf[8192];
  size_t llen;
  char msgs[96][220];
  int nmsgs;
  char logs[192][340];
  int nlogs;
  char rline[512];
} Worker;

static Worker *worker_fork(void)
{
  int p2c[2], c2p[2];
  if (pipe(p2c) || pipe(c2p)) return NULL;
  pid_t pid = fork();
  if (pid < 0) { close(p2c[0]); close(p2c[1]); close(c2p[0]); close(c2p[1]); return NULL; }
  if (pid == 0) {
    close(p2c[1]);
    close(c2p[0]);
    worker_main(p2c[0], c2p[1]);
    _exit(0);
  }
  close(p2c[0]);
  close(c2p[1]);
  Worker *w = calloc(1, sizeof(*w));
  w->pid = pid;
  w->to = p2c[1];
  w->from = c2p[0];
  return w;
}

static void worker_send(Worker *w, const char *fmt, ...)
{
  char b[1500];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(b, sizeof(b) - 2, fmt, ap);
  va_end(ap);
  if (n < 0) return;
  if (n > (int)sizeof(b) - 2) n = (int)sizeof(b) - 2;
  b[n++] = '\n';
  ssize_t r = write(w->to, b, (size_t)n);
  (void)r;
}

static int worker_wait_R(Worker *w, int timeout_ms)
{
  long long end = now_ms() + timeout_ms;
  for (;;) {
    char *nl = memchr(w->lbuf, '\n', w->llen);
    if (nl) {
      char line[600];
      size_t n = (size_t)(nl - w->lbuf);
      if (n >= sizeof(line)) n = sizeof(line) - 1;
      memcpy(line, w->lbuf, n);
      line[n] = 0;
      size_t rem = w->llen - (size_t)(nl - w->lbuf) - 1;
      memmove(w->lbuf, nl + 1, rem);
      w->llen = rem;
      if (line[0] == 'M' && line[1] == ' ') {
        if (w->nmsgs < 96) snprintf(w->msgs[w->nmsgs++], sizeof(w->msgs[0]), "%.219s", line + 2);
      } else if (line[0] == 'L' && line[1] == ' ') {
        if (w->nlogs < 192) snprintf(w->logs[w->nlogs++], sizeof(w->logs[0]), "%.339s", line + 2);
      } else if (line[0] == 'R' && line[1] == ' ') {
        snprintf(w->rline, sizeof(w->rline), "%.511s", line + 2);
        return 1;
      } else if (line[0] == 'E') {
        fprintf(stderr, "worker error: %s\n", line);
        return 0;
      }
      continue;
    }
    long long left = end - now_ms();
    if (left < 0) return 0;
    struct pollfd p = { w->from, POLLIN, 0 };
    if (poll(&p, 1, (int)left) <= 0) return 0;
    ssize_t n = read(w->from, w->lbuf + w->llen, sizeof(w->lbuf) - w->llen - 1);
    if (n <= 0) return 0;
    w->llen += (size_t)n;
  }
}

static void worker_quit(Worker *w)
{
  if (!w) return;
  worker_send(w, "QUIT");
  worker_wait_R(w, 5000);
  close(w->to);
  close(w->from);
  int st = 0;
  waitpid(w->pid, &st, 0);
  free(w);
}

static long worker_kv(const Worker *w, const char *key)
{
  char pat[32];
  snprintf(pat, sizeof(pat), " %s=", key);
  const char *p = strstr(w->rline, pat);
  if (!p) return -999;
  return strtol(p + strlen(pat), NULL, 10);
}

static int worker_count_msg(const Worker *w, const char *needle)
{
  int c = 0;
  for (int i = 0; i < w->nmsgs; i++)
    if (strstr(w->msgs[i], needle)) c++;
  return c;
}

static int worker_count_log(const Worker *w, const char *needle)
{
  int c = 0;
  for (int i = 0; i < w->nlogs; i++)
    if (strstr(w->logs[i], needle)) c++;
  return c;
}

static void worker_dump_diag(const char *who, const Worker *w)
{
  fprintf(stderr, "  [%s] last R: %s\n", who, w->rline);
  for (int i = 0; i < w->nmsgs; i++) fprintf(stderr, "  [%s msg %d] %s\n", who, i, w->msgs[i]);
  for (int i = 0; i < w->nlogs; i++) fprintf(stderr, "  [%s log %d] %s\n", who, i, w->logs[i]);
}

/* ---------------------------------------------------------------- host wrapper */
struct srv {
  struct pth_host *h;
  pthread_t th;
  pthread_mutex_t mu;
  int opened;
  int started;
  int ended;
  int rom_diff_notices;
  int refused_codes[32];
  int nrefused;
};

static void srv_on_ev(void *ctx, int ev, int slot, int value, const char *text)
{
  struct srv *s = ctx;
  if (ev == PTH_EV_LOG || ev == PTH_EV_ERROR || ev == PTH_EV_REFUSED || ev == PTH_EV_NOTICE)
    fprintf(stderr, "[srv ev=%d slot=%d val=%d] %s\n", ev, slot, value, text ? text : "");
  pthread_mutex_lock(&s->mu);
  if (ev == PTH_EV_LOG && text && strstr(text, "room open:")) s->opened = 1;
  if (ev == PTH_EV_STARTED) s->started++;
  if (ev == PTH_EV_ENDED) s->ended++;
  if (ev == PTH_EV_NOTICE && value == PTH_N_ROM_DIFFERS) s->rom_diff_notices++;
  if (ev == PTH_EV_REFUSED && s->nrefused < 32) s->refused_codes[s->nrefused++] = value;
  pthread_mutex_unlock(&s->mu);
}

static void *srv_thread(void *arg)
{
  struct srv *s = arg;
  pth_host_run(s->h);
  return NULL;
}

static int srv_start(struct srv *s, int kind, const char *sys_id, int pport, int gport,
                     int max_players, const char *cache_dir)
{
  memset(s, 0, sizeof(*s));
  pthread_mutex_init(&s->mu, NULL);
  mkdir(cache_dir, 0700);
  struct pth_host_cfg cfg;
  memset(&cfg, 0, sizeof(cfg));
  cfg.name = "PhoneGB";
  cfg.cache_dir = cache_dir;
  cfg.abi = "x86_64";
  cfg.bind_ip = "127.0.0.1";
  cfg.pair_port = pport;
  cfg.pth_port = gport;
  cfg.auto_accept = 1;
  cfg.max_players = max_players;
  cfg.kind = kind;
  cfg.sys_id = sys_id;
  cfg.event = srv_on_ev;
  cfg.ctx = s;
  s->h = pth_host_new(&cfg);
  if (!s->h) return -1;
  if (pthread_create(&s->th, NULL, srv_thread, s) != 0) {
    pth_host_free(s->h);
    s->h = NULL;
    return -1;
  }
  long long end = now_ms() + 5000;
  while (now_ms() < end) {
    pthread_mutex_lock(&s->mu);
    int op = s->opened;
    pthread_mutex_unlock(&s->mu);
    if (op) return 0;
    msleep(5);
  }
  return -1;
}

static void srv_stop(struct srv *s)
{
  if (s->h) {
    pth_host_stop(s->h);
    pthread_join(s->th, NULL);
    pth_host_free(s->h);
    s->h = NULL;
  }
  pthread_mutex_destroy(&s->mu);
}

static int srv_saw_refuse(struct srv *s, int code)
{
  int found = 0;
  pthread_mutex_lock(&s->mu);
  for (int i = 0; i < s->nrefused; i++)
    if (s->refused_codes[i] == code) found++;
  pthread_mutex_unlock(&s->mu);
  return found;
}

static int write_phone_status(const char *dir, int port, const char *name,
                              const uint8_t sid[8], const uint8_t key[32], char *stpath, size_t cap)
{
  char sp[600], sidh[17], keyh[65];
  pth_hex_encode(sid, 8, sidh);
  pth_hex_encode(key, 32, keyh);
  mkdir(dir, 0700);
  chmod(dir, 0700);
  snprintf(stpath, cap, "%s/status.json", dir);
  FILE *f = fopen(stpath, "wb");
  if (!f) return -1;
  fprintf(f, "{\"state\":\"connected\",\"role\":\"guest\",\"peer_ip\":\"127.0.0.1\",\"local_ip\":\"127.0.0.1\","
             "\"peer_kind\":\"android_host\",\"server_port\":%d,\"transport\":\"wifi\",\"qos\":false,"
             "\"local_name\":\"%s\"}\n", port, name);
  fclose(f);
  chmod(stpath, 0644);
  snprintf(sp, sizeof(sp), "%s/session.json", dir);
  f = fopen(sp, "wb");
  if (!f) return -1;
  fprintf(f, "{\"session_id\":\"%s\",\"session_key\":\"%s\"}\n", sidh, keyh);
  fclose(f);
  chmod(sp, 0600);
  return 0;
}

static void fmt_phone_env(char *out, size_t cap, int port, const uint8_t sid[8], const uint8_t key[32])
{
  char sidh[17], keyh[65];
  pth_hex_encode(sid, 8, sidh);
  pth_hex_encode(key, 32, keyh);
  snprintf(out, cap, "127.0.0.1:%d:%s:%s:android_host", port, sidh, keyh);
}

/* ---------------------------------------------------------------- scenarios */
static int test_serial_2p(const char *core, const char *romdir, const char *work)
{
  int fail = 0;
  const int PPORT = 48101, GPORT = 48105;
  const unsigned TARGET = 300;
  char mrom[512], srom[512], cdir[512], dA[512], dB[512], stA[560], stB[560];
  snprintf(mrom, sizeof(mrom), "%s/link_master.gb", romdir);
  snprintf(srom, sizeof(srom), "%s/link_slave.gb", romdir);
  snprintf(cdir, sizeof(cdir), "%s/c2p", work);
  snprintf(dA, sizeof(dA), "%s/st2pA", work);
  snprintf(dB, sizeof(dB), "%s/st2pB", work);

  /* Fork workers while single-threaded, before starting server thread. */
  Worker *A = worker_fork();
  Worker *B = worker_fork();
  if (!A || !B) { fprintf(stderr, "serial_2p: fork failed\n"); return 1; }

  struct srv s;
  if (srv_start(&s, PTH_KIND_SERIAL_RELAY, "gb", PPORT, GPORT, 2, cdir)) {
    fprintf(stderr, "serial_2p: server start failed\n");
    worker_quit(A); worker_quit(B);
    return 1;
  }

  uint8_t sidA[8], keyA[32], sidB[8], keyB[32];
  if (pth_client_pair("127.0.0.1", PPORT, "GB-A", 8000, sidA, keyA) ||
      pth_client_pair("127.0.0.1", PPORT, "GB-B", 8000, sidB, keyB)) {
    fprintf(stderr, "serial_2p: pairing failed\n");
    fail = 1;
    goto out;
  }
  if (write_phone_status(dA, GPORT, "GB-A", sidA, keyA, stA, sizeof(stA)) ||
      write_phone_status(dB, GPORT, "GB-B", sidB, keyB, stB, sizeof(stB))) {
    fprintf(stderr, "serial_2p: status files failed\n");
    fail = 1;
    goto out;
  }

  worker_send(A, "INIT\t%s\t%s\t%s\t0\t0\tSTATUS\t%s", core, mrom, dA, stA);
  worker_send(B, "INIT\t%s\t%s\t%s\t1\t0\tSTATUS\t%s", core, srom, dB, stB);
  if (!worker_wait_R(A, 20000) || !worker_wait_R(B, 20000)) {
    fprintf(stderr, "serial_2p: worker INIT failed\n");
    fail = 1;
    goto out;
  }

  worker_send(A, "RUN_OK %u 30000", TARGET);
  worker_send(B, "RUN_OK %u 30000", TARGET);
  int ra = worker_wait_R(A, 40000), rb = worker_wait_R(B, 40000);
  if (!ra || !rb || strncmp(A->rline, "reached", 7) != 0 || strncmp(B->rline, "reached", 7) != 0) {
    fprintf(stderr, "serial_2p: did not reach %u transfers (ra=%d rb=%d)\n", TARGET, ra, rb);
    fail = 1;
  }
  long okA = worker_kv(A, "ok"), okB = worker_kv(B, "ok");
  long badA = worker_kv(A, "bad"), badB = worker_kv(B, "bad");
  long rbA = worker_kv(A, "ringbad"), rbB = worker_kv(B, "ringbad");
  long soA = worker_kv(A, "sumok"), soB = worker_kv(B, "sumok");
  long srA = worker_kv(A, "sram"), srB = worker_kv(B, "sram");
  if (badA != 0 || badB != 0 || rbA != 0 || rbB != 0 || soA != 1 || soB != 1 || labs(okA - okB) > 3) {
    fprintf(stderr, "serial_2p: transfer integrity failed (ok %ld/%ld bad %ld/%ld ringbad %ld/%ld sumok %ld/%ld)\n",
            okA, okB, badA, badB, rbA, rbB, soA, soB);
    fail = 1;
  }
  if (srA < (long)TARGET - 2 || srB < (long)TARGET - 2) {
    fprintf(stderr, "serial_2p: SRAM mirror too low (%ld / %ld)\n", srA, srB);
    fail = 1;
  }
  if (worker_count_msg(A, "Cable Link connected.") != 1 || worker_count_msg(B, "Cable Link conectado.") != 1) {
    fprintf(stderr, "serial_2p: missing connected notice (A=%d B=%d)\n",
            worker_count_msg(A, "Cable Link connected."), worker_count_msg(B, "Cable Link conectado."));
    fail = 1;
  }
  if (worker_count_msg(A, "The other console is running a different game: link_slave.gb") != 1 ||
      worker_count_msg(B, "La otra consola est\xc3\xa1 ejecutando otro juego: link_master.gb") != 1) {
    fprintf(stderr, "serial_2p: missing different-game notice (A=%d B=%d)\n",
            worker_count_msg(A, "different game"), worker_count_msg(B, "otro juego"));
    fail = 1;
  }
  if (worker_count_log(A, "connected via phone room (PTH2 serial relay)") != 1 ||
      worker_count_log(B, "connected via phone room (PTH2 serial relay)") != 1) {
    fprintf(stderr, "serial_2p: missing phone room relay log line\n");
    fail = 1;
  }
  pthread_mutex_lock(&s.mu);
  int started = s.started, rom_diff = s.rom_diff_notices;
  pthread_mutex_unlock(&s.mu);
  if (started != 1 || rom_diff < 1) {
    fprintf(stderr, "serial_2p: unexpected server events (started=%d rom_diff=%d)\n", started, rom_diff);
    fail = 1;
  }

  /* Leave / stall test: B stops calling retro_run for 1 s -> watchdog drops link -> A gets unplugged */
  worker_send(B, "STALL 1000");
  worker_send(A, "RUN_MS 1500");
  if (!worker_wait_R(B, 10000) || !worker_wait_R(A, 15000)) {
    fprintf(stderr, "serial_2p: stall wait failed\n");
    fail = 1;
    goto out;
  }
  long okA1 = worker_kv(A, "ok"), noneA1 = worker_kv(A, "none"), frA1 = worker_kv(A, "fr");
  worker_send(B, "RUN_MS 500");
  worker_wait_R(B, 10000);
  worker_send(A, "RUN_MS 600");
  worker_wait_R(A, 10000);
  long okA2 = worker_kv(A, "ok"), noneA2 = worker_kv(A, "none"), frA2 = worker_kv(A, "fr");
  if (worker_count_msg(A, "Cable Link disconnected. Normal controls restored.") != 1 ||
      worker_count_msg(B, "Cable Link desconectado. Funciones normales restauradas.") != 1) {
    fprintf(stderr, "serial_2p: missing disconnect notice after stall (A=%d B=%d)\n",
            worker_count_msg(A, "Cable Link disconnected."), worker_count_msg(B, "Cable Link desconectado."));
    fail = 1;
  }
  if (okA2 != okA1 || noneA2 <= noneA1 || frA2 <= frA1) {
    fprintf(stderr, "serial_2p: post-disconnect state wrong (ok %ld->%ld none %ld->%ld fr %ld->%ld)\n",
            okA1, okA2, noneA1, noneA2, frA1, frA2);
    fail = 1;
  }

out:
  if (fail) { worker_dump_diag("A", A); worker_dump_diag("B", B); }
  worker_quit(A);
  worker_quit(B);
  srv_stop(&s);
  return fail;
}

static int test_serial_ir(const char *core, const char *romdir, const char *work)
{
  int fail = 0;
  const int PPORT = 48111, GPORT = 48115;
  char txrom[512], rxrom[512], cdir[512], dA[512], dB[512], envA[200], envB[200];
  snprintf(txrom, sizeof(txrom), "%s/ir_tx.gbc", romdir);
  snprintf(rxrom, sizeof(rxrom), "%s/ir_rx.gbc", romdir);
  snprintf(cdir, sizeof(cdir), "%s/cir", work);
  snprintf(dA, sizeof(dA), "%s/stirA", work);
  snprintf(dB, sizeof(dB), "%s/stirB", work);

  Worker *A = worker_fork();
  Worker *B = worker_fork();
  if (!A || !B) { fprintf(stderr, "serial_ir: fork failed\n"); return 1; }

  struct srv s;
  if (srv_start(&s, PTH_KIND_SERIAL_RELAY, "gb", PPORT, GPORT, 2, cdir)) {
    fprintf(stderr, "serial_ir: server start failed\n");
    worker_quit(A); worker_quit(B);
    return 1;
  }

  uint8_t sidA[8], keyA[32], sidB[8], keyB[32];
  if (pth_client_pair("127.0.0.1", PPORT, "IR-A", 8000, sidA, keyA) ||
      pth_client_pair("127.0.0.1", PPORT, "IR-B", 8000, sidB, keyB)) {
    fprintf(stderr, "serial_ir: pairing failed\n");
    fail = 1;
    goto out;
  }
  fmt_phone_env(envA, sizeof(envA), GPORT, sidA, keyA);
  fmt_phone_env(envB, sizeof(envB), GPORT, sidB, keyB);

  worker_send(A, "INIT\t%s\t%s\t%s\t0\t1\tPHONE\t%s", core, txrom, dA, envA);
  worker_send(B, "INIT\t%s\t%s\t%s\t1\t1\tPHONE\t%s", core, rxrom, dB, envB);
  if (!worker_wait_R(A, 20000) || !worker_wait_R(B, 20000)) {
    fprintf(stderr, "serial_ir: worker INIT failed\n");
    fail = 1;
    goto out;
  }

  worker_send(A, "RUN_MS 7000");
  worker_send(B, "RUN_MS 7000");
  int ra = worker_wait_R(A, 40000), rb = worker_wait_R(B, 40000);
  long okA = worker_kv(A, "ok"), badA = worker_kv(A, "bad"), darkA = worker_kv(A, "none");
  long serA = worker_kv(A, "sum"), preA = worker_kv(A, "pre"), okB = worker_kv(B, "ok");
  if (!ra || !rb) { fprintf(stderr, "serial_ir: run wait failed\n"); fail = 1; }
  if (okA < 20 || okB < 20) {
    fprintf(stderr, "serial_ir: too few IR rounds (A=%ld B=%ld)\n", okA, okB);
    fail = 1;
  }
  if (badA - preA > 2 || darkA > 2) {
    fprintf(stderr, "serial_ir: IR timeouts too high (bad=%ld pre=%ld dark=%ld)\n", badA, preA, darkA);
    fail = 1;
  }
  if (serA < 20) {
    fprintf(stderr, "serial_ir: cable transfers alongside IR too low (%ld)\n", serA);
    fail = 1;
  }
  if (worker_count_log(A, "infrared: on for both consoles") != 1 ||
      worker_count_log(B, "infrared: on for both consoles") != 1 ||
      worker_count_log(A, "infrared: timelines tied") < 1) {
    fprintf(stderr, "serial_ir: missing IR negotiation/meet logs\n");
    fail = 1;
  }
  if (worker_count_log(A, "closed:") != 0 || worker_count_log(B, "closed:") != 0) {
    fprintf(stderr, "serial_ir: unexpected disconnect during IR test\n");
    fail = 1;
  }

out:
  if (fail) { worker_dump_diag("IR-A", A); worker_dump_diag("IR-B", B); }
  worker_quit(A);
  worker_quit(B);
  srv_stop(&s);
  return fail;
}

static int test_serial_full(const char *core, const char *romdir, const char *work)
{
  int fail = 0;
  const int PPORT = 48121, GPORT = 48125;
  char mrom[512], srom[512], cdir[512], dA[512], dB[512], dC[512];
  char envA[200], envB[200], envC[200];
  snprintf(mrom, sizeof(mrom), "%s/link_master.gb", romdir);
  snprintf(srom, sizeof(srom), "%s/link_slave.gb", romdir);
  snprintf(cdir, sizeof(cdir), "%s/cfull", work);
  snprintf(dA, sizeof(dA), "%s/stfA", work);
  snprintf(dB, sizeof(dB), "%s/stfB", work);
  snprintf(dC, sizeof(dC), "%s/stfC", work);

  Worker *A = worker_fork();
  Worker *B = worker_fork();
  Worker *C = worker_fork();
  if (!A || !B || !C) { fprintf(stderr, "serial_full: fork failed\n"); return 1; }

  struct srv s;
  if (srv_start(&s, PTH_KIND_SERIAL_RELAY, "gb", PPORT, GPORT, 2, cdir)) {
    fprintf(stderr, "serial_full: server start failed\n");
    worker_quit(A); worker_quit(B); worker_quit(C);
    return 1;
  }

  /* pth_host_add_local must reject serial relay rooms with -6 */
  struct pth_local_cfg lc;
  memset(&lc, 0, sizeof(lc));
  if (pth_host_add_local(s.h, &lc) != -6) {
    fprintf(stderr, "serial_full: pth_host_add_local did not return -6\n");
    fail = 1;
  }

  uint8_t sidA[8], keyA[32], sidB[8], keyB[32], sidC[8], keyC[32], sidD[8], keyD[32];
  if (pth_client_pair("127.0.0.1", PPORT, "GB-1", 8000, sidA, keyA) ||
      pth_client_pair("127.0.0.1", PPORT, "GB-2", 8000, sidB, keyB) ||
      pth_client_pair("127.0.0.1", PPORT, "GB-3", 8000, sidC, keyC) ||
      pth_client_pair("127.0.0.1", PPORT, "GB-4", 8000, sidD, keyD)) {
    fprintf(stderr, "serial_full: pairing failed\n");
    fail = 1;
    goto out;
  }
  fmt_phone_env(envA, sizeof(envA), GPORT, sidA, keyA);
  fmt_phone_env(envB, sizeof(envB), GPORT, sidB, keyB);
  fmt_phone_env(envC, sizeof(envC), GPORT, sidC, keyC);

  worker_send(A, "INIT\t%s\t%s\t%s\t0\t0\tPHONE\t%s", core, mrom, dA, envA);
  worker_send(B, "INIT\t%s\t%s\t%s\t0\t0\tPHONE\t%s", core, srom, dB, envB);
  if (!worker_wait_R(A, 20000) || !worker_wait_R(B, 20000)) {
    fprintf(stderr, "serial_full: A/B INIT failed\n");
    fail = 1;
    goto out;
  }
  worker_send(A, "RUN_OK 40 20000");
  worker_send(B, "RUN_OK 40 20000");
  if (!worker_wait_R(A, 25000) || !worker_wait_R(B, 25000)) {
    fprintf(stderr, "serial_full: A/B initial link failed\n");
    fail = 1;
    goto out;
  }
  long okA0 = worker_kv(A, "ok");

  /* 3rd real Gambatte instance tries to join -> refused with PTH_R_FULL ("room full") */
  worker_send(C, "INIT\t%s\t%s\t%s\t0\t0\tPHONE\t%s", core, mrom, dC, envC);
  if (!worker_wait_R(C, 20000)) {
    fprintf(stderr, "serial_full: C INIT failed\n");
    fail = 1;
    goto out;
  }
  worker_send(C, "RUN_MS 1500");
  worker_send(A, "RUN_MS 1500");
  worker_send(B, "RUN_MS 1500");
  worker_wait_R(C, 15000);
  worker_wait_R(A, 15000);
  worker_wait_R(B, 15000);

  if (worker_count_msg(C, "Cannot join: the room is full.") != 1 ||
      worker_count_msg(C, "Cable Link connected.") != 0) {
    fprintf(stderr, "serial_full: C did not get room-full notice (full=%d conn=%d)\n",
            worker_count_msg(C, "Cannot join: the room is full."),
            worker_count_msg(C, "Cable Link connected."));
    fail = 1;
  }
  if (worker_kv(A, "ok") <= okA0 + 20 || worker_kv(A, "bad") != 0 || worker_kv(B, "bad") != 0) {
    fprintf(stderr, "serial_full: A/B disturbed by 3rd joiner (ok %ld->%ld bad %ld/%ld)\n",
            okA0, worker_kv(A, "ok"), worker_kv(A, "bad"), worker_kv(B, "bad"));
    fail = 1;
  }

  /* Direct pth_client 4th joiner -> explicit PTH_R_FULL code check */
  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = "127.0.0.1";
  cc.port = GPORT;
  memcpy(cc.sid, sidD, 8);
  memcpy(cc.key, keyD, 32);
  cc.name = "GB-4";
  cc.serial = 1;
  cc.sys_id = "gb";
  struct pth_client *cl = pth_client_new(&cc);
  long long dl = now_ms() + 5000;
  while (cl && now_ms() < dl && pth_client_phase(cl) != PTH_C_FAILED && pth_client_phase(cl) != PTH_C_PLAYING)
    pth_client_poll(cl, 20);
  if (!cl || pth_client_phase(cl) != PTH_C_FAILED || pth_client_refuse_code(cl) != PTH_R_FULL) {
    fprintf(stderr, "serial_full: raw 4th client not refused with PTH_R_FULL (phase=%d code=%u err='%s')\n",
            cl ? pth_client_phase(cl) : -1, cl ? pth_client_refuse_code(cl) : 0,
            cl ? pth_client_error(cl) : "");
    fail = 1;
  }
  if (cl) pth_client_free(cl);
  if (srv_saw_refuse(&s, PTH_R_FULL) < 2) {
    fprintf(stderr, "serial_full: server saw %d PTH_R_FULL refusals (expected >= 2)\n",
            srv_saw_refuse(&s, PTH_R_FULL));
    fail = 1;
  }

out:
  if (fail) { worker_dump_diag("A", A); worker_dump_diag("B", B); worker_dump_diag("C", C); }
  worker_quit(A);
  worker_quit(B);
  worker_quit(C);
  srv_stop(&s);
  return fail;
}

static int test_serial_wrongsys(const char *core, const char *romdir, const char *work)
{
  int fail = 0;
  char mrom[512], cdir1[512], cdir2[512], cdir3[512], dW1[512], dW2[512], env1[200], env2[200];
  snprintf(mrom, sizeof(mrom), "%s/link_master.gb", romdir);
  snprintf(cdir1, sizeof(cdir1), "%s/cws_gb", work);
  snprintf(cdir2, sizeof(cdir2), "%s/cws_nes", work);
  snprintf(cdir3, sizeof(cdir3), "%s/cws_gba", work);
  snprintf(dW1, sizeof(dW1), "%s/stws1", work);
  snprintf(dW2, sizeof(dW2), "%s/stws2", work);

  /* Fork 2 Gambatte workers up front while single-threaded */
  Worker *W1 = worker_fork();
  Worker *W2 = worker_fork();
  if (!W1 || !W2) { fprintf(stderr, "serial_wrongsys: fork failed\n"); return 1; }

  /* 1) NES lockstep client & GBA client refused from a GB serial room */
  {
    struct srv s;
    const int PPORT = 48131, GPORT = 48135;
    if (srv_start(&s, PTH_KIND_SERIAL_RELAY, "gb", PPORT, GPORT, 2, cdir1)) {
      fprintf(stderr, "serial_wrongsys: GB server start failed\n");
      fail = 1;
    } else {
      uint8_t sid1[8], key1[32], sid2[8], key2[32];
      if (pth_client_pair("127.0.0.1", PPORT, "NES-1", 8000, sid1, key1) ||
          pth_client_pair("127.0.0.1", PPORT, "GBA-1", 8000, sid2, key2)) {
        fprintf(stderr, "serial_wrongsys: pairing to GB room failed\n");
        fail = 1;
      } else {
        /* NES lockstep client -> GB room */
        struct pth_client_cfg cc;
        memset(&cc, 0, sizeof(cc));
        cc.host = "127.0.0.1"; cc.port = GPORT;
        memcpy(cc.sid, sid1, 8); memcpy(cc.key, key1, 32);
        cc.name = "NES-1";
        cc.lockstep = 1;
        cc.sys_id = "nes";
        cc.core_ident = "FCEUmm test";
        cc.pad_bytes = 2;
        struct pth_client *cl = pth_client_new(&cc);
        long long dl = now_ms() + 5000;
        while (cl && now_ms() < dl && pth_client_phase(cl) != PTH_C_FAILED && pth_client_phase(cl) != PTH_C_READY)
          pth_client_poll(cl, 20);
        if (!cl || pth_client_phase(cl) != PTH_C_FAILED || pth_client_refuse_code(cl) != PTH_R_SYSTEM) {
          fprintf(stderr, "serial_wrongsys: NES client not refused with PTH_R_SYSTEM (phase=%d code=%u err='%s')\n",
                  cl ? pth_client_phase(cl) : -1, cl ? pth_client_refuse_code(cl) : 0,
                  cl ? pth_client_error(cl) : "");
          fail = 1;
        }
        if (cl) pth_client_free(cl);

        /* GBA client -> GB room */
        memset(&cc, 0, sizeof(cc));
        cc.host = "127.0.0.1"; cc.port = GPORT;
        memcpy(cc.sid, sid2, 8); memcpy(cc.key, key2, 32);
        cc.name = "GBA-1";
        cc.build_id = "gpsp test";
        cc.link_abi = 2;
        cl = pth_client_new(&cc);
        dl = now_ms() + 5000;
        while (cl && now_ms() < dl && pth_client_phase(cl) != PTH_C_FAILED && pth_client_phase(cl) != PTH_C_READY)
          pth_client_poll(cl, 20);
        if (!cl || pth_client_phase(cl) != PTH_C_FAILED || pth_client_refuse_code(cl) != PTH_R_SYSTEM) {
          fprintf(stderr, "serial_wrongsys: GBA client not refused with PTH_R_SYSTEM (phase=%d code=%u err='%s')\n",
                  cl ? pth_client_phase(cl) : -1, cl ? pth_client_refuse_code(cl) : 0,
                  cl ? pth_client_error(cl) : "");
          fail = 1;
        }
        if (cl) pth_client_free(cl);
      }
      srv_stop(&s);
    }
  }

  /* 2) Real Gambatte core (EN) refused from an NES lockstep room */
  {
    struct srv s;
    const int PPORT = 48141, GPORT = 48145;
    if (srv_start(&s, PTH_KIND_LOCKSTEP, "nes", PPORT, GPORT, 2, cdir2)) {
      fprintf(stderr, "serial_wrongsys: NES server start failed\n");
      fail = 1;
    } else {
      uint8_t sid[8], key[32];
      if (pth_client_pair("127.0.0.1", PPORT, "GB-in-NES", 8000, sid, key)) {
        fprintf(stderr, "serial_wrongsys: pairing to NES room failed\n");
        fail = 1;
      } else {
        fmt_phone_env(env1, sizeof(env1), GPORT, sid, key);
        worker_send(W1, "INIT\t%s\t%s\t%s\t0\t0\tPHONE\t%s", core, mrom, dW1, env1);
        if (worker_wait_R(W1, 20000)) {
          worker_send(W1, "RUN_MS 1500");
          worker_wait_R(W1, 15000);
        } else {
          fail = 1;
        }
        if (worker_count_msg(W1, "Cannot join: wrong system for this room.") != 1 ||
            worker_count_msg(W1, "Cable Link connected.") != 0 ||
            srv_saw_refuse(&s, PTH_R_SYSTEM) < 1) {
          fprintf(stderr, "serial_wrongsys: GB in NES room failed (msg=%d conn=%d srv=%d)\n",
                  worker_count_msg(W1, "Cannot join: wrong system for this room."),
                  worker_count_msg(W1, "Cable Link connected."),
                  srv_saw_refuse(&s, PTH_R_SYSTEM));
          fail = 1;
        }
      }
      srv_stop(&s);
    }
  }

  /* 3) Real Gambatte core (ES) refused from a GBA linked room */
  {
    struct srv s;
    const int PPORT = 48151, GPORT = 48155;
    if (srv_start(&s, PTH_KIND_LINKED, "gba", PPORT, GPORT, 4, cdir3)) {
      fprintf(stderr, "serial_wrongsys: GBA server start failed\n");
      fail = 1;
    } else {
      uint8_t sid[8], key[32];
      if (pth_client_pair("127.0.0.1", PPORT, "GB-in-GBA", 8000, sid, key)) {
        fprintf(stderr, "serial_wrongsys: pairing to GBA room failed\n");
        fail = 1;
      } else {
        fmt_phone_env(env2, sizeof(env2), GPORT, sid, key);
        worker_send(W2, "INIT\t%s\t%s\t%s\t1\t0\tPHONE\t%s", core, mrom, dW2, env2);
        if (worker_wait_R(W2, 20000)) {
          worker_send(W2, "RUN_MS 1500");
          worker_wait_R(W2, 15000);
        } else {
          fail = 1;
        }
        if (worker_count_msg(W2, "No se puede entrar: sistema distinto al de esta sala.") != 1 ||
            worker_count_msg(W2, "Cable Link conectado.") != 0 ||
            srv_saw_refuse(&s, PTH_R_SYSTEM) < 1) {
          fprintf(stderr, "serial_wrongsys: GB in GBA room failed (msg=%d conn=%d srv=%d)\n",
                  worker_count_msg(W2, "No se puede entrar: sistema distinto al de esta sala."),
                  worker_count_msg(W2, "Cable Link conectado."),
                  srv_saw_refuse(&s, PTH_R_SYSTEM));
          fail = 1;
        }
      }
      srv_stop(&s);
    }
  }

  if (fail) { worker_dump_diag("W1", W1); worker_dump_diag("W2", W2); }
  worker_quit(W1);
  worker_quit(W2);
  return fail;
}

static int test_serial_localkey(const char *core, const char *romdir, const char *work)
{
  int fail = 0;
  const int PPORT = 48161, GPORT = 48165;
  const unsigned TARGET = 150;
  char mrom[512], srom[512], cdir[512], dA[512], dB[512], envA[200], envB[200];
  snprintf(mrom, sizeof(mrom), "%s/link_master.gb", romdir);
  snprintf(srom, sizeof(srom), "%s/link_slave.gb", romdir);
  snprintf(cdir, sizeof(cdir), "%s/clocal", work);
  snprintf(dA, sizeof(dA), "%s/stlA", work);
  snprintf(dB, sizeof(dB), "%s/stlB", work);

  Worker *A = worker_fork();
  Worker *B = worker_fork();
  if (!A || !B) { fprintf(stderr, "serial_localkey: fork failed\n"); return 1; }

  struct srv s;
  if (srv_start(&s, PTH_KIND_SERIAL_RELAY, "gb", PPORT, GPORT, 2, cdir)) {
    fprintf(stderr, "serial_localkey: server start failed\n");
    worker_quit(A); worker_quit(B);
    return 1;
  }

  uint8_t zero8[8] = {0}, zero32[32] = {0}, lsid[8], lkey[32], bsid[8], bkey[32];
  pth_random(lsid, sizeof(lsid));
  pth_random(lkey, sizeof(lkey));
  lsid[0] |= 1; lkey[0] |= 1;

  /* Zero sid / zero key must be refused */
  if (pth_host_local_key(s.h, zero8, lkey) == 0 || pth_host_local_key(s.h, lsid, zero32) == 0) {
    fprintf(stderr, "serial_localkey: zero sid/key accepted\n");
    fail = 1;
  }
  if (pth_host_local_key(s.h, lsid, lkey) != 0) {
    fprintf(stderr, "serial_localkey: pth_host_local_key failed\n");
    fail = 1;
    goto out;
  }

  /* Connecting from non-127.0.0.1 (127.0.0.2) with the local key must be dropped without a nonce reply */
  {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd >= 0) {
      struct sockaddr_in la, ra;
      memset(&la, 0, sizeof(la));
      la.sin_family = AF_INET;
      inet_pton(AF_INET, "127.0.0.2", &la.sin_addr);
      memset(&ra, 0, sizeof(ra));
      ra.sin_family = AF_INET;
      ra.sin_port = htons((uint16_t)GPORT);
      inet_pton(AF_INET, "127.0.0.1", &ra.sin_addr);
      if (bind(fd, (struct sockaddr *)&la, sizeof(la)) == 0 &&
          connect(fd, (struct sockaddr *)&ra, sizeof(ra)) == 0) {
        uint8_t pre[12];
        memcpy(pre, "PTH2", 4);
        memcpy(pre + 4, lsid, 8);
        ssize_t sw = send(fd, pre, sizeof(pre), MSG_NOSIGNAL);
        (void)sw;
        struct pollfd pf = { fd, POLLIN, 0 };
        uint8_t buf[32];
        ssize_t rr = (poll(&pf, 1, 2000) > 0) ? recv(fd, buf, sizeof(buf), 0) : -1;
        if (rr > 0) {
          fprintf(stderr, "serial_localkey: non-loopback 127.0.0.2 got %zd bytes with local key\n", rr);
          fail = 1;
        }
      }
      close(fd);
    }
  }

  /* Pair console B; phone plays locally as loopback client A with lsid/lkey */
  if (pth_client_pair("127.0.0.1", PPORT, "Console-B", 8000, bsid, bkey)) {
    fprintf(stderr, "serial_localkey: pairing console B failed\n");
    fail = 1;
    goto out;
  }
  fmt_phone_env(envA, sizeof(envA), GPORT, lsid, lkey);
  fmt_phone_env(envB, sizeof(envB), GPORT, bsid, bkey);

  worker_send(A, "INIT\t%s\t%s\t%s\t0\t0\tPHONE\t%s", core, mrom, dA, envA);
  worker_send(B, "INIT\t%s\t%s\t%s\t0\t0\tPHONE\t%s", core, srom, dB, envB);
  if (!worker_wait_R(A, 20000) || !worker_wait_R(B, 20000)) {
    fprintf(stderr, "serial_localkey: worker INIT failed\n");
    fail = 1;
    goto out;
  }

  worker_send(A, "RUN_OK %u 30000", TARGET);
  worker_send(B, "RUN_OK %u 30000", TARGET);
  int ra = worker_wait_R(A, 40000), rb = worker_wait_R(B, 40000);
  if (!ra || !rb || strncmp(A->rline, "reached", 7) != 0 || strncmp(B->rline, "reached", 7) != 0) {
    fprintf(stderr, "serial_localkey: did not reach %u transfers (ra=%d rb=%d)\n", TARGET, ra, rb);
    fail = 1;
  }
  if (worker_kv(A, "bad") != 0 || worker_kv(B, "bad") != 0 ||
      worker_kv(A, "ringbad") != 0 || worker_kv(B, "ringbad") != 0 ||
      worker_kv(A, "sumok") != 1 || worker_kv(B, "sumok") != 1) {
    fprintf(stderr, "serial_localkey: transfer integrity failed\n");
    fail = 1;
  }

out:
  if (fail) { worker_dump_diag("LocalA", A); worker_dump_diag("PeerB", B); }
  worker_quit(A);
  worker_quit(B);
  srv_stop(&s);
  return fail;
}

int main(int argc, char **argv)
{
  if (argc < 4) {
    fprintf(stderr, "usage: %s <gambatte_pixeltether_libretro.so> <romdir> <workdir>\n", argv[0]);
    return 2;
  }
  const char *core = argv[1], *romdir = argv[2], *work = argv[3];
  signal(SIGPIPE, SIG_IGN);
  alarm(220);
  mkdir(work, 0700);

  int any_fail = 0, f;

  f = test_serial_2p(core, romdir, work);
  printf("RESULT serial_2p=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  f = test_serial_ir(core, romdir, work);
  printf("RESULT serial_ir=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  f = test_serial_full(core, romdir, work);
  printf("RESULT serial_full=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  f = test_serial_wrongsys(core, romdir, work);
  printf("RESULT serial_wrongsys=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  f = test_serial_localkey(core, romdir, work);
  printf("RESULT serial_localkey=%s\n", f ? "FAIL" : "PASS");
  fflush(stdout);
  any_fail |= f;

  return any_fail ? 1 : 0;
}
