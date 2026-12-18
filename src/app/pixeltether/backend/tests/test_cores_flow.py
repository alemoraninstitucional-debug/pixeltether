"""v0.7 install/update/probe/default/restore flows. FAKE TREES ONLY - no device results."""
import json
import os
import unittest
from unittest import mock

from cores_testlib import FwBase, build  # noqa: I001  (sets sys.path)
import cores  # noqa: E402

GB = "Nintendo Game Boy"


class InstallFlowTests(FwBase):
    def test_install_both_default_shape(self):
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["installed"], ["gambatte", "gpsp"])
        self.assertEqual(r["unchanged"], [])
        self.assertFalse(r["ask_default"])
        self.assertEqual(r["default_mapping"], {"gb": "gambatte", "gbc": "gambatte", "gba": "gpsp"})
        self.assertTrue(r["default_supported"])
        self.assertEqual(r["probe"]["gpsp"]["api_version"], 1)
        self.assertEqual(len(os.listdir(os.path.join(self.root, "opt/muos/share/core"))), 2)
        m = self.manifest()
        for k in ("firmware", "fw_version", "arch", "variant", "partition", "entries", "configs", "history",
                  "package_version"):
            self.assertIn(k, m)
        self.assertEqual((m["arch"], m["variant"]), ("aarch64", "glibc2.28"))
        self.assertEqual(len(m["entries"]), 4)
        for e in m["entries"]:
            self.assertEqual(len(e["sha256"]), 64)
        self.assertEqual({"st_dev", "mount_source", "mount_id", "mountpoint"}, set(m["partition"]))

    def test_original_cores_untouched(self):
        d = os.path.join(self.root, "opt/muos/share/core")
        for n in ("mgba_libretro.so", "gpsp_libretro.so", "gambatte_libretro.so"):
            open(os.path.join(d, n), "wb").write(b"orig-" + n.encode())
        before = {n: open(os.path.join(d, n), "rb").read() for n in os.listdir(d)}
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.assertEqual(self.run_cmd("set-default")[0], 0)
        for n, b in before.items():
            self.assertEqual(open(os.path.join(d, n), "rb").read(), b)

    def test_saves_roms_bios_never_touched(self):
        for p in ("/mnt/mmc/ROMS/Nintendo Game Boy/a.gb", "/mnt/mmc/MUOS/save/file/x.srm", "/mnt/mmc/BIOS/gba_bios.bin"):
            self.write(p, b"user data " + p.encode())
        before = self.tree_snapshot()
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.assertEqual(self.run_cmd("set-default")[0], 0)
        self.assertEqual(self.run_cmd("restore")[0], 0)
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        after = self.tree_snapshot()
        for p in before:
            if "/ROMS/" in p or "/save/" in p or "/BIOS/" in p:
                self.assertEqual(after[p], before[p], p)

    def test_reinstall_is_unchanged(self):
        self.run_cmd("install")
        rc, r = self.run_cmd("install")
        self.assertEqual((rc, r["installed"], r["unchanged"]), (0, [], ["gambatte", "gpsp"]))

    def test_update_replaces_and_records_versions(self):
        self.run_cmd("install")
        for n in ("gpsp", "gambatte"):
            with open(os.path.join(self.app, "cores/aarch64/glibc2.28/%s_pixeltether_libretro.so" % n), "ab") as f:
                f.write(b"NEWER")
        rc, r = self.run_cmd("update")
        self.assertEqual((rc, r["updated"]), (0, ["gambatte", "gpsp"]))
        self.assertTrue(open(os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so"), "rb")
                        .read().endswith(b"NEWER"))
        h = self.manifest()["history"]
        self.assertEqual([x["action"] for x in h], ["install", "update"])
        self.assertEqual(h[1]["versions"]["gpsp"], "0.7-test")

    def test_update_requires_install_and_refuses_modified(self):
        self.assertEqual(self.run_cmd("update")[1]["error"], "msg.core_not_installed")
        self.run_cmd("install")
        so = os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so")
        open(so, "ab").write(b"user")
        with open(os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so"), "ab") as f:
            f.write(b"NEW")
        rc, r = self.run_cmd("update", "gpsp")
        self.assertEqual(r["error"], "msg.core_exists_foreign")
        self.assertTrue(open(so, "rb").read().endswith(b"user"))

    def test_uninstall_all_and_single(self):
        self.run_cmd("install")
        rc, r = self.run_cmd("uninstall", "gpsp")
        self.assertEqual(len(r["removed"]), 2)
        rc, r = self.run_cmd("uninstall")
        self.assertEqual(len(r["removed"]), 2)
        self.assertEqual(os.listdir(os.path.join(self.root, "opt/muos/share/core")), [])

    def test_journal_recovery_after_crash(self):
        d = os.path.join(self.root, "opt/muos/share/core")
        half = os.path.join(d, "gpsp_pixeltether_libretro.so")
        old = half + ".pt-old1"
        open(old, "wb").write(b"previous")
        open(half, "wb").write(b"half-written")
        os.makedirs(os.path.dirname(self.conf("txn.json")), exist_ok=True)
        json.dump({"undo": [{"op": "rename", "src": old, "dst": half}, {"op": "unlink", "path": half}],
                   "cleanup": []}, open(self.conf("txn.json"), "w"))
        self.assertEqual(self.run_cmd("info")[0], 0)              # info is read-only: journal untouched
        self.assertTrue(os.path.exists(self.conf("txn.json")))
        self.assertEqual(self.run_cmd("uninstall")[0], 0)         # a mutating command recovers first
        self.assertFalse(os.path.exists(self.conf("txn.json")))
        self.assertEqual(open(half, "rb").read(), b"previous")


class AbiTests(FwBase):
    def test_armhf_retroarch_gets_armhf_cores_whatever_uname_says(self):
        self.tmp.cleanup
        os.system("rm -rf '%s' '%s'" % (self.root, self.app))
        os.makedirs(self.root)
        os.makedirs(self.app)
        build.make("muos", self.root, "", ra_arch="armhf")
        build.make_package(self.app, "armhf", core_bytes=b"ARMHF-")
        build.make_package(self.app, "aarch64", core_bytes=b"A64-")
        with mock.patch("platform.machine", return_value="aarch64"):
            rc, r = self.run_cmd("install")
        self.assertEqual((rc, r["arch"]), (0, "armhf"), r)
        self.assertTrue(open(os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so"), "rb")
                        .read().startswith(b"ARMHF-"))
        self.assertEqual(self.manifest()["arch"], "armhf")

    def test_missing_arch_in_package(self):
        os.system("rm -rf '%s'" % os.path.join(self.app, "cores"))
        build.make_package(self.app, "armhf")
        rc, r = self.run_cmd("install")
        self.assertEqual(r["error"], "msg.abi_incompatible")

    def test_armel_refused(self):
        os.system("rm -rf '%s'" % self.root)
        os.makedirs(self.root)
        build.make("muos", self.root, "", ra_arch="armel")
        self.assertEqual(self.run_cmd("install")[1]["error"], "msg.abi_incompatible")

    def test_variant_folder_selected_by_glibc(self):
        v = os.path.join(self.t, "variants.json")
        json.dump({"default": "glibc2.28", "variants": [
            {"name": "glibc2.28", "min_glibc": "2.28"}, {"name": "glibc2.40", "min_glibc": "2.40"}]}, open(v, "w"))
        build.make_package(self.app, "aarch64", core_bytes=b"V240-", variant="glibc2.40")
        os.unlink(os.path.join(self.root, "lib/aarch64-linux-gnu/libc-2.28.so"))
        build.make_libc(self.root, "aarch64", "2.41")
        with mock.patch.dict(os.environ, {"PIXELTETHER_VARIANTS": v}):
            rc, r = self.run_cmd("install")
        self.assertEqual((rc, r["variant"]), (0, "glibc2.40"), r)
        self.assertTrue(open(os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so"), "rb")
                        .read().startswith(b"V240-"))

    def test_rocknix_gpsp_uses_armhf_retroarch32(self):
        os.system("rm -rf '%s' '%s'" % (self.root, self.app))
        os.makedirs(self.root)
        os.makedirs(self.app)
        build.make("rocknix", self.root, "", ra_arch="aarch64")
        build.make_elf(self.root, "/usr/bin/retroarch32", "armhf")
        build.make_libc(self.root, "armhf", "2.28")
        build.make_package(self.app, "aarch64", core_bytes=b"A64-")
        build.make_package(self.app, "armhf", core_bytes=b"ARMHF-")
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(r["per_core"]["gpsp"]["arch"], "armhf")
        self.assertEqual(r["per_core"]["gambatte"]["arch"], "aarch64")
        d = os.path.join(self.root, "storage/cores")     # /tmp/cores is not an overlay mount here -> persistent dir
        self.assertTrue(open(os.path.join(d, "gpsp_pixeltether_libretro.so"), "rb").read().startswith(b"ARMHF-"))
        self.assertTrue(open(os.path.join(d, "gambatte_pixeltether_libretro.so"), "rb").read().startswith(b"A64-"))


class ProbeTests(FwBase):
    def assert_clean(self):
        self.assertEqual(os.listdir(os.path.join(self.root, "opt/muos/share/core")), [])
        self.assertEqual(os.listdir(os.path.join(self.root, "opt/muos/share/info/core_info")), [])
        self.assertFalse(os.path.exists(self.conf("manifest.json")))
        self.assertFalse(os.path.exists(self.conf("txn.json")))

    def test_load_failure_rolls_back_and_never_claims_success(self):
        with open(os.path.join(self.app, "cores/aarch64/glibc2.28/gambatte_pixeltether_libretro.so"), "ab") as f:
            f.write(b"BADCORE")
        rc, r = self.run_cmd("install")
        self.assertEqual((rc, r["error"]), (1, "msg.core_load_failed"))
        self.assertNotIn("installed", r)
        self.assert_clean()

    def test_missing_probe_fails_closed(self):
        os.unlink(os.path.join(self.app, "bin/aarch64/pt_probe"))
        rc, r = self.run_cmd("install")
        self.assertEqual(r["error"], "msg.core_load_failed")
        self.assertIn("probe missing", r["detail"])
        self.assert_clean()

    def test_probe_timeout_and_garbage(self):
        import subprocess
        with mock.patch.object(cores, "_run_probe", side_effect=subprocess.TimeoutExpired("p", 20)):
            self.assertEqual(self.run_cmd("install")[1]["error"], "msg.core_load_failed")
        bad = mock.Mock(returncode=0, stdout="not json", stderr="")
        with mock.patch.object(cores, "_run_probe", return_value=bad):
            self.assertEqual(self.run_cmd("install")[1]["error"], "msg.core_load_failed")
        wrong = mock.Mock(returncode=0, stdout='{"ok":true,"api_version":2}', stderr="")
        with mock.patch.object(cores, "_run_probe", return_value=wrong):
            self.assertEqual(self.run_cmd("install")[1]["error"], "msg.core_load_failed")
        self.assert_clean()

    def test_bad_update_restores_previous_version(self):
        self.run_cmd("install")
        so = os.path.join(self.root, "opt/muos/share/core/gpsp_pixeltether_libretro.so")
        before = open(so, "rb").read()
        with open(os.path.join(self.app, "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so"), "ab") as f:
            f.write(b"BADCORE")
        rc, r = self.run_cmd("update")
        self.assertEqual(r["error"], "msg.core_load_failed")
        self.assertEqual(open(so, "rb").read(), before)

    def test_set_default_probes_first_and_changes_nothing_on_failure(self):
        self.run_cmd("install")
        open(os.path.join(self.root, "opt/muos/share/core/gambatte_pixeltether_libretro.so"), "ab").write(b"BADCORE")
        before = self.tree_snapshot()
        rc, r = self.run_cmd("set-default")
        self.assertEqual(r["error"], "msg.core_load_failed")
        self.assertEqual(self.tree_snapshot(), before)
        self.assertEqual(self.manifest()["defaults"], {})


class MuosDefaultFlow(FwBase):
    def ov(self, name):
        return os.path.join(self.root, "opt/muos/share/info/override", name + ".sh")

    def test_all_three_systems(self):
        self.run_cmd("install")
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)
        got = {d["canonical"]: d for d in r["defaults"]}
        self.assertEqual(set(got), {"gb", "gbc", "gba"})
        self.assertEqual((got["gb"]["default"], got["gbc"]["default"], got["gba"]["default"]),
                         ("gambatte", "gambatte", "gpsp"))
        for d in r["defaults"]:
            self.assertTrue(d["verified_config"])
            self.assertFalse(d["launch_verified"])
            self.assertIn("cannot be verified", d["launch_note"])
        self.assertIn("gpsp_pixeltether_libretro.so", open(self.ov("Nintendo Game Boy Advance")).read())
        self.assertIn("gambatte_pixeltether_libretro.so", open(self.ov(GB)).read())
        self.assertFalse(r["launch_verified"])
        self.assertEqual(len(self.manifest()["configs"]), 3)

    def test_restore_originals_byte_identical(self):
        self.run_cmd("install")
        self.write("/opt/muos/share/info/override/%s.sh" % GB, "#!/bin/sh\necho mine\n")
        before = self.tree_snapshot("/opt/muos/share/core", "/opt/muos/share/info/core_info")
        self.assertEqual(self.run_cmd("set-default")[0], 0)
        rc, r = self.run_cmd("restore")
        self.assertEqual((rc, sorted(r["restored"])), (0, sorted([GB, "Nintendo Game Boy Color",
                                                                  "Nintendo Game Boy Advance"])))
        self.assertEqual(self.tree_snapshot("/opt/muos/share/core", "/opt/muos/share/info/core_info"), before)
        self.assertEqual(self.manifest()["defaults"], {})

    def test_user_change_detected_by_hash(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        open(self.ov(GB), "a").write("# later user edit\n")
        rc, r = self.run_cmd("restore")
        self.assertEqual(r["error"], "msg.default_modified")
        self.assertIn("later user edit", open(self.ov(GB)).read())
        self.assertEqual(len(self.manifest()["defaults"]), 3)      # nothing half-restored
        self.assertTrue(os.path.exists(self.ov("Nintendo Game Boy Advance")))
        rc, r = self.run_cmd("restore", "--force")                  # explicit authorization
        self.assertEqual(rc, 0, r)

    def test_rollback_when_manifest_write_fails(self):
        self.run_cmd("install")
        real = cores._save_json

        def flaky(path, obj):
            if path.endswith("manifest.json"):
                raise OSError(5, "io")
            return real(path, obj)
        before = self.tree_snapshot()
        with mock.patch.object(cores, "_save_json", flaky):
            rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 1)
        self.assertEqual(self.tree_snapshot(), before)

    def test_no_rom_folder_reported_unresolved(self):
        os.system("rm -rf '%s'" % os.path.join(self.root, "mnt/mmc/ROMS/Nintendo Game Boy Color"))
        self.run_cmd("install")
        rc, r = self.run_cmd("set-default")
        self.assertEqual([u["system"] for u in r["unresolved"]], ["gbc"])
        self.assertEqual(len(r["defaults"]), 2)

    def test_second_set_default_refused(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.assertEqual(self.run_cmd("set-default")[1]["error"], "msg.default_already_set")

    def test_pickles_no_override_and_old_ones_retired(self):
        # field (muOS 2606): our override scripts copy lr-general.sh, so GBA ran RetroArch even with Pickles chosen
        self.run_cmd("install")
        self.assertEqual(self.run_cmd("set-default")[0], 0)
        self.write("/opt/muos/share/info/override/%s.sh" % "Mine", "#!/bin/sh\necho mine\n")
        open(self.ov(GB), "a").write("# user edit\n")                 # edited by the user: kept
        self.write("/opt/muos/script/launch/mu-general.sh", "#!/bin/sh\n/opt/muos/frontend/muxretro\n")
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        self.assertEqual(sorted(r["muos_overrides_retired"]), ["Nintendo Game Boy Advance", "Nintendo Game Boy Color"])
        self.assertIn("msg.muos_overrides_retired", r["warnings"])
        self.assertFalse(os.path.exists(self.ov("Nintendo Game Boy Advance")))
        self.assertTrue(os.path.exists(self.ov(GB)), "user-edited override kept")
        self.assertTrue(os.path.exists(self.ov("Mine")), "foreign override untouched")
        rc, r = self.run_cmd("set-default")
        self.assertEqual(r["error"], "msg.auto_default_unsupported")
        self.assertFalse(os.path.exists(self.ov("Nintendo Game Boy Advance")), "no new override with Pickles")
        rc, r = self.run_cmd("install")                                # nothing left to retire: no warning
        self.assertNotIn("msg.muos_overrides_retired", r.get("warnings", []))

    def test_per_game_cfg_shadows_but_is_not_touched(self):
        self.run_cmd("install")
        g = "/opt/muos/share/info/content/Nintendo Game Boy Advance/Game.cfg"
        self.write(g, "per-game choice\n")
        rc, r = self.run_cmd("set-default", "Nintendo Game Boy Advance", "gpsp", "--rom",
                             "/mnt/mmc/ROMS/Nintendo Game Boy Advance/Game.gba")
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["defaults"][0]["verified_config"])
        self.assertTrue(r["defaults"][0]["verification"]["shadowed_by"])
        self.assertEqual(self.read(g), b"per-game choice\n")


class EsDefaultFlow(FwBase):
    kind = "arkos"
    es = "/etc/emulationstation/es_systems.cfg"

    def test_command_rewrite_and_restore(self):
        self.run_cmd("install")
        pl = "/home/ark/.config/retroarch/playlists/Nintendo - Game Boy Advance.lpl"
        before = self.tree_snapshot("/home/ark/.config/retroarch/cores", "/conf")
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)
        txt = self.read(self.es).decode()
        self.assertIn("-L /home/ark/.config/retroarch/cores/gpsp_pixeltether_libretro.so %ROM%", txt)
        self.assertEqual(txt.count("gambatte_pixeltether_libretro.so"), 2)
        self.assertNotIn("mgba_libretro.so", txt)
        self.assertIn("gpsp_pixeltether", json.loads(self.read(pl))["default_core_path"])
        for d in r["defaults"]:
            self.assertTrue(d["verified_config"], d)
            self.assertTrue(d["verification"]["rom_extension_accepted"])
        self.assertEqual(self.run_cmd("restore")[0], 0)
        self.assertEqual(self.tree_snapshot("/home/ark/.config/retroarch/cores", "/conf"), before)

    def test_user_edit_elsewhere_in_es_file_survives_restore(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.write(self.es, self.read(self.es).decode().replace("<fullname>GB</fullname>", "<fullname>Mine</fullname>"))
        rc, r = self.run_cmd("restore")
        self.assertEqual(rc, 0, r)
        t = self.read(self.es).decode()
        self.assertIn("<fullname>Mine</fullname>", t)
        self.assertIn("mgba_libretro.so", t)
        self.assertNotIn("pixeltether", t)

    def test_user_changed_command_after_us_refuses(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.write(self.es, self.read(self.es).decode().replace("gpsp_pixeltether", "other"))
        self.assertEqual(self.run_cmd("restore", "gba")[1]["error"], "msg.default_modified")

    def test_unsupported_when_es_layout_unknown(self):
        self.run_cmd("install")
        self.write(self.es, "<systemList></systemList>")
        rc, r = self.run_cmd("set-default")
        self.assertEqual(r["error"], "msg.auto_default_unsupported")

    def test_unsupported_when_es_config_missing(self):
        self.run_cmd("install")
        os.unlink(os.path.join(self.root, self.es.lstrip("/")))
        self.assertEqual(self.run_cmd("set-default")[1]["error"], "msg.auto_default_unsupported")


class EsSettingsFlow(EsDefaultFlow):
    kind = "darkos"
    sets = "/home/ark/.emulationstation/es_settings.cfg"

    def test_command_rewrite_and_restore(self):
        self.run_cmd("install")
        before = self.tree_snapshot("/home/ark/.config/retroarch/cores", "/conf")
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)
        s = self.read(self.sets).decode()
        self.assertIn('<string name="gba.core" value="gpsp_pixeltether" />', s)
        self.assertIn('<string name="gb.core" value="gambatte_pixeltether" />', s)
        self.assertIn('<string name="gbc.emulator" value="retroarch" />', s)
        self.assertIn('<string name="ThemeSet" value="x" />', s)
        self.assertEqual(self.read(self.es).decode().count("<core>gpsp_pixeltether</core>"), 1)
        for d in r["defaults"]:
            self.assertTrue(d["verified_config"], d)
            self.assertEqual(d["verification"]["mode"], "es_settings")
        self.assertEqual(self.run_cmd("restore")[0], 0)
        self.assertEqual(self.tree_snapshot("/home/ark/.config/retroarch/cores", "/conf"), before)

    def test_per_game_gamelist_core_shadows(self):
        self.run_cmd("install")
        self.write("/roms/gba/gamelist.xml",
                   "<gameList><game><path>./Game.gba</path><core>mgba</core></game></gameList>")
        rc, r = self.run_cmd("set-default", "gba", "gpsp", "--rom", "/roms/gba/Game.gba")
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["defaults"][0]["verified_config"])
        self.assertTrue(r["defaults"][0]["verification"]["shadowed_by"])
        self.assertIn("mgba", self.read("/roms/gba/gamelist.xml").decode())

    def test_user_edit_elsewhere_in_es_file_survives_restore(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.write(self.es, self.read(self.es).decode().replace("<path>/roms/gb</path>", "<path>/x/gb</path>"))
        self.assertEqual(self.run_cmd("restore")[0], 0)
        self.assertIn("/x/gb", self.read(self.es).decode())
        # restore undoes the defaults; the core-list entries added at install stay until uninstall (es_systems_cfg)
        txt = self.read(self.es).decode()
        self.assertEqual((txt.count("<core>gpsp_pixeltether</core>"), txt.count("<core>gambatte_pixeltether</core>")),
                         (1, 2), txt)
        self.assertEqual(self.run_cmd("uninstall")[0], 0)
        self.assertIn("/x/gb", self.read(self.es).decode())
        self.assertNotIn("pixeltether", self.read(self.es).decode())

    def test_user_changed_command_after_us_refuses(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.write(self.sets, self.read(self.sets).decode().replace("gpsp_pixeltether", "mgba"))
        self.assertEqual(self.run_cmd("restore", "gba")[1]["error"], "msg.default_modified")


class KvDefaultFlow(FwBase):
    """<system>.emulator/.core flow. ROCKNIX stands in for the batocera family (Knulli cannot install: read-only)."""
    kind = "rocknix"
    cfgp = "/storage/.config/system/configs/system.cfg"

    def test_set_and_restore_byte_identical(self):
        self.run_cmd("install")
        before = self.read(self.cfgp)
        rc, r = self.run_cmd("set-default")
        self.assertEqual(rc, 0, r)
        t = self.read(self.cfgp).decode()
        self.assertIn("gba.core=gpsp_pixeltether\n", t)
        self.assertIn("gb.core=gambatte_pixeltether\n", t)
        self.assertIn("gbc.emulator=retroarch\n", t)
        self.assertEqual(t.count("gba.core="), 1)               # replaced in place, not duplicated
        self.assertIn("global.language=en", t)
        for d in r["defaults"]:
            self.assertTrue(d["verified_config"], d)
        self.assertEqual(self.run_cmd("restore")[0], 0)
        self.assertEqual(self.read(self.cfgp), before)

    def test_no_trailing_newline_roundtrip(self):
        self.write(self.cfgp, "a=1\ngba.core=mgba")
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.run_cmd("restore")
        self.assertEqual(self.read(self.cfgp), b"a=1\ngba.core=mgba")

    def test_later_user_edits_survive_restore(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.write(self.cfgp, self.read(self.cfgp).decode() + "nds.core=melonds\n")
        self.assertEqual(self.run_cmd("restore")[0], 0)
        t = self.read(self.cfgp).decode()
        self.assertIn("nds.core=melonds", t)
        self.assertIn("gba.core=mgba", t)
        self.assertNotIn("pixeltether", t)

    def test_user_changed_our_key_refuses(self):
        self.run_cmd("install")
        self.run_cmd("set-default")
        self.write(self.cfgp, self.read(self.cfgp).decode().replace("gba.core=gpsp_pixeltether", "gba.core=mine"))
        self.assertEqual(self.run_cmd("restore")[1]["error"], "msg.default_modified")
        self.assertIn("gba.core=mine", self.read(self.cfgp).decode())

    def test_per_game_override_respected(self):
        self.run_cmd("install")
        line = 'gba["Game.gba"].core=mgba\n'
        self.write(self.cfgp, self.read(self.cfgp).decode() + line)
        rc, r = self.run_cmd("set-default", "gba", "gpsp", "--rom", "/userdata/roms/gba/Game.gba")
        self.assertEqual(rc, 0, r)
        self.assertFalse(r["defaults"][0]["verified_config"])
        self.assertEqual(r["defaults"][0]["verification"]["shadowed_by"], [line.strip()])
        self.assertIn(line, self.read(self.cfgp).decode())

    def test_read_only_config_unsupported(self):
        self.run_cmd("install")
        before = self.tree_snapshot()
        entries = [(1, "/", "/dev/root")]
        from cores_testlib import mountinfo
        real_ro = cores._statvfs_ro
        cfgdir = os.path.realpath(os.path.join(self.root, "storage/.config/system"))

        def ro(path):
            return os.path.realpath(path).startswith(cfgdir) or real_ro(path)
        with mock.patch.object(cores, "_statvfs_ro", ro):
            rc, r = self.run_cmd("set-default")
        self.assertEqual(r["error"], "msg.auto_default_unsupported")
        self.assertEqual(self.tree_snapshot(), before)
        del entries, mountinfo


class KvFamilyTests(FwBase):
    def test_other_batocera_family_members(self):
        for kind in ("rocknix", "unofficialos", "amberelec"):
            with self.subTest(kind):
                self.setUp()
                os.system("rm -rf '%s' '%s'" % (self.root, self.app))
                os.makedirs(self.root)
                os.makedirs(self.app)
                build.make(kind, self.root, "", ra_arch="aarch64")
                build.make_package(self.app)
                if kind in ("rocknix", "unofficialos"):         # gpSP runs in retroarch32 there
                    build.make_elf(self.root, "/usr/bin/retroarch32", "armhf")
                    build.make_package(self.app, "armhf")
                self.assertEqual(self.run_cmd("install")[0], 0)
                rc, r = self.run_cmd("set-default")
                self.assertEqual(rc, 0, r)
                self.assertTrue(all(d["verified_config"] for d in r["defaults"]))
                cfg = ("/storage/.config/distribution/configs/distribution.conf" if kind == "amberelec"
                       else "/storage/.config/system/configs/system.cfg")
                self.assertIn("gba.core=gpsp_pixeltether", self.read(cfg).decode())
                self.assertIn("gba.emulator=retroarch", self.read(cfg).decode())
                self.assertEqual(self.run_cmd("restore")[0], 0)
                self.assertNotIn("pixeltether", self.read(cfg).decode())


class InfoTests(FwBase):
    def test_info_shape(self):
        rc, r = self.run_cmd("info")
        self.assertEqual(rc, 0)
        for k in ("firmware", "version", "arch", "variant", "retroarch", "cores_dir", "core_info_dir", "partition",
                  "package", "cores", "defaults", "default_support", "default_supported", "per_core", "warnings",
                  "unverified", "menu_pause_libretro"):
            self.assertIn(k, r)
        ra = r["retroarch"]
        self.assertEqual((ra["elf"]["bits"], ra["elf"]["machine"], ra["glibc"]), (64, "aarch64", "2.28"))
        self.assertEqual(ra["cfg"], "/opt/muos/share/info/config/retroarch.cfg")
        self.assertTrue(r["package"]["probe"])
        self.assertTrue(r["default_supported"])
        self.assertEqual(r["default_support"]["adapter"], "muos")
        self.assertEqual([c["name"] for c in r["cores"]], ["gambatte", "gpsp"])
        json.dumps(r)

    def test_list_alias_and_bad_args(self):
        self.assertEqual(self.run_cmd("list")[0], 0)
        self.assertEqual(self.run_cmd("frobnicate")[1]["error"], "msg.bad_args")
        self.assertEqual(self.run_cmd("set-default", "onlyone")[1]["error"], "msg.bad_args")
        self.assertEqual(self.run_cmd()[1]["error"], "msg.bad_args")

    def test_restore_default_alias(self):
        self.run_cmd("install")
        self.run_cmd("set-default", "Dir", "gpsp")
        self.assertEqual(self.run_cmd("restore-default", "Dir")[0], 0)


if __name__ == "__main__":
    unittest.main()
