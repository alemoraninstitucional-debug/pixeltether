/* PixelTether lockstep link core (NES / SNES / Neo Geo), GPL-2.0-or-later.
 *
 * A thin libretro core that loads the console's stock emulator core (for
 * example fceumm_libretro.so) from the same folder and plays it in lockstep
 * with another console over the PixelTether link:
 *
 *   - Both consoles run the same game with the same emulator core. Only the
 *     pad of each player travels: the host is Player 1 (port 0), the guest is
 *     Player 2 (port 1). Frame f runs when both pads for frame f are known;
 *     each pad is sent PTL_DELAY frames ahead, so the network has that much
 *     time to deliver it before anybody waits.
 *   - At link start the host's game (serialized state: RAM, save memory, all
 *     of it) and its core option values are copied to the guest, and both
 *     restart from that same state. Every PTL_HASH_EVERY frames both sides
 *     hash their serialized state and compare: a difference ends the link.
 *   - Before anything is copied both consoles compare: system, emulator core
 *     name + version, sha256 of the game file (and of neogeo.zip for Neo
 *     Geo). Any difference is refused with a clear message.
 *   - The guest's own game is kept: its state and save memory are saved
 *     before the link, the frontend sees the guest's own save memory during
 *     the link, and the link end puts the guest back where it was.
 *
 * R2 (never passed to the game): not linked -> wait for the other console
 * (the game pauses); waiting -> cancel; linked -> end the link on both.
 * L2 (never passed to the game): hold for fast forward when not linked.
 * Reset, loading a state and cheats end the link on both consoles, then run.
 * Opening the frontend menu during the link ends it (the other console would
 * otherwise wait).
 *
 * Transport: the PixelTether link session (pt_linkinfo.h: role, addresses,
 * session id + key; or the muOS Device Link) on TCP port 56400, the same port
 * as the Gambatte link (one game runs at a time). Mutual authentication like
 * pt7 ("PL" magic so a Gambatte peer is recognised and refused), then
 * messages {type, len, payload, HMAC-SHA256 tag (16 bytes)} with a sequence
 * number per direction. Nothing is executed from the network; the state is
 * only accepted after the identity check and inside an authenticated session.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <sys/stat.h>

#include "libretro.h"
#include "pt_sha256.h"
#include "pt_wire.h"
#include "pt_linkinfo.h"
#include "pt_muos_link.h"
#include "ptlock_cfg.h"

#define PTL_VERSION "1.2.0"
#define PTL_PORT 56400
#define PTL_DELAY 2
#define PTL_HASH_EVERY 120
#define PTL_RING 256
#define PTL_MAX_MSG (32u << 20)
#define PTL_PAUSE_MS 1500        /* local retro_run not called that long while linked: menu -> end */
#define PTL_PEER_WAIT_MS 6000    /* no pad from the other console that long: connection lost */
#define PTL_MAX_OPTS 160

__attribute__((used)) const char ptl_core_id[] = "PixelTether-core " PTL_ID " " PTL_VERSION;

/* ---- frontend ---------------------------------------------------------- */
static retro_environment_t fe_env;
static retro_video_refresh_t fe_video;
static retro_audio_sample_t fe_sample;
static retro_audio_sample_batch_t fe_batch;
static retro_input_poll_t fe_poll;
static retro_input_state_t fe_input;
static bool fe_bitmasks, spanish;

/* ---- stock core -------------------------------------------------------- */
static struct {
  void *lib;
  char file[64];
  void (*set_environment)(retro_environment_t);
  void (*set_video_refresh)(retro_video_refresh_t);
  void (*set_audio_sample)(retro_audio_sample_t);
  void (*set_audio_sample_batch)(retro_audio_sample_batch_t);
  void (*set_input_poll)(retro_input_poll_t);
  void (*set_input_state)(retro_input_state_t);
  void (*init)(void);
  void (*deinit)(void);
  unsigned (*api_version)(void);
  void (*get_system_info)(struct retro_system_info *);
  void (*get_system_av_info)(struct retro_system_av_info *);
  void (*set_controller_port_device)(unsigned, unsigned);
  void (*reset)(void);
  void (*run)(void);
  size_t (*serialize_size)(void);
  bool (*serialize)(void *, size_t);
  bool (*unserialize)(const void *, size_t);
  void (*cheat_reset)(void);
  void (*cheat_set)(unsigned, bool, const char *);
  bool (*load_game)(const struct retro_game_info *);
  bool (*load_game_special)(unsigned, const struct retro_game_info *, size_t);
  void (*unload_game)(void);
  unsigned (*get_region)(void);
  void *(*get_memory_data)(unsigned);
  size_t (*get_memory_size)(unsigned);
  struct retro_system_info info;
  char ident[160];          /* "library_name library_version" */
} S;
static bool stock_tried, stock_inited, game_loaded;

/* ---- options seen / overridden ------------------------------------------ */
static struct { char k[64], v[128]; } opt_seen[PTL_MAX_OPTS], opt_over[PTL_MAX_OPTS];
static unsigned n_seen, n_over;
static bool opts_dirty;
static pthread_mutex_t opt_lock = PTHREAD_MUTEX_INITIALIZER;

/* ---- content ---------------------------------------------------------- */
static char rom_sha[65], bios_sha[65] = "-", rom_name[128], sysdir[1024];
static bool bios_missing;

/* ---- session ---------------------------------------------------------- */
enum { ST_IDLE, ST_WAIT, ST_SYNC, ST_RUN };
static volatile int st = ST_IDLE;
static bool is_host;
static uint32_t frame;
static uint16_t ring_own[PTL_RING], ring_peer[PTL_RING];
static uint32_t ring_own_f[PTL_RING], ring_peer_f[PTL_RING];
static uint16_t pad_port[2];
static uint64_t hash_own[8], hash_peer[8];
static uint32_t hash_own_f[8], hash_peer_f[8];
static unsigned hashes_ok;
static uint8_t *own_snap;               /* guest: its own game before the link */
static size_t own_snap_len;
/* Save memory as the frontend sees it: a buffer owned by this core, so a pointer the frontend keeps
   (RetroArch's autosave thread reads the pointer it got at load) never shows the host's save memory.
   Mirrors the stock core's save memory, except on the guest during a link, where it stays frozen at the
   guest's own. */
static uint8_t *sram_sh;
static size_t sram_sh_len;
static bool sram_pull;                  /* the frontend may have written it (.srm load): copy into the stock core */
static bool r2_prev;
static bool ff_failed, ff_held;
static long long last_run_ms;
static uint8_t last_frame[1024 * 1024 * 2];
static unsigned lf_w, lf_h; static size_t lf_pitch; static bool lf_have;

/* network (shared with the thread, under nl) */
static pthread_mutex_t nl = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t ncv = PTHREAD_COND_INITIALIZER;
static pthread_mutex_t sendl = PTHREAD_MUTEX_INITIALIZER;
static pthread_t nthread;
static bool nthread_up;
static volatile int nquit;
static int sock = -1;
static uint8_t key[32], sid[8];
static uint32_t tx_seq, rx_seq;
static bool net_ready;          /* authenticated + identity accepted */
static bool peer_ready;
static uint8_t *peer_state; static size_t peer_state_len;
static char *peer_opts; static size_t peer_opts_len; static bool have_opts;
static bool prep_shown;
static bool state_sent;
static int end_req;             /* 0 none, else message id; set by any thread */
static bool end_notify;         /* tell the other console */
static int wait_notice;         /* last waiting notice shown */

