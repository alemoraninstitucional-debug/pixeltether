"""twin_host: initialise the hidden copy's libc per-thread ctype pointers on the shadow thread.

The shadow thread is created by the main namespace's libpthread, which runs __ctype_init only
for the main libc. The libc loaded in the dlmopen namespace keeps NULL ctype TLS pointers on
that thread, so isspace()/strtol()/... crash there (seen on armhf, glibc 2.28, 2nd session:
ldrh [NULL + c*2]). Calling that libc's own __ctype_init at thread start fixes it; harmless
where it is not needed, skipped where the symbol is absent."""
p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
if 'ctype_init' in s:
    print('already'); raise SystemExit
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('  void (*jit_region)(void *, size_t, void **);\n',
    '  void (*jit_region)(void *, size_t, void **);\n'
    '  void (*ctype_init)(void);        /* the namespace libc\'s __ctype_init */\n')
rep('''static void *shadow_main(void *unused)
{
  (void)unused;''', '''static void *shadow_main(void *unused)
{
  (void)unused;
  if (th.ctype_init)
    th.ctype_init();    /* this thread's ctype TLS in the copy's own libc */''')
rep('  RESOLVE(jit_region, "retro_gpsp_twin_jit_region");\n#undef RESOLVE\n',
    '  RESOLVE(jit_region, "retro_gpsp_twin_jit_region");\n#undef RESOLVE\n'
    '  th.ctype_init = (void (*)(void))dlsym(th.lib, "__ctype_init");\n')
open(p, 'w').write(s)
print('ok')
