"""USB-C networking between two consoles.

Device side: a configfs (libcomposite) gadget exposing ONE ethernet function (NCM, ECM as
fallback) -> usb0. Host side: the other console enumerates it and gets a cdc_ncm/cdc_ether
interface (enx*/usb*).

DESIGN CHOICE (reports from other projects: repeated USB-C gadget sessions froze the H700 on NextUI): the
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
FALLBACK_KEYS = ("msg.usb_unsupported", "msg.usb_busy", "msg.internal")   # a mulink fault: try ECM/NCM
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


def lib_modules():
    if os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_LIB_MODULES"):
        return os.environ["PT_LIB_MODULES"]                       # test hook
    return "/lib/modules"


def gadget_modules_dir():
    """/lib/modules/<release>/kernel/drivers/usb/gadget, or None when the kernel ships no gadget modules
    (everything built in, as on the Miyoo Flip's Rockchip BSP kernel)."""
    rel = os.environ.get("PT_KERNEL_RELEASE") if os.environ.get("PT_ALLOW_TEST") == "1" else None
    d = os.path.join(lib_modules(), rel or os.uname().release, "kernel/drivers/usb/gadget")
    return d if os.path.isdir(d) else None


def _builtin(module):
    """Listed in modules.builtin of the running kernel: nothing to load."""
    rel = os.environ.get("PT_KERNEL_RELEASE") if os.environ.get("PT_ALLOW_TEST") == "1" else None
    try:
        with open(os.path.join(lib_modules(), rel or os.uname().release, "modules.builtin")) as f:
            return any(os.path.basename(line.strip()) == module + ".ko" for line in f)
    except OSError:
        return False


def libcomposite_possible():
    """libcomposite loaded or loadable, or built into the kernel (config.gz says y/m)."""
    if libcomposite_available():
        return True
    import usbprobe
    cfg = usbprobe.kernel_config()
    return cfg is not None and (usbprobe.kernel_has(cfg, "USB_LIBCOMPOSITE") or usbprobe.kernel_has(cfg, "USB_CONFIGFS"))


def _udc_memory():
    return os.path.join(nc.state_dir(), "udc_seen.json")


def remember_udcs():
    """Note the UDC names seen now: a dwc3 / Rockchip OTG controller lists its UDC only while it is in the
    device role, so caps taken in the host role must still know the port can receive."""
    u = udcs()
    if not u:
        return
    try:
        d = nc.read_json(_udc_memory())
        if isinstance(d, dict) and d.get("udcs") == u:
            return
        nc.ensure_state_dir()
        nc.write_json_atomic(_udc_memory(), {"udcs": u, "t": time.time()}, 0o644)
    except (OSError, ValueError, TypeError):
        pass


def remembered_udcs():
    d = nc.read_json(_udc_memory())
    return [x for x in d.get("udcs", []) if isinstance(x, str)] if isinstance(d, dict) else []


def udc_possible():
    """(ok, why): a UDC is listed now, or the device role can bring one back (seen earlier in this boot, or
    the port has a role control: an OTG controller in the host role hides its UDC)."""
    u = udcs()
    if u:
        remember_udcs()
        return True, "listed: %s" % ",".join(u)
    seen = remembered_udcs()
    if seen:
        return True, "not listed now (host role?); seen earlier: %s" % ",".join(seen)
    if broker.role_paths():
        return True, "not listed now; the role control can switch the port to the device role"
    drv = udc_drivers()
    if drv:
        return True, "not listed now; device-capable controller driver bound: %s" % ",".join(drv)
    return False, "no UDC and no role control"


UDC_DRIVERS = ("dwc3", "dwc2", "musb-hdrc", "sunxi_usb_udc", "fusb300_udc")


def udc_drivers():
    """Device-capable USB controller drivers with a device bound (/sys/bus/platform/drivers/<drv>/<dev>):
    a dual-role controller whose UDC appears only in the device role."""
    out = []
    for d in UDC_DRIVERS:
        base = os.path.join(broker.sys_root(), "bus", "platform", "drivers", d)
        try:
            if any(os.path.islink(os.path.join(base, n)) for n in os.listdir(base)):
                out.append(d)
        except OSError:
            pass
    return out


def gadget_possible():
    """gadget_capable() for the DEVICE role: true too while the port is in the host role and its UDC is
    hidden, when switching the role can bring it back. Used by the caps, never to bind."""
    if gadget_capable():
        return True
    if udcs() or not udc_possible()[0]:
        return False
    if os.path.isdir(gadget_root()):
        return os.access(gadget_root(), os.W_OK)
    return broker.fs_type_present("configfs") and libcomposite_possible()


def gadget_capable():
    if not udcs():
        return False
    if os.path.isdir(gadget_root()):
        return os.access(gadget_root(), os.W_OK)
    # configfs not mounted yet and/or libcomposite not loaded: possible when the kernel has the configfs
    # filesystem and libcomposite (module or built in); both are set up at runtime only
    return broker.fs_type_present("configfs") and libcomposite_possible()


def host_net_capable():
    if os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_HOST_NET") in ("0", "1"):
        return os.environ["PT_HOST_NET"] == "1"          # test hook
    mods = ("cdc_ncm", "cdc_ether", "rndis_host")
    if any(os.path.isdir(broker.sys_root() + "/module/" + m) for m in mods):
        return True
    import usbprobe                         # built in: no module directory, the kernel config says so
    cfg = usbprobe.kernel_config()
    if cfg and (usbprobe.kernel_has(cfg, "USB_NET_CDCETHER") or usbprobe.kernel_has(cfg, "USB_NET_CDC_NCM")):
        return True
    return bool(glob.glob(lib_modules() + "/*/kernel/drivers/net/usb/cdc_ncm.ko*")
                or glob.glob(lib_modules() + "/*/kernel/drivers/net/usb/cdc_ether.ko*"))


def libcomposite_available():
    return bool(os.path.isdir(broker.sys_root() + "/module/libcomposite")
                or glob.glob(lib_modules() + "/*/kernel/drivers/usb/gadget/libcomposite.ko*"))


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


# ------------------------------------------------------------------ gadget support (prepare + diagnose)
def kernel_lacks_configfs():
    """True only when /proc/config.gz is readable AND says USB_CONFIGFS is neither y nor m."""
    import usbprobe
    cfg = usbprobe.kernel_config()
    return cfg is not None and not usbprobe.kernel_has(cfg, "USB_CONFIGFS")


def configfs_mounted():
    try:
        return broker.configfs_mounted(configfs())
    except broker.BrokerError:
        return False


NET_GADGET_SYMS = ("USB_CONFIGFS_ECM", "USB_CONFIGFS_NCM", "USB_CONFIGFS_RNDIS", "USB_CONFIGFS_EEM",
                   "USB_CONFIGFS_ECM_SUBSET")


def kernel_lacks_net_gadget():
    """True only when /proc/config.gz is readable AND has none of ECM/NCM/RNDIS/EEM/ECM_SUBSET (y or m)."""
    import usbprobe
    cfg = usbprobe.kernel_config()
    if cfg is None:
        return False
    if any(usbprobe.kernel_has(cfg, s) for s in NET_GADGET_SYMS):
        return False
    # the function drivers themselves (USB_F_ECM ...), a loaded usb_f_* module or a module file
    return not [f for f in usbprobe.net_functions(cfg) if f != "fs"]


def net_gadget_detail():
    """None when the kernel has a network gadget function; else the exact detail the UI knows (with TUN
    named when mulink's TAP is impossible too: then no cable link as a device exists at all)."""
    if not kernel_lacks_net_gadget():
        return None
    import net_mulink
    if net_mulink.tun_possible():
        return "kernel lacks network gadget functions (ECM/NCM/RNDIS)"
    return "kernel lacks network gadget functions (ECM/NCM/RNDIS) and TUN"


def _mulink_device():
    try:
        import net_mulink
        return bool(net_mulink.caps().get("device"))
    except Exception:
        return False


def _relay_caps():
    try:
        import net_usbrelay
        return net_usbrelay.caps()
    except Exception:
        ptlog.log_exc("usb relay caps")
        return {"device": False, "host": False, "missing": ["error"]}


def ffs_device_possible():
    """A FunctionFS gadget of ours can carry the link: the TAP Device Link (needs TUN) or the relay."""
    return _mulink_device() or bool(_relay_caps().get("device"))


def ffs_host_possible():
    """As USB host we can drive a FunctionFS peer through usbfs: TAP Device Link or the relay."""
    try:
        import net_mulink
        m = bool(net_mulink.caps().get("host"))
    except Exception:
        m = False
    return m or bool(_relay_caps().get("host"))


def host_link_capable():
    """TRANSMIT is possible at all: ECM/NCM host drivers, or usbfs (Device Link / relay)."""
    return bool(host_net_capable() or ffs_host_possible())


def gadget_missing_detail():
    """What is missing for gadget mode, as one of the exact details the UI knows:
    "kernel lacks USB_CONFIGFS", "no configfs", "no libcomposite", "no UDC after device role",
    "kernel lacks network gadget functions (ECM/NCM/RNDIS)[ and TUN]"."""
    if kernel_lacks_configfs():
        return "kernel lacks USB_CONFIGFS"
    if not (configfs_mounted() or os.path.isdir(gadget_root())):
        return "no configfs"
    if not (os.path.isdir(gadget_root()) or libcomposite_possible()):
        return "no libcomposite"
    if not udcs():
        return "no UDC after device role"
    return net_gadget_detail() or "no configfs"     # usb_gadget present but not writable / no function to use


def gadget_unavailable_detail():
    """Read-only. None when gadget mode works now OR can still be brought up by the runtime preparation
    of ensure_gadget_support (configfs mount, modprobe, device role); else the precise detail."""
    if gadget_capable():
        nd = net_gadget_detail()                # controller and configfs fine, but no network function at all
        return nd if nd and not ffs_device_possible() else None
    if kernel_lacks_configfs():
        return "kernel lacks USB_CONFIGFS"
    if udcs() or broker.role_paths():     # a controller exists, or a role switch may make it appear
        return None
    return gadget_missing_detail()


def _device_role_for_udc(ctx):
    """No UDC listed: dwc3 / rockchip OTG controllers often expose it only in device mode. Set the
    device role FIRST (journaled, the existing role code), wait up to 2 s for /sys/class/udc, and put
    the role back when nothing appeared. True when a UDC is there."""
    wait = float(os.environ.get("PT_USB_UDC_WAIT", 2.0)) if os.environ.get("PT_ALLOW_TEST") == "1" else 2.0
    sleep = getattr(ctx, "sleep", time.sleep)
    for sw in broker.role_paths():
        if broker.usb_role_read(sw[1]) in ("device", "peripheral"):
            continue                       # already there: the UDC is missing for another reason
        mark = len(ctx.journal.ops)
        try:
            _set_role(ctx, sw, sw[2])
        except PTError:
            ctx.journal.undo_since(mark)
            continue
        end = time.monotonic() + wait
        while not udcs() and time.monotonic() < end:
            sleep(0.1)
        if udcs():
            return True
        ctx.journal.undo_since(mark)
    return bool(udcs())


def ensure_gadget_support(ctx):
    """Try harder before giving up on gadget mode (every step through the broker's closed ops):
    a) mount configfs if it is not mounted (journaled; unmounted again on restore only because we
    mounted it), b) modprobe libcomposite + the usb_f_* functions (failures ignored), c) no UDC but a
    role switch: device role first, wait up to 2 s. Returns None when gadget mode is possible, else
    the precise detail (what was missing); then everything changed here is undone."""
    ready = lambda: gadget_capable() and os.path.isdir(gadget_root())        # noqa: E731
    if ready():
        return None
    mark = len(ctx.journal.ops)
    cf = configfs()
    try:
        if not os.path.isdir(gadget_root()) and not configfs_mounted() and broker.configfs_mount(cf):
            ctx.journal.add("configfs_mount", path=cf)          # we mounted it: unmounted again on restore
    except broker.BrokerError as e:
        ptlog.log("configfs mount refused: %s" % e)
    if gadget_modules_dir():                # no gadget module directory = everything is built in: no modprobe
        for m in broker.USB_MODULES:
            if _builtin(m):
                continue
            try:
                broker.usb_modprobe(m)
            except broker.BrokerError:
                pass
    if not udcs():
        _device_role_for_udc(ctx)
    if ready():
        return None
    detail = gadget_missing_detail()
    ctx.journal.undo_since(mark)
    ptlog.log("gadget mode unavailable: %s" % detail)
    return detail


# ------------------------------------------------------------------ gadget
def _w(path, text):
    with open(path, "w") as f:
        f.write(text)


def _rd(path, default=""):
    if not broker.read_safe(path):           # usb_host / usb_device / usb_null: reading switches the role
        return default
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


def udc_state(u):
    return _rd(os.path.join(udc_dir(), u, "state")) if u else ""


def udc_wait_seconds():
    return float(os.environ.get("PT_USB_UDC_WAIT", 5.0)) if os.environ.get("PT_ALLOW_TEST") == "1" else 5.0


def wait_udc(timeout=None, why="bind"):
    """The UDC list, waiting up to `timeout` s (default 5) for it to appear: after a role switch the
    controller registers its UDC a few hundred ms later. A UDC that only just appeared must still be
    there 0.3 s later (the role switch work may re-register it once). Logged either way."""
    timeout = udc_wait_seconds() if timeout is None else timeout
    u = udcs()
    if u:
        return u
    t0 = time.monotonic()
    end = t0 + timeout
    while not u and time.monotonic() < end:
        time.sleep(0.1)
        u = udcs()
    if u:
        time.sleep(min(0.3, max(0.0, timeout / 4)))
        u = udcs()
    if u:
        ptlog.log("usb: UDC %s appeared %d ms after the %s request (state %s)"
                  % (",".join(u), (time.monotonic() - t0) * 1000, why, udc_state(u[0]) or "?"))
        remember_udcs()
    else:
        ptlog.log("usb: no UDC in %s after %.1f s (%s)" % (udc_dir(), timeout, why))
    return u


def _bind(g, timeout=None):
    """Bind gadget `g` to the UDC now. Nothing is waited for except the UDC itself to be listed (never
    VBUS / power_in: a self-powered peer can enumerate us without it). Returns the UDC name."""
    cur = _rd(os.path.join(g, "UDC"))
    if cur:
        return cur
    last = None
    lst = wait_udc(timeout)
    for u in lst:
        try:
            _w(os.path.join(g, "UDC"), u)
            ptlog.log("usb: gadget %s bound to UDC %s (state %s)" % (os.path.basename(g), u, udc_state(u) or "?"))
            return u
        except OSError as e:
            last = e
            ptlog.log("usb: binding gadget %s to UDC %s failed: %s" % (os.path.basename(g), u, e))
    raise PTError("msg.usb_busy", "cannot bind UDC: %s" % (last or "no UDC listed in %s" % udc_dir()))


class DeviceWatch:
    """Device-side diagnostics while waiting for the other console: logs every UDC state change, every
    FunctionFS event, rebinds the gadget when the controller re-registered its UDC (configfs then leaves
    the gadget unbound and nothing would bind it again) and writes a summary line every 10 s."""

    SUMMARY_S = 10.0

    def __init__(self, g, label, status=None):
        self.g, self.label = g, label
        self.status = status                 # ctx.status: the UI learns "cable connected, negotiating"
        self.attach = None
        self.t0 = time.monotonic()
        self.next_summary = self.t0 + float(os.environ.get("PT_USB_SUMMARY_S", self.SUMMARY_S))
        self.last = None
        self.events = []
        self.rebinds = 0
        self.next_rebind = 0.0

    def event(self, name):
        self.events.append(name)
        del self.events[:-8]
        ptlog.log("usb device (%s): FunctionFS event %s" % (self.label, name))

    def tick(self):
        try:
            self._tick()
        except Exception:
            ptlog.log_exc("usb device watch")

    def _tick(self):
        now = time.monotonic()
        bound = _rd(os.path.join(self.g, "UDC")) if os.path.isdir(self.g) else ""
        lst = udcs()
        u = bound or (lst[0] if lst else "")
        cur = (bound, u, udc_state(u))
        if cur != self.last:
            ptlog.log("usb device (%s): UDC %s state %s, gadget %s" % (
                self.label, u or "(none listed)", cur[2] or "?", "bound to " + bound if bound else "NOT bound"))
            self.last = cur
            att = attach_of_state(cur[2])
            if att != self.attach:
                self.attach = att
                if att == "configured":
                    ptlog.log("usb device (%s): the host configured our gadget: cable connected, negotiating"
                              % self.label)
                self._report(att)
        if not bound and lst and os.path.isdir(self.g) and self.rebinds < 30 and now >= self.next_rebind:
            self.rebinds += 1
            self.next_rebind = now + 2.0
            ptlog.log("usb device (%s): gadget lost its UDC (controller re-registered?): binding again (%d)"
                      % (self.label, self.rebinds))
            try:
                _bind(self.g, timeout=0)
            except PTError as e:
                ptlog.log("usb device (%s): rebind failed: %s" % (self.label, e.detail))
        if now >= self.next_summary:
            self.next_summary = now + float(os.environ.get("PT_USB_SUMMARY_S", self.SUMMARY_S))
            what = ("configured by the host, negotiating (no link traffic yet)" if self.attach == "configured"
                    else "waiting for the host")
            ptlog.log("usb device (%s): %s, %d s: udc=%s state=%s bound=%s rebinds=%d ffs_events=%s"
                      % (self.label, what, now - self.t0, u or "-", cur[2] or "?", bound or "no", self.rebinds,
                         ",".join(self.events) or "none"))

    def _report(self, att):
        if self.status is None:
            return
        kw = {"usb_attach": att}
        if att == "configured":
            kw["message"] = "msg.usb_negotiating"
        elif att == "none":
            kw["message"] = "msg.waiting_usb"
        try:
            self.status(**kw)
        except Exception:
            ptlog.log_exc("usb attach status")


def attach_of_state(state):
    """UDC state -> "none" (no cable / no host), "attached" (powered, enumerating) or "configured"."""
    st = (state or "").strip().lower()
    if st == "configured":
        return "configured"
    if st in ("", "not attached", "?"):
        return "none"
    return "attached"


def _own_bus_device(name):
    """Built-in devices that are always on a host port (the Flip's Wi-Fi on USB, hubs): not the cable."""
    base = os.path.join(broker.sys_root(), "bus", "usb", "devices", name)
    return _rd(os.path.join(base, "removable")) == "fixed" or _rd(os.path.join(base, "bDeviceClass")) == "09"


PEER_USB_IDS = ("1d6b:0110", "1d6b:0104")   # Device Link / relay gadget, our ECM/NCM gadget


def _on_otg_bus(name):
    """Is bus device `name` behind the OTG controller? Its sysfs path must go through the OTG
    controller / phy (otg_owner_names). A device behind another controller (the Flip's built-in USB
    Wi-Fi on the host-only port) never counts as "the other console". Unknown path: False."""
    try:
        real = os.path.realpath(os.path.join(broker.sys_root(), "bus", "usb", "devices", name))
    except OSError:
        return False
    return bool(set(real.split(os.sep)) & otg_owner_names())


def _usb_dev_of(path):
    """The USB device name ("1-1") a sysfs device path belongs to, or None (not on USB)."""
    import re
    name = None
    for part in os.path.realpath(path).split(os.sep):
        if re.fullmatch(r"\d+-[\d.]+", part):
            name = part                      # the deepest "B-P[.P...]" component is the device
    return name


def wifi_adapters():
    """Wi-Fi interfaces (sysfs only): [{"iface", "driver", "usb_dev", "usb_id"}]. usb_dev/usb_id are set for
    a USB Wi-Fi adapter (dongle), e.g. "1-1", "0bda:8179"."""
    base = os.path.join(broker.sys_root(), "class", "net")
    out = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for n in names:
        d = os.path.join(base, n)
        if not (os.path.isdir(os.path.join(d, "wireless")) or os.path.exists(os.path.join(d, "phy80211"))):
            continue
        dev = os.path.join(d, "device")
        drv = os.path.basename(os.path.realpath(os.path.join(dev, "driver"))) if os.path.exists(os.path.join(dev, "driver")) else None
        usb = _usb_dev_of(dev) if os.path.exists(dev) else None
        uid = None
        if usb:
            ub = os.path.join(broker.sys_root(), "bus", "usb", "devices", usb)
            uid = "%s:%s" % (_rd(os.path.join(ub, "idVendor")) or "?", _rd(os.path.join(ub, "idProduct")) or "?")
        out.append({"iface": n, "driver": drv, "usb_dev": usb, "usb_id": uid})
    return out


def wireless_usb_devices():
    """USB devices that are Wi-Fi adapters: a wireless netdev whose device is on them, or a USB interface of
    class e0 (wireless controller). Never "the other console"."""
    out = {a["usb_dev"] for a in wifi_adapters() if a["usb_dev"]}
    base = os.path.join(broker.sys_root(), "bus", "usb", "devices")
    try:
        names = os.listdir(base)
    except OSError:
        names = []
    for n in names:
        if ":" in n and _rd(os.path.join(base, n, "bInterfaceClass")) == "e0":
            out.add(n.split(":")[0])
    return out


def otg_wifi_dongles():
    """Wi-Fi adapters plugged into the OTG port (behind the OTG controller): [(name, "vid:pid")]."""
    wl = wireless_usb_devices()
    return [d for d in usb_bus_summary()["devices"] if d[0] in wl and _on_otg_bus(d[0])]


def peer_bus_devices(devices):
    """The bus devices that may be the other console: not built in (_own_bus_device) and behind the OTG
    controller (_on_otg_bus), or a peer gadget id (PEER_USB_IDS) on any port. Used by every "a peer is on
    the bus" decision (ID pin, attach detection): the Flip's built-in USB Wi-Fi (0bda:b733 on the
    host-only controller) never counts."""
    try:
        wl = wireless_usb_devices()                  # a Wi-Fi dongle (R36S: in the only OTG port) is not a console
    except Exception:
        wl = set()
    return [d for d in devices if d[0] not in wl and not _own_bus_device(d[0])
            and (_on_otg_bus(d[0]) or d[1] in PEER_USB_IDS)]


def usb_bus_summary():
    """What a host port sees now (sysfs only): {"devices": [(name, "vid:pid")], "ffs": [...],
    "cdc_net": [...], "dev_nodes": int|None}."""
    base = os.path.join(broker.sys_root(), "bus", "usb", "devices")
    out = {"devices": [], "ffs": [], "cdc_net": [], "dev_nodes": None}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        names = []
    for n in names:
        p = os.path.join(base, n)
        if ":" in n:
            cls, sub = _rd(os.path.join(p, "bInterfaceClass")), _rd(os.path.join(p, "bInterfaceSubClass"))
            if cls == "02" and sub in ("06", "0d"):
                out["cdc_net"].append("%s(%s)" % (n, "ecm" if sub == "06" else "ncm"))
            continue
        if n.startswith("usb"):
            continue                                   # root hubs
        vp = "%s:%s" % (_rd(os.path.join(p, "idVendor")), _rd(os.path.join(p, "idProduct")))
        out["devices"].append((n, vp))
        if vp == "1d6b:0110":
            out["ffs"].append(n)
    try:
        import usbfs
        root = usbfs.dev_root() if hasattr(usbfs, "dev_root") else "/dev/bus/usb"
        out["dev_nodes"] = sum(len(f) for _d, _s, f in os.walk(root))
    except Exception:
        pass
    return out


class HostScanLog:
    """Host-side diagnostics while waiting: what is on the bus every few seconds (logged when it changes)
    and a summary line every 10 s."""

    def __init__(self, label="host", status=None):
        self.label = label
        self.status = status
        self.attach = None
        self.t0 = time.monotonic()
        self.next_scan = 0.0
        self.next_summary = self.t0 + float(os.environ.get("PT_USB_SUMMARY_S", DeviceWatch.SUMMARY_S))
        self.last = None
        self.net0 = set(nc.list_ifaces()) if hasattr(nc, "list_ifaces") else self._ifaces()

    @staticmethod
    def _ifaces():
        try:
            return set(os.listdir(os.path.join(broker.sys_root(), "class", "net")))
        except OSError:
            return set()

    def tick(self):
        now = time.monotonic()
        if now < self.next_scan:
            return
        self.next_scan = now + 3.0
        try:
            s = usb_bus_summary()
            new = sorted(self._ifaces() - self.net0)
            cur = (tuple(s["devices"]), tuple(s["cdc_net"]), tuple(new))
            summary = now >= self.next_summary
            if cur != self.last or summary:
                if summary:
                    self.next_summary = now + float(os.environ.get("PT_USB_SUMMARY_S", DeviceWatch.SUMMARY_S))
                role, _sw = _role_name(cached=True)
                foreign = peer_bus_devices(s["devices"])
                if role in (None, "none", "") and foreign:
                    role = "%s (host through an OTG adapter / ID pin: devices are on the bus)" % role
                ptlog.log("usb %s: %s%d device(s) on the bus %s, /dev/bus/usb nodes=%s, FunctionFS 1d6b:0110=%s, "
                          "CDC ECM/NCM interfaces=%s, new netdevs=%s, role=%s, vbus_out=%s"
                          % (self.label, "waiting %d s: " % (now - self.t0) if summary else "scan: ",
                             len(s["devices"]), ",".join("%s=%s" % d for d in s["devices"]) or "-",
                             s["dev_nodes"], ",".join(s["ffs"]) or "none", ",".join(s["cdc_net"]) or "none",
                             ",".join(new) or "none", role, vbus_out()))
                if s["ffs"] and (self.last is None or tuple(s["devices"]) != self.last[0]):
                    link_devices_log("usb %s" % self.label)
                self.last = cur
                att = "configured" if s["ffs"] or s["cdc_net"] else ("attached" if foreign else "none")
                if att != self.attach:
                    self.attach = att
                    if self.status is not None:
                        kw = {"usb_attach": att}
                        if att == "configured":
                            kw["message"] = "msg.usb_negotiating"
                        try:
                            self.status(**kw)
                        except Exception:
                            pass
        except Exception:
            ptlog.log_exc("usb host scan")


def ensure_gadget():
    """Create the gadget once; reuse it afterwards. Returns (ifname, created)."""
    import net_muos
    net_muos.refuse_if_owned()
    if not udcs():
        raise PTError("msg.usb_unsupported", "no UDC after device role")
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


GENERIC_COMPS = {"platform", "udc", "soc", "power", "subsystem", "class", "sys"}


def dev_comps(path):
    """Device names on the sysfs path of `path` (after /devices, generic components dropped): how a
    role switch, phy, extcon or regulator consumer is tied to the same hardware as the UDC."""
    try:
        comps = os.path.realpath(path).split("/")
    except OSError:
        return set()
    if "devices" not in comps:
        return set()
    return {c for c in comps[comps.index("devices") + 1:] if c and c not in GENERIC_COMPS}


def udc_owner():
    """Device names of the UDC's platform device chain (e.g. usbdrd, fcc00000.dwc3)."""
    out = set()
    for u in udcs():
        out |= dev_comps(os.path.join(udc_dir(), u))
        out.add(u)
    return out


def role_candidates():
    """All role controls in the order usb_role (mainline), Rockchip BSP otg_mode (only a phy that reads
    otg/peripheral/host), musb mode, dwc3 debugfs mode; inside one kind the control linked to the UDC's
    platform device comes first. [(sw, linked)]"""
    order = {k[0]: i for i, k in enumerate(broker.ROLE_KINDS)}
    owner = udc_owner()
    cands = [(sw, bool(owner & (dev_comps(sw[1]) | {os.path.basename(os.path.dirname(sw[1]))})))
             for sw in broker.role_paths()]
    cands.sort(key=lambda c: (order[c[0][0]], 0 if c[1] else 1))
    return cands


_SW_OVERRIDE = []          # usb_power(): the cached role switch, so one poll does no sysfs/debugfs globbing


def role_switch():
    """(kind, path, receive_value, transmit_value) of the usb role control of the OTG controller, or None."""
    if _SW_OVERRIDE:
        return _SW_OVERRIDE[-1]
    c = role_candidates()
    return c[0][0] if c else None


def otg_owner_names():
    """Names that identify the OTG port's hardware: the UDC chain, the chosen role control's device
    chain, the phy directory of a Rockchip otg_mode."""
    names = set(udc_owner())
    sw = role_switch()
    if sw:
        names |= dev_comps(sw[1])
        if sw[0] == "rk_otg_mode":
            names.add(os.path.basename(os.path.dirname(sw[1])))
    return names


def host_only_phys():
    """Phys that have an otg_mode file but are not the OTG one (UNKNOWN: the host-only port)."""
    import glob as _g
    base = broker.sys_root() + "/devices/platform"
    found = set()
    for pat in ("/*/*usb2-phy*/otg_mode", "/*usb2-phy*/otg_mode"):
        for p in _g.glob(base + pat):
            found.add(os.path.basename(os.path.dirname(p)))
    return found - otg_owner_names()


CHARGE_KEYS = ("USB", "CHG", "SDP", "CDP", "DCP", "SLOW-CHARGER", "FAST-CHARGER")   # extcon cables: power comes IN


def _extcon_state(n):
    """{"KEY": "val"} of /sys/class/extcon/<n>/state (multi-line NAME=val; "NAME=val" tokens on one line
    are accepted too)."""
    vals = {}
    for line in _rd(os.path.join(_sys("class", "extcon"), n, "state")).splitlines():
        for tok in line.split():
            if "=" in tok:
                k, v = tok.split("=", 1)
                vals[k.strip().upper()] = v.strip()
    return vals


def _extcon_owner(n):
    """Names (extcon `name` file, parent device dir names) that identify which device an extcon is of."""
    base = os.path.join(_sys("class", "extcon"), n)
    names = {_rd(os.path.join(base, "name")), n}
    names |= dev_comps(base)
    return {x for x in names if x}


def extcon_choice(names):
    """(used, ignored): which extcons carry the OTG port's signals and why the others do not. The extcon
    of the OTG phy / UDC parent is THE signal; one of a host-only port is never used; with no way to tell,
    every extcon that is not a host-only one is used."""
    owners, host = otg_owner_names(), host_only_phys()
    mine = [n for n in names if _extcon_owner(n) & owners]
    used, ignored = [], []
    for n in names:
        if _extcon_owner(n) & host:
            ignored.append({"name": n, "why": "belongs to a host-only port (otg_mode UNKNOWN)"})
        elif mine and n not in mine:
            ignored.append({"name": n, "why": "not the OTG phy / controller's extcon"})
        else:
            used.append({"name": n, "why": "extcon of the OTG phy / controller" if mine else
                         "no extcon is tied to the OTG phy: all non host-only ones are read"})
    return used, ignored, bool(mine)


def power_state(after_switch=False):
    """Is something already feeding power into the USB port? Read-only.
    {"readable": bool, "present": bool, "sources": [..], "specific": bool}. Sources: extcon cables (USB/CHG/
    SDP/CDP/DCP/SLOW-CHARGER = 1) of the OTG phy, a typec partner (only BEFORE switching: after we became
    host the other console legitimately shows up as a partner), and a power_supply of type USB*. "specific"
    = the signal belongs to the OTG port itself: an extcon / typec of that port, or (no better signal at
    all) the one and only USB power_supply."""
    readable, present, sources = False, False, []
    specific = False
    ex = _sys("class", "extcon")
    try:
        ex_names = sorted(os.listdir(ex))
    except OSError:
        ex_names = []
    used, _ignored, _mine = extcon_choice(ex_names)
    for u in used:
        n = u["name"]
        vals = _extcon_state(n)
        usbish = {k: v for k, v in vals.items() if k in CHARGE_KEYS or k == "USB-HOST" or k.startswith("USB")}
        if usbish:
            readable = True
            specific = True
            if any(usbish.get(k) == "1" for k in CHARGE_KEYS):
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
    ps = _sys("class", "power_supply")
    try:
        names = sorted(os.listdir(ps))
    except OSError:
        names = []
    usb_ps = [n for n in names if _rd(os.path.join(ps, n, "type")).upper().startswith("USB")
              and _rd(os.path.join(ps, n, "online")) in ("0", "1")]
    better = specific
    for n in usb_ps:
        readable = True
        if _rd(os.path.join(ps, n, "online")) == "1":
            present = True
            sources.append("power_supply/" + n)
    if usb_ps and not better and len(usb_ps) == 1 and re.search(r"usb|otg|vbus", usb_ps[0].lower()):
        specific = True        # exactly one USB connector and no better signal; a charger / dc_det supply is not this
    axp = [n for n in usb_ps if re.match(r"axp\w*-usb$", n.lower())]
    if not better and len(axp) == 1:
        specific = True        # AXP PMIC usb supply = the single USB-C port when no extcon covers USB
    return {"readable": readable, "present": present, "sources": sources, "specific": specific,
            "vbus_out": vbus_out()}


# ------------------------------------------------------------------ VBUS regulator (read-only)
VBUS_RE = re.compile(r"otg[_-]?switch|otg[_-]?vbus|vbus[_-]?otg|usb[_-]?otg|vcc[0-9v_.]*otg|otg[_-]?vcc|otg5v"
                     r"|^axp\w*[_-]drive[_-]?vbus$",       # Allwinner AXP PMIC: axp2202-drivevbus (READ only)
                     re.I)


def vbus_candidates():
    """[{"name","enabled","path","linked","why"}]: regulators that may gate VBUS of the OTG port, plus the
    ones refused with the reason. Names must look like an OTG supply; host-port supplies (name contains
    "host") and generic boost / *_usb supplies never count. Read-only."""
    base = _sys("class", "regulator")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    owners = otg_owner_names()
    out = []
    for n in names:
        nm = _rd(os.path.join(base, n, "name")).strip().lower()
        if not nm:
            continue
        st = _rd(os.path.join(base, n, "state")).strip().lower()
        enabled = True if st == "enabled" else False if st == "disabled" else None
        cand = {"name": nm, "enabled": enabled, "path": os.path.join(base, n), "linked": False}
        if "host" in nm:
            cand["why"] = "refused: host-port supply"
        elif not VBUS_RE.search(nm):
            cand["why"] = "refused: not an OTG vbus name"
        else:
            try:
                for e in os.listdir(cand["path"]):          # consumer links, when sysfs shows them
                    fp = os.path.join(cand["path"], e)
                    if os.path.islink(fp) and (any(o in e for o in owners) or (dev_comps(fp) & owners)):
                        cand["linked"] = True
            except OSError:
                pass
            cand["why"] = "candidate" + (" (consumer linked to the OTG controller/phy)" if cand["linked"] else "")
        out.append(cand)
    return out


def vbus_regulator():
    """The regulator gating VBUS on the OTG port, read-only: {"name", "enabled": True/False/None,
    "path"} or None. Preference: consumer linked to the OTG controller/phy, then otg_switch, then the
    first. /sys/class/regulator/*/{name,state} are only ever READ, never written."""
    cands = [c for c in vbus_candidates() if c["why"].startswith("candidate")]
    if not cands:
        return None
    best = sorted(cands, key=lambda c: (not c["linked"], "otg_switch" not in c["name"]))[0]
    return {"name": best["name"], "enabled": best["enabled"], "path": best["path"]}


def vbus_out():
    """True / False / None: is VBUS being driven out of the port (regulator state only)."""
    r = vbus_regulator()
    return None if r is None else r["enabled"]


def role_switch_cached(ttl=600):
    """role_switch() with the discovered paths remembered in the state dir (the sysfs/debugfs globs are
    the slow part of `usb power`, which the UI polls). Only paths that still exist are used."""
    f = os.path.join(nc.state_dir(), "rolepaths.json")
    root = broker.sys_root()
    d = nc.read_json(f)
    if isinstance(d, dict) and d.get("root") == root and time.time() - d.get("t", 0) < ttl:
        for item in d.get("paths", []):
            if isinstance(item, list) and len(item) == 4 and os.path.isfile(item[1]):
                return tuple(item)
    sw = role_switch()
    if sw:
        try:
            nc.ensure_state_dir()
            nc.write_json_atomic(f, {"root": root, "t": time.time(), "paths": [list(sw)]}, 0o644)
        except OSError:
            pass
    return sw


def _role_name(cached=False):
    sw = role_switch_cached() if cached else role_switch()
    if not sw:
        return None, None
    v = broker.usb_role_read(sw[1])
    if v in ("host",):
        return "host", sw
    if v in ("device", "peripheral"):
        return "device", sw
    if v in ("none", "null"):
        return "none", sw
    return None, sw


def usb_power():
    """Read-only, sysfs only (fast): {vbus_out, power_in, out_source, in_source, in_otg_specific, role}.
    vbus_out: regulator state, else role == host as a hint, else None. power_in is only true/false
    when the signal belongs to the OTG port; otherwise None."""
    role, sw = _role_name(cached=True)
    _SW_OVERRIDE.append(sw)
    try:
        return _usb_power(role, sw)
    finally:
        _SW_OVERRIDE.pop()


def _usb_power(role, sw):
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


def selection():
    """Which controller / role control / regulator / extcon the logic picked, and why (for `usb probe`)."""
    cands = role_candidates()
    ex = _sys("class", "extcon")
    try:
        ex_names = sorted(os.listdir(ex))
    except OSError:
        ex_names = []
    used, ignored, mine = extcon_choice(ex_names)
    reg = vbus_regulator()
    ps = _sys("class", "power_supply")
    try:
        ps_names = [n for n in sorted(os.listdir(ps)) if _rd(os.path.join(ps, n, "type")).upper().startswith("USB")]
    except OSError:
        ps_names = []
    p = power_state()
    return {
        "udc": udcs(), "udc_owner": sorted(udc_owner()),
        "role_switch": ({"kind": cands[0][0][0], "path": cands[0][0][1], "linked_to_udc": cands[0][1],
                         "why": "first of kind order usb_role > otg_mode > musb > dwc3 debugfs > sunxi otg_role; a linked control wins "
                                "inside its kind"} if cands else None),
        "role_candidates": [{"kind": c[0][0], "path": c[0][1], "linked_to_udc": c[1]} for c in cands],
        "otg_owner_names": sorted(otg_owner_names()), "host_only_phys": sorted(host_only_phys()),
        "vbus_regulator": (dict(reg, why="OTG-named regulator (linked consumer > otg_switch > first)") if reg else None),
        "vbus_candidates": vbus_candidates(),
        "extcon_used": used, "extcon_ignored": ignored, "extcon_tied_to_otg_phy": mine,
        "power_supply_usb": ps_names, "typec": os.path.isdir(_sys("class", "typec")),
        "power_in": {"present": p["present"], "sources": p["sources"], "readable": p["readable"],
                     "otg_specific": p["specific"]},
        "gadget": {"capable": gadget_capable(), "net_gadget_missing": net_gadget_detail(), "missing": None if gadget_capable() else gadget_missing_detail(),
                   "usb_gadget_dir": os.path.isdir(gadget_root()), "configfs_mounted": configfs_mounted(),
                   "configfs_in_proc_filesystems": broker.fs_type_present("configfs"),
                   "gadget_modules_dir": gadget_modules_dir(), "libcomposite_possible": libcomposite_possible()},
    }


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
            _set_role(types.SimpleNamespace(journal=journal), sw, _stop_power_value(sw))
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
    _set_role(ns, sw, _stop_power_value(sw))
    time.sleep(float(os.environ.get("PT_USB_ROLE_SETTLE", 1.0)))
    reg = vbus_regulator()
    if reg and reg["enabled"]:
        journal.undo_since(mark)
        raise PTError("msg.usb_vbus_stuck", "%s still enabled after the device role" % reg["name"])
    return usb_power()


# ------------------------------------------------------------------ host-only OTG ports
# Some consoles have no OTG role detection at all (no usb_role class, no typec port, no ID-pin extcon) and
# only a Rockchip phy `otg_mode` file in front of a DWC2 controller (RK3326, e.g. the R36S: its DC port is
# charge-only, the OTG port is data). Such a console can only be the HOST: it gives power from its OTG port
# into the other console's DC port. The gadget (device) role is never forced there: switching a DWC2 to
# peripheral on the fly can time the controller out and is only reliable after a .dtb change, which we never
# make. The host role is set only after an explicit "this console gives power" confirmation (role transmit),
# journaled and restored on disconnect / exit like every role change. No regulator / GPIO file is written.
HOST_ONLY_POWER_S = 10.0


def _role_detection():
    """The OTG role-detection signals present: usb_role class, typec ports, an extcon of the port that
    reports USB-HOST (the ID pin). Read-only."""
    import glob as _g
    found = []
    if _g.glob(os.path.join(_sys("class", "usb_role"), "*", "role")):
        found.append("usb_role")
    if _g.glob(os.path.join(_sys("class", "typec"), "port*")):
        found.append("typec")
    try:
        names = sorted(os.listdir(_sys("class", "extcon")))
    except OSError:
        names = []
    used, _ignored, _mine = extcon_choice(names)
    for u in used:
        if "USB-HOST" in _extcon_state(u["name"]):
            found.append("extcon %s (USB-HOST)" % u["name"])
    return found


def host_only_otg():
    """(True, why) when the OTG port can only be the HOST: Rockchip phy otg_mode role control, a DWC2
    controller and no role detection. (False, why) otherwise. Read-only."""
    sw = role_switch()
    if not sw or sw[0] != "rk_otg_mode":
        return False, "role control is not a Rockchip phy otg_mode"
    if "dwc2" not in udc_drivers():
        return False, "the OTG controller is not DWC2"
    try:
        import board
        lp = board.legacy_port()
        if lp["port"] == "usb-c":
            return False, "USB-C port with negotiation (%s)" % lp["why"]
    except Exception:
        pass
    det = _role_detection()
    if det:
        return False, "role detection present: " + ", ".join(det)
    return True, ("%s with a DWC2 controller and no role detection (no usb_role / typec / ID-pin extcon): "
                  "this console can only give power (host)" % sw[1])


def _refuse_device_if_host_only():
    ho, why = host_only_otg()
    if ho:
        ptlog.log("usb: device role refused on a host-only OTG port (%s); the gadget role is never forced here" % why)
        raise PTError("msg.usb_host_only", why)


def _stop_power_value(sw):
    """Role value that stops giving power: the device role, except on a host-only DWC2 port where the
    neutral `otg` is written instead (never the gadget role there)."""
    if sw[0] == "rk_otg_mode" and host_only_otg()[0]:
        return "otg"
    return sw[2]


def _host_only_wait_power(ctx, mark):
    """Host-only console after the host role was set: VBUS must come up (regulator state, read-only) or a
    peer must enumerate within HOST_ONLY_POWER_S; else the role is restored and the user told that this
    console's OTG port may not supply power on this firmware."""
    secs = float(os.environ.get("PT_USB_HOST_POWER_S", HOST_ONLY_POWER_S)) if os.environ.get("PT_ALLOW_TEST") == "1" \
        else HOST_ONLY_POWER_S
    t0 = time.monotonic()
    vb, devs = None, []
    while True:
        vb = vbus_out()
        try:
            devs = peer_bus_devices(usb_bus_summary()["devices"])
        except Exception:
            devs = []
        if vb or devs:
            ptlog.log("usb host-only: %s after %.1f s" % (
                "VBUS is on (regulator %s)" % (vbus_regulator() or {}).get("name") if vb else
                "a device enumerated (%s)" % ",".join("%s=%s" % d for d in devs[:4]), time.monotonic() - t0))
            return
        if time.monotonic() - t0 >= secs:
            break
        ctx.sleep(0.5)
    ctx.journal.undo_since(mark)
    ptlog.log("usb host-only: VBUS not on (vbus_out=%s) and no device on the bus after %.0f s: host role restored; "
              "this console's OTG port may not supply power on this firmware" % (vb, secs))
    raise PTError("msg.usb_host_no_power", "vbus_out=%s, no device after %.0f s" % (vb, secs))


class DropWatch:
    """HOST side: the other console enumerates and then vanishes on its own within QUICK s, COUNT times in
    WINDOW s. Seen in the field with one cable direction only (this console's OTG port giving power into
    the other's DC port). HYPOTHESIS, not measured: the receiving console charges its battery from VBUS and
    this port's 5 V browns out or hits its current limit. We cannot limit the charge current (regulator /
    charger files are never written), so the user is told to swap the direction."""
    QUICK, COUNT, WINDOW = 10.0, 3, 60.0

    def __init__(self):
        self.since = None
        self.drops = []
        self.flagged = False

    def up(self, now, restart=False):
        """The peer is on the bus (restart=True: the link just came up; measure from now)."""
        if restart or self.since is None:
            self.since = now

    def gone(self, now):
        """The peer vanished. True once, when the pattern is reached."""
        s, self.since = self.since, None
        if s is None or now - s > self.QUICK:
            return False
        self.drops = [t for t in self.drops if now - t <= self.WINDOW] + [now]
        if len(self.drops) >= self.COUNT and not self.flagged:
            self.flagged = True
            return True
        return False

    def count(self, now):
        return len([t for t in self.drops if now - t <= self.WINDOW])

    def clear(self):
        self.since, self.drops, self.flagged = None, [], False


def usb_roles():
    """caps block: which roles this console can take. receive: it has a device controller (the role
    switch, when there is one, is flipped); transmit: a role switch AND a readable power state."""
    import net_muos
    if net_muos.available():            # muOS Device Link picks the role itself: nothing to choose
        return {"receive": False, "transmit": False, "how": "muos-link", "vbus_out": None}
    sw = role_switch()
    ps = power_state()
    nd = net_gadget_detail()
    rc = _relay_caps()
    gadget = bool(gadget_possible())          # the host role hides a dwc3 UDC: the device role brings it back
    gadget_ok = gadget and (not nd or _mulink_device() or bool(rc.get("device")))
    host_ok = bool(host_net_capable())
    link_host = host_ok or ffs_host_possible()
    host_only = bool(sw) and sw[0] == "rk_otg_mode" and host_only_otg()[0]
    return {"receive": gadget_ok and not host_only, "host_only": host_only,
            "transmit": bool(sw and ps["readable"] and ps["specific"] and link_host),
            "how": sw[0] if sw else "none", "vbus_out": vbus_out(),
            "host": host_ok,                        # can be the USB host of an ECM/NCM gadget peer
            "net_gadget": not nd, "missing": nd,    # info only once the relay / Device Link can do it
            "relay": {"device": gadget and bool(rc.get("device")), "host": bool(rc.get("host"))}}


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
    """RECEIVE: device role (when the port has a role switch), foreign gadgets paused. Refused on a
    host-only OTG port (DWC2 without role detection)."""
    import net_muos
    net_muos.refuse_if_owned()
    _refuse_device_if_host_only()
    detail = ensure_gadget_support(ctx)
    if detail:
        raise PTError("msg.usb_unsupported", detail)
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
        ptlog.log("usb receive: %s <- %s (now %s), vbus_out=%s"
                  % (sw[1], sw[2], broker.usb_role_read(sw[1]), vbus_out()))
        wait_udc(why="device role")                     # logged; the bind waits again if it is still missing
    _pause_foreign(ctx)


def prepare_transmit(ctx):
    """TRANSMIT: refuse when power is present or cannot be read, switch to host, check again."""
    import net_muos
    net_muos.refuse_if_owned()
    if not host_link_capable():
        raise PTError("msg.usb_unsupported", "no usb ethernet host drivers and no usbfs")
    sw = check_transmit()
    mark = len(ctx.journal.ops)
    _set_role(ctx, sw, sw[3])
    ctx.sleep(float(os.environ.get("PT_USB_ROLE_SETTLE", 1.0)))
    st = power_state(after_switch=True)
    if st["present"]:
        ctx.journal.undo_since(mark)                      # put the original role back right away
        raise PTError("msg.usb_power_incoming", "after switching to host: " + ", ".join(st["sources"]))
    ptlog.log("usb transmit: %s <- %s (now %s), vbus_out=%s, UDC listed=%s"
              % (sw[1], sw[3], broker.usb_role_read(sw[1]), vbus_out(), ",".join(udcs()) or "none"))
    if sw[0] == "rk_otg_mode" and host_only_otg()[0]:
        _host_only_wait_power(ctx, mark)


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
            "peer_name": None, "usb_via": "ecm"}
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


