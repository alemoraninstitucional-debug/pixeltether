"""Core updater and data-driven core catalog (v0.8.2), against fakes (local): fake release list, fake downloads,
fake firmware trees. Covers: only gpSP newer, only Gambatte newer, app newer with the cores the same, everything
current, offline, a corrupt download and a failure mid-swap (rollback), core tags never change the app offer,
paging, min_app / unknown capability refused, malicious manifests rejected, a NEW core (snes) that this app has
never heard of installed through the 0.8.2 updater on muOS / ArkOS / Knulli trees, and `cores check` (modified,
corrupt, outdated cores)."""
import copy
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "fakes_fw"))
from cores_testlib import FwBase  # noqa: E402,I001
import contract  # noqa: E402
import corecatalog  # noqa: E402
import cores  # noqa: E402
import coreversion  # noqa: E402
import updater  # noqa: E402

APP = contract.APP_VERSION
ARCHES = ("aarch64", "armhf")
SNES_META = {"name": "SNES", "label": "PixelTether Link (SNES)", "stock": "snes9x_libretro.so",
             "capability": "link-serial", "systems": ["snes", "sfc", "superfami"],
             "playlists": {"snes": "Nintendo - Super Nintendo Entertainment System.lpl"},
             "es_ext": {"snes": ".sfc"}, "muos_folders": {"snes": ["Nintendo SNES-SFC", "SNES"]}}
NES_META = {"name": "FCEUmm", "label": "PixelTether Link (FCEUmm)", "stock": "fceumm_libretro.so",
            "capability": "link-serial", "systems": ["nes", "fds"],
            "playlists": {"nes": "Nintendo - Nintendo Entertainment System.lpl"},
            "es_ext": {"nes": ".nes"}, "muos_folders": {"nes": ["Nintendo NES-Famicom", "NES"]}}


def so_bytes(cid, ver, tag=b""):
    """A dummy core: ELF magic, the PixelTether marker / version string, filler."""
    return (b"\x7fELF" + b"\0" * 12 + ("PixelTether-core %s %s" % (cid, ver)).encode() + b"\0" + tag +
            b"LIBNAME=%s " % cid.encode() + b"x" * 300)


def stock_bytes(cid, tag=b""):
    """A dummy pinned stock core: ELF magic, no PixelTether-core version marker (unmodified upstream build)."""
    return b"\x7fELF" + b"\0" * 12 + b"upstream-stock-" + cid.encode() + b"-" + tag + b"s" * 200


def info_bytes(cid, ver, name=None):
    return ('display_name = "PixelTether Link (%s)"\ndisplay_version = "%s"\n' % (name or cid, ver)).encode()


def fi(b):
    return {"sha256": hashlib.sha256(b).hexdigest(), "size": len(b)}


