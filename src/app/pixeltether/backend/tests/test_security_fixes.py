"""Security regression tests for console-side findings (Findings 3, 6, 7)."""
import os
import socket
import sys
import threading
import time
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import contract  # noqa: E402
import linkd  # noqa: E402
import net_common as nc  # noqa: E402
import net_echo  # noqa: E402
import net_pair as np  # noqa: E402
from fakes import FakeEnv, free_port, wait_for  # noqa: E402
from test_phone_room import FakePhonePair, PHONE_NAME, PHONE_SSID  # noqa: E402


def _exchange(a, b, rounds=6):
    for _ in range(rounds):
        for d in a.tick():
            for r in b.on_message(d):
                a.on_message(r)
        for d in b.tick():
            for r in a.on_message(d):
                b.on_message(r)


class PairingSecurityTests(unittest.TestCase):
    def test_f3_pending_peer_key_frozen_against_spoofed_hello(self):
        """Finding 3: once pending, a spoofed hello with a different DH key/nonce cannot hijack the pairing."""
        a, victim, attacker = np.Pairing(name="Host"), np.Pairing(name="Victim"), np.Pairing(name="Attacker")
        _exchange(a, victim, rounds=2)
        self.assertEqual(a.state, "pending")
        orig = (a.peer_nonce, a.peer_pub, a.session_id, a.key, a.code, a.peer_name)

        # Attacker injects a valid hello with a different DH key before local user confirms
        self.assertEqual(a.on_message(attacker.hello()), [])
        self.assertEqual((a.peer_nonce, a.peer_pub, a.session_id, a.key, a.code, a.peer_name), orig)
        self.assertEqual(a.state, "pending")

        # User confirms -> only victim completes pairing
        a.confirm()
        victim.confirm()
        _exchange(a, victim)
        self.assertTrue(a.done and victim.done)
        self.assertEqual((a.session_id, a.key), (victim.session_id, victim.key))
        self.assertFalse(attacker.done)

    def test_f6_bad_hello_and_bad_mac_do_not_fail_pending_or_confirmed(self):
        """Finding 6: unauthenticated bad PTC7 frames never fail active pending or confirmed pairings."""
        # Incomplete bad-proto hello is dropped even while waiting
        w = np.Pairing()
        self.assertEqual(w.on_message(np.MAGIC + b'{"t":"h","p":"x"}'), [])
        self.assertEqual(w.state, "waiting")

        # Active pending pairing ignores bad proto, bad DH y, and bad-MAC confirm/reject
        a, b = np.Pairing(), np.Pairing()
        _exchange(a, b, rounds=2)
        self.assertEqual(a.state, "pending")
        bad_y = np.MAGIC + ('{"t":"h","p":"pt7","n":"0011223344556677","k":"%0512x"}' % 1).encode()
        for pkt in (
            np.MAGIC + b'{"t":"h","p":"x"}',
            np.MAGIC + b'{"t":"h","p":"pt6","n":"0011223344556677","k":"00"}',
            bad_y,
            np.MAGIC + b'{"t":"c","m":"' + b"00" * 16 + b'"}',
            np.MAGIC + b'{"t":"r","m":"' + b"00" * 16 + b'"}',
        ):
            self.assertEqual(a.on_message(pkt), [])
            self.assertEqual(a.state, "pending")
            self.assertIsNone(a.error)

        # Pairing still succeeds cleanly
        a.confirm()
        b.confirm()
        _exchange(a, b)
        self.assertEqual((a.state, b.state), ("confirmed", "confirmed"))

        # Confirmed pairing ignores all invalid PTC7 frames and even an authenticated reject
        rej = b.reject()[0]
        for pkt in (
            np.MAGIC + b'{"t":"h","p":"x"}',
            np.MAGIC + b'{"t":"h","p":"pt6","n":"0011223344556677","k":"00"}',
            bad_y,
            np.MAGIC + b'{"t":"c","m":"' + b"00" * 16 + b'"}',
            rej,
        ):
            self.assertEqual(a.on_message(pkt), [])
            self.assertEqual(a.state, "confirmed")
            self.assertIsNone(a.error)

    def test_f6_linkd_connected_survives_spoofed_ptc7_packets(self):
        """Finding 6: spoofed PTC7 frames from peer_ip after linkd is connected do not tear down the session."""
        fe = FakeEnv().apply()
        self.addCleanup(fe.cleanup)
        port = free_port()
        phone = FakePhonePair("127.0.0.2", port, name=PHONE_NAME)
        self.addCleanup(phone.stop)
        d = linkd.Daemon({"transport": "wifi-direct", "action": "connect", "peer": "ap:" + PHONE_SSID})
        link = {"transport": "wifi-direct", "role": "guest", "iface": None, "local_ip": "127.0.0.1",
                "peer_ip": "127.0.0.2", "peer_name": PHONE_NAME, "peer_kind": "android_host"}
        env_patch = mock.patch.dict(os.environ, {"PT_PORT_DIAG": str(port), "PT_NO_PAIR": "0",
                                                 "PT_PROBE_INTERVAL": "0.2", "PT_PROTECTION_FAKE": "/nonexistent"})
        with env_patch:
            t = threading.Thread(target=d.serve, args=(link,), daemon=True)
            t.start()
            try:
                self.assertTrue(wait_for(lambda: d.status.d.get("state") == "connected" and d.session_written, 10))
                key_before = d.key_hex
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.bind(("127.0.0.2", 0))
                try:
                    for pkt in (
                        np.MAGIC + b'{"t":"h","p":"x"}',
                        np.MAGIC + b'{"t":"h","p":"pt6","n":"0011223344556677","k":"00"}',
                        np.MAGIC + b'{"t":"c","m":"' + b"00" * 16 + b'"}',
                    ):
                        s.sendto(pkt, ("127.0.0.1", port))
                finally:
                    s.close()
                time.sleep(0.4)
                self.assertTrue(t.is_alive())
                self.assertEqual(d.status.d.get("state"), "connected")
                self.assertEqual(d.key_hex, key_before)
                self.assertIsNone(d.fail_key)
            finally:
                d.stop = True
                t.join(5)
                d.shutdown_session()
                nc.remove_session()


