/* PC x86_64 test suite for Android stage 2 (phone hosting a console-style room):
 *   1) self <gpsp.so> <rom.gba> <workdir> [gambatte.so gb_master.gb gb_slave.gb]
 *      - netlink_abstract: dynamic host (peer_ip=NULL) latches guest on same /24, pairs via PTC7, serves linkd-format
 *        JSON on @pixeltether-link ONLY while connected, matches session id/key, tears down cleanly.
 *      - netlink_core_gpsp: two processes (Host serving ONLY @pixeltether-link with PIXELTETHER_STATUS unset; Guest
 *        serving <dir>/link.sock) load REAL gpsp_libretro.so via pt_frontend.c, press R2, read link info via pt_li_get,
 *        and establish a real authenticated console-to-console Cable Link.
 *      - netlink_core_gambatte (when gambatte.so + ROMs exist): same test with REAL gambatte_pixeltether_libretro.so,
 *        verifying "Cable Link connected." and real link transfers counted in SRAM.
 *   2) peer <local_ip> <peer_ip|any> <port> <sockdir|none> <role> [auto]
 *      - stdin/stdout driver used by tests/pt_netlink_console_py.py to pair C pth_pair / pt_netlink against the
 *        console's real backend/net_pair.py and backend/linkd.py. */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "pt_frontend.h"
#include "pt_netlink.h"
#include "pth_pair.h"

#define ABSTRACT_NAME "pixeltether-link"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL: " __VA_ARGS__); printf("\n"); fflush(stdout); } } while (0)

static void nl_dbg(const char *l) { if (getenv("NL_DEBUG")) fprintf(stderr, "[nl] %s\n", l); }

static int jstr(const char *doc, const char *key, char *out, size_t cap)
{
  out[0] = 0;
  return pth_json_str(doc, strlen(doc), key, out, cap) == 0;
}

static int wait_state(struct pt_nl *n, const char *state, int ms)
{
  char st[768], pat[64];
  snprintf(pat, sizeof(pat), "\"state\": \"%s\"", state);
  for (int i = 0; i < ms / 20; i++) {
    if (pt_nl_status(n, st, sizeof(st)) && strstr(st, pat)) return 1;
    usleep(20000);
  }
  return 0;
}

static ssize_t query_abstract(char *out, size_t cap)
{
  struct sockaddr_un a;
  struct timeval tv = { 1, 0 };
  int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
  if (fd < 0) return -1;
  memset(&a, 0, sizeof(a));
  a.sun_family = AF_UNIX;
  memcpy(a.sun_path + 1, ABSTRACT_NAME, sizeof(ABSTRACT_NAME) - 1);
  socklen_t alen = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + sizeof(ABSTRACT_NAME) - 1);
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
  setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
  if (connect(fd, (struct sockaddr *)&a, alen) != 0) { close(fd); return -1; }
  if (send(fd, "GET\n", 4, MSG_NOSIGNAL) != 4) { close(fd); return -1; }
  size_t n = 0;
  while (n + 1 < cap) {
    ssize_t r = recv(fd, out + n, cap - 1 - n, 0);
    if (r < 0 && errno == EINTR) continue;
    if (r <= 0) break;
    n += (size_t)r;
  }
  close(fd);
  out[n] = 0;
  return (ssize_t)n;
}

