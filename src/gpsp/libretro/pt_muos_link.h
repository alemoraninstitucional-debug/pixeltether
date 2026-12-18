/* PixelTether: link parameters from the muOS Device Link status file.
 *
 * Fallback used when no PixelTether app session is present (or it is stale):
 * muOS writes /run/muos/network/link (overridable with PT_MUOS_LINK_FILE) with
 * key=value lines: status, cable, interface, mac, peer_mac, address,
 * peer_address. The exact on-device format is NOT verified, so the parser is
 * deliberately tolerant: "key=value" or "key: value", quotes, whitespace,
 * '#' comments, an optional "export ", a trailing comma, CIDR suffixes.
 *
 * Accepted only if status is paired/connected and address and peer_address are
 * valid, distinct IPv4 addresses. The lower address is the host/server.
 *
 * There is no app session, so there is no secret to share. A key and id are
 * derived from the two addresses only (same on both consoles). This keeps the
 * framing/HMAC code unchanged but gives integrity against noise, not secrecy
 * or authentication: anyone on the cable-local subnet can compute it.
 *
 * Identical copies live in the gpSP and Gambatte trees (header only, C99, no
 * libc network calls). Needs pt_sha256.h. */
#ifndef PT_MUOS_LINK_H
#define PT_MUOS_LINK_H

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include "pt_sha256.h"

#define PT_MUOS_DEFAULT_FILE "/run/muos/network/link"
#define PT_MUOS_RECHECK_MS 2000

typedef struct {
  char local_ip[16], peer_ip[16];
  int host;               /* 1 when local address < peer address */
  uint8_t key[32], id[8]; /* derived, see above */
} pt_muos_link;

/* Set by pt_muos_parse: 1 when the file definitively says "not linked"
 * (status waiting/unplugged/absent), so the interface probe must not override it;
 * and the interface the file names (maybe "-" or empty). */
static int pt_muos_definitive;
static char pt_muos_iface_hint[32];

static int pt_muos_ip(const char *s, char out[16], uint32_t *num)
{
  unsigned o[4], i = 0, n = 0;
  uint32_t v = 0;
  const char *p = s;
  for (i = 0; i < 4; i++) {
    unsigned d = 0, val = 0;
    while (*p >= '0' && *p <= '9') { val = val * 10 + (unsigned)(*p - '0'); if (++d > 3) return 0; p++; }
    if (!d || val > 255) return 0;
    o[i] = val;
    if (i < 3) { if (*p != '.') return 0; p++; }
  }
  if (*p && *p != '/') return 0;          /* strip /prefix */
  if (*p == '/') {
    p++;
    if (!(*p >= '0' && *p <= '9')) return 0;
    while (*p >= '0' && *p <= '9') { n = n * 10 + (unsigned)(*p - '0'); if (n > 32) return 0; p++; }
    if (*p) return 0;
  }
  v = (o[0] << 24) | (o[1] << 16) | (o[2] << 8) | o[3];
  if (v == 0 || o[0] >= 224 || (o[0] == 127 && !getenv("PT_MUOS_ALLOW_LOOPBACK"))) return 0;   /* unspecified, loopback, multicast/broadcast */
  snprintf(out, 16, "%u.%u.%u.%u", o[0], o[1], o[2], o[3]);
  *num = v;
  return 1;
}

static int pt_muos_ieq(const char *a, const char *b)
{
  for (; *a && *b; a++, b++) {
    char x = *a, y = *b;
    if (x >= 'A' && x <= 'Z') x = (char)(x + 32);
    if (y >= 'A' && y <= 'Z') y = (char)(y + 32);
    if (x != y) return 0;
  }
  return !*a && !*b;
}

static void pt_muos_trim(char **b, char **e)
{
  while (*b < *e && (**b == ' ' || **b == '\t' || **b == '\r')) (*b)++;
  while (*e > *b && ((*e)[-1] == ' ' || (*e)[-1] == '\t' || (*e)[-1] == '\r')) (*e)--;
}

static void pt_muos_fill(pt_muos_link *out, const char *la, const char *pa, uint32_t a, uint32_t p)
{
  char lo[16], hi[16];
  pt_sha256 c;
  uint8_t h[32];
  memset(out, 0, sizeof(*out));
  memcpy(out->local_ip, la, 16);
  memcpy(out->peer_ip, pa, 16);
  out->host = a < p;
  memcpy(lo, a < p ? la : pa, 16);
  memcpy(hi, a < p ? pa : la, 16);
  pt_sha256_init(&c);
  pt_sha256_update(&c, "PixelTether muOS Device Link key v1\n", 35);
  pt_sha256_update(&c, lo, strlen(lo));
  pt_sha256_update(&c, "\n", 1);
  pt_sha256_update(&c, hi, strlen(hi));
  pt_sha256_final(&c, out->key);
  pt_sha256_init(&c);
  pt_sha256_update(&c, "PixelTether muOS Device Link id v1\n", 35);
  pt_sha256_update(&c, lo, strlen(lo));
  pt_sha256_update(&c, "\n", 1);
  pt_sha256_update(&c, hi, strlen(hi));
  pt_sha256_final(&c, h);
  memcpy(out->id, h, 8);
}

