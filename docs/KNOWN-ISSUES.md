# PixelTether — Known issues

Up to date with the console app v0.10.27, the N64 / PS1 cores 1.6.4 (PS1 OpenGL: 1.6.3) and PixelTether Room 0.4.30 (2027-01-01).

Evidence labels used in this repository: **local** (x86_64 PC), **QEMU** (ARM user-mode emulation),
**loopback** (two consoles simulated on one machine with real sockets), **fake firmware tree**, **physical**
(a real console). Every version is a pre-release. There are field reports from four consoles (RG353V / dArkOS,
RG34XX-SP / muOS, Miyoo Flip / Knulli, RG35XX-H / muOS), but no item below is confirmed fixed on a physical console unless it says so.

## N64 and PS1, Vulkan and OpenGL (1.6.3)

- **physical**, RG34XX-SP (H700, Mali-G31, muOS): the owner played with all four cores 1.6.3 and reports much better emulation and no input lag. No
  figures. Not tried on an R36S or any other RK3326 console, nor linked on a console.
- OpenGL 1.6.0 could crash the frontend and 1.6.1 was slow on Mali (a PS1 game at about 40 % speed on that console): update to 1.6.3.
- N64 1.6.0 and 1.6.1 could close RetroArch when a game started (seen with OpenGL, under QEMU with muOS's own RetroArch); fixed in 1.6.3.
- A test build's log never appeared on that console's card, and why is not known. 1.6.3 saves it more safely (*Write Logs*), not confirmed on a console.
- The OpenGL cores draw in a context of their own since 1.6.0. If a console shows
  nothing, start the game three times: the core then goes back to the frontend's context. *Write Speed Report* in the core options says which one it used.
- N64 1.6.0 does not link with 1.5.0 or earlier: update both consoles.

## N64 and PS1 on the phone (PixelTether Room 0.4.28)
- **Android emulator only**, whose GPU is the PC's processor: one N64 and one PS1 game started with Vulkan and with OpenGL. No real phone, no speed figures.
- Linking a phone and a console in N64 is untested. It needs Fast on both, as their GPUs differ.
- If a phone's driver ends the app while Vulkan starts, the next game uses OpenGL and says so.
- OpenGL: a GPU without OpenGL ES 3.2 and GL_EXT_buffer_storage drew some N64 objects black (Diddy Kong Racing's palms). Fixed in the phone app and
  in n64gl 1.6.4. On consoles that means Mesa's Panfrost driver (OpenGL ES 3.1), not muOS's Mali driver. Not seen on a console.
- **Wrong colours and a stretched picture from the second N64 or PS1 game on**: fixed in the app 0.4.30. The console cores up to 1.6.4 have the same fault when a frontend opens a second game without ending; not seen on a console. Closing the frontend and opening it again avoids it.
- **The app 0.4.28 and earlier may say it is up to date when it is not**: it reads only the first 30 releases of GitHub's list. Install 0.4.29 by hand once, over the old one.

## Linked play (gpSP 2.3.14, Gambatte 1.4.1, NES / SNES / Neo Geo 1.5.0, N64 / PS1 1.5.0 or later)
- While linked, states, reset, cheats, rewind, fast forward and slow motion are off. muOS's Pickles gives up save states for good after one refusal, so a
  state saved there while linked holds your own game as it was before the link, and loading one does nothing.
- Pickles: its menu or pause for more than 1.5 s ends the link. Run-ahead may stay off after a link until the game is opened again.
- N64 and PS1: R3 is the link button, and L2 is a button of the game, not fast forward.
- PS1 links only between PS1 Vulkan, PS1 OpenGL and the phone app 0.4.27 or later. Its speed while linked on RK3326 and H700 is unknown.
- Kirby 64's level map is black while linked in Fast and Fastest.

## Hardware coverage
- Being tested on RG353V (dArkOS), RG34XX-SP (muOS), Miyoo Flip (Knulli) and RG35XX-H (muOS). Every other device is untested.
  CPU load of four GBAs with the recompiler, battery use and temperature are unknown.
- RetroArch behaviour (menu pause, on-screen messages, throttle-state reporting) follows the libretro API and
  RetroArch source; it has not been observed systematically on a device.
- Firmware paths for muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC and UnofficialOS come from firmware source
  and documentation (see COMPATIBILITY.md and PERMISSIONS-BY-FIRMWARE.md) plus the field reports.

## gpSP link ("Two local GBAs")
- **Divergence between different consoles** ("divergence: gba N frame 60", RG35XX-H ↔ RG353V): fixed in v0.8
  for the causes that could be reproduced (save memory not in the shared state, sound resampler position,
  options not reported by a frontend). Evidence: local and QEMU (aarch64, recompiler on), not yet physical.
  If it still happens, with the core option *PixelTether: Write Logs* on the cores write both GBAs at the failing frame to `<ROM folder>/pixeltether-logs/divergence/`;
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
- **R2** is the link button in every PixelTether core (gpSP/Gambatte 1.2.0+, link cores 1.1.0+; up to gpSP/Gambatte
  1.1.x and link cores 1.0.x it was L2, moved because N64 games use L2 as the Z trigger on these handhelds). It is not
  a GBA button; a user who bound a RetroArch hotkey to R2 gets both the hotkey and the link action. **L2** is fast
  forward while held when there is no link. Mixed versions still link; only the button differs per console. Evidence:
  local test (`pt_duo SCENARIO=l2`); not yet physical.
- While a link is starting (waiting) or active, fast-forward is off and RetroArch's own fast-forward hotkey is blocked;
  it comes back when the link ends. (Up to gpSP/Gambatte 1.1.x, RetroArch fast-forward cancelled the wait.)

## Gambatte
- Direct Link is a real-time TCP link, not lockstep: timing-sensitive games may desync over slow links.
- **R2** (Gambatte 1.2.0+; L2 from v0.8.1 up to gpSP/Gambatte 1.1.x) pauses the game while it waits: the core keeps
  showing the last frame and does not run the emulation until the link is up or R2 cancels. **L2** fast-forwards while
  held when there is no link; while starting or linked, fast-forward is off and RetroArch's own fast-forward hotkey is
  blocked. Evidence: local harness (`gb_duo` scenario `l2`; QEMU for up to 1.1.x), not physical.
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
- Rooms (v0.8.2): the room asks NetworkManager for 2.4 GHz channel 6; when NetworkManager refuses (for example the
  radio is already tied to another channel by the home Wi-Fi), it retries once without a fixed channel. The room flow,
  the consent question and the timeouts are tested with fakes only; timings were measured only on virtual radios
  (mac80211_hwsim in two network namespaces), never on a console.
- A console that cannot run an access point (join-only) can only search rooms: the other console must create the room.
- Wi-Fi band (v0.8.2): whether 5 GHz is offered comes from a read-only check of `iw list` and `iw reg get` (5 GHz
  frequencies and AP mode listed, a real country, one of channels 36-48 without no-IR / radar / passive / DFS). It was
  tested with captured-style fixtures only; whether a given handheld's driver really starts a 5 GHz access point is
  unknown until someone tries (the room then falls back to 2.4 GHz and says so). v0.8.3: the world domain 00 no longer
  greys the option out. Before a 5 GHz room the app sets the country learned from the user's network or advertised by
  the access points nearby (`iw reg set`, journaled, put back at teardown and after a crash) and checks the hosting
  radio only (two-radio consoles such as the RG35XX-H). Not verified on a console: kernels before 4.15 need crda / a
  regulatory database for `iw reg set` to take effect, and Realtek out-of-tree drivers may keep their own channel
  limits; then the room opens on 2.4 GHz with *"Your Wi-Fi did not accept the Wi-Fi country"*. ConnMan and iwd cannot choose the band: the room opens on
  whatever band they use and the screen says the band could not be chosen. Some radios only receive 2.4 GHz; such a
  console never sees a 5 GHz room, and it cannot know that one exists (the hint only appears after 15 s without rooms).
- Connection mode (v0.8.2): Optimized no longer turns Wi-Fi power saving off; only Turbo does. Whether power saving
  hurts the link on a given console is not measured yet; if the game stutters over Wi-Fi, try Turbo and tell us.
- Both consoles should run v0.8.2. Older versions do not send their name while pairing, so a room joined by one asks
  *"Another console wants to link"*; older versions have no rooms (they use the v0.8.1 automatic search).

## In-app updater
- Tested with a fake GitHub API and fake downloads only (local); never run against the real release on a console.
- The packages are not signed: the updater checks size, SHA-256 (when the GitHub API reports one), zip integrity,
  layout and version, which proves the file arrived intact from the project's releases, not who built it.
- Consoles without a certificate store for Python fall back to curl or GNU wget; BusyBox wget is never used
  (it does not verify certificates), so such a console shows "cannot make a secure connection" and changes nothing.
- The app folder must be writable and on one filesystem with its parent (staging and `.bak` live next to it).
- Core-only updates (v0.8.2) were tested with a fake release list and fake core zips only (local): every combination,
  a simulated later core release and a new `snes` test core on simulated muOS / ArkOS / Knulli trees. No core release
  exists yet on GitHub; the first real one will be the first real test.
- The GitHub release list is read 100 per page, at most 5 pages (500 releases); app releases are told apart from core
  releases by the tag (`v*` vs `<id>-vX.Y.Z`), never by "latest".

## Core installer
- Read-only system partitions (Knulli and ROCKNIX squashfs, some stock firmwares) cannot have their cores replaced;
  PixelTether never remounts. It installs its own named core instead, where the firmware allows it.
- After a firmware update replaces a core, "Restore system cores" refuses to overwrite the new file.
- Duplicate cores from older versions (v0.8.2 cleanup): the causes were reproduced in a simulated muOS tree with the
  real released v0.7 / v0.8.0 / v0.8.1 backends, not on a console; what a given firmware's core picker counted is
  unconfirmed. The cleanup removes only files proven to be ours (our file name plus the PixelTether marker inside,
  or the SHA-256 of a version we installed or shipped); a file with our name but without that proof is never removed
  and is listed in *Diagnostics* as not ours. Read-only folders are listed, not cleaned.
- v0.6 leftovers could not be reproduced (its installer needs another package layout); the cleanup treats them by
  file name and marker like the others.

## Packaging
- PortMaster `port.json` has not been validated with the official PortMaster tooling.
- Wi-Fi section (v0.8.3): scanning, joining and forgetting networks were tested with fixture outputs of nmcli,
  connmanctl, iwctl and wpa_supplicant only, never on a console. NetworkManager saves the password through a 0600
  passwd-file given to `nmcli connection up` (assumed to be stored like any agent-provided secret); ConnMan through a
  0600 provisioning file (`pixeltether-wifi-<hex>.config`, kept as the saved network); iwd through its own 0600 `.psk`
  profile; plain wpa_supplicant (muOS) through the control socket, saved with SAVE_CONFIG only when its configuration
  allows it (`update_config=1`), and a one-shot `udhcpc` / `dhcpcd` lease when nothing else asks for an address.
  Enterprise (802.1X) and WEP networks are not supported here: use the system's Wi-Fi settings.
