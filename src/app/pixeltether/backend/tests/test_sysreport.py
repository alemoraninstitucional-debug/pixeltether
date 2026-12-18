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
        self.assertEqual(out, "inet6 fe80::<ip-1>/64 g <ip-2> lo ::1/128 std::string")

    def test_ipv4_needs_four_octets_up_to_255_and_clean_edges(self):
        for keep in ("GNU ld (Linaro_Binutils-2017.05) 2.27.0.20170315", "v1.2.3.4.5", "ver 10.0.0.256",
                     "x1.2.3.4", "1.2.3.4a", "lib-1.2.3.4", "1.2.3.4.so", "999.1.1.1"):
            self.assertEqual(self.r(keep), keep, keep)
        self.assertEqual(self.r("gw 10.1.2.3."), "gw <ip-1>.")
        self.assertEqual(self.r("(10.1.2.3)"), "(<ip-1>)")
        self.assertEqual(self.r("a=10.1.2.3,b"), "a=<ip-1>,b")

    def test_ipv6_whole_token_only_the_prefix_length_stays(self):
        cases = (("inet6 2800:b20:1113:abcd::1/128 scope global", "inet6 <ip-1>/128 scope global"),
                 ("2001:0db8:85a3:0000:0000:8a2e:0370:7334", "<ip-1>"),
                 ("route 2800:b20::/32 via fe80::1%wlan0", "route <ip-1>/32 via fe80::<ip-2>%wlan0"),
                 ("fe80::ba27:ebff:fe12:3456%wlan0/64", "fe80::<ip-1>%wlan0/64"),
                 ("mapped ::ffff:203.0.113.9 end", "mapped <ip-1> end"),
                 ("peer [2800:b20:1113:5::7]:5000", "peer [<ip-1>]:5000"))
        for raw, want in cases:
            out = self.r(raw)
            self.assertEqual(out, want, raw)
            for leak in ("2800", "b20", "1113", "0db8", "203.0", "ebff"):
                self.assertNotIn(leak, out, raw)

    def test_host_is_kept_in_board_lines_tokens_and_config_paths(self):
        txt = ("compatible: anbernic,rg353v, rockchip,rk3566\nuname: Linux rg353v 4.19\n"
               "conf /userdata/system/batocera.conf\nhost mybox seen, /etc/mybox.conf\nmodel: mybox board")
        out = self.r(txt, hosts=["rg353v", "BATOCERA", "batocera", "mybox"], keep=["anbernic,rg353v", "rg353v"])
        self.assertIn("compatible: anbernic,rg353v, rockchip,rk3566", out)
        self.assertIn("uname: Linux rg353v 4.19", out)                    # the board name, not the user's
        self.assertIn("/userdata/system/batocera.conf", out)               # a firmware default host name
        self.assertIn("host <host> seen, /etc/mybox.conf", out)        # a config file name is not a host
        self.assertIn("model: mybox board", out)

    def test_escape_sequences_are_removed(self):
        junk = "\x1b)0\x1b7\x1b[1;24r\x1b8\x1b[?25lRetroArch 1.19.1\x1b[0m (Git 2a9b)\x07"
        self.assertEqual(self.r(junk), "RetroArch 1.19.1 (Git 2a9b)")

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


