#!/bin/bash
# v0.8.1: a 0.8.1 gpSP core links with a 0.8.0 core (HELLO "version=" is informational; the compatibility
# label build=gpsp-pt0.7/state<N> is unchanged), and the identity log shows the app version.
# Usage: t_mixver.sh <arch: x86_64|arm64> <0.8.0 core .so>      (console B runs the 0.8.0 core: CORE_B)
export PIXELTETHER_LOGS=1     # core logs are off otherwise (core option "Write Logs")
ARCH=${1:-x86_64}; OLD=$(realpath -m "$2")
V=/root/gbl/v07; B=$V/build/tests; T=$V/tmp/mixver-$ARCH
case $ARCH in
  x86_64) RUN="" ;;
  arm64)  RUN="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu" ;;
  *) echo "bad arch"; exit 2 ;;
esac
NEW=$V/build/gpsp-$ARCH/gpsp_libretro.so
fail=0; ok() { echo "ok:   $*"; }; bad() { echo "FAIL: $*"; fail=1; }
[ -f "$OLD" ] || { echo "missing 0.8.0 core $OLD"; exit 2; }
rm -rf $T; mkdir -p $T/romA $T/romB
cp $B/a/linkkeys_a.gba $T/romA/; cp $B/b/linkkeys_b.gba $T/romB/
cd $B
o=$(env CORE_B=$OLD ROM_A=$T/romA/linkkeys_a.gba ROM_B=$T/romB/linkkeys_b.gba PROC=1 SCENARIO=run FRAMES=400 \
    DRC=enabled timeout 600 $RUN ./pt_duo_$ARCH $NEW 2>&1)
echo "$o" > $T/run.log
grep -q "RESULT run=PASS" <<<"$o" && ok "0.8.2 (A) <-> 0.8.0 (B): linked, RESULT run=PASS" || bad "mixed link: $(grep -E 'RESULT|reason=' <<<"$o" | sort -u | head -5)"
LA=$T/romA/pixeltether-logs/core-gpsp.log; LB=$T/romB/pixeltether-logs/core-gpsp.log
grep -h "identity, this console: build=" $LA $LB
grep -qE "identity, this console: build=gpsp-pt[0-9]+\.[0-9]+\.[0-9]+ compat=gpsp-pt0.7/state" $LA && ok "0.8.2 core logs its app version" || bad "A identity line"
grep -q "identity, other console: build=gpsp-pt0.8.0-or-older compat=gpsp-pt0.7/state" $LA && ok "0.8.2 core shows the 0.8.0 peer as 0.8.0-or-older" || bad "A other-console line"
grep -q "identity, this console: build=gpsp-pt0.7/state" $LB && ok "0.8.0 core: unchanged identity line" || bad "B identity line"
echo "RESULT mixver_$ARCH=$([ $fail = 0 ] && echo PASS || echo FAIL)"
