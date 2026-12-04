"""Link diagnostics: incremental, bounded-memory statistics. Never auto-started.

Runs inside linkd (a worker thread), started by `ptctl diag`; `diag status` reads progress,
`diag cancel` stops it. Memory does not grow with the packet count: no per-packet list, only
  * a log-bucket histogram (16 sub-buckets per octave, ~4 % relative error) for percentiles,
  * an ordered window of in-flight packets (bounded by the window / the loss timeout),
  * a bounded ring of recently completed / expired sequence numbers (dup / late detection).

Patterns (UDP echo on port 47771 against the peer's linkd, or TCP bulk to its sink):
  input60    60 packets/s, small (default 32 B)            -- controller-input like traffic
  cablelink  closed loop, window 1, unpaced, 24 B          -- lock-step serial-link like traffic
  bidir      pipelined echo, window 32, unpaced, 256 B     -- both directions loaded
  rom        TCP bulk transfers (default 4 MiB, <= 32 MiB) -- ROM sharing like traffic
  savestate  TCP bulk transfers (default 256 KiB, <= 1 MiB)
`--rate R` overrides the pace of a UDP pattern (packets/s, 0 = unpaced).
For rom/savestate `count` is the number of transfers; the "rtt"/percentile fields then hold
per-transfer completion times in ms (result["metric"] == "transfer_ms").

Statistics: min, p50, p95, p99, p999, max, mean, jitter (RFC 3550: J += (|D| - J) / 16 over
successive round-trip times), loss, duplicates, reordering (reply seq below the highest seen),
throughput (goodput), pps, CPU time of the worker thread, plus signal/freq/width from
`iw dev <if> link` when available.
"""
import collections
import json
import math
import os
import select
import socket
import threading
import time

import broker
import contract
import net_common as nc
from net_common import PTError

PATTERNS = ("input60", "cablelink", "bidir", "rom", "savestate")
UDP_PATTERNS = ("input60", "cablelink", "bidir")
MAGIC = b"PTD1"
BULK_MAGIC = b"PTB1"
MAX_COUNT = 1000000
MAX_SECONDS = 3600
MAX_UDP = 1400
MAX_ROM = 32 * 1024 * 1024
MAX_SAVESTATE = 1024 * 1024
DEFAULTS = {"input60": {"size": 32, "rate": 60, "window": 1},
            "cablelink": {"size": 24, "rate": 0, "window": 1},
            "bidir": {"size": 256, "rate": 0, "window": 32},
            "rom": {"size": 4 * 1024 * 1024}, "savestate": {"size": 256 * 1024}}
LOSS_TIMEOUT = {"input60": 1.0, "cablelink": 0.25, "bidir": 1.0}


# ================================================================== parameters
def parse_params(count=None, seconds=None, pattern="input60", size=None, rate=None):
    """Validate and normalise diag parameters. Raises PTError(msg.bad_args)."""
    if pattern not in PATTERNS:
        raise PTError("msg.bad_args", "pattern")
    if count is not None and seconds is not None:
        raise PTError("msg.bad_args", "use --count or --seconds, not both")
    if count is None and seconds is None:
        count = 400
    try:
        if count is not None:
            count = int(count)
            if not 1 <= count <= MAX_COUNT:
                raise ValueError
        if seconds is not None:
            seconds = float(seconds)
            if not 0.5 <= seconds <= MAX_SECONDS:
                raise ValueError
        d = DEFAULTS[pattern]
        size = int(size) if size is not None else d["size"]
        if pattern in UDP_PATTERNS:
            if not 8 <= size <= MAX_UDP:
                raise ValueError
            rate = d["rate"] if rate is None else int(rate)
            if not 0 <= rate <= 100000:
                raise ValueError
        else:
            if not 1 <= size <= (MAX_ROM if pattern == "rom" else MAX_SAVESTATE):
                raise ValueError
            rate = None
    except (TypeError, ValueError):
        raise PTError("msg.bad_args", "diag parameter out of range")
    return {"count": count, "seconds": seconds, "pattern": pattern, "size": size, "rate": rate}


