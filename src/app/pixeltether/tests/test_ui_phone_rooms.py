"""UI tests for Android phone rooms in the Wi-Fi room list (EN + ES labels, server-first ordering,
layout at every resolution, and 4-digit pairing code screen when joining a phone room)."""
import json
import os
import unittest

from test_ui_common import APP, UITestCase
from test_ui_layout import RESOLUTIONS, check_canvas

from ui import input as inp
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import TransportScreen

A, B = inp.ACCEPT, inp.BACK


class PhoneRoomListUI(UITestCase):
    PEERS = [
        {"addr": "ap:PixelTether-Alpha-aaaa", "name": "Alpha", "id": "aaaa", "kind": "console", "band": "2.4"},
        {"addr": "ap:DIRECT-PT-ZetaPhone", "name": "ZetaPhone", "kind": "server", "band": "2.4"},
    ]

    def open_search(self, lang="en", peers=None):
        self.scenario({"wifi-direct scan": {"reply": {"peers": self.PEERS if peers is None else peers,
                                                      "self_id": "bbbb", "radio_5ghz": True}}})
        app = self.make_app(lang=lang)
        scr = TransportScreen("wifi-direct")
        app.push(scr)
        self.pump(app)
        scr.sel_id = "room-search"
        app.handle(A)
        self.pump(app)
        self.pump(app)
        return app, scr

    def test_phone_room_label_and_order_en_and_es(self):
        for lang, want_server, want_console in (
                ("en", "Join ZetaPhone (Android server)  2.4 GHz", "Join Alpha  2.4 GHz"),
                ("es", "Unirse a ZetaPhone (Servidor Android)  2.4 GHz", "Unirse a Alpha  2.4 GHz")):
            app, scr = self.open_search(lang=lang)
            items = [r for r in scr.rows(app) if r.kind == "item"]
            self.assertEqual([r.text for r in items], [want_server, want_console], lang)
            self.assertEqual(scr.sel_id, items[0].id, "phone room is listed and selected first")

    def test_phone_room_without_band_badge(self):
        peers = [{"addr": "ap:DIRECT-PT-Pixel8", "name": "Pixel8", "kind": "server"}]
        for lang, want in (("en", "Join Pixel8 (Android server)"), ("es", "Unirse a Pixel8 (Servidor Android)")):
            app, scr = self.open_search(lang=lang, peers=peers)
            items = [r.text for r in scr.rows(app) if r.kind == "item"]
            self.assertEqual(items, [want], lang)

    def test_locale_keys_exact(self):
        for code, want in (("en", "Android server"), ("es", "Servidor Android")):
            with open(os.path.join(APP, "locales", code + ".json"), encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["wifi.server"], want)

    def test_layout_all_resolutions(self):
        for lang in ("en", "es"):
            app, _scr = self.open_search(lang=lang)
            for w, h in RESOLUTIONS + [(640, 480), (320, 240)]:
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "phone room %s %dx%d" % (lang, w, h))

    def test_joining_phone_room_shows_pairing_code_screen(self):
        app, scr = self.open_search(lang="en")
        self.scenario({
            "wifi-direct connect": {"reply": {"started": True}},
            "pair status": {"reply": {"state": "pending", "code": "4827", "local_confirmed": True,
                                      "authenticated": True, "seconds_left": 115, "error": None}},
        })
        app.handle(A)                                      # join the phone room (first item)
        self.pump(app)
        self.assertIsNotNone(scr.joining)
        self.set_status(state="pairing", transport="wifi-direct", role="guest", peer_name="ZetaPhone",
                        peer_kind="android_host", pair_code="4827",
                        pair={"state": "pending", "code": "4827", "local_confirmed": True, "authenticated": True})
        app.refresh_status()
        app.tick()
        self.pump(app)
        self.assertEqual(type(app.screen).__name__, "PairScreen")
        self.assertEqual(app.screen.code(app), "4827")
        texts = [r.text for r in app.screen.rows(app) if r.text]
        self.assertIn("4   8   2   7", texts)


if __name__ == "__main__":
    unittest.main()
