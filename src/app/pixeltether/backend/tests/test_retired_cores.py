"""v0.10.23: cores that are no longer made (N64 Mupen64Plus-Next, PS1 PCSX-ReARMed) leave the console, its lists and the
app once a successor is installed; updates.json can name more ("retired")."""
import importlib.util
import json
import os
import unittest
from unittest import mock

from cores_testlib import FwBase
from test_core_updates import APP, SNES_META, Fake, UpdBase, app_release, core_release, core_zip, stock_bytes, write_app_cores

import corecatalog
import cores
import updater
import vulkan

PSX = dict(SNES_META, name="PCSX-ReARMed", label="PixelTether Link (PCSX-ReARMed)", stock="pcsx_rearmed_libretro.so", systems=["psx"],
           playlists={"psx": "Sony - PlayStation.lpl"}, es_ext={"psx": ".chd"}, muos_folders={"psx": ["Sony PlayStation", "PSX"]})
PSXGL = dict(PSX, name="PS1 OpenGL", label="PixelTether Link (PS1 OpenGL)", instead_of="psx")
NONE = mock.patch.object(corecatalog, "RETIRED", {})


class Retire:
    """Mixin: a console with the old PS1 core gets its successor."""
    auto_default = True

    def setUp(self):
        FwBase.setUp(self)
        self.addCleanup(cores.load_catalog, os.path.join(self.t, "nowhere"))
        self.arch = self.ra_arch or "aarch64"
        write_app_cores(self.app, {"gpsp": "1.0.0", "gambatte": "1.0.0"}, arches=(self.arch,))
        self.before = self.tree_snapshot("/run")
        with NONE:                                          # as an older app did it
            self.get("psx", "1.4.0", PSX)
            self.install()
        self.assertIn("psx", self.installed())

    def get(self, cid, ver, meta, catalog=None):
        blob, man = core_zip(cid, ver, meta=meta, arches=(self.arch,), stock=stock_bytes(cid))
        r = core_release(cid, ver, blob, man)
        f = Fake([app_release(APP), r], {r["assets"][0]["browser_download_url"]: blob})
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_UPDATE_APP_DIR": self.app, "PIXELTETHER_FW_ROOT": self.root}):
            updater.apply(f, updater.check(f))

    def install(self):
        rc, res = self.run_cmd("install")
        self.assertEqual(rc, 0, res)
        return res

    def installed(self):
        return {e["core"] for e in self.manifest()["entries"]}

    def traces(self):
        """Files of the console that still have or name the old core."""
        return [p for p, b in self.tree_snapshot("/run").items() if "psx_pixeltether" in p or b"psx_pixeltether" in b]

    def test_the_successor_takes_its_place(self):
        self.assertTrue(self.traces())
        self.get("psxgl", "1.5.0", PSXGL)
        res = self.install()
        self.assertEqual([(e["core"], e["by"]) for e in res["retired_cores"]], [("psx", ["PS1 OpenGL"])])
        self.assertNotIn("retired_kept", res)
        self.assertEqual(self.installed(), {"gpsp", "gambatte", "psxgl"})
        self.assertEqual(self.traces(), [])
        self.assertFalse([d for d in self.manifest()["defaults"].values() if d.get("core") == "psx"])
        app = [os.path.join(b, f) for b, _d, fs in os.walk(os.path.join(self.app, "cores")) for f in fs]
        self.assertFalse([p for p in app if os.path.basename(p).startswith("psx_") or os.path.basename(p) == "psx.json"])
        with open(os.path.join(self.app, "cores", "components.json")) as f:
            self.assertEqual(sorted(json.load(f)["cores"]), ["gambatte", "gpsp", "psxgl"])
        self.assertEqual(sorted(self.run_cmd("check")[1]["cores"]), ["gambatte", "gpsp", "psxgl"])
        snap = self.tree_snapshot("/run")
        res = self.install()
        self.assertNotIn("retired_cores", res)
        self.assertEqual(self.tree_snapshot("/run"), snap)
        self.assertEqual(self.run_cmd("uninstall")[0], 0)

    def test_it_stays_without_a_successor(self):
        res = self.install()
        self.assertNotIn("retired_cores", res)
        self.assertIn("psx", self.installed())
        self.assertEqual(self.run_cmd("check")[1]["cores"]["psx"]["state"], "ok")


class Arkos(Retire, FwBase):
    kind = "arkos"


class Knulli(Retire, FwBase):
    kind = "knulli"

    def setUp(self):
        from test_cores_knulli_overlay import FakeMounts
        FwBase.setUp(self)
        m = FakeMounts(self.root)
        for p in m.patch():
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(FwBase, "setUp", lambda s: None):
            Retire.setUp(self)


