#!/bin/bash
# Headless test of the generic libretro frontend (pt_frontend.c) with the x86_64 gpSP and Gambatte builds on the repo's
# test ROMs. Prints RESULT lines. Needs build/gpsp-x86_64, build/gambatte-x86_64 and build/tests (tools/build_tests.sh).
V=/root/gbl/v07; B=$V/build/fe-test; mkdir -p $B
gcc -O2 -Wall -I$V/src/pt_host/adapters/libretro -I$V/src/pt_host/include -o $B/pt_fe_test $V/tests/pt_fe_test.c \
    $V/src/pt_host/adapters/libretro/pt_frontend.c -ldl -pthread || { echo "RESULT build=FAIL"; exit 1; }
python3 $V/tests/gambatte/gen_link_roms.py $B/gbroms >/dev/null || exit 2
GBA=$V/build/tests/a/linkkeys_a.gba
[ -f $GBA ] || { bash $V/tools/build_tests.sh >/dev/null 2>&1; }
rc=0
$B/pt_fe_test $V/build/gpsp-x86_64/gpsp_libretro.so $GBA 600 $B/w_gpsp gpsp_gba | grep -E "^(RESULT|FAIL|video|core options|thread|audio_pacing|sram)" || rc=1
for r in link_master.gb ir_tx.gbc; do
  [ -f $B/gbroms/$r ] || continue
  $B/pt_fe_test $V/build/gambatte-x86_64/gambatte_pixeltether_libretro.so $B/gbroms/$r 600 $B/w_gb_$r gambatte_${r%%.*} | grep -E "^(RESULT|FAIL|video|core options|thread|audio_pacing|sram)" || rc=1
done
# lock cores (NES, SNES) through the same frontend, stock core from build/ptlock-x86_64/stock
L=$V/build/ptlock-x86_64
for sc in "nes lock_test.nes" "snes lock_test.sfc"; do
  set -- $sc
  [ -f $L/roms/$2 ] || continue
  PTL_STOCK_DIR=$L/stock $B/pt_fe_test $L/$1_pixeltether_libretro.so $L/roms/$2 300 $B/w_lock_$1 lock_$1 | grep -E "^(RESULT|FAIL|video|core options|thread|audio_pacing|sram)" || rc=1
done
exit $rc
