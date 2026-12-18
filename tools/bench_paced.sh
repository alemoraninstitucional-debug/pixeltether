#!/bin/bash
# Paced (59.73 fps) CPU use: solo vs two local GBAs. x86_64 host, interpreter.
# Shows whether the hidden GBA's thread sleeps while the frontend idles.
B=~/gbl/v07/build
L=~/gbl/v07/logs/bench-paced.log
cd $B/tests
INC=~/gbl/v07/src/gpsp/libretro/libretro-common/include
gcc -O2 -Wall -I$INC -o pt_harness_x86_64 ~/gbl/v07/tests/pt_harness.c -ldl || exit 1
F=${FRAMES:-600}
core=$B/gpsp-x86_64/gpsp_libretro.so
run() {
  local label=$1; shift
  local out=$( { /usr/bin/time -f "TIME %U %S %e" env PACE=1 "$@" ./pt_harness_x86_64 $core linktest_40.gba $F ; } 2>&1 )
  local t=$(echo "$out" | grep '^TIME' | tail -1)
  set -- $t
  local cpu=$(echo "$2 + $3" | bc)
  printf "%-28s frames=%d wall=%ss cpu=%ss cpu_of_one_core=%s%%\n" "$label" $F "$4" "$cpu" "$(echo "scale=1; 100*$cpu/$4" | bc)"
}
{
echo "# paced bench $(date -Iseconds) (x86_64 host, interpreter; relative only)"
run "solo" OPT_gpsp_drc=disabled OPT_gpsp_serial=auto
run "twin local" PIXELTETHER_TWIN=local OPT_gpsp_drc=disabled OPT_gpsp_serial=mul_twin
} | tee $L
