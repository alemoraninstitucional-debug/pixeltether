"""cores install/uninstall/default tests. FAKE TREES ONLY - no device results."""
import errno
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, B)
sys.path.insert(0, os.path.join(B, "fakes_fw"))
import build  # noqa: E402
import cores  # noqa: E402
import firmware  # noqa: E402


class Base(unittest.TestCase):
    kind = "muos"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "fw")
        self.app = os.path.join(self.tmp.name, "app")
        os.makedirs(self.root)
        os.makedirs(self.app)
        build.make(self.kind, self.root, 'menu_pause_libretro = "true"\n')
        build.make_package(self.app)
        self.env = mock.patch.dict(os.environ, {"PIXELTETHER_CONF_DIR": os.path.join(self.app, "conf")})
        self.env.start()
        self.addCleanup(self.env.stop)

    auto_default = False

    def run_cmd(self, *argv):
        argv = list(argv)
        if argv and argv[0] in ("install", "update") and not self.auto_default and "--no-default" not in argv:
            argv.append("--no-default")
        out = io.StringIO()
        rc = cores.main(list(argv), root=self.root, app_dir=self.app, arch="aarch64", out=out)
        return rc, json.loads(out.getvalue())

    def cdir(self):
        return os.path.join(self.root, "opt/muos/share/core")

    def idir(self):
        return os.path.join(self.root, "opt/muos/share/info/core_info")

    def listing(self, d):
        return sorted(os.listdir(d))


