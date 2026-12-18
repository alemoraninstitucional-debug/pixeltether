#!/bin/bash
# t_tx.sh [players list] [N list] [frames] [extra args]: transcript exactness (host copies vs replay copies)
V=/root/gbl/v07; B=$V/build/pt_host-x86_64; T=$V/tmp/tx; mkdir -p $T
PL=${1:-"2 4"}; NS=${2:-"1 4 16 64"}; FR=${3:-600}; shift 3 2>/dev/null; EXTRA="$*"
sed -i 's/static void log##i(/static void lrlog##i(/; s/lr_logf(cur\[i\], "%s", b); }  /lr_logf(cur[i], "%s", b); }  /' $V/src/pt_host/adapters/libretro/pth_libretro.c
sed -i 's/= { log0, log1, log2, log3, log4, log5, log6, log7 }/= { lrlog0, lrlog1, lrlog2, lrlog3, lrlog4, lrlog5, lrlog6, lrlog7 }/' $V/src/pt_host/adapters/libretro/pth_libretro.c
for N in $NS; do
  arm-none-eabi-as --defsym N=$N -o $T/m$N.o $V/tests/roms/siomulti.s && arm-none-eabi-ld -Ttext=0x08000000 -o $T/m$N.elf $T/m$N.o \
    && arm-none-eabi-objcopy -O binary $T/m$N.elf $T/siomulti$N.gba || { echo "ROM build failed"; exit 2; }
done
for P in $PL; do for N in $NS; do
  echo "== players=$P N=$N $EXTRA"
  (cd $T && timeout 600 $B/tx_exact $V/build/gpsp-x86_64/gpsp_libretro.so $T/siomulti$N.gba $P $FR $EXTRA 2>&1 | tail -3)
done; done
