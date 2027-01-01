/* PixelTether lockstep link core (NES / SNES / Neo Geo / PS1 / N64), GPL-2.0-or-later.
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
#define _FILE_OFFSET_BITS 64
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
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
#include <strings.h>
#include <time.h>
#include <unistd.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <sys/stat.h>

#include "libretro.h"
#include "pt_sha256.h"
#include "pt_policy.h"
#include "pt_wire.h"
#include "pt_linkinfo.h"
#include "pt_muos_link.h"
#include "ptlock_cfg.h"
#include "pth_client.h"
#include "pth_crypto.h"
#include "pth_proto.h"

#define PTL_VERSION "1.6.4"
#define PTL_PORT 56400
#define PTL_DELAY 2
#define PTL_HASH_EVERY 120
#define PTL_RING 256
#define PTL_MAX_MSG (32u << 20)
#define PTL_PAUSE_MS 1500        /* local retro_run not called that long while linked: menu -> end */
#define PTL_PEER_WAIT_MS 6000    /* no pad from the other console that long: connection lost */
#define PTL_ROOM_WAIT_MS 8       /* max wait inside retro_run for merged room pads before duping last frame */
#define PTL_MAX_OPTS 160

/* One player's pad as it travels (peer T_INPUT, room PTH_LS_INPUT): 2 bytes everywhere, except N64 (6 bytes: the N64 button
 * word, then the left analog stick x and y as big-endian s16). The N64 button word is the console's own (A B Z START and the
 * d-pad, L R, the four C buttons), already translated from the local libretro pad: each player's own mapping options apply on
 * his side, and the stock core sees the same translated word on every device. */
#ifdef PTL_SYS_N64
typedef uint64_t ptl_pad_t;                 /* word | (u16)stick x << 16 | (u16)stick y << 32 */
#define PTL_PAD_BYTES 6
#else
typedef uint16_t ptl_pad_t;
#define PTL_PAD_BYTES 2
#endif
/* L2/R2 are game buttons on a PS1 and an N64 pad (L/R/Z too): the link key is R3 and there is no L2 fast forward. */
#if defined(PTL_SYS_PSX) || defined(PTL_SYS_N64)
#define PTL_LINK_R3 1
#define PTL_HAS_DRC 1                       /* the dynarec / emulation settings go into the identity */
#endif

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
struct opt_kv { char k[64], v[128]; };
static struct opt_kv opt_seen[PTL_MAX_OPTS], opt_over[PTL_MAX_OPTS];
static unsigned n_seen, n_over;
static bool opts_dirty;
static pthread_mutex_t opt_lock = PTHREAD_MUTEX_INITIALIZER;

#ifdef PTL_HAS_DRC
static bool get_frontend_opt(const char *key, char *out, size_t cap)
{
  out[0] = 0;
  if (fe_env) {
    struct retro_variable v = { key, NULL };
    if (fe_env(RETRO_ENVIRONMENT_GET_VARIABLE, &v) && v.value && v.value[0]) {
      snprintf(out, cap, "%s", v.value);
      return true;
    }
  }
  pthread_mutex_lock(&opt_lock);
  for (unsigned i = 0; i < n_seen; i++) {
    if (!strcmp(opt_seen[i].k, key) && opt_seen[i].v[0]) {
      snprintf(out, cap, "%s", opt_seen[i].v);
      pthread_mutex_unlock(&opt_lock);
      return true;
    }
  }
  pthread_mutex_unlock(&opt_lock);
  return false;
}
#endif

/* ---- content ---------------------------------------------------------- */
static char rom_sha[65], bios_sha[65] = "-", rom_name[128], sysdir[1024];
static uint8_t rom_sha_raw[32], bios_sha_raw[32];
static bool bios_missing;
static void find_bios(const char *rom_path);
static void sha_buf(const void *p, size_t n, char out[65], uint8_t raw[32]);

/* ---- session ---------------------------------------------------------- */
enum { ST_IDLE, ST_WAIT, ST_SYNC, ST_RUN };
enum { MODE_PEER = 0, MODE_ROOM = 1 };
static volatile int st = ST_IDLE;
static volatile int mode = MODE_PEER;
static bool is_host;
static bool ff_muted;               /* a frame fast forward leaves out: no picture, no sound, but the pad as it is */
static bool av_muted;            /* suppress video/audio/input during the 1-frame options-apply step */
static uint32_t frame;
static ptl_pad_t ring_own[PTL_RING], ring_peer[PTL_RING];
static uint32_t ring_own_f[PTL_RING], ring_peer_f[PTL_RING];
static ptl_pad_t pad_port[4];
static uint64_t hash_own[8], hash_peer[8];
static uint32_t hash_own_f[8], hash_peer_f[8];
static unsigned hashes_ok;
static uint8_t *own_snap;               /* guest: its own game before the link */
static size_t own_snap_len;
static uint8_t *pre_snap;               /* this console's own game when the link was asked for: what a save state gets while linked */
static size_t pre_snap_len;
static double pace_due, pace_fps;

/* cheats the frontend has set: off while linked, and back after it */
#define PTL_CHEATS 512
static struct { char *code; bool on; } cheats[PTL_CHEATS];
static bool cheats_set;
static void cheats_apply(bool on)
{
  if (!S.lib || !cheats_set) return;
  S.cheat_reset();
  for (unsigned i = 0; on && i < PTL_CHEATS; i++)
    if (cheats[i].code) S.cheat_set(i, cheats[i].on, cheats[i].code);
}
static void pre_snap_drop(void) { free(pre_snap); pre_snap = NULL; pre_snap_len = 0; }
/* Save memory as the frontend sees it: a buffer owned by this core, so a pointer the frontend keeps
   (RetroArch's autosave thread reads the pointer it got at load) never shows the host's save memory.
   Mirrors the stock core's save memory, except on the guest during a link, where it stays frozen at the
   guest's own. */
static uint8_t *sram_sh;
static size_t sram_sh_len;
static bool sram_pull;                  /* the frontend may have written it (.srm load): copy into the stock core */
static bool r2_prev;
static bool ff_failed, ff_held;      /* ff_failed: the frontend has no fast forward to ask for (muOS's Pickles) */
static long long last_run_ms;
static pthread_mutex_t runl = PTHREAD_MUTEX_INITIALIZER;
static long long get_last_run_ms(void)
{
  pthread_mutex_lock(&runl);
  long long v = last_run_ms;
  pthread_mutex_unlock(&runl);
  return v;
}
static void set_last_run_ms(long long v)
{
  pthread_mutex_lock(&runl);
  last_run_ms = v;
  pthread_mutex_unlock(&runl);
}
static uint8_t last_frame[1024 * 1024 * 2];
static unsigned lf_w, lf_h; static size_t lf_pitch; static bool lf_have;
static bool lf_hw;   /* the last frame lives in the GPU (hardware rendering): it is never copied, a dupe is video_refresh(NULL) */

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
static struct pt_li_phone_info handoff_info;
static bool handoff_room;       /* net_main saw peer_kind=="android_host" while waiting -> switch to room mode */

/* phone-room lockstep state (main thread; rooml guards teardown from watch_main on menu pause) */
static pthread_mutex_t rooml = PTHREAD_MUTEX_INITIALIZER;
static struct {
  struct pth_client *cl;
  unsigned players, slot, delay, hash_every, pad_bytes, active_mask;
  bool started;
  bool pend_rs_req;
  uint32_t pend_rs_frame;
  int last_phase;
  int end_msg;
  unsigned msg_tick;
  unsigned stalls;
  unsigned resyncs;
} rm;

/* ---- messages ---------------------------------------------------------- */
/* Keep M_WAITING..M_NONE indices unchanged: peer mode sends them on the wire in T_REFUSE / T_END. */
enum { M_WAITING = 0, M_WAIT_NOLINK, M_LINKED_P1, M_LINKED_P2, M_CANCELLED, M_END_R2, M_END_PEER, M_END_MENU,
       M_END_LOST, M_END_DIVERGED, M_END_FUNCTION, M_DIFF_GAME, M_DIFF_CORE, M_DIFF_SYSTEM, M_DIFF_BIOS,
       M_NO_BIOS, M_NO_STOCK, M_UNTRUSTED, M_PREPARING, M_NONE,
       /* room-mode & extended messages (appended after M_NONE so existing peer wire IDs stay stable) */
       M_LINKED_P3, M_LINKED_P4, M_ROOM_WAIT, M_ROOM_FULL, M_ROOM_SYSTEM, M_ROOM_STARTED, M_ROOM_DECLINED,
       M_ROOM_REFUSED, M_ROOM_END, M_DIFF_DRC, M_BLOCKED, M_MSG_COUNT };

#ifdef PTL_LINK_R3
#define PTL_LINK_KEY "R3"
#define PTL_LINK_KEY_ES "R3"
#else
#define PTL_LINK_KEY "R2"
#define PTL_LINK_KEY_ES "R2"
#endif

#ifdef PTL_SYS_N64
#ifdef PTL_SYS_N64VK
#define PTL_MSG_DRC_EN "Cannot link: the N64 emulation settings or the GPU differ. Same N64 core options on both; if the consoles differ, Picture or Speed: Fast on both. Then reload the game"
#define PTL_MSG_DRC_ES "No se puede enlazar: ajustes de N64 o GPU distintos. Mismas opciones del core en las dos; si las consolas son distintas, Picture or Speed: Fast en ambas. Luego recarga el juego"
#else
#define PTL_MSG_DRC_EN "Cannot link: the N64 emulation settings differ (kind of device, dynarec / CPU core, RDP and RSP plugins, framebuffer options). Both devices need the same kind and the same N64 core options (change them, then reload the game)."
#define PTL_MSG_DRC_ES "No se puede enlazar: la configuración de emulación N64 es distinta (tipo de dispositivo, dynarec / núcleo de CPU, plugins RDP y RSP, opciones de framebuffer). Los dos dispositivos necesitan el mismo tipo y las mismas opciones del core N64 (cámbialas y vuelve a cargar el juego)."
#endif
#else
#define PTL_MSG_DRC_EN "Cannot link: a 32-bit and a 64-bit device cannot play PS1 together: use the same kind of device."
#define PTL_MSG_DRC_ES "No se puede enlazar: un dispositivo de 32 bits y uno de 64 bits no pueden jugar PS1 juntos: usa el mismo tipo de dispositivo."
#endif

