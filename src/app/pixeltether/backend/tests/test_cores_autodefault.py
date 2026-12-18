"""Auto-assigned default on install/update (only for PixelTether-named cores). FAKE TREES ONLY."""
import unittest
import unittest.mock

from cores_testlib import FwBase  # noqa: I001  (sets sys.path)
import cores  # noqa: E402


class AutoDefaultTests(FwBase):
    auto_default = True

    def test_install_assigns_default_and_reports_it(self):
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertTrue(r["default_assigned"], r)
        self.assertEqual(r["default_reason"], "assigned")
        self.assertTrue(r["default_systems"])
        self.assertFalse(r["ask_default"])
        self.assertEqual(self.manifest()["defaults"][r["default_systems"][0]].get("auto"), True)

    def test_no_default_flag(self):
        rc, r = self.run_cmd("install", "--no-default")
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["default_assigned"])
        self.assertEqual(r["default_reason"], "disabled")
        self.assertEqual(self.manifest()["defaults"], {})

    def test_update_does_not_fail_when_already_assigned(self):
        self.assertTrue(self.run_cmd("install")[1]["default_assigned"])
        rc, r = self.run_cmd("update")
        self.assertEqual(rc, 0, r)
        self.assertIn("default_assigned", r)

    def test_cli_set_default_still_works_after_no_default(self):
        self.run_cmd("install", "--no-default")
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)
        self.assertTrue(self.manifest()["defaults"])
        self.assertFalse(any(d.get("auto") for d in self.manifest()["defaults"].values()))

    def test_manual_default_not_auto_so_uninstall_demands_restore(self):
        self.run_cmd("install", "--no-default")
        self.run_cmd("set-default")
        rc, r = self.run_cmd("uninstall")
        self.assertEqual((rc, r["error"]), (1, "msg.restore_default_first"))

    def test_restore_undoes_auto_defaults(self):
        before = self.tree()
        self.run_cmd("install")
        rc, r = self.run_cmd("restore")
        self.assertEqual(rc, 0, r)
        self.assertEqual(self.manifest()["defaults"], {})
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        self.assertEqual(self.tree(), before)

    def test_uninstall_undoes_auto_defaults_itself(self):
        before = self.tree()
        self.assertTrue(self.run_cmd("install")[1]["default_assigned"])
        rc, r = self.run_cmd("uninstall")
        self.assertEqual(rc, 0, r)
        self.assertEqual(self.tree(), before)

    def test_replaced_in_place_skips_default(self):
        with unittest.mock.patch.object(cores, "_replaced_in_place", return_value=True):
            rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["default_assigned"])
        self.assertEqual(r["default_reason"], "replaced_in_place")
        self.assertEqual(self.manifest()["defaults"], {})

    def tree(self):
        import os
        out = {}
        for d, _, fs in os.walk(self.root):
            for f in fs:
                p = os.path.join(d, f)
                out[os.path.relpath(p, self.root)] = open(p, "rb").read()
        return out


class UnsupportedDefaultTests(FwBase):
    kind = "unknown"
    auto_default = True

    def test_reason_when_unsupported(self):
        rc, r = self.run_cmd("install")
        if rc == 0:
            self.assertFalse(r["default_assigned"])
            self.assertTrue(r["default_reason"].startswith("unsupported"))


if __name__ == "__main__":
    unittest.main()
