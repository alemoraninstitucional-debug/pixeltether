# PixelTether v0.8 — Architecture

```
 Console A                                         Console B
 ┌──────────────────────────────┐                   ┌──────────────────────────────┐
 │ PixelTether app (SDL2 menu)  │  pairing (code,   │ PixelTether app              │
 │  ptctl ─ broker ─ linkd      │◄─ mutual confirm)►│  ptctl ─ broker ─ linkd      │
 │        │ writes status.json  │                   │        │                     │
 │        │ + session.json 0600 │                   │        │                     │
 │ RetroArch                    │                   │ RetroArch                    │
 │  gpSP core: GBA A (visible)  │  TCP: control,    │  gpSP core: GBA B (visible)  │
 │   └ hidden copy: GBA B       │  ROM/state xfer   │   └ hidden copy: GBA A       │
 │     (dlmopen namespace)      │◄─ UDP: inputs ───►│     (dlmopen namespace)      │
 └──────────────────────────────┘  HMAC-tagged v2   └──────────────────────────────┘
```

## gpSP "Two local GBAs" replica link
- Each console runs **both** GBAs: its own (visible) and a hidden copy of the other one, loaded with
  `dlmopen` into a separate linker namespace (`libretro/twin_host.c`). The two GBAs are linked through
  an in-process deterministic serial link (`twin_link`).
- Only inputs travel over the network (`libretro/replica_net.c`). Both consoles step the same two GBAs
  with the same inputs in lockstep and compare state hashes; a mismatch ends the link instead of
  desyncing silently. The local input buffer (`gpsp_link_buffer`, 0–3 frames or automatic from RTT)
  hides network latency.
- Session start: ROM of the other console is transferred into RAM only (memfd), with the user's
  authorization; state snapshot including the cartridge save memory; both sides verify engine
  (DRC/interpreter) and hashes. Each console announces the option values its GBA really runs with, and the
  hidden copy uses them. The RTC is pinned to a deterministic clock for the session.
- Divergence: on the first hash mismatch both consoles dump both GBAs (failing frame and previous check) to
  `<ROM folder>/pixeltether-logs/divergence/` before ending the link; `tools/pt_divdiff.py` compares two dumps.
- R2 in the visible core toggles the link (start + wait / cancel / END_REQ; gpSP 1.2.0+ and every PixelTether core;
  L2 was used from v0.8.1 up to gpSP/Gambatte 1.1.x, moved because N64 games use L2 as the Z trigger on these
  handhelds). L2 fast-forwards while held when there is no link; while a link is starting or active, fast-forward is
  off and RetroArch's own fast-forward hotkey is blocked, returning when the link ends.
- End: END_REQ/ACK/COMMIT on both sides. Quick menu (core not run for > 400 ms) or any
  game-altering frontend function (save/load state, rewind, slow motion, frame advance, cheats,
  reset) ends the link on both consoles, then runs; no silent reconnect. (Fast-forward is off and blocked during a
  link instead of ending it.)
- Memory: the hidden copy is **parked** between sessions (deinit, .bss scrubbed, .data restored,
  JIT range kept reserved), because glibc < 2.34 cannot reuse `dlmopen` namespaces.

## Wire protocol v2 (`docs/PROTOCOL.md`)
16-byte tag on every TCP frame, UDP input/NACK and beacon: 8-byte session id + 8 bytes of
HMAC-SHA256 over a domain byte (T/U/N/B), the payload and (TCP) an implicit sequence number. Unknown
types and oversize frames are rejected; packets from other addresses are dropped.

## Gambatte Direct Link Auto (`src/gambatte/PIXELTETHER.md`)
Real-time serial link over TCP with mutual HMAC-SHA256 authentication and framed traffic; the same
session.json key; the same protection rules (save/load state, cheats and reset end the link first, then run;
fast-forward is off and blocked while starting or linked). R2 starts (setting *Direct Link Auto*), cancels or ends the
link and the game pauses while waiting, while L2 fast-forwards while held with no link (Gambatte 1.2.0+; L2 was used
from v0.8.1 up to gpSP/Gambatte 1.1.x). Every close is logged with its reason, plus 30 s stats; an identity side
channel (TCP 56401, HMAC, 6 s deadline) compares the two games without changing the serial protocol (older cores still
link; only the button differs per console).

## Board facts (`backend/board.py`, v0.8.1)
`legacy_port()` classifies the OTG port as `usb-c` / `legacy` / `unknown` from read-only sysfs and device-tree facts;
`rk3326_legacy()` names the RK3326 legacy-port family. `ptctl board` serves both to the UI (caution badge on the Cable
tile, warning popup with a scared Pixelthe) and the USB diagnostics (*Port type*). Nothing is ever written.

## App (`src/app/pixeltether`)
- `ui/`: SDL2 via ctypes, English/Spanish (persisted), layout adapts to the screen size.
- `backend/ptctl.py`: CLI used by the UI (JSON in/out). `linkd.py`: link daemon, writes `status.json`
  and `session.json`. `broker.py`: the only code that runs privileged, with a closed list of
  operations (network setup, `cores.py _priv replace|restore <entry-id>`); it never runs commands
  received from the network.
- `net_*.py`: Wi-Fi (P2P, or "fake Wi-Fi Direct": one console starts an access point and the other joins), LAN,
  USB cable (role detection, gadget, muOS Device Link compatible transport, userspace USB relay for kernels
  without USB network functions or TUN), pairing, profiles, diagnostics.
- The cores find the active link through linkd's socket (`link.sock`, SO_PEERCRED) with `session.json` as fallback;
  on muOS they can also read the muOS Device Link status.
- `cores.py`: installs PixelTether cores, or replaces the system's gpSP/Gambatte cores in place on
  any writable partition (backup + manifest + restore), validated with `pt_probe`.
- `protection.py`: checks and applies RetroArch settings that must hold during a link
  (e.g. `menu_pause_libretro = true`) and restores them afterwards.
- `firmware.py`, `retroarch.py`: firmware detection and per-firmware adapters.
- `updater.py`: in-app updater (`ptctl update check|apply`): GitHub releases list, semantic version compare,
  verified download, staging + swap + rollback inside the app's own folder, `.bak/` with the previous version.
  The UI exits with code 77 and the launchers start it once more. Since v0.8.2 it also reads core releases
  (`<id>-vX.Y.Z`, paged list, never "latest") and updates only the changed cores (`apply_cores`, same checks,
  journaled swap) without a restart; `coreversion.py` / `corecatalog.py` hold the version strings, manifests and the
  data-driven core catalog (see COMPATIBILITY.md).
- `net_profile.py`: Wi-Fi connection modes (Normal / Optimized / Turbo), offered by the UI right after a Wi-Fi link.
  `broker.band5_room()`: read-only 5 GHz room capability (Wi-Fi band setting).

## Logs
- App: `pixeltether.log`, `backend.log` in the app folder; anonymised report `pixeltether-diag.txt`.
- Cores, only with the core option *PixelTether: Write Logs* on (`PIXELTETHER_LOGS` in the environment for tests): `<ROM folder>/pixeltether-logs/core-gpsp.log` and `core-gambatte.log` (truncated at game load, ~512 KB
  cap, silently skipped when the folder is read-only) plus a copy in `/tmp/pixeltether/`.
