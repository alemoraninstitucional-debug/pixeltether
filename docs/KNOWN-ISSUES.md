# PixelTether v0.7 — Known issues

Evidence labels: local (x86_64 PC), QEMU (ARM user-mode emulation), loopback, fake firmware tree,
firmware, physical. **No item below has been checked on a physical console.**

## Not tested on hardware
- No physical device has run v0.7: RG34XX SP (H700), RK3326 and RK3566 devices, Miyoo, Trimui and
  other handhelds are all **untested**. CPU load of four GBAs on DRC, battery and temperature are unknown.
- Wi-Fi Direct, SoftAP and USB gadget were tested only against fake `wpa_cli`/`ip`/configfs backends.
- Firmware paths (muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC, UnofficialOS) come from
  documentation and source, not from devices.
- RetroArch behaviour (menu pause, on-screen messages, throttle-state reporting) is inferred from the
  libretro API and RetroArch source, not observed on a device.

## Cable Link (gpSP)
- **Intermittent stall under QEMU arm64:** in one 100-cycle campaign, console B stopped processing
  frames at cycle 83 (1 of about 383 reconnects). Not reproduced in 300 later reconnects. The harness now
  prints frame counters and B's last message when a reconnect fails. Unknown whether it can happen on
  hardware.
- **Single-process harness on glibc < 2.34:** running both consoles in one process (four core copies)
  crashes under QEMU with the glibc 2.28 sysroot (threads created from a second `dlmopen` namespace).
  Real use is one console per process, which the harness tests with `PROC=1`. Harness-only.
- **ARM RSS under QEMU grows ~190 KiB per cycle:** this is QEMU's own translator memory. Guest-only
  measurement over 100 cycles is flat on armhf and arm64 (see BENCHMARK-MEMORY.md). To be confirmed on
  a device.
- The 400 ms quick-menu rule relies on RetroArch pausing the core while its menu is open. A frontend
  that keeps running the core with the menu open will not end the link (B3).
- The mmap JIT cache on ARM64 is replaced by a static `.jit` section because QEMU cannot place a
  second JIT near the second copy; the mmap path on real kernels is unverified (B2).
- Mixed ARM32/ARM64 pairs: the protocol and state hashes are architecture-independent by design, but a
  mixed pair has only been run as x86_64 ↔ QEMU, not on two different devices.

## Gambatte
- Direct Link is a real-time TCP link, not lockstep: timing-sensitive games may desync over slow links.

## Core installer
- Read-only system partitions (Knulli and ROCKNIX squashfs, some stock firmwares) cannot have their
  cores replaced; PixelTether never remounts. It falls back to its own named core plus default-core
  adapters, where the firmware allows them.
- Named installs (not the replace-in-place mode) still follow the strict "same partition as the app"
  rule from the spec.
- After a firmware update replaces a core, "Restore system cores" refuses to overwrite the new file
  without telling the user.

## USB gadget
- Reports from other projects describe H700 freezes after repeated USB gadget create/destroy cycles.
  PixelTether creates the gadget once and keeps it; unverified on H700 (B4).

## Packaging
- Screenshots in the muxapp are generated placeholders unless `build/previews` exists.
- PortMaster `port.json` has not been validated with the official PortMaster tooling.
