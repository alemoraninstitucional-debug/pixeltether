#!/bin/bash
# gpSP link through the userspace USB relay, end to end.  Usage: t_relay_gpsp.sh [x86_64|arm64|armhf]
# (arm64/armhf: the release core + test frontend under QEMU user mode on the glibc 2.28 sysroot)
#   console A = netns ptrelA (pt_duo process A + relay --host)
#   console B = netns ptrelB (pt_duo process B + relay --device)
# The two relays talk over a Unix SOCK_SEQPACKET socket (stand-in for the USB bulk pipes). Both consoles
# use the real addresses local_ip=127.77.0.1 / peer_ip=127.77.0.2 from a status.json, exactly like linkd
# writes them in relay mode. B has no ROM of its own: the ROM transfer also crosses the relay.
ARCH=${1:-x86_64}
V=/root/gbl/v07; B=$V/build; T=$V/tmp/relay-e2e-$ARCH
case $ARCH in
  x86_64) RUN="" ;;
  arm64)  RUN="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu" ;;
  armhf)  RUN="qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf" ;;
  *) echo "bad arch"; exit 2 ;;
esac
rm -rf $T; mkdir -p $T
fail=0
cleanup() {
  kill $RA $RB 2>/dev/null; wait $RA $RB 2>/dev/null
  ip netns del ptrelA 2>/dev/null; ip netns del ptrelB 2>/dev/null
}
trap cleanup EXIT
for n in ptrelA ptrelB; do ip netns del $n 2>/dev/null; ip netns add $n || exit 2; ip -n $n link set lo up; done
cat > $T/status.json <<EOF
{"state": "connected", "transport": "usb", "usb_via": "relay", "role": "host", "local_ip": "127.77.0.1", "peer_ip": "127.77.0.2", "qos": false}
EOF
S=$T/bulk.sock
ip netns exec ptrelA python3 $V/tools/relay_side.py --sock $S --listen --host --seconds 400 > $T/relayA.log 2>&1 & RA=$!
sleep 0.5
ip netns exec ptrelB python3 $V/tools/relay_side.py --sock $S --connect --device --seconds 400 > $T/relayB.log 2>&1 & RB=$!
for i in $(seq 100); do grep -q "RELAY READY" $T/relayA.log && grep -q "RELAY READY" $T/relayB.log && break; sleep 0.1; done
grep -q "RELAY READY" $T/relayA.log && grep -q "RELAY READY" $T/relayB.log && echo "ok:   relays paired" || { echo "FAIL: relays did not pair"; cat $T/relay*.log; exit 1; }
cd $B/tests || exit 2
run() {  # extra env...
  env "$@" PT_MUOS_TEST=1 PT_NETNS_B=ptrelB PIXELTETHER_STATUS=$T/status.json PROC=1 SCENARIO=run FRAMES=${FRAMES:-300} DRC=disabled \
    timeout 600 ip netns exec ptrelA $RUN ./pt_duo_$ARCH $B/gpsp-$ARCH/gpsp_libretro.so 2>&1
}
o=$(run); echo "$o" > $T/duo1.log
if grep -q "RESULT run=PASS" <<<"$o"; then echo "ok:   gpSP linked through the relay (RESULT run=PASS)"; else echo "FAIL: gpSP run via relay"; fail=1; fi
if grep -qE "Receiving game from the other console|Sending game" <<<"$o"; then echo "ok:   ROM transfer crossed the relay"; else echo "FAIL: no ROM transfer message"; fail=1; fi
grep -E "RESULT|accepted session|connected session" <<<"$o" | head -5
o=$(run SHARE=false); echo "$o" > $T/duo2.log
if grep -q "RESULT link=FAIL" <<<"$o" && grep -q "not available on this console" <<<"$o"; then echo "ok:   SHARE=false still refuses (behaviour unchanged)"; else echo "FAIL: SHARE=false"; fail=1; fi
kill -TERM $RA $RB; wait $RA $RB 2>/dev/null
grep "RELAY STATS" $T/relayA.log $T/relayB.log | cut -c1-400
exit $fail
