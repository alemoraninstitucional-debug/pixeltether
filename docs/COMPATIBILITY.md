# PixelTether v0.8.2 - firmware compatibility, core install and packaging

v0.8.1 adds read-only board facts (`backend/board.py`, `ptctl board`): the OTG port type (`usb-c` / `legacy` /
`unknown`) and the RK3326 legacy-port family (R36S family, RG351, ODROID-GO Advance / Super, RGB10 / RGB20 /
RK2020, K36, MagicX XU10). They drive the Cable warnings only; install paths are unchanged. The README has an
install guide per firmware built from the paths below.

**Status: implemented and tested ONLY on fake firmware trees (`backend/fakes_fw`), fake mount tables,
and the host x86_64 build of the load probe. No claim is made about any physical device or real firmware
image.** Two labels are used throughout:

- **confirmed by source**: the path/rule was read in a primary source (firmware repository or its scripts),
  during the 2026-12-03 firmware research (notes not published; sources listed in section 6). Even then it was
  read from build recipes and scripts, not observed on a running device.
- **theoretical**: from memory, a secondary source, inference, or not found. May be wrong.

Privileges and networking per firmware: see `docs/PERMISSIONS-BY-FIRMWARE.md`.

## 1. How the cores are chosen and installed (cores.py, retroarch.py)

1. **Which RetroArch.** `retroarch.detect()` looks, in order, at running processes (`/proc/*/cmdline`, `exe`),
   firmware launch scripts, then a list of known paths (known paths are theoretical). A shell wrapper is followed
   one level. From the ELF header it takes class (32/64), machine (ARM/AArch64), endianness, the dynamic
   interpreter, and for ARM the hard-float flag (`armhf` vs `armel`). `uname -m` is never used.
2. **Which glibc.** From the `libc-X.Y.so` name behind `libc.so.6`, else the "release version" string inside
   `libc.so.6`, else `ldd --version`. musl is recognised and reported.
3. **Which variant.** `packaging/variants.json` (default `glibc2.28`, arches `aarch64`, `armhf`) lists variants; the
   one with the highest `min_glibc` not above the system glibc is chosen; unknown glibc falls back to the default.
   Package layout: `cores/<aarch64|armhf>/<variant>/{gpsp,gambatte}_pixeltether_libretro.{so,info}`,
   probes in `bin/<aarch64|armhf>/pt_probe`.
4. **Which directories.** `libretro_directory` / `libretro_info_path` of the *active* `retroarch.cfg` (process
   `-c`, launch-script `RA_CONF`, firmware default path). Firmware defaults are only the fallback. `:` (exe dir)
   and `~` follow RetroArch semantics. On an overlayfs cores dir (ROCKNIX/UnofficialOS/AmberELEC `/tmp/cores`,
   theoretical) the writable `upperdir` is used.
5. **Per-core ABI.** ROCKNIX and UnofficialOS `runemu.sh` force `retroarch32` for any core whose name matches
   `gpsp` (confirmed by source; `gpsp_pixeltether` matches). `CORE_ARCH_PREF` therefore selects the **armhf**
   RetroArch (and armhf gpSP build) for gpSP there when a 32-bit RetroArch is found, while Gambatte stays aarch64.
6. **Partition check (P0, fixed).** Install proceeds only if the PixelTether install dir, the effective RetroArch
   executable (per core) and the effective cores dir are on the same filesystem: realpath, `st_dev`, and the
   `/proc/self/mountinfo` entry (mount id, source, options, fs type) must agree, and none may be read-only (`ro`
   mount/super option, squashfs/erofs, `statvfs` flag). A symlink that leads to another partition, internal storage
   when the port is on the SD card, two different SD cards, and read-only mounts are all refused. Unreadable
   mountinfo fails closed. Nothing is remounted. On failure nothing is modified, the user sees exactly
   `msg.core_dir_not_found`, and the technical reason is in the JSON `detail` and in `conf/cores/cores.log`.
   Consequence worth knowing: a firmware whose RetroArch and cores sit on the internal rootfs while the port runs
   from the SD card is refused by design.
