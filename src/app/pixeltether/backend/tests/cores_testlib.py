"""Shared helpers for the cores tests (not collected as tests). FAKE TREES ONLY."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, B)
sys.path.insert(0, os.path.join(B, "fakes_fw"))
import build  # noqa: E402
import cores  # noqa: E402


def mountinfo(entries):
    """entries: (id, mountpoint, source, opts='rw', fstype='ext4', super_opts='rw')."""
    lines = []
    for e in entries:
        mid, mp, src = e[0], e[1], e[2]
        opts = e[3] if len(e) > 3 else "rw"
        fst = e[4] if len(e) > 4 else "ext4"
        sup = e[5] if len(e) > 5 else "rw"
        lines.append("%s 1 8:%s / %s %s - %s %s %s" % (mid, mid, mp.replace(" ", "\\040"), opts, fst, src, sup))
    return "\n".join(lines) + "\n"


def devfn(entries):
    """st_dev stand-in: the id of the mount that holds the path."""
    mounts = cores.parse_mountinfo(mountinfo(entries))

    def f(path):
        m = cores.locate(os.path.realpath(path), mounts)
        return int(m["id"]) if m else 0
    return f


class FwBase(unittest.TestCase):
    kind = "muos"
    ra_arch = "aarch64"
    cfg = 'menu_pause_libretro = "true"\n'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = os.path.realpath(self.tmp.name)
        self.root = os.path.join(self.t, "fw")
        self.app = os.path.join(self.t, "app")
        os.makedirs(self.root)
        os.makedirs(self.app)
        build.make(self.kind, self.root, self.cfg, ra_arch=self.ra_arch)
        build.make_package(self.app, arch=self.ra_arch or "aarch64")
        env = mock.patch.dict(os.environ, {"PIXELTETHER_CONF_DIR": os.path.join(self.app, "conf")})
        env.start()
        self.addCleanup(env.stop)

    auto_default = False

    def run_cmd(self, *argv):
        argv = list(argv)
        if argv and argv[0] in ("install", "update") and not self.auto_default and "--no-default" not in argv:
            argv.append("--no-default")
        out = io.StringIO()
        rc = cores.main(list(argv), root=self.root, app_dir=self.app, out=out)
        return rc, json.loads(out.getvalue())

    def read(self, rel):
        with open(os.path.join(self.root, rel.lstrip("/")), "rb") as f:
            return f.read()

    def write(self, rel, data):
        p = os.path.join(self.root, rel.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())

    def conf(self, name):
        return os.path.join(self.app, "conf", "cores", name)

    def manifest(self):
        with open(self.conf("manifest.json")) as f:
            return json.load(f)

    def tree_snapshot(self, *skip):
        """{relpath: bytes} of every file under root except paths starting with skip prefixes."""
        out = {}
        for base, _, files in os.walk(self.root):
            for fn in files:
                p = os.path.join(base, fn)
                rel = "/" + os.path.relpath(p, self.root)
                if any(rel.startswith(s) for s in skip) or os.path.islink(p):
                    continue
                with open(p, "rb") as f:
                    out[rel] = f.read()
        return out
