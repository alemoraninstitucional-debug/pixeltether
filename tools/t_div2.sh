#!/bin/bash
# After t_div.sh: find the first frame where visible and replica differ.
D=/tmp/ptdump
for s in s0 s1; do
  for f in $(seq 0 64); do
    a=$D/vis_${s}_f$f.bin; b=$D/hid_${s}_f$f.bin
    [ -f $a ] && [ -f $b ] || continue
    if ! cmp -s $a $b; then
      echo "== side $s first differs at frame $f"
      python3 ~/gbl/v07/tools/bsondiff.py $a $b | head -20
      p=$((f-1))
      echo "-- frame $p equal? $(cmp -s $D/vis_${s}_f$p.bin $D/hid_${s}_f$p.bin && echo yes || echo no)"
      break
    fi
  done
done
ls $D | head -5; ls $D | wc -l
