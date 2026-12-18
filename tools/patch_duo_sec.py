"""pt_duo: session key for both consoles, BUF option, wrongkey and fuzz scenarios."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('    else if (!strcmp(k, "pixeltether_rom_share")) v->value = share;',
    '    else if (!strcmp(k, "pixeltether_rom_share")) v->value = share;\n'
    '    else if (!strcmp(k, "gpsp_link_buffer")) v->value = getenv("BUF");')

rep('static bool load_dev(struct dev *d, const char *core, retro_environment_t env, retro_input_state_t in)\n',
r'''/* Malformed / forged traffic aimed at both consoles' input ports while they
 * play: random sizes, valid magics with bad tags, truncated headers. Sent from
 * 127.0.0.1, i.e. the peer's own address, so only the tag check stops them. */
static volatile int fuzz_stop;
static unsigned long fuzz_sent;
static void *fuzz_thread(void *u)
{
  (void)u;
  int fd = socket(AF_INET, SOCK_DGRAM, 0);
  uint32_t x = 0x9E3779B9u;
  const unsigned ports[] = { 47874, 47974, 47872, 47972 };
  while (!fuzz_stop && fd >= 0) {
    uint8_t b[96];
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    size_t n = x % sizeof(b);
    for (size_t i = 0; i < n; i++) { x ^= x << 13; x ^= x >> 17; x ^= x << 5; b[i] = (uint8_t)x; }
    if (n >= 4 && (x & 3) == 0) { uint32_t m = htonl(0x50545249u); memcpy(b, &m, 4); }   /* PTRI */
    if (n >= 4 && (x & 3) == 1) { uint32_t m = htonl(0x5054524Eu); memcpy(b, &m, 4); }   /* PTRN */
    if (n >= 4 && (x & 7) == 2) { uint32_t m = htonl(0x50545242u); memcpy(b, &m, 4); }   /* PTRB */
    struct sockaddr_in to = { 0 };
    to.sin_family = AF_INET;
    to.sin_port = htons(ports[x % 4]);
    to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    sendto(fd, b, n, MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));
    fuzz_sent++;
    usleep(500);
  }
  if (fd >= 0) close(fd);
  return NULL;
}

static bool load_dev(struct dev *d, const char *core, retro_environment_t env, retro_input_state_t in)
''')

rep('  proc_mode = getenv("PROC") && atoi(getenv("PROC"));\n',
    '  proc_mode = getenv("PROC") && atoi(getenv("PROC"));\n'
    '  /* both consoles share the paired key unless a test overrides it */\n'
    '  setenv("PIXELTETHER_SESSION_KEY", "5d1f0c7e2a9b4c3d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d", 0);\n'
    '  setenv("PIXELTETHER_SESSION_ID", "a1b2c3d4e5f60718", 0);\n'
    '  if (!strcmp(scenario, "wrongkey")) proc_mode = 1;   /* B needs its own environment */\n')
rep('    if (child == 0) {                      /* console B process */\n',
    '    if (child == 0) {                      /* console B process */\n'
    '      if (getenv("KEY_B")) setenv("PIXELTETHER_SESSION_KEY", getenv("KEY_B"), 1);\n'
    '      else if (!strcmp(scenario, "wrongkey"))\n'
    '        setenv("PIXELTETHER_SESSION_KEY", "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff", 1);\n')

rep('''  /* wait for the link, then play */''', '''  if (!strcmp(scenario, "wrongkey")) {
    sleep(13);
    report("wrongkey");
    rc = !(D[0].msgs_connected == 0 && D[1].msgs_connected == 0 &&
           D[0].msgs_notfound >= 1 && D[1].msgs_notfound >= 1 && D[0].frame > 300);
    printf("RESULT wrongkey=%s (connected A=%d B=%d, not found A=%d B=%d, A frames=%u)\\n",
           rc ? "FAIL" : "PASS", D[0].msgs_connected, D[1].msgs_connected,
           D[0].msgs_notfound, D[1].msgs_notfound, D[0].frame);
    D[0].stop = D[1].stop = 1;
    pthread_join(t[0], NULL);
    join_b(t[1], child);
    return rc;
  }
  pthread_t tf;
  const bool fuzz = !strcmp(scenario, "fuzz");
  if (fuzz) pthread_create(&tf, NULL, fuzz_thread, NULL);

  /* wait for the link, then play */''')
rep('''  printf("RESULT run=%s\\n", rc ? "FAIL" : "PASS");
''', '''  printf("RESULT run=%s\\n", rc ? "FAIL" : "PASS");
  if (fuzz) {
    fuzz_stop = 1;
    pthread_join(tf, NULL);
    printf("RESULT fuzz=%s (forged datagrams sent=%lu, session survived=%d)\\n",
           rc ? "FAIL" : "PASS", fuzz_sent, !rc);
  }
''')
if '#include <arpa/inet.h>' not in s:
    s = s.replace('#include <dlfcn.h>\n', '#include <dlfcn.h>\n#include <arpa/inet.h>\n#include <netinet/in.h>\n#include <sys/socket.h>\n', 1)
open(p, 'w').write(s)
print('pt_duo patched')
