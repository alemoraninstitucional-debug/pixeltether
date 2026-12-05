#!/usr/bin/env python3
"""Test helper (tools/t_coreipc.sh): serve link.sock in each given state directory the way linkd
does, with the reply built from that directory's status.json + session.json (read at every request,
as the user they were written by does not matter: this runs as root).

usage: linksock_serve.py [--abstract] DIR [DIR...]     (runs until SIGTERM; prints READY)
Access control is linkd's: SO_PEERCRED uid must be root, ours, or a player uid (PT_PLAYER_UID).
"""
import json
import os
import signal
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "app", "pixeltether",
                                "backend"))
import linksock  # noqa: E402


def reader(d):
    def info():
        st = {}
        try:
            with open(os.path.join(d, "status.json")) as f:
                st = json.load(f)
        except (OSError, ValueError):
            pass
        linked = st.get("state") == "connected"
        out = {"service": "linkd-test", "state": st.get("state"),
               "reason": "linked" if linked else ("link_lost" if st.get("message") in ("msg.peer_lost",)
                                                  else "not_linked")}
        for k in ("role", "transport", "usb_via", "local_ip", "peer_ip", "qos", "rom_share"):
            out[k] = st.get(k)
        if linked:
            try:
                with open(os.path.join(d, "session.json")) as f:
                    out.update(json.load(f))
            except (OSError, ValueError):
                pass
        return out
    return info


def main(argv):
    abstract = "--abstract" in argv
    dirs = [a for a in argv if a != "--abstract"]
    servers = []
    for d in dirs:
        s = linksock.LinkInfoServer(reader(d), log=lambda m: sys.stderr.write("link.sock: %s\n" % m),
                                    path=os.path.join(d, "link.sock"), abstract=abstract and not servers)
        if not s.start():
            print("FAILED %s" % d, flush=True)
            return 1
        servers.append(s)
    stop = []
    signal.signal(signal.SIGTERM, lambda *a: stop.append(1))
    print("READY", flush=True)
    while not stop:
        time.sleep(0.2)
    for s in servers:
        s.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
