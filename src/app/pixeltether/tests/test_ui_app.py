import os
import struct
import unittest

from test_ui_common import UITestCase

from ui import input as inp
from ui import sdl
from ui.screens import MainMenu

ORDER = ["wifi", "cable", "aplan", "tools", "cores", "exit"]
A, B, UP, DOWN = inp.ACCEPT, inp.BACK, inp.UP, inp.DOWN


class MenuNavigation(UITestCase):
    def test_menu_order_and_labels(self):
        app = self.make_app()
        rows = app.screen.rows(app)
        self.assertEqual([r.id for r in rows], ORDER)
        self.assertEqual([r.text for r in rows],
                         ["Wi-Fi", "Cable", "AP & LAN", "Status & diagnostics", "Cores", "Exit"])
        es = self.make_app(lang="es")
        self.assertEqual([r.text for r in es.screen.rows(es)],
                         ["Wi-Fi", "Cable", "AP y LAN", "Diagnóstico y estado", "Instalar cores", "Salir"])

    def test_grid_moves_in_2d_and_wraps(self):
        app = self.make_app()
        app.screen.rows(app)
        L, R = inp.LEFT, inp.RIGHT
        app.handle(DOWN)                   # row 2, same column
        self.assertEqual(app.screen.sel_id, "tools")
        app.handle(DOWN)                   # wraps to row 1
        self.assertEqual(app.screen.sel_id, "wifi")
        app.handle(UP)
        self.assertEqual(app.screen.sel_id, "tools")
        app.handle(R)
        self.assertEqual(app.screen.sel_id, "cores")
        app.handle(R)
        self.assertEqual(app.screen.sel_id, "exit")
        app.handle(R)                      # wraps inside the row
        self.assertEqual(app.screen.sel_id, "tools")
        app.handle(L)
        self.assertEqual(app.screen.sel_id, "exit")
        app.handle(UP)
        self.assertEqual(app.screen.sel_id, "aplan")

    def test_a_opens_and_b_goes_back(self):
        app = self.make_app()
        self.press(app, DOWN, A)                               # Status & diagnostics tile
        self.assertEqual(app.screen.__class__.__name__, "ToolsMenu")
        self.press(app, A)                                     # Connection status (first item)
        self.assertEqual(app.screen.__class__.__name__, "StatusScreen")
        self.press(app, B, B)
        self.assertIsInstance(app.screen, MainMenu)

    def test_b_on_main_menu_opens_exit_prompt_and_b_cancels_it(self):
        app = self.make_app()
        app.handle(B)
        self.assertEqual(app.dialog.kind, "confirm")
        self.assertEqual(app.dialog.text, "Exit PixelTether?")
        app.handle(B)
        self.assertIsNone(app.dialog)
        self.assertFalse(app.quit)

    def test_select_start_combo_opens_exit_prompt_everywhere(self):
        app = self.make_app()
        m = inp.InputMapper(swap_ab=False)
        self.press(app, DOWN, A)                               # USB screen
        for ev in (("cbutton", inp.C_BACK, True), ("cbutton", inp.C_START, True)):
            for act in m.feed(ev, 0):
                app.handle(act)
        self.assertEqual(app.dialog.text, "Exit PixelTether?")

    def test_disabled_items_not_selectable(self):
        self.scenario({"caps": {"reply": {"root": False, "sudo": False, "wifi_p2p": False,
                                          "softap": True, "usb_gadget": True, "lan": True,
                                          "notes": []}}})
        app = self.make_app()
        self.press(app, A)                                     # Wi-Fi Direct
        rows = app.screen.rows(app)
        texts = [r.text for r in rows]
        self.assertIn("This console does not allow network changes (no root access).", texts)
        self.assertIn("Wi-Fi Direct is not supported by this console's Wi-Fi.", texts)
        # the network actions are disabled (cores live only in the Cores tile)
        self.assertEqual([r.id for r in rows if r.selectable], [])
        self.assertEqual(self.calls(), ["caps"])


class LanguageFlow(UITestCase):
    def test_language_screen_applies_immediately(self):
        app = self.make_app()
        self.goto(app, "language")
        self.assertEqual(app.screen.__class__.__name__, "LanguageScreen")
        self.press(app, DOWN, A)                                # Espanol
        self.assertEqual(app.i18n.lang, "es")
        self.assertEqual(app.screen.title(app), "Idioma")
        self.press(app, B, B)
        self.assertEqual(app.screen.rows(app)[-1].text, "Salir")
        self.assertEqual(self.make_app().i18n.lang, "es")


