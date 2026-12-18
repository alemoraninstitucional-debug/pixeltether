"""LAN transport: use the current LAN, find the other console with UDP beacons on 47772.

Beacon = JSON {"app": "pixeltether", "v": "0.6", "name": ..., "nonce": ..., "ip": ...}. A
candidate is only accepted after an echo probe (47771) succeeds. The console with the higher
nonce becomes `host`, the other `guest` (no addresses are changed on LAN).

Test overrides: PT_LAN_LOCAL_IP, PT_LAN_BROADCAST (target address), PT_LAN_BIND.
"""
import ipaddress
import json
import os
import re
import select
import secrets
import socket
import time

import contract
import net_common as nc
from net_common import PTError


def _bsock(local, iface=None):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)  # gpSP also binds 47772
        except OSError:
            pass
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    # Broadcast reception needs a wildcard bind (a unicast bind never sees 255.255.255.255), so the
    # beacon socket is pinned to the session interface instead (SO_BINDTODEVICE, best effort).
    s.bind((os.environ.get("PT_LAN_BIND", ""), contract.port("BEACON")))
    nc.bind_device(s, iface)
    s.setblocking(False)
    return s


def _name():
    import net_name
    return net_name.device_name()


def _beacon(nonce, local, iface=None):
    d = {"app": "pixeltether", "v": contract.APP_VERSION, "name": _name(), "nonce": nonce, "ip": local}
    tail = nc.mac_tail(iface)
    if tail:
        d["mac_tail"] = tail
    return json.dumps(d).encode()


def _parse(data, addr, nonce, local):
    try:
        d = json.loads(data.decode())
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or d.get("app") != "pixeltether" or d.get("nonce") == nonce:
        return None
    ip = addr[0]
    if ip == local:
        return None
    tail = str(d.get("mac_tail", ""))
    return {"ip": ip, "name": str(d.get("name", ""))[:32], "nonce": str(d.get("nonce", "")), "v": str(d.get("v", "")),
            "mac_tail": tail if re.fullmatch(r"[0-9a-f]{4}", tail) else None}


def _target(default="255.255.255.255"):
    return os.environ.get("PT_LAN_BROADCAST") or default


def discover(duration=6.0, local=None):
    """List peers answering beacons for `duration` seconds (used by `ptctl lan peers`)."""
    local = local or nc.lan_local_ip()
    if not local:
        raise PTError("msg.no_lan")
    nonce = secrets.token_hex(8)
    found = {}
    iface = None if os.environ.get("PT_LAN_LOCAL_IP") else nc.default_route_iface()
    s = _bsock(local, iface)
    try:
        end = time.monotonic() + duration
        nxt = 0.0
        while time.monotonic() < end:
            if time.monotonic() >= nxt:
                try:
                    s.sendto(_beacon(nonce, local, iface), (_target(), contract.peer_port("BEACON")))
                except OSError:
                    pass
                nxt = time.monotonic() + 1.0
            if select.select([s], [], [], 0.3)[0]:
                try:
                    data, addr = s.recvfrom(512)
                except OSError:
                    continue
                p = _parse(data, addr, nonce, local)
                if p:
                    found[p["ip"]] = p
    finally:
        s.close()
    return list(found.values())


def setup(ctx, peer_ip=None):
    local = nc.lan_local_ip()
    iface = None if os.environ.get("PT_LAN_LOCAL_IP") else nc.default_route_iface()
    if not local or (not iface and not os.environ.get("PT_LAN_LOCAL_IP")):
        raise PTError("msg.no_lan")
    ctx.status(state="searching", message="msg.searching")
    return run(ctx, local, iface, peer_ip)


def run(ctx, local, iface, peer_ip=None, target=None, accept=None, bind_ip=None, extra=None, timeout=None):
    """Beacon discovery + echo verification on one interface. `target` is the beacon destination
    (default: the limited broadcast), `accept(ip)` filters candidate peers (default: all), `bind_ip`
    is the address the echo sockets bind to (default: `local`), `extra` is merged into the link."""
    ctx.echo.iface = iface
    ctx.echo.open(bind_ip or local)
    nonce = secrets.token_hex(8)
    period = float(os.environ.get("PT_BEACON_PERIOD", 3))
    end = time.monotonic() + (timeout if timeout is not None else float(os.environ.get("PT_LAN_TIMEOUT", 120)))
    s = _bsock(local, iface)
    tried = {}
    try:
        nxt = 0.0
        while time.monotonic() < end:
            ctx.check()
            now = time.monotonic()
            cands = []
            if peer_ip:
                cands.append({"ip": peer_ip, "name": None, "nonce": ""})
            if now >= nxt:
                try:
                    s.sendto(_beacon(nonce, local, iface), (_target(target or "255.255.255.255"), contract.peer_port("BEACON")))
                except OSError:
                    pass
                nxt = now + period
            # one wait for both beacons and echo traffic: we must answer the other console's
            # verification probes while still searching
            ready = select.select([s, ctx.echo.sock], [], [], min(0.5, max(0.05, nxt - now)))[0]
            if ctx.echo.sock in ready:
                ctx.echo.serve(0)
            if s in ready:
                try:
                    data, addr = s.recvfrom(512)
                    p = _parse(data, addr, nonce, local)
                    if p:
                        cands.append(p)
                except OSError:
                    pass
            for ip in list(ctx.echo.seen):
                if ip != local:
                    cands.append({"ip": ip, "name": None, "nonce": ""})
            for p in cands:
                if accept and not accept(p["ip"]):
                    continue
                if tried.get(p["ip"], 0) > time.monotonic():
                    continue
                tried[p["ip"]] = time.monotonic() + 1.5
                ok = None
                for _ in range(3):
                    ok = ctx.echo.probe(p["ip"], 0.6)
                    if ok is not None:
                        break
                if ok is not None:
                    host = ipaddress.ip_address(local) > ipaddress.ip_address(p["ip"])   # same rule on both sides
                    link = {"transport": "lan", "role": "host" if host else "guest", "iface": iface,
                            "local_ip": local, "peer_ip": p["ip"], "peer_name": p["name"]}
                    link.update(extra or {})
                    return link
        raise PTError("msg.peer_not_found", "no PixelTether console answered on the LAN")
    finally:
        s.close()
