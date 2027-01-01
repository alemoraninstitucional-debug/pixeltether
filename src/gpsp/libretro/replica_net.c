/* PixelTether replica session: "Two local GBAs" across two consoles.
 *
 * Each console runs both GBAs: its own (visible) and a hidden copy of the
 * peer's. Both copies start from the same serialized states and receive the
 * same buttons on the same frame numbers, and the cable between them is the
 * deterministic twin link, so the four GBAs stay identical. Only buttons
 * (UDP, redundant + NACK; TCP fallback) and periodic state hashes cross the
 * network. Control traffic uses one TCP connection:
 *
 *   discovery (UDP beacons, <= ~10 s)
 *   HELLO <-> HELLO          versions, options, ROM/BIOS identity
 *   [ROM_REQ -> ROM_DATA*]   only if no identical local copy and the owner allows it
 *   STATE <-> STATE          current state of each player's GBA
 *   READY <-> READY          both sides hold everything (phase 1)
 *   INSTALLED <-> INSTALLED  both sides restored all states (phase 2)
 *   ... lockstep ...
 *   END_REQ -> END_ACK -> END_COMMIT    (menu opened, disabled, error)
 *
 * The visible GBA is frozen (frames repeated) only between its snapshot and
 * phase 2, because the peer must start from exactly that state. */
#define _GNU_SOURCE
#include "replica_net.h"

#ifdef GPSP_TWIN
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <dirent.h>
#include <time.h>
#include <unistd.h>
#include "pt_sha256.h"
#include "pt_version.h"

/* Link compatibility label (HELLO build=), compared byte for byte with the other console. It names the
 * link protocol + state layout, not the app version: 0.8.0 and 0.8.1 cores link with each other. Change it
 * only when the emulation or the state changes in a way two cores must agree on. */
#define PT_LINK_COMPAT "gpsp-pt0.7"
#include "pt_muos_link.h"
#include "pt_linkinfo.h"

#define RP_PROTO          2   /* v0.7: authenticated framing */
#define RP_MAGIC_TCP      0x50545253u   /* PTRS */
#define RP_MAGIC_BEACON   0x50545242u   /* PTRB */
#define RP_MAGIC_INPUT    0x50545249u   /* PTRI */
#define RP_MAGIC_NACK     0x5054524Eu   /* PTRN */

#define PORT_DISCOVERY    47772
#define PORT_SESSION      47773
#define PORT_INPUT        47774

#define SEARCH_MS         10000
#define RP_BEACON_ARMED   0x80000000u   /* beacon port field: sender is searching on purpose / at load */
#define PREPARE_MS        30000
#define PEER_SILENT_MS    3000
#define INPUT_STALL_MS    2500
#define LOCAL_PAUSE_MS    400
#define END_WAIT_MS       600
#define INPUT_DELAY       ((uint32_t)rp.delay)   /* negotiated per session */
#define INPUT_REDUNDANCY  12
#define TX_RING           1024
#define MAX_MSG           (1u << 20)
#define ROM_CHUNK         65536
#define RP_TAG            16                /* session_id(8) + truncated HMAC(8) */
#define MAX_ROM           (32u << 20)
#define MAX_STATE         (1u << 20)
#define FRAME_US          16743             /* 59.73 Hz */

enum { M_HELLO = 1, M_ROM_REQ, M_ROM_DATA, M_ROM_END, M_STATE, M_READY,
       M_INSTALLED, M_HASH, M_PING, M_END_REQ, M_END_ACK, M_END_COMMIT,
       M_ABORT, M_INPUT, M_USE_TCP,
       M_PROBE = 30, M_PROBE_ACK, M_BUFSET };

enum rp_phase { RP_IDLE, RP_SEARCH, RP_NEGOTIATE, RP_PREPARE, RP_INSTALL,
                RP_RUNNING, RP_ENDING };

/* ---- wire security ----------------------------------------------------- */
/* Key material comes from the PixelTether service (status.json, written after
 * pairing) and is never logged. Without it the link does not start. */
static struct {
  bool have;
  uint8_t key[32], id[8];
  uint64_t tx_seq, rx_seq;
  unsigned bad;
  char local_ip[64];
  bool qos;
  bool muos;               /* parameters came from the muOS link file */
  char muos_peer[16];
} sec;

static void hmac8(uint8_t dom, uint64_t seq, const void *a, size_t al,
                  const void *b, size_t bl, uint8_t out[8])
{
  uint8_t k[64], d[32], pre[9];
  pt_sha256 c;
  unsigned i;
  memset(k, 0, sizeof(k));
  memcpy(k, sec.key, 32);
  pre[0] = dom;
  for (i = 0; i < 8; i++)
    pre[1 + i] = (uint8_t)(seq >> (56 - 8 * i));
  for (i = 0; i < 64; i++) k[i] ^= 0x36;
  pt_sha256_init(&c);
  pt_sha256_update(&c, k, 64);
  pt_sha256_update(&c, pre, sizeof(pre));
  if (al) pt_sha256_update(&c, a, al);
  if (bl) pt_sha256_update(&c, b, bl);
  pt_sha256_final(&c, d);
  for (i = 0; i < 64; i++) k[i] ^= 0x36 ^ 0x5c;
  pt_sha256_init(&c);
  pt_sha256_update(&c, k, 64);
  pt_sha256_update(&c, d, 32);
  pt_sha256_final(&c, d);
  memcpy(out, d, 8);
}

static void tag_make(uint8_t dom, uint64_t seq, const void *a, size_t al,
                     const void *b, size_t bl, uint8_t tag[RP_TAG])
{
  memcpy(tag, sec.id, 8);
  hmac8(dom, seq, a, al, b, bl, tag + 8);
}

static bool tag_ok(uint8_t dom, uint64_t seq, const void *a, size_t al,
                   const void *b, size_t bl, const uint8_t tag[RP_TAG])
{
  uint8_t want[RP_TAG], diff = 0;
  unsigned i;
  if (!sec.have)
    return false;
  tag_make(dom, seq, a, al, b, bl, want);
  for (i = 0; i < RP_TAG; i++)
    diff |= want[i] ^ tag[i];       /* constant time */
  return diff == 0;
}

static bool unhex(const char *h, uint8_t *out, size_t n)
{
  size_t i;
  if (strlen(h) != 2 * n)
    return false;
  for (i = 0; i < n; i++) {
    unsigned v;
    if (sscanf(h + 2 * i, "%2x", &v) != 1)
      return false;
    out[i] = (uint8_t)v;
  }
  return true;
}

/* Upper bound for every message type; unknown types are protocol errors. */
static long max_len(unsigned t)
{
  switch (t) {
  case M_HELLO: return 4096;
  case M_ROM_DATA: return ROM_CHUNK;
  case M_STATE: return MAX_STATE;
  case M_HASH: return 16;
  case M_END_REQ: case M_END_ACK: case M_END_COMMIT: case M_BUFSET: return 4;
  case M_ABORT: case 100: return 1;
  case M_INPUT: return 16 + 2 * 12 /* INPUT_REDUNDANCY */;
  case M_PROBE: case M_PROBE_ACK: return 8;
  case M_ROM_REQ: case M_ROM_END: case M_READY: case M_INSTALLED: case M_PING:
  case M_USE_TCP: case 101: return 0;
  default: return -1;
  }
}

/* exports of the visible instance (libretro.c) */
size_t retro_gpsp_twin_state_size(void);
bool retro_gpsp_twin_save(void *, size_t);
void retro_gpsp_twin_identity(char *bios, size_t blen, char *bios_avail, size_t alen,
                              char *drc, size_t dlen, char *engine, size_t elen);
bool retro_gpsp_twin_session_overrides(int builtin_bios, int interpreter);
const char *retro_gpsp_twin_option(const char *key);
const char *retro_gpsp_twin_link_method(void);
void twin_rfu_set_session(int on);
void retro_gpsp_twin_describe(const void *state, char *out, size_t len);

static const char *const kEmuOptions[] = {
  "gpsp_drc", "gpsp_bios", "gpsp_rtc", "gpsp_rumble", "gpsp_sound_rate",
  "gpsp_sprlim", "gpsp_turbo_period", "gpsp_boot_mode", NULL };

struct hello {
  unsigned proto, state_size;
  uint64_t nonce;
  char build[64], engine[16], drc[16], bios[80], bios_avail[80];
  char version[24];        /* app version (informational; empty from cores before 0.8.1) */
  char link[16];           /* link method: "rfu" (Wireless Adapter) or "cable"; empty before core 1.1.0 = cable */
  char rom_sha[72], rom_name[128];
  uint64_t rom_size;
  int share;
  unsigned port_base;
  int force_interp;
  int buf;                 /* gpsp_link_buffer: 0..3, -1 = auto */
  char opts[16][2][48];
  unsigned nopts;
};

static struct {
  /* set by the main thread */
  char path[4096];
  retro_environment_t env;
  bool spanish;
  bool rfu;                /* agreed link method of the current session */

  pthread_mutex_t lock;
  pthread_t thread;
  bool thread_up;
  volatile int stop_req;
  char stop_reason[64];
  volatile int start_req;
  volatile enum rp_phase phase;

  /* main <-> net handshakes (guarded by lock) */
  bool want_snapshot, have_snapshot, frozen;
  volatile bool waiting;   /* user armed "Start Link Connection": frozen, searching without limit */
  volatile bool no_link;   /* waiting, but no link source yet (no PixelTether session, no muOS link) */
  volatile int no_link_reason;   /* PT_LI_*: why there is no link source (pt_linkinfo.h) */
  unsigned wait_tick;
  bool wait_shown_nolink;
  int wait_shown_reason;
  volatile bool fatal;     /* this session failed for a real incompatibility (either side) */
  uint8_t *own_state;
  bool want_install, install_done, install_ok;
  bool overrides_applied;
  int ov_builtin_bios, ov_interp;
  bool force_interp, engine_retry;   /* one automatic retry */

  /* messages for the main thread */
  char msg[4][160];
  unsigned msg_frames[4];
  unsigned nmsg;

  volatile int64_t last_run_us;

  /* net thread state */
  int tcp, udp, beacon, listener;
  struct sockaddr_in peer_addr;
  uint32_t session;
  unsigned my_side;
  uint64_t nonce;
  struct hello me, peer;
  uint8_t *peer_state;
  int rom_fd;
  char peer_rom_path[4096];
  uint64_t rom_rx;
  pt_sha256 rom_ctx;
  bool peer_ready, peer_installed, i_installed, use_tcp_inputs;
  int64_t last_rx_us, last_ping_us, last_input_rx_us, last_nack_us;
  uint32_t rx_next;
  pthread_mutex_t tx_lock;
  uint16_t tx_mask[TX_RING];
  uint32_t tx_frame[TX_RING];
  uint32_t tx_latest;
  bool tx_any;
  uint32_t rx_have[TX_RING];
  unsigned port_base, peer_port_base;
  char peer_override[64];
  char save_dir[1024];     /* frontend save directory (divergence dump fallback) */
  bool restore_overrides;
  int my_buf;              /* option read on the main thread */
  unsigned delay;          /* input delay of the running session */
} rp = { .lock = PTHREAD_MUTEX_INITIALIZER, .tx_lock = PTHREAD_MUTEX_INITIALIZER,
         .tcp = -1, .udp = -1, .beacon = -1, .listener = -1, .rom_fd = -1,
         .my_buf = 2, .delay = 2 };

