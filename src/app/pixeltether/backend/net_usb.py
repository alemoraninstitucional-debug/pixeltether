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
import ipaddress
import os
import re
import secrets
import shutil
import time
import types

import broker
import contract
import net_common as nc
import ptlog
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
    if os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_HOST_NET") in ("0", "1"):
        return os.environ["PT_HOST_NET"] == "1"          # test hook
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
    import net_muos
    net_muos.refuse_if_owned()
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
                hm = _rand_mac()
                _w(os.path.join(fn, "host_addr"), hm)
                _w(os.path.join(fn, "dev_addr"), contract.peer_mac(hm))   # derivable by the host side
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


def gadget_host_mac():
    """host_addr configured on our gadget's network function (the MAC the other console's interface
    gets), or None."""
    fdir = os.path.join(gadget_root(), GADGET, "functions")
    try:
        for n in sorted(os.listdir(fdir)):
            if n.split(".")[0] in FUNCS:
                m = _rd(os.path.join(fdir, n, "host_addr")).strip().lower()
                if contract.mac_bytes(m):
                    return m
    except OSError:
        pass
    return None


def is_usb_link_iface(iface):
    """A USB-ethernet host interface, the function interface of our own gadget, or the usblink0 TAP
    while our muOS-protocol bridge owns it."""
    import net_mulink
    if net_mulink.owns_iface(iface):
        return True
    if not nc.iface_exists(iface):
        return False
    if iface in host_ifaces():
        return True
    return iface == _function_ifname(os.path.join(gadget_root(), GADGET))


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


# ------------------------------------------------------------------ role choice (receive / transmit)
def _sys(*parts):
    return broker.sys_root() + "/" + "/".join(parts)


def role_switch():
    """(kind, path, receive_value, transmit_value) of the first usb role switch, or None."""
    found = broker.role_paths()
    return found[0] if found else None


def power_state(after_switch=False):
    """Is something already feeding power into the USB port? Read-only.
    {"readable": bool, "present": bool, "sources": [..]}. Sources: power_supply type USB* online=1,
    extcon USB/CHG lines, typec partner (typec only BEFORE switching: after we became host the other
    console legitimately shows up as a partner)."""
    readable, present, sources = False, False, []
    specific = False        # a signal that belongs to the OTG port itself (extcon USB/CHG, typec, a usb/otg/vbus supply)
    ps = _sys("class", "power_supply")
    try:
        names = sorted(os.listdir(ps))
    except OSError:
        names = []
    for n in names:
        if not _rd(os.path.join(ps, n, "type")).upper().startswith("USB"):
            continue
        online = _rd(os.path.join(ps, n, "online"))
        if online in ("0", "1"):
            readable = True
            if re.search(r"usb|otg|vbus", n.lower()):
                specific = True          # a charger / dc_det supply is the DC jack, not this port
            if online == "1":
                present = True
                sources.append("power_supply/" + n)
    ex = _sys("class", "extcon")
    try:
        names = sorted(os.listdir(ex))
    except OSError:
        names = []
    for n in names:
        txt = _rd(os.path.join(ex, n, "state"))
        vals = {}
        for line in txt.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip().upper()] = v.strip()
        usbish = {k: v for k, v in vals.items() if k in ("USB", "CHG", "USB-HOST") or k.startswith("USB")}
        if usbish:
            readable = True
            specific = True
            if any(usbish.get(k) == "1" for k in ("USB", "CHG")):
                present = True
                sources.append("extcon/" + n)
    tc = _sys("class", "typec")
    if os.path.isdir(tc):
        readable = True
        specific = True
        if not after_switch:
            try:
                partners = [n for n in os.listdir(tc) if n.endswith("-partner")]
            except OSError:
                partners = []
            if partners:
                present = True
                sources.append("typec/" + partners[0])
    return {"readable": readable, "present": present, "sources": sources, "specific": specific,
            "vbus_out": vbus_out()}


# ------------------------------------------------------------------ VBUS regulator (read-only)
VBUS_NAMES = ("otg_switch", "vcc_host", "otg-vbus", "otg_vbus", "usb_otg_vbus", "vcc5v0_otg", "vcc_otg")


def vbus_regulator():
    """The regulator gating VBUS on the OTG port, read-only: {"name", "enabled": True/False/None,
    "path"} or None. /sys/class/regulator/*/{name,state} are only ever READ, never written."""
    base = _sys("class", "regulator")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    best = None
    for n in names:
        nm = _rd(os.path.join(base, n, "name")).strip().lower()
        if nm in VBUS_NAMES:
            st = _rd(os.path.join(base, n, "state")).strip().lower()
            cand = {"name": nm, "enabled": True if st == "enabled" else False if st == "disabled" else None,
                    "path": os.path.join(base, n)}
            if best is None or nm == "otg_switch":
                best = cand
    return best


