/* Test of the phone's link agent (pt_netlink.c) on loopback, reading the link info the way the cores do: with the
 * real pt_linkinfo.h (pt_li_get) of the gpSP / Gambatte cores.
 *   psk       WPA2 passphrases equal backend/net_wfd.py psk_for() (expected strings computed with that Python function)
 *   pair      two agents (127.0.0.2 host, 127.0.0.3 guest) pair over UDP: codes equal, no key before both confirmed
 *   linkinfo  pt_li_get() answers PT_LI_LINKED with role/ips/session id+key; abstract name @pixeltether-link works
 *   reject    a rejected pairing ends in msg.pair_rejected on the other side, never a key
 * Prints RESULT lines. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include "pt_linkinfo.h"
#include "pt_netlink.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)

static void lg(const char *l) { if (getenv("NL_DEBUG")) fprintf(stderr, "[nl] %s\n", l); }

static int wait_state(struct pt_nl *n, const char *state, int ms)
{
  char st[700], pat[64];
  snprintf(pat, sizeof(pat), "\"state\": \"%s\"", state);
  for (int i = 0; i < ms / 20; i++) {
    if (pt_nl_status(n, st, sizeof(st)) && strstr(st, pat)) return 1;
    usleep(20000);
  }
  return 0;
}

static int value(struct pt_nl *n, const char *key, char *out, size_t len)
{
  char st[700];
  pt_nl_status(n, st, sizeof(st));
  return pt_li_value(st, key, out, len);
}

/* what a core sees when PIXELTETHER_STATUS points into `dir` */
static int core_view(const char *dir, char *doc, size_t len)
{
  char env[600];
  snprintf(env, sizeof(env), "%s/status.json", dir);
  setenv("PIXELTETHER_STATUS", env, 1);
  pt_li_invalidate();
  return pt_li_get(doc, len);
}

