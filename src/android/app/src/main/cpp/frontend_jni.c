/* JNI bridge of the generic libretro frontend (offline play): Kotlin object io.pixeltether.room.Frontend.
 * One game at a time. The core path always comes from the app (a core it ships inside the APK), never from the user. */
#include <jni.h>
#include <android/log.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pt_frontend.h"

static struct pt_fe *FE;
/* every call takes this lock: the render / audio threads must never touch a frontend that is being closed */
static pthread_mutex_t M = PTHREAD_MUTEX_INITIALIZER;
#define LOCK() pthread_mutex_lock(&M)
#define UNLOCK() pthread_mutex_unlock(&M)

static void fe_log(const char *line) { __android_log_print(ANDROID_LOG_INFO, "PixelTetherPlay", "%s", line); }

static void cstr(JNIEnv *e, jstring s, char *out, size_t cap)
{
  out[0] = 0;
  if (!s) return;
  const char *c = (*e)->GetStringUTFChars(e, s, NULL);
  if (c) { snprintf(out, cap, "%s", c); (*e)->ReleaseStringUTFChars(e, s, c); }
}

/* open(core, rom, systemDir, saveDir, key, language, initialOptions): null = ok, else the error text */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_Frontend_open(JNIEnv *e, jclass c, jstring jcore, jstring jrom,
    jstring jsys, jstring jsave, jstring jkey, jint lang, jstring jopts)
{
  static char core[1024], rom[1024], sys[1024], save[1024], key[160], opts[2048], err[256];
  LOCK();
  if (FE) { UNLOCK(); return (*e)->NewStringUTF(e, "a game is already running"); }
  cstr(e, jcore, core, sizeof(core)); cstr(e, jrom, rom, sizeof(rom)); cstr(e, jsys, sys, sizeof(sys));
  cstr(e, jsave, save, sizeof(save)); cstr(e, jkey, key, sizeof(key)); cstr(e, jopts, opts, sizeof(opts));
  struct pt_fe_cfg cfg = { core, rom, sys, save, key, lang, opts, fe_log };
  err[0] = 0;
  FE = pt_fe_open(&cfg, err, sizeof(err));
  UNLOCK();
  return FE ? NULL : (*e)->NewStringUTF(e, err[0] ? err : "cannot start the core");
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_start(JNIEnv *e, jclass c)
{
  LOCK(); jboolean r = FE && pt_fe_start(FE) == 0; UNLOCK(); return r;
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_stop(JNIEnv *e, jclass c)
{
  LOCK(); if (FE) pt_fe_stop(FE); UNLOCK();
}

/* stops, writes the SRAM, unloads */
JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_close(JNIEnv *e, jclass c)
{
  LOCK(); if (FE) { pt_fe_close(FE); FE = NULL; } UNLOCK();
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_Frontend_setInput(JNIEnv *e, jclass c, jint pad)
{
  LOCK(); if (FE) pt_fe_set_input(FE, (uint32_t)pad); UNLOCK();
}

/* newest frame not yet returned into the direct buffer: 0 = nothing new, else w | h << 16 | fmt << 32 | aspect*1000 << 40 */
JNIEXPORT jlong JNICALL Java_io_pixeltether_room_Frontend_frame(JNIEnv *e, jclass c, jobject buf)
{
  void *p = buf ? (*e)->GetDirectBufferAddress(e, buf) : NULL;
  const jlong cap = (*e)->GetDirectBufferCapacity(e, buf);
  unsigned w, h, asp;
  int fmt;
  if (!buf || !p || cap <= 0) return 0;
  LOCK();
  int got = FE && pt_fe_frame(FE, p, (size_t)cap, &w, &h, &fmt, &asp);
  UNLOCK();
  if (!got) return 0;
  return (jlong)w | ((jlong)h << 16) | ((jlong)(fmt & 0xFF) << 32) | ((jlong)(asp & 0xFFFFFF) << 40);
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_Frontend_audioRead(JNIEnv *e, jclass c, jshortArray dst)
{
  if (!dst) return 0;
  const jsize cap = (*e)->GetArrayLength(e, dst) / 2;
  int16_t tmp[2048 * 2];
  jsize done = 0;
  while (done < cap) {
    size_t want = (size_t)(cap - done) < 2048 ? (size_t)(cap - done) : 2048;
    LOCK(); size_t n = FE ? pt_fe_audio_read(FE, tmp, want) : 0; UNLOCK();
    if (!n) break;
    (*e)->SetShortArrayRegion(e, dst, done * 2, (jsize)n * 2, (const jshort *)tmp);
    done += (jsize)n;
  }
  return done;
}

JNIEXPORT jint JNICALL Java_io_pixeltether_room_Frontend_audioRate(JNIEnv *e, jclass c)
{
  LOCK(); jint r = FE ? (jint)pt_fe_audio_rate(FE) : 0; UNLOCK(); return r;
}

JNIEXPORT jdouble JNICALL Java_io_pixeltether_room_Frontend_fps(JNIEnv *e, jclass c)
{
  LOCK(); jdouble r = FE ? pt_fe_fps(FE) : 0; UNLOCK(); return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_saveSram(JNIEnv *e, jclass c)
{
  LOCK(); jboolean r = FE && pt_fe_save_sram(FE) >= 0; UNLOCK(); return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_saveState(JNIEnv *e, jclass c, jint slot)
{
  LOCK(); jboolean r = FE && pt_fe_save_state(FE, slot) == 0; UNLOCK(); return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_loadState(JNIEnv *e, jclass c, jint slot)
{
  LOCK(); jboolean r = FE && pt_fe_load_state(FE, slot) == 0; UNLOCK(); return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_hasState(JNIEnv *e, jclass c, jint slot)
{
  LOCK(); jboolean r = FE && pt_fe_has_state(FE, slot); UNLOCK(); return r;
}

/* JSON [{"key","desc","values":[..],"cur","def"}] */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_Frontend_options(JNIEnv *e, jclass c)
{
  LOCK(); char *j = FE ? pt_fe_options_json(FE) : NULL; UNLOCK();
  jstring r = (*e)->NewStringUTF(e, j ? j : "[]");
  free(j);
  return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_Frontend_setOption(JNIEnv *e, jclass c, jstring jk, jstring jv)
{
  char k[64], v[64];
  cstr(e, jk, k, sizeof(k)); cstr(e, jv, v, sizeof(v));
  LOCK(); jboolean r = FE && pt_fe_set_option(FE, k, v) == 0; UNLOCK(); return r;
}
