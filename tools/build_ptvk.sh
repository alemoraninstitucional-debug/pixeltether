#!/bin/bash
# build_ptvk.sh <x86_64|arm64|armhf|android-arm64>: ptvk_probe and the Vulkan emulators with ptvk in front -> build/ptvk-<arch>/
#   n64vk_pixeltether_stock.so   ptvk + parallel-n64 (GLideN64 on Vulkan)   (64-bit only)
#   n64gl_pixeltether_stock.so   the same parallel-n64 on OpenGL ES 2/3, for consoles without a Vulkan driver   (64-bit only)
#   psxvk_pixeltether_stock.so   ptvk + SwanStation on Vulkan;  psxgl_pixeltether_stock.so   the same on OpenGL ES
# Sources: /root/gbl/stock/{parallel_n64,swanstation} at the commits below, with src/ptvk/patches. arm64/armhf: the Debian 10 chroot (glibc 2.28).
# android-arm64: the same four, for the phone app (NDK 26.3, API 29), and the probe, which the app runs from its libraries.
# PTVK_TEST_BUILD=1: the detailed log (ptvk_trace.h) is always on. Never for a release.
set -eu
arch=${1:-x86_64}; V=/root/gbl/v07; ST=/root/gbl/stock; R=/opt/pt-buster
N64_COMMIT=688e833d1b5c365cb88384363ed7d65c322f2307; PSX_COMMIT=b3ba8349cb284da25ee05404818bfc533711fa47
PGO=${PTVK_PGO:-}; name=ptvk-$arch${PGO:+-$PGO}	# PTVK_PGO=gen: counts what runs (tools/pgo_n64.sh); =use: with those counts, not the default (docs/VULKAN-CORES.md)
prof=${PTVK_PROFILE:-$V/src/ptvk/pgo/n64-$arch.tgz}
ps=; [ "$PGO" != use ] || ps=" $(sha256sum < "$prof")"
out=$V/build/$name; W=$out/work; mkdir -p "$W"; J=${JOBS:-6}
for p in "parallel_n64 $N64_COMMIT" "swanstation $PSX_COMMIT"; do set -- $p
  [ "$(git -C $ST/$1 rev-parse HEAD)" = $2 ] || { echo "$1 is not at $2"; exit 1; }
  id="$2 $(sha256sum < $V/src/ptvk/patches/$1.patch)"; [ $1 != parallel_n64 ] || id="$id$ps"
  [ "$(cat "$W/$1/.commit" 2>/dev/null)" = "$id" ] || { rm -rf "$W/$1"; mkdir -p "$W/$1"; git -C $ST/$1 archive HEAD | tar -x -C "$W/$1"
    patch -s -p1 -d "$W/$1" < $V/src/ptvk/patches/$1.patch; echo "$id" > "$W/$1/.commit"; }
  [ $1 != parallel_n64 ] || [ $arch = armhf ] || [ "$(cat "$W/$1_gl/.commit" 2>/dev/null)" = "$id" ] || { rm -rf "$W/$1_gl"; mkdir "$W/$1_gl"
    git -C $ST/$1 archive HEAD | tar -x -C "$W/$1_gl"; patch -s -p1 -d "$W/$1_gl" < $V/src/ptvk/patches/$1.patch; echo "$id" > "$W/$1_gl/.commit"; }
done
mkdir -p "$W/gl"; cp -r /usr/include/GL /usr/include/KHR /usr/include/GLES2 /usr/include/GLES3 /usr/include/EGL "$W/gl/"
case $arch in
  x86_64) P=; F=; X="platform=unix"; N="WITH_DYNAREC=x86_64"; S="CPU_ARCH=x64"; run() { bash -c "$1"; }; r=$V ;;
  arm64)  P=aarch64-linux-gnu-; F="-march=armv8-a+crc -mtune=cortex-a35"; X="platform=unix"; S="CPU_ARCH=aarch64"
          N="ARCH=aarch64 WITH_DYNAREC=aarch64 HAVE_NEON=1 CPUFLAGS='$F -D__NEON_OPT -DARM64 -DDONT_WANT_ARM_OPTIMIZATIONS -idirafter /work/build/$name/work/gl'" ;;
  armhf)  P=arm-linux-gnueabihf-; F="-march=armv7-a -mfpu=neon-vfpv4 -mfloat-abi=hard -mtune=cortex-a35"; X="platform=unix"; S="CPU_ARCH=aarch32"; N= ;;
  android-arm64) P=/opt/android-sdk/ndk/26.3.11579264/toolchains/llvm/prebuilt/linux-x86_64/bin/; F=; X="platform=unix"; S="CPU_ARCH=aarch64"
    N="ARCH=aarch64 WITH_DYNAREC=aarch64 HAVE_NEON=1 CPUFLAGS='-march=armv8-a+crc -D__NEON_OPT -DARM64 -DDONT_WANT_ARM_OPTIMIZATIONS -idirafter $V/build/$name/work/gl'"; run() { bash -c "$1"; }; r=$V
    mkdir -p "$W/ndk"; for l in pthread rt; do ${P}llvm-ar rc "$W/ndk/lib$l.a"; done      # both are in bionic's libc
    for t in nm objcopy; do ln -sf ${P}llvm-$t "$W/ndk/$t" ; done; ln -sf ${P}ld.lld "$W/ndk/ld"
    for t in gcc g++; do c=clang; [ $t = gcc ] || c=clang++; printf '#!/bin/bash\nexec %saarch64-linux-android29-%s "${@/#-fipa-pta/-Qunused-arguments}" -Qunused-arguments -Wl,-z,max-page-size=16384 -L%s\n' $P $c "$W/ndk" > "$W/ndk/$t"; chmod +x "$W/ndk/$t"; done; P=$W/ndk/ ;;
  *) echo "unknown arch"; exit 2 ;;
