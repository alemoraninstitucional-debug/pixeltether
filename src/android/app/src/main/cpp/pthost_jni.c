/* JNI bridge of PixelTether Room: runs the portable link server (src/pt_host) in its own thread.
 * Events go through a small queue that the Kotlin service drains (no JNI calls from the server thread).
 * Nothing secret passes here: the room key material stays inside the server; logs carry names and counters only. */
#include <jni.h>
#include <android/log.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include "pt_host.h"
#include "pth_libretro.h"

#define TAG "PixelTetherRoom"
#define QCAP 256
#define MAXTRUST 64

static pthread_mutex_t qmu = PTHREAD_MUTEX_INITIALIZER;
static char *q[QCAP];
static int qh, qt;

static struct pth_host *H;
static struct pth_lr *LR;
static pthread_t T;
static int running;
#define MAXBUNDLED 24
static char cache_dir[512], name[64], sysdir[512];
/* bundled twins, one per official build: parallel lists (first = the build of this app's own local player) */
static char bundled_pbuf[MAXBUNDLED * 512], bundled_bbuf[MAXBUNDLED * 64];
static const char *bundled_path[MAXBUNDLED], *bundled_build[MAXBUNDLED];
static unsigned nbundled;
static struct pth_trusted_core trusted[MAXTRUST];
static unsigned ntrusted;

static void push(const char *s)
{
  pthread_mutex_lock(&qmu);
  int nt = (qt + 1) % QCAP;
  if (nt != qh) { q[qt] = strdup(s); qt = nt; }     /* full: drop (the UI also polls the stats) */
  pthread_mutex_unlock(&qmu);
}

static void on_event(void *ctx, int ev, int slot, int value, const char *text)
{
  char line[512];
  snprintf(line, sizeof(line), "%d|%d|%d|%s", ev, slot, value, text ? text : "");
  if (ev == PTH_EV_LOG || ev == PTH_EV_ERROR || ev == PTH_EV_NOTICE || ev == PTH_EV_RESYNC)
    __android_log_print(ev == PTH_EV_ERROR ? ANDROID_LOG_WARN : ANDROID_LOG_INFO, TAG, "%s", line);
  push(line);
}

static void lr_log(void *ctx, const char *line) { __android_log_print(ANDROID_LOG_DEBUG, TAG, "core: %s", line); }

static const char *bundled(void *ctx, const char *build_id)
{
  for (unsigned i = 0; i < nbundled; i++)
    if (!strcmp(build_id, bundled_build[i])) return bundled_path[i];
  return NULL;
}

static void *run(void *arg)
{
  pth_host_run(H);
  push("6|-1|-1|room closed");
  return NULL;
}

