"""Application state machine (no SDL here: driven by abstract input actions)."""
import time

from . import backend as backend_mod
from . import input as inp
from .screens import MainMenu, PairScreen

EXIT_NOTICE_SECONDS = 1.5
STATUS_POLL_SECONDS = 1.0
LIVE_STATES = ("connected", "connecting", "searching", "pairing", "waiting_usb")


class Dialog(object):
    def __init__(self, kind, text, on_yes=None, yes_no=False, on_no=None):
        self.kind = kind            # 'confirm' | 'info'
        self.text = text
        self.on_yes = on_yes
        self.yes_no = yes_no        # footer says Yes / No instead of Confirm / Cancel
        self.on_no = on_no


class App(object):
    def __init__(self, i18n, settings, worker, status_path=None, clock=None, wall=None):
        self.i18n = i18n
        self.settings = settings
        self.worker = worker
        self.status_path = status_path
        self._clock = clock or time.monotonic
        self._wall = wall or time.time
        self.stack = [MainMenu()]
        self.dialog = None
        self.quit = False
        self.exit_at = None
        self.exit_text = None
        self.status = {"state": "idle"}
        self._next_status = 0.0
        self._pair_open = False
        self.refresh_status()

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

    def error_text(self, res):
        text = self.msg(res.error or "msg.unknown_error")
        if res.detail:
            text += " (" + str(res.detail).strip()[:120] + ")"
        return text

    def push(self, screen):
        self.stack.append(screen)
        screen.on_enter(self)

    def pop(self):
        if len(self.stack) > 1:
            self.stack.pop()

    def ask(self, text, on_yes, yes_no=False, on_no=None):
        self.dialog = Dialog("confirm", text, on_yes, yes_no, on_no)

    def info(self, text):
        self.dialog = Dialog("info", text)

    def set_language(self, lang):
        self.i18n.set_language(lang)
        if not self.settings.set_language(lang):
            self.info(self.tr("msg.settings_not_saved"))

    # -- status -----------------------------------------------------------------------
    def refresh_status(self):
        st = backend_mod.read_status(self.status_path) or {}
        state = st.get("state") or "idle"
        pid = st.get("daemon_pid")
        if state in LIVE_STATES and pid and not backend_mod.pid_alive(pid):
            state = "idle"                       # stale file from a dead daemon
        st = dict(st)
        st["state"] = state
        self.status = st
        self._next_status = self.now() + STATUS_POLL_SECONDS

    @property
    def connected(self):
        return self.status.get("state") == "connected"

    def _watch_pairing(self):
        """Open the pairing screen once each time the link enters the `pairing` state."""
        if self.status.get("state") == "pairing":
            if not self._pair_open:
                self._pair_open = True
                if not isinstance(self.screen, PairScreen):
                    self.push(PairScreen())
        else:
            self._pair_open = False

    # -- exit -------------------------------------------------------------------------
    def request_exit(self):
        if self.exit_at is None and not (self.dialog and self.dialog.kind == "confirm"):
            self.ask(self.tr("exit.confirm"), self.do_exit)

    def do_exit(self):
        """Close the UI. Never touches the backend: linkd keeps the connection alive."""
        if self.exit_at is not None:
            return
        self.refresh_status()
        if self.connected:
            self.exit_text = self.tr("exit.remains")
            self.exit_at = self.now() + EXIT_NOTICE_SECONDS
        else:
            self.quit = True

    # -- input ------------------------------------------------------------------------
    def handle(self, action):
        if self.exit_at is not None or self.quit:
            return
        if action == inp.QUIT:
            self.dialog = None
            self.do_exit()
            return
        if self.dialog:
            d = self.dialog
            if action == inp.ACCEPT:
                self.dialog = None
                if d.kind == "confirm" and d.on_yes:
                    d.on_yes()
            elif action == inp.BACK:
                self.dialog = None
                if d.kind == "confirm" and d.on_no:
                    d.on_no()
            return
        if action == inp.EXIT_COMBO:
            self.request_exit()
            return
        scr = self.screen
        if scr.busy:
            if action == inp.BACK:
                scr.cancel_busy()
                if len(self.stack) > 1:
                    self.pop()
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
                scr.on_accept(self, cur[0])
        elif action == inp.BACK:
            scr.on_back(self)

    # -- time -------------------------------------------------------------------------
    def tick(self):
        self.worker.poll()
        now = self.now()
        if now >= self._next_status:
            self.refresh_status()
        self._watch_pairing()
        self.screen.on_tick(self)
        if self.exit_at is not None and now >= self.exit_at:
            self.quit = True