/* ---- messages ---------------------------------------------------------- */
enum { M_WAITING, M_WAIT_NOLINK, M_LINKED_P1, M_LINKED_P2, M_CANCELLED, M_END_R2, M_END_PEER, M_END_MENU,
       M_END_LOST, M_END_DIVERGED, M_END_FUNCTION, M_DIFF_GAME, M_DIFF_CORE, M_DIFF_SYSTEM, M_DIFF_BIOS,
       M_NO_BIOS, M_NO_STOCK, M_UNTRUSTED, M_PREPARING, M_NONE };

static const char *msg_text(int id)
{
  static const char *en[] = {
    "Waiting for the other console... press R2 on it too. R2 = cancel.",
    "No link yet: connect both consoles in PixelTether first. Waiting... R2 = cancel.",
    "Link connected: you are Player 1.", "Link connected: you are Player 2.",
    "Link cancelled.", "Link ended (R2). Normal play restored.",
    "The other console ended the link. Normal play restored.",
    "Link ended: the menu was opened. Normal play restored.",
    "Link lost: no data from the other console. Normal play restored.",
    "Link ended: the two consoles drifted apart (different emulation). Normal play restored.",
    "Link ended by reset / load state / cheat. Normal play restored.",
    "Cannot link: the consoles are running different games (or different ROM files). Use the exact same ROM on both.",
    "Cannot link: both consoles need the same emulator core and version.",
    "Cannot link: the other console is running another system or link core.",
    "Cannot link: the Neo Geo BIOS (neogeo.zip) differs between the consoles.",
    "Neo Geo needs neogeo.zip (the BIOS) in the BIOS folder or next to the game. PixelTether does not include it.",
    "This link core needs the stock emulator core installed in RetroArch (" PTL_STOCK_HINT ").",
    "Cannot link: the other console could not prove the session key. Reconnect in PixelTether.",
    "Preparing the link...", "" };
  static const char *es[] = {
    "Esperando a la otra consola... pulsa R2 también en ella. R2 = cancelar.",
    "Aún no hay enlace: conecta primero las dos consolas en PixelTether. Esperando... R2 = cancelar.",
    "Enlace conectado: eres el Jugador 1.", "Enlace conectado: eres el Jugador 2.",
    "Enlace cancelado.", "Enlace terminado (R2). Juego normal restaurado.",
    "La otra consola terminó el enlace. Juego normal restaurado.",
    "Enlace terminado: se abrió el menú. Juego normal restaurado.",
    "Enlace perdido: no llegan datos de la otra consola. Juego normal restaurado.",
    "Enlace terminado: las dos consolas se desincronizaron (emulación distinta). Juego normal restaurado.",
    "Enlace terminado por reinicio / cargar estado / truco. Juego normal restaurado.",
    "No se puede enlazar: las consolas tienen juegos distintos (o ROMs distintas). Usa exactamente la misma ROM en las dos.",
    "No se puede enlazar: las dos consolas necesitan el mismo core emulador y la misma versión.",
    "No se puede enlazar: la otra consola tiene otro sistema u otro core de enlace.",
    "No se puede enlazar: la BIOS de Neo Geo (neogeo.zip) es distinta en las dos consolas.",
    "Neo Geo necesita neogeo.zip (la BIOS) en la carpeta de BIOS o junto al juego. PixelTether no la incluye.",
    "Este core de enlace necesita el core emulador original instalado en RetroArch (" PTL_STOCK_HINT ").",
    "No se puede enlazar: la otra consola no pudo demostrar la clave de sesión. Vuelve a conectar en PixelTether.",
    "Preparando el enlace...", "" };
  return spanish ? es[id] : en[id];
}

static void show(int id, unsigned frames)
{
  pt_li_logf("notice: %s", msg_text(id));
  if (fe_env && id != M_NONE) {
    struct retro_message m = { msg_text(id), frames };
    fe_env(RETRO_ENVIRONMENT_SET_MESSAGE, &m);
  }
}

static void ff_set(bool fastforward, bool inhibit)
{
  if (ff_failed || !fe_env) return;
  struct retro_fastforwarding_override o = { 0.0f, fastforward, true, inhibit };
  if (!fe_env(RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE, &o))
    ff_failed = true;
}

static void log_hook(const char *line)
{
  (void)line;
}

/* ---- stock core loading ------------------------------------------------ */
static bool load_stock(void)
{
  static const char *cands[] = { PTL_STOCK_CANDIDATES, NULL };
  Dl_info self;
  char dir[1024], path[1200];
  if (stock_tried)
    return S.lib != NULL;
  stock_tried = true;
  snprintf(pt_li_name, sizeof(pt_li_name), "%s", PTL_ID);
  pt_li_hook = log_hook;
  const char *over = getenv("PTL_STOCK_DIR");     /* tests / Android filesDir */
  if (over && *over) {
    snprintf(dir, sizeof(dir), "%s", over);
  } else {
    if (!dladdr((void *)load_stock, &self) || !self.dli_fname)
      return false;
    snprintf(dir, sizeof(dir), "%s", self.dli_fname);
    char *sl = strrchr(dir, '/');
    if (sl) *sl = 0; else snprintf(dir, sizeof(dir), ".");
  }
  for (unsigned i = 0; cands[i] && !S.lib; i++) {
#ifdef __ANDROID__
    /* an APK only extracts lib*.so files into nativeLibraryDir: the stock core ships as lib<name>.so */
    snprintf(path, sizeof(path), "%s/lib%s", dir, cands[i]);
    S.lib = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (S.lib) { snprintf(S.file, sizeof(S.file), "lib%s", cands[i]); break; }
#endif
    snprintf(path, sizeof(path), "%s/%s", dir, cands[i]);
    S.lib = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (S.lib) snprintf(S.file, sizeof(S.file), "%s", cands[i]);
  }
  if (!S.lib) {
    pt_li_logf("stock core not found in %s (%s)", dir, PTL_STOCK_HINT);
    return false;
  }
#define R(f) if (!(*(void **)&S.f = dlsym(S.lib, "retro_" #f))) { pt_li_logf("stock core: missing retro_" #f); dlclose(S.lib); S.lib = NULL; return false; }
  R(set_environment) R(set_video_refresh) R(set_audio_sample) R(set_audio_sample_batch) R(set_input_poll)
  R(set_input_state) R(init) R(deinit) R(api_version) R(get_system_info) R(get_system_av_info)
  R(set_controller_port_device) R(reset) R(run) R(serialize_size) R(serialize) R(unserialize) R(cheat_reset)
  R(cheat_set) R(load_game) R(load_game_special) R(unload_game) R(get_region) R(get_memory_data) R(get_memory_size)
#undef R
  memset(&S.info, 0, sizeof(S.info));
  S.get_system_info(&S.info);
  snprintf(S.ident, sizeof(S.ident), "%s %s", S.info.library_name ? S.info.library_name : "?",
           S.info.library_version ? S.info.library_version : "?");
  pt_li_logf("stock core: %s (%s)", S.file, S.ident);
  return true;
}

