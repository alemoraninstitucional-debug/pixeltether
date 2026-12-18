"""Filesystem locations."""
import os

UI_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(UI_DIR)
LOCALES_DIR = os.path.join(APP_DIR, "locales")


def conf_dir():
    return os.environ.get("PIXELTETHER_CONF_DIR") or os.path.join(APP_DIR, "conf")


def settings_path():
    return os.path.join(conf_dir(), "settings.json")


def status_path():
    return os.environ.get("PIXELTETHER_STATUS") or "/tmp/pixeltether/status.json"


def ptctl_argv():
    """Command prefix used to run the backend CLI (overridable for tests)."""
    import sys
    override = os.environ.get("PIXELTETHER_PTCTL")
    path = override or os.path.join(APP_DIR, "backend", "ptctl.py")
    if path.endswith(".py"):
        return [sys.executable, path]
    return [path]
