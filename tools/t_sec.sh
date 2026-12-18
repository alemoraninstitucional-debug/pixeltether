#!/bin/bash
# v0.7 gpSP: build 3 arches + harnesses, then security / buffer / protection / reconnect scenarios.
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec; mkdir -p $L
for a in x86_64 arm64 armhf; do bash $V/tools/build_gpsp.sh $a 2>&1 | tail -1; done
bash $V/tools/build_tests.sh > $L/build_tests.log 2>&1; echo "build_tests exit=$?"
cd $B/tests
run() { # name env... -- runner
  local name=$1; shift
  local out; out=$(env PIXELTETHER_DEBUG=1 "$@" 2>&1); local rc=$?
  echo "$out" > $L/$name.log
  echo "$name exit=$rc $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ') $(echo "$out" | grep -oE 'input buffer [0-9]+ frames|auto buffer: rtt [0-9]+ us' | sort -u | tr '\n' ' ') bad=$(grep -c 'rejected frame' $L/$name.log)"
}
X="./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so"
run x86_run        SCENARIO=run FRAMES=900 DRC=disabled timeout 300 $X
run x86_fuzz       SCENARIO=fuzz FRAMES=1800 DRC=disabled timeout 300 $X
run x86_wrongkey   SCENARIO=wrongkey DRC=disabled timeout 120 $X
run x86_buf0       BUF=0 SCENARIO=run FRAMES=600 DRC=disabled timeout 300 $X
run x86_buf3       BUF=3 SCENARIO=run FRAMES=600 DRC=disabled timeout 300 $X
run x86_bufauto    BUF=auto SCENARIO=run FRAMES=600 DRC=disabled timeout 300 $X
run x86_reconnect  SCENARIO=reconnect FRAMES=600 DRC=disabled timeout 300 $X
run x86_reconnect_p PROC=1 SCENARIO=reconnect FRAMES=600 DRC=disabled timeout 300 $X
run x86_nokey      PIXELTETHER_SESSION_KEY=zz SCENARIO=nopeer DRC=disabled timeout 60 $X
Q64="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so"
QHF="qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so"
run arm64_reconnect PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled ROM_A=a/linkkeys_a.gba ROM_B=b/linkkeys_b.gba timeout 900 $Q64
run arm64_fuzz      PROC=1 SCENARIO=fuzz FRAMES=900 DRC=enabled timeout 900 $Q64
run armhf_reconnect PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled timeout 900 $QHF
