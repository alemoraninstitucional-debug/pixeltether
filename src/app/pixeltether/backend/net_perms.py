"""`ptctl perms`: read-only report of what this console lets PixelTether do.

Plain facts: firmware, version, arch, retroarch_elf, euid, user, net_manager, auth.
Capabilities (value "ok" or "missing:<what>"): wifi_direct, softap, usb_gadget, ip_config, qos,
powersave, cores_dir_access, default_core_support.
Nothing is changed; firmware.py / retroarch.py (cores workstream) are used when importable.
"""
import os
import platform
import socket

import broker
import net_common as nc


def _ok(cond, missing):
    return "ok" if cond else "missing:" + missing


def _firmware():
    try:
        import firmware
        return firmware.detect()
    except Exception:
        return None


def _retroarch(fw):
    try:
        import retroarch
        r = retroarch.detect("/", fw)
        if r.get("found"):
            return r.get("exe_real") or r.get("exe")
    except Exception:
        pass
    return None


def net_manager():
    if broker.which("nmcli"):
        return "networkmanager"
    if broker.which("connmanctl"):
        return "connman"
    if nc.ctrl_paths():
        return "wpa_supplicant"
    return "unknown"


def report():
    fw = _firmware()
    mode = broker.auth_mode()[0]
    root_ok = mode != "none"
    need = "root (PT_ESUDO empty and not root)"
    try:
        import pwd
        user = pwd.getpwuid(os.geteuid()).pw_name
    except Exception:
        user = str(os.geteuid())
    import net_usb
    det = net_usb.usb_detect()
    wifi = []
    try:
        wifi = broker.list_interfaces()["wifi"]
    except Exception:
        pass
    ps = None
    if broker.which("iw"):
        for w in wifi:
            if broker.get_power_save(w["name"]) is not None:
                ps = w["name"]
                break
    import net_wfd
    wfd_mode = net_wfd.wifi_direct_mode()
    p2p = wfd_mode != "none"
    softap = bool(broker.which("iw") and (broker.which("hostapd") or broker.which("wpa_supplicant")))
    fid = (fw or {}).get("id") or nc.firmware_id()
    cores_dir = (fw or {}).get("cores_dir")
    da = (fw or {}).get("default_assign") or {}
    return {
        "firmware": fid,
        "version": (fw or {}).get("version"),
        "arch": platform.machine() or None,
        "retroarch_elf": _retroarch(fw),
        "euid": os.geteuid(),
        "user": user,
        "net_manager": net_manager(),
        "auth": mode,
        "wifi_direct": _ok(root_ok and p2p, need if not root_ok else "p2p wpa_supplicant, NetworkManager, ConnMan, iwd or hostapd"),
        "wifi_direct_mode": wfd_mode,
        "usb_roles": net_usb.usb_roles(),
        "softap": _ok(root_ok and softap, need if not root_ok else "iw+hostapd/wpa_supplicant"),
        "usb_gadget": _ok(root_ok and det["gadget"], need if not root_ok else (det["gadget_reason"] or "gadget")),
        "ip_config": _ok(root_ok and bool(broker.which("ip")), need if not root_ok else "ip"),
        "qos": _ok(hasattr(socket, "SO_PRIORITY"), "SO_PRIORITY"),
        "powersave": _ok(root_ok and ps is not None,
                         need if not root_ok else ("iw" if not broker.which("iw") else "wifi power_save query")),
        "cores_dir_access": _ok(bool(cores_dir) and bool((fw or {}).get("cores_writable")),
                                "writable cores directory" if cores_dir else "cores directory (firmware unknown)"),
        "default_core_support": _ok(bool(da.get("method")), "default-core assignment method"),
        "backend_integrity": broker.check_backend_integrity()[:3],
        "backend_integrity_note": broker.INTEGRITY_NOTES[:1],     # e.g. check skipped on exFAT/vfat
    }
