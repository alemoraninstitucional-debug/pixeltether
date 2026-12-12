#!/usr/bin/env python3
"""Make one drivers/<id>/ package per rtw88 chip from a finished rtw88 build (rtw_*.ko built against one exact
kernel) and the linux-firmware files (fetched by the caller into FWDIR, unchanged).

Usage: build_rtw88_packages.py BUILD_DIR FWDIR OUT_DIR PREFIX KERNEL VERMAGIC OS SOC [--skip CHIP,...]
  e.g. ... /k/rtwall /k/fw drivers darkos-rk3566-5.10.226 5.10.226 "5.10.226 SMP mod_unload aarch64" darkos rk3566

Module order comes from each module's "depends" (modinfo); chip ids from the driver's own USB / SDIO tables; the
module a console may already use for the chip (vendor driver names) goes in "replaces" (only the loaded ones are
unloaded). Every package is "untested" until someone runs it on that console (driver.json "status")."""
import json
import os
import re
import shutil
import subprocess
import sys

SDIO_IDS = {"RTW8723BS": "024c:b723", "RTW8723CS": "024c:b703", "RTW8723DS_1ANT": "024c:d724",
            "RTW8723DS_2ANT": "024c:d723", "RTW8821CS": "024c:c821", "RTW8822BS": "024c:b822",
            "RTW8822CS": "024c:c822"}
VENDOR_MACROS = {"RTW_USB_VENDOR_ID_REALTEK": "0bda"}
# vendor (out-of-tree / Rockchip / staging) module names a firmware may load for the same chip
REPLACES = {
    "8723bs": ["8723bs", "r8723bs"], "8723cs": ["8723cs"], "8723ds": ["8723ds"], "8821cs": ["8821cs"],
    "8822bs": ["8822bs", "88x2bs"], "8822cs": ["8822cs", "88x2cs"],
    "8723du": ["8723du"], "8812au": ["8812au", "88XXau", "rtl8812au"], "8821au": ["8821au", "8811au", "88XXau", "rtl8812au"],
    "8814au": ["8814au", "rtl8814au"], "8821cu": ["8821cu", "rtl8821cu"], "8822bu": ["88x2bu", "8822bu", "rtl88x2bu"],
    "8822cu": ["88x2cu", "8822cu", "rtl88x2cu"],
}
NAMES = {"s": "SDIO", "u": "USB"}


def depends(ko):
    out = subprocess.run(["modinfo", "-F", "depends", ko], capture_output=True, text=True).stdout.strip()
    return [d for d in out.split(",") if d]


def order(build, top):
    seen, res = set(), []

    def visit(m):
        if m in seen:
            return
        seen.add(m)
        for d in depends(os.path.join(build, m + ".ko")):
            visit(d)
        res.append(m)
    visit(top)
    return res


def chip_ids(build, chip):
    src = open(os.path.join(build, "rtw%s.c" % chip)).read()
    ids = set()
    for m in re.finditer(r"USB_DEVICE(?:_AND_INTERFACE_INFO)?\(\s*([A-Za-z0-9_x]+)\s*,\s*(0x[0-9a-fA-F]+)", src):
        v = VENDOR_MACROS.get(m.group(1), m.group(1).lower().replace("0x", ""))
        if not re.fullmatch(r"[0-9a-f]{1,4}", v):
            sys.exit("unknown vendor macro %s in rtw%s.c" % (m.group(1), chip))
        ids.add("%s:%s" % (v.zfill(4), m.group(2)[2:].lower().zfill(4)))
    for m in re.finditer(r"SDIO_DEVICE_ID_REALTEK_([A-Z0-9_]+)", src):
        ids.add(SDIO_IDS[m.group(1)])
    return sorted(ids)


def firmware_of(build, mods):
    fws = []
    for m in mods:
        for c in (m.replace("rtw_", "rtw") + ".c", m.replace("rtw_", "rtw") + "_table.c"):
            p = os.path.join(build, c)
            if os.path.exists(p):
                fws += re.findall(r"\"rtw88/([a-z0-9_]+\.bin)\"", open(p).read())
    return sorted(set(fws))


def main(a):
    skip = set()
    if "--skip" in a:
        i = a.index("--skip")
        skip = set(a[i + 1].split(","))
        a = a[:i] + a[i + 2:]
    build, fwdir, out, prefix, kernel, vermagic, osname, soc = a
    chips = sorted(m[4:-3] for m in os.listdir(build) if re.fullmatch(r"rtw_8[0-9a-z]+[su]\.ko", m))
    for chip in chips:
        if chip in skip:
            continue
        mods = order(build, "rtw_" + chip)
        bus = NAMES[chip[-1]]
        fws = firmware_of(build, mods)
        pid = "%s-rtl%s" % (prefix, chip)
        d = os.path.join(out, pid)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        for m in mods:
            shutil.copyfile(os.path.join(build, m + ".ko"), os.path.join(d, m + ".ko"))
        for fw in fws:
            shutil.copyfile(os.path.join(fwdir, fw), os.path.join(d, fw[:-4] + ".firmware"))
        meta = {"name": "rtw88 for RTL%s (%s)" % (chip.upper(), bus), "os": [osname], "soc": [soc],
                "kernel": kernel, "vermagic": vermagic, "bus": bus.lower(), "ids": chip_ids(build, chip),
                "replaces": REPLACES.get(chip, []), "modules": mods,
                "firmware_files": [[fw[:-4] + ".firmware", "rtw88/" + fw] for fw in fws],
                "status": "untested", "source": "lwfinger/rtw88 + compat.h, see src/drivers/"}
        with open(os.path.join(d, "driver.json"), "w") as f:
            json.dump(meta, f, indent=2)
            f.write("\n")
        print("%-45s %s ids=%d fw=%s" % (pid, " ".join(mods), len(meta["ids"]), ",".join(fws)))


if __name__ == "__main__":
    main(sys.argv[1:])
