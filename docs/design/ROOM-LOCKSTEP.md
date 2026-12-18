# Multi-System Lockstep Rooms Hosted by Android (`pt_host` + `ptlock` + Gambatte)

> **Status:** Design document (no code changes). Facts cite verified `file:line` in `mirror-core`; design items are explicitly tagged **[PROPOSAL]**.

---

## 1. Current-State Map (Verified Facts)

### 1.1 `src/pt_host` — Phone-Room Server & Client (GBA Only Today)
- **Public API & Session Kinds** (`src/pt_host/include/pt_host.h:13-14,22,35-61,87-99,104-130,212-250`): `PTH_MAX_PLAYERS = 4`; only `PTH_KIND_LINKED` exists today (`PTH_KIND_SHARED` is reserved in the header comment). `struct pth_backend` abstracts libretro instances (including 4-port `set_input(inst, port, buttons)` at `:45`). `pth_host_add_local` (`:212`) reserves slot 0 for the phone; `pth_host_frame` / `pth_host_audio_read*` provide triple-buffered RGB565 video and a lock-free stereo int16 audio ring.
- **Wire Protocol & Framing** (`src/pt_host/include/pth_proto.h:14-100`, `src/pt_host/src/proto.c:18-57,120-162`):
  - Ports: UDP `47771` (`PTH_PAIR_PORT`, PTC7 pairing), TCP `47775` (`PTH_PORT`, game control/data), UDP `47775` (`gfd`, PTU1 side channel).
  - Handshake (`PTH_VERSION = 2`): 12-byte preamble `"PTH2" + sid[8]`, server replies `"PTH2" + nonce[16]`, both derive a 32-byte connection subkey via `HKDF-SHA256(pair_key, salt=nonce, info="PTH2 conn")` (`server.c:1527-1537`, `client.c:460-472`). Sealed messages: `u32 len | u8 type | u8 flags | u16 0 | u64 seq | body | HMAC-SHA256[:16]` with direction `'C'`/`'H'`. `pth_seal`/`pth_open` (`proto.c:22,50`) enforce the direction invariant: server sends only `type >= 0x80` and never sends a ROM.
  - Message types (`pth_proto.h:32-61`): C→H `PTH_HELLO (0x01)`, `PTH_ROM_OFFER (0x02)`, `PTH_ROM_CHUNK (0x03)`, `PTH_STATE (0x04)`, `PTH_READY (0x05)`, `PTH_INPUT (0x06)`, `PTH_HASH (0x07)`, `PTH_CORE_CHUNK (0x08)`, `PTH_BYE (0x09)`, `PTH_PONG (0x0A)`. H→C `PTH_WELCOME (0x81)`, `PTH_ROM_NEED (0x82)`, `PTH_ROM_HAVE (0x83)`, `PTH_NOTICE (0x84)`, `PTH_START (0x85)`, `PTH_TRANSCRIPT (0x86)`, `PTH_CORE_NEED (0x87)`, `PTH_RESYNC (0x88)`, `PTH_END (0x89)`, `PTH_ROSTER (0x8A)`, `PTH_REFUSE (0x8B)`, `PTH_PING (0x8C)`, `PTH_CORE_HAVE (0x8D)`, `PTH_STATE_HAVE (0x8E)`, `PTH_DELAY (0x8F)`, `PTH_UDP (0x90)`.
  - Caps & Limits (`pth_proto.h:25-30,63-81`): `PTH_MAX_BODY` 1 MiB, `PTH_MAX_ROM` 32 MiB, `PTH_MAX_CORE` 16 MiB, `PTH_MAX_STATE` 2 MiB, `PTH_CHUNK` 64 KiB; `PTH_CAP_DYN_DELAY (0x01)`, `PTH_CAP_UDP (0x02)`. PTU1 (`PTU_MAX 1400`, key `HKDF(conn_key, 0, "PTU1 udp")`): `PTU_HELLO (0x01)`, `PTU_INPUT (0x06)` (window ≤32 frames), `PTU_TRANSCRIPT (0x86)` (window ≤8 frames + optional pending `PTH_DELAY`).
- **Server Runtime** (`src/pt_host/src/server.c`): Single-thread `poll()` loop (`pth_host_run`, `:1752-1920`). Socket QoS (`tune_game_socket`, `:34-41`): `TCP_NODELAY`, `IP_TOS 0xB8` (DSCP EF), `SO_PRIORITY 6`, `TCP_THIN_LINEAR_TIMEOUTS`. Adaptive delay (`compute_adaptive_delay`, `:390-417`): `PTH_AUTO_DELAY_MAX = 4` (`:52`), budget `rtt_ms * 0.5 + 1.25 * jitter_ms + 2.0`, hysteresis 2 s up / 6 s down (`:1890-1904`). Pairing (`pair_rx`/`pair_tick`, `:1577-1674`) stores up to `MAXK = 32` keys for 12 h (`:45-46`). Listener recovery handles Android `SOCK_DESTROY` (`listener_check`, `:1732-1750`). GBA-specific assumptions: `pth_gba_header_ok` (`trust.c:11-19`, called at `server.c:1352,2097`), `GBA_FRAME_S` (`280896/16777216`, `:109`), `retro_gpsp_twin_*` symbols (`cache_slot_fns`, `:419-429`), and coroutine linked scheduler (`src/pt_host/src/linked.c:38-112`).
- **Pairing, Crypto, Trust, Libretro Adapter & Client**:
  - `src/pt_host/src/pair.c:8-9,50-202` + `crypto.c:13-281`: RFC 7919 `ffdhe2048` + `HKDF-SHA256("pixeltether v0.7")`, magic `"PTC7"`, wire-compatible with `src/app/pixeltether/backend/net_pair.py:34-259`.
  - `src/pt_host/src/trust.c:29-111`: SHA-256 + size + ABI + build ID allowlist (`pth_core_trusted`).
  - `src/pt_host/adapters/libretro/pth_libretro.c:50,117-123,396-398,486,515`: generic libretro backend (per-slot `dlopen` copies on Android, `dlmopen` on glibc), already supports 4 joypad ports (`buttons[4]`), refuses `RETRO_ENVIRONMENT_SET_HW_RENDER` (`:396-398`), caps `lr_load` ROM read at 64 MiB (`:486`).
  - `src/pt_host/src/client.c:121-655`: reusable C client (`pth_client_*`), consumed by `src/gpsp/libretro/phone_room.c:510-776` (which detects `peer_kind == "android_host"` via `replica_read_link_phone`, `src/gpsp/libretro/replica_net.c:407-430`, and supports `PT_PHONE_TEST` env hook at `phone_room.c:18,190-215`).

