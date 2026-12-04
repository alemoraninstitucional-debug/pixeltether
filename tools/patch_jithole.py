R = '/root/gbl/v07/src/gpsp/'

def sub(s, old, new):
    assert s.count(old) == 1, 'missing/ambiguous: ' + old[:80]
    return s.replace(old, new)

# ---- memmap.c: optional caller-provided region for the JIT block
p = R + 'memmap.c'
s = open(p).read()
if 'map_jit_set_region' not in s:
    s = sub(s, '''	// Posix implementation
	void *map_jit_block(unsigned size) {
		unsigned i;
		uintptr_t base = (uintptr_t)(map_jit_block) & (~(_MAP_STEP - 1ULL));
		int flags = MAP_ANON | MAP_PRIVATE;
		#ifdef __APPLE__
		/* RWX mappings require MAP_JIT under the hardened runtime and
		 * unconditionally on Apple silicon, where writes are then gated
		 * per-thread (see jit_write_enable/jit_exec_enable). */
		flags |= MAP_JIT;
		#endif
''', '''	/* A region reserved by the caller (PROT_NONE, owned by it) where the
	 * JIT block may be placed with MAP_FIXED. Used for the hidden copy of
	 * the core, whose code lands next to a hole reserved for this. */
	static uintptr_t jit_region_base;
	static size_t jit_region_size;
	static void *jit_region_used;

	void map_jit_set_region(void *ptr, size_t size) {
		jit_region_base = (uintptr_t)ptr;
		jit_region_size = size;
		jit_region_used = NULL;
	}

	void *map_jit_region_used(void) {
		return jit_region_used;
	}

	// Posix implementation
	void *map_jit_block(unsigned size) {
		unsigned i;
		uintptr_t base = (uintptr_t)(map_jit_block) & (~(_MAP_STEP - 1ULL));
		int flags = MAP_ANON | MAP_PRIVATE;
		#ifdef __APPLE__
		/* RWX mappings require MAP_JIT under the hardened runtime and
		 * unconditionally on Apple silicon, where writes are then gated
		 * per-thread (see jit_write_enable/jit_exec_enable). */
		flags |= MAP_JIT;
		#endif
		#ifndef __APPLE__
		if (jit_region_size >= size) {
			const uintptr_t cand[2] = {
				(jit_region_base + jit_region_size - size) & ~(uintptr_t)0xFFFF,
				jit_region_base };
			for (i = 0; i < 2; i++) {
				if (cand[i] < jit_region_base ||
				    cand[i] + size > jit_region_base + jit_region_size ||
				    !_VALIDATE_BLOCK_FN((void *)cand[i], size))
					continue;
				/* Replaces part of the caller's own reservation, nothing else. */
				void *p = mmap((void *)cand[i], size, PROT_READ|PROT_WRITE|PROT_EXEC,
				               flags | MAP_FIXED, -1, 0);
				if (p != MAP_FAILED) {
					jit_region_used = p;
					return p;
				}
			}
		}
		#endif
''')
    open(p, 'w').write(s)

p = R + 'memmap.h'
s = open(p).read()
if 'map_jit_set_region' not in s:
    s = sub(s, 'void *map_jit_block(unsigned size);',
            'void *map_jit_block(unsigned size);\n#include <stddef.h>\nvoid map_jit_set_region(void *ptr, size_t size);\nvoid *map_jit_region_used(void);')
    open(p, 'w').write(s)

# ---- libretro.c exports
p = R + 'libretro/libretro.c'
s = open(p).read()
if 'retro_gpsp_twin_jit_region' not in s:
    s = sub(s, 'int retro_gpsp_twin_engine(void)\n{',
'''void retro_gpsp_twin_jit_region(void *ptr, size_t size, void **used)
{
#if defined(MMAP_JIT_CACHE) && !defined(_WIN32)
   if (used)
      *used = map_jit_region_used();
   else
      map_jit_set_region(ptr, size);
#else
   if (used)
      *used = NULL;
#endif
}

int retro_gpsp_twin_engine(void)
{''')
    if '#include "memmap.h"' not in s:
        s = sub(s, '#include "twin_host.h"', '#include "twin_host.h"\n#if defined(MMAP_JIT_CACHE)\n#include "memmap.h"\n#endif')
    open(p, 'w').write(s)

# ---- twin_host.c: keep the hole and hand it to the copy
p = R + 'libretro/twin_host.c'
s = open(p).read()
if 'jit_region' not in s:
    s = sub(s, '''    const size_t hole_size = 64u << 20;
    void *hole = mmap(NULL, hole_size, PROT_NONE,
                      MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    th.lib = dlmopen(LM_ID_NEWLM, self.dli_fname, RTLD_NOW | RTLD_LOCAL);
    if (hole != MAP_FAILED)
      munmap(hole, hole_size);
  }''', '''    th.hole_size = 64u << 20;
    th.hole = mmap(NULL, th.hole_size, PROT_NONE,
                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (th.hole == MAP_FAILED)
      th.hole = NULL;
    th.lib = dlmopen(LM_ID_NEWLM, self.dli_fname, RTLD_NOW | RTLD_LOCAL);
  }''')
    s = sub(s, '''  RESOLVE(tsave, "retro_gpsp_twin_save");
#undef RESOLVE
''', '''  RESOLVE(tsave, "retro_gpsp_twin_save");
  RESOLVE(jit_region, "retro_gpsp_twin_jit_region");
#undef RESOLVE
''')
    s = sub(s, '''  th.set_input(silent_input);
  th.init();''', '''  th.set_input(silent_input);
  if (th.hole)
    th.jit_region(th.hole, th.hole_size, NULL);
  th.init();
  release_hole();''')
    s = sub(s, '  bool (*tsave)(void *, size_t);\n',
            '  bool (*tsave)(void *, size_t);\n  void (*jit_region)(void *, size_t, void **);\n'
            '  void *hole;                      /* reservation next to the copy */\n  size_t hole_size;\n')
    # helper + release in destroy()
    s = sub(s, 'static void destroy(void)\n{', '''/* Give back the part of the reservation the copy's JIT cache did not take
 * (the cache itself is unmapped by the copy's retro_deinit). */
static void release_hole(void)
{
  if (!th.hole)
    return;
  void *used = NULL;
  if (th.jit_region)
    th.jit_region(NULL, 0, &used);
  const uintptr_t h0 = (uintptr_t)th.hole, h1 = h0 + th.hole_size;
  const uintptr_t u0 = (uintptr_t)used;
  if (used && u0 >= h0 && u0 < h1) {
    const size_t jit = ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE;
    if (u0 > h0)
      munmap(th.hole, u0 - h0);
    if (u0 + jit < h1)
      munmap((void *)(u0 + jit), h1 - (u0 + jit));
  } else {
    munmap(th.hole, th.hole_size);
  }
  th.hole = NULL;
}

static void destroy(void)
{
  release_hole();''')
    if '"../gpsp_config.h"' not in s:
        s = sub(s, '#include "../twin_link.h"', '#include "../twin_link.h"\n#include "../gpsp_config.h"')
    open(p, 'w').write(s)
print('ok')
