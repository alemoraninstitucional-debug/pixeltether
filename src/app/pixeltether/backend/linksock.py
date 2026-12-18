"""link.sock: link information for the cores (gpSP / Gambatte), served by linkd.

Why: on dArkOS the app (and linkd) run as root through sudo while RetroArch runs as the player
(ark). A file in /tmp/pixeltether can be owned by only one of them, and session.json must stay
0600, so a core running as another uid may be unable to read it. linkd therefore also answers on
a Unix socket next to status.json (<dir of status.json>/link.sock, mode 0666: the access control is
SO_PEERCRED, not the file mode) and, for the default state directory, on the abstract name
"\\0pixeltether-link" (works even when /tmp/pixeltether is not reachable from the core's mount
namespace). The files stay as the fallback.

Protocol: the client connects, sends one line ("GET\\n"), reads ONE JSON object and EOF.
  {"service": "linkd", "state", "reason": "linked" | "not_linked" | "link_lost", "message",
   "role", "transport", "usb_via", "usb_stack", "local_ip", "peer_ip", "qos", "rom_share",
   "session_id", "session_key"}            <- session_* only while state == "connected"
A peer whose uid is not root, linkd's own uid or the player's uid gets {"error": "forbidden"}.

The listener is one thread blocked in select() (no timeout, ~0 % CPU idle); a pipe wakes it to stop.
Nothing from the network reaches it.
"""
import errno
import json
import os
import select
import socket
import stat
import struct
import threading

import net_common as nc
import ptlog

ABSTRACT = "\0pixeltether-link"
SOCK_NAME = "link.sock"
DEFAULT_DIR = "/tmp/pixeltether"


def sock_path():
    """link.sock lives next to status.json (the cores derive it from PIXELTETHER_STATUS the same way)."""
    return os.path.join(os.path.dirname(nc.status_path()), SOCK_NAME)


def use_abstract():
    """The abstract name is global (per network namespace): only the real state directory claims it
    (tests with their own PIXELTETHER_STATUS / PT_STATE_DIR never do, unless PT_LINK_ABSTRACT=1)."""
    if os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_LINK_ABSTRACT") in ("0", "1"):
        return os.environ["PT_LINK_ABSTRACT"] == "1"
    return os.path.dirname(nc.status_path()) == DEFAULT_DIR


def peer_cred(conn):
    """(pid, uid, gid) of the connected peer (SO_PEERCRED)."""
    raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", raw)


def allowed_uids():
    """root, our own uid and the player's uid(s) (nc.player_candidates: SUDO_UID, PT_PLAYER_UID,
    the owner of a running RetroArch / EmulationStation, the dArkOS user...)."""
    ok = {0, os.geteuid()}
    try:
        ok.update(nc.player_candidates())
    except Exception:
        ptlog.log_exc("link.sock player uids")
    return ok


class LinkInfoServer:
    def __init__(self, info, log=None, path=None, abstract=None):
        self.info = info                 # () -> dict (see the module docstring)
        self.want_path = path            # default: sock_path()
        self.want_abstract = abstract    # default: use_abstract()
        self.log = log or (lambda m: ptlog.log("link.sock: " + m))
        self.listeners = []
        self.path = None
        self.ino = None
        self.thread = None
        self.wake = None
        self.last_seen = {}              # uid -> last (state, reason) logged: one line per change
        self.served = 0

    # ------------------------------------------------------------ lifecycle
    def start(self):
        p = self.want_path or sock_path()
        try:
            st = os.lstat(p)
            if stat.S_ISSOCK(st.st_mode):
                os.unlink(p)                                # stale socket of an earlier daemon
            else:
                raise OSError(errno.EEXIST, "not a socket, left untouched")
        except FileNotFoundError:
            pass
        except OSError as e:
            self.log("%s: %s" % (p, e))
            p = None
        if p:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.bind(p)
                os.chmod(p, 0o666)                          # access control is SO_PEERCRED
                s.listen(8)
                self.path, self.ino = p, os.lstat(p).st_ino
                self.listeners.append(s)
            except OSError as e:
                s.close()
                self.log("cannot listen on %s: %s" % (p, e))
        if (use_abstract() if self.want_abstract is None else self.want_abstract):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.bind(ABSTRACT)
                s.listen(8)
                self.listeners.append(s)
            except OSError as e:
                s.close()
                self.log("cannot listen on the abstract name @pixeltether-link: %s" % e)
        if not self.listeners:
            return False
        self.wake = os.pipe()
        self.thread = threading.Thread(target=self._loop, name="link.sock", daemon=True)
        self.thread.start()
        self.log("serving link info on %s%s (allowed uids: %s)" % (
            self.path or "-", " and @pixeltether-link" if len(self.listeners) > (1 if self.path else 0) else "",
            ",".join(str(u) for u in sorted(allowed_uids()))))
        return True

    def stop(self):
        if self.wake:
            try:
                os.write(self.wake[1], b"x")
            except OSError:
                pass
        if self.thread:
            self.thread.join(2.0)
        for s in self.listeners:
            s.close()
        self.listeners = []
        if self.path:
            try:
                if os.lstat(self.path).st_ino == self.ino:  # ours, not a newer daemon's
                    os.unlink(self.path)
            except OSError:
                pass
            self.path = None
        if self.wake:
            for fd in self.wake:
                try:
                    os.close(fd)
                except OSError:
                    pass
            self.wake = None

    # ------------------------------------------------------------ serving
    def _loop(self):
        while True:
            try:
                r, _w, _x = select.select(self.listeners + [self.wake[0]], [], [])
            except (OSError, ValueError):
                return
            if self.wake[0] in r:
                return
            for s in r:
                try:
                    conn, _addr = s.accept()
                except OSError:
                    continue
                try:
                    self.serve(conn)
                except Exception:
                    ptlog.log_exc("link.sock serve")
                finally:
                    conn.close()

    def serve(self, conn):
        conn.settimeout(1.0)
        try:
            pid, uid, _gid = peer_cred(conn)
        except OSError:
            pid, uid = -1, -1
        try:
            conn.recv(64)                                   # "GET\n" (content not needed)
        except OSError:
            pass
        if uid not in allowed_uids():
            self.log("refused uid %d (pid %d): not root, not the player" % (uid, pid))
            reply = {"error": "forbidden", "uid": uid}
        else:
            reply = self.info()
            seen = (reply.get("state"), reply.get("reason"))
            if self.last_seen.get(uid) != seen:
                self.last_seen[uid] = seen
                self.log("uid %d (pid %d) asked: state %s, reason %s, %s" % (
                    uid, pid, seen[0], seen[1], "session included" if reply.get("session_key") else "no session"))
        self.served += 1
        try:
            conn.sendall((json.dumps(reply) + "\n").encode())
        except OSError:
            pass


def query(path=None, timeout=1.0):
    """Client (diagnostics / tests): the reply dict, or None."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path or sock_path())
        s.sendall(b"GET\n")
        buf = b""
        while True:
            b = s.recv(4096)
            if not b:
                break
            buf += b
        return json.loads(buf.decode() or "null")
    except (OSError, ValueError):
        return None
    finally:
        s.close()
