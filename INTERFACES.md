# PixelTether v0.6 — interfaces between components (binding for all agents)

Product name **PixelTether**, tagline **"Plug & Play & Transfer"**. Never use Nintendo marks
(Game Boy, GBA, Nintendo…) in app/package/file/core names or titles. Describing compatibility
nominatively in help text is fine ("for GB/GBC/GBA games").

Runtime: **Python 3.7+ standard library only** (PortMaster itself requires Python 3, so it
exists on every device that runs the package) + **libSDL2-2.0.so.0 via ctypes** (present on all
target firmwares). No pip packages, no compiled helpers for the UI/backend.

## Layout (source: /root/gbl/v07/src/app/pixeltether)
```
pixeltether/
  pixeltether.py          UI entry point (owner: UI agent)
  ui/                     UI modules, font, drawing, screens (UI agent)
  locales/en.json es.json all user-visible strings, keys identical (UI agent; backend
                          messages use keys too, see "Message keys")
  backend/
    ptctl.py              CLI entry, JSON in/out (network agent)
    linkd.py              session daemon, survives UI exit (network agent)
    net_*.py              transports (network agent)
    contract.py           network contract constants (network agent)
    firmware.py           firmware detection + paths (packaging agent)
    cores.py              core install/manage (packaging agent)
  conf/                   settings.json lives here at runtime (created on first save)
  tests/                  per-component tests (each agent its own test_*.py files)
```

## Settings (UI owns the file; backend only reads `language`)
`<app_dir>/conf/settings.json`, written atomically (tmp + rename):
`{"language": "en"|"es", "version": 1}`. Default `en`. Language change applies immediately
and persists: closing the app in Spanish → it starts in Spanish next time.
Override dir with env `PIXELTETHER_CONF_DIR` (tests).

## Status file (backend writes, UI + gpSP core read)
Path `/tmp/pixeltether/status.json` (dir mode 0700), override env `PIXELTETHER_STATUS`.
Written atomically. Fields (all present; unknown values null):
```
{ "version": 1,
  "state": "idle"|"searching"|"connecting"|"connected"|"error",
  "transport": null|"wifi-direct"|"usb"|"hotspot"|"lan",
  "role": null|"host"|"guest",
  "iface": "p2p-wlan0-0"|null, "local_ip": "192.168.77.1"|null,
  "peer_ip": "192.168.77.2"|null, "peer_name": "..."|null,
  "since": 1733222222.5|null,          # epoch seconds of connection
  "rtt_ms": 3.2|null, "jitter_ms": 0.8|null, "loss_pct": 0.0|null,
  "rom_share": false,                   # user allowed sending own ROM to the peer (RAM only)
  "message": "msg.key"|null,           # last user-facing message key (see locales)
  "daemon_pid": 1234|null,
  "updated": 1733222230.1 }
```
The gpSP core reads only `peer_ip` and `rom_share` (already implemented in C).

## Network contract (unchanged from v0.5 + v0.6 additions)
Subnet 192.168.77.0/24: host .1, guest .2 (Wi-Fi Direct, hotspot, USB use it; LAN uses the
existing LAN addresses). UDP 47771 diagnostics/echo, TCP 56400 Gambatte, UDP 47772 gpSP
discovery, TCP 47773 gpSP session, UDP 47774 gpSP inputs. Discovery beacon on 47772 also lets
the UI find peers on LAN.

## Backend CLI (UI calls it as a subprocess; never blocks the UI thread)
`python3 backend/ptctl.py <command> [args] --json` → one JSON object on stdout, exit 0 on success.
```
status                         -> status.json contents + {"capabilities": {...}}
caps                           -> {"root": bool, "sudo": bool, "wifi_p2p": bool, "softap": bool,
                                   "usb_gadget": bool, "usb_host_net": bool, "lan": bool,
                                   "firmware": "muos"|..., "notes": [msg keys]}
wifi-direct scan               -> {"peers": [{"addr": "...", "name": "..."}]}
wifi-direct connect <addr>     -> starts linkd, returns immediately {"started": true}
wifi-direct listen             -> be discoverable/accept (the other console connects)
usb start                      -> gadget (create once, keep) or host side, then linkd
hotspot start|join             -> SoftAP host / join peer's AP (fallback when P2P missing)
lan start                      -> use current LAN; discovery via UDP 47772 beacons
diag [--count 400]             -> {"rtt_ms":..,"jitter_ms":..,"loss_pct":..,"cpu_pct":..}
disconnect                     -> stop linkd, restore network state, free resources
cores <sub> ...                -> forwarded to backend/cores.py main(argv) (see below)
```
Errors: exit≠0 and `{"error": "msg.key", "detail": "..."}`.

## Cores (packaging agent) — `ptctl cores ...`
```
cores list                      -> installed/available PixelTether cores, defaults per system
cores install <name>            -> transactional copy into the firmware's core dir
cores set-default <system> <name>   (backup of the previous assignment first)
cores restore-default <system>  -> restores the backed-up assignment
cores uninstall <name>          -> removes only files this package installed (manifest)
```
Core file names: `gpsp_pixeltether_libretro.so` (GBA link), `gambatte_pixeltether_libretro.so`
(GB/GBC link). Same-partition rule: install only into the core directory of the firmware on the
partition the firmware actually uses; refuse anything else. Manifest + backups under
`<app_dir>/conf/cores/`.

## Message keys (shared)
Backend returns keys like `msg.no_root`, `msg.p2p_unsupported`, `msg.peer_not_found`,
`msg.connected`, `msg.disconnected`, `msg.low_memory`; the UI translates via locales. Any key
used anywhere must exist in both en.json and es.json (a test checks this).

## Exit behaviour
UI "Exit" never stops linkd. If connected it shows "Connection will remain active." /
"La conexión seguirá activa." before closing. "Disconnect" stops linkd and restores.

## Safety rules (all agents)
No sudoers edits, no chmod 777, no default passwords (SoftAP uses a random WPA2 passphrase shown
on screen), no PolicyKit changes, no permanent kernel/module changes (USB gadget via configfs at
runtime only), no files outside the app dir except /tmp/pixeltether and the firmware core dir
(cores agent, with manifest). Never publish anything. No ROM/BIOS files in the package.
