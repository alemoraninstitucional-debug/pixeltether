/* Console-side link agent of the phone (see pt_netlink.h). Mirrors backend/linkd.py (serve loop), net_echo.py,
 * net_pair.py and linksock.py; the wire is not changed. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#include "pt_netlink.h"
#include "pth_crypto.h"
#include "pth_pair.h"

#define DEF_PORT 47771                 /* contract.DIAG_PORT */
#define ABSTRACT_NAME "pixeltether-link"
#define PROBE_LEN 15                   /* 'PT1' + 4 byte seq + 8 random bytes */
#define PROBE_INTERVAL 2.0
#define PROBE_TIMEOUT 1.0
#define PEER_TIMEOUT 10.0
#define PAIR_TIMEOUT 120.0
#define CONFIRM_TIMEOUT 60.0
#define MAXPEND 8

enum { ST_CONNECTING = 0, ST_PAIRING, ST_CONNECTED, ST_ERROR };
static const char *const ST_NAME[] = { "connecting", "pairing", "connected", "error" };

struct pend { uint8_t d[PROBE_LEN]; double t; int used; };

struct pt_nl {
  char local[48], peer[48], role[8], name[28], transport[24], dir[480], path[540], peer_kind[16];
  int port, abstract, auto_confirm, dynamic_peer, have_peer, just_latched, has_abstract;
  int server_port, static_mode;
  unsigned served;
  uint32_t local_addr;
  void (*log)(const char *);
  int sock, psock, wake[2], lis[2], nlis;
  struct sockaddr_in peer_sa;
  pthread_t net_thr, srv_thr;
  int net_up, srv_up;
  volatile int stop;
  pthread_mutex_t mu;
  struct pth_pair pair;
  int paired, state, ever_linked, diag_ok, dead, heard;
  const char *message;
  double t0, pending_since, last_reply, peer_probe, rtt;
  char sid[17], keyhex[65], peer_name[28];
  struct pend pend[MAXPEND];
  uint32_t seq;
};

static double now_s(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (double)ts.tv_sec + ts.tv_nsec / 1e9;
}

static void nl_log(struct pt_nl *n, const char *fmt, ...)
{
  char b[300];
  va_list ap;
  if (!n->log) return;
  va_start(ap, fmt);
  vsnprintf(b, sizeof(b), fmt, ap);
  va_end(ap);
  n->log(b);                     /* never a key or a passphrase */
}

/* ---- key derivation (net_wfd.psk_for) --------------------------------------------------------------------- */
int pt_nl_psk(const char *ssid, char out[17])
{
  static const char K[] = "PixelTether/wifi-direct-ap/v1";
  uint8_t m[32];
  if (!ssid || !out) return -1;
  pth_hmac_sha256((const uint8_t *)K, sizeof(K) - 1, ssid, strlen(ssid), m);
  pth_hex_encode(m, 8, out);                    /* hexdigest()[:16] */
  return 0;
}

/* ---- documents -------------------------------------------------------------------------------------------- */
static int reach(struct pt_nl *n, double t)
{
  return (n->last_reply > 0 && t - n->last_reply <= PEER_TIMEOUT) || (n->peer_probe > 0 && t - n->peer_probe <= PEER_TIMEOUT);
}

