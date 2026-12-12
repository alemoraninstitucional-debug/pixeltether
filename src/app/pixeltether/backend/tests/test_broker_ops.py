"""Network Broker: closed operation list, parameter validation, privilege selection (fakes only)."""
import glob
import os
import re
import stat
import sys
import tempfile
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import net_common as nc  # noqa: E402
from fakes import FakeEnv  # noqa: E402

LINK = """Connected to 02:00:00:00:00:02 (on wlan0)
\tSSID: x
\tfreq: 5180
\tsignal: -47 dBm
\trx bitrate: 433.3 MBit/s VHT-MCS 9 80MHz VHT-NSS 2
\ttx bitrate: 390.0 MBit/s VHT-MCS 8 80MHz VHT-NSS 2
"""


class ValidatorTests(unittest.TestCase):
    def test_iface_names(self):
        for ok in ("wlan0", "p2p-wlan0-0", "usb0", "enx0a1b2c3d4e5f"[:15]):
            self.assertEqual(broker.v_iface(ok), ok)
        for bad in ("", "a b", "wlan0;reboot", "../x", "..", "x" * 16, "wl$an", "wlan0\n", None, 5):
            with self.assertRaises(broker.BrokerError):
                broker.v_iface(bad)

    def test_ipv4_only_inside_contract_subnets(self):
        self.assertEqual(broker.v_ipv4("192.168.77.2"), "192.168.77.2")
        self.assertEqual(broker.v_ipv4("192.168.78.1"), "192.168.78.1")
        for bad in ("192.168.1.5", "8.8.8.8", "192.168.77.0", "192.168.77.255", "192.168.77.256",
                    "192.168.77.1 ", "0x7f000001", "192.168.77", "::1", "192.168.77.1/24"):
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.v_ipv4(bad)
        self.assertEqual(broker.v_cidr("192.168.77.1/24"), "192.168.77.1/24")
        for bad in ("192.168.77.1/16", "192.168.77.1/32", "192.168.77.1", "10.0.0.1/24"):
            with self.assertRaises(broker.BrokerError):
                broker.v_cidr(bad)

    def test_frequency_allow_list(self):
        for f in (2412, 5180, 5745, 5825):
            self.assertEqual(broker.v_freq(f), f)
        for bad in (5260, 5500, 5955, 0, "5180", True, 2484):     # DFS, 6 GHz, junk
            with self.assertRaises(broker.BrokerError, msg=str(bad)):
                broker.v_freq(bad)

    def test_wpa_command_whitelist(self):
        ok = ["PING", "P2P_FIND 12", "P2P_CONNECT 02:00:00:00:00:02 pbc go_intent=10 freq=5180",
              "P2P_CONNECT 02:00:00:00:00:02 pbc auth go_intent=5", "P2P_GROUP_REMOVE p2p-wlan0-0",
              "SET device_name PixelTether-0a0b0c", 'SET_NETWORK 3 ssid "PixelTether-ab12"',
              'SET_NETWORK 3 bgscan ""', "GET_NETWORK 3 bgscan", "P2P_PEER NEXT-02:00:00:00:00:02"]
        for c in ok:
            self.assertEqual(broker.check_wpa_command(c), c)
        for c in ("DISCONNECT", "DISABLE_NETWORK 3"):          # AP on the station interface (hotspot fallback)
            self.assertEqual(broker.check_wpa_command(c), c)
        # the user's own networks (Settings & status > Wi-Fi, v0.8.3): saved the firmware's way
        for c in ("SAVE_CONFIG", "SET_NETWORK 0 key_mgmt NONE", "SET_NETWORK 0 key_mgmt SAE", 'SET_NETWORK 0 psk "a;b c d e f"',
                  "SET_NETWORK 2 ssid 436166c3a9", 'SET_NETWORK 2 ssid "Casa Perez"', "SET_NETWORK 2 scan_ssid 1"):
            self.assertEqual(broker.check_wpa_command(c), c)
        bad = ["DISABLE_NETWORK x", "DISCONNECT now", "TERMINATE", "SAVE_CONFIG now", "SET country US", "SET device_name a\nTERMINATE",
               "P2P_CONNECT 02:00:00:00:00:02 pbc go_intent=10 freq=5260", "P2P_CONNECT x pbc go_intent=10",
               'SET_NETWORK 0 psk "short"', 'SET_NETWORK 0 psk "abcdefgh\nTERMINATE"', "P2P_FIND 99999",
               "SET_NETWORK 0 key_mgmt WPA-EAP", 'SET_NETWORK 0 ssid "a"b"', "SET_NETWORK 0 ssid 4G",
               "P2P_GROUP_REMOVE ../etc", "SET wps_cred_processing 2", "GET_NETWORK 0 psk"]
        for c in bad:
            with self.assertRaises(broker.BrokerError, msg=c):
                broker.check_wpa_command(c)

    def test_closed_operation_list(self):
        self.assertEqual(set(broker.OPS), {
            "list_interfaces", "query_capabilities", "wifi_on", "scan", "survey", "link_info", "p2p_find",
            "p2p_group_remove", "p2p_pair", "set_ip", "del_ip", "link_set", "routes", "route_get",
            "apply_optimizations", "restore_optimizations", "stats", "restore", "disconnect",
            "usb_prepare_configfs", "iface_add_ap", "iface_del", "start_hostapd", "start_ap_supplicant",
            "netmgr_set_managed", "nm_device_set_managed", "nm_restart", "wifi_repair", "muos_network_start", "get_power_save",
            # Wi-Fi Direct access-point fallback
            "nm_wifi_devices", "nm_wifi_device", "nm_active_wifi", "nm_ap_up", "nm_wifi_join", "nm_conn", "nm_list_ssids", "nm_list_rooms", "nm_our_profiles",
            "cm_wifi_present", "cm_enable_wifi", "cm_services", "cm_scan", "cm_tether", "cm_connect",
            "cm_disconnect", "cm_provision", "cm_unprovision", "iwd_devices", "iwd_ap_start", "iwd_ap_stop",
            "iwd_join", "iwd_connected", "iwd_disconnect", "iwd_forget", "iwd_reconnect", "iwd_scan",
            "iface_set_managed", "iw_scan_ssids", "iw_scan_rooms",
            "cm_powered", "rfkill_wifi_state", "rfkill_wifi_blocked", "rfkill_wifi", "nm_radio_state",
            "nm_radio", "nm_dev_disconnect", "cm_disable_wifi", "cm_tethering", "iw_aps", "iw_supports_ap",
            "iw_ap_concurrency", "reg_country", "band5_allowed", "band5_room", "iw_wiphys", "iw_dev_phys",   # read-only
            "reg_set", "nearby_countries", "scan_countries",
            # the user's own Wi-Fi (Settings & status > Wi-Fi, v0.8.3)
            "uw_nm_scan", "uw_nm_saved", "uw_nm_connect", "uw_nm_forget", "uw_cm_scan", "uw_cm_provision",
            "uw_cm_forget", "uw_iwd_scan", "uw_iwd_connect", "uw_iwd_forget", "uw_link", "uw_iw_dump", "uw_dhcp",
            "usb_role_read", "usb_role_write", "proc_signal", "usb_udc_write",
            "mulink_modprobe", "mulink_mount_ffs", "mulink_umount_ffs", "usb_devnode",
            "usb_modprobe", "configfs_mount", "configfs_umount", "configfs_mounted",
            "file_sha256", "module_vermagic", "wifi_driver_swap", "room_country"})
        with self.assertRaises(broker.BrokerError):
            broker.call("run_shell", "rm -rf /")
        with self.assertRaises(broker.BrokerError):
            broker.call("_plain_run", ["id"])

    def test_no_subprocess_or_raw_run_outside_broker(self):
        for p in glob.glob(os.path.join(BACKEND, "net_*.py")) + [os.path.join(BACKEND, "linkd.py"),
                                                              os.path.join(BACKEND, "diag.py")]:
            src = open(p, encoding="utf-8").read()
            self.assertNotRegex(src, r"^\s*import subprocess", p)
            self.assertNotRegex(src, r"\bnc\.run(_ok)?\(", p)
            self.assertNotIn("os.system", src, p)
            self.assertNotIn("shell=True", src, p)


class OpTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()

    def tearDown(self):
        self.fe.cleanup()

    def test_set_ip_rejects_foreign_address_without_running_anything(self):
        for cidr in ("8.8.8.8/24", "192.168.1.9/24", "192.168.77.1/8"):
            with self.assertRaises(broker.BrokerError):
                broker.set_ip("wlan0", cidr)
        self.assertEqual(self.fe.log_text(), "")
        broker.set_ip("usb0", "192.168.78.2/24")
        self.assertEqual(self.fe.ip_entries(), ["usb0 192.168.78.2/24"])
        broker.del_ip("usb0", "192.168.78.2/24")
        self.assertEqual(self.fe.ip_entries(), [])

    def test_iface_del_only_for_our_interfaces(self):
        with self.assertRaises(broker.BrokerError):
            broker.iface_del("wlan0")
        broker.iface_del("ptap0")
        self.assertIn("iw dev ptap0 del", self.fe.log_text())

    def test_wifi_repair_and_nm_managed_validate_iface_without_running(self):
        for bad in ("", "wlan0;reboot", "../x", "a b", "x" * 16, "wlan0\n"):
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.nm_device_set_managed(bad, True)
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.wifi_repair(bad)
        self.assertEqual(self.fe.log_text(), "")

    def test_ap_paths_must_be_in_state_dir(self):
        with self.assertRaises(broker.BrokerError):
            broker.start_hostapd("/etc/passwd", os.path.join(self.fe.state, "x.pid"))
        with self.assertRaises(broker.BrokerError):
            broker.start_hostapd(os.path.join(self.fe.state, "..", "evil.conf"), os.path.join(self.fe.state, "x.pid"))

    def test_configfs_path_is_fixed_in_production(self):
        with mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "0"}):
            with self.assertRaises(broker.BrokerError):
                broker.usb_prepare_configfs("/tmp/evil")

    def test_link_info_and_stats(self):
        self.assertEqual(broker.link_info("wlan0"), {"signal_dbm": None, "freq_mhz": None, "width_mhz": None})
        self.fe.set_link(LINK)
        self.assertEqual(broker.link_info("wlan0"), {"signal_dbm": -47, "freq_mhz": 5180, "width_mhz": 80})
        self.assertEqual(broker.link_info("bad name"), {"signal_dbm": None, "freq_mhz": None, "width_mhz": None})
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0", "statistics"))
        with open(os.path.join(self.fe.sysfs, "wlan0", "statistics", "rx_bytes"), "w") as f:
            f.write("1234\n")
        s = broker.stats("wlan0")
        self.assertEqual((s["rx_bytes"], s["tx_bytes"], s["signal_dbm"]), (1234, None, -47))

    def test_apply_optimizations_verifies_by_reading_back(self):
        self.fe.set_power_save("on")
        r = broker.apply_optimizations("wlan0", {"power_save": "off"})
        self.assertEqual(r["applied"], [{"name": "power_save", "prev": "on", "value": "off", "changed": True}])
        self.assertEqual(self.fe.power_save(), "off")
        self.assertEqual(broker.restore_optimizations("wlan0", {"power_save": "on"}), [])
        self.assertEqual(self.fe.power_save(), "on")

    def test_apply_optimizations_failed_and_unsupported(self):
        self.fe.set_power_save("on")
        with mock.patch.dict(os.environ, {"FAKE_PS_STUCK": "1"}):      # driver ignores the write
            r = broker.apply_optimizations("wlan0", {"power_save": "off"})
        self.assertEqual((r["applied"], r["failed"]), ([], ["power_save"]))
        os.unlink(self.fe.vars["FAKE_PS"])                              # driver cannot even report it
        r = broker.apply_optimizations("wlan0", {"power_save": "off"})
        self.assertEqual((r["applied"], r["unsupported"]), ([], ["power_save"]))

    def test_apply_optimizations_closed_setting_list(self):
        for bad in ({"encryption": "off"}, {"country": "ZZ"}, {"power_save": "maybe"}, {"channel": 11}):
            with self.assertRaises(broker.BrokerError):
                broker.apply_optimizations("wlan0", bad)

    def test_list_interfaces_and_routes(self):
        d = broker.list_interfaces()
        self.assertIn({"name": "wlan0", "type": "managed"}, d["wifi"])
        with self.assertRaises(broker.BrokerError):
            broker.route_get("8.8.8.8")


class PrivilegeTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        os.environ.pop("PT_NO_SUDO", None)
        broker.reset_cache()
        sudo = os.path.join(self.fe.bin, "mysudo")      # a fake wrapper named like PortMaster's ESUDO
        with open(sudo, "w") as f:       # `sudo -n id -u` answers 0 like a real passwordless sudo
            f.write("#!/bin/bash\n[ \"$1\" = -n ] && shift\nwhile [[ \"$1\" == --preserve-env* ]]; do shift; done\n"
                    "[ \"$1\" = id ] && { echo 0; exit 0; }\nexec \"$@\"\n")
        os.chmod(sudo, 0o755)
        os.symlink(sudo, os.path.join(self.fe.bin, "sudo"))
        real_which, fake = broker.which, os.path.join(self.fe.bin, "sudo")

        def which(name):                  # the machine's own sudo must never leak into these tests
            if name == "sudo":
                return fake if os.path.exists(fake) else None
            return real_which(name)

        p = mock.patch("broker.which", which)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        broker.reset_cache()
        self.fe.cleanup()

    def mode(self, euid, esudo=None):
        broker.reset_cache()
        env = {"PT_ESUDO": esudo} if esudo is not None else {}
        with mock.patch("broker.os.geteuid", return_value=euid), mock.patch.dict(os.environ, env):
            if esudo is None:
                os.environ.pop("PT_ESUDO", None)
            return broker.auth_mode()[0]

    def test_root_is_direct(self):
        self.assertEqual(self.mode(0, "sudo"), "root")

    def test_esudo_used_when_not_root(self):
        self.assertEqual(self.mode(1000, "sudo --preserve-env=PT_STATE_DIR"), "esudo")

    def sudo_path(self):
        return os.path.join(self.fe.bin, "sudo")

    def test_empty_esudo_falls_back_to_plain_sudo_n(self):
        # field report RG353V/dArkOS: PT_ESUDO not exported but the user has passwordless sudo
        for esudo in ("", None, "bash -c id"):
            broker.reset_cache()
            with mock.patch("broker.os.geteuid", return_value=1000):
                with mock.patch.dict(os.environ, {} if esudo is None else {"PT_ESUDO": esudo}):
                    if esudo is None:
                        os.environ.pop("PT_ESUDO", None)
                    mode, prefix = broker.auth_mode()
            self.assertEqual(mode, "sudo-n", esudo)
            self.assertEqual(prefix, [self.sudo_path(), "-n"])
            self.assertTrue(os.path.isabs(prefix[0]))
        self.assertTrue(broker.can_elevate())

    def test_sudo_n_fallback_requires_a_sudo_that_really_works(self):
        # a stub sudo (ROCKNIX/AmberELEC style) exits 0 but is not root: stay "none"
        with open(self.sudo_path() + ".real", "w") as f:
            f.write("#!/bin/bash\nexit 0\n")
        os.chmod(self.sudo_path() + ".real", 0o755)
        os.unlink(self.sudo_path())
        os.rename(self.sudo_path() + ".real", self.sudo_path())
        self.assertEqual(self.mode(1000, ""), "none")
        with open(self.sudo_path(), "w") as f:                      # password required: exits 1
            f.write("#!/bin/bash\necho 'sudo: a password is required'; exit 1\n")
        self.assertEqual(self.mode(1000, ""), "none")
        os.unlink(self.sudo_path())                                # no sudo at all
        self.assertEqual(self.mode(1000, ""), "none")
        self.assertEqual(self.mode(1000), "none")

    def test_sudo_n_mode_elevates_the_backend(self):
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(os.environ, {"PT_ESUDO": ""}), \
                mock.patch("broker.check_backend_integrity", return_value=[]):
            broker.reset_cache()
            argv = broker.elevate_argv(os.path.join(BACKEND, "ptctl.py"), ["status"])
        self.assertEqual(argv[:2], [self.sudo_path(), "-n"])
        self.assertIn("-I", argv)

    def test_esudo_parsing_is_strict(self):
        self.assertEqual(broker.parse_esudo("sudo"), ["sudo", "-n"])
        self.assertEqual(broker.parse_esudo("sudo -E"), ["sudo", "-n", "-E"])
        self.assertEqual(broker.parse_esudo("sudo --preserve-env=A,B")[:2], ["sudo", "-n"])
        for bad in ("", "  ", "bash -c id", "sudo -u root", "sudo; id", "sudo $(id)", "/tmp/x/sudo", "env sudo",
                    "sudo --preserve-env=A;B", "pkexec"):
            self.assertIsNone(broker.parse_esudo(bad), bad)
        self.assertEqual(broker.parse_esudo("/usr/bin/sudo -n")[0], "/usr/bin/sudo")

    def test_invalid_esudo_is_never_used(self):
        os.unlink(self.sudo_path())          # without a real sudo an invalid wrapper gives nothing
        self.assertEqual(self.mode(1000, "bash -c id"), "none")

    def test_elevate_argv_pins_script_and_scrubs_environment(self):
        script = os.path.join(BACKEND, "ptctl.py")
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(
                os.environ, {"PT_ESUDO": "sudo", "LD_PRELOAD": "/tmp/evil.so", "PT_ALLOW_TEST": "0",
                             "PIXELTETHER_STATUS": "/tmp/s.json"}), \
                mock.patch("broker.check_backend_integrity", return_value=[]):
            broker.reset_cache()
            argv = broker.elevate_argv(script, ["status", "--json"])
        self.assertEqual(os.path.basename(argv[0]), "sudo")
        self.assertIn("-I", argv)
        self.assertIn(os.path.realpath(script), argv)
        self.assertEqual(argv[-2:], ["status", "--json"])
        self.assertIn("PIXELTETHER_STATUS=/tmp/s.json", argv)
        self.assertFalse([a for a in argv if "LD_PRELOAD" in a])
        self.assertIn("env", argv)
        self.assertEqual(argv[argv.index("env") + 1], "-i")

    def test_elevate_refuses_foreign_script_and_writable_files(self):
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(os.environ, {"PT_ESUDO": "sudo"}):
            broker.reset_cache()
            with self.assertRaises(broker.BrokerError) as cm:
                broker.elevate_argv("/tmp/evil/ptctl.py", ["status"])
            self.assertEqual(cm.exception.key, "msg.no_root")
            with mock.patch("broker.check_backend_integrity", return_value=["group/world-writable: x.py"]):
                with self.assertRaises(broker.BrokerError) as cm:
                    broker.elevate_argv(os.path.join(BACKEND, "ptctl.py"), ["status"])
            self.assertIn("refusing to elevate", cm.exception.detail)

    def test_elevate_allow_list(self):
        cores = os.path.join(BACKEND, "cores.py")
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(
                os.environ, {"PT_ESUDO": "sudo", "PT_ALLOW_TEST": "0"}),                 mock.patch("broker.check_backend_integrity", return_value=[]):
            broker.reset_cache()
            ok = broker.elevate_argv(cores, ["_priv", "replace", "0123456789ab"])
            self.assertEqual(ok[-3:], ["_priv", "replace", "0123456789ab"])
            broker.elevate_argv(cores, ["_priv", "restore", "0123456789ab", "--force"])
            broker.elevate_argv(cores, ["_probe"])
            self.assertEqual(broker.elevate_argv(cores, ["_priv", "ovl", "up"])[-3:], ["_priv", "ovl", "up"])
            self.assertEqual(broker.elevate_argv(cores, ["_priv", "ovl", "down"])[-3:], ["_priv", "ovl", "down"])
            for bad in (["_priv", "ovl"], ["_priv", "ovl", "up", "x"], ["_priv", "ovl", "down", "--force"],
                        ["_priv", "ovl", "UP"], ["_priv", "ovl", "sideways"], ["ovl", "up"],
                        ["_priv", "ovl", "up", "--root", "/"], ["install"], ["_priv", "replace", "/etc/passwd"], ["_priv", "rm", "0123456789ab"],
                        ["_priv", "replace", "0123456789ab", "--root", "/"], []):
                with self.assertRaises(broker.BrokerError) as cm:
                    broker.elevate_argv(cores, bad)
                self.assertEqual(cm.exception.key, "msg.no_root")
            with self.assertRaises(broker.BrokerError):
                broker.elevate_argv(os.path.join(BACKEND, "diag.py"), ["x"])
        with mock.patch("broker.os.geteuid", return_value=0):
            broker.reset_cache()
            with self.assertRaises(broker.BrokerError):
                broker.elevate_argv(cores, ["install"])
            broker.reset_cache()

    def test_no_privilege_means_no_root_error(self):
        os.unlink(self.sudo_path())
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(os.environ, {"PT_ESUDO": ""}):
            broker.reset_cache()
            with self.assertRaises(broker.BrokerError) as cm:
                broker.elevate_argv(os.path.join(BACKEND, "ptctl.py"), ["status"])
        self.assertEqual(cm.exception.key, "msg.no_root")

    def test_integrity_check_flags_writable_files_and_dirs(self):
        d = tempfile.mkdtemp(prefix="ptint")
        try:
            app = os.path.join(d, "app")
            be = os.path.join(app, "backend")
            os.makedirs(be)
            f = os.path.join(be, "ptctl.py")
            open(f, "w").close()
            for p in (app, be):
                os.chmod(p, 0o755)
            os.chmod(f, 0o644)
            self.assertEqual(broker.check_backend_integrity(be), [])
            os.chmod(f, 0o664)
            self.assertTrue(any("group/world-writable" in x and "ptctl.py" in x for x in broker.check_backend_integrity(be)))
            os.chmod(f, 0o644)
            os.chmod(be, 0o757)
            self.assertTrue(broker.check_backend_integrity(be))
            os.chmod(be, 0o755)
            os.chmod(app, 0o777)
            self.assertTrue(broker.check_backend_integrity(be))
        finally:
            import shutil
            os.chmod(app, 0o755)
            shutil.rmtree(d, ignore_errors=True)

    def test_exec_uses_prefix_for_privileged_ops_only(self):
        broker.reset_cache()
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch.dict(os.environ, {"PT_ESUDO": "sudo"}):
            broker.reset_cache()
            broker.set_ip("usb0", "192.168.78.2/24")      # privileged: through the (fake) sudo wrapper
            broker.iface_ipv4s("usb0")                      # read-only: direct
        self.assertEqual(self.fe.ip_entries(), ["usb0 192.168.78.2/24"])


