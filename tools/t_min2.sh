#!/bin/bash
# Hypothesis: pt_duo (two consoles dlmopen'd in one process) crashes on glibc 2.28 because
# libpthread is not namespace-safe before 2.34. Test: buster core + host-glibc pt_duo.
B=~/gbl/v07/build
cd $B/tests
INC=~/gbl/v07/src/gpsp/libretro/libretro-common/include
aarch64-linux-gnu-gcc -O2 -I$INC -o ~/gbl/v07/tmp/duo64h ~/gbl/v07/tests/pt_duo.c -ldl -pthread
echo "== buster core, glibc 2.39 harness"
SCENARIO=run FRAMES=600 DRC=enabled ROM_A=a/linkkeys_a.gba ROM_B=b/linkkeys_b.gba \
  qemu-aarch64 -L /usr/aarch64-linux-gnu ~/gbl/v07/tmp/duo64h $B/gpsp-arm64/gpsp_libretro.so 2>&1 | grep -E 'RESULT|hashes=' | tail -3; echo "exit=${PIPESTATUS[0]}"
echo "== buster core, glibc 2.28 harness, backtrace"
SCENARIO=run FRAMES=60 DRC=enabled ROM_A=a/linkkeys_a.gba ROM_B=b/linkkeys_b.gba \
  qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu -strace ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so 2>&1 | grep -v -E 'clock_gettime|futex|nanosleep|recvfrom|sendto|poll' | tail -12
