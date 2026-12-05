"""Persistent settings: <app>/conf/settings.json, written atomically (tmp + rename)."""
import json
import os

from . import log as ptlog
from . import paths

log = ptlog.get("settings")

LANGUAGES = ("en", "es")
VERSION = 1


def defaults():
    return {"language": "en", "version": VERSION}


def load(path=None):
    """Load settings; missing or corrupt files give defaults (never raises)."""
    path = path or paths.settings_path()
    data = defaults()
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k, v in raw.items():
                data[k] = v
    except (OSError, ValueError) as e:
        if os.path.exists(path):
            log.warning("settings unreadable (%s), using defaults: %s", path, e)
        else:
            log.info("no settings file yet (%s)", path)
        return defaults()
    if data.get("language") not in LANGUAGES:
        data["language"] = "en"
    data["version"] = VERSION
    return data


def save(data, path=None):
    """Atomic write. Returns True on success."""
    path = path or paths.settings_path()
    d = os.path.dirname(path)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        os.makedirs(d, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except OSError as e:
        log.error("cannot save settings to %s: %s", path, e)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


class Settings:
    def __init__(self, path=None):
        self.path = path or paths.settings_path()
        self.data = load(self.path)

    @property
    def language(self):
        return self.data["language"]

    @property
    def controls(self):
        """Saved button calibration (dict) or None when the user was never asked."""
        c = self.data.get("controls")
        return c if isinstance(c, dict) and c.get("mode") in ("custom", "default") else None

    def set_controls(self, controls):
        self.data["controls"] = controls
        self.data["version"] = VERSION
        return save(self.data, self.path)

    @property
    def usb_cable(self):
        """Last USB Direct connection choice: "cc" (USB-C to USB-C) or "otg" (adapter + cable)."""
        return self.data.get("usb_cable") if self.data.get("usb_cable") in ("cc", "otg") else "otg"

    def set_usb_cable(self, value):
        if value not in ("cc", "otg"):
            return False
        self.data["usb_cable"] = value
        self.data["version"] = VERSION
        return save(self.data, self.path)

    @property
    def cc_experimental_ok(self):
        """The experimental USB-C to USB-C notice was confirmed once (it is not shown again)."""
        return self.data.get("cc_experimental_ok") is True

    def set_cc_experimental_ok(self):
        self.data["cc_experimental_ok"] = True
        self.data["version"] = VERSION
        return save(self.data, self.path)

    def set_language(self, lang):
        if lang not in LANGUAGES:
            return False
        self.data["language"] = lang
        self.data["version"] = VERSION
        return save(self.data, self.path)
