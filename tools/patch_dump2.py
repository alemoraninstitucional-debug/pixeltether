p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
s = s.replace('''    th.shadow_frames++;
    const uint32_t done = th.frame[s];      /* frames completed so far */
''', '''    th.shadow_frames++;
    const uint32_t done = th.frame[s];      /* frames completed so far */
    if (th.mode == TWIN_MODE_REPLICA && done <= 64 && !th.quit)
      debug_dump("hid", s, done, th.tsave);
''', 1)
s = s.replace('''    {
      debug_dump("hid", s, done, th.tsave);
      local_hash(s, done, th.thash());
    }''', '''      local_hash(s, done, th.thash());''', 1)
s = s.replace('''    const uint32_t done = th.frame[s];
    if (done % HASH_EVERY == 0) {
      debug_dump("vis", s, done, retro_gpsp_twin_save);
      local_hash(s, done, retro_gpsp_twin_hash());
    }''', '''    const uint32_t done = th.frame[s];
    if (done <= 64)
      debug_dump("vis", s, done, retro_gpsp_twin_save);
    if (done % HASH_EVERY == 0)
      local_hash(s, done, retro_gpsp_twin_hash());''', 1)
open(p, 'w').write(s)
print(s.count('debug_dump('))
