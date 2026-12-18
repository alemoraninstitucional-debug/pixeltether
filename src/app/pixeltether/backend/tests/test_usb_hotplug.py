"""USB hot-plug, in-place role switch, VBUS safeguards (R36S-like tree), power read-out and the
both-powered guard. Everything runs against fake sysfs / configfs / udc and the fake `ip`."""
import os
import time
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_usb  # noqa: E402
from fakes import wait_for  # noqa: E402
from test_ptctl_cli import CliBase, call  # noqa: E402


class SysMixin:
    """Fake /sys tree (PT_SYS_ROOT) with an R36S-like layout builder."""

    def sys_setup(self):
        self.sys = os.path.join(self.fe.root, "sys")
        os.makedirs(self.sys)
        self.fe.apply(PT_SYS_ROOT=self.sys, PT_USB_ROLE_SETTLE="0", PT_USB_POLL="0.2",
                      PT_USB_UNPLUG_GRACE="0.4", PT_HOST_NET="1")
        os.environ.pop("PT_USB_TIMEOUT", None)

    def put(self, rel, text=""):
        p = os.path.join(self.sys, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def read(self, p):
        with open(p) as f:
            return f.read().strip()

    def role_file(self, value="host"):
        return self.put("class/usb_role/ff300000.usb-role-switch/role", value + "\n")

    def regulator(self, enabled, name="otg_switch", idx=5):
        return self.put("class/regulator/regulator.%d/name" % idx, name + "\n"), \
            self.put("class/regulator/regulator.%d/state" % idx, "enabled\n" if enabled else "disabled\n")

    def supply(self, online, name="usb", kind="USB"):
        self.put("class/power_supply/%s/type" % name, kind + "\n")
        self.put("class/power_supply/%s/online" % name, "%s\n" % online)

    def r36s(self, role="host", vbus=True, charger=1):
        """ROCKNIX R36S: dwc2 role switch booted in host mode, otg_switch regulator on, and the only
        power signal a charger / dc_det supply (the DC jack) - no extcon USB, no typec."""
        path = self.role_file(role)
        self.regulator(vbus)
        self.supply(charger, name="rk817-charger", kind="USB")
        return path

    def plug_host(self):
        drv = os.path.join(self.fe.root, "drv")
        os.makedirs(os.path.join(drv, "cdc_ncm"), exist_ok=True)
        if not os.path.exists(os.path.join(drv, "driver")):
            os.symlink(os.path.join(drv, "cdc_ncm"), os.path.join(drv, "driver"))
        usb0 = os.path.join(self.fe.sysfs, "usb0")
        os.makedirs(usb0, exist_ok=True)
        if not os.path.exists(os.path.join(usb0, "device")):
            os.symlink(drv, os.path.join(usb0, "device"))
        with open(os.path.join(usb0, "address"), "w") as f:
            f.write("02:11:22:33:44:55\n")

    def unplug_host(self):
        import shutil
        shutil.rmtree(os.path.join(self.fe.sysfs, "usb0"), ignore_errors=True)

    def state(self):
        return call("status")[0]["state"]


class PowerReadout(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()

    def test_host_on(self):
        self.role_file("host")
        self.regulator(True)
        p = net_usb.usb_power()
        self.assertEqual((p["vbus_out"], p["out_source"], p["role"]), (True, "otg_switch", "host"))

    def test_device_off(self):
        self.role_file("device")
        self.regulator(False)
        p = net_usb.usb_power()
        self.assertEqual((p["vbus_out"], p["role"]), (False, "device"))

    def test_unknown(self):
        p = net_usb.usb_power()
        self.assertEqual((p["vbus_out"], p["power_in"], p["role"]), (None, None, None))
        self.assertEqual(set(p), {"vbus_out", "power_in", "out_source", "in_source", "in_otg_specific", "role"})

    def test_role_hint_without_a_regulator(self):
        path = self.role_file("host")
        self.assertEqual(net_usb.usb_power()["vbus_out"], True)
        self.assertEqual(net_usb.usb_power()["out_source"], path)
        self.role_file("device")
        self.assertEqual(net_usb.usb_power()["vbus_out"], False)

    def test_charger_signal_is_not_otg_specific(self):
        self.r36s(role="device", vbus=False, charger=1)
        p = net_usb.usb_power()
        self.assertEqual((p["power_in"], p["in_otg_specific"]), (None, False))

    def test_extcon_signal_is_specific(self):
        self.role_file("device")
        self.put("class/extcon/extcon0/state", "USB=1\nUSB-HOST=0\n")
        p = net_usb.usb_power()
        self.assertEqual((p["power_in"], p["in_otg_specific"], p["in_source"]), (True, True, "extcon/extcon0"))
        self.put("class/extcon/extcon0/state", "USB=0\nUSB-HOST=0\n")
        self.assertEqual(net_usb.usb_power()["power_in"], False)

    def test_cli_power_is_read_only_and_in_caps_and_status(self):
        self.role_file("host")
        self.regulator(True)
        d, code = call("usb", "power")
        self.assertEqual((code, d["vbus_out"]), (0, True))
        self.assertEqual(call("caps")[0]["usb_power"]["vbus_out"], True)
        self.assertEqual(call("caps")[0]["usb_roles"]["vbus_out"], True)
        self.assertEqual(call("status")[0]["usb_power"]["vbus_out"], True)
        self.assertEqual(self.read(os.path.join(self.sys, "class/regulator/regulator.5/state")), "enabled")

    def test_diagnostics_show_vbus(self):
        self.regulator(True)
        self.assertTrue(call("usb", "roles")[0]["power"]["vbus_out"])


class PowerOff(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()

    def test_power_off_sets_device_role_is_journaled_and_restorable(self):
        role = self.role_file("host")
        reg_state = self.regulator(True)[1]

        def drop_vbus(*a, **k):                     # the real regulator follows the role
            with open(reg_state, "w") as f:
                f.write("disabled\n")
            return real(*a, **k)
        import broker
        real = broker.usb_role_write
        with mock.patch("broker.usb_role_write", side_effect=drop_vbus):
            d, code = call("usb", "power-off")
        self.assertEqual((code, d["vbus_out"], d["role"]), (0, False, "device"))
        self.assertEqual(self.read(role), "device")
        self.assertEqual(nc.Journal().ops[0]["op"], "usb_role")
        call("disconnect")                           # restores the saved role
        self.assertEqual(self.read(role), "host")

    def test_power_off_refused_while_a_session_runs(self):
        self.role_file("device")
        self.fe.fake_udc(state="not attached")
        call("usb", "start", "--role", "receive")
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.assertEqual(call("usb", "power-off")[0]["error"], "msg.already_active")

    def test_power_off_vbus_stuck_restores_role(self):
        role = self.role_file("host")
        self.regulator(True)                         # stays enabled whatever we do
        d, code = call("usb", "power-off")
        self.assertEqual((d["error"], code), ("msg.usb_vbus_stuck", 1))
        self.assertEqual(self.read(role), "host")

    def test_power_off_without_role_switch(self):
        self.assertEqual(call("usb", "power-off")[0]["error"], "msg.usb_unsupported")

    def test_power_off_refused_while_muos_link_owns_the_port(self):
        self.role_file("host")
        mroot = os.path.join(self.fe.root, "muos")
        os.makedirs(os.path.join(mroot, "opt/muos/config/settings/network"))
        with open(os.path.join(mroot, "opt/muos/config/settings/network/usb_cable"), "w") as f:
            f.write("1\n")
        with mock.patch.dict(os.environ, {"PT_FIRMWARE": "muos", "PT_MUOS_ROOT": mroot}):
            self.assertEqual(call("usb", "power-off")[0]["error"], "msg.muos_link_active")


class VbusSafeguards(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()

    def test_receive_with_vbus_stuck_is_refused_and_role_restored(self):
        self.fe.fake_udc()
        role = self.r36s(role="host", vbus=True, charger=0)
        ctx = nc.Ctx(nc.Journal())
        with self.assertRaises(nc.PTError) as e:
            net_usb.prepare_receive(ctx)
        self.assertEqual(e.exception.key, "msg.usb_vbus_stuck")
        self.assertEqual(self.read(role), "host")                 # previous role back
        self.assertEqual(ctx.journal.ops, [])

    def test_receive_ok_when_vbus_follows(self):
        self.fe.fake_udc()
        role = self.role_file("host")
        _, state = self.regulator(True)
        import broker
        real = broker.usb_role_write

        def follow(*a, **k):
            with open(state, "w") as f:
                f.write("disabled\n")
            return real(*a, **k)
        ctx = nc.Ctx(nc.Journal())
        with mock.patch("broker.usb_role_write", side_effect=follow):
            net_usb.prepare_receive(ctx)
        self.assertEqual(self.read(role), "device")
        ctx.journal.undo_all()
        self.assertEqual(self.read(role), "host")

    def test_receive_cli_reports_vbus_stuck(self):
        self.fe.fake_udc()
        role = self.r36s(role="host", vbus=True, charger=0)
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual((d["error"], code), ("msg.usb_vbus_stuck", 1))      # the daemon refused before waiting
        self.assertEqual(call("status")[0]["message"], "msg.usb_vbus_stuck")
        self.assertEqual(self.read(role), "host")

    def test_transmit_with_only_a_charger_signal_is_unknown(self):
        role = self.r36s(role="device", vbus=False, charger=0)
        d, code = call("usb", "start", "--role", "transmit")
        self.assertEqual((d["error"], code), ("msg.usb_power_unknown", 1))
        self.assertEqual(self.read(role), "device")
        self.assertFalse(net_usb.usb_roles()["transmit"])

    def test_otg_adapter_role_host_skips_the_power_check(self):
        self.r36s(role="device", vbus=False, charger=1)
        self.fe.fake_udc()
        d, code = call("usb", "start", "--role", "host")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))

    def test_regulator_files_are_never_written(self):
        self.fe.fake_udc(state="not attached")
        self.r36s(role="device", vbus=False, charger=0)
        before = {p: self.read(p) for p in (os.path.join(self.sys, "class/regulator/regulator.5/state"),
                                            os.path.join(self.sys, "class/regulator/regulator.5/name"))}
        call("usb", "start", "--role", "receive")
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        call("disconnect")
        self.assertEqual(before, {p: self.read(p) for p in before})


class HotPlug(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()
        self.echo()

    def test_receive_plug_unplug_replug(self):
        self.fe.fake_udc(state="not attached")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        role = self.role_file("host")
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.assertEqual(self.read(role), "device")
        self.fe.fake_udc(state="configured")                              # plug
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        st = call("status")[0]
        self.assertTrue(st["local_ip"].startswith("169.254.") and st["peer_ip"].startswith("169.254."))
        self.fe.fake_udc(state="not attached")                            # unplug
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 15))
        st = call("status")[0]
        self.assertEqual((st["local_ip"], st["peer_ip"], st["paired"]), (None, None, False))
        self.assertEqual(self.fe.ip_entries(), [])
        self.fe.fake_udc(state="configured")                              # replug
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        call("disconnect")
        self.assertEqual(self.read(role), "host")                         # original role back

    def test_transmit_plug_unplug_replug(self):
        role = self.role_file("device")
        self.supply(0)
        d, code = call("usb", "start", "--role", "transmit")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.assertEqual(self.read(role), "host")
        self.plug_host()
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.unplug_host()
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 15))
        self.plug_host()
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        call("disconnect")
        self.assertEqual(self.read(role), "device")

    def test_transmit_power_present_on_replug_is_refused(self):
        role = self.role_file("device")
        self.supply(0)
        call("usb", "start", "--role", "transmit")
        self.plug_host()
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.unplug_host()
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 15))
        self.supply(1)                                                    # something feeds power now
        self.plug_host()                                                  # replug
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "error", 15))
        st = call("status")[0]
        self.assertEqual(st["message"], "msg.usb_power_incoming")
        self.assertEqual(self.read(role), "device")                       # never left in host mode

    def test_muos_link_waits_for_the_cable_and_relinks(self):
        mroot = os.path.join(self.fe.root, "muos")
        os.makedirs(os.path.join(mroot, "run/muos/network"))
        os.makedirs(os.path.join(mroot, "opt/muos/config/settings/network"))
        with open(os.path.join(mroot, "opt/muos/config/settings/network/usb_cable"), "w") as f:
            f.write("1\n")
        statusf = os.path.join(mroot, "run/muos/network/link")

        def link(cable, status):
            with open(statusf, "w") as f:
                f.write("status=%s\ncable=%s\ninterface=usblink0\naddress=169.254.7.1\npeer_address=169.254.7.2\n" % (status, cable))
        link("waiting", "waiting")
        os.makedirs(os.path.join(self.fe.sysfs, "usblink0"))
        with open(self.fe.ip_state, "a") as f:
            f.write("usblink0 169.254.7.1/24\n")
        self.fe.apply(PT_FIRMWARE="muos", PT_MUOS_ROOT=mroot, PT_MUOS_BIND="127.0.0.1")
        d, code = call("usb", "start", "--role", "muos-link")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        link("host", "paired")
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.assertEqual(call("status")[0]["usb_via"], "muos-link")
        link("waiting", "unplugged")
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 15))
        link("device", "paired")
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))


