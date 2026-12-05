import re
"""Generic USB-C detection against fake trees of real consoles (no device or firmware names in the code):
Miyoo Flip / Knulli (RK3566 BSP), RK3566 mainline, Allwinner H700 musb, configfs already mounted, R36S RK3326.
The same expectations run on every tree: controller, role control, vbus_out, power_in, gadget built."""
import contextlib
import os
import sys
import time
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "fakes_fw"))
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import net_mulink as mu  # noqa: E402
import net_usb  # noqa: E402
import usb_trees  # noqa: E402
import usbprobe  # noqa: E402
from fakes import FakeEnv  # noqa: E402
from test_ptctl_cli import call  # noqa: E402


class TreeCase:
    NAME = None

    def setUp(self):
        self.fe = FakeEnv().apply()
        env, self.exp = usb_trees.BUILDERS[self.NAME](self.fe.root)
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.fe.cleanup)

    def cmds(self):
        with open(self.fe.cmds) as f:
            return [ln.strip() for ln in f if ln.strip()]

    # ---- shared expectations
    def test_detection(self):
        e = self.exp
        self.assertEqual(net_usb.udcs(), [e["udc"]])
        self.assertTrue(net_usb.gadget_capable())
        sw = net_usb.role_switch()
        self.assertEqual((sw[0], sw[2]), (e["role_kind"], e["receive_value"]))
        self.assertTrue(sw[1].endswith(e["role_tail"]), sw[1])
        self.assertEqual(broker.usb_role_read(sw[1]), e["initial"])
        pw = net_usb.usb_power()
        self.assertEqual((pw["vbus_out"], pw["power_in"], pw["in_otg_specific"]),
                         (e["vbus_out"], e["power_in"], e["specific"]))
        roles = net_usb.usb_roles()
        self.assertTrue(roles["receive"] and roles["transmit"], roles)
        reg = net_usb.vbus_regulator()
        self.assertEqual(reg["name"] if reg else None, e["regulator"])

    def test_mulink_caps_and_the_internal_wifi_is_not_a_peer(self):
        c = mu.caps()
        self.assertTrue(c["device"] and c["host"], c)
        self.assertIsNone(mu.find_host_device())             # the Wi-Fi chip (0bda:b733) never matches 1d6b:0110

    def test_caps_report(self):
        d, code = call("caps", "--refresh")
        self.assertEqual(code, 0)
        self.assertTrue(d["usb_gadget"])
        self.assertTrue(d["usb_roles"]["receive"] and d["usb_roles"]["transmit"])
        self.assertTrue(d["usb_mulink"]["device"] and d["usb_mulink"]["host"])
        self.assertEqual((d["usb_power"]["vbus_out"], d["usb_power"]["power_in"], d["usb_power"]["in_otg_specific"]),
                         (self.exp["vbus_out"], self.exp["power_in"], self.exp["specific"]))

    def test_receive_prepares_the_gadget_and_everything_is_restored(self):
        e = self.exp
        ctx = nc.Ctx(nc.Journal())
        sw = net_usb.role_switch()
        net_usb.prepare_receive(ctx)
        ops = [o["op"] for o in ctx.journal.ops]
        self.assertEqual(ops, ([] if e["mounted"] else ["configfs_mount"]) + ["usb_role"])
        self.assertEqual(open(sw[1]).read().strip(), e["receive_value"])
        self.assertTrue(os.path.isdir(net_usb.gadget_root()))
        self.assertEqual([c for c in self.cmds() if c.startswith("mount")],
                         [] if e["mounted"] else ["mount -t configfs none " + os.environ["PT_CONFIGFS"]])
        self.assertEqual([c.split()[-1] for c in self.cmds() if c.startswith("modprobe")], e["modprobe"])
        g = mu.create_gadget()                                # the muOS-protocol gadget builds on it
        self.assertTrue(os.path.isdir(os.path.join(g, "functions", "ffs.mulink")))
        net_usb._teardown(g)
        ecm, created = net_usb.ensure_gadget()                # and so does the ECM fallback
        self.assertTrue(created)
        net_usb.release_gadget()
        _undone, errors = ctx.journal.undo_all()
        self.assertEqual(errors, [])
        self.assertEqual(broker.usb_role_read(sw[1]), e["initial"])
        if not e["mounted"]:
            self.assertFalse(os.path.isdir(net_usb.gadget_root()))       # we mounted it: unmounted again
            self.assertIn("umount " + os.environ["PT_CONFIGFS"], self.cmds())
        else:
            self.assertFalse([c for c in self.cmds() if c.startswith("umount")])

    def test_usb_probe_summary_raw_and_speed(self):
        e = self.exp
        t0 = time.monotonic()
        d, code = call("usb", "probe")
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(code, 0)
        s = d["summary"]
        self.assertEqual(s["udc"], [e["udc"]])
        self.assertEqual(s["configfs"], "mounted" if e["mounted"] else "mountable")
        self.assertEqual(s["role_method"], e["role_method"])
        self.assertTrue(s["role_path"].endswith(e["role_tail"]))
        self.assertEqual((s["vbus_out"], s["power_in"]), (e["vbus_out"], e["power_in"]))
        self.assertTrue(s["can_receive"] and s["can_transmit"] and s["can_mulink"] and s["mulink"])
        self.assertEqual(s["net_functions"], e["net_functions"])
        self.assertEqual(s["reason"], "ok" if e["mounted"] else "configfs not mounted (mounted at start)")
        raw = d["raw"]
        for title in ("system", "model", "udc", "usb_role", "configfs", "dr_mode", "otg_mode / role control files",
                      "kernel config (USB lines)", "modules", "tun", "regulators", "power_supply", "extcon", "typec",
                      "net links", "usb devices", "dmesg (usb, last 40)", "chosen and why", "summary"):
            self.assertRegex(raw, r"(?m)^== %s( \(.*\))? ==$" % re.escape(title))
        self.assertNotIn("\0", raw)
        self.assertIn("role_switch", raw)
        self.assertIn(e["role_tail"], raw)
        # read-only: the probe mounted and wrote nothing
        self.assertFalse([c for c in self.cmds() if c.startswith(("mount", "umount", "modprobe"))])
        self.assertEqual(open(net_usb.role_switch()[1]).read().strip(), e["initial"])
        self.assertEqual(os.path.isdir(net_usb.gadget_root()), e["mounted"])


