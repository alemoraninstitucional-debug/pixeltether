#!/bin/bash
# utun end to end: a console WITHOUT TUN (userspace TCP/IP, net_utun) against a console with a REAL
# kernel TAP running the normal TAP Device Link path (net_mulink.Bridge + usblink0 + 169.254.N.x).
#   console A = netns ptutA: kernel TAP usblink0 + net_mulink.Bridge (what stock muOS / a TUN console runs)
#   console B = netns ptutB: net_usbrelay.Relay in utun mode, programs on 127.77.0.1 / 127.77.0.2
# The two sides talk over a Unix SOCK_SEQPACKET socket carrying the Device Link records (2-byte length +
# Ethernet frame), the stand-in for the USB bulk pipes.
# Usage: t_utun.sh [x86_64|arm64|armhf] [phases...]   phases: net gpsp gambatte lossy (default: all)
#   LOSS / REORDER (default 0.05 / 0.05) apply to the "lossy" phase only.
ARCH=${1:-x86_64}; shift
PHASES="${*:-net gpsp gambatte lossy}"
V=/root/gbl/v07; BLD=$V/build; T=$V/tmp/utun-e2e-$ARCH
X="python3 $V/tools/utun_xfer.py"
case $ARCH in
  x86_64) RUN="" ;;
  arm64)  RUN="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu" ;;
  armhf)  RUN="qemu-arm -L /opt/pt-buster/usr/arm-linux-gnueabihf" ;;
  *) echo "bad arch"; exit 2 ;;
esac
rm -rf $T; mkdir -p $T
fail=0
SA=; SB=
stop_sides() {
  [ -n "$SA$SB" ] && { kill -TERM $SA $SB 2>/dev/null; wait $SA $SB 2>/dev/null; }
  SA=; SB=
}
cleanup() { stop_sides; ip netns del ptutA 2>/dev/null; ip netns del ptutB 2>/dev/null; }
trap cleanup EXIT
ok()  { echo "ok:   $*"; }
bad() { echo "FAIL: $*"; fail=1; }

# start_sides TAG [utun_side options...]
start_sides() {
  local tag=$1; shift
  stop_sides
  for n in ptutA ptutB; do ip netns del $n 2>/dev/null; ip netns add $n || exit 2; ip -n $n link set lo up; done
  mkdir -p $T/$tag/logA $T/$tag/logB
  local S=$T/$tag/bulk.sock
  PIXELTETHER_LOG_DIR=$T/$tag/logA ip netns exec ptutA python3 $V/tools/utun_side.py --sock $S --listen --tap \
      > $T/$tag/sideA.log 2>&1 & SA=$!
  sleep 0.3
  PT_ALLOW_TEST=1 PT_UTUN_TCP=47873,47973,56410,47999 PT_UTUN_UDP=47872,47874,47972,47974 \
  PIXELTETHER_LOG_DIR=$T/$tag/logB ip netns exec ptutB python3 $V/tools/utun_side.py --sock $S --connect --utun "$@" \
      > $T/$tag/sideB.log 2>&1 & SB=$!
  for i in $(seq 200); do grep -q READY $T/$tag/sideA.log && grep -q READY $T/$tag/sideB.log && break; sleep 0.1; done
  if ! { grep -q READY $T/$tag/sideA.log && grep -q READY $T/$tag/sideB.log; }; then
    bad "[$tag] sides did not pair"; cat $T/$tag/side*.log; tail -20 $T/$tag/logB/backend.log; exit 1
  fi
  A_LOCAL=$(sed -n 's/^READY local=\([0-9.]*\) peer=\([0-9.]*\).*/\1/p' $T/$tag/sideA.log)
  A_PEER=$(sed -n 's/^READY local=\([0-9.]*\) peer=\([0-9.]*\).*/\2/p' $T/$tag/sideA.log)
  B_WIRE=$(sed -n 's/^READY local=\([0-9.]*\) peer=\([0-9.]*\).*/\1 \2/p' $T/$tag/sideB.log)
  if [ "$B_WIRE" = "$A_PEER $A_LOCAL" ]; then ok "[$tag] paired: TAP $A_LOCAL <-> utun $A_PEER (same derivation on both sides)"
  else bad "[$tag] address mismatch: TAP '$A_LOCAL $A_PEER' utun '$B_WIRE'"; fi
  ip netns exec ptutA ip link set usblink0 txqueuelen 1000 2>/dev/null
  mkdir -p $T/$tag/A $T/$tag/B   # the core reads <dir of PIXELTETHER_STATUS>/status.json
  cat > $T/$tag/A/status.json <<EOF
{"state": "connected", "transport": "usb", "usb_via": "mulink", "role": "host", "local_ip": "$A_LOCAL", "peer_ip": "$A_PEER", "qos": false}
EOF
  cat > $T/$tag/B/status.json <<EOF
{"state": "connected", "transport": "usb", "usb_via": "relay", "role": "guest", "local_ip": "127.77.0.1", "peer_ip": "127.77.0.2", "qos": false}
EOF
}

