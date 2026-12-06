#!/bin/bash
# Build all deliverables into dist/v$VER/ and the 5 release assets into dist/v$VER/release/:
#   PixelTether-v$VER-gpSP-core.zip      gpSP link core, aarch64 + armhf, .info, licenses
#   PixelTether-v$VER-Gambatte-core.zip  Gambatte link core, aarch64 + armhf, .info, licenses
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
core_zip() {   # $1 = gpsp|gambatte  $2 = asset label
  local name=$1 label=$2 c=$S/core-$1/PixelTether-v$VER-$2-core
  mkdir -p "$c/aarch64" "$c/armhf"
  # the same files the app packages carry (versioned .so, .info with the core's display_version)
  local T=$V/build/package-stage/apptree/cores DV
  DV=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['default'])" "$T/variants.json")
  cp "$T/aarch64/$DV/${name}_pixeltether_libretro.so" "$c/aarch64/"
  cp "$T/armhf/$DV/${name}_pixeltether_libretro.so" "$c/armhf/"
  cp "$T/aarch64/$DV/${name}_pixeltether_libretro.info" "$c/"
  python3 "$V/packaging/components.py" core "$name" "$c" "$VER" "PixelTether-v$VER-$label-core.zip" "$c/components.json"
  cp "$V/licenses/NOTICE.txt" "$V/licenses/GPL-2.0.txt" "$c/"
  printf 'PixelTether v%s %s link core (glibc >= 2.28).\naarch64/ = 64-bit firmwares, armhf/ = 32-bit RetroArch.\nCopy the .so of your architecture and the .info file into RetroArch cores/info folders,\nor simply use the PixelTether app (PortMaster / muOS), which already includes and installs it.\nSource: PixelTether-v%s-Source.zip / the GitHub repository.\n' \
    "$VER" "$label" "$VER" > "$c/README.txt"
  (cd "$S/core-$name" && zip -qrX "$R/PixelTether-v$VER-$label-core.zip" .)
}
core_zip gpsp gpSP
core_zip gambatte Gambatte
# the two apps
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