def id_pin_host():
    """(True, why) when this console is the HOST of an OTG adapter cable, decided by the hardware (the
    adapter's ID pin), never by us; (False, why) otherwise. Read-only and cheap (linkd polls it ~1/s
    while waiting): the usb_role class ("host" = the role switch followed the ID pin), extcon USB-HOST=1,
    a typec port whose data role is [host], or a device on the OTG bus that is not built in (the other
    console enumerating while this side has no role switch at all, e.g. the H700 353V: role None).
    Never reads sunxi usb_host / usb_device / usb_null / hw_scan_debug (they act on read)."""
    import glob as _g
    for p in sorted(_g.glob(os.path.join(_sys("class", "usb_role"), "*", "role"))):
        if _rd(p) == "host":
            return True, "usb_role %s reads host (ID pin)" % os.path.basename(os.path.dirname(p))
    try:
        names = sorted(os.listdir(_sys("class", "extcon")))
    except OSError:
        names = []
    used, ignored, _mine = extcon_choice(names)   # only the OTG port extcon: a host-only port reads USB-HOST=1 forever
    for n in [u["name"] for u in used]:
        if _extcon_state(n).get("USB-HOST") == "1":
            return True, "extcon %s USB-HOST=1 (ID pin)" % n
    if ignored:      # polled ~1/s while waiting: logged once per session and again only when it changes
        ptlog.log_changed("otg-extcon-ignored", "usb otg: extcon ignored for the ID pin: %s"
                          % ", ".join("%s (%s)" % (i["name"], i["why"]) for i in ignored))
    for p in sorted(_g.glob(os.path.join(_sys("class", "typec"), "port*", "data_role"))):
        if "[host]" in _rd(p):
            return True, "typec %s data_role [host]" % os.path.basename(os.path.dirname(p))
    try:
        foreign = peer_bus_devices(usb_bus_summary()["devices"])   # a PixelTether / muOS peer counts on any port (RG35XX-H: its OTG-labelled port is a host-only controller)
    except Exception:
        foreign = []
    if foreign:
        return True, "device(s) on the OTG bus: %s" % ",".join("%s=%s" % d for d in foreign[:4])
    return False, "no ID-pin host signal (usb_role / extcon USB-HOST / typec / bus devices)"


