#!/bin/bash
# Build all three arches and run reconnect on glibc 2.28 (park path) and x86 (both paths).
V=~/gbl/v07
grep -q parked_lib $V/src/gpsp/libretro/twin_host.c || python3 $V/tools/patch_park.py || exit 1
for a in x86_64 arm64 armhf; do bash $V/tools/build_gpsp.sh $a | tail -1; done
B=$V/build; cd $B/tests
for arch in arm64 armhf; do
  case $arch in arm64) Q="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu";; armhf) Q="qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf";; esac
  out=$(PIXELTETHER_DEBUG=1 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled ROM_A=a/linkkeys_a.gba ROM_B=b/linkkeys_b.gba timeout 900 $Q ./pt_duo_$arch $B/gpsp-$arch/gpsp_libretro.so 2>&1)
  echo "$arch glibc2.28 reconnect exit=$? $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ') $(echo "$out" | grep -o 'parked, [0-9]* KiB' | head -2 | tr '\n' ' ')"
done
for park in 0 1; do
  out=$(PIXELTETHER_DEBUG=1 PIXELTETHER_PARK=$park PROC=1 SCENARIO=reconnect FRAMES=600 DRC=disabled timeout 300 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so 2>&1)
  echo "x86_64 PARK=$park reconnect exit=$? $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ') $(echo "$out" | grep -o 'parked, [0-9]* KiB' | head -1)"
done
