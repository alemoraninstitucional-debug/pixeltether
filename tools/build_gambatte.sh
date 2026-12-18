#!/bin/bash
# Build the PixelTether Gambatte core.  Usage: [TOOLCHAIN=buster] build_gambatte.sh <x86_64|arm64|armhf|android-arm64>
# android-arm64: Android NDK 26.3 clang/clang++, API 29, bionic, libc++ linked statically, 16 KiB pages (host toolchain only).
# Output: build/gambatte-<arch>[-buster]/gambatte_pixeltether_libretro.so (+ .info)
# Builds in a scratch copy of src/gambatte so the source tree stays clean.
#   TOOLCHAIN unset  : host cross compilers (aarch64-linux-gnu-g++, arm-linux-gnueabihf-g++)
#   TOOLCHAIN=buster : the compile runs inside the chroot /opt/pt-buster (Debian buster, gcc 8.3,
#                      glibc 2.28); the tree is bind-mounted at /opt/pt-buster/work.  arm64/armhf only.
#                      Prints the maximum GLIBC / GLIBCXX / CXXABI versions the .so requires.
set -u
ARCH="${1:-}"
TC="${TOOLCHAIN:-host}"
ROOT=/root/gbl/v07
SRC=$ROOT/src/gambatte
SUF=""; [ "$TC" = buster ] && SUF="-buster"
OUT=$ROOT/build/gambatte-$ARCH$SUF
LOG=$ROOT/logs/gambatte-build-$ARCH$SUF.log
CHROOT=/opt/pt-buster
fail() { echo "BUILD FAILED: $*"; exit 1; }
case "$ARCH" in
  x86_64) PFX="" ;;
  arm64)  PFX="aarch64-linux-gnu-" ;;
  armhf)  PFX="arm-linux-gnueabihf-" ;;
  android-arm64) NDKB=/opt/android-sdk/ndk/26.3.11579264/toolchains/llvm/prebuilt/linux-x86_64/bin ;;
  *) echo "usage: [TOOLCHAIN=buster] $0 <x86_64|arm64|armhf|android-arm64>"; echo "BUILD FAILED: bad arch"; exit 2 ;;
esac
[ "$ARCH" = android-arm64 ] && [ "$TC" = buster ] && fail "android-arm64 uses the NDK, not TOOLCHAIN=buster"
case "$TC" in host|buster) ;; *) fail "unknown TOOLCHAIN=$TC (host|buster)" ;; esac
if [ "$TC" = buster ]; then
  [ "$ARCH" = x86_64 ] && fail "TOOLCHAIN=buster has no x86_64 compiler (arm64/armhf only)"
  [ -x "$CHROOT/usr/bin/${PFX}g++" ] || fail "buster chroot or ${PFX}g++ missing in $CHROOT"
  mountpoint -q "$CHROOT/work" || mount --bind "$ROOT" "$CHROOT/work" || fail "cannot bind-mount $ROOT on $CHROOT/work"
  [ -f "$CHROOT/work/src/gambatte/Makefile.libretro" ] || fail "$CHROOT/work does not show the v07 tree"
