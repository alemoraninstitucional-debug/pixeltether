#!/bin/bash
# siosim matrix: hub+master in netns "rshub", slaves in "rs1".."rs3", one veth per slave with netem delay
# RTT/2 on each direction (RTT = round trip hub <-> slave). Prints a table.
# Usage: run_matrix.sh "<rtts ms>" "<N per frame>" "<c_ms list>" "<modes>" [players] [frames] [jitter_ms]
RTTS=${1:-"1 3 5 10"}; NS=${2:-"1 4 16 26"}; CS=${3:-"4 8"}; MODES=${4:-"cons spec"}; PL=${5:-4}; FR=${6:-240}; JIT=${7:-0}
SIM=/root/gbl/v07/build/siosim
cleanup() { for n in rshub rs1 rs2 rs3; do ip netns del $n 2>/dev/null; done; }
cleanup
ip netns add rshub; ip netns exec rshub ip link set lo up
for i in 1 2 3; do
  ip netns add rs$i; ip netns exec rs$i ip link set lo up
  ip link add rsh$i type veth peer name rss$i
  ip link set rsh$i netns rshub; ip link set rss$i netns rs$i
  ip netns exec rshub ip addr add 10.77.$i.1/24 dev rsh$i; ip netns exec rshub ip link set rsh$i up
  ip netns exec rs$i ip addr add 10.77.$i.2/24 dev rss$i; ip netns exec rs$i ip link set rss$i up
done
setdelay() { # one-way ms
  for i in 1 2 3; do
    local j=""; [ "$JIT" != 0 ] && j="$(awk "BEGIN{print $JIT/2}")ms distribution normal"
    ip netns exec rshub tc qdisc replace dev rsh$i root netem delay ${1}ms $j
    ip netns exec rs$i tc qdisc replace dev rss$i root netem delay ${1}ms $j
  done
}
port=47900
printf "%-5s %-4s %-5s %-5s %s\n" mode c_ms RTT N result
for mode in $MODES; do for c in $CS; do for r in $RTTS; do
  setdelay $(awk "BEGIN{print $r/2}")
  ip netns exec rs1 ping -c 2 -q 10.77.1.1 | tail -1 | sed 's/^/# ping /' >&2
  for n in $NS; do
    port=$((port+1))
    for i in $(seq 1 $((PL-1))); do ip netns exec rs$i $SIM slave $i 10.77.$i.1 $port $c & done
    out=$(timeout 200 ip netns exec rshub $SIM master $PL $n $c $mode $FR $port)
    wait
    printf "%-5s %-4s %-5s %-5s %s\n" $mode $c $r $n "$out"
  done
done; done; done
cleanup