static const char *msg_text(int id)
{
  static const char *en[] = {
    "Waiting for the other console... press " PTL_LINK_KEY " on it too. " PTL_LINK_KEY " = cancel.",
    "No link yet: connect both consoles in PixelTether first. Waiting... " PTL_LINK_KEY " = cancel.",
    "Link connected: you are Player 1.", "Link connected: you are Player 2.",
    "Link cancelled.", "Link ended (" PTL_LINK_KEY "). Normal play restored.",
    "The other console ended the link. Normal play restored.",
    "Link ended: the menu was opened. Normal play restored.",
    "Link lost: no data from the other console. Normal play restored.",
    "Link ended: the two consoles drifted apart (different emulation). Normal play restored.",
    "Link ended by reset / load state / cheat. Normal play restored.",
    "Cannot link: the consoles are running different games (or different ROM files). Use the exact same ROM on both.",
    "Cannot link: both consoles need the same emulator core and version.",
    "Cannot link: the other console is running another system or link core.",
#ifdef PTL_SYS_PSX
    "Cannot link: the PlayStation BIOS differs between the devices (use the same BIOS file on both, or none on both).",
#elif defined(PTL_SYS_N64)
    "Cannot link: the N64 devices do not share the same files.",
#else
    "Cannot link: the Neo Geo BIOS (neogeo.zip) differs between the consoles.",
#endif
    "Neo Geo needs neogeo.zip (the BIOS) in the BIOS folder or next to the game. PixelTether does not include it.",
    "This link core needs the stock emulator core installed in RetroArch (" PTL_STOCK_HINT ").",
    "Cannot link: the other console could not prove the session key. Reconnect in PixelTether.",
    "Preparing the link...", "",
    "Link connected: you are Player 3.", "Link connected: you are Player 4.",
    "Phone room: ready, waiting to start... " PTL_LINK_KEY " = cancel.",
    "Cannot join: the room is full.",
    "Cannot join: wrong system for this room.",
    "Cannot join: the game in the room has already started.",
    "Cannot join: the host declined the request.",
    "Cannot join: the room refused this console.",
    "Room ended. Normal play restored.",
    PTL_MSG_DRC_EN,
    "Not available while linked: save / load state, reset, cheats and speed work again after the link ends." };
  static const char *es[] = {
    "Esperando a la otra consola... pulsa " PTL_LINK_KEY_ES " también en ella. " PTL_LINK_KEY_ES " = cancelar.",
    "Aún no hay enlace: conecta primero las dos consolas en PixelTether. Esperando... " PTL_LINK_KEY_ES " = cancelar.",
    "Enlace conectado: eres el Jugador 1.", "Enlace conectado: eres el Jugador 2.",
    "Enlace cancelado.", "Enlace terminado (" PTL_LINK_KEY_ES "). Juego normal restaurado.",
    "La otra consola terminó el enlace. Juego normal restaurado.",
    "Enlace terminado: se abrió el menú. Juego normal restaurado.",
    "Enlace perdido: no llegan datos de la otra consola. Juego normal restaurado.",
    "Enlace terminado: las dos consolas se desincronizaron (emulación distinta). Juego normal restaurado.",
    "Enlace terminado por reinicio / cargar estado / truco. Juego normal restaurado.",
    "No se puede enlazar: las consolas tienen juegos distintos (o ROMs distintas). Usa exactamente la misma ROM en las dos.",
    "No se puede enlazar: las dos consolas necesitan el mismo core emulador y la misma versión.",
    "No se puede enlazar: la otra consola tiene otro sistema u otro core de enlace.",
#ifdef PTL_SYS_PSX
    "No se puede enlazar: la BIOS de PlayStation es distinta entre los dispositivos (usa el mismo archivo de BIOS en ambos, o ninguno en ambos).",
#elif defined(PTL_SYS_N64)
    "No se puede enlazar: los dispositivos N64 no comparten los mismos archivos.",
#else
    "No se puede enlazar: la BIOS de Neo Geo (neogeo.zip) es distinta en las dos consolas.",
#endif
    "Neo Geo necesita neogeo.zip (la BIOS) en la carpeta de BIOS o junto al juego. PixelTether no la incluye.",
    "Este core de enlace necesita el core emulador original instalado en RetroArch (" PTL_STOCK_HINT ").",
    "No se puede enlazar: la otra consola no pudo demostrar la clave de sesión. Vuelve a conectar en PixelTether.",
    "Preparando el enlace...", "",
    "Enlace conectado: eres el Jugador 3.", "Enlace conectado: eres el Jugador 4.",
    "Sala del celular: listo, esperando inicio... " PTL_LINK_KEY_ES " = cancelar.",
    "No se puede entrar: la sala está llena.",
    "No se puede entrar: sistema distinto al de esta sala.",
    "No se puede entrar: la partida en la sala ya empezó.",
    "No se puede entrar: el anfitrión rechazó la solicitud.",
    "No se puede entrar: la sala rechazó esta consola.",
    "Sala terminada. Juego normal restaurado.",
    PTL_MSG_DRC_ES,
    "No disponible con el cable: guardar / cargar estado, reinicio, trucos y velocidad vuelven al terminar el enlace." };
  (void)sizeof(char[(sizeof(en) / sizeof(en[0]) == M_MSG_COUNT &&
                     sizeof(es) / sizeof(es[0]) == M_MSG_COUNT) ? 1 : -1]);
  if (id < 0 || id >= M_MSG_COUNT) return "";
  return spanish ? es[id] : en[id];
}

