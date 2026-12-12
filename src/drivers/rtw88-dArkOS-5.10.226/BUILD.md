# rtw88 for dArkOS RK3566 (kernel 5.10.226): source and build recipe

These are the sources of the Wi-Fi driver packages in `drivers/darkos-rk3566-5.10.226-*` (one per Realtek chip,
SDIO and USB), which PixelTether downloads on request and loads in memory only while the user is in Wi-Fi (see
`backend/wifi_driver.py` and `docs/LINK-CABLE-FINDINGS.md`).

- Upstream: https://github.com/lwfinger/rtw88 at commit f1dd7c3a5b87478ab23c3dbb1f8f0d6b82f3f71c (2026-10-24),
  licence GPL-2.0 OR BSD-3-Clause (SPDX headers in every file). Only the files needed for the RTL8821CS over SDIO
  are kept here; `Makefile` only adds `-include compat.h` and one define for rtw8703b.c.
- `compat.h` (PixelTether): the newer kernel APIs rtw88 uses (scoped guards, the 5.16 `device_get_mac_address`,
  `FIELD_PREP_CONST`) rebuilt from 5.10 primitives; force-included by `Kbuild`.
- Kernel: https://github.com/christianhaitian/kernel_5_10_226 (dArkOS' kernel), defconfig
  `rk3566_optimized_linux_defconfig` (CONFIG_MODVERSIONS is off, CFG80211/MAC80211 are built in).

Build (Ubuntu 24.04, cross compiler `aarch64-linux-gnu-gcc` 13, packages flex bison bc libssl-dev libelf-dev):

    git clone --depth=1 https://github.com/christianhaitian/kernel_5_10_226.git kernel
    cd kernel
    make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- rk3566_optimized_linux_defconfig
    scripts/config --disable RTL8821CS && make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- olddefconfig
    make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- modules_prepare
    cd ..
    make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -C kernel Image modules     # Module.symvers for the check
    make -C kernel M=$PWD/rtw88-dArkOS-5.10.226 ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- KCFLAGS=-Wno-error modules
    python3 tools/build_rtw88_packages.py rtw88-dArkOS-5.10.226 <linux-firmware/rtw88> drivers \
         darkos-rk3566-5.10.226 5.10.226 "5.10.226 SMP mod_unload aarch64" darkos rk3566 --skip 8821cs
    python3 tools/make_wifi_catalog.py

The `rtl8821cs` package (the one tested on an RG353V) was built earlier from a subset of the same sources with
`Kbuild.rtl8821cs` and `compat-rtl8821cs.h` (rename them to `Kbuild` / `compat.h`, same kernel, `KBUILD_MODPOST_WARN=1`)
and is kept byte for byte.

The resulting modules have vermagic `5.10.226 SMP mod_unload aarch64`. Their SHA-256 values are pinned in
`backend/wifi_driver.py`; the app refuses any file that does not match.

Firmware: every `*.firmware` file in a package is the linux-firmware file `rtw88/<same name>.bin`, unchanged
(git.kernel.org; redistributable, WHENCE lists them under `LicenseRef-LICENCE.rtlwifi-firmware.txt`). It is shipped
under that name and copied by the app to `/tmp/pixeltether-wifi-fw/rtw88/<name>.bin` when the driver is loaded.