/* ---- environment seen by the stock core -------------------------------- */
static bool stock_env(unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = (struct retro_variable *)data;
    bool ok = false;
    if (!v || !v->key) return false;
    pthread_mutex_lock(&opt_lock);
    for (unsigned i = 0; i < n_over; i++)
      if (!strcmp(opt_over[i].k, v->key)) { v->value = opt_over[i].v; ok = true; break; }
    pthread_mutex_unlock(&opt_lock);
    if (!ok)
      ok = fe_env && fe_env(cmd, data);
    if (ok && v->value) {
      pthread_mutex_lock(&opt_lock);
      unsigned i;
      for (i = 0; i < n_seen && strcmp(opt_seen[i].k, v->key); i++) ;
      if (i < PTL_MAX_OPTS && strlen(v->key) < 64 && strlen(v->value) < 128) {
        snprintf(opt_seen[i].k, 64, "%s", v->key);
        snprintf(opt_seen[i].v, 128, "%s", v->value);
        if (i == n_seen) n_seen++;
      }
      pthread_mutex_unlock(&opt_lock);
    }
    return ok;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE: {
    bool fe = false;
    if (fe_env) fe_env(cmd, &fe);
    pthread_mutex_lock(&opt_lock);
    *(bool *)data = fe || opts_dirty;
    opts_dirty = false;
    pthread_mutex_unlock(&opt_lock);
    return true;
  }
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
    return true;
  default:
    return fe_env && fe_env(cmd, data);
  }
}

/* ---- callbacks seen by the stock core ---------------------------------- */
static void stock_video(const void *data, unsigned w, unsigned h, size_t pitch)
{
  if (data && pitch * h <= sizeof(last_frame)) {
    memcpy(last_frame, data, pitch * h);
    lf_w = w; lf_h = h; lf_pitch = pitch; lf_have = true;
  }
  if (fe_video) fe_video(data, w, h, pitch);
}
static void stock_poll(void) {}
static uint16_t read_local_pad(void);
static int16_t stock_input(unsigned port, unsigned device, unsigned index, unsigned id)
{
  if (st != ST_RUN) {
    if (port == 0 && (device & RETRO_DEVICE_MASK) == RETRO_DEVICE_JOYPAD) {
      int16_t v = fe_input ? fe_input(port, device, index, id) : 0;
      if (id == RETRO_DEVICE_ID_JOYPAD_MASK)
        return (int16_t)(v & ~((1 << RETRO_DEVICE_ID_JOYPAD_R2) | (1 << RETRO_DEVICE_ID_JOYPAD_L2)));
      return (id == RETRO_DEVICE_ID_JOYPAD_R2 || id == RETRO_DEVICE_ID_JOYPAD_L2) ? 0 : v;
    }
    return fe_input ? fe_input(port, device, index, id) : 0;
  }
  if (port > 1 || (device & RETRO_DEVICE_MASK) != RETRO_DEVICE_JOYPAD)
    return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK)
    return (int16_t)pad_port[port];
  return id < 16 ? (pad_port[port] >> id) & 1 : 0;
}

static uint16_t read_local_pad(void)
{
  uint16_t m = 0;
  if (!fe_input) return 0;
  if (fe_bitmasks)
    m = (uint16_t)fe_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_MASK);
  else
    for (unsigned i = 0; i < 16; i++)
      if (fe_input(0, RETRO_DEVICE_JOYPAD, 0, i)) m |= (uint16_t)(1u << i);
  return m;
}

/* ---- authenticated messages ------------------------------------------- */
enum { T_IDENT = 1, T_REFUSE, T_OPTS, T_STATE, T_READY, T_INPUT, T_HASH, T_END };

static void hmac_msg(uint8_t dir, uint32_t seq, uint8_t type, const uint8_t *p, uint32_t len, uint8_t tag[16])
{
  uint8_t k[64], pad[64], inner[32], hdr[1 + 8 + 4 + 1 + 4], out[32];
  pt_sha256 s;
  memset(k, 0, sizeof(k));
  memcpy(k, key, 32);
  hdr[0] = dir; memcpy(hdr + 1, sid, 8);
  hdr[9] = seq >> 24; hdr[10] = seq >> 16; hdr[11] = seq >> 8; hdr[12] = seq;
  hdr[13] = type;
  hdr[14] = len >> 24; hdr[15] = len >> 16; hdr[16] = len >> 8; hdr[17] = len;
  for (int i = 0; i < 64; i++) pad[i] = k[i] ^ 0x36;
  pt_sha256_init(&s); pt_sha256_update(&s, pad, 64); pt_sha256_update(&s, "ptl1", 4);
  pt_sha256_update(&s, hdr, sizeof(hdr)); if (len) pt_sha256_update(&s, p, len); pt_sha256_final(&s, inner);
  for (int i = 0; i < 64; i++) pad[i] = k[i] ^ 0x5c;
  pt_sha256_init(&s); pt_sha256_update(&s, pad, 64); pt_sha256_update(&s, inner, 32); pt_sha256_final(&s, out);
  memcpy(tag, out, 16);
}

static bool write_all(int fd, const void *buf, size_t n)
{
  const uint8_t *p = (const uint8_t *)buf;
  while (n) {
    ssize_t k = send(fd, p, n, MSG_NOSIGNAL);
    if (k < 0 && errno == EINTR) continue;
    if (k <= 0) return false;
    p += k; n -= (size_t)k;
  }
  return true;
}

static bool read_all(int fd, void *buf, size_t n, int timeout_ms)
{
  uint8_t *p = (uint8_t *)buf;
  long long dl = pt_li_now_ms() + timeout_ms;
  while (n) {
    struct pollfd pf = { fd, POLLIN, 0 };
    int r = poll(&pf, 1, 100);
    if (nquit) return false;
    if (r < 0 && errno == EINTR) continue;
    if (r == 0) { if (timeout_ms >= 0 && pt_li_now_ms() > dl) return false; continue; }
    ssize_t k = recv(fd, p, n, 0);
    if (k < 0 && (errno == EINTR || errno == EAGAIN)) continue;
    if (k <= 0) return false;
    p += k; n -= (size_t)k;
  }
  return true;
}

static bool send_msg(uint8_t type, const void *p, uint32_t len)
{
  uint8_t hdr[5], tag[16];
  bool ok;
  pthread_mutex_lock(&sendl);
  if (sock < 0) { pthread_mutex_unlock(&sendl); return false; }
  hmac_msg(is_host ? 'H' : 'G', tx_seq++, type, (const uint8_t *)p, len, tag);
  hdr[0] = type; hdr[1] = len >> 24; hdr[2] = len >> 16; hdr[3] = len >> 8; hdr[4] = len;
  ok = write_all(sock, hdr, 5) && (!len || write_all(sock, p, len)) && write_all(sock, tag, 16);
  pthread_mutex_unlock(&sendl);
  return ok;
}

