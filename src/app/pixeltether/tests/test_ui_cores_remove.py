"""Cores > Restore: taking out the Vulkan driver and the cores, only what this app put there."""
import unittest

from test_ui_common import UITestCase

INFO = {"install_plan": {"can_install": True}, "vulkan_driver_ours": True, "cores": [{"name": "n64vk", "installed": True}]}


class Remove(UITestCase):
    def start(self, info, lang="es", **scn):
        self.scenario(dict({"cores info": {"reply": info}}, **scn))
        app = self.make_app(lang=lang)
        self.goto(app, "restore")
        for _ in range(3):
            self.pump(app)
        return app

    def ids(self, app):
        return [r.id for r in app.screen.rows(app)]

    def texts(self, app):
        return " | ".join("%s" % r.text for r in app.screen.rows(app))

    def take(self, app, what):
        app.screen.sel_id = what
        self.press(app, "accept")

    def test_only_what_is_ours_is_offered(self):
        self.assertEqual([i in self.ids(self.start(INFO)) for i in ("remove-driver", "uninstall")], [True, True])
        for info, want in ((dict(INFO, vulkan_driver_ours=False), [False, True]), ({}, [False, False]),
                           (dict(INFO, cores=[{"name": "n64vk", "installed": False}]), [True, False])):
            self.assertEqual([i in self.ids(self.start(info)) for i in ("remove-driver", "uninstall")], want)

    def test_driver_asks_says_what_goes_and_reports(self):
        app = self.start(INFO, **{"cores remove-driver": {"reply": {"driver_removed": True, "cores_removed": ["N64 Vulkan", "PS1 Vulkan"]}}})
        self.take(app, "remove-driver")
        self.assertIn("sus cores Vulkan", app.dialog.text)
        self.assertNotIn("cores remove-driver", self.calls())
        self.press(app, "accept")
        self.pump(app)
        self.assertIn("cores remove-driver", self.calls())
        self.assertIn("Driver Vulkan quitado.", self.texts(app))

    def test_no_changes_nothing(self):
        app = self.start(INFO)
        for what in ("remove-driver", "uninstall"):
            self.take(app, what)
            self.press(app, "back")
        self.assertFalse([c for c in self.calls() if "remove" in c or "uninstall" in c])

    def test_uninstall_and_a_core_still_in_use(self):
        app = self.start(INFO, **{"cores uninstall": {"reply": {"removed": ["a"], "kept_modified": ["b"]}}})
        self.take(app, "uninstall")
        self.press(app, "accept")
        self.pump(app)
        self.assertIn("Cores de PixelTether desinstalados.", self.texts(app))
        self.assertIn("no se tocaron", self.texts(app))
        app = self.start(INFO, **{"cores remove-driver": {"exit": 1, "reply": {"error": "msg.vkdriver_still_used", "detail": "N64"}}})
        self.take(app, "remove-driver")
        self.press(app, "accept")
        self.pump(app)
        self.assertIn("No se cambió nada", self.texts(app))


if __name__ == "__main__":
    unittest.main()
