"""'Replace system cores' / 'Restore original cores' screens, against tools/fake_ptctl.py."""
import unittest

from test_ui_common import UITestCase

from ui import input as inp

A, B, DOWN = inp.ACCEPT, inp.BACK, inp.DOWN
GPSP = "/mnt/mmc/MUOS/core/gpsp_libretro.so"


class ReplaceScreens(UITestCase):
    def texts(self, app):
        return [r.text for r in app.screen.rows(app)]

    def open_replace(self, app):
        self.goto(app, "install")                               # Install / update cores
        app.screen.sel_id = "replace"
        self.press(app, A)
        self.assertEqual(app.screen.__class__.__name__, "ReplaceCoresScreen")

    def test_scan_confirm_lists_every_path_then_replace(self):
        app = self.make_app()
        self.open_replace(app)
        app.screen.sel_id = "scan"
        self.press(app, A)
        self.assertEqual(self.calls(), ["cores scan"])
        txt = " ".join(self.texts(app))
        self.assertIn(GPSP, txt)
        self.assertIn("skipped: read-only storage", txt)
        self.assertIn("Found 2 cores, 1 can be replaced.", txt)
        app.screen.sel_id = "run"
        self.press(app, A)
        self.assertIn(GPSP, app.dialog.text)                    # the confirmation names every path
        self.assertNotIn("gambatte_libretro.so", app.dialog.text)    # skipped ones are not replaced
        self.press(app, A)
        self.assertEqual(self.calls(), ["cores scan", "cores replace"])
        self.assertIn("System cores replaced.", self.texts(app))

    def test_extra_authorization_per_path(self):
        self.scenario({
            "cores replace": {"exit": 1, "reply": {"needs_authorization": "/mnt/sdcard/core/gpsp_libretro.so"}},
            "cores replace --authorize /mnt/sdcard/core/gpsp_libretro.so": {"reply": {"replaced": [], "skipped": []}}})
        app = self.make_app()
        self.open_replace(app)
        app.screen.sel_id = "scan"
        self.press(app, A)
        app.screen.sel_id = "run"
        self.press(app, A, A)
        self.assertIn("/mnt/sdcard/core/gpsp_libretro.so", app.dialog.text)
        self.assertTrue(app.dialog.yes_no)
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "cores replace --authorize /mnt/sdcard/core/gpsp_libretro.so")

    def test_already_installed_message_en_es(self):
        self.scenario({"cores replace": {"exit": 1, "reply": {"error": "msg.cores_already_installed"}}})
        for lang, msg in (("en", "Cores already installed."), ("es", "Cores ya instalados.")):
            app = self.make_app(lang=lang)
            self.open_replace(app)
            app.screen.sel_id = "scan"
            self.press(app, A)
            app.screen.sel_id = "run"
            self.press(app, A, A)
            self.assertIn(msg, self.texts(app))

    def test_older_build_is_listed_and_updated_en_es(self):
        old = "/opt/muos/share/core/gpsp_libretro.so"
        self.scenario({
            "cores scan": {"reply": {"found": [{"path": old, "name": "gpsp_libretro.so", "core": "gpsp",
                                                "arch": "aarch64", "is_ours": True, "current": False,
                                                "reason": "ours", "writable": True}], "truncated": False}},
            "cores replace": {"reply": {"replaced": [], "updated": [{"path": old, "core": "gpsp"}], "skipped": []}}})
        for lang, head_, run, ok, lst in (
                ("en", "Older PixelTether build (will be updated)", "Update 1 cores",
                 "PixelTether cores updated to this version.", "Updated to the new PixelTether core"),
                ("es", "Versión anterior de PixelTether (se actualizará)", "Actualizar 1 cores",
                 "Cores de PixelTether actualizados a esta versión.", "Actualizados al nuevo core de PixelTether")):
            app = self.make_app(lang=lang)
            self.open_replace(app)
            app.screen.sel_id = "scan"
            self.press(app, A)
            txt = self.texts(app)
            self.assertIn(head_, txt)
            self.assertIn(run, txt)
            app.screen.sel_id = "run"
            self.press(app, A, A)
            txt = " ".join(self.texts(app))
            self.assertIn(ok, txt)
            self.assertIn(old, txt)
            self.assertTrue(any(lst in str(getattr(r, "label", "")) + str(r.text) for r in app.screen.rows(app)))

    def to_restore_system_cores(self, app):
        app.screen.sel_id = "cores"
        self.press(app, A)                                       # Cores tile
        app.screen.sel_id = "restore-cores"
        self.press(app, A)
        app.screen.sel_id = "restore-originals"
        self.press(app, A)

    def test_restore_reachable_from_cores_tile(self):
        app = self.make_app()
        self.to_restore_system_cores(app)
        self.assertEqual(app.screen.__class__.__name__, "ReplaceCoresScreen")
        self.assertEqual(self.calls()[-1], "cores replaced")
        self.assertIn("gpsp_libretro.so", " ".join(self.texts(app)))
        app.screen.sel_id = "run"
        self.press(app, A)
        self.assertEqual(app.dialog.text, "Restore the original cores?")
        self.press(app, A)
        self.assertEqual(self.calls()[-2], "cores restore-originals")
        self.assertIn("Original cores restored.", self.texts(app))

    def test_restore_offers_force_and_discard_when_replaced_by_other(self):
        self.scenario({"cores replaced": {"reply": {"count": 1, "entries": [
            {"path": GPSP, "name": "gpsp_libretro.so", "core": "gpsp", "state": "replaced_by_other",
             "reinstall": True}]}}})
        app = self.make_app(lang="es")
        self.to_restore_system_cores(app)
        ids = [r.id for r in app.screen.rows(app) if r.selectable]
        for want in ("run", "force", "discard", "reinstall"):
            self.assertIn(want, ids)
        app.screen.sel_id = "discard"
        self.press(app, A, A)
        self.assertEqual(self.calls()[-2], "cores restore-originals --discard")


if __name__ == "__main__":
    unittest.main()