static size_t doc_info(struct pt_nl *n, char *out, size_t cap)
{
  const char *reason = n->state == ST_CONNECTED ? "linked"
      : (n->ever_linked || (n->message && (!strcmp(n->message, "msg.peer_lost") || !strcmp(n->message, "msg.link_down"))))
        ? "link_lost" : "not_linked";
  char pn[40] = "null", pip[64] = "null";
  int k;
  if (n->peer_name[0]) snprintf(pn, sizeof(pn), "\"%s\"", n->peer_name);
  if (n->peer[0]) snprintf(pip, sizeof(pip), "\"%s\"", n->peer);
  k = snprintf(out, cap,
      "{\"service\": \"pt-android\", \"pid\": %d, \"state\": \"%s\", \"reason\": \"%s\", \"message\": \"%s\", "
      "\"role\": \"%s\", \"transport\": \"%s\", \"usb_via\": null, \"usb_stack\": null, \"local_ip\": \"%s\", "
      "\"peer_ip\": %s, \"peer_name\": %s, \"qos\": false, \"rom_share\": null, \"profile\": \"normal\", "
      "\"peer_kind\": \"%s\"",
      (int)getpid(), ST_NAME[n->state], reason, n->message ? n->message : "msg.connecting", n->role, n->transport,
      n->local, pip, pn, n->peer_kind);
  if (k > 0 && (size_t)k < cap && n->server_port > 0)
    k += snprintf(out + k, cap - (size_t)k, ", \"server_port\": %d", n->server_port);
  if (k > 0 && (size_t)k < cap && n->static_mode && n->name[0])
    k += snprintf(out + k, cap - (size_t)k, ", \"local_name\": \"%s\"", n->name);
  if (k > 0 && (size_t)k < cap && n->state == ST_CONNECTED && n->paired)
    k += snprintf(out + k, cap - (size_t)k, ", \"session_id\": \"%s\", \"session_key\": \"%s\"", n->sid, n->keyhex);
  if (k > 0 && (size_t)k + 3 < cap) k += snprintf(out + k, cap - (size_t)k, "}\n");
  return k > 0 && (size_t)k < cap ? (size_t)k : 0;
}

size_t pt_nl_link_info(struct pt_nl *n, char *out, size_t cap)
{
  size_t r;
  pthread_mutex_lock(&n->mu);
  r = doc_info(n, out, cap);
  pthread_mutex_unlock(&n->mu);
  return r;
}

size_t pt_nl_status(struct pt_nl *n, char *out, size_t cap)
{
  char code[16] = "null", pn[40] = "null", rtt[24] = "null", pip[64] = "null";
  int k;
  pthread_mutex_lock(&n->mu);
  if (n->pair.have_key) snprintf(code, sizeof(code), "\"%s\"", n->pair.code);
  if (n->peer_name[0]) snprintf(pn, sizeof(pn), "\"%s\"", n->peer_name);
  if (n->peer[0]) snprintf(pip, sizeof(pip), "\"%s\"", n->peer);
  if (n->state == ST_CONNECTED && n->rtt >= 0) snprintf(rtt, sizeof(rtt), "%.1f", n->rtt);
  k = snprintf(out, cap,
      "{\"state\": \"%s\", \"message\": \"%s\", \"code\": %s, \"local_confirmed\": %s, \"peer_confirmed\": %s, "
      "\"peer_name\": %s, \"rtt_ms\": %s, \"paired\": %s, \"role\": \"%s\", \"local_ip\": \"%s\", \"peer_ip\": %s, "
      "\"peer_kind\": \"%s\"}",
      ST_NAME[n->state], n->message ? n->message : "msg.connecting", code, n->pair.local_ok ? "true" : "false",
      n->pair.peer_ok ? "true" : "false", pn, rtt, n->paired ? "true" : "false", n->role, n->local, pip, n->peer_kind);
  pthread_mutex_unlock(&n->mu);
  return k > 0 && (size_t)k < cap ? (size_t)k : 0;
}

int pt_nl_has_abstract(struct pt_nl *n)
{
  return n ? n->has_abstract : 0;
}

unsigned pt_nl_served(struct pt_nl *n)
{
  unsigned r;
  if (!n) return 0;
  pthread_mutex_lock(&n->mu);
  r = n->served;
  pthread_mutex_unlock(&n->mu);
  return r;
}

