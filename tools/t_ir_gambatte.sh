#!/bin/bash
# Gambatte 1.1.0 infrared: the option combinations, scenario "ir" of tests/gambatte/gb_duo.c.
# Usage: t_ir_gambatte.sh <x86_64|arm64> [combo...]   combos: on_on off_off on_off cable_off cable_half
#        arm64 adds "mixed" (A = this core, B = build/ref-gb-1.0/gambatte-arm64.so, the 1.0.0 release core)
# Logs: logs/gambatte-ir-<combo>-<arch>.log
V=/root/gbl/v07
ARCH=${1:-x86_64}; shift
TCV=host; [ "$ARCH" = arm64 ] && TCV=buster
COMBOS="${*:-on_on off_off on_off cable_off cable_half}"
rc=0
for c in $COMBOS; do
  unset GB_IR_A GB_IR_B GB_CABLE_A GB_CABLE_B GB_EXPECT_IR GB_CORE_B
  case $c in
    on_on)      export GB_IR_A=1 GB_IR_B=1 ;;
    off_off)    export GB_IR_A=0 GB_IR_B=0 ;;
    on_off)     export GB_IR_A=1 GB_IR_B=0 ;;
    cable_off)  export GB_IR_A=1 GB_IR_B=1 GB_CABLE_A=0 GB_CABLE_B=0 ;;
    cable_half) export GB_IR_A=1 GB_IR_B=1 GB_CABLE_A=1 GB_CABLE_B=0 ;;
    mixed)      export GB_IR_A=1 GB_IR_B=1 GB_EXPECT_IR=0 GB_CORE_B=$V/build/ref-gb-1.0/gambatte-$ARCH.so ;;
    *) echo "bad combo $c"; exit 2 ;;
  esac
  GB_LOGTAG=-ir-$c TOOLCHAIN=$TCV bash $V/tools/t_gambatte.sh $ARCH ir > /dev/null 2>&1
  r=$?
  f=$(ls -t $V/logs/gambatte-v07-ir-$ARCH*-ir-$c.log 2>/dev/null | head -1)
  echo "$c: exit=$r $(grep '^== ' "$f" | tail -1)"
  grep '^FAIL' "$f" | head -5
  [ $r = 0 ] || rc=1
done
echo "ir_gambatte exit=$rc"
exit $rc
