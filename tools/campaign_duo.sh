#!/bin/bash
# Two consoles / four GBAs campaign on ARM64 (QEMU), recompiler on all GBAs.
# Results go to logs/duo-campaign-arm64.log
B=~/gbl/v07/build
L=~/gbl/v07/logs/duo-campaign-arm64.log
mkdir -p ~/gbl/v07/logs
cd $B/tests
core=$B/gpsp-arm64/gpsp_libretro.so
Q="qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu}"
{
echo "# duo campaign $(date -Iseconds) core sha256=$(sha256sum $core | cut -c1-16)"
run() { # name scenario frames drc roms...
  local name=$1 sc=$2 fr=$3 drc=$4 ra=$5 rb=$6
  local out=$(SCENARIO=$sc FRAMES=$fr DRC=$drc ROM_A=$ra ROM_B=$rb timeout 1800 $Q ./pt_duo_arm64 $core 2>&1)
  local rc=$?
  echo "$name rc=$rc $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ') $(echo "$out" | grep -o 'hashes=[0-9]*' | tail -2 | tr '\n' ' ')$(echo "$out" | grep -o 'reason=[a-z][^|]*' | sort -u | tr '\n' ' ')"
}
for i in $(seq 1 10); do run "long-diffrom-$i" run 3600 enabled a/linkkeys_a.gba b/linkkeys_b.gba; done
for i in $(seq 1 5);  do run "long-samerom-$i" run 3600 enabled a/linkkeys_same.gba b/linkkeys_same.gba; done
for i in $(seq 1 5);  do run "menu-$i" menu 600 enabled a/linkkeys_a.gba b/linkkeys_b.gba; done
for i in $(seq 1 5);  do run "reconnect-$i" reconnect 600 enabled a/linkkeys_a.gba b/linkkeys_b.gba; done
for i in $(seq 1 3);  do run "interp-$i" run 1800 disabled a/linkkeys_a.gba b/linkkeys_b.gba; done
echo "# done $(date -Iseconds)"
} > $L 2>&1
