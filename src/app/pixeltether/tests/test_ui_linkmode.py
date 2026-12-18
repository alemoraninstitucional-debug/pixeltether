"""v0.8.2, UI side: the "Connection mode" popup right after a Wi-Fi link (Normal / Optimized / Turbo; B keeps the
highlighted mode; never after USB; persisted), and the core-version rows / core-only update offer / repair item.
Everything runs against tools/fake_ptctl.py."""
import os
import unittest

from test_ui_common import UITestCase

from ui import input as inp
from ui import update
from ui.screens import CoresActionScreen, LinkModeScreen, StatusScreen, ToolsMenu, cores_rows
from ui.settings import Settings

A, B, UP, DOWN = inp.ACCEPT, inp.BACK, inp.UP, inp.DOWN


class Base(UITestCase):
    def link(self, app, transport="wifi-direct", since=1700000000.0, peer="192.168.77.2"):
        self.set_status(state="connected", transport=transport, role="host", peer_ip=peer, local_ip="192.168.77.1",
                        since=since)
        app.refresh_status()
        self.pump(app)

    def unlink(self, app):
        self.set_status(state="idle")
        app.refresh_status()
        self.pump(app)

    def profile_sets(self):
        return [c for c in self.calls(keep_info=True) if c.startswith("profile set")]


class LinkModePopup(Base):
    def test_offered_after_a_wifi_link_with_optimized_highlighted(self):
        app = self.make_app()
        self.pump(app)
        self.assertNotIsInstance(app.screen, LinkModeScreen)
        self.link(app)
        self.assertIsInstance(app.screen, LinkModeScreen)
        self.assertEqual(app.screen.sel_id, "mode:low_latency")
        items = [r.text for r in app.screen.rows(app) if r.kind == "item"]
        self.assertEqual(items, ["Normal", "Optimized", "Turbo"])
        self.assertEqual(app.screen.title(app), "Connection mode")
        self.assertIn("Power saving untouched", " ".join(r.text for r in app.screen.rows(app)))

    def test_b_keeps_the_highlighted_option(self):
        app = self.make_app()
        self.pump(app)
        self.link(app)
        self.press(app, UP, B)                             # Normal highlighted, B
        self.assertNotIsInstance(app.screen, LinkModeScreen)
        self.assertEqual(self.profile_sets(), ["profile set normal"])
        self.assertEqual(Settings().link_mode, "normal", "persisted")

    def test_b_right_away_keeps_optimized(self):
        app = self.make_app()
        self.pump(app)
        self.link(app)
        self.press(app, B)
        self.assertEqual(self.profile_sets(), ["profile set low_latency"])

    def test_turbo_asks_about_the_battery_first(self):
        app = self.make_app()
        self.pump(app)
        self.link(app)
        self.press(app, DOWN)
        self.assertIn("battery", " ".join(r.text for r in app.screen.rows(app)))
        self.press(app, A)
        self.assertEqual(app.dialog.kind, "confirm")
        self.assertIn("keeps the Wi-Fi radio busy", app.dialog.text)
        self.press(app, B)                                 # No: still in the popup, nothing applied
        self.assertIsInstance(app.screen, LinkModeScreen)
        self.assertEqual(self.profile_sets(), [])
        self.press(app, B, A)                              # B on Turbo = keep Turbo: asks, Yes
        self.assertEqual(self.profile_sets(), ["profile set turbo"])
        self.assertEqual(Settings().link_mode, "turbo")

    def test_next_link_starts_on_the_last_choice(self):
        app = self.make_app()
        self.pump(app)
        self.link(app)
        self.press(app, UP, A)
        self.unlink(app)
        self.link(app, since=1700000500.0)
        self.assertIsInstance(app.screen, LinkModeScreen)
        self.assertEqual(app.screen.sel_id, "mode:normal")
        self.unlink(app)
        app2 = self.make_app()                             # a new launch reads the saved choice
        self.pump(app2)
        self.link(app2, since=1700000900.0)
        self.assertEqual(app2.screen.sel_id, "mode:normal")

    def test_every_wifi_transport_but_never_usb(self):
        for tr, expect in (("hotspot", True), ("lan", True), ("wifi-direct", True), ("usb", False)):
            app = self.make_app()
            self.pump(app)
            self.link(app, transport=tr)
            self.assertEqual(isinstance(app.screen, LinkModeScreen), expect, tr)
            self.unlink(app)

    def test_not_offered_for_a_link_that_existed_at_start(self):
        self.set_status(state="connected", transport="wifi-direct", peer_ip="192.168.77.2", since=1.0)
        app = self.make_app()
        self.pump(app)
        self.assertNotIsInstance(app.screen, LinkModeScreen)

    def test_once_per_link_and_closed_when_the_link_ends(self):
        app = self.make_app()
        self.pump(app)
        self.link(app)
        self.press(app, A)                                 # Optimized
        self.set_status(state="connected", transport="wifi-direct", peer_ip="192.168.77.2", since=1700000000.0,
                        rtt_ms=3)
        app.refresh_status()
        self.pump(app)
        self.assertNotIsInstance(app.screen, LinkModeScreen, "same link: not again")
        self.unlink(app)
        self.link(app, since=1700000700.0)
        self.assertIsInstance(app.screen, LinkModeScreen)
        self.unlink(app)
        self.assertNotIsInstance(app.screen, LinkModeScreen, "the link ended: the popup goes")
        self.assertEqual(self.profile_sets(), ["profile set low_latency"])

    def test_waits_for_an_open_dialog(self):
        app = self.make_app()
        self.pump(app)
        app.info("something")
        self.link(app)
        self.assertNotIsInstance(app.screen, LinkModeScreen)
        self.press(app, A)
        self.assertIsInstance(app.screen, LinkModeScreen)

    def test_spanish(self):
        app = self.make_app(lang="es")
        self.pump(app)
        self.link(app)
        self.assertEqual(app.screen.title(app), "Modo de conexión")
        self.assertEqual([r.text for r in app.screen.rows(app) if r.kind == "item"], ["Normal", "Optimizado", "Turbo"])

    def test_old_auto_setting_means_optimized(self):
        s = Settings()
        s.data["link_mode"] = "auto"
        self.assertEqual(s.link_mode, "low_latency")