def prepare_otg_device(ctx):
    """OTG cable, no ID-pin host: present our gadget WITHOUT forcing a role while the controller is in
    otg/auto mode (the ID pin keeps deciding). Fallback (RK3566 dwc3 hides the UDC in otg mode): the
    device role is set, journaled and logged, exactly like Receive does."""
    import net_muos
    net_muos.refuse_if_owned()
    _refuse_device_if_host_only()
    detail = ensure_gadget_support(ctx)
    if detail:
        raise PTError("msg.usb_unsupported", detail)
    sw = role_switch()
    cur = broker.usb_role_read(sw[1]) if sw else None
    if udcs():
        ptlog.log("usb otg: no ID-pin host, presenting our gadget; role control %s left as %s (otg/auto), "
                  "UDC %s" % (sw[1] if sw else "none", cur, ",".join(udcs())))
    elif sw:
        ptlog.log("usb otg: no UDC listed with role control %s = %s (RK3566 dwc3 hides it in otg mode): "
                  "setting the device role as fallback (journaled)" % (sw[1], cur))
        _set_role(ctx, sw, sw[2])
        wait_udc(why="otg fallback device role")
    _pause_foreign(ctx)


def setup(ctx, role=None, hotplug=False):
    """Wait for the cable and return the link. hotplug=True (linkd): wait without a time limit; the
    caller loops this after an unplug, so every plug event runs the TRANSMIT power check again before
    the host role is set (prepare_transmit) and on every poll afterwards.
    role "otg" (OTG adapter cable, the recommended way): the console never asks who has the adapter;
    id_pin_host() decides and linkd re-runs this when the answer changes while waiting."""
    role = role or "auto"
    if role not in ("auto", "host", "device", "receive", "transmit", "muos-link", "otg"):
        raise PTError("msg.bad_args", "usb role")
    import net_muos
    if role == "muos-link":              # muOS owns the cable: Device Link, no gadget / role switch
        return net_muos.setup(ctx, hotplug=hotplug)
    net_muos.refuse_if_owned()
    if role in ("otg", "receive", "device"):
        _refuse_device_if_host_only()          # no role detection: only "this console gives power" (transmit)
    ctx.status(state="searching", message="msg.searching")
    mark = len(ctx.journal.ops)
    if role == "otg":
        host, why = id_pin_host()
        ptlog.log("usb otg cable: this console is %s (%s)" % ("the HOST: it powers the cable" if host
                                                             else "the DEVICE: it receives", why))
        ctx.status(usb_detected="host" if host else "device", usb_detect_why=why)
        if host:
            def otg_guard():
                """Before and while being host: power coming IN on the OTG port itself (the other console
                sourcing VBUS: OTG to OTG) means we must not stay host. Only the role controls already
                journaled are undone; no regulator / GPIO is written."""
                st = power_state(after_switch=True)
                if st["present"] and st["specific"]:
                    ctx.journal.undo_since(mark)
                    ptlog.log("usb otg: power is coming IN on the OTG port (%s) while this side would be host: "
                              "looks like OTG to OTG; not staying host, role restored"
                              % ", ".join(st["sources"]))
                    raise PTError("msg.usb_otg_to_otg", "power in: " + ", ".join(st["sources"]))
            otg_guard()
            return _setup_host_any(ctx, "host", "host", hotplug, otg_guard)
        prepare_otg_device(ctx)
        return _setup_device_chain(ctx, "device", "receive", hotplug, lambda: None)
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
        if side == "device":
            return _setup_device_chain(ctx, role, orig, hotplug, power_guard)
        return _setup_host_any(ctx, role, orig, hotplug, power_guard)
    return _setup_ecm(ctx, role, orig, hotplug, power_guard)


