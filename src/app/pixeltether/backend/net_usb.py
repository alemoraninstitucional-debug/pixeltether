"""USB-C networking between two consoles.

Device side: a configfs (libcomposite) gadget exposing ONE ethernet function (NCM, ECM as
fallback) -> usb0. Host side: the other console enumerates it and gets a cdc_ncm/cdc_ether
interface (enx*/usb*).

DESIGN CHOICE (BLOCKERS B4: repeated USB-C gadget sessions froze the H700 on NextUI): the
gadget is created ONCE and KEPT across sessions. `disconnect` removes our IP address and
brings the interface down, but does not unbind/remove the gadget. Only the explicit
`ptctl usb release` removes it (reboot also does). Nothing is modprobed persistently and no
boot configuration is touched; at most `modprobe libcomposite` and mounting configfs are done
at runtime, only when creating the gadget.

Role mapping: USB host side = network host (192.168.78.1), gadget side = guest (.2).

SUBNET CHOICE (v0.7): USB uses 192.168.78.0/24 (contract.USB_NETWORK), distinct from the Wi-Fi
Direct / hotspot subnet 192.168.77.0/24 so both links can exist side by side without route
overlap. It also avoids the usual USB-gadget/tethering defaults (192.168.7.x, 192.168.42.x,
192.168.137.x, 192.168.0/1.x). muOS's own native USB "Device Link" addresses are NOT known to
this module (unverified): instead of guessing, we never touch an interface that already has an
IPv4 address of its own (assign_ip(..., exclusive=True)) and we refuse if any route already
overlaps our /24 (fail closed). Our address is only ever added to OUR gadget interface or to the
cdc_* interface we detected, and removed again on disconnect.

State "waiting_usb" (message msg.waiting_usb, "Waiting for USB connection...") is reported
from the moment the gadget/host side is ready until a cable/link is detected.
"""
import glob
import os
import secrets
import shutil
import time

import broker
import contract
import net_common as nc
from net_common import PTError

GADGET = "pixeltether"
HOST_DRIVERS = ("cdc_ncm", "cdc_ether", "rndis_host", "cdc_eem")
FUNCS = ("ncm", "ecm")


def configfs():
    return os.environ.get("PT_CONFIGFS") or "/sys/kernel/config"


def udc_dir():
    return os.environ.get("PT_UDC_DIR") or "/sys/class/udc"


def udcs():
    try:
        return sorted(os.listdir(udc_dir()))
    except OSError:
        return []


def gadget_root():
    return os.path.join(configfs(), "usb_gadget")


def gadget_capable():
    if not udcs():
        return False
    if os.path.isdir(gadget_root()):
        return os.access(gadget_root(), os.W_OK)
    # configfs/libcomposite not loaded yet: possible if the module exists (loaded at runtime only)
    return bool(glob.glob("/lib/modules/*/kernel/drivers/usb/gadget/libcomposite.ko*")
                or os.path.isdir("/sys/module/libcomposite"))


def host_net_capable():
    mods = ("cdc_ncm", "cdc_ether", "rndis_host")
    if any(os.path.isdir("/sys/module/" + m) for m in mods):
        return True
    return bool(glob.glob("/lib/modules/*/kernel/drivers/net/usb/cdc_ncm.ko*")
                or glob.glob("/lib/modules/*/kernel/drivers/net/usb/cdc_ether.ko*"))


def libcomposite_available():
    return bool(os.path.isdir("/sys/module/libcomposite")
                or glob.glob("/lib/modules/*/kernel/drivers/usb/gadget/libcomposite.ko*"))


def host_ifaces():
    """All USB-ethernet host interfaces currently present."""
    out, base = [], nc.sysfs_net()
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for n in names:
        try:
            drv = os.path.basename(os.path.realpath(os.path.join(base, n, "device", "driver")))
        except OSError:
            continue
        if drv in HOST_DRIVERS:
            out.append(n)
    return out


def gadget_unsupported_reason():
    """None when gadget mode looks possible, else a short machine-readable reason."""
    if not udcs():
        return "no_udc"
    if os.path.isdir(gadget_root()):
        return None if os.access(gadget_root(), os.W_OK) else "configfs_not_writable"
    return None if libcomposite_available() else "no_configfs_or_libcomposite"


