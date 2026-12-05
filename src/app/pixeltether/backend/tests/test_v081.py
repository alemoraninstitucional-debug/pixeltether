"""v0.8.1 (field report RG353V dArkOS <-> RG35XX-H muOS, R36S forum question), all against fakes (local):
- the HOST sees the peer enumerate and vanish within 10 s, 3 times in 60 s: power-drop suspicion + hint;
- after a "usb link gone" while host, the side flip waits for the peer to come back (debounce);
- the "extcon ignored" line is logged once per session and again only when it changes;
- host-only OTG ports (RK3326 DWC2, no role detection): never the gadget role, forced host only through
  transmit, restored when VBUS / a device does not show up in time;
- R36S-family detection from the device tree (positives and negatives)."""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "fakes_fw"))
import board  # noqa: E402
import broker  # noqa: E402
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import net_usb  # noqa: E402
import ptlog  # noqa: E402
import usb_trees  # noqa: E402
from fakes import FakeEnv  # noqa: E402


class LogCase(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)
        self.logdir = tempfile.mkdtemp(dir=self.fe.root)
        p = mock.patch.dict(os.environ, {"PIXELTETHER_LOG_DIR": self.logdir})
        p.start()
        self.addCleanup(p.stop)
        ptlog._changed.clear()

    def lines(self, needle):
        try:
            with open(ptlog.log_path()) as f:
                return [ln for ln in f if needle in ln]
        except OSError:
            return []


class DropWatchTests(unittest.TestCase):
    def test_three_quick_drops_in_a_minute(self):
        w = net_usb.DropWatch()
        t = 100.0
        for i in range(2):
            w.up(t)
            self.assertFalse(w.gone(t + 4))
            t += 10
        w.up(t)
        self.assertTrue(w.gone(t + 3))             # third quick drop: the pattern
        w.up(t + 10)
        self.assertFalse(w.gone(t + 12), "reported once")
        self.assertEqual(w.count(t + 12), 4)

    def test_slow_drops_and_old_drops_do_not_count(self):
        w = net_usb.DropWatch()
        for t in (0.0, 30.0, 60.0):
            w.up(t)
            self.assertFalse(w.gone(t + 15))        # held for 15 s: not an enumerate-and-vanish
        for t in (100.0, 170.0, 240.0):             # quick, but more than 60 s apart
            w.up(t)
            self.assertFalse(w.gone(t + 2))
        self.assertEqual(w.count(242.0), 1)

    def test_gone_without_up_is_ignored(self):
        self.assertFalse(net_usb.DropWatch().gone(5.0))


class DaemonTests(LogCase):
    def daemon(self):
        d = linkd.Daemon({"transport": "usb", "role": "otg"})
        d.status.set(state="waiting_usb", usb_detected="host")
        return d

    def test_pattern_sets_the_hint_and_logs_the_suspicion_once(self):
        d = self.daemon()
        t = time.monotonic()
        for i in range(3):
            d.drops.up(t + i * 10, restart=True)
            d.note_drop(t + i * 10 + 3, "link lost 3 s after it came up")
        self.assertEqual(d.status.d["usb_hint"], "msg.usb_cable_drops")
        self.assertEqual(len(self.lines("power-drop suspicion (hypothesis, not measured)")), 1)
        d.reset_after_unplug(0)                    # the next round keeps the hint
        self.assertEqual(d.status.d["usb_hint"], "msg.usb_cable_drops")
        self.assertEqual(nc.read_status().get("usb_hint"), "msg.usb_cable_drops")

    def test_flip_waits_longer_right_after_a_link_gone(self):
        d = self.daemon()
        with mock.patch("net_usb.id_pin_host", return_value=(False, "nothing")):
            for _ in range(3):
                d.otg_watch()
            self.assertEqual(d.pending_role, "otg", "normal: 3 polls")
            d.pending_role, d.otg_host_lost = None, 0
            d.host_gone_at = time.monotonic()
            for i in range(4):
                d.otg_watch()
                self.assertIsNone(d.pending_role, "debounced after a link gone (poll %d)" % i)
            d.otg_watch()
            self.assertEqual(d.pending_role, "otg", "5 polls after a link gone")
        self.assertTrue(self.lines("no host signal for 5 s"))

    def test_wait_reenumerate(self):
        d = self.daemon()
        seq = iter([(False, "-"), (False, "-"), (True, "device(s) on the OTG bus: 1d6b:0110")])
        with mock.patch("net_usb.id_pin_host", side_effect=lambda: next(seq)), mock.patch("time.sleep"):
            self.assertTrue(d.wait_reenumerate())
        self.assertTrue(self.lines("back on the bus"))
        with mock.patch.dict(os.environ, {"PT_USB_REENUM_S": "0.2"}), \
                mock.patch("net_usb.id_pin_host", return_value=(False, "-")):
            self.assertFalse(d.wait_reenumerate())

    def test_run_usb_waits_after_a_host_link_is_lost(self):
        d = self.daemon()
        rounds = []

        def setup(ctx):
            rounds.append(1)
            if len(rounds) > 1:
                d.stop = True
                raise linkd.Cancelled()
            return {"role": "host", "transport": "usb"}

        def serve(link):
            d.unplugged = True
        with mock.patch.object(d, "setup", side_effect=setup), mock.patch.object(d, "serve", side_effect=serve), \
                mock.patch.object(d, "wait_reenumerate", return_value=True) as w:
            try:
                d.run_usb(nc.Ctx(d.journal))
            except linkd.Cancelled:
                pass
        w.assert_called_once()
        self.assertIsNotNone(d.host_gone_at)


