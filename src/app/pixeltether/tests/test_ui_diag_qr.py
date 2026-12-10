"""UI tests for Diagnostics -> Upload to internet? -> QR code to GitHub Discussions."""
import os
import unittest
import urllib.parse

from test_ui_common import APP, UITestCase
from test_ui_layout import RESOLUTIONS, check_canvas

from ui import input as inp
from ui import qr as qr_mod
from ui import view
from ui.render import RecordCanvas
from ui.runner import layout_for
from ui.screens import DiagQrScreen

A, B = inp.ACCEPT, inp.BACK

SAMPLE_DIAG_RAW = """Anonymised: MAC/IP/SSID/serial/host removed. Safe to share.
##### device
model: Anbernic RG35XX H
uname: Linux secret-box 4.9.170 #1 SMP aarch64
firmware: id=muos version=2410.1 cores_dir=/opt/muos/share/core
hostname: secret-box

##### wifi
iface wlan0 driver=8821cs ids=0x024c:0xb821 modalias=sdio:c00v024CdB821 phy=phy0
verdict: AP=True P2P-GO=False P2P-client=False stack=wpa_supplicant wpa_ctrl=socket AP+STA=False country=ES

##### software
  gpsp_pixeltether_libretro.so size=100000 sha256=252bc182ae53 pixeltether=yes

##### pixeltether
app version: 0.9.0
-- /home/alice/pixeltether.log (last 50)
12:00:01 ERROR wifi failed on ssid="PrivateNet" ip 192.168.1.99 mac dc:a6:32:12:34:56
"""


