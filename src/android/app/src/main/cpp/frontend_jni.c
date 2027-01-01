/* JNI bridge of the generic libretro frontend (offline play): Kotlin object io.pixeltether.room.Frontend.
 * One game at a time. The core path always comes from the app (a core it ships inside the APK), never from the user. */
#include <jni.h>
#include <android/log.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pt_frontend.h"

static struct pt_fe *FE;
static int FE_CLOSING, FE_REFS;
/* refcount under M: close() waits for active emu / render / audio calls without holding M during blocking ops */
static pthread_mutex_t M = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t FE_IDLE = PTHREAD_COND_INITIALIZER;

/* lock-free latest pad written by the UI thread and sampled immediately before each retro_run() */
static uint32_t ATOMIC_PAD;
static uint64_t ATOMIC_STICKS;

/* cached JVM + Frontend.onNativeFrame() callback (called on the emu thread when a new video frame lands) */
static JavaVM *g_vm;
static jclass g_fe_cls;
static jmethodID g_fe_on_frame;
static int g_frame_cb_on; /* atomic */

static void fe_log(const char *line) { __android_log_print(ANDROID_LOG_INFO, "PixelTetherPlay", "%s", line); }

static struct pt_fe *fe_acquire(void)
{
  pthread_mutex_lock(&M);
  struct pt_fe *f = (FE && !FE_CLOSING) ? FE : NULL;
  if (f) FE_REFS++;
  pthread_mutex_unlock(&M);
  return f;
}

static void fe_release(void)
{
  pthread_mutex_lock(&M);
  if (--FE_REFS == 0 && FE_CLOSING) pthread_cond_broadcast(&FE_IDLE);
  pthread_mutex_unlock(&M);
}

static void cache_jni(JNIEnv *e, jclass c)
{
  pthread_mutex_lock(&M);
  if (!g_vm) (*e)->GetJavaVM(e, &g_vm);
  if (!g_fe_cls && c) {
    jmethodID mid = (*e)->GetStaticMethodID(e, c, "onNativeFrame", "()V");
    if (mid) {
      g_fe_cls = (jclass)(*e)->NewGlobalRef(e, c);
      g_fe_on_frame = mid;
    } else if ((*e)->ExceptionCheck(e)) {
      (*e)->ExceptionClear(e);
    }
  }
  pthread_mutex_unlock(&M);
}

static void on_fe_frame(void *ctx)
{
  (void)ctx;
  if (!__atomic_load_n(&g_frame_cb_on, __ATOMIC_ACQUIRE)) return;
  JavaVM *vm = g_vm;
  jclass cls = g_fe_cls;
  jmethodID mid = g_fe_on_frame;
  if (!vm || !cls || !mid) return;
  JNIEnv *env = NULL;
  if ((*vm)->GetEnv(vm, (void **)&env, JNI_VERSION_1_6) != JNI_OK || !env) return;
  (*env)->CallStaticVoidMethod(env, cls, mid);
  if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
}

static void cstr(JNIEnv *e, jstring s, char *out, size_t cap)
{
  out[0] = 0;
  if (!s) return;
  const char *c = (*e)->GetStringUTFChars(e, s, NULL);
  if (c) { snprintf(out, cap, "%s", c); (*e)->ReleaseStringUTFChars(e, s, c); }
}

/* Sanitize a C string to valid Modified UTF-8 (BMP UTF-8 only) so NewStringUTF never aborts under CheckJNI. */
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

