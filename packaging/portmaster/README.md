# PixelTether

Plug & Play & Transfer. A small link app plus patched libretro link cores (gpSP, Gambatte,
and optional NES / SNES / Neo Geo / N64 / PS1 link cores) for playing linked games with friends.

- Needs: the firmware's Python 3 (PortMaster already requires it) and SDL2. No runtime download.
- Data: nothing is uploaded automatically. No ROMs, no BIOS images are included; supply your own.
- Status: v0.10.27 pre-release, being tested on real consoles (RG353V dArkOS, RG34XX-SP muOS,
  Miyoo Flip Knulli, RG35XX-H muOS). Known issues:
  https://github.com/alemoraninstitucional-debug/pixeltether/blob/main/docs/KNOWN-ISSUES.md
- Cores have their own releases (gpSP 2.3.14, Gambatte 1.4.1, NES/SNES/Neo Geo 1.5.0, N64 and PS1 1.6.4 on Vulkan, N64 1.6.4 and PS1 1.6.3 on OpenGL);
  Settings & status > Check for update downloads and installs only what changed (keeps conf/ and
  logs, previous app version in .bak/ without its cores).
- Core names & saves: installed as their own files (Cores menu), gpSP and Gambatte call themselves
  "gpSP PixelTether" and "Gambatte PixelTether" (own options and per-core save folders; existing
  saves from the old stock-named folder are copied, never moved). Replaced system cores keep the
  stock name. Leftover copies of older PixelTether versions are cleaned automatically (only ours);
  on ArkOS / dArkOS, link cores are added to EmulationStation's core list (restart ES to pick them).
- **R2** starts / cancels / ends the link (**R3** on N64 and PS1), and holding **L2** fast-forwards
  only when there is no link (not on N64 and PS1, where L2 is a button of the game).
- Wi-Fi rooms: console rooms run on 2.4 GHz (channel 6). Create room on one console, Search rooms and
  Join on the other; the room asks to accept. After a Wi-Fi link each console picks its connection
  mode (Normal / Optimized / Turbo; B keeps the highlighted one). Manage Wi-Fi networks in Settings &
  status > Wi-Fi (on-screen keyboard).
- Phone rooms (Android): PixelTether Room (android-v0.4.30, Android 10+, arm64; GBA rooms
  field-tested, other systems on PC only) hosts 2-4 player rooms ("Android server", fixed 192.168.49.100-249 with
  no gateway/DNS; R2 in gpSP 2.x uploads game + state; phone can also play as Player 1).
- Diagnostics & logs: after Diagnostics, with internet, the app offers a QR code to open a pre-filled
  post in the "Diagnósticos" GitHub Discussions (anonymized summary; full pixeltether-diag.txt stays
  on the console). Logs: pixeltether.log, backend.log, pixeltether-diag.txt (this folder) and
  <ROM folder>/pixeltether-logs/core-gpsp.log or core-gambatte.log.
- R36S and RK3326 consoles with a legacy USB port: never connect two of them port to port (possible
  port damage); never connect OTG to OTG; use Wi-Fi with a USB adapter in each. The app shows a
  caution badge and a warning before the cable starts.

Thanks to the gpSP (GPLv2), Gambatte (GPLv2) and PortMaster authors.
Licenses: see licenses/.
