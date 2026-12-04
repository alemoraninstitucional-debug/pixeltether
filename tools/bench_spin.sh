#!/bin/bash
# Spin budget vs CPU (paced 59.73 fps) and throughput (unpaced), two local
# GBAs, x86_64 host interpreter + ARM64 QEMU DRC (relative only).
B=~/gbl/v07/build
L=~/gbl/v07/logs/bench-spin.log
cd $B/tests
INC=~/gbl/v07/src/gpsp/libretro/libretro-common/include
gcc -O2 -Wall -I$INC -include unistd.h -o pt_harness_x86_64 ~/gbl/v07/tests/pt_harness.c -ldl || exit 1
aarch64-linux-gnu-gcc -O2 -Wall -I$INC -include unistd.h -o pt_harness_arm64 ~/gbl/v07/tests/pt_harness.c -ldl || exit 1
cpu_of() { # prints "cpu wall fps transfers"
  local out=$( { /usr/bin/time -f "TIME %U %S %e" "$@" ; } 2>&1 )
  local t=$(echo "$out" | grep '^TIME' | tail -1); set -- $t
  echo "$(echo "$2 + $3" | bc) $4 $(echo "$out" | grep -o 'fps=[0-9.]*' | head -1) $(echo "$out" | grep -o 'transfers=[0-9]*' | head -1)"
}
{
echo "# spin bench $(date -Iseconds)"
for us in 1 5 20 100; do
  r=$(cpu_of env PACE=1 PIXELTETHER_SPIN_US=$us PIXELTETHER_TWIN=local OPT_gpsp_drc=disabled OPT_gpsp_serial=mul_twin ./pt_harness_x86_64 $B/gpsp-x86_64/gpsp_libretro.so linktest_40.gba 600)
  echo "x86_64 paced 600f spin=${us}us -> cpu/wall/fps/transfers: $r"
  r=$(cpu_of env PIXELTETHER_SPIN_US=$us PIXELTETHER_TWIN=local OPT_gpsp_drc=disabled OPT_gpsp_serial=mul_twin ./pt_harness_x86_64 $B/gpsp-x86_64/gpsp_libretro.so linktest_40.gba 3000)
  echo "x86_64 unpaced 3000f spin=${us}us -> cpu/wall/fps/transfers: $r"
  r=$(cpu_of env PIXELTETHER_SPIN_US=$us PIXELTETHER_TWIN=local OPT_gpsp_drc=enabled OPT_gpsp_serial=mul_twin qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} ./pt_harness_arm64 $B/gpsp-arm64/gpsp_libretro.so linktest_40.gba 3000)
  echo "arm64-qemu unpaced 3000f drc spin=${us}us -> cpu/wall/fps/transfers: $r"
done
r=$(cpu_of env PACE=1 OPT_gpsp_drc=disabled OPT_gpsp_serial=auto ./pt_harness_x86_64 $B/gpsp-x86_64/gpsp_libretro.so linktest_40.gba 600)
echo "x86_64 paced 600f SOLO reference -> cpu/wall/fps/transfers: $r"
} | tee $L