/* open(core, rom, systemDir, saveDir, key, language, initialOptions): null = ok, else the error text */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_Frontend_open(JNIEnv *e, jclass c, jstring jcore, jstring jrom,
    jstring jsys, jstring jsave, jstring jkey, jint lang, jstring jopts)
{
  static char core[1024], rom[1024], sys[1024], save[1024], key[160], opts[2048], err[256];
  cache_jni(e, c);
  pthread_mutex_lock(&M);
  if (FE || FE_CLOSING) { pthread_mutex_unlock(&M); return (*e)->NewStringUTF(e, "a game is already running"); }
  cstr(e, jcore, core, sizeof(core)); cstr(e, jrom, rom, sizeof(rom)); cstr(e, jsys, sys, sizeof(sys));
  cstr(e, jsave, save, sizeof(save)); cstr(e, jkey, key, sizeof(key)); cstr(e, jopts, opts, sizeof(opts));
  /* Lockstep cores load their stock core from their own directory; set PTL_STOCK_DIR so cores stored
   * in filesDir (e.g. Neo Geo) or nativeLibraryDir always resolve their sibling stock core reliably. */
  char cdir[1024];
  snprintf(cdir, sizeof(cdir), "%s", core);
  char *sl = strrchr(cdir, '/');
  if (sl && sl > cdir) { *sl = 0; setenv("PTL_STOCK_DIR", cdir, 1); }
  else unsetenv("PTL_STOCK_DIR");
  struct pt_fe_cfg cfg = { core, rom, sys, save, key, lang, opts, fe_log };
  err[0] = 0;
  __atomic_store_n(&ATOMIC_PAD, 0u, __ATOMIC_RELEASE);
  __atomic_store_n(&ATOMIC_STICKS, 0u, __ATOMIC_RELEASE);
  struct pt_fe *f = pt_fe_open(&cfg, err, sizeof(err));
  if (f) {
    pt_fe_bind_input(f, &ATOMIC_PAD);
    pt_fe_bind_sticks(f, &ATOMIC_STICKS);
    pt_fe_set_frame_cb(f, on_fe_frame, NULL);
    FE = f;
  }
  pthread_mutex_unlock(&M);
  return f ? NULL : safe_utf(e, err[0] ? err : "cannot start the core");
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_start(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  jboolean r = f && pt_fe_start(f) == 0;
  if (f) fe_release();
  return r;
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_prepareStart(JNIEnv *e, jclass c)
{
  cache_jni(e, c);
  struct pt_fe *f = fe_acquire();
  if (f) { pt_fe_prepare_loop(f); fe_release(); }
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_runLoop(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  if (f) { pt_fe_run_loop(f); fe_release(); }
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_stop(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  if (f) { pt_fe_stop(f); fe_release(); }
}

/* stops, writes the SRAM, unloads */
JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_close(JNIEnv *e, jclass c)
{
  pthread_mutex_lock(&M);
  struct pt_fe *f = FE;
  if (!f || FE_CLOSING) { pthread_mutex_unlock(&M); return; }
  FE_CLOSING = 1;
  pthread_mutex_unlock(&M);

  __atomic_store_n(&g_frame_cb_on, 0, __ATOMIC_RELEASE);
  pt_fe_set_frame_cb(f, NULL, NULL);
  pt_fe_stop(f);
  pt_fe_audio_wake(f);

  pthread_mutex_lock(&M);
  while (FE_REFS > 0) pthread_cond_wait(&FE_IDLE, &M);
  FE = NULL;
  FE_CLOSING = 0;
  pthread_mutex_unlock(&M);

  pt_fe_close(f);
}

/* wait-free atomic store: UI thread never blocks on emulation, audio, or SRAM I/O */
JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_setInput(JNIEnv *e, jclass c, jint pad)
{
  __atomic_store_n(&ATOMIC_PAD, (uint32_t)pad, __ATOMIC_RELEASE);
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_setSticks(JNIEnv *e, jclass c, jlong sticks)
{
  __atomic_store_n(&ATOMIC_STICKS, (uint64_t)sticks, __ATOMIC_RELEASE);
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_setFrameCallbackEnabled(JNIEnv *e, jclass c, jboolean on)
{
  if (on) cache_jni(e, c);
  __atomic_store_n(&g_frame_cb_on, on ? 1 : 0, __ATOMIC_RELEASE);
}

/* newest frame not yet returned into the direct buffer: 0 = nothing new, < 0 = it needs a buffer of that many bytes, else w | h << 16 | fmt << 32 | aspect*1000 << 40 */
JNIEXPORT jlong JNICALL Java_io_pixeltether_room_Frontend_frame(JNIEnv *e, jclass c, jobject buf)
{
  void *p = buf ? (*e)->GetDirectBufferAddress(e, buf) : NULL;
  const jlong cap = buf ? (*e)->GetDirectBufferCapacity(e, buf) : 0;
  unsigned w, h, asp;
  int fmt;
  if (!buf || !p || cap <= 0) return 0;
  struct pt_fe *f = fe_acquire();
  int got = f ? pt_fe_frame(f, p, (size_t)cap, &w, &h, &fmt, &asp) : 0;
  if (f) fe_release();
  if (got < 0) return -(jlong)((size_t)w * h * (fmt ? 4u : 2u));
  if (!got) return 0;
  return (jlong)w | ((jlong)h << 16) | ((jlong)(fmt & 0xFF) << 32) | ((jlong)(asp & 0xFFFFFF) << 40);
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_Frontend_audioRead(JNIEnv *e, jclass c, jshortArray dst)
{
  if (!dst) return 0;
  const jsize cap = (*e)->GetArrayLength(e, dst) / 2;
  int16_t tmp[2048 * 2];
  jsize done = 0;
  struct pt_fe *f = fe_acquire();
  if (!f) return 0;
  while (done < cap) {
    size_t want = (size_t)(cap - done) < 2048 ? (size_t)(cap - done) : 2048;
    size_t n = pt_fe_audio_read(f, tmp, want);
    if (!n) break;
    (*e)->SetShortArrayRegion(e, dst, done * 2, (jsize)n * 2, (const jshort *)tmp);
    done += (jsize)n;
  }
  fe_release();
  return done;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_Frontend_audioReadWait(JNIEnv *e, jclass c, jshortArray dst,
    jint maxFrames, jint timeoutMs)
{
  if (!dst || maxFrames <= 0) return 0;
  jsize cap = (*e)->GetArrayLength(e, dst) / 2;
  if (cap > maxFrames) cap = maxFrames;
  if (cap > 2048) cap = 2048;
  int16_t tmp[2048 * 2];
  struct pt_fe *f = fe_acquire();
  if (!f) return 0;
  size_t n = pt_fe_audio_read_wait(f, tmp, (size_t)cap, (int)timeoutMs);
  fe_release();
  if (n > 0) (*e)->SetShortArrayRegion(e, dst, 0, (jsize)n * 2, (const jshort *)tmp);
  return (jint)n;
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_audioWake(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  if (f) { pt_fe_audio_wake(f); fe_release(); }
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_setAudioOutputRate(JNIEnv *e, jclass c, jint rate)
{
  struct pt_fe *f = fe_acquire();
  if (f) { pt_fe_set_audio_output_rate(f, rate > 0 ? (unsigned)rate : 0u); fe_release(); }
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_setAudioLatency(JNIEnv *e, jclass c, jint hwMs, jint maxMs)
{
  struct pt_fe *f = fe_acquire();
  if (f) { pt_fe_set_audio_latency(f, hwMs > 0 ? (unsigned)hwMs : 0u, maxMs > 0 ? (unsigned)maxMs : 0u); fe_release(); }
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_reportAudioDevice(JNIEnv *e, jclass c, jint queued, jint buf)
{
  struct pt_fe *f = fe_acquire();
  if (f) { pt_fe_report_audio_device(f, queued > 0 ? (unsigned)queued : 0u, buf > 0 ? (unsigned)buf : 0u); fe_release(); }
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_Frontend_audioRate(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  jint r = f ? (jint)pt_fe_audio_rate(f) : 0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jdouble JNICALL Java_io_pixeltether_room_Frontend_audioQueuedMs(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  jdouble r = f ? pt_fe_audio_queued_ms(f) : 0.0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jdouble JNICALL Java_io_pixeltether_room_Frontend_fps(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  jdouble r = f ? pt_fe_fps(f) : 0.0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jdouble JNICALL Java_io_pixeltether_room_Frontend_measuredFps(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  jdouble r = f ? pt_fe_measured_fps(f) : 0.0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_saveSram(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  jboolean r = f && pt_fe_save_sram(f) >= 0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_saveState(JNIEnv *e, jclass c, jint slot)
{
  struct pt_fe *f = fe_acquire();
  jboolean r = f && pt_fe_save_state(f, slot) == 0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_loadState(JNIEnv *e, jclass c, jint slot)
{
  struct pt_fe *f = fe_acquire();
  jboolean r = f && pt_fe_load_state(f, slot) == 0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_hasState(JNIEnv *e, jclass c, jint slot)
{
  struct pt_fe *f = fe_acquire();
  jboolean r = f && pt_fe_has_state(f, slot);
  if (f) fe_release();
  return r;
}

/* JSON [{"key","desc","values":[..],"cur","def"}] */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_Frontend_options(JNIEnv *e, jclass c)
{
  struct pt_fe *f = fe_acquire();
  char *j = f ? pt_fe_options_json(f) : NULL;
  if (f) fe_release();
  jstring r = safe_utf(e, j ? j : "[]");
  free(j);
  return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_setOption(JNIEnv *e, jclass c, jstring jk, jstring jv)
{
  char k[64], v[64];
  cstr(e, jk, k, sizeof(k)); cstr(e, jv, v, sizeof(v));
  struct pt_fe *f = fe_acquire();
  jboolean r = f && pt_fe_set_option(f, k, v) == 0;
  if (f) fe_release();
  return r;
}

JNIEXPORT jstring JNICALL Java_io_pixeltether_room_Frontend_nextMessage(JNIEnv *e, jclass c)
{
  char m[160];
  struct pt_fe *f = fe_acquire();
  int got = f && pt_fe_next_message(f, m, sizeof(m));
  if (f) fe_release();
  return got ? safe_utf(e, m) : NULL;
}
