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
static char cache_dir[512], name[64], bundled_path[512], bundled_build[64], sysdir[512];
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
  return bundled_path[0] && !strcmp(build_id, bundled_build) ? bundled_path : NULL;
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

/* start(cacheDir, systemDir, name, abi, trustedText, bundledCorePath, bundledBuildId, bindIp, maxPlayers,
 *       interpreter, delay): 0 = running, <0 = error */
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
  cstr(e, jbpath, bundled_path, sizeof(bundled_path));
  cstr(e, jbbuild, bundled_build, sizeof(bundled_build));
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
