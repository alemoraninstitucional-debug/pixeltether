#!/bin/bash
cd ~/gbl/v07/build/tests
for opts in "-B 0x1000000000" "-B 0x1000000000 -R 0x800000000" "-R 0x4000000000"; do
  echo "== qemu $opts"
  PIXELTETHER_DEBUG=1 SCENARIO=run FRAMES=120 DRC=enabled timeout 300 \
    qemu-aarch64 $opts -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} ./pt_duo_arm64 ../gpsp-arm64/gpsp_libretro.so 2>&1 \
    | grep -E 'no block|install failed|RESULT|Unable|error' | head -5
done
