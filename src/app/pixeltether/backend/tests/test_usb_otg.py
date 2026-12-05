"""OTG adapter cable (the recommended option): `usb start --role otg` never asks who has the adapter;
the ID pin (usb_role / extcon USB-HOST / typec / a device on the bus) decides, linkd follows it while
waiting, and no role is forced while the controller is in otg/auto mode. Fake sysfs only."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_usb  # noqa: E402
from fakes import wait_for  # noqa: E402
from test_ptctl_cli import CliBase, call  # noqa: E402
from test_usb_hotplug import SysMixin  # noqa: E402


class IdPin(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()

    def bus_device(self, name, removable="removable", cls="00", vp=("1d6b", "0110")):
        self.put("bus/usb/devices/%s/idVendor" % name, vp[0] + "\n")
        self.put("bus/usb/devices/%s/idProduct" % name, vp[1] + "\n")
        self.put("bus/usb/devices/%s/removable" % name, removable + "\n")
        self.put("bus/usb/devices/%s/bDeviceClass" % name, cls + "\n")

    def test_signals(self):
        self.assertFalse(net_usb.id_pin_host()[0], "nothing: not host")
        self.role_file("none")
        self.assertFalse(net_usb.id_pin_host()[0])
        self.role_file("host")
        host, why = net_usb.id_pin_host()
        self.assertTrue(host)
        self.assertIn("usb_role", why)
        self.role_file("device")
        self.put("class/extcon/extcon0/state", "USB=0\nUSB-HOST=1\n")
        self.assertIn("extcon extcon0 USB-HOST=1", net_usb.id_pin_host()[1])
        self.put("class/extcon/extcon0/state", "USB=0\nUSB-HOST=0\n")
        self.put("class/typec/port0/data_role", "[host] device\n")
        self.assertIn("typec port0", net_usb.id_pin_host()[1])
        self.put("class/typec/port0/data_role", "host [device]\n")
        self.assertFalse(net_usb.id_pin_host()[0])

    def test_bus_devices_but_not_built_in_ones(self):
        self.bus_device("1-1", removable="fixed", vp=("0bda", "c820"))     # the Flip's Wi-Fi on USB
        self.bus_device("1-2", cls="09", vp=("05e3", "0610"))              # a hub
        self.assertFalse(net_usb.id_pin_host()[0])
        self.bus_device("4-1")                                             # the 353V case: role None
        self.assertTrue(net_usb.id_pin_host()[0], "a 1d6b:0110 peer counts on any port")
        self.put("bus/usb/devices/4-1/idProduct", "9999\n")
        self.assertFalse(net_usb.id_pin_host()[0], "other devices NOT behind the OTG controller never count")
        self.put("bus/usb/devices/4-1/idProduct", "0110\n")
        orig = net_usb._on_otg_bus
        net_usb._on_otg_bus = lambda name: name.startswith("4-")          # 4-x = behind the OTG controller
        try:
            host, why = net_usb.id_pin_host()
            self.assertTrue(host)
            self.assertIn("4-1=1d6b:0110", why)
        finally:
            net_usb._on_otg_bus = orig

    def test_host_only_port_extcon_is_not_the_id_pin(self):
        # Flip / 353V field bug: extcon1 belongs to the host-only phy and always reads USB-HOST=1
        self.put("devices/platform/fe8a0000.usb2-phy/otg_mode", "otg\n")
        self.put("devices/platform/fe8b0000.usb2-phy/otg_mode", "UNKNOWN\n")
        self.put("class/extcon/extcon1/name", "fe8b0000.usb2-phy\n")
        self.put("class/extcon/extcon1/state", "USB-HOST=1\nUSB_VBUS_EN=1\n")
        orig = net_usb.otg_owner_names
        net_usb.otg_owner_names = lambda: {"fe8a0000.usb2-phy", "fcc00000.dwc3"}
        try:
            self.assertFalse(net_usb.id_pin_host()[0])
        finally:
            net_usb.otg_owner_names = orig

    def test_flip_field_case_is_the_device(self):
        # Flip (Knulli) field log: extcon1 of the host-only phy fe8b0000 reads USB-HOST=1 forever and the
        # built-in USB Wi-Fi 2-1 = 0bda:b733 sits on the host-only controller (removable not "fixed").
        # Neither is the other console: this console must be the DEVICE.
        self.put("devices/platform/fe8a0000.usb2-phy/otg_mode", "otg\n")
        self.put("devices/platform/fe8b0000.usb2-phy/otg_mode", "UNKNOWN\n")
        self.put("class/extcon/extcon1/name", "fe8b0000.usb2-phy\n")
        self.put("class/extcon/extcon1/state", "USB-HOST=1\nUSB_VBUS_EN=1\n")
        self.bus_device("2-1", removable="unknown", vp=("0bda", "b733"))
        orig = net_usb.otg_owner_names
        net_usb.otg_owner_names = lambda: {"fe8a0000.usb2-phy", "fcc00000.dwc3"}
        try:
            host, why = net_usb.id_pin_host()
            self.assertFalse(host, why)
            self.assertEqual(net_usb.peer_bus_devices(net_usb.usb_bus_summary()["devices"]), [],
                             "attach detection uses the same filter")
            self.bus_device("4-1")                                         # the 353V gadget shows up
            self.assertTrue(net_usb.id_pin_host()[0], "a peer gadget id still counts")
            self.assertEqual([d[0] for d in net_usb.peer_bus_devices(net_usb.usb_bus_summary()["devices"])], ["4-1"])
        finally:
            net_usb.otg_owner_names = orig

    def test_wifi_dongle_on_the_otg_bus_is_not_a_peer(self):
        # R36S: the only data port is OTG and a USB Wi-Fi adapter sits in it
        self.bus_device("1-1", vp=("0bda", "8179"))
        self.put("bus/usb/devices/1-1/1-1:1.0/bInterfaceClass", "ff\n")
        os.makedirs(os.path.join(self.sys, "class/net/wlan0/wireless"))
        os.symlink(os.path.join(self.sys, "bus/usb/devices/1-1/1-1:1.0"), os.path.join(self.sys, "class/net/wlan0/device"))
        self.bus_device("1-2", vp=("0e8d", "7612"))                        # another one, class e0, no netdev yet
        self.put("bus/usb/devices/1-2:1.0/bInterfaceClass", "e0\n")
        orig = net_usb._on_otg_bus
        net_usb._on_otg_bus = lambda name: name.startswith("1-")          # both behind the OTG controller
        try:
            self.assertEqual(net_usb.wireless_usb_devices(), {"1-1", "1-2"})
            host, why = net_usb.id_pin_host()
            self.assertFalse(host, why)
            self.assertEqual(net_usb.peer_bus_devices(net_usb.usb_bus_summary()["devices"]), [])
            self.assertEqual(sorted(d[0] for d in net_usb.otg_wifi_dongles()), ["1-1", "1-2"])
            a = net_usb.wifi_adapters()
            self.assertEqual([(x["iface"], x["usb_dev"], x["usb_id"]) for x in a], [("wlan0", "1-1", "0bda:8179")])
            self.bus_device("1-3")                                         # the other console (1d6b:0110) still counts
            self.assertTrue(net_usb.id_pin_host()[0])
        finally:
            net_usb._on_otg_bus = orig


class OtgFlow(SysMixin, CliBase):
    def setUp(self):
        CliBase.setUp(self)
        self.sys_setup()
        self.echo()
        self.fe.fake_udc(state="not attached")
        os.makedirs(os.path.join(self.fe.sysfs, "usb0"))
        self.gadget = os.path.join(self.fe.configfs, "usb_gadget", "pixeltether")

    def start(self):
        d, code = call("usb", "start", "--role", "otg")
        self.assertEqual(code, 0, d)

    def st(self):
        return nc.read_status()

    def test_no_cable_presents_the_gadget_without_forcing_a_role(self):
        role = self.role_file("none")                                      # controller in otg/auto mode
        self.start()
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.assertTrue(wait_for(lambda: os.path.isdir(self.gadget), 10))
        self.assertEqual(self.st()["usb_detected"], "device")
        self.assertEqual(self.read(role), "none", "never forced while otg/auto")
        d, code = call("usb", "start", "--role", "otg")                     # reselect: kept
        self.assertEqual((code, d.get("kept")), (0, True), d)
        call("disconnect")
        self.assertEqual(self.read(role), "none")

    def test_device_side_links_when_the_other_console_is_host(self):
        role = self.role_file("none")
        self.start()
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.put("class/extcon/extcon0/state", "USB=1\nUSB-HOST=0\n")      # the adapter console powers us
        self.fe.fake_udc(state="configured")
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.assertEqual(self.st()["usb_detected"], "device")
        self.assertEqual(self.read(role), "none")
        call("disconnect")

    def test_id_pin_host_runs_the_host_side(self):
        role = self.role_file("host")                                      # the adapter is on this console
        self.start()
        self.assertTrue(wait_for(lambda: self.st().get("usb_detected") == "host", 10))
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.plug_host()                                                   # the other console's gadget
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.assertEqual(self.read(role), "host", "the ID pin's role, untouched")
        call("disconnect")
        self.assertEqual(self.read(role), "host")

    def test_switches_sides_while_waiting(self):
        role = self.role_file("none")
        self.start()
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.assertEqual(self.st()["usb_detected"], "device")
        self.put("class/usb_role/ff300000.usb-role-switch/role", "host\n")  # adapter plugged in here
        self.assertTrue(wait_for(lambda: self.st().get("usb_detected") == "host", 15))
        self.plug_host()
        self.assertTrue(wait_for(lambda: self.state() == "connected", 15))
        self.unplug_host()
        self.put("class/usb_role/ff300000.usb-role-switch/role", "none\n")  # adapter removed
        self.assertTrue(wait_for(lambda: self.st().get("usb_detected") == "device", 25))
        with open(os.path.join(nc.state_dir(), "linkd.log")) as f:
            log = f.read()
        self.assertIn("switching sides", log)
        call("disconnect")
        self.assertEqual(self.read(role), "none")

    def test_otg_to_otg_power_coming_in_never_stays_host(self):
        role = self.role_file("host")                                      # ID pin says host ...
        self.supply(1)                                                     # ... but power comes IN on the port
        d, code = call("usb", "start", "--role", "otg")                     # refused before becoming host
        self.assertEqual((code, d.get("error")), (1, "msg.usb_otg_to_otg"), d)
        self.assertEqual(self.read(role), "host", "no role forced (the ID pin's own role)")
        call("disconnect")

    def test_otg_host_while_waiting_power_appears(self):
        role = self.role_file("host")
        self.supply(0)
        self.start()
        self.assertTrue(wait_for(lambda: self.st().get("usb_detected") == "host", 10))
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.supply(1)                                                     # the other OTG port starts sourcing
        self.assertTrue(wait_for(lambda: call("status")[0].get("message") == "msg.usb_otg_to_otg", 15))
        call("disconnect")
        self.assertEqual(self.read(role), "host")

    def test_dc_charger_does_not_block_the_host_side(self):
        role = self.r36s(role="host", vbus=True, charger=1)               # R36S charging on its DC jack
        self.start()
        self.assertTrue(wait_for(lambda: self.state() == "waiting_usb", 10))
        self.assertEqual(self.st().get("usb_detected"), "host")
        self.assertNotEqual(self.st().get("message"), "msg.usb_otg_to_otg")
        call("disconnect")
        self.assertEqual(self.read(role), "host")


if __name__ == "__main__":
    unittest.main()
