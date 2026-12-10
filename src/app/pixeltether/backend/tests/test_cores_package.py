"""package.sh output checks (runs the real packager on the current tree; no device results)."""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 5))
SCRIPT = os.path.join(ROOT, "tools", "package.sh")
NAME_MARKS = re.compile(r"nintendo|game[ _-]?boy|\bgba\b|\bgbc\b", re.I)
sys.path.insert(0, os.path.join(ROOT, "packaging"))
import build_package  # noqa: E402
MUX = "PixelTether-v%s-Universal.muxapp" % build_package.VERSION
FORBIDDEN = (".gba", ".gb", ".gbc", ".sgb", ".nds", ".bin", ".rom", ".7z", ".sav", ".srm")


def rd(p):
    with open(p, "rb") as f:
        return f.read()


def sha(p):
    return hashlib.sha256(rd(p)).hexdigest()


def build(tmp, tag):
    dist = os.path.join(tmp, "dist" + tag)
    stage = os.path.join(tmp, "stage" + tag)
    r = subprocess.run(["sh", SCRIPT, "--dist", dist, "--stage", stage], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True)
    return r, dist


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.r1, cls.d1 = build(cls.tmp.name, "1")
        cls.r2, cls.d2 = build(cls.tmp.name, "2")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_builds(self):
        self.assertEqual(self.r1.returncode, 0, self.r1.stdout)
        for n in ("pixeltether.zip", MUX, "SHA256SUMS"):
            self.assertTrue(os.path.exists(os.path.join(self.d1, n)), n)

    def test_listing_portmaster(self):
        z = zipfile.ZipFile(os.path.join(self.d1, "pixeltether.zip"))
        names = z.namelist()
        self.assertEqual(names, sorted(names))
        for req in ("PixelTether.sh", "pixeltether/port.json", "pixeltether/README.md",
                    "pixeltether/gameinfo.xml", "pixeltether/screenshot.png",
                    "pixeltether/licenses/NOTICE.txt"):
            self.assertIn(req, names)
        png = z.read("pixeltether/screenshot.png")
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(int.from_bytes(png[16:20], "big"), 640)
        self.assertEqual(int.from_bytes(png[20:24], "big"), 480)
        self.assertEqual(z.getinfo("PixelTether.sh").external_attr >> 16 & 0o777, 0o755)

    def test_listing_muxapp(self):
        names = zipfile.ZipFile(os.path.join(self.d1, MUX)).namelist()
        self.assertIn("PixelTether/mux_launch.sh", names)
        z = zipfile.ZipFile(os.path.join(self.d1, MUX))
        head = z.read("PixelTether/mux_launch.sh").decode().splitlines()
        self.assertTrue(any(l.startswith("# HELP:") for l in head))
        self.assertTrue(any(l.startswith("# ICON:") for l in head))
        self.assertTrue(all(n.startswith("PixelTether/") for n in names))

    def test_no_rom_bios_or_marks_in_names(self):
        for pkg in ("pixeltether.zip", MUX):
            for n in zipfile.ZipFile(os.path.join(self.d1, pkg)).namelist():
                self.assertFalse(n.lower().endswith(FORBIDDEN), n)
                self.assertNotRegex(n.lower(), r"bios")
                self.assertIsNone(NAME_MARKS.search(n), n)
        self.assertFalse(os.path.exists(os.path.join(self.d1, "GameBoy-Link-v0.8-Universal.muxapp")))

    def test_legacy_alias(self):
        # D13: gameboylink.zip is the spec's file name, byte-identical to
        # pixeltether.zip. Marks inside may only be functional references
        # (RetroArch playlist names) in backend code, never in UI text/locales.
        legacy = os.path.join(self.d1, "gameboylink.zip")
        self.assertTrue(os.path.exists(legacy))
        self.assertEqual(rd(legacy), rd(os.path.join(self.d1, "pixeltether.zip")))
        z = zipfile.ZipFile(legacy)
        for n in z.namelist():
            if n.endswith((".so", ".png")) or n.endswith(("backend/cores.py", "backend/corecatalog.py")):
                continue
            self.assertIsNone(re.search(rb"nintendo|game[ _-]?boy", z.read(n), re.I), n)

    @unittest.skipUnless(os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..", "..",
                                                  "build", "gpsp-arm64", "gpsp_libretro.so")),
                         "the ARM core builds are not present (e.g. GitHub CI builds x86_64 only)")
    def test_core_layout_variants_and_probe_slots(self):
        z = zipfile.ZipFile(os.path.join(self.d1, "pixeltether.zip"))
        names = z.namelist()
        self.assertIn("pixeltether/cores/variants.json", names)
        import json
        v = json.loads(z.read("pixeltether/cores/variants.json"))
        self.assertEqual(v["default"], "glibc2.28")
        for arch in ("aarch64", "armhf"):
            for core in ("gpsp", "gambatte"):
                for ext in ("so", "info"):
                    n = "pixeltether/cores/%s/glibc2.28/%s_pixeltether_libretro.%s" % (arch, core, ext)
                    self.assertIn(n, names)
        # no flat legacy layout
        self.assertNotIn("pixeltether/cores/aarch64/gpsp_pixeltether_libretro.so", names)
        for mod in ("retroarch.py", "protection.py", "cores.py", "firmware.py"):
            self.assertIn("pixeltether/backend/" + mod, names)
        # probes are built by the coordinator; when present they must be executable
        for n in names:
            if "/bin/" in n and n.endswith("pt_probe"):
                self.assertEqual(z.getinfo(n).external_attr >> 16 & 0o777, 0o755)
        # no test helpers / fake firmware shipped
        self.assertFalse([n for n in names if "fakes_fw" in n or "/tests/" in n])

    def test_launchers_pass_esudo(self):
        pm = zipfile.ZipFile(os.path.join(self.d1, "pixeltether.zip")).read("PixelTether.sh").decode()
        self.assertIn('export PT_ESUDO="$ESUDO"', pm)
        self.assertIn('id -u', pm)
        # never runs sudo itself
        self.assertNotRegex(pm, r"(?m)^\s*(sudo|\$ESUDO)\s")
        mx = zipfile.ZipFile(os.path.join(self.d1, MUX)).read(
            "PixelTether/mux_launch.sh").decode()
        self.assertIn('PT_ESUDO=""', mx)
        self.assertNotRegex(mx, r"(?m)^\s*sudo\s")

    def test_deterministic(self):
        for n in sorted(os.listdir(self.d1)):
            if n == "BUILD-NOTES.txt":
                continue
            a, b = sha(os.path.join(self.d1, n)), sha(os.path.join(self.d2, n))
            self.assertEqual(a, b, n)

    def test_sha256sums(self):
        for line in rd(os.path.join(self.d1, "SHA256SUMS")).decode().splitlines():
            h, n = line.split("  ")
            self.assertEqual(sha(os.path.join(self.d1, n)), h)


if __name__ == "__main__":
    unittest.main()
