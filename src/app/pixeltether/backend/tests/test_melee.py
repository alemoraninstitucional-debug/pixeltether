"""Melee PortMaster port + the PixelTether patch (backend/melee.py): finder, status states, apply / remove round trip
on a fake port folder, refusals (SHA mismatch, wrong tag), the Melee.sh hook (idempotent, restored), the helper
script run by a real shell, the pre-launch exit codes and the catalog manifest. Fake releases and files only."""
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import corecatalog  # noqa: E402
import coreversion  # noqa: E402
import melee  # noqa: E402
import ptctl  # noqa: E402
import updater  # noqa: E402

ELF_HEAD = b"\x7fELF\x02\x01\x01" + b"\x00" * 9 + b"\x03\x00" + (183).to_bytes(2, "little")   # PIE, aarch64
STOCK = ELF_HEAD + b"stock-binary-v1" * 50
STOCK2 = ELF_HEAD + b"stock-binary-v2-after-portmaster-update" * 50
OURS = ELF_HEAD + b"pixeltether-melee-build" * 60
TAG1, TAG2 = "portmaster-20261022-f95da42", "portmaster-20270105-abc1234"
STOCK_SH = """#!/bin/bash
# PortMaster launcher of the port
XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
GAMEDIR="$(cd "$(dirname "$0")" && pwd)/melee"
cd "$GAMEDIR"
chmod +x "$GAMEDIR/melee.aarch64"
echo "launching with MODE=${PT_MELEE_MODE:-none}" >> "$GAMEDIR/run.log"
"$GAMEDIR/melee.aarch64" 2>&1 | tee -a "$GAMEDIR/run.log"
"""
FAKE_GAME = "#!/bin/sh\necho game-ran mode=${PT_MELEE_MODE:-none} map=${PT_MELEE_MAP:-none}\n"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def manifest(version="1.0.0", tag=TAG1, orig=STOCK, ours=OURS, asset=None, **over):
    m = {"schema": 1, "kind": "patch", "core": "melee", "name": "Melee patch", "version": version, "min_app": "0.1.0",
         "asset": asset or "melee-patch-%s.zip" % version, "upstream_tag": tag, "orig_sha256": sha(orig),
         "orig_size": len(orig), "binary": "melee.aarch64",
         "files": {"melee.aarch64": {"sha256": sha(ours), "size": len(ours)}}}
    m.update(over)
    return m


