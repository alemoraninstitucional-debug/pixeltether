/* JNI bridge of PixelTether Room: runs the portable link server (src/pt_host) in its own thread.
 * Events go through a small queue that the Kotlin service drains; video frame notifications invoke a cached
 * static Kotlin callback from the attached server thread so GLSurfaceView renders on demand without polling.
 * Nothing secret passes here: the room key material stays inside the server; logs carry names and counters only. */
#include <jni.h>
#include <android/log.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <unistd.h>
#include "pt_host.h"
#include "pth_libretro.h"

#define TAG "PixelTetherRoom"
#define QCAP 256
#define MAXTRUST 64

static pthread_mutex_t qmu = PTHREAD_MUTEX_INITIALIZER;
static char *q[QCAP];
static int qh, qt;

static pthread_mutex_t hmu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t hidle = PTHREAD_COND_INITIALIZER;
static struct pth_host *H;
static struct pth_lr *LR;
static pthread_t T;
static int running, h_closing, h_refs;
static uint32_t frame_seq[PTH_MAX_PLAYERS];

/* cached JVM + callbacks (set from Java threads; invoked on the attached server thread) */
static JavaVM *g_nh_vm;
static jclass g_nh_cls;
static jmethodID g_nh_on_frame;
static jclass g_proc_cls;
static jmethodID g_proc_set_prio;
static int g_nh_cb_on; /* atomic */

#define MAXBUNDLED 24
static char cache_dir[512], name[64], sysdir[512];
/* bundled twins, one per official build: parallel lists (first = the build of this app's own local player) */
static char bundled_pbuf[MAXBUNDLED * 512], bundled_bbuf[MAXBUNDLED * 64];
static const char *bundled_path[MAXBUNDLED], *bundled_build[MAXBUNDLED];
static unsigned nbundled;
static struct pth_trusted_core trusted[MAXTRUST];
static unsigned ntrusted;

static struct pth_host *h_acquire(void)
{
  pthread_mutex_lock(&hmu);
  struct pth_host *h = (running && H && !h_closing) ? H : NULL;
  if (h) h_refs++;
  pthread_mutex_unlock(&hmu);
  return h;
}

static void h_release(void)
{
  pthread_mutex_lock(&hmu);
  if (--h_refs == 0 && h_closing) pthread_cond_broadcast(&hidle);
  pthread_mutex_unlock(&hmu);
}

static void cache_nh_jni(JNIEnv *e, jclass c)
{
  pthread_mutex_lock(&hmu);
  if (!g_nh_vm) (*e)->GetJavaVM(e, &g_nh_vm);
  if (!g_nh_cls && c) {
    jmethodID mid = (*e)->GetStaticMethodID(e, c, "onNativeFrame", "(I)V");
    if (mid) {
      g_nh_cls = (jclass)(*e)->NewGlobalRef(e, c);
      g_nh_on_frame = mid;
    } else if ((*e)->ExceptionCheck(e)) {
      (*e)->ExceptionClear(e);
    }
  }
  if (!g_proc_cls) {
    jclass pc = (*e)->FindClass(e, "android/os/Process");
    if (pc) {
      jmethodID pm = (*e)->GetStaticMethodID(e, pc, "setThreadPriority", "(I)V");
      if (pm) {
        g_proc_cls = (jclass)(*e)->NewGlobalRef(e, pc);
        g_proc_set_prio = pm;
      }
      (*e)->DeleteLocalRef(e, pc);
    }
    if ((*e)->ExceptionCheck(e)) (*e)->ExceptionClear(e);
  }
  pthread_mutex_unlock(&hmu);
}

static void push(const char *s)
{
  pthread_mutex_lock(&qmu);
  int nt = (qt + 1) % QCAP;
  if (nt != qh) { q[qt] = strdup(s); qt = nt; }     /* full: drop (the UI also polls the stats) */
  pthread_mutex_unlock(&qmu);
}