7. **Load probe.** `bin/<arch>/pt_probe` (source `src/probe/pt_probe.c`) must `dlopen` the installed core,
   see `retro_api_version() == 1` and a named `retro_get_system_info`. It runs after the files are placed and
   before success is reported or any default is set. Failure or a missing probe: `msg.core_load_failed`, full
   rollback. The probe proves only that the library loads and answers on the machine it runs on; it is not a
   game launch.
8. **Transaction.** Staged copy, SHA-256 check, rename; an undo journal (`conf/cores/txn.json`) is written before
   each step and replayed after a crash; manifest `conf/cores/manifest.json` records firmware, version, arch,
   variant, RetroArch, partition (st_dev, mount source, id), files + SHA-256, modified configs with original
   values, backups, versions and history. Foreign files and files changed after us are never overwritten
   (`msg.core_exists_foreign`). Saves, ROMs and BIOS are never touched.

## 2. Default-core adapters (set-default / restore)

All mechanisms below are config-level. The tool re-reads the written config and reports `verified_config`
(the frontend config now names our core for a test ROM path, per-game overrides respected and reported as
`shadowed_by`). `launch_verified` is always `false`: **a real launch cannot be verified here.**
A config outside the port partition returns `{"needs_authorization": path}`; the caller repeats the command
with `--authorize <path>`. Read-only config or no safe method: `msg.auto_default_unsupported` (select the core
manually in the frontend). `restore` reverts in reverse order, refuses with `msg.default_modified` if the user
changed what we wrote (`--force` is the explicit authorization), and keeps later unrelated user edits.

| Firmware | Mechanism implemented | Status |
|---|---|---|
| muOS | override script `/opt/muos/share/info/override/<ROM folder>.sh` generated from `lr-general.sh` (anchor-checked). Per-game `info/content/<dir>/<stem>.cfg` is respected (reported, never edited) | override dir and launcher: confirmed by source (older snapshot); `info/content/<dir>/core.cfg` + per-game cfg described in FIRMWARE-ABI.md for 2606.0 is **not written by us** and may supersede the override script: **unverified which wins on current builds**. ROM folder names: theoretical |
| ArkOS, dArkOS | ES-fcamod. `%CORE%` layout (real ArkOS commands): `es_settings.cfg` `<system>.emulator/.core` plus our core added to the system's `<cores>` list in `es_systems.cfg`. Fixed-`-L` layout: the `-L` argument is rewritten. RetroArch playlist `default_core_path` also updated (menu only). Per-game gamelist `<core>` respected | mechanism described in FIRMWARE-ABI.md (confirmed by source reading of the ES fork); exact file contents on real images: theoretical |
| Knulli | `batocera.conf` `<system>.emulator=libretro`, `<system>.core=<name>`; per-game `system["rom"].core` respected | key syntax: theoretical for custom cores; Knulli core dir is read-only squashfs, so install is refused unless a writable libretro_directory is configured |
| ROCKNIX, UnofficialOS | `system.cfg` same keys | `/storage/.config/system/configs/system.cfg` confirmed by source; whether a custom core name is accepted: theoretical. gpSP is armhf here |
| AmberELEC | `system.cfg` same keys (`distribution.conf` per FIRMWARE-ABI.md is a different, unverified path) | theoretical |
| unknown | none | `msg.auto_default_unsupported` |

## 3. Firmware matrix (detection and ABI)

