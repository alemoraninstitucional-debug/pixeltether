#!/bin/bash
# rsp-hle's NEON mixers against their C, on arm64 under QEMU. After build_ptvk.sh arm64.
set -eu
V=/root/gbl/v07; R=/opt/pt-buster; w=build/ptvk-arm64/work; mountpoint -q $R/work || mount --bind $V $R/work
chroot $R bash -c "set -e; cd /work/$w; D=parallel_n64/mupen64plus-rsp-hle/src
  A='aarch64-linux-gnu-gcc -O2 -w -march=armv8-a+crc -mtune=cortex-a35 -I'\$D' -Iparallel_n64/libretro-common/include -Iparallel_n64/mupen64plus-core/src/api -Iparallel_n64/Graphics/RDP -Iparallel_n64'
  for p in c n; do x=; [ \$p = n ] || x=-DPT_ALIST_PLAIN; for f in alist audio resample_hq hle_memory; do \$A \$x -c \$D/\$f.c -o al-\$p-\$f.o; done
    aarch64-linux-gnu-ld -r -o al-\$p.o al-\$p-alist.o al-\$p-audio.o al-\$p-resample_hq.o al-\$p-hle_memory.o
    aarch64-linux-gnu-nm --defined-only -g al-\$p.o | sed -n 's/.* [A-Z] \(.*\)/\1 '\$p'_\1/p' > al-\$p.syms; echo HleWarnMessage \${p}_HleWarnMessage >> al-\$p.syms; aarch64-linux-gnu-objcopy --redefine-syms=al-\$p.syms al-\$p.o; done
  \$A -o alist-test /work/tests/ptvk/alist_neon.c al-c.o al-n.o -lm"
o=$(qemu-aarch64 -L $R/usr/aarch64-linux-gnu $V/$w/alist-test) && r=PASS || r=FAIL
echo "$o"; echo "RESULT alist=$r"; [ $r = PASS ]
