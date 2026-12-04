# PixelTether v0.7 — Architecture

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
  authorization; state snapshot; both sides verify engine (DRC/interpreter) and hashes.
- End: END_REQ/ACK/COMMIT on both sides. Quick menu (core not run for > 400 ms) or any
  game-altering frontend function (save/load state, FF, rewind, slow motion, frame advance, cheats,
  reset) ends the link on both consoles; no silent reconnect.
- Memory: the hidden copy is **parked** between sessions (deinit, .bss scrubbed, .data restored,
  JIT range kept reserved), because glibc < 2.34 cannot reuse `dlmopen` namespaces.

## Wire protocol v2 (`docs/PROTOCOL.md`)
16-byte tag on every TCP frame, UDP input/NACK and beacon: 8-byte session id + 8 bytes of
HMAC-SHA256 over a domain byte (T/U/N/B), the payload and (TCP) an implicit sequence number. Unknown
types and oversize frames are rejected; packets from other addresses are dropped.

## Gambatte Direct Link Auto (`src/gambatte/PIXELTETHER.md`)
Real-time serial link over TCP with mutual HMAC-SHA256 authentication and framed traffic; the same
session.json key; the same protection rules (game-altering functions end the link).

## App (`src/app/pixeltether`)
- `ui/`: SDL2 via ctypes, English/Spanish (persisted), layout adapts to the screen size.
- `backend/ptctl.py`: CLI used by the UI (JSON in/out). `linkd.py`: link daemon, writes `status.json`
  and `session.json`. `broker.py`: the only code that runs privileged, with a closed list of
  operations (network setup, `cores.py _priv replace|restore <entry-id>`); it never runs commands
  received from the network.
- `net_*.py`: Wi-Fi Direct (wpa_supplicant P2P), SoftAP, LAN, USB gadget, pairing, profiles, diagnostics.
- `cores.py`: installs PixelTether cores, or replaces the system's gpSP/Gambatte cores in place on
  any writable partition (backup + manifest + restore), validated with `pt_probe`.
- `protection.py`: checks and applies RetroArch settings that must hold during a link
  (e.g. `menu_pause_libretro = true`) and restores them afterwards.
- `firmware.py`, `retroarch.py`: firmware detection and per-firmware adapters.
