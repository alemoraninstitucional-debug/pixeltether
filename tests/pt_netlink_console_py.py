#!/usr/bin/env python3
"""Cross-implementation PTC7 pairing + linkd.py interop test for phone console-room mode:
  1) Direct PTC7 wire pairing between C pth_pair (room_netlink peer = pt_netlink.c dynamic host with
     peer_ip=NULL advertising "pk":"console") and console Python backend/net_pair.py.
  2) Full console backend/linkd.py joining a DIRECT-PT-* phone room (initial peer_kind="android_host")
     against our C pt_netlink.c dynamic host: verifies linkd flips peer_kind to "console", omits
     server_port, matches 4-digit code & 64-hex session_key, measures RTT via PT1 echo, and detects
     msg.peer_lost on shutdown.
usage: pt_netlink_console_py.py <room_netlink binary>
Prints RESULT lines; exit 0 = PASS."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(ROOT, "src", "app", "pixeltether", "backend")
sys.path.insert(0, BACKEND)
import contract  # noqa: E402
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import net_pair  # noqa: E402
from fakes import FakeEnv, free_port, wait_for  # noqa: E402

fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg)
        print("FAIL: " + msg, flush=True)
    return cond


class Peer:
    def __init__(self, exe, local, peer, port, sockdir, role, auto=False):
        argv = [exe, "peer", local, peer, str(port), sockdir, role]
        if auto:
            argv.append("auto")
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        os.set_blocking(self.p.stdout.fileno(), False)
        self.buf, self.status, self.info, self.ready = "", {}, None, False

    def pump(self):
        try:
            chunk = self.p.stdout.read()
        except (OSError, TypeError):
            chunk = None
        if chunk:
            self.buf += chunk
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line == "READY":
                self.ready = True
            elif line.startswith("STATUS "):
                self.status = json.loads(line[7:])
            elif line.startswith("INFO "):
                self.info = json.loads(line[5:])

    def cmd(self, c):
        self.p.stdin.write(c + "\n")
        self.p.stdin.flush()

    def wait(self, pred, timeout=12):
        def f():
            self.pump()
            return pred(self.status)
        return wait_for(f, timeout)

    def stop(self):
        try:
            self.cmd("quit")
            self.p.wait(5)
        except Exception:
            self.p.kill()


def test_direct_net_pair(exe):
    f0 = len(fails)
    port = free_port()
    tmp = tempfile.mkdtemp(prefix="pt_nl_py_")
    sockdir = os.path.join(tmp, "host")
    peer = Peer(exe, "127.0.0.2", "any", port, sockdir, "host")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.3", port))
    sock.settimeout(0.05)
    try:
        check(wait_for(lambda: (peer.pump() or True) and peer.ready, 5), "C peer ready")
        pr = net_pair.Pairing(auto=True, name="console-py")
        # Send PTC7 hello + PT1 probe from 127.0.0.3 to dynamic C host on 127.0.0.2
        end = time.monotonic() + 10
        next_tx = 0.0
        confirmed_c = False
        while time.monotonic() < end:
            now = time.monotonic()
            if now >= next_tx:
                for d in pr.tick():
                    sock.sendto(d, ("127.0.0.2", port))
                sock.sendto(contract.make_probe(1), ("127.0.0.2", port))
                next_tx = now + 0.25
            try:
                data, addr = sock.recvfrom(2048)
                if contract.is_probe(data):
                    sock.sendto(data, addr)
                elif data.startswith(net_pair.MAGIC):
                    for r in pr.on_message(data):
                        sock.sendto(r, ("127.0.0.2", port))
            except socket.timeout:
                pass
            peer.pump()
            if not confirmed_c and peer.status.get("state") == "pairing" and pr.code:
                check(peer.status.get("code") == pr.code,
                      "PTC7 code mismatch: C %s vs net_pair.py %s" % (peer.status.get("code"), pr.code))
                check(pr.peer_kind == "console", "net_pair.py saw pk=console (got %r)" % (pr.peer_kind,))
                check(peer.status.get("peer_ip") == "127.0.0.3", "C host latched 127.0.0.3")
                peer.cmd("confirm")
                confirmed_c = True
            if confirmed_c and pr.done and peer.status.get("state") == "connected":
                break
        check(confirmed_c and pr.done and peer.status.get("state") == "connected",
              "C pth_pair <-> Python net_pair.py reached connected (pr=%s, c=%s)" % (pr.state, peer.status))
        peer.cmd("info")
        check(wait_for(lambda: (peer.pump() or True) and peer.info is not None, 5), "C peer info")
        pi = peer.info or {}
        check(pi.get("session_id") == pr.session_id and pi.get("session_key") == pr.key_hex(),
              "same session_id and 64-hex session_key between C pth_pair and Python net_pair.py")
        check(pi.get("role") == "host" and pi.get("peer_ip") == "127.0.0.3" and pi.get("peer_kind") == "console",
              "C host link_info fields: %s" % pi)
    finally:
        sock.close()
        peer.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT netlink_pair_py=%s (C pth_pair dynamic host <-> console net_pair.py)" %
          ("PASS" if len(fails) == f0 else "FAIL"), flush=True)


def test_linkd_phone_console_room(exe):
    f0 = len(fails)
    fe = FakeEnv().apply()
    port = free_port()
    d = os.path.join(fe.root, "console")
    os.makedirs(d)
    phone_dir = os.path.join(fe.root, "phone")
    env = fe.env(PT_STATE_DIR=d, PIXELTETHER_STATUS=os.path.join(d, "status.json"), PT_PROBE_INTERVAL="0.2",
                 PT_PEER_TIMEOUT="1.5", PT_CONFIRM_TIMEOUT="20", PT_PORT_DIAG=str(port), PT_NO_PAIR="0",
                 PT_PROTECTION_FAKE="/nonexistent")
    peer = None
    t = None
    daemon = None
    try:
        peer = Peer(exe, "127.0.0.2", "any", port, phone_dir, "host")
        check(wait_for(lambda: (peer.pump() or True) and peer.ready, 5), "C host ready for linkd")
        # Console joins phone's DIRECT-PT-* room: starts with peer_kind="android_host"
        old_env = dict(os.environ)
        os.environ.update(env)
        try:
            daemon = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:DIRECT-PT-Phone"})
            link = {"transport": "wifi-direct", "role": "guest", "iface": None, "local_ip": "127.0.0.1",
                    "peer_ip": "127.0.0.2", "peer_name": "Phone", "peer_kind": "android_host",
                    "extra": {"ssid": "DIRECT-PT-Phone"}}
            t = threading.Thread(target=daemon.serve, args=(link,), daemon=True)
            t.start()
            check(peer.wait(lambda s: s.get("state") == "pairing" and s.get("code"), 10),
                  "C host reached pairing with console linkd")
            check(wait_for(lambda: daemon.pairing is not None and daemon.pairing.code is not None, 10),
                  "console linkd derived code")
            check(peer.status.get("code") == daemon.pairing.code,
                  "matching codes: C %s vs linkd %s" % (peer.status.get("code"), daemon.pairing.code))
            check(peer.status.get("peer_ip") == "127.0.0.1", "C host latched console 127.0.0.1")
            peer.cmd("confirm")
            check(wait_for(lambda: daemon.status.d.get("state") == "connected" and daemon.session_written, 10),
                  "console linkd reached connected: %s" % daemon.status.d)
            check(peer.wait(lambda s: s.get("state") == "connected", 10), "C host reached connected")
            ci = daemon.link_info()
            peer.cmd("info")
            check(wait_for(lambda: (peer.pump() or True) and peer.info is not None, 5), "C host info")
            pi = peer.info or {}
            check(ci.get("peer_kind") == "console" and "server_port" not in ci,
                  "console linkd flipped DIRECT-PT room to peer_kind=console without server_port: %s" % ci)
            check(ci.get("session_id") == pi.get("session_id") and ci.get("session_key") == pi.get("session_key"),
                  "console linkd and C host share identical session_id and session_key")
            check(daemon.status.d.get("rtt_ms") is not None, "console linkd measured RTT from C host echo")
            peer.stop()
            peer = None
            check(wait_for(lambda: daemon.status.d.get("state") == "error"
                           and daemon.status.d.get("message") == "msg.peer_lost", 10),
                  "console linkd reported msg.peer_lost after C host closed")
        finally:
            if daemon:
                daemon.stop = True
            if t:
                t.join(5)
            if daemon:
                daemon.shutdown_session()
            nc.remove_session()
            os.environ.clear()
            os.environ.update(old_env)
    finally:
        if peer:
            peer.stop()
        fe.cleanup()
    print("RESULT netlink_linkd_py=%s (C dynamic host <-> real linkd.py DIRECT-PT console room)" %
          ("PASS" if len(fails) == f0 else "FAIL"), flush=True)


def main():
    exe = sys.argv[1]
    test_direct_net_pair(exe)
    test_linkd_phone_console_room(exe)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
