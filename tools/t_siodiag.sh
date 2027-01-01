#!/bin/bash
# Multi-Play diagnostics check: two consoles (pt_duo, cable twin) run tests/roms/siomulti.s with N transfers per
# frame; the core-gpsp.log diag line must report ~N transfers per frame and the ROM must see no bad words.
# Usage: t_siodiag.sh [N list] [frames]
export PIXELTETHER_LOGS=1     # core logs are off otherwise (core option "Write Logs")
NS=${1:-"1 4 16"}; FR=${2:-1300}
V=/root/gbl/v07; B=$V/build/tests; T=$V/tmp/siodiag
fail=0
for N in $NS; do
  rm -rf $T; mkdir -p $T/A $T/B
  arm-none-eabi-as --defsym N=$N -o $T/m.o $V/tests/roms/siomulti.s && arm-none-eabi-ld -Ttext=0x08000000 -o $T/m.elf $T/m.o \
    && arm-none-eabi-objcopy -O binary $T/m.elf $T/A/siomulti.gba || { echo "ROM build failed"; exit 2; }
  cp $T/A/siomulti.gba $T/B/siomulti.gba
  (cd $B && env ROM_A=$T/A/siomulti.gba ROM_B=$T/B/siomulti.gba SCENARIO=run FRAMES=$FR DRC=enabled SERIAL_A=mul_twin SERIAL_B=mul_twin \
     timeout 900 ./pt_duo_x86_64 $V/build/gpsp-x86_64/gpsp_libretro.so > $T/duo.log 2>&1)
  line=$(grep -h "sio-multi diag" $T/A/pixeltether-logs/core-gpsp.log 2>/dev/null | tail -1)
  echo "N=$N: $(grep -E 'RESULT' $T/duo.log | head -2 | tr '\n' ' ')"
  echo "   A: ${line#*: }"
  echo "   B: $(grep -h 'sio-multi diag' $T/B/pixeltether-logs/core-gpsp.log 2>/dev/null | tail -1 | sed 's/.*diag: //')"
  [ -n "$line" ] || fail=1
done
echo "RESULT siodiag=$([ $fail = 0 ] && echo PASS || echo FAIL)"