class ExitBehaviour(UITestCase):
    def go_exit(self, app):
        self.press(app, B, A)       # B opens prompt, A confirms

    def test_exit_idle_quits_immediately_without_backend_calls(self):
        app = self.make_app()
        self.go_exit(app)
        self.assertTrue(app.quit)
        self.assertEqual(self.calls(), [])

    def test_exit_connected_shows_notice_then_quits_and_never_disconnects(self):
        self.set_status(state="connected", transport="lan", role="host")
        app = self.make_app()
        self.go_exit(app)
        self.assertEqual(app.dialog.text, "Disconnect the active link?")   # in use for play: asked first
        app.handle(inp.BACK)                                              # No: the link stays
        self.assertFalse(app.quit)
        self.assertEqual(app.exit_text, "Connection will remain active.")
        self.clock.advance(1.0)
        app.tick()
        self.assertFalse(app.quit)
        self.clock.advance(0.6)
        app.tick()
        self.assertTrue(app.quit)
        self.assertFalse([c for c in self.calls() if "disconnect" in c or "stop" in c])
        self.assertEqual(self.calls(), [])

    def test_exit_connected_spanish_notice(self):
        self.set_status(state="connected")
        app = self.make_app(lang="es")
        self.go_exit(app)
        self.assertEqual(app.dialog.text, "¿Desconectar el enlace activo?")
        app.handle(inp.BACK)
        self.assertEqual(app.exit_text, "La conexión seguirá activa.")

    def test_window_close_event_behaves_like_exit(self):
        self.set_status(state="connected")
        app = self.make_app()
        app.handle(inp.QUIT)
        self.assertIsNotNone(app.exit_at)
        self.assertEqual(self.calls(), [])

    def test_exit_menu_item(self):
        app = self.make_app()
        app.screen.sel_id = "exit"
        self.press(app, A)               # Exit tile
        self.assertEqual(app.dialog.kind, "confirm")
        self.press(app, A)
        self.assertTrue(app.quit)

    def test_stale_status_from_dead_daemon_is_not_connected(self):
        self.set_status(state="connected", daemon_pid=2 ** 22 + 12345)
        app = self.make_app()
        self.assertFalse(app.connected)
        self.go_exit(app)
        self.assertTrue(app.quit)


class DisconnectFlow(UITestCase):
    def test_cancel_does_not_call_backend_confirm_does(self):
        app = self.make_app()
        self.goto(app, "disconnect")
        self.assertEqual(app.dialog.kind, "confirm")
        self.press(app, B)
        self.assertEqual(self.calls(), [])
        self.press(app, A, A)              # ask again then confirm
        self.assertEqual(self.calls(), ["disconnect"])
        self.assertEqual(app.dialog.text, "Disconnected. Network settings restored.")

    def test_disconnect_error_is_translated(self):
        self.scenario({"disconnect": {"exit": 1, "reply": {"error": "msg.low_memory"}}})
        app = self.make_app(lang="es")
        self.goto(app, "disconnect")
        self.press(app, A)
        self.assertIn("Poca memoria", app.dialog.text)


