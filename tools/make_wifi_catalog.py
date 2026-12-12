#!/usr/bin/env python3
"""Build src/app/pixeltether/backend/wifi_drivers.json from drivers/<id>/driver.json + the files next to it.

Each package folder holds the modules (<name>.ko), any firmware and driver.json (name, os, soc, kernel,
vermagic, bus, ids, replaces, modules, firmware_files [[file in the folder, path the driver asks for]], status,
tested_on, source). The app pins every file's SHA-256 from here and downloads the folder from the repository.
Usage: make_wifi_catalog.py [ROOT]"""
import hashlib
import json
import os
import re
import sys

BASE_URL = "https://raw.githubusercontent.com/alemoraninstitucional-debug/pixeltether/main/drivers"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


def main(root):
    ddir = os.path.join(root, "drivers")
    pkgs = []
    for pid in sorted(os.listdir(ddir)) if os.path.isdir(ddir) else []:
        d = os.path.join(ddir, pid)
        meta = os.path.join(d, "driver.json")
        if not os.path.isfile(meta):
            continue
        if not ID_RE.fullmatch(pid):
            sys.exit("bad package id: " + pid)
        m = json.load(open(meta))
        files = {}
        for fn in sorted(os.listdir(d)):
            if fn != "driver.json" and os.path.isfile(os.path.join(d, fn)) and not fn.endswith((".md", ".txt")):
                files[fn] = sha(os.path.join(d, fn))
        for mod in m["modules"]:
            if mod + ".ko" not in files:
                sys.exit("%s: %s.ko missing" % (pid, mod))
        for src, _dst in m.get("firmware_files") or []:
            if src not in files:
                sys.exit("%s: firmware %s missing" % (pid, src))
        pkgs.append({"id": pid, "name": m.get("name") or pid, "os": m.get("os") or [],
                     "soc": m.get("soc") or [], "kernel": m["kernel"], "vermagic": m["vermagic"], "bus": m["bus"],
                     "ids": [i.lower() for i in m["ids"]], "replaces": m.get("replaces") or [],
                     "modules": m["modules"], "firmware": m.get("firmware_files") or [],
                     "status": m.get("status", "untested"), "files": files,
                     "size": sum(os.path.getsize(os.path.join(d, f)) for f in files)})
        if m.get("needs_app"):        # v0.10.13 gates: older apps compare "kernel" only, so they never match these
            pkgs[-1].update({"kernel": "%s~needs-app-%s" % (m["kernel"], m["needs_app"]), "kernel_release": m["kernel"],
                             "needs_app": m["needs_app"]})
            for k in ("dt_any", "kallsyms_present", "kallsyms_absent"):
                if m.get(k):
                    pkgs[-1][k] = m[k]
    # an id two packages of the same kernel build claim (e.g. 13b1:0043 in rtw88's 8822bu and 8822cu tables) is
    # dropped from both: the app never guesses which driver a device needs; such a device keeps its own driver
    seen = {}
    for p in pkgs:
        key = (p.get("kernel_release") or p["kernel"], json.dumps(p.get("dt_any")), json.dumps(p.get("os")))
        for i in p["ids"]:
            seen.setdefault((key, i), []).append(p["id"])
    for (key, i), owners in sorted(seen.items()):
        if len(owners) > 1:
            print("ambiguous id %s (%s): left out of every package" % (i, ", ".join(owners)))
            for p in pkgs:
                if p["id"] in owners:
                    p["ids"] = [x for x in p["ids"] if x != i]
    out = os.path.join(root, "src", "app", "pixeltether", "backend", "wifi_drivers.json")
    with open(out, "w") as f:
        json.dump({"base_url": BASE_URL, "packages": pkgs}, f, indent=1, sort_keys=True)
        f.write("\n")
    with open(os.path.join(ddir, "catalog.json"), "w") as f:      # what installed apps download (newer drivers)
        json.dump({"base_url": BASE_URL, "packages": pkgs}, f, indent=1, sort_keys=True)
        f.write("\n")
    print("%s: %d packages (+ drivers/catalog.json)" % (out, len(pkgs)))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