class Muos(Retire, FwBase):
    kind = "muos"

    def test_vulkan_and_opengl_are_both_listed_and_updated(self):
        lst = "core/Sony/Sony PlayStation.json"
        self.write("opt/muos/share/info/manifest/" + lst, json.dumps({"libretro": {
            "default": "pcsx rearmed", "pcsx rearmed": {"name": "PCSX ReARMed", "core": "pcsx_rearmed_libretro.so"}}}))
        metas = {"psxvk": dict(PSXGL, name="PS1 Vulkan", label="PixelTether Link (PS1 Vulkan)", title="SwanStation Vulkan PixelTether",
                               requires="vulkan"), "psxgl": dict(PSXGL, title="SwanStation OpenGL PixelTether")}
        with mock.patch.object(vulkan, "detect", lambda *a: {"driver": True, "gpu": "Mali"}), \
                mock.patch.object(vulkan, "cached", lambda *a: {"driver": True, "gpu": "Mali"}), \
                mock.patch.object(updater, "_frontend_arch", lambda adir: self.arch):
            self.get("psxvk", "1.5.0", metas["psxvk"])
            self.install()                                  # the console as 0.10.24 left it: Vulkan alone
            self.assertNotIn("psxgl", self.installed())
            for ver in ("1.6.0", "1.6.1"):
                for cid in ("psxgl", "psxvk"):
                    self.get(cid, ver, metas[cid])
                res = self.install()
                self.assertLessEqual({"psxgl", "psxvk"}, self.installed())
                self.assertLessEqual({"psxgl", "psxvk"}, set(res.get("installed", []) + res.get("updated", [])))
            lr = json.loads(self.read("run/muos/storage/info/manifest/" + lst))["libretro"]
            self.assertEqual({v["core"]: v["name"] for v in lr.values() if isinstance(v, dict) and "psx" in v["core"] and "pixeltether" in v["core"]},
                             {"%s_pixeltether_libretro.so" % c: m["title"] for c, m in metas.items()})
            self.assertEqual((lr["default"], lr["pcsx rearmed"]["core"]), ("pcsx rearmed", "pcsx_rearmed_libretro.so"))
            self.assertEqual(cores.SYSTEM_CORE["psx"], "psxvk")
            self.assertEqual(self.run_cmd("uninstall")[0], 0)
            self.assertEqual(self.traces(), [])

    def test_kept_while_muos_opens_games_with_it(self):
        cfg = "opt/muos/share/info/content/Sony PlayStation/core.cfg"
        self.write(cfg, "psx_pixeltether_libretro.so\nSony PlayStation\n")
        self.get("psxgl", "1.5.0", PSXGL)
        res = self.install()
        self.assertNotIn("retired_cores", res)
        self.assertEqual([(e["core"], e["folders"]) for e in res["retired_kept"]], [("psx", ["Sony PlayStation/core"])])
        self.assertEqual(self.installed(), {"gpsp", "gambatte", "psx", "psxgl"})
        self.assertEqual(self.read(cfg), b"psx_pixeltether_libretro.so\nSony PlayStation\n")
        self.write(cfg, "psxgl_pixeltether_libretro.so\nSony PlayStation\n")
        self.assertEqual([e["core"] for e in self.install()["retired_cores"]], ["psx"])
        self.assertEqual(self.traces(), [])

    def test_saves_are_copied_never_moved_or_overwritten(self):
        man = self.manifest()
        name = next(e["library_name"] for e in man["entries"] if e["core"] == "psx" and e["kind"] == "core")
        pick = "run/muos/storage/pickles/sram/%s_pixeltether/PSX/%s.srm"
        self.write(pick % ("psx", "Crash"), b"card one")
        self.write(pick % ("psx", "CTR"), b"old")
        self.write(pick % ("psxgl", "CTR"), b"new")
        cfg = cores._ra_cfg_files(cores.Ctx(self.root, self.app))[0]
        with open(cfg, "a") as f:
            f.write('savefile_directory = "/run/muos/storage/save/file"\n')
        self.write("run/muos/storage/save/file/%s/Tekken.srm" % name, b"card two")
        self.write("run/muos/storage/save/file/%s/Tekken.state" % name, b"state")
        self.get("psxgl", "1.5.0", PSXGL)
        res = self.install()
        self.assertEqual(res["retired_cores"][0]["saves"], 2)
        new = next(e["library_name"] for e in self.manifest()["entries"] if e["core"] == "psxgl" and e["kind"] == "core")
        self.assertNotEqual(name, new)
        self.assertEqual(self.read(pick % ("psxgl", "Crash")), b"card one")
        self.assertEqual(self.read(pick % ("psxgl", "CTR")), b"new")
        self.assertEqual(self.read(pick % ("psx", "Crash")), b"card one")
        self.assertEqual(self.read("run/muos/storage/save/file/%s/Tekken.srm" % new), b"card two")
        self.assertEqual(self.read("run/muos/storage/save/file/%s/Tekken.srm" % name), b"card two")
        self.assertFalse(os.path.exists(os.path.join(self.root, "run/muos/storage/save/file", new, "Tekken.state")))

    def test_a_core_with_another_name_keeps_its_saves(self):
        cfg = cores._ra_cfg_files(cores.Ctx(self.root, self.app))[0]
        with open(cfg, "a") as f:
            f.write('savefile_directory = "/run/muos/storage/save/file"\n')
        man = self.manifest()
        next(e for e in man["entries"] if e["core"] == "psx" and e["kind"] == "core")["library_name"] = "Its Old Name"
        with open(self.conf("manifest.json"), "w") as f:
            json.dump(man, f)
        self.write("run/muos/storage/save/file/Its Old Name/Tekken.srm", b"card")
        with NONE:
            self.get("psx", "1.4.1", PSX)
            self.install()
        new = next(e["library_name"] for e in self.manifest()["entries"] if e["core"] == "psx" and e["kind"] == "core")
        for name in ("Its Old Name", new):
            self.assertEqual(self.read("run/muos/storage/save/file/%s/Tekken.srm" % name), b"card")

    def test_gone_even_when_the_app_lost_its_files(self):
        corecatalog.forget(self.app, "psx")
        self.get("psxgl", "1.5.0", PSXGL)
        self.assertEqual([e["core"] for e in self.install()["retired_cores"]], ["psx"])
        self.assertEqual((self.traces(), self.installed()), ([], {"gpsp", "gambatte", "psxgl"}))


