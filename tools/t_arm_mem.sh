#!/bin/bash
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec
cd $B/tests
for drc in enabled disabled; do
  S=$L/smaps_armhf_$drc; mkdir -p $S; rm -f $S/*
  out=$(SMAPS_DIR=$S PROC=1 CYCLES=30 SCENARIO=cycles FRAMES=300 DRC=$drc timeout 3600 qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so 2>&1)
  echo "$out" > $L/armhf_mem_$drc.log
  echo "armhf DRC=$drc: $(echo "$out" | grep -E '^RESULT cycles')"
  ls $S
  [ -f $S/smapsA_10.txt ] && [ -f $S/smapsA_30.txt ] && python3 $V/tmp/smapsdiff.py $S/smapsA_10.txt $S/smapsA_30.txt
done
