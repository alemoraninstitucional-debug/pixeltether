"""muOS Device Link (USB cable) transport.

On muOS the firmware owns the USB cable: Config > Connectivity > Device Link > "USB Cable" runs the
"mulink" service, which picks the power/host role itself, brings up `usblink0` with an automatic
169.254.x.x link-local address and writes its state to /run/muos/network/link (status=paired|waiting|unplugged|absent, cable=off|waiting|device|host|failed|unsupported, interface, address, peer_address). While it is enabled muOS pauses ADB/MTP.

So on muOS "USB Direct" does NOT use our gadget / role switching: this module only READS those
files (it never writes a muOS setting, never touches the gadget), waits for the link, then finds
the other console on `usblink0` with the LAN beacon discovery pinned to that interface.

Test hooks (PT_ALLOW_TEST=1 only): PT_MUOS_ROOT (prefix of the /run/muos and /opt/muos paths),
PT_MUOS_BIND (address the sockets bind to), PT_MUOS_NET (accepted peer network).
"""
import ipaddress
import os
import re
import time

import contract
import net_common as nc
from net_common import PTError

IFACE = contract.MUOS_LINK_IFACE
STATUS_FILE = "/run/muos/network/link"
SETTING_FILE = "/opt/muos/config/settings/network/usb_cable"
STATUS_DIR = "/run/muos/network"
CABLE_VALUES = ("off", "waiting", "device", "host", "failed", "unsupported")
LINK_NET = contract.LINKLOCAL_NETWORK
BEACON_TARGET = "169.254.255.255"


def _test():
    return os.environ.get("PT_ALLOW_TEST") == "1"


def _p(path):
    root = os.environ.get("PT_MUOS_ROOT") if _test() else None
    return (root.rstrip("/") + path) if root else path


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def status_values():
    """key=value pairs of /run/muos/network/link ({} when the file is missing)."""
    txt = _read(_p(STATUS_FILE))
    out = {}
    for line in (txt or "").splitlines():
        k, sep, v = line.partition("=")
        if sep:
            out[k.strip()] = v.strip().strip("\"'")
    return out


def cable_status():
    """The `cable=` value, or None when missing / not one of the known values."""
    v = status_values().get("cable")
    return v if v in CABLE_VALUES else None


def enabled():
    return (_read(_p(SETTING_FILE)) or "").strip() == "1"


def link_iface():
    """The interface muOS reports (`interface=`), else usblink0. "-" means no carrier; only valid
    interface names count."""
    v = status_values().get("interface", "")
    ok = re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", v or "") and v not in (".", "..", "-")
    return v if ok else IFACE


def link_status():
    v = status_values().get("status")
    return v if v in ("paired", "waiting", "unplugged", "absent") else None


def owns_usb():
    """muOS Device Link owns the USB controller: our own USB code must not run at all."""
    if not is_muos():
        return False
    if enabled():
        return True
    import net_usb
    if os.path.exists(os.path.join(net_usb.gadget_root(), "mulink")):
        return True
    return cable_status() not in (None, "off", "unsupported")


def refuse_if_owned():
    if owns_usb():
        raise PTError("msg.muos_link_active", "muOS Device Link owns the USB port: use --role muos-link")


def is_muos():
    return nc.firmware_id() == "muos"


def available():
    return is_muos() and (os.path.exists(_p(STATUS_FILE)) or os.path.exists(_p(SETTING_FILE)))


def caps():
    """caps block usb_muos_link: {"available","enabled","cable","iface"}."""
    av = available()
    ifc = link_iface()
    return {"available": av, "enabled": bool(av and enabled()), "cable": cable_status() if av else None,
            "iface": ifc if av and nc.iface_exists(ifc) else None}