def usb_detect():
    """What this console can do over USB (read-only). Never changes anything."""
    reason = gadget_unsupported_reason()
    return {"udc": udcs(), "udc_state": gadget_state() or None, "gadget": reason is None,
            "gadget_reason": reason, "gadget_exists": os.path.isdir(os.path.join(gadget_root(), GADGET)),
            "host_adapters": host_ifaces(), "host_net": host_net_capable()}


def find_host_iface(exclude=None):
    """Interface created by a cdc_ncm/cdc_ether/rndis_host driver (other console's gadget)."""
    base = nc.sysfs_net()
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    for n in names:
        if n == exclude:
            continue
        try:
            drv = os.path.basename(os.path.realpath(os.path.join(base, n, "device", "driver")))
        except OSError:
            continue
        if drv in HOST_DRIVERS:
            return n
    return None


# ------------------------------------------------------------------ gadget
def _w(path, text):
    with open(path, "w") as f:
        f.write(text)


def _rd(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def _rmdir(path):
    try:
        os.rmdir(path)
    except OSError:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)  # only reached on a fake (non-configfs) tree


def _teardown(g):
    """Unbind and remove the gadget directory tree (reverse creation order)."""
    if not os.path.isdir(g):
        return
    try:
        _w(os.path.join(g, "UDC"), "\n")
    except OSError:
        pass
    cfg = os.path.join(g, "configs", "c.1")
    if os.path.isdir(cfg):
        for n in os.listdir(cfg):
            p = os.path.join(cfg, n)
            if os.path.islink(p):
                os.unlink(p)
        s = os.path.join(cfg, "strings", "0x409")
        if os.path.isdir(s):
            _rmdir(s)
        _rmdir(cfg)
    fdir = os.path.join(g, "functions")
    if os.path.isdir(fdir):
        for n in os.listdir(fdir):
            _rmdir(os.path.join(fdir, n))
    s = os.path.join(g, "strings", "0x409")
    if os.path.isdir(s):
        _rmdir(s)
    _rmdir(g)


def _rand_mac():
    b = bytearray(secrets.token_bytes(6))
    b[0] = (b[0] | 0x02) & 0xFE  # locally administered, unicast
    return ":".join("%02x" % x for x in b)


def _function_ifname(g):
    fdir = os.path.join(g, "functions")
    try:
        for n in sorted(os.listdir(fdir)):
            if n.split(".")[0] in FUNCS:
                return _rd(os.path.join(fdir, n, "ifname")) or "usb0"
    except OSError:
        pass
    return None


def _bind(g):
    if _rd(os.path.join(g, "UDC")):
        return
    last = None
    for u in udcs():
        try:
            _w(os.path.join(g, "UDC"), u)
            return
        except OSError as e:
            last = e
    raise PTError("msg.usb_busy", "cannot bind UDC: %s" % last)


def ensure_gadget():
    """Create the gadget once; reuse it afterwards. Returns (ifname, created)."""
    if not udcs():
        raise PTError("msg.usb_unsupported", "gadget mode unsupported: no_udc (no USB device controller)")
    root = gadget_root()
    if not os.path.isdir(root):
        # runtime-only: load libcomposite and mount configfs if missing (nothing persistent)
        try:
            broker.usb_prepare_configfs(configfs())
        except broker.BrokerError as e:
            raise PTError("msg.usb_unsupported", e.detail)
        if not os.path.isdir(root):
            raise PTError("msg.usb_unsupported", "configfs usb_gadget missing")
    g = os.path.join(root, GADGET)
    if os.path.isdir(g):
        ifn = _function_ifname(g)
        if ifn:
            _bind(g)
            return ifn, False
        _teardown(g)  # broken leftover of an earlier attempt
    created_ok = False
    try:
        os.makedirs(g)
        _w(os.path.join(g, "idVendor"), "0x1d6b")      # Linux Foundation (generic composite)
        _w(os.path.join(g, "idProduct"), "0x0104")
        _w(os.path.join(g, "bcdUSB"), "0x0200")
        os.makedirs(os.path.join(g, "strings", "0x409"))
        _w(os.path.join(g, "strings", "0x409", "serialnumber"), "pixeltether")
        _w(os.path.join(g, "strings", "0x409", "manufacturer"), "PixelTether")
        _w(os.path.join(g, "strings", "0x409", "product"), "PixelTether Link")
        cfg = os.path.join(g, "configs", "c.1")
        os.makedirs(os.path.join(cfg, "strings", "0x409"))
        _w(os.path.join(cfg, "strings", "0x409", "configuration"), "PixelTether network")
        _w(os.path.join(cfg, "MaxPower"), "100")
        err = None
        for kind in FUNCS:
            fn = os.path.join(g, "functions", kind + ".usb0")
            try:
                os.makedirs(fn)
                _w(os.path.join(fn, "host_addr"), _rand_mac())
                _w(os.path.join(fn, "dev_addr"), _rand_mac())
                os.symlink(fn, os.path.join(cfg, kind + ".usb0"))
                err = None
                break
            except OSError as e:
                err = e
                if os.path.isdir(fn):
                    _rmdir(fn)
        if err:
            raise PTError("msg.usb_unsupported", "no ncm/ecm function: %s" % err)
        _bind(g)
        created_ok = True
    except PTError:
        raise
    except OSError as e:
        raise PTError("msg.usb_unsupported", "configfs: %s" % e)
    finally:
        if not created_ok:
            _teardown(g)
    return _function_ifname(g) or "usb0", True