class Sections(unittest.TestCase):
    def setUp(self):
        self.fe = FakeEnv().apply()
        self.addCleanup(self.fe.cleanup)

    def test_compatible_nuls_become_comma_separators(self):
        p = os.path.join(self.fe.root, "proc")
        os.makedirs(os.path.join(p, "device-tree"), exist_ok=True)
        with open(os.path.join(p, "device-tree", "compatible"), "wb") as f:
            f.write(b"anbernic,rg353v\0rockchip,rk3566\0")
        with mock.patch.dict(os.environ, {"PT_PROC_DIR": p}):
            self.assertEqual(sr._compatible(), ["anbernic,rg353v", "rockchip,rk3566"])
            self.assertIn("rg353v", sr._board_tokens())
            self.assertIn("compatible: anbernic,rg353v, rockchip,rk3566", sr.sec_device())

    def test_kernel_lines_keep_what_matters_and_drop_the_noise(self):
        lines = ["CONFIG_NET=y", "CONFIG_NET_VENDOR_INTEL=y", "CONFIG_NETFILTER_XT_MATCH_STATE=m", "CONFIG_IP_NF_NAT=m",
                 "CONFIG_CFG80211=y", "CONFIG_CFG80211_DEBUGFS=y", "CONFIG_MAC80211=m", "CONFIG_MAC80211_DEBUG_MENU=y",
                 "CONFIG_TUN=y", "CONFIG_VETH=m", "CONFIG_BRIDGE=m", "CONFIG_USB_NET_CDCETHER=m",
                 "CONFIG_USB_USBNET=m", "CONFIG_USB_GADGET=y", "CONFIG_USB_CONFIGFS_F_FS=y", "CONFIG_USB_F_EEM=y",
                 "# CONFIG_USB_F_RNDIS is not set", "CONFIG_USB_ROLE_SWITCH=y", "CONFIG_USB_OTG=y",
                 "CONFIG_USB_DWC2=y", "CONFIG_USB_DWC3_DUAL_ROLE=y", "CONFIG_USB_MUSB_HDRC=y", "CONFIG_USB_GADGET_DEBUG_FS=y",
                 "CONFIG_NETDEVICES=y", "CONFIG_TUNE_X=y"]
        got = [x for x in lines if sr.KCONF_RE.match(x) and not sr.KCONF_DROP_RE.search(x)]
        self.assertEqual(got, ["CONFIG_NET=y", "CONFIG_CFG80211=y", "CONFIG_MAC80211=m", "CONFIG_TUN=y", "CONFIG_VETH=m",
                               "CONFIG_BRIDGE=m", "CONFIG_USB_NET_CDCETHER=m", "CONFIG_USB_USBNET=m",
                               "CONFIG_USB_GADGET=y", "CONFIG_USB_CONFIGFS_F_FS=y", "CONFIG_USB_F_EEM=y",
                               "# CONFIG_USB_F_RNDIS is not set", "CONFIG_USB_ROLE_SWITCH=y", "CONFIG_USB_OTG=y",
                               "CONFIG_USB_DWC2=y", "CONFIG_USB_DWC3_DUAL_ROLE=y", "CONFIG_USB_MUSB_HDRC=y"])

    def core(self, d, name, body):
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(body)
        return p

    def test_core_verdicts_marker_and_release_hash(self):
        d = os.path.join(self.fe.root, "c")
        ours = self.core(d, "gpsp_libretro.so", b"\x7fELF..Start Link Connection..")
        other = self.core(d, "gambatte_libretro.so", b"\x7fELF..gambatte..")
        self.assertEqual(sr.core_verdict(other, set())[1], "pixeltether=no")
        self.assertEqual(sr.core_verdict(ours, set())[1], "pixeltether=yes (older build)")
        self.assertEqual(sr.core_verdict(ours, {sr._sha12(ours)})[1], "pixeltether=yes")
        self.assertEqual(sr.core_verdict(os.path.join(d, "missing.so"), set())[1], "pixeltether=unreadable")
        self.assertIn("252bc182ae53", sr.RELEASE_CORES)
        self.assertIn("978c2adf7286", sr.RELEASE_CORES)

    def test_cores_section_lists_ra_dir_backups_and_our_knulli_overlay(self):
        root = os.path.join(self.fe.root, "diag")
        conf = os.path.join(self.fe.root, "conf")
        self.core(os.path.join(root, "home/ark/.config/retroarch/cores"), "gpsp_libretro.so", b"plain gpsp")
        self.core(os.path.join(root, "opt/ra/cores"), "gambatte_libretro.so", b"..PixelTether link..")
        cfg = os.path.join(root, "home/ark/.config/retroarch/retroarch.cfg")
        with open(cfg, "w") as f:
            f.write('libretro_directory = "/opt/ra/cores"\n')
        self.core(os.path.join(root, "usr/lib/libretro"), "gpsp_pixeltether_libretro.so", b"Start Link Connection")
        os.makedirs(os.path.join(root, "run/pixeltether-ovl/upper/lib"))
        self.core(os.path.join(root, "userdata/system"), "custom.sh", b"# >>> PixelTether cores overlay >>>\n")
        self.core(os.path.join(conf, "backups"), "gpsp.bak", b"original gpsp")
        mi = os.path.join(self.fe.root, "proc", "self")
        up = os.path.realpath(os.path.join(root, "run/pixeltether-ovl"))
        self.core(mi, "mountinfo", ("40 25 0:50 / %s rw - tmpfs tmpfs rw,size=65536k\n"
                                    "41 25 0:51 / %s rw - overlay overlay rw,lowerdir=/usr/lib/libretro,"
                                    "upperdir=%s/upper/lib,workdir=%s/work/lib\n"
                                    % (up, os.path.realpath(os.path.join(root, "usr/lib/libretro")), up, up)).encode())
        with mock.patch.dict(os.environ, {"PT_DIAG_ROOT": root, "PT_PROC_DIR": os.path.join(self.fe.root, "proc"),
                                          "PIXELTETHER_CONF_DIR": conf}):
            txt = "\n".join(sr.sec_cores())
        self.assertIn("cores overlay: OURS (tmpfs /run/pixeltether-ovl, mounted on /usr/lib/libretro): NOT persistent, "
                      "gone after a reboot; boot hook in /userdata/system/custom.sh: yes", txt)
        self.assertIn("cores dir /usr/lib/libretro (known path) [our tmpfs overlay, non-persistent]: 1", txt)
        self.assertRegex(txt, r"gpsp_pixeltether_libretro\.so size=21 sha256=\w{12} pixeltether=yes \(older build\)")
        self.assertRegex(txt, r"cores dir /home/ark/.config/retroarch/cores .*\n  gpsp_libretro.so .* pixeltether=no")
        self.assertIn("cores dir /opt/ra/cores (libretro_directory in /home/ark/.config/retroarch/retroarch.cfg): 1", txt)
        self.assertRegex(txt, r"gambatte_libretro.so .* pixeltether=yes \(older build\)")
        self.assertRegex(txt, r"installer core backups .*backups: 1\n  gpsp.bak size=13 sha256=\w{12} pixeltether=no")

    def test_wpa_supplicant_without_ctrl_dir_is_dbus_only(self):
        import wifi_fixtures as wf
        st = [{"name": "connmand", "running": True}, {"name": "wpa_supplicant", "running": True}]
        with mock.patch("net_common.wpa_dirs", return_value=[os.path.join(self.fe.root, "nope")]):
            w = sr.wifi_summary(wf.KNULLI_FLIP_IW_LIST.splitlines(), st)
        self.assertEqual((w["stack"], w["wpa_ctrl"], w["ap"], w["p2p"], w["ap_concurrency"]),
                         ("connmand", "dbus-only", True, True, False))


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

    AWK_CASES = (("GNU ld (Linaro_Binutils-2017.05) 2.27.0.20170315", "GNU ld (Linaro_Binutils-2017.05) 2.27.0.20170315"),
                 ("inet6 2800:b20:1113:abcd::1/128 scope global", "inet6 <ip-1>/128 scope global"),
                 ("2001:0db8:85a3:0000:0000:8a2e:0370:7334", "<ip-2>"),
                 ("route 2800:b20::/32 via fe80::1%wlan0", "route <ip-3>/32 via fe80::<ip-4>%wlan0"),
                 ("fe80::ba27:ebff:fe12:3456%wlan0/64", "fe80::<ip-5>%wlan0/64"),
                 ("mapped ::ffff:203.0.113.9 end", "mapped <ip-6> end"),
                 ("peer [2800:b20:1113:5::7]:5000", "peer [<ip-7>]:5000"),
                 ("gw 10.1.2.3.", "gw <ip-8>."),
                 ("v1.2.3.4.5 1.2.3.4.so 10.0.0.256 a=10.1.2.3,b", "v1.2.3.4.5 1.2.3.4.so 10.0.0.256 a=<ip-8>,b"),
                 ("compatible: anbernic,rg353v, rockchip,rk3566", "compatible: anbernic,rg353v, rockchip,rk3566"),
                 ("uname: Linux rg353v 4.19", "uname: Linux rg353v 4.19"),
                 ("conf /userdata/system/batocera.conf", "conf /userdata/system/batocera.conf"),
                 ("host mybox seen, /etc/mybox.conf /home/johnsmith/x", "host <host> seen, /etc/mybox.conf /home/<user>/x"),
                 ("model: mybox board", "model: mybox board"),
                 ("std::string ::1 12:34:56 dc:a6:32:12:34:56", "std::string ::1 12:34:56 dc:a6:32:xx:xx:xx"),
                 ("\x1b)0\x1b[1;24rRetroArch 1.19.1\x1b[0m (Git 2a9b)\x07", "RetroArch 1.19.1 (Git 2a9b)"),
                 ("psk=hunter22 ssid=HomeNet", "psk=<secret>"))

    def awk_redact(self, awk):
        import shutil
        import subprocess
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.symlink(awk, os.path.join(d, "awk"))
        prog = ('S="$1"; eval "$(sed -n \'/^board_words() {/,/^}/p;/^redact() {/,/^}/p\' "$S")"; redact')
        env = dict(os.environ, PATH=d + ":" + os.environ.get("PATH", ""), PT_REDACT_HOSTS="rg353v mybox BATOCERA",
                   PT_REDACT_USER="johnsmith", PT_REDACT_KEEP="anbernic rg353v rockchip rk3566")
        inp = "\n".join(a for a, _ in self.AWK_CASES) + "\n"
        r = subprocess.run(["bash", "-c", prog, "x", SCRIPT], input=inp.encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.decode().splitlines()

    def test_shell_fallback_redactor_with_every_awk_found(self):
        import shutil
        awks = [a for a in (shutil.which("mawk"), shutil.which("gawk"), shutil.which("original-awk")) if a]
        bb = shutil.which("busybox")
        if not awks and not bb:
            self.skipTest("no awk")
        for awk in awks:
            with self.subTest(awk=awk):
                got = self.awk_redact(awk)
                for (raw, want), line in zip(self.AWK_CASES, got):
                    self.assertEqual(line, want, (awk, raw))
                for leak in ("2800", "b20:", "1113", "0db8", "203.0", "ebff", "HomeNet", "hunter22", "johnsmith"):
                    self.assertNotIn(leak, "\n".join(got), awk)

    def test_shell_fallback_runs_with_an_old_app_and_fills_the_pixeltether_section(self):
        import shutil
        import subprocess
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copy(SCRIPT, os.path.join(d, "PixelTether Diagnostics.sh"))
        app = os.path.join(d, "pixeltether")
        os.makedirs(os.path.join(app, "backend"))
        os.makedirs(os.path.join(app, "conf"))
        with open(os.path.join(app, "pixeltether.py"), "w") as f:
            f.write("# old app\n")
        with open(os.path.join(app, "backend", "contract.py"), "w") as f:
            f.write('APP_VERSION = "0.8"\n')
        with open(os.path.join(app, "conf", "settings.json"), "w") as f:
            f.write('{"language": "es", "wifi_psk": "hunter22", "theme": "dark"}\n')
        with open(os.path.join(app, "backend.log"), "w") as f:
            f.write("".join("line %d\n" % i for i in range(80)) + "peer 10.20.30.40 ssid=CafeWifi psk=topsecret\n")
        with open(os.path.join(app, "log.txt"), "w") as f:
            f.write("ui started\n")
        env = dict(os.environ, HOME=d)
        r = subprocess.run(["bash", os.path.join(d, "PixelTether Diagnostics.sh")], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:])
        out = open(os.path.join(app, "pixeltether-diag.txt"), encoding="utf-8", errors="replace").read()
        self.assertTrue(out.startswith(sr.HEADER + "\n"))
        self.assertIn("(shell fallback: app without sysreport.py (older version))", out)
        self.assertEqual([ln[6:] for ln in out.splitlines() if ln.startswith("##### ")], list(sr.SECTIONS))
        px = out.split("##### pixeltether", 1)[1]
        self.assertIn("app version: 0.8", px)
        self.assertIn("sysreport.py: missing", px)
        self.assertIn('"language": "es"', px)
        self.assertIn("backend.log (last 50)", px)
        self.assertIn("log.txt (last 50)", px)
        self.assertIn("line 79", px)
        self.assertNotIn("line 29\n", px)                   # the last 50 only
        for leak in ("hunter22", "10.20.30.40", "CafeWifi", "topsecret", "\x1b"):
            self.assertNotIn(leak, out)

    def test_script_never_reads_the_attributes_that_switch_the_role(self):
        """usb_host / usb_device / usb_null / hw_scan_debug may only appear in the rd() guard, in echoed text and
        in comments; the usbc0 loop reads otg_role only."""
        import broker
        txt = open(SCRIPT, encoding="utf-8").read()
        guard = [ln for ln in txt.splitlines() if ln.startswith("rd() {")]
        self.assertEqual(len(guard), 1)
        for name in broker.ACTION_ON_READ:
            self.assertIn(name, guard[0])
        for ln in txt.splitlines():
            s = ln.strip()
            if s.startswith("#") or ln.startswith("rd() {") or not any(n in ln for n in broker.ACTION_ON_READ):
                continue
            self.assertTrue(s.startswith('echo "== sunxi usbc0'), ln)       # a header text, never a read
        self.assertIn("for f in otg_role; do", txt)
        self.assertNotRegex(txt, r"\b(cat|tr|head|tail|rd)\b[^|\n]*/(usb_host|usb_device|usb_null|hw_scan_debug)\b")


if __name__ == "__main__":
    unittest.main()
