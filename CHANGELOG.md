# Changelog

## v0.8.1 — 2026-12-05 (pre-release, AI-generated, being tested on real consoles)

Fix release from the first field reports. Field result (physical, v0.8.0): gpSP link play worked between an RG353V
(dArkOS, utun) and an RG35XX-H (stock muOS Device Link, PixelTether core), ~4 and ~2 minute sessions, no divergence,
v0.8.0's R2 link button working. Everything below was checked locally (PC, fakes) and under QEMU, not yet on hardware.

### Link button: L2 in both cores, R2 left to RetroArch
- **gpSP:** the v0.8.0 R2 link hotkey is removed. The core no longer intercepts or swallows R2: R2 reaches the
  frontend and the game unchanged, and the upstream fast-forward override on R2 is back. **L2** is the link button
  (input descriptor *Link: start / cancel / end*): idle → sets *Two local GBAs* if needed, starts and waits; waiting →
  cancel; linked → ends the link on both consoles. All on-screen texts say L2 (EN/ES). `pt_duo SCENARIO=l2` checks the
  descriptors, that R2 toggles fast-forward with no link, that L2 never does, and that no message mentions R2.
- **Gambatte:** the same L2 button (new): sets *Direct Link Auto* through the core option if needed and pauses the
  game while waiting (*Waiting for the other console... Press L2 on the other console too. L2 = cancel.*), L2 again
  cancels (*Link cancelled.*), L2 while linked ends the link; the previous link mode comes back. R2 is not touched.

### Gambatte link diagnostics
- Every close is logged with its reason (`closed: <why>; bad_frames, bad_bytes, tx/rx, up X s, transfers,
  unanswered, bytes`): L2, the other console closing, frontend functions, fast-forward / rewinding / slow motion,
  link mode switched off, content unloaded, frontend not running the game > 400 ms, timeout (more than 8 transfers
  unanswered), send errors, bad frames / invalid data.
- A stats line every 30 s while linked; the link options (`gb_hwmode`, `gb_bootloader`, `gb_link_mode`) at start.
- Identity exchange on a small authenticated side channel (TCP 56401, HMAC-SHA256 with the session key, 6 s
  deadline): both logs show the other console's core, game name, size and SHA-256, *same game on both consoles* or a
  WARNING, and the screen shows *The other console is running a different game: <name>* (EN/ES). The serial link
  protocol is unchanged: a v0.8.0 Gambatte core still links and the log says its identity was not received
  (`tools/t_mixver_gambatte.sh`: both directions, x86_64 local and aarch64 under QEMU against the released v0.8.0
  cores). The port is in `contract.PORT_TABLE`, the utun relay and docs/PROTOCOL.md.
- Field note (v0.8.0): a Gambatte link that closed after about 10 s was closed on purpose by the tester; code review
  found no 10 s timeout in the core (the limits are 400 ms frontend stall, 250 ms reply, 20 s connect window, 3 s
  handshake; the utun `STATS_PERIOD` of 10 s only writes a stats line).

### Risky cable ports (R36S family and RK3326 legacy ports)
- `board.legacy_port()` reads only facts (Type-C class, bound TCPC drivers such as fusb302 / husb311, enabled
  `usb-c-connector` / TCPC device-tree nodes, the OTG controller, ID-pin extcon) and reports the port as `usb-c`,
  `legacy` or `unknown`; `rk3326_legacy()` names the family (R36S family, Anbernic RG351, ODROID-GO Advance / Super,
  Powkiddy RGB10 / RGB20 / RK2020, K36, MagicX XU10, other RK3326 handhelds). New `ptctl board` command.
- Host-only OTG handling is never applied to a port that has USB-C negotiation.
- USB diagnostics: a *Port type* row (*USB-C with negotiation* / *legacy wiring (no CC controller)*) and a "port
  type (read-only facts)" section in the saved report.
- RK3326 legacy-port warning (EN/ES) on the Cable screen and before the cable starts: two such consoles port to port
  may possibly damage the ports; use Wi-Fi, or give power toward a console with a proper DC / USB-C input.
- Main menu: a yellow pixel-art caution badge on the Cable tile, only on these consoles.
- The cable warnings (R36S, RK3326 and the OTG ↔ OTG warning on every console) open as a popup with a scared
  Pixelthe on the left (new buddy face: wide eyes, "o" mouth, sweat drop, slight shiver; animated only while the
  popup is open) and the whole text on the right; Pixelthe shrinks, then stacks above the text on small screens.
  A = continue, B = back. Shorter popup texts so nothing is cut at 320x240.

