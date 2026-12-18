#!/bin/bash
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec
python3 $V/tools/patch_duo_stuck.py || exit 1
bash $V/tools/build_tests.sh > $L/build_tests5.log 2>&1; echo "build_tests exit=$?"
cd $B/tests
for i in 1 2 3; do
  out=$(PIXELTETHER_DEBUG=1 PROC=1 CYCLES=100 SCENARIO=cycles FRAMES=300 DRC=enabled timeout 3600 qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so 2>&1)
  echo "$out" > $L/arm64_cycles_run$i.log
  echo "run $i: $(echo "$out" | grep -E '^RESULT cycles|no reconnect|frames advancing' | tr '\n' ' ')"
done
