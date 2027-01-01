#!/bin/bash
# build_ptlock.sh <x86_64|arm64|armhf|android-arm64>: the lockstep link cores (nes/snes/neogeo/psx/n64) -> build/ptlock-<arch>/
# arm64/armhf: Debian 10 chroot /opt/pt-buster (GCC 8.3, glibc 2.28), like the release gpSP/Gambatte builds.
# android-arm64: Android NDK 26.3 clang, API 29, bionic (no chroot) -> build/ptlock-android-arm64/; no lock_duo bench.
# Also builds the lock_duo bench for that arch. Prints BUILD OK / BUILD FAILED.
arch=${1:-x86_64}
V=/root/gbl/v07; out=$V/build/ptlock-$arch
mkdir -p $out
rm -f $out/*_pixeltether_libretro.so
case $arch in
  x86_64) (cd $V/src/ptlock && make -s OUT=$out CC=gcc) > $out/build.log 2>&1
          gcc -O2 -Wall -I$V/src/ptlock -o $out/lock_duo $V/tests/ptlock/lock_duo.c -ldl >> $out/build.log 2>&1
          P=$V/src/pt_host
          gcc -O2 -Wall -std=gnu11 -I$P/include -o $out/lock_room $V/tests/ptlock/lock_room.c \
            $P/src/server.c $P/src/client.c $P/src/proto.c $P/src/crypto.c $P/src/pair.c \
            $P/src/trust.c $P/src/linked.c $P/src/coro.c $P/src/coro_switch.S -ldl -lpthread >> $out/build.log 2>&1 ;;
  arm64|armhf)
    cc=aarch64-linux-gnu-gcc; [ $arch = armhf ] && cc=arm-linux-gnueabihf-gcc
    R=/opt/pt-buster
    mkdir -p $R/work
    mountpoint -q $R/work || mount --bind $V $R/work
    for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
    rm_cmd=""
    if [ $arch = arm64 ]; then
      rm_cmd=" && $cc -O2 -Wall -std=gnu11 -I/work/src/pt_host/include -o /work/build/ptlock-$arch/lock_room /work/tests/ptlock/lock_room.c /work/src/pt_host/src/server.c /work/src/pt_host/src/client.c /work/src/pt_host/src/proto.c /work/src/pt_host/src/crypto.c /work/src/pt_host/src/pair.c /work/src/pt_host/src/trust.c /work/src/pt_host/src/linked.c /work/src/pt_host/src/coro.c /work/src/pt_host/src/coro_switch.S -ldl -lpthread"
    fi
    chroot $R /bin/bash -c "cd /work/src/ptlock && make -s OUT=/work/build/ptlock-$arch CC=$cc && \
      $cc -O2 -Wall -I/work/src/ptlock -o /work/build/ptlock-$arch/lock_duo /work/tests/ptlock/lock_duo.c -ldl$rm_cmd" > $out/build.log 2>&1 ;;
  android-arm64)
    NDKB=/opt/android-sdk/ndk/26.3.11579264/toolchains/llvm/prebuilt/linux-x86_64/bin
    (cd $V/src/ptlock && LDFLAGS="-Wl,-z,max-page-size=16384" make -s OUT=$out LIBS="-ldl" CC=$NDKB/aarch64-linux-android29-clang) > $out/build.log 2>&1 ;;   # LIBS: bionic has pthread in libc
  *) echo "unknown arch"; exit 2 ;;
esac
for s in nes snes neogeo psxvk psxgl n64 n64vk n64gl; do
  f=$out/${s}_pixeltether_libretro.so
  if [ ! -f $f ] || ! strings $f | grep -q "PixelTether-core $s "; then echo "BUILD FAILED ($arch $s)"; tail -5 $out/build.log; exit 1; fi
done
if [ $arch = android-arm64 ]; then
  echo "BUILD OK ($arch) needed: $($NDKB/llvm-readelf -d $out/nes_pixeltether_libretro.so | grep -o 'Shared library: \[[^]]*\]' | tr '\n' ' ')"
else
echo "BUILD OK ($arch) glibc_max=$(objdump -T $out/nes_pixeltether_libretro.so | grep -o 'GLIBC_[0-9.]*' | sort -V | tail -1)"
fi