static int64_t now_ms(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int64_t now_us(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (int64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

/* ---- user messages (shown by the main thread) ------------------------- */

enum { T_SEARCH, T_NOTFOUND, T_CONNECTED, T_DISCONNECTED, T_PREPARING,
       T_INCOMPATIBLE, T_NO_ROM, T_LOW_MEMORY, T_FAILED, T_NEED_MODE, T_ALREADY, T_CANCELLED, T_WAITING,
       T_WAIT_NOLINK, T_RETRY, T_WAIT_NOSERVICE, T_WAIT_LOST, T_WAIT_UNTRUSTED, T_LINK_METHOD };

static const char *text(unsigned id)
{
  static const char *en[] = {
    "Searching for connection...", "Connection not found.",
    "Cable Link connected.", "Cable Link disconnected. Normal controls restored.",
    "Preparing Cable Link...", "The other console is not compatible.",
    "The other game is not available on this console.",
    "Insufficient memory for replicated Cable Link.", "Cable Link could not start.",
    "Set Link Cable Mode to Two local GBAs first", "Already linked", "Link cancelled",
    "Waiting for the other console... Choose Start Link Connection or press R2 on the other console too. R2 = cancel.",
    "No link yet: connect both consoles in PixelTether first. Waiting for the other console... R2 = cancel.",
    "Cable Link could not start. Trying again... R2 = cancel.",
    "No link yet: PixelTether is not running. Open PixelTether and connect both consoles. Waiting for the other console... R2 = cancel.",
    "No link yet: the link was lost. Reconnect both consoles in PixelTether. Waiting for the other console... R2 = cancel.",
    "No link yet: PixelTether is linked but this core cannot read the session (see core-gpsp.log). Waiting... R2 = cancel.",
    "The consoles use different link methods: set Link Cable Mode to the same value on both (Two local GBAs, or Two local GBAs (Wireless Adapter); the adapter needs core 1.1.0 on both)." };
  static const char *es[] = {
    "Buscando conexión...", "Conexión no encontrada.",
    "Cable Link conectado.", "Cable Link desconectado. Funciones normales restauradas.",
    "Preparando Cable Link...", "La otra consola no es compatible.",
    "El juego de la otra consola no está disponible en esta.",
    "Memoria insuficiente para iniciar Cable Link replicado.", "No se pudo iniciar Cable Link.",
    "Primero pon Link Cable Mode en Two local GBAs", "Ya conectado", "Enlace cancelado",
    "Esperando a la otra consola... Elige Start Link Connection o pulsa R2 también en la otra consola. R2 = cancelar.",
    "Aún no hay enlace: conecta primero ambas consolas en PixelTether. Esperando a la otra consola... R2 = cancelar.",
    "No se pudo iniciar Cable Link. Reintentando... R2 = cancelar.",
    "Aún no hay enlace: PixelTether no está en marcha. Abre PixelTether y conecta ambas consolas. Esperando a la otra consola... R2 = cancelar.",
    "Aún no hay enlace: se perdió el enlace. Vuelve a conectar ambas consolas en PixelTether. Esperando a la otra consola... R2 = cancelar.",
    "Aún no hay enlace: PixelTether está enlazado pero este core no puede leer la sesión (ver core-gpsp.log). Esperando... R2 = cancelar.",
    "Las consolas usan métodos de enlace distintos: pon el mismo Link Cable Mode en ambas (Two local GBAs, o Two local GBAs (Wireless Adapter); el adaptador necesita el core 1.1.0 en ambas)." };
  return rp.spanish ? es[id] : en[id];
}

static void post(unsigned id)
{
  pthread_mutex_lock(&rp.lock);
  if (rp.nmsg < 4) {
    snprintf(rp.msg[rp.nmsg], sizeof(rp.msg[0]), "%s", text(id));
    rp.msg_frames[rp.nmsg] = (id == T_SEARCH || id == T_PREPARING) ? 600 : 240;
    rp.nmsg++;
  }
  pthread_mutex_unlock(&rp.lock);
}

/* With the logs turned on: core-gpsp.log in the PixelTether state directory (capped, see
 * pt_linkinfo.h) and the frontend log; stderr too with PIXELTETHER_DEBUG. */
static void logf_(const char *fmt, ...)
{
  char line[600];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(line, sizeof(line), fmt, ap);
  va_end(ap);
  if (getenv("PIXELTETHER_DEBUG"))
    fprintf(stderr, "[pt %u] %s\n", rp.port_base, line);
  pt_li_file_line(line);
  if (pt_li_hook)
    pt_li_hook(line);
}

/* For the other files of the core (libretro.c, twin_host.c). */
void replica_log_line(const char *fmt, ...)
{
  char line[600];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(line, sizeof(line), fmt, ap);
  va_end(ap);
  logf_("%s", line);
}

static retro_log_printf_t rp_log_cb;
static void rp_log_hook(const char *line)
{
  if (rp_log_cb)
    rp_log_cb(RETRO_LOG_INFO, "[gpSP link] %s\n", line);
}

/* ---- configuration ---------------------------------------------------- */

static bool env_var(const char *key, char *out, size_t len)
{
  struct retro_variable v = { key, NULL };
  if (rp.env && rp.env(RETRO_ENVIRONMENT_GET_VARIABLE, &v) && v.value) {
    snprintf(out, len, "%s", v.value);
    return true;
  }
  return false;
}

/* Link info from the PixelTether service: linkd's link.sock first, else
 * status.json + session.json (trust rule and logging in pt_linkinfo.h).
 * Session secrets are only in the document when they can be trusted. */
static bool status_value(const char *key, char *out, size_t len)
{
  char doc[PT_LI_DOC];
  pt_li_get(doc, sizeof(doc));
  bool ok = pt_li_value(doc, key, out, len);
  memset(doc, 0, sizeof(doc));
  return ok;
}

static bool session_value(const char *key, char *out, size_t len)
{
  return status_value(key, out, len);
}

/* Read link info for phone-room mode (uses the single pt_linkinfo.h instance). */
bool replica_read_link_phone(char *peer_ip, size_t ip_len, int *server_port,
                             char *sid_hex, size_t sid_len,
                             char *key_hex, size_t key_len,
                             char *peer_kind, size_t kind_len,
                             char *name, size_t name_len)
{
  char doc[PT_LI_DOC];
  struct pt_li_phone_info info;
  pt_li_invalidate();
  if (pt_li_get(doc, sizeof(doc)) != PT_LI_LINKED) {
    memset(doc, 0, sizeof(doc));
    return false;
  }
  pt_li_phone_extract(doc, &info);
  memset(doc, 0, sizeof(doc));
  if (peer_ip && ip_len) snprintf(peer_ip, ip_len, "%s", info.peer_ip);
  if (server_port) *server_port = info.server_port;
  if (sid_hex && sid_len) snprintf(sid_hex, sid_len, "%s", info.session_id);
  if (key_hex && key_len) snprintf(key_hex, key_len, "%s", info.session_key);
  if (peer_kind && kind_len) snprintf(peer_kind, kind_len, "%s", info.peer_kind);
  if (name && name_len) snprintf(name, name_len, "%s", info.device_name);
  memset(&info, 0, sizeof(info));
  return true;
}

/* ROM sharing is ON by default (the receiver keeps the ROM in RAM only, a memfd).
 * Off if the core option says "disabled" or env/status explicitly say false/0/no. */
static bool allow_rom_share(void)
{
  char v[16];
  if (env_var("gpsp_link_rom_share", v, sizeof(v)) && !strcmp(v, "disabled"))
    return false;
  if (env_var("pixeltether_rom_share", v, sizeof(v)) || status_value("rom_share", v, sizeof(v)))
    return !(!strcmp(v, "false") || !strcmp(v, "0") || !strcmp(v, "no"));
  return true;
}

/* Transfer progress, about 2 updates a second, through the message queue. */
static void post_progress(bool sending, uint64_t done, uint64_t total)
{
  static int64_t last;
  const int64_t t = now_ms();
  if (done < total && t - last < 500)
    return;
  last = t;
  const unsigned pct = total ? (unsigned)(done * 100 / total) : 100;
  char m[96];
  if (rp.spanish)
    snprintf(m, sizeof(m), sending ? "Enviando juego... %u%%" : "Recibiendo juego de la otra consola... %u%%", pct);
  else
    snprintf(m, sizeof(m), sending ? "Sending game... %u%%" : "Receiving game from the other console... %u%%", pct);
  pthread_mutex_lock(&rp.lock);
  if (rp.nmsg < 4) {
    snprintf(rp.msg[rp.nmsg], sizeof(rp.msg[0]), "%s", m);
    rp.msg_frames[rp.nmsg] = 60;
    rp.nmsg++;
  }
  pthread_mutex_unlock(&rp.lock);
}

/* ---- memory check ----------------------------------------------------- */

static uint64_t mem_available(void)
{
  FILE *f = fopen("/proc/meminfo", "r");
  char line[128];
  uint64_t kb = 0;
  if (!f)
    return 0;
  while (fgets(line, sizeof(line), f))
    if (sscanf(line, "MemAvailable: %llu kB", (unsigned long long *)&kb) == 1)
      break;
  fclose(f);
  return kb * 1024;
}

/* ---- hashing helpers -------------------------------------------------- */

static bool sha_file(const char *path, char hex[65], uint64_t *size)
{
  FILE *f = fopen(path, "rb");
  if (!f)
    return false;
  pt_sha256 s;
  pt_sha256_init(&s);
  uint8_t buf[65536];
  size_t n;
  uint64_t total = 0;
  while ((n = fread(buf, 1, sizeof(buf), f)) > 0) {
    pt_sha256_update(&s, buf, n);
    total += n;
  }
  fclose(f);
  uint8_t d[32];
  pt_sha256_final(&s, d);
  pt_hex(d, 32, hex);
  if (size)
    *size = total;
  return true;
}

/* Look for an identical copy of the peer's ROM next to ours. */
static bool find_local_rom(const char *sha, uint64_t size, char *out, size_t len)
{
  char dir[4096];
  snprintf(dir, sizeof(dir), "%s", rp.path);
  char *slash = strrchr(dir, '/');
  if (!slash)
    return false;
  *slash = 0;
  DIR *d = opendir(dir);
  if (!d)
    return false;
  struct dirent *e;
  unsigned seen = 0;
  bool found = false;
  while (!found && (e = readdir(d)) && seen < 400) {
    char p[4096 + 260];
    struct stat st;
    snprintf(p, sizeof(p), "%s/%s", dir, e->d_name);
    if (stat(p, &st) || !S_ISREG(st.st_mode) || (uint64_t)st.st_size != size)
      continue;
    seen++;
    char hex[65];
    if (sha_file(p, hex, NULL) && !strcmp(hex, sha)) {
      snprintf(out, len, "%s", p);
      found = true;
    }
  }
  closedir(d);
  return found;
}

/* ---- framing ---------------------------------------------------------- */

static int pump_tcp(void);

/* drain: while the socket is full, also read what the peer sends into the receive buffer (only from the
 * network thread, which owns that buffer). Needed when both consoles send a large message at the same time
 * (the state swap: ~544 KiB each way): on a path with small buffers (USB relay, utun) two blocked senders
 * that never read would wait for each other. */
static bool write_all_ex(int fd, const void *buf, size_t len, bool drain)
{
  const uint8_t *p = buf;
  while (len) {
    ssize_t n = send(fd, p, len, MSG_NOSIGNAL);
    if (n < 0) {
      if (errno == EINTR) continue;
      if (errno == EAGAIN) {
        struct pollfd pf = { fd, (short)(POLLOUT | (drain ? POLLIN : 0)), 0 };
        if (poll(&pf, 1, 100) > 0 && drain && (pf.revents & POLLIN) && pump_tcp() < 0)
          return false;
        continue;
      }
      return false;
    }
    p += n;
    len -= (size_t)n;
  }
  return true;
}

static bool write_all(int fd, const void *buf, size_t len)
{
  return write_all_ex(fd, buf, len, false);
}

static bool send_msg_ex(unsigned type, const void *data, uint32_t len, bool drain)
{
  uint32_t h[4] = { htonl(RP_MAGIC_TCP), htonl(type), htonl(rp.session), htonl(len) };
  uint8_t tag[RP_TAG];
  bool ok;
  if (rp.tcp < 0 || !sec.have)
    return false;
  pthread_mutex_lock(&rp.tx_lock);
  tag_make('T', sec.tx_seq++, h, sizeof(h), data, len, tag);
  ok = write_all_ex(rp.tcp, h, sizeof(h), drain) && (!len || write_all_ex(rp.tcp, data, len, drain)) &&
       write_all_ex(rp.tcp, tag, RP_TAG, drain);
  pthread_mutex_unlock(&rp.tx_lock);
  return ok;
}

static bool send_msg(unsigned type, const void *data, uint32_t len)
{
  return send_msg_ex(type, data, len, false);
}

/* Incremental receive buffer for the TCP stream. */
static struct { uint8_t *buf; size_t have, cap; } rx;

static int pump_tcp(void)
{
  if (rx.cap - rx.have < 65536) {
    size_t ncap = rx.cap ? rx.cap * 2 : 262144;
    if (ncap > MAX_MSG + 65536 + 16 + RP_TAG) ncap = MAX_MSG + 65536 + 16 + RP_TAG;
    if (ncap > rx.cap) {
      uint8_t *nb = realloc(rx.buf, ncap);
      if (!nb) return -1;
      rx.buf = nb;
      rx.cap = ncap;
    }
  }
  ssize_t n = recv(rp.tcp, rx.buf + rx.have, rx.cap - rx.have, MSG_DONTWAIT);
  if (n == 0)
    return -1;
  if (n < 0)
    return (errno == EAGAIN || errno == EINTR) ? 0 : -1;
  rx.have += (size_t)n;
  rp.last_rx_us = now_us();
  return 1;
}

/* Returns 1 with a message, 0 if incomplete, -1 on protocol error. */
static int next_msg(unsigned *type, uint8_t **data, uint32_t *len)
{
  if (rx.have < 16)
    return 0;
  uint32_t h[4];
  memcpy(h, rx.buf, 16);
  const uint32_t l = ntohl(h[3]);
  const long lim = max_len(ntohl(h[1]));
  if (ntohl(h[0]) != RP_MAGIC_TCP || lim < 0 || l > (uint32_t)lim) {
    sec.bad++;
    logf_("rejected frame: type %u len %u", ntohl(h[1]), l);
    return -1;                       /* the stream cannot be resynchronised */
  }
  if (rx.have < 16 + l + RP_TAG)
    return 0;
  if (!tag_ok('T', sec.rx_seq, rx.buf, 16, rx.buf + 16, l, rx.buf + 16 + l)) {
    sec.bad++;
    logf_("rejected frame: bad authentication tag (type %u)", ntohl(h[1]));
    return -1;
  }
  if (rp.session && ntohl(h[2]) != rp.session && ntohl(h[1]) != M_HELLO) {
    sec.bad++;
    return -1;
  }
  sec.rx_seq++;
  *type = ntohl(h[1]);
  *data = rx.buf + 16;
  *len = l;
  return 1;
}

static void consume_msg(uint32_t len)
{
  memmove(rx.buf, rx.buf + 16 + len + RP_TAG, rx.have - 16 - len - RP_TAG);
  rx.have -= 16 + len + RP_TAG;
}

/* ---- HELLO ------------------------------------------------------------ */

/* the core-version string the updater reads from the .so; logged at every HELLO so it is never dropped */
const char pt_core_id[] __attribute__((used)) = PT_CORE_ID;

static void build_hello(struct hello *h)
{
  memset(h, 0, sizeof(*h));
  logf_("core: %s", pt_core_id);
  h->proto = RP_PROTO;
  h->state_size = (unsigned)retro_gpsp_twin_state_size();
  h->nonce = rp.nonce;
  snprintf(h->build, sizeof(h->build), PT_LINK_COMPAT "/state%u", h->state_size);
  snprintf(h->version, sizeof(h->version), "%s", PT_APP_VERSION);
  h->buf = rp.my_buf;
  retro_gpsp_twin_identity(h->bios, sizeof(h->bios), h->bios_avail, sizeof(h->bios_avail),
                           h->drc, sizeof(h->drc), h->engine, sizeof(h->engine));
  sha_file(rp.path, h->rom_sha, &h->rom_size);
  const char *b = strrchr(rp.path, '/');
  snprintf(h->rom_name, sizeof(h->rom_name), "%s", b ? b + 1 : rp.path);
  h->share = allow_rom_share();
  h->force_interp = rp.force_interp;
  snprintf(h->link, sizeof(h->link), "%s", retro_gpsp_twin_link_method());
  for (unsigned i = 0; kEmuOptions[i] && h->nopts < 16; i++) {
    const char *v = retro_gpsp_twin_option(kEmuOptions[i]);
    if (v) {
      snprintf(h->opts[h->nopts][0], 48, "%s", kEmuOptions[i]);
      snprintf(h->opts[h->nopts][1], 48, "%s", v);
      h->nopts++;
    }
  }
}

static size_t hello_text(const struct hello *h, char *out, size_t len)
{
  size_t n = (size_t)snprintf(out, len,
    "proto=%u\nnonce=%llu\nbuild=%s\nengine=%s\ndrc=%s\nbios=%s\nbios_avail=%s\n"
    "rom_sha=%s\nrom_size=%llu\nrom_name=%s\nshare=%d\nstate_size=%u\nforce_interp=%d\nbuf=%d\nversion=%s\nlink=%s\n",
    h->proto, (unsigned long long)h->nonce, h->build, h->engine, h->drc, h->bios,
    h->bios_avail, h->rom_sha, (unsigned long long)h->rom_size, h->rom_name,
    h->share, h->state_size, h->force_interp, h->buf, h->version, h->link);
  for (unsigned i = 0; i < h->nopts && n < len; i++)
    n += (size_t)snprintf(out + n, len - n, "opt.%s=%s\n", h->opts[i][0], h->opts[i][1]);
  return n < len ? n : len;
}

static void parse_hello(const char *t, size_t len, struct hello *h)
{
  memset(h, 0, sizeof(*h));
  h->buf = 2;
  char line[256];
  size_t i = 0;
  while (i < len) {
    size_t k = 0;
    while (i < len && t[i] != '\n' && k + 1 < sizeof(line)) line[k++] = t[i++];
    line[k] = 0;
    i++;
    char *eq = strchr(line, '=');
    if (!eq) continue;
    *eq = 0;
    const char *key = line, *val = eq + 1;
#define S(f) else if (!strcmp(key, #f)) snprintf(h->f, sizeof(h->f), "%s", val)
    if (!strcmp(key, "proto")) h->proto = (unsigned)strtoul(val, NULL, 10);
    else if (!strcmp(key, "nonce")) h->nonce = strtoull(val, NULL, 10);
    else if (!strcmp(key, "rom_size")) h->rom_size = strtoull(val, NULL, 10);
    else if (!strcmp(key, "share")) h->share = atoi(val);
    else if (!strcmp(key, "force_interp")) h->force_interp = atoi(val);
    else if (!strcmp(key, "buf")) {
      h->buf = atoi(val);
      if (h->buf < -1 || h->buf > 3) h->buf = 2;
    }
    else if (!strcmp(key, "state_size")) h->state_size = (unsigned)strtoul(val, NULL, 10);
    else if (!strcmp(key, "port_base")) h->port_base = (unsigned)strtoul(val, NULL, 10);
    S(build); S(engine); S(drc); S(bios); S(bios_avail); S(rom_sha); S(rom_name); S(version); S(link);
    else if (!strncmp(key, "opt.", 4) && h->nopts < 16) {
      snprintf(h->opts[h->nopts][0], 48, "%s", key + 4);
      snprintf(h->opts[h->nopts][1], 48, "%s", val);
      h->nopts++;
    }
#undef S
  }
}

/* ---- sockets ---------------------------------------------------------- */

static void close_fd(int *fd)
{
  if (*fd >= 0) close(*fd);
  *fd = -1;
}

static void bind_addr(struct sockaddr_in *a, unsigned port)
{
  memset(a, 0, sizeof(*a));
  a->sin_family = AF_INET;
  a->sin_port = htons(port);
  if (!sec.local_ip[0] || inet_pton(AF_INET, sec.local_ip, &a->sin_addr) != 1)
    a->sin_addr.s_addr = htonl(INADDR_ANY);
}

static void set_qos(int fd)
{
  int tos = 0xB8, prio = 6;          /* DSCP EF; best effort if refused */
  if (!sec.qos || fd < 0)
    return;
  setsockopt(fd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
  setsockopt(fd, SOL_SOCKET, SO_PRIORITY, &prio, sizeof(prio));
}

static int udp_bind(unsigned port, bool broadcast)
{
  int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
  int one = 1;
  if (fd < 0) return -1;
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  if (broadcast && !sec.local_ip[0])
    setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &one, sizeof(one));
  struct sockaddr_in a;
  bind_addr(&a, port);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a))) { close(fd); return -1; }
  set_qos(fd);
  fcntl(fd, F_SETFL, O_NONBLOCK);
  return fd;
}

