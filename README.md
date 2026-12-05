<p align="center"><img src="assets/banner.svg" alt="PixelTether — Plug &amp; Play &amp; Transfer" width="100%"></p>

<p align="center">
  <img src="assets/link-usbc.svg" alt="USB-C cable link" height="70">
  &nbsp;
  <img src="assets/link-wifi.svg" alt="Wi-Fi link" height="70">
</p>

<p align="center"><b><a href="#english">English</a></b> · <b><a href="#español">Español</a></b></p>

> **Status / Estado: v0.8 pre-release, AI-generated, now being tested on real consoles. / pre-release v0.8, generado con IA, en pruebas en consolas reales.**
> Everything was verified on PC builds, ARM builds under QEMU emulation, loopback networking and simulated firmware.
> Todo se verificó con compilaciones de PC, compilaciones ARM bajo emulación QEMU, red local simulada y firmwares simulados.

---

## English

### What is PixelTether?
Remember linking two handhelds with a link cable to trade, battle or play co-op? **PixelTether brings
that back to modern Linux retro handhelds**: two consoles running RetroArch connect by a
**USB-C ↔ USB-C cable** or by **Wi-Fi** (Wi-Fi Direct, local hotspot or home Wi-Fi), and GB/GBC/GBA
games use their link-cable features as if a real cable joined them.

It has three parts:

