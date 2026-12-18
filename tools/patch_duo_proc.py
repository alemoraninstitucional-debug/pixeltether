"""pt_duo: PROC=1 runs console B in a forked process (dlopen in the base namespace, like
RetroArch). Needed on glibc < 2.34 where libpthread cannot start threads from a second
dlmopen namespace; also closer to reality (two consoles = two processes)."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
def rep(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old, s.count(old))
    s = s.replace(old, new)

rep('#include <unistd.h>\n', '#include <unistd.h>\n#include <sys/mman.h>\n#include <sys/wait.h>\n')
rep('  int msgs_connected, msgs_disconnected, msgs_notfound;\n};',
    '  volatile int msgs_connected, msgs_disconnected, msgs_notfound;\n'
    '  /* snapshot written by the owning thread after every frame (shared in PROC mode) */\n'
    '  char st[512];\n  uint32_t ram4[4];\n  volatile uint32_t snap_seq;\n};')
rep('static struct dev D[2];', 'static struct dev *D;\nstatic int proc_mode;')
rep('  d->lib = dlmopen(LM_ID_NEWLM, core, RTLD_NOW | RTLD_LOCAL);\n  if (!d->lib) { fprintf(stderr, "dlmopen: %s\\n", dlerror()); return false; }',
    '  d->lib = proc_mode ? dlopen(core, RTLD_NOW | RTLD_LOCAL) : dlmopen(LM_ID_NEWLM, core, RTLD_NOW | RTLD_LOCAL);\n'
    '  if (!d->lib) { fprintf(stderr, "dlopen: %s\\n", dlerror()); return false; }')
rep('    d->run();\n    d->frame++;\n',
    '    d->run();\n    d->frame++;\n'
    '    d->status(d->st, sizeof(d->st));\n'
    '    memcpy(d->ram4, d->mem(RETRO_MEMORY_SYSTEM_RAM), sizeof(d->ram4));\n'
    '    __atomic_add_fetch(&d->snap_seq, 1, __ATOMIC_RELEASE);\n')
rep('''    if (!d->lib) continue;
    char st[512] = "";
    d->status(st, sizeof(st));
    const uint8_t *ram = d->mem(RETRO_MEMORY_SYSTEM_RAM);
    printf("[%s %c] frame=%u id=%u transfers=%u tag=%08x chk=%08x | %s\\n", when, d->tag, d->frame,
           *(const uint32_t *)(ram + 0), *(const uint32_t *)(ram + 4),
           *(const uint32_t *)(ram + 8), *(const uint32_t *)(ram + 12), st);''',
'''    if (!d->lib && !(proc_mode && i == 1 && d->frame)) continue;
    char st[512] = "";
    uint32_t r[4];
    if (d->paused && d->lib) {            /* owner thread idle: read live */
      d->status(st, sizeof(st));
      memcpy(r, d->mem(RETRO_MEMORY_SYSTEM_RAM), sizeof(r));
    } else {
      uint32_t seq;
      do { seq = __atomic_load_n(&d->snap_seq, __ATOMIC_ACQUIRE);
           memcpy(st, d->st, sizeof(st)); memcpy(r, d->ram4, sizeof(r));
      } while (seq != __atomic_load_n(&d->snap_seq, __ATOMIC_ACQUIRE));
      st[sizeof(st) - 1] = 0;
    }
    printf("[%s %c] frame=%u id=%u transfers=%u tag=%08x chk=%08x | %s\\n", when, d->tag, d->frame,
           r[0], r[1], r[2], r[3], st);''')
rep('''  if (getenv("SHARE")) share = getenv("SHARE");
''', '''  if (getenv("SHARE")) share = getenv("SHARE");
  proc_mode = getenv("PROC") && atoi(getenv("PROC"));
  D = mmap(NULL, 2 * sizeof(struct dev), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
  if (D == MAP_FAILED) return 2;
''')
rep('''  const bool solo = !strcmp(scenario, "nopeer");
  if (!load_dev(&D[0], argv[1], env_a, input_a)) return 2;
  if (!solo && !load_dev(&D[1], argv[1], env_b, input_b)) return 2;

  pthread_t t[2];
  retro_time_t t0 = now_us();
  pthread_create(&t[0], NULL, dev_thread, &D[0]);
  if (!solo) pthread_create(&t[1], NULL, dev_thread, &D[1]);
''', '''  const bool solo = !strcmp(scenario, "nopeer");
  pid_t child = -1;
  if (proc_mode && !solo) {
    child = fork();
    if (child == 0) {                      /* console B process */
      if (!load_dev(&D[1], argv[1], env_b, input_b)) _exit(2);
      pthread_t tb;
      pthread_create(&tb, NULL, dev_thread, &D[1]);
      pthread_join(tb, NULL);
      _exit(0);
    }
  }
  if (!load_dev(&D[0], argv[1], env_a, input_a)) return 2;
  if (!solo && !proc_mode && !load_dev(&D[1], argv[1], env_b, input_b)) return 2;

  pthread_t t[2];
  retro_time_t t0 = now_us();
  pthread_create(&t[0], NULL, dev_thread, &D[0]);
  if (!solo && !proc_mode) pthread_create(&t[1], NULL, dev_thread, &D[1]);
''')
# joins of t[1] -> helper
s = s.replace('    pthread_join(t[1], NULL);\n', '    join_b(t[1], child);\n')
s = s.replace('  pthread_join(t[1], NULL);\n', '  join_b(t[1], child);\n')
rep('static int target_frames;', '''static int target_frames;
static void join_b(pthread_t t, pid_t child)
{
  if (child > 0) { int st; waitpid(child, &st, 0); }
  else pthread_join(t, NULL);
}''')
open(p, 'w').write(s)
print("patched")
