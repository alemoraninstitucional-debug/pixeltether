#!/bin/bash
# GLideN64's NEON maths against its C, on arm64 under QEMU. After build_ptvk.sh arm64.
set -eu
V=/root/gbl/v07; R=/opt/pt-buster; w=build/ptvk-arm64/work; mountpoint -q $R/work || mount --bind $V $R/work
chroot $R bash -c "set -e; cd /work/$w; G=parallel_n64/mupen64plus-video-gliden64/src
  A='aarch64-linux-gnu-gcc -O2 -w -march=armv8-a+crc -mtune=cortex-a35 -D__NEON_OPT -I'\$G' -I'\$G'/inc -Iparallel_n64/libretro-common/include'
  \$A -c \$G/3DMath.c -o neon-c.o; \$A -c \$G/Neon/3DMathNeon.c -o neon-n.o
  for p in c n; do aarch64-linux-gnu-objcopy --prefix-symbols=\${p}_ neon-\$p.o; for f in memcpy sqrtf; do aarch64-linux-gnu-objcopy --redefine-sym \${p}_\$f=\$f neon-\$p.o; done; done
  \$A -o neon-test /work/tests/ptvk/neon_math.c neon-c.o neon-n.o -lm"
o=$(qemu-aarch64 -L $R/usr/aarch64-linux-gnu $V/$w/neon-test); echo "$o"
grep -q "zero vectors not left at zero: 0" <<<"$o" && ! grep -qE "worst error ([0-9.]+e-0[0-4]|-?nan)" <<<"$o" && echo "RESULT neon=PASS" || { echo "RESULT neon=FAIL"; exit 1; }