static void on_event(void *ctx, int ev, int slot, int value, const char *text)
{
  if (ev == PTH_EV_STARTED || ev == PTH_EV_ENDED) {
    for (int i = 0; i < PTH_MAX_PLAYERS; i++) __atomic_store_n(&frame_seq[i], 0u, __ATOMIC_RELEASE);
  }
  char line[512];
  snprintf(line, sizeof(line), "%d|%d|%d|%s", ev, slot, value, text ? text : "");
  if (ev == PTH_EV_LOG || ev == PTH_EV_ERROR || ev == PTH_EV_NOTICE || ev == PTH_EV_RESYNC)
    __android_log_print(ev == PTH_EV_ERROR ? ANDROID_LOG_WARN : ANDROID_LOG_INFO, TAG, "%s", line);
  push(line);
}

static void on_nh_frame(void *ctx, int slot)
{
  (void)ctx;
  if (!__atomic_load_n(&g_nh_cb_on, __ATOMIC_ACQUIRE)) return;
  JavaVM *vm = g_nh_vm;
  jclass cls = g_nh_cls;
  jmethodID mid = g_nh_on_frame;
  if (!vm || !cls || !mid) return;
  JNIEnv *env = NULL;
  if ((*vm)->GetEnv(vm, (void **)&env, JNI_VERSION_1_6) != JNI_OK || !env) return;
  (*env)->CallStaticVoidMethod(env, cls, mid, (jint)slot);
  if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
}

static void lr_log(void *ctx, const char *line) { __android_log_print(ANDROID_LOG_DEBUG, TAG, "core: %s", line); }

/* RetroArch consoles run gpSP with its declared default gpsp_sound_rate=32768; leaving option NULL causes
 * gpSP to fall back to 65536 Hz, diverging sound_buffer_base and forcing a resync every 60 frames. */
static const char *lr_default_opt(void *ctx, const char *key)
{
  (void)ctx;
  if (key && !strcmp(key, "gpsp_sound_rate")) return "32768";
  return NULL;
}

static const char *bundled(void *ctx, const char *build_id)
{
  for (unsigned i = 0; i < nbundled; i++)
    if (!strcmp(build_id, bundled_build[i])) return bundled_path[i];
  return NULL;
}

static void *run(void *arg)
{
  (void)arg;
  setpriority(PRIO_PROCESS, 0, -8); /* THREAD_PRIORITY_URGENT_DISPLAY */
  JavaVM *vm = g_nh_vm;
  JNIEnv *env = NULL;
  int attached = 0;
  if (vm && (*vm)->AttachCurrentThread(vm, &env, NULL) == JNI_OK && env) {
    attached = 1;
    if (g_proc_cls && g_proc_set_prio) {
      (*env)->CallStaticVoidMethod(env, g_proc_cls, g_proc_set_prio, (jint)-8);
      if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
    }
  }
  pth_host_run(H);
  push("6|-1|-1|room closed");
  if (attached) (*vm)->DetachCurrentThread(vm);
  return NULL;
}

static void cstr(JNIEnv *e, jstring s, char *out, size_t cap)
{
  out[0] = 0;
  if (!s) return;
  const char *c = (*e)->GetStringUTFChars(e, s, NULL);
  if (c) { snprintf(out, cap, "%s", c); (*e)->ReleaseStringUTFChars(e, s, c); }
}

/* Sanitize a C string to valid Modified UTF-8 (BMP UTF-8 only; replaces 4-byte UTF-8, surrogates, overlong
 * encodings, truncated sequences, and stray 0x80..0xFF with '?') so NewStringUTF never aborts under CheckJNI. */
static jstring safe_utf(JNIEnv *e, const char *s)
{
  if (!s) return (*e)->NewStringUTF(e, "");
  size_t len = strlen(s);
  char *buf = malloc(len + 1);
  if (!buf) return (*e)->NewStringUTF(e, "");
  size_t i = 0, o = 0;
  while (i < len) {
    unsigned char b0 = (unsigned char)s[i];
    if (b0 < 0x80) {
      buf[o++] = (char)b0;
      i++;
    } else if (b0 >= 0xC2 && b0 <= 0xDF && i + 1 < len) {
      unsigned char b1 = (unsigned char)s[i + 1];
      if ((b1 & 0xC0) == 0x80) {
        buf[o++] = (char)b0; buf[o++] = (char)b1;
        i += 2;
      } else {
        buf[o++] = '?';
        i++;
      }
    } else if (b0 >= 0xE0 && b0 <= 0xEF && i + 2 < len) {
      unsigned char b1 = (unsigned char)s[i + 1], b2 = (unsigned char)s[i + 2];
      int ok = (b1 & 0xC0) == 0x80 && (b2 & 0xC0) == 0x80;
      if (b0 == 0xE0 && b1 < 0xA0) ok = 0;
      if (b0 == 0xED && b1 >= 0xA0) ok = 0;
      if (ok) {
        buf[o++] = (char)b0; buf[o++] = (char)b1; buf[o++] = (char)b2;
        i += 3;
      } else {
        buf[o++] = '?';
        i++;
      }
    } else {
      buf[o++] = '?';
      i++;
    }
  }
  buf[o] = 0;
  jstring r = (*e)->NewStringUTF(e, buf);
  free(buf);
  return r;
}

