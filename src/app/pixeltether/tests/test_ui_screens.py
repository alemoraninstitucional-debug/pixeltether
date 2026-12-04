"""v0.7 screens: USB waiting, pairing, network optimization, diagnostics, cores actions,
permissions, extended status. Everything runs against tools/fake_ptctl.py."""
import unittest

from test_ui_common import UITestCase

from ui import input as inp
from ui.screens import PairScreen

A, B, UP, DOWN = inp.ACCEPT, inp.BACK, inp.UP, inp.DOWN
IDX = {"usb": 1, "status": 4, "optimize": 5, "diag": 6, "install": 7, "update": 8, "default": 9,
       "restore": 10, "perms": 11}
CORES = ["gpsp_pixeltether_libretro.so", "gambatte_pixeltether_libretro.so"]


class ScreenCase(UITestCase):
    def open(self, app, name):
        self.goto(app, name)

    def texts(self, app):
        return [r.text for r in app.screen.rows(app)]

    def kvs(self, app):
        return {r.label: r.text for r in app.screen.rows(app) if r.kind == "kv"}

    def connected(self, **kw):
        self.set_status(state="connected", transport="lan", role="host", peer_ip="192.168.77.2",
                        local_ip="192.168.77.1", **kw)


class MainMenuV07(ScreenCase):
    def test_exit_keeping_connection_never_disconnects(self):
        self.connected()
        app = self.make_app()
        app.screen.sel_id = "exit"
        self.press(app, A, A)                     # Exit tile, confirm
        self.assertEqual(app.exit_text, "Connection will remain active.")
        self.clock.advance(2.0)
        app.tick()
        self.assertTrue(app.quit)
        self.assertEqual(self.calls(), [])

    def test_menu_items_open_expected_screens(self):
        for name, cls in (("optimize", "ProfileScreen"), ("diag", "DiagScreen"), ("install", "CoresActionScreen"),
                          ("update", "CoresActionScreen"), ("default", "CoresActionScreen"),
                          ("restore", "CoresActionScreen"), ("perms", "PermsScreen")):
            app = self.make_app()
            self.open(app, name)
            self.assertEqual(app.screen.__class__.__name__, cls, name)


class UsbWaiting(ScreenCase):
    def test_waiting_usb_message_both_languages(self):
        for lang, msg in (("en", "Waiting for USB connection..."), ("es", "Esperando conexión USB...")):
            self.set_status(state="idle")
            app = self.make_app(lang=lang)
            self.open(app, "usb")
            app.screen.sel_id = "cable-otg"
            self.press(app, A, DOWN, A)                           # OTG adapter, this console has the other side
            self.assertEqual(self.calls()[-1], "usb start --role receive")
            self.set_status(state="waiting_usb", transport="usb")
            app.refresh_status()
            self.assertIn(msg, self.texts(app))
            self.assertTrue(app.screen.spinning(app))
            self.assertEqual(app.status["state"], "waiting_usb")


class Pairing(ScreenCase):
    def start(self, lang="en"):
        self.set_status(state="pairing", transport="lan", role="host")
        app = self.make_app(lang=lang)
        app.tick()
        self.pump(app)
        return app

    def test_pair_screen_opens_by_itself_and_shows_code(self):
        app = self.start()
        self.assertIsInstance(app.screen, PairScreen)
        self.assertIn("4   8   2   7", self.texts(app))
        self.assertEqual([r.id for r in app.screen.rows(app) if r.selectable], ["confirm", "reject"])
        self.assertEqual(self.calls(), ["pair status"])
        app.tick()                                                # no second push
        self.assertEqual(len(app.stack), 2)

    def test_confirm_calls_pair_confirm_and_waits_for_peer(self):
        app = self.start()
        self.press(app, A)
        self.assertIn("pair confirm", self.calls())
        self.assertIn("You confirmed. Waiting for the other console...", self.texts(app))
        self.assertEqual([r.id for r in app.screen.rows(app) if r.selectable], ["reject"])

    def test_reject_calls_pair_reject_and_reports(self):
        app = self.start()
        self.press(app, DOWN, A)
        self.assertIn("pair reject", self.calls())
        self.assertEqual(app.dialog.text, "Pairing was rejected.")

    def test_timeout_and_version_mismatch_and_peer_reject_messages(self):
        for key, en, es in (("msg.pair_timeout", "Pairing timed out. Try again.",
                             "Se agotó el tiempo del emparejamiento. Inténtalo de nuevo."),
                            ("msg.pair_rejected", "Pairing was rejected.", "Emparejamiento rechazado."),
                            ("msg.version_mismatch", "The other console uses an incompatible PixelTether version.",
                             "La otra consola usa una versión de PixelTether incompatible.")):
            for lang, want in (("en", en), ("es", es)):
                app = self.start(lang)
                self.set_status(state="error", message=key)
                app.refresh_status()
                self.assertIn(want, self.texts(app))
                self.press(app, A)                                # Close
                self.assertEqual(app.screen.__class__.__name__, "MainMenu")

    def test_connected_after_pairing(self):
        app = self.start()
        self.connected()
        app.refresh_status()
        self.assertIn("Connected.", self.texts(app))

    def test_code_from_status_file_fallback(self):
        self.scenario({"pair status": {"reply": {"state": "pending"}}})
        self.set_status(state="pairing", pair_code="0042")
        app = self.make_app()
        app.tick()
        self.pump(app)
        self.assertIn("0   0   4   2", self.texts(app))

    def test_auto_accepted_transport_still_shows_code(self):
        self.scenario({"pair status": {"reply": {"state": "pending", "code": "1234", "auto": True}}})
        self.set_status(state="pairing", transport="usb")
        app = self.make_app()
        app.tick()
        self.pump(app)
        self.assertIn("1   2   3   4", self.texts(app))
        self.assertIn("This connection is already authenticated.", self.texts(app))


