"""RG353V / dArkOS / NetworkManager Wi-Fi restore, journaling, repair & diagnostics tests (fakes only)."""
import os
import sys
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import net_wfd  # noqa: E402
import ptctl  # noqa: E402
import sysreport as sr  # noqa: E402
import wifi_state  # noqa: E402
from fakes import FakeEnv  # noqa: E402

HOME_UUID = "11111111-2222-4333-8444-555555555555"


class WifiRepairAndRestoreTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"), exist_ok=True)
        self.fe.install_tool("nmcli")
        self.fe.install_tool("systemctl")
        self.fe.write_state("nm", "active", HOME_UUID + ":802-11-wireless:wlan0\n")

    def _ctx(self):
        j = nc.Journal()
        st = nc.Status()
        return nc.Ctx(j, st, lambda: False, lambda m: None, None), j

    def _wedge_rg353v(self):
        """Simulate the RG353V / dArkOS field failure: rfkill soft-blocked, NM radio disabled, wlan0 unmanaged."""
        open(self.fe.vars["FAKE_RFKILL"], "w").close()
        self.fe.write_state("nm", "radio_off", "")
        self.fe.write_state("nm", "unmanaged_wlan0", "")
        try:
            os.unlink(os.path.join(self.fe.nm, "active"))
        except OSError:
            pass

    def test_stack_and_state_detect_nm_even_when_unavailable_or_unmanaged(self):
        self._wedge_rg353v()
        self.assertIsNone(broker.nm_wifi_device())
        self.assertEqual(broker.nm_wifi_devices(), [{"device": "wlan0", "state": "unmanaged"}])
        self.assertEqual(wifi_state.stack(), "nmcli")
        st = wifi_state.read_state()
        self.assertEqual(st["stack"], "nmcli")
        self.assertIs(st["radio"], False)
        self.assertIs(st["rfkill_soft"], True)
        self.assertIs(st["rfkill_hard"], False)
        self.assertIs(st["nm_radio"], False)
        self.assertIs(st["nm_managed"], False)
        self.assertTrue(wifi_state.needs_repair(st))

    def test_original_state_journaled_and_restored_on_room_stop_and_crash(self):
        d, rc = ptctl.cmd_wifi(["baseline"])
        self.assertEqual(rc, 0)
        self.assertIs(d["baseline"]["state"]["radio"], True)

        prep = nc.Journal(nc.spath(nc.WIFI_PREP))
        net_wfd.prepare_wifi(prep)
        ctx, j = self._ctx()
        with mock.patch.dict(os.environ, {"PT_WFD_BACKENDS": "nmcli-ap"}):
            link = net_wfd.setup_listen(ctx)
        self.assertEqual(link["extra"]["mode"], "nmcli-ap")
        self.assertEqual(j.ops[0]["orig"]["rfkill_blocked"], False)
        self.assertEqual(j.ops[0]["orig"]["nm_radio"], True)
        self.assertEqual(j.ops[0]["orig"]["nm_managed"], True)

        # Simulate driver/NM glitching into the RG353V wedged state before room stop / crash restore
        self._wedge_rg353v()
        undone, errors = broker.restore()
        self.assertEqual(errors, [])
        self.assertFalse(os.path.exists(self.fe.vars["FAKE_RFKILL"]))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "radio_off")))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "unmanaged_wlan0")))
        self.assertEqual(self.fe.read_state("nm", "active").strip().split(":")[0], HOME_UUID)
        log = self.fe.log_text()
        self.assertIn("rfkill unblock wifi", log)
        self.assertIn("nmcli radio wifi on", log)
        self.assertIn("nmcli device set wlan0 managed yes", log)
        self.assertIn("ip link set dev wlan0 up", log)

    def test_baseline_crash_recovery_does_not_overwrite_baseline_with_wedged_state(self):
        ptctl.cmd_wifi(["baseline"])
        ctx, j = self._ctx()
        net_wfd.setup_listen(ctx)
        self._wedge_rg353v()

        # Direct snapshot while crashed journal exists keeps original baseline
        b = wifi_state.snapshot()
        self.assertIs(b["state"]["radio"], True)

        # App restart (`ptctl wifi baseline`) restores leftover crash journal before snapshotting
        d, rc = ptctl.cmd_wifi(["baseline"])
        self.assertEqual(rc, 0)
        self.assertIs(d["baseline"]["state"]["radio"], True)
        self.assertFalse(os.path.exists(self.fe.vars["FAKE_RFKILL"]))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "radio_off")))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "unmanaged_wlan0")))

    def test_netmgr_pause_journals_before_change_and_restores_all(self):
        j = nc.Journal()
        self.assertTrue(nc.netmgr_pause(j, "wlan0"))
        self.assertEqual(len(j.ops), 1)
        self.assertEqual(j.ops[0]["op"], "netmgr")
        self.assertEqual(j.ops[0]["orig"]["nm_managed"], True)
        self.assertEqual(j.ops[0]["orig"]["nm_radio"], True)
        self.assertTrue(os.path.exists(os.path.join(self.fe.nm, "unmanaged_wlan0")))

        # Simulate rfkill + NM radio also turning off while unmanaged
        open(self.fe.vars["FAKE_RFKILL"], "w").close()
        self.fe.write_state("nm", "radio_off", "")
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertFalse(os.path.exists(self.fe.vars["FAKE_RFKILL"]))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "radio_off")))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "unmanaged_wlan0")))
        self.assertIn("nmcli device set wlan0 managed yes", self.fe.log_text())
        self.assertIn("ip link set dev wlan0 up", self.fe.log_text())

    def test_never_leaves_wifi_off_unless_user_turned_it_off_in_wifi_section(self):
        # Wedged OFF at launch without user turning it off in Settings > Wi-Fi
        self._wedge_rg353v()
        ptctl.cmd_wifi(["baseline"])
        st, rc = ptctl.cmd_wifi(["state"])
        self.assertEqual(rc, 0)
        self.assertTrue(st["needs_repair"])
        self.assertFalse(st["user_radio_off"])

        # Opening Wi-Fi turns radio on; leaving Wi-Fi must NOT re-block or turn NM radio off
        prep = nc.Journal(nc.spath(nc.WIFI_PREP))
        net_wfd.prepare_wifi(prep)
        d, rc = ptctl.cmd_wifi_direct(["restore"])
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.fe.vars["FAKE_RFKILL"]))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "radio_off")))

        # Now user explicitly turns Wi-Fi OFF in Settings & status > Wi-Fi
        with mock.patch.dict(os.environ, {"FAKE_NM_RADIO_BLOCKS_RFKILL": "1"}):
            d, rc = ptctl.cmd_wifi(["set", "radio", "off"])
            self.assertEqual(rc, 0)
        st, rc = ptctl.cmd_wifi(["state"])
        self.assertTrue(st["user_radio_off"])
        self.assertFalse(st["needs_repair"])

        # Opening & leaving Wi-Fi restores OFF because the user intentionally turned it off
        prep = nc.Journal(nc.spath(nc.WIFI_PREP))
        net_wfd.prepare_wifi(prep)
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "radio_off")))
        d, rc = ptctl.cmd_wifi_direct(["restore"])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(self.fe.nm, "radio_off")))

        # Turning Wi-Fi back ON clears user_radio_off
        d, rc = ptctl.cmd_wifi(["set", "radio", "on"])
        self.assertEqual(rc, 0)
        st, _ = ptctl.cmd_wifi(["state"])
        self.assertFalse(st["user_radio_off"])
        self.assertFalse(st["needs_repair"])

    def test_wifi_repair_runs_closed_steps_without_nm_restart_when_not_needed(self):
        self._wedge_rg353v()
        d, rc = ptctl.cmd_wifi(["repair"])
        self.assertEqual(rc, 0, d)
        self.assertTrue(d["repaired"])
        self.assertFalse(d["nm_restarted"])
        self.assertFalse(d["hard_blocked"])
        self.assertFalse(d["needs_repair"])
        self.assertFalse(os.path.exists(self.fe.vars["FAKE_RFKILL"]))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "radio_off")))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "unmanaged_wlan0")))
        log = self.fe.log_text()
        self.assertIn("rfkill unblock wifi", log)
        self.assertIn("nmcli radio wifi on", log)
        self.assertIn("nmcli device set wlan0 managed yes", log)
        self.assertIn("ip link set dev wlan0 up", log)
        self.assertNotIn("systemctl restart NetworkManager", log)

    def test_wifi_repair_restarts_nm_only_when_nm_refuses(self):
        self._wedge_rg353v()
        self.fe.write_state("nm", "stuck", "")
        d, rc = ptctl.cmd_wifi(["repair", "--iface", "wlan0"])
        self.assertEqual(rc, 0, d)
        self.assertTrue(d["repaired"])
        self.assertTrue(d["nm_restarted"])
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "stuck")))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "radio_off")))
        self.assertFalse(os.path.exists(os.path.join(self.fe.nm, "unmanaged_wlan0")))
        self.assertIn("systemctl restart NetworkManager", self.fe.log_text())

    def test_wifi_repair_hard_block_reported_without_nm_restart(self):
        open(self.fe.vars["FAKE_RFKILL_HARD"], "w").close()
        self.assertFalse(wifi_state.needs_repair())
        d, rc = ptctl.cmd_wifi(["repair"])
        self.assertEqual(rc, 0, d)
        self.assertFalse(d["repaired"])
        self.assertTrue(d["hard_blocked"])
        self.assertFalse(d["nm_restarted"])
        self.assertNotIn("systemctl restart NetworkManager", self.fe.log_text())

    def test_sysreport_shows_rfkill_blocks_and_nm_radio_device_state(self):
        self._wedge_rg353v()
        rfdir = os.path.join(self.fe.vars["PT_SYS_ROOT"], "class", "rfkill", "rfkill0")
        os.makedirs(rfdir, exist_ok=True)
        for k, v in (("name", "phy0"), ("type", "wlan"), ("soft", "1"), ("hard", "0")):
            with open(os.path.join(rfdir, k), "w") as f:
                f.write(v + "\n")
        state = {}
        with mock.patch.dict(os.environ, {"PT_DIAG_CMDS": "1"}):
            lines = sr.sec_wifi(state)
        txt = "\n".join(lines)
        self.assertIn("rfkill0 name=phy0 type=wlan soft=1 hard=0", txt)
        self.assertIn("Soft blocked: yes", txt)
        self.assertIn("Hard blocked: no", txt)
        self.assertIn("-- NetworkManager", txt)
        self.assertIn("radio wifi: disabled", txt)
        self.assertIn("device: wlan0:wifi:unmanaged", txt)
        self.assertIs(state["wifi"]["rfkill_soft"], True)
        self.assertIs(state["wifi"]["rfkill_hard"], False)
        self.assertEqual(state["wifi"]["nm_radio"], "disabled")
        self.assertEqual(state["wifi"]["nm_devices"], [{"device": "wlan0", "state": "unmanaged"}])
        self.assertIn("rfkill_soft=True rfkill_hard=False nm_radio=disabled nm_wifi=wlan0=unmanaged", txt)


