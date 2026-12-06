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
# Internal working files (agent notes, plans, task lists, commit messages, v0.6/v0.7-only documents) stay in
# the local tree but are not published in the repository export or the Source zip.
INTERNAL_FILES = {
    "AGENTS.md", "BLOCKERS.md", "CHECKPOINT.md", "CLAUDE.md", "CONTINUITY.md", "DECISIONS.md", "ESTADO-REAL.md",
    "INTERFACES.md", "MODEL-USAGE.md", "ROADMAP.md", "TASKS.md", "TASKS.json", "TASKS-v0.8.md",
    "docs/AUDITORIA-INICIAL.md", "docs/V07-CONTRACT.md", "docs/ROADMAP.md",
    "packaging/RELEASE-NOTES-v0.7.md",
    "tools/v07_peek.sh", "tools/v07_audit.sh", "tools/v07_extract.sh", "tools/deliver.sh", "tools/publish_github.sh",
    "tools/run_gambatte_v07_all.sh", "tools/commit_gambatte_v07.sh", "tools/commit_gambatte_session.sh",
    "tools/commit_gambatte_endlink.sh",
}
INTERNAL_DIRS = {"docs/research"}


def internal(relpath):
    relpath = relpath.replace(os.sep, "/")
    if relpath in INTERNAL_FILES:
        return True
    d, fn = os.path.split(relpath)
    if d == "packaging" and fn.startswith("COMMIT-MSG"):
        return True
    if d == "" and (fn.startswith("TASKS") or fn.startswith("ESTADO")):
        return True
    return False


def main(root, dest):
    root = os.path.realpath(root)
    n = 0
    for dp, dns, fns in os.walk(root):
        rel = os.path.relpath(dp, root)
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not (rel == "." and d.startswith("tmp"))
                        and not (rel == "src" and d.startswith("up-"))    # upstream reference copies
                        and os.path.normpath(os.path.join(rel, d)).replace(os.sep, "/") not in INTERNAL_DIRS)
        for fn in sorted(fns):
            low = fn.lower()
            if low.endswith(SKIP_EXT) or rel == "." and fn in ("tmp_py.sh",):
                continue
            if internal(os.path.normpath(os.path.join(rel, fn))):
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