# Transport order (both consoles must end up on the same one; the device decides what is on the cable):
#   DEVICE: TAP Device Link (needs TUN; the only thing stock muOS speaks) -> our ECM/NCM gadget -> userspace relay.
#           The relay device turns into utun (userspace TCP/IP, net_utun) when the host only sends Device
#           Link beacons (stock muOS / an older PixelTether host).
#   HOST:   waits for an ECM/NCM interface AND a 1d6b:0110 FunctionFS device at the same time; on the latter
#           it first LISTENS (net_usbrelay.probe_device) and follows what the device sends: relay HELLO ->
#           the relay (also with TUN); Device Link beacons -> the TAP Device Link with TUN, utun without;
#           nothing heard -> the old order (TAP Device Link when TUN exists, else the relay with the utun
#           fallback). A TAP bridge that sees relay frames gives up (net_usbrelay.RELAY_PEER_DETAIL) and
#           the same side starts the relay instead.
HOST_PROBE_SECONDS = 3.0


def host_ffs_plan(kinds, heard):
    """The FunctionFS transports the HOST runs, in order, for what the device was heard sending."""
    tun = "mulink" in kinds
    relay = "relay" in kinds                   # usbfs + loopback: the relay and utun both work
    if heard == "relay" and relay:
        return ["relay"]
    if heard == "mulink":
        if tun:
            return ["mulink"]
        if relay:
            return ["utun"]
    return list(kinds)


