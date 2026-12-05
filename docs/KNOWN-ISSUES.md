# PixelTether v0.8.1 — Known issues

Evidence labels used in this repository: **local** (x86_64 PC), **QEMU** (ARM user-mode emulation),
**loopback** (two consoles simulated on one machine with real sockets), **fake firmware tree**, **physical**
(a real console). v0.8.1 is a pre-release: field reports from three consoles (RG353V / dArkOS,
Miyoo Flip / Knulli, RG35XX-H / muOS) are coming in (all with v0.8.0), but no item below is confirmed fixed on a
physical console unless it says so. Nothing new in v0.8.1 has run on a physical console yet.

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
- L2 is the link button (v0.8.1). It is not a GBA button; a user who bound a RetroArch hotkey to L2 gets both the
  hotkey and the link action. R2 is never touched by the core (local test: `pt_duo SCENARIO=l2`; not yet physical).
- While L2 waits for the other console, RetroArch fast-forward cancels the wait (the existing rule: game-altering
  functions end the link first).

## Gambatte
- Direct Link is a real-time TCP link, not lockstep: timing-sensitive games may desync over slow links.
- L2 (v0.8.1) pauses the game while it waits: the core keeps showing the last frame and does not run the emulation
  until the link is up or L2 cancels. Evidence: local and QEMU harness (`gb_duo` scenario `l2`), not physical.
- The identity exchange (TCP 56401 next to the serial link) needs that port to be reachable between the consoles.
  If it is blocked, the link still works and the log says the other console's identity was not received.
- The utun relay carries the identity port: in the PC relay test (`tools/t_utun.sh`, scenario `relay`) both consoles
  received the other's identity; in the `relay_manual` scenario one side logged "identity of the other console not
  received" (the link itself passed). Local only.

## Risky cable ports (R36S family, RK3326 legacy ports)
- The port type comes from read-only facts (Type-C class, bound TCPC drivers, enabled device-tree nodes, OTG
  controller, ID-pin extcon). A board with a USB-C controller whose driver is not bound and whose device-tree node is
  missing is reported as *legacy*; a board with no readable facts is *unknown* (no badge unless its device-tree name is
  an R36S). Checked with simulated sysfs / device trees only.
- The RK3326 family names come from device-tree compatibles and models; a clone that runs an image built for another
  board shows that board's family.

## Cable / USB
- Port power control (OTG regulators, role switches) is the riskiest part. The app refuses to give power where it
  cannot read incoming power (R36S family) and warns and goes back to receiving if both ports give power.
- muOS Device Link on non-muOS firmwares (clean-room implementation) is in testing: TUN / FunctionFS / usbfs
  behaviour differs between kernels, and which side muOS picks as host is up to muOS.
- The cable-only mode between two muOS consoles uses a key derived from the link addresses: it protects integrity,
  it is not a secret.
- Reports from other projects describe H700 freezes after repeated USB gadget create/destroy cycles. PixelTether
  creates the gadget once and keeps it; unverified on H700.

- One cable direction can keep dropping (field, v0.8.0: RG353V OTG giving power into an RG35XX-H DC port; the
  opposite direction was stable). Suspected, not measured: the receiving console charges from VBUS and the OTG 5 V
  browns out or hits its current limit. The app cannot limit the charge current (it never writes charger,
  regulator or GPIO files); it detects the pattern and tells the user to swap the direction.
- Two RK3326 consoles with legacy-wired ports connected port to port may both push 5 V; the app warns (badge, popup,
  Cable screen) but cannot stop someone from plugging the cable. Not reproduced on hardware on purpose.
- R36S (and other OTG ports without role detection on a DWC2 controller): only the host role is supported, behind a
  confirmation; the gadget role is never forced (switching a DWC2 to peripheral on the fly can time out). R36S
  detection uses device-tree names; a clone running an image made for another board (e.g. an RG351MP device tree)
  is not recognised. Untested on R36S hardware.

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
