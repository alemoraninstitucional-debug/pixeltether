# DECISIONS

D1 — Product name **PixelTether**, tagline "Plug & Play & Transfer". No Nintendo marks in app,
package, core or file names. Compatibility described nominatively ("for GB/GBC/GBA games").

D2 — "Two local GBAs" is a *replica* design: each console runs both GBAs (its own visible + a
hidden copy of the peer's) in a deterministic SIO lockstep (twin_link). Only inputs, hashes and
control messages travel during play. Rationale: real-time link over Wi-Fi cannot meet SIO
timing; replicas make the link timing local and exact.

D3 — Lockstep slices: 1232 cycles (one scanline) while either GBA is in Multi-Play, 16 scanlines
when idle. A transfer completes at max(start + duration, boundary) on both sides.

D4 — Inputs delayed 2 frames, sent over UDP with 12-frame redundancy, NACK after 30 ms, TCP
fallback after 1.5 s of UDP silence. Missing input is never invented: the GBA waits.

D5 — Hash of the full serialized state every 60 frames on every copy; any mismatch ends the
session ("divergence") instead of continuing in an inconsistent state.

D6 — Engine contract: both copies of a GBA must run the same engine. Mixed CPU architectures →
interpreter for both GBAs. If a hidden copy cannot run the recompiler, both consoles retry once
with the interpreter (never a silent divergence).

D7 — ARM64 builds use a static executable `.jit` section in the core (MMAP_JIT_CACHE=0), as
gpSP already does on ARM32. Reason: several copies of the core share one process; an mmap'd
cache must lie within ±128 MB of each copy's code, which is not guaranteed (shown under QEMU;
also possible with the legacy bottom-up layout, e.g. `ulimit -s unlimited`). Cost: the library
has an RWX LOAD segment (linker warning), same as ARM32 gpSP builds.

D8 — Official BIOS images are never transferred. A GBA whose BIOS the peer lacks uses the
built-in BIOS for the session (switched only when PC ≥ 0x4000).

D9 — Peer ROM: identical local copy first (by SHA-256), otherwise, only if its owner allows
sharing, received into a memfd (RAM only, never written to storage) and closed once loaded.

D10 — Menu opened (frontend stops calling retro_run for > 400 ms) ends the link on both consoles
via END_REQ/ACK/COMMIT; games keep running single-player; no automatic reconnect: the player
re-selects "Two local GBAs".

D11 — Link Cable Mode can be changed while playing; only "Two local GBAs" is started/stopped at
runtime; the cable type chosen at load stays (upstream semantics).

D12 — Lockstep wait between the two GBAs: busy-spin bounded by time (20 µs default), then sleep
on the futex. A fixed iteration count wasted CPU on fast cores and starved slow ones. Measured
(logs/bench-spin.log, x86_64 host, paced 59.73 fps): 20 µs = 3.1 % of one core vs 1.3 % solo
(was 3.5 % with the fixed count); 1 µs = 31 % (futex churn), so the override
PIXELTETHER_SPIN_US is clamped to ≥ 5 µs. Unpaced throughput unchanged.

D13 — The PortMaster package is pixeltether.zip; gameboylink.zip is a byte-identical copy kept
only because the original spec names that file. The app, UI and docs never use a console
maker's name; the only marks inside are RetroArch's own playlist file names, needed to find
the GB/GBC/GBA playlists (functional reference, listed in dist/BUILD-NOTES.txt).