/* 1 = valid link parsed into *out, 0 = not usable (waiting, missing, garbage). */
static int pt_muos_parse(const char *text, size_t len, pt_muos_link *out)
{
  char status[32] = "", addr[64] = "", peer[64] = "", iface[32] = "";
  pt_muos_definitive = 0;
  pt_muos_iface_hint[0] = 0;
  char line[256];
  size_t pos = 0;
  while (pos < len) {
    size_t e = pos;
    while (e < len && text[e] != '\n') e++;
    size_t ll = e - pos;
    if (ll >= sizeof(line)) ll = sizeof(line) - 1;
    memcpy(line, text + pos, ll);
    line[ll] = 0;
    pos = e + 1;
    char *b = line, *en = line + ll, *sep;
    pt_muos_trim(&b, &en);
    if (b == en || *b == '#' || *b == ';') continue;
    *en = 0;
    if (!strncmp(b, "export ", 7)) { b += 7; pt_muos_trim(&b, &en); }
    sep = b;
    while (*sep && *sep != '=' && *sep != ':') sep++;   /* MAC values contain ':', keys never do */
    if (!*sep) continue;
    char *kb = b, *ke = sep, *vb = sep + 1, *ve = en;
    pt_muos_trim(&kb, &ke);
    pt_muos_trim(&vb, &ve);
    while (kb < ke && (*kb == '"' || *kb == '\'' || *kb == '{')) kb++;
    while (ke > kb && (ke[-1] == '"' || ke[-1] == '\'')) ke--;
    while (ve > vb && (ve[-1] == ',' || ve[-1] == ';' || ve[-1] == '}')) ve--;
    pt_muos_trim(&vb, &ve);
    if (ve - vb >= 2 && (*vb == '"' || *vb == '\'') && ve[-1] == *vb) { vb++; ve--; }
    pt_muos_trim(&vb, &ve);
    *ke = 0; *ve = 0;
    char *dst = NULL; size_t cap = 0;
    if (pt_muos_ieq(kb, "status")) { dst = status; cap = sizeof(status); }
    else if (pt_muos_ieq(kb, "interface") || pt_muos_ieq(kb, "iface")) { dst = iface; cap = sizeof(iface); }
    else if (pt_muos_ieq(kb, "address") || pt_muos_ieq(kb, "ip") || pt_muos_ieq(kb, "local_ip") ||
             pt_muos_ieq(kb, "local_address")) { dst = addr; cap = sizeof(addr); }
    else if (pt_muos_ieq(kb, "peer_address") || pt_muos_ieq(kb, "peer_ip") || pt_muos_ieq(kb, "remote_ip") ||
             pt_muos_ieq(kb, "remote_address")) { dst = peer; cap = sizeof(peer); }
    if (dst && !*dst) snprintf(dst, cap, "%s", vb);   /* first one wins */
  }
  if (iface[0] && strcmp(iface, "-") && strlen(iface) < sizeof(pt_muos_iface_hint))
    snprintf(pt_muos_iface_hint, sizeof(pt_muos_iface_hint), "%s", iface);
  if (pt_muos_ieq(status, "waiting") || pt_muos_ieq(status, "unplugged") || pt_muos_ieq(status, "absent")) {
    pt_muos_definitive = 1;
    return 0;
  }
  {
    static const char *const ok[] = { "paired", "connected", "linked", "up", "online", "active", "ready" };
    unsigned i, good = 0;
    for (i = 0; i < sizeof(ok) / sizeof(ok[0]); i++) good |= (unsigned)pt_muos_ieq(status, ok[i]);
    if (!good) return 0;
  }
  uint32_t a, p;
  char la[16], pa[16];
  if (!pt_muos_ip(addr, la, &a) || !pt_muos_ip(peer, pa, &p) || a == p) return 0;
  pt_muos_fill(out, la, pa, a, p);
  return 1;
}

