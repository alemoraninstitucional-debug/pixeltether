/* PixelTether phone room mode (console side of PTH1 v2):
 *
 * When paired with an Android link server (peer_kind == "android_host" in
 * PixelTether's link.sock / status.json), pressing R2 toggles phone room mode
 * instead of the console-to-console twin link. The phone runs all linked GBA
 * copies and streams per-frame link transcripts back to each console; this
 * console runs its own GBA locally, driven by retro_run:
 *   - CONNECTING / UPLOADING / READY: game paused (last frame duplicated),
 *     upload progress shown via libretro OSD;
 *   - PLAYING: inputs sent up to frame + delay and buffered in a pad ring so
 *     the local GBA receives the exact same pad via gpsp_pad_hook; waits for
 *     the frame's transcript, feeds it, runs the frame, checks feed status,
 *     sends periodic twin hashes, and applies server resyncs when needed;
 *   - R2 again, server END / REFUSE / failure, feed error, or frontend menu /
 *     pause ends the phone room and restores normal play seamlessly.
 *
 * Test hook (ignored unless set and non-empty):
 *   PT_PHONE_TEST="host:port:sid_hex:key_hex:peer_kind"
 * Injects link info without link.sock for automated tests (src/pt_host/tests/room_core.c).
 */
#define _GNU_SOURCE
#include "phone_room.h"

#ifdef GPSP_TWIN
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "replica_net.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_proto.h"

#define PR_PAD_RING       256u
#define PR_LOCAL_PAUSE_MS 400
#define PR_TX_WAIT_MS 8          /* longest wait inside retro_run for a frame's data before giving the refresh up */

/* Core exports implemented in libretro.c / input.c */
bool retro_gpsp_twin_session_overrides(int builtin_bios, int interpreter);
void retro_pt_link_replay_attach(unsigned side, unsigned nsides);
void retro_pt_link_detach(void);
int retro_pt_link_feed(const void *data, size_t len);
size_t retro_pt_link_feed_status(int *err, uint64_t *records);
bool retro_pt_link_state_set(const void *buf, size_t size);
unsigned retro_pt_link_abi(void);
const char *retro_pt_build_id(void);
uint32_t gpsp_frontend_pad(unsigned port);

struct pr_pad_slot {
  uint32_t frame;
  uint16_t mask;
  uint8_t valid;
};

static struct {
  char rom_path[4096];
  retro_environment_t env;
  bool spanish;

  bool active;
  bool started;
  bool pending_overrides;
  bool overrides_applied;
  bool restore_overrides;

  /* Pending / active connection parameters */
  char host[64];
  int port;
  uint8_t sid[8];
  uint8_t key[32];
  char name[32];
  char title[64];

  struct pth_client *cl;
  uint8_t *rom;
  size_t rom_size;
  uint8_t *state;
  size_t state_size;

  unsigned players, slot, delay, hash_every;
  uint32_t frame;
  uint16_t cur_pad;
  struct pr_pad_slot pad_ring[PR_PAD_RING];

  int last_phase;
  int last_pct;
  unsigned msg_tick;
  int64_t last_msg_ms;
  int64_t last_run_ms;

  /* Session stats */
  unsigned stalls;
  unsigned waited;             /* frames whose data came during the short wait (a refresh saved) */
  unsigned hashes;
  unsigned resyncs;
  unsigned feed_errors;

  /* timing diagnostics, one log line per 600 frames: how late the late data was (ms from the refresh that missed
   * it until it arrived), how many later frames were already there when it came (bursts), and how many frames
   * were waiting ahead on an ordinary frame (buffer depth). Steady lateness = the delay is shorter than the
   * network round trip; big bursts after a wait = the Wi-Fi delivers in clumps. */
  int64_t stall_since;
  uint16_t late_ms[256]; unsigned nlate;
  unsigned burst_sum, burst_max, nburst;
  unsigned depth_sum, depth_n, depth_zero;
  unsigned win_stalls, win_waited;
} pr;

static void pr_timing_window(void);

