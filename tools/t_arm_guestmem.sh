#!/bin/bash
# ARM link/unlink cycles under QEMU, measuring guest memory only (MEM=guest, both consoles in one process).
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec; mkdir -p $L
python3 $V/tools/patch_duo_guestmem.py; python3 $V/tools/patch_duo_guestmem2.py; python3 $V/tools/patch_duo_guestmem3.py
bash $V/tools/build_tests.sh > $L/build_tests_guestmem.log 2>&1 || { echo "build_tests FAILED"; exit 1; }
cd $B/tests
N=${CYCLES:-100}
for a in armhf arm64; do
  case $a in armhf) Q="qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf" ;; arm64) Q="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu" ;; esac
  out=$(MEM=guest PROC=1 CYCLES=$N SCENARIO=cycles FRAMES=300 DRC=enabled timeout 7200 $Q ./pt_duo_$a $B/gpsp-$a/gpsp_libretro.so 2>&1)
  echo "$out" > $L/${a}_guestmem_$N.log
  echo "$a guest-only: $(echo "$out" | grep -E '^RESULT cycles')"
  echo "$out" | grep -E '^cycle (1|10|50|100) rss' | head -4
done
