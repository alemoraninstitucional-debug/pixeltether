#!/bin/bash
# Lockstep link cores (nes/snes/neogeo): build the test ROMs + benches, run peer & phone-room scenarios.
# Usage: t_lock.sh <x86_64|arm64|room> [systems: "nes snes room"] [frames]
# Needs the stock cores in build/ptlock-<arch>/stock (fceumm_libretro.so, snes9x_libretro.so; local builds,
# never shipped). Neo Geo has no free test content (BIOS): only the missing-BIOS notice is checked.
if [ "${1:-}" = "room" ]; then
  ARCH=x86_64; SYSTEMS="room"; FR=${2:-600}
else
  ARCH=${1:-x86_64}; SYSTEMS=${2:-"nes snes room"}; FR=${3:-600}
fi
V=/root/gbl/v07; B=$V/build/ptlock-$ARCH
case $ARCH in
  x86_64) RUN=""; CC=gcc ;;
  arm64)  RUN="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu" ;;
  *) echo "bad arch"; exit 2 ;;
esac
mkdir -p $B/roms
python3 $V/tests/ptlock/gen_lock_roms.py $B/roms >/dev/null || exit 2
if [ $ARCH = x86_64 ]; then
  gcc -O2 -Wall -I$V/src/ptlock -o $B/lock_duo $V/tests/ptlock/lock_duo.c -ldl || exit 2
  P=$V/src/pt_host
  gcc -O2 -Wall -std=gnu11 -I$P/include -o $B/lock_room $V/tests/ptlock/lock_room.c \
    $P/src/server.c $P/src/client.c $P/src/proto.c $P/src/crypto.c $P/src/pair.c \
    $P/src/trust.c $P/src/linked.c $P/src/coro.c $P/src/coro_switch.S -ldl -lpthread || exit 2
fi
fail=0
for s in $SYSTEMS; do
  case $s in nes) rom=lock_test.nes ;; snes) rom=lock_test.sfc ;; *) continue ;; esac
  echo "== $s run"
  o=$(cd $B && env CORE=$B/${s}_pixeltether_libretro.so ROM_A=$B/roms/$rom ROM_B=$B/roms/$rom STOCK=$B/stock \
      WORK=/tmp/ld_${s}_$ARCH FRAMES=$FR timeout 900 $RUN $B/lock_duo 2>&1)
  echo "$o" | grep -E "^(ok|FAIL|RESULT|before)"
  grep -q "RESULT run=PASS" <<<"$o" || fail=1
done
if [[ " $SYSTEMS " == *" nes "* ]]; then
  echo "== nes diffrom"
  o=$(cd $B && env CORE=$B/nes_pixeltether_libretro.so ROM_A=$B/roms/lock_test.nes ROM_B=$B/roms/lock_test_b.nes \
      STOCK=$B/stock WORK=/tmp/ld_diff_$ARCH SCENARIO=diffrom timeout 300 $RUN $B/lock_duo 2>&1)
  echo "$o" | grep -E "^(ok|FAIL|RESULT)"; grep -q "RESULT diffrom=PASS" <<<"$o" || fail=1
  echo "== nes menu"
  o=$(cd $B && env CORE=$B/nes_pixeltether_libretro.so ROM_A=$B/roms/lock_test.nes ROM_B=$B/roms/lock_test.nes       STOCK=$B/stock WORK=/tmp/ld_menu_$ARCH SCENARIO=menu timeout 300 $RUN $B/lock_duo 2>&1)
  echo "$o" | grep -E "^(ok|FAIL|RESULT)"; grep -q "RESULT menu=PASS" <<<"$o" || fail=1
  echo "== nes nostock"
  mkdir -p /tmp/ld_empty_stock
  o=$(cd $B && env CORE=$B/nes_pixeltether_libretro.so ROM_A=$B/roms/lock_test.nes ROM_B=$B/roms/lock_test.nes \
      STOCK=/tmp/ld_empty_stock WORK=/tmp/ld_nostock_$ARCH SCENARIO=nostock timeout 120 $RUN $B/lock_duo 2>&1)
  echo "$o" | grep -E "^(ok|FAIL|RESULT)"; grep -q "RESULT nostock=PASS" <<<"$o" || fail=1
  echo "== nes slow (1.25x = 21ms + 8ms jitter)"
  o=$(cd $B && env CORE=$B/nes_pixeltether_libretro.so ROM_A=$B/roms/lock_test.nes ROM_B=$B/roms/lock_test.nes \
      STOCK=$B/stock WORK=/tmp/ld_slow_$ARCH SCENARIO=slow FRAMES=180 PACE_US=16640 SLOW_SIDE=1 SLOW_MS=21 JITTER_MS=8 timeout 300 $RUN $B/lock_duo 2>&1)
  echo "$o" | grep -E "^(ok|FAIL|RESULT)"; grep -q "RESULT slow=PASS" <<<"$o" || fail=1
fi
if [[ " $SYSTEMS " == *" neogeo "* ]]; then
  # No free Neo Geo content exists (the BIOS is copyrighted): the Neo Geo build runs here with the NES stock core
  # standing in for fbneo, which checks its BIOS handling (missing / different / same neogeo.zip) and the link.
  SNG=/tmp/ld_stock_ng_$ARCH; mkdir -p $SNG; cp $B/stock/fceumm_libretro.so $SNG/fbneo_libretro.so
  ng() { (cd $B && env CORE=$B/neogeo_pixeltether_libretro.so ROM_A=$B/roms/lock_test.nes ROM_B=$B/roms/lock_test.nes       STOCK=$SNG WORK=/tmp/ld_ng_$1_$ARCH SCENARIO=$1 FRAMES=300 "${@:2}" timeout 300 $RUN $B/lock_duo 2>&1); }
  for sc in nobios biosdiff run; do
    echo "== neogeo $sc"
    case $sc in
      nobios) o=$(ng nobios) ;;
      biosdiff) o=$(ng biosdiff BIOS_A=bios-one BIOS_B=bios-two) ;;
      run) o=$(ng run BIOS_A=bios-same BIOS_B=bios-same) ;;
    esac
    echo "$o" | grep -E "^(ok|FAIL|RESULT)"; grep -q "RESULT $sc=PASS" <<<"$o" || fail=1
  done
fi
if [[ " $SYSTEMS " == *" room "* ]]; then
  echo "== nes room (phone lockstep)"
  rm -rf /tmp/lr_$ARCH
  o=$(cd $B && timeout 300 $RUN $B/lock_room $B/nes_pixeltether_libretro.so \
      $B/roms/lock_test.nes $B/roms/lock_test_b.nes $B/stock /tmp/lr_$ARCH $FR 2>/tmp/lr_${ARCH}.err)
  rc=$?
  echo "$o" | grep -E "^(ok|FAIL|RESULT|before)"
  if [ $rc != 0 ]; then fail=1; fi
  for sc in 2p restore full diffrom wrongsys resync; do
    grep -q "RESULT lock_room_${sc}=PASS" <<<"$o" || fail=1
  done
  if [ $fail != 0 ] && [ -s /tmp/lr_${ARCH}.err ]; then tail -30 /tmp/lr_${ARCH}.err; fi
fi
echo "RESULT lock_$ARCH=$([ $fail = 0 ] && echo PASS || echo FAIL)"