class TransportFlows(UITestCase):
    def open(self, app, index):
        self.goto(app, ["wifi-direct", "usb", "hotspot", "lan"][index])

    def advanced(self, app):
        """The manual search / wait rows live under Advanced (the Wi-Fi screen searches by itself)."""
        app.screen.sel_id = "advanced"
        self.press(app, A)

    def test_wifi_direct_scan_select_connect(self):
        app = self.make_app()
        self.open(app, 0)
        self.advanced(app)
        self.assertEqual([r.id for r in app.screen.rows(app) if r.selectable],
                         ["search", "listen"])
        self.press(app, A)                                     # Search consoles
        self.assertEqual(app.screen.mode, "peers")
        peers = [r for r in app.screen.rows(app) if r.id and r.id.startswith("peer:")]
        self.assertEqual(len(peers), 2)
        self.assertIn("Console-Blue", peers[0].text)
        self.press(app, A)                                     # first peer
        calls = self.calls()                                   # (the automatic search ran before Advanced)
        self.assertEqual(calls[0], "caps")
        self.assertEqual(calls[-2:], ["wifi-direct scan", "wifi-direct connect aa:bb:cc:00:11:22"])
        self.assertEqual(app.screen.mode, "progress")

    def test_wifi_direct_listen(self):
        app = self.make_app()
        self.open(app, 0)
        self.advanced(app)
        self.press(app, DOWN, A)
        self.assertEqual(self.calls()[-1], "wifi-direct listen")

    def test_no_peers_found(self):
        self.scenario({"wifi-direct scan": {"reply": {"peers": []}}})
        app = self.make_app()
        self.open(app, 0)
        self.advanced(app)
        self.press(app, A)
        self.assertTrue(any("No consoles found" in r.text for r in app.screen.rows(app)))

    def test_progress_follows_status_file(self):
        app = self.make_app()
        self.open(app, 3)                                      # LAN
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "lan start")
        self.set_status(state="connecting", transport="lan")
        app.refresh_status()
        self.assertTrue(app.screen.spinning(app))
        self.set_status(state="connected", transport="lan", peer_name="Other")
        app.refresh_status()
        rows = app.screen.rows(app)
        self.assertFalse(app.screen.spinning(app))
        self.assertTrue(any(r.text == "Connected." for r in rows))
        self.assertTrue(any(r.id == "open-status" for r in rows))

    def test_error_state_shows_translated_backend_message(self):
        app = self.make_app(lang="es")
        self.open(app, 1)                                      # USB
        self.press(app, A)                                     # USB-C cable: waits for the cable
        self.set_status(state="error", message="msg.peer_not_found")
        app.refresh_status()
        app.tick()
        self.assertTrue(any(r.text == "No se encontró la otra consola." for r in app.screen.rows(app)))

    def test_softap_shows_random_passphrase_from_reply(self):
        self.scenario({"hotspot start": {"reply": {"started": True, "ssid": "PT-AB12", "passphrase": "zx81-qwer-1234"}}})
        app = self.make_app()
        self.open(app, 2)
        self.press(app, A)
        vals = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual(vals["Network name"], "PT-AB12")
        self.assertEqual(vals["Password"], "zx81-qwer-1234")

    def test_start_failure_shows_dialog_and_stays(self):
        self.scenario({"usb start": {"exit": 1, "reply": {"error": "msg.usb_unsupported"}}})
        app = self.make_app()
        self.open(app, 1)
        self.press(app, A)                                     # USB-C cable: starts waiting right away
        self.assertIn("USB networking", app.dialog.text)
        self.assertEqual(app.screen.mode, "menu")
        self.assertEqual(app.screen.usb_step, "choice")

    def test_cancel_in_progress_calls_disconnect_after_confirm(self):
        app = self.make_app()
        self.open(app, 3)
        self.press(app, A)                  # LAN start -> progress view
        self.assertEqual([r.id for r in app.screen.rows(app) if r.selectable], ["cancel"])
        self.press(app, A)                  # "Cancel and disconnect" -> confirmation first
        self.assertEqual(app.dialog.kind, "confirm")
        self.assertEqual(self.calls(), ["caps", "lan start"])
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "disconnect")
        self.assertEqual(app.screen.mode, "menu")


class StatusAndRomShare(UITestCase):
    def test_status_rows(self):
        self.set_status(state="connected", transport="wifi-direct", role="host", local_ip="192.168.77.1",
                        peer_ip="192.168.77.2", peer_name="Blue", since=self.wall - 3725,
                        rtt_ms=3.25, jitter_ms=0.8, loss_pct=0.0)
        app = self.make_app()
        self.goto(app, "status")
        kv = {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}
        self.assertEqual(kv["State"], "Connected")
        self.assertEqual(kv["Role"], "Host")
        self.assertEqual(kv["Local IP"], "192.168.77.1")
        self.assertEqual(kv["Peer IP"], "192.168.77.2")
        self.assertEqual(kv["Time connected"], "01:02:05")
        self.assertEqual(kv["Jitter"], "0.8 ms")
        self.assertEqual(kv["Packet loss"], "0 %")

    def test_status_diag_item_opens_advanced_diagnostics_without_running_it(self):
        app = self.make_app()
        self.goto(app, "status")
        self.press(app, A)
        self.assertEqual(app.screen.__class__.__name__, "DiagScreen")
        self.assertEqual(self.calls(), ["diag status"])        # only a status peek, never a start

    def test_rom_share_toggle_calls_backend(self):
        app = self.make_app()
        self.goto(app, "status")
        self.press(app, DOWN, A)
        self.assertEqual(self.calls(), ["rom-share on"])
        item = [r for r in app.screen.rows(app) if r.id == "rom"][0]
        self.assertTrue(item.text.endswith("ON"))
        self.press(app, A)
        self.assertEqual(self.calls(), ["rom-share on", "rom-share off"])

    def test_rom_share_unsupported_backend_reports_error(self):
        self.scenario({"rom-share": {"exit": 2, "reply": {"error": "msg.unknown_error", "detail": "unknown command"}}})
        app = self.make_app()
        self.goto(app, "status")
        self.press(app, DOWN, A)
        self.assertIn("Something went wrong", app.dialog.text)
        item = [r for r in app.screen.rows(app) if r.id == "rom"][0]
        self.assertTrue(item.text.endswith("OFF"))