class ExtconOnce(LogCase):
    def test_logged_once_then_on_change(self):
        env, _ = usb_trees.BUILDERS["miyoo_flip_knulli"](self.fe.root)
        with mock.patch.dict(os.environ, env):
            base = os.path.join(env["PT_SYS_ROOT"], "class/extcon/extcon8")
            os.makedirs(base)
            for f, v in (("name", "fe8b0000.usb2-phy\n"), ("state", "USB-HOST=1\n")):
                with open(os.path.join(base, f), "w") as fh:
                    fh.write(v)
            for _ in range(50):
                net_usb.id_pin_host()
            self.assertEqual(len(self.lines("extcon ignored for the ID pin")), 1)
            os.makedirs(os.path.join(env["PT_SYS_ROOT"], "class/extcon/extcon9"))
            with open(os.path.join(env["PT_SYS_ROOT"], "class/extcon/extcon9/name"), "w") as fh:
                fh.write("fe8b0000.usb2-phy\n")
            for _ in range(10):
                net_usb.id_pin_host()
            self.assertEqual(len(self.lines("extcon ignored for the ID pin")), 2, "again when the content changes")


class HostOnly(LogCase):
    def tree(self, name="r36s_dwc2"):
        env, exp = usb_trees.BUILDERS[name](self.fe.root)
        p = mock.patch.dict(os.environ, dict(env, PT_USB_HOST_POWER_S="0.6"))
        p.start()
        self.addCleanup(p.stop)
        return env, exp

    def reg(self, env, state):
        with open(os.path.join(env["PT_SYS_ROOT"], "class/regulator/regulator.1/state"), "w") as f:
            f.write(state + "\n")

    def test_detection(self):
        env, _ = self.tree()
        ho, why = net_usb.host_only_otg()
        self.assertTrue(ho, why)
        r = net_usb.usb_roles()
        self.assertTrue(r["host_only"])
        self.assertFalse(r["receive"])
        self.assertTrue(r["transmit"])

    def test_not_host_only_elsewhere(self):
        for name in ("r36s_rk3326", "miyoo_flip_knulli", "rk3566_mainline", "h700_musb", "rg353v_darkos"):
            fe = FakeEnv().apply()
            try:
                env, _ = usb_trees.BUILDERS[name](fe.root)
                with mock.patch.dict(os.environ, env):
                    self.assertFalse(net_usb.host_only_otg()[0], name)
                    self.assertFalse(net_usb.usb_roles().get("host_only"), name)
            finally:
                fe.cleanup()

    def test_id_pin_extcon_means_not_host_only(self):
        env, _ = self.tree()
        base = os.path.join(env["PT_SYS_ROOT"], "class/extcon/extcon0")
        os.makedirs(base)
        for f, v in (("name", "ff2c0000.syscon:usb2-phy@100\n"), ("state", "USB=0\nUSB-HOST=0\n")):
            with open(os.path.join(base, f), "w") as fh:
                fh.write(v)
        ho, why = net_usb.host_only_otg()
        self.assertFalse(ho)
        self.assertIn("extcon", why)

    def test_never_the_gadget_role(self):
        env, _ = self.tree()
        sw = net_usb.role_switch()
        for role in ("otg", "receive", "device"):
            ctx = nc.Ctx(nc.Journal())
            with self.assertRaises(nc.PTError) as e:
                net_usb.setup(ctx, role)
            self.assertEqual(e.exception.key, "msg.usb_host_only")
        with self.assertRaises(nc.PTError):
            net_usb.prepare_receive(nc.Ctx(nc.Journal()))
        self.assertEqual(broker.usb_role_read(sw[1]), "otg", "nothing written")
        j = nc.Journal()
        try:
            net_usb.power_off(j)
        except nc.PTError:
            pass
        self.assertNotEqual(broker.usb_role_read(sw[1]), "peripheral", "power-off never writes the gadget role")
        j.undo_all()

    def test_forced_host_restored_when_no_power_comes_up(self):
        env, _ = self.tree()
        sw = net_usb.role_switch()
        ctx = nc.Ctx(nc.Journal())
        t0 = time.monotonic()
        with self.assertRaises(nc.PTError) as e:
            net_usb.prepare_transmit(ctx)
        self.assertEqual(e.exception.key, "msg.usb_host_no_power")
        self.assertLess(time.monotonic() - t0, 5)
        self.assertEqual(broker.usb_role_read(sw[1]), "otg", "host role restored")
        self.assertTrue(self.lines("may not supply power on this firmware"))

    def test_forced_host_kept_when_vbus_comes_up_and_restored_on_disconnect(self):
        env, _ = self.tree()
        sw = net_usb.role_switch()
        ctx = nc.Ctx(nc.Journal())
        real = net_usb.vbus_out
        calls = []

        def vbus():
            calls.append(1)
            if len(calls) >= 2:
                self.reg(env, "enabled")         # the kernel turned VBUS on after the host role
            return real()
        with mock.patch("net_usb.vbus_out", side_effect=vbus):
            net_usb.prepare_transmit(ctx)
        self.assertEqual(broker.usb_role_read(sw[1]), "host")
        self.assertTrue(self.lines("VBUS is on"))
        ctx.journal.undo_all()
        self.assertEqual(broker.usb_role_read(sw[1]), "otg", "journaled and restored")