class NetworkOptimization(ScreenCase):
    def test_lists_profiles_translated(self):
        app = self.make_app()
        self.open(app, "optimize")
        self.assertEqual(self.calls(), ["profile get"])
        items = [r.text for r in app.screen.rows(app) if r.kind == "item"]
        self.assertEqual(items, ["Normal  *", "Low Latency", "Experimental Turbo", "Automatic"])
        app = self.make_app(lang="es")
        self.open(app, "optimize")
        items = [r.text for r in app.screen.rows(app) if r.kind == "item"]
        self.assertEqual(items, ["Normal  *", "Baja latencia", "Turbo experimental", "Automático"])

    def test_set_profile_shows_applied_unsupported_failed(self):
        self.scenario({"profile set": {"reply": {"profile": "low_latency", "applied": ["a=1"],
                                                 "unsupported": ["tx_power"], "failed": ["rts"]}}})
        app = self.make_app()
        self.open(app, "optimize")
        self.press(app, DOWN, A)
        self.assertEqual(self.calls()[-1], "profile set low_latency")
        kv = self.kvs(app)
        self.assertEqual((kv["Applied"], kv["Unsupported"], kv["Failed"]), ("a=1", "tx_power", "rts"))
        self.assertIn("Some network settings could not be applied.", self.texts(app))
        self.assertEqual(kv["Current profile"], "Low Latency")

    def test_turbo_warns_and_needs_confirmation(self):
        app = self.make_app()
        self.open(app, "optimize")
        self.assertIn("Experimental Turbo uses more power.", self.texts(app))
        self.press(app, DOWN, DOWN, A)
        self.assertEqual(app.dialog.kind, "confirm")
        self.assertIn("uses more power", app.dialog.text)
        self.press(app, B)
        self.assertEqual(self.calls(), ["profile get"])
        self.press(app, A, A)
        self.assertEqual(self.calls()[-1], "profile set turbo")

    def test_refused_while_game_session_active(self):
        self.scenario({"profile set": {"exit": 1, "reply": {"error": "msg.session_active"}}})
        app = self.make_app()
        self.open(app, "optimize")
        self.press(app, DOWN, A)
        self.assertEqual(app.dialog.text, "A game session is active.")
        self.press(app, A)
        self.assertFalse([r for r in app.screen.rows(app) if r.selectable])
        self.assertTrue(any("cannot be changed" in t for t in self.texts(app)))

    def test_locked_from_profile_get(self):
        self.scenario({"profile get": {"reply": {"profile": "auto", "session_active": True}}})
        app = self.make_app(lang="es")
        self.open(app, "optimize")
        self.assertFalse([r for r in app.screen.rows(app) if r.selectable])
        self.assertTrue(any("sesión de juego activa" in t for t in self.texts(app)))


