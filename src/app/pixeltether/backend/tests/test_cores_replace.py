"""'Replace system cores' (scan / replace / restore-originals / replaced). FAKE TREES ONLY - no device results."""
import hashlib
import itertools
import json
import os
import unittest
from unittest import mock

from cores_testlib import FwBase, build, mountinfo, devfn  # noqa: I001  (sets sys.path)
import cores  # noqa: E402


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class ReplaceBase(FwBase):
    extra_mounts = ()

    def setUp(self):
        FwBase.setUp(self)
        build.make_package(self.app, arch="armhf", core_bytes=b"\x7fELFarmhf-core-")
        self.internal = os.path.join(self.root, "opt/muos/share/core")
        self.mmc = os.path.join(self.root, "mnt/mmc")
        self.sd2 = os.path.join(self.root, "mnt/sdcard")
        for d in (self.mmc, self.sd2):
            os.makedirs(d, exist_ok=True)
        ents = [(1, self.t, "/dev/internal"), (2, self.mmc, "/dev/mmcblk0p1"),
                (3, self.sd2, "/dev/mmcblk1p1", "ro", "squashfs", "ro")] + list(self.extra_mounts)
        for p in (mock.patch.object(cores, "_read_mountinfo", lambda: mountinfo(ents)),
                  mock.patch.object(cores, "_st_dev", devfn(ents)),
                  mock.patch.object(cores, "_priv_argv", lambda a: None)):
            p.start()
            self.addCleanup(p.stop)

    def stock(self, path, arch="aarch64", tag=b"A", libname="", mode=None):
        b = build.ARCHES[arch]
        data = build.elf_bytes(b[0], b[1], b[2], b[3]) + (b"LIBNAME=%s " % libname.encode() if libname else b"") + tag
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        if mode:
            os.chmod(path, mode)
        return data

    def scan(self):
        rc, r = self.run_cmd("scan")
        self.assertEqual(rc, 0, r)
        return {os.path.relpath(f["path"], self.root): f for f in r["found"]}, r

    def backups(self):
        d = os.path.join(self.app, "conf", "core-backups")
        return {n: open(os.path.join(d, n), "rb").read() for n in sorted(os.listdir(d))} if os.path.isdir(d) else {}

    def rman(self):
        with open(os.path.join(self.app, "conf", "core-replace.json")) as f:
            return json.load(f)


