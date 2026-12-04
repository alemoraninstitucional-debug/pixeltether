#!/bin/bash
# Rewrites hardcoded v06 paths to v07 in scripts/sources (not logs, not .git).
cd ~/gbl/v07
grep -rlI --exclude-dir=.git --exclude-dir=logs --exclude-dir=build --exclude-dir=dist \
  -e 'gbl/v07' -e 'gbl\\v06' . | tee tmp/fixed_paths.txt | while read f; do
  sed -i -e 's#gbl/v07#gbl/v07#g' -e 's#gbl\\v06#gbl\\v07#g' "$f"
done
echo "fixed $(wc -l < tmp/fixed_paths.txt) files"
grep -rlI --exclude-dir=.git --exclude-dir=logs --exclude-dir=build --exclude-dir=dist 'gbl/v07' . | head
