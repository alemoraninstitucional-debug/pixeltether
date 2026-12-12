"""v0.10.12: downloadable Wi-Fi drivers, loaded in memory while in Wi-Fi (wifi_driver.py, broker.wifi_driver_swap)."""
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fakes import FakeEnv  # noqa: E402

import net_common as nc  # noqa: E402
import wifi_driver  # noqa: E402

PID = "darkos-rk3566-5.10.226-rtl8821cs"
MODS = ["rtw_core", "rtw_sdio", "rtw_8821c", "rtw_8821cs"]
VM = "5.10.226 SMP mod_unload aarch64"

TOOLS = {
    # insmod/rmmod/modprobe/modinfo act on a fake /sys/module and log their argv
    "insmod": 'n=$(basename "$1" .ko); [ -n "$FAKE_INSMOD_FAIL" ] && [ "$n" = "$FAKE_INSMOD_FAIL" ] && exit 1\n'
              'mkdir -p "$PT_SYS_ROOT/sys/module/$n"\n',
    "rmmod": '[ -d "$PT_SYS_ROOT/sys/module/$1" ] || exit 1\nrm -rf "$PT_SYS_ROOT/sys/module/$1"\n',
    "modprobe": 'mkdir -p "$PT_SYS_ROOT/sys/module/$1"; touch "$PT_SYS_ROOT/sys/module/$1/initstate"\n',
    "modinfo": 'echo "${FAKE_VERMAGIC:-5.10.226 SMP mod_unload aarch64}"\n',
}


def h(data):
    return hashlib.sha256(data).hexdigest()


class WifiDriverTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv()
        self.repo = tempfile.mkdtemp(prefix="ptrepo")       # the repository's drivers/<id>/ folder
        files = {m + ".ko": ("module " + m).encode() for m in MODS}
        files["rtw8821c_fw.firmware"] = b"firmware"
        os.makedirs(os.path.join(self.repo, PID))
        for n, data in files.items():
            with open(os.path.join(self.repo, PID, n), "wb") as f:
                f.write(data)
        cat = {"base_url": "file://" + self.repo, "packages": [{
            "id": PID, "name": "rtw88", "os": ["darkos"], "soc": ["rk3566"], "kernel": "5.10.226",
            "vermagic": VM, "bus": "sdio", "ids": ["024c:c821"], "replaces": ["8821cs"], "modules": MODS,
            "firmware": [["rtw8821c_fw.firmware", "rtw88/rtw8821c_fw.bin"]], "status": "tested",
            "files": {n: h(d) for n, d in files.items()}, "size": 100}]}
        self.catfile = os.path.join(self.fe.root, "cat.json")
        with open(self.catfile, "w") as f:
            json.dump(cat, f)
        for name, body in TOOLS.items():
            p = os.path.join(self.fe.bin, name)
            with open(p, "w") as f:
                f.write('#!/bin/sh\necho "%s $*" >> "$FAKE_CMDS"\n%sexit 0\n' % (name, body))
            os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        self.sysroot = self.fe.vars["PT_SYS_ROOT"]
        os.makedirs(os.path.join(self.sysroot, "sys/module/8821cs"))
        open(os.path.join(self.sysroot, "sys/module/8821cs/initstate"), "w").close()
        fw = os.path.join(self.sysroot, "sys/module/firmware_class/parameters")
        os.makedirs(fw)
        self.m80211 = os.path.join(self.sysroot, "sys/module/mac80211/parameters")
        os.makedirs(self.m80211)
        for k, v in (("beacon_loss_count", "7"), ("probe_wait_ms", "500"), ("max_probe_tries", "5"),
                     ("max_nullfunc_tries", "2")):
            with open(os.path.join(self.m80211, k), "w") as f:
                f.write(v + "\n")
        with open(os.path.join(fw, "path"), "w") as f:
            f.write("\n")
        self.sdio = os.path.join(self.sysroot, "sys/bus/sdio/devices/mmc1:0001:1")
        os.makedirs(self.sdio)
        self.set_chip("0xc821")
        os.makedirs(os.path.join(self.sysroot, "proc/device-tree"))
        with open(os.path.join(self.sysroot, "proc/device-tree/compatible"), "wb") as f:
            f.write(b"anbernic,rg353v\0rockchip,rk3566\0")
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0", "wireless"))
        self.fe.apply(PT_FAKE_UNAME_R="5.10.226", PT_FAKE_FIRMWARE="darkos", PT_WIFI_CATALOG=self.catfile,
                      PT_WIFI_FW_DIR=os.path.join(self.fe.root, "fw"))
        self.msgs = []

    def tearDown(self):
        self.fe.cleanup()
        shutil.rmtree(self.repo, ignore_errors=True)

    def set_chip(self, dev):
        for k, v in (("vendor", "0x024c"), ("device", dev)):
            with open(os.path.join(self.sdio, k), "w") as f:
                f.write(v + "\n")

    def mod(self, name):
        return os.path.isdir(os.path.join(self.sysroot, "sys/module", name))

    def cmds(self):
        with open(self.fe.cmds) as f:
            return [l.split()[0] + " " + os.path.basename(l.split()[1]) for l in f
                    if l.strip() and not l.startswith("modinfo")]   # modinfo: read-only checks

    def fwpath(self):
        return open(os.path.join(self.sysroot, "sys/module/firmware_class/parameters/path")).read().strip()

    def test_status_names_the_package_and_nothing_to_choose(self):
        st = wifi_driver.status()
        self.assertEqual((st["soc"], st["kernel"], st["firmware"]), ("rk3566", "5.10.226", "darkos"))
        self.assertEqual(st["available"]["id"], PID)
        self.assertFalse(st["available"]["downloaded"])
        self.assertEqual(wifi_driver.load(os.getpid(), self.msgs.append)["reason"], "not_downloaded")
        self.assertEqual(self.cmds(), [])

    def test_download_load_release(self):
        self.assertTrue(wifi_driver.download(self.msgs.append)["ok"])
        self.assertTrue(wifi_driver.status()["available"]["downloaded"])
        r = wifi_driver.load(os.getpid(), self.msgs.append)
        self.assertTrue(r["loaded"], r)
        self.assertFalse(self.mod("8821cs"))
        self.assertTrue(all(self.mod(m) for m in MODS))
        self.assertEqual(self.cmds()[:5], ["rmmod 8821cs", "insmod rtw_core.ko", "insmod rtw_sdio.ko",
                                           "insmod rtw_8821c.ko", "insmod rtw_8821cs.ko"])
        self.assertEqual(self.fwpath(), os.path.join(self.fe.root, "fw"))
        self.assertEqual(open(os.path.join(self.fe.root, "fw", "rtw88", "rtw8821c_fw.bin"), "rb").read(), b"firmware")
        self.assertEqual(wifi_driver.active(), PID)
        bl = lambda: open(os.path.join(self.m80211, "beacon_loss_count")).read().strip()
        self.assertEqual(bl(), "30")                        # patience with the phone's short beacon gaps
        self.assertTrue(wifi_driver.load(os.getpid())["already"])
        r = wifi_driver.release(self.msgs.append)
        self.assertTrue(r["restored"])
        self.assertTrue(self.mod("8821cs"))
        self.assertFalse(any(self.mod(m) for m in MODS))
        self.assertEqual(self.fwpath(), "")
        self.assertEqual(bl(), "7")                         # kernel defaults back
        self.assertIsNone(wifi_driver.marker())

    def test_bad_download_is_refused(self):
        with open(os.path.join(self.repo, PID, "rtw_core.ko"), "ab") as f:
            f.write(b"tampered")
        r = wifi_driver.download(self.msgs.append)
        self.assertFalse(r["ok"])
        self.assertFalse(os.path.exists(wifi_driver.store_dir(PID)))

    def test_tampered_store_never_loads(self):
        wifi_driver.download()
        with open(os.path.join(wifi_driver.store_dir(PID), "rtw_sdio.ko"), "ab") as f:
            f.write(b"x")
        self.assertEqual(wifi_driver.load(os.getpid())["reason"], "not_downloaded")
        self.assertEqual(self.cmds(), [])

    def test_failed_insmod_puts_the_original_back(self):
        wifi_driver.download()
        os.environ["FAKE_INSMOD_FAIL"] = "rtw_8821c"
        try:
            self.assertFalse(wifi_driver.load(os.getpid(), self.msgs.append)["loaded"])
        finally:
            del os.environ["FAKE_INSMOD_FAIL"]
        self.assertTrue(self.mod("8821cs"))
        self.assertFalse(any(self.mod(m) for m in MODS))
        self.assertIsNone(wifi_driver.marker())
        self.assertEqual(self.fwpath(), "")

    def test_link_keeps_it_then_the_link_end_restores(self):
        wifi_driver.download()
        wifi_driver.load(os.getpid())
        import linkd
        orig = linkd.daemon_alive
        linkd.daemon_alive = lambda: (True, 123)
        try:
            self.assertTrue(wifi_driver.release()["deferred"])
        finally:
            linkd.daemon_alive = orig
        self.assertEqual(wifi_driver.active(), PID)       # the game keeps the better driver
        wifi_driver.after_link()                          # link daemon end, nobody in Wi-Fi
        self.assertTrue(self.mod("8821cs"))
        self.assertIsNone(wifi_driver.marker())

    def test_link_end_while_in_wifi_keeps_it(self):
        wifi_driver.download()
        wifi_driver.load(os.getpid())
        wifi_driver.after_link()
        self.assertEqual(wifi_driver.active(), PID)

    def test_crash_recovery_at_start(self):
        wifi_driver.download()
        wifi_driver.load(99999999)                        # holder gone (crashed app)
        self.assertTrue(wifi_driver.recover(self.msgs.append))
        self.assertTrue(self.mod("8821cs"))

    def test_other_console_or_build_gets_nothing(self):
        self.set_chip("0xb723")
        self.assertEqual(wifi_driver.match()[1], "no_package")
        self.set_chip("0xc821")
        os.environ["PT_FAKE_UNAME_R"] = "4.4.189"
        self.assertEqual(wifi_driver.match()[1], "no_package")
        os.environ["PT_FAKE_UNAME_R"] = "5.10.226"
        os.environ["PT_FAKE_FIRMWARE"] = "rocknix"
        self.assertEqual(wifi_driver.match()[1], "no_package")
        os.environ["PT_FAKE_FIRMWARE"] = "darkos"
        os.environ["FAKE_VERMAGIC"] = "5.10.226 SMP preempt mod_unload aarch64"
        try:
            self.assertEqual(wifi_driver.match()[1], "kernel_build")
        finally:
            del os.environ["FAKE_VERMAGIC"]

    def test_switched_off_and_remove(self):
        wifi_driver.download()
        conf = self.fe.vars["PIXELTETHER_CONF_DIR"]
        with open(os.path.join(conf, "settings.json"), "w") as f:
            json.dump({"wifi_driver": "original"}, f)
        self.assertEqual(wifi_driver.load(os.getpid())["reason"], "original")
        self.assertEqual(self.cmds(), [])
        self.assertTrue(wifi_driver.remove()["ok"])
        self.assertFalse(os.path.exists(wifi_driver.store_dir(PID)))

    def test_newer_catalog_from_the_repository_adds_drivers_after_a_release(self):
        with open(self.catfile) as f:
            cat = json.load(f)
        self.set_chip("0xd723")                                # a chip the shipped catalog does not know
        self.assertIsNone(wifi_driver.match()[0])
        newer = dict(cat)
        p2 = dict(cat["packages"][0], id="darkos-rk3566-5.10.226-rtl8723ds", ids=["024c:d723"])
        newer["packages"] = cat["packages"] + [p2]
        newer["base_url"] = "https://elsewhere.invalid"         # ignored: files only from the shipped base_url
        with open(os.path.join(self.repo, "catalog.json"), "w") as f:
            json.dump(newer, f)
        self.assertTrue(wifi_driver.refresh_catalog(self.msgs.append))
        self.assertEqual(wifi_driver.match()[0]["id"], p2["id"])
        self.assertEqual(wifi_driver.catalog()["base_url"], "file://" + self.repo)
        with open(os.path.join(self.repo, "catalog.json"), "w") as f:
            f.write("not json")
        self.assertFalse(wifi_driver.refresh_catalog())        # a broken download keeps the previous one
        self.assertEqual(wifi_driver.match()[0]["id"], p2["id"])
        wifi_driver.remove()                                   # removing drivers keeps the catalog
        self.assertEqual(wifi_driver.match()[0]["id"], p2["id"])

    def gated(self, **kw):
        with open(self.catfile) as f:
            cat = json.load(f)
        pk = cat["packages"][0]
        pk.update({"kernel": "5.10.226~needs-app-0.0.1", "kernel_release": "5.10.226", "needs_app": "0.0.1"}, **kw)
        with open(self.catfile, "w") as f:
            json.dump(cat, f)
        wifi_driver._KSYMS.clear()

    def ksyms(self, *names):
        with open(os.path.join(self.sysroot, "proc/kallsyms"), "w") as f:
            for n in names:
                f.write("0000000000000000 T %s\n" % n)
        wifi_driver._KSYMS.clear()

    def test_gates_of_newer_entries(self):
        # same release, different builds (RK3326 4.4.189 rg351 / odroidgoA): told apart by DT and kernel symbols
        self.ksyms("nl80211_testmode_do", "cfg80211_scan_done")
        self.gated(dt_any=["rk3566"], kallsyms_present=["nl80211_testmode_do"])
        self.assertEqual(wifi_driver.match()[0]["id"], PID)
        self.gated(dt_any=["odroidgo2"])
        self.assertIsNone(wifi_driver.match()[0])
        self.gated(kallsyms_absent=["nl80211_testmode_do"])
        self.assertIsNone(wifi_driver.match()[0])
        self.gated(needs_app="99.0.0")
        self.assertIsNone(wifi_driver.match()[0])
        os.unlink(os.path.join(self.sysroot, "proc/kallsyms"))   # unreadable symbols: never guess
        self.gated(kallsyms_absent=["x"])
        self.assertIsNone(wifi_driver.match()[0])

    def test_old_apps_never_match_gated_entries(self):
        self.gated()
        with open(self.catfile) as f:
            pk = json.load(f)["packages"][0]
        self.assertNotEqual(pk["kernel"], "5.10.226")          # what a 0.10.12 app compares with uname -r

    def test_catalog_shipped_matches_the_repository_folder(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".."))
        drivers = os.path.join(root, "drivers")
        with open(wifi_driver.CATALOG_FILE) as f:
            cat = json.load(f)
        self.assertTrue(cat["base_url"].startswith("https://"))
        if not os.path.isdir(drivers):
            self.skipTest("repository drivers/ folder not in this tree")
        import broker
        for p in cat["packages"]:
            for name, want in p["files"].items():
                self.assertEqual(broker.file_sha256(os.path.join(drivers, p["id"], name)), want, name)


if __name__ == "__main__":
    unittest.main()
