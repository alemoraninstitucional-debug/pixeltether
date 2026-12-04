# ROADMAP — PixelTether

## v0.6 "Universal" (this release, not published)
- gpSP: Link Cable Mode = Disabled / Automatic / Two local GBAs; "Two local GBAs" across two
  consoles via replica session (each console runs both GBAs, inputs exchanged, hash-checked),
  recompiler on all copies, END_REQ/ACK/COMMIT, menu → link ends on both, no auto-reconnect.
- Gambatte: Direct Link Auto.
- App: SDL2, EN/ES (persisted), Wi-Fi Direct / USB / Local Hotspot / LAN, status, core
  install/manage with default-core backup/restore, Exit keeps the connection.
- Firmware adapters: muOS (full), ArkOS/dArkOS (partial), read-only firmwares (detect + explain).
- Packages: PortMaster pixeltether.zip (+ gameboylink.zip alias), muOS .muxapp.

## Next (needs hardware — see BLOCKERS.md)
1. Physical run on RG34XX SP (H700): two units, Wi-Fi Direct then USB, four GBAs on DRC,
   CPU/temperature/battery over 30 min.
2. Verify the mmap JIT path on a real kernel (B2); keep static `.jit` as fallback.
3. RetroArch menu detection through the frontend's own status channel (B3), watchdog as fallback.
4. RK3326 / RK3566 runs (ArkOS, dArkOS, ROCKNIX); confirm paths in COMPATIBILITY.md.
5. USB gadget persistence on H700 (B4).

## Later
- Read-only firmwares: install cores into a user cores folder where the firmware supports it.
- Spectator / save transfer between consoles.
- Release only after the user authorizes it: full GPL text + source offer, real screenshots.