/* ---- 1. dynamic host + PTC7 + @pixeltether-link JSON check ------------------------------------------------ */
static void test_abstract(const char *work)
{
  int f0 = fails;
  char gdir[600], err[200] = "", st[768], doc[2048], gdoc[2048];
  snprintf(gdir, sizeof(gdir), "%s/abs_guest", work);
  struct pt_nl_cfg ch = { "127.0.0.2", NULL, "host", "phone-host", NULL, 47793, NULL, 1, 0, nl_dbg };
  /* the guest starts out guessing a phone game room ("android_host"); the pairing then says this host is a
   * console-style link (a phone in "Link with a console" advertises pk console), so the guest must switch */
  struct pt_nl_cfg cg = { "127.0.0.3", "127.0.0.2", "guest", "console-guest", NULL, 47793, gdir, 0, 1, nl_dbg, "android_host" };
  struct pt_nl *H = pt_nl_open(&ch, err, sizeof(err));
  CHECK(H != NULL, "open dynamic host: %s", err);
  if (!H) { printf("RESULT netlink_abstract=FAIL\n"); return; }
  CHECK(pt_nl_has_abstract(H) == 1, "host listens on @pixeltether-link");
  pt_nl_status(H, st, sizeof(st));
  CHECK(strstr(st, "\"state\": \"connecting\"") && strstr(st, "\"message\": \"msg.waiting_console\"") &&
        strstr(st, "\"peer_ip\": null"), "initial host status: %s", st);
  ssize_t nr = query_abstract(doc, sizeof(doc));
  CHECK(nr > 0 && strstr(doc, "\"state\": \"connecting\"") && strstr(doc, "\"reason\": \"not_linked\"") &&
        !strstr(doc, "session_key"), "abstract socket before pair has no key: %s", doc);

  struct pt_nl *G = pt_nl_open(&cg, err, sizeof(err));
  CHECK(G != NULL, "open guest: %s", err);
  if (!G) { pt_nl_close(H); printf("RESULT netlink_abstract=FAIL\n"); return; }

  CHECK(wait_state(H, "pairing", 6000), "dynamic host latches guest and reaches pairing");
  char hcode[16] = "", gcode[16] = "", peer_ip[32] = "", pname[32] = "";
  pt_nl_status(H, st, sizeof(st));
  jstr(st, "code", hcode, sizeof(hcode));
  jstr(st, "peer_ip", peer_ip, sizeof(peer_ip));
  jstr(st, "peer_name", pname, sizeof(pname));
  pt_nl_status(G, gdoc, sizeof(gdoc));
  jstr(gdoc, "code", gcode, sizeof(gcode));
  CHECK(!strcmp(peer_ip, "127.0.0.3"), "host latched guest IP 127.0.0.3 (got %s)", peer_ip);
  CHECK(!strcmp(pname, "console-guest"), "host saw peer_name console-guest (got %s)", pname);
  CHECK(strlen(hcode) == 4 && !strcmp(hcode, gcode), "4-digit pairing codes equal (%s / %s)", hcode, gcode);

  nr = query_abstract(doc, sizeof(doc));
  CHECK(nr > 0 && !strstr(doc, "session_key"), "no session_key on @pixeltether-link before confirmation");

  CHECK(pt_nl_confirm(H) == 0, "confirm on host");
  CHECK(wait_state(H, "connected", 8000) && wait_state(G, "connected", 8000), "both reach connected");
  {
    char gli[1024];
    CHECK(pt_nl_link_info(G, gli, sizeof(gli)) > 0 && strstr(gli, "\"peer_kind\": \"console\"")
          && strstr(gli, "\"session_key\""), "guest link info: peer_kind console (from the pairing) with the session");
  }

  nr = query_abstract(doc, sizeof(doc));
  CHECK(nr > 0, "query @pixeltether-link while connected");
  char role[16] = "", lip[32] = "", pip[32] = "", pk[16] = "", sid[32] = "", key[80] = "", gsid[32] = "", gkey[80] = "";
  jstr(doc, "role", role, sizeof(role));
  jstr(doc, "local_ip", lip, sizeof(lip));
  jstr(doc, "peer_ip", pip, sizeof(pip));
  jstr(doc, "peer_kind", pk, sizeof(pk));
  jstr(doc, "session_id", sid, sizeof(sid));
  jstr(doc, "session_key", key, sizeof(key));
  pt_nl_link_info(G, gdoc, sizeof(gdoc));
  jstr(gdoc, "session_id", gsid, sizeof(gsid));
  jstr(gdoc, "session_key", gkey, sizeof(gkey));
  CHECK(!strcmp(role, "host") && !strcmp(lip, "127.0.0.2") && !strcmp(pip, "127.0.0.3") && !strcmp(pk, "console"),
        "abstract JSON fields wrong: %s", doc);
  CHECK(strlen(sid) == 16 && strlen(key) == 64 && !strcmp(sid, gsid) && !strcmp(key, gkey),
        "session_id / session_key match on both sides");
  {
    static const char *K[] = { "service", "state", "reason", "role", "transport", "local_ip", "peer_ip",
                               "peer_name", "session_id", "session_key", "qos", "profile", "peer_kind" };
    for (unsigned i = 0; i < sizeof(K) / sizeof(K[0]); i++) {
      char pat[40];
      snprintf(pat, sizeof(pat), "\"%s\"", K[i]);
      CHECK(strstr(doc, pat) != NULL, "missing key %s in abstract JSON", K[i]);
    }
  }
  pt_nl_status(H, st, sizeof(st));
  CHECK(!strstr(st, "session_key") && !strstr(st, key), "UI status never leaks session_key");
  CHECK(pt_nl_served(H) >= 3, "abstract server counted queries (%u)", pt_nl_served(H));

  pt_nl_close(G);
  pt_nl_close(H);
  CHECK(query_abstract(doc, sizeof(doc)) < 0, "@pixeltether-link closed cleanly after pt_nl_close");
  printf("RESULT netlink_abstract=%s code=%s\n", fails == f0 ? "PASS" : "FAIL", hcode);
  fflush(stdout);
}

