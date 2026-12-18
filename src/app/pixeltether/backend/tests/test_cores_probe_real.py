"""pt_probe.c compiled for the HOST (x86_64) and run against the real x86_64 test builds in build/.
Skipped when gcc or the built cores are missing. Proves only host-level dlopen behaviour, nothing about a device."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from cores_testlib import FwBase, B  # noqa: I001  (sets sys.path)

ROOT = os.path.abspath(os.path.join(B, "..", "..", "..", ".."))
SRC = os.path.join(ROOT, "src", "probe", "pt_probe.c")
CORES = {"gpsp": os.path.join(ROOT, "build/gpsp-x86_64/gpsp_libretro.so"),
         "gambatte": os.path.join(ROOT, "build/gambatte-x86_64/gambatte_pixeltether_libretro.so")}
GCC = shutil.which("gcc")


@unittest.skipUnless(GCC and os.path.isfile(SRC), "gcc or probe source missing")
class RealProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.probe = os.path.join(cls.tmp.name, "pt_probe")
        r = subprocess.run([GCC, "-O2", "-Wall", "-Werror", "-o", cls.probe, SRC, "-ldl"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        assert r.returncode == 0, r.stdout
        # a shared object without the libretro API, for the negative case
        c = os.path.join(cls.tmp.name, "x.c")
        open(c, "w").write("int x;\n")
        cls.noapi = os.path.join(cls.tmp.name, "noapi.so")
        subprocess.check_call([GCC, "-shared", "-fPIC", "-o", cls.noapi, c])
        c2 = os.path.join(cls.tmp.name, "y.c")
        open(c2, "w").write('unsigned retro_api_version(void){return 2;}\n'
                            'void retro_get_system_info(void*p){(void)p;}\n')
        cls.badver = os.path.join(cls.tmp.name, "badver.so")
        subprocess.check_call([GCC, "-shared", "-fPIC", "-o", cls.badver, c2])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_probe(self, so):
        r = subprocess.run([self.probe, so], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        return r.returncode, json.loads(r.stdout)

    @unittest.skipUnless(os.path.isfile(CORES["gambatte"]), "no x86_64 gambatte build")
    def test_real_gambatte(self):
        rc, j = self.run_probe(CORES["gambatte"])
        self.assertEqual((rc, j["ok"], j["api_version"]), (0, True, 1), j)
        self.assertTrue(j["library_name"])
        self.assertIn("valid_extensions", j)

    @unittest.skipUnless(os.path.isfile(CORES["gpsp"]), "no x86_64 gpsp build")
    def test_real_gpsp(self):
        rc, j = self.run_probe(CORES["gpsp"])
        self.assertEqual((rc, j["ok"]), (0, True), j)

    def test_failures_print_json_and_exit_1(self):
        for so, needle in ((self.noapi, "retro_api_version missing"), (self.badver, "!= 1"),
                           ("/nonexistent/core.so", "cannot open")):
            rc, j = self.run_probe(so)
            self.assertEqual((rc, j["ok"]), (1, False))
            self.assertIn(needle, j["error"])
        p = os.path.join(self.tmp.name, "notelf.so")
        open(p, "w").write("garbage")
        self.assertEqual(self.run_probe(p)[0], 1)

    def test_usage(self):
        r = subprocess.run([self.probe], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 2)

    @unittest.skipUnless(all(os.path.isfile(c) for c in CORES.values()), "x86_64 builds missing")
    def test_end_to_end_install_with_real_probe(self):
        class T(FwBase):
            ra_arch = "x86_64"

            def runTest(self):
                pass
        t = T()
        t.setUp()
        try:
            d = os.path.join(t.app, "cores/x86_64/glibc2.28")
            os.makedirs(d, exist_ok=True)
            for n, src in CORES.items():
                shutil.copyfile(src, os.path.join(d, "%s_pixeltether_libretro.so" % n))
                open(os.path.join(d, "%s_pixeltether_libretro.info" % n), "w").write("x")
            os.makedirs(os.path.join(t.app, "bin/x86_64"), exist_ok=True)
            shutil.copyfile(self.probe, os.path.join(t.app, "bin/x86_64/pt_probe"))
            os.chmod(os.path.join(t.app, "bin/x86_64/pt_probe"), 0o755)
            rc, r = t.run_cmd("install")
            self.assertEqual(rc, 0, r)
            self.assertTrue(r["probe"]["gambatte"]["library_name"])
            # a corrupted core is refused by the real probe and rolled back
            with open(os.path.join(d, "gpsp_pixeltether_libretro.so"), "wb") as f:
                f.write(b"\x7fELF-truncated")
            rc, r = t.run_cmd("update")
            self.assertEqual((rc, r["error"]), (1, "msg.core_load_failed"), r)
        finally:
            t.doCleanups()
            t.tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
