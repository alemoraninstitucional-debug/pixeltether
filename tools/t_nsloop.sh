#!/bin/bash
V=~/gbl/v07
R=/opt/pt-buster
mountpoint -q $R/work || mount --bind $V $R/work
chroot $R aarch64-linux-gnu-gcc -O2 -o /work/build/tests/pt_nsloop_arm64 /work/tests/pt_nsloop.c -ldl
gcc -O2 -o $V/build/tests/pt_nsloop_x86_64 $V/tests/pt_nsloop.c -ldl
echo "== glibc 2.28 (arm64 QEMU)"
qemu-aarch64 -L $R/usr/aarch64-linux-gnu $V/build/tests/pt_nsloop_arm64 $V/build/gpsp-arm64/gpsp_libretro.so 20 2>&1 | tail -4
echo "== glibc 2.39 (arm64 QEMU, same core)"
qemu-aarch64 -L /usr/aarch64-linux-gnu $V/build/tests/pt_nsloop_arm64 $V/build/gpsp-arm64/gpsp_libretro.so 20 2>&1 | tail -2
