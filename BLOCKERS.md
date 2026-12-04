# BLOCKERS / RISKS

B1 — No physical hardware in this environment (RG34XX SP / H700, RK3326, RK3566). Everything is
compiled + tested locally / under QEMU user-mode. Performance of four GBAs on two A53 consoles
(two GBAs per console, both on the recompiler) is NOT measured. Needs a physical run.

B2 — QEMU user-mode cannot place an mmap'd JIT cache near a second copy of the core (host
mappings occupy the range). Worked around with the static `.jit` section (D7). On real kernels the
mmap path is expected to work but is unverified.

B3 — RetroArch exposes no "menu open" status to cores. Current detection: frontend stops calling
retro_run for > 400 ms (works for RetroArch's menu because it pauses the core). Adapter via
stdin GET_STATUS (PAUSED/PLAYING) is planned; neither is verified on firmware.

B4 — Reported H700 freezes after repeated USB-C gadget sessions (NextUI netplay cable reports):
the gadget must be created once and kept. Unverified here.

B5 — Firmware-specific paths (muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC, UnofficialOS)
can only be checked against documentation/source, not on devices.
