"""Data-driven core catalog (v0.8.2): which link cores this app can install, and how.

Two built-in cores ship with the app (gpsp, gambatte). Every other core comes from a core release
(<id>-vX.Y.Z) whose component manifest fully describes it; the updater stores that manifest, after strict
validation, as <app>/cores/catalog/<id>.json next to the core files, and cores.py installs and assigns it like
the built-in ones, with no app update. Nothing in a manifest is ever executed: it is plain data, checked here.

Manifest fields of a core release (kind "core"), all checked by validate_core():
  schema 1, kind "core", core (id), name (display name), version X.Y.Z, min_app X.Y.Z, capability,
  asset (the core zip's file name), so / info (file names: "<id>_pixeltether_libretro.so/.info"),
  label (the frontend's core name), stock (the stock core file whose frontend entry is cloned, optional),
  stock_so (optional pinned stock emulator file: "<id>_pixeltether_stock.so", no _libretro suffix),
  systems [...], playlists {system: "*.lpl"}, es_ext {system: ".ext"}, muos_folders {system: [folder names]},
  files {arch: {"so": {sha256, size}, "info": {sha256, size}, "stock" (optional): {sha256, size}}}.
  requires (optional): what the console must have, "vulkan" = a Vulkan driver (backend/vulkan.py); instead_of
  (optional): the id of the ordinary core of the same system. Vulkan and OpenGL are installed side by side; of the cores
  of one system the first of these that the console can use is its default: with a requirement and instead_of, with instead_of alone, the ordinary one.
Unknown systems are dropped (ignored), not fatal. Capabilities: what the app must provide. Every capability
this app supports is self-contained in the core (it uses the existing link session / status files, as gpSP
and Gambatte do); anything else is refused with "requires a newer PixelTether".
Reserved ids (no core yet, never shown to users): nes, snes, neogeo, n64.
"""
import json
import os
import re

try:
    from . import vulkan
except ImportError:
    import vulkan

SCHEMA = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
VER_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
ARCH_RE = re.compile(r"^(aarch64|armhf|x86_64|i686|riscv64)$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
NAME_TEXT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ()._+&'-]{0,47}$")
LPL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ()._+&,'-]{0,95}\.lpl$")
EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
FOLDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ()._+&-]{0,47}$")
ASSET_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}\.zip$")
MAX_FILE = 128 << 20          # FBNeo (the Neo Geo core's pinned emulator) is ~85 MB on arm64
MAX_MANIFEST = 64 << 10
MAX_LIST = 16

BUILTIN_IDS = ("gpsp", "gambatte")
RESERVED_IDS = ("nes", "snes", "neogeo", "n64")
# systems a core may be assigned to (ES / Batocera short names); others in a manifest are ignored
KNOWN_SYSTEMS = ("gb", "gbc", "gba", "nes", "fds", "snes", "sfc", "neogeo", "neocd", "n64", "gg", "sms", "md",
                 "genesis", "megadrive", "pce", "ngp", "ngpc", "ws", "wsc", "psx")
# capability -> what this app provides for it ("self-contained": the core does the link flow itself over the
# existing link session; the app only installs it and brings the link up)
CAPABILITIES = {"link-serial": "self-contained", "link-ir": "self-contained", "rfu": "self-contained",
                "solo": "no link"}
REQUIREMENTS = ("vulkan",)
KNOWN_CAPABILITIES = tuple(CAPABILITIES) + ("netplay-lockstep",)
CATALOG_DIR = "catalog"
# link cores that are no longer made, with the ones that took their place. updates.json may name more ("retired", read at
# every update check); once one of its successors is installed a retired core is taken out of the console (cores.py).
RETIRED = {"n64": ("n64vk", "n64gl"), "psx": ("psxvk", "psxgl")}
RETIRED_FILE = "retired.json"
# what a core release manifest says about the two built-in cores (packaging/components.py writes it from this)
BUILTIN_META = {
    "gpsp": {"name": "gpSP", "label": "PixelTether Link (gpSP)", "stock": "gpsp_libretro.so",
             "capability": "link-serial", "systems": ["gba"],
             "playlists": {"gba": "Nintendo - Game Boy Advance.lpl"}, "es_ext": {"gba": ".gba"},
             "muos_folders": {"gba": ["Nintendo Game Boy Advance", "Game Boy Advance", "GBA"]}},
    "gambatte": {"name": "Gambatte", "label": "PixelTether Link (Gambatte)", "stock": "gambatte_libretro.so",
                 "capability": "link-serial", "systems": ["gb", "gbc"],
                 "playlists": {"gb": "Nintendo - Game Boy.lpl", "gbc": "Nintendo - Game Boy Color.lpl"},
                 "es_ext": {"gb": ".gb", "gbc": ".gbc"},
                 "muos_folders": {"gb": ["Nintendo Game Boy", "Game Boy", "GB"],
                                  "gbc": ["Nintendo Game Boy Color", "Game Boy Color", "GBC"]}},
}


