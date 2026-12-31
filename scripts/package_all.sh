#!/bin/bash
# Build all deliverables into dist/v$VER/ and the 5 release assets into dist/v$VER/release/:
#   pixeltether.zip                      PortMaster app (cores included)
#   PixelTether-v$VER.muxapp             muOS app (cores included)
#   PixelTether-v$VER-Source.zip         source snapshot (no build outputs / ROMs / BIOS / secrets)
# Then re-extract and verify every archive. Version comes from packaging/build_package.py VERSION.
set -eu
V=$(cd "$(dirname "$0")/.." && pwd)
VER=$(python3 -c "import re,sys;print(re.search(r'^VERSION = \"([^\"]+)\"', open(sys.argv[1]).read(), re.M).group(1))" "$V/packaging/build_package.py")
D=$V/dist/v$VER; S=$V/tmp/pkgstage; R=$D/release
rm -rf "$D" "$S"; mkdir -p "$D" "$S" "$R"
python3 "$V/packaging/build_package.py" --root "$V" --dist "$D" --no-legacy-name
# one zip per core, both architectures inside (same binaries the app packages carry)
cp "$D/pixeltether.zip" "$R/pixeltether.zip"
cp "$D"/PixelTether-v"$VER"*.muxapp "$R/PixelTether-v$VER.muxapp"
# source snapshot
python3 "$V/packaging/source_snapshot.py" "$V" "$S/src"
(cd "$S/src" && zip -qrX "$R/PixelTether-v$VER-Source.zip" .)
# checksums (published in the release notes, not as an asset)
(cd "$R" && rm -f "$D/SHA256SUMS" && sha256sum -- * > "$D/SHA256SUMS" && sha256sum -c --quiet "$D/SHA256SUMS" && echo "SHA256SUMS OK")
# re-extraction + forbidden-content check
for z in "$R"/*.zip "$R"/*.muxapp; do
  t=$S/x/$(basename "$z"); mkdir -p "$t"; unzip -q "$z" -d "$t" && echo "extract OK $(basename "$z") ($(find "$t" -type f | wc -l) files)"
  if find "$t" -type f \( -iname '*.gba' -o -iname '*.gbc' -o -iname '*.gb' -o -iname 'gba_bios.bin' -o -iname 'session.json' \) | grep -q .; then
    echo "FORBIDDEN content in $(basename "$z")"; exit 1; fi
done
# both apps must carry both cores
for z in "$R/pixeltether.zip" "$R/PixelTether-v$VER.muxapp"; do
  n=$(unzip -l "$z" | grep -cE '(gpsp|gambatte)_pixeltether_libretro\.so$' || true)
  [ "$n" -ge 2 ] || { echo "MISSING cores in $(basename "$z") ($n)"; exit 1; }
  echo "cores in $(basename "$z"): $n"
done
ls -la "$R"
