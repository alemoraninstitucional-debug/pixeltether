/* room_join: a phone joining ANOTHER phone's game room (Android RoomJoin) on loopback.
 *   host  = the phone room server (pth_host) on 127.0.0.2, auto-accepting like a tapped "Accept"
 *   guest = the console-side link agent (pt_netlink, role guest, peer_kind "android_host") on 127.0.0.3
 * Checks: PTC7 pairing completes, the room keeps answering the guest's heartbeats past the 10 s peer timeout,
 * the guest's link info carries the session and peer_kind "android_host", and then gpSP in the app's own frontend
 * (pt_frontend, as EmuActivity runs it) reads that session, gets R2 and really joins the room: the room lists
 * the joining phone under its name (GET_USERNAME <- PIXELTETHER_NAME) once its game is uploaded.
 * Usage: room_join <gpsp_libretro.so> <rom.gba> */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <sys/stat.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "pt_host.h"
#include "pth_libretro.h"
#include "pt_netlink.h"
#include "pt_frontend.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAIL: " __VA_ARGS__); fputc('\n', stderr); } } while (0)

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static const char *bundled_core_cb(void *ctx, const char *build_id) { (void)build_id; return (const char *)ctx; }
static void *server_main(void *h) { pth_host_run(h); return NULL; }
static void hev(void *ctx, int e, int slot, int value, const char *text) { (void)ctx; (void)e; (void)slot; (void)value; (void)text; }
static void nl_log(const char *l) { if (getenv("PT_DEBUG")) fprintf(stderr, "[nl] %s\n", l); }
static void fe_log(const char *l) { if (getenv("PT_DEBUG")) fprintf(stderr, "[core] %s\n", l); }

static int state_is(struct pt_nl *n, const char *st)
{
  char doc[1024], want[64];
  pt_nl_status(n, doc, sizeof(doc));
  snprintf(want, sizeof(want), "\"state\": \"%s\"", st);
  return strstr(doc, want) != NULL;
}