class ManifestError(ValueError):
    pass


def _need(cond, why):
    if not cond:
        raise ManifestError(why)


def _str(m, k, rx, why=None):
    v = m.get(k)
    _need(isinstance(v, str) and rx.match(v), why or "bad %s" % k)
    return v


def _file_entry(f, arch, kind):
    _need(isinstance(f, dict) and isinstance(f.get("sha256"), str) and SHA_RE.match(f["sha256"])
          and isinstance(f.get("size"), int) and not isinstance(f.get("size"), bool)
          and 0 < f["size"] <= MAX_FILE, "bad %s/%s entry (sha256 / size)" % (arch, kind))
    return {"sha256": f["sha256"], "size": f["size"]}


def _files(files, so, info):
    _need(isinstance(files, dict) and 0 < len(files) <= 8, "bad files")
    out = {}
    for arch, d in files.items():
        _need(isinstance(arch, str) and ARCH_RE.match(arch) and isinstance(d, dict), "bad arch")
        e = {}
        for kind in ("so", "info"):
            e[kind] = _file_entry(d.get(kind), arch, kind)
        if "stock" in d:
            e["stock"] = _file_entry(d["stock"], arch, "stock")
        out[arch] = e
    return out


def validate_core(m, raw_len=0):
    """A core-release manifest -> normalized dict; ManifestError on anything off. Unknown systems are dropped."""
    _need(raw_len <= MAX_MANIFEST, "manifest too large")
    _need(isinstance(m, dict) and m.get("schema") == SCHEMA and m.get("kind") == "core", "not a core manifest")
    cid = _str(m, "core", ID_RE, "bad core id")
    out = {"schema": SCHEMA, "kind": "core", "core": cid,
           "version": _str(m, "version", VER_RE), "min_app": _str(m, "min_app", VER_RE),
           "asset": _str(m, "asset", ASSET_RE)}
    cap = m.get("capability")
    _need(isinstance(cap, str) and ID_RE.match(cap), "bad capability")
    out["capability"] = cap
    so, info = "%s_pixeltether_libretro.so" % cid, "%s_pixeltether_libretro.info" % cid
    _need(m.get("so", so) == so and m.get("info", info) == info,
          "file names must be %s / %s (no paths, no other names)" % (so, info))
    out["so"], out["info"] = so, info
    stock_so = "%s_pixeltether_stock.so" % cid
    if m.get("stock_so") is not None:
        _need(isinstance(m["stock_so"], str) and m["stock_so"] == stock_so,
              "stock_so must be %s (no paths, no other names)" % stock_so)
        out["stock_so"] = stock_so
    else:
        out["stock_so"] = None
    out["name"] = _str(m, "name", NAME_TEXT_RE) if "name" in m else cid
    out["label"] = _str(m, "label", NAME_TEXT_RE) if "label" in m else "PixelTether Link (%s)" % out["name"]
    # what the frontend's list shows; the label stays as it is: muOS's choices by folder are kept by it
    out["title"] = _str(m, "title", NAME_TEXT_RE) if "title" in m else out["label"]
    if m.get("stock") is not None:
        _need(isinstance(m["stock"], str) and re.match(r"^[a-z0-9][a-z0-9_-]{0,47}_libretro\.so$", m["stock"])
              and "pixeltether" not in m["stock"], "bad stock")
        out["stock"] = m["stock"]
    else:
        out["stock"] = None
    out["requires"] = _str(m, "requires", ID_RE) if m.get("requires") is not None else None
    out["instead_of"] = _str(m, "instead_of", ID_RE) if m.get("instead_of") is not None else None
    _need(out["instead_of"] != cid, "bad instead_of")
    sysl = m.get("systems")
    _need(isinstance(sysl, list) and 0 < len(sysl) <= MAX_LIST and all(isinstance(s, str) for s in sysl), "bad systems")
    out["systems"] = [s for s in sysl if s in KNOWN_SYSTEMS]            # unknown system -> ignored
    out["ignored_systems"] = [s[:24] for s in sysl if s not in KNOWN_SYSTEMS]
    for key, rx, many in (("playlists", LPL_RE, False), ("es_ext", EXT_RE, False), ("muos_folders", FOLDER_RE, True)):
        d = m.get(key) or {}
        _need(isinstance(d, dict) and len(d) <= MAX_LIST, "bad %s" % key)
        o = {}
        for s, v in d.items():
            if s not in out["systems"]:
                continue
            if many:
                _need(isinstance(v, list) and 0 < len(v) <= MAX_LIST and all(isinstance(x, str) and rx.match(x) for x in v),
                      "bad %s" % key)
            else:
                _need(isinstance(v, str) and rx.match(v), "bad %s" % key)
            o[s] = v
        out[key] = o
    out["files"] = _files(m.get("files"), so, info)
    return out


