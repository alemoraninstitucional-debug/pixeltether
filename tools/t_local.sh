#!/bin/bash
# t_local.sh <arch> <drc enabled|disabled> <frames> [delay] [cycles]
arch=$1; drc=$2; frames=$3; delay=${4:-1400}; cyc=${5:-1}
B=~/gbl/v07/build
core=$B/gpsp-$arch/gpsp_libretro.so
rom=$B/tests/linktest_$delay.gba
run() {
  if [ "$arch" = arm64 ]; then
    qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} $B/tests/pt_harness_arm64 "$@"
  else
    $B/tests/pt_harness_x86_64 "$@"
  fi
}
cd $B/tests
echo "--- single (no twin) drc=$drc"
OPT_gpsp_drc=$drc OPT_gpsp_serial=auto CYCLES=1 run $core $rom 60
echo "--- twin local drc=$drc frames=$frames delay=$delay"
PIXELTETHER_TWIN=local OPT_gpsp_drc=$drc OPT_gpsp_serial=mul_twin CYCLES=$cyc run $core $rom $frames
echo "exit=$?"