static int tcp_listen(unsigned port)
{
  int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
  int one = 1;
  if (fd < 0) return -1;
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in a;
  bind_addr(&a, port);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || listen(fd, 2)) { close(fd); return -1; }
  fcntl(fd, F_SETFL, O_NONBLOCK);
  return fd;
}

static void tune_tcp(int fd)
{
  int one = 1;
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  set_qos(fd);
  fcntl(fd, F_SETFL, O_NONBLOCK);
}

/* ---- inputs ----------------------------------------------------------- */

static void send_input_packet(uint32_t newest)
{
  uint8_t pkt[16 + INPUT_REDUNDANCY * 2 + RP_TAG];
  uint32_t first = newest + 1 >= INPUT_REDUNDANCY ? newest + 1 - INPUT_REDUNDANCY : 0;
  uint32_t count = 0;
  pthread_mutex_lock(&rp.tx_lock);
  for (uint32_t f = first; f <= newest; f++) {
    const unsigned i = f % TX_RING;
    if (rp.tx_frame[i] != f) { first = f + 1; count = 0; continue; }
    uint16_t m = htons(rp.tx_mask[i]);
    memcpy(pkt + 16 + count * 2, &m, 2);
    count++;
  }
  pthread_mutex_unlock(&rp.tx_lock);
  if (!count)
    return;
  uint32_t h[4] = { htonl(RP_MAGIC_INPUT), htonl(rp.session),
                    htonl((rp.my_side << 16) | count), htonl(first) };
  memcpy(pkt, h, 16);
  if (rp.use_tcp_inputs) {
    send_msg(M_INPUT, pkt, 16 + count * 2);
  } else if (rp.udp >= 0) {
    struct sockaddr_in to = rp.peer_addr;
    to.sin_port = htons((rp.peer.port_base ? rp.peer.port_base : PORT_DISCOVERY) + 2);
    tag_make('U', 0, pkt, 16 + count * 2, NULL, 0, pkt + 16 + count * 2);
    sendto(rp.udp, pkt, 16 + count * 2 + RP_TAG, MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));
  }
}

