#!/bin/bash
# Packages gpsp into a temp dir and checks: the core zip carries the Android twin (android-arm64/gpsp_libretro.so),
# pt-trust.txt describes exactly that file, the console manifest ignores the folder, and the release dir still holds 2 files.
# Run: tests/package_core_gpsp_test.sh   (needs build/gpsp-android-arm64 and the usual arm64/armhf gpsp builds)
set -eu
V=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
PT_DIST_DIR=$T/dist PT_STAGE_DIR=$T/stage "$V/scripts/package_core.sh" gpsp >"$T/log" 2>&1 || { cat "$T/log"; echo FAIL: package; exit 1; }
D=$(ls -d "$T"/dist/gpsp-v*); Z=$(ls "$D"/release/*-core.zip)
[ "$(ls "$D/release" | wc -l)" -eq 2 ] || { echo "FAIL: release must hold 2 files"; exit 1; }
[ "$(wc -l < "$D/pt-trust.txt")" -eq 1 ] || { echo "FAIL: pt-trust.txt must have exactly one line"; exit 1; }
python3 -I - "$Z" "$D" "$V" <<'PY'
import hashlib, json, re, sys, zipfile
z, d, v = sys.argv[1:]
zf = zipfile.ZipFile(z)
names = [n for n in zf.namelist() if n.endswith("/android-arm64/gpsp_libretro.so")]
assert len(names) == 1, names
top = names[0].split("/")[0]
assert names[0] == top + "/android-arm64/gpsp_libretro.so"
data = zf.read(names[0])
line = open(d + "/pt-trust.txt").read().split()
sha, size, labi, abi = line[:4]
build = " ".join(line[4:])
assert sha == hashlib.sha256(data).hexdigest(), "sha256"
assert int(size) == len(data), "size"
assert labi.isdigit() and abi == "arm64-v8a"
assert re.fullmatch(r"gpsp \d+\.\d+\.\d+ src:[0-9a-f]{12}", build), build
assert build.encode() in data, "build id not inside the twin"
assert data[:4] == b"\x7fELF"
man = json.load(open(d + "/components.json"))
assert sorted(man["files"]) == ["aarch64", "armhf"], man["files"]     # console manifest does not list the twin
assert build.split()[1] == man["version"], "twin version != core version"
sys.path.insert(0, v + "/src/app/pixeltether/backend")
import updater
out = updater.verify_core_zip(z, man)                                  # the console updater accepts the zip as is
assert sorted(out) == ["aarch64", "armhf"]
print("OK: twin %s (%s bytes) in %s, pt-trust matches, console verify_core_zip accepts the zip" % (build, size, zf.filename.split("/")[-1]))
PY