# ================================================================== statistics
class Hist:
    """Log-bucket histogram of microsecond values (bounded: 640 counters)."""
    N = 640

    def __init__(self):
        self.c = [0] * self.N
        self.n = 0

    @staticmethod
    def index(v):
        if v < 32:
            return v
        bl = v.bit_length()
        i = (bl - 4) * 16 + ((v >> (bl - 5)) & 15)
        return i if i < Hist.N else Hist.N - 1

    @staticmethod
    def bounds(i):
        if i < 32:
            return i, i + 1
        bl, sub = i // 16 + 4, i % 16
        lo = (16 + sub) << (bl - 5)
        return lo, lo + (1 << (bl - 5))

    def add(self, us):
        self.c[self.index(us if us > 0 else 0)] += 1
        self.n += 1

    def percentile(self, q):
        """Value (microseconds) at quantile q in 0..1; bucket midpoint, None when empty."""
        if not self.n:
            return None
        target = max(1, math.ceil(q * self.n))
        acc = 0
        for i, k in enumerate(self.c):
            acc += k
            if acc >= target:
                lo, hi = self.bounds(i)
                return (lo + hi) / 2.0 if i >= 32 else float(lo)
        return None


class Stats:
    """Round-trip statistics, O(1) memory."""

    def __init__(self):
        self.h = Hist()
        self.n = 0
        self.sum = 0.0
        self.min = None
        self.max = None
        self.jitter = 0.0
        self.prev = None

    def add_s(self, rtt_s):
        us = rtt_s * 1e6
        self.n += 1
        self.sum += us
        if self.min is None or us < self.min:
            self.min = us
        if self.max is None or us > self.max:
            self.max = us
        if self.prev is not None:
            self.jitter += (abs(us - self.prev) - self.jitter) / 16.0     # RFC 3550 section 6.4.1
        self.prev = us
        self.h.add(int(us))

    def summary_ms(self):
        def pc(q):
            v = self.h.percentile(q)
            if v is None:
                return None
            v = min(max(v, self.min), self.max)       # a bucket midpoint never leaves the real range
            return round(v / 1000.0, 3)
        if not self.n:
            return {k: None for k in ("min_ms", "p50_ms", "p95_ms", "p99_ms", "p999_ms", "max_ms", "mean_ms", "jitter_ms")}
        return {"min_ms": round(self.min / 1000.0, 3), "p50_ms": pc(0.5), "p95_ms": pc(0.95), "p99_ms": pc(0.99),
                "p999_ms": pc(0.999), "max_ms": round(self.max / 1000.0, 3),
                "mean_ms": round(self.sum / self.n / 1000.0, 3), "jitter_ms": round(self.jitter / 1000.0, 3)}


class Ring:
    """Bounded set of recent integers (oldest evicted)."""

    def __init__(self, n=8192):
        self.n, self.q, self.s = n, collections.deque(), set()

    def add(self, v):
        if v in self.s:
            return
        self.q.append(v)
        self.s.add(v)
        if len(self.q) > self.n:
            self.s.discard(self.q.popleft())

    def __contains__(self, v):
        return v in self.s

    def discard(self, v):
        self.s.discard(v)


# ================================================================== runners
class Cancel(Exception):
    pass


def _pkt(seq, size):
    return MAGIC + (seq & 0xFFFFFFFF).to_bytes(4, "big") + bytes(size - 8)