LINK_IFACE_NAMES = {(0xFF, 0x4D, 0x4C): "Device Link", (0xFF, 0x4D, 0x52): "PixelTether relay"}


def link_devices_log(label="usb host"):
    """Log every 1d6b:0110 device with all its interfaces; returns link_interfaces()."""
    import usbfs
    try:
        devs = usbfs.link_interfaces(0x1D6B, 0x0110)
    except Exception:
        ptlog.log_exc("usb link interfaces")
        return []
    for d in devs:
        ptlog.log("%s: 1d6b:0110 %s" % (label, usbfs.describe(d, LINK_IFACE_NAMES)))
    return devs


def host_iface_plan(kinds, classes):
    """(plan, reason) from the interface classes the device offers, None when it must be listened to."""
    import net_usbrelay
    relay_if = tuple(net_usbrelay.RELAY_IFACE_CLASS) in classes
    dl_if = tuple(net_usbrelay.IFACE_CLASS) in classes
    if not classes:
        return None, "no 1d6b:0110 interfaces readable yet: listening on the link"
    if relay_if and "relay" in kinds:
        return ["relay"], "the device offers the relay interface (PixelTether): relay"
    if relay_if and not dl_if:
        return [], "relay interface only, but the relay cannot run here (usbfs / loopback missing)"
    if dl_if:
        return None, "Device Link interface only: listening to tell stock muOS / TAP from an older relay device"
    return [], "no Device Link / relay interface (classes %s)" % (
        ", ".join("%02x/%02x/%02x" % c for c in sorted(classes)) or "none")


