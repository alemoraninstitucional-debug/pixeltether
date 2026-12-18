"""Locale tables (locales/*.json). Every user-visible string goes through tr()."""
import json
import os

from . import paths


class _Safe(dict):
    def __missing__(self, key):
        return "{" + key + "}"


class I18n:
    LANGS = ("en", "es")

    def __init__(self, locales_dir=None, lang="en"):
        self.dir = locales_dir or paths.LOCALES_DIR
        self.tables = {}
        for code in self.LANGS:
            try:
                with open(os.path.join(self.dir, code + ".json"), "r", encoding="utf-8") as f:
                    self.tables[code] = json.load(f)
            except (OSError, ValueError):
                self.tables[code] = {}
        self.lang = lang if lang in self.LANGS else "en"

    def set_language(self, lang):
        if lang in self.LANGS:
            self.lang = lang

    def has(self, key):
        return key in self.tables[self.lang] or key in self.tables["en"]

    def tr(self, key, **kw):
        text = self.tables[self.lang].get(key)
        if text is None:
            text = self.tables["en"].get(key, key)
        if kw:
            try:
                return text.format_map(_Safe(kw))
            except (ValueError, IndexError):
                return text
        return text

    def all_texts(self, prefix):
        """Texts of every language for keys starting with prefix (layout sizing)."""
        out = []
        for code in self.LANGS:
            out += [v for k, v in self.tables[code].items() if k.startswith(prefix)]
        return out
