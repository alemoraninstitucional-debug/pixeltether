#!/bin/bash
# Push the clean source export to GitHub (keeping history) and publish release v$VER.0 with exactly
# five assets: gpSP core zip, Gambatte core zip, pixeltether.zip (PortMaster), .muxapp (muOS), Source zip.
# Checksums go into the release notes. Older releases are left untouched.
# Usage: publish_release.sh [owner/repo]
set -eu
V=/root/gbl/v07; R=/root/gbl/repo-v07
REPO=${1:-alemoraninstitucional-debug/pixeltether}
VER=$(python3 -c "import re,sys;print(re.search(r'^VERSION = \"([^\"]+)\"', open(sys.argv[1]).read(), re.M).group(1))" "$V/packaging/build_package.py")
TAG=v$VER.0; D=$V/dist/v$VER; A=$D/release
gh auth status >/dev/null 2>&1 || { echo "NOT LOGGED IN: run gh auth login first"; exit 2; }
ASSETS="PixelTether-v$VER-gpSP-core.zip PixelTether-v$VER-Gambatte-core.zip pixeltether.zip PixelTether-v$VER.muxapp PixelTether-v$VER-Source.zip"
for f in $ASSETS; do [ -f "$A/$f" ] || { echo "missing $A/$f (run scripts/package_all.sh)"; exit 1; }; done
[ "$(ls "$A" | wc -l)" -eq 5 ] || { echo "release dir must hold exactly 5 files"; ls "$A"; exit 1; }
(cd "$A" && sha256sum -c --quiet "$D/SHA256SUMS")
# --- repository: regenerate the export, keep the existing history
if [ -d "$R/.git" ]; then mv "$R/.git" /root/gbl/repo-git-keep; fi
bash "$V/tools/make_repo.sh" "$R" 2>/dev/null | grep -E "files:|forbidden"
if [ -d /root/gbl/repo-git-keep ]; then rm -rf "$R/.git"; mv /root/gbl/repo-git-keep "$R/.git"; fi
cd "$R"
git add -A
if ! git diff --cached --quiet; then
  git -c user.name=pixeltether -c user.email=dev@pixeltether.local commit -q -F "$V/packaging/COMMIT-MSG-v$VER.txt"
fi
gh auth setup-git >/dev/null 2>&1 || true
git push -q origin main
git log --oneline | head -3
# --- release notes = notes file + checksums
NOTES=$V/tmp/release-notes-$TAG.md
{ cat "$V/packaging/RELEASE-NOTES-v$VER.md"; printf '\n## SHA-256\n```\n'; cat "$D/SHA256SUMS"; printf '```\n'; } > "$NOTES"
cd "$A"
if gh release view "$TAG" -R "$REPO" >/dev/null 2>&1; then
  gh release edit "$TAG" -R "$REPO" --notes-file "$NOTES" >/dev/null
  # keep exactly our 5 assets
  for old in $(gh release view "$TAG" -R "$REPO" --json assets --jq '.assets[].name'); do
    case " $ASSETS " in *" $old "*) ;; *) gh release delete-asset "$TAG" "$old" -R "$REPO" -y ;; esac
  done
  gh release upload "$TAG" -R "$REPO" --clobber $ASSETS
else
  gh release create "$TAG" -R "$REPO" --prerelease --title "PixelTether v$VER (pre-release, untested on hardware)" \
    --notes-file "$NOTES" $ASSETS
fi
gh release view "$TAG" -R "$REPO" --json url,isPrerelease,assets --jq '.url, (.assets[] | "\(.name) \(.size)")'
# verify: download what GitHub serves and check it
rm -rf /tmp/rv; mkdir /tmp/rv; cd /tmp/rv
gh release download "$TAG" -R "$REPO"
ls | wc -l; sha256sum -c "$D/SHA256SUMS"
rm -rf /tmp/rv
