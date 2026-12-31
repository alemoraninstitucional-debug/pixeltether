#!/bin/bash
# pgo_merge.sh <gcov-tool> <folder with one profile tree per run (gc-*)> <path of the source inside each> <out.tgz>: adds them up
set -eu
G=$1 D=$2 IN=$3 OUT=$4; T=$(mktemp -d); export G T; i=0
for d in "$D"/gc-*; do [ -d "$d/$IN" ] || { echo "no counts: $d"; continue; }; ln -s "$d/$IN" "$T/0-$i"; i=$((i+1)); done
echo "$i runs"; k=0
while [ "$(ls -d $T/$k-* | grep -vc log)" -gt 1 ]; do n=0; set -- $(ls -d $T/$k-* | grep -v log); k=$((k+1)); : > $T/todo
  while [ $# -gt 1 ]; do echo "$1 $2 $T/$k-$n" >> $T/todo; n=$((n+1)); shift 2; done
  [ $# = 0 ] || mv "$1" "$T/$k-$n"
  xargs -P 8 -L1 bash -c '$G merge -o "$2" "$0/" "$1/" > "$2.log" 2>&1 || { echo "merge failed"; tail -3 "$2.log"; exit 255; }' < $T/todo
done
tar czf "$OUT" --sort=name --mtime=2026-01-01 --owner=0 --group=0 -C "$T"/$k-0/ .; ls -la "$OUT"; find $T/$k-0/ -name "*.gcda" | wc -l; rm -rf "$T"