net_tests() {   # TAG SIZE
  local tag=$1 size=$2 minping=$3
  o=$(ip netns exec ptutA ping -c 20 -i 0.05 -W 1 -s 1400 $A_PEER 2>&1)
  rx=$(sed -n 's/.* \([0-9]*\) received.*/\1/p' <<<"$o")
  if [ "${rx:-0}" -ge "$minping" ]; then ok "[$tag] ping TAP -> utun (1400 B): $rx/20 replies"; else bad "[$tag] ping: ${rx:-0}/20"; echo "$o" | tail -3; fi
  # TCP: TAP-side program connects to the utun console (utun passive open)
  ip netns exec ptutB $X tcp-server 127.77.0.1 47999 > $T/$tag/srvB.log 2>&1 & P=$!
  for i in $(seq 50); do grep -q LISTENING $T/$tag/srvB.log && break; sleep 0.1; done
  sleep 0.3
  o=$(timeout 400 ip netns exec ptutA $X tcp-client $A_LOCAL $A_PEER 47999 $size 2>&1); wait $P
  if grep -q "RESULT tcp PASS" <<<"$o" && grep -q "from=127.77.0.2" $T/$tag/srvB.log; then ok "[$tag] TCP TAP -> utun: $(grep RESULT <<<"$o" | sed "s/^RESULT tcp //")"
  else bad "[$tag] TCP TAP -> utun: $o $(cat $T/$tag/srvB.log)"; fi
  # TCP: utun-side program connects through the loopback tunnel to the TAP console (utun active open)
  ip netns exec ptutA $X tcp-server $A_LOCAL 47999 > $T/$tag/srvA.log 2>&1 & P=$!
  for i in $(seq 50); do grep -q LISTENING $T/$tag/srvA.log && break; sleep 0.1; done
  o=$(timeout 400 ip netns exec ptutB $X tcp-client 127.77.0.1 127.77.0.2 47999 $size 2>&1); wait $P
  if grep -q "RESULT tcp PASS" <<<"$o" && grep -q "from=$A_PEER" $T/$tag/srvA.log; then ok "[$tag] TCP utun -> TAP: $(grep RESULT <<<"$o" | sed "s/^RESULT tcp //")"
  else bad "[$tag] TCP utun -> TAP: $o $(cat $T/$tag/srvA.log)"; fi
  # UDP both ways with ports preserved (echo on the TAP console, client on the utun console)
  ip netns exec ptutA $X udp-echo $A_LOCAL 47774 30 > $T/$tag/echoA.log 2>&1 & P=$!
  for i in $(seq 50); do grep -q LISTENING $T/$tag/echoA.log && break; sleep 0.1; done
  o=$(ip netns exec ptutB $X udp-client 127.77.0.1 47874 127.77.0.2 47774 200 2>&1)
  kill $P 2>/dev/null; wait $P 2>/dev/null
  n=$(sed -n 's/.*echoed=\([0-9]*\).*/\1/p' <<<"$o")
  if [ "${n:-0}" -ge "$4" ]; then ok "[$tag] UDP utun <-> TAP, ports kept, sizes 8..1472: $n/200 echoed"; else bad "[$tag] UDP: $o"; fi
}

