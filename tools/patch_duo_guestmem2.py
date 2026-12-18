"""pt_duo PROC=1 + MEM=guest: console B measures its own guest memory on request (shared struct)."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'mem_req' in s:
    print('already'); raise SystemExit
a = '  volatile int fe_action, fe_done, fe_ok;\n};\n'
assert s.count(a) == 1
s = s.replace(a, '  volatile int fe_action, fe_done, fe_ok;\n  /* MEM=guest in PROC mode: main asks B to measure itself */\n  volatile int mem_req;\n  volatile long mem_rss, mem_pss;\n};\n')
b = 'static void *dev_thread(void *arg)\n{\n  struct dev *d = arg;\n  while (!d->stop) {\n'
assert s.count(b) == 1
s = s.replace(b, 'static void mem_of(const char *pid, long *rss, long *pss);\n' + b +
              '    if (d->mem_req) { long r, q; mem_of("self", &r, &q); d->mem_rss = r; d->mem_pss = q; __sync_synchronize(); d->mem_req = 0; }\n')
c = '      if (proc_mode) mem_of(bpid, &r[1], &q[1]); else { r[1] = r[0]; q[1] = q[0]; }\n'
assert s.count(c) == 1
s = s.replace(c, '''      if (proc_mode && getenv("MEM") && !strcmp(getenv("MEM"), "guest")) {
        D[1].mem_req = 1;
        for (int w = 0; w < 5000 && D[1].mem_req; w++) usleep(1000);
        r[1] = D[1].mem_req ? -1 : D[1].mem_rss; q[1] = D[1].mem_req ? -1 : D[1].mem_pss;
      } else
''' + c)
open(p, 'w').write(s)
print('ok')
