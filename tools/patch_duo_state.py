"""pt_duo: SCENARIO=savestate / loadstate / cheat / reset: during a link console A uses a
game-altering frontend function from its own thread (as RetroArch would). Expected: the link
ends on BOTH consoles (disconnect notice on A and B), the function succeeds, both keep running."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'fe_action' in s:
    print('already'); raise SystemExit
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('  volatile uint32_t snap_seq;\n};\n', '''  volatile uint32_t snap_seq;
  /* frontend action run by the owning thread between frames: 1 save, 2 load, 3 cheat, 4 reset */
  volatile int fe_action, fe_done, fe_ok;
};
''')
rep('''    d->run();
    d->frame++;''', '''    if (d->fe_action) {
      size_t (*ssz)(void) = (size_t (*)(void))dlsym(d->lib, "retro_serialize_size");
      bool (*ser)(void *, size_t) = (bool (*)(void *, size_t))dlsym(d->lib, "retro_serialize");
      bool (*unser)(const void *, size_t) = (bool (*)(const void *, size_t))dlsym(d->lib, "retro_unserialize");
      void (*cheat)(unsigned, bool, const char *) =
        (void (*)(unsigned, bool, const char *))dlsym(d->lib, "retro_cheat_set");
      void (*rst)(void) = (void (*)(void))dlsym(d->lib, "retro_reset");
      static uint8_t *buf;
      size_t n = ssz ? ssz() : 0;
      if (!buf && n) buf = malloc(n);
      int ok = 0;
      switch (d->fe_action) {
      case 1: ok = buf && ser && ser(buf, n); break;
      case 2: ok = buf && ser && unser && ser(buf, n) && unser(buf, n); break;
      case 3: if (cheat) { cheat(0, true, "02000000:00"); ok = 1; } break;
      case 4: if (rst) { rst(); ok = 1; } break;
      }
      d->fe_ok = ok;
      d->fe_action = 0;
      d->fe_done = 1;
    }
    d->run();
    d->frame++;''')
rep('  if (!strcmp(scenario, "cycles")) {          /* cycles_scenario */\n', r'''  {
    const char *acts[] = { "savestate", "loadstate", "cheat", "reset" };
    for (int a = 0; a < 4; a++) {
      if (strcmp(scenario, acts[a])) continue;
      D[0].fe_done = 0;
      D[0].fe_action = a + 1;
      retro_time_t ta = now_us();
      while (!D[0].fe_done && now_us() - ta < 5000000) usleep(1000);
      while (!(D[0].msgs_disconnected && D[1].msgs_disconnected) && now_us() - ta < 5000000)
        usleep(1000);
      const double ms = (now_us() - ta) / 1000.0;
      uint32_t fa = D[0].frame, fb = D[1].frame;
      usleep(500000);
      report(scenario);
      const bool ok = D[0].fe_done && D[0].fe_ok && D[0].msgs_disconnected >= 1 &&
                      D[1].msgs_disconnected >= 1 && D[0].frame > fa + 10 && D[1].frame > fb + 10;
      printf("RESULT %s=%s (function ok=%d, link ended A=%d B=%d in %.0f ms, both keep running)\n",
             scenario, ok ? "PASS" : "FAIL", D[0].fe_ok, D[0].msgs_disconnected,
             D[1].msgs_disconnected, ms);
      if (!ok) rc = 1;
    }
  }

  if (!strcmp(scenario, "cycles")) {          /* cycles_scenario */
''')
open(p, 'w').write(s)
print('pt_duo frontend-action scenarios added')
