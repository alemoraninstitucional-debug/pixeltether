#!/usr/bin/env python3
"""Fake backend CLI for UI tests/previews (env PIXELTETHER_PTCTL=<this file>).

PT_FAKE_LOG       file: every invocation is appended (space-joined args, without --json)
PT_FAKE_AIR       directory shared by two simulated consoles (Wi-Fi automatic search): with PT_FAKE_ID,
                  PT_FAKE_NAME and PT_FAKE_STATUS (that console's status.json) the wifi-direct commands
                  announce / scan / join / decline through files there and write both status files.
PT_FAKE_SCENARIO  JSON file: {"<args or first word>": {"reply": {...}, "exit": 0, "sleep": 0}}
                  Lookup order: full argument string, first two words, first word.

Replies follow the ptctl JSON contract (backend/contract.py). Defaults describe a healthy, connected-capable
console; scenarios override single commands. A DEFAULT value may be a callable(args) -> dict.
"""
import json
import os
import sys
import time

CORE_FILES = ["gpsp_pixeltether_libretro.so", "gambatte_pixeltether_libretro.so"]

PROFILES = ("normal", "low_latency", "turbo", "auto")


def profile_set(args):
    name = args[2] if len(args) > 2 else "normal"
    if name not in PROFILES:
        return {"error": "msg.bad_args", "detail": "profile"}
    return {"profile": name,
            "applied": ["power_save=off", "tx_queue=high", "rts_threshold=off"] if name != "normal" else ["defaults"],
            "unsupported": ["tx_power"] if name == "turbo" else [],
            "failed": []}