class InstallTests(Base):
    def test_install_and_manifest(self):
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(rc, 0, r)
        self.assertEqual(self.listing(self.cdir()), ["gpsp_pixeltether_libretro.so"])
        self.assertEqual(self.listing(self.idir()), ["gpsp_pixeltether_libretro.info"])
        man = json.load(open(os.path.join(self.app, "conf/cores/manifest.json")))
        self.assertEqual(len(man["entries"]), 2)
        rc, r = self.run_cmd("list")
        self.assertTrue(r["cores"][1]["installed"])
        self.assertEqual(r["warnings"], [])

    def test_list_warns_menu_pause_off(self):
        cfg = os.path.join(self.root, "opt/muos/share/info/config/retroarch.cfg")
        with open(cfg, "w") as f:
            f.write('menu_pause_libretro = "false"\n')
        rc, r = self.run_cmd("list")
        self.assertIn("msg.menu_pause_off", r["warnings"])
        self.assertFalse(r["menu_pause_libretro"]["value"])
        with open(cfg) as f:   # never modified
            self.assertEqual(f.read(), 'menu_pause_libretro = "false"\n')

    def assert_clean(self, key):
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(rc, 1, r)
        self.assertEqual(r["error"], key, r)
        self.assertEqual(self.listing(self.cdir()), [])
        self.assertEqual(self.listing(self.idir()), [])
        self.assertFalse(os.path.exists(os.path.join(self.app, "conf/cores/manifest.json")))

    def test_enospc_during_copy(self):
        with mock.patch.object(cores, "_copy_file", side_effect=OSError(errno.ENOSPC, "full")):
            self.assert_clean("msg.no_space")

    def test_permission_error(self):
        with mock.patch.object(cores, "_copy_file", side_effect=PermissionError(errno.EACCES, "no")):
            self.assert_clean("msg.permission_denied")

    def test_hash_mismatch_rolls_back_second_file(self):
        real = cores._copy_file
        calls = []

        def bad(src, dst):
            calls.append(dst)
            real(src, dst)
            if len(calls) == 2:      # corrupt the .info after the .so staged fine
                with open(dst, "ab") as f:
                    f.write(b"x")
        with mock.patch.object(cores, "_copy_file", bad):
            self.assert_clean("msg.core_hash_mismatch")

    def test_failure_after_first_rename_restores_old_version(self):
        self.assertEqual(self.run_cmd("install", "gpsp")[0], 0)
        so = os.path.join(self.cdir(), "gpsp_pixeltether_libretro.so")
        before = open(so, "rb").read()
        with open(os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so"), "ab") as f:
            f.write(b"NEWVERSION")
        with mock.patch.object(cores, "_save_json", side_effect=OSError(errno.EIO, "io")):
            rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(rc, 1)
        self.assertEqual(open(so, "rb").read(), before)
        self.assertEqual(self.listing(self.cdir()), ["gpsp_pixeltether_libretro.so"])

    def test_wrong_partition_refused(self):
        cd = os.path.realpath(self.cdir())

        def dev(p):
            return 2 if os.path.realpath(p).startswith(cd) else 1
        with mock.patch.object(cores, "_st_dev", dev):
            rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(list(r), ["needs_authorization"])          # another filesystem: only with the user's yes
        self.assertEqual(self.listing(self.cdir()), [])

    def test_symlink_dir_escape_refused(self):
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        os.rmdir(self.cdir())
        os.symlink(outside, self.cdir())
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(r["error"], "msg.core_dir_escape")
        self.assertEqual(os.listdir(outside), [])

    def test_symlink_target_file_refused(self):
        outside = os.path.join(self.tmp.name, "victim")
        open(outside, "w").write("v")
        os.symlink(outside, os.path.join(self.cdir(), "gpsp_pixeltether_libretro.so"))
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(r["error"], "msg.core_dir_escape")
        self.assertEqual(open(outside).read(), "v")

    def test_foreign_file_not_overwritten(self):
        p = os.path.join(self.cdir(), "gpsp_pixeltether_libretro.so")
        open(p, "w").write("other")
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(r["error"], "msg.core_exists_foreign")
        self.assertEqual(open(p).read(), "other")

    def test_retroarch_low_latency_overrides_for_our_cores_only(self):
        cfgdir = os.path.join(self.root, "opt/muos/share/info/config/config")
        mine = os.path.join(cfgdir, "keep", "keep.cfg")
        os.makedirs(os.path.dirname(mine))
        open(mine, "w").write('audio_latency = "32"\n')
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(rc, 0, r)
        self.assertTrue(r["ra_overrides"], r)
        f = os.path.join(self.root, r["ra_overrides"][0])
        txt = open(f).read()
        self.assertIn('audio_latency = "64"', txt)
        self.assertIn('video_threaded = "false"', txt)
        self.assertNotIn("run_ahead", txt)
        self.assertEqual(open(mine).read(), 'audio_latency = "32"\n', "other overrides untouched")
        rc, r2 = self.run_cmd("install", "gpsp")
        self.assertEqual(r2["ra_overrides"], [], "idempotent")
        rc, r3 = self.run_cmd("uninstall", "gpsp")
        self.assertEqual(rc, 0, r3)
        self.assertFalse(os.path.exists(f), "created by us: removed on uninstall")

    def test_existing_override_keeps_user_values(self):
        rc, r = self.run_cmd("install", "gpsp")
        f = os.path.join(self.root, r["ra_overrides"][0])
        self.run_cmd("uninstall", "gpsp")
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "w").write('audio_latency = "96"\nvideo_smooth = "true"\n')
        rc, r = self.run_cmd("install", "gpsp")
        txt = open(f).read()
        self.assertIn('audio_latency = "96"', txt)
        self.assertNotIn('audio_latency = "64"', txt)
        self.assertIn('video_threaded = "false"', txt)
        self.run_cmd("uninstall", "gpsp")
        self.assertEqual(open(f).read(), 'audio_latency = "96"\nvideo_smooth = "true"\n', "restored byte-identical")

    def test_older_pixeltether_build_is_updated_not_foreign(self):
        # field log: cores install refused /home/ark/.config/retroarch/cores/gambatte_pixeltether_libretro.so,
        # an older PixelTether build the manifest did not know
        os.makedirs(self.cdir(), exist_ok=True)
        p = os.path.join(self.cdir(), "gpsp_pixeltether_libretro.so")
        with open(p, "wb") as f:
            f.write(b"\x7fELF" + b"\0" * 60 + b"old build: PixelTether link: ...")
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(rc, 0, r)
        with open(os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so"), "rb") as f:
            want = f.read()
        self.assertEqual(open(p, "rb").read(), want, "replaced by the packaged build")
        self.assertEqual(r["updated"], ["gpsp"], "Install and update: an old build is reported as updated")
        self.assertEqual(r["installed"], [])
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(rc, 0, r)
        self.assertEqual((r["installed"], r["updated"], r["unchanged"]), ([], [], ["gpsp"]))
        rc, r = self.run_cmd("uninstall", "gpsp")
        self.assertEqual(rc, 0, r)
        self.assertFalse(os.path.exists(p), "recorded in the manifest: uninstall removes it")

    def test_marker_alone_is_not_enough_for_a_core(self):
        os.makedirs(self.cdir(), exist_ok=True)
        p = os.path.join(self.cdir(), "gpsp_pixeltether_libretro.so")
        open(p, "wb").write(b"not an ELF but says PixelTether")
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(r["error"], "msg.core_exists_foreign")
        self.assertEqual(open(p, "rb").read(), b"not an ELF but says PixelTether")

    def test_low_space_refused(self):
        with mock.patch.object(cores, "_free_bytes", return_value=10):
            rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(r["error"], "msg.no_space")

    def test_unknown_core_and_missing_package_file(self):
        self.assertEqual(self.run_cmd("install", "nope")[1]["error"], "msg.core_unknown")
        os.unlink(os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so"))
        self.assertEqual(self.run_cmd("install", "gpsp")[1]["error"], "msg.core_missing_in_package")


class UninstallTests(Base):
    def test_uninstall_removes_only_manifest_files(self):
        self.run_cmd("install", "gpsp")
        other = os.path.join(self.cdir(), "mgba_libretro.so")
        open(other, "w").write("m")
        rc, r = self.run_cmd("uninstall", "gpsp")
        self.assertEqual(rc, 0, r)
        self.assertEqual(self.listing(self.cdir()), ["mgba_libretro.so"])
        self.assertEqual(len(r["removed"]), 2)

    def test_modified_file_kept(self):
        self.run_cmd("install", "gpsp")
        so = os.path.join(self.cdir(), "gpsp_pixeltether_libretro.so")
        open(so, "ab").write(b"user-edit")
        rc, r = self.run_cmd("uninstall", "gpsp")
        self.assertEqual(r["kept_modified"], ["/opt/muos/share/core/gpsp_pixeltether_libretro.so"])
        self.assertTrue(os.path.exists(so))
        self.assertFalse(os.path.exists(os.path.join(self.idir(), "gpsp_pixeltether_libretro.info")))


class MuosDefaultTests(Base):
    def ov(self, s="Some ROM Folder"):
        return os.path.join(self.root, "opt/muos/share/info/override", s + ".sh")

    def test_roundtrip_no_previous(self):
        self.run_cmd("install", "gpsp")
        rc, r = self.run_cmd("set-default", "Some ROM Folder", "gpsp")
        self.assertEqual(rc, 0, r)
        txt = open(self.ov()).read()
        self.assertIn('-L "$MUOS_SHARE_DIR/core/gpsp_pixeltether_libretro.so"', txt)
        self.assertNotIn("core/$CORE", txt)
        self.assertEqual(self.run_cmd("uninstall", "gpsp")[1]["error"], "msg.restore_default_first")
        rc, r = self.run_cmd("restore-default", "Some ROM Folder")
        self.assertEqual(rc, 0, r)
        self.assertFalse(os.path.exists(self.ov()))
        self.assertEqual(self.run_cmd("uninstall", "gpsp")[0], 0)

    def test_roundtrip_with_previous(self):
        self.run_cmd("install", "gambatte")
        os.makedirs(os.path.dirname(self.ov()), exist_ok=True)
        open(self.ov(), "w").write("#!/bin/sh\necho mine\n")
        os.chmod(self.ov(), 0o755)
        self.assertEqual(self.run_cmd("set-default", "Some ROM Folder", "gambatte")[0], 0)
        self.assertNotEqual(open(self.ov()).read(), "#!/bin/sh\necho mine\n")
        self.assertEqual(self.run_cmd("restore-default", "Some ROM Folder")[0], 0)
        self.assertEqual(open(self.ov()).read(), "#!/bin/sh\necho mine\n")
        self.assertEqual(os.stat(self.ov()).st_mode & 0o777, 0o755)

    def test_requires_installed_and_valid_name(self):
        self.assertEqual(self.run_cmd("set-default", "x", "gpsp")[1]["error"], "msg.core_not_installed")
        self.run_cmd("install", "gpsp")
        self.assertEqual(self.run_cmd("set-default", "../x", "gpsp")[1]["error"], "msg.invalid_system")

    def test_restore_refuses_if_user_modified(self):
        self.run_cmd("install", "gpsp")
        self.run_cmd("set-default", "Dir", "gpsp")
        open(self.ov("Dir"), "a").write("# edited\n")
        self.assertEqual(self.run_cmd("restore-default", "Dir")[1]["error"], "msg.default_modified")

    def test_launcher_layout_change_refused(self):
        self.run_cmd("install", "gpsp")
        p = os.path.join(self.root, "opt/muos/script/launch/lr-general.sh")
        open(p, "w").write("#!/bin/sh\n")
        self.assertEqual(self.run_cmd("set-default", "Dir", "gpsp")[1]["error"], "msg.auto_default_unsupported")


class ArkDefaultTests(MuosDefaultTests):
    kind = "arkos"

    def cdir(self):
        return os.path.join(self.root, "home/ark/.config/retroarch/cores")

    def idir(self):
        return self.cdir()

    def test_install_and_list(self):
        self.assertEqual(self.run_cmd("install", "gpsp")[0], 0)
        self.assertEqual(self.listing(self.cdir()),
                         ["gpsp_pixeltether_libretro.info", "gpsp_pixeltether_libretro.so"])

    def test_playlist_roundtrip(self):
        pl = os.path.join(self.root, "home/ark/.config/retroarch/playlists/Nintendo - Game Boy Advance.lpl")
        orig = open(pl).read()
        self.run_cmd("install", "gpsp")
        rc, r = self.run_cmd("set-default", "gba", "gpsp")
        self.assertEqual(rc, 0, r)
        d = json.load(open(pl))
        self.assertTrue(d["default_core_path"].endswith("gpsp_pixeltether_libretro.so"))
        self.assertEqual(self.run_cmd("restore-default", "gba")[0], 0)
        self.assertEqual(open(pl).read(), orig)

    def test_playlist_system_mismatch(self):
        self.run_cmd("install", "gpsp")
        self.assertEqual(self.run_cmd("set-default", "gb", "gpsp")[1]["error"], "msg.core_system_mismatch")

    # inherited muOS-specific tests do not apply here
    test_roundtrip_no_previous = test_roundtrip_with_previous = None
    test_requires_installed_and_valid_name = test_restore_refuses_if_user_modified = None
    test_launcher_layout_change_refused = None


class UnsupportedTests(unittest.TestCase):
    def run_main(self, root, app, argv):
        out = io.StringIO()
        rc = cores.main(argv, root=root, app_dir=app, arch="aarch64", out=out)
        return rc, json.loads(out.getvalue())

    def test_unknown_unsupported(self):
        for kind in ("unknown",):
            with self.subTest(kind), tempfile.TemporaryDirectory() as t:
                root, app = os.path.join(t, "r"), os.path.join(t, "a")
                os.makedirs(root)
                os.makedirs(app)
                build.make(kind, root)
                build.make_package(app)
                want = {"install": "msg.firmware_unsupported",
                        # nothing installed, so the default step stops before touching any config
                        "set-default": "msg.auto_default_unsupported" if kind == "unknown" else "msg.core_not_installed"}
                before = {}
                for b, _, fs in os.walk(root):
                    for fn in fs:
                        with open(os.path.join(b, fn), "rb") as f:
                            before[os.path.join(b, fn)] = f.read()
                with mock.patch.dict(os.environ, {"PIXELTETHER_CONF_DIR": os.path.join(app, "conf")}):
                    for argv in (["install", "gpsp"], ["set-default", "gba", "gpsp"]):
                        rc, r = self.run_main(root, app, argv)
                        self.assertEqual(rc, 1)
                        self.assertEqual(r["error"], want[argv[0]])
                after = {}
                for b, _, fs in os.walk(root):
                    for fn in fs:
                        with open(os.path.join(b, fn), "rb") as f:
                            after[os.path.join(b, fn)] = f.read()
                self.assertEqual(before, after)                 # not one byte written into the firmware tree

    def test_overlay_without_any_writable_dir_unsupported(self):
        for kind in ("rocknix", "unofficialos", "amberelec"):
            with self.subTest(kind), tempfile.TemporaryDirectory() as t:
                root, app = os.path.join(t, "r"), os.path.join(t, "a")
                os.makedirs(root)
                os.makedirs(app)
                build.make(kind, root)
                build.make_package(app)
                os.rmdir(os.path.join(root, "storage/cores"))   # no overlay mount and no persistent dir
                with mock.patch.dict(os.environ, {"PIXELTETHER_CONF_DIR": os.path.join(app, "conf")}):
                    rc, r = self.run_main(root, app, ["install", "gpsp"])
                self.assertEqual((rc, r["error"]), (1, "msg.cores_readonly_needs_overlay"))


if __name__ == "__main__":
    unittest.main()
