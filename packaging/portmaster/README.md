# PixelTether

Plug & Play & Transfer. A small link app plus two patched libretro cores (based on
gpSP and Gambatte) for playing GB/GBC/GBA games with a friend on a second handheld.

- Needs: the firmware's Python 3 (PortMaster already requires it) and SDL2. No runtime download.
- Data: nothing is uploaded anywhere. No ROMs, no BIOS images are included; supply your own.
- Cores are installed only from inside the app (Cores menu) into the firmware's own
  core folder, tracked by a manifest, and can be uninstalled again.
- Status: v0.8.2 pre-release, being tested on real consoles (RG353V, Miyoo Flip, RG35XX-H). Known issues:
  https://github.com/alemoraninstitucional-debug/pixeltether/blob/main/docs/KNOWN-ISSUES.md
- Logs for reports: pixeltether.log, backend.log, pixeltether-diag.txt (this folder) and, from inside a game,
  <ROM folder>/pixeltether-logs/core-gpsp.log or core-gambatte.log.
- Updates: Settings & status > Check for update (needs internet; keeps conf/ and logs, previous version in .bak/ without its cores).
- Wi-Fi: on one console Create room, on the other Search rooms and Join; the room asks to accept.
- After a Wi-Fi link each console picks its connection mode (Normal / Optimized / Turbo; B keeps the highlighted one).
  Wi-Fi band 2.4 / 5 GHz in Settings & status > Wi-Fi (Wi-Fi country automatic; greyed out only without 5 GHz hardware).
- Settings & status > Wi-Fi: on/off, search and join networks (on-screen keyboard), forget a network.
- Cores have their own versions; Check for update downloads only the cores that changed.
- Cores: leftover copies of older PixelTether versions are removed (only ours); Diagnostics shows
  "Cores installed: N".
- In both link cores (gpSP and Gambatte), L2 starts / cancels / ends the link. R2 is never touched: it stays
  RetroArch's (e.g. fast-forward).
- R36S and RK3326 consoles with a legacy USB port: never connect two of them port to port (possible port damage);
  use Wi-Fi with a USB adapter in each. The app shows a caution badge and a warning before the cable starts.

Thanks to the gpSP (GPLv2), Gambatte (GPLv2) and PortMaster authors.
Licenses: see licenses/.
