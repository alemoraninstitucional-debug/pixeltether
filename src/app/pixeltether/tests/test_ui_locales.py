import json
import os
import re
import string
import unittest

from test_ui_common import APP

from ui import font


def load(code):
    with open(os.path.join(APP, "locales", code + ".json"), encoding="utf-8") as f:
        return json.load(f)


class LocaleTests(unittest.TestCase):
    def test_key_parity(self):
        en, es = load("en"), load("es")
        self.assertEqual(sorted(set(en) - set(es)), [], "keys missing in es.json")
        self.assertEqual(sorted(set(es) - set(en)), [], "keys missing in en.json")

    def test_no_empty_values_and_placeholders_match(self):
        en, es = load("en"), load("es")
        fmt = string.Formatter()
        for k in en:
            self.assertTrue(en[k].strip() and es[k].strip(), k)
            a = {f for _, f, _, _ in fmt.parse(en[k]) if f}
            b = {f for _, f, _, _ in fmt.parse(es[k]) if f}
            self.assertEqual(a, b, "placeholder mismatch in " + k)

    def test_backend_message_keys_present(self):
        for code in ("en", "es"):
            t = load(code)
            for k in ("msg.no_root", "msg.p2p_unsupported", "msg.peer_not_found", "msg.connected",
                      "msg.disconnected", "msg.low_memory"):
                self.assertIn(k, t)

    def test_every_key_used_in_code_exists(self):
        used = set()
        ui_dir = os.path.join(APP, "ui")
        pat = re.compile(r"""(?:\btr|\.tr|\.msg|_key\s*=|\bkey\s*=)\(?\s*["']([a-z_\-]+\.[a-z_\-.]+)["']""")
        pat2 = re.compile(r"""["']((?:menu|hint|common|state|transport|role|tr|status|cores|lang|disc|exit|msg|app|profile|diag|perms|pair|cable)\.[a-z_\-]+)["']""")
        for name in os.listdir(ui_dir):
            if name.endswith(".py") and name != "font_data.py":
                with open(os.path.join(ui_dir, name), encoding="utf-8") as f:
                    src = f.read()
                used |= set(pat.findall(src)) | set(pat2.findall(src))
        # dynamic keys built as prefix + value
        dynamic = {"state." + s for s in ("idle", "searching", "connecting", "connected", "error")}
        dynamic |= {"transport." + s for s in ("wifi-direct", "usb", "hotspot", "lan")}
        dynamic |= {"role.host", "role.guest"}
        dynamic |= {"profile." + s for s in ("normal", "low_latency", "turbo", "auto")}
        dynamic |= {"perms.auth." + s for s in ("root", "esudo", "sudo-n", "none")}
        dynamic |= {"state.pairing", "state.waiting_usb"}
        en = load("en")
        missing = sorted(k for k in (used | dynamic) if k not in en)
        self.assertEqual(missing, [])

    def test_branding_and_no_trademarks(self):
        en, es = load("en"), load("es")
        self.assertEqual(en["app.title"], "PixelTether")
        self.assertEqual(en["app.tagline"], "Plug & Play & Transfer")
        bad = re.compile(r"nintendo|game\s*boy|gameboy|\badvance\b|color|\bds\b", re.I)
        for table in (en, es):
            for k, v in table.items():
                self.assertIsNone(bad.search(v), "%s: %s" % (k, v))
        for table in (en, es):
            for k, v in table.items():   # GBA etc. only as nominative compatibility text
                if re.search(r"GB|GBA|GBC", v):
                    self.assertTrue(k.startswith("cores.") or k == "app.compat", k)
        for name in os.listdir(os.path.join(APP, "ui")):
            if name.endswith(".py") and name != "font_data.py":
                with open(os.path.join(APP, "ui", name), encoding="utf-8") as f:
                    src = f.read()
                self.assertIsNone(re.search(r"nintendo|game\s*boy", src, re.I), name)

    def test_spanish_required_menu_text_and_font_coverage(self):
        for code in ("en", "es"):
            for k, v in load(code).items():
                for ch in v:
                    self.assertTrue(font.supported(ch), "%s/%s has unsupported %r" % (code, k, ch))
        for ch in "áéíóúñüÁÉÍÓÚÑ¿¡":
            self.assertTrue(font.supported(ch), ch)

    def test_exit_notice_text(self):
        self.assertEqual(load("en")["exit.remains"], "Connection will remain active.")
        self.assertEqual(load("es")["exit.remains"], "La conexión seguirá activa.")

    ORDER = ["menu.wifi_direct", "menu.usb", "menu.hotspot", "menu.lan", "menu.status", "menu.optimize",
             "menu.diag", "cores.menu_install", "menu.update_cores", "menu.default_cores",
             "menu.restore_cores", "menu.perms", "menu.language", "menu.disconnect", "menu.exit"]

    def test_menu_labels(self):
        en, es = load("en"), load("es")
        self.assertEqual([en[k] for k in self.ORDER],
                         ["Wi-Fi Direct", "USB Direct", "SoftAP", "LAN connection", "Connection status",
                          "Network optimization", "Advanced diagnostics", "Install GBA and GB/GBC cores",
                          "Update cores", "Set default cores", "Restore original cores",
                          "Permissions and Compatibility", "Language", "Disconnect", "Exit keeping connection"])
        self.assertEqual(es["cores.menu_install"], "Instalar cores de GBA y GBC/GB")
        self.assertEqual(es["menu.perms"], "Permisos y compatibilidad")
        self.assertEqual(len(self.ORDER), 15)

    def test_main_menu_class_matches_locale_order(self):
        from ui.screens import MainMenu
        self.assertEqual([k for _, k in MainMenu.ITEMS], self.ORDER)

    def test_required_exact_strings(self):
        en, es = load("en"), load("es")
        pairs = {
            "msg.connection_not_found": ("Connection not found.", "Conexión no encontrada."),
            "msg.low_memory_cablelink": ("Insufficient memory for replicated Cable Link.",
                                         "Memoria insuficiente para iniciar Cable Link replicado."),
            "msg.core_dir_not_found": ("Core directory not found.", "Directorio de cores no encontrado."),
            "msg.auto_default_unsupported": ("Automatic configuration is not supported on this firmware.",
                                             "Configuración automática no compatible con este sistema operativo."),
            "cable.protection_on": ("Cable Link protection enabled.", "Protección Cable Link activada."),
            "cable.unavailable": ("This function is unavailable during Cable Link.",
                                  "Esta función no está disponible durante Cable Link."),
            "cable.disconnected": ("Cable Link disconnected. Normal controls restored.",
                                   "Cable Link desconectado. Funciones normales restauradas."),
            "msg.waiting_usb": ("Waiting for USB connection...", "Esperando conexión USB..."),
            "cores.ask_default": ("Would you like to set these cores as default?",
                                  "¿Deseas establecer estos cores como predeterminados?"),
        }
        for k, (e, s) in pairs.items():
            self.assertEqual((en[k], es[k]), (e, s), k)

    def test_contract_section9_keys_present(self):
        for code in ("en", "es"):
            t = load(code)
            for k in ("version_mismatch", "pair_rejected", "pair_timeout", "core_dir_not_found",
                      "auto_default_unsupported", "core_load_failed", "abi_incompatible",
                      "protection_refused", "waiting_usb", "diag_cancelled", "profile_partial"):
                self.assertIn("msg." + k, t)

    def test_spanish_is_not_mixed_with_english_or_old_core_name(self):
        es = load("es")
        for k, v in es.items():
            self.assertNotRegex(v, r"(?i)n[uú]cleo", k)
        for k in ("menu.perms", "menu.diag", "profile.turbo", "profile.low_latency", "diag.pat_input60"):
            self.assertNotRegex(es[k], r"\b(and|Permissions|Advanced|Low|Latency|controls)\b", k)

    def test_profile_names(self):
        en = load("en")
        self.assertEqual([en["profile." + p] for p in ("normal", "low_latency", "turbo", "auto")],
                         ["Normal", "Low Latency", "Experimental Turbo", "Automatic"])


if __name__ == "__main__":
    unittest.main()
