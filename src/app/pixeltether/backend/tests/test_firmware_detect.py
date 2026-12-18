"""Firmware detection + menu_pause tests. FAKE TREES ONLY - no device results."""
import os
import sys
import tempfile
import unittest

B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, B)
sys.path.insert(0, os.path.join(B, "fakes_fw"))
import build  # noqa: E402
import firmware  # noqa: E402

KINDS = ("muos", "arkos", "darkos", "rocknix", "knulli", "amberelec", "unofficialos")


class DetectTests(unittest.TestCase):
    def tree(self, kind, cfg=None):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        build.make(kind, d.name, cfg)
        return d.name

    def test_each_firmware(self):
        for k in KINDS:
            with self.subTest(k):
                r = firmware.detect(self.tree(k))
                self.assertEqual(r["id"], k)
                self.assertTrue(r["cores_dir"])
                self.assertTrue(r["evidence"])
                self.assertEqual(r["partition"], "/")
                self.assertIn("default_assign", r)
                self.assertIn("frontends", r)

    def test_unknown(self):
        r = firmware.detect(self.tree("unknown"))
        self.assertEqual(r["id"], "unknown")
        self.assertIsNone(r["cores_dir"])

    def test_empty_root_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(firmware.detect(d)["id"], "unknown")

    def test_muos_paths_and_version(self):
        r = firmware.detect(self.tree("muos"))
        self.assertEqual(r["cores_dir"], "/opt/muos/share/core")
        self.assertEqual(r["version"], "2508.0_TEST")
        self.assertTrue(r["default_assign"]["verified"])

    def test_muos_2606_andromeda_version_and_manifest_file_paths(self):
        r = firmware.detect(self.tree("muos_2606"))
        self.assertEqual(r["id"], "muos")
        self.assertEqual(r["version"], "2606.0_ANDROMEDA")
        self.assertEqual(r["cores_dir"], "/opt/muos/share/core")
        ci = r["core_install"]
        self.assertEqual((ci["strategy"], ci["register"]), ("dir", "muos_manifest"))
        self.assertEqual(ci["manifest_file_base"], "/opt/muos/share/info/manifest/core.json")
        self.assertEqual(ci["manifest_file_user"], "/run/muos/storage/info/manifest/core.json")

    def test_unverified_marked(self):
        for k in ("arkos", "rocknix", "unofficialos", "amberelec", "knulli"):
            r = firmware.detect(self.tree(k))
            self.assertIn("unverified", " ".join(r["evidence"]), k)
            self.assertFalse(r["default_assign"]["verified"], k)

    def test_immutable_not_writable_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            build.make("rocknix", d)
            os.rmdir(os.path.join(d, "tmp/cores"))
            self.assertFalse(firmware.detect(d)["cores_writable"])


class CoreInstallStrategyTests(unittest.TestCase):
    """core_install descriptor per firmware (sources: see firmware.py docstring)."""

    def fw(self, kind):
        with tempfile.TemporaryDirectory() as d:
            build.make(kind, d)
            return firmware.detect(d)

    def test_strategy_matrix(self):
        want = {"muos": ("dir", "muos_manifest"), "arkos": ("dir", "es_systems_cfg"), "darkos": ("dir", "es_systems_cfg"),
                "rocknix": ("overlay", "es_overlay"), "unofficialos": ("overlay", "es_overlay"),
                "amberelec": ("overlay", "es_overlay"), "knulli": ("boot_overlay", "es_overlay")}
        for kind, (strat, reg) in want.items():
            with self.subTest(kind):
                ci = self.fw(kind)["core_install"]
                self.assertEqual((ci["strategy"], ci["register"]), (strat, reg))
                self.assertTrue(ci["select_via"])

    def test_overlay_firmwares_load_from_tmp_cores_and_persist_in_storage_cores(self):
        for kind in ("rocknix", "unofficialos", "amberelec"):
            r = self.fw(kind)
            self.assertEqual((r["cores_dir"], r["core_info_dir"]), ("/tmp/cores", "/tmp/cores"), kind)
            self.assertEqual(r["core_install"]["persist_dir"], "/storage/cores")
            self.assertEqual(r["core_install"]["lower_dir"], "/usr/lib/libretro")
            self.assertEqual(r["core_install"]["emulator"], "retroarch")      # runemu.sh / runemu.py
            self.assertTrue(r["cores_writable"])

    def test_knulli_boot_overlay_with_batocera_names(self):
        r = self.fw("knulli")
        self.assertEqual((r["cores_dir"], r["core_info_dir"]), ("/usr/lib/libretro", "/usr/share/libretro/info"))
        self.assertEqual(r["default_assign"]["emulator"], "libretro")
        self.assertEqual(r["core_install"]["src_dir"], "/userdata/system/pixeltether/cores")
        self.assertEqual(r["core_install"]["custom_sh"], "/userdata/system/custom.sh")

    def test_amberelec_uses_distribution_conf(self):
        r = self.fw("amberelec")
        self.assertEqual(r["default_assign"]["path"], "/storage/.config/distribution/configs/distribution.conf")

    def test_muos_info_dir_prefers_the_verified_retroarch_info_path(self):
        with tempfile.TemporaryDirectory() as d:
            build.make("muos", d)
            self.assertTrue(firmware.detect(d)["core_info_dir"].endswith("share/info/core_info"))   # only one present
            os.makedirs(os.path.join(d, "opt/muos/share/emulator/retroarch/info"))
            self.assertEqual(firmware.detect(d)["core_info_dir"], "/opt/muos/share/emulator/retroarch/info")

    def test_unknown_has_no_strategy(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(firmware.detect(d)["core_install"]["strategy"])


class MenuPauseTests(unittest.TestCase):
    def check(self, kind, cfg, expected):
        with tempfile.TemporaryDirectory() as d:
            build.make(kind, d, cfg)
            r = firmware.retroarch_menu_pause(d)
            self.assertEqual(r["value"], expected)
            return r

    def test_true_false_missing(self):
        for kind in ("muos", "arkos", "rocknix", "knulli", "amberelec"):
            with self.subTest(kind):
                self.assertTrue(self.check(kind, 'menu_pause_libretro = "true"\n', True)["config"])
                self.assertFalse(self.check(kind, 'a = "1"\nmenu_pause_libretro = "false"\n', False)["value"])
                self.assertIsNone(self.check(kind, 'video_vsync = "true"\n', None)["value"])
        r = self.check("muos", None, None)
        self.assertIsNone(r["config"])

    def test_last_value_wins(self):
        self.check("muos", 'menu_pause_libretro = "false"\nmenu_pause_libretro = "true"\n', True)


if __name__ == "__main__":
    unittest.main()
