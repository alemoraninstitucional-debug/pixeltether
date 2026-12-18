"""muOS Device Link: USB Direct through the firmware's own link (fake muOS tree, fake usblink0)."""
import os
import signal
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import broker  # noqa: E402
import net_common as nc  # noqa: E402
import net_muos  # noqa: E402
import net_usb  # noqa: E402
from fakes import FakeEnv, free_port, read_status_of, spawn_linkd, wait_for  # noqa: E402
from test_ptctl_cli import call  # noqa: E402


def make_tree(root, usb_cable="1", **status):
    """A fake muOS tree under `root`; status=None for the file's absence."""
    d = os.path.join(root, "run/muos/network")
    os.makedirs(d, exist_ok=True)
    os.makedirs(os.path.join(root, "opt/muos/config/settings/network"), exist_ok=True)
    if usb_cable is not None:
        with open(os.path.join(root, "opt/muos/config/settings/network/usb_cable"), "w") as f:
            f.write(usb_cable + "\n")
    if status:
        with open(os.path.join(d, "link"), "w") as f:
            f.write("".join("%s=%s\n" % kv for kv in status.items()))


class Rec:
    def __init__(self):
        self.calls = []

    def set(self, **kw):
        self.calls.append(kw)

    def flush(self, force=False):
        pass


class FakeEcho:
    iface = None
    opened = None

    def __init__(self):
        import socket
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.seen = set()

    def serve(self, t):
        pass

    def probe(self, ip, t):
        return None

    def open(self, ip):
        self.opened = ip


