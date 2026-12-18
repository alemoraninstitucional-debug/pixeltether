"""v0.8.2, all against fakes (local):
- Wi-Fi rooms: `wifi-direct listen --ask` (the room host answers "<name> wants to link. Accept?": non-automatic
  pairing on the host only), the console name travels in the pairing hello ("nm", ignored by older peers);
- duplicate cores: leftovers of 0.6 / 0.7 / 0.8.0 / 0.8.1 (an older .info folder, another cores folder, temp
  files of an interrupted install, core copies in the updater's <app>/.bak) end with exactly one core + one info
  per core, foreign files are never touched, and a second run changes nothing (muOS, ArkOS, Knulli trees)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "fakes_fw"))
from cores_testlib import FwBase  # noqa: E402,I001
import cores  # noqa: E402
import net_pair  # noqa: E402
import updater  # noqa: E402

ELF_OURS = b"\x7fELF-old-build-PixelTether-v0.7-" + b"x" * 64
ELF_FOREIGN = b"\x7fELF-someone-elses-core-" + b"y" * 64
INFO_OURS = 'display_name = "PixelTether Link (gpSP)"\n'


class PairingNames(unittest.TestCase):
    def pair(self, na, nb):
        a, b = net_pair.Pairing(auto=False, name=na), net_pair.Pairing(auto=True, name=nb)
        for d in a.tick():
            for r in b.on_message(d):
                a.on_message(r)
        for d in b.tick():
            a.on_message(d)
        return a, b

    def test_names_travel_in_the_hello(self):
        a, b = self.pair("Alpha", "Beta")
        self.assertEqual((a.peer_name, b.peer_name), ("Beta", "Alpha"))
        self.assertEqual(a.view()["peer_name"], "Beta")
        self.assertEqual(a.state, "pending", "the room host waits for its user")
        self.assertFalse(a.view()["local_confirmed"])
        self.assertTrue(b.view()["local_confirmed"], "the guest consented by choosing the room")

    def test_old_peer_without_name_and_bad_names(self):
        a, b = self.pair("Alpha", None)
        self.assertIsNone(a.peer_name)
        self.assertEqual(b.peer_name, "Alpha")
        for bad in ("x" * 40, "a\nb", "<script>", "", 5, "-lead"):
            self.assertIsNone(net_pair.clean_name(bad), bad)
        self.assertEqual(net_pair.clean_name("blue123-ab12"), "blue123-ab12")


class ListenAsk(unittest.TestCase):
    def test_listen_ask_request(self):
        import ptctl
        import net_wfd
        got = []
        with mock.patch.object(ptctl, "stop_stale_session", return_value=None), \
                mock.patch.object(net_wfd, "wifi_direct_mode", return_value="nmcli-ap"), \
                mock.patch.object(ptctl, "start_daemon", side_effect=lambda req: got.append(req) or ({}, 0)):
            ptctl.cmd_wifi_direct(["listen", "--ask"])
            ptctl.cmd_wifi_direct(["listen"])
        self.assertEqual(got[0], {"transport": "wifi-direct", "action": "listen", "ask": True, "keep_prep": True})
        self.assertNotIn("ask", got[1])


class Leftovers:
    """Mixin: seed leftovers of older versions, then install / tidy / uninstall."""
    info_old = None            # an info folder an older version used
    core_old = None            # another cores folder an older version used

    def seed(self):
        self.foreign = []
        if self.info_old:
            self.write(self.info_old + "/gpsp_pixeltether_libretro.info", INFO_OURS)           # 0.7
        if self.core_old:
            self.write(self.core_old + "/gpsp_pixeltether_libretro.so", ELF_OURS)              # 0.6
            self.write(self.core_old + "/gambatte_pixeltether_libretro.so", ELF_FOREIGN)       # not ours
            self.foreign.append(self.core_old + "/gambatte_pixeltether_libretro.so")
            self.write(self.core_old + "/gpsp_libretro.so", ELF_FOREIGN)                       # stock: never looked at
        bak = os.path.join(self.app, ".bak", "cores", "aarch64", "glibc2.28")                  # 0.8.1 updater
        os.makedirs(bak, exist_ok=True)
        for fn in ("gpsp_pixeltether_libretro.so", "gpsp_pixeltether_libretro.info"):
            with open(os.path.join(bak, fn), "wb") as f:
                f.write(ELF_OURS)

    def ours(self):
        """Our core / info files by name (foreign ones excepted), outside the overlay upper dir (a view)."""
        out = []
        for base, _d, files in os.walk(self.root):
            for fn in files:
                rel = "/" + os.path.relpath(os.path.join(base, fn), self.root)
                if cores.OUR_FILE_RE.match(fn) and rel not in self.foreign and not rel.startswith("/run/pixeltether-ovl"):
                    out.append(rel)
        return sorted(out)

    def check_once(self):
        self.seed()
        tmp_left = None
        if self.core_dir:                          # 0.8.0: an install interrupted after the temp copy
            tmp_left = self.core_dir + "/.gpsp_pixeltether_libretro.so.pt-tmp4242"
            self.write(tmp_left, ELF_OURS)
        rc, r = self.run_cmd("install")
        self.assertEqual(rc, 0, r)
        files = self.ours()
        self.assertEqual(len([p for p in files if p.endswith(".so")]), 2, files)
        self.assertEqual(len([p for p in files if p.endswith(".info")]), 2, files)
        self.assertTrue(r["leftovers_removed"])
        for p in self.foreign:
            self.assertEqual(self.read(p), ELF_FOREIGN, "foreign file untouched")
        self.assertEqual(self.read(self.core_old + "/gpsp_libretro.so"), ELF_FOREIGN) if self.core_old else None
        self.assertFalse(updater.strip_cores(os.path.join(self.app, ".bak")), ".bak holds no cores any more")
        with open(self.conf("cores.log")) as f:
            self.assertIn("cores tidy: removed leftover", f.read())
        snap = self.tree_snapshot()
        rc, r2 = self.run_cmd("tidy")
        self.assertEqual((rc, r2["removed"], r2["bak_removed"]), (0, [], []), "running it again changes nothing")
        self.assertEqual(self.tree_snapshot(), snap)
        rc, c = self.run_cmd("census")
        self.assertEqual((c["count"], c["leftovers"]), (2, []))
        self.assertEqual(sorted(x["path"] for x in c["foreign"]),
                         sorted(os.path.realpath(os.path.join(self.root, p.lstrip("/"))) for p in self.foreign))
        rc, u = self.run_cmd("uninstall")
        self.assertEqual(rc, 0, u)
        self.assertEqual([p for p in self.ours()], [], "uninstall leaves nothing of ours")
        for p in self.foreign:
            self.assertEqual(self.read(p), ELF_FOREIGN)


class MuosLeftovers(Leftovers, FwBase):
    kind = "muos"
    info_old = "/opt/muos/share/info/core_info"
    core_old = "/mnt/mmc/MUOS/core"
    core_dir = "/opt/muos/share/core"

    def setUp(self):
        FwBase.setUp(self)
        os.makedirs(os.path.join(self.root, "opt/muos/share/emulator/retroarch/info"))   # muOS 2601+ info folder

    def test_leftovers_from_older_versions(self):
        self.check_once()
        self.assertFalse(os.path.exists(os.path.join(self.root, self.info_old.lstrip("/"),
                                                     "gpsp_pixeltether_libretro.info")))

    def test_census_before_tidy_lists_the_duplicates(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.write(self.info_old + "/gambatte_pixeltether_libretro.info", INFO_OURS)
        rc, c = self.run_cmd("census")
        self.assertEqual([os.path.basename(x["path"]) for x in c["leftovers"]], ["gambatte_pixeltether_libretro.info"])

    def test_tidy_failure_rolls_back(self):
        self.assertEqual(self.run_cmd("install")[0], 0)
        self.write(self.info_old + "/gpsp_pixeltether_libretro.info", INFO_OURS)
        self.write(self.core_old + "/gpsp_pixeltether_libretro.so", ELF_OURS)
        real = os.rename
        n = []

        def flaky(a, b):
            n.append(a)
            if len(n) == 2:
                raise OSError(13, "denied")
            return real(a, b)
        with mock.patch.object(cores.os, "rename", flaky):
            rc, r = self.run_cmd("tidy")
        self.assertEqual(rc, 1)
        self.assertEqual(self.read(self.info_old + "/gpsp_pixeltether_libretro.info"), INFO_OURS.encode())
        self.assertEqual(self.read(self.core_old + "/gpsp_pixeltether_libretro.so"), ELF_OURS)


class ArkosLeftovers(Leftovers, FwBase):
    kind = "arkos"
    info_old = None
    core_old = "/opt/retroarch/cores32"
    core_dir = None

    def test_leftovers_from_older_versions(self):
        self.check_once()


class KnulliLeftovers(Leftovers, FwBase):
    kind = "knulli"
    info_old = None
    core_old = "/userdata/cores"
    core_dir = None

    def setUp(self):
        FwBase.setUp(self)
        from test_cores_knulli_overlay import FakeMounts
        self.m = FakeMounts(self.root)
        for p in self.m.patch():
            p.start()
            self.addCleanup(p.stop)

    def test_leftovers_from_older_versions(self):
        self.check_once()


class ApChannel(unittest.TestCase):
    """The room asks for 2.4 GHz channel 6 (non-DFS, legal everywhere); when NetworkManager refuses, one retry
    without it."""
    def run_add(self, fail_fixed):
        import broker
        seen = []

        def checked(argv, timeout=None):
            seen.append(list(argv))
            if fail_fixed and "802-11-wireless.channel" in seen[-2 if argv[1] == "-w" else -1]:
                return 4, "Error: channel not supported"
            return 0, ""
        with mock.patch.object(broker, "_checked", side_effect=checked),                 mock.patch.object(broker, "_exec", return_value=(0, "")):
            rc, _ = broker.nm_ap_up("wlan0", "PixelTether-Test-1234", "secretpass1")
        return rc, seen

    def test_fixed_channel_first(self):
        rc, seen = self.run_add(False)
        self.assertEqual(rc, 0)
        self.assertEqual(len(seen), 2)
        self.assertIn("802-11-wireless.channel", seen[0])
        self.assertEqual(seen[0][seen[0].index("802-11-wireless.channel") + 1], "6")
        self.assertEqual(seen[0][seen[0].index("802-11-wireless.band") + 1], "bg")

    def test_retry_without_channel(self):
        rc, seen = self.run_add(True)
        self.assertEqual(rc, 0)
        adds = [a for a in seen if a[1] == "connection"]
        self.assertEqual(len(adds), 2)
        self.assertNotIn("802-11-wireless.channel", adds[1])

    def test_station_never_sets_a_channel(self):
        import broker
        seen = []
        with mock.patch.object(broker, "_checked", side_effect=lambda a, timeout=None: seen.append(a) or (0, "")),                 mock.patch.object(broker, "_exec", return_value=(0, "")):
            broker.nm_wifi_join("wlan0", "PixelTether-Test-1234", "secretpass1")
        self.assertNotIn("802-11-wireless.channel", seen[0])


class UpdaterBak(unittest.TestCase):
    def test_strip_cores_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as t:
            for rel in ("cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so",
                        "cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.info", "ui/app.py", "bin/aarch64/pt_probe"):
                p = os.path.join(t, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").close()
            self.assertEqual(updater.strip_cores(t), 2)
            self.assertTrue(os.path.isfile(os.path.join(t, "ui/app.py")))
            self.assertTrue(os.path.isfile(os.path.join(t, "bin/aarch64/pt_probe")))
            self.assertEqual(updater.strip_cores(t), 0)


if __name__ == "__main__":
    unittest.main()
