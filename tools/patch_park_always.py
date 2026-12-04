"""twin_host: stop the per-session memory growth measured by the 100-cycle campaign
(~448 KiB RSS + ~130 MiB address space per session, x86 glibc 2.39 and parked alike).

1) The hidden copy is parked on every glibc (not only < 2.34): dlclose() of a dlmopen
   namespace never returns that namespace's libc heap, so a fresh namespace per session
   leaks it. PIXELTETHER_PARK=0 still forces the old path (tests).
2) The namespace's libc never learns that a thread created by the main libpthread exited,
   so each new shadow thread got a brand-new malloc arena (64 MiB reservation) that was never
   reused. One arena (M_ARENA_MAX = 1) in that libc: every shadow thread reuses it."""
p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
if 'M_ARENA_MAX' in s:
    print('already'); raise SystemExit
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('''  unsigned maj = 0, min = 0;
  if (sscanf(gnu_get_libc_version(), "%u.%u", &maj, &min) != 2)
    return true;
  return maj < 2 || (maj == 2 && min < 34);
}''', '''  /* Every glibc: a dlclose()d namespace keeps its libc heap (leak per session), and
   * glibc < 2.34 cannot even reuse namespaces. */
  return true;
}''')
rep('''      if (th.lib && must_park())
        snapshot_data(th.lib);            /* pristine image for later parking */''',
'''      if (th.lib && must_park())
        snapshot_data(th.lib);            /* pristine image for later parking */
      if (th.lib) {
        /* one malloc arena in the copy's libc: threads made by the main libpthread
         * never release theirs there, so each session would add a 64 MiB arena */
        int (*mo)(int, int) = (int (*)(int, int))dlsym(th.lib, "mallopt");
        if (mo)
          mo(-8 /* M_ARENA_MAX */, 1);
      }''')
open(p, 'w').write(s)
print('ok')
