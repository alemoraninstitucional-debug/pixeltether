#!/bin/bash
# t_determinism.sh <arch> <drc> <frames> <runs> [delay]
arch=$1; drc=$2; frames=$3; runs=$4; delay=${5:-1400}
B=~/gbl/v07/build
core=$B/gpsp-$arch/gpsp_libretro.so
rom=$B/tests/linktest_$delay.gba
cd $B/tests
out=$(mktemp)
for i in $(seq 1 $runs); do
  if [ "$arch" = arm64 ]; then
    PIXELTETHER_TWIN=local OPT_gpsp_drc=$drc OPT_gpsp_serial=mul_twin \
      qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} ./pt_harness_arm64 $core $rom $frames >> $out 2>&1
  else
    PIXELTETHER_TWIN=local OPT_gpsp_drc=$drc OPT_gpsp_serial=mul_twin \
      ./pt_harness_x86_64 $core $rom $frames >> $out 2>&1
  fi
  echo "rc=$?" >> $out
done
echo "== arch=$arch drc=$drc frames=$frames runs=$runs delay=$delay"
grep -c "rc=0" $out | sed 's/^/ok_runs=/'
grep -o "transfers=[0-9]* checked=[0-9]* bad=[0-9]*" $out | sort | uniq -c
grep -o "ewram_fnv=[0-9a-f]*" $out | sort | uniq -c
grep -o "fps=[0-9.]*" $out | head -3
grep -iE "fault|abort|error|entry" $out | head -5
rm -f $out
