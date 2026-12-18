"""linkd v0.7 on loopback: pairing, session secrets, protection hooks, profile, diag via the local RPC.
Simulation only (fake wpa/ip/iw, 127.0.0.x)."""
import contextlib
import json
import os
import signal
import stat
import sys
import time
import unittest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import ptctl  # noqa: E402
from fakes import EchoPeer, wait_for  # noqa: E402
from test_net_linkd import Base  # noqa: E402

FAKE_PROTECTION = '''
import os
LOG = os.environ["PT_PROT_LOG"]
def _w(x):
    with open(LOG, "a") as f:
        f.write(x + "\\n")
def apply(ctx):
    _w("apply")
    return {"applied": True, "suspended": ["rewind_enable", "run_ahead_enabled"], "refused": []}
def restore(ctx):
    _w("restore")
    return {"applied": False, "suspended": [], "refused": [], "restored": True}
'''


@contextlib.contextmanager
def at(env, **extra):
    keys = {"PT_STATE_DIR": env["PT_STATE_DIR"], "PIXELTETHER_STATUS": env["PIXELTETHER_STATUS"]}
    keys.update(extra)
    old = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def sess_path(env):
    return os.path.join(os.path.dirname(env["PIXELTETHER_STATUS"]), "session.json")


def sess(env):
    """session.json content or None."""
    try:
        with open(sess_path(env)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def rpc(env, cmd, args=None):
    with at(env):
        return linkd.rpc_call(cmd, args, timeout=8)


class PairBase(Base):
    def pair(self, **extra):
        a = self.inst("a", PT_NO_PAIR="0", **extra)
        b = self.inst("b", PT_NO_PAIR="0", **extra)
        self.pa = self.start(a, local="127.0.0.1", peer="127.0.0.2", role="host")
        self.pb = self.start(b, local="127.0.0.2", peer="127.0.0.1", role="guest")
        self.a, self.b = a, b
        return a, b

    def pairing_ready(self, a, b):
        return wait_for(lambda: self.status(a).get("state") == "pairing" and self.status(b).get("state") == "pairing", 12)


class PairingTests(PairBase):
    def test_codes_match_and_connection_needs_both_confirmations(self):
        a, b = self.pair()
        self.assertTrue(self.pairing_ready(a, b))
        sa, sb = self.status(a), self.status(b)
        self.assertRegex(sa["pair_code"], r"^\d{4}$")
        self.assertEqual(sa["pair_code"], sb["pair_code"])
        self.assertEqual(sa["pair"]["code"], sa["pair_code"])
        self.assertEqual((sa["pair"]["state"], sa["pair"]["authenticated"], sa["pair"]["local_confirmed"]),
                         ("pending", False, False))
        self.assertIsNone(sess(a))                             # no key before mutual confirmation
        self.assertFalse(sa["paired"])
        self.assertIsInstance(sa["pair"]["seconds_left"], int)
        # only A confirms: nobody is connected, cores must not start
        self.assertIsNone(rpc(a, "pair.confirm")["error"])
        time.sleep(1.5)
        self.assertEqual(self.status(a)["state"], "pairing")
        self.assertTrue(self.status(a)["pair"]["local_confirmed"])
        self.assertEqual(self.status(b)["state"], "pairing")
        self.assertIsNone(sess(a))
        rpc(b, "pair.confirm")
        self.assertTrue(self.wait_state(a, "connected", 12))
        self.assertTrue(self.wait_state(b, "connected", 12))
        self.assertTrue(wait_for(lambda: sess(a) and sess(b), 5))
        sa, sb, ka, kb = self.status(a), self.status(b), sess(a), sess(b)
        self.assertEqual(ka, kb)
        self.assertEqual(set(ka), {"session_id", "session_key"})
        self.assertRegex(ka["session_key"], r"^[0-9a-f]{64}$")
        self.assertRegex(ka["session_id"], r"^[0-9a-f]{16}$")
        self.assertIsNone(sa["pair_code"])
        self.assertTrue(sa["paired"])
        # secrets are NOT in status.json (world-readable) -- neither key nor id
        raw = open(a["PIXELTETHER_STATUS"]).read()
        self.assertNotIn(ka["session_key"], raw)
        self.assertNotIn(ka["session_id"], raw)
        self.assertNotIn("session_key", json.loads(raw))
        # session.json: 0600, owned by the launching uid, one line
        st = os.stat(sess_path(a))
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        # launching uid: under sudo (CI runs the suite with sudo) the app hands the file to the invoking user
        want = {os.geteuid()} | ({int(os.environ["SUDO_UID"])} if os.geteuid() == 0 and os.environ.get("SUDO_UID") else set())
        self.assertIn(st.st_uid, want)
        self.assertEqual(len(open(sess_path(a)).read().splitlines()), 1)
        self.assertFalse([n for n in os.listdir(a["_dir"]) if "session.json.tmp" in n])
        self.assertEqual(stat.S_IMODE(os.stat(a["PIXELTETHER_STATUS"]).st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(a["PIXELTETHER_STATUS"])).st_mode), 0o755)
        # ptctl never prints the key; the daemon log never contains it
        with at(a):
            import io
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ptctl.main(["status", "--json"])
        self.assertNotIn(ka["session_key"], out.getvalue())
        with open(os.path.join(a["_dir"], "linkd.out")) as f:
            self.assertNotIn(ka["session_key"], f.read())
        # disconnect removes the key on every path
        self.assertEqual(self.stop(self.pa), 0)
        sa2 = self.status(a)
        self.assertEqual(sa2["state"], "idle")
        self.assertIsNone(sess(a))                              # removed on disconnect
        self.assertFalse(sa2["paired"])
        self.assertEqual(sa2["pair"]["state"], "none")

    def test_new_key_for_every_connection(self):
        keys = []
        for _ in range(2):
            self.setUp()
            a, b = self.pair()
            self.assertTrue(self.pairing_ready(a, b))
            rpc(a, "pair.confirm")
            rpc(b, "pair.confirm")
            self.assertTrue(self.wait_state(a, "connected", 12))
            self.assertTrue(wait_for(lambda: sess(a), 5))
            keys.append(sess(a)["session_key"])
            self.tearDown()
        self.assertNotEqual(keys[0], keys[1])

    def test_reject_ends_both_sides_without_a_key(self):
        a, b = self.pair()
        self.assertTrue(self.pairing_ready(a, b))
        rpc(a, "pair.reject")
        self.assertTrue(wait_for(lambda: self.pa.poll() is not None and self.pb.poll() is not None, 12))
        for env in (a, b):
            st = self.status(env)
            self.assertEqual((st["state"], st["message"]), ("error", "msg.pair_rejected"))
            self.assertIsNone(sess(env))

    def test_unconfirmed_pairing_times_out(self):
        a, b = self.pair(PT_PAIR_TIMEOUT="2")
        self.assertTrue(wait_for(lambda: self.status(a).get("message") == "msg.pair_timeout", 15))
        self.assertTrue(wait_for(lambda: self.pa.poll() is not None, 10))
        self.assertIsNone(sess(a))

    def test_peer_without_pairing_is_a_version_mismatch(self):
        peer = EchoPeer("127.0.0.2", int(self.port))            # a v0.6 console: echo only
        self.peers.append(peer)
        env = self.inst("a", PT_NO_PAIR="0", PT_PAIR_VERSION_WAIT="1")
        p = self.start(env)
        self.assertTrue(wait_for(lambda: self.status(env).get("message") == "msg.version_mismatch", 12))
        self.assertTrue(wait_for(lambda: p.poll() is not None, 10))
        self.assertNotEqual(self.status(env)["state"], "connected")

    def test_no_commands_accepted_from_the_network(self):
        """Datagrams to the control port can only ever feed the pairing state machine."""
        import socket
        a, b = self.pair()
        self.assertTrue(self.pairing_ready(a, b))
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.2", 0))
        for payload in (b"PTC7" + b'{"t":"c","m":"' + b"0" * 32 + b'"}', b'{"cmd":"profile.set"}', b"PTD1" * 4,
                        b"PTC7" + b'{"cmd":"pair.confirm"}'):
            s.sendto(payload, ("127.0.0.1", int(self.port)))
        s.close()
        time.sleep(1)
        # a bogus confirm may fail the pairing, but nothing was confirmed on our behalf
        self.assertNotEqual(self.status(a)["state"], "connected")
        self.assertFalse(self.status(a)["pair"]["local_confirmed"])


