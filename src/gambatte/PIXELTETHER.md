# PixelTether changes to Gambatte (v0.8.1, core 1.1.0)

Base: libretro/gambatte-libretro (GPLv2), copied pristine in the first commit of
this repository. Everything below is on top of it. The core is built as
`gambatte_pixeltether_libretro.so` ("PixelTether Link (Gambatte)", for GB/GBC games).
"Contract" below refers to the app ↔ core interface (session.json, status.json, protection rules),
described in the main repository's `docs/PROTOCOL.md` and `docs/CABLE-LINK-PROTECTION.md`.

## v0.8
* The link is found through linkd's `link.sock` (SO_PEERCRED) with `session.json` as fallback; a core
  running as root accepts the player's session file; precise EN/ES "no link" reasons.
* muOS Device Link: the core reads the muOS link status (or the `usblink` interface) and links with no
  PixelTether session (address-derived key: integrity only).
* Log: `<ROM folder>/pixeltether-logs/core-gambatte.log` (truncated at game load, ~512 KB cap, silently
  skipped when the folder is not writable) with build, game name / sha256 / size and save memory
  size / hash, plus the copy in `/tmp/pixeltether/`.

## v0.8.1
* **L2** = link button (descriptor "Link: start / cancel / end"), edge-triggered in `retro_run`: idle -> sets
  `gambatte_gb_link_mode` to Direct Link Auto through `RETRO_ENVIRONMENT_SET_VARIABLE` (when needed), starts the link and
  pauses the game while waiting (`video_cb(NULL)` dupe, the emulation is not run); waiting -> cancel; linked ->
  `endLink("ended with L2 on this console")`. The previous link mode is restored. R2 is never read or swallowed.
* Close reasons: every `stop()` / `endLink()` / drop carries a reason, logged as `closed: <why>; bad_frames=..
  bad_bytes=.. tx rx, up X.Y s, transfers, unanswered, bytes`; a stats line every 30 s (`PIXELTETHER_LINK_STATS_MS`
  overrides it for tests); link options (`gb_hwmode`, `gb_bootloader`, `gb_link_mode`) at start.
* Identity side channel, TCP 56401 (`PT_ID_PORT`), separate from the serial socket so the 56400 protocol is unchanged:
  the host listens on `local_ip` and accepts only the link peer; the guest retries. Message
  `"PTID" | role | u16 len | text | HMAC-SHA256(key, "PTID" | role | session_id | text)`, 6 s deadline, joined from
  the main thread. Logs the other console's core / game / size / sha256, "same game on both consoles" or a WARNING
  plus the on-screen notice "The other console is running a different game: <name>" (EN/ES). A v0.8.0 peer never
  answers: "identity of the other console not received". Tested both ways against the released v0.8.0 cores.

## Core 1.1.0 (gambatte-v1.1.0): infrared (GBC)
* Core options (category Game Link): **Infrared (GBC)** `gambatte_pt_ir` (default off) and **Link Cable
  (PixelTether)** `gambatte_pt_cable` (default on; with both off the cable is used). Both are logged with the link
  options and sent in the identity text.
* One connection (TCP 56400, the same pt7 session and frames) carries the cable and the infrared port. The identity
  text gains `ir=1` when infrared is on; infrared frames are sent only to a console that announced `ir=1`, so a
  1.0.x core (or infrared off) sees exactly the 1.0.x protocol. With the cable off, cable requests of the other
  console are answered with 0xFF at once (an unplugged cable) and the link stays up.
* libgambatte hooks (`src/pt_ir_hook.h`, NULL = upstream behaviour): CGB reads and writes of RP (FF56), the end of
  `CPU::runFor` and serial starts (time), `resetCounters` (rebase).
* Timing: reports of the port state (LED, listening) with a game-time stamp (2^22 Hz units, double speed halved);
  the host ties the two timelines once both consoles listen (meet: host time, guest time); a read at time t sees the
  other LED as it was at t + offset - 4096 (about 1 ms); a read whose data has not arrived waits (pauses the game) up
  to 3 s and asks the other console to report once it gets there. A console that waits first sends its own
  progress, so two waiting consoles always unblock each other. While waiting, a cable request of the other console
  is answered first (the read is restarted after `checkSerial`).
* Wire: flags 0x40..0x5F (cable frames use 0, 1, 128): 2-frame delta reports (19-bit delta, want flag), 6-frame
  long messages (first report, meet, meet ack, untie). Log: `infrared: on for both consoles`, `timelines tied`,
  `untied (<why>)`, totals at close.
* Credit: the approach (time-stamped state reports, one meet, a fixed visibility lag, pausing the reader) follows
  Squirbie/handheld-link-cores, gb-gambatte-link patches 0002-0005 (GPL-2.0). The code here is a separate
  implementation over the PixelTether transport.