/* ---- state machine (linkd.serve, the parts a guest console runs) ------------------------------------------ */
static void update_state(struct pt_nl *n, double t)
{
  if (n->dead) return;
  if (!n->paired && (n->pair.state == PTH_PAIR_REJECTED || n->pair.state == PTH_PAIR_FAILED)) {
    n->state = ST_ERROR;
    n->message = n->pair.error == PTH_ERR_VERSION ? "msg.version_mismatch" : "msg.pair_rejected";
    n->dead = 1;
    nl_log(n, "pairing ended: %s", n->message);
    return;
  }
  if (n->pair.peer_name[0] && !n->peer_name[0])
    snprintf(n->peer_name, sizeof(n->peer_name), "%s", n->pair.peer_name);
  if (n->pair.state == PTH_PAIR_PENDING && n->pending_since == 0) {
    n->pending_since = t;
    nl_log(n, "pairing: code asked from the user, peer %s", n->peer_name[0] ? n->peer_name : "(no name)");
  }
  if (n->pair.state == PTH_PAIR_CONFIRMED && !n->paired) {
    n->paired = 1;
    memcpy(n->sid, n->pair.sid, sizeof(n->sid));
    pth_hex_encode(n->pair.key, 32, n->keyhex);
    nl_log(n, "pairing: confirmed on both sides (session %s)", n->sid);
    /* a guest learns what it joined from the pairing, as linkd does: a phone in "Link with a console" (and a
     * console) advertises "pk":"console"; a phone's game room does not, so it is "android_host" */
    if (!strcmp(n->role, "guest")) {
      snprintf(n->peer_kind, sizeof(n->peer_kind), "%s", !strcmp(n->pair.peer_kind, "console") ? "console" : "android_host");
      nl_log(n, "pairing: the other side is %s", !strcmp(n->peer_kind, "console") ? "a console link" : "a phone game room");
    }
  }
  if (!n->have_peer) {
    n->state = ST_CONNECTING;
    n->message = "msg.waiting_console";
    return;
  }
  /* a phone's game room answers no PT1 heartbeat: paired is connected there (linkd: android_host + paired) */
  if (n->paired && (reach(n, t) || (!strcmp(n->role, "guest") && !strcmp(n->peer_kind, "android_host")
                                    && n->last_reply <= 0))) {
    if (n->state != ST_CONNECTED) {
      n->ever_linked = 1;
      n->diag_ok = 1;
      nl_log(n, "connected");
    }
    n->state = ST_CONNECTED;
    n->message = "msg.connected";
    return;
  }
  if (n->state == ST_CONNECTED) {
    n->state = ST_ERROR;
    n->message = "msg.peer_lost";
    nl_log(n, "peer lost");
    return;
  }
  if (!n->paired) {
    if (n->pair.state == PTH_PAIR_PENDING) {
      if (t - n->pending_since > PAIR_TIMEOUT) {
        n->state = ST_ERROR; n->message = "msg.pair_timeout"; n->dead = 1;
        nl_log(n, "pairing timed out");
      } else { n->state = ST_PAIRING; n->message = "msg.connecting"; }
    } else if (!n->heard && t - n->t0 > CONFIRM_TIMEOUT) {
      n->state = ST_ERROR; n->message = "msg.peer_not_found";
    } else if (n->state != ST_ERROR || n->heard) {
      n->state = ST_CONNECTING; n->message = "msg.connecting";
    }
  }
}

/* ---- network side ------------------------------------------------------------------------------------------ */
static void send_dgram(struct pt_nl *n, int fd, const void *d, size_t len, const struct sockaddr_in *to)
{
  if (len) (void)sendto(fd, d, len, MSG_NOSIGNAL, (const struct sockaddr *)to, sizeof(*to));
}

static void send_pair(struct pt_nl *n, const uint8_t *d, size_t len)
{
  if (n->have_peer) send_dgram(n, n->sock, d, len, &n->peer_sa);
}

static int same_subnet24(uint32_t a, uint32_t b)
{
  const uint32_t mask = htonl(0xFFFFFF00u);
  return (a & mask) == (b & mask) && a != b;
}

