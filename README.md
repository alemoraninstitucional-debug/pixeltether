<p align="center"><img src="assets/pixelthe-logo.png" alt="Pixelthe, the PixelTether mascot, with a USB cable curling out of its port" width="180"></p>

<h1 align="center">PixelTether</h1>

<p align="center"><img src="assets/banner.svg" alt="PixelTether — Plug &amp; Play &amp; Transfer" width="100%"></p>

<p align="center">
  <img src="assets/link-usbc.svg" alt="USB-C cable link" height="70">
  &nbsp;
  <img src="assets/link-wifi.svg" alt="Wi-Fi link" height="70">
</p>

<p align="center"><b><a href="#english">English</a></b> · <b><a href="#español">Español</a></b></p>

> **Status / Estado: v0.10.28 pre-release, AI-generated, being tested on real consoles and phones (field reports: RG353V dArkOS, RG34XXSP muOS, Miyoo Flip Knulli, RG35XX-H muOS, Android phones as room servers). / pre-release v0.10.28, generado con IA, en pruebas en consolas y celulares reales (informes de campo: RG353V dArkOS, RG34XXSP muOS, Miyoo Flip Knulli, RG35XX-H muOS, celulares Android como servidor de sala).**
> Builds are also verified on PC, ARM under QEMU, loopback networking and simulated firmware. Features marked *untested* have not run on that console model yet.
> Las compilaciones también se verifican en PC, ARM bajo QEMU, red local simulada y firmwares simulados. Lo marcado como *sin probar* aún no corrió en ese modelo de consola.

---

## English