def vbus_out():
    """True / False / None: is VBUS being driven out of the port (regulator state only)."""
    r = vbus_regulator()
    return None if r is None else r["enabled"]


def _role_name():
    sw = role_switch()
    if not sw:
        return None, None
    v = broker.usb_role_read(sw[1])
    if v in ("host",):
        return "host", sw
    if v in ("device", "peripheral"):
        return "device", sw
    if v in ("none",):
        return "none", sw
    return None, sw


def usb_power():
    """Read-only, sysfs only (fast): {vbus_out, power_in, out_source, in_source, in_otg_specific, role}.
    vbus_out: regulator state, else role == host as a hint, else None. power_in is only true/false
    when the signal belongs to the OTG port; otherwise None."""
    role, sw = _role_name()
    reg = vbus_regulator()
    out, out_src = None, None
    if reg and reg["enabled"] is not None:
        out, out_src = reg["enabled"], reg["name"]
    elif role in ("host", "device"):
        out, out_src = role == "host", sw[1]
    st = power_state(after_switch=(out is True or role == "host"))
    inn, in_src = None, None
    if st["readable"] and st["specific"]:
        inn = bool(st["present"])
        in_src = st["sources"][0] if st["sources"] else None
    return {"vbus_out": out, "power_in": inn, "out_source": out_src, "in_source": in_src,
            "in_otg_specific": bool(st["specific"]), "role": role}


def both_powered(journal):
    """Both ports giving power: we drive VBUS out while power also arrives. Switch to the device role
    at once (journaled) and return True."""
    p = usb_power()
    if not (p["vbus_out"] is True and p["power_in"] is True):
        return False
    sw = role_switch()
    ptlog.log("usb both powered (%s in, %s out): switching to device role" % (p["in_source"], p["out_source"]))
    if sw:
        try:
            _set_role(types.SimpleNamespace(journal=journal), sw, sw[2])
        except PTError:
            ptlog.log_exc("both_powered role switch")
    return True


def power_off(journal):
    """`ptctl usb power-off`: device role (as RECEIVES, no link) so the port stops giving power."""
    import net_muos
    net_muos.refuse_if_owned()
    sw = role_switch()
    if not sw:
        raise PTError("msg.usb_unsupported", "no role control path (usb_role / otg_mode / musb / dwc)")
    mark = len(journal.ops)
    ns = types.SimpleNamespace(journal=journal, sleep=time.sleep)
    _set_role(ns, sw, sw[2])
    time.sleep(float(os.environ.get("PT_USB_ROLE_SETTLE", 1.0)))
    reg = vbus_regulator()
    if reg and reg["enabled"]:
        journal.undo_since(mark)
        raise PTError("msg.usb_vbus_stuck", "%s still enabled after the device role" % reg["name"])
    return usb_power()


def usb_roles():
    """caps block: which roles this console can take. receive: it has a device controller (the role
    switch, when there is one, is flipped); transmit: a role switch AND a readable power state."""
    import net_muos
    if net_muos.available():            # muOS Device Link picks the role itself: nothing to choose
        return {"receive": False, "transmit": False, "how": "muos-link", "vbus_out": None}
    sw = role_switch()
    ps = power_state()
    return {"receive": bool(gadget_capable()),
            "transmit": bool(sw and ps["readable"] and ps["specific"] and host_net_capable()),
            "how": sw[0] if sw else "none", "vbus_out": vbus_out()}


def check_transmit():
    """Preflight for TRANSMIT (nothing is changed): raises PTError msg.usb_cannot_transmit /
    msg.usb_power_incoming, else returns the role switch."""
    sw = role_switch()
    if not sw:
        raise PTError("msg.usb_cannot_transmit", "no role control path (usb_role / otg_mode / musb / dwc)")
    if broker.usb_role_read(sw[1]) is None:
        raise PTError("msg.usb_cannot_transmit", "current role unreadable (%s): cannot restore it later" % sw[1])
    st = power_state()
    if not st["readable"]:
        raise PTError("msg.usb_cannot_transmit", "USB power state cannot be read")
    if not st["specific"]:
        raise PTError("msg.usb_power_unknown",
                      "the only power signal (%s) is not specific to the OTG port" % (", ".join(st["sources"]) or "charger/dc_det"))
    if st["present"]:
        raise PTError("msg.usb_power_incoming", ", ".join(st["sources"]))
    return sw


