"""USB role choice: RECEIVE (device) / TRANSMIT (host) against fake sysfs trees (simulation only)."""
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import contract  # noqa: E402
import net_usb  # noqa: E402
from fakes import FakeEnv, wait_for  # noqa: E402
from test_ptctl_cli import CliBase, call  # noqa: E402


class RolesBase(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_TIMEOUT="2", PT_USB_ROLE_SETTLE="0")
        self.sys = os.path.join(self.fe.root, "sys")
        self.fe.apply(PT_SYS_ROOT=self.sys, PT_PROC_DIR=os.path.join(self.fe.root, "proc"))
        os.makedirs(self.sys)
        p = mock.patch("net_usb.host_net_capable", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.procs = []

    def tearDown(self):
        for pr in self.procs:
            pr.kill()
            pr.wait()
        self.fe.cleanup()

    def ctx(self):
        j = nc.Journal()
        return nc.Ctx(j), j

    # ---- fake sysfs builders
    def put(self, rel, text=""):
        p = os.path.join(self.sys, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def rk(self, value="otg"):
        return self.put("devices/platform/ff2c0000.syscon/ff2c0000.syscon:usb2-phy@100/otg_mode", value + "\n")

    def usb_role(self, value="device"):
        return self.put("class/usb_role/fe800000.usb-role-switch/role", value + "\n")

    def musb(self, value="peripheral"):
        return self.put("devices/platform/soc/musb-hdrc.1.auto/mode", value + "\n")

    def supply(self, online, kind="USB"):
        self.put("class/power_supply/usb/type", kind + "\n")
        self.put("class/power_supply/usb/online", "%s\n" % online)

    def extcon(self, usb=0, chg=0):
        self.put("class/extcon/extcon0/state", "USB=%d\nUSB-HOST=0\nCHG=%d\n" % (usb, chg))

    def read(self, path):
        with open(path) as f:
            return f.read().strip()


class CapsTests(RolesBase):
    def test_no_control_path_cannot_transmit(self):
        self.fe.fake_udc()
        self.supply(0)
        r = net_usb.usb_roles()
        self.assertEqual(r, {"receive": True, "transmit": False, "how": "none", "vbus_out": None})

    def test_each_control_path_kind_is_recognised(self):
        self.supply(0)
        for build, how in ((self.rk, "rk_otg_mode"), (self.usb_role, "usb_role"), (self.musb, "musb")):
            for root, _d, files in os.walk(self.sys):
                for f in files:
                    if f in ("role", "otg_mode", "mode"):
                        os.unlink(os.path.join(root, f))
            build()
            r = net_usb.usb_roles()
            self.assertEqual((r["how"], r["transmit"]), (how, True), how)

    def test_dwc_debugfs_mode_is_recognised(self):
        self.supply(0)
        self.put("kernel/debug/usb/fe800000.usb/mode", "device\n")
        self.assertEqual(net_usb.usb_roles()["how"], "dwc_debugfs")

    def test_unreadable_power_means_no_transmit(self):
        self.rk()
        self.assertEqual(net_usb.usb_roles()["transmit"], False)
        self.assertEqual(net_usb.usb_roles()["how"], "rk_otg_mode")
        self.supply(0)
        self.assertTrue(net_usb.usb_roles()["transmit"])

    def test_receive_needs_a_device_controller(self):
        self.assertFalse(net_usb.usb_roles()["receive"])
        self.fe.fake_udc()
        self.assertTrue(net_usb.usb_roles()["receive"])

    def test_caps_report_contains_usb_roles(self):
        self.fe.fake_udc()
        c = nc.detect_caps()
        self.assertEqual(set(c["usb_roles"]), {"receive", "transmit", "how", "vbus_out"})


class PowerTests(RolesBase):
    def test_power_sources(self):
        ps0 = net_usb.power_state()
        self.assertEqual((ps0["readable"], ps0["present"], ps0["sources"]), (False, False, []))
        self.supply(0)
        self.assertEqual(net_usb.power_state()["present"], False)
        self.assertTrue(net_usb.power_state()["readable"])
        self.supply(1)
        self.assertEqual(net_usb.power_state()["sources"], ["power_supply/usb"])
        self.supply(0, kind="Battery")
        self.assertFalse(net_usb.power_state()["readable"])          # only USB-type supplies count
        self.extcon(usb=1)
        self.assertEqual(net_usb.power_state()["sources"], ["extcon/extcon0"])
        self.extcon(chg=1)
        self.assertTrue(net_usb.power_state()["present"])
        self.extcon(0, 0)
        os.makedirs(os.path.join(self.sys, "class/typec/port0-partner"))
        st = net_usb.power_state()
        self.assertEqual((st["present"], st["sources"]), (True, ["typec/port0-partner"]))
        self.assertFalse(net_usb.power_state(after_switch=True)["present"])   # the other console is our device now


class TransmitTests(RolesBase):
    def test_refuses_without_any_control_path(self):
        self.supply(0)
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_usb.setup(ctx, "transmit")
        self.assertEqual(cm.exception.key, "msg.usb_cannot_transmit")
        self.assertEqual(j.ops, [])

    def test_refuses_when_power_cannot_be_read(self):
        role = self.rk()
        ctx, j = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_usb.setup(ctx, "transmit")
        self.assertEqual(cm.exception.key, "msg.usb_cannot_transmit")
        self.assertIn("power", cm.exception.detail)
        self.assertEqual(self.read(role), "otg")                      # nothing written

    def test_refuses_when_power_is_present_whatever_the_source(self):
        role = self.rk()
        for setup in (lambda: self.supply(1), lambda: (self.supply(0), self.extcon(usb=1)),
                      lambda: (self.extcon(0, 0), os.makedirs(os.path.join(self.sys, "class/typec/port0-partner"), exist_ok=True))):
            setup()
            ctx, j = self.ctx()
            with self.assertRaises(nc.PTError) as cm:
                net_usb.setup(ctx, "transmit")
            self.assertEqual(cm.exception.key, "msg.usb_power_incoming")
            self.assertEqual(self.read(role), "otg")
            self.assertEqual(j.ops, [])
            for p in ("class/power_supply/usb/online", "class/extcon/extcon0/state"):
                if os.path.exists(os.path.join(self.sys, p)):
                    os.unlink(os.path.join(self.sys, p))

    def test_refuses_when_current_role_is_unreadable(self):
        self.rk("weird-value")
        self.supply(0)
        ctx, _ = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_usb.setup(ctx, "transmit")
        self.assertEqual(cm.exception.key, "msg.usb_cannot_transmit")

    def test_switches_to_host_links_and_restores_original_role(self):
        for build, host_value, orig in ((self.rk, "host", "otg"), (self.usb_role, "host", "device"), (self.musb, "host", "otg")):
            for root, _d, files in os.walk(self.sys):
                for f in files:
                    if f in ("role", "otg_mode", "mode"):
                        os.unlink(os.path.join(root, f))
            path = build(orig)
            self.supply(0)
            usb0 = os.path.join(self.fe.sysfs, "usb0")      # the other console's gadget, seen by cdc_ncm
            drv = os.path.join(self.fe.root, "drv")
            if not os.path.isdir(usb0):
                os.makedirs(os.path.join(drv, "cdc_ncm"))
                os.symlink(os.path.join(drv, "cdc_ncm"), os.path.join(drv, "driver"))
                os.makedirs(usb0)
                os.symlink(drv, os.path.join(usb0, "device"))
            ctx, j = self.ctx()
            link = net_usb.setup(ctx, "transmit")
            self.assertEqual((link["role"], link["iface"], link["local_ip"], link["peer_ip"]),
                             ("host", "usb0", "192.168.78.1", "192.168.78.2"))
            self.assertEqual(self.read(path), host_value)
            self.assertEqual(j.ops[0]["op"], "usb_role")
            _, errors = j.undo_all()
            self.assertEqual(errors, [])
            self.assertEqual(self.read(path), orig)
            self.assertEqual(self.fe.ip_entries(), [])

    def test_power_appearing_after_the_switch_restores_the_role_at_once(self):
        role = self.rk("otg")
        self.supply(0)
        states = [{"readable": True, "present": False, "sources": [], "specific": True, "vbus_out": None},
                  {"readable": True, "present": True, "sources": ["power_supply/usb"], "specific": True, "vbus_out": None}]
        ctx, j = self.ctx()
        with mock.patch("net_usb.power_state", side_effect=states):
            with self.assertRaises(nc.PTError) as cm:
                net_usb.setup(ctx, "transmit")
        self.assertEqual(cm.exception.key, "msg.usb_power_incoming")
        self.assertEqual(self.read(role), "otg")                      # put back immediately
        self.assertEqual(j.ops, [])

    def test_write_failure_is_reported_and_journaled_role_restored(self):
        role = self.rk("otg")
        self.supply(0)
        ctx, j = self.ctx()
        with mock.patch("broker.usb_role_write", return_value=(1, "Permission denied")):
            with self.assertRaises(nc.PTError) as cm:
                net_usb.setup(ctx, "transmit")
        self.assertEqual(cm.exception.key, "msg.usb_role_failed")
        self.assertEqual(self.read(role), "otg")


class ReceiveTests(RolesBase):
    def test_device_role_gadget_and_full_restore(self):
        self.fe.fake_udc(state="configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        path = self.usb_role("host")                          # the port was left in host mode
        ctx, j = self.ctx()
        link = net_usb.setup(ctx, "receive")
        self.assertEqual((link["role"], link["iface"], link["local_ip"]),
                         ("guest", "usb0", contract.usb_link_addresses(contract.peer_mac(net_usb.gadget_host_mac()), net_usb.gadget_host_mac())[0]))
        self.assertEqual(self.read(path), "device")
        self.assertTrue(os.path.isdir(os.path.join(self.fe.configfs, "usb_gadget", "pixeltether")))
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(self.read(path), "host")
        self.assertEqual(self.fe.ip_entries(), [])

    def test_peripheral_only_port_needs_no_role_switch(self):
        self.fe.fake_udc(state="configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        ctx, j = self.ctx()
        link = net_usb.setup(ctx, "receive")
        self.assertEqual(link["role"], "guest")
        self.assertNotIn("usb_role", [o["op"] for o in j.ops])
        j.undo_all()

    def test_rk_and_musb_receive_values(self):
        self.fe.fake_udc()
        for build, want in ((self.rk, "peripheral"), (self.musb, "peripheral")):
            for root, _d, files in os.walk(self.sys):
                for f in files:
                    if f in ("role", "otg_mode", "mode"):
                        os.unlink(os.path.join(root, f))
            path = build("host")
            ctx, j = self.ctx()
            net_usb.prepare_receive(ctx)
            self.assertEqual(self.read(path), want)
            j.undo_all()
            self.assertEqual(self.read(path), "host")

    def test_without_a_device_controller_receive_is_unsupported(self):
        ctx, _ = self.ctx()
        with self.assertRaises(nc.PTError) as cm:
            net_usb.setup(ctx, "receive")
        self.assertEqual(cm.exception.key, "msg.usb_unsupported")

    def test_muos_gadget_daemon_is_paused_and_restored(self):
        self.fe.fake_udc(state="configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        # muOS: its own gadget holds the controller and usb_gadgetd would rebind it
        mg = os.path.join(self.fe.configfs, "usb_gadget", "muos")
        os.makedirs(mg)
        with open(os.path.join(mg, "UDC"), "w") as f:
            f.write("fake.udc\n")
        daemon = subprocess.Popen(["sleep", "60"])
        self.procs.append(daemon)
        procdir = os.path.join(self.fe.root, "proc", str(daemon.pid))
        os.makedirs(procdir)
        with open(os.path.join(procdir, "comm"), "w") as f:
            f.write("usb_gadgetd\n")

        def state():
            with open("/proc/%d/stat" % daemon.pid) as f:
                return f.read().rsplit(")", 1)[1].split()[0]

        ctx, j = self.ctx()
        link = net_usb.setup(ctx, "receive")
        self.assertEqual(link["role"], "guest")
        self.assertTrue(wait_for(lambda: state() == "T", 3), "usb_gadgetd must be stopped (SIGSTOP)")
        self.assertEqual(open(os.path.join(mg, "UDC")).read().strip(), "")
        self.assertEqual(open(os.path.join(self.fe.configfs, "usb_gadget", "pixeltether", "UDC")).read().strip(), "fake.udc")
        kinds = [o["op"] for o in j.ops]
        self.assertIn("proc_cont", kinds)
        self.assertIn("udc_foreign", kinds)
        _, errors = j.undo_all()
        self.assertEqual(errors, [])
        self.assertTrue(wait_for(lambda: state() != "T", 3), "usb_gadgetd must be resumed")
        self.assertEqual(open(os.path.join(mg, "UDC")).read().strip(), "fake.udc")            # muOS got its controller back
        self.assertEqual(open(os.path.join(self.fe.configfs, "usb_gadget", "pixeltether", "UDC")).read().strip(), "")

    def test_unrelated_processes_are_never_touched(self):
        victim = subprocess.Popen(["sleep", "30"])
        self.procs.append(victim)
        with self.assertRaises(broker.BrokerError):
            broker.proc_signal(victim.pid, "sleep", "STOP")             # not on the pausable list
        with self.assertRaises(broker.BrokerError):
            broker.proc_signal(victim.pid, "usb_gadgetd", "STOP")       # comm does not match
        with self.assertRaises(broker.BrokerError):
            broker.proc_signal(victim.pid, "usb_gadgetd", "KILL")
        time.sleep(0.1)
        with open("/proc/%d/stat" % victim.pid) as f:
            self.assertNotEqual(f.read().rsplit(")", 1)[1].split()[0], "T")


class BrokerRoleOpTests(RolesBase):
    def test_validator_accepts_only_known_attributes_inside_sys(self):
        for p in (self.rk(), self.usb_role(), self.musb()):
            self.assertEqual(broker.v_role_path(p), p)
        bad = [self.put("class/regulator/regulator.3/mode", "x"),                      # regulator file
               self.put("devices/platform/gpio-keys/usb2-phy/otg_mode", "x"),          # gpio in the path
               self.put("class/usb_role/x/other", "x"), "/etc/passwd", "relative/role",
               self.put("devices/random/role", "x"), os.path.join(self.sys, "class/usb_role/..", "role")]
        for p in bad:
            with self.assertRaises(broker.BrokerError, msg=p):
                broker.v_role_path(p)

    def test_symlink_escaping_sys_is_refused(self):
        outside = os.path.join(self.fe.root, "outside_role")
        open(outside, "w").write("host\n")
        d = os.path.join(self.sys, "class/usb_role/x")
        os.makedirs(d)
        os.symlink(outside, os.path.join(d, "role"))
        with self.assertRaises(broker.BrokerError):
            broker.usb_role_write(os.path.join(d, "role"), "device")
        self.assertEqual(self.read(outside), "host")

    def test_values_come_from_a_closed_set_per_attribute(self):
        rk, ur = self.rk(), self.usb_role()
        for path, bad in ((rk, "device"), (rk, "on"), (ur, "peripheral"), (ur, "1"), (ur, "host\nx")):
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.usb_role_write(path, bad)
        self.assertEqual(broker.usb_role_write(rk, "peripheral"), (0, ""))
        self.assertEqual(self.read(rk), "peripheral")
        self.assertEqual(broker.usb_role_read(rk), "peripheral")

    def test_bracketed_value_format_is_parsed(self):
        rk = self.put("devices/platform/a/b-usb2-phy@1/otg_mode", "[otg] peripheral host\n")
        self.assertEqual(broker.usb_role_read(rk), "otg")

    def test_udc_write_only_inside_usb_gadget_directory(self):
        os.makedirs(os.path.join(self.fe.configfs, "usb_gadget", "g1"))
        g = os.path.join(self.fe.configfs, "usb_gadget", "g1")
        self.assertEqual(broker.usb_udc_write(g, "fake.udc"), (0, ""))
        for bad in ("/etc", os.path.join(g, "functions"), self.fe.root, g + "/../.."):
            with self.assertRaises(broker.BrokerError, msg=bad):
                broker.usb_udc_write(bad, "")
        with self.assertRaises(broker.BrokerError):
            broker.usb_udc_write(g, "x;rm -rf /")

    def test_no_regulator_or_gpio_path_can_be_reached_through_the_ops(self):
        for name in ("usb_role_write", "usb_role_read"):
            self.assertIn(name, broker.OPS)
        import re
        src = open(os.path.join(BACKEND, "net_usb.py")).read()
        # regulators are READ only: no write helper / write-mode open ever receives a regulator path
        self.assertIsNone(re.search(r"(_w|usb_udc_write|usb_role_write)\([^)]*reg", src))
        self.assertIsNone(re.search(r"open\([^)]*reg[^)]*[\"']w", src))
        self.assertNotIn("class/regulator", open(os.path.join(BACKEND, "broker.py")).read())


class RolesCli(CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys = os.path.join(self.fe.root, "sys")
        os.makedirs(self.sys)
        self.fe.apply(PT_SYS_ROOT=self.sys, PT_USB_ROLE_SETTLE="0")
        p = mock.patch("net_usb.host_net_capable", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def put(self, rel, text):
        p = os.path.join(self.sys, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(text)
        return p

    def test_roles_subcommand_and_status_caps(self):
        self.fe.fake_udc()
        self.put("devices/platform/a/b-usb2-phy@1/otg_mode", "otg\n")
        self.put("class/power_supply/usb/type", "USB\n")
        self.put("class/power_supply/usb/online", "0\n")
        d, code = call("usb", "roles")
        self.assertEqual(code, 0)
        self.assertEqual(d["usb_roles"], {"receive": True, "transmit": True, "how": "rk_otg_mode", "vbus_out": None})
        self.assertEqual(call("caps")[0]["usb_roles"]["how"], "rk_otg_mode")
        self.assertEqual(call("perms")[0]["usb_roles"]["transmit"], True)

    def test_transmit_refused_before_any_daemon_starts(self):
        self.fe.fake_udc()
        role = self.put("devices/platform/a/b-usb2-phy@1/otg_mode", "otg\n")
        self.put("class/power_supply/usb/type", "USB\n")
        self.put("class/power_supply/usb/online", "1\n")
        d, code = call("usb", "start", "--role", "transmit")
        self.assertEqual((d["error"], code), ("msg.usb_power_incoming", 1))
        self.assertEqual(open(role).read().strip(), "otg")
        os.unlink(os.path.join(self.sys, "class/power_supply/usb/online"))
        d, code = call("usb", "start", "--role", "transmit")
        self.assertEqual(d["error"], "msg.usb_cannot_transmit")
        self.assertFalse(call("status")[0]["daemon_pid"])

    def test_receive_starts_waiting_and_disconnect_restores_role(self):
        self.fe.fake_udc()
        role = self.put("devices/platform/a/b-usb2-phy@1/otg_mode", "otg\n")
        d, code = call("usb", "start", "--role", "receive")
        self.assertEqual(code, 0, d)
        self.assertTrue(wait_for(lambda: call("status")[0]["state"] == "waiting_usb", 10))
        self.assertEqual(open(role).read().strip(), "peripheral")
        d, code = call("disconnect")
        self.assertEqual((code, d["disconnected"]), (0, True))
        self.assertEqual(open(role).read().strip(), "otg")

    def test_unknown_role_and_backward_compatible_roles(self):
        self.assertEqual(call("usb", "start", "--role", "sideways")[0]["error"], "msg.bad_args")
        d, code = call("usb", "start", "--role", "device")                  # unchanged: no udc -> unsupported
        self.assertEqual(d["error"], "msg.usb_unsupported")


if __name__ == "__main__":
    unittest.main()
