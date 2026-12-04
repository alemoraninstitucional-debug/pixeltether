# PixelTether Network Broker (backend/broker.py)

The broker is the only module that runs privileged commands. It exposes a CLOSED list of
operations; each validates its parameters and builds a fixed argv. There is no call that takes a
caller-supplied command line, nothing goes through a shell, and nothing received from the remote
console can reach it (the network only feeds the pairing state machine, see PROTOCOL.md).
A test (`test_broker_ops`) fails if any `net_*.py`, `linkd.py` or `diag.py` imports `subprocess`
or calls a raw run helper.

## Operations
| op | what it runs | notes |
|---|---|---|
| list_interfaces | `ip -o link show`, `iw dev` | read-only |
| query_capabilities | `iw list` | read-only |
| wifi_on(iface) | `rfkill unblock wifi`, `ip link set dev IF up` | |
| scan(iface[,freq]) | `iw dev IF scan [freq F]` | freq in allow-list |
| survey(iface) / link_info(iface) / stats(iface) | `iw ... survey dump`, `iw ... link`, sysfs counters | read-only |
| p2p_find(ctrl,s) / p2p_pair(ctrl,mac,...) / p2p_group_remove(ctrl,if) | supplicant control socket | closed command list, see below |
| set_ip / del_ip(iface, cidr) | `ip addr add/del CIDR dev IF` | CIDR must be a /24 inside a contract subnet |
| link_set(iface, up) | `ip link set dev IF up/down` | |
| routes / route_get(peer) | `ip -4 route show table all`, `ip -4 route get PEER` | peer inside contract subnets |
| apply_optimizations / restore_optimizations / get_power_save | `iw dev IF get/set power_save` | closed setting list, each setting read back to verify |
| iface_add_ap / iface_del | `iw dev BASE interface add ptapN type __ap`, `iw dev IF del` | only `ptapN` / `p2p-*` names |
| start_hostapd / start_ap_supplicant | hostapd / wpa_supplicant `-B` | conf and pid files must live inside the state dir (realpath checked) |
| netmgr_set_managed | `nmcli dev set IF managed yes/no` | |
| usb_prepare_configfs | `modprobe libcomposite`, `mount -t configfs` | path fixed to /sys/kernel/config; runtime only |
| restore | undo the journal (LIFO) | |
| disconnect | SIGTERM/SIGKILL linkd, then restore | |

Supplicant control commands (`Ctrl.cmd` checks every line): PING, ATTACH, STATUS, SCAN(_RESULTS),
LIST/ADD/REMOVE/ENABLE/SELECT_NETWORK, SET_NETWORK ssid/psk/key_mgmt WPA-PSK/bgscan, GET_NETWORK
bgscan, GET device_name, SET device_name, GET_CAPABILITY modes, P2P_FIND/STOP_FIND/CANCEL/PEER,
P2P_CONNECT (pbc, go_intent 0-15, freq in allow-list), P2P_GROUP_REMOVE. Everything else
(SAVE_CONFIG, SET country, DISCONNECT, TERMINATE, ...) is refused.

## Validation
* interface names `^[A-Za-z0-9_.-]{1,15}$` (no `.`/`..`); AP interfaces `^ptap[0-9]{1,2}$`
* IPv4: dotted quad only, inside 192.168.77.0/24 or 192.168.78.0/24, never network/broadcast; prefix 24
* frequency: 2412-2462 and 5180/5200/5220/5240/5745/5765/5785/5805/5825 only (no DFS, no 6 GHz)
* Wi-Fi settings: only `power_save on|off`. Encryption, regulatory domain, channel and tx power are
  not reachable. Unknown operation or setting -> `msg.bad_args`.
* the child environment is scrubbed (`PATH` fixed to system dirs, `LC_ALL=C`); test overrides only
  with `PT_ALLOW_TEST=1`.

## Privilege model (contract section 7 + coordinator decision)
1. euid 0 -> direct (muOS, Knulli: PortMaster runs ports as root, `ESUDO=""`).
2. else `PT_ESUDO` (exported by the PortMaster launcher). Accepted only as `sudo`/`doas` (bare name or
   a path in /usr/bin, /bin, /usr/sbin, /sbin, /usr/local/bin) with `-n -E --non-interactive
   --preserve-env[=LIST]`; `-n` is forced; it must pass a `true` probe. Example: ArkOS/dArkOS
   `sudo --preserve-env=...`.
3. else `msg.no_root`. A bare `sudo -n` is deliberately NOT tried: when ESUDO is empty and we are not
   root the firmware has no usable sudo (stub `sudo` on ROCKNIX/AmberELEC/UnofficialOS).
Reported by `ptctl perms` as `auth` = root | esudo | none (`sudo-n` is reserved, never selected).

Elevating the process: `ptctl` (when it needs root) re-runs itself with `broker.elevate_argv()`:
`<esudo> env -i PATH=<system> [forwarded PIXELTETHER_* vars] python -I -B <realpath script> args`.
The script path is resolved and must be inside the backend directory.

## Residual risk: Python on a writable SD card
The elevated code is ordinary Python read from the SD card. Anyone who can modify those files (another
local user, a malicious card image, a compromised port) gets root the next time the user starts
PixelTether through sudo. Mitigations implemented:
* `check_backend_integrity()`: the backend directory, its parent, every `*.py` and `__pycache__`
  must not be group/world-writable and must be owned by root or the current user; otherwise the
  elevation is refused (`msg.no_root`, detail "refusing to elevate: ...").
* resolved script path pinned; isolated interpreter (`-I -B`); scrubbed environment (`env -i`);
  only PIXELTETHER_STATUS / PIXELTETHER_CONF_DIR forwarded (all `PT_*` only in test mode).
Not mitigated:
* FAT/exFAT cards report every file as world-writable, so on such a mount the check refuses to
  elevate; on firmware where ports already run as root (euid 0) no elevation happens and the
  files are trusted as the launcher trusts them. Nothing here can protect against an attacker
  who already controls the card contents when the launcher itself runs as root.
* time-of-check/time-of-use between the integrity check and Python importing the modules.
* the sudo rule itself (PortMaster's) usually permits all commands, so the user can already become
  root; the broker limits what PixelTether does, not what a hostile local user could do.
* status.json is 0644 in a 0755 directory (contract section 2) but holds no secrets: `session_id`/`session_key`
  live in `session.json` (0600, owned by the launching user, only while connected). A process running as the
  same user, or root, can still read it; the state directory name is also visible to every local user.
* the optional `game_active` marker (profile changes refused while it exists) is written by nothing today; its
  absence is the normal case and simply allows profile changes.

## Remote device is never trusted
No datagram, TCP frame or beacon is turned into a broker call. Control datagrams (`PTC7`) only drive
the pairing state machine; diagnostic datagrams (`PTD1`) are echoed verbatim; the TCP diag sink
discards data. Administrative commands arrive only from the local user through `ptctl` and the
local RPC directory (`<state>/rpc`, closed command list, files must be owned by root or the state
directory owner).