esac
if [ $arch = arm64 ] || [ $arch = armhf ]; then
  r=/work; mkdir -p $R/work; mountpoint -q $R/work || mount --bind $V $R/work
  for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
  run() { chroot $R /bin/bash -c "$1"; }
fi
w=$r/build/$name
pg=
[ "$PGO" != gen ] || pg="-fprofile-generate -fprofile-update=atomic"
[ "$PGO" != use ] || { pg="-fprofile-use -fprofile-correction -Wno-missing-profile -Wno-coverage-mismatch"	# read from beside each object
  for d in parallel_n64 parallel_n64_gl; do [ ! -d "$W/$d" ] || tar xzf "$prof" -C "$W/$d"; done; }
T="CC='${P}gcc $F $pg' CXX='${P}g++ $F $pg' CC_AS='${P}gcc $F'"
run "cd $r/src/ptvk && ${P}gcc $F -O2 -w -s -std=gnu11 -Iinclude -o $w/ptvk_probe ptvk_probe.c ptvk_driver.c -ldl"
one() {	# id define source-folder linker extra-make
  local id=$1 def=$2 src=$3 ld=$4 mk=$5 so gl=:
  # GLES: linked against a stand-in with the real one's name; the library is the console's own, that the frontend draws with
  [ $id != n64gl ] || [ $arch = android-arm64 ] || gl="${P}nm -u ../$id.o | sed -n 's/.* \\(gl[A-Z][A-Za-z0-9]*\\)\$/void \\1(void){}/p' > ../gles.c; ${P}gcc $F -shared -fPIC -Wl,-soname,libGLESv2.so.2 -o ../libGLESv2.so ../gles.c"
  so=${id}_pixeltether_stock.so
  run "cd $w/work/$src && nice make -j$J $mk $T" > "$W/$src.log" 2>&1 || { echo "BUILD FAILED ($arch $id)"; grep -E "error|undefined" "$W/$src.log" | grep -v "^[a-z0-9-]*g[c+]* -o" | cut -c1-200 | head; return 1; }
  # one object of all the emulator, its retro_* renamed; then ptvk in front, and only ptvk's retro_* seen from outside
  run "set -e; cd $w/work/$src; sed -n 's/^[^ ].* -o ${src%%_*}[a-z0-9_]*_libretro.so \(.*\.o\) .*/\1/p' ../$src.log | tail -1 | tr ' ' '\n' | grep '\.o\$' > ../$src.new || true; [ ! -s ../$src.new ] || mv ../$src.new ../$src.objs   # make says it only where it links
    test -s ../$src.objs
    ${P}ld -r -o ../$id.o @../$src.objs
    ${P}nm -g --defined-only ../$id.o | sed -n 's/.* \(retro_[a-z_]*\)\$/\1/p' | grep -E '^retro_(init|deinit|api_version|get_system_info|get_system_av_info|set_audio_sample|set_audio_sample_batch|set_input_poll|set_input_state|set_controller_port_device|reset|run|serialize_size|serialize|unserialize|cheat_reset|cheat_set|get_region|get_memory_data|get_memory_size|set_environment|set_video_refresh|load_game|load_game_special|unload_game)\$' | sed 's/.*/& core_&/' > ../$id.syms
    ${P}objcopy --redefine-syms=../$id.syms ../$id.o
    $gl
    cd $r/src/ptvk; ${P}gcc $F -O3 -Wall -std=gnu11 -fPIC -fvisibility=hidden -Iinclude -idirafter $w/work/gl -D$def ${PTVK_TEST_BUILD:+-DPTVK_TEST_BUILD} -DPTVK_PROBE_FILE='\"$w/ptvk_probe\"' -c ptvk.c -o $w/work/$id-ptvk.o
    ${P}gcc $F -O2 -Wall -std=gnu11 -fPIC -fvisibility=hidden -Iinclude -DPTVK_PROBE_FILE='\"$w/ptvk_probe\"' -c ptvk_driver.c -o $w/work/$id-driver.o
    ${P}$ld $F ${pg:+$([ $PGO != gen ] || echo -fprofile-generate)} -shared -s -static-libgcc -static-libstdc++ -Wl,--no-undefined -Wl,--version-script=ptvk.T -o $w/$so $w/work/$id-ptvk.o $w/work/$id-driver.o $w/work/$id.o $([ $id != n64gl ] || { [ $arch = android-arm64 ] && echo -lGLESv3 || echo -L$w/work -lGLESv2; }) $([ $arch != android-arm64 ] || echo -llog) -lpthread -ldl -lrt -lm" || { echo "BUILD FAILED ($arch $id: link)"; return 1; }
  echo "BUILD OK ($arch $id) $(stat -c %s $out/$so) bytes, $(objdump -T $out/$so 2>/dev/null | grep -o 'GLIBC_[0-9.]*' | sort -Vu | tail -1)"
}
rc=0
if [ $arch != armhf ]; then one n64vk PTVK_SYS_N64 parallel_n64 g++ "$X $N HAVE_PARALLEL=0" & a=$!
  one n64gl "PTVK_SYS_N64 -DPTVK_GL" parallel_n64_gl g++ "$X $N HAVE_PARALLEL=0 FORCE_GLES=1 GL_LIB=-Wl,--unresolved-symbols=ignore-all" & c=$!; fi
{ one psxvk PTVK_SYS_PSX swanstation gcc "-f Makefile.libretro $X $S" && one psxgl "PTVK_SYS_PSX -DPTVK_GL" swanstation gcc "-f Makefile.libretro $X $S"; } & b=$!
[ $arch = armhf ] || { wait $a || rc=1; wait $c || rc=1; }
wait $b || rc=1
exit $rc
