#!/bin/bash
B=~/gbl/v07/build
cd $B/tests
Q="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu"
PIXELTETHER_DEBUG=1 PROC=1 SCENARIO=reconnect FRAMES=300 DRC=enabled ROM_A=a/linkkeys_a.gba ROM_B=b/linkkeys_b.gba \
  timeout 600 $Q -strace ./pt_duo_arm64 $B/gpsp-arm64/gpsp_libretro.so > ~/gbl/v07/tmp/recon.log 2>&1
echo "exit=$?"
grep -n -E 'SIGSEGV|twin_host|dlmopen|dlclose|engine|install|session|static TLS|cannot' ~/gbl/v07/tmp/recon.log | grep -v -E 'clock_gettime|futex' | tail -25
echo "--- last syscalls before segv"
grep -n -B12 'SIGSEGV' ~/gbl/v07/tmp/recon.log | grep -v -E 'clock_gettime|futex|nanosleep|recvfrom|sendto|ppoll|poll' | tail -14
