#!/bin/bash
# Copies deliverables to C:\IA\gbl\PixelTether-v0.6 (local only; never published).
set -e
V=~/gbl/v07
mkdir -p /mnt/cc
mountpoint -q /mnt/cc || mount -t drvfs 'C:\' /mnt/cc
OUT=/mnt/cc/IA/gbl/PixelTether-v0.6
S=$V/tmp/deliver
rm -rf $S; mkdir -p $S/packages $S/docs $S/logs
cp $V/dist/* $S/packages/
cp $V/*.md $V/TASKS.json $S/docs/
cp $V/docs/*.md $S/docs/
cp $V/src/gambatte/PIXELTETHER.md $S/docs/GAMBATTE-PIXELTETHER.md 2>/dev/null || true
cp $V/logs/*.log $S/logs/
# source snapshot (no build outputs, no ROMs other than the synthetic test ROMs)
tar -C $V --exclude='./build' --exclude='./dist' --exclude='./tmp' --exclude='*/__pycache__' \
    --exclude='*.o' --exclude='*.so' --exclude='*.gb' --exclude='*.gbc' --exclude='*.gba' \
    -czf $S/PixelTether-v0.6-source.tar.gz .
cd $S
find . -type f ! -name SHA256-MANIFEST.txt | sort | xargs sha256sum > SHA256-MANIFEST.txt
rm -rf $OUT; mkdir -p $OUT
cp -r $S/. $OUT/
cd $OUT && sha256sum -c --quiet SHA256-MANIFEST.txt && echo "MANIFEST OK"
ls -la $OUT $OUT/packages
du -sh $OUT