class Board(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)
        self.proc = os.path.join(self.fe.root, "proc")
        self.root = os.path.join(self.fe.root, "root")
        os.makedirs(os.path.join(self.proc, "device-tree"))
        os.makedirs(os.path.join(self.root, "boot"))
        p = mock.patch.dict(os.environ, {"PT_PROC_DIR": self.proc, "PT_DIAG_ROOT": self.root})
        p.start()
        self.addCleanup(p.stop)

    def dt(self, compat=(), model=None, dtbs=()):
        d = os.path.join(self.proc, "device-tree")
        for f in os.listdir(d):
            os.unlink(os.path.join(d, f))
        if compat:
            open(os.path.join(d, "compatible"), "wb").write(b"\0".join(c.encode() for c in compat) + b"\0")
        if model:
            open(os.path.join(d, "model"), "wb").write(model.encode() + b"\0")
        b = os.path.join(self.root, "boot")
        for f in os.listdir(b):
            os.unlink(os.path.join(b, f))
        for n in dtbs:
            open(os.path.join(b, n), "w").close()
        return board.r36s()

    def test_positives(self):
        for compat, model, dtbs in (
                (("gameconsole,r36s", "rockchip,rk3326"), "Game Console R36S", ()),
                (("gameconsole,r35s", "rockchip,rk3326"), None, ()),
                (("rockchip,rk3326",), "R36S", ()),
                (("rockchip,rk3326",), "R36H", ()),
                (("gameconsole,r36max", "rockchip,rk3326"), None, ()),
                (("rockchip,rk3326-evb", "rockchip,rk3326"), "Rockchip RK3326 board", ("rk3326-r36s-linux.dtb",))):
            ok, why = self.dt(compat, model, dtbs)
            self.assertTrue(ok, (compat, model, why))

    def test_negatives(self):
        for compat, model, dtbs in (
                (("anbernic,rg351mp", "rockchip,rk3326"), "Anbernic RG351MP", ("rk3326-r36s-linux.dtb",)),
                (("anbernic,rg351v", "rockchip,rk3326"), "Anbernic RG351V", ()),
                (("hardkernel,rk3326-odroid-go2", "rockchip,rk3326"), "ODROID-GO Advance", ()),
                (("hardkernel,rk3326-odroid-go3", "rockchip,rk3326"), "ODROID-GO Super", ()),
                (("powkiddy,rgb10", "rockchip,rk3326"), "Powkiddy RGB10", ()),
                (("rockchip,rk3326",), "Rockchip RK3326 board", ("rk3326-r36s-linux.dtb", "rk3326-rg351mp-linux.dtb")),
                (("anbernic,rg353v", "rockchip,rk3566"), "R36S", ()),           # an R3x word but not RK3326
                (("rockchip,rk3326",), "Generic handheld", ()),
                ((), None, ())):
            ok, why = self.dt(compat, model, dtbs)
            self.assertFalse(ok, (compat, model, why))

    def test_caps_block(self):
        self.dt(("gameconsole,r36s", "rockchip,rk3326"), "Game Console R36S")
        self.assertEqual(nc.detect_caps()["board"]["r36s"], True)