class InputMapping(unittest.TestCase):
    def mapper(self, **kw):
        return inp.InputMapper(swap_ab=kw.get("swap_ab", False))

    def test_keyboard(self):
        m = self.mapper()
        self.assertEqual(m.feed(("key", inp.K_RETURN, True), 0), [A])
        self.assertEqual(m.feed(("key", inp.K_SPACE, True), 0), [A])
        self.assertEqual(m.feed(("key", inp.K_ESCAPE, True), 0), [B])
        self.assertEqual(m.feed(("key", inp.K_BACKSPACE, True), 0), [B])
        self.assertEqual(m.feed(("key", inp.K_UP, True), 0), [UP])
        self.assertEqual(m.feed(("key", inp.K_RETURN, False), 0), [])

    def test_controller_a_b_dpad_start(self):
        m = self.mapper()
        self.assertEqual(m.feed(("cbutton", inp.C_A, True), 0), [A])
        self.assertEqual(m.feed(("cbutton", inp.C_B, True), 0), [B])
        self.assertEqual(m.feed(("cbutton", 11, True), 0), [UP])
        self.assertEqual(m.feed(("cbutton", inp.C_START, True), 0), [A])     # START accepts

    def test_select_then_start_is_exit_combo_only_in_that_order(self):
        m = self.mapper()
        m.feed(("cbutton", inp.C_BACK, True), 0)
        self.assertEqual(m.feed(("cbutton", inp.C_START, True), 0), [inp.EXIT_COMBO])
        m.feed(("cbutton", inp.C_BACK, False), 0)
        self.assertEqual(m.feed(("cbutton", inp.C_START, True), 0), [A])

    def test_swap_ab_for_reversed_handheld_mappings(self):
        m = self.mapper(swap_ab=True)
        self.assertEqual(m.feed(("cbutton", inp.C_A, True), 0), [B])
        self.assertEqual(m.feed(("cbutton", inp.C_B, True), 0), [A])

    def test_raw_joystick_fallback_hat_and_axis(self):
        m = self.mapper()
        self.assertEqual(m.feed(("jbutton", 0, True), 0), [A])
        self.assertEqual(m.feed(("jbutton", 1, True), 0), [B])
        self.assertEqual(m.feed(("jhat", 4), 0), [DOWN])
        self.assertEqual(m.feed(("jhat", 0), 0), [])
        self.assertEqual(m.feed(("jaxis", 1, -30000), 0), [UP])
        self.assertEqual(m.feed(("jaxis", 1, -30000), 0), [])               # no retrigger
        self.assertEqual(m.feed(("jaxis", 1, 0), 0), [])

    def test_auto_repeat_while_held(self):
        m = self.mapper()
        m.feed(("cbutton", 12, True), 0.0)
        self.assertEqual(m.tick(0.1), [])
        self.assertEqual(m.tick(0.45), [DOWN])
        self.assertEqual(m.tick(0.50), [])
        self.assertEqual(m.tick(0.60), [DOWN])
        m.feed(("cbutton", 12, False), 0.7)
        self.assertEqual(m.tick(2.0), [])

    def test_quit_event(self):
        self.assertEqual(self.mapper().feed(("quit",), 0), [inp.QUIT])

    def test_decode_raw_sdl_events(self):
        def ev(fmt, *vals):
            return struct.pack(fmt, *vals).ljust(56, b"\0")
        key = ev("<IIIBBHiiH", sdl.EV_KEYDOWN, 0, 1, 1, 0, 0, 0, 13, 0)
        self.assertEqual(inp.decode(key), ("key", 13, True))
        rep = ev("<IIIBBHiiH", sdl.EV_KEYDOWN, 0, 1, 1, 1, 0, 0, 13, 0)
        self.assertIsNone(inp.decode(rep))                                     # OS repeat ignored
        cb = ev("<IIiBB", sdl.EV_CTRLBUTTONDOWN, 0, 0, 0, 1)
        self.assertEqual(inp.decode(cb), ("cbutton", 0, True))
        up = ev("<IIiBB", sdl.EV_CTRLBUTTONUP, 0, 0, 6, 0)
        self.assertEqual(inp.decode(up), ("cbutton", 6, False))
        hat = ev("<IIiBB", sdl.EV_JOYHAT, 0, 0, 0, 8)
        self.assertEqual(inp.decode(hat), ("jhat", 8))
        axis = ev("<IIiBBBBh", sdl.EV_JOYAXIS, 0, 0, 1, 0, 0, 0, -20000)
        self.assertEqual(inp.decode(axis), ("jaxis", 1, -20000))
        self.assertEqual(inp.decode(ev("<I", sdl.EV_QUIT)), ("quit",))


if __name__ == "__main__":
    unittest.main()
