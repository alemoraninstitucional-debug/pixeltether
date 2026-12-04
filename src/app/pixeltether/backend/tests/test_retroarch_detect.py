"""retroarch.py tests: ELF, glibc, cfg, variants, process/launch-script detection. FAKE TREES ONLY."""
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
import firmware  # noqa: E402
import retroarch  # noqa: E402


class ElfTests(unittest.TestCase):
    def elf(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x")
            with open(p, "wb") as f:
                f.write(build.elf_bytes(**kw))
            return retroarch.read_elf(p)

    def test_aarch64(self):
        e = self.elf(bits=64, machine=183)
        self.assertEqual((e["bits"], e["machine"], e["arch"], e["interp"]),
                         (64, "aarch64", "aarch64", "/lib/ld-linux-aarch64.so.1"))

    def test_armhf_and_armel(self):
        h = self.elf(bits=32, machine=40, flags=0x5000400, interp="/lib/ld-linux-armhf.so.3")
        self.assertEqual((h["bits"], h["machine"], h["arch"]), (32, "arm", "armhf"))
        s = self.elf(bits=32, machine=40, flags=0x5000200, interp="/lib/ld-linux.so.3")
        self.assertEqual(s["arch"], "armel")

    def test_big_endian_and_x86(self):
        self.assertEqual(self.elf(bits=32, machine=40, flags=0x5000400, interp="/lib/ld-linux-armhf.so.3",
                                  endian=">")["endian"], "big")
        self.assertEqual(self.elf(bits=64, machine=62, interp="/lib64/ld-linux-x86-64.so.2")["arch"], "x86_64")

    def test_not_elf_and_truncated(self):
        with tempfile.TemporaryDirectory() as d:
            for i, data in enumerate((b"#!/bin/sh\n", b"\x7fELF", b"\x7fELF\x02\x01\x01" + b"\0" * 20, b"")):
                p = os.path.join(d, str(i))
                open(p, "wb").write(data)
                self.assertIsNone(retroarch.read_elf(p))
        self.assertIsNone(retroarch.read_elf("/nonexistent/zzz"))

    def test_static_no_interp(self):
        e = self.elf(bits=64, machine=183, interp=None)
        self.assertIsNone(e["interp"])
        self.assertEqual(e["arch"], "aarch64")


class GlibcTests(unittest.TestCase):
    def test_ldd_parser(self):
        self.assertEqual(retroarch.parse_ldd_version("ldd (Debian GLIBC 2.28-10+rpt2) 2.28\nCopyright"), "2.28")
        self.assertEqual(retroarch.parse_ldd_version("ldd (GNU libc) 2.35\n"), "2.35")
        self.assertEqual(retroarch.parse_ldd_version("ldd (Ubuntu GLIBC 2.31-0ubuntu9.9) 2.31"), "2.31")
        self.assertIsNone(retroarch.parse_ldd_version(""))
        self.assertIsNone(retroarch.parse_ldd_version("musl libc (aarch64)\nVersion 1.2.4"))

    def test_from_file_name_string_and_ldd(self):
        for style in ("file", "string"):
            with self.subTest(style), tempfile.TemporaryDirectory() as d:
                build.make_libc(d, "aarch64", "2.31", style)
                v, kind, ev = retroarch.glibc_version(d, "/lib/ld-linux-aarch64.so.1", "aarch64")
                self.assertEqual((v, kind), ("2.31", "glibc"), ev)
        with tempfile.TemporaryDirectory() as d:
            v, kind, ev = retroarch.glibc_version(d, "/lib/ld.so", "aarch64",
                                                  run=lambda cmd: "ldd (GNU libc) 2.36\n")
            self.assertEqual((v, kind), ("2.36", "glibc"))
            self.assertEqual(retroarch.glibc_version(d, None, "aarch64")[0], None)

    def test_musl(self):
        self.assertEqual(retroarch.glibc_version("/nonexistent", "/lib/ld-musl-aarch64.so.1", "aarch64")[1], "musl")


class CfgTests(unittest.TestCase):
    def test_parse_and_resolve(self):
        kv = retroarch.parse_cfg('# c\nlibretro_directory = ":/cores"\nlibretro_info_path = "/x/info"\nfoo=1\n')
        self.assertEqual(kv["libretro_directory"], ":/cores")
        self.assertEqual(retroarch.resolve_cfg_path(":/cores", "/", "/opt/ra/bin/retroarch", None), "/opt/ra/bin/cores")
        self.assertEqual(retroarch.resolve_cfg_path("/x/info", "/", None, None), "/x/info")
        self.assertIsNone(retroarch.resolve_cfg_path("default", "/", None, None))
        self.assertEqual(retroarch.resolve_cfg_path("cores", "/", None, "/a/b/retroarch.cfg"), "/a/b/cores")


class DetectTests(unittest.TestCase):
    def tree(self, kind="muos", cfg=None, **kw):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        build.make(kind, d.name, cfg, **kw)
        return d.name

    def test_arch_comes_from_elf_never_uname(self):
        for arch, bits in (("aarch64", 64), ("armhf", 32)):
            with self.subTest(arch):
                root = self.tree("muos", ra_arch=arch)
                with mock.patch("platform.machine", return_value="x86_64"), \
                        mock.patch("os.uname", return_value=mock.Mock(machine="x86_64")):
                    r = retroarch.detect(root, fw=firmware.detect(root))
                self.assertTrue(r["found"])
                self.assertEqual((r["elf"]["arch"], r["elf"]["bits"]), (arch, bits))
                self.assertEqual(r["glibc"], "2.28")
                self.assertEqual(r["variant"], "glibc2.28")

    def test_32bit_userland_on_64bit_kernel(self):
        root = self.tree("arkos", ra_arch="armhf")        # retroarch is armhf whatever the kernel is
        r = retroarch.detect(root, fw=firmware.detect(root))
        self.assertEqual(r["elf"]["arch"], "armhf")
        self.assertEqual(r["exe"], "/opt/retroarch/bin/retroarch")

    def test_armel_is_flagged(self):
        r = retroarch.detect(self.tree("muos", ra_arch="armel"))
        self.assertEqual(r["elf"]["arch"], "armel")

    def test_not_found(self):
        r = retroarch.detect(self.tree("muos", ra_arch=None))
        self.assertFalse(r["found"])
        self.assertIn("retroarch_not_found", r["warnings"])

    def test_cfg_dirs(self):
        cfg = 'libretro_directory = "/opt/muos/share/core"\nlibretro_info_path = ":/../info"\n'
        root = self.tree("muos", cfg)
        r = retroarch.detect(root, fw=firmware.detect(root))
        self.assertEqual(r["cfg"], "/opt/muos/share/info/config/retroarch.cfg")
        self.assertEqual(r["libretro_directory"], "/opt/muos/share/core")
        self.assertEqual(r["libretro_info_path"], "/usr/info")        # ':' = directory of the executable
        self.assertEqual(r["libretro_info_path_raw"], ":/../info")

    def test_process_cmdline_wins_and_gives_config(self):
        root = self.tree("muos")
        build.make_elf(root, "/opt/other/retroarch", "armhf")
        os.makedirs(os.path.join(root, "opt/other/cfg"))
        open(os.path.join(root, "opt/other/cfg/ra.cfg"), "w").write('libretro_directory = "/opt/other/cores"\n')
        proc = os.path.join(root, "proc")
        os.makedirs(os.path.join(proc, "321"))
        with open(os.path.join(proc, "321", "cmdline"), "wb") as f:
            f.write(b"/opt/other/retroarch\0-c\0/opt/other/cfg/ra.cfg\0-L\0x.so\0rom\0")
        os.symlink(os.path.join(root, "opt/other/retroarch"), os.path.join(proc, "321", "exe"))
        r = retroarch.detect(root, proc_root=proc)
        self.assertEqual(r["source"], "process")
        self.assertEqual(r["elf"]["arch"], "armhf")
        self.assertEqual(r["cfg_source"], "process cmdline")
        self.assertEqual(r["libretro_directory"], "/opt/other/cores")

    def test_launch_script_beats_known_path(self):
        root = self.tree("muos")
        r = retroarch.detect(root, fw=firmware.detect(root))
        self.assertTrue(r["source"].startswith("launch_script:"), r["source"])

    def test_known_path_is_marked_unverified(self):
        root = self.tree("rocknix")
        r = retroarch.detect(root, fw=firmware.detect(root))
        self.assertIn("known_path", r["source"])
        self.assertTrue(r["unverified"])

    def test_wrapper_script_followed(self):
        root = self.tree("muos", ra_arch=None)
        build.make_elf(root, "/opt/real/bin/retroarch", "armhf")
        p = os.path.join(root, "usr/bin/retroarch")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write("#!/bin/sh\nexec /opt/real/bin/retroarch \"$@\"\n")
        r = retroarch.detect(root)
        self.assertEqual(r["exe"], "/opt/real/bin/retroarch")
        self.assertIn("wrapper", r["source"])

    def test_two_candidates_prefer_arch(self):
        root = self.tree("arkos", ra_arch="aarch64")
        build.make_elf(root, "/opt/retroarch/bin/retroarch32", "armhf")
        r = retroarch.detect(root, fw=firmware.detect(root), prefer_arch="armhf")
        self.assertEqual(r["elf"]["arch"], "armhf")
        self.assertEqual(len(r["candidates"]), 2)


class VariantTests(unittest.TestCase):
    V = {"default": "glibc2.28", "variants": [
        {"name": "glibc2.28", "min_glibc": "2.28", "arches": ["aarch64", "armhf"]},
        {"name": "glibc2.35", "min_glibc": "2.35", "arches": ["aarch64"]}]}

    def test_pick(self):
        p = retroarch.pick_variant
        self.assertEqual(p(self.V, "aarch64", "2.31")[0], "glibc2.28")
        self.assertEqual(p(self.V, "aarch64", "2.36")[0], "glibc2.35")
        self.assertEqual(p(self.V, "armhf", "2.36")[0], "glibc2.28")      # newer variant not built for armhf
        self.assertEqual(p(self.V, "aarch64", None), ("glibc2.28", ["glibc_unknown"]))
        self.assertEqual(p(self.V, "aarch64", "2.17")[1], ["glibc_older_than_every_variant"])

    def test_load_from_file_and_default(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "v.json")
            json.dump(self.V, open(f, "w"))
            with mock.patch.dict(os.environ, {"PIXELTETHER_VARIANTS": f}):
                self.assertEqual(len(retroarch.load_variants()["variants"]), 2)
        with mock.patch.dict(os.environ, {"PIXELTETHER_VARIANTS": "/nonexistent"}):
            self.assertEqual(retroarch.load_variants("/nonexistent")["default"], "glibc2.28")

    def test_repo_variants_json_valid(self):
        root = os.path.abspath(os.path.join(B, "..", "..", "..", ".."))
        d = json.load(open(os.path.join(root, "packaging", "variants.json")))
        self.assertEqual(d["default"], "glibc2.28")
        self.assertIn("glibc2.28", [v["name"] for v in d["variants"]])


if __name__ == "__main__":
    unittest.main()
