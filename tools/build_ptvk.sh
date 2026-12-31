#!/bin/bash
# build_ptvk.sh <x86_64|arm64|armhf>: ptvk_probe and the Vulkan emulators with ptvk in front -> build/ptvk-<arch>/
#   n64vk_pixeltether_stock.so   ptvk + parallel-n64 (GLideN64 on Vulkan)   (64-bit only)
#   psxvk_pixeltether_libretro.so   ptvk + SwanStation (no link core in front: PS1 link play is the psx core)
# Sources: /root/gbl/stock/{parallel_n64,swanstation} at the commits below, with src/ptvk/patches. arm64/armhf: the Debian 10 chroot (glibc 2.28).
set -eu
arch=${1:-x86_64}; V=/root/gbl/v07; ST=/root/gbl/stock; R=/opt/pt-buster
N64_COMMIT=688e833d1b5c365cb88384363ed7d65c322f2307; PSX_COMMIT=b3ba8349cb284da25ee05404818bfc533711fa47
out=$V/build/ptvk-$arch; W=$out/work; mkdir -p "$W"; J=${JOBS:-6}
for p in "parallel_n64 $N64_COMMIT" "swanstation $PSX_COMMIT"; do set -- $p
  [ "$(git -C $ST/$1 rev-parse HEAD)" = $2 ] || { echo "$1 is not at $2"; exit 1; }
  id="$2 $(sha256sum < $V/src/ptvk/patches/$1.patch)"
  [ "$(cat "$W/$1/.commit" 2>/dev/null)" = "$id" ] || { rm -rf "$W/$1"; mkdir -p "$W/$1"; git -C $ST/$1 archive HEAD | tar -x -C "$W/$1"
    patch -s -p1 -d "$W/$1" < $V/src/ptvk/patches/$1.patch; echo "$id" > "$W/$1/.commit"; }
done
mkdir -p "$W/gl"; cp -r /usr/include/GL /usr/include/KHR "$W/gl/"
case $arch in
  x86_64) P=; F=; X="platform=unix"; N="WITH_DYNAREC=x86_64"; S="CPU_ARCH=x64"; run() { bash -c "$1"; }; r=$V ;;
  arm64)  P=aarch64-linux-gnu-; F="-march=armv8-a+crc -mtune=cortex-a35"; X="platform=unix"; S="CPU_ARCH=aarch64"
          N="ARCH=aarch64 WITH_DYNAREC=aarch64 HAVE_NEON=1 CPUFLAGS='$F -D__NEON_OPT -DARM64 -DDONT_WANT_ARM_OPTIMIZATIONS -idirafter /work/build/ptvk-arm64/work/gl'" ;;
  armhf)  P=arm-linux-gnueabihf-; F="-march=armv7-a -mfpu=neon-vfpv4 -mfloat-abi=hard -mtune=cortex-a35"; X="platform=unix"; S="CPU_ARCH=aarch32"; N= ;;
  *) echo "unknown arch"; exit 2 ;;
esac
if [ $arch != x86_64 ]; then
  r=/work; mkdir -p $R/work; mountpoint -q $R/work || mount --bind $V $R/work
  for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
  run() { chroot $R /bin/bash -c "$1"; }
fi
w=$r/build/ptvk-$arch
T="CC='${P}gcc $F' CXX='${P}g++ $F' CC_AS='${P}gcc $F'"
run "cd $r/src/ptvk && ${P}gcc $F -O2 -w -s -std=gnu11 -Iinclude -o $w/ptvk_probe ptvk_probe.c ptvk_driver.c -ldl"
one() {	# id define source-folder linker extra-make
  local id=$1 def=$2 src=$3 ld=$4 mk=$5 so
  so=${id}_pixeltether_stock.so; [ $id = n64vk ] || so=${id}_pixeltether_libretro.so
  run "cd $w/work/$src && nice make -j$J $mk $T" > "$W/$src.log" 2>&1 || { echo "BUILD FAILED ($arch $id)"; grep -E "error|undefined" "$W/$src.log" | grep -v "^[a-z0-9-]*g[c+]* -o" | head; return 1; }
  # one object of all the emulator, its retro_* renamed; then ptvk in front, and only ptvk's retro_* seen from outside
  run "set -e; cd $w/work/$src; sed -n 's/^[^ ].* -o ${src%_n64}[a-z0-9_]*_libretro.so \(.*\.o\) .*/\1/p' ../$src.log | tail -1 | tr ' ' '\n' | grep '\.o\$' > ../$src.new || true; [ ! -s ../$src.new ] || mv ../$src.new ../$src.objs   # make says it only where it links
    test -s ../$src.objs
    ${P}ld -r -o ../$id.o @../$src.objs
    ${P}nm -g --defined-only ../$id.o | sed -n 's/.* \(retro_[a-z_]*\)\$/\1/p' | grep -E '^retro_(init|deinit|api_version|get_system_info|get_system_av_info|set_audio_sample|set_audio_sample_batch|set_input_poll|set_input_state|set_controller_port_device|reset|run|serialize_size|serialize|unserialize|cheat_reset|cheat_set|get_region|get_memory_data|get_memory_size|set_environment|set_video_refresh|load_game|load_game_special|unload_game)\$' | sed 's/.*/& core_&/' > ../$id.syms
    ${P}objcopy --redefine-syms=../$id.syms ../$id.o
    cd $r/src/ptvk; ${P}gcc $F -O3 -Wall -std=gnu11 -fPIC -fvisibility=hidden -Iinclude -D$def -DPTVK_PROBE_FILE='\"$w/ptvk_probe\"' -c ptvk.c -o $w/work/$id-ptvk.o
    ${P}gcc $F -O2 -Wall -std=gnu11 -fPIC -fvisibility=hidden -Iinclude -DPTVK_PROBE_FILE='\"$w/ptvk_probe\"' -c ptvk_driver.c -o $w/work/$id-driver.o
    ${P}$ld $F -shared -s -static-libgcc -static-libstdc++ -Wl,--no-undefined -Wl,--version-script=ptvk.T -o $w/$so $w/work/$id-ptvk.o $w/work/$id-driver.o $w/work/$id.o -lpthread -ldl -lrt -lm" || { echo "BUILD FAILED ($arch $id: link)"; return 1; }
  echo "BUILD OK ($arch $id) $(stat -c %s $out/$so) bytes, $(objdump -T $out/$so 2>/dev/null | grep -o 'GLIBC_[0-9.]*' | sort -Vu | tail -1)"
}
rc=0
if [ $arch != armhf ]; then one n64vk PTVK_SYS_N64 parallel_n64 g++ "$X $N HAVE_PARALLEL=0" & a=$!; fi
one psxvk PTVK_SYS_PSX swanstation gcc "-f Makefile.libretro $X $S" & b=$!
[ $arch = armhf ] || wait $a || rc=1
wait $b || rc=1
exit $rc