class SessionServiceTests(Base):
    def start_connected(self, env, **req):
        self.peers.append(EchoPeer("127.0.0.2", int(self.port)))
        p = self.start(env, **req)
        self.assertTrue(self.wait_state(env, "connected", 10))
        return p

    def test_rpc_is_a_closed_list(self):
        env = self.inst("a")
        self.start_connected(env)
        self.assertEqual(rpc(env, "bogus")["error"], "msg.bad_args")
        self.assertEqual(rpc(env, "profile.set", {"profile": "../../x"})["error"], "msg.bad_args")
        self.assertEqual(rpc(env, "pair.confirm")["error"], "msg.not_connected")
        self.assertEqual(rpc(env, "diag.start", {"count": 0})["error"], "msg.bad_args")

    def test_stale_session_file_removed_at_linkd_start(self):
        env = self.inst("a")
        with open(sess_path(env), "w") as f:
            f.write('{"session_id": "0123456789abcdef", "session_key": "%s"}\n' % ("cd" * 32))
        self.start(env)                                         # no peer: never connects
        self.assertTrue(wait_for(lambda: not os.path.exists(sess_path(env)), 5))

    def test_profile_set_works_without_game_marker(self):
        env = self.inst("a")
        self.start_connected(env)
        self.assertNotIn("error", rpc(env, "profile.set", {"profile": "normal"}))   # marker absent = allowed

    def test_rpc_without_daemon(self):
        env = self.inst("a")
        with at(env):
            with self.assertRaises(nc.PTError) as cm:
                linkd.rpc_call("profile.get")
        self.assertEqual(cm.exception.key, "msg.not_connected")

    def test_protection_hooks_on_connect_disconnect_and_start(self):
        env = self.inst("a")
        fake = os.path.join(env["_dir"], "fake_protection.py")
        with open(fake, "w") as f:
            f.write(FAKE_PROTECTION)
        log = os.path.join(env["_dir"], "prot.log")
        env.update(PT_PROTECTION_FAKE=fake, PT_PROT_LOG=log)
        lines = lambda: open(log).read().split() if os.path.exists(log) else []
        p = self.start_connected(env)
        self.assertEqual(lines(), ["restore", "apply"])              # crash recovery at start, then apply
        st = self.status(env)
        self.assertEqual(st["protection"], {"applied": True, "suspended": ["rewind_enable", "run_ahead_enabled"],
                                            "refused": []})
        self.assertEqual(self.stop(p), 0)
        self.assertEqual(lines(), ["restore", "apply", "restore"])
        self.assertEqual(self.status(env)["protection"]["applied"], False)

    def test_protection_restored_on_ptctl_disconnect_after_a_crash(self):
        env = self.inst("a")
        fake = os.path.join(env["_dir"], "fake_protection.py")
        with open(fake, "w") as f:
            f.write(FAKE_PROTECTION)
        log = os.path.join(env["_dir"], "prot.log")
        env.update(PT_PROTECTION_FAKE=fake, PT_PROT_LOG=log)
        p = self.start_connected(env)
        self.assertTrue(wait_for(lambda: sess(env), 5))
        key = sess(env)["session_key"]
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        p.send_signal(signal.SIGKILL)                                # daemon dies without cleaning up
        p.wait(5)
        self.assertEqual(open(log).read().split(), ["restore", "apply"])
        with at(env, PT_PROTECTION_FAKE=fake, PT_PROT_LOG=log):
            import io
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(ptctl.main(["status", "--json"]), 0)      # stale file: scrubbed, key not shown
            self.assertNotIn(key, out.getvalue())
            self.assertNotIn("session_key", nc.read_json(nc.status_path()))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ptctl.main(["disconnect", "--json"]), 0)
        # status already cleaned the dead session up (restore), disconnect restores again
        self.assertEqual(open(log).read().split(), ["restore", "apply", "restore", "restore"])
        st = self.status(env)
        self.assertIsNone(sess(env))                            # removed by ptctl disconnect

    def test_profile_applied_on_connect_switched_and_restored(self):
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"), exist_ok=True)
        self.fe.set_power_save("on")
        env = self.inst("a")
        p = self.start_connected(env, iface="wlan0")
        st = self.status(env)
        self.assertEqual((st["profile"], st["qos"]), ("low_latency", True))   # Optimized: default for Wi-Fi
        self.assertEqual(self.fe.power_save(), "off")                     # every Wi-Fi link: power saving off
        self.assertEqual(rpc(env, "profile.get"), {"profile": "low_latency", "pref": "low_latency",
                                                   "session_active": False})
        r = rpc(env, "profile.set", {"profile": "normal"})
        self.assertEqual((r["profile"], r["applied"], r["failed"]), ("normal", ["power_save"], []))
        self.assertEqual(self.fe.power_save(), "off")
        self.assertTrue(wait_for(lambda: self.status(env)["profile"] == "normal", 3))
        self.assertFalse(self.status(env)["qos"])
        r = rpc(env, "profile.set", {"profile": "turbo"})
        self.assertIn("power_save", r["applied"])
        self.assertIn("keepalive", r["applied"])
        self.assertTrue(r["experimental"])
        self.assertEqual(self.fe.power_save(), "off")
        # refused while a game session is active
        open(nc.spath("game_active") if False else os.path.join(env["_dir"], "game_active"), "w").close()
        self.assertEqual(rpc(env, "profile.set", {"profile": "low_latency"}), {"error": "msg.session_active"})
        self.assertEqual(rpc(env, "profile.get")["session_active"], True)
        self.assertEqual(self.fe.power_save(), "off")
        self.assertEqual(self.stop(p), 0)
        self.assertEqual(self.fe.power_save(), "on")                  # previous value restored on disconnect

    def test_profile_survives_stuck_driver_as_failed(self):
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"), exist_ok=True)
        self.fe.set_power_save("on")
        env = self.inst("a", FAKE_PS_STUCK="1")
        self.start_connected(env, iface="wlan0")
        r = rpc(env, "profile.set", {"profile": "turbo"})
        self.assertEqual((r["applied"], r["failed"]), (["keepalive"], ["power_save"]))
        r = rpc(env, "profile.set", {"profile": "auto"})                 # legacy name: Optimized
        self.assertEqual((r["profile"], r["failed"]), ("low_latency", ["power_save"]))   # every mode tries it now
        self.assertEqual(rpc(env, "profile.get")["pref"], "low_latency")

    def test_diag_through_rpc_with_progress_and_cancel(self):
        env = self.inst("a")
        self.start_connected(env)
        r = rpc(env, "diag.start", {"count": 200, "pattern": "cablelink"})
        self.assertTrue(r["started"])
        self.assertTrue(wait_for(lambda: rpc(env, "diag.status")["state"] == "done", 15))
        s = rpc(env, "diag.status")
        self.assertEqual((s["sent"], s["total"], s["result"]["loss_pct"]), (200, 200, 0.0))
        self.assertEqual(self.status(env)["state"], "connected")      # the session kept running meanwhile
        rpc(env, "diag.start", {"seconds": 30, "pattern": "input60"})
        self.assertEqual(rpc(env, "diag.start", {"count": 10})["error"], "msg.diag_busy")
        self.assertTrue(rpc(env, "diag.cancel")["cancelling"])
        self.assertTrue(wait_for(lambda: rpc(env, "diag.status")["state"] == "cancelled", 6))

    def test_diag_not_available_before_connected(self):
        env = self.inst("a")
        self.start(env)                                              # no echo peer: stays connecting
        time.sleep(1)
        self.assertEqual(rpc(env, "diag.start", {"count": 10})["error"], "msg.not_connected")

    def test_services_bound_to_session_address_not_wildcard(self):
        env = self.inst("a")
        p = self.start_connected(env)
        with open("/proc/net/udp") as f:
            udp = f.read()
        with open("/proc/net/tcp") as f:
            tcp = f.read()
        port_hex = "%04X" % int(self.port)
        rows = [l.split() for l in (udp + tcp).splitlines()[1:] if l.split()[1].endswith(":" + port_hex)]
        self.assertTrue(rows)
        self.assertFalse([r for r in rows if r[1].startswith("00000000:")], rows)
        self.stop(p)


if __name__ == "__main__":
    unittest.main()
