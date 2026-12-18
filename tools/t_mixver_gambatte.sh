#!/bin/bash
# Gambatte v0.8.1 <-> v0.8.0 (build/ref-0.8.0: the v0.8.0 release cores) in both roles, scenario "link".
# Usage: t_mixver_gambatte.sh <x86_64|arm64>   (arm64 = QEMU, buster-built core vs the v0.8.0 release asset)
V=/root/gbl/v07
ARCH=${1:-x86_64}
case $ARCH in
  x86_64) NEW=$V/build/gambatte-x86_64/gambatte_pixeltether_libretro.so; OLD=$V/build/ref-0.8.0/gambatte-x86_64.so; TC=host ;;
  arm64)  NEW=$V/build/gambatte-arm64-buster/gambatte_pixeltether_libretro.so; OLD=$V/build/ref-0.8.0/gambatte-arm64.so; TC=buster ;;
  *) echo "bad arch"; exit 2 ;;
esac
[ -f "$OLD" ] || { echo "missing $OLD"; exit 2; }
rc=0
echo "== old core as guest (B)"
GB_OLD=B GB_CORE_B=$OLD GB_LOGTAG=-oldB TOOLCHAIN=$TC bash $V/tools/t_gambatte.sh $ARCH link || rc=1
echo "== old core as host (A)"
GB_OLD=A GB_CORE_A=$OLD GB_CORE_B=$NEW GB_LOGTAG=-oldA TOOLCHAIN=$TC bash $V/tools/t_gambatte.sh $ARCH link || rc=1
echo "mixver_gambatte exit=$rc"
exit $rc
