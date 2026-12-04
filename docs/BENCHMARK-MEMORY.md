# PixelTether v0.7 — Memory benchmark (link/unlink cycles)

Evidence level: **local test** (x86_64 native) and **QEMU user-mode** (arm64, armhf).
No physical device was measured. Numbers come from `tests/pt_duo` with `SCENARIO=cycles`
(two consoles in one process tree, real UDP/TCP on loopback, full replica session per cycle:
connect, play, quick menu disconnect, reconnect). Logs: `logs/t_sec/`.

Pass criterion: RSS growth after the 10th cycle below 8 MiB (the first cycles warm up
allocator arenas, JIT caches and the parked hidden copy).

## Results

| Arch / run | DRC | Cycles | RSS A first / 10th / last (KiB) | Growth after 10th | Result |
|---|---|---|---|---|---|
| x86_64 native | interpreter | 100/100 | 8056 / 9840 / 10204 | A +364, B +192 KiB | PASS |
| x86_64 native | enabled | 100/100 | 7860 / 9644 / 10008 | A +364, B +220 KiB | PASS |
| arm64 QEMU (3 runs) | enabled | 100/100 each | ~22900 / ~27600 / ~46500 | ~+18.8 MiB | FAIL by RSS, all 300 reconnects OK |
| armhf QEMU | enabled | 30/30 | 20760 / 22728 / 26272 | A +3544 KiB | PASS |
| armhf QEMU | disabled | 30/30 | 20640 / 22476 / 23608 | A +1132 KiB | PASS |
| **armhf QEMU, guest-only** (`MEM=guest`) | enabled | 100/100 | 6608 / 7872 / 8108 | A +236, B +88 KiB | **PASS** |
| **arm64 QEMU, guest-only** (`MEM=guest`) | enabled | 100/100 | 7684 / 9460 / 9832 | A +372, B +220 KiB | **PASS** |

The first five rows use VmRSS, which under QEMU includes QEMU itself. The guest-only rows are the
meaningful ARM numbers (method below); all 200 reconnects of that campaign succeeded.

## Where the ARM growth comes from (QEMU, not the core)

Under `qemu-user`, a process's VmRSS includes QEMU itself (its translator, TB cache and
host heap). The armhf guest lives entirely below 4 GiB, so `/proc/PID/smaps` can be split
into guest mappings (< 4 GiB) and QEMU host mappings (above). From the dumps at cycle 10 and 30
(`SMAPS_DIR`, split by address):

| armhf run | Guest RSS 10 → 30 | QEMU host RSS 10 → 30 |
|---|---|---|
| DRC enabled | 7868 → 7924 KiB (**+56 KiB**) | 14864 → 18348 KiB (+3484 KiB) |
| DRC disabled | 7864 → 7920 KiB (**+56 KiB**) | 14612 → 15688 KiB (+1076 KiB) |

The mappings that grow are `qemu-arm`'s `[heap]` and a new 64 MiB host glibc arena
(rw-p + ---p reservation), i.e. per-thread translator state that `qemu-user` keeps for
each guest thread created and destroyed by a link cycle. The DRC-enabled run grows more
because guest code generation invalidates translated blocks, which QEMU re-translates.
The guest itself (core, hidden copy, namespace libc, JIT buffer) grows about 2.8 KiB per
cycle, in line with the flat x86_64 native result.

Conclusion: the ARM RSS growth is a **QEMU measurement artifact**.

### Guest-only measurement for both ARM architectures (`MEM=guest`)
`tests/pt_duo.c` with `MEM=guest`: each console process takes the list of guest mappings from
`/proc/self/maps` (emulated by qemu-user: guest mappings only) and sums the real `Rss`/`Pss` of those
mappings from `/proc/self/task/<pid>/smaps` (not intercepted by QEMU, so it is the host kernel's
truth). A zero or unmatched result is an error, never a pass. With 100 cycles, DRC on, one console per
process (`tools/t_arm_guestmem.sh`, logs `logs/t_sec/{armhf,arm64}_guestmem_100.log`):

| Arch | Cycle 1 / 10 / 50 / 100, console A (KiB) | Growth after 10th |
|---|---|---|
| armhf | 6608 / 7872 / 7980 / 8108 | A +236, B +88 KiB |
| arm64 | 7684 / 9460 / 9604 / 9832 | A +372, B +220 KiB |

Same shape as x86_64 native: warm-up during the first cycles, then flat. **Still pending:** the same
100 cycles on a physical device, reading `/proc/PID/status` (no QEMU there, so VmRSS is direct).

## Fixes that made the native result flat

See `MEMORY-MANAGEMENT.md`: namespace `M_ARENA_MAX=1`, parking the hidden copy on every
glibc (JIT range kept reserved), `__ctype_init` on shadow threads, freeing the hash scratch
and saved BIOS in `retro_deinit`.

## How to reproduce

```
SCENARIO=cycles CYCLES=100 ./pt_duo <rom>              # x86_64
MEM=guest PROC=1 SCENARIO=cycles CYCLES=100 qemu-arm -L <sysroot> ./pt_duo_armhf <core>  # or tools/t_arm_guestmem.sh
```
The ROM is never included; any GBA ROM you own works.
