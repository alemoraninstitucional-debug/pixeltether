/* One link agent (src/pt_host/adapters/libretro/pt_netlink.c) as a process: the phone side of a console room, driven
 * from stdin so a script can pair it with the REAL console code (backend/linkd.py).
 * usage: pt_nl_peer <local_ip> <peer_ip> <port> <sockdir> <role> [auto]
 * stdin: confirm | reject | info | status | quit      stdout: "STATUS {...}" on every change, "INFO {...}" */
#define _GNU_SOURCE
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "pt_netlink.h"

static void lg(const char *l) { fprintf(stderr, "[nl] %s\n", l); }

int main(int argc, char **argv)
{
  if (argc < 6) { fprintf(stderr, "usage\n"); return 2; }
  struct pt_nl_cfg c = { argv[1], argv[2], argv[5], "phone-test", NULL, atoi(argv[3]), argv[4], 0,
                         argc > 6 && !strcmp(argv[6], "auto"), lg };
  char err[200] = "", st[600], last[600] = "", line[128];
  struct pt_nl *n = pt_nl_open(&c, err, sizeof(err));
  if (!n) { printf("ERROR %s\n", err); return 1; }
  printf("READY\n"); fflush(stdout);
  for (;;) {
    struct pollfd p = { 0, POLLIN, 0 };
    if (poll(&p, 1, 100) > 0 && (p.revents & POLLIN)) {
      if (!fgets(line, sizeof(line), stdin)) break;
      if (!strncmp(line, "quit", 4)) break;
      if (!strncmp(line, "confirm", 7)) printf("confirm rc=%d\n", pt_nl_confirm(n));
      else if (!strncmp(line, "reject", 6)) printf("reject rc=%d\n", pt_nl_reject(n));
      else if (!strncmp(line, "info", 4)) { pt_nl_link_info(n, st, sizeof(st)); printf("INFO %s", st); }
    }
    if (pt_nl_status(n, st, sizeof(st)) && strcmp(st, last)) { printf("STATUS %s\n", st); snprintf(last, sizeof(last), "%s", st); }
    fflush(stdout);
  }
  pt_nl_close(n);
  return 0;
}
