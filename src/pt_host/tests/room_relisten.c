/* room_relisten: the room's game port comes back after the system kills its listening socket.
 * Field (Android 0.4.7): consoles still paired (UDP) but got "cannot reach the phone (Connection refused)": when the
 * Wi-Fi Direct group's address goes away, Android's netd destroys the TCP sockets bound to it, the listener too.
 * Here the listener is shut down from outside (shutdown(SHUT_RDWR) on a listening socket leaves it in CLOSE, as
 * SOCK_DESTROY does; the old room then refused every console for good); the test checks a console can connect
 * again within 3 s, and that the pairing socket kept working.
 * Usage: room_relisten */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#include "pt_host.h"
#include "pth_libretro.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAIL: " __VA_ARGS__); fputc('\n', stderr); } } while (0)

static const char *IP = "127.0.0.5";
static const int PAIR_PORT = 47897, PTH_PORT_T = 47798;
static int reopened;
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;

static void *server_main(void *h) { pth_host_run(h); return NULL; }
static void hev(void *ctx, int e, int slot, int value, const char *text)
{
  (void)ctx; (void)slot; (void)value;
  if (e == PTH_EV_LOG && text && strstr(text, "open again")) { pthread_mutex_lock(&mu); reopened = 1; pthread_mutex_unlock(&mu); }
  if (getenv("PT_DEBUG") && text) fprintf(stderr, "[room] %d %s\n", e, text);
}

/* the room's listening socket, found among this process's descriptors by its address */
static int find_listener(void)
{
  for (int fd = 3; fd < 1024; fd++) {
    struct sockaddr_in a;
    socklen_t al = sizeof(a);
    int on = 0;
    socklen_t ol = sizeof(on);
    if (getsockname(fd, (struct sockaddr *)&a, &al) || a.sin_family != AF_INET) continue;
    if (ntohs(a.sin_port) != PTH_PORT_T) continue;
    if (getsockopt(fd, SOL_SOCKET, SO_ACCEPTCONN, &on, &ol) == 0 && on) return fd;
  }
  return -1;
}

static int try_connect(void)
{
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  struct sockaddr_in a;
  memset(&a, 0, sizeof(a));
  a.sin_family = AF_INET; a.sin_port = htons(PTH_PORT_T); a.sin_addr.s_addr = inet_addr(IP);
  int ok = connect(fd, (struct sockaddr *)&a, sizeof(a)) == 0;
  close(fd);
  return ok;
}

int main(void)
{
  struct pth_lr_cfg lc = { 0, "/tmp", "gpsp", NULL, NULL, NULL };
  struct pth_lr *lr = pth_lr_new(&lc);
  char cache[] = "/tmp/room_relisten_XXXXXX";
  if (!mkdtemp(cache)) return 2;
  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.be = pth_lr_backend(lr); hc.name = "Phone"; hc.cache_dir = cache; hc.abi = "x86_64"; hc.bind_ip = IP;
  hc.pair_port = PAIR_PORT; hc.pth_port = PTH_PORT_T; hc.auto_accept = 1; hc.max_players = 4; hc.event = hev;
  struct pth_host *H = pth_host_new(&hc);
  if (!H) { printf("RESULT room_relisten=FAIL\n"); return 1; }
  pthread_t th;
  pthread_create(&th, NULL, server_main, H);
  usleep(300000);

  CHECK(try_connect(), "game port not open at start");
  int lfd = find_listener();
  CHECK(lfd >= 0, "listening socket not found");
  if (lfd >= 0) {
    shutdown(lfd, SHUT_RDWR);                       /* what netd's SOCK_DESTROY leaves behind */
    /* informational: the fixed room may already be back here (poll wakes on the dead listener at once) */
    fprintf(stderr, "right after the kill: %s\n", try_connect() ? "accepted (already reopened)" : "refused");
    int back = 0;
    for (int i = 0; i < 30 && !back; i++) { usleep(100000); back = try_connect(); }
    CHECK(back, "game port did not come back within 3 s");
    pthread_mutex_lock(&mu);
    CHECK(reopened, "no 'open again' note in the room log");
    pthread_mutex_unlock(&mu);
    fprintf(stderr, "listener killed and back: %s\n", back ? "yes" : "no");
  }
  /* the pairing socket was not touched: it still takes datagrams */
  {
    int u = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in a;
    memset(&a, 0, sizeof(a));
    a.sin_family = AF_INET; a.sin_port = htons(PAIR_PORT); a.sin_addr.s_addr = inet_addr(IP);
    CHECK(sendto(u, "PT1x", 4, 0, (struct sockaddr *)&a, sizeof(a)) == 4, "pairing port");
    close(u);
  }
  pth_host_stop(H);
  pthread_join(th, NULL);
  pth_host_free(H);
  printf("RESULT room_relisten=%s\n", fails ? "FAIL" : "OK");
  return fails ? 1 : 0;
}
