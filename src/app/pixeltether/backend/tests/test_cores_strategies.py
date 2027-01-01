"""Per-firmware core install strategies (loadable + selectable, never remounting). FAKE TREES ONLY.

Firmware mechanisms come from the sources listed in firmware.py; none of this was run on a device."""
import json
import os
import re
import subprocess
import unittest
from unittest import mock

from cores_testlib import FwBase, devfn, mountinfo  # noqa: I001  (sets sys.path)
import cores  # noqa: E402

RO_KEY = "msg.cores_readonly_needs_overlay"
MANIFEST_REL = "run/muos/storage/info/manifest/core/Nintendo"
BASE_REL = "opt/muos/share/info/manifest/core/Nintendo"


def jload(b):
    return json.loads(b.decode() if isinstance(b, bytes) else b)


class MuosStrategy(FwBase):
    kind = "muos"

    def user(self, name):
        return jload(self.read("%s/%s.json" % (MANIFEST_REL, name)))

    def test_install_makes_cores_selectable_in_core_assign(self):
        def base_files():
            return {k: v for k, v in self.tree_snapshot().items() if k.startswith("/" + BASE_REL)}
        base_before = base_files()
        self.assertEqual(len(base_before), 3)
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(r["registered"]), ["Nintendo Game Boy", "Nintendo Game Boy Advance",
                                                   "Nintendo Game Boy Color"])
        self.assertEqual(r["register_mechanism"], "muos_manifest")
        self.assertFalse(r["needs_frontend_restart"])               # muOS re-reads the manifest on its own
        gba = self.user("Nintendo Game Boy Advance")
        ent = gba["libretro"]["pixeltether link gpsp"]
        self.assertEqual(ent["core"], "gpsp_pixeltether_libretro.so")
        self.assertEqual((ent["launcher"], ent["config"]), ("general.sh", "gpSP"))   # cloned from the stock entry
        self.assertEqual(list(gba["libretro"])[:2], ["mGBA", "gpSP"])                # stock entries untouched, in order
        self.assertEqual(gba["default"], "mGBA")                                     # selectable, not forced
        gb = self.user("Nintendo Game Boy Color")
        self.assertEqual(gb["libretro"]["pixeltether link gambatte"]["core"], "gambatte_pixeltether_libretro.so")
        self.assertEqual(base_files(), base_before)                                  # the image's files are never written
        self.assertTrue(os.path.isfile(os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so")))

    def test_uninstall_removes_registration_and_files(self):
        before = self.tree_snapshot()
        self.assertEqual(self.run_cmd("install")[0], 0)
        rc, r = self.run_cmd("uninstall")
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(r["unregistered"]), 3)
        self.assertEqual(self.manifest()["registrations"], {})
        self.assertEqual(self.tree_snapshot(), before)

    def test_existing_user_definition_is_used_and_restored_byte_identical(self):
        mine = json.dumps({"catalogue": "Mine", "libretro": {"gpSP": {"name": "gpSP", "core": "gpsp_libretro.so",
                                                                       "launcher": "mine.sh"}}, "x": 1}, indent=2)
        self.write("%s/Nintendo Game Boy Advance.json" % MANIFEST_REL, mine)
        self.assertEqual(self.run_cmd("install")[0], 0)
        d = self.user("Nintendo Game Boy Advance")
        self.assertEqual((d["catalogue"], d["x"]), ("Mine", 1))      # the user's definition wins, as in manifest.sh
        self.assertEqual(d["libretro"]["pixeltether link gpsp"]["launcher"], "mine.sh")
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        self.assertEqual(self.read("%s/Nintendo Game Boy Advance.json" % MANIFEST_REL), mine.encode())

    def test_reinstall_is_idempotent(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        before = self.tree_snapshot()
        rc, r = self.run_cmd("install")
        self.assertEqual((rc, r["registered"]), (0, []), r)
        self.assertEqual(self.tree_snapshot(), before)

    def test_user_edit_of_registration_is_kept_and_only_our_entry_goes(self):
        self.run_cmd("install")
        p = "%s/Nintendo Game Boy Advance.json" % MANIFEST_REL
        d = json.loads(self.read(p))
        d["libretro"]["mine"] = {"name": "Mine", "core": "mine_libretro.so"}
        self.write(p, json.dumps(d))
        rc, r = self.run_cmd("uninstall", "gpsp")
        self.assertEqual(rc, 0, r)
        self.assertFalse(os.path.exists(os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so")))
        want = {k: v for k, v in d["libretro"].items() if v["core"] != "gpsp_pixeltether_libretro.so"}
        self.assertEqual(len(want), len(d["libretro"]) - 1)
        after = json.loads(self.read(p))
        self.assertEqual(after["libretro"], want)
        self.assertEqual({k: v for k, v in after.items() if k != "libretro"}, {k: v for k, v in d.items() if k != "libretro"})

    def test_unknown_manifest_layout_installs_but_warns(self):
        os.system("rm -rf '%s'" % os.path.join(self.root, "opt/muos/share/info/manifest"))
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["registered"], [])
        self.assertIn("msg.core_register_unsupported", r["warnings"])
        self.assertFalse(r["install_plan"]["register_supported"])

    def test_manifest_user_dir_read_only_is_skipped_not_forced(self):
        ud = os.path.realpath(os.path.join(self.root, "run/muos/storage"))
        real = cores._statvfs_ro
        with mock.patch.object(cores, "_statvfs_ro", lambda p: os.path.realpath(p).startswith(ud) or real(p)):
            rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual((r["registered"], r["warnings"].count("msg.core_register_unsupported")), ([], 1))
        self.assertFalse(os.path.exists(os.path.join(self.root, MANIFEST_REL)))

    def test_default_after_registration_and_report(self):
        self.run_cmd("install")
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)
        plan = self.run_cmd("info")[1]["install_plan"]
        self.assertEqual((plan["strategy"], plan["register"], plan["can_install"], plan["persistent"]),
                         ("dir", "muos_manifest", True, True))
        self.assertTrue(plan["register_supported"])
        self.assertFalse(plan["needs_frontend_restart"])
        self.assertEqual(self.run_cmd("info")[1]["cores"][1]["registered"], ["Nintendo Game Boy Advance"])


class Muos2606Strategy(FwBase):
    """muOS 2606.0 "Andromeda" single-file manifest (core.json: user SD copy overriding stock)."""
    kind = "muos_2606"
    STOCK_REL = "opt/muos/share/info/manifest/core.json"
    USER_REL = "run/muos/storage/info/manifest/core.json"

    def _add_catalog_cores(self):
        import hashlib
        specs = [
            ("nes", "FCEUmm", "PixelTether Link (FCEUmm)", "fceumm_libretro.so", ["nes"],
             {"nes": ["Nintendo NES-Famicom", "NES"]}),
            ("snes", "Snes9x", "PixelTether Link (Snes9x)", "snes9x_libretro.so", ["snes"],
             {"snes": ["Nintendo SNES-SFC", "SNES"]}),
            ("neogeo", "FBNeo", "PixelTether Link (FBNeo)", "fbneo_libretro.so", ["neogeo"],
             {"neogeo": ["SNK Neo Geo", "NEOGEO"]}),
        ]
        cdir = os.path.join(self.app, "cores", "catalog")
        bdir = os.path.join(self.app, "cores", "aarch64", "glibc2.28")
        os.makedirs(cdir, exist_ok=True)
        for cid, name, label, stock, systems, muos_folders in specs:
            so = b"\x7fELFfake-core-LIBNAME=" + name.encode() + b" " + cid.encode() * 64
            info = ('display_name = "%s"\n' % label).encode()
            with open(os.path.join(bdir, "%s_pixeltether_libretro.so" % cid), "wb") as f:
                f.write(so)
            with open(os.path.join(bdir, "%s_pixeltether_libretro.info" % cid), "wb") as f:
                f.write(info)
            man = {
                "schema": 1, "kind": "core", "core": cid, "name": name, "label": label,
                "version": "1.0.0", "min_app": "0.8.2", "capability": "link-serial",
                "asset": "PixelTether-%s-v1.0.0-core.zip" % cid,
                "so": "%s_pixeltether_libretro.so" % cid,
                "info": "%s_pixeltether_libretro.info" % cid,
                "stock": stock, "systems": systems, "muos_folders": muos_folders,
                "files": {"aarch64": {
                    "so": {"sha256": hashlib.sha256(so).hexdigest(), "size": len(so)},
                    "info": {"sha256": hashlib.sha256(info).hexdigest(), "size": len(info)},
                }},
            }
            with open(os.path.join(cdir, cid + ".json"), "w") as f:
                json.dump(man, f)

    def user_doc(self):
        return jload(self.read(self.USER_REL))

    def test_install_registers_all_six_systems_and_stock_is_never_touched(self):
        self._add_catalog_cores()
        stock_before = self.read(self.STOCK_REL)
        self.assertFalse(os.path.exists(os.path.join(self.root, self.USER_REL)))

        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["registered"], ["core.json"])
        self.assertEqual(r["register_mechanism"], "muos_manifest")
        self.assertFalse(r["needs_frontend_restart"])
        self.assertEqual(self.read(self.STOCK_REL), stock_before)

        doc = self.user_doc()
        expected = [
            ("Nintendo Game Boy Advance", "PixelTether Link (gpSP)", "gpsp_pixeltether_libretro.so", "gpSP"),
            ("Nintendo Game Boy", "PixelTether Link (Gambatte)", "gambatte_pixeltether_libretro.so", "Gambatte"),
            ("Nintendo Game Boy Color", "PixelTether Link (Gambatte)", "gambatte_pixeltether_libretro.so", "Gambatte"),
            ("Nintendo NES-Famicom", "PixelTether Link (FCEUmm)", "nes_pixeltether_libretro.so", "FCEUmm"),
            ("Nintendo SNES-SFC", "PixelTether Link (Snes9x)", "snes_pixeltether_libretro.so", "Snes9x"),
            ("SNK Neo Geo", "PixelTether Link (FBNeo)", "neogeo_pixeltether_libretro.so", "FBNeo"),
        ]
        for syskey, label, sofile, cfg in expected:
            with self.subTest(syskey):
                lr = doc[syskey]["libretro"]
                key = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+ -]", " ", label.lower())).strip()
                self.assertEqual(key, key.lower(), "muOS keys are lowercase (launch name mu-<key>)")
                self.assertIn(key, lr)
                self.assertNotIn(label, lr)
                self.assertEqual(lr[key]["core"], sofile)
                self.assertEqual(lr[key]["name"], label)
                self.assertEqual((lr[key]["launcher"], lr[key]["config"]), ("general.sh", cfg))
                self.assertTrue(doc[syskey]["folders"])

        # Re-install is idempotent
        before = self.tree_snapshot()
        rc, r = self.run_cmd("install")
        self.assertEqual((rc, r["registered"]), (0, []), r)
        self.assertEqual(self.tree_snapshot(), before)

    def test_uninstall_removes_created_user_core_json_and_partial_uninstall_keeps_others(self):
        self._add_catalog_cores()
        before = self.tree_snapshot()
        stock_before = self.read(self.STOCK_REL)
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.assertTrue(os.path.isfile(os.path.join(self.root, self.USER_REL)))

        # Partial uninstall removes ONLY the uninstalled core's entry
        rc, r = self.run_cmd("uninstall", "snes")
        self.assertEqual(rc, 0, r)
        doc = self.user_doc()
        self.assertNotIn("pixeltether link snes9x", doc["Nintendo SNES-SFC"]["libretro"])
        self.assertIn("pixeltether link gpsp", doc["Nintendo Game Boy Advance"]["libretro"])
        self.assertIn("pixeltether link fbneo", doc["SNK Neo Geo"]["libretro"])

        # Full uninstall removes the user core.json we created and restores exact snapshot
        rc, r = self.run_cmd("uninstall")
        self.assertEqual(rc, 0, r)
        self.assertFalse(os.path.exists(os.path.join(self.root, self.USER_REL)))
        self.assertEqual(self.read(self.STOCK_REL), stock_before)
        self.assertEqual(self.manifest()["registrations"], {})
        self.assertEqual(self.tree_snapshot(), before)

    def test_existing_user_core_json_wins_and_is_restored_byte_identical(self):
        stock_before = self.read(self.STOCK_REL)
        mine = json.dumps({
            "Nintendo Game Boy Advance": {
                "catalogue": "My GBA", "runtime": "retroarch", "default": "gpSP",
                "folders": ["gba", "my-gba"],
                "libretro": {"gpSP": {"name": "gpSP", "core": "gpsp_libretro.so",
                                      "launcher": "custom.sh", "config": "MyGBA"}},
                "custom_flag": True,
            },
            "Nintendo Game Boy": {
                "catalogue": "My GB", "runtime": "retroarch", "default": "Gambatte",
                "folders": ["gb"],
                "libretro": {"Gambatte": {"name": "Gambatte", "core": "gambatte_libretro.so",
                                          "launcher": "custom.sh", "config": "MyGB"}},
            },
        }, indent=2)
        self.write(self.USER_REL, mine)
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        doc = self.user_doc()
        self.assertTrue(doc["Nintendo Game Boy Advance"]["custom_flag"])
        self.assertEqual(doc["Nintendo Game Boy Advance"]["libretro"]["pixeltether link gpsp"]["launcher"],
                         "custom.sh")
        self.assertEqual(self.read(self.STOCK_REL), stock_before)
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        self.assertEqual(self.read(self.USER_REL), mine.encode())

    def test_user_edit_to_other_system_preserved_when_uninstalling(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        doc = self.user_doc()
        doc["Nintendo SNES-SFC"]["user_note"] = "kept"
        self.write(self.USER_REL, json.dumps(doc, indent=4) + "\n")
        rc, r = self.run_cmd("uninstall")
        self.assertEqual(rc, 0, r)
        after = self.user_doc()
        self.assertEqual(after["Nintendo SNES-SFC"]["user_note"], "kept")
        self.assertNotIn("pixeltether link gpsp", after["Nintendo Game Boy Advance"]["libretro"])
        self.assertNotIn("pixeltether link gambatte", after["Nintendo Game Boy"]["libretro"])

    def test_nested_namespace_core_json_layout_supported(self):
        nested = {
            "Nintendo": {
                "Nintendo Game Boy Advance": {
                    "catalogue": "Nintendo Game Boy Advance", "runtime": "retroarch", "default": "mGBA",
                    "folders": ["gba"],
                    "libretro": {"gpSP": {"name": "gpSP", "core": "gpsp_libretro.so",
                                          "launcher": "general.sh", "config": "gpSP"}},
                }
            }
        }
        self.write(self.STOCK_REL, json.dumps(nested, indent=4) + "\n")
        rc, r = self.run_cmd("install", "gpsp")
        self.assertEqual(rc, 0, r)
        doc = self.user_doc()
        self.assertEqual(doc["Nintendo"]["Nintendo Game Boy Advance"]["libretro"]["pixeltether link gpsp"]["core"],
                         "gpsp_pixeltether_libretro.so")
        self.assertEqual(self.run_cmd("uninstall", "gpsp")[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.root, self.USER_REL)))


