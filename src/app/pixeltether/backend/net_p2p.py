"""Wi-Fi Direct (P2P) transport, ported from v0.5 directlink.py.

Flow (differs from v0.5 in one point: roles are explicit instead of MAC-ordered)
  listen  : device name -> "PixelTether-xxxxxx", P2P_FIND, wait for the other console's
            GO-negotiation / provision request, then `P2P_CONNECT <peer> pbc auth`.
  connect : P2P_CONNECT <peer> pbc go_intent=10 [freq=<5 GHz non-DFS>] (retry every 8 s).
            The initiator normally becomes group owner (host, .1); the listener is guest (.2);
            the real role is whatever P2P-GROUP-STARTED says.
Everything changed (device name, group, IP address) is written to the journal first.
"""
import os
import re
import time

import broker
import contract
import net_common as nc
from net_common import Ctrl, PTError

PREFIX = contract.P2P_NAME_PREFIX
NON_DFS_5G = (5180, 5200, 5220, 5240, 5745, 5765, 5785, 5805, 5825)
GROUP_RE = re.compile(r"P2P-GROUP-STARTED\s+(\S+)\s+(GO|client)\b")
REQ_RE = re.compile(r"P2P-(?:GO-NEG-REQUEST|PROV-DISC-PBC-REQ|INVITATION-RECEIVED)\s+(?:sa=)?([0-9a-fA-F:]{17})")


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def preferred_frequency(ctrl_path):
    """Least busy non-DFS 5 GHz channel from `iw survey dump`; 5180 when unknown (v0.5)."""
    try:
        if broker.band5_allowed() is False:          # country 00 / channel 36 no-IR: 2.4 GHz channel 6
            return 2437
    except broker.BrokerError:
        pass
    iface = nc.ctrl_iface(ctrl_path)
    if not nc.IFACE_RE.fullmatch(iface):
        return 5180
    try:
        rc, survey = broker.survey(iface)
    except broker.BrokerError:
        return 5180
    if rc:
        return 5180
    occupancy = []
    for block in re.split(r"(?=\s*frequency:)", survey):
        freq = re.search(r"frequency:\s*(\d+) MHz", block)
        active = re.search(r"channel active time:\s*(\d+) ms", block)
        busy = re.search(r"channel busy time:\s*(\d+) ms", block)
        if not (freq and active and busy):
            continue
        mhz, elapsed, used = int(freq[1]), int(active[1]), int(busy[1])
        if mhz in NON_DFS_5G and elapsed and 0 <= used <= elapsed:
            occupancy.append((used / elapsed, mhz))
    return min(occupancy)[1] if occupancy else 5180


def _info(c, addr):
    r = c.cmd("P2P_PEER " + addr)
    if r.startswith(("FAIL", "UNKNOWN")):
        return None
    return dict(x.split("=", 1) for x in r.splitlines()[1:] if "=" in x)


def peers(c, only_prefix=True):
    result, seen = [], set()
    m = c.cmd("P2P_PEER FIRST")
    while m and not m.startswith(("FAIL", "UNKNOWN")) and len(seen) < 64:
        addr = m.splitlines()[0].strip()
        vals = dict(x.split("=", 1) for x in m.splitlines()[1:] if "=" in x)
        if not nc.MAC_RE.fullmatch(addr) or addr in seen:
            break
        seen.add(addr)
        name = vals.get("device_name", "")
        if name.startswith(PREFIX) or not only_prefix:
            result.append({"addr": addr.lower(), "name": name})
        m = c.cmd("P2P_PEER NEXT-" + addr)
    return result


def _own_identity(c):
    old = c.cmd("GET device_name")
    if old.startswith(("FAIL", "UNKNOWN")) or "\n" in old:
        raise PTError("msg.p2p_unsupported", "cannot read P2P device name")
    m = re.search(r"^p2p_device_address=(.+)$", c.cmd("STATUS"), re.M)
    if not m or not nc.MAC_RE.fullmatch(m[1].strip()):
        raise PTError("msg.p2p_unsupported", "no P2P device address")
    mac = m[1].strip().lower()
    return old, mac, PREFIX + mac.replace(":", "")[-6:]


def _ctrl_or_fail():
    path = nc.find_p2p_ctrl()
    if not path:
        raise PTError("msg.p2p_unsupported", "no wpa_supplicant control socket with P2P")
    return path


def scan(duration=None, ctx=None):
    """Discover other PixelTether consoles. Restores the device name afterwards."""
    duration = duration or _f("PT_SCAN_SECONDS", 8)
    path = _ctrl_or_fail()
    found = {}
    with Ctrl(path) as c:
        old, mac, name = _own_identity(c)
        try:
            c.ok("SET device_name " + name)
            if not nc.ok_reply(broker.p2p_find(c, int(duration + 2))):
                raise PTError("msg.internal", "P2P_FIND")
            end = time.monotonic() + duration
            start = time.monotonic()
            while time.monotonic() < end:
                time.sleep(min(1.0, max(0.05, end - time.monotonic())))
                for p in peers(c):
                    found[p["addr"]] = p
                if found and time.monotonic() - start > min(3.0, duration / 2):
                    break
        finally:
            try:
                c.cmd("P2P_STOP_FIND")
                c.cmd("SET device_name " + old)
            except Exception:
                pass
    return sorted(found.values(), key=lambda p: p["name"])


