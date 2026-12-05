"""'Install cores where they are missing' (cores install-missing + the cores folder in `cores scan`).
FAKE TREES ONLY - no device results."""
import hashlib
import os
import unittest

from test_cores_replace import ReplaceBase, build  # noqa: I001  (sets sys.path)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class InstallMissingTests(ReplaceBase):
    def pkg(self, core):
        return os.path.join(self.app, "cores/aarch64/glibc2.28", core + "_pixeltether_libretro.so")

    def other_core(self, d, name="mgba_libretro.so"):
        self.stock(os.path.join(d, name), tag=b"other", libname="mGBA")

    def test_none_found_offers_install_then_installs_and_restore_removes(self):
        self.other_core(self.internal)
        rc, r = self.run_cmd("scan")
        self.assertEqual(rc, 0, r)
        cf = r["cores_folder"]
        self.assertEqual(cf["path"], os.path.realpath(self.internal))
        self.assertEqual(cf["cores"], {"gambatte": "missing", "gpsp": "missing"})
        self.assertIn("_libretro.so", cf["why"])
        rc, r = self.run_cmd("install-missing")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(x["core"] for x in r["installed"]), ["gambatte", "gpsp"])
        for k in ("gpsp", "gambatte"):
            p = os.path.join(self.internal, k + "_libretro.so")
            self.assertEqual(sha(p), sha(self.pkg(k)))
        rc, r = self.run_cmd("replaced")
        self.assertEqual({e["state"] for e in r["entries"]}, {"installed"})
        self.assertEqual(self.backups(), {})                           # nothing existed: nothing backed up
        rc, r = self.run_cmd("install-missing")                         # idempotent
        self.assertEqual((rc, r["installed"]), (0, []))
        self.assertEqual({x["state"] for x in r["present"]}, {"ours"})
        rc, r = self.run_cmd("restore-originals")
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(r["removed"]), 2)
        self.assertEqual(sorted(os.listdir(self.internal)), ["mgba_libretro.so"])
        self.assertEqual(self.rman()["entries"], [])
        with open(self.conf("cores.log")) as f:
            self.assertIn("install-missing: cores folder %s" % os.path.realpath(self.internal), f.read())

    def test_mixed_stock_present_replaced_with_backup_missing_installed(self):
        g = os.path.join(self.internal, "gpsp_libretro.so")
        data = self.stock(g, tag=b"stock-gpsp", libname="gpSP")
        rc, r = self.run_cmd("scan")
        self.assertEqual(r["cores_folder"]["cores"], {"gambatte": "missing", "gpsp": "present"})
        rc, r = self.run_cmd("install-missing")
        self.assertEqual(rc, 0, r)
        self.assertEqual([x["core"] for x in r["installed"]], ["gambatte"])
        self.assertEqual(open(g, "rb").read(), data)                    # present stock core: untouched here
        rc, r = self.run_cmd("replace")                                 # ... the Replace flow takes it, with a backup
        self.assertEqual(rc, 0, r)
        self.assertEqual([os.path.basename(x["path"]) for x in r["replaced"]], ["gpsp_libretro.so"])
        self.assertEqual(list(self.backups().values()), [data])
        rc, r = self.run_cmd("restore-originals")
        self.assertEqual(rc, 0, r)
        self.assertEqual(open(g, "rb").read(), data)
        self.assertFalse(os.path.exists(os.path.join(self.internal, "gambatte_libretro.so")))

    def test_cores_folder_on_another_mount_found_and_used(self):
        mmc_cores = os.path.join(self.mmc, "MUOS/core")
        self.other_core(mmc_cores)                                      # the real cores live on another partition
        rc, r = self.run_cmd("scan")
        self.assertEqual(r["cores_folder"]["path"], os.path.realpath(mmc_cores))
        rc, r = self.run_cmd("install-missing")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["folder"], os.path.realpath(mmc_cores))
        self.assertTrue(os.path.isfile(os.path.join(mmc_cores, "gpsp_libretro.so")))
        self.assertEqual(os.listdir(self.internal), [])

    def test_partition_search_when_no_known_dir_has_cores(self):
        odd = os.path.join(self.mmc, "emus/ra/cores")
        for n in ("mgba_libretro.so", "snes9x_libretro.so"):
            self.other_core(odd, n)
        rc, r = self.run_cmd("scan")
        self.assertEqual(r["cores_folder"]["path"], os.path.realpath(odd))
        self.assertIn("partition search", r["cores_folder"]["why"])

    def test_older_build_of_ours_reported_and_updated(self):
        self.other_core(self.internal)
        self.assertEqual(self.run_cmd("install-missing")[0], 0)
        build.make_package(self.app, core_bytes=b"\x7fELFfake-core-v2-")      # the next PixelTether build
        rc, r = self.run_cmd("scan")
        self.assertEqual(r["cores_folder"]["cores"], {"gambatte": "ours_old", "gpsp": "ours_old"})
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        for k in ("gpsp", "gambatte"):
            self.assertEqual(sha(os.path.join(self.internal, k + "_libretro.so")), sha(self.pkg(k)))


if __name__ == "__main__":
    unittest.main()
