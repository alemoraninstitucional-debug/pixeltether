"""v0.10.12: entering Wi-Fi loads the downloaded Wi-Fi driver the app picked for this console; one yes/no to
download it, nothing to choose; leaving Wi-Fi puts the console's own driver back."""
import json
import os
import unittest

from test_ui_common import UITestCase

from ui import input as inp
from ui.screens import DriverScreen, MainMenu, TransportScreen

A, B = inp.ACCEPT, inp.BACK
AV = {"id": "darkos-rk3566-5.10.226-rtl8821cs", "name": "rtw88 for RTL8821CS (SDIO)", "status": "tested",
      "size": 610000, "chip": "024c:c821"}


class WifiDriverEntry(UITestCase):
    def board(self, downloaded, active=None, pref="auto"):
        st = {"firmware": "darkos", "soc": "rk3566", "kernel": "5.10.226", "chips": {"sdio": ["024c:c821"], "usb": []},
              "pref": pref, "active": active, "reason": None, "available": dict(AV, downloaded=downloaded)}
        self.scenario({"board": {"reply": {"board": {"r36s": False}, "wifi_driver": st}},
                       "wifi driver": {"reply": {"ok": True, "loaded": True, "id": AV["id"], "restored": True}}})

    def app(self):
        self.set_status(state="idle")
        app = self.make_app(lang="en")
        app._ask_board()
        self.pump(app)
        return app

    def goto(self, app, name, done=True):
        UITestCase.goto(self, app, name)
        if done:
            self.driver_done(app)

    def driver_done(self, app):
        """The driver screen shows its result for a moment."""
        if isinstance(app.screen, DriverScreen):
            self.clock.advance(DriverScreen.DONE_SECONDS + 0.1)
            self.pump(app)

    def driver_calls(self):
        return [c for c in self.calls(keep_info=True) if c.startswith("wifi driver")]

    def test_downloaded_driver_loads_before_the_wifi_screen(self):
        self.board(downloaded=True)
        app = self.app()
        self.goto(app, "wifi-direct")
        self.assertEqual(self.driver_calls(), ["wifi driver load %d" % os.getpid()])
        self.assertEqual(app.screen.__class__.__name__, "TransportScreen")
        self.assertEqual(app.wifi_driver["active"], AV["id"])
        self.press(app, B)                                     # leaving Wi-Fi: own driver back
        self.assertIn("wifi driver release", self.driver_calls())

    def test_quick_reentry_loads_again_after_the_release(self):
        self.board(downloaded=True)
        app = self.app()
        self.goto(app, "wifi-direct")
        self.press(app, B)                                     # leave: release
        self.driver_done(app)
        self.goto(app, "wifi-direct")                          # back at once: load again, after the release
        pid = os.getpid()
        self.assertEqual(self.driver_calls(), ["wifi driver load %d" % pid, "wifi driver release",
                                               "wifi driver load %d" % pid])

    def step(self, phase):
        with open(os.path.join(self.tmp, "driver-progress.json"), "w") as f:
            json.dump({"phase": phase}, f)

    def test_a_screen_of_its_own_says_what_is_going_on(self):
        self.board(downloaded=True)
        app = self.app()
        for lang, load, check in (("en", "Loading", "Checking the new Wi-Fi driver"), ("es", "Cargando", "Validando el nuevo driver Wi-Fi")):
            app.i18n.set_language(lang)
            scr = DriverScreen("load", lambda: None)
            app.stack.append(scr)
            self.assertIn(load, scr.scene(app)["label"])
            self.step("validate")
            self.clock.advance(1)
            scr.on_tick(app)
            self.assertIn(check, scr.scene(app)["label"])
            self.assertEqual(scr.scene(app)["mode"], "working")
            app.stack.pop()

    def test_back_while_loading_undoes_it_and_never_blocks(self):
        self.board(downloaded=True)
        app = self.app()
        app.screen.sel_id = "wifi"
        app.handle(A)
        self.assertIsInstance(app.screen, DriverScreen)
        app.handle(B)                                          # the load is still running
        self.assertIsInstance(app.screen, MainMenu)
        self.pump(app)
        self.assertEqual(self.driver_calls(), ["wifi driver load %d" % os.getpid(), "wifi driver release"])
        self.assertIsNone(app.wifi_driver["active"])
        self.assertIsInstance(app.screen, MainMenu)

    def test_result_is_shown_then_wifi_opens_and_back_shows_it_again(self):
        self.board(downloaded=True)
        app = self.app()
        self.goto(app, "wifi-direct", done=False)
        self.assertIsInstance(app.screen, DriverScreen)
        self.assertEqual((app.screen.scene(app)["mode"], app.screen.label(app)), ("success", "Wi-Fi driver ready"))
        self.driver_done(app)
        self.assertIsInstance(app.screen, TransportScreen)
        self.press(app, B)
        self.assertIsInstance(app.screen, DriverScreen)
        self.assertEqual(app.screen.kind, "release")
        self.driver_done(app)
        self.assertIsInstance(app.screen, MainMenu)

    def test_leaving_with_a_link_running_does_not_wait(self):
        self.board(downloaded=True)
        app = self.app()
        self.goto(app, "wifi-direct")
        app.status = {"state": "connected"}
        app.pop()
        self.assertIsInstance(app.screen, MainMenu)
        self.assertTrue(app.worker.wait_idle(10))
        self.assertIn("wifi driver release", self.driver_calls())

    def test_failure_says_so_and_wifi_opens_with_the_own_driver(self):
        self.board(downloaded=True)
        with open(self.scenario_path) as f:
            sc = json.load(f)
        sc["wifi driver"] = {"reply": {"loaded": False, "reason": "failed"}}
        self.scenario(sc)
        app = self.app()
        self.goto(app, "wifi-direct")
        self.assertIsInstance(app.screen, MainMenu)
        self.assertIn("did not start", app.dialog.text)
        self.press(app, A)
        self.assertIsInstance(app.screen, TransportScreen)

    def test_wifi_before_the_startup_status_still_loads(self):
        self.board(downloaded=True)
        self.set_status(state="idle")
        app = self.make_app(lang="en")                         # board status not asked / not back yet
        self.goto(app, "wifi-direct", done=False)
        self.assertEqual(self.driver_calls(), ["wifi driver load %d" % os.getpid()])
        self.assertEqual(app.wifi_driver["active"], AV["id"])
        self.board(downloaded=True, active=AV["id"])           # what the backend says from now on
        self.driver_done(app)
        self.assertIsInstance(app.screen, TransportScreen)
        self.press(app, B)
        self.assertIn("wifi driver release", self.driver_calls())

    def test_offer_once_yes_downloads_then_loads(self):
        self.board(downloaded=False)
        app = self.app()
        self.goto(app, "wifi-direct")
        self.assertIsNotNone(app.dialog)
        self.assertIn("improved Wi-Fi driver", app.dialog.text)
        self.press(app, A)
        self.driver_done(app)
        self.assertEqual(self.driver_calls(), ["wifi driver download", "wifi driver load %d" % os.getpid()])
        self.assertEqual(app.screen.__class__.__name__, "TransportScreen")

    def test_offer_no_is_remembered(self):
        self.board(downloaded=False)
        app = self.app()
        self.goto(app, "wifi-direct")
        self.press(app, B)                                     # No
        self.assertEqual(self.driver_calls(), [])
        self.assertEqual(app.screen.__class__.__name__, "TransportScreen")
        self.assertEqual(app.settings.wifi_driver_declined, AV["id"])
        self.press(app, B)
        self.goto(app, "wifi-direct")
        self.assertIsNone(app.dialog)
        self.assertEqual(self.driver_calls(), [])

    def test_original_preference_or_no_package_touches_nothing(self):
        self.board(downloaded=True, pref="original")
        app = self.app()
        self.goto(app, "wifi-direct")
        self.assertEqual(self.driver_calls(), [])
        self.assertEqual(app.screen.__class__.__name__, "TransportScreen")
        self.scenario({"board": {"reply": {"board": {"r36s": False}, "wifi_driver": {
            "firmware": "muos", "soc": "h700", "kernel": "4.9.170", "available": None, "active": None,
            "pref": "auto", "reason": "no_package"}}}})
        app2 = self.app()
        self.goto(app2, "wifi-direct")
        self.assertEqual(self.driver_calls(), [])


if __name__ == "__main__":
    unittest.main()