def _host_plan(kinds):
    import net_usbrelay
    devs = link_devices_log()
    classes = {tuple(i["class"]) for d in devs for i in d["interfaces"]}
    plan, why = host_iface_plan(kinds, classes)
    if plan is not None:
        ptlog.log("usb host: transport decision: %s, TUN %s -> %s" % (
            why, "yes" if "mulink" in kinds else "no", " then ".join(plan) or "nothing usable"))
        return plan
    ptlog.log("usb host: %s" % why)
    secs = float(os.environ.get("PT_USB_PROBE_S", HOST_PROBE_SECONDS)) if os.environ.get("PT_ALLOW_TEST") == "1" \
        else HOST_PROBE_SECONDS
    try:
        heard = net_usbrelay.probe_device(secs)
    except PTError as e:
        ptlog.log("usb host: cannot listen to the device first (%s %s): old order" % (e.key, e.detail))
        heard = None
    except Exception:
        ptlog.log_exc("usb host probe")
        heard = None
    plan = host_ffs_plan(kinds, heard)
    why = {"relay": "relay HELLO", "mulink": "Device Link beacons"}.get(heard, "nothing identifying")
    ptlog.log("usb host: transport decision: device sent %s, TUN %s -> %s" % (
        why, "yes" if "mulink" in kinds else "no", " then ".join(plan) or "none"))
    return plan
