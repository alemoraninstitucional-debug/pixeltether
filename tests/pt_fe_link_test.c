/* One PHONE in a console link, headless on a PC: the generic frontend (pt_frontend.c) plays a PixelTether core while the
 * link agent (pt_netlink.c, the code the phone app runs after "Join a room") serves link.sock and has already paired
 * with the other instance. The core finds the link by itself (pt_li_get), R2 starts it exactly as on a console.
 * Run two instances (host + guest) with tools/t_frontend_link.sh.
 * usage: pt_fe_link_test <core.so> <rom> <workdir> <host|guest> <local_ip> <peer_ip> <port> <start_epoch> <seconds> <label>
 * Prints RESULT <label>=PASS|FAIL plus the numbers; exit 0 = PASS. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "pt_frontend.h"
#include "pt_netlink.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL: " __VA_ARGS__); printf("\n"); fflush(stdout); } } while (0)
static int n_connected, n_waiting, n_auth, n_end;
static void lg(const char *l)
{
  if (strstr(l, "Cable Link connected.")) n_connected++;
  if (strstr(l, "Waiting for the other console")) n_waiting++;
  if (strstr(l, "authenticated (pt7)")) n_auth++;
  if (strstr(l, "Cable Link disconnected")) n_end++;
  if (getenv("FE_DEBUG")) fprintf(stderr, "[fe] %s\n", l);
}
static void nlg(const char *l) { if (getenv("FE_DEBUG")) fprintf(stderr, "[nl] %s\n", l); }

static double now_s(void) { struct timespec t; clock_gettime(CLOCK_REALTIME, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static void sleep_until(double t) { double d = t - now_s(); if (d > 0) usleep((useconds_t)(d * 1e6)); }

int main(int argc, char **argv)
{
  if (argc < 11) { fprintf(stderr, "usage\n"); return 2; }
  const char *core = argv[1], *rom = argv[2], *work = argv[3], *role = argv[4], *local = argv[5], *peer = argv[6], *label = argv[10];
  int port = atoi(argv[7]);
  double start = atof(argv[8]), secs = atof(argv[9]);
  char sys[700], sav[700], st[700], srm[760], err[256] = "", cmd[800];
  snprintf(cmd, sizeof(cmd), "rm -rf '%s'", work); if (system(cmd)) return 2;
  snprintf(sys, sizeof(sys), "%s/system", work); snprintf(sav, sizeof(sav), "%s/save", work);
  snprintf(st, sizeof(st), "%s/pt/status.json", work);
  snprintf(cmd, sizeof(cmd), "mkdir -p '%s/pt'", work); if (system(cmd)) return 2;
  /* what the Android app does after joining: cores read <dir>/link.sock from the process environment */
  setenv("PIXELTETHER_STATUS", st, 1);
  char dir[760]; snprintf(dir, sizeof(dir), "%s/pt", work);
  struct pt_nl_cfg nc = { local, peer, role, label, NULL, port, dir, 0, 1, nlg };
  struct pt_nl *nl = pt_nl_open(&nc, err, sizeof(err));
  CHECK(nl, "agent: %s", err);
  if (!nl) { printf("RESULT %s=FAIL\n", label); return 1; }
  char js[700];
  int up = 0;
  for (int i = 0; i < 400 && !up; i++) { if (pt_nl_status(nl, js, sizeof(js)) && strstr(js, "\"state\": \"connected\"")) up = 1; else usleep(25000); }
  CHECK(up, "agent connected to the other instance");
  struct pt_fe_cfg c = { core, rom, sys, sav, "game", 0, "", lg };
  struct pt_fe *f = pt_fe_open(&c, err, sizeof(err));
  CHECK(f, "open core: %s", err);
  if (!f) { pt_nl_close(nl); printf("RESULT %s=FAIL\n", label); return 1; }
  CHECK(pt_fe_start(f) == 0, "start");
  sleep_until(start);
  pt_fe_set_input(f, 1u << 13);                       /* R2: start the link (bit 13 of the libretro joypad) */
  usleep(300000);
  pt_fe_set_input(f, 0);
  sleep_until(start + secs);
  CHECK(n_waiting >= 1, "R2 showed 'Waiting for the other console' (%d)", n_waiting);
  CHECK(n_connected == 1, "'Cable Link connected.' once (%d)", n_connected);
  CHECK(n_auth == 1, "core completed the pt7 authentication with the key from link.sock (%d)", n_auth);
  pt_fe_stop(f);
  int sr = pt_fe_save_sram(f);
  pt_fe_close(f);
  snprintf(srm, sizeof(srm), "%s/game.srm", sav);
  FILE *fp = fopen(srm, "rb");
  unsigned char b[8192];
  size_t n = fp ? fread(b, 1, sizeof(b), fp) : 0;
  if (fp) fclose(fp);
  long cnt = n >= 2 ? (b[0] | b[1] << 8) : -1;     /* the ROM mirrors its valid transfer count in SRAM */
  CHECK(sr == 0 && n == 8192 && cnt > 300, "valid link transfers counted in SRAM: %ld (srm rc %d, %zu bytes)", cnt, sr, n);
  pt_nl_close(nl);
  printf("RESULT %s=%s transfers=%ld connected_msgs=%d auth=%d\n", label, fails ? "FAIL" : "PASS", cnt, n_connected, n_auth);
  return fails ? 1 : 0;
}
