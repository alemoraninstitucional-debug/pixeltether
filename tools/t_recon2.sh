#!/bin/bash
L=~/gbl/v07/tmp/recon.log
n=$(grep -n 'end_session' $L | head -1 | cut -d: -f1)
tail -n +$n $L | grep -o -E 'write\(2,0x[0-9a-f]+,[0-9]+\)[^=]*' | sed -E 's/write\(2,0x[0-9a-f]+,[0-9]+\)//' \
  | grep -v -E '^\[pt|^ *$' | uniq | head -60
echo "--- opens of .so in 2nd session"
tail -n +$n $L | grep -E 'openat.*\.so' | head -12