class MuosBase(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply(PT_USB_TIMEOUT="1.5", PT_FIRMWARE="muos")
        self.root = os.path.join(self.fe.root, "muos")
        os.makedirs(self.root)
        os.environ["PT_MUOS_ROOT"] = self.root
        self.addCleanup(os.environ.pop, "PT_MUOS_ROOT", None)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
        self.fe.cleanup()

    def usblink(self, addr="169.254.7.1/24", iface="usblink0"):
        os.makedirs(os.path.join(self.fe.sysfs, iface), exist_ok=True)
        with open(self.fe.ip_state, "a") as f:
            f.write("%s %s\n" % (iface, addr))

    def ctx(self):
        self.rec, self.echo = Rec(), FakeEcho()
        self.addCleanup(self.echo.sock.close)
        return nc.Ctx(nc.Journal(), status=self.rec, echo=self.echo)


class DetectionTests(MuosBase):
    def test_not_muos(self):
        make_tree(self.root, "1", status="waiting", cable="waiting")
        with mock.patch.dict(os.environ, {"PT_FIRMWARE": "arkos"}):
            self.assertEqual(net_muos.caps(), {"available": False, "enabled": False, "cable": None, "iface": None})

    def test_no_files(self):
        self.assertFalse(net_muos.caps()["available"])

    def test_caps_fields(self):
        make_tree(self.root, "1", status="waiting", cable="waiting", interface="usblink0")
        self.usblink()
        c = nc.detect_caps()
        self.assertEqual(c["usb_muos_link"], {"available": True, "enabled": True, "cable": "waiting", "iface": "usblink0"})
        self.assertEqual(c["usb_roles"]["how"], "muos-link")
        self.assertNotIn("msg.usb_unsupported", c["notes"])

    def test_setting_only_and_disabled(self):
        make_tree(self.root, "0")
        c = net_muos.caps()
        self.assertEqual((c["available"], c["enabled"], c["cable"], c["iface"]), (True, False, None, None))
        self.assertEqual(net_usb.usb_roles()["how"], "muos-link")

    def test_status_file_only(self):
        make_tree(self.root, None, cable="off")
        c = net_muos.caps()
        self.assertEqual((c["available"], c["enabled"], c["cable"]), (True, False, "off"))


class SetupTests(MuosBase):
    def test_disabled(self):
        make_tree(self.root, "0", cable="off")
        with self.assertRaises(nc.PTError) as e:
            net_muos.setup(self.ctx())
        self.assertEqual(e.exception.key, "msg.muos_link_disabled")

    def test_unsupported_and_failed(self):
        make_tree(self.root, "1", status="absent", cable="unsupported")
        with self.assertRaises(nc.PTError) as e:
            net_muos.setup(self.ctx())
        self.assertEqual(e.exception.key, "msg.muos_link_unsupported")
        make_tree(self.root, "1", status="absent", cable="failed")
        with self.assertRaises(nc.PTError) as e:
            net_muos.setup(self.ctx())
        self.assertEqual(e.exception.key, "msg.muos_link_failed")

    def test_waiting_reports_waiting_usb(self):
        make_tree(self.root, "1", status="waiting", cable="waiting", interface="usblink0")
        self.usblink()
        ctx = self.ctx()
        with mock.patch.dict(os.environ, {"PT_USB_TIMEOUT": "1"}):
            with self.assertRaises(nc.PTError) as e:
                net_muos.setup(ctx)
        self.assertEqual(e.exception.key, "msg.peer_not_found")
        self.assertIn("waiting_usb", [c.get("state") for c in self.rec.calls])

    def test_connected_uses_status_addresses(self):
        make_tree(self.root, "1", status="paired", cable="host", interface="usblink0",
                  address="169.254.7.1", peer_address="169.254.7.2")
        self.usblink()
        before = open(os.path.join(self.root, "opt/muos/config/settings/network/usb_cable")).read()
        ctx = self.ctx()
        link = net_muos.setup(ctx)
        self.assertEqual((link["transport"], link["iface"], link["local_ip"], link["peer_ip"], link["usb_via"]),
                         ("usb", "usblink0", "169.254.7.1", "169.254.7.2", "muos-link"))
        self.assertIn(link["role"], ("host", "guest"))
        self.assertEqual(ctx.journal.ops, [])                   # nothing of ours to undo: no gadget, no address
        self.assertEqual(open(os.path.join(self.root, "opt/muos/config/settings/network/usb_cable")).read(), before)
        with open(self.fe.ip_state) as f:                       # no fixed 192.168.78.x was added
            self.assertNotIn("192.168.78", f.read())
        self.assertEqual(os.listdir(os.path.join(self.fe.configfs, "usb_gadget")), [])    # gadget untouched

    def test_other_interface_named_in_status_file(self):
        make_tree(self.root, "1", status="paired", cable="device", interface="eth1",
                  address="169.254.9.2", peer_address="169.254.9.1")
        self.usblink("169.254.9.2/24", "eth1")
        link = net_muos.setup(self.ctx())
        self.assertEqual((link["iface"], link["peer_ip"]), ("eth1", "169.254.9.1"))

    def test_address_not_on_interface_keeps_waiting(self):
        make_tree(self.root, "1", status="paired", cable="host", interface="usblink0",
                  address="169.254.7.1", peer_address="169.254.7.2")
        os.makedirs(os.path.join(self.fe.sysfs, "usblink0"), exist_ok=True)     # no address on it
        with mock.patch.dict(os.environ, {"PT_USB_TIMEOUT": "1"}):
            with self.assertRaises(nc.PTError) as e:
                net_muos.setup(self.ctx())
        self.assertEqual(e.exception.key, "msg.peer_not_found")

    def test_discovery_only_on_link_interface(self):
        make_tree(self.root, "1", status="paired", cable="host", interface="usblink0", address="169.254.7.1")
        self.usblink()
        bound = []
        real = nc.bind_device
        envs = {"PT_MUOS_BIND": "127.0.0.1", "PT_LAN_BIND": "127.0.0.1", "PT_LAN_BROADCAST": "127.0.0.2",
                "PT_LAN_TIMEOUT": "1.5", "PT_BEACON_PERIOD": "0.3", "PT_PORT_BEACON": str(free_port()),
                "PT_PORT_DIAG": str(free_port())}
        import socket
        peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        peer.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        peer.bind(("127.0.0.2", int(envs["PT_PORT_BEACON"])))
        self.addCleanup(peer.close)
        import json
        import threading
        stop = threading.Event()

        def beacons():
            msg = json.dumps({"app": "pixeltether", "v": "0.8", "name": "other", "nonce": "zz", "ip": "127.0.0.2"}).encode()
            while not stop.is_set():
                peer.sendto(msg, ("127.0.0.1", int(envs["PT_PORT_BEACON"])))
                time.sleep(0.1)

        t = threading.Thread(target=beacons, daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(stop.set)

        def spy(sock, iface):
            bound.append(iface)
            return real(sock, iface)
        with mock.patch.dict(os.environ, envs), mock.patch("net_common.bind_device", side_effect=spy):
            with self.assertRaises(nc.PTError) as e:          # 127.0.0.2 is not link-local: ignored
                net_muos.setup(self.ctx())
            self.assertEqual(e.exception.key, "msg.peer_not_found")
        self.assertTrue(bound and set(bound) == {"usblink0"})

    def test_discovery_accepts_peer_on_link_network(self):
        # same as above, but the accepted network is widened for the test so the loopback peer counts
        import json
        import socket
        import threading
        make_tree(self.root, "1", status="paired", cable="host", interface="usblink0", address="169.254.7.1")
        self.usblink()
        bport, dport = free_port(), free_port()
        envs = {"PT_MUOS_BIND": "127.0.0.1", "PT_LAN_BIND": "127.0.0.1", "PT_LAN_BROADCAST": "127.0.0.2",
                "PT_LAN_TIMEOUT": "4", "PT_BEACON_PERIOD": "0.3", "PT_PORT_BEACON": str(bport),
                "PT_PORT_DIAG": str(dport), "PT_MUOS_NET": "127.0.0.0/8"}
        peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        peer.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        peer.bind(("127.0.0.2", bport))
        echo = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)       # a minimal echo peer on the diag port
        echo.bind(("127.0.0.2", dport))
        echo.settimeout(0.2)
        stop = threading.Event()

        def run():
            msg = json.dumps({"app": "pixeltether", "v": "0.8", "name": "other", "nonce": "zz", "ip": "127.0.0.2"}).encode()
            while not stop.is_set():
                peer.sendto(msg, ("127.0.0.1", bport))
                try:
                    data, addr = echo.recvfrom(512)
                    echo.sendto(data, addr)
                except OSError:
                    pass
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.addCleanup(peer.close)
        self.addCleanup(echo.close)
        self.addCleanup(t.join, 2)
        self.addCleanup(stop.set)
        ctx = self.ctx()
        ctx.echo = mock.Mock(sock=socket.socket(socket.AF_INET, socket.SOCK_DGRAM), seen=set())
        ctx.echo.probe.return_value = 0.001
        self.addCleanup(ctx.echo.sock.close)
        with mock.patch.dict(os.environ, envs):
            link = net_muos.setup(ctx)
        self.assertEqual((link["transport"], link["iface"], link["peer_ip"], link["usb_via"]),
                         ("usb", "usblink0", "127.0.0.2", "muos-link"))
        self.assertEqual(ctx.echo.iface, "usblink0")


class StatusFileFormat(MuosBase):
    """The confirmed /run/muos/network/link format: plain key=value lines, in this order."""

    def write(self, text):
        d = os.path.join(self.root, "run/muos/network")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "link"), "w") as f:
            f.write(text)

    def test_full_stock_file(self):
        make_tree(self.root, "1")
        self.write("status=paired\ncable=host\ninterface=usblink0\nmac=02:00:00:00:00:01\n"
                   "peer_mac=02:00:00:00:00:02\naddress=169.254.159.1\npeer_address=169.254.159.2\n")
        v = net_muos.status_values()
        self.assertEqual(list(v), ["status", "cable", "interface", "mac", "peer_mac", "address", "peer_address"])
        self.assertEqual((net_muos.link_status(), net_muos.cable_status(), net_muos.link_iface()),
                         ("paired", "host", "usblink0"))

    def test_every_status_and_cable_value(self):
        make_tree(self.root, "1")
        for st in ("paired", "waiting", "unplugged", "absent"):
            self.write("status=%s\ncable=waiting\ninterface=-\nmac=02:00:00:00:00:01\n" % st)
            self.assertEqual(net_muos.link_status(), st)
        for cable in ("unsupported", "off", "waiting", "device", "host", "failed"):
            self.write("status=absent\ncable=%s\ninterface=-\nmac=02:00:00:00:00:01\n" % cable)
            self.assertEqual(net_muos.cable_status(), cable)
        self.write("status=bogus\ncable=bogus\n")
        self.assertEqual((net_muos.link_status(), net_muos.cable_status()), (None, None))

    def test_dash_interface_means_no_carrier(self):
        make_tree(self.root, "1")
        self.write("status=absent\ncable=waiting\ninterface=-\nmac=02:00:00:00:00:01\n")
        self.assertEqual(net_muos.link_iface(), "usblink0")                 # never the literal "-"
        self.assertIsNone(net_muos.caps()["iface"])                         # and no interface yet
        self.assertEqual(net_muos.caps()["cable"], "waiting")

    def test_unplugged_or_absent_keeps_waiting_even_with_a_stale_cable_value(self):
        make_tree(self.root, "1")
        self.usblink()
        for st in ("unplugged", "absent", "waiting"):
            self.write("status=%s\ncable=host\ninterface=usblink0\nmac=02:00:00:00:00:01\n"
                       "address=169.254.7.1\npeer_address=169.254.7.2\n" % st)
            with mock.patch.dict(os.environ, {"PT_USB_TIMEOUT": "0.6"}):
                with self.assertRaises(nc.PTError) as e:
                    net_muos.setup(self.ctx())
            self.assertEqual(e.exception.key, "msg.peer_not_found", st)
        self.assertFalse(net_muos.alive("usblink0"))

    def test_no_peer_keys_before_a_peer_was_seen(self):
        make_tree(self.root, "1")
        self.write("status=waiting\ncable=device\ninterface=usblink0\nmac=02:00:00:00:00:01\n")
        self.assertNotIn("peer_address", net_muos.status_values())
        self.assertEqual(net_muos.cable_status(), "device")