/* newline-joined jstring -> non-empty lines (pointers into buf, which keeps the text) */
static unsigned split_lines(JNIEnv *e, jstring s, char *buf, size_t cap, const char **lines, unsigned max)
{
  unsigned n = 0;
  cstr(e, s, buf, cap);
  for (char *p = buf; *p && n < max;) {
    char *nl = strchr(p, '\n');
    if (nl) *nl = 0;
    size_t len = strlen(p);
    while (len && p[len - 1] == '\r') p[--len] = 0;
    if (len) lines[n++] = p;
    if (!nl) break;
    p = nl + 1;
  }
  return n;
}

/* Can this process map memory writable + executable (the recompiler's code cache)? */
JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NativeHost_jitProbe(JNIEnv *e, jclass c)
{
  void *p = mmap(NULL, 4096, PROT_READ | PROT_WRITE | PROT_EXEC, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (p == MAP_FAILED) return JNI_FALSE;
#if defined(__aarch64__)
  *(volatile unsigned *)p = 0xd65f03c0u;          /* ret */
  __builtin___clear_cache((char *)p, (char *)p + 4);
  ((void (*)(void))p)();
#endif
  munmap(p, 4096);
  return JNI_TRUE;
}

/* start(cacheDir, systemDir, name, abi, trustedText, bundledCorePaths, bundledBuildIds, bindIp, maxPlayers,
 *       interpreter, delay, kind, sysId, fps, noResync): 0 = running, <0 = error.
 * kind = PTH_KIND_LINKED (0) starts the GBA gpSP twin host byte-identically;
 * kind = PTH_KIND_LOCKSTEP (1) starts a relay-only lockstep room for sysId ("" = generic) with 0 local emulators. */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_start(JNIEnv *e, jclass c, jstring jcache, jstring jsys,
    jstring jname, jstring jabi, jstring jtrust, jstring jbpath, jstring jbbuild, jstring jbind, jint maxp,
    jint interp, jint delay, jint kind, jstring jsysid, jdouble fps, jboolean noResync)
{
  static char abi[16], bind[64], room_sys[32];
  cache_nh_jni(e, c);
  pthread_mutex_lock(&hmu);
  if (running || h_closing) { pthread_mutex_unlock(&hmu); return -1; }
  pthread_mutex_unlock(&hmu);
  cstr(e, jcache, cache_dir, sizeof(cache_dir));
  cstr(e, jsys, sysdir, sizeof(sysdir));
  cstr(e, jname, name, sizeof(name));
  cstr(e, jabi, abi, sizeof(abi));
  cstr(e, jbind, bind, sizeof(bind));
  cstr(e, jsysid, room_sys, sizeof(room_sys));

  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.name = name;
  hc.cache_dir = cache_dir;
  hc.abi = abi;
  hc.bind_ip = bind[0] ? bind : NULL;
  hc.hash_every = 60;
  hc.event = on_event;
  if (kind == PTH_KIND_LOCKSTEP || kind == PTH_KIND_SERIAL_RELAY) {   /* relay rooms: no emulator in the server */
    LR = NULL;
    nbundled = 0;
    ntrusted = 0;
    hc.kind = kind;
    hc.sys_id = room_sys[0] ? room_sys : NULL;
    hc.fps = fps > 0.0 ? (double)fps : 0.0;
    hc.max_players = maxp;
    hc.no_resync = noResync ? 1 : 0;
  } else {
    nbundled = 0;
    {
      const char *pl[MAXBUNDLED], *bl[MAXBUNDLED];
      unsigned np = split_lines(e, jbpath, bundled_pbuf, sizeof(bundled_pbuf), pl, MAXBUNDLED);
      unsigned nb = split_lines(e, jbbuild, bundled_bbuf, sizeof(bundled_bbuf), bl, MAXBUNDLED);
      for (unsigned i = 0; i < np && i < nb; i++) { bundled_path[i] = pl[i]; bundled_build[i] = bl[i]; }
      nbundled = np < nb ? np : nb;
    }
    const char *t = jtrust ? (*e)->GetStringUTFChars(e, jtrust, NULL) : NULL;
    ntrusted = t ? pth_trust_parse(t, trusted, MAXTRUST) : 0;
    if (t) (*e)->ReleaseStringUTFChars(e, jtrust, t);

    struct pth_lr_cfg lc = { 1, sysdir, "gpsp", lr_default_opt, lr_log, NULL };   /* per-slot copies: bionic has no dlmopen */
    LR = pth_lr_new(&lc);
    if (!LR) return -2;
    hc.be = pth_lr_backend(LR);
    hc.keep_content = 1;          /* the app deletes the games when the room closes unless "keep for next time" */
    hc.max_players = maxp < 2 ? 2 : maxp > 4 ? 4 : maxp;
    hc.interpreter = interp;
    hc.trusted = trusted;
    hc.ntrusted = ntrusted;
    hc.bundled_core = bundled;
  }
  struct pth_host *nh = pth_host_new(&hc);
  if (!nh) { if (LR) { pth_lr_free(LR); LR = NULL; } return -3; }
  pth_host_set_delay(nh, delay >= 0 && delay <= 4 ? delay : 0);   /* 0 = adaptive (network budget), 1..4 fixed */
  pth_host_set_frame_cb(nh, on_nh_frame, NULL);
  for (int i = 0; i < PTH_MAX_PLAYERS; i++) __atomic_store_n(&frame_seq[i], 0u, __ATOMIC_RELEASE);
  /* field: "Open room" fell back at once the first time. The last room's "room closed" (pushed by its thread before
   * stop() returned) was still queued: the new room's first poll read it and closed the new room. Start clean. */
  pthread_mutex_lock(&qmu);
  while (qh != qt) { free(q[qh]); q[qh] = NULL; qh = (qh + 1) % QCAP; }
  pthread_mutex_unlock(&qmu);
  pthread_mutex_lock(&hmu);
  H = nh;
  running = 1;
  pthread_mutex_unlock(&hmu);
  if (pthread_create(&T, NULL, run, NULL)) {
    pthread_mutex_lock(&hmu);
    running = 0; H = NULL;
    pthread_mutex_unlock(&hmu);
    pth_host_free(nh); if (LR) { pth_lr_free(LR); LR = NULL; }
    return -4;
  }
  char msg[160];
  if (kind == PTH_KIND_LOCKSTEP || kind == PTH_KIND_SERIAL_RELAY)
    snprintf(msg, sizeof(msg), "1|-1|0|lockstep room server running (%s, max %d%s)",
             room_sys[0] ? room_sys : "any", (int)maxp, noResync ? ", no_resync" : "");
  else
    snprintf(msg, sizeof(msg), "1|-1|%u|room server running (%u trusted core builds)", ntrusted, ntrusted);
  push(msg);
  return 0;
}

/* In-process helper for netlink_jni.c: registers a locally generated (sid, key) pair in the active room server
 * without ever exposing key bytes to Java/Kotlin. */
int pthost_jni_register_local_key(const uint8_t sid[8], const uint8_t key[32], int *port_out)
{
  struct pth_host *h = h_acquire();
  if (!h) return -1;
  int rc = pth_host_local_key(h, sid, key);
  if (rc == 0 && port_out) *port_out = PTH_PORT;
  h_release();
  return rc;
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_NativeHost_stop(JNIEnv *e, jclass c)
{
  pthread_mutex_lock(&hmu);
  if (!running || h_closing || !H) { pthread_mutex_unlock(&hmu); return; }
  h_closing = 1;
  struct pth_host *h = H;
  pthread_mutex_unlock(&hmu);

  __atomic_store_n(&g_nh_cb_on, 0, __ATOMIC_RELEASE);
  pth_host_set_frame_cb(h, NULL, NULL);
  pth_host_stop(h);
  pthread_join(T, NULL);

  pthread_mutex_lock(&hmu);
  while (h_refs > 0) pthread_cond_wait(&hidle, &hmu);
  H = NULL;
  running = 0;
  h_closing = 0;
  pthread_mutex_unlock(&hmu);

  pth_host_free(h);
  if (LR) { pth_lr_free(LR); LR = NULL; }
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_answer(JNIEnv *e, jclass c, jstring jsid, jboolean ok)
{
  char sid[24];
  cstr(e, jsid, sid, sizeof(sid));
  struct pth_host *h = h_acquire();
  jint rc = h ? pth_host_answer_sid(h, sid, ok ? 1 : 0) : -1;
  if (h) h_release();
  return rc;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_startGame(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  jint rc = h ? pth_host_start_game(h) : -1;
  if (h) h_release();
  return rc;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_endGame(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  jint rc = h ? pth_host_end_game(h) : -1;
  if (h) h_release();
  return rc;
}

/* the phone's game pauses (saved) and the room takes players again; startGame continues it */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_pauseForPlayers(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  jint rc = h ? pth_host_pause_for_players(h) : -1;
  if (h) h_release();
  return rc;
}

/* solo controls (pth_host_solo): op 0 query (1 allowed / 0 not), 1 pause (value 1/0), 2 speed (1..4), 3 reset */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_solo(JNIEnv *e, jclass c, jint op, jint value)
{
  struct pth_host *h = h_acquire();
  jint rc = h ? pth_host_solo(h, op, value) : -1;
  if (h) h_release();
  return rc;
}

/* solo save (true) / load (false) state of the phone's game to / from path; 0 ok, -1 not allowed / failed */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_soloState(JNIEnv *e, jclass c, jboolean save, jstring jpath)
{
  if (!jpath) return -1;
  const char *p = (*e)->GetStringUTFChars(e, jpath, NULL);
  if (!p) return -1;
  struct pth_host *h = h_acquire();
  jint rc = h ? pth_host_solo_state(h, save ? 1 : 0, p) : -1;
  if (h) h_release();
  (*e)->ReleaseStringUTFChars(e, jpath, p);
  return rc;
}

/* SHA-256 (hex) of the room's game, "" when none: names the phone's state file */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_roomGameSha(JNIEnv *e, jclass c)
{
  uint8_t sha[32];
  char hex[65] = "";
  struct pth_host *h = h_acquire();
  if (h && pth_host_room_game(h, sha) == 0)
    for (int i = 0; i < 32; i++) snprintf(hex + i * 2, 3, "%02x", sha[i]);
  if (h) h_release();
  return (*e)->NewStringUTF(e, hex);
}

/* active system id of the room (e.g. "melee" once Player 1 joins a generic room, "" before) */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_roomSys(JNIEnv *e, jclass c)
{
  char sys[32] = "";
  struct pth_host *h = h_acquire();
  if (h) { pth_host_room_sys(h, sys, sizeof(sys)); h_release(); }
  return safe_utf(e, sys);
}

/* next queued event "ev|slot|value|text" or null */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_nextEvent(JNIEnv *e, jclass c)
{
  char *s = NULL;
  pthread_mutex_lock(&qmu);
  if (qh != qt) { s = q[qh]; q[qh] = NULL; qh = (qh + 1) % QCAP; }
  pthread_mutex_unlock(&qmu);
  if (!s) return NULL;
  jstring r = safe_utf(e, s);
  free(s);
  return r;
}

/* one line per slot: "slot|state|name|frame|lead|rtt_ms|resyncs|delay|build" */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_stats(JNIEnv *e, jclass c)
{
  struct pth_player_stats st[4];
  char out[2048]; size_t o = 0;
  out[0] = 0;
  struct pth_host *h = h_acquire();
  int n = h ? pth_host_stats(h, st, 4) : 0;
  if (h) h_release();
  for (int i = 0; i < n && o < sizeof(out) - 256; i++) {
    for (char *p = st[i].name; *p; p++) if (*p == '|' || *p == '\n' || *p == '\r') *p = ' ';
    for (char *p = st[i].build; *p; p++) if (*p == '|' || *p == '\n' || *p == '\r') *p = ' ';
    int w = snprintf(out + o, sizeof(out) - o, "%d|%d|%s|%u|%u|%.1f|%u|%u|%s\n", st[i].slot, st[i].state,
                     st[i].name, st[i].frame, st[i].lead, st[i].rtt_ms, st[i].resyncs, st[i].delay, st[i].build);
    if (w > 0 && (size_t)w < sizeof(out) - o) o += (size_t)w;
  }
  return safe_utf(e, out);
}

/* ---------------------------------------------------------------- the phone as a player (src/pt_host local slot) */

/* addLocal(rom, save?, name): slot >= 0, <0 error (see pth_host_add_local). The scheduler samples the pad set by
 * localInput() (paced, same input delay as the consoles). */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_addLocal(JNIEnv *e, jclass c, jbyteArray jrom,
    jbyteArray jsave, jstring jname)
{
  struct pth_host *h = h_acquire();
  if (!h || !jrom) { if (h) h_release(); return -1; }
  const jsize rn = (*e)->GetArrayLength(e, jrom);
  const jsize sn = jsave ? (*e)->GetArrayLength(e, jsave) : 0;
  jbyte *rom = (*e)->GetByteArrayElements(e, jrom, NULL);
  jbyte *save = sn ? (*e)->GetByteArrayElements(e, jsave, NULL) : NULL;
  char nm[32];
  cstr(e, jname, nm, sizeof(nm));
  struct pth_local_cfg lc;
  memset(&lc, 0, sizeof(lc));
  lc.rom = (const uint8_t *)rom; lc.rom_size = (size_t)rn;
  lc.save = (const uint8_t *)save; lc.save_size = (size_t)sn;
  lc.name = nm;
  int rc = rom ? pth_host_add_local(h, &lc) : -1;
  if (rom) (*e)->ReleaseByteArrayElements(e, jrom, rom, JNI_ABORT);
  if (save) (*e)->ReleaseByteArrayElements(e, jsave, save, JNI_ABORT);
  h_release();
  return rc;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_removeLocal(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  jint rc = h ? pth_host_remove_local(h) : -1;
  if (h) h_release();
  return rc;
}

/* current pad of the phone's player (libretro joypad bits: B Y Select Start Up Down Left Right A X L R) */
JNIEXPORT void JNICALL Java_io_pixeltether_room_NativeHost_localInput(JNIEnv *e, jclass c, jint buttons)
{
  struct pth_host *h = h_acquire();
  if (h) { pth_host_local_pad(h, (uint32_t)buttons); h_release(); }
}

/* battery save of the local game (live while playing, last one after), null when none */
JNIEXPORT jbyteArray JNICALL Java_io_pixeltether_room_NativeHost_localSave(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  if (!h) return NULL;
  size_t n = pth_host_local_save(h, NULL, 0);
  if (!n) { h_release(); return NULL; }
  uint8_t *b = malloc(n);
  if (!b) { h_release(); return NULL; }
  n = pth_host_local_save(h, b, n);
  h_release();
  jbyteArray r = (*e)->NewByteArray(e, (jsize)n);
  if (r) (*e)->SetByteArrayRegion(e, r, 0, (jsize)n, (const jbyte *)b);
  free(b);
  return r;
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_NativeHost_setFrameCallbackEnabled(JNIEnv *e, jclass c, jboolean on)
{
  if (on) cache_nh_jni(e, c);
  __atomic_store_n(&g_nh_cb_on, on ? 1 : 0, __ATOMIC_RELEASE);
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_NativeHost_resetFrameSeq(JNIEnv *e, jclass c)
{
  for (int i = 0; i < PTH_MAX_PLAYERS; i++) __atomic_store_n(&frame_seq[i], 0u, __ATOMIC_RELEASE);
}

/* frame(slot, directBuffer): copies the newest frame NOT yet returned for that slot (tightly packed rows, RGB565
 * little endian for gpSP). Returns 0 when there is nothing new / not tapped / buffer too small, else
 * w | h << 16 | pitchBytes << 32 | format << 48 (format 0 = RGB565). */
JNIEXPORT jlong JNICALL Java_io_pixeltether_room_NativeHost_frame(JNIEnv *e, jclass c, jint slot, jobject buf)
{
  if (slot < 0 || slot >= PTH_MAX_PLAYERS || !buf) return 0;
  void *p = (*e)->GetDirectBufferAddress(e, buf);
  const jlong cap = (*e)->GetDirectBufferCapacity(e, buf);
  if (!p || cap <= 0) return 0;
  struct pth_host *h = h_acquire();
  if (!h) return 0;
  struct pth_frame_info fi;
  memset(&fi, 0, sizeof(fi));
  fi.seq = __atomic_load_n(&frame_seq[slot], __ATOMIC_ACQUIRE);
  int got = pth_host_frame(h, slot, p, (size_t)cap, &fi);
  h_release();
  if (got != 1) return 0;
  __atomic_store_n(&frame_seq[slot], fi.seq, __ATOMIC_RELEASE);
  return (jlong)fi.w | ((jlong)fi.h << 16) | ((jlong)(fi.pitch & 0xFFFF) << 32) | ((jlong)(fi.fmt & 0xFF) << 48);
}

/* spectator view of any slot: on = every frame; the local slot is always tapped */
JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NativeHost_setTap(JNIEnv *e, jclass c, jint slot, jboolean on)
{
  struct pth_host *h = h_acquire();
  if (!h) return JNI_FALSE;
  if (slot >= 0 && slot < PTH_MAX_PLAYERS) __atomic_store_n(&frame_seq[slot], 0u, __ATOMIC_RELEASE);
  jboolean r = pth_host_set_tap(h, slot, on ? PTH_TAP_ALL : PTH_TAP_OFF) == 0;
  h_release();
  return r;
}

/* mode 0 off, 1 every frame, 2 every second frame (saves CPU) */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_localSlot(JNIEnv *e, jclass c)
{
  (void)e; (void)c;
  struct pth_host *h = h_acquire();
  if (!h) return -1;
  jint r = pth_host_local_slot(h);
  h_release();
  return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NativeHost_setTapMode(JNIEnv *e, jclass c, jint slot, jint mode)
{
  struct pth_host *h = h_acquire();
  if (!h) return JNI_FALSE;
  if (slot >= 0 && slot < PTH_MAX_PLAYERS) __atomic_store_n(&frame_seq[slot], 0u, __ATOMIC_RELEASE);
  jboolean r = pth_host_set_tap(h, slot, mode) == 0;
  h_release();
  return r;
}

/* audioRead(dst): fills dst with interleaved stereo samples; returns STEREO FRAMES copied (samples = 2 x) */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_audioRead(JNIEnv *e, jclass c, jshortArray dst)
{
  if (!dst) return 0;
  const jsize cap = (*e)->GetArrayLength(e, dst) / 2;
  int16_t tmp[2048 * 2];
  jsize done = 0;
  struct pth_host *h = h_acquire();
  if (!h) return 0;
  while (done < cap) {
    size_t want = (size_t)(cap - done) < 2048 ? (size_t)(cap - done) : 2048;
    size_t n = pth_host_audio_read(h, tmp, want);
    if (!n) break;
    (*e)->SetShortArrayRegion(e, dst, done * 2, (jsize)n * 2, (const jshort *)tmp);
    done += (jsize)n;
  }
  h_release();
  return done;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_audioReadWait(JNIEnv *e, jclass c, jshortArray dst,
    jint maxFrames, jint timeoutMs)
{
  if (!dst || maxFrames <= 0) return 0;
  jsize cap = (*e)->GetArrayLength(e, dst) / 2;
  if (cap > maxFrames) cap = maxFrames;
  if (cap > 2048) cap = 2048;
  int16_t tmp[2048 * 2];
  struct pth_host *h = h_acquire();
  if (!h) return 0;
  size_t n = pth_host_audio_read_wait(h, tmp, (size_t)cap, (int)timeoutMs);
  h_release();
  if (n > 0) (*e)->SetShortArrayRegion(e, dst, 0, (jsize)n * 2, (const jshort *)tmp);
  return (jint)n;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_audioQueued(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  jint r = h ? (jint)pth_host_audio_queued(h) : 0;
  if (h) h_release();
  return r;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_audioDiscard(JNIEnv *e, jclass c, jint frames)
{
  if (frames <= 0) return 0;
  struct pth_host *h = h_acquire();
  jint r = h ? (jint)pth_host_audio_discard(h, (size_t)frames) : 0;
  if (h) h_release();
  return r;
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_NativeHost_audioWake(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  if (h) { pth_host_audio_wake(h); h_release(); }
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_audioRate(JNIEnv *e, jclass c)
{
  struct pth_host *h = h_acquire();
  jint r = h ? (jint)pth_host_audio_rate(h) : 0;
  if (h) h_release();
  return r;
}

/* growable JSON text */
struct jb { char *p; size_t n, cap; };
static void jb_add(struct jb *b, const char *s, size_t k)
{
  if (b->n + k + 1 > b->cap) {
    size_t cap = (b->n + k + 1) * 2;
    char *p = realloc(b->p, cap);
    if (!p) return;
    b->p = p; b->cap = cap;
  }
  memcpy(b->p + b->n, s, k);
  b->n += k;
  b->p[b->n] = 0;
}
static void jb_adds(struct jb *b, const char *s) { jb_add(b, s, strlen(s)); }
static void jb_str_n(struct jb *b, const char *s, size_t len)
{
  jb_add(b, "\"", 1);
  for (size_t i = 0; i < len; i++) {
    char t[8];
    if (s[i] == '"' || s[i] == '\\') { t[0] = '\\'; t[1] = s[i]; jb_add(b, t, 2); }
    else if ((unsigned char)s[i] < 0x20) { int k = snprintf(t, sizeof(t), "\\u%04x", (unsigned char)s[i]); jb_add(b, t, (size_t)k); }
    else jb_add(b, &s[i], 1);
  }
  jb_add(b, "\"", 1);
}
static void jb_str(struct jb *b, const char *s) { jb_str_n(b, s, strlen(s)); }

/* coreOptions(): JSON array of the local instance's options (available in lobby once local player is added,
 * and while a game runs):
 * [{"key":..,"desc":..,"values":["a","b"],"cur":..,"def":..,"locked":true|false}, ...] */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_coreOptions(JNIEnv *e, jclass c)
{
  struct jb b = { NULL, 0, 0 };
  jb_adds(&b, "[");
  struct pth_host *h = h_acquire();
  struct pth_option *o = h ? malloc(sizeof(*o) * 128) : NULL;
  int n = o ? pth_host_core_options(h, o, 128) : -1;
  if (h) h_release();
  int emitted = 0;
  for (int i = 0; i < n; i++) {
    const char *vlist = o[i].values[0] ? o[i].values : o[i].def;
    if (!vlist[0]) continue;
    if (emitted++) jb_adds(&b, ",");
    jb_adds(&b, "{\"key\":"); jb_str(&b, o[i].key);
    jb_adds(&b, ",\"desc\":"); jb_str(&b, o[i].desc);
    jb_adds(&b, ",\"values\":[");
    for (const char *s = vlist, *t; s; s = t ? t + 1 : NULL) {
      t = strchr(s, '|');
      size_t slen = t ? (size_t)(t - s) : strlen(s);
      if (s != vlist) jb_adds(&b, ",");
      jb_str_n(&b, s, slen);
    }
    jb_adds(&b, "],\"cur\":"); jb_str(&b, o[i].cur);
    jb_adds(&b, ",\"def\":"); jb_str(&b, o[i].def);
    jb_adds(&b, o[i].locked ? ",\"locked\":true}" : ",\"locked\":false}");
  }
  jb_adds(&b, "]");
  free(o);
  jstring r = safe_utf(e, b.p ? b.p : "[]");
  free(b.p);
  return r;
}

/* setCoreOption(key, value): true = applied (or kept for the next game when none runs); false = unknown key or
 * value, locked while playing, or no local player */
JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NativeHost_setCoreOption(JNIEnv *e, jclass c, jstring jk, jstring jv)
{
  char k[64], v[64];
  cstr(e, jk, k, sizeof(k));
  cstr(e, jv, v, sizeof(v));
  struct pth_host *h = h_acquire();
  jboolean r = h && pth_host_set_core_option(h, k, v) == 0;
  if (h) h_release();
  return r;
}

