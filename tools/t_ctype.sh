#!/bin/bash
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec
python3 $V/tools/patch_ctype.py || exit 1
python3 $V/tools/patch_duo_cycles.py || exit 1
for a in x86_64 arm64 armhf; do bash $V/tools/build_gpsp.sh $a 2>&1 | tail -1; done
bash $V/tools/build_tests.sh > $L/build_tests3.log 2>&1; echo "build_tests exit=$?"
cd $B/tests
run() { local name=$1; shift; local out; out=$(env PIXELTETHER_DEBUG=1 "$@" 2>&1); local rc=$?
  echo "$out" > $L/$name.log; echo "$name exit=$rc $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ')"; }
run armhf_reconnect3 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled timeout 900 qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so
run x86_cycles10 PROC=1 CYCLES=10 SCENARIO=cycles FRAMES=300 DRC=disabled timeout 600 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so
