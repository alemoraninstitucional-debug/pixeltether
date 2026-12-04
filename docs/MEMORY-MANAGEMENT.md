# Memory management (spec §10)

How PixelTether keeps memory flat across many Cable Link sessions. Measurements are from the
`pt_duo` harness (x86_64 native and QEMU arm64/armhf with the glibc 2.28 sysroot), not from
devices. Campaign numbers: BENCHMARK-MEMORY.md.

## The hidden GBA ("Two local GBAs")

Each console runs a second copy of gpSP (the other player's GBA), loaded with
`dlmopen(LM_ID_NEWLM)` so that its globals are separate from the visible GBA.

### Problems found by the connect/disconnect campaign

| Problem | Where | Effect | Fix |
|---|---|---|---|
| glibc < 2.34 never reuses a dlmopen namespace; static TLS runs out after ~11 | ArkOS (2.30) and other old firmwares | Hidden GBA fails to open after ~10 reconnects | Park the copy instead of `dlclose` |
| `dlclose` of a namespace never returns that namespace's libc heap | every glibc | Leak per session | Park on every glibc |
| The namespace libc never learns that a thread created by the main libpthread exited | every glibc | One new 64 MiB malloc arena per session | `mallopt(M_ARENA_MAX, 1)` in the copy's libc |
| The namespace libc's per-thread ctype pointers are not set up on that thread | glibc 2.28 armhf (crash on the 2nd session) | Segfault in `isspace`/`strtol` | Call that libc's `__ctype_init` at thread start |
| 416 KiB hash scratch buffer (and saved BIOS) never freed | gpSP core | 420 KiB leak per session | Freed in `retro_deinit` |

### Parking (src/gpsp/libretro/twin_host.c)

When a session ends, the hidden copy is deinitialised and kept loaded ("parked"):

1. `retro_deinit` frees the copy's buffers (and unmaps its JIT cache on ARM32).
2. `.bss` (which also holds the static JIT cache on arm64) is returned to the kernel with
   `MADV_DONTNEED`: the pages read back as zeros, exactly as after a fresh load.
3. Initialised writable data (`.data`, after RELRO) is restored from a copy taken right after
   `dlmopen`, so the copy starts every session in its post-load state (≈60–76 KiB).
4. The address range of an mmap'ed JIT cache (ARM32) stays reserved (`PROT_NONE`) and is
   handed back at the next session, so the cache lands at the same place within branch range.
5. `malloc_trim(0)` in the copy's libc returns free heap pages.

The next session reuses the same namespace. `PIXELTETHER_PARK=0` restores the old
`dlclose` path (tests only).

## Other per-session memory

- The peer's ROM is received into a `memfd` (RAM only, never written to storage) and closed as
  soon as the hidden GBA holds its own copy; ROM ≤ 32 MiB is enforced.
- Both initial states (≤ 1 MiB each) are freed after installation.
- Before a session starts, `MemAvailable` must cover ROM + 24 MiB + 2 states + 48 MiB margin;
  otherwise: "Insufficient memory for replicated Cable Link." /
  "Memoria insuficiente para iniciar Cable Link replicado."
- The visible GBA is never touched to free memory; no `drop_caches`, no swap or VM changes.

## Measured (x86_64, 30 cycles, after the fixes)

RSS of console A: 8.1 MiB after the first session, 9.9 MiB at cycle 10, 9.9 MiB at cycle 30
(+32 KiB between cycle 10 and 30). Before the fixes: +8.4 MiB over the same 20 cycles.
