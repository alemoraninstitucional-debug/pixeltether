#!/bin/bash
# usage: t_duo_all.sh <x86_64|arm64|armhf> <drc> [scenarios...]
arch=${1:-x86_64}; drc=${2:-disabled}; shift 2
sc=${*:-run menu reconnect nopeer}
B=~/gbl/v07/build
T=~/gbl/v07/tmp/duo/$arch-$drc
mkdir -p $T
cd $B/tests
core=$B/gpsp-$arch/gpsp_libretro.so
pre=""
[ $arch = x86_64 ] || export PROC=1     # one process per console: the recompiler faults under qemu with two in one
[ $arch = arm64 ] && pre="qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu}"
[ $arch = armhf ] && pre="qemu-arm -L ${QEMU_SYSROOT_ARMHF:-/opt/pt-buster/usr/arm-linux-gnueabihf}"
for s in $sc; do
  echo "== $arch drc=$drc scenario=$s"
  rm -rf $T/trace; mkdir -p $T/trace
  PIXELTETHER_TRACE_DIR=$T/trace SCENARIO=$s FRAMES=${FRAMES:-1200} DRC=$drc ROM_A=${ROM_A:-a/linkkeys_a.gba} ROM_B=${ROM_B:-b/linkkeys_b.gba} \
    timeout 900 $pre ./pt_duo_$arch $core > $T/duo_$s.log 2>&1
  rc=$?
  grep -v 'Searching' $T/duo_$s.log | tail -n 20
  echo "engines: $(grep -h ATTACH $T/trace/*.log 2>/dev/null | grep -o 'dynarec=[01]' | sort | uniq -c | tr -s ' ' | tr '\n' ' ')"
  echo "exit=$rc"
done
