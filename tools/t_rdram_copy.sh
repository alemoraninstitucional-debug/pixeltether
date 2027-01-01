#!/bin/bash
# GLideN64's copies from the N64's memory with NEON against its plain C, on arm64 under QEMU. After build_ptvk.sh arm64.
set -eu
V=/root/gbl/v07; R=/opt/pt-buster; w=build/ptvk-arm64/work; mountpoint -q $R/work || mount --bind $V $R/work
chroot $R bash -c "set -e; cd /work/$w; G=parallel_n64/mupen64plus-video-gliden64/src
  A='aarch64-linux-gnu-gcc -O2 -w -march=armv8-a+crc -mtune=cortex-a35 -I'\$G' -I'\$G'/inc -Iparallel_n64/libretro-common/include -ffunction-sections -fdata-sections'
  for f in RdramToColor FrameBufferRdram; do \$A -c \$G/\$f.c -o rc-n-\$f.o; \$A -U__ARM_NEON -U__ARM_NEON__ -c \$G/\$f.c -o rc-c-\$f.o; done
  for p in c n; do for f in RdramToColor FrameBufferRdram; do aarch64-linux-gnu-objcopy --redefine-sym gli_r2c_copy_image=\${p}_gli_r2c_copy_image --redefine-sym gli_fb_rdram_copy_valid=\${p}_gli_fb_rdram_copy_valid rc-\$p-\$f.o; done; done
  \$A -Wl,--gc-sections -Wl,--allow-multiple-definition -Wl,--unresolved-symbols=ignore-all -static -o rc-test /work/tests/ptvk/rdram_copy.c rc-c-*.o rc-n-*.o"
qemu-aarch64 $V/$w/rc-test && echo "RESULT rdram_copy=PASS" || { echo "RESULT rdram_copy=FAIL"; exit 1; }
