#!/bin/bash
# build_ptlock.sh <x86_64|arm64|armhf>: the lockstep link cores (nes/snes/neogeo) -> build/ptlock-<arch>/
# arm64/armhf: Debian 10 chroot /opt/pt-buster (GCC 8.3, glibc 2.28), like the release gpSP/Gambatte builds.
# Also builds the lock_duo bench for that arch. Prints BUILD OK / BUILD FAILED.
arch=${1:-x86_64}
V=/root/gbl/v07; out=$V/build/ptlock-$arch
mkdir -p $out
rm -f $out/*_pixeltether_libretro.so
case $arch in
  x86_64) (cd $V/src/ptlock && make -s OUT=$out CC=gcc) > $out/build.log 2>&1
          gcc -O2 -Wall -I$V/src/ptlock -o $out/lock_duo $V/tests/ptlock/lock_duo.c -ldl >> $out/build.log 2>&1 ;;
  arm64|armhf)
    cc=aarch64-linux-gnu-gcc; [ $arch = armhf ] && cc=arm-linux-gnueabihf-gcc
    R=/opt/pt-buster
    mkdir -p $R/work
    mountpoint -q $R/work || mount --bind $V $R/work
    for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
    chroot $R /bin/bash -c "cd /work/src/ptlock && make -s OUT=/work/build/ptlock-$arch CC=$cc && \
      $cc -O2 -Wall -I/work/src/ptlock -o /work/build/ptlock-$arch/lock_duo /work/tests/ptlock/lock_duo.c -ldl" > $out/build.log 2>&1 ;;
  *) echo "unknown arch"; exit 2 ;;
esac
for s in nes snes neogeo; do
  f=$out/${s}_pixeltether_libretro.so
  if [ ! -f $f ] || ! strings $f | grep -q "PixelTether-core $s "; then echo "BUILD FAILED ($arch $s)"; tail -5 $out/build.log; exit 1; fi
done
echo "BUILD OK ($arch) glibc_max=$(objdump -T $out/nes_pixeltether_libretro.so | grep -o 'GLIBC_[0-9.]*' | sort -V | tail -1)"