def core_zip(cid, ver, meta=None, min_app=APP, capability=None, arches=ARCHES, so_override=None, extra=None,
             stock=None, stock_override=None):
    """(zip bytes, manifest) of a core release asset."""
    meta = copy.deepcopy(meta or corecatalog.BUILTIN_META.get(cid) or SNES_META)
    asset = "PixelTether-%s-v%s-core.zip" % (cid, ver)
    top = "PixelTether-%s-v%s-core" % (cid, ver)
    so, info = so_override or so_bytes(cid, ver), info_bytes(cid, ver, meta.get("name"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for a in arches:
            z.writestr("%s/%s/%s_pixeltether_libretro.so" % (top, a, cid), so)
            if stock is not None:
                z.writestr("%s/%s/%s_pixeltether_stock.so" % (top, a, cid),
                           stock_override if stock_override is not None else stock)
        z.writestr("%s/%s_pixeltether_libretro.info" % (top, cid), info)
        z.writestr("%s/README.txt" % top, "core")
        for name, data in (extra or {}).items():
            z.writestr("%s/%s" % (top, name), data)
    files = {a: {"so": fi(so_bytes(cid, ver)), "info": fi(info)} for a in arches}
    man = dict(meta, schema=1, kind="core", core=cid, version=ver, min_app=min_app, asset=asset,
               so="%s_pixeltether_libretro.so" % cid, info="%s_pixeltether_libretro.info" % cid,
               files=files)
    if stock is not None:
        man["stock_so"] = "%s_pixeltether_stock.so" % cid
        for a in arches:
            man["files"][a]["stock"] = fi(stock)
    if capability:
        man["capability"] = capability
    return buf.getvalue(), man


def body(man):
    return "Notes.\n\n```json pixeltether-components\n%s\n```\n" % json.dumps(man)


def core_release(cid, ver, blob, man, date="2026-12-20T10:00:00Z", digest=True):
    return {"tag_name": "%s-v%s" % (cid, ver), "draft": False, "prerelease": True, "published_at": date,
            "body": body(man),
            "assets": [{"name": man["asset"], "size": len(blob), "updated_at": date,
                        "browser_download_url": "https://dl/%s-v%s/%s" % (cid, ver, man["asset"]),
                        "digest": ("sha256:" + hashlib.sha256(blob).hexdigest()) if digest else None}]}


def app_release(ver, assets=(), date="2026-12-05T10:00:00Z"):
    return {"tag_name": "v%s" % ver, "draft": False, "prerelease": True, "published_at": date, "body": "app",
            "assets": [{"name": n, "size": len(b), "browser_download_url": "https://dl/v%s/%s" % (ver, n),
                        "updated_at": date, "digest": "sha256:" + hashlib.sha256(b).hexdigest()} for n, b in assets]}


class Fake(object):
    catalog = None                  # bytes of updates.json; None: the repository has none (the release list is used)

    def __init__(self, releases, blobs, per_page=None):
        self.releases, self.blobs, self.urls, self.per_page = releases, blobs, [], per_page

    def __call__(self, url, dest=None, limit=1 << 30, accept=None, timeout=None):
        self.urls.append(url)
        if url == updater.CATALOG_URL:
            if self.catalog is None:
                raise updater.UpdateError("msg.update_failed", "HTTP 404")
            data = self.catalog
        elif url.startswith(updater.API_URL):
            page = int(url.split("page=")[-1]) if "&page=" in url else 1
            rel = self.releases
            if self.per_page:
                rel = rel[(page - 1) * self.per_page: page * self.per_page]
            data = json.dumps(rel).encode()
        else:
            if url not in self.blobs:
                raise updater.UpdateError("msg.update_offline", "no route")
            data = self.blobs[url]
        if len(data) > limit:
            raise updater.UpdateError("msg.update_bad_package", "too large")
        return updater._read_into(io.BytesIO(data).read, dest, limit)


def write_app_cores(app, versions, arches=ARCHES, variant="glibc2.28"):
    """App cores folder with versioned dummy cores + variants.json + components.json (like build_package.py)."""
    cd = os.path.join(app, "cores")
    os.makedirs(cd, exist_ok=True)
    with open(os.path.join(cd, "variants.json"), "w") as f:
        json.dump({"default": variant, "variants": [{"name": variant, "arches": list(arches)}]}, f)
    man = {"schema": 1, "kind": "app", "app": APP, "cores": {}}
    for cid, ver in versions.items():
        for a in arches:
            d = os.path.join(cd, a, variant)
            os.makedirs(d, exist_ok=True)
            so, info = so_bytes(cid, ver), info_bytes(cid, ver)
            with open(os.path.join(d, "%s_pixeltether_libretro.so" % cid), "wb") as f:
                f.write(so)
            with open(os.path.join(d, "%s_pixeltether_libretro.info" % cid), "wb") as f:
                f.write(info)
            man["cores"].setdefault(cid, {"version": ver, "files": {}})["files"][a] = {"so": fi(so), "info": fi(info)}
    with open(os.path.join(cd, "components.json"), "w") as f:
        json.dump(man, f)


def tree(d):
    out = {}
    for base, _dirs, files in os.walk(d):
        for fn in files:
            p = os.path.join(base, fn)
            with open(p, "rb") as f:
                out[os.path.relpath(p, d)] = f.read()
    return out


class UpdBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ptcu_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.parent = os.path.join(self.tmp, "ports")
        self.app = os.path.join(self.parent, "pixeltether")
        os.makedirs(os.path.join(self.app, "backend"))
        with open(os.path.join(self.app, "backend", "contract.py"), "w") as f:
            f.write('APP_VERSION = "%s"\n' % APP)
        with open(os.path.join(self.parent, "PixelTether.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        write_app_cores(self.app, {"gpsp": "1.0.0", "gambatte": "1.0.0"})
        env = mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_UPDATE_APP_DIR": self.app,
                                           "PIXELTETHER_FW_ROOT": self.tmp, "PIXELTETHER_PROC_ROOT": self.tmp,
                                           "PIXELTETHER_STATUS": os.path.join(self.tmp, "run", "status.json")})
        env.start()
        self.addCleanup(env.stop)

    def fake(self, releases, blobs=None, **kw):
        return Fake(releases, blobs or {}, **kw)


class CheckAndApply(UpdBase):
    def releases(self, *cores_):
        rels, blobs = [app_release(APP)], {}
        for cid, ver in cores_:
            blob, man = core_zip(cid, ver)
            r = core_release(cid, ver, blob, man)
            rels.append(r)
            blobs[r["assets"][0]["browser_download_url"]] = blob
        return rels, blobs

    def test_only_gpsp_newer_downloads_only_gpsp(self):
        rels, blobs = self.releases(("gpsp", "1.0.1"), ("gambatte", "1.0.0"))
        f = self.fake(rels, blobs)
        info = updater.check(f)
        self.assertEqual((info["kind"], info["update"], info["app_update"]), ("cores", True, False))
        self.assertEqual([(u["core"], u["version"], u["from"]) for u in info["core_updates"]], [("gpsp", "1.0.1", "1.0.0")])
        before = tree(self.app)
        res = updater.apply(f, info)
        self.assertEqual((res["installed"], res["kind"], res["to"]), (True, "cores", {"gpsp": "1.0.1"}))
        downloads = [u for u in f.urls if not u.startswith((updater.API_URL, updater.CATALOG_URL))]
        self.assertEqual(downloads, ["https://dl/gpsp-v1.0.1/PixelTether-gpsp-v1.0.1-core.zip"], "only the gpSP zip")
        after = tree(self.app)
        changed = sorted(k for k in after if before.get(k) != after[k])
        self.assertEqual(changed, ["cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.info",
                                   "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so",
                                   "cores/armhf/glibc2.28/gpsp_pixeltether_libretro.info",
                                   "cores/armhf/glibc2.28/gpsp_pixeltether_libretro.so", "cores/components.json"])
        self.assertEqual(coreversion.bundled_versions(self.app), {"gpsp": "1.0.1", "gambatte": "1.0.0"})
        self.assertEqual(coreversion.so_version(os.path.join(self.app, "cores/armhf/glibc2.28/gpsp_pixeltether_libretro.so")),
                         ("gpsp", "1.0.1"))
        self.assertFalse(os.path.exists(os.path.join(self.parent, updater.STAGING)))
        again = updater.check(self.fake(rels, blobs))
        self.assertEqual((again["update"], again["kind"]), (False, None), "up to date afterwards")

    def test_only_gambatte_newer(self):
        rels, blobs = self.releases(("gambatte", "1.1.0"))
        info = updater.check(self.fake(rels, blobs))
        self.assertEqual([u["core"] for u in info["core_updates"]], ["gambatte"])
        self.assertEqual(info["download_bytes"], len(next(iter(blobs.values()))))
        updater.apply(self.fake(rels, blobs), info)
        self.assertEqual(coreversion.bundled_versions(self.app), {"gpsp": "1.0.0", "gambatte": "1.1.0"})

    def test_newest_core_release_wins_and_older_are_ignored(self):
        rels, blobs = self.releases(("gambatte", "1.0.0"), ("gambatte", "1.2.0"), ("gambatte", "1.1.0"))
        info = updater.check(self.fake(rels, blobs))
        self.assertEqual([u["version"] for u in info["core_updates"]], ["1.2.0"])

    def test_everything_current(self):
        rels, blobs = self.releases(("gpsp", "1.0.0"), ("gambatte", "1.0.0"))
        info = updater.check(self.fake(rels, blobs))
        self.assertEqual((info["update"], info["kind"], info["core_updates"]), (False, None, []))
        self.assertEqual(updater.apply(self.fake(rels, blobs), info)["installed"], False)

    def test_app_newer_cores_same_uses_the_app_flow_and_no_core_zip(self):
        nxt = updater.parse_version(APP)
        newer = "%d.%d.%d" % (nxt[0], nxt[1], nxt[2] + 1)
        rels = [app_release(APP), app_release(newer, [("pixeltether.zip", b"zip")])]
        blob, man = core_zip("gambatte", "1.0.0")
        rels.append(core_release("gambatte", "1.0.0", blob, man))
        f = self.fake(rels, {})
        info = updater.check(f)
        self.assertEqual((info["kind"], info["latest"], info["core_updates"]), ("app", newer, []))
        self.assertEqual([u for u in f.urls if not u.startswith((updater.API_URL, updater.CATALOG_URL))], [])

    def test_core_tags_never_change_the_app_offer(self):
        base = updater.check(self.fake([app_release(APP)]))
        blob, man = core_zip("gpsp", "9.9.9")
        weird = [app_release(APP), core_release("gpsp", "9.9.9", blob, man),
                 {"tag_name": "gambatte-v99.0.0", "draft": False, "published_at": "2030-01-01", "assets": []},
                 {"tag_name": "nes-v1.0.0", "draft": False, "published_at": "2030-01-01", "assets": []}]
        info = updater.check(self.fake(weird, {}))
        for k in ("current", "latest", "tag", "app_update"):
            self.assertEqual(info[k], base[k], k)
        for t in ("gpsp-v9.9.9", "gambatte-v1.1.0", "snes-v1.0.0", "neogeo-v0.1.0"):
            self.assertIsNone(updater.parse_version(t), t)

    def test_paged_release_list(self):
        rels = [app_release(APP)] + [{"tag_name": "x%d" % i, "draft": False, "assets": []} for i in range(150)]
        blob, man = core_zip("gpsp", "1.0.1")
        r = core_release("gpsp", "1.0.1", blob, man)
        rels.append(r)
        f = Fake(rels, {r["assets"][0]["browser_download_url"]: blob}, per_page=100)
        with mock.patch.object(updater, "PER_PAGE", 100):
            info = updater.check(f)
        self.assertEqual([u["core"] for u in info["core_updates"]], ["gpsp"])
        self.assertEqual(len([u for u in f.urls if u.startswith(updater.API_URL)]), 2)

    def test_offline(self):
        def down(*a, **k):
            raise updater.UpdateError("msg.update_offline", "no route")
        with self.assertRaises(updater.UpdateError) as cm:
            updater.check(down)
        self.assertEqual(cm.exception.key, "msg.update_offline")
        self.assertEqual(coreversion.bundled_versions(self.app), {"gpsp": "1.0.0", "gambatte": "1.0.0"})

    def test_corrupt_download_changes_nothing(self):
        rels, blobs = self.releases(("gpsp", "1.0.1"))
        url = next(iter(blobs))
        good = blobs[url]
        before = tree(self.app)
        for bad in (good[:-10] + b"0123456789",                     # sha256 differs from the API digest
                    None):                                          # API sha ok, file inside does not match manifest
            if bad is None:
                blob, man = core_zip("gpsp", "1.0.1", so_override=so_bytes("gpsp", "1.0.1", tag=b"EVIL"))
                r = core_release("gpsp", "1.0.1", blob, man)
                rels2, blobs2 = [app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob}
            else:
                rels2, blobs2 = rels, {url: bad}
            info = updater.check(self.fake(rels2, blobs2))
            with self.assertRaises(updater.UpdateError) as cm:
                updater.apply(self.fake(rels2, blobs2), info)
            self.assertEqual(cm.exception.key, "msg.update_bad_package")
            self.assertEqual(tree(self.app), before)
            self.assertFalse(os.path.exists(os.path.join(self.parent, updater.STAGING)))

    def test_failure_mid_swap_rolls_back(self):
        rels, blobs = self.releases(("gpsp", "1.0.1"), ("gambatte", "1.0.1"))
        before = tree(self.app)
        info = updater.check(self.fake(rels, blobs))
        real = os.replace
        n = []

        def flaky(a, b):
            n.append(a)
            if len(n) == 6:
                raise OSError(28, "No space left on device")
            return real(a, b)
        with mock.patch.object(updater.os, "replace", flaky):
            with self.assertRaises(updater.UpdateError):
                updater.apply(self.fake(rels, blobs), info)
        self.assertEqual(tree(self.app), before, "every swapped file restored")

    def test_too_new_for_this_app_is_not_offered(self):
        blob, man = core_zip("gambatte", "2.0.0", min_app="9.0.0")
        info = updater.check(self.fake([app_release(APP), core_release("gambatte", "2.0.0", blob, man)]))
        self.assertEqual(info["core_updates"], [])
        self.assertEqual([(u["core"], u["version"]) for u in info["core_unsupported"]], [("gambatte", "2.0.0")])
        self.assertTrue(info["cores"]["gambatte"]["needs_app"])

    def test_unknown_capability_is_refused_cleanly(self):
        blob, man = core_zip("neogeo", "1.0.0", meta=dict(SNES_META, name="N64", systems=["neogeo"], playlists={},
                                                       es_ext={}, muos_folders={}), capability="netplay-lockstep")
        f = self.fake([app_release(APP), core_release("neogeo", "1.0.0", blob, man)])
        info = updater.check(f)
        self.assertEqual((info["update"], info["core_updates"]), (False, []))
        self.assertEqual(info["core_unsupported"][0]["capability"], "netplay-lockstep")
        self.assertEqual([u for u in f.urls if not u.startswith((updater.API_URL, updater.CATALOG_URL))], [],
                         "nothing downloaded")

    def test_new_core_is_offered_and_lands_in_the_catalog(self):
        rels, blobs = self.releases(("snes", "1.0.0"))
        info = updater.check(self.fake(rels, blobs))
        self.assertEqual([(u["core"], u["new"], u["name"]) for u in info["core_updates"]], [("snes", True, "SNES")])
        res = updater.apply(self.fake(rels, blobs), info)
        self.assertEqual(res["new"], ["snes"])
        cat = corecatalog.load(self.app)
        self.assertEqual(list(cat), ["snes"])
        self.assertEqual(cat["snes"]["systems"], ["snes", "sfc"], "unknown system 'superfami' ignored")
        self.assertEqual(coreversion.bundled_versions(self.app)["snes"], "1.0.0")

    def test_core_zip_with_pinned_stock_verified_and_applied(self):
        stk = stock_bytes("nes", b"v1")
        blob, man = core_zip("nes", "1.4.0", meta=NES_META, stock=stk)
        r = core_release("nes", "1.4.0", blob, man)
        f = self.fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
        info = updater.check(f)
        self.assertEqual([u["core"] for u in info["core_updates"]], ["nes"])
        res = updater.apply(f, info)
        self.assertTrue(res["installed"])
        for a in ARCHES:
            p = os.path.join(self.app, "cores", a, "glibc2.28", "nes_pixeltether_stock.so")
            self.assertTrue(os.path.isfile(p), p)
            with open(p, "rb") as fp:
                self.assertEqual(fp.read(), stk)
        cat = corecatalog.load(self.app)
        self.assertEqual(cat["nes"]["stock_so"], "nes_pixeltether_stock.so")
        self.assertEqual(corecatalog.spec_of(cat["nes"])["stock_so"], "nes_pixeltether_stock.so")
        self.assertEqual(coreversion.bundled_versions(self.app)["nes"], "1.4.0")

    def test_corrupt_or_non_elf_pinned_stock_rejected(self):
        before = tree(self.app)
        stk = stock_bytes("nes", b"good")
        for label, bad_stk, drop_member in (
            ("sha mismatch", stock_bytes("nes", b"evil"), False),
            ("not an ELF", b"NOT-ELF" + b"x" * 200, False),
            ("missing member", None, True),
        ):
            if drop_member:
                blob, man = core_zip("nes", "1.4.0", meta=NES_META)
                man["stock_so"] = "nes_pixeltether_stock.so"
                for a in ARCHES:
                    man["files"][a]["stock"] = fi(stk)
            elif label == "not an ELF":
                blob, man = core_zip("nes", "1.4.0", meta=NES_META, stock=bad_stk)
            else:
                blob, man = core_zip("nes", "1.4.0", meta=NES_META, stock=stk, stock_override=bad_stk)
            r = core_release("nes", "1.4.0", blob, man)
            f = self.fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
            info = updater.check(f)
            with self.assertRaises(updater.UpdateError, msg=label) as cm:
                updater.apply(f, info)
            self.assertEqual(cm.exception.key, "msg.update_bad_package", label)
            self.assertEqual(tree(self.app), before, label)


class AndroidTwinInZip(UpdBase):
    """Core zips may carry android-arm64/ builds for the phone app: the console updater must ignore them."""
    def test_verify_ignores_android_twin_folder(self):
        blob, man = core_zip("gpsp", "2.0.1", extra={"android-arm64/gpsp_libretro.so": b"\x7fELFtwin" + b"x" * 64})
        p = os.path.join(self.tmp, "g.zip")
        with open(p, "wb") as f:
            f.write(blob)
        out = updater.verify_core_zip(p, man)
        self.assertEqual(sorted(out), ["aarch64", "armhf"])
        self.assertFalse([m for a in out.values() for m in a.values() if "android" in m])

    def test_verify_and_apply_ignore_neogeo_android_folder(self):
        meta = {"name": "Neo Geo", "label": "PixelTether Link (FBNeo)", "stock": "fbneo_libretro.so",
                "capability": "link-serial", "systems": ["neogeo"],
                "playlists": {"neogeo": "SNK - Neo Geo.lpl"}, "es_ext": {"neogeo": ".zip"},
                "muos_folders": {"neogeo": ["SNK Neo Geo", "NEOGEO"]}}
        extra = {
            "android-arm64/neogeo_pixeltether_libretro.so": b"\x7fELFng" + b"x" * 64,
            "android-arm64/fbneo_libretro.so": b"\x7fELFfbneo" + b"y" * 128,
        }
        blob, man = core_zip("neogeo", "1.1.0", meta=meta, extra=extra)
        p = os.path.join(self.tmp, "ng.zip")
        with open(p, "wb") as f:
            f.write(blob)
        out = updater.verify_core_zip(p, man)
        self.assertEqual(sorted(out), ["aarch64", "armhf"])
        self.assertFalse([m for a in out.values() for m in a.values() if "android" in m])
        r = core_release("neogeo", "1.1.0", blob, man)
        f = self.fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
        info = updater.check(f)
        self.assertEqual([u["core"] for u in info["core_updates"]], ["neogeo"])
        res = updater.apply(f, info)
        self.assertTrue(res["installed"])
        self.assertFalse(os.path.exists(os.path.join(self.app, "cores", "android-arm64")))
        all_files = tree(self.app)
        self.assertFalse([k for k in all_files if "fbneo_libretro.so" in k or "android-arm64" in k])


class Manifests(unittest.TestCase):
    def good(self):
        return core_zip("snes", "1.0.0")[1]

    def test_good_manifest(self):
        out = corecatalog.validate_core(self.good())
        self.assertEqual(out["core"], "snes")
        self.assertIsNone(out["stock_so"])
        self.assertIsNone(corecatalog.spec_of(out)["stock_so"])

    def test_manifest_with_pinned_stock_so(self):
        m = core_zip("nes", "1.4.0", meta=NES_META, stock=stock_bytes("nes"))[1]
        out = corecatalog.validate_core(m)
        self.assertEqual(out["stock_so"], "nes_pixeltether_stock.so")
        self.assertIn("stock", out["files"]["aarch64"])
        self.assertEqual(corecatalog.spec_of(out)["stock_so"], "nes_pixeltether_stock.so")

    def test_bad_stock_so_rejected(self):
        base = core_zip("nes", "1.4.0", meta=NES_META, stock=stock_bytes("nes"))[1]
        for bad_val in ("../nes_pixeltether_stock.so", "/usr/lib/nes_pixeltether_stock.so",
                        "snes_pixeltether_stock.so", "fceumm_libretro.so",
                        "nes_pixeltether_libretro.so", "", 123):
            m = copy.deepcopy(base)
            m["stock_so"] = bad_val
            with self.assertRaises(corecatalog.ManifestError, msg="stock_so=%r" % (bad_val,)):
                corecatalog.validate_core(m)
            self.assertIsNone(coreversion.from_release_body(body(m)), "stock_so=%r" % (bad_val,))
        for label, bad_entry in (("bad sha", {"sha256": "zz", "size": 100}),
                                 ("huge size", {"sha256": "0" * 64, "size": 1 << 40}),
                                 ("zero size", {"sha256": "0" * 64, "size": 0}),
                                 ("bool size", {"sha256": "0" * 64, "size": True}),
                                 ("none entry", None)):
            m = copy.deepcopy(base)
            m["files"]["aarch64"]["stock"] = bad_entry
            with self.assertRaises(corecatalog.ManifestError, msg=label):
                corecatalog.validate_core(m)

    def test_malicious_manifests_rejected(self):
        bad = []
        for k, v in (("core", "../etc"), ("core", "SNES"), ("core", "a" * 40), ("so", "../../lib/x.so"),
                     ("so", "/usr/lib/libc.so"), ("info", "snes_pixeltether_libretro.info/../x"),
                     ("asset", "../x.zip"), ("asset", "x.sh"), ("version", "1.0"), ("min_app", "latest"),
                     ("capability", "rm -rf /"), ("stock", "../snes9x_libretro.so"), ("label", "<script>"),
                     ("systems", "snes"), ("systems", ["snes"] * 40), ("schema", 2), ("kind", "app"),
                     ("muos_folders", {"snes": ["../../root"]}), ("playlists", {"snes": "/etc/passwd"}),
                     ("es_ext", {"snes": ".sfc;rm"})):
            m = self.good()
            m[k] = v
            bad.append((k, v, m))
        m = self.good()
        m["files"]["aarch64"]["so"]["size"] = 1 << 40
        bad.append(("size", "huge", m))
        m = self.good()
        m["files"]["../x"] = m["files"]["aarch64"]
        bad.append(("arch", "../x", m))
        m = self.good()
        m["files"]["aarch64"]["so"]["sha256"] = "zz"
        bad.append(("sha", "zz", m))
        for k, v, m in bad:
            with self.assertRaises(corecatalog.ManifestError, msg="%s=%r" % (k, v)):
                corecatalog.validate_core(m)
            self.assertIsNone(coreversion.from_release_body(body(m)), "%s=%r" % (k, v))
        huge = body(self.good()).replace("Notes.", "Notes.") .replace('"name": "SNES"', '"name": "SNES", "pad": "%s"' % ("x" * 70000))
        self.assertIsNone(coreversion.from_release_body(huge), "manifest over 64 KiB")

    def test_unknown_systems_ignored_and_reserved_ids(self):
        m = self.good()
        m["systems"] = ["snes", "holodeck"]
        self.assertEqual(corecatalog.validate_core(m)["systems"], ["snes"])
        self.assertEqual(corecatalog.RESERVED_IDS, ("nes", "snes", "neogeo", "n64"))

    def test_catalog_never_overrides_builtin_cores(self):
        with tempfile.TemporaryDirectory() as t:
            write_app_cores(t, {"gpsp": "1.0.0", "gambatte": "1.0.0"})
            cd = corecatalog.catalog_dir(t)
            os.makedirs(cd)
            fake = core_zip("gpsp", "1.0.0", meta=dict(SNES_META, name="evil"))[1]
            with open(os.path.join(cd, "gpsp.json"), "w") as f:
                json.dump(fake, f)
            self.assertEqual(corecatalog.load(t), {})


class NewCoreOnFirmware:
    """Mixin: the snes core arrives through the 0.8.2 updater (no app change) and installs like the built-ins."""

    def test_new_core_installs_and_assigns(self):
        write_app_cores(self.app, {"gpsp": "1.0.0", "gambatte": "1.0.0"}, arches=(self.ra_arch or "aarch64",))
        blob, man = core_zip("snes", "1.0.0", arches=(self.ra_arch or "aarch64",))
        r = core_release("snes", "1.0.0", blob, man)
        f = Fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_UPDATE_APP_DIR": self.app,
                                          "PIXELTETHER_FW_ROOT": self.root}):
            info = updater.check(f)
            self.assertEqual([u["core"] for u in info["core_updates"]], ["snes"])
            updater.apply(f, info)
        rc, res = self.run_cmd("install")
        self.assertEqual(rc, 0, res)
        self.assertIn("snes", res["cores"])
        self.assertEqual(res["default_mapping"].get("snes"), "snes")
        man = self.manifest()
        paths = [e["path"] for e in man["entries"] if e["core"] == "snes"]
        self.assertEqual(sorted(os.path.basename(p) for p in paths),
                         ["snes_pixeltether_libretro.info", "snes_pixeltether_libretro.so"])
        for p in paths:
            self.assertTrue(os.path.isfile(os.path.realpath(os.path.join(self.root, p.lstrip("/")))) or
                            self.kind == "knulli", p)
        rc, chk = self.run_cmd("check")
        self.assertEqual(chk["cores"]["snes"]["state"], "ok")
        self.assertEqual(chk["cores"]["snes"]["installed"], "1.0.0")
        snap = self.tree_snapshot("/run")
        rc, again = self.run_cmd("install")
        self.assertEqual(sorted(again["unchanged"]), ["gambatte", "gpsp", "snes"], "second run changes nothing")
        self.assertEqual(self.tree_snapshot("/run"), snap)
        rc, u = self.run_cmd("uninstall")
        self.assertEqual(rc, 0, u)
        self.assertFalse([e for e in self.manifest()["entries"] if e["core"] == "snes"])
        cores.load_catalog(os.path.join(self.t, "nowhere"))        # leave the module tables as built


