"""Application state machine (no SDL here: driven by abstract input actions)."""
import os
import time

from . import backend as backend_mod
from . import input as inp
from . import log as ptlog
from . import update
from .pad import Pad
from .screens import MainMenu, PairScreen

log = ptlog.get("app")

EXIT_NOTICE_SECONDS = 1.5
EXIT_TEARDOWN_SECONDS = 40.0
STATUS_POLL_SECONDS = 1.0
LIVE_STATES = ("connected", "connecting", "searching", "pairing", "waiting_usb")
WIFI_TRANSPORTS = ("wifi-direct", "hotspot", "lan")     # the connection-mode popup: Wi-Fi links only, never USB


class Dialog(object):
    def __init__(self, kind, text, on_yes=None, yes_no=False, on_no=None, tone=None, hints=None, art=None,
                 on_close=None):
        self.kind = kind            # 'confirm' | 'info'
        self.text = text
        self.on_yes = on_yes
        self.yes_no = yes_no        # footer says Yes / No instead of Confirm / Cancel
        self.on_no = on_no
        self.tone = tone            # "warn": safety warning (highlighted text)
        self.hints = hints          # footer hints [(button, key)] instead of the defaults
        self.art = art              # optional illustration above the text, a scene dict ({"kind": "buddy"})
        self.on_close = on_close    # info dialog: called when dismissed (A or B)


