"""muOS 2612 layout, persistence checks, boot-links strategy, and mux_launch.sh tests. FAKE TREES ONLY."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from cores_testlib import FwBase, devfn, mountinfo  # noqa: I001  (sets sys.path)
import cores  # noqa: E402
import firmware  # noqa: E402

STOCK_DIR_REL = "opt/muos/share/info/manifest/core"
USER_DIR_REL = "run/muos/storage/info/manifest/core"
BOOT_PORT_CORE = "/userdata/MUOS/port/core"
LINKER_SCRIPT = (
    "#!/bin/sh\n"
    "img=/opt/muos/share/core.img dest=/opt/muos/share/core\n"
    "p3=/userdata/MUOS/port/core\n"
)
INIT_SCRIPT = (
    "#!/bin/sh\n"
    "/usr/libexec/muos-cores setup\n"
)


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class PersistenceTests(unittest.TestCase):
    def test_persistence_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = os.path.realpath(tmp)
            ext_dir = os.path.join(t, "ext_dir")
            tmp_dir = os.path.join(t, "tmp_dir")
            ram_dir = os.path.join(t, "ram_dir")
            zram_dir = os.path.join(t, "zram_dir")
            up_ext = os.path.join(t, "up_ext")
            up_tmp = os.path.join(t, "up_tmp")
            up_missing = os.path.join(t, "up_missing")
            ov_ext = os.path.join(t, "ov_ext")
            ov_tmp = os.path.join(t, "ov_tmp")
            ov_missing = os.path.join(t, "ov_missing")
            ov_self = os.path.join(t, "ov_self")
            ov_no_upper = os.path.join(t, "ov_no_upper")
            for d in (ext_dir, tmp_dir, ram_dir, zram_dir, up_ext, up_tmp,
                      ov_ext, ov_tmp, ov_missing, ov_self, ov_no_upper):
                os.makedirs(d)
            link_to_tmp = os.path.join(ext_dir, "link_to_tmp")
            link_to_ext = os.path.join(tmp_dir, "link_to_ext")
            os.symlink(tmp_dir, link_to_tmp)
            os.symlink(ext_dir, link_to_ext)

            entries = [
                (1, "/", "/dev/mmcblk0p2", "rw", "ext4", "rw"),
                (2, tmp_dir, "tmpfs", "rw", "tmpfs", "rw"),
                (3, ram_dir, "ramfs", "rw", "ramfs", "rw"),
                (4, zram_dir, "/dev/zram0", "rw", "ext4", "rw"),
                (5, up_tmp, "tmpfs", "rw", "tmpfs", "rw"),
                (6, ov_ext, "overlay", "rw", "overlay", "rw,lowerdir=/ro,upperdir=%s,workdir=/w" % up_ext),
                (7, ov_tmp, "overlay", "rw", "overlay", "rw,lowerdir=/ro,upperdir=%s,workdir=/w" % up_tmp),
                (8, ov_missing, "overlay", "rw", "overlay", "rw,lowerdir=/ro,upperdir=%s,workdir=/w" % up_missing),
                (9, ov_self, "overlay", "rw", "overlay", "rw,lowerdir=/ro,upperdir=%s,workdir=/w" % ov_self),
                (10, ov_no_upper, "overlay", "rw", "overlay", "rw,lowerdir=/ro"),
            ]
            mounts = cores.parse_mountinfo(mountinfo(entries))

            cases = [
                ("ext4", ext_dir, True),
                ("tmpfs", tmp_dir, False),
                ("ramfs", ram_dir, False),
                ("zram", zram_dir, False),
                ("overlay_ext4_upper", ov_ext, True),
                ("overlay_tmpfs_upper", ov_tmp, False),
                ("overlay_missing_upper", ov_missing, False),
                ("overlay_self_upper", ov_self, False),
                ("overlay_no_upper", ov_no_upper, False),
                ("symlink_ext4_to_tmpfs", link_to_tmp, False),
                ("symlink_tmpfs_to_ext4", link_to_ext, True),
            ]
            for label, path, want in cases:
                with self.subTest(label):
                    ok, why = cores.persistence(path, mounts)
                    self.assertIs(ok, want, (label, ok, why))
                    if want:
                        self.assertIsNone(why)
                    else:
                        self.assertTrue(isinstance(why, str) and len(why) > 0)

            ok, why = cores.persistence(ext_dir, [])
            self.assertFalse(ok)
            self.assertTrue(isinstance(why, str) and len(why) > 0)


class Muos2612Base(FwBase):
    kind = "muos_2612"

    def ext4_entries(self):
        return [(1, "/", "/dev/root", "rw", "ext4", "rw")]

    def tmpfs_entries(self, extra=()):
        cd = os.path.join(self.root, "opt/muos/share/core")
        return [(1, "/", "/dev/root", "rw", "ext4", "rw"),
                (9, cd, "tmpfs", "rw", "tmpfs", "rw")] + list(extra)

    def write_exec(self, rel, text, mode=0o755):
        p = os.path.join(self.root, rel.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def install_loader(self, linker_text=LINKER_SCRIPT, init_text=INIT_SCRIPT,
                       linker_mode=0o755, init_mode=0o755):
        if linker_text is not None:
            self.write_exec("/usr/libexec/muos-cores", linker_text, linker_mode)
        if init_text is not None:
            self.write_exec("/etc/init.d/S91muos-runtime", init_text, init_mode)

    def rebuild_links(self, ctx=None):
        """Simulate /usr/libexec/muos-cores refresh: recreate symlinks in /opt/muos/share/core from p3."""
        root = ctx.root if ctx is not None else self.root
        view = os.path.join(root, "opt/muos/share/core")
        port_dir = os.path.join(root, "userdata/MUOS/port/core")
        os.makedirs(view, exist_ok=True)
        for fn in os.listdir(view):
            os.unlink(os.path.join(view, fn))
        if os.path.isdir(port_dir):
            for fn in sorted(os.listdir(port_dir)):
                src = os.path.join(port_dir, fn)
                if os.path.isfile(src):
                    os.symlink(src, os.path.join(view, fn))
        return True

    def run_mounted(self, entries, *argv, linker=None):
        patches = [
            mock.patch.object(cores, "_read_mountinfo", return_value=mountinfo(entries)),
            mock.patch.object(cores, "_st_dev", devfn(entries)),
        ]
        if linker is not None:
            patches.append(mock.patch.object(cores, "_run_linker", side_effect=linker))
        with patches[0], patches[1]:
            if len(patches) == 3:
                with patches[2]:
                    return self.run_cmd(*argv)
            return self.run_cmd(*argv)

    def protected_hashes(self):
        """SHA-256 of every file under info/content, device/config, and every *.gov/*.con/*.rac under root."""
        out = {}
        for base, _dirs, files in os.walk(self.root):
            for fn in sorted(files):
                p = os.path.join(base, fn)
                if os.path.islink(p):
                    continue
                rel = "/" + os.path.relpath(p, self.root).replace(os.sep, "/")
                if (rel.startswith("/opt/muos/share/info/content/")
                        or rel.startswith("/opt/muos/device/config/")
                        or fn.endswith((".gov", ".con", ".rac"))):
                    out[rel] = _sha256_file(p)
        return out

    def all_jsons_under_root(self):
        found = {}
        for base, _dirs, files in os.walk(self.root):
            for fn in sorted(files):
                if fn.endswith(".json"):
                    p = os.path.join(base, fn)
                    rel = "/" + os.path.relpath(p, self.root).replace(os.sep, "/")
                    with open(p, "r", encoding="utf-8", errors="replace") as f:
                        found[rel] = f.read()
        return found


class Muos2612DetectionTests(Muos2612Base):
    def test_firmware_detected_as_muos_with_2612_layout(self):
        fw = firmware.detect(self.root)
        self.assertEqual(fw["id"], "muos")
        self.assertEqual(fw["version"], "2612_TEST")
        self.assertEqual(fw["cores_dir"], "/opt/muos/share/core")
        self.assertEqual(fw["core_install"]["strategy"], "dir")
        self.assertEqual(fw["core_install"]["register"], "muos_manifest")

        ctx = cores.Ctx(self.root, self.app)
        self.assertTrue(cores.muos_has_pickles(ctx))
        self.assertFalse(cores.default_support(ctx)["supported"])

        # No core.json anywhere; per-system stock manifests exist with lowercase libretro keys
        self.assertFalse(os.path.exists(os.path.join(self.root, "opt/muos/share/info/manifest/core.json")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "run/muos/storage/info/manifest/core.json")))
        self.assertEqual(os.listdir(os.path.join(self.root, USER_DIR_REL)), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "opt/muos/script/var/stage.sh")))
        self.assertTrue(os.path.isfile(os.path.join(self.root, "opt/muos/script/var/retro.sh")))
        self.assertIn("SETUP_APP", self.read("/opt/muos/script/var/retro.sh").decode())
        self.assertTrue(os.access(os.path.join(self.root, "opt/muos/frontend/module/muxretro"), os.X_OK))

        gba = json.loads(self.read(STOCK_DIR_REL + "/Nintendo/Nintendo Game Boy Advance.json").decode())
        self.assertEqual(gba["runtime"], "libretro")
        self.assertEqual(gba["default"], "mgba")
        self.assertEqual(gba["friendly"], ["gba"])
        self.assertEqual(gba["lookup"], 0)
        self.assertEqual(sorted(gba["libretro"]), ["gpsp", "mgba"])
        self.assertEqual(gba["libretro"]["gpsp"]["core"], "gpsp_libretro.so")
        self.assertEqual(gba["libretro"]["gpsp"]["bios_required"], 0)


class Muos2612BootLoaderTests(Muos2612Base):
    def test_boot_core_dir_present_commented_and_not_executable(self):
        ctx = cores.Ctx(self.root, self.app)
        self.assertIsNone(cores.boot_core_dir(ctx))

        self.install_loader()
        self.assertEqual(cores.boot_core_dir(ctx), BOOT_PORT_CORE)

        # Commented-out setup invocation in init script -> None
        self.install_loader(init_text="#!/bin/sh\n# /usr/libexec/muos-cores setup\n")
        self.assertIsNone(cores.boot_core_dir(ctx))

        # Commented-out p3 in linker script -> None
        self.install_loader(linker_text="#!/bin/sh\nimg=/x dest=/opt/muos/share/core\n# p3=/userdata/MUOS/port/core\n")
        self.assertIsNone(cores.boot_core_dir(ctx))

        # Wrong destination in linker script -> None
        self.install_loader(linker_text="#!/bin/sh\nimg=/x dest=/opt/muos/share/other\np3=/userdata/MUOS/port/core\n")
        self.assertIsNone(cores.boot_core_dir(ctx))

        # Linker script not executable -> None
        self.install_loader(linker_mode=0o644, init_mode=0o755)
        self.assertIsNone(cores.boot_core_dir(ctx))

        # Init script not executable -> None
        self.install_loader(linker_mode=0o755, init_mode=0o644)
        self.assertIsNone(cores.boot_core_dir(ctx))

        # Init script missing -> None
        self.install_loader()
        os.unlink(os.path.join(self.root, "etc/init.d/S91muos-runtime"))
        self.assertIsNone(cores.boot_core_dir(ctx))

    def test_tmpfs_never_declared_persistent(self):
        entries = self.tmpfs_entries()
        before = self.tree_snapshot()

        # install without loader -> rc 1, msg.core_dir_not_persistent, nothing written
        rc, r = self.run_mounted(entries, "install")
        self.assertEqual(rc, 1, r)
        self.assertEqual(r["error"], "msg.core_dir_not_persistent")
        self.assertEqual(os.listdir(os.path.join(self.root, "opt/muos/share/core")), [])
        self.assertEqual(os.listdir(os.path.join(self.root, USER_DIR_REL)), [])
        self.assertFalse(os.path.exists(self.conf("manifest.json")))
        self.assertEqual(self.tree_snapshot(), before)

        # info install_plan never claims persistent on tmpfs
        rc, info = self.run_mounted(entries, "info")
        self.assertEqual(rc, 0, info)
        plan = info["install_plan"]
        self.assertFalse(plan["can_install"])
        self.assertIsNot(plan["persistent"], True)
        self.assertEqual(plan["blocker"], "msg.core_dir_not_persistent")
        self.assertFalse(info["partition"]["ok"])

        # check never claims persistent when installed files sit on tmpfs
        rc, inst = self.run_mounted(self.ext4_entries(), "install")
        self.assertEqual(rc, 0, inst)
        rc, chk = self.run_mounted(entries, "check")
        self.assertEqual(rc, 0, chk)
        for k in ("gpsp", "gambatte"):
            self.assertFalse(chk["cores"][k]["persistent"], chk["cores"][k])

        # With the boot loader present, check also flags non-persistent cores as needing repair
        self.install_loader()
        rc, chk2 = self.run_mounted(entries, "check")
        self.assertEqual(rc, 0, chk2)
        self.assertTrue(chk2["needs_repair"])
        for k in ("gpsp", "gambatte"):
            self.assertFalse(chk2["cores"][k]["persistent"])
            self.assertTrue(chk2["cores"][k]["needs_repair"])

    def test_boot_links_install_and_linker_return_values(self):
        self.install_loader()
        entries = self.tmpfs_entries()

        # info reports boot_links and persistent True
        rc, info = self.run_mounted(entries, "info")
        self.assertEqual(rc, 0, info)
        plan = info["install_plan"]
        self.assertTrue(plan["can_install"])
        self.assertEqual(plan["write_via"], "boot_links")
        self.assertTrue(plan["persistent"])
        self.assertEqual(plan["target_dir"], BOOT_PORT_CORE)

        # _run_linker returning False -> active_after_reboot is True
        rc, r = self.run_mounted(entries, "install", linker=lambda ctx: False)
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["install_plan"]["write_via"], "boot_links")
        self.assertTrue(r["persistent"])
        self.assertTrue(r["install_plan"]["persistent"])
        self.assertTrue(r["active_after_reboot"])
        self.assertIn("msg.cores_active_after_reboot", r["warnings"])
        port_dir = os.path.join(self.root, "userdata/MUOS/port/core")
        self.assertEqual(sorted(os.listdir(port_dir)),
                         ["gambatte_pixeltether_libretro.so", "gpsp_pixeltether_libretro.so"])

        # Uninstall, then install with _run_linker rebuilding symlinks and returning True -> active_after_reboot False
        rc, u = self.run_mounted(entries, "uninstall", linker=self.rebuild_links)
        self.assertEqual(rc, 0, u)
        rc, r2 = self.run_mounted(entries, "install", linker=self.rebuild_links)
        self.assertEqual(rc, 0, r2)
        self.assertEqual(r2["install_plan"]["write_via"], "boot_links")
        self.assertTrue(r2["persistent"])
        self.assertFalse(r2["active_after_reboot"])
        self.assertNotIn("msg.cores_active_after_reboot", r2["warnings"])
        view = os.path.join(self.root, "opt/muos/share/core")
        for fn in ("gpsp_pixeltether_libretro.so", "gambatte_pixeltether_libretro.so"):
            lp = os.path.join(view, fn)
            self.assertTrue(os.path.islink(lp))
            self.assertEqual(os.path.realpath(lp), os.path.realpath(os.path.join(port_dir, fn)))

    def test_boot_links_refused_if_permanent_dir_is_also_tmpfs(self):
        self.install_loader()
        port_dir = os.path.join(self.root, "userdata/MUOS/port/core")
        os.makedirs(port_dir, exist_ok=True)
        entries = self.tmpfs_entries([(10, port_dir, "tmpfs", "rw", "tmpfs", "rw")])
        rc, r = self.run_mounted(entries, "install", linker=self.rebuild_links)
        self.assertEqual(rc, 1, r)
        self.assertEqual(r["error"], "msg.core_dir_not_persistent")
        self.assertEqual(os.listdir(port_dir), [])
        self.assertFalse(os.path.exists(self.conf("manifest.json")))


class Muos2612LifecycleAndManifestTests(Muos2612Base):
    def test_full_cycle_boot_links_preserves_all_protected_files(self):
        self.install_loader()
        entries = self.tmpfs_entries()
        before_hashes = self.protected_hashes()
        self.assertGreaterEqual(len(before_hashes), 7, before_hashes)

        port_dir = os.path.join(self.root, "userdata/MUOS/port/core")
        view = os.path.join(self.root, "opt/muos/share/core")

        # 1. Install
        rc, r = self.run_mounted(entries, "install", linker=self.rebuild_links)
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["install_plan"]["write_via"], "boot_links")
        self.assertTrue(r["persistent"])
        self.assertFalse(r["active_after_reboot"])
        self.assertEqual(self.protected_hashes(), before_hashes)

        # 2. Simulated reboot: empty tmpfs dir, then rebuild links
        for fn in os.listdir(view):
            os.unlink(os.path.join(view, fn))
        self.assertEqual(os.listdir(view), [])
        self.assertTrue(self.rebuild_links())
        self.assertEqual(sorted(os.listdir(view)),
                         ["gambatte_pixeltether_libretro.so", "gpsp_pixeltether_libretro.so"])
        self.assertEqual(self.protected_hashes(), before_hashes)

        # 3. Check ok
        rc, chk = self.run_mounted(entries, "check", linker=self.rebuild_links)
        self.assertEqual(rc, 0, chk)
        self.assertEqual(chk["missing"], [])
        self.assertFalse(chk["needs_repair"])
        for k in ("gpsp", "gambatte"):
            self.assertEqual(chk["cores"][k]["state"], "ok")
            self.assertFalse(chk["cores"][k]["needs_repair"])
            self.assertTrue(chk["cores"][k]["persistent"])
        self.assertEqual(self.protected_hashes(), before_hashes)

        # 4. Delete a core -> check says missing
        gpsp_port = os.path.join(port_dir, "gpsp_pixeltether_libretro.so")
        os.unlink(gpsp_port)
        self.rebuild_links()
        rc, chk = self.run_mounted(entries, "check", linker=self.rebuild_links)
        self.assertEqual(rc, 0, chk)
        self.assertEqual(chk["missing"], ["gpsp"])
        self.assertTrue(chk["needs_repair"])
        self.assertEqual(chk["cores"]["gpsp"]["state"], "missing")
        self.assertTrue(chk["cores"]["gpsp"]["needs_repair"])
        self.assertEqual(chk["cores"]["gambatte"]["state"], "ok")
        self.assertTrue(chk["cores"]["gambatte"]["persistent"])
        self.assertEqual(self.protected_hashes(), before_hashes)

        # 5. Install repairs
        rc, rep = self.run_mounted(entries, "install", linker=self.rebuild_links)
        self.assertEqual(rc, 0, rep)
        self.assertIn("gpsp", rep["installed"])
        self.assertIn("gambatte", rep["unchanged"])
        self.assertTrue(os.path.isfile(gpsp_port))
        self.assertEqual(os.path.realpath(os.path.join(view, "gpsp_pixeltether_libretro.so")),
                         os.path.realpath(gpsp_port))
        rc, chk = self.run_mounted(entries, "check", linker=self.rebuild_links)
        self.assertEqual(rc, 0, chk)
        self.assertEqual(chk["missing"], [])
        self.assertFalse(chk["needs_repair"])
        self.assertEqual(self.protected_hashes(), before_hashes)

        # 6. Update with newer packaged binary
        pkg_gpsp = os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so")
        new_bytes = b"\x7fELFfake-core-v2-PixelTether-" + b"gpsp" * 100
        with open(pkg_gpsp, "wb") as f:
            f.write(new_bytes)
        rc, upd = self.run_mounted(entries, "update", linker=self.rebuild_links)
        self.assertEqual(rc, 0, upd)
        self.assertEqual(upd["updated"], ["gpsp"])
        self.assertEqual(upd["unchanged"], ["gambatte"])
        with open(gpsp_port, "rb") as f:
            self.assertEqual(f.read(), new_bytes)
        rc, chk = self.run_mounted(entries, "check", linker=self.rebuild_links)
        self.assertEqual(rc, 0, chk)
        self.assertEqual(chk["missing"], [])
        self.assertFalse(chk["needs_repair"])
        self.assertEqual(self.protected_hashes(), before_hashes)

        # 7. Uninstall
        rc, un = self.run_mounted(entries, "uninstall", linker=self.rebuild_links)
        self.assertEqual(rc, 0, un)
        self.assertEqual(sorted(un["uninstalled"]), ["gambatte", "gpsp"])
        self.assertEqual(os.listdir(port_dir), [])
        self.assertEqual(os.listdir(view), [])
        for rel, text in self.all_jsons_under_root().items():
            self.assertNotIn("pixeltether", text.lower(), rel)
        self.assertEqual(self.protected_hashes(), before_hashes)

    def test_install_only_adds_one_libretro_key_and_uninstall_cleans_all_jsons(self):
        stock_before = {rel: text for rel, text in self.all_jsons_under_root().items()
                        if rel.startswith("/" + STOCK_DIR_REL + "/")}
        self.assertEqual(len(stock_before), 6)

        rc, r = self.run_mounted(self.ext4_entries(), "install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(r["registered"]),
                         ["Nintendo Game Boy", "Nintendo Game Boy Advance", "Nintendo Game Boy Color"])

        # Stock JSONs are never modified
        stock_after = {rel: text for rel, text in self.all_jsons_under_root().items()
                       if rel.startswith("/" + STOCK_DIR_REL + "/")}
        self.assertEqual(stock_after, stock_before)

        expected = {
            "Nintendo Game Boy Advance": ("pixeltether link gpsp", "gpsp_pixeltether_libretro.so", "gpSP"),
            "Nintendo Game Boy": ("pixeltether link gambatte", "gambatte_pixeltether_libretro.so", "Gambatte"),
            "Nintendo Game Boy Color": ("pixeltether link gambatte", "gambatte_pixeltether_libretro.so", "Gambatte"),
        }
        user_nintendo = os.path.join(self.root, USER_DIR_REL, "Nintendo")
        self.assertEqual(sorted(os.listdir(user_nintendo)), sorted(k + ".json" for k in expected))
        self.assertFalse(os.path.exists(os.path.join(self.root, USER_DIR_REL, "SNK")))

        for sysname, (want_key, want_so, want_cfg) in expected.items():
            with self.subTest(sysname):
                stock_doc = json.loads(self.read("%s/Nintendo/%s.json" % (STOCK_DIR_REL, sysname)).decode())
                user_doc = json.loads(self.read("%s/Nintendo/%s.json" % (USER_DIR_REL, sysname)).decode())
                self.assertEqual(set(user_doc.keys()), set(stock_doc.keys()))
                for k in stock_doc:
                    if k != "libretro":
                        self.assertEqual(user_doc[k], stock_doc[k], k)
                added_keys = set(user_doc["libretro"]) - set(stock_doc["libretro"])
                removed_keys = set(stock_doc["libretro"]) - set(user_doc["libretro"])
                self.assertEqual(added_keys, {want_key})
                self.assertEqual(removed_keys, set())
                for sk, sv in stock_doc["libretro"].items():
                    self.assertEqual(user_doc["libretro"][sk], sv)
                ent = user_doc["libretro"][want_key]
                self.assertEqual(ent["core"], want_so)
                self.assertEqual(ent["config"], want_cfg)
                self.assertEqual(ent["bios_required"], 0)

        rc, un = self.run_mounted(self.ext4_entries(), "uninstall")
        self.assertEqual(rc, 0, un)
        for rel, text in self.all_jsons_under_root().items():
            self.assertNotIn("pixeltether", text.lower(), rel)

    def test_uninstall_removes_ours_and_keeps_entries_added_later_by_user(self):
        rc, r = self.run_mounted(self.ext4_entries(), "install")
        self.assertEqual(rc, 0, r)

        gba_rel = USER_DIR_REL + "/Nintendo/Nintendo Game Boy Advance.json"
        gba = json.loads(self.read(gba_rel).decode())
        gba["libretro"]["my_custom_gba"] = {
            "name": "My Custom GBA", "core": "my_custom_gba_libretro.so",
            "config": "MyGBA", "bios_required": 0,
        }
        gba["user_note"] = "keep-this"
        self.write(gba_rel, json.dumps(gba, indent=4) + "\n")

        gb_rel = USER_DIR_REL + "/Nintendo/Nintendo Game Boy.json"
        gb = json.loads(self.read(gb_rel).decode())
        gb["libretro"]["sameboy"] = {
            "name": "SameBoy", "core": "sameboy_libretro.so",
            "config": "SameBoy", "bios_required": 0,
        }
        self.write(gb_rel, json.dumps(gb, indent=4) + "\n")

        rc, un = self.run_mounted(self.ext4_entries(), "uninstall")
        self.assertEqual(rc, 0, un)

        gba_after = json.loads(self.read(gba_rel).decode())
        self.assertNotIn("pixeltether link gpsp", gba_after["libretro"])
        self.assertIn("my_custom_gba", gba_after["libretro"])
        self.assertIn("mgba", gba_after["libretro"])
        self.assertIn("gpsp", gba_after["libretro"])
        self.assertEqual(gba_after["user_note"], "keep-this")

        gb_after = json.loads(self.read(gb_rel).decode())
        self.assertNotIn("pixeltether link gambatte", gb_after["libretro"])
        self.assertIn("sameboy", gb_after["libretro"])
        self.assertIn("gambatte", gb_after["libretro"])

        # Unmodified GBC user definition was removed cleanly
        self.assertFalse(os.path.exists(os.path.join(self.root, USER_DIR_REL,
                                                     "Nintendo/Nintendo Game Boy Color.json")))
        for rel, text in self.all_jsons_under_root().items():
            self.assertNotIn("pixeltether", text.lower(), rel)

    def test_leftover_2606_user_core_json_is_ignored_on_2612(self):
        leftover_rel = "run/muos/storage/info/manifest/core.json"
        leftover = json.dumps({
            "Nintendo Game Boy Advance": {
                "catalogue": "Nintendo Game Boy Advance", "runtime": "retroarch", "default": "mGBA",
                "folders": ["gba"],
                "libretro": {"gpSP": {"name": "gpSP", "core": "gpsp_libretro.so",
                                      "launcher": "general.sh", "config": "gpSP"}},
            }
        }, indent=4) + "\n"
        self.write(leftover_rel, leftover)

        rc, r = self.run_mounted(self.ext4_entries(), "install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(r["registered"]),
                         ["Nintendo Game Boy", "Nintendo Game Boy Advance", "Nintendo Game Boy Color"])
        self.assertEqual(self.read(leftover_rel), leftover.encode())
        self.assertTrue(os.path.isfile(os.path.join(self.root, USER_DIR_REL,
                                                    "Nintendo/Nintendo Game Boy Advance.json")))

        rc, un = self.run_mounted(self.ext4_entries(), "uninstall")
        self.assertEqual(rc, 0, un)
        self.assertEqual(self.read(leftover_rel), leftover.encode())
        for rel, text in self.all_jsons_under_root().items():
            self.assertNotIn("pixeltether", text.lower(), rel)

    def test_registration_made_on_2606_is_cleaned_after_the_update_to_2612(self):
        """muOS 2612 splits a user's 2606 core.json into one file per system: our record still names core.json."""
        self.assertEqual(self.run_mounted(self.ext4_entries(), "install")[0], 0)
        man = self.manifest()
        man["registrations"] = {"core.json": {"adapter": "muos_manifest", "cores": ["gambatte", "gpsp"], "created": 1,
                                              "changes": [{"type": "muos_core_json", "existed": False, "backup": None,
                                                           "target": "run/muos/storage/info/manifest/core.json",
                                                           "sha_after": "0" * 64, "mode": None, "orig_sha256": None,
                                                           "added": [["gpsp", ["Nintendo Game Boy Advance"],
                                                                      "pixeltether link gpsp",
                                                                      "gpsp_pixeltether_libretro.so"]]}]}}
        with open(self.conf("manifest.json"), "w") as f:
            json.dump(man, f)
        gb_rel = USER_DIR_REL + "/Nintendo/Nintendo Game Boy.json"
        gb = json.loads(self.read(gb_rel).decode())
        gb["default"] = "pixeltether link gambatte"           # the user made it the default
        self.write(gb_rel, json.dumps(gb))
        rc, un = self.run_mounted(self.ext4_entries(), "uninstall")
        self.assertEqual(rc, 0, un)
        self.assertEqual(os.listdir(os.path.join(self.root, USER_DIR_REL, "Nintendo")), [])
        for rel, text in self.all_jsons_under_root().items():
            self.assertNotIn("pixeltether", text.lower(), rel)

    def test_cores_already_in_memory_are_moved_to_the_permanent_folder(self):
        self.assertEqual(self.run_mounted(self.ext4_entries(), "install")[0], 0)      # what older versions did
        self.install_loader()
        entries = self.tmpfs_entries()
        rc, r = self.run_mounted(entries, "install", linker=self.rebuild_links)
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["active_after_reboot"])
        self.assertEqual({os.path.dirname(e["path"]) for e in self.manifest()["entries"] if e["kind"] == "core"},
                         {BOOT_PORT_CORE})
        rc, chk = self.run_mounted(entries, "check")
        self.assertEqual((rc, chk["needs_repair"], chk["missing"]), (0, False, []), chk)

    def test_missing_core_without_a_permanent_folder_gives_the_clear_error(self):
        self.assertEqual(self.run_mounted(self.ext4_entries(), "install")[0], 0)
        for fn in os.listdir(os.path.join(self.root, "opt/muos/share/core")):
            os.unlink(os.path.join(self.root, "opt/muos/share/core", fn))
        entries = self.tmpfs_entries()
        rc, chk = self.run_mounted(entries, "check")
        self.assertEqual((rc, chk["missing"]), (0, ["gambatte", "gpsp"]))
        before = self.tree_snapshot()
        rc, r = self.run_mounted(entries, "install")
        self.assertEqual((rc, r["error"]), (1, "msg.core_dir_not_persistent"))
        self.assertEqual(self.tree_snapshot(), before)

    def test_overlay_whose_upperdir_has_no_cores_folder_yet(self):
        """Root overlay with a persistent upperdir: share/core appears in it only after the first write."""
        up = os.path.join(self.t, "upper")
        os.makedirs(up)
        for fst, want in (("ext4", 0), ("tmpfs", 1)):
            entries = [(1, "/", "/dev/root", "rw", "ext4", "rw"), (2, up, "/dev/x", "rw", fst, "rw"),
                       (3, self.root, "overlay", "rw", "overlay", "rw,lowerdir=/ro,upperdir=%s,workdir=/w" % up)]
            with self.subTest(fst):
                rc, r = self.run_mounted(entries, "install", "--authorize", up)
                if want:
                    self.assertEqual((rc, r["error"]), (1, "msg.core_dir_not_persistent"))
                else:
                    self.assertNotIn("error", r)

    def test_uninstall_refused_while_assigned(self):
        rc, r = self.run_mounted(self.ext4_entries(), "install")
        self.assertEqual(rc, 0, r)

        cfg_rel = "opt/muos/share/info/content/Nintendo Game Boy Advance/core.cfg"
        self.write(cfg_rel, "gpsp_pixeltether_libretro.so\nNintendo Game Boy Advance\n")
        before = self.tree_snapshot()
        man_before = self.manifest()

        rc, un = self.run_mounted(self.ext4_entries(), "uninstall")
        self.assertEqual(rc, 1, un)
        self.assertEqual(un["error"], "msg.core_still_assigned")
        self.assertEqual(self.tree_snapshot(), before)
        self.assertEqual(self.manifest(), man_before)

        rc, un_gba = self.run_mounted(self.ext4_entries(), "uninstall", "gpsp")
        self.assertEqual(rc, 1, un_gba)
        self.assertEqual(un_gba["error"], "msg.core_still_assigned")
        self.assertEqual(self.tree_snapshot(), before)

        # Unassigned core can still be uninstalled
        rc, un_gb = self.run_mounted(self.ext4_entries(), "uninstall", "gambatte")
        self.assertEqual(rc, 0, un_gb)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so")))

        # Once user switches assignment away from our core, uninstall succeeds
        self.write(cfg_rel, "mgba_libretro.so\nNintendo Game Boy Advance\n")
        rc, un2 = self.run_mounted(self.ext4_entries(), "uninstall")
        self.assertEqual(rc, 0, un2)
        self.assertFalse(os.path.exists(os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so")))
        for rel, text in self.all_jsons_under_root().items():
            self.assertNotIn("pixeltether", text.lower(), rel)


class MuxLaunchShellTests(unittest.TestCase):
    def _mux_launch_path(self):
        d = os.path.dirname(os.path.abspath(__file__))
        for _ in range(5):
            d = os.path.dirname(d)
        return os.path.join(d, "packaging", "muxapp", "mux_launch.sh")

    def test_mux_launch_sources_retro_and_calls_setup_app_with_and_without_stage_sh(self):
        src = self._mux_launch_path()
        if not os.path.isfile(src):
            self.skipTest("mux_launch.sh not found: %s" % src)
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash not found in PATH")

        with open(src, "r", encoding="utf-8", errors="replace") as f:
            script_text = f.read()

        for with_stage in (True, False):
            with self.subTest(stage_sh=with_stage), tempfile.TemporaryDirectory() as tmp:
                t = os.path.realpath(tmp)
                fake_muos = os.path.join(t, "opt_muos")
                var_dir = os.path.join(fake_muos, "script", "var")
                app_dir = os.path.join(t, "muxapp")
                fake_bin = os.path.join(t, "bin")
                home_dir = os.path.join(t, "home")
                env_out = os.path.join(t, "py_env.txt")
                for d in (var_dir, app_dir, fake_bin, home_dir, os.path.join(fake_muos, "config", "system")):
                    os.makedirs(d, exist_ok=True)

                with open(os.path.join(fake_muos, "config", "system", "version"), "w", newline="\n") as f:
                    f.write("2606.0_TEST\n" if with_stage else "2612_TEST\n")

                # Stub common muOS var scripts; stage.sh exists ONLY when with_stage is True
                with open(os.path.join(var_dir, "func.sh"), "w", newline="\n") as f:
                    f.write("SET_VAR() { :; }\nGET_VAR() { echo 0; }\nFRONTEND() { :; }\n")
                for stub in ("base.sh", "device.sh"):
                    with open(os.path.join(var_dir, stub), "w", newline="\n") as f:
                        f.write(":\n")
                with open(os.path.join(var_dir, "retro.sh"), "w", newline="\n") as f:
                    f.write(
                        "export PT_TEST_RETRO_SOURCED=1\n"
                        "SETUP_APP() {\n"
                        "    export PT_TEST_SETUP_APP_CALLED=1\n"
                        "    export PT_TEST_SETUP_APP_ARGS=\"$*\"\n"
                        "}\n"
                        "SETUP_SDL_ENVIRONMENT() { :; }\n"
                        "SET_VAR() { :; }\n"
                        "GET_VAR() { echo 0; }\n"
                        "FRONTEND() { :; }\n"
                    )
                if with_stage:
                    with open(os.path.join(var_dir, "stage.sh"), "w", newline="\n") as f:
                        f.write(
                            "export PT_TEST_STAGE_SOURCED=1\n"
                            "SETUP_STAGE_OVERLAY() {\n"
                            "    export PT_TEST_STAGE_OVERLAY_CALLED=1\n"
                            "}\n"
                        )

                fake_py = os.path.join(fake_bin, "python3")
                with open(fake_py, "w", newline="\n") as f:
                    f.write("#!/bin/sh\nenv > \"$PT_TEST_ENV_OUT\"\nexit 0\n")
                os.chmod(fake_py, 0o755)

                launch_copy = os.path.join(app_dir, "mux_launch.sh")
                with open(launch_copy, "w", encoding="utf-8", newline="\n") as f:
                    f.write(script_text.replace("/opt/muos", fake_muos))
                os.chmod(launch_copy, 0o755)

                run_env = os.environ.copy()
                run_env["PATH"] = fake_bin + os.pathsep + run_env.get("PATH", "")
                run_env["HOME"] = home_dir
                run_env["PT_TEST_ENV_OUT"] = env_out

                proc = subprocess.run(
                    [bash, launch_copy], cwd=app_dir, env=run_env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    universal_newlines=True, timeout=15,
                )
                self.assertEqual(proc.returncode, 0,
                                 "mux_launch.sh failed (stage=%s): stdout=%r stderr=%r"
                                 % (with_stage, proc.stdout, proc.stderr))
                self.assertTrue(os.path.isfile(env_out), "fake python3 was not invoked")

                recorded = {}
                with open(env_out, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if "=" in line:
                            k, _, v = line.rstrip("\r\n").partition("=")
                            recorded[k] = v
                self.assertEqual(recorded.get("PT_TEST_RETRO_SOURCED"), "1",
                                 "retro.sh was not sourced (stage=%s)" % with_stage)
                self.assertEqual(recorded.get("PT_TEST_SETUP_APP_CALLED"), "1",
                                 "SETUP_APP was not called (stage=%s)" % with_stage)


if __name__ == "__main__":
    unittest.main()
