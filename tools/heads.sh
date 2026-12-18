#!/bin/bash
# heads.sh <glob-prefix> [n]: first lines and key events of each trace file
cd ~/gbl/v07/tmp/pttrace || exit 1
for f in ${1:-side}*; do
  echo "== $f ($(wc -l < $f) lines)"
  grep -n 'START\|^k=0 \|^k=1 ' "$f" | head -4
  head -${2:-3} "$f"
done