static void rx_sock(struct pt_nl *n, const uint8_t *d, size_t len, const struct sockaddr_in *from, double t)
{
  const uint16_t sport = ntohs(from->sin_port);
  const int safe_echo_port = sport != (uint16_t)n->port && sport > 1024;
  if (!n->have_peer) {
    int ok_pt1 = len == PROBE_LEN && !memcmp(d, "PT1", 3) && safe_echo_port;
    int ok_ptc7 = 0;
    if (len >= 4 && !memcmp(d, "PTC7", 4)) {
      char tp[4], pr[16];
      ok_ptc7 = !pth_json_str((const char *)d + 4, len - 4, "t", tp, sizeof(tp)) && !strcmp(tp, "h") &&
                !pth_json_str((const char *)d + 4, len - 4, "p", pr, sizeof(pr)) && !strcmp(pr, "pt7");
    }
    if ((!ok_pt1 && !ok_ptc7) || !same_subnet24(from->sin_addr.s_addr, n->local_addr)) return;
    memset(&n->peer_sa, 0, sizeof(n->peer_sa));
    n->peer_sa.sin_family = AF_INET;
    n->peer_sa.sin_addr = from->sin_addr;
    n->peer_sa.sin_port = htons((uint16_t)n->port);
    inet_ntop(AF_INET, &from->sin_addr, n->peer, sizeof(n->peer));
    n->have_peer = 1;
    n->just_latched = 1;
    n->t0 = t;
    nl_log(n, "console joined from %s", n->peer);
  }
  if (from->sin_addr.s_addr != n->peer_sa.sin_addr.s_addr) return;       /* only the paired console */
  if (len == PROBE_LEN && !memcmp(d, "PT1", 3)) {                         /* echo verbatim */
    if (!safe_echo_port) return;                                          /* block port-47771 / privileged-port echo storm */
    send_dgram(n, n->sock, d, len, from);
    n->peer_probe = t; n->heard = 1;
    return;
  }
  if (len >= 4 && !memcmp(d, "PTD1", 4)) {                                /* diagnostics echo after pairing */
    if (!safe_echo_port) return;
    if (n->diag_ok && len <= 1472) send_dgram(n, n->sock, d, len, from);
    return;
  }
  if (len >= 4 && !memcmp(d, "PTC7", 4)) {
    uint8_t out[PTH_PAIR_DGRAM];
    size_t r;
    if (n->pair.state == PTH_PAIR_REJECTED || n->pair.state == PTH_PAIR_FAILED) return;
    r = pth_pair_on_message(&n->pair, d, len, out);
    if (!n->paired && (r || n->pair.have_key)) n->heard = 1;
    send_pair(n, out, r);
  }
}

static void rx_probe_sock(struct pt_nl *n, const uint8_t *d, size_t len, const struct sockaddr_in *from, double t)
{
  if (!n->have_peer || from->sin_addr.s_addr != n->peer_sa.sin_addr.s_addr || len != PROBE_LEN || memcmp(d, "PT1", 3)) return;
  for (int i = 0; i < MAXPEND; i++)
    if (n->pend[i].used && !memcmp(n->pend[i].d, d, PROBE_LEN)) {
      n->rtt = 1000.0 * (t - n->pend[i].t);
      n->pend[i].used = 0;
      n->last_reply = t; n->heard = 1;
      return;
    }
}

static void drain(struct pt_nl *n, int fd, int main_sock)
{
  uint8_t buf[2048];
  for (int i = 0; i < 32; i++) {
    struct sockaddr_in from;
    socklen_t fl = sizeof(from);
    ssize_t r = recvfrom(fd, buf, sizeof(buf), MSG_DONTWAIT, (struct sockaddr *)&from, &fl);
    if (r < 0) break;
    pthread_mutex_lock(&n->mu);
    if (main_sock) rx_sock(n, buf, (size_t)r, &from, now_s());
    else rx_probe_sock(n, buf, (size_t)r, &from, now_s());
    pthread_mutex_unlock(&n->mu);
  }
}

