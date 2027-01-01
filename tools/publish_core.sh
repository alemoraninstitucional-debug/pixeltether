#!/bin/bash
# Publish ONE core release: tag <id>-vX.Y.Z (e.g. gambatte-v1.1.0), a pre-release that is never marked "Latest",
# titled "<Name> X.Y.Z — core for PixelTether <series>.x", with exactly two assets (the core zip and its source
# zip, from scripts/package_core.sh) and the component manifest in its notes (the in-app core updater reads it).
# App releases (v*) are never touched; an existing tag is never replaced. Requires a CHANGELOG.md section
# "## <id>-vX.Y.Z", packaging/RELEASE-NOTES-<id>-vX.Y.Z.md and packaging/COMMIT-MSG-<id>-vX.Y.Z.txt.
# The source repository export is pushed first (same as publish_release.sh), so the tag's source is public.
# A patch release (components.json kind "patch": melee, scripts/package_patch.sh) uses the same layout: tag melee-vX.Y.Z, two
# assets (the patch zip named in its manifest and the Source zip), title "<Name> X.Y.Z — patch for PixelTether <series>.x".
# Usage: publish_core.sh <id> [owner/repo]
set -eu
V=/root/gbl/v07; RP=/root/gbl/repo-v07
ID=${1:?usage: publish_core.sh <core id> [owner/repo]}
REPO=${2:-alemoraninstitucional-debug/pixeltether}
D=$(ls -d "$V"/dist/cores/"$ID"-v* 2>/dev/null | sort -V | tail -1)
[ -n "$D" ] || { echo "no dist/cores/$ID-v*: run scripts/package_core.sh $ID"; exit 1; }
TAG=$(basename "$D"); CV=${TAG#"$ID"-v}; A=$D/release
[[ $TAG =~ ^[a-z0-9][a-z0-9_-]*-v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "bad tag $TAG"; exit 1; }
NAME=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['name'])" "$D/components.json")
MIN=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['min_app'])" "$D/components.json")
SERIES=$(echo "$MIN" | cut -d. -f1-2)
KIND=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('kind','core'))" "$D/components.json")
if [ "$KIND" = patch ]; then
  PASSET=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['asset'])" "$D/components.json"); WHAT=patch
else PASSET=PixelTether-$TAG-core.zip; WHAT=core; fi
gh auth status >/dev/null 2>&1 || { echo "NOT LOGGED IN: run gh auth login first"; exit 2; }
if gh release view "$TAG" -R "$REPO" >/dev/null 2>&1 || gh api "repos/$REPO/git/ref/tags/$TAG" >/dev/null 2>&1; then
  echo "REFUSED: $TAG already exists on $REPO. Releases are never replaced: bump the core version."; exit 3
fi
grep -qE "^## $TAG\b" "$V/CHANGELOG.md" || { echo "CHANGELOG.md has no '## $TAG' section"; exit 1; }
for f in "$V/packaging/RELEASE-NOTES-$TAG.md" "$V/packaging/COMMIT-MSG-$TAG.txt"; do
  [ -f "$f" ] || { echo "missing $f"; exit 1; }; done
ASSETS="$PASSET PixelTether-$TAG-Source.zip"
for f in $ASSETS; do [ -f "$A/$f" ] || { echo "missing $A/$f"; exit 1; }; done
[ "$(ls "$A" | wc -l)" -eq 2 ] || { echo "$WHAT release dir must hold exactly 2 files"; ls "$A"; exit 1; }
(cd "$A" && sha256sum -c --quiet "$D/SHA256SUMS")
# --- repository export (history kept)
if [ -d "$RP/.git" ]; then mv "$RP/.git" /root/gbl/repo-git-keep; fi
bash "$V/tools/make_repo.sh" "$RP" 2>/dev/null | grep -E "files:|forbidden"
if [ -d /root/gbl/repo-git-keep ]; then rm -rf "$RP/.git"; mv /root/gbl/repo-git-keep "$RP/.git"; fi
cd "$RP"
git add -A
if ! git diff --cached --quiet; then
  git -c user.name=alemoraninstitucional-debug -c user.email=355136353+alemoraninstitucional-debug@users.noreply.github.com commit -q -F "$V/packaging/COMMIT-MSG-$TAG.txt"
fi
gh auth setup-git >/dev/null 2>&1 || true
git push -q origin main
# --- notes = notes file + checksums + manifest block
NOTES=$V/tmp/release-notes-$TAG.md
{ cat "$V/packaging/RELEASE-NOTES-$TAG.md"; printf '\n## SHA-256\n```\n'; cat "$D/SHA256SUMS"; printf '```\n\n';
  echo "Component manifest (read by the PixelTether app's core updater):"; echo
  python3 "$V/packaging/components.py" notes "$D/components.json"
  # Android twins this core can link with (read by the phone app's "Update official cores", TrustList.kt): one line per
  # build "sha256 size link_abi arm64-v8a gpsp X.Y.Z src:<12hex>" in $D/pt-trust.txt (tools/build_android.sh prints them)
  if [ -f "$D/pt-trust.txt" ]; then printf '\n```pt-trust\n'; cat "$D/pt-trust.txt"; printf '```\n'; fi; } > "$NOTES"
cd "$A"
gh release create "$TAG" -R "$REPO" --prerelease --latest=false \
  --title "$NAME $CV — $WHAT for PixelTether $SERIES.x" --notes-file "$NOTES" $ASSETS
gh release view "$TAG" -R "$REPO" --json url,isPrerelease,assets --jq '.url, .isPrerelease, (.assets[] | "\(.name) \(.size)")'
rm -rf /tmp/rv; mkdir /tmp/rv; cd /tmp/rv
gh release download "$TAG" -R "$REPO"
ls | wc -l; sha256sum -c "$D/SHA256SUMS"
rm -rf /tmp/rv
# the app's updater learns about it here (a patch has its own updater, melee.py)
[ "$KIND" = patch ] || REPO=$REPO bash "$V/tools/push_catalog.sh" "$TAG"
