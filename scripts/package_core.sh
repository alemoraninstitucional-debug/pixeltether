#!/bin/bash
# Package ONE core release (v0.8.2+ core versioning): dist/cores/<id>-v<X.Y.Z>/release/ holds exactly
#   PixelTether-<id>-v<X.Y.Z>-core.zip     the core, every arch (aarch64/ + armhf/), its .info, components.json,
#                                          licenses (GPL-2.0)
#   PixelTether-<id>-v<X.Y.Z>-Source.zip   source snapshot (GPL: the corresponding source)
# plus dist/cores/<id>-v<X.Y.Z>/components.json (the manifest published in the release notes) and SHA256SUMS.
# The core's version comes from its source (PT_CORE_VERSION / PT_GB_CORE_VERSION), MIN_APP (default: the
# current app VERSION) is the oldest PixelTether that may install it. Builds nothing: run scripts/build_all.sh.
# Usage: package_core.sh gpsp|gambatte|nes|snes|neogeo|psx|n64|n64vk|n64gl|psxvk   (n64 = EXPERIMENTAL, aarch64 only: no armhf build exists)
# Env: PT_DIST_DIR / PT_STAGE_DIR (output / scratch roots, tests), PT_ANDROID_TWIN (gpsp: twin .so path).
set -eu
V=$(cd "$(dirname "$0")/.." && pwd)
ID=${1:?usage: package_core.sh <core id>}
case $ID in
  gpsp)     H=$V/src/gpsp/libretro/pt_version.h; DEF=PT_CORE_VERSION; LABEL=gpSP ;;
  gambatte) H=$V/src/gambatte/libgambatte/libretro/pt_directlink.h; DEF=PT_GB_CORE_VERSION; LABEL=Gambatte ;;
  nes|snes|neogeo|psx|n64)             # lockstep link cores (src/ptlock): build with tools/build_ptlock.sh arm64 / armhf (n64: arm64 only)
            H=$V/src/ptlock/ptlock.c; DEF=PTL_VERSION; LOCK=1
            LABEL=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['name'])" "$V/packaging/cores-meta/$ID.json") ;;
  n64vk|n64gl|psxvk)                   # Vulkan emulators (src/ptvk): tools/build_ptvk.sh, and for n64vk and n64gl also build_ptlock.sh
            H=$V/src/ptvk/ptvk.c; DEF=PTVK_VERSION; LOCK=2; MIN_APP=${MIN_APP:-0.10.22}      # the first app that looks for a driver
            [ "$ID" = psxvk ] || { H=$V/src/ptlock/ptlock.c; DEF=PTL_VERSION; }
            LABEL=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['name'])" "$V/packaging/cores-meta/$ID.json") ;;
  *) echo "unknown core $ID (a new core needs its own entry here and a core-meta.json)"; exit 1 ;;
esac
CV=$(sed -n "s/^#define $DEF \"\\([0-9.]*\\)\".*/\\1/p" "$H")
APPV=$(python3 -c "import re,sys;print(re.search(r'^VERSION = \"([^\"]+)\"', open(sys.argv[1]).read(), re.M).group(1))" "$V/packaging/build_package.py")
MIN_APP=${MIN_APP:-$APPV}
TAG=$ID-v$CV
D=${PT_DIST_DIR:-$V/dist/cores}/$TAG; R=$D/release; S=${PT_STAGE_DIR:-$V/tmp}/corestage-$ID
rm -rf "$D" "$S"; mkdir -p "$R" "$S"
c=$S/z/PixelTether-$TAG-core
mkdir -p "$c/aarch64"; [ "${ID#n64}" != "$ID" ] || mkdir -p "$c/armhf"     # N64 lockstep only runs between matching 64-bit devices
if [ "${LOCK:-0}" = 1 ]; then
  # lockstep cores: release builds from build/ptlock-{arm64,armhf} (buster, glibc 2.28), checked for the version
  ARCHES="aarch64:arm64 armhf:armhf"; [ "$ID" = n64 ] && ARCHES="aarch64:arm64"
  for a in $ARCHES; do
    so=$V/build/ptlock-${a#*:}/${ID}_pixeltether_libretro.so
    python3 "$V/packaging/components.py" check-so "$so" "$ID" "$CV" || { echo "stale or missing $so"; exit 1; }
    cp "$so" "$c/${a%%:*}/"
    # the pinned stock emulator (tools/build_ptlock_stock.sh), installed next to the link core by the app
    st=$V/build/ptlock-${a#*:}/${ID}_pixeltether_stock.so
    [ -f "$st" ] || { echo "missing pinned stock core $st: run tools/build_ptlock_stock.sh ${a#*:}"; exit 1; }
    cp "$st" "$c/${a%%:*}/"
  done
  case $ID in nes) STK=fceumm ;; snes) STK=snes9x ;; neogeo) STK=fbneo ;; psx) STK=pcsx_rearmed ;; n64) STK=mupen64plus_next ;; esac
  SRCDIR=/root/gbl/stock/$STK
  case $STK in
    fceumm) cp "$SRCDIR/Copying" "$c/FCEUmm-COPYING.txt" ;;
    snes9x) cp "$SRCDIR/LICENSE" "$c/Snes9x-LICENSE.txt" ;;
    fbneo)  cp "$SRCDIR/src/license.txt" "$c/FBNeo-LICENSE.txt" ;;
    mupen64plus_next) cp "$SRCDIR/LICENSE" "$c/Mupen64Plus-Next-LICENSE.txt" ;;
    pcsx_rearmed) cp "$SRCDIR/COPYING" "$c/PCSX-ReARMed-COPYING.txt" ;;
  esac
  printf 'Pinned stock emulator: %s_pixeltether_stock.so = %s, built unmodified from %s at commit %s.\n' \
    "$ID" "$STK" "$(git -C $SRCDIR remote get-url origin)" "$(git -C $SRCDIR rev-parse HEAD)" > "$c/STOCK-CORE.txt"
  sed "s/^display_version = .*/display_version = \"$CV\"/" "$V/packaging/cores-info/${ID}_pixeltether_libretro.info" \
    > "$c/${ID}_pixeltether_libretro.info"
  cp "$V/packaging/cores-meta/$ID.json" "$c/core-meta.json"
  python3 "$V/packaging/components.py" core "$ID" "$c" "$MIN_APP" "PixelTether-$TAG-core.zip" "$c/components.json"
  rm -f "$c/core-meta.json"
