"""v0.10.19: an installed core whose file is gone is said once at start, with Repair; the install screen says the order
with SP Kit on muOS only."""
import os
import unittest
from unittest import mock

from test_ui_common import UITestCase


def check(**states):
    cores = {k: {"core": k, "name": n, "bundled": "2.0.0", "installed": None, "state": states[k], "builtin": True,
                 "duplicates": [], "needs_repair": states[k] != "ok"}
             for k, n in (("gpsp", "gpSP"), ("gambatte", "Gambatte")) if k in states}
    return {"cores check": {"reply": {"cores": cores, "needs_repair": any(c["needs_repair"] for c in cores.values()),
                                      "missing": [], "bak_cores": [], "count": 0}}}


class MissingCore(UITestCase):
    def start(self, lang="es", **states):
        self.scenario(check(**states))
        app = self.make_app(lang=lang)
        for _ in range(3):
            self.pump(app)
        return app

    def test_missing_core_is_said_and_yes_opens_the_repair(self):
        app = self.start(gpsp="missing", gambatte="ok")
        self.assertIsNotNone(app.dialog)
        self.assertEqual(app.dialog.text, "Falta un core instalado: gpSP. Los juegos asignados a él no se abrirán. "
                                          "¿Repararlo ahora?")
        self.press(app, "accept")
        self.assertIsNone(app.dialog)
        self.assertEqual((type(app.screen).__name__, app.screen.kind), ("CoresActionScreen", "install"))

    def test_asked_once_and_no_changes_nothing(self):
        app = self.start(lang="en", gpsp="missing", gambatte="missing")
        self.assertIn("Gambatte, gpSP", app.dialog.text)
        self.press(app, "back")
        self.assertIsNone(app.dialog)
        app.refresh_cores_check()
        for _ in range(3):
            self.pump(app)
        self.assertIsNone(app.dialog, "once per start")
        self.assertNotIn("cores install", self.calls())

    def test_nothing_said_when_cores_are_there_or_only_old(self):
        for st in ("ok", "outdated", "not_installed"):
            app = self.start(gpsp=st)
            self.assertIsNone(app.dialog, st)


class SpKitOrder(UITestCase):
    def test_shown_on_muos_only(self):
        want = {"es": "¿Usas SP Kit? Después de añadir cores, ábrelo y pulsa Instalar marcos.",
                "en": "Do you use SP Kit? After adding cores, open it and press Instalar marcos (Install overlays)."}
        for fw, shown in (("muos", True), ("darkos", False)):
            for lang, txt in want.items():
                with self.subTest(fw=fw, lang=lang), mock.patch.dict(os.environ, {"PIXELTETHER_FIRMWARE": fw}):
                    app = self.make_app(lang=lang)
                    app.caps_firmware = fw
                    self.goto(app, "install")
                    texts = [r.text for r in app.screen.rows(app) if r.kind == "text"]
                    self.assertEqual(txt in texts, shown)


if __name__ == "__main__":
    unittest.main()
