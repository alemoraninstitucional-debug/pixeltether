#!/bin/bash
# Build every PixelTether binary: gpSP (x86_64 host, arm64/armhf in the glibc 2.28 buster chroot),
# Gambatte (x86_64 host, arm64/armhf buster), pt_probe (arm64/armhf buster), test harnesses.
# Needs the chroot from scripts/setup_buster_toolchain.sh. Run as root in WSL/Linux.
set -u
V=$(cd "$(dirname "$0")/.." && pwd)
R=/opt/pt-buster
fail=0
for a in x86_64 arm64 armhf; do bash "$V/tools/build_gpsp.sh" $a 2>&1 | tail -1 | grep -q "BUILD OK" || { echo "gpsp $a FAILED"; fail=1; }; done
bash "$V/tools/build_gambatte.sh" x86_64 | tail -1
for a in arm64 armhf; do TOOLCHAIN=buster bash "$V/tools/build_gambatte.sh" $a | tail -2; done
mountpoint -q $R/work || mount --bind "$V" $R/work
for a in arm64 armhf; do
  case $a in arm64) cc=aarch64-linux-gnu-gcc; pa=aarch64 ;; armhf) cc=arm-linux-gnueabihf-gcc; pa=armhf ;; esac
  mkdir -p "$V/build/probe/$pa"
  chroot $R bash -c "cd /work && $cc -O2 -Wall -o build/probe/$pa/pt_probe src/probe/pt_probe.c -ldl" \
    && echo "pt_probe $pa OK" || { echo "pt_probe $pa FAILED"; fail=1; }
done
bash "$V/tools/build_tests.sh" > "$V/logs/build_tests.log" 2>&1 && echo "test harnesses OK" || { echo "test harnesses FAILED"; fail=1; }
for f in "$V"/build/gpsp-{x86_64,arm64,armhf}/gpsp_libretro.so "$V"/build/gambatte-{x86_64,arm64-buster,armhf-buster}/*.so "$V"/build/probe/*/pt_probe; do
  [ -f "$f" ] && echo "$(sha256sum "$f" | cut -c1-16) $(objdump -T "$f" 2>/dev/null | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -1) ${f#$V/}"
done
exit $fail