fi
mkdir -p "$ROOT/logs" "$OUT"
WORK=$ROOT/tmp/gambatte-build-$ARCH$SUF
rm -rf "$WORK"; mkdir -p "$WORK"
cp -r "$SRC"/. "$WORK"/ && rm -rf "$WORK/.git"
# Stage pt_host client sources into the scratch build tree so Gambatte links pth_client directly
# (removing pt_host/include/libretro.h so Gambatte's own libretro-common header stays authoritative).
mkdir -p "$WORK/pt_host/include" "$WORK/pt_host/src"
cp "$ROOT/src/pt_host/include"/*.h "$WORK/pt_host/include/" || fail "copy pt_host headers"
rm -f "$WORK/pt_host/include/libretro.h"
for f in client.c proto.c crypto.c pair.c trust.c; do
  cp "$ROOT/src/pt_host/src/$f" "$WORK/pt_host/src/$f" || fail "copy pt_host/$f"
done
if ! grep -q 'pt_host/src/client.c' "$WORK/Makefile.common"; then
  cat >> "$WORK/Makefile.common" <<'EOF'

ifeq ($(HAVE_NETWORK),1)
  INCFLAGS  += -Ipt_host/include
  SOURCES_C += pt_host/src/client.c \
               pt_host/src/proto.c \
               pt_host/src/crypto.c \
               pt_host/src/pair.c \
               pt_host/src/trust.c
endif
EOF
fi
cd "$WORK" || fail "cd"
if [ "$TC" = buster ]; then
  {
    chroot "$CHROOT" /bin/bash -c "cd /work/tmp/gambatte-build-$ARCH$SUF && ${PFX}g++ --version | head -1 && \
      make -f Makefile.libretro platform=unix HAVE_NETWORK=1 CC=${PFX}gcc CXX=${PFX}g++ AR=${PFX}ar -j$(nproc)"
  } > "$LOG" 2>&1 || { tail -20 "$LOG"; fail "make in buster chroot (see $LOG)"; }
elif [ "$ARCH" = android-arm64 ]; then
  {
    # static libc++ so the .so needs only bionic libs; HAVE_NETWORK=1 (the link socket code is plain BSD sockets)
    make -f Makefile.libretro platform=unix HAVE_NETWORK=1 \
         CC="$NDKB/aarch64-linux-android29-clang" CXX="$NDKB/aarch64-linux-android29-clang++ -static-libstdc++ -Wl,-z,max-page-size=16384" \
         AR="$NDKB/llvm-ar" -j"$(nproc)"
  } > "$LOG" 2>&1 || { tail -20 "$LOG"; fail "make (see $LOG)"; }
else
  {
    make -f Makefile.libretro platform=unix HAVE_NETWORK=1 \
         CC="${PFX}gcc" CXX="${PFX}g++" AR="${PFX}ar" -j"$(nproc)"
  } > "$LOG" 2>&1 || { tail -20 "$LOG"; fail "make (see $LOG)"; }
fi
[ -f gambatte_libretro.so ] || fail "no .so produced"
cp gambatte_libretro.so "$OUT/gambatte_pixeltether_libretro.so" || fail "copy"
cat > "$OUT/gambatte_pixeltether_libretro.info" <<'EOF'
display_name = "PixelTether Link (Gambatte)"
authors = "Gambatte team; PixelTether"
supported_extensions = "gb|gbc|dmg"
corename = "PixelTether Link (Gambatte)"
license = "GPLv2"
permissions = ""
display_version = "v0.8.2"
categories = "Emulator"
systemname = "GB / GBC"
manufacturer = ""
systemid = "gb"
database = "Game Boy|Game Boy Color"
supports_no_game = "false"
savestate = "true"
savestate_features = "basic"
cheats = "true"
description = "Gambatte-based core with the PixelTether 'Direct Link Auto' Game Link mode for GB/GBC games."
EOF
{ file "$OUT/gambatte_pixeltether_libretro.so"; sha256sum "$OUT/gambatte_pixeltether_libretro.so"; } | tee -a "$LOG"
if [ "$TC" = buster ]; then
  SO="$OUT/gambatte_pixeltether_libretro.so"
  mx() { objdump -T "$SO" | grep -o "$1_[0-9][0-9.]*" | sort -u | sort -V | tail -1; }
  echo "GCC: $(grep -m1 'g++ (' "$LOG")"
  echo "MAX GLIBC=$(mx GLIBC)  GLIBCXX=$(mx GLIBCXX)  CXXABI=$(mx CXXABI)" | tee -a "$LOG"
fi
if [ "$ARCH" = android-arm64 ]; then
  echo "retro_* exported: $("$NDKB/llvm-nm" -D --defined-only "$OUT/gambatte_pixeltether_libretro.so" | grep -c ' T retro_')  needed: $("$NDKB/llvm-readelf" -d "$OUT/gambatte_pixeltether_libretro.so" | grep NEEDED | tr -d '\n')" | tee -a "$LOG"
fi
echo "BUILD OK: $OUT/gambatte_pixeltether_libretro.so"