class OverlayBase(FwBase):
    """ROCKNIX-like /tmp/cores overlay (lower RO squashfs, upper /storage/cores)."""
    kind = "rocknix"
    cfgp = "/storage/.config/system/configs/system.cfg"
    esdir = "/storage/.config/emulationstation"

    def mounted(self, extra_opts="rw", app_dev=None):
        up = os.path.join(self.root, "storage/cores")
        ov = os.path.join(self.root, "tmp/cores")
        entries = [(1, "/", "/dev/root"),
                   (9, ov, "overlay", extra_opts, "overlay", "%s,lowerdir=/usr/lib/libretro,upperdir=%s,workdir=/w"
                    % (extra_opts, up))]
        if app_dev:
            entries.append((7, self.app, app_dev))
        return entries

    def run_ov(self, entries, *argv):
        with mock.patch.object(cores, "_read_mountinfo", return_value=mountinfo(entries)), \
                mock.patch.object(cores, "_st_dev", devfn(entries)):
            return self.run_cmd(*argv)

    def listing(self, rel):
        d = os.path.join(self.root, rel)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def es(self, system):
        return self.read("%s/es_systems_pixeltether_%s.cfg" % (self.esdir, system)).decode()


class RocknixOverlay(OverlayBase):
    def test_install_through_merged_mount_persists_in_upper(self):
        rc, r = self.run_ov(self.mounted(), "install")
        self.assertEqual(rc, 0, r)
        want = ["gambatte_pixeltether_libretro.info", "gambatte_pixeltether_libretro.so",
                "gpsp_pixeltether_libretro.info", "gpsp_pixeltether_libretro.so"]
        self.assertEqual(self.listing("tmp/cores"), want)           # RetroArch loads /tmp/cores (runemu -L, cfg)
        self.assertEqual(self.listing("storage/cores"), [])         # never written behind the overlay's back
        self.assertEqual(self.listing("usr/lib/libretro"), [])      # the read-only lower is never touched
        p = r["install_plan"]
        self.assertEqual((p["strategy"], p["write_via"], p["persistent"], p["active_after_reboot"]),
                         ("overlay", "overlay", True, False))
        self.assertEqual(p["target_dir"], "/tmp/cores")
        self.assertEqual(p["persist_dir"], "/storage/cores")
        self.assertEqual({e["path"].rsplit("/", 1)[0] for e in self.manifest()["entries"]}, {"/tmp/cores"})

    def test_install_registers_cores_in_user_es_overlay_keeping_stock_cores(self):
        rc, r = self.run_ov(self.mounted(), "install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(r["registered"]), ["gb", "gba", "gbc"])
        self.assertTrue(r["needs_frontend_restart"])
        self.assertIn("msg.cores_restart_frontend", r["warnings"])
        gba = self.es("gba")
        self.assertIn("<name>gba</name>", gba)
        self.assertIn("<core>gpsp_pixeltether</core>", gba)
        for c in ("mgba", "gpsp", "vbam"):                           # ES-next replaces <emulators>: keep every stock core
            self.assertIn(">%s</core>" % c, gba)
        self.assertIn('<core default="true">mgba</core>', gba)
        self.assertIn("<core>gambatte_pixeltether</core>", self.es("gbc"))
        self.assertTrue(gba.index("<emulators>") < gba.index("gpsp_pixeltether") < gba.index("</emulators>"))
        self.assertEqual(len(re.findall("<system>", gba)), 1)
        base = os.path.join(self.root, "usr/config/emulationstation/es_systems.cfg")
        with open(base) as f:
            self.assertNotIn("pixeltether", f.read())               # the image's es_systems.cfg is never written

    def test_select_restore_uninstall_roundtrip(self):
        before = self.tree_snapshot()
        self.assertEqual(self.run_ov(self.mounted(), "install")[0], 0)
        cfg_before = self.read(self.cfgp)
        rc, r = self.run_ov(self.mounted(), "set-default")
        self.assertEqual(rc, 0, r)
        t = self.read(self.cfgp).decode()
        self.assertIn("gba.emulator=retroarch\n", t)                 # ROCKNIX emulator name (runemu.sh), not "libretro"
        self.assertIn("gba.core=gpsp_pixeltether\n", t)
        self.assertIn("gb.core=gambatte_pixeltether\n", t)
        self.assertTrue(all(d["verified_config"] for d in r["defaults"]), r)
        self.assertEqual(self.run_ov(self.mounted(), "restore")[0], 0)
        self.assertEqual(self.read(self.cfgp), cfg_before)
        rc, r = self.run_ov(self.mounted(), "uninstall")
        self.assertEqual(rc, 0, r)
        self.assertEqual(self.tree_snapshot(), before)               # as if we had never been here

    def test_default_not_verified_when_frontend_cannot_see_the_core(self):
        self.assertEqual(self.run_ov(self.mounted(), "install")[0], 0)
        os.unlink(os.path.join(self.root, "storage/.config/emulationstation/es_systems_pixeltether_gba.cfg"))
        cfg_before = self.read(self.cfgp)
        rc, r = self.run_ov(self.mounted(), "set-default", "gba", "gpsp")
        self.assertEqual((rc, r["error"]), (1, "msg.auto_default_unsupported"))
        self.assertEqual(self.read(self.cfgp), cfg_before)           # ES would ignore gba.core: nothing is written

    def test_other_user_es_definition_is_the_base_and_is_not_modified(self):
        mine = cores._enc(build_custom_es())
        self.write("%s/es_systems_mine.cfg" % self.esdir, mine)
        self.assertEqual(self.run_ov(self.mounted(), "install")[0], 0)
        gba = self.es("gba")
        self.assertIn(">my_core</core>", gba)                        # ES merges es_systems_*.cfg: the user's list wins
        self.assertNotIn(">vbam</core>", gba)
        self.assertEqual(self.read("%s/es_systems_mine.cfg" % self.esdir), mine)

    def test_without_overlay_mount_goes_to_persistent_dir_after_reboot(self):
        rc, r = self.run_cmd("install")                              # fake tree: /tmp/cores is a plain directory
        self.assertEqual(rc, 0, r)
        self.assertEqual(self.listing("tmp/cores"), [])
        self.assertEqual(len(self.listing("storage/cores")), 4)
        self.assertTrue(r["active_after_reboot"])
        self.assertIn("msg.cores_active_after_reboot", r["warnings"])
        self.assertEqual(r["install_plan"]["write_via"], "persistent_dir")
        self.assertEqual({e["path"].rsplit("/", 1)[0] for e in self.manifest()["entries"]}, {"/storage/cores"})

    def test_read_only_overlay_refused_nothing_written(self):
        before = self.tree_snapshot()
        rc, r = self.run_ov(self.mounted("ro"), "install")
        self.assertEqual((rc, r["error"]), (1, RO_KEY), r)
        self.assertEqual(self.tree_snapshot(), before)
        self.assertFalse(os.path.exists(self.conf("manifest.json")))
        rc, r = self.run_ov(self.mounted("ro"), "info")
        self.assertEqual(rc, 0)
        self.assertFalse(r["install_plan"]["can_install"])
        self.assertEqual(r["install_plan"]["blocker"], RO_KEY)

    def test_other_filesystem_needs_one_authorization_then_covers_es_config(self):
        # port on SD2, system (and /storage) on the internal card
        entries = self.mounted(app_dev="/dev/mmcblk1p1")
        before = self.tree_snapshot()
        rc, r = self.run_ov(entries, "install")
        self.assertEqual(rc, 1)
        self.assertEqual(list(r), ["needs_authorization"])
        self.assertEqual(self.tree_snapshot(), before)               # nothing written without the user's yes
        rc, r = self.run_ov(entries, "install", "--authorize", r["needs_authorization"])
        self.assertEqual(rc, 0, r)                                   # ES config is on the authorized fs: no 2nd prompt
        self.assertEqual(len(r["registered"]), 3)
        info = self.run_ov(entries, "info")[1]
        self.assertEqual(info["rc"] if "rc" in info else 0, 0)
        self.assertFalse(info["install_plan"]["can_install"])        # info never installs; it says what it needs
        self.assertTrue(info["install_plan"]["needs_authorization"].endswith("storage/cores"))

    def test_reinstall_and_update_are_idempotent(self):
        self.assertEqual(self.run_ov(self.mounted(), "install")[0], 0)
        es_before = self.es("gba")
        rc, r = self.run_ov(self.mounted(), "install")
        self.assertEqual((rc, r["installed"], r["registered"]), (0, [], []), r)
        rc, r = self.run_ov(self.mounted(), "update")
        self.assertEqual((rc, r["registered"]), (0, []), r)
        self.assertEqual(self.es("gba"), es_before)
        self.assertEqual(len(self.manifest()["registrations"]), 3)

    def test_install_plan_report_fields(self):
        p = self.run_ov(self.mounted(), "info")[1]["install_plan"]
        self.assertTrue(p["can_install"])
        self.assertEqual((p["register"], p["register_supported"], p["needs_frontend_restart"]),
                         ("es_overlay", True, True))
        self.assertIn("system.cfg", p["select_via"])


class UnofficialOsOverlay(RocknixOverlay):
    kind = "unofficialos"


class AmberelecOverlay(OverlayBase):
    kind = "amberelec"
    cfgp = "/storage/.config/distribution/configs/distribution.conf"
    esdir = "/storage/.emulationstation"

    def test_install_register_select_restore(self):
        before = self.tree_snapshot()
        rc, r = self.run_ov(self.mounted(), "install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(len(self.listing("tmp/cores")), 4)
        self.assertIn("<core>gpsp_pixeltether</core>", self.es("gba"))
        rc, r = self.run_ov(self.mounted(), "set-default")
        self.assertEqual(rc, 0, r)
        t = self.read(self.cfgp).decode()
        self.assertIn("gba.emulator=retroarch\n", t)
        self.assertIn("gba.core=gpsp_pixeltether\n", t)
        self.assertEqual(self.run_ov(self.mounted(), "restore")[0], 0)
        self.assertEqual(self.run_ov(self.mounted(), "uninstall")[0], 0)
        self.assertEqual(self.tree_snapshot(), before)


def build_custom_es():
    return ('<?xml version="1.0"?>\n<systemList>\n  <system>\n    <name>gba</name>\n    <emulators>\n'
            '      <emulator name="retroarch">\n        <cores>\n          <core default="true">my_core</core>\n'
            '        </cores>\n      </emulator>\n    </emulators>\n  </system>\n</systemList>\n')


class ArkFamily(FwBase):
    kind = "arkos"
    # the fake ArkOS es_systems.cfg is the old -L layout without per-system core lists: nothing to register there;
    # the dArkOS fake (%CORE% + <emulators>) gets its core-list entries at install
    want_reg = ([], None)

    def test_install_in_cores_dir_selection_comes_with_set_default(self):
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["registered"], self.want_reg[0])   # dArkOS: selectable in EmulationStation after install
        self.assertEqual(r["strategy"], "dir")
        self.assertEqual(len(os.listdir(os.path.join(self.root, "home/ark/.config/retroarch/cores"))), 4)
        p = r["install_plan"]
        self.assertEqual((p["register"], p["persistent"]), ("es_systems_cfg", True))
        self.assertEqual(r.get("register_mechanism"), "es_systems_cfg")
        self.assertIn("set-default", p["select_via"])
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)