static int pt_muos_read(pt_muos_link *out)
{
  const char *path = getenv("PT_MUOS_LINK_FILE");
  char buf[2048];
  size_t n;
  FILE *f;
  if (!path || !*path) path = PT_MUOS_DEFAULT_FILE;
  f = fopen(path, "rb");
  if (!f) { pt_muos_definitive = 0; pt_muos_iface_hint[0] = 0; return 0; }
  n = fread(buf, 1, sizeof(buf) - 1, f);
  fclose(f);
  buf[n] = 0;
  return pt_muos_parse(buf, n, out);
}

/* An interface name pt_muos_probe considers (usblink*). */
static int pt_muos_ifname_ok(const char *n)
{
  return !strncmp(n, "usblink", 7) || (pt_muos_iface_hint[0] && !strcmp(n, pt_muos_iface_hint));
}

/* Format-independent fallback: usblink* with 169.254.x.1|2/24 -> peer is the
 * other of .1/.2. PT_MUOS_FAKE_IFADDR="usblink0=169.254.37.2/24[,..]" replaces
 * getifaddrs() for tests. Returns 1 and fills *out when found. */
static int pt_muos_try_addr(const char *name, uint32_t ip, unsigned prefix, pt_muos_link *out)
{
  uint32_t peer;
  char la[16], pa[16];
  if (!pt_muos_ifname_ok(name) || prefix != 24 || (ip >> 16) != 0xA9FEu) return 0;
  if ((ip & 255) == 1) peer = ip + 1;
  else if ((ip & 255) == 2) peer = ip - 1;
  else return 0;
  snprintf(la, 16, "%u.%u.%u.%u", ip >> 24, (ip >> 16) & 255, (ip >> 8) & 255, ip & 255);
  snprintf(pa, 16, "%u.%u.%u.%u", peer >> 24, (peer >> 16) & 255, (peer >> 8) & 255, peer & 255);
  pt_muos_fill(out, la, pa, ip, peer);
  return 1;
}

static int pt_muos_probe(pt_muos_link *out)
{
  const char *fake = getenv("PT_MUOS_FAKE_IFADDR");
  if (fake && *fake) {
    char buf[256], *tok, *sv = NULL;
    snprintf(buf, sizeof(buf), "%s", fake);
    for (tok = strtok_r(buf, ", ", &sv); tok; tok = strtok_r(NULL, ", ", &sv)) {
      char *eq = strchr(tok, '=');
      char ipb[16];
      uint32_t ip;
      unsigned pre = 0;
      char *sl;
      if (!eq) continue;
      *eq = 0;
      sl = strchr(eq + 1, '/');
      if (!sl) continue;
      pre = (unsigned)atoi(sl + 1);
      if (!pt_muos_ip(eq + 1, ipb, &ip)) continue;
      if (pt_muos_try_addr(tok, ip, pre, out)) return 1;
    }
    return 0;
  }
  {
    struct ifaddrs *ifa, *i;
    int found = 0;
    if (getifaddrs(&ifa)) return 0;
    for (i = ifa; i && !found; i = i->ifa_next) {
      uint32_t ip, mask;
      unsigned pre = 0;
      if (!i->ifa_addr || !i->ifa_netmask || i->ifa_addr->sa_family != AF_INET || !pt_muos_ifname_ok(i->ifa_name))
        continue;
      ip = ntohl(((struct sockaddr_in *)i->ifa_addr)->sin_addr.s_addr);
      mask = ntohl(((struct sockaddr_in *)i->ifa_netmask)->sin_addr.s_addr);
      while (mask & 0x80000000u) { pre++; mask <<= 1; }
      found = pt_muos_try_addr(i->ifa_name, ip, pre, out);
    }
    freeifaddrs(ifa);
    return found;
  }
}

/* 1 when there is anything worth waiting for (a link file, or a usblink iface/fake). */
static int pt_muos_candidate(void)
{
  const char *lf = getenv("PT_MUOS_LINK_FILE");
  const char *fake = getenv("PT_MUOS_FAKE_IFADDR");
  struct ifaddrs *ifa, *i;
  int r = 0;
  if (!lf || !*lf) lf = PT_MUOS_DEFAULT_FILE;
  if (!access(lf, R_OK) || (fake && *fake)) return 1;
  if (getifaddrs(&ifa)) return 0;
  for (i = ifa; i && !r; i = i->ifa_next) r = i->ifa_name && pt_muos_ifname_ok(i->ifa_name);
  freeifaddrs(ifa);
  return r;
}

/* Order: muOS link file (authoritative when it parses), then the interface
 * probe only if the file is absent or unusable. */
static int pt_muos_get(pt_muos_link *out)
{
  if (pt_muos_read(out)) return 1;
  if (pt_muos_definitive) return 0;   /* file exists and says not linked: ignore stale iface addresses */
  return pt_muos_probe(out);
}

static int64_t pt_muos_now_ms(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

#endif
