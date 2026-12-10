#!/bin/bash
# Phone link agent (src/pt_host/adapters/libretro/pt_netlink.c) on a PC: unit test on loopback (psk vs net_wfd.py,
# pairing, link.sock read by the cores' own pt_linkinfo.h), then the agent as the guest of the REAL backend/linkd.py.
# Prints RESULT lines; exit 0 = all PASS.
V=/root/gbl/v07; B=$V/build/netlink-test; P=$V/src/pt_host; mkdir -p $B
CF="-O2 -g -Wall -Wextra -Wno-unused-parameter -std=gnu11 -I$P/include -I$P/adapters/libretro -I$V/src/gpsp/libretro"
SRC="$P/adapters/libretro/pt_netlink.c $P/src/crypto.c $P/src/pair.c"
gcc $CF -o $B/pt_netlink_test $V/tests/pt_netlink_test.c $SRC -pthread || { echo "RESULT build=FAIL"; exit 1; }
gcc $CF -o $B/pt_nl_peer $V/tests/pt_nl_peer.c $SRC -pthread || { echo "RESULT build=FAIL"; exit 1; }
rc=0
$B/pt_netlink_test || rc=1
if [ -f $V/tests/pt_netlink_linkd.py ]; then python3 -I $V/tests/pt_netlink_linkd.py $B/pt_nl_peer || rc=1; fi
exit $rc