class DarkosFamily(ArkFamily):
    kind = "darkos"
    want_reg = (["es_systems_cfg"], None)


class NoRemount(unittest.TestCase):
    """Whole flows on fake trees; every subprocess/system call is recorded and none may touch mounts."""

    def flow(self, kind, mounted):
        import tempfile
        import io
        import build
        calls = []
        real_popen = subprocess.Popen

        def rec(argv, *a, **k):
            calls.append(list(argv) if isinstance(argv, (list, tuple)) else [str(argv)])
            return real_popen(argv, *a, **k)
        with tempfile.TemporaryDirectory() as t, mock.patch.object(subprocess, "Popen", rec),                 mock.patch.object(os, "system", side_effect=AssertionError("os.system")):
            root, app = os.path.realpath(os.path.join(t, "r")), os.path.realpath(os.path.join(t, "a"))
            os.makedirs(root)
            os.makedirs(app)
            build.make(kind, root, "")
            build.make_package(app)
            env = {"PIXELTETHER_CONF_DIR": os.path.join(app, "conf")}
            entries = [(1, "/", "/dev/root")] + ([(9, os.path.join(root, "tmp/cores"), "overlay", "rw", "overlay",
                                                    "rw,lowerdir=/ro,upperdir=%s,workdir=/w"
                                                    % os.path.join(root, "storage/cores"))] if mounted else [])
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(cores, "_read_mountinfo", return_value=mountinfo(entries)), \
                    mock.patch.object(cores, "_st_dev", devfn(entries)):
                for argv in (["install"], ["set-default"], ["restore"], ["uninstall"]):
                    cores.main(argv, root=root, app_dir=app, out=io.StringIO())
        return calls

    def test_no_mount_commands_anywhere(self):
        for kind, mounted in (("muos", False), ("rocknix", True), ("rocknix", False), ("amberelec", True),
                              ("arkos", False)):
            with self.subTest(kind, mounted=mounted):
                for argv in self.flow(kind, mounted):
                    self.assertFalse(any("mount" in os.path.basename(str(a)) for a in argv), argv)

    def test_source_has_no_mount_invocation(self):
        src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cores.py")
        with open(src) as f:
            code = [ln for ln in f if not ln.lstrip().startswith("#")]
        text = "".join(code)
        self.assertNotRegex(text, r"[\"']remount|remount,|MS_REMOUNT")
        self.assertNotIn("os.system", text)
        self.assertNotIn("MS_REMOUNT", text)


