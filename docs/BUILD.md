# Building and testing PixelTether v0.8

## Host requirements
- Linux x86_64 (developed on Ubuntu 24.04 under WSL2), run as **root** (the chroot and bind mounts need it).
- Packages: `build-essential gcc-aarch64-linux-gnu g++-aarch64-linux-gnu gcc-arm-linux-gnueabihf
  g++-arm-linux-gnueabihf binutils-arm-none-eabi qemu-user debootstrap debian-archive-keyring
  python3 zip unzip gdb-multiarch` (gdb only for debugging).
- The helper scripts in `tools/` expect the tree at `/root/gbl/v07` (`~/gbl/v07` as root).
  Clone or copy it there, or adjust `V=` at the top of the scripts.

## 1. Old-glibc toolchain (once)
```
bash scripts/setup_buster_toolchain.sh
```
Creates `/opt/pt-buster`: Debian 10 (glibc 2.28, GCC 8.3) with arm64/armhf cross compilers.
Release ARM cores are built there so they load on firmwares with glibc ≥ 2.28 (arm64 cores
actually need only GLIBC_2.27). The same root is the QEMU sysroot for ARM tests.

## 2. Build everything
```
bash scripts/build_all.sh
```
| Output | Built with |
|---|---|
| `build/gpsp-{x86_64,arm64,armhf}/gpsp_libretro.so` | host gcc (x86_64), buster chroot (ARM) — `tools/build_gpsp.sh` |
| `build/gambatte-x86_64/`, `build/gambatte-{arm64,armhf}-buster/` | `tools/build_gambatte.sh` (`TOOLCHAIN=buster` for ARM) |
| `build/probe/{aarch64,armhf}/pt_probe` | buster chroot; the installer's load probe |
| `build/tests/` | test ROMs (assembled from `tests/roms/*.s`) and test frontends `pt_duo_*` |

The script prints the sha256 prefix and the highest GLIBC version each binary needs.

## 3. Tests
```
bash scripts/test_all.sh          # everything (the gpSP battery takes a long time under QEMU)
bash scripts/test_all.sh quick    # without the gpSP battery
```
- App backend and UI: Python `unittest`, SDL dummy video driver, fake firmware trees and fake network tools.
- Gambatte: `tools/t_gambatte_all.sh buster` (x86_64, arm64, armhf, arm64-buster, armhf-buster).
- gpSP: `tools/t_sec.sh` — run, wire fuzzing, wrong key, buffer 0/3/auto, reconnect, Cable Link
  protection scenarios, 100 link/unlink cycles; ARM under `qemu-aarch64`/`qemu-arm` with the buster sysroot.
- gpSP between two different consoles: `tools/t_asym.sh [x86_64|arm64]` (one factor differs at a time: save
  memory, BIOS, options, sound rate, RTC...), `tools/t_divdump.sh [x86_64|arm64]` (core log next to the ROM,
  first-divergence dump, `tools/pt_divdiff.py`, read-only ROM folder) and `SCENARIO=l2` of `pt_duo` (R2 link toggle; L2 fast-forwards while held when unlinked and is blocked during wait/link — up to gpSP/Gambatte 1.1.x, L2 was the link toggle and R2 reached the frontend unchanged).
- Gambatte R2 / identity: `tools/t_gambatte.sh` scenarios `l2` and `sameid`; mixed versions against the released
  v0.8.0 cores: `tools/t_mixver.sh` (gpSP) and `tools/t_mixver_gambatte.sh [x86_64|arm64]`.
- README pictures: `python3 tools/render_gifs.py --verify` (Pixelthe logo and GIFs in `assets/`, each < 300 KB);
  app previews: `src/app/pixeltether/tools/render_previews.py`.
- ARM memory, guest-only: `tools/t_arm_guestmem.sh` (see BENCHMARK-MEMORY.md).
Logs go to `logs/`.

## 4. Packages
```
bash scripts/package_all.sh
```
Writes `dist/v0.8.2/`: `pixeltether.zip` (PortMaster), `PixelTether-v0.8.2-Universal.muxapp` (muOS) and `SHA256SUMS`;
`dist/v0.8.2/release/` holds the five release assets: `pixeltether.zip`, `PixelTether-v0.8.2.muxapp`,
`PixelTether-v0.8.2-gpSP-core.zip`, `PixelTether-v0.8.2-Gambatte-core.zip` and `PixelTether-v0.8.2-Source.zip`. Every
archive is re-extracted and checked for forbidden content (games, BIOS,
`session.json`). The packager refuses a core that needs a newer glibc than its variant (`packaging/variants.json`).

## 5. Patched cores as patches
`src/gpsp` and `src/gambatte` are git repositories whose first commit is the upstream snapshot.
`git format-patch <upstream-commit>..HEAD` regenerates the PixelTether patch series (also stored in `patches/`).
Note: the v0.8, v0.8.1 and v0.8.2 changes are not committed in those repositories yet, so `patches/` stops at v0.7;
the full sources are in `src/`.