elif [ "${LOCK:-0}" = 2 ]; then
  ARCHES="aarch64:arm64 armhf:armhf"; STK=swanstation; [ "$ID" != psxvk ] && { ARCHES="aarch64:arm64"; STK=parallel_n64; }
  SRCDIR=/root/gbl/stock/$STK
  for a in $ARCHES; do
    B=$V/build/ptvk-${a#*:}; so=$B/${ID}_pixeltether_libretro.so
    if [ "$ID" != psxvk ]; then so=$V/build/ptlock-${a#*:}/${ID}_pixeltether_libretro.so; cp "$B/${ID}_pixeltether_stock.so" "$c/${a%%:*}/"; fi
    python3 "$V/packaging/components.py" check-so "$so" "$ID" "$CV" || { echo "stale or missing $so"; exit 1; }
    cp "$so" "$c/${a%%:*}/"
  done
  for l in LICENSE COPYING mupen64plus-core/LICENSES mupen64plus-video-gliden64/LICENSE; do if [ -f "$SRCDIR/$l" ]; then cp "$SRCDIR/$l" "$c/$STK-LICENSE.txt"; break; fi; done
  [ -f "$c/$STK-LICENSE.txt" ] || { echo "no licence text in $SRCDIR"; exit 1; }
  printf 'Emulator: %s from %s at commit %s, with src/ptvk/patches/%s.patch and src/ptvk in front (both in the Source zip).\n' \
    "$STK" "$(git -C $SRCDIR remote get-url origin)" "$(git -C $SRCDIR rev-parse HEAD)" "$STK" > "$c/EMULATOR.txt"
  sed "s/^display_version = .*/display_version = \"$CV\"/" "$V/packaging/cores-info/${ID}_pixeltether_libretro.info" \
    > "$c/${ID}_pixeltether_libretro.info"
  cp "$V/packaging/cores-meta/$ID.json" "$c/core-meta.json"
  python3 "$V/packaging/components.py" core "$ID" "$c" "$MIN_APP" "PixelTether-$TAG-core.zip" "$c/components.json"
  rm -f "$c/core-meta.json"
else
# the app packager stages the versioned .so files and .info (display_version = the core version) and refuses
# a stale build; only its staging tree is used here
python3 "$V/packaging/build_package.py" --root "$V" --dist "$S/appdist" --stage "$S/stage" --no-legacy-name >/dev/null
T=$S/stage/apptree/cores
DV=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['default'])" "$T/variants.json")
cp "$T/aarch64/$DV/${ID}_pixeltether_libretro.so" "$c/aarch64/"
cp "$T/armhf/$DV/${ID}_pixeltether_libretro.so" "$c/armhf/"
cp "$T/aarch64/$DV/${ID}_pixeltether_libretro.info" "$c/"
python3 "$V/packaging/components.py" core "$ID" "$c" "$MIN_APP" "PixelTether-$TAG-core.zip" "$c/components.json"
fi
cp "$c/components.json" "$D/components.json"
if [ "$ID" = gpsp ]; then
  # Android twin of this exact build (phone app: Update official cores, TrustList.kt). Lives in android-arm64/, a folder the
  # console updater never looks at (components.py / verify_core_zip only visit the arches listed in components.json).
  # $D/pt-trust.txt = the line for the release notes (tools/publish_core.sh appends it as a ```pt-trust block):
  #   sha256 size link_abi abi build-id        (same format as the APK's assets/trusted_cores.txt)
  # TrustList.kt finds the file by convention: the release's *-core.zip, member <top>/android-arm64/gpsp_libretro.so.
  # Needs build/gpsp-android-arm64 (tools/build_gpsp.sh android-arm64). PT_LINK_ABI must equal LABI in tools/build_android.sh.
  TW=${PT_ANDROID_TWIN:-$V/build/gpsp-android-arm64/gpsp_libretro.so}
  [ -f "$TW" ] || { echo "no Android twin $TW: run tools/build_gpsp.sh android-arm64"; exit 1; }
  BID=$(strings -a "$TW" | grep -m1 -E '^gpsp [0-9]+\.[0-9]+\.[0-9]+ src:[0-9a-f]{12}$' || true)
  [ -n "$BID" ] || { echo "no build id in $TW"; exit 1; }
  case $BID in "gpsp $CV src:"*) ;; *) echo "Android twin is '$BID', core version is $CV: stale twin"; exit 1;; esac
  mkdir -p "$c/android-arm64"; cp "$TW" "$c/android-arm64/gpsp_libretro.so"
  printf '%s %s %s arm64-v8a %s\n' "$(sha256sum "$TW" | cut -c1-64)" "$(stat -c %s "$TW")" "${PT_LINK_ABI:-2}" "$BID" > "$D/pt-trust.txt"