| Firmware | Detect rule (firmware.py) | RetroArch | glibc (research) | Cores dir | Verified? |
|---|---|---|---|---|---|
| muOS | `/opt/muos/{script,share}` | 64-bit | 2.44, confirmed in the muOS 2612 image (RG34XX-SP) | `/opt/muos/share/core` | dir and launcher: confirmed by source and in the 2612 image |
| ArkOS | `/home/ark/.config` + `/etc/emulationstation`, not Debian | both `retroarch` and `retroarch32` | 2.30 (Ubuntu 19.10); PortMaster docs hint some images are newer | `~ark/.config/retroarch{,32}/cores` | confirmed by source (wiki/ES fork); detection rule: theoretical |
| dArkOS | same, os-release `ID=debian` | both | 2.41 (trixie) | same | confirmed by source (repo) |
| ROCKNIX | os-release name | 64-bit, `retroarch32` for `gpsp` | 2.40-2.44 | `/tmp/cores` overlay, upper `/storage/cores` (lower read-only) | confirmed by source (recipes); overlay handling here: theoretical |
| UnofficialOS | os-release name | 64-bit, `retroarch32` for `gpsp` | 2.38 | same overlay design | confirmed by source (recipes) |
| Knulli | os-release / batocera.version | 64-bit | 2.39-2.43 | `/usr/lib/libretro` (read-only) | confirmed by source (recipes) |
| AmberELEC | os-release | 64-bit | 2.36-2.38 | `/tmp/cores` overlay | partly confirmed; upper dir not read |

**muOS cores folder and reboots.** Stock 2612 keeps `/opt/muos/share/core` on the system's ext4 partition: cores stay. The
unofficial R36S/R35S port (2606.0, read-only image) mounts a tmpfs folder of links over it at every boot
(`/usr/libexec/muos-cores setup`, run by `/etc/init.d/S91muos-runtime`) and links the permanent folder
`<storage>/MUOS/port/core` into it. `cores.persistence()` follows symlinks, tmpfs/ramfs, RAM disks and an overlay's
upperdir. When the folder is in memory, cores go to that permanent folder only if the firmware's linker names it and a
boot script runs it (`cores.boot_core_dir()`); otherwise nothing is installed or assigned (`msg.core_dir_not_persistent`).

**muOS core definitions.** One JSON per system, `info/manifest/core/<Brand>/<System>.json`, before 2606 and again from 2612
on; a single `core.json` in 2606. Installing only adds our entry to `libretro`. Uninstalling removes only our entries, and
is refused (`msg.core_still_assigned`) while a `.cfg` under `info/content` still names the core: those files, the
`.gov`/`.con`/`.rac` profiles and `/opt/muos/device/config` are never written by PixelTether.

glibc baseline: core builds target glibc 2.28 (Debian buster), older than every glibc listed. This is a
build-time claim about symbol versions; nothing was run on these systems.

## 4. Frontend protection (protection.py, contract section 6)

`protection check|apply|restore` writes a reversible RetroArch **core override**
(`<config dir>/config/<library_name>/<library_name>.cfg`) for our two cores only; the global `retroarch.cfg` and
per-game files are never modified. Keys forced off during a link session: `rewind_enable`, `run_ahead_enabled`,
`preemptive_frames_enable`, `savestate_auto_save`, `savestate_auto_load`, `apply_cheats_after_load`,
`apply_cheats_after_toggle`. `apply` is all-or-nothing and idempotent; if a per-game override re-enables a key or
the override directory is read-only it refuses (`msg.protection_refused`, nothing written). `restore` is
byte-identical (original bytes and mode; created directories removed) and idempotent; if the user edited the
file during the session only our keys are reverted. State and backups live in `conf/protection/`; `restore` after a
crash repairs a half-applied state. That RetroArch honours these override files as described is documented RetroArch
behaviour but was **not tested against a real RetroArch**.

## 5. Packaging

- `packaging/build_package.py` (via `scripts/package_all.sh`) produces, in `dist/v0.8.2/`: `pixeltether.zip` (PortMaster),
  `PixelTether-v0.8.2-Universal.muxapp`, `SHA256SUMS`, `BUILD-NOTES.txt`, and in `dist/v0.8.2/release/` the three release
  assets (both apps, the Source zip; since v0.10.20 the cores only have their own releases). Reproducible (fixed mtimes, sorted entries).
