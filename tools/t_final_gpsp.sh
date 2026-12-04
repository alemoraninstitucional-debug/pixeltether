#!/bin/bash
# Final gpSP validation: 3 arches, security battery, frontend actions, 100-cycle memory campaign.
# ARM cycles use MEM=guest: guest-only memory (qemu-user VmRSS includes QEMU itself, see BENCHMARK-MEMORY.md).
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec
bash $V/tools/t_sec.sh
cd $B/tests
run() { local name=$1; shift; local out; out=$(env PIXELTETHER_DEBUG=1 "$@" 2>&1); local rc=$?
  echo "$out" > $L/$name.log; echo "$name exit=$rc $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ')"; }
X="./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so"
Q64="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so"
QHF="qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so"
for sc in savestate loadstate cheat reset; do run x86_$sc SCENARIO=$sc FRAMES=600 DRC=disabled timeout 300 $X; done
run arm64_loadstate PROC=1 SCENARIO=loadstate FRAMES=300 DRC=enabled timeout 900 $Q64
run armhf_reset PROC=1 SCENARIO=reset FRAMES=300 DRC=enabled timeout 900 $QHF
run x86_cycles100 PROC=1 CYCLES=100 SCENARIO=cycles FRAMES=300 DRC=disabled timeout 3600 $X
run x86_cycles100_drc PROC=1 CYCLES=100 SCENARIO=cycles FRAMES=300 DRC=enabled timeout 3600 $X
run arm64_cycles100 MEM=guest PROC=1 CYCLES=100 SCENARIO=cycles FRAMES=300 DRC=enabled timeout 14400 $Q64
run armhf_cycles100 MEM=guest PROC=1 CYCLES=100 SCENARIO=cycles FRAMES=300 DRC=enabled timeout 14400 $QHF
echo FINISHED
