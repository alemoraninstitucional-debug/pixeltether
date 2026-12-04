#!/bin/bash
# Build all v0.7 deliverables into dist/v0.7/: the app packages (packaging/build_package.py),
# Source zip (git-tracked-style snapshot, no build outputs / ROMs / BIOS / secrets), Diagnostics zip,
# Complete zip, SHA256SUMS; then re-extract and verify every archive.
set -eu
V=$(cd "$(dirname "$0")/.." && pwd)
VER=0.7
D=$V/dist/v$VER; S=$V/tmp/pkgstage
rm -rf "$D" "$S"; mkdir -p "$D" "$S"
python3 "$V/packaging/build_package.py" --root "$V" --dist "$D" --no-legacy-name
# cores alone, per architecture (same binaries the packages carry)
for a in aarch64 armhf; do
  c=$S/cores-$a/PixelTether-v$VER-cores-$a; mkdir -p "$c"
  case $a in aarch64) gs=gpsp-arm64; gb=gambatte-arm64-buster ;; armhf) gs=gpsp-armhf; gb=gambatte-armhf-buster ;; esac
  cp "$V/build/$gs/gpsp_libretro.so" "$c/gpsp_pixeltether_libretro.so"
  cp "$V/build/$gb/gambatte_pixeltether_libretro.so" "$c/gambatte_pixeltether_libretro.so"
  cp "$V/packaging/cores-info/"*_pixeltether_libretro.info "$c/"
  cp "$V/licenses/NOTICE.txt" "$V/licenses/GPL-2.0.txt" "$c/"
  printf 'PixelTether v%s link cores for %s (glibc >= 2.28).
Copy both .so and .info files into RetroArch cores/info folders, or use the PixelTether app.
Source: PixelTether-v%s-Source.zip / the GitHub repository.
' "$VER" "$a" "$VER" > "$c/README.txt"
  (cd "$S/cores-$a" && zip -qrX "$D/PixelTether-v$VER-cores-$a.zip" .)
done
# source snapshot
python3 "$V/packaging/source_snapshot.py" "$V" "$S/src"
(cd "$S/src" && zip -qrX "$D/PixelTether-v$VER-Source.zip" .)
# diagnostics kit: collector + docs, no binaries
mkdir -p "$S/diag/PixelTether-Diagnostics"
cp "$V/packaging/diagnostics/pt_collect.sh" "$V/docs/KNOWN-ISSUES.md" "$V/docs/BENCHMARK-MEMORY.md" "$S/diag/PixelTether-Diagnostics/"
cp "$V/packaging/diagnostics/README.txt" "$S/diag/PixelTether-Diagnostics/"
(cd "$S/diag" && zip -qrX "$D/PixelTether-v$VER-Diagnostics.zip" .)
# complete = everything above + docs + licenses
mkdir -p "$S/all"
cp "$D"/*.zip "$D"/*.muxapp "$S/all/"
cp -r "$V/docs" "$V/licenses" "$S/all/"
cp "$V/README.md" "$V/CHANGELOG.md" "$S/all/"
(cd "$S/all" && zip -qrX "$D/PixelTether-v$VER-Complete.zip" .)
(cd "$D" && rm -f SHA256SUMS && sha256sum -- * > SHA256SUMS && sha256sum -c --quiet SHA256SUMS && echo "SHA256SUMS OK")
# re-extraction check
for z in "$D"/*.zip "$D"/*.muxapp; do
  t=$S/x/$(basename "$z"); mkdir -p "$t"; unzip -q "$z" -d "$t" && echo "extract OK $(basename "$z") ($(find "$t" -type f | wc -l) files)"
  if find "$t" -type f \( -iname '*.gba' -o -iname '*.gbc' -o -iname '*.gb' -o -iname 'gba_bios.bin' -o -iname 'session.json' \) | grep -q .; then
    echo "FORBIDDEN content in $(basename "$z")"; exit 1; fi
done
ls -la "$D"
