# PixelTether protocol notes

## Network (introduced in v0.7, current in v0.8)

### Subnets
| link | subnet | host / GO | guest / client |
|---|---|---|---|
| Wi-Fi Direct, SoftAP hotspot | 192.168.77.0/24 | .1 (GO / AP) | .2 |
| USB (gadget <-> host ethernet) | 192.168.78.0/24 | .1 (USB host side) | .2 (gadget side) |
| USB cable, muOS Device Link compatible (v0.8) | 169.254.N.0/24 (N derived from the MAC addresses, like muOS) | lower MAC .1 | .2 |
| LAN | existing LAN addresses (nothing is configured) | higher IP = host | |

USB deliberately uses its own /24 so it never overlaps a Wi-Fi Direct/hotspot link and avoids the
usual gadget/tethering defaults (192.168.7.x, 192.168.42.x, 192.168.137.x). muOS' own native USB
"Device Link" addresses are NOT known (unverified); instead `net_usb` never touches an interface
that already has a foreign IPv4 address, refuses when a route overlaps the /24, and only adds/removes
its own address. The gadget is created once and kept (H700 reports describe freezes after repeated create/destroy). State
`waiting_usb` (`msg.waiting_usb`) is reported until a cable/link is detected.

### Ports
| port | proto | owner | use |
|---|---|---|---|
| 47771 | UDP | linkd | pairing control (`PTC7`), echo probe (`PT1`, 15 B), diagnostics echo (`PTD1`, after pairing) |
| 47771 | TCP | linkd | diag bulk sink (rom/savestate pattern), session peer only, after pairing |
| 47772 | UDP | gpSP / LAN | discovery + LAN beacons (wildcard bind pinned to the interface with SO_BINDTODEVICE) |
| 47773 | TCP | gpSP | session |
| 47774 | UDP | gpSP | inputs |
| 56400 | TCP | Gambatte | Direct Link session |
| 56401 | TCP | Gambatte | identity exchange (v0.8.1, log only): core build, ROM name/size/sha256, link options; HMAC-SHA256 with the session key both ways; a v0.8.0 core never answers and the link is unaffected |
Linkd sockets are bound to the session `local_ip` and SO_BINDTODEVICE(iface) where available.

### Pairing (contract section 3), protocol id `pt7`
* DH over RFC 7919 ffdhe2048 (g = 2, 256-bit exponents, peer value must lie in the order-q subgroup).
* `session_id` = first 8 bytes of SHA-256("pt7 sid" || sorted nonces) as 16 hex chars.
* `session_key` = HKDF-SHA256(shared secret, salt = session_id, info = "pixeltether v0.7"), 32 bytes (the info
  string is a fixed protocol constant, unchanged in v0.8).
* code = first 2 bytes of HMAC-SHA256(session_key, "pair") mod 10000, shown as 4 digits on both consoles.
* datagrams (UDP 47771, prefix `PTC7` + JSON): hello `{"t":"h","p":"pt7","n","k"}` every 0.5 s;
  confirm `{"t":"c","m":HMAC16(key,"confirm"||sid)}`; reject `{"t":"r","m":HMAC16(key,"reject"||sid)}`.
* LAN and SoftAP: user confirms on both consoles (`ptctl pair confirm|reject`). Wi-Fi Direct and USB:
  auto-confirm at 0 s (transport already authenticated), code still displayed (`authenticated: true`).
* `connected` (status.json) only when both sides confirmed. Until then state `pairing` + `pair_code`.
* hello with another protocol id, or a peer that answers probes but never says `pt7` within 15 s ->
  `msg.version_mismatch`; reject -> `msg.pair_rejected`; no confirmation within 120 s -> `msg.pair_timeout`.
* `session_id` + `session_key` are written to `session.json` (next to status.json; one line JSON; 0600; tmp O_EXCL,
  fsync, rename; owned by the launching uid/gid) only while state == connected; removed otherwise, at linkd start, on
  every disconnect/exit path and by `ptctl status`/`disconnect` after a crash. Never in status.json, never logged,
  never printed by ptctl (`session_key: null`).

### status.json additions
`paired`, `pair_code`, `profile`, `qos`, `protection {applied, suspended, refused}`,
`pair {state, code, local_confirmed, authenticated, seconds_left, error, peer_confirmed}`; states
`pairing` and `waiting_usb` added. File 0644, directory 0755 (no secrets in it; see session.json above).

### Diagnostics (`ptctl diag`)
UDP `PTD1` = `PTD1` + seq(u32 BE) + zero padding to `--size` (8..1400). Patterns: input60 (60 pps, 32 B),
cablelink (window 1, unpaced, 24 B), bidir (window 32, 256 B), rom (TCP, <= 32 MiB), savestate (TCP, <= 1 MiB).
Counts 1..1 000 000 or `--seconds` 0.5..3600. Statistics are O(1) memory (log-bucket histogram,
~4 % percentile error; RFC 3550 jitter over RTT). Never auto-started; `diag status` / `diag cancel`.
TCP bulk: `PTB1` + size(u32 BE) + data, sink answers `OK` + size.

## v0.8 additions
- **Core ↔ linkd:** the cores ask linkd for the active session through `link.sock` (next to status.json, plus the
  abstract socket `@pixeltether-link` for the default directory), checked with SO_PEERCRED (root, linkd's uid or the
  player); `session.json` stays as fallback. Replies carry a reason when there is no link (service not running / not linked / link lost / session not
  readable), which the cores show in EN/ES.
- **muOS Device Link peers:** a stock muOS console (PixelTether not running) is recognised from its beacons and linked
  without pairing; that cable-only mode uses a key derived from the link addresses (integrity only, not a secret).
- **USB relay:** on kernels without ECM/NCM/RNDIS or TUN, a userspace relay (FunctionFS on the device side, usbfs on
  the host side) carries the same packets through a loopback tunnel for the cores. Device order: muOS Device Link
  (TAP) → ECM/NCM → relay.
- **gpSP session start:** the state snapshot includes the cartridge save memory; each side's hello carries the
  option values its GBA really runs with (the hidden copy uses them). State hashes cover the save memory too.
