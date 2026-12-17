"""net_dhcp: the one-lease DHCP answer a console room gives a phone."""
import os
import socket
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import net_dhcp as d  # noqa: E402

HOST, GUEST = "192.168.77.1", "192.168.77.2"
MAC = bytes.fromhex("02aabbccddee") + b"\0" * 10


def request(mtype, requested=None, server_id=None, ciaddr="0.0.0.0", extra=b""):
    head = struct.pack("!BBBB4s2s2s4s4s4s4s16s", 1, 1, 6, 0, b"\x12\x34\x56\x78", b"\0\0", b"\x80\0",
                       socket.inet_aton(ciaddr), b"\0" * 4, b"\0" * 4, b"\0" * 4, MAC)
    head += b"\0" * (d.HDR - len(head))
    opts = bytes([53, 1, mtype])
    if requested:
        opts += bytes([50, 4]) + socket.inet_aton(requested)
    if server_id:
        opts += bytes([54, 4]) + socket.inet_aton(server_id)
    return head + d.MAGIC + extra + opts + b"\xff"


def opts_of(reply):
    out, i = {}, d.HDR + 4
    while reply[i] != 255:
        out[reply[i]] = reply[i + 2:i + 2 + reply[i + 1]]
        i += 2 + reply[i + 1]
    return out


class DhcpTest(unittest.TestCase):
    def test_discover_gets_the_guest_address(self):
        m = d.parse(request(d.DISCOVER))
        self.assertEqual(d.answer(m, HOST, GUEST), (d.OFFER, GUEST))
        r = d.build(m, d.OFFER, GUEST, HOST)
        self.assertEqual(r[0], 2)
        self.assertEqual(r[4:8], b"\x12\x34\x56\x78")
        self.assertEqual(socket.inet_ntoa(r[16:20]), GUEST)
        self.assertEqual(r[28:44], MAC)
        o = opts_of(r)
        self.assertEqual(o[53], bytes([d.OFFER]))
        self.assertEqual(socket.inet_ntoa(o[54]), HOST)
        self.assertEqual(socket.inet_ntoa(o[3]), HOST)
        self.assertEqual(socket.inet_ntoa(o[1]), "255.255.255.0")
        self.assertEqual(struct.unpack("!I", o[51])[0], d.LEASE_S)

    def test_request_for_guest_is_acked(self):
        m = d.parse(request(d.REQUEST, GUEST, HOST))
        self.assertEqual(d.answer(m, HOST, GUEST), (d.ACK, GUEST))

    def test_renewal_by_ciaddr_is_acked(self):
        m = d.parse(request(d.REQUEST, ciaddr=GUEST))
        self.assertEqual(d.answer(m, HOST, GUEST), (d.ACK, GUEST))

    def test_request_for_another_address_is_naked(self):
        m = d.parse(request(d.REQUEST, "192.168.1.50"))
        self.assertEqual(d.answer(m, HOST, GUEST), (d.NAK, None))
        o = opts_of(d.build(m, d.NAK, None, HOST))
        self.assertEqual(o[53], bytes([d.NAK]))
        self.assertNotIn(51, o)

    def test_request_to_another_server_is_ignored(self):
        m = d.parse(request(d.REQUEST, GUEST, "10.0.0.1"))
        self.assertIsNone(d.answer(m, HOST, GUEST))

    def test_other_types_ignored(self):
        for t in (d.DECLINE, d.RELEASE, d.INFORM):
            self.assertIsNone(d.answer(d.parse(request(t)), HOST, GUEST))

    def test_padding_options_skipped(self):
        m = d.parse(request(d.DISCOVER, extra=b"\0\0\0"))
        self.assertEqual(m["type"], d.DISCOVER)

    def test_malformed_dropped(self):
        good = request(d.DISCOVER)
        self.assertIsNone(d.parse(good[:100]))                       # short
        self.assertIsNone(d.parse(b"\x02" + good[1:]))              # a reply, not a request
        self.assertIsNone(d.parse(good[:d.HDR] + b"XXXX" + good[d.HDR + 4:]))   # bad cookie
        self.assertIsNone(d.parse(good[:d.HDR + 4] + bytes([53, 40, 1])))     # option runs past the end
        self.assertIsNone(d.parse(good[:d.HDR + 4] + b"\xff"))                # no message type
        self.assertIsNone(d.answer(None, HOST, GUEST))


if __name__ == "__main__":
    unittest.main()