class ValidatorTests(MuosBase):
    def test_link_local_only_on_the_link_interface(self):
        make_tree(self.root, "1", status="paired", cable="host", interface="usblink0")
        self.usblink()
        self.assertIn("169.254.7.2", broker.route_get("169.254.7.2", "usblink0"))
        for iface in ("wlan0", "eth0"):
            with self.assertRaises(broker.BrokerError):
                broker.route_get("169.254.7.2", iface)
        with self.assertRaises(broker.BrokerError):
            broker.route_get("169.254.7.2")                    # no interface: not widened
        with self.assertRaises(broker.BrokerError):
            broker.v_ipv4("169.254.7.2")
        with self.assertRaises(broker.BrokerError):
            broker.v_cidr("169.254.7.1/24")                    # never configured by us
        with self.assertRaises(broker.BrokerError):
            broker.route_get("10.1.1.1", "usblink0")           # only link-local on that interface

    def test_validate_route(self):
        make_tree(self.root, "1", status="paired", cable="host", interface="usblink0")
        self.usblink()
        nc.validate_route("usblink0", "169.254.7.1", "169.254.7.2")
        with self.assertRaises(nc.PTError):
            nc.validate_route("wlan0", "169.254.7.1", "169.254.7.2")


class CliTests(MuosBase):
    def test_disabled_never_touches_anything(self):
        make_tree(self.root, "0", cable="off")
        d, code = call("usb", "start", "--role", "muos-link")
        self.assertEqual((d["error"], code), ("msg.muos_link_disabled", 1))
        self.assertFalse(os.path.exists(os.path.join(self.fe.configfs, "usb_gadget", "pixeltether")))
        self.assertEqual(open(os.path.join(self.root, "opt/muos/config/settings/network/usb_cable")).read(), "0\n")

    def test_unsupported(self):
        make_tree(self.root, "1", status="absent", cable="unsupported")
        d, _ = call("usb", "start", "--role", "muos-link")
        self.assertEqual(d["error"], "msg.muos_link_unsupported")

    def test_other_roles_refused_while_link_owns_usb(self):
        make_tree(self.root, "1", status="waiting", cable="waiting")
        for role in ("auto", "receive", "transmit", "host", "device"):
            d, code = call("usb", "start", "--role", role)
            self.assertEqual((d["error"], code), ("msg.muos_link_active", 1), role)
        for fn in (net_usb.ensure_gadget, ):
            with self.assertRaises(nc.PTError) as e:
                fn()
            self.assertEqual(e.exception.key, "msg.muos_link_active")
        self.assertEqual(os.listdir(os.path.join(self.fe.configfs, "usb_gadget")), [])

    def test_gadget_named_mulink_means_owned(self):
        make_tree(self.root, "0", cable="off")
        os.makedirs(os.path.join(self.fe.configfs, "usb_gadget", "mulink"))
        d, _ = call("usb", "start", "--role", "receive")
        self.assertEqual(d["error"], "msg.muos_link_active")

    def test_not_owned_when_disabled_and_idle(self):
        make_tree(self.root, "0", cable="off")
        self.assertFalse(net_muos.owns_usb())

    def test_not_muos_unaffected(self):
        make_tree(self.root, "1", cable="waiting", status="waiting")
        with mock.patch.dict(os.environ, {"PT_FIRMWARE": "arkos"}):
            self.assertFalse(net_muos.owns_usb())


