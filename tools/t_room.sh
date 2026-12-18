#!/bin/bash
# t_room.sh: phone-room loopback (server + 2/4 consoles on 127.0.0.1)
V=/root/gbl/v07; B=$V/build/pt_host-x86_64; T=$V/tmp/room; mkdir -p $T
CORE=$V/build/gpsp-x86_64/gpsp_libretro.so
for N in 16 8; do
  arm-none-eabi-as --defsym N=$N -o $T/m.o $V/tests/roms/siomulti.s && arm-none-eabi-ld -Ttext=0x08000000 -o $T/m.elf $T/m.o \
    && arm-none-eabi-objcopy -O binary $T/m.elf $T/siomulti$N.gba && python3 $V/tools/gba_header_fix.py $T/siomulti$N.gba
done
run() { rm -rf $T/cache; mkdir -p $T/cache; (cd $T && timeout 300 $B/room_loop $CORE $T/siomulti16.gba "$@" 2> $T/last.err | tail -3); }
runc() { rm -rf $T/cache; mkdir -p $T/cache; (cd $T && timeout 300 $B/room_core $CORE $T/siomulti16.gba "$@" 2> $T/last_core.err | tail -3); }
runl() { rm -rf $T/cache; mkdir -p $T/cache; (cd $T && timeout 300 $B/room_local $CORE $T/siomulti16.gba "$@" 2> $T/last_local.err | tail -4); }
sess() { rm -rf $T/sess; mkdir -p $T/sess; timeout 280 $B/room_sess $T/sess 2> $T/last_sess.err | tail -3; }
sec() { rm -rf $T/sec; mkdir -p $T/sec; timeout 120 $B/room_sec $T/sec 2> $T/last_sec.err | tail -12; }
udp() {   # PTU1: inputs and transcripts by UDP only (no TCP copies), 30% of the datagrams lost both ways
  rm -rf $T/cache; mkdir -p $T/cache
  (cd $T && PTH_TEST_NO_TCP_INPUT=1 PTH_TEST_NO_TCP_TRANSCRIPT=1 PTH_TEST_UDP_LOSS=30 timeout 200 $B/room_loop $CORE $T/siomulti16.gba 2 600 $T/cache --delay 2 2> $T/last_udp.err | tail -1)
  grep -q "UDP side channel up" $T/last_udp.err || echo "RESULT room_udp=FAIL (no UDP side channel)"
}
relisten() { timeout 60 $B/room_relisten 2> $T/last_relisten.err | tail -1; }
lockstep() {
  rm -rf $T/ls; mkdir -p $T/ls
  python3 $V/tests/ptlock/gen_lock_roms.py $T/ls/roms >/dev/null
  timeout 240 $B/room_lockstep $V/build/ptlock-x86_64/stock/fceumm_libretro.so $T/ls/roms/lock_test.nes $T/ls 2> $T/last_lockstep.err
}
serial() {
  rm -rf $T/ser; mkdir -p $T/ser
  GBCORE=$V/build/gambatte-x86_64/gambatte_pixeltether_libretro.so
  if [ ! -f "$GBCORE" ] \
     || [ "$V/tools/build_gambatte.sh" -nt "$GBCORE" ] \
     || [ "$V/src/gambatte/libgambatte/libretro/pt_directlink.cpp" -nt "$GBCORE" ] \
     || [ "$V/src/gambatte/libgambatte/libretro/pt_directlink.h" -nt "$GBCORE" ] \
     || [ "$V/src/gambatte/libgambatte/libretro/pt_linkinfo.h" -nt "$GBCORE" ] \
     || [ "$V/src/gambatte/libgambatte/libretro/libretro.cpp" -nt "$GBCORE" ] \
     || [ "$V/src/pt_host/src/client.c" -nt "$GBCORE" ] \
     || [ "$V/src/pt_host/include/pth_client.h" -nt "$GBCORE" ] \
     || [ "$V/src/pt_host/include/pth_proto.h" -nt "$GBCORE" ]; then
    bash "$V/tools/build_gambatte.sh" x86_64 >/dev/null || { tail -20 "$V/logs/gambatte-build-x86_64.log" >&2; echo "RESULT serial_build=FAIL"; return 1; }
  fi
  python3 "$V/tests/gambatte/gen_link_roms.py" "$T/ser/roms" >/dev/null
  timeout 240 "$B/room_serial" "$GBCORE" "$T/ser/roms" "$T/ser" 2> "$T/last_serial.err"
}
join() { (cd $T && timeout 120 $B/room_join $CORE $T/siomulti16.gba 2> $T/last_join.err | tail -1); }
netlink() {
  rm -rf $T/nl; mkdir -p $T/nl
  GBCORE=$V/build/gambatte-x86_64/gambatte_pixeltether_libretro.so
  if [ -f "$GBCORE" ] && [ -f "$V/tests/gambatte/gen_link_roms.py" ]; then
    python3 $V/tests/gambatte/gen_link_roms.py $T/nl/gbroms >/dev/null
    timeout 120 $B/room_netlink self $CORE $T/siomulti16.gba $T/nl $GBCORE $T/nl/gbroms/link_master.gb $T/nl/gbroms/link_slave.gb
  else
    timeout 120 $B/room_netlink self $CORE $T/siomulti16.gba $T/nl
  fi
  python3 -I $V/tests/pt_netlink_console_py.py $B/room_netlink
}
case "${1:-all}" in
  all)
    echo "== 2 players, D=2"; run 2 600 $T/cache --delay 2
    echo "== 4 players, D=2"; run 4 600 $T/cache --delay 2
    echo "== 2 players, corruption at frame 200 -> resync"; run 2 600 $T/cache --corrupt 200
    echo "== untrusted core (empty trust list)"; : > $T/empty.trust; run 2 60 $T/cache --trust $T/empty.trust
    echo "== room_core 2 players, D=2"; runc 2 600 $T/cache --delay 2
    echo "== room_core 4 players, D=2"; runc 4 600 $T/cache --delay 2
    echo "== room_core frame-0 siomulti IDs/connected (2, 3, 4 players)"; runc 2 180 $T/cache --delay 2 --boot; runc 3 180 $T/cache --delay 2 --boot; runc 4 180 $T/cache --delay 2 --boot
    echo "== room_core slow console + jitter (1.5x frame + 30ms jitter, D=2)"; runc 2 180 $T/cache --delay 2 --boot --slow 1:25 --jitter 30
    echo "== room_core bench (link overhead + 1.25x slow peer + jitter)"; runc 2 300 $T/cache --delay 2 --bench; runc 2 180 $T/cache --delay 2 --boot --slow 1:21 --jitter 8 --bench
    echo "== room_core frame-0 corruption at frame 100 -> resync"; runc 2 240 $T/cache --delay 2 --boot --corrupt 100
    echo "== room_local: phone player + 1 console, D=2"; runl 1 600 $T/cache --delay 2
    echo "== room_local: phone player + 3 consoles, D=2"; runl 3 600 $T/cache --delay 2
    echo "== room_local: phone player + 1 console, paced real-time pad"; runl 1 400 $T/cache --delay 2 --paced
    echo "== room_local: phone player + 2 consoles, frame-0 paced + slow jittery console"; runl 2 400 $T/cache --delay 2 --boot --paced --slow 1:25 --jitter 30
    echo "== room_local: phone alone (Start with nobody else), phone = Player 1"; runl 0 400 $T/cache --delay 2
    echo "== room_core: DIFFERENT games (siomulti N=16 / N=8), 2 players"; runc 2 600 $T/cache --delay 2 --rom2 $T/siomulti8.gba
    echo "== room_core: different games, 4 players"; runc 4 600 $T/cache --delay 2 --rom2 $T/siomulti8.gba
    echo "== room_core: ONE console, phone not playing (unconnected cable), D=2"; runc 1 600 $T/cache --delay 2
    echo "== room_sess: pairing reuse, refusals with reasons, 32 MiB upload, different games, slot 0, no solo console"; sess
    echo "== room_sec: security review regression suite (findings 1-9)"; sec
    echo "== room_netlink: @pixeltether-link + real cores + PTC7 pairing vs net_pair.py/linkd.py"; netlink
    echo "== room_join: a phone joins another phone's game room (NetLink guest + in-app gpSP)"; join
    echo "== room_relisten: the game port comes back after the system kills its listener"; relisten
    echo "== room_udp: PTU1 only (no TCP copies), 30% datagram loss both ways"; udp
    echo "== room_lockstep: multi-system lockstep server (NES 2P, caps, ROM mismatch, UDP loss, resync, N64 4P)"; lockstep
    echo "== room_serial: GB/GBC phone room serial relay (2P different ROMs, IR, room full, wrong system, local key)"; serial ;;
  lockstep) lockstep ;;
  serial) serial ;;
  udp) udp ;;
  relisten) relisten ;;
  netlink) netlink ;;
  join) join ;;
  sess) sess ;;
  sec) sec ;;
  single) echo "== room_core: ONE console alone, D=2"; runc 1 600 $T/cache --delay 2
          echo "== room_core: ONE console alone, corruption at 200 -> resync"; runc 1 600 $T/cache --corrupt 200 ;;
  solo) runl 0 400 $T/cache --delay 2 ;;
  diff) echo "== different games, 2 players"; runc 2 600 $T/cache --delay 2 --rom2 $T/siomulti8.gba
        echo "== different games, 4 players"; runc 4 600 $T/cache --delay 2 --rom2 $T/siomulti8.gba ;;
  mixed)   # consoles on two official builds in one room: published 2.0.0 (build/x86-twins) + the current build
    OLD=$V/build/x86-twins/gpsp-2.0.0-d1405bc3116f-x86_64.so
    echo "== mixed room: console 1 = current, console 2 = 2.0.0 (both trusted + bundled by the server)"
    runc 2 600 $T/cache --delay 2 --core2 $OLD
    echo "== mixed room, 4 players (current,2.0.0,current,2.0.0)"
    runc 4 600 $T/cache --delay 2 --core2 $OLD
    echo "== mixed room, 2.0.0 not trusted -> its console must be REFUSED"
    BCUR=$(strings -a $CORE | grep -m1 -E '^gpsp [0-9.]+ src:[0-9a-f]{12}$'); BOLD=$(strings -a $OLD | grep -m1 -E '^gpsp [0-9.]+ src:[0-9a-f]{12}$')
    echo "$(sha256sum $CORE | cut -c1-64) $(stat -c %s $CORE) 2 x86_64 $BCUR" > $T/cur.trust
    runc 2 60 $T/cache --delay 2 --core2 $OLD --trust $T/cur.trust ;;
  local) shift; runl "$@" ;;
  core) shift; runc "$@" ;;
  *) run "$@" ;;
esac
