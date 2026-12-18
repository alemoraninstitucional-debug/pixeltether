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

    WIFI_BANDS = ("2.4", "5")

    @property
    def wifi_band(self):
        """Band of the rooms this console creates (Diagnostics > Wi-Fi band). Default 2.4 GHz (most compatible)."""
        b = self.data.get("wifi_band")
        return b if b in self.WIFI_BANDS else "2.4"

    def set_wifi_band(self, band):
        if band not in self.WIFI_BANDS:
            return False
        self.data["wifi_band"] = band
        self.data["version"] = VERSION
        return save(self.data, self.path)

    WIFI_DRIVERS = ("auto", "original")

    @property
    def wifi_driver(self):
        """v0.10.12: "auto" uses the bundled Wi-Fi driver on consoles where it is known to help (RG353V dArkOS)
        during a link; "original" never swaps. Read by the backend (wifi_driver.pref) from this same file."""
        v = self.data.get("wifi_driver")
        return v if v in self.WIFI_DRIVERS else "auto"

    def set_wifi_driver(self, v):
        if v not in self.WIFI_DRIVERS:
            return False
        self.data["wifi_driver"] = v
        self.data["version"] = VERSION
        return save(self.data, self.path)

    @property
    def wifi_driver_declined(self):
        """Id of the downloadable Wi-Fi driver the user said no to (not offered again; Wi-Fi > Advanced still can)."""
        return self.data.get("wifi_driver_declined")

    def set_wifi_driver_declined(self, pid):
        self.data["wifi_driver_declined"] = pid
        self.data["version"] = VERSION
        return save(self.data, self.path)

    LINK_MODES = ("normal", "low_latency", "turbo")

    @property
    def link_mode(self):
        """Last Wi-Fi connection mode chosen (popup after a Wi-Fi link / Status). Default: Optimized.
        "auto" (v0.8.1 and older) means Optimized."""
        m = self.data.get("link_mode")
        return m if m in self.LINK_MODES else "low_latency"

    def set_link_mode(self, mode):
        if mode not in self.LINK_MODES:
            return False
        self.data["link_mode"] = mode
        self.data["version"] = VERSION
        return save(self.data, self.path)

    def save(self):
        """Write the settings as they are now (used by the Melee menu, which keeps its own section)."""
        self.data["version"] = VERSION
        return save(self.data, self.path)

    def set_language(self, lang):
        if lang not in LANGUAGES:
            return False
        self.data["language"] = lang
        self.data["version"] = VERSION
        return save(self.data, self.path)