DEFAULT = {
    "caps": {"root": True, "sudo": False, "wifi_p2p": True, "softap": True, "usb_gadget": True,
             "usb_host_net": False, "lan": True, "firmware": "muos", "notes": []},
    "wifi-direct scan": {"peers": [{"addr": "aa:bb:cc:00:11:22", "name": "Console-Blue"},
                                   {"addr": "aa:bb:cc:33:44:55", "name": "Console-Red"}]},
    "board": {"board": {"r36s": False, "why": "fake", "port": "usb-c", "port_why": "fake", "rk3326_legacy": False,
                        "family": "", "family_why": "fake"}},
    "wifi-direct connect": {"started": True},
    "wifi-direct listen": {"started": True},
    "wifi-direct stop": {"stopped": True},
    "wifi-direct restore": {"restored": True},
    "wifi baseline": {"baseline": {"state": {"stack": "nmcli", "radio": True, "network": "x", "tether": False}}},
    "wifi state": {"state": {"stack": "nmcli", "radio": True, "network": None, "tether": False},
                   "baseline": {"stack": "nmcli", "radio": True, "network": "x", "tether": False}, "overrides": {}},
    "wifi set": lambda args: {"item": args[2], "on": args[3] == "on",
                              "state": {"radio": args[3] == "on" if args[2] == "radio" else True,
                                        "tether": args[3] == "on" if args[2] == "tether" else False}},
    "usb probe": {"summary": {'udc': 'fcc00000.dwc3', 'configfs': 'mountable', 'net_functions': ['ecm', 'ncm'], 'mulink': True, 'role_method': 'otg_mode', 'role_path': 'fe8a0000.usb2-phy', 'vbus_out': False, 'vbus_source': 'otg_switch', 'power_in': False, 'power_source': 'extcon fe8a0000.usb2-phy', 'can_receive': True, 'can_transmit': True, 'can_mulink': True, 'reason': None}, "raw": "udc: fcc00000.dwc3\nconfigfs: mountable\nnet: ecm ncm\n"},
    "diag full": dict({"summary": {'udc': 'fcc00000.dwc3', 'configfs': 'mountable', 'net_functions': ['ecm', 'ncm'], 'mulink': True, 'role_method': 'otg_mode', 'role_path': 'fe8a0000.usb2-phy', 'vbus_out': False, 'vbus_source': 'otg_switch', 'power_in': False, 'power_source': 'extcon fe8a0000.usb2-phy', 'can_receive': True, 'can_transmit': True, 'can_mulink': True, 'reason': None}, "raw": "udc: fcc00000.dwc3\nconfigfs: mountable\nnet: ecm ncm\n"}, wifi={"ap": True, "p2p": True, "p2p_go": True, "p2p_client": True, "stack": "connmand",
                                    "running": ["connmand", "wpa_supplicant"], "ifaces": ["wlan0"]}),
    "name new": {"device_name": "green456", "previous": "blue123"},
    "usb power": {"vbus_out": False, "power_in": False, "role": "device"},
    "usb power-off": {"vbus_out": False, "power_in": False, "role": "device"},
    "usb start": {"started": True, "state": "waiting_usb", "message": "msg.waiting_usb"},
    "hotspot start": {"started": True, "ssid": "PT-3F9A", "passphrase": "k7Qm-82xz-Rp4D"},
    "hotspot join": {"started": True},
    "lan start": {"started": True},
    # diagnostics (runs in linkd): start -> running; `diag status` reports progress / result
    "diag": {"started": True, "state": "running", "progress": 0.0, "sent": 0, "total": 400},
    "diag status": {"state": "done", "result": {
        "min": 1.1, "p50": 3.2, "p95": 6.8, "p99": 9.4, "p999": 14.2, "max": 18.7, "jitter": 0.8,
        "loss": 0.0, "dup": 0, "reorder": 0, "throughput": 4.6, "cpu": 11.5,
        "signal_dbm": -52, "freq_mhz": 5180, "width_mhz": 40, "count": 400}},
    "diag cancel": {"cancelled": True, "message": "msg.diag_cancelled"},
    "disconnect": {"ok": True},
    "rom-share": {"ok": True},
    "status": {"state": "idle"},
    "pair status": {"state": "pending", "code": "4827", "local_confirmed": False,
                    "peer_confirmed": False, "auto": False, "seconds_left": 42},
    "pair confirm": {"confirmed": True},
    "pair reject": {"rejected": True},
    "profile get": {"profile": "normal", "session_active": False},
    "profile set": profile_set,
    "perms": {"firmware": "muos", "version": "2410.1", "arch": "aarch64", "retroarch_elf": "ok",
              "euid": 0, "user": "root", "net_manager": "wpa_supplicant", "auth": "root",
              "wifi_direct": "ok", "softap": "ok", "usb_gadget": "ok", "ip_config": "ok", "qos": "ok",
              "powersave": "ok", "cores_dir_access": "ok", "default_core_support": "ok"},
    "protection check": {"incompatible": [], "can_suspend": [], "cannot": []},
    "protection apply": {"applied": True, "suspended": ["rewind_enable"], "refused": []},
    "protection restore": {"restored": True},
    "cores list": {"cores": [
        {"name": CORE_FILES[0], "installed": True, "systems": ["gba"],
         "default_for": ["gba"], "version": "0.7", "can_restore": True},
        {"name": CORE_FILES[1], "installed": False, "systems": ["gb", "gbc"]}]},
    "cores info": {"install_plan": {"strategy": "direct", "can_install": True, "blocker": None,
                                    "blocker_detail": None, "needs_authorization": None,
                                    "persistent": True, "active_after_reboot": False,
                                    "needs_frontend_restart": False, "register_supported": None}},
    "cores install": {"installed": CORE_FILES, "core_dir": "/mnt/mmc/MUOS/core",
                      "default_supported": True, "warnings": []},
    "cores update": {"updated": CORE_FILES, "unchanged": []},
    "cores restore": {"restored": CORE_FILES},
    "cores scan": {"found": [
        {"path": "/mnt/mmc/MUOS/core/gpsp_libretro.so", "name": "gpsp_libretro.so", "core": "gpsp", "arch": "aarch64",
         "writable": True, "reason": None, "sha256": "a" * 64, "is_ours": False},
        {"path": "/mnt/sdcard/core/gambatte_libretro.so", "name": "gambatte_libretro.so", "core": "gambatte",
         "arch": "aarch64", "writable": False, "reason": "read_only", "sha256": "b" * 64, "is_ours": False}],
        "elapsed_s": 1.2, "truncated": False},
    "cores replace": {"replaced": [{"path": "/mnt/mmc/MUOS/core/gpsp_libretro.so", "core": "gpsp"}],
                      "skipped": [{"path": "/mnt/sdcard/core/gambatte_libretro.so", "reason": "read_only"}],
                      "already_ours": [], "unchanged": []},
    "cores replaced": {"entries": [
        {"path": "/mnt/mmc/MUOS/core/gpsp_libretro.so", "name": "gpsp_libretro.so", "core": "gpsp",
         "state": "replaced", "reinstall": False}], "count": 1},
    "cores restore-originals": {"restored": ["/mnt/mmc/MUOS/core/gpsp_libretro.so"], "unchanged": [],
                                "replaced_by_other": [], "discarded": [], "failed": [], "remaining": 0},
    "cores restore-default": {"ok": True}, "cores uninstall": {"ok": True},
}