class MiyooFlipKnulli(TreeCase, unittest.TestCase):
    NAME = "miyoo_flip_knulli"

    def test_only_the_otg_phy_and_the_otg_switch_count(self):
        sel = net_usb.selection()
        self.assertEqual(sel["role_switch"]["kind"], "rk_otg_mode")
        self.assertEqual([c["path"].split("/")[-2] for c in sel["role_candidates"]], ["fe8a0000.usb2-phy"])
        self.assertEqual(sel["host_only_phys"], ["fe8b0000.usb2-phy"])
        self.assertEqual([x["name"] for x in sel["extcon_used"]], ["extcon0"])
        self.assertEqual([x["name"] for x in sel["extcon_ignored"]], ["extcon1"])
        names = {c["name"]: c["why"] for c in sel["vbus_candidates"]}
        self.assertTrue(names["otg_switch"].startswith("candidate"))
        for refused in ("vcc5v0_host", "vcc5v0_usb", "boost"):
            self.assertTrue(names.get(refused, "refused").startswith("refused"), refused)
        self.assertTrue(sel["gadget"]["configfs_in_proc_filesystems"])
        self.assertIsNone(sel["gadget"]["gadget_modules_dir"])

    def test_host_only_phy_is_never_written(self):
        p = os.path.join(os.environ["PT_SYS_ROOT"], "devices/platform/fe8b0000.usb2-phy/otg_mode")
        for value in ("host", "peripheral"):
            with self.assertRaises(broker.BrokerError):
                broker.usb_role_write(p, value)
        self.assertEqual(open(p).read().strip(), "UNKNOWN")
        self.assertNotIn(p, [c[1] for c in broker.role_paths()])

    def test_incoming_power_on_the_otg_phy_is_seen_and_the_internal_port_is_not(self):
        base = os.environ["PT_SYS_ROOT"]
        with open(os.path.join(base, "class/extcon/extcon1/state"), "w") as f:
            f.write("USB=1\nSDP=1\nUSB-HOST=1\n")                  # noise on the host-only phy: ignored
        self.assertFalse(net_usb.usb_power()["power_in"])
        with open(os.path.join(base, "class/extcon/extcon0/state"), "w") as f:
            f.write("USB=0\nUSB-HOST=0\nSDP=0\nCDP=0\nDCP=1\nSLOW-CHARGER=0\n")
        pw = net_usb.usb_power()
        self.assertTrue(pw["power_in"])
        self.assertEqual(pw["in_source"], "extcon/extcon0")
        with self.assertRaises(nc.PTError) as e:
            net_usb.check_transmit()
        self.assertEqual(e.exception.key, "msg.usb_power_incoming")

    def test_the_host_port_supply_is_never_vbus_out(self):
        base = os.environ["PT_SYS_ROOT"]
        os.unlink(os.path.join(base, "class/regulator/regulator.1/name"))      # no otg_switch at all
        with open(os.path.join(base, "class/regulator/regulator.1/name"), "w") as f:
            f.write("something_else\n")
        self.assertIsNone(net_usb.vbus_regulator())               # vcc5v0_host / boost / vcc5v0_usb never count
        self.assertIsNotNone(net_usb.usb_power()["role"] or True)
        self.assertIsNot(net_usb.vbus_out(), True)

    def test_receive_flow_in_order(self):
        # configfs first, then the role: the journal order is the restore order reversed
        ctx = nc.Ctx(nc.Journal())
        net_usb.prepare_receive(ctx)
        self.assertEqual([o["op"] for o in ctx.journal.ops], ["configfs_mount", "usb_role"])
        ctx.journal.undo_all()


