#!/bin/bash
# Build the clean git repository for GitHub at $1 (default /root/gbl/repo-v07): source snapshot
# (no builds, logs, ROMs, BIOS, secrets, upstream reference copies) + patches/ from the core repos.
set -eu
V=/root/gbl/v07; R=${1:-/root/gbl/repo-v07}
rm -rf "$R"; mkdir -p "$R"
python3 $V/packaging/source_snapshot.py $V "$R"
mkdir -p "$R/patches/gpsp" "$R/patches/gambatte"
git -C $V/src/gpsp format-patch -q -o "$R/patches/gpsp" "$(git -C $V/src/gpsp log --format=%h --grep='^upstream gpsp' | tail -1)..HEAD"
git -C $V/src/gambatte format-patch -q -o "$R/patches/gambatte" "$(git -C $V/src/gambatte log --format=%h --grep='^upstream gambatte' | tail -1)..HEAD"
cat > "$R/.gitignore" <<'G'
build/
dist/
tmp/
logs/
__pycache__/
*.o
*.d
*.so
*.pyc
*.gba
*.gb
*.gbc
*.sav
*.srm
*.state
session.json
conf/
G
cat > "$R/.gitattributes" <<'G'
* text=auto eol=lf
*.png binary
*.gif binary
*.psf binary
G
cd "$R"
git init -q -b main
git add -A
git -c user.name=alemoraninstitucional-debug -c user.email=355136353+alemoraninstitucional-debug@users.noreply.github.com commit -q -m "PixelTether v0.8 source

Universal Compatibility, Performance & Stability. Patched gpSP and Gambatte libretro cores,
SDL2 app, network broker, core installer, packaging, docs and licenses. Not tested on hardware.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git log --oneline | head -2
echo "files: $(git ls-files | wc -l)  size: $(du -sh --exclude=.git . | cut -f1)"
ls patches/gpsp patches/gambatte
# safety: nothing forbidden tracked
git ls-files | grep -vx 'src/gpsp/bios/open_gba_bios.bin' | grep -iE '\.(gba|gbc|gb|sav|srm|so|o)$|session\.json|gba_bios' && { echo FORBIDDEN; exit 1; } || echo "no forbidden files"
git ls-files | xargs -d '\n' du -k 2>/dev/null | sort -rn | head -5