int main(int argc, char **argv)
{
  if (argc < 3) { fprintf(stderr, "usage: room_join <gpsp_libretro.so> <rom.gba>\n"); return 2; }
  const int pair_port = 47895, pth_port = 47775;   /* the game port the cores use for a phone room */
  struct pth_lr_cfg lc = { 0, "/tmp", "gpsp", NULL, NULL, NULL };
  struct pth_lr *lr = pth_lr_new(&lc);
  struct pth_trusted_core trusted[1];
  memset(trusted, 0, sizeof(trusted));
  {                                                  /* trust exactly this core file, as the app's list does */
    void *h0 = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    const char *(*bid)(void) = h0 ? (const char *(*)(void))dlsym(h0, "retro_pt_build_id") : NULL;
    unsigned (*abi)(void) = h0 ? (unsigned (*)(void))dlsym(h0, "retro_pt_link_abi") : NULL;
    if (!bid || !abi) { fprintf(stderr, "core lacks build id\n"); return 2; }
    uint64_t sz = 0;
    pth_file_sha256(argv[1], trusted[0].sha256, &sz);
    trusted[0].size = (uint32_t)sz; trusted[0].link_abi = abi();
    snprintf(trusted[0].abi, sizeof(trusted[0].abi), "x86_64");
    snprintf(trusted[0].build_id, sizeof(trusted[0].build_id), "%s", bid());
  }
  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  char cache[] = "/tmp/room_join_XXXXXX";
  if (!mkdtemp(cache)) return 2;
  hc.be = pth_lr_backend(lr); hc.name = "OtherPhone"; hc.cache_dir = cache; hc.abi = "x86_64"; hc.bind_ip = "127.0.0.2";
  hc.pair_port = pair_port; hc.pth_port = pth_port; hc.auto_accept = 1; hc.max_players = 4; hc.hash_every = 60;
  hc.trusted = trusted; hc.ntrusted = 1; hc.event = hev;
  hc.bundled_core = bundled_core_cb; hc.ctx = (void *)argv[1];   /* the room runs its copy of each player's core */
  struct pth_host *H = pth_host_new(&hc);
  CHECK(H != NULL, "room server");
  if (!H) { printf("RESULT room_join=FAIL\n"); return 1; }
  pthread_t th;
  pthread_create(&th, NULL, server_main, H);
  usleep(200000);

  char gdir[] = "/tmp/room_join_g_XXXXXX", err[256] = "";
  if (!mkdtemp(gdir)) return 2;
  struct pt_nl_cfg cg = { "127.0.0.3", "127.0.0.2", "guest", "JoiningPhone", NULL, pair_port, gdir, 0, 1, nl_log,
                          "android_host" };
  struct pt_nl *G = pt_nl_open(&cg, err, sizeof(err));
  CHECK(G != NULL, "guest link agent: %s", err);
  if (G) {
    double t0 = now_s();
    while (now_s() - t0 < 15 && !state_is(G, "connected")) usleep(100000);
    CHECK(state_is(G, "connected"), "guest paired and connected with the phone room");
    /* past the 10 s peer timeout: the room must keep answering the guest's heartbeats */
    t0 = now_s();
    int dropped = 0;
    while (now_s() - t0 < 13) { if (!state_is(G, "connected")) dropped = 1; usleep(250000); }
    CHECK(!dropped, "guest stayed connected for 13 s (heartbeats answered by the room)");
    char li[1024] = "";
    pt_nl_link_info(G, li, sizeof(li));
    CHECK(strstr(li, "\"peer_kind\": \"android_host\"") && strstr(li, "\"session_id\"") && strstr(li, "\"session_key\"")
          && strstr(li, "\"peer_ip\": \"127.0.0.2\""), "guest link info for the in-app gpSP: %.160s", li);
    /* the in-app gpSP: reads the session from the guest's link.sock, R2 (the Link button) joins the room */
    char work[] = "/tmp/room_join_fe_XXXXXX", sys[600], sav[600], st[640], ferr[256] = "";
    if (mkdtemp(work)) {
      snprintf(sys, sizeof(sys), "%s/sys", work); snprintf(sav, sizeof(sav), "%s/save", work);
      mkdir(sys, 0700); mkdir(sav, 0700);
      snprintf(st, sizeof(st), "%s/status.json", gdir);
      setenv("PIXELTETHER_STATUS", st, 1);
      setenv("PIXELTETHER_NAME", "JoiningPhone", 1);
      struct pt_fe_cfg fc = { argv[1], argv[2], sys, sav, "game", 0, NULL, fe_log };
      struct pt_fe *fe = pt_fe_open(&fc, ferr, sizeof(ferr));
      CHECK(fe != NULL, "in-app frontend opens gpSP: %s", ferr);
      if (fe && pt_fe_start(fe) == 0) {
        usleep(400000);
        pt_fe_set_input(fe, 1u << 13);               /* the Link button: R2 held ~1.1 s */
        usleep(1100000);
        pt_fe_set_input(fe, 0);
        int in_room = 0;
        double t1 = now_s();
        while (now_s() - t1 < 25 && !in_room) {
          struct pth_player_stats ps[4];
          int k = pth_host_stats(H, ps, 4);
          for (int i = 0; i < k; i++)
            if (strstr(ps[i].name, "JoiningPhone") && ps[i].state >= 1) in_room = 1;
          usleep(200000);
        }
        if (!in_room) {
          struct pth_player_stats ps[4];
          int k = pth_host_stats(H, ps, 4);
          for (int i = 0; i < k; i++) fprintf(stderr, "room slot %d: '%s' state %d\n", ps[i].slot, ps[i].name, ps[i].state);
        }
        CHECK(in_room, "the joining phone's gpSP entered the room under its name");
        pt_fe_stop(fe);
      }
      if (fe) pt_fe_close(fe);
    }
    pt_nl_close(G);
  }
  pth_host_stop(H);
  pthread_join(th, NULL);
  pth_host_free(H);
  pth_lr_free(lr);
  printf("RESULT room_join=%s\n", fails ? "FAIL" : "PASS");
  return fails ? 1 : 0;
}
