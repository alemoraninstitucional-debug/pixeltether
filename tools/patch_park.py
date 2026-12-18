"""twin_host: park the hidden copy instead of dlclose when the C library cannot reclaim
dlmopen namespaces (glibc < 2.34: every LM_ID_NEWLM is new and static TLS runs out after
~10 sessions). Parked copy: deinit'ed, its .bss (+ static JIT cache) returned to the
kernel with MADV_DONTNEED (reads back as zeros = pristine), its namespace's malloc
trimmed. Next session reuses the same namespace."""
p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
def rep(old, new):
    global s
    assert s.count(old) == 1, old
    s = s.replace(old, new)

rep('/* ---- lifecycle --------------------------------------------------------- */\n',
'''/* ---- lifecycle --------------------------------------------------------- */

/* glibc < 2.34 never reuses a dlmopen namespace: each LM_ID_NEWLM is new and
 * the static TLS surplus is exhausted after ~10 of them ("cannot allocate
 * memory in static TLS block", reproduced with tests/pt_nsloop.c on glibc
 * 2.28). There the hidden copy is parked between sessions instead of closed.
 * PIXELTETHER_PARK=1|0 forces either behaviour (tests). */
static void *parked_lib;
static bool must_park(void)
{
  const char *e = getenv("PIXELTETHER_PARK");
  if (e && *e)
    return *e == '1';
  unsigned maj = 0, min = 0;
  if (sscanf(gnu_get_libc_version(), "%u.%u", &maj, &min) != 2)
    return true;
  return maj < 2 || (maj == 2 && min < 34);
}

/* Return the parked copy's zero-initialised memory (.bss, which also holds
 * the static JIT cache) to the kernel: MADV_DONTNEED on private anonymous
 * pages makes them read back as zeros, i.e. exactly the state after a fresh
 * load. File-backed .data is left alone (it holds relocated pointers). */
static size_t scrub_bss(void *lib)
{
  struct link_map *lm = NULL;
  if (dlinfo(lib, RTLD_DI_LINKMAP, &lm) || !lm)
    return 0;
  const ElfW(Ehdr) *eh = (const ElfW(Ehdr) *)lm->l_addr;
  if (memcmp(eh->e_ident, ELFMAG, SELFMAG))
    return 0;
  const ElfW(Phdr) *ph = (const ElfW(Phdr) *)(lm->l_addr + eh->e_phoff);
  const uintptr_t pg = (uintptr_t)sysconf(_SC_PAGESIZE);
  size_t freed = 0;
  for (unsigned i = 0; i < eh->e_phnum; i++) {
    if (ph[i].p_type != PT_LOAD || !(ph[i].p_flags & PF_W) || ph[i].p_memsz <= ph[i].p_filesz)
      continue;
    uintptr_t b0 = lm->l_addr + ph[i].p_vaddr + ph[i].p_filesz;
    uintptr_t b1 = lm->l_addr + ph[i].p_vaddr + ph[i].p_memsz;
    uintptr_t a0 = (b0 + pg - 1) & ~(pg - 1);
    uintptr_t a1 = (b1 + pg - 1) & ~(pg - 1);
    memset((void *)b0, 0, (a0 < b1 ? a0 : b1) - b0);       /* partial first page */
    if (a1 > a0 && !madvise((void *)a0, a1 - a0, MADV_DONTNEED))
      freed += a1 - a0;
  }
  int (*trim)(size_t) = (int (*)(size_t))dlsym(lib, "malloc_trim");
  if (trim)
    trim(0);
  return freed;
}
''')
rep('''  if (th.lib)
    dlclose(th.lib);''', '''  if (th.lib) {
    if (must_park()) {
      size_t n = scrub_bss(th.lib);
      parked_lib = th.lib;
      if (getenv("PIXELTETHER_DEBUG"))
        fprintf(stderr, "[twin] hidden GBA parked, %zu KiB returned\\n", n >> 10);
    } else
      dlclose(th.lib);
  }''')
rep('''    th.hole_size = 64u << 20;
    th.hole = mmap(NULL, th.hole_size, PROT_NONE,
                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (th.hole == MAP_FAILED)
      th.hole = NULL;
    th.lib = dlmopen(LM_ID_NEWLM, self.dli_fname, RTLD_NOW | RTLD_LOCAL);''',
'''    th.hole = NULL;
    if (parked_lib) {                /* reuse the namespace of a parked copy */
      th.lib = parked_lib;
      parked_lib = NULL;
    } else {
      th.hole_size = 64u << 20;
      th.hole = mmap(NULL, th.hole_size, PROT_NONE,
                     MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
      if (th.hole == MAP_FAILED)
        th.hole = NULL;
      th.lib = dlmopen(LM_ID_NEWLM, self.dli_fname, RTLD_NOW | RTLD_LOCAL);
    }''')
# includes
inc = '#include <link.h>\n#include <elf.h>\n#include <gnu/libc-version.h>\n'
first = s.find('#include')
s = s[:first] + inc + s[first:]
open(p, 'w').write(s)
print('patched')