class ScanTests(ReplaceBase):
    def test_name_variants_found_and_replaced_under_own_names(self):
        d = self.internal
        names = ["gpsp_libretro.so", "gpsp_rpi_libretro.so", "GPSP_libretro.so", "gambatte_plus_libretro.so"]
        for n in names:
            self.stock(os.path.join(d, n), tag=n.encode())
        self.stock(os.path.join(d, "gpsp_tool.so"), libname="Tool")
        self.stock(os.path.join(d, "gpsp_libretro.so.bak"), tag=b"bak")
        with open(os.path.join(d, "gpsp_pixeltether_libretro.so"), "wb") as f:
            f.write(b"ours-installed-by-named-install")
        found, _ = self.scan()
        rel = lambda n: os.path.relpath(os.path.join(d, n), self.root)  # noqa: E731
        for n in names:
            self.assertIsNone(found[rel(n)]["reason"], n)
        self.assertEqual(found[rel("gpsp_tool.so")]["reason"], "not_a_gpsp_core")
        self.assertTrue(found[rel("gpsp_pixeltether_libretro.so")]["is_ours"])
        self.assertNotIn(rel("gpsp_libretro.so.bak"), found)
        self.assertEqual(found[rel("gambatte_plus_libretro.so")]["core"], "gambatte")
        before_tool = open(os.path.join(d, "gpsp_tool.so"), "rb").read()
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(os.path.basename(x["path"]) for x in r["replaced"]), sorted(names))
        for n in names:
            want = "gambatte" if n.startswith("gambatte") else "gpsp"
            self.assertEqual(sha(os.path.join(d, n)),
                             sha(os.path.join(self.app, "cores/aarch64/glibc2.28", want + "_pixeltether_libretro.so")))
        self.assertEqual(open(os.path.join(d, "gpsp_tool.so"), "rb").read(), before_tool)
        self.assertEqual(open(os.path.join(d, "gpsp_pixeltether_libretro.so"), "rb").read(),
                         b"ours-installed-by-named-install")
        self.assertEqual({e["basename"] for e in self.rman()["entries"]}, set(names))

    def test_multiple_partitions_and_authorization(self):
        a = os.path.join(self.internal, "gpsp_libretro.so")
        b = os.path.join(self.mmc, "MUOS/core/gambatte_libretro.so")
        self.stock(a, tag=b"int")
        self.stock(b, tag=b"mmc")
        found, r = self.scan()
        self.assertEqual(len(found), 2)
        self.assertFalse(found[os.path.relpath(a, self.root)]["outside_app_partition"])
        self.assertTrue(found[os.path.relpath(b, self.root)]["outside_app_partition"])
        for k in ("path", "core", "arch", "writable", "reason", "sha256", "is_ours"):
            self.assertIn(k, found[os.path.relpath(a, self.root)])
        self.assertIn("elapsed_s", r)
        self.assertFalse(r["truncated"])
        rc, r = self.run_cmd("replace")
        self.assertEqual((rc, r), (1, {"needs_authorization": os.path.realpath(b),
                                       "authorize_dirs": [os.path.dirname(os.path.realpath(b))]}))
        self.assertEqual(open(a, "rb").read()[-3:], b"int")          # nothing written before authorization
        self.assertEqual(self.backups(), {})
        rc, r = self.run_cmd("replace", "--authorize", b)
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(r["replaced"]), 2)

    def test_one_authorization_per_folder_for_the_whole_set(self):
        # field: 4 files outside the app partition asked 4 times; now one answer covers every folder
        d1, d2 = os.path.join(self.mmc, "MUOS/core"), os.path.join(self.mmc, "RetroArch/cores")
        files = [os.path.join(d1, "gpsp_libretro.so"), os.path.join(d1, "gambatte_libretro.so"),
                 os.path.join(d2, "gpsp_libretro.so"), os.path.join(d2, "gambatte_libretro.so")]
        for i, p in enumerate(files):
            self.stock(p, tag=b"f%d" % i)
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 1, r)
        dirs = sorted({os.path.dirname(os.path.realpath(p)) for p in files})
        self.assertEqual(r["authorize_dirs"], dirs, "every folder in one answer")
        self.assertEqual(self.backups(), {}, "nothing written before the yes")
        rc, r = self.run_cmd("replace", *sum([["--authorize", d] for d in dirs], []))
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(r["replaced"]), 4)

    def test_readonly_squashfs_skipped(self):
        p = os.path.join(self.sd2, "cores/gpsp_libretro.so")
        data = self.stock(p)
        found, _ = self.scan()
        self.assertEqual(found[os.path.relpath(p, self.root)]["reason"], "read_only")
        self.assertFalse(found[os.path.relpath(p, self.root)]["writable"])
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["replaced"], [])
        self.assertEqual(r["skipped"][0]["reason"], "read_only")
        self.assertEqual(open(p, "rb").read(), data)

    def test_rom_and_media_dirs_skipped(self):
        for d in ("ROMS/gba", "roms/x", "BIOS", "saves", "music", "emus/states"):
            self.stock(os.path.join(self.mmc, d, "gpsp_libretro.so"))
        ok = os.path.join(self.mmc, "emus/gpsp_libretro.so")
        self.stock(ok)
        found, _ = self.scan()
        self.assertEqual(list(found), [os.path.relpath(ok, self.root)])

    def test_dir_with_many_files_skipped(self):
        d = os.path.join(self.mmc, "junk")
        os.makedirs(d)
        for i in range(520):
            open(os.path.join(d, "f%d.txt" % i), "w").close()
        self.stock(os.path.join(d, "gpsp_libretro.so"))
        found, _ = self.scan()
        self.assertEqual(found, {})

    def test_symlink_dedupe(self):
        real = os.path.join(self.mmc, "emus/gpsp_libretro.so")
        self.stock(real)
        os.symlink(real, os.path.join(self.internal, "gpsp_alias_libretro.so"))
        os.symlink(os.path.dirname(real), os.path.join(self.internal, "linkdir"))
        found, _ = self.scan()
        self.assertEqual(list(found), [os.path.relpath(real, self.root)])

    def test_arch_selection(self):
        self.stock(os.path.join(self.internal, "gpsp_libretro.so"), arch="armhf", tag=b"hf")
        self.stock(os.path.join(self.internal, "gambatte_libretro.so"), arch="aarch64", tag=b"a64")
        found, _ = self.scan()
        arches = {f["core"]: f["arch"] for f in found.values()}
        self.assertEqual(arches, {"gpsp": "armhf", "gambatte": "aarch64"})
        self.assertEqual(self.run_cmd("replace")[0], 0)
        self.assertEqual(sha(os.path.join(self.internal, "gpsp_libretro.so")),
                         sha(os.path.join(self.app, "cores/armhf/glibc2.28/gpsp_pixeltether_libretro.so")))
        self.assertEqual(sha(os.path.join(self.internal, "gambatte_libretro.so")),
                         sha(os.path.join(self.app, "cores/aarch64/glibc2.28/gambatte_pixeltether_libretro.so")))

    def test_no_package_binary_for_arch(self):
        import shutil
        shutil.rmtree(os.path.join(self.app, "cores/armhf"))
        p = os.path.join(self.internal, "gpsp_libretro.so")
        self.stock(p, arch="armhf")
        found, _ = self.scan()
        self.assertEqual(found[os.path.relpath(p, self.root)]["reason"], "no_package_binary")

    def test_scan_time_budget_cutoff(self):
        for i in range(30):
            os.makedirs(os.path.join(self.mmc, "d%02d" % i))
        self.stock(os.path.join(self.mmc, "d29/gpsp_libretro.so"))
        tick = itertools.count()
        with mock.patch.object(cores, "_clock", lambda: next(tick) * 1.0):
            rc, r = self.run_cmd("scan")
        self.assertEqual(rc, 0)
        self.assertTrue(r["truncated"])
        self.assertEqual(r["found"], [])
        self.assertTrue(os.path.isfile(self.conf("scan-progress.json")))