static void net_send_input(void *ctx, unsigned side, uint32_t frame, uint16_t mask)
{
  (void)ctx; (void)side;
  const unsigned i = frame % TX_RING;
  pthread_mutex_lock(&rp.tx_lock);
  rp.tx_frame[i] = frame;
  rp.tx_mask[i] = mask;
  rp.tx_latest = frame;
  rp.tx_any = true;
  pthread_mutex_unlock(&rp.tx_lock);
  /* Before the peer confirmed its install the packets would be dropped
   * there; they stay in the ring and are flushed on INSTALLED. */
  if (rp.peer_installed)
    send_input_packet(frame);
}

static void net_send_hash(void *ctx, unsigned side, uint32_t frame, uint64_t hash)
{
  (void)ctx;
  uint32_t p[4] = { htonl(side), htonl(frame), htonl((uint32_t)(hash >> 32)), htonl((uint32_t)hash) };
  send_msg(M_HASH, p, sizeof(p));
}

static void handle_input_packet(const uint8_t *p, size_t len)
{
  if (len < 16)
    return;
  uint32_t h[4];
  memcpy(h, p, 16);
  if (ntohl(h[0]) != RP_MAGIC_INPUT || ntohl(h[1]) != rp.session)
    return;
  const unsigned side = ntohl(h[2]) >> 16, count = ntohl(h[2]) & 0xFFFF;
  const uint32_t first = ntohl(h[3]);
  if (side != (rp.my_side ^ 1) || count > INPUT_REDUNDANCY || len != 16 + count * 2u) {
    sec.bad++;
    return;
  }
  for (unsigned i = 0; i < count; i++) {
    uint16_t m;
    memcpy(&m, p + 16 + i * 2, 2);
    const uint32_t f = first + i;
    /* Duplicates and frames already consumed are ignored; frames that
     * arrive early (reordering) are kept and counted when the gap fills. */
    if ((int32_t)(f - rp.rx_next) >= 0 && (int32_t)(f - rp.rx_next) < TX_RING / 2 &&
        rp.rx_have[f % TX_RING] != f) {
      twin_host_push_remote(side, f, ntohs(m));
      rp.rx_have[f % TX_RING] = f;
    }
  }
  while (rp.rx_have[rp.rx_next % TX_RING] == rp.rx_next)
    rp.rx_next++;
  rp.last_input_rx_us = now_us();
}

static void send_nack(void)
{
  uint32_t p[3] = { htonl(RP_MAGIC_NACK), htonl(rp.session), htonl(rp.rx_next) };
  uint8_t pkt[12 + RP_TAG];
  if (rp.use_tcp_inputs || rp.udp < 0)
    return;
  memcpy(pkt, p, 12);
  tag_make('N', 0, pkt, 12, NULL, 0, pkt + 12);
  struct sockaddr_in to = rp.peer_addr;
  to.sin_port = htons((rp.peer.port_base ? rp.peer.port_base : PORT_DISCOVERY) + 2);
  sendto(rp.udp, pkt, sizeof(pkt), MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));
}

static void resend_from(uint32_t from)
{
  uint32_t latest;
  pthread_mutex_lock(&rp.tx_lock);
  latest = rp.tx_latest;
  pthread_mutex_unlock(&rp.tx_lock);
  if ((int32_t)(latest - from) < 0 || latest - from > TX_RING / 2)
    return;
  for (uint32_t f = from + INPUT_REDUNDANCY - 1; ; f += INPUT_REDUNDANCY) {
    send_input_packet((int32_t)(f - latest) > 0 ? latest : f);
    if ((int32_t)(f - latest) >= 0)
      break;
  }
}

/* ---- main-thread handshakes ------------------------------------------- */

static bool wait_main(bool *flag, int64_t deadline)
{
  for (;;) {
    pthread_mutex_lock(&rp.lock);
    bool done = *flag;
    pthread_mutex_unlock(&rp.lock);
    if (done) return true;
    if (rp.stop_req || now_ms() > deadline) return false;
    usleep(2000);
  }
}

static void unfreeze(void)
{
  pthread_mutex_lock(&rp.lock);
  rp.frozen = false;
  rp.want_snapshot = false;
  rp.want_install = false;
  pthread_mutex_unlock(&rp.lock);
}

/* ---- session teardown -------------------------------------------------- */

static void teardown(bool notify_user, const char *why)
{
  logf_("teardown: %s", why ? why : "-");
  twin_host_close(why);
  unfreeze();
  pthread_mutex_lock(&rp.lock);
  if (rp.overrides_applied) {
    rp.overrides_applied = false;
    rp.restore_overrides = true;   /* main thread restores BIOS/recompiler */
  }
  pthread_mutex_unlock(&rp.lock);
  close_fd(&rp.tcp);
  close_fd(&rp.udp);
  close_fd(&rp.rom_fd);
  free(rp.peer_state);
  rp.peer_state = NULL;
  pthread_mutex_lock(&rp.lock);
  free(rp.own_state);
  rp.own_state = NULL;
  rp.have_snapshot = false;
  pthread_mutex_unlock(&rp.lock);
  free(rx.buf);
  memset(&rx, 0, sizeof(rx));
  rp.session = 0;
  rp.peer_ready = rp.peer_installed = rp.i_installed = rp.use_tcp_inputs = false;
  rp.tx_any = false;
  memset(rp.tx_frame, 0xFF, sizeof(rp.tx_frame));
  if (notify_user)
    post(T_DISCONNECTED);
}

/* Reliable, idempotent end: REQ -> ACK -> COMMIT, bounded waits. */
static void end_session(const char *why)
{
  logf_("end_session: %s", why);
  rp.phase = RP_ENDING;
  twin_host_close(why);       /* our hidden GBA goes away immediately */
  uint32_t seq = htonl(1);
  send_msg(M_END_REQ, &seq, sizeof(seq));
  const int64_t deadline = now_ms() + END_WAIT_MS;
  bool acked = false;
  while (!acked && rp.tcp >= 0 && now_ms() < deadline) {
    struct pollfd pf = { rp.tcp, POLLIN, 0 };
    if (poll(&pf, 1, 20) > 0 && pump_tcp() < 0)
      break;
    unsigned t; uint8_t *d; uint32_t l;
    while (next_msg(&t, &d, &l) == 1) {
      if (t == M_END_ACK || t == M_END_REQ || t == M_END_COMMIT)
        acked = true;
      consume_msg(l);
    }
  }
  if (acked)
    send_msg(M_END_COMMIT, &seq, sizeof(seq));
  teardown(true, why);
  rp.phase = RP_IDLE;
}

static void peer_ended(void)
{
  uint32_t seq = htonl(1);
  twin_host_close("peer ended");
  send_msg(M_END_ACK, &seq, sizeof(seq));
  const int64_t deadline = now_ms() + END_WAIT_MS;
  while (rp.tcp >= 0 && now_ms() < deadline) {
    struct pollfd pf = { rp.tcp, POLLIN, 0 };
    if (poll(&pf, 1, 20) > 0 && pump_tcp() < 0)
      break;
    unsigned t; uint8_t *d; uint32_t l;
    bool commit = false;
    while (next_msg(&t, &d, &l) == 1) {
      if (t == M_END_COMMIT) commit = true;
      else if (t == M_END_REQ) send_msg(M_END_ACK, &seq, sizeof(seq));
      consume_msg(l);
    }
    if (commit) break;
  }
  teardown(true, "peer ended");
  rp.phase = RP_IDLE;
}

/* ---- discovery -------------------------------------------------------- */

/* Key, id, local address and QoS flag from the service (env overrides for tests). */
static bool load_security(void)
{
  char k[80] = "", id[40] = "", q[16] = "";
  const char *e;
  memset(&sec, 0, sizeof(sec));
  if ((e = getenv("PIXELTETHER_SESSION_KEY")) && *e) snprintf(k, sizeof(k), "%s", e);
  else session_value("session_key", k, sizeof(k));
  if ((e = getenv("PIXELTETHER_SESSION_ID")) && *e) snprintf(id, sizeof(id), "%s", e);
  else session_value("session_id", id, sizeof(id));
  if ((e = getenv("PIXELTETHER_LOCAL_IP")) && *e) snprintf(sec.local_ip, sizeof(sec.local_ip), "%s", e);
  else status_value("local_ip", sec.local_ip, sizeof(sec.local_ip));
  if ((e = getenv("PIXELTETHER_QOS")) && *e) snprintf(q, sizeof(q), "%s", e);
  else status_value("qos", q, sizeof(q));
  sec.qos = !strcmp(q, "1") || !strcmp(q, "true");
  sec.have = unhex(k, sec.key, 32) && unhex(id, sec.id, 8);
  memset(k, 0, sizeof(k));
  /* Fallback: no usable PixelTether session (absent, incomplete, or the
   * service says it is not connected) -> muOS Device Link file. */
  {
    char st[24] = "";
    bool stale = sec.have && status_value("state", st, sizeof(st)) && strcmp(st, "connected");
    pt_muos_link ml;
    if ((!sec.have || stale) && pt_muos_get(&ml)) {
      memset(&sec, 0, sizeof(sec));
      memcpy(sec.key, ml.key, 32);
      memcpy(sec.id, ml.id, 8);
      snprintf(sec.local_ip, sizeof(sec.local_ip), "%s", ml.local_ip);
      snprintf(sec.muos_peer, sizeof(sec.muos_peer), "%s", ml.peer_ip);
      sec.muos = true;
      sec.have = true;
      logf_("using muOS Device Link: %s -> %s (%s)", ml.local_ip, ml.peer_ip, ml.host ? "host" : "guest");
    }
  }
  return sec.have;
}