class Diagnostics(ScreenCase):
    def test_never_started_automatically(self):
        self.connected()
        app = self.make_app()
        self.open(app, "diag")
        self.pump(app)
        self.clock.advance(30)
        self.pump(app)
        self.assertEqual(set(self.calls()), {"diag status"})

    def test_setup_options(self):
        self.connected()
        app = self.make_app()
        self.open(app, "diag")
        t = self.texts(app)
        for s in ("(*) 400 packets", "( ) 10,000 packets", "( ) 100,000 packets", "( ) 1,000,000 packets",
                  "( ) 10 seconds", "( ) 60 seconds", "( ) 5 minutes", "(*) 60 Hz controls",
                  "( ) Cable Link intensive", "( ) ROM transfer", "( ) Savestate transfer", "( ) Bidirectional"):
            self.assertIn(s, t)
        app = self.make_app(lang="es")
        self.open(app, "diag")
        self.assertIn("( ) 10.000 paquetes", self.texts(app))
        self.assertIn("( ) Transferencia de savestate", self.texts(app))

    def test_start_disabled_without_connection(self):
        app = self.make_app()
        self.open(app, "diag")
        start = [r for r in app.screen.rows(app) if r.id == "start"][0]
        self.assertFalse(start.selectable)
        self.assertIn("Not connected.", self.texts(app))

    def test_choose_count_pattern_and_start(self):
        self.connected()
        app = self.make_app()
        self.open(app, "diag")
        self.press(app, DOWN, A)                                 # 10,000 packets (D-pad + A)
        self.press(app, *([DOWN] * 7 + [A]))                     # ... Cable Link intensive
        self.assertEqual(app.screen.length, ("count", 10000))
        self.assertEqual(app.screen.pattern, "cablelink")
        app.screen.sel_id = "start"
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "diag --count 10000 --pattern cablelink")
        self.assertEqual(app.screen.mode, "running")

    def test_duration_start(self):
        self.connected()
        app = self.make_app()
        self.open(app, "diag")
        app.screen.sel_id = "secs:60"
        self.press(app, A)
        app.screen.sel_id = "pat:bidir"
        self.press(app, A)
        app.screen.sel_id = "start"
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "diag --seconds 60 --pattern bidir")

    def test_progress_then_results_with_all_fields(self):
        self.connected()
        app = self.make_app()
        self.open(app, "diag")
        app.screen.sel_id = "start"
        self.press(app, A)
        self.scenario({"diag status": {"reply": {"state": "running", "progress": 0.37, "sent": 148,
                                                  "total": 400, "elapsed_s": 12}}})
        self.clock.advance(1.0)
        self.pump(app)
        self.pump(app)
        kv = self.kvs(app)
        self.assertEqual(kv["Progress"], "37 %")
        self.assertEqual(kv["Packets"], "148 / 400")
        self.assertEqual([r.id for r in app.screen.rows(app) if r.selectable], ["cancel"])
        self.scenario({})
        self.clock.advance(1.0)
        self.pump(app)
        self.pump(app)
        self.assertEqual(app.screen.mode, "result")
        kv = self.kvs(app)
        for label in ("Minimum", "Median", "95th percentile", "99th percentile", "99.9th percentile", "Maximum",
                      "Jitter", "Loss", "Duplicates", "Reordering", "Throughput", "CPU", "Signal",
                      "Frequency", "Channel width"):
            self.assertIn(label, kv)
        self.assertEqual(kv["Median"], "3.2 ms")
        self.assertEqual(kv["Signal"], "-52 dBm")
        self.assertEqual(kv["Frequency"], "5180 MHz")

    def test_cancel_calls_diag_cancel(self):
        self.connected()
        self.scenario({"diag status": {"reply": {"state": "running", "progress": 0.1}}})
        app = self.make_app()
        self.open(app, "diag")
        self.pump(app)
        self.assertEqual(app.screen.mode, "running")
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "diag cancel")
        self.assertEqual(app.dialog.text, "Diagnostics cancelled.")
        self.assertEqual(app.screen.mode, "setup")

    def test_result_without_optional_wifi_fields(self):
        self.connected()
        self.scenario({"diag status": {"reply": {"state": "done", "result": {"p50": 2.0}}}})
        app = self.make_app()
        self.open(app, "diag")
        app.screen.mode = "running"
        self.clock.advance(2)
        self.pump(app)
        self.pump(app)
        kv = self.kvs(app)
        self.assertNotIn("Signal", kv)
        self.assertEqual(kv["Median"], "2 ms")
        self.assertEqual(kv["Minimum"], "-")

    def test_backend_error_on_start_is_shown(self):
        self.connected()
        self.scenario({"diag": {"exit": 1, "reply": {"error": "msg.not_connected"}}})
        app = self.make_app()
        self.open(app, "diag")
        app.screen.sel_id = "start"
        self.press(app, A)
        self.assertEqual(app.dialog.text, "Not connected.")


