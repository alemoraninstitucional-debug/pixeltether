"""protection.py tests (check/apply/restore). FAKE TREES ONLY - no device results."""
import hashlib
import io
import json
import os
import unittest
from unittest import mock

from cores_testlib import FwBase  # noqa: I001  (sets sys.path)
import cores  # noqa: E402
import protection  # noqa: E402

CFG = ('menu_pause_libretro = "true"\nrewind_enable = "true"\nrun_ahead_enabled = "true"\n'
       'savestate_auto_save = "false"\nfastforward_ratio = "3.000000"\n')
CFGP = "/opt/muos/share/info/config/retroarch.cfg"
OVD = "/opt/muos/share/info/config/config"


class ProtBase(FwBase):
    cfg = CFG

    def ctx(self):
        return cores.Ctx(self.root, self.app)

    def ov(self, lib):
        return "%s/%s/%s.cfg" % (OVD, lib, lib)

    def exists(self, rel):
        return os.path.exists(os.path.join(self.root, rel.lstrip("/")))

    def sha_tree(self):
        out = {}
        for base, _, files in os.walk(self.root):
            for fn in files:
                p = os.path.join(base, fn)
                out[p] = hashlib.sha256(open(p, "rb").read()).hexdigest()
        return out


class CheckTests(ProtBase):
    def test_reports_incompatible_and_info(self):
        c = protection.check(self.ctx())
        self.assertEqual({i["key"]: i["value"] for i in c["incompatible"]},
                         {"rewind_enable": "true", "run_ahead_enabled": "true"})
        self.assertEqual(sorted(c["can_suspend"]), ["rewind_enable", "run_ahead_enabled"])
        self.assertEqual(c["cannot"], [])
        self.assertEqual(c["info"]["fastforward_ratio"], "3.000000")
        self.assertEqual(c["retroarch_cfg"], CFGP)

    def test_all_keys_detected(self):
        self.write(CFGP, "".join('%s = "true"\n' % k for k in protection.SUSPEND_KEYS))
        self.assertEqual(sorted(i["key"] for i in protection.check(self.ctx())["incompatible"]),
                         sorted(protection.SUSPEND_KEYS))

    def test_defaults_are_off_and_core_override_counts(self):
        self.write(CFGP, 'menu_pause_libretro = "true"\n')
        c = protection.check(self.ctx())
        self.assertEqual(c["incompatible"], [])
        self.write(self.ov("Gambatte"), 'savestate_auto_load = "true"\n')
        self.assertEqual([i["key"] for i in protection.check(self.ctx())["incompatible"]], ["savestate_auto_load"])

    def test_no_cfg_means_cannot(self):
        os.unlink(os.path.join(self.root, CFGP.lstrip("/")))
        c = protection.check(self.ctx())
        self.assertEqual(c["cannot"][0]["key"], "*")

    def test_hotkeys_info(self):
        self.write(CFGP, CFG + 'input_frame_advance = "k"\ninput_pause_toggle_btn = "nul"\n')
        self.assertIn("input_frame_advance", protection.check(self.ctx())["info"]["hotkeys_bound"])
        self.assertNotIn("input_pause_toggle", protection.check(self.ctx())["info"]["hotkeys_bound"])