/* One message; payload malloc'd (caller frees). False: closed / bad. */
static bool recv_msg(uint8_t *type, uint8_t **p, uint32_t *len, int timeout_ms)
{
  uint8_t hdr[5], tag[16], want[16];
  *p = NULL;
  if (!read_all(sock, hdr, 5, timeout_ms)) return false;
  *type = hdr[0];
  *len = (uint32_t)hdr[1] << 24 | (uint32_t)hdr[2] << 16 | (uint32_t)hdr[3] << 8 | hdr[4];
  if (*len > PTL_MAX_MSG) { pt_li_logf("message too large (%u)", *len); return false; }
  if (*len && !(*p = (uint8_t *)malloc(*len))) return false;
  if ((*len && !read_all(sock, *p, *len, 20000)) || !read_all(sock, tag, 16, 5000)) { free(*p); *p = NULL; return false; }
  hmac_msg(is_host ? 'G' : 'H', rx_seq++, *type, *p, *len, want);
  if (!pt_ct_eq(tag, want, 16)) { pt_li_logf("message with a bad tag: dropped the link"); free(*p); *p = NULL; return false; }
  return true;
}

/* ---- link information -------------------------------------------------- */
struct linkinfo { bool ok, host; char local_ip[16], peer_ip[16]; };

static int read_link(struct linkinfo *li)
{
  static char doc[PT_LI_DOC];
  char role[16] = "", sidh[24] = "", keyh[72] = "", state[24] = "";
  memset(li, 0, sizeof(*li));
  int why = pt_li_get(doc, sizeof(doc));
  if (why == PT_LI_LINKED && pt_li_value(doc, "state", state, sizeof(state)) && !strcmp(state, "connected")) {
    pt_li_value(doc, "role", role, sizeof(role));
    pt_li_value(doc, "peer_ip", li->peer_ip, sizeof(li->peer_ip));
    pt_li_value(doc, "local_ip", li->local_ip, sizeof(li->local_ip));
    if (pt_li_value(doc, "session_id", sidh, sizeof(sidh)) && strlen(sidh) == 16 && pt_hex_decode(sidh, 16, sid) &&
        pt_li_value(doc, "session_key", keyh, sizeof(keyh)) && strlen(keyh) == 64 && pt_hex_decode(keyh, 64, key) &&
        (!strcmp(role, "host") || (!strcmp(role, "guest") && li->peer_ip[0]))) {
      li->host = !strcmp(role, "host");
      li->ok = true;
    }
    memset(keyh, 0, sizeof(keyh));
    memset(doc, 0, sizeof(doc));
    if (li->ok) return PT_LI_LINKED;
  }
  memset(doc, 0, sizeof(doc));
  pt_muos_link ml;
  if (pt_muos_get(&ml)) {
    li->host = ml.host != 0;
    snprintf(li->local_ip, 16, "%s", ml.local_ip);
    snprintf(li->peer_ip, 16, "%s", ml.peer_ip);
    memcpy(key, ml.key, 32); memcpy(sid, ml.id, 8);
    memset(&ml, 0, sizeof(ml));
    li->ok = true;
    return PT_LI_LINKED;
  }
  return why == PT_LI_LINKED ? PT_LI_NOT_LINKED : why;
}

/* ---- network thread ---------------------------------------------------- */
static void request_end(int msg, bool notify)
{
  pthread_mutex_lock(&nl);
  if (!end_req) { end_req = msg; end_notify = notify; }
  pthread_cond_broadcast(&ncv);
  pthread_mutex_unlock(&nl);
}

static void ident_text(char *out, size_t len)
{
  snprintf(out, len, "sys=%s\ncore=%s\nrom=%s\nbios=%s\nver=%s\ndelay=%d\n", PTL_ID, S.ident, rom_sha, bios_sha,
           PTL_VERSION, PTL_DELAY);
}

static int ident_line(const char *t, const char *k, char *out, size_t len)
{
  char pat[24];
  snprintf(pat, sizeof(pat), "%s=", k);
  const char *p = t;
  out[0] = 0;
  while (p && *p) {
    if (!strncmp(p, pat, strlen(pat))) {
      p += strlen(pat);
      size_t n = 0;
      while (*p && *p != '\n' && n + 1 < len) out[n++] = *p++;
      out[n] = 0;
      return 1;
    }
    p = strchr(p, '\n');
    if (p) p++;
  }
  return 0;
}

/* compare identities; M_NONE when they match */
static int ident_check(const char *peer)
{
  char v[200];
  if (!ident_line(peer, "sys", v, sizeof(v)) || strcmp(v, PTL_ID)) return M_DIFF_SYSTEM;
  if (!ident_line(peer, "core", v, sizeof(v)) || strcmp(v, S.ident)) return M_DIFF_CORE;
  if (!ident_line(peer, "rom", v, sizeof(v)) || strcmp(v, rom_sha)) return M_DIFF_GAME;
  if (!ident_line(peer, "bios", v, sizeof(v)) || strcmp(v, bios_sha)) return M_DIFF_BIOS;
  return M_NONE;
}

static int lfd = -1;             /* host: listening socket while waiting */
static int connect_peer(const struct linkinfo *li)
{
  int fd = -1;
  if (li->host) {
    if (lfd < 0) {
      struct sockaddr_in a;
      int one = 1;
      lfd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
      if (lfd < 0) return -1;
      setsockopt(lfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
      memset(&a, 0, sizeof(a));
      a.sin_family = AF_INET; a.sin_port = htons(PTL_PORT);
      if (!li->local_ip[0] || inet_pton(AF_INET, li->local_ip, &a.sin_addr) != 1) a.sin_addr.s_addr = htonl(INADDR_ANY);
      if (bind(lfd, (struct sockaddr *)&a, sizeof(a)) || listen(lfd, 2)) {
        pt_li_logf("listen on %s:%d failed: %s", li->local_ip, PTL_PORT, strerror(errno));
        close(lfd); lfd = -1; return -1;
      }
    }
    struct pollfd pf = { lfd, POLLIN, 0 };
    if (poll(&pf, 1, 300) <= 0) return -1;
    struct sockaddr_in pa; socklen_t pl = sizeof(pa);
    fd = accept4(lfd, (struct sockaddr *)&pa, &pl, SOCK_CLOEXEC);
    if (fd < 0) return -1;
    char ip[16]; inet_ntop(AF_INET, &pa.sin_addr, ip, sizeof(ip));
    if (li->peer_ip[0] && strcmp(ip, li->peer_ip)) { pt_li_logf("refused a connection from an address that is not the peer"); close(fd); return -1; }
    close(lfd); lfd = -1;          /* one session at a time */
  } else {
    struct sockaddr_in a;
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(PTL_PORT);
    if (inet_pton(AF_INET, li->peer_ip, &a.sin_addr) != 1) return -1;
    fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK);
    if (connect(fd, (struct sockaddr *)&a, sizeof(a)) && errno != EINPROGRESS) { close(fd); usleep(400000); return -1; }
    struct pollfd pf = { fd, POLLOUT, 0 };
    int err = 0; socklen_t el = sizeof(err);
    if (poll(&pf, 1, 1000) <= 0 || getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &el) || err) {
      close(fd); usleep(400000); return -1;
    }
    fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) & ~O_NONBLOCK);
  }
  int one = 1;
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  return fd;
}

