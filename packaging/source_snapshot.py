#!/usr/bin/env python3
"""Copy the PixelTether source tree to DEST without build outputs, logs, ROMs, BIOS, saves or secrets.
Usage: source_snapshot.py ROOT DEST. Fails if anything forbidden would be copied."""
import os
import shutil
import sys

SKIP_DIRS = {".git", "build", "dist", "tmp", "logs", "__pycache__", "conf", ".pytest_cache", ".claude"}
SKIP_EXT = (".o", ".d", ".so", ".a", ".pyc", ".pyo", ".log", ".zip", ".muxapp", ".tar", ".gz")
FORBIDDEN_EXT = (".gba", ".gb", ".gbc", ".sgb", ".sav", ".srm", ".state", ".bin", ".rom", ".7z")
FORBIDDEN_NAMES = {"session.json", "gba_bios.bin", ".env", "credentials.json"}
# gpSP's open-source replacement BIOS (GPL-2, source in src/gpsp/bios/source): not a proprietary BIOS.
ALLOWED = {"src/gpsp/bios/open_gba_bios.bin"}


def main(root, dest):
    root = os.path.realpath(root)
    n = 0
    for dp, dns, fns in os.walk(root):
        rel = os.path.relpath(dp, root)
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not (rel == "." and d.startswith("tmp"))
                        and not (rel == "src" and d.startswith("up-")))   # upstream reference copies
        for fn in sorted(fns):
            low = fn.lower()
            if low.endswith(SKIP_EXT) or rel == "." and fn in ("tmp_py.sh",):
                continue
            if os.path.normpath(os.path.join(rel, fn)) in ALLOWED:
                pass
            elif low.endswith(FORBIDDEN_EXT) or low in FORBIDDEN_NAMES:
                sys.exit("forbidden file in source tree: " + os.path.join(rel, fn))
            src = os.path.join(dp, fn)
            if os.path.islink(src):
                continue
            out = os.path.join(dest, rel, fn)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(src, out)
            n += 1
    print("source snapshot: %d files" % n)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