def _set_role(ctx, sw, value):
    import net_muos
    net_muos.refuse_if_owned()
    prev = broker.usb_role_read(sw[1])
    ctx.journal.add("usb_role", path=sw[1], prev=prev, kind=sw[0])
    rc, out = broker.usb_role_write(sw[1], value)
    if rc:
        raise PTError("msg.usb_role_failed", "%s <- %s: %s" % (sw[1], value, out[:80]))


def _foreign_gadgets():
    """[(dir, udc)] of gadgets other than ours that currently hold a controller."""
    out = []
    try:
        names = sorted(os.listdir(gadget_root()))
    except OSError:
        return out
    for n in names:
        d = os.path.join(gadget_root(), n)
        if n != GADGET and os.path.isdir(d) and _rd(os.path.join(d, "UDC")):
            out.append((d, _rd(os.path.join(d, "UDC"))))
    return out


def _pause_foreign(ctx):
    import net_muos
    net_muos.refuse_if_owned()
    """muOS: usb_gadgetd may rebind its own gadget (adb/mtp). Freeze it (SIGSTOP, never kill) and
    release the controller from other gadgets; the journal gives both back on disconnect."""
    own = os.path.join(gadget_root(), GADGET)
    for pid in broker.find_procs("usb_gadgetd"):
        ctx.journal.add("proc_cont", pid=pid, name="usb_gadgetd")
        broker.proc_signal(pid, "usb_gadgetd", "STOP")
    for d, udc in _foreign_gadgets():
        ctx.journal.add("udc_foreign", gadget=d, udc=udc, ours=own)
        broker.usb_udc_write(d, "")


def prepare_receive(ctx):
    """RECEIVE: device role (when the port has a role switch), foreign gadgets paused."""
    import net_muos
    net_muos.refuse_if_owned()
    if not gadget_capable():
        raise PTError("msg.usb_unsupported", "gadget mode unavailable")
    sw = role_switch()
    if sw:
        mark = len(ctx.journal.ops)
        _set_role(ctx, sw, sw[2])
        reg = vbus_regulator()
        if reg and reg["enabled"]:
            ctx.sleep(float(os.environ.get("PT_USB_ROLE_SETTLE", 1.0)))
            reg = vbus_regulator()                       # re-read: the regulator may lag the role change
            if reg and reg["enabled"]:
                ctx.journal.undo_since(mark)             # put the previous role back
                raise PTError("msg.usb_vbus_stuck", "%s still enabled after the device role" % reg["name"])
    _pause_foreign(ctx)


def prepare_transmit(ctx):
    """TRANSMIT: refuse when power is present or cannot be read, switch to host, check again."""
    import net_muos
    net_muos.refuse_if_owned()
    if not host_net_capable():
        raise PTError("msg.usb_unsupported", "no usb ethernet host drivers")
    sw = check_transmit()
    mark = len(ctx.journal.ops)
    _set_role(ctx, sw, sw[3])
    ctx.sleep(float(os.environ.get("PT_USB_ROLE_SETTLE", 1.0)))
    st = power_state(after_switch=True)
    if st["present"]:
        ctx.journal.undo_since(mark)                      # put the original role back right away
        raise PTError("msg.usb_power_incoming", "after switching to host: " + ", ".join(st["sources"]))


# ------------------------------------------------------------------ setup
def _addresses(role, local_mac, peer_mac):
    """(local, peer, network): link-local 169.254.N.x derived from the two MACs (like muOS does);
    the fixed 192.168.78.x pair only when a MAC cannot be read."""
    got = contract.usb_link_addresses(local_mac, peer_mac)
    if got:
        return got[0], got[1], ipaddress.IPv4Network(got[0] + "/24", strict=False)
    local, peer = contract.pair_for_role(role, "usb")
    return local, peer, contract.USB_NETWORK


def _link(ctx, iface, role, local_mac=None, peer_mac=None, alive=None):
    local, peer, network = _addresses(role, local_mac, peer_mac)
    foreign = [a for a in broker.iface_ipv4s(iface) if a != local]
    if foreign:      # firmware-owned address (e.g. a native device link): leave it completely alone
        raise PTError("msg.route_conflict", "%s already has %s (left untouched)" % (iface, foreign[0]))
    ctx.journal.add("link_down", iface=iface)
    nc.netmgr_pause(ctx.journal, iface)
    nc.assign_ip(ctx.journal, iface, local, network=network, exclusive=True)
    link = {"transport": "usb", "role": role, "iface": iface, "local_ip": local, "peer_ip": peer,
            "peer_name": None}
    if alive:
        link["alive"] = alive
    link["guard"] = both_powered          # linkd calls it about once a second while the session runs
    return link