#define WAIT_POLL_MS 1000

/* Sleep up to ms, waking early on stop or when the wait is cancelled. */
static void nap_ms(int ms, bool while_waiting)
{
  for (int i = 0; i < ms / 50 && !rp.stop_req && (!while_waiting || rp.waiting); i++)
    usleep(50000);
}

/* While waiting, the link source is re-read every WAIT_POLL_MS: a session
 * that ends, appears or changes key restarts the search with the new one. */
static bool link_source_changed(void)
{
  const unsigned bad = sec.bad;
  uint8_t key[32], id[8];
  char lip[sizeof(sec.local_ip)];
  memcpy(key, sec.key, 32);
  memcpy(id, sec.id, 8);
  memcpy(lip, sec.local_ip, sizeof(lip));
  const bool ok = load_security();
  const bool changed = !ok || memcmp(key, sec.key, 32) || memcmp(id, sec.id, 8) ||
                       strcmp(lip, sec.local_ip);
  memset(key, 0, sizeof(key));
  sec.bad = bad;
  return changed;
}

/* 1 linked socket up, 0 gave up (automatic search), -1 retry (user is waiting). */
static int discover_once(void)
{
  char peer_ip[64] = "";
  /* No session: if a muOS link file exists, wait for the cable/pairing,
   * re-reading it every PT_MUOS_RECHECK_MS (hot-plug), within the search window.
   * A user-armed wait never gives up for lack of link info: it polls every
   * WAIT_POLL_MS and the waiting notice tells the user to connect in PixelTether. */
  int64_t wait_until = now_ms() + SEARCH_MS;
  while (!load_security()) {
    if (rp.stop_req)
      return 0;
    rp.no_link_reason = pt_li_last();
    if (rp.waiting) {
      if (!rp.no_link)
        logf_("waiting: no link source yet (%s; no muOS Device Link either)", pt_li_reason_name(rp.no_link_reason));
      rp.no_link = true;
      nap_ms(WAIT_POLL_MS, true);
      continue;
    }
    if (!pt_muos_candidate() || now_ms() >= wait_until) {
      logf_("no paired session key (%s): link not started", pt_li_reason_name(rp.no_link_reason));
      return 0;
    }
    nap_ms(PT_MUOS_RECHECK_MS, false);
  }
  if (rp.no_link)
    logf_("waiting: link source found");
  rp.no_link = false;
  logf_("link source: %s, local %s, %s", sec.muos ? "muOS Device Link" : "PixelTether session",
        sec.local_ip[0] ? sec.local_ip : "-", sec.qos ? "qos" : "no qos");
  bool have_hint = rp.peer_override[0] || sec.muos || status_value("peer_ip", peer_ip, sizeof(peer_ip));
  if (sec.muos && !rp.peer_override[0])
    snprintf(peer_ip, sizeof(peer_ip), "%s", sec.muos_peer);
  if (rp.peer_override[0])
    snprintf(peer_ip, sizeof(peer_ip), "%s", rp.peer_override);

  rp.beacon = udp_bind(rp.port_base, true);
  rp.listener = tcp_listen(rp.port_base + 1);
  if (rp.beacon < 0 || rp.listener < 0) {
    logf_("cannot bind discovery ports");
    close_fd(&rp.beacon);
    close_fd(&rp.listener);
    return -1;                        /* retried only while waiting */
  }
  const int64_t deadline = now_ms() + SEARCH_MS;
  int64_t next_beacon = 0;
  struct sockaddr_in cand = { 0 };
  bool have_cand = false;
  uint64_t cand_nonce = 0;
  int64_t next_recheck = now_ms() + WAIT_POLL_MS;

  /* A user-armed wait has no time limit; the automatic search keeps its window. */
  while (!rp.stop_req && (rp.waiting || now_ms() < deadline) && rp.tcp < 0) {
    if (rp.waiting && now_ms() >= next_recheck) {
      next_recheck = now_ms() + WAIT_POLL_MS;
      if (link_source_changed()) {
        logf_("waiting: link source changed, searching again");
        close_fd(&rp.beacon);
        close_fd(&rp.listener);
        return -1;
      }
    }
    if (now_ms() >= next_beacon) {
      uint32_t b[5 + RP_TAG / 4] = { htonl(RP_MAGIC_BEACON), htonl(RP_PROTO),
                        htonl((uint32_t)(rp.nonce >> 32)), htonl((uint32_t)rp.nonce),
                        htonl(rp.port_base | RP_BEACON_ARMED) };   /* every beaconing console is armed */
      tag_make('B', 0, b, 20, NULL, 0, (uint8_t *)(b + 5));
      struct sockaddr_in to = { 0 };
      to.sin_family = AF_INET;
      to.sin_port = htons(rp.peer_port_base);
      if (have_hint && inet_pton(AF_INET, peer_ip, &to.sin_addr) == 1)
        sendto(rp.beacon, b, sizeof(b), 0, (struct sockaddr *)&to, sizeof(to));
      if (!rp.peer_override[0] && !sec.local_ip[0]) {
        to.sin_addr.s_addr = htonl(INADDR_BROADCAST);
        sendto(rp.beacon, b, sizeof(b), 0, (struct sockaddr *)&to, sizeof(to));
      }
      next_beacon = now_ms() + 250;
    }
    struct pollfd pf[2] = { { rp.beacon, POLLIN, 0 }, { rp.listener, POLLIN, 0 } };
    poll(pf, 2, 50);
    if (pf[0].revents & POLLIN) {
      uint32_t b[5 + RP_TAG / 4];
      struct sockaddr_in from;
      socklen_t fl = sizeof(from);
      ssize_t n = recvfrom(rp.beacon, b, sizeof(b), 0, (struct sockaddr *)&from, &fl);
      struct in_addr hint;
      const bool from_ok = !have_hint || inet_pton(AF_INET, peer_ip, &hint) != 1 ||
                           hint.s_addr == from.sin_addr.s_addr;
      if (n != sizeof(b) || !from_ok || !tag_ok('B', 0, b, 20, NULL, 0, (uint8_t *)(b + 5)))
        sec.bad += n > 0;
      else if (ntohl(b[0]) == RP_MAGIC_BEACON && ntohl(b[1]) == RP_PROTO &&
               (ntohl(b[4]) & RP_BEACON_ARMED)) {   /* pair only with an armed peer */
        uint64_t nn = ((uint64_t)ntohl(b[2]) << 32) | ntohl(b[3]);
        if (nn != rp.nonce) {
          cand = from;
          cand.sin_port = htons((unsigned)(ntohl(b[4]) & ~RP_BEACON_ARMED) + 1);
          cand_nonce = nn;
          have_cand = true;
        }
      }
    }
    if (pf[1].revents & POLLIN) {
      struct sockaddr_in from;
      socklen_t fl = sizeof(from);
      int fd = accept(rp.listener, (struct sockaddr *)&from, &fl);
      struct in_addr hint;
      if (fd >= 0 && have_hint && inet_pton(AF_INET, peer_ip, &hint) == 1 &&
          hint.s_addr != from.sin_addr.s_addr) {
        logf_("refused a connection from an unexpected address");
        close(fd);
        fd = -1;
      }
      if (fd >= 0) {
        rp.tcp = fd;
        rp.peer_addr = from;
        logf_("accepted session");
      }
    }
    /* The lower nonce connects; the other one waits for accept(). */
    if (rp.tcp < 0 && have_cand && rp.nonce < cand_nonce) {
      int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
      struct sockaddr_in me;
      bind_addr(&me, 0);
      if (fd >= 0 && sec.local_ip[0])
        bind(fd, (struct sockaddr *)&me, sizeof(me));
      if (fd >= 0 && connect(fd, (struct sockaddr *)&cand, sizeof(cand)) == 0) {
        rp.tcp = fd;
        rp.peer_addr = cand;
        logf_("connected session");
      } else if (fd >= 0) {
        close(fd);
      }
      have_cand = false;
    }
  }
  close_fd(&rp.beacon);
  close_fd(&rp.listener);
  if (rp.tcp < 0)
    return 0;
  tune_tcp(rp.tcp);
  return 1;
}

static bool discover(void)
{
  for (;;) {
    const int r = discover_once();
    if (r > 0)
      return true;
    if (rp.stop_req || !rp.waiting)
      return false;
    nap_ms(WAIT_POLL_MS, true);       /* waiting: never ends on its own */
  }
}

/* ---- negotiation & preparation ---------------------------------------- */

/* Everything the peer may send before the lockstep starts. All waits go
 * through pump(), so no message is ever dropped while waiting for another
 * one, and a ROM request is served whenever it arrives. */
static struct {
  bool hello, rom_status, peer_needs_rom, served, roms_ok, state, ready, installed;
  bool failed;
  bool receiving, rom_done;
  bool bufset, probes_done;
  uint32_t bufset_val;
  unsigned nprobe;
  int64_t rtt[8];
} pk;

static bool serve_rom(void)
{
  if (!rp.me.share)
    return false;
  FILE *f = fopen(rp.path, "rb");
  if (!f)
    return false;
  uint8_t *buf = malloc(ROM_CHUNK);
  size_t n;
  bool ok = buf != NULL;
  uint64_t sent = 0;
  while (ok && (n = fread(buf, 1, ROM_CHUNK, f)) > 0) {
    ok = send_msg(M_ROM_DATA, buf, (uint32_t)n);
    sent += n;
    post_progress(true, sent, rp.me.rom_size);
  }
  free(buf);
  fclose(f);
  return ok && send_msg(M_ROM_END, NULL, 0);
}

