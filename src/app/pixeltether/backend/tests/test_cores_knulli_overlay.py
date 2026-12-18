"""Knulli/Batocera boot_overlay strategy. FAKE TREES + a fake mount executor only: no real mount is ever issued."""
import io
import json
import os
import subprocess
import unittest
from unittest import mock

from cores_testlib import FwBase, devfn, mountinfo  # noqa: I001  (sets sys.path)
import cores  # noqa: E402

SRC = "userdata/system/pixeltether/cores"
CUSTOM = "/userdata/system/custom.sh"
CFG = "/userdata/system/batocera.conf"
ESDIR = "/userdata/system/configs/emulationstation"


class FakeMounts:
    """A mount table plus a mount executor that edits it (stands in for /proc/self/mountinfo and mount(8))."""

    def __init__(self, root, extra=()):
        self.root = root
        self.entries = [(1, "/", "/dev/root")] + list(extra)
        self.calls = []
        self.fail = False
        self.nid = 50

    def table(self):
        return mountinfo(self.entries)

    def exec(self, argv):
        self.calls.append(list(argv))
        if self.fail:
            raise cores.CoreError("msg.cores_active_after_reboot", "fake mount failure")
        self.nid += 1
        if argv[0] == "umount":
            tgt = os.path.realpath(argv[1])
            self.entries = [e for e in self.entries if not (e[1] == tgt and e[0] >= 50)]
        elif argv[1:3] == ["-t", "tmpfs"]:
            self.entries.append((self.nid, os.path.realpath(argv[-1]), "tmpfs", "rw", "tmpfs"))
        else:
            self.entries.append((self.nid, os.path.realpath(argv[-1]), "overlay", "rw", "overlay",
                                 "rw," + argv[5]))

    def patch(self):
        return [mock.patch.object(cores, "_read_mountinfo", side_effect=lambda: self.table()),
                mock.patch.object(cores, "_st_dev", lambda p: devfn(self.entries)(p)),
                mock.patch.object(cores, "_ovl_exec", self.exec)]

    def verbs(self):
        return [(c[0], os.path.basename(c[-1])) for c in self.calls]


class KnulliBase(FwBase):
    kind = "knulli"
    extra = ()

    def setUp(self):
        FwBase.setUp(self)
        self.m = FakeMounts(self.root, self.extra)
        for p in self.m.patch():
            p.start()
            self.addCleanup(p.stop)

    def custom(self):
        return self.read(CUSTOM).decode()

    def listing(self, rel):
        return sorted(os.listdir(os.path.join(self.root, rel)))

    def es(self, system):
        return self.read("%s/es_systems_pixeltether_%s.cfg" % (ESDIR, system)).decode()