int main(void)
{
  static const struct { const char *ssid, *psk; } V[] = {
    { "PixelTether-blue123-ab12", "62f1d21d1904edde" }, { "PixelTether-rg353v-0f3c", "56ab62f7e09b6e51" },
    { "PixelTether-x", "dc086700f0b32fcb" }, { "PixelTether-a_b.c-9f9f.cd34", "2facf247fbb74a21" },
    { "PixelTether-miyoo-3a4b", "8aa5ea9a95b79c5f" } };
  char p[17];
  int f0 = fails;
  for (unsigned i = 0; i < sizeof(V) / sizeof(V[0]); i++) {
    CHECK(!pt_nl_psk(V[i].ssid, p) && !strcmp(p, V[i].psk), "psk(%s) = %s, expected %s", V[i].ssid, p, V[i].psk);
  }
  printf("RESULT psk=%s (5 SSIDs equal net_wfd.psk_for)\n", fails == f0 ? "PASS" : "FAIL");

  char base[] = "/tmp/pt_nl_test_XXXXXX", da[600], db[600], err[200] = "", docA[PT_LI_DOC], docB[PT_LI_DOC], t1[96], t2[96];
  if (!mkdtemp(base)) return 2;
  snprintf(da, sizeof(da), "%s/a", base); snprintf(db, sizeof(db), "%s/b", base);
  unsetenv("PIXELTETHER_STATUS");
  struct pt_nl_cfg ca = { "127.0.0.2", "127.0.0.3", "host", "console-a", NULL, 47791, da, 1, 0, lg };
  struct pt_nl_cfg cb = { "127.0.0.3", "127.0.0.2", "guest", "phone-b", NULL, 47791, db, 0, 0, lg };
  struct pt_nl *A = pt_nl_open(&ca, err, sizeof(err));
  CHECK(A, "open A: %s", err);
  struct pt_nl *B = pt_nl_open(&cb, err, sizeof(err));
  CHECK(B, "open B: %s", err);
  if (!A || !B) { printf("RESULT pair=FAIL\n"); return 1; }
  int f1 = fails;
  CHECK(wait_state(A, "pairing", 5000) && wait_state(B, "pairing", 5000), "both reach pairing");
  char ca4[8] = "", cb4[8] = "";
  value(A, "code", ca4, sizeof(ca4)); value(B, "code", cb4, sizeof(cb4));
  CHECK(strlen(ca4) == 4 && !strcmp(ca4, cb4), "codes equal (%s / %s)", ca4, cb4);
  value(A, "peer_name", t1, sizeof(t1)); value(B, "peer_name", t2, sizeof(t2));
  CHECK(!strcmp(t1, "phone-b") && !strcmp(t2, "console-a"), "peer names shown (%s / %s)", t1, t2);
  int r = core_view(da, docA, sizeof(docA));
  CHECK(r == PT_LI_NOT_LINKED && !strstr(docA, "session_key"), "before the confirmation a core sees not linked and no key (rc %d)", r);
  CHECK(pt_nl_confirm(A) == 0, "confirm A");
  usleep(1500000);
  CHECK(wait_state(A, "pairing", 100) && !strstr((pt_nl_link_info(A, docA, sizeof(docA)), docA), "session_key"),
        "only one side confirmed: not connected, still no key");
  CHECK(pt_nl_confirm(B) == 0, "confirm B");
  CHECK(wait_state(A, "connected", 8000) && wait_state(B, "connected", 8000), "both connected after both confirmations");
  printf("RESULT pair=%s code=%s\n", fails == f1 ? "PASS" : "FAIL", ca4);

  f1 = fails;
  char role[16], loc[32], peer[32], sid1[32], key1[80], sid2[32], key2[80], tr[24], st[24], kind[16];
  r = core_view(da, docA, sizeof(docA));
  CHECK(r == PT_LI_LINKED, "core A: pt_li_get = linked (rc %d)", r);
  pt_li_value(docA, "role", role, sizeof(role)); pt_li_value(docA, "local_ip", loc, sizeof(loc));
  pt_li_value(docA, "peer_ip", peer, sizeof(peer)); pt_li_value(docA, "session_id", sid1, sizeof(sid1));
  pt_li_value(docA, "session_key", key1, sizeof(key1)); pt_li_value(docA, "transport", tr, sizeof(tr));
  pt_li_value(docA, "state", st, sizeof(st)); pt_li_value(docA, "peer_kind", kind, sizeof(kind));
  CHECK(!strcmp(role, "host") && !strcmp(loc, "127.0.0.2") && !strcmp(peer, "127.0.0.3") && !strcmp(st, "connected") &&
        !strcmp(tr, "wifi-direct") && !strcmp(kind, "console"), "core A doc: %s %s %s %s %s", role, loc, peer, st, tr);
  r = core_view(db, docB, sizeof(docB));
  CHECK(r == PT_LI_LINKED, "core B: pt_li_get = linked (rc %d)", r);
  pt_li_value(docB, "role", role, sizeof(role)); pt_li_value(docB, "peer_ip", peer, sizeof(peer));
  pt_li_value(docB, "session_id", sid2, sizeof(sid2)); pt_li_value(docB, "session_key", key2, sizeof(key2));
  CHECK(!strcmp(role, "guest") && !strcmp(peer, "127.0.0.2"), "core B doc: %s %s", role, peer);
  CHECK(strlen(sid1) == 16 && strlen(key1) == 64 && !strcmp(sid1, sid2) && !strcmp(key1, key2), "same 16-hex session id and 64-hex key on both sides");
  {   /* the abstract name (default state directory: no PIXELTETHER_STATUS) serves agent A */
    unsetenv("PIXELTETHER_STATUS"); pt_li_invalidate();
    r = pt_li_get(docB, sizeof(docB));
    pt_li_value(docB, "role", role, sizeof(role));
    CHECK(r == PT_LI_LINKED && !strcmp(role, "host"), "@pixeltether-link answers (rc %d role %s)", r, role);
  }
  {   /* the document equals what linkd.link_info() produces: the same key set */
    static const char *K[] = { "service", "pid", "state", "reason", "message", "role", "transport", "usb_via", "usb_stack",
                               "local_ip", "peer_ip", "peer_name", "qos", "rom_share", "profile", "peer_kind", "session_id", "session_key" };
    int miss = 0;
    char pat[40];
    for (unsigned i = 0; i < sizeof(K) / sizeof(K[0]); i++) { snprintf(pat, sizeof(pat), "\"%s\"", K[i]); if (!strstr(docA, pat)) miss++; }
    CHECK(!miss, "link info has every linkd key (%d missing)", miss);
  }
  {   /* the UI document never carries the key */
    char ui[700];
    pt_nl_status(A, ui, sizeof(ui));
    CHECK(!strstr(ui, "session_key") && !strstr(ui, key1), "UI status has no key");
  }
  {   /* a probe goes both ways: RTT measured */
    char rtt[24] = "";
    for (int i = 0; i < 300 && !value(A, "rtt_ms", rtt, sizeof(rtt)); i++) usleep(20000);
    CHECK(rtt[0], "RTT measured by the heartbeat probes");
  }
  printf("RESULT linkinfo=%s session=%.8s...\n", fails == f1 ? "PASS" : "FAIL", sid1);
  pt_nl_close(A); pt_nl_close(B);
  CHECK(access(da, F_OK) == 0, "dir kept");
  {   /* no link.sock left behind, no abstract listener */
    char path[700];
    snprintf(path, sizeof(path), "%s/link.sock", da);
    CHECK(access(path, F_OK) != 0, "link.sock removed on close");
    unsetenv("PIXELTETHER_STATUS"); pt_li_invalidate();
    CHECK(pt_li_get(docA, sizeof(docA)) == PT_LI_NO_SERVICE, "abstract name gone after close");
  }

  f1 = fails;
  snprintf(da, sizeof(da), "%s/c", base); snprintf(db, sizeof(db), "%s/d", base);
  struct pt_nl_cfg cc = { "127.0.0.2", "127.0.0.3", "host", "console-c", NULL, 47792, da, 0, 0, lg };
  struct pt_nl_cfg cd = { "127.0.0.3", "127.0.0.2", "guest", "phone-d", NULL, 47792, db, 0, 0, lg };
  struct pt_nl *C = pt_nl_open(&cc, err, sizeof(err)), *D = pt_nl_open(&cd, err, sizeof(err));
  CHECK(C && D, "open C/D: %s", err);
  if (C && D) {
    CHECK(wait_state(C, "pairing", 5000) && wait_state(D, "pairing", 5000), "C/D pairing");
    CHECK(pt_nl_reject(D) == 0, "reject D");
    CHECK(wait_state(C, "error", 5000), "C ends in error after the reject");
    char msg[40] = "";
    value(C, "message", msg, sizeof(msg));
    CHECK(!strcmp(msg, "msg.pair_rejected"), "C message = %s", msg);
    pt_nl_link_info(C, docA, sizeof(docA));
    CHECK(!strstr(docA, "session_key"), "no key after a reject");
  }
  printf("RESULT reject=%s\n", fails == f1 ? "PASS" : "FAIL");
  if (C) pt_nl_close(C);
  if (D) pt_nl_close(D);
  { char cmd[700]; snprintf(cmd, sizeof(cmd), "rm -rf '%s'", base); if (system(cmd)) {} }
  printf("RESULT netlink=%s\n", fails ? "FAIL" : "PASS");
  return fails ? 1 : 0;
}