def _ffs_tick(ctx, power_guard, scan=None):
    def tick():
        if scan is not None:
            scan.tick()
        power_guard()
        if both_powered(ctx.journal):
            ctx.status(usb_warning="msg.usb_both_powered")
    return tick


def _try_ffs(ctx, kind, side, hotplug, tick, failures):
    """Run the FunctionFS transport `kind` ("mulink" | "relay" | "utun": the relay's userspace TCP/IP from
    the start). The link, "relay" when the TAP bridge met a relay peer, or None after a fault (its journal
    entries rolled back, reason in `failures`)."""
    import net_mulink
    import net_usbdual
    import net_usbrelay
    mod = net_mulink if kind == "mulink" else net_usbdual if kind == "dual" else net_usbrelay
    mmark = len(ctx.journal.ops)
    try:
        if kind == "utun":
            return net_usbrelay.setup(ctx, side, hotplug, tick, utun="now")
        return mod.setup(ctx, side, hotplug, tick)
    except nc.Cancelled:
        raise
    except Exception as e:
        key = e.key if isinstance(e, PTError) else "msg.usb_unsupported"
        detail = e.detail if isinstance(e, PTError) else "%s: %s" % (type(e).__name__, e)
        if kind == "mulink" and detail == net_usbrelay.RELAY_PEER_DETAIL:
            ctx.journal.undo_since(mmark)
            ptlog.log("usb: the peer speaks the USB relay: switching from the TAP Device Link")
            return "relay"
        if key not in FALLBACK_KEYS and not (failures and key == "msg.peer_not_found"):
            raise                               # no cable yet / power refusals / TAP-only peer: not a fault
                                                # (after an earlier fault, "no peer" is one more reason)
        ctx.journal.undo_since(mmark)           # gadget / FunctionFS / TAP / address of the failed attempt
        failures.append("%s: %s" % (kind, detail or key))
        ptlog.log("%s start failed (%s %s)" % (kind, key, detail))
        import usbprobe
        usbprobe.log_probe("%s start failed: %s %s" % (kind, key, detail))
        return None


