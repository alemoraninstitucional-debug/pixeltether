#!/bin/bash
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec; S=$L/smaps; mkdir -p $S; rm -f $S/*
python3 $V/tools/patch_park_always.py || exit 1
python3 $V/tools/patch_scratch.py || exit 1
bash $V/tools/build_gpsp.sh x86_64 2>&1 | tail -1
cd $B/tests
SMAPS_DIR=$S PIXELTETHER_DEBUG=1 PROC=1 CYCLES=${CYCLES:-30} SCENARIO=cycles FRAMES=300 DRC=disabled timeout 3600 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so > $L/x86_leak.log 2>&1
grep RESULT $L/x86_leak.log
grep -E '^cycle (1|2|5|10|20|30|50|100) ' $L/x86_leak.log
python3 $V/tmp/smapsdiff.py $S/smapsA_10.txt $S/smapsA_${CYCLES:-30}.txt
