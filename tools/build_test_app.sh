#!/bin/bash
# build_test_app.sh <out dir> <core zip>...: the app's two packages with these cores already inside, to try them on a
# console before they are published. NEVER for a release (an app release carries no core zips). The cores go in the way
# the app's own core update puts them: checked against their manifest.
set -eu
V=$(cd "$(dirname "$0")/.." && pwd); O=$(realpath -m "$1"); shift
S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
python3 "$V/packaging/build_package.py" --dist "$S/d" --stage "$S/s" --no-legacy-name > "$S/log" || { cat "$S/log"; exit 1; }
rm -rf "$O"; mkdir -p "$O"
for p in "$S"/d/*.muxapp "$S"/d/pixeltether.zip; do
  python3 -I - "$p" "$O" "$V/packaging" "$@" <<'P'
import json, os, shutil, sys, tempfile, zipfile
pkg, out, packaging, zips = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
t = tempfile.mkdtemp()
top = os.path.join(t, "x")
with zipfile.ZipFile(pkg) as z:
    z.extractall(top)
app = next(b for b, _d, f in os.walk(top) if "BUILD-ID" in f)
os.environ["PIXELTETHER_CONF_DIR"] = os.path.join(t, "conf")
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(app, "backend"))
import updater, coreversion
updater.app_dir = lambda: app
ups = []
for zp in zips:
    with zipfile.ZipFile(zp) as z:
        man = json.loads(z.read(next(n for n in z.namelist() if n.endswith("/components.json"))))
    man = coreversion.validate(man) or sys.exit("bad manifest in " + zp)
    ups.append({"core": man["core"], "name": man["core"], "version": man["version"], "_manifest": man, "_url": zp, "new": True,
                "asset": {"name": os.path.basename(zp), "size": os.path.getsize(zp)}})
def local(url, dest, *_a):
    shutil.copyfile(url, dest)
    return {"size": os.path.getsize(dest), "sha256": coreversion.sha256(dest)}
r = updater.apply_cores({"current": None, "_core_updates": ups}, local)
if r.get("failed"):
    sys.exit("cores left out: %s" % r["failed"])
sys.path.insert(0, packaging)
import build_package
name = os.path.basename(pkg).replace("-Universal", "-PRUEBA")
build_package.write_zip(top, os.path.join(out, name))
shutil.rmtree(t)
print(name, os.path.getsize(os.path.join(out, name)))
P
done
(cd "$O" && sha256sum -- * > SHA256SUMS)
