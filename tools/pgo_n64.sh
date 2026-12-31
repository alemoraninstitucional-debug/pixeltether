#!/bin/bash
# pgo_n64.sh <folder of N64 games> [frames=900] [jobs=8]: plays your games on a counting arm64 build, under QEMU and on a Vulkan driver
# that draws nothing (tools/pgo/nullvk.c), and writes what runs often to src/ptvk/pgo/n64-arm64.tgz, which build_ptvk.sh builds with.
# Of the games only counts get there: how many times each piece of the emulator ran, all games together.
set -eu
exec < /dev/null
V=/root/gbl/v07; R=/opt/pt-buster; G=$(realpath "$1"); FR=${2:-900}; J=${3:-8}; L=$R/usr/aarch64-linux-gnu; export FR L V
cd $V; PTVK_PGO=gen bash tools/build_ptvk.sh arm64 | grep n64vk
export B=$V/build/ptvk-arm64-gen O=$V/build/pgo-n64; rm -rf "$O"; mkdir -p "$O"; E=/work/build/ptvk-arm64-gen/work/parallel_n64
chroot $R bash -c "cd /work/build/pgo-n64; aarch64-linux-gnu-gcc -O2 -w -shared -fPIC -I/work/src/ptvk/include -o nullvk.so /work/tools/pgo/nullvk.c
  aarch64-linux-gnu-gcc -O2 -w -rdynamic -I$E/libretro-common/include -I$E/mupen64plus-video-gliden64/src -o lrhost $E/tools/lrhost.c $E/libretro-common/features/features_cpu.c $E/libretro-common/compat/compat_strl.c -ldl -lm -lpthread"
export IN=$(python3 -c "print(','.join(f'{f}-{f+6}:{[3,0,8,3][i%4]}' for i,f in enumerate(range(300,9000,45))))")	# Start and A, now and then
one() { local n; n=$(basename "$1"); n=${n%.*}-$2; mkdir -p "$O/gc-$n" "$O/sys-$n"
  GCOV_PREFIX="$O/gc-$n" NULLVK_PROBE=1 PTVK_DRIVER=$O/nullvk.so PTVK_PRESENT=own LRHOST_DRAW_FROM=99999 LRHOST_SYSTEM_DIR="$O/sys-$n" LRHOST_INPUT=$IN QEMU_LD_PREFIX=$L \
    timeout 600 qemu-aarch64 -L $L "$O/lrhost" $B/n64vk_pixeltether_stock.so "$1" $FR parallel-n64-pixeltether-mode=$2 parallel-n64-pixeltether-pace=disabled > "$O/$n.log" 2>&1 || echo "$n: ended with $?"; }
export -f one
find -L "$G" -maxdepth 1 -type f -regex '.*\.[nzv]64' -print0 | xargs -0 -P $J -I{} bash -c 'one "{}" fast; one "{}" balanced'
I=$(cd "$O" && find gc-* -type d -name parallel_n64 | head -1); I=${I#*/}
cp tools/pgo_merge.sh "$O/"; mkdir -p src/ptvk/pgo; chroot $R bash /work/build/pgo-n64/pgo_merge.sh aarch64-linux-gnu-gcov-tool /work/build/pgo-n64 "$I" /work/build/pgo-n64/n64-arm64.tgz
cp "$O/n64-arm64.tgz" src/ptvk/pgo/
