"""twin_host park: also restore initialised writable data (.data) to its post-load image,
so a reused namespace starts exactly like a fresh dlmopen (armhf keeps JIT bookkeeping there)."""
p = '/root/gbl/v07/src/gpsp/libretro/twin_host.c'
s = open(p).read()
def rep(old, new):
    global s
    assert s.count(old) == 1, old[:60]
    s = s.replace(old, new)

rep('static void *parked_lib;\n', '''static void *parked_lib;

/* Post-load image of the writable, file-backed data of the hidden copy
 * (everything after RELRO): restored when parking. */
static struct { uintptr_t addr; size_t len; void *copy; } pristine[4];
static unsigned npristine;

static bool lib_phdrs(void *lib, struct link_map **lmo, const ElfW(Phdr) **pho, unsigned *n)
{
  struct link_map *lm = NULL;
  if (dlinfo(lib, RTLD_DI_LINKMAP, &lm) || !lm)
    return false;
  const ElfW(Ehdr) *eh = (const ElfW(Ehdr) *)lm->l_addr;
  if (memcmp(eh->e_ident, ELFMAG, SELFMAG))
    return false;
  *lmo = lm;
  *pho = (const ElfW(Phdr) *)(lm->l_addr + eh->e_phoff);
  *n = eh->e_phnum;
  return true;
}

static void snapshot_data(void *lib)
{
  struct link_map *lm;
  const ElfW(Phdr) *ph;
  unsigned n;
  const uintptr_t pg = (uintptr_t)sysconf(_SC_PAGESIZE);
  uintptr_t relro_end = 0;
  for (unsigned i = 0; i < npristine; i++)
    free(pristine[i].copy);
  npristine = 0;
  if (!lib_phdrs(lib, &lm, &ph, &n))
    return;
  for (unsigned i = 0; i < n; i++)
    if (ph[i].p_type == PT_GNU_RELRO)
      relro_end = (lm->l_addr + ph[i].p_vaddr + ph[i].p_memsz) & ~(pg - 1);
  for (unsigned i = 0; i < n && npristine < 4; i++) {
    if (ph[i].p_type != PT_LOAD || !(ph[i].p_flags & PF_W) || !ph[i].p_filesz)
      continue;
    uintptr_t a = lm->l_addr + ph[i].p_vaddr, b = a + ph[i].p_filesz;
    if (relro_end > a)
      a = relro_end < b ? relro_end : b;       /* read-only after relocation */
    if (b <= a)
      continue;
    void *c = malloc(b - a);
    if (!c)
      continue;
    memcpy(c, (void *)a, b - a);
    pristine[npristine].addr = a;
    pristine[npristine].len = b - a;
    pristine[npristine].copy = c;
    npristine++;
  }
}

static size_t restore_data(void)
{
  size_t n = 0;
  for (unsigned i = 0; i < npristine; i++) {
    memcpy((void *)pristine[i].addr, pristine[i].copy, pristine[i].len);
    n += pristine[i].len;
  }
  return n;
}
''')
rep('''      size_t n = scrub_bss(th.lib);
      parked_lib = th.lib;''', '''      size_t n = scrub_bss(th.lib);
      size_t d = restore_data();
      parked_lib = th.lib;''')
rep(r'''        fprintf(stderr, "[twin] hidden GBA parked, %zu KiB returned\n", n >> 10);''',
    r'''        fprintf(stderr, "[twin] hidden GBA parked, %zu KiB returned, %zu KiB data restored\n",
                n >> 10, d >> 10);''')
rep('''      th.lib = dlmopen(LM_ID_NEWLM, self.dli_fname, RTLD_NOW | RTLD_LOCAL);
    }''', '''      th.lib = dlmopen(LM_ID_NEWLM, self.dli_fname, RTLD_NOW | RTLD_LOCAL);
      if (th.lib && must_park())
        snapshot_data(th.lib);            /* pristine image for later parking */
    }''')
open(p, 'w').write(s)
print('ok')
