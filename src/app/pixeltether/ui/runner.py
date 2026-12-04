"""Entry point logic: wires settings, i18n, backend worker, SDL canvas and the main loop."""
import os
import sys
import time

from . import input as inp
from . import paths, view
from .app import App
from .backend import Backend, Worker
from .i18n import I18n
from .layout import Layout
from .screens import MainMenu
from .settings import Settings

TARGET_FRAME_MS = 25
MENU_VISIBLE_ROWS = 9


def layout_for(i18n, w, h):
    """Layout sized so the main menu fits in every language."""
    labels = [i18n.tr(k) for _, k in MainMenu.ITEMS]
    for code in i18n.LANGS:
        labels += [i18n.tables[code].get(k, "") for _, k in MainMenu.ITEMS]
    header_cols = 2 + len(i18n.tr("app.title")) + 1 + len(i18n.tr("app.tagline")) + 2
    # The 15-item menu scrolls; the scale is chosen so MENU_VISIBLE_ROWS rows are always visible.
    return Layout(w, h, nrows=MENU_VISIBLE_ROWS, min_cols=max(len(s) for s in labels),
                  header_cols=header_cols)


def parse_size(s):
    try:
        w, h = s.lower().split("x")
        return int(w), int(h)
    except (ValueError, AttributeError):
        return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    windowed = parse_size(os.environ.get("PIXELTETHER_WINDOWED"))
    for i, a in enumerate(argv):
        if a == "--windowed" and i + 1 < len(argv):
            windowed = parse_size(argv[i + 1])
    from .render import SDLCanvas
    from .sdl import SDLError
    try:
        canvas = SDLCanvas(windowed=windowed)
    except SDLError as e:
        sys.stderr.write("pixeltether: cannot start the display (SDL2): %s\n" % e)
        return 2
    canvas.open_controllers()
    settings = Settings()
    i18n = I18n(lang=settings.language)
    worker = Worker(Backend())
    app = App(i18n, settings, worker)
    mapper = inp.InputMapper()
    layouts = {}
    try:
        while not app.quit:
            for raw in canvas.poll_events():
                for action in mapper.feed(inp.decode(raw), app.now()):
                    app.handle(action)
            for action in mapper.tick(app.now()):
                app.handle(action)
            app.tick()
            size = canvas.refresh_size()
            key = (size, i18n.lang)
            if key not in layouts:
                layouts[key] = layout_for(i18n, *size)
            view.draw(app, canvas, layouts[key])
            canvas.present()
            canvas.delay(TARGET_FRAME_MS)
    finally:
        worker.stop()
        canvas.close()
    return 0
