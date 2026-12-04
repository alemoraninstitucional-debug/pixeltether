#!/bin/bash
mkdir -p ~/gbl/v07/logs
L=~/gbl/v07/logs/drc-dual-campaign-arm64.log
: > $L
for d in 40 1400; do
  bash ~/gbl/v07/tools/t_determinism.sh arm64 enabled ${FRAMES:-3600} ${RUNS:-25} $d >> $L 2>&1
done
cat $L