- Layout per section 1. The default variant is taken from `build/<core>-<arm64|armhf>/`; other variants from
  `build/<core>-<arch>-<variant>/`. `bin/<arch>/pt_probe` is taken from `build/probe/<arch>/pt_probe` (or
  `build/probe-<arm64|armhf>/pt_probe`), executable bit set. A missing probe is only a build warning, but installs
  then fail closed.
- Full license texts are copied from `licenses/` (repository root) over the stubs when that directory exists;
  otherwise the GPL-2.0 file is a reference stub (a note is written to BUILD-NOTES.txt).
- The PortMaster launcher exports `PT_ESUDO` = PortMaster's `$ESUDO` and sets it empty when already root; neither
  launcher calls `sudo`. muOS runs as root: `PT_ESUDO=""`.
- Nothing is built or published by the packager; ROM/BIOS-like file names abort the build.

### Core versions, core releases and the component manifest (v0.8.2)

- Each core has its own version (`PT_CORE_VERSION` in `src/gpsp/libretro/pt_version.h`, `PT_GB_CORE_VERSION` in
  `src/gambatte/libgambatte/libretro/pt_directlink.h`), compiled into the `.so` as `PixelTether-core <id> X.Y.Z` and
  written as the `.info` `display_version`. The app package carries `cores/components.json`:
  `{"schema": 1, "kind": "app", "app": "0.8.2", "cores": {"<id>": {"version", "files": {"<arch>": {"so": {"sha256",
  "size"}, "info": {...}}}}}}`.
- `updates.json` (repository root, v0.10.20+): the newest app and the newest release of each core (`release` link, `date`,
  `assets` with `name`, `size`, `sha256`, and the core `manifest`). The app reads it from the main branch with one request;
  `tools/push_catalog.sh <tag>` writes and pushes it after each publish. Apps before v0.10.20 use the release list.
