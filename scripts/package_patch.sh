#!/bin/bash
# Package ONE patch release (manifest kind "patch": the app's Melee patch manager, backend/melee.py): dist/cores/<id>-v<X.Y.Z>/
# release/ holds exactly
#   PixelTether-<id>-v<X.Y.Z>-patch.zip    <top>/melee.aarch64 (our build of the port's binary) + README.txt + licenses/
#   PixelTether-<id>-v<X.Y.Z>-Source.zip   the sources of that build (git archive of the Melee port repository, licences included)
# plus dist/cores/<id>-v<X.Y.Z>/components.json (the manifest published in the release notes: schema 1, kind "patch",
# core, name, version, min_app, asset, upstream_tag, orig_sha256 / orig_size of the official binary, files) and SHA256SUMS.
# tools/publish_core.sh publishes it (same release layout as a core release). Builds nothing: run
#   bash /root/gbl/melee/pt_melee.sh all        (host tests + Android + PortMaster build)
# first. The version and the official binary it replaces come from packaging/patches/<id>.json; MIN_APP (default: the
# current app VERSION) is the oldest PixelTether that may apply it.
# Refuses: a dirty or different source tree than the build tree, a binary that is not an aarch64 ELF, a binary equal
# to the official one, any disc / ROM / BIOS file inside either zip.
# Usage: package_patch.sh melee
# Env: PT_DIST_DIR / PT_STAGE_DIR (output / scratch roots, tests), PT_MELEE_REPO (Melee port working copy),
#      PT_MELEE_BUILD_TREE (where pt_melee.sh built), PT_MELEE_BIN, PT_MELEE_LICENSES.
set -eu
V=$(cd "$(dirname "$0")/.." && pwd)
ID=${1:?usage: package_patch.sh <patch id>}
META=$V/packaging/patches/$ID.json
[ -f "$META" ] || { echo "unknown patch $ID (no $META)"; exit 1; }
mj() { python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$META" "$1"; }
PV=$(mj version); BINNAME=$(mj binary); UPTAG=$(mj upstream_tag); OSHA=$(mj orig_sha256); OSIZE=$(mj orig_size); PNAME=$(mj name)
APPV=$(python3 -c "import re,sys;print(re.search(r'^VERSION = \"([^\"]+)\"', open(sys.argv[1]).read(), re.M).group(1))" "$V/packaging/build_package.py")
MIN_APP=${MIN_APP:-$APPV}
TAG=$ID-v$PV
D=${PT_DIST_DIR:-$V/dist/cores}/$TAG; R=$D/release; S=${PT_STAGE_DIR:-$V/tmp}/patchstage-$ID
case $ID in
  melee)
    REPO=${PT_MELEE_REPO:-"/mnt/cc/Proyectos CLI/Pixel Tethering/melee-pt"}
    TREE=${PT_MELEE_BUILD_TREE:-/root/gbl/melee/src}
    NEWBIN=${PT_MELEE_BIN:-$TREE/dist/portmaster/melee/melee/$BINNAME}
    LICDIR=${PT_MELEE_LICENSES:-$TREE/dist/portmaster/melee/melee/licenses}
    DESC="Super Smash Bros. Melee (PortMaster port, github.com/zalo/melee)" ;;
  *) echo "unknown patch $ID"; exit 1 ;;