def _wait_group(ctx, mon, deadline, resend=None, resend_every=8.0):
    nxt = time.monotonic() + resend_every
    while time.monotonic() < deadline:
        ctx.check()
        ev = mon.event(0.5)
        m = GROUP_RE.search(ev) if ev else None
        if m:
            return m[1], m[2]
        if resend and time.monotonic() > nxt:
            resend()
            nxt = time.monotonic() + resend_every
    return None


def _finish(ctx, c, path, group, peer_addr):
    iface, role = group
    if not nc.IFACE_RE.fullmatch(iface):
        raise PTError("msg.group_failed", "invalid interface name")
    ctx.journal.add("p2p_group", ctrl=path, iface=iface)
    # Never take over the normal station interface or its default route.
    if iface == os.path.basename(path) or not iface.startswith(("p2p-", "p2p0")):
        raise PTError("msg.p2p_unsupported", "driver created no separate P2P interface")
    local, peer = contract.pair_for_role(role)
    nc.assign_ip(ctx.journal, iface, local)
    nc.validate_route(iface, local, peer)
    # power save etc. are applied (verified, journaled) by the Wi-Fi profile in linkd, not here
    info = _info(c, peer_addr) if peer_addr else None
    return {"transport": "wifi-direct", "role": "host" if role == "GO" else "guest", "iface": iface,
            "local_ip": local, "peer_ip": peer, "peer_name": (info or {}).get("device_name")}


def _prepare(ctx, c, path):
    old, mac, name = _own_identity(c)
    ctx.journal.add("p2p_group", ctrl=path, iface=None)      # stops find on restore
    ctx.journal.add("wpa_set", ctrl=path, key="device_name", value=old)
    c.ok("SET device_name " + name)
    return old, mac


def setup_connect(ctx, addr):
    if not nc.MAC_RE.fullmatch(addr or ""):
        raise PTError("msg.bad_args", "peer address")
    addr = addr.lower()
    path = _ctrl_or_fail()
    ctx.status(state="searching", message="msg.searching")
    with Ctrl(path, monitor=True) as mon, Ctrl(path) as c:
        old, mac = _prepare(ctx, c, path)
        c.cmd("P2P_STOP_FIND")
        freq = preferred_frequency(path)    # chosen ONCE, at group creation; never changed mid-session

        def pair():
            return broker.p2p_pair(c, addr, 10, False, freq) == "OK" or broker.p2p_pair(c, addr, 10) == "OK"

        def connect():
            c.cmd("P2P_CANCEL")
            return pair()

        if not pair():
            # Peer unknown to the supplicant (scan expired): look for it briefly.
            broker.p2p_find(c, 12)
            end = time.monotonic() + 12
            while time.monotonic() < end and not _info(c, addr):
                ctx.sleep(1.0)
            c.cmd("P2P_STOP_FIND")
            if not _info(c, addr) or not connect():
                raise PTError("msg.peer_not_found", addr)
        ctx.status(state="connecting", message="msg.connecting")
        group = _wait_group(ctx, mon, time.monotonic() + _f("PT_P2P_TIMEOUT", 45), resend=connect)
        if not group:
            raise PTError("msg.group_failed", "no P2P group formed")
        link = _finish(ctx, c, path, group, addr)
        c.cmd("P2P_STOP_FIND")
        c.cmd("SET device_name " + old)
        return link


def setup_listen(ctx):
    path = _ctrl_or_fail()
    ctx.status(state="searching", message="msg.searching")
    with Ctrl(path, monitor=True) as mon, Ctrl(path) as c:
        old, mac = _prepare(ctx, c, path)
        if not nc.ok_reply(broker.p2p_find(c, int(_f("PT_LISTEN_TIMEOUT", 180)))):
            raise PTError("msg.internal", "P2P_FIND")
        end = time.monotonic() + _f("PT_LISTEN_TIMEOUT", 180)
        peer = group = None
        while time.monotonic() < end and not group:
            ctx.check()
            ev = mon.event(0.5)
            if not ev:
                continue
            g = GROUP_RE.search(ev)
            if g:
                group = (g[1], g[2])
                break
            r = REQ_RE.search(ev)
            if r:
                peer = r[1].lower()
                ctx.status(state="connecting", message="msg.connecting")
                c.cmd("P2P_STOP_FIND")
                freq = preferred_frequency(path)

                def cmd():
                    return broker.p2p_pair(c, peer, 5, True, freq) == "OK" or broker.p2p_pair(c, peer, 5, True) == "OK"

                cmd()
                group = _wait_group(ctx, mon, time.monotonic() + _f("PT_P2P_TIMEOUT", 45),
                                    resend=lambda: (c.cmd("P2P_CANCEL"), cmd()))
                if not group:
                    # peer vanished / failed: keep listening instead of giving up
                    broker.p2p_find(c, 60)
                    peer = None
        if not group:
            raise PTError("msg.peer_not_found", "nobody connected")
        link = _finish(ctx, c, path, group, peer)
        c.cmd("P2P_STOP_FIND")
        c.cmd("SET device_name " + old)
        return link