def link_local_ipv4(iface=None):
    """Our 169.254.x.x address on the link interface, or None."""
    import broker
    try:
        addrs = broker.iface_ipv4s(iface or link_iface())
    except broker.BrokerError:
        return None
    for a in addrs:
        try:
            if ipaddress.IPv4Address(a) in LINK_NET:
                return a
        except ValueError:
            pass
    return None


def _addr(v):
    v = (v or "").split("/")[0].strip()
    try:
        return v if ipaddress.IPv4Address(v) in LINK_NET else None
    except ValueError:
        return None


def preflight():
    """Checks that need no waiting (nothing is changed). Raises PTError."""
    if not available():
        raise PTError("msg.usb_unsupported", "muOS Device Link not present")
    if not enabled():
        raise PTError("msg.muos_link_disabled", "Config > Connectivity > Device Link > USB Cable is off")
    if cable_status() == "unsupported":
        raise PTError("msg.muos_link_unsupported", "mulink reports cable=unsupported")


def wait_link(ctx, hotplug=False):
    """Block until mulink reports a link (cable host|device, status paired when it says so) on an
    interface that really holds a 169.254.x.x address. Returns (iface, local, peer-or-None).
    hotplug=True waits without a time limit (PT_USB_TIMEOUT still applies in tests)."""
    import net_usb
    limit = net_usb.wait_limit(hotplug)
    end = None if limit is None else time.monotonic() + limit
    waiting = False
    while end is None or time.monotonic() < end:
        ctx.check()
        cable = cable_status()
        if cable == "unsupported":
            raise PTError("msg.muos_link_unsupported", "cable=unsupported")
        if cable == "failed":
            raise PTError("msg.muos_link_failed", "cable=failed")
        if not enabled():
            raise PTError("msg.muos_link_disabled", "USB Cable was switched off")
        ifc = link_iface()
        st = link_status()
        if cable in ("host", "device") and st in (None, "paired") and nc.iface_exists(ifc):
            vals = status_values()
            local = _addr(vals.get("address"))
            have = link_local_ipv4(ifc)
            if local is None or (have and have != local):
                local = have
            if local and have == local:
                return ifc, local, _addr(vals.get("peer_address"))
        if not waiting:
            waiting = True
            ctx.status(state="waiting_usb", message="msg.waiting_usb")
        ctx.sleep(0.5 if _test() else 1.0)
    raise PTError("msg.peer_not_found", "muOS Device Link never came up (cable=%s)" % cable_status())


def _accept(ip):
    net = LINK_NET
    if _test() and os.environ.get("PT_MUOS_NET"):
        net = ipaddress.IPv4Network(os.environ["PT_MUOS_NET"])
    try:
        return ipaddress.IPv4Address(ip) in net
    except ValueError:
        return False


def alive(iface):
    """Is the cable link still up (for the hot-plug loop)?"""
    return nc.iface_exists(iface) and cable_status() in ("host", "device") and link_status() in (None, "paired")


def setup(ctx, hotplug=False):
    """USB Direct through muOS Device Link. Nothing of muOS is written or changed."""
    ctx.status(state="searching", message="msg.searching")
    preflight()
    iface, local, peer = wait_link(ctx, hotplug)
    ctx.status(state="connecting", message="msg.connecting")
    extra = {"transport": "usb", "usb_via": "muos-link", "alive": lambda: alive(iface)}
    bind = os.environ.get("PT_MUOS_BIND") if _test() else None
    if peer:
        nc.validate_route(iface, local, peer)
        # mulink already paired both consoles: addresses come straight from its status file
        ctx.echo.iface = iface
        ctx.echo.open(bind or local)
        link = {"role": "host" if ipaddress.ip_address(local) > ipaddress.ip_address(peer) else "guest",
                "iface": iface, "local_ip": local, "peer_ip": peer, "peer_name": None}
        link.update(extra)
        return link
    import net_lan
    return net_lan.run(ctx, local, iface, peer_ip=None, target=BEACON_TARGET,
                       accept=_accept, bind_ip=bind, extra=extra)