static int64_t pr_now_ms(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static bool pr_spanish(void)
{
  unsigned lang = RETRO_LANGUAGE_ENGLISH;
  if (pr.env && pr.env(RETRO_ENVIRONMENT_GET_LANGUAGE, &lang))
    return lang == RETRO_LANGUAGE_SPANISH;
  return pr.spanish;
}

static void pr_show_msg(const char *msg, unsigned frames)
{
  if (!pr.env || !msg || !*msg)
    return;
  {
    struct retro_message m = { msg, frames };
    pr.env(RETRO_ENVIRONMENT_SET_MESSAGE, &m);
  }
}

static void sanitize_str(char *s)
{
  for (; *s; s++) {
    unsigned char c = (unsigned char)*s;
    if (c < 0x20 || c == 0x7F)
      *s = ' ';
  }
}

static void pr_console_name(const char *link_name, char *out, size_t len)
{
  const char *u = NULL;
  char host[64] = "";
  if (link_name && *link_name) {
    snprintf(out, len, "%s", link_name);
  } else if (pr.env && pr.env(RETRO_ENVIRONMENT_GET_USERNAME, &u) && u && *u) {
    snprintf(out, len, "%s", u);
  } else if (gethostname(host, sizeof(host) - 1) == 0 && host[0] &&
             strcmp(host, "localhost") && strcmp(host, "(none)")) {
    host[sizeof(host) - 1] = 0;
    snprintf(out, len, "%s", host);
  } else {
    snprintf(out, len, "console");
  }
  sanitize_str(out);
  if (!out[0])
    snprintf(out, len, "console");
}

static void pad_put(uint32_t f, uint16_t mask)
{
  unsigned i = f & (PR_PAD_RING - 1);
  pr.pad_ring[i].frame = f;
  pr.pad_ring[i].mask = mask;
  pr.pad_ring[i].valid = 1;
}

static uint16_t pad_get(uint32_t f)
{
  unsigned i = f & (PR_PAD_RING - 1);
  if (pr.pad_ring[i].valid && pr.pad_ring[i].frame == f)
    return pr.pad_ring[i].mask;
  return 0;
}

static uint32_t phone_pad_hook(uint32_t local_mask)
{
  (void)local_mask;
  return pr.cur_pad;
}

/* Parse PT_PHONE_TEST="host:port:sid_hex:key_hex:peer_kind". */
static bool parse_test_env(const char *s, char *host, size_t hlen, int *port,
                           char *sid_hex, size_t slen, char *key_hex, size_t klen,
                           char *peer_kind, size_t plen)
{
  const char *p1, *p2, *p3, *p4;
  if (!s || !*s)
    return false;
  p1 = strchr(s, ':');
  if (!p1) return false;
  p2 = strchr(p1 + 1, ':');
  if (!p2) return false;
  p3 = strchr(p2 + 1, ':');
  if (!p3) return false;
  p4 = strchr(p3 + 1, ':');
  if (!p4) return false;
  snprintf(host, hlen, "%.*s", (int)(p1 - s), s);
  {
    char pb[16];
    snprintf(pb, sizeof(pb), "%.*s", (int)(p2 - (p1 + 1)), p1 + 1);
    *port = atoi(pb);
  }
  snprintf(sid_hex, slen, "%.*s", (int)(p3 - (p2 + 1)), p2 + 1);
  snprintf(key_hex, klen, "%.*s", (int)(p4 - (p3 + 1)), p3 + 1);
  snprintf(peer_kind, plen, "%s", p4 + 1);
  return true;
}

static uint8_t *read_rom_file(const char *path, size_t *out_size)
{
  FILE *f;
  long k;
  uint8_t *b;
  if (!path || !*path)
    return NULL;
  f = fopen(path, "rb");
  if (!f)
    return NULL;
  if (fseek(f, 0, SEEK_END) != 0) {
    fclose(f);
    return NULL;
  }
  k = ftell(f);
  if (k <= 0 || (unsigned long)k > PTH_MAX_ROM || fseek(f, 0, SEEK_SET) != 0) {
    fclose(f);
    return NULL;
  }
  b = (uint8_t *)malloc((size_t)k);
  if (!b) {
    fclose(f);
    return NULL;
  }
  if (fread(b, 1, (size_t)k, f) != (size_t)k) {
    free(b);
    fclose(f);
    return NULL;
  }
  fclose(f);
  *out_size = (size_t)k;
  return b;
}

static void phone_room_end(const char *reason, const char *err_msg, bool notify)
{
  char msg[256] = "";
  if (err_msg && *err_msg)
    snprintf(msg, sizeof(msg), "%s", err_msg);

  if (pr.active || pr.cl || pr.started) {
    replica_log_line("phone room: ended (%s)%s%s frames=%u stalls=%u waited=%u hashes=%u resyncs=%u feed_err=%u",
                     reason ? reason : "-", msg[0] ? ": " : "", msg,
                     pr.frame, pr.stalls, pr.waited, pr.hashes, pr.resyncs, pr.feed_errors);
  }
  if (pr.started && pr.cl && (pr.depth_n || pr.nlate))
    pr_timing_window();                     /* the last, partial window */
  if (pr.started) {
    retro_gpsp_twin_set_pad_hook(NULL);
    retro_pt_link_detach();
  }
  if (pr.cl) {
    pth_client_free(pr.cl);
    pr.cl = NULL;
  }
  free(pr.rom);
  pr.rom = NULL;
  pr.rom_size = 0;
  free(pr.state);
  pr.state = NULL;
  pr.state_size = 0;
  memset(pr.key, 0, sizeof(pr.key));
  memset(pr.sid, 0, sizeof(pr.sid));
  pr.active = false;
  pr.started = false;
  pr.pending_overrides = false;
  pr.last_run_ms = 0;

  if (pr.overrides_applied) {
    pr.overrides_applied = false;
    if (!retro_gpsp_twin_session_overrides(-1, -1))
      pr.restore_overrides = true;
  }

  if (notify) {
    if (msg[0])
      pr_show_msg(msg, 240);
    else
      pr_show_msg(pr_spanish()
        ? "Sala del celular terminada. Juego normal restaurado."
        : "Phone room ended. Normal play restored.", 240);
  }
}

static void phone_room_end_failed(void)
{
  const char *err = pr.cl ? pth_client_error(pr.cl) : NULL;
  phone_room_end("client failed", (err && *err) ? err : NULL, true);
}

static bool pr_begin_client(void)
{
  struct pth_client_cfg cc;
  const char *base;
  size_t ssz;

  ssz = retro_gpsp_twin_state_size();
  pr.state = (uint8_t *)malloc(ssz);
  if (!pr.state || !retro_gpsp_twin_save(pr.state, ssz)) {
    phone_room_end("state save failed",
                   pr_spanish() ? "Sala del celular: no se pudo guardar el estado."
                                : "Phone room: could not save game state.", true);
    return false;
  }
  pr.state_size = ssz;

  pr.rom = read_rom_file(pr.rom_path, &pr.rom_size);
  if (!pr.rom) {
    phone_room_end("rom read failed",
                   pr_spanish() ? "Sala del celular: no se pudo leer el juego."
                                : "Phone room: could not read the game file.", true);
    return false;
  }

  base = strrchr(pr.rom_path, '/');
  snprintf(pr.title, sizeof(pr.title), "%s", base ? base + 1 : pr.rom_path);
  sanitize_str(pr.title);

  memset(&cc, 0, sizeof(cc));
  cc.host = pr.host;
  cc.port = pr.port ? pr.port : PTH_PORT;
  memcpy(cc.sid, pr.sid, 8);
  memcpy(cc.key, pr.key, 32);
  cc.name = pr.name[0] ? pr.name : "console";
  cc.build_id = retro_pt_build_id();
  cc.link_abi = retro_pt_link_abi();
  cc.core_path = NULL;
  cc.rom = pr.rom;
  cc.rom_size = pr.rom_size;
  cc.title = pr.title;
  cc.state = pr.state;
  cc.state_size = pr.state_size;

  pr.cl = pth_client_new(&cc);
  if (!pr.cl) {
    phone_room_end("out of memory",
                   pr_spanish() ? "Sala del celular: memoria insuficiente."
                                : "Phone room: out of memory.", true);
    return false;
  }
  if (pth_client_phase(pr.cl) == PTH_C_FAILED) {
    phone_room_end_failed();
    return false;
  }

  pr.last_phase = -1;
  pr.last_pct = -1;
  pr.msg_tick = 0;
  pr.last_msg_ms = 0;
  pr.frame = 0;
  pr.stalls = 0;
  pr.waited = 0;
  pr.stall_since = 0;
  pr.nlate = 0; pr.burst_sum = pr.burst_max = pr.nburst = 0; pr.depth_sum = pr.depth_n = pr.depth_zero = 0;
  pr.win_stalls = pr.win_waited = 0;
  pr.hashes = 0;
  pr.resyncs = 0;
  pr.feed_errors = 0;
  pr.last_run_ms = pr_now_ms();
  replica_log_line("phone room: connecting to %s:%d as %s (%s, %zu bytes)",
                   pr.host, cc.port, cc.name, pr.title, pr.rom_size);
  return true;
}

static void pr_check_notice(void)
{
  char txt[128];
  unsigned code = pth_client_notice(pr.cl, txt, sizeof(txt));
  if (!code)
    return;
  replica_log_line("phone room: notice %u: %s", code, txt);
  if (txt[0])
    pr_show_msg(txt, 240);
}

static void pr_show_progress(int phase)
{
  const int64_t now = pr_now_ms();
  if (phase == PTH_C_READY) {
    if (pr.last_phase != PTH_C_READY || (pr.msg_tick % 120) == 0) {
      pr_show_msg(pr_spanish()
        ? "Sala del celular: listo, esperando inicio... R2 = cancelar."
        : "Phone room: ready, waiting to start... R2 = cancel.", 150);
      pr.last_msg_ms = now;
    }
    pr.last_phase = phase;
    pr.msg_tick++;
    return;
  }
  {
    int pct = pth_client_upload_percent(pr.cl);
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    if (pr.last_phase != phase ||
        (pct != pr.last_pct && (now - pr.last_msg_ms >= 200 || pct == 100)) ||
        (pr.msg_tick % 120) == 0) {
      char msg[128];
      if (pr_spanish())
        snprintf(msg, sizeof(msg), "Sala del celular: enviando el juego... %d%%", pct);
      else
        snprintf(msg, sizeof(msg), "Phone room: sending the game... %d%%", pct);
      pr_show_msg(msg, 150);
      pr.last_pct = pct;
      pr.last_msg_ms = now;
    }
    pr.last_phase = phase;
    pr.msg_tick++;
  }
}

static bool pr_apply_resync(void)
{
  uint32_t rf;
  const uint8_t *st, *ls;
  size_t sn, ln;
  if (!pth_client_resync(pr.cl, &rf, &st, &sn, &ls, &ln))
    return true;
  if (!retro_gpsp_twin_load(st, sn) || !retro_pt_link_state_set(ls, ln)) {
    phone_room_end("resync load failed", NULL, true);
    return false;
  }
  pr.frame = rf + 1;
  pr.resyncs++;
  pr.last_run_ms = pr_now_ms();
  replica_log_line("phone room: resync to end of frame %u (next frame %u)", rf, pr.frame);
  return true;
}

static bool pr_send_inputs_upto(uint32_t target, uint16_t live_pad)
{
  while (pth_client_next_input(pr.cl) <= target) {
    uint32_t f = pth_client_next_input(pr.cl);
    int ph;
    pad_put(f, live_pad);
    pth_client_input(pr.cl, f, live_pad);
    ph = pth_client_phase(pr.cl);
    if (ph == PTH_C_ENDED) {
      phone_room_end("server ended", NULL, true);
      return false;
    }
    if (ph == PTH_C_FAILED) {
      phone_room_end_failed();
      return false;
    }
  }
  return true;
}

/* ---- public API ------------------------------------------------------- */

void phone_room_attach(const char *rom_path, retro_environment_t env)
{
  unsigned lang = RETRO_LANGUAGE_ENGLISH;
  snprintf(pr.rom_path, sizeof(pr.rom_path), "%s", rom_path ? rom_path : "");
  pr.env = env;
  pr.spanish = env && env(RETRO_ENVIRONMENT_GET_LANGUAGE, &lang) && lang == RETRO_LANGUAGE_SPANISH;
}

void phone_room_detach(void)
{
  phone_room_end("content unloaded", NULL, false);
  pr.rom_path[0] = 0;
}

bool phone_room_active(void)
{
  return pr.active;
}

/* a phone room game is running (not just connecting): leaving it takes a held R2 (libretro.c pt_r2_tick) */
bool phone_room_playing(void)
{
  return pr.active && pr.started;
}

bool phone_room_spanish(void)
{
  return pr_spanish();
}

bool phone_room_waiting(void)
{
  return pr.active && !pr.started;
}

void phone_room_stop(const char *reason, bool notify)
{
  if (pr.active || pr.cl || pr.started)
    phone_room_end(reason, NULL, notify);
}

/* Returns true if R2 was handled by phone room mode (started, ended, or failed);
 * returns false when not paired with an android_host so normal R2 link runs. */
bool phone_room_toggle(void)
{
  char host[64] = "", sid_hex[32] = "", key_hex[80] = "", peer_kind[32] = "", link_name[32] = "";
  int port = PTH_PORT;
  const char *test_env;

  if (pr.active) {
    phone_room_end("ended with R2", NULL, true);
    return true;
  }

  test_env = getenv("PT_PHONE_TEST");
  if (test_env && *test_env) {
    if (!parse_test_env(test_env, host, sizeof(host), &port,
                        sid_hex, sizeof(sid_hex), key_hex, sizeof(key_hex),
                        peer_kind, sizeof(peer_kind)))
      return false;
  } else {
    if (!replica_read_link_phone(host, sizeof(host), &port,
                                 sid_hex, sizeof(sid_hex), key_hex, sizeof(key_hex),
                                 peer_kind, sizeof(peer_kind), link_name, sizeof(link_name)))
      return false;
  }

  if (strcmp(peer_kind, "android_host") != 0) {
    memset(key_hex, 0, sizeof(key_hex));
    return false;
  }

  if (!host[0] || !pr.rom_path[0] ||
      pth_hex_decode(sid_hex, strlen(sid_hex), pr.sid, 8) != 0 ||
      pth_hex_decode(key_hex, strlen(key_hex), pr.key, 32) != 0) {
    memset(key_hex, 0, sizeof(key_hex));
    memset(pr.key, 0, sizeof(pr.key));
    memset(pr.sid, 0, sizeof(pr.sid));
    replica_log_line("phone room: invalid link info (host=%s sid_len=%zu)", host, strlen(sid_hex));
    pr_show_msg(pr_spanish()
      ? "Sala del celular: datos de sesión inválidos."
      : "Phone room: invalid session info.", 240);
    return true;
  }
  memset(key_hex, 0, sizeof(key_hex));

  snprintf(pr.host, sizeof(pr.host), "%s", host);
  pr.port = port ? port : PTH_PORT;
  pr_console_name(link_name, pr.name, sizeof(pr.name));
  pr.active = true;
  pr.started = false;
  pr.restore_overrides = false;

  if (retro_gpsp_twin_session_overrides(1, 0)) {
    pr.overrides_applied = true;
    pr.pending_overrides = false;
    pr_begin_client();
  } else {
    /* Official BIOS currently executing in BIOS range: retry on next frame. */
    pr.pending_overrides = true;
  }
  return true;
}

static unsigned pr_ahead(uint32_t f)
{
  const uint8_t *d; size_t n; unsigned k = 0;
  while (k < 16 && pth_client_transcript(pr.cl, f + 1 + k, &d, &n)) k++;
  return k;
}

static int cmp_u16(const void *a, const void *b) { return (int)*(const uint16_t *)a - (int)*(const uint16_t *)b; }

static void pr_timing_window(void)
{
  unsigned p50 = 0, p95 = 0, mx = 0;
  if (pr.nlate) {
    qsort(pr.late_ms, pr.nlate, sizeof(pr.late_ms[0]), cmp_u16);
    p50 = pr.late_ms[pr.nlate / 2]; p95 = pr.late_ms[(pr.nlate * 95) / 100]; mx = pr.late_ms[pr.nlate - 1];
  }
  replica_log_line("phone room timing: frames %u-%u delay %u: refreshes lost %u, saved by waiting %u; late data %u x "
                   "(p50 %u ms, p95 %u ms, max %u ms); after a wait %.1f more frames were already there (max %u); "
                   "frames ahead on time avg %.1f, none ahead %u",
                   pr.frame + 1 > 600 ? pr.frame + 1 - 600 : 0, pr.frame, pr.delay, pr.win_stalls, pr.win_waited,
                   pr.nlate, p50, p95, mx, pr.nburst ? (double)pr.burst_sum / pr.nburst : 0.0, pr.burst_max,
                   pr.depth_n ? (double)pr.depth_sum / pr.depth_n : 0.0, pr.depth_zero);
  pr.nlate = 0; pr.burst_sum = pr.burst_max = pr.nburst = 0; pr.depth_sum = pr.depth_n = pr.depth_zero = 0;
  pr.win_stalls = pr.win_waited = 0;
}

int phone_room_run_frame_begin(void)
{
  int ph;
  const uint8_t *tx;
  size_t tn;
  uint16_t live;

  if (!pr.active) {
    if (pr.restore_overrides && retro_gpsp_twin_session_overrides(-1, -1))
      pr.restore_overrides = false;
    return PHONE_STEP_NORMAL;
  }

  if (pr.pending_overrides) {
    if (!retro_gpsp_twin_session_overrides(1, 0))
      return PHONE_STEP_NORMAL;
    pr.pending_overrides = false;
    pr.overrides_applied = true;
    if (!pr_begin_client())
      return PHONE_STEP_NORMAL;
  }

  if (!pr.cl) {
    phone_room_end("missing client", NULL, true);
    return PHONE_STEP_NORMAL;
  }

  /* Opening the frontend menu / pausing stops retro_run (> 400 ms gap): end phone room. */
  if (pr.started && pr.last_run_ms) {
    int64_t gap = pr_now_ms() - pr.last_run_ms;
    if (gap > PR_LOCAL_PAUSE_MS) {
      phone_room_end("local frontend paused", NULL, true);
      return PHONE_STEP_NORMAL;
    }
  }

  ph = pth_client_poll(pr.cl, 0);
  pr_check_notice();
  if (ph == PTH_C_ENDED) {
    phone_room_end("server ended", NULL, true);
    return PHONE_STEP_NORMAL;
  }
  if (ph == PTH_C_FAILED) {
    phone_room_end_failed();
    return PHONE_STEP_NORMAL;
  }
  if (ph != PTH_C_PLAYING) {
    pr_show_progress(ph);
    pr.last_run_ms = pr_now_ms();
    return PHONE_STEP_PAUSED;
  }

  if (!pr.started) {
    if (pth_client_start_info(pr.cl, &pr.players, &pr.slot, &pr.delay, &pr.hash_every) != 0) {
      phone_room_end("bad start info", NULL, true);
      return PHONE_STEP_NORMAL;
    }
    if (!pr.hash_every)
      pr.hash_every = 60;
    /* Reload our own saved twin state so audio_samples_accumulator and dynarec
     * caches start at the exact same point as the phone server's copy. */
    if (pr.state && !retro_gpsp_twin_load(pr.state, pr.state_size)) {
      phone_room_end("state reload failed", NULL, true);
      return PHONE_STEP_NORMAL;
    }
    free(pr.rom);
    pr.rom = NULL;
    pr.rom_size = 0;
    free(pr.state);
    pr.state = NULL;
    pr.state_size = 0;

    retro_pt_link_replay_attach(pr.slot, pr.players);
    retro_gpsp_twin_set_pad_hook(phone_pad_hook);
    memset(pr.pad_ring, 0, sizeof(pr.pad_ring));
    for (uint32_t f = 0; f < pr.delay; f++)
      pad_put(f, 0);
    pr.frame = 0;
    pr.started = true;
    pr.last_run_ms = pr_now_ms();
    replica_log_line("phone room: started slot=%u players=%u delay=%u hash_every=%u",
                     pr.slot, pr.players, pr.delay, pr.hash_every);
    pr_show_msg(pr_spanish() ? "Sala del celular conectada." : "Phone room connected.", 120);
  }

  if (!pr_apply_resync())
    return PHONE_STEP_NORMAL;

  /* Sample frontend buttons and send inputs up to frame + delay before checking
   * the transcript (prevents deadlock when delay == 1 and the server needs frame+1). */
  live = (uint16_t)gpsp_frontend_pad(0);
  /* the shared delay may change during the game (PTH_DELAY, adaptive to the slowest link): inputs are indexed by
   * absolute frame, so only how far ahead the live pad is sent changes */
  pr.delay = pth_client_delay_at(pr.cl, pr.frame);
  if (!pr_send_inputs_upto(pr.frame + pr.delay, live))
    return PHONE_STEP_NORMAL;
  if (!pr_apply_resync())
    return PHONE_STEP_NORMAL;
  if (!pr_send_inputs_upto(pr.frame + pr.delay, live))
    return PHONE_STEP_NORMAL;

  if (!pth_client_transcript(pr.cl, pr.frame, &tx, &tn)) {
    if (!pr.stall_since) pr.stall_since = pr_now_ms();
    /* The data of this frame is often only a few ms late (Wi-Fi): waiting for it here (poll wakes on the UDP or
     * TCP packet) costs those ms, while giving up costs the whole screen refresh (16.7 ms) and the game slows
     * down. The wait stays well inside the refresh: emulating a frame takes 2-5 ms on these consoles. */
    const int64_t w0 = pr_now_ms();
    int got = 0;
    while (pr_now_ms() - w0 < PR_TX_WAIT_MS) {
      ph = pth_client_poll(pr.cl, 1);
      if (ph != PTH_C_PLAYING) break;
      if (pth_client_transcript(pr.cl, pr.frame, &tx, &tn)) { got = 1; break; }
    }
    if (!got) {
      pr.stalls++;
      pr.win_stalls++;
      pr.last_run_ms = pr_now_ms();
      return PHONE_STEP_STALL;
    }
    pr.waited++;
    pr.win_waited++;
  }
  if (pr.stall_since) {                     /* this frame's data was late: by how much, and did more come with it */
    const int64_t late = pr_now_ms() - pr.stall_since;
    if (pr.nlate < 256) pr.late_ms[pr.nlate++] = (uint16_t)(late > 65535 ? 65535 : late);
    const unsigned b = pr_ahead(pr.frame);
    pr.burst_sum += b; pr.nburst++; if (b > pr.burst_max) pr.burst_max = b;
    pr.stall_since = 0;
  } else {
    const unsigned a = pr_ahead(pr.frame);
    pr.depth_sum += a; pr.depth_n++; if (!a) pr.depth_zero++;
  }

  if (retro_pt_link_feed(tx, tn) != 0) {
    pr.feed_errors++;
    phone_room_end("feed overflow", NULL, true);
    return PHONE_STEP_NORMAL;
  }

  pr.cur_pad = pad_get(pr.frame);
  return PHONE_STEP_PLAY;
}

void phone_room_run_frame_end(void)
{
  int ferr = 0;
  uint64_t recs = 0;
  size_t left;

  if (!pr.active || !pr.started || !pr.cl)
    return;

  left = retro_pt_link_feed_status(&ferr, &recs);
  if (ferr || left) {
    pr.feed_errors++;
    replica_log_line("phone room: frame %u transcript err=%d left=%zu", pr.frame, ferr, left);
    phone_room_end("feed error", NULL, true);
    return;
  }

  if ((pr.frame + 1) % pr.hash_every == 0) {
    int ph;
    pth_client_hash(pr.cl, pr.frame, retro_gpsp_twin_hash());
    pr.hashes++;
    ph = pth_client_poll(pr.cl, 0);
    if (ph == PTH_C_ENDED) {
      phone_room_end("server ended", NULL, true);
      return;
    }
    if (ph == PTH_C_FAILED) {
      phone_room_end_failed();
      return;
    }
  }

  if ((pr.frame + 1) % 600 == 0)
    pr_timing_window();
  pr.frame++;
  pr.last_run_ms = pr_now_ms();
}

void phone_room_stats(char *buf, size_t len)
{
  snprintf(buf, len, "phone=%d started=%d slot=%u players=%u delay=%u frame=%u stalls=%u hashes=%u resyncs=%u feed_err=%u",
           pr.active ? 1 : 0, pr.started ? 1 : 0, pr.slot, pr.players, pr.delay,
           pr.frame, pr.stalls, pr.hashes, pr.resyncs, pr.feed_errors);
}

#endif /* GPSP_TWIN */