class TwoConsoles(MuosBase):
    """Two linkd instances, each with its own fake muOS tree and usblink0; cores read the session IPs."""

    def inst(self, name, me, other, lo_me, lo_other):
        d = os.path.join(self.fe.root, name)
        root = os.path.join(d, "muos")
        os.makedirs(os.path.join(d, "net", "usblink0"))
        make_tree(root, "1", status="paired", cable="host" if name == "a" else "device", interface="usblink0",
                  address=me, peer_address=other)
        ipst = os.path.join(d, "ipstate")
        with open(ipst, "w") as f:
            f.write("usblink0 %s/24\n" % me)
        e = self.fe.env(PT_STATE_DIR=d, PIXELTETHER_STATUS=os.path.join(d, "status.json"), PT_MUOS_ROOT=root,
                        PT_SYSFS_NET=os.path.join(d, "net"), FAKE_IP_STATE=ipst, PT_PORT_DIAG=self.diag,
                        PT_MUOS_BIND=lo_me, PT_TEST_ECHO_BIND=lo_me, PT_TEST_PEER_IP=lo_other,
                        PT_PROBE_INTERVAL="0.2", PT_PEER_TIMEOUT="2", PT_NO_PAIR="1")
        p = spawn_linkd(e, {"transport": "usb", "action": "start", "role": "muos-link"}, d)
        self.procs.append(p)
        return e, p

    def test_session_has_link_local_ips(self):
        self.diag = str(free_port())
        a, pa = self.inst("a", "169.254.7.1", "169.254.7.2", "127.0.0.1", "127.0.0.2")
        b, pb = self.inst("b", "169.254.7.2", "169.254.7.1", "127.0.0.2", "127.0.0.1")
        self.assertTrue(wait_for(lambda: read_status_of(a).get("state") == "connected", 12))
        self.assertTrue(wait_for(lambda: read_status_of(b).get("state") == "connected", 12))
        sa, sb = read_status_of(a), read_status_of(b)
        self.assertEqual((sa["transport"], sa["usb_via"], sa["iface"]), ("usb", "muos-link", "usblink0"))
        self.assertEqual((sa["local_ip"], sa["peer_ip"]), ("169.254.7.1", "169.254.7.2"))
        self.assertEqual((sb["local_ip"], sb["peer_ip"]), ("169.254.7.2", "169.254.7.1"))
        self.assertEqual(sorted([sa["role"], sb["role"]]), ["guest", "host"])
        for p in (pa, pb):
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(15), 0)


if __name__ == "__main__":
    unittest.main()
