"""Entry point logic: wires settings, i18n, backend worker, SDL canvas and the main loop."""
import logging
import os
import sys
import time

from . import input as inp
from . import log as ptlog
from . import paths, view
from .app import App
from .backend import Backend, Worker
from .i18n import I18n
from .layout import Layout
from .screens import menu_labels
from .settings import Settings

log = ptlog.get("runner")

TARGET_FRAME_MS = 25
MENU_VISIBLE_ROWS = 9
REPAINT_SECONDS = 1.0       # the same picture again at least this often: another program may have drawn over it


class Pace(object):
    """Which turns of the main loop look at the screen anew. The controls are read every turn (TARGET_FRAME_MS); a screen that
    has stood still for a while is looked at every second turn, then every fourth, until a button or a change."""

    def __init__(self):
        self.still = 0      # frames in a row that changed nothing
        self.skipped = 0

    def due(self, touched):
        if touched:
            self.still = 0
        every = 1 if self.still < 4 else 2 if self.still < 12 else 4
        self.skipped += 1
        if self.skipped < every:
            return False
        self.skipped = 0
        return True

    def drawn(self, changed):
        self.still = 0 if changed else self.still + 1


def layout_for(i18n, w, h):
    """Layout sized so the main menu fits in every language."""
    labels = menu_labels(i18n)
    header_cols = 2 + len(i18n.tr("app.title")) + 1 + len(i18n.tr("app.tagline")) + 2
    # The 15-item menu scrolls; the scale is chosen so MENU_VISIBLE_ROWS rows are always visible.
    return Layout(w, h, nrows=MENU_VISIBLE_ROWS, min_cols=max(30, max(len(s) for s in labels)),
                  header_cols=header_cols)


def parse_size(s):
    try:
        w, h = s.lower().split("x")
        return int(w), int(h)
    except (ValueError, AttributeError):
        return None


def main(argv=None):
    ptlog.setup()
    ptlog.install_excepthooks()
    ptlog.log_environment()
    try:
        return run(argv)
    except SystemExit:
        raise
    except BaseException:
        log.critical("fatal error, exiting", exc_info=True)
        sys.stderr.write("pixeltether: fatal error, see %s\n" % (ptlog.log_path() or "the log"))
        return 1
    finally:
        log.info("exit")
        logging.shutdown()


def run(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    windowed = parse_size(os.environ.get("PIXELTETHER_WINDOWED"))
    melee_env = None            # --melee-prelaunch --melee-env FILE: only the menu shown before Melee starts
    for i, a in enumerate(argv):
        if a == "--windowed" and i + 1 < len(argv):
            windowed = parse_size(argv[i + 1])
        if a == "--melee-env" and i + 1 < len(argv):
            melee_env = argv[i + 1]
    prelaunch = "--melee-prelaunch" in argv and bool(melee_env)
    from .render import FrameCanvas, SDLCanvas
    from .sdl import SDLError
    try:
        canvas = SDLCanvas(windowed=windowed)
    except SDLError as e:
        log.error("cannot start the display (SDL2): %s", e)
        sys.stderr.write("pixeltether: cannot start the display (SDL2): %s\n" % e)
        return 2
    canvas.open_controllers()
    settings = Settings()
    i18n = I18n(lang=settings.language)
    worker = Worker(Backend())
    app = App(i18n, settings, worker)
    if prelaunch:
        # the Melee menu never touches the network or the link: no splash, no Wi-Fi baseline, no update check
        app.start_melee_prelaunch(melee_env)
    else:
        if os.environ.get("PIXELTETHER_NO_SPLASH") != "1":
            app.start_splash()
        # the Wi-Fi state at launch (radio, network, tethering): leaving a link restores exactly this
        worker.submit(["wifi", "baseline"], None, 30.0)
        # quiet update check (own thread, ~5 s, only works when there is already internet; never changes the network)
        if os.environ.get("PIXELTETHER_NO_UPDATE_CHECK") != "1":
            from . import update
            update.auto_check(app)
    pad = app.pad
    pad.devices = canvas.devices
    mapper = inp.InputMapper(pad=pad)
    # Like PortMaster ports: trust SDL's GameController mapping (SDL_GAMECONTROLLERCONFIG / gamecontrollerdb
    # set up by control.txt), A = accept, B = back. No first-run question; calibration stays optional
    # under Status & diagnostics > Controls.
    layouts = {}
    logged = [None]
    frame, pace, painted = FrameCanvas(canvas), Pace(), None
    try:
        while not app.quit:
            touched = False
            for raw in canvas.poll_events():
                touched = True
                ev = inp.decode(raw)
                app.feed_raw(ev, inp.which_of(raw))
                for action in mapper.feed(ev, app.now(), inp.which_of(raw)):
                    app.handle(action)
            for action in mapper.tick(app.now()):
                touched = True
                app.handle(action)
            app.tick()
            if not pace.due(touched):
                canvas.delay(TARGET_FRAME_MS)
                continue
            size = canvas.refresh_size()
            key = (size, i18n.lang)
            if key not in layouts:
                layouts[key] = layout_for(i18n, *size)
                log.info("display %dx%d lang=%s: layout scale=%s", size[0], size[1], i18n.lang,
                         layouts[key].s)
                if logged[0] is None:
                    logged[0] = True
                    ptlog.log_session(canvas, settings, pad, layouts[key], i18n.lang)
            view.draw(app, frame, layouts[key])
            now = time.monotonic()
            force = painted is None or now - painted >= REPAINT_SECONDS
            changed = frame.present(force)
            pace.drawn(changed)
            if changed or force:
                painted = now
            canvas.delay(TARGET_FRAME_MS)
    finally:
        worker.stop()
        canvas.close()
    return getattr(app, "exit_code", 0) or 0