static void *net_main(void *arg)
{
  struct pt_nl *n = arg;
  double next_probe = now_s(), next_hello = 0;
  while (!n->stop) {
    struct pollfd p[3] = { { n->sock, POLLIN, 0 }, { n->psock, POLLIN, 0 }, { n->wake[0], POLLIN, 0 } };
    double t;
    (void)poll(p, 3, 100);
    if (n->stop) break;
    if (p[0].revents & POLLIN) drain(n, n->sock, 1);
    if (p[1].revents & POLLIN) drain(n, n->psock, 0);
    t = now_s();
    pthread_mutex_lock(&n->mu);
    if (n->just_latched) { n->just_latched = 0; next_probe = 0; next_hello = 0; }
    if (n->have_peer && t >= next_probe) {                                 /* heartbeat probe, own socket */
      struct pend *pe = NULL;
      for (int i = 0; i < MAXPEND; i++) if (!n->pend[i].used) { pe = &n->pend[i]; break; }
      if (pe) {
        uint32_t s = ++n->seq;
        memcpy(pe->d, "PT1", 3);
        pe->d[3] = (uint8_t)(s >> 24); pe->d[4] = (uint8_t)(s >> 16); pe->d[5] = (uint8_t)(s >> 8); pe->d[6] = (uint8_t)s;
        if (pth_random(pe->d + 7, 8)) memset(pe->d + 7, (int)s, 8);
        pe->t = t; pe->used = 1;
        send_dgram(n, n->psock, pe->d, PROBE_LEN, &n->peer_sa);
      }
      next_probe = t + PROBE_INTERVAL;
    }
    for (int i = 0; i < MAXPEND; i++) if (n->pend[i].used && t - n->pend[i].t > PROBE_TIMEOUT) n->pend[i].used = 0;
    if (n->have_peer && !n->paired && !n->dead && t >= next_hello) {       /* hello / confirm every 0.5 s */
      uint8_t out[2][PTH_PAIR_DGRAM];
      size_t k = pth_pair_tick(&n->pair, out);
      for (size_t i = 0; i < k; i++) send_pair(n, out[i], n->pair.lens[i]);
      next_hello = t + 0.5;
    }
    update_state(n, t);
    pthread_mutex_unlock(&n->mu);
  }
  return NULL;
}

int pt_nl_confirm(struct pt_nl *n)
{
  uint8_t out[2][PTH_PAIR_DGRAM];
  int r;
  pthread_mutex_lock(&n->mu);
  if (n->static_mode) { pthread_mutex_unlock(&n->mu); return -1; }
  r = pth_pair_confirm(&n->pair);
  if (!r) {
    size_t k = pth_pair_tick(&n->pair, out);
    for (size_t i = 0; i < k; i++) send_pair(n, out[i], n->pair.lens[i]);
    update_state(n, now_s());
  }
  pthread_mutex_unlock(&n->mu);
  return r ? -1 : 0;
}

int pt_nl_reject(struct pt_nl *n)
{
  uint8_t out[PTH_PAIR_DGRAM];
  pthread_mutex_lock(&n->mu);
  if (n->static_mode) { pthread_mutex_unlock(&n->mu); return 0; }
  size_t r = pth_pair_reject(&n->pair, out);
  for (int i = 0; i < 3 && r; i++) send_pair(n, out, r);
  n->pair.error = PTH_ERR_REJECTED;
  update_state(n, now_s());
  pthread_mutex_unlock(&n->mu);
  return 0;
}

