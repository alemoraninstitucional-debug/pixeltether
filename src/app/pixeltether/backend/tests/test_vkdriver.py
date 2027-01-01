"""The Vulkan driver the app offers (vkdriver.py): only where all it needs is there, and kept only if it draws right."""
import gzip
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import updater  # noqa: E402
import vkdriver  # noqa: E402
import vulkan  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../.."))
SO, GBM = b"\x7fELF driver", b"\x7fELF gbm"


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Driver(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="ptvkd")
        self.addCleanup(shutil.rmtree, self.t, True)
        self.app, self.root = os.path.join(self.t, "app"), os.path.join(self.t, "root")
        self.probe = os.path.join(self.t, "ptvk_probe")
        gz = gzip.compress(SO, mtime=0)
        self.blobs = {"d.so.gz": gz, "g.so": GBM}
        files = (("d.so.gz", sha(gz), len(gz), vkdriver.DRIVER, sha(SO)), ("g.so", sha(GBM), len(GBM), vkdriver.GBM, sha(GBM)))
        self.gpu("Mali-G31 1 cores r0p0 0x7093")
        for p in (mock.patch.dict(os.environ, {"PIXELTETHER_VK_PROBE": self.probe, "PIXELTETHER_FW_ROOT": self.root}),
                  mock.patch.object(vkdriver, "FILES", files), mock.patch.object(vkdriver, "ROOM", 1),
                  mock.patch.object(vkdriver, "kernel_interface", lambda: self.uk),
                  mock.patch.object(vkdriver, "glibc", lambda: self.libc),
                  mock.patch.object(vkdriver, "missing_libs", lambda: self.libs)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("PIXELTETHER_CONF_DIR", None)
        self.uk, self.libc, self.libs = (11, 17), (2, 38), []
        self.draws(True)

    def gpu(self, text):
        p = os.path.join(self.root, "sys/class/misc/mali0/device/gpuinfo")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text + "\n")

    def draws(self, ok):
        """A probe that, as the real one, finds only the driver of PTVK_DRIVER_DIR."""
        with open(self.probe, "w") as f:
            f.write('#!/bin/sh\nd="$PTVK_DRIVER_DIR/%s"\nif [ -f "$d" ] && %s; then echo "CHOSEN $d : Mali-G31, Vulkan 1.1"; '
                    'else echo "CHOSEN none"; exit 1; fi\n' % (vkdriver.DRIVER, "true" if ok else "false"))
        os.chmod(self.probe, os.stat(self.probe).st_mode | stat.S_IXUSR)

    def fetch(self, url, dest=None, limit=None, accept=None):
        b = self.blobs[url.rsplit("/", 1)[1]]
        self.assertTrue(url.startswith("https://raw.githubusercontent.com/alemoraninstitucional-debug/pixeltether/main/drivers/"))
        self.assertLessEqual(len(b), limit)
        with open(dest, "wb") as f:
            f.write(b)

    def why(self, arch="aarch64"):
        c = vkdriver.check(self.app, arch)
        self.assertEqual(c["offer"], c["why"] is None)
        return c["why"]

    def install(self):
        return vkdriver.install(self.app, "aarch64", self.fetch, "x")

    def test_consoles_that_can_use_it(self):
        for uk, gpu, libc in (((11, 17), "Mali-G31 1 cores r0p0 0x7093", (2, 38)),      # H700, kernel 4.9
                              ((11, 7), "Mali-G31 2 cores r0p0 0x7093", (2, 41)),       # RK3326, kernel 4.4 r12p0
                              ((11, 36), "Mali-G52 1 cores r1p0 0x7402", (2, 34)),      # RK3566
                              ((11, 36), "Mali-G57 1 cores r0p1 0x9093", (2, 38))):
            self.uk, self.libc = uk, libc
            self.gpu(gpu)
            self.assertIsNone(self.why(), gpu)

    def test_each_thing_that_is_missing_has_its_reason(self):
        self.assertEqual(self.why("armhf"), "arch")
        for attr, bad, why in (("uk", None, "kernel"), ("uk", (11, 6), "kernel"), ("uk", (10, 40), "kernel"), ("uk", (12, 0), "kernel"),
                               ("libc", (2, 33), "glibc"), ("libc", None, "glibc"), ("libs", ["libdrm.so.2"], "libs")):
            old = getattr(self, attr)
            setattr(self, attr, bad)
            self.assertEqual(self.why(), why, (attr, bad))
            setattr(self, attr, old)
        for g in ("Mali-G71 8 cores r0p0 0x6000", "Mali-450", "", "Mali-G610 4 cores r0p0 0xA867"):
            self.gpu(g)
            self.assertEqual(self.why(), "gpu", g)
        os.unlink(os.path.join(self.root, "sys/class/misc/mali0/device/gpuinfo"))
        self.assertEqual(self.why(), "gpu")

    def test_sp_kit_goes_first(self):
        p = os.path.join(self.root, vkdriver.SPKIT, "libvulkan_malisx2-0.7.1.so")
        os.makedirs(os.path.dirname(p))
        open(p, "w").close()
        self.assertEqual(self.why(), "spkit")

    def test_no_room_and_no_probe(self):
        with mock.patch.object(vkdriver, "ROOM", 1 << 60):
            self.assertEqual(self.why(), "space")
        os.unlink(self.probe)
        self.assertEqual(self.why(), "probe")

    def test_kept_when_it_draws_right(self):
        self.assertFalse(vulkan.detect(self.app, "aarch64")["driver"])
        r = self.install()
        self.assertEqual((r["ok"], r["gpu"]), (True, "Mali-G31, Vulkan 1.1"))
        self.assertTrue(vulkan.cached(self.app)["driver"])
        self.assertEqual(self.why(), "installed")
        self.assertTrue(vulkan.detect(self.app, "aarch64")["driver"])       # and the next look finds it too
        self.assertEqual(sorted(os.listdir(vkdriver.store(self.app))), sorted([vkdriver.DRIVER, vkdriver.GBM]))

    def test_gone_when_it_does_not_and_not_offered_again(self):
        self.draws(False)
        self.assertEqual(self.install(), {"ok": False, "reason": "draws_wrong"})
        d = vkdriver.store(self.app)
        self.assertEqual((os.path.exists(d), os.path.exists(d + ".part")), (False, False))
        self.assertEqual(self.why(), "failed_before")
        with open(vkdriver._failed_path(self.app), "w") as f:       # another kernel: worth another try
            json.dump({"driver": vkdriver.VERSION, "kernel": "old"}, f)
        self.assertIsNone(self.why())

    def test_a_bad_download_leaves_nothing(self):
        for name in self.blobs:
            old = self.blobs[name]
            self.blobs[name] = old[:-1] + b"!"
            self.assertEqual(self.install()["reason"], "download")
            self.assertFalse(os.path.exists(vkdriver.store(self.app)) or os.path.exists(vkdriver.store(self.app) + ".part"))
            self.blobs[name] = old
        self.assertIsNone(self.why())                               # a bad download is not a bad driver

    def test_next_to_the_cores_and_out(self):
        cdir = os.path.join(self.t, "cores")
        os.makedirs(cdir)
        self.assertFalse(vkdriver.place(self.app, cdir))
        self.install()
        self.assertTrue(vkdriver.place(self.app, cdir) and vkdriver.place(self.app, cdir))
        self.assertEqual(sorted(os.listdir(cdir)), sorted([vkdriver.DRIVER, vkdriver.GBM]))
        with open(os.path.join(cdir, vkdriver.GBM), "w") as f:
            f.write("somebody else's")
        self.assertEqual(vkdriver.unplace(cdir), [os.path.join(cdir, vkdriver.DRIVER)])
        self.assertEqual(os.listdir(cdir), [vkdriver.GBM])


