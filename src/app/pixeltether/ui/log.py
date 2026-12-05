"""Diagnostics logging for the UI (stdlib `logging`, never raises).

Goes to stderr (the launchers tee it into $GAMEDIR/log.txt) and to a rotating file
pixeltether.log (512 KB x 2) in PIXELTETHER_LOG_DIR, else the app dir when writable, else
/tmp/pixeltether. INFO by default, DEBUG when PIXELTETHER_DEBUG=1.

Secrets (hotspot passphrases, PSKs, passwords, session keys, tokens, pair codes) are always
redacted: use redact() / redact_args() for anything that may carry user data.
"""
import logging
import logging.handlers
import os
import platform
import re
import sys
import threading

from . import paths

ROOT = "pixeltether"
FILE_NAME = "pixeltether.log"
MAX_BYTES = 512 * 1024
BACKUPS = 1                      # pixeltether.log + pixeltether.log.1 = 2 files
FORMAT = "%(asctime)s %(levelname)-5s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
REDACTED = "<redacted>"

_SENS = r"(?:pass(?:phrase|word|wd)?|psk|pwd|secret|token|key|code|pin|credential)"
# key=value / key: value / "key": "value" (the key may carry a prefix/suffix: session_key, --psk)
_KV = re.compile(r"""(?ix)
    (?P<k>[\w.-]*""" + _SENS + r"""[\w.-]*)
    (?P<sep>["']?\s*[=:]\s*)
    (?P<v>"[^"]*"|'[^']*'|[^\s,;}&]+)""")
# command-line form "--psk value"
_FLAG = re.compile(r"(?i)(?P<k>--?[\w-]*" + _SENS + r"[\w-]*)(?P<sep>\s+)(?P<v>\S+)")
_FLAG_NAME = re.compile(r"(?i)^--?[\w-]*" + _SENS + r"[\w-]*$")


def redact(text):
    """Hide the value of anything that looks like a passphrase/psk/password/key/token/code."""
    if text is None:
        return ""
    s = text if isinstance(text, str) else str(text)

    def kv(m):
        v = m.group("v")
        q = v[0] if v[:1] in "\"'" and len(v) > 1 else ""
        return m.group("k") + m.group("sep") + q + REDACTED + q
    s = _KV.sub(kv, s)
    return _FLAG.sub(lambda m: m.group("k") + m.group("sep") + REDACTED, s)


def redact_args(args):
    """Redact a command line (list of args). `--pass X`, `--psk=X` and values of such flags."""
    out, hide = [], False
    for a in args:
        a = a if isinstance(a, str) else str(a)
        if hide:
            out.append(REDACTED)
            hide = False
        elif _FLAG_NAME.match(a):
            out.append(a)
            hide = True                      # value is the next arg
        elif a.startswith("-") and "=" in a:
            out.append(redact(a))
        else:
            out.append(a)
    return out


def clip(text, n=300):
    """Redacted, single-line, truncated text for log messages."""
    s = " ".join(redact(text).split())
    return s if len(s) <= n else s[:n] + "...(+%d)" % (len(s) - n)


# -- setup ------------------------------------------------------------------------------
logging.getLogger(ROOT).addHandler(logging.NullHandler())      # silent until setup()
_state = {"path": None, "file": None, "hooks": False}
_lock = threading.Lock()


def get(name=None):
    return logging.getLogger(ROOT + ("." + name if name else ""))


def _writable_dir(d):
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".pt_write_test.%d" % os.getpid())
        with open(probe, "w") as f:
            f.write("x")
        os.unlink(probe)
        return True
    except (OSError, ValueError, TypeError):
        return False


def log_dir():
    """First writable of PIXELTETHER_LOG_DIR, the app dir, /tmp/pixeltether (None: no file log)."""
    cands = []
    env = os.environ.get("PIXELTETHER_LOG_DIR")
    if env:
        cands.append(env)
    cands += [paths.APP_DIR, "/tmp/pixeltether"]
    for d in cands:
        if _writable_dir(d):
            return d
    return None


def debug_enabled():
    return os.environ.get("PIXELTETHER_DEBUG", "") not in ("", "0")


def setup(force=False):
    """Configure the 'pixeltether' logger once. Returns it. Never raises."""
    logger = logging.getLogger(ROOT)
    with _lock:
        if getattr(logger, "_pt_ready", False) and not force:
            return logger
        try:
            for h in list(logger.handlers):
                logger.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
            logger.setLevel(logging.DEBUG if debug_enabled() else logging.INFO)
            logger.propagate = False
            fmt = logging.Formatter(FORMAT, DATE_FORMAT)
            sh = logging.StreamHandler(sys.stderr)
            sh.setFormatter(fmt)
            logger.addHandler(sh)
            _state["path"] = None
            d = log_dir()
            if d:
                try:
                    fh = logging.handlers.RotatingFileHandler(
                        os.path.join(d, FILE_NAME), maxBytes=MAX_BYTES, backupCount=BACKUPS,
                        encoding="utf-8", delay=True)
                    fh.setFormatter(fmt)
                    logger.addHandler(fh)
                    _state["path"] = os.path.join(d, FILE_NAME)
                except (OSError, ValueError):
                    pass
            logger.raiseExceptions = False
            logging.raiseExceptions = False          # a broken stream/file must never crash the app
            logger._pt_ready = True
        except Exception:                            # pragma: no cover - last resort
            pass
    return logger