/* ---- 2. REAL x86_64 core reading @pixeltether-link via pt_li_get and linking live ------------------------- */
static volatile int g_linked_msg;
static volatile int g_auth_msg;

static void core_log_cb(const char *l)
{
  if (strstr(l, "Cable Link connected.")) g_linked_msg++;
  if (strstr(l, "authenticated (pt7)")) g_auth_msg++;
  if (getenv("NL_DEBUG")) fprintf(stderr, "[fe %d] %s\n", (int)getpid(), l);
}

static int run_core_side(const char *core, const char *rom, const char *work, const char *role,
                         const char *local, const char *peer, int port, int use_abstract,
                         const char *init_opts, int want_sram_transfers)
{
  char sys[600], sav[600], ptdir[600], stenv[640], err[256] = "", msg[160];
  snprintf(sys, sizeof(sys), "%s/sys", work);
  snprintf(sav, sizeof(sav), "%s/save", work);
  snprintf(ptdir, sizeof(ptdir), "%s/pt", work);
  mkdir(work, 0700);
  if (use_abstract) {
    unsetenv("PIXELTETHER_STATUS");
  } else {
    mkdir(ptdir, 0700);
    snprintf(stenv, sizeof(stenv), "%s/status.json", ptdir);
    setenv("PIXELTETHER_STATUS", stenv, 1);
  }
  struct pt_nl_cfg nc = { local, peer, role, use_abstract ? "phone-host" : "console-guest", NULL, port,
                          use_abstract ? NULL : ptdir, use_abstract, 1, nl_dbg };
  struct pt_nl *nl = pt_nl_open(&nc, err, sizeof(err));
  if (!nl) { fprintf(stderr, "netlink %s open failed: %s\n", role, err); return 10; }
  if (use_abstract && !pt_nl_has_abstract(nl)) { pt_nl_close(nl); return 11; }
  if (!wait_state(nl, "connected", 10000)) {
    fprintf(stderr, "netlink %s did not reach connected\n", role);
    pt_nl_close(nl);
    return 12;
  }

  g_linked_msg = 0;
  g_auth_msg = 0;
  struct pt_fe_cfg fc = { core, rom, sys, sav, "game", 0, init_opts, core_log_cb };
  struct pt_fe *fe = pt_fe_open(&fc, err, sizeof(err));
  if (!fe) { fprintf(stderr, "core %s open failed: %s\n", role, err); pt_nl_close(nl); return 13; }
  if (pt_fe_start(fe) != 0) { pt_fe_close(fe); pt_nl_close(nl); return 14; }

  usleep(300000);
  pt_fe_set_input(fe, 1u << 13);   /* R2: toggle link */
  usleep(250000);
  pt_fe_set_input(fe, 0);

  int saw_osd = 0, linked = 0;
  for (int i = 0; i < 120; i++) {  /* up to 12 s */
    while (pt_fe_next_message(fe, msg, sizeof(msg))) {
      saw_osd++;
      if (strstr(msg, "Cable Link connected.")) linked = 1;
    }
    if (g_linked_msg > 0) linked = 1;
    if (linked && !want_sram_transfers) break;
    if (linked && want_sram_transfers && i >= 60) break;
    usleep(100000);
  }
  if (linked) usleep(want_sram_transfers ? 1500000 : 500000);

  unsigned served = pt_nl_served(nl);
  uint64_t frames = pt_fe_frames(fe);
  pt_fe_stop(fe);
  int sr = pt_fe_save_sram(fe);
  pt_fe_close(fe);
  pt_nl_close(nl);

  long xfers = -1;
  if (want_sram_transfers) {
    char srm[660];
    snprintf(srm, sizeof(srm), "%s/game.srm", sav);
    FILE *fp = fopen(srm, "rb");
    unsigned char b[8192];
    size_t n = fp ? fread(b, 1, sizeof(b), fp) : 0;
    if (fp) fclose(fp);
    if (n >= 2) xfers = (long)(b[0] | (b[1] << 8));
  }
  if (getenv("NL_DEBUG"))
    fprintf(stderr, "[%s] linked=%d osd=%d served=%u frames=%llu sr=%d xfers=%ld\n",
            role, linked, saw_osd, served, (unsigned long long)frames, sr, xfers);
  if (!linked || served == 0 || frames < 10) return 20;
  if (want_sram_transfers && (sr != 0 || xfers <= 100)) return 21;
  return 0;
}

