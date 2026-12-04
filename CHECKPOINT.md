# CHECKPOINT — PixelTether v0.6 "Universal"

Read this first after any context reset. Then DECISIONS.md, BLOCKERS.md, TASKS.json, ESTADO-REAL.md.

## Where things stand (2026-12-03)

### gpSP core (src/gpsp, own git; local commits only, never pushed)
- `e4284b7` deterministic twin link, dlmopen twin host, pad hook, exports.
- `e348d97` replica session over the network, runtime Link Cable Mode switch, engine
  verification + automatic interpreter retry, ARM64 static JIT section.
- `97a87e8` end reason attributed to the peer ("peer paused") when blocked on its inputs.
- `4fd8dd3` time-bounded lockstep spin (20 µs, clamp ≥ 5 µs) — D12.

### Verified (no hardware; see ESTADO-REAL.md for labels)
- x86_64 interpreter duo (two consoles / four GBAs, loopback): run, menu, reconnect, nopeer PASS.
- ARM64 QEMU static JIT campaign 28/28 (logs/duo-campaign-arm64.log, core e9a0db46…).
- ARM32 QEMU: duo run + reconnect PASS (4–6 copies on dynarec=1); restore PASS drc on/off.
- Benchmarks: logs/bench-core.log (unpaced), bench-paced.log, bench-spin.log (paced CPU
  twin 3.1 % vs solo 1.3 % of one x86 core).

### App (src/app/pixeltether) — Python 3 stdlib + ctypes SDL2
- UI (agent done): 80 tests OK, previews in build/previews (168 PNGs). Install/Manage Cores is
  one menu item (9 items). parse_cores fixed by main session for the real cores.py schema.
- Backend firmware/cores (agent done): tests on fake firmware trees. muOS full adapter;
  ArkOS/dArkOS partial; ROCKNIX/Knulli/AmberELEC/UnofficialOS read-only → msg.firmware_unsupported.
- Packaging: packaging/build_package.py, tools/package.sh → dist/ (pixeltether.zip,
  gameboylink.zip alias per D13, .muxapp, SHA256SUMS). Re-run after all agents finish.
- Network backend (ptctl, linkd, net_*): agent still running; 2 LAN tests failing at last run
  (reported to agent).
- Gambatte Direct Link Auto (src/gambatte): agent still running.

### Integrated (11:06)
All four agents done and integrated. logs/final-check.log: Gambatte 78/78 on x86_64/arm64/armhf,
app UI 80 OK + backend OK, packages rebuilt with gpSP + Gambatte for aarch64 + armhf.
Delivered to C:\IA\gbl\PixelTether-v0.6 (packages, docs, logs, source tarball,
SHA256-MANIFEST.txt verified) via tools/deliver.sh. Not published.

### Next steps
Physical tests (T11–T13 in TASKS.json) — need the user's hardware.

## How to run
- Build: `bash tools/build_gpsp.sh <arm64|x86_64|armhf>`; tests: `bash tools/build_tests.sh`.
- Duo: `bash tools/t_duo_all.sh <arch> <enabled|disabled> [run menu reconnect nopeer]`;
  regression x86+armhf: `tools/t_regress.sh`; ARM64 campaign: `tools/campaign_duo.sh`.
- App tests: `tools/t_app_all.sh`. Benchmarks: `tools/bench_core.sh`, `bench_paced.sh`, `bench_spin.sh`.
- WSL `/tmp` is wiped between invocations: scratch goes to `tmp/` in the work tree.
