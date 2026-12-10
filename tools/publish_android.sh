#!/bin/bash
# publish_android.sh: release android-v<ver> (pre-release, never Latest) with the APK; the notes end with the line
# "sha256 <hex>  <apk>" that the app's updater reads. Refuses an existing tag. Usage: publish_android.sh [owner/repo]
set -eu
V=/root/gbl/v07; REPO=${1:-alemoraninstitucional-debug/pixeltether}
APK=$(ls $V/dist/android/PixelTether-Room-android-v*.apk | sort -V | tail -1)
NAME=$(basename $APK); VER=${NAME#PixelTether-Room-android-v}; VER=${VER%.apk}; TAG=android-v$VER
NOTES=$V/packaging/RELEASE-NOTES-$TAG.md
[ -f "$NOTES" ] || { echo "missing $NOTES"; exit 1; }
grep -qE "^## $TAG\b" $V/CHANGELOG.md || { echo "CHANGELOG has no ## $TAG"; exit 1; }
if gh release view $TAG -R $REPO >/dev/null 2>&1 || gh api repos/$REPO/git/ref/tags/$TAG >/dev/null 2>&1; then
  echo "REFUSED: $TAG exists: releases are never replaced"; exit 3; fi
/opt/android-sdk/build-tools/34.0.0/apksigner verify $APK >/dev/null || { echo "APK signature invalid"; exit 1; }
if /opt/android-sdk/build-tools/34.0.0/apksigner verify --print-certs $APK | grep -q "CN=Android Debug"; then
  echo "REFUSED: debug-signed APK"; exit 1; fi
SHA=$(sha256sum $APK | cut -c1-64)
B=$V/tmp/android-notes.md; { cat $NOTES; echo; echo "sha256 $SHA  $NAME"; } > $B
gh release create $TAG $APK -R $REPO --prerelease --latest=false --title "PixelTether Room $VER (Android)" --notes-file $B --target main
D=$V/tmp/android-dl; rm -rf $D; mkdir -p $D; gh release download $TAG -R $REPO -D $D
echo "$SHA  $D/$NAME" | sha256sum -c
