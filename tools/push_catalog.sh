#!/bin/bash
# Put published releases into updates.json (the catalog the app's updater reads) and push it. Run by publish_release.sh and
# publish_core.sh once a release is online and its files verified, so the catalog never names something that is not there.
# Usage: push_catalog.sh <tag> [<tag> ...]
set -eu
V=/root/gbl/v07; R=/root/gbl/repo-v07; REPO=${REPO:-alemoraninstitucional-debug/pixeltether}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
for t in "$@"; do gh api "repos/$REPO/releases/tags/$t" > "$T/$t.json"; done
python3 "$V/tools/update_catalog.py" add "$V/updates.json" "$T"/*.json
cp "$V/updates.json" "$R/updates.json"; cd "$R"; git add updates.json
if git diff --cached --quiet; then echo "catalog: nothing to push"; exit 0; fi
git -c user.name=alemoraninstitucional-debug -c user.email=355136353+alemoraninstitucional-debug@users.noreply.github.com commit -q -m "updates.json: $*" -- updates.json
gh auth setup-git >/dev/null 2>&1 || true
git push -q origin main; git log --oneline -1