### Pixelthe, the mascot
- The bouncing purple handheld of the updater is now **Pixelthe**. It says hello on the *Connection status* screen
  while nothing is linked (drawn only while that screen is visible) and keeps its update-screen role.
- `tools/render_gifs.py` (standard library only) draws the README pictures with the app's `ui/buddy.py` /
  `ui/art.py`: the Pixelthe logo (PNG 176 px and 512 px, small GIF), bouncing and scared Pixelthe, two cable GIFs
  (OTG → DC, OTG adapter + USB-A to USB-C) and the L2 in-game GIF; every file is under 300 KB (`--verify` decodes
  them again). New app previews in `docs/screenshots/v081/` (badge, popups EN/ES at 640x480 and 320x240).

### Cable
- Drop pattern on the host side: the peer enumerates and vanishes within 10 s, 3 times in 60 s (seen with the RG353V
  OTG port giving power into the RG35XX-H DC port; the other direction was stable). The Cable screen shows *"The
  cable keeps dropping. Try it the other way round..."* and the log records a power-drop suspicion. The cause is a
  hypothesis (the receiving console charging from VBUS may brown out / current-limit the OTG 5 V); charger,
  regulator and GPIO files are never written. The hint clears after a link holds for 60 s.
- Side-flip debounce: after "usb link gone" while host, wait ~5 s for the peer to re-enumerate before tearing down
  and presenting our gadget (and 5 instead of 3 no-host polls right after such a loss).
- Log spam: "usb otg: extcon ignored for the ID pin" is logged once per session and again only when it changes
  (`ptlog.log_changed`); the other per-poll lines were already change-only.
- Host-only OTG ports (Rockchip phy `otg_mode`, DWC2 controller, no usb_role / typec / ID-pin extcon, e.g. RK3326
  R36S): never the gadget role (otg / receive / device refused with `msg.usb_host_only`; power-off and the
  both-powered guard write the neutral `otg` instead of `peripheral`); the host role only through the confirmed
  "this console gives power" flow (transmit), journaled and restored; when neither VBUS comes up nor a device
  enumerates within 10 s the role is restored with `msg.usb_host_no_power`. Untested on R36S hardware.
- R36S family detection from the device tree (RK3326 + an R3x name: R33S/R35S/R36S/R36H/R36 Max..., or the only
  RK3326 dtb in /boot; never RG351*, ODROID-GO, RGB10): one warning before the cable starts (it must give power;
  R36S to R36S by cable is impossible; the OTG port holds the cable or the Wi-Fi adapter) and a Wi-Fi line (a USB
  adapter is the only way to link two R36S). New status field `usb_hint`, caps `board` and `usb_roles.host_only`.

### gpSP
- The session identity log carries the app version: `build=gpsp-pt0.8.1 compat=gpsp-pt0.7/state<N>`; HELLO has an
  informational `version=`. The compatibility label compared between the consoles (`gpsp-pt0.7/state<N>`) is
  unchanged on purpose, so 0.8.0 and 0.8.1 cores link (tools/t_mixver.sh: x86_64 local, aarch64 under QEMU with the
  released 0.8.0 core). `src/gpsp/libretro/pt_version.h` must match the package VERSION (build_package checks it).

### Docs and packaging
- README (EN/ES): Pixelthe logo and introduction, a table of contents, the "⚠️ WARNING: R36S USERS" section near the
  top, an install guide per firmware (paths from `backend/firmware.py`; untested where there is no field report),
  the RK3326 family warning, L2 everywhere, Gambatte identity / close-reason logs, cable and L2 GIFs; "if the cable
  keeps dropping, swap the direction"; R36S warning block and table; Wi-Fi note.
- KNOWN-ISSUES, ARCHITECTURE, BUILD, COMPATIBILITY, MANUAL, PROTOCOL, PortMaster README / port.json and
  `src/gambatte/PIXELTETHER.md` updated to v0.8.1 (no R2 hotkey left).
- Version 0.8.1 everywhere (package VERSION, APP_VERSION, core info files, Gambatte `PT_GB_APP_VERSION`); release
  assets named v0.8.1.

## v0.8.0 "Cable, Permissions & muOS Device Link" — 2026-12-04 (pre-release, AI-generated, being tested on real consoles)

Honest status: everything below was built and checked on PC, under QEMU emulation and with simulated firmware.
No real console has run it yet, so please treat it as a pre-release and tell us what you see.