static void cstr(JNIEnv *e, jstring s, char *out, size_t cap)
{
  out[0] = 0;
  if (!s) return;
  const char *c = (*e)->GetStringUTFChars(e, s, NULL);
  if (c) { snprintf(out, cap, "%s", c); (*e)->ReleaseStringUTFChars(e, s, c); }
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
 *       interpreter, delay): 0 = running, <0 = error. bundledCorePaths / bundledBuildIds: newline-joined parallel lists. */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_start(JNIEnv *e, jclass c, jstring jcache, jstring jsys,
    jstring jname, jstring jabi, jstring jtrust, jstring jbpath, jstring jbbuild, jstring jbind, jint maxp,
    jint interp, jint delay)
{
  static char abi[16], bind[64];
  if (running) return -1;
  cstr(e, jcache, cache_dir, sizeof(cache_dir));
  cstr(e, jsys, sysdir, sizeof(sysdir));
  cstr(e, jname, name, sizeof(name));
  cstr(e, jabi, abi, sizeof(abi));
  nbundled = 0;
  {
    const char *pl[MAXBUNDLED], *bl[MAXBUNDLED];
    unsigned np = split_lines(e, jbpath, bundled_pbuf, sizeof(bundled_pbuf), pl, MAXBUNDLED);
    unsigned nb = split_lines(e, jbbuild, bundled_bbuf, sizeof(bundled_bbuf), bl, MAXBUNDLED);
    for (unsigned i = 0; i < np && i < nb; i++) { bundled_path[i] = pl[i]; bundled_build[i] = bl[i]; }
    nbundled = np < nb ? np : nb;
  }
  cstr(e, jbind, bind, sizeof(bind));
  const char *t = jtrust ? (*e)->GetStringUTFChars(e, jtrust, NULL) : NULL;
  ntrusted = t ? pth_trust_parse(t, trusted, MAXTRUST) : 0;
  if (t) (*e)->ReleaseStringUTFChars(e, jtrust, t);

  struct pth_lr_cfg lc = { 1, sysdir, "gpsp", NULL, lr_log, NULL };   /* per-slot copies: bionic has no dlmopen */
  LR = pth_lr_new(&lc);
  if (!LR) return -2;
  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.be = pth_lr_backend(LR);
  hc.name = name;
  hc.cache_dir = cache_dir;
  hc.abi = abi;
  hc.bind_ip = bind[0] ? bind : NULL;
  hc.keep_content = 1;          /* the app deletes the games when the room closes unless "keep for next time" */
  hc.max_players = maxp < 2 ? 2 : maxp > 4 ? 4 : maxp;
  hc.hash_every = 60;
  hc.interpreter = interp;
  hc.trusted = trusted;
  hc.ntrusted = ntrusted;
  hc.bundled_core = bundled;
  hc.event = on_event;
  H = pth_host_new(&hc);
  if (!H) { pth_lr_free(LR); LR = NULL; return -3; }
  pth_host_set_delay(H, delay > 0 ? delay : 2);
  running = 1;
  if (pthread_create(&T, NULL, run, NULL)) {
    running = 0; pth_host_free(H); H = NULL; pth_lr_free(LR); LR = NULL;
    return -4;
  }
  char msg[160];
  snprintf(msg, sizeof(msg), "1|-1|%u|room server running (%u trusted core builds)", ntrusted, ntrusted);
  push(msg);
  return 0;
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_NativeHost_stop(JNIEnv *e, jclass c)
{
  if (!running) return;
  pth_host_stop(H);
  pthread_join(T, NULL);
  pth_host_free(H); H = NULL;
  pth_lr_free(LR); LR = NULL;
  running = 0;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_answer(JNIEnv *e, jclass c, jint peer, jboolean ok)
{
  return running ? pth_host_answer(H, peer, ok ? 1 : 0) : -1;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_startGame(JNIEnv *e, jclass c)
{
  return running ? pth_host_start_game(H) : -1;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_endGame(JNIEnv *e, jclass c)
{
  return running ? pth_host_end_game(H) : -1;
}

/* next queued event "ev|slot|value|text" or null */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_nextEvent(JNIEnv *e, jclass c)
{
  char *s = NULL;
  pthread_mutex_lock(&qmu);
  if (qh != qt) { s = q[qh]; q[qh] = NULL; qh = (qh + 1) % QCAP; }
  pthread_mutex_unlock(&qmu);
  if (!s) return NULL;
  jstring r = (*e)->NewStringUTF(e, s);
  free(s);
  return r;
}

/* one line per slot: "slot|state|name|frame|lead|rtt_ms|resyncs|delay" */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_stats(JNIEnv *e, jclass c)
{
  struct pth_player_stats st[4];
  char out[1024]; size_t o = 0;
  out[0] = 0;
  int n = running ? pth_host_stats(H, st, 4) : 0;
  for (int i = 0; i < n && o < sizeof(out) - 128; i++) {
    for (char *p = st[i].name; *p; p++) if (*p == '|' || *p == '\n') *p = ' ';
    o += (size_t)snprintf(out + o, sizeof(out) - o, "%d|%d|%s|%u|%u|%.1f|%u|%u\n", st[i].slot, st[i].state,
                          st[i].name, st[i].frame, st[i].lead, st[i].rtt_ms, st[i].resyncs, st[i].delay);
  }
  return (*e)->NewStringUTF(e, out);
}

/* ---------------------------------------------------------------- the phone as a player (src/pt_host local slot) */

/* addLocal(rom, save?, name): slot >= 0, <0 error (see pth_host_add_local). The scheduler samples the pad set by
 * localInput() (paced, same input delay as the consoles). */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_addLocal(JNIEnv *e, jclass c, jbyteArray jrom,
    jbyteArray jsave, jstring jname)
{
  if (!running || !jrom) return -1;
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
  int rc = rom ? pth_host_add_local(H, &lc) : -1;
  if (rom) (*e)->ReleaseByteArrayElements(e, jrom, rom, JNI_ABORT);
  if (save) (*e)->ReleaseByteArrayElements(e, jsave, save, JNI_ABORT);
  return rc;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_removeLocal(JNIEnv *e, jclass c)
{
  return running ? pth_host_remove_local(H) : -1;
}

/* current pad of the phone's player (libretro joypad bits: B Y Select Start Up Down Left Right A X L R) */
JNIEXPORT void JNICALL Java_io_pixeltether_room_NativeHost_localInput(JNIEnv *e, jclass c, jint buttons)
{
  if (running) pth_host_local_pad(H, (uint32_t)buttons);
}

/* battery save of the local game (live while playing, last one after), null when none */
JNIEXPORT jbyteArray JNICALL Java_io_pixeltether_room_NativeHost_localSave(JNIEnv *e, jclass c)
{
  if (!running) return NULL;
  size_t n = pth_host_local_save(H, NULL, 0);
  if (!n) return NULL;
  uint8_t *b = malloc(n);
  if (!b) return NULL;
  n = pth_host_local_save(H, b, n);
  jbyteArray r = (*e)->NewByteArray(e, (jsize)n);
  if (r) (*e)->SetByteArrayRegion(e, r, 0, (jsize)n, (const jbyte *)b);
  free(b);
  return r;
}

static uint32_t frame_seq[PTH_MAX_PLAYERS];

/* frame(slot, directBuffer): copies the newest frame NOT yet returned for that slot (tightly packed rows, RGB565
 * little endian for gpSP). Returns 0 when there is nothing new / not tapped / buffer too small, else
 * w | h << 16 | pitchBytes << 32 | format << 48 (format 0 = RGB565). */
JNIEXPORT jlong JNICALL Java_io_pixeltether_room_NativeHost_frame(JNIEnv *e, jclass c, jint slot, jobject buf)
{
  if (!running || slot < 0 || slot >= PTH_MAX_PLAYERS || !buf) return 0;
  void *p = (*e)->GetDirectBufferAddress(e, buf);
  const jlong cap = (*e)->GetDirectBufferCapacity(e, buf);
  if (!p || cap <= 0) return 0;
  struct pth_frame_info fi;
  memset(&fi, 0, sizeof(fi));
  fi.seq = frame_seq[slot];
  if (pth_host_frame(H, slot, p, (size_t)cap, &fi) != 1) return 0;
  frame_seq[slot] = fi.seq;
  return (jlong)fi.w | ((jlong)fi.h << 16) | ((jlong)(fi.pitch & 0xFFFF) << 32) | ((jlong)(fi.fmt & 0xFF) << 48);
}

/* spectator view of any slot: on = every frame; the local slot is always tapped */
JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NativeHost_setTap(JNIEnv *e, jclass c, jint slot, jboolean on)
{
  if (!running) return JNI_FALSE;
  if (slot >= 0 && slot < PTH_MAX_PLAYERS) frame_seq[slot] = 0;
  return pth_host_set_tap(H, slot, on ? PTH_TAP_ALL : PTH_TAP_OFF) == 0;
}

/* mode 0 off, 1 every frame, 2 every second frame (saves CPU) */
JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NativeHost_setTapMode(JNIEnv *e, jclass c, jint slot, jint mode)
{
  if (!running) return JNI_FALSE;
  if (slot >= 0 && slot < PTH_MAX_PLAYERS) frame_seq[slot] = 0;
  return pth_host_set_tap(H, slot, mode) == 0;
}

/* audioRead(dst): fills dst with interleaved stereo samples; returns STEREO FRAMES copied (samples = 2 x) */
JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_audioRead(JNIEnv *e, jclass c, jshortArray dst)
{
  if (!running || !dst) return 0;
  const jsize cap = (*e)->GetArrayLength(e, dst) / 2;
  int16_t tmp[2048 * 2];
  jsize done = 0;
  while (done < cap) {
    size_t want = (size_t)(cap - done) < 2048 ? (size_t)(cap - done) : 2048;
    size_t n = pth_host_audio_read(H, tmp, want);
    if (!n) break;
    (*e)->SetShortArrayRegion(e, dst, done * 2, (jsize)n * 2, (const jshort *)tmp);
    done += (jsize)n;
  }
  return done;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_NativeHost_audioRate(JNIEnv *e, jclass c)
{
  return running ? (jint)pth_host_audio_rate(H) : 0;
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
static void jb_str(struct jb *b, const char *s)
{
  jb_add(b, "\"", 1);
  for (; *s; s++) {
    char t[8];
    if (*s == '"' || *s == '\\') { t[0] = '\\'; t[1] = *s; jb_add(b, t, 2); }
    else if ((unsigned char)*s < 0x20) { int k = snprintf(t, sizeof(t), "\\u%04x", (unsigned char)*s); jb_add(b, t, (size_t)k); }
    else jb_add(b, s, 1);
  }
  jb_add(b, "\"", 1);
}

/* coreOptions(): JSON array of the local instance's options (empty while no game runs):
 * [{"key":..,"desc":..,"values":["a","b"],"cur":..,"def":..,"locked":true|false}, ...] */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NativeHost_coreOptions(JNIEnv *e, jclass c)
{
  struct jb b = { NULL, 0, 0 };
  jb_add(&b, "[", 1);
  struct pth_option *o = running ? malloc(sizeof(*o) * 128) : NULL;
  int n = o ? pth_host_core_options(H, o, 128) : -1;
  for (int i = 0; i < n; i++) {
    if (i) jb_add(&b, ",", 1);
    jb_add(&b, "{\"key\":", 7); jb_str(&b, o[i].key);
    jb_add(&b, ",\"desc\":", 8); jb_str(&b, o[i].desc);
    jb_add(&b, ",\"values\":[", 11);
    char v[256];
    snprintf(v, sizeof(v), "%s", o[i].values);
    for (char *s = v, *t; s; s = t ? t + 1 : NULL) {
      t = strchr(s, '|');
      if (t) *t = 0;
      if (s != v) jb_add(&b, ",", 1);
      jb_str(&b, s);
    }
    jb_add(&b, "],\"cur\":", 8); jb_str(&b, o[i].cur);
    jb_add(&b, ",\"def\":", 7); jb_str(&b, o[i].def);
    jb_add(&b, o[i].locked ? ",\"locked\":true}" : ",\"locked\":false}", o[i].locked ? 14 : 15);
  }
  jb_add(&b, "]", 1);
  free(o);
  jstring r = (*e)->NewStringUTF(e, b.p ? b.p : "[]");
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
  return running && pth_host_set_core_option(H, k, v) == 0;
}
