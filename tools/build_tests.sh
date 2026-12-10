#!/bin/bash
# Test ROMs (homebrew, generated from source) + test frontends.
# ARM test frontends are built in the buster chroot (glibc 2.28) so QEMU runs use the
# glibc 2.28 sysroot: the cores are exercised against the oldest supported glibc.
set -e
V=~/gbl/v07
T=$V/tests
B=$V/build/tests
mkdir -p $B/a $B/b
rom() { # src out defs...
  local src=$1 out=$2; shift 2
  arm-none-eabi-as "$@" -o $B/tmp.o $T/roms/$src
  arm-none-eabi-ld -Ttext=0x08000000 -o $B/tmp.elf $B/tmp.o
  arm-none-eabi-objcopy -O binary $B/tmp.elf $out
}
for d in 1400 40; do rom linktest.s $B/linktest_$d.gba --defsym DELAY=$d; done
rom linkkeys.s $B/a/linkkeys_a.gba --defsym DELAY=900 --defsym TAG=0xAAAA0001
rom linkkeys.s $B/b/linkkeys_b.gba --defsym DELAY=900 --defsym TAG=0xBBBB0002
rom linkkeys.s $B/a/savekeys_a.gba --defsym DELAY=900 --defsym TAG=0xAAAA0003 --defsym SRAMREAD=1
rom linkkeys.s $B/b/savekeys_b.gba --defsym DELAY=900 --defsym TAG=0xBBBB0004 --defsym SRAMREAD=1
cp $B/a/linkkeys_a.gba $B/b/linkkeys_same.gba
cp $B/a/linkkeys_a.gba $B/a/linkkeys_same.gba
INC=$V/src/gpsp/libretro/libretro-common/include
for p in pt_harness pt_duo pt_restore; do
  gcc -O2 -Wall -I$INC -o $B/${p}_x86_64 $T/$p.c -ldl -pthread
done
gcc -O2 -Wall -I$INC -o $B/core_name_x86_64 $T/core_name.c -ldl
R=/opt/pt-buster
mkdir -p $R/work
mountpoint -q $R/work || mount --bind $V $R/work
for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
chroot $R bash -c '
set -e
INC=/work/src/gpsp/libretro/libretro-common/include
for p in pt_harness pt_duo pt_restore; do
  aarch64-linux-gnu-gcc -O2 -Wall -I$INC -o /work/build/tests/${p}_arm64 /work/tests/$p.c -ldl -pthread
  arm-linux-gnueabihf-gcc -O2 -Wall -I$INC -o /work/build/tests/${p}_armhf /work/tests/$p.c -ldl -pthread
done'
sha256sum $B/a/*.gba $B/b/*.gba
echo TESTS_BUILD_OK
