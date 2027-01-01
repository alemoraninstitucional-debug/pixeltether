"""Vulkan cores (N64 / PS1): offered where there is a driver, the ordinary core where there is none."""
import json
import os
import stat
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_core_updates import APP, SNES_META, UpdBase, app_release, core_release, core_zip  # noqa: E402

import corecatalog  # noqa: E402
import cores  # noqa: E402
import updater  # noqa: E402
import vulkan  # noqa: E402

N64 = dict(SNES_META, name="Mupen64Plus-Next", stock="mupen64plus_next_libretro.so", systems=["n64"],
           playlists={"n64": "Nintendo - Nintendo 64.lpl"}, es_ext={"n64": ".z64"}, muos_folders={"n64": ["N64"]})
N64VK = dict(N64, name="N64 Vulkan", stock=None, requires="vulkan", instead_of="n64")
N64GL = dict(N64VK, name="N64 OpenGL", requires=None)
PSXVK = dict(N64VK, name="PS1 Vulkan", systems=["psx"], playlists={}, es_ext={}, muos_folders={}, capability="solo")
del PSXVK["instead_of"]


class VulkanCores(UpdBase):
    def setUp(self):
        UpdBase.setUp(self)
        self.exe = os.path.join(self.tmp, "ptvk_probe")
        for p in (mock.patch.dict(os.environ, {"PIXELTETHER_VK_PROBE": self.exe}),
                  mock.patch.object(updater, "_frontend_arch", lambda adir: self.arch)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("PIXELTETHER_CONF_DIR", None)     # another test's, when all run in one process; patch.dict puts it back
        self.arch = "aarch64"
        p = mock.patch.object(corecatalog, "RETIRED", {})      # who gets which core, with the ordinary one in the catalog
        p.start()
        self.addCleanup(p.stop)
        self.probe("driver /usr/lib/libmali.so : works. Mali-G31, Vulkan 1.1, 900 MiB\n"
                   "CHOSEN /usr/lib/libmali.so : Mali-G31, Vulkan 1.1, 900 MiB", 0)

    def probe(self, says, code):
        with open(self.exe, "w") as f:
            f.write("#!/bin/sh\necho x >> '%s.runs'\ncat <<'EOF'\n%s\nEOF\nexit %d\n" % (self.exe, says, code))
        os.chmod(self.exe, os.stat(self.exe).st_mode | stat.S_IXUSR)

    def runs(self):
        if not os.path.exists(self.exe + ".runs"):
            return 0
        with open(self.exe + ".runs") as f:
            return len(f.readlines())

    def check(self, *cores_, **kw):
        rels, blobs = [app_release(APP)], {}
        for cid, ver, meta, arches in cores_:
            blob, man = core_zip(cid, ver, meta=meta, arches=arches)
            r = core_release(cid, ver, blob, man)
            rels.append(r)
            blobs[r["assets"][0]["browser_download_url"]] = blob
        self.f = self.fake(rels, blobs)
        return updater.check(self.f, **kw)

    BOTH = (("n64", "1.0.0", N64, ("aarch64",)), ("n64vk", "1.0.0", N64VK, ("aarch64",)))

    def offered(self, info):
        return [u["core"] for u in info["core_updates"]]

    def test_driver_offers_the_vulkan_core_only(self):
        info = self.check(*self.BOTH)
        self.assertEqual((self.offered(info), info["core_no_driver"]), (["n64vk"], []))

    def test_no_driver_offers_the_ordinary_core_and_says_so(self):
        self.probe("driver libvulkan.so.1 : does not load\nCHOSEN none", 1)
        info = self.check(*self.BOTH)
        self.assertEqual(self.offered(info), ["n64"])
        self.assertEqual([(u["core"], u["instead_of"]) for u in info["core_no_driver"]], [("n64vk", "n64")])

    def test_probe_missing_or_not_running_is_no_driver(self):
        os.unlink(self.exe)
        self.assertEqual(self.offered(self.check(*self.BOTH)), ["n64"])
        with open(self.exe, "w") as f:
            f.write("not a program")
        os.chmod(self.exe, 0o755)
        self.assertEqual(self.offered(self.check(*self.BOTH)), ["n64"])

    def test_core_without_a_build_for_this_frontend(self):
        self.arch = "armhf"
        info = self.check(*(self.BOTH + (("psxvk", "1.0.0", PSXVK, ("aarch64", "armhf")),)))
        self.assertEqual(self.offered(info), ["psxvk"])

    def test_nobody_asks_the_driver_without_vulkan_cores(self):
        self.check(self.BOTH[0])
        self.assertEqual(self.runs(), 0)

    def test_quick_check_uses_the_last_answer(self):
        self.check(*self.BOTH, timeout=5)
        self.check(*self.BOTH, timeout=5)
        self.assertEqual(self.runs(), 1)
        self.check(*self.BOTH)
        self.assertEqual(self.runs(), 2)

    def test_which_core_a_system_gets(self):
        info = self.check(self.BOTH[0])
        updater.apply(self.f, info)
        info = self.check(*self.BOTH)
        self.assertEqual(self.offered(info), ["n64vk"])
        updater.apply(self.f, info)
        self.assertEqual(sorted(corecatalog.load(self.app)), ["n64", "n64vk"])
        for driver, want in ((True, "n64vk"), (False, "n64")):
            self.probe("CHOSEN a b: Mali" if driver else "CHOSEN none", 0 if driver else 1)
            self.assertEqual(vulkan.detect(self.app, "aarch64")["driver"], driver)
            self.addCleanup(cores.load_catalog, self.app + "-none")
            cores.load_catalog(self.app)
            self.assertEqual(cores.SYSTEM_CORE["n64"], want)
            self.assertIn("n64vk", cores.CORES)

    def test_ps1_vulkan_does_not_take_the_place_of_the_link_core(self):
        psx = ("psx", "1.0.0", dict(PSXVK, name="PCSX-ReARMed", requires=None, capability="link-serial"), ("aarch64",))
        vk = ("psxvk", "1.0.0", PSXVK, ("aarch64",))
        info = self.check(psx, vk)
        self.assertEqual(self.offered(info), ["psx", "psxvk"])
        updater.apply(self.f, info)
        self.addCleanup(cores.load_catalog, self.app + "-none")
        cores.load_catalog(self.app)
        self.assertEqual(cores.SYSTEM_CORE["psx"], "psx")

    ALL = BOTH + (("n64gl", "1.0.0", N64GL, ("aarch64",)),)

    def test_three_n64_cores(self):
        self.assertEqual(self.offered(self.check(*self.ALL)), ["n64gl", "n64vk"])       # both: the player picks
        self.probe("CHOSEN none", 1)
        info = self.check(*self.ALL)
        self.assertEqual((self.offered(info), [u["core"] for u in info["core_no_driver"]]), (["n64gl"], ["n64vk"]))
        self.assertEqual(self.offered(self.check(self.BOTH[0], self.ALL[2])), ["n64gl"])

    def test_who_has_vulkan_is_offered_opengl_and_keeps_vulkan_first(self):
        gl, vk = (("psxgl", "1.6.0", dict(PSXVK, name="PS1 OpenGL", requires=None, instead_of="psx"), ("aarch64",)),
                  ("psxvk", "1.6.0", dict(PSXVK, instead_of="psx"), ("aarch64",)))
        info = self.check(vk)
        updater.apply(self.f, info)
        info = self.check(gl, vk)
        self.assertEqual(self.offered(info), ["psxgl"])
        updater.apply(self.f, info)
        self.assertEqual(self.offered(self.check(gl, vk)), [])
        self.addCleanup(cores.load_catalog, self.app + "-none")
        cores.load_catalog(self.app)
        self.assertEqual((cores.SYSTEM_CORE["psx"], {"psxgl", "psxvk"} <= set(cores.CORES)), ("psxvk", True))

    def test_who_has_the_ordinary_one_keeps_getting_it(self):
        info = self.check(self.BOTH[0])
        updater.apply(self.f, info)
        self.probe("CHOSEN none", 1)
        newer = ("n64", "1.0.1", N64, ("aarch64",))
        self.assertEqual(self.offered(self.check(newer, *self.ALL[1:])), ["n64", "n64gl"])

    def test_which_of_three_a_system_gets(self):
        for c in self.ALL:
            info = self.check(c)
            updater.apply(self.f, info)
        self.addCleanup(cores.load_catalog, self.app + "-none")
        for driver, want in ((True, "n64vk"), (False, "n64gl")):
            self.probe("CHOSEN a b: Mali" if driver else "CHOSEN none", 0 if driver else 1)
            vulkan.detect(self.app, "aarch64")
            cores.load_catalog(self.app)
            self.assertEqual(cores.SYSTEM_CORE["n64"], want)

    def test_unknown_requirement_needs_a_newer_app(self):
        info = self.check(("n64vk", "1.0.0", dict(N64VK, requires="holodeck"), ("aarch64",)))
        self.assertEqual((self.offered(info), [u["core"] for u in info["core_unsupported"]]), ([], ["n64vk"]))

    def test_bad_fields(self):
        man = core_zip("n64vk", "1.0.0", meta=N64VK)[1]
        for k, v in (("requires", 3), ("requires", "../x"), ("instead_of", "n64vk"), ("instead_of", ["n64"])):
            with self.assertRaises(corecatalog.ManifestError, msg=k):
                corecatalog.validate_core(dict(man, **{k: v}))

    def test_state_file_is_plain(self):
        vulkan.detect(self.app, "aarch64")
        with open(os.path.join(self.app, "conf", "cores", "vulkan.json")) as f:
            self.assertEqual(json.load(f), {"arch": "aarch64", "driver": True, "gpu": "Mali-G31, Vulkan 1.1, 900 MiB"})


if __name__ == "__main__":
    unittest.main()
