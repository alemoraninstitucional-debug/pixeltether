"""PixelTether backend log: one plain-text file the user can read when something does not work.

Location: $PIXELTETHER_LOG_DIR/backend.log when that variable is set to a valid directory (absolute,
no newline / NUL; the UI sets it to the app's log folder and forwards it through elevation), else
<state dir>/broker.log. Rotation: ~512 KB, one previous file (backend.log.1).

What is logged (see the callers): firmware detection, how the privilege mode was decided, capabilities,
every command the broker runs (argv with secrets redacted, rc, duration, first ~300 characters of the
output, redacted), every journal add/undo, every PTError/BrokerError with key and detail, uncaught
exceptions with traceback. Secrets (passphrases, PSKs, keys, passwords) never reach the file:
redact_argv/redact_text mask them and add_secret() registers exact values to mask everywhere.

This module imports nothing from the rest of the backend (it is used by all of it). Logging never raises.
"""
import os
import re
import threading
import time
import traceback

MAX_BYTES = 512 * 1024
HEAD = 300
_lock = threading.Lock()
_secrets = set()
_guard = threading.local()

# keys whose NEXT token (argv) or value (text) is a secret
_KEYS = ("psk", "passphrase", "password", "pass", "key", "secret", "session_key", "wpa_passphrase",
         "802-11-wireless-security.psk", "--passphrase", "--pass", "--password", "--key")
_TEXT_RE = re.compile(
    r"(?i)(\b(?:psk|passphrase|password|pass|secret|session_key|key|wpa_passphrase|"
    r"802-11-wireless-security\.psk)\b[\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;\"']+)")
_FLAG_RE = re.compile(r"(?i)(--(?:passphrase|pass|password|key)[ =])(\S+)")
_PSKQ_RE = re.compile(r"(?i)((?<![\w.-])psk\s+)(\"[^\"]*\"|\S+)")


def valid_dir(value):
    """A log directory the UI may hand us: absolute, no control characters, sane length."""
    return (isinstance(value, str) and value.startswith("/") and 1 < len(value) <= 300
            and not any(ord(c) < 32 or ord(c) == 127 for c in value) and ".." not in value.split("/"))


def log_path():
    d = os.environ.get("PIXELTETHER_LOG_DIR")
    if d is not None and valid_dir(d):
        return os.path.join(d, "backend.log")
    return os.path.join(os.environ.get("PT_STATE_DIR") or "/tmp/pixeltether", "broker.log")


def add_secret(value):
    if isinstance(value, str) and len(value) >= 6:
        _secrets.add(value)


def redact_text(s):
    s = "" if s is None else str(s)
    for v in sorted(_secrets, key=len, reverse=True):
        s = s.replace(v, "***")
    s = _FLAG_RE.sub(lambda m: m[1] + "***", s)
    s = _PSKQ_RE.sub(lambda m: m[1] + "***", s)
    return _TEXT_RE.sub(lambda m: m[1] + "***", s)


def redact_argv(argv):
    """argv (list) -> one redacted string. Positional secrets: connmanctl tether wifi on SSID PSK,
    iwctl ap IF start SSID PSK, nmcli ... psk <value>, iwctl --passphrase <value>."""
    a = [str(x) for x in argv]
    out = list(a)
    low = [os.path.basename(a[0]).lower() if a else ""]
    for i, t in enumerate(a):
        if t.lower() in _KEYS and i + 1 < len(a):
            out[i + 1] = "***"
    joined = " ".join(a)
    if re.search(r"\btether\s+wifi\s+on\b", joined) and len(a) >= 2:
        out[-1] = "***"
    if re.search(r"\bap\s+\S+\s+start\b", joined) and len(a) >= 2:
        out[-1] = "***"
    return redact_text(" ".join(out))


def _rotate(path):
    try:
        if os.path.getsize(path) > MAX_BYTES:
            os.replace(path, path + ".1")
    except OSError:
        pass


def _own(path, directory):
    """When running as root (elevated), give files to the owner of the log directory so the
    unprivileged UI process can read, append to and rotate them."""
    try:
        if os.geteuid() == 0:
            st = os.stat(directory)
            if st.st_uid:
                os.chown(path, st.st_uid, st.st_gid)
        os.chmod(path, 0o644)
    except OSError:
        pass


def log(msg):
    """Append one line. Never raises."""
    if getattr(_guard, "busy", False):
        return
    _guard.busy = True
    try:
        path = log_path()
        d = os.path.dirname(path)
        line = "%s [%d] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(),
                                 redact_text(msg).replace("\n", " | ").replace("\r", "")[:2000])
        with _lock:
            os.makedirs(d, mode=0o755, exist_ok=True)
            _rotate(path)
            new = not os.path.exists(path)
            with open(path, "a", encoding="utf-8", errors="replace") as f:
                f.write(line)
            if new:
                _own(path, d)
    except Exception:
        pass
    finally:
        _guard.busy = False


_changed = {}


def log_changed(key, msg):
    """Log `msg` only when it differs from the last line logged under `key` in this process (one linkd
    process = one session): for lines a poll loop would otherwise repeat every second. True when logged."""
    if _changed.get(key) == msg:
        return False
    _changed[key] = msg
    log(msg)
    return True


def log_exec(argv, rc, seconds, out):
    head = redact_text(out or "").replace("\n", " | ").replace("\r", "")[:HEAD]
    log("exec %s rc=%s %dms%s" % (redact_argv(argv), rc, int(seconds * 1000), (" out=" + head) if head else ""))


def log_exc(where):
    """Uncaught exception with traceback (redacted)."""
    log("EXCEPTION in %s: %s" % (where, traceback.format_exc().strip()))
