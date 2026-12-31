"""In-app updater, UI side (backend: `ptctl update check|apply`, backend/updater.py).

Two entry points share one flow (offer -> download/verify/swap in the backend -> restart):
- automatic: a quiet background check at launch (about 5 s, no network change: it only works when the console
  already has internet). It offers a newer version once per launch and says nothing when up to date, offline or
  on error (log only). A declined version is not offered again in the same session.
- manual: Status & diagnostics > "Check for update" (also on the Connection status screen). Always answers:
  update offered, "You are up to date (X.Y.Z)", or the error.
After an install the app exits with RESTART_EXIT; the launcher starts it once more.
"""
import json
import os
import threading

from . import log as ptlog
from . import paths

log = ptlog.get("update")

RESTART_EXIT = 77
FLAG = "update-done.json"
AUTO_TIMEOUT = 30.0       # own thread, nobody waits; the backend gives each request 5 s (--quick)
APPLY_TIMEOUT = 900.0
LIVE = ("connected", "connecting", "searching", "pairing", "waiting_usb")


def _state(app):
    return (app.status or {}).get("state") or "idle"


def auto_check(app, backend=None):
    """Background check at launch, on its own thread (the job worker runs jobs one after another, so the
    check must not sit in its queue). Quiet unless a newer version exists; the result is picked up by
    poll_auto() from App.tick."""
    if getattr(app, "update_auto_done", False):
        return None
    app.update_auto_done = True
    be = backend or app.worker.backend

    def run():
        try:
            res = be.call(["update", "check", "--quick"], AUTO_TIMEOUT)
        except Exception as e:      # never reaches the user
            log.info("automatic update check failed: %r", e)
            return
        app.update_auto_result = res
    t = threading.Thread(target=run, name="update-check", daemon=True)
    t.start()
    return t


def poll_auto(app):
    """UI thread: handle the automatic check's result once; offer when nothing else is on screen."""
    res = getattr(app, "update_auto_result", None)
    if res is not None:
        app.update_auto_result = None
        if not res.ok:
            log.info("automatic update check: %s %s", res.error, (res.detail or "")[:160])
        else:
            d = res.data or {}
            log.info("automatic update check: installed %s, newest %s, build %s", d.get("current"),
                     d.get("latest"), d.get("build_id"))
            app.update_info = d
            if isinstance(d.get("wifi_driver"), dict):     # v0.10.12: status with the newest driver catalog
                app.wifi_driver = d["wifi_driver"]
            if d.get("update") and offer_key(d) not in app.update_declined and not app.update_offered:
                app.pending_update = d
    d = getattr(app, "pending_update", None)
    if d and not app.dialog and not app.screen.busy and app.exit_at is None and not app.quit:
        app.pending_update = None
        if not app.update_offered:
            offer(app, d)


def manual_check(app, screen):
    def cb(res):
        if not res.ok:
            app.info(app.error_text(res))
            return
        d = res.data or {}
        app.update_info = d
        if d.get("update"):
            offer(app, d, manual=True)
        else:
            app.info(app.tr("update.up_to_date", version=d.get("current") or "?"))
    screen.job(app, ["update", "check"], "update.checking", cb, 60.0)