class UdpRun:
    def __init__(self, local_ip, peer_ip, port, params, cancel, progress=None, iface=None, peer_bind=None):
        self.local_ip, self.peer_ip, self.port = local_ip, peer_ip, port
        self.p, self.cancel, self.progress, self.iface = params, cancel, progress, iface
        self.st = Stats()
        self.sent = self.recv = self.lost = self.dup = self.late = self.reorder = 0
        self.bytes_in = 0

    def run(self):
        p = self.p
        d = DEFAULTS[p["pattern"]]
        size, rate, window = p["size"], p["rate"], d["window"]
        timeout = LOSS_TIMEOUT[p["pattern"]]
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind((self.local_ip, 0))
            nc.bind_device(s, self.iface)
            s.setblocking(False)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            except OSError:
                pass
            return self._loop(s, size, rate, window, timeout)
        finally:
            s.close()

    def _loop(self, s, size, rate, window, timeout):
        p = self.p
        count, seconds = p["count"], p["seconds"]
        inflight = collections.OrderedDict()
        done, expired = Ring(), Ring()
        interval = (1.0 / rate) if rate else 0.0
        peer = (self.peer_ip, self.port)
        pc = time.perf_counter
        w0, c0 = pc(), time.thread_time()
        deadline = w0 + seconds if seconds else None
        next_send = w0
        max_seq = -1
        seq = 0
        last_prog = w0
        send_end = None
        payload_cache = {}
        while True:
            now = pc()
            if self.cancel.is_set():
                raise Cancel()
            while inflight:                                  # expire (oldest first)
                k, t = next(iter(inflight.items()))
                if now - t > timeout:
                    del inflight[k]
                    expired.add(k)
                    self.lost += 1
                else:
                    break
            sending = (count is None or self.sent < count) and (deadline is None or now < deadline)
            if not sending and send_end is None:
                send_end = now
            if not sending and not inflight:
                break
            if sending:
                if interval:
                    if now >= next_send:
                        self._send(s, peer, seq, size, inflight, now, payload_cache)
                        seq += 1
                        next_send += interval
                        if now - next_send > interval * 8:    # fell behind: do not burst to catch up
                            next_send = now + interval
                else:
                    while len(inflight) < window and (count is None or self.sent < count):
                        self._send(s, peer, seq, size, inflight, now, payload_cache)
                        seq += 1
            # wait for replies
            if interval and sending:
                wait = max(0.0, min(next_send - pc(), 0.05))
            elif inflight:
                wait = 0.05 if timeout > 0.05 else timeout / 2
            else:
                wait = 0.0
            if wait > 0 or inflight:
                try:
                    ready = select.select([s], [], [], wait)[0]
                except (OSError, ValueError):
                    ready = []
                for _ in range(256 if ready else 0):
                    try:
                        data, addr = s.recvfrom(2048)
                    except OSError:                      # BlockingIOError: drained
                        break
                    if len(data) < 8 or data[:4] != MAGIC or addr[0] != self.peer_ip:
                        continue
                    rs = int.from_bytes(data[4:8], "big")
                    t = inflight.pop(rs, None)
                    if t is not None:
                        self.st.add_s(pc() - t)
                        self.recv += 1
                        self.bytes_in += len(data)
                        if rs < max_seq:
                            self.reorder += 1
                        else:
                            max_seq = rs
                        done.add(rs)
                    elif rs in done:
                        self.dup += 1
                    elif rs in expired:
                        self.late += 1
                        self.lost -= 1
                        expired.discard(rs)
                        done.add(rs)
            if self.progress and now - last_prog >= 0.5:
                last_prog = now
                self.progress(self.snapshot(pc() - w0))
        wall = max(1e-9, (send_end or pc()) - w0)
        total_wall = max(1e-9, pc() - w0)
        cpu = time.thread_time() - c0
        return self.final(total_wall, cpu, wall)

    def _send(self, s, peer, seq, size, inflight, now, cache):
        pkt = cache.get(size)
        if pkt is None:
            pkt = cache[size] = bytes(size - 8)
        data = MAGIC + (seq & 0xFFFFFFFF).to_bytes(4, "big") + pkt
        inflight[seq & 0xFFFFFFFF] = now
        self.sent += 1
        try:
            s.sendto(data, peer)
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            inflight.pop(seq & 0xFFFFFFFF, None)
            self.lost += 1

    def snapshot(self, elapsed):
        p = self.p
        pct = None
        if p["count"]:
            pct = round(100.0 * self.sent / p["count"], 1)
        elif p["seconds"]:
            pct = round(min(100.0, 100.0 * elapsed / p["seconds"]), 1)
        return {"sent": self.sent, "received": self.recv, "lost": max(0, self.lost), "elapsed_s": round(elapsed, 2),
                "percent": pct}

    def final(self, wall, cpu, send_wall):
        lost = max(0, self.lost)
        out = {"pattern": self.p["pattern"], "size": self.p["size"], "count": self.sent, "sent": self.sent,
               "received": self.recv, "lost": lost,
               "loss_pct": round(100.0 * lost / self.sent, 3) if self.sent else 0.0,
               "dup": self.dup, "late": self.late, "reorder": self.reorder, "duration_s": round(wall, 3),
               "throughput_kbps": round(self.bytes_in * 8 / 1000.0 / wall, 1),
               "pps": round(self.recv / wall, 1), "cpu_pct": round(100.0 * cpu / wall, 1),
               "cpu_s": round(cpu, 3), "metric": "rtt_ms"}
        out.update(self.st.summary_ms())
        out["rtt_ms"] = out["p50_ms"]
        return out