class FromTheCatalog(UpdBase):
    def check(self, retired, *cids):
        cat = {"schema": 1, "kind": "updates", "app": {"version": APP, "assets": []}, "cores": {}, "retired": retired}
        for cid in cids:
            blob, man = core_zip(cid, "1.0.0", meta=dict(SNES_META, name=cid))
            cat["cores"][cid] = {"manifest": man, "assets": [dict(name=man["asset"], size=len(blob), sha256="a" * 64)]}
        f = self.fake([], {})
        f.catalog = json.dumps(cat).encode()
        return [u["core"] for u in updater.check(f)["core_updates"]]

    def test_the_list_is_kept_and_its_cores_not_offered(self):
        self.assertEqual(self.check([{"id": "snes", "replaced_by": ["snes2"]}], "nes", "snes", "n64"), ["nes"])
        self.assertEqual(corecatalog.retired(self.app), dict(corecatalog.RETIRED, snes=("snes2",)))
        self.check(None, "nes")
        self.assertIn("snes", corecatalog.retired(self.app), "a catalog without the list changes nothing")

    def test_bad_entries(self):
        for bad in (None, 3, "x", {}, [None], [{"id": "gpsp", "replaced_by": ["nes"]}], [{"id": "../x", "replaced_by": ["nes"]}],
                    [{"id": "nes"}], [{"id": "nes", "replaced_by": []}], [{"id": "nes", "replaced_by": ["nes"]}],
                    [{"id": "nes", "replaced_by": "snes"}], [{"id": "nes", "replaced_by": ["../y", 3]}]):
            self.assertEqual(corecatalog.parse_retired(bad), {}, bad)
        self.assertEqual(corecatalog.parse_retired([{"id": "a", "replaced_by": ["b"]}, {"id": "b", "replaced_by": ["c"]}]), {"b": ("c",)})
        self.assertEqual(corecatalog.forget(self.app, "gpsp"), [])


TOOL = os.path.join(os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 5)), "tools", "update_catalog.py")


@unittest.skipUnless(os.path.isfile(TOOL), "release tools are not in this tree")
class Tool(unittest.TestCase):
    def test_retired_cores_leave_the_catalog_with_a_successor_in_it(self):
        spec = importlib.util.spec_from_file_location("update_catalog", TOOL)
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        cat = {"cores": {"psx": {}, "n64": {}, "n64gl": {}, "nes": {}}}
        tool.retire(cat)
        self.assertEqual(sorted(cat["cores"]), ["n64gl", "nes", "psx"])
        self.assertEqual(corecatalog.parse_retired(cat["retired"]), corecatalog.RETIRED)


if __name__ == "__main__":
    unittest.main()
