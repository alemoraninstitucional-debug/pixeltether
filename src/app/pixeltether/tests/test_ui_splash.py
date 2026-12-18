"""Start-up splash (ui/splash.py): only the launcher starts it, any button skips it (and does nothing else), it ends by
itself after ~1.4 s, and while it shows the frame is the splash, not the menu."""
import unittest

from test_ui_common import UITestCase

from ui import input as inp
from ui import splash, view
from ui.runner import layout_for
from ui.render import RecordCanvas


class Splash(UITestCase):
    def app(self, start=True):
        self.set_status(state="idle")
        app = self.make_app(lang="en")
        if start:
            app.start_splash()
        return app

    def frame_texts(self, app, w=640, h=480):
        c = RecordCanvas(w, h)
        view.draw(app, c, layout_for(app.i18n, w, h))
        return [op[3] for op in c.ops if op[0] == "text"]

    def test_not_started_by_default(self):
        app = self.app(start=False)
        self.assertFalse(app.splash_active())

    def test_shows_then_ends_by_itself(self):
        app = self.app()
        self.assertTrue(app.splash_active())
        self.clock.advance(1.0)
        texts = self.frame_texts(app)
        self.assertIn("PixelTether", texts)
        self.assertNotIn("Wi-Fi", texts)                         # the splash, not the menu's tiles
        self.clock.advance(splash.DURATION)
        self.assertFalse(app.splash_active())
        self.assertIn("Wi-Fi", self.frame_texts(app))            # the menu again

    def test_any_button_skips_and_does_nothing_else(self):
        app = self.app()
        before = type(app.screen).__name__
        app.handle(inp.ACCEPT)
        self.assertFalse(app.splash_active())
        self.assertEqual(type(app.screen).__name__, before)       # A skipped the splash, it did not open a tile
        self.assertIsNone(app.dialog)

    def test_draws_at_every_size(self):
        app = self.app()
        for t in (0.0, 0.2, 0.7, 1.3):
            for w, h in ((320, 240), (640, 480), (1280, 720), (720, 720)):
                self.clock.t = 1000.0
                app.splash_t0 = 1000.0 - t
                app.splash_until = app.splash_t0 + splash.DURATION
                self.frame_texts(app, w, h)                          # no exception at any size / moment


if __name__ == "__main__":
    unittest.main()