- Core releases: tag `<id>-vX.Y.Z`, pre-release, never *Latest*, two assets (`PixelTether-<id>-vX.Y.Z-core.zip`,
  `...-Source.zip`). The **core manifest** (`kind: core`: `core`, `version`, `min_app`, `asset`, `so`, `info`,
  `name`, `label`, `stock`, `capability`, `systems`, `playlists`, `es_ext`, `muos_folders`, per-arch `files`) is in
  the release notes as a ```` ```json pixeltether-components ```` block, with a copy as `components.json` inside the
  zip. Why the notes: the updater already downloads the release list to find updates, so the manifest costs no extra
  request and is known before anything is downloaded (sizes, `min_app`, capability can refuse an update without a
  download); the zip itself is then checked against the API's SHA-256 digest of the asset and every file inside
  against the manifest.
- Validation (`backend/corecatalog.py`): schema 1; ids `^[a-z0-9][a-z0-9_-]{0,23}$`; `so` / `info` must be exactly
  `<id>_pixeltether_libretro.so/.info`; asset name fixed; no `/`, `\` or `..` anywhere a file name goes; systems from
  an allowlist (unknown ones dropped and reported); at most 16 entries per list; file sizes up to 64 MiB; manifest up
  to 64 KiB; capability one of `link-serial`, `link-ir`, `rfu` (self-contained in the core; `netplay-lockstep` is
  known but needs a newer app). Nothing from a manifest is ever executed.
- Reserved ids, not shown to users until a core release exists: `nes`, `snes`, `neogeo`, `n64`. A new core lands in
  `<app>/cores/catalog/<id>.json` and its files in the default variant folder; `cores install` then installs and
  assigns it like gpSP and Gambatte. A catalog entry can never replace a built-in core.

## 6. Open items

- Everything labelled theoretical above; in particular muOS `core.cfg` vs override script precedence, ES file
  contents on real images, Batocera-family acceptance of custom core names.
- `msg.set_default_question`-style UI text and the `ask_default` / `default_mapping` reply fields are an interface
  convention between cores.py and the UI, not a contract key.
- Sources: the muOS
  internal scripts, ES-fcamod, ROCKNIX/UnofficialOS/Knulli/AmberELEC repositories, portmaster.games packaging docs.

## 9. "Replace system cores" mode (cores.py; fake trees, then field reports)

This mode **overrides the same-partition rule of section 1 on purpose**; the named-core install (section 1) stays the
fallback for every firmware or file this mode skips. Nothing below was run on a device.

- **Search** (`ptctl cores scan`, read-only): (1) `libretro_directory` of every `retroarch.cfg` found (also
  retroarch32), (2) known firmware core dirs, (3) a bounded `os.walk` per mounted partition (`-xdev` behaviour,
  pseudo filesystems and overlay lowerdirs skipped, dirs named roms/bios/saves/states/screenshots/music/videos/media
  skipped, any dir with more than 500 non-.so files skipped, ~20 s budget, progress in `conf/cores/scan-progress.json`,
  `truncated: true` when the budget ran out). File names are matched case-insensitively with `gpsp*.so` and
  `gambatte*.so` (so `gpsp_libretro.so.bak` never matches). Symlinks are only resolved to a realpath; one physical
  file (`st_dev`, `st_ino`) is handled once. Our package dir, `gpsp_pixeltether*`/`gambatte_pixeltether*` names and
  any file whose SHA-256 equals a shipped core or an `our_sha256` in the manifest are reported with `is_ours: true`.
- **Validation per hit**: ELF class/machine (via `retroarch.read_elf`), `pt_probe` load probe of the arch matching the
  hit, `library_name` must contain gpSP / Gambatte (else `not_a_gpsp_core` / `not_a_gambatte_core`), a package binary
  for that ELF arch must exist (ROCKNIX/UnofficialOS gpSP is armhf; otherwise `no_package_binary`), the file and its
  dir must be writable and the filesystem not read-only (mountinfo `ro`, squashfs, erofs, iso9660, cramfs). Never
  remounted. Reasons are reported as `skipped: read_only | no_permission | hardlinked | load_failed | no_probe | ...`.
- **Replace** (`ptctl cores replace [--core gpsp|gambatte] [--authorize <path>]`): a hit outside the port partition
  needs `--authorize <path>` per file (`needs_authorization`, as before). Originals are copied to
  `conf/core-backups/<sha256>.so` (deduplicated by hash, never overwritten, never a copy of our own core) and recorded
  in `conf/core-replace.json` (original path, realpath, st_dev, sha256, size, mode, uid/gid, mtime, firmware, arch,
  our sha256, time). Our core is written through a temp file in the same directory + fsync + rename keeping the
  original mode and owner. Any failure rolls back everything done in the run. `.info` files are left untouched.
- **Hard rule**: if every replaceable match already holds our core the run is refused with
  `msg.cores_already_installed` and nothing is written; in a mixed case only the originals are replaced and both
  groups are listed (`replaced`, `already_ours`). If a firmware update rewrote one of our files, reinstalling keeps the
  older backup and adds a new entry (the old one is marked `superseded`).
- **Restore** (`ptctl cores restore-originals [--path p] [--force|--discard]`, `ptctl cores replaced`): always available
  while the manifest has entries. The current file must still hold OUR sha256, otherwise the result lists
  `replaced_by_other` and the backup is kept until `--force` (restore anyway) or `--discard` (forget). After
  restoring, the sha256 must equal the original, then the backup and entry are dropped.
- **UI**: Install / Manage Cores has "Replace system cores" and "Restore original cores"; the latter is also in the
  Wi-Fi Direct menu. The confirmation lists every path.
- **Open risks**: firmwares that verify their image, files a running RetroArch has mapped, and firmware updates that
  restore stock files are untested on hardware. The probe only proves the library loads.
