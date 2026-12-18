#!/bin/bash
B=~/gbl/v07/build
cd $B/tests
Q="qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu}"
for w in 600 20000 70000; do
  for ser in auto mul_generic; do
    echo "-- warm=$w serial=$ser drc=enabled"
    WARM=$w SERIAL=$ser AVOFF_B=1 DRC=enabled FRAMES=300 DUMP=1 $Q ./pt_restore_arm64 $B/gpsp-arm64/gpsp_libretro.so a/linkkeys_a.gba
  done
done
[ -f ra.bin ] && python3 ~/gbl/v07/tools/bsondiff.py ra.bin rb.bin | head -20
