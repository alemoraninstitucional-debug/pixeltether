"""No Wi-Fi adapter (R36S: no built-in Wi-Fi, a USB adapter goes in the OTG port): a clear message, and the
adapter plugged in while the Wi-Fi screen is open is picked up by itself (cheap sysfs listing every 2 s)."""
import os
import unittest
from unittest import mock

from test_ui_common import UITestCase

from ui.screens import TransportScreen

CAPS = {"root": True, "sudo": False, "wifi_p2p": False, "wifi_direct_mode": "none", "softap": False,
        "usb_gadget": True, "usb_host_net": True, "lan": False, "notes": ["msg.no_wifi_adapter"],
        "wifi_adapter": False}


class NoAdapter(UITestCase):
    def setUp(self):
        UITestCase.setUp(self)
        self.sysroot = os.path.join(self.tmp, "sys")
        os.makedirs(os.path.join(self.sysroot, "class", "net", "lo"))
        p = mock.patch.dict(os.environ, {"PT_UI_SYS_ROOT": self.sysroot})
        p.start()
        self.addCleanup(p.stop)

    def open_wifi(self, lang="en"):
        app = self.make_app(lang=lang)
        app.push(TransportScreen("wifi-direct"))
        self.pump(app)
        return app

    def texts(self, app):
        return [r.text for r in app.screen.rows(app) if r.text]

    def test_message_both_languages(self):
        for lang, msg in (("en", "No Wi-Fi adapter found. Plug a USB Wi-Fi adapter into the OTG port."),
                          ("es", "No se encontró ningún adaptador Wi-Fi. Conecta un adaptador Wi-Fi USB en el puerto OTG.")):
            self.scenario({"caps": {"reply": CAPS}})
            app = self.open_wifi(lang)
            self.assertIn(msg, self.texts(app))
            self.assertNotIn(app.tr("msg.p2p_unsupported"), self.texts(app), "not the generic unsupported text")
            self.assertEqual(app.screen.mode, "menu")

    def test_adapter_plugged_in_is_detected_and_the_search_goes_on(self):
        self.scenario({"caps": {"reply": CAPS}})
        app = self.open_wifi()
        n = self.calls(keep_info=True).count("caps")
        self.clock.advance(2.1)
        self.pump(app)
        self.assertEqual(self.calls(keep_info=True).count("caps"), n, "no adapter: no capability reads")
        os.makedirs(os.path.join(self.sysroot, "class", "net", "wlan0", "wireless"))
        self.scenario({"caps": {"reply": dict(CAPS, wifi_adapter=True, wifi_p2p=True, wifi_direct_mode="ap",
                                              notes=[])}})
        self.clock.advance(2.1)
        self.pump(app)
        self.pump(app)
        self.assertEqual(self.calls(keep_info=True).count("caps"), n + 1, "caps read again once")
        self.assertTrue(app.screen.caps.get("wifi_adapter"))
        self.assertEqual(app.screen.mode, "menu", "the room choice is ready")
        self.assertTrue([r for r in app.screen.rows(app) if r.id == "room-create"][0].enabled)
        self.assertNotIn(app.tr("msg.no_wifi_adapter"), self.texts(app))


if __name__ == "__main__":
    unittest.main()
