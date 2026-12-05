"""Field report v0.8 (Knulli, Miyoo Flip): stale sessions, harder gadget detection, usb probe, fast paths.
Simulation only: fake sysfs / proc / configfs trees, fake modprobe/mount in the fake bin directory."""
import gzip
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import net_usb  # noqa: E402
import ptlog  # noqa: E402
import usbprobe  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402
from test_ptctl_cli import CliBase, call  # noqa: E402


class TreeMixin:
    """A private sys / proc tree next to the fake env."""

    def trees(self):
        self.sys = os.path.join(self.fe.root, "sys")
        self.proc = os.path.join(self.fe.root, "proc")
        os.makedirs(self.sys)
        os.makedirs(self.proc)
        self.fe.apply(PT_SYS_ROOT=self.sys, PT_PROC_DIR=self.proc, PT_USB_UDC_WAIT="0.5", PT_USB_ROLE_SETTLE="0")

    def setenv(self, **kw):
        # (FakeEnv.apply would reset the tree overrides; a mock.patch.dict stopped after FakeEnv.cleanup
        # put the fake environment back for the next test modules: the old values go to FakeEnv instead)
        for k, v in kw.items():
            self.fe._old.setdefault(k, os.environ.get(k))
            os.environ[k] = v

    def put(self, rel, text="", root=None):
        p = os.path.join(root or self.sys, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def role_file(self, value="host"):
        return self.put("class/usb_role/fcc00000.usb-role-switch/role", value + "\n")

    def config_gz(self, text):
        with gzip.open(os.path.join(self.proc, "config.gz"), "wt") as f:
            f.write(text)

    def cmds(self):
        with open(self.fe.cmds) as f:
            return [ln.strip() for ln in f if ln.strip()]

    def ctx(self):
        j = nc.Journal()
        return nc.Ctx(j), j


class GadgetPrep(TreeMixin, unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.trees()
        p = mock.patch("net_usb.libcomposite_available", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        self.fe.cleanup()

    def role_creates_udc(self):
        """A role write that, like dwc3 on the RK3566, makes the UDC appear in device mode."""
        real = broker.usb_role_write

        def write(path, value):
            rc, out = real(path, value)
            if value == "device":
                self.fe.fake_udc()
            return rc, out
        return mock.patch("broker.usb_role_write", side_effect=write)

    def test_device_role_is_set_first_when_no_udc_is_listed(self):
        role = self.role_file("host")
        ctx, j = self.ctx()
        self.assertEqual(net_usb.udcs(), [])
        with self.role_creates_udc():
            self.assertIsNone(net_usb.ensure_gadget_support(ctx))
        self.assertTrue(net_usb.gadget_capable())
        self.assertEqual(open(role).read().strip(), "device")
        self.assertEqual([o["op"] for o in j.ops], ["usb_role"])
        self.assertEqual(j.ops[0]["prev"], "host")
        j.undo_all()                                        # restore puts the original role back
        self.assertEqual(open(role).read().strip(), "host")

    def test_no_udc_even_in_device_role_gives_the_precise_detail_and_restores_the_role(self):
        role = self.role_file("host")
        ctx, j = self.ctx()
        self.assertEqual(net_usb.ensure_gadget_support(ctx), "no UDC after device role")
        self.assertEqual(open(role).read().strip(), "host")
        self.assertEqual(j.ops, [])

    def test_no_udc_and_no_role_switch(self):
        ctx, j = self.ctx()
        self.assertEqual(net_usb.ensure_gadget_support(ctx), "no UDC after device role")
        self.assertEqual(net_usb.gadget_unavailable_detail(), "no UDC after device role")

    def test_rockchip_otg_mode_and_dwc_debugfs_are_tried_too(self):
        om = self.put("devices/platform/ff2c0000.syscon/ff2c0000.syscon:usb2-phy@100/otg_mode", "otg\n")
        mode = self.put("kernel/debug/usb/fcc00000.usb/mode", "host\n")
        ctx, j = self.ctx()
        real = broker.usb_role_write

        def write(path, value):
            rc, out = real(path, value)
            if path == mode and value == "device":
                self.fe.fake_udc()
            return rc, out
        with mock.patch("broker.usb_role_write", side_effect=write):
            self.assertIsNone(net_usb.ensure_gadget_support(ctx))
        self.assertEqual(open(om).read().strip(), "otg")           # the first switch got nothing: put back
        self.assertEqual(open(mode).read().strip(), "device")
        self.assertEqual([o["path"] for o in j.ops], [mode])

    def test_configfs_is_mounted_when_missing_journaled_and_unmounted_on_restore(self):
        cf = os.path.join(self.fe.root, "cfs")
        os.makedirs(cf)
        self.setenv(PT_CONFIGFS=cf)
        self.fe.fake_udc()
        real = broker._exec

        def fake_exec(argv, timeout=8, root=True, input=None):
            if argv[:4] == ["mount", "-t", "configfs", "none"]:
                os.makedirs(os.path.join(argv[4], "usb_gadget"))        # the kernel shows usb_gadget
                return 0, ""
            if argv[0] == "umount":
                os.rmdir(os.path.join(argv[1], "usb_gadget"))
                return 0, ""
            return real(argv, timeout, root, input)
        ctx, j = self.ctx()
        with mock.patch("broker._exec", side_effect=fake_exec):
            self.assertIsNone(net_usb.ensure_gadget_support(ctx))
            self.assertEqual([o["op"] for o in j.ops], ["configfs_mount"])
            self.assertTrue(net_usb.gadget_capable())
            j.undo_all()
        self.assertFalse(os.path.isdir(os.path.join(cf, "usb_gadget")))

    def test_configfs_already_mounted_is_not_ours_to_unmount(self):
        self.fe.fake_udc()                       # FakeEnv configfs holds usb_gadget: mounted
        self.setenv(PT_CONFIGFS=os.path.join(self.fe.root, "configfs"))
        ctx, j = self.ctx()
        with mock.patch("net_usb.gadget_capable", side_effect=[False, True]):
            self.assertIsNone(net_usb.ensure_gadget_support(ctx))
        self.assertEqual(j.ops, [])
        self.assertFalse([c for c in self.cmds() if c.startswith("mount")])

    def test_modules_are_loaded_from_the_closed_list_and_failures_are_ignored(self):
        self.fe.fake_udc()
        mods = os.path.join(self.fe.root, "mods")
        os.makedirs(os.path.join(mods, "9.9.9", "kernel/drivers/usb/gadget"))       # modules exist: modprobe runs
        self.setenv(PT_LIB_MODULES=mods, PT_KERNEL_RELEASE="9.9.9")
        ctx, j = self.ctx()
        with mock.patch("net_usb.gadget_capable", side_effect=[False, True]):
            self.assertIsNone(net_usb.ensure_gadget_support(ctx))
        self.assertEqual([c for c in self.cmds() if c.startswith("modprobe")],
                         ["modprobe -q " + m for m in
                          ("libcomposite", "usb_f_ecm", "usb_f_ncm", "usb_f_rndis", "usb_f_fs")])
        with mock.patch("broker._exec", return_value=(1, "modprobe: FATAL")), \
                mock.patch("net_usb.gadget_capable", side_effect=[False, True]):
            self.assertIsNone(net_usb.ensure_gadget_support(self.ctx()[0]))      # failures do not matter
        with self.assertRaises(broker.BrokerError):
            broker.usb_modprobe("rndis_host; reboot")
        with self.assertRaises(broker.BrokerError):
            broker.usb_modprobe("tun")

    def test_details(self):
        shutil_cf = os.path.join(self.fe.root, "cfs")
        os.makedirs(shutil_cf)
        self.setenv(PT_CONFIGFS=shutil_cf)
        self.fe.fake_udc()
        # configfs present but not mounted and the mount does not work: no configfs
        self.assertEqual(net_usb.gadget_missing_detail(), "no configfs")
        # mounted (something in it) but no usb_gadget and no libcomposite
        self.put("other", "x", root=shutil_cf)
        self.assertEqual(net_usb.gadget_missing_detail(), "no libcomposite")
        # a kernel that says no USB_CONFIGFS wins over everything
        self.config_gz("CONFIG_USB_GADGET=y\n# CONFIG_USB_CONFIGFS is not set\n")
        self.assertEqual(net_usb.gadget_missing_detail(), "kernel lacks USB_CONFIGFS")
        self.assertEqual(net_usb.gadget_unavailable_detail(), "kernel lacks USB_CONFIGFS")
        self.config_gz("CONFIG_USB_GADGET=y\nCONFIG_USB_CONFIGFS=m\n")
        self.assertNotEqual(net_usb.gadget_missing_detail(), "kernel lacks USB_CONFIGFS")
        os.unlink(os.path.join(self.proc, "config.gz"))                # unreadable config: no claim about it
        self.assertNotEqual(net_usb.gadget_missing_detail(), "kernel lacks USB_CONFIGFS")

    def test_setup_receive_reports_the_detail(self):
        self.fe.fake_udc()
        self.setenv(PT_CONFIGFS=os.path.join(self.fe.root, "nowhere"))
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as e:
            net_usb.setup(ctx, "receive")
        self.assertEqual((e.exception.key, e.exception.detail), ("msg.usb_unsupported", "no configfs"))
        self.assertEqual(j.ops, [])

    def test_setup_receive_with_the_udc_brought_up_by_the_device_role(self):
        self.role_file("host")
        ctx, j = self.ctx()
        with self.role_creates_udc(), mock.patch.dict(os.environ, {"PT_USB_TIMEOUT": "0.3"}):
            with self.assertRaises(nc.PTError) as e:                  # waits for a cable, none comes
                net_usb.setup(ctx, "receive")
        self.assertEqual(e.exception.key, "msg.peer_not_found")
        self.assertIn("usb_role", [o["op"] for o in j.ops])


class PtctlUsbStart(TreeMixin, CliBase):
    def setUp(self):
        super().setUp()
        self.trees()
        p = mock.patch("net_usb.libcomposite_available", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def test_receive_without_any_way_to_a_gadget_says_exactly_what_is_missing(self):
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual((code, d["error"], d["detail"]), (1, "msg.usb_unsupported", "no UDC after device role"))

    def test_kernel_without_usb_configfs(self):
        self.fe.fake_udc()
        self.setenv(PT_CONFIGFS=os.path.join(self.fe.root, "nowhere"))
        self.config_gz("CONFIG_USB_GADGET=y\n# CONFIG_USB_CONFIGFS is not set\n")
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual((code, d["error"], d["detail"]), (1, "msg.usb_unsupported", "kernel lacks USB_CONFIGFS"))

    def test_daemon_side_failure_reaches_the_caller_with_its_detail(self):
        self.fe.fake_udc()
        self.setenv(PT_CONFIGFS=os.path.join(self.fe.root, "nowhere"))
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual((code, d["error"], d["detail"]), (1, "msg.usb_unsupported", "no configfs"))
        self.assertEqual(nc.read_status()["state"], "error")

    def test_every_failed_usb_start_writes_the_probe_to_the_log(self):
        self.fe.fake_udc()
        self.setenv(PT_CONFIGFS=os.path.join(self.fe.root, "nowhere"))
        self.put("class/usb_role/x/role", "host\n")
        self.put("class/regulator/regulator.1/name", "otg_switch\n")
        self.put("class/regulator/regulator.1/state", "disabled\n")
        self.config_gz("CONFIG_USB_GADGET=y\n# CONFIG_USB_CONFIGFS is not set\nCONFIG_TUN=m\nCONFIG_FOO=y\n")
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual(code, 1)
        log = open(ptlog.log_path()).read()
        for want in ("usb probe (usb start failed: msg.usb_unsupported", "usb probe udc:", "usb probe configfs:",
                     "usb probe usb_role:", "usb probe dwc3:", "usb probe kernel_config:", "CONFIG_TUN=m",
                     "usb probe modules:", "usb probe regulators:", "otg_switch", "usb probe power_supply:",
                     "usb probe extcon:"):
            self.assertIn(want, log)
        self.assertNotIn("CONFIG_FOO", log)

    def test_usb_probe_command_is_read_only_and_complete(self):
        self.fe.fake_udc("fcc00000.usb", state="not attached")
        self.put("class/usb_role/fcc00000.usb-role-switch/role", "host\n")
        self.put("bus/platform/devices/fcc00000.usb/x", "")
        os.makedirs(os.path.join(self.sys, "bus/platform/devices/fcc00000.dwc3"))
        self.put("device-tree/usb@fcc00000/dr_mode", "otg\0", root=self.proc)
        self.put("class/power_supply/usb/type", "USB\n")
        self.put("class/power_supply/usb/online", "0\n")
        self.put("class/extcon/extcon0/name", "fusb302\n")
        self.put("class/extcon/extcon0/state", "USB=0\nUSB-HOST=1\n")
        self.put("modules", "usb_f_ncm 20480 0 - Live 0x0\nsnd 1 0 - Live 0x0\nlibcomposite 70000 3 usb_f_ncm, Live 0x0\n",
                 root=self.proc)
        self.config_gz("CONFIG_USB_GADGET=y\nCONFIG_USB_ROLE_SWITCH=y\nCONFIG_USB_DWC3=y\nCONFIG_NET=y\n")
        before = sorted(os.listdir(self.sys))
        d, code = call("usb", "probe")
        self.assertEqual(code, 0)
        p = d["probe"]
        self.assertEqual(p["udc"], [{"name": "fcc00000.usb", "state": "not attached"}])
        self.assertEqual(p["usb_role"], {"fcc00000.usb-role-switch": "host"})
        self.assertEqual(p["dwc3"]["platform"], ["fcc00000.dwc3"])
        self.assertEqual(p["dwc3"]["dt_dr_mode"], [{"node": "usb@fcc00000", "dr_mode": "otg"}])
        self.assertEqual(p["kernel_config"], ["CONFIG_USB_GADGET=y", "CONFIG_USB_ROLE_SWITCH=y", "CONFIG_USB_DWC3=y"])
        self.assertEqual([m.split()[0] for m in p["modules"]], ["usb_f_ncm", "libcomposite"])
        self.assertEqual(p["power_supply"], [{"name": "usb", "type": "USB", "online": "0"}])
        self.assertEqual(p["extcon"], [{"name": "fusb302", "state": "USB=0;USB-HOST=1"}])
        self.assertIn("configfs", p)
        self.assertIn("regulators", p)
        self.assertEqual(sorted(os.listdir(self.sys)), before)           # nothing written
        d, code = call("diag", "probe")
        self.assertEqual((code, "usb_probe" in d), (0, True))

    def test_unreadable_kernel_config_is_reported_as_such(self):
        self.assertEqual(usbprobe.probe()["kernel_config"], "unreadable")


class StaleSession(TreeMixin, CliBase):
    def waiting_usb_session(self):
        self.fe.fake_udc()
        d, code = call("usb", "start", "--role", "device")
        self.assertEqual((code, d["state"]), (0, "waiting_usb"), d)
        return d["pid"]

    def test_waiting_usb_is_stopped_and_a_wifi_scan_runs(self):
        pid = self.waiting_usb_session()
        with mock.patch("net_wfd.wifi_direct_mode", return_value="p2p"), \
                mock.patch("net_wfd.scan", return_value=["aa:bb:cc:dd:ee:ff"]):
            d, code = call("wifi-direct", "scan")
        self.assertEqual((code, d["peers"]), (0, ["aa:bb:cc:dd:ee:ff"]))
        self.assertFalse(linkd.daemon_alive()[0])
        self.assertEqual(nc.read_status()["state"], "idle")
        self.assertEqual(nc.Journal().ops, [])                         # journal undone, gadget iface down

    def test_usb_host_start_replaces_a_waiting_session(self):
        pid = self.waiting_usb_session()
        d, code = call("usb", "start", "--role", "host")
        self.assertEqual(code, 0, d)
        self.assertNotEqual(d["pid"], pid)
        self.assertTrue(linkd.daemon_alive()[0])

    def test_other_start_commands_stop_it_too(self):
        self.waiting_usb_session()
        with mock.patch("ptctl.subprocess.run") as run, mock.patch("net_hotspot.softap_possible", return_value=True):
            d, code = call("hotspot", "start")
        self.assertFalse(linkd.daemon_alive()[0])           # stopped before the (mocked) new daemon launch
        self.assertEqual(run.call_count, 1)

    def test_error_state_session_is_stopped_before_a_new_start(self):
        self.waiting_usb_session()
        st = nc.Status(nc.read_status())
        st.set(state="error", message="msg.peer_not_found")
        st.flush(force=True)
        with mock.patch("net_wfd.wifi_direct_mode", return_value="p2p"), mock.patch("net_wfd.scan", return_value=[]):
            d, code = call("wifi-direct", "scan")
        self.assertEqual(code, 0)
        self.assertFalse(linkd.daemon_alive()[0])

    def test_connected_session_still_refuses(self):
        self.echo()
        d, code = call("_test-loopback", "--local", "127.0.0.1", "--peer", "127.0.0.2")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "connected", 15))
        pid = linkd.daemon_alive()[1]
        for argv in (("wifi-direct", "scan"), ("wifi-direct", "listen"), ("usb", "start", "--role", "host"),
                     ("lan", "start")):
            with mock.patch("net_wfd.wifi_direct_mode", return_value="p2p"):
                d, code = call(*argv)
            self.assertEqual((code, d["error"]), (1, "msg.already_active"), argv)
        self.assertEqual(linkd.daemon_alive(), (True, pid))              # untouched

    def test_status_brief_stale_flag(self):
        d, _ = call("status", "--brief")
        self.assertEqual((d["state"], d["stale"]), ("idle", False))
        self.assertNotIn("capabilities", d)
        self.waiting_usb_session()
        os.unlink(nc.spath("app_seen")) if os.path.exists(nc.spath("app_seen")) else None
        d, _ = call("status", "--brief")                               # nobody looked for 10 minutes: stale
        self.assertEqual((d["state"], d["stale"]), ("waiting_usb", True))
        d, _ = call("status", "--brief")                               # the app has seen it now
        self.assertFalse(d["stale"])
        old = os.stat(nc.spath("app_seen")).st_mtime - 700
        os.utime(nc.spath("app_seen"), (old, old))
        d, _ = call("status")
        self.assertTrue(d["stale"])

    def test_status_cleans_a_dead_daemons_leftovers_at_app_start(self):
        self.waiting_usb_session()
        pid = linkd.daemon_alive()[1]
        os.kill(pid, 9)
        self.assertTrue(wait_for(lambda: not linkd.daemon_alive()[0], 5))
        d, _ = call("status", "--brief")
        self.assertEqual((d["state"], d["stale"], d.get("cleaned_stale")), ("idle", False, True))
        self.assertEqual(nc.Journal().ops, [])


class FastPaths(TreeMixin, CliBase):
    def test_caps_are_cached_for_a_minute_and_dropped_by_start_and_disconnect(self):
        real = nc.detect_caps
        with mock.patch("net_common.detect_caps", side_effect=real) as dc:
            call("caps")
            call("caps")
            call("status")
            self.assertEqual(dc.call_count, 1)
            call("caps", "--refresh")
            self.assertEqual(dc.call_count, 2)
            call("disconnect")
            call("caps")
            self.assertEqual(dc.call_count, 3)
            call("_test-loopback")                               # a start drops the cache as well
            self.assertFalse(os.path.exists(nc.spath("caps.json")))

    def run_script(self, *argv):
        code = ("import runpy, sys\nsys.argv = ['ptctl.py'] + %r\ntry:\n"
                "    runpy.run_path(%r, run_name='__main__')\nexcept SystemExit as e:\n    rc = e.code\n"
                "print('MODS', sorted(m for m in ('linkd', 'diag', 'cores', 'net_wfd', 'net_p2p', 'net_mulink', 'protection')"
                " if m in sys.modules))\nsys.exit(0)\n") % (list(argv), os.path.join(BACKEND, "ptctl.py"))
        return subprocess.run([sys.executable, "-c", code], env=self.sub_env, capture_output=True, text=True, timeout=30)

    def test_usb_power_fast_path_imports_nothing_heavy_and_logs_nothing(self):
        self.trees()
        self.put("class/usb_role/x/role", "device\n")
        self.sub_env = self.fe.env(PT_SYS_ROOT=self.sys, PT_PROC_DIR=self.proc)
        r = self.run_script("usb", "power", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        first = r.stdout.splitlines()[0]
        d = json.loads(first)
        self.assertEqual(d["role"], "device")
        self.assertEqual(set(d), {"vbus_out", "power_in", "out_source", "in_source", "in_otg_specific", "role"})
        self.assertIn("MODS []", r.stdout)
        self.assertEqual(d, call("usb", "power")[0] | {})            # same answer as the normal path
        self.assertTrue(os.path.exists(nc.spath("rolepaths.json")))   # discovered role paths remembered
        r = self.run_script("usb", "power")                          # second call uses the remembered paths
        self.assertEqual(json.loads(r.stdout.splitlines()[0])["role"], "device")


if __name__ == "__main__":
    unittest.main()