def patch_zip(ours=OURS, top="melee-patch"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        zi = zipfile.ZipInfo(top + "/melee.aarch64")
        zi.external_attr = 0o100755 << 16
        z.writestr(zi, ours)
    return buf.getvalue()


def release(man, blob, body_override=None, tag=None):
    body = body_override if body_override is not None else "notes\n```json pixeltether-components\n%s\n```\n" % json.dumps(man)
    return {"tag_name": tag or "melee-v%s" % man["version"], "draft": False, "prerelease": True,
            "published_at": "2026-12-18T10:00:00Z", "body": body,
            "assets": [{"name": man["asset"], "size": len(blob), "digest": "sha256:" + sha(blob),
                        "browser_download_url": "https://dl.example/%s/%s" % (man["version"], man["asset"])}]}


class Fake(object):
    def __init__(self, releases, blobs):
        self.releases, self.blobs, self.urls = releases, blobs, []

    def __call__(self, url, dest=None, limit=1 << 30, accept=None, timeout=None):
        self.urls.append(url)
        data = json.dumps(self.releases).encode() if url == updater.API_URL else self.blobs[url]
        return updater._read_into(io.BytesIO(data).read, dest, limit)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ptmelee_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_MELEE_ROOT": os.path.join(self.tmp, "fs"),
                                                "PIXELTETHER_STATUS": os.path.join(self.tmp, "run", "status.json")})
        self.env.start()
        self.addCleanup(self.env.stop)
        # the fake stock binaries are not the real official one: the built-in SHA would call them "patch_outdated";
        # these tests model "original not known offline" (the manifest's orig_sha256 decides), as the release does
        known = mock.patch.dict(melee.KNOWN_ORIGINALS, {melee.UPSTREAM_TAG: {"size": melee.ORIG_SIZE, "sha256": ""}})
        known.start()
        self.addCleanup(known.stop)
        self.ports =os.path.join(self.tmp, "ports")                    # <ports>/pixeltether (the app) + <ports>/melee
        self.app = os.path.join(self.ports, "pixeltether")
        os.makedirs(os.path.join(self.app, "backend"))
        os.environ["PT_UPDATE_APP_DIR"] = self.app

    def install_port(self, root=None, binary=STOCK, launcher_dir=None, launcher=STOCK_SH, version="1.0"):
        root = root or self.ports
        gd = os.path.join(root, "melee")
        os.makedirs(os.path.join(gd, "assets"), exist_ok=True)
        os.makedirs(os.path.join(gd, "libs.aarch64"), exist_ok=True)
        with open(os.path.join(gd, "melee.aarch64"), "wb") as f:
            f.write(binary)
        os.chmod(os.path.join(gd, "melee.aarch64"), 0o755)
        for n, c in (("version.txt", version + "\nextra\n"), ("melee.ini", "[video]\nfoo=1\n")):
            with open(os.path.join(gd, n), "w") as f:
                f.write(c)
        if launcher is not None:
            ld = launcher_dir or root
            os.makedirs(ld, exist_ok=True)
            with open(os.path.join(ld, "Melee.sh"), "w") as f:
                f.write(launcher)
            os.chmod(os.path.join(ld, "Melee.sh"), 0o755)
        return gd

    def feed(self, *pairs):
        """Fake release list from (manifest, zip bytes) pairs."""
        rels = [release(m, b) for m, b in pairs]
        blobs = {r["assets"][0]["browser_download_url"]: b for r, (m, b) in zip(rels, pairs)}
        return Fake(rels, blobs)

    def slurp(self, *p):
        with open(os.path.join(*p), "rb") as f:
            return f.read()


class Finder(Base):
    def test_next_to_the_app(self):
        gd = self.install_port()
        port = melee.find_port()
        self.assertEqual((port["gamedir"], port["bin"]), (gd, os.path.join(gd, "melee.aarch64")))
        self.assertEqual(port["launcher"], os.path.join(self.ports, "Melee.sh"))

    def test_known_firmware_roots(self):
        shutil.rmtree(self.app)
        fs = os.environ["PT_MELEE_ROOT"]
        for root in ("/roms/ports", "/roms2/ports", "/storage/roms/ports", "/userdata/roms/ports", "/mnt/sdcard/ports"):
            tree = os.path.join(fs, root.lstrip("/"))
            gd = self.install_port(root=tree)
            self.assertEqual(melee.find_port()["gamedir"], gd, root)
            shutil.rmtree(tree)

    def test_muos_launcher_in_roms_ports_game_in_ports(self):
        shutil.rmtree(self.app)
        fs = os.environ["PT_MELEE_ROOT"]
        gd = self.install_port(root=os.path.join(fs, "mnt/mmc/ports"), launcher_dir=os.path.join(fs, "mnt/mmc/ROMS/Ports"))
        port = melee.find_port()
        self.assertEqual(port["gamedir"], gd)
        self.assertEqual(port["launcher"], os.path.join(fs, "mnt/mmc/ROMS/Ports/Melee.sh"))

    def test_not_installed_and_folder_without_binary(self):
        self.assertIsNone(melee.find_port())
        os.makedirs(os.path.join(self.ports, "melee", "assets"))
        self.assertIsNone(melee.find_port())
        st = melee.status()
        self.assertEqual((st["installed"], st["state"]), (False, "not_installed"))


