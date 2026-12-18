"""Cores screens: install_plan blockers, restart/reboot warnings, no double authorization."""
import unittest

from test_ui_common import UITestCase

from test_ui_layout import RESOLUTIONS, check_canvas
from ui import input as inp
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import CoresActionScreen

A, B = inp.ACCEPT, inp.BACK
CORES = ["gpsp_pixeltether_libretro.so", "gambatte_pixeltether_libretro.so"]


def plan(**kw):
    p = {"strategy": "direct", "can_install": True, "blocker": None, "blocker_detail": None,
         "needs_authorization": None, "persistent": True, "active_after_reboot": False,
         "needs_frontend_restart": False, "register_supported": None}
    p.update(kw)
    return {"install_plan": p}


class CoresPlan(UITestCase):
    def open(self, kind="install", lang="en"):
        app = self.make_app(lang=lang)
        app.push(CoresActionScreen(kind))
        self.pump(app)
        return app

    def texts(self, app):
        return [r.text for r in app.screen.rows(app)]

    def test_blocker_shown_and_install_disabled_before_trying(self):
        for lang, msg in (("en", "This system only loads cores from its read-only image, so they cannot be installed here. Nothing was changed."),
                          ("es", "Este sistema solo carga cores desde su imagen de solo lectura, así que no se pueden instalar aquí. No se cambió nada.")):
            self.scenario({"cores info": {"reply": plan(can_install=False, blocker="msg.cores_readonly_needs_overlay",
                                                         blocker_detail="squashfs /usr/lib")}})
            app = self.open("install", lang)
            self.assertIn(msg, self.texts(app))
            self.assertIn("squashfs /usr/lib", self.texts(app))
            run = [r for r in app.screen.rows(app) if r.id == "run"][0]
            self.assertFalse(run.selectable)
            self.assertEqual(self.calls(), [])

    def test_needs_authorization_is_not_a_blocker(self):
        self.scenario({"cores info": {"reply": plan(can_install=False, needs_authorization="/mnt/x/core")}})
        app = self.open()
        self.assertTrue([r for r in app.screen.rows(app) if r.id == "run"][0].selectable)

    def test_info_failure_or_old_backend_changes_nothing(self):
        self.scenario({"cores info": {"exit": 1, "reply": {"error": "msg.unknown_error"}}})
        app = self.open()
        self.assertTrue([r for r in app.screen.rows(app) if r.id == "run"][0].selectable)

    def test_post_install_warnings_from_result_fields_once(self):
        res = {"installed": CORES, "default_supported": False, "needs_frontend_restart": True,
               "active_after_reboot": True, "registered": [], "warnings": ["msg.cores_restart_frontend"],
               "install_plan": plan(register_supported=False)["install_plan"]}
        self.scenario({"cores install": {"reply": res}})
        for lang, want in (("en", ["Restart the frontend or the console to see the new cores in the list.",
                                   "Cores copied. They will be active after the next reboot.",
                                   "Cores installed, but they could not be added to the system's core list. Choose them in RetroArch."]),
                           ("es", ["Reinicia el menú o la consola para ver los cores nuevos en la lista.",
                                   "Cores copiados. Estarán activos después del próximo reinicio.",
                                   "Cores instalados, pero no se pudieron agregar a la lista de cores del sistema. Elígelos en RetroArch."])):
            app = self.open("install", lang)
            self.press(app, A)
            texts = self.texts(app)
            for w in want:
                self.assertEqual(texts.count(w), 1, w)

    def test_readonly_error_on_install_with_detail(self):
        self.scenario({"cores install": {"exit": 1, "reply": {"error": "msg.cores_readonly_needs_overlay",
                                                              "detail": "rootfs is squashfs"}}})
        app = self.open()
        self.press(app, A)
        self.assertTrue(any(t.startswith("This system only loads cores") for t in self.texts(app)))
        self.assertIn("rootfs is squashfs", self.texts(app))

    def test_authorization_asked_once_and_no_default_question_after_install(self):
        self.scenario({
            "cores install": {"exit": 1, "reply": {"needs_authorization": "/mnt/x/core"}},
            "cores install --authorize /mnt/x/core": {"reply": {"installed": CORES, "default_assigned": True,
                                                                "default_systems": ["gba", "gb"]}}})
        app = self.open()
        self.press(app, A)
        self.assertIn("/mnt/x/core", app.dialog.text)               # the one and only authorization question
        self.press(app, A)
        self.assertIsNone(app.dialog)                                # no "set as default?" dialog any more
        self.assertEqual(self.calls(), ["cores install", "cores install --authorize /mnt/x/core"])
        self.assertIn("Set as default for: GBA, GB", self.texts(app))

    def test_restore_result_shows_overlay_unmounted_only_when_present(self):
        self.scenario({"cores restore": {"reply": {"restored": CORES, "overlay_unmounted": True}}})
        app = self.open("restore")
        self.press(app, A, A)                                        # confirm
        self.assertIn("Cores overlay removed.", self.texts(app))

    def test_layout_every_resolution_both_languages(self):
        res = {"installed": CORES, "default_supported": False, "needs_frontend_restart": True,
               "active_after_reboot": True, "registered": [], "install_plan": plan(register_supported=False)["install_plan"]}
        for lang in ("en", "es"):
            for scn in ({"cores info": {"reply": plan(can_install=False, blocker="msg.cores_readonly_needs_overlay",
                                                       blocker_detail="squashfs /usr/lib/retroarch/cores")}},
                        {"cores install": {"reply": res}}):
                self.scenario(scn)
                app = self.open("install", lang)
                if "cores install" in scn:
                    self.press(app, A)
                for w, h in RESOLUTIONS:
                    L = layout_for(app.i18n, w, h)
                    c = RecordCanvas(w, h)
                    app.screen.scroll = 0
                    view.draw(app, c, L)
                    check_canvas(self, c, L, "cores %s %dx%d" % (lang, w, h))


if __name__ == "__main__":
    unittest.main()
