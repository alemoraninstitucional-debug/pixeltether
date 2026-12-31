"""v0.10.20: updates.json (the repository's catalog of the newest app and cores), the tool that writes it, and app
updates that keep the downloaded cores."""
import copy
import hashlib
import importlib.util
import io
import json
import os
import unittest
import zipfile
from unittest import mock

from test_core_updates import APP, NES_META, UpdBase, core_release, core_zip, tree, write_app_cores

import corecatalog
import coreversion
import updater

NEXT = "%d.%d.%d" % tuple(a + b for a, b in zip(updater.parse_version(APP), (0, 0, 1)))


def asset(name, blob):
    return {"name": name, "size": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}


class ListBase(UpdBase):
    def world(self, *cores_, app=APP, pkg=None, **kw):
        """A repository whose catalog lists these cores and this app version."""
        cat = {"schema": 1, "kind": "updates", "app": {"version": app, "date": "2026-12-30", "assets": []}, "cores": {}}
        blobs = {}
        if pkg:
            cat["app"]["assets"] = [asset("pixeltether.zip", pkg)]
            blobs["%sv%s/pixeltether.zip" % (updater.DOWNLOADS, app)] = pkg
        for cid, ver in cores_:
            blob, man = core_zip(cid, ver, meta=NES_META if cid == "nes" else None, **kw)
            cat["cores"][cid] = {"manifest": man, "assets": [asset(man["asset"], blob)]}
            blobs["%s%s-v%s/%s" % (updater.DOWNLOADS, cid, ver, man["asset"])] = blob
        return self.with_catalog(cat, blobs)

    def with_catalog(self, cat, blobs=None, releases=()):
        f = self.fake(list(releases), blobs)
        f.cat, f.catalog = cat, json.dumps(cat).encode()
        return f


