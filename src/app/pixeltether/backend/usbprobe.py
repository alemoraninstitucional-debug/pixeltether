"""Read-only USB diagnostics: what the kernel offers for gadget / host / role / power.

`probe()` only reads sysfs, procfs and (when mounted) debugfs. It never writes anything and never
runs a command. `log_probe()` writes it to the PixelTether log (one line per section); it is called
whenever a `usb start` fails, so the log always holds the facts needed to understand why.
"""
import glob
import json
import os
import re

import ptlog

CONFIG_RE = re.compile(r"^(# )?CONFIG_(USB_GADGET|USB_CONFIGFS|USB_F_|USB_LIBCOMPOSITE|USB_FUNCTIONFS|TUN\b|"
                       r"USB_DWC3|USB_ROLE_SWITCH|CONFIGFS_FS|USB_MUSB|USB_CDC_COMPOSITE|USB_DUMMY_HCD|USB_NET_CDC|USB_USBNET)")
MODULE_RE = re.compile(r"usb|gadget|composite|dwc|^tun$|configfs|_f_|rndis|ecm|ncm|cdc|musb|typec|role|extcon", re.I)


def _sys():
    import broker
    return broker.sys_root()


def _proc():
    import broker
    return broker.proc_dir()


# sysfs attributes whose READ handler acts (Allwinner BSP usb manager switches the USB role and can
# hang the console): never opened, by name, anywhere in the probe or the report.
try:
    from broker import ACTION_ON_READ
except Exception:                                   # standalone copy without the broker: same set
    ACTION_ON_READ = frozenset(("usb_host", "usb_device", "usb_null", "hw_scan_debug"))


def _rd(path, limit=200):
    if os.path.basename(path) in ACTION_ON_READ:
        return None
    try:
        with open(path, "rb") as f:
            return f.read(limit * 4).decode("utf-8", "replace").replace("\0", "").strip()[:limit]
    except OSError:
        return None


def typec_lines():
    """One line per Type-C port: roles as the kernel shows them ("[host] device"), the port type, the
    power operation mode and whether a partner is attached. Read-only (no role file is written here)."""
    base = os.path.join(_sys(), "class", "typec")
    out = []
    for n in _names(base):
        if "-" in n:                       # port0-partner / port0-cable: reported with their port
            continue
        attrs = []
        for k in ("data_role", "power_role", "port_type", "power_operation_mode", "vconn_source"):
            v = _rd(os.path.join(base, n, k))
            if v:
                attrs.append("%s=%s" % (k, v))
        partner = os.path.isdir(os.path.join(base, n + "-partner"))
        out.append("%s: %s partner=%s" % (n, " ".join(attrs) or "(no attributes)", "yes" if partner else "no"))
    return out


