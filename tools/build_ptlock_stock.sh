#!/bin/bash
# build_ptlock_stock.sh <arm64|armhf|x86_64> [fceumm snes9x fbneo pcsx_rearmed mupen64plus_next]: the stock emulator cores the lockstep link cores ship
# with ("pinned"), built from the SAME source commits as the Android app's copies (tools/build_ptlock_stock_android.sh,
# /root/gbl/stock/{fceumm,snes9x,fbneo,pcsx_rearmed,mupen64plus_next}, never modified: built in a scratch copy), so every console and phone reports
# the same "library_name library_version" and the link is not refused as "different core".
# Output: build/ptlock-<arch>/{nes,snes,neogeo,psx,n64}_pixeltether_stock.so (PixelTether-specific names: never the firmware's
# own fceumm_libretro.so; no _libretro suffix, so frontends do not list them as cores). arm64/armhf build in the
# Debian 10 chroot (/opt/pt-buster, glibc <= 2.28) like tools/build_ptlock.sh. fbneo takes ~20 min per arch.
# mupen64plus_next (n64, EXPERIMENTAL): arm64 only for the consoles (armhf is refused: N64 lockstep only between matching 64-bit
# devices) = GLES3 + GLideN64 + the aarch64 dynarec; x86_64 is the TEST build: the same GLES3 source configuration (so the same
# library_version "3.0-GLES3 <commit>") plus the software RDP (angrylion, HAVE_THR_AL) and the LLE RSP (cxd4), which run
# without a GL context, and the x86_64 dynarec (needs nasm on the build host).
arch=${1:?usage: build_ptlock_stock.sh <arm64|armhf|x86_64> [cores]}; shift
want=${*:-fceumm snes9x fbneo pcsx_rearmed mupen64plus_next}
V=/root/gbl/v07; S=/root/gbl/stock; out=$V/build/ptlock-$arch; R=/opt/pt-buster
mkdir -p $out $V/tmp
case $arch in
  arm64) cc=aarch64-linux-gnu-gcc; cxx=aarch64-linux-gnu-g++; strip=aarch64-linux-gnu-strip; run="chroot $R /bin/bash -c" ;;
  armhf) cc=arm-linux-gnueabihf-gcc; cxx=arm-linux-gnueabihf-g++; strip=arm-linux-gnueabihf-strip; run="chroot $R /bin/bash -c" ;;
  x86_64) cc=gcc; cxx=g++; strip=strip; run="bash -c" ;;
  *) echo "unknown arch $arch"; exit 2 ;;
esac
if [ $arch != x86_64 ]; then
  mkdir -p $R/work; mountpoint -q $R/work || mount --bind $V $R/work
  for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
  W=/work
else
  W=$V