class MuosNewCore(NewCoreOnFirmware, FwBase):
    kind = "muos"

    def test_set_default_for_the_new_system(self):
        write_app_cores(self.app, {"gpsp": "1.0.0", "gambatte": "1.0.0"}, arches=("aarch64",))
        blob, man = core_zip("snes", "1.0.0", arches=("aarch64",))
        r = core_release("snes", "1.0.0", blob, man)
        f = Fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_UPDATE_APP_DIR": self.app,
                                          "PIXELTETHER_FW_ROOT": self.root}):
            updater.apply(f, updater.check(f))
        os.makedirs(os.path.join(self.root, "mnt/mmc/ROMS/Nintendo SNES-SFC"))
        self.assertEqual(self.run_cmd("install")[0], 0)
        rc, res = self.run_cmd("set-default", "snes", "snes")
        self.assertEqual(rc, 0, res)
        d = res["defaults"][0]
        self.assertEqual((d["verified_config"], d["verification"]["effective_core"]),
                         (True, "snes_pixeltether_libretro.so"), res)
        self.assertEqual(d["changes"], ["opt/muos/share/info/override/snes.sh"])
        self.assertIn("snes_pixeltether_libretro", self.read("/opt/muos/share/info/override/snes.sh").decode())
        cores.load_catalog(os.path.join(self.t, "nowhere"))