### In-app updater
- *Status & diagnostics > Check for update* (also on the Connection status screen), plus a quiet check of about
  5 s at every start when the console already has internet (never changes the network; silent when up to date,
  offline or on error; offers a version once per launch). Uses the GitHub releases list (pre-releases included)
  and compares semantic versions; the build id (`BUILD-ID`) is only a diagnostic line.
- Downloads `pixeltether.zip` (PortMaster) or the `.muxapp` (muOS, installed into the app's own folder, never
  through the muOS installer), checks size, SHA-256 (from the API when given), zip CRC, layout, no unsafe paths and
  the package's own version, keeps `conf/` and the logs, keeps the previous version in `.bak/`, swaps with
  rollback, and restarts through the launchers (exit code 77, relaunched once). New cores are offered after the
  restart, never installed silently. HTTPS with certificate checks only (python ssl, else curl / GNU wget).
- A small pixel-art console bounces (squash and stretch, shadow, sparkles) above the offer, works during the
  download with a progress bar and does a high happy jump before *Restarting...*.
- Versioning: the app now reports its full version (`0.8.0`) in the Connection status screen and the log header.
  From now on every publish is a new version (0.8.1, 0.8.2... for fixes); releases are no longer replaced.

### gpSP link: divergence fix, R2 shortcut, logs next to the game
- Fixed "divergence: gba N frame 60" (field report: RG35XX-H on muOS ↔ RG353V on dArkOS). Reproduced on PC and
  under QEMU (aarch64, recompiler on) by making the two consoles differ one factor at a time (not yet confirmed on the two real consoles). Causes found:
  - the cartridge save memory (.srm / EEPROM / Flash) was not part of the state sent at session start, so the hidden
    copy of the other GBA ran with a blank save: any game with a save diverged at the first check, even with the same
    .srm on both consoles;
  - the sound resampler's fractional position was not part of the state, so a different sound rate on each console
    (32768 vs 65536 Hz) diverged;
  - an option a frontend does not report fell back to the local value in the hidden copy; each console now announces
    the values its GBA really runs with.
  Different BIOS (official vs built-in), frameskip, color correction / frame mixing, sprite limit, turbo, boot mode and
  the RTC system clock did **not** reproduce it; the RTC is pinned to a deterministic clock during a session anyway.
- Link start over slow cable paths (USB relay, userspace TCP/IP): both consoles send their GBA state at the same
  time; a console now keeps reading while it sends, so the two transfers can no longer wait for each other until
  the 30 s setup limit (local test with 5 % loss and reordering: 6 of 6 starts, before 3 of 5).
- First-divergence dump: on a divergence both consoles write both GBAs at the failing frame and at the previous check
  to `<ROM folder>/pixeltether-logs/divergence/`; `tools/pt_divdiff.py` compares two consoles' dumps per state section.
- **R2** is the link button in the gpSP core (never game input; no longer fast-forward): R2 while idle starts the link
  connection (sets *Two local GBAs* if needed) and waits; R2 while waiting cancels; R2 while linked ends the link
  cleanly on both consoles. The waiting message says "R2 = cancel". Not in Gambatte (no wait/pause model there).
- Core logs next to the game: `<ROM folder>/pixeltether-logs/core-gpsp.log` and `core-gambatte.log`, truncated at
  game load and capped at about 512 KB, with the session identity (build, recompiler, BIOS and game checksums, options
  of both consoles, save memory size and checksum). The `/tmp/pixeltether` copy stays; a read-only ROM folder is
  skipped silently. Nothing else is ever written there and games are never modified.

### Permissions
- Elevation now works like the firmware's own Wi-Fi app: as root when already root, otherwise PortMaster's `$ESUDO`, otherwise `sudo -n`.
- exFAT/vfat integrity fix for the "no permission" report on the RG353V / dArkOS (those filesystems have no Unix permissions, so the checks no longer trip on them).