static void dispatch(unsigned t, const uint8_t *d, uint32_t l)
{
  switch (t) {
  case M_HELLO:
    parse_hello((const char *)d, l, &rp.peer);
    pk.hello = true;
    break;
  case M_ROM_REQ:
    if (!serve_rom())
      pk.failed = true;
    pk.served = true;
    break;
  case M_ROM_DATA:
    if (!pk.receiving || rp.rom_rx + l > rp.peer.rom_size ||
        write(rp.rom_fd, d, l) != (ssize_t)l)
      pk.failed = true;
    else {
      pt_sha256_update(&rp.rom_ctx, d, l);
      rp.rom_rx += l;
      post_progress(false, rp.rom_rx, rp.peer.rom_size);
    }
    break;
  case M_ROM_END:
    pk.receiving = false;
    pk.rom_done = true;
    break;
  case 100: /* ROM status */
    pk.rom_status = true;
    pk.peer_needs_rom = l >= 1 && d[0];
    break;
  case 101: /* peer has every ROM it needs */
    pk.roms_ok = true;
    break;
  case M_STATE:
    if (l == rp.peer.state_size && !rp.peer_state && (rp.peer_state = malloc(l)))
      memcpy(rp.peer_state, d, l), pk.state = true;
    else
      pk.failed = true;
    break;
  case M_READY: pk.ready = true; break;
  case M_INSTALLED: pk.installed = true; break;
  case M_ABORT:
    if (l >= 1 && d[0] == 'E')
      rp.force_interp = true;      /* the peer's hidden GBA has no recompiler */
    if (l >= 1 && d[0] == 'F')
      rp.fatal = true;             /* the peer hit a real incompatibility */
    pk.failed = true;
    break;
  case M_END_REQ:
    pk.failed = true;
    break;
  case M_PROBE:                      /* echo for the RTT measurement */
    send_msg(M_PROBE_ACK, d, l);
    break;
  case M_PROBE_ACK:
    if (l == 8 && pk.nprobe < 8) {
      uint64_t t0;
      memcpy(&t0, d, 8);
      pk.rtt[pk.nprobe++] = now_us() - (int64_t)t0;
      if (pk.nprobe >= 5)
        pk.probes_done = true;
    }
    break;
  case M_BUFSET:
    if (l == 4) {
      uint32_t v;
      memcpy(&v, d, 4);
      pk.bufset_val = ntohl(v);
      pk.bufset = pk.bufset_val <= 3;
      if (!pk.bufset)
        pk.failed = true;
    }
    break;
  default:                           /* PING/HASH/INPUT of a peer already running */
    break;
  }
}

static bool pump(const bool *cond, int64_t deadline)
{
  for (;;) {
    unsigned t;
    uint8_t *d;
    uint32_t l;
    int r;
    while ((r = next_msg(&t, &d, &l)) == 1) {
      dispatch(t, d, l);
      consume_msg(l);
    }
    if (r < 0 || pk.failed)
      return false;
    if (*cond)
      return true;
    if (rp.stop_req || now_ms() > deadline)
      return false;
    struct pollfd pf = { rp.tcp, POLLIN, 0 };
    if (poll(&pf, 1, 20) > 0 && pump_tcp() < 0)
      return false;
  }
}

static bool receive_rom(int64_t deadline)
{
  rp.rom_fd = memfd_create("pixeltether-rom", MFD_CLOEXEC);
  if (rp.rom_fd < 0)
    return false;
  pt_sha256_init(&rp.rom_ctx);
  rp.rom_rx = 0;
  pk.receiving = true;
  if (!send_msg(M_ROM_REQ, NULL, 0))
    return false;
  pk.rom_done = false;
  if (!pump(&pk.rom_done, deadline))
    return false;
  uint8_t dg[32];
  char hex[65];
  pt_sha256_final(&rp.rom_ctx, dg);
  pt_hex(dg, 32, hex);
  if (rp.rom_rx != rp.peer.rom_size || strcmp(hex, rp.peer.rom_sha))
    return false;
  snprintf(rp.peer_rom_path, sizeof(rp.peer_rom_path), "/proc/self/fd/%d", rp.rom_fd);
  return true;
}

static struct {
  char kv[20][2][48];
  unsigned n;
} shadow_opts;

const char *replica_shadow_option(const char *key)
{
  for (unsigned i = 0; i < shadow_opts.n; i++)
    if (!strcmp(shadow_opts.kv[i][0], key))
      return shadow_opts.kv[i][1];
  return NULL;
}

static void set_shadow_opt(const char *k, const char *v)
{
  for (unsigned i = 0; i < shadow_opts.n; i++)
    if (!strcmp(shadow_opts.kv[i][0], k)) {
      snprintf(shadow_opts.kv[i][1], 48, "%s", v);
      return;
    }
  if (shadow_opts.n < 20) {
    snprintf(shadow_opts.kv[shadow_opts.n][0], 48, "%s", k);
    snprintf(shadow_opts.kv[shadow_opts.n][1], 48, "%s", v);
    shadow_opts.n++;
  }
}

static bool fail_with(unsigned msg_id)
{
  /* Real incompatibilities end a user wait on both consoles; anything else
   * (timeouts, transfer or install errors) is retried while waiting. */
  const bool fatal = msg_id == T_INCOMPATIBLE || msg_id == T_NO_ROM || msg_id == T_LOW_MEMORY ||
                     msg_id == T_LINK_METHOD;
  const char f = 'F';
  if (msg_id != (unsigned)-1)
    post(msg_id);
  if (fatal)
    rp.fatal = true;
  send_msg(M_ABORT, fatal ? &f : NULL, fatal ? 1 : 0);
  return false;
}

static bool step_fail(int line)
{
  logf_("prepare step failed at line %d (hs=%d ws=%d st=%d rd=%d)", line,
        rp.have_snapshot, rp.want_snapshot, pk.state, pk.ready);
  return false;
}

static void log_identity(const char *who, const struct hello *h)
{
  char o[400];
  size_t k = 0;
  o[0] = 0;
  for (unsigned i = 0; i < h->nopts && k < sizeof(o); i++)
    k += (size_t)snprintf(o + k, sizeof(o) - k, "%s%s=%s", i ? " " : "", h->opts[i][0], h->opts[i][1]);
  logf_("identity, %s: build=gpsp-pt%s compat=%s engine=%s drc=%s bios=%s%s bios_file=%s", who,
        h->version[0] ? h->version : "0.8.0-or-older", h->build, h->engine, h->drc, strcmp(h->bios, "builtin") ? "official sha256=" : "", h->bios, h->bios_avail);
  logf_("identity, %s: rom=%s sha256=%s size=%llu", who, h->rom_name, h->rom_sha,
        (unsigned long long)h->rom_size);
  logf_("identity, %s: options %s", who, o);
}

static bool run_session(void)
{
  memset(&pk, 0, sizeof(pk));
  rp.fatal = false;
  rp.phase = RP_NEGOTIATE;
  build_hello(&rp.me);
  char txt[4096];
  size_t n = hello_text(&rp.me, txt, sizeof(txt));
  n += (size_t)snprintf(txt + n, sizeof(txt) - n, "port_base=%u\n", rp.port_base);
  rp.session = 0;
  sec.tx_seq = sec.rx_seq = 0;
  if (!send_msg(M_HELLO, txt, (uint32_t)n) || !pump(&pk.hello, now_ms() + 3000))
    return step_fail(__LINE__);
  const int64_t deadline = now_ms() + PREPARE_MS;

  if (rp.peer.proto != RP_PROTO || strcmp(rp.peer.build, rp.me.build) ||
      rp.peer.state_size != rp.me.state_size || !rp.peer.rom_size ||
      rp.peer.rom_size > MAX_ROM || rp.me.state_size > MAX_STATE)
    return fail_with(T_INCOMPATIBLE);
  {
    /* Both consoles must emulate the same accessory: cable or Wireless Adapter.
     * Cores before 1.1.0 send no "link=": they use the cable. */
    const bool my_rfu = !strcmp(rp.me.link, "rfu"), peer_rfu = !strcmp(rp.peer.link, "rfu");
    logf_("link method: this console %s, other console %s", my_rfu ? "rfu" : "cable",
          peer_rfu ? "rfu" : "cable");
    if (my_rfu != peer_rfu)
      return fail_with(T_LINK_METHOD);
    rp.rfu = my_rfu;
    twin_rfu_set_session(my_rfu);
  }
  rp.my_side = (rp.me.nonce < rp.peer.nonce) ? 0 : 1;
  rp.session = (uint32_t)((rp.me.nonce ^ rp.peer.nonce) | 1);
  log_identity("this console", &rp.me);
  log_identity("other console", &rp.peer);

  /* Input buffer, fixed for the whole session. Both fixed: the larger one.
   * Any side on auto: side 0 measures the round trip and announces it. */
  if (rp.me.buf >= 0 && rp.peer.buf >= 0) {
    rp.delay = (unsigned)(rp.me.buf > rp.peer.buf ? rp.me.buf : rp.peer.buf);
  } else if (rp.my_side == 0) {
    for (unsigned i = 0; i < 5; i++) {
      uint64_t t0 = (uint64_t)now_us();
      send_msg(M_PROBE, &t0, 8);
    }
    if (!pump(&pk.probes_done, now_ms() + 2000))
      return step_fail(__LINE__);
    int64_t worst = 0;
    for (unsigned i = 0; i < pk.nprobe; i++)
      if (pk.rtt[i] > worst) worst = pk.rtt[i];
    unsigned d = (unsigned)((worst / 2 + 4000 + FRAME_US - 1) / FRAME_US);
    const int fixed = rp.me.buf >= 0 ? rp.me.buf : rp.peer.buf;
    if (d < 1) d = 1;
    if (d > 3) d = 3;
    if (fixed >= 0 && (unsigned)fixed > d) d = (unsigned)fixed;
    rp.delay = d;
    uint32_t v = htonl(d);
    send_msg(M_BUFSET, &v, 4);
    logf_("auto buffer: rtt %lld us -> %u frames", (long long)worst, d);
  } else {
    if (!pump(&pk.bufset, now_ms() + 3000))
      return step_fail(__LINE__);
    rp.delay = pk.bufset_val;
  }
  logf_("input buffer %u frames", rp.delay);

  /* Per-GBA determinism contract: each GBA runs with its owner's options on
   * both consoles. Recompilers differ per CPU architecture, so mixed
   * architectures use the interpreter for both GBAs during the session.
   * Official BIOS images are never sent: a GBA whose BIOS the other console
   * lacks uses the built-in BIOS for the session. */
  const int interp = strcmp(rp.me.engine, rp.peer.engine) != 0 ||
                     rp.me.force_interp || rp.peer.force_interp;
  const int my_builtin = strcmp(rp.me.bios, "builtin") && strcmp(rp.me.bios, rp.peer.bios_avail);
  const int peer_builtin = strcmp(rp.peer.bios, "builtin") && strcmp(rp.peer.bios, rp.me.bios_avail);
  shadow_opts.n = 0;
  for (unsigned i = 0; i < rp.peer.nopts; i++)
    set_shadow_opt(rp.peer.opts[i][0], rp.peer.opts[i][1]);
  if (interp)
    set_shadow_opt("gpsp_drc", "disabled");
  set_shadow_opt("gpsp_bios", (peer_builtin || !strcmp(rp.peer.bios, "builtin")) ? "builtin" : "official");
  {
    char o[400];
    size_t k = 0;
    o[0] = 0;
    for (unsigned i = 0; i < shadow_opts.n && k < sizeof(o); i++)
      k += (size_t)snprintf(o + k, sizeof(o) - k, "%s%s=%s", i ? " " : "", shadow_opts.kv[i][0], shadow_opts.kv[i][1]);
    logf_("session: this console plays gba %u; interpreter for both GBAs: %d; built-in BIOS for "
          "this GBA: %d, for the other GBA: %d", rp.my_side, interp, my_builtin,
          peer_builtin || !strcmp(rp.peer.bios, "builtin"));
    logf_("session: hidden copy of the other GBA runs with: %s", o);
  }

  /* Memory: the hidden GBA needs its ROM, emulator buffers and the states
   * in transit. Refuse early rather than risk the visible GBA. */
  const uint64_t need = rp.peer.rom_size + 24ull * 1024 * 1024 + 2ull * rp.me.state_size;
  const uint64_t avail = mem_available();
  if (avail && avail < need + 48ull * 1024 * 1024)
    return fail_with(T_LOW_MEMORY);

  /* ROM of the peer: identical local copy first, then (if its owner allows
   * it) a transfer straight into RAM. Never written to storage. */
  rp.phase = RP_PREPARE;
  post(T_PREPARING);
  bool have_rom = !strcmp(rp.peer.rom_sha, rp.me.rom_sha);
  if (have_rom)
    snprintf(rp.peer_rom_path, sizeof(rp.peer_rom_path), "%s", rp.path);
  else
    have_rom = find_local_rom(rp.peer.rom_sha, rp.peer.rom_size, rp.peer_rom_path,
                              sizeof(rp.peer_rom_path));
  if (!have_rom && !rp.peer.share)
    return fail_with(T_NO_ROM);
  uint8_t need_byte = !have_rom;
  send_msg(100, &need_byte, 1);
  if (!pump(&pk.rom_status, deadline))
    return step_fail(__LINE__);
  if (pk.peer_needs_rom && !rp.me.share)
    return fail_with(T_NO_ROM);

  /* One transfer at a time: side 0 fetches first, side 1 after serving. */
  if (rp.my_side == 1 && pk.peer_needs_rom && !pump(&pk.served, deadline))
    return step_fail(__LINE__);
  if (!have_rom && !receive_rom(deadline))
    return fail_with(T_FAILED);
  send_msg(101, NULL, 0);
  if (!pump(&pk.roms_ok, deadline))
    return step_fail(__LINE__);

  /* Phase 1: snapshot our GBA (it stays frozen until phase 2) and swap. */
  pthread_mutex_lock(&rp.lock);
  rp.ov_builtin_bios = my_builtin;
  rp.ov_interp = interp;
  rp.have_snapshot = false;
  rp.want_snapshot = true;
  pthread_mutex_unlock(&rp.lock);
  if (!wait_main(&rp.have_snapshot, deadline))
    return step_fail(__LINE__);
  if (!send_msg_ex(M_STATE, rp.own_state, rp.me.state_size, true) || !pump(&pk.state, deadline))
    return step_fail(__LINE__);
  {
    char d[200];
    retro_gpsp_twin_describe(rp.own_state, d, sizeof(d));
    logf_("this GBA starts with %s", d);
    retro_gpsp_twin_describe(rp.peer_state, d, sizeof(d));
    logf_("other GBA starts with %s", d);
  }
  if (!send_msg(M_READY, NULL, 0) || !pump(&pk.ready, deadline))
    return step_fail(__LINE__);

  /* Phase 2: install on the main thread, then confirm to each other. */
  rp.phase = RP_INSTALL;
  rp.udp = udp_bind(rp.port_base + 2, false);
  memset(rp.tx_frame, 0xFF, sizeof(rp.tx_frame));
  memset(rp.rx_have, 0xFF, sizeof(rp.rx_have));
  rp.rx_next = INPUT_DELAY;
  pthread_mutex_lock(&rp.lock);
  rp.install_done = false;
  rp.want_install = true;
  pthread_mutex_unlock(&rp.lock);
  if (!wait_main(&rp.install_done, deadline))
    return fail_with(T_FAILED);
  if (!rp.install_ok) {
    if (twin_host_engine_failed() && !rp.force_interp) {
      const char e = 'E';
      rp.force_interp = true;
      send_msg(M_ABORT, &e, 1);
      return step_fail(__LINE__);
    }
    return fail_with(T_FAILED);
  }

  /* The hidden GBA holds its own copy of the ROM now: drop every buffer
   * that was only needed to get here. */
  close_fd(&rp.rom_fd);
  free(rp.peer_state);
  rp.peer_state = NULL;
  pthread_mutex_lock(&rp.lock);
  free(rp.own_state);
  rp.own_state = NULL;
  pthread_mutex_unlock(&rp.lock);

  if (!send_msg(M_INSTALLED, NULL, 0) || !pump(&pk.installed, now_ms() + 5000))
    return step_fail(__LINE__);
  rp.peer_installed = true;
  if (rp.tx_any)
    resend_from(INPUT_DELAY);
  post(T_CONNECTED);
  return true;
}