class Check(ListBase):
    def test_same_or_older_is_up_to_date_with_one_request(self):
        f = self.world(("gpsp", "1.0.0"), ("gambatte", "0.9.0"))
        self.assertFalse(updater.check(f)["update"])
        self.assertEqual(f.urls, [updater.CATALOG_URL])

    def test_only_the_newer_core_is_offered_and_installed(self):
        f = self.world(("gpsp", "1.0.1"), ("gambatte", "1.0.0"))
        info = updater.check(f)
        self.assertEqual((info["kind"], [(u["core"], u["version"], u["new"]) for u in info["core_updates"]]),
                         ("cores", [("gpsp", "1.0.1", False)]))
        self.assertEqual(updater.apply(f)["to"], {"gpsp": "1.0.1"})
        self.assertFalse(updater.check(f)["update"])

    def test_core_the_app_lacks_is_offered_as_new(self):
        info = updater.check(self.world(("nes", "1.4.0")))
        self.assertEqual([(u["core"], u["new"]) for u in info["core_updates"]], [("nes", True)])

    def test_core_that_needs_a_newer_app(self):
        info = updater.check(self.world(("gpsp", "1.0.1"), min_app="99.0.0"))
        self.assertEqual((info["update"], [u["core"] for u in info["core_unsupported"]]), (False, ["gpsp"]))

    def test_unusable_catalog_uses_the_release_list(self):
        blob, man = core_zip("gpsp", "1.0.1")
        good = self.world().cat
        for bad in (None, b"", b"<html>nope</html>", b"[]", json.dumps(dict(good, schema=2)).encode(),
                    json.dumps(dict(good, app={"version": "x", "assets": []})).encode()):
            with self.subTest(bad=bad):
                f = self.fake([{"tag_name": "v" + APP, "assets": []}, core_release("gpsp", "1.0.1", blob, man)])
                f.catalog = bad
                self.assertEqual([u["core"] for u in updater.check(f)["core_updates"]], ["gpsp"])
                self.assertEqual(f.urls, [updater.CATALOG_URL, updater.API_URL])

    def test_bad_entry_does_not_hide_the_others(self):
        base = self.world(("gpsp", "1.0.1"), ("nes", "1.4.0")).cat

        def broken(change):
            c = copy.deepcopy(base)
            change(c["cores"]["gpsp"])
            return c
        for change in (lambda e: e.pop("manifest"), lambda e: e["manifest"].update(core="nes"),
                       lambda e: e["manifest"].update(version="9"), lambda e: e["assets"][0].pop("sha256"),
                       lambda e: e["assets"][0].update(sha256="d41d8cd98f00b204e9800998ecf8427e"),
                       lambda e: e["assets"][0].update(name="../../x.zip"), lambda e: e["assets"][0].update(size="1"),
                       lambda e: e.update(assets=None)):
            info = updater.check(self.with_catalog(broken(change)))
            self.assertEqual([u["core"] for u in info["core_updates"]], ["nes"])

    def test_downloads_come_only_from_our_releases(self):
        f = self.world(("gpsp", "1.0.1"))
        f.cat["cores"]["gpsp"]["assets"][0]["url"] = "https://evil.example/x.zip"
        info = updater.check(self.with_catalog(f.cat))
        self.assertEqual(info["_core_updates"][0]["_url"],
                         updater.DOWNLOADS + "gpsp-v1.0.1/PixelTether-gpsp-v1.0.1-core.zip")

    def test_one_bad_download_does_not_stop_the_others(self):
        f = self.world(("gpsp", "1.0.1"), ("nes", "1.4.0"))
        url = next(u for u in f.blobs if "gpsp" in u)
        f.blobs[url] = f.blobs[url][:-4] + b"evil"
        res = updater.apply(f)
        self.assertEqual((res["to"], [x["core"] for x in res["failed"]]), ({"nes": "1.4.0"}, ["gpsp"]))
        self.assertEqual(coreversion.bundled_versions(self.app), {"gpsp": "1.0.0", "gambatte": "1.0.0", "nes": "1.4.0"})

    def test_cores_command_leaves_the_app_update_for_later(self):
        f = self.world(("nes", "1.4.0"), app=NEXT, pkg=b"not needed")
        with mock.patch.object(updater, "fetch", f):
            out, code = updater.main(["cores"])
            self.assertEqual((code, out["to"]), (0, {"nes": "1.4.0"}))
            out, code = updater.main(["cores"])
        self.assertEqual((code, out["installed"]), (0, False))

    def test_offline_is_one_failed_request(self):
        urls = []

        def off(url, *a):
            urls.append(url)
            raise updater.UpdateError("msg.update_offline", "no route")
        with self.assertRaises(updater.UpdateError) as cm:
            updater.check(off)
        self.assertEqual((cm.exception.key, len(urls)), ("msg.update_offline", 1))


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 5))
TOOL = os.path.join(ROOT, "tools", "update_catalog.py")


@unittest.skipUnless(os.path.isfile(TOOL), "release tools are not in this tree")
class Tool(ListBase):
    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location("update_catalog", TOOL)
        self.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tool)

    def rel(self, cid, ver):
        blob, man = core_zip(cid, ver)
        return core_release(cid, ver, blob, man)

    def test_what_the_tool_writes_is_what_the_app_reads(self):
        cat = {}
        self.assertTrue(self.tool.add(cat, {"tag_name": "v" + APP, "prerelease": True, "published_at": "2026-12-30T01:02:03Z",
                                            "assets": [dict(name="pixeltether.zip", size=3, digest="sha256:" + "a" * 64)]}))
        self.assertTrue(self.tool.add(cat, self.rel("gpsp", "1.0.1")))
        self.assertFalse(self.tool.add(cat, self.rel("gpsp", "1.0.0")), "an older release never replaces a newer one")
        self.assertFalse(self.tool.add(cat, self.rel("gpsp", "1.0.1")), "nothing to change")
        info = updater.check(self.with_catalog(cat))
        self.assertEqual([(u["core"], u["version"]) for u in info["core_updates"]], [("gpsp", "1.0.1")])

    def test_release_without_checksum_or_manifest_is_refused(self):
        for change in (lambda r: r["assets"][0].update(digest=None), lambda r: r.update(body="no manifest"),
                       lambda r: r.update(assets=[]), lambda r: r.update(tag_name="gpsp-v7.0.0"), lambda r: r.update(draft=True)):
            r = self.rel("gpsp", "1.0.1")
            change(r)
            with self.assertRaises(SystemExit):
                self.tool.add({}, r)

    @unittest.skipUnless(os.path.isfile(os.path.join(ROOT, "updates.json")), "no catalog here")
    def test_the_published_catalog_is_valid(self):
        with open(os.path.join(ROOT, "updates.json"), "rb") as f:
            raw = f.read()
        self.assertEqual(len(updater.parse_catalog(raw)), 1 + len(json.loads(raw.decode())["cores"]))


