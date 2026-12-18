#!/bin/bash
# build_ptlock_stock_android.sh [fceumm|snes9x|fbneo ...]: NDK (26.3, API 29, bionic, static libc++, 16 KiB pages) builds of the
# stock cores the lockstep link cores load, into build/ptlock-android-arm64/ next to {nes,snes,neogeo}_pixeltether_libretro.so
# (tools/build_ptlock.sh android-arm64). Sources: /root/gbl/stock/{fceumm,snes9x,fbneo} (never modified: built in a scratch copy).
# Default: all three. Prints BUILD OK / BUILD FAILED per core and the DT_NEEDED libraries (must be bionic system libs only).
V=/root/gbl/v07; S=/root/gbl/stock; OUT=$V/build/ptlock-android-arm64
N=/opt/android-sdk/ndk/26.3.11579264/toolchains/llvm/prebuilt/linux-x86_64/bin
CC=$N/aarch64-linux-android29-clang; CXX="$N/aarch64-linux-android29-clang++ -static-libstdc++"
LD="-Wl,-z,max-page-size=16384 -lm"
mkdir -p $OUT $V/tmp
want=${*:-fceumm snes9x fbneo pcsx_rearmed}
fresh() { rm -rf $V/tmp/stk-$1; cp -r $S/$1 $V/tmp/stk-$1; (cd $V/tmp/stk-$1 && git clean -fdxq); }
done_() { # name file
  if [ -f $OUT/$2 ] && ! $N/llvm-readelf -d $OUT/$2 | grep -q 'libc++_shared'; then
    echo "BUILD OK $1 $(stat -c %s $OUT/$2) bytes ($(cd $S/$1 && git log -1 --format=%h)) needed:$($N/llvm-readelf -d $OUT/$2 | grep -o '\[[^]]*\]' | tr '\n' ' ')"
  else echo "BUILD FAILED $1"; fi; }
for c in $want; do
  fresh $c; log=$OUT/stock-$c.log
  case $c in
    fceumm) (cd $V/tmp/stk-fceumm && make -f Makefile.libretro platform=unix CC=$CC CXX="$CXX" AR=$N/llvm-ar LDFLAGS="$LD" -j$(nproc)) > $log 2>&1
            cp $V/tmp/stk-fceumm/fceumm_libretro.so $OUT/ 2>/dev/null; done_ fceumm fceumm_libretro.so ;;
    snes9x) (cd $V/tmp/stk-snes9x/libretro && make platform=unix CC=$CC CXX="$CXX" AR=$N/llvm-ar LDFLAGS="-Wl,-z,max-page-size=16384" -j$(nproc)) > $log 2>&1
            cp $V/tmp/stk-snes9x/libretro/snes9x_libretro.so $OUT/ 2>/dev/null; done_ snes9x snes9x_libretro.so ;;
    fbneo)  # ~20 min with 16 cores (1100+ C++ files); platform=unix needs an empty libpthread.a (bionic has pthread in libc)
            mkdir -p $V/tmp/stk-fbneo-stub; rm -f $V/tmp/stk-fbneo-stub/libpthread.a; $N/llvm-ar rc $V/tmp/stk-fbneo-stub/libpthread.a
            (cd $V/tmp/stk-fbneo/src/burner/libretro && LDFLAGS="-L$V/tmp/stk-fbneo-stub $LD -static-libstdc++" \
               make platform=unix CC=$CC CXX="$N/aarch64-linux-android29-clang++" AR=$N/llvm-ar -j$(nproc)) > $log 2>&1
            cp $V/tmp/stk-fbneo/src/burner/libretro/fbneo_libretro.so $OUT/ 2>/dev/null
            $N/llvm-strip --strip-unneeded $OUT/fbneo_libretro.so 2>/dev/null; done_ fbneo fbneo_libretro.so ;;
    pcsx_rearmed)   # bionic has pthread in libc: same empty libpthread.a stub as fbneo
            mkdir -p $V/tmp/stk-fbneo-stub; [ -f $V/tmp/stk-fbneo-stub/libpthread.a ] || $N/llvm-ar rc $V/tmp/stk-fbneo-stub/libpthread.a
            (cd $V/tmp/stk-pcsx_rearmed && LDFLAGS="-L$V/tmp/stk-fbneo-stub $LD" make -f Makefile.libretro platform=unix ARCH=arm64 CC=$CC CXX="$CXX" AR=$N/llvm-ar -j$(nproc)) > $log 2>&1   # LDFLAGS from the environment: the Makefile appends its -shared
            cp $V/tmp/stk-pcsx_rearmed/pcsx_rearmed_libretro.so $OUT/ 2>/dev/null
            $N/llvm-strip --strip-unneeded $OUT/pcsx_rearmed_libretro.so 2>/dev/null; done_ pcsx_rearmed pcsx_rearmed_libretro.so ;;
    *) echo "unknown stock core $c" ;;
  esac
done