class ArkosNewCore(NewCoreOnFirmware, FwBase):
    kind = "arkos"


class KnulliNewCore(NewCoreOnFirmware, FwBase):
    kind = "knulli"

    def setUp(self):
        FwBase.setUp(self)
        from test_cores_knulli_overlay import FakeMounts
        self.m = FakeMounts(self.root)
        for p in self.m.patch():
            p.start()
            self.addCleanup(p.stop)


class CheckInstalled(FwBase):
    kind = "muos"

    def setUp(self):
        FwBase.setUp(self)
        os.makedirs(os.path.join(self.root, "opt/muos/share/emulator/retroarch/info"))   # muOS 2601+ info folder
        write_app_cores(self.app, {"gpsp": "1.0.0", "gambatte": "1.0.0"}, arches=("aarch64",))
        self.assertEqual(self.run_cmd("install")[0], 0)

    def core_path(self, cid):
        e = next(e for e in self.manifest()["entries"] if e["core"] == cid and e["kind"] == "core")
        return os.path.join(self.root, e["path"].lstrip("/"))

    def state(self, cid):
        return self.run_cmd("check")[1]["cores"][cid]

    def test_all_ok(self):
        rc, c = self.run_cmd("check")
        self.assertEqual({k: v["state"] for k, v in c["cores"].items()}, {"gpsp": "ok", "gambatte": "ok"})
        self.assertFalse(c["needs_repair"])

    def test_modified_core_detected_and_repaired(self):
        with open(self.core_path("gambatte"), "ab") as f:
            f.write(b"patched by someone")
        self.assertEqual(self.state("gambatte")["state"], "modified")
        rc, t = self.run_cmd("tidy")
        self.assertTrue(os.path.isfile(self.core_path("gambatte")), "tidy never removes the installed path")
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.assertEqual(self.state("gambatte")["state"], "ok")

    def test_corrupt_core_detected_and_repaired(self):
        with open(self.core_path("gpsp"), "wb") as f:
            f.write(b"\0" * 64)
        self.assertEqual(self.state("gpsp")["state"], "corrupt")
        rc, res = self.run_cmd("install")
        self.assertEqual(rc, 0, res)
        self.assertEqual(self.state("gpsp")["state"], "ok")

    def test_outdated_after_a_core_update_in_the_app(self):
        write_app_cores(self.app, {"gpsp": "1.0.1", "gambatte": "1.0.0"}, arches=("aarch64",))
        s = self.state("gpsp")
        self.assertEqual((s["state"], s["installed"], s["bundled"], s["needs_repair"]), ("outdated", "1.0.0", "1.0.1", True))
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.assertEqual(self.state("gpsp")["state"], "ok")

    def test_missing_and_duplicate(self):
        os.unlink(self.core_path("gpsp"))
        self.assertEqual(self.state("gpsp")["state"], "missing")
        self.write("/opt/muos/share/info/core_info/gambatte_pixeltether_libretro.info", 'display_name = "PixelTether"\n')
        s = self.state("gambatte")
        self.assertTrue(s["duplicates"] and s["needs_repair"])