### Wi-Fi
- Simpler pairing: opening Wi-Fi searches and announces by itself (random scan / access-point windows, no
  "search" vs "wait"); "Found: <name>"; picking one asks the other console "<name> wants to link. Accept?"
  (the request travels in the access point's SSID); Yes links with automatic pairing, No sends an
  authenticated reject ("<name> declined"); 60 s without answer, "<name> did not answer"; both asking each
  other: the lower id joins. Manual search / wait under Advanced. Not real Wi-Fi P2P.
- Leaving the Cable / Wi-Fi screen with B, or quitting with Start+Select, ends an attempt at once (no lingering
  "in progress"); an established link asks "Disconnect the active link?" first.
- Wi-Fi restore = exactly the launch state: `ptctl wifi baseline` at app start (radio, network, the user's
  tethering); leaving restores it on ConnMan / NetworkManager / iwd / wpa_supplicant. Status & diagnostics has
  "Wi-Fi: on/off" and "Tethering / hotspot: on/off"; a change there becomes the new baseline (logged).
- "Fake Wi-Fi Direct": when the console has no P2P support, one console starts an access point and the other joins it,
  using nmcli, connman, iwd or hostapd, whichever the firmware has.
- Fixed addresses 192.168.77.1 and 192.168.77.2.
- Your own Wi-Fi connection is restored afterwards.
- Radios without an AP+station combination (Miyoo Flip rtl8733bu) skip the virtual interface and use the station
  interface directly; a real second Wi-Fi interface on another radio (RG35XX-H rtl8821cs wlan1) hosts the access
  point while wlan0 keeps its network. Never 5 GHz with the world regulatory domain (country 00) or no-IR channels.

### Cores
- Updating replaces an older PixelTether core in place (stock backups stay the true originals); stale copies in
  the Knulli tmpfs overlay are refreshed even while RetroArch holds them open.

### Diagnostics
- Report fixes from the field: version numbers are no longer taken for IP addresses, IPv6 addresses are removed
  whole, board names and config file paths are kept, terminal escape codes are removed, quieter kernel section,
  cores marked pixeltether=yes / yes (older build) / no, and the shell fallback says why it ran and includes the
  app logs.

### Cable / USB
- Recommended cable: **OTG adapter on one console plus a USB-A to C data cable to the other**. It is now the first
  option; nobody is asked who has the adapter: each console detects its role (ID pin: usb_role, extcon, typec, or
  the other console appearing on the bus) and the screen shows "This console is powering the cable" / "This console
  is receiving". The port role is never forced while the controller is in OTG/auto mode (RK3566 fallback logged).
- The device side offers both transports in one USB configuration (Device Link ff/4d/4c + PixelTether relay
  ff/4d/52); the host logs every 1d6b:0110 device with its interfaces and the transport it chose and why.
- "Cable connected, negotiating..." as soon as the host configures the gadget; choosing the same option again or
  re-entering the screen keeps a running session; a hint after 15 s with no USB contact.
- Cores find the link through linkd's socket (`link.sock`, SO_PEERCRED: root or the player) with the files as
  fallback; a core running as root accepts the player's session file; precise EN/ES "no link" reasons (service
  not running / not linked / link lost / session not readable) and always-on `core-gpsp.log` / `core-gambatte.log`
  (included, redacted, in Diagnostics). Fixes "No link yet" on dArkOS (app as root through sudo, RetroArch as ark).
- One cable option, **USB cable**: no role questions. The screen shows "Waiting for the other console…", the
  port rule (DC of one console ↔ OTG of the other; an OTG adapter with a USB-A → USB-C cable also works) and then
  this console's detected role ("Giving power" / "Receiving power"). A plain USB-C cable from one console's OTG port
  to the other's DC/charging port is enough on two-port consoles; an OTG adapter is only needed when both consoles
  have a single port. Port table in the README (RG353V, RG35XX-H, TrimUI Brick / Smart Pro, R36S, single-port).
- Manual give / receive power only under *Advanced (diagnostics)*; the one-time notice is gone.
- B on the Cable / Wi-Fi screen and Start+Select tear the link or attempt down at once, linked or not (no question).
- Stock muOS Device Link peer (PixelTether not running there) recognised from its beacons: linked without the
  pairing screen ("Linked with muOS (Device Link)"), with the address-derived key the muOS side's cores use; a
  PixelTether peer on muOS still pairs normally. Every decision and the record counters are logged.