class PortType(unittest.TestCase):
    """board.legacy_port() / rk3326_legacy() from fake sysfs + device trees (read-only facts)."""

    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)
        self.proc = os.path.join(self.fe.root, "proc")
        os.makedirs(os.path.join(self.proc, "device-tree"))
        p = mock.patch.dict(os.environ, {"PT_PROC_DIR": self.proc, "PT_DIAG_ROOT": os.path.join(self.fe.root, "root")})
        p.start()
        self.addCleanup(p.stop)
        self.sys = board._sys("")

    def w(self, rel, data, base=None):
        path = os.path.join(base or self.sys, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())

    def dt(self, compat, model=None):
        self.w("device-tree/compatible", b"\0".join(c.encode() for c in compat) + b"\0", self.proc)
        if model:
            self.w("device-tree/model", model.encode() + b"\0", self.proc)

    def otg(self, drv="dwc2", dev="ff300000.usb"):
        d = os.path.join(self.sys, "bus/platform/drivers", drv)
        os.makedirs(d, exist_ok=True)
        os.makedirs(os.path.join(self.sys, "devices/platform", dev), exist_ok=True)
        os.symlink(os.path.join(self.sys, "devices/platform", dev), os.path.join(d, dev))
        self.w("bus/platform/drivers/%s/uevent" % drv, "")

    def test_r36s_legacy(self):
        self.dt(("gameconsole,r36s", "rockchip,rk3326"), "Game Console R36S")
        self.otg()
        lp = board.legacy_port()
        self.assertEqual(lp["port"], "legacy", lp)
        ok, label, why = board.rk3326_legacy()
        self.assertTrue(ok, why)
        self.assertEqual(label, "R36S family")
        info = board.info()
        self.assertTrue(info["rk3326_legacy"] and info["r36s"])
        self.assertEqual(info["port"], "legacy")

    def test_family_labels(self):
        for compat, model, label in (
                (("anbernic,rg351mp", "rockchip,rk3326"), "Anbernic RG351MP", "Anbernic RG351"),
                (("hardkernel,rk3326-odroid-go2", "rockchip,rk3326"), "ODROID-GO Advance", "ODROID-GO Advance / Super"),
                (("rockchip,rk3326",), "K36", "K36"),
                (("powkiddy,rgb20", "rockchip,rk3326"), None, "Powkiddy RGB10 / RGB20 / RK2020"),
                (("magicx,xu10", "rockchip,rk3326"), None, "MagicX XU10"),
                (("rockchip,rk3326",), "Generic handheld", "RK3326 handheld")):
            with self.subTest(label=label):
                for f in os.listdir(os.path.join(self.proc, "device-tree")):
                    os.unlink(os.path.join(self.proc, "device-tree", f))
                self.dt(compat, model)
                if not os.path.isdir(os.path.join(self.sys, "bus/platform/drivers/dwc2")):
                    self.otg()
                ok, got, why = board.rk3326_legacy()
                self.assertTrue(ok, why)
                self.assertEqual(got, label)

    def test_tcpc_driver_means_usb_c(self):
        self.dt(("rockchip,rk3326",), "Some RK3326 with PD")
        self.otg()
        self.w("bus/i2c/drivers/fusb302/uevent", "")
        os.makedirs(os.path.join(self.sys, "bus/i2c/drivers/fusb302/4-0022"))
        lp = board.legacy_port()
        self.assertEqual(lp["port"], "usb-c", lp)
        self.assertIn("fusb302", lp["why"])
        self.assertFalse(board.rk3326_legacy()[0])
        # an unbound driver (no device entry) proves nothing
        os.rmdir(os.path.join(self.sys, "bus/i2c/drivers/fusb302/4-0022"))
        self.assertEqual(board.legacy_port()["port"], "legacy")

    def test_dt_connector(self):
        self.dt(("rockchip,rk3326",), "Board")
        self.otg()
        self.w("device-tree/i2c@ff180000/fusb302@22/connector/compatible", b"usb-c-connector\0", self.proc)
        self.assertEqual(board.legacy_port()["port"], "usb-c")
        self.w("device-tree/i2c@ff180000/fusb302@22/connector/status", b"disabled\0", self.proc)
        self.assertEqual(board.legacy_port()["port"], "legacy")      # disabled node: not a USB-C port

    def test_typec_class(self):
        self.dt(("rockchip,rk3566",), "RG353V")
        self.otg("dwc3", "fcc00000.dwc3")
        os.makedirs(os.path.join(self.sys, "class/typec/port0"))
        self.assertEqual(board.legacy_port()["port"], "usb-c")
        self.assertFalse(board.rk3326_legacy()[0])

    def test_dwc3_id_pin(self):
        self.dt(("rockchip,rk3566",), "RG353V")
        self.otg("dwc3", "fcc00000.dwc3")
        self.w("class/extcon/extcon0/name", "usb2-phy")
        self.w("class/extcon/extcon0/state", "USB=0\nUSB-HOST=1\n")
        lp = board.legacy_port()
        self.assertEqual(lp["port"], "legacy")
        self.assertIn("ID-pin extcon", lp["why"])
        ok, _l, why = board.rk3326_legacy()
        self.assertFalse(ok)                            # legacy wiring but not RK3326: no RK3326 warning
        self.assertIn("not RK3326", why)

    def test_unknown(self):
        self.dt(("rockchip,rk3326",), "R36S")
        self.assertEqual(board.legacy_port()["port"], "unknown")
        self.assertFalse(board.rk3326_legacy()[0])
        self.assertTrue(board.info()["rk3326_legacy"])  # the R36S name alone still warns

    def test_host_only_refused_on_usb_c(self):
        fe = FakeEnv()
        env, _exp = usb_trees.r36s_dwc2(fe.root)
        self.addCleanup(fe.cleanup)
        with mock.patch.dict(os.environ, env):
            self.assertTrue(net_usb.host_only_otg()[0])
            drv = os.path.join(env["PT_SYS_ROOT"], "bus/i2c/drivers/husb311")
            os.makedirs(os.path.join(drv, "2-004e"))
            ho, why = net_usb.host_only_otg()
            self.assertFalse(ho)
            self.assertIn("USB-C", why)

    def test_probe_summary_and_report(self):
        fe = FakeEnv()
        env, _exp = usb_trees.r36s_dwc2(fe.root)
        self.addCleanup(fe.cleanup)
        with mock.patch.dict(os.environ, env):
            import usbprobe
            s = usbprobe.summary()
            self.assertEqual(s["port_type"], "legacy")
            self.assertIn("port type", usbprobe.report_text(s=s))


if __name__ == "__main__":
    unittest.main()