fi
if [ "$ID" = neogeo ] && [ "${PT_NEO_ANDROID:-0}" = 1 ]; then
  # Opt-in (PT_NEO_ANDROID=1) until FBNeo's own licence text and source offer ship with it.
  # Phone app (TrustList.downloadNeoGeo): the APK cannot ship FBNeo (~80 MB), so the official neogeo core zip carries
  # android-arm64/neogeo_pixeltether_libretro.so + android-arm64/fbneo_libretro.so (ignored by the console updater,
  # which only visits the arches in components.json) and $D/pt-trust.txt holds one line per file, same format as gpSP.
  AD=${PT_ANDROID_NEO_DIR:-$V/build/ptlock-android-arm64}
  for f in neogeo_pixeltether_libretro.so fbneo_libretro.so; do
    [ -f "$AD/$f" ] || { echo "no Android $AD/$f: run tools/build_ptlock.sh android-arm64 (and tools/build_ptlock_stock_android.sh fbneo)"; exit 1; }
  done
  python3 "$V/packaging/components.py" check-so "$AD/neogeo_pixeltether_libretro.so" neogeo "$CV" || { echo "stale Android neogeo core"; exit 1; }
  mkdir -p "$c/android-arm64"; : > "$D/pt-trust.txt"
  for f in neogeo_pixeltether_libretro.so fbneo_libretro.so; do
    cp "$AD/$f" "$c/android-arm64/$f"
    case $f in neogeo_*) BID="neogeo $CV" ;; *) BID="fbneo stock for neogeo $CV" ;; esac
    printf '%s %s %s arm64-v8a %s\n' "$(sha256sum "$AD/$f" | cut -c1-64)" "$(stat -c %s "$AD/$f")" "${PT_LINK_ABI:-2}" "$BID" >> "$D/pt-trust.txt"
  done
fi
cp "$V/licenses/NOTICE.txt" "$V/licenses/GPL-2.0.txt" "$c/"
printf 'PixelTether %s link core %s (glibc >= 2.28), for PixelTether %s or newer.\naarch64/ = 64-bit firmwares, armhf/ = 32-bit RetroArch.\nThe PixelTether app downloads and installs it by itself (Status & diagnostics > Check for update).\nManual install: copy the .so of your architecture and the .info into RetroArch cores/info folders.\nSource: PixelTether-%s-Source.zip.\n' \
  "$LABEL" "$CV" "$MIN_APP" "$TAG" > "$c/README.txt"
(cd "$S/z" && zip -qrX "$R/PixelTether-$TAG-core.zip" .)
python3 "$V/packaging/source_snapshot.py" "$V" "$S/src"
if [ "${LOCK:-0}" != 0 ] && [ "$STK" != fbneo ]; then     # GPL / licence: the pinned emulator's exact source (FBNeo: 189 MB, commit in STOCK-CORE.txt)
  mkdir -p "$S/src/third_party"
  git -C "$SRCDIR" archive --prefix="third_party/$STK-$(git -C $SRCDIR rev-parse --short HEAD)/" HEAD | tar -x -C "$S/src"
fi
(cd "$S/src" && zip -qrX "$R/PixelTether-$TAG-Source.zip" .)
(cd "$R" && sha256sum -- * > "$D/SHA256SUMS" && sha256sum -c --quiet "$D/SHA256SUMS" && echo "SHA256SUMS OK")
unzip -tq "$R/PixelTether-$TAG-core.zip" >/dev/null && echo "zip OK"
[ "$(ls "$R" | wc -l)" -eq 2 ] || { echo "release dir must hold exactly 2 files"; exit 1; }
rm -rf "$S"
echo "$TAG (min app $MIN_APP):"; ls -la "$R"