esac
G() { git -c safe.directory='*' -C "$REPO" "$@"; }
[ -z "$(G status --porcelain)" ] || { echo "$REPO has uncommitted changes: commit them first"; exit 1; }
REV=$(G rev-parse HEAD); SHORT=$(G rev-parse --short HEAD)
# the binary must come from exactly these sources: every file of the commit is byte-identical in the build tree
BAD=$(G ls-tree -r HEAD | while read -r mode type sha path; do
  [ "$type" = blob ] && [ "$mode" != 120000 ] || continue
  f="$TREE/$path"; [ -f "$f" ] || { echo "missing $path"; continue; }
  [ "$(G hash-object -- "$f")" = "$sha" ] || echo "differs $path"
done | head -5)
[ -z "$BAD" ] || { echo "build tree $TREE is not commit $SHORT (run pt_melee.sh):"; echo "$BAD"; exit 1; }
[ -f "$NEWBIN" ] || { echo "no $NEWBIN: run pt_melee.sh pm"; exit 1; }
[ -d "$LICDIR" ] || { echo "no $LICDIR"; exit 1; }
case "$(file -b "$NEWBIN")" in *"ELF 64-bit"*"ARM aarch64"*) ;; *) echo "$NEWBIN is not an aarch64 ELF"; exit 1;; esac
NSHA=$(sha256sum "$NEWBIN" | cut -c1-64); NSIZE=$(stat -c %s "$NEWBIN")
[ "$NSHA" != "$OSHA" ] || { echo "$NEWBIN is the official binary, not ours"; exit 1; }
rm -rf "$D" "$S"; mkdir -p "$R" "$S"
ASSET=PixelTether-$TAG-patch.zip
top=PixelTether-$TAG-patch
p=$S/z/$top
mkdir -p "$p/licenses"
cp "$NEWBIN" "$p/$BINNAME"
cp "$LICDIR"/* "$p/licenses/"
printf '%s %s for PixelTether %s or newer (PixelTether Melee patch, %s).\nIt replaces ONE file of the PortMaster port: %s, built from the Melee port sources of commit %s (PixelTether-%s-Source.zip) for the official PortMaster build %s (SHA-256 of the original %s, %s bytes).\nInstall the port with PortMaster first, put your own Melee US 1.02 disc image in melee/assets, then use the PixelTether app (Melee) to apply it: the app verifies this file, keeps the original as %s.orig and can remove the patch again.\nNo game data is included: the disc image is yours and is never read or uploaded by the app.\nlicenses/ = the licences of the components built into the binary.\n' \
  "$PNAME" "$PV" "$MIN_APP" "$DESC" "$BINNAME" "$SHORT" "$TAG" "$UPTAG" "$OSHA" "$OSIZE" "$BINNAME" > "$p/README.txt"
(cd "$S/z" && zip -qrX "$R/$ASSET" .)
# manifest (validated by the same function the app uses)
python3 - "$V" "$D/components.json" "$PNAME" "$PV" "$MIN_APP" "$ASSET" "$UPTAG" "$OSHA" "$OSIZE" "$BINNAME" "$NSHA" "$NSIZE" <<'PY'
import json, sys
v, out, name, ver, min_app, asset, tag, osha, osize, binary, nsha, nsize = sys.argv[1:13]
sys.path.insert(0, v + "/src/app/pixeltether/backend")
import corecatalog
m = {"schema": 1, "kind": "patch", "core": "melee", "name": name, "version": ver, "min_app": min_app, "asset": asset,
     "upstream_tag": tag, "orig_sha256": osha, "orig_size": int(osize), "binary": binary,
     "files": {binary: {"sha256": nsha, "size": int(nsize)}}}
try:
    corecatalog.validate_patch(m, len(json.dumps(m)))
except corecatalog.ManifestError as e:
    raise SystemExit("patch manifest does not validate: %s" % e)
with open(out, "w") as f:
    json.dump(m, f, indent=1, sort_keys=True)
    f.write("\n")
PY
# source snapshot: exactly the commit (memory-card saves of the port's validation folder are left out: user data, not source)
mkdir -p "$S/src"
G archive --format=tar HEAD | tar -x -C "$S/src"
find "$S/src" -type f -name '*.gci' -delete
printf 'Sources of the PixelTether Melee patch %s (%s).\nMelee port repository (github.com/zalo/melee, PixelTether branch) at commit %s, unmodified export of that commit\n(memory-card saves under native/validation/ are left out; licences are in native/licenses/).\nBuild: native/platform/portmaster/build_portmaster.sh (needs the flip-tools toolchain), host tests: ctest -L melee.\nThe binary in PixelTether-%s-patch.zip is %s (%s bytes, SHA-256 %s).\nNo game data is included: the user provides a Melee US 1.02 disc image.\n' \
  "$PV" "$TAG" "$REV" "$TAG" "$BINNAME" "$NSIZE" "$NSHA" > "$S/src/PIXELTETHER-SOURCE.txt"
(cd "$S/src" && zip -qrX "$R/PixelTether-$TAG-Source.zip" .)
# no disc / ROM / BIOS / save files in either zip
for z in "$R"/*.zip; do
  if unzip -Z1 "$z" | grep -qiE '\.(iso|gcm|ciso|rvz|nkit|gcz|wbfs|dol|rom|gba|gbc|gb|sav|gci|srm)$|(^|/)(gba_)?bios'; then
    echo "FORBIDDEN content in $(basename "$z")"; unzip -Z1 "$z" | grep -iE '\.(iso|gcm|ciso|rvz|nkit|gcz|wbfs|dol|rom|gba|gbc|gb|sav|gci|srm)$|(^|/)(gba_)?bios' | head -5; exit 1
  fi
done
(cd "$R" && sha256sum -- * > "$D/SHA256SUMS" && sha256sum -c --quiet "$D/SHA256SUMS" && echo "SHA256SUMS OK")
for z in "$R"/*.zip; do unzip -tq "$z" >/dev/null && echo "zip OK $(basename "$z")"; done
[ "$(ls "$R" | wc -l)" -eq 2 ] || { echo "release dir must hold exactly 2 files"; exit 1; }
rm -rf "$S"
echo "$TAG (min app $MIN_APP, sources $SHORT):"; ls -la "$R"