def log_path():
    return _state["path"]


# -- uncaught exceptions ----------------------------------------------------------------
def install_excepthooks():
    """sys.excepthook + threading.excepthook (Python 3.8+) write the traceback to the log."""
    log = get("crash")
    prev = sys.excepthook

    def hook(etype, value, tb):
        try:
            log.critical("uncaught exception", exc_info=(etype, value, tb))
        except Exception:
            pass
        prev(etype, value, tb)
    sys.excepthook = hook
    if hasattr(threading, "excepthook"):
        def thook(args):
            try:
                log.critical("uncaught exception in thread %s",
                             getattr(args.thread, "name", "?"),
                             exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
            except Exception:
                pass
        threading.excepthook = thook
    _state["hooks"] = True


# -- startup report ---------------------------------------------------------------------
def _app_version():
    try:
        from backend import contract
        return getattr(contract, "APP_VERSION", "?")
    except Exception:
        pass
    try:                                              # parse it without importing the backend
        with open(os.path.join(paths.APP_DIR, "backend", "contract.py"), "r", encoding="utf-8") as f:
            m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)', f.read(), re.M)
        return m.group(1) if m else "?"
    except OSError:
        return "?"


def app_version():
    return _app_version()


def _user():
    try:
        euid = os.geteuid()
    except AttributeError:
        euid = "n/a"
    try:
        import getpass
        who = getpass.getuser()
    except Exception:
        who = "?"
    return euid, who


def log_environment(log=None):
    log = log or get("startup")
    try:
        u = platform.uname()
        euid, who = _user()
        log.info("PixelTether %s | Python %s | %s %s %s | euid=%s user=%s",
                 _app_version(), platform.python_version(), u.system, u.release, u.machine, euid, who)
        log.info("platform: %s", " ".join(u))
        fw = os.environ.get("CFW_NAME") or os.environ.get("PIXELTETHER_FIRMWARE") or "unknown"
        log.info("firmware: %s | device: %s | app dir: %s | cwd: %s | log file: %s",
                 fw, os.environ.get("DEVICE_NAME") or os.environ.get("DEVICE_INFO") or "unknown",
                 paths.APP_DIR, os.getcwd(), log_path() or "(none, stderr only)")
        log.info("env: PT_ESUDO %s | SDL_GAMECONTROLLERCONFIG %s | SDL_GAMECONTROLLERCONFIG_FILE=%s",
                 "set" if "PT_ESUDO" in os.environ else "unset",
                 "set (%d chars)" % len(os.environ["SDL_GAMECONTROLLERCONFIG"])
                 if os.environ.get("SDL_GAMECONTROLLERCONFIG") else "unset",
                 os.environ.get("SDL_GAMECONTROLLERCONFIG_FILE") or "unset")
        for k in sorted(os.environ):
            if k.startswith("PIXELTETHER_") or k in ("SDL_VIDEODRIVER", "SDL_GAMECONTROLLER_USE_BUTTON_LABELS"):
                log.info("env: %s=%s", k, clip(os.environ[k], 200))
    except Exception as e:                            # pragma: no cover
        log.warning("environment report failed: %r", e)


def log_session(canvas=None, settings=None, pad=None, layout=None, lang=None, log=None):
    """Display, layout, controllers and the saved calibration."""
    log = log or get("startup")
    try:
        if lang is not None:
            log.info("language: %s", lang)
        if canvas is not None:
            ver = getattr(canvas, "sdl_version", None)
            log.info("SDL %s | screen %sx%s | window %s", ver or "?", canvas.w, canvas.h,
                     "yes" if getattr(canvas, "window", None) else "no (offscreen)")
        if layout is not None:
            log.info("layout: scale=%s cols=%s body_lines=%s header_two_line=%s", getattr(layout, "s", "?"),
                     getattr(layout, "cols", "?"), getattr(layout, "body_lines", "?"),
                     getattr(layout, "header_two_line", "?"))
        devices = getattr(canvas, "devices", None) or {}
        if not devices:
            log.info("controllers: none found (keyboard only)")
        for which, d in sorted(devices.items()):
            log.info("controller #%s: name=%r guid=%s type=%s as=%s mapping=%s dpad=%s stick=%s",
                     which, d.get("name"), d.get("guid"), d.get("type"),
                     "gamecontroller" if d.get("controller") else "raw-joystick",
                     d.get("mapping_source") or ("n/a" if not d.get("controller") else "sdl"),
                     "mapped" if d.get("dpad", True) else "raw-hat-fallback",
                     "mapped" if d.get("stick", True) else "raw-axis-fallback")
        if canvas is not None and getattr(canvas, "mapping_source", None):
            log.info("controller database: %s", canvas.mapping_source)
        if settings is not None:
            log.info("controls calibration: %s", clip(settings.controls if settings.controls is not None
                                                      else "none (first run)", 300))
        if pad is not None:
            log.info("pad: calibrated=%s guid=%s", pad.calibrated, pad.guid)
    except Exception as e:                            # pragma: no cover
        log.warning("session report failed: %r", e)
