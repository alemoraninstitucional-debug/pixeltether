# PixelTether v0.8 - privileges, networking and PortMaster mechanisms by firmware

From firmware source research (2026-12-03; working notes not published) and the v0.8 field reports
(RG353V / dArkOS, Miyoo Flip / Knulli, RG35XX-H / muOS). "Confirmed by source" means read in the cited
repository/script; "theoretical" means unverified, inferred or not found. No credentials appear here.
Contract (section 7): `ptctl` runs privileged commands directly when euid is 0, else through `PT_ESUDO`
(PortMaster's `$ESUDO`, exported by the launcher), else `sudo -n`, else `msg.no_root`.

## 1. Who runs the port, and how privileges are obtained

| Firmware | Ports run as | ESUDO that PortMaster computes | PixelTether consequence | Status |
|---|---|---|---|---|
| muOS | root | `""` (hard-coded in `muos/control.txt`) | direct; `PT_ESUDO` empty | confirmed by source |
| Knulli | root | `""` (hard-coded in `knulli/control.txt`) | direct | confirmed by source |
| ROCKNIX | root | `""` (busybox `sudo` stub exits 1, so the "no sudo" branch) | direct; never call bare `sudo` | confirmed by source |
| UnofficialOS | root | `""` expected (JELOS lineage) | direct | theoretical (not read) |
| AmberELEC | root | `""` expected (stub not read) | direct | theoretical |
| ArkOS | user `ark` | `sudo --preserve-env=...` (`ESUDOKILL=-sudokill`) | `$PT_ESUDO cmd` | passwordless sudo implied by unattended `sudo perfmax`: theoretical for ArkOS itself |
| dArkOS | user `ark` | same as ArkOS | `$PT_ESUDO cmd` | passwordless sudo confirmed by source (`/etc/sudoers.d/ark-no-sudo-password` written by `utils.sh`) |

Launchers: PortMaster `PixelTether.sh` sets `PT_ESUDO=""` when `id -u` is 0, else `PT_ESUDO="$ESUDO"`; it never
calls sudo itself. muOS `mux_launch.sh` sets `PT_ESUDO=""`. PixelTether never edits sudoers or PolicyKit.

## 2. Networking per firmware (what the network workstream can rely on)

| Firmware | Network manager | USB gadget | Status |
|---|---|---|---|
| muOS | wpa_supplicant + dhcpcd run directly (`S02network.sh`); profiles written by `wpa.sh` | configfs (`/sys/kernel/config/usb_gadget/muos`); ADB, MTP (ffs), "Device Link"; **no g_ether/ECM/RNDIS function** | confirmed by source |
| ArkOS | NetworkManager (`nmui`, `nmcli`) | not documented | Wi-Fi tooling confirmed by source; gadget theoretical |
| dArkOS | NetworkManager (`finishing_touches.sh`, polkit rule for NM) | none found | confirmed by source / theoretical |
| ROCKNIX | ConnMan with iwd | configfs `usbgadget` script with **NCM/RNDIS** network functions | confirmed by source; scan/connect script not read |
| Knulli | ConnMan (`batocera-wifi` uses `connmanctl`) | configfs `S28usbmode` on H700: MTP or ADB, no network function in the part read | confirmed by source (partial) |
| AmberELEC | ConnMan with wpa_supplicant package | not found | theoretical |
| UnofficialOS | ConnMan 1.44; iwd not verified | `usbgadget` + autostart present, functions not read | partly confirmed |

## 3. Core install and default-core access (cores workstream)

| Firmware | Cores dir (writable?) | RetroArch ABI | Default-core mechanism used | Status |
|---|---|---|---|---|
| muOS | `/opt/muos/share/core` (rootfs; writability unverified) | 64-bit | override script (+ per-game cfg respected) | dir confirmed; writability, precedence of override vs `info/content/<dir>/core.cfg`: theoretical |
| ArkOS / dArkOS | `~ark/.config/retroarch{,32}/cores` (writable) | both; choose by RetroArch actually launched | ES-fcamod `es_settings.cfg` + `es_systems.cfg` + playlist | confirmed by source for the mechanism; file contents on images theoretical |
| ROCKNIX / UnofficialOS | `/tmp/cores` overlay, upper `/storage/cores` (lower read-only) | 64-bit, **gpSP via `retroarch32`** | `system.cfg` keys | confirmed by source; install via upperdir: theoretical |
| Knulli | `/usr/lib/libretro` read-only | 64-bit | `batocera.conf` keys | read-only dir: install refused (`msg.core_dir_not_found`); key syntax theoretical |
| AmberELEC | `/tmp/cores` overlay | 64-bit | `system.cfg` keys | theoretical |

The partition rule (cores.py) additionally requires port dir, RetroArch executable and cores dir on one
read-write filesystem; see `COMPATIBILITY.md` section 1. Config files outside the port partition need explicit
authorization (`needs_authorization`, then `--authorize <path>`).

## 4. Default admin credentials

Deliberately not stored or used. PixelTether never needs them: it does not log in over SSH. Where a firmware
documents them, the pages are: muOS https://muos.dev/tour/modules/muxwebserv ; ArkOS FAQ on
https://github.com/christianhaitian/arkos/wiki ; ROCKNIX https://rocknix.org/faqs/ ; Knulli
https://knulli.org/configure/ssh/ ; dArkOS: read `utils.sh` in its repository; AmberELEC and UnofficialOS:
not found (theoretical).

## 5. PortMaster mechanisms relevant to packaging

Confirmed by source (PortMaster-GUI `control.txt`, `funcs.txt`, `device_info.txt`; packaging docs):

- `control.txt` sets `directory`, `controlfolder`, `ESUDO`, `ESUDOKILL`, `GPTOKEYB`, `CFW_NAME`, `DEVICE_ARCH`
  (`uname -m` mapped: aarch64/arm64 to aarch64, armv7*/armhf/armv8l to armhf; **PixelTether must not use this for
  core selection** because the RetroArch ELF decides, e.g. gpSP on ROCKNIX is 32-bit on an aarch64 device).
- `funcs.txt` provides `bind_directories`, `pm_finish` and friends; `pm_finish` is called at the end of the launcher.
- Port layout: `port.json`, `screenshot` (4:3, at least 640x480), `README.md`, `gameinfo.xml`, one `Name.sh`,
  `licenses/`; `min_glibc` hides ports on older systems (left empty: the cores target glibc 2.28).
- Our PortMaster zip follows that layout; `pixeltether.zip` and the byte-identical `gameboylink.zip` alias.

Theoretical / open: whether the official catalog accepts non-game utilities (no rule found; ask the maintainers
before submitting); the standalone zip works without catalog acceptance because the launcher only sources
`control.txt`.

## 6. glibc floor

Lowest glibc found is 2.30 (ArkOS, Ubuntu 19.10; PortMaster docs hint some images are newer). Cores are
built in a Debian buster (2.28) environment, so they are not newer than any listed system. Derived from recipe
versions, never from running `ldd` on a device. Kernel age (4.4 on RK3326, 4.9 on H700) is a separate risk for
new syscalls in the cores.

## 7. Replace system cores: privileges (cores workstream)

Writes happen directly when the core file and its directory are writable for the current user (always as root).
Otherwise the single privileged operation is `cores.py _priv replace|restore <entry id>`, started through
`broker.elevate_argv` (root, or `PT_ESUDO` validated by broker.py; no bare `sudo -n`). It accepts no path, command or
content from the command line: it acts only on an entry of `conf/core-replace.json`, re-checks that the entry names a
`gpsp*.so`/`gambatte*.so` file, that the source lies inside the package `cores/` dir and that SHA-256 values match.
Residual risk: the manifest and package live on the user-writable SD card, as for the broker elevation itself.
If no privilege is available the hit is reported `skipped: no_permission` and that firmware falls back to the named
core install (section 3). Read-only partitions are never remounted. broker.py (network workstream) owns elevation and
may need to allow-list this operation; nothing else runs privileged. Not verified on any device.