class InstallFlow(KnulliBase):
    def test_install_copy_hook_mount_register(self):
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        want = ["gambatte_pixeltether_libretro.info", "gambatte_pixeltether_libretro.so",
                "gpsp_pixeltether_libretro.info", "gpsp_pixeltether_libretro.so"]
        self.assertEqual(self.listing(SRC), want)
        for fn in want:
            self.assertEqual(os.stat(os.path.join(self.root, SRC, fn)).st_mode & 0o777, 0o644)
        self.assertEqual(os.stat(os.path.join(self.root, SRC)).st_mode & 0o777, 0o755)
        self.assertEqual(self.listing("usr/lib/libretro"), [])             # the image dirs are never written
        self.assertEqual(self.listing("usr/share/libretro/info"), [])
        # boot hook created with a shebang, executable
        txt = self.custom()
        self.assertTrue(txt.startswith("#!/bin/bash\n"))
        self.assertEqual(os.stat(os.path.join(self.root, CUSTOM.lstrip("/"))).st_mode & 0o777, 0o755)
        self.assertEqual((txt.count(cores.OVL_BEGIN), txt.count(cores.OVL_END)), (1, 1))
        self.assertIn("mount -t overlay overlay", txt)
        self.assertIn("/usr/lib/libretro", txt)
        self.assertIn("/usr/share/libretro/info", txt)
        self.assertIn("mount -t tmpfs", txt)                                # upper/work never on /userdata
        self.assertNotIn("remount", txt)
        self.assertEqual(subprocess.run(["bash", "-n", os.path.join(self.root, CUSTOM.lstrip("/"))]).returncode, 0)
        # immediate activation: tmpfs, then one overlay per directory, with tmpfs upper/work
        self.assertTrue(r["overlay_active"])
        up = os.path.join(self.root, "run/pixeltether-ovl/upper")
        self.assertEqual(sorted(os.listdir(os.path.join(up, "lib"))),
                         ["gambatte_pixeltether_libretro.so", "gpsp_pixeltether_libretro.so"])
        self.assertEqual(sorted(os.listdir(os.path.join(up, "info"))),
                         ["gambatte_pixeltether_libretro.info", "gpsp_pixeltether_libretro.info"])
        self.assertEqual(len([c for c in self.m.calls if c[:3] == ["mount", "-t", "overlay"]]), 2)
        p = r["install_plan"]
        self.assertEqual((p["strategy"], p["persistent"], p["needs_frontend_restart"], p["can_install"]),
                         ("boot_overlay", True, True, True))
        self.assertTrue(p["boot_hook_present"])
        self.assertTrue(r["needs_frontend_restart"])
        self.assertEqual(sorted(r["registered"]), ["gb", "gba", "gbc"])
        self.assertIn("<core>gpsp_pixeltether</core>", self.es("gba"))
        self.assertIn('<emulator name="libretro">', self.es("gba"))        # Batocera/Knulli emulator name

    def test_idempotent_and_hook_unchanged(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        first = self.custom()
        rc, r = self.run_cmd("install")
        self.assertEqual((rc, r["installed"], r["registered"]), (0, [], []), r)
        self.assertEqual(self.custom(), first)
        self.assertEqual(self.custom().count(cores.OVL_BEGIN), 1)

    def test_existing_custom_sh_preserved_and_backed_up(self):
        mine = "#!/bin/bash\n# mine\necho hi\nexit 3\n"
        self.write(CUSTOM, mine)
        os.chmod(os.path.join(self.root, CUSTOM.lstrip("/")), 0o700)
        self.assertEqual(self.run_cmd("install")[0], 0)
        txt = self.custom()
        self.assertTrue(txt.startswith("#!/bin/bash\n" + cores.OVL_BEGIN))     # first, so `exit 3` cannot skip it
        self.assertTrue(txt.endswith("# mine\necho hi\nexit 3\n"))
        self.assertEqual(os.stat(os.path.join(self.root, CUSTOM.lstrip("/"))).st_mode & 0o777, 0o700)
        rec = self.manifest()["registrations"]["boot_overlay"]["changes"][0]
        self.assertTrue(os.path.isfile(os.path.join(self.conf("backups"), rec["backup"])))
        with open(os.path.join(self.conf("backups"), rec["backup"])) as f:
            self.assertEqual(f.read(), mine)
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        self.assertEqual(self.custom(), mine)                                  # byte-identical

    def test_custom_sh_without_shebang_roundtrip(self):
        mine = "echo hi\n"
        self.write(CUSTOM, mine)
        self.run_cmd("install")
        self.assertTrue(self.custom().startswith(cores.OVL_BEGIN))
        self.run_cmd("uninstall")
        self.assertEqual(self.custom(), mine)

    def test_uninstall_removes_everything_and_unmounts_only_ours(self):
        before = self.tree_snapshot("/run/pixeltether-ovl")
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.m.calls.clear()
        rc, r = self.run_cmd("uninstall")
        self.assertEqual(rc, 0, r)
        self.assertTrue(r["overlay_unmounted"])
        self.assertEqual([c[0] for c in self.m.calls], ["umount", "umount", "umount"])   # info, lib, then the tmpfs
        self.assertFalse(os.path.exists(os.path.join(self.root, CUSTOM.lstrip("/"))))    # we created it: gone
        self.assertFalse(os.path.exists(os.path.join(self.root, SRC)))
        self.assertEqual(self.manifest()["registrations"], {})
        self.assertEqual(self.tree_snapshot("/run/pixeltether-ovl"), before)
        self.assertEqual([e for e in self.m.entries if e[0] >= 50], [])

    def test_foreign_overlay_is_never_unmounted(self):
        info = os.path.join(self.root, "usr/share/libretro/info")
        self.m.entries.append((20, os.path.realpath(info), "overlay", "rw", "overlay",
                               "rw,lowerdir=/x,upperdir=/somewhere/else,workdir=/w"))
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["overlay_active"])                               # refused to stack on a foreign overlay
        self.assertIn("msg.cores_active_after_reboot", r["warnings"])
        self.m.calls.clear()
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        self.assertNotIn(os.path.realpath(info), [c[-1] for c in self.m.calls if c[0] == "umount"])
        self.assertIn(20, [e[0] for e in self.m.entries])

    def test_mount_failure_keeps_boot_hook_and_reports_after_reboot(self):
        self.m.fail = True
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["overlay_active"])
        self.assertTrue(r["active_after_reboot"])
        self.assertIn("msg.cores_active_after_reboot", r["warnings"])
        self.assertIn(cores.OVL_BEGIN, self.custom())
        self.assertEqual(len(self.listing(SRC)), 4)

    def test_user_edit_inside_markers_blocks_removal(self):
        self.run_cmd("install")
        self.write(CUSTOM, self.custom().replace("pt_src=", "pt_src=/evil #"))
        rc, r = self.run_cmd("uninstall")
        self.assertEqual((rc, r["error"]), (1, "msg.default_modified"))
        self.assertEqual(len(self.listing(SRC)), 4)                         # nothing removed after the refusal
        self.assertTrue(self.manifest()["registrations"]["boot_overlay"])

    def test_edit_outside_markers_survives_uninstall(self):
        self.run_cmd("install")
        self.write(CUSTOM, self.custom() + "echo later\n")
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        self.assertEqual(self.custom().strip().splitlines()[-1], "echo later")
        self.assertNotIn(cores.OVL_BEGIN, self.custom())

    def test_a_stale_copy_in_the_mounted_overlay_is_refreshed_even_when_unmount_fails(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        up = os.path.join(self.root, "run/pixeltether-ovl/upper/lib")
        stale = os.path.join(up, "gpsp_pixeltether_libretro.so")
        with open(stale, "wb") as f:
            f.write(b"older PixelTether build")
        want = self.read(SRC + "/gpsp_pixeltether_libretro.so")
        real_exec = self.m.exec

        def busy(argv):                                   # RetroArch holds the core open: umount fails
            if argv[0] == "umount":
                raise cores.CoreError("msg.cores_active_after_reboot", "target is busy")
            return real_exec(argv)
        # the merged mount of the fake tree is a plain dir: writing "through" it lands in the upper dir
        with mock.patch.object(cores, "_ovl_exec", busy), \
                mock.patch.object(cores, "_ovl_write_dir", lambda root, n, t: os.path.join(root, "run/pixeltether-ovl/upper", n)):
            rc, r = self.run_cmd("install")
            res = cores.ovl_apply("up", self.root)
        self.assertEqual(rc, 0, r)
        self.assertEqual(open(stale, "rb").read(), want)
        self.assertEqual(res["refreshed"], [])                        # already current: nothing rewritten
        self.assertEqual(sorted(os.listdir(up)), ["gambatte_pixeltether_libretro.so", "gpsp_pixeltether_libretro.so"])

    def test_uninstall_one_core_keeps_hook_and_refreshes_overlay(self):
        self.run_cmd("install")
        rc, r = self.run_cmd("uninstall", "gpsp")
        self.assertEqual(rc, 0, r)
        self.assertIn(cores.OVL_BEGIN, self.custom())                       # gambatte still needs it
        self.assertEqual(sorted(r["unregistered"]), ["gba"])
        self.assertEqual(len(self.listing(SRC)), 2)
        up = os.path.join(self.root, "run/pixeltether-ovl/upper/lib")
        self.assertEqual(sorted(os.listdir(up)), ["gambatte_pixeltether_libretro.so"])

    def test_select_default_and_restore(self):
        self.run_cmd("install")
        before = self.read(CFG)
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)
        t = self.read(CFG).decode()
        self.assertIn("gba.emulator=libretro\n", t)                           # Batocera/Knulli (configgen) name
        self.assertIn("gba.core=gpsp_pixeltether\n", t)
        self.assertIn("gbc.core=gambatte_pixeltether\n", t)
        self.assertTrue(all(d["verified_config"] for d in r["defaults"]), r)
        self.assertEqual(self.run_cmd("restore")[0], 0)
        self.assertEqual(self.read(CFG), before)

    def test_read_only_userdata_refused_nothing_written(self):
        ud = os.path.realpath(os.path.join(self.root, "userdata"))
        real = cores._statvfs_ro
        before = self.tree_snapshot()
        with mock.patch.object(cores, "_statvfs_ro", lambda p: os.path.realpath(p).startswith(ud) or real(p)):
            rc, r = self.run_cmd("install")
        self.assertEqual(rc, 1)
        self.assertEqual(r["error"], "msg.core_dir_not_found")
        self.assertEqual(self.tree_snapshot(), before)
        self.assertEqual(self.m.calls, [])

    def test_info_before_install(self):
        rc, r = self.run_cmd("info")
        p = r["install_plan"]
        self.assertEqual((p["strategy"], p["can_install"], p["persistent"], p["overlay_active"],
                          p["boot_hook_present"]), ("boot_overlay", True, True, False, False))
        self.assertEqual(p["target_dir"], "/userdata/system/pixeltether/cores")
        self.assertEqual(r["core_info_dir"], "/usr/share/libretro/info")