### 1.2 `src/ptlock` — 2-Player Peer-to-Peer Lockstep Core (NES / SNES / Neo Geo)
- **Wrapper architecture** (`src/ptlock/ptlock.c:245-292,966-1202`, `ptlock_cfg.h:5-26`, `Makefile:1-19`, `tools/build_ptlock.sh:1-34`): Compiled once per system (`PTL_SYS_NES`, `PTL_SYS_SNES`, `PTL_SYS_NEOGEO`) into `{nes,snes,neogeo}_pixeltether_libretro.so`. Dynamically `dlopen`s stock core (`fceumm`/`nestopia`, `snes9x*`, `fbneo`/`geolith`) from its own folder or `PTL_STOCK_DIR` (on Android, tries `lib<name>.so` first, `ptlock.c:266-271`).
- **Transport & Wire** (`ptlock.c:65-73,379-456,542-611`): TCP port `56400` (`PTL_PORT`), fixed `PTL_DELAY = 2`, `PTL_HASH_EVERY = 120`, `PTL_MAX_MSG = 32 MiB`. Reads link credentials from `pt_li_get` (`src/ptlock/pt_linkinfo.h:527-561` — tries `link.sock`, `@pixeltether-link`, `status.json`+`session.json`) or `pt_muos_get` (`ptlock.c:461-493`). Handshake: `"PL"` v1 + `pt_auth_tag` (`pt_wire.h:90-100`, detects Gambatte `"PT"` magic and refuses at `:599`). Messages: `T_IDENT (1)`, `T_REFUSE (2)`, `T_OPTS (3)`, `T_STATE (4)`, `T_READY (5)`, `T_INPUT (6)` (`u32 frame | u16 pad`), `T_HASH (7)` (`u32 frame | u64 fnv1a`), `T_END (8)`, each authenticated with HMAC-SHA256[:16] (`"ptl1"`, `:381-397`).
- **Session Mechanics** (`ptlock.c:348-376,750-774,800-946`): Hard-coded 2 ports (`pad_port[2]`, `port > 1` returns 0 at `:359`). Compares `sys`, `core` (`library_name library_version`), `rom` SHA-256, and `bios` SHA-256 (`neogeo.zip` at `:1051-1078`). Host sends `T_OPTS` + `T_STATE` (both reload same state at `:840,872`); guest snapshots its own game (`own_snap`, `:852-854`) and freezes `sram_sh` (`:750-774`) so RetroArch autosave never sees host SRAM. `run_linked` (`:897-946`) blocks on `pthread_cond_timedwait` up to `PTL_PEER_WAIT_MS = 6000 ms` (`:910-912`); hash mismatch ends the link (no resync, `:934-939`).

### 1.3 Gambatte Direct Link (GB / GBC)
- **Transport & Serial/IR** (`src/gambatte/libgambatte/libretro/pt_directlink.h:48-75,115-166`, `pt_directlink.cpp:226-250,456-467,559-635,835-946,1219-1299`): 2-player TCP `56400` (`PT_LINK_PORT`) + side identity TCP `56401` (`PT_ID_PORT`, `"PTID"`). Mutual `pt7` handshake (`"PT\x07"`, `pt_wire.h:8-24`), followed by fixed 23-byte authenticated frames carrying 2-byte `{data, flag}` payloads: cable serial (`flag` 0/1/128) via `PtLink::send` (`PT_REPLY_TIMEOUT_MS = 250`, `:1230-1260`) and `PtLink::check` (`:1262-1280`), plus GBC IR (`flags 0x40..0x5F`, `:1290-1299`). Watchdog closes link on >400 ms `retro_run` stall (`PT_STALL_MS`, `:49,493-505`).

### 1.4 Android App & Console Backend Paths
- **Android** (`src/android/app/src/main/`):
  - `RoomService.kt:28-43,103-183,193-257`: Foreground service owning `WifiDirectRoom` (`DIRECT-PT-*`, `192.168.49.1`), WakeLock/WifiLock, and `NativeHost.start(..., maxPlayers=4, ...)` (GBA-only; `readRom` caps at `TrustList.MAX_ROM = 32 MiB`). `ACTION_OPEN_CONSOLE` (`NetLink` / `pt_netlink.c:484-542`, advertising `"pk":"console"` + `@pixeltether-link`) exists but `tileConsole` is hidden (`activity_main.xml:547-552`, `visibility="gone"`).
  - `MainActivity.kt:156-248,519-560,659-675` & `activity_main.xml:732-785`: `systemGroup` already has `sysGba` checked and GB/NES/SNES/Neo Geo `RadioButton`s disabled (`android:enabled="false"`).
  - `GameActivity.kt:45-151,609-741`: Plays phone's local GBA slot (`TouchPadView` + `GameSurfaceView` + `AudioPump` via `NativeHost` / `pthost_jni.c:254-323,454-475` which hard-codes `"gpsp"` at `:280`).
  - `EmuActivity.kt:42-156,269-319`, `PlayActivity.kt:24-258`, `Systems.kt:15-148`, `TrustList.kt:28-492`: Runs GBA, GB/GBC, NES, SNES, Neo Geo locally via `pt_frontend.c` (`Frontend.kt`), pulsing R2 (bit 13) to link; `TrustList.downloadNeoGeo` (`TrustList.kt:266-492`) already implements verified on-demand HTTPS zip download (`pt-trust` SHA-256 + ELF check) into `filesDir/cores/neogeo`.
  - `RoomJoin.kt:26-123`: Joins another phone's `DIRECT-PT-*` Wi-Fi Direct group via `WifiNetworkSpecifier` + `NetLink.open(..., "guest", ...)` and sets `gameRoom = (peer_kind == "android_host")` (`:97-100`).
