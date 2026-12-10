# PixelTether Room (Android) — next version spec (android-v0.2.0 + console app as needed)

Source: the maintainer's requests (2026-12-06 .. 12-10). Evidence rules as everywhere: label PC / QEMU / phone / console.

## A. Main screen ("Abrir sala servidor" / "Open server room") — everything usable with touch AND a gamepad
Under the button, the options (remembered):
- Frequency: 2.4 GHz / 5 GHz (WifiP2pConfig.Builder.setGroupOperatingBand; 5 GHz only if the phone supports it, else
  greyed with a reason). Never turns off the phone's normal Wi-Fi.
- Connection quality: Normal / Optimizada / Turbo (same meaning as the consoles: Turbo turns power save off and keeps
  the CPU/Wi-Fi awake (WifiLock HIGH_PERF / LOW_LATENCY, WakeLock); Optimizada = WifiLock high perf; Normal = none).
- "Play on this phone" (the phone is one of the players): on = choose the system (GBA now; GB/GBC, NES, SNES, Neo Geo
  later) and the ROM (Storage Access Framework picker, remembered by URI permission) and optionally its save (.sav /
  .srm next to it or picked). Off = the system is the one the first console uploads.
- Capability check when opening: CPU cores / RAM / JIT probe / a short benchmark of one GBA frame. If the phone cannot
  run the chosen number of GBAs at full speed: a popup recommending to pair only one console (2 players). If it can:
  nothing is shown.
- Search rooms (next part C): list console rooms and other phone rooms; join one.

## B. Game screens
- Phone is a player: only the phone's own game on screen (aspect-correct, integer scale when possible), audio, on-screen
  controls (GBA layout: D-pad, A, B, L, R, Start, Select; translucent, resizable later) OR a native gamepad (option);
  the others' screens are hidden. A **menu button** (top corner, and Select+Start / gamepad Mode key) opens an overlay
  menu WITHOUT pausing the emulation: Core options (the core's libretro variables: list + change, applied live like
  RetroArch; options that are unsafe during a link are shown disabled), Controls, Connection status, End game.
- Phone is not a player (GBA): the 2-4 games in a grid (2x2 / 1x2), video at reduced rate if needed. A button
  "Connection status" swaps the screens for the stats grid of every slot (name, state, ping, input delay, stalls,
  resyncs, frame); same button swaps back.
- The phone instance of a player runs exactly like the others (same link server, same transcript rules); the phone's
  inputs enter the scheduler with the same input delay as consoles.

## C. Phone works like a console (part C of this version)
- Search rooms: console rooms (PixelTether-* SSIDs, PSK derivation of net_wfd.py) and phone rooms (DIRECT-PT-*). Join
  with WifiNetworkSpecifier (Android 10+) without dropping internet where possible.
- In a console room the phone is a console: pairing PTC7 + the same link protocols as the console cores (gpSP twin/
  replica cable link, Gambatte direct link, lockstep cores) using the same cores built for Android.
- In another phone's room the phone is a client like a console (pth_client).
- Other emulators: Gambatte (GB/GBC) PixelTether core; NES/SNES/Neo Geo lockstep cores + Android builds of FCEUmm /
  Snes9x / FBNeo. Later N64 / PS1 (not this version).
- The official cores are downloaded from this repository's releases (trusted SHA-256 list, as the APK already does).

## D. Controls
- Option: on-screen controls or native gamepad (auto-switch when a gamepad connects, to on-screen when it disconnects).
- Configure controls: assign every core button to a gamepad key; presets "Nintendo layout" (A right / B bottom) and
  "Xbox layout" (A bottom / B right); saved per gamepad name.
- All screens navigable with the gamepad (focus order, A = confirm, B = back) and by touch.

## E. Rules kept
- Phone never sends a ROM to a console for GBA (N64/PS1 later may, temporary, per the 2026-12-10 decision).
- Only trusted official cores; release-signed APK; self-update unchanged; no personal data in requests.

## F. Field report 2026-12-10 (RG353V + phone): the room stopped answering while the phone screen was off
The pairing request waited and timed out ("the phone did not respond"); after reopening the app it accepted. Likely
battery optimization (Doze / OEM app killer) stopped the room. In this version:
- RoomService stays a foreground service with an ongoing notification for the whole room; hold a partial WakeLock and a
  WifiLock (HIGH_PERF; LOW_LATENCY on Android 10+) while the room is open (released on close).
- When opening the first room: if the app is subject to battery optimization (PowerManager.isIgnoringBatteryOptimizations
  false), explain why and offer ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS (REQUEST_IGNORE_BATTERY_OPTIMIZATIONS
  permission; sideloaded app), plus a short hint for OEM settings (Xiaomi/MIUI "Autostart / No restrictions", Samsung
  "Never sleeping apps", Huawei "App launch") with a button to the app's settings page.
- Keep the screen on while a room is open with consoles in it (FLAG_KEEP_SCREEN_ON in the room screen), optional.
- Console side (app): when pairing with a phone room times out, the message says to check that PixelTether Room is open
  on the phone and not paused by battery saving (EN/ES).

## G. Background players (maintainer, 2026-12-10)
Main-screen option "Turn off video and audio of the background players" (ES "Desactivar video y audio de los jugadores
en segundo plano"), ON by default. ON + phone not a player: service only (status / stats screen, no taps, no audio).
OFF + not a player: spectator grid (video taps, no remote audio). Phone as a player: only its own audio and screen; with
the option ON no taps on other slots; OFF: optional "Show the other players" from the in-game menu (video only).
