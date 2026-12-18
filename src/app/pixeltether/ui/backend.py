"""ptctl client: runs the backend CLI as a subprocess, never on the UI thread.

Backend.call() is blocking (used by the worker thread and by tests); Worker runs calls
in a background thread and hands results back to the UI thread through poll().
"""
import json
import os
import queue
import subprocess
import tempfile
import threading
import time

from . import log as ptlog
from . import paths

log = ptlog.get("backend")


class Result:
    def __init__(self, ok, data=None, error=None, detail=""):
        self.ok = ok
        self.data = data if isinstance(data, dict) else ({} if data is None else {"value": data})
        self.error = error      # message key when not ok
        self.detail = detail or ""

    def __repr__(self):
        return "Result(ok=%r, error=%r, data=%r)" % (self.ok, self.error, self.data)


def _parse_json(text):
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


class Backend:
    def __init__(self, argv=None, default_timeout=20.0):
        self.argv = argv
        self.default_timeout = default_timeout

    def command(self, args):
        base = self.argv if self.argv is not None else paths.ptctl_argv()
        return list(base) + [str(a) for a in args] + ["--json"]

    def call(self, args, timeout=None, stdin=None):
        """Run one backend command and log it (command, duration, ok/error, detail, stderr). stdin: text
        written to the command's standard input (secrets: never in argv, never logged)."""
        shown = " ".join(ptlog.redact_args([str(a) for a in args]))
        t0 = time.time()
        log.info("backend call: %s", shown)
        try:
            res = self._call(args, timeout, stdin)
        except Exception:
            log.exception("backend call crashed: %s", shown)
            raise
        ms = int((time.time() - t0) * 1000)
        if res.ok:
            log.info("backend ok: %s (%d ms) keys=%s", shown, ms, ",".join(sorted(res.data)[:12]))
        else:
            log.warning("backend FAILED: %s (%d ms) error=%s detail=%s", shown, ms, res.error,
                        ptlog.clip(res.detail))
        return res

    def _call(self, args, timeout=None, stdin=None):
        timeout = self.default_timeout if timeout is None else timeout
        argv = self.command(args)
        # Temp files instead of pipes: a daemon spawned by ptctl that inherits stdout
        # must not keep us waiting after ptctl itself has exited.
        out = tempfile.TemporaryFile()
        err = tempfile.TemporaryFile()
        try:
            try:
                p = subprocess.Popen(argv, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                                     stdout=out, stderr=err)
            except (OSError, ValueError) as e:
                log.error("cannot start backend %s: %s", ptlog.redact_args(argv[:2]), e)
                return Result(False, error="msg.backend_missing", detail=str(e))
            if stdin is not None:
                try:
                    p.stdin.write(stdin.encode("utf-8"))
                    p.stdin.close()
                except OSError:
                    pass
            try:
                code = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                log.error("backend TIMEOUT after %.0fs: %s", timeout,
                          " ".join(ptlog.redact_args([str(a) for a in args])))
                return Result(False, error="msg.timeout", detail=" ".join(ptlog.redact_args([str(a) for a in args])))
            out.seek(0)
            err.seek(0)
            sout = out.read().decode("utf-8", "replace")
            serr = err.read().decode("utf-8", "replace")
        finally:
            out.close()
            err.close()
        data = _parse_json(sout)
        if code != 0 or data is None:
            log.warning("backend exit=%s stdout=%s stderr=%s", code, ptlog.clip(sout[:400]),
                        ptlog.clip(serr[-600:], 500))
        elif serr.strip():
            log.debug("backend stderr: %s", ptlog.clip(serr[-600:], 500))
        if code != 0:
            if isinstance(data, dict) and data.get("error"):
                return Result(False, data, str(data["error"]), str(data.get("detail", "")))
            return Result(False, data, "msg.unknown_error", (serr or sout).strip()[-200:])
        if data is None:
            return Result(False, error="msg.bad_reply", detail=sout.strip()[:200])
        return Result(True, data)


class Job:
    def __init__(self, args, cb, timeout, stdin=None):
        self.stdin = stdin
        self.args = list(args)
        self.cb = cb
        self.timeout = timeout
        self.cancelled = False


class Worker:
    """Single background thread executing backend jobs in order."""

    def __init__(self, backend):
        self.backend = backend
        self._q = queue.Queue()
        self._done = queue.Queue()
        self._pending = 0
        self._lock = threading.Lock()
        self._t = threading.Thread(target=self._run, name="ptctl-worker", daemon=True)
        self._t.start()

    def submit(self, args, cb=None, timeout=None, stdin=None):
        job = Job(args, cb, timeout, stdin)
        with self._lock:
            self._pending += 1
        self._q.put(job)
        return job

    @property
    def busy(self):
        with self._lock:
            return self._pending > 0

    def _run(self):
        while True:
            job = self._q.get()
            if job is None:
                return
            try:
                res = (self.backend.call(job.args, job.timeout) if job.stdin is None
                       else self.backend.call(job.args, job.timeout, job.stdin))
            except Exception as e:  # never kill the worker
                log.exception("worker: backend job crashed: %s",
                              " ".join(ptlog.redact_args([str(a) for a in job.args])))
                res = Result(False, error="msg.unknown_error", detail=repr(e))
            self._done.put((job, res))

    def poll(self):
        """Run callbacks of finished jobs. Call from the UI thread."""
        n = 0
        while True:
            try:
                job, res = self._done.get_nowait()
            except queue.Empty:
                return n
            with self._lock:
                self._pending -= 1
            n += 1
            if job.cb and not job.cancelled:
                try:
                    job.cb(res)
                except Exception:
                    log.exception("callback of backend job %s failed",
                                  " ".join(ptlog.redact_args([str(a) for a in job.args])))
                    raise
            elif job.cancelled:
                log.debug("backend result dropped (job cancelled)")

    def wait_idle(self, timeout=10.0):
        """Test helper: poll until no job is pending."""
        end = time.time() + timeout
        while time.time() < end:
            self.poll()
            if not self.busy:
                return True
            time.sleep(0.01)
        return False

    def stop(self):
        self._q.put(None)


def read_status(path=None):
    """Read status.json (cheap, UI thread). Returns dict or None."""
    path = path or paths.status_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, TypeError):
        return False
