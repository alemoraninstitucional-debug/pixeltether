#!/bin/bash
B=~/gbl/v07/build
cd $B/tests
declare -A seen
for i in $(seq 1 ${2:-12}); do
  h=$(DUMP_STATE=/tmp/st$i.bin PIXELTETHER_TWIN=local OPT_gpsp_drc=disabled OPT_gpsp_serial=mul_twin \
    ./pt_harness_x86_64 ../gpsp-x86_64/gpsp_libretro.so linktest_1400.gba ${1:-600} | grep -o "state_hash=[0-9a-f]*")
  echo "$i $h"
  if [ -z "${seen[$h]}" ]; then seen[$h]=$i; fi
done
first=""
for h in "${!seen[@]}"; do
  i=${seen[$h]}
  if [ -z "$first" ]; then first=$i; else echo "--- diff run $first vs run $i"; python3 ~/gbl/v07/tools/bsondiff.py /tmp/st$first.bin /tmp/st$i.bin; fi
done
