"""Full system report (Tools > Diagnostics, `ptctl diag full`, "PixelTether Diagnostics.sh"): read-only, anonymised."""
import os
import re
import sys
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "fakes_fw"))
import ptlog  # noqa: E402
import sysreport as sr  # noqa: E402
import usb_trees  # noqa: E402
from fakes import FakeEnv  # noqa: E402
from test_ptctl_cli import call  # noqa: E402

SCRIPT = os.path.join(BACKEND, "..", "..", "..", "..", "packaging", "diagnostics", "PixelTether Diagnostics.sh")

IW_LIST = """Wiphy phy0
\tmax # scan SSIDs: 9
\tSupported interface modes:
\t\t * IBSS
\t\t * managed
\t\t * AP
\t\t * P2P-client
\t\t * P2P-GO
\tBand 1:
\t\tCapabilities: 0x1862
\t\tFrequencies:
\t\t\t* 2412 MHz [1] (20.0 dBm)
\t\t\t* 2484 MHz [14] (disabled)
\tsoftware interface modes (can always be added):
\t\t * monitor
\tvalid interface combinations:
\t\t * #{ managed } <= 2, #{ AP, P2P-client, P2P-GO } <= 1,
\t\t   total <= 3, #channels <= 2
\tHT Capability overrides:
\t\t * MCS: ff ff ff ff ff ff ff ff ff ff
""".splitlines()


class Redactor(unittest.TestCase):
    def r(self, text, **kw):
        return sr.Redactor(**kw).text(text)

    def test_macs_in_many_formats_keep_the_vendor_part(self):
        for raw, want in (("link/ether DC:A6:32:12:34:56 brd", "link/ether dc:a6:32:xx:xx:xx brd"),
                          ("hw 00-1a-2b-3c-4d-5e.", "hw 00-1a-2b-xx-xx-xx."),
                          ("cisco 001a.2b3c.4d5e", "cisco 001a.2bxx.xxxx"),
                          ("addr=dc:a6:32:12:34:56,", "addr=dc:a6:32:xx:xx:xx,"),
                          ("(dc:a6:32:12:34:56)", "(dc:a6:32:xx:xx:xx)")):
            self.assertEqual(self.r(raw), want)
        self.assertEqual(self.r("time 12:34:56 and 1:2:3"), "time 12:34:56 and 1:2:3")

    def test_ipv4_ours_kept_others_numbered(self):
        out = self.r("inet 10.1.2.3/24 brd 10.1.2.255 peer 10.1.2.3; lo 127.0.0.1 ll 169.254.9.9 pt 192.168.77.2 "
                     "pt 192.168.78.1 mask 255.255.255.0 any 0.0.0.0")
        self.assertEqual(out, "inet <ip-1>/24 brd <ip-2> peer <ip-1>; lo 127.0.0.1 ll 169.254.9.9 pt 192.168.77.2 "
                              "pt 192.168.78.1 mask 255.255.255.0 any 0.0.0.0")
        self.assertEqual(self.r("kernel 4.9.170 and 6.6.87.2-microsoft, gcc 13.2.0"),
                         "kernel 4.9.170 and 6.6.87.2-microsoft, gcc 13.2.0")

    def test_ipv6(self):
        out = self.r("inet6 fe80::1ac0:4dff:fe12:3456/64 g 2001:db8:85a3:0:0:8a2e:370:7334 lo ::1/128 std::string")
        self.assertEqual(out, "inet6 <ip-1>/64 g <ip-2> lo ::1/128 std::string")

    def test_ssid_lines(self):
        out = self.r('ssid="Home Net"\n\tssid Cafe 5G\nESSID:"Office"\n{"ssid": "Lab", "ch": 6}\nbssid=dc:a6:32:12:34:56\n'
                     "BSS dc:a6:32:12:34:56(on wlan0)\nnetwork_name: Attic")
        for word in ("Home Net", "Cafe 5G", "Office", "Lab", "Attic", "12:34:56"):
            self.assertNotIn(word, out)
        self.assertIn('"ch": 6', out)
        self.assertIn("(on wlan0)", out)
        self.assertEqual(len(set(re.findall(r"<ssid-\d+>", out))), 6)

    def test_serials_and_secrets(self):
        out = self.r("Serial\t\t: 00000000abcdef12\nserial_number=XYZ123\niSerial 3 ABC999\nserial port ready\n"
                     'psk="hunter22"\npsk=' + "ab" * 32 + "\nwpa_passphrase=topsecret\nPSK hex " + "0F" * 32 +
                     "\n--passphrase s3cr3t\n\"session_key\": \"k1k2k3\"\npassword: pw123")
        for word in ("abcdef12", "XYZ123", "ABC999", "hunter22", "ab" * 32, "topsecret", "0F" * 32, "s3cr3t",
                     "k1k2k3", "pw123"):
            self.assertNotIn(word, out)
        self.assertIn("serial port ready", out)
        self.assertEqual(out.count("<serial>"), 3)

    def test_hosts_and_users(self):
        out = self.r("Linux johns-box 5.10 /home/johnsmith/roms /home/ark/x user johnsmith",
                     hosts=["johns-box"], users=["johnsmith", "root"])
        self.assertEqual(out, "Linux <host> 5.10 /home/<user>/roms /home/ark/x user <user>")


