#!/bin/bash
# Full re-verification + packaging. Results -> logs/final-check.log
cd ~/gbl/v07
L=logs/final-check.log
{
echo "# final check $(date -Iseconds)"
echo "## gambatte all arches"
bash tools/t_gambatte_all.sh 2>&1 | grep -E -i "pass|fail|total|checks" | tail -25
echo "## app tests"
bash tools/t_app_all.sh 2>&1
echo "## package"
sh tools/package.sh 2>&1 | tail -15
cat dist/BUILD-NOTES.txt
echo "## package contents"
python3 - <<'EOF'
import zipfile
for p in ("dist/pixeltether.zip", "dist/PixelTether-v0.6-Universal.muxapp"):
    z = zipfile.ZipFile(p)
    print(p, len(z.namelist()), "entries")
    for n in z.namelist():
        if n.endswith((".so", ".info")): print("  ", n, z.getinfo(n).file_size)
EOF
ls -la dist; cat dist/SHA256SUMS
} > $L 2>&1
cat $L