def _host_link(ctx, iface):
    own = nc.mac_of(iface)                      # the interface MAC is the gadget's host_addr
    return _link(ctx, iface, "host", own, contract.peer_mac(own) if own else None,
                 alive=lambda: nc.iface_exists(iface))


def _guest_link(ctx, iface):
    h = gadget_host_mac()
    return _link(ctx, iface, "guest", contract.peer_mac(h) if h else None, h,
                 alive=lambda: nc.iface_exists(iface) and gadget_state() == "configured")


def cable_seen(own):
    """True once something is plugged in: gadget state moved past 'not attached', or a USB
    ethernet host interface exists."""
    if gadget_state() not in ("", "not attached"):
        return True
    return bool(find_host_iface(exclude=own))


def wait_limit(hotplug):
    """Seconds to wait for a cable: PT_USB_TIMEOUT when set, else unlimited for the hot-plug daemon
    (the user picked an option and may plug in whenever) and 120 s for a one-shot call."""
    v = os.environ.get("PT_USB_TIMEOUT")
    if v:
        try:
            return float(v)
        except ValueError:
            pass
    return None if hotplug else 120.0


def setup(ctx, role=None, hotplug=False):
    """Wait for the cable and return the link. hotplug=True (linkd): wait without a time limit; the
    caller loops this after an unplug, so every plug event runs the TRANSMIT power check again before
    the host role is set (prepare_transmit) and on every poll afterwards."""
    role = role or "auto"
    if role not in ("auto", "host", "device", "receive", "transmit", "muos-link"):
        raise PTError("msg.bad_args", "usb role")
    import net_muos
    if role == "muos-link":              # muOS owns the cable: Device Link, no gadget / role switch
        return net_muos.setup(ctx, hotplug=hotplug)
    net_muos.refuse_if_owned()
    ctx.status(state="searching", message="msg.searching")
    mark = len(ctx.journal.ops)
    orig = role
    transmit = role == "transmit"

    def power_guard():
        """TRANSMIT: something feeding power into the port (a charger, the other console) means we must
        not stay host: the role is restored and the choice refused."""
        if transmit:
            st = power_state(after_switch=True)
            if st["present"]:
                ctx.journal.undo_since(mark)
                raise PTError("msg.usb_power_incoming", "plugged in: " + ", ".join(st["sources"]))

    if role == "receive":                  # this console RECEIVES power: device role + our gadget
        prepare_receive(ctx)
        role = "device"
    elif role == "transmit":               # this console TRANSMITS (gives power): host role
        prepare_transmit(ctx)
        role = "host"
    side = {"receive": "device", "device": "device", "transmit": "host", "host": "host"}.get(orig)
    if side and not net_muos.is_muos():
        import net_mulink
        if net_mulink.usable(side):      # 1st choice: the muOS Device Link protocol (talks to stock muOS)

            def tick():
                power_guard()
                if both_powered(ctx.journal):
                    ctx.status(usb_warning="msg.usb_both_powered")
            return net_mulink.setup(ctx, side, hotplug, tick)
    own = None
    if role in ("auto", "host"):
        h = find_host_iface()
        if h:
            power_guard()
            return _host_link(ctx, h)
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
    limit = wait_limit(hotplug)
    end = None if limit is None else time.monotonic() + limit
    poll = float(os.environ.get("PT_USB_POLL", 1.0)) if os.environ.get("PT_ALLOW_TEST") == "1" else 1.0
    waiting = False
    while end is None or time.monotonic() < end:
        ctx.check()
        power_guard()
        if both_powered(ctx.journal):
            ctx.status(usb_warning="msg.usb_both_powered")
        if not waiting and not cable_seen(own):
            waiting = True
            ctx.status(state="waiting_usb", message="msg.waiting_usb")
        elif waiting and cable_seen(own):
            waiting = False
            ctx.status(state="connecting", message="msg.connecting")
        if role in ("auto", "host"):
            h = find_host_iface(exclude=own)
            if h:
                power_guard()
                return _host_link(ctx, h)
        if own and nc.iface_exists(own) and gadget_state() == "configured":
            return _guest_link(ctx, own)
        ctx.sleep(poll)
    raise PTError("msg.peer_not_found", "no USB peer (cable / OTG role?)")
