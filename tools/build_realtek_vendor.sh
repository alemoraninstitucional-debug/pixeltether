#!/bin/bash
# Build Realtek's vendor USB Wi-Fi drivers (morrownr's maintained trees) for an old kernel where rtw88 cannot run
# (Linux 4.4 / 4.19 on RK3326 / RK3566 firmwares), tuned for low latency:
#   * CONFIG_POWER_SAVING=n  -> the driver starts in active mode (no LPS / IPS power saving)
#   * rtw_usb_rxagg_mode = 0 -> no USB RX aggregation (frames are delivered as they arrive, not in bursts)
# Usage: build_realtek_vendor.sh KERNEL_TREE OUT_DIR
#   KERNEL_TREE: prepared kernel (make <defconfig> modules_prepare; full build for Module.symvers)
# Sources: https://github.com/morrownr/{8821cu-20210916,88x2bu-20210702,8812au-20210820,8814au} (GPL-2.0)
set -eu
K=$1; OUT=$2
REL=$(cat "$K/include/config/kernel.release")
mkdir -p "$OUT"
for d in 8821cu-20210916 88x2bu-20210702 8812au-20210820 8814au; do
  src="$OUT/src-$d"
  [ -d "$src" ] || git clone -q --depth=1 "https://github.com/morrownr/$d.git" "$src"
  b="$OUT/build-$d"; rm -rf "$b"; cp -r "$src" "$b"
  sed -i 's/^int rtw_usb_rxagg_mode = [0-9];/int rtw_usb_rxagg_mode = 0;/' "$b/os_dep/linux/os_intfs.c"
  grep -q '^int rtw_usb_rxagg_mode = 0;' "$b/os_dep/linux/os_intfs.c"
  # CC without the Rockchip gcc-wrapper.py (it turns compiler warnings of newer GCCs into errors)
  make -C "$b" -j"$(nproc)" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- CC=aarch64-linux-gnu-gcc \
       KSRC="$K" KVER="$REL" CONFIG_POWER_SAVING=n > "$b/build.log" 2>&1
  ls "$b"/*.ko
done