class EchoSecurityTests(unittest.TestCase):
    def test_f7_net_echo_ignores_same_port_probes_and_echoes_ephemeral(self):
        """Finding 7: Echo ignores PT1/PTD1 from the peer's echo port (prevents UDP echo storms)."""
        port = free_port()
        with mock.patch.dict(os.environ, {"PT_PORT_DIAG": str(port)}):
            echo = net_echo.Echo(allowed={"127.0.0.2"})
            echo.open("127.0.0.1")
            echo.diag_ok = True
            s_same = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s_same.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s_eph = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s_same.bind(("127.0.0.2", port))
                s_same.settimeout(0.1)
                s_eph.bind(("127.0.0.2", 0))
                s_eph.settimeout(0.5)

                pt1 = contract.make_probe(1)
                ptd1 = b"PTD1" + b"\x00\x00\x00\x01" + b"x" * 24

                # Spoofed source port == DIAG port must NOT be echoed
                s_same.sendto(pt1, ("127.0.0.1", port))
                s_same.sendto(ptd1, ("127.0.0.1", port))
                echo.serve(0.05)
                with self.assertRaises(socket.timeout):
                    s_same.recvfrom(2048)

                # Ephemeral source port (>1024 and != DIAG port) MUST be echoed
                s_eph.sendto(pt1, ("127.0.0.1", port))
                s_eph.sendto(ptd1, ("127.0.0.1", port))
                echo.serve(0.05)
                got = {s_eph.recvfrom(2048)[0], s_eph.recvfrom(2048)[0]}
                self.assertEqual(got, {pt1, ptd1})
            finally:
                s_same.close()
                s_eph.close()
                echo.close()


if __name__ == "__main__":
    unittest.main()
