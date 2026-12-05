# PixelTether v0.8 — Known issues

Evidence labels used in this repository: **local** (x86_64 PC), **QEMU** (ARM user-mode emulation),
**loopback** (two consoles simulated on one machine with real sockets), **fake firmware tree**, **physical**
(a real console). v0.8 is a pre-release: field reports from three consoles (RG353V / dArkOS,
Miyoo Flip / Knulli, RG35XX-H / muOS) are coming in, but no item below is confirmed fixed on a physical
console unless it says so.

## Hardware coverage
- Being tested on RG353V (dArkOS), Miyoo Flip (Knulli) and RG35XX-H (muOS). Every other device is untested.
  CPU load of four GBAs with the recompiler, battery use and temperature are unknown.
- RetroArch behaviour (menu pause, on-screen messages, throttle-state reporting) follows the libretro API and
  RetroArch source; it has not been observed systematically on a device.
- Firmware paths for muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC and UnofficialOS come from firmware source
  and documentation (see COMPATIBILITY.md and PERMISSIONS-BY-FIRMWARE.md) plus the field reports.

## gpSP link ("Two local GBAs")
- **Divergence between different consoles** ("divergence: gba N frame 60", RG35XX-H ↔ RG353V): fixed in v0.8
  for the causes that could be reproduced (save memory not in the shared state, sound resampler position,
  options not reported by a frontend). Evidence: local and QEMU (aarch64, recompiler on), not yet physical.
  If it still happens, the cores write both GBAs at the failing frame to `<ROM folder>/pixeltether-logs/divergence/`;
  please send that folder and `core-gpsp.log` from both consoles (`tools/pt_divdiff.py` compares them).
- The RTC is pinned to a deterministic clock during a session; the test ROM does not read the RTC, so games
  with a cartridge clock were checked by code review only.
- **Intermittent stall under QEMU arm64:** in one 100-cycle campaign console B stopped at cycle 83 (1 of about
  383 reconnects); not reproduced in 300 later reconnects. Unknown on hardware.
- Running both consoles in **one process** crashes under QEMU with the glibc 2.28 sysroot (threads created from
  a second `dlmopen` namespace). Real use is one console per process, which the tests cover with `PROC=1`.
- ARM RSS under QEMU grows about 190 KiB per cycle; this is QEMU's translator. Guest-only memory is flat over 100
  cycles (BENCHMARK-MEMORY.md).
- The 400 ms quick-menu rule relies on RetroArch pausing the core while its menu is open. A frontend that keeps
  running the core with the menu open does not end the link.
- On ARM64 the recompiler cache of the hidden copy lives in a static `.jit` section, because QEMU cannot place a
  second mapped cache near the second copy; the mmap path on real kernels is unverified.
- Mixed ARM32 / ARM64 pairs: the protocol and state hashes are architecture-independent by design, but a mixed pair
  has only been run as x86_64 ↔ QEMU.
- R2 is reserved for the link in the PixelTether gpSP core. The GBA has no R2 button, so games are not affected,
  but the core's fast-forward on R2 is gone.

## Gambatte
- Direct Link is a real-time TCP link, not lockstep: timing-sensitive games may desync over slow links.
- No R2 shortcut (Gambatte has no wait/pause link model).

## Cable / USB
- Port power control (OTG regulators, role switches) is the riskiest part. The app refuses to give power where it
  cannot read incoming power (R36S family) and warns and goes back to receiving if both ports give power.
- muOS Device Link on non-muOS firmwares (clean-room implementation) is in testing: TUN / FunctionFS / usbfs
  behaviour differs between kernels, and which side muOS picks as host is up to muOS.
- The cable-only mode between two muOS consoles uses a key derived from the link addresses: it protects integrity,
  it is not a secret.
- Reports from other projects describe H700 freezes after repeated USB gadget create/destroy cycles. PixelTether
  creates the gadget once and keeps it; unverified on H700.

## Wi-Fi
- "Fake Wi-Fi Direct" (one console starts an access point, the other joins) depends on the firmware's network tools
  (nmcli, connman, iwd or hostapd); radios without an AP + station combination use the station interface directly.

## In-app updater
- Tested with a fake GitHub API and fake downloads only (local); never run against the real release on a console.
- The packages are not signed: the updater checks size, SHA-256 (when the GitHub API reports one), zip integrity,
  layout and version, which proves the file arrived intact from the project's releases, not who built it.
- Consoles without a certificate store for Python fall back to curl or GNU wget; BusyBox wget is never used
  (it does not verify certificates), so such a console shows "cannot make a secure connection" and changes nothing.
- The app folder must be writable and on one filesystem with its parent (staging and `.bak` live next to it).

## Core installer
- Read-only system partitions (Knulli and ROCKNIX squashfs, some stock firmwares) cannot have their cores replaced;
  PixelTether never remounts. It installs its own named core instead, where the firmware allows it.
- After a firmware update replaces a core, "Restore system cores" refuses to overwrite the new file.

## Packaging
- PortMaster `port.json` has not been validated with the official PortMaster tooling.
