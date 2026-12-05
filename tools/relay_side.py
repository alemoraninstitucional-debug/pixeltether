#!/usr/bin/env python3
"""Test tool: run ONE side of the PixelTether USB relay with a Unix SOCK_SEQPACKET socket standing in for
the bulk pipes (one message = one USB transfer). Run it inside a network namespace so both sides use the
console addresses 127.77.0.1 (local) / 127.77.0.2 (peer).

  relay_side.py --sock PATH --listen|--connect --host|--device [--seconds N]
Prints "RELAY READY" once paired and "RELAY STATS {...}" on exit.
"""
import argparse
import json
import os
import signal
import socket
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "app", "pixeltether", "backend"))
import net_usbrelay as ur  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sock", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--listen", action="store_true")
    g.add_argument("--connect", action="store_true")
    r = ap.add_mutually_exclusive_group(required=True)
    r.add_argument("--host", action="store_true")
    r.add_argument("--device", action="store_true")
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--max-frame", type=int, default=ur.JUMBO_FRAME)
    a = ap.parse_args()

    if a.listen:
        try:
            os.unlink(a.sock)
        except OSError:
            pass
        ls = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        ls.bind(a.sock)
        ls.listen(1)
        s, _ = ls.accept()
        ls.close()
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        end = time.monotonic() + 20
        while True:
            try:
                s.connect(a.sock)
                break
            except OSError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.05)

    def read():
        try:
            s.settimeout(0.5)
            d = s.recv(70000)
        except socket.timeout:
            return b""
        except OSError:
            return None
        return d or None

    relay = ur.Relay(read, s.sendall, a.host, max_frame=a.max_frame, name="relay-" + ("host" if a.host else "device"))
    relay.start()
    stop = {"v": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(v=True))
    end = time.monotonic() + a.seconds
    ready = False
    while not stop["v"] and time.monotonic() < end and not relay.dead:
        if not ready and relay.paired():
            ready = True
            print("RELAY READY", flush=True)
        time.sleep(0.05)
    relay.stop()
    print("RELAY STATS " + json.dumps(dict(relay.stats), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
