# Link cable over Wi-Fi: findings (PixelTether, December 2026)

What we learned while making GBA link-cable games (Four Swords first) run between Linux handhelds and an Android
phone over Wi-Fi Direct. It is written for anyone emulating the GBA link cable over a network, and for our own future
work. Every finding says how it was established:

- **measured**: numbers from field logs (RG353V on dArkOS, RG34XXSP on muOS 2606, an Android phone as the room) or from
  PC test runs that are part of the repository;
- **reproduced**: a field failure replayed bit-exactly on a PC from the phone's recording, then changed one variable at
  a time;
- **inferred**: a reasoned explanation that fits the data but was not proven on real hardware.

Nothing here was checked against real GBA hardware with a logic analyser. Where we write "the real hardware", it is an
inference from what commercial games accept.

> Resumen en español: este documento reúne lo aprendido al emular el cable link de GBA por Wi-Fi: la duración de las
> transferencias con 3-4 GBAs (lo que rompía Four Swords con 3 jugadores), el formato observado de los paquetes de
> Four Swords, el orden de los jugadores, por qué TCP congela un juego en lockstep y cómo lo resolvimos con UDP
> redundante, el efecto del ahorro de energía del Wi-Fi y del driver Realtek rtl8821cs, y trampas de Android, muOS y
> NetworkManager. Cada punto indica si fue medido, reproducido o deducido.

## 1. Architecture in one paragraph

A phone room runs every player's GBA in one process on the phone ("host mode": one gpSP instance per player, linked
in lockstep through `pt_link_port`). Each console runs its own copy of its GBA and replays the cable outcomes the room
sends it (a per-frame "transcript"), so all copies stay bit-identical; a state hash every 60 frames checks it. Inputs
travel console → room with a shared delay of D frames; transcripts travel room → console. See `docs/PROTOCOL.md` and
`docs/ARCHITECTURE.md` for the wire format.

## 2. GBA Multi-Play (SIO multiplayer) as emulated