/* ---- link.sock ----------------------------------------------------------------------------------------------- */
static void serve_one(struct pt_nl *n, int c)
{
  struct timeval tv = { 1, 0 };
  struct ucred cr;
  socklen_t cl = sizeof(cr);
  char req[64], doc[1400];
  size_t k;
  setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
  setsockopt(c, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
  if (getsockopt(c, SOL_SOCKET, SO_PEERCRED, &cr, &cl) || (cr.uid != 0 && cr.uid != geteuid())) {
    static const char no[] = "{\"error\": \"forbidden\"}\n";      /* linksock.py: root, linkd's own uid or the player */
    (void)send(c, no, sizeof(no) - 1, MSG_NOSIGNAL);
    return;
  }
  (void)recv(c, req, sizeof(req), 0);                            /* "GET\n" (content not needed) */
  k = pt_nl_link_info(n, doc, sizeof(doc));
  pthread_mutex_lock(&n->mu);
  n->served++;
  pthread_mutex_unlock(&n->mu);
  if (k) (void)send(c, doc, k, MSG_NOSIGNAL);
  memset(doc, 0, sizeof(doc));
}

static void *srv_main(void *arg)
{
  struct pt_nl *n = arg;
  while (!n->stop) {
    struct pollfd p[3];
    int np = 0;
    for (int i = 0; i < n->nlis; i++) { p[np].fd = n->lis[i]; p[np].events = POLLIN; p[np].revents = 0; np++; }
    p[np].fd = n->wake[0]; p[np].events = POLLIN; p[np].revents = 0; np++;
    if (poll(p, (nfds_t)np, -1) < 0 && errno != EINTR) break;
    if (n->stop) break;
    for (int i = 0; i < n->nlis; i++)
      if (p[i].revents & POLLIN) {
        int c = accept(n->lis[i], NULL, NULL);
        if (c >= 0) { serve_one(n, c); close(c); }
      }
  }
  return NULL;
}

static int listen_path(struct pt_nl *n, char *err, size_t el)
{
  struct sockaddr_un a;
  struct stat st;
  int fd;
  if (!n->dir[0]) return 0;
  mkdir(n->dir, 0700);
  snprintf(n->path, sizeof(n->path), "%s/link.sock", n->dir);
  memset(&a, 0, sizeof(a));
  a.sun_family = AF_UNIX;
  if (strlen(n->path) >= sizeof(a.sun_path)) { snprintf(err, el, "link.sock path too long"); return -1; }
  strcpy(a.sun_path, n->path);
  if (!lstat(n->path, &st) && S_ISSOCK(st.st_mode)) unlink(n->path);       /* stale socket of an earlier run */
  fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
  if (fd < 0) return -1;
  if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || listen(fd, 8)) {
    snprintf(err, el, "link.sock %s: %s", n->path, strerror(errno));
    close(fd); n->path[0] = 0;
    return -1;
  }
  chmod(n->path, 0600);
  n->lis[n->nlis++] = fd;
  return 0;
}

static int listen_abstract(struct pt_nl *n)
{
  struct sockaddr_un a;
  int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
  socklen_t len;
  if (fd < 0) return -1;
  memset(&a, 0, sizeof(a));
  a.sun_family = AF_UNIX;
  memcpy(a.sun_path + 1, ABSTRACT_NAME, sizeof(ABSTRACT_NAME) - 1);
  len = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + sizeof(ABSTRACT_NAME) - 1);
  if (bind(fd, (struct sockaddr *)&a, len) || listen(fd, 8)) {
    nl_log(n, "cannot listen on @%s: %s", ABSTRACT_NAME, strerror(errno));
    close(fd);
    return -1;
  }
  n->lis[n->nlis++] = fd;
  n->has_abstract = 1;
  return 0;
}

/* ---- open / close -------------------------------------------------------------------------------------------- */
static int udp_bind(const char *ip, int port, struct sockaddr_in *sa)
{
  int one = 1, fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
  if (fd < 0) return -1;
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  memset(sa, 0, sizeof(*sa));
  sa->sin_family = AF_INET;
  sa->sin_port = htons((uint16_t)port);
  if (inet_pton(AF_INET, ip, &sa->sin_addr) != 1 || bind(fd, (struct sockaddr *)sa, sizeof(*sa))) { close(fd); return -1; }
  return fd;
}

