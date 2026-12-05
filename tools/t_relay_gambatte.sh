#!/bin/bash
# Gambatte link through the userspace USB relay, end to end.  Usage: t_relay_gambatte.sh [x86_64|arm64|armhf]
#   console A = netns ptrelA (gb_duo child A + relay --host), console B = netns ptrelB (child B + relay --device)
#   The relays talk over a Unix SOCK_SEQPACKET socket (stand-in for the USB bulk pipes); both consoles use
#   local_ip 127.77.0.1 / peer_ip 127.77.0.2 and "usb_via": "relay" in status.json, as linkd writes them.
# Scenarios: relay        = Direct Link Auto (pt_directlink.cpp, authenticated pt7 session)
#            relay_manual = classic Network Server/Client (net_serial.cpp): needs the local_ip bind of relay mode
ARCH=${1:-x86_64}; TC=${TOOLCHAIN:-host}
V=/root/gbl/v07; T=$V/tmp/relay-e2e-gb-$ARCH; mkdir -p $T
cleanup() { kill $RA $RB 2>/dev/null; wait $RA $RB 2>/dev/null; ip netns del ptrelA 2>/dev/null; ip netns del ptrelB 2>/dev/null; }
trap cleanup EXIT
for n in ptrelA ptrelB; do ip netns del $n 2>/dev/null; ip netns add $n || exit 2; ip -n $n link set lo up; done
S=$T/bulk.sock
ip netns exec ptrelA python3 $V/tools/relay_side.py --sock $S --listen --host --seconds 900 > $T/relayA.log 2>&1 & RA=$!
sleep 0.5
ip netns exec ptrelB python3 $V/tools/relay_side.py --sock $S --connect --device --seconds 900 > $T/relayB.log 2>&1 & RB=$!
for i in $(seq 100); do grep -q "RELAY READY" $T/relayA.log && grep -q "RELAY READY" $T/relayB.log && break; sleep 0.1; done
grep -q "RELAY READY" $T/relayA.log && grep -q "RELAY READY" $T/relayB.log || { echo "FAIL: relays did not pair"; exit 1; }
echo "ok:   relays paired"
TOOLCHAIN=$TC bash $V/tools/t_gambatte.sh $ARCH relay relay_manual
rc=$?
kill -TERM $RA $RB; wait $RA $RB 2>/dev/null
grep "RELAY STATS" $T/relayA.log | cut -c1-300
exit $rc
