#!/usr/bin/env python3
"""Render every main screen at every supported resolution, in both languages, to PNG.

Uses SDL with an offscreen software surface (no display needed) and a fake backend.
Output: /root/gbl/v07/build/previews/<WxH>_<lang>_<scene>.png  (override with argv[1]).
"""
import json
import os
import struct
import sys
import tempfile
import zlib

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
FAKE = os.path.join(APP, "tools", "fake_ptctl.py")

RESOLUTIONS = [(320, 240), (480, 320), (640, 480), (720, 480), (720, 720), (1280, 720), (1920, 1080)]
LANGS = ("en", "es")
WALL = 1700000000.0


def write_png(path, w, h, bgra):
    rows = bytearray()
    for y in range(h):
        row = bgra[y * w * 4:(y + 1) * w * 4]
        rgb = bytearray(w * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\x00" + rgb

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


CONNECTED = {"version": 1, "state": "connected", "transport": "wifi-direct", "role": "host",
             "iface": "p2p-wlan0-0", "local_ip": "192.168.77.1", "peer_ip": "192.168.77.2",
             "peer_name": "Console-Blue", "since": WALL - 754, "rtt_ms": 3.2, "jitter_ms": 0.8,
             "loss_pct": 0.0, "rom_share": False, "message": None, "daemon_pid": None,
             "session_id": "3f9a0c71b2d84e65", "profile": "low_latency", "qos": True,
             "protection": {"applied": True, "suspended": ["rewind_enable", "run_ahead_enabled"],
                            "refused": []}}
PAIRING = dict(CONNECTED, state="pairing", since=None, peer_ip=None, rtt_ms=None, jitter_ms=None,
               loss_pct=None, session_id=None, protection={"applied": False, "suspended": [], "refused": []})
WAITING_USB = dict(PAIRING, state="waiting_usb", transport="usb", role=None, message="msg.waiting_usb")
CONNECTING = dict(CONNECTED, state="connecting", since=None, peer_ip=None, rtt_ms=None,
                  jitter_ms=None, loss_pct=None, transport="hotspot", role="host")
NO_ROOT_CAPS = {"caps": {"reply": {"root": False, "sudo": False, "wifi_p2p": False, "softap": False,
                                   "usb_gadget": False, "usb_host_net": False, "lan": True,
                                   "firmware": "muos", "notes": ["msg.low_memory"]}}}
PERMS_MISSING = {"perms": {"reply": {
    "firmware": "arkos", "version": "2.1", "arch": "aarch64", "retroarch_elf": "ok", "euid": 1000,
    "user": "ark", "net_manager": "NetworkManager", "auth": "none", "wifi_direct": "missing:wpa_cli p2p",
    "softap": "missing:CAP_NET_ADMIN", "usb_gadget": "ok", "ip_config": "missing:ip addr add",
    "qos": "ok", "powersave": "missing:iw set power_save", "cores_dir_access": "ok",
    "default_core_support": "missing:playlist is read-only"}}}
DIAG_RUNNING = {"diag status": {"reply": {"state": "running", "progress": 0.37, "sent": 3700,
                                         "total": 10000, "elapsed_s": 12}}}
DIAG_RESULT = {"min": 1.1, "p50": 3.2, "p95": 6.8, "p99": 9.4, "p999": 14.2, "max": 18.7, "jitter": 0.8,
               "loss": 0.0, "dup": 0, "reorder": 0, "throughput": 4.6, "cpu": 11.5,
               "signal_dbm": -52, "freq_mhz": 5180, "width_mhz": 40}
USB_CAPS = {"root": True, "sudo": False, "wifi_p2p": True, "softap": True, "usb_gadget": True,
            "usb_host_net": True, "lan": True, "firmware": "muos", "notes": []}
USB_ROLES_OK = {"caps": {"reply": dict(USB_CAPS, usb_roles={"receive": True, "transmit": True, "how": "usb_role"})}}
USB_ROLES_NO_TX = {"caps": {"reply": dict(USB_CAPS, usb_roles={"receive": True, "transmit": False, "how": "none"})}}
USB_MUOS_LINK = {"caps": {"reply": dict(
    USB_CAPS, usb_gadget=False, usb_host_net=False,
    usb_muos_link={"available": True, "enabled": True, "cable": "disconnected", "iface": "usb0"},
    usb_roles={"receive": False, "transmit": False, "how": "muos-link"})}}
CORES = ["gpsp_pixeltether_libretro.so", "gambatte_pixeltether_libretro.so"]
USB_RELAY_PROBE = {"diag full": {"reply": {"summary": {
    "udc": "fcc00000.dwc3", "configfs": "mounted", "net_functions": [], "mulink": False, "role_method": "otg_mode",
    "role_path": "fe8a0000.usb2-phy", "vbus_out": False, "vbus_source": "otg_switch", "power_in": False,
    "power_source": "extcon fe8a0000.usb2-phy", "can_receive": True, "can_transmit": True, "can_mulink": False,
    "reason": "ok", "relay": True, "relay_receive": True, "relay_transmit": True, "relay_missing": [],
    "net_gadget_info": "kernel lacks network gadget functions (ECM/NCM/RNDIS) and TUN"}, "raw": "udc: fcc00000.dwc3"}}}
USB_RELAY_STATUS = dict(CONNECTED, transport="usb", role="guest", iface=None, usb_via="relay",
                        local_ip="127.77.0.1", peer_ip="127.77.0.2")


def scenes():
    from ui import screens as S

    def main(app):
        pass

    def main_sel(app):
        app.screen.sel_id = "tools"

    def main_muos(app):
        app.caps_firmware = "muos"                   # muOS has its own Device Link: no Cable tile

    def main_connected(app):
        app.screen.sel_id = "cable"

    def menu_aplan(app):
        app.push(S.ApLanMenu())

    def menu_tools(app):
        app.push(S.ToolsMenu())

    def menu_cores(app):
        app.push(S.CoresMenu())

    def rooms(found, sel=None, joining=None, bands=None):   # v0.8.2 Wi-Fi rooms: the guest's list, floating Pixelthes
        def setup(app):
            app.caps_device_name = "green456"
            app.push(S.TransportScreen("wifi-direct"))
            app.worker.wait_idle()
            sc = app.screen
            sc.mode = "search"
            sc.found = {pid: {"name": n, "addr": "ap:PixelTether-%s-%s" % (n, pid), "seen": 100.0,
                              "band": (bands or {}).get(pid)} for pid, n in found}
            sc.sel_id = ("room:" + sel) if sel else None
            sc.joining = joining
        return setup

    def room_host(asked=False, band=None):       # v0.8.2: the room host waits (Pixelthe looks around)
        def setup(app):
            app.caps_device_name = "blue123"
            if band:
                app.settings.data["wifi_band"] = "5"
            app.push(S.TransportScreen("wifi-direct"))
            app.worker.wait_idle()
            sc = app.screen
            sc.mode, sc.host_since = "host", 99.0
            if asked:
                app.ask(app.tr("wifi.wants_link", name="green456"), lambda: None, yes_no=True)
        return setup

    def room_choice(app):
        app.caps_device_name = "blue123"
        app.push(S.TransportScreen("wifi-direct"))

    def wifi(app):
        app.push(S.TransportScreen("wifi-direct"))

    def wifi_problems(app):
        app.push(S.TransportScreen("wifi-direct"))


    def hotspot(app):
        app.push(S.TransportScreen("hotspot"))
        app.worker.wait_idle()
        sc = app.screen
        sc.mode, sc.action_key = "progress", "tr.waiting"
        sc.reply = {"ssid": "PT-3F9A", "passphrase": "k7Qm-82xz-Rp4D"}

    def status(app):
        app.push(S.StatusScreen())

    def main_end(app):
        app.screen.sel_id = "exit"

    def usb_waiting(app):
        app.push(S.TransportScreen("usb"))
        app.worker.wait_idle()
        sc = app.screen
        sc.mode, sc.action_key, sc.usb_role = "progress", "tr.starting", "otg"

    def pair(app):
        app.push(S.PairScreen())

    def profile(app):
        app.push(S.ProfileScreen())
        app.worker.wait_idle()
        app.screen.current = "turbo"
        app.screen.last = {"profile": "turbo", "applied": ["power_save=off", "tx_queue=high"],
                           "unsupported": ["tx_power"], "failed": [{"name": "rts_threshold", "reason": "busy"}]}

    def profile_turbo(app):
        app.push(S.ProfileScreen())
        app.worker.wait_idle()
        app.ask(app.tr("profile.turbo_confirm"), lambda: None)

    def diag_setup(app):
        app.push(S.DiagScreen())
        app.screen.length = ("count", 100000)
        app.screen.pattern = "cablelink"

    def diag_running(app):
        app.push(S.DiagScreen())

    def diag_result(app):
        app.push(S.DiagScreen())
        app.worker.wait_idle()
        app.screen.mode, app.screen.result = "result", DIAG_RESULT

    def cores_screen(kind, log):
        def setup(app):
            app.push(S.CoresActionScreen(kind))
            app.screen.log = log
        return setup

    def ask_authorize(app):
        app.push(S.CoresActionScreen("install"))
        app.ask(app.tr("cores.authorize", path="/mnt/sdcard/MUOS/core/pixeltether_libretro_cores"),
                lambda: None, yes_no=True)

    def perms(app):
        app.push(S.PermsScreen())

    def language(app):
        app.push(S.LanguageScreen())

    def usb_power(vbus):
        def setup(app):
            app.push(S.TransportScreen("usb"))
            app.worker.wait_idle()
            sc = app.screen
            sc.usb_step = "advanced"
            sc.power, sc._power_ok = {"vbus_out": vbus, "power_in": False, "role": "device"}, True
        return setup

    def usb_diag(app):
        app.push(S.UsbDiagScreen())
        app.worker.wait_idle()

    def usb_roles(app):
        app.push(S.TransportScreen("usb"))
        app.worker.wait_idle()
        app.screen.usb_step = "advanced"

    def usb_choice(app):
        app.push(S.TransportScreen("usb"))

    def usb_otg(role, adapter_here):
        def setup(app):
            app.push(S.TransportScreen("usb"))
            app.worker.wait_idle()
            sc = app.screen
            if role:
                sc.mode, sc.action_key, sc.usb_role = "progress", "tr.starting", role
        return setup

    def usb_transmitting(app):
        app.push(S.TransportScreen("usb"))
        app.worker.wait_idle()
        sc = app.screen
        sc.mode, sc.action_key, sc.usb_role = "progress", "tr.starting", "transmit"

    def controls(app):
        app.start_controls(first_run=True)

    def controls_back(app):
        app.start_controls()
        app.screen.accept = {"kind": "c", "id": 1, "which": None}
        app.screen.step = "back"
        app.screen.same = True

    def dialog(app):
        app.ask(app.tr("disc.confirm"), lambda: None)

    def main_risky(app):                         # v0.8.1: caution badge on the Cable tile (RK3326 legacy port)
        app.board = {"r36s": False, "rk3326_legacy": True, "family": "Anbernic RG351", "port": "legacy"}
        app.screen.sel_id = "cable"

    def cable_popup(key, prefix=None):           # the scared-Pixelthe cable warning popup
        def setup(app):
            text = app.tr(key) + ("\n" + app.tr(prefix) if prefix else "")
            app.ask(text, lambda: None, tone="warn", hints=[("A", "hint.continue"), ("B", "hint.back")],
                    art={"kind": "scared", "t0": 99.8})
        return setup

    def link_mode(sel):                          # v0.8.2: "Connection mode" popup after a Wi-Fi link
        def setup(app):
            app.push(S.LinkModeScreen())
            app.screen.sel_id = "mode:" + sel
        return setup

    def wifi_section(app):                       # v0.8.3: Settings & status > Wi-Fi
        app.push(S.WifiScreen())
        app.worker.wait_idle()
        app.worker.poll()
        app.screen.sel_id = "wifi-scan"

    def wifi_networks(app):
        app.push(S.NetworksScreen())
        app.worker.wait_idle()
        app.worker.poll()
        app.screen.sel_id = "net:1"

    def wifi_keyboard(shown, layout=0):
        def setup(app):
            from ui.keyboard import KeyboardScreen
            app.push(KeyboardScreen(app.tr("wifi.password_for", ssid="Vecino 2.4"), lambda a, t: None,
                                    secret=True, min_len=8))
            kb = app.screen.kb
            kb.text, kb.shown, kb.layout, kb.row, kb.col = "hunter2 x", shown, layout, 2, 3
        return setup

    def wifi_country(app):
        adv = S.WifiAdvancedScreen()
        adv.wc = {"mode": "auto", "manual": None, "learned": "MX"}
        app.push(adv)
        app.push(S.CountryScreen(adv))
        app.screen.sel_id = "cc:MX"

    DRV = {"firmware": "darkos", "soc": "rk3566", "kernel": "5.10.226",
           "chips": {"sdio": ["024c:c821"], "usb": []}, "pref": "auto", "active": None, "reason": None,
           "available": {"id": "darkos-rk3566-5.10.226-rtl8821cs", "name": "rtw88 for RTL8821CS (SDIO)",
                         "status": "tested", "size": 604744, "downloaded": False, "chip": "024c:c821"}}

    def wifi_driver(downloaded):                 # v0.10.12: Wi-Fi > Advanced, the driver the app picked
        def setup(app):
            adv = S.WifiAdvancedScreen()
            adv.wc = {"mode": "auto", "manual": None, "learned": "SV"}
            adv.drv = app.wifi_driver = dict(DRV, available=dict(DRV["available"], downloaded=downloaded))
            app.push(adv)
            app.screen.sel_id = "wifi-driver" if downloaded else "wifi-driver-dl"
        return setup

    def wifi_driver_offer(app):                  # v0.10.12: one yes / no when entering Wi-Fi
        kb = DRV["available"]["size"] // 1024
        app.ask(app.tr("driver.offer", kb=kb), lambda: None, yes_no=True)

    def tools_band(app):                         # v0.8.2 Wi-Fi band (Settings & status > Wi-Fi since v0.8.3)
        app.cores_check = {"needs_repair": False, "cores": {
            "gpsp": {"name": "gpSP", "bundled": "1.0.0", "installed": "1.0.0", "state": "ok", "builtin": True},
            "gambatte": {"name": "Gambatte", "bundled": "1.0.0", "installed": "1.0.0", "state": "ok",
                         "builtin": True}}}
        app.update_info = {"cores": {"gambatte": {"bundled": "1.0.0", "latest": "1.0.1", "name": "Gambatte"}}}
        app.push(S.WifiScreen())
        app.worker.wait_idle()
        app.worker.poll()
        app.screen.sel_id = "wifi-band"

    def cores_offer(app):                        # v0.8.2: core-only update offer
        from ui import update as U
        U.offer(app, {"kind": "cores", "update": True, "latest": "0.8.2", "download_bytes": 491520,
                      "core_updates": [{"core": "gambatte", "name": "Gambatte", "version": "1.0.1"}]})

    def status_idle(app):                        # no link: Pixelthe says hello
        app.push(S.StatusScreen())

    def exit_connected(app):
        app.exit_text = app.tr("exit.remains")
        app.exit_at = app.now() + 99

    inst_ok = [("ok", "cores.installed_ok"), ("kv", "cores.list_installed", ", ".join(CORES)),
               ("warn", "msg.auto_default_unsupported")]
    def splash_at(t):                           # start-up splash (ui/splash.py) t seconds in; the clock is fixed at 100
        def setup(app):
            app.splash_t0 = 100.0 - t
            app.splash_until = app.splash_t0 + 1.4
        return setup

    # -- v0.11 Super Smash Bros. Melee: the patch manager and the pre-launch menu --------------------------------------
    from ui import melee_menu as MM
    from ui import melee_screens as MS
    os.environ.setdefault("PT_MELEE_MODEL", "Preview console")
    ENV_FILE = os.path.join(tempfile.gettempdir(), "pixeltether-preview-melee.env")
    MELEE_NONE = {"melee status": {"reply": {
        "component": "melee", "installed": False, "state": "not_installed", "port": None, "assets_path": None,
        "disc": {"present": False, "names": [], "name": "Melee"}, "tag": None, "orig_known": True, "patch": None,
        "hook": False, "backup": False, "available": None, "update_available": False, "check_error": None}}}
    MELEE_PATCHED = {"melee status": {"reply": {
        "component": "melee", "installed": True, "state": "patched", "tag": "portmaster-20261022-f95da42",
        "orig_known": True, "port": {"root": "/roms/ports", "gamedir": "/roms/ports/melee",
                                     "launcher": "/roms/ports/Melee.sh", "version": "1.0.3"},
        "assets_path": "/roms/ports/melee/assets", "disc": {"present": True, "names": ["Melee.iso"], "name": "Melee"},
        "patch": {"version": "1.0.0", "upstream_tag": "portmaster-20261022-f95da42"}, "hook": True, "backup": True,
        "update_available": True, "check_error": None,
        "available": {"version": "1.0.1", "upstream_tag": "portmaster-20261022-f95da42", "name": "melee",
                      "matches_installed": True}}}}
    MELEE_OUTDATED = {"melee status": {"reply": dict(MELEE_PATCHED["melee status"]["reply"], state="patch_outdated",
                                                      patch=None, hook=False, update_available=False, available=None)}}

    def melee_patch(app):
        app.push(MS.MeleePatchScreen())

    def melee_pre(setup=None):
        def go(app):
            scr = app.start_melee_prelaunch(ENV_FILE)
            if setup:
                setup(app, scr)
        return go

    def melee_sub(cls, setup=None, stop=True):
        def go(app):
            scr = app.start_melee_prelaunch(ENV_FILE)
            scr.countdown.stop()
            sub = cls(scr)
            app.push(sub)
            if setup:
                setup(app, scr, sub)
        return go

    def pre_adaptive(app, scr):
        scr.store.choices["screen"] = "adaptive"          # not saved: the scenes share one settings file
        scr.countdown.stop()

    def pad_events(app, scr, sub):
        for ev in (("cbutton", 0, True), ("cbutton", 10, True), ("caxis", 0, 21000), ("caxis", 1, -30000),
                   ("caxis", 5, 18000)):
            app.feed_raw(ev)

    def cal_events(app, scr, sub):
        for ev in (("caxis", 0, 20000), ("caxis", 1, 9000)):
            app.feed_raw(ev)

    def remap_events(app, scr, sub):
        for ev in (("cbutton", 0, True), ("cbutton", 1, True), ("cbutton", 2, True)):
            app.feed_raw(ev)

    def light_trigger(app, scr, sub):
        scr.store.controls["trigger"] = "light"
        pad_events(app, scr, sub)

    return [("melee_patch_missing", melee_patch, MELEE_NONE, None),
            ("melee_patch_original", melee_patch, None, None),
            ("melee_patch_patched", melee_patch, MELEE_PATCHED, None),
            ("melee_patch_outdated", melee_patch, MELEE_OUTDATED, None),
            ("melee_prelaunch", melee_pre(), None, None),
            ("melee_prelaunch_adaptive", melee_pre(pre_adaptive), None, CONNECTED),
            ("melee_mode_alone", melee_sub(MS.MeleeModeScreen), None, None),
            ("melee_mode_linked", melee_sub(MS.MeleeModeScreen), None, CONNECTED),
            ("melee_mode_phone", melee_sub(MS.MeleeModeScreen), None, dict(CONNECTED, peer_kind="android_host")),
            ("melee_controls", melee_sub(MS.MeleeControlsScreen), None, None),
            ("melee_sticks", melee_sub(MS.MeleeSticksScreen), None, None),
            ("melee_options", melee_sub(MS.MeleeOptionsScreen), None, None),
            ("melee_padtest", melee_sub(MS.MeleePadTestScreen, pad_events), None, None),
            ("melee_padtest_light", melee_sub(MS.MeleePadTestScreen, light_trigger), None, None),
            ("melee_calibrate", melee_sub(MS.MeleeCalibrateScreen, cal_events), None, None),
            ("melee_remap", melee_sub(MS.MeleeRemapScreen, remap_events), None, None),
            ("splash_drop", splash_at(0.2), None, None), ("splash_name", splash_at(0.7), None, None),
            ("splash_done", splash_at(1.3), None, None),
            ("main", main, None, None), ("main_status_selected", main_sel, None, None),
            ("main_end", main_end, None, None),
            ("main_muos", main_muos, None, None),
            ("main_connected", main_connected, None, dict(CONNECTED, device_name="blue123")),
            ("main_waiting", main_connected, None, dict(WAITING_USB, device_name="blue123")),
            ("menu_aplan", menu_aplan, None, None), ("menu_tools", menu_tools, None, None),
            ("menu_cores", menu_cores, None, None),
            ("wifi_direct", wifi, None, None), ("wifi_problems", wifi_problems, NO_ROOT_CAPS, None),
            ("wifi_room_choice", room_choice, None, None),
            ("wifi_room_host", room_host(), None, dict(CONNECTING, role="host")),
            ("wifi_room_host_asked", room_host(True), None, dict(CONNECTING, role="host")),
            ("wifi_rooms_searching", rooms([]), None, None),
            ("wifi_room_found", rooms([("ab12", "blue123")], "ab12"), None, None),
            ("wifi_rooms_found", rooms([("ab12", "blue123"), ("cd34", "red789")], "ab12"), None, None),
            ("wifi_room_joining", rooms([("ab12", "blue123")], "ab12", "ab12"), None, CONNECTING),
            ("wifi_rooms_bands", rooms([("ab12", "blue123"), ("cd34", "red789")], "ab12",
                                       bands={"ab12": "5", "cd34": "2.4"}), None, None),
            ("wifi_room_host_5ghz", room_host(band="5"), None, dict(CONNECTING, role="host", room_band="5")),
            ("wifi_room_host_fallback", room_host(band="5"), None,
             dict(CONNECTING, role="host", room_band="2.4", room_band_note="no_country")),
            ("link_mode_popup", link_mode("low_latency"), None, CONNECTED),
            ("link_mode_turbo", link_mode("turbo"), None, CONNECTED),
            ("tools_band", tools_band, None, None),
            ("wifi_driver", wifi_driver(False), None, None),
            ("wifi_driver_ready", wifi_driver(True), None, None),
            ("wifi_driver_offer", wifi_driver_offer, None, None),
            ("tools_band_no5", tools_band, {"wifi band": {"reply": {"ok": False, "reason": "no_5ghz", "channels": [],
                                                                    "radio_5ghz": False}}}, None),
            ("tools_band_region", tools_band, {"wifi band": {"reply": {"ok": False, "reason": "region",
                                                                       "channels": [], "country": "MX",
                                                                       "radio_5ghz": True}}}, None),
            ("wifi_section", wifi_section, None, None), ("wifi_networks", wifi_networks, None, None),
            ("wifi_keyboard", wifi_keyboard(False), None, None),
            ("wifi_keyboard_shown_123", wifi_keyboard(True, 2), None, None),
            ("wifi_country", wifi_country, None, None),
            ("cores_offer", cores_offer, None, None),
            ("hotspot_progress", hotspot, None, CONNECTING),
            ("usb_waiting", usb_waiting, None, WAITING_USB),
            ("usb_connected", usb_waiting, None, dict(CONNECTED, transport="usb", iface="usb0")), ("pairing", pair, None, PAIRING),
            ("status", status, None, CONNECTED),
            ("optimize", profile, None, CONNECTED), ("optimize_turbo_warning", profile_turbo, None, CONNECTED),
            ("diag_setup", diag_setup, None, CONNECTED),
            ("diag_running", diag_running, DIAG_RUNNING, CONNECTED), ("diag_result", diag_result, None, CONNECTED),
            ("install_cores", cores_screen("install", inst_ok), None, None),
            ("install_dir_not_found", cores_screen("install", [("err", "msg.core_dir_not_found", "")]), None, None),
            ("install_authorize", ask_authorize, None, None),
            ("update_cores", cores_screen("update", [("ok", "cores.updated_ok"),
                                                      ("kv", "cores.list_updated", ", ".join(CORES))]), None, None),
            ("restore_cores", cores_screen("restore", [("ok", "cores.restored_ok")]), None, None),
            ("perms", perms, None, None), ("perms_missing", perms, PERMS_MISSING, None),
            ("language", language, None, None), ("controls", controls, None, None),
            ("usb_cable_choice", usb_choice, USB_ROLES_OK, None),
            ("usb_otg", usb_otg(None, True), USB_ROLES_OK, None),
            ("usb_otg_here_waiting", usb_otg("host", True), USB_ROLES_OK, dict(WAITING_USB, role="host")),
            ("usb_otg_receive", usb_otg("receive", False), USB_ROLES_OK, dict(WAITING_USB, role="receive")),
            ("usb_muos_link", usb_choice, USB_MUOS_LINK, None),
            ("usb_power_on", usb_power(True), USB_ROLES_OK, None),
            ("usb_power_off", usb_power(False), USB_ROLES_OK, None),
            ("usb_power_unknown", usb_power(None), USB_ROLES_OK, None),
            ("usb_diag", usb_diag, None, None),
            ("usb_diag_relay", usb_diag, USB_RELAY_PROBE, None),
            ("status_usb_relay", status, None, USB_RELAY_STATUS),
            ("usb_roles", usb_roles, USB_ROLES_OK, None),
            ("usb_roles_no_transmit", usb_roles, USB_ROLES_NO_TX, None),
            ("usb_roles_transmitting", usb_transmitting, USB_ROLES_OK,
             dict(WAITING_USB, role="transmit")),
            ("controls_back", controls_back, None, None),
            ("main_risky", main_risky, None, None),
            ("cable_popup_rk3326", cable_popup("tr.rk3326_cable_popup"), None, None),
            ("cable_popup_r36s", cable_popup("tr.r36s_cable_popup", "tr.usb_host_only_confirm"), None, None),
            ("cable_popup_otg", cable_popup("tr.usb_otg_warning_dialog"), None, None),
            ("status_idle", status_idle, None, None),
            ("confirm_disconnect", dialog, None, None), ("exit_connected", exit_connected, None, CONNECTED)]


def build_app(lang, setup, scenario, status, tmp):
    from ui.app import App
    from ui.backend import Backend, Worker
    from ui.i18n import I18n
    from ui.settings import Settings
    spath = os.path.join(tmp, "status.json")
    if status:
        with open(spath, "w") as f:
            json.dump(status, f)
    elif os.path.exists(spath):
        os.unlink(spath)
    scn = os.path.join(tmp, "scenario.json")
    with open(scn, "w") as f:
        json.dump(scenario or {}, f)
    os.environ["PT_FAKE_SCENARIO"] = scn
    settings = Settings(os.path.join(tmp, "conf", "settings.json"))
    worker = Worker(Backend([sys.executable, FAKE]))
    app = App(I18n(lang=lang), settings, worker, status_path=spath, clock=lambda: 100.0,
              wall=lambda: WALL)
    setup(app)
    worker.wait_idle()
    worker.stop()
    return app


def main(argv=None):
    from ui import view
    from ui.render import SDLCanvas
    from ui.runner import layout_for
    out = (argv or sys.argv[1:] or ["/root/gbl/v07/build/previews"])[0]
    os.makedirs(out, exist_ok=True)
    n = 0
    with tempfile.TemporaryDirectory() as tmp:
        for w, h in RESOLUTIONS:
            canvas = SDLCanvas(offscreen=(w, h))
            try:
                for lang in LANGS:
                    only = [x for x in os.environ.get("PT_PREVIEW_ONLY", "").split(",") if x]
                    for name, setup, scenario, status in scenes():
                        if only and name not in only:
                            continue
                        app = build_app(lang, setup, scenario, status, tmp)
                        layout = layout_for(app.i18n, *canvas.refresh_size())
                        view.draw(app, canvas, layout)
                        cw, ch, pix = canvas.read_pixels()
                        write_png(os.path.join(out, "%dx%d_%s_%s.png" % (w, h, lang, name)), cw, ch, pix)
                        n += 1
            finally:
                canvas.close()
    print("wrote %d PNGs to %s" % (n, out))


if __name__ == "__main__":
    main()
