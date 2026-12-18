#!/bin/bash
B=~/gbl/v07/build
INC=~/gbl/v07/src/gpsp/libretro/libretro-common/include
aarch64-linux-gnu-gcc -O2 -Wall -I$INC -o $B/tests/pt_restore_arm64 ~/gbl/v07/tests/pt_restore.c -ldl || exit 1
gcc -O2 -Wall -I$INC -o $B/tests/pt_restore_x86_64 ~/gbl/v07/tests/pt_restore.c -ldl || exit 1
cd $B/tests
Q="qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu}"
for rom in a/linkkeys_a.gba linktest_40.gba; do
  for d in enabled disabled; do
    echo "-- arm64 $rom drc=$d, B with audio/video off"
    AVOFF_B=1 DRC=$d DUMP=1 $Q ./pt_restore_arm64 $B/gpsp-arm64/gpsp_libretro.so $rom
  done
done
[ -f ra.bin ] && python3 ~/gbl/v07/tools/bsondiff.py ra.bin rb.bin | head -20
