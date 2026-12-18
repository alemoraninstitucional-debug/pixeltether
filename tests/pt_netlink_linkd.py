#!/usr/bin/env python3
"""The phone's link agent (pt_nl_peer = pt_netlink.c) as the guest of the REAL console code: backend/linkd.py runs as
the host on 127.0.0.1 (same daemon, pairing, echo, session files and link.sock as on a console), the agent as the
other console on 127.0.0.2. Checks: pairing (codes equal, both confirm), the console reaches "connected", both sides
hold the same session id + key, the console's link.sock shows the guest, the phone's heartbeat answers keep the console
link alive, and the console reports peer_lost when the phone goes away.
usage: pt_netlink_linkd.py <pt_nl_peer binary>     prints RESULT lines; exit 0 = PASS"""
import json
import os
import signal
import subprocess
import sys
import time

BACKEND = "/root/gbl/v07/src/app/pixeltether/backend"
sys.path.insert(0, BACKEND)
import linkd  # noqa: E402
from fakes import FakeEnv, free_port, read_status_of, spawn_linkd, wait_for  # noqa: E402

fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg)
        print("FAIL: " + msg)
    return cond


class Peer:
    """pt_nl_peer process: reads its STATUS lines in a thread-free way (non-blocking pipe)."""

    def __init__(self, exe, local, peer, port, sockdir, role):
        self.p = subprocess.Popen([exe, local, peer, str(port), sockdir, role], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        os.set_blocking(self.p.stdout.fileno(), False)
        self.buf, self.status, self.info = "", {}, None

    def pump(self):
        try:
            chunk = self.p.stdout.read()
        except (OSError, TypeError):
            chunk = None
        if chunk:
            self.buf += chunk
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.startswith("STATUS "):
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


def main():
    exe = sys.argv[1]
    fe = FakeEnv().apply()
    port = free_port()
    d = os.path.join(fe.root, "console")
    os.makedirs(d)
    env = fe.env(PT_STATE_DIR=d, PIXELTETHER_STATUS=os.path.join(d, "status.json"), PT_PROBE_INTERVAL="0.2",
                 PT_PEER_TIMEOUT="1.5", PT_CONFIRM_TIMEOUT="20", PT_PORT_DIAG=str(port), PT_NO_PAIR="0")
    phone_dir = os.path.join(fe.root, "phone")
    proc = peer = None
    try:
        req = {"transport": "test-loopback", "action": "start", "local": "127.0.0.1", "peer": "127.0.0.2", "role": "host"}
        proc = spawn_linkd(env, req, d)
        peer = Peer(exe, "127.0.0.2", "127.0.0.1", port, phone_dir, "guest")
        check(peer.wait(lambda s: s.get("state") == "pairing" and s.get("code")), "phone agent reaches pairing")
        check(wait_for(lambda: read_status_of(env).get("state") == "pairing", 12), "console linkd reaches pairing")
        st = read_status_of(env)
        code = st.get("pair_code")
        check(code and code == peer.status.get("code"), "4-digit codes equal: console %s phone %s" % (code, peer.status.get("code")))
        check(st.get("pair", {}).get("peer_name") == "phone-test", "console shows the phone's name (%s)" % st.get("pair", {}).get("peer_name"))
        check(not os.path.exists(os.path.join(d, "session.json")), "no session.json before the confirmations")
        # the user confirms the code on the phone; the console confirms by RPC (as `ptctl pair confirm`)
        peer.cmd("confirm")
        time.sleep(1.0)
        check(read_status_of(env).get("state") == "pairing", "one confirmation is not enough")
        old = {k: os.environ.get(k) for k in ("PT_STATE_DIR", "PIXELTETHER_STATUS")}
        os.environ["PT_STATE_DIR"], os.environ["PIXELTETHER_STATUS"] = env["PT_STATE_DIR"], env["PIXELTETHER_STATUS"]
        try:
            res = linkd.rpc_call("pair.confirm", None, timeout=8)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        check(res.get("error") is None, "console pair.confirm: %s" % res)
        check(wait_for(lambda: read_status_of(env).get("state") == "connected", 12), "console linkd reaches connected")
        check(peer.wait(lambda s: s.get("state") == "connected"), "phone agent reaches connected")
        sj = os.path.join(d, "session.json")
        check(wait_for(lambda: os.path.exists(sj), 5), "console wrote session.json")
        cons = json.load(open(sj))
        peer.cmd("info")
        check(peer.wait(lambda s: True) and wait_for(lambda: (peer.pump() or True) and peer.info is not None, 5), "phone link info")
        pi = peer.info or {}
        check(pi.get("session_id") == cons.get("session_id") and pi.get("session_key") == cons.get("session_key")
              and len(pi.get("session_key", "")) == 64, "same session id + key on the console and on the phone")
        check(pi.get("role") == "guest" and pi.get("peer_ip") == "127.0.0.1" and pi.get("peer_kind") == "console",
              "phone link info: role/peer (%s %s)" % (pi.get("role"), pi.get("peer_ip")))
        # the console's own link.sock (what ITS cores read) shows the guest linked
        import linksock
        ci = linksock.query(os.path.join(d, "link.sock"))
        check(ci and ci.get("state") == "connected" and ci.get("session_key") == pi.get("session_key"),
              "console link.sock: connected with the same key")
        check(set(ci) <= set(pi), "every key of the console's link.sock reply is in the phone's (missing: %s)" % sorted(set(ci) - set(pi)))
        # the heartbeat keeps it up for several peer timeouts, with a measured rtt on the console
        time.sleep(4.5)
        st = read_status_of(env)
        check(st.get("state") == "connected" and st.get("rtt_ms") is not None, "link stays up on the phone's echo answers (rtt %s ms)" % st.get("rtt_ms"))
        # phone vanishes: the console notices
        peer.stop()
        check(wait_for(lambda: read_status_of(env).get("state") == "error"
                       and read_status_of(env).get("message") == "msg.peer_lost", 10), "console reports msg.peer_lost when the phone goes away")
    finally:
        if peer:
            peer.stop()
        if proc and proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(10)
            except Exception:
                proc.kill()
        fe.cleanup()
    print("RESULT linkd_real=%s (real backend/linkd.py host + C phone agent guest)" % ("FAIL" if fails else "PASS"))
    return 1 if fails else 0


sys.exit(main())