class App(object):
    def __init__(self, i18n, settings, worker, status_path=None, clock=None, wall=None, pad=None):
        self.i18n = i18n
        self.settings = settings
        self.worker = worker
        self.pad = pad if pad is not None else Pad()
        self.pad.load(settings.controls)
        self.status_path = status_path
        self._clock = clock or time.monotonic
        self._wall = wall or time.time
        self.stack = [MainMenu()]
        self.board = None           # backend `board` (board.info()): R36S / RK3326 legacy-port facts
        self.wifi_driver = None     # backend `wifi driver` status (v0.10.12): downloadable Wi-Fi driver for this console
        self._board_asked = False
        self.dialog = None
        self.quit = False
        self.exit_at = None
        self.exit_text = None
        self.status = {"state": "idle"}
        self._next_status = 0.0
        self._pair_open = False
        self.exit_code = 0                  # update.RESTART_EXIT after an update: the launcher starts us again
        self.update_declined = set()        # versions the user said "later" to (this session only)
        self.update_offered = False         # the automatic check offers at most once per launch
        self.update_auto_done = False
        self.update_auto_result = None
        self.pending_update = None
        self._post_update = update.take_flag()
        self._status_seen = False           # the first status read (a link that already existed) asks nothing
        self._mode_pending = None           # a Wi-Fi link just came up: offer the connection mode once
        self._mode_asked = None
        self._core_repair_names = None      # installed cores whose file is gone (found at launch): offer repair once
        self._core_repair_offered = False
        self._wifi_repair_pending = False   # Wi-Fi blocked/off at launch (not by user): offer repair once
        self._wifi_repair_offered = False
        self._pending_teardown = 0          # in-flight wifi-direct restore / disconnect from leaving a screen
        self._quit_when_teardown_done = False
        self.splash_t0 = None               # start-up splash (ui/splash.py): only the real launcher starts it
        self.splash_until = None
        self.prelaunch = None               # the Melee pre-launch screen when the app runs only to show that menu
        self.refresh_status()

    # -- Melee pre-launch mode (ui/melee_screens.py): the app is the menu shown before the game starts ----------------
    def start_melee_prelaunch(self, env_file, store=None, rng=None):
        from .melee_screens import MeleePrelaunchScreen
        scr = MeleePrelaunchScreen(env_file, store=store, rng=rng)
        self.prelaunch = scr
        self.stack = [scr]
        self._sync_keys()
        scr.on_enter(self)
        return scr

    def feed_raw(self, ev, which=None):
        """Every decoded pad event, before the mapper turns it into actions: the pad test, the stick calibration and
        the button remap read the pad itself; in the pre-launch menu any event stops the auto-start countdown."""
        if ev is None or ev[0] in ("quit", "resize", "device"):
            return
        if self.prelaunch is not None:
            self.prelaunch.touch(self)
        fn = getattr(self.screen, "on_raw", None)
        if fn:
            fn(self, ev, which)

    def start_splash(self):
        from . import splash
        self.splash_t0 = self.now()
        self.splash_until = self.splash_t0 + splash.DURATION

    def splash_active(self):
        if self.splash_until is not None and self.now() >= self.splash_until:
            self.splash_until = None
        return self.splash_until is not None

    # -- helpers ----------------------------------------------------------------------
    def tr(self, key, **kw):
        return self.i18n.tr(key, **kw)

    def now(self):
        return self._clock()

    def wall(self):
        return self._wall()

    @property
    def screen(self):
        return self.stack[-1]

    def msg(self, key):
        """Translate a backend message key; unknown keys degrade to a readable form."""
        if key and self.i18n.has(key):
            return self.tr(key)
        return self.tr("msg.unknown", code=key or "?")

    USB_DETAILS = {   # backend detail strings that have a translation
        "kernel lacks network gadget functions (ECM/NCM/RNDIS) and TUN": "usbdetail.no_netgadget_tun",
        "kernel lacks network gadget functions (ECM/NCM/RNDIS)": "usbdetail.no_netgadget",
    }

    def error_text(self, res):
        text = self.msg(res.error or "msg.unknown_error")
        if res.detail:
            det = str(res.detail).strip()
            key = self.USB_DETAILS.get(det)
            text += " (" + (self.tr(key) if key else det[:120]) + ")"
        return text

    def _sync_keys(self):
        self.pad.raw_keys = bool(getattr(self.screen, "keyboard", False))

    def push(self, screen):
        self.stack.append(screen)
        log.info("screen push: %s (depth %d)", type(screen).__name__, len(self.stack))
        self._sync_keys()
        screen.on_enter(self)

    def pop(self):
        if len(self.stack) > 1:
            gone = self.stack.pop()
            if hasattr(gone, "on_leave"):
                gone.on_leave(self)
            log.info("screen pop: %s -> %s (depth %d)", type(gone).__name__,
                     type(self.stack[-1]).__name__, len(self.stack))
            self._sync_keys()

    def ask(self, text, on_yes, yes_no=False, on_no=None, tone=None, hints=None, art=None):
        log.info("dialog confirm: %s", ptlog.clip(text))
        self.dialog = Dialog("confirm", text, on_yes, yes_no, on_no, tone=tone, hints=hints, art=art)

    def info(self, text, on_close=None):
        log.info("dialog info: %s", ptlog.clip(text))
        self.dialog = Dialog("info", text, on_close=on_close)

    @property
    def is_muos(self):
        """muOS (own Device Link: no Cable tile). From the backend's caps once loaded, else the launch env
        (CFW_NAME / PIXELTETHER_FIRMWARE), so it also works when the PortMaster zip is run on muOS."""
        fw = getattr(self, "caps_firmware", None)
        if not fw:
            fw = os.environ.get("PIXELTETHER_FIRMWARE") or os.environ.get("CFW_NAME") or ""
        return "muos" in str(fw).lower()

    def other_language(self):
        langs = list(self.i18n.LANGS)
        return langs[(langs.index(self.i18n.lang) + 1) % len(langs)]

    def toggle_language(self):
        self.set_language(self.other_language())

    def set_language(self, lang):
        self.i18n.set_language(lang)
        log.info("language set: %s", lang)
        if not self.settings.set_language(lang):
            self.info(self.tr("msg.settings_not_saved"))

    @property
    def device_name(self):
        """This console's network name (status first, else the last `caps` reply); None when unknown."""
        n = self.status.get("device_name") or getattr(self, "caps_device_name", None)
        return str(n) if n else None

    def set_controls(self, controls):
        """Persist a calibration ({"mode": "custom"|"default", ...}) and apply it now."""
        self.pad.load(controls)
        log.info("controls set: %s", ptlog.clip(controls))
        if not self.settings.set_controls(controls):
            self.info(self.tr("msg.settings_not_saved"))

    def start_controls(self, first_run=False):
        from .screens import ControlsScreen
        if not isinstance(self.screen, ControlsScreen):
            self.push(ControlsScreen(first_run))

    # -- status -----------------------------------------------------------------------
    def refresh_status(self):
        st = backend_mod.read_status(self.status_path) or {}
        state = st.get("state") or "idle"
        pid = st.get("daemon_pid")
        if state in LIVE_STATES and pid and not backend_mod.pid_alive(pid):
            state = "idle"                       # stale file from a dead daemon
        st = dict(st)
        st["state"] = state
        if st.get("state") != self.status.get("state"):
            log.info("link state: %s -> %s%s", self.status.get("state"), st["state"],
                     (" error=" + ptlog.clip(st.get("error"))) if st.get("error") else "")
            if st["state"] == "connected" and self._status_seen and st.get("transport") in WIFI_TRANSPORTS:
                key = (st.get("transport"), st.get("peer_ip"), st.get("since"))
                if key != self._mode_asked:
                    self._mode_pending = key
        if st["state"] != "connected":
            self._mode_pending = None
        self._status_seen = True
        self.status = st
        self._next_status = self.now() + STATUS_POLL_SECONDS

    @property
    def connected(self):
        return self.status.get("state") == "connected"

    def _watch_link_mode(self):
        """Both consoles are linked over Wi-Fi: the "Connection mode" popup (Normal / Optimized / Turbo), once
        per link, when nothing else is on screen. Each console chooses for itself."""
        if not self._mode_pending or self.dialog or self.screen.busy:
            return
        if isinstance(self.screen, PairScreen) or self.exit_at is not None:
            return
        from .screens import LinkModeScreen
        self._mode_asked, self._mode_pending = self._mode_pending, None
        if not isinstance(self.screen, LinkModeScreen):
            log.info("wifi link up (%s): connection mode offered", self._mode_asked[0])
            self.push(LinkModeScreen())

    def _watch_usb_warning(self):
        """status.usb_warning (e.g. msg.usb_both_powered): one warn dialog per occurrence."""
        w = self.status.get("usb_warning")
        if not w:
            self._usb_warned = None
        elif w != getattr(self, "_usb_warned", None) and not self.dialog:
            self._usb_warned = w
            self.info(self.msg(w))

    def _watch_pairing(self):
        """Open the pairing screen once each time the link enters the `pairing` state."""
        hold = getattr(self.screen, "hold_pair_screen", None)
        if self.status.get("state") == "pairing" and hold and hold(self):
            return                       # automatic Wi-Fi link: consent already given, it pairs by itself
        if self.status.get("state") == "pairing":
            if not self._pair_open:
                self._pair_open = True
                if not isinstance(self.screen, PairScreen):
                    self.push(PairScreen())
        else:
            self._pair_open = False

    # -- exit -------------------------------------------------------------------------
    def request_exit(self):
        """Main menu Exit / B there: "Exit PixelTether?"; an established link stays for play."""
        if self.exit_at is None and not (self.dialog and self.dialog.kind == "confirm"):
            self.ask(self.tr("exit.confirm"), lambda: self.do_exit(teardown=False))

    def do_exit(self, teardown=True):
        """Close the UI. Start+Select, main menu Exit and window close (teardown=False): an established link
        stays for play (linkd keeps it alive, user request 2026-12-11: Start+Select no longer undoes it); an
        attempt that is not linked yet is still closed and the Wi-Fi restored. teardown=True (closing the link
        too) is only used by callers that ask for it."""
        if self.exit_at is not None:
            return
        if self.prelaunch is not None:          # Start+Select / closing the window in the Melee menu: back to Ports
            self.prelaunch.finish(self, "back")
            return
        self.refresh_status()
        if self.connected:
            if teardown:
                self._exit_after(["disconnect"])
            else:
                self._exit_keep()
            return
        wifi_open = any(getattr(s, "kind", None) == "wifi-direct" for s in self.stack)
        busy = (self.status.get("state") or "idle") in ("searching", "connecting", "pairing", "waiting_usb") or \
            any(getattr(s, "cc_active", False) for s in self.stack)
        if wifi_open:
            self._exit_after(["wifi-direct", "restore"])
        elif busy:
            self._exit_after(["disconnect"])
        elif self._pending_teardown > 0:
            self.exit_text = self.tr("exit.closing")
            self.exit_at = self.now() + EXIT_TEARDOWN_SECONDS
            self._quit_when_teardown_done = True
        else:
            self.quit = True

    def restart_for_update(self, version):
        """A new version is installed: show a short notice, then exit with RESTART_EXIT (the launcher
        starts the app once more)."""
        log.info("restart after update to %s (exit code %d)", version, update.RESTART_EXIT)
        self.exit_code = update.RESTART_EXIT
        self.exit_text = self.tr("update.restarting", version=version)
        self.exit_at = self.now() + EXIT_NOTICE_SECONDS

    def _exit_keep(self):
        self.exit_text = self.tr("exit.remains")
        self.exit_at = self.now() + EXIT_NOTICE_SECONDS

    def _exit_after(self, args):
        """Tear the attempt / link down, then quit (at the latest after EXIT_TEARDOWN_SECONDS)."""
        log.info("exit: %s first", " ".join(args))
        for s in self.stack:
            if hasattr(s, "_auto_token"):
                s._auto_token += 1
            if hasattr(s, "cc_active"):
                s.cc_active = False
        self.exit_text = self.tr("exit.closing")
        self.exit_at = self.now() + EXIT_TEARDOWN_SECONDS

        def done(res):
            self.quit = True
        self.worker.submit(args, done, EXIT_TEARDOWN_SECONDS)

    # -- input ------------------------------------------------------------------------
    def handle(self, action):
        if self.exit_at is not None or self.quit:
            return
        if self.splash_active() and action != inp.QUIT:    # any button skips the splash, and only that
            self.splash_until = None
            return
        log.debug("input: %s (screen %s%s)", action, type(self.screen).__name__,
                  ", dialog" if self.dialog else "")
        if self.prelaunch is not None:
            self.prelaunch.touch(self)
        if action == inp.QUIT:
            self.dialog = None
            self.do_exit(teardown=False)
            return
        if action == inp.CAPTURE:
            if self.pad.capturing and not self.dialog:
                self.screen.on_capture(self, self.pad.last_capture)
            return
        if action == inp.EXIT_COMBO:
            self.dialog = None
            self.do_exit(teardown=False)        # Start+Select: no question; an established link stays for play
            return
        kb = bool(getattr(self.screen, "keyboard", False)) and not self.dialog
        if action == inp.START and not kb:
            action = inp.ACCEPT
        elif action == inp.SELECT and not kb:
            return
        if self.dialog:
            d = self.dialog
            if action == inp.ACCEPT:
                self.dialog = None
                log.info("dialog accepted (%s): %s", d.kind, ptlog.clip(d.text, 120))
                if d.kind == "confirm" and d.on_yes:
                    d.on_yes()
                elif d.kind == "info" and d.on_close:
                    d.on_close()
            elif action == inp.BACK:
                self.dialog = None
                log.info("dialog dismissed (%s): %s", d.kind, ptlog.clip(d.text, 120))
                if d.kind == "confirm" and d.on_no:
                    d.on_no()
                elif d.kind == "info" and d.on_close:
                    d.on_close()
            return
        scr = self.screen
        if scr.busy:
            if action == inp.BACK:
                scr.cancel_busy()
                if len(self.stack) > 1:
                    self.pop()
            return
        if kb:                                  # on-screen keyboard: every button is its own
            scr.on_key(self, action)
            return
        if action == inp.STOP:
            if hasattr(scr, "on_stop"):
                scr.on_stop(self)
            return
        if action == inp.LANG:
            if scr.allow_lang(self) and not self.pad.capturing:
                self.toggle_language()
            return
        if action in inp.DIRECTIONS and scr.on_dir(self, action):
            return
        rows = scr.rows(self)
        sel = [r for r in rows if r.selectable]
        if action in (inp.UP, inp.DOWN):
            step = -1 if action == inp.UP else 1
            if len(sel) >= 2:
                ids = [r.id for r in sel]
                cur = ids.index(scr.sel_id) if scr.sel_id in ids else 0   # unset = first row
                scr.sel_id = ids[(cur + step) % len(ids)]
                scr.follow = True
            else:                      # nothing to choose: D-pad scrolls long text (view clamps)
                scr.scroll = max(0, scr.scroll + step)
                scr.follow = False
        elif action == inp.ACCEPT:
            cur = [r for r in sel if r.id == scr.sel_id] or sel[:1]
            if cur:
                scr.sel_id = cur[0].id
                log.info("accept: %s row=%s", type(scr).__name__, cur[0].id)
                scr.on_accept(self, cur[0])
        elif action == inp.BACK:
            log.info("back: %s", type(scr).__name__)
            scr.on_back(self)

    # -- time -------------------------------------------------------------------------
    @property
    def risky_board(self):
        """This console's cable port is risky: R36S family or an RK3326 legacy-wired port."""
        b = self.board if isinstance(self.board, dict) else {}
        return b.get("r36s") is True or b.get("rk3326_legacy") is True

    def _ask_board(self):
        if self._board_asked:
            return
        self._board_asked = True

        def cb(res):
            if res.ok and isinstance(res.data, dict) and isinstance(res.data.get("board"), dict):
                self.board = res.data["board"]
                log.info("board: %s", ptlog.clip(self.board))
            d = res.data.get("wifi_driver") if res.ok and isinstance(res.data, dict) else None
            if isinstance(d, dict):     # v0.10.12: downloadable Wi-Fi driver for this console (the app decides)
                self.wifi_driver = d
                log.info("wifi driver: %s", ptlog.clip({k: d.get(k) for k in
                                                        ("firmware", "soc", "kernel", "available", "active", "reason")}))
        self.worker.submit(["board"], cb, 15.0)

        def tidied(res):            # older PixelTether core copies (previous versions) go once per start
            if res.ok and isinstance(res.data, dict):
                n = len(res.data.get("removed") or []) + len(res.data.get("bak_removed") or [])
                if n:
                    log.info("cores tidy: removed %d leftover core/info file(s) of older versions", n)
            elif not res.ok:
                log.info("cores tidy: %s", ptlog.clip(res.error))
        self.worker.submit(["cores", "tidy"], tidied, 60.0)
        self.refresh_cores_check()

        def wcb(res):               # startup check: if rfkill soft-blocked / NM radio off (not by user), offer repair
            if res.ok and isinstance(res.data, dict):
                if res.data.get("needs_repair") and not res.data.get("user_radio_off"):
                    if not self._wifi_repair_offered:
                        log.info("wifi check at start: repair needed (rfkill/NM radio off)")
                        self._wifi_repair_pending = True
        self.worker.submit(["wifi", "state"], wcb, 30.0)

    def run_wifi_repair(self, on_done=None):
        def cb(res):
            if not res.ok:
                self.info(self.error_text(res))
            elif isinstance(res.data, dict) and res.data.get("hard_blocked"):
                self.info(self.tr("wifi.repair_hard_blocked"))
            elif isinstance(res.data, dict) and res.data.get("repaired"):
                key = "wifi.repair_ok_restart" if res.data.get("nm_restarted") else "wifi.repair_ok"
                self.info(self.tr(key))
            else:
                self.info(self.tr("wifi.repair_failed"))
            if on_done:
                on_done()
        self.screen.job(self, ["wifi", "repair"], "wifi.repairing", cb, 60.0)

    def _watch_wifi_repair(self):
        if not self._wifi_repair_pending or self.dialog or self.screen.busy or self.exit_at is not None:
            return
        self._wifi_repair_pending = False
        self._wifi_repair_offered = True

        def go():
            from .screens import WifiScreen
            on_done = (lambda: self.screen.refresh(self)) if isinstance(self.screen, WifiScreen) else None
            self.run_wifi_repair(on_done=on_done)
        self.ask(self.tr("wifi.repair_prompt"), go, yes_no=True)

    def _watch_core_repair(self):
        """An installed core is gone (a muOS that keeps its cores in memory, a firmware update): say it and offer Repair."""
        if not self._core_repair_names or self.dialog or self.screen.busy or self.exit_at is not None:
            return
        names, self._core_repair_names, self._core_repair_offered = self._core_repair_names, None, True
        from .screens import CoresActionScreen
        if isinstance(self.screen, CoresActionScreen):      # already where cores are repaired
            return
        self.ask(self.tr("cores.missing_prompt", list=", ".join(names)),
                 lambda: self.push(CoresActionScreen("install")), yes_no=True)

    cores_check = None              # last `cores check` reply (offline: installed cores vs the app's copies)
    update_info = None              # last update check reply (online: core releases, app version)

    def refresh_cores_check(self):
        """Offline check of the installed cores against the app's copies (at start and after core changes)."""
        def checked(res):
            if res.ok and isinstance(res.data, dict):
                self.cores_check = res.data
                bad = {k: v.get("state") for k, v in (res.data.get("cores") or {}).items()
                       if isinstance(v, dict) and v.get("needs_repair")}
                if bad:
                    log.info("cores check: repair offered for %s", bad)
                gone = [str((res.data["cores"][k] or {}).get("name") or k) for k in sorted(bad) if bad[k] == "missing"]
                self._core_repair_names = gone if gone and not self._core_repair_offered else None
            else:
                log.info("cores check: %s", ptlog.clip(res.error))
        self.worker.submit(["cores", "check"], checked, 60.0)

    def tick(self):
        self.worker.poll()
        if self.prelaunch is not None:          # the Melee menu: the link status and the screen only, nothing else
            if self.now() >= self._next_status:
                self.refresh_status()
            self.screen.on_tick(self)
            return
        self._ask_board()
        now = self.now()
        if now >= self._next_status:
            self.refresh_status()
        self._watch_pairing()
        self._watch_usb_warning()
        self._watch_link_mode()
        self._watch_wifi_repair()
        self._watch_core_repair()
        if self._post_update and not self.dialog:
            flag, self._post_update = self._post_update, None
            update.after_update(self, flag)
        update.poll_auto(self)
        self.screen.on_tick(self)
        if self.exit_at is not None and now >= self.exit_at:
            self.quit = True
