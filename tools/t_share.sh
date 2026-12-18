#!/bin/bash
# gpSP ROM sharing default: ON with nothing set; OFF with option=disabled or env/status false.
# B/A each only have their own ROM, so linking needs the transfer.
V=/root/gbl/v07; B=$V/build; cd $B/tests || exit 2
X="./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so"
fail=0
chk() { if eval "$2"; then echo "ok:   $1"; else echo "FAIL: $1"; fail=1; fi; }
o=$(env PROC=1 SCENARIO=run FRAMES=300 DRC=disabled timeout 200 $X 2>&1)
chk "default (nothing set): links" 'grep -q "RESULT run=PASS" <<<"$o"'
chk "default: transfer progress message shown" 'grep -qE "Receiving game from the other console|Sending game" <<<"$o"'
for t in "OPT_SHARE=disabled" "SHARE=false" "SHARE=0" "SHARE=no"; do
  o=$(env $t PROC=1 SCENARIO=run FRAMES=300 DRC=disabled timeout 200 $X 2>&1)
  chk "$t: no link, 'not available on this console'" 'grep -q "RESULT link=FAIL" <<<"$o" && grep -q "not available on this console" <<<"$o"'
done
o=$(env SHARE=true OPT_SHARE=enabled PROC=1 SCENARIO=run FRAMES=300 DRC=disabled timeout 200 $X 2>&1)
chk "explicit true/enabled: links" 'grep -q "RESULT run=PASS" <<<"$o"'
exit $fail
