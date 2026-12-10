#!/bin/bash
# build_android.sh: PixelTether Room APK (debug-signed) from src/android + src/pt_host + the Android twin of gpSP.
# Output: dist/android/PixelTether-Room-android-v<ver>.apk (+ .sha256). Requires build/gpsp-android-arm64
# (tools/build_gpsp.sh android-arm64). The trusted list bundled in the APK holds the bundled core's SHA-256.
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
cp $CORE $A/jniLibs/arm64-v8a/libgpsp_pt.so
SHA=$(sha256sum $CORE | cut -c1-64); SZ=$(stat -c %s $CORE)
{ echo "# cores built from the same source as this APK (tools/build_android.sh)"
  echo "$SHA $SZ $LABI arm64-v8a $BUILD"; } > $A/assets/trusted_cores.txt
echo "$BUILD" > $A/assets/bundled_core.txt
cp $V/licenses/* $A/assets/licenses/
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
$ANDROID_HOME/build-tools/34.0.0/apksigner verify --print-certs $OUT | head -3
unzip -l $OUT | grep -E '\.so$|assets/(trusted|bundled)'
echo "APK OK $OUT $(stat -c %s $OUT) bytes; core $BUILD sha256=$SHA"
echo "release body: sha256 $(cat $OUT.sha256)"
