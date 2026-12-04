# Changelog

## v0.7 "Universal Compatibility, Performance & Stability" — 2026-12-03 (not tested on hardware)

### Compatibility
- ARM cores built in a Debian buster chroot: gpSP arm64 needs GLIBC_2.27, armhf GLIBC_2.28;
  Gambatte the same with GLIBCXX_3.4.21. `pt_probe` load probe per architecture.
- Packager prefers the buster builds and refuses any core needing a newer glibc than its variant.
- Core installer: "Replace system cores" searches every mounted partition for `gpsp*.so` /
  `gambatte*.so`, replaces writable copies in place (backup, sha256, manifest, rollback) and restores
  them from the menu ("Restore system cores"); "Cores already installed." when they are already ours.
  Never remounts, never writes to read-only filesystems.
- Broker: privileged elevation limited to a closed list (`ptctl.py`, `cores.py _priv replace|restore <id>`).

### App (visual design)
- New pixel-art look, same functions: illustrated scenes above the menus, icons in the main menu,
  colored button hints, scrollbar and blinking arrows when a list continues.
- USB Direct: two consoles waiting for the cable ("Waiting for connection"); on hot-plug the plugs
  join and "Connection successful!" is shown.
- Consoles found are shown as floating consoles with short names (max 12 characters, numbered if
  repeated); hardware addresses are no longer shown.

### Link (gpSP)
- Protocol v2: session id + HMAC-SHA256 tag on all traffic, per-type limits, ROM ≤ 32 MiB,
  state ≤ 1 MiB, peer address filtering, bind to the link interface, QoS marking.
- Session key only in `session.json` (0600, owner = player); refused if readable by others.
- `gpsp_link_buffer`: 0 / 1 / 2 (default) / 3 frames or automatic (from measured RTT).
- Cable Link protection: quick menu ends the link on both consoles (400 ms rule, intentional).
  Save/load state, fast-forward, rewind, slow motion, frame advance, cheats and reset end a replicated
  link on both consoles, then run normally. `menu_pause_libretro` forced on during a link and restored.
- Memory: hidden copy parked on every glibc; namespace malloc limited to one arena; `__ctype_init`
  on shadow threads (fixed an armhf crash on reconnect); scratch buffer and saved BIOS freed on deinit.
  x86_64: 100 link/unlink cycles flat (~10 MiB).

### Gambatte
- Direct Link: mutual HMAC-SHA256 authentication, framed traffic, key from session.json,
  session protection (game-altering functions end the link). 271 tests × 5 builds.

### Tooling and docs
- `scripts/build_all.sh`, `test_all.sh`, `package_all.sh`; diagnostics collector `pt_collect.sh`.
- Full license texts in `licenses/` (GPL-2.0, Terminus Font OFL 1.1).
- New docs: BUILD, ARCHITECTURE, KNOWN-ISSUES, BENCHMARK-MEMORY, MEMORY-MANAGEMENT,
  CABLE-LINK-PROTECTION, AUDITORIA-INICIAL, PROTOCOL, NETWORK-BROKER.

## v0.6 "Universal" — 2026-12-03 (local only)
- gpSP "Two local GBAs" across two consoles (replica session, DRC on all copies), menu ends the link.
- Gambatte Direct Link Auto. SDL2 app (EN/ES), Wi-Fi Direct / USB / SoftAP / LAN, core installer,
  firmware adapters, PortMaster and muOS packages.