class Status(Base):
    def test_original_known_from_cache(self):
        self.install_port()
        melee.save_cache([manifest()])
        st = melee.status()
        self.assertEqual((st["state"], st["tag"], st["orig_known"]), ("original", TAG1, True))
        self.assertEqual(st["port"]["version"], "1.0")
        self.assertTrue(st["available"]["matches_installed"])
        self.assertFalse(st["hook"])

    def test_unknown_original_with_nothing_to_compare(self):
        self.install_port()
        st = melee.status()
        self.assertEqual((st["state"], st["orig_known"]), ("original", False))

    def test_patch_outdated_after_portmaster_update(self):
        self.install_port(binary=STOCK2)
        melee.save_cache([manifest()])
        st = melee.status()
        self.assertEqual(st["state"], "patch_outdated")
        self.assertFalse(st["available"]["matches_installed"])

    def test_disc_image_is_only_listed_never_read(self):
        gd = self.install_port()
        for n in ("Melee.iso", "other.RVZ", "notes.txt", "x.gcm", "y.ciso"):
            with open(os.path.join(gd, "assets", n), "wb") as f:
                f.write(b"disc")
        seen = []
        real = melee.sha256_file
        melee.sha256_file = lambda p: (seen.append(p), real(p))[1]
        self.addCleanup(setattr, melee, "sha256_file", real)
        st = melee.status()
        self.assertTrue(st["disc"]["present"])
        self.assertEqual(st["disc"]["names"], ["Melee.iso", "other.RVZ", "x.gcm", "y.ciso"])
        self.assertTrue(all("assets" not in p for p in seen), seen)
        self.assertEqual(st["assets_path"], os.path.join(gd, "assets"))

    def test_no_disc(self):
        self.install_port()
        self.assertFalse(melee.status()["disc"]["present"])

    def test_check_online_fills_cache_and_available(self):
        self.install_port()
        fk = self.feed((manifest(), patch_zip()))
        st = melee.status(check=True, fetcher=fk)
        self.assertEqual(st["state"], "original")
        self.assertEqual(st["available"]["version"], "1.0.0")
        self.assertEqual(melee.load_cache()[0]["upstream_tag"], TAG1)
        self.assertEqual(melee.status()["available"]["version"], "1.0.0")          # next, offline

    def test_check_offline_error_is_reported_not_raised(self):
        self.install_port()

        def boom(*a, **k):
            raise updater.UpdateError("msg.update_offline", "no route")
        st = melee.status(check=True, fetcher=boom)
        self.assertEqual(st["check_error"], "msg.update_offline")
        self.assertEqual(st["state"], "original")