class DiagUploadFlowTests(UITestCase):
    def _setup_diag(self, online, lang="en"):
        self.scenario({
            "diag full": {"reply": {
                "summary": {"udc": "5100000.udc", "configfs": "mounted", "net_functions": ["ecm"],
                            "can_receive": True},
                "wifi": {"ap": True, "p2p": False, "stack": "wpa_supplicant"},
                "raw": SAMPLE_DIAG_RAW,
            }},
            "diag online": {"reply": {"online": online}},
        })
        app = self.make_app(lang=lang)
        self.goto(app, "usbdiag")
        return app

    def test_no_upload_question_without_internet(self):
        app = self._setup_diag(online=False, lang="en")
        app.screen.sel_id = "save"
        self.press(app, A)
        self.assertIsNotNone(app.dialog)
        self.assertEqual(app.dialog.kind, "info")
        self.assertIn("pixeltether-diag.txt", app.dialog.text)
        self.press(app, A)                                      # dismiss saved notice
        self.assertIsNone(app.dialog, "must not ask to upload without internet")
        self.assertEqual(type(app.screen).__name__, "UsbDiagScreen")

    def test_upload_question_with_internet_and_qr_screen(self):
        for lang, want_ask, want_cap in (
                ("en",
                 "Upload this diagnostics to the internet to help compatibility with other consoles? "
                 "A QR code will open a pre-filled post in the PixelTether Diagnostics discussions.",
                 "Scan with your phone (you need a GitHub account)"),
                ("es",
                 "¿Subir este diagnóstico a internet para ayudar a la compatibilidad con otras consolas? "
                 "Un código QR abrirá una publicación prellenada en las discusiones de Diagnósticos de PixelTether.",
                 "Escanea con tu celular (necesitas una cuenta de GitHub)")):
            app = self._setup_diag(online=True, lang=lang)
            app.screen.sel_id = "save"
            self.press(app, A)                                  # save file
            self.assertEqual(app.dialog.kind, "info")
            self.press(app, A)                                  # dismiss saved notice -> upload question
            self.assertIsNotNone(app.dialog, lang)
            self.assertEqual(app.dialog.kind, "confirm")
            self.assertEqual(app.dialog.text, want_ask)
            # No closes dialog and stays on UsbDiagScreen
            self.press(app, B)
            self.assertIsNone(app.dialog)
            self.assertEqual(type(app.screen).__name__, "UsbDiagScreen")
            # Save again and press Yes -> DiagQrScreen
            app.screen.sel_id = "save"
            self.press(app, A)
            self.press(app, A)                                  # dismiss saved -> ask
            self.assertEqual(app.dialog.kind, "confirm")
            self.press(app, A)                                  # Yes -> QR screen
            self.assertIsNone(app.dialog)
            self.assertEqual(type(app.screen).__name__, "DiagQrScreen")
            self.assertIsNotNone(app.screen.qr)
            url = app.screen.url
            self.assertLessEqual(len(url.encode("utf-8")), 2300)
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            self.assertEqual(qs["category"], ["diagnosticos"])
            self.assertIn("Anbernic RG35XX H", qs["title"][0])
            for leak in ("secret-box", "PrivateNet", "192.168.1.99", "dc:a6:32:12:34:56", "alice"):
                self.assertNotIn(leak, qs["body"][0])
            # Draw at 320x240 and 640x480
            for w, h in ((320, 240), (640, 480)):
                L = layout_for(app.i18n, w, h)
                c = RecordCanvas(w, h)
                view.draw(app, c, L)
                check_canvas(self, c, L, "diag qr %s %dx%d" % (lang, w, h))
                white_rects = [o for o in c.ops if o[0] == "rect" and o[5] == qr_mod.WHITE]
                black_rects = [o for o in c.ops if o[0] == "rect" and o[5] == qr_mod.BLACK]
                self.assertEqual(len(white_rects), 1, "one white quiet-zone square")
                self.assertTrue(black_rects, "black QR modules drawn")
                joined = " ".join(o[3] for o in c.texts())
                self.assertIn(want_cap.split()[0], joined)
            # B closes QR screen back to UsbDiagScreen
            self.press(app, B)
            self.assertEqual(type(app.screen).__name__, "UsbDiagScreen")

    def test_qr_screen_draws_all_resolutions_and_max_url_and_bad_url_never_crashes(self):
        app = self.make_app(lang="en")
        # Max-length ~2300-byte URL
        long_url = ("https://github.com/alemoraninstitucional-debug/pixeltether/discussions/new"
                    "?category=diagnosticos&title=Diagnostics&body=" + ("a" * 2180))
        self.assertLessEqual(len(long_url.encode("utf-8")), 2300)
        app.push(DiagQrScreen(long_url))
        self.assertIsNotNone(app.screen.qr)
        for w, h in RESOLUTIONS:
            L = layout_for(app.i18n, w, h)
            c = RecordCanvas(w, h)
            view.draw(app, c, L)
            check_canvas(self, c, L, "diag qr long %dx%d" % (w, h))
            white = [o for o in c.ops if o[0] == "rect" and o[5] == qr_mod.WHITE]
            self.assertEqual(len(white), 1, "max URL QR fits at %dx%d" % (w, h))
        # Unencodable URL (too long for QR v40) -> error message, never crashes
        app.push(DiagQrScreen("https://example.com/" + "x" * 4000))
        self.assertIsNone(app.screen.qr)
        for w, h in ((320, 240), (640, 480)):
            L = layout_for(app.i18n, w, h)
            c = RecordCanvas(w, h)
            view.draw(app, c, L)
            check_canvas(self, c, L, "diag qr error %dx%d" % (w, h))
            joined = " ".join(o[3] for o in c.texts())
            self.assertIn("QR", joined)

    def test_vendored_qrcodegen_license_present(self):
        root = os.path.abspath(os.path.join(APP, "..", "..", ".."))
        lic = os.path.join(root, "licenses", "qrcodegen-MIT.txt")
        self.assertTrue(os.path.isfile(lic), lic)
        with open(lic, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("Project Nayuki", txt)
        self.assertIn("MIT License", txt)


if __name__ == "__main__":
    unittest.main()
