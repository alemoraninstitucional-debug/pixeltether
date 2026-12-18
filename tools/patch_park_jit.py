r"""twin_host park: keep the hidden copy's JIT address range reserved while parked.
The first session places the cache (MAP_FIXED) in a hole next to the copy's code, within
branch range. Parking unmapped it and lost the region setting (.bss), so a reused copy
searched for a new place. Now the exact range is re-reserved (PROT_NONE) right after the
copy's deinit and handed back as the hole on reuse: the reused copy maps its cache at the
same address, exactly like the first session."""
p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('static void *parked_lib;\n',
    'static void *parked_lib;\nstatic void *parked_hole;          /* JIT range of the parked copy, PROT_NONE */\n')
rep('''  if (th.loaded)
    th.unload();
  if (th.initialized)
    th.deinit();
  if (th.lib) {
    if (must_park()) {''', '''  if (th.loaded)
    th.unload();
  void *jit_used = NULL;
  if (th.initialized && th.jit_region)
    th.jit_region(NULL, 0, &jit_used);
  if (th.initialized)
    th.deinit();               /* unmaps the copy's JIT cache */
  if (th.lib) {
    if (must_park()) {
      const size_t jit = ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE;
      if (jit_used && !parked_hole) {
        void *r = mmap(jit_used, jit, PROT_NONE,
                       MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED_NOREPLACE, -1, 0);
        if (r == jit_used)
          parked_hole = r;
        else if (r != MAP_FAILED)
          munmap(r, jit);      /* kernel < 4.17 treated it as a hint elsewhere */
      }''')
rep('''    if (parked_lib) {                /* reuse the namespace of a parked copy */
      th.lib = parked_lib;
      parked_lib = NULL;''', '''    if (parked_lib) {                /* reuse the namespace of a parked copy */
      th.lib = parked_lib;
      parked_lib = NULL;
      if (parked_hole) {             /* its cache goes back where it was */
        th.hole = parked_hole;
        th.hole_size = ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE;
        parked_hole = NULL;
      }''')
if '#ifndef MAP_FIXED_NOREPLACE' not in s:
    s = s.replace('static void *parked_lib;\n',
                  '#ifndef MAP_FIXED_NOREPLACE\n#define MAP_FIXED_NOREPLACE 0x100000\n#endif\nstatic void *parked_lib;\n', 1)
open(p, 'w').write(s)
print('ok')