class IwParsing(unittest.TestCase):
    def test_filter_and_modes(self):
        f = sr.filter_iw_list(IW_LIST)
        self.assertIn("\t\t\t* 2484 MHz [14] (disabled)", f)
        self.assertIn("\t\t   total <= 3, #channels <= 2", f)
        self.assertNotIn("\t\t * MCS: ff ff ff ff ff ff ff ff ff ff", f)
        self.assertFalse(any("max # scan" in x or "Capabilities" in x for x in f))
        m = sr.iw_modes(IW_LIST)
        self.assertEqual((m["ap"], m["p2p_go"], m["p2p_client"]), (True, True, True))
        self.assertEqual(sr.iw_modes([])["ap"], None)
        w = sr.wifi_summary(IW_LIST, [{"name": "connmand", "running": True}, {"name": "wpa_supplicant", "running": True}])
        self.assertEqual((w["ap"], w["p2p"], w["stack"]), (True, True, "connmand"))


SECRETS = {"macs": ("dc:a6:32:12:34:56", "3c:22:fb:aa:bb:cc", "3c:22:fb:01:02:03"),
           "plain": ("192.168.1.50", "10.20.30.40", "supersecret", "HomeNet", "CafeWifi", "1234567890abcdef",
                     "johns-handheld", "johnsmith", "fe80::1ac0:4dff:fe12:3456", "8.8.4.4")}


class FullReport(unittest.TestCase):
    def build_tree(self, name):
        fe = FakeEnv().apply()
        self.addCleanup(fe.cleanup)
        env, _ = usb_trees.BUILDERS[name](fe.root)
        sysd, procd = env["PT_SYS_ROOT"], env["PT_PROC_DIR"]
        droot = os.path.join(fe.root, "diagroot")

        def w(path, text):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        w(os.path.join(sysd, "class/net/wlan0/address"), "dc:a6:32:12:34:56\n")
        os.makedirs(os.path.join(sysd, "class/net/wlan0/wireless"), exist_ok=True)
        w(os.path.join(sysd, "class/net/wlan0/device/modalias"), "sdio:c00v024Cd0B82\n")
        w(os.path.join(sysd, "class/net/eth0/address"), "3c:22:fb:aa:bb:cc\n")
        w(os.path.join(procd, "cpuinfo"), "Hardware\t: sun50iw9\nCPU part\t: 0xd03\nSerial\t\t: 1234567890abcdef\n")
        dm = os.path.join(fe.root, "dmesg.txt")
        w(dm, "[1.0] wlan0: associated with 3c:22:fb:01:02:03 ssid=HomeNet ip 192.168.1.50\n"
              "[1.1] rtl8821cs firmware loaded, dns 8.8.4.4\n")
        w(os.path.join(droot, "etc/hostname"), "johns-handheld\n")
        w(os.path.join(droot, "etc/os-release"), 'NAME="TestOS"\nPRETTY_NAME="TestOS on johns-handheld"\n')
        env.update(PT_DMESG_FILE=dm, PT_DIAG_ROOT=droot, USER="johnsmith")
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.makedirs(os.path.dirname(ptlog.log_path()), exist_ok=True)
        with open(ptlog.log_path(), "a") as f:
            f.write('connect to 10.20.30.40 psk=supersecret ssid="CafeWifi" home /home/johnsmith/x\n'
                    "peer fe80::1ac0:4dff:fe12:3456 mac 3C:22:FB:AA:BB:CC\n")

    def check(self, raw):
        lines = raw.splitlines()
        self.assertEqual(lines[0], sr.HEADER)
        heads = [x[6:] for x in lines if x.startswith("##### ")]
        self.assertEqual(tuple(heads), sr.SECTIONS)
        low = raw.lower()
        for mac in SECRETS["macs"]:
            self.assertNotIn(mac[9:], low)                       # device part gone ...
        self.assertIn("dc:a6:32:xx:xx:xx", low)                   # ... vendor part kept
        for word in SECRETS["plain"]:
            self.assertNotIn(word.lower(), low, word)
        self.assertNotIn("section failed", raw)

    def test_no_raw_mac_ip_ssid_serial_host_user_on_several_trees(self):
        for name in ("miyoo_flip_knulli", "rk3566_mainline", "h700_musb", "rg353v_darkos", "rg35xxh_sunxi"):
            with self.subTest(name):
                self.build_tree(name)
                d = sr.full()
                self.check(d["raw"])
                self.assertIn("udc", d["summary"])
                self.assertIn("ap", d["wifi"])
                self.doCleanups()

    def test_ptctl_diag_full_and_usb_probe_still_work(self):
        self.build_tree("rg35xxh_sunxi")
        d, code = call("diag", "full")
        self.assertEqual(code, 0)
        self.check(d["raw"])
        self.assertEqual(set(d), {"summary", "wifi", "raw"})
        self.assertEqual(d["summary"]["udc"], ["5100000.udc-controller"])
        p, code = call("usb", "probe")
        self.assertEqual(code, 0)
        self.assertIn("summary", p)

    def test_read_only(self):
        self.build_tree("miyoo_flip_knulli")
        sysd = os.environ["PT_SYS_ROOT"]

        def snap():
            out = {}
            for dp, _dn, fn in os.walk(sysd):
                for f in fn:
                    pth = os.path.join(dp, f)
                    if not os.path.islink(pth):
                        out[pth] = open(pth, "rb").read()
            return out
        before = snap()
        sr.full()
        self.assertEqual(snap(), before)


class StandaloneScript(unittest.TestCase):
    def test_same_sections_same_order_and_file_name(self):
        txt = open(SCRIPT, encoding="utf-8").read()
        self.assertEqual(tuple(re.findall(r'\bsec "([^"]+)"', txt)), sr.SECTIONS)
        self.assertIn('OUT="$DEST/pixeltether-diag.txt"', txt)
        self.assertIn(sr.HEADER, txt)
        self.assertNotIn("wpa_supplicant.conf\"", txt.replace("Never reads wpa_supplicant.conf", ""))
        for bad in ("rm -rf", "echo 1 >", "> /sys", ">/sys", "modprobe", "insmod"):
            self.assertNotIn(bad, txt)


if __name__ == "__main__":
    unittest.main()
