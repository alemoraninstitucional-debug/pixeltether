#!/usr/bin/env python3
"""Test tool for t_utun.sh: bulk TCP transfers (both directions at once, sha256 checked) and a UDP echo.

  utun_xfer.py tcp-server BIND_IP PORT            one connection: read N bytes (8-byte length prefix), send
                                                  N bytes back (seeded), print RESULT
  utun_xfer.py tcp-client BIND_IP DST_IP PORT N   send N random bytes, receive N bytes, check both digests
  utun_xfer.py udp-echo BIND_IP PORT SECONDS
  utun_xfer.py udp-client BIND_IP SPORT DST_IP DPORT COUNT
"""
import hashlib
import os
import socket
import struct
import sys
import threading
import time


def pattern(n, seed):
    out = bytearray()
    h = hashlib.sha256(seed.encode()).digest()
    while len(out) < n:
        h = hashlib.sha256(h).digest()
        out += h * 32
    return bytes(out[:n])


def recv_exact(s, n):
    buf = bytearray()
    while len(buf) < n:
        d = s.recv(min(1 << 16, n - len(buf)))
        if not d:
            raise ConnectionError("eof after %d of %d" % (len(buf), n))
        buf += d
    return bytes(buf)


def tcp_server(bind, port):
    ls = socket.socket()
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind((bind, int(port)))
    ls.listen(1)
    ls.settimeout(120)
    print("LISTENING", flush=True)
    c, addr = ls.accept()
    c.settimeout(300)
    n = struct.unpack(">Q", recv_exact(c, 8))[0]
    back = pattern(n, "back")
    sender = threading.Thread(target=c.sendall, args=(back,))
    sender.start()
    got = recv_exact(c, n)
    sender.join()
    dig = hashlib.sha256(got).hexdigest()
    c.sendall(dig.encode())
    c.shutdown(socket.SHUT_WR)
    rest = c.recv(10)
    c.close()
    print("RESULT server from=%s:%d bytes=%d sha=%s eof=%s" % (addr[0], addr[1], n, dig[:16], rest == b""), flush=True)


def tcp_client(bind, dst, port, n):
    n = int(n)
    data = pattern(n, "fwd")
    s = socket.socket()
    s.bind((bind, 0))
    s.settimeout(300)
    t0 = time.monotonic()
    s.connect((dst, int(port)))
    s.sendall(struct.pack(">Q", n))
    sender = threading.Thread(target=s.sendall, args=(data,))
    sender.start()
    back = recv_exact(s, n)
    sender.join()
    dig = recv_exact(s, 64).decode()
    s.shutdown(socket.SHUT_WR)
    eof = s.recv(10) == b""
    s.close()
    dt = time.monotonic() - t0
    ok = dig == hashlib.sha256(data).hexdigest() and back == pattern(n, "back") and eof
    print("RESULT tcp %s bytes=%d each way in %.1fs (%.0f KiB/s each way) eof=%s"
          % ("PASS" if ok else "FAIL", n, dt, n / 1024 / max(dt, 1e-6), eof), flush=True)
    return 0 if ok else 1


def udp_echo(bind, port, seconds):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((bind, int(port)))
    s.settimeout(0.5)
    end = time.monotonic() + float(seconds)
    n = 0
    print("LISTENING", flush=True)
    while time.monotonic() < end:
        try:
            d, a = s.recvfrom(65535)
        except socket.timeout:
            continue
        s.sendto(d, a)
        n += 1
    print("RESULT echo n=%d" % n, flush=True)


def udp_client(bind, sport, dst, dport, count):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((bind, int(sport)))
    s.settimeout(0.3)
    got = 0
    sizes = (8, 200, 1200, 1472)
    for i in range(int(count)):
        msg = struct.pack(">I", i) + os.urandom(sizes[i % len(sizes)] - 4)
        s.sendto(msg, (dst, int(dport)))
        try:
            d, a = s.recvfrom(65535)
            if d == msg and a == (dst, int(dport)):
                got += 1
        except socket.timeout:
            pass
    print("RESULT udp sent=%d echoed=%d" % (int(count), got), flush=True)
    return 0


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    fn = {"tcp-server": tcp_server, "tcp-client": tcp_client, "udp-echo": udp_echo, "udp-client": udp_client}[cmd]
    sys.exit(fn(*args) or 0)


if __name__ == "__main__":
    main()