* Tests: `tests/gambatte/gb_duo.c` scenario `ir` with the CGB test ROMs `ir_tx.gbc` / `ir_rx.gbc`
  (`gen_link_roms.py`), all option combinations in `tools/t_ir_gambatte.sh` (and the released 1.0.0 core as the
  other console on arm64).

## What changed

* Core option `gambatte_gb_link_mode` ("Game Link Mode") has the value
  **Direct Link Auto** (v0.6). "Network Server" / "Network Client" are untouched.
* `libgambatte/libretro/pt_directlink.{h,cpp}` (Linux only, C++98-style, pthread):
  `PtLink`, a `gambatte::SerialIO` carrying the stock 2-byte Gambatte serial data over TCP 56400.
* v0.7 adds `pt_wire.h` + `pt_sha256.h` (copied unmodified from gpSP `libretro/pt_sha256.h`):
  SHA-256, HMAC-SHA256, handshake and frame primitives (C-compatible, also used by the tests).
* `libretro.cpp`: option parsing, `retro_run` wrapper, notices, session protection hooks.

## Wire security (contract 4)

status.json fields read: `state`, `role`, `peer_ip`, `local_ip`, `qos`. The credentials
`session_id` (16 hex) and `session_key` (64 hex) are read ONLY from `session.json`
(`{"session_id": "...", "session_key": "..."}`, mode 0600, owned by the running user or root) in the
directory of the status.json in use (`$PIXELTETHER_STATUS`, else `/tmp/pixeltether`, else
`/run/pixeltether`). No fallback to status.json: a missing, group/world-readable or malformed
session.json, or a missing/invalid `local_ip`, = not connected ("Connection not found."). The key is never logged and is wiped from memory
when the link ends.

* Sockets are bound to `local_ip` (host: listener `local_ip:56400`, no 0.0.0.0 listener;
  guest: bind `local_ip:0` before connect). Host only accepts `peer_ip` if given.
* `TCP_NODELAY` is set and verified with `getsockopt` (link refused if not active).
  `qos:true` sets `IP_TOS 0xB8` and `SO_PRIORITY 6`; the effective values are logged.
* Handshake ("pt7"), 3 s limit, non-blocking from `retro_run`:
  HELLO (28 B) = `"PT" 0x07 role nonce16 session_id8`; version byte != 7 -> rejected with the
  notice "Cable Link version mismatch." / "Versión de Cable Link incompatible.".
  AUTH (33 B) = `'A' + HMAC-SHA256(key, "pt7-auth"|role|nonce_sender|nonce_receiver|session_id)`.
  Both sides verify (constant time); failure -> "Cable Link authentication failed." /
  "Falló la autenticación de Cable Link.". The guest gives up (no retry); the host closes that
  connection, keeps listening until the window ends (max 5 rejected peers), no second notice.
* Framing after the handshake: fixed 23 byte frames
  `session_id[8] seq[4] len[1]=2 payload[2] tag[8]`, tag = first 8 bytes of
  HMAC-SHA256(session_key, dir|session_id|seq|len|payload), `dir` = sender role (implicit, stops
  reflection), `seq` per direction (stops replay/reorder). Wrong session id/length/tag/sequence:
  the frame is dropped and counted, payload never parsed. Resync after garbage or oversized
  input by sliding one byte at a time; link dropped after 4096 garbage bytes or 64 consecutive
  bad frames. Counters are logged when the link closes (`bad_frames=`, `bad_bytes=`).
* Size limits: hello/auth/frame lengths are fixed, receive buffer 256 B, status file read capped at 4 KiB.
  (The core has no ROM or savestate transfer; those limits do not apply here.)
* Nothing received from the network reaches a shell, exec or any other process.

## Cable Link Session Protection (contract 5)

Active from "Cable Link connected." until the link ends (any reason):

* Behaviour (user decision 2026-12-03): a game-altering frontend function does not get refused, it ENDS the
  link and then runs normally in single-player mode. `retro_serialize`, `retro_unserialize`, `retro_cheat_set`,
  `retro_cheat_reset` and `retro_reset` called while linked close the link cleanly (the peer sees EOF and ends
  too; both show "Cable Link disconnected. Normal controls restored.") and then execute as usual. No
  fast-forward override is requested any more; fast-forward is caught by the throttle check below.
  The quick-menu hotkey is never blocked (the 400 ms rule below still ends the link). In-game saves
  (`RETRO_MEMORY_SAVE_RAM`, RTC) are untouched and keep working.
* Option updates that arrive while linked are deferred and applied when the link ends (changing
  the link mode itself is still honoured and ends the link; no silent relink).