- **Console Backend** (`src/app/pixeltether/backend/`):
  - `contract.py:35-38,53-62,158-167`: Defines `PHONE_HOST = "192.168.49.1"`, `PHONE_PREFIX = "DIRECT-PT-"`, `DIAG_PORT = 47771`, `GAMBATTE_PORT = 56400`, `SERVER_PORT = 47775`.
  - `net_wfd.py:91-133,574-606,722-775`: Joins `DIRECT-PT-*` with derived WPA2 PSK (`psk_for`), picks deterministic static IP `192.168.49.100..249` (`choose_phone_ip`), returns `peer_kind = "android_host"`.
  - `linkd.py:380-400,958-1188`: Pairs via `net_pair.py` (PTC7 on UDP 47771), keeps link alive with `RoomWifiWatch`/`RoomGoneWatch`, and publishes `peer_kind: "android_host"`, `server_port: 47775`, `session_id`, `session_key` over `link.sock` / `@pixeltether-link` (`:392-399`).
  - `cores.py:43-66` & `corecatalog.py:37-46,93-143`: Built-in `gpsp` and `gambatte`; catalog supports downloadable `<id>-vX.Y.Z` cores. `KNOWN_SYSTEMS` already lists `nes, snes, neogeo, n64, psx` (`corecatalog.py:40-41`), while `CAPABILITIES` (`:44`) currently allows only `link-serial`, `link-ir`, `rfu` (`netplay-lockstep` is in `KNOWN_CAPABILITIES` at `:45` but not yet enabled in `CAPABILITIES`).

---

## 2. Proposed Architecture for Multi-System Lockstep Rooms **[PROPOSAL]**

### 2.1 Placement: Inside `pt_host` as New Room Kinds (Not a Sibling Library)
Add two room kinds to `pt_host` alongside `PTH_KIND_LINKED` (GBA):
- **`PTH_KIND_LINKED`** (existing): GBA cable link with headless twins + per-frame link transcripts.
- **`PTH_KIND_LOCKSTEP`** (new): NES, SNES, Neo Geo, PS1, N64 star lockstep server.
- **`PTH_KIND_SERIAL_RELAY`** (new): GB/GBC 2-player serial + IR byte relay (see §4.2).

**Why inside `pt_host`:**
1. **Single ownership of ports & sockets:** UDP `47771` (PTC7 pairing), TCP `47775`, and UDP `47775` (PTU1) live in one `poll()` loop (`server.c:1752-1920`) together with field-hardened Android fixes (`listener_check` for `SOCK_DESTROY`, `refuse()` FIN-drain, `tune_game_socket` DSCP EF `0xB8` / `TCP_THIN_LINEAR_TIMEOUTS`, `keys[MAXK]` 12 h LRU).
2. **Full reuse of proven transport & timing:** PTH2 per-connection HKDF subkeys, direction-checked HMAC framing, PTU1 sliding-window UDP side channel, RTT/jitter `PTH_PING/PONG`, and `compute_adaptive_delay` (`PTH_AUTO_DELAY_MAX = 4`, `rtt/2 + 1.25*jitter + 2 ms` scaled by system frame period instead of hard-coded `GBA_FRAME_S`).
3. **Unified JNI & local player pipeline:** `pth_host_add_local`, `pth_host_frame`, `pth_host_audio_read_wait`, `pth_host_stats`, `pth_host_core_options`, and `GameActivity` stay single-path.

### 2.2 Star Lockstep Topology & State Authority
- **Every player runs the same core and exact same ROM (+ BIOS):** Only controller inputs travel every frame (`~2–10 bytes/player/frame`).
- **Phone NOT playing (relay-only star server):** The phone runs **0 emulator instances** (zero emulation CPU/RAM cost on the phone). Consoles connect as slots `0..N-1` (slot 0 = Player 1). The server validates matching `(sys_id, core_ident, rom_sha256, bios_sha256)`, requests Player 1's core options and initial savestate (`PTH_LS_STATE_REQ`), relays them to slots `1..N-1` (never transferring any ROM), and then merges inputs per frame `f` into a single `N`-player input vector broadcast over PTU1 + TCP fallback.
- **Phone playing too:** The phone reserves slot 0 (Player 1) via `pth_host_add_local` and runs **1 local libretro instance** inside `pth_host` using `pth_backend` (`pth_libretro.c`, which already maps ports `0..3` via `lr_set_input`, `pth_libretro.c:515`). The phone supplies the authoritative start/resync savestate and core options directly in memory (zero upload latency for P1), feeds its own paced pad into slot 0 with the same shared delay `D`, and steps its single instance once all `N` pads for frame `f` arrive.
  - *HW-rendered core exception (N64 GLideN64):* Because `pth_libretro.c:396-398` refuses `SET_HW_RENDER`, if a phone-hosted N64 room needs GLES rendering, either run software RDP or run the phone's local player as an in-process loopback `pth_client` inside `EmuActivity` (which has an EGL context) connecting to `127.0.0.1:47775`. Software-rendered cores (NES, SNES, Neo Geo, PS1 PCSX-ReARMed SW, GB/GBC) run directly inside `pth_host` via `pth_libretro.c`.
- **State Source for Start & Resync = Player 1:** Every `hash_every` frames (default 60; configurable to 120 for heavy states like PS1/N64), every player sends `PTH_HASH(f, fnv1a_64)`. The server compares slots `1..N-1` against slot 0's hash for frame `f`. On mismatch (rate-limited, e.g., at most once every 300 frames per slot to prevent resync storms), the server schedules a coordinated resync at `target = goal + 8`, obtains Player 1's serialized state at end of `target` (local `be->save_state` or `PTH_LS_STATE_REQ` to slot-0 console), and streams `PTH_LS_STATE(target, ...)` to the diverging slot(s) while pausing input advancement until acked.
- **Authentication & Keys:** Reuses existing per-console PTC7 pairing (`pair.c` ↔ `net_pair.py`) on UDP `47771` with zero pairing wire changes. Each console pairs once with the phone's room (`keys[MAXK]`), receives a unique `(sid, key)`, and opens a PTH2 connection on TCP `47775` (deriving per-connection `conn_key` and `ukey`).

---

## 3. Wire Protocol, Player Slots & Cap Enforcement **[PROPOSAL]**

