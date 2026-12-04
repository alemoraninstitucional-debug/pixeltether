# PixelTether v0.7 — binding contract between workstreams

Base: v0.6 (see INTERFACES.md; everything there stays valid unless changed here).
Work tree: /root/gbl/v07 (WSL `Ubuntu-24.04-SOD-Recovery`). App: src/app/pixeltether.
Hard rules: no ROM/BIOS, no passwords in code/logs, no sudoers edits, no chmod 777, no PolicyKit
changes, no permanent kernel changes, never replace RetroArch, never claim device results.
INTENTIONAL, DO NOT CHANGE: frontend stops calling retro_run > 400 ms (RetroArch quick menu)
→ the Cable Link session ends on both consoles; games continue single-player; no auto-reconnect.

## 1. File ownership (only the owner edits; others request changes via the coordinator)
| Owner | Files |
|---|---|
| coordinator (gpSP) | src/gpsp/**, tests/pt_*.c, tests/roms/**, scripts/build_*.sh, scripts/test_all.sh |
| gambatte | src/gambatte/**, tests/gambatte/** |
| network | backend/{ptctl,linkd,broker,contract,net_*,diag}.py, backend/fakes/**, backend/tests/test_net_*, test_ptctl_*, test_broker_* |
| cores | backend/{cores,firmware,retroarch,protection}.py, backend/fakes_fw/**, backend/tests/test_cores_*, test_firmware_*, test_protection_*, test_retroarch_*, packaging/**, src/probe/** |
| ui | ui/**, locales/**, tests/test_ui_*, tools/fake_ptctl.py, tools/render_previews.py |

## 2. status.json (written by linkd, read by cores; atomic write; mode 0644 dir 0755)
Existing fields stay. New/required in v0.7:
- `state`: "connected" only after mutual confirmation (below). Cores start only then.
- `session_id` (16 lowercase hex chars, new per connection) and `session_key` (64 lowercase hex chars, 32 random bytes,
  new per connection; HMAC-SHA256 key for both cores) are NOT in status.json (it is world-readable). They are in
  `session.json` in the SAME directory as status.json: one line `{"session_id": "...", "session_key": "..."}`, mode 0600,
  atomic (tmp created O_CREAT|O_EXCL 0600, fsync, rename), owned by the uid/gid that launched the app (SUDO_UID/SUDO_GID
  when linkd runs as root, else its own). Present only while state is "connected"; deleted on every disconnect/exit path
  and at linkd start. Never logged. status.json carries `paired: true|false` instead.
- `local_ip`, `peer_ip`, `iface`: cores bind their sockets to `local_ip`.
- `profile`: "normal" | "low_latency" | "turbo" | "auto" (effective Wi-Fi profile).
- `qos`: true if cores should mark game packets (IP_TOS 0xB8 / SO_PRIORITY 6).
- `protection`: {"applied": bool, "suspended": ["rewind_enable", ...], "refused": [...]}.

## 3. Pairing and mutual confirmation (network + ui)
- linkd peers run finite-field Diffie-Hellman (RFC 7919 ffdhe2048, Python `pow`) over their
  control channel; session_key = HKDF-SHA256(shared, salt=session_id, info="pixeltether v0.7").
- Both consoles show the same 4-digit pairing code = first 2 bytes of HMAC(session_key,"pair") mod 10000.
- LAN and SoftAP: user must confirm the code on both consoles (`ptctl pair confirm|reject`).
  Wi-Fi Direct and USB: confirmation screen shown too, auto-accepted after 0 s only if the
  transport is already authenticated (WPA2 group / point-to-point cable); still displayed.
- Version check in the handshake: protocol "pt7"; mismatch → msg.version_mismatch.

## 4. Core wire security (coordinator for gpSP, gambatte for Gambatte)
- Cores read session_id/session_key from session.json (see section 2), never from status.json. Every UDP datagram and TCP frame carries session_id (8 bytes) + 8-byte truncated
  HMAC-SHA256(session_key, header||payload). Wrong id/tag/length → dropped and counted, never parsed.
- Hard size limits per message type; ROM ≤ 32 MiB; savestate ≤ 1 MiB; reject otherwise.
- Gambatte: mutual challenge-response with session_key right after TCP connect, then frames.
- Sockets bound to `local_ip`; no listener on 0.0.0.0 when status.json gives local_ip.
- Nothing received from the network is ever passed to a shell, exec or the broker.

## 5. Cable Link Session Protection (core-side, both cores; spec §13)
While a link session is active (Gambatte Direct Link connected; gpSP Automatic cable with a
remote peer, or Two local GBAs session):
- `SET_FASTFORWARDING_OVERRIDE {fastforward=false, inhibit_toggle=true}` (released on end).
- retro_serialize / retro_unserialize called BY THE FRONTEND return false
  (blocks save/load state, undo, rewind, run-ahead, preemptive frames, auto-save/load state).
  Internal snapshots use separate internal functions (never retro_serialize).
- retro_cheat_set / retro_cheat_reset: ignored. retro_reset: ignored.
- Core options that change emulation (frameskip etc.) are frozen at session start.
- Each frame read `GET_THROTTLE_STATE`: SLOW_MOTION, FRAME_STEPPING or REWINDING (or FF if
  the override was not honoured) → end the session safely with the notice below.
- Internal saves (SRAM/Flash/EEPROM) keep working; only the local player's save is persisted;
  the hidden GBA's save never touches storage.
- Notices via SET_MESSAGE_EXT, language from GET_LANGUAGE (Spanish if RETRO_LANGUAGE_SPANISH):
  - "Cable Link protection enabled." / "Protección Cable Link activada."
  - "This function is unavailable during Cable Link." / "Esta función no está disponible durante Cable Link."
  - "Cable Link disconnected. Normal controls restored." / "Cable Link desconectado. Funciones normales restauradas."
  Rate-limited: at most one notice per kind per 3 s.

## 6. Frontend-side protection (cores workstream, backend/protection.py)
- `check(fw_ctx) -> {"incompatible": [{"key","value"}], "can_suspend": [...], "cannot": [...]}`
  reading the effective retroarch.cfg: rewind_enable, run_ahead_enabled,
  preemptive_frames_enable, savestate_auto_save, savestate_auto_load, fastforward_ratio,
  slowmowtion_ratio, cheat related auto-apply, frame-advance/pause hotkeys present (info only).
- `apply(fw_ctx)`: writes a reversible core override (RetroArch `config/<library_name>/<library_name>.cfg`
  for our two cores only) disabling them; backup + manifest; atomic.
- `restore(fw_ctx)`: restores byte-identical originals. Idempotent. Called by linkd on every
  disconnect path and at linkd start (crash recovery).
- linkd (network) calls apply on connect, restore on disconnect; result goes to status.json.

## 7. ptctl additions (network owns ptctl.py; JSON out, exit 0/1, errors {"error": "msg.*"})
- `diag --count N | --seconds S [--pattern input60|cablelink|rom|savestate|bidir] [--size B]`
  N up to 1 000 000; incremental stats (bounded memory): min, p50, p95, p99, p999, max, jitter,
  loss, dup, reorder, throughput, cpu; plus signal_dbm, freq_mhz, width_mhz when available.
  Runs in linkd; `diag status` (progress) and `diag cancel`. Never auto-started.
- `profile get | set normal|low_latency|turbo|auto` — apply, verify each setting, report
  {"applied":[...],"unsupported":[...],"failed":[...]}; previous values restored on disconnect.
  No channel change during a session; no encryption change; regulatory domain untouched.
- `perms` — report: firmware, version, arch, retroarch_elf, euid, user, net_manager,
  auth ("root"|"esudo"|"sudo-n"|"none"), wifi_direct, softap, usb_gadget, ip_config, qos,
  powersave, cores_dir_access, default_core_support; each with "ok"/"missing:<what>".
- `pair status | confirm | reject` (§3).
- `usb start` reports state "waiting_usb" until a link is seen ("Waiting for USB connection...").
- `cores install | update | set-default | restore | uninstall | info` (cores owns cores.main).
- `protection check | apply | restore` (forwarded to protection.py).
Privileges: the PortMaster launcher exports `PT_ESUDO` (value of PortMaster's $ESUDO, may be
empty when already root). ptctl uses: euid 0 → direct; else PT_ESUDO if non-empty; else `sudo -n`;
else msg.no_root. Only backend/broker.py runs privileged commands, from a closed list.

## 8. gpSP core options (coordinator)
- `gpsp_serial` unchanged labels: Disabled / Automatic / Two local GBAs.
- New `gpsp_link_buffer`: "2" default; "0" Experimental, "1" Low Latency, "2" Balanced,
  "3" Stable, "auto" Experimental. Negotiated at session start: both must agree on the value
  (auto → host picks from measured RTT and announces it); never changed mid-session.
- New messages: "Connection not found." / "Conexión no encontrada.";
  "Insufficient memory for replicated Cable Link." / "Memoria insuficiente para iniciar Cable Link replicado."

## 9. New msg keys (ui adds EN+ES text for all of them)
msg.version_mismatch, msg.pair_rejected, msg.pair_timeout, msg.core_dir_not_found
("Core directory not found." / "Directorio de cores no encontrado."), msg.auto_default_unsupported
("Automatic configuration is not supported on this firmware." / "Configuración automática no
compatible con este sistema operativo."), msg.core_load_failed, msg.abi_incompatible,
msg.protection_refused, msg.waiting_usb, msg.diag_cancelled, msg.profile_partial.
