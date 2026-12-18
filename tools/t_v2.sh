#!/bin/bash
# unlink-on-use protection + frontend-action scenarios + full security battery + 100 cycles
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec
python3 $V/tools/patch_protect_unlink.py || exit 1
python3 $V/tools/patch_duo_state.py || exit 1
bash $V/tools/t_syntax.sh
bash $V/tools/t_sec.sh                      # rebuilds 3 arches + harnesses, full battery
cd $B/tests
run() { local name=$1; shift; local out; out=$(env PIXELTETHER_DEBUG=1 "$@" 2>&1); local rc=$?
  echo "$out" > $L/$name.log; echo "$name exit=$rc $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ')"; }
X="./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so"
for sc in savestate loadstate cheat reset; do
  run x86_$sc SCENARIO=$sc FRAMES=600 DRC=disabled timeout 300 $X
done
run armhf_savestate PROC=1 SCENARIO=savestate FRAMES=300 DRC=enabled timeout 900 qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so
run armhf_reconnect4 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled timeout 900 qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so
run x86_cycles100 PROC=1 CYCLES=100 SCENARIO=cycles FRAMES=300 DRC=disabled timeout 3600 $X
run x86_cycles100_park PIXELTETHER_PARK=1 PROC=1 CYCLES=100 SCENARIO=cycles FRAMES=300 DRC=disabled timeout 3600 $X