class ReplaceRestoreTests(ReplaceBase):
    def setUp(self):
        ReplaceBase.setUp(self)
        self.a = os.path.join(self.internal, "gpsp_libretro.so")
        self.b = os.path.join(self.internal, "gambatte_libretro.so")
        self.da = self.stock(self.a, tag=b"stock-gpsp", mode=0o750)
        self.db = self.stock(self.b, tag=b"stock-gamb", mode=0o644)

    def test_restore_byte_identical_mode_owner(self):
        st = os.stat(self.a)
        self.assertEqual(self.run_cmd("replace")[0], 0)
        self.assertNotEqual(open(self.a, "rb").read(), self.da)
        self.assertEqual(os.stat(self.a).st_mode & 0o7777, 0o750)
        self.assertEqual(len(self.backups()), 2)
        e = [x for x in self.rman()["entries"] if x["basename"] == "gpsp_libretro.so"][0]
        for k in ("path", "realpath", "st_dev", "sha256", "size", "mode", "uid", "gid", "mtime", "firmware",
                  "arch", "our_sha256", "time"):
            self.assertIn(k, e)
        rc, r = self.run_cmd("restore-originals")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(os.path.basename(x) for x in r["restored"]), ["gambatte_libretro.so", "gpsp_libretro.so"])
        self.assertEqual(open(self.a, "rb").read(), self.da)
        self.assertEqual(open(self.b, "rb").read(), self.db)
        s2 = os.stat(self.a)
        self.assertEqual((s2.st_mode & 0o7777, s2.st_uid, s2.st_gid), (0o750, st.st_uid, st.st_gid))
        self.assertEqual(int(s2.st_mtime), int(st.st_mtime))
        self.assertEqual(self.backups(), {})
        self.assertEqual(self.rman()["entries"], [])
        self.assertEqual(r["remaining"], 0)

    def test_restore_single_path(self):
        self.run_cmd("replace")
        rc, r = self.run_cmd("restore-originals", "--path", self.a)
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["remaining"], 1)
        self.assertEqual(open(self.a, "rb").read(), self.da)
        self.assertNotEqual(open(self.b, "rb").read(), self.db)
        rc, r = self.run_cmd("replaced")
        self.assertEqual([x["name"] for x in r["entries"]], ["gambatte_libretro.so"])
        self.assertEqual(r["entries"][0]["state"], "replaced")

    def test_idempotent_second_install_refused_backups_untouched(self):
        self.run_cmd("replace")
        before = self.backups()
        man = open(os.path.join(self.app, "conf", "core-replace.json")).read()
        rc, r = self.run_cmd("replace")
        self.assertEqual((rc, r["error"]), (1, "msg.cores_already_installed"))
        self.assertEqual(self.backups(), before)
        self.assertEqual(open(os.path.join(self.app, "conf", "core-replace.json")).read(), man)
        for h in before.values():
            self.assertIn(h, (self.da, self.db))                 # backups are the ORIGINALS, never our files

    def test_mixed_ours_and_original(self):
        self.run_cmd("replace", "--core", "gpsp")
        before = self.backups()
        rc, r = self.run_cmd("replace")                          # gpsp is ours, gambatte still original
        self.assertEqual(rc, 0, r)
        self.assertEqual([os.path.basename(x["path"]) for x in r["replaced"]], ["gambatte_libretro.so"])
        self.assertEqual([os.path.basename(x) for x in r["already_ours"]], ["gpsp_libretro.so"])
        after = self.backups()
        self.assertEqual(len(after), 2)
        self.assertEqual(after[sorted(before)[0]], before[sorted(before)[0]])
        self.assertNotIn(sha(self.a), [n[:-3] for n in after])

    def test_shipped_core_sitting_at_stock_name_is_not_backed_up(self):
        ours = os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so")
        with open(ours, "rb") as f, open(self.a, "wb") as g:
            g.write(f.read())
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(self.backups().popitem()[1], self.db)

    def test_firmware_update_overwrites_ours_reinstall_keeps_old_backup(self):
        self.run_cmd("replace")
        old = self.backups()
        new = self.stock(self.a, tag=b"stock-gpsp-FW-UPDATE", mode=0o750)       # firmware update rewrote the file
        rc, r = self.run_cmd("replaced")
        st = {x["name"]: x["state"] for x in r["entries"]}
        self.assertEqual(st["gpsp_libretro.so"], "replaced_by_other")
        self.assertTrue([x for x in r["entries"] if x["name"] == "gpsp_libretro.so"][0]["reinstall"])
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        bk = self.backups()
        self.assertEqual(len(bk), 3)
        for k, v in old.items():
            self.assertEqual(bk[k], v)                                           # old backups kept byte-identical
        self.assertIn(new, bk.values())
        rc, r = self.run_cmd("restore-originals", "--path", self.a)
        self.assertEqual(open(self.a, "rb").read(), new)                         # newest original comes back
        self.assertIn(self.a, r["superseded_kept"])

    def test_restore_refused_when_replaced_by_other_then_force_or_discard(self):
        self.run_cmd("replace")
        other = b"somebody-else"
        open(self.a, "wb").write(other)
        bk = self.backups()
        rc, r = self.run_cmd("restore-originals")
        self.assertEqual(rc, 0, r)
        self.assertEqual([x["path"] for x in r["replaced_by_other"]], [self.a])
        self.assertEqual(open(self.a, "rb").read(), other)
        self.assertEqual(open(self.b, "rb").read(), self.db)                      # the other one did restore
        self.assertIn(sha(self.a) if False else hashlib.sha256(self.da).hexdigest() + ".so", self.backups())
        self.assertEqual(len(self.backups()), len(bk) - 1)
        rc, r = self.run_cmd("restore-originals", "--path", self.a, "--force")
        self.assertEqual(open(self.a, "rb").read(), self.da)
        self.assertEqual(self.backups(), {})

    def test_discard_forgets_entry_without_touching_file(self):
        self.run_cmd("replace")
        open(self.a, "wb").write(b"x")
        rc, r = self.run_cmd("restore-originals", "--path", self.a, "--discard")
        self.assertEqual((rc, r["discarded"]), (0, [self.a]))
        self.assertEqual(open(self.a, "rb").read(), b"x")
        self.assertEqual(len(self.backups()), 1)

    def test_rollback_on_mid_run_failure(self):
        real = cores._install_file
        calls = []

        def flaky(src, dst, *a, **k):
            calls.append(dst)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real(src, dst, *a, **k)
        with mock.patch.object(cores, "_install_file", flaky):
            rc, r = self.run_cmd("replace")
        self.assertEqual((rc, r["error"]), (1, "msg.replace_failed"))
        self.assertEqual(open(self.a, "rb").read(), self.da)
        self.assertEqual(open(self.b, "rb").read(), self.db)
        self.assertEqual(self.rman()["entries"], [])
        self.assertEqual(self.backups(), {})
        self.assertEqual(os.stat(self.a).st_mode & 0o7777, 0o750)
        self.assertFalse([n for n in os.listdir(self.internal) if n.startswith(".")])

    def test_failed_load_probe_of_our_core_touches_nothing(self):
        p = os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so")
        with open(p, "ab") as f:
            f.write(b"BADCORE")
        rc, r = self.run_cmd("replace")
        self.assertEqual((rc, r["error"]), (1, "msg.core_load_failed"))
        self.assertEqual(open(self.a, "rb").read(), self.da)
        self.assertEqual(self.backups(), {})

    def test_pending_entry_is_settled_after_crash(self):
        # crash after the manifest entry was written but before the file was replaced
        rc = os.path.join(self.app, "conf")
        os.makedirs(os.path.join(rc, "core-backups"))
        h = hashlib.sha256(self.da).hexdigest()
        with open(os.path.join(rc, "core-backups", h + ".so"), "wb") as f:
            f.write(self.da)
        e = {"eid": "0123456789ab", "path": self.a, "realpath": self.a, "basename": "gpsp_libretro.so", "sha256": h,
             "our_sha256": "f" * 64, "state": "pending", "mode": 0o750, "uid": 0, "gid": 0, "core": "gpsp"}
        with open(os.path.join(rc, "core-replace.json"), "w") as f:
            json.dump({"schema": 1, "entries": [e]}, f)
        rc_, r = self.run_cmd("restore-originals")
        self.assertEqual(rc_, 0, r)
        self.assertEqual(self.rman()["entries"], [])
        self.assertEqual(self.backups(), {})
        self.assertEqual(open(self.a, "rb").read(), self.da)

    def test_priv_entry_validation_is_closed(self):
        out = __import__("io").StringIO()
        self.assertEqual(cores._priv_main(["rm", "-rf", "/"], out), 1)
        self.assertEqual(cores._priv_main(["replace", "../../etc/passwd"], out), 1)
        e = {"realpath": "/etc/passwd", "sha256": "a" * 64, "our_sha256": "b" * 64}
        with self.assertRaises(cores.CoreError):
            cores._check_entry(os.path.join(self.app, "conf"), e)