class RoleSwitchInPlace(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()
        self.echo()
        self.fe.fake_udc(state="not attached")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        self.role = self.role_file("host")                                # R36S boots in host mode
        self.supply(0)
        self.gadget = os.path.join(self.fe.configfs, "usb_gadget", "pixeltether")
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))

    def test_receive_then_transmit_switches_in_place(self):
        self.assertEqual(self.read(self.role), "device")
        # the dual-interface gadget is tried first (no FunctionFS here: it fails), then the ECM one
        self.assertTrue(wait_for(lambda: os.path.isdir(self.gadget), 10))
        d, code = call("usb", "start", "--role", "transmit")
        self.assertEqual((code, d.get("ok")), (0, True), d)
        self.assertTrue(wait_for(lambda: self.read(self.role) == "host", 10))
        self.assertTrue(wait_for(lambda: not os.path.isdir(self.gadget), 10))        # gadget stopped cleanly
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.fe.fake_udc(state="not attached")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"), exist_ok=True)
        self.plug_host()                                                  # the other console is receiving
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        d, code = call("disconnect")
        self.assertEqual(code, 0)
        self.assertEqual(self.read(self.role), "host")                    # the ORIGINAL role (it was host)

    def test_same_role_again_keeps_the_session(self):
        """Field: pressing Receive again (or re-entering the screen) destroyed an enumerated gadget."""
        self.assertTrue(wait_for(lambda: os.path.isdir(self.gadget), 10))
        ino = os.stat(self.gadget).st_ino
        pid = nc.read_status().get("daemon_pid")
        for _ in range(2):
            d, code = call("usb", "start", "--role", "receive")
            self.assertEqual((code, d.get("ok"), d.get("kept")), (0, True, True), d)
        time.sleep(1.5)
        self.assertEqual(os.stat(self.gadget).st_ino, ino, "the gadget was not recreated")
        self.assertEqual(nc.read_status().get("daemon_pid"), pid)
        self.assertEqual(self.state(), "waiting_usb")
        self.fe.fake_udc(state="configured")                              # and it still links
        self.put("class/extcon/extcon0/state", "USB=1\nUSB-HOST=0\n")
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        d, code = call("usb", "start", "--role", "receive")                # linked: still kept
        self.assertEqual((code, d.get("kept")), (0, True), d)
        time.sleep(1.0)
        self.assertEqual(self.state(), "connected")

    def test_transmit_refused_while_power_comes_in_and_receive_keeps_running(self):
        self.put("class/extcon/extcon0/state", "USB=1\nUSB-HOST=0\n")
        d, code = call("usb", "start", "--role", "transmit")
        self.assertEqual((d["error"], code), ("msg.usb_power_incoming", 1))
        self.assertEqual(self.read(self.role), "device")
        self.assertTrue(os.path.isdir(self.gadget))
        self.assertEqual(self.state(), "waiting_usb")

    def test_receive_console_links_when_the_other_side_gives_power(self):
        self.put("class/extcon/extcon0/state", "USB=1\nUSB-HOST=0\n")      # the other console now gives power
        self.fe.fake_udc(state="configured")
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.assertEqual(self.read(self.role), "device")

    def test_disconnect_restores_role_after_a_switch(self):
        call("usb", "start", "--role", "transmit")
        self.assertTrue(wait_for(lambda: self.read(self.role) == "host", 10))
        call("disconnect")
        self.assertEqual(self.read(self.role), "host")


