# PERMISSIONS-RESEARCH: privileges, networking, USB gadget, PortMaster mechanisms (researched 2026-12-03)

Rules: values come from the cited URLs or repos. "unverified" means no primary source found. No passwords appear in this file; section 2 gives only the official doc page where the owner can look the value up.

## 1. Per-firmware privilege and network matrix

| Firmware | Ports run as | sudo? passwordless? | Network manager and how the firmware's own Wi-Fi flow scans / connects | USB gadget (configfs / g_ether) | Sources |
|---|---|---|---|---|---|
| **muOS 2606.0** | **root** (all scripts run as root; no `sudo` use in PortMaster's muOS `control.txt`, which sets `ESUDO=""`). Default user/groups: root; groups unverified | No sudo needed (root). Not checked whether a sudo binary exists | **wpa_supplicant + dhcpcd directly** (no ConnMan / NM / iwd). `script/init/async/S02network.sh` runs `/usr/sbin/wpa_supplicant` and `dhcpcd`. `script/var/wpa.sh` writes `network={ ssid=<hex> scan_ssid=1 psk=... priority=... }` blocks via `wpa_passphrase`. Profile data in `MUOS/network/*` (ssid, pass, type, address, gateway, dns). Return codes: invalid password, AP not found, DHCP failed, etc. | **configfs yes** (`/sys/kernel/config/usb_gadget/muos`, `script/system/usb_gadget.sh`). Functions offered: **ADB and MTP via FunctionFS (`ffs`)**, plus a "Device Link" gadget (`mulink`). **No g_ether / ECM / RNDIS network function in that script** | https://github.com/MustardOS/internal/blob/main/script/init/async/S02network.sh ; https://github.com/MustardOS/internal/blob/main/script/var/wpa.sh ; https://github.com/MustardOS/internal/blob/main/script/system/usb_gadget.sh ; https://github.com/PortsMaster/PortMaster-GUI/blob/main/PortMaster/muos/control.txt |
| **ArkOS** (RK3326 / RK3566) | Normal user **`ark`** (home `/home/ark`), `sudo` for privileged work. ES `es_systems.cfg` launch lines call `sudo perfmax` unattended. Groups: unverified | `sudo` exists. Passwordless is **confirmed in dArkOS** (`utils.sh` writes `/etc/sudoers.d/ark-no-sudo-password`); for ArkOS the same behaviour is implied by unattended `sudo perfmax`, not independently read from its sudoers | **NetworkManager.** Official script `Wifi.sh` (tools menu, repo dir `11162020/`) runs `sudo nmui`, a NetworkManager UI. `Enable Wifi.sh` / `Disable Wifi.sh` (dir `11242020/`) run `sudo nmcli r wifi on/off`. ES "Options > WIFI > Connect to new Wifi connection" is the GUI path. Special-character passwords: `wifikeyfile.txt` in the `tools` folder is imported at boot | Not documented; the arkos repo has no gadget script. unverified | https://github.com/christianhaitian/arkos/blob/main/11162020/Wifi.sh ; https://github.com/christianhaitian/arkos/blob/main/11242020/Enable%20Wifi.sh ; https://github.com/christianhaitian/arkos/wiki/Frequently-Asked-Questions---RG353V (Wi-Fi menu, `wifikeyfile.txt`) |
| **dArkOS** | User **`ark`**, `useradd ark -m -s /bin/bash` in `utils.sh` | **Yes, passwordless**: `ark ALL= NOPASSWD: ALL` in `/etc/sudoers.d/ark-no-sudo-password` plus `Defaults !secure_path`. A second drop-in preserves `SDL_VIDEO_EGL_DRIVER` through sudo | **NetworkManager** (`finishing_touches.sh` edits `/etc/NetworkManager/NetworkManager.conf` and adds a polkit rule for `org.freedesktop.NetworkManager`). Same `nmui` / `nmcli` approach as ArkOS (scripts not re-read in this repo) | No gadget tooling found in the repo. unverified | https://github.com/christianhaitian/dArkOS (`utils.sh`, `finishing_touches.sh`, `FreeSudo.sh`) |
| **ROCKNIX** | **root** (single-user system, systemd) | `sudo` is a busybox **stub that prints "You are 'root' so 'sudo' is not required or supported" and exits 1**. PortMaster's `control.txt` therefore takes the "No sudo present" branch and sets `ESUDO=""` | **ConnMan built with `--enable-iwd`** (ConnMan 1.44 plus iwd 3.12; wpa_supplicant not a ConnMan dependency in the recipe). Wi-Fi is driven through ES settings; per-settings flags such as `wifi.enabled` live in `/storage/.config/system/configs/system.cfg`. `packages/network/connman/scripts/connman-setup` is the boot helper. Exact scan/connect script not read: unverified | **Yes**: `usbgadget` script builds configfs gadgets with **NCM / RNDIS (USB network)** functions (derived from rundekugel's USBGadgetNetwork); autostart `081-usbgadget`; H700 sleep quirk `005-usbgadget`; RK3326 carries dwc2 gadget patches | https://github.com/ROCKNIX/distribution/blob/next/packages/sysutils/busybox/scripts/sudo ; https://github.com/ROCKNIX/distribution/blob/next/packages/network/connman/package.mk ; https://github.com/ROCKNIX/distribution/blob/next/projects/ROCKNIX/packages/rocknix/sources/scripts/usbgadget |
| **Knulli** | **root** | No sudo; `knulli/control.txt` hard-sets `ESUDO=""` | **ConnMan** (`etc/init.d/S20connman`, `/etc/connman/main.conf`). `batocera-wifi` script uses `connmanctl services` / `connmanctl scan wifi`. wpa_supplicant presence not verified | **Yes, configfs**: `S28usbmode` on H700 builds a gadget at `/sys/kernel/config/usb_gadget/g1` with **MTP (mass storage) or ADB**, controlled by `system.usbmode`; no g_ether in the portion read | https://github.com/knulli-cfw/distribution (`board/batocera/allwinner/h700/fsoverlay/etc/init.d/S28usbmode`, `package/batocera/core/batocera-scripts/scripts/batocera-wifi`) ; https://github.com/PortsMaster/PortMaster-GUI/blob/main/PortMaster/knulli/control.txt |
| **AmberELEC** | **root** (EmuELEC / LibreELEC lineage) | `packages/sysutils/busybox/scripts/sudo` stub exists in the tree (not read; assumed same as ROCKNIX). `control.txt` falls back to `ESUDO=""` | **ConnMan** (`packages/network/connman`) with `wpa_supplicant` package present. Wi-Fi front end scripts not read: unverified | Not found. unverified | https://github.com/AmberELEC/AmberELEC (tree listing) |
| **UnofficialOS** | **root** (JELOS lineage) | No sudo expected; PortMaster falls to `ESUDO=""` (its `control.txt` has an explicit `OS_NAME == UnofficialOS` branch for RA path only) | **ConnMan 1.44** (`packages/network/connman/package.mk`); iwd backend not verified | `usbgadget` script and autostart `081-usbgadget` present (functions not read) | https://github.com/RetroGFX/UnofficialOS |

