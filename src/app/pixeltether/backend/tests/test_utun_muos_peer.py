"""Field case RG353V (no TUN, utun) <-> RG35XX-H stock muOS: the utun link must carry muos_peer so linkd
recognises a stock muOS peer, and the Device Link session is derived from the WIRE addresses."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import contract  # noqa: E402
import net_usbrelay  # noqa: E402


class FakeSess:
    peer_mac = "be:c6:96:4d:5b:49"

    def __init__(self, kind):
        self.kind = kind
        self.beacon = True

    def peer_kind(self):
        return self.kind

    def utun_addresses(self):
        return ("169.254.11.1", "169.254.11.2")

    def paired(self):
        return self.beacon

    def link_up(self):
        return True

    def close(self):
        pass


class UtunMuosPeer(unittest.TestCase):
    def test_utun_link_has_muos_peer(self):
        s = FakeSess("utun")
        link = net_usbrelay.link_dict("device", s)
        mp = link["muos_peer"]
        self.assertTrue(mp["beacons"]())
        s.beacon = False
        self.assertFalse(mp["beacons"]())
        self.assertEqual(mp["wire"](), ("169.254.11.1", "169.254.11.2"))
        self.assertEqual(link["local_ip"], net_usbrelay.LOCAL_ADDR)
        self.assertIsNotNone(contract.muos_link_session(*mp["wire"]()))

    def test_relay_link_has_no_muos_peer(self):
        self.assertNotIn("muos_peer", net_usbrelay.link_dict("device", FakeSess("relay")))

    def test_session_is_symmetric(self):
        a = contract.muos_link_session("169.254.11.1", "169.254.11.2")
        b = contract.muos_link_session("169.254.11.2", "169.254.11.1")
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