class ApplyRemove(Base):
    def apply_ok(self, **kw):
        gd = self.install_port(**kw)
        fk = self.feed((manifest(), patch_zip()))
        out = melee.apply(fetcher=fk)
        return gd, out

    def test_round_trip_on_a_fake_port(self):
        gd = self.install_port()
        ini = self.slurp(gd, "melee.ini")
        with open(os.path.join(gd, "assets", "Melee.iso"), "wb") as f:
            f.write(b"user disc")
        sh_before = self.slurp(self.ports, "Melee.sh")
        out = melee.apply(fetcher=self.feed((manifest(), patch_zip())))
        self.assertTrue(out["applied"])
        self.assertEqual(out["state"], "patched")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), OURS)
        self.assertEqual(self.slurp(gd, "melee.aarch64.orig"), STOCK)
        self.assertTrue(os.access(os.path.join(gd, "melee.aarch64"), os.X_OK))
        mk = json.loads(self.slurp(gd, ".pixeltether-patch"))
        self.assertEqual((mk["version"], mk["upstream_tag"], mk["bin_sha256"]), ("1.0.0", TAG1, sha(OURS)))
        self.assertTrue(os.path.isfile(os.path.join(gd, "pixeltether", "prelaunch.sh")))
        self.assertTrue(out["hook"])
        self.assertEqual(out["patch"], {"version": "1.0.0", "upstream_tag": TAG1})
        self.assertFalse(os.path.exists(os.path.join(gd, ".pixeltether-tmp")))
        self.assertEqual(self.slurp(self.ports, "Melee.sh.pixeltether-orig"), sh_before)
        # user files untouched
        self.assertEqual(self.slurp(gd, "melee.ini"), ini)
        self.assertEqual(self.slurp(gd, "assets", "Melee.iso"), b"user disc")
        # remove: everything back, byte for byte
        out = melee.remove()
        self.assertTrue(out["removed"] and out["restored"])
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK)
        self.assertEqual(self.slurp(self.ports, "Melee.sh"), sh_before)
        for n in ("melee.aarch64.orig", ".pixeltether-patch", "pixeltether"):
            self.assertFalse(os.path.exists(os.path.join(gd, n)), n)
        self.assertFalse(os.path.exists(os.path.join(self.ports, "Melee.sh.pixeltether-orig")))
        self.assertEqual(self.slurp(gd, "assets", "Melee.iso"), b"user disc")
        self.assertEqual(melee.status()["state"], "original")

    def test_hook_line_goes_before_the_game_line_and_is_idempotent(self):
        gd, _ = self.apply_ok()
        sh = self.slurp(self.ports, "Melee.sh").decode()
        lines = sh.splitlines()
        hook = [i for i, ln in enumerate(lines) if melee.HOOK_MARK in ln]
        self.assertEqual(len(hook), 1)
        game = [i for i, ln in enumerate(lines) if ln.startswith('"$GAMEDIR/melee.aarch64"')]
        chm = [i for i, ln in enumerate(lines) if ln.startswith("chmod")]
        self.assertTrue(chm[0] < hook[0] < game[0] or hook[0] < game[0])
        self.assertLess(hook[0], game[0])
        for _ in range(2):                                       # re-apply twice: still exactly one hook line
            melee.apply(fetcher=self.feed((manifest(), patch_zip())))
        self.assertEqual(self.slurp(self.ports, "Melee.sh").decode().count(melee.HOOK_MARK), 1)
        self.assertEqual(self.slurp(gd, "melee.aarch64.orig"), STOCK)           # the backup is still the real original
        self.assertEqual(melee.hook_install(os.path.join(self.ports, "Melee.sh")), "present")

    def test_hook_keeps_crlf_scripts_crlf(self):
        self.install_port(launcher=STOCK_SH.replace("\n", "\r\n"))
        melee.apply(fetcher=self.feed((manifest(), patch_zip())))
        raw = self.slurp(self.ports, "Melee.sh")
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        melee.remove()
        self.assertEqual(self.slurp(self.ports, "Melee.sh"), STOCK_SH.replace("\n", "\r\n").encode())

    def test_sha_mismatch_is_refused_and_nothing_changes(self):
        gd = self.install_port()
        evil = ELF_HEAD + b"something else entirely" * 60
        m = manifest()                                           # manifest says OURS, the zip carries other bytes
        fk = self.feed((m, patch_zip(ours=evil)))
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=fk)
        self.assertEqual(cm.exception.key, "msg.update_bad_package")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK)
        for n in ("melee.aarch64.orig", ".pixeltether-patch", "pixeltether", ".pixeltether-tmp"):
            self.assertFalse(os.path.exists(os.path.join(gd, n)), n)
        self.assertNotIn(melee.HOOK_MARK.encode(), self.slurp(self.ports, "Melee.sh"))

    def test_zip_digest_mismatch_is_refused(self):
        gd = self.install_port()
        fk = self.feed((manifest(), patch_zip()))
        fk.releases[0]["assets"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=fk)
        self.assertEqual(cm.exception.key, "msg.update_bad_package")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK)

    def test_not_an_aarch64_binary_is_refused(self):
        gd = self.install_port()
        x86 = b"\x7fELF\x02\x01\x01" + b"\x00" * 9 + b"\x03\x00" + (62).to_bytes(2, "little") + b"x" * 400
        fk = self.feed((manifest(ours=x86), patch_zip(ours=x86)))
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=fk)
        self.assertEqual(cm.exception.key, "msg.update_bad_package")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK)

    def test_unsafe_zip_path_is_refused(self):
        gd = self.install_port()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("../melee.aarch64", OURS)
        fk = self.feed((manifest(), buf.getvalue()))
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=fk)
        self.assertEqual(cm.exception.key, "msg.update_bad_package")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK)

    def test_wrong_upstream_tag_is_refused(self):
        gd = self.install_port(binary=STOCK2)                    # PortMaster updated the port: not the tag we patch
        fk = self.feed((manifest(), patch_zip()))
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=fk)
        self.assertEqual(cm.exception.key, "msg.melee_wrong_tag")
        self.assertIn(TAG1, cm.exception.detail)
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK2)
        self.assertFalse(os.path.exists(os.path.join(gd, "melee.aarch64.orig")))
        self.assertEqual([u for u in fk.urls if u != updater.API_URL], [])      # nothing was downloaded

    def test_not_installed_and_no_patch_published(self):
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=self.feed())
        self.assertEqual(cm.exception.key, "msg.melee_not_installed")
        self.install_port()
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=self.feed())
        self.assertEqual(cm.exception.key, "msg.melee_no_patch")

    def test_offline_apply_reports_the_network_error(self):
        gd = self.install_port()

        def boom(*a, **k):
            raise updater.UpdateError("msg.update_offline", "no route")
        with self.assertRaises(melee.MeleeError) as cm:
            melee.apply(fetcher=boom)
        self.assertEqual(cm.exception.key, "msg.update_offline")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK)

    def test_portmaster_update_then_new_patch_refreshes_the_backup(self):
        gd, _ = self.apply_ok()
        # PortMaster reinstalls the port at a newer tag: binary and Melee.sh are stock again
        with open(os.path.join(gd, "melee.aarch64"), "wb") as f:
            f.write(STOCK2)
        with open(os.path.join(self.ports, "Melee.sh"), "w") as f:
            f.write(STOCK_SH)
        melee.save_cache([manifest()])                     # the catalog this console saw does not know the new tag yet
        st = melee.status()
        self.assertEqual(st["state"], "patch_outdated")
        self.assertFalse(st["hook"])
        m2 = manifest(version="1.1.0", tag=TAG2, orig=STOCK2, ours=OURS + b"2")
        out = melee.apply(fetcher=self.feed((manifest(), patch_zip()), (m2, patch_zip(ours=OURS + b"2"))))
        self.assertEqual((out["state"], out["patch"]["upstream_tag"]), ("patched", TAG2))
        self.assertEqual(self.slurp(gd, "melee.aarch64.orig"), STOCK2)
        self.assertEqual(self.slurp(self.ports, "Melee.sh").decode().count(melee.HOOK_MARK), 1)
        melee.remove()
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK2)

    def test_update_available_when_a_newer_patch_exists(self):
        self.apply_ok()
        melee.save_cache([manifest(), manifest(version="1.0.1", ours=OURS + b"x")])
        st = melee.status()
        self.assertEqual(st["state"], "patched")
        self.assertTrue(st["update_available"])
        melee.save_cache([manifest()])
        self.assertFalse(melee.status()["update_available"])

    def test_reapply_a_newer_patch_for_the_same_tag(self):
        gd, _ = self.apply_ok()
        m = manifest(version="1.0.1", ours=OURS + b"x")
        out = melee.apply(fetcher=self.feed((manifest(), patch_zip()), (m, patch_zip(ours=OURS + b"x"))))
        self.assertEqual(out["patch"]["version"], "1.0.1")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), OURS + b"x")
        self.assertEqual(self.slurp(gd, "melee.aarch64.orig"), STOCK)

    def test_launcher_without_a_launch_line_still_applies_without_hook(self):
        gd = self.install_port(launcher="#!/bin/bash\necho nothing here\n")
        out = melee.apply(fetcher=self.feed((manifest(), patch_zip())))
        self.assertEqual(out["state"], "patched")
        self.assertFalse(out["hook"])
        self.assertEqual(self.slurp(self.ports, "Melee.sh"), b"#!/bin/bash\necho nothing here\n")

    def test_no_launcher_at_all(self):
        gd = self.install_port(launcher=None)
        out = melee.apply(fetcher=self.feed((manifest(), patch_zip())))
        self.assertEqual((out["state"], out["hook"]), ("patched", False))
        self.assertTrue(melee.remove()["restored"])

    def test_remove_without_backup_refuses_and_changes_nothing(self):
        gd, _ = self.apply_ok()
        os.remove(os.path.join(gd, "melee.aarch64.orig"))
        with self.assertRaises(melee.MeleeError) as cm:
            melee.remove()
        self.assertEqual(cm.exception.key, "msg.melee_no_backup")
        self.assertEqual(self.slurp(gd, "melee.aarch64"), OURS)
        self.assertTrue(os.path.isfile(os.path.join(gd, ".pixeltether-patch")))

    def test_remove_after_portmaster_update_leaves_the_new_binary(self):
        gd, _ = self.apply_ok()
        with open(os.path.join(gd, "melee.aarch64"), "wb") as f:
            f.write(STOCK2)
        out = melee.remove()
        self.assertFalse(out["restored"])
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK2)
        self.assertFalse(os.path.exists(os.path.join(gd, "melee.aarch64.orig")))

    def test_failure_after_the_swap_puts_the_original_back(self):
        gd = self.install_port()
        with mock.patch.object(melee, "_install_files", side_effect=OSError("disk full")):
            with self.assertRaises(melee.MeleeError):
                melee.apply(fetcher=self.feed((manifest(), patch_zip())))
        self.assertEqual(self.slurp(gd, "melee.aarch64"), STOCK)
        self.assertEqual(melee.status()["state"], "original")

    def test_progress_file_is_cleaned(self):
        self.install_port()
        melee.apply(fetcher=self.feed((manifest(), patch_zip())))
        self.assertIsNone(melee.read_progress())