class BothPowered(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()

    def test_guard_switches_to_device_role_and_journals_it(self):
        role = self.role_file("host")
        self.regulator(True)
        self.put("class/extcon/extcon0/state", "USB=0\nUSB-HOST=0\n")
        j = nc.Journal()
        self.assertFalse(net_usb.both_powered(j))
        self.put("class/extcon/extcon0/state", "USB=1\nUSB-HOST=0\n")
        self.assertTrue(net_usb.both_powered(j))
        self.assertEqual(self.read(role), "device")
        self.assertEqual(j.ops[-1]["op"], "usb_role")
        j.undo_all()
        self.assertEqual(self.read(role), "host")

    def test_no_guard_when_not_giving_power(self):
        self.role_file("device")
        self.regulator(False)
        self.put("class/extcon/extcon0/state", "USB=1\nUSB-HOST=0\n")
        self.assertFalse(net_usb.both_powered(nc.Journal()))

    def test_running_session_warns_and_switches(self):
        self.echo()
        role = self.role_file("device")
        self.supply(0)
        self.regulator(False)
        call("usb", "start", "--role", "transmit")
        self.plug_host()
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.regulator(True)                                              # we are really giving power
        self.supply(1)                                                    # ... and power also arrives
        self.assertTrue(wait_for(lambda: call("status")[0].get("usb_warning") == "msg.usb_both_powered", 10))
        self.assertEqual(self.read(role), "device")
        self.assertIn("both consoles were giving power", open(os.path.join(self.fe.state, "linkd.log")).read())
        call("disconnect")


if __name__ == "__main__":
    unittest.main()