gpsp_test() {   # TAG
  local tag=$1
  cd $BLD/tests || exit 2
  o=$(env PT_MUOS_TEST=1 PT_NETNS_B=ptutB PIXELTETHER_STATUS=$T/$tag/A/status.json STATUS_B=$T/$tag/B/status.json \
      PROC=1 SCENARIO=run FRAMES=${FRAMES:-300} DRC=disabled \
      timeout 600 ip netns exec ptutA $RUN ./pt_duo_$ARCH $BLD/gpsp-$ARCH/gpsp_libretro.so 2>&1)
  echo "$o" > $T/$tag/gpsp.log
  if grep -q "RESULT run=PASS" <<<"$o"; then ok "[$tag] gpSP linked TAP <-> utun (RESULT run=PASS)"; else bad "[$tag] gpSP: $(grep RESULT <<<"$o")"; fi
  if grep -qE "Receiving game from the other console|Sending game" <<<"$o"; then ok "[$tag] gpSP ROM transfer crossed utun"; else bad "[$tag] no ROM transfer"; fi
  cd - > /dev/null
}

gambatte_test() {   # TAG
  local tag=$1
  local W=$V/tmp/gambatte-test-$ARCH CORE=$BLD/gambatte-$ARCH/gambatte_pixeltether_libretro.so
  [ -x $W/gb_duo ] || { bad "gb_duo not built ($W)"; return; }
  for sc in relay relay_manual; do
    for side in B A; do
      [ $sc = relay_manual ] && [ $side = A ] && continue
      if [ $side = B ]; then   # B (guest / client) is the utun console
        envs="GB_NETNS_A=ptutA GB_NETNS_B=ptutB GB_LOCAL_A=$A_LOCAL GB_PEER_A=$A_PEER GB_VIA_A=mulink GB_SERVER_DIGITS=127077000002"
      else                     # A (host / server) is the utun console: swap the namespaces
        envs="GB_NETNS_A=ptutB GB_NETNS_B=ptutA GB_LOCAL_B=$A_LOCAL GB_PEER_B=$A_PEER GB_VIA_B=mulink"
      fi
      out=$T/$tag/gb-$sc-utun$side.log
      env $envs timeout 600 $RUN $W/gb_duo $CORE $W/roms $T/$tag gbutun $sc > $out 2>&1
      line=$(grep '^== .*passed' $out | tail -1)
      if grep -q ", 0 failed" <<<"$line"; then ok "[$tag] Gambatte $sc, utun on console $side: $line"; else bad "[$tag] Gambatte $sc utun=$side: $line"; grep -E "FAIL|fail" $out | head -5; fi
    done
  done
}

for ph in $PHASES; do
  case $ph in
    net)      start_sides net --now; net_tests net 50000000 20 200 ;;
    gpsp)     start_sides gpsp --now; gpsp_test gpsp ;;
    gambatte) start_sides gb --now; gambatte_test gb ;;
    auto)     start_sides auto; net_tests auto 1000000 20 200 ;;
    lossy)    start_sides lossy --now --loss ${LOSS:-0.05} --reorder ${REORDER:-0.05} --seed 7
              net_tests lossy 5000000 12 120; gpsp_test lossy ;;
  esac
  stop_sides
  for s in A B; do f=$(ls -d $T/*/side$s.log 2>/dev/null | tail -1); done
done
for f in $T/*/sideB.log; do echo "$(dirname $f | xargs basename) utun $(grep STATS $f | cut -c1-600)"; done
for f in $T/*/logB/backend.log; do echo "--- $(dirname $(dirname $f) | xargs basename): utun log sample"; grep -E "utun" $f | grep -vE "stats" | head -8; grep "utun stats" $f | tail -1; done
exit $fail
