#!/usr/bin/env python3
"""Make drivers/<id>/ packages from Realtek vendor USB driver builds (tools/build_realtek_vendor.sh output).

Usage: build_vendor_packages.py BUILD_ROOT OUT_DIR PREFIX KERNEL VERMAGIC OS SOC NEEDS_APP GATES_JSON
  GATES_JSON: {"dt_any": [...], "kallsyms_present": [...], "kallsyms_absent": [...]} (tells apart kernel builds that
  share one release, e.g. RK3326 4.4.189 "rg351" and "odroidgoA").
Each package holds one module (the vendor driver embeds its firmware); ids come from the driver's own USB table
(the module's own alias table). The same module name as the firmware's own driver goes in "replaces"."""
import json
import os
import re
import shutil
import subprocess
import sys

CHIP_OF = {"8821cu": "RTL8821CU/8811CU", "88x2bu": "RTL8822BU/8812BU", "8812au": "RTL8812AU/8821AU", "8814au": "RTL8814AU"}


def usb_ids(ko):
    """USB ids compiled into the module (its modalias table): only the chips this build really drives (the source
    table lists other chips too, inside #ifdef blocks)."""
    out = subprocess.run(["modinfo", "-F", "alias", ko], capture_output=True, text=True).stdout
    ids = {"%s:%s" % (m.group(1).lower(), m.group(2).lower())
           for m in re.finditer(r"usb:v([0-9A-Fa-f]{4})p([0-9A-Fa-f]{4})", out)}
    if not ids:
        sys.exit("%s: no USB alias" % ko)
    return sorted(ids)


def main(a):
    root, out, prefix, kernel, vermagic, osname, soc, needs_app, gates = a
    gates = json.loads(gates)
    for d in sorted(os.listdir(root)):
        if not d.startswith("build-"):
            continue
        b = os.path.join(root, d)
        kos = [f for f in os.listdir(b) if f.endswith(".ko")]
        if len(kos) != 1:
            sys.exit("%s: expected one module, got %s" % (d, kos))
        mod = kos[0][:-3]
        vm = subprocess.run(["modinfo", "-F", "vermagic", os.path.join(b, kos[0])], capture_output=True,
                            text=True).stdout.strip()
        if vm != vermagic:
            sys.exit("%s: vermagic %r != %r" % (d, vm, vermagic))
        pid = "%s-rtl%s" % (prefix, mod.lower())
        pd = os.path.join(out, pid)
        shutil.rmtree(pd, ignore_errors=True)
        os.makedirs(pd)
        shutil.copyfile(os.path.join(b, kos[0]), os.path.join(pd, kos[0]))
        meta = {"name": "Realtek %s low-latency (USB)" % CHIP_OF.get(mod, mod), "os": [osname], "soc": [soc],
                "kernel": kernel, "vermagic": vermagic, "bus": "usb", "ids": usb_ids(os.path.join(b, kos[0])), "replaces": [mod],
                "modules": [mod], "firmware_files": [], "status": "untested", "needs_app": needs_app,
                "source": "morrownr/%s, power saving off, USB RX aggregation off (tools/build_realtek_vendor.sh)"
                          % d[6:]}
        meta.update({k: v for k, v in gates.items() if v})
        with open(os.path.join(pd, "driver.json"), "w") as f:
            json.dump(meta, f, indent=2)
            f.write("\n")
        print("%-50s ids=%d" % (pid, len(meta["ids"])))


if __name__ == "__main__":
    main(sys.argv[1:])