struct pt_nl *pt_nl_open(const struct pt_nl_cfg *c, char *err, size_t el)
{
  struct pt_nl *n;
  struct sockaddr_in la, pa;
  int is_host;
  if (err && el) err[0] = 0;
  if (!c || !c->local_ip || !c->role) { if (err && el) snprintf(err, el, "bad arguments"); return NULL; }
  is_host = !strcmp(c->role, "host");
  if (!is_host && (!c->peer_ip || !c->peer_ip[0])) { if (err && el) snprintf(err, el, "bad peer address"); return NULL; }
  n = calloc(1, sizeof(*n));
  if (!n) { if (err && el) snprintf(err, el, "out of memory"); return NULL; }
  pthread_mutex_init(&n->mu, NULL);
  snprintf(n->local, sizeof(n->local), "%s", c->local_ip);
  snprintf(n->role, sizeof(n->role), "%s", is_host ? "host" : "guest");
  snprintf(n->transport, sizeof(n->transport), "%s", c->transport && *c->transport ? c->transport : "wifi-direct");
  if (c->name) snprintf(n->name, sizeof(n->name), "%s", c->name);
  snprintf(n->peer_kind, sizeof(n->peer_kind), "%s",
           c->peer_kind && !strcmp(c->peer_kind, "android_host") ? "android_host" : "console");
  if (c->sock_dir) snprintf(n->dir, sizeof(n->dir), "%s", c->sock_dir);
  n->port = c->port > 0 ? c->port : DEF_PORT;
  n->abstract = c->abstract; n->auto_confirm = c->auto_confirm; n->log = c->log;
  n->sock = n->psock = n->wake[0] = n->wake[1] = -1;
  n->t0 = now_s();
  n->rtt = -1;
  if (inet_pton(AF_INET, n->local, &la.sin_addr) != 1) { if (err && el) snprintf(err, el, "bad local address"); goto fail; }
  n->local_addr = la.sin_addr.s_addr;
  if (c->peer_ip && c->peer_ip[0]) {
    snprintf(n->peer, sizeof(n->peer), "%s", c->peer_ip);
    if (inet_pton(AF_INET, n->peer, &pa.sin_addr) != 1) { if (err && el) snprintf(err, el, "bad peer address"); goto fail; }
    memset(&n->peer_sa, 0, sizeof(n->peer_sa));
    n->peer_sa.sin_family = AF_INET; n->peer_sa.sin_port = htons((uint16_t)n->port); n->peer_sa.sin_addr = pa.sin_addr;
    n->have_peer = 1;
    n->message = "msg.connecting";
  } else {
    n->dynamic_peer = 1;
    n->message = "msg.waiting_console";
  }
  if (pth_pair_init(&n->pair, n->name, n->auto_confirm)) { if (err && el) snprintf(err, el, "no random source"); goto fail; }
  pth_pair_set_kind(&n->pair, "console");
  n->sock = udp_bind(n->local, n->port, &la);
  if (n->sock < 0) { if (err && el) snprintf(err, el, "cannot bind %s:%d: %s", n->local, n->port, strerror(errno)); goto fail; }
  n->psock = udp_bind(n->local, 0, &la);
  if (n->psock < 0) { if (err && el) snprintf(err, el, "cannot bind %s: %s", n->local, strerror(errno)); goto fail; }
  if (pipe(n->wake)) { if (err && el) snprintf(err, el, "pipe: %s", strerror(errno)); goto fail; }
  if (listen_path(n, err, el) && !n->abstract) goto fail;
  if (n->abstract) listen_abstract(n);
  if (!n->nlis) { if (err && el && !err[0]) snprintf(err, el, "no link.sock listener"); goto fail; }
  if (err && el) err[0] = 0;
  if (pthread_create(&n->srv_thr, NULL, srv_main, n)) { if (err && el) snprintf(err, el, "thread"); goto fail; }
  n->srv_up = 1;
  if (pthread_create(&n->net_thr, NULL, net_main, n)) { if (err && el) snprintf(err, el, "thread"); goto fail; }
  n->net_up = 1;
  nl_log(n, "link agent up: %s %s -> %s, link.sock %s%s", n->role, n->local, n->peer[0] ? n->peer : "(waiting)",
         n->path[0] ? n->path : "-", n->has_abstract ? " + @" ABSTRACT_NAME : "");
  return n;
fail:
  pt_nl_close(n);
  return NULL;
}

static void copy_jstr(char *dst, size_t cap, const char *src)
{
  if (!cap) return;
  dst[0] = 0;
  if (!src) return;
  size_t o = 0;
  for (const unsigned char *p = (const unsigned char *)src; *p && o + 1 < cap; p++) {
    if (*p < 0x20 || *p == 0x7F || *p == '"' || *p == '\\') dst[o++] = ' ';
    else dst[o++] = (char)*p;
  }
  dst[o] = 0;
}

