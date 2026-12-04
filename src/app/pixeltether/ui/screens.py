"""Screens. Each screen exposes rows(app) (data, translated) and reacts to accept/back.

Rows are rendered, wrapped and scrolled generically by view.py, so no screen can overflow.
"""


class Row(object):
    """kind: 'head' (section title), 'text' (wrapped paragraph), 'kv' (label: value),
    'item' (selectable)."""

    def __init__(self, kind, text="", id=None, enabled=True, label=None, tone=None, icon=None):
        self.kind = kind
        self.icon = icon        # item: name of a 7x7 pixel icon (ui/art.py ICONS), drawn left of the text
        self.in_scene = False   # also shown by the screen's illustration: hidden when it is drawn
        self.text = text
        self.id = id
        self.enabled = enabled
        self.label = label      # kv: label part
        self.tone = tone        # None | 'ok' | 'warn' | 'bad' | 'muted'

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

    def scene(self, app):
        """Optional illustration above the rows (see ui/scenes.py). Purely visual."""
        return None

    def hints(self, app):
        return [("A", "hint.select"), ("B", "hint.back"), ("D-pad", "hint.move")]

    # -- events -----------------------------------------------------------------------
    def on_enter(self, app):
        pass

    def on_tick(self, app):
        pass

    def on_accept(self, app, row):
        pass

    def on_back(self, app):
        app.pop()

    # -- background jobs (UI thread callbacks) ----------------------------------------
    def job(self, app, args, busy_key, cb, timeout=20.0):
        self.busy = app.tr(busy_key)
        self._token += 1
        token = self._token

        def done(res):
            if token != self._token:
                return              # user left/cancelled; ignore late result
            self.busy = None
            cb(res)
        app.worker.submit(args, done, timeout)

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
    show_title = False
    ITEMS = [("wifi-direct", "menu.wifi_direct"), ("usb", "menu.usb"), ("hotspot", "menu.hotspot"),
             ("lan", "menu.lan"), ("status", "menu.status"), ("optimize", "menu.optimize"),
             ("diag", "menu.diag"), ("install-cores", "cores.menu_install"),
             ("update-cores", "menu.update_cores"), ("default-cores", "menu.default_cores"),
             ("restore-cores", "menu.restore_cores"), ("perms", "menu.perms"),
             ("language", "menu.language"), ("disconnect", "menu.disconnect"), ("exit", "menu.exit")]
    CORE_KINDS = {"install-cores": "install", "update-cores": "update",
                  "default-cores": "set-default", "restore-cores": "restore"}

    def rows(self, app):
        return [item(i, app.tr(k), icon=i) for i, k in self.ITEMS]

    def scene(self, app):
        return {"kind": "hero"}

    def hints(self, app):
        return [("A", "hint.select"), ("B", "hint.exit"), ("D-pad", "hint.move")]

    def on_accept(self, app, row):
        i = row.id
        if i in ("wifi-direct", "usb", "hotspot", "lan"):
            app.push(TransportScreen(i))
        elif i == "status":
            app.push(StatusScreen())
        elif i == "optimize":
            app.push(ProfileScreen())
        elif i == "diag":
            app.push(DiagScreen())
        elif i in self.CORE_KINDS:
            app.push(CoresActionScreen(self.CORE_KINDS[i]))
        elif i == "perms":
            app.push(PermsScreen())
        elif i == "language":
            app.push(LanguageScreen())
        elif i == "disconnect":
            app.ask(app.tr("disc.confirm"), lambda: self._disconnect(app))
        elif i == "exit":
            app.request_exit()         # never disconnects: linkd keeps running

    def _disconnect(self, app):
        def cb(res):
            app.refresh_status()
            app.info(app.tr("msg.disconnected") if res.ok else app.error_text(res))
        self.job(app, ["disconnect"], "common.working", cb, 30.0)

    def on_back(self, app):
        app.request_exit()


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
class TransportScreen(Screen):
    TITLES = {"wifi-direct": "menu.wifi_direct", "usb": "menu.usb",
              "hotspot": "menu.hotspot", "lan": "menu.lan"}
    ACTIVE_STATES = ("idle", "searching", "connecting", "pairing", "waiting_usb")

    def __init__(self, kind):
        Screen.__init__(self)
        self.kind = kind
        self.title_key = self.TITLES[kind]
        self.mode = "menu"          # menu | peers | progress
        self.caps = None
        self.caps_err = None
        self.peers = []
        self.reply = {}
        self.started = 0.0
        self.action_key = "tr.starting"
        self._anim_state = None     # last state seen by scene(), for the plug-in animation
        self._anim_since = 0.0

    # -- capabilities -----------------------------------------------------------------
    def on_enter(self, app):
        self.load_caps(app)

    def load_caps(self, app):
        def cb(res):
            if res.ok:
                self.caps, self.caps_err = res.data, None
            else:
                self.caps, self.caps_err = None, res
        self.job(app, ["caps"], "tr.checking", cb, 20.0)

    def problems(self):
        c = self.caps or {}
        out = []
        if self.kind in ("wifi-direct", "usb", "hotspot") and c.get("root") is False and c.get("sudo") is False:
            out.append("msg.no_root")
        if self.kind == "wifi-direct" and c.get("wifi_p2p") is False:
            out.append("msg.p2p_unsupported")
        if self.kind == "hotspot" and c.get("softap") is False:
            out.append("msg.softap_unsupported")
        if self.kind == "usb" and c.get("usb_gadget") is False and c.get("usb_host_net") is False:
            out.append("msg.usb_unsupported")
        if self.kind == "lan" and c.get("lan") is False:
            out.append("msg.lan_unavailable")
        return out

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
        if self.mode == "peers":
            return self._peer_rows(app)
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
        if ready:
            rows.append(text(t("tr.ready"), "ok"))
        if self.caps_err is not None:
            rows.append(item("retry", t("common.retry")))
            return rows
        if self.kind == "wifi-direct":
            rows += [item("search", t("tr.search"), ready), item("listen", t("tr.listen"), ready),
                     item("restore-originals", t("cores.menu_restore_originals"))]
        elif self.kind == "usb":
            rows.append(item("usb", t("tr.start_usb"), ready))
        elif self.kind == "hotspot":
            rows += [item("hotspot-start", t("tr.start_hotspot"), ready),
                     item("hotspot-join", t("tr.join_hotspot"), ready)]
        else:
            rows.append(item("lan", t("tr.start_lan"), ready))
        return rows

    def peer_names(self):
        names = []
        for i, p in enumerate(self.peers):
            n = short_name(p.get("name"), i)
            if n in names:                    # same name twice: tell them apart by number
                n = (n[:SHORT_NAME - 3] + " %d" % (i + 1))[:SHORT_NAME]
            names.append(n)
        return names

    def scene(self, app):
        t = app.tr
        if self.mode == "peers":
            sel = None
            if self.sel_id and self.sel_id.startswith("peer:"):
                sel = int(self.sel_id.split(":")[1])
            return {"kind": "peers", "names": self.peer_names(), "sel": sel}   # scene picks the visible window
        kind = "cable" if self.kind == "usb" else "wifi"
        state = app.status.get("state") or "idle"
        now = app.now()
        if self.mode != "progress":
            searching = bool(self.busy) and self.kind == "wifi-direct"
            return {"kind": kind, "state": "waiting" if searching else "idle",
                    "label": t("tr.scanning") if searching else None, "tone": "warn"}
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
        return {"kind": kind, "state": "waiting", "label": t("tr.art_waiting"), "tone": "warn"}

    def _peer_rows(self, app):
        t = app.tr
        rows = []
        if self.peers:
            rows.append(head(t("tr.peers")))
            for i, n in enumerate(self.peer_names()):
                rows.append(item("peer:%d" % i, n))
        else:
            rows.append(text(t("tr.no_peers"), "warn"))
        rows.append(item("rescan", t("tr.search_again")))
        return rows

    def _progress_rows(self, app):
        t = app.tr
        st = app.status
        state = st.get("state") or "idle"
        rows = [kv(t("status.state"), t("state." + state) if app.i18n.has("state." + state) else state)]
        ssid = self.reply.get("ssid")
        pw = self.reply.get("passphrase") or self.reply.get("psk") or self.reply.get("password")
        if ssid:
            rows.append(kv(t("tr.ssid"), ssid))
        if pw:
            rows.append(kv(t("tr.passphrase"), pw))
        if state == "connected":
            rows.append(text(t("msg.connected"), "ok"))
            if st.get("peer_name"):
                rows.append(kv(t("status.peer_name"), st["peer_name"]))
            rows.append(item("open-status", t("menu.status")))
        elif state == "error":
            rows.append(text(app.msg(st.get("message") or "msg.unknown_error"), "bad"))
            rows.append(item("again", t("common.retry")))
        elif state == "waiting_usb":
            rows.append(text(t("msg.waiting_usb"), "warn"))
        elif state == "pairing":
            rows.append(text(t("pair.waiting")))
            rows.append(item("open-pair", t("pair.title")))
        else:
            rows.append(text(t(self.action_key)))
        rows.append(item("cancel", t("tr.cancel")))
        return rows

    def spinning(self, app):
        if self.mode != "progress":
            return False
        return (app.status.get("state") or "idle") in self.ACTIVE_STATES

    # -- actions ----------------------------------------------------------------------
    def on_accept(self, app, row):
        i = row.id
        if i == "retry":
            self.load_caps(app)
        elif i == "restore-originals":
            app.push(ReplaceCoresScreen("restore"))
        elif i in ("search", "rescan"):
            self._scan(app)
        elif i == "listen":
            self._start(app, ["wifi-direct", "listen"], "tr.waiting")
        elif i.startswith("peer:"):
            p = self.peers[int(i.split(":")[1])]
            self._start(app, ["wifi-direct", "connect", p.get("addr", "")], "tr.connecting")
        elif i == "usb":
            self._start(app, ["usb", "start"], "tr.starting")
        elif i == "hotspot-start":
            self._start(app, ["hotspot", "start"], "tr.starting")
        elif i == "hotspot-join":
            self._start(app, ["hotspot", "join"], "tr.connecting")
        elif i == "lan":
            self._start(app, ["lan", "start"], "tr.starting")
        elif i == "open-status":
            app.push(StatusScreen())
        elif i == "open-pair":
            app.push(PairScreen())
        elif i == "again":
            self.mode = "menu"
            self.sel_id = None
        elif i == "cancel":
            app.ask(app.tr("disc.confirm"), lambda: self._cancel(app))

    def _scan(self, app):
        def cb(res):
            if not res.ok:
                app.info(app.error_text(res))
                return
            peers = res.data.get("peers") or []
            self.peers = [p for p in peers if isinstance(p, dict)]
            self.mode = "peers"
            self.sel_id = None
        self.job(app, ["wifi-direct", "scan"], "tr.scanning", cb, 45.0)

    def _start(self, app, args, action_key):
        def cb(res):
            if not res.ok:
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

    def on_back(self, app):
        if self.mode == "peers":
            self.mode, self.sel_id = "menu", None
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
        rows = []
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
        rows = [
            kv(t("status.state"), t("state." + state) if app.i18n.has("state." + state) else state),
            kv(t("status.transport"), t("transport." + tr_) if tr_ else t("common.none")),
            kv(t("status.role"), t("role." + role) if role else t("common.none")),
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
        return rows

    def scene(self, app):
        st = app.status
        return {"kind": "status", "link": "cable" if st.get("transport") == "usb" else "wifi",
                "connected": (st.get("state") or "idle") == "connected"}

    def on_accept(self, app, row):
        if row.id == "diag":
            app.push(DiagScreen())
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
class ProfileScreen(Screen):
    """Network optimization: ptctl profile get | set <name>."""
    title_key = "profile.title"
    PROFILES = ("normal", "low_latency", "turbo", "auto")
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
    """One screen per cores action: install / update / set-default / restore."""
    KINDS = {
        "install": ("cores.menu_install", "cores.install_desc", "cores.run_install", "cores.installing",
                    ["cores", "install"], "cores.installed_ok"),
        "update": ("menu.update_cores", "cores.update_desc", "cores.run_update", "cores.updating",
                   ["cores", "update"], "cores.updated_ok"),
        "set-default": ("menu.default_cores", "cores.default_desc", "cores.run_default", "cores.setting",
                        ["cores", "set-default"], "cores.default_ok"),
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

    def rows(self, app):
        t = app.tr
        rows = [text(t(self.desc_key)), item("run", t(self.run_key))]
        if self.kind == "install":          # Install / Manage Cores: replace-in-place mode and its undo
            rows += [item("replace", t("cores.menu_replace")), item("restore-originals", t("cores.menu_restore_originals"))]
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

    def on_accept(self, app, row):
        if row.id == "replace":
            app.push(ReplaceCoresScreen("replace"))
            return
        if row.id == "restore-originals":
            app.push(ReplaceCoresScreen("restore"))
            return
        if row.id != "run":
            return
        if self.kind == "restore":
            app.ask(app.tr("cores.restore_confirm"), lambda: self._begin(app))
        else:
            self._begin(app)

    def _begin(self, app):
        self.log = []
        after = self._after_install if self.kind == "install" else None
        self._exec(app, list(self.args), self.busy_key, self.ok_key, after)

    def _exec(self, app, args, busy_key, ok_key, after=None):
        def cb(res):
            auth = res.data.get("needs_authorization") if isinstance(res.data, dict) else None
            if auth and "--authorize" not in args:
                path = str(auth)

                def go():
                    self._exec(app, args + ["--authorize", path], busy_key, ok_key, after)

                def no():
                    self.log.append(("warn", "msg.cancelled"))
                app.ask(app.tr("cores.authorize", path=path), go, yes_no=True, on_no=no)
                return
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
        dflt = data.get("defaults")
        if isinstance(dflt, dict) and dflt:
            self.log.append(("kv", "cores.list_defaults", ", ".join(sorted(str(k) for k in dflt))))
        for w in as_list(data.get("warnings")):
            if isinstance(w, str):
                self.log.append(("warn", w))

    def _after_install(self, app, data):
        warns = [w for w in as_list(data.get("warnings")) if isinstance(w, str)]
        if data.get("default_supported") is False or "msg.auto_default_unsupported" in warns:
            if "msg.auto_default_unsupported" not in warns:
                self.log.append(("warn", "msg.auto_default_unsupported"))
            return
        app.ask(app.tr("cores.ask_default"),
                lambda: self._exec(app, ["cores", "set-default"], "cores.setting", "cores.default_ok"),
                yes_no=True)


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
                and not str(f.get("name") or "").lower().startswith(
                    ("gpsp_pixeltether", "gambatte_pixeltether"))]
        skipped = [f for f in found if isinstance(f, dict) and f.get("reason") not in (None, "ours")]
        return ready, ours, skipped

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
            if ready:
                rows.append(head(t("cores.list_ready")))
                rows += [text("%s (%s)" % (f.get("path"), f.get("arch") or "?")) for f in ready]
            if ours:
                rows.append(head(t("cores.list_ours")))
                rows += [text(str(f.get("path")), "ok") for f in ours]
            if skipped:
                rows.append(head(t("cores.list_skipped")))
                rows += [text("%s: %s" % (f.get("path"), self._reason(app, f.get("reason"))), "warn") for f in skipped]
                rows.append(text(t("cores.fallback"), "muted"))
            if ready:
                rows.append(item("run", t("cores.replace_run", n=len(ready))))
        return rows + self._log_rows(app)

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
            if need and str(need) not in auth:
                path = str(need)

                def no():
                    self.log.append(("warn", "msg.cancelled"))
                app.ask(app.tr("cores.authorize", path=path),
                        lambda: self._replace(app, tuple(auth) + (path,)), yes_no=True, on_no=no)
                return
            if not res.ok:
                self.log.append(("err", res.error or "msg.unknown_error", res.detail))
                return
            d = res.data
            self.log.append(("ok", "cores.replace_ok"))
            for key, label in (("replaced", "cores.list_replaced"), ("already_ours", "cores.list_ours")):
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