static void test_real_core(const char *tag, const char *core, const char *rom_host, const char *rom_guest,
                           const char *work, int port, const char *init_opts, int want_sram)
{
  int f0 = fails;
  char wh[600], wg[600];
  snprintf(wh, sizeof(wh), "%s/%s_host", work, tag);
  snprintf(wg, sizeof(wg), "%s/%s_guest", work, tag);

  pid_t pid = fork();
  if (pid < 0) { CHECK(0, "fork failed"); printf("RESULT %s=FAIL\n", tag); return; }
  if (pid == 0) {
    int rc = run_core_side(core, rom_guest, wg, "guest", "127.0.0.3", "127.0.0.2", port, 0, init_opts, want_sram);
    _exit(rc);
  }
  int hrc = run_core_side(core, rom_host, wh, "host", "127.0.0.2", NULL, port, 1, init_opts, want_sram);
  int status = 0;
  waitpid(pid, &status, 0);
  int grc = WIFEXITED(status) ? WEXITSTATUS(status) : 99;
  CHECK(hrc == 0, "%s host side failed (rc=%d)", tag, hrc);
  CHECK(grc == 0, "%s guest side failed (rc=%d)", tag, grc);
  printf("RESULT %s=%s (host_rc=%d guest_rc=%d via @pixeltether-link)\n", tag, fails == f0 ? "PASS" : "FAIL", hrc, grc);
  fflush(stdout);
}

/* ---- 3. interactive peer mode for Python net_pair.py / linkd.py interop ----------------------------------- */
static int run_peer(int argc, char **argv)
{
  if (argc < 7) { fprintf(stderr, "usage: room_netlink peer <local> <peer|any> <port> <dir|none> <role> [auto]\n"); return 2; }
  const char *peer = !strcmp(argv[3], "any") ? NULL : argv[3];
  const char *dir = !strcmp(argv[5], "none") ? NULL : argv[5];
  int use_abs = dir == NULL ? 1 : 0;
  struct pt_nl_cfg c = { argv[2], peer, argv[6], "phone-console", NULL, atoi(argv[4]), dir, use_abs,
                         argc > 7 && !strcmp(argv[7], "auto"), nl_dbg };
  char err[200] = "", st[768], last[768] = "", line[128];
  struct pt_nl *n = pt_nl_open(&c, err, sizeof(err));
  if (!n) { printf("ERROR %s\n", err); fflush(stdout); return 1; }
  printf("READY\n");
  fflush(stdout);
  for (;;) {
    struct pollfd p = { 0, POLLIN, 0 };
    if (poll(&p, 1, 50) > 0 && (p.revents & POLLIN)) {
      if (!fgets(line, sizeof(line), stdin)) break;
      if (!strncmp(line, "quit", 4)) break;
      if (!strncmp(line, "confirm", 7)) printf("confirm rc=%d\n", pt_nl_confirm(n));
      else if (!strncmp(line, "reject", 6)) printf("reject rc=%d\n", pt_nl_reject(n));
      else if (!strncmp(line, "info", 4)) { pt_nl_link_info(n, st, sizeof(st)); printf("INFO %s", st); }
    }
    if (pt_nl_status(n, st, sizeof(st)) && strcmp(st, last)) {
      printf("STATUS %s\n", st);
      snprintf(last, sizeof(last), "%s", st);
    }
    fflush(stdout);
  }
  pt_nl_close(n);
  return 0;
}

int main(int argc, char **argv)
{
  if (argc >= 2 && !strcmp(argv[1], "peer")) return run_peer(argc, argv);
  if (argc < 5 || strcmp(argv[1], "self")) {
    fprintf(stderr, "usage: room_netlink self <gpsp.so> <rom.gba> <workdir> [gambatte.so gb_master.gb gb_slave.gb]\n");
    return 2;
  }
  const char *gpsp = argv[2], *gba = argv[3], *work = argv[4];
  mkdir(work, 0700);
  test_abstract(work);
  test_real_core("netlink_core_gpsp", gpsp, gba, gba, work, 47794, "gpsp_drc=disabled\n", 0);
  if (argc >= 8 && access(argv[5], R_OK) == 0 && access(argv[6], R_OK) == 0 && access(argv[7], R_OK) == 0)
    test_real_core("netlink_core_gambatte", argv[5], argv[6], argv[7], work, 47795, "", 1);
  return fails ? 1 : 0;
}
