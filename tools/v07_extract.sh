#!/bin/bash
# Extract PixelTether-v0.6.rar into ~/gbl/v07in and compare with what v0.6 delivered.
mountpoint -q /mnt/cc || { mkdir -p /mnt/cc; mount -t drvfs 'C:\' /mnt/cc; }
which unrar 7z bsdtar unar 2>/dev/null
D=~/gbl/v07in
rm -rf $D; mkdir -p $D; cd $D
if which bsdtar >/dev/null; then bsdtar -xf /mnt/cc/IA/gbl/PixelTether-v0.6.rar || echo BSDTAR_FAIL
elif which 7z >/dev/null; then 7z x -y /mnt/cc/IA/gbl/PixelTether-v0.6.rar >/dev/null || echo 7Z_FAIL
fi
find . -maxdepth 3 | head -40
echo "--- compare manifest"
M=$(find . -name SHA256-MANIFEST.txt | head -1)
[ -n "$M" ] && (cd $(dirname $M) && sha256sum -c --quiet SHA256-MANIFEST.txt && echo MANIFEST_OK)
diff -rq $(dirname "$M") /mnt/cc/IA/gbl/PixelTether-v0.6 | head
