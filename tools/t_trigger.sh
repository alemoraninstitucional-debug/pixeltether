#!/bin/bash
# gpSP "Start Link Connection": after a trigger the core always waits (frozen) until the
# other console triggers or the user cancels; only real incompatibilities end the wait.
#   trigger      mode check, wait without time limit, cancel, mode switch cancels
#   wait         A waits, B triggers later -> linked
#   wait_nopeer  only A triggers -> keeps waiting, no error
#   wait_nolink  no link source -> waits with the PixelTether hint; cancel and reset
#                resume; session appears -> plain wait; B triggers -> linked
#   wait_fatal   ROM sharing off -> 'not available' ends the wait, both games resume
V=/root/gbl/v07; B=$V/build; cd $B/tests || exit 2
X="./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so"
fail=0
for sc in ${SCENARIOS:-trigger wait wait_nopeer wait_nolink wait_fatal}; do
  extra=""; [ $sc = wait_fatal ] && extra="SHARE=false"
  o=$(env $extra PROC=1 SCENARIO=$sc FRAMES=300 DRC=disabled timeout 300 $X 2>&1)
  r=$(grep -m1 "^RESULT" <<<"$o")
  echo "$sc: ${r:-RESULT missing}"
  grep -E "^  FAIL" <<<"$o"
  grep -qE "RESULT $sc=(PASS|SKIP)" <<<"$o" || fail=1
done
exit $fail