class BulkRun:
    """TCP bulk transfers to the peer's diag sink."""

    def __init__(self, local_ip, peer_ip, port, params, cancel, progress=None, iface=None):
        self.local_ip, self.peer_ip, self.port = local_ip, peer_ip, port
        self.p, self.cancel, self.progress, self.iface = params, cancel, progress, iface
        self.st = Stats()
        self.sent = self.ok = self.failed = 0
        self.bytes = 0

    def run(self):
        p = self.p
        size = p["size"]
        count, seconds = p["count"], p["seconds"]
        pc = time.perf_counter
        w0, c0 = pc(), time.thread_time()
        deadline = w0 + seconds if seconds else None
        chunk = bytes(65536)
        busy = 0.0
        while (count is None or self.sent < count) and (deadline is None or pc() < deadline):
            if self.cancel.is_set():
                raise Cancel()
            self.sent += 1
            t0 = pc()
            try:
                self._one(size, chunk)
                dt = pc() - t0
                busy += dt
                self.st.add_s(dt)
                self.ok += 1
                self.bytes += size
            except (OSError, ValueError):
                self.failed += 1
            if self.progress:
                self.progress({"sent": self.sent, "received": self.ok, "lost": self.failed,
                               "elapsed_s": round(pc() - w0, 2),
                               "percent": round(100.0 * self.sent / count, 1) if count else None})
        wall = max(1e-9, pc() - w0)
        cpu = time.thread_time() - c0
        out = {"pattern": p["pattern"], "size": size, "count": self.sent, "sent": self.sent, "received": self.ok,
               "lost": self.failed, "loss_pct": round(100.0 * self.failed / self.sent, 3) if self.sent else 0.0,
               "dup": 0, "late": 0, "reorder": 0, "duration_s": round(wall, 3),
               "throughput_kbps": round(self.bytes * 8 / 1000.0 / max(busy, 1e-9), 1) if busy else 0.0,
               "pps": 0.0, "cpu_pct": round(100.0 * cpu / wall, 1), "cpu_s": round(cpu, 3),
               "metric": "transfer_ms"}
        out.update(self.st.summary_ms())
        out["rtt_ms"] = out["p50_ms"]
        return out

    def _one(self, size, chunk):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.settimeout(10.0)
            s.bind((self.local_ip, 0))
            nc.bind_device(s, self.iface)
            s.connect((self.peer_ip, self.port))
            s.sendall(BULK_MAGIC + size.to_bytes(4, "big"))
            left = size
            while left > 0:
                if self.cancel.is_set():
                    raise Cancel()
                n = min(left, len(chunk))
                s.sendall(chunk[:n] if n < len(chunk) else chunk)
                left -= n
            ack = b""
            while len(ack) < 6:
                b = s.recv(6 - len(ack))
                if not b:
                    raise OSError("sink closed")
                ack += b
            if ack[:2] != b"OK" or int.from_bytes(ack[2:], "big") != size:
                raise ValueError("bad ack")
        finally:
            s.close()