/* pt7-style mutual proof of the session key, "PL" magic. 1 ok, 0 retry, -1 refused for good. */
static int handshake(int fd)
{
  uint8_t hello[28], peer[28], nonce[16], pnonce[16], auth[33], pauth[33], want[32];
  int r = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
  if (r < 0 || read(r, nonce, 16) != 16) { if (r >= 0) close(r); return 0; }
  close(r);
  hello[0] = 'P'; hello[1] = 'L'; hello[2] = 1; hello[3] = is_host ? 'H' : 'G';
  memcpy(hello + 4, nonce, 16); memcpy(hello + 20, sid, 8);
  if (!write_all(fd, hello, 28) || !read_all(fd, peer, 28, 3000)) return 0;
  if (peer[0] == 'P' && peer[1] == 'T') { pt_li_logf("the other console runs the Game Boy link core"); return -2; }
  if (peer[0] != 'P' || peer[1] != 'L' || peer[2] != 1 || peer[3] != (is_host ? 'G' : 'H') || !pt_ct_eq(peer + 20, sid, 8)) {
    pt_li_logf("handshake: unexpected hello (other version, role or session)");
    return 0;
  }
  memcpy(pnonce, peer + 4, 16);
  auth[0] = 'A';
  pt_auth_tag(key, is_host ? 'H' : 'G', nonce, pnonce, sid, auth + 1);
  if (!write_all(fd, auth, 33) || !read_all(fd, pauth, 33, 3000)) return 0;
  pt_auth_tag(key, is_host ? 'G' : 'H', pnonce, nonce, sid, want);
  if (pauth[0] != 'A' || !pt_ct_eq(pauth + 1, want, 32)) { pt_li_logf("handshake: the other console did not prove the key"); return -1; }
  return 1;
}

