import json
import os
import unittest
from unittest import mock

from test_ui_common import UITestCase

from ui import settings
from ui.i18n import I18n


class SettingsTests(UITestCase):
    def path(self):
        return os.path.join(self.conf, "settings.json")

    def test_default_is_english_without_file(self):
        self.assertFalse(os.path.exists(self.path()))
        self.assertEqual(settings.Settings().language, "en")
        self.assertEqual(self.make_app().i18n.lang, "en")

    def test_switch_to_spanish_persists_and_restart_starts_spanish(self):
        app = self.make_app()
        app.set_language("es")
        self.assertEqual(app.i18n.tr("menu.exit"), "Salir manteniendo la conexión")
        with open(self.path()) as f:
            self.assertEqual(json.load(f), {"language": "es", "version": 1})
        app2 = self.make_app()           # "restart": new Settings read from disk
        self.assertEqual(app2.i18n.lang, "es")
        self.assertEqual(app2.tr("exit.remains"), "La conexión seguirá activa.")

    def test_switch_back_to_english(self):
        app = self.make_app()
        app.set_language("es")
        app.set_language("en")
        self.assertEqual(self.make_app().i18n.lang, "en")

    def test_corrupt_file_gives_defaults(self):
        os.makedirs(self.conf)
        for junk in ("{not json", "", "[1,2]", '{"language": "xx"}', '{"language": 5}'):
            with open(self.path(), "w") as f:
                f.write(junk)
            self.assertEqual(settings.load()["language"], "en", junk)
        with open(self.path(), "wb") as f:
            f.write(b"\xff\xfe\x00garbage")
        self.assertEqual(settings.Settings().language, "en")

    def test_atomic_write_leaves_no_temp_and_survives_failed_replace(self):
        s = settings.Settings()
        self.assertTrue(s.set_language("es"))
        self.assertEqual(sorted(os.listdir(self.conf)), ["settings.json"])
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            self.assertFalse(s.set_language("en"))
        with open(self.path()) as f:               # old file intact, valid JSON
            self.assertEqual(json.load(f)["language"], "es")
        self.assertEqual(sorted(os.listdir(self.conf)), ["settings.json"])   # temp cleaned

    def test_uses_tmp_then_rename(self):
        calls = []
        real = os.replace
        def spy(a, b):
            calls.append((a, b))
            self.assertTrue(os.path.exists(a))
            real(a, b)
        with mock.patch("os.replace", side_effect=spy):
            settings.Settings().set_language("es")
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(calls[0][0], calls[0][1])
        self.assertEqual(calls[0][1], self.path())

    def test_invalid_language_rejected(self):
        s = settings.Settings()
        self.assertFalse(s.set_language("fr"))
        self.assertEqual(s.language, "en")
        self.assertFalse(os.path.exists(self.path()))

    def test_save_failure_is_reported_to_user(self):
        app = self.make_app()
        with mock.patch("os.replace", side_effect=OSError("ro")):
            app.set_language("es")
        self.assertEqual(app.i18n.lang, "es")      # still applied
        self.assertIsNotNone(app.dialog)
        self.assertIn("guardar", app.dialog.text)

    def test_i18n_falls_back_to_english_then_key(self):
        i = I18n(lang="es")
        self.assertEqual(i.tr("no.such.key"), "no.such.key")
        self.assertEqual(i.tr("cores.authorize", path="/x"),
                         "PixelTether necesita tu permiso para modificar esta carpeta: /x ¿Permitirlo?")


if __name__ == "__main__":
    unittest.main()
