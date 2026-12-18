#!/bin/bash
# Two consoles as two processes, glibc 2.28 sysroot, release (buster) cores.
python3 ~/gbl/v07/tools/patch_duo_proc.py || exit 1
bash ~/gbl/v07/tools/build_tests.sh > ~/gbl/v07/tmp/bt.log 2>&1 || { tail -20 ~/gbl/v07/tmp/bt.log; exit 1; }
B=~/gbl/v07/build
cd $B/tests
for arch in arm64 armhf; do
  case $arch in arm64) Q="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu";; armhf) Q="qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf";; esac
  for sc in run menu reconnect; do
    out=$(PROC=1 SCENARIO=$sc FRAMES=600 DRC=enabled ROM_A=a/linkkeys_a.gba ROM_B=b/linkkeys_b.gba timeout 900 $Q ./pt_duo_$arch $B/gpsp-$arch/gpsp_libretro.so 2>&1)
    echo "$arch $sc exit=$? $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ') $(echo "$out" | grep -o 'hashes=[0-9]*' | tail -2 | tr '\n' ' ')"
  done
done
echo "== x86_64 PROC=1 + in-process (regression)"
for p in 0 1; do
  out=$(PROC=$p SCENARIO=reconnect FRAMES=600 DRC=disabled timeout 300 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so 2>&1)
  echo "x86 PROC=$p exit=$? $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ')"
done
