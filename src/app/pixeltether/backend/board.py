"""Which board this is, when it matters for advice the app gives (read-only).

R36S family (RK3326 handhelds sold as R36S and its clones / variants R33S, R35S, R36H, R36 Max, ...):
  * the DC port only charges, the OTG port carries data; no Type-C / CC controller (no role negotiation);
  * no built-in Wi-Fi (a USB Wi-Fi adapter goes in the OTG port).
So by cable it can only GIVE power (its OTG port into the other console's DC port), two R36S cannot be
linked by cable, and Wi-Fi needs a USB adapter in the same OTG port.

Detection uses the device tree only (model and compatible strings, plus the dtb file names in /boot that
the ArkOS / dArkOS images ship): the SoC must be RK3326 and an R3x name must appear as a word. Other RK3326
boards (Anbernic RG351*, ODROID-GO Advance / Super, Powkiddy RGB10, ...) never match. A clone running an
image made for another board (e.g. an RG351MP device tree) cannot be told apart and is not matched.
Device-tree strings for these images are taken from the public image layouts; not confirmed on an R36S.

RK3326 legacy-port family (v0.8.1): R36S and clones, Anbernic RG351*, ODROID-GO Advance / Super, K36,
Powkiddy RGB10 / RGB20 / RK2020, MagicX XU10, GameForce and similar: RK3326 handhelds whose USB-C shaped
OTG port has no Type-C negotiation. Two of them connected port to port may both push 5 V, which could
possibly damage the ports. Detection = RK3326 in the device-tree compatible AND the port facts below say
"legacy" (so an RK3326 board with a real Type-C controller is never flagged). The name (when known) only
labels the warning.

Port type (`legacy_port()`), from hardware facts only, read-only:
  * a /sys/class/typec port, a bound TCPC / PD driver (fusb302, husb311, rt1711h, tcpci, anx7688, ...) under
    /sys/bus/i2c/drivers, or an enabled "usb-c-connector" / TCPC node in /proc/device-tree
    -> "usb-c" (USB-C with negotiation);
  * none of those and the OTG controller is DWC2, or DWC3 with only an ID-pin extcon -> "legacy"
    (legacy wiring, no CC controller);
  * otherwise "unknown"."""
import glob
import os
import re

# an R3x family name as a word: r33s r35s r36s r36h r36max r36plus r36pro r36ultra (also "R36S" in a model)
R36_RE = re.compile(r"(?<![a-z0-9])r3[3-6](s|h|c|max|plus|pro|ultra|s-?plus)?(?![a-z0-9])", re.I)
OTHER_RK3326 = re.compile(r"rg351|odroid|rgb10|rk2020|gameforce|rgb20|magicx|xu10", re.I)
# labels for the RK3326 legacy-port family (first match wins)
FAMILY = ((R36_RE, "R36S family"), (re.compile(r"rg351", re.I), "Anbernic RG351"),
          (re.compile(r"odroid-?go|odroidgo", re.I), "ODROID-GO Advance / Super"),
          (re.compile(r"(?<![a-z0-9])k36(?![a-z0-9])", re.I), "K36"),
          (re.compile(r"rgb10|rgb20|rk2020", re.I), "Powkiddy RGB10 / RGB20 / RK2020"),
          (re.compile(r"magicx|xu10", re.I), "MagicX XU10"), (re.compile(r"gameforce", re.I), "GameForce"))
# Type-C port controllers / PD chips: a bound driver or an enabled node means a real USB-C port
TCPC = ("fusb302", "husb311", "rt1711h", "rt1715", "tcpci", "anx7688", "anx7411", "ptn5110", "tusb320",
        "hd3ss3220", "wusb3801", "sgm7220", "et7303", "stusb160", "max77759", "aw35615", "tps6598", "cros-ec-typec")


def _test():
    return os.environ.get("PT_ALLOW_TEST") == "1"


def _proc(rel):
    base = os.environ.get("PT_PROC_DIR") if _test() and os.environ.get("PT_PROC_DIR") else "/proc"
    return base + rel


def _sys(rel):
    base = os.environ.get("PT_SYS_ROOT") if _test() and os.environ.get("PT_SYS_ROOT") else "/sys"
    return base + rel


def _root(rel):
    r = os.environ.get("PT_DIAG_ROOT") if _test() else None
    return (r.rstrip("/") + rel) if r else rel