MOUNTINFO = """\
22 1 8:2 / / rw,relatime shared:1 - ext4 /dev/root rw
40 22 179:3 / {mp} rw,relatime shared:9 - {fs} /dev/mmcblk0p3 rw,uid=0,gid=0,fmask=0000
41 40 8:7 / {mp}/real rw,relatime shared:10 - ext4 /dev/sda7 rw
"""
PROC_MOUNTS = """\
/dev/root / ext4 rw,relatime 0 0
/dev/mmcblk0p3 {mp} {fs} rw,relatime 0 0
"""


class FsIntegrityTests(unittest.TestCase):
    """Field report RG353V/dArkOS: the ports folder sits on exFAT/vfat where every file is 0777, so
    the writable-bit check made elevation impossible (msg.no_root)."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        os.environ.pop("PT_NO_SUDO", None)
        broker.reset_cache()
        self.d = os.path.realpath(tempfile.mkdtemp(prefix="ptfs"))
        self.app = os.path.join(self.d, "app")
        self.be = os.path.join(self.app, "backend")
        os.makedirs(self.be)
        self.script = os.path.join(self.be, "ptctl.py")
        open(self.script, "w").close()
        for p in (self.app, self.be, self.script):
            os.chmod(p, 0o777)                  # what exFAT/vfat reports for everything
        broker.INTEGRITY_NOTES[:] = []

    def tearDown(self):
        import shutil
        broker.reset_cache()
        shutil.rmtree(self.d, ignore_errors=True)
        self.fe.cleanup()

    def mountinfo(self, fs, fmt="mountinfo", mp=None):
        p = os.path.join(self.d, "mi")
        tpl = MOUNTINFO if fmt == "mountinfo" else PROC_MOUNTS
        with open(p, "w") as f:
            f.write(tpl.format(mp=(mp or self.d).replace(" ", "\\040"), fs=fs))
        return mock.patch.dict(os.environ, {"PT_MOUNTINFO": p})

    def test_unix_filesystem_keeps_the_check(self):
        with self.mountinfo("ext4"):
            bad = broker.check_backend_integrity(self.be)
        self.assertTrue(any("ptctl.py" in b for b in bad), bad)
        self.assertEqual(broker.INTEGRITY_NOTES, [])

    def test_permissionless_filesystems_skip_the_check_and_log_it(self):
        for fs in ("vfat", "exfat", "msdos", "ntfs", "ntfs3", "fuseblk"):
            broker.INTEGRITY_NOTES[:] = []
            with self.mountinfo(fs):
                self.assertEqual(broker.fs_type_of(self.be), fs)
                self.assertEqual(broker.check_backend_integrity(self.be), [], fs)
            self.assertTrue(broker.INTEGRITY_NOTES and fs in broker.INTEGRITY_NOTES[0], fs)
        self.assertIn("integrity check skipped", open(os.path.join(self.fe.state, "broker.log")).read())

    def test_proc_mounts_format_and_escaped_mountpoints(self):
        with self.mountinfo("exfat", fmt="mounts"):
            self.assertEqual(broker.check_backend_integrity(self.be), [])
        with self.mountinfo("vfat", mp=self.d + " x"):         # mount point with a space: no match
            self.assertEqual(broker.fs_type_of(self.be), "ext4")

    def test_longest_mount_point_wins(self):
        os.makedirs(os.path.join(self.d, "real"))
        with self.mountinfo("exfat"):
            self.assertEqual(broker.fs_type_of(os.path.join(self.d, "real")), "ext4")
            self.assertEqual(broker.fs_type_of(os.path.join(self.d, "app")), "exfat")

    def test_mountinfo_hook_ignored_outside_test_mode(self):
        with self.mountinfo("exfat"), mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "0"}):
            self.assertNotEqual(broker.fs_type_of(self.be), "exfat")

    def test_elevation_works_on_exfat_but_not_on_a_real_unix_fs(self):
        sudo = os.path.join(self.fe.bin, "sudo")
        with open(sudo, "w") as f:
            f.write("#!/bin/bash\n[ \"$1\" = -n ] && shift\n[ \"$1\" = id ] && { echo 0; exit 0; }\nexec \"$@\"\n")
        os.chmod(sudo, 0o755)
        with mock.patch("broker.os.geteuid", return_value=1000), mock.patch("broker.HERE", self.be), \
                mock.patch.dict(os.environ, {"PT_ESUDO": "sudo"}):
            broker.reset_cache()
            with self.mountinfo("exfat"):
                argv = broker.elevate_argv(self.script, ["status"])
            self.assertIn(os.path.realpath(self.script), argv)
            with self.mountinfo("ext4"):
                with self.assertRaises(broker.BrokerError) as cm:
                    broker.elevate_argv(self.script, ["status"])
            self.assertIn("refusing to elevate", cm.exception.detail)

    def test_ownership_check_also_skipped_on_exfat(self):
        os.chmod(self.script, 0o644)
        for p in (self.app, self.be):
            os.chmod(p, 0o755)
        with mock.patch("broker.os.geteuid", return_value=4242), self.mountinfo("exfat"):
            self.assertEqual(broker.check_backend_integrity(self.be), [])
        if os.geteuid() == 0:                                   # on ext4 a foreign owner is refused
            with mock.patch("broker.os.geteuid", return_value=4242), self.mountinfo("ext4"):
                os.chown(self.script, 1234, 1234)
                self.assertTrue(any("foreign owner" in b for b in broker.check_backend_integrity(self.be)))


class AccessPointValidatorTests(unittest.TestCase):
    def test_ssid_must_carry_the_prefix_and_safe_characters(self):
        self.assertEqual(broker.v_ssid("PixelTether-rg353v-ab12"), "PixelTether-rg353v-ab12")
        for bad in ("HomeWifi", "PixelTether-", "PixelTether-a b", "PixelTether-a;id", "PixelTether-" + "x" * 21,
                    "pixeltether-x", "PixelTether-x\n", "", None, 5, "-PixelTether-x"):
            with self.assertRaises(broker.BrokerError, msg=repr(bad)):
                broker.v_ssid(bad)
        self.assertEqual(len(broker.v_ssid("PixelTether-" + "x" * 20)), 32)

    def test_psk_uuid_and_service_validators(self):
        self.assertEqual(broker.v_psk("0123456789abcdef"), "0123456789abcdef")
        for bad in ("short", "a b c d e f g h", "x" * 64, 'quote"quote', None):
            with self.assertRaises(broker.BrokerError):
                broker.v_psk(bad)
        broker.v_uuid("2f9a1c3e-4b5d-4e6f-8a7b-9c0d1e2f3a4b")
        for bad in ("../x", "2f9a1c3e", "--help", "2f9a1c3e-4b5d-4e6f-8a7b-9c0d1e2f3a4b;id"):
            with self.assertRaises(broker.BrokerError):
                broker.v_uuid(bad)
        broker.v_cm_service("wifi_dc85de828967_506978656c54657468_managed_psk")
        broker.v_cm_service("wifi_dc85de828967_hidden_managed_psk")
        for bad in ("ethernet_dc85de828967_cable", "wifi_x_y_managed_psk", "wifi_dc85de828967_aa_managed_psk;id"):
            with self.assertRaises(broker.BrokerError):
                broker.v_cm_service(bad)

    def test_operations_refuse_foreign_ssids_without_running_anything(self):
        fe = FakeEnv().apply()
        try:
            for fn, args in ((broker.nm_ap_up, ("wlan0", "HomeWifi", "0123456789abcdef")),
                             (broker.nm_conn, ("delete", "HomeWifi")),
                             (broker.cm_tether, (True, "HomeWifi", "0123456789abcdef")),
                             (broker.iwd_forget, ("HomeWifi",)),
                             (broker.iwd_join, ("wlan0", "HomeWifi", "0123456789abcdef")),
                             (broker.cm_connect, ("wifi_not_a_service",)),
                             (broker.nm_conn, ("modify", "PixelTether-x"))):
                with self.assertRaises(broker.BrokerError):
                    fn(*args)
            self.assertEqual(fe.log_text(), "")
        finally:
            fe.cleanup()


if __name__ == "__main__":
    unittest.main()
