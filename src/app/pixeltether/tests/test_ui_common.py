"""Shared fixtures for the UI tests (no tests here)."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
for p in (HERE, APP):
    if p not in sys.path:
        sys.path.insert(0, p)

from ui.app import App  # noqa: E402
from ui.backend import Backend, Worker  # noqa: E402
from ui.i18n import I18n  # noqa: E402
from ui.settings import Settings  # noqa: E402

FAKE = os.path.join(APP, "tools", "fake_ptctl.py")


class FakeClock(object):
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


class UITestCase(unittest.TestCase):
    """Creates temp conf/status dirs, a fake ptctl and an App wired to them."""
    wall = 1700000000.0

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ptui_", dir=os.environ.get("PT_TEST_TMP"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = os.path.join(self.tmp, "conf")
        self.status_path = os.path.join(self.tmp, "status.json")
        self.log = os.path.join(self.tmp, "calls.log")
        self.scenario_path = os.path.join(self.tmp, "scenario.json")
        self._env = dict(os.environ)
        os.environ["PIXELTETHER_CONF_DIR"] = self.conf
        os.environ["PIXELTETHER_STATUS"] = self.status_path
        os.environ["PIXELTETHER_DIAG_DIR"] = self.tmp
        os.environ["PT_FAKE_LOG"] = self.log
        os.environ["PT_FAKE_SCENARIO"] = self.scenario_path
        self.addCleanup(self._restore_env)
        self.scenario({})
        self.clock = FakeClock()
        self.apps = []

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._env)

    def scenario(self, d):
        with open(self.scenario_path, "w") as f:
            json.dump(d, f)

    def set_status(self, **kw):
        st = {"version": 1, "state": "idle", "transport": None, "role": None, "rom_share": False,
              "message": None, "daemon_pid": None, "since": None}
        st.update(kw)
        with open(self.status_path, "w") as f:
            json.dump(st, f)

    def make_app(self, lang=None, backend_argv=None):
        settings = Settings()
        i18n = I18n(lang=lang or settings.language)
        worker = Worker(Backend(backend_argv or [sys.executable, FAKE]))
        self.addCleanup(worker.stop)
        app = App(i18n, settings, worker, status_path=self.status_path, clock=self.clock,
                  wall=lambda: self.wall)
        self.apps.append(app)
        return app

    def pump(self, app, timeout=10.0):
        self.assertTrue(app.worker.wait_idle(timeout), "backend jobs did not finish")
        app.tick()

    def calls(self, keep_info=False):
        """Backend invocations in order. The install/update screens query `cores info` when they open;
        it is left out unless keep_info=True."""
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            lines = [ln.strip() for ln in f if ln.strip()]
        return lines if keep_info else [ln for ln in lines if ln not in ("cores info", "usb power", "wifi state", "board",
                                                                    "cores tidy", "cores census", "cores check", "wifi band",
                                                                    "update check")
                                        and not ln.startswith("wifi driver")]   # v0.10.13: test_ui_wifi_driver checks them

    ROUTES = {"wifi-direct": ("wifi",), "usb": ("cable",), "hotspot": ("aplan", "hotspot"),
              "lan": ("aplan", "lan"), "status": ("tools", "status"), "diag": ("tools", "diag"), "usbdiag": ("tools", "usbdiag"),
              "optimize": ("tools", "optimize"), "perms": ("tools", "perms"), "controls": ("tools", "controls"),
              "language": ("tools", "language"), "disconnect": ("tools", "disconnect"),
              "install": ("cores", "install-cores"), "restore": ("cores", "restore-cores")}

    def goto(self, app, name):
        """Open a screen the way the user does: pick tiles / submenu items of the grid by id and accept.
        ("update" has no menu entry any more: pushed directly.)"""
        from ui.screens import CoresActionScreen
        if name == "update":
            app.push(CoresActionScreen("update"))
            self.pump(app)
            return
        for step in self.ROUTES[name]:
            app.screen.sel_id = step
            self.press(app, "accept")

    def press(self, app, *actions):
        for a in actions:
            app.handle(a)
            self.pump(app)
