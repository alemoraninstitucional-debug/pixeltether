"""Persistent settings: <app>/conf/settings.json, written atomically (tmp + rename)."""
import json
import os
import sys

from . import paths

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
    except (OSError, ValueError):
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
        sys.stderr.write("pixeltether: cannot save settings: %s\n" % e)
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

    def set_language(self, lang):
        if lang not in LANGUAGES:
            return False
        self.data["language"] = lang
        self.data["version"] = VERSION
        return save(self.data, self.path)
