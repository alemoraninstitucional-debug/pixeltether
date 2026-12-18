"""Core versions (v0.8.2): each PixelTether link core has its own version, independent of the app version.

- In the .so: the string "PixelTether-core <id> X.Y.Z" (PT_CORE_ID in src/gpsp/libretro/pt_version.h,
  PT_GB_CORE_ID in src/gambatte/.../pt_directlink.h). Cores built before v0.8.2 have none: version None.
- In the .info: display_version = "X.Y.Z".
- In the app package: cores/components.json, written by packaging/build_package.py: {"schema": 1, "kind": "app",
  "app": "0.8.2", "cores": {id: {"version", "files": {arch: {"so": {sha256, size}, "info": {...}}}}}}. The app
  release (tag v*) carries the same manifest as a fenced ```json pixeltether-components``` block in its notes.
- Core releases (tags <id>-vX.Y.Z, pre-releases that never become "Latest"; assets: the core zip + its source zip)
  carry a kind "core" manifest (backend/corecatalog.py describes and validates it) in their notes, read by the
  updater from the release list (no extra download), and as components.json inside the core zip. stdlib only.
"""
import hashlib
import json
import os
import re

import corecatalog

CORE_NAMES = corecatalog.BUILTIN_IDS
LABELS = {"gpsp": "gpSP", "gambatte": "Gambatte"}
ID_RE = re.compile(rb"PixelTether-core ([a-z0-9][a-z0-9_-]{0,23}) (\d{1,4}\.\d{1,4}\.\d{1,4})\x00")
VER_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
MANIFEST = "components.json"
BLOCK_RE = re.compile(r"```json pixeltether-components[ \t]*\r?\n(.*?)\r?\n```", re.S)
SCHEMA = 1
MAX_SCAN = 64 << 20


def parse(v):
    if not isinstance(v, str) or not VER_RE.match(v):
        return None
    return tuple(int(x) for x in v.split("."))


def label(cid, man=None):
    if man and man.get("name"):
        return man["name"]
    return LABELS.get(cid, cid)


def so_version(path, name=None):
    """(id, "X.Y.Z") embedded in a core .so, or None (older build, not ours, unreadable)."""
    try:
        with open(path, "rb") as f:
            tail, total = b"", 0
            while total < MAX_SCAN:
                chunk = f.read(1 << 20)
                if not chunk:
                    return None
                total += len(chunk)
                for m in ID_RE.finditer(tail + chunk):
                    if name is None or m.group(1).decode() == name:
                        return m.group(1).decode(), m.group(2).decode()
                tail = chunk[-64:]
    except OSError:
        return None
    return None


def info_version(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            m = re.search(r'^display_version\s*=\s*"v?([0-9.]+)"', f.read(), re.M)
    except OSError:
        return None
    return m.group(1) if m and parse(m.group(1)) else None


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def validate(m, raw_len=0):
    """A component manifest (kind "app" or "core"), checked; None when anything is off (then it is ignored)."""
    if not isinstance(m, dict) or m.get("schema") != SCHEMA or raw_len > corecatalog.MAX_MANIFEST:
        return None
    if m.get("kind") == "core":
        try:
            return corecatalog.validate_core(m, raw_len)
        except corecatalog.ManifestError:
            return None
    if m.get("kind") == "patch":                  # v0.11: Melee patch release (melee.py)
        try:
            return corecatalog.validate_patch(m, raw_len)
        except corecatalog.ManifestError:
            return None
    if m.get("kind") == "app":
        cores = m.get("cores")
        if not parse(m.get("app")) or not isinstance(cores, dict) or len(cores) > corecatalog.MAX_LIST:
            return None
        for cid, c in cores.items():
            if not (isinstance(cid, str) and corecatalog.ID_RE.match(cid) and isinstance(c, dict)
                    and parse(c.get("version"))):
                return None
            try:
                corecatalog._files(c.get("files"), None, None)
            except corecatalog.ManifestError:
                return None
        return m
    return None


def from_release_body(body):
    """The manifest block of a release's notes, validated, or None (older releases have none)."""
    if not isinstance(body, str):
        return None
    m = BLOCK_RE.search(body)
    if not m:
        return None
    try:
        return validate(json.loads(m.group(1)), len(m.group(1)))
    except ValueError:
        return None


def bundled(app_dir):
    """The app's own cores/components.json (validated), or None (packages before v0.8.2)."""
    try:
        with open(os.path.join(app_dir, "cores", MANIFEST), "r") as f:
            return validate(json.load(f))
    except (OSError, ValueError):
        return None


def bundled_versions(app_dir):
    """{id: version} of the cores the app carries: components.json (built-in and downloaded cores), else the
    string inside each .so."""
    m = bundled(app_dir)
    if m and m.get("kind") == "app":
        return {k: v["version"] for k, v in m["cores"].items()}
    out = {}
    for dp, _dns, fns in os.walk(os.path.join(app_dir, "cores")):
        for fn in fns:
            mm = re.match(r"^([a-z0-9][a-z0-9_-]{0,23})_pixeltether_libretro\.so$", fn)
            if mm and mm.group(1) not in out:
                v = so_version(os.path.join(dp, fn), mm.group(1))
                if v:
                    out[mm.group(1)] = v[1]
    return out
