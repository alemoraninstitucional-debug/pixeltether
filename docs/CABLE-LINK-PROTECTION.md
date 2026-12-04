# Cable Link Session Protection (spec §13, revised 2026-12-03)

While two consoles are linked, nothing may change one side's emulated state or timing on its
own: the other console would desynchronise or receive corrupt link data.

**Rule (user decision 2026-12-03):** during a replicated link (gpSP "Two local GBAs" between two
consoles, Gambatte Direct Link), any RetroArch function that alters the game **ends the link
cleanly on both consoles** — exactly like opening the quick menu — and then runs normally in
single-player mode. Nothing the player does is silently refused.

Status: implemented and tested with harnesses on x86_64 and under QEMU (arm64, armhf).
**Not verified inside a real RetroArch on a device.**

## When it is active

| Core | Active while |
|---|---|
| gpSP | "Two local GBAs" session, from preparing (before the initial states are taken) until it ends; conventional cable over RetroArch netpacket (RFU / Poké / AW1 / AW2 / generic modes) |
| Gambatte | Direct Link connected |

The hidden (shadow) GBA of gpSP is never protected: it is driven by the link itself.

## Behaviour per function

| Function | How the core sees it | Replicated link | Conventional cable (netpacket) |
|---|---|---|---|
| Quick menu / RetroArch menu / pause | `retro_run` stops | 400 ms rule ends the link on both consoles | Unchanged |
| Save state / load state | frontend calls `retro_serialize` / `retro_unserialize` | Link ends on both, then the state is saved / loaded | Refused, notice |
| Fast forward (hotkey, toggle, gpSP turbo) | `GET_THROTTLE_STATE` = FAST_FORWARD; gpSP turbo override | Link ends on both, then fast forward runs | Inhibited (`inhibit_toggle`) |
| Rewind, slow motion, frame advance | `GET_THROTTLE_STATE` every frame | Link ends on both | Cable unplugged (`seriallink_reset`) |
| Cheats | `retro_cheat_set` / `retro_cheat_reset` | Link ends on both, then cheats apply | Refused, notice |
| Reset | `retro_reset` | Link ends on both, then the game resets | Refused, notice |
| Emulation-affecting options (gpSP `gpsp_drc`, `gpsp_sprlim`, buffer) | option update | Applied after the session | Applied after the session |

A conventional cable is RetroArch's own connection: the core cannot close it, so there the
functions stay refused.

**The quick-menu / RetroArch-menu hotkey is never blocked.** It is the way to leave the link:
opening the menu on *either* console stops the hidden gpSP instance on *both* consoles. The
console that opened the menu stops running the core; after 400 ms its link thread runs the
END_REQ → END_ACK → END_COMMIT exchange, and the other console closes its hidden copy too and
keeps playing alone. Every function in the table above ends the link through the same path.

Never affected: normal game buttons, and in-game saves (SRAM / Flash / EEPROM) — the game keeps
saving during the link.

## Frontend settings (`protection.py check|apply|restore`)

Some RetroArch features call `retro_serialize` every frame without the player asking (rewind
buffer, run-ahead, preemptive frames) or load states on their own (auto save/load state, cheats
applied on load). With the rule above they would end the link right after it starts, so the
service suspends them for the session through the per-core override files: all-or-nothing,
with a backup, restored on every exit path. It also forces `menu_pause_libretro = "true"`
for the session, so that opening the menu really pauses the core and the 400 ms rule fires.
Firmware paths for those files are unverified except muOS (see COMPATIBILITY.md).

## Notices (EN / ES, at most one per kind every 3 s)

- "Cable Link protection enabled." / "Protección Cable Link activada."
- "Cable Link disconnected. Normal controls restored." / "Cable Link desconectado. Funciones normales restauradas."
- Conventional cable only: "This function is unavailable during Cable Link." / "Esta función no está disponible durante Cable Link."

The language comes from `RETRO_ENVIRONMENT_GET_LANGUAGE`.

## Limits

- `GET_THROTTLE_STATE` is an experimental libretro call. A frontend without it gives no
  throttle information; then fast forward, rewind and slow motion are not detected, and only
  save/load state, cheats and reset end the link.
- If the service could not suspend run-ahead or the rewind buffer (read-only config), the link
  ends as soon as RetroArch calls `retro_serialize` for them.
- Hotkeys are handled by the frontend: the core reacts to their *effect*, not to the key press.