## 2. Default admin credential documentation (URLs only; values deliberately omitted)

| Firmware | Publicly documented? | Official doc to consult |
|---|---|---|
| muOS | Yes (SSH and SFTP logins both described) | https://muos.dev/tour/modules/muxwebserv ; https://muos.dev/web/sftpfilebrowser |
| ArkOS | Yes (FAQ gives user and password, and how to set a root password) | https://github.com/christianhaitian/arkos/wiki/Frequently-Asked-Questions---RG353V (and sibling FAQ pages). SSH and Samba are off by default; enable via ES Options > Enable Remote Services (https://github.com/christianhaitian/arkos/wiki) |
| dArkOS | The build scripts set a known default for user `ark`; no end-user doc page located. Read `utils.sh` in the repo yourself | https://github.com/christianhaitian/dArkOS |
| ROCKNIX | Yes, but wiki pages differ (one says the root password is regenerated each boot and shown under System Settings > Security, another names a default). SSH is off in release builds | https://rocknix.org/faqs/ ; https://rocknix.org/play/add-games/ |
| Knulli | Yes (root login; value is also shown in System settings > Security) | https://knulli.org/configure/ssh/ |
| AmberELEC | unverified | https://github.com/AmberELEC/AmberELEC/wiki |
| UnofficialOS | unverified | https://github.com/RetroGFX/UnofficialOS |
| Batocera (reference) | Yes | https://wiki.batocera.org/security |

## 3. PortMaster mechanisms

Primary sources: https://github.com/PortsMaster/PortMaster-GUI (`PortMaster/control.txt`, `funcs.txt`, `device_info.txt`, per-OS subfolders `muos/`, `knulli/`, `batocera/`); packaging docs https://portmaster.games/contribute/porting/packaging/ (the old `portmaster.games/packaging.html` redirects there) and https://github.com/PortsMaster/PortMaster-Wiki-New/blob/main/docs/contribute/porting/packaging.md ; port repo rules https://github.com/PortsMaster/PortMaster-New (README.md, AGENTS.md).

### 3.1 control.txt and funcs.txt