@unittest.skipUnless(shutil.which("sh") and shutil.which("python3"), "needs a shell and python3")
class HelperScript(Base):
    """The patched Melee.sh run by a real shell, with a fake app whose ptctl writes the env file."""

    def fake_app(self, rc, env_lines, hang=False):
        ptctl_py = os.path.join(self.app, "backend", "ptctl.py")
        with open(ptctl_py, "w") as f:
            f.write("import sys\nenv = sys.argv[sys.argv.index('--env-file') + 1]\n"
                    "open(env, 'w').write(%r)\nsys.exit(%d)\n" % ("\n".join(env_lines) + "\n", rc))

    def run_launcher(self):
        r = subprocess.run(["bash", os.path.join(self.ports, "Melee.sh")], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, HOME=self.tmp, TMPDIR=self.tmp))
        return r.stdout + r.stderr

    def patched_port(self):
        gd = self.install_port()
        melee.apply(fetcher=self.feed((manifest(ours=ELF_HEAD), patch_zip(ours=ELF_HEAD))))
        with open(os.path.join(gd, "melee.aarch64"), "w") as f:       # a runnable stand-in for the game
            f.write(FAKE_GAME)
        os.chmod(os.path.join(gd, "melee.aarch64"), 0o755)
        return gd

    def test_start_applies_the_menu_choices(self):
        self.patched_port()
        self.fake_app(0, ["export PT_MELEE_MODE='room'", "export PT_MELEE_MAP='A=B'"])
        out = self.run_launcher()
        self.assertIn("game-ran mode=room map=A=B", out)

    def test_back_to_ports_does_not_start_the_game(self):
        self.patched_port()
        self.fake_app(1, ["PT_MELEE_BACK=1"])
        self.assertNotIn("game-ran", self.run_launcher())

    def test_menu_failure_starts_the_game_as_stock(self):
        self.patched_port()
        self.fake_app(5, [])
        self.assertIn("game-ran mode=none", self.run_launcher())
        self.fake_app(1, [])                                         # exit 1 without the BACK marker is not "back"
        self.assertIn("game-ran mode=none", self.run_launcher())

    def test_app_missing_starts_the_game_as_stock(self):
        self.patched_port()
        shutil.rmtree(self.app)
        self.assertIn("game-ran mode=none", self.run_launcher())

    def test_helper_file_removed_starts_the_game_as_stock(self):
        gd = self.patched_port()
        os.remove(os.path.join(gd, "pixeltether", "prelaunch.sh"))
        self.assertIn("game-ran mode=none", self.run_launcher())

    def test_helper_has_valid_shell_syntax(self):
        self.install_port()
        p = os.path.join(self.tmp, "h.sh")
        with open(p, "w") as f:
            f.write(melee.helper_text())
        self.assertEqual(subprocess.run(["sh", "-n", p]).returncode, 0)
        self.assertEqual(subprocess.run(["bash", "-n", p]).returncode, 0)


