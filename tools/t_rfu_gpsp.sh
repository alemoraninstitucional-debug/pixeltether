#!/bin/bash
# gpSP core 1.1.0: Wireless Adapter (RFU) over the twin link ("Two local GBAs (Wireless Adapter)").
# Two consoles (pt_duo, loopback) run the homebrew RFU test ROMs (tests/roms/rfulink.s):
# A hosts, B scans, connects, and both exchange one word per frame through their adapters.
# Checks: the session links, the four GBAs keep identical hashes, both games reach the data
# stage and receive the other side's words; a cable/adapter mismatch is refused with a clear
# message; optional OLD core (1.0.0): adapter vs old core refused, cable vs old core still links.
# Usage: t_rfu_gpsp.sh <x86_64|arm64> [old 1.0.0 core .so] [frames]
export PIXELTETHER_LOGS=1     # core logs are off otherwise (core option "Write Logs")
ARCH=${1:-x86_64}; OLD=${2:+$(realpath -m "$2")}; FR=${3:-900}
V=/root/gbl/v07; B=$V/build/tests; T=$V/tmp/rfu-$ARCH
case $ARCH in
  x86_64) RUN="" ;;
  arm64)  RUN="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu"; export PROC=1 ;;   # QEMU: one process per console
  *) echo "bad arch"; exit 2 ;;
esac
NEW=$V/build/gpsp-$ARCH/gpsp_libretro.so
fail=0; ok() { echo "ok:   $*"; }; bad() { echo "FAIL: $*"; fail=1; }
rom() { # out defs...
  local out=$1; shift
  arm-none-eabi-as "$@" -o $T/tmp.o $V/tests/roms/rfulink.s && \
  arm-none-eabi-ld -Ttext=0x08000000 -o $T/tmp.elf $T/tmp.o && \
  arm-none-eabi-objcopy -O binary $T/tmp.elf $out
}
rm -rf $T; mkdir -p $T/romA $T/romB
rom $T/romA/rfu_a.gba --defsym HOST=1 --defsym TAG=0xAAAA0011 || { echo "ROM build failed"; exit 2; }
rom $T/romB/rfu_b.gba --defsym HOST=0 --defsym TAG=0xBBBB0012 || { echo "ROM build failed"; exit 2; }
cd $B
duo() { # log env...
  local log=$1; shift
  env ROM_A=$T/romA/rfu_a.gba ROM_B=$T/romB/rfu_b.gba SCENARIO=run DRC=${DRC:-enabled} "$@" \
      timeout 900 $RUN ./pt_duo_$ARCH $NEW > $log 2>&1
}
field() { # log tag key -> value from the "[played X]" line
  grep "^\[played $2\]" $1 | head -1 | sed -n "s/.* $3=\([0-9a-fx]*\).*/\1/p"
}

# 1. both consoles on the adapter method
duo $T/rfu.log SERIAL_A=rfu_twin SERIAL_B=rfu_twin FRAMES=$FR
grep -E "^\[played|RESULT|link_ms" $T/rfu.log
grep -q "RESULT run=PASS" $T/rfu.log && ok "adapter method: linked, hashes identical on the four GBAs" \
  || bad "adapter run: $(grep -E 'RESULT|reason=|diverg' $T/rfu.log | sort -u | head -5)"
for X in A B; do
  st=$(field $T/rfu.log $X id); n=$(field $T/rfu.log $X transfers); last=$(field $T/rfu.log $X chk)
  want=$([ $X = A ] && echo b || echo a)
  [ "$st" = 4 ] && ok "$X: data stage reached (stage $st)" || bad "$X: stage $st"
  [ "${n:-0}" -ge 20 ] && ok "$X: received $n words through the adapter" || bad "$X: received ${n:-0} words"
  [ "${last:0:1}" = "$want" ] && ok "$X: last word $last came from the other GBA" || bad "$X: last word $last"
done
LA=$T/romA/pixeltether-logs/core-gpsp.log
grep -q "link method: this console rfu, other console rfu" $LA && ok "log: both consoles on the adapter method" || bad "log line (link method)"

# 2. mismatch: adapter vs cable -> refused with the method message, no link
duo $T/mix.log SERIAL_A=rfu_twin SERIAL_B=mul_twin FRAMES=60
grep -E "method_msgs|RESULT" $T/mix.log
grep -q "RESULT link=FAIL" $T/mix.log && ok "adapter vs cable: no session" || bad "adapter vs cable linked"
grep -Eq "method_msgs A=[1-9]" $T/mix.log && grep -Eq "method_msgs A=[0-9]+ B=[1-9]" $T/mix.log \
  && ok "both consoles show 'different link methods'" || bad "method message: $(grep method_msgs $T/mix.log)"

if [ -n "$OLD" ]; then
  # 3. adapter (1.1.0) vs a 1.0.0 core (cable only): refused on the new side
  duo $T/old_rfu.log CORE_B=$OLD PROC=1 SERIAL_A=rfu_twin SERIAL_B=mul_twin FRAMES=60
  grep -q "RESULT link=FAIL" $T/old_rfu.log && grep -Eq "method_msgs A=[1-9]" $T/old_rfu.log \
    && ok "adapter vs 1.0.0 core: refused with the method message" || bad "adapter vs 1.0.0: $(grep -E 'method_msgs|RESULT' $T/old_rfu.log)"
  # 4. cable (1.1.0) vs 1.0.0 core: still links (same compat label, no adapter state in the twin state)
  rm -rf $T/romA/pixeltether-logs $T/romB/pixeltether-logs
  cp $B/a/linkkeys_a.gba $T/romA/; cp $B/b/linkkeys_b.gba $T/romB/
  env CORE_B=$OLD PROC=1 ROM_A=$T/romA/linkkeys_a.gba ROM_B=$T/romB/linkkeys_b.gba SCENARIO=run FRAMES=400 \
      DRC=enabled timeout 600 $RUN ./pt_duo_$ARCH $NEW > $T/old_cable.log 2>&1
  grep -q "RESULT run=PASS" $T/old_cable.log && ok "cable: 1.1.0 <-> 1.0.0 still links (RESULT run=PASS)" \
    || bad "cable vs 1.0.0: $(grep -E 'RESULT|reason=' $T/old_cable.log | sort -u | head -3)"
fi
echo "RESULT rfu_$ARCH=$([ $fail = 0 ] && echo PASS || echo FAIL)"
