"""v0.8.2: Diagnostics shows "Cores installed: N" and lists duplicates (older PixelTether copies); the app asks
the backend once per start to remove such leftovers (`cores tidy`)."""
import unittest

from test_ui_common import UITestCase

from ui import input as inp

A = inp.ACCEPT


def census(leftovers=(), foreign=(), count=2):
    return {"cores census": {"reply": {
        "installed": [{"path": "/opt/muos/share/core/gpsp_pixeltether_libretro.so", "core": "gpsp", "kind": "core"}],
        "leftovers": [{"path": p, "core": "gpsp", "kind": "info", "removable": True} for p in leftovers],
        "foreign": [{"path": p, "core": "gpsp", "kind": "core"} for p in foreign], "views": [],
        "count": count, "bak_cores": []}}}


class CoresRow(UITestCase):
    def open_diag(self, lang="en"):
        app = self.make_app(lang=lang)
        self.goto(app, "usbdiag")
        self.pump(app)
        self.pump(app)
        return app

    def texts(self, app):
        return [(r.text, r.tone) for r in app.screen.rows(app) if r.kind == "text"]

    def test_count_both_languages(self):
        for lang, want in (("en", "OK Cores installed: 2"), ("es", "OK Cores instalados: 2")):
            self.scenario(census())
            app = self.open_diag(lang)
            self.assertIn((want, "ok"), self.texts(app))

    def test_duplicates_are_listed(self):
        dup = "/opt/muos/share/info/core_info/gpsp_pixeltether_libretro.info"
        self.scenario(census(leftovers=[dup], foreign=["/mnt/x/gambatte_pixeltether_libretro.so"], count=3))
        app = self.open_diag()
        texts = [t for t, _ in self.texts(app)]
        self.assertIn("NO Cores installed: 3", texts)
        self.assertIn("Duplicates found (1, older PixelTether copies):", texts)
        self.assertIn(dup, texts)
        self.assertIn("/mnt/x/gambatte_pixeltether_libretro.so", texts)

    def test_tidy_once_per_start(self):
        app = self.make_app()
        for _ in range(4):
            self.pump(app)
        self.assertEqual(self.calls(keep_info=True).count("cores tidy"), 1)


if __name__ == "__main__":
    unittest.main()
