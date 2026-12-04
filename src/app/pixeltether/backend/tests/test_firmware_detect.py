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

    def test_unverified_marked(self):
        for k in ("arkos", "rocknix", "unofficialos", "amberelec", "knulli"):
            r = firmware.detect(self.tree(k))
            self.assertIn("unverified", " ".join(r["evidence"]), k)
            self.assertFalse(r["default_assign"]["verified"], k)

    def test_immutable_not_writable_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            build.make("rocknix", d)
            os.rmdir(os.path.join(d, "usr/lib/libretro"))
            self.assertFalse(firmware.detect(d)["cores_writable"])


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
