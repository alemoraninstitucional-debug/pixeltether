"""UDP echo responder + probe client on port 47771 (heartbeat / diagnostics).

The responder only answers well-formed 15 byte 'PT1' probes (from allowed addresses) and
echoes them verbatim; probes are sent from a separate socket so replies never loop. After
pairing (diag_ok) it also echoes diagnostic datagrams 'PTD1' (<= 1472 bytes, peer only).
Datagrams starting 'PTC7' (pairing control) from the allowed peer are queued in .ctrl for
linkd; they are never interpreted here. No game data is ever proxied here.
"""
import select
import socket
import time

import contract
import net_common as nc


class Echo:
    def __init__(self, allowed=None, iface=None):
        self.iface = iface
        self.diag_ok = False
        self.ctrl = []          # (bytes, ip) pairing datagrams from the allowed peer
        self.allowed = set(allowed) if allowed else None
        self.sock = None
        self.psock = None
        self.port = None
        self.seen = set()
        self.pending = {}   # probe bytes -> monotonic send time
        self.seq = 0

    def open(self, ip):
        if self.sock:
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((ip, contract.port("DIAG")))
        nc.bind_device(s, self.iface)
        s.setblocking(False)
        p = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        p.bind((ip, 0))
        nc.bind_device(p, self.iface)
        p.setblocking(False)
        self.sock, self.psock = s, p
        self.port = s.getsockname()[1]

    def allow(self, ip):
        if self.allowed is None:
            self.allowed = set()
        self.allowed.add(ip)

    def close(self):
        for s in (self.sock, self.psock):
            if s:
                s.close()
        self.sock = self.psock = None
        self.port = None

    def send_ctrl(self, data, peer_ip):
        """Send a pairing datagram from the listening socket (source port = DIAG port)."""
        try:
            self.sock.sendto(data, (peer_ip, contract.peer_port("DIAG")))
        except (OSError, AttributeError):
            pass

    def send_probe(self, peer_ip):
        self.seq += 1
        data = contract.make_probe(self.seq)
        self.pending[data] = time.monotonic()
        try:
            self.psock.sendto(data, (peer_ip, contract.peer_port("DIAG")))
        except OSError:
            self.pending.pop(data, None)
        return data

    def serve(self, timeout):
        """Wait up to timeout for traffic; answer probes; return list of rtt_ms of our replies."""
        rtts = []
        if not self.sock:
            time.sleep(timeout)
            return rtts
        try:
            ready = select.select([self.sock, self.psock], [], [], max(0.0, timeout))[0]
        except (OSError, ValueError):
            return rtts
        for s in ready:
            for _ in range(32):  # drain
                try:
                    data, addr = s.recvfrom(2048)
                except (BlockingIOError, ConnectionRefusedError, InterruptedError):
                    break
                except OSError:
                    break
                if s is self.sock and data[:4] in (b"PTD1", b"PTC7"):
                    if self.allowed is not None and addr[0] in self.allowed:
                        if data[:4] == b"PTC7":
                            if len(self.ctrl) < 16:
                                self.ctrl.append((data, addr[0]))
                        elif self.diag_ok and len(data) <= 1472 and addr[1] > 1024 and addr[1] != self.port and addr[1] != contract.peer_port("DIAG"):
                            try:
                                self.sock.sendto(data, addr)
                            except OSError:
                                pass
                    continue
                if not contract.is_probe(data):
                    continue
                if s is self.sock:
                    if addr[1] <= 1024 or addr[1] == self.port or addr[1] == contract.peer_port("DIAG"):
                        continue
                    if self.allowed is None:
                        self.seen.add(addr[0])   # unknown prober while searching (LAN)
                    if self.allowed is None or addr[0] in self.allowed:
                        try:
                            self.sock.sendto(data, addr)
                        except OSError:
                            pass
                else:
                    t0 = self.pending.pop(data, None)
                    if t0 is not None:
                        rtts.append(1000.0 * (time.monotonic() - t0))
        return rtts

    def expire(self, max_age):
        """Drop probes older than max_age seconds; return how many were lost."""
        now = time.monotonic()
        dead = [k for k, t in self.pending.items() if now - t > max_age]
        for k in dead:
            del self.pending[k]
        return len(dead)

    def probe(self, peer_ip, timeout=1.0):
        """Blocking single probe -> rtt ms or None."""
        data = self.send_probe(peer_ip)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            r = self.serve(min(0.1, end - time.monotonic()))
            if r:
                return r[0]
        self.pending.pop(data, None)
        return None
