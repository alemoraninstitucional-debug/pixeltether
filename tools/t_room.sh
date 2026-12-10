#!/bin/bash
# t_room.sh: phone-room loopback (server + 2/4 consoles on 127.0.0.1)
V=/root/gbl/v07; B=$V/build/pt_host-x86_64; T=$V/tmp/room; mkdir -p $T
CORE=$V/build/gpsp-x86_64/gpsp_libretro.so
for N in 16; do
  arm-none-eabi-as --defsym N=$N -o $T/m.o $V/tests/roms/siomulti.s && arm-none-eabi-ld -Ttext=0x08000000 -o $T/m.elf $T/m.o \
    && arm-none-eabi-objcopy -O binary $T/m.elf $T/siomulti$N.gba && python3 $V/tools/gba_header_fix.py $T/siomulti$N.gba
done
run() { rm -rf $T/cache; mkdir -p $T/cache; (cd $T && timeout 300 $B/room_loop $CORE $T/siomulti16.gba "$@" 2> $T/last.err | tail -3); }
runc() { rm -rf $T/cache; mkdir -p $T/cache; (cd $T && timeout 300 $B/room_core $CORE $T/siomulti16.gba "$@" 2> $T/last_core.err | tail -3); }
case "${1:-all}" in
  all)
    echo "== 2 players, D=2"; run 2 600 $T/cache --delay 2
    echo "== 4 players, D=2"; run 4 600 $T/cache --delay 2
    echo "== 2 players, corruption at frame 200 -> resync"; run 2 600 $T/cache --corrupt 200
    echo "== untrusted core (empty trust list)"; : > $T/empty.trust; run 2 60 $T/cache --trust $T/empty.trust
    echo "== room_core 2 players, D=2"; runc 2 600 $T/cache --delay 2
    echo "== room_core 4 players, D=2"; runc 4 600 $T/cache --delay 2 ;;
  core) shift; runc "$@" ;;
  *) run "$@" ;;
esac