class AppUpdate(ListBase):
    def package(self, versions):
        """pixeltether.zip of the next app version carrying these cores."""
        src = os.path.join(self.tmp, "pkg", "pixeltether")
        write_app_cores(src, versions)
        cm = os.path.join(src, "cores", "components.json")
        with open(cm) as f:
            man = json.load(f)
        man["app"] = NEXT
        with open(cm, "w") as f:
            json.dump(man, f)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n, b in tree(src).items():
                z.writestr("pixeltether/" + n.replace(os.sep, "/"), b)
            z.writestr("PixelTether.sh", "#!/bin/bash\n")
            z.writestr("pixeltether/pixeltether.py", "x")
            z.writestr("pixeltether/backend/ptctl.py", "x")
            z.writestr("pixeltether/backend/contract.py", 'APP_VERSION = "%s"\n' % NEXT)
        return buf.getvalue()

    def update_app(self, versions):
        blob = self.package(versions)
        res = updater.apply(self.world(app=NEXT, pkg=blob))
        self.assertEqual((res["installed"], res["to"]), (True, NEXT))
        return res

    def download(self, *cores_):
        self.assertTrue(updater.apply(self.world(*cores_))["installed"])

    def test_same_cores_ask_for_no_reinstall(self):
        self.assertFalse(self.update_app({"gpsp": "1.0.0", "gambatte": "1.0.0"})["cores_changed"])

    def test_newer_core_in_the_package_is_reported(self):
        self.assertTrue(self.update_app({"gpsp": "1.0.1", "gambatte": "1.0.0"})["cores_changed"])
        self.assertEqual(coreversion.bundled_versions(self.app)["gpsp"], "1.0.1")

    def test_downloaded_cores_survive_an_app_update(self):
        self.download(("gpsp", "1.2.0"), ("nes", "1.4.0"))
        before = tree(os.path.join(self.app, "cores"))
        res = self.update_app({"gpsp": "1.0.0", "gambatte": "1.0.0"})
        self.assertFalse(res["cores_changed"])
        after = tree(os.path.join(self.app, "cores"))
        self.assertEqual({k: v for k, v in before.items() if k != "components.json"},
                         {k: v for k, v in after.items() if k != "components.json"})
        self.assertEqual(coreversion.bundled_versions(self.app), {"gpsp": "1.2.0", "gambatte": "1.0.0", "nes": "1.4.0"})
        self.assertTrue(os.path.isfile(os.path.join(corecatalog.catalog_dir(self.app), "nes.json")))
        self.assertEqual(coreversion.bundled(self.app)["app"], NEXT)

    def test_damaged_download_is_not_carried(self):
        self.download(("gpsp", "1.2.0"))
        with open(os.path.join(self.app, "cores", "armhf", "glibc2.28", "gpsp_pixeltether_libretro.so"), "ab") as f:
            f.write(b"!")
        self.update_app({"gpsp": "1.0.0", "gambatte": "1.0.0"})
        self.assertEqual(coreversion.bundled_versions(self.app)["gpsp"], "1.0.0")
        so = os.path.join(self.app, "cores", "aarch64", "glibc2.28", "gpsp_pixeltether_libretro.so")
        self.assertEqual(coreversion.so_version(so), ("gpsp", "1.0.0"))


if __name__ == "__main__":
    unittest.main()