class CoresActions(ScreenCase):
    def test_install_works_without_peer_and_never_asks_for_default(self):
        app = self.make_app()                                    # idle: no peer
        self.open(app, "install")
        self.assertEqual(self.calls(), [])
        self.press(app, A)
        self.assertEqual(self.calls(), ["cores install"])        # the backend assigns defaults itself
        self.assertIsNone(app.dialog)
        self.assertIn("Cores installed.", self.texts(app))

    def test_default_assigned_lines_only_when_reported(self):
        cases = [
            ({"installed": CORES, "default_assigned": True, "default_systems": ["gba", "gb"]},
             ["Set as default for: GBA, GB"], []),
            ({"installed": CORES, "default_assigned": True, "default_systems": ["gba"]},
             ["Asignado como predeterminado para: GBA"], []),
            ({"installed": CORES, "default_assigned": False, "default_reason": "replaced_in_place"}, [], ["default"]),
            ({"installed": CORES, "default_assigned": False, "default_reason": "already_assigned"}, [], ["default"]),
            ({"installed": CORES, "default_assigned": False, "default_reason": "needs_authorization"},
             ["Default cores were not set: authorization is needed."], []),
            ({"installed": CORES, "default_assigned": False, "default_reason": "failed:readonly"},
             ["Default cores could not be set."], []),
            ({"installed": CORES, "overlay_active": True, "boot_hook": True},
             ["Cores overlay is active.", "Startup hook installed."], ["default"]),
            ({"installed": CORES}, [], ["default", "overlay"]),
        ]
        for i, (reply, want, absent) in enumerate(cases):
            lang = "es" if i == 1 else "en"
            self.scenario({"cores install": {"reply": reply}})
            app = self.make_app(lang=lang)
            self.open(app, "install")
            self.press(app, A)
            self.assertIsNone(app.dialog)
            texts = self.texts(app)
            for w in want:
                self.assertIn(w, texts, (i, texts))
            for frag in absent:
                self.assertFalse([t for t in texts if frag in t.lower()], (i, texts))

    def test_core_dir_not_found_verbatim(self):
        self.scenario({"cores install": {"exit": 1, "reply": {"error": "msg.core_dir_not_found"}}})
        for lang, msg in (("en", "Core directory not found."), ("es", "Directorio de cores no encontrado.")):
            app = self.make_app(lang=lang)
            self.open(app, "install")
            self.press(app, A)
            self.assertIn(msg, self.texts(app))
            self.assertIsNone(app.dialog)

    def test_auto_default_unsupported_verbatim_from_error(self):
        self.scenario({"cores set-default": {"exit": 1, "reply": {"error": "msg.auto_default_unsupported"}}})
        app = self.make_app(lang="es")
        self.open(app, "default")
        self.press(app, A)
        self.assertIn("Configuración automática no compatible con este sistema operativo.", self.texts(app))

    def test_needs_authorization_asks_with_path_then_retries(self):
        self.scenario({
            "cores install": {"exit": 1, "reply": {"needs_authorization": "/mnt/x/core"}},
            "cores install --authorize /mnt/x/core": {"reply": {"installed": CORES, "default_supported": False}}})
        app = self.make_app()
        self.open(app, "install")
        self.press(app, A)
        self.assertIn("/mnt/x/core", app.dialog.text)
        self.assertTrue(app.dialog.yes_no)
        self.assertEqual(self.calls(), ["cores install"])
        self.press(app, A)
        self.assertEqual(self.calls(), ["cores install", "cores install --authorize /mnt/x/core"])
        self.assertIn("Cores installed.", self.texts(app))

    def test_authorization_refused_calls_nothing_more(self):
        self.scenario({"cores install": {"exit": 1, "reply": {"needs_authorization": "/mnt/x/core"}}})
        app = self.make_app()
        self.open(app, "install")
        self.press(app, A, B)
        self.assertEqual(self.calls(), ["cores install"])
        self.assertIn("Cancelled.", self.texts(app))

    def test_update_and_set_default_and_restore_commands(self):
        app = self.make_app()
        self.open(app, "update")
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "cores update")
        self.assertIn("Cores updated.", self.texts(app))
        self.press(app, B)
        self.open(app, "default")
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "cores set-default")
        self.press(app, B)
        self.open(app, "restore")
        self.press(app, A)
        self.assertEqual(app.dialog.kind, "confirm")
        self.assertEqual(self.calls()[-1], "cores set-default")  # nothing yet: asks first
        self.press(app, A)
        self.assertEqual(self.calls()[-1], "cores restore")
        self.assertIn("Original cores restored.", self.texts(app))


