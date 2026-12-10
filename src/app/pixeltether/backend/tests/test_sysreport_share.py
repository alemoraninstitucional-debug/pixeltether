"""Pure-function tests for diagnostics compact summary, redaction, GitHub Discussion URL builder,
and TCP internet reachability check (cross-platform, no Linux-only syscalls)."""
import os
import re
import sys
import unittest
from unittest import mock
import urllib.parse

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

import contract  # noqa: E402
import sysreport as sr  # noqa: E402

SAMPLE_RAW = """Anonymised: MAC/IP/SSID/serial/host removed. Safe to share.
PixelTether diagnostics 2026-12-10 14:00:00  (1.2 s)

##### device
model: Anbernic RG35XX H
compatible: allwinner,sun50i-h700, anbernic,rg35xx-h
uname: Linux alice-handheld 4.9.170 #1 SMP PREEMPT aarch64
firmware: id=muos version=2410.1 cores_dir=/opt/muos/share/core
hostname: alice-handheld
Serial\t\t: 00000000deadbeef

##### wifi
iface wlan0 driver=8821cs ids=0x024c:0xb821 modalias=sdio:c00v024CdB821 phy=phy0
-- dmesg (wifi / firmware, last 30)
[12.34] 8821cs: firmware load failed for wlan0 mac dc:a6:32:12:34:56
[13.00] wlan0: ssid="MySecretHomeWiFi" ip 192.168.1.42 gw 10.0.0.1 error timeout
verdict: AP=True P2P-GO=False P2P-client=False stack=wpa_supplicant wpa_ctrl=socket AP+STA=False country=ES

##### usb
udc: 5100000.udc-controller
configfs: mounted
verdict: can_receive=True can_transmit=False

##### software
cores dir /home/alice/.config/retroarch/cores (known path): 2 gpsp/gambatte
  gpsp_pixeltether_libretro.so size=123456 sha256=252bc182ae53 pixeltether=yes
  gambatte_pixeltether_libretro.so size=654321 sha256=978c2adf7286 pixeltether=yes

##### pixeltether
app version: 0.9.0
-- /home/alice/pixeltether/pixeltether.log (last 50)
14:00:01 INFO startup ok on alice-handheld
14:00:02 ERROR wifi-direct join failed for ESSID:Office5G peer 2001:db8:85a3::1 psk="hunter22"
14:00:03 WARNING /Users/bob/file failed with mac 00-1a-2b-3c-4d-5e serial_number=XYZ98765
   link.sock answer: {"reason": "idle", "state": "idle"}
"""


class DiagDiscussionUrlTests(unittest.TestCase):
    def test_contract_category_constant(self):
        self.assertEqual(contract.DIAG_DISCUSSION_CATEGORY, "diagnosticos")
        self.assertEqual(contract.DIAG_URL_MAX_BYTES, 2300)
        self.assertTrue(contract.DIAG_DISCUSSION_URL.startswith(
            "https://github.com/alemoraninstitucional-debug/pixeltether/discussions/new"))

    def test_redaction_removes_mac_ip_ssid_hostname_serial_secrets_and_users(self):
        info = sr.compact_summary(SAMPLE_RAW, filename="/home/alice/pixeltether-diag.txt")
        url = sr.build_discussion_url(SAMPLE_RAW, filename="/home/alice/pixeltether-diag.txt")
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        combined = "\n".join([info["title"], info["body"], qs["title"][0], qs["body"][0], url])
        for secret in (
            "dc:a6:32:12:34:56", "12:34:56", "dc:a6:32",
            "00-1a-2b-3c-4d-5e", "3c-4d-5e", "00-1a-2b",
            "192.168.1.42", "10.0.0.1", "2001:db8:85a3",
            "MySecretHomeWiFi", "Office5G",
            "alice-handheld", "/home/alice", "alice", "/Users/bob",
            "deadbeef", "XYZ98765", "hunter22",
        ):
            self.assertNotIn(secret, combined, "leaked %r in summary/url" % secret)
        self.assertIsNone(re.search(r"(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", combined))

    def test_url_decodes_to_category_title_and_markdown_body(self):
        url = sr.build_discussion_url(SAMPLE_RAW, filename="/mnt/mmc/ports/pixeltether-diag.txt")
        self.assertLessEqual(len(url.encode("utf-8")), 2300)
        parsed = urllib.parse.urlparse(url)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "github.com")
        self.assertEqual(parsed.path, "/alemoraninstitucional-debug/pixeltether/discussions/new")
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs["category"], ["diagnosticos"])
        self.assertEqual(qs["title"], ["Diagnostics: Anbernic RG35XX H / muos 2410.1 / PixelTether 0.9.0"])
        body = qs["body"][0]
        self.assertIn("Anbernic RG35XX H", body)
        self.assertIn("muos 2410.1", body)
        self.assertIn("4.9.170 aarch64", body)
        self.assertIn("0.9.0", body)
        self.assertIn("gpsp_pixeltether_libretro.so", body)
        self.assertIn("driver=8821cs", body)
        self.assertIn("modalias=sdio:c00v024CdB821", body)
        self.assertTrue(body.endswith("(full diagnostics file kept on the console: pixeltether-diag.txt)"), body)
        self.assertNotIn("/mnt/mmc/ports/", body)

    def test_huge_diagnostics_trimmed_to_2300_bytes(self):
        noise = "\n".join(
            "14:%02d:%02d ERROR noisy diagnostic failure line number %d with extra details %s"
            % (i // 60, i % 60, i, "detail " * 12)
            for i in range(60)
        )
        big = SAMPLE_RAW + "\n" + noise + "\n"
        url = sr.build_discussion_url(big, filename="pixeltether-diag.txt")
        self.assertLessEqual(len(url.encode("utf-8")), 2300)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(qs["category"], ["diagnosticos"])
        self.assertTrue(qs["title"][0].startswith("Diagnostics: Anbernic RG35XX H / muos 2410.1 / PixelTether"))
        self.assertTrue(qs["body"][0].endswith("(full diagnostics file kept on the console: pixeltether-diag.txt)"))

    def test_tight_max_bytes_still_never_exceeds_limit(self):
        url = sr.build_discussion_url(SAMPLE_RAW, filename="pixeltether-diag.txt", max_bytes=350)
        self.assertLessEqual(len(url.encode("utf-8")), 350)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(qs["category"], ["diagnosticos"])

    def test_has_internet_tcp_check_sends_no_data_and_closes(self):
        fake_sock = mock.MagicMock()
        with mock.patch("sysreport.socket.create_connection", return_value=fake_sock) as cc:
            self.assertTrue(sr.has_internet())
        cc.assert_called_once_with(("github.com", 443), timeout=3.0)
        fake_sock.close.assert_called_once()
        fake_sock.send.assert_not_called()
        fake_sock.sendall.assert_not_called()

        with mock.patch("sysreport.socket.create_connection", side_effect=OSError("unreachable")):
            self.assertFalse(sr.has_internet())


if __name__ == "__main__":
    unittest.main()
