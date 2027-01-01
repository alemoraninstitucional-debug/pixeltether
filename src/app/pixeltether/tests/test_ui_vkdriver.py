"""The Vulkan driver is offered in "Install and update cores", and the Vulkan cores come after it."""
import unittest

from test_ui_cores_online import CHECK, INST
from test_ui_common import UITestCase

GL = {"core": "n64gl", "version": "1.6.0", "name": "N64 OpenGL", "new": True, "asset": {"size": 1 << 20}}
OFFER = {"offer": True, "why": None, "name": "malisx2 0.8.1", "size": 6 << 20, "gpu": "Mali-G31"}
NO_DRIVER = dict(CHECK, core_updates=[GL], core_no_driver=[{"core": "n64vk", "name": "N64 Vulkan"}], vulkan_driver=OFFER)


class VkDriver(UITestCase):
    def start(self, check, **scn):
        self.scenario(dict({"cores install": {"reply": INST}, "update check": {"reply": check}}, **scn))
        app = self.make_app(lang="es")
        self.goto(app, "install")
        app.screen.sel_id = "run"
        self.press(app, "accept")
        return app

    def settle(self, app):
        for _ in range(3):
            self.pump(app)

    def called(self):
        return [c for c in self.calls(keep_info=True) if c.startswith("update") or c.startswith("cores install")]

    def texts(self, app):
        return " | ".join("%s" % r.text for r in app.screen.rows(app))

    def test_yes_installs_it_and_looks_again(self):
        app = self.start(NO_DRIVER, **{"update vulkan-driver": {"reply": {"ok": True, "gpu": "Mali-G31, Vulkan 1.1"}}})
        self.assertIn("malisx2 0.8.1", app.dialog.text)
        self.assertIn("Mali-G31", app.dialog.text)
        self.press(app, "accept")
        self.settle(app)
        self.assertEqual(self.called(), ["update check", "update vulkan-driver", "update check"])
        self.assertIn("N64 OpenGL", app.dialog.text)            # not asked about the driver a second time
        self.assertIn("Driver Vulkan instalado", self.texts(app))

    def test_no_goes_on_without_it(self):
        app = self.start(NO_DRIVER)
        self.press(app, "back")
        self.settle(app)
        self.assertEqual(self.called(), ["update check"])
        self.assertIn("N64 OpenGL", app.dialog.text)

    def test_a_driver_that_draws_wrong_is_said(self):
        app = self.start(NO_DRIVER, **{"update vulkan-driver": {"reply": {"ok": False, "reason": "draws_wrong"}}})
        self.press(app, "accept")
        self.settle(app)
        self.assertIn("no dibujó bien", self.texts(app))
        self.assertIn("N64 OpenGL", app.dialog.text)

    def test_the_reason_when_it_cannot_be(self):
        for why, want in (("glibc", "glibc 2.34"), ("kernel", "kernel"), ("gpu", "GPU")):
            app = self.start(dict(NO_DRIVER, core_updates=[], vulkan_driver=dict(OFFER, offer=False, why=why)))
            self.settle(app)
            self.assertIsNone(app.dialog)
            self.assertIn(want, self.texts(app))


if __name__ == "__main__":
    unittest.main()