class ExfatUserdata(KnulliBase):
    def setUp(self):
        self.extra = ()
        FwBase.setUp(self)
        self.m = FakeMounts(self.root, [(7, self.t, "/dev/mmcblk0p3", "rw", "exfat")])
        for p in self.m.patch():
            p.start()
            self.addCleanup(p.stop)

    def test_upper_and_work_are_on_tmpfs_not_on_exfat(self):
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertTrue(r["overlay_active"])
        run = os.path.realpath(os.path.join(self.root, "run/pixeltether-ovl"))
        self.assertTrue(any(e[1] == run and e[4] == "tmpfs" for e in self.m.entries))
        for e in self.m.entries:
            if len(e) > 5 and e[4] == "overlay":
                self.assertIn("upperdir=%s/upper/" % run, e[5])
                self.assertIn("workdir=%s/work/" % run, e[5])
                self.assertNotIn(os.path.join(self.root, "userdata"), e[5].split("upperdir=")[1])
        self.assertEqual(self.m.calls[0][:5], ["mount", "-t", "tmpfs", "-o", cores.OVL_TMPFS_OPTS])   # tmpfs first


class ClosedOps(unittest.TestCase):
    def test_exec_refuses_everything_but_the_fixed_shapes(self):
        with mock.patch.object(cores.subprocess, "run", side_effect=AssertionError("ran")):
            for bad in (["mount", "-o", "remount,rw", "/"], ["mount", "--bind", "/", "/mnt"], ["umount", "/"],
                        ["umount", "/etc"], ["mount", "-t", "tmpfs", "tmpfs", "/mnt"],
                        ["mount", "-t", "overlay", "overlay", "-o", "lowerdir=/etc,upperdir=/tmp/u,workdir=/tmp/w", "/etc"],
                        ["mount", "-t", "overlay", "overlay", "-o", cores._ovl_opts("lib", "/usr/lib/libretro"),
                         "/usr/lib"], ["sh", "-c", "mount -o remount,rw /"]):
                with self.assertRaises(cores.CoreError, msg=bad):
                    cores._ovl_exec(bad)

    def test_exec_accepts_the_fixed_shapes(self):
        ok = mock.Mock(returncode=0, stderr="")
        with mock.patch.object(cores.subprocess, "run", return_value=ok) as run:
            cores._ovl_exec(["mount", "-t", "tmpfs", "-o", cores.OVL_TMPFS_OPTS, "tmpfs", cores.OVL_RUN])
            cores._ovl_exec(["mount", "-t", "overlay", "overlay", "-o", cores._ovl_opts("info", "/usr/share/libretro/info"),
                             "/usr/share/libretro/info"])
            cores._ovl_exec(["umount", "/usr/lib/libretro"])
            cores._ovl_exec(["umount", cores.OVL_RUN])
        self.assertEqual(run.call_count, 4)
        for c in run.call_args_list:
            self.assertFalse(any("remount" in a for a in c[0][0]))

    def test_priv_entry_takes_no_paths(self):
        for bad in (["ovl"], ["ovl", "sideways"], ["ovl", "up", "/etc"], ["ovl", "up", "--root", "/"]):
            out = io.StringIO()
            self.assertEqual(cores._priv_main(bad, out), 1, bad)
            self.assertFalse(json.loads(out.getvalue())["ok"])

    def test_priv_entry_runs_up_and_down_on_the_fixed_paths(self):
        import tempfile
        import build
        with tempfile.TemporaryDirectory() as t:
            root = os.path.realpath(t)
            build.make("knulli", root)
            os.makedirs(os.path.join(root, SRC))
            with open(os.path.join(root, SRC, "gpsp_pixeltether_libretro.so"), "wb") as f:
                f.write(b"x")
            fm = FakeMounts(root)
            with mock.patch.object(cores, "_priv_root", return_value=root), \
                    mock.patch.object(cores, "_read_mountinfo", side_effect=fm.table), \
                    mock.patch.object(cores, "_ovl_exec", fm.exec):
                out = io.StringIO()
                self.assertEqual(cores._priv_main(["ovl", "up"], out), 0)
                self.assertEqual(json.loads(out.getvalue())["result"]["mounted"], ["lib", "info"])
                out = io.StringIO()
                self.assertEqual(cores._priv_main(["ovl", "down"], out), 0)
                self.assertEqual(json.loads(out.getvalue())["result"]["unmounted"], ["info", "lib"])

    def test_not_root_goes_through_the_broker(self):
        class C:
            root = "/"
        with mock.patch.object(cores, "_is_root", return_value=False), \
                mock.patch.object(cores, "_priv_argv", return_value=None):
            with self.assertRaises(cores.CoreError) as e:
                cores._ovl_request(C(), "up")
            self.assertEqual(e.exception.key, "msg.no_root")
        seen = []

        def argv(a):
            seen.append(a)
            return ["printf", '{"ok": true, "result": {"mounted": []}}\\n']
        with mock.patch.object(cores, "_is_root", return_value=False), mock.patch.object(cores, "_priv_argv", argv):
            self.assertEqual(cores._ovl_request(C(), "down"), {"mounted": []})
        self.assertEqual(seen, [["_priv", "ovl", "down"]])


class NoRemountKnulli(KnulliBase):
    def test_full_flow_never_issues_remount(self):
        for argv in (["install"], ["set-default"], ["restore"], ["update"], ["uninstall"]):
            self.run_cmd(*argv)
        self.assertTrue(self.m.calls)
        for c in self.m.calls:
            self.assertFalse(any("remount" in a for a in c), c)
            self.assertIn(c[0], ("mount", "umount"))
            if c[0] == "mount":
                self.assertIn(c[2], ("tmpfs", "overlay"))                  # only NEW mounts: tmpfs or overlay


if __name__ == "__main__":
    unittest.main()