def supported(man):
    """(True, None) or (False, reason key) for a validated core manifest on this app."""
    if man["capability"] not in CAPABILITIES or man.get("requires") not in (None,) + REQUIREMENTS:
        return False, "msg.core_needs_newer_app"
    return True, None


def spec_of(man):
    """The cores.CORES entry of a catalog core."""
    return {"file": man["so"], "info": man["info"], "systems": list(man["systems"]),
            "short": "%s_pixeltether" % man["core"], "stock": man.get("stock"),
            "stock_so": man.get("stock_so"),
            "files": {a: {k: dict(f) for k, f in v.items()} for a, v in (man.get("files") or {}).items()},
            "label": man["label"], "title": man.get("title") or man["label"], "name": man["name"], "capability": man["capability"],
            "requires": man.get("requires"), "version": man["version"], "builtin": False}


def parse_retired(lst):
    """updates.json's "retired": [{"id": ..., "replaced_by": [ids]}] -> {id: (ids)}. Only PixelTether's own ids (the
    files are always <id>_pixeltether_*), never the cores the app ships; a bad entry is skipped."""
    out = {}
    for e in (lst if isinstance(lst, list) else [])[:32]:
        cid, by = (e.get("id"), e.get("replaced_by")) if isinstance(e, dict) else (None, None)
        if not (isinstance(cid, str) and ID_RE.match(cid) and cid not in BUILTIN_IDS and isinstance(by, list)):
            continue
        by = tuple(x for x in by[:8] if isinstance(x, str) and ID_RE.match(x) and x != cid)
        if by:
            out[cid] = by
    return {c: by for c, by in out.items() if not any(x in out for x in by)}      # a successor is not retired itself


def retired(app_dir):
    """What this app knows to be retired: its own list and the one of the last update check."""
    out = dict(RETIRED)
    try:
        with open(os.path.join(app_dir, "cores", RETIRED_FILE), "r") as f:
            out.update(parse_retired(json.load(f)))
    except (OSError, ValueError):
        pass
    return out


def save_retired(app_dir, lst):
    """Keep the list of an update check for the next install (also without internet). Never fails."""
    got = parse_retired(lst)
    p = os.path.join(app_dir, "cores", RETIRED_FILE)
    raw = json.dumps([{"id": c, "replaced_by": list(by)} for c, by in sorted(got.items())], indent=1) + "\n"
    try:
        if got and os.path.isdir(os.path.dirname(p)):
            old = None
            if os.path.isfile(p):
                with open(p, "r") as f:
                    old = f.read()
            if old != raw:
                with open(p + ".pt-new", "w") as f:
                    f.write(raw)
                os.replace(p + ".pt-new", p)
    except (OSError, ValueError):
        pass
    return got


def retired_spec(cid):
    """The cores.CORES entry of a retired core this app has no files of any more: enough to take it out."""
    return {"file": "%s_pixeltether_libretro.so" % cid, "info": "%s_pixeltether_libretro.info" % cid, "systems": [],
            "short": "%s_pixeltether" % cid, "stock": None, "stock_so": "%s_pixeltether_stock.so" % cid, "files": {},
            "label": "PixelTether Link (%s)" % cid, "name": cid.upper(), "capability": None, "version": None, "builtin": False}


def forget(app_dir, cid):
    """Take the files of a downloaded core out of the app. Returns their names."""
    if cid in BUILTIN_IDS or not ID_RE.match(cid):
        return []
    names = ["%s_pixeltether_%s" % (cid, x) for x in ("libretro.so", "libretro.info", "stock.so")]
    paths = [os.path.join(catalog_dir(app_dir), cid + ".json")]
    top = os.path.join(app_dir, "cores")
    for arch in _variants(app_dir, "."):
        if ARCH_RE.match(arch):
            paths += [os.path.join(top, arch, v, n) for v in _variants(app_dir, arch) for n in names]
    gone = []
    for p in paths:
        if os.path.isfile(p) or os.path.islink(p):
            os.unlink(p)
            gone.append(os.path.relpath(p, top))
    cm = os.path.join(top, "components.json")
    try:
        with open(cm, "r") as f:
            d = json.load(f)
        if d["cores"].pop(cid, None) is not None:
            with open(cm + ".pt-new", "w") as f:
                json.dump(d, f, indent=1, sort_keys=True)
            os.replace(cm + ".pt-new", cm)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return gone


def catalog_dir(app_dir):
    return os.path.join(app_dir, "cores", CATALOG_DIR)