if __name__ == "__main__":
    unittest.main()


class MuosOldLabelKeyMigration(unittest.TestCase):
    def test_old_label_key_moved_to_lowercase_key(self):
        from cores import _muos_put, CORES
        lr = {"gpsp": {"name": "gpSP", "core": "gpsp_libretro.so"},
              "PixelTether Link (gpSP)": {"name": "PixelTether Link (gpSP)", "core": "gpsp_pixeltether_libretro.so",
                                          "governor": "performance"}}
        self.assertTrue(_muos_put(lr, CORES["gpsp"], lr["gpsp"]))
        self.assertNotIn("PixelTether Link (gpSP)", lr)
        self.assertEqual(lr["pixeltether link gpsp"]["core"], "gpsp_pixeltether_libretro.so")
        self.assertEqual(lr["pixeltether link gpsp"]["governor"], "performance")
        self.assertFalse(_muos_put(lr, CORES["gpsp"], lr["gpsp"]), "second run: nothing to change")

    def test_new_title_keeps_the_key(self):
        from cores import _muos_put, _muos_key
        spec = {"file": "psxvk_pixeltether_libretro.so", "label": "PixelTether Link (PS1 Vulkan)",
                "title": "SwanStation Vulkan PixelTether"}
        stock = {"name": "PCSX", "core": "pcsx_rearmed_libretro.so"}
        lr = {"pcsx": stock, "pixeltether link ps1 vulkan": {"name": spec["label"], "core": spec["file"], "governor": "x"}}
        self.assertTrue(_muos_put(lr, spec, stock))
        self.assertEqual(lr, {"pcsx": {"name": "PCSX", "core": "pcsx_rearmed_libretro.so"},
                              _muos_key(spec): {"name": spec["title"], "core": spec["file"], "governor": "x"}})
        self.assertFalse(_muos_put(lr, spec, stock))
        del lr[_muos_key(spec)]
        self.assertTrue(_muos_put(lr, spec, stock))
        self.assertEqual(lr["pixeltether link ps1 vulkan"]["name"], spec["title"])
