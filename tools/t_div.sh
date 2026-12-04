#!/bin/bash
# Repeat the ARM64 DRC duo run until a divergence, keeping state dumps.
B=~/gbl/v07/build
cd $B/tests
for i in $(seq 1 ${N:-8}); do
  D=/tmp/ptdump; rm -rf $D; mkdir -p $D
  PIXELTETHER_DUMP_DIR=$D SCENARIO=run FRAMES=300 DRC=${DRC:-enabled} timeout 600 \
    qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so > /tmp/div.log 2>&1
  rc=$?
  echo "run $i rc=$rc $(grep -o 'reason=[^|]*' /tmp/div.log | sort -u | tr '\n' ' ')"
  if [ $rc != 0 ]; then
    ls $D
    for f in $D/vis_s*_f60.bin; do
      s=$(basename $f | sed 's/vis_\(s[01]\)_.*/\1/')
      echo "== vis vs hid side $s frame 60"
      cmp $f $D/hid_${s}_f60.bin && echo identical || python3 ~/gbl/v07/tools/bsondiff.py $f $D/hid_${s}_f60.bin | head -30
    done
    break
  fi
done