/* ---- running ---------------------------------------------------------- */

static void running_loop(void)
{
  rp.phase = RP_RUNNING;
  rp.waiting = false;       /* both sides resume now */
  rp.last_rx_us = rp.last_input_rx_us = now_us();
  rp.last_ping_us = rp.last_nack_us = 0;
  uint32_t stalled_at = rp.rx_next;
  int64_t stall_since = now_us();

  while (!rp.stop_req) {
    struct pollfd pf[2] = { { rp.tcp, POLLIN, 0 }, { rp.udp, POLLIN, 0 } };
    poll(pf, rp.udp >= 0 ? 2 : 1, 10);
    const int64_t t = now_us();

    if (pf[0].revents & (POLLIN | POLLHUP | POLLERR)) {
      if (pump_tcp() < 0) {
        teardown(true, "peer gone");
        rp.phase = RP_IDLE;
        return;
      }
    }
    unsigned ty;
    uint8_t *d;
    uint32_t l;
    int r;
    while ((r = next_msg(&ty, &d, &l)) == 1) {
      if (ty == M_END_REQ) {
        consume_msg(l);
        peer_ended();
        return;
      } else if (ty == M_HASH && l == 16) {
        uint32_t p[4];
        memcpy(p, d, 16);
        twin_host_remote_hash(ntohl(p[0]), ntohl(p[1]),
                              ((uint64_t)ntohl(p[2]) << 32) | ntohl(p[3]));
      } else if (ty == M_INPUT) {
        handle_input_packet(d, l);
      } else if (ty == M_USE_TCP) {
        rp.use_tcp_inputs = true;
        resend_from(rp.rx_next > INPUT_REDUNDANCY ? rp.rx_next - INPUT_REDUNDANCY : 0);
      } else if (ty == M_ABORT) {
        consume_msg(l);
        teardown(true, "peer aborted");
        rp.phase = RP_IDLE;
        return;
      }
      consume_msg(l);
    }
    if (r < 0) {
      teardown(true, "protocol error");
      rp.phase = RP_IDLE;
      return;
    }

    if (rp.udp >= 0 && (pf[1].revents & POLLIN)) {
      uint8_t pkt[2048];
      ssize_t n;
      struct sockaddr_in from;
      socklen_t fl = sizeof(from);
      while ((n = recvfrom(rp.udp, pkt, sizeof(pkt), MSG_DONTWAIT,
                           (struct sockaddr *)&from, &fl)) > 0) {
        uint32_t m;
        fl = sizeof(from);
        /* only the session peer, only authenticated, only sane sizes */
        if (from.sin_addr.s_addr != rp.peer_addr.sin_addr.s_addr || n < 4 + RP_TAG ||
            n > 16 + INPUT_REDUNDANCY * 2 + RP_TAG) {
          sec.bad++;
          continue;
        }
        memcpy(&m, pkt, 4);
        n -= RP_TAG;
        if (ntohl(m) == RP_MAGIC_INPUT && tag_ok('U', 0, pkt, (size_t)n, NULL, 0, pkt + n)) {
          handle_input_packet(pkt, (size_t)n);
        } else if (ntohl(m) == RP_MAGIC_NACK && n == 12 &&
                   tag_ok('N', 0, pkt, 12, NULL, 0, pkt + 12)) {
          uint32_t p[3];
          memcpy(p, pkt, 12);
          if (ntohl(p[1]) == rp.session)
            resend_from(ntohl(p[2]));
        } else {
          sec.bad++;
        }
      }
    }

    /* Heartbeat on the reliable channel. */
    if (t - rp.last_ping_us > 250000) {
      send_msg(M_PING, NULL, 0);
      rp.last_ping_us = t;
    }

    /* The hidden GBA failed (divergence) or the pair was torn down. */
    twin_host_poll();
    if (!twin_host_active() || twin_host_failed()) {
      end_session(twin_host_failed() ? twin_host_reason() : "pair closed");
      return;
    }

    /* Our frontend stopped running the core (menu, pause): unplug. */
    if (rp.last_run_us && t - rp.last_run_us > LOCAL_PAUSE_MS * 1000) {
      /* If the peer's inputs stopped first, our frame is only blocked
       * waiting for them: the peer paused (its menu), not our frontend. */
      const bool blocked_on_peer = rp.rx_next == stalled_at && stall_since <= rp.last_run_us;
      end_session(blocked_on_peer ? "peer paused" : "local frontend stopped");
      return;
    }

    /* Peer silent on TCP: gone. */
    if (t - rp.last_rx_us > PEER_SILENT_MS * 1000) {
      teardown(true, "peer silent");
      rp.phase = RP_IDLE;
      return;
    }

    /* Missing input: ask again (lost packets), switch to TCP if UDP looks
     * blocked, give up only after a long stall with a live peer. */
    if (rp.rx_next != stalled_at) {
      stalled_at = rp.rx_next;
      stall_since = t;
    } else if (t - stall_since > 30000) {
      if (t - rp.last_nack_us > 30000) {
        send_nack();
        rp.last_nack_us = t;
      }
      if (!rp.use_tcp_inputs && t - rp.last_input_rx_us > 1500000) {
        send_msg(M_USE_TCP, NULL, 0);
        logf_("asking for TCP inputs");
        rp.last_input_rx_us = t;
      }
      if (t - stall_since > INPUT_STALL_MS * 1000) {
        end_session("input stall");
        return;
      }
    }
  }
  end_session(rp.stop_reason[0] ? rp.stop_reason : "stopped");
}

static void *net_main(void *unused)
{
  (void)unused;
  for (;;) {
    while (!rp.start_req && !rp.stop_req)
      usleep(20000);
    if (rp.stop_req)
      break;
    rp.start_req = 0;
    rp.phase = RP_SEARCH;
    if (!rp.waiting)
      post(T_SEARCH);
    if (!discover()) {
      if (!rp.stop_req)
        post(T_NOTFOUND);
      rp.waiting = false;
      rp.phase = RP_IDLE;
      continue;
    }
    if (!run_session()) {
      logf_("session failed in phase %d", rp.phase);
      if (rp.force_interp && !rp.engine_retry && !rp.stop_req) {
        /* A hidden GBA could not get the recompiler: both consoles start
         * over at once with the interpreter for both GBAs. */
        logf_("retrying with the interpreter on both consoles");
        rp.engine_retry = true;
        teardown(false, "engine retry");
        rp.phase = RP_IDLE;
        rp.start_req = 1;
        continue;
      }
      if (rp.waiting && !rp.fatal && !rp.stop_req) {
        /* The user is waiting: only a real incompatibility ends it. */
        logf_("waiting: start failed (not an incompatibility), searching again");
        if (rp.phase >= RP_PREPARE)
          post(T_RETRY);
        teardown(false, "start failed, retry");
        rp.phase = RP_SEARCH;
        nap_ms(WAIT_POLL_MS, true);
        rp.start_req = 1;
        continue;
      }
      if (rp.phase >= RP_PREPARE || (rp.waiting && rp.fatal))
        post(T_FAILED);
      teardown(false, "start failed");
      rp.waiting = false;
      rp.phase = RP_IDLE;
      continue;
    }
    running_loop();
    rp.phase = RP_IDLE;
  }
  if (rp.tcp >= 0)
    teardown(rp.phase == RP_RUNNING, rp.stop_reason);
  return NULL;
}

