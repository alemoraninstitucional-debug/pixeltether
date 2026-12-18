"""RetroArch core options our link cores need on handhelds (cores.RA_CORE_OPTS): N64 gets muOS's Mupen64Plus-Next
values in <config>/<library name>/<library name>.opt, only for keys not set already; other cores get no .opt."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cores  # noqa: E402

N64 = "PixelTether Link (Mupen64Plus-Next)"


class Ctx(object):
    def __init__(self, root):
        self.root, self.ra = root, None

    def full(self, p):
        return os.path.join(self.root, p.lstrip("/"))


class CoreOpts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfgdir = os.path.join(self.tmp.name, "opt/muos/share/info/config")
        os.makedirs(self.cfgdir)
        open(os.path.join(self.cfgdir, "retroarch.cfg"), "w").write('video_driver = "gl"\n')
        self.ctx = Ctx(self.tmp.name)

    def opt_path(self, name):
        return os.path.join(self.cfgdir, "config", name, name + ".opt")

    def plans(self, names):
        return {p["target"]: p for p in cores._ra_tune_plan(self.ctx, set(names))}

    def test_n64_gets_muos_values(self):
        pl = self.plans([N64])
        self.assertIn(self.opt_path(N64), pl)
        txt = pl[self.opt_path(N64)]["new"].decode()
        for line in ('mupen64plus-43screensize = "320x240"', 'mupen64plus-ThreadedRenderer = "True"',
                     'mupen64plus-cpucore = "dynamic_recompiler"', 'mupen64plus-rsp-plugin = "hle"',
                     'mupen64plus-FrameDuping = "True"', 'mupen64plus-alt-map = "False"'):
            self.assertIn(line, txt)
        self.assertFalse(txt.startswith("#"), "RetroArch rewrites .opt files: no comment line")
        self.assertIn(os.path.join(self.cfgdir, "config", N64, N64 + ".cfg"), pl, "the low-latency .cfg as before")

    def test_user_values_win(self):
        p = self.opt_path(N64)
        os.makedirs(os.path.dirname(p))
        open(p, "w").write('mupen64plus-43screensize = "640x480"\n')
        txt = self.plans([N64])[p]["new"].decode()
        self.assertIn('mupen64plus-43screensize = "640x480"', txt)
        self.assertNotIn('mupen64plus-43screensize = "320x240"', txt)
        self.assertIn('mupen64plus-ThreadedRenderer = "True"', txt)

    def test_complete_file_needs_no_change(self):
        p = self.opt_path(N64)
        os.makedirs(os.path.dirname(p))
        open(p, "w").write("".join('%s = "%s"\n' % kv for kv in cores.RA_CORE_OPTS[N64]))
        self.assertNotIn(p, self.plans([N64]))

    def test_psx_and_neogeo_get_speed_values_not_the_link_cores_own(self):
        psx = "PixelTether Link (PCSX-ReARMed)"
        txt = self.plans([psx])[self.opt_path(psx)]["new"].decode()
        self.assertIn('pcsx_rearmed_psxclock = "57"', txt)
        for forced in ("cd_readahead", "spu_thread", "drc_thread", "gpu_thread_rendering", "frameskip_type", "multitap"):
            self.assertNotIn("pcsx_rearmed_" + forced + " ", txt)          # the link core forces these itself
        neo = "PixelTether Link (FBNeo)"
        txt = self.plans([neo])[self.opt_path(neo)]["new"].decode()
        self.assertIn('fbneo-samplerate = "44100"', txt)
        self.assertNotIn("neogeo-mode", txt)

    def test_other_cores_get_no_opt(self):
        name = "PixelTether Link (FCEUmm)"
        pl = self.plans([name])
        self.assertNotIn(self.opt_path(name), pl)


if __name__ == "__main__":
    unittest.main()
