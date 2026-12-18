#!/bin/bash
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec; mkdir -p $L
python3 $V/tools/patch_park_jit.py || exit 1
python3 $V/tools/patch_sessionperm.py || exit 1
for a in x86_64 arm64 armhf; do bash $V/tools/build_gpsp.sh $a 2>&1 | tail -1; done
bash $V/tools/build_tests.sh > $L/build_tests2.log 2>&1; echo "build_tests exit=$?"
cd $B/tests
run() { local name=$1; shift; local out; out=$(env PIXELTETHER_DEBUG=1 "$@" 2>&1); local rc=$?
  echo "$out" > $L/$name.log
  echo "$name exit=$rc $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ') $(echo "$out" | grep -o 'parked, [0-9]* KiB[^,]*, [0-9]* KiB data' | head -1)"; }
run armhf_reconnect2 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled timeout 900 qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so
run arm64_reconnect2 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled timeout 900 qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so
run x86_reconnect_park PIXELTETHER_PARK=1 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=disabled timeout 300 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so
run x86_reconnect_nopark PIXELTETHER_PARK=0 SCENARIO=reconnect FRAMES=600 DRC=disabled timeout 300 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so
run x86_wrongkey2 SCENARIO=wrongkey DRC=disabled timeout 120 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so