def _names(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def configfs_dir():
    return os.environ.get("PT_CONFIGFS") or "/sys/kernel/config"


def udc_dir():
    return os.environ.get("PT_UDC_DIR") or "/sys/class/udc"


def mounted_type(path):
    """Filesystem type mounted exactly at path (from mountinfo), else None."""
    src = os.environ.get("PT_MOUNTINFO") if os.environ.get("PT_ALLOW_TEST") == "1" and os.environ.get("PT_MOUNTINFO") \
        else "/proc/self/mountinfo"
    try:
        with open(src) as f:
            for line in f:
                head, sep, tail = line.partition(" - ")
                parts = head.split()
                if sep and len(parts) >= 5 and parts[4] == path:
                    return tail.split()[0] if tail.split() else None
    except OSError:
        pass
    return None


def kernel_config():
    """The kernel config lines we care about, or None when /proc/config.gz is not readable."""
    p = os.path.join(_proc(), "config.gz")
    try:
        import gzip
        with gzip.open(p, "rt", errors="replace") as f:
            return [ln.strip() for ln in f if CONFIG_RE.match(ln)]
    except (OSError, EOFError, ValueError):
        return None


def kernel_has(lines, symbol):
    """True when CONFIG_<symbol> is y or m in the config lines."""
    for ln in lines or []:
        if re.match(r"^CONFIG_%s=[ym]$" % re.escape(symbol), ln):
            return True
    return False


def device_tree_modes(limit=3000):
    """[{"node", "dr_mode"}] of the device-tree nodes that have a dr_mode property (usb controllers)."""
    root = os.path.join(_proc(), "device-tree")
    out, seen = [], 0
    for dirpath, dirs, files in os.walk(root):
        seen += 1
        if seen > limit:
            break
        if "dr_mode" in files:
            out.append({"node": os.path.relpath(dirpath, root), "dr_mode": _rd(os.path.join(dirpath, "dr_mode"), 40)})
        if dirpath[len(root):].count("/") >= 4:
            dirs[:] = []
    return out[:40]


def probe():
    """Everything below as one JSON-able dict. Read-only."""
    s = _sys()
    d = {}
    ud = udc_dir()
    d["udc"] = [{"name": n, "state": _rd(os.path.join(ud, n, "state"), 40)} for n in _names(ud)]
    cf = configfs_dir()
    d["configfs"] = {"path": cf, "mounted": mounted_type(cf) == "configfs" or bool(_names(cf)),
                     "usb_gadget": os.path.isdir(os.path.join(cf, "usb_gadget")),
                     "gadgets": _names(os.path.join(cf, "usb_gadget"))}
    d["usb_role"] = {os.path.basename(os.path.dirname(p)): _rd(p, 40)
                     for p in sorted(glob.glob(s + "/class/usb_role/*/role"))}
    try:
        import broker
        d["role_switches"] = [{"kind": k, "path": p, "value": _rd(p, 60)} for k, p, _r, _t in broker.role_paths()]
    except Exception:
        d["role_switches"] = []
    d["dwc3"] = {"platform": [n for n in _names(s + "/bus/platform/devices") if "dwc3" in n],
                 "dt_dr_mode": device_tree_modes()}
    fsl = (_rd(os.path.join(_proc(), "filesystems"), 4000) or "").split()
    d["filesystems"] = {"configfs": "configfs" in fsl, "functionfs": "functionfs" in fsl,
                        "readable": bool(fsl)}
    try:
        import net_usb
        d["selection"] = net_usb.selection()           # what was chosen and WHY
    except Exception as e:
        d["selection"] = "error: %s: %s" % (type(e).__name__, e)
    cfg = kernel_config()
    d["kernel_config"] = cfg if cfg is not None else "unreadable"
    mods = []
    for ln in (_rd(os.path.join(_proc(), "modules"), 200000) or "").splitlines():
        f = ln.split()
        if f and MODULE_RE.search(f[0]):
            mods.append("%s %s" % (f[0], f[2] if len(f) > 2 else ""))
    d["modules"] = mods[:80]
    d["regulators"] = [{"name": _rd(os.path.join(s, "class/regulator", n, "name"), 60),
                        "state": _rd(os.path.join(s, "class/regulator", n, "state"), 20)}
                       for n in _names(s + "/class/regulator")][:120]
    d["power_supply"] = [{"name": n, "type": _rd(os.path.join(s, "class/power_supply", n, "type"), 20),
                          "online": _rd(os.path.join(s, "class/power_supply", n, "online"), 4)}
                         for n in _names(s + "/class/power_supply")][:40]
    d["extcon"] = [{"name": _rd(os.path.join(s, "class/extcon", n, "name"), 60) or n,
                    "state": (_rd(os.path.join(s, "class/extcon", n, "state"), 160) or "").replace("\n", ";")}
                   for n in _names(s + "/class/extcon")][:20]
    return d


def log_probe(why="", d=None):
    """The probe, one log line per section. Never raises."""
    try:
        d = d or probe()
        ptlog.log("usb probe (%s)" % (why or "diagnostics"))
        for k, v in d.items():
            text = json.dumps(v, sort_keys=True)
            for i in range(0, max(len(text), 1), 1700):      # ptlog cuts a line at 2000 characters
                ptlog.log("usb probe %s%s: %s" % (k, "" if i == 0 else " (cont.)", text[i:i + 1700]))
        return d
    except Exception:
        ptlog.log_exc("usb probe")
        return None


# ------------------------------------------------------------------ summary + plain-text report (UI screen)
ROLE_METHOD = {"usb_role": "usb_role", "rk_otg_mode": "otg_mode", "musb": "musb", "dwc_debugfs": "dwc3",
               "sunxi_otg_role": "otg_role"}
NET_FUNCS = (("ecm", "ECM"), ("ncm", "NCM"), ("rndis", "RNDIS"), ("eem", "EEM"), ("fs", "FS"))


def net_functions(cfg):
    """Gadget functions the kernel has: config y/m, a loaded usb_f_* module or a module file."""
    s = _sys()
    import broker
    out = []
    for fn, sym in NET_FUNCS:
        have = kernel_has(cfg, "USB_F_" + sym) or os.path.isdir("%s/module/usb_f_%s" % (s, fn))
        if not have:
            try:
                import net_usb
                have = bool(glob.glob("%s/*/kernel/drivers/usb/gadget/function/usb_f_%s.ko*" % (net_usb.lib_modules(), fn)))
            except Exception:
                pass
        if have:
            out.append(fn)
    return out


def summary(d=None):
    """The facts the UI shows, in one flat dict. Read-only: never mounts, never writes."""
    import net_usb
    d = d or probe()
    cfg = kernel_config()
    cf = configfs_dir()
    fs = d.get("filesystems", {})
    if d["configfs"]["usb_gadget"]:
        configfs = "mounted"
    elif fs.get("configfs") and os.path.isdir(cf):
        configfs = "mountable"
    else:
        configfs = "missing"
    sw = net_usb.role_switch()
    pw = net_usb.usb_power()
    try:
        roles = net_usb.usb_roles()
    except Exception:
        roles = {"receive": False, "transmit": False}
    try:
        import net_mulink
        mc = net_mulink.caps()
    except Exception:
        mc = {"device": False, "host": False, "missing": ["error"]}
    can_mulink = bool(mc.get("device") or mc.get("host"))
    try:
        import net_usbrelay
        rc = net_usbrelay.caps(probe=False)
    except Exception:
        rc = {"device": False, "host": False, "missing": ["error"]}
    relay_rx = bool((roles.get("relay") or {}).get("device"))
    relay_tx = bool(rc.get("host"))
    nd = net_usb.net_gadget_detail()
    try:
        import net_muos
        muos_native = bool(net_muos.is_muos())
    except Exception:
        muos_native = False
    reason = "ok"
    if muos_native:
        reason = "muos_native"                        # muOS Device Link does the cable, not this app
    elif not net_usb.udcs():
        reason = net_usb.gadget_missing_detail() if sw is None else "no UDC listed (device role not set yet)"
    elif not net_usb.gadget_capable():
        reason = net_usb.gadget_missing_detail()
    elif nd and not mc.get("device") and not relay_rx:
        reason = nd                                   # controller fine, but no kernel network gadget at all
    elif configfs != "mounted":
        reason = "configfs not mounted (mounted at start)"
    elif not roles.get("transmit"):
        reason = "cannot transmit: no role control or no port-specific power signal"
    lp = _port()
    return {"udc": [u["name"] for u in d["udc"]], "configfs": configfs, "net_functions": net_functions(cfg),
            "mulink": can_mulink, "role_method": ROLE_METHOD.get(sw[0]) if sw else None,
            "role_path": sw[1] if sw else None, "vbus_out": pw["vbus_out"], "vbus_source": pw["out_source"],
            "power_in": pw["power_in"], "power_source": pw["in_source"],
            "in_otg_specific": pw["in_otg_specific"], "can_receive": bool(roles.get("receive")),
            "can_transmit": bool(roles.get("transmit")), "can_mulink": can_mulink,
            "mulink_missing": mc.get("missing", []), "reason": reason,
            "relay": bool(relay_rx or relay_tx), "relay_receive": relay_rx, "relay_transmit": relay_tx,
            "relay_missing": rc.get("missing", []),
            "net_gadget_info": nd,                    # informational once the relay / Device Link can receive
            "muos_native": muos_native, "port_type": lp["port"], "port_why": lp["why"]}


def _port():
    """board.legacy_port(), never raising (cached for one summary call by the caller's speed needs)."""
    try:
        import board
        return board.legacy_port()
    except Exception as e:
        return {"port": "unknown", "why": "error %s" % type(e).__name__}


def _dmesg_usb(n=40):
    """The last n usb-related kernel log lines (read-only; `dmesg` is only run on a real system)."""
    if os.environ.get("PT_ALLOW_TEST") == "1":
        text = _rd(os.environ.get("PT_DMESG_FILE", ""), 100000) if os.environ.get("PT_DMESG_FILE") else ""
    else:
        try:
            import subprocess
            text = subprocess.run(["dmesg"], capture_output=True, text=True, timeout=1.0).stdout
        except Exception:
            text = ""
    return [ln for ln in text.splitlines() if re.search(r"usb|dwc3|udc|gadget|otg|musb|typec", ln, re.I)][-n:]


def _usb_devices():
    out = []
    base = _sys() + "/bus/usb/devices"
    for n in _names(base):
        v, p = _rd(os.path.join(base, n, "idVendor"), 8), _rd(os.path.join(base, n, "idProduct"), 8)
        if v and p:
            out.append("%s %s:%s %s" % (n, v, p, _rd(os.path.join(base, n, "product"), 60) or ""))
    return out


def _net_links():
    base = _sys() + "/class/net"
    out = []
    for n in _names(base):
        drv = os.path.basename(os.path.realpath(os.path.join(base, n, "device", "driver")))
        out.append("%s state=%s mac=%s driver=%s" % (n, _rd(os.path.join(base, n, "operstate"), 12),
                                                     _rd(os.path.join(base, n, "address"), 20),
                                                     drv if os.path.exists(os.path.join(base, n, "device")) else "-"))
    return out


def _control_files():
    """Every role control file there is, with its raw value, also the ones we would never write."""
    import broker
    out = []
    for kind, sufs, _rx, _tx in broker.ROLE_KINDS:
        for suf in sufs:
            for p in sorted(glob.glob(_sys() + suf)):
                out.append("%s %s = %s" % (kind, p, _rd(p, 60)))
    return out


def _sunxi_usbc():
    """ls of every usbc0 directory an Allwinner BSP may expose, with the small text attributes' values
    (read-only): tells the next field diag where the role control really is."""
    out, seen = [], set()
    for pat in ("/devices/platform/soc*/usbc0", "/devices/platform/soc*/*/usbc0", "/devices/platform/usbc0",
                "/bus/platform/devices/*usbc0*"):
        for d in sorted(glob.glob(_sys() + pat)):
            real = os.path.realpath(d)
            if real in seen or not os.path.isdir(d):
                continue
            seen.add(real)
            out.append("%s:" % d)
            for n in _names(d):
                p = os.path.join(d, n)
                # NEVER read usb_host / usb_device / usb_null / hw_scan_debug: on the Allwinner BSP their
                # *read* handler switches the USB role (and can hang the console). Names only.
                if os.path.isfile(p) and n in ("otg_role", "role", "mode", "otg_mode", "dr_mode"):
                    out.append("  %s = %s" % (n, _rd(p, 60)))
                else:
                    out.append("  %s%s" % (n, "/" if os.path.isdir(p) else ""))
    return out


def _drivevbus_consumers():
    """Regulators named *drivevbus*: state, users, consumer links (who switches VBUS on that PMIC)."""
    out = []
    base = _sys() + "/class/regulator"
    for n in _names(base):
        d = os.path.join(base, n)
        nm = _rd(os.path.join(d, "name"), 60)
        if "drivevbus" not in nm.lower():
            continue
        cons = [e for e in _names(d) if os.path.islink(os.path.join(d, e)) and e not in ("device", "subsystem", "supply")]
        out.append("%s (%s) state=%s num_users=%s consumers=%s" % (
            nm, n, _rd(os.path.join(d, "state"), 20), _rd(os.path.join(d, "num_users"), 10),
            ", ".join("%s->%s" % (e, os.path.basename(os.path.realpath(os.path.join(d, e)))) for e in cons) or "-"))
    return out


def report_text(d=None, s=None):
    """The full plain-text report (system, model, udc, usb_role, configfs, dr_mode, otg_mode files, kernel
    config USB lines, modules, tun, regulators, power_supply, extcon, typec, net links, usb devices, usb
    dmesg) and the chosen-and-why section. Never contains NUL bytes."""
    d = d or probe()
    s = s or summary(d)
    L = []

    def sec(title, lines):
        L.append("== %s ==" % title)
        L.extend(lines if lines else ["(none)"])
        L.append("")
    try:
        un = os.uname()
        system = ["%s %s %s" % (un.sysname, un.release, un.machine)]
    except Exception:
        system = []
    osr = _rd("/etc/os-release", 600) if os.environ.get("PT_ALLOW_TEST") != "1" else _rd(os.path.join(_proc(), "os-release"), 600)
    system += (osr or "").splitlines()[:4]
    sec("system", system)
    sec("model", [_rd(os.path.join(_proc(), "device-tree/model"), 100) or "(no device-tree model)"])
    sec("udc", ["%s state=%s" % (u["name"], u["state"]) for u in d["udc"]])
    sec("usb_role", ["%s = %s" % kv for kv in sorted(d["usb_role"].items())])
    cfd = d["configfs"]
    sec("configfs", ["path=%s mounted=%s usb_gadget=%s gadgets=%s" % (cfd["path"], cfd["mounted"], cfd["usb_gadget"],
                                                                     ",".join(cfd["gadgets"]) or "-"),
                     "filesystems: configfs=%s functionfs=%s" % (d["filesystems"]["configfs"], d["filesystems"]["functionfs"])])
    sec("dr_mode", ["%s = %s" % (x["node"], x["dr_mode"]) for x in d["dwc3"]["dt_dr_mode"]]
        + ["dwc3 platform devices: " + (", ".join(d["dwc3"]["platform"]) or "-")])
    sec("otg_mode / role control files", _control_files())
    cfg = d["kernel_config"]
    sec("kernel config (USB lines)", cfg if isinstance(cfg, list) else ["/proc/config.gz not readable"])
    sec("modules", d["modules"])
    try:
        import net_mulink
        tun = os.path.exists(net_mulink._p("/dev/net/tun"))
    except Exception:
        tun = False
    sec("tun", ["/dev/net/tun %s" % ("present" if tun else "missing")])
    try:
        import net_usbrelay
        rcap = net_usbrelay.caps(probe=False)
        sec("usb relay (no TUN / no network gadget needed)",
            ["device=%s host=%s missing=%s" % (rcap["device"], rcap["host"], ",".join(rcap["missing"]) or "-"),
             "loopback %s/%s: %s" % (net_usbrelay.LOCAL_ADDR, net_usbrelay.PEER_ADDR,
                                     "ok" if net_usbrelay.loopback_ok() else "unavailable")])
    except Exception as e:
        sec("usb relay", ["error: %s" % e])
    sec("regulators", ["%s state=%s" % (r["name"], r["state"] or "") for r in d["regulators"]])
    sec("sunxi usbc0 (role control discovery)", _sunxi_usbc())
    sec("platform devices (usb)", [n for n in _names(_sys() + "/bus/platform/devices") if "usb" in n.lower()])
    sec("drivevbus regulator consumers (read-only)", _drivevbus_consumers())
    sec("power_supply", ["%s type=%s online=%s" % (p["name"], p["type"], p["online"]) for p in d["power_supply"]])
    sec("extcon", ["%s: %s" % (e["name"], e["state"]) for e in d["extcon"]])
    sec("typec (read-only: data_role / power_role / port_type / partner)", typec_lines())
    lp = _port()
    try:
        import board
        fam = board.rk3326_legacy(lp) if "typec" in lp else (False, "", "")
    except Exception:
        fam = (False, "", "")
    sec("port type (read-only facts)", ["port: %s (%s)" % (
        {"usb-c": "USB-C with negotiation", "legacy": "legacy wiring (no CC controller)"}.get(lp["port"], "unknown"),
        lp["why"])] + ["%s: %s" % (k, ", ".join(lp.get(k) or []) or "-") for k in ("typec", "tcpc", "dt", "extcon_id")]
        + ["otg controller: %s" % (lp.get("otg") or "-")]
        + (["RK3326 legacy-port family: %s (%s)" % (fam[1], fam[2])] if fam[0] else []))
    sec("usb_role (read-only)", ["%s: %s" % (n, _rd(os.path.join(_sys(), "class", "usb_role", n, "role")) or "?")
                                 for n in _names(_sys() + "/class/usb_role")])
    sec("net links", _net_links())
    sec("usb devices", _usb_devices())
    sec("dmesg (usb, last 40)", _dmesg_usb())
    sel = d.get("selection")
    chosen = []
    if isinstance(sel, dict):
        for k, v in sel.items():
            chosen.append("%s: %s" % (k, json.dumps(v, sort_keys=True)))
    else:
        chosen.append(str(sel))
    sec("chosen and why", chosen)
    sec("summary", ["%s: %s" % (k, json.dumps(v)) for k, v in s.items()])
    return "\n".join(L).replace("\0", "")


def full_probe():
    """{"summary", "raw", "probe"} for `ptctl usb probe`, also written to the log."""
    d = probe()
    s = summary(d)
    raw = report_text(d, s)
    ptlog.log("usb probe summary: %s" % json.dumps(s, sort_keys=True))
    log_probe("usb probe", d)
    return {"summary": s, "raw": raw, "probe": d}
