
#include <stdint.h>
#include <stdbool.h>

#include "memmap.h"

// The JIT cache buffer is allocated via mmap (or win equivalent) so that it
// can be RWX. On top of that, we need the bufer to be "close" to the text
// segment, so that we can perform jumps between the two code blocks.
// Android and some other platforms discourage the usage of sections in the
// binary (ie. on-disk ELF) that are marked as executable and writtable for
// security reasons. Therefore we prefer to use mmap even though it can be
// tricky to map correctly.

// To map a block close to the code, we take the function address as a proxy
// of the text section address, and try to map the cache next to it. This is
// an iterative process of trial and error that is hopefully successful.

// Jump/Call offset requirements:
// x86-64 has a +/- 2GB offset requirement.
// ARM64 has a +/-128MB offset requirement.
// ARM32 has a +/- 32MB offset requirement (gpsp does not require this).
// MIPS requires blocks to be within the same 256MB boundary (identical 4 MSB)

#ifdef MMAP_JIT_CACHE

// JIT block requirements translated to allocation code.
#if defined(MIPS_ARCH)
  #define _MAP_ITERATIONS           1024   // Test -/+2GB in 4MB steps
  #define _MAP_STEP         (4*1024*1024)
  #define _VALIDATE_BLOCK_FN(ptr, size) \
          validate_addr_section_mips(ptr, size)
#elif defined(ARM64_ARCH)
  #define _MAP_ITERATIONS            256   // Test -/+128MB in 1MB steps
  #define _MAP_STEP           (1024*1024)
  #define _VALIDATE_BLOCK_FN(ptr, size) \
          validate_addr_offset(ptr, size, 128)
#else
  #define _MAP_ITERATIONS           1024   // Test -/+2GB in 4MB steps
  #define _MAP_STEP         (4*1024*1024)
  #define _VALIDATE_BLOCK_FN(ptr, size) \
          validate_addr_offset(ptr, size, 2048)
#endif

bool validate_addr_offset(void *ptr, unsigned size, unsigned max_offset_mb) {
	// Ensure that the start and the end of the block is not too far away.
	uintptr_t ref_addr = (uintptr_t)(map_jit_block);
	uintptr_t start_addr = (uintptr_t)ptr;
	uintptr_t end_addr = start_addr + size;
	uintptr_t dist1 = start_addr > ref_addr ? start_addr - ref_addr
	                                        : ref_addr - start_addr;
	uintptr_t dist2 = end_addr > ref_addr ? end_addr - ref_addr
	                                      : ref_addr - end_addr;

	return dist1 < max_offset_mb * 1024 * 1024 &&
	       dist2 < max_offset_mb * 1024 * 1024;
}

bool validate_addr_section_mips(void *ptr, unsigned size, unsigned max_offset_mb) {
	uintptr_t ref_addr = (uintptr_t)(map_jit_block);
	uintptr_t start_addr = (uintptr_t)ptr;
	uintptr_t end_addr = start_addr + size;
	const uintptr_t msk = ~0xFFFFFFFU;  // 256MB block

	return (ref_addr & msk) == (start_addr & msk) &&
	       (ref_addr & msk) == (end_addr & msk);
}

#ifdef WIN32

	#include <windows.h>
	#include <io.h>

	void *map_jit_block(unsigned size) {
		unsigned i;
		uintptr_t base = (uintptr_t)(map_jit_block) & (~(_MAP_STEP - 1ULL));
		for (i = 0; i < _MAP_ITERATIONS; i++) {
			int offset = ((i & 1) ? 1 : -1) * (i >> 1) * _MAP_STEP;
			uintptr_t baddr = base + (intptr_t)offset;
			if (!baddr)
				continue;    // Do not map NULL, bad things happen :)

			void *p = VirtualAlloc((void*)baddr, size, MEM_COMMIT|MEM_RESERVE, PAGE_EXECUTE_READWRITE);
			if (p) {
				if (_VALIDATE_BLOCK_FN(p, size))
					return p;

				VirtualFree(p, 0, MEM_RELEASE);
			}

		}
		return 0;
	}

	void unmap_jit_block(void *bufptr, unsigned size) {
		VirtualFree(bufptr, 0, MEM_RELEASE);
	}

#else

	#include <sys/mman.h>
	#include <stdio.h>
	#include <stdlib.h>
	#include <errno.h>

	/* A region reserved by the caller (PROT_NONE, owned by it) where the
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
		for (i = 0; i < _MAP_ITERATIONS; i++) {
			int offset = ((i & 1) ? 1 : -1) * (i >> 1) * _MAP_STEP;
			uintptr_t baddr = base + (intptr_t)offset;
			if (!baddr)
				continue;    // Do not map NULL, bad things happen :)

			void *p = mmap((void*)baddr, size, PROT_READ|PROT_WRITE|PROT_EXEC,
			                                   flags, -1, 0);
			/* mmap signals failure with MAP_FAILED, not NULL. */
			if (p != MAP_FAILED) {
				if (_VALIDATE_BLOCK_FN(p, size))
					return p;

				munmap(p, size);
			}
		}
		#if defined(MAP_FIXED_NOREPLACE) && !defined(__APPLE__)
		/* Address hints may be ignored when the neighbourhood of the code is
		 * fragmented (e.g. a second copy of the core loaded with dlmopen()).
		 * Ask for the exact candidates instead: never replaces a mapping, and
		 * kernels older than 4.17 treat it as a hint, which is validated too. */
		for (i = 1; i < _MAP_ITERATIONS; i++) {
			int offset = ((i & 1) ? 1 : -1) * (i >> 1) * _MAP_STEP;
			uintptr_t baddr = base + (intptr_t)offset;
			if (!baddr || (i >> 1) == 0)
				continue;
			void *p = mmap((void*)baddr, size, PROT_READ|PROT_WRITE|PROT_EXEC,
			               flags | MAP_FIXED_NOREPLACE, -1, 0);
			if (p != MAP_FAILED) {
				if (_VALIDATE_BLOCK_FN(p, size))
					return p;
				munmap(p, size);
			}
		}
		#endif
		if (getenv("PIXELTETHER_DEBUG")) {
			void *p = mmap((void*)(base + _MAP_STEP * 8), size, PROT_READ|PROT_WRITE|PROT_EXEC, flags, -1, 0);
			fprintf(stderr, "[jit] region %p+%zu; no block near %p (size %u): a hint gave %p\n",
			        (void *)jit_region_base, jit_region_size, (void *)base, size, p);
			if (p != MAP_FAILED) munmap(p, size);
			{
				void *q = mmap((void*)(base - _MAP_STEP * 40), size, PROT_READ|PROT_WRITE|PROT_EXEC,
				               flags | MAP_FIXED_NOREPLACE, -1, 0);
				fprintf(stderr, "[jit] NOREPLACE at %p -> %p (errno %d)\n",
				        (void *)(base - _MAP_STEP * 40), q, q == MAP_FAILED ? errno : 0);
				if (q != MAP_FAILED) munmap(q, size);
			}
			FILE *m = fopen("/proc/self/maps", "r");
			char line[256];
			while (m && fgets(line, sizeof(line), m)) {
				unsigned long a = strtoul(line, NULL, 16);
				if (a + 160ul * 1024 * 1024 > base && a < base + 160ul * 1024 * 1024)
					fprintf(stderr, "[jit]   %s", line);
			}
			if (m) fclose(m);
		}
		return 0;
	}

	void unmap_jit_block(void *bufptr, unsigned size) {
		munmap(bufptr, size);
	}

#endif /* WIN32 */

#endif /* MMAP_JIT_CACHE */

