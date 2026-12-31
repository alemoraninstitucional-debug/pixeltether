"""v0.10.20: "Install and update cores" also looks at the repository's list and brings the cores the app lacks."""
import unittest

from test_ui_common import UITestCase

UPS = [{"core": "nes", "version": "1.4.0", "name": "FCEUmm", "new": True, "asset": {"size": 1 << 20}},
       {"core": "snes", "version": "1.4.0", "name": "Snes9x", "new": True, "asset": {"size": 2 << 20}}]
CHECK = {"current": "0.10.20", "latest": "0.10.20", "kind": "cores", "update": True, "cores": {}, "core_updates": UPS}
INST = {"installed": ["gpsp", "gambatte", "nes", "snes"]}


class Online(UITestCase):
    def run_install(self, scn, lang="es"):
        self.scenario(dict({"cores install": {"reply": INST}}, **scn))
        app = self.make_app(lang=lang)
        self.goto(app, "install")
        app.screen.sel_id = "run"
        self.press(app, "accept")
        return app

    def settle(self, app):
        for _ in range(3):
            self.pump(app)

    def calls_(self):
        return [c for c in self.calls(keep_info=True) if c.startswith("update") or c.startswith("cores install")]

    def texts(self, app):
        return " | ".join("%s" % r.text for r in app.screen.rows(app))

    def test_missing_cores_are_offered_downloaded_and_installed(self):
        app = self.run_install({"update check": {"reply": CHECK}, "update cores": {"reply": {
            "installed": True, "kind": "cores", "to": {"nes": "1.4.0", "snes": "1.4.0"}, "failed": []}}})
        self.assertEqual(app.dialog.text, "Se pueden descargar estos cores: FCEUmm 1.4.0 (nuevo), Snes9x 1.4.0 (nuevo), "
                                          "3.0 MB. ¿Descargarlos e instalarlos?")
        self.press(app, "accept")
        self.settle(app)
        self.assertEqual(self.calls_(), ["update check", "update cores", "cores install"])
        self.assertEqual((type(app.screen).__name__, app.screen.kind), ("CoresActionScreen", "install"))
        self.assertIn("Cores instalados", self.texts(app))

    def test_no_installs_only_what_the_app_has_and_says_it(self):
        app = self.run_install({"update check": {"reply": CHECK}})
        self.press(app, "back")
        self.settle(app)
        self.assertEqual(self.calls_(), ["update check", "cores install"])
        self.assertIn("Sin descargar: FCEUmm 1.4.0", self.texts(app))

    def test_offline_is_said_and_the_bundled_cores_go_in(self):
        app = self.run_install({"update check": {"exit": 1, "reply": {"error": "msg.update_offline"}}})
        self.assertIsNone(app.dialog)
        self.assertEqual(self.calls_(), ["update check", "cores install"])
        self.assertIn("No se pudo buscar más cores: Sin conexión a internet", self.texts(app))

    def test_failed_downloads_are_named(self):
        for reply, want in (({"exit": 1, "reply": {"error": "msg.update_offline"}}, "No se descargó: Sin conexión"),
                            ({"reply": {"installed": True, "kind": "cores", "to": {"nes": "1.4.0"}, "failed": [
                                {"core": "snes", "name": "Snes9x", "error": "msg.update_offline"}]}},
                             "No se descargó: Snes9x (Sin conexión")):
            app = self.run_install({"update check": {"reply": CHECK}, "update cores": reply})
            self.press(app, "accept")
            self.settle(app)
            self.assertEqual(self.calls_()[-1], "cores install")
            self.assertIn(want, self.texts(app))

    def test_nothing_new_goes_straight_to_the_install(self):
        app = self.run_install({"update check": {"reply": dict(CHECK, core_updates=[], update=False, kind=None)}})
        self.assertIsNone(app.dialog)
        self.assertEqual(self.calls_(), ["update check", "cores install"])


if __name__ == "__main__":
    unittest.main()