def _wst(path, **kw):
    st = {"version": 1, "state": "idle", "transport": None, "role": None, "message": None, "daemon_pid": None}
    st.update(kw)
    with open(path, "w") as f:
        json.dump(st, f)


def air(args):
    """Two consoles in one directory: <id>.ap = an announcement (name, call, status path)."""
    d = os.environ.get("PT_FAKE_AIR")
    if not d or not args:
        return None
    me = os.environ.get("PT_FAKE_ID", "0000")
    name = os.environ.get("PT_FAKE_NAME", me)
    mine = os.environ.get("PT_FAKE_STATUS")
    own_ap = os.path.join(d, me + ".ap")
    j = " ".join(args)

    def read(p):
        try:
            with open(p) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    if j.startswith("wifi-direct scan"):
        peers = []
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".ap") and fn != me + ".ap":
                a = read(os.path.join(d, fn))
                ssid = "PixelTether-%s-%s%s" % (a["name"], a["id"], ("." + a["call"]) if a.get("call") else "")
                peers.append({"addr": "ap:" + ssid, "name": a["name"], "id": a["id"], "calling": a.get("call")})
        return {"peers": peers, "self_id": me}
    if j.startswith("wifi-direct listen"):
        call = args[args.index("--call") + 1] if "--call" in args else None
        with open(own_ap, "w") as f:
            json.dump({"id": me, "name": name, "call": call, "status": mine}, f)
        _wst(mine, state="connecting", transport="wifi-direct", role="host")
        return {"started": True}
    if j.startswith("wifi-direct connect"):
        tid = args[2].split(".")[0].rsplit("-", 1)[-1]
        ap_file = os.path.join(d, tid + ".ap")
        a = read(ap_file)
        if not a:
            _wst(mine, state="error", transport="wifi-direct", message="msg.peer_not_found")
            return {"started": True}
        os.unlink(ap_file)
        if "--decline" in args:
            _wst(a["status"], state="error", transport="wifi-direct", message="msg.pair_rejected")
            _wst(mine, state="error", transport="wifi-direct", message="msg.link_declined_sent")
        else:
            _wst(a["status"], state="connected", transport="wifi-direct", role="host", peer_name=name)
            _wst(mine, state="connected", transport="wifi-direct", role="guest", peer_name=a["name"])
        return {"started": True}
    if j in ("wifi-direct stop", "wifi-direct restore", "disconnect"):
        if os.path.exists(own_ap):
            os.unlink(own_ap)
        if j == "disconnect" or read(mine).get("state") != "connected":
            _wst(mine, state="idle", message="msg.disconnected")
        return {"ok": True}
    return None


def main():
    args = [a for a in sys.argv[1:] if a != "--json"]
    log = os.environ.get("PT_FAKE_LOG")
    if log:
        with open(log, "a") as f:
            f.write(" ".join(args) + "\n")
    a = air(args)
    if a is not None:
        print(json.dumps(a))
        return 0
    scn = {}
    p = os.environ.get("PT_FAKE_SCENARIO")
    if p and os.path.exists(p):
        with open(p) as f:
            scn = json.load(f)
    key2 = " ".join(args[:2])
    entry = None
    for src in (scn, {k: {"reply": v} for k, v in DEFAULT.items()}):
        for k in (" ".join(args), key2, args[0] if args else ""):
            if k in src:
                entry = src[k]
                break
        if entry:
            break
    if entry is None:
        print(json.dumps({"error": "msg.unknown_error", "detail": "unknown command"}))
        return 2
    if entry.get("sleep"):
        time.sleep(entry["sleep"])
    reply = entry.get("reply", {})
    if callable(reply):
        reply = reply(args)
    print(json.dumps(reply))
    return entry.get("exit", 1 if isinstance(reply, dict) and "error" in reply else 0)


if __name__ == "__main__":
    sys.exit(main())