class ApplyRestoreTests(ProtBase):
    def test_apply_writes_core_overrides_only_then_restore_is_clean(self):
        before = self.sha_tree()
        r = protection.apply(self.ctx())
        self.assertEqual((r["applied"], r["suspended"], r["refused"]), (True, ["rewind_enable", "run_ahead_enabled"], []))
        for lib in ("gpSP", "Gambatte"):
            t = self.read(self.ov(lib)).decode()
            self.assertIn('rewind_enable = "false"', t)
            self.assertIn('run_ahead_enabled = "false"', t)
        self.assertEqual(self.read(CFGP).decode(), CFG)                       # global config untouched
        self.assertEqual(protection.check(self.ctx())["incompatible"], [])
        r = protection.restore(self.ctx())
        self.assertEqual((r["applied"], r["restored"]), (False, True))
        after = self.sha_tree()
        state = os.path.join(self.app, "conf", "protection")
        self.assertEqual({k: v for k, v in after.items() if not k.startswith(state)}, before)
        self.assertFalse(self.exists(OVD + "/gpSP"))                           # created dirs removed again

    def test_existing_override_restored_byte_identical(self):
        orig = b'video_vsync = "false"\r\nrewind_enable = "true"\r\nlast = "x"'       # CRLF, no final newline
        self.write(self.ov("Gambatte"), orig)
        os.chmod(os.path.join(self.root, self.ov("Gambatte").lstrip("/")), 0o640)
        protection.apply(self.ctx())
        self.assertNotEqual(self.read(self.ov("Gambatte")), orig)
        self.assertIn(b"video_vsync", self.read(self.ov("Gambatte")))          # unrelated keys kept
        protection.restore(self.ctx())
        self.assertEqual(self.read(self.ov("Gambatte")), orig)
        self.assertEqual(os.stat(os.path.join(self.root, self.ov("Gambatte").lstrip("/"))).st_mode & 0o777, 0o640)

    def test_idempotent(self):
        r1 = protection.apply(self.ctx())
        snap = self.sha_tree()
        r2 = protection.apply(self.ctx())
        self.assertEqual((r2["applied"], r2["suspended"], r2.get("already")), (True, r1["suspended"], True))
        self.assertEqual(self.sha_tree(), snap)
        protection.restore(self.ctx())
        r3 = protection.restore(self.ctx())
        self.assertEqual((r3["applied"], r3["suspended"]), (False, []))
        self.assertFalse(r3.get("restored"))
        self.assertFalse(self.exists(self.ov("gpSP")))

    def test_nothing_to_suspend(self):
        self.write(CFGP, 'menu_pause_libretro = "true"\n')
        r = protection.apply(self.ctx())
        self.assertEqual((r["applied"], r["suspended"]), (True, []))
        self.assertFalse(self.exists(self.ov("gpSP")))

    def test_menu_pause_forced_on_and_restored(self):
        """Quick menu must pause the core so the 400 ms rule ends the link on both consoles."""
        cfg = 'menu_pause_libretro = "false"\n'
        self.write(CFGP, cfg)
        c = protection.check(self.ctx())
        self.assertEqual([i["key"] for i in c["incompatible"]], ["menu_pause_libretro"])
        before = self.sha_tree()
        r = protection.apply(self.ctx())
        self.assertEqual((r["applied"], r["suspended"]), (True, ["menu_pause_libretro"]))
        for lib in ("gpSP", "Gambatte"):
            self.assertIn('menu_pause_libretro = "true"', self.read(self.ov(lib)).decode())
        self.assertEqual(self.read(CFGP).decode(), cfg)                        # global config untouched
        self.assertEqual(protection.check(self.ctx())["incompatible"], [])
        protection.restore(self.ctx())
        state = os.path.join(self.app, "conf", "protection")
        self.assertEqual({k: v for k, v in self.sha_tree().items() if not k.startswith(state)}, before)

    def test_menu_pause_absent_is_fine(self):
        self.write(CFGP, 'video_vsync = "true"\n')                                 # RetroArch default: on
        self.assertEqual(protection.check(self.ctx())["incompatible"], [])

    def test_atomic_failure_in_second_write_rolls_back(self):
        before = self.sha_tree()
        real = cores._atomic_write
        calls = []

        def flaky(path, data, mode=None):
            if path.endswith(".cfg") and "/config/" in path:
                calls.append(path)
                if len(calls) == 2:
                    raise OSError(28, "no space")
            return real(path, data, mode)
        with mock.patch.object(cores, "_atomic_write", flaky):
            r = protection.apply(self.ctx())
        self.assertEqual((r["error"], r["applied"]), ("msg.protection_refused", False))
        state = os.path.join(self.app, "conf", "protection")
        self.assertEqual({k: v for k, v in self.sha_tree().items() if not k.startswith(state)}, before)
        self.assertFalse(self.exists(self.ov("Gambatte")))
        self.assertFalse(self.exists(self.ov("gpSP")))

    def test_crash_after_state_before_writes_is_repaired_by_restore(self):
        orig = b'rewind_enable = "true"\n'
        self.write(self.ov("gpSP"), orig)
        # simulate a crash: apply died after persisting its state and writing only the first override
        real = cores._atomic_write
        n = []

        def crash(path, data, mode=None):
            if "/config/" in path and path.endswith(".cfg"):
                n.append(path)
                if len(n) == 2:
                    raise KeyboardInterrupt()
            return real(path, data, mode)
        with mock.patch.object(cores, "_atomic_write", crash):
            with self.assertRaises(KeyboardInterrupt):
                protection.apply(self.ctx())
        r = protection.restore(self.ctx())                      # linkd runs this at start (crash recovery)
        self.assertTrue(r["restored"], r)
        self.assertEqual(self.read(self.ov("gpSP")), orig)
        self.assertFalse(self.exists(self.ov("Gambatte")))

    def test_user_change_during_session_keeps_user_edit(self):
        protection.apply(self.ctx())
        p = self.ov("Gambatte")
        self.write(p, self.read(p).decode() + 'video_smooth = "true"\n')
        r = protection.restore(self.ctx())
        self.assertTrue(r["restored"], r)
        t = self.read(p).decode()
        self.assertIn('video_smooth = "true"', t)
        self.assertNotIn("rewind_enable", t)
        self.assertNotIn("run_ahead_enabled", t)

    def test_apply_is_all_or_nothing_when_refused(self):
        self.write(self.ov("Gambatte").replace("Gambatte.cfg", "Game.cfg"), 'rewind_enable = "true"\n')
        before = self.sha_tree()
        r = protection.apply(self.ctx())
        self.assertEqual((r["error"], r["applied"]), ("msg.protection_refused", False))
        self.assertIn("per-game", r["refused"][0]["reason"])
        self.assertEqual(self.sha_tree(), before)

    def test_read_only_override_dir_refused(self):
        with mock.patch.object(cores, "_statvfs_ro", return_value=True):
            r = protection.apply(self.ctx())
        self.assertEqual(r["error"], "msg.protection_refused")
        self.assertFalse(self.exists(self.ov("gpSP")))

    def test_manifest_library_names_are_used(self):
        self.run_cmd("install")
        m = self.manifest()
        for e in m["entries"]:
            if e["kind"] == "core":
                e["library_name"] = {"gpsp": "gpSP-PT", "gambatte": "Gambatte-PT"}[e["core"]]
        json.dump(m, open(self.conf("manifest.json"), "w"))
        # install already wrote its low-latency override under the probed name: protection leaves it as it is
        before = open(os.path.join(self.root, self.ov("gpSP").lstrip("/"))).read() if self.exists(self.ov("gpSP")) else None
        protection.apply(self.ctx())
        self.assertTrue(self.exists(self.ov("gpSP-PT")))
        self.assertTrue(self.exists(self.ov("Gambatte-PT")))
        after = open(os.path.join(self.root, self.ov("gpSP").lstrip("/"))).read() if self.exists(self.ov("gpSP")) else None
        self.assertEqual(after, before, "no protection keys under the stale name")
        protection.restore(self.ctx())


class CliTests(ProtBase):
    def run_p(self, *argv):
        out = io.StringIO()
        rc = protection.main(list(argv), root=self.root, app_dir=self.app, out=out)
        return rc, json.loads(out.getvalue())

    def test_cli_roundtrip(self):
        rc, r = self.run_p("check")
        self.assertEqual((rc, len(r["incompatible"])), (0, 2))
        rc, r = self.run_p("apply")
        self.assertEqual((rc, r["applied"]), (0, True))
        rc, r = self.run_p("restore")
        self.assertEqual((rc, r["applied"]), (0, False))
        self.assertEqual(self.run_p("bogus")[1]["error"], "msg.bad_args")

    def test_cli_refusal_exit_code(self):
        self.write(CFGP, 'rewind_enable = "true"\n')
        os.chmod(os.path.join(self.root, OVD.lstrip("/")) if self.exists(OVD) else self.root, 0o755)
        with mock.patch.object(cores, "_statvfs_ro", return_value=True):
            rc, r = self.run_p("apply")
        self.assertEqual((rc, r["error"]), (1, "msg.protection_refused"))


if __name__ == "__main__":
    unittest.main()
