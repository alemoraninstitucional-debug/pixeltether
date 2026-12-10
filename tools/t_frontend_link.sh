#!/bin/bash
# Two instances of the generic frontend (pt_frontend.c) + the phone link agent (pt_netlink.c) on 127.0.0.2 / 127.0.0.3:
# they pair over UDP 47771 (PTC7), publish link.sock, and the real x86_64 Gambatte core links through the frontend
# (R2) exactly as on two consoles. Needs build/gambatte-x86_64 (tools/build_gambatte.sh x86_64). RESULT lines.
V=/root/gbl/v07; B=$V/build/fe-test; P=$V/src/pt_host; mkdir -p $B
CORE=$V/build/gambatte-x86_64/gambatte_pixeltether_libretro.so
[ -f $CORE ] || { echo "RESULT fe_link=FAIL (no $CORE)"; exit 1; }
gcc -O2 -Wall -Wno-unused-result -I$P/adapters/libretro -I$P/include -o $B/pt_fe_link_test $V/tests/pt_fe_link_test.c \
    $P/adapters/libretro/pt_frontend.c $P/adapters/libretro/pt_netlink.c $P/src/crypto.c $P/src/pair.c -ldl -pthread 2>&1 | grep -v "pt_hex\|pt_sha256.h\|crypto.c\|\^~\|^ *[0-9]* |"
[ -x $B/pt_fe_link_test ] || { echo "RESULT fe_link=FAIL (build)"; exit 1; }
python3 $V/tests/gambatte/gen_link_roms.py $B/gbroms >/dev/null || exit 2
START=$(python3 -c 'import time; print(time.time() + 8)')
SECS=${SECS:-14}
$B/pt_fe_link_test $CORE $B/gbroms/link_master.gb $B/w_link_host host 127.0.0.2 127.0.0.3 47771 $START $SECS phone_host > $B/link_host.out 2>&1 &
H=$!
$B/pt_fe_link_test $CORE $B/gbroms/link_slave.gb $B/w_link_guest guest 127.0.0.3 127.0.0.2 47771 $START $SECS phone_guest > $B/link_guest.out 2>&1 &
G=$!
rc=0
wait $H || rc=1
wait $G || rc=1
cat $B/link_host.out $B/link_guest.out | grep -E "^(RESULT|FAIL)"
exit $rc