- Built-in USB devices on a host-only controller (the Flip's USB Wi-Fi) never count as the other console, also in
  the attach detection.
- Live OTG power indicator and a "Turn off port power" action.
- Both-powered guard: if both ports give power the app warns and goes back to receiving.
- Transmit is refused when incoming power cannot be read (R36S family).
- Hot-plug relink: unplug and plug again and the link comes back.
- OTG adapter option.
- Link-local addresses 169.254.N.1 / .2, the same scheme as muOS.

### muOS Device Link compatibility
- On muOS the app uses muOS's native Device Link.
- On other firmwares, an independent clean-room implementation of the Device Link USB protocol (in testing).
  It needs TUN plus FunctionFS (to receive) or usbfs (to give power).
- The gpSP and Gambatte cores read the muOS link status (or the `usblink` interface) and link with no PixelTether session,
  so two muOS consoles only need the cable plus the cores.
- This cable-only mode uses a key derived from the link addresses: it protects integrity only, it is not a secret.

### Cores
- Install updates an older PixelTether build found at our own core name (it was refused as "foreign");
  "Replace stock cores" asks once for every folder outside the app partition instead of once per file.
- Installed per firmware: overlay firmwares, the muOS manifest, and the Knulli boot overlay via `custom.sh`.
- The default core is assigned automatically only when the stock core could not be replaced; "Set default cores" is gone from the menu.

### App
- New grid main menu: Wi-Fi, Cable, AP & LAN, Status & diagnostics, Cores, Exit, with animated icons.
- Bigger connection scenes at 640x480 and up.
- The Y button toggles the language.
- Random fun console names ("Your console is called blue123") and a "New console name" action.
- Controls follow PortMaster's SDL mapping with no first-run question; calibration is optional.
- Menu lock audit.
- Real logging to `pixeltether.log`.

### Known limits / needs testers
- Being tested on real consoles (RG353V, Miyoo Flip, RG35XX-H). Cable power control (OTG regulators, role switches) is the riskiest part.
- muOS Device Link on non-muOS firmwares is still in testing: TUN/FunctionFS/usbfs behaviour varies between kernels,
  and which side muOS picks as host is up to muOS.
- Some consoles cannot read incoming USB power or switch roles; the app refuses to give power there.
- Testers wanted: R36S OTG power (see the release notes), RG353V/dArkOS permissions, Knulli boot overlay, muOS ↔ muOS cable-only link.

### Field fixes (first real-hardware report, Miyoo Flip / Knulli)
- USB: mounts configfs when the firmware has not (cause of "gadget mode unavailable"); generic OTG port,
  VBUS-regulator and incoming-power detection for every console (usb_role, Rockchip otg_mode, musb, dwc3).
- A leftover, never-connected session no longer blocks Wi-Fi/Cable ("connection already active").
- USB relay transport (pure userspace: functionfs device side, usbfs host side, loopback tunnel for the cores)
  for kernels without ECM/NCM/RNDIS or TUN (RG353V dArkOS). Device order: mulink (TAP) -> ECM/NCM -> relay.
- Allwinner sunxi (RG35XX-H/H700) role control and AXP drivevbus/power-in detection (read-only regulators).
- Wi-Fi: radio on + leave current network on entry (journaled, restored); AP verified before use; join-only mode with
  msg.wifi_ap_unsupported; tool errors printed with exit 0 now fail.
- USB diag: report saved into the app folder; muOS native verdict; functionfs detected without /proc/filesystems.
- Tools > "Diagnostics" (was "USB diagnostics"): USB checklist + Wi-Fi verdict + "Save full report" to
  pixeltether-diag.txt: a read-only, anonymised system report (`ptctl diag full`; standalone
  "PixelTether Diagnostics.sh" with the same sections replaces "PixelTether USB Diag.sh").
- Cable falls back to plain USB networking if the muOS-compatible mode fails to start.
- muOS app: no Cable tile (muOS has its own Device Link); USB diagnostics kept.
- gpSP: new core option "Start Link Connection" (first, above Link Cable Mode and Input Buffer) to start or retry the link: the console pauses and waits until the other console also chooses it, then both resume linked. Change it again to cancel.
- gpSP: ROM sharing on by default: if the other console lacks the game it is sent into its RAM only (never stored), with progress; option "Share my ROM for the link" to turn it off.
- Removed leftover options (restore cores inside Wi-Fi, set-default flow). Faster power/caps checks.

## Earlier development (v0.6, v0.7 — no longer published)
Not released any more; v0.8 replaces them. Main steps: gpSP "Two local GBAs" between two consoles (replica session,
recompiler on every copy, hidden copy parked between sessions so memory stays flat); Gambatte Direct Link Auto;
protocol v2 (session id + HMAC-SHA256 on every packet, size limits, peer filtering, session key only in a 0600 file);
Cable Link protection (quick menu and game-altering functions end the link on both consoles); ARM cores built against
glibc 2.28 with a load probe; core installer that replaces the system's gpSP/Gambatte in place with backup and restore;
privileged broker with a closed list of operations; SDL2 app (EN/ES) with pixel-art scenes; PortMaster and muOS packages.