- `control.txt` is sourced by every port launcher. It sets `CUR_TTY=/dev/tty0`; `directory` (`roms2` if `/etc/fstab` mentions it and the Plymouth text theme exists, else `roms`); `controlfolder` (first existing of `/PortMaster`, `/opt/system/Tools/PortMaster`, `/opt/tools/PortMaster`, else `/$directory/ports/PortMaster`); the sudo variables below; `SDL_GAMECONTROLLERCONFIG_FILE=$controlfolder/gamecontrollerdb.txt`; per-CFW RetroArch location (`raloc`, `raconf`: ArkOS `/usr/local/bin`, TheRA and RetroOZ `/opt/retroarch/bin`, JELOS / UnofficialOS `/usr/bin` with `/storage/.config/retroarch/retroarch.cfg`, other `/storage` OSes `/usr/bin` with `/storage/roms/gamedata/retroarch/config/retroarch.cfg`); `get_controls()` (sets `DEVICE`, `param_device`, `ANALOGSTICKS`, `LOWRES`, `HOTKEY` by probing `/dev/input/by-path/`); and sources `$controlfolder/device_info.txt` (which exports `CFW_NAME`, `DEVICE_ARCH`). When `ESUDO` is non-empty it runs `$ESUDO chmod 666 /dev/tty0 /dev/tty1 /dev/uinput`.
- `device_info.txt` maps `uname -m` to `DEVICE_ARCH`: `aarch64|arm64` to `aarch64`, `armv7*|armhf|armv8l` to `armhf`, `x86_64|amd64` to `x86_64`, anything else defaults to `aarch64`. `CFW_NAME` values include muOS, ROCKNIX, JELOS, knulli, Batocera.linux, AmberELEC, ArkOS, dArkOS, dArkOSRE, TheRA, RetroOZ, spruce, RetroDECK, plumOS.
- `funcs.txt` (`PM_FUNCS_VERSION=5`) provides: `bind_directories DEST SRC`, `bind_files DEST SRC` (bind-mount, or symlink when `PM_CAN_MOUNT` is not `Y`; default `Y`), `pm_message`, `pm_message_close`, `pm_message_end`, `pm_show_error`, `pm_gptokeyb_finish`, `pm_finish` (stops gptokeyb, closes messages, restarts `oga_events`, resets the TTY), `pm_begin_splash` / `pm_end_splash` / `pm_platform_helper` (placeholders). It defines `PM_RESOURCE_DIR`, `PM_LIBRARY_PATH` (`libs.<arch>`, with armhf first when `PORT_32BIT=Y`), `PM_MSG_BIN`, `PM_VERSION`. It does not define `ESUDO` or `DEVICE_ARCH` (caller supplies them) and has no glibc logic.

### 3.2 ESUDO / ESUDOKILL: exact definitions and per-firmware difference

Generic `PortMaster/control.txt` (used by ArkOS, dArkOS, AmberELEC, ROCKNIX, UnofficialOS, others):

```sh
sudo echo "Testing for sudo..." > /dev/null 2>&1
if [ $? != 0 ]; then
  export ESUDO=""
  export ESUDOKILL="-1"          # for 351Elec and EmuELEC use "-1" (numeric one) or "-k"
  export ESUDOKILL2="-1"
else
  export ESUDO="sudo --preserve-env=SDL_GAMECONTROLLERCONFIG_FILE,DEVICE,param_device,HOTKEY,ANALOGSTICKS,SDL_KMSDRM_ORIENTATION,SDL_KMSDRM_ROTATION"
  export ESUDOKILL="-sudokill"   # for ArkOS, RetroOZ, and TheRA use "-sudokill"
  export ESUDOKILL2="-Z"
fi
export GPTOKEYB="$ESUDO $controlfolder/gptokeyb $ESUDOKILL"
export GPTOKEYB2="$ESUDO env LD_PRELOAD=$controlfolder/libinterpose.${DEVICE_ARCH}.so $controlfolder/gptokeyb2 $ESUDOKILL2"
```

| Firmware | `ESUDO` | `ESUDOKILL` | Mechanism |
|---|---|---|---|
| ArkOS, dArkOS | `sudo --preserve-env=...` (list above) | `-sudokill` (`ESUDOKILL2=-Z`) | `sudo` works, so the second branch |
| ROCKNIX, UnofficialOS, AmberELEC | `""` | `-1` | busybox stub sudo fails, or none; first branch |
| muOS | `""` (hard-coded in `muos/control.txt`; controlfolder `/mnt/mmc/MUOS/PortMaster`; directory derived from script path, `mnt/sdcard` or `mnt/mmc`) | `-1` | no sudo logic; also sets `LD_LIBRARY_PATH=/opt/python/lib:...` |
| Knulli, Batocera | `""` (hard-coded; directory `userdata/roms`) | `-1` | `knulli/control.txt`, `batocera/control.txt` |