class Sink:
    """TCP discard sink for the bulk patterns. Accepts ONLY the session peer, one connection at a
    time, at most MAX_ROM bytes, reads and throws data away (nothing is stored or parsed)."""

    def __init__(self, local_ip, peer_ip, port=None, iface=None):
        self.peer_ip = peer_ip
        self.stop_flag = threading.Event()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((local_ip, port if port is not None else contract.port("DIAG")))
        nc.bind_device(s, iface)
        s.listen(2)
        s.settimeout(0.5)
        self.sock = s
        self.t = threading.Thread(target=self._loop, name="pt-diag-sink", daemon=True)
        self.t.start()

    def _loop(self):
        while not self.stop_flag.is_set():
            try:
                c, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                if addr[0] != self.peer_ip:
                    continue
                self._serve(c)
            except (OSError, ValueError):
                pass
            finally:
                c.close()

    def _serve(self, c):
        c.settimeout(10.0)
        hdr = b""
        while len(hdr) < 8:
            b = c.recv(8 - len(hdr))
            if not b:
                return
            hdr += b
        if hdr[:4] != BULK_MAGIC:
            return
        size = int.from_bytes(hdr[4:], "big")
        if not 1 <= size <= MAX_ROM:
            return
        left = size
        while left > 0:
            if self.stop_flag.is_set():
                return
            b = c.recv(min(65536, left))
            if not b:
                return
            left -= len(b)
        c.sendall(b"OK" + size.to_bytes(4, "big"))

    def close(self):
        self.stop_flag.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self.t.join(2)


# ================================================================== manager (inside linkd)
def ui_result(r):
    """Result block the UI codes against: ms latencies, % loss, Mbit/s throughput, cpu % of one core."""
    return {"min": r["min_ms"], "p50": r["p50_ms"], "p95": r["p95_ms"], "p99": r["p99_ms"],
            "p999": r["p999_ms"], "max": r["max_ms"], "jitter": r["jitter_ms"], "loss_pct": r["loss_pct"],
            "dup": r["dup"], "reorder": r["reorder"], "throughput": round(r["throughput_kbps"] / 1000.0, 3),
            "cpu": r["cpu_pct"], "signal_dbm": r.get("signal_dbm"), "freq_mhz": r.get("freq_mhz"),
            "width_mhz": r.get("width_mhz")}


def diag_file():
    return nc.spath("diag.json")


class Manager:
    """One diagnostic at a time; progress/result persisted to diag.json for `diag status`."""

    def __init__(self, local_ip, peer_ip, iface=None, port=None):
        self.local_ip, self.peer_ip, self.iface = local_ip, peer_ip, iface
        self.port = port if port is not None else contract.peer_port("DIAG")
        self.thread = None
        self.cancel = threading.Event()
        self.state = {"state": "none"}
        self.lock = threading.Lock()

    def _publish(self, **kw):
        with self.lock:
            self.state.update(kw)
            snap = dict(self.state)
        try:
            nc.ensure_state_dir()
            nc.write_json_atomic(diag_file(), snap)
        except OSError:
            pass

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, params):
        if self.running:
            raise PTError("msg.diag_busy", "a diagnostic is already running")
        self.cancel.clear()
        self.state = {"state": "running", "pattern": params["pattern"], "started": time.time(),
                      "sent": 0, "total": params["count"], "total_s": params["seconds"], "elapsed_s": 0.0,
                      "params": params}
        self._publish()
        self.thread = threading.Thread(target=self._work, args=(params,), name="pt-diag", daemon=True)
        self.thread.start()

    def _work(self, params):
        link0 = broker.link_info(self.iface) if self.iface else {}
        try:
            cls = UdpRun if params["pattern"] in UDP_PATTERNS else BulkRun
            run = cls(self.local_ip, self.peer_ip, self.port, params, self.cancel,
                      lambda snap: self._publish(sent=snap["sent"], elapsed_s=snap["elapsed_s"],
                                                 percent=snap.get("percent")), self.iface)
            try:
                res = run.run()
            except Cancel:
                self._publish(state="cancelled", error="msg.diag_cancelled")
                return
            link1 = broker.link_info(self.iface) if self.iface else {}
            for k in ("signal_dbm", "freq_mhz", "width_mhz"):
                res[k] = link1.get(k) if link1.get(k) is not None else link0.get(k)
            self._publish(state="done", result=ui_result(res), detail=res, sent=res["sent"],
                          elapsed_s=res["duration_s"], percent=100.0, finished=time.time())
        except Exception as e:           # never let a diagnostic take the session down
            self._publish(state="error", error="msg.internal", detail="%s: %s" % (type(e).__name__, e))

    def status(self):
        with self.lock:
            return dict(self.state)

    def stop(self):
        self.cancel.set()
        if self.thread:
            self.thread.join(3)


def read_status():
    return nc.read_json(diag_file(), {"state": "none"}) or {"state": "none"}