static void *net_main(void *arg)
{
  (void)arg;
  struct linkinfo li;
  int notice = -1;
  while (!nquit) {
    int why = read_link(&li);
    if (!li.ok) {
      if (notice != M_WAIT_NOLINK) {
        notice = M_WAIT_NOLINK; wait_notice = M_WAIT_NOLINK;
        pt_li_logf("waiting: link source %s", pt_li_reason_name(why));
      }
      for (int i = 0; i < 10 && !nquit; i++) usleep(100000);
      continue;
    }
    if (notice != M_WAITING) { notice = M_WAITING; wait_notice = M_WAITING; }
    is_host = li.host;
    int fd = connect_peer(&li);
    if (fd < 0) continue;
    pthread_mutex_lock(&sendl); sock = fd; tx_seq = rx_seq = 0; pthread_mutex_unlock(&sendl);
    int h = handshake(fd);
    if (h <= 0) {
      pthread_mutex_lock(&sendl); close(fd); sock = -1; pthread_mutex_unlock(&sendl);
      if (h == -1) { request_end(M_UNTRUSTED, false); break; }
      if (h == -2) { request_end(M_DIFF_SYSTEM, false); break; }
      usleep(300000);
      continue;
    }
    pt_li_logf("authenticated, this console is the %s (Player %d)", is_host ? "host" : "guest", is_host ? 1 : 2);
    char id[512], *pid = NULL;
    ident_text(id, sizeof(id));
    uint8_t t; uint8_t *p; uint32_t n;
    if (!send_msg(T_IDENT, id, (uint32_t)strlen(id)) || !recv_msg(&t, &p, &n, 5000) || t != T_IDENT) {
      free(p);
      pthread_mutex_lock(&sendl); close(fd); sock = -1; pthread_mutex_unlock(&sendl);
      continue;
    }
    pid = (char *)calloc(1, n + 1);
    if (pid) memcpy(pid, p, n);
    free(p);
    int bad = pid ? ident_check(pid) : M_DIFF_SYSTEM;
    pt_li_logf("identity: this console %s", id);
    if (pid) { for (char *c = pid; *c; c++) if (*c == '\n') *c = ' '; pt_li_logf("identity: other console %s", pid); }
    free(pid);
    if (bad != M_NONE) {
      uint8_t b = (uint8_t)bad;
      send_msg(T_REFUSE, &b, 1);
      usleep(200000);
      request_end(bad, false);
      break;
    }
    pthread_mutex_lock(&nl); net_ready = true; pthread_cond_broadcast(&ncv); pthread_mutex_unlock(&nl);
    /* receive loop */
    for (;;) {
      if (!recv_msg(&t, &p, &n, -1)) {
        if (!nquit) { pt_li_logf("connection closed"); request_end(M_END_LOST, false); }
        break;
      }
      pthread_mutex_lock(&nl);
      if (t == T_REFUSE && n == 1 && p[0] < M_NONE) {
        pthread_mutex_unlock(&nl);
        request_end(p[0], false);
        free(p);
        break;
      } else if (t == T_OPTS && !have_opts) {
        peer_opts = (char *)p; peer_opts_len = n; p = NULL; have_opts = true;
      } else if (t == T_STATE && !peer_state) {
        peer_state = p; peer_state_len = n; p = NULL;
      } else if (t == T_READY) {
        peer_ready = true;
      } else if (t == T_INPUT && n == 6) {
        uint32_t f = (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
        ring_peer[f % PTL_RING] = (uint16_t)(p[4] << 8 | p[5]);
        ring_peer_f[f % PTL_RING] = f + 1;   /* +1: 0 = empty */
      } else if (t == T_HASH && n == 12) {
        uint32_t f = (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
        uint64_t hv = 0;
        for (int i = 0; i < 8; i++) hv = hv << 8 | p[4 + i];
        unsigned slot = (f / PTL_HASH_EVERY) % 8;
        hash_peer[slot] = hv; hash_peer_f[slot] = f + 1;
      } else if (t == T_END) {
        pthread_mutex_unlock(&nl);
        request_end(M_END_PEER, false);
        free(p);
        break;
      }
      pthread_cond_broadcast(&ncv);
      pthread_mutex_unlock(&nl);
      free(p);
      if (nquit) break;
    }
    break;
  }
  return NULL;
}

static void net_stop(void)
{
  if (nthread_up) {
    nquit = 1;
    pthread_mutex_lock(&sendl);
    if (sock >= 0) shutdown(sock, SHUT_RDWR);
    pthread_mutex_unlock(&sendl);
    pthread_join(nthread, NULL);
    nthread_up = false;
  }
  pthread_mutex_lock(&sendl);
  if (sock >= 0) close(sock);
  sock = -1;
  pthread_mutex_unlock(&sendl);
  if (lfd >= 0) { close(lfd); lfd = -1; }
  memset(key, 0, sizeof(key));
  pthread_mutex_lock(&nl);
  free(peer_state); peer_state = NULL; peer_state_len = 0;
  free(peer_opts); peer_opts = NULL; peer_opts_len = 0; have_opts = false;
  net_ready = peer_ready = state_sent = prep_shown = false;
  pthread_mutex_unlock(&nl);
}

/* ---- session control (main thread) ------------------------------------- */
static void start_wait(void)
{
  if (bios_missing) { show(M_NO_BIOS, 300); return; }
  if (!game_loaded) return;
  net_stop();
  nquit = 0; end_req = 0; end_notify = false; wait_notice = -1;
  memset(ring_own_f, 0, sizeof(ring_own_f)); memset(ring_peer_f, 0, sizeof(ring_peer_f));
  memset(hash_own_f, 0, sizeof(hash_own_f)); memset(hash_peer_f, 0, sizeof(hash_peer_f));
  hashes_ok = 0;
  st = ST_WAIT;
  ff_held = false;
  ff_set(false, true);
  last_run_ms = pt_li_now_ms();
  if (pthread_create(&nthread, NULL, net_main, NULL) == 0) nthread_up = true;
  pt_li_logf("R2: waiting for the other console");
}

static void sram_setup(void)
{
  free(sram_sh); sram_sh = NULL; sram_sh_len = 0; sram_pull = false;
  size_t n = S.get_memory_size(RETRO_MEMORY_SAVE_RAM);
  void *p = S.get_memory_data(RETRO_MEMORY_SAVE_RAM);
  if (!n || !p || !(sram_sh = (uint8_t *)malloc(n))) return;
  memcpy(sram_sh, p, n);
  sram_sh_len = n;
  sram_pull = true;
}

static void sram_pull_now(void)
{
  if (!sram_pull) return;
  sram_pull = false;
  void *p = S.get_memory_data(RETRO_MEMORY_SAVE_RAM);
  if (sram_sh && p && S.get_memory_size(RETRO_MEMORY_SAVE_RAM) == sram_sh_len) memcpy(p, sram_sh, sram_sh_len);
}

static void sram_mirror(void)
{
  if (!sram_sh || sram_pull || own_snap) return;        /* frozen on the guest while linked */
  void *p = S.get_memory_data(RETRO_MEMORY_SAVE_RAM);
  if (p && S.get_memory_size(RETRO_MEMORY_SAVE_RAM) == sram_sh_len) memcpy(sram_sh, p, sram_sh_len);
}

/* Back to normal play. Guest: its own game comes back. */
static void end_session(int msg, bool notify)
{
  int was = st;
  if (notify && sock >= 0) { uint8_t b = (uint8_t)msg; send_msg(T_END, &b, 1); }
  net_stop();
  st = ST_IDLE;
  pthread_mutex_lock(&opt_lock);
  if (n_over) { n_over = 0; opts_dirty = true; }
  pthread_mutex_unlock(&opt_lock);
  if (own_snap) {
    bool ok = S.unserialize(own_snap, own_snap_len);
    pt_li_logf("own game restored (%s)", ok ? "ok" : "FAILED");
    free(own_snap); own_snap = NULL;
    sram_mirror();
  }
  if (was != ST_IDLE) {
    ff_held = false;
    ff_set(false, false);
    pt_li_logf("session end: %s (frames %u, hash checks %u)", msg_text(msg), frame, hashes_ok);
    show(msg, 300);
  }
}

static uint64_t state_hash(void)
{
  size_t n = S.serialize_size();
  static uint8_t *buf; static size_t cap;
  if (n > cap) { free(buf); buf = (uint8_t *)malloc(n); cap = buf ? n : 0; }
  if (!buf || !S.serialize(buf, n)) return 0;
  uint64_t h = 0xcbf29ce484222325ULL;
  for (size_t i = 0; i < n; i++) { h ^= buf[i]; h *= 0x100000001b3ULL; }
  return h;
}

static void dupe_frame(void)
{
  if (!fe_video) return;
  if (lf_have) fe_video(last_frame, lf_w, lf_h, lf_pitch);
}

/* Host: send the options and the state; guest: install them. */
static void sync_step(void)
{
  pthread_mutex_lock(&nl);
  bool ready = net_ready;
  pthread_mutex_unlock(&nl);
  if (!ready) return;
  if (st == ST_WAIT) {
    if (!prep_shown) { show(M_PREPARING, 120); prep_shown = true; }
    S.set_controller_port_device(0, RETRO_DEVICE_JOYPAD);
    S.set_controller_port_device(1, RETRO_DEVICE_JOYPAD);
    if (is_host) {
      char *o = (char *)malloc(PTL_MAX_OPTS * 200 + 1);
      size_t k = 0;
      if (!o) { request_end(M_END_LOST, true); return; }
      o[0] = 0;
      pthread_mutex_lock(&opt_lock);
      for (unsigned i = 0; i < n_seen; i++) k += (size_t)snprintf(o + k, 200, "%s=%s\n", opt_seen[i].k, opt_seen[i].v);
      pthread_mutex_unlock(&opt_lock);
      size_t n = S.serialize_size();
      uint8_t *s = (uint8_t *)malloc(n);
      bool ok = s && S.serialize(s, n);
      ok = ok && send_msg(T_OPTS, o, (uint32_t)k) && send_msg(T_STATE, s, (uint32_t)n);
      if (ok) ok = S.unserialize(s, n);        /* both restart from the very same state */
      free(o); free(s);
      if (!ok) { request_end(M_END_LOST, true); return; }
      pt_li_logf("sent options (%u) and state (%zu bytes)", n_seen, n);
      send_msg(T_READY, NULL, 0);
      st = ST_SYNC;
    } else {
      pthread_mutex_lock(&nl);
      bool have = peer_state && have_opts;
      pthread_mutex_unlock(&nl);
      if (!have) return;
      /* keep this console's own game */
      own_snap_len = S.serialize_size();
      own_snap = (uint8_t *)malloc(own_snap_len);
      if (!own_snap || !S.serialize(own_snap, own_snap_len)) { free(own_snap); own_snap = NULL; request_end(M_END_LOST, true); return; }
      pthread_mutex_lock(&nl);
      pthread_mutex_lock(&opt_lock);
      n_over = 0;
      char *line = peer_opts, *end = peer_opts ? peer_opts + peer_opts_len : NULL;
      while (line < end && n_over < PTL_MAX_OPTS) {
        char *nlp = (char *)memchr(line, '\n', (size_t)(end - line));
        if (!nlp) break;
        char *eq = (char *)memchr(line, '=', (size_t)(nlp - line));
        if (eq && eq - line < 64 && nlp - eq - 1 < 128) {
          snprintf(opt_over[n_over].k, 64, "%.*s", (int)(eq - line), line);
          snprintf(opt_over[n_over].v, 128, "%.*s", (int)(nlp - eq - 1), eq + 1);
          n_over++;
        }
        line = nlp + 1;
      }
      opts_dirty = true;
      pthread_mutex_unlock(&opt_lock);
      bool ok = S.unserialize(peer_state, peer_state_len);
      pthread_mutex_unlock(&nl);
      pt_li_logf("installed the host's options (%u) and state (%s)", n_over, ok ? "ok" : "FAILED");
      if (!ok) { request_end(M_DIFF_CORE, true); return; }
      send_msg(T_READY, NULL, 0);
      st = ST_SYNC;
    }
  }
  if (st == ST_SYNC) {
    pthread_mutex_lock(&nl);
    bool pr = peer_ready;
    pthread_mutex_unlock(&nl);
    if (!pr) return;
    frame = 0;
    for (uint32_t f = 0; f < PTL_DELAY; f++) {
      ring_own[f] = 0; ring_own_f[f] = f + 1;
      pthread_mutex_lock(&nl); ring_peer[f] = 0; ring_peer_f[f] = f + 1; pthread_mutex_unlock(&nl);
    }
    st = ST_RUN;
    show(is_host ? M_LINKED_P1 : M_LINKED_P2, 240);
    pt_li_logf("linked: lockstep, %d frames input delay", PTL_DELAY);
  }
}

/* Linked frame: exchange pads, wait for the other console's, run, check hashes. */
static void run_linked(uint16_t local)
{
  uint32_t ff = frame + PTL_DELAY;
  uint8_t m[6] = { ff >> 24, ff >> 16, ff >> 8, ff, local >> 8, local };
  ring_own[ff % PTL_RING] = local; ring_own_f[ff % PTL_RING] = ff + 1;
  if (!send_msg(T_INPUT, m, 6)) { request_end(M_END_LOST, false); return; }
  long long t0 = pt_li_now_ms();
  uint16_t peer;
  pthread_mutex_lock(&nl);
  while (ring_peer_f[frame % PTL_RING] != frame + 1 && !end_req) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_nsec += 20 * 1000000; if (ts.tv_nsec >= 1000000000) { ts.tv_sec++; ts.tv_nsec -= 1000000000; }
    pthread_cond_timedwait(&ncv, &nl, &ts);
    last_run_ms = pt_li_now_ms();     /* waiting for the other console is not a paused frontend */
    if (pt_li_now_ms() - t0 > PTL_PEER_WAIT_MS) { pthread_mutex_unlock(&nl); request_end(M_END_LOST, true); return; }
  }
  if (end_req) { pthread_mutex_unlock(&nl); return; }
  peer = ring_peer[frame % PTL_RING];
  pthread_mutex_unlock(&nl);
  uint16_t own = ring_own[frame % PTL_RING];
  pad_port[0] = is_host ? own : peer;
  pad_port[1] = is_host ? peer : own;
  S.run();
  frame++;
  if (frame % PTL_HASH_EVERY == 0) {
    uint64_t h = state_hash();
    unsigned slot = (frame / PTL_HASH_EVERY) % 8;
    hash_own[slot] = h; hash_own_f[slot] = frame + 1;
    uint8_t hm[12] = { frame >> 24, frame >> 16, frame >> 8, frame };
    for (int i = 0; i < 8; i++) hm[4 + i] = (uint8_t)(h >> (56 - 8 * i));
    send_msg(T_HASH, hm, 12);
  }
  /* compare every pair we have */
  pthread_mutex_lock(&nl);
  for (unsigned s = 0; s < 8; s++) {
    if (hash_own_f[s] && hash_own_f[s] == hash_peer_f[s]) {
      if (hash_own[s] != hash_peer[s]) {
        pt_li_logf("divergence at frame %u: %016llx vs %016llx", hash_own_f[s] - 1,
                   (unsigned long long)hash_own[s], (unsigned long long)hash_peer[s]);
        pthread_mutex_unlock(&nl);
        request_end(M_END_DIVERGED, true);
        return;
      }
      hashes_ok++;
      hash_own_f[s] = hash_peer_f[s] = 0;
    }
  }
  pthread_mutex_unlock(&nl);
}

/* ---- menu watcher: the frontend stopped calling retro_run while linked ---- */
static pthread_t wthread;
static volatile int wquit;
static void *watch_main(void *a)
{
  (void)a;
  while (!wquit) {
    usleep(100000);
    if ((st == ST_RUN || st == ST_SYNC) && pt_li_now_ms() - last_run_ms > PTL_PAUSE_MS) {
      /* told to the other console now; this side ends at its next frame */
      if (sock >= 0 && !end_req) { uint8_t b = M_END_MENU; send_msg(T_END, &b, 1); }
      request_end(M_END_MENU, false);
    }
  }
  return NULL;
}

/* ---- libretro API ------------------------------------------------------ */
RETRO_API void retro_set_environment(retro_environment_t cb)
{
  fe_env = cb;
  if (load_stock()) S.set_environment(stock_env);
}
RETRO_API void retro_set_video_refresh(retro_video_refresh_t cb) { fe_video = cb; if (load_stock()) S.set_video_refresh(stock_video); }
RETRO_API void retro_set_audio_sample(retro_audio_sample_t cb) { fe_sample = cb; if (load_stock()) S.set_audio_sample(cb); }
RETRO_API void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { fe_batch = cb; if (load_stock()) S.set_audio_sample_batch(cb); }
RETRO_API void retro_set_input_poll(retro_input_poll_t cb) { fe_poll = cb; if (load_stock()) S.set_input_poll(stock_poll); }
RETRO_API void retro_set_input_state(retro_input_state_t cb) { fe_input = cb; if (load_stock()) S.set_input_state(stock_input); }

RETRO_API void retro_init(void)
{
  r2_prev = false;
  ff_failed = false;
  ff_held = false;
  if (fe_env) {
    unsigned lang = RETRO_LANGUAGE_ENGLISH;
    if (fe_env(RETRO_ENVIRONMENT_GET_LANGUAGE, &lang)) spanish = lang == RETRO_LANGUAGE_SPANISH;
    fe_bitmasks = fe_env(RETRO_ENVIRONMENT_GET_INPUT_BITMASKS, NULL);
  }
  if (load_stock() && !stock_inited) { S.init(); stock_inited = true; }
  wquit = 0;
  pthread_create(&wthread, NULL, watch_main, NULL);
}

RETRO_API void retro_deinit(void)
{
  wquit = 1;
  pthread_join(wthread, NULL);
  net_stop();
  if (stock_inited) { S.deinit(); stock_inited = false; }
}

RETRO_API unsigned retro_api_version(void) { return RETRO_API_VERSION; }

RETRO_API void retro_get_system_info(struct retro_system_info *info)
{
  static char name[96], ver[96];
  memset(info, 0, sizeof(*info));
  snprintf(name, sizeof(name), "PixelTether Link (%s)", PTL_NAME);
  if (load_stock()) {
    *info = S.info;
    snprintf(ver, sizeof(ver), "%s (%s)", PTL_VERSION, S.ident);
  } else {
    info->valid_extensions = PTL_EXTENSIONS;
    info->need_fullpath = true;
    snprintf(ver, sizeof(ver), "%s", PTL_VERSION);
  }
  info->library_name = name;
  info->library_version = ver;
}

RETRO_API void retro_get_system_av_info(struct retro_system_av_info *info)
{
  if (S.lib) S.get_system_av_info(info); else memset(info, 0, sizeof(*info));
}

RETRO_API void retro_set_controller_port_device(unsigned port, unsigned device)
{
  if (S.lib && st == ST_IDLE) S.set_controller_port_device(port, device);
}

/* game-altering functions: end the link on both consoles, then run */
static void end_for_function(void)
{
  if (st != ST_IDLE) end_session(M_END_FUNCTION, true);
}

RETRO_API void retro_reset(void) { end_for_function(); if (S.lib) { sram_pull_now(); S.reset(); sram_mirror(); } }

static void sha_file(const char *path, char out[65])
{
  pt_sha256 s; uint8_t d[32], buf[65536];
  int fd = path ? open(path, O_RDONLY | O_CLOEXEC) : -1;
  out[0] = 0;
  if (fd < 0) return;
  pt_sha256_init(&s);
  ssize_t k;
  while ((k = read(fd, buf, sizeof(buf))) > 0) pt_sha256_update(&s, buf, (size_t)k);
  close(fd);
  pt_sha256_final(&s, d);
  pt_hex(d, 32, out);
}

static void find_bios(const char *rom_path)
{
#ifdef PTL_BIOS_FILE
  char p[1200];
  const char *dirs[3] = { sysdir, NULL, NULL };
  char sub[1100], romdir[1024];
  snprintf(sub, sizeof(sub), "%s/fbneo", sysdir);
  dirs[1] = sub;
  if (rom_path && strrchr(rom_path, '/')) {
    snprintf(romdir, sizeof(romdir), "%.*s", (int)(strrchr(rom_path, '/') - rom_path), rom_path);
    dirs[2] = romdir;
  }
  bios_missing = true;
  for (int i = 0; i < 3; i++) {
    struct stat stt;
    if (!dirs[i] || !dirs[i][0]) continue;
    snprintf(p, sizeof(p), "%s/%s", dirs[i], PTL_BIOS_FILE);
    if (!stat(p, &stt) && S_ISREG(stt.st_mode)) {
      sha_file(p, bios_sha);
      bios_missing = !bios_sha[0];
      if (!bios_missing) { pt_li_logf("BIOS %s found (sha256 %.16s...)", PTL_BIOS_FILE, bios_sha); break; }
    }
  }
  if (bios_missing) { snprintf(bios_sha, sizeof(bios_sha), "-"); pt_li_logf("BIOS %s not found", PTL_BIOS_FILE); }
#else
  (void)rom_path;
#endif
}

RETRO_API bool retro_load_game(const struct retro_game_info *game)
{
  const char *sd = NULL;
  if (!load_stock()) { show(M_NO_STOCK, 600); return false; }
  pt_li_set_rom(game ? game->path : NULL);
  pt_li_logf("PixelTether link core %s %s, stock %s (%s)", PTL_ID, PTL_VERSION, S.file, S.ident);
  if (fe_env && fe_env(RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY, &sd) && sd) snprintf(sysdir, sizeof(sysdir), "%s", sd);
  rom_sha[0] = 0;
  if (game && game->data && game->size) {
    pt_sha256 s; uint8_t d[32];
    pt_sha256_init(&s); pt_sha256_update(&s, game->data, game->size); pt_sha256_final(&s, d);
    pt_hex(d, 32, rom_sha);
  } else if (game) {
    sha_file(game->path, rom_sha);
  }
  if (game && game->path) {
    const char *b = strrchr(game->path, '/');
    snprintf(rom_name, sizeof(rom_name), "%s", b ? b + 1 : game->path);
  }
  pt_li_logf("game %s sha256 %s", rom_name, rom_sha);
  find_bios(game ? game->path : NULL);
  if (bios_missing) show(M_NO_BIOS, 600);
  game_loaded = S.load_game(game);
  if (game_loaded) sram_setup();
  return game_loaded;
}

RETRO_API bool retro_load_game_special(unsigned type, const struct retro_game_info *info, size_t num)
{
  if (!load_stock()) return false;
  game_loaded = S.load_game_special(type, info, num);
  if (game_loaded) sram_setup();
  return game_loaded;
}

RETRO_API void retro_unload_game(void)
{
  if (st != ST_IDLE) end_session(M_END_FUNCTION, true);
  if (ff_held) { ff_held = false; ff_set(false, false); }
  game_loaded = false;
  if (S.lib) S.unload_game();
  free(sram_sh); sram_sh = NULL; sram_sh_len = 0; sram_pull = false;
}

RETRO_API unsigned retro_get_region(void) { return S.lib ? S.get_region() : RETRO_REGION_NTSC; }

RETRO_API void *retro_get_memory_data(unsigned id)
{
  if (!S.lib) return NULL;
  /* always this core's own buffer: on the guest it keeps its own save memory during a link */
  if (id == RETRO_MEMORY_SAVE_RAM && sram_sh) return sram_sh;
  return S.get_memory_data(id);
}
RETRO_API size_t retro_get_memory_size(unsigned id)
{
  if (!S.lib) return 0;
  if (id == RETRO_MEMORY_SAVE_RAM && sram_sh) return sram_sh_len;
  return S.get_memory_size(id);
}

RETRO_API size_t retro_serialize_size(void) { return S.lib ? S.serialize_size() : 0; }
RETRO_API bool retro_serialize(void *data, size_t size)
{
  if (!S.lib) return false;
  sram_pull_now();
  return S.serialize(data, size);
}
RETRO_API bool retro_unserialize(const void *data, size_t size)
{
  end_for_function();
  if (!S.lib) return false;
  sram_pull_now();
  bool ok = S.unserialize(data, size);
  sram_mirror();
  return ok;
}
RETRO_API void retro_cheat_reset(void) { end_for_function(); if (S.lib) S.cheat_reset(); }
RETRO_API void retro_cheat_set(unsigned index, bool enabled, const char *code)
{
  end_for_function();
  if (S.lib) S.cheat_set(index, enabled, code);
}

RETRO_API void retro_run(void)
{
  if (!S.lib) return;
  sram_pull_now();
  last_run_ms = pt_li_now_ms();
  if (fe_poll) fe_poll();
  uint16_t pad = read_local_pad();
  bool r2 = (pad >> RETRO_DEVICE_ID_JOYPAD_R2) & 1;
  bool l2 = (pad >> RETRO_DEVICE_ID_JOYPAD_L2) & 1;
  pad &= (uint16_t)~((1u << RETRO_DEVICE_ID_JOYPAD_R2) | (1u << RETRO_DEVICE_ID_JOYPAD_L2));
  bool press = r2 && !r2_prev;
  r2_prev = r2;

  if (end_req) {
    int m = end_req; bool notify = end_notify;
    end_session(m, notify);
  }
  if (press) {
    if (st == ST_IDLE) start_wait();
    else if (st == ST_WAIT && !net_ready) { end_session(M_CANCELLED, false); }
    else { end_session(M_END_R2, true); }
  }
  if (st == ST_IDLE && l2 != ff_held) {
    ff_held = l2;
    ff_set(l2, false);
  }
  if (st == ST_WAIT || st == ST_SYNC) {
    if (st == ST_WAIT && wait_notice >= 0) { show(wait_notice, 600); wait_notice = -1; }
    sync_step();
    if (st != ST_RUN) { dupe_frame(); sram_mirror(); return; }
  }
  if (st == ST_RUN) {
    run_linked(pad);
    if (end_req) { int m = end_req; bool notify = end_notify; end_session(m, notify); }
    sram_mirror();
    return;
  }
  S.run();
  sram_mirror();
}

/* tests / diagnostics: "state=<n> frame=<f> hashes=<k> host=<0|1>" */
RETRO_API void ptl_status(char *out, size_t len)
{
  snprintf(out, len, "state=%d frame=%u hashes=%u host=%d", st, frame, hashes_ok, is_host ? 1 : 0);
}