| Part | What it does |
|---|---|
| **PixelTether app** (PortMaster / muOS) | A simple menu (English or Spanish) that connects the two consoles, shows latency and signal, installs the link cores and checks RetroArch settings. |
| **gpSP PixelTether core** (GBA) | *Two local GBAs* link mode: each console runs **both** GBAs (yours, plus a hidden copy of your friend's) in perfect sync. Only button presses travel over the connection, so the link is exact and the fast recompiler (DRC) stays on. |
| **Gambatte PixelTether core** (GB/GBC) | *Direct Link Auto*: the classic serial link over an authenticated connection. |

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
**Only three consoles are being tested so far** (see the field reports below and [KNOWN-ISSUES](docs/KNOWN-ISSUES.md)). The drawings are generic
silhouettes; device names are only used to describe the shape. PixelTether is not affiliated with any maker.

### Download
Get the files from **[Releases](../../releases)**:

| File | For |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Includes both cores. |
| `PixelTether-v0.8.muxapp` | muOS app. Includes both cores. |
| `PixelTether-v0.8-gpSP-core.zip` | the gpSP link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8-Gambatte-core.zip` | the Gambatte link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8-Source.zip` | source code snapshot |

Checksums are listed in the release notes.

**Updates.** PixelTether can update itself: *Status & diagnostics > Check for update*. It also checks quietly
for about 5 s each time it starts, but only when the console already has internet (it never turns Wi-Fi on or
changes your network); it says nothing when you are up to date or offline. When a newer version exists, a small
console jumps happily above *New version X.Y.Z available. Update?* (A = update, B = later). The update downloads
the same `pixeltether.zip` (PortMaster) or `.muxapp` (muOS) as this page, checks it (size, SHA-256 from GitHub
when GitHub gives one, zip integrity, layout and version), keeps your settings and logs, keeps the previous
version in a `.bak` folder inside the app folder, and restarts the app. If anything fails, the installed version
is left as it was. It never installs cores by itself: when the new version brings new link cores, it offers the
usual *Install cores* step after the restart. The package is not signed, so the check proves it arrived intact
from this project's GitHub releases, not who built it. Versions are numbered `0.8.0`, `0.8.1`... and every
release stays available.

No games, BIOS images or RetroArch are included. Use your own legally obtained games.

### Help make PixelTether work on more consoles
PixelTether has not been tested on real hardware yet, so reports from real consoles are the most useful help
there is. **Post a comment in the [Compatibility reports thread](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1)** (pinned). If you prefer a
separate issue, [open a compatibility report](../../issues/new?template=compatibility-report.md). All reports carry the
[compatibility](../../issues?q=label%3Acompatibility) label.

Please tell us:
- your console model, and the firmware and its version;
- what you tried (Wi-Fi Listen / Search, Cable give / receive, LAN) and which other console was on the other end;
- what happened.

Attach these files from `ports/pixeltether/`:
- `pixeltether-diag.txt` (*Status & diagnostics > Diagnostics > Save full report*, or the standalone **PixelTether Diagnostics** port);
- `pixeltether.log`
- `backend.log`
- `log.txt`

If the problem happened inside a game, also attach `pixeltether-logs/core-gpsp.log` or `core-gambatte.log` from the ROM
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

*USB Direct: two consoles wait for the cable and join when it is plugged in · Wi-Fi Direct: search, floating
consoles with short names, pairing code, connected · Main menu: long lists keep scrolling.*
These animations are drawn by the app's real interface code (`ui/view.py`) at 640x480 with a **simulated**
connection ([`tools/render_gifs.py`](src/app/pixeltether/tools/render_gifs.py)); they are not recordings of a real console.
The same interface adapts to every screen from 320x240 to 1920x1080, in English or Spanish.

**Controls:** **D-pad** moves · **A** (or START) chooses · **B** goes back (on the main menu: exit) · **SELECT + START** exit prompt.
The bottom bar always shows the buttons that work on the current screen. When a list does not fit, a scroll bar
and blinking arrows appear: keep pressing down.

### How to use it

**1. Install the app on both consoles.**
PortMaster → copy `pixeltether.zip` to PortMaster's autoinstall folder (or install it from PortMaster);
muOS → install the `.muxapp` from Applications → Archive Manager.

**2. Install the link cores (once, on both consoles).**

<img align="right" src="docs/screenshots/en_install_cores.png" width="280" alt="Install cores">

Open **PixelTether** → **Cores**. The app copies the gpSP and Gambatte PixelTether cores
next to RetroArch's cores. Alternative, in the same screen: **Replace system cores** finds your system's
gpSP/Gambatte cores on any partition and replaces them, keeping a backup you can bring back at any time with
**Restore system cores**. If they are already ours it says *"Cores already installed."*
<br clear="right">

**3. Connect the two consoles** (same method on both):

| Method | Best for | How |
|---|---|---|
| **Cable** (USB-C) | lowest latency | **Cable** on both, then the 3 steps below. Charge-only cables do not work. **Never connect two ports that are both giving power.** |
| **Wi-Fi Direct** | default, no router | Open **Wi-Fi** on both consoles: they look for each other and show themselves by themselves (no "search" or "wait" to choose). Pick **Found: &lt;name&gt;** on one console; the other one asks *"&lt;name&gt; wants to link. Accept? A=Yes B=No"*. **Yes** links them (accepting is the consent, the session key is still agreed by authenticated pairing); **No** shows *"&lt;name&gt; declined"* on the first one. No answer in 60 s: *"&lt;name&gt; did not answer"*. Manual search / wait stay under **Advanced**. (Not real Wi-Fi P2P: one console briefly runs a PixelTether access point.) |
| **SoftAP** (local hotspot) | no Wi-Fi Direct | Console 1: **Start SoftAP (host)**. Console 2: **Join the other console's SoftAP**. |
| **LAN** | same home Wi-Fi | **Start LAN connection** on both. |

<p align="center">
  <img src="docs/screenshots/en_wifi_peers.png" width="260" alt="Consoles found">
  <img src="docs/screenshots/en_pairing.png" width="260" alt="Pairing code">
  <img src="docs/screenshots/en_usb_connected.png" width="260" alt="USB Direct connected">
</p>
<p align="center"><i>Consoles found · pairing code · USB Direct connected</i></p>

#### Cable usage

> [!WARNING]
> **Do not connect an OTG port to another OTG port.** Both consoles may supply power at the same time and this can
> damage both ports. Always connect OTG → DC (charging) port, or use an OTG adapter on one side only.

<p align="center"><img src="assets/link-usbc.svg" alt="USB-C cable link" height="60"></p>

Connect a USB-C cable from the OTG port of one console to the charging/DC port of the other (two-port consoles such
as RG353V / RG35XX-H). If both consoles have a single port, use an OTG adapter on one of them.

**If one end goes into a console's DC (charging) port, the other end must go into the other console's OTG port.**
You can also use an OTG adapter with a USB-A → USB-C cable: the OTG adapter (USB-A side) goes in the OTG port; the
USB-C end of the cable goes in the other console's DC (charging) port.

1. On both consoles open **Cable → USB cable**. A short warning (never OTG to OTG) appears every time: press **A** to
   continue or **B** to go back. There is no question about roles: the screen says
   *"Waiting for the other console…"* and, once the consoles see each other, shows this console's role as plain
   information (*Giving power* or *Receiving power*). The console whose OTG port holds the cable (or the adapter)
   gives power.
2. Wait for *Connected*. Unplugging and plugging again relinks by itself; you can plug the cable before or after
   opening Cable.

If nothing is detected after 15 s the screen gives a hint (ports, data cable, not charge-only).
**Never use a USB-A to USB-A cable.** Charge-only cables do not work. *Advanced (diagnostics)* in the Cable screen
lets you choose the power role by hand; you do not need it for normal use.

| Console | Ports (as far as we know) |
|---|---|
| RG353V / RG353VS | OTG port gives or receives data; DC port charges only. Cable from the other console's OTG port goes into the RG353V's OTG port, or the RG353V's OTG port gives power to the other console's DC port. |
| RG35XX-H | DC (charging) and OTG. OTG of the console giving power → DC of the other. |
| TrimUI Brick | Bottom and Top ports: one charges (DC), the other is OTG. OTG → the other console's charging port. |
| TrimUI Smart Pro | Charging and Other: "Other" is the OTG port. |
| R36S (and clones) | Use only its OTG port. It works when it gives power (OTG → the other console's data/charging port). Its DC port can't be used for a link (it only charges, no USB data). Port labels and left/right position vary by batch: check the marking. |
| Single-port consoles (RG35XX Plus / 2024 / SP, RG28XX, RG40XX, ...) | Only one USB-C port: use an OTG adapter on one console (two single-port consoles), or connect its port to a two-port console's OTG port. |

Two R36S: OTG ↔ OTG is **not recommended: risk of damage** (both OTG ports may give power). If PixelTether sees power
coming in on its OTG port while it would give power, it stops and says so. Port details for muOS devices come from
the muOS Device Link documentation.

The R36S has no built-in Wi-Fi: for Wi-Fi links plug a USB Wi-Fi adapter into its OTG port (the Wi-Fi screen says
so and picks the adapter up as soon as it is plugged in). While the adapter uses the OTG port, the cable cannot.

> **Safety: never connect two ports that are giving power.** If both are powered the app warns you and switches back
> to receiving. Plugging and unplugging again relinks by itself (hot-plug).

Cable addresses are link-local `169.254.N.1` / `.2`, the same scheme muOS uses.

#### How to connect with a muOS console

muOS has its own USB link, **Device Link**. PixelTether works with it in two ways.

**A. muOS ↔ muOS (cable only; the app is needed just to install the cores)**

1. On both consoles, install the cores once: open **PixelTether → Cores → Install / update cores**.
2. On both: **Configuration → Connectivity → Direct Link → "USB Cable" = On**.
3. Connect a USB-C **data** cable between the two consoles' USB ports. muOS decides who powers the link.
4. Wait until muOS shows the link as paired. Optional: open **PixelTether → Status & diagnostics** to see *"USB link: muOS Device Link"*.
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

Requirements on the other console: TUN plus FunctionFS (to receive) or USB host access (to give power). **Status & diagnostics →
Permissions and compatibility** shows whether "muOS Device Link" is supported.

**C. Troubleshooting**
- Charge-only cables do not work.
- Use the OTG / data port.
- If it says *"Device Link is off"*, enable **USB Cable** in muOS.
- Never connect two ports that are both giving power.
- If it fails, open **Status & diagnostics → Diagnostics → Save full report** (or run *PixelTether Diagnostics* from
  Ports) and attach `pixeltether-diag.txt` when you open an issue. The report is anonymised (no MAC, IP, Wi-Fi
  names, serials or user names) and safe to share.

**The app.** The main menu is a grid: **Wi-Fi, Cable, AP & LAN, Status & diagnostics, Cores, Exit**, with animated icons.
Press **Y** to switch the language between English and Spanish. Your console gets a random fun name
("Your console is called blue123"); use **New console name** for another one. Controls follow PortMaster's SDL mapping
with no first-run question (calibration is optional). The app writes a real log, `pixeltether.log`.

**4. Check the link (optional).** **Connection status** shows the link type, the other console's name,
latency and signal, and that *Cable Link protection* is on.

**5. Leave the app without cutting the link:** **Exit keeping connection** (last item of the main menu), then
start your game in RetroArch with the PixelTether core.

<p align="center">
  <img src="docs/screenshots/en_status.png" width="300" alt="Connection status">
  <img src="docs/screenshots/en_main_end.png" width="300" alt="Exit keeping connection">
</p>

**6. In the game:** **GBA:** *Quick Menu → Core Options → Link Cable Mode → Two local GBAs*.
**GB/GBC:** *Core Options → Direct Link Auto*. Both players need the game, or the owner can allow sending it
(*Connection status → Allow sending my game to the other console*); the receiving console keeps it only in memory
and discards it when the link ends.

**7. Play!** When you are done, open the RetroArch menu (the link ends on both consoles) or choose **Disconnect** in the app.

Optional: *Core Options → Cable Link Input Buffer* (0–3 frames or *Automatic*). Higher = smoother on a weak
connection, lower = less input delay. Default: 2 (Balanced).

### How to use the link cores

> Honest note: this flow follows the current code of the cores and has **not been tested on real hardware**. The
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

**Shortcut: R2.** With the PixelTether gpSP core, **R2** is the link button and is never passed to the game (it no longer
fast-forwards):
- **R2 while not linked** does steps 2-3 for you: it sets *Two local GBAs* if needed, starts the link connection and the
  console waits (*Waiting for the other console... R2 = cancel.*). Press R2 (or choose Start Link Connection) on the other
  console too.
- **R2 while waiting** cancels the wait; the game resumes at once.
- **R2 while linked** ends the link cleanly on **both** consoles (*Cable Link disconnected. Normal controls restored.*).
  If R2 had set *Two local GBAs*, the previous Link Cable Mode comes back.
One press is one action (holding R2 does nothing more). Gambatte has no R2 shortcut.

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
3. Each console needs **its own copy of the game**.
4. If the other console does not answer within about 20 s with a PixelTether connection, switch the mode away and back to
   retry. On muOS Device Link it retries by itself every 2 s.

**Messages you may see (gpSP)**

| Message | What it means |
|---|---|
| Waiting for the other console... R2 = cancel. | This console is frozen until the other one chooses *Start Link Connection* (or presses R2) too. Press R2 or change the option again to cancel. |
| No link yet: connect both consoles in PixelTether first. Waiting... | Still waiting, but there is no PixelTether connection (or muOS Device Link) yet. Connect both consoles in the PixelTether app; the wait continues by itself. |
| Cable Link could not start. Trying again... | A start attempt failed (for example a timeout); the console keeps waiting and tries again. |
| The other game is not available on this console. | The other console's game is not here and ROM sharing is off. The wait ends and the game resumes. |
| Receiving game from the other console... NN% | The other console did not have the game; it is being sent to RAM only. |
| Link cancelled | You pressed R2 or changed the option again while waiting. |
| Set Link Cable Mode to Two local GBAs first | *Link Cable Mode* is not *Two local GBAs*. |
| Already linked | The link is already running. |

**Session rules.** While linked, **fast-forward, pause and save states end the session** (like opening the RetroArch
menu). Both consoles must use the same PixelTether version and core.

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
| **Opening the RetroArch quick menu / main menu** on either console | After 400 ms the link ends on **both** consoles; both games keep running single-player. (Intentional: the menu hotkey is never blocked — it is *the* way to leave the link.) |
| **Save state / load state** | Link ends on both, then the state is saved / loaded. |
| **Fast-forward, rewind, slow motion, frame advance** | Link ends on both, then the function runs. |
| **Cheats** (apply or reset) | Link ends on both, then the cheats apply. |
| **Reset** | Link ends on both, then the game resets. |
| **The other console goes silent for 3 s** (out of range, cable pulled, powered off, crashed) | Link ends: *"Cable Link disconnected. Normal controls restored."* |
| **Missing inputs for 2.5 s** while the other console is still connected (e.g. it paused) | Link ends on both. |
| **The two copies of a game diverge** (state check fails) | Link ends on both instead of continuing out of sync. |
| **Pressing Disconnect** in the app | Link and network connection end; network settings are restored. |
| **B (back) on the Cable / Wi-Fi screen, or Start+Select to quit** | An attempt that is not linked yet ends at once and the Wi-Fi goes back to exactly how it was when the app started (radio on/off, network, your own tethering). An established link is disconnected at once too (no question). Wi-Fi / tethering changed in **Status & diagnostics** become the new state to keep. |
| **Not enough memory** for the second GBA, other console incompatible, game not available | The link does not start (a message explains why); the game keeps running alone. |
| Search finds no console in 10 s / setup does not finish in 30 s | *"Connection not found."* / *"Cable Link could not start."* |

Messages appear in English or Spanish, following RetroArch's language.
Changes to options that affect emulation (recompiler, sprite limit, buffer) wait until the link ends.
With RetroArch's own *conventional* netplay cable (not a PixelTether link), save/load state, cheats and reset
are refused instead, because the core cannot close that connection.

### Troubleshooting: core logs
The link cores write a log **next to your game**, in a `pixeltether-logs` folder inside the ROM folder:
- `<ROM folder>/pixeltether-logs/core-gpsp.log` (GBA) and `<ROM folder>/pixeltether-logs/core-gambatte.log` (GB/GBC).
  The log starts empty each time you load a game and is capped at about 512 KB. It records the session identity
  (core build, recompiler or interpreter, BIOS official or built-in with its checksum, game checksum, the options of both
  consoles, size and checksum of the save memory) and every link event. A copy also goes to `/tmp/pixeltether/`.
- If the two copies of a game diverge (*the two copies of a game diverge* above), gpSP also writes
  `<ROM folder>/pixeltether-logs/divergence/`: both GBAs at the frame that failed and at the previous check, plus
  `info.txt`. Comparing the folders of the two consoles with `python3 tools/pt_divdiff.py <folder 1> <folder 2>` shows
  which part of the GBA state differs. Each new divergence replaces the previous dump.
- If the ROM folder is read-only, nothing is written there: the log stays in `/tmp/pixeltether/` and the divergence
  dump goes to the RetroArch save folder (`pixeltether-divergence`). PixelTether never writes anything else in the ROM
  folder and never modifies your games.

Please attach `core-gpsp.log` / `core-gambatte.log` from **both** consoles (and the `divergence` folder, if any) to a
compatibility report. They contain file names and checksums of your game and BIOS, never their contents.

### How it was built
- **Starting point:** the open-source libretro cores [gpSP](https://github.com/libretro/gpsp) and
  [Gambatte](https://github.com/libretro/gambatte-libretro) (GPL-2.0). Every change is kept as a patch
  series in [`patches/`](patches) on top of the upstream snapshot.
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
  under QEMU for arm64/armhf; fake firmware trees and fake network tools for the app (≈480 tests).
- **AI-assisted:** designed and developed with Claude (Anthropic) via Claude Code, with every result
  recorded at its real evidence level ([KNOWN-ISSUES](docs/KNOWN-ISSUES.md)).
- **Art:** generated by [`tools/make_art.py`](tools/make_art.py); the app draws its pixel-art consoles, icons and
  animations itself ([`ui/art.py`](src/app/pixeltether/ui/art.py), [`ui/scenes.py`](src/app/pixeltether/ui/scenes.py)); pixel text uses Terminus Font (OFL 1.1).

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

### ¿Qué es PixelTether?
¿Recuerdas conectar dos portátiles con un cable link para intercambiar, combatir o jugar en cooperativo?
**PixelTether trae eso a las portátiles retro con Linux**: dos consolas con RetroArch se conectan con un
**cable USB-C ↔ USB-C** o por **Wi-Fi** (Wi-Fi Direct, punto de acceso local o la Wi-Fi de casa), y los juegos
de GB/GBC/GBA usan sus funciones de cable link como si un cable real las uniera.

Tiene tres partes:

| Parte | Qué hace |
|---|---|
| **App PixelTether** (PortMaster / muOS) | Un menú sencillo (inglés o español) que conecta las dos consolas, muestra latencia y señal, instala los cores de enlace y revisa los ajustes de RetroArch. |
| **Core gpSP PixelTether** (GBA) | Modo *Two local GBAs*: cada consola ejecuta **las dos** GBA (la tuya y una copia oculta de la de tu amigo) perfectamente sincronizadas. Por la conexión solo viajan los botones, así que el enlace es exacto y el recompilador rápido (DRC) sigue activo. |
| **Core Gambatte PixelTether** (GB/GBC) | *Direct Link Auto*: el enlace serie clásico sobre una conexión autenticada. |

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
**Por ahora solo se están probando tres consolas** (ver los informes de campo abajo y [KNOWN-ISSUES](docs/KNOWN-ISSUES.md)). Los dibujos son
siluetas genéricas; los nombres de dispositivos solo describen la forma. PixelTether no está afiliado a ningún fabricante.

### Descarga
Los archivos están en **[Releases](../../releases)**:

| Archivo | Para |
|---|---|
| `pixeltether.zip` | app para PortMaster (la mayoría de firmwares). Incluye los dos cores. |
| `PixelTether-v0.8.muxapp` | app para muOS. Incluye los dos cores. |
| `PixelTether-v0.8-gpSP-core.zip` | solo el core de enlace gpSP (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8-Gambatte-core.zip` | solo el core de enlace Gambatte (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8-Source.zip` | copia del código fuente |

Las sumas de verificación están en las notas de la versión.

**Actualizaciones.** PixelTether puede actualizarse solo: *Diagnóstico y estado > Buscar actualización*. También
lo comprueba en silencio unos 5 s cada vez que arranca, pero solo si la consola ya tiene internet (nunca enciende
el Wi-Fi ni cambia tu red); no dice nada si ya estás al día o sin conexión. Cuando hay una versión más nueva, una
consolita salta contenta encima de *Nueva versión X.Y.Z disponible. ¿Actualizar?* (A = actualizar, B = más tarde).
La actualización descarga el mismo `pixeltether.zip` (PortMaster) o `.muxapp` (muOS) de esta página, lo comprueba
(tamaño, SHA-256 de GitHub cuando GitHub lo da, integridad del zip, estructura y versión), conserva tus ajustes y
registros, guarda la versión anterior en una carpeta `.bak` dentro de la carpeta de la app y reinicia la app. Si
algo falla, la versión instalada queda como estaba. Nunca instala cores por su cuenta: si la versión nueva trae
cores de enlace nuevos, ofrece el paso habitual *Instalar cores* después de reiniciar. El paquete no está firmado:
la comprobación garantiza que llegó entero desde las versiones de GitHub de este proyecto, no quién lo compiló. Las
versiones se numeran `0.8.0`, `0.8.1`... y todas siguen disponibles.

No incluye juegos, BIOS ni RetroArch. Usa tus propios juegos obtenidos legalmente.

### Ayuda a que PixelTether funcione en más consolas
PixelTether todavía no se ha probado en consolas reales, así que los informes desde consolas reales son la mejor
ayuda posible. **Deja un comentario en el [hilo de informes de compatibilidad](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1)** (fijado). Si
prefieres un issue aparte, [abre un informe de compatibilidad](../../issues/new?template=compatibility-report.md). Todos los informes llevan la
etiqueta [compatibility](../../issues?q=label%3Acompatibility).

Cuéntanos:
- el modelo de tu consola, y el firmware y su versión;
- qué probaste (Wi-Fi Escuchar / Buscar, Cable dar / recibir, LAN) y qué consola estaba al otro lado;
- qué pasó.

Adjunta estos archivos de `ports/pixeltether/`:
- `pixeltether-diag.txt` (*Diagnóstico y estado > Diagnóstico > Guardar informe completo*, o el port independiente **PixelTether Diagnostics**);
- `pixeltether.log`
- `backend.log`
- `log.txt`

Si el problema pasó dentro de un juego, adjunta también `pixeltether-logs/core-gpsp.log` o `core-gambatte.log` de la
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

*USB Direct: dos consolas esperan el cable y se unen al conectarlo · Wi-Fi Direct: búsqueda, consolas flotando
con nombre corto, código de emparejamiento, conectado · Menú principal: las listas largas siguen bajando.*
Estas animaciones las dibuja el código real de la interfaz (`ui/view.py`) a 640x480 con una conexión **simulada**
([`tools/render_gifs.py`](src/app/pixeltether/tools/render_gifs.py)); no son grabaciones de una consola real.
La misma interfaz se adapta a cualquier pantalla de 320x240 a 1920x1080, en español o inglés.

**Controles:** **cruceta** mueve · **A** (o START) elige · **B** vuelve atrás (en el menú principal: salir) · **SELECT + START** pregunta si salir.
La barra de abajo siempre muestra los botones que funcionan en esa pantalla. Si una lista no cabe, aparecen una
barra de desplazamiento y flechas que parpadean: sigue bajando.

### Cómo se usa

**1. Instala la app en las dos consolas.**
PortMaster → copia `pixeltether.zip` a la carpeta de autoinstalación de PortMaster (o instálalo desde PortMaster);
muOS → instala el `.muxapp` desde Aplicaciones → Archive Manager.

**2. Instala los cores de enlace (una vez, en las dos consolas).**

<img align="right" src="docs/screenshots/es_install_cores.png" width="280" alt="Instalar cores">

Abre **PixelTether** → **Cores**. La app copia los cores gpSP y Gambatte PixelTether junto
a los cores de RetroArch. Alternativa, en la misma pantalla: **Reemplazar cores del sistema** busca los cores
gpSP/Gambatte del sistema en cualquier partición y los reemplaza, guardando una copia que puedes devolver cuando
quieras con **Restaurar cores del sistema**. Si ya son los nuestros responde *"Cores ya instalados."*
<br clear="right">

**3. Conecta las dos consolas** (el mismo método en las dos):

| Método | Mejor para | Cómo |
|---|---|---|
| **Cable** (USB-C) | menor latencia | **Cable** en las dos, y luego los 3 pasos de abajo. Los cables solo de carga no sirven. **Nunca conectes dos puertos que estén dando energía.** |
| **Wi-Fi Direct** | por defecto, sin router | Abre **Wi-Fi** en las dos consolas: se buscan y se muestran solas (no hay que elegir "buscar" o "esperar"). Elige **Encontrada: &lt;nombre&gt;** en una consola; la otra pregunta *"&lt;nombre&gt; quiere enlazar. ¿Aceptar? A=Sí B=No"*. **Sí** las enlaza (aceptar es el consentimiento; la clave de sesión se sigue acordando con el emparejamiento autenticado); **No** muestra *"&lt;nombre&gt; rechazó el enlace"* en la primera. Sin respuesta en 60 s: *"&lt;nombre&gt; no respondió"*. Buscar / esperar a mano siguen en **Avanzado**. (No es Wi-Fi P2P real: una consola levanta un momento un punto de acceso de PixelTether.) |
| **SoftAP** (punto de acceso local) | sin Wi-Fi Direct | Consola 1: **Iniciar SoftAP (anfitrión)**. Consola 2: **Unirse al SoftAP de la otra consola**. |
| **LAN** | misma Wi-Fi de casa | **Iniciar conexión LAN** en las dos. |

<p align="center">
  <img src="docs/screenshots/es_wifi_peers.png" width="260" alt="Consolas encontradas">
  <img src="docs/screenshots/es_pairing.png" width="260" alt="Código de emparejamiento">
  <img src="docs/screenshots/es_usb_connected.png" width="260" alt="USB Direct conectado">
</p>
<p align="center"><i>Consolas encontradas · código de emparejamiento · USB Direct conectado</i></p>

#### Uso del cable

> [!WARNING]
> **ADVERTENCIA: no conectes un puerto OTG con otro puerto OTG.** Ambas consolas pueden dar energía a la vez y esto
> puede dañar los dos puertos. Conecta siempre OTG → puerto DC (carga), o usa un adaptador OTG solo en un lado.

<p align="center"><img src="assets/link-usbc.svg" alt="Enlace por cable USB-C" height="60"></p>

Conecta un cable USB-C desde el puerto OTG de una consola al puerto de carga/DC de la otra (consolas de dos puertos
como RG353V / RG35XX-H). Si las dos consolas tienen un solo puerto, usa un adaptador OTG en una de ellas.

**Si un extremo va al puerto DC (carga) de una consola, el otro debe ir al puerto OTG de la otra consola.**
También puedes usar un adaptador OTG con un cable USB-A a USB-C: el adaptador OTG (lado USB-A) va en el puerto OTG; el
extremo USB-C del cable va en el puerto DC (carga) de la otra consola.

1. En las dos consolas abre **Cable → Cable USB**. Cada vez aparece un aviso corto (nunca OTG con OTG): pulsa **A**
   para seguir o **B** para volver. No hay preguntas sobre papeles: la pantalla dice
   *"Esperando a la otra consola…"* y, cuando las consolas se ven, muestra el papel de esta consola como simple
   información (*Dando energía* o *Recibiendo energía*). La consola con el cable (o el adaptador) en su puerto OTG da
   la energía.
2. Espera a *Conectado*. Desenchufar y volver a enchufar reconecta solo; puedes enchufar el cable antes o después de
   abrir Cable.

Si no se detecta nada en 15 s la pantalla da una pista (puertos, cable de datos, no solo de carga).
**Nunca uses un cable USB-A a USB-A.** Los cables solo de carga no sirven. *Avanzado (diagnóstico)* en la pantalla de
Cable permite elegir a mano el papel de energía; no hace falta para el uso normal.

| Consola | Puertos (hasta donde sabemos) |
|---|---|
| RG353V / RG353VS | El puerto OTG da o recibe datos; el DC solo carga. El cable desde el OTG de la otra consola va al OTG de la RG353V, o el OTG de la RG353V da energía al DC de la otra. |
| RG35XX-H | DC (carga) y OTG. OTG de la consola que da energía → DC de la otra. |
| TrimUI Brick | Puertos Bottom y Top: uno carga (DC), el otro es OTG. OTG → puerto de carga de la otra consola. |
| TrimUI Smart Pro | Charging y Other: "Other" es el puerto OTG. |
| R36S (y clones) | Usa solo su puerto OTG. Funciona cuando da energía (OTG → puerto de datos/carga de la otra consola). Su puerto DC no sirve para enlazar (solo carga, sin datos USB). Las etiquetas y la posición izquierda/derecha cambian según el lote: revisa la marca. |
| Consolas de un solo puerto (RG35XX Plus / 2024 / SP, RG28XX, RG40XX, ...) | Un solo puerto USB-C: usa un adaptador OTG en una consola (dos consolas de un solo puerto), o conecta su puerto al OTG de una consola de dos puertos. |

Dos R36S: OTG ↔ OTG **no se recomienda: riesgo de daño** (los dos puertos OTG pueden dar energía). Si PixelTether ve
que entra energía por su puerto OTG cuando iba a darla, se detiene y lo indica. Los datos de puertos de los equipos
muOS vienen de la documentación de Device Link de muOS.

La R36S no tiene Wi-Fi integrado: para enlazar por Wi-Fi conecta un adaptador Wi-Fi USB en su puerto OTG (la pantalla
de Wi-Fi lo indica y detecta el adaptador en cuanto se conecta). Mientras el adaptador ocupa el puerto OTG, el cable
no se puede usar.

> **Seguridad: nunca conectes dos puertos que estén dando energía.** Si los dos la dan, la app avisa y vuelve a modo
> receptor. Desenchufar y volver a enchufar reconecta solo (hot-plug).

Las direcciones del cable son link-local `169.254.N.1` / `.2`, el mismo esquema que usa muOS.

#### Cómo conectar con una consola muOS

muOS tiene su propio enlace USB, **Device Link**. PixelTether funciona con él de dos maneras.

**A. muOS ↔ muOS (solo cable; la app solo hace falta para instalar los cores)**

1. En las dos consolas, instala los cores una vez: abre **PixelTether → Cores → Instalar / actualizar cores**.
2. En las dos: **Configuración → Conectividad → Direct Link → "USB Cable" = Activado**.
3. Conecta un cable USB-C **de datos** entre los puertos USB de las dos consolas. muOS decide quién da energía.
4. Espera a que muOS muestre el enlace como emparejado. Opcional: abre **PixelTether → Estado y diagnóstico** para ver *"Enlace USB: muOS Device Link"*.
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

Requisitos en la otra consola: TUN más FunctionFS (para recibir) o acceso a USB host (para dar energía). **Estado y diagnóstico →
Permisos y compatibilidad** indica si "muOS Device Link" es compatible.

**C. Solución de problemas**
- Los cables solo de carga no sirven.
- Usa el puerto OTG / de datos.
- Si dice *"Device Link está apagado"*, activa **USB Cable** en muOS.
- Nunca conectes dos puertos que estén dando energía.
- Si falla, abre **Diagnóstico y estado → Diagnóstico → Guardar informe completo** (o ejecuta *PixelTether
  Diagnostics* desde Ports) y adjunta `pixeltether-diag.txt` cuando abras un issue. El informe está anonimizado
  (sin MAC, IP, nombres de redes Wi-Fi, números de serie ni usuarios) y se puede compartir.

**La app.** El menú principal es una cuadrícula: **Wi-Fi, Cable, AP y LAN, Estado y diagnóstico, Cores, Salir**, con iconos animados.
Pulsa **Y** para cambiar el idioma entre inglés y español. Tu consola recibe un nombre divertido al azar
("Tu consola se llama blue123"); usa **Nuevo nombre de consola** para otro. Los controles siguen el mapeo SDL de PortMaster
sin pregunta en el primer uso (la calibración es opcional). La app escribe un registro real, `pixeltether.log`.

**4. Revisa el enlace (opcional).** **Estado de la conexión** muestra el tipo de enlace, el nombre de la otra
consola, la latencia y la señal, y que la *Protección Cable Link* está activada.

**5. Sal de la app sin cortar el enlace:** **Salir manteniendo la conexión** (última opción del menú principal) y
abre tu juego en RetroArch con el core PixelTether.

<p align="center">
  <img src="docs/screenshots/es_status.png" width="300" alt="Estado de la conexión">
  <img src="docs/screenshots/es_main_end.png" width="300" alt="Salir manteniendo la conexión">
</p>

**6. En el juego:** **GBA:** *Quick Menu → Opciones del core → Link Cable Mode → Two local GBAs*.
**GB/GBC:** *Opciones del core → Direct Link Auto*. Los dos jugadores necesitan el juego, o el dueño puede permitir
enviarlo (*Estado de la conexión → Permitir enviar mi juego a la otra consola*); la consola que lo recibe lo guarda
solo en memoria y lo descarta al terminar el enlace.

**7. ¡A jugar!** Para terminar, abre el menú de RetroArch (el enlace termina en las dos consolas) o elige **Desconectar** en la app.

Opcional: *Opciones del core → Cable Link Input Buffer* (0–3 frames o *Automatic*). Más alto = más fluido con
mala conexión; más bajo = menos retardo. Por defecto: 2 (Equilibrado).

### Cómo usar los cores de enlace

> Nota honesta: este flujo sigue el código actual de los cores y **no se ha probado en consolas reales**. Los menús de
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

**Atajo: R2.** Con el core gpSP de PixelTether, **R2** es el botón del enlace y nunca llega al juego (ya no hace avance
rápido):
- **R2 sin enlace** hace por ti los pasos 2-3: pone *Two local GBAs* si hace falta, inicia la conexión y la consola espera
  (*Esperando a la otra consola... R2 = cancelar.*). Pulsa R2 (o elige Start Link Connection) también en la otra consola.
- **R2 mientras esperas** cancela la espera; el juego continúa al instante.
- **R2 con el enlace activo** lo cierra limpiamente en **las dos** consolas (*Cable Link desconectado. Funciones normales
  restauradas.*). Si fue R2 quien puso *Two local GBAs*, vuelve el valor anterior de Link Cable Mode.
Cada pulsación es una sola acción (mantener R2 no hace nada más). Gambatte no tiene atajo R2.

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
3. Cada consola necesita **su propia copia del juego**.
4. Si la otra consola no responde en unos 20 s con una conexión de PixelTether, cambia el modo a otro valor y vuelve a
   ponerlo para reintentar. Con muOS Device Link reintenta solo cada 2 s.

**Mensajes que puedes ver (gpSP)**

| Mensaje (en inglés si RetroArch está en inglés) | Qué significa |
|---|---|
| Esperando a la otra consola... R2 = cancelar. *(Waiting for the other console... R2 = cancel.)* | Esta consola está congelada hasta que la otra elija también *Start Link Connection* (o pulse R2). Pulsa R2 o cambia la opción otra vez para cancelar. |
| Aún no hay enlace: conecta primero ambas consolas en PixelTether. Esperando... *(No link yet: connect both consoles in PixelTether first.)* | Sigue esperando, pero aún no hay conexión de PixelTether (ni muOS Device Link). Conecta ambas consolas en la app PixelTether; la espera continúa sola. |
| No se pudo iniciar Cable Link. Reintentando... *(Cable Link could not start. Trying again...)* | Falló un intento de inicio (por ejemplo, un tiempo de espera); la consola sigue esperando y lo vuelve a intentar. |
| El juego de la otra consola no está disponible en esta. *(The other game is not available on this console.)* | El juego de la otra consola no está aquí y compartir la ROM está desactivado. La espera termina y el juego continúa. |
| Recibiendo juego de la otra consola... NN% *(Receiving game...)* | La otra consola no tenía el juego; se le envía solo a la RAM. |
| Enlace cancelado *(Link cancelled)* | Pulsaste R2 o cambiaste la opción otra vez mientras esperabas. |
| Primero pon Link Cable Mode en Two local GBAs *(Set Link Cable Mode to Two local GBAs first)* | *Link Cable Mode* no está en *Two local GBAs*. |
| Ya conectado *(Already linked)* | El enlace ya está en marcha. |

**Reglas de la sesión.** Mientras estás enlazado, **avance rápido, pausa y guardados de estado terminan la sesión** (como
abrir el menú de RetroArch). Ambas consolas deben usar la misma versión de PixelTether y el mismo core.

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
| **Abrir el Quick Menu / menú de RetroArch** en cualquiera de las dos | A los 400 ms el enlace termina en **las dos** consolas; ambos juegos siguen en un jugador. (Intencional: el atajo del menú nunca se bloquea; es *la* forma de salir del enlace.) |
| **Guardar / cargar estado** | El enlace termina en las dos y luego se guarda / carga el estado. |
| **Avance rápido, rebobinar, cámara lenta, avance por frame** | El enlace termina en las dos y luego se ejecuta la función. |
| **Trucos** (aplicar o quitar) | El enlace termina en las dos y luego se aplican. |
| **Reset** | El enlace termina en las dos y luego se reinicia el juego. |
| **La otra consola deja de responder 3 s** (fuera de alcance, cable desconectado, apagada, colgada) | Termina el enlace: *"Cable Link desconectado. Funciones normales restauradas."* |
| **Faltan entradas durante 2,5 s** con la otra consola aún conectada (p. ej. se pausó) | Termina el enlace en las dos. |
| **Las dos copias del juego divergen** (falla la comprobación de estado) | Termina el enlace en las dos en vez de seguir desincronizado. |
| **Pulsar Desconectar** en la app | Terminan el enlace y la conexión de red; se restauran tus ajustes de red. |
| **B (atrás) en la pantalla de Cable / Wi-Fi, o Start+Select para salir** | Un intento que aún no enlazó termina en el acto y el Wi-Fi vuelve exactamente a como estaba al abrir la app (radio encendida/apagada, red, tu propio anclaje). Un enlace ya establecido también se desconecta en el acto (sin preguntar). El Wi-Fi / anclaje cambiados en **Diagnóstico y estado** pasan a ser el estado a conservar. |
| **Memoria insuficiente** para la segunda GBA, consola incompatible, juego no disponible | El enlace no empieza (un mensaje explica por qué); el juego sigue solo. |
| La búsqueda no encuentra consola en 10 s / la preparación no termina en 30 s | *"Conexión no encontrada."* / *"No se pudo iniciar Cable Link."* |

Los mensajes salen en inglés o español según el idioma de RetroArch.
Los cambios de opciones que afectan a la emulación (recompilador, límite de sprites, búfer) esperan a que termine el enlace.
Con el cable *convencional* de netplay de RetroArch (no un enlace PixelTether), guardar/cargar estado, trucos y reset se
rechazan, porque el core no puede cerrar esa conexión.

### Solución de problemas: registros de los cores
Los cores de enlace escriben un registro **junto a tu juego**, en una carpeta `pixeltether-logs` dentro de la carpeta de ROMs:
- `<carpeta de ROMs>/pixeltether-logs/core-gpsp.log` (GBA) y `<carpeta de ROMs>/pixeltether-logs/core-gambatte.log`
  (GB/GBC). El registro empieza vacío cada vez que cargas un juego y tiene un tope de unos 512 KB. Guarda la identidad de
  la sesión (versión del core, recompilador o intérprete, BIOS oficial o integrada con su suma de control, suma de control
  del juego, las opciones de las dos consolas, tamaño y suma de control de la memoria de guardado) y cada evento del
  enlace. También se escribe una copia en `/tmp/pixeltether/`.
- Si las dos copias de un juego divergen (*las dos copias del juego divergen*, arriba), gpSP escribe además
  `<carpeta de ROMs>/pixeltether-logs/divergence/`: las dos GBA en el fotograma que falló y en la comprobación anterior,
  más `info.txt`. Comparar las carpetas de las dos consolas con `python3 tools/pt_divdiff.py <carpeta 1> <carpeta 2>`
  muestra qué parte del estado de la GBA difiere. Cada divergencia nueva sustituye al volcado anterior.
- Si la carpeta de ROMs es de solo lectura, no se escribe nada en ella: el registro queda en `/tmp/pixeltether/` y el
  volcado va a la carpeta de guardado de RetroArch (`pixeltether-divergence`). PixelTether nunca escribe nada más en la
  carpeta de ROMs y nunca modifica tus juegos.

Adjunta `core-gpsp.log` / `core-gambatte.log` de **las dos** consolas (y la carpeta `divergence`, si existe) a un informe
de compatibilidad. Contienen nombres de archivo y sumas de control de tu juego y BIOS, nunca su contenido.

### Cómo se hizo
- **Punto de partida:** los cores libretro de código abierto [gpSP](https://github.com/libretro/gpsp) y
  [Gambatte](https://github.com/libretro/gambatte-libretro) (GPL-2.0). Cada cambio está en una serie de parches en
  [`patches/`](patches) sobre la copia original.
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
  arm64/armhf; firmwares y herramientas de red simuladas para la app (≈480 pruebas).
- **Con ayuda de IA:** diseñado y desarrollado con Claude (Anthropic) mediante Claude Code, registrando cada resultado
  con su nivel real de evidencia ([KNOWN-ISSUES](docs/KNOWN-ISSUES.md)).
- **Arte:** generado por [`tools/make_art.py`](tools/make_art.py); la app dibuja ella misma sus consolas pixel art, iconos y
  animaciones ([`ui/art.py`](src/app/pixeltether/ui/art.py), [`ui/scenes.py`](src/app/pixeltether/ui/scenes.py)); el texto pixelado usa Terminus Font (OFL 1.1).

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