def fmt_size(n):
    n = int(n or 0)
    return "%d KB" % max(1, (n + 512) // 1024) if n < (1 << 20) else "%.1f MB" % (n / 1048576.0)


def cores_list(app, d):
    """"Gambatte 1.0.1, SNES 1.0.0 (new)" for a core-only update."""
    out = []
    for u in d.get("core_updates") or []:
        s = "%s %s" % (u.get("name") or u.get("core"), u.get("version"))
        out.append(s + (" " + app.tr("update.new_core") if u.get("new") else ""))
    return ", ".join(out)


def offer_key(d):
    if d.get("kind") == "cores":
        return "cores:" + ",".join("%s-%s" % (u.get("core"), u.get("version")) for u in d.get("core_updates") or [])
    return d.get("latest")


def offer(app, d, manual=False):
    latest = d.get("latest") or "?"
    key = offer_key(d)
    app.update_offered = True
    if d.get("kind") == "cores":         # only the changed cores are downloaded, the app stays as it is
        text = app.tr("update.cores_only", list=cores_list(app, d), size=fmt_size(d.get("download_bytes")))
    else:
        text = app.tr("update.available", version=latest, date=d.get("date") or "?")

    def no():
        app.update_declined.add(key)
        log.info("update %s declined%s", key, " (manual check)" if manual else "")
    # the bouncing console above the text (A = update, B = later); animated only while this dialog is open
    app.ask(text, lambda: start_apply(app), yes_no=True, on_no=no,
            art={"kind": "buddy", "mode": "happy", "t0": app.now()})


def start_apply(app):
    """A on the offer: the install screen (bouncing console, working face, progress bar) runs `update apply`."""
    if _state(app) in LIVE:
        app.info(app.tr("update.disconnect_first"))
        return
    from .screens import UpdateScreen
    app.push(UpdateScreen())


def apply_done(app, screen, res):
    """Result of `update apply` / `update cores` (UI thread)."""
    if getattr(screen, "cores_for", None):
        cores_done(app, screen, res)
        return
    if app.screen is screen:
        if not res.ok or not (res.data or {}).get("installed"):
            app.pop()
    if not res.ok:
        app.info(app.error_text(res) + " " + app.tr("update.unchanged"))
        return
    d = res.data or {}
    if not d.get("installed"):
        app.info(app.tr("update.up_to_date", version=d.get("current") or "?"))
        return
    if d.get("kind") == "cores":         # no restart: the new cores go into RetroArch with the usual install
        log.info("core update installed in the app: %s -> %s (verified: %s)", d.get("from"), d.get("to"),
                 d.get("verified"))
        if app.screen is screen:
            app.pop()
        app.update_info = None
        from .screens import CoresActionScreen
        s = CoresActionScreen("install")
        app.push(s)
        log_failed(app, s, d)
        s.run_install(app)              # the user already said yes: no second button to find
        return
    log.info("update installed: %s -> %s (verified: %s)", d.get("from"), d.get("to"), d.get("verified"))
    screen.succeeded(app, d.get("to") or "?")        # happy high jump, then App.restart_for_update


def log_failed(app, target, d):
    bad = ["%s (%s)" % (f.get("name") or f.get("core"), app.msg(f.get("error"))) for f in d.get("failed") or []]
    if bad:
        target.log.append(("fmt", "cores.download_failed", {"list": ", ".join(bad)}, "bad"))


def cores_done(app, screen, res):
    """The downloads the install screen asked for are over: whatever happened, install what the app has now."""
    target = screen.cores_for
    if app.screen is screen:
        app.pop()
    d = res.data if isinstance(res.data, dict) else {}
    if not res.ok:
        target.log.append(("fmt", "cores.download_failed", {"list": app.msg(res.error or "msg.unknown_error")}, "bad"))
    else:
        app.update_info = None
        log.info("cores downloaded: %s (left out: %s)", d.get("to"), d.get("failed"))
        log_failed(app, target, d)
    target.run_install(app)


def progress_path():
    """Written by backend/updater.py during `update apply` (next to status.json)."""
    return os.path.join(os.path.dirname(paths.status_path()), "update-progress.json")


def read_progress():
    try:
        with open(progress_path(), "r") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def take_flag():
    """Note left by the backend for the first start of the new version (read once, then removed)."""
    p = os.path.join(paths.conf_dir(), FLAG)
    try:
        with open(p, "r") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    try:
        os.remove(p)
    except OSError:
        pass
    return d if isinstance(d, dict) else None


def after_update(app, flag):
    """First start after an update: say so; if the package brought new cores, offer the usual install flow
    (never installs cores by itself)."""
    to = flag.get("to") or "?"
    log.info("first start after update %s -> %s (cores changed: %s)", flag.get("from"), to, flag.get("cores_changed"))
    if flag.get("cores_changed"):
        def go():
            from .screens import CoresActionScreen
            app.push(CoresActionScreen("install"))
        app.ask(app.tr("update.done_cores", version=to), go, yes_no=True)
    else:
        app.info(app.tr("update.done", version=to))
