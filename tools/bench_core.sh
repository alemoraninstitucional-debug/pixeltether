#!/bin/bash
# Relative cost of the link modes (NOT device numbers): unpaced frames/s and
# CPU seconds per 1000 emulated frames, solo vs two local GBAs vs replica.
B=~/gbl/v07/build
L=~/gbl/v07/logs/bench-core.log
cd $B/tests
F=${FRAMES:-3000}
measure() { # label arch cmd...
  local label=$1 arch=$2; shift 2
  local t0=$(date +%s.%N)
  local out=$( { /usr/bin/time -f "TIME user=%U sys=%S" "$@" ; } 2>&1 )
  local t1=$(date +%s.%N)
  local cpu=$(echo "$out" | grep -o 'TIME user=[0-9.]* sys=[0-9.]*' | awk -F'[= ]' '{print $3+$5}')
  local fps=$(echo "$out" | grep -o 'fps=[0-9.]*' | head -1 | cut -d= -f2)
  local tr=$(echo "$out" | grep -o 'transfers=[0-9]*' | head -1 | cut -d= -f2)
  printf "%-34s %-7s wall=%6.2fs cpu=%6.2fs fps=%s transfers=%s\n" "$label" "$arch" "$(echo "$t1 - $t0" | bc)" "$cpu" "${fps:--}" "${tr:--}"
}
{
echo "# bench $(date -Iseconds) frames=$F (unpaced; host $(nproc) CPUs; relative only)"
for arch in x86_64 arm64; do
  pre=""; [ $arch = arm64 ] && pre="qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu}"
  core=$B/gpsp-$arch/gpsp_libretro.so
  for drc in disabled enabled; do
    [ $arch = x86_64 ] && [ $drc = enabled ] && continue
    measure "solo (auto cable) drc=$drc" $arch env OPT_gpsp_drc=$drc OPT_gpsp_serial=auto $pre ./pt_harness_$arch $core linktest_40.gba $F
    measure "twin local drc=$drc" $arch env PIXELTETHER_TWIN=local OPT_gpsp_drc=$drc OPT_gpsp_serial=mul_twin $pre ./pt_harness_$arch $core linktest_40.gba $F
  done
done
echo "# replica duo (2 consoles x 2 GBAs in one process), FRAMES=$F"
for arch in x86_64 arm64; do
  pre=""; [ $arch = arm64 ] && pre="qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu}"
  drc=disabled; [ $arch = arm64 ] && drc=enabled
  measure "duo replica drc=$drc" $arch env SCENARIO=run FRAMES=$F DRC=$drc $pre ./pt_duo_$arch $B/gpsp-$arch/gpsp_libretro.so
done
} | tee $L