Register behaviour the games rely on (from `src/gpsp/twin_link.c` and `serial.c`; matches GBATEK's description):

- Only the parent (ID 0) starts a transfer (SIOCNT bit 7). Every GBA ends up with the same SIOMULTI0-3.
- A slot with no GBA, or a GBA not in Multi-Play mode, reads **0xFFFF**.
- SIOCNT bits 2 (SI: 0 parent, 1 child), 3 (SD: all ready), 4-5 (ID) and 6 (error) are read-only on hardware; the
  emulator sets them (`serial_mul_siocnt()`: SD on, ID = player index, SI for children, no error) when the game
  enters Multi-Play mode and when a link session attaches.
- Children show the busy bit from the start until completion; the serial IRQ fires on every GBA if enabled.

### 2.1 Transfer duration with 3-4 GBAs (reproduced; the 3-player Four Swords bug)

Symptom (field, v0.10.9): with 3 players, each console showed its place (2, 3) in Four Swords' "connecting the GBAs"
screen until Player 1 reached that screen; then nobody showed a place. Leaving the screen on Player 1 fixed it at once.
With 2 players it always worked.

Our model gave a transfer `unit × number_of_GBAs` cycles (unit = 2621 cycles at 115200 bps, about 18 bit times).
We replayed the phone's recording of the failing game on a PC (`room_replay`, see §7) and changed only that duration:

| Transfer length | Player 1's packets saying "I am in the lobby" |
|---|---|
| 3 units (old model for 3 GBAs) | 0 of 1706 |
| 4 units | 0 of 1706 |
| 2.75 units | 1939 of 3668 |
| 2.5 / 2.25 / 2 / 1 units | 1939 of 3668 |

So Four Swords' parent rejects the lobby when a transfer takes about 3 units or more. Since the game supports 4 GBAs on
real cables, the real transfer cannot grow by a whole unit per GBA (**inferred**). Fix in gpSP 2.3.10: a Multi-Play
transfer takes **2 units whatever the GBA count**; 2-player timing is unchanged. If you emulate Multi-Play with
per-GBA timing, keep a 3-4 GBA transfer short enough for strict games.

### 2.2 Four Swords' lobby packets (observed, not documented anywhere we know)

Seen on the cable in the lobby, at 115200 bps, about 13 transfers per frame spaced ~15 scanlines (from our transfer
dump, §7). The parent sends 13 words per packet; each GBA answers in its own slot:

| Word | Content (observed) |
|---|---|
| 0 | `0xFEFE` packet header from the parent; children answer `0x0000` (a child echoing `0xFEFE` was not in step yet) |
| 1 | a counter that grows by 2 every packet |
| 2 | a checksum: in every packet we checked, word1 + word2 = `0xFFD2` with words 3-4 = `0x0020`/`0xFFFF` |
| 3 | `0x0020` / `0x0021` while the GBA is in the lobby; `0x0000` when it is not |
| 4 | `0xFFFF` while in the lobby; `0x0000` when not |
| 5-12 | `0x0000` |

This is how the bug in §2.1 was found: in the failing game both consoles sent `0020/FFFF` but Player 1 kept sending
`0000/0000`, i.e. it never joined its own lobby. In a stuck case one console answered a constant value (`0x0018`) to
every word.

## 3. Player order and the parent

- The cable end decides who is Player 1 (the parent). Games read their ID once they are in the link screen.
- **Measured (early field test):** a console that joins the room while its game already waits in the link screen as
  "player 1", with the phone's game also being player 1, gave Four Swords "communication error". We first put the
  phone last for that reason; v0.10.8 made the phone Player 1 again (user's choice) and asks players to join with R2
  before entering the game's multiplayer menu.
- **Reproduced (v0.10.8 fix):** after "pause and wait for players", consoles came back in a different order and got
  swapped cable ends, so every game believed it was another player. The room now remembers which console sat where
  (by pairing session, then name) and gives each its old place back. Test: `room_local` with 2-3 consoles returning
  in reverse order (old code swapped slots 0 and 2).

## 4. Lockstep over Wi-Fi

### 4.1 What a stall costs (measured)

A console that does not have frame f's data when the frontend calls `retro_run` gives up **the whole screen refresh**
(16.7 ms), even if the data arrives 1 ms later. Many small misses look like slow motion, not like freezes: the RG353V
ran at ~41 fps (2081 frames in 51 s) with only 2.6 ms of CPU per frame.

PC model (`room_local --vsync`, consoles called once per 60 Hz refresh like a real frontend, `tc netem` on loopback):

| Network | Delay D=2 | D=3 | D=4 |
|---|---|---|---|
| 12 ± 6 ms each way | 60 fps | | 60 fps |
| 15 ± 15 ms | 52 fps | | 60 fps |
| 20 ± 20 ms (pareto) | 49 fps | | 60 fps |
| bursts every 100 ms (`netem slot 100ms`) | 15 fps | | 25 fps |
| 15 ± 15 ms, waiting up to 8 ms for late data (gpSP 2.3.9) | 57 fps | 60 fps | |

Lessons: a larger delay absorbs jitter but **not bursts** longer than the delay; waiting a few ms inside `retro_run`
recovers refreshes that were only slightly late.

### 4.2 Adaptive shared delay

The room computes a budget from each console's ping: `rtt/2 + 2 × jitter + 2 ms`, rounded up to frames, 1..4, raised
after 2 measurements and lowered after 6. Stalls alone never raise it (a console slow to emulate stalls at any delay).
A fixed delay of 2 with Wi-Fi jitter around 30 ms made consoles wait on ~75% of the frames (v0.4.11 → adaptive in
v0.4.12).

### 4.3 TCP head-of-line blocking and the UDP side channel (measured on PC)

Over TCP one lost Wi-Fi packet stops every later frame until the retransmission (Linux RTO_MIN is 200 ms), a visible
freeze. What helped:

- `IP_TOS 0xB8` (DSCP EF) + `SO_PRIORITY 6`: the packets go in the Wi-Fi voice queue (WMM AC_VO).
- `TCP_THIN_LINEAR_TIMEOUTS`: no exponential backoff for this thin stream.
- **PTU1 (v0.10.8)**: inputs and transcripts also go over authenticated UDP to the same port; every datagram repeats
  the last 32 inputs or the last up-to-8 transcripts, and when nothing new is sent for 20 ms the last datagram is sent
  again (a lost *last* datagram has no successor to repeat it; without that resend a UDP-only room deadlocked at 30%
  loss). TCP still carries everything, and both receivers keep only frames they do not have yet. Test results with
  the TCP copies switched off: 30% and 60% datagram loss one way, 40% both ways with 2 and 4 players, no stall and no
  desync (`tools/t_room.sh udp`).

## 5. Wi-Fi on the handhelds

- **Power saving makes data arrive in bursts (measured + modelled).** With the radio asleep between beacons, the room's
  data came in clumps about every 100 ms; the PC model with 100 ms bursts gave 25 fps at D=4. PixelTether turns Wi-Fi
  power saving off for every Wi-Fi link (v0.10.9) and restores it afterwards.
- **But power saving off was not the whole story (measured).** On the RG353V (rtl8821cs), `iw` reported power saving
  off and the game was still slow (44 fps). Realtek out-of-tree drivers keep a private power management
  (`rtw_power_mgnt`, `rtw_lps_level`, `rtw_ips_mode`) that `iw` may not reach, and SDIO drivers may aggregate packets
  (**inferred**, not yet confirmed). The diagnostics report reads those parameters; on the RG353V the driver seems to be
  built into the kernel, so they were not found under the module path yet. Open item.
- **The driver itself was the cause on the RG353V (measured).** v0.10.11 read the vendor driver's parameters
  (`rtw_power_mgnt=0`, power saving off on `wlan0` and `p2p0`, Bluetooth off): the data still came 40-90 ms late. The
  RG34XXSP has the same chip and got ~16 ms. Loading rtw88 (Linux's own driver for the chip, lwfinger/rtw88 built for
  dArkOS' kernel 5.10.226) in place of the vendor `8821cs` v5.12, with everything else equal: refreshes lost 269-307
  → 23-26 per 600 frames, median lateness 39-54 → 7-17 ms. Since v0.10.12 the app downloads such drivers (per
  firmware, SoC, kernel build and chip, from the repository's `drivers/` folder) and loads them in memory while the
  user is in Wi-Fi (`backend/wifi_driver.py`; sources in `src/drivers/`). Remaining: p95 still 70-100 ms and one
  6.7 s stall in a 1-minute game, so rtw88 on SDIO still has occasional spikes the RG34XXSP does not show.
- **A driver that obeys the kernel's regulatory rules can be dropped every 61 s (measured, cause confirmed).** With
  rtw88 the RG353V left the phone's room "by local choice" (reason 3) exactly 61 s after every association, with no
  request from NetworkManager or wpa_supplicant. Cause: it associated at 80 MHz under the world domain, the phone's
  beacons then set the country (SV: 20 MHz only at 5170-5250 MHz in the regulatory database), and after cfg80211's
  60 s grace period (REG_ENFORCE_GRACE_MS) the kernel left the no-longer-valid channel; back on the world domain it
  joined at 80 MHz again. Realtek's vendor drivers keep their own channel plan and never showed it. Fix (v0.10.13):
  set the country the room advertises before joining.
- **A prebuilt driver only fits one kernel build.** A module must match the kernel's version *and* build options
  (vermagic, and the symbol versions when CONFIG_MODVERSIONS is on). rtw88 needs Linux ≥ 5.4 APIs, so the older
  4.4 kernels of RK3326 firmwares (R36S and similar) cannot use it; there only Realtek's vendor drivers build.
- **NetworkManager** applies its own per-connection power saving: the room connection is created with
  `802-11-wireless.powersave 2` (disable). A connection with a locked BSSID makes NetworkManager leave wpa_supplicant's
  background scan off (field: 2 s freezes every ~20 s from background scans on dArkOS).
- **Periodic 20 s hiccups** seen on the RG353V before these changes were never fully explained; the timing points to
  a periodic scan on the console side (**inferred**).

## 6. Platform traps

- **Android destroys TCP listeners when an address goes away (reproduced).** When the Wi-Fi Direct group's address is
  removed (group dropped or re-created), netd closes TCP sockets bound to it (SOCK_DESTROY), listening sockets
  included; UDP sockets survive. Symptom: consoles paired (UDP) but got "Connection refused". The room now checks
  `SO_ACCEPTCONN` every second and reopens the port (`room_relisten` test).
- **Never re-create a Wi-Fi Direct group under the players.** A health check that re-created the group when
  `requestGroupInfo` answered null (some phones do while the group is fine) dropped every console. It only logs now.
- **Stale events.** The previous room's "room closed" event left in the queue closed the next room on its first poll
  ("Open room" fell back the first time). Clear event queues when a session starts.
- **muOS 2606 network keepalive.** `script/web/keepalive.sh` checks the link every 20 s and after 3 failures reconnects
  the saved network by restarting wpa_supplicant: consoles left the phone's room about 60 s after joining, every game.
  PixelTether pauses it (SIGSTOP, never killed, journaled SIGCONT) while linked.
- **A connected UDP "watch" helps.** On consoles that join through the system supplicant, a 2 s STATUS check logs what
  happened ("wifi watch:" lines) and selects the room's network again if another program moved the station away.

## 7. Tools for this kind of work

- **Room recording + replay.** The room writes `link.rec` (PTREC1: start states of every player, then per frame the
  inputs, the cable output length and CRC of each instance, and state hashes). `room_replay <core.so> <rom> <link.rec>`
  re-runs it on a PC and reports the first difference; `PT_NOCMP=1` keeps running without comparing, which is what
  allows "change one variable and replay" experiments (§2.1). Same core source and ROM are needed.
- **Transfer dump.** A developer-only patch to `host_boundary()` in `twin_link.c` printed every Multi-Play transfer
  (parent's word, SIOMULTI0-3, which GBAs were in Multi-Play mode, SIOCNT). It is not part of the shipped core; the
  idea is 10 lines and worth re-adding when a game misbehaves on the cable.
- **Frontend-like pacing.** `room_local --vsync` calls each console once per 60 Hz refresh; the older test loop retried
  1 ms after a miss and hid the slow-motion problem completely.
- **Network models.** `tc qdisc add dev lo root netem delay 15ms 15ms` (jitter) and `netem slot 100ms 100ms` (bursts,
  like Wi-Fi power saving) on the loopback interface.
- **Loss tests.** PC test builds accept `PTH_TEST_UDP_LOSS=<percent>`, `PTH_TEST_NO_TCP_TRANSCRIPT=1` and
  `PTH_TEST_NO_TCP_INPUT=1` (compiled only with `-DPTH_TEST_HOOKS`, never in releases).
- **Console timing line.** gpSP 2.3.9+ writes "phone room timing" to `core-gpsp.log` every 600 frames: how late the late
  data was (p50/p95/max), whether more frames arrived with it (bursts) and how many frames were waiting ahead. Steady
  small lateness means the delay is short; large lateness with frames arriving together means the Wi-Fi delivers in
  clumps.

## 8. Open questions

- The exact Multi-Play transfer time on real hardware with 3-4 GBAs (we only know Four Swords' limit, §2.1).
- Whether the rtl8821cs driver's private power management or packet aggregation causes the remaining slowness, and
  whether it can be changed temporarily at run time.
- A storm of resynchronizations (69 in one game) on one console after a 3-player game was resumed with a different
  player count.

## Sources

- GBATEK (serial / Multi-Play registers): https://problemkaputt.de/gbatek.htm
- Gaffer On Games, Deterministic Lockstep (TCP head-of-line blocking): https://gafferongames.com/post/deterministic_lockstep/
- Fish Fight netcode (delay must cover the slowest player's ping and jitter): https://tigleym.github.io/FishFight/netcode.html
- Linux Wi-Fi power management latency: https://www.ctrl.blog/entry/linux-wifi-dpm-latency
- WMM queue latency measurements: https://forum.openwrt.org/t/reducing-multiplexing-latencies-still-further-in-wifi/133605?page=7
- Linux wireless QoS: https://wireless.docs.kernel.org/en/latest/en/developers/documentation/qos.html
- muOS network scripts (keepalive): https://github.com/MustardOS/internal/blob/main/script/web/keepalive.sh