static void show_text(const char *txt, unsigned frames)
{
  if (!txt || !*txt) return;
  pt_li_logf("notice: %s", txt);
  if (fe_env) {
    struct retro_message m = { txt, frames };
    fe_env(RETRO_ENVIRONMENT_SET_MESSAGE, &m);
  }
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

/* Fast forward without the frontend: up to FF_EXTRA frames more, unseen and unheard, before the one that is shown, as many as fit
 * in the time of one. */
#define FF_EXTRA 3
static void ff_skip(void)
{
  struct timespec a, b;
  clock_gettime(CLOCK_MONOTONIC, &a);
  for (int i = 0; i < FF_EXTRA; i++) {
    ff_muted = true;
    S.run();
    ff_muted = false;
    clock_gettime(CLOCK_MONOTONIC, &b);
    double ms = (b.tv_sec - a.tv_sec) * 1e3 + (b.tv_nsec - a.tv_nsec) / 1e6;
    if (ms * (i + 2) / (i + 1) > 15.0) break;      /* and the one that is shown has to fit too */
  }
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
  bool pinned = false;
#ifndef __ANDROID__
  /* Prefer the pinned stock core shipped with this link core so consoles on different firmwares
     and the Android app all report the exact same library_name / library_version. */
  {
    static const char pinned_name[] = PTL_ID "_pixeltether_stock.so";
    snprintf(path, sizeof(path), "%s/%s", dir, pinned_name);
    S.lib = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (S.lib) {
      snprintf(S.file, sizeof(S.file), "%s", pinned_name);
      pinned = true;
    }
  }
#endif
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
  pt_li_logf("stock core: %s%s (%s)", pinned ? "pinned " : "", S.file, S.ident);
  return true;
}

/* ---- our own option, after those of the stock core --------------------- */
static void read_logs_option(void)
{
  struct retro_variable v = { PT_LI_LOGS_KEY, NULL };
  pt_li_set_logs(fe_env && fe_env(RETRO_ENVIRONMENT_GET_VARIABLE, &v) && v.value && !strcmp(v.value, "enabled"));
}

/* Copies, kept until the next time: a frontend may hold on to them. */
#define WITH_LOGS(name, type) \
  static type *name(const type *d) \
  { \
    static type *kept; \
    size_t n = 0; \
    type *c; \
    if (!d) return NULL; \
    while (d[n].key) n++; \
    if (!(c = calloc(n + 2, sizeof(*c)))) return (type *)d; \
    memcpy(c, d, n * sizeof(*c)); \
    c[n].key = PT_LI_LOGS_KEY; \
    c[n].desc = PT_LI_LOGS_DESC; \
    c[n].info = PT_LI_LOGS_INFO; \
    c[n].values[0].value = "disabled"; \
    c[n].values[1].value = "enabled"; \
    c[n].default_value = "disabled"; \
    free(kept); \
    kept = c; \
    return c; \
  }
WITH_LOGS(logs_v1, struct retro_core_option_definition)
WITH_LOGS(logs_v2, struct retro_core_option_v2_definition)
static struct retro_variable *logs_v0(const struct retro_variable *d)
{
  static struct retro_variable *kept;
  size_t n = 0;
  struct retro_variable *c;
  if (!d) return NULL;
  while (d[n].key) n++;
  if (!(c = calloc(n + 2, sizeof(*c)))) return (struct retro_variable *)d;
  memcpy(c, d, n * sizeof(*c));
  c[n].key = PT_LI_LOGS_KEY;
  c[n].value = PT_LI_LOGS_DESC "; disabled|enabled";
  free(kept);
  kept = c;
  return c;
}

/* ---- environment seen by the stock core -------------------------------- */
static bool stock_env(unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = (struct retro_variable *)data;
    bool ok = false, overridden = false;
    if (!v || !v->key) return false;
    pthread_mutex_lock(&opt_lock);
    for (unsigned i = 0; i < n_over; i++)
      if (!strcmp(opt_over[i].k, v->key)) { v->value = opt_over[i].v; ok = true; overridden = true; break; }
    pthread_mutex_unlock(&opt_lock);
    if (!ok)
      ok = fe_env && fe_env(cmd, data);
    /* Only record this console's own frontend options, not Player 1's temporary overrides. */
    if (ok && v->value && !overridden) {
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
    if (fe) read_logs_option();
    pthread_mutex_lock(&opt_lock);
    *(bool *)data = fe || opts_dirty;
    opts_dirty = false;
    pthread_mutex_unlock(&opt_lock);
    return true;
  }
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
    return true;
  case RETRO_ENVIRONMENT_SET_VARIABLES:
    return fe_env && fe_env(cmd, logs_v0(data));
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
    return fe_env && fe_env(cmd, logs_v1(data));
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL: {
    struct retro_core_options_intl o;
    if (!data) break;
    o = *(const struct retro_core_options_intl *)data;
    o.us = logs_v1(o.us);
    return fe_env && fe_env(cmd, &o);
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2: {
    struct retro_core_options_v2 o;
    if (!data) break;
    o = *(const struct retro_core_options_v2 *)data;
    o.definitions = logs_v2(o.definitions);
    return fe_env && fe_env(cmd, &o);
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL: {
    struct retro_core_options_v2_intl o;
    struct retro_core_options_v2 us;
    if (!data) break;
    o = *(const struct retro_core_options_v2_intl *)data;
    if (o.us) {
      us = *o.us;
      us.definitions = logs_v2(us.definitions);
      o.us = &us;
    }
    return fe_env && fe_env(cmd, &o);
  }
  default:
    break;
  }
  return fe_env && fe_env(cmd, data);
}

/* ---- callbacks seen by the stock core ---------------------------------- */
static void stock_video(const void *data, unsigned w, unsigned h, size_t pitch)
{
  if (av_muted || ff_muted) return;
  if (data == RETRO_HW_FRAME_BUFFER_VALID) {            /* rendered by the GPU into the frontend's framebuffer: nothing to copy */
    lf_w = w; lf_h = h; lf_pitch = 0; lf_hw = true; lf_have = false;
  } else if (data && pitch * h <= sizeof(last_frame)) {
    /* the last row ends where the picture does: with its left edge cut (src/ptvk), what follows is not ours to read */
    size_t row = (size_t)w * 4 < pitch ? (size_t)w * 4 : pitch;
    if (h) memcpy(last_frame, data, pitch * (h - 1) + row);
    lf_w = w; lf_h = h; lf_pitch = pitch; lf_have = true; lf_hw = false;
  }
  if (fe_video) fe_video(data, w, h, pitch);
}
static void stock_sample(int16_t l, int16_t r)
{
  if (!av_muted && !ff_muted && fe_sample) fe_sample(l, r);
}
static size_t stock_batch(const int16_t *data, size_t frames)
{
  if (av_muted || ff_muted) return frames;
  return fe_batch ? fe_batch(data, frames) : frames;
}
static void stock_poll(void) {}
static uint16_t read_local_pad(void);

#ifdef PTL_SYS_N64
/* ---- N64 pad ---------------------------------------------------------------------------------------------------------
 * What travels is the N64 controller itself, not the libretro pad: the sender translates his own libretro input with HIS
 * mapping options (the same rules as Mupen64Plus-Next's emulate_game_controller_via_libretro.c: A/B on the face buttons,
 * Z on L2, C buttons on the right stick or on R2 + face buttons, or the "independent C buttons" scheme), and while
 * linked every device feeds its stock core the canonical default mapping (the host forces mupen64plus-alt-map=False),
 * so the same word means the same buttons everywhere whatever each console's option menu says. */
enum { N_A = 1 << 0, N_B = 1 << 1, N_Z = 1 << 2, N_START = 1 << 3, N_DU = 1 << 4, N_DD = 1 << 5, N_DL = 1 << 6, N_DR = 1 << 7,
       N_L = 1 << 8, N_R = 1 << 9, N_CU = 1 << 10, N_CD = 1 << 11, N_CL = 1 << 12, N_CR = 1 << 13 };
#define N64_CSTICK 0x4000     /* the core's own threshold for the right stick as C buttons */

static int16_t n64_synth(unsigned port, unsigned device, unsigned index, unsigned id)
{
  ptl_pad_t p = pad_port[port];
  unsigned b = (unsigned)(p & 0xFFFFu);
  unsigned dev = device & RETRO_DEVICE_MASK;
  if (dev == RETRO_DEVICE_ANALOG) {
    if (index == RETRO_DEVICE_INDEX_ANALOG_LEFT) {
      if (id == RETRO_DEVICE_ID_ANALOG_X) return (int16_t)(uint16_t)(p >> 16);
      if (id == RETRO_DEVICE_ID_ANALOG_Y) return (int16_t)(uint16_t)(p >> 32);
#ifndef PTL_SYS_N64VK
    } else if (index == RETRO_DEVICE_INDEX_ANALOG_RIGHT) {      /* the C buttons as a fully pushed right stick */
      if (id == RETRO_DEVICE_ID_ANALOG_X) return (b & N_CL) ? -0x7FFF : (b & N_CR) ? 0x7FFF : 0;
      if (id == RETRO_DEVICE_ID_ANALOG_Y) return (b & N_CU) ? -0x7FFF : (b & N_CD) ? 0x7FFF : 0;
#endif
    }
    return 0;
  }
  if (dev != RETRO_DEVICE_JOYPAD) return 0;
  unsigned m = 0;
#ifdef PTL_SYS_N64VK
  /* its independent layout: every button on one of its own */
  if (b & N_CR) m |= 1u << RETRO_DEVICE_ID_JOYPAD_R;
  if (b & N_CL) m |= 1u << RETRO_DEVICE_ID_JOYPAD_L;
  if (b & N_CD) m |= 1u << RETRO_DEVICE_ID_JOYPAD_A;
  if (b & N_CU) m |= 1u << RETRO_DEVICE_ID_JOYPAD_X;
  if (b & N_L) m |= 1u << RETRO_DEVICE_ID_JOYPAD_SELECT;
  if (b & N_R) m |= 1u << RETRO_DEVICE_ID_JOYPAD_R2;
#else
  if (b & N_L) m |= 1u << RETRO_DEVICE_ID_JOYPAD_L;
  if (b & N_R) m |= 1u << RETRO_DEVICE_ID_JOYPAD_R;
#endif
  if (b & N_A) m |= 1u << RETRO_DEVICE_ID_JOYPAD_B;
  if (b & N_B) m |= 1u << RETRO_DEVICE_ID_JOYPAD_Y;
  if (b & N_Z) m |= 1u << RETRO_DEVICE_ID_JOYPAD_L2;
  if (b & N_START) m |= 1u << RETRO_DEVICE_ID_JOYPAD_START;
  if (b & N_DU) m |= 1u << RETRO_DEVICE_ID_JOYPAD_UP;
  if (b & N_DD) m |= 1u << RETRO_DEVICE_ID_JOYPAD_DOWN;
  if (b & N_DL) m |= 1u << RETRO_DEVICE_ID_JOYPAD_LEFT;
  if (b & N_DR) m |= 1u << RETRO_DEVICE_ID_JOYPAD_RIGHT;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)m;
  return id < 16 ? (int16_t)((m >> id) & 1u) : 0;
}

static struct { bool alt; unsigned c[4]; unsigned age; } n64m = { false, { RETRO_DEVICE_ID_JOYPAD_A, RETRO_DEVICE_ID_JOYPAD_Y,
                                                                         RETRO_DEVICE_ID_JOYPAD_B, RETRO_DEVICE_ID_JOYPAD_X }, 0 };

static unsigned n64_cmap(const char *key, unsigned dflt)
{
  char v[16];
  if (!get_frontend_opt(key, v, sizeof(v))) return dflt;
  if (!strcmp(v, "C1")) return RETRO_DEVICE_ID_JOYPAD_A;
  if (!strcmp(v, "C2")) return RETRO_DEVICE_ID_JOYPAD_Y;
  if (!strcmp(v, "C3")) return RETRO_DEVICE_ID_JOYPAD_B;
  if (!strcmp(v, "C4")) return RETRO_DEVICE_ID_JOYPAD_X;
  return dflt;
}

/* local libretro pad (+ sticks) -> the N64 word and the left stick, with this console's own mapping options */
static ptl_pad_t n64_local(uint16_t ret)
{
  char v[16];
  if (n64m.age++ % 120 == 0) {
    n64m.alt = get_frontend_opt(N64_OPT "alt-map", v, sizeof(v)) && strcmp(v, "False") && strcmp(v, "disabled");
    n64m.c[0] = n64_cmap(N64_OPT "r-cbutton", RETRO_DEVICE_ID_JOYPAD_A);
    n64m.c[1] = n64_cmap(N64_OPT "l-cbutton", RETRO_DEVICE_ID_JOYPAD_Y);
    n64m.c[2] = n64_cmap(N64_OPT "d-cbutton", RETRO_DEVICE_ID_JOYPAD_B);
    n64m.c[3] = n64_cmap(N64_OPT "u-cbutton", RETRO_DEVICE_ID_JOYPAD_X);
  }
#define RB(x) (((ret) >> RETRO_DEVICE_ID_JOYPAD_##x) & 1u)
  unsigned w = 0;
  if (RB(RIGHT)) w |= N_DR;
  if (RB(LEFT)) w |= N_DL;
  if (RB(DOWN)) w |= N_DD;
  if (RB(UP)) w |= N_DU;
  if (RB(START)) w |= N_START;
  if (RB(L2)) w |= N_Z;
  if (n64m.alt) {
    if (RB(B)) w |= N_A;
    if (RB(Y)) w |= N_B;
    if (RB(R)) w |= N_CR;
    if (RB(L)) w |= N_CL;
    if (RB(A)) w |= N_CD;
    if (RB(X)) w |= N_CU;
    if (RB(R2)) w |= N_R;
    if (RB(SELECT)) w |= N_L;
  } else {
    if (RB(R)) w |= N_R;
    if (RB(L)) w |= N_L;
    if (RB(R2)) {
      if ((ret >> n64m.c[0]) & 1u) w |= N_CR;
      if ((ret >> n64m.c[1]) & 1u) w |= N_CL;
      if ((ret >> n64m.c[2]) & 1u) w |= N_CD;
      if ((ret >> n64m.c[3]) & 1u) w |= N_CU;
    } else {
      if (RB(B)) w |= N_A;
      if (RB(Y)) w |= N_B;
    }
  }
#undef RB
  int16_t lx = 0, ly = 0, rx = 0, ry = 0;
  if (fe_input) {
    lx = fe_input(0, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_LEFT, RETRO_DEVICE_ID_ANALOG_X);
    ly = fe_input(0, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_LEFT, RETRO_DEVICE_ID_ANALOG_Y);
    rx = fe_input(0, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_RIGHT, RETRO_DEVICE_ID_ANALOG_X);
    ry = fe_input(0, RETRO_DEVICE_ANALOG, RETRO_DEVICE_INDEX_ANALOG_RIGHT, RETRO_DEVICE_ID_ANALOG_Y);
  }
  if (abs(rx) > N64_CSTICK) w |= rx < 0 ? N_CL : N_CR;
  if (abs(ry) > N64_CSTICK) w |= ry < 0 ? N_CU : N_CD;
  return (ptl_pad_t)w | ((ptl_pad_t)(uint16_t)lx << 16) | ((ptl_pad_t)(uint16_t)ly << 32);
}
#define LOCAL_PAD(raw) n64_local(raw)
#else
#define LOCAL_PAD(raw) ((ptl_pad_t)(raw))
#endif

/* a pad on the wire: PTL_PAD_BYTES bytes (N64: word, stick x, stick y, each big-endian) */
static void pad_put(uint8_t *o, ptl_pad_t p)
{
  o[0] = (uint8_t)(p >> 8); o[1] = (uint8_t)p;
#ifdef PTL_SYS_N64
  o[2] = (uint8_t)(p >> 24); o[3] = (uint8_t)(p >> 16); o[4] = (uint8_t)(p >> 40); o[5] = (uint8_t)(p >> 32);
#endif
}
static ptl_pad_t pad_get(const uint8_t *i)
{
  ptl_pad_t p = (ptl_pad_t)((unsigned)i[0] << 8 | i[1]);
#ifdef PTL_SYS_N64
  p |= (ptl_pad_t)((unsigned)i[2] << 8 | i[3]) << 16;
  p |= (ptl_pad_t)((unsigned)i[4] << 8 | i[5]) << 32;
#endif
  return p;
}

static int16_t stock_input(unsigned port, unsigned device, unsigned index, unsigned id)
{
  if (av_muted) return 0;
  if (st != ST_RUN) {
    if (port == 0 && (device & RETRO_DEVICE_MASK) == RETRO_DEVICE_JOYPAD) {
      int16_t v = fe_input ? fe_input(port, device, index, id) : 0;
#ifdef PTL_LINK_R3
      /* PS1 / N64 use L2 and R2 as game buttons; only R3 (the link trigger, unused by both) is withheld. */
      if (id == RETRO_DEVICE_ID_JOYPAD_MASK)
        return (int16_t)(v & ~(1 << RETRO_DEVICE_ID_JOYPAD_R3));
      return (id == RETRO_DEVICE_ID_JOYPAD_R3) ? 0 : v;
#else
      if (id == RETRO_DEVICE_ID_JOYPAD_MASK)
        return (int16_t)(v & ~((1 << RETRO_DEVICE_ID_JOYPAD_R2) | (1 << RETRO_DEVICE_ID_JOYPAD_L2)));
      return (id == RETRO_DEVICE_ID_JOYPAD_R2 || id == RETRO_DEVICE_ID_JOYPAD_L2) ? 0 : v;
#endif
    }
    return fe_input ? fe_input(port, device, index, id) : 0;
  }
  if (port >= 4) return 0;
#ifdef PTL_SYS_N64
  return n64_synth(port, device, index, id);
#else
  if ((device & RETRO_DEVICE_MASK) != RETRO_DEVICE_JOYPAD)
    return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK)
    return (int16_t)pad_port[port];
  return id < 16 ? (pad_port[port] >> id) & 1 : 0;
#endif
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

/* Parse PT_PHONE_TEST="host:port:sid_hex:key_hex:peer_kind" (same hook as gpSP phone_room.c). */
static bool parse_test_env(const char *s, char *host, size_t hlen, int *port,
                           char *sid_hex, size_t slen, char *key_hex, size_t klen,
                           char *peer_kind, size_t plen)
{
  const char *p1, *p2, *p3, *p4;
  if (!s || !*s) return false;
  p1 = strchr(s, ':'); if (!p1) return false;
  p2 = strchr(p1 + 1, ':'); if (!p2) return false;
  p3 = strchr(p2 + 1, ':'); if (!p3) return false;
  p4 = strchr(p3 + 1, ':'); if (!p4) return false;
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

/* Read phone-room link info (PT_PHONE_TEST first, else pt_linkinfo.h).
 * Returns 1 when linked to an android_host phone room (*out filled), 0 otherwise (use peer mode). */
static int read_phone_link(struct pt_li_phone_info *out)
{
  memset(out, 0, sizeof(*out));
  const char *test_env = getenv("PT_PHONE_TEST");
  if (test_env && *test_env) {
    int port = PTH_PORT;
    if (!parse_test_env(test_env, out->peer_ip, sizeof(out->peer_ip), &port,
                        out->session_id, sizeof(out->session_id),
                        out->session_key, sizeof(out->session_key),
                        out->peer_kind, sizeof(out->peer_kind))) {
      memset(out, 0, sizeof(*out));
      return 0;
    }
    out->server_port = port ? port : PTH_PORT;
    if (!strcmp(out->peer_kind, "android_host"))
      return 1;
    memset(out, 0, sizeof(*out));
    return 0;
  }
  char doc[PT_LI_DOC];
  pt_li_invalidate();
  if (pt_li_get(doc, sizeof(doc)) != PT_LI_LINKED) {
    memset(doc, 0, sizeof(doc));
    return 0;
  }
  pt_li_phone_extract(doc, out);
  memset(doc, 0, sizeof(doc));
  if (!strcmp(out->peer_kind, "android_host"))
    return 1;
  memset(out, 0, sizeof(*out));
  return 0;
}

static void room_console_name(const char *link_name, char *out, size_t len)
{
  const char *u = NULL;
  char host[64] = "";
  if (link_name && *link_name) {
    snprintf(out, len, "%s", link_name);
  } else if (fe_env && fe_env(RETRO_ENVIRONMENT_GET_USERNAME, &u) && u && *u) {
    snprintf(out, len, "%s", u);
  } else if (gethostname(host, sizeof(host) - 1) == 0 && host[0] &&
             strcmp(host, "localhost") && strcmp(host, "(none)")) {
    host[sizeof(host) - 1] = 0;
    snprintf(out, len, "%s", host);
  } else {
    snprintf(out, len, "console");
  }
  for (char *p = out; *p; p++) {
    unsigned char c = (unsigned char)*p;
    if (c < 0x20 || c >= 0x7F) *p = ' ';
  }
  if (!out[0]) snprintf(out, len, "console");
}

static int read_link(struct linkinfo *li, struct pt_li_phone_info *pi)
{
  static char doc[PT_LI_DOC];
  char role[16] = "", sidh[24] = "", keyh[72] = "", state[24] = "", pkind[32] = "";
  memset(li, 0, sizeof(*li));
  if (pi) memset(pi, 0, sizeof(*pi));
  int why = pt_li_get(doc, sizeof(doc));
  if (why == PT_LI_LINKED && pt_li_value(doc, "state", state, sizeof(state)) && !strcmp(state, "connected")) {
    pt_li_peer_kind(doc, pkind, sizeof(pkind));
    if (!strcmp(pkind, "android_host")) {
      if (pi) pt_li_phone_extract(doc, pi);
      memset(doc, 0, sizeof(doc));
      return PT_LI_LINKED;
    }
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

#ifdef PTL_HAS_DRC
static char sys_drc[96];   /* dynarec / emulation settings of this device, part of the identity */
#endif
#ifdef PTL_SYS_N64
/* Mupen64Plus-Next reads nearly all of its emulation options only while the game loads (plugins, CPU core, framebuffer
 * emulation and RDRAM read-back settings, timing, memory, TLB): they cannot be forced on a running game, so what each
 * device loaded with goes into the identity and different ones are refused. The first four fields stay readable in the
 * refusal log ("arm64/dynarec/gliden64/hle/<8 hex digits of every other option>"); the kind of device (arm64, x86_64, ...)
 * is in it too: the dynarecs and the GPU drivers of other architectures are not interchangeable. */
static void n64_snapshot_ident(void)
{
#ifdef PTL_SYS_N64VK
  static const char *const keys[] = { "cpucore", "gfxplugin", "rspplugin", "gliden64-EnableFBEmulation",
    "gliden64-EnableCopyColorToRDRAM", "gliden64-EnableCopyDepthToRDRAM", "gliden64-EnableCopyColorFromRDRAM",
    "gliden64-EnableCopyAuxToRDRAM", "gliden64-EnableN64DepthCompare", "virefresh", "count-per-op", "disable_expmem", "64dd-hardware",
    "pixeltether-mode", NULL };
  static const char *const dflt[] = { "dynamic_recompiler", "gliden64", "auto" };
#else
  static const char *const keys[] = { "cpucore", "rdp-plugin", "rsp-plugin", "ThreadedRenderer", "EnableFBEmulation",
    "EnableCopyAuxToRDRAM", "EnableCopyColorToRDRAM", "EnableCopyColorFromRDRAM", "EnableCopyDepthToRDRAM", "Framerate",
    "virefresh", "CountPerOp", "CountPerOpDenomPot", "ForceDisableExtraMem", "IgnoreTLBExceptions", NULL };
  static const char *const dflt[] = { "dynamic_recompiler", "gliden64", "hle" };   /* the core's own defaults */
#endif
  char all[1024] = "", val[96], key[96], cpu[24], rdp[24], rsp[24], hx[65];
  uint8_t raw[32];
  size_t k = 0;
  for (unsigned i = 0; keys[i]; i++) {
    snprintf(key, sizeof(key), N64_OPT "%s", keys[i]);
    if (!get_frontend_opt(key, val, sizeof(val))) snprintf(val, sizeof(val), "%s", i < 3 ? dflt[i] : "-");
    int n = snprintf(all + k, sizeof(all) - k, "%s=%s;", keys[i], val);
    if (n > 0 && k + (size_t)n < sizeof(all)) k += (size_t)n;
    if (i == 0) snprintf(cpu, sizeof(cpu), "%s", !strcmp(val, "dynamic_recompiler") ? "dynarec" : !strcmp(val, "cached_interpreter") ? "cached" :
                         !strcmp(val, "pure_interpreter") ? "pure" : "other");
    if (i == 1) snprintf(rdp, sizeof(rdp), "%.20s", val);
    if (i == 2) snprintf(rsp, sizeof(rsp), "%.20s", val);
  }
  sha_buf(all, k, hx, raw);
#if defined(__aarch64__)
  const char *arch = "arm64";
#elif defined(__arm__)
  const char *arch = "arm32";
#elif defined(__x86_64__)
  const char *arch = "x86_64";
#else
  const char *arch = "other";
#endif
  snprintf(sys_drc, sizeof(sys_drc), "%s/%s/%s/%s/%.8s", arch, cpu, rdp, rsp, hx);
  pt_li_logf("N64 emulation settings %s: %s", sys_drc, all);
}
#ifdef PTL_SYS_N64VK
#define N64_STATE "/t2"   /* what a saved state has in it: since 1.6.0, the way of the SI transfer under way */
/* the cycles an instruction this game runs with here: the emulator says it once it runs (its option, the player's list of
 * games or its catalog), and two consoles with different ones are not the same N64; and the GPU, when what it draws gets
 * into the game's memory ("any" when it does not) */
static void n64_speed_ident(void)
{
  const char *q = getenv("PTVK_N64_STEP"), *gpu = getenv("PTVK_N64_GPU");
  char *at = strstr(sys_drc, "/x");
  size_t n = at ? (size_t)(at - sys_drc) : strlen(sys_drc);
  snprintf(sys_drc + n, sizeof(sys_drc) - n, "/x%.7s/g%.6s" N64_STATE, q ? q : "?", gpu ? gpu : "?");
}
#endif
#endif
#ifdef PTL_SYS_PSX
/* How the processor is emulated: another way, or a recompiler for another word size, does not count the same cycles, so only
 * consoles with the same one link. Read on the main thread before linking. */
static void psx_refresh_drc(void)
{
  char val[64] = "";
  if (!get_frontend_opt("swanstation_CPU_ExecutionMode", val, sizeof(val))) snprintf(val, sizeof(val), "Recompiler");
#if defined(__aarch64__)
  const char *cpu = "a64";
#elif defined(__arm__)
  const char *cpu = "a32";
#else
  const char *cpu = "x64";
#endif
  snprintf(sys_drc, sizeof(sys_drc), "swan/%.20s/%s", val, strcasecmp(val, "Recompiler") ? "any" : cpu);
}
#endif

static void ident_text(char *out, size_t len)
{
#ifdef PTL_HAS_DRC
  snprintf(out, len, "sys=%s\ncore=%s\ndrc=%s\nrom=%s\nbios=%s\nver=%s\ndelay=%d\n", PTL_LINK_SYS, S.ident, sys_drc,
           rom_sha, bios_sha, PTL_VERSION, PTL_DELAY);
#else
  snprintf(out, len, "sys=%s\ncore=%s\nrom=%s\nbios=%s\nver=%s\ndelay=%d\n", PTL_LINK_SYS, S.ident, rom_sha, bios_sha,
           PTL_VERSION, PTL_DELAY);
#endif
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
  char v[256];
  if (!ident_line(peer, "sys", v, sizeof(v)) || strcmp(v, PTL_LINK_SYS)) return M_DIFF_SYSTEM;
  if (!ident_line(peer, "core", v, sizeof(v)) || strcmp(v, S.ident)) return M_DIFF_CORE;
#ifdef PTL_HAS_DRC
  if (!ident_line(peer, "drc", v, sizeof(v)) || strcmp(v, sys_drc)) {
#ifdef PTL_SYS_N64VK
    if (strlen(v) < strlen(N64_STATE) || strcmp(v + strlen(v) - strlen(N64_STATE), N64_STATE)) return M_DIFF_CORE;   /* 1.5.0 and before */
#endif
    return M_DIFF_DRC;
  }
#endif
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
    struct pt_li_phone_info pi;
    int why = read_link(&li, &pi);
    if (why == PT_LI_LINKED && !strcmp(pi.peer_kind, "android_host")) {
      pthread_mutex_lock(&nl);
      handoff_info = pi;
      handoff_room = true;
      pthread_mutex_unlock(&nl);
      pt_li_logf("detected phone room host (%s:%d), switching to room mode", pi.peer_ip, pi.server_port);
      memset(&pi, 0, sizeof(pi));
      break;
    }
    memset(&pi, 0, sizeof(pi));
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
    char id[768], *pid = NULL;
    ident_text(id, sizeof(id));
    uint8_t t; uint8_t *p = NULL; uint32_t n;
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
      if (t == T_REFUSE && n == 1 && p[0] < M_MSG_COUNT && p[0] != M_NONE) {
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
      } else if (t == T_INPUT && n == 4 + PTL_PAD_BYTES) {
        uint32_t f = (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
        ring_peer[f % PTL_RING] = pad_get(p + 4);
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
  memset(&handoff_info, 0, sizeof(handoff_info));
  handoff_room = false;
  pthread_mutex_unlock(&nl);
}

static void room_stop(void)
{
  pthread_mutex_lock(&rooml);
  if (rm.cl) {
    pth_client_free(rm.cl);
    rm.cl = NULL;
  }
  memset(&rm, 0, sizeof(rm));
  rm.last_phase = -1;
  rm.end_msg = M_NONE;
  pthread_mutex_unlock(&rooml);
}

/* ---- shared option / state / video helpers ----------------------------- */
static void install_opts(const char *opts, size_t len)
{
  pthread_mutex_lock(&opt_lock);
  n_over = 0;
  const char *line = opts, *end = opts ? opts + len : NULL;
  while (line && line < end && n_over < PTL_MAX_OPTS) {
    const char *nlp = (const char *)memchr(line, '\n', (size_t)(end - line));
    const char *eol = nlp ? nlp : end;
    const char *eq = (const char *)memchr(line, '=', (size_t)(eol - line));
    if (eq && eq > line && (size_t)(eq - line) < sizeof(opt_over[0].k) &&
        (size_t)(eol - eq - 1) < sizeof(opt_over[0].v)) {
      snprintf(opt_over[n_over].k, sizeof(opt_over[0].k), "%.*s", (int)(eq - line), line);
      snprintf(opt_over[n_over].v, sizeof(opt_over[0].v), "%.*s", (int)(eol - eq - 1), eq + 1);
      n_over++;
    }
    line = nlp ? nlp + 1 : end;
  }
  opts_dirty = true;
  pthread_mutex_unlock(&opt_lock);
}

#if defined(PTL_SYS_PSX) || defined(PTL_SYS_N64)
static void opt_set_kv(struct opt_kv *arr, unsigned *cnt, unsigned cap,
                       const char *key, const char *val)
{
  for (unsigned i = 0; i < *cnt; i++) {
    if (!strcmp(arr[i].k, key)) {
      snprintf(arr[i].v, sizeof(arr[i].v), "%s", val);
      return;
    }
  }
  if (*cnt < cap) {
    snprintf(arr[*cnt].k, sizeof(arr[*cnt].k), "%s", key);
    snprintf(arr[*cnt].v, sizeof(arr[*cnt].v), "%s", val);
    (*cnt)++;
  }
}
#endif

static char *pack_opts(size_t *out_len)
{
  size_t cap = PTL_MAX_OPTS * 200 + 1;
  if (cap > PTH_LS_MAX_OPTS + 1) cap = PTH_LS_MAX_OPTS + 1;
  char *o = (char *)malloc(cap);
  if (!o) return NULL;
  size_t k = 0;
  o[0] = 0;
#ifdef PTL_SYS_PSX
  /* What the host's frontend answered, without what only changes this device's picture (each keeps its own renderer, size and
   * filters: they are not the same device), and with what a link needs: no runahead, plain 2-player digital pads. */
  static const char *const own[] = { "_GPU_Renderer", "_GPU_ResolutionScale", "_GPU_UseThread", "_GPU_UseSoftwareRendererForReadbacks",
    "_GPU_MSAA", "_GPU_TrueColor", "_GPU_ScaledDithering", "_GPU_TextureFilter", "_GPU_DownsampleMode", "_GPU_ShaderPrecompile",
    "_Display_", "_Logging_", "_TextureReplacements_", "_PixelTether_", "_Controller_ShowCrosshair", "_BIOS_Path", NULL };
  static struct opt_kv tmp[PTL_MAX_OPTS];   /* static: 160 * 192 bytes, keep it off small console stacks */
  unsigned nt = 0;
  pthread_mutex_lock(&opt_lock);
  for (unsigned i = 0; i < n_seen && nt < PTL_MAX_OPTS; i++) {
    unsigned j = 0;
    while (own[j] && !strstr(opt_seen[i].k, own[j])) j++;
    if (own[j]) continue;
    tmp[nt++] = opt_seen[i];
  }
  pthread_mutex_unlock(&opt_lock);
  opt_set_kv(tmp, &nt, PTL_MAX_OPTS, "swanstation_Main_RunaheadFrameCount", "0");
  opt_set_kv(tmp, &nt, PTL_MAX_OPTS, "swanstation_ControllerPorts_MultitapMode", "Disabled");
  for (unsigned i = 0; i < nt; i++) {
    int n = snprintf(o + k, cap - k, "%s=%s\n", tmp[i].k, tmp[i].v);
    if (n < 0 || (size_t)n >= cap - k) break;
    k += (size_t)n;
  }
#elif defined(PTL_SYS_N64)
  /* Everything the host's frontend answered, plus the one thing every device must agree on that is not a load-time option:
   * the canonical (non-alternate) C button scheme, because while linked each device feeds its core the N64 word of every
   * player in the default mapping (the stick dead zone / sensitivity of the host travel with the options above). */
  static struct opt_kv tmp[PTL_MAX_OPTS];
  unsigned nt = 0;
  pthread_mutex_lock(&opt_lock);
  for (unsigned i = 0; i < n_seen && nt < PTL_MAX_OPTS; i++) {
    snprintf(tmp[nt].k, sizeof(tmp[nt].k), "%s", opt_seen[i].k);
    snprintf(tmp[nt].v, sizeof(tmp[nt].v), "%s", opt_seen[i].v);
    nt++;
  }
  pthread_mutex_unlock(&opt_lock);
  opt_set_kv(tmp, &nt, PTL_MAX_OPTS, N64_OPT "alt-map", N64_LINK_MAP);
  for (unsigned i = 0; i < nt; i++) {
    int n = snprintf(o + k, cap - k, "%s=%s\n", tmp[i].k, tmp[i].v);
    if (n < 0 || (size_t)n >= cap - k) break;
    k += (size_t)n;
  }
#else
  pthread_mutex_lock(&opt_lock);
  for (unsigned i = 0; i < n_seen; i++) {
    int n = snprintf(o + k, cap - k, "%s=%s\n", opt_seen[i].k, opt_seen[i].v);
    if (n < 0 || (size_t)n >= cap - k) break;
    k += (size_t)n;
  }
  pthread_mutex_unlock(&opt_lock);
#endif
  *out_len = k;
  return o;
}

/* A core applies updated options on its next retro_run (GET_VARIABLE_UPDATE), and some options
 * (e.g. region/timing) affect emulation outside the savestate: run one muted frame so they take
 * effect before loading the peer's state. */
static void run_muted_frame(void)
{
#ifdef PTL_SYS_PSX
  setenv("PT_LINKED", st == ST_IDLE ? "0" : "1", 1);   /* src/ptvk: the processor keeps the video memory, the same whatever the GPU */
#endif
  av_muted = true;
  S.run();
  av_muted = false;
}

/* Loading a state on a link. Mupen64Plus-Next runs the controller poll again while it loads (the PIF re-answers its pending
 * command), so a state loaded while the devices' real inputs differ is not the same state on both: every load that takes part
 * in a link reads a neutral pad (all inputs 0) on every device. Other systems: a plain load. */
static bool link_unserialize(const void *data, size_t size)
{
#ifdef PTL_SYS_N64
  setenv("PT_LINKED", "1", 1);   /* src/ptvk: pictures reach the console's memory at the same moment of the game on both */
  av_muted = true;
  bool ok = S.unserialize(data, size);
  av_muted = false;
  return ok;
#else
  return S.unserialize(data, size);
#endif
}

static uint64_t state_hash(void)
{
  size_t n = S.serialize_size();
  static uint8_t *buf; static size_t cap;
  if (!n) return 0;
  if (n > cap) { free(buf); buf = (uint8_t *)malloc(n); cap = buf ? n : 0; }
  if (!buf) return 0;
  /* Zero-fill before serialize so any unwritten padding in core state is deterministic across consoles. */
  memset(buf, 0, n);
  if (!S.serialize(buf, n)) return 0;
  uint64_t h = 0xcbf29ce484222325ULL;
  size_t i = 0;
#ifdef PTL_SYS_N64
  /* savestates_save_m64p keeps the pending hardware events in a 1024-byte local array: (type, count) pairs, then 0xFFFFFFFF,
   * then whatever the core's stack held (not initialised): two identical emulations serialize differently there. Everything
   * after the terminator is dropped before hashing. The layout is fixed for the pinned build (16788288 bytes, the queue, 4 + 4096). */
  if (n == 16788288u + 1024u + 4u + 4096u) {
    uint8_t *qb = buf + 16788288u;
    unsigned k = 0;
    for (; k + 8 <= 1024; k += 8) {
      uint32_t w;
      memcpy(&w, qb + k, 4);
      if (w == 0xFFFFFFFFu) break;
    }
    if (k + 4 <= 1024) memset(qb + k + 4, 0, 1024 - k - 4);
  }
  /* ~16 MiB of state: a byte loop would stall a handheld for a tenth of a second every few seconds; 8 bytes per step */
  const uint64_t *q = (const uint64_t *)buf;
  for (size_t w = n / 8; i < w; i++) { h ^= q[i]; h *= 0x9E3779B97F4A7C15ULL; h ^= h >> 31; }
  i *= 8;
#endif
  for (; i < n; i++) { h ^= buf[i]; h *= 0x100000001b3ULL; }
  return h;
}

static void dupe_frame(void)
{
  if (!fe_video) return;
  if (lf_hw) fe_video(NULL, lf_w, lf_h, 0);        /* hardware frame: the frontend repeats its last one */
  else if (lf_have) fe_video(last_frame, lf_w, lf_h, lf_pitch);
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
  if (mode == MODE_PEER && notify && sock >= 0) { uint8_t b = (uint8_t)msg; send_msg(T_END, &b, 1); }
  net_stop();
  room_stop();
  mode = MODE_PEER;
  st = ST_IDLE;
  pthread_mutex_lock(&nl);
  end_req = 0;
  end_notify = false;
  pthread_mutex_unlock(&nl);
  bool had_over = false;
  pthread_mutex_lock(&opt_lock);
  if (n_over) { n_over = 0; opts_dirty = true; had_over = true; }
  pthread_mutex_unlock(&opt_lock);
  if (own_snap) {
    if (had_over && game_loaded) run_muted_frame();
    bool ok = link_unserialize(own_snap, own_snap_len);
    pt_li_logf("own game restored (%s)", ok ? "ok" : "FAILED");
    free(own_snap); own_snap = NULL; own_snap_len = 0;
    sram_mirror();
  }
  pre_snap_drop();
  if (was != ST_IDLE) cheats_apply(true);
#if defined(PTL_SYS_N64) || defined(PTL_SYS_PSX)
  setenv("PT_LINKED", "0", 1);
#endif
#ifdef PTL_SYS_N64
  if (was != ST_IDLE && S.lib) for (unsigned p = 0; p < 4; p++) S.set_controller_port_device(p, RETRO_DEVICE_JOYPAD);
#endif
  if (was != ST_IDLE) {
    ff_held = false;
    ff_set(false, false);
    pt_li_logf("session end: %s (frames %u, hash checks %u)", msg_text(msg), frame, hashes_ok);
    show(msg, 300);
  }
}

/* ---- phone-room lockstep mode (MODE_ROOM, pth_client) ------------------ */
static char rm_host[64], rm_name[32];  /* static storage: pth_client keeps pointers for later UDP open */
#ifdef PTL_HAS_DRC
static char rm_core[160];
#endif

/* controller ports of the stock core around a link: before the game state exists every port is plugged (P1 serializes it, the
 * others load it); at the start the ports of the players that are not there are unplugged (N64: a game counts the
 * controllers it finds, 2 players must not look like 4); after the link all of them are back. */
static void ports_room_pre(void)
{
#ifdef PTL_SYS_N64
  for (unsigned p = 0; p < 4; p++) S.set_controller_port_device(p, RETRO_DEVICE_JOYPAD);
#else
  S.set_controller_port_device(0, RETRO_DEVICE_JOYPAD);
  S.set_controller_port_device(1, RETRO_DEVICE_JOYPAD);
#endif
}
static void ports_room_start(unsigned players)
{
#ifdef PTL_SYS_N64
  for (unsigned p = 0; p < 4; p++) S.set_controller_port_device(p, p < players ? RETRO_DEVICE_JOYPAD : RETRO_DEVICE_NONE);
#else
  for (unsigned p = 0; p < players && p < 4; p++) S.set_controller_port_device(p, RETRO_DEVICE_JOYPAD);
#endif
}

static int room_refuse_msg(unsigned code, const char *err)
{
  switch (code) {
  case PTH_R_FULL:          return M_ROOM_FULL;
  case PTH_R_SYSTEM:        return M_ROOM_SYSTEM;
  case PTH_R_ROM_MISMATCH:  return M_DIFF_GAME;
  case PTH_R_CORE_MISMATCH:
    if (err && (strstr(err, "32-bit") || strstr(err, "dynarec"))) return M_DIFF_DRC;
    return M_DIFF_CORE;
  case PTH_R_BIOS_MISMATCH: return M_DIFF_BIOS;
  case PTH_R_STARTED:       return M_ROOM_STARTED;
  case PTH_R_DECLINED:      return M_ROOM_DECLINED;
  case PTH_R_TIMEOUT:       return M_END_LOST;
  case 0:
    if (err && strstr(err, "does not know this pairing")) return M_UNTRUSTED;
    return M_END_LOST;
  default:
    return M_ROOM_REFUSED;
  }
}

static void room_check_notice(void)
{
  char txt[128] = "", msg[192] = "";
  unsigned code = pth_client_notice(rm.cl, txt, sizeof(txt));
  if (!code) return;
  pt_li_logf("room notice %u: %s", code, txt);
  if (code == PTH_N_RESYNC) {
    show_text(spanish ? "Sala: partida resincronizada." : "Room: game resynchronized.", 150);
  } else if (code == PTH_N_PLAYER_LEFT && txt[0]) {
    snprintf(msg, sizeof(msg), spanish ? "%s salió de la sala." : "%s left the room.", txt);
    show_text(msg, 180);
  } else if (code == PTH_N_WAITING && txt[0]) {
    snprintf(msg, sizeof(msg), spanish ? "Esperando a %s..." : "Waiting for %s...", txt);
    show_text(msg, 90);
  } else if (txt[0]) {
    show_text(txt, 180);
  }
}

static void room_start_info(const struct pt_li_phone_info *pi)
{
  uint8_t rsid[8], rkey[32];
  if (!pi->peer_ip[0] ||
      pth_hex_decode(pi->session_id, strlen(pi->session_id), rsid, 8) != 0 ||
      pth_hex_decode(pi->session_key, strlen(pi->session_key), rkey, 32) != 0) {
    memset(rsid, 0, sizeof(rsid));
    memset(rkey, 0, sizeof(rkey));
    pt_li_logf("room: invalid link info (host=%s sid_len=%zu)", pi->peer_ip, strlen(pi->session_id));
    show(M_UNTRUSTED, 300);
    return;
  }
  snprintf(rm_host, sizeof(rm_host), "%s", pi->peer_ip);
  room_console_name(pi->device_name, rm_name, sizeof(rm_name));
  int port = pi->server_port ? pi->server_port : PTH_PORT;

  struct pth_client_cfg cc;
  memset(&cc, 0, sizeof(cc));
  cc.host = rm_host;
  cc.port = port;
  memcpy(cc.sid, rsid, 8);
  memcpy(cc.key, rkey, 32);
  cc.name = rm_name;
  cc.lockstep = 1;
  cc.sys_id = PTL_LINK_SYS;
#ifdef PTL_HAS_DRC
  snprintf(rm_core, sizeof(rm_core), "%.*s [drc:%s]", (int)(sizeof(rm_core) - 48), S.ident, sys_drc);
  cc.core_ident = rm_core;
#else
  cc.core_ident = S.ident;
#endif
  memcpy(cc.rom_sha, rom_sha_raw, 32);
  memcpy(cc.bios_sha, bios_sha_raw, 32);
  /* 2-byte digital pad (PS1: analog / DualShock 10-byte pad is a follow-up); N64: 6 bytes, the N64 word + the stick */
  cc.pad_bytes = PTL_PAD_BYTES;
  cc.abi_id = 0;

  pthread_mutex_lock(&rooml);
  memset(&rm, 0, sizeof(rm));
  rm.last_phase = -1;
  rm.end_msg = M_NONE;
  rm.cl = pth_client_new(&cc);
  pthread_mutex_unlock(&rooml);

  memset(rsid, 0, sizeof(rsid));
  memset(rkey, 0, sizeof(rkey));
  memset(&cc, 0, sizeof(cc));

  mode = MODE_ROOM;
  st = ST_WAIT;
  is_host = false;
  frame = 0;
  hashes_ok = 0;
  prep_shown = false;
  ff_held = false;
  ff_set(false, true);
  set_last_run_ms(pt_li_now_ms());

  pt_li_logf("R2: joining phone room at %s:%d as %s (sys=%s core=%s)", rm_host, port, rm_name, PTL_ID, S.ident);

  int fail_msg = M_NONE;
  pthread_mutex_lock(&rooml);
  if (!rm.cl) {
    fail_msg = M_END_LOST;
  } else if (pth_client_phase(rm.cl) == PTH_C_FAILED) {
    unsigned code = pth_client_refuse_code(rm.cl);
    const char *err = pth_client_error(rm.cl);
    pt_li_logf("room connect failed (code=%u): %s", code, err ? err : "-");
    fail_msg = room_refuse_msg(code, err);
  }
  pthread_mutex_unlock(&rooml);
  if (fail_msg != M_NONE)
    end_session(fail_msg, false);
}

static bool room_send_inputs_upto(uint32_t target, ptl_pad_t local)
{
  uint8_t raw[PTL_PAD_BYTES];
  pad_put(raw, local);
  while (pth_client_next_input(rm.cl) <= target) {
    uint32_t ff = pth_client_next_input(rm.cl);
    pth_client_ls_input(rm.cl, ff, raw, PTL_PAD_BYTES);
    int ph = pth_client_phase(rm.cl);
    if (ph == PTH_C_ENDED) { rm.end_msg = M_ROOM_END; return false; }
    if (ph == PTH_C_FAILED) {
      unsigned code = pth_client_refuse_code(rm.cl);
      const char *err = pth_client_error(rm.cl);
      pt_li_logf("room failed (code=%u): %s", code, err ? err : "-");
      rm.end_msg = room_refuse_msg(code, err);
      return false;
    }
  }
  return true;
}

static bool room_maybe_upload_resync(void)
{
  if (!rm.pend_rs_req || frame != rm.pend_rs_frame + 1) return true;
  size_t sn = S.serialize_size();
  uint8_t *buf = sn ? (uint8_t *)malloc(sn) : NULL;
  if (buf) memset(buf, 0, sn);
  bool ok = buf && S.serialize(buf, sn) && link_unserialize(buf, sn) &&
            pth_client_ls_upload_state(rm.cl, rm.pend_rs_frame, buf, sn) == 0;
  free(buf);
  if (!ok) {
    pt_li_logf("room P1: resync state upload failed at frame %u", rm.pend_rs_frame);
    rm.end_msg = M_END_LOST;
    return false;
  }
  pt_li_logf("room P1: uploaded resync state for frame %u (%zu bytes)", rm.pend_rs_frame, sn);
  rm.pend_rs_req = false;
  return true;
}

static bool room_handle_resync(ptl_pad_t local)
{
  uint32_t rf = 0;
  unsigned rr = 0;
  if (pth_client_ls_state_req(rm.cl, &rf, &rr) && rr == PTH_LS_REQ_RESYNC) {
    rm.pend_rs_req = true;
    rm.pend_rs_frame = rf;
    pt_li_logf("room P1: resync state requested for frame %u (cur frame %u)", rf, frame);
  }
  uint32_t sf = 0;
  const uint8_t *sp = NULL;
  size_t sn = 0;
  if (pth_client_ls_state(rm.cl, &sf, &sp, &sn) && sf > 0) {
    if (!link_unserialize(sp, sn)) {
      pt_li_logf("room guest: resync unserialize failed at frame %u", sf);
      rm.end_msg = M_END_DIVERGED;
      return false;
    }
    frame = sf + 1;
    rm.resyncs++;
    pt_li_logf("room guest: resynced to end of frame %u (next frame %u)", sf, frame);
    rm.delay = pth_client_delay_at(rm.cl, frame);
    if (!room_send_inputs_upto(frame + rm.delay, local)) return false;
    if (pth_client_ls_state_ack(rm.cl, sf) != 0) {
      rm.end_msg = M_END_LOST;
      return false;
    }
  }
  return room_maybe_upload_resync();
}

static void room_step(ptl_pad_t local)
{
  int end_msg = M_NONE;
  bool ran_frame = false;
  pthread_mutex_lock(&rooml);
  if (!rm.cl) {
    pthread_mutex_unlock(&rooml);
    if (!end_req) end_session(M_END_LOST, false);
    dupe_frame();
    return;
  }
  rm.end_msg = M_NONE;
  int ph = pth_client_poll(rm.cl, rm.started ? 0 : 2);
  room_check_notice();
  if (ph == PTH_C_ENDED) {
    end_msg = M_ROOM_END;
  } else if (ph == PTH_C_FAILED) {
    unsigned code = pth_client_refuse_code(rm.cl);
    const char *err = pth_client_error(rm.cl);
    pt_li_logf("room failed (code=%u): %s", code, err ? err : "-");
    end_msg = room_refuse_msg(code, err);
  } else if (ph != PTH_C_PLAYING) {
    if (ph == PTH_C_READY) {
      if ((rm.last_phase != ph || (rm.msg_tick % 180) == 0) && !prep_shown)
        show(M_ROOM_WAIT, 180);
      rm.msg_tick++;
      /* Player 1 (slot 0): answer START request with core options + serialized state, then reload own state. */
      unsigned rr = 0;
      if (pth_client_slot(rm.cl) == 0 && pth_client_ls_state_req(rm.cl, NULL, &rr) && rr == PTH_LS_REQ_START) {
        if (!prep_shown) { show(M_PREPARING, 120); prep_shown = true; }
        is_host = true;
        ports_room_pre();
        size_t olen = 0;
        char *o = pack_opts(&olen);
#ifdef PTL_HAS_DRC
        if (o) {
          /* Enforce deterministic PS1 options on P1 too before serializing the start state. */
          install_opts(o, olen);
          run_muted_frame();
        }
#endif
        size_t sn = S.serialize_size();
        uint8_t *st_buf = sn ? (uint8_t *)malloc(sn) : NULL;
        if (st_buf) memset(st_buf, 0, sn);
        bool ok = o && st_buf && S.serialize(st_buf, sn) && link_unserialize(st_buf, sn) &&
                  pth_client_ls_upload_opts(rm.cl, o, olen) == 0 &&
                  pth_client_ls_upload_state(rm.cl, 0, st_buf, sn) == 0;
        free(o); free(st_buf);
        if (!ok) {
          pt_li_logf("room P1: start options/state upload failed");
          end_msg = M_END_LOST;
        } else {
          pt_li_logf("room P1: uploaded options (%u, %zu bytes) and start state (%zu bytes)", n_seen, olen, sn);
          st = ST_SYNC;
          pth_client_poll(rm.cl, 0);
        }
      }
      /* Slots 1..N-1: snapshot own game (freezing SRAM), install P1 options + 1 muted frame, then load P1 state + ack. */
      if (end_msg == M_NONE && pth_client_slot(rm.cl) > 0) {
        const char *op = NULL; size_t on = 0;
        if (pth_client_ls_opts(rm.cl, &op, &on)) {
          if (!prep_shown) { show(M_PREPARING, 120); prep_shown = true; }
          if (!own_snap) {
            own_snap_len = S.serialize_size();
            own_snap = own_snap_len ? (uint8_t *)malloc(own_snap_len) : NULL;
            if (!own_snap || !S.serialize(own_snap, own_snap_len)) {
              free(own_snap); own_snap = NULL; own_snap_len = 0;
              end_msg = M_END_LOST;
            }
          }
          if (end_msg == M_NONE) {
            ports_room_pre();
            install_opts(op, on);
            run_muted_frame();
            pt_li_logf("room guest: installed P1 options (%u)", n_over);
          }
        }
        uint32_t sf = 0; const uint8_t *sp = NULL; size_t sn = 0;
        if (end_msg == M_NONE && pth_client_ls_state(rm.cl, &sf, &sp, &sn) && sf == 0) {
          if (!own_snap) {
            own_snap_len = S.serialize_size();
            own_snap = own_snap_len ? (uint8_t *)malloc(own_snap_len) : NULL;
            if (!own_snap || !S.serialize(own_snap, own_snap_len)) {
              free(own_snap); own_snap = NULL; own_snap_len = 0;
              end_msg = M_END_LOST;
            }
          }
          if (end_msg == M_NONE) {
            bool ok = link_unserialize(sp, sn);
            pt_li_logf("room guest: installed P1 start state (%zu bytes, %s)", sn, ok ? "ok" : "FAILED");
            if (!ok) end_msg = M_DIFF_CORE;
            else if (pth_client_ls_state_ack(rm.cl, 0) != 0) end_msg = M_END_LOST;
            else {
              st = ST_SYNC;
              pth_client_poll(rm.cl, 0);
            }
          }
        }
      }
    }
    rm.last_phase = ph;
  } else {
    /* PTH_C_PLAYING */
    if (!rm.started) {
      unsigned players = 0, slot = 0, delay = 0, hash_every = 0, pb = 0, amask = 0;
      if (pth_client_start_info(rm.cl, &players, &slot, &delay, &hash_every) != 0 ||
          pth_client_ls_start_info(rm.cl, &pb, NULL, &amask) != 0 ||
          players < 1 || players > 4 || slot >= players || pb != PTL_PAD_BYTES) {
        end_msg = M_END_LOST;
      } else {
        rm.players = players; rm.slot = slot; rm.delay = delay;
        rm.hash_every = hash_every ? hash_every : 60;
        rm.pad_bytes = pb; rm.active_mask = amask;
        is_host = (slot == 0);
        ports_room_start(players);
        memset(pad_port, 0, sizeof(pad_port));
        frame = 0; hashes_ok = 0;
        rm.started = true;
        rm.pend_rs_req = false;
        rm.stalls = 0;
        rm.resyncs = 0;
        st = ST_RUN;
        static const int pmsgs[4] = { M_LINKED_P1, M_LINKED_P2, M_LINKED_P3, M_LINKED_P4 };
        show(pmsgs[slot], 240);
        pt_li_logf("room started: slot=%u players=%u delay=%u hash_every=%u pad_bytes=%u",
                   slot, players, delay, rm.hash_every, pb);
      }
    }
    if (end_msg == M_NONE && !room_handle_resync(local)) end_msg = rm.end_msg;
    if (end_msg == M_NONE) {
      rm.delay = pth_client_delay_at(rm.cl, frame);
      if (!room_send_inputs_upto(frame + rm.delay, local)) end_msg = rm.end_msg;
    }
    if (end_msg == M_NONE && !room_handle_resync(local)) end_msg = rm.end_msg;
    if (end_msg == M_NONE) {
      rm.delay = pth_client_delay_at(rm.cl, frame);
      if (!room_send_inputs_upto(frame + rm.delay, local)) end_msg = rm.end_msg;
    }
    if (end_msg == M_NONE) {
      const uint8_t *mp = NULL; unsigned mnp = 0, mpb = 0;
      if (!pth_client_ls_inputs(rm.cl, frame, &mp, &mnp, &mpb)) {
        long long w0 = pt_li_now_ms();
        int got = 0;
        while (pt_li_now_ms() - w0 < PTL_ROOM_WAIT_MS) {
          int cph = pth_client_poll(rm.cl, 1);
          room_check_notice();
          if (cph == PTH_C_ENDED) { end_msg = M_ROOM_END; break; }
          if (cph == PTH_C_FAILED) {
            unsigned code = pth_client_refuse_code(rm.cl);
            const char *err = pth_client_error(rm.cl);
            pt_li_logf("room failed (code=%u): %s", code, err ? err : "-");
            end_msg = room_refuse_msg(code, err);
            break;
          }
          if (!room_handle_resync(local)) { end_msg = rm.end_msg; break; }
          if (pth_client_ls_inputs(rm.cl, frame, &mp, &mnp, &mpb)) { got = 1; break; }
        }
        if (end_msg == M_NONE && !got) rm.stalls++;
      }
      if (end_msg == M_NONE && mp) {
        memset(pad_port, 0, sizeof(pad_port));
        for (unsigned p = 0; p < mnp && p < 4; p++)
          if (mpb == PTL_PAD_BYTES)
            pad_port[p] = pad_get(mp + p * mpb);
        S.run();
        ran_frame = true;
        if (rm.hash_every && (frame + 1) % rm.hash_every == 0) {
          uint64_t hv = state_hash();
          pth_client_hash(rm.cl, frame, hv);
          hashes_ok++;
          int cph = pth_client_poll(rm.cl, 0);
          room_check_notice();
          if (cph == PTH_C_ENDED) end_msg = M_ROOM_END;
          else if (cph == PTH_C_FAILED) {
            unsigned code = pth_client_refuse_code(rm.cl);
            const char *err = pth_client_error(rm.cl);
            pt_li_logf("room failed (code=%u): %s", code, err ? err : "-");
            end_msg = room_refuse_msg(code, err);
          }
        }
        frame++;
        if (end_msg == M_NONE && !room_maybe_upload_resync()) end_msg = rm.end_msg;
      }
    }
  }
  pthread_mutex_unlock(&rooml);
  if (end_msg != M_NONE) end_session(end_msg, false);
  if (!ran_frame) dupe_frame();
}

/* ---- session control (main thread) ------------------------------------- */
static void start_wait(void)
{
  if (bios_missing) { show(M_NO_BIOS, 300); return; }
  if (!game_loaded) return;
#ifdef PTL_SYS_PSX
  /* On the main thread, before linking. */
  psx_refresh_drc();
  find_bios(NULL);
#endif
#ifdef PTL_SYS_N64VK
  n64_speed_ident();
#endif
  net_stop();
  room_stop();
  pre_snap_drop();
  pre_snap_len = S.serialize_size();
  pre_snap = pre_snap_len ? (uint8_t *)malloc(pre_snap_len) : NULL;
  if (pre_snap && !S.serialize(pre_snap, pre_snap_len)) pre_snap_drop();
  cheats_apply(false);
  { struct retro_system_av_info av; memset(&av, 0, sizeof(av)); S.get_system_av_info(&av); pace_fps = av.timing.fps; pace_due = 0; }
  nquit = 0; end_req = 0; end_notify = false; wait_notice = -1;
  memset(ring_own_f, 0, sizeof(ring_own_f)); memset(ring_peer_f, 0, sizeof(ring_peer_f));
  memset(hash_own_f, 0, sizeof(hash_own_f)); memset(hash_peer_f, 0, sizeof(hash_peer_f));
  hashes_ok = 0;
  struct pt_li_phone_info pi;
  if (read_phone_link(&pi)) {
    room_start_info(&pi);
    memset(&pi, 0, sizeof(pi));
    return;
  }
  mode = MODE_PEER;
  st = ST_WAIT;
  ff_held = false;
  ff_set(false, true);
  set_last_run_ms(pt_li_now_ms());
  if (pthread_create(&nthread, NULL, net_main, NULL) == 0) nthread_up = true;
  pt_li_logf("R2: waiting for the other console");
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
#ifdef PTL_SYS_N64
    for (unsigned p = 0; p < 4; p++) S.set_controller_port_device(p, p < 2 ? RETRO_DEVICE_JOYPAD : RETRO_DEVICE_NONE);   /* 2 players */
#else
    S.set_controller_port_device(0, RETRO_DEVICE_JOYPAD);
    S.set_controller_port_device(1, RETRO_DEVICE_JOYPAD);
#endif
    if (is_host) {
      size_t k = 0;
      char *o = pack_opts(&k);
      if (!o) { request_end(M_END_LOST, true); return; }
#ifdef PTL_HAS_DRC
      /* Enforce deterministic PS1 options on the host too before serializing the start state. */
      install_opts(o, k);
      run_muted_frame();
#endif
      size_t n = S.serialize_size();
      uint8_t *s = n ? (uint8_t *)malloc(n) : NULL;
      if (s) memset(s, 0, n);
      bool ok = s && S.serialize(s, n);
      ok = ok && send_msg(T_OPTS, o, (uint32_t)k) && send_msg(T_STATE, s, (uint32_t)n);
      if (ok) ok = link_unserialize(s, n);        /* both restart from the very same state */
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
      install_opts(peer_opts, peer_opts_len);
      pthread_mutex_unlock(&nl);
      run_muted_frame();
      pthread_mutex_lock(&nl);
      bool ok = peer_state && link_unserialize(peer_state, peer_state_len);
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
static void run_linked(ptl_pad_t local)
{
  uint32_t ff = frame + PTL_DELAY;
  uint8_t m[4 + PTL_PAD_BYTES] = { ff >> 24, ff >> 16, ff >> 8, ff };
  pad_put(m + 4, local);
  ring_own[ff % PTL_RING] = local; ring_own_f[ff % PTL_RING] = ff + 1;
  if (!send_msg(T_INPUT, m, 4 + PTL_PAD_BYTES)) { request_end(M_END_LOST, false); return; }
  long long t0 = pt_li_now_ms();
  ptl_pad_t peer;
  pthread_mutex_lock(&nl);
  while (ring_peer_f[frame % PTL_RING] != frame + 1 && !end_req) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_nsec += 20 * 1000000; if (ts.tv_nsec >= 1000000000) { ts.tv_sec++; ts.tv_nsec -= 1000000000; }
    pthread_cond_timedwait(&ncv, &nl, &ts);
    set_last_run_ms(pt_li_now_ms());     /* waiting for the other console is not a paused frontend */
    if (pt_li_now_ms() - t0 > PTL_PEER_WAIT_MS) { pthread_mutex_unlock(&nl); request_end(M_END_LOST, true); return; }
  }
  if (end_req) { pthread_mutex_unlock(&nl); return; }
  peer = ring_peer[frame % PTL_RING];
  pthread_mutex_unlock(&nl);
  ptl_pad_t own = ring_own[frame % PTL_RING];
  pad_port[0] = is_host ? own : peer;
  pad_port[1] = is_host ? peer : own;
  pad_port[2] = 0;
  pad_port[3] = 0;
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
    long long lr = get_last_run_ms();
    int cur_st = st;
    if ((cur_st == ST_RUN || cur_st == ST_SYNC) && lr && pt_li_now_ms() - lr > PTL_PAUSE_MS) {
      if (mode == MODE_PEER) {
        /* told to the other console now; this side ends at its next frame */
        if (sock >= 0 && !end_req) { uint8_t b = M_END_MENU; send_msg(T_END, &b, 1); }
        request_end(M_END_MENU, false);
      } else {
        /* tell the phone room immediately so other players do not wait for the 10 s timeout */
        pthread_mutex_lock(&rooml);
        if (mode == MODE_ROOM && (st == ST_RUN || st == ST_SYNC) &&
            pt_li_now_ms() - get_last_run_ms() > PTL_PAUSE_MS && rm.cl) {
          pth_client_free(rm.cl);
          rm.cl = NULL;
        }
        pthread_mutex_unlock(&rooml);
        request_end(M_END_MENU, false);
      }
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
RETRO_API void retro_set_audio_sample(retro_audio_sample_t cb) { fe_sample = cb; if (load_stock()) S.set_audio_sample(stock_sample); }
RETRO_API void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { fe_batch = cb; if (load_stock()) S.set_audio_sample_batch(stock_batch); }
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
  room_stop();
  free(own_snap); own_snap = NULL; own_snap_len = 0;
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

/* Game-altering functions of the frontend: refused while linked; waiting for the other console is not linked, they cancel the wait and run.
 * A link that is already ending (the menu was opened) ends here. */
static void show_blocked(void)
{
  static long long last;
  long long now = pt_li_now_ms();
  if (last && now - last < 3000) return;
  last = now;
  show(M_BLOCKED, 240);
}
static bool blocked(void)
{
  if (st == ST_IDLE) return false;
  if (end_req) { int m = end_req; bool notify = end_notify; end_session(m, notify); return false; }
  if (st == ST_WAIT) { end_session(M_END_FUNCTION, true); return false; }
  show_blocked();
  return true;
}

RETRO_API void retro_reset(void) { if (!blocked() && S.lib) { sram_pull_now(); S.reset(); sram_mirror(); } }

static void sha_file(const char *path, char out[65], uint8_t raw[32])
{
  pt_sha256 s; uint8_t d[32], buf[65536];
  int fd = path ? open(path, O_RDONLY | O_CLOEXEC) : -1;
  out[0] = 0;
  if (raw) memset(raw, 0, 32);
  if (fd < 0) return;
  pt_sha256_init(&s);
  ssize_t k;
  while ((k = read(fd, buf, sizeof(buf))) > 0) pt_sha256_update(&s, buf, (size_t)k);
  close(fd);
  pt_sha256_final(&s, d);
  if (raw) memcpy(raw, d, 32);
  pt_hex(d, 32, out);
}

static void sha_buf(const void *p, size_t n, char out[65], uint8_t raw[32])
{
  pt_sha256 s; uint8_t d[32];
  pt_sha256_init(&s); pt_sha256_update(&s, p, n); pt_sha256_final(&s, d);
  memcpy(raw, d, 32);
  pt_hex(d, 32, out);
}

#ifdef PTL_SYS_PSX
/* ---- PS1 identity ------------------------------------------------------ */

static int64_t file_len(int fd)
{
  off_t e = lseek(fd, 0, SEEK_END);
  return e < 0 ? -1 : (int64_t)e;
}

/* Disc images are 300-700 MB: hashing them whole inside retro_load_game would freeze the frontend for
 * seconds on an SD card. Identity of a disc file = SHA-256 over (size, first 1 MiB, middle 1 MiB, last 1 MiB);
 * files up to 64 MiB (homebrew .exe, small images) are hashed whole. A CHD v5 already stores a SHA-1 of its
 * data + metadata in the header: identity = SHA-256 over ("chd5", that SHA-1, file size). A .cue is
 * resolved to its first FILE (the main .bin) and an .m3u to its first entry (the first disc). */
static bool psx_hash_file(const char *path, char out[65], uint8_t raw[32])
{
  enum { SAMPLE = 1 << 20 };
  static uint8_t buf[SAMPLE];
  int fd = open(path, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return false;
  int64_t sz = file_len(fd);
  bool ok = false;
  if (sz < 0) { close(fd); return false; }
  if (sz <= (64 << 20)) {
    close(fd);
    sha_file(path, out, raw);
    return out[0] != 0;
  }
  uint8_t hd[124];
  if (pread(fd, hd, sizeof(hd), 0) == (ssize_t)sizeof(hd) && !memcmp(hd, "MComprHD", 8) &&
      hd[8] == 0 && hd[9] == 0 && hd[10] == 0 && hd[11] == 124 && hd[12] == 0 && hd[13] == 0 && hd[14] == 0 &&
      hd[15] == 5) {
    uint8_t m[4 + 20 + 8];
    memcpy(m, "chd5", 4);
    memcpy(m + 4, hd + 84, 20);                        /* sha1: raw data + metadata */
    for (int i = 0; i < 8; i++) m[24 + i] = (uint8_t)((uint64_t)sz >> (8 * i));
    sha_buf(m, sizeof(m), out, raw);
    ok = true;
  } else {
    pt_sha256 s; uint8_t d[32], le[8];
    pt_sha256_init(&s);
    for (int i = 0; i < 8; i++) le[i] = (uint8_t)((uint64_t)sz >> (8 * i));
    pt_sha256_update(&s, le, 8);
    int64_t offs[3] = { 0, sz / 2 - SAMPLE / 2, sz - SAMPLE };
    ok = true;
    for (int i = 0; i < 3 && ok; i++) {
      ssize_t k = pread(fd, buf, SAMPLE, (off_t)offs[i]);
      if (k != SAMPLE) ok = false; else pt_sha256_update(&s, buf, (size_t)k);
    }
    pt_sha256_final(&s, d);
    if (ok) { memcpy(raw, d, 32); pt_hex(d, 32, out); }
  }
  close(fd);
  return ok;
}

/* First FILE "name" of a .cue, or the first non-comment line of an .m3u, as a path next to the list. */
static bool psx_first_ref(const char *list, bool cue, char *out, size_t cap)
{
  FILE *f = fopen(list, "r");
  char line[1024];
  bool found = false;
  if (!f) return false;
  while (!found && fgets(line, sizeof(line), f)) {
    char *p = line, *q;
    while (*p == ' ' || *p == '\t' || (unsigned char)*p == 0xEF || (unsigned char)*p == 0xBB || (unsigned char)*p == 0xBF) p++;
    if (cue) {
      if (strncasecmp(p, "FILE", 4)) continue;
      p += 4;
      while (*p == ' ' || *p == '\t') p++;
      if (*p == '"') {
        q = strchr(++p, '"');
        if (!q) continue;
        *q = 0;
      } else {
        q = p + strcspn(p, " \t\r\n");
        *q = 0;
      }
    } else {
      if (*p == '#' || *p == '\r' || *p == '\n' || !*p) continue;
      p[strcspn(p, "\r\n")] = 0;
    }
    if (!*p) continue;
    const char *sl = strrchr(list, '/');
    if (p[0] == '/' || !sl) snprintf(out, cap, "%s", p);
    else snprintf(out, cap, "%.*s/%s", (int)(sl - list), list, p);
    found = true;
  }
  fclose(f);
  return found;
}

static void psx_game_identity(const char *path, char out[65], uint8_t raw[32])
{
  char cur[1200], nxt[1200];
  out[0] = 0;
  if (!path) return;
  snprintf(cur, sizeof(cur), "%s", path);
  for (int depth = 0; depth < 3; depth++) {
    const char *dot = strrchr(cur, '.');
    bool cue = dot && !strcasecmp(dot, ".cue"), m3u = dot && !strcasecmp(dot, ".m3u");
    if ((cue || m3u) && psx_first_ref(cur, cue, nxt, sizeof(nxt))) { memcpy(cur, nxt, sizeof(cur)); continue; }
    break;
  }
  if (!psx_hash_file(cur, out, raw)) sha_file(cur, out, raw);
}

/* BIOS identity: the image the emulator loaded (src/ptvk says which), its own file or the free one built in. Two consoles
 * with the same BIOS under other names, or with more of them in the folder, are the same. */
static void find_bios(const char *rom_path)
{
  const char *h = getenv("PTVK_PSX_BIOS");
  (void)rom_path;
  bios_missing = false;
  snprintf(bios_sha, sizeof(bios_sha), "%s", h && strlen(h) == 64 ? h : "-");
  memset(bios_sha_raw, 0, sizeof(bios_sha_raw));
  for (int i = 0; i < 32 && bios_sha[0] != '-'; i++) { unsigned v = 0; sscanf(bios_sha + 2 * i, "%2x", &v); bios_sha_raw[i] = (uint8_t)v; }
}
#else
static void find_bios(const char *rom_path)
{
  memset(bios_sha_raw, 0, sizeof(bios_sha_raw));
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
      sha_file(p, bios_sha, bios_sha_raw);
      bios_missing = !bios_sha[0];
      if (!bios_missing) { pt_li_logf("BIOS %s found (sha256 %.16s...)", PTL_BIOS_FILE, bios_sha); break; }
    }
  }
  if (bios_missing) {
    snprintf(bios_sha, sizeof(bios_sha), "-");
    memset(bios_sha_raw, 0, sizeof(bios_sha_raw));
    pt_li_logf("BIOS %s not found", PTL_BIOS_FILE);
  }
#else
  (void)rom_path;
#endif
}

#endif

RETRO_API bool retro_load_game(const struct retro_game_info *game)
{
  const char *sd = NULL;
  if (!load_stock()) { show(M_NO_STOCK, 600); return false; }
  read_logs_option();
  pt_li_set_rom(game ? game->path : NULL);
  pt_li_logf("PixelTether link core %s %s, stock %s (%s)", PTL_ID, PTL_VERSION, S.file, S.ident);
  if (fe_env && fe_env(RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY, &sd) && sd) snprintf(sysdir, sizeof(sysdir), "%s", sd);
  rom_sha[0] = 0;
  memset(rom_sha_raw, 0, sizeof(rom_sha_raw));
#ifdef PTL_SYS_PSX
  if (game && game->path) psx_game_identity(game->path, rom_sha, rom_sha_raw);   /* never hashes a whole disc */
  else
#endif
  if (game && game->data && game->size) {
    pt_sha256 s; uint8_t d[32];
    pt_sha256_init(&s); pt_sha256_update(&s, game->data, game->size); pt_sha256_final(&s, d);
    memcpy(rom_sha_raw, d, 32);
    pt_hex(d, 32, rom_sha);
  } else if (game) {
    sha_file(game->path, rom_sha, rom_sha_raw);
  }
  if (game && game->path) {
    const char *b = strrchr(game->path, '/');
    snprintf(rom_name, sizeof(rom_name), "%s", b ? b + 1 : game->path);
  }
  pt_li_logf("game %s sha256 %s", rom_name, rom_sha);
#ifdef PTL_SYS_N64
  n64_snapshot_ident();            /* the options the core is about to read while it loads the game */
#endif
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
  if (st != ST_IDLE && st != ST_WAIT && blocked()) {
    /* never the shared game: the one from before the link, and "no" where that is understood */
    if (!pre_snap || size < pre_snap_len) return false;
    memcpy(data, pre_snap, pre_snap_len);
    return pt_refusal_sticks();
  }
  sram_pull_now();
  return S.serialize(data, size);
}
/* tests: the linked game itself */
RETRO_API bool ptl_state(void *data, size_t size) { return S.lib && S.serialize(data, size); }
RETRO_API bool retro_unserialize(const void *data, size_t size)
{
  if (!S.lib || blocked()) return false;
  sram_pull_now();
  bool ok = S.unserialize(data, size);
  sram_mirror();
  return ok;
}
RETRO_API void retro_cheat_reset(void)
{
  for (unsigned i = 0; i < PTL_CHEATS; i++) { free(cheats[i].code); cheats[i].code = NULL; }
  if (!S.lib) return;
  if (st == ST_IDLE) S.cheat_reset(); else if (cheats_set) show_blocked();
}
RETRO_API void retro_cheat_set(unsigned index, bool enabled, const char *code)
{
  if (index < PTL_CHEATS) {
    free(cheats[index].code);
    cheats[index].code = code ? strdup(code) : NULL;
    cheats[index].on = enabled;
    cheats_set = true;
  }
  if (!S.lib) return;
  if (st == ST_IDLE) S.cheat_set(index, enabled, code); else show_blocked();      /* applied when the link ends */
}

RETRO_API void retro_run(void)
{
  if (!S.lib) return;
  sram_pull_now();
  long long now = pt_li_now_ms();
  long long prev_run = get_last_run_ms();
  if ((st == ST_RUN || st == ST_SYNC) && prev_run && now - prev_run > PTL_PAUSE_MS)
    request_end(M_END_MENU, mode == MODE_PEER);
  set_last_run_ms(now);
  if (fe_poll) fe_poll();
  uint16_t pad = read_local_pad();
#ifdef PTL_LINK_R3
  bool r2 = (pad >> RETRO_DEVICE_ID_JOYPAD_R3) & 1;      /* link key (named r2 below: same logic as the other systems) */
  bool l2 = false;
  pad &= (uint16_t)~(1u << RETRO_DEVICE_ID_JOYPAD_R3);
#else
  bool r2 = (pad >> RETRO_DEVICE_ID_JOYPAD_R2) & 1;
  bool l2 = (pad >> RETRO_DEVICE_ID_JOYPAD_L2) & 1;
  pad &= (uint16_t)~((1u << RETRO_DEVICE_ID_JOYPAD_R2) | (1u << RETRO_DEVICE_ID_JOYPAD_L2));
#endif
  bool press = r2 && !r2_prev;
  r2_prev = r2;

  if (end_req) {
    int m = end_req; bool notify = end_notify;
    end_session(m, notify);
  }
  if (press) {
    if (st == ST_IDLE) start_wait();
    else if (st == ST_WAIT && (mode == MODE_ROOM || !net_ready)) { end_session(M_CANCELLED, false); }
    else { end_session(M_END_R2, true); }
  }
  if (st == ST_WAIT && mode == MODE_PEER) {
    struct pt_li_phone_info pi;
    bool do_handoff = false;
    pthread_mutex_lock(&nl);
    if (handoff_room) {
      pi = handoff_info;
      memset(&handoff_info, 0, sizeof(handoff_info));
      handoff_room = false;
      do_handoff = true;
    }
    pthread_mutex_unlock(&nl);
    if (do_handoff) {
      net_stop();
      room_start_info(&pi);
      memset(&pi, 0, sizeof(pi));
    }
  }
  if (st == ST_IDLE && l2 != ff_held) {
    ff_held = l2;
    ff_set(l2, false);
  }
  int todo = 1;
  if (st == ST_RUN) {
    bool odd;
    todo = pt_pace(&pace_due, pace_fps, fe_env, &odd);
    if (odd) show_blocked();
  }
  if (st != ST_IDLE && mode == MODE_ROOM) {
    do room_step(LOCAL_PAD(pad)); while (--todo > 0 && st == ST_RUN && !end_req);
    if (end_req) { int m = end_req; bool notify = end_notify; end_session(m, notify); }
    set_last_run_ms(pt_li_now_ms());
    sram_mirror();
    return;
  }
  if (st == ST_WAIT || st == ST_SYNC) {
    if (st == ST_WAIT && wait_notice >= 0) { show(wait_notice, 600); wait_notice = -1; }
    sync_step();
    if (st != ST_RUN) { dupe_frame(); sram_mirror(); return; }
  }
  if (st == ST_RUN) {
    do run_linked(LOCAL_PAD(pad)); while (--todo > 0 && !end_req);
    if (end_req) { int m = end_req; bool notify = end_notify; end_session(m, notify); }
    sram_mirror();
    return;
  }
  if (ff_held && ff_failed) ff_skip();
  S.run();
  sram_mirror();
}

/* tests / diagnostics: "state=<n> frame=<f> hashes=<k> host=<0|1> mode=<peer|room> ..." */
RETRO_API void ptl_status(char *out, size_t len)
{
  snprintf(out, len, "state=%d frame=%u hashes=%u host=%d mode=%s slot=%u players=%u stalls=%u resyncs=%u",
           st, frame, hashes_ok, is_host ? 1 : 0,
           mode == MODE_ROOM ? "room" : "peer",
           mode == MODE_ROOM ? rm.slot : (is_host ? 0u : 1u),
           mode == MODE_ROOM ? rm.players : (st == ST_RUN ? 2u : 0u),
           rm.stalls, rm.resyncs);
}
