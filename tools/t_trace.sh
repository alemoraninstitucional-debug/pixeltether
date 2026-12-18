#!/bin/bash
B=~/gbl/v07/build
T=~/gbl/v07/tmp/pttrace
cd $B/tests
for i in $(seq 1 ${N:-6}); do
  rm -rf $T; mkdir -p $T
  PIXELTETHER_TRACE_DIR=$T SCENARIO=run FRAMES=200 DRC=${DRC:-enabled} timeout 600 \
    qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so > $T/../tr.log 2>&1
  rc=$?
  echo "run $i rc=$rc"
  [ $rc != 0 ] && break
done
for s in 0 1; do
  set -- $T/side${s}_*.log
  echo "== side $s: $(basename $1) vs $(basename $2)"
  diff <(head -4000 $1) <(head -4000 $2) | head -${L:-16}
done
