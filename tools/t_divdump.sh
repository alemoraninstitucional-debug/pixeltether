#!/bin/bash
# gpSP replica: core log next to the ROM, identity lines, first-divergence dumps and tools/pt_divdiff.py.
# Usage: t_divdump.sh [x86_64|arm64]
#  1. forced divergence (PIXELTETHER_TEST_DIVERGE=120 alters the hidden GBA's image at the frame-120 check):
#     both consoles write <rom dir>/pixeltether-logs/divergence/ (frames 120 and 60, both GBAs, info.txt);
#     pt_divdiff.py finds frame 60 identical and frame 120 different.
#  2. <rom dir>/pixeltether-logs/core-gpsp.log: truncated at load, identity lines of both consoles.
#  3. ROM folder not writable (core run as uid 4242): nothing written there, dumps fall back to the
#     frontend save directory, the session itself is unaffected.
export PIXELTETHER_LOGS=1     # core logs are off otherwise (core option "Write Logs")
ARCH=${1:-x86_64}
V=/root/gbl/v07; B=$V/build/tests; T=$V/tmp/divdump-$ARCH
case $ARCH in
  x86_64) RUN=""; P=0 ;;
  arm64)  RUN="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu"; P=1 ;;   # QEMU: one process per console
  *) echo "bad arch"; exit 2 ;;
esac
CORE=$V/build/gpsp-$ARCH/gpsp_libretro.so
fail=0
ok()  { echo "ok:   $*"; }
bad() { echo "FAIL: $*"; fail=1; }
rm -rf $T; mkdir -p $T/romA $T/romB $T/save
cp $B/a/savekeys_a.gba $T/romA/; cp $B/b/savekeys_b.gba $T/romB/
echo "old content" > $T/romA/marker.txt
mkdir -p $T/romA/pixeltether-logs; echo "line from an older run" > $T/romA/pixeltether-logs/core-gpsp.log
sha_before=$(sha256sum $T/romA/savekeys_a.gba $T/romB/savekeys_b.gba)
cd $B
o=$(env PIXELTETHER_TEST_DIVERGE=120 ROM_A=$T/romA/savekeys_a.gba ROM_B=$T/romB/savekeys_b.gba \
    PROC=${PROC:-$P} SCENARIO=run FRAMES=400 DRC=${DRC:-enabled} timeout 300 $RUN ./pt_duo_$ARCH $CORE 2>&1)
echo "$o" > $T/run1.log
grep -q "divergence: gba [01] frame 120" <<<"$o" && ok "forced divergence reported at frame 120" || bad "no divergence at 120: $(grep -o 'reason=[^|]*' <<<"$o" | sort -u)"
for s in A B; do
  D=$T/rom$s/pixeltether-logs/divergence
  n=$(ls $D/gba*_f*.bin 2>/dev/null | wc -l)
  [ "$n" = 4 ] && [ -f $D/info.txt ] && ok "console $s: dump of both GBAs at frames 60 and 120 + info.txt ($(du -sk $D | cut -f1) KiB)" || { bad "console $s dump: $n files"; ls -la $D; }
done
python3 $V/tools/pt_divdiff.py $T/romA/pixeltether-logs/divergence $T/romB/pixeltether-logs/divergence > $T/divdiff.txt; rc=$?
sed -n 1,60p $T/divdiff.txt
[ $rc = 3 ] && grep -q "frame 60: .*IDENTICAL" $T/divdiff.txt && grep -q "frame 120: .*DIFFERENT" $T/divdiff.txt \
  && ok "pt_divdiff: frame 60 identical, frame 120 different (exit $rc)" || bad "pt_divdiff verdicts (exit $rc)"
L=$T/romA/pixeltether-logs/core-gpsp.log
grep -q "line from an older run" $L && bad "log not truncated at load" || ok "core-gpsp.log next to the ROM, truncated at load ($(wc -c < $L) bytes)"
for k in "identity, this console: build=" "identity, other console: build=" "identity, this console: rom=" "identity, other console: options" \
         "session: hidden copy of the other GBA runs with:" "this GBA starts with save memory:" "other GBA starts with save memory:" "divergence dump written to"; do
  grep -q "$k" $L && ok "log has: $k" || bad "log lacks: $k"
done
grep -m3 "identity\|save memory" $L | cut -c1-220
ls $T/romA $T/romA/pixeltether-logs | tr '\n' ' '; echo
[ "$(ls $T/romA | sort | tr '\n' ' ')" = "marker.txt pixeltether-logs savekeys_a.gba " ] && ok "nothing else written in the ROM folder" || bad "unexpected files in the ROM folder"
[ "$sha_before" = "$(sha256sum $T/romA/savekeys_a.gba $T/romB/savekeys_b.gba)" ] && ok "ROM files untouched" || bad "ROM files changed"

# 3. read-only ROM folder: the core runs as uid 4242, the ROM folder belongs to root (0755)
R=/tmp/pt_divdump_ro_$ARCH; rm -rf $R; mkdir -p $R/romA $R/romB $R/saveA $R/saveB $R/st   # outside /root (0700)
cp $B/a/savekeys_a.gba $R/romA/; cp $B/b/savekeys_b.gba $R/romB/
cp $B/pt_duo_$ARCH $CORE $R/
chown -R 4242:4242 $R/saveA $R/saveB $R/st; chmod 755 $R $R/romA $R/romB
cd $R
o=$(env PIXELTETHER_TEST_DIVERGE=120 ROM_A=$R/romA/savekeys_a.gba ROM_B=$R/romB/savekeys_b.gba SAVEDIR_A=$R/saveA SAVEDIR_B=$R/saveB \
    PIXELTETHER_STATUS=$R/st/status.json PROC=${PROC:-$P} SCENARIO=run FRAMES=400 DRC=${DRC:-enabled} \
    timeout 300 setpriv --reuid 4242 --regid 4242 --clear-groups $RUN ./pt_duo_$ARCH $R/gpsp_libretro.so 2>&1)
cd - > /dev/null
echo "$o" > $T/run_ro.log
grep -q "divergence: gba [01] frame 120" <<<"$o" && ok "read-only ROM folder: session ran as usual (forced divergence at 120)" || bad "read-only run: $(grep -o 'reason=[^|]*' <<<"$o" | sort -u)"
[ ! -e $R/romA/pixeltether-logs ] && [ ! -e $R/romB/pixeltether-logs ] && ok "read-only ROM folder: nothing written there" || bad "wrote into a read-only ROM folder"
n=$(ls $R/saveA/pixeltether-divergence/gba*.bin 2>/dev/null | wc -l)
[ "$n" = 4 ] && ok "read-only ROM folder: dump fell back to the frontend save directory" || bad "fallback dump: $n files"
exit $fail