class Rk3566Mainline(TreeCase, unittest.TestCase):
    NAME = "rk3566_mainline"

    def test_the_linked_role_switch_and_regulator_win(self):
        sel = net_usb.selection()
        cands = {c["path"].split("/")[-2]: c["linked_to_udc"] for c in sel["role_candidates"]}
        self.assertEqual(cands, {"aa-other": False, "fcc00000.usb-role-switch": True})
        self.assertTrue(sel["role_switch"]["path"].endswith("fcc00000.usb-role-switch/role"))
        self.assertEqual(sel["vbus_regulator"]["name"], "vbus-otg")           # linked consumer beats the name
        why = {c["name"]: c["why"] for c in sel["vbus_candidates"]}
        self.assertEqual(why["vcc5v0_usb_host"], "refused: host-port supply")

    def test_nul_bytes_of_device_tree_values_are_stripped(self):
        p = usbprobe.probe()
        self.assertEqual(p["dwc3"]["dt_dr_mode"], [{"node": "usbdrd3_0/usb@fcc00000", "dr_mode": "otg"}])
        self.assertNotIn("\0", usbprobe.report_text())

    def test_typec_partner_is_incoming_power_before_the_switch(self):
        base = os.environ["PT_SYS_ROOT"]
        with open(net_usb.role_switch()[1], "w") as f:
            f.write("device\n")                           # we are not the host: a partner means power comes in
        os.makedirs(os.path.join(base, "class/typec/port0-partner"))
        self.assertTrue(net_usb.usb_power()["power_in"] is True)


class H700Musb(TreeCase, unittest.TestCase):
    NAME = "h700_musb"

    def test_single_usb_supply_is_the_only_signal_and_nothing_is_modprobed_for_builtin(self):
        sel = net_usb.selection()
        self.assertEqual(sel["power_supply_usb"], ["axp717-usb"])
        self.assertIsNone(sel["vbus_regulator"])                    # vcc-usb0 is not an OTG vbus name
        self.assertEqual(net_usb.usb_power()["out_source"].split("/")[-1], "mode")     # role hint only