fi
# (re)build the stand-in libraries of the arm64 N64 core: $1 = file listing the undefined symbols (may be empty)
mkstubs() {
  local u=${1:-/dev/null} l n
  for l in GLESv2:gl EGL:egl; do
    n=${l#*:}; l=${l%:*}
    $run "cd $W/tmp/gl-stub-arm64 && { echo 'void ptl_stub_$l(void){}'; grep -E '^$n' $u 2>/dev/null | sed 's/.*/void &(void){}/'; } > s_$l.c && $cc -shared -fPIC -Wl,-soname,lib$l.so.$([ $l = EGL ] && echo 1 || echo 2) -o lib$l.so s_$l.c"
  done
}
for c in $want; do
  case $c in fceumm) id=nes; sub=.; mk="-f Makefile.libretro"; so=fceumm_libretro.so ;;
             snes9x) id=snes; sub=libretro; mk=""; so=snes9x_libretro.so ;;
             fbneo)  id=neogeo; sub=src/burner/libretro; mk=""; so=fbneo_libretro.so ;;
             pcsx_rearmed) id=psx; sub=.; mk="-f Makefile.libretro"; so=pcsx_rearmed_libretro.so ;;
             mupen64plus_next) id=n64; sub=.; mk=""; so=mupen64plus_next_libretro.so ;;
             *) echo "unknown core $c"; continue ;; esac
  if [ $c = mupen64plus_next ] && [ $arch = armhf ]; then echo "SKIP $c (armhf): N64 lockstep is only supported between matching 64-bit devices"; continue; fi
  ex=""; pre=""; plat=unix
  if [ $c = mupen64plus_next ]; then
    # GLES3 headers for the chroot (the same on every arch). The arm64 core is linked against stand-ins of libGLESv2 / libEGL
    # (same sonames as the console's real ones, so DT_NEEDED is right) that only define the symbols the link needs: the real
    # libraries are the console's own, loaded by RetroArch's GLES video driver
    mkdir -p $V/tmp/gl-inc; for hd in GLES2 GLES3 EGL KHR; do [ -d $V/tmp/gl-inc/$hd ] || cp -r /usr/include/$hd $V/tmp/gl-inc/; done
    case $arch in
      arm64) mkdir -p $V/tmp/gl-stub-arm64; rm -f $V/tmp/gl-stub-arm64/*
             mkstubs
             # the profile muOS ships on its H700 handhelds (MustardOS/roux libretro-mupen64plus_next.roux): Cortex-A53
             # tuning, aarch64 dynarec, link-time optimisation (NEON is always on in aarch64; HAVE_NEON only adds an armhf flag). RK3326 (Cortex-A35) has the same ARMv8.0 ISA and a
             # similar in-order core, so one build serves both (and every console must run the same build for the link)
             plat=arm64_cortex_a53_gles3
             ex="FORCE_GLES3=1 ARCH=aarch64 WITH_DYNAREC=aarch64 HAVE_LTCG=1 GL_LIB='-L$W/tmp/gl-stub-arm64 -lGLESv2' EGL_LIB='-L$W/tmp/gl-stub-arm64 -lEGL'"
             pre="export CPATH=$W/tmp/gl-inc; " ;;
      x86_64) ex="FORCE_GLES3=1 ARCH=x86_64 HAVE_THR_AL=1 LLE=1" ;;
    esac
  fi
  d=$V/tmp/stk-$arch-$c; rm -rf $d; cp -r $S/$c $d; (cd $d && git clean -fdxq)
  log=$out/stock-$c.log
  # the version string ("library_name library_version") is what two players compare: the Makefiles read the commit with
  # git, which the build chroot does not have, so pass exactly what the host (and the Android build) computes
  h=$(git -C $S/$c rev-parse --short HEAD)
  if [ $c = fbneo ]; then
    gv="GIT_VERSION=$h GIT_DATE=$(git -C $S/$c log -1 --format=%at | xargs -I{} date -d @{} +%y%m%d)"
  else
    gv="GIT_VERSION='\" $h\"'"
  fi
  : > $log
  if [ $c = mupen64plus_next ] && [ $arch = arm64 ]; then
    # with LTO asm_defines.o holds bytecode, so the constants the dynarec's assembly needs (asm_defines_gas.h, read from
    # that object with strings) come out empty: make them first without LTO, then build everything with it
    $run "${pre}cd $W/tmp/stk-$arch-$c/$sub && make $mk platform=$plat CC=$cc CXX=$cxx $gv ${ex/HAVE_LTCG=1/HAVE_LTCG=0} mupen64plus-core/src/asm_defines/asm_defines_gas.h" >> $log 2>&1
  fi
  $run "${pre}cd $W/tmp/stk-$arch-$c/$sub && make $mk platform=$plat CC=$cc CXX=$cxx $gv $ex -j$(nproc)" >> $log 2>&1
  if [ ! -f $d/$sub/$so ] && [ $c = mupen64plus_next ] && [ $arch = arm64 ]; then
    # second pass: define exactly the GL / EGL entry points the first link reported as undefined, then relink
    grep -o "undefined reference to \`[A-Za-z0-9_]*'" $log | sed "s/.*\`//; s/'//" | sort -u > $V/tmp/gl-stub-arm64/undef.txt
    mkstubs $W/tmp/gl-stub-arm64/undef.txt
    $run "${pre}cd $W/tmp/stk-$arch-$c/$sub && make $mk platform=$plat CC=$cc CXX=$cxx $gv $ex -j$(nproc)" >> $log 2>&1
  fi
  if [ -f $d/$sub/$so ]; then
    cp $d/$sub/$so $out/${id}_pixeltether_stock.so
    $run "$strip --strip-unneeded $W/build/ptlock-$arch/${id}_pixeltether_stock.so"
    g=$(objdump -T $out/${id}_pixeltether_stock.so 2>/dev/null | grep -o 'GLIBC_[0-9.]*' | sort -V | tail -1)
    echo "BUILD OK $c -> ${id}_pixeltether_stock.so $(stat -c %s $out/${id}_pixeltether_stock.so) bytes ($(cd $S/$c && git log -1 --format=%h)) glibc_max=${g:-?}"
  else
    echo "BUILD FAILED $c ($arch): $(tail -3 $log | tr '\n' ' ')"
  fi
  rm -rf $d
done
