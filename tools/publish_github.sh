#!/bin/bash
# Create the PRIVATE GitHub repository from the clean export and publish the v0.7 pre-release.
# Needs `gh auth login` done by the user. Usage: publish_github.sh [repo-name]
set -eu
V=/root/gbl/v07; R=/root/gbl/repo-v07; NAME=${1:-pixeltether}; TAG=v0.7.0
D=$V/dist/v0.7
gh auth status >/dev/null 2>&1 || { echo "NOT LOGGED IN: run gh auth login first"; exit 2; }
for f in pixeltether.zip PixelTether-v0.7-Universal.muxapp PixelTether-v0.7-cores-aarch64.zip PixelTether-v0.7-cores-armhf.zip SHA256SUMS; do
  [ -f "$D/$f" ] || { echo "missing $D/$f (run scripts/package_all.sh)"; exit 1; }
done
bash $V/tools/make_repo.sh "$R" | tail -3
cd "$R"
gh auth setup-git
OWNER=$(gh api user --jq .login)
if gh repo view "$OWNER/$NAME" >/dev/null 2>&1; then
  echo "repository $OWNER/$NAME already exists: pushing to it"
  git remote add origin "https://github.com/$OWNER/$NAME.git" 2>/dev/null || true
  git push -u origin main
else
  gh repo create "$NAME" --private --source . --remote origin --push \
    --description "Link two Linux retro handhelds by USB-C cable or Wi-Fi for GB/GBC/GBA link-cable games (gpSP + Gambatte libretro cores, PortMaster/muOS app)"
fi
gh repo edit "$OWNER/$NAME" --add-topic retro-handheld --add-topic libretro --add-topic link-cable \
  --add-topic portmaster --add-topic muos --add-topic gpsp --add-topic gambatte >/dev/null || true
# release: the two apps, the two cores per architecture, checksums
cd "$D"
sha256sum -c --quiet SHA256SUMS
if gh release view "$TAG" -R "$OWNER/$NAME" >/dev/null 2>&1; then
  gh release upload "$TAG" -R "$OWNER/$NAME" --clobber pixeltether.zip PixelTether-v0.7-Universal.muxapp \
    PixelTether-v0.7-cores-aarch64.zip PixelTether-v0.7-cores-armhf.zip SHA256SUMS
else
  gh release create "$TAG" -R "$OWNER/$NAME" --prerelease --title "PixelTether v0.7 (pre-release, untested on hardware)" \
    --notes-file "$V/packaging/RELEASE-NOTES-v0.7.md" \
    pixeltether.zip PixelTether-v0.7-Universal.muxapp PixelTether-v0.7-cores-aarch64.zip PixelTether-v0.7-cores-armhf.zip SHA256SUMS
fi
gh repo view "$OWNER/$NAME" --json url,visibility --jq '"\(.url) visibility=\(.visibility)"'
gh release view "$TAG" -R "$OWNER/$NAME" --json assets --jq '.assets[] | "\(.name) \(.size)"'
