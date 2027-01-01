#!/bin/bash
# build_android.sh: PixelTether Room APK (debug-signed) from src/android + src/pt_host + the Android twin of gpSP.
# Output: dist/android/PixelTether-Room-android-v<ver>.apk (+ .sha256). Requires build/gpsp-android-arm64
# (tools/build_gpsp.sh android-arm64) plus the older official twins of packaging/android-cores.txt (jniLibs/arm64-v8a/
# libgpsp_pt_<12hex>.so). The trusted list bundled in the APK holds the SHA-256 of every bundled core.
set -e
V=/root/gbl/v07; W=$V/build/android-work
export ANDROID_HOME=/opt/android-sdk ANDROID_SDK_ROOT=/opt/android-sdk
CORE=$V/build/gpsp-android-arm64/gpsp_libretro.so
[ -f $CORE ] || { echo "no $CORE"; exit 1; }
BUILD=$(strings -a $CORE | grep -m1 -E '^gpsp [0-9]+\.[0-9]+\.[0-9]+ src:[0-9a-f]{12}$')
[ -n "$BUILD" ] || { echo "no build id in core"; exit 1; }
LABI=2
mkdir -p $W
rm -rf $W/android $W/pt_host
cp -r $V/src/android $W/android
cp -r $V/src/pt_host $W/pt_host
cp $V/src/gpsp/pt_link_port.h $W/pt_host/include/
cp $V/src/gpsp/libretro/pt_sha256.h $W/pt_host/include/
cp $V/src/gpsp/libretro/libretro-common/include/libretro.h $W/pt_host/include/
A=$W/android/app/src/main
mkdir -p $A/jniLibs/arm64-v8a $A/assets/licenses
# bundled cores: the current build first (the phone's own local player uses it), then every twin listed in
# packaging/android-cores.txt ("<label> <path>", path relative to the tree root or absolute; '#' comments)
CORES="current:$CORE"
while read -r label path _; do
  case "$label" in ''|'#'*) continue ;; esac
  case "$path" in /*) ;; *) path=$V/$path ;; esac
  [ -f "$path" ] || { echo "android-cores.txt: $label: no $path"; exit 1; }
  CORES="$CORES
$label:$path"
done < $V/packaging/android-cores.txt
{ echo "# cores of the official builds this APK can play with (tools/build_android.sh, packaging/android-cores.txt)"; } > $A/assets/trusted_cores.txt
: > $A/assets/bundled_core.txt
SEEN=""; SHA=""
while IFS=: read -r label path; do
  [ -n "$path" ] || continue
  B=$(strings -a $path | grep -m1 -E '^gpsp [0-9]+\.[0-9]+\.[0-9]+ src:[0-9a-f]{12}$')
  [ -n "$B" ] || { echo "no build id in $path"; exit 1; }
  case " $SEEN " in *" $B "*) echo "skip $label: build $B already bundled"; continue ;; esac
  SEEN="$SEEN $B"
  HEX=${B##*src:}
  cp $path $A/jniLibs/arm64-v8a/libgpsp_pt_$HEX.so
  S1=$(sha256sum $path | cut -c1-64); [ -n "$SHA" ] || SHA=$S1
  echo "$S1 $(stat -c %s $path) $LABI arm64-v8a $B" >> $A/assets/trusted_cores.txt
  echo "$B" >> $A/assets/bundled_core.txt
  echo "bundled $label: $B sha256=$S1"
done <<EOF2
$CORES
EOF2
cp $V/licenses/* $A/assets/licenses/
# Play screen (offline play of every PixelTether core): Gambatte, the three lockstep link cores and the stock cores
# they load from their own directory (APK: only lib*.so are extracted, so they ship as lib<name>.so; ptlock finds them
# under __ANDROID__). FBNeo (81 MB) is not shipped. assets/play_cores.txt lists "<sha256> <file>"; the app checks it
# before it loads any of them (Cores.resolve) and this script checks the packaged bytes below.
PC=$A/assets/play_cores.txt
echo "# cores of the Play screen: sha256 file (tools/build_android.sh); the app refuses a core that differs" > $PC
addplay() { # source name
  [ -f "$1" ] || { echo "no $1 (run tools/build_gambatte.sh / build_ptlock.sh android-arm64)"; exit 1; }
  cp "$1" $A/jniLibs/arm64-v8a/$2
  echo "$(sha256sum "$1" | cut -c1-64) $2" >> $PC
}
addplay $CORE libgpsp_pt_${BUILD##*src:}.so
addplay $V/build/gambatte-android-arm64/gambatte_pixeltether_libretro.so libgambatte_pixeltether_libretro.so
for sy in nes snes neogeo psxvk psxgl n64vk n64gl; do addplay $V/build/ptlock-android-arm64/${sy}_pixeltether_libretro.so lib${sy}_pixeltether_libretro.so; done
addplay $V/build/ptlock-android-arm64/fceumm_libretro.so libfceumm_libretro.so
addplay $V/build/ptlock-android-arm64/snes9x_libretro.so libsnes9x_libretro.so
# N64 and PS1, each on Vulkan and on OpenGL, and the program that tells which (GfxApi.kt): tools/build_ptvk.sh android-arm64
for sy in psxvk psxgl n64vk n64gl; do addplay $V/build/ptvk-android-arm64/${sy}_pixeltether_stock.so lib${sy}_pixeltether_stock.so; done
addplay $V/build/ptvk-android-arm64/ptvk_probe libptvk_probe.so
# Melee (native game, v0.4.25+): libmelee.so ships INSIDE the APK as a normal jniLib (SDL3 and Aurora are linked into it);
# the app loads it by name from its native library directory, never from writable storage. Source of the file:
# the Melee port build (melee-pt: bash native/platform/android/build.sh -> dist/android/libmelee.so; on this machine
# /root/gbl/melee/pt_melee.sh android leaves it in /root/gbl/melee/src/dist/android). PT_MELEE_SO overrides the path.
# The packaged bytes are checked against the input below; the library is never stripped again (see build.gradle.kts).
MELEE_SO=${PT_MELEE_SO:-/root/gbl/melee/src/dist/android/libmelee.so}
[ -f "$MELEE_SO" ] || { echo "no $MELEE_SO: build the Melee port first (pt_melee.sh android)"; exit 1; }
case "$(file -b "$MELEE_SO")" in *"ELF 64-bit"*"ARM aarch64"*) ;; *) echo "$MELEE_SO is not an aarch64 ELF"; exit 1;; esac
readelf -d "$MELEE_SO" | grep -q 'SONAME.*\[libmelee.so\]' || { echo "$MELEE_SO has no SONAME libmelee.so"; exit 1; }
cp "$MELEE_SO" $A/jniLibs/arm64-v8a/libmelee.so
MELEE_SHA=$(sha256sum "$MELEE_SO" | cut -c1-64)
echo "bundled melee: libmelee.so sha256=$MELEE_SHA $(stat -c %s "$MELEE_SO") bytes"
cd $W/android
# release build signed with the private key (outside the tree) when present; else debug
PROPS=${PT_SIGNING_PROPS:-/root/gbl/private/android-signing/signing.properties}
if [ -f "$PROPS" ]; then
  PT_SIGNING_PROPS=$PROPS gradle -q --no-daemon assembleRelease 2>&1 | grep -vE '^$|warning: \[options\]' | tail -30
  APK=$W/android/app/build/outputs/apk/release/app-release.apk
else
  gradle -q --no-daemon assembleDebug 2>&1 | grep -vE '^$|warning: \[options\]' | tail -30
  APK=$W/android/app/build/outputs/apk/debug/app-debug.apk
fi
[ -f $APK ] || { echo "APK BUILD FAILED"; exit 1; }
VER=$(grep -m1 'versionName' $W/android/app/build.gradle.kts | grep -oE '[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?')
mkdir -p $V/dist/android
OUT=$V/dist/android/PixelTether-Room-android-v$VER.apk
cp $APK $OUT
(cd $V/dist/android && sha256sum $(basename $OUT) > $(basename $OUT).sha256)
# The bundled twins are trusted by the sha256 of the exact file. The packaged libraries must be byte-identical to the
# ones listed (a stripped library does not match: every bundled core would be refused at run time, see build.gradle.kts).
CHK=$(mktemp -d); (cd $CHK && unzip -q -o $OUT 'lib/arm64-v8a/*.so')
BAD=0
while read -r sha size labi abi build; do
  case "$sha" in ''|'#'*) continue ;; esac
  HEX=${build##*src:}
  GOT=$(sha256sum $CHK/lib/arm64-v8a/libgpsp_pt_$HEX.so 2>/dev/null | cut -c1-64)
  if [ "$GOT" != "$sha" ]; then echo "APK CORE MISMATCH: libgpsp_pt_$HEX.so in the APK is $GOT, trusted list says $sha"; BAD=1; fi
done < $A/assets/trusted_cores.txt
while read -r sha name; do
  case "$sha" in ''|'#'*) continue ;; esac
  GOT=$(sha256sum $CHK/lib/arm64-v8a/$name 2>/dev/null | cut -c1-64)
  if [ "$GOT" != "$sha" ]; then echo "APK PLAY CORE MISMATCH: $name in the APK is $GOT, play_cores.txt says $sha"; BAD=1; fi
done < $A/assets/play_cores.txt
GOT=$(cd $CHK && unzip -q -o $OUT 'lib/arm64-v8a/libmelee.so' && sha256sum lib/arm64-v8a/libmelee.so | cut -c1-64)
if [ "$GOT" != "$MELEE_SHA" ]; then echo "APK MELEE MISMATCH: libmelee.so in the APK is $GOT, input is $MELEE_SHA"; BAD=1; fi
rm -rf $CHK
[ $BAD = 0 ] || { echo "APK BUILD FAILED (bundled cores differ from the trusted list)"; exit 1; }
echo "bundled cores in the APK match the trusted list byte for byte"
echo "libmelee.so in the APK matches the Melee port build byte for byte (sha256 $MELEE_SHA)"
echo "play cores in the APK match assets/play_cores.txt byte for byte: $(grep -vc "^#" $A/assets/play_cores.txt) files"
$ANDROID_HOME/build-tools/34.0.0/apksigner verify --print-certs $OUT | head -3
unzip -l $OUT | grep -E '\.so$|assets/(trusted|bundled)'
echo "APK OK $OUT $(stat -c %s $OUT) bytes; cores: $(tr "\n" " " < $A/assets/bundled_core.txt) (current sha256=$SHA)"
echo "release body: sha256 $(cat $OUT.sha256)"