def release_gadget():
    """Explicit user action: unbind and remove the gadget. Returns True if one was removed."""
    g = os.path.join(gadget_root(), GADGET)
    if not os.path.isdir(g):
        return False
    _teardown(g)
    return not os.path.isdir(g)


def gadget_state():
    """'configured' when the other console enumerated us."""
    for u in udcs():
        s = _rd(os.path.join(udc_dir(), u, "state"))
        if s:
            return s
    return ""


# ------------------------------------------------------------------ setup
def _link(ctx, iface, role):
    local, peer = contract.pair_for_role(role, "usb")
    foreign = [a for a in broker.iface_ipv4s(iface) if a != local]
    if foreign:      # firmware-owned address (e.g. a native device link): leave it completely alone
        raise PTError("msg.route_conflict", "%s already has %s (left untouched)" % (iface, foreign[0]))
    ctx.journal.add("link_down", iface=iface)
    nc.netmgr_pause(ctx.journal, iface)
    nc.assign_ip(ctx.journal, iface, local, network=contract.USB_NETWORK, exclusive=True)
    return {"transport": "usb", "role": role, "iface": iface, "local_ip": local, "peer_ip": peer,
            "peer_name": None}


def cable_seen(own):
    """True once something is plugged in: gadget state moved past 'not attached', or a USB
    ethernet host interface exists."""
    if gadget_state() not in ("", "not attached"):
        return True
    return bool(find_host_iface(exclude=own))


def setup(ctx, role=None):
    role = role or "auto"
    if role not in ("auto", "host", "device"):
        raise PTError("msg.bad_args", "usb role")
    ctx.status(state="searching", message="msg.searching")
    own = None
    if role in ("auto", "host"):
        h = find_host_iface()
        if h:
            return _link(ctx, h, "host")
    can_gadget = gadget_capable()
    if role == "device" and not can_gadget:
        raise PTError("msg.usb_unsupported", "gadget mode unavailable")
    if role == "host" and not host_net_capable():
        raise PTError("msg.usb_unsupported", "no usb ethernet host drivers")
    if role == "auto" and not can_gadget and not host_net_capable():
        raise PTError("msg.usb_unsupported", "neither gadget nor host drivers")
    if role != "host" and can_gadget:
        own, _created = ensure_gadget()
        deadline_wait = time.monotonic() + 3
        while not nc.iface_exists(own) and time.monotonic() < deadline_wait:
            ctx.sleep(0.2)
    end = time.monotonic() + float(os.environ.get("PT_USB_TIMEOUT", 120))
    waiting = False
    while time.monotonic() < end:
        ctx.check()
        if not waiting and not cable_seen(own):
            waiting = True
            ctx.status(state="waiting_usb", message="msg.waiting_usb")
        elif waiting and cable_seen(own):
            waiting = False
            ctx.status(state="connecting", message="msg.connecting")
        if role in ("auto", "host"):
            h = find_host_iface(exclude=own)
            if h:
                return _link(ctx, h, "host")
        if own and nc.iface_exists(own) and gadget_state() == "configured":
            return _link(ctx, own, "guest")
        ctx.sleep(1.0)
    raise PTError("msg.peer_not_found", "no USB peer (cable / OTG role?)")
