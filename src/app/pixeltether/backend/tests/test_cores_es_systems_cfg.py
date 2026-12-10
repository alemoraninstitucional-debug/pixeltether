"""ArkOS / dArkOS: the PixelTether cores are added to EmulationStation's core list on install (es_systems_cfg
registrar), so a link core that is a separate file (NES / SNES / Neo Geo) is selectable. Uses an excerpt of the real
dArkOS es_systems.cfg (fakes_fw/darkos_es_systems_excerpt.cfg): two systems named "snes" (SuFami Turbo first, then
the real SNES at /roms/snes/), sfc, nes, gba, gb. Simulated firmware tree only: not a device result."""
import os
import re
import unittest
from unittest import mock

from cores_testlib import FwBase  # noqa: I001  (sets sys.path)
import cores  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
EXCERPT = os.path.join(HERE, "..", "fakes_fw", "darkos_es_systems_excerpt.cfg")
ES = "/etc/emulationstation/es_systems.cfg"
USER_ES = "/home/ark/.emulationstation/es_systems.cfg"


def _block(text, name, path):
    for m in re.finditer(r"<system>.*?</system>", text, re.S):
        b = m.group(0)
        if re.search(r"<name>%s</name>" % name, b) and path in b:
            return b
    raise AssertionError("no %s block with %s" % (name, path))


def _ra_list(block):
    m = re.search(r'<emulator name="retroarch">\s*<cores>(.*?)</cores>', block, re.S)
    return re.findall(r"<core>([^<]+)</core>", m.group(1))


def _ra32_list(block):
    m = re.search(r'<emulator name="retroarch32">\s*<cores>(.*?)</cores>', block, re.S)
    return re.findall(r"<core>([^<]+)</core>", m.group(1)) if m else None


class DarkosEsSystemsCfg(FwBase):
    kind = "darkos"

    def setUp(self):
        super().setUp()
        with open(EXCERPT, encoding="utf-8") as f:
            self.orig = f.read()
        self.write(ES, self.orig)
        self.ctx = cores.Ctx(self.root, self.app)          # resets CORES (load_catalog): patch after it
        snes = dict(cores.CORES["gpsp"], short="snes_pixeltether", systems=["snes", "sfc"])
        nes = dict(cores.CORES["gpsp"], short="nes_pixeltether", systems=["nes"])
        p = mock.patch.dict(cores.CORES, {"snes": snes, "nes": nes})
        p.start()
        self.addCleanup(p.stop)
        self.reg = cores.REGISTRARS["es_systems_cfg"]

    def apply(self, keys):
        man = {"registrations": {}}
        plans = self.reg.plan(self.ctx, keys, man)
        txn = cores.Txn(self.ctx)
        cores._apply_registrations(self.ctx, txn, man, plans)
        txn.commit()
        return man

    def text(self, rel=ES):
        return self.read(rel).decode()

    def test_real_snes_block_only_last_entry_retroarch32_untouched(self):
        self.apply(["snes", "nes"])
        t = self.text()
        snes = _block(t, "snes", "/roms/snes/")
        self.assertEqual(_ra_list(snes)[-1], "snes_pixeltether")
        self.assertEqual(_ra_list(snes)[0], _ra_list(_block(self.orig, "snes", "/roms/snes/"))[0])  # default stays
        self.assertNotIn("pixeltether", _block(t, "snes", "/roms/sufami/"))
        self.assertEqual(_ra_list(_block(t, "sfc", "/roms/sfc/"))[-1], "snes_pixeltether")
        self.assertEqual(_ra_list(_block(t, "nes", "/roms/nes/"))[-1], "nes_pixeltether")
        for name, path in (("snes", "/roms/snes/"), ("sfc", "/roms/sfc/")):
            self.assertEqual(_ra32_list(_block(t, name, path)), _ra32_list(_block(self.orig, name, path)))
        self.assertTrue(self.reg.verify(self.ctx, "es_systems_cfg", ["snes", "nes"]))

    def test_twice_adds_no_duplicate(self):
        self.apply(["snes"])
        self.assertEqual(self.reg.plan(self.ctx, ["snes"], {"registrations": {}}), [])
        self.assertEqual(self.text().count("<core>snes_pixeltether</core>"), 2)  # snes + sfc

    def test_user_file_wins(self):
        self.write(USER_ES, self.orig)
        self.apply(["snes"])
        self.assertIn("snes_pixeltether", self.text(USER_ES))
        self.assertNotIn("pixeltether", self.text(ES))

    def test_unregister_removes_only_our_lines(self):
        man = self.apply(["snes", "nes"])
        reg = man["registrations"]["es_systems_cfg"]
        txn = cores.Txn(self.ctx)
        self.reg.unregister(self.ctx, txn, reg, {"snes", "nes"})
        txn.commit()
        self.assertEqual(self.text(), self.orig)                          # byte-identical when nothing else changed

    def test_unregister_keeps_a_later_user_edit(self):
        man = self.apply(["snes"])
        self.write(ES, self.text().replace("<core>chimerasnes</core>", "<core>chimerasnes</core><core>mine</core>"))
        txn = cores.Txn(self.ctx)
        self.reg.unregister(self.ctx, txn, man["registrations"]["es_systems_cfg"], {"snes"})
        txn.commit()
        t = self.text()
        self.assertNotIn("pixeltether", t)
        self.assertIn("<core>mine</core>", t)

    def test_pick_prefers_matching_path_among_duplicates(self):
        m = cores._es_find(self.orig, "snes")
        self.assertIn("/roms/snes/", m.group(0))
        self.assertIn("/roms/nes/", cores._es_find(self.orig, "nes").group(0))   # unique name: unchanged behavior


if __name__ == "__main__":
    unittest.main()
