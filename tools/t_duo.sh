#!/bin/bash
# usage: t_duo.sh <x86_64|arm64> <scenario> [frames] [drc]
arch=${1:-x86_64}; sc=${2:-run}; fr=${3:-1200}; drc=${4:-enabled}
B=~/gbl/v07/build
cd $B/tests
if [ $arch = x86_64 ] && [ ~/gbl/v07/tests/pt_duo.c -nt ./pt_duo_x86_64 ]; then
  gcc -O2 -Wall -I~/gbl/v07/src/gpsp/libretro/libretro-common/include -o ./pt_duo_x86_64 ~/gbl/v07/tests/pt_duo.c -ldl -pthread || exit 2
fi
core=$B/gpsp-$arch/gpsp_libretro.so
run() { if [ $arch = arm64 ]; then qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} "$@"; else "$@"; fi; }
SCENARIO=$sc FRAMES=$fr DRC=$drc timeout 900 bash -c "$(declare -f run); arch=$arch; run ./pt_duo_$arch $core" 2>&1 | tail -n 60
echo "exit=${PIPESTATUS[0]}"
