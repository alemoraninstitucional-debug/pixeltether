"""PixelTether network contract: constants and route-conflict check.

Ported from v0.5 network_contract.py. Ports may be overridden through the
environment (PT_PORT_DIAG ...) ONLY for tests; production never sets them.
"""
import ipaddress
import os

APP_VERSION = "0.10.11"      # semantic version; must match packaging/build_package.py VERSION
PROTO = "pt7"           # pairing handshake protocol id (contract section 3)
APP_NAME = "PixelTether"

GITHUB_REPO = "alemoraninstitucional-debug/pixeltether"
DIAG_DISCUSSION_CATEGORY = "diagnosticos"
DIAG_DISCUSSION_URL = "https://github.com/%s/discussions/new" % GITHUB_REPO
DIAG_URL_MAX_BYTES = 2300

HOST = "192.168.77.1"
GUEST = "192.168.77.2"
CLIENT = GUEST  # v0.5 name
PREFIX_LEN = 24
NETWORK = ipaddress.IPv4Network(HOST + "/" + str(PREFIX_LEN), strict=False)

# USB (gadget <-> host ethernet) uses its OWN /24 so it can never collide with a Wi-Fi Direct /
# hotspot link or with the addresses muOS' own USB "Device Link" may use. The address set is
# chosen to avoid the usual USB-gadget/tethering defaults (192.168.7.x, 192.168.42.x,
# 192.168.137.x, 192.168.0/1.x, 10.0.0.x). Host side (the console that sees the other's
# gadget) = .1, gadget side = .2. We only ever add OUR address to OUR interface and never touch
# an interface that already carries a foreign IPv4 address (see net_usb.py).
USB_HOST = "192.168.78.1"
USB_GUEST = "192.168.78.2"
USB_NETWORK = ipaddress.IPv4Network(USB_HOST + "/" + str(PREFIX_LEN), strict=False)
# Android Wi-Fi Direct group owner ("PixelTether Room"): 192.168.49.1, static client addresses
# 192.168.49.100..249/24 (no DHCP, no gateway, no DNS).
PHONE_HOST = "192.168.49.1"
PHONE_NETWORK = ipaddress.IPv4Network(PHONE_HOST + "/" + str(PREFIX_LEN), strict=False)
# The only subnets the broker may ever configure (set_ip) or route to.
ALLOWED_NETWORKS = (NETWORK, USB_NETWORK, PHONE_NETWORK)
# muOS Device Link (USB cable): firmware-owned interface with auto link-local addresses. These are
# accepted ONLY on that interface (see link_networks), never added to ALLOWED_NETWORKS.
MUOS_LINK_IFACE = "usblink0"
LINKLOCAL_NETWORK = ipaddress.IPv4Network("169.254.0.0/16")


def link_networks(iface, link_iface=MUOS_LINK_IFACE):
    """Networks a peer address may be in when routing via `iface` (link-local only on `link_iface`,
    the one interface muOS Device Link reported)."""
    if iface == link_iface:
        return (LINKLOCAL_NETWORK,)
    return ALLOWED_NETWORKS

# Defaults, see docs/PROTOCOL.md
DIAG_PORT = 47771       # UDP echo / heartbeat
GAMBATTE_PORT = 56400   # TCP
GAMBATTE_ID_PORT = 56401   # TCP, v0.8.1 identity side connection of the Gambatte core
BEACON_PORT = 47772     # UDP gpSP discovery + LAN beacons
SESSION_PORT = 47773    # TCP gpSP session
INPUT_PORT = 47774      # UDP gpSP inputs
SERVER_PORT = 47775     # TCP Android link server (PTH1 v2)

P2P_NAME_PREFIX = "PixelTether-"
PHONE_PREFIX = "DIRECT-PT-"
ECHO_PREFIX = b"PT1"
ECHO_LEN = 15           # 'PT1' + 4 byte seq + 8 random bytes


def port(name):
    """Return the port for name in (DIAG, BEACON, ...), honouring PT_PORT_<NAME>."""
    default = globals()[name + "_PORT"]
    try:
        return int(os.environ.get("PT_PORT_" + name, default))
    except ValueError:
        return default


def peer_port(name):
    """Port on the peer; tests may differ (PT_PEER_PORT_<NAME>)."""
    v = os.environ.get("PT_PEER_PORT_" + name)
    return int(v) if v else port(name)


def fnv1a32(data):
    """32-bit FNV-1a hash of `data` (bytes)."""
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def mac_bytes(mac):
    """6 raw bytes of "aa:bb:cc:dd:ee:ff", or None when it is not a usable unicast MAC."""
    import re
    if not isinstance(mac, str) or not re.fullmatch(r"[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}", mac):
        return None
    b = bytes(int(x, 16) for x in mac.split(":"))
    return None if b == bytes(6) else b