def _ffs_kinds(side):
    import net_mulink
    import net_usbrelay
    out = []
    try:
        if net_mulink.usable(side):
            out.append("mulink")
    except Exception:
        ptlog.log_exc("mulink usable")
    try:
        if net_usbrelay.usable(side, probe=True):
            out.append("relay")
    except Exception:
        ptlog.log_exc("relay usable")
    return out


def _run_ffs(ctx, kinds, side, hotplug, tick, failures):
    tried = set()
    for kind in kinds:
        if kind in tried:
            continue
        tried.add(kind)
        got = _try_ffs(ctx, kind, side, hotplug, tick, failures)
        if got == "relay":
            tried.add("relay")
            got = _try_ffs(ctx, "relay", side, hotplug, tick, failures)
        if got:
            return got
    return None


def _setup_device_chain(ctx, role, orig, hotplug, power_guard):
    """DEVICE (RECEIVES): TAP Device Link (stock muOS hosts only speak it) -> ECM/NCM gadget -> userspace relay.
    A PixelTether host watches for ECM and 1d6b:0110 at once, so trying the TAP link first costs it nothing."""
    failures = []
    kinds = _ffs_kinds("device")
    tick = _ffs_tick(ctx, power_guard)
    _log_device_order(kinds)
    import net_usbdual
    if "relay" in kinds and net_usbdual.usable():
        ptlog.log("usb device chain: dual-interface gadget first (Device Link ff/4d/4c + relay ff/4d/52 in one "
                  "configuration; the host picks)")
        got = _try_ffs(ctx, "dual", "device", hotplug, tick, failures)
        if got:
            return got
        ptlog.log("usb device chain: dual-interface gadget failed (%s): single-interface transports next"
                  % ("; ".join(failures) or "?"))
    if "mulink" in kinds:
        kinds.remove("mulink")
        got = _try_ffs(ctx, "mulink", "device", hotplug, tick, failures)
        if got == "relay":                     # the TAP bridge met a relay peer
            if "relay" in kinds:
                kinds.remove("relay")
            got = _try_ffs(ctx, "relay", "device", hotplug, tick, failures)
        if got:
            return got
    if gadget_capable() and not net_gadget_detail():
        try:
            return _setup_ecm(ctx, role, orig, hotplug, power_guard)
        except PTError as e:
            if e.key not in FALLBACK_KEYS:
                raise
            failures.append("ecm: %s" % (e.detail or e.key))
            ptlog.log("ecm gadget failed (%s): trying the FunctionFS transports" % (e.detail or e.key))
    got = _run_ffs(ctx, kinds, "device", hotplug, tick, failures)
    if got:
        return got
    if not failures:
        raise PTError("msg.usb_unsupported", net_gadget_detail() or gadget_missing_detail())
    raise PTError("msg.usb_unsupported", "; ".join(failures))


def _log_device_order(kinds):
    """One line: which device-side transports will be tried, in order, and why the others are skipped."""
    try:
        import net_mulink
        import net_usbrelay
        mc, rc = net_mulink.caps(), net_usbrelay.caps()
        nd = net_gadget_detail()
        ptlog.log("usb device chain: mulink=%s, ecm=%s, relay=%s (UDC %s)" % (
            "try" if "mulink" in kinds else "skip (missing %s)" % ",".join(mc.get("missing") or ["?"]),
            "try" if gadget_capable() and not nd else "skip (%s)" % (nd or gadget_missing_detail()),
            "try (utun for a TAP-only host)" if "relay" in kinds else "skip (missing %s)" % ",".join(rc.get("missing") or ["?"]),
            udc_possible()[1]))
    except Exception:
        ptlog.log_exc("usb device chain")


def _setup_host_any(ctx, role, orig, hotplug, power_guard):
    """HOST (TRANSMITS): an ECM/NCM interface or a FunctionFS device, whichever shows up first."""
    import net_usbrelay
    kinds = _ffs_kinds("host")
    ecm = host_net_capable()
    scan = HostScanLog("host", status=ctx.status)
    ptlog.log("usb host: waiting for FunctionFS transports %s and ECM/NCM host drivers=%s"
              % (",".join(kinds) or "none", ecm))
    if not kinds:
        return _setup_ecm(ctx, role, orig, hotplug, power_guard)
    limit = wait_limit(hotplug)
    end = None if limit is None else time.monotonic() + limit
    poll = float(os.environ.get("PT_USB_POLL", 1.0)) if os.environ.get("PT_ALLOW_TEST") == "1" else 1.0
    tick = _ffs_tick(ctx, power_guard, scan)
    ctx.status(state="waiting_usb", message="msg.waiting_usb")
    failures = []
    while end is None or time.monotonic() < end:
        ctx.check()
        tick()
        if not failures and _ffs_device_seen(kinds):
            ptlog.log("usb host: FunctionFS device found: listening before choosing (%s)" % ",".join(kinds))
            plan = _host_plan(kinds)
            got = _run_ffs(ctx, plan, "host", hotplug, tick, failures)
            if got:
                return got
            failures = failures or ["usb device link failed"]
            if not ecm:
                raise PTError("msg.usb_unsupported", "; ".join(failures + ["ecm: no usb ethernet host drivers"]))
        if ecm:
            h = find_host_iface()
            if h:
                power_guard()
                return _host_link(ctx, h)
        ctx.sleep(poll)
    if failures:
        raise PTError("msg.usb_unsupported", "; ".join(failures))
    raise PTError("msg.peer_not_found", "no USB peer (cable / OTG role?)")


def _ffs_device_seen(kinds):
    """A 1d6b:0110 FunctionFS device (TAP Device Link or relay, same descriptors) on a host port."""
    import net_usbrelay
    try:
        if net_usbrelay.ffs_device_present():
            return True
    except Exception:
        ptlog.log_exc("usbfs scan")
    if "mulink" in kinds:
        import net_mulink
        try:
            return bool(net_mulink.find_host_device())
        except Exception:
            ptlog.log_exc("mulink scan")
    return False


def _setup_ecm(ctx, role, orig, hotplug, power_guard):
    """The classic path: our ECM/NCM gadget (device) or a usb-ethernet host interface (host)."""
    own = None
    if role in ("auto", "host"):
        h = find_host_iface()
        if h:
            power_guard()
            return _host_link(ctx, h)
    if orig == "device" and not gadget_capable():            # RECEIVES already ran the preparation
        detail = ensure_gadget_support(ctx)
        if detail:
            raise PTError("msg.usb_unsupported", detail)
    can_gadget = gadget_capable()
    nd = net_gadget_detail() if can_gadget else None
    if nd:                                   # no ECM/NCM/RNDIS in the kernel: no gadget of ours, host role only
        if role == "device" or (role == "auto" and not host_net_capable()):
            raise PTError("msg.usb_unsupported", nd)
        can_gadget = False
    if role == "device" and not can_gadget:
        raise PTError("msg.usb_unsupported", gadget_missing_detail())
    if role == "host" and not host_net_capable():
        raise PTError("msg.usb_unsupported", "no usb ethernet host drivers")
    if role == "auto" and not can_gadget and not host_net_capable():
        raise PTError("msg.usb_unsupported", "neither gadget nor host drivers (%s)" % gadget_missing_detail())
    watch = scan = None
    if role != "host" and can_gadget:
        own, _created = ensure_gadget()
        watch = DeviceWatch(os.path.join(gadget_root(), GADGET), "ecm")
        deadline_wait = time.monotonic() + 3
        while not nc.iface_exists(own) and time.monotonic() < deadline_wait:
            ctx.sleep(0.2)
    limit = wait_limit(hotplug)
    end = None if limit is None else time.monotonic() + limit
    poll = float(os.environ.get("PT_USB_POLL", 1.0)) if os.environ.get("PT_ALLOW_TEST") == "1" else 1.0
    waiting = False
    if role in ("auto", "host"):
        scan = HostScanLog("host" if role == "host" else "auto")
    while end is None or time.monotonic() < end:
        ctx.check()
        if watch is not None:
            watch.tick()
        if scan is not None:
            scan.tick()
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
