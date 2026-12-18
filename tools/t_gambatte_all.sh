#!/bin/bash
# Build + test all architectures; prints a compact summary.
# Usage: t_gambatte_all.sh [buster]     (buster: also build with the chroot gcc 8 and test those cores)
cd /root/gbl/v07 || exit 1
for a in x86_64 arm64 armhf; do
  bash tools/build_gambatte.sh $a | tail -1
  sha256sum build/gambatte-$a/gambatte_pixeltether_libretro.so | cut -c1-16
  bash tools/t_gambatte.sh $a | grep -v '^\[.*\] [a-z_]*: exit'
  grep -v TOTAL logs/gambatte-v07-tests-$a.log
done
if [ "${1:-}" = buster ]; then
  for a in arm64 armhf; do
    TOOLCHAIN=buster bash tools/build_gambatte.sh $a | tail -3
    TOOLCHAIN=buster bash tools/t_gambatte.sh $a | grep -v '^\[.*\] [a-z_]*: exit'
    grep -v TOTAL logs/gambatte-v07-tests-$a-buster.log
  done
fi