def peer_mac(mac):
    """The other end's MAC when it is derived from ours: same address, low bit of the last byte flipped.
    Our own USB gadget sets its dev_addr this way, so both consoles know both MACs of a link."""
    b = mac_bytes(mac)
    if b is None:
        return None
    return ":".join("%02x" % x for x in b[:5] + bytes([b[5] ^ 1]))


def usb_link_addresses(local_mac, peer_mac_):
    """Link-local addresses of an own USB link: N = FNV-1a32(lowMAC || highMAC) % 254 + 1, the lower
    MAC (byte-wise) gets 169.254.N.1, the other .2. Returns (local_ip, peer_ip) or None when a MAC
    is unusable (callers then fall back to the fixed 192.168.78.x pair)."""
    a, b = mac_bytes(local_mac), mac_bytes(peer_mac_)
    if a is None or b is None or a == b:
        return None
    n = fnv1a32(min(a, b) + max(a, b)) % 254 + 1
    mine, theirs = (1, 2) if a < b else (2, 1)
    return "169.254.%d.%d" % (n, mine), "169.254.%d.%d" % (n, theirs)


def _ip_num(s):
    try:
        return int(ipaddress.IPv4Address(s))
    except ValueError:
        return None


def muos_link_session(local_ip, peer_ip):
    """(session_id_hex, session_key_hex) a stock muOS Device Link peer's cores compute from the two link
    addresses alone (cores' pt_muos_link.h: no app session there, so the key is derived from the
    addresses: integrity against noise, not secrecy). The same bytes as the C code, including its
    prefix lengths (35 bytes each: the key prefix without the newline, the id prefix with it).
    None when an address is unusable."""
    import hashlib
    a, p = _ip_num(local_ip), _ip_num(peer_ip)
    if a is None or p is None or a == p:
        return None
    lo, hi = (local_ip, peer_ip) if a < p else (peer_ip, local_ip)
    tail = lo.encode() + b"\n" + hi.encode()
    key = hashlib.sha256(b"PixelTether muOS Device Link key v1\n"[:35] + tail).hexdigest()
    sid = hashlib.sha256(b"PixelTether muOS Device Link id v1\n"[:35] + tail).hexdigest()[:16]
    return sid, key


def pair_for_role(role, transport=None):
    """(local, peer) addresses for a role: GO/host -> .1, client/guest -> .2.

    transport "usb" uses the USB subnet, everything else the Wi-Fi Direct/hotspot subnet.
    """
    h, g = (USB_HOST, USB_GUEST) if transport == "usb" else (HOST, GUEST)
    if role in ("GO", "host"):
        return h, g
    if role in ("client", "guest"):
        return g, h
    raise ValueError("unknown role")


# Full port table (also in docs/PROTOCOL.md). gpSP/Gambatte ports belong to the cores.
PORT_TABLE = (
    ("DIAG", "UDP", DIAG_PORT, "linkd: control/pairing (PTC7), echo/probe (PT1, PTD1) -- peer only"),
    ("DIAG", "TCP", DIAG_PORT, "linkd: bulk diagnostic sink (rom/savestate pattern), peer only, after pairing"),
    ("GAMBATTE", "TCP", GAMBATTE_PORT, "Gambatte core Direct Link session"),
    ("GAMBATTE_ID", "TCP", GAMBATTE_ID_PORT, "Gambatte core identity exchange (v0.8.1, log only)"),
    ("BEACON", "UDP", BEACON_PORT, "gpSP discovery / LAN beacons"),
    ("SESSION", "TCP", SESSION_PORT, "gpSP core session"),
    ("INPUT", "UDP", INPUT_PORT, "gpSP core inputs"),
    ("SERVER", "TCP", SERVER_PORT, "Android link server (PTH1 v2)"),
)


def route_conflicts(routes, iface, network=None):
    """True when an explicit route outside `iface` overlaps `network` (default 192.168.77.0/24).

    Fail-closed, as in v0.5. `routes` is `ip -4 route show table all` output.
    """
    for line in routes.splitlines():
        parts = line.split()
        if not parts or parts[0] == "default":
            continue
        if "dev" in parts:
            idx = parts.index("dev")
            if idx + 1 < len(parts) and parts[idx + 1] == iface:
                continue
        prefix = parts[1] if parts[0] in ("local", "broadcast", "unreachable", "blackhole", "prohibit", "throw") and len(parts) > 1 else parts[0]
        try:
            net = ipaddress.IPv4Network(prefix, strict=False)
        except ValueError:
            continue
        if net.overlaps(network or NETWORK):
            return True
    return False


def make_probe(seq):
    return ECHO_PREFIX + (seq & 0xFFFFFFFF).to_bytes(4, "big") + os.urandom(8)


def is_probe(data):
    return len(data) == ECHO_LEN and data.startswith(ECHO_PREFIX)