**Contents:** [⚠️ WARNING: R36S USERS](#r36s-warning) · [What's new](#whats-new) · [What is PixelTether?](#what-is-pixeltether) ·
[Meet Pixelthe](#meet-pixelthe) · [Download](#download) · [Install by firmware](#install-by-firmware) ·
[Help make PixelTether work on more consoles](#help-make-pixeltether-work-on-more-consoles) · [The app](#the-app) ·
[How to use it](#how-to-use-it) · [Cable usage](#cable-usage) · [How to use the link cores](#how-to-use-the-link-cores) ·
[Phone rooms (Android)](#phone-rooms-android) · [Rules of use](#rules-of-use) · [When does the link disconnect?](#when-does-the-link-disconnect) ·
[Troubleshooting: core logs](#troubleshooting-core-logs) · [How it was built](#how-it-was-built) ·
[Build from source](#build-from-source) · [License](#license)

<a id="r36s-warning"></a>
### ⚠️ WARNING: R36S USERS

<img align="right" src="assets/pixelthe-scared.gif" width="96" alt="Pixelthe, scared, with a sweat drop">

Read this before you plug a cable into an R36S (or a clone):

- **The R36S DC port only charges.** It carries no USB data and does no power negotiation.
- **Never connect two R36S by cable.** Both could only give power. To link two R36S use **Wi-Fi with a USB Wi-Fi
  adapter in each one**.
- **By cable, only with the R36S giving power:** an OTG adapter in the R36S OTG port + a USB-A to USB-C cable into
  the other console's DC (charging) port. **This chain is untested on a real R36S.**
- **The OTG port holds either the cable or the Wi-Fi adapter, not both at once.**
- **Other RK3326 consoles with a legacy-wired port** (RG351 family, ODROID-GO Advance / Super, RGB10 / RGB20 / RK2020,
  K36, MagicX XU10 and similar clones): connecting two of them port to port **may possibly burn the ports**. Treat them
  like the R36S.
- **The app warns you too:** on these consoles the **Cable** tile carries a yellow ⚠ badge, and the cable warning
  opens as a popup with a scared Pixelthe (**A** = continue, **B** = back). The popup appears on every console
  (never OTG to OTG); the badge only on risky ones.
- **Please send a USB diagnostics report** if you own one: *Settings & status > Diagnostics > Save full report*
  (`pixeltether-diag.txt`, anonymised; its checklist includes the detected *Port type*) and post it in the
  [compatibility thread](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1).
<br clear="right">

<p align="center">
  <img src="assets/cable-otg-adapter.gif" width="420" alt="OTG adapter plus USB-A to USB-C cable: the R36S gives power to the other console's DC port">
</p>
<p align="center">
  <img src="docs/screenshots/v081/640x480_en_main_risky.png" width="300" alt="Main menu: caution badge on the Cable tile">
  <img src="docs/screenshots/v082/640x480_en_cable_popup_rk3326.png" width="300" alt="Cable warning popup with a scared Pixelthe">
</p>
<p align="center"><i>Rendered by the app's real interface code with a simulated console (not photos of a real R36S).</i></p>

More details: [Cable usage](#cable-usage) · [KNOWN-ISSUES](docs/KNOWN-ISSUES.md).

<a id="whats-new"></a>
### What's new
- **Console app v0.10.28 and N64 and PS1 cores 1.6.6 (all four) — sooner pictures, less work.** Where there is time to spare the picture comes one frame sooner (about 17 ms). N64 OpenGL makes
  16 to 57 % fewer calls to the graphics driver in four games counted, and the app in its menu a quarter of the processor work. *PC-tested; speed and battery not measured on a console.*
- **N64 and PS1 cores 1.6.5 (all four) — less work for the processor.** In a simulated Cortex-A35 (R36S): Perfect Dark 41 % fewer cycles, Conker 15 %, three of four
  PS1 games 14 to 19 %, with the same pictures. A second game opened without closing the frontend keeps its colours. *PC-tested; speed and battery not measured on a console.*
- **Console app v0.10.27, N64 and PS1 Vulkan cores 1.6.4 — the driver itself is compared, not its name.** In N64 linked play, two consoles whose GPU drivers
  differ are told so, even if the files have the same name (SP Kit can now update its driver). With the same driver as before they link with 1.6.0 to 1.6.3. *PC-tested.*
- **N64 and PS1 cores 1.6.3 — faster, and the controls answer at once.** On Mali the OpenGL cores left each picture in memory that is slow to
  read; now they do not. *Even Out Slow Frames* no longer delays the controls without need, and N64 games no longer close RetroArch at the start.
  *Run on an RG34XX-SP (muOS): its owner reports much better emulation with all four cores and no input lag. There are no figures yet, and no test on an R36S.*
- **Console app v0.10.26 — take out what PixelTether installed.** *Cores > Restore original cores* can remove the Vulkan driver, with its Vulkan
  cores, and uninstall every PixelTether core. SP Kit's driver and cores are never touched; games and saves stay. *PC-tested.*
- **Console app v0.10.25 — Vulkan and OpenGL side by side.** Consoles with a Vulkan driver now get both N64 and PS1 cores, and both are updated.
  Choose one by game or folder; Vulkan stays the default. Consoles without a Vulkan driver are offered one if they can use it
  ([which ones](docs/VULKAN-DRIVER.md)); it is kept only if it draws right. *PC-tested.*
- **Console app v0.10.24 and N64 / PS1 cores 1.6.0 — OpenGL works like Vulkan.** The OpenGL cores draw in a context of their own, so a game no
  longer waits for each picture. A modified Super Mario 64 no longer freezes after its intro, and Mario Kart 64 no longer drops the link at the start. The
  cores have clear names in the consoles' lists. *PC-tested at the time; see 1.6.3 above for a console.*
- **Console app v0.10.23 — one PS1 emulator for everybody.** PS1 Vulkan and PS1 OpenGL (SwanStation) link with each other, and the app picks the
  one for your console. The older N64 and PS1 cores are removed once the new ones are installed; their saves are copied.
- **Alone, everything works; linked, only playing.** States, reset, cheats and fast forward are for when there is no link, in muOS's Pickles too.
- **Console app v0.10.13 — better Wi-Fi drivers, picked by the app.** The app recognises the firmware, processor,
  exact kernel build and Wi-Fi chip (built-in or USB), offers the matching improved driver once (one yes / no) and
  loads it **in memory only while you are in Wi-Fi** (and the game started from there). Nothing is installed in the
  system; a reboot always brings the console's own driver back. See **[Better Wi-Fi drivers](#better-wi-fi-drivers)**.
- **Phone rooms are field-tested now:** 3 GBAs in *Four Swords* work; the phone is always Player 1 and consoles take 2,
  3, 4 in the order they arrive (seats kept across a pause); inputs and frames also travel over UDP (no TCP stalls);
  the shared delay adapts (up to 6 frames on a slow console's Wi-Fi); a console joining while the phone pauses gets a
  popup on the phone; the room log and link recordings can be shared from the phone.
- **Rooms that keep the right Wi-Fi rules:** before joining a room the console takes the country the room advertises,
  so a driver that follows the kernel's regulatory rules is never dropped a minute later (field: a freeze every 61 s).
- **PixelTether Room 0.4.19 (Android):** when the phone is the last player in the room: fast-forward icon, Pause,
  Save / Load state and Reset in the menu; fast forward and save / load state can be set on gamepad keys.
- Full history: [CHANGELOG.md](CHANGELOG.md) · what we learned about link-cable timing over Wi-Fi:
  [docs/LINK-CABLE-FINDINGS.md](docs/LINK-CABLE-FINDINGS.md).

### What is PixelTether?
Remember linking handhelds with a link cable to trade, battle or play co-op? **PixelTether brings
that back to modern Linux retro handhelds**: two consoles running RetroArch connect by a
**USB-C ↔ USB-C cable** or by **Wi-Fi** (Wi-Fi rooms, local hotspot or home Wi-Fi) — or 2 to 4 players link
through an **Android phone room** — and GB/GBC/GBA (plus NES, SNES, Neo Geo, N64 and PS1) games play linked together.

It has these parts:

| Part | What it does |
|---|---|
| **PixelTether app** (PortMaster / muOS, v0.10.26) | A simple menu (English or Spanish) that connects consoles (or joins a phone room), shows latency and signal, manages Wi-Fi, installs and updates link cores, and checks RetroArch settings. |
| **gpSP PixelTether core** (GBA, 2.3.14) | *Two local GBAs* link mode (cable or Wireless Adapter): each console runs **both** GBAs (yours, plus a hidden copy of your friend's) in perfect sync, with the fast recompiler (DRC) on. Also joins 2–4 player GBA **phone rooms** (gpSP 2.x). |
| **Gambatte PixelTether core** (GB/GBC, 1.4.1) | *Direct Link Auto*: the classic serial link plus GBC infrared over an authenticated connection. |
| **NES / SNES / Neo Geo link cores** (1.5.0) | Installed through *Check for update*: 2-player lockstep link wrapping the stock FCEUmm, Snes9x or FBNeo core (keeps the guest's own `.srm` save untouched during the link). |
| **N64 and PS1 cores: Vulkan and OpenGL (1.6.6)** | Consoles with a Vulkan driver get both, with Vulkan as the default; the others get OpenGL. PS1 Vulkan and PS1 OpenGL link with each other; N64 ones too in *Fast*, in most games. N64 is 64-bit only. *All four, as 1.6.3, were run on an RG34XX-SP, one console alone; linked play is PC-tested only.* See [docs/VULKAN-CORES.md](docs/VULKAN-CORES.md). |
| **PixelTether Room** (Android, `android-v0.4.30`) | Optional Android 10+ (arm64) app that opens a Wi-Fi Direct room and runs the link server for 2 to 4 players (with the phone optionally playing as Player 1). *GBA rooms are field-tested; the other systems are PC-tested only.* |

### Meet Pixelthe

<img align="left" src="assets/pixelthe.gif" width="88" alt="Pixelthe bouncing">

**Pixelthe** is PixelTether's mascot: the happy purple handheld that bounces above the update dialog. It greets
you on the *Connection status* screen when nothing is linked, jumps when an update is ready, floats above every Wi-Fi room
found (and looks around while your own room waits), and gets scared (wide eyes, sweat drop, big, next to the text)
when a cable could hurt your ports. Every Pixelthe picture in this README is drawn by the
app's own code ([`ui/buddy.py`](src/app/pixeltether/ui/buddy.py)) through
[`tools/render_gifs.py`](tools/render_gifs.py).
<br clear="left">

<p align="center"><img src="assets/wifi-rooms.gif" width="320" alt="Wi-Fi rooms: floating Pixelthes / Pixelthes flotando"></p>

### Designed for handhelds like these
<p>
  <img src="assets/consoles/vertical-dual-stick.svg" alt="Vertical dual-stick" width="180">
  <img src="assets/consoles/clamshell.svg" alt="Clamshell" width="180">
  <img src="assets/consoles/horizontal.svg" alt="Horizontal" width="180">
  <img src="assets/consoles/vertical-compact.svg" alt="Vertical compact" width="180">
</p>

Vertical dual-stick (R36S type) · Clamshell (Miyoo Flip type) · Horizontal (RG35XXH type) · Vertical compact
(RG35XX Plus / RG34XX type). The targets are ARM64 and ARM32 Linux handhelds with RetroArch and glibc ≥ 2.28,
on firmwares such as muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC and others with PortMaster.
**Only four consoles have been tested so far** (RG353V, RG34XX-SP, Miyoo Flip and RG35XX-H; see the field reports below and [KNOWN-ISSUES](docs/KNOWN-ISSUES.md)). The drawings are generic
silhouettes; device names are only used to describe the shape. PixelTether is not affiliated with any maker.

### Download
Get the files from **[Releases](../../releases)** (console app **v0.10.28**):

| File | For |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Includes gpSP (2.3.14) and Gambatte (1.4.1) cores. |
| `PixelTether-v0.10.28.muxapp` | muOS app. Includes gpSP (2.3.14) and Gambatte (1.4.1) cores. |
| `PixelTether-v0.10.28-Source.zip` | source code snapshot |

**Separate core and Android releases** (also in **[Releases](../../releases)**):
- **Cores** (downloaded and installed by *Cores > Install and update cores*, or by hand from their own releases): gpSP,
  Gambatte, NES, SNES, Neo Geo, N64 (Vulkan, OpenGL) and PS1 (Vulkan, OpenGL). **[updates.json](updates.json)** lists the newest release of each one, with its
  link and SHA-256; it is what the app reads. A core gets a new release only when it changes.
- **Phone rooms (Android):** `PixelTether-Room-android-v0.4.30.apk` (release `android-v0.4.30`, Android 10+, arm64,
  release-signed, self-updating).

Checksums are listed in the release notes.

**Updates.** PixelTether can update both itself and its cores: *Settings & status > Check for update*. It also checks quietly
for about 5 s each time it starts, but only when the console already has internet (it never turns Wi-Fi on or
changes your network); it says nothing when you are up to date or offline. When a newer app or core version exists, a small
console jumps happily above the update prompt (A = update, B = later). An app update downloads
the same `pixeltether.zip` (PortMaster) or `.muxapp` (muOS) as this page, checks it (size, SHA-256 from GitHub
when GitHub gives one, zip integrity, layout and version), keeps your settings and logs, keeps the previous
version in a `.bak` folder inside the app folder (without its cores, so no firmware ever finds a second
copy there), and restarts the app. A core-only update downloads only the changed core zips (for example only PS1) and installs them without restarting the app. If anything fails, the
installed version is left as it was. Console packages are not signed, so the check proves the file arrived intact
from this project's GitHub releases, not who built it (the Android APK is release-signed). Versions are numbered
`0.9.0`, `0.10.26`... and every release stays available.

No games, BIOS images or RetroArch are included. Use your own legally obtained games.

### Install by firmware
The app finds the firmware by itself and installs the link cores where that firmware's RetroArch loads them
(**Cores > Install / update cores**). The paths below are the ones the app uses
([`backend/firmware.py`](src/app/pixeltether/backend/firmware.py)). *Field report* = someone ran it on that firmware;
*untested* = written from the firmware's sources and simulated trees only.

| Firmware | Install the app | Where the link cores go | Status |
|---|---|---|---|
| **muOS** | Copy `PixelTether-v0.10.28.muxapp` to the SD card (`ARCHIVE` folder), then *Applications > Archive Manager* and install it. | `/opt/muos/share/core`, plus a muOS core manifest so the core appears in the core list | field report (RG35XX-H, RG34XX-SP) |
| **ArkOS** | PortMaster: copy `pixeltether.zip` to `/roms/ports/PortMaster/autoinstall/` (or `/roms2/...` on two-card setups) and open PortMaster; or unzip it into `/roms/ports/`. | `/home/ark/.config/retroarch/cores` (`retroarch32` on 32-bit setups), plus added to EmulationStation's core list (default unchanged; restart EmulationStation to pick `snes_pixeltether`, `nes_pixeltether`, etc.) | untested |
| **dArkOS** | as ArkOS | as ArkOS (picks the matching `/roms/snes` block when two `snes` systems exist) | field report (RG353V) |
| **ROCKNIX** | PortMaster: `pixeltether.zip` to `/storage/roms/ports/PortMaster/autoinstall/`, or unzip into `/storage/roms/ports/`. | `/storage/cores` (RetroArch loads them through the `/tmp/cores` overlay) | untested |
| **Knulli** | PortMaster (enable it in the device settings): `pixeltether.zip` to `/userdata/roms/ports/PortMaster/autoinstall/`, or unzip into `/userdata/roms/ports/`. | `/userdata/system/pixeltether/cores`, mounted over the read-only core folder at boot (marked, removable block) | field report (Miyoo Flip) |
| **AmberELEC** | as ROCKNIX (`/storage/roms/ports/`) | `/storage/cores` (via `/tmp/cores`) | untested |
| **UnofficialOS** | as ROCKNIX (`/storage/roms/ports/`) | `/storage/cores` (via `/tmp/cores`); its emulator names are unverified | untested |
| **Other firmware with PortMaster / manual** | Unzip `pixeltether.zip` into the ports folder (it holds `PixelTether.sh` and `pixeltether/`) and start *PixelTether* from Ports. | If the app cannot find the core folder, use the core zips (links in [updates.json](updates.json)): copy `aarch64/` (64-bit RetroArch) or `armhf/` (32-bit) `*_pixeltether_libretro.so` and the `.info` file into RetroArch's core folder. | untested |

After installing the cores, pick them in RetroArch (*Load Core* or *Set Core Association*) — or, on **ArkOS / dArkOS**,
restart EmulationStation and pick `snes_pixeltether`, `nes_pixeltether`, `neogeo_pixeltether`, etc. in the system or
game core options (if a firmware update rewrites `es_systems.cfg`, *Repair cores* adds the entries back).

**Core names & saves:** when installed as their own file, the cores call themselves
**gpSP PixelTether** and **Gambatte PixelTether**, so RetroArch keeps their core options, overrides and per-core
save/state folders separate from the stock cores. With RetroArch's *sort saves by core* enabled, if the new folder has
no save for a game but the old stock-named folder (`gpSP` / `Gambatte`) does, the core **copies** it automatically
(never moves, never overwrites). **Cores > Replace system cores** is the alternative that swaps the system gpSP /
Gambatte files (with a backup you can restore); a replaced stock file keeps its stock name (`gpSP` / `Gambatte`) so
nothing moves. Checking the console's permissions: *Settings & status > Permissions and compatibility*.

### Help make PixelTether work on more consoles
PixelTether is being tested on only three real consoles so far, so reports from real consoles are the most useful
help there is.

**Quick share via QR (v0.9.1):** after running *Settings & status > Diagnostics*, if the console has internet, the app
asks whether to upload it. On yes, it shows a **QR code**: scan it with your phone and GitHub opens a pre-filled post in
the **Diagnósticos** GitHub Discussions (requires a GitHub account). The post holds only a short anonymized summary (no
MAC, IP, network names, host or user names); the full `pixeltether-diag.txt` file stays on the console.

You can also **post a comment in the [Compatibility reports thread](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1)** (pinned), or [open a compatibility report](../../issues/new?template=compatibility-report.md). All reports carry the
[compatibility](../../issues?q=label%3Acompatibility) label.

Please tell us:
- your console model, and the firmware and its version;
- what you tried (Wi-Fi Listen / Search, Cable give / receive, LAN) and which other console was on the other end;
- what happened.

Attach these files from `ports/pixeltether/`:
- `pixeltether-diag.txt` (*Settings & status > Diagnostics > Save full report*, or the standalone **PixelTether Diagnostics** port);
- `pixeltether.log`
- `backend.log`
- `log.txt`

If the problem happened inside a game, turn on *PixelTether: Write Logs* in the core options, repeat it and also attach `pixeltether-logs/core-gpsp.log` or `core-gambatte.log` from the ROM
folder of both consoles (see [Troubleshooting: core logs](#troubleshooting-core-logs)).

The diagnostics report is anonymised (MAC, IP, Wi-Fi names, serials, host and user names are removed). The logs
are not filtered in the same way, so please read them before posting. You can remove anything you do not want
to make public.

Consoles we have field reports from so far:

| Console | Firmware | Status |
|---|---|---|
| Anbernic RG353V | dArkOS | field reports received, testing in progress |
| Miyoo Flip | Knulli | field reports received, testing in progress |
| Anbernic RG35XX-H | muOS | field reports received, testing in progress |

### The app

<p align="center">
  <img src="docs/screenshots/en_usb.gif" width="400" alt="USB Direct animation">
  <img src="docs/screenshots/en_wifi.gif" width="400" alt="Wi-Fi Direct animation">
</p>
<p align="center">
  <img src="docs/screenshots/en_menu.gif" width="400" alt="Main menu animation">
</p>

*USB Direct: two consoles wait for the cable and join when it is plugged in · Wi-Fi Direct: *Search rooms*, the rooms
appear as floating Pixelthes, join one, connected · Main menu: long lists keep scrolling.*
These animations are drawn by the app's real interface code (`ui/view.py`) at 640x480 with a **simulated**
connection ([`tools/render_gifs.py`](src/app/pixeltether/tools/render_gifs.py)); they are not recordings of a real console.
The same interface adapts to every screen from 320x240 to 1920x1080, in English or Spanish.

**Controls:** **D-pad** moves · **A** (or START) chooses · **B** goes back (on the main menu: exit) · **SELECT + START** exit prompt.
The bottom bar always shows the buttons that work on the current screen. When a list does not fit, a scroll bar
and blinking arrows appear: keep pressing down.

### How to use it

**1. Install the app on both consoles.**
PortMaster → copy `pixeltether.zip` to PortMaster's autoinstall folder (or install it from PortMaster);
muOS → install the `.muxapp` from Applications → Archive Manager. **If you also use SP Kit: after adding
cores, open it and press *Instalar marcos* (Install overlays). The two apps do not need each other.**

**2. Install the link cores (once, on both consoles).**

<img align="right" src="docs/screenshots/en_install_cores.png" width="280" alt="Install cores">

Open **PixelTether** → **Cores**. The app copies the gpSP and Gambatte PixelTether cores
next to RetroArch's cores (installed as their own files, they call themselves **gpSP
PixelTether** and **Gambatte PixelTether**, with separate options and per-core save folders; existing saves in the old
stock-named folder are copied, never moved or overwritten). On **ArkOS / dArkOS**, installing a link core also adds it
to EmulationStation's core list (default unchanged; restart EmulationStation to select `snes_pixeltether`, etc.).
Alternative, in the same screen: **Replace system cores** finds your system's gpSP/Gambatte cores on any partition and
replaces them, keeping the stock core name and a backup you can bring back at any time with **Restore system cores**. If
they are already ours it says *"Cores already installed."*
Every install, update and app start also removes **leftover copies of older PixelTether versions**
(an older info folder, another cores folder, temporary files of an interrupted install, core copies in the
updater's `.bak`), so no duplicate PixelTether cores remain. Only files proven to be ours are
removed (our file names plus the PixelTether marker inside); stock and foreign cores are never touched, and every
removal is logged in `cores.log`. *Diagnostics* shows **Cores installed: N** and lists any duplicate it finds.
Each core also has **its own version** (*"Cores: gpSP 2.3.14 OK / Gambatte 1.4.1 OK"* in *Settings & status*).
*Check for update* finds new versions of every core too (gpSP, Gambatte, NES, SNES, Neo Geo, N64 and PS1)
and downloads **only the changed cores** with the same checks as app updates; a modified or
corrupt core (or a missing EmulationStation entry on ArkOS / dArkOS) is fixed with **Repair cores**. Core releases are
separate GitHub pre-releases (`gpsp-v…`, `gambatte-v…`, `nes-v…`, `snes-v…`, `neogeo-v…`, `n64vk-v…`, `n64gl-v…`, `psxvk-v…`, `psxgl-v…`).
<br clear="right">

**3. Connect the two consoles** (same method on both):

| Method | Best for | How |
|---|---|---|
| **Cable** (USB-C) | lowest latency | **Cable** on both, then the 3 steps below. Charge-only cables do not work. **Never connect two ports that are both giving power.** |
| **Wi-Fi Direct** | default, no router | Open **Wi-Fi** on both consoles. On one choose **Create room**: it waits showing *"Waiting... I'm &lt;name&gt;"* (Pixelthe looks around) until the other one joins or you press **B**. On the other choose **Search rooms**: nearby console rooms and Android phone rooms (**Android server**) appear as floating Pixelthes, one per room; pick **Join &lt;name&gt;**. The room asks *"&lt;name&gt; wants to link. Accept? A=Yes B=No"*. **Yes** links them (accepting is the consent, the session key is still agreed by authenticated pairing); **No** shows *"&lt;name&gt; declined"* on the other one; no answer in 60 s: *"&lt;name&gt; did not answer"* (for phone rooms, the message also reminds you to check that *PixelTether Room* is open and not paused by battery saving). No code to type. Radios that cannot run an access point show *"This chip can only join"* and go straight to **Search rooms**. (Console rooms run on **2.4 GHz, channel 6** for reliability; the Wi-Fi country no longer affects rooms.) |
| **SoftAP** (local hotspot) | no Wi-Fi Direct | Console 1: **Start SoftAP (host)**. Console 2: **Join the other console's SoftAP**. |
| **LAN** | same home Wi-Fi | **Start LAN connection** on both. |

R36S: it has no built-in Wi-Fi. Wi-Fi links need a USB Wi-Fi adapter in its OTG port (see *R36S* below).

**Connection mode.** As soon as two consoles are linked over Wi-Fi, each one asks for its mode: **Normal** (no change),
**Optimized** (default: game packets first, no background scans, Wi-Fi power saving untouched) or **Turbo** (also turns
power saving off: more battery, restored when you disconnect). **B keeps the highlighted mode.** Not asked for USB.

**Wi-Fi section.** *Settings & status > Wi-Fi*: switch Wi-Fi on or off, see the current network (name, IP,
signal), **Search networks** (strongest first, with a padlock, signal bars and the band) and join one. Secured networks
open an **on-screen keyboard** (D-pad moves, A types, B deletes, X shows / hides the password, Y switches abc / ABC /
123 / #+=, Start confirms, Select cancels). Hidden networks: *Other network...*. **Forget network** removes a saved one.
Networks are saved the firmware's own way (NetworkManager, ConnMan, iwd or wpa_supplicant), so the system's Wi-Fi
settings see them; the password never appears in a command line or a log. A network joined here is the one the console
goes back to after a room. Where the firmware's Wi-Fi tool is not supported the screen says *"Use your system's Wi-Fi
settings"*.

**Wi-Fi rooms & band (v0.8.4).** Console Wi-Fi rooms always use **2.4 GHz (channel 6)** so every console can find and
reach them reliably regardless of radio limits or Wi-Fi country. *Search rooms* scans every band your radio supports
(so it can also find 5 GHz Android phone rooms). The *Wi-Fi band* option in *Settings & status > Wi-Fi* (and the
optional ISO-sorted country list under *Wi-Fi > Advanced > Wi-Fi country*) now applies only to other links, not console
rooms.

<p align="center">
  <img src="docs/screenshots/v082/640x480_en_wifi_room_host.png" width="260" alt="Room waiting: Pixelthe looks around">
  <img src="docs/screenshots/v082/640x480_en_wifi_rooms_found.png" width="260" alt="Rooms found, one floating Pixelthe per room">
  <img src="docs/screenshots/en_pairing.png" width="260" alt="Pairing code">
  <img src="docs/screenshots/en_usb_connected.png" width="260" alt="USB Direct connected">
</p>
<p align="center"><i>Room waiting · rooms found · pairing code · USB Direct connected</i></p>
<p align="center">
  <img src="docs/screenshots/v082/640x480_en_link_mode_popup.png" width="260" alt="Connection mode popup after a Wi-Fi link">
  <img src="docs/screenshots/v082/640x480_en_wifi_rooms_bands.png" width="260" alt="Rooms with their band">
  <img src="docs/screenshots/v082/640x480_en_tools_band_region.png" width="260" alt="Wi-Fi band row, 5 GHz not allowed here">
</p>
<p align="center"><i>Connection mode · rooms with their band · Wi-Fi band (5 GHz not allowed in this region)</i></p>

#### Cable usage

> [!WARNING]
> **Do not connect an OTG port to another OTG port.** Both consoles may supply power at the same time and this can
> damage both ports. Always connect OTG → DC (charging) port, or use an OTG adapter on one side only.

<p align="center">
  <img src="assets/cable-otg-dc.gif" width="420" alt="Two Pixelthes: OTG gives power into DC; OTG to OTG crossed out">
</p>

Connect a USB-C cable from the OTG port of one console to the charging/DC port of the other (two-port consoles such
as RG353V / RG35XX-H). If both consoles have a single port, use an OTG adapter on one of them.

**If one end goes into a console's DC (charging) port, the other end must go into the other console's OTG port.**
You can also use an OTG adapter with a USB-A → USB-C cable: the OTG adapter (USB-A side) goes in the OTG port; the
USB-C end of the cable goes in the other console's DC (charging) port.

1. On both consoles open **Cable → USB cable**. A short warning popup with a scared Pixelthe (never OTG to OTG)
   appears every time: press **A** to continue or **B** to go back. There is no question about roles: the screen says
   *"Waiting for the other console…"* and, once the consoles see each other, shows this console's role as plain
   information (*Giving power* or *Receiving power*). The console whose OTG port holds the cable (or the adapter)
   gives power.
2. Wait for *Connected*. Unplugging and plugging again relinks by itself; you can plug the cable before or after
   opening Cable.

If nothing is detected after 15 s the screen gives a hint (ports, data cable, not charge-only).
**Never use a USB-A to USB-A cable.** Charge-only cables do not work. *Advanced (diagnostics)* in the Cable screen
lets you choose the power role by hand; you do not need it for normal use.

**If the cable keeps dropping** (it links, drops a few seconds later, and again), swap the direction: plug this
console's DC port into the other console's OTG port, so the other console gives power. Some consoles cannot power
another console while it charges its battery. PixelTether notices this pattern and says so on the Cable screen.

| Console | Ports (as far as we know) |
|---|---|
| RG353V / RG353VS | OTG port gives or receives data; DC port charges only. Cable from the other console's OTG port goes into the RG353V's OTG port, or the RG353V's OTG port gives power to the other console's DC port. |
| RG35XX-H | DC (charging) and OTG. OTG of the console giving power → DC of the other. |
| TrimUI Brick | Bottom and Top ports: one charges (DC), the other is OTG. OTG → the other console's charging port. |
| TrimUI Smart Pro | Charging and Other: "Other" is the OTG port. |
| R36S (and clones) | Use only its OTG port. It works when it gives power (OTG → the other console's data/charging port). Its DC port can't be used for a link (it only charges, no USB data). Port labels and left/right position vary by batch: check the marking. |
| Single-port consoles (RG35XX Plus / 2024 / SP, RG28XX, RG40XX, ...) | Only one USB-C port: use an OTG adapter on one console (two single-port consoles), or connect its port to a two-port console's OTG port. |

If PixelTether sees power coming in on its OTG port while it would give power, it stops and says so. Port details
for muOS devices come from the muOS Device Link documentation.

> [!WARNING]
> **R36S.** Its DC port only charges, its OTG port carries data, and it has no Type-C controller, so it cannot
> negotiate who gives power. By cable the **R36S must give power**: R36S OTG port → the other console's DC port.
> Recommended: an OTG adapter + a USB-A to USB-C cable (that cable carries the standard pull-up the other console's
> Type-C chip expects). This chain is **not yet tested on a real R36S**. **R36S ↔ R36S by cable is not possible**
> (both could only give power; OTG ↔ OTG can damage the ports). The R36S has no built-in Wi-Fi: Wi-Fi needs a USB
> Wi-Fi adapter in the OTG port. That is the only way to link two R36S (one adapter each). The OTG port holds
> either the link cable or the Wi-Fi adapter, not both at once. On an R36S the app shows this before the cable starts,
> and the Cable option becomes *USB cable (this console gives power)*. Summary: [⚠️ WARNING: R36S USERS](#r36s-warning).

> [!WARNING]
> **RK3326 consoles with a legacy-wired port** (R36S type, RG351 family, ODROID-GO Advance / Super, RGB10 / RGB20 /
> RK2020, K36, MagicX XU10 and clones). These ports have no USB-C negotiation (no CC controller): two of them connected
> port to port may both push 5 V, which **could possibly burn the ports**. Between two of them use Wi-Fi (a USB adapter
> in each if needed). By cable, only toward a console with a proper DC / USB-C input, with the RK3326 console giving
> power. PixelTether detects this family from read-only hardware facts (device tree, USB controller, Type-C / TCPC
> drivers): the Cable tile then shows a ⚠ badge, the Cable screen and popup warn, and *Diagnostics* shows
> **Port type: legacy wiring (no CC controller)** (or *USB-C with negotiation*). A console whose port is detected
> as USB-C with negotiation is never flagged.

<p align="center">
  <img src="docs/screenshots/v082/320x240_en_cable_popup_r36s.png" width="320" alt="R36S cable popup at 320x240">
  <img src="docs/screenshots/v082/640x480_en_cable_popup_otg.png" width="320" alt="OTG to OTG warning popup at 640x480">
</p>

| R36S | |
|---|---|
| Cable to another console | Yes: the R36S gives power (its OTG → the other's DC). Untested on a real R36S. |
| R36S ↔ R36S by cable | No (both would give power; risk of damage). |
| Wi-Fi with a USB adapter | Yes, adapter in the OTG port (no cable at the same time). |
| R36S ↔ R36S by Wi-Fi | Yes, one USB Wi-Fi adapter in each. |

> **Safety: never connect two ports that are giving power.** If both are powered the app warns you and switches back
> to receiving. Plugging and unplugging again relinks by itself (hot-plug).

Cable addresses are link-local `169.254.N.1` / `.2`, the same scheme muOS uses.

#### How to connect with a muOS console

muOS has its own USB link, **Device Link**. PixelTether works with it in two ways.

**A. muOS ↔ muOS (cable only; the app is needed just to install the cores)**

1. On both consoles, install the cores once: open **PixelTether → Cores → Install / update cores**.
2. On both: **Configuration → Connectivity → Direct Link → "USB Cable" = On**.
3. Connect a USB-C **data** cable between the two consoles' USB ports. muOS decides who powers the link.
4. Wait until muOS shows the link as paired. Optional: open **PixelTether → Settings & status** to see *"USB link: muOS Device Link"*.
5. Open the game on both. GBA uses the gpSP core with link enabled; GB/GBC uses Gambatte with *Direct Link* selected in the core options.
   They find each other automatically (gpSP searches for about 10 s; Gambatte keeps retrying every 2 s).

In this cable-only mode the cores use a key derived from the two link addresses: it protects integrity only, it is not a secret.

**B. Any other console (ArkOS / dArkOS / ROCKNIX / Knulli / ...) ↔ muOS (in testing)**

PixelTether includes an independent, clean-room implementation of the Device Link USB protocol for non-muOS firmwares.

1. muOS console: enable Direct Link **"USB Cable"** as in A2, and have the PixelTether cores installed.
2. Other console: open **PixelTether → Cable → USB cable**. It uses its own FunctionFS gadget, never muOS's, and
   follows the cable to decide who gives power.
3. Plug in the cable. PixelTether does not control muOS's role logic and we have not verified on hardware which side muOS
   picks, so we cannot promise that muOS becomes host by itself. If nothing happens after about 10 s, press **Give power**
   on the non-muOS console, but only if its power indicator shows "no power" and nothing is coming in: it then becomes
   the USB host and looks for the muOS console. If power is already coming in, PixelTether refuses to give power.
4. When it shows *Connected*, start the game on both consoles as in A5.

If PixelTether is not running on the muOS console, the other console recognises the plain muOS Device Link by
itself (its link beacons and no PixelTether answer for about 8 s) and shows *"Linked with muOS (Device Link)"*
without a pairing screen. For GB/GBA link play the muOS console must use PixelTether's cores (the PixelTether
`.muxapp` installs them). If PixelTether is running on the muOS console too, the normal pairing is used.

Requirements on the other console: TUN plus FunctionFS (to receive) or USB host access (to give power). **Settings & status →
Permissions and compatibility** shows whether "muOS Device Link" is supported.

**C. Troubleshooting**
- Charge-only cables do not work.
- Use the OTG / data port.
- If it says *"Device Link is off"*, enable **USB Cable** in muOS.
- Never connect two ports that are both giving power.
- If it fails, open **Settings & status → Diagnostics → Save full report** (or run *PixelTether Diagnostics* from
  Ports) and attach `pixeltether-diag.txt` when you open an issue. The report is anonymised (no MAC, IP, Wi-Fi
  names, serials or user names) and safe to share.

**The app.** The main menu is a grid: **Wi-Fi, Cable, AP & LAN, Settings & status, Cores, Exit**, with animated icons.
Press **Y** to switch the language between English and Spanish. Your console gets a random fun name
("Your console is called blue123"); use **New console name** for another one. Controls follow PortMaster's SDL mapping
with no first-run question (calibration is optional). The app writes a real log, `pixeltether.log`.

**4. Check the link (optional).** **Connection status** shows the link type, the other console's name,
latency and signal, and that *Cable Link protection* is on. While nothing is linked, Pixelthe says hello there
(*"Hi, I'm Pixelthe! No link yet."*).

**5. Leave the app without cutting the link:** **Exit keeping connection** (last item of the main menu), then
start your game in RetroArch with the PixelTether core.

<p align="center">
  <img src="docs/screenshots/en_status.png" width="300" alt="Connection status">
  <img src="docs/screenshots/en_main_end.png" width="300" alt="Exit keeping connection">
</p>

**6. In the game:** press **R2** on both consoles (in every PixelTether core) to start, cancel or end the link — or
use Core Options manually (**GBA:** *Quick Menu → Core Options → Link Cable Mode → Two local GBAs*; **GB/GBC:** *Core
Options → Direct Link Auto*). Hold **L2** for fast forward when not linked. In console-to-console GBA, both players need
the game, or the owner can allow sending it (*Connection status → Allow sending my game to the other console*); the
receiving console keeps it only in memory and discards it when the link ends.

**7. Play!** When you are done, open the RetroArch menu (the link ends on both consoles) or choose **Disconnect** in the app.

Optional: *Core Options → Cable Link Input Buffer* (0–3 frames or *Automatic*). Higher = smoother on a weak
connection, lower = less input delay. Default: 2 (Balanced).

### How to use the link cores

> Honest note: this flow follows the current code of the cores; **not every step has been tested on real hardware**. The
> menus below are our own illustrations, drawn in PixelTether's pixel style (not real screenshots).

**First connect the consoles** with PixelTether (**Wi-Fi**, **Cable** or **AP & LAN**), or use muOS Device Link.
Then start the game in RetroArch with the PixelTether core on **both** consoles.

**GBA (gpSP)**

<p align="center">
  <img src="docs/screenshots/cores/en/gpsp_options.png" width="420" alt="Core Options list of gpSP with Start Link Connection highlighted">
  <img src="docs/screenshots/cores/en/gpsp_connect.gif" width="420" alt="Two consoles linking: waiting, receiving the game, linked">
</p>

1. Open **Quick Menu > Core Options**. The first four items are, in order: **Start Link Connection**, **Link Cable Mode**,
   **Cable Link Input Buffer** and **Share my ROM for the link**.
2. Set **Link Cable Mode** to **Two local GBAs** (this is the PixelTether mode; *Automatic* is normal RetroArch netplay and
   *Disabled* turns the link off). If you set it before opening the game, the game searches for the other console by
   itself for about 10 s without freezing.
3. On the first console, change **Start Link Connection** (value *Press Left/Right to connect* becomes *Connect now*).
   This console **freezes** and shows *Waiting for the other console...*. It waits with no time limit until the other
   console also chooses Start Link Connection or you cancel. If PixelTether has not connected the two consoles yet, the
   message starts with *No link yet: connect both consoles in PixelTether first*; the core checks again every second,
   so you can connect in PixelTether while it waits.
4. On the second console, change **Start Link Connection** too.
5. If the second console does not have the game, the first one sends it (**Share my ROM for the link**, enabled by
   default). It goes into the other console's RAM only and is never stored; you will see *Receiving game from the other
   console... NN%*.
6. When both are ready the game is checked, both GBA states (including save memory) are swapped, and **both consoles
   resume on the same frame**, linked.
7. To cancel while waiting, change **Start Link Connection** again (*Link cancelled*). Switching **Link Cable Mode** away
   from *Two local GBAs*, resetting or loading a state also cancels the wait, and the game resumes at once.

**Shortcut: R2 (R3 on N64 and PS1).** On N64 and PS1, where L2 and R2 are buttons of the game, the link button is **R3**. In the others (gpSP for GBA, Gambatte for GB/GBC, and the
NES / SNES / Neo Geo link cores; gpSP/Gambatte 1.2.0+, link cores 1.1.0+), **R2** is the link button (*Link: start /
cancel / end* in RetroArch's controls list). All that is said of R2 below goes for R3 on N64 and PS1.
- **R2 while not linked** does steps 2-3 for you: it sets *Two local GBAs* (gpSP) or *Direct Link Auto* (Gambatte) if
  needed, starts the link connection and the game pauses while it waits (*Waiting for the other console... R2 =
  cancel.*). Press R2 on the other console too.
- **R2 while waiting** cancels the wait (*Link cancelled*); the game resumes at once.
- **R2 while linked** ends the link cleanly on **both** consoles (*Cable Link disconnected. Normal controls restored.*).
  If R2 had set the link mode, the previous value comes back.
One press is one action (holding R2 does nothing more).

**L2 = fast forward while held (no link only).** Holding **L2** fast-forwards the game only when there is no link.
While a link is starting or active, fast forward is off and RetroArch's own fast-forward hotkey is blocked; it comes
back when the link ends. *(Update both consoles: older cores — up to gpSP/Gambatte 1.1.x and link cores 1.0.x — still
use L2. Mixed versions still link; only the button differs per console.)*

<p align="center">
  <img src="assets/l2-ingame.gif" width="420" alt="Two Pixelthes in game: R2 on both, waiting, then linked">
</p>

Optional: **Cable Link Input Buffer** (0-3 or *Automatic*, default 2). Lower is more responsive but needs a better network.

<p align="center">
  <img src="docs/screenshots/cores/en/gpsp_cancel.png" width="420" alt="Link cancelled">
</p>

**GB / GBC (Gambatte)**

<p align="center">
  <img src="docs/screenshots/cores/en/gambatte_options.gif" width="420" alt="Show Game Link Settings, then Game Link Mode set to Direct Link Auto">
</p>

1. Open **Quick Menu > Core Options** and set **Show Game Link Settings** to *enabled*, then **reopen the Quick Menu**.
2. Set **Game Link Mode** to **Direct Link Auto**. It connects when you choose it, or when the game loads if it is
   already set.
3. Each console needs **its own copy of the game**. When both consoles run v0.8.1+ cores (Gambatte 1.0.0+) they compare
   their games (SHA-256): if they differ, both show *The other console is running a different game: &lt;name&gt;* (the link is not
   cut, some games still trade with a sibling version). A v0.8.0 Gambatte core on the other side still links; it only
   skips this check.
4. If the other console does not answer within about 20 s with a PixelTether connection, switch the mode away and back to
   retry (or press **R2**: while R2 waits it keeps retrying until the other console answers or you press R2 again).
   On muOS Device Link it retries by itself every 2 s.
5. **GBC Infrared (Gambatte 1.1.0+):** under *Game Link* options you can enable **Infrared (GBC)** alongside or instead
   of **Link Cable (PixelTether)** over the same connection.

**Other link cores (NES / SNES / Neo Geo, installed via *Check for update*):** *PixelTether Link (FCEUmm)*,
*PixelTether Link (Snes9x)* and *PixelTether Link (FBNeo)* wrap the stock core in 2-player lockstep (host = Player 1,
guest = Player 2, same ROM required; Neo Geo requires your own `neogeo.zip`, never shipped). Use **R2** to start, cancel
or end the link and hold **L2** for fast forward when not linked; the guest's own `.srm` save stays frozen and untouched
during the link. *Evidence: NES/SNES tested on PC (and NES under arm64 QEMU) with homebrew ROMs; Neo Geo tested on PC
with a stand-in core only (untested with FBNeo or real Neo Geo games).*

**N64 and PS1 (Vulkan or OpenGL, 1.6.6):** they play alone or linked: the same game on both consoles, 2 players, up to 4 with a phone room. Press
**R3** on both. PS1 Vulkan and PS1 OpenGL link with each other. N64 needs 64-bit consoles, and the same GPU and driver on both unless both use *Fast*
([which games need it anyway](docs/VULKAN-CORES.md#link-play-and-gpus)). L2 is a button of the game there, not fast forward. *Linked play is tested on PC and under QEMU only.*

**GBA Wireless Adapter (gpSP 1.1.0+):** set *Link Cable Mode* to **Two local GBAs (Wireless Adapter)** on both consoles
to link two GBAs via the Wireless Adapter over the same deterministic twin session (*PC and arm64 QEMU tested with
homebrew test ROMs; commercial games untested*).

**Messages you may see (gpSP)**

| Message | What it means |
|---|---|
| Waiting for the other console... Choose Start Link Connection or press R2 on the other console too. R2 = cancel. | This console is frozen until the other one chooses *Start Link Connection* (or presses R2) too. Press R2 or change the option again to cancel. |
| No link yet: connect both consoles in PixelTether first. Waiting... | Still waiting, but there is no PixelTether connection (or muOS Device Link) yet. Connect both consoles in the PixelTether app; the wait continues by itself. |
| Cable Link could not start. Trying again... | A start attempt failed (for example a timeout); the console keeps waiting and tries again. |
| The other game is not available on this console. | The other console's game is not here and ROM sharing is off. The wait ends and the game resumes. |
| Receiving game from the other console... NN% | The other console did not have the game; it is being sent to RAM only. |
| Link cancelled | You pressed R2 or changed the option again while waiting. |
| Set Link Cable Mode to Two local GBAs first | *Link Cable Mode* is not *Two local GBAs*. |
| Already linked | The link is already running. |

**Messages you may see (Gambatte)**

| Message | What it means |
|---|---|
| Waiting for the other console... Press R2 on the other console too. R2 = cancel. | You pressed R2: the game is paused until the other console links. R2 again cancels. |
| Link cancelled. | You pressed R2 again while waiting. |
| The other console is running a different game: &lt;name&gt; | Both cores are v0.8.1+ (Gambatte 1.0.0+) and the two games' SHA-256 differ. The link stays up. |

**Session rules.** While a link is starting or active, **fast-forward is off and RetroArch's own fast-forward hotkey
is blocked** (it comes back when the link ends). **Save and load states, reset, cheats, rewind and slow motion are off while linked**;
with no link everything works. Opening the menu or pausing ends the session on both consoles. Update both consoles: older cores (up to gpSP/Gambatte
1.1.x and link cores 1.0.x) still use L2. Mixed versions still link; only the button differs per console (and v0.8.0
cores lack the extra checks).

<a id="phone-rooms-android"></a>
### Phone rooms (Android)

With **PixelTether Room** (`android-v0.4.30`, Android 10+, arm64), an Android phone opens a Wi-Fi Direct room and runs
the link for **2 to 4 players** (2 in some systems) — hosting consoles only, or playing itself as **Player 1**. Rooms for **GBA, GB/GBC,
NES, SNES, Neo Geo, PS1 and N64**. *GBA rooms field-tested with an RG34XXSP (muOS) and an RG353V (dArkOS) in 2- and
3-player games; other consoles and phones may behave differently. The other systems' rooms are PC-tested only.*

**N64 and PS1 on the phone** draw with its GPU since 0.4.28. *Settings > Graphics* has **Automatic** (Vulkan where its test passes, else OpenGL),
**Vulkan** and **OpenGL**. *Tested on an Android emulator only, not on a real phone.* N64 has an on-screen stick and C buttons, or use a gamepad.
Linking N64 between a phone and a console needs *Fast* on both, and is untested.

- **Install:** download `PixelTether-Room-android-v0.4.30.apk` from **[Releases](../../releases)** and open it (Android
  asks once to allow installs). It is release-signed and updates itself (checks `android-v*` releases, verifies SHA-256
  and the signing key, Android confirms).
- **Open a room:** room name, band (2.4 / 5 GHz), connection quality (Normal / Optimized / Turbo), and whether the
  background players' video and audio stay off (default). The phone's normal Wi-Fi stays on.
- **Phone as Player 1 (optional):** pick your GBA ROM (and save). On-screen controls or a gamepad (per-gamepad mapping,
  Nintendo / Xbox presets).
- **Consoles join:** on each console (PixelTether v0.10.x), *Wi-Fi > Search rooms*, pick the **Android server**
  (`DIRECT-PT-<name>`), confirm the pairing code, open a GBA game with **gpSP PixelTether** and press **R2**. Seats: the
  phone is **Player 1**, consoles get **2, 3, 4 in arrival order** (without the phone: arrival order), and keep them
  after a pause. Each console uploads its game and state; the phone runs the linked GBAs and each console draws its own
  game and sends only its buttons. Different games per player are allowed (a notice is shown).
- **Smooth over Wi-Fi:** inputs and frame data travel over TCP **and** a UDP side channel (whichever arrives first);
  the shared input delay adapts to the slowest console (1 to 6 frames); Turbo keeps every radio awake.
- **Pause and wait for players:** from the in-game menu; a console that finds the room while paused shows a
  *join?* popup on the phone (while playing: a short notice).
- **Alone in the room (0.4.19):** when every console has left (or you play alone), a **fast-forward** icon (×4, no
  sound) appears, and the menu offers **Pause**, **Save state**, **Load state** and **Reset game**. Fast forward and
  save / load state can be set on gamepad keys (*Settings > Controls > Shortcuts*). When a console is in the game again
  these are hidden and the speed is back to normal.
- **Diagnostics:** *Settings > Share room log* sends the log as a file; *Share recording* sends the last link recording
  (and the one of a game with many resyncs).
- **Trusted cores only:** the phone runs official gpSP builds (0.4.30 bundles 2.3.14 and earlier 2.x builds, so older
  consoles still join); *Update official cores* fetches newer ones from core releases.
- **Battery:** a foreground service keeps the room alive; on the first room the app offers to turn off battery
  optimisation (with tips for Xiaomi, Samsung, Huawei).

### Better Wi-Fi drivers

Some consoles' stock Wi-Fi drivers add 40-90 ms of lag in bursts (field: RG353V on dArkOS, Realtek 8821cs vendor
driver: the room lost half of its screen refreshes). PixelTether can use a better driver **only while you are in
Wi-Fi**:

<p align="center">
  <img src="docs/screenshots/v0113/640x480_en_wifi_driver_offer.png" width="300" alt="Offer: an improved Wi-Fi driver for this console, download it?">
  <img src="docs/screenshots/v0113/640x480_en_wifi_driver_ready.png" width="300" alt="Wi-Fi advanced: this console, the improved driver, use it in Wi-Fi">
</p>

- **The app decides, you only say yes once:** it reads the firmware, processor, exact kernel build (version, build
  options, distinguishing kernel symbols, console model) and the Wi-Fi chip (SDIO / USB ids), and picks the one
  matching package from the repository's [`drivers/`](drivers) folder — or nothing. The list is read again at every
  update check, so drivers added later reach installed apps without a new version.
- **In memory only:** entering Wi-Fi loads it (the original module is unloaded), leaving Wi-Fi or ending the link puts
  the console's own driver back; a game started from Wi-Fi keeps it until the link ends; after a crash the next app
  start restores the original; a reboot always does. The download stays in the app's folder.
- **Checked every time:** each file's SHA-256 is pinned in the list; any mismatch or failure keeps / restores the
  original driver.
- **Available now:** dArkOS **RK3566** (RG353 series, RG503…; kernel 5.10.226): **rtw88** for RTL8821CS (*tested on an
  RG353V*), RTL8723BS/CS/DS, RTL8822BS/CS and USB RTL8821CU/8811CU ("AC600"), RTL8822BU/CU, RTL8812AU, RTL8821AU,
  RTL8814AU, RTL8723DU. dArkOS **RK3326** (R36S and its variants, RG351, RGB10…; kernel 4.4.189, two kernel builds told
  apart): Realtek USB drivers for RTL8821CU/8811CU, RTL8822BU/8812BU, RTL8812AU/8821AU, RTL8814AU, built with power
  saving and USB packet grouping off. Everything except the RG353V driver is **untested** (the app says so before the
  download).
- **Switch it off:** *Settings & status > Wi-Fi > Advanced > Use it in Wi-Fi: Original*, or delete the download there.
- Sources, licences (GPL-2.0 / BSD-3-Clause) and build recipes: [`src/drivers/`](src/drivers),
  [`tools/build_realtek_vendor.sh`](tools/build_realtek_vendor.sh); firmware files from linux-firmware.

### Rules of use
- Both consoles must run the **same PixelTether version** and the same core.
- The link is private: consoles pair with a code you confirm on both screens; every packet is
  authenticated. A console that does not know the session key is ignored ("Connection not found.").
- **Normal game buttons and in-game saves always work** during the link (the game saves as usual).
- **Nothing that would change only one side is allowed to break the game silently**: instead, the link
  ends cleanly on **both** consoles and each keeps playing alone. It **never reconnects by itself**; to link
  again, select the link mode again.
- In RetroArch keep *Pause content when menu is active* **on** (the app turns it on during the link and restores your setting afterwards).
- While linked, the app also suspends rewind buffer, run-ahead, preemptive frames and auto save/load state for that core, and restores them afterwards.

### When does the link disconnect?
| Situation | What happens |
|---|---|
| **Opening the RetroArch quick menu / main menu** on either console | After 400 ms (about 1.5 s in muOS's Pickles) the link ends on **both** consoles; both games keep running single-player. (Intentional: the menu hotkey is never blocked — it is *the* way to leave the link.) |
| **Save state / load state** | Work normally with no link; off while linked. |
| **Fast-forward (L2 or RetroArch hotkey)** | Off and blocked while a link is starting or active; comes back when the link ends. |
| **Rewind, slow motion, frame advance** | Off while linked. |
| **Cheats** (apply or reset) | Off while linked. |
| **Reset** | Off while linked. |
| **The other console goes silent for 3 s** (out of range, cable pulled, powered off, crashed) | Link ends: *"Cable Link disconnected. Normal controls restored."* |
| **Missing inputs for 2.5 s** while the other console is still connected (e.g. it paused) | Link ends on both. |
| **The two copies of a game diverge** (state check fails) | Link ends on both instead of continuing out of sync. |
| **Pressing Disconnect** in the app | Link and network connection end; network settings are restored. |
| **B (back) on the Cable / Wi-Fi screen, or Start+Select to quit** | An attempt that is not linked yet ends at once and the Wi-Fi goes back to exactly how it was when the app started (radio on/off, network, your own tethering). An established link is disconnected at once too (no question). Wi-Fi / tethering changed in **Settings & status** become the new state to keep. |
| **Not enough memory** for the second GBA, other console incompatible, game not available | The link does not start (a message explains why); the game keeps running alone. |
| Search finds no console in 10 s / setup does not finish in 30 s | *"Connection not found."* / *"Cable Link could not start."* |

Messages appear in English or Spanish, following RetroArch's language.
Changes to options that affect emulation (recompiler, sprite limit, buffer) wait until the link ends.
With RetroArch's own *conventional* netplay cable (not a PixelTether link), save/load state, cheats and reset
are refused instead, because the core cannot close that connection.

### Troubleshooting: core logs
Logs are **off by default** (since gpSP 2.3.14, Gambatte 1.4.1 and the 1.5.0 cores). To report a problem, turn on *PixelTether: Write
Logs* in the core options of both consoles and make it happen again. The link cores then write a log **next to your game**, in a
`pixeltether-logs` folder inside the ROM folder:
- `<ROM folder>/pixeltether-logs/core-gpsp.log` (GBA) and `<ROM folder>/pixeltether-logs/core-gambatte.log` (GB/GBC).
  The log starts empty each time you load a game and is capped at about 512 KB. It records the session identity
  (core build, recompiler or interpreter, BIOS official or built-in with its checksum, game checksum, the options of both
  consoles, size and checksum of the save memory) and every link event. A copy also goes to `/tmp/pixeltether/`.
- Gambatte (v0.8.1+ / 1.0.0+) also logs both consoles' identity (core version, game name, size, SHA-256: *same game on both
  consoles* or a *WARNING* when they differ), its link options, a stats line every 30 s (time up, transfers,
  unanswered transfers, bytes, bad frames) and **why the link closed**, for example *closed: ended with R2 on this
  console*, *the other console closed the link*, *frontend function on this console (save/load state, cheat or
  reset)*, *this console's frontend stopped running the game > 400 ms (menu or pause)* or *timeout: the other
  console stopped answering*. A link you close yourself is logged as such, not as an error.
- If the two copies of a game diverge (*the two copies of a game diverge* above), gpSP also writes
  `<ROM folder>/pixeltether-logs/divergence/`: both GBAs at the frame that failed and at the previous check, plus
  `info.txt`. Comparing the folders of the two consoles with `python3 tools/pt_divdiff.py <folder 1> <folder 2>` shows
  which part of the GBA state differs. Each new divergence replaces the previous dump.
- If the ROM folder is read-only, nothing is written there: the log stays in `/tmp/pixeltether/` and the divergence
  dump goes to the RetroArch save folder (`pixeltether-divergence`). Apart from the N64 and PS1 reports below, PixelTether writes nothing else in the ROM
  folder and never modifies your games.

**N64 and PS1 (1.6.3 and later):** *Write Logs* also writes `PixelTether-<core>-debug.txt` next to the game (each step of the start, errors of the GPU, where it
crashed), and *Write Speed Report* writes `PixelTether-<core>-report.txt` there: what each frame waited for (`<core>` is `n64gl` or `psxgl`; with Vulkan, `n64` or `psx`). Play a couple of minutes, leave from the
menu, and send both. Reports from an R36S or another RK3326 console are the ones we miss most.

Please attach `core-gpsp.log` / `core-gambatte.log` from **both** consoles (and the `divergence` folder, if any) to a
compatibility report. They contain file names and checksums of your game and BIOS, never their contents.

### How it was built
- **Starting point:** the open-source libretro cores [gpSP](https://github.com/libretro/gpsp) and
  [Gambatte](https://github.com/libretro/gambatte-libretro) (GPL-2.0). The modified sources are in
  [`src/gpsp`](src/gpsp) and [`src/gambatte`](src/gambatte). `patches/` holds the changes as a patch series on top of
  the upstream snapshot, but only up to v0.7: later changes are in `src/` only (not yet split into patches). The N64 and PS1
  cores are [parallel-n64](https://github.com/libretro/parallel-n64) and [SwanStation](https://github.com/libretro/swanstation) with the patches in [`src/ptvk/patches`](src/ptvk/patches).
- **gpSP link:** a second, hidden copy of the core is loaded with `dlmopen` in its own linker namespace,
  wired to the visible one by a deterministic in-process serial link. Over the network only inputs and
  periodic state hashes are exchanged (UDP with TCP fallback), with an input buffer to hide latency.
  Between sessions the hidden copy is "parked" instead of unloaded, so memory stays flat across
  reconnects (100 cycles measured: [BENCHMARK-MEMORY](docs/BENCHMARK-MEMORY.md)).
- **Security:** protocol v2 — session id + HMAC-SHA256 tag on every packet, size limits, peer address
  filtering; the session key lives only in a private file (mode 0600). Fuzzed with ~1,400–1,900 forged packets per run.
- **App:** Python 3 (standard library only) + SDL2 through ctypes; a small privileged broker with a
  closed list of operations (it never runs commands received from the network).
- **Toolchain:** ARM builds are compiled in a Debian 10 chroot (glibc 2.28, GCC 8.3) so they load on
  older firmwares; the packager refuses any core needing a newer glibc.
- **Testing:** harnesses that run two consoles (four GBAs) on one PC with real sockets, on x86_64 and
  under QEMU for arm64/armhf, including v0.8.1 ↔ v0.8.0 mixed-version links; fake firmware trees, fake sysfs / device
  trees and fake network tools for the app (about 1,320 app tests: 1,007 backend + 314 UI).
- **AI-assisted:** designed and developed with Claude (Anthropic) via Claude Code, with every result
  recorded at its real evidence level ([KNOWN-ISSUES](docs/KNOWN-ISSUES.md)).
- **Art:** generated by [`tools/make_art.py`](tools/make_art.py); the app draws its pixel-art consoles, icons and
  animations itself ([`ui/art.py`](src/app/pixeltether/ui/art.py), [`ui/scenes.py`](src/app/pixeltether/ui/scenes.py)); pixel text uses Terminus Font (OFL 1.1).
  Pixelthe, its logo and the README GIFs come from [`tools/render_gifs.py`](tools/render_gifs.py) (standard library
  only; it draws with the app's [`ui/buddy.py`](src/app/pixeltether/ui/buddy.py) and `ui/art.py`).

### Build from source
```bash
bash scripts/setup_buster_toolchain.sh   # once (root, Linux/WSL)
bash scripts/build_all.sh
bash scripts/test_all.sh                 # "quick" skips the long gpSP battery
bash scripts/package_all.sh
```
Details: [docs/BUILD.md](docs/BUILD.md) · Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
Protocol: [docs/PROTOCOL.md](docs/PROTOCOL.md) · Changes: [CHANGELOG.md](CHANGELOG.md).
More: [Cable Link protection](docs/CABLE-LINK-PROTECTION.md) · [Memory management](docs/MEMORY-MANAGEMENT.md) ·
[Network broker](docs/NETWORK-BROKER.md) · [Firmware compatibility](docs/COMPATIBILITY.md) ·
[Permissions by firmware](docs/PERMISSIONS-BY-FIRMWARE.md) · [Known issues](docs/KNOWN-ISSUES.md).

### License
gpSP and Gambatte and the PixelTether changes to them: GPL-2.0. App and tools: GPL-2.0-or-later.
UI and art font: Terminus Font, SIL OFL 1.1. Full texts in [`licenses/`](licenses).
Game console and format names are used only to say which games the cores accept.

---

## Español

**Contenido:** [⚠️ ADVERTENCIA: USUARIOS DE R36S](#advertencia-r36s) · [Novedades](#novedades) · [¿Qué es PixelTether?](#qué-es-pixeltether) ·
[Conoce a Pixelthe](#conoce-a-pixelthe) · [Descarga](#descarga) · [Instalación por firmware](#instalación-por-firmware) ·
[Ayuda a que PixelTether funcione en más consolas](#ayuda-a-que-pixeltether-funcione-en-más-consolas) · [La app](#la-app) ·
[Cómo se usa](#cómo-se-usa) · [Uso del cable](#uso-del-cable) · [Cómo usar los cores de enlace](#cómo-usar-los-cores-de-enlace) ·
[Salas del celular (Android)](#salas-del-celular-android) · [Reglas de uso](#reglas-de-uso) · [¿Cuándo se desconecta el enlace?](#cuándo-se-desconecta-el-enlace) ·
[Solución de problemas: registros de los cores](#solución-de-problemas-registros-de-los-cores) · [Cómo se hizo](#cómo-se-hizo) ·
[Compilar desde el código](#compilar-desde-el-código) · [Licencia](#licencia)

<a id="advertencia-r36s"></a>
### ⚠️ ADVERTENCIA: USUARIOS DE R36S

<img align="right" src="assets/pixelthe-scared.gif" width="96" alt="Pixelthe asustado, con una gota de sudor">

Lee esto antes de enchufar un cable a una R36S (o a un clon):

- **El puerto DC de la R36S solo carga.** No lleva datos USB ni negocia la energía.
- **Nunca conectes dos R36S por cable.** Las dos solo podrían dar energía. Para enlazar dos R36S usa **Wi-Fi con un
  adaptador Wi-Fi USB en cada una**.
- **Por cable, solo con la R36S dando energía:** un adaptador OTG en el puerto OTG de la R36S + un cable USB-A a USB-C
  al puerto DC (carga) de la otra consola. **Esta cadena no se ha probado en una R36S real.**
- **El puerto OTG lleva el cable o el adaptador Wi-Fi, no los dos a la vez.**
- **Otras consolas RK3326 con puerto de cableado heredado** (familia RG351, ODROID-GO Advance / Super, RGB10 / RGB20 /
  RK2020, K36, MagicX XU10 y clones parecidos): conectar dos de ellas puerto a puerto **posiblemente queme los
  puertos**. Trátalas como a la R36S.
- **La app también avisa:** en estas consolas el icono **Cable** lleva una insignia amarilla ⚠, y el aviso del cable se
  abre como ventana con un Pixelthe asustado (**A** = continuar, **B** = atrás). La ventana sale en todas las consolas
  (nunca OTG con OTG); la insignia solo en las de riesgo.
- **Envía un informe de diagnóstico USB** si tienes una: *Configuración y estado > Diagnóstico > Guardar informe completo*
  (`pixeltether-diag.txt`, anonimizado; su lista incluye el *Tipo de puerto* detectado) y publícalo en el
  [hilo de compatibilidad](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1).
<br clear="right">

<p align="center">
  <img src="assets/cable-otg-adapter.gif" width="420" alt="Adaptador OTG más cable USB-A a USB-C: la R36S da energía al puerto DC de la otra consola">
</p>
<p align="center">
  <img src="docs/screenshots/v081/640x480_es_main_risky.png" width="300" alt="Menú principal: insignia de precaución en Cable">
  <img src="docs/screenshots/v082/640x480_es_cable_popup_rk3326.png" width="300" alt="Ventana de aviso del cable con un Pixelthe asustado">
</p>
<p align="center"><i>Dibujado por el código real de la interfaz con una consola simulada (no son fotos de una R36S real).</i></p>

Más detalles: [Uso del cable](#uso-del-cable) · [KNOWN-ISSUES](docs/KNOWN-ISSUES.md).

<a id="novedades"></a>
### Novedades
- **App de consola v0.10.28 y cores de N64 y PS1 1.6.6 (los cuatro) — imágenes antes, menos trabajo.** Cuando sobra tiempo, la imagen sale un cuadro antes (unos 17 ms). N64 OpenGL hace
  entre 16 y 57 % menos llamadas al driver gráfico en cuatro juegos contados, y la app en su menú, la cuarta parte del trabajo del procesador. *Probado en PC; velocidad y batería sin medir en una consola.*
- **Cores de N64 y PS1 1.6.5 (los cuatro) — menos trabajo del procesador.** En un Cortex-A35 simulado (R36S): Perfect Dark, 41 % menos ciclos; Conker, 15 %; tres de
  cuatro juegos de PS1, entre 14 y 19 %, con las mismas imágenes. Un segundo juego abierto sin cerrar la interfaz conserva sus colores. *Probado en PC; velocidad y batería sin medir en una consola.*
- **App de consola v0.10.27, cores Vulkan de N64 y PS1 1.6.4 — se compara el driver, no su nombre.** En el enlace de N64, a dos consolas con drivers de GPU
  distintos se les avisa, aunque los archivos se llamen igual (SP Kit ya puede actualizar su driver). Con el mismo driver de antes, enlazan con 1.6.0 a 1.6.3. *Probado en PC.*
- **Cores de N64 y PS1 1.6.3 — más rápidos, y los controles responden al momento.** En Mali, los cores OpenGL dejaban cada imagen en una memoria lenta
  de leer; ya no. *Even Out Slow Frames* ya no retrasa los controles sin necesidad, y los juegos de N64 ya no cierran RetroArch al empezar.
  *Probados en una RG34XX-SP (muOS): su dueño informa de una emulación mucho mejor con los cuatro cores y sin input lag. Aún no hay cifras ni prueba en una R36S.*
- **App de consola v0.10.26 — quita lo que instaló PixelTether.** En *Cores > Restaurar cores originales* puedes quitar el driver Vulkan, junto con
  sus cores Vulkan, y desinstalar todos los cores de PixelTether. Lo de SP Kit nunca se toca; los juegos y las partidas se quedan. *Probado en PC.*
- **App de consola v0.10.25 — Vulkan y OpenGL a la vez.** Las consolas con driver Vulkan reciben ahora los dos cores de N64 y de PS1, y los dos se
  actualizan. Elige uno por juego o carpeta; Vulkan sigue siendo el predeterminado. A las consolas sin driver Vulkan se les ofrece uno
  si pueden usarlo ([cuáles](docs/VULKAN-DRIVER.md)); solo se queda si dibuja bien. *Probado en PC.*
- **App de consola v0.10.24 y cores de N64 / PS1 1.6.0 — OpenGL funciona como Vulkan.** Los cores OpenGL dibujan en un contexto propio, así que el juego
  ya no espera a cada imagen. Un Super Mario 64 modificado ya no se congela tras la introducción, y Mario Kart 64 ya no corta el enlace al empezar. Los
  cores tienen nombres claros en las listas de las consolas. *Entonces solo se había probado en PC; lo de la consola está arriba, en la 1.6.3.*
- **App de consola v0.10.23 — un solo emulador de PS1 para todos.** PS1 Vulkan y PS1 OpenGL (SwanStation) enlazan entre sí, y la app elige el de tu
  consola. Los cores viejos de N64 y PS1 se quitan cuando los nuevos están instalados; sus partidas se copian.
- **Solo, funciona todo; en enlace, solo jugar.** Estados, reinicio, trucos y avance rápido son para cuando no hay enlace, también en Pickles de muOS.
- **App de consola v0.10.13 — mejores drivers Wi-Fi, elegidos por la app.** La app reconoce el sistema, el procesador,
  la compilación exacta del kernel y el chip Wi-Fi (interno o USB), ofrece una sola vez el driver mejorado que
  corresponde (un sí / no) y lo carga **solo en memoria mientras estás en Wi-Fi** (y en la partida iniciada desde ahí).
  No se instala nada en el sistema; al reiniciar siempre vuelve el driver propio de la consola. Ver
  **[Mejores drivers Wi-Fi](#mejores-drivers-wi-fi)**.
- **Las salas del celular ya se probaron en el campo:** 3 GBA en *Four Swords* funcionan; el celular siempre es el
  Jugador 1 y las consolas toman el 2, 3 y 4 por orden de llegada (los puestos se mantienen tras una pausa); los
  controles y fotogramas también viajan por UDP (sin trabas de TCP); el retraso compartido se adapta (hasta 6 frames si
  el Wi-Fi de una consola es lento); si una consola llega mientras el celular está en pausa, aparece un aviso en el
  celular; el registro de la sala y las grabaciones del enlace se pueden compartir desde el celular.
- **Salas con las reglas Wi-Fi correctas:** antes de unirse a una sala, la consola toma el país que anuncia la sala,
  así un driver que obedece las reglas regulatorias del kernel no se desconecta un minuto después (en pruebas reales:
  una pausa cada 61 s).
- **PixelTether Room 0.4.19 (Android):** cuando el celular es el último jugador de la sala: ícono de avance rápido, y
  en el menú Pausar, Guardar / Cargar estado y Reiniciar; el avance rápido y guardar / cargar estado se pueden asignar a
  teclas del control.
- Historial completo: [CHANGELOG.md](CHANGELOG.md) · lo que aprendimos sobre el cable link por Wi-Fi:
  [docs/LINK-CABLE-FINDINGS.md](docs/LINK-CABLE-FINDINGS.md) (en inglés).

### ¿Qué es PixelTether?
¿Recuerdas conectar portátiles con un cable link para intercambiar, combatir o jugar en cooperativo?
**PixelTether trae eso a las portátiles retro con Linux**: dos consolas con RetroArch se conectan con un
**cable USB-C ↔ USB-C** o por **Wi-Fi** (salas Wi-Fi, punto de acceso local o la Wi-Fi de casa) — o de 2 a 4
jugadores se enlazan mediante una **sala del celular Android** — y los juegos de GB/GBC/GBA (más
NES, SNES, Neo Geo, N64 y PS1) funcionan enlazados.

Tiene estas partes:

| Parte | Qué hace |
|---|---|
| **App PixelTether** (PortMaster / muOS, v0.10.26) | Un menú sencillo (inglés o español) que conecta consolas (o se une a una sala del celular), muestra latencia y señal, gestiona el Wi-Fi, instala y actualiza los cores de enlace y revisa los ajustes de RetroArch. |
| **Core gpSP PixelTether** (GBA, 2.3.14) | Modo *Two local GBAs* (cable o Wireless Adapter): cada consola ejecuta **las dos** GBA (la tuya y una copia oculta de la de tu amigo) perfectamente sincronizadas, con el recompilador rápido (DRC) activo. También se une a **salas del celular** de 2 a 4 jugadores en GBA (gpSP 2.x). |
| **Core Gambatte PixelTether** (GB/GBC, 1.4.1) | *Direct Link Auto*: el enlace serie clásico más el infrarrojo de GBC sobre una conexión autenticada. |
| **Cores de enlace NES / SNES / Neo Geo** (1.5.0) | Se instalan desde *Buscar actualización*: enlace lockstep de 2 jugadores sobre el core original FCEUmm, Snes9x o FBNeo (mantiene intacto el `.srm` propio del invitado durante el enlace). |
| **Cores de N64 y PS1: Vulkan y OpenGL (1.6.6)** | Las consolas con driver Vulkan reciben los dos, con Vulkan como predeterminado; las demás, OpenGL. PS1 Vulkan y PS1 OpenGL enlazan entre sí; los de N64 también en *Fast*, en la mayoría de juegos. N64 es solo de 64 bits. *Los cuatro, en su versión 1.6.3, se probaron en una RG34XX-SP, sin enlace; el juego en enlace, solo en PC.* Ver [docs/VULKAN-CORES.md](docs/VULKAN-CORES.md) (en inglés). |
| **PixelTether Room** (Android, `android-v0.4.30`) | App opcional de Android 10+ (arm64) que abre una sala Wi-Fi Direct y corre el servidor de enlace para 2 a 4 jugadores (con el celular jugando opcionalmente como Jugador 1). *Las salas de GBA se probaron en el campo; los demás sistemas, solo en PC.* |

### Conoce a Pixelthe

<img align="left" src="assets/pixelthe.gif" width="88" alt="Pixelthe saltando">

**Pixelthe** es la mascota de PixelTether: la consolita morada y contenta que salta encima del aviso de
actualización. Te saluda en la pantalla *Estado de la conexión* cuando no hay enlace, salta cuando hay una
actualización, flota encima de cada sala Wi-Fi encontrada (y mira a los lados mientras tu sala espera) y se asusta
(ojos abiertos, gota de sudor, grande, junto al texto) cuando un cable podría dañar tus puertos. Todos los dibujos
de Pixelthe de este README los hace el propio código de la app ([`ui/buddy.py`](src/app/pixeltether/ui/buddy.py)) con
[`tools/render_gifs.py`](tools/render_gifs.py).
<br clear="left">

<p align="center"><img src="assets/wifi-rooms.gif" width="320" alt="Wi-Fi rooms: floating Pixelthes / Pixelthes flotando"></p>

### Pensado para portátiles como estas
<p>
  <img src="assets/consoles/vertical-dual-stick.svg" alt="Vertical con dos sticks" width="180">
  <img src="assets/consoles/clamshell.svg" alt="Concha" width="180">
  <img src="assets/consoles/horizontal.svg" alt="Horizontal" width="180">
  <img src="assets/consoles/vertical-compact.svg" alt="Vertical compacta" width="180">
</p>

Vertical con dos sticks (tipo R36S) · Concha (tipo Miyoo Flip) · Horizontal (tipo RG35XXH) · Vertical compacta
(tipo RG35XX Plus / RG34XX). El objetivo son portátiles Linux ARM64 y ARM32 con RetroArch y glibc ≥ 2.28, con
firmwares como muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC y otros con PortMaster.
**Hasta ahora solo se han probado cuatro consolas** (RG353V, RG34XX-SP, Miyoo Flip y RG35XX-H; ver los informes de campo abajo y [KNOWN-ISSUES](docs/KNOWN-ISSUES.md)). Los dibujos son
siluetas genéricas; los nombres de dispositivos solo describen la forma. PixelTether no está afiliado a ningún fabricante.

### Descarga
Los archivos están en **[Releases](../../releases)** (app de consola **v0.10.28**):

| Archivo | Para |
|---|---|
| `pixeltether.zip` | app para PortMaster (la mayoría de firmwares). Incluye gpSP (2.3.14) y Gambatte (1.4.1). |
| `PixelTether-v0.10.28.muxapp` | app para muOS. Incluye gpSP (2.3.14) y Gambatte (1.4.1). |
| `PixelTether-v0.10.28-Source.zip` | copia del código fuente |

**Releases aparte de cores y Android** (también en **[Releases](../../releases)**):
- **Cores** (los descarga e instala *Cores > Instalar y actualizar cores*, o a mano desde sus propias releases): gpSP,
  Gambatte, NES, SNES, Neo Geo, N64 (Vulkan, OpenGL) y PS1 (Vulkan, OpenGL). **[updates.json](updates.json)** lista la versión más nueva de cada uno, con su
  enlace y su SHA-256; es lo que lee la app. Un core solo tiene release nueva cuando cambia.
- **Salas del celular (Android):** `PixelTether-Room-android-v0.4.30.apk` (release `android-v0.4.30`, Android 10+, arm64,
  firmada con la llave de publicación y con actualización propia).

Las sumas de verificación están en las notas de la versión.

**Actualizaciones.** PixelTether puede actualizar tanto la app como los cores: *Configuración y estado > Buscar
actualización*. También lo comprueba en silencio unos 5 s cada vez que arranca, pero solo si la consola ya tiene
internet (nunca enciende el Wi-Fi ni cambia tu red); no dice nada si ya estás al día o sin conexión. Cuando hay una
versión más nueva de la app o de algún core, una consolita salta contenta encima del aviso (A = actualizar, B = más
tarde). Una actualización de la app descarga el mismo `pixeltether.zip` (PortMaster) o `.muxapp` (muOS) de esta página,
lo comprueba (tamaño, SHA-256 de GitHub cuando GitHub lo da, integridad del zip, estructura y versión), conserva tus
ajustes y registros, guarda la versión anterior en una carpeta `.bak` dentro de la carpeta de la app (sin sus cores,
para que ningún firmware encuentre ahí una segunda copia) y reinicia la app. Una actualización solo de cores descarga
únicamente los zip de los cores que cambiaron (por ejemplo, solo PS1) y los instala sin reiniciar la app. Si algo falla, la versión instalada queda como estaba. Los paquetes
de consola no están firmados: la comprobación garantiza que llegaron enteros desde las versiones de GitHub de este
proyecto, no quién los compiló (la APK de Android sí está firmada). Las versiones se numeran `0.9.0`,
`0.10.26`... y todas siguen disponibles.

No incluye juegos, BIOS ni RetroArch. Usa tus propios juegos obtenidos legalmente.

### Instalación por firmware
La app detecta sola el firmware e instala los cores de enlace donde los carga el RetroArch de ese firmware
(**Cores > Instalar / actualizar cores**). Las rutas de abajo son las que usa la app
([`backend/firmware.py`](src/app/pixeltether/backend/firmware.py)). *Informe de campo* = alguien la usó en ese firmware;
*sin probar* = escrito a partir del código del firmware y de árboles simulados.

| Firmware | Instalar la app | Dónde van los cores de enlace | Estado |
|---|---|---|---|
| **muOS** | Copia `PixelTether-v0.10.28.muxapp` a la SD (carpeta `ARCHIVE`) y después *Aplicaciones > Archive Manager* para instalarlo. | `/opt/muos/share/core`, más un manifiesto de cores de muOS para que el core salga en la lista | informe de campo (RG35XX-H) |
| **ArkOS** | PortMaster: copia `pixeltether.zip` a `/roms/ports/PortMaster/autoinstall/` (o `/roms2/...` con dos tarjetas) y abre PortMaster; o descomprímelo en `/roms/ports/`. | `/home/ark/.config/retroarch/cores` (`retroarch32` en sistemas de 32 bits), y además se añaden a la lista de cores de EmulationStation (sin cambiar tu core por defecto; reinicia EmulationStation para elegir `snes_pixeltether`, `nes_pixeltether`, etc.) | sin probar |
| **dArkOS** | como ArkOS | como ArkOS (elige el bloque `/roms/snes` que corresponde cuando hay dos sistemas llamados `snes`) | informe de campo (RG353V) |
| **ROCKNIX** | PortMaster: `pixeltether.zip` a `/storage/roms/ports/PortMaster/autoinstall/`, o descomprímelo en `/storage/roms/ports/`. | `/storage/cores` (RetroArch los carga por la superposición `/tmp/cores`) | sin probar |
| **Knulli** | PortMaster (actívalo en los ajustes del equipo): `pixeltether.zip` a `/userdata/roms/ports/PortMaster/autoinstall/`, o descomprímelo en `/userdata/roms/ports/`. | `/userdata/system/pixeltether/cores`, montados sobre la carpeta de cores de solo lectura al arrancar (bloque marcado y desmontable) | informe de campo (Miyoo Flip) |
| **AmberELEC** | como ROCKNIX (`/storage/roms/ports/`) | `/storage/cores` (por `/tmp/cores`) | sin probar |
| **UnofficialOS** | como ROCKNIX (`/storage/roms/ports/`) | `/storage/cores` (por `/tmp/cores`); sus nombres de emulador no están verificados | sin probar |
| **Otro firmware con PortMaster / a mano** | Descomprime `pixeltether.zip` en la carpeta de ports (contiene `PixelTether.sh` y `pixeltether/`) y abre *PixelTether* desde Ports. | Si la app no encuentra la carpeta de cores, usa los zip de cores: copia `aarch64/` (RetroArch de 64 bits) o `armhf/` (32 bits) `*_pixeltether_libretro.so` y el archivo `.info` a la carpeta de cores de RetroArch. | sin probar |

Después de instalar los cores, elígelos en RetroArch (*Cargar núcleo* o *Asociar núcleo*) — o, en **ArkOS / dArkOS**,
reinicia EmulationStation y elige `snes_pixeltether`, `nes_pixeltether`, `neogeo_pixeltether`, etc. en la opción de
core del sistema o del juego (si una actualización del firmware reescribe `es_systems.cfg`, *Reparar cores* vuelve a
añadir las entradas).

**Nombres de cores y saves:** instalados como archivo propio, los cores se llaman
**gpSP PixelTether** y **Gambatte PixelTether**, así RetroArch mantiene sus opciones, ajustes y carpetas de saves y
estados aparte de los cores originales. Con *ordenar saves por núcleo* activado en RetroArch, si la carpeta nueva no
tiene el save del juego pero la vieja con el nombre original (`gpSP` / `Gambatte`) sí, el core lo **copia** solo
(nunca lo mueve ni sobrescribe). **Cores > Reemplazar cores del sistema** es la alternativa que cambia los archivos gpSP
/ Gambatte del sistema (con una copia que puedes restaurar); un archivo original reemplazado conserva su nombre original
(`gpSP` / `Gambatte`) y nada tuyo se mueve. Para revisar los permisos de la consola: *Configuración y estado > Permisos
y compatibilidad*.

### Ayuda a que PixelTether funcione en más consolas
Por ahora PixelTether solo se está probando en tres consolas reales, así que los informes desde consolas reales son
la mejor ayuda posible.

**Envío rápido con QR (v0.9.1):** después de *Configuración y estado > Diagnóstico*, si la consola tiene internet, la
app pregunta si quieres subirlo. Si dices que sí, muestra un **código QR**: escanéalo con tu celular y GitHub abre una
publicación ya rellenada en las discusiones **Diagnósticos** (necesitas una cuenta de GitHub). La publicación lleva solo
un resumen corto y anónimo (sin MAC, IP, nombres de red, de equipo ni de usuario); el archivo completo
`pixeltether-diag.txt` queda en la consola.

También puedes **dejar un comentario en el [hilo de informes de compatibilidad](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1)** (fijado), o [abrir un informe de compatibilidad](../../issues/new?template=compatibility-report.md). Todos los informes llevan la
etiqueta [compatibility](../../issues?q=label%3Acompatibility).

Cuéntanos:
- el modelo de tu consola, y el firmware y su versión;
- qué probaste (Wi-Fi Escuchar / Buscar, Cable dar / recibir, LAN) y qué consola estaba al otro lado;
- qué pasó.

Adjunta estos archivos de `ports/pixeltether/`:
- `pixeltether-diag.txt` (*Configuración y estado > Diagnóstico > Guardar informe completo*, o el port independiente **PixelTether Diagnostics**);
- `pixeltether.log`
- `backend.log`
- `log.txt`

Si el problema pasó dentro de un juego, activa *PixelTether: Write Logs* en las opciones del core, repítelo y adjunta también `pixeltether-logs/core-gpsp.log` o `core-gambatte.log` de la
carpeta de ROMs de las dos consolas (ver [Solución de problemas: registros de los cores](#solución-de-problemas-registros-de-los-cores)).

El informe de diagnóstico está anonimizado (se quitan MAC, IP, nombres de redes Wi-Fi, números de serie y
nombres de equipo y de usuario). Los logs no se filtran igual, así que revísalos antes de publicarlos. Puedes
borrar cualquier dato que no quieras hacer público.

Consolas de las que ya tenemos informes de campo:

| Consola | Firmware | Estado |
|---|---|---|
| Anbernic RG353V | dArkOS | informes de campo recibidos, pruebas en curso |
| Miyoo Flip | Knulli | informes de campo recibidos, pruebas en curso |
| Anbernic RG35XX-H | muOS | informes de campo recibidos, pruebas en curso |

### La app

<p align="center">
  <img src="docs/screenshots/es_usb.gif" width="400" alt="Animación USB Direct">
  <img src="docs/screenshots/es_wifi.gif" width="400" alt="Animación Wi-Fi Direct">
</p>
<p align="center">
  <img src="docs/screenshots/es_menu.gif" width="400" alt="Animación del menú principal">
</p>

*USB Direct: dos consolas esperan el cable y se unen al conectarlo · Wi-Fi Direct: *Buscar salas*, las salas
aparecen como Pixelthes flotando, unirse a una, conectado · Menú principal: las listas largas siguen bajando.*
Estas animaciones las dibuja el código real de la interfaz (`ui/view.py`) a 640x480 con una conexión **simulada**
([`tools/render_gifs.py`](src/app/pixeltether/tools/render_gifs.py)); no son grabaciones de una consola real.
La misma interfaz se adapta a cualquier pantalla de 320x240 a 1920x1080, en español o inglés.

**Controles:** **cruceta** mueve · **A** (o START) elige · **B** vuelve atrás (en el menú principal: salir) · **SELECT + START** pregunta si salir.
La barra de abajo siempre muestra los botones que funcionan en esa pantalla. Si una lista no cabe, aparecen una
barra de desplazamiento y flechas que parpadean: sigue bajando.

### Cómo se usa

**1. Instala la app en las dos consolas.**
PortMaster → copia `pixeltether.zip` a la carpeta de autoinstalación de PortMaster (o instálalo desde PortMaster);
muOS → instala el `.muxapp` desde Aplicaciones → Archive Manager. **Si también usas SP Kit: después de añadir
cores, ábrelo y pulsa *Instalar marcos*. Ninguna de las dos apps necesita a la otra.**

**2. Instala los cores de enlace (una vez, en las dos consolas).**

<img align="right" src="docs/screenshots/es_install_cores.png" width="280" alt="Instalar cores">

Abre **PixelTether** → **Cores**. La app copia los cores gpSP y Gambatte PixelTether junto
a los cores de RetroArch (instalados como archivos propios, se llaman **gpSP PixelTether** y
**Gambatte PixelTether**, con opciones y carpetas de saves por core aparte; los saves de la carpeta antigua con el nombre
original se copian, nunca se mueven ni sobrescriben). En **ArkOS / dArkOS**, instalar un core de enlace lo añade además a
la lista de cores de EmulationStation (sin cambiar tu core por defecto; reinicia EmulationStation para elegir
`snes_pixeltether`, etc.). Alternativa, en la misma pantalla: **Reemplazar cores del sistema** busca los cores
gpSP/Gambatte del sistema en cualquier partición y los reemplaza, manteniendo su nombre original y guardando una copia
que puedes devolver cuando quieras con **Restaurar cores del sistema**. Si ya son los nuestros responde *"Cores ya
instalados."*
Cada instalación, actualización e inicio de la app borra además **copias sobrantes de versiones
anteriores de PixelTether** (una carpeta de info antigua, otra carpeta de cores, temporales de una instalación
interrumpida, copias de cores en el `.bak` del actualizador), así que no quedan copias duplicadas de PixelTether. Solo
se borran archivos que se demuestra que son nuestros (nuestros nombres de archivo y la marca
PixelTether dentro); los cores del sistema y los ajenos nunca se tocan, y cada borrado queda en `cores.log`.
*Diagnóstico* muestra **Cores instalados: N** y lista cualquier duplicado que encuentre.
Cada core tiene además **su propia versión** (*"Cores: gpSP 2.3.14 OK / Gambatte 1.4.1 OK"* en *Configuración y
estado*). *Buscar actualización* encuentra también versiones nuevas de todos los cores (gpSP, Gambatte,
NES, SNES, Neo Geo, N64 y PS1) y descarga **solo los cores que cambiaron** con las
mismas comprobaciones que las actualizaciones de la app; un core modificado o dañado (o una entrada perdida de
EmulationStation en ArkOS / dArkOS) se arregla con **Reparar cores**. Los releases de cores son pre-releases aparte en
GitHub (`gpsp-v…`, `gambatte-v…`, `nes-v…`, `snes-v…`, `neogeo-v…`, `n64vk-v…`, `n64gl-v…`, `psxvk-v…`, `psxgl-v…`).
<br clear="right">

**3. Conecta las dos consolas** (el mismo método en las dos):

| Método | Mejor para | Cómo |
|---|---|---|
| **Cable** (USB-C) | menor latencia | **Cable** en las dos, y luego los 3 pasos de abajo. Los cables solo de carga no sirven. **Nunca conectes dos puertos que estén dando energía.** |
| **Wi-Fi Direct** | por defecto, sin router | Abre **Wi-Fi** en las dos consolas. En una elige **Crear sala**: espera mostrando *"Esperando... soy &lt;nombre&gt;"* (Pixelthe mira a los lados) hasta que la otra se una o pulses **B**. En la otra elige **Buscar salas**: las salas de consolas cercanas y las salas de celular Android (**Servidor Android**) aparecen como Pixelthes flotando, uno por sala; elige **Unirse a &lt;nombre&gt;**. La sala pregunta *"&lt;nombre&gt; quiere enlazarse. ¿Aceptar? A=Sí B=No"*. **Sí** las enlaza (aceptar es el consentimiento; la clave de sesión se sigue acordando con el emparejamiento autenticado); **No** muestra *"&lt;nombre&gt; rechazó el enlace"* en la otra; sin respuesta en 60 s: *"&lt;nombre&gt; no respondió"* (en salas del celular, el mensaje también recuerda revisar que *PixelTether Room* siga abierta y que el ahorro de batería no la haya pausado). Sin códigos que escribir. Las radios que no pueden crear un punto de acceso muestran *"Este chip solo puede unirse"* y van directas a **Buscar salas**. (Las salas de consola usan **2,4 GHz, canal 6** por fiabilidad; el país Wi-Fi ya no afecta a las salas.) |
| **SoftAP** (punto de acceso local) | sin Wi-Fi Direct | Consola 1: **Iniciar SoftAP (anfitrión)**. Consola 2: **Unirse al SoftAP de la otra consola**. |
| **LAN** | misma Wi-Fi de casa | **Iniciar conexión LAN** en las dos. |

R36S: no tiene Wi-Fi integrado. Para enlazar por Wi-Fi necesita un adaptador Wi-Fi USB en su puerto OTG (ver *R36S* más abajo).

**Modo de conexión.** En cuanto dos consolas se enlazan por Wi-Fi, cada una pregunta su modo: **Normal** (sin
cambios), **Optimizado** (por defecto: primero los paquetes del juego, sin búsquedas de fondo, ahorro de energía del
Wi-Fi intacto) o **Turbo** (además quita el ahorro de energía: más batería, se restaura al desconectar). **B deja el
modo marcado.** Con USB no se pregunta.

**Sección Wi-Fi.** *Configuración y estado > Wi-Fi*: enciende o apaga el Wi-Fi, mira la red actual (nombre, IP,
señal), **Buscar redes** (la más fuerte primero, con candado, barras de señal y banda) y conéctate. Las redes con
contraseña abren un **teclado en pantalla** (la cruceta mueve, A escribe, B borra, X muestra / oculta la contraseña, Y
cambia abc / ABC / 123 / #+=, Start confirma, Select cancela). Redes ocultas: *Otra red...*. **Olvidar red** borra una
guardada. Las redes se guardan como lo hace el propio firmware (NetworkManager, ConnMan, iwd o wpa_supplicant), así
que la configuración Wi-Fi del sistema las ve; la contraseña nunca aparece en una línea de comandos ni en un registro.
La red elegida aquí es a la que vuelve la consola después de una sala. Donde la herramienta Wi-Fi del firmware no está
soportada, la pantalla dice *"Usa la configuración Wi-Fi de tu sistema"*.

**Salas Wi-Fi y banda (v0.8.4).** Las salas Wi-Fi entre consolas usan siempre **2,4 GHz (canal 6)** para que cualquier
consola pueda verlas y unirse sin problemas, sin depender de límites de radio ni del país Wi-Fi. *Buscar salas* escanea
todas las bandas que soporte tu radio (así también encuentra salas de celular Android en 5 GHz). La opción *Banda Wi-Fi*
en *Configuración y estado > Wi-Fi* (y la lista opcional de países ordenada por código ISO en *Wi-Fi > Avanzado > País
Wi-Fi*) aplica ahora solo a otros enlaces, no a las salas de consola.

<p align="center">
  <img src="docs/screenshots/v082/640x480_es_wifi_room_host.png" width="260" alt="Sala esperando: Pixelthe mira a los lados">
  <img src="docs/screenshots/v082/640x480_es_wifi_rooms_found.png" width="260" alt="Salas encontradas, un Pixelthe flotando por sala">
  <img src="docs/screenshots/es_pairing.png" width="260" alt="Código de emparejamiento">
  <img src="docs/screenshots/es_usb_connected.png" width="260" alt="USB Direct conectado">
</p>
<p align="center"><i>Sala esperando · salas encontradas · código de emparejamiento · USB Direct conectado</i></p>
<p align="center">
  <img src="docs/screenshots/v082/640x480_es_link_mode_popup.png" width="260" alt="Ventana de modo de conexión tras enlazar por Wi-Fi">
  <img src="docs/screenshots/v082/640x480_es_wifi_rooms_bands.png" width="260" alt="Salas con su banda">
  <img src="docs/screenshots/v082/640x480_es_tools_band_region.png" width="260" alt="Fila de banda Wi-Fi, 5 GHz no permitido aquí">
</p>
<p align="center"><i>Modo de conexión · salas con su banda · banda Wi-Fi (5 GHz no permitido en esta región)</i></p>

#### Uso del cable

> [!WARNING]
> **ADVERTENCIA: no conectes un puerto OTG con otro puerto OTG.** Ambas consolas pueden dar energía a la vez y esto
> puede dañar los dos puertos. Conecta siempre OTG → puerto DC (carga), o usa un adaptador OTG solo en un lado.

<p align="center">
  <img src="assets/cable-otg-dc.gif" width="420" alt="Dos Pixelthe: el OTG da energía al DC; OTG con OTG tachado">
</p>

Conecta un cable USB-C desde el puerto OTG de una consola al puerto de carga/DC de la otra (consolas de dos puertos
como RG353V / RG35XX-H). Si las dos consolas tienen un solo puerto, usa un adaptador OTG en una de ellas.

**Si un extremo va al puerto DC (carga) de una consola, el otro debe ir al puerto OTG de la otra consola.**
También puedes usar un adaptador OTG con un cable USB-A a USB-C: el adaptador OTG (lado USB-A) va en el puerto OTG; el
extremo USB-C del cable va en el puerto DC (carga) de la otra consola.

1. En las dos consolas abre **Cable → Cable USB**. Cada vez aparece una ventana de aviso corta con un Pixelthe
   asustado (nunca OTG con OTG): pulsa **A** para seguir o **B** para volver. No hay preguntas sobre papeles: la pantalla dice
   *"Esperando a la otra consola…"* y, cuando las consolas se ven, muestra el papel de esta consola como simple
   información (*Dando energía* o *Recibiendo energía*). La consola con el cable (o el adaptador) en su puerto OTG da
   la energía.
2. Espera a *Conectado*. Desenchufar y volver a enchufar reconecta solo; puedes enchufar el cable antes o después de
   abrir Cable.

Si no se detecta nada en 15 s la pantalla da una pista (puertos, cable de datos, no solo de carga).
**Nunca uses un cable USB-A a USB-A.** Los cables solo de carga no sirven. *Avanzado (diagnóstico)* en la pantalla de
Cable permite elegir a mano el papel de energía; no hace falta para el uso normal.

**Si el cable se corta una y otra vez** (enlaza, se corta a los pocos segundos y vuelve a pasar), invierte el
sentido: conecta el puerto DC de esta consola al puerto OTG de la otra, para que la otra dé la energía. Algunas
consolas no pueden alimentar a otra mientras esta carga su batería. PixelTether detecta este patrón y lo avisa en la
pantalla de Cable.

| Consola | Puertos (hasta donde sabemos) |
|---|---|
| RG353V / RG353VS | El puerto OTG da o recibe datos; el DC solo carga. El cable desde el OTG de la otra consola va al OTG de la RG353V, o el OTG de la RG353V da energía al DC de la otra. |
| RG35XX-H | DC (carga) y OTG. OTG de la consola que da energía → DC de la otra. |
| TrimUI Brick | Puertos Bottom y Top: uno carga (DC), el otro es OTG. OTG → puerto de carga de la otra consola. |
| TrimUI Smart Pro | Charging y Other: "Other" es el puerto OTG. |
| R36S (y clones) | Usa solo su puerto OTG. Funciona cuando da energía (OTG → puerto de datos/carga de la otra consola). Su puerto DC no sirve para enlazar (solo carga, sin datos USB). Las etiquetas y la posición izquierda/derecha cambian según el lote: revisa la marca. |
| Consolas de un solo puerto (RG35XX Plus / 2024 / SP, RG28XX, RG40XX, ...) | Un solo puerto USB-C: usa un adaptador OTG en una consola (dos consolas de un solo puerto), o conecta su puerto al OTG de una consola de dos puertos. |

Si PixelTether ve que entra energía por su puerto OTG cuando iba a darla, se detiene y lo indica. Los datos de
puertos de los equipos muOS vienen de la documentación de Device Link de muOS.

> [!WARNING]
> **R36S.** Su puerto DC solo carga, su puerto OTG lleva los datos y no tiene controlador Type-C, así que no puede
> negociar quién da energía. Por cable **la R36S debe dar energía**: puerto OTG de la R36S → puerto DC de la otra
> consola. Recomendado: un adaptador OTG + un cable USB-A a USB-C (ese cable lleva el pull-up estándar que espera el
> chip Type-C de la otra consola). Esta cadena **aún no se ha probado en una R36S real**. **R36S ↔ R36S por cable no
> es posible** (las dos solo podrían dar energía; OTG ↔ OTG puede dañar los puertos). La R36S no tiene Wi-Fi
> integrado: el Wi-Fi necesita un adaptador Wi-Fi USB en el puerto OTG. Es la única forma de enlazar dos R36S (un
> adaptador cada una). El puerto OTG lleva el cable de enlace o el adaptador Wi-Fi, no los dos a la vez. En una R36S
> la app lo muestra antes de empezar por cable, y la opción de Cable pasa a ser *Cable USB (esta consola da energía)*.
> Resumen: [⚠️ ADVERTENCIA: USUARIOS DE R36S](#advertencia-r36s).

> [!WARNING]
> **Consolas RK3326 con puerto de cableado heredado** (tipo R36S, familia RG351, ODROID-GO Advance / Super, RGB10 /
> RGB20 / RK2020, K36, MagicX XU10 y clones). Estos puertos no negocian USB-C (no tienen controlador CC): dos de ellas
> conectadas puerto a puerto pueden dar 5 V las dos, lo que **posiblemente queme los puertos**. Entre dos de ellas usa
> Wi-Fi (un adaptador USB en cada una si hace falta). Por cable, solo hacia una consola con entrada DC / USB-C propia,
> dando energía la consola RK3326. PixelTether reconoce esta familia con datos de hardware de solo lectura (device tree,
> controlador USB, drivers Type-C / TCPC): el icono Cable muestra entonces una insignia ⚠, la pantalla y la ventana de
> Cable avisan, y *Diagnóstico* muestra **Tipo de puerto: cableado heredado (sin controlador CC)** (o *USB-C con
> negociación*). Una consola cuyo puerto se detecta como USB-C con negociación nunca se marca.

<p align="center">
  <img src="docs/screenshots/v082/320x240_es_cable_popup_r36s.png" width="320" alt="Ventana del cable de la R36S a 320x240">
  <img src="docs/screenshots/v082/640x480_es_cable_popup_otg.png" width="320" alt="Aviso OTG con OTG a 640x480">
</p>

| R36S | |
|---|---|
| Cable a otra consola | Sí: la R36S da energía (su OTG → el DC de la otra). Sin probar en una R36S real. |
| R36S ↔ R36S por cable | No (las dos darían energía; riesgo de daño). |
| Wi-Fi con adaptador USB | Sí, adaptador en el puerto OTG (sin cable a la vez). |
| R36S ↔ R36S por Wi-Fi | Sí, un adaptador Wi-Fi USB en cada una. |

> **Seguridad: nunca conectes dos puertos que estén dando energía.** Si los dos la dan, la app avisa y vuelve a modo
> receptor. Desenchufar y volver a enchufar reconecta solo (hot-plug).

Las direcciones del cable son link-local `169.254.N.1` / `.2`, el mismo esquema que usa muOS.

#### Cómo conectar con una consola muOS

muOS tiene su propio enlace USB, **Device Link**. PixelTether funciona con él de dos maneras.

**A. muOS ↔ muOS (solo cable; la app solo hace falta para instalar los cores)**

1. En las dos consolas, instala los cores una vez: abre **PixelTether → Cores → Instalar / actualizar cores**.
2. En las dos: **Configuración → Conectividad → Direct Link → "USB Cable" = Activado**.
3. Conecta un cable USB-C **de datos** entre los puertos USB de las dos consolas. muOS decide quién da energía.
4. Espera a que muOS muestre el enlace como emparejado. Opcional: abre **PixelTether → Configuración y estado** para ver *"Enlace USB: muOS Device Link"*.
5. Abre el juego en las dos. GBA usa el core gpSP con el enlace activado; GB/GBC usa Gambatte con *Direct Link* elegido en las opciones del core.
   Se encuentran solas (gpSP busca unos 10 s; Gambatte reintenta cada 2 s).

En este modo solo-cable los cores usan una clave derivada de las dos direcciones del enlace: protege la integridad, no es un secreto.

**B. Cualquier otra consola (ArkOS / dArkOS / ROCKNIX / Knulli / ...) ↔ muOS (en pruebas)**

PixelTether incluye una implementación independiente (clean-room) del protocolo USB de Device Link para firmwares que no son muOS.

1. Consola muOS: activa Direct Link **"USB Cable"** como en A2 y ten instalados los cores de PixelTether.
2. Otra consola: abre **PixelTether → Cable → Cable USB**. Usa su propio gadget FunctionFS, nunca el de muOS, y
   sigue al cable para decidir quién da energía.
3. Enchufa el cable. PixelTether no controla la lógica de roles de muOS y no hemos verificado en hardware qué lado elige
   muOS, así que no podemos prometer que muOS sea anfitrión por sí solo. Si tras unos 10 s no pasa nada, pulsa **Dar energía**
   en la consola que no es muOS, pero solo si su indicador muestra "sin energía" y no entra nada: entonces pasa a ser el
   anfitrión USB y busca la consola muOS. Si ya entra energía, PixelTether se niega a darla.
4. Cuando muestre *Conectado*, inicia el juego en las dos como en A5.

Si PixelTether no está abierto en la consola muOS, la otra consola reconoce sola el Device Link normal de muOS (sus
balizas de enlace y ninguna respuesta de PixelTether durante unos 8 s) y muestra *"Enlazada con muOS (Device Link)"*
sin pantalla de emparejamiento. Para jugar en enlace GB/GBA la consola muOS debe usar los cores de PixelTether (los
instala el `.muxapp` de PixelTether). Si PixelTether también está abierto en la consola muOS, se usa el emparejamiento
normal.

Requisitos en la otra consola: TUN más FunctionFS (para recibir) o acceso a USB host (para dar energía). **Configuración y estado →
Permisos y compatibilidad** indica si "muOS Device Link" es compatible.

**C. Solución de problemas**
- Los cables solo de carga no sirven.
- Usa el puerto OTG / de datos.
- Si dice *"Device Link está apagado"*, activa **USB Cable** en muOS.
- Nunca conectes dos puertos que estén dando energía.
- Si falla, abre **Configuración y estado → Diagnóstico → Guardar informe completo** (o ejecuta *PixelTether
  Diagnostics* desde Ports) y adjunta `pixeltether-diag.txt` cuando abras un issue. El informe está anonimizado
  (sin MAC, IP, nombres de redes Wi-Fi, números de serie ni usuarios) y se puede compartir.

**La app.** El menú principal es una cuadrícula: **Wi-Fi, Cable, AP y LAN, Configuración y estado, Cores, Salir**, con iconos animados.
Pulsa **Y** para cambiar el idioma entre inglés y español. Tu consola recibe un nombre divertido al azar
("Tu consola se llama blue123"); usa **Nuevo nombre de consola** para otro. Los controles siguen el mapeo SDL de PortMaster
sin pregunta en el primer uso (la calibración es opcional). La app escribe un registro real, `pixeltether.log`.

**4. Revisa el enlace (opcional).** **Estado de la conexión** muestra el tipo de enlace, el nombre de la otra
consola, la latencia y la señal, y que la *Protección Cable Link* está activada. Mientras no hay enlace, Pixelthe
te saluda ahí (*"¡Hola, soy Pixelthe! Aún sin enlace."*).

**5. Sal de la app sin cortar el enlace:** **Salir manteniendo la conexión** (última opción del menú principal) y
abre tu juego en RetroArch con el core PixelTether.

<p align="center">
  <img src="docs/screenshots/es_status.png" width="300" alt="Estado de la conexión">
  <img src="docs/screenshots/es_main_end.png" width="300" alt="Salir manteniendo la conexión">
</p>

**6. En el juego:** pulsa **R2** en ambas consolas (en todos los cores de PixelTether) para iniciar, cancelar o terminar
el enlace — o usa las Opciones del core a mano (**GBA:** *Quick Menu → Opciones del core → Link Cable Mode → Two local
GBAs*; **GB/GBC:** *Opciones del core → Direct Link Auto*). Mantén **L2** para avance rápido cuando no hay enlace. En GBA
de consola a consola, los dos jugadores necesitan el juego, o el dueño puede permitir enviarlo (*Estado de la conexión →
Permitir enviar mi juego a la otra consola*); la consola que lo recibe lo guarda solo en memoria y lo descarta al
terminar el enlace.

**7. ¡A jugar!** Para terminar, abre el menú de RetroArch (el enlace termina en las dos consolas) o elige **Desconectar** en la app.

Opcional: *Opciones del core → Cable Link Input Buffer* (0–3 frames o *Automatic*). Más alto = más fluido con
mala conexión; más bajo = menos retardo. Por defecto: 2 (Equilibrado).

### Cómo usar los cores de enlace

> Nota honesta: este flujo sigue el código actual de los cores; **no todos los pasos se han probado en consolas reales**. Los menús de
> abajo son ilustraciones propias, dibujadas con el estilo pixelado de PixelTether (no son capturas reales).

**Primero conecta las consolas** con PixelTether (**Wi-Fi**, **Cable** o **AP y LAN**), o usa muOS Device Link.
Después inicia el juego en RetroArch con el core de PixelTether en **ambas** consolas.

**GBA (gpSP)**

<p align="center">
  <img src="docs/screenshots/cores/es/gpsp_options.png" width="420" alt="Opciones del core de gpSP con Start Link Connection resaltado">
  <img src="docs/screenshots/cores/es/gpsp_connect.gif" width="420" alt="Dos consolas enlazándose: espera, recepción del juego, enlazadas">
</p>

1. Abre **Menú rápido > Opciones del core**. Los cuatro primeros elementos son, en orden: **Start Link Connection**,
   **Link Cable Mode**, **Cable Link Input Buffer** y **Share my ROM for the link** (en el core aparecen con estos
   nombres en inglés).
2. Pon **Link Cable Mode** en **Two local GBAs** (es el modo de PixelTether; *Automatic* es el netplay normal de RetroArch y
   *Disabled* apaga el enlace). Si lo pones antes de abrir el juego, el juego busca la otra consola por sí solo unos
   10 s sin congelarse.
3. En la primera consola, cambia **Start Link Connection** (el valor *Press Left/Right to connect* pasa a *Connect now*).
   Esta consola **se congela** y muestra *Waiting for the other console...*. Espera sin límite de tiempo hasta que la
   otra consola elija también Start Link Connection o canceles. Si PixelTether aún no ha conectado las dos consolas, el
   mensaje empieza por *Aún no hay enlace: conecta primero ambas consolas en PixelTether* (*No link yet: connect both
   consoles in PixelTether first*); el core vuelve a comprobarlo cada segundo, así que puedes conectar en PixelTether
   mientras espera.
4. En la segunda consola, cambia también **Start Link Connection**.
5. Si la segunda consola no tiene el juego, la primera se lo envía (**Share my ROM for the link**, activado por
   defecto). Va solo a la RAM de la otra consola y nunca se guarda; verás *Receiving game from the other console... NN%*.
6. Cuando ambas están listas se comprueba el juego, se intercambian los estados de las dos GBA (incluida la memoria de
   guardado) y **ambas consolas continúan en el mismo fotograma**, enlazadas.
7. Para cancelar mientras esperas, cambia **Start Link Connection** otra vez (*Link cancelled*). Cambiar **Link Cable
   Mode** a otro valor distinto de *Two local GBAs*, reiniciar o cargar un estado también cancela la espera, y el juego
   continúa al instante.

**Atajo: R2 (R3 en N64 y PS1).** En N64 y PS1, donde L2 y R2 son botones del juego, el botón del enlace es **R3**. En los demás (gpSP para GBA, Gambatte para
GB/GBC y los cores de enlace de NES / SNES / Neo Geo; gpSP/Gambatte 1.2.0+, cores de enlace 1.1.0+), **R2** es el botón
del enlace (*Link: start / cancel / end* en la lista de controles de RetroArch). Todo lo que se dice abajo de R2 vale
para R3 en N64 y PS1.
- **R2 sin enlace** hace por ti los pasos 2-3: pone *Two local GBAs* (gpSP) o *Direct Link Auto* (Gambatte) si hace
  falta, inicia la conexión y el juego se pausa mientras espera (*Esperando a la otra consola... R2 = cancelar.*).
  Pulsa R2 también en ella.
- **R2 mientras esperas** cancela la espera (*Enlace cancelado*); el juego continúa al instante.
- **R2 con el enlace activo** lo cierra limpiamente en **las dos** consolas (*Cable Link desconectado. Funciones normales
  restauradas.*). Si fue R2 quien cambió el modo de enlace, vuelve el valor anterior.
Cada pulsación es una sola acción (mantener R2 no hace nada más).

**L2 = avance rápido mientras se mantiene pulsado (solo sin enlace).** Mantener **L2** activa el avance rápido solo
cuando no hay enlace. Mientras el enlace se está iniciando o está activo, el avance rápido queda apagado y el atajo
propio de avance rápido de RetroArch queda bloqueado; vuelve cuando termina el enlace. *(Actualiza las dos consolas: los
cores anteriores — hasta gpSP/Gambatte 1.1.x y cores de enlace 1.0.x — siguen usando L2. Las versiones mezcladas siguen
enlazando; solo cambia el botón en cada consola.)*

<p align="center">
  <img src="assets/l2-ingame.gif" width="420" alt="Dos Pixelthe en el juego: R2 en las dos, espera y enlace">
</p>

Opcional: **Cable Link Input Buffer** (0-3 o *Automatic*, por defecto 2). Menos es más reactivo pero necesita una mejor red.

<p align="center">
  <img src="docs/screenshots/cores/es/gpsp_cancel.png" width="420" alt="Enlace cancelado">
</p>

**GB / GBC (Gambatte)**

<p align="center">
  <img src="docs/screenshots/cores/es/gambatte_options.gif" width="420" alt="Show Game Link Settings y después Game Link Mode en Direct Link Auto">
</p>

1. Abre **Menú rápido > Opciones del core** y pon **Show Game Link Settings** en *enabled*; después **vuelve a abrir el
   Menú rápido**.
2. Pon **Game Link Mode** en **Direct Link Auto**. Conecta al elegirlo, o al cargar el juego si ya estaba puesto.
3. Cada consola necesita **su propia copia del juego**. Cuando las dos consolas usan cores v0.8.1+ (Gambatte 1.0.0+)
   comparan sus juegos (SHA-256): si son distintos, las dos muestran *La otra consola está ejecutando otro juego:
   &lt;nombre&gt;* (el enlace no se corta: algunos juegos intercambian con su versión hermana). Un core Gambatte v0.8.0
   al otro lado sigue enlazando; solo se salta esta comprobación.
4. Si la otra consola no responde en unos 20 s con una conexión de PixelTether, cambia el modo a otro valor y vuelve a
   ponerlo para reintentar (o pulsa **R2**: mientras R2 espera sigue reintentando hasta que la otra consola responda o
   pulses R2 otra vez). Con muOS Device Link reintenta solo cada 2 s.
5. **Infrarrojo GBC (Gambatte 1.1.0+):** en las opciones *Game Link* puedes activar **Infrarrojo (GBC)** junto con
   **Cable de enlace (PixelTether)** o en su lugar, usando la misma conexión.

**Otros cores de enlace (NES / SNES / Neo Geo, instalados con *Buscar actualización*):** *PixelTether Link
(FCEUmm)*, *PixelTether Link (Snes9x)* y *PixelTether Link (FBNeo)* envuelven el core original en lockstep para 2
jugadores (anfitrión = Jugador 1, invitado = Jugador 2, misma ROM requerida; Neo Geo requiere tu propio `neogeo.zip`,
nunca incluido). Usa **R2** para iniciar, cancelar o terminar el enlace y mantén **L2** para avance rápido sin enlace;
el archivo `.srm` del invitado permanece congelado e intacto durante el enlace. *Evidencia: NES/SNES probados en PC (y
NES en arm64 bajo QEMU) con ROMs homebrew; Neo Geo probado en PC solo con un core sustituto (sin probar con FBNeo ni con
juegos reales de Neo Geo).*

**N64 y PS1 (Vulkan u OpenGL, 1.6.6):** se juegan solos o en enlace: el mismo juego en las dos consolas, 2 jugadores, hasta 4 con una sala del celular.
Pulsa **R3** en las dos. PS1 Vulkan y PS1 OpenGL enlazan entre sí. N64 necesita consolas de 64 bits, y la misma GPU y driver en las dos salvo que ambas usen
*Fast* ([qué juegos lo necesitan igualmente](docs/VULKAN-CORES.md#link-play-and-gpus)). Ahí L2 es un botón del juego, no avance rápido. *El enlace solo se ha probado en PC y bajo QEMU.*

**Wireless Adapter de GBA (gpSP 1.1.0+):** pon *Link Cable Mode* en **Two local GBAs (Wireless Adapter)** en ambas
consolas para enlazar dos GBA por Wireless Adapter sobre la misma sesión determinista (*probado en PC y arm64 bajo QEMU
con ROMs de prueba homebrew; juegos comerciales sin probar*).

**Mensajes que puedes ver (gpSP)**

| Mensaje (en inglés si RetroArch está en inglés) | Qué significa |
|---|---|
| Esperando a la otra consola... Elige Start Link Connection o pulsa R2 también en ella. R2 = cancelar. *(Waiting for the other console... R2 = cancel.)* | Esta consola está congelada hasta que la otra elija también *Start Link Connection* (o pulse R2). Pulsa R2 o cambia la opción otra vez para cancelar. |
| Aún no hay enlace: conecta primero ambas consolas en PixelTether. Esperando... *(No link yet: connect both consoles in PixelTether first.)* | Sigue esperando, pero aún no hay conexión de PixelTether (ni muOS Device Link). Conecta ambas consolas en la app PixelTether; la espera continúa sola. |
| No se pudo iniciar Cable Link. Reintentando... *(Cable Link could not start. Trying again...)* | Falló un intento de inicio (por ejemplo, un tiempo de espera); la consola sigue esperando y lo vuelve a intentar. |
| El juego de la otra consola no está disponible en esta. *(The other game is not available on this console.)* | El juego de la otra consola no está aquí y compartir la ROM está desactivado. La espera termina y el juego continúa. |
| Recibiendo juego de la otra consola... NN% *(Receiving game...)* | La otra consola no tenía el juego; se le envía solo a la RAM. |
| Enlace cancelado *(Link cancelled)* | Pulsaste R2 o cambiaste la opción otra vez mientras esperabas. |
| Primero pon Link Cable Mode en Two local GBAs *(Set Link Cable Mode to Two local GBAs first)* | *Link Cable Mode* no está en *Two local GBAs*. |
| Ya conectado *(Already linked)* | El enlace ya está en marcha. |

**Mensajes que puedes ver (Gambatte)**

| Mensaje (en inglés si RetroArch está en inglés) | Qué significa |
|---|---|
| Esperando a la otra consola... Pulsa R2 también en ella. R2 = cancelar. | Pulsaste R2: el juego está en pausa hasta que la otra consola enlace. R2 otra vez cancela. |
| Enlace cancelado. | Pulsaste R2 otra vez mientras esperabas. |
| La otra consola está ejecutando otro juego: &lt;nombre&gt; | Los dos cores son v0.8.1+ (Gambatte 1.0.0+) y el SHA-256 de los dos juegos es distinto. El enlace sigue. |

**Reglas de la sesión.** Mientras el enlace se está iniciando o está activo, **el avance rápido queda apagado y el
atajo propio de avance rápido de RetroArch queda bloqueado** (vuelve al terminar el enlace). **Guardar y cargar estados, reinicio, trucos, rebobinado y cámara
lenta están apagados durante el enlace**; sin enlace funciona todo. Abrir el menú o pausar termina la sesión en las dos
consolas. Actualiza las dos consolas: los cores anteriores (hasta gpSP/Gambatte 1.1.x y cores de enlace 1.0.x) siguen
usando L2. Las versiones mezcladas siguen enlazando; solo cambia el botón en cada consola (y los cores v0.8.0 no tienen
las comprobaciones nuevas).

<a id="salas-del-celular-android"></a>
### Salas del celular (Android)

Con **PixelTether Room** (`android-v0.4.30`, Android 10+, arm64), un celular Android abre una sala Wi-Fi Direct y
corre el enlace para **2 a 4 jugadores** (2 en algunos sistemas) — solo como servidor de las consolas, o jugando él mismo como
**Jugador 1**. Hay salas de **GBA, GB/GBC, NES, SNES, Neo Geo, PS1 y N64**. *Las de GBA se probaron en el campo con una
RG34XXSP (muOS) y una RG353V (dArkOS) en partidas de 2 y 3 jugadores; otras consolas y celulares pueden comportarse
distinto. Las salas de los demás sistemas, solo en PC.*

**N64 y PS1 en el celular** dibujan con su GPU desde la 0.4.28. *Ajustes > Gráficos* tiene **Automático** (Vulkan si pasa su prueba; si no, OpenGL),
**Vulkan** y **OpenGL**. *Probado solo en un emulador de Android, no en un celular real.* N64 tiene palanca y botones C en pantalla, o usa un mando.
Enlazar N64 entre un celular y una consola necesita *Fast* en los dos, y no se ha probado.

- **Instalar:** descarga `PixelTether-Room-android-v0.4.30.apk` desde **[Releases](../../releases)** y ábrela (Android
  pide una vez permitir instalaciones). Está firmada y se actualiza sola (revisa los releases `android-v*`, verifica el
  SHA-256 y la firma, Android confirma).
- **Abrir una sala:** nombre de la sala, banda (2.4 / 5 GHz), calidad de conexión (Normal / Optimizada / Turbo), y si
  el video y audio de los jugadores en segundo plano quedan apagados (por defecto). El Wi-Fi normal del celular sigue
  encendido.
- **Celular como Jugador 1 (opcional):** elige tu ROM de GBA (y su partida guardada). Controles en pantalla o un
  control físico (asignación por control, presets Nintendo / Xbox).
- **Cómo se unen las consolas:** en cada consola (PixelTether v0.10.x), *Wi-Fi > Buscar salas*, elige el **servidor
  Android** (`DIRECT-PT-<nombre>`), confirma el código, abre un juego de GBA con **gpSP PixelTether** y pulsa **R2**.
  Puestos: el celular es el **Jugador 1** y las consolas toman el **2, 3 y 4 por orden de llegada** (sin el celular,
  por orden de llegada), y los conservan tras una pausa. Cada consola sube su juego y estado; el celular corre las GBA
  enlazadas y cada consola dibuja su propio juego y solo envía sus botones. Se permiten juegos distintos por jugador
  (se muestra un aviso).
- **Fluido por Wi-Fi:** los controles y los datos de cada frame viajan por TCP **y** por un canal UDP (lo que llegue
  primero); el retraso compartido se adapta a la consola más lenta (1 a 6 frames); Turbo mantiene despiertas todas las
  radios.
- **Pausar y esperar jugadores:** desde el menú del juego; si una consola encuentra la sala en pausa, aparece en el
  celular un aviso para dejarla entrar (mientras juegas: una notificación breve).
- **Solo en la sala (0.4.19):** cuando todas las consolas se fueron (o juegas solo) aparece un ícono de **avance
  rápido** (×4, sin sonido), y el menú ofrece **Pausar**, **Guardar estado**, **Cargar estado** y **Reiniciar juego**. El
  avance rápido y guardar / cargar estado se pueden asignar a teclas del control (*Ajustes > Controles > Atajos*). Cuando
  vuelve a haber una consola en la partida se ocultan y la velocidad vuelve a la normal.
- **Diagnóstico:** *Ajustes > Compartir registro de la sala* envía el registro como archivo; *Compartir grabación*
  envía la última grabación del enlace (y la de una partida con muchas resincronizaciones).
- **Solo cores confiables:** el celular ejecuta compilaciones oficiales de gpSP (la 0.4.30 incluye la 2.3.14 y versiones
  2.x anteriores, así las consolas con versiones viejas también entran); *Actualizar cores oficiales* trae las
  nuevas desde los releases de cores.
- **Batería:** un servicio en primer plano mantiene viva la sala; en la primera sala la app ofrece quitar la
  optimización de batería (con consejos para Xiaomi, Samsung, Huawei).

### Mejores drivers Wi-Fi

El driver Wi-Fi de fábrica de algunas consolas agrega 40-90 ms de atraso en ráfagas (en pruebas reales: RG353V con
dArkOS, driver Realtek 8821cs: la sala perdía la mitad de sus refrescos de pantalla). PixelTether puede usar un driver
mejor **solo mientras estás en Wi-Fi**:

<p align="center">
  <img src="docs/screenshots/v0113/640x480_es_wifi_driver_offer.png" width="300" alt="Aviso: hay un driver Wi-Fi mejorado para esta consola, ¿descargarlo?">
  <img src="docs/screenshots/v0113/640x480_es_wifi_driver_ready.png" width="300" alt="Wi-Fi avanzado: esta consola, el driver mejorado, usarlo en Wi-Fi">
</p>

- **La app decide, tú solo dices que sí una vez:** lee el sistema, el procesador, la compilación exacta del kernel
  (versión, opciones de compilación, símbolos que distinguen kernels, modelo de consola) y el chip Wi-Fi (IDs SDIO /
  USB), y elige el único paquete que corresponde de la carpeta [`drivers/`](drivers) del repositorio — o ninguno. La
  lista se vuelve a leer en cada búsqueda de actualizaciones, así los drivers que se agreguen después llegan sin una
  versión nueva de la app.
- **Solo en memoria:** al entrar a Wi-Fi se carga (se descarga el módulo original), al salir de Wi-Fi o terminar el
  enlace vuelve el driver propio de la consola; una partida iniciada desde Wi-Fi lo conserva hasta que termina el
  enlace; tras un cuelgue, el siguiente inicio de la app devuelve el original; al reiniciar, siempre. La descarga queda
  en la carpeta de la app.
- **Comprobado cada vez:** el SHA-256 de cada archivo está fijado en la lista; ante cualquier diferencia o fallo se
  mantiene / vuelve el driver original.
- **Disponibles ahora:** dArkOS **RK3566** (serie RG353, RG503…; kernel 5.10.226): **rtw88** para RTL8821CS (*probado en
  una RG353V*), RTL8723BS/CS/DS, RTL8822BS/CS y USB RTL8821CU/8811CU ("AC600"), RTL8822BU/CU, RTL8812AU, RTL8821AU,
  RTL8814AU, RTL8723DU. dArkOS **RK3326** (R36S y sus variantes, RG351, RGB10…; kernel 4.4.189, dos compilaciones
  distintas que la app distingue): drivers USB de Realtek para RTL8821CU/8811CU, RTL8822BU/8812BU, RTL8812AU/8821AU,
  RTL8814AU, compilados sin ahorro de energía ni agrupación de paquetes USB. Todo salvo el driver de la RG353V está
  **sin probar** (la app lo avisa antes de descargar).
- **Desactivarlo:** *Configuración y estado > Wi-Fi > Avanzado > Usarlo en Wi-Fi: Original*, o borra ahí la descarga.
- Código, licencias (GPL-2.0 / BSD-3-Clause) y recetas de compilación: [`src/drivers/`](src/drivers),
  [`tools/build_realtek_vendor.sh`](tools/build_realtek_vendor.sh); firmware de linux-firmware.

### Reglas de uso
- Las dos consolas deben tener **la misma versión de PixelTether** y el mismo core.
- El enlace es privado: las consolas se emparejan con un código que confirmas en las dos pantallas y cada paquete
  va autenticado. Una consola que no conoce la clave de la sesión se ignora ("Conexión no encontrada.").
- **Los botones normales del juego y el guardado dentro del juego funcionan siempre** durante el enlace.
- **Nada que cambie solo un lado puede romper la partida en silencio**: en su lugar, el enlace se cierra limpiamente en
  **las dos** consolas y cada una sigue jugando sola. **Nunca se reconecta solo**; para enlazar otra vez, vuelve a elegir el modo de enlace.
- En RetroArch deja **activado** *Pausar contenido con el menú activo* (la app lo activa durante el enlace y luego restaura tu ajuste).
- Durante el enlace la app también suspende el búfer de rebobinado, run-ahead, frames preventivos y el guardado/carga automática de estado de ese core, y los restaura al terminar.

### ¿Cuándo se desconecta el enlace?
| Situación | Qué pasa |
|---|---|
| **Abrir el Quick Menu / menú de RetroArch** en cualquiera de las dos | A los 400 ms (1,5 s en Pickles de muOS) el enlace termina en **las dos** consolas; ambos juegos siguen en un jugador. (Intencional: el atajo del menú nunca se bloquea; es *la* forma de salir del enlace.) |
| **Guardar / cargar estado** | Funcionan con normalidad sin enlace; apagados durante el enlace. |
| **Avance rápido (L2 o atajo de RetroArch)** | Apagado y bloqueado mientras el enlace se inicia o está activo; vuelve al terminar el enlace. |
| **Rebobinar, cámara lenta, avance por frame** | Apagados durante el enlace. |
| **Trucos** (aplicar o quitar) | Apagados durante el enlace. |
| **Reset** | Apagado durante el enlace. |
| **La otra consola deja de responder 3 s** (fuera de alcance, cable desconectado, apagada, colgada) | Termina el enlace: *"Cable Link desconectado. Funciones normales restauradas."* |
| **Faltan entradas durante 2,5 s** con la otra consola aún conectada (p. ej. se pausó) | Termina el enlace en las dos. |
| **Las dos copias del juego divergen** (falla la comprobación de estado) | Termina el enlace en las dos en vez de seguir desincronizado. |
| **Pulsar Desconectar** en la app | Terminan el enlace y la conexión de red; se restauran tus ajustes de red. |
| **B (atrás) en la pantalla de Cable / Wi-Fi, o Start+Select para salir** | Un intento que aún no enlazó termina en el acto y el Wi-Fi vuelve exactamente a como estaba al abrir la app (radio encendida/apagada, red, tu propio anclaje). Un enlace ya establecido también se desconecta en el acto (sin preguntar). El Wi-Fi / anclaje cambiados en **Configuración y estado** pasan a ser el estado a conservar. |
| **Memoria insuficiente** para la segunda GBA, consola incompatible, juego no disponible | El enlace no empieza (un mensaje explica por qué); el juego sigue solo. |
| La búsqueda no encuentra consola en 10 s / la preparación no termina en 30 s | *"Conexión no encontrada."* / *"No se pudo iniciar Cable Link."* |

Los mensajes salen en inglés o español según el idioma de RetroArch.
Los cambios de opciones que afectan a la emulación (recompilador, límite de sprites, búfer) esperan a que termine el enlace.
Con el cable *convencional* de netplay de RetroArch (no un enlace PixelTether), guardar/cargar estado, trucos y reset se
rechazan, porque el core no puede cerrar esa conexión.

### Solución de problemas: registros de los cores
Los registros vienen **desactivados** (desde gpSP 2.3.14, Gambatte 1.4.1 y los cores 1.5.0). Para informar de un problema, activa
*PixelTether: Write Logs* en las opciones del core en las dos consolas y repítelo. Los cores de enlace escriben entonces un registro
**junto a tu juego**, en una carpeta `pixeltether-logs` dentro de la carpeta de ROMs:
- `<carpeta de ROMs>/pixeltether-logs/core-gpsp.log` (GBA) y `<carpeta de ROMs>/pixeltether-logs/core-gambatte.log`
  (GB/GBC). El registro empieza vacío cada vez que cargas un juego y tiene un tope de unos 512 KB. Guarda la identidad de
  la sesión (versión del core, recompilador o intérprete, BIOS oficial o integrada con su suma de control, suma de control
  del juego, las opciones de las dos consolas, tamaño y suma de control de la memoria de guardado) y cada evento del
  enlace. También se escribe una copia en `/tmp/pixeltether/`.
- Gambatte (v0.8.1+ / 1.0.0+) registra además la identidad de las dos consolas (versión del core, nombre del juego, tamaño,
  SHA-256: *same game on both consoles* o un *WARNING* si son distintos), sus opciones de enlace, una línea de
  estadísticas cada 30 s (tiempo activo, transferencias, transferencias sin respuesta, bytes, tramas erróneas) y **por
  qué se cerró el enlace**, por ejemplo *closed: ended with R2 on this console*, *the other console closed the link*,
  *frontend function on this console (save/load state, cheat or reset)*, *this console's frontend stopped running the
  game > 400 ms (menu or pause)* o *timeout: the other console stopped answering*. Un enlace que cierras tú queda
  registrado como tal, no como un error.
- Si las dos copias de un juego divergen (*las dos copias del juego divergen*, arriba), gpSP escribe además
  `<carpeta de ROMs>/pixeltether-logs/divergence/`: las dos GBA en el fotograma que falló y en la comprobación anterior,
  más `info.txt`. Comparar las carpetas de las dos consolas con `python3 tools/pt_divdiff.py <carpeta 1> <carpeta 2>`
  muestra qué parte del estado de la GBA difiere. Cada divergencia nueva sustituye al volcado anterior.
- Si la carpeta de ROMs es de solo lectura, no se escribe nada en ella: el registro queda en `/tmp/pixeltether/` y el
  volcado va a la carpeta de guardado de RetroArch (`pixeltether-divergence`). Aparte de los informes de N64 y PS1 (abajo), PixelTether no escribe nada más en la
  carpeta de ROMs y nunca modifica tus juegos.

**N64 y PS1 (1.6.3 en adelante):** *Write Logs* escribe además `PixelTether-<core>-debug.txt` junto al juego (cada paso del arranque, errores de la GPU, dónde se
cerró), y *Write Speed Report* escribe ahí `PixelTether-<core>-report.txt`: qué esperó cada fotograma (`<core>` es `n64gl` o `psxgl`; con Vulkan, `n64` o `psx`). Juega un par de minutos, sal desde el menú y envía
los dos. Los informes que más faltan son los de una R36S u otra consola RK3326.

Adjunta `core-gpsp.log` / `core-gambatte.log` de **las dos** consolas (y la carpeta `divergence`, si existe) a un informe
de compatibilidad. Contienen nombres de archivo y sumas de control de tu juego y BIOS, nunca su contenido.

### Cómo se hizo
- **Punto de partida:** los cores libretro de código abierto [gpSP](https://github.com/libretro/gpsp) y
  [Gambatte](https://github.com/libretro/gambatte-libretro) (GPL-2.0). El código modificado está en
  [`src/gpsp`](src/gpsp) y [`src/gambatte`](src/gambatte). `patches/` guarda los cambios como serie de parches sobre la
  copia original, pero solo hasta la v0.7: los cambios posteriores están solo en `src/` (aún sin separar en parches). Los
  cores de N64 y PS1 son [parallel-n64](https://github.com/libretro/parallel-n64) y [SwanStation](https://github.com/libretro/swanstation) con los parches de [`src/ptvk/patches`](src/ptvk/patches).
- **Enlace gpSP:** una segunda copia oculta del core se carga con `dlmopen` en su propio espacio de enlazado y se une
  a la visible con un enlace serie determinista dentro del proceso. Por la red solo viajan las entradas y hashes
  periódicos del estado (UDP con respaldo TCP), con un búfer de entrada que oculta la latencia. Entre sesiones la copia
  oculta se "aparca" en vez de descargarse, así la memoria se mantiene estable al reconectar (100 ciclos medidos:
  [BENCHMARK-MEMORY](docs/BENCHMARK-MEMORY.md)).
- **Seguridad:** protocolo v2 — id de sesión + etiqueta HMAC-SHA256 en cada paquete, límites de tamaño, filtro de la
  dirección del otro equipo; la clave solo vive en un archivo privado (modo 0600). Probado con ~1.400–1.900 paquetes falsos por prueba.
- **App:** Python 3 (solo biblioteca estándar) + SDL2 por ctypes; un pequeño intermediario con privilegios y una lista
  cerrada de operaciones (nunca ejecuta órdenes recibidas por la red).
- **Compilación:** los binarios ARM se compilan en un chroot de Debian 10 (glibc 2.28, GCC 8.3) para que carguen en
  firmwares antiguos; el empaquetador rechaza cualquier core que pida una glibc más nueva.
- **Pruebas:** arneses que ejecutan dos consolas (cuatro GBA) en un PC con sockets reales, en x86_64 y bajo QEMU para
  arm64/armhf, incluidos enlaces mezclando versiones v0.8.1 ↔ v0.8.0; firmwares, sysfs / device trees y herramientas
  de red simulados para la app (unas 1.320 pruebas de la app: 1.007 del backend + 314 de la interfaz).
- **Con ayuda de IA:** diseñado y desarrollado con Claude (Anthropic) mediante Claude Code, registrando cada resultado
  con su nivel real de evidencia ([KNOWN-ISSUES](docs/KNOWN-ISSUES.md)).
- **Arte:** generado por [`tools/make_art.py`](tools/make_art.py); la app dibuja ella misma sus consolas pixel art, iconos y
  animaciones ([`ui/art.py`](src/app/pixeltether/ui/art.py), [`ui/scenes.py`](src/app/pixeltether/ui/scenes.py)); el texto pixelado usa Terminus Font (OFL 1.1).
  Pixelthe, su logo y los GIF del README salen de [`tools/render_gifs.py`](tools/render_gifs.py) (solo biblioteca
  estándar; dibuja con [`ui/buddy.py`](src/app/pixeltether/ui/buddy.py) y `ui/art.py` de la app).

### Compilar desde el código
```bash
bash scripts/setup_buster_toolchain.sh   # una vez (root, Linux/WSL)
bash scripts/build_all.sh
bash scripts/test_all.sh                 # "quick" omite la batería larga de gpSP
bash scripts/package_all.sh
```
Detalles: [docs/BUILD.md](docs/BUILD.md) · Arquitectura: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
Protocolo: [docs/PROTOCOL.md](docs/PROTOCOL.md) · Cambios: [CHANGELOG.md](CHANGELOG.md).
Más (en inglés): [Protección de Cable Link](docs/CABLE-LINK-PROTECTION.md) · [Gestión de memoria](docs/MEMORY-MANAGEMENT.md) ·
[Intermediario de red](docs/NETWORK-BROKER.md) · [Compatibilidad de firmwares](docs/COMPATIBILITY.md) ·
[Permisos por firmware](docs/PERMISSIONS-BY-FIRMWARE.md) · [Problemas conocidos](docs/KNOWN-ISSUES.md).

### Licencia
gpSP, Gambatte y los cambios de PixelTether sobre ellos: GPL-2.0. App y herramientas: GPL-2.0 o posterior.
Fuente de la interfaz y del arte: Terminus Font, SIL OFL 1.1. Textos completos en [`licenses/`](licenses).
Los nombres de consolas y formatos se usan solo para indicar qué juegos aceptan los cores.