class PinnedStockInstall(FwBase):
    """Installing / updating / uninstalling a lockstep link core that ships a pinned stock emulator."""
    kind = "muos"

    def setUp(self):
        FwBase.setUp(self)
        self.addCleanup(cores.load_catalog, os.path.join(self.t, "nowhere"))
        write_app_cores(self.app, {"gpsp": "1.0.0", "gambatte": "1.0.0"}, arches=("aarch64",))

    def _apply_core(self, cid, ver, meta, stock=None):
        blob, man = core_zip(cid, ver, meta=meta, arches=("aarch64",), stock=stock)
        r = core_release(cid, ver, blob, man)
        f = Fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_UPDATE_APP_DIR": self.app,
                                          "PIXELTETHER_FW_ROOT": self.root}):
            info = updater.check(f)
            self.assertEqual([u["core"] for u in info["core_updates"]], [cid])
            updater.apply(f, info)
        return man

    def test_install_with_pinned_stock_records_and_uninstall_removes(self):
        stk = stock_bytes("nes", b"v1")
        stk_sha = hashlib.sha256(stk).hexdigest()
        self._apply_core("nes", "1.4.0", NES_META, stock=stk)
        rc, res = self.run_cmd("install", "nes")
        self.assertEqual(rc, 0, res)
        dest = os.path.join(self.root, "opt/muos/share/core/nes_pixeltether_stock.so")
        self.assertTrue(os.path.isfile(dest))
        with open(dest, "rb") as fp:
            self.assertEqual(fp.read(), stk)
        ents = {e["kind"]: e for e in self.manifest()["entries"] if e["core"] == "nes"}
        self.assertEqual(sorted(ents), ["core", "info", "stock"])
        self.assertEqual(ents["stock"]["path"], "/opt/muos/share/core/nes_pixeltether_stock.so")
        self.assertEqual(ents["stock"]["sha256"], stk_sha)
        # check / census see it as installed and healthy (not a leftover, not counted as an extra core)
        rc, chk = self.run_cmd("check")
        self.assertEqual((rc, chk["cores"]["nes"]["state"], chk["cores"]["nes"]["needs_repair"]), (0, "ok", False))
        rc, cen = self.run_cmd("census")
        self.assertEqual((rc, cen["leftovers"], cen["foreign"], cen["count"]), (0, [], [], 1))
        # second install is a no-op
        rc, again = self.run_cmd("install", "nes")
        self.assertEqual((rc, again["unchanged"]), (0, ["nes"]))
        # uninstall removes the pinned stock file along with the link core and .info
        rc, u = self.run_cmd("uninstall", "nes")
        self.assertEqual(rc, 0, u)
        self.assertFalse(os.path.exists(dest))
        self.assertIn("/opt/muos/share/core/nes_pixeltether_stock.so", u["removed"])
        self.assertFalse([e for e in self.manifest()["entries"] if e["core"] == "nes"])

    def test_foreign_and_symlink_stock_file_refused(self):
        stk = stock_bytes("nes", b"v1")
        self._apply_core("nes", "1.4.0", NES_META, stock=stk)
        dest = os.path.join(self.root, "opt/muos/share/core/nes_pixeltether_stock.so")
        # even an ELF carrying the PixelTether string is foreign for a pinned stock core
        foreign = b"\x7fELF" + b"\0" * 16 + b"PixelTether foreign"
        with open(dest, "wb") as fp:
            fp.write(foreign)
        rc, res = self.run_cmd("install", "nes")
        self.assertEqual((rc, res["error"]), (1, "msg.core_exists_foreign"))
        with open(dest, "rb") as fp:
            self.assertEqual(fp.read(), foreign)
        self.assertFalse(os.path.exists(os.path.join(self.root, "opt/muos/share/core/nes_pixeltether_libretro.so")))
        # symlink at the stock file name is refused with msg.core_dir_escape
        os.unlink(dest)
        victim = os.path.join(self.t, "victim")
        with open(victim, "wb") as fp:
            fp.write(b"untouched")
        os.symlink(victim, dest)
        rc, res = self.run_cmd("install", "nes")
        self.assertEqual((rc, res["error"]), (1, "msg.core_dir_escape"))
        with open(victim, "rb") as fp:
            self.assertEqual(fp.read(), b"untouched")

    def test_tampered_package_stock_sha_refused(self):
        stk = stock_bytes("nes", b"v1")
        self._apply_core("nes", "1.4.0", NES_META, stock=stk)
        pkg_stk = os.path.join(self.app, "cores/aarch64/glibc2.28/nes_pixeltether_stock.so")
        with open(pkg_stk, "ab") as fp:
            fp.write(b"corrupted")
        rc, res = self.run_cmd("install", "nes")
        self.assertEqual((rc, res["error"]), (1, "msg.core_hash_mismatch"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "opt/muos/share/core/nes_pixeltether_stock.so")))

    def test_update_and_rollback_handle_pinned_stock(self):
        stk1 = stock_bytes("nes", b"v1")
        stk2 = stock_bytes("nes", b"v2")
        self._apply_core("nes", "1.4.0", NES_META, stock=stk1)
        self.assertEqual(self.run_cmd("install", "nes")[0], 0)
        dest = os.path.join(self.root, "opt/muos/share/core/nes_pixeltether_stock.so")
        self._apply_core("nes", "1.4.1", NES_META, stock=stk2)
        real_save = cores._save_json

        def fail_manifest(path, obj):
            if os.path.basename(path) == "manifest.json":
                raise OSError(5, "io")
            return real_save(path, obj)

        with mock.patch.object(cores, "_save_json", side_effect=fail_manifest):
            rc, _ = self.run_cmd("update", "nes")
        self.assertEqual(rc, 1)
        with open(dest, "rb") as fp:
            self.assertEqual(fp.read(), stk1, "rollback restored previous stock file")
        rc, res = self.run_cmd("update", "nes")
        self.assertEqual((rc, res["updated"]), (0, ["nes"]))
        with open(dest, "rb") as fp:
            self.assertEqual(fp.read(), stk2)
        ent = next(e for e in self.manifest()["entries"] if e["core"] == "nes" and e["kind"] == "stock")
        self.assertEqual(ent["sha256"], hashlib.sha256(stk2).hexdigest())

    def test_zip_without_pinned_stock_still_installs(self):
        self._apply_core("nes", "1.3.0", NES_META, stock=None)
        rc, res = self.run_cmd("install", "nes")
        self.assertEqual(rc, 0, res)
        ents = [e for e in self.manifest()["entries"] if e["core"] == "nes"]
        self.assertEqual(sorted(e["kind"] for e in ents), ["core", "info"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "opt/muos/share/core/nes_pixeltether_stock.so")))
        self.assertEqual(self.run_cmd("uninstall", "nes")[0], 0)


