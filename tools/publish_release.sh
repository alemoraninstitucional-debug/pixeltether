#!/bin/bash
# Push the clean source export to GitHub (keeping history) and publish release v$VER.0 with exactly
# three assets: pixeltether.zip (PortMaster), .muxapp (muOS), Source zip. Cores have their own releases (publish_core.sh) and are
# published only when they change; both apps carry the current gpSP and Gambatte. Last step: updates.json (push_catalog.sh).
# Checksums, the bundled core versions and the component manifest go into the release notes. Older releases
# and core releases (<id>-vX.Y.Z, tools/publish_core.sh) are left untouched.
# Versioning (from v0.8.0 on): every publish is a NEW version taken from packaging/build_package.py VERSION
# ("0.8" reads as 0.8.0 -> tag v0.8.0; "0.8.1" -> v0.8.1). An existing tag or release is never overwritten:
# the script refuses before touching the repository. Each version needs its own CHANGELOG entry and
# packaging/RELEASE-NOTES-v<VERSION>.md. (tmp/republish2.sh deleted v0.8.0 once, for its last in-place
# republish; that is not repeated.)
# Usage: publish_release.sh [owner/repo]
set -eu
V=/root/gbl/v07; R=/root/gbl/repo-v07
REPO=${1:-alemoraninstitucional-debug/pixeltether}
VER=$(python3 -c "import re,sys;print(re.search(r'^VERSION = \"([^\"]+)\"', open(sys.argv[1]).read(), re.M).group(1))" "$V/packaging/build_package.py")
SEMVER=$(python3 -c "import re,sys;p=[int(x) for x in re.findall(r'\\d+',sys.argv[1])[:3]];p+=[0]*(3-len(p));print('%d.%d.%d'%tuple(p))" "$VER")
TAG=v$SEMVER; D=$V/dist/v$VER; A=$D/release
gh auth status >/dev/null 2>&1 || { echo "NOT LOGGED IN: run gh auth login first"; exit 2; }
if gh release view "$TAG" -R "$REPO" >/dev/null 2>&1 || gh api "repos/$REPO/git/ref/tags/$TAG" >/dev/null 2>&1; then
  echo "REFUSED: $TAG already exists on $REPO. Releases are never replaced: bump VERSION in packaging/build_package.py"
  echo "and APP_VERSION in src/app/pixeltether/backend/contract.py, add a CHANGELOG entry and RELEASE-NOTES-v<new>.md."
  exit 3
fi
[ -f "$V/packaging/RELEASE-NOTES-v$VER.md" ] || { echo "missing packaging/RELEASE-NOTES-v$VER.md"; exit 1; }
grep -qE "^## v($VER|$SEMVER)\b" "$V/CHANGELOG.md" || { echo "CHANGELOG.md has no '## v$SEMVER' entry"; exit 1; }
ASSETS="pixeltether.zip PixelTether-v$VER.muxapp PixelTether-v$VER-Source.zip"
for f in $ASSETS; do [ -f "$A/$f" ] || { echo "missing $A/$f (run scripts/package_all.sh)"; exit 1; }; done
[ "$(ls "$A" | wc -l)" -eq 3 ] || { echo "release dir must hold exactly 3 files"; ls "$A"; exit 1; }
(cd "$A" && sha256sum -c --quiet "$D/SHA256SUMS")
# --- repository: regenerate the export, keep the existing history
if [ -d "$R/.git" ]; then mv "$R/.git" /root/gbl/repo-git-keep; fi
bash "$V/tools/make_repo.sh" "$R" 2>/dev/null | grep -E "files:|forbidden"
if [ -d /root/gbl/repo-git-keep ]; then rm -rf "$R/.git"; mv /root/gbl/repo-git-keep "$R/.git"; fi
cd "$R"
git add -A
if ! git diff --cached --quiet; then
  git -c user.name=alemoraninstitucional-debug -c user.email=355136353+alemoraninstitucional-debug@users.noreply.github.com commit -q -F "$V/packaging/COMMIT-MSG-v$VER.txt"
fi
gh auth setup-git >/dev/null 2>&1 || true
git push -q origin main
git log --oneline | head -3
# --- release notes = notes file + checksums
NOTES=$V/tmp/release-notes-$TAG.md
# + the bundled core versions and the component manifest the in-app updater reads (v0.8.2+)
{ cat "$V/packaging/RELEASE-NOTES-v$VER.md"; printf '\n## SHA-256\n```\n'; cat "$D/SHA256SUMS"; printf '```\n';
  if [ -f "$D/components-app.json" ]; then
    printf '\n## Bundled cores\n'
    python3 -c "import json,sys;m=json.load(open(sys.argv[1]));print(', '.join('%s %s'%(k,v['version']) for k,v in sorted(m['cores'].items())))" "$D/components-app.json"
    printf '\n'; python3 "$V/packaging/components.py" notes "$D/components-app.json"; fi; } > "$NOTES"
cd "$A"
gh release create "$TAG" -R "$REPO" --prerelease --title "PixelTether v$SEMVER (pre-release, in testing)" \
  --notes-file "$NOTES" $ASSETS
gh release view "$TAG" -R "$REPO" --json url,isPrerelease,assets --jq '.url, (.assets[] | "\(.name) \(.size)")'
# verify: download what GitHub serves and check it
rm -rf /tmp/rv; mkdir /tmp/rv; cd /tmp/rv
gh release download "$TAG" -R "$REPO"
ls | wc -l; sha256sum -c "$D/SHA256SUMS"
rm -rf /tmp/rv
REPO=$REPO bash "$V/tools/push_catalog.sh" "$TAG"