OK_CHECK = {"cores": {"gpsp": {"name": "gpSP", "bundled": "1.0.0", "installed": "1.0.0", "state": "ok", "builtin": True,
                               "duplicates": [], "needs_repair": False},
                      "gambatte": {"name": "Gambatte", "bundled": "1.0.0", "installed": "1.0.0", "state": "ok",
                                   "builtin": True, "duplicates": [], "needs_repair": False}},
            "needs_repair": False}


class CoreRows(Base):
    def rows_text(self, app):
        return [r.text for r in cores_rows(app)]

    def test_all_current(self):
        app = self.make_app()
        app.cores_check = OK_CHECK
        self.assertEqual(self.rows_text(app), ["Cores: gpSP 1.0.0 OK / Gambatte 1.0.0 OK"])

    def test_update_available_and_new_core_and_needs_app(self):
        app = self.make_app()
        app.cores_check = OK_CHECK
        app.update_info = {"cores": {"gambatte": {"bundled": "1.0.0", "latest": "1.0.1", "name": "Gambatte"},
                                     "snes": {"latest": "1.0.0", "name": "SNES", "new": True},
                                     "n64": {"latest": "1.0.0", "name": "N64", "needs_app": True}}}
        self.assertEqual(self.rows_text(app), ["Cores: gpSP 1.0.0 OK / Gambatte 1.0.0 ! update 1.0.1",
                                               "N64 1.0.0 requires updating PixelTether",
                                               "New core available: SNES (1.0.0)"])

    def test_repair_item_runs_the_install(self):
        app = self.make_app()
        chk = {"cores": dict(OK_CHECK["cores"]), "needs_repair": True}
        chk["cores"]["gpsp"] = dict(chk["cores"]["gpsp"], state="modified", needs_repair=True)
        app.cores_check = chk
        rows = cores_rows(app)
        self.assertEqual(rows[0].text, "Cores: gpSP 1.0.0 ! repair / Gambatte 1.0.0 OK")
        self.assertEqual(rows[-1].id, "cores-repair")
        app.push(StatusScreen())
        self.assertIn("cores-repair", [r.id for r in app.screen.rows(app)])
        app.screen.sel_id = "cores-repair"
        self.press(app, A)
        self.assertIsInstance(app.screen, CoresActionScreen)

    def test_offline_check_runs_at_start(self):
        app = self.make_app()
        self.pump(app)
        self.pump(app)
        self.assertIn("cores check", self.calls(keep_info=True))
        self.assertEqual(app.cores_check["cores"]["gpsp"]["state"], "ok")
        self.assertIn("Cores: gpSP 1.0.0 OK / Gambatte 1.0.0 OK", [r.text for r in ToolsMenu().rows(app)])


CORES_ONLY = {"current": "0.8.2", "latest": "0.8.2", "update": True, "kind": "cores", "app_update": False,
              "core_updates": [{"core": "gambatte", "name": "Gambatte", "version": "1.0.1", "from": "1.0.0",
                                "size": 491520}], "download_bytes": 491520}


class CoresOnlyOffer(Base):
    def test_offer_text_and_size(self):
        app = self.make_app()
        update.offer(app, CORES_ONLY)
        self.assertEqual(app.dialog.text, "Only cores: Gambatte 1.0.1, 480 KB. Update?")
        self.assertEqual(app.dialog.art["kind"], "buddy")
        app = self.make_app(lang="es")
        update.offer(app, CORES_ONLY)
        self.assertEqual(app.dialog.text, "Solo cores: Gambatte 1.0.1, 480 KB. ¿Actualizar?")

    def test_decline_is_per_core_version(self):
        app = self.make_app()
        update.offer(app, CORES_ONLY)
        self.press(app, B)
        self.assertIn("cores:gambatte-1.0.1", app.update_declined)

    def test_apply_installs_the_cores_without_restart(self):
        self.scenario({"update apply": {"reply": {"installed": True, "kind": "cores", "from": {"gambatte": "1.0.0"},
                                                  "to": {"gambatte": "1.0.1"}, "verified": "size, sha256"}}})
        app = self.make_app()
        update.offer(app, CORES_ONLY)
        self.press(app, A)
        self.pump(app)
        self.assertNotEqual(app.exit_code, update.RESTART_EXIT)
        self.assertIsNone(app.exit_at)
        self.assertTrue(any(isinstance(s, CoresActionScreen) for s in app.stack))
        self.assertIn("update apply", self.calls(keep_info=True))


if __name__ == "__main__":
    unittest.main()