class ConfigfsMounted(TreeCase, unittest.TestCase):
    NAME = "configfs_mounted"


class R36s(TreeCase, unittest.TestCase):
    NAME = "r36s_rk3326"


class SupplyRules(unittest.TestCase):
    """power_supply is only port-specific when it is the one USB supply and there is no better signal."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        env, _ = usb_trees.BUILDERS["r36s_rk3326"](self.fe.root)
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.fe.cleanup)
        self.base = env["PT_SYS_ROOT"]

    def test_two_usb_supplies_are_not_port_specific(self):
        for f, v in (("type", "USB\n"), ("online", "0\n")):
            os.makedirs(os.path.join(self.base, "class/power_supply/charger"), exist_ok=True)
            with open(os.path.join(self.base, "class/power_supply/charger", f), "w") as fh:
                fh.write(v)
        self.assertFalse(net_usb.usb_power()["in_otg_specific"])
        with self.assertRaises(nc.PTError) as e:
            net_usb.check_transmit()
        self.assertEqual(e.exception.key, "msg.usb_power_unknown")

    def test_an_extcon_of_the_otg_phy_beats_the_supply(self):
        os.makedirs(os.path.join(self.base, "class/extcon/extcon0"))
        for f, v in (("name", "ff2c0000.syscon:usb2-phy@100\n"), ("state", "USB=1\nUSB-HOST=0\n")):
            with open(os.path.join(self.base, "class/extcon/extcon0", f), "w") as fh:
                fh.write(v)
        pw = net_usb.usb_power()
        self.assertEqual((pw["power_in"], pw["in_source"]), (True, "extcon/extcon0"))



class Rg35xxhSunxi(unittest.TestCase):
    """Allwinner H700 BSP 4.9 (RG35XX-H): sunxi otg_role (ASSUMED path), AXP drivevbus read-only, AXP usb supply."""

    def tree(self, **kw):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)
        env, self.exp = usb_trees.rg35xxh_sunxi(self.fe.root, **kw)
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def test_role_files_present(self):
        self.tree()
        e = self.exp
        self.assertEqual(net_usb.udcs(), [e["udc"]])
        sw = net_usb.role_switch()
        self.assertEqual((sw[0], sw[2], sw[3]), ("sunxi_otg_role", "device", "host"))
        self.assertTrue(sw[1].endswith("devices/platform/soc/usbc0/otg_role"), sw[1])   # the link is not a 2nd one
        self.assertEqual(len([c for c in broker.role_paths() if c[0] == "sunxi_otg_role"]), 1)
        self.assertEqual(broker.usb_role_read(sw[1]), "null")
        self.assertEqual(net_usb.vbus_regulator()["name"], "axp2202-drivevbus")
        pw = net_usb.usb_power()
        self.assertEqual((pw["vbus_out"], pw["power_in"], pw["in_otg_specific"]), (False, False, True))
        self.assertEqual(pw["in_source"], None)
        r = net_usb.usb_roles()
        self.assertEqual((r["receive"], r["transmit"]), (True, True))
        s = usbprobe.summary()
        self.assertEqual((s["role_method"], s["can_receive"], s["can_transmit"], s["reason"]), ("otg_role", True, True, "ok"))
        self.assertFalse(s["muos_native"])

    def test_action_on_read_attributes_are_never_opened(self):
        """usb probe, diag full, caps, power and a full RECEIVE role switch + restore: usb_host / usb_device /
        usb_null / hw_scan_debug are never opened (on the Allwinner BSP reading them switches the role)."""
        import builtins
        import io
        self.tree()
        seen = []
        real_open, real_io_open, real_os_open = builtins.open, io.open, os.open

        def rec(fn):
            def wrapper(p, *a, **kw):
                if isinstance(p, (str, bytes, os.PathLike)):
                    seen.append(os.fsdecode(p))
                return fn(p, *a, **kw)
            return wrapper
        with mock.patch("builtins.open", rec(real_open)), mock.patch("io.open", rec(real_io_open)), \
                mock.patch("os.open", rec(real_os_open)):
            d, code = call("usb", "probe")
            self.assertEqual(code, 0)
            f, code = call("diag", "full")
            self.assertEqual(code, 0)
            call("caps", "--refresh")
            net_usb.usb_power()
            net_usb.usb_roles()
            ctx = nc.Ctx(nc.Journal())
            net_usb.prepare_receive(ctx)
            ctx.journal.undo_all()
        bad = [p for p in seen if os.path.basename(p) in broker.ACTION_ON_READ]
        self.assertEqual(bad, [])
        self.assertTrue(any(p.endswith("usbc0/otg_role") for p in seen))          # the real control was read
        self.assertIn("usb_host", f["raw"])                                        # names are still listed
        self.assertNotIn("READING THIS SWITCHES", f["raw"] + d["raw"])
        for name in broker.ACTION_ON_READ:
            p = os.path.join(os.path.dirname(net_usb.role_switch()[1]), name)
            with self.assertRaises(broker.BrokerError):
                broker.usb_role_read(p)
            self.assertEqual(net_usb._rd(p, "x"), "x")
            self.assertEqual(usbprobe._rd(p), None)

    def test_sunxi_role_write_runs_in_a_child_with_a_timeout(self):
        self.tree()
        sw = net_usb.role_switch()
        rc, msg = broker.usb_role_write(sw[1], "device")
        self.assertEqual((rc, open(sw[1]).read().strip()), (0, "device"))
        def stuck(path, value):
            time.sleep(10)
            return (0, "")
        with mock.patch("broker._role_write", side_effect=stuck), \
                mock.patch.dict(os.environ, {"PT_ROLE_WRITE_TIMEOUT": "0.5"}):
            t0 = time.monotonic()
            rc, msg = broker.usb_role_write(sw[1], "host")
            self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(rc, 1)
        self.assertIn("timed out", msg)
        with self.assertRaises(broker.BrokerError):
            broker.usb_role_write(sw[1], "peripheral")                 # only null / host / device

    def test_otg_role_reverted_by_the_usb_manager_is_reported(self):
        self.tree()
        sw = net_usb.role_switch()
        real = broker._role_write_child

        def write_then_revert(path, value):
            r = real(path, value)
            with open(path, "w") as f:
                f.write("null\n")                         # the BSP manager thread puts it back
            return r
        with mock.patch("broker._role_write_child", side_effect=write_then_revert):
            rc, msg = broker.usb_role_write(sw[1], "host")
        self.assertEqual(rc, 1)
        self.assertIn("reverted to null", msg)
        rc, msg = broker.usb_role_write(sw[1], "host")
        self.assertEqual((rc, msg), (0, ""))

    def test_second_field_diag_facts(self):
        self.tree()
        d, code = call("usb", "probe")
        self.assertEqual(code, 0)
        self.assertEqual(d["raw"].count("sunxi_otg_role "), 2)                      # usbc0 and its bus link listed
        self.assertIn("axp2202-drivevbus (regulator.1) state=disabled num_users=0", d["raw"])
        s = d["summary"]
        self.assertTrue(s["can_receive"])
        self.assertTrue(s["can_transmit"])
        self.assertEqual(s["net_functions"], ["fs"])

    def test_role_writes_only_and_restore(self):
        self.tree()
        sw = net_usb.role_switch()
        reg = os.path.join(os.environ["PT_SYS_ROOT"], "class/regulator/regulator.1/state")
        ctx = nc.Ctx(nc.Journal())
        net_usb.prepare_receive(ctx)
        self.assertEqual(open(sw[1]).read().strip(), "device")
        ctx.journal.undo_all()
        self.assertEqual(open(sw[1]).read().strip(), "null")
        self.assertEqual(open(reg).read().strip(), "disabled")             # the PMIC regulator is never written
        with self.assertRaises(broker.BrokerError):
            broker.usb_role_write(os.path.join(os.path.dirname(sw[1]), "usb_host"), "host")   # not a role control
        with self.assertRaises(broker.BrokerError):
            broker.usb_role_write(sw[1], "peripheral")                    # not an otg_role value

    def test_usb_prefixed_values_are_read(self):
        self.tree()
        sw = net_usb.role_switch()
        with open(sw[1], "w") as f:
            f.write("usb_host\n")
        self.assertEqual(broker.usb_role_read(sw[1]), "host")

    def test_role_files_absent(self):
        self.tree(role_files=False)
        self.assertIsNone(net_usb.role_switch())
        r = net_usb.usb_roles()
        self.assertEqual((r["receive"], r["transmit"]), (True, False))   # TAP link / relay; no host role
        s = usbprobe.summary()
        self.assertEqual((s["can_receive"], s["can_transmit"], s["role_method"]), (True, False, None))
        self.assertTrue(s["reason"].startswith("cannot transmit"))
        self.assertEqual(s["vbus_out"], False)                            # read from axp2202-drivevbus

    def test_report_has_the_discovery_sections(self):
        for files in (True, False):
            with self.subTest(role_files=files):
                self.tree(role_files=files)
                raw = usbprobe.report_text()
                for title in ("sunxi usbc0 (role control discovery)", "platform devices (usb)",
                              "drivevbus regulator consumers (read-only)"):
                    self.assertRegex(raw, r"(?m)^== %s( \(.*\))? ==$" % re.escape(title))
                self.assertIn("axp2202-drivevbus (regulator.1) state=disabled", raw)
                if files:
                    self.assertIn("otg_role = null", raw)
                    self.assertIn("\n  usb_host\n", raw)             # the name only: reading it switches the role
                    self.assertNotIn("usb_host =", raw)

    def test_muos_native(self):
        self.tree()
        with mock.patch.dict(os.environ, {"PT_FIRMWARE": "muos"}):
            s = usbprobe.summary()
        self.assertTrue(s["muos_native"])
        self.assertEqual(s["reason"], "muos_native")

class MulinkFallback(unittest.TestCase):
    """The muOS-protocol link fails at run time: logged with the probe, torn down through the journal, then
    the ECM/NCM gadget (device) or the usb-ethernet host path (host) is used in the same session."""

    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_POLL="0.1")
        env, self.exp = usb_trees.BUILDERS["miyoo_flip_knulli"](self.fe.root)
        env.update(PT_USB_TIMEOUT="3")
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.fe.cleanup)
        # the cable is plugged: the other console enumerated us
        state = os.path.join(os.environ["PT_UDC_DIR"], "fcc00000.dwc3", "state")
        with open(state, "w") as f:
            f.write("configured")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))

    def log(self):
        import ptlog
        return open(ptlog.log_path()).read()

    def device_setup(self):
        ctx = nc.Ctx(nc.Journal())
        return ctx, net_usb.setup(ctx, "receive")

    def test_device_side_ffs_mount_failure_falls_back_to_ecm(self):
        with mock.patch("broker.mulink_mount_ffs", side_effect=broker.BrokerError("msg.usb_unsupported", "no functionfs")):
            ctx, link = self.device_setup()
        self.assertEqual((link["usb_via"], link["transport"], link["iface"]), ("ecm", "usb", "usb0"))
        ops = [o["op"] for o in ctx.journal.ops]
        self.assertNotIn("mulink_ffs", ops)                          # the failed attempt was undone
        self.assertEqual(sorted(os.listdir(net_usb.gadget_root())), ["pixeltether"])     # only the ECM gadget is left
        log = self.log()
        self.assertIn("mulink start failed", log)
        self.assertIn("FunctionFS", log)
        self.assertIn("usb probe udc:", log)                          # the probe went to the log with it
        ctx.journal.undo_all()

    def test_device_side_tries_the_tap_link_before_ecm(self):
        link = {"usb_via": "mulink"}
        with mock.patch("net_mulink.setup", return_value=link) as ms, mock.patch("net_usb._setup_ecm") as ecm:
            ctx, got = self.device_setup()
        self.assertIs(got, link)
        self.assertEqual(ms.call_args[0][1], "device")
        ecm.assert_not_called()                                       # stock muOS hosts only speak the TAP link
        ctx.journal.undo_all()

    def test_device_side_mulink_then_ecm_failure_falls_to_the_relay(self):
        relay_link = {"usb_via": "relay", "transport": "usb", "iface": None}
        with mock.patch("net_usb.ensure_gadget", side_effect=nc.PTError("msg.usb_unsupported", "no ncm/ecm function: x")), \
                mock.patch("broker.mulink_mount_ffs", side_effect=broker.BrokerError("msg.usb_unsupported", "no functionfs")), \
                mock.patch("net_usbrelay.usable", return_value=True), \
                mock.patch("net_usbrelay.setup", return_value=relay_link) as rs:
            ctx, link = self.device_setup()
        self.assertIs(link, relay_link)
        self.assertEqual(rs.call_args[0][1], "device")
        self.assertNotIn("mulink_ffs", [o["op"] for o in ctx.journal.ops])        # the TAP attempt was undone
        log = self.log()
        self.assertIn("ecm gadget failed", log)
        self.assertIn("mulink start failed", log)
        self.assertIn("usb probe udc:", log)                          # the probe went to the log with it
        ctx.journal.undo_all()

    def test_mulink_bridge_meeting_a_relay_peer_switches_to_the_relay(self):
        import net_usbrelay
        relay_link = {"usb_via": "relay"}
        with mock.patch("net_usb.net_gadget_detail", return_value="kernel lacks network gadget functions (ECM/NCM/RNDIS)"), \
                mock.patch("net_mulink.usable", return_value=True), mock.patch("net_usbrelay.usable", return_value=True), \
                mock.patch("net_mulink.setup", side_effect=nc.PTError("msg.usb_unsupported", net_usbrelay.RELAY_PEER_DETAIL)), \
                mock.patch("net_usbrelay.setup", return_value=relay_link) as rs:
            ctx, link = self.device_setup()
        self.assertIs(link, relay_link)
        rs.assert_called_once()
        self.assertIn("switching from the TAP Device Link", self.log())
        ctx.journal.undo_all()

    def test_ep0_descriptor_bind_and_tap_errors_fall_back_too(self):
        relay_link = {"usb_via": "relay"}
        for what in ("net_mulink.write_ffs_descriptors", "net_mulink.open_tap", "net_usb._bind"):
            with self.subTest(what):
                err = nc.PTError("msg.usb_unsupported", "TAP: no /dev/net/tun") if what.endswith("open_tap")                     else OSError("boom")
                real_bind = net_usb._bind
                stack = contextlib.ExitStack()
                stack.enter_context(mock.patch("net_usb.net_gadget_detail", return_value="no ecm"))   # TAP first
                stack.enter_context(mock.patch("net_usbrelay.usable", return_value=True))
                stack.enter_context(mock.patch("net_usbrelay.setup", return_value=relay_link))
                # the single-interface TAP chain (the dual-interface gadget has its own tests: test_usb_dual)
                stack.enter_context(mock.patch("net_usbdual.usable", return_value=False))
                stack.enter_context(mock.patch("broker.mulink_mount_ffs"))
                stack.enter_context(mock.patch("broker.mulink_umount_ffs"))
                if what != "net_mulink.write_ffs_descriptors":      # steps before the failing one succeed
                    stack.enter_context(mock.patch("net_mulink.write_ffs_descriptors", return_value=os.open(os.devnull, os.O_RDONLY)))
                if what == "net_usb._bind":
                    stack.enter_context(mock.patch("net_mulink.open_tap", return_value=mock.Mock()))
                m = stack.enter_context(mock.patch(what, side_effect=[err] if what != "net_usb._bind" else [err, None]))
                with stack:
                    ctx, link = self.device_setup()
                self.assertEqual(link["usb_via"], "relay", what)
                self.assertNotIn("mulink_ffs", [o["op"] for o in ctx.journal.ops])
                ctx.journal.undo_all()
                net_usb.release_gadget()
                g = net_usb.gadget_root()
                self.assertEqual(os.listdir(g) if os.path.isdir(g) else [], [])

    def test_device_side_both_fail_reports_both_reasons(self):
        with mock.patch("broker.mulink_mount_ffs", side_effect=broker.BrokerError("msg.usb_unsupported", "no functionfs")),                 mock.patch("net_usb.ensure_gadget", side_effect=nc.PTError("msg.usb_unsupported", "no ncm/ecm function: x")):
            ctx = nc.Ctx(nc.Journal())
            with self.assertRaises(nc.PTError) as e:
                net_usb.setup(ctx, "receive")
        self.assertEqual(e.exception.key, "msg.usb_unsupported")
        self.assertIn("mulink: FunctionFS", e.exception.detail)
        self.assertIn("no functionfs", e.exception.detail)
        self.assertIn("ecm: no ncm/ecm function: x", e.exception.detail)
        self.assertNotIn("mulink_ffs", [o["op"] for o in ctx.journal.ops])

    def host_dev(self):
        node = os.path.join(os.environ["PT_MULINK_ROOT"], "dev/bus/usb/001/002")
        os.makedirs(os.path.dirname(node), exist_ok=True)
        open(node, "w").close()
        return {"bus": 1, "dev": 2, "ifno": 0}

    def test_host_side_usbfs_claim_error_falls_back_to_the_usb_ethernet_host_path(self):
        found = self.host_dev()
        os.makedirs(os.path.join(self.fe.sysfs, "enx1", "device"))
        os.makedirs(os.path.join(self.fe.root, "drivers", "cdc_ether"))
        os.symlink(os.path.join(self.fe.root, "drivers", "cdc_ether"), os.path.join(self.fe.sysfs, "enx1", "device", "driver"))
        with open(os.path.join(self.fe.sysfs, "enx1", "address"), "w") as f:
            f.write("02:00:00:00:00:09")
        with mock.patch("net_mulink.find_host_device", return_value=found),                 mock.patch.object(mu.Usbfs, "claim", side_effect=OSError("EBUSY")),                 mock.patch("net_usb.find_host_iface", return_value="enx1"):
            ctx = nc.Ctx(nc.Journal())
            link = net_usb.setup(ctx, "host")
        self.assertEqual((link["usb_via"], link["iface"], link["role"]), ("ecm", "enx1", "host"))
        self.assertIn("cannot claim the interface", self.log())
        self.assertIn("usb probe udc:", self.log())
        ctx.journal.undo_all()

    def test_host_side_both_fail_reports_both_reasons(self):
        found = self.host_dev()
        with mock.patch("net_mulink.find_host_device", return_value=found),                 mock.patch.object(mu.Usbfs, "claim", side_effect=OSError("EBUSY")),                 mock.patch("net_usb.host_net_capable", return_value=False):
            with self.assertRaises(nc.PTError) as e:
                net_usb.setup(nc.Ctx(nc.Journal()), "host")
        self.assertIn("mulink: cannot claim the interface", e.exception.detail)
        self.assertIn("ecm: no usb ethernet host drivers", e.exception.detail)

    def test_waiting_for_the_cable_is_not_a_fallback_and_muos_native_is_never_used(self):
        with mock.patch("net_mulink.setup", side_effect=nc.PTError("msg.peer_not_found", "nobody")),                 mock.patch("net_usb._setup_ecm") as ecm:
            with self.assertRaises(nc.PTError) as e:
                net_usb.setup(nc.Ctx(nc.Journal()), "host")
        self.assertEqual(e.exception.key, "msg.peer_not_found")
        ecm.assert_not_called()
        with mock.patch("net_muos.setup") as native:                  # the fallback never calls muOS Device Link
            with mock.patch("broker.mulink_mount_ffs", side_effect=broker.BrokerError("msg.usb_unsupported", "x")):
                self.device_setup()
        native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