class Real(unittest.TestCase):
    def test_the_repository_has_what_the_app_asks_for(self):
        d = os.path.join(REPO, "drivers", "vulkan-malisx2-" + vkdriver.VERSION)
        if not os.path.isdir(d):
            self.skipTest("no repository here")
        self.assertTrue(vkdriver.BASE_URL.endswith("/drivers/" + os.path.basename(d) + "/"))
        for name, want, size, _here, out in vkdriver.FILES:
            with open(os.path.join(d, name), "rb") as f:
                b = f.read()
            self.assertEqual((sha(b), len(b)), (want, size))
            self.assertEqual(sha(gzip.decompress(b) if ".gz" in name else b), out)

    def test_the_source_export_keeps_them(self):
        tool = os.path.join(REPO, "packaging", "source_snapshot.py")
        if not os.path.isdir(os.path.join(REPO, "drivers")) or not os.path.isfile(tool):
            self.skipTest("no repository here")
        for name, *_ in vkdriver.FILES:             # *.so and *.gz are left out of the repository
            self.assertFalse(name.endswith((".so", ".gz", ".bin", ".zip")), name)

    def test_this_pc_is_not_a_console(self):
        self.assertEqual(vkdriver.check(tempfile.gettempdir(), "aarch64")["why"], "kernel")
        self.assertIsNone(vkdriver.kernel_interface())
        self.assertGreater(vkdriver.glibc(), (2, 0))


class Check(unittest.TestCase):
    def test_command(self):
        with mock.patch.object(vkdriver, "install", lambda *a: {"ok": True, "gpu": "G31"}):
            self.assertEqual(updater.main(["vulkan-driver"]), ({"ok": True, "gpu": "G31"}, 0))


if __name__ == "__main__":
    unittest.main()