/* ---- main-thread API --------------------------------------------------- */

/* core option "Write Logs" */
void replica_set_logs(bool on)
{
  pt_li_set_logs(on);
}

void replica_attach_content(const char *path, retro_environment_t env)
{
  snprintf(rp.path, sizeof(rp.path), "%s", path ? path : "");
  rp.env = env;
  snprintf(pt_li_name, sizeof(pt_li_name), "gpsp");
  pt_li_set_rom(rp.path);            /* <rom dir>/pixeltether-logs/core-gpsp.log, truncated */
  rp.save_dir[0] = 0;
  {
    const char *sd = NULL;
    if (env && env(RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY, &sd) && sd)
      snprintf(rp.save_dir, sizeof(rp.save_dir), "%s", sd);
  }
  {
    struct retro_log_callback lc;
    rp_log_cb = (env && env(RETRO_ENVIRONMENT_GET_LOG_INTERFACE, &lc)) ? lc.log : NULL;
    pt_li_hook = rp_log_hook;
  }
  pt_li_filef("gpSP link: content attached, uid %u euid %u, PIXELTETHER_STATUS %s", (unsigned)getuid(),
              (unsigned)geteuid(), getenv("PIXELTETHER_STATUS") ? "set" : "not set");
  unsigned lang = RETRO_LANGUAGE_ENGLISH;
  rp.spanish = env && env(RETRO_ENVIRONMENT_GET_LANGUAGE, &lang) && lang == RETRO_LANGUAGE_SPANISH;
  char v[64];
  rp.port_base = PORT_DISCOVERY;
  if (env_var("pixeltether_port_base", v, sizeof(v)))
    rp.port_base = (unsigned)atoi(v);
  rp.peer_override[0] = 0;
  env_var("pixeltether_peer", rp.peer_override, sizeof(rp.peer_override));
  rp.peer_port_base = PORT_DISCOVERY;
  if (env_var("pixeltether_peer_port_base", v, sizeof(v)))
    rp.peer_port_base = (unsigned)atoi(v);
  struct timespec ts;
  clock_gettime(CLOCK_REALTIME, &ts);
  rp.nonce = ((uint64_t)ts.tv_nsec << 20) ^ (uint64_t)ts.tv_sec ^ ((uint64_t)getpid() << 40) ^
             (uint64_t)(uintptr_t)&rp ^ rp.port_base;
  rp.nonce |= 1;
  rp.ov_builtin_bios = rp.ov_interp = -1;
}

/* Where the first-divergence dump goes: <rom dir>/pixeltether-logs/divergence,
 * else <frontend save dir>/pixeltether-divergence. */
bool replica_dump_dir(char *out, size_t len)
{
  struct stat st;
  if (!pt_li_logs_on())
    return false;
  if (pt_li_rom_dir("divergence", out, len))
    return true;
  if (!rp.save_dir[0])
    return false;
  if (snprintf(out, len, "%s/pixeltether-divergence", rp.save_dir) >= (int)len)
    return false;
  if (mkdir(out, 0755) && errno != EEXIST)
    return false;
  return !lstat(out, &st) && S_ISDIR(st.st_mode);
}

void replica_detach_content(void)
{
  replica_stop("content unloaded");
  rp.path[0] = 0;
}

void replica_request_start(void)
{
  const char *mode = getenv("PIXELTETHER_TWIN");
  if (mode && !strcmp(mode, "local")) {
    rp.start_req = 2;   /* developer bench, handled in replica_frame_tick */
    return;
  }
  if (rp.phase != RP_IDLE)
    return;
  {
    char v[16];
    rp.my_buf = 2;                    /* Balanced */
    if (env_var("gpsp_link_buffer", v, sizeof(v)))
      rp.my_buf = !strcmp(v, "auto") ? -1 : (atoi(v) >= 0 && atoi(v) <= 3 ? atoi(v) : 2);
  }
  rp.stop_req = 0;
  rp.force_interp = rp.engine_retry = false;
  if (!rp.thread_up) {
    if (pthread_create(&rp.thread, NULL, net_main, NULL))
      return;
    rp.thread_up = true;
  }
  rp.start_req = 1;
}

/* "Start Link Connection" option: explicit user trigger. Returns what happened:
 * 0 waiting (search started), 1 ignored, 2 already linked, 3 mode not Two local GBAs,
 * 4 wait cancelled. While waiting the visible GBA is frozen and the search has no time limit. */
int replica_user_connect(bool mode_is_twin)
{
  if (!mode_is_twin) {
    post(T_NEED_MODE);
    return 3;
  }
  if (rp.waiting) {
    replica_stop("cancelled");      /* posts "Link cancelled" */
    return 4;
  }
  if (rp.phase == RP_RUNNING) {
    post(T_ALREADY);
    return 2;
  }
  if (rp.phase == RP_SEARCH || rp.start_req) {   /* automatic search in progress: make it a wait */
    rp.waiting = true;
    return 1;
  }
  if (rp.phase != RP_IDLE)
    return 1;
  rp.waiting = true;
  rp.no_link = false;
  replica_request_start();
  if (!rp.thread_up) {                /* no search thread (bench mode or out of threads) */
    rp.waiting = false;
    post(T_FAILED);
    return 1;
  }
  return 0;
}

bool replica_waiting(void)
{
  return rp.waiting;
}

void replica_stop(const char *reason)
{
  if (rp.waiting) {
    rp.waiting = false;
    post(T_CANCELLED);
  }
  if (!rp.thread_up) {
    if (rp.start_req == 2)
      rp.start_req = 0;
    return;
  }
  snprintf(rp.stop_reason, sizeof(rp.stop_reason), "%s", reason ? reason : "stopped");
  rp.stop_req = 1;
  pthread_join(rp.thread, NULL);
  rp.thread_up = false;
  rp.stop_req = 0;
  rp.start_req = 0;
  rp.phase = RP_IDLE;
}

/* Cable Link Session Protection applies from the moment the session starts
 * preparing (before the initial states are taken) until it has ended. */
bool replica_session_protected(void)
{
  const enum rp_phase ph = rp.phase;
  return ph >= RP_PREPARE && ph <= RP_ENDING;
}

unsigned replica_bad_frames(void)
{
  return sec.bad;
}

bool replica_is_frozen(void)
{
  return rp.frozen || rp.waiting;
}

void replica_frame_tick(void)
{
  rp.last_run_us = now_us();

  if (rp.start_req == 2 && !twin_host_active()) {
    rp.start_req = 0;
    struct twin_shadow_spec spec;
    memset(&spec, 0, sizeof(spec));
    spec.rom_path = rp.path;
    spec.rfu = !strcmp(retro_gpsp_twin_link_method(), "rfu");
    if (!twin_host_open(TWIN_MODE_LOCAL, &spec, rp.env, NULL))
      fprintf(stderr, "pixeltether: local twin failed: %s\n", twin_host_reason());
    return;
  }

  if (rp.waiting && !rp.thread_up) {   /* never frozen without a search behind it */
    rp.waiting = false;
    post(T_FAILED);
  }
  if (rp.waiting && rp.env) {          /* persistent notice while frozen */
    const bool nolink = rp.no_link;
    const int why = rp.no_link_reason;
    if (nolink != rp.wait_shown_nolink || (nolink && why != rp.wait_shown_reason))
      rp.wait_tick = 0;                /* the hint changed: show it now */
    if (rp.wait_tick++ % 120 == 0) {
      unsigned id = T_WAITING;
      if (nolink)
        id = why == PT_LI_NO_SERVICE ? T_WAIT_NOSERVICE : why == PT_LI_LOST ? T_WAIT_LOST
           : why == PT_LI_UNTRUSTED ? T_WAIT_UNTRUSTED : T_WAIT_NOLINK;
      struct retro_message w = { text(id), 150 };
      rp.env(RETRO_ENVIRONMENT_SET_MESSAGE, &w);
      rp.wait_shown_nolink = nolink;
      rp.wait_shown_reason = why;
    }
  } else {
    rp.wait_tick = 0;
    rp.wait_shown_nolink = false;
  }

  pthread_mutex_lock(&rp.lock);
  /* Show queued messages (environment calls belong to this thread). */
  if (rp.nmsg && rp.env) {
    struct retro_message m = { rp.msg[0], rp.msg_frames[0] };
    rp.env(RETRO_ENVIRONMENT_SET_MESSAGE, &m);
    memmove(rp.msg[0], rp.msg[1], sizeof(rp.msg[0]) * 3);
    memmove(rp.msg_frames, rp.msg_frames + 1, sizeof(rp.msg_frames[0]) * 3);
    rp.nmsg--;
  }
  /* Session overrides end with the session. */
  if (rp.restore_overrides && !twin_host_active() &&
      retro_gpsp_twin_session_overrides(-1, -1))
    rp.restore_overrides = false;   /* else retried next frame */
  if (rp.want_snapshot && !rp.have_snapshot &&
      retro_gpsp_twin_session_overrides(rp.ov_builtin_bios, rp.ov_interp)) {
    const size_t n = retro_gpsp_twin_state_size();
    rp.overrides_applied = true;
    rp.own_state = malloc(n);
    if (rp.own_state && retro_gpsp_twin_save(rp.own_state, n)) {
      rp.frozen = true;
      rp.have_snapshot = true;
    }
    rp.want_snapshot = false;
  }
  if (rp.want_install && !rp.install_done) {
    struct twin_shadow_spec spec;
    struct twin_net_hooks hooks = { NULL, net_send_input, net_send_hash };
    memset(&spec, 0, sizeof(spec));
    spec.rom_path = rp.peer_rom_path;
    spec.state = rp.peer_state;
    spec.state_size = rp.peer.state_size;
    spec.own_state = rp.own_state;
    spec.own_state_size = rp.me.state_size;
    spec.visible_side = rp.my_side;
    spec.input_delay = INPUT_DELAY;
    spec.rfu = rp.rfu;
    pthread_mutex_unlock(&rp.lock);
    bool ok = twin_host_open(TWIN_MODE_REPLICA, &spec, rp.env, &hooks);
    pthread_mutex_lock(&rp.lock);
    if (!ok)
      logf_("install failed: %s", twin_host_reason());
    rp.install_ok = ok;
    rp.install_done = true;
    rp.want_install = false;
    rp.frozen = false;
  }
  pthread_mutex_unlock(&rp.lock);
}
#endif
