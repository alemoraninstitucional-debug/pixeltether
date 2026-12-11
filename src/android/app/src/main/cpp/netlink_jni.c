/* JNI bridge of the console-style link agent (src/pt_host/adapters/libretro/pt_netlink.c):
 * Kotlin object io.pixeltether.room.NetLink.
 * Serves link info on @pixeltether-link (and optional <sockDir>/link.sock) while a console room is open,
 * pairs with the console over UDP 47771 (PTC7, advertising "pk":"console"), and answers PT1/PTD1 heartbeats.
 * Session keys stay inside native memory and @pixeltether-link (same process); UI status() never carries keys. */
#include <jni.h>
#include <android/log.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pt_netlink.h"

static struct pt_nl *NL;
static int nl_env_set;
static pthread_mutex_t NLM = PTHREAD_MUTEX_INITIALIZER;
#define NLOCK() pthread_mutex_lock(&NLM)
#define NUNLOCK() pthread_mutex_unlock(&NLM)

static void nl_log(const char *line) { __android_log_print(ANDROID_LOG_INFO, "PixelTetherNetLink", "%s", line); }

static void cstr(JNIEnv *e, jstring s, char *out, size_t cap)
{
  out[0] = 0;
  if (!s) return;
  const char *c = (*e)->GetStringUTFChars(e, s, NULL);
  if (c) { snprintf(out, cap, "%s", c); (*e)->ReleaseStringUTFChars(e, s, c); }
}

/* open(localIp, peerIp?, role, name, sockDir?, abstractSock): null = ok, else error text */
JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NetLink_open(JNIEnv *e, jclass c, jstring jlocal, jstring jpeer,
    jstring jrole, jstring jname, jstring jdir, jboolean jabs, jstring jkind)
{
  char local[64], peer[64], role[16], name[32], dir[512], err[256], kind[16];
  cstr(e, jlocal, local, sizeof(local));
  cstr(e, jpeer, peer, sizeof(peer));
  cstr(e, jrole, role, sizeof(role));
  cstr(e, jname, name, sizeof(name));
  cstr(e, jdir, dir, sizeof(dir));
  cstr(e, jkind, kind, sizeof(kind));

  NLOCK();
  if (NL) { NUNLOCK(); return (*e)->NewStringUTF(e, "console room already open"); }
  struct pt_nl_cfg cfg;
  memset(&cfg, 0, sizeof(cfg));
  cfg.local_ip = local;
  cfg.peer_ip = peer[0] ? peer : NULL;
  cfg.role = role[0] ? role : "host";
  cfg.name = name[0] ? name : NULL;
  cfg.transport = "wifi-direct";
  cfg.port = 0;
  cfg.sock_dir = dir[0] ? dir : NULL;
  cfg.abstract = jabs ? 1 : 0;
  /* a guest's consent is choosing the room (as on a console); the room's owner confirms on their side */
  cfg.auto_confirm = !strcmp(cfg.role, "guest");
  cfg.peer_kind = kind[0] ? kind : NULL;
  cfg.log = nl_log;
  err[0] = 0;
  NL = pt_nl_open(&cfg, err, sizeof(err));
  if (NL) {
    /* Prefer @pixeltether-link (unset PIXELTETHER_STATUS so pt_li_socket queries the abstract socket);
     * only fall back to <dir>/link.sock via PIXELTETHER_STATUS if abstract bind was refused by the kernel. */
    if (pt_nl_has_abstract(NL)) {
      unsetenv("PIXELTETHER_STATUS");
      nl_env_set = 0;
    } else if (dir[0]) {
      char st[600];
      snprintf(st, sizeof(st), "%s/status.json", dir);
      setenv("PIXELTETHER_STATUS", st, 1);
      nl_env_set = 1;
    }
  }
  NUNLOCK();
  return NL ? NULL : (*e)->NewStringUTF(e, err[0] ? err : "cannot start link agent");
}

JNIEXPORT void JNICALL Java_io_pixeltether_room_NetLink_close(JNIEnv *e, jclass c)
{
  struct pt_nl *old;
  NLOCK();
  old = NL;
  NL = NULL;
  if (nl_env_set) {
    unsetenv("PIXELTETHER_STATUS");
    nl_env_set = 0;
  }
  NUNLOCK();
  if (old) pt_nl_close(old);
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NetLink_confirm(JNIEnv *e, jclass c)
{
  NLOCK(); jboolean r = NL && pt_nl_confirm(NL) == 0; NUNLOCK(); return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NetLink_reject(JNIEnv *e, jclass c)
{
  NLOCK(); jboolean r = NL && pt_nl_reject(NL) == 0; NUNLOCK(); return r;
}

JNIEXPORT jstring JNICALL Java_io_pixeltether_room_NetLink_status(JNIEnv *e, jclass c)
{
  char out[768] = "{}";
  NLOCK();
  if (NL) pt_nl_status(NL, out, sizeof(out));
  NUNLOCK();
  return (*e)->NewStringUTF(e, out);
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NetLink_isOpen(JNIEnv *e, jclass c)
{
  NLOCK(); jboolean r = NL != NULL; NUNLOCK(); return r;
}

JNIEXPORT jboolean JNICALL Java_io_pixeltether_room_NetLink_hasAbstract(JNIEnv *e, jclass c)
{
  NLOCK(); jboolean r = NL && pt_nl_has_abstract(NL) != 0; NUNLOCK(); return r;
}
