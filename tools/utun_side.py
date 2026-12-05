#!/usr/bin/env python3
"""Test tool: one side of a Device Link cable with a Unix SOCK_SEQPACKET socket standing in for the bulk
pipes (one message = one USB transfer). Run each side in its own network namespace.

  utun_side.py --sock PATH --listen|--connect --tap  [--seconds N]
      a REAL kernel TAP (usblink0, /dev/net/tun) bridged by net_mulink.Bridge -- the normal TAP Device
      Link path; once the peer's beacon came, assigns 169.254.N.x/24 like net_mulink.setup does.
  utun_side.py --sock PATH --listen|--connect --utun [--host] [--loss P] [--reorder P] [--seconds N]
      net_usbrelay.Relay in utun mode (no TUN): the programs use 127.77.0.1 / 127.77.0.2.

Loss / reorder are injected on the utun side in both directions (each record dropped with probability
P, or held back and sent after the next one with probability P).
Prints "READY local=<ip> peer=<ip> mac=<mac> peer_mac=<mac>" once paired and "STATS {...}" on exit.
"""
import argparse
import json
import os
import random
import signal
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "app", "pixeltether", "backend"))
import contract  # noqa: E402
import net_mulink as ml  # noqa: E402
import net_usbrelay as ur  # noqa: E402


def open_sock(path, listen):
    if listen:
        try:
            os.unlink(path)
        except OSError:
            pass
        ls = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        ls.bind(path)
        ls.listen(1)
        s, _ = ls.accept()
        ls.close()
        return s
    s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    end = time.monotonic() + 20
    while True:
        try:
            s.connect(path)
            return s
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


class Lossy:
    """Drop / reorder records in both directions."""

    def __init__(self, s, loss, reorder, seed):
        self.s, self.loss, self.reorder = s, loss, reorder
        self.rnd = random.Random(seed)
        self.held_in = []
        self.held_out = None
        self.wlock = threading.Lock()
        self.stats = {"dropped_in": 0, "dropped_out": 0, "reordered_in": 0, "reordered_out": 0}
        threading.Thread(target=self._flusher, daemon=True).start()

    def _flusher(self):
        """A held-back record goes out after 20 ms even when nothing follows it (reorder, not loss)."""
        while True:
            time.sleep(0.02)
            with self.wlock:
                if self.held_out is not None:
                    h, self.held_out = self.held_out, None
                    try:
                        self.s.sendall(h)
                    except OSError:
                        return

    def read(self):
        if self.held_in:
            return self.held_in.pop(0)
        while True:
            try:
                self.s.settimeout(0.2)
                d = self.s.recv(70000)
            except socket.timeout:
                return b""
            except OSError:
                return None
            if not d:
                return None
            r = self.rnd.random()
            if r < self.loss:
                self.stats["dropped_in"] += 1
                continue
            if r < self.loss + self.reorder:
                try:                                    # deliver the next record first, then this one
                    self.s.settimeout(0.05)
                    nxt = self.s.recv(70000)
                except (socket.timeout, OSError):
                    nxt = b""
                if nxt:
                    self.held_in.append(d)
                    self.stats["reordered_in"] += 1
                    return nxt
            return d

    def write(self, rec):
        with self.wlock:
            r = self.rnd.random()
            if r < self.loss:
                self.stats["dropped_out"] += 1
                return
            if r < self.loss + self.reorder and self.held_out is None:
                self.held_out = bytes(rec)
                self.stats["reordered_out"] += 1
                return
            self.s.sendall(rec)
            if self.held_out is not None:
                h, self.held_out = self.held_out, None
                self.s.sendall(h)


def run_tap(s, a, stop):
    tap = ml.open_tap(ml.IFACE)
    subprocess.check_call(["ip", "link", "set", ml.IFACE, "up"])

    def read():
        try:
            s.settimeout(0.2)
            d = s.recv(70000)
        except socket.timeout:
            return b""
        except OSError:
            return None
        return d or None

    br = ml.Bridge(read, s.sendall, tap.read, tap.write, tap.hwaddr).start()
    ready = False
    end = time.monotonic() + a.seconds
    while not stop["v"] and time.monotonic() < end and not br.dead:
        if not ready and br.peer_mac:
            local, peer = contract.usb_link_addresses(tap.hwaddr, br.peer_mac)
            subprocess.check_call(["ip", "addr", "add", local + "/24", "dev", ml.IFACE])
            print("READY local=%s peer=%s mac=%s peer_mac=%s" % (local, peer, tap.hwaddr, br.peer_mac), flush=True)
            ready = True
        time.sleep(0.05)
    br.stop()
    print("STATS " + json.dumps({"frames_in": br.frames_in, "frames_out": br.frames_out, "bad": br.bad,
                                 "relay_peer": br.relay_peer}), flush=True)
    tap.close()


def run_utun(s, a, stop):
    io = Lossy(s, a.loss, a.reorder, a.seed)
    relay = ur.Relay(io.read, io.write, a.host, utun="now" if a.now else "auto", name="relay-utun")
    relay.start()
    ready = False
    end = time.monotonic() + a.seconds
    while not stop["v"] and time.monotonic() < end and not relay.dead:
        if not ready and relay.paired() and relay.utun_addresses()[0]:
            lo, pe = relay.utun_addresses()
            print("READY local=%s peer=%s mac=%s peer_mac=%s kind=%s" % (lo, pe, ur.mac_str(relay.mac),
                  ur.mac_str(relay.peer_mac), relay.peer_kind()), flush=True)
            ready = True
        time.sleep(0.05)
    st = dict(relay.stack.stats) if relay.stack else {}
    relay.stop()
    st.update(io.stats)
    print("STATS " + json.dumps(st, sort_keys=True), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sock", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--listen", action="store_true")
    g.add_argument("--connect", action="store_true")
    k = ap.add_mutually_exclusive_group(required=True)
    k.add_argument("--tap", action="store_true")
    k.add_argument("--utun", action="store_true")
    ap.add_argument("--host", action="store_true")
    ap.add_argument("--now", action="store_true", help="utun from the start (host that heard beacons)")
    ap.add_argument("--loss", type=float, default=0.0)
    ap.add_argument("--reorder", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=600)
    a = ap.parse_args()
    s = open_sock(a.sock, a.listen)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
    stop = {"v": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(v=True))
    (run_tap if a.tap else run_utun)(s, a, stop)


if __name__ == "__main__":
    main()
