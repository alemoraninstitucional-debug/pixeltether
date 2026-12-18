"""Pairing state machine (pure, no sockets) and Wi-Fi profile (fakes only)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_common as nc  # noqa: E402
import net_pair as np  # noqa: E402
import net_profile  # noqa: E402
from fakes import FakeEnv  # noqa: E402


def exchange(a, b, rounds=6):
    """Deliver everything both sides want to send, a few times (lossless wire)."""
    for _ in range(rounds):
        out_a, out_b = a.tick(), b.tick()
        for d in out_a:
            for r in b.on_message(d):
                a.on_message(r)
        for d in out_b:
            for r in a.on_message(d):
                b.on_message(r)


class CryptoTests(unittest.TestCase):
    def test_group_is_ffdhe2048(self):
        self.assertEqual(np.P.bit_length(), 2048)
        self.assertEqual(np.P % 8, 7)
        self.assertEqual(np.P >> 1984, (1 << 64) - 1)       # 0xFFFFFFFFFFFFFFFF prefix, as in RFC 7919
        self.assertEqual(pow(np.G, np.Q, np.P), 1)
        self.assertTrue(np.valid_public(pow(2, 12345, np.P)))
        for bad in (0, 1, np.P - 1, np.P, np.P + 5):
            self.assertFalse(np.valid_public(bad), bad)

    def test_hkdf_rfc5869_case1(self):
        ikm = bytes([0x0b] * 22)
        salt = bytes(range(13))
        info = bytes(range(0xf0, 0xfa))
        okm = np.hkdf_sha256(ikm, salt, info, 42)
        self.assertEqual(okm.hex(), "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
                                    "34007208d5b887185865")

    def test_both_sides_derive_same_secrets(self):
        a, b = np.Pairing(), np.Pairing()
        exchange(a, b, 2)
        self.assertEqual(a.state, "pending")
        self.assertEqual((a.session_id, a.key, a.code), (b.session_id, b.key, b.code))
        self.assertRegex(a.session_id, r"^[0-9a-f]{16}$")
        self.assertEqual(len(a.key), 32)
        self.assertRegex(a.code, r"^\d{4}$")
        self.assertEqual(a.code, np.pair_code(a.key))

    def test_fresh_keys_every_session(self):
        a1, b1, a2, b2 = np.Pairing(), np.Pairing(), np.Pairing(), np.Pairing()
        exchange(a1, b1, 1)
        exchange(a2, b2, 1)
        self.assertNotEqual(a1.key, a2.key)
        self.assertNotEqual(a1.session_id, a2.session_id)


class FlowTests(unittest.TestCase):
    def test_manual_needs_both_confirmations(self):
        a, b = np.Pairing(), np.Pairing()
        exchange(a, b)
        self.assertFalse(a.done or b.done)
        a.confirm()
        exchange(a, b)
        self.assertFalse(a.done or b.done)                 # b has not confirmed
        self.assertTrue(b.peer_ok and not b.local_ok)
        b.confirm()
        exchange(a, b)
        self.assertTrue(a.done and b.done)

    def test_auto_still_shows_the_code(self):
        a, b = np.Pairing(auto=True), np.Pairing(auto=True)
        exchange(a, b)
        self.assertTrue(a.done and b.done)
        v = a.view(30)
        self.assertEqual((v["state"], v["authenticated"], v["local_confirmed"], v["seconds_left"]),
                         ("confirmed", True, True, 30))
        self.assertRegex(v["code"], r"^\d{4}$")
        self.assertNotIn("key", " ".join(v))

    def test_reject_reaches_the_peer_authenticated(self):
        a, b = np.Pairing(), np.Pairing()
        exchange(a, b)
        for d in a.reject():
            b.on_message(d)
        self.assertEqual((a.state, b.state, b.error), ("rejected", "rejected", "msg.pair_rejected"))

    def test_forged_reject_is_ignored(self):
        a, b = np.Pairing(), np.Pairing()
        exchange(a, b)
        forged = np.MAGIC + b'{"t":"r","m":"' + b"00" * 16 + b'"}'
        a.on_message(forged)
        self.assertEqual(a.state, "pending")

    def test_version_mismatch(self):
        a = np.Pairing()
        a.on_message(np.MAGIC + b'{"t":"h","p":"pt6","n":"0011223344556677","k":"00"}')
        self.assertEqual((a.state, a.error), ("failed", "msg.version_mismatch"))

    def test_invalid_public_value_rejected(self):
        a = np.Pairing()
        for y in (1, np.P - 1):
            b = np.Pairing()
            msg = np.MAGIC + ('{"t":"h","p":"pt7","n":"0011223344556677","k":"%s"}' % ("%0512x" % y)).encode()
            b.on_message(msg)
            self.assertEqual((b.state, b.error), ("failed", "msg.pair_rejected"))
        self.assertEqual(a.state, "waiting")

    def test_garbage_is_ignored(self):
        a = np.Pairing()
        for junk in (b"", b"PTC7", b"PTC7{", b"PTC7[]", b"PT1" + b"x" * 12, b"PTC7" + b"x" * 3000,
                     np.MAGIC + b'{"t":"h","p":"pt7"}', np.MAGIC + b'{"t":"c","m":1}'):
            self.assertEqual(a.on_message(junk), [])
        self.assertEqual(a.state, "waiting")

    def test_man_in_the_middle_sees_different_codes_and_cannot_confirm(self):
        a, b, m1, m2 = np.Pairing(), np.Pairing(), np.Pairing(), np.Pairing()
        # M terminates the DH with each side separately and relays nothing else
        a.on_message(m1.hello())
        m1.on_message(a.hello())
        b.on_message(m2.hello())
        m2.on_message(b.hello())
        self.assertNotEqual(a.key, b.key)
        self.assertNotEqual(a.session_id, b.session_id)
        # codes only collide 1 in 10000; the keys certainly differ
        a.confirm()
        # M replays A's confirm to B: does not verify under B's key -> B fails, never connects
        confirm_from_a = [d for d in a.tick() if b'"t":"c"' in d][0]
        b.on_message(confirm_from_a)
        self.assertNotEqual(b.state, "confirmed")
        self.assertFalse(b.peer_ok)

    def test_reflected_own_hello_is_ignored(self):
        a = np.Pairing()
        self.assertEqual(a.on_message(a.hello()), [])
        self.assertEqual(a.state, "waiting")

    def test_duplicate_hello_does_not_reset(self):
        a, b = np.Pairing(), np.Pairing()
        h = b.hello()
        a.on_message(h)
        key = a.key
        a.on_message(h)
        self.assertEqual(a.key, key)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        os.makedirs(os.path.join(self.fe.sysfs, "wlan0"))
        self.j = nc.Journal()

    def tearDown(self):
        self.fe.cleanup()

    def test_default_profile_per_transport(self):
        self.assertEqual(net_profile.default_profile("usb"), "normal")
        self.assertEqual(net_profile.default_profile("wifi-direct"), "low_latency")   # Optimized
        self.assertEqual(net_profile.default_profile("hotspot"), "low_latency")

    def test_auto_is_the_legacy_name_of_optimized(self):
        self.assertEqual(net_profile.canonical("auto"), "low_latency")
        self.fe.set_power_save("on")
        r = net_profile.apply(self.j, "wlan0", "wifi-direct", "auto")
        self.assertEqual((r["profile"], self.fe.power_save()), ("low_latency", "off"))
        self.assertNotIn("auto", net_profile.VISIBLE)

    def test_every_wifi_mode_turns_power_save_off_and_restores(self):
        # v0.10.9: power saving made a phone room's data come in ~100 ms bursts (41 fps instead of 60)
        for prof in ("normal", "low_latency", "turbo"):
            self.fe.set_power_save("on")
            r = net_profile.apply(self.j, "wlan0", "wifi-direct", prof)
            self.assertEqual(self.fe.power_save(), "off", prof)
            self.assertIn("power_save", r["applied"], prof)
            self.assertEqual(self.j.undo_kinds(net_profile.JOURNAL_KINDS), [])
            self.assertEqual(self.fe.power_save(), "on", prof)  # previous value back (disconnect)

    def test_optimized_extras(self):
        self.fe.set_power_save("on")
        r = net_profile.apply(self.j, "wlan0", "wifi-direct", "low_latency")
        self.assertIn("bgscan", r["unsupported"])          # not a station-LAN session
        self.assertTrue(r["qos"])
        self.assertFalse(r["experimental"])
        self.assertIsNone(r["probe_interval"])

    def test_power_save_off_on_every_interface_of_the_radio(self):
        # field: RG353V kept p2p0 (same rtl8821cs radio) with power saving on next to wlan0 off
        phy = os.path.join(self.fe.root, "phy0")
        os.makedirs(phy, exist_ok=True)
        for n in ("wlan0", "p2p0"):
            os.makedirs(os.path.join(self.fe.sysfs, n), exist_ok=True)
            os.symlink(phy, os.path.join(self.fe.sysfs, n, "phy80211"))
        os.makedirs(os.path.join(self.fe.sysfs, "eth0"), exist_ok=True)       # not a radio: untouched
        ps = self.fe.vars["FAKE_PS"]
        self.fe.set_power_save("on")
        with open(ps + ".p2p0", "w") as fh:
            fh.write("on")
        self.assertEqual(net_profile.same_radio_ifaces("wlan0"), ["p2p0"])
        r = net_profile.apply(self.j, "wlan0", "wifi-direct", "low_latency")
        self.assertIn("power_save", r["applied"])
        self.assertEqual((self.fe.power_save(), open(ps + ".p2p0").read().strip()), ("off", "off"))
        self.assertEqual(self.j.undo_kinds(net_profile.JOURNAL_KINDS), [])
        self.assertEqual((self.fe.power_save(), open(ps + ".p2p0").read().strip()), ("on", "on"))

    def test_usb_never_touches_wifi(self):
        self.fe.set_power_save("on")
        for prof in ("normal", "low_latency", "turbo"):
            r = net_profile.apply(self.j, "wlan0", "usb", prof)
            self.assertEqual(self.fe.power_save(), "on", prof)
            self.assertNotIn("power_save", r["applied"] + r["unsupported"] + r["failed"])
        self.assertEqual(self.j.ops, [])

    def test_turbo_sets_power_save_off_and_restores(self):
        self.fe.set_power_save("on")
        r = net_profile.apply(self.j, "wlan0", "wifi-direct", "turbo")
        self.assertEqual(self.fe.power_save(), "off")
        self.assertIn("power_save", r["applied"])
        self.assertEqual(self.j.undo_kinds(net_profile.JOURNAL_KINDS), [])
        self.assertEqual(self.fe.power_save(), "on")       # previous value back (disconnect)

    def test_turbo_restored_after_a_crash(self):
        self.fe.set_power_save("on")
        net_profile.apply(self.j, "wlan0", "wifi-direct", "turbo")
        self.assertEqual(self.fe.power_save(), "off")
        del self.j                                          # the daemon died: only the journal file is left
        again = nc.Journal()
        self.assertTrue(again.ops)
        self.assertEqual(again.undo_kinds(net_profile.JOURNAL_KINDS), [])
        self.assertEqual(self.fe.power_save(), "on")

    def test_switching_profile_restores_first(self):
        self.fe.set_power_save("on")
        net_profile.apply(self.j, "wlan0", "wifi-direct", "turbo")
        r = net_profile.apply(self.j, "wlan0", "wifi-direct", "normal")
        self.assertEqual((self.fe.power_save(), r["applied"], r["qos"]), ("off", ["power_save"], False))
        self.assertEqual(self.j.undo_kinds(net_profile.JOURNAL_KINDS), [])
        self.assertEqual(self.fe.power_save(), "on")

    def test_unverifiable_setting_is_failed_not_applied(self):
        self.fe.set_power_save("on")
        os.environ["FAKE_PS_STUCK"] = "1"
        try:
            r = net_profile.apply(self.j, "wlan0", "wifi-direct", "turbo")
        finally:
            os.environ.pop("FAKE_PS_STUCK")
        self.assertEqual((r["applied"], r["failed"]), (["keepalive"], ["power_save"]))
        self.assertEqual(self.j.ops, [])                    # nothing to undo later

    def test_unsupported_when_driver_cannot_report_power_save(self):
        r = net_profile.apply(self.j, "wlan0", "wifi-direct", "turbo")     # FAKE_PS file missing
        self.assertIn("power_save", r["unsupported"])
        self.assertEqual(r["applied"], ["keepalive"])

    def test_usb_has_no_wifi_settings_and_no_qos(self):
        r = net_profile.apply(self.j, "usb0", "usb", "turbo")
        self.assertEqual((r["applied"], r["qos"]), (["keepalive"], False))
        self.assertNotIn("power_save", r["applied"] + r["unsupported"] + r["failed"])   # USB never touches Wi-Fi

    def test_turbo_is_labelled_experimental(self):
        self.fe.set_power_save("on")
        r = net_profile.apply(self.j, "wlan0", "wifi-direct", "turbo")
        self.assertTrue(r["experimental"])
        self.assertEqual(r["probe_interval"], 0.5)
        self.assertIn("keepalive", r["applied"])

    def test_unknown_profile_refused(self):
        with self.assertRaises(nc.PTError):
            net_profile.apply(self.j, "wlan0", "lan", "ludicrous")

    def test_never_touches_encryption_channel_or_regdom(self):
        self.fe.set_power_save("on")
        for p in net_profile.PROFILES:
            net_profile.apply(self.j, "wlan0", "wifi-direct", p)
        log = self.fe.log_text()
        for word in ("country", "reg set", " freq ", "channel", "key", "encrypt", "set txpower"):
            self.assertNotIn(word, log)


if __name__ == "__main__":
    unittest.main()
