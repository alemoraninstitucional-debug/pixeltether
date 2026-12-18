"""USB relay (net_usbrelay): diagnostics rows, verdict, status transport line, TAP-only peer message."""
import unittest

from test_ui_common import UITestCase

from ui.screens import StatusScreen

DARKOS = {"udc": "fcc00000.dwc3", "configfs": "mounted", "net_functions": [], "mulink": False,
          "role_method": "otg_mode", "role_path": "fe8a0000.usb2-phy", "vbus_out": False, "vbus_source": "otg_switch",
          "power_in": False, "power_source": "extcon fe8a0000.usb2-phy", "can_receive": True, "can_transmit": True,
          "can_mulink": False, "reason": "ok", "relay": True, "relay_receive": True, "relay_transmit": True,
          "relay_missing": [], "net_gadget_info": "kernel lacks network gadget functions (ECM/NCM/RNDIS) and TUN"}


class Relay(UITestCase):
    def diag(self, lang, summary):
        self.scenario({"diag full": {"reply": {"summary": summary, "raw": "x"}}})
        app = self.make_app(lang=lang)
        self.goto(app, "usbdiag")
        return [(r.text, r.tone) for r in app.screen.rows(app) if r.kind == "text" and not r.text.startswith(("OK Cores", "NO Cores"))]

    def test_diag_relay_row_and_net_row_is_only_information(self):
        for lang, net, relay, verdict in (
                ("en", "? Net: missing (not needed)", "OK USB relay: RECEIVE, GIVE POWER",
                 "This console can RECEIVE, GIVE POWER, use the USB relay."),
                ("es", "? Red: falta (no hace falta)", "OK Relé USB: RECIBIR, DAR ENERGÍA",
                 "Esta consola puede RECIBIR, DAR ENERGÍA, usar el relé USB.")):
            rows = self.diag(lang, DARKOS)
            texts = [r[0] for r in rows]
            self.assertIn(net, texts)
            self.assertIn(relay, texts)
            self.assertEqual(texts[-1], verdict)
            self.assertIsNone(dict(rows)[net])                      # neutral, not a warning
            self.assertIsNone(dict(rows)["? " + ("Device Link: no" if lang == "en" else "Device Link: no")])

    def test_without_relay_the_missing_net_gadget_still_warns(self):
        s = dict(DARKOS, relay=False, relay_receive=False, relay_transmit=False, can_receive=False,
                 can_transmit=False, reason="kernel lacks network gadget functions (ECM/NCM/RNDIS) and TUN")
        rows = dict(self.diag("en", s))
        self.assertEqual(rows["NO Net: missing"], "warn")
        self.assertEqual(rows["NO USB relay: no"], "warn")

    def test_status_shows_the_usb_transport(self):
        for lang, label, val in (("en", "USB mode", "USB relay (speed not yet measured)"),
                                 ("es", "Modo USB", "Relé USB (velocidad sin medir)")):
            self.set_status(state="connected", transport="usb", role="guest", usb_via="relay",
                            local_ip="127.77.0.1", peer_ip="127.77.0.2")
            app = self.make_app(lang=lang)
            app.push(StatusScreen())
            kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
            self.assertEqual(kv[label], val)
        for via, val in (("ecm", "USB network (ECM/NCM)"), ("mulink", "PixelTether Device Link")):
            self.set_status(state="connected", transport="usb", role="host", usb_via=via)
            app = self.make_app()
            app.push(StatusScreen())
            kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
            self.assertEqual(kv["USB mode"], val)

    def test_no_transport_line_for_wifi_or_muos_link(self):
        for st in ({"transport": "wifi-direct", "role": "host"},
                   {"transport": "usb", "role": "host", "usb_via": "muos-link"}):
            self.set_status(state="connected", **st)
            app = self.make_app()
            app.push(StatusScreen())
            kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
            self.assertNotIn("USB mode", kv)

    def test_muos_native_verdict_not_a_red_no(self):
        for lang, want in (("en", "muOS Device Link handles the cable (enable it in muOS network settings)."),
                           ("es", "El Device Link de muOS se encarga del cable (actívalo en los ajustes de red de muOS).")):
            s = dict(DARKOS, can_receive=False, can_transmit=False, relay=False, muos_native=True, reason="muos_native")
            rows = self.diag(lang, s)
            self.assertEqual(rows[-1], (want, "ok"))

    def test_wifi_verdict_row(self):
        for wifi, want, tone in (({"ap": True, "p2p": False, "stack": "NetworkManager"}, "OK Wi-Fi: AP yes, P2P no, NetworkManager", "ok"),
                                 ({"ap": False, "p2p": False, "stack": None}, "NO Wi-Fi: AP no, P2P no, none", "warn"),
                                 ({"ap": None, "p2p": None, "stack": "connmand"}, "? Wi-Fi: AP unknown, P2P unknown, connmand", None)):
            self.scenario({"diag full": {"reply": {"summary": DARKOS, "wifi": wifi, "raw": "x"}}})
            app = self.make_app()
            self.goto(app, "usbdiag")
            rows = [(r.text, r.tone) for r in app.screen.rows(app) if r.kind == "text" and not r.text.startswith(("OK Cores", "NO Cores"))]
            self.assertEqual(rows[-1], (want, tone))
            self.assertEqual([r.id for r in app.screen.rows(app) if r.kind == "item"], ["save", "again"])

    def test_menu_name(self):
        for lang, want in (("en", "Diagnostics"), ("es", "Diagnóstico")):
            app = self.make_app(lang=lang)
            self.assertEqual(app.tr("menu.usb_diag"), want)
            self.assertIn(app.tr("usbdiag.save"), ("Save full report", "Guardar informe completo"))

    def test_tap_only_peer_message(self):
        for lang, want in (("en", "only offers the muOS Device Link"), ("es", "solo ofrece el Device Link de muOS")):
            app = self.make_app(lang=lang)
            self.assertIn(want, app.msg("msg.usb_peer_tap_only"))


if __name__ == "__main__":
    unittest.main()