Consequence for PixelTether: write privileged calls as `$ESUDO cmd` (never bare `sudo`). Under an empty `ESUDO` the command runs directly as root; under ArkOS / dArkOS it runs through passwordless sudo.

### 3.3 Variables a port launcher gets

`$controlfolder`, `$directory` (roms root; port path is `/$directory/ports/<port>/`), `$ESUDO`, `$ESUDOKILL`, `$ESUDOKILL2`, `$GPTOKEYB`, `$GPTOKEYB2`, `$DEVICE_ARCH` (`aarch64` / `armhf` / `x86_64`; selects `portexecutable.${DEVICE_ARCH}` and `libs.${DEVICE_ARCH}`), `$CFW_NAME`, `$CUR_TTY`, `$ANALOGSTICKS` / `$ANALOG_STICKS`, `$LOWRES`, `$DEVICE` / `$param_device`, `$HOTKEY`, `$SDL_GAMECONTROLLERCONFIG_FILE`, `$PORT_32BIT`, `$PM_CAN_MOUNT`, `$PM_LIBRARY_PATH`. Template and usage: https://portmaster.games/contribute/porting/script-templates/ and the `packaging.markdown` in PortMaster-Website.
Standard launcher boilerplate: pick `controlfolder` from the three known locations, `source $controlfolder/control.txt`, `[ -f ${controlfolder}/mod_${CFW_NAME}.txt ] && source ...`, `get_controls`, set `GAMEDIR=/$directory/ports/<port>`, `cd` there, optionally `bind_directories`, run the binary under `$GPTOKEYB "<exe>" -c "<map>.gptk" &`, finish with `pm_finish`.

### 3.4 Current port.json / gameinfo.xml requirements

- A port is a directory `ports/<name>/` with: `port.json`, `screenshot.{jpg,png}` (4:3, at least 640x480, shows gameplay), `README.md`, `gameinfo.xml`, one launch script `Name.sh` (ends in `.sh`, committed 644), a port directory matching the folder name, optional `cover.{jpg,png}`, optional `licenses/`. Port name: starts with `a-z` or `0-9`, then `a-z 0-9 . _`. Script and directory names must be unique across the project. Files over 90 MB must be chunked with `tools/build_data.py`.
- `port.json` (current example uses `"version": 4`; older docs show 2): `name` (zip name), `items` (script and dir), `items_opt`, `attr` = `title`, `porter[]`, `desc`, `desc_md`, `inst`, `inst_md`, `genres[]`, `image`, `rtr` (ready to run), `exp`, `runtime[]`, `store[]`, `availability`, `reqs[]`, `arch[]` (`aarch64`, `armhf`; not needed for runtime-based ports), `min_glibc`. `min_glibc` makes PortMaster hide the port on devices with an older glibc; fill it only if the port ships its own binaries, and leave it empty if built on 20.04 to support ArkOS.
- `gameinfo.xml`: `<gameList><game>` with `path` (`./Name.sh`), `name`, `desc`, `releasedate` (`YYYYMMDDT000000`), `developer`, `publisher`, `genre`, `image` (`./<portdir>/screenshot.png`). CI fails if it is out of sync with files on disk. Metadata editor: https://portmaster.games/metadata-editor.html
- PR process: documented testing thread in `#testing-n-dev` on the PortMaster Discord; test on AmberELEC, dArkOS, muOS, ROCKNIX (Libmali and Panfrost) and Knulli at 640x480; scripts must be CFW-agnostic and use `$ESUDO` and `bind_*` helpers (AGENTS.md: "Scripts must be CFW-agnostic"). Sources: https://github.com/PortsMaster/PortMaster-Wiki-New/blob/main/docs/contribute/porting/packaging.md ; https://github.com/PortsMaster/PortMaster-New/blob/main/AGENTS.md

### 3.5 Does the official catalog accept non-game utilities?

No explicit rule was found. I searched the packaging docs, the PortMaster-Wiki-New docs tree and PortMaster-New's README and AGENTS.md for non-game, utility, tool and emulator policy text and found none. Everything is written around "ports" of games. The only scope-style hard-nos are DRM-bypass / Steam-emulator tooling and dropping the original porter's credit (AGENTS.md: "Hard nos: DRM-bypass/Steam-emulator tooling..."). The README's own tagline is "a simple tool that allows easy installation of Ports", and the gameinfo.xml / genres schema is game-oriented. Status for PixelTether: **unverified, so ask the maintainers** in the PortMaster Discord (`#testing-n-dev` or the suggestions channel) before preparing a submission. Fallback: distribute a standalone zip, since a launcher script that sources `control.txt` works from any firmware's tools or ports folder without catalog acceptance.