### 3.1 Per-System Room Capabilities & Hard Caps
Enforced in `pth_host_cfg` (`room_kind`, `sys_id`, `max_players` clamped to the table's max) and checked in `seat_for()` on every `PTH_HELLO`:

| System (`sys_id`) | Room Kind | Max Players | Pad Wire Size (`pad_bytes`) | ROM Match Rule | BIOS Check |
|---|---|---:|---:|---|---|
| `gba` | `PTH_KIND_LINKED` | 4 | 2 B (16-bit joypad) | Warn (`PTH_N_ROM_DIFFERS`) | Built-in override |
| `gb` | `PTH_KIND_SERIAL_RELAY` | 2 | N/A (serial/IR bytes) | Warn only (different versions OK, e.g. Red/Blue) | None |
| `nes` | `PTH_KIND_LOCKSTEP` | 2 | 2 B | **Strict SHA-256** | None |
| `snes` | `PTH_KIND_LOCKSTEP` | 2 | 2 B | **Strict SHA-256** | None |
| `neogeo` | `PTH_KIND_LOCKSTEP` | 2 | 2 B | **Strict SHA-256** | **Strict `neogeo.zip` SHA-256** |
| `psx` | `PTH_KIND_LOCKSTEP` | 2 | 2 B digital or 10 B DualShock | **Strict SHA-256** (see §5.1) | **Strict BIOS SHA-256 or `"hle"`** |
| `n64` | `PTH_KIND_LOCKSTEP` | 4 | 6 B (u16 btn + s16 lx + s16 ly) | **Strict SHA-256** | None |

**Cap enforcement:** When `active_slots >= max_players` (e.g., 3rd player joining NES/SNES/Neo Geo/PS1/GB, or 5th joining N64/GBA), the server immediately calls `refuse(h, c, PTH_R_FULL, "room full (<SYS> supports up to <MAX> players)")` (`server.c:1149-1165`), flushing the authenticated `PTH_REFUSE` + FIN-drain so the console displays the exact localized reason on OSD and emits `PTH_EV_REFUSED` on the phone.

### 3.2 Protocol Extensions (Backward-Compatible with PTH2 / PTU1)
Keep `PTH_VERSION = 2` and reuse trailing capability bits in `PTH_HELLO` (`server.c:1229`):
- New capability flags: `PTH_CAP_LOCKSTEP = 0x04`, `PTH_CAP_SERIAL = 0x08`.
- **Extended `PTH_HELLO` trailing fields** (present when `caps & (PTH_CAP_LOCKSTEP | PTH_CAP_SERIAL)`):
  `str sys_id | str core_ident | uint8 rom_sha[32] | uint8 bios_sha[32] | u8 pad_bytes | u8 abi_id`
  (`abi_id`: `1=aarch64, 2=armhf, 3=x86_64`, used for logging and N64 cross-ABI policy).
  - Existing GBA cores do not set `0x04`/`0x08` and are refused with `PTH_R_SYSTEM` if the room is not `gba`; lockstep/serial cores are refused with `PTH_R_SYSTEM` if `sys_id` does not match the room's system.
  - Lockstep `HELLO` also validates against the room's established Player 1 (phone or first console): mismatching `core_ident` → `PTH_R_CORE_MISMATCH (12)`, mismatching `rom_sha` → `PTH_R_ROM_MISMATCH (13)`, mismatching `bios_sha` → `PTH_R_BIOS_MISMATCH (14)`, wrong system → `PTH_R_SYSTEM (11)`.
- **New TCP Message Types** (preserving direction rule: C→H `< 0x80`, H→C `>= 0x80`, zero ROM transfer):
  - `PTH_LS_OPTS_UP (0x0B)` [C→H, P1 only]: `u32 total | u32 offset | bytes` (`key=value\n` core options, ≤64 KiB).
  - `PTH_LS_STATE_UP (0x0C)` [C→H, P1 only]: `u32 frame | u32 total | u32 offset | bytes` (serialized state; `frame=0` initial, `frame>0` resync; raise `PTH_MAX_STATE` to 24 MiB for lockstep rooms, chunked in `PTH_CHUNK = 64 KiB`).
  - `PTH_LS_INPUT (0x0D)` [C→H]: `u32 first_frame | u8 n | u8 pad_bytes | n * pad_bytes` (TCP fallback; `pad_bytes` ∈ `{2, 6, 10}`).
  - `PTH_LS_STATE_ACK (0x0E)` [C→H]: `u32 frame` (client finished `unserialize` and is ready to run `frame` / `frame+1`).
  - `PTH_SER_DATA (0x0F)` [C→H] / `PTH_SER_RELAY (0x95)` [H→C]: `u8 kind (0=cable, 1=ir, 2=ptid) | bytes` (GB/GBC relay, §4.2).
  - `PTH_LS_OPTS (0x91)` [H→C]: `u32 total | u32 offset | bytes` (P1's options forwarded to slots `1..N-1`).
  - `PTH_LS_STATE (0x92)` [H→C]: `u32 frame | u32 total | u32 offset | bytes` (P1's start/resync state forwarded to slots `1..N-1`).
  - `PTH_LS_INPUTS (0x93)` [H→C]: `u32 frame | u8 nplayers | u8 pad_bytes | nplayers * pad_bytes` (merged pads for frame `f`, TCP fallback).
  - `PTH_LS_STATE_REQ (0x94)` [H→C, P1 only]: `u32 at_frame | u8 reason (0=start, 1=resync)`.
- **Reused Messages:** `PTH_WELCOME`, `PTH_READY`, `PTH_START` (append optional `u8 pad_bytes | u16 fps_x100` for pacing/analog), `PTH_HASH (0x07)`, `PTH_DELAY (0x8F)`, `PTH_UDP (0x90)`, `PTH_PING/PTH_PONG`, `PTH_ROSTER`, `PTH_NOTICE`, `PTH_REFUSE`, `PTH_END`, `PTH_BYE`.
- **PTU1 UDP Side Channel:**
  - `PTU_LS_INPUT (0x0D)` [C→H]: `u32 first_frame | u8 n (<=32) | u8 pad_bytes | n * pad_bytes` (sliding window of last ≤32 local inputs; worst case 32×10 B = 320 B ≪ `PTU_MAX 1400`).
  - `PTU_LS_INPUTS (0x93)` [H→C]: `u8 flags (bit0: delay follows) [u32 at | u8 delay] | u8 nplayers | u8 pad_bytes | u8 count | count * (u32 frame | nplayers * pad_bytes)` newest-first redundancy window (e.g., 4P N64 = 28 B/frame → 16 frames = 448 B ≪ `PTU_MAX`, tolerating multi-packet Wi-Fi bursts without TCP HOL stalls).
- **Slot Drop Behavior in Lockstep:** Unlike GBA (where dropping unplugs one cable end), if a non-P1 player disconnects mid-game, the server marks that slot inactive (`active_mask &= ~(1<<s)`), injects neutral/zero pads for that port, broadcasts `PTH_N_PLAYER_LEFT`, and the remaining players continue uninterrupted. If P1 disconnects (when phone is not P1), the server ends the session cleanly with `PTH_E_HOST` (or promotes slot 1 in a future enhancement).

---

## 4. Client Side: `ptlock` Room Mode & Gambatte GB/GBC **[PROPOSAL]**

### 4.1 Extending `ptlock` (`src/ptlock/ptlock.c`) with Room Mode
Keep the existing 2-player peer-to-peer mode (`TCP 56400`, `"PL"` handshake, `ptlock.c:542-611`) untouched for console-to-console sessions (`peer_kind != "android_host"`). Add a parallel **room mode** driven by `pth_client` (`src/pt_host/src/client.c` extended with lockstep callbacks):
1. **Mode dispatch on R2 press:** Sync `pt_li_phone_extract` into `src/ptlock/pt_linkinfo.h` (matching `src/gpsp/libretro/replica_net.c:407-430`) and support `PT_PHONE_TEST` env override for PC tests. When `peer_kind == "android_host"`, enter `MODE_ROOM` connecting to `peer_ip:server_port` (`47775`); otherwise run existing `MODE_PEER`.
2. **N-player controller ports (`0..3`):** Generalize `pad_port[2]` (`ptlock.c:137,359`) to `struct ptl_pad pad_port[4]` (holding `u16 buttons` + `s16 lx, ly, rx, ry` when `pad_bytes > 2`). Configure `S.set_controller_port_device(p, dev)` for `0..players-1` at `PTH_START`.
3. **Non-blocking frame loop & adaptive delay:** Replace `run_linked`'s blocking 6 s `pthread_cond_timedwait` (`ptlock.c:906-913`) in room mode with the `phone_room.c:685-718` pattern:
   - Query `delay = pth_client_delay_at(cl, frame)`.
   - Send local pad for `next_input .. frame + delay` via PTU1 + TCP.
   - Poll up to `8 ms` (`PR_TX_WAIT_MS`) for merged `PTH_LS_INPUTS(frame)`; if still missing, call `dupe_frame()` and return without advancing `frame` (keeps RetroArch's main loop responsive and avoids triggering the 400–1500 ms menu-pause watchdog).
   - Once merged pads arrive, populate `pad_port[0..N-1]`, call `S.run()`, increment `frame`, and every `hash_every` frames compute `state_hash()` and send `PTH_HASH`.
4. **Start & Resync:**
   - If `slot == 0` (console is P1 because phone is not playing): on `PTH_LS_STATE_REQ(0, start)`, serialize options (`opt_seen`) + `S.serialize()`, reload own state (`S.unserialize`, matching `ptlock.c:840`), upload `PTH_LS_OPTS_UP` + `PTH_LS_STATE_UP`, then wait for `PTH_START`. On mid-game `PTH_LS_STATE_REQ(at, resync)`, serialize at end of frame `at`, reload own state, upload `PTH_LS_STATE_UP`.
   - **Options before state (found in the Phase 1 test):** a core applies new option values in its next `retro_run`
     (`GET_VARIABLE_UPDATE`), and some (e.g. `fceumm_region`, timing) change emulation outside the savestate. A player
     that installs Player 1's options must run one frame (muted) so they take effect, and only then load Player 1's
     state; otherwise the two diverge on the first frame. Peer-mode `ptlock` (`ptlock.c:856-872`) has the same gap
     and should get the same fix.
   - If `slot > 0`: save `own_snap` and freeze `sram_sh` (`ptlock.c:750-774,852-854`), install `PTH_LS_OPTS` + `PTH_LS_STATE`, send `PTH_LS_STATE_ACK`. On mid-game `PTH_LS_STATE(rf, ...)`, call `S.unserialize`, set `frame = rf + 1`, send `PTH_LS_STATE_ACK`, and resume. On exit (R2 hold / `PTH_END` / menu), restore `own_snap` and unfreeze `sram_sh`.

### 4.2 Gambatte GB/GBC Link: Serial Relay vs Direct Pair
GB/GBC multiplayer links **two independent Game Boys** with different ROMs/saves (e.g., Pokémon Red ↔ Blue); lockstep pad-merging does not apply.
- **Why NOT direct console-to-console pair inside a phone room:** (a) Fails when the phone itself plays GB/GBC as Player 1; (b) Android Wi-Fi Direct group owners frequently enforce AP client isolation (`ap_isolate`), blocking direct TCP `56400` packets between two client consoles; (c) bypasses the room's 2-player cap, roster, and per-console PTC7 keys.
- **Recommended design — `PTH_KIND_SERIAL_RELAY` inside `pt_host`:**
  - Server enforces `max_players = 2` (3rd joiner refused with `PTH_R_FULL`).
  - Either phone plays locally as slot 0 (running Gambatte via `pth_backend` + a thin `SerialIO` bridge into `pt_host`) + 1 console in slot 1, OR 2 consoles occupy slots 0 and 1 (0 emulators on phone).
  - On the console/phone client, `PtLink` (`pt_directlink.h:115`) checks `peer_kind == "android_host"`: instead of opening TCP `56400`/`56401`, it connects over PTH2 (`PTH_CAP_SERIAL`) to TCP `47775` and sends/receives 2-byte serial frames (`{data, flag}`, including v1.1.0 GBC IR `0x40..0x5F`) wrapped in `PTH_SER_DATA (0x0F)` / `PTH_SER_RELAY (0x95)`.
  - Server simply forwards authenticated `PTH_SER_DATA` from slot `s` to slot `1 - s` as `PTH_SER_RELAY` (plus optional `kind=2` `PTID` identity text for "different game" logging/notice).
  - Latency impact: 2 Wi-Fi hops when relaying 2 consoles (~4–10 ms total on 5 GHz / optimized 2.4 GHz), well inside Gambatte's `PT_REPLY_TIMEOUT_MS = 250 ms` (`pt_directlink.h:50`). Console-to-console direct link on TCP `56400` (`pt7`) remains completely unchanged.

---

## 5. New Cores: PS1 and N64 **[PROPOSAL]**

### 5.1 PlayStation 1 (PS1, Max 2 Players)
- **Recommended Core:** **PCSX-ReARMed** (GPLv2; `pcsx_rearmed_libretro.so`, wrapped by `ptlock` as `psx_pixeltether_libretro.so`, `PTL_SYS_PSX`).
  - *Why not SwanStation (GPLv3) or Beetle PSX (GPLv2)?* SwanStation and Beetle PSX are too heavy for RK3326/H700 armhf handhelds and Beetle has no dynarec; PCSX-ReARMed runs full speed on both armhf handhelds and arm64 Android with its software NEON/UNAÏ GPU (no OpenGL `SET_HW_RENDER` required, so it works directly inside `pth_libretro.c`).
- **Determinism & Cross-ABI (armhf ↔ arm64):** PS1's R3000A CPU has no hardware FPU (integer + fixed-point GTE), making software-rendered PS1 substantially more deterministic than N64. However, `new_dynarec` (ARMv7) vs `lightrec` (AArch64/x86_64) can diverge on cycle counting or SMC invalidation. **Mitigation:** pin deterministic core options in P1's `PTH_LS_OPTS` (disable frameskip, async CD, threaded SPU, speed hacks) and benchmark `pcsx_rearmed_drc=disabled` (interpreter) vs `lightrec` on both armhf and arm64 in Phase 5; if cross-ABI dynarec diverges, force interpreter for mixed-ABI rooms or require matching `abi_id`.
- **BIOS & Large Disc Hashing:** PCSX-ReARMed supports built-in HLE BIOS or user BIOS (`scph5501.bin` / `scph1001.bin` / `scph7001.bin` / `psxonpsp660.bin`). `ptlock` must resolve whichever BIOS PCSX-ReARMed loads, hash it (or emit `"hle"`), and enforce strict `bios_sha` match. For 300–700 MiB disc images, full synchronous SHA-256 on an SD card can stall RetroArch >5 s; **proposal:** for `.chd` (v5), read the embedded SHA-1/raw-SHA-1 from the 124-byte CHD header + file size; for `.cue/.bin`/`.pbp`, hash file size + sampled 1 MiB head/mid/tail + `.cue` text (or compute full SHA-256 asynchronously on a background thread after `retro_load_game`).
- **Build & Distribution:**
  - **Android arm64:** Add `pcsx_rearmed` target to `tools/build_ptlock_stock_android.sh` (NDK 26.3, API 29, `-Wl,-z,max-page-size=16384`, `-static-libstdc++`), shipped via on-demand `psx-v*` GitHub release verified by `TrustList` (same pattern as Neo Geo; keeps APK lean).
  - **Consoles (`arm64`, `armhf`):** Add `PTL_SYS_PSX` to `src/ptlock/ptlock_cfg.h` + `Makefile` + `tools/build_ptlock.sh` (Debian 10 `/opt/pt-buster` glibc 2.28 chroot); bundle matching `pcsx_rearmed_libretro.so` or pin stock version in the `psx-v*` catalog zip so firmware stock-core version drift does not cause `PTH_R_CORE_MISMATCH`.

### 5.2 Nintendo 64 (N64, Max 4 Players — High Cross-ABI Risk)
- **Candidate Core:** **Mupen64Plus-Next** (GPLv2; `mupen64plus_next_libretro.so`, wrapped as `n64_pixeltether_libretro.so`, `PTL_SYS_N64`, no BIOS required).
- **Honest Assessment — armhf Console ↔ arm64 Phone Desync Likelihood:**
  **Cross-ABI N64 lockstep between an armhf handheld and an arm64 phone is VERY LIKELY to desync** under playable settings:
  1. **Divergent dynarecs:** ARMv7 `new_dynarec` vs AArch64 `new_dynarec` differ in block boundaries, self-modifying-code invalidation, and cycle counts.
  2. **MIPS R4300i FPU (COP1) & RSP:** IEEE-754 rounding modes, denormal flushing (ARMv7 VFP FTZ), and NaN payloads differ between armhf and arm64 unless Pure Interpreter is forced (far below 60 fps on handhelds).
  3. **Hardware GPU plugins (GLideN64):** OpenGL ES driver differences (Mali vs Adreno/PowerVR) feed back into CPU RDRAM whenever games perform framebuffer/depth readbacks (common in Mario Kart 64, GoldenEye, Smash). Software RDP (Angrylion/ParaLLEl-RSP) eliminates GPU divergence but is too slow on handhelds/phones.
  4. **Savestate fragility & size:** States are ~16–20 MiB (8 MiB RDRAM + RSP/RDP/GLideN64 state), slow to resync over Wi-Fi (0.5–2 s stall), and sensitive to struct/ABI differences across 32-bit vs 64-bit builds.
- **Proposed Policy & Build:**
  - Build Mupen64Plus-Next for Android arm64 (NDK 26.3, GLES3 / GLideN64, on-demand `n64-v*` release) and consoles (`arm64` first; `armhf` gated behind testing).
  - Support N64 structurally in `PTH_KIND_LOCKSTEP` (4 players, 6-byte analog pad, 24 MiB `PTH_MAX_STATE`), **explicitly labeled Experimental**.
  - Default server rule for `n64`: require matching `abi_id` (arm64↔arm64, e.g. phone↔phone or arm64 handheld↔phone) with pinned `mupen64plus-cpucore=cached_interpreter` (or same-build `new_dynarec` once verified), and disable FB-to-RDRAM readbacks where safe. Cross-ABI `armhf`↔`arm64` N64 is refused by default with a clear message (`PTH_R_CORE_MISMATCH: "N64 requires matching 64-bit cores"`) unless an explicit experimental toggle is enabled and tested.
- **Phase 6a (implemented): consoles only, EXPERIMENTAL.** `n64_pixeltether_libretro.so` (PTL_SYS_N64) wraps the pinned `n64_pixeltether_stock.so`
  (Mupen64Plus-Next at commit 8623e49, `3.0-GLES3 8623e49` on every arch; arm64 for the consoles, x86_64 = headless test build with angrylion + cxd4;
  no armhf build exists). What differs from the proposal above:
  - *Identity instead of forced options.* Mupen64Plus-Next reads its plugin / CPU-core / framebuffer / timing options only while the game loads, so they
    cannot be forced on a running game. Each device snapshots them at `retro_load_game` and puts `<device>/<cpu core>/<RDP>/<RSP>/<8 hex of the rest>`
    in the identity (peer `T_IDENT drc=`, room `core_ident " [drc:...]"`); a different device type or option set is refused
    (`M_DIFF_DRC`, `PTH_R_CORE_MISMATCH` "N64 players need the same kind of device and the same N64 emulation settings"). The host still ships its
    option list before the state; it forces `mupen64plus-alt-map=False` (see pads).
  - *Pads (6 bytes).* The wire word is the N64 controller (A B Z START d-pad L R, 4 C buttons) + left stick x / y (s16). The sender translates his own libretro
    input with his own mapping options (right stick or R2 + face buttons as C buttons, or the "independent C buttons" scheme); every device feeds the stock core
    the canonical mapping. Link key = R3. Peer mode (2 players) uses `T_INPUT` = frame + 6 bytes; room mode 1-4 players with `pad_bytes=6`.
  - *States.* ~16.0 MiB (16793412 bytes): fits `PTH_LS_MAX_STATE` (24 MiB, `PTH_MAX_STATE` is the GBA limit and was not touched); the client's upload
    limit now also covers the inputs queued while a lockstep state drains (`ls_up_busy`). The hash is a 64-bit-word FNV; the event queue (1 KiB of the
    state, uninitialized after its terminator) is zeroed before hashing, and every state loaded on a link is loaded with all inputs at 0 (the core re-polls
    the controllers during a load).
  - *Video.* `SET_HW_RENDER` and the frontend's `get_current_framebuffer` / `get_proc_address` go straight to the stock core (same struct); a frame
    repeat of a hardware frame is `video_refresh(NULL, w, h, 0)`.
  - *Phone.* The CREATE ROOM N64 tile hosts a relay-only 4-player room; the phone itself does not play N64 yet.

---

## 6. Android & Console Backend Changes **[PROPOSAL]**

### 6.1 Android App (`src/android/app/src/main/`)
- **Room Setup UI (`activity_main.xml:732-785`, `MainActivity.kt:519-560`, `RoomPrefs.kt`):**
  - Move `systemGroup` **above** `playLocal` on `pageCreate` (selecting the system defines the room kind and player cap 2 vs 4 even when the phone is relay-only). Enable GB/GBC, NES, SNES, Neo Geo and add PS1, N64 (showing a badge/download prompt if an on-demand core like Neo Geo/PS1/N64 is not yet installed).
  - Show only `Sys.maxPlayers` slot rows (2 rows for GB/NES/SNES/Neo Geo/PS1, 4 rows for GBA/N64) in `MainActivity.kt:203,677`.
  - Store `roomSystem` and per-system `romUri:<sys>` / `romName:<sys>` in `RoomPrefs.kt`; add BIOS picker for PS1 alongside Neo Geo (`PlayActivity.kt:187-193,243-250`).
- **System Metadata & Core Trust (`Systems.kt:15-148`, `TrustList.kt:266-492`):**
  - Add `maxPlayers`, `roomKind`, and `PSX`/`N64` entries to `Sys`; add DualShock (`L2/R2` + analog) and N64 (C-buttons + Z + analog) layouts to `Sys.buttons` / `EmuPadView`.
  - Generalize `TrustList.downloadNeoGeo` into `downloadSystemCore(sys)` fetching `<sys>-v*` releases with `pt-trust` verification into `filesDir/cores/<sys>/`.
- **Service, JNI & Game Screen (`RoomService.kt`, `NativeHost.kt`, `pthost_jni.c`, `GameActivity.kt`, `RoomJoin.kt`):**
  - Extend `NativeHost.start(...)` (`pthost_jni.c:254-323`) with `roomKind`, `sysId`, `maxPlayers`, and core library paths (replacing hard-coded `"gpsp"` at `:280`).
  - Add path-based `NativeHost.addLocalPath(romPath, savePath?, name)` (copying SAF URI to `filesDir/room/local/` as `PlayActivity.kt:203-214` already does) so PS1/N64 ROMs do not OOM `ByteArray` in `RoomService.kt:193-220` and lift `pth_libretro.c:486`'s 64 MiB cap (use `need_fullpath` streaming for CD cores).
  - In `GameActivity.kt`: switch pad view to `EmuPadView` configured with `RoomState.roomSys`; when `local < 0` in lockstep/serial rooms (0 emulators on phone), show stats-only view (`showStats = true`, hide spectator taps).
  - In `RoomJoin.kt:20-23,35`: treat `gameRoom = true` as multi-system (any system the user launches from `PlayActivity`/`EmuActivity` will read `peer_kind == "android_host"` and join the phone room on R2).

### 6.2 Console Backend (`src/app/pixeltether/backend/`)
- **`net_wfd.py`, `linkd.py`, `net_pair.py`, `contract.py`:** **No wire or port changes required.** Joining `DIRECT-PT-*` already sets `peer_kind = "android_host"` and `server_port = 47775` (`net_wfd.py:770`, `linkd.py:392-395`) and runs PTC7 pairing on UDP `47771`.
- **`corecatalog.py:44-45` & `cores.py`:** Add `"netplay-lockstep"` (and `"room-lockstep"`) to `CAPABILITIES` so `cores.py` installs/updates `nes`, `snes`, `neogeo`, `psx`, and `n64` lockstep cores from GitHub core releases without requiring manual placement; allow optional bundled stock `.so` alongside `*_pixeltether_libretro.so` in catalog manifests to guarantee identical `core_ident` across firmwares.
- **Core shared header:** Sync `pt_li_phone_extract` into `src/ptlock/pt_linkinfo.h` and `src/gambatte/libgambatte/libretro/pt_linkinfo.h`.

---

## 7. Phased Implementation Plan & PC Headless Tests **[PROPOSAL]**

Every phase ships independently and is gated by an x86_64 headless test modeled on `src/pt_host/tests/room_local.c` and `tests/ptlock/lock_duo.c`.

| Phase | Scope | PC Headless Test & Pass Criteria |
|---|---|---|
| **1. `pt_host` Lockstep Server** | Add `PTH_KIND_LOCKSTEP`, per-system caps, `PTH_LS_*` & `PTU_LS_*` messages, merged-input star relay (0-emu & 1-local-emu), P1 state/options forwarding, hash compare + resync, adaptive delay generalized to `fps_x100`. | **`src/pt_host/tests/room_lockstep.c`**: Spawns `pth_host` + 2–4 headless clients (real `fceumm_libretro.so` + test ROM). Verifies: (a) 2P relay-only & phone-as-P1 match RAM/hashes for 600 frames; (b) 3rd joiner on NES refused with `PTH_R_FULL`; (c) `PTH_TEST_UDP_LOSS=20` completes with 0 desyncs; (d) injected RAM flip on slot 1 triggers `PTH_EV_RESYNC` and converges within 120 frames. |
| **2. `ptlock` Room Mode (NES/SNES/Neo Geo)** | Extend `pth_client` + `ptlock.c` for `peer_kind == "android_host"` (`N` players, slots `0..3`, PTU1, adaptive delay, non-blocking stall, P1 state upload/resync, `PT_PHONE_TEST`). Keep TCP `56400` peer mode intact. | **`tests/ptlock/lock_room.c`**: Runs real `{nes,snes,neogeo}_pixeltether_libretro.so` against `pth_host`. Verifies: ROM/BIOS/core mismatch refusal, cap enforcement, guest SRAM isolation (`sram_sh`), R2 clean exit & `own_snap` restore, plus zero regression in existing `tests/ptlock/lock_duo.c`. |
| **3. Android Multi-System Room UI & Local Play** | Enable system picker in `activity_main.xml`/`MainActivity.kt`, `Sys.maxPlayers`, path-based `addLocalPath`, `GameActivity` system pad, generalized `TrustList.downloadSystemCore`, `corecatalog.py` `"netplay-lockstep"`. | **JVM/Gradle unit tests + `room_lockstep --local`**: Verifies cap mapping, `pt-trust` manifest parsing for multi-system zips, and local-player RGB565 video + stereo audio output for NES/SNES/Neo Geo through `pth_libretro.c`. |
| **4. GB/GBC Phone Rooms** | Add `PTH_KIND_SERIAL_RELAY` (max 2) in `pt_host`, PTH2 serial/IR transport in `PtLink` (`pt_directlink.cpp`), local Gambatte `SerialIO` bridge on Android. | **`tests/gambatte/gb_room.c`**: 2 real `gambatte_pixeltether_libretro.so` instances exchanging serial bytes + GBC IR frames via `pth_host` (both relay-only and phone-as-slot-0); 3rd joiner refused with `PTH_R_FULL`; regression run of `tests/gambatte/gb_duo.c`. |
| **5. PS1 Lockstep Core** | Add `PTL_SYS_PSX` (PCSX-ReARMed, max 2), `pad_bytes=10` DualShock support, BIOS/CHD hashing, NDK + chroot build scripts, Android/console packaging. | **`tests/ptlock/lock_room_psx.c`**: 2-player PS1 homebrew/test image through `psx_pixeltether_libretro.so` + `pth_host` (digital + analog inputs, BIOS mismatch refusal, resync, 3rd player refused), plus QEMU-user `armhf` ↔ native `x86_64` determinism smoke test. |
| **6. N64 Lockstep Core (Experimental)** | Add `PTL_SYS_N64` (Mupen64Plus-Next, max 4, `pad_bytes=6`), 24 MiB `PTH_MAX_STATE`, `abi_id` gating, Android/console builds, optional loopback `EmuActivity` local player if GLideN64 HW render is required. | **`tests/ptlock/lock_room_n64.c`**: 4-player N64 homebrew ROM via `pth_host`, 5th player refused (`PTH_R_FULL`), hash agreement + resync, plus an explicit cross-ABI (`armhf` vs `arm64`) determinism benchmark to validate release gating. |

---

## 8. Open Risks

1. **N64 Cross-ABI & GPU Desyncs (High):** `armhf` console ↔ `arm64` phone N64 lockstep is very likely to desync due to dynarec, COP1 FPU, and GLideN64 OpenGL driver differences (§5.2). Mitigation: gate N64 to matching 64-bit ABI + experimental label unless software/interpreter mode proves playable.
2. **Large Savestate Resync Stalls (High for PS1/N64):** PS1 (~4–5 MiB) and N64 (~16–20 MiB) resync payloads over 2.4 GHz Wi-Fi will pause the room for 0.5–2 s. Mitigation: enforce a minimum cooldown between resyncs (≥300 frames), abort with `PTH_E_DESYNC` after repeated failures, and optionally compress state chunks with fast LZ4 in a follow-up.
3. **Stock Core Version Drift Across Console Firmwares (Medium–High):** ArkOS, dArkOS, muOS, ROCKNIX, and Knulli ship different stock builds of FCEUmm, Snes9x, FBNeo, and PCSX-ReARMed, causing `PTH_R_CORE_MISMATCH`. Mitigation: ship pinned stock cores inside PixelTether's downloadable core release zips (same model Android already uses for Neo Geo in `TrustList.kt:266-492`).
4. **Hardware Rendering in `pth_libretro.c` (Medium):** `pth_libretro.c:396-398` refuses `RETRO_ENVIRONMENT_SET_HW_RENDER`, preventing GLideN64 from running inside `pth_host` when the phone plays locally. Mitigation: use software renderers for PS1/2D systems, and route HW-rendered N64 local play via `EmuActivity`'s EGL context + loopback `pth_client`.
5. **Large ROM Handling on Android & `pth_libretro` (Medium):** `RoomService.kt:193-220` loads ROMs into a `ByteArray` (32 MiB cap) and `pth_libretro.c:486` reads the entire ROM into RAM (64 MiB cap). Mitigation: pass cached file paths with `need_fullpath` support for PS1/N64.
6. **Multi-File PS1 Discs (`.cue/.bin`) & Hash Latency (Medium):** Hashing multi-hundred-MiB images synchronously in `retro_load_game` can freeze RetroArch; `.cue` sheets reference external `.bin` files. Mitigation: recommend `.chd` (fast header SHA-1) and compute fallback hashes off-thread before allowing R2 room join.
7. **2.4 GHz Multi-Client Wi-Fi Jitter for 4P N64 (Medium):** Four consoles on a phone's 2.4 GHz Wi-Fi Direct group face higher contention; adaptive delay is capped at 4 frames (~67 ms). Mitigation: prefer 5 GHz (`RoomPrefs.band5`), rely on PTU1 16-frame redundancy windows, and surface per-slot RTT/stalls in `GameActivity`.