if __name__ == "__main__":
    unittest.main()


class UpgradeTests(ReplaceBase):
    """stock -> ours v1 -> ours v2: the old build of ours is updated in place; the stock backup stays the original."""

    def setUp(self):
        ReplaceBase.setUp(self)
        self.a = os.path.join(self.internal, "gpsp_libretro.so")
        self.b = os.path.join(self.internal, "gambatte_libretro.so")
        self.da = self.stock(self.a, tag=b"stock-gpsp", mode=0o750)
        self.db = self.stock(self.b, tag=b"stock-gamb", mode=0o644)
        self.pkg = os.path.join(self.app, "cores/aarch64/glibc2.28")

    def new_release(self, tag=b"v2"):
        for n in ("gpsp", "gambatte"):
            p = os.path.join(self.pkg, n + "_pixeltether_libretro.so")
            with open(p, "ab") as f:
                f.write(b"-" + tag)
        return {n: sha(os.path.join(self.pkg, n + "_pixeltether_libretro.so")) for n in ("gpsp", "gambatte")}

    def test_old_build_is_updated_and_restore_still_gives_the_stock_original(self):
        self.assertEqual(self.run_cmd("replace")[0], 0)
        v1 = sha(self.a)
        bk = self.backups()
        v2 = self.new_release()
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["replaced"], [])
        self.assertEqual(sorted(os.path.basename(x["path"]) for x in r["updated"]),
                         ["gambatte_libretro.so", "gpsp_libretro.so"])
        self.assertEqual((sha(self.a), sha(self.b)), (v2["gpsp"], v2["gambatte"]))
        u = [x for x in r["updated"] if x["path"] == self.a][0]
        self.assertEqual((u["previous_sha256"], u["sha256"], u["original_sha256"]),
                         (v1, v2["gpsp"], hashlib.sha256(self.da).hexdigest()))
        self.assertEqual(self.backups(), bk)                              # still the stock originals, untouched
        self.assertEqual(os.stat(self.a).st_mode & 0o7777, 0o750)
        e = [x for x in self.rman()["entries"] if x["realpath"] == self.a][0]
        self.assertEqual((e["our_sha256"], e["state"], e["sha256"]), (v2["gpsp"], "replaced", hashlib.sha256(self.da).hexdigest()))
        self.assertNotIn("prev_our_sha256", e)
        rc, r = self.run_cmd("replace")                                   # now current: already installed
        self.assertEqual((rc, r["error"]), (1, "msg.cores_already_installed"))
        rc, r = self.run_cmd("restore-originals")
        self.assertEqual(rc, 0, r)
        self.assertEqual((open(self.a, "rb").read(), open(self.b, "rb").read()), (self.da, self.db))
        self.assertEqual(self.backups(), {})

    def test_already_installed_only_when_the_hashes_are_current(self):
        self.run_cmd("replace")
        rc, r = self.run_cmd("replace")
        self.assertEqual((rc, r["error"]), (1, "msg.cores_already_installed"))
        self.new_release()
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(r["updated"]), 2)

    def test_file_modified_by_someone_else_is_not_touched(self):
        self.run_cmd("replace")
        open(self.a, "wb").write(b"third-party-build")
        self.new_release()
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual([os.path.basename(x["path"]) for x in r["updated"]], ["gambatte_libretro.so"])
        self.assertEqual(open(self.a, "rb").read(), b"third-party-build")

    def test_a_failed_upgrade_keeps_the_old_build_and_the_entry_consistent(self):
        self.run_cmd("replace")
        v1 = sha(self.a)
        self.new_release()
        real = cores._install_file

        def boom(src, dst, *a, **kw):
            if dst == self.a:
                raise OSError(28, "No space left on device")
            return real(src, dst, *a, **kw)
        with mock.patch.object(cores, "_install_file", boom):
            rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual([os.path.basename(x["path"]) for x in r["updated"]], ["gambatte_libretro.so"])
        self.assertTrue(any("No space" in w for w in r["warnings"]))
        e = [x for x in self.rman()["entries"] if x["realpath"] == self.a][0]
        self.assertEqual((sha(self.a), e["our_sha256"], e["state"]), (v1, v1, "replaced"))

    def test_crash_during_upgrade_is_settled(self):
        self.run_cmd("replace")
        v1 = sha(self.a)
        m = self.rman()
        e = [x for x in m["entries"] if x["realpath"] == self.a][0]
        e.update({"prev_our_sha256": v1, "prev_ours_src": e["ours_src"], "our_sha256": "f" * 64, "state": "upgrading"})
        with open(os.path.join(self.app, "conf", "core-replace.json"), "w") as f:
            json.dump(m, f)
        rc, r = self.run_cmd("replaced")
        rc, r = self.run_cmd("restore-originals", "--path", self.a)
        self.assertEqual(rc, 0, r)
        self.assertEqual(open(self.a, "rb").read(), self.da)

    def test_stale_prefixed_copy_is_refreshed_and_a_current_one_left_alone(self):
        d = os.path.join(self.mmc, "RetroArch/cores")
        old = os.path.join(d, "gpsp_pixeltether_libretro.so")
        self.stock(old, tag=b"Start Link Connection old-build")       # an older build of ours (valid ELF header)
        cur = os.path.join(d, "gambatte_pixeltether_libretro.so")
        with open(os.path.join(self.pkg, "gambatte_pixeltether_libretro.so"), "rb") as f, open(cur, "wb") as g:
            g.write(f.read())
        os.remove(self.a)
        os.remove(self.b)
        rc, r = self.run_cmd("replace", "--authorize", old)
        self.assertEqual(rc, 0, r)
        self.assertEqual([x["path"] for x in r["updated"]], [os.path.realpath(old)])
        self.assertEqual(sha(old), sha(os.path.join(self.pkg, "gpsp_pixeltether_libretro.so")))
        self.assertEqual(self.backups(), {})                               # ours: nothing backed up
        rc, r = self.run_cmd("replace")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["updated"], [])
