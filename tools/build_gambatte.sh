#!/bin/bash
# Build the PixelTether Gambatte core.  Usage: [TOOLCHAIN=buster] build_gambatte.sh <x86_64|arm64|armhf>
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
  *) echo "usage: [TOOLCHAIN=buster] $0 <x86_64|arm64|armhf>"; echo "BUILD FAILED: bad arch"; exit 2 ;;
esac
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
cd "$WORK" || fail "cd"
if [ "$TC" = buster ]; then
  {
    chroot "$CHROOT" /bin/bash -c "cd /work/tmp/gambatte-build-$ARCH$SUF && ${PFX}g++ --version | head -1 && \
      make -f Makefile.libretro platform=unix HAVE_NETWORK=1 CC=${PFX}gcc CXX=${PFX}g++ AR=${PFX}ar -j$(nproc)"
  } > "$LOG" 2>&1 || { tail -20 "$LOG"; fail "make in buster chroot (see $LOG)"; }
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
display_version = "v0.8.1"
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
echo "BUILD OK: $OUT/gambatte_pixeltether_libretro.so"
