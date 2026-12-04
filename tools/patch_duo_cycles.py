"""pt_duo: SCENARIO=cycles (CYCLES=N, default 100): N x (play, menu disconnect, reconnect),
RSS/PSS of both consoles after every disconnect (spec §10 memory campaign)."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'cycles_scenario' in s:
    print('already'); raise SystemExit
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('static void report(const char *when)\n', r'''/* VmRSS and Pss (KiB) of a process ("self" or a pid). */
static void mem_of(const char *pid, long *rss, long *pss)
{
  char path[64], line[256];
  *rss = *pss = -1;
  snprintf(path, sizeof(path), "/proc/%s/status", pid);
  FILE *f = fopen(path, "r");
  if (f) {
    while (fgets(line, sizeof(line), f))
      if (!strncmp(line, "VmRSS:", 6)) *rss = atol(line + 6);
    fclose(f);
  }
  snprintf(path, sizeof(path), "/proc/%s/smaps_rollup", pid);
  f = fopen(path, "r");
  if (f) {
    while (fgets(line, sizeof(line), f))
      if (!strncmp(line, "Pss:", 4)) *pss = atol(line + 4);
    fclose(f);
  }
}

static void report(const char *when)
''')

rep('  if (!strcmp(scenario, "menu") || !strcmp(scenario, "reconnect")) {\n', r'''  if (!strcmp(scenario, "cycles")) {          /* cycles_scenario */
    const int n = getenv("CYCLES") ? atoi(getenv("CYCLES")) : 100;
    char bpid[16];
    long rss0[2] = { 0, 0 }, rss10[2] = { 0, 0 }, rssN[2] = { 0, 0 }, peak[2] = { 0, 0 };
    int done = 0;
    snprintf(bpid, sizeof(bpid), "%d", (int)child);
    for (int c = 1; c <= n; c++) {
      /* disconnect through the intentional 400 ms menu rule */
      D[0].paused = 1;
      retro_time_t tm = now_us();
      while (D[0].msgs_disconnected < c && D[1].msgs_disconnected < c && now_us() - tm < 5000000)
        usleep(1000);
      usleep(300000);
      D[0].paused = 0;
      usleep(300000);
      long r[2], q[2];
      mem_of("self", &r[0], &q[0]);
      if (proc_mode) mem_of(bpid, &r[1], &q[1]); else { r[1] = r[0]; q[1] = q[0]; }
      for (int i = 0; i < 2; i++) {
        if (c == 1) rss0[i] = r[i];
        if (c == 10) rss10[i] = r[i];
        rssN[i] = r[i];
        if (r[i] > peak[i]) peak[i] = r[i];
      }
      printf("cycle %d rssA=%ld pssA=%ld rssB=%ld pssB=%ld KiB\n", c, r[0], q[0], r[1], q[1]);
      fflush(stdout);
      if (c == n) { done = c; break; }
      /* reconnect */
      for (int i = 0; i < 2; i++) { D[i].serial = "disabled"; D[i].updated = 1; }
      usleep(200000);
      for (int i = 0; i < 2; i++) { D[i].serial = "mul_twin"; D[i].updated = 1; }
      tl = now_us();
      while (!(D[0].msgs_connected >= c + 1 && D[1].msgs_connected >= c + 1) && now_us() - tl < 40000000)
        usleep(2000);
      if (!(D[0].msgs_connected >= c + 1 && D[1].msgs_connected >= c + 1)) {
        printf("cycle %d: no reconnect\n", c);
        done = c;
        break;
      }
      wait_frames(&D[0], 120, 60000);
      done = c;
    }
    const long grow[2] = { rssN[0] - (rss10[0] ? rss10[0] : rss0[0]),
                           rssN[1] - (rss10[1] ? rss10[1] : rss0[1]) };
    const bool ok = done == n && linked_ok && grow[0] < 8192 && grow[1] < 8192;
    printf("RESULT cycles=%s (done=%d/%d, RSS A first/10th/last/peak %ld/%ld/%ld/%ld KiB, "
           "B %ld/%ld/%ld/%ld KiB, growth after 10th A=%ld B=%ld KiB)\n",
           ok ? "PASS" : "FAIL", done, n, rss0[0], rss10[0], rssN[0], peak[0],
           rss0[1], rss10[1], rssN[1], peak[1], grow[0], grow[1]);
    if (!ok) rc = 1;
  }

  if (!strcmp(scenario, "menu") || !strcmp(scenario, "reconnect")) {
''')
open(p, 'w').write(s)
print('pt_duo cycles added')
