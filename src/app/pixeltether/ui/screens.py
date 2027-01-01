"""Screens. Each screen exposes rows(app) (data, translated) and reacts to accept/back.

Rows are rendered, wrapped and scrolled generically by view.py, so no screen can overflow.
"""
import json
import os

from . import input as inp
from . import log as ptlog
from . import paths

log = ptlog.get("screens")


class Row(object):
    """kind: 'head' (section title), 'text' (wrapped paragraph), 'kv' (label: value),
    'item' (selectable)."""

    def __init__(self, kind, text="", id=None, enabled=True, label=None, tone=None, icon=None):
        self.kind = kind
        self.icon = icon        # item: name of a 7x7 pixel icon (ui/art.py ICONS), drawn left of the text
        self.badge = None       # grid tile: "caution" draws a yellow warning triangle on its icon
        self.in_scene = False   # also shown by the screen's illustration: hidden when it is drawn
        self.text = text
        self.id = id
        self.enabled = enabled
        self.label = label      # kv: label part
        self.tone = tone        # None | 'ok' | 'warn' | 'bad' | 'muted'
        self.short = None       # grid tile: shorter label used when a word of text does not fit the tile

    @property
    def selectable(self):
        return self.kind == "item" and self.enabled


def head(text):
    return Row("head", text)


def text(t, tone=None):
    return Row("text", t, tone=tone)


def kv(label, value):
    return Row("kv", str(value), label=label)


def item(id, t, enabled=True, icon=None):
    return Row("item", t, id=id, enabled=enabled, icon=icon)


SHORT_NAME = 12
BAND_BADGE = {"2.4": "band.badge_24", "5": "band.badge_5"}
BAND_WHY = {"no_5ghz": "band.why_no_5ghz", "region": "band.why_region", "unknown": "band.why_unknown",
            "world": "band.why_world", "no_country": "band.room_no_country", "ignored": "band.room_ignored",
            "failed": "band.why_failed", "backend": "band.why_backend"}
BAND_SHORT = {"no_5ghz": "band.short_no_5ghz", "region": "band.short_region", "unknown": "band.short_unknown",
              "failed": "band.why_failed", "backend": "band.why_backend"}


