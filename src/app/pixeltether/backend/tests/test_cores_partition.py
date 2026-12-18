"""Partition check (P0) with fake mount tables. FAKE TREES ONLY - no device results."""
import os
import unittest
from unittest import mock

from cores_testlib import FwBase, devfn, mountinfo  # noqa: I001  (sets sys.path)
import cores  # noqa: E402

NF = "msg.core_dir_not_found"


class MountParseTests(unittest.TestCase):
    def test_parse_escapes_and_options(self):
        txt = ("36 25 179:1 / /mnt/SD\\040CARD rw,relatime shared:1 - vfat /dev/mmcblk0p1 rw,fmask=0022\n"
               "37 25 0:5 / /ro ro - squashfs /dev/loop0 ro\n")
        m = cores.parse_mountinfo(txt)
        self.assertEqual(m[0]["mountpoint"], "/mnt/SD CARD")
        self.assertEqual(m[0]["source"], "/dev/mmcblk0p1")
        self.assertIn("rw", m[0]["opts"])
        self.assertEqual(m[1]["fstype"], "squashfs")

    def test_locate_longest_prefix_and_later_wins(self):
        m = cores.parse_mountinfo(mountinfo([(1, "/", "/dev/a"), (2, "/mnt", "/dev/b"), (3, "/mnt/x", "/dev/c"),
                                              (4, "/mnt/x", "/dev/d")]))
        self.assertEqual(cores.locate("/etc", m)["id"], "1")
        self.assertEqual(cores.locate("/mnt/y", m)["id"], "2")
        self.assertEqual(cores.locate("/mnt/x/z", m)["id"], "4")
        self.assertEqual(cores.locate("/mnt/xx", m)["id"], "2")      # prefix must end at a path boundary


