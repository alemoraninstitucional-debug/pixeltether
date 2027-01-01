"""Taking out the Vulkan driver this app brought: its Vulkan cores and all they came with go too, SP Kit's never."""
import json
import os
import stat
from unittest import mock

from cores_testlib import FwBase  # noqa: I001  (sets sys.path)
import corecatalog  # noqa: E402
import cores  # noqa: E402
import vkdriver  # noqa: E402
import vulkan  # noqa: E402

CORE = "opt/muos/share/core"
CFG = "opt/muos/share/info/content/Nintendo Game Boy Advance/core.cfg"


class Remove(FwBase):
    """gpSP plays the part of a Vulkan core; Gambatte stays an ordinary one."""
    def setUp(self):
        FwBase.setUp(self)
        built = json.loads(json.dumps(cores._BUILTIN[0]))
        built["gpsp"]["requires"] = "vulkan"
        probe = os.path.join(self.t, "ptvk_probe")
        with open(probe, "w") as f:
            f.write('#!/bin/sh\nd="$PTVK_DRIVER_DIR/%s"\nif [ -f "$d" ]; then echo "CHOSEN $d : G31"; else echo "CHOSEN none"; exit 1; fi\n'
                    % vkdriver.DRIVER)
        os.chmod(probe, os.stat(probe).st_mode | stat.S_IXUSR)
        for p in (mock.patch.object(cores, "_BUILTIN", (built,) + tuple(cores._BUILTIN[1:])),
                  mock.patch.dict(os.environ, {"PIXELTETHER_VK_PROBE": probe})):
            p.start()
            self.addCleanup(p.stop)
        self.files = {vkdriver.DRIVER: b"driver", vkdriver.GBM: b"gbm"}

    def version(self, tag=b""):
        """The FILES of an app version whose driver is this one."""
        import hashlib
        h = {n: hashlib.sha256(b + tag).hexdigest() for n, b in self.files.items()}
        return tuple((n, h[n], 1, n, h[n]) for n in self.files)

    def driver(self, tag=b""):
        d = vkdriver.store(self.app)
        os.makedirs(d, exist_ok=True)
        for n, b in self.files.items():
            with open(os.path.join(d, n), "wb") as f:
                f.write(b + tag)

    def there(self):
        return sorted(os.listdir(os.path.join(self.root, CORE)))

    def install(self):
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)

    def test_driver_cores_and_settings_go_the_rest_stays(self):
        keep = ("mnt/mmc/ROMS/a.gba", "mnt/mmc/MUOS/save/file/x.srm", CORE + "/mgba_libretro.so",
                "opt/muos/share/emulator/vulkan/lib/libvulkan_malisx2-0.8.1.so", CORE + "/swanstation_vulkan_libretro.so")
        for p in keep:
            self.write(p, "theirs " + p)
        before = self.tree_snapshot()
        with mock.patch.object(vkdriver, "FILES", self.version()):
            self.driver()
            self.install()
            self.assertIn(vkdriver.DRIVER, self.there())
            self.assertTrue(self.run_cmd("info")[1]["vulkan_driver_ours"])
            rc, r = self.run_cmd("remove-driver")
            self.assertEqual((rc, r["driver_removed"], len(r["cores_removed"]), r["other_driver"]), (0, True, 1, None), r)
            self.assertFalse(self.run_cmd("info")[1]["vulkan_driver_ours"])
        names = " ".join(self.there())
        self.assertNotIn("gpsp_pixeltether", names)
        self.assertNotIn(vkdriver.DRIVER, names)
        self.assertNotIn(vkdriver.GBM, names)
        self.assertIn("gambatte_pixeltether", names)
        self.assertEqual({e["core"] for e in self.manifest()["entries"]}, {"gambatte"})
        self.assertFalse(os.path.exists(vkdriver.store(self.app)))
        self.assertFalse(vulkan.cached(self.app)["driver"])
        after = self.tree_snapshot()
        for p in keep:
            self.assertEqual(after["/" + p], before["/" + p])

    def test_after_an_update_with_another_driver_version(self):
        with mock.patch.object(vkdriver, "FILES", self.version()):
            self.driver()
            self.install()
        with mock.patch.object(vkdriver, "FILES", self.version(b" newer")):     # the next app asks for another file
            self.assertFalse(vkdriver.ready(self.app))
            self.assertTrue(self.run_cmd("info")[1]["vulkan_driver_ours"])
            self.assertEqual(self.run_cmd("remove-driver")[0], 0)
        self.assertNotIn(vkdriver.DRIVER, self.there())

    def test_sp_kits_driver_is_not_ours(self):
        self.write("opt/muos/share/emulator/vulkan/lib/libvulkan_malisx2-0.8.1.so", "sp kit")
        self.install()
        before = self.tree_snapshot()
        self.assertFalse(self.run_cmd("info")[1]["vulkan_driver_ours"])
        rc, r = self.run_cmd("remove-driver")
        self.assertEqual((rc, r["error"]), (1, "msg.vkdriver_not_ours"))
        self.assertEqual(self.tree_snapshot(), before)

    def test_nothing_changes_while_muos_uses_the_core(self):
        with mock.patch.object(vkdriver, "FILES", self.version()):
            self.driver()
            self.install()
            self.write(CFG, "gpsp_pixeltether_libretro.so\nNintendo Game Boy Advance\n")
            before = self.tree_snapshot()
            rc, r = self.run_cmd("remove-driver")
            self.assertEqual((rc, r["error"]), (1, "msg.vkdriver_still_used"))
            self.assertEqual(self.tree_snapshot(), before)
            self.assertTrue(vkdriver.ready(self.app))
            self.write(CFG, "mgba_libretro.so\nNintendo Game Boy Advance\n")
            self.assertEqual(self.run_cmd("remove-driver")[0], 0)

    def test_a_file_somebody_changed_stays(self):
        with mock.patch.object(vkdriver, "FILES", self.version()):
            self.driver()
            self.install()
            self.write(CORE + "/" + vkdriver.DRIVER, "another one")
            self.assertEqual(self.run_cmd("remove-driver")[0], 0)
        self.assertIn(vkdriver.DRIVER, self.there())
        self.assertNotIn(vkdriver.GBM, self.there())

    def test_notes_of_the_cores_and_the_downloaded_copies(self):
        sysd = "mnt/mmc/MUOS/bios"
        for n in ("vulkan-n64.txt", "meter-psx.txt", "opengl-n64.txt"):
            self.write(sysd + "/PixelTether/" + n, "x")
        self.write(sysd + "/scph1001.bin", "bios")
        cfgs = os.path.join(self.t, "retroarch.cfg")
        with open(cfgs, "w") as f:
            f.write('system_directory = "/%s"\n' % sysd)
        gone = []
        with mock.patch.object(vkdriver, "FILES", self.version()), mock.patch.object(cores, "_ra_cfg_files", lambda c: [cfgs]), \
                mock.patch.object(corecatalog, "forget", lambda a, k: gone.append(k) or []):
            self.driver()
            self.install()
            self.assertEqual(self.run_cmd("remove-driver")[0], 0)
        self.assertEqual(os.listdir(os.path.join(self.root, sysd, "PixelTether")), ["opengl-n64.txt"])
        self.assertTrue(os.path.exists(os.path.join(self.root, sysd, "scph1001.bin")))
        self.assertEqual(gone, ["gpsp"])

    def test_the_driver_alone(self):
        with mock.patch.object(vkdriver, "FILES", self.version()):
            self.driver()
            rc, r = self.run_cmd("remove-driver")
        self.assertEqual((rc, r["cores_removed"]), (0, []))


class RemoveWithDefaults(Remove):
    auto_default = True
