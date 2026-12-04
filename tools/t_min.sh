#!/bin/bash
# Minimal isolation: single GBA, then twin local, arm64 buster core under QEMU.
B=~/gbl/v07/build
cd $B/tests
Q="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu"
echo "== solo interp"; OPT_gpsp_drc=disabled OPT_gpsp_serial=auto $Q ./pt_harness_arm64 $B/gpsp-arm64/gpsp_libretro.so linktest_40.gba 120; echo "exit=$?"
echo "== solo drc"; OPT_gpsp_drc=enabled OPT_gpsp_serial=auto $Q ./pt_harness_arm64 $B/gpsp-arm64/gpsp_libretro.so linktest_40.gba 120; echo "exit=$?"
echo "== twin local drc"; PIXELTETHER_TWIN=local OPT_gpsp_drc=enabled OPT_gpsp_serial=mul_twin $Q ./pt_harness_arm64 $B/gpsp-arm64/gpsp_libretro.so linktest_40.gba 120; echo "exit=$?"
echo "== host-glibc harness + buster core"
QH="qemu-aarch64 -L /usr/aarch64-linux-gnu"
aarch64-linux-gnu-gcc -O2 -I ~/gbl/v07/src/gpsp/libretro/libretro-common/include -o /root/gbl/v07/tmp/h64 ~/gbl/v07/tests/pt_harness.c -ldl
OPT_gpsp_drc=enabled OPT_gpsp_serial=auto $QH /root/gbl/v07/tmp/h64 $B/gpsp-arm64/gpsp_libretro.so linktest_40.gba 120; echo "exit=$?"
