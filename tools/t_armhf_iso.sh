#!/bin/bash
B=/root/gbl/v07/build; L=/root/gbl/v07/logs/t_sec; cd $B/tests
run() { local name=$1; shift; local out; out=$(env PIXELTETHER_DEBUG=1 "$@" 2>&1); local rc=$?
  echo "$out" > $L/$name.log; echo "$name exit=$rc $(echo "$out" | grep -E '^RESULT' | tr '\n' ' ')"; }
run armhf_nopark_g239 PIXELTETHER_PARK=0 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=enabled timeout 900 qemu-arm -L /usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so
run armhf_park_interp PROC=1 SCENARIO=reconnect FRAMES=600 DRC=disabled timeout 900 qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so