class Prelaunch(Base):
    def script(self, body):
        p = os.path.join(self.tmp, "menu.sh")
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(p, 0o755)
        os.environ["PT_MELEE_PRELAUNCH_CMD"] = p
        return os.path.join(self.tmp, "env")

    def test_exit_codes(self):
        env = self.script('echo "export PT_MELEE_MODE=solo" > "$1"; exit 0')
        self.assertEqual(melee.prelaunch(env), ({"start": True, "env_file": env}, 0))
        env = self.script('echo "PT_MELEE_BACK=1" > "$1"; exit 1')
        self.assertEqual(melee.prelaunch(env), ({"start": False, "env_file": env}, 1))
        env = self.script("exit 2")
        out, code = melee.prelaunch(env)
        self.assertEqual((out["error"], code), ("msg.melee_menu_failed", 3))

    def test_old_env_file_is_not_reused(self):
        env = self.script("exit 0")
        with open(env, "w") as f:
            f.write("export PT_MELEE_MODE=room\n")
        melee.prelaunch(env)
        self.assertFalse(os.path.exists(env))

    def test_ptctl_commands(self):
        env = self.script('echo "x=1" > "$1"; exit 0')
        out, code = ptctl.run_cmd(["melee-prelaunch", "--env-file", env])
        self.assertEqual((out["start"], code), (True, 0))
        with self.assertRaises(ptctl.Usage):
            ptctl.run_cmd(["melee-prelaunch"])
        out, code = ptctl.run_cmd(["melee", "status"])
        self.assertEqual((out["state"], code), ("not_installed", 0))
        out, code = ptctl.run_cmd(["melee", "bogus"])
        self.assertEqual((out["error"], code), ("msg.bad_args", 2))
        out, code = ptctl.run_cmd(["melee", "remove"])
        self.assertEqual((out["error"], code), ("msg.melee_not_installed", 1))


