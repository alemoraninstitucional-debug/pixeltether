#!/bin/bash
# build_gpsp.sh <arch: arm64|x86_64|armhf> [extra make args]
# TOOLCHAIN=buster (default for arm64/armhf): Debian 10 chroot /opt/pt-buster, GCC 8.3,
#   glibc 2.28 -> output build/gpsp-<arch>/ (the release binaries).
# TOOLCHAIN=host: Ubuntu 24.04 cross compilers (glibc 2.39) -> build/gpsp-<arch>-host/.
# Prints BUILD OK / BUILD FAILED. A failed build never leaves a stale library.
# ARM64 uses the static JIT section (MMAP_JIT_CACHE=0), see docs/KNOWN-ISSUES.md.
arch=${1:-arm64}; shift || true
V=~/gbl/v07
tc=${TOOLCHAIN:-buster}
[ $arch = x86_64 ] && tc=host
[ $arch = android-arm64 ] && tc=host
suffix=""; [ $tc = host ] && [ $arch != x86_64 ] && [ $arch != android-arm64 ] && suffix="-host"
out=$V/build/gpsp-$arch$suffix
mkdir -p "$out"
case $arch in
  arm64)  margs="platform=arm64 MMAP_JIT_CACHE=0 CC=aarch64-linux-gnu-gcc CXX=aarch64-linux-gnu-g++" ;;
  armhf)  margs="platform=armv7 CC=arm-linux-gnueabihf-gcc CXX=arm-linux-gnueabihf-g++" ;;
  x86_64) margs="platform=unix" ;;
  android-arm64)  # Android twin (phone link server): NDK clang, API 29, bionic; JIT cache mmap'd at runtime
    NDKB=/opt/android-sdk/ndk/26.3.11579264/toolchains/llvm/prebuilt/linux-x86_64/bin
    margs="platform=arm64 MMAP_JIT_CACHE=1 CC=$NDKB/aarch64-linux-android29-clang CXX=$NDKB/aarch64-linux-android29-clang++ LIBM=-Wl,-lm,-z,max-page-size=16384" ;;
  *) echo "unknown arch $arch"; exit 2 ;;
esac
margs="$margs PTH_DIR=pt_host"
# private copy of the tree per build so parallel builds never share objects
W=$V/tmp/gpsp-build-$arch$suffix
rm -rf $W; mkdir -p $W
(cd $V/src/gpsp && tar --exclude=.git --exclude='*.o' --exclude='*.so' --exclude='*.d' -cf - .) | (cd $W && tar -xf -)
mkdir -p $W/pt_host
(cd $V/src/pt_host && tar --exclude=.git --exclude='*.o' --exclude='*.so' --exclude='*.d' -cf - src include) | (cd $W/pt_host && tar -xf -)
rm -f "$out/gpsp_libretro.so"
# build id (retro_pt_build_id): the same source gives the same id on every ABI (console and Android twin)
# (the link server / client sources in ./pt_host are NOT part of the id: they never change the emulation, and a phone
#  app update must keep accepting consoles that run an older official build; the wire is versioned by the link ABI)
srcid=$(cd $W && find . -path ./pt_host -prune -o -type f \( -name '*.c' -o -name '*.cc' -o -name '*.h' -o -name '*.S' -o -name '*.s' -o -name 'Makefile*' -o -name '*.T' \) ! -name pt_srcid.h -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -c1-12)
echo "#define PT_SRC_ID \"$srcid\"" > $W/libretro/pt_srcid.h
echo "source id $srcid"
if [ $tc = buster ]; then
  R=/opt/pt-buster
  mkdir -p $R/work
  mountpoint -q $R/work || mount --bind $V $R/work
  for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
  rel=${W#$V/}
  chroot $R bash -c "cd /work/$rel && make -j16 $margs $*" > "$out/build.log" 2>&1
else
  (cd $W && make -j16 $margs "$@") > "$out/build.log" 2>&1
fi
if [ ! -f $W/gpsp_libretro.so ]; then
  echo "BUILD FAILED ($arch $tc)"
  grep -E "error" "$out/build.log" | head -10
  exit 1
fi
cp $W/gpsp_libretro.so "$out/"
rm -rf $W
grep -E "error|warning" "$out/build.log" | grep -v "^make\|format-truncation\|RWX permissions" | head -10 || true
echo "BUILD OK ($arch $tc) sha256=$(sha256sum "$out/gpsp_libretro.so" | cut -c1-16) glibc_max=$(objdump -T "$out/gpsp_libretro.so" 2>/dev/null | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -1)"
