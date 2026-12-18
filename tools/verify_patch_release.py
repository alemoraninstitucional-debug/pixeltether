#!/usr/bin/env python3
"""Prove the PixelTether app accepts a packaged patch release BEFORE it is published (Melee, scripts/package_patch.sh).

  verify_patch_release.py <dist/cores/<id>-vX.Y.Z> <packaging/RELEASE-NOTES-<id>-vX.Y.Z.md> [--orig-bin FILE] [--launcher FILE]

Uses the app's own code (backend/melee.py, corecatalog.py, coreversion.py) on the REAL files:
  1. the release body is composed exactly like tools/publish_core.sh composes it (notes + SHA-256 + manifest block);
     coreversion.from_release_body must return a valid patch manifest equal to components.json;
  2. melee.verify_zip on the real patch zip (CRC, safe names, size and SHA-256 against the manifest, ELF aarch64);
  3. melee.candidates: the release is usable by this app version and ignored by an older one (min_app);
  4. a fake PortMaster folder (the official binary, the port's real Melee.sh launcher, NO disc) + melee.apply() with a
     fake downloader that serves the real zip: state patched, binary == manifest, original kept, hook added; then
     melee.remove() restores every byte. --orig-bin is the official melee.aarch64 of the upstream tag (never shipped,
     never a disc); without it step 4 is reported as NOT RUN and the exit code is 3.
Nothing is uploaded. Exit 0 = everything ran and passed."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BACKEND = os.path.join(ROOT, "src", "app", "pixeltether", "backend")
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.join(BACKEND, "tests"))

ARGS = {}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def slurp(*p):
    with open(os.path.join(*p), "rb") as f:
        return f.read()


class PatchRelease(unittest.TestCase):
    def setUp(self):
        import contract
        import melee
        import test_melee
        self.melee, self.contract, self.tm = melee, contract, test_melee
        self.tag = os.path.basename(ARGS["dir"].rstrip("/"))                     # melee-v1.0.0
        self.rel = os.path.join(ARGS["dir"], "release")
        with open(os.path.join(ARGS["dir"], "components.json")) as f:
            self.comp = json.load(f)
        self.zip_path = os.path.join(self.rel, self.comp["asset"])
        self.zip_bytes = slurp(self.zip_path)
        self.tmp = tempfile.mkdtemp(prefix="ptpatchverify_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_MELEE_ROOT": os.path.join(self.tmp, "fs"),
                                           "PIXELTETHER_STATUS": os.path.join(self.tmp, "run", "status.json")})
        env.start()
        self.addCleanup(env.stop)

    def body(self):
        """The release notes exactly as tools/publish_core.sh writes them."""
        notes = slurp(ARGS["notes"]).decode("utf-8")
        sums = slurp(ARGS["dir"], "SHA256SUMS").decode("utf-8")
        block = subprocess.check_output([sys.executable, os.path.join(ROOT, "packaging", "components.py"), "notes",
                                         os.path.join(ARGS["dir"], "components.json")]).decode("utf-8")
        return (notes + "\n## SHA-256\n```\n" + sums + "```\n\n"
                "Component manifest (read by the PixelTether app's core updater):\n\n" + block)

    def release(self, body=None):
        return {"tag_name": self.tag, "draft": False, "prerelease": True, "published_at": "2026-12-18T10:00:00Z",
                "body": self.body() if body is None else body,
                "assets": [{"name": self.comp["asset"], "size": len(self.zip_bytes), "digest": "sha256:" + sha(self.zip_bytes),
                            "browser_download_url": "https://dl.example/%s/%s" % (self.tag, self.comp["asset"])}]}

    def test_1_manifest_in_the_release_notes(self):
        import corecatalog
        import coreversion
        man = coreversion.from_release_body(self.body())
        self.assertIsNotNone(man, "the app ignores the manifest block of the release notes")
        self.assertEqual(man, corecatalog.validate_patch(self.comp))
        self.assertEqual((man["kind"], man["core"], man["version"]), ("patch", "melee", self.tag.split("-v")[1]))
        self.assertEqual(man["upstream_tag"], self.melee.UPSTREAM_TAG)
        self.assertEqual((man["orig_sha256"], man["orig_size"]), (self.melee.ORIG_SHA256, self.melee.ORIG_SIZE))
        self.assertIn(man["asset"], os.listdir(self.rel))
        print("manifest in notes: OK (%s, asset %s, min_app %s)" % (self.tag, man["asset"], man["min_app"]))

    def test_2_verify_zip_on_the_real_zip(self):
        import coreversion
        man = coreversion.from_release_body(self.body())
        data = self.melee.verify_zip(self.zip_path, man)
        want = man["files"][man["binary"]]
        self.assertEqual((len(data), sha(data)), (want["size"], want["sha256"]))
        print("verify_zip: OK (%s, %d bytes, sha256 %s)" % (man["binary"], len(data), sha(data)))

    def test_3_candidates_respect_min_app(self):
        rels = [self.release()]
        with mock.patch.object(self.contract, "APP_VERSION", self.comp["min_app"]):
            c = self.melee.candidates(rels)
        self.assertEqual(len(c), 1, "the app at min_app does not offer the patch")
        self.assertEqual((c[0]["tag"], c[0]["size"], c[0]["digest"]), (self.tag, len(self.zip_bytes), "sha256:" + sha(self.zip_bytes)))
        with mock.patch.object(self.contract, "APP_VERSION", "0.10.17"):
            self.assertEqual(self.melee.candidates(rels), [], "an older app must ignore it")
        import coreversion
        self.assertGreaterEqual(coreversion.parse(self.contract.APP_VERSION), coreversion.parse(self.comp["min_app"]))
        print("candidates: OK (offered at app %s, ignored by 0.10.17)" % self.comp["min_app"])

    def test_4_apply_and_remove_on_a_fake_portmaster_folder(self):
        orig_path = ARGS.get("orig_bin")
        if not orig_path or not os.path.isfile(orig_path):
            self.skipTest("NOT RUN: no --orig-bin (the official melee.aarch64 of %s)" % self.melee.UPSTREAM_TAG)
        orig = slurp(orig_path)
        self.assertEqual((sha(orig), len(orig)), (self.comp["orig_sha256"], self.comp["orig_size"]), "--orig-bin is not the official binary")
        launcher = slurp(ARGS["launcher"]) if ARGS.get("launcher") else self.tm.STOCK_SH.encode()
        ports = os.path.join(self.tmp, "ports")
        app = os.path.join(ports, "pixeltether")
        os.makedirs(os.path.join(app, "backend"))
        gd = os.path.join(ports, "melee")
        os.makedirs(os.path.join(gd, "assets"))
        os.makedirs(os.path.join(gd, "libs.aarch64"))
        with open(os.path.join(gd, "melee.aarch64"), "wb") as f:
            f.write(orig)
        os.chmod(os.path.join(gd, "melee.aarch64"), 0o755)
        with open(os.path.join(gd, "version.txt"), "w") as f:
            f.write(self.melee.UPSTREAM_TAG + "\n")
        with open(os.path.join(gd, "melee.ini"), "w") as f:
            f.write("[video]\nfoo=1\n")
        with open(os.path.join(ports, "Melee.sh"), "wb") as f:
            f.write(launcher)
        os.chmod(os.path.join(ports, "Melee.sh"), 0o755)
        env = mock.patch.dict(os.environ, {"PT_UPDATE_APP_DIR": app})
        env.start()
        self.addCleanup(env.stop)
        fake = self.tm.Fake([self.release()], {"https://dl.example/%s/%s" % (self.tag, self.comp["asset"]): self.zip_bytes})
        st0 = self.melee.status()
        self.assertEqual((st0["state"], st0["tag"]), ("original", self.melee.UPSTREAM_TAG))
        out = self.melee.apply(fetcher=fake)
        self.assertTrue(out["applied"])
        self.assertEqual(out["state"], "patched")
        want = self.comp["files"][self.comp["binary"]]
        self.assertEqual(sha(slurp(gd, "melee.aarch64")), want["sha256"])
        self.assertEqual(slurp(gd, "melee.aarch64.orig"), orig)
        self.assertEqual(out["patch"]["version"], self.comp["version"])
        self.assertTrue(out["hook"], "Melee.sh has no PixelTether hook line (the real launcher was not recognised)")
        self.assertTrue(os.path.isfile(os.path.join(gd, "pixeltether", "prelaunch.sh")))
        self.assertEqual(slurp(gd, "melee.ini"), b"[video]\nfoo=1\n")
        out = self.melee.remove()
        self.assertTrue(out["removed"] and out["restored"])
        self.assertEqual(slurp(gd, "melee.aarch64"), orig)
        self.assertEqual(slurp(ports, "Melee.sh"), launcher)
        self.assertEqual(self.melee.status()["state"], "original")
        print("apply + remove on a fake PortMaster folder: OK (patched, original kept, hook added, everything restored byte for byte)")


def main(argv):
    args = list(argv)
    pos = []
    while args:
        a = args.pop(0)
        if a == "--orig-bin":
            ARGS["orig_bin"] = args.pop(0)
        elif a == "--launcher":
            ARGS["launcher"] = args.pop(0)
        else:
            pos.append(a)
    if len(pos) != 2:
        print(__doc__)
        return 2
    ARGS["dir"], ARGS["notes"] = pos
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PatchRelease)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    if not res.wasSuccessful():
        return 1
    if res.skipped:
        print("NOT RUN: %s" % "; ".join(r for _, r in res.skipped))
        return 3
    print("ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