class PartitionTests(FwBase):
    def table(self, extra=(), root_opts="rw"):
        return [(1, "/", "/dev/root", root_opts)] + list(extra)

    def run_with(self, entries, *argv, **kw):
        with mock.patch.object(cores, "_read_mountinfo", return_value=mountinfo(entries)), \
                mock.patch.object(cores, "_st_dev", devfn(entries)):
            return self.run_cmd(*argv)

    def assert_needs_auth(self, rc, r, entries):
        """A cores dir on another filesystem than the port: nothing written until the user says yes; then it
        installs (v0.8: the RetroArch binary may live anywhere, e.g. dArkOS /opt/retroarch)."""
        self.assertEqual(rc, 1, r)
        self.assertEqual(list(r), ["needs_authorization"], r)
        for d in ("opt/muos/share/core", "opt/muos/share/info/core_info"):
            self.assertEqual(os.listdir(os.path.join(self.root, d)), [])
        self.assertFalse(os.path.exists(self.conf("manifest.json")))
        rc, r2 = self.run_with(entries, "install", "--authorize", r["needs_authorization"])
        self.assertEqual(rc, 0, r2)
        self.assertEqual(len(os.listdir(os.path.join(self.root, "opt/muos/share/core"))), 2)

    def assert_refused(self, rc, r, needle):
        self.assertEqual(rc, 1, r)
        self.assertEqual(r["error"], NF)                      # exactly the user-facing key
        self.assertIn(needle, r["detail"])                    # technical reason in the detail
        with open(self.conf("cores.log")) as f:               # and in the log
            self.assertIn(needle, f.read())
        for d in ("opt/muos/share/core", "opt/muos/share/info/core_info"):
            self.assertEqual(os.listdir(os.path.join(self.root, d)), [])
        self.assertFalse(os.path.exists(self.conf("manifest.json")))

    def test_all_on_one_mount_ok(self):
        rc, r = self.run_with(self.table(), "install")
        self.assertEqual(rc, 0, r)
        m = self.manifest()["partition"]
        self.assertEqual(m["mount_source"], "/dev/root")
        self.assertEqual(m["st_dev"], 1)

    def test_all_on_one_sd_card_ok(self):
        rc, r = self.run_with(self.table([(7, self.t, "/dev/mmcblk1p1")]), "install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(self.manifest()["partition"]["mount_source"], "/dev/mmcblk1p1")

    def test_two_sd_cards_refused(self):
        # port on SD1, RetroArch + cores on SD2
        e = self.table([(7, self.app, "/dev/mmcblk0p1"), (8, self.root, "/dev/mmcblk1p1")])
        rc, r = self.run_with(e, "install")
        self.assert_needs_auth(rc, r, e)

    def test_cores_dir_alone_on_other_sd_refused(self):
        cd = os.path.join(self.root, "opt/muos/share/core")
        e = self.table([(7, self.t, "/dev/mmcblk0p1"), (8, cd, "/dev/mmcblk1p1")])
        rc, r = self.run_with(e, "install")
        self.assert_needs_auth(rc, r, e)

    def test_internal_storage_when_port_on_sd_refused(self):
        e = self.table([(7, self.app, "/dev/mmcblk0p1")])
        rc, r = self.run_with(e, "install")
        self.assert_needs_auth(rc, r, e)

    def test_retroarch_on_other_fs_is_fine(self):
        # dArkOS: /opt/retroarch/bin/retroarch on one partition, the cores dir on another
        exe = os.path.join(self.root, "usr")
        rc, r = self.run_with(self.table([(7, self.t, "/dev/mmcblk0p1"), (8, exe, "/dev/rootfs")]), "install")
        self.assertEqual(rc, 0, r)

    def test_same_dev_different_source_refused(self):
        entries = self.table([(7, self.app, "/dev/sdX1")])
        with mock.patch.object(cores, "_read_mountinfo", return_value=mountinfo(entries)), \
                mock.patch.object(cores, "_st_dev", lambda p: 5):
            rc, r = self.run_cmd("install")
        self.assertEqual(list(r), ["needs_authorization"], r)

    def test_symlink_crossing_to_other_partition_refused(self):
        sd2 = os.path.join(self.root, "mnt/sd2")
        os.makedirs(os.path.join(sd2, "cores"))
        cd = os.path.join(self.root, "opt/muos/share/core")
        os.rmdir(cd)
        os.symlink("../../../mnt/sd2/cores", cd)                  # inside the tree, but another mount
        rc, r = self.run_with(self.table([(9, sd2, "/dev/mmcblk1p1")]), "install")
        self.assertEqual((rc, list(r)), (1, ["needs_authorization"]), r)
        self.assertEqual(r["needs_authorization"], os.path.realpath(os.path.join(sd2, "cores")))
        self.assertEqual(os.listdir(os.path.join(sd2, "cores")), [])
        self.assertFalse(os.path.exists(self.conf("manifest.json")))

    def test_symlink_on_same_partition_is_fine(self):
        real = os.path.join(self.root, "mnt/store/cores")
        os.makedirs(real)
        cd = os.path.join(self.root, "opt/muos/share/core")
        os.rmdir(cd)
        os.symlink("../../../mnt/store/cores", cd)
        rc, r = self.run_with(self.table(), "install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(os.listdir(real)), 2)

    def test_readonly_mount_refused(self):
        for opts, sup in (("ro", "rw"), ("rw", "ro")):
            with self.subTest(opts + sup):
                rc, r = self.run_with([(1, "/", "/dev/root", opts, "ext4", sup)], "install")
                self.assert_refused(rc, r, "read-only mount")

    def test_readonly_squashfs_refused(self):
        rc, r = self.run_with([(1, "/", "/dev/loop0", "rw", "squashfs", "rw")], "install")
        self.assert_refused(rc, r, "read-only mount")

    def test_readonly_via_statvfs_refused(self):
        with mock.patch.object(cores, "_statvfs_ro", return_value=True):
            rc, r = self.run_cmd("install")
        self.assert_refused(rc, r, "read-only mount")

    def test_no_mount_table_fails_closed(self):
        with mock.patch.object(cores, "_read_mountinfo", side_effect=OSError("no proc")):
            rc, r = self.run_cmd("install")
        self.assert_refused(rc, r, "mountinfo unavailable")

    def test_no_retroarch_refused(self):
        os.unlink(os.path.join(self.root, "usr/bin/retroarch"))
        rc, r = self.run_cmd("install")
        self.assert_refused(rc, r, "retroarch")

    def test_update_and_set_default_also_check(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        entries = self.table([(8, self.root, "/dev/mmcblk1p1"), (7, self.app, "/dev/mmcblk0p1")])
        rc, r = self.run_with(entries, "update")
        self.assertEqual((rc, list(r)), (1, ["needs_authorization"]), r)

    def test_info_reports_partition_without_failing(self):
        rc, r = self.run_with(self.table([(7, self.app, "/dev/mmcblk0p1")]), "info")
        self.assertEqual(rc, 0)
        self.assertFalse(r["partition"]["ok"])
        self.assertIn("needs authorization", r["partition"]["reason"])
        rc, r = self.run_with(self.table(), "info")
        self.assertTrue(r["partition"]["ok"])
        self.assertEqual(set(r["partition"]["parts"]), {"install_dir", "cores_dir"})

    def test_overlay_cores_dir_uses_upperdir(self):
        # overlay cores dir over a RO lower, upper on the port filesystem
        ov = os.path.join(self.root, "opt/muos/share/core")
        up = os.path.join(self.root, "store/cores")
        os.makedirs(up)
        entries = self.table([(9, ov, "overlay", "rw", "overlay", "rw,lowerdir=/ro,upperdir=%s,workdir=/w" % up)])
        rc, r = self.run_with(entries, "install")
        self.assertEqual(rc, 0, r)
        # writes go through the merged mount (the supported way); the upperdir only decides the partition check
        self.assertEqual(len(os.listdir(ov)), 2)
        self.assertEqual(os.listdir(up), [])


class AuthorizationTests(FwBase):
    def test_config_on_other_partition_needs_authorization(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        ovd = os.path.join(self.root, "opt/muos/share/info/override")
        entries = [(1, "/", "/dev/root"), (7, ovd, "/dev/mmcblk1p1")]
        with mock.patch.object(cores, "_read_mountinfo", return_value=mountinfo(entries)), \
                mock.patch.object(cores, "_st_dev", devfn(entries)):
            before = self.tree_snapshot()
            rc, r = self.run_cmd("set-default")
            self.assertEqual(rc, 1)
            self.assertEqual(list(r), ["needs_authorization"])
            path = r["needs_authorization"]
            self.assertTrue(path.startswith(ovd))
            self.assertEqual(self.tree_snapshot(), before)         # nothing modified without consent
            # the UI re-calls the same command with --authorize <path>; every other target needs its own yes
            seen = [path]
            for _ in range(5):
                rc, r = self.run_cmd("set-default", *sum([["--authorize", p] for p in seen], []))
                if "needs_authorization" in r:
                    seen.append(r["needs_authorization"])
                else:
                    break
            self.assertEqual(rc, 0, r)
            self.assertEqual(len(r["defaults"]), 3)


if __name__ == "__main__":
    unittest.main()