class Manifest(Base):
    def test_validate_patch_accepts_the_good_one(self):
        m = corecatalog.validate_patch(manifest())
        self.assertEqual((m["core"], m["upstream_tag"], m["binary"]), ("melee", TAG1, "melee.aarch64"))

    def test_validate_patch_rejects_bad_ones(self):
        bad = [manifest(core="gpsp"), manifest(upstream_tag="../x"), manifest(orig_sha256="abc"), manifest(asset="x.exe"),
               manifest(version="1.0"), manifest(files={"other.bin": {"sha256": "0" * 64, "size": 5}}),
               manifest(files={}), manifest(orig_size=0), manifest(binary="../melee.aarch64"), manifest(kind="core"),
               manifest(schema=2)]
        for m in bad:
            with self.assertRaises(corecatalog.ManifestError, msg=str(m)[:80]):
                corecatalog.validate_patch(m)

    def test_release_body_with_patch_manifest_is_understood(self):
        r = release(manifest(), patch_zip())
        man = coreversion.from_release_body(r["body"])
        self.assertEqual((man["kind"], man["core"]), ("patch", "melee"))

    def test_candidates_filter(self):
        z = patch_zip()
        good = release(manifest(), z)
        newer = release(manifest(version="1.2.0", ours=OURS + b"n"), z)
        wrong_tag = release(manifest(version="1.3.0"), z, tag="melee-v9.9.9")
        needs_app = release(manifest(version="1.4.0", min_app="99.0.0"), z)
        no_asset = release(manifest(version="1.5.0"), z)
        no_asset["assets"] = []
        garbage = release(manifest(), z, body_override="no manifest here", tag="melee-v1.6.0")
        draft = dict(release(manifest(version="1.7.0"), z), draft=True)
        other = release(manifest(), z, tag="gpsp-v1.0.0")
        got = melee.candidates([good, newer, wrong_tag, needs_app, no_asset, garbage, draft, other, "junk"])
        self.assertEqual([c["man"]["version"] for c in got], ["1.2.0", "1.0.0"])

    def test_core_update_check_ignores_patch_releases(self):
        r = release(manifest(), patch_zip())
        ups, unsup = updater.core_updates([r], (0, 9, 0), self.app)
        self.assertEqual((ups, unsup), ([], []))


if __name__ == "__main__":
    unittest.main()
