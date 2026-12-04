p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
old = '  RESOLVE(jit_region, "retro_gpsp_twin_jit_region");\n#undef RESOLVE\n'
assert s.count(old) == 1
if 'hidden copy base' not in s:
    s = s.replace(old, old + '''  if (getenv("PIXELTETHER_DEBUG")) {
    struct link_map *lm_ = NULL;
    if (!dlinfo(th.lib, RTLD_DI_LINKMAP, &lm_) && lm_)
      fprintf(stderr, "[twin] hidden copy base %#lx (%s)\n", (unsigned long)lm_->l_addr,
              th.hole ? "hole" : "no hole");
  }
''')
open(p, 'w').write(s)
print('ok')
