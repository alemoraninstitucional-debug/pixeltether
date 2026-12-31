"""Is there a Vulkan driver this console's emulators can draw with?

bin/<arch>/ptvk_probe answers: it tries the drivers a console may have (each in a process of its own, a few seconds at
most) and draws a triangle with them. <arch> is the frontend's: a 32-bit RetroArch needs a 32-bit driver. The answer is
kept in conf/cores/vulkan.json for what only needs to know which core goes first (corecatalog.merge_into).
"""
import json
import os
import re
import subprocess

TIMEOUT = 40
CHOSEN_RE = re.compile(r"^CHOSEN (\S+) \S*: ?(.{1,120})$", re.M)


def _state(app_dir):
    return os.path.join(os.environ.get("PIXELTETHER_CONF_DIR") or os.path.join(app_dir, "conf"), "cores", "vulkan.json")


def cached(app_dir):
    """The last answer, {"arch", "driver": bool, "gpu"}, or None."""
    try:
        with open(_state(app_dir)) as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("driver"), bool) else None
    except (OSError, ValueError):
        return None


def detect(app_dir, arch):
    """Ask now. A probe that is not there, does not run or finds nothing: no driver."""
    exe = os.environ.get("PIXELTETHER_VK_PROBE") or os.path.join(app_dir, "bin", arch or "unknown", "ptvk_probe")
    out = {"arch": arch, "driver": False, "gpu": None}
    try:
        r = subprocess.run([exe], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIMEOUT,
                           universal_newlines=True, errors="replace")
        m = CHOSEN_RE.search(r.stdout or "") if r.returncode == 0 else None
        if m:
            out.update(driver=True, gpu=m.group(2).strip())
    except (OSError, subprocess.SubprocessError):
        pass
    p = _state(app_dir)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w") as f:
            json.dump(out, f)
        os.replace(p + ".tmp", p)
    except OSError:
        pass
    return out