class Permissions(ScreenCase):
    MISSING = {"perms": {"reply": {
        "firmware": "arkos", "version": "2.1", "arch": "aarch64", "retroarch_elf": "ok", "euid": 1000,
        "user": "ark", "net_manager": "NetworkManager", "auth": "none", "wifi_direct": "missing:wpa_cli p2p",
        "softap": "ok", "usb_gadget": "ok", "ip_config": "ok", "qos": "ok", "powersave": "ok",
        "cores_dir_access": "missing:not writable", "default_core_support": "ok"}}}

    def test_all_ok_report(self):
        app = self.make_app()
        self.open(app, "perms")
        self.assertEqual(self.calls(), ["perms"])
        kv = self.kvs(app)
        for label in ("Firmware", "Version", "Architecture", "RetroArch executable", "Effective user",
                      "Network manager", "Permission mechanism", "Passwordless sudo", "Wi-Fi Direct", "SoftAP",
                      "USB Gadget", "IP permissions", "QoS", "Power-save control", "Cores directory access",
                      "Default core support"):
            self.assertIn(label, kv)
        self.assertEqual(kv["Effective user"], "root (uid 0)")
        self.assertEqual(kv["Wi-Fi Direct"], "OK")
        self.assertIn("Everything needed is available.", self.texts(app))

    def test_missing_items_are_explained(self):
        self.scenario(self.MISSING)
        app = self.make_app()
        self.open(app, "perms")
        kv = self.kvs(app)
        self.assertEqual(kv["Wi-Fi Direct"], "Missing")
        self.assertEqual(kv["Permission mechanism"], "none")
        t = self.texts(app)
        self.assertTrue(any(s.startswith("Missing: wpa_cli p2p. Needs permission to control the Wi-Fi") for s in t))
        self.assertTrue(any(s.startswith("Missing: not writable. Needs write permission") for s in t))
        self.assertTrue(any("Needs root, PortMaster's esudo" in s for s in t))
        self.assertNotIn("Everything needed is available.", t)

    def test_missing_items_spanish(self):
        self.scenario(self.MISSING)
        app = self.make_app(lang="es")
        self.open(app, "perms")
        self.assertEqual(self.kvs(app)["Wi-Fi Direct"], "Falta")
        self.assertTrue(any(s.startswith("Falta: wpa_cli p2p. Necesita permiso") for s in self.texts(app)))

    def test_check_again_runs_perms_again(self):
        app = self.make_app()
        self.open(app, "perms")
        self.scenario(self.MISSING)
        self.press(app, A)
        self.assertEqual(self.calls(), ["perms", "perms"])
        self.assertEqual(self.kvs(app)["Wi-Fi Direct"], "Missing")

    def test_dpad_scrolls_when_only_one_action(self):
        app = self.make_app()
        self.open(app, "perms")
        self.assertEqual(len([r for r in app.screen.rows(app) if r.selectable]), 1)
        self.press(app, DOWN, DOWN)
        self.assertEqual(app.screen.scroll, 2)
        self.press(app, UP)
        self.assertEqual(app.screen.scroll, 1)
        self.press(app, A)                                       # action still works while scrolled
        self.assertEqual(self.calls(), ["perms", "perms"])


class StatusV07(ScreenCase):
    def test_profile_protection_and_short_session_id(self):
        self.connected(profile="turbo", session_id="0123456789abcdef",
                       protection={"applied": True, "suspended": ["rewind_enable"], "refused": []})
        app = self.make_app()
        self.open(app, "status")
        kv = self.kvs(app)
        self.assertEqual(kv["Profile"], "Experimental Turbo")
        self.assertEqual(kv["Session"], "01234567")
        self.assertEqual(kv["Cable Link protection"], "Active")
        self.assertEqual(kv["Suspended settings"], "rewind_enable")
        self.assertIn("Cable Link protection enabled.", self.texts(app))
        self.assertNotIn("0123456789abcdef", " ".join(self.texts(app) + list(kv.values())))

    def test_refused_protection_and_spanish(self):
        self.connected(profile="auto", session_id="aaaabbbbccccdddd",
                       protection={"applied": False, "suspended": [], "refused": ["savestate_auto_load"]})
        app = self.make_app(lang="es")
        self.open(app, "status")
        kv = self.kvs(app)
        self.assertEqual(kv["Perfil"], "Automático")
        self.assertEqual(kv["Protección Cable Link"], "Inactiva")
        self.assertEqual(kv["Ajustes rechazados"], "savestate_auto_load")
        self.assertIn("La protección Cable Link rechazó algunos ajustes.", self.texts(app))

    def test_status_without_new_fields(self):
        app = self.make_app()
        self.open(app, "status")
        kv = self.kvs(app)
        self.assertEqual((kv["Profile"], kv["Session"]), ("-", "-"))
        self.assertEqual(kv["Cable Link protection"], "Inactive")


if __name__ == "__main__":
    unittest.main()