if __name__ == "__main__":
    unittest.main()


class MuosWifiServiceTests(unittest.TestCase):
    """Field, RG34XXSP muOS 2606: after a room, muOS' own wpa_supplicant was not running again; restore crashed
    (find_sta_ctrl() None) and the Wi-Fi screen said "use the system settings". muOS' S02network.sh start fixes it."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)
        self.wpa_dir = os.path.join(self.fe.vars.get("FAKE_ROOT", self.fe.sysfs), "run-wpa")
        self.script = os.path.join(os.path.dirname(self.wpa_dir), "S02network.sh")
        with open(self.script, "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = start ] && mkdir -p '%s' && : > '%s/wlan0'\n" % (self.wpa_dir, self.wpa_dir))
        env = mock.patch.dict(os.environ, {"PT_FAKE_MUOS_NET": self.script, "PT_FAKE_WPA_DIR": self.wpa_dir})
        env.start()
        self.addCleanup(env.stop)

    def test_detected_needs_repair_and_repair_starts_muos_service(self):
        self.assertTrue(broker.muos_net_present())
        self.assertFalse(broker.sta_ctrl_present())
        self.assertEqual(wifi_state.stack(), "wpa")
        self.assertTrue(wifi_state.needs_repair())
        res = broker.wifi_repair()
        self.assertIn("muOS network service start", res["steps"])
        self.assertTrue(res["muos_started"])
        self.assertTrue(res["repaired"])
        self.assertTrue(broker.sta_ctrl_present())
        self.assertFalse(wifi_state.needs_repair())

    def test_restore_reconnect_starts_muos_service_instead_of_crashing(self):
        with mock.patch.object(nc, "find_sta_ctrl", return_value=None):
            wifi_state._connect("wpa", "home")
        self.assertTrue(broker.sta_ctrl_present())
