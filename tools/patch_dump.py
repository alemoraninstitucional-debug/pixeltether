p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
if 'debug_dump' not in s:
    s = s.replace('  uint64_t (*thash)(void);\n', '  uint64_t (*thash)(void);\n  bool (*tsave)(void *, size_t);\n', 1)
    s = s.replace('  RESOLVE(thash, "retro_gpsp_twin_hash");\n',
                  '  RESOLVE(thash, "retro_gpsp_twin_hash");\n  RESOLVE(tsave, "retro_gpsp_twin_save");\n', 1)
    helper = '''/* Developer aid: PIXELTETHER_DUMP_DIR=<dir> writes every hashed state of
 * the first 300 frames so a divergence can be diffed field by field. */
static void debug_dump(const char *role, unsigned side, uint32_t frame,
                       bool (*save)(void *, size_t))
{
  const char *dir = getenv("PIXELTETHER_DUMP_DIR");
  if (!dir || frame > 300)
    return;
  const size_t n = retro_gpsp_twin_state_size();
  void *buf = malloc(n);
  if (buf && save(buf, n)) {
    char path[512];
    snprintf(path, sizeof(path), "%s/%s_s%u_f%u.bin", dir, role, side, frame);
    FILE *f = fopen(path, "wb");
    if (f) { fwrite(buf, 1, n, f); fclose(f); }
  }
  free(buf);
}

/* ---- hidden instance thread'''
    s = s.replace('/* ---- hidden instance thread', helper, 1)
    s = s.replace('''      local_hash(s, done, th.thash());
  }''', '''    {
      debug_dump("hid", s, done, th.tsave);
      local_hash(s, done, th.thash());
    }
  }''', 1)
    s = s.replace('''    if (done % HASH_EVERY == 0)
      local_hash(s, done, retro_gpsp_twin_hash());''', '''    if (done % HASH_EVERY == 0) {
      debug_dump("vis", s, done, retro_gpsp_twin_save);
      local_hash(s, done, retro_gpsp_twin_hash());
    }''', 1)
    open(p, 'w').write(s)
    print('patched')