struct pt_nl *pt_nl_open_static(const struct pt_nl_static_cfg *c, char *err, size_t el)
{
  struct pt_nl *n;
  struct sockaddr_in pa;
  if (err && el) err[0] = 0;
  if (!c || !c->peer_ip || !c->peer_ip[0] || !c->sid || !c->key) {
    if (err && el) snprintf(err, el, "bad arguments");
    return NULL;
  }
  int zsid = 1, zkey = 1;
  for (int i = 0; i < 8; i++) if (c->sid[i]) { zsid = 0; break; }
  for (int i = 0; i < 32; i++) if (c->key[i]) { zkey = 0; break; }
  if (zsid || zkey) {
    if (err && el) snprintf(err, el, "zero session key");
    return NULL;
  }
  if (inet_pton(AF_INET, c->peer_ip, &pa.sin_addr) != 1) {
    if (err && el) snprintf(err, el, "bad peer address");
    return NULL;
  }
  n = calloc(1, sizeof(*n));
  if (!n) { if (err && el) snprintf(err, el, "out of memory"); return NULL; }
  pthread_mutex_init(&n->mu, NULL);
  n->sock = n->psock = n->wake[0] = n->wake[1] = -1;
  n->static_mode = 1;
  n->rtt = -1;
  snprintf(n->local, sizeof(n->local), "127.0.0.1");
  snprintf(n->peer, sizeof(n->peer), "%s", c->peer_ip);
  snprintf(n->role, sizeof(n->role), "%s", c->role && *c->role ? c->role : "guest");
  snprintf(n->transport, sizeof(n->transport), "wifi-direct");
  snprintf(n->peer_kind, sizeof(n->peer_kind), "%s", c->peer_kind && *c->peer_kind ? c->peer_kind : "android_host");
  copy_jstr(n->peer_name, sizeof(n->peer_name), c->peer_name);
  copy_jstr(n->name, sizeof(n->name), c->local_name);
  if (c->sock_dir) snprintf(n->dir, sizeof(n->dir), "%s", c->sock_dir);
  n->server_port = c->server_port > 0 ? c->server_port : 47775;
  n->abstract = c->abstract;
  n->log = c->log;
  n->have_peer = 1;
  n->paired = 1;
  n->ever_linked = 1;
  n->state = ST_CONNECTED;
  n->message = "msg.connected";
  pth_hex_encode(c->sid, 8, n->sid);
  pth_hex_encode(c->key, 32, n->keyhex);
  if (pipe(n->wake)) { if (err && el) snprintf(err, el, "pipe: %s", strerror(errno)); goto fail; }
  if (listen_path(n, err, el) && !n->abstract) goto fail;
  if (n->abstract) listen_abstract(n);
  if (!n->nlis) { if (err && el && !err[0]) snprintf(err, el, "no link.sock listener"); goto fail; }
  if (err && el) err[0] = 0;
  if (pthread_create(&n->srv_thr, NULL, srv_main, n)) { if (err && el) snprintf(err, el, "thread"); goto fail; }
  n->srv_up = 1;
  nl_log(n, "static link info up: %s -> %s:%d (%s), link.sock %s%s", n->role, n->peer, n->server_port, n->peer_kind,
         n->path[0] ? n->path : "-", n->has_abstract ? " + @" ABSTRACT_NAME : "");
  return n;
fail:
  pt_nl_close(n);
  return NULL;
}

void pt_nl_close(struct pt_nl *n)
{
  if (!n) return;
  n->stop = 1;
  if (n->wake[1] >= 0) { char x = 'x'; (void)!write(n->wake[1], &x, 1); }
  if (n->net_up) pthread_join(n->net_thr, NULL);
  if (n->srv_up) pthread_join(n->srv_thr, NULL);
  for (int i = 0; i < n->nlis; i++) close(n->lis[i]);
  if (n->path[0]) unlink(n->path);
  if (n->sock >= 0) close(n->sock);
  if (n->psock >= 0) close(n->psock);
  if (n->wake[0] >= 0) close(n->wake[0]);
  if (n->wake[1] >= 0) close(n->wake[1]);
  memset(n->keyhex, 0, sizeof(n->keyhex));
  memset(&n->pair, 0, sizeof(n->pair));
  pthread_mutex_destroy(&n->mu);
  free(n);
}