def _ver(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


def cores_rows(app):
    """Core versions (v0.8.2): "Cores: gpSP 1.0.0 OK / Gambatte 1.0.0 ! update 1.0.1" from the offline
    `cores check` at start and the last online update check; new cores from core releases; a Repair item when an
    installed core is outdated, modified, corrupt, missing or duplicated."""
    t = app.tr
    chk = getattr(app, "cores_check", None) or {}
    cores = chk.get("cores") if isinstance(chk.get("cores"), dict) else {}
    online = (getattr(app, "update_info", None) or {}).get("cores") or {}
    rows, parts, warn = [], [], False
    order = {"gpsp": 0, "gambatte": 1}             # gpSP / Gambatte first, then any newer core by id
    for cid in sorted(cores, key=lambda k: (not cores[k].get("builtin"), order.get(k, 9), k)):
        c = cores[cid]
        ver = c.get("installed") or (c.get("bundled") if c.get("state") in ("ok", "not_installed") else None)
        ver = ver or t("cores.old")
        lat = (online.get(cid) or {}).get("latest")
        if c.get("needs_repair"):
            mark, warn = t("cores.mark_repair"), True
        elif lat and not (online.get(cid) or {}).get("needs_app") and _ver(lat) > _ver(c.get("bundled") or "0"):
            mark, warn = t("cores.mark_update", version=lat), True
        elif c.get("state") == "not_installed":
            mark = t("cores.mark_not_installed")
        else:
            mark = "OK"
        parts.append("%s %s %s" % (c.get("name") or cid, ver, mark))
    if parts:
        rows.append(text(t("cores.status_row", list=" / ".join(parts)), "warn" if warn else "ok"))
    for cid, o in sorted(online.items()):
        if not isinstance(o, dict) or not o.get("latest"):
            continue
        name = o.get("name") or cid
        if o.get("needs_app"):
            if _ver(o["latest"]) > _ver((cores.get(cid) or {}).get("bundled") or "0"):
                rows.append(text(t("cores.needs_app", name=name, version=o["latest"]), "warn"))
        elif cid not in cores:
            rows.append(text(t("cores.new_available", name=name, version=o["latest"]), "ok"))
    if chk.get("needs_repair"):
        rows.append(item("cores-repair", t("cores.repair"), icon="install-cores"))
    return rows


def device_rows(app):
    """'Your console is called X' (hidden when the backend reports no device_name)."""
    name = app.device_name
    return [text(app.tr("dev.name", name=short_name(name, 0)), "muted")] if name else []


def short_name(name, index):
    """Short display name for a console: at most SHORT_NAME characters, never an address."""
    n = " ".join(str(name or "").split())
    return (n or "Console %d" % (index + 1))[:SHORT_NAME]


def fmt_num(v, unit="", nd=1):
    if v is None:
        return "-"
    try:
        s = ("%." + str(nd) + "f") % float(v)
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s + ((" " + unit) if unit and not unit.startswith(" ") else unit)
    except (TypeError, ValueError):
        return str(v)


def fmt_duration(seconds):
    seconds = max(0, int(seconds))
    return "%02d:%02d:%02d" % (seconds // 3600, (seconds // 60) % 60, seconds % 60)


def fmt_int(n, lang="en"):
    s = "{:,}".format(int(n))
    return s.replace(",", ".") if lang == "es" else s


def as_list(v):
    if v is None or v is False:
        return []
    if isinstance(v, (list, tuple)):
        return list(v)
    return [v]


def fmt_entry(e):
    if isinstance(e, dict):
        name = e.get("name") or e.get("key") or e.get("setting") or ""
        why = e.get("reason") or e.get("error") or e.get("detail") or ""
        return ("%s: %s" % (name, why)) if why else str(name)
    return str(e)


def join_entries(v):
    items = [fmt_entry(e) for e in as_list(v)]
    return ", ".join(items) if items else "-"


class Screen(object):
    title_key = None
    show_title = True

    def __init__(self):
        self.sel_id = None
        self.scroll = 0
        self.follow = True      # keep the selected row visible (False after manual scrolling)
        self.busy = None
        self._token = 0
        self._polling = False

    # -- content ----------------------------------------------------------------------
    def title(self, app):
        return app.tr(self.title_key) if self.title_key else None

    def rows(self, app):
        return []

    def spinning(self, app):
        return False

    def allow_lang(self, app):
        """May the Y button toggle the language here? Not while a job runs or a progress view is shown."""
        return not self.busy and not self.spinning(app)

    def scene(self, app):
        """Optional illustration above the rows (see ui/scenes.py). Purely visual."""
        return None

    def hints(self, app):
        return [("A", "hint.select"), ("B", "hint.back"), ("D-pad", "hint.move")]

    # -- events -----------------------------------------------------------------------
    def on_enter(self, app):
        pass

    def on_capture(self, app, capture):
        pass

    def on_dir(self, app, action):
        """Direction keys handled by the screen itself (2D grid). True = consumed."""
        return False

    def on_tick(self, app):
        pass

    def on_accept(self, app, row):
        pass

    def on_back(self, app):
        app.pop()

    # -- background jobs (UI thread callbacks) ----------------------------------------
    def job(self, app, args, busy_key, cb, timeout=20.0, stdin=None):
        self.busy = app.tr(busy_key)
        self._token += 1
        token = self._token

        def done(res):
            if token != self._token:
                return              # user left/cancelled; ignore late result
            self.busy = None
            cb(res)
        if stdin is None:
            app.worker.submit(args, done, timeout)
        else:
            app.worker.submit(args, done, timeout, stdin=stdin)

    def poll_job(self, app, args, cb, timeout=10.0):
        """Background refresh without the busy spinner; at most one in flight."""
        if self._polling:
            return
        self._polling = True
        token = self._token

        def done(res):
            self._polling = False
            if token != self._token:
                return
            cb(res)
        app.worker.submit(args, done, timeout)

    def cancel_busy(self):
        self._token += 1
        self.busy = None
        self._polling = False


# ---------------------------------------------------------------------------------------
class MainMenu(Screen):
    """First screen: a grid of big tiles (3 columns x 2 rows, see view.draw_grid). The D-pad moves in 2D."""
    show_title = False
    grid = True
    COLS = 3
    TILES = [("wifi", "tile.wifi"), ("cable", "tile.cable"), ("aplan", "tile.aplan"),
             ("tools", "tile.tools"), ("cores", "tile.cores"), ("exit", "tile.exit")]
    ICON = {"wifi": "wifi-direct", "cable": "usb", "aplan": "hotspot", "tools": "status",
            "cores": "install-cores", "exit": "exit"}

    def tiles(self, app):
        """muOS has its own Device Link: no Cable tile there (5 tiles, 3 + 2 centred)."""
        return [(i, k) for i, k in self.TILES if not (i == "cable" and app.is_muos)]

    def rows(self, app):
        out = [item(i, app.tr(k), icon=self.ICON[i]) for i, k in self.tiles(app)]
        for r in out:
            if r.id == "tools":
                r.short = app.tr("tile.tools_short")      # "Config. y estado" on the smallest screens
        if app.risky_board:                    # R36S / RK3326 legacy port: caution badge on the Cable tile
            for r in out:
                if r.id == "cable":
                    r.badge = "caution"
        return out

    STOPPABLE = ("waiting_usb", "searching")

    def can_stop(self, app):
        return (app.status.get("state") or "idle") in self.STOPPABLE and not self.busy

    def hints(self, app):
        h = [("A", "hint.select"), ("B", "hint.exit")]
        if self.can_stop(app):
            h.append(("X", "hint.stop"))
        return h + [("D-pad", "hint.move")]

    def on_stop(self, app):
        """X on the grid: stop a waiting / searching session that is not connected (no dialog)."""
        if not self.can_stop(app):
            return

        def cb(res):
            app.refresh_status()
            if not res.ok:
                app.info(app.error_text(res))
        self.job(app, ["disconnect"], "common.working", cb, 30.0)

    def on_dir(self, app, action):
        ids = [i for i, _ in self.tiles(app)]
        cur = ids.index(self.sel_id) if self.sel_id in ids else 0
        r, c = divmod(cur, self.COLS)
        nrows = (len(ids) + self.COLS - 1) // self.COLS
        if action == inp.UP:
            r = (r - 1) % nrows
        elif action == inp.DOWN:
            r = (r + 1) % nrows
        elif action == inp.LEFT:
            c = (c - 1) % self.COLS
        elif action == inp.RIGHT:
            c = (c + 1) % self.COLS
        self.sel_id = ids[min(r * self.COLS + c, len(ids) - 1)]
        return True

    def on_accept(self, app, row):
        i = row.id
        if i == "wifi":
            self._enter_wifi(app)
        elif i == "cable":
            app.push(TransportScreen("usb"))
        elif i == "aplan":
            app.push(ApLanMenu())
        elif i == "tools":
            app.push(ToolsMenu())
        elif i == "cores":
            app.push(CoresMenu())
        elif i == "exit":
            app.request_exit()         # never disconnects: linkd keeps running

    def on_back(self, app):
        app.request_exit()

    # v0.10.12: a downloaded Wi-Fi driver for this console is loaded (in memory) when entering Wi-Fi; the app picks
    # the package itself (firmware, SoC, kernel build, chip), the user only says yes to the download once.
    def _enter_wifi(self, app):
        go = lambda: app.push(TransportScreen("wifi-direct"))
        if getattr(app, "wifi_driver", None) is None:
            # field 2026-12-12: Wi-Fi opened 1 s after the app started, before the start-up status arrived, ran on
            # the original driver; the backend decides (a downloaded driver for this console loads, else nothing)
            return self._load_driver(app, go)
        st = app.wifi_driver
        av = st.get("available") or {}
        if not av or st.get("pref") == "original" or st.get("active") == av.get("id"):
            return go()
        if av.get("downloaded"):
            return self._load_driver(app, go)
        if app.settings.wifi_driver_declined == av.get("id"):
            return go()
        kb = max(1, int(av.get("size") or 0) // 1024)
        key = "driver.offer" if av.get("status") == "tested" else "driver.offer_untested"

        def no():
            app.settings.set_wifi_driver_declined(av.get("id"))
            go()
        app.ask(app.tr(key, kb=kb), lambda: self._download_driver(app, go), yes_no=True, on_no=no)

    def _download_driver(self, app, go):
        def cb(res):
            if res.ok and isinstance(res.data, dict) and res.data.get("ok"):
                st = getattr(app, "wifi_driver", None) or {}
                if st.get("available"):
                    st["available"]["downloaded"] = True
                self._load_driver(app, go)
            else:
                ptlog_info("wifi driver: download failed: %s" % ptlog.clip(res.data if res.ok else res.error))
                app.info(app.tr("driver.download_failed"), on_close=go)
        self.job(app, ["wifi", "driver", "download"], "driver.downloading", cb, 180.0)

    def _load_driver(self, app, go):
        app.push(DriverScreen("load", go))


class ListMenu(Screen):
    """Submenu: a list with an icon per item. ITEMS = [(id, label_key, icon)]."""
    ITEMS = []

    def rows(self, app):
        return [item(i, app.tr(k), icon=ic) for i, k, ic in self.ITEMS]


class ApLanMenu(ListMenu):
    title_key = "tile.aplan"
    ITEMS = [("hotspot", "menu.hotspot", "hotspot"), ("lan", "menu.lan", "lan")]

    def on_accept(self, app, row):
        app.push(TransportScreen(row.id))


def sys_net_dir():
    """/sys/class/net (PT_UI_SYS_ROOT replaces /sys in the UI tests)."""
    return os.path.join(os.environ.get("PT_UI_SYS_ROOT") or "/sys", "class", "net")


def wifi_ifaces_now():
    """Cheap Wi-Fi interface check (a sysfs listing only): names with wireless/ or phy80211."""
    base = sys_net_dir()
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    return [n for n in names if os.path.isdir(os.path.join(base, n, "wireless"))
            or os.path.exists(os.path.join(base, n, "phy80211"))]


def app_version():
    """Installed version (backend/contract.py APP_VERSION, e.g. "0.8.0") plus the packager's build id."""
    v = ptlog.app_version() if hasattr(ptlog, "app_version") else "?"
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "BUILD-ID")) as f:
            b = f.read().strip()
    except OSError:
        b = ""
    return v + (" (" + b.split("+", 1)[-1][:12] + ")" if b else "")


def ptlog_info(m):
    log.info("%s", m)


class ToolsMenu(ListMenu):
    """Settings & status (v0.8.3; "Status & diagnostics" before)."""
    title_key = "tile.tools"
    ITEMS = [("status", "menu.status", "status"), ("wifi", "menu.wifi", "wifi-direct"),
             ("newname", "menu.new_name", "name"),
             ("diag", "menu.diag", "diag"), ("usbdiag", "menu.usb_diag", "usb"),
             ("optimize", "menu.optimize", "optimize"), ("perms", "menu.perms", "perms"),
             ("controls", "menu.controls", "controls"), ("language", "menu.language", "language"),
             ("update", "menu.update", "install-cores"), ("disconnect", "menu.disconnect", "disconnect")]

    def on_accept(self, app, row):
        i = row.id
        if i == "status":
            app.push(StatusScreen())
        elif i == "wifi":
            app.push(WifiScreen())
        elif i == "newname":
            self._new_name(app)
        elif i == "usbdiag":
            app.push(UsbDiagScreen())
        elif i == "diag":
            app.push(DiagScreen())
        elif i == "optimize":
            app.push(ProfileScreen())
        elif i == "perms":
            app.push(PermsScreen())
        elif i == "controls":
            app.start_controls()
        elif i == "language":
            app.push(LanguageScreen())
        elif i == "update":
            from . import update
            update.manual_check(app, self)
        elif i == "disconnect":
            app.ask(app.tr("disc.confirm"), lambda: self._disconnect(app))
        elif i == "cores-repair":
            app.push(CoresActionScreen("install"))

    def rows(self, app):
        return ListMenu.rows(self, app) + cores_rows(app)

    def _new_name(self, app):
        def cb(res):
            if not res.ok:
                app.info(app.error_text(res))      # msg.already_active: "A connection is already active. Disconnect first."
                return
            n = res.data.get("device_name")
            if n:
                app.caps_device_name = str(n)
                app.refresh_status()
                app.info(app.tr("dev.name", name=short_name(n, 0)))
        self.job(app, ["name", "new"], "common.working", cb, 20.0)

    def _disconnect(self, app):
        def cb(res):
            app.refresh_status()
            app.info(app.tr("msg.disconnected") if res.ok else app.error_text(res))
        self.job(app, ["disconnect"], "common.working", cb, 30.0)


class UpdateScreen(Screen):
    """Download + verify + install (`ptctl update apply`): the bouncing console with a working face and a
    progress bar; on success an extra-high happy jump, then "Restarting...". B does nothing while it runs
    (stopping half-way is what the backend's rollback is for, not the user)."""
    title_key = "update.title"
    PROGRESS_EVERY = 0.25
    SUCCESS_SECONDS = 1.6
    PHASES = {"download": "update.phase_download", "verify": "update.phase_verify", "install": "update.phase_install"}

    def __init__(self, t0=0.0, cores_for=None):
        Screen.__init__(self)
        self.cores_for = cores_for      # the install screen waiting for its core downloads (`update cores`)
        self.t0 = t0
        self.state = "working"          # working | success
        self.progress = -1.0            # -1 = unknown amount
        self.phase = "download"
        self.to = None
        self.done_at = None
        self._next_read = 0.0

    def on_enter(self, app):
        from . import update
        self.t0 = app.now()
        app.worker.submit(["update", "cores" if self.cores_for else "apply"], lambda res: update.apply_done(app, self, res), update.APPLY_TIMEOUT)

    def on_tick(self, app):
        now = app.now()
        if self.state == "working" and now >= self._next_read:
            self._next_read = now + self.PROGRESS_EVERY
            from . import update
            pr = update.read_progress()
            if pr:
                self.phase = pr.get("phase") or self.phase
                tot = pr.get("total") or 0
                self.progress = min(1.0, float(pr.get("done") or 0) / tot) if tot and self.phase == "download" \
                    else (1.0 if self.phase in ("verify", "install") else -1.0)
        if self.state == "success" and self.done_at is not None and now >= self.done_at:
            self.done_at = None
            app.restart_for_update(self.to or "?")

    def succeeded(self, app, to):
        self.state = "success"
        self.to = to
        self.t0 = app.now()
        self.progress = 1.0
        self.done_at = app.now() + self.SUCCESS_SECONDS

    def label(self, app):
        if self.state == "success":
            return app.tr("update.phase_done", version=self.to or "?")
        if self.phase == "download" and self.progress >= 0:
            return app.tr("update.phase_download_pct", pct=int(self.progress * 100))
        return app.tr(self.PHASES.get(self.phase, "update.installing"))

    def scene(self, app):
        return {"kind": "buddy", "mode": "success" if self.state == "success" else "working", "t0": self.t0,
                "progress": self.progress, "label": self.label(app), "tone": "ok" if self.state == "success" else None,
                "lines": 12}      # as many lines as the layout allows (scenes.lines_for clamps)

    def allow_lang(self, app):
        return False

    def hints(self, app):
        return []

    def on_back(self, app):
        pass


class DriverScreen(Screen):
    """The Wi-Fi driver is being changed (v0.10.23): a screen of its own with the steps, because for some seconds the
    console has no Wi-Fi and the menu looked frozen. kind: load (then ``go``), release (the console's own driver back),
    remove. B goes back to the menu: the change ends by itself behind it, and one that was being loaded is taken out again."""
    title_key = "driver.title"
    KINDS = {"load": (["wifi", "driver", "load"], "driver.step_load", 90.0),
             "release": (["wifi", "driver", "release"], "driver.step_restore", 90.0),
             "remove": (["wifi", "driver", "remove"], "driver.step_restore", 90.0)}
    PHASES = {"load": "driver.step_load", "validate": "driver.step_validate", "restore": "driver.step_restore",
              "own": "driver.step_validate_own"}
    PROGRESS_EVERY = 0.25
    DONE_SECONDS = 1.2

    def __init__(self, kind, go=None):
        Screen.__init__(self)
        self.kind, self.go = kind, go
        self.t0 = 0.0
        self.phase = None
        self.done_key = self.done_at = None
        self.left = False
        self._next_read = 0.0

    def on_enter(self, app):
        self.t0 = app.now()
        args, _key, limit = self.KINDS[self.kind]
        if self.kind == "load":
            args = args + [str(os.getpid())]
        app.worker.submit(args, lambda res: self._result(app, res), limit)

    def on_tick(self, app):
        now = app.now()
        if self.done_at is not None:
            if now >= self.done_at:
                self.done_at = None
                self._leave(app)
        elif now >= self._next_read:
            self._next_read = now + self.PROGRESS_EVERY
            try:
                with open(os.path.join(os.path.dirname(paths.status_path()), "driver-progress.json"), "r") as f:
                    self.phase = json.load(f).get("phase")
            except (OSError, ValueError, AttributeError):
                pass

    def _result(self, app, res):
        d = res.data if res.ok and isinstance(res.data, dict) else {}
        ptlog_info("wifi driver: %s: %s" % (self.kind, ptlog.clip(d if res.ok else res.error)))
        if self.left:
            return
        if self.kind == "load":
            st = getattr(app, "wifi_driver", None)
            if not isinstance(st, dict) and d.get("loaded"):
                st = app.wifi_driver = {"active": None, "available": {"id": d.get("id"), "downloaded": True}}
            if isinstance(st, dict):
                st["active"] = d.get("id") if d.get("loaded") else None
            if not d.get("loaded") and d.get("reason") == "failed":
                self._leave(app, "driver.load_failed")
                return
        if (d.get("loaded") and not d.get("already") and not d.get("deferred")) or d.get("restored"):
            self.done_key = "driver.done_load" if d.get("loaded") else "driver.done_restore"
            self.t0 = app.now()
            self.done_at = app.now() + self.DONE_SECONDS
        else:
            self._leave(app)                # nothing had to change

    def _leave(self, app, message=None):
        if app.screen is not self:
            return
        app.pop()
        if message:
            app.info(app.tr(message), on_close=self.go)
        elif self.go:
            self.go()

    def label(self, app):
        phase = "own" if self.phase == "validate" and self.kind != "load" else self.phase
        return app.tr(self.done_key or self.PHASES.get(phase) or self.KINDS[self.kind][1])

    def scene(self, app):
        return {"kind": "buddy", "mode": "success" if self.done_key else "working", "t0": self.t0,
                "progress": 1.0 if self.done_key else -1.0, "label": self.label(app), "tone": "ok" if self.done_key else None,
                "lines": 12}

    def rows(self, app):
        return [] if self.done_key else [text(app.tr("driver.wait"), "muted")]

    def allow_lang(self, app):
        return False

    def on_back(self, app):
        if self.done_key:
            self.done_at = None
            self._leave(app)
            return
        self.left = True
        app.pop()
        if self.kind == "load":             # runs after the load
            app.worker.submit(["wifi", "driver", "release"], lambda res: None, 90.0)


class CoresMenu(ListMenu):
    title_key = "tile.cores"
    ITEMS = [("install-cores", "cores.menu_install_update", "install-cores"),
             ("restore-cores", "menu.restore_cores", "restore-cores"),
             ("melee", "melee.menu", "default-cores")]       # a separate option: the Melee port patch (v0.11)

    def rows(self, app):
        return ListMenu.rows(self, app) + cores_rows(app)

    def on_accept(self, app, row):
        if row.id == "melee":
            from .melee_screens import MeleePatchScreen      # imported here: melee_screens needs this module
            app.push(MeleePatchScreen())
            return
        app.push(CoresActionScreen("restore" if row.id == "restore-cores" else "install"))


def menu_labels(i18n):
    """Every label of the grid and its submenus, in all languages (sizes the layout)."""
    keys = [k for _, k in MainMenu.TILES]
    for m in (ApLanMenu, ToolsMenu, CoresMenu):
        keys += [k for i, k, _ in m.ITEMS if i != "melee"]      # the long Melee row wraps; it must not shrink the layout
    out = []
    for code in i18n.LANGS:
        out += [i18n.tables[code].get(k, "") for k in keys]
    return out


# ---------------------------------------------------------------------------------------
class LanguageScreen(Screen):
    title_key = "lang.title"
    NAMES = [("en", "English"), ("es", "Español")]

    def rows(self, app):
        return [item(c, n + ("  *" if app.i18n.lang == c else "")) for c, n in self.NAMES]

    def on_enter(self, app):
        self.sel_id = app.i18n.lang

    def on_accept(self, app, row):
        app.set_language(row.id)


# ---------------------------------------------------------------------------------------
class ControlsScreen(Screen):
    """Button calibration: press the button to use for ACCEPT, then the one for BACK.

    While a step is waiting, Pad.capturing is on and the next face button press arrives as
    on_capture(). START (or the keyboard) accepts the "use default buttons" row at any step.
    """
    title_key = "pad.title"

    def __init__(self, first_run=False):
        super().__init__()
        self.first_run = first_run
        self.step = "accept"          # accept -> back -> done
        self.accept = None
        self.same = False             # the BACK press repeated the ACCEPT button

    def on_enter(self, app):
        app.pad.capturing = True
        app.pad.last_capture = None
        self.sel_id = "default"

    def _stop(self, app):
        app.pad.capturing = False

    def rows(self, app):
        t = app.tr
        if self.step == "done":
            a, b = app.pad.label("A", t), app.pad.label("B", t)
            return [text(t("pad.saved"), "ok"), text(t("pad.summary", a=a, b=b)),
                    item("done", t("hint.ok"))]
        rows = [text(t("pad.press_accept" if self.step == "accept" else "pad.press_back"))]
        if self.same:
            rows.append(text(t("pad.different"), "warn"))
        rows.append(text(t("pad.keep_start"), "muted"))
        rows.append(item("default", t("pad.use_default")))
        return rows

    def hints(self, app):
        if self.step == "done":
            return [("A", "hint.ok")]
        return [("START", "pad.hint_default"), ("SELECT", "pad.hint_cancel")]

    def on_capture(self, app, cap):
        if not cap:
            return
        if self.step == "accept":
            self.accept = cap
            self.step = "back"
            self.same = False
        elif self.step == "back":
            if (cap["kind"], cap["id"]) == (self.accept["kind"], self.accept["id"]):
                self.same = True
                return
            app.set_controls(app.pad.make_controls(self.accept, cap))
            self._stop(app)
            self.step = "done"
            self.same = False
            self.sel_id = "done"

    def on_accept(self, app, row):
        if row.id == "done":
            self.on_back(app)
        elif row.id == "default":
            app.set_controls({"mode": "default"})
            self._stop(app)
            self.step = "done"
            self.sel_id = "done"

    def on_back(self, app):
        self._stop(app)
        app.pop()


# ---------------------------------------------------------------------------------------
class TransportScreen(Screen):
    TITLES = {"wifi-direct": "menu.wifi_direct", "usb": "menu.usb",
              "hotspot": "menu.hotspot", "lan": "menu.lan"}
    ACTIVE_STATES = ("idle", "searching", "connecting", "pairing", "waiting_usb")

    def __init__(self, kind):
        Screen.__init__(self)
        self.kind = kind
        self.title_key = self.TITLES[kind]
        self.mode = "menu"          # menu | progress; Wi-Fi rooms also host | search
        self.caps = None
        self.caps_err = None
        self.peers = []
        self.reply = {}
        self.started = 0.0
        self.action_key = "tr.starting"
        self.usb_role = None        # "receive" | "transmit" | "host" once started from this screen
        self.power = None           # last `usb power` reply (USB Direct steps)
        self._power_ok = None       # None: not asked yet, True: backend answers, False: old backend
        self._power_fail = 0
        self._power_next = 0.0
        self.cc_active = False      # USB-C cable: a waiting `usb start --role receive` session runs from this screen
        self.usb_step = "choice"    # USB cable: choice (one "USB cable" row) | advanced (manual roles, diagnostics)
        self._anim_state = None     # last state seen by scene(), for the plug-in animation
        self._anim_since = 0.0
        self._rooms_init()

    # -- capabilities -----------------------------------------------------------------
    def on_enter(self, app):
        self.load_caps(app)
        if self.kind == "usb":
            self.sel_id = "cable-usb"

    def load_caps(self, app):
        def cb(res):
            if res.ok:
                self.caps, self.caps_err = res.data, None
                if isinstance(res.data, dict) and res.data.get("device_name"):
                    app.caps_device_name = str(res.data["device_name"])
                if isinstance(res.data, dict) and res.data.get("firmware"):
                    app.caps_firmware = str(res.data["firmware"])
                if isinstance(res.data, dict) and isinstance(res.data.get("board"), dict):
                    app.board = res.data["board"]
            else:
                self.caps, self.caps_err = None, res
        self.job(app, ["caps"], "tr.checking", cb, 20.0)

    def problems(self):
        c = self.caps or {}
        out = []
        if self.kind in ("wifi-direct", "usb", "hotspot") and c.get("root") is False and c.get("sudo") is False:
            out.append("msg.no_root")
        if self.kind == "wifi-direct" and c.get("wifi_adapter") is False:
            out.append("msg.no_wifi_adapter")          # no Wi-Fi at all (R36S): a USB adapter in the OTG port
            if self.r36s():
                out.append("msg.r36s_wifi")            # the only way to link two R36S; the OTG port is then taken
        elif self.kind == "wifi-direct" and c.get("wifi_p2p") is False:
            out.append("msg.p2p_unsupported")
        if self.kind == "hotspot" and c.get("softap") is False:
            out.append("msg.softap_unsupported")
        if (self.kind == "usb" and c.get("usb_gadget") is False and c.get("usb_host_net") is False
                and not self.muos_link().get("available")):
            out.append("msg.usb_unsupported")
        if self.kind == "lan" and c.get("lan") is False:
            out.append("msg.lan_unavailable")
        return out

    def r36s(self):
        """caps.board.r36s: an R36S-family console (DC port charges only, no Wi-Fi, no role negotiation)."""
        b = (self.caps or {}).get("board")
        return isinstance(b, dict) and b.get("r36s") is True

    def rk3326_legacy(self):
        """caps.board.rk3326_legacy: an RK3326 handheld with a legacy-wired port (R36S, RG351, ODROID-GO, ...)."""
        b = (self.caps or {}).get("board")
        return isinstance(b, dict) and b.get("rk3326_legacy") is True

    def host_only(self):
        """This console can only give power by cable: an R36S, or an OTG port with no role detection
        (caps.usb_roles.host_only). The cable option then becomes "this console gives power" (forced host)."""
        roles = (self.caps or {}).get("usb_roles")
        return self.r36s() or (isinstance(roles, dict) and roles.get("host_only") is True)

    def host_only_dialog(self, app):
        """One dialog before the forced-host flow: the R36S facts (or the OTG to OTG warning) and the
        explicit "this console gives power" confirmation."""
        t = app.tr
        first = t("tr.r36s_cable_popup") if self.r36s() else \
            t("tr.rk3326_cable_popup") if self.rk3326_legacy() else t("tr.usb_otg_warning_dialog")
        return first + "\n" + t("tr.usb_host_only_confirm")

    def can_transmit(self):
        """caps.usb_roles.transmit; an old backend without usb_roles keeps both roles enabled."""
        roles = (self.caps or {}).get("usb_roles")
        return not (isinstance(roles, dict) and roles.get("transmit") is False)

    # -- USB port power indicator (polled while the screen is on top; leaving it stops the polling) ----
    POWER_POLL_SECONDS = 2.0          # each poll spawns ptctl (sudo + python): about 0.3-0.5 s on RK3566
    POWER_KEY = {"on": "usb.power_on", "off": "usb.power_off", "unknown": "usb.power_unknown"}

    def power_state(self):
        """'on' (giving power) / 'off' / 'unknown' (cannot be read), or None when the backend has no `usb power`."""
        if not self._power_ok or not isinstance(self.power, dict):
            return None
        v = self.power.get("vbus_out")
        return "on" if v is True else "off" if v is False else "unknown"

    # -- Wi-Fi: rooms (explicit roles) ------------------------------------------------------------
    # One console creates a room ("Create room": `wifi-direct listen --ask`, its access point stays up the
    # whole time, nothing is cycled), the other searches ("Search rooms": `wifi-direct scan` again and
    # again, a short gap between scans, the list fills live). Picking a room joins it (`connect`: choosing
    # is the guest's consent); the host is asked "<name> wants to link. Accept?" (pair confirm / reject:
    # an authenticated decline). No answer within CALL_TIMEOUT_S: "<name> did not answer". No code screen.
    # Join-only radios (no access point possible) search directly. Nothing here is real Wi-Fi Direct (P2P).
    CALL_TIMEOUT_S = 60.0          # guest: waiting for the host's Accept
    FOUND_TTL_S = 45.0             # a room missing from the scans for this long leaves the list
    SCAN_GAP_S = 1.0               # pause between two scans (each scan itself takes a few seconds)
    RELAUNCH_S = 1.0               # host: the room opens again this long after an attempt ended
    QUICK_FAIL_S = 10.0            # host: the room ended this soon after opening ...
    START_GRACE_S = 25.0           # host: a room that is still coming up (one took 18 s) is not judged before
    QUICK_FAILS = 3                # ... this many times in a row: stop and show why

    def _rooms_init(self):
        self.found = {}            # id -> {"name", "addr", "seen"}
        self.joining = None        # id of the room being joined (guest)
        self.join_until = 0.0
        self.next_scan = 0.0
        self.host_since = None     # host: when the current listen returned (None: not running)
        self.host_live = False     # host: the daemon of this listen has shown a live state
        self.relaunch_at = None
        self.quick_fails = 0
        self.asked = None          # host: pairing attempt already asked about (code)
        self.consent = None        # host: the open "<name> wants to link" dialog
        self.auto_search_done = False
        self._wjobs = 0
        self._wtoken = 0

    def join_only(self):
        return (self.caps or {}).get("wifi_direct_mode") == "join-only"

    def rooms_on(self):
        return self.kind == "wifi-direct" and self.mode in ("host", "search")

    def hold_pair_screen(self, app):
        """Rooms pair without a code screen: the host answers Accept / Decline here, the guest consented
        by picking the room. Phone rooms still show the 4-digit pairing code screen."""
        if self.mode == "search" and self.joining and (self.found.get(self.joining) or {}).get("kind") == "server":
            return False
        return self.rooms_on()

    def _name(self, pid):
        p = self.found.get(pid) or {}
        return p.get("name") or pid

    def _wsubmit(self, app, args, cb, timeout):
        self._wjobs += 1
        tok = self._wtoken

        def done(res):
            self._wjobs -= 1
            if tok == self._wtoken:
                cb(res)
        app.worker.submit(args, done, timeout)

    def _rooms_stop(self, app, why):
        """End the running listen / connect attempt (the Wi-Fi preparation stays for the next one)."""
        ptlog_info("wifi room: stop (%s)" % why)
        self._wtoken += 1
        app.worker.submit(["wifi-direct", "stop"], lambda r: app.refresh_status(), 40.0)

    def _close_consent(self, app):
        if self.consent is not None and app.dialog is self.consent:
            app.dialog = None
        self.consent = None

    # host ------------------------------------------------------------------------------------
    def _host_start(self, app):
        if self.join_only():
            app.info(app.tr("wifi.create_unsupported"))
            return
        self.mode, self.sel_id = "host", None
        self.asked, self.relaunch_at, self.quick_fails = None, None, 0
        ptlog_info("wifi room: create (host) as %s" % (app.device_name or "?"))
        self._host_listen(app)

    def _host_listen(self, app):
        self.host_since = app.now()
        self.host_live = False
        self.relaunch_at = None

        def cb(res):
            if not res.ok:
                ptlog_info("wifi room: could not open the room: %s" % (res.error or "?"))
                self.host_since = None
                if res.error == "msg.wifi_ap_unsupported":
                    self.caps = dict(self.caps or {}, wifi_direct_mode="join-only")
                if self._conflict(app, res, lambda: self._host_start(app)):
                    self.mode = "menu"
                    return
                app.info(app.error_text(res))
                self.mode = "menu"
                if self.join_only():
                    self._search_start(app)
                return
            ptlog_info("wifi room: open, access point up, waiting for a guest")
            # v0.8.4: judged from now on (listen itself takes seconds; the status read before it was stale)
            self.host_since, self.host_live = app.now(), False
            app.refresh_status()
        # v0.8.4: rooms always use 2.4 GHz (every guest radio and country can use channels 1/6/11);
        # the Diagnostics 5 GHz choice no longer applies to rooms
        args = ["wifi-direct", "listen", "--ask"]
        self._wsubmit(app, args, cb, 60.0)

    def _host_tick(self, app):
        if self._wjobs or self.host_since is None and self.relaunch_at is None:
            return
        now = app.now()
        st = app.status.get("state") or "idle"
        pair = app.status.get("pair") if isinstance(app.status.get("pair"), dict) else {}
        if st == "connected":
            self._close_consent(app)
            ptlog_info("wifi room: linked with %s" % (app.status.get("peer_name") or "?"))
            self.mode, self.sel_id, self.host_since = "progress", None, None
            self.started, self.action_key = now, "tr.connecting"
            return
        if st == "pairing" and pair.get("state") == "pending" and not pair.get("local_confirmed"):
            key = pair.get("code") or "?"
            if self.asked != key and not app.dialog:
                self.asked = key
                name = pair.get("peer_name") or app.status.get("peer_name") or app.tr("wifi.someone")
                ptlog_info("wifi room: %s wants to link: asking the user" % name)
                app.ask(app.tr("wifi.wants_link", name=name), lambda: self._host_answer(app, True),
                        yes_no=True, on_no=lambda: self._host_answer(app, False))
                self.consent = app.dialog
            return
        if self.consent is not None and st != "pairing":          # the guest left / the question timed out
            ptlog_info("wifi room: the request ended before an answer (%s)" % st)
            self._close_consent(app)
        if self.relaunch_at is not None:
            if now >= self.relaunch_at:
                self._host_listen(app)
            return
        if st not in ("error", "idle"):
            self.host_live = True                  # connecting / searching / pairing: healthy, keep waiting
            return
        msg = app.status.get("message")
        fresh_error = st == "error" and msg not in (None, "msg.disconnected")
        if self.host_since is not None and now - self.host_since > 1.0 and (
                self.host_live or fresh_error or now - self.host_since > self.START_GRACE_S):
            why = msg or st
            quick = now - self.host_since < self.QUICK_FAIL_S and self.asked is None
            self.quick_fails = self.quick_fails + 1 if quick else 0
            if self.quick_fails >= self.QUICK_FAILS:
                ptlog_info("wifi room: closed: the room ended %d times right after opening (%s)" % (self.quick_fails, why))
                self.mode, self.host_since = "menu", None
                app.info(app.msg(why) if why != st else app.tr("msg.unknown_error"))
                return
            ptlog_info("wifi room: attempt ended (%s): opening the room again" % why)
            self.asked, self.host_since, self.relaunch_at = None, None, now + self.RELAUNCH_S

    def _host_answer(self, app, yes):
        self.consent = None
        name = (app.status.get("pair") or {}).get("peer_name") or app.status.get("peer_name") or "?"
        ptlog_info("wifi room: %s %s" % ("accepted" if yes else "declined", name))

        def cb(res):
            if not res.ok:
                ptlog_info("wifi room: pair %s failed: %s" % ("confirm" if yes else "reject", res.error))
            app.refresh_status()
        self._wsubmit(app, ["pair", "confirm" if yes else "reject"], cb, 20.0)

    # guest -----------------------------------------------------------------------------------
    radio5 = None                  # searcher: does this radio receive 5 GHz (`wifi-direct scan` radio_5ghz)
    search_since = None
    HINT_24_S = 15.0               # nothing found this long on a 2.4-only radio: say why that may be

    def _search_start(self, app):
        self.search_since = app.now()
        self.mode, self.sel_id = "search", None
        self.joining, self.next_scan = None, 0.0
        ptlog_info("wifi room: search")

    def _search_tick(self, app):
        if self._wjobs:
            return
        now = app.now()
        if self.joining:
            self._join_tick(app, now)
            return
        if now >= self.next_scan:
            self._scan_once(app)

    def _scan_once(self, app):
        def cb(res):
            now = app.now()
            self.next_scan = now + self.SCAN_GAP_S
            if not res.ok:
                if res.error in ("msg.p2p_unsupported", "msg.no_root"):
                    app.info(app.error_text(res))
                    self.mode = "menu"
                return
            data = res.data if isinstance(res.data, dict) else {}
            for p in data.get("peers") or []:
                if not (isinstance(p, dict) and p.get("addr")):
                    continue
                kind = p.get("kind") or "console"
                pid = str(p.get("id") or p.get("mac_tail") or (("server:" + str(p.get("name") or p["addr"]))
                          if kind == "server" else (p.get("name") or p["addr"])))
                if pid not in self.found:
                    ptlog_info("wifi room: found %s" % (p.get("name") or pid))
                self.found[pid] = {"name": str(p.get("name") or pid), "addr": p["addr"], "seen": now,
                                   "mac_tail": p.get("mac_tail"), "kind": kind,
                                   "band": p.get("band") if p.get("band") in ("2.4", "5") else None}
            if "radio_5ghz" in data:
                self.radio5 = data.get("radio_5ghz")
            for k in [k for k, v in self.found.items() if now - v["seen"] > self.FOUND_TTL_S]:
                ptlog_info("wifi room: %s is gone" % self.found[k]["name"])
                del self.found[k]
            if self.found and not ((self.sel_id or "").startswith("room:") and self.sel_id[5:] in self.found):
                if self.sel_id in (None, "cancel-call") or (self.sel_id or "").startswith("room:"):
                    self.sel_id = "room:" + self.rooms()[0][0]
        self._wsubmit(app, ["wifi-direct", "scan"], cb, 45.0)

    def rooms(self):
        return sorted(self.found.items(),
                      key=lambda kv: (0 if kv[1].get("kind") == "server" else 1, kv[1]["name"], kv[0]))

    def room_names(self):
        """[(id, display name)]: short names; the same name twice is told apart by the MAC tail, else a number."""
        found = self.rooms()
        base = [short_name(p["name"], i) for i, (_pid, p) in enumerate(found)]
        out = []
        for i, (pid, p) in enumerate(found):
            n = base[i]
            if base.count(n) > 1:
                tail = str(p.get("mac_tail") or "")
                suffix = " (%s)" % tail if tail else " %d" % (i + 1)
                n = n[:SHORT_NAME - len(suffix)] + suffix
            out.append((pid, n))
        return out

    def _join(self, app, pid):
        p = self.found.get(pid)
        if not p:
            return
        self.joining, self.join_until, self.sel_id = pid, app.now() + self.CALL_TIMEOUT_S, "cancel-call"
        ptlog_info("wifi room: joining %s" % p["name"])

        def cb(res):
            if not res.ok:
                ptlog_info("wifi room: join %s failed: %s" % (p["name"], res.error))
                self.joining = None
                if not self._conflict(app, res, lambda: self._join(app, pid)):
                    app.info(app.error_text(res))
            app.refresh_status()
        self._wsubmit(app, ["wifi-direct", "connect", p["addr"]], cb, 60.0)

    def _is_phone_join(self, pid):
        p = self.found.get(pid) or {}
        return p.get("kind") == "server" or str(p.get("addr") or "").startswith("ap:DIRECT-PT-")

    def _join_tick(self, app, now):
        st = app.status.get("state") or "idle"
        name = self._name(self.joining)
        if st == "connected":
            ptlog_info("wifi room: linked with %s" % name)
            self.mode, self.sel_id, self.joining = "progress", None, None
            self.started, self.action_key = now, "tr.connecting"
            return
        if st == "error":
            msg = app.status.get("message")
            ptlog_info("wifi room: join %s ended: %s" % (name, msg))
            self.joining = None
            app.info(app.tr("wifi.declined", name=name) if msg == "msg.pair_rejected"
                     else app.msg(msg or "msg.unknown_error"))
            self._rooms_stop(app, "join ended")
            return
        if now >= self.join_until:
            is_phone = self._is_phone_join(self.joining)
            ptlog_info("wifi room: no answer from %s within %ds" % (name, self.CALL_TIMEOUT_S))
            self.joining = None
            app.info(app.tr("msg.phone_pair_timeout") if is_phone else app.tr("wifi.no_answer", name=name))
            self._rooms_stop(app, "no answer")

    # rows --------------------------------------------------------------------------------------
    def _host_rows(self, app):
        t = app.tr
        rows = []
        rows.append(text(t("wifi.host_waiting", name=short_name(app.device_name, 0)), "ok"))
        rows[-1].in_scene = True
        rows.append(text(t("wifi.host_hint")))
        st = app.status
        band, note = st.get("room_band"), st.get("room_band_note")
        if note in BAND_ROOM_NOTE and app.settings.wifi_band == "5":
            rows.append(text(t(BAND_ROOM_NOTE[note]), "warn"))
        elif note and app.settings.wifi_band == "5":
            why = t(BAND_SHORT[note]) if note in BAND_SHORT else str(note)
            rows.append(text(t("band.fallback", why=why), "warn"))
        elif band == "5":
            rows.append(text(t("band.room_5"), "ok"))
            rows.append(text(t("band.hint_24only")))
        rows.append(item("room-close", t("wifi.close_room")))
        return rows

    def _search_rows(self, app):
        t = app.tr
        rows = device_rows(app)
        if self.joining:
            rows.append(text(t("wifi.calling", name=self._name(self.joining)), "warn"))
            rows.append(item("cancel-call", t("wifi.cancel_call")))
            return rows
        found = self.room_names()
        if found:
            rows.append(head(t("wifi.rooms")))
            for pid, n in found:
                info = self.found.get(pid) or {}
                band = info.get("band")
                label = t("wifi.room", name=n)
                if info.get("kind") == "server":
                    label += " (" + t("wifi.server") + ")"
                if band:
                    label += "  " + t(BAND_BADGE[band])
                rows.append(item("room:" + pid, label))
        else:
            rows.append(text(t("wifi.searching_rooms")))
            if self.radio5 is False and self.search_since is not None and \
                    app.now() - self.search_since > self.HINT_24_S:
                rows.append(text(t("band.hint_search_24only"), "warn"))
        return rows

    def _rooms_scene(self, app):
        t = app.tr
        if self.mode == "host":
            return {"kind": "buddy", "mode": "look", "t0": 0.0, "tone": "ok",
                    "label": t("wifi.host_waiting", name=short_name(app.device_name, 0))}
        found = self.room_names()
        names = [n for _pid, n in found]
        sel = None
        cur = self.joining or ((self.sel_id or "")[5:] if (self.sel_id or "").startswith("room:") else None)
        for i, (pid, _p) in enumerate(found):
            if pid == cur:
                sel = i
        if self.joining:
            label, tone = t("wifi.calling_short", name=short_name(self._name(self.joining), 0)), "warn"
        elif names:                                    # the list below has the "Rooms found" heading
            label, tone = t("wifi.searching_short"), "ok"
        else:
            label, tone = t("wifi.searching_short"), "warn"
        return {"kind": "rooms", "names": names, "sel": sel, "label": label, "tone": tone}

    def _rooms_tick(self, app):
        if self.caps is None or self.busy:
            return
        if self.mode == "menu" and self.join_only() and not self.auto_search_done and not self.problems():
            self.auto_search_done = True               # join-only radio: straight to the search
            ptlog_info("wifi room: this console cannot create a room (join-only): searching")
            self._search_start(app)
        if self.mode == "host":
            self._host_tick(app)
        elif self.mode == "search":
            self._search_tick(app)

    # -- leaving: B tears an attempt down at once; an established link stays ---------------------
    TEARDOWN_KINDS = ("usb", "wifi-direct")

    def attempt_running(self, app):
        st = app.status.get("state") or "idle"
        return (st in ("searching", "connecting", "pairing", "waiting_usb") or self.cc_active
                or self.rooms_on() or self._wjobs > 0)

    def leave(self, app):
        st = app.status.get("state") or "idle"
        if st == "connected":                      # B keeps an established link (go and play); "Disconnect" ends it
            ptlog_info("leaving %s: link kept" % self.kind)
            self._wtoken += 1
            self.cancel_busy()
            self._pop_keep(app)
            return
        if self.kind == "wifi-direct":
            args = ["wifi-direct", "restore"]      # attempt stopped + Wi-Fi exactly as at app start
        else:
            args = ["disconnect"] if self.attempt_running(app) or self.mode == "progress" else None
        self._teardown_and_pop(app, args)

    def _pop_keep(self, app):
        self.cc_active = False
        self._wtoken += 1
        app.pop()

    def _teardown_and_pop(self, app, args):
        self._wtoken += 1
        self._close_consent(app)
        self.cancel_busy()
        self.cc_active = False
        if args:
            ptlog_info("leaving %s: %s" % (self.kind, " ".join(args)))
            app._pending_teardown += 1

            def _done(r):
                app._pending_teardown = max(0, app._pending_teardown - 1)
                app.refresh_status()
                if app._quit_when_teardown_done and app._pending_teardown == 0:
                    app.quit = True
            app.worker.submit(args, _done, 60.0)
            if (app.status.get("state") or "idle") in ("searching", "connecting", "pairing", "waiting_usb"):
                app.status = dict(app.status, state="idle")     # no lingering "in progress" indicator
        app.pop()

    ADAPTER_POLL_S = 2.0

    def _adapter_tick(self, app):
        """No Wi-Fi adapter: look for one every 2 s (sysfs listing only); when it appears, read the
        capabilities again and go on by itself."""
        if self.kind != "wifi-direct" or (self.caps or {}).get("wifi_adapter") is not False or self.busy:
            return
        now = app.now()
        if now < getattr(self, "_adapter_next", 0.0):
            return
        self._adapter_next = now + self.ADAPTER_POLL_S
        found = wifi_ifaces_now()
        if found:
            ptlog_info("wifi: adapter plugged in: %s; reading the capabilities again" % ", ".join(found))
            self.load_caps(app)

    def on_tick(self, app):
        self._adapter_tick(app)
        self.on_tick_cc(app)
        if self.kind == "wifi-direct":
            self._rooms_tick(app)
        if (self.kind == "usb" and self.mode == "menu" and self.caps is not None and not self.busy
                and self._power_ok is not False and not self.muos_link().get("available")
                and app.now() >= self._power_next):
            self._power_next = app.now() + 6.0           # safety net until the call finishes

            def cb(res):
                self._power_next = app.now() + self.POWER_POLL_SECONDS
                if res.ok and isinstance(res.data, dict) and "vbus_out" in res.data:
                    self.power, self._power_ok, self._power_fail = res.data, True, 0
                else:
                    self._power_fail += 1
                    if self._power_fail >= 2:           # old backend / unreadable: hide the indicator
                        self._power_ok, self.power = False, None
            self.poll_job(app, ["usb", "power"], cb, 5.0)

    def power_badge(self, app):
        """The indicator, drawn pinned inside the scene (never scrolls): {"icon", "text", "tone"} or None."""
        st = self.power_state()
        if not st or self.muos_link().get("available"):
            return None
        return {"icon": "pwr-" + st, "text": app.tr(self.POWER_KEY[st]),
                "tone": {"on": "warn", "off": "ok", "unknown": None}[st]}

    def _power_off(self, app):
        def cb(res):
            if not res.ok:
                app.info(app.error_text(res))
                return
            if isinstance(res.data, dict) and "vbus_out" in res.data:
                self.power, self._power_ok = res.data, True
            self._power_next = 0.0                       # refresh the indicator right away
        self.job(app, ["usb", "power-off"], "common.working", cb, 15.0)

    def needs_power_confirm(self):
        """Ask before giving power only when the port power or the incoming power cannot be read."""
        if self.power_state() in (None, "unknown"):
            return True
        return self.power.get("power_in") is None

    def _cc_stop(self, app):
        """Leaving the cable screen before it connected: stop the waiting session (the backend restores the role)."""
        if self.cc_active:
            self.cc_active = False
            self.usb_role = None
            app.worker.submit(["disconnect"], lambda r: app.refresh_status(), 30.0)

    def on_leave(self, app):
        if self.mode == "menu":
            self._cc_stop(app)
        if self.kind == "wifi-direct" and (getattr(app, "wifi_driver", None) or {}).get("active"):
            # v0.10.12: leaving Wi-Fi: the console's own Wi-Fi driver back (kept until the link ends if one runs).
            # Marked inactive at once (field 2026-12-12: Wi-Fi entered again 3 s later, before the release ran, was
            # taken as "still loaded" and the game ran on the original driver): entering again queues a load, and the
            # worker runs it after this release.
            app.wifi_driver["active"] = None
            from . import update
            if (app.status or {}).get("state") in update.LIVE:      # the link keeps it: nothing to wait for
                app.worker.submit(["wifi", "driver", "release"], lambda res: None, 60.0)
            else:
                app.push(DriverScreen("release"))

    def _give_power(self, app, confirmed=False):
        def go():
            def cb(res):
                if not res.ok:
                    if self._conflict(app, res, lambda: self._give_power(app)):
                        pass
                    elif res.error == "msg.usb_power_incoming":
                        app.info(app.tr("msg.usb_power_incoming"))
                    else:
                        app.info(app.error_text(res))
                    self._power_next = 0.0
                    return
                self.cc_active, self.usb_role = False, "transmit"
                self.reply, self.action_key = res.data, "tr.starting"
                self.mode, self.started, self.sel_id = "progress", app.now(), None
                app.refresh_status()
            self.job(app, ["usb", "start", "--role", "transmit"], "tr.starting", cb, 60.0)
        if confirmed:
            go()
        elif self.needs_power_confirm():
            app.ask(self.transmit_confirm_text(app), go, yes_no=True)
        else:
            go()

    def on_tick_cc(self, app):
        if self.cc_active and (app.status.get("state") or "idle") in ("connected", "error"):
            self.cc_active, self.mode, self.sel_id = False, "progress", None

    def transmit_confirm_text(self, app):
        t = app.tr
        s = t("tr.usb_transmit_confirm")
        st = self.power_state()
        if st:
            s += "\n" + t(self.POWER_KEY[st])
            if st == "unknown":
                s += "\n" + t("tr.usb_power_unreadable")
        return s

    def muos_link(self):
        """caps.usb_muos_link ({available, enabled, cable, iface}); {} on other firmwares / old backends."""
        m = (self.caps or {}).get("usb_muos_link")
        return m if isinstance(m, dict) else {}

    def can_receive(self):
        roles = (self.caps or {}).get("usb_roles")
        return not (isinstance(roles, dict) and roles.get("receive") is False)

    def has_host_net(self):
        """caps.usb_host_net: USB-ethernet host drivers (needed to talk to a gadget through an OTG adapter)."""
        return (self.caps or {}).get("usb_host_net") is not False

    def notes(self):
        probs = set(self.problems())
        out = []
        for n in (self.caps or {}).get("notes") or []:
            if isinstance(n, str) and n not in probs and n not in out:
                out.append(n)
        return out

    # -- rows -------------------------------------------------------------------------
    def rows(self, app):
        t = app.tr
        if self.mode == "host":
            return self._host_rows(app)
        if self.mode == "search":
            return self._search_rows(app)
        if self.mode == "progress":
            return self._progress_rows(app)
        rows = []
        probs = self.problems()
        if self.caps_err is not None:
            rows.append(text(app.error_text(self.caps_err), "bad"))
        if probs:
            rows.append(head(t("tr.problems")))
            rows += [text(app.msg(p), "warn") for p in probs]
            if "msg.p2p_unsupported" in probs:
                rows.append(text(t("msg.try_hotspot")))
        notes = self.notes()
        if notes:
            rows.append(head(t("tr.notes")))
            rows += [text(app.msg(n)) for n in notes]
        ready = self.caps is not None and not probs
        if ready and self.kind not in ("usb", "wifi-direct"):   # (USB: room for its rows; Wi-Fi: the room choice)
            rows.append(text(t("tr.ready"), "ok"))
        if self.caps_err is not None:
            rows.append(item("retry", t("common.retry")))
            return rows
        if self.kind == "wifi-direct":
            # two roles: one console creates a room (be found), the other searches for it
            rows.append(item("room-create", t("wifi.create_room"), ready and not self.join_only(), icon="hotspot"))
            rows.append(item("room-search", t("wifi.search_rooms"), ready, icon="diag"))
            if self.join_only():                  # no access point possible here: say why "Create room" is off
                rows.append(text(t("wifi.create_unsupported"), "warn"))
            elif ready:
                rows.append(text(t("wifi.rooms_intro")))
        elif self.kind == "usb":
            # Step 1: which cable; step 2: the role (cc) or which console has the OTG adapter (otg).
            # When the console already reports "USB not available" the cable text just points to Wi-Fi.
            cable_warn = text(t("tr.usb_cable_short" if "msg.usb_unsupported" in probs else "tr.usb_cable"), "warn")
            if self.muos_link().get("available"):
                # muOS links the consoles itself (Device Link): no cable / role / OTG questions
                on = self.muos_link().get("enabled") is not False
                rows.append(text(t("tr.muos_link_info")))
                if not on:
                    rows.append(text(t("tr.muos_link_off"), "warn"))
                rows.append(item("usb-muos", t("tr.muos_link_start"), ready and on))
                rows.append(text(t("tr.usb_cable_data"), "warn"))
            elif self.usb_step == "choice" and self.host_only():
                # R36S / no role detection: this console can only give power (forced host, confirmed)
                rows.append(item("cable-usb", t("tr.usb_cable_give"), ready))
                if self.r36s():
                    rows.append(text(t("tr.r36s_cable_short"), "warn"))
                elif self.rk3326_legacy():
                    rows.append(text(t("tr.rk3326_cable_short"), "warn"))
                rows.append(text(t("tr.usb_otg_warning"), "bad"))
                rows.append(text(t("tr.usb_port_rule")))
                rows.append(cable_warn)
                rows.append(item("usb-advanced", t("tr.usb_advanced")))
            elif self.usb_step == "choice":
                # one option: the automatic mode (the ID pin / the peer decides who gives power)
                rows.append(item("cable-usb", t("tr.usb_cable_auto"), ready))
                if self.rk3326_legacy():
                    rows.append(text(t("tr.rk3326_cable_short"), "warn"))
                rows.append(text(t("tr.usb_otg_warning"), "bad"))
                if (self.caps or {}).get("otg_wifi_dongle"):
                    rows.append(text(t("msg.otg_wifi_dongle"), "warn"))
                rows.append(text(t("tr.usb_port_rule")))
                rows.append(text(t("tr.usb_otg_note")))
                rows.append(cable_warn)
                rows.append(item("usb-advanced", t("tr.usb_advanced")))
            else:
                # Advanced (diagnostics): the power role chosen by hand
                can_tx = self.can_transmit()
                rows.append(text(t("tr.usb_manual_info")))
                rows.append(item("usb-receive", t("tr.usb_manual_receive"), ready and not self.host_only()))
                rows.append(item("usb-give", t("tr.usb_manual_give"), ready))
                if not can_tx and self.caps is not None:
                    rows.append(text(t("tr.usb_no_transmit"), "warn"))
            if (self.power_state() == "on" and not self.muos_link().get("available")
                    and (app.status.get("state") or "idle") in ("idle", "error")):
                rows.append(item("usb-power-off", t("tr.usb_power_off")))
        elif self.kind == "hotspot":
            rows += [item("hotspot-start", t("tr.start_hotspot"), ready),
                     item("hotspot-join", t("tr.join_hotspot"), ready)]
        else:
            rows.append(item("lan", t("tr.start_lan"), ready))
        return rows

    def scene(self, app):
        t = app.tr
        if self.rooms_on():
            return self._rooms_scene(app)
        sc = self._scene_state(app, t)
        if self.kind == "usb" and self.mode == "progress":
            role = usb_role_of(app.status) or self.usb_role
            if app.status.get("usb_via") == "muos-link" or self.usb_role == "muos-link":
                role = None                     # muOS decides the power direction: plain cable picture
            if self.usb_role == "otg" and role in (None, "otg"):
                det = app.status.get("usb_detected")
                role = {"host": "host", "device": "receive"}.get(det)
            if role in ("transmit", "host"):
                sc["power"] = "left"            # this console (left in the drawing) gives power
        return sc

    def _scene_state(self, app, t):
        kind = "cable" if self.kind == "usb" else "wifi"
        state = app.status.get("state") or "idle"
        now = app.now()
        if self.mode != "progress":
            searching = bool(self.busy) and self.kind == "wifi-direct"
            sc = {"kind": kind, "state": "waiting" if searching else "idle",
                  "label": t("tr.scanning") if searching else None, "tone": "warn"}
            if self.kind == "usb":
                sc["lines"] = 3      # smaller picture: the steps below must stay visible
                if self.cc_active:
                    sc.update(state="waiting", label=t("tr.art_waiting"))
                b = self.power_badge(app)
                if b:
                    sc["badge"], sc["lines"] = b, 4
            return sc
        if state != self._anim_state:
            # first look already connected: no animation; otherwise animate from now
            self._anim_since = now - (10.0 if self._anim_state is None else 0.0)
            self._anim_state = state
        p = min(1.0, (now - self._anim_since) / 0.6)
        if state == "connected":
            return {"kind": kind, "state": "connected", "p": p, "label": t("tr.art_success"), "tone": "ok"}
        if state == "error":
            return {"kind": kind, "state": "idle", "label": t("state.error"), "tone": "bad"}
        if state in ("connecting", "pairing"):
            return {"kind": kind, "state": "joining", "p": p, "label": t("state." + state), "tone": "warn"}
        if self.kind == "usb" and state == "waiting_usb" and app.status.get("usb_attach") == "configured":
            # the picture's caption too: on small screens the rows below may be scrolled away
            return {"kind": kind, "state": "waiting", "label": t("msg.usb_negotiating"), "tone": "ok"}
        if self.kind == "usb":
            return {"kind": kind, "state": "waiting", "label": t("tr.usb_waiting_other"), "tone": "warn"}
        return {"kind": kind, "state": "waiting", "label": t("tr.art_waiting"), "tone": "warn"}

    def _progress_rows(self, app):
        t = app.tr
        st = app.status
        state = st.get("state") or "idle"
        rows = device_rows(app) + [kv(t("status.state"), t("state." + state) if app.i18n.has("state." + state) else state)]
        if self.kind == "usb" and st.get("usb_hint"):
            rows.append(text(app.msg(st["usb_hint"]), "warn"))     # e.g. the cable keeps dropping: swap it
        ssid = self.reply.get("ssid")
        pw = self.reply.get("passphrase") or self.reply.get("psk") or self.reply.get("password")
        if ssid:
            rows.append(kv(t("tr.ssid"), ssid))
        if pw:
            rows.append(kv(t("tr.passphrase"), pw))
        if state == "connected" and st.get("peer_kind") == "muos":
            # stock muOS Device Link on the other console (no PixelTether there): no pairing
            rows.append(text(t("link.muos_stock"), "ok"))
            rows.append(text(t("cores.muos_peer_note")))
            rows.append(item("open-status", t("menu.status")))
            rows.append(item("link-disconnect", t("menu.disconnect")))
        elif state == "connected":
            rows.append(text(t("msg.connected"), "ok"))
            if st.get("peer_name"):
                rows.append(kv(t("status.peer_name"), st["peer_name"]))
            rows.append(item("open-status", t("menu.status")))
            rows.append(item("link-disconnect", t("menu.disconnect")))
        elif state == "error":
            rows.append(text(app.msg(st.get("message") or "msg.unknown_error"), "bad"))
            rows.append(item("again", t("common.retry")))
        elif state == "waiting_usb":
            if st.get("usb_attach") == "configured":
                rows.append(text(t("msg.usb_negotiating"), "ok"))
            else:
                rows.append(text(t("tr.usb_waiting_other"), "warn"))
            role = self.power_role(app)
            if role:                                     # plain info: the backend decided it
                rows.append(text(t("usb.giving_power" if role == "give" else "usb.receiving_power"), "ok"))
            rows.append(text(t("tr.usb_otg_warning"), "bad"))
            rows.append(text(t("tr.usb_port_rule")))
            rows.append(text(t("tr.usb_otg_note")))
            if self.no_contact(app):
                rows.append(text(t("tr.usb_no_contact"), "warn"))
        elif state == "pairing":
            rows.append(text(t("pair.waiting")))
            rows.append(item("open-pair", t("pair.title")))
        else:
            rows.append(text(t(self.action_key)))
        rows.append(item("cancel", t("tr.cancel")))
        return rows

    NO_CONTACT_SECONDS = 15.0

    def power_role(self, app):
        """"give" / "receive" once known (automatic mode: detected by the backend), else None."""
        if self.kind != "usb":
            return None
        if self.usb_role == "otg":
            return {"host": "give", "device": "receive"}.get(app.status.get("usb_detected"))
        return {"transmit": "give", "host": "give", "receive": "receive"}.get(self.usb_role)

    def no_contact(self, app):
        """15 s waiting for the cable with no USB contact at all (no enumeration, not configured)."""
        st = app.status
        waiting = (self.mode == "progress" and (st.get("state") or "idle") == "waiting_usb") or \
            (self.mode == "menu" and self.cc_active)
        return (waiting and bool(self.started) and app.now() - self.started >= self.NO_CONTACT_SECONDS
                and st.get("usb_attach") not in ("attached", "configured"))

    def spinning(self, app):
        if self.rooms_on():
            return False                 # Pixelthe is the animation (floating rooms / host looking around)
        if self.mode != "progress":
            return False
        return (app.status.get("state") or "idle") in self.ACTIVE_STATES

    def allow_lang(self, app):
        return self.mode != "progress" and not self.busy       # a running link/progress view: no surprises

    # -- actions ----------------------------------------------------------------------
    def on_accept(self, app, row):
        i = row.id
        if i == "retry":
            self.load_caps(app)
        elif i == "room-create":
            self._host_start(app)
        elif i == "room-search":
            self._search_start(app)
        elif i.startswith("room:"):
            self._join(app, i[len("room:"):])
        elif i == "cancel-call":
            ptlog_info("wifi room: join %s cancelled" % self._name(self.joining))
            self.joining, self.next_scan = None, 0.0
            self._rooms_stop(app, "join cancelled")
        elif i == "room-close":
            self._room_back(app)
        elif i == "cable-usb" and self.host_only():
            def give():
                self.usb_role = "transmit"
                self._give_power(app, confirmed=True)
            app.ask(self.host_only_dialog(app), give, tone="warn", hints=[("A", "hint.continue"), ("B", "hint.back")],
                    art={"kind": "scared", "t0": app.now()})
        elif i == "cable-usb":                 # automatic: the ID pin / the peer decides (backend), no role question
            def go():
                if (self.caps or {}).get("otg_wifi_dongle"):
                    app.info(app.tr("msg.otg_wifi_dongle"))    # still starts: it links once the adapter is unplugged
                self.usb_role = "otg"
                self._start(app, ["usb", "start", "--role", "otg"], "tr.starting")
            # every time (it covers the moment of plugging in): OTG to OTG may damage both ports.
            # A continues at once, B goes back; no delay.
            # RK3326 legacy port: the short popup text also covers the OTG to OTG risk (it must fit the popup)
            msg = app.tr("tr.rk3326_cable_popup" if self.rk3326_legacy() else "tr.usb_otg_warning_dialog")
            app.ask(msg, go, tone="warn", hints=[("A", "hint.continue"), ("B", "hint.back")],
                    art={"kind": "scared", "t0": app.now()})     # same scared-Pixelthe popup on every console
        elif i == "usb-advanced":
            self.usb_step, self.sel_id = "advanced", None
        elif i == "usb-receive":
            self.usb_role = "receive"
            self._start(app, ["usb", "start", "--role", "receive"], "tr.starting")
        elif i == "usb-muos":
            self.usb_role = "muos-link"        # muOS decides who gives power: no confirm
            self._start(app, ["usb", "start", "--role", "muos-link"], "tr.starting")
        elif i == "usb-give":
            self._give_power(app)
        elif i == "usb-power-off":
            self._power_off(app)
        elif i == "hotspot-start":
            self._start(app, ["hotspot", "start"], "tr.starting")
        elif i == "hotspot-join":
            self._start(app, ["hotspot", "join"], "tr.connecting")
        elif i == "lan":
            self._start(app, ["lan", "start"], "tr.starting")
        elif i == "open-status":
            app.push(StatusScreen())
        elif i == "link-disconnect":              # explicit: end the link now, no question
            self._teardown_and_pop(app, ["wifi-direct", "restore"] if self.kind == "wifi-direct" else ["disconnect"])
        elif i == "open-pair":
            app.push(PairScreen())
        elif i == "again":
            self.mode = "menu"
            self.sel_id = None
        elif i == "cancel":
            app.ask(app.tr("disc.confirm"), lambda: self._cancel(app))

    def _conflict(self, app, res, retry):
        """msg.already_active while connected: ask "Disconnect and continue?" instead of a dead-end box."""
        if res.error != "msg.already_active" or (app.status.get("state") or "idle") != "connected":
            return False

        def go():
            def done(r):
                app.refresh_status()
                if r.ok:
                    retry()
                else:
                    app.info(app.error_text(r))
            self.job(app, ["disconnect"], "common.working", done, 30.0)
        app.ask(app.tr("disc.continue"), go, yes_no=True)
        return True

    def _start(self, app, args, action_key):
        def cb(res):
            if not res.ok:
                if not self._conflict(app, res, lambda: self._start(app, args, action_key)):
                    app.info(app.error_text(res))
                return
            self.reply = res.data
            self.action_key = action_key
            self.mode = "progress"
            self.started = app.now()
            self.sel_id = None
            app.refresh_status()
        self.job(app, args, "tr.starting", cb, 60.0)

    def _cancel(self, app):
        def cb(res):
            app.refresh_status()
            self.mode = "menu"
            self.reply = {}
            self.sel_id = None
            app.info(app.tr("msg.disconnected") if res.ok else app.error_text(res))
        self.job(app, ["disconnect"], "common.working", cb, 30.0)

    def _room_back(self, app):
        """B in a room: back to the role choice (the access point / the join attempt ends)."""
        was = self.mode
        self._close_consent(app)
        stop = was == "host" or self.joining or self._wjobs
        self.mode, self.joining, self.host_since, self.relaunch_at = "menu", None, None, None
        self.sel_id = "room-create" if was == "host" else "room-search"
        ptlog_info("wifi room: back to the role choice (%s)" % ("room closed" if was == "host" else "search ended"))
        if stop:
            self._rooms_stop(app, "back")
        else:
            self._wtoken += 1

    def on_back(self, app):
        if self.rooms_on() and (app.status.get("state") or "idle") != "connected":
            self._room_back(app)
            return
        if self.kind == "usb" and self.mode == "menu" and self.usb_step != "choice":
            self.usb_step, self.sel_id = "choice", "usb-advanced"
            return
        if self.kind in self.TEARDOWN_KINDS:
            self.leave(app)      # an attempt ends at once; an established link asks first
            return
        app.pop()      # progress: leave the screen, the backend keeps running


# ---------------------------------------------------------------------------------------
class PairScreen(Screen):
    """Shows the 4-digit pairing code; the user confirms or rejects on both consoles."""
    title_key = "pair.title"
    POLL_SECONDS = 1.0

    def __init__(self):
        Screen.__init__(self)
        self.pair = {}
        self._next = 0.0

    def on_enter(self, app):
        self._next = 0.0
        self._poll(app)

    def _poll(self, app):
        self._next = app.now() + self.POLL_SECONDS

        def cb(res):
            if res.ok:
                self.pair = res.data
        self.poll_job(app, ["pair", "status"], cb, 10.0)

    def on_tick(self, app):
        if not self.busy and app.now() >= self._next:
            self._poll(app)

    def code(self, app):
        c = self.pair.get("code") or app.status.get("pair_code")
        return str(c).zfill(4) if c not in (None, "") else None

    def spinning(self, app):
        return (app.status.get("state") or "idle") == "pairing" and not self.code(app)

    def allow_lang(self, app):
        return False                                             # the pairing code is being confirmed

    def scene(self, app):
        state = app.status.get("state") or "idle"
        if state == "connected":
            link = "cable" if app.status.get("transport") == "usb" else "wifi"
            return {"kind": link, "state": "connected", "label": app.tr("tr.art_success"), "tone": "ok"}
        if state != "pairing":
            return None
        return {"kind": "pair", "code": self.code(app)}

    def rows(self, app):
        t, st = app.tr, app.status
        state = st.get("state") or "idle"
        rows = device_rows(app)
        if state == "connected":
            rows.append(text(t("msg.connected"), "ok"))
            rows.append(item("open-status", t("menu.status")))
            return rows
        if state != "pairing":
            err = st.get("message") if state == "error" else None
            err = err or self.pair.get("error") or self.pair.get("message")
            rows.append(text(app.msg(err) if err else t("msg.cancelled"), "bad" if err else None))
            rows.append(item("close", t("pair.close")))
            return rows
        code = self.code(app)
        if not code:
            rows.append(text(t("pair.waiting")))
            return rows
        rows.append(head(t("pair.code")))
        rows.append(text("   ".join(code), "ok"))
        rows[-1].in_scene = rows[-2].in_scene = True      # the big code between the consoles
        rows.append(text(t("pair.check")))
        left = self.pair.get("seconds_left", self.pair.get("timeout_s"))
        if left is not None:
            rows.append(kv(t("pair.time_left"), fmt_duration(left)[3:]))
        if self.pair.get("auto") or self.pair.get("authenticated"):
            rows.append(text(t("pair.auto")))
        if self.pair.get("local_confirmed"):
            rows.append(text(t("pair.waiting_peer"), "warn"))
        else:
            rows.append(item("confirm", t("pair.confirm")))
        rows.append(item("reject", t("pair.reject")))
        return rows

    def on_accept(self, app, row):
        i = row.id
        if i == "confirm":
            def cb(res):
                app.refresh_status()
                if res.ok:
                    self.pair = dict(self.pair, local_confirmed=True)
                    self._next = 0.0
                else:
                    app.info(app.error_text(res))
            self.job(app, ["pair", "confirm"], "pair.confirming", cb, 20.0)
        elif i == "reject":
            def cb2(res):
                app.refresh_status()
                if res.ok:
                    app.pop()
                    app.info(app.tr("msg.pair_rejected"))
                else:
                    app.info(app.error_text(res))
            self.job(app, ["pair", "reject"], "pair.rejecting", cb2, 20.0)
        elif i == "open-status":
            app.pop()
            app.push(StatusScreen())
        elif i == "close":
            app.pop()


# ---------------------------------------------------------------------------------------
def usb_role_of(status):
    """'receive' / 'transmit' from the status of a USB link, else None (old backends, other links)."""
    if status.get("transport") != "usb":
        return None
    role = status.get("role")
    return role if role in ("receive", "transmit", "host") else None


class StatusScreen(Screen):
    title_key = "status.title"

    def __init__(self):
        Screen.__init__(self)
        self.rom_local = None       # (value, until)

    def _rom_value(self, app):
        if self.rom_local and app.now() < self.rom_local[1]:
            return self.rom_local[0]
        return bool(app.status.get("rom_share"))

    def rows(self, app):
        t, st = app.tr, app.status
        state = st.get("state") or "idle"
        tr_ = st.get("transport")
        role = st.get("role")
        prof = st.get("profile")
        prot = st.get("protection") if isinstance(st.get("protection"), dict) else {}
        sid = st.get("session_id")
        muos = tr_ == "usb" and st.get("usb_via") == "muos-link"
        via = st.get("usb_via") if tr_ == "usb" else None
        rows = device_rows(app) + [
            kv(t("status.state"), t("state." + state) if app.i18n.has("state." + state) else state),
            kv(t("status.transport"), t("transport." + tr_) if tr_ else t("common.none")),
            kv(t("status.usb_link"), t("status.muos_link")) if muos else
            kv(t("status.usb_role" if usb_role_of(st) else "status.role"),
               (t("role.usb_host" if usb_role_of(st) == "host" else "role." + role)
                if app.i18n.has("role." + role) else role) if role else t("common.none")),
        ]
        if via and not muos:
            rows.append(kv(t("status.usb_via"), t("usbvia." + via) if app.i18n.has("usbvia." + str(via)) else str(via)))
        rows += [
            kv(t("status.local_ip"), st.get("local_ip") or "-"),
            kv(t("status.peer_ip"), st.get("peer_ip") or "-"),
            kv(t("status.peer_name"), short_name(st.get("peer_name"), 0) if st.get("peer_name") else "-"),
            kv(t("status.profile"), (t("profile." + prof) if app.i18n.has("profile." + str(prof)) else prof) if prof else "-"),
            kv(t("status.session"), str(sid)[:8] if sid else "-"),
        ]
        since = st.get("since")
        rows.append(kv(t("status.time"), fmt_duration(app.wall() - since) if state == "connected" and since else "-"))
        rows += [kv(t("status.rtt"), fmt_num(st.get("rtt_ms"), " ms")),
                 kv(t("status.jitter"), fmt_num(st.get("jitter_ms"), " ms")),
                 kv(t("status.loss"), fmt_num(st.get("loss_pct"), " %"))]
        applied = bool(prot.get("applied"))
        rows.append(kv(t("status.protection"), t("status.prot_on") if applied else t("status.prot_off")))
        if applied:
            rows.append(text(t("cable.protection_on"), "ok"))
        if as_list(prot.get("suspended")):
            rows.append(kv(t("status.suspended"), join_entries(prot.get("suspended"))))
        if as_list(prot.get("refused")):
            rows.append(text(t("msg.protection_refused"), "warn"))
            rows.append(kv(t("status.refused"), join_entries(prot.get("refused"))))
        if st.get("message"):
            rows.append(text(app.msg(st["message"]), "warn" if state == "error" else None))
        rows.append(item("diag", t("status.diag")))
        on = self._rom_value(app)
        rows.append(item("rom", "%s: %s" % (t("status.rom_share"), t("common.on") if on else t("common.off"))))
        rows.append(kv(t("status.version"), app_version()))
        rows += cores_rows(app)
        rows.append(item("update", t("menu.update")))
        return rows

    def scene(self, app):
        st = app.status
        if (st.get("state") or "idle") == "idle" and not st.get("transport"):
            # no link: Pixelthe, the mascot, says hello (drawn only while this screen is on top)
            return {"kind": "buddy", "mode": "happy", "t0": 0.0, "label": app.tr("status.pixelthe"), "tone": "ok"}
        return {"kind": "status", "link": "cable" if st.get("transport") == "usb" else "wifi",
                "connected": (st.get("state") or "idle") == "connected"}

    def on_accept(self, app, row):
        if row.id == "diag":
            app.push(DiagScreen())
        elif row.id == "cores-repair":
            app.push(CoresActionScreen("install"))
        elif row.id == "update":
            from . import update
            update.manual_check(app, self)
        elif row.id == "rom":
            new = not self._rom_value(app)

            def cb2(res):
                if res.ok:
                    self.rom_local = (new, app.now() + 5.0)
                    app.refresh_status()
                else:
                    app.info(app.error_text(res))
            self.job(app, ["rom-share", "on" if new else "off"], "common.working", cb2, 20.0)


# ---------------------------------------------------------------------------------------
class LinkModeScreen(Screen):
    """v0.8.2: the "Connection mode" popup right after a Wi-Fi link (never USB): Normal / Optimized / Turbo.
    The cursor starts on the last mode chosen (Optimized the first time). A applies the highlighted mode,
    B applies it too (B never leaves the link without a mode). Turbo asks first (more battery)."""
    title_key = "linkmode.title"
    MODES = ("normal", "low_latency", "turbo")

    def on_enter(self, app):
        self.sel_id = "mode:" + app.settings.link_mode

    def highlighted(self):
        m = (self.sel_id or "")[5:]
        return m if m in self.MODES else "low_latency"

    def rows(self, app):
        t = app.tr
        rows = [text(t("linkmode.desc"))]
        for m in self.MODES:
            rows.append(item("mode:" + m, t("profile." + m)))
        hl = self.highlighted()
        rows.append(text(t("linkmode.about_" + hl), "warn" if hl == "turbo" else None))
        return rows

    def hints(self, app):
        return [("A", "hint.select"), ("B", "linkmode.hint_keep"), ("D-pad", "hint.move")]

    def on_tick(self, app):
        if not app.connected and app.screen is self and not self.busy:
            log.info("connection mode popup closed: the link ended")
            app.pop()

    def on_accept(self, app, row):
        if row.id.startswith("mode:"):
            self.choose(app, row.id[5:])

    def on_back(self, app):
        self.choose(app, self.highlighted())

    def choose(self, app, mode):
        if mode == "turbo":
            app.ask(app.tr("profile.turbo_confirm"), lambda: self._apply(app, mode))
        else:
            self._apply(app, mode)

    def _apply(self, app, mode):
        log.info("connection mode chosen: %s", mode)
        if not app.settings.set_link_mode(mode):
            log.warning("connection mode not saved")

        def cb(res):
            if app.screen is self:
                app.pop()
            if res.ok:
                app.refresh_status()
                d = res.data or {}
                if as_list(d.get("failed")) or as_list(d.get("unsupported")):
                    log.info("connection mode %s partial: %s", mode, ptlog.clip(d))
            else:
                app.info(app.error_text(res))
        self.job(app, ["profile", "set", mode], "profile.applying", cb, 60.0)


class ProfileScreen(Screen):
    """Connection mode in Status: ptctl profile get | set <name> (Normal / Optimized / Turbo)."""
    title_key = "profile.title"
    PROFILES = ("normal", "low_latency", "turbo")
    LOCK_ERRORS = ("msg.session_active",)

    def __init__(self):
        Screen.__init__(self)
        self.current = None
        self.locked = False
        self.last = None
        self.err = None

    def on_enter(self, app):
        self.load(app)

    def load(self, app):
        def cb(res):
            if res.ok:
                self.err = None
                self.current = res.data.get("profile")
                if self.current == "auto":            # v0.8.1 name of Optimized
                    self.current = "low_latency"
                self.locked = bool(res.data.get("session_active") or res.data.get("locked"))
            else:
                self.err = res
        self.job(app, ["profile", "get"], "profile.loading", cb, 20.0)

    def name(self, app, p):
        return app.tr("profile." + p) if app.i18n.has("profile." + str(p)) else str(p)

    def rows(self, app):
        t = app.tr
        rows = [text(t("profile.desc"))]
        if self.err is not None:
            rows.append(text(app.error_text(self.err), "bad"))
            rows.append(item("retry", t("common.retry")))
            return rows
        if self.locked:
            rows.append(text(t("profile.locked"), "warn"))
        cur = self.current or app.status.get("profile")
        rows.append(kv(t("profile.current"), self.name(app, cur) if cur else "-"))
        for p in self.PROFILES:
            rows.append(item("set:" + p, self.name(app, p) + ("  *" if cur == p else ""), not self.locked))
        rows.append(text(t("profile.turbo_note"), "warn"))
        if self.last is not None:
            d = self.last
            rows.append(head(t("profile.result")))
            rows.append(kv(t("profile.applied"), join_entries(d.get("applied"))))
            if as_list(d.get("unsupported")):
                rows.append(kv(t("profile.unsupported"), join_entries(d.get("unsupported"))))
            if as_list(d.get("failed")):
                rows.append(kv(t("profile.failed"), join_entries(d.get("failed"))))
            if as_list(d.get("unsupported")) or as_list(d.get("failed")):
                rows.append(text(t("msg.profile_partial"), "warn"))
            else:
                rows.append(text(t("profile.all_ok"), "ok"))
        return rows

    def on_accept(self, app, row):
        if row.id == "retry":
            self.load(app)
        elif row.id.startswith("set:"):
            p = row.id[4:]
            if p == "turbo":
                app.ask(app.tr("profile.turbo_confirm"), lambda: self._set(app, p))
            else:
                self._set(app, p)

    def _set(self, app, p):
        app.settings.set_link_mode(p)

        def cb(res):
            if res.ok:
                self.current = res.data.get("profile") or p
                self.last = res.data
                app.refresh_status()
            else:
                if res.error in self.LOCK_ERRORS:
                    self.locked = True
                app.info(app.error_text(res))
        self.job(app, ["profile", "set", p], "profile.applying", cb, 60.0)



# ---------------------------------------------------------------------------------------
class UsbDiagScreen(Screen):
    """Diagnostics: `diag full` (anonymised system report). USB checklist + verdict, a Wi-Fi verdict row,
    Save full report (pixeltether-diag.txt) / Run again."""
    title_key = "usbdiag.title"
    FILE = "pixeltether-diag.txt"

    def __init__(self):
        Screen.__init__(self)
        self.data = None            # last probe reply
        self.error = None
        self._online = None         # None: checking / unknown, True/False: last `diag online`
        self._upload_pending = False
        self._net_token = 0
        self._saved_file = self.FILE

    def on_leave(self, app):
        self._net_token += 1
        self._upload_pending = False

    def on_enter(self, app):
        self.run(app)

    def run(self, app):
        def cb(res):
            self.sel_id, self.scroll, self.follow = None, 0, False     # open at the top of the checklist
            if res.ok:
                self.data, self.error = res.data, None
                log.info("usb diag: %s", ptlog.clip(res.data, 2000))
            else:
                self.data, self.error = None, app.error_text(res)

            def counted(r):
                self.cores = r.data if r.ok and isinstance(r.data, dict) else None
                if self.cores:
                    log.info("cores census: %d installed, leftovers %s, foreign %s", self.cores.get("count") or 0,
                             [x.get("path") for x in self.cores.get("leftovers") or []],
                             [x.get("path") for x in self.cores.get("foreign") or []])
            app.worker.submit(["cores", "census"], counted, 30.0)
        self.job(app, ["diag", "full"], "usbdiag.checking", cb, 90.0)

    cores = None                    # last `cores census` reply (PixelTether core files found)

    def cores_rows(self, app):
        """"Cores installed: N" and every duplicate (older PixelTether copy) or foreign file with our name."""
        c = self.cores
        if not isinstance(c, dict):
            return []
        t = app.tr
        dup = [x for x in (c.get("leftovers") or []) if isinstance(x, dict)]
        foreign = [x for x in (c.get("foreign") or []) if isinstance(x, dict)]
        n = int(c.get("count") or 0)
        ok = not dup and n in (0, 1, 2)
        rows = [text("%s %s" % (self._mark(ok), t("usbdiag.cores", n=n)), "ok" if ok else "warn")]
        if dup:
            rows.append(text(t("usbdiag.cores_dupes", n=len(dup)), "warn"))
            rows += [text(str(x.get("path")), "muted") for x in dup[:8]]
        if foreign:
            rows.append(text(t("usbdiag.cores_foreign", n=len(foreign))))
            rows += [text(str(x.get("path")), "muted") for x in foreign[:4]]
        return rows

    # -- content ----------------------------------------------------------------------
    def summary(self):
        s = (self.data or {}).get("summary")
        return s if isinstance(s, dict) else {}

    def wifi(self):
        w = (self.data or {}).get("wifi")
        return w if isinstance(w, dict) else {}

    def wifi_row(self, app):
        """(marker, tone, text) or None when the backend sent no Wi-Fi summary."""
        t, w = app.tr, self.wifi()
        if not w:
            return None

        def yn(v):
            return t("usbdiag.yes") if v is True else t("usbdiag.no") if v is False else t("usbdiag.unknown")
        ap, p2p = w.get("ap"), w.get("p2p")
        ok = True if (ap or p2p) else (False if ap is False and p2p is False else None)
        val = t("usbdiag.wifi_val", ap=yn(ap), p2p=yn(p2p), stack=w.get("stack") or t("usbdiag.none"))
        return self._mark(ok), ("ok" if ok else "warn" if ok is False else None), "%s: %s" % (t("usbdiag.wifi"), val)

    def raw_text(self):
        d = self.data or {}
        raw = d.get("raw")
        if isinstance(raw, str) and raw.strip():
            return raw
        return json.dumps(d, indent=2, sort_keys=True, default=str)

    @staticmethod
    def _mark(ok):
        return "OK" if ok is True else "NO" if ok is False else "?"

    def checklist(self, app):
        """[(marker, tone, text)] one per check; tolerant of missing summary fields."""
        t, s = app.tr, self.summary()
        out = []

        def add(ok, label, value, bad_tone="warn"):
            tone = "ok" if ok is True else bad_tone if ok is False else None
            out.append((self._mark(ok), tone, "%s: %s" % (t(label), value)))

        if "udc" in s:
            add(bool(s["udc"]), "usbdiag.udc", s["udc"] or t("usbdiag.none"))
        else:
            add(None, "usbdiag.udc", t("usbdiag.unknown"))
        cf = s.get("configfs")
        if cf in ("mounted", "mountable", "missing"):
            add(cf != "missing", "usbdiag.config", t("usbdiag.cf_" + cf))
        else:
            add(None, "usbdiag.config", t("usbdiag.unknown"))
        nf = s.get("net_functions")
        alt = bool(s.get("relay") or s.get("can_mulink") or s.get("mulink") is True)
        if isinstance(nf, list):
            add(True if nf else (None if alt else False), "usbdiag.net",
                ", ".join(str(x) for x in nf) if nf else t("usbdiag.missing") + (" (%s)" % t("usbdiag.info_only") if alt else ""))
        else:
            add(None, "usbdiag.net", t("usbdiag.unknown"))
        ml = s.get("mulink")
        add(ml if isinstance(ml, bool) and (ml or not s.get("relay")) else None, "usbdiag.mulink",   # relay covers it
            t("usbdiag.yes") if ml is True else t("usbdiag.no") if ml is False else t("usbdiag.unknown"))
        if "relay" in s:
            parts = [t("usbdiag.v_rx")] if s.get("relay_receive") else []
            parts += [t("usbdiag.v_tx")] if s.get("relay_transmit") else []
            add(bool(s.get("relay")), "usbdiag.relay", ", ".join(parts) if parts else t("usbdiag.no"))
        rm = s.get("role_method")
        if rm:
            add(rm != "none", "usbdiag.otg", rm if rm == "none" else ("%s %s" % (rm, s.get("role_path") or "")).strip())
        else:
            add(None, "usbdiag.otg", t("usbdiag.unknown"))
        vo = s.get("vbus_out")
        src = s.get("vbus_source")
        vtxt = t("usbdiag.giving") if vo is True else t("usbdiag.nopower") if vo is False else t("usbdiag.unknown")
        add(None if vo is None else (vo is False), "usbdiag.vout", vtxt + (" (%s)" % src if src else ""))
        pi = s.get("power_in")
        psrc = s.get("power_source")
        ptxt = t("usbdiag.yes") if pi is True else t("usbdiag.no") if pi is False else t("usbdiag.unknown")
        add(None if pi is None else True, "usbdiag.pin", ptxt + (" (%s)" % psrc if psrc else ""))
        if "port_type" in s:                     # v0.8.1 backend: hardware facts (board.legacy_port)
            pt = s.get("port_type")
            if pt == "usb-c":
                out.append(("OK", "ok", "%s: %s" % (t("usbdiag.port"), t("usbdiag.port_usbc"))))
            elif pt == "legacy":
                out.append(("!", "warn", "%s: %s" % (t("usbdiag.port"), t("usbdiag.port_legacy"))))
            else:
                add(None, "usbdiag.port", t("usbdiag.unknown"))
        return out

    def verdict(self, app):
        t, s = app.tr, self.summary()
        if s.get("muos_native"):                  # no Cable tile on muOS: its Device Link does the cable
            return t("usbdiag.v_muos"), "ok"
        what = []
        if s.get("can_receive"):
            what.append(t("usbdiag.v_rx"))
        if s.get("can_transmit"):
            what.append(t("usbdiag.v_tx"))
        if s.get("can_mulink"):
            what.append(t("usbdiag.v_ml"))
        if what and s.get("relay"):
            what.append(t("usbdiag.v_rl"))
        if what:
            return t("usbdiag.verdict", what=", ".join(what)), "ok"
        reason = s.get("reason")
        reason = app.msg(reason) if isinstance(reason, str) and reason.startswith("msg.") else (reason or "")
        return t("usbdiag.verdict_none", reason=reason or t("usbdiag.unknown")), "warn"

    def rows(self, app):
        t = app.tr
        if self.error:
            return [text(self.error, "bad"), item("again", t("usbdiag.again"))]
        if self.data is None:
            return [item("again", t("usbdiag.again"))]
        rows = [text("%s %s" % (m, line), tone) for m, tone, line in self.checklist(app)]
        v, tone = self.verdict(app)
        rows.append(text(v, tone))
        w = self.wifi_row(app)
        if w:
            rows.append(text("%s %s" % (w[0], w[2]), w[1]))
        rows += self.cores_rows(app)
        rows += [item("save", t("usbdiag.save")), item("again", t("usbdiag.again"))]
        return rows

    # -- actions ----------------------------------------------------------------------
    def save_dir(self):
        d = os.environ.get("PIXELTETHER_DIAG_DIR")
        if d:
            return d
        parent = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for cand in (ptlog.paths.APP_DIR, parent, ptlog.log_dir()):   # the pixeltether folder first, then ports
            if cand and ptlog._writable_dir(cand):
                return cand
        return None

    def on_accept(self, app, row):
        if row.id == "again":
            self.run(app)
        elif row.id == "save":
            d = self.save_dir()
            if not d:
                app.info(app.tr("usbdiag.save_fail", err="no writable folder"))
                return
            path = os.path.join(d, self.FILE)
            try:
                with open(path, "w") as f:
                    f.write(self.raw_text() + "\n")
            except OSError as e:
                app.info(app.tr("usbdiag.save_fail", err=str(e)))
                return
            log.info("diagnostics report saved to %s (%d bytes)", path, len(self.raw_text()))
            self._saved_file = os.path.basename(path)
            self._online = None
            self._upload_pending = False
            self._net_token += 1
            tok = self._net_token

            def on_net(res):
                if tok != self._net_token:
                    return
                self._online = bool(res.ok and isinstance(res.data, dict) and res.data.get("online"))
                if self._upload_pending and self._online and app.screen is self and not app.dialog:
                    self._upload_pending = False
                    self._ask_upload(app)
            app.worker.submit(["diag", "online"], on_net, 10.0)
            app.info(app.tr("usbdiag.saved", path=path), on_close=lambda: self._after_saved(app))

    def _after_saved(self, app):
        if self._online is True:
            self._ask_upload(app)
        elif self._online is None:
            self._upload_pending = True

    def _ask_upload(self, app):
        app.ask(app.tr("usbdiag.upload_ask"), lambda: self._open_qr(app), yes_no=True)

    def _open_qr(self, app):
        try:
            from backend import sysreport
            url = sysreport.build_discussion_url(self.raw_text(), filename=self._saved_file or self.FILE)
        except Exception as e:
            log.warning("diagnostics discussion URL failed: %r", e)
            app.info(app.tr("usbdiag.qr_error"))
            return
        app.push(DiagQrScreen(url))


class DiagQrScreen(Screen):
    """Displays a QR code linking to a pre-filled GitHub Diagnostics discussion."""
    show_title = False
    qr_view = True
    caption_key = "usbdiag.qr_caption"

    def __init__(self, url):
        Screen.__init__(self)
        from . import qr as qr_mod
        self.url = url
        self.qr = qr_mod.encode(url)

    def hints(self, app):
        return [("B", "hint.back")]


# ---------------------------------------------------------------------------------------
class DiagScreen(Screen):
    """Advanced diagnostics. Never started automatically; `diag status` / `diag cancel`."""
    title_key = "diag.title"
    COUNTS = (400, 10000, 100000, 1000000)
    SECONDS = (10, 60, 300)
    PATTERNS = (("input60", "diag.pat_input60"), ("cablelink", "diag.pat_cablelink"),
                ("rom", "diag.pat_rom"), ("savestate", "diag.pat_savestate"),
                ("bidir", "diag.pat_bidir"))
    STATS = (("diag.min", ("min", "min_ms"), "ms", 2),
             ("diag.median", ("p50", "median", "p50_ms", "rtt_ms"), "ms", 2),
             ("diag.p95", ("p95", "p95_ms"), "ms", 2),
             ("diag.p99", ("p99", "p99_ms"), "ms", 2),
             ("diag.p999", ("p999", "p99_9", "p999_ms"), "ms", 2),
             ("diag.max", ("max", "max_ms"), "ms", 2),
             ("diag.jitter", ("jitter", "jitter_ms"), "ms", 2),
             ("diag.loss", ("loss_pct", "loss"), "%", 2),
             ("diag.dup", ("dup", "duplicates"), "", 0),
             ("diag.reorder", ("reorder", "reordered"), "", 0),
             ("diag.throughput", ("throughput_mbps", "throughput"), "Mbit/s", 2),
             ("diag.cpu", ("cpu_pct", "cpu"), "%", 1))
    OPTIONAL = (("diag.signal", ("signal_dbm",), "dBm", 0),
                ("diag.freq", ("freq_mhz",), "MHz", 0),
                ("diag.width", ("width_mhz",), "MHz", 0))
    DONE = ("done", "finished", "complete", "completed")
    RUNNING = ("running", "starting", "progress")

    def __init__(self):
        Screen.__init__(self)
        self.mode = "setup"         # setup | running | result
        self.length = ("count", 400)
        self.pattern = "input60"
        self.prog = {}
        self.result = None
        self._next = 0.0

    # -- helpers ----------------------------------------------------------------------
    @staticmethod
    def pick(d, keys):
        for k in keys:
            if isinstance(d, dict) and d.get(k) is not None:
                return d[k]
        return None

    def has_stats(self, d):
        return isinstance(d, dict) and any(self.pick(d, keys) is not None for _, keys, _, _ in self.STATS)

    def length_label(self, app, kind, n):
        if kind == "count":
            return app.tr("diag.packets", n=fmt_int(n, app.i18n.lang))
        return app.tr("diag.minutes", n=n // 60) if n >= 120 and n % 60 == 0 else app.tr("diag.seconds", n=n)

    # -- lifecycle --------------------------------------------------------------------
    def on_enter(self, app):
        self._poll(app)

    def _poll(self, app):
        self._next = app.now() + 1.0
        self.poll_job(app, ["diag", "status"], lambda res: self._on_status(app, res), 10.0)

    def on_tick(self, app):
        if self.mode == "running" and not self.busy and app.now() >= self._next:
            self._poll(app)

    def _on_status(self, app, res):
        if not res.ok:
            if self.mode == "running":
                self.mode = "setup"
                app.info(app.error_text(res))
            return
        d = res.data
        st = d.get("state")
        if st in self.RUNNING:
            self.mode, self.prog = "running", d
        elif st == "cancelled":
            self.mode = "setup"
            app.info(app.msg(d.get("message") or "msg.diag_cancelled"))
        elif st == "error":
            self.mode = "setup"
            app.info(app.msg(d.get("message") or d.get("error") or "msg.unknown_error"))
        elif st in self.DONE or isinstance(d.get("result"), dict):
            if self.mode == "running":
                self.mode = "result"
                self.result = d.get("result") if isinstance(d.get("result"), dict) else d
                self.sel_id = None
        elif self.mode == "running":
            self.mode = "setup"

    def spinning(self, app):
        return self.mode == "running"

    # -- rows -------------------------------------------------------------------------
    def rows(self, app):
        if self.mode == "running":
            return self._running_rows(app)
        if self.mode == "result":
            return self._result_rows(app)
        return self._setup_rows(app)

    def _setup_rows(self, app):
        t = app.tr
        rows = [text(t("diag.intro"))]
        if not app.connected:
            rows.append(text(t("msg.not_connected"), "warn"))
        rows.append(head(t("diag.length")))
        for n in self.COUNTS:
            on = self.length == ("count", n)
            rows.append(item("count:%d" % n, "%s %s" % ("(*)" if on else "( )", self.length_label(app, "count", n))))
        for n in self.SECONDS:
            on = self.length == ("seconds", n)
            rows.append(item("secs:%d" % n, "%s %s" % ("(*)" if on else "( )", self.length_label(app, "seconds", n))))
        rows.append(head(t("diag.pattern")))
        for p, k in self.PATTERNS:
            rows.append(item("pat:" + p, "%s %s" % ("(*)" if self.pattern == p else "( )", t(k))))
        rows.append(item("start", t("diag.start"), app.connected))
        return rows

    def _running_rows(self, app):
        t, d = app.tr, self.prog
        rows = [text(t("diag.running"), "ok")]
        pct = self.pick(d, ("progress_pct",))
        if pct is None and self.pick(d, ("progress",)) is not None:
            p = float(d["progress"])
            pct = p * 100.0 if p <= 1.0 else p
        sent, total = self.pick(d, ("sent",)), self.pick(d, ("total", "count"))
        if pct is None and sent is not None and total:
            pct = 100.0 * float(sent) / float(total)
        rows.append(kv(t("diag.progress"), fmt_num(pct, " %", 0) if pct is not None else "-"))
        if sent is not None:
            rows.append(kv(t("diag.sent"), "%s / %s" % (fmt_int(sent, app.i18n.lang),
                                                          fmt_int(total, app.i18n.lang) if total else "-")))
        el = self.pick(d, ("elapsed_s", "elapsed"))
        if el is not None:
            rows.append(kv(t("diag.elapsed"), fmt_duration(el)))
        rows.append(text(t("diag.running_note"), "muted"))
        rows.append(item("cancel", t("diag.cancel")))
        return rows

    def _result_rows(self, app):
        t, d = app.tr, self.result or {}
        rows = [item("again", t("diag.again")), head(t("diag.results"))]
        for label, keys, unit, nd in self.STATS:
            rows.append(kv(t(label), fmt_num(self.pick(d, keys), unit, nd)))
        for label, keys, unit, nd in self.OPTIONAL:
            v = self.pick(d, keys)
            if v is not None:
                rows.append(kv(t(label), fmt_num(v, unit, nd)))
        return rows

    # -- actions ----------------------------------------------------------------------
    def on_accept(self, app, row):
        i = row.id
        if i.startswith("count:"):
            self.length = ("count", int(i[6:]))
        elif i.startswith("secs:"):
            self.length = ("seconds", int(i[5:]))
        elif i.startswith("pat:"):
            self.pattern = i[4:]
        elif i == "start":
            self._start(app)
        elif i == "cancel":
            self._cancel(app)
        elif i == "again":
            self.mode, self.result, self.sel_id = "setup", None, None

    def _start(self, app):
        kind, n = self.length
        args = ["diag", "--count" if kind == "count" else "--seconds", str(n), "--pattern", self.pattern]

        def cb(res):
            if not res.ok:
                app.info(app.error_text(res))
                return
            if self.has_stats(res.data) or isinstance(res.data.get("result"), dict):
                self.mode = "result"
                self.result = res.data.get("result") if isinstance(res.data.get("result"), dict) else res.data
            else:
                self.mode, self.prog = "running", res.data
                self._next = app.now() + 0.5
            self.sel_id = None
        self.job(app, args, "diag.starting", cb, 60.0)

    def _cancel(self, app):
        def cb(res):
            if res.ok:
                self.mode, self.sel_id = "setup", None
                app.info(app.tr("msg.diag_cancelled"))
            else:
                app.info(app.error_text(res))
        self.job(app, ["diag", "cancel"], "diag.cancelling", cb, 20.0)


# ---------------------------------------------------------------------------------------
class CoresActionScreen(Screen):
    """One screen per cores action: install / update / restore."""
    KINDS = {
        "install": ("cores.menu_install", "cores.install_desc", "cores.run_install", "cores.installing",
                    ["cores", "install"], "cores.installed_ok"),
        "update": ("menu.update_cores", "cores.update_desc", "cores.run_update", "cores.updating",
                   ["cores", "update"], "cores.updated_ok"),
        "restore": ("menu.restore_cores", "cores.restore_desc", "cores.run_restore", "cores.restoring",
                    ["cores", "restore"], "cores.restored_ok"),
    }
    LISTS = (("installed", "cores.list_installed"), ("updated", "cores.list_updated"),
             ("restored", "cores.list_restored"), ("unchanged", "cores.list_unchanged"))

    def __init__(self, kind):
        Screen.__init__(self)
        self.kind = kind
        (self.title_key, self.desc_key, self.run_key, self.busy_key, self.args, self.ok_key) = self.KINDS[kind]
        self.log = []               # ("ok"|"warn"|"err"|"kv", ...) entries, translated lazily
        self.plan = None            # install_plan of `cores info` (install/update screens)
        self.driver_ours = self.any_core = False    # what this app put here and can take out (`cores info`)
        self.authorized = set()     # paths the user already said yes to: never asked twice

    def on_enter(self, app):
        if self.kind in ("install", "update", "restore"):
            def cb(res):
                if res.ok and isinstance(res.data, dict):
                    self.driver_ours = res.data.get("vulkan_driver_ours") is True
                    self.any_core = any(isinstance(c, dict) and c.get("installed") for c in as_list(res.data.get("cores")))
                if res.ok and isinstance(res.data, dict) and isinstance(res.data.get("install_plan"), dict):
                    self.plan = res.data["install_plan"]
            self.poll_job(app, ["cores", "info"], cb, 30.0)

    def blocker(self):
        """(key, detail) when `cores info` says installing is impossible here, else None. Needing the
        user's authorization is not a blocker (the question comes when they run it)."""
        p = self.plan
        if p and p.get("can_install") is False and p.get("blocker"):
            return p["blocker"], p.get("blocker_detail")
        return None

    def rows(self, app):
        t = app.tr
        blk = self.blocker()
        rows = [text(t(self.desc_key))]
        if self.kind == "install" and app.is_muos:      # SP Kit's overlays are matched to the cores already there
            rows.append(text(t("cores.spkit_order"), "muted"))
        if blk:
            rows.append(text(app.msg(blk[0]), "warn"))
            if blk[1]:
                rows.append(text(str(blk[1]).strip()[:160], "muted"))
        rows.append(item("run", t(self.run_key), enabled=not blk))
        if self.kind == "install":          # Install / Manage Cores: replace-in-place mode and its undo
            rows += [item("replace", t("cores.menu_replace")), item("restore-originals", t("cores.menu_restore_originals"))]
        elif self.kind == "restore":        # the Restore entry reaches both kinds: installed cores and replaced system cores
            rows.append(item("restore-originals", t("cores.menu_restore_originals")))
            if self.driver_ours:            # never SP Kit's: that one is removed from SP Kit
                rows.append(item("remove-driver", t("cores.menu_remove_driver")))
            if self.any_core:
                rows.append(item("uninstall", t("cores.menu_uninstall")))
        for e in self.log:
            if e[0] == "ok":
                rows.append(text(t(e[1]), "ok"))
            elif e[0] == "warn":
                rows.append(text(t(e[1]) if e[1].startswith("cores.") else app.msg(e[1]), "warn"))
            elif e[0] == "err":
                rows.append(text(app.msg(e[1]), "bad"))
                if e[2]:
                    rows.append(text(str(e[2]).strip()[:160], "muted"))
            elif e[0] == "kv":
                rows.append(kv(t(e[1]), e[2]))
            elif e[0] == "fmt":
                rows.append(text(t(e[1], **e[2]), e[3]))
        return rows

    def on_accept(self, app, row):
        if row.id == "replace":
            app.push(ReplaceCoresScreen("replace"))
            return
        if row.id == "restore-originals":
            app.push(ReplaceCoresScreen("restore"))
            return
        if row.id == "remove-driver":
            app.ask(app.tr("cores.remove_driver_confirm"), lambda: self._take_out(app, "remove-driver", "cores.driver_removed"))
            return
        if row.id == "uninstall":
            app.ask(app.tr("cores.uninstall_confirm"), lambda: self._take_out(app, "uninstall", "cores.uninstalled_ok"))
            return
        if row.id != "run":
            return
        if self.kind == "restore":
            app.ask(app.tr("cores.restore_confirm"), lambda: self._begin(app))
        else:
            self._begin(app)

    def _begin(self, app):
        self.log = []
        if self.kind == "install":
            self._look_online(app)
        else:
            self.run_install(app)

    def _take_out(self, app, what, ok_key):
        def after(app, data):
            if data.get("cores_removed"):
                self.log.append(("kv", "cores.list_removed", ", ".join(str(x) for x in as_list(data["cores_removed"]))))
            if as_list(data.get("kept_modified")):
                self.log.append(("warn", "cores.kept_modified"))
            self.on_enter(app)          # the options that are left
        self.log = []
        self._exec(app, ["cores", what], "cores.removing", ok_key, after)

    def run_install(self, app):
        self._exec(app, list(self.args), self.busy_key, self.ok_key)

    def _driver(self, app, d, go_on):
        """A Vulkan driver for a console that only lacks that (backend/vkdriver.py): asked once, then it looks again."""
        from . import update
        drv = d.get("vulkan_driver")

        def cb(res):
            r = res.data if isinstance(res.data, dict) else {}
            if res.ok and r.get("ok"):
                self.log.append(("fmt", "cores.vkdrv_ok", {"gpu": r.get("gpu")}, "ok"))
            elif r.get("reason") == "draws_wrong":
                self.log.append(("fmt", "cores.vkdrv_wrong", {}, "warn"))
            else:
                self.log.append(("fmt", "cores.vkdrv_failed", {"why": app.msg(r.get("error") or res.error or "msg.update_failed")}, "warn"))
            self._look_online(app, driver_asked=True)
        app.ask(app.tr("cores.vkdrv_prompt", name=drv.get("name"), gpu=drv.get("gpu"), size=update.fmt_size(int(drv.get("size") or 0))),
                lambda: self.job(app, ["update", "vulkan-driver"], "cores.vkdrv_busy", cb, update.APPLY_TIMEOUT), yes_no=True, on_no=go_on)

    def _look_online(self, app, driver_asked=False):
        """Before installing: which link cores of the repository's list are missing here or newer (v0.10.20). The app
        only carries gpSP and Gambatte; the rest is downloaded. Without internet it says so and installs what it has."""
        from . import update

        def cb(res):
            d = res.data if res.ok and isinstance(res.data, dict) else {}
            if not res.ok:
                log.info("install: online cores not known: %s", res.error)
                self.log.append(("fmt", "cores.online_failed", {"why": app.msg(res.error or "msg.unknown_error")}, "warn"))
            else:
                app.update_info = d
            if not driver_asked and isinstance(d.get("vulkan_driver"), dict) and d["vulkan_driver"].get("offer"):
                self._driver(app, d, lambda: offer(d))
            else:
                offer(d)

        def offer(d):
            for u in as_list(d.get("core_unsupported")):
                self.log.append(("fmt", "cores.needs_app", {"name": u.get("name"), "version": u.get("version")}, "warn"))
            for u in as_list(d.get("core_no_driver")):
                self.log.append(("fmt", "cores.no_vulkan", {"name": u.get("name")}, "muted"))
            why = (d.get("vulkan_driver") or {}).get("why")
            if why in ("arch", "kernel", "gpu", "glibc", "libs", "space", "failed_before"):
                self.log.append(("fmt", "cores.vkdrv_no." + why, {}, "muted"))
            ups = as_list(d.get("core_updates"))
            if not ups:
                self.run_install(app)
                return
            size = sum(int((u.get("asset") or {}).get("size") or 0) for u in ups)

            def no():
                self.log.append(("fmt", "cores.not_downloaded", {"list": update.cores_list(app, d)}, "warn"))
                self.run_install(app)
            app.ask(app.tr("cores.download_prompt", list=update.cores_list(app, d), size=update.fmt_size(size)),
                    lambda: app.push(UpdateScreen(cores_for=self)), yes_no=True, on_no=no)
        self.job(app, ["update", "check"], "update.checking", cb, 60.0)

    def _exec(self, app, args, busy_key, ok_key, after=None):
        def cb(res):
            auth = res.data.get("needs_authorization") if isinstance(res.data, dict) else None
            if auth and "--authorize" not in args:
                path = str(auth)

                def go():
                    self.authorized.add(path)
                    self._exec(app, args + ["--authorize", path], busy_key, ok_key, after)

                if path in self.authorized:        # already said yes in this screen: do not ask again
                    go()
                    return

                def no():
                    self.log.append(("warn", "msg.cancelled"))
                app.ask(app.tr("cores.authorize", path=path), go, yes_no=True, on_no=no)
                return
            if hasattr(app, "refresh_cores_check"):     # the Cores row shows the result
                app.refresh_cores_check()
            if not res.ok:
                self.log.append(("err", res.error or "msg.unknown_error", res.detail))
                return
            self._record(res.data, ok_key)
            if after:
                after(app, res.data)
        self.job(app, args, busy_key, cb, 180.0)

    def _record(self, data, ok_key):
        self.log.append(("ok", ok_key))
        for key, label in self.LISTS:
            names = [fmt_entry(e) for e in as_list(data.get(key))]
            if names:
                self.log.append(("kv", label, ", ".join(names)))
        for e in as_list(data.get("retired_cores")):
            self.log.append(("fmt", "cores.retired", {"name": e.get("name"), "by": ", ".join(as_list(e.get("by")))}, "ok"))
        for e in as_list(data.get("retired_kept")):
            self.log.append(("fmt", "cores.retired_kept" if e.get("folders") else "cores.retired_later",
                             {"name": e.get("name"), "by": ", ".join(as_list(e.get("by"))),
                              "folders": ", ".join(as_list(e.get("folders")))}, "warn"))
        # install assigns the default cores itself; each line only when the backend reported its field
        if data.get("default_assigned") is True:
            systems = ", ".join(str(x).upper() for x in as_list(data.get("default_systems")))
            if systems:
                self.log.append(("fmt", "cores.default_set_for", {"systems": systems}, "ok"))
        reason = str(data.get("default_reason") or "")
        if data.get("default_assigned") is not True:
            if reason == "needs_authorization":
                self.log.append(("warn", "cores.default_needs_auth"))
            elif reason.startswith("failed"):
                self.log.append(("warn", "cores.default_failed"))
        for field, key in (("overlay_active", "cores.overlay_active"), ("boot_hook", "cores.boot_hook"),
                           ("overlay_unmounted", "cores.overlay_unmounted")):
            if data.get(field):
                self.log.append(("fmt", key, {}, "muted"))
        dflt = data.get("defaults")
        if isinstance(dflt, dict) and dflt:
            self.log.append(("kv", "cores.list_defaults", ", ".join(sorted(str(k) for k in dflt))))
        warns = [w for w in as_list(data.get("warnings")) if isinstance(w, str)]
        plan = data.get("install_plan") if isinstance(data.get("install_plan"), dict) else {}
        # result fields back up the warning list (never shown twice)
        if data.get("active_after_reboot"):
            warns.append("msg.cores_active_after_reboot")
        if data.get("needs_frontend_restart"):
            warns.append("msg.cores_restart_frontend")
        if plan.get("register_supported") is False and not data.get("registered"):
            warns.append("msg.core_register_unsupported")
        seen = set()
        for w in warns:
            if w not in seen:
                seen.add(w)
                self.log.append(("warn", w))


# ---------------------------------------------------------------------------------------
class ReplaceCoresScreen(Screen):
    """'Replace system cores' (kind="replace") and 'Restore original cores' (kind="restore"):
    scan / manifest view, confirmation listing every path, per-path authorization via --authorize."""
    TITLES = {"replace": "cores.menu_replace", "restore": "cores.menu_restore_originals"}

    def __init__(self, kind):
        Screen.__init__(self)
        self.kind = kind
        self.title_key = self.TITLES[kind]
        self.data = None            # last scan / replaced reply
        self.log = []
        self.auth = []

    def on_enter(self, app):
        if self.kind == "restore":
            self._load(app)

    # -- rows -------------------------------------------------------------------------
    def rows(self, app):
        return self._restore_rows(app) if self.kind == "restore" else self._replace_rows(app)

    def _log_rows(self, app):
        t, rows = app.tr, []
        for e in self.log:
            if e[0] == "ok":
                rows.append(text(t(e[1]), "ok"))
            elif e[0] == "warn":
                rows.append(text(app.msg(e[1]), "warn"))
            elif e[0] == "err":
                rows.append(text(app.msg(e[1]), "bad"))
                if e[2]:
                    rows.append(text(str(e[2]).strip()[:160], "muted"))
            elif e[0] == "kv":
                rows.append(kv(t(e[1]), e[2]))
        return rows

    def _reason(self, app, reason):
        k = "cores.reason." + str(reason)
        return app.tr(k) if app.i18n.has(k) else str(reason)

    def groups(self):
        found = as_list((self.data or {}).get("found"))
        ready = [f for f in found if isinstance(f, dict) and f.get("reason") is None and f.get("writable")]
        ours = [f for f in found if isinstance(f, dict) and f.get("is_ours") and f.get("reason") == "ours"
                and f.get("current", True) is not False
                and not str(f.get("name") or "").lower().startswith(
                    ("gpsp_pixeltether", "gambatte_pixeltether"))]
        skipped = [f for f in found if isinstance(f, dict) and f.get("reason") not in (None, "ours")]
        return ready, ours, skipped

    def outdated(self):
        """Older PixelTether builds the replace run updates to this version."""
        return [f for f in as_list((self.data or {}).get("found")) if isinstance(f, dict) and f.get("is_ours")
                and f.get("current", True) is False]

    def _replace_rows(self, app):
        t = app.tr
        rows = [text(t("cores.replace_desc")), item("scan", t("cores.replace_scan"))]
        if self.data is not None:
            ready, ours, skipped = self.groups()
            found = as_list(self.data.get("found"))
            if not found:
                rows.append(text(t("cores.scan_none"), "warn"))
            else:
                rows.append(text(t("cores.scan_result", total=len(found), ready=len(ready))))
            if self.data.get("truncated"):
                rows.append(text(t("cores.scan_truncated"), "warn"))
            rows += self._folder_rows(app)
            if ready:
                rows.append(head(t("cores.list_ready")))
                rows += [text("%s (%s)" % (f.get("path"), f.get("arch") or "?")) for f in ready]
            old = self.outdated()
            if old:
                rows.append(head(t("cores.list_outdated")))
                rows += [text(str(f.get("path")), "warn") for f in old]
            if ours:
                rows.append(head(t("cores.list_ours")))
                rows += [text(str(f.get("path")), "ok") for f in ours]
            if skipped:
                rows.append(head(t("cores.list_skipped")))
                rows += [text("%s: %s" % (f.get("path"), self._reason(app, f.get("reason"))), "warn") for f in skipped]
                rows.append(text(t("cores.fallback"), "muted"))
            if ready:
                rows.append(item("run", t("cores.replace_run", n=len(ready) + len(old))))
            elif old:
                rows.append(item("run", t("cores.update_run", n=len(old))))
        return rows + self._log_rows(app)

    def folder(self):
        cf = (self.data or {}).get("cores_folder")
        return cf if isinstance(cf, dict) and cf.get("path") else None

    def missing(self):
        cf = self.folder()
        cs = cf.get("cores") if cf else None
        return sorted(k for k, v in cs.items() if v == "missing") if isinstance(cs, dict) else []

    def _folder_rows(self, app):
        """The RetroArch cores folder and, per core, what is there: missing (install offered) / stock (Replace) /
        ours / an older build of ours."""
        t = app.tr
        cf = self.folder()
        if not cf:
            return []
        rows = [head(t("cores.folder_head")), text(str(cf.get("path"))), text(str(cf.get("why") or ""), "muted")]
        cs = cf.get("cores") if isinstance(cf.get("cores"), dict) else {}
        for k in sorted(cs):
            st = str(cs[k])
            fk = "cores.folder_state." + st
            rows.append(kv(k + "_libretro.so", t(fk) if app.i18n.has(fk) else st))
        if self.missing():
            rows.append(item("install_missing", t("cores.install_missing_run", n=len(self.missing()))))
        return rows

    def _install_missing(self, app):
        self.log = []

        def cb(res):
            if not res.ok:
                self.log.append(("err", res.error or "msg.unknown_error", res.detail))
                return
            d = res.data if isinstance(res.data, dict) else {}
            inst = [x for x in as_list(d.get("installed")) if isinstance(x, dict)]
            self.log.append(("ok", "cores.install_missing_ok" if inst else "cores.install_missing_none"))
            for x in inst:
                self.log.append(("kv", "cores.list_installed", str(x.get("path"))))
            for x in as_list(d.get("present")):
                if isinstance(x, dict):
                    fk = "cores.folder_state." + str(x.get("state"))
                    self.log.append(("kv", fk if app.i18n.has(fk) else "cores.list_ours", str(x.get("path"))))
            self.data = None
        self.job(app, ["cores", "install-missing"], "cores.installing", cb, 300.0)

    def _restore_rows(self, app):
        t = app.tr
        rows = [text(t("cores.restore_orig_desc"))]
        entries = [e for e in as_list((self.data or {}).get("entries")) if isinstance(e, dict)]
        if self.data is not None and not entries:
            rows.append(text(t("cores.restore_orig_none"), "warn"))
        if entries:
            rows.append(head(t("cores.restore_orig_list")))
            for e in entries:
                k = "cores.state." + str(e.get("state"))
                rows.append(kv(str(e.get("name") or "?"), t(k) if app.i18n.has(k) else str(e.get("state"))))
                rows.append(text(str(e.get("path")), "muted"))
            live = [e for e in entries if e.get("state") != "superseded"]
            if live:
                rows.append(item("run", t("cores.menu_restore_originals")))
            other = [e for e in live if e.get("state") in ("replaced_by_other", "missing")]
            if other:
                rows.append(text(t("cores.other_note"), "warn"))
                rows += [item("force", t("cores.force_restore")), item("discard", t("cores.discard_backups"))]
            if any(e.get("reinstall") for e in live):
                rows.append(item("reinstall", t("cores.reinstall")))
        return rows + self._log_rows(app)

    # -- actions ----------------------------------------------------------------------
    def on_accept(self, app, row):
        i = row.id
        if i == "scan":
            self.log = []
            self.job(app, ["cores", "scan"], "cores.scanning", lambda res: self._scanned(app, res), 60.0)
        elif i == "install_missing":
            cf = self.folder() or {}
            names = ", ".join(k + "_libretro.so" for k in self.missing())
            app.ask(app.tr("cores.install_missing_confirm", folder=str(cf.get("path")), names=names),
                    lambda: self._install_missing(app))
        elif i == "run" and self.kind == "replace":
            ready = self.groups()[0]
            paths = " | ".join(str(f.get("path")) for f in ready)
            app.ask(app.tr("cores.replace_confirm", paths=paths), lambda: self._replace(app))
        elif i == "run":
            app.ask(app.tr("cores.restore_orig_confirm"), lambda: self._restore(app, []))
        elif i == "force":
            app.ask(app.tr("cores.force_confirm"), lambda: self._restore(app, ["--force"]))
        elif i == "discard":
            app.ask(app.tr("cores.discard_confirm"), lambda: self._restore(app, ["--discard"]))
        elif i == "reinstall":
            app.ask(app.tr("cores.replace_confirm", paths=", ".join(
                str(e.get("path")) for e in as_list((self.data or {}).get("entries")) if e.get("reinstall"))),
                lambda: self._replace(app))

    def _load(self, app):
        def cb(res):
            if res.ok:
                self.data = res.data if isinstance(res.data, dict) else {}
            else:
                self.log.append(("err", res.error or "msg.unknown_error", res.detail))
        self.job(app, ["cores", "replaced"], "common.working", cb, 30.0)

    def _scanned(self, app, res):
        if not res.ok:
            self.log.append(("err", res.error or "msg.unknown_error", res.detail))
            return
        self.data = res.data if isinstance(res.data, dict) else {}

    def _replace(self, app, auth=()):
        self.log = []
        args = ["cores", "replace"]
        for a in auth:
            args += ["--authorize", a]

        def cb(res):
            need = res.data.get("needs_authorization") if isinstance(res.data, dict) else None
            dirs = [str(d) for d in as_list(res.data.get("authorize_dirs"))] if isinstance(res.data, dict) else []
            ask = [d for d in dirs if d not in auth] or ([str(need)] if need and str(need) not in auth else [])
            if need and ask:
                def no():
                    self.log.append(("warn", "msg.cancelled"))
                # one question for every folder at once (not one dialog per file)
                text = (app.tr("cores.authorize", path=ask[0]) if len(ask) == 1
                        else app.tr("cores.authorize_many", paths=", ".join(ask)))
                app.ask(text, lambda: self._replace(app, tuple(auth) + tuple(ask)), yes_no=True, on_no=no)
                return
            if not res.ok:
                self.log.append(("err", res.error or "msg.unknown_error", res.detail))
                return
            d = res.data
            only_updated = as_list(d.get("updated")) and not as_list(d.get("replaced"))
            self.log.append(("ok", "cores.update_ok" if only_updated else "cores.replace_ok"))
            for key, label in (("replaced", "cores.list_replaced"), ("updated", "cores.list_updated"),
                               ("already_ours", "cores.list_ours")):
                names = [str(e.get("path")) if isinstance(e, dict) else str(e) for e in as_list(d.get(key))]
                if names:
                    self.log.append(("kv", label, ", ".join(names)))
            sk = as_list(d.get("skipped"))
            if sk:
                self.log.append(("warn", "msg.cores_fallback"))
            self.data = None
        self.job(app, args, "cores.replacing", cb, 300.0)

    def _restore(self, app, flags):
        self.log = []

        def cb(res):
            if not res.ok:
                self.log.append(("err", res.error or "msg.unknown_error", res.detail))
                return
            d = res.data
            self.log.append(("ok", "cores.discarded_ok" if d.get("discarded") else "cores.restore_orig_ok"))
            for key, label in (("restored", "cores.list_restored"), ("unchanged", "cores.list_unchanged")):
                names = [str(x) for x in as_list(d.get(key))]
                if names:
                    self.log.append(("kv", label, ", ".join(names)))
            oth = [str(x.get("path")) if isinstance(x, dict) else str(x) for x in as_list(d.get("replaced_by_other"))]
            if oth:
                self.log.append(("kv", "cores.state.replaced_by_other", ", ".join(oth)))
            for f in as_list(d.get("failed")):
                if isinstance(f, dict):
                    self.log.append(("err", f.get("error") or "msg.restore_originals_failed", f.get("detail")))
            self._load(app)
        self.job(app, ["cores", "restore-originals"] + list(flags), "cores.restoring", cb, 300.0)


# ---------------------------------------------------------------------------------------
class PermsScreen(Screen):
    """Permissions and Compatibility: renders `ptctl perms`."""
    title_key = "perms.title"
    INFO = (("perms.firmware", "firmware"), ("perms.version", "version"), ("perms.arch", "arch"))
    CHECKS = (("wifi_direct", "perms.wifi_direct", "perms.need.wifi_direct"),
              ("softap", "perms.softap", "perms.need.softap"),
              ("usb_gadget", "perms.usb_gadget", "perms.need.usb_gadget"),
              ("ip_config", "perms.ip_config", "perms.need.ip_config"),
              ("qos", "perms.qos", "perms.need.qos"),
              ("powersave", "perms.powersave", "perms.need.powersave"),
              ("cores_dir_access", "perms.cores_dir", "perms.need.cores_dir"),
              ("default_core_support", "perms.default_core", "perms.need.default_core"))

    def __init__(self):
        Screen.__init__(self)
        self.report = None
        self.err = None

    def on_enter(self, app):
        self.reload(app)

    def reload(self, app):
        def cb(res):
            if res.ok:
                self.report, self.err = res.data, None
            else:
                self.report, self.err = None, res
        self.job(app, ["perms"], "perms.loading", cb, 30.0)

    @staticmethod
    def state(v):
        """-> ('ok'|'missing'|'unknown'|'raw', detail)."""
        if v is None:
            return "unknown", ""
        if v is True:
            return "ok", ""
        if v is False:
            return "missing", ""
        s = str(v)
        if s.lower() == "ok" or s.lower().startswith("ok:"):
            return "ok", ""
        if s.lower().startswith("missing"):
            return "missing", s.partition(":")[2].strip()
        return "raw", s

    def _status_text(self, app, kind, raw):
        if kind == "ok":
            return app.tr("perms.ok")
        if kind == "missing":
            return app.tr("perms.missing")
        if kind == "unknown":
            return app.tr("perms.unknown")
        return raw

    def rows(self, app):
        t = app.tr
        rows = [item("recheck", t("perms.recheck"))]
        if self.err is not None:
            rows.append(text(app.error_text(self.err), "bad"))
            return rows
        r = self.report or {}
        rows.append(head(t("perms.system")))
        for label, key in self.INFO:
            rows.append(kv(t(label), r.get(key) if r.get(key) not in (None, "") else "-"))
        missing = []
        k, d = self.state(r.get("retroarch_elf"))
        rows.append(kv(t("perms.elf"), self._status_text(app, k, d)))
        if k == "missing":
            missing.append((t("perms.elf"), d, "perms.need.elf"))
        user, euid = r.get("user"), r.get("euid")
        rows.append(kv(t("perms.user"), ("%s (uid %s)" % (user, euid)) if user and euid is not None
                       else (user or (str(euid) if euid is not None else "-"))))
        rows.append(kv(t("perms.net_manager"), r.get("net_manager") or "-"))
        auth = r.get("auth")
        rows.append(kv(t("perms.auth"), (t("perms.auth." + auth) if app.i18n.has("perms.auth." + str(auth)) else auth) if auth else "-"))
        if "sudo" in r:
            k, d = self.state(r.get("sudo"))
            sudo_txt = self._status_text(app, k, d)
        else:
            sudo_txt = t("common.yes") if auth == "sudo-n" else t("common.no")
        rows.append(kv(t("perms.sudo"), sudo_txt))
        if auth == "none":
            missing.append((t("perms.sudo"), "", "perms.need.sudo"))
        rows.append(head(t("perms.permissions")))
        for key, label, need in self.CHECKS:
            k, d = self.state(r.get(key))
            rows.append(kv(t(label), self._status_text(app, k, d)))
            if k == "missing":
                missing.append((t(label), d, need))
        if missing:
            for label, what, need in missing:
                rows.append(text(t("perms.missing_line", what=what or label, need=t(need)), "warn"))
        elif self.report is not None:
            rows.append(text(t("perms.all_ok"), "ok"))
        return rows

    def on_accept(self, app, row):
        if row.id == "recheck":
            self.reload(app)


# --------------------------------------------------------------------------------------- Settings & status > Wi-Fi
BAND_ROOM_NOTE = {"no_country": "band.room_no_country", "ignored": "band.room_ignored", "region": "band.room_region"}
COUNTRY_SRC = {"learned": "country.src_learned", "nearby": "country.src_nearby", "manual": "country.src_manual"}


def signal_text(app, n):
    parts = [app.tr("wifi.bars", bars=n.get("bars") or 0)]
    if n.get("band"):
        parts.append(app.tr(BAND_BADGE.get(n["band"], "band.badge_24")) if n["band"] in BAND_BADGE else n["band"])
    return "  ".join(parts)


def country_value(app, wc):
    """Text of the Wi-Fi country row: the override, else what is known automatically."""
    from . import countries
    wc = wc or {}
    if wc.get("manual"):
        return app.tr("country.manual", cc=wc["manual"], name=countries.name(wc["manual"], app.i18n.lang))
    if wc.get("learned"):
        return app.tr("country.auto_learned", cc=wc["learned"])
    if wc.get("nearby"):
        return app.tr("country.auto_nearby", cc=wc["nearby"])
    return app.tr("country.auto_none")


class WifiScreen(Screen):
    """Settings & status > Wi-Fi: on/off, the current network, search and join networks, forget, the room band
    and tethering; Advanced holds the optional Wi-Fi country override."""
    title_key = "wifi.title"
    wifi = None                     # `wifi state` (radio / tether)
    band5 = None                    # `wifi band`
    cur = None                      # `wifi current`

    def on_enter(self, app):
        self.refresh(app)

    def refresh(self, app, state=True):
        def cb(res):
            if res.ok and isinstance(res.data.get("state"), dict):
                self.wifi = res.data["state"]
        if state:
            app.worker.submit(["wifi", "state"], cb, 30.0)

        def ccb(res):
            if res.ok:
                self.cur = res.data
        app.worker.submit(["wifi", "current"], ccb, 20.0)

        def bcb(res):
            if res.ok and isinstance(res.data, dict):
                self.band5 = res.data
                if not res.data.get("ok") and app.settings.wifi_band == "5":
                    ptlog_info("wifi band: 5 GHz saved but not possible here (%s): rooms fall back to 2.4 GHz"
                               % res.data.get("reason"))
        app.worker.submit(["wifi", "band"], bcb, 30.0)

    def band_rows(self, app):
        t = app.tr
        cur = app.settings.wifi_band
        b = self.band5 or {}
        blocked = self.band5 is not None and b.get("reason") == "no_5ghz" and cur != "5"
        rows = [item("wifi-band", t("band.row", band=t(BAND_BADGE[cur])), not blocked, icon="wifi-direct")]
        if self.band5 is not None and not b.get("ok"):
            rows.append(text(t(BAND_WHY.get(b.get("reason"), "band.why_unknown"), cc=b.get("country") or "?"), "warn"))
        elif False:                       # v0.8.4: no "pending country" line (rooms are 2.4 GHz)
            if b.get("pending_country"):
                rows.append(text(t("band.pending", cc=b["pending_country"],
                                   source=t(COUNTRY_SRC.get(b.get("pending_source"), "country.src_learned")))))
            else:
                rows.append(text(t("band.pending_none")))
        return rows

    def rows(self, app):
        t = app.tr

        def onoff(v):
            return t("common.on") if v is True else t("common.off") if v is False else "?"
        w, c = self.wifi or {}, self.cur or {}
        rows = [head(t("wifi.sect_conn"))]
        supported = c.get("supported", True)
        if not supported:
            rows.append(text(t("wifi.system_settings"), "warn"))
        if c.get("ssid"):
            rows.append(kv(t("wifi.current"), c["ssid"]))
            if c.get("ip"):
                rows.append(kv(t("wifi.ip"), c["ip"]))
            rows.append(kv(t("wifi.signal"), signal_text(app, c)))
        elif self.cur is not None:
            rows.append(kv(t("wifi.current"), t("wifi.none")))
        rows.append(item("wifi-radio", t("tools.wifi_radio", state=onoff(w.get("radio"))), icon="wifi-direct"))
        if supported:
            rows.append(item("wifi-scan", t("wifi.scan"), w.get("radio") is not False, icon="wifi-scan"))
            if c.get("ssid"):
                rows.append(item("wifi-forget", t("wifi.forget", ssid=c["ssid"]), icon="disconnect"))
        rows.append(item("wifi-repair", t("wifi.repair"), icon="restore-cores"))
        rows.append(head(t("wifi.sect_rooms")))
        rows += self.band_rows(app)
        rows.append(item("wifi-tether", t("tools.wifi_tether", state=onoff(w.get("tether"))), icon="hotspot"))
        rows.append(item("wifi-adv", t("wifi.advanced"), icon="optimize"))
        return rows

    def on_accept(self, app, row):
        i = row.id
        if i == "wifi-band":
            self._toggle_band(app)
        elif i in ("wifi-radio", "wifi-tether"):
            what = "radio" if i == "wifi-radio" else "tether"
            on = not bool((self.wifi or {}).get(what))

            def cb(res):
                if res.ok and isinstance(res.data.get("state"), dict):
                    self.wifi = dict(self.wifi or {}, **{k: v for k, v in res.data["state"].items()
                                                         if k in ("radio", "tether")})
                    self.refresh(app, state=False)
                elif not res.ok:
                    app.info(app.error_text(res))
            self.job(app, ["wifi", "set", what, "on" if on else "off"], "common.working", cb, 60.0)
        elif i == "wifi-scan":
            app.push(NetworksScreen(self))
        elif i == "wifi-forget":
            ssid = (self.cur or {}).get("ssid")
            app.ask(app.tr("wifi.forget_confirm", ssid=ssid), lambda: self._forget(app, ssid))
        elif i == "wifi-repair":
            app.run_wifi_repair(on_done=lambda: self.refresh(app))
        elif i == "wifi-adv":
            app.push(WifiAdvancedScreen())

    def _forget(self, app, ssid):
        def cb(res):
            app.info(app.tr("wifi.forgotten", ssid=ssid) if res.ok else app.error_text(res))
            self.refresh(app)
        self.job(app, ["wifi", "forget"], "common.working", cb, 40.0, stdin=json.dumps({"ssid": ssid}))

    def _toggle_band(self, app):
        if app.settings.wifi_band == "5":
            app.settings.set_wifi_band("2.4")
            ptlog_info("wifi band: 2.4 GHz")
            app.info(app.tr("band.set_24"))
            return

        def cb(res):
            if not res.ok:
                app.info(app.error_text(res))
                return
            self.band5 = res.data if isinstance(res.data, dict) else {}
            if self.band5.get("ok") or self.band5.get("reason") == "unknown":
                app.settings.set_wifi_band("5")
                ptlog_info("wifi band: 5 GHz (channels %s, country %s, pending %s)" % (
                    self.band5.get("channels"), self.band5.get("country"), self.band5.get("pending_country")))
                app.info(app.tr("band.set_5"))
            else:
                ptlog_info("wifi band: 5 GHz refused (%s)" % self.band5.get("reason"))
                app.info(app.tr(BAND_WHY.get(self.band5.get("reason"), "band.why_unknown"),
                                cc=self.band5.get("country") or "?"))
        self.job(app, ["wifi", "band"], "band.checking", cb, 30.0)


class NetworksScreen(Screen):
    """Networks in range, strongest first: lock + signal bars icon, band; A joins (password keyboard when needed)."""
    title_key = "wifi.networks_title"

    def __init__(self, parent=None):
        Screen.__init__(self)
        self.parent = parent
        self.nets = None
        self.supported = True

    def on_enter(self, app):
        self.scan(app)

    def scan(self, app):
        def cb(res):
            if not res.ok:
                app.info(app.error_text(res))
                self.nets = []
                return
            self.supported = res.data.get("supported", True)
            self.nets = [n for n in res.data.get("networks") or [] if isinstance(n, dict) and n.get("ssid")]
        self.job(app, ["wifi", "scan"], "wifi.scanning", cb, 60.0)

    def rows(self, app):
        t = app.tr
        if not self.supported:
            return [text(t("wifi.system_settings"), "warn")]
        rows = []
        if self.nets is not None and not self.nets:
            rows.append(text(t("wifi.none_found"), "muted"))
        for i, n in enumerate(self.nets or []):
            tags = []
            if n.get("band") in BAND_BADGE:
                tags.append(t(BAND_BADGE[n["band"]]))
            if n.get("current"):
                tags.append(t("wifi.connected_tag"))
            elif n.get("saved"):
                tags.append(t("wifi.saved_tag"))
            label = n["ssid"] + ("  " + "  ".join(tags) if tags else "")
            rows.append(item("net:%d" % i, label, icon="sig%d%s" % (n.get("bars") or 0, "l" if n.get("secure") else "")))
        if self.nets is not None:
            rows.append(item("other", t("wifi.other"), icon="name"))
            rows.append(item("rescan", t("wifi.rescan"), icon="wifi-scan"))
        return rows

    def on_accept(self, app, row):
        from .keyboard import KeyboardScreen
        if row.id == "rescan":
            self.scan(app)
            return
        if row.id == "other":
            def got_ssid(app, ssid):
                def got_pw(app, pw):
                    self.connect(app, {"ssid": ssid, "password": pw or None, "hidden": True,
                                       "security": "psk" if pw else "open"})
                app.push(KeyboardScreen(app.tr("wifi.other_password"), got_pw, secret=True, min_len=0))
            app.push(KeyboardScreen(app.tr("wifi.other_ssid"), got_ssid, min_len=1, max_len=32))
            return
        n = (self.nets or [])[int(row.id.split(":")[1])]
        sec = n.get("security")
        if n.get("current"):
            app.info(app.tr("wifi.connected", ssid=n["ssid"], ip=(getattr(self.parent, "cur", None) or {}).get("ip") or "-"))
        elif sec in ("wep", "eap"):
            app.info(app.tr("msg.wifi_unsupported_security"))
        elif sec == "open" or n.get("saved"):
            self.connect(app, {"ssid": n["ssid"], "password": None, "security": sec}, ask_again=n.get("saved"))
        else:
            self.ask_password(app, n["ssid"], sec)

    def ask_password(self, app, ssid, sec):
        from .keyboard import KeyboardScreen
        app.push(KeyboardScreen(app.tr("wifi.password_for", ssid=ssid),
                                lambda app, pw: self.connect(app, {"ssid": ssid, "password": pw, "security": sec}),
                                secret=True, min_len=8, max_len=63))

    def connect(self, app, req, ask_again=False):
        ssid = req["ssid"]

        def cb(res):
            if res.ok:
                app.info(app.tr("wifi.connected", ssid=ssid, ip=res.data.get("ip") or "-"))
                if self.parent is not None:
                    self.parent.refresh(app)
                if app.screen is self:
                    app.pop()
            elif ask_again and res.error == "msg.wifi_wrong_password":
                self.ask_password(app, ssid, req.get("security") if req.get("security") != "open" else "psk")
            else:
                app.info(app.error_text(res))
        self.job(app, ["wifi", "connect"], "common.working", cb, 120.0, stdin=json.dumps(req))
        self.busy = app.tr("wifi.connecting", ssid=ssid)


class WifiAdvancedScreen(Screen):
    title_key = "wifi.adv_title"

    def __init__(self):
        Screen.__init__(self)
        self.wc = None
        self.drv = None

    def on_enter(self, app):
        def cb(res):
            if res.ok and isinstance(res.data.get("wifi_country"), dict):
                self.wc = res.data["wifi_country"]
        self.poll_job(app, ["wifi", "country"], cb, 20.0)

        self._drv_refresh(app)

    def _drv_refresh(self, app):
        def dcb(res):
            if res.ok and isinstance(res.data, dict):
                self.drv = app.wifi_driver = res.data
        app.worker.submit(["wifi", "driver"], dcb, 30.0)

    def rows(self, app):
        t = app.tr
        rows = [item("country", t("country.row", value=country_value(app, self.wc)), self.wc is not None,
                     icon="language"),
                text(t("country.help"), "muted")]
        d = self.drv
        if d is None:
            return rows
        # v0.10.12: the app decides which driver fits (firmware, SoC, kernel build, chip); nothing to choose here
        chips = (d.get("chips") or {}).get("sdio", []) + (d.get("chips") or {}).get("usb", [])
        av = d.get("available") or {}
        rows.append(head(t("driver.sect")))
        fw = {"darkos": "dArkOS", "arkos": "ArkOS", "muos": "muOS", "rocknix": "ROCKNIX", "knulli": "Knulli",
              "amberelec": "AmberELEC"}.get(d.get("firmware"), d.get("firmware") or "?")
        rows.append(kv(t("driver.console"), "%s · %s · kernel %s" % (fw, (d.get("soc") or "?").upper(),
                                                                    d.get("kernel") or "?")))
        if av:
            rows.append(kv(t("driver.found"), "%s (%s)" % (av.get("name"), av.get("chip"))))
            if av.get("downloaded"):
                orig = app.settings.wifi_driver == "original"
                rows.append(item("wifi-driver", t("driver.row", value=t("driver.original" if orig else "driver.improved")),
                                 icon="optimize"))
                rows.append(item("wifi-driver-rm", t("driver.remove"), icon="disconnect"))
            else:
                rows.append(item("wifi-driver-dl", t("driver.download", kb=max(1, int(av.get("size") or 0) // 1024)),
                                 icon="install-cores"))
            if av.get("status") != "tested":
                rows.append(text(t("driver.untested"), "warn"))
            rows.append(text(t("driver.help"), "muted"))
        else:
            rows.append(text(t("driver.none"), "muted"))
        return rows

    def on_accept(self, app, row):
        if row.id == "country":
            app.push(CountryScreen(self))
        elif row.id == "wifi-driver":
            new = "auto" if app.settings.wifi_driver == "original" else "original"
            app.settings.set_wifi_driver(new)
            if isinstance(app.wifi_driver, dict):
                app.wifi_driver["pref"] = new
            ptlog_info("wifi driver: %s" % new)
            app.info(app.tr("driver.set_original" if new == "original" else "driver.set_improved"))
        elif row.id == "wifi-driver-dl":
            def cb(res):
                ok = res.ok and res.data.get("ok")
                app.info(app.tr("driver.downloaded" if ok else "driver.download_failed"))
                self._drv_refresh(app)
            self.job(app, ["wifi", "driver", "download"], "driver.downloading", cb, 180.0)
        elif row.id == "wifi-driver-rm":
            app.push(DriverScreen("remove", lambda: self._drv_refresh(app)))


class CountryScreen(Screen):
    """Optional Wi-Fi country override; never prompted. Automatic is the default and the first row."""
    title_key = "country.title"

    def __init__(self, parent=None):
        Screen.__init__(self)
        self.parent = parent

    def on_enter(self, app):
        cur = (getattr(self.parent, "wc", None) or {}).get("manual")
        self.sel_id = "cc:" + cur if cur else "auto"

    def rows(self, app):
        from . import countries
        t = app.tr
        cur = (getattr(self.parent, "wc", None) or {}).get("manual")
        lang = app.i18n.lang
        rows = [text(t("country.help"), "muted"), item("auto", t("country.auto_item") + ("" if cur else "  *"))]
        for code, en, es in countries.sorted_for(lang):
            rows.append(item("cc:" + code, "%s (%s)%s" % (es if lang == "es" else en, code, "  *" if code == cur else "")))
        return rows

    def on_accept(self, app, row):
        val = "auto" if row.id == "auto" else row.id[3:]

        def cb(res):
            if not res.ok:
                app.info(app.error_text(res))
                return
            if self.parent is not None:
                self.parent.wc = res.data.get("wifi_country")
            app.pop()
            app.info(app.tr("country.set", value=country_value(app, res.data.get("wifi_country"))))
        self.job(app, ["wifi", "country", "set", val], "common.working", cb, 20.0)