class KnulliPinnedStock(FwBase):
    """Knulli boot_overlay copies the pinned stock .so into the /usr/lib/libretro overlay next to the link core."""
    kind = "knulli"

    def setUp(self):
        FwBase.setUp(self)
        self.addCleanup(cores.load_catalog, os.path.join(self.t, "nowhere"))
        from test_cores_knulli_overlay import FakeMounts
        self.m = FakeMounts(self.root)
        for p in self.m.patch():
            p.start()
            self.addCleanup(p.stop)

    def test_knulli_overlay_copies_and_removes_pinned_stock(self):
        write_app_cores(self.app, {"gpsp": "1.0.0", "gambatte": "1.0.0"}, arches=("aarch64",))
        stk = stock_bytes("nes", b"knulli")
        blob, man = core_zip("nes", "1.4.0", meta=NES_META, arches=("aarch64",), stock=stk)
        r = core_release("nes", "1.4.0", blob, man)
        f = Fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_UPDATE_APP_DIR": self.app,
                                          "PIXELTETHER_FW_ROOT": self.root}):
            updater.apply(f, updater.check(f))
        rc, res = self.run_cmd("install", "nes")
        self.assertEqual(rc, 0, res)
        up_lib = os.path.join(self.root, "run/pixeltether-ovl/upper/lib")
        self.assertIn("nes_pixeltether_stock.so", os.listdir(up_lib))
        with open(os.path.join(up_lib, "nes_pixeltether_stock.so"), "rb") as fp:
            self.assertEqual(fp.read(), stk)
        rc, u = self.run_cmd("uninstall", "nes")
        self.assertEqual(rc, 0, u)
        self.assertFalse(os.path.exists(os.path.join(self.root, "userdata/system/pixeltether/cores/nes_pixeltether_stock.so")))


if __name__ == "__main__":
    unittest.main()