def _nul_list(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(8192)
    except OSError:
        return []
    return [x.decode("utf-8", "replace").strip() for x in raw.split(b"\0") if x.strip()]


def _dt(name):
    return _nul_list(_proc("/device-tree/" + name)) or _nul_list(_sys("/firmware/devicetree/base/" + name))


def _boot_dtbs():
    out = []
    for pat in ("/boot/*.dtb", "/boot/dtbs/*.dtb", "/flash/*.dtb"):
        out += [os.path.basename(p) for p in glob.glob(_root(pat))]
    return sorted(set(out))


def r36s():
    """(True, why) on an R36S-family board, else (False, why)."""
    compat = _dt("compatible")
    model = _dt("model")
    rk3326 = any("rk3326" in c.lower() for c in compat)
    dtbs = [d for d in _boot_dtbs() if "rk3326" in d.lower()]
    if not compat and not model:
        return False, "no device tree"
    if not rk3326 and not (not compat and dtbs):
        return False, "SoC is not RK3326"
    names = [c.split(",", 1)[-1] for c in compat] + model
    hit = [n for n in names if R36_RE.search(n)]
    if hit:
        return True, "device tree: " + ", ".join(hit[:3])
    if any(OTHER_RK3326.search(n) for n in names):
        return False, "another RK3326 board: " + ", ".join(names[:3])
    hit = [d for d in dtbs if R36_RE.search(d.lower().replace("rk3326-", "").replace("-linux", "").replace(".dtb", ""))]
    if hit and len(hit) == len(dtbs):          # a multi-board image (other dtbs too) proves nothing
        return True, "boot dtb: " + ", ".join(hit[:3])
    return False, "RK3326, not an R36S-family name (%s)" % (", ".join(names[:3]) or "-")


def _names(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _read(path, n=200):
    try:
        with open(path, "rb") as f:
            return f.read(n).decode("utf-8", "replace").replace("\0", " ").strip()
    except OSError:
        return ""


def _dt_nodes(limit=4000):
    """[(node, compatible strings, enabled)] for every device-tree node with a compatible (bounded walk)."""
    out = []
    for base in (_proc("/device-tree"), _sys("/firmware/devicetree/base")):
        if not os.path.isdir(base):
            continue
        seen = 0
        for dirpath, dirs, files in os.walk(base):
            seen += 1
            if seen > limit:
                break
            if "compatible" in files:
                st = _read(os.path.join(dirpath, "status"), 20) if "status" in files else "okay"
                out.append((os.path.relpath(dirpath, base), _nul_list(os.path.join(dirpath, "compatible")),
                            st in ("okay", "ok")))
            if dirpath[len(base):].count("/") >= 6:
                dirs[:] = []
        break                       # the first readable tree is enough
    return out


def legacy_port():
    """{"port": "usb-c" | "legacy" | "unknown", "why", "typec", "tcpc", "dt", "otg"} from hardware facts."""
    typec = [n for n in _names(_sys("/class/typec")) if n.startswith("port") and "-" not in n]
    drv = _sys("/bus/i2c/drivers")
    tcpc = []
    for d in _names(drv):
        if any(k in d.lower() for k in TCPC):
            bound = [x for x in _names(os.path.join(drv, d)) if re.match(r"^\d+-[0-9a-f]{4}$", x)]
            if bound:
                tcpc.append("%s (%s)" % (d, ", ".join(bound[:2])))
    dt = []
    for node, comp, enabled in _dt_nodes():
        if not enabled:
            continue
        for c in comp:
            cl = c.lower()
            if cl == "usb-c-connector" or any(k in cl for k in TCPC):
                dt.append("%s: %s" % (node, c))
                break
    plat = _sys("/bus/platform/drivers")
    otg = None
    if any(not x.startswith(("bind", "unbind", "uevent", "module")) for x in _names(os.path.join(plat, "dwc2"))):
        otg = "dwc2"
    elif any(not x.startswith(("bind", "unbind", "uevent", "module")) for x in _names(os.path.join(plat, "dwc3"))):
        otg = "dwc3"
    extcon_id = []
    for n in _names(_sys("/class/extcon")):
        if "USB-HOST" in _read(_sys("/class/extcon/%s/state" % n), 300):
            extcon_id.append(_read(_sys("/class/extcon/%s/name" % n), 60) or n)
    res = {"typec": typec, "tcpc": tcpc, "dt": dt[:4], "otg": otg, "extcon_id": extcon_id}
    if typec or tcpc or dt:
        why = "; ".join(x for x in ("typec: " + ", ".join(typec) if typec else "",
                                    "TCPC driver: " + ", ".join(tcpc) if tcpc else "",
                                    "device tree: " + ", ".join(dt[:2]) if dt else "") if x)
        res.update(port="usb-c", why=why)
    elif otg == "dwc2":
        res.update(port="legacy", why="no typec port, no TCPC/PD driver, no usb-c-connector node; OTG controller DWC2")
    elif otg == "dwc3":
        res.update(port="legacy", why="no typec port, no TCPC/PD driver, no usb-c-connector node; DWC3 with %s"
                   % ("an ID-pin extcon only (%s)" % ", ".join(extcon_id) if extcon_id else "no role detection"))
    else:
        res.update(port="unknown", why="no Type-C facts and no DWC2/DWC3 OTG controller bound")
    return res


def rk3326_legacy(port=None):
    """(True, family label, why) for an RK3326 handheld with a legacy-wired port, else (False, "", why)."""
    compat = _dt("compatible")
    model = _dt("model")
    if not any("rk3326" in c.lower() for c in compat):
        return False, "", "SoC is not RK3326" if compat else "no device tree"
    port = port or legacy_port()
    if port["port"] != "legacy":
        return False, "", "RK3326 but port is %s (%s)" % (port["port"], port["why"])
    names = [c.split(",", 1)[-1] for c in compat] + model
    label = "RK3326 handheld"
    for rx, name in FAMILY:
        if any(rx.search(n) for n in names):
            label = name
            break
    return True, label, "RK3326 (%s), %s" % (", ".join(names[:3]), port["why"])


def info():
    """caps block."""
    try:
        is_r36, why = r36s()
    except Exception as e:           # never fails caps
        is_r36, why = False, "error %s" % type(e).__name__
    out = {"r36s": is_r36, "why": why}
    try:
        port = legacy_port()
        fam, label, fwhy = rk3326_legacy(port)
        out.update(port=port["port"], port_why=port["why"], rk3326_legacy=fam, family=label, family_why=fwhy)
    except Exception as e:
        out.update(port="unknown", port_why="error %s" % type(e).__name__, rk3326_legacy=False, family="",
                   family_why="error")
    if is_r36 and not out["rk3326_legacy"] and out["port"] != "usb-c":
        out.update(rk3326_legacy=True, family="R36S family")   # the R36S name alone is enough for the warning
    return out