def load(app_dir):
    """{id: validated manifest} of the downloaded cores whose files the app carries. Invalid entries are
    skipped. Built-in ids never come from the catalog."""
    out = {}
    d = catalog_dir(app_dir)
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json"):
            continue
        p = os.path.join(d, fn)
        try:
            if os.path.islink(p) or os.path.getsize(p) > MAX_MANIFEST:
                continue
            with open(p, "r") as f:
                man = validate_core(json.load(f))
        except (OSError, ValueError):
            continue
        if man["core"] in BUILTIN_IDS or fn != man["core"] + ".json" or not supported(man)[0]:
            continue
        has = any(os.path.isfile(os.path.join(app_dir, "cores", arch, v, man["so"]))
                  for arch in man["files"] for v in _variants(app_dir, arch))
        if has:
            out[man["core"]] = man
    return out


def _variants(app_dir, arch):
    try:
        return sorted(os.listdir(os.path.join(app_dir, "cores", arch)))
    except OSError:
        return []


def choice(man, driver):
    """Where a core stands among those of its system: the lowest that the console can use is the one."""
    if man["requires"] and not (driver and man["instead_of"]):
        return 3                                # no driver; or one that takes nobody's place (PS1 Vulkan)
    return 0 if man["requires"] else 1 if man["instead_of"] else 2


def merge_into(mod, app_dir):
    """Add the catalog cores to cores.py's tables (CORES, SYSTEM_CORE, PLAYLISTS, ES_EXT, MUOS_FOLDER_RE).
    A system already served by a core keeps it; choice() has the order, by whether the last look found a Vulkan driver
    (backend/vulkan.py). Returns the merged ids."""
    added = []
    cat = load(app_dir)
    driver = any(m["requires"] for m in cat.values()) and (vulkan.cached(app_dir) or {}).get("driver")
    for cid, man in sorted(cat.items(), key=lambda c: (choice(c[1], driver), c[0])):
        if cid in mod.CORES:
            continue
        mod.CORES[cid] = spec_of(man)
        for s in man["systems"]:
            if s in mod.SYSTEM_CORE:
                continue
            mod.SYSTEM_CORE[s] = cid
            if s in man["playlists"]:
                mod.PLAYLISTS[s] = man["playlists"][s]
            if s in man["es_ext"]:
                mod.ES_EXT[s] = man["es_ext"][s]
            folders = man["muos_folders"].get(s) or [s]
            mod.MUOS_FOLDER_RE[s] = "^(%s)$" % "|".join(re.escape(x) for x in folders)
        added.append(cid)
    return added


# ------------------------------------------------------------------ patch components (v0.11): Melee
# A "patch" release (<id>-vX.Y.Z, kind "patch") does not install a libretro core: it carries one replacement
# binary for a PortMaster port. Fields: schema 1, kind "patch", core (id: PATCH_IDS), name, version, min_app,
# asset (zip), upstream_tag (the PortMaster tag the patch was built from), orig_sha256 / orig_size (the official
# binary of that tag), binary (the file name inside the zip), files {name: {sha256, size}} (the replacement).
# Nothing in it is executed. core_updates() in updater.py never treats it as a core (kind != "core").
PATCH_IDS = ("melee",)
PATCH_BINARIES = {"melee": "melee.aarch64"}
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def validate_patch(m, raw_len=0):
    """A patch-release manifest -> normalized dict; ManifestError on anything off."""
    _need(raw_len <= MAX_MANIFEST, "manifest too large")
    _need(isinstance(m, dict) and m.get("schema") == SCHEMA and m.get("kind") == "patch", "not a patch manifest")
    cid = _str(m, "core", ID_RE, "bad patch id")
    _need(cid in PATCH_IDS, "unknown patch id")
    binary = PATCH_BINARIES[cid]
    out = {"schema": SCHEMA, "kind": "patch", "core": cid, "version": _str(m, "version", VER_RE),
           "min_app": _str(m, "min_app", VER_RE), "asset": _str(m, "asset", ASSET_RE),
           "upstream_tag": _str(m, "upstream_tag", TAG_RE, "bad upstream_tag"),
           "orig_sha256": _str(m, "orig_sha256", SHA_RE, "bad orig_sha256"),
           "name": _str(m, "name", NAME_TEXT_RE) if "name" in m else cid, "binary": binary}
    size = m.get("orig_size")
    _need(isinstance(size, int) and not isinstance(size, bool) and 0 < size <= MAX_FILE, "bad orig_size")
    out["orig_size"] = size
    _need(m.get("binary", binary) == binary, "binary must be %s" % binary)
    files = m.get("files")
    _need(isinstance(files, dict) and list(files) == [binary], "files must list only %s" % binary)
    out["files"] = {binary: _file_entry(files[binary], "patch", binary)}
    return out