* Every frame `GET_THROTTLE_STATE`: slow motion, frame stepping, rewinding or fast-forward
  -> the link is ended (peer sees EOF, ends too).
* Notices via `SET_MESSAGE_EXT` (fallback `SET_MESSAGE`), English or Spanish by `GET_LANGUAGE`,
  protection/auth kinds rate limited to one per kind per 3 s: "Cable Link protection enabled.",
  "Cable Link disconnected. Normal controls restored."
  (replaces the v0.6 "Continuing in single-player mode." text).
* Unchanged: link created only at game load or when the mode changes to Direct Link Auto;
  frontend not calling `retro_run` for > 400 ms ends the link on both sides (intentional); no
  automatic reconnect; bounded waits (250 ms reply timeout, max 8 outstanding replies).

## Build

    tools/build_gambatte.sh x86_64|arm64|armhf               # host compilers
    TOOLCHAIN=buster tools/build_gambatte.sh arm64|armhf     # chroot /opt/pt-buster (gcc 8.3, glibc 2.28)

Builds in a scratch copy (`tmp/`), output `build/gambatte-<arch>[-buster]/gambatte_pixeltether_libretro.so`
plus `.info`. The buster mode bind-mounts the tree on `/opt/pt-buster/work` if needed, compiles with
`chroot /opt/pt-buster`, and prints the maximum GLIBC/GLIBCXX/CXXABI versions from `objdump -T`
(x86_64 is not available there).

## Tests (loopback 127.0.0.x)

    tools/t_gambatte.sh x86_64|arm64|armhf [scenario...]     # TOOLCHAIN=buster: harness built with gcc 8,
                                                              # QEMU uses the chroot's glibc 2.28 sysroot
    tools/t_gambatte_all.sh [buster]

`tests/gambatte/gen_link_roms.py` writes two tiny hand-assembled ROMs (master/slave, MBC1+8 KiB
battery RAM; each valid transfer is mirrored into SRAM). `tests/gambatte/gb_duo.c` forks the
consoles as processes, plays the frontend (messages, language, throttle state,
save/load state, cheats, reset, SRAM save) and acts as a raw TCP peer for attack cases.

Scenarios: `link`, `link_guestfirst`, `stall`, `nopeer`, `notconn`, `default_off`, `manual`
(all from v0.6), plus `auth` (two cores, local_ip 127.0.0.2/.3, qos TOS check, no 127.0.0.1 listener,
wrong-peer rejection), `badkey` (different keys: both reject, EN/ES notices, no data),
`rawpeer` (pt6 hello, wrong key, wrong session id, garbage handshake; then 80 valid frames mixed with
10 injected bad-tag/bad-sid/bad-len/replayed/oversized/stray/noise items: the slave ROM sees exactly
the 80 valid bytes, bad frames counted), `protect` (each of save state, load state, cheat set, cheat reset, reset ends the link on both
consoles, then succeeds, both games keep running, no relink, no FF override calls, SRAM kept), `throttle` (frame stepping, fast-forward, slow motion, rewinding each end the link, no relink,
relink by re-selection), `wire` (SHA-256/HMAC RFC vectors, frame rejection codes), `nosession` (no session.json, or mode 0644: not connected). The link scenarios also check that status.json carries no key and the log never shows it.

Results (checks passed / failed), x86_64 native, arm64 (qemu-aarch64), armhf (qemu-arm) and the
buster builds of arm64/armhf: `tools/t_gambatte_all.sh buster` (logs in `logs/`).
Buster maxima: arm64 GLIBC_2.27 / GLIBCXX_3.4.21 / CXXABI_1.3; armhf GLIBC_2.28 / GLIBCXX_3.4.21 / CXXABI_1.3.

## Limits / not verified

* This is a **real-time TCP link, not lockstep**. Gambatte runs each console on its own clock;
  timing-sensitive games or games that start a transfer before the peer has armed its slave
  can lose or delay bytes, desync, or hit the 250 ms reply timeout.
* Authentication protects against peers without `session_key`; frames are authenticated, not
  encrypted (an on-path observer can read the serial bytes). Truncated 8 byte tags.
* A host without `peer_ip` accepts any LAN address for the handshake (max 5 failures).
* Frontend-side protection (rewind, run-ahead, auto-state) is the cores workstream's job; this core
  only ends its own link when they are called. SRAM is persisted by the frontend, not the core.
* Only tested with two synthetic ROMs; no commercial game was tried.
* NOT verified on hardware: no device, firmware, RetroArch frontend, real network (Wi-Fi Direct /
  hotspot / USB), real menu behaviour or on-screen messages. QEMU runs are user-mode emulation on
  loopback; the harness stands in for the frontend.
* Windows/macOS builds get a stub: Direct Link Auto just reports "Connection not found.".
