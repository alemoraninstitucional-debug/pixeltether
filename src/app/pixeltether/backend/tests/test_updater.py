"""In-app updater (backend/updater.py): version comparison, release choice, download checks, install with
conf/logs kept, previous version in .bak, rollback, HTTPS fallback. Fake API and fake downloads only."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
import contract  # noqa: E402
import updater  # noqa: E402

INSTALLED = updater.parse_version(contract.APP_VERSION)


def vstr(t):
    return "%d.%d.%d" % t


NEWER = (INSTALLED[0], INSTALLED[1], INSTALLED[2] + 1)
OLDER = (INSTALLED[0], max(INSTALLED[1] - 1, 0), 0)


def build_pkg(var, version, marker="new", extra=None, cores=b"core-v2", corrupt=False, bad_path=None):
    """A package zip like build_package.py makes (only the parts the updater checks)."""
    root = "PixelTether" if var == "muos" else "pixeltether"
    files = {
        root + "/pixeltether.py": "# app %s\n" % marker,
        root + "/backend/ptctl.py": "# ptctl %s\n" % marker,
        root + "/backend/contract.py": 'APP_VERSION = "%s"\n' % version,
        root + "/cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so": cores,
        root + "/BUILD-ID": "%s+abcdef123456\n" % version,
    }
    if var == "muos":
        files[root + "/mux_launch.sh"] = "#!/bin/bash\n# launcher %s\n" % marker
    else:
        files["PixelTether.sh"] = "#!/bin/bash\n# launcher %s\n" % marker
    files.update(extra or {})
    if bad_path:
        files[bad_path] = "x"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, c in sorted(files.items()):
            zi = zipfile.ZipInfo(n)
            zi.external_attr = (0o100755 if n.endswith(".sh") else 0o100644) << 16
            z.writestr(zi, c if isinstance(c, bytes) else c.encode())
    data = buf.getvalue()
    if corrupt:                       # flip bytes inside the first member's compressed data: CRC error
        b = bytearray(data)
        for i in range(60, 70):
            b[i] ^= 0xFF
        data = bytes(b)
    return data


class Fake(object):
    """Fake GitHub API + asset download (same signature as updater.fetch)."""

    def __init__(self, releases, blobs):
        self.releases = releases
        self.blobs = blobs
        self.urls = []

    def __call__(self, url, dest=None, limit=1 << 30, accept=None, timeout=None):
        self.urls.append(url)
        if url == updater.CATALOG_URL:          # these tests: a repository without updates.json
            raise updater.UpdateError("msg.update_failed", "HTTP 404")
        data = json.dumps(self.releases).encode() if url == updater.API_URL else self.blobs[url]
        return updater._read_into(io.BytesIO(data).read, dest, limit)


def release(tag, assets, draft=False, pre=True, date="2026-12-10T10:00:00Z"):
    return {"tag_name": tag, "draft": draft, "prerelease": pre, "published_at": date,
            "assets": [{"name": n, "size": len(b), "browser_download_url": "https://dl/" + tag + "/" + n,
                        "updated_at": date, "digest": d} for n, b, d in assets]}


def digest(b):
    return "sha256:" + hashlib.sha256(b).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ptupd_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.status = os.path.join(self.tmp, "run", "status.json")
        self.env = mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PIXELTETHER_STATUS": self.status})
        self.env.start()
        self.addCleanup(self.env.stop)

    def make_install(self, var):
        """An installed app: parent/pixeltether (+ parent/PixelTether.sh) or parent/PixelTether (muOS)."""
        parent = os.path.join(self.tmp, "ports" if var == "portmaster" else "application")
        app = os.path.join(parent, "pixeltether" if var == "portmaster" else "PixelTether")
        os.makedirs(os.path.join(app, "backend"))
        os.makedirs(os.path.join(app, "conf", "cores", "backups"))
        os.makedirs(os.path.join(app, "conf", "cores", "vkdriver"))
        os.makedirs(os.path.join(app, "cores", "aarch64", "glibc2.28"))
        w = lambda rel, c: open(os.path.join(app, rel), "w").write(c)
        w("pixeltether.py", "# app old\n")
        w("backend/contract.py", 'APP_VERSION = "%s"\n' % contract.APP_VERSION)
        w("conf/settings.json", '{"language": "es"}')
        w("conf/cores/backups/x.bak", "stock core backup")
        w("conf/cores/vkdriver/malisx2_pixeltether_driver.so", "the Vulkan driver")
        w("conf/cores/manifest.json", '{"entries": ["what we installed"]}')
        w("pixeltether.log", "old log line\n")
        w("backend.log", "backend log\n")
        w("log.txt", "launcher log\n")
        w("pixeltether-diag.txt", "report\n")
        w("cores/aarch64/glibc2.28/gpsp_pixeltether_libretro.so", "core-v1")
        if var == "muos":
            w("mux_launch.sh", "# launcher old\n")
        else:
            open(os.path.join(parent, "PixelTether.sh"), "w").write("# launcher old\n")
        os.environ["PT_UPDATE_APP_DIR"] = app
        return parent, app

    def read(self, *p):
        with open(os.path.join(*p)) as f:
            return f.read()


class Versions(Base):
    def test_parse(self):
        self.assertEqual(updater.parse_version("0.8"), (0, 8, 0))
        self.assertEqual(updater.parse_version("v0.8.1"), (0, 8, 1))
        self.assertEqual(updater.parse_version("0.8.2-rc1"), (0, 8, 2))
        self.assertEqual(updater.parse_version("v1.10.3"), (1, 10, 3))
        self.assertIsNone(updater.parse_version("latest"))
        self.assertIsNone(updater.parse_version(None))
        self.assertTrue(updater.parse_version("0.10.0") > updater.parse_version("0.9.9"))

    def test_installed_version_is_full_semver(self):
        self.assertRegex(contract.APP_VERSION, r"^\d+\.\d+\.\d+$")

    def test_package_version_matches_app_version(self):
        import re
        src = open(os.path.join(BACKEND, "..", "..", "..", "..", "packaging", "build_package.py")).read()
        v = re.search(r'^VERSION = "([^"]+)"', src, re.M).group(1)
        self.assertEqual(updater.parse_version(v), INSTALLED)


class Check(Base):
    def test_newest_non_draft_prerelease_is_offered(self):
        self.make_install("portmaster")
        pkg = build_pkg("portmaster", vstr(NEWER))
        rels = [release("v9.9.9", [("pixeltether.zip", pkg, None)], draft=True),
                release("v" + vstr(OLDER), [("pixeltether.zip", pkg, None)]),
                release("v" + vstr(NEWER), [("pixeltether.zip", pkg, None), ("PixelTether-v.muxapp", b"x", None)]),
                release("nightly", [])]
        out = updater.check(Fake(rels, {}))
        self.assertTrue(out["update"])
        self.assertEqual(out["latest"], vstr(NEWER))
        self.assertEqual(out["current"], vstr(INSTALLED))
        self.assertEqual(out["asset"]["name"], "pixeltether.zip")
        self.assertEqual(out["variant"], "portmaster")
        self.assertEqual(out["date"], "2026-12-10")

    def test_same_version_is_up_to_date(self):
        self.make_install("portmaster")
        rels = [release("v" + vstr(INSTALLED), [("pixeltether.zip", b"z", None)])]
        out = updater.check(Fake(rels, {}))
        self.assertFalse(out["update"])

    def test_older_release_is_up_to_date(self):
        self.make_install("portmaster")
        out = updater.check(Fake([release("v" + vstr(OLDER), [("pixeltether.zip", b"z", None)])], {}))
        self.assertFalse(out["update"])

    def test_two_part_installed_version_reads_as_patch_zero(self):
        self.make_install("portmaster")
        with mock.patch.object(updater, "installed_version", return_value="%d.%d" % INSTALLED[:2]):
            out = updater.check(Fake([release("v%d.%d.0" % INSTALLED[:2], [("pixeltether.zip", b"z", None)])], {}))
        self.assertFalse(out["update"])

    def test_muos_install_picks_the_muxapp(self):
        self.make_install("muos")
        rels = [release("v" + vstr(NEWER), [("pixeltether.zip", b"a", None), ("PixelTether-v0.8.muxapp", b"b", None)])]
        out = updater.check(Fake(rels, {}))
        self.assertEqual(out["variant"], "muos")
        self.assertEqual(out["asset"]["name"], "PixelTether-v0.8.muxapp")

    def test_build_id_is_only_diagnostic(self):
        _, app = self.make_install("portmaster")
        open(os.path.join(app, "BUILD-ID"), "w").write("0.8.0+0123456789ab\n")
        out = updater.check(Fake([release("v" + vstr(INSTALLED), [("pixeltether.zip", b"z", None)])], {}))
        self.assertEqual(out["build_id"], "0.8.0+0123456789ab")
        self.assertFalse(out["update"])

    def test_newer_release_without_our_asset(self):
        self.make_install("muos")
        rels = [release("v" + vstr(NEWER), [("pixeltether.zip", b"a", None)])]
        with self.assertRaises(updater.UpdateError) as c:
            updater.check(Fake(rels, {}))
        self.assertEqual(c.exception.key, "msg.update_no_asset")

    def test_no_release(self):
        self.make_install("portmaster")
        with self.assertRaises(updater.UpdateError) as c:
            updater.check(Fake([release("v1.0.0", [], draft=True)], {}))
        self.assertEqual(c.exception.key, "msg.update_no_release")

    def test_api_request_is_generic(self):
        self.assertIn("/releases?", updater.API_URL)
        self.assertNotIn("/latest", updater.API_URL)
        self.assertEqual(updater.USER_AGENT, "PixelTether-updater")


class Install(Base):
    def fake_for(self, var, pkg, with_digest=True, size=None):
        name = "pixeltether.zip" if var == "portmaster" else "PixelTether-v0.8.muxapp"
        rel = release("v" + vstr(NEWER), [(name, pkg, digest(pkg) if with_digest else None)])
        if size is not None:
            rel["assets"][0]["size"] = size
        return Fake([rel], {rel["assets"][0]["browser_download_url"]: pkg})

    def assert_untouched(self, parent, app, var):
        self.assertEqual(self.read(app, "pixeltether.py"), "# app old\n")
        self.assertEqual(self.read(app, "conf", "settings.json"), '{"language": "es"}')
        self.assertFalse(os.path.exists(os.path.join(app, ".bak")))
        self.assertFalse(os.path.exists(os.path.join(parent, updater.STAGING)))
        self.assertFalse(os.path.exists(os.path.join(parent, updater.OLD)))
        if var == "portmaster":
            self.assertEqual(self.read(parent, "PixelTether.sh"), "# launcher old\n")

    def test_portmaster_update_keeps_conf_and_logs(self):
        parent, app = self.make_install("portmaster")
        res = updater.apply(self.fake_for("portmaster", build_pkg("portmaster", vstr(NEWER))))
        self.assertTrue(res["installed"])
        self.assertEqual(res["to"], vstr(NEWER))
        self.assertIn("sha256", res["verified"])
        self.assertEqual(self.read(app, "pixeltether.py"), "# app new\n")
        self.assertEqual(self.read(parent, "PixelTether.sh"), "#!/bin/bash\n# launcher new\n")
        self.assertTrue(os.access(os.path.join(parent, "PixelTether.sh"), os.X_OK))
        self.assertEqual(self.read(app, "conf", "settings.json"), '{"language": "es"}')
        self.assertEqual(self.read(app, "conf", "cores", "backups", "x.bak"), "stock core backup")
        self.assertEqual(self.read(app, "conf", "cores", "vkdriver", "malisx2_pixeltether_driver.so"), "the Vulkan driver")
        self.assertEqual(self.read(app, "conf", "cores", "manifest.json"), '{"entries": ["what we installed"]}')
        for f in ("pixeltether.log", "backend.log", "log.txt", "pixeltether-diag.txt"):
            self.assertTrue(os.path.isfile(os.path.join(app, f)), f)
        # previous version: exactly one, in .bak
        self.assertEqual(self.read(app, ".bak", "pixeltether.py"), "# app old\n")
        self.assertEqual(self.read(app, ".bak", ".launcher-PixelTether.sh"), "# launcher old\n")
        self.assertFalse(os.path.exists(os.path.join(parent, updater.STAGING)))
        self.assertFalse(os.path.exists(os.path.join(parent, updater.OLD)))
        flag = json.load(open(os.path.join(app, "conf", updater.FLAG)))
        self.assertEqual(flag["to"], vstr(NEWER))
        self.assertTrue(flag["cores_changed"])
        self.assertEqual(sorted(os.listdir(parent)), ["PixelTether.sh", "pixeltether"])
        self.assertFalse(os.path.exists(updater._progress_path()))      # progress note removed at the end

    def test_second_update_keeps_one_previous_version_only(self):
        parent, app = self.make_install("portmaster")
        updater.apply(self.fake_for("portmaster", build_pkg("portmaster", vstr(NEWER), marker="one")))
        newest = (NEWER[0], NEWER[1], NEWER[2] + 1)
        pkg = build_pkg("portmaster", vstr(newest), marker="two")
        rel = release("v" + vstr(newest), [("pixeltether.zip", pkg, digest(pkg))])
        with mock.patch.object(updater, "installed_version", return_value=vstr(NEWER)):
            updater.apply(Fake([rel], {rel["assets"][0]["browser_download_url"]: pkg}))
        self.assertEqual(self.read(app, "pixeltether.py"), "# app two\n")
        self.assertEqual(self.read(app, ".bak", "pixeltether.py"), "# app one\n")
        self.assertFalse(os.path.exists(os.path.join(app, ".bak", ".bak")))

    def test_same_cores_are_not_reported_as_new(self):
        parent, app = self.make_install("portmaster")
        updater.apply(self.fake_for("portmaster", build_pkg("portmaster", vstr(NEWER), cores=b"core-v1")))
        self.assertFalse(json.load(open(os.path.join(app, "conf", updater.FLAG)))["cores_changed"])

    def test_muos_update_installs_into_the_app_folder(self):
        parent, app = self.make_install("muos")
        res = updater.apply(self.fake_for("muos", build_pkg("muos", vstr(NEWER))))
        self.assertTrue(res["installed"])
        self.assertEqual(self.read(app, "mux_launch.sh"), "#!/bin/bash\n# launcher new\n")
        self.assertEqual(self.read(app, "conf", "settings.json"), '{"language": "es"}')
        self.assertEqual(self.read(app, ".bak", "mux_launch.sh"), "# launcher old\n")
        self.assertEqual(sorted(os.listdir(parent)), ["PixelTether"])

    def test_without_api_digest_says_what_is_not_verified(self):
        self.make_install("portmaster")
        res = updater.apply(self.fake_for("portmaster", build_pkg("portmaster", vstr(NEWER)), with_digest=False))
        self.assertIn("no sha256", res["verified"])

    def test_corrupt_zip_rolls_back(self):
        parent, app = self.make_install("portmaster")
        pkg = build_pkg("portmaster", vstr(NEWER), corrupt=True)
        with self.assertRaises(updater.UpdateError) as c:
            updater.apply(self.fake_for("portmaster", pkg, with_digest=False))
        self.assertEqual(c.exception.key, "msg.update_bad_package")
        self.assert_untouched(parent, app, "portmaster")

    def test_progress_is_reported_during_the_download(self):
        self.make_install("portmaster")
        pkg = build_pkg("portmaster", vstr(NEWER), extra={"pixeltether/big.bin": os.urandom(700 << 10)})
        seen = []
        real = updater._progress

        def spy(phase, done=0, total=0):
            seen.append((phase, done, total))
            real(phase, done, total)
        with mock.patch.object(updater, "_progress", side_effect=spy):
            updater.apply(self.fake_for("portmaster", pkg))
        phases = [p for p, _, _ in seen]
        self.assertIn("download", phases)
        self.assertIn("verify", phases)
        self.assertIn("install", phases)
        self.assertTrue(any(p == "download" and 0 < d < t for p, d, t in seen))     # partial progress
        self.assertEqual(phases[-1], None)
        self.assertFalse(os.path.exists(updater._progress_path()))

    def test_truncated_download_is_refused(self):
        parent, app = self.make_install("portmaster")
        pkg = build_pkg("portmaster", vstr(NEWER))
        with self.assertRaises(updater.UpdateError) as c:
            updater.apply(self.fake_for("portmaster", pkg[:-100], with_digest=False, size=len(pkg)))
        self.assertEqual(c.exception.key, "msg.update_bad_package")
        self.assert_untouched(parent, app, "portmaster")

    def test_sha256_mismatch_is_refused(self):
        parent, app = self.make_install("portmaster")
        pkg = build_pkg("portmaster", vstr(NEWER))
        f = self.fake_for("portmaster", pkg)
        f.releases[0]["assets"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(updater.UpdateError):
            updater.apply(f)
        self.assert_untouched(parent, app, "portmaster")

    def test_package_with_another_version_is_refused(self):
        parent, app = self.make_install("portmaster")
        with self.assertRaises(updater.UpdateError) as c:
            updater.apply(self.fake_for("portmaster", build_pkg("portmaster", vstr(INSTALLED))))
        self.assertIn("version", c.exception.detail)
        self.assert_untouched(parent, app, "portmaster")

    def test_unsafe_paths_and_wrong_layout_are_refused(self):
        parent, app = self.make_install("portmaster")
        for bad in ("../evil.sh", "elsewhere/file", "pixeltether/conf/settings.json"):
            with self.assertRaises(updater.UpdateError, msg=bad):
                updater.apply(self.fake_for("portmaster", build_pkg("portmaster", vstr(NEWER), bad_path=bad)))
            self.assert_untouched(parent, app, "portmaster")
        with self.assertRaises(updater.UpdateError):      # a muOS package for a PortMaster install
            updater.apply(self.fake_for("portmaster", build_pkg("muos", vstr(NEWER))))
        self.assert_untouched(parent, app, "portmaster")

    def test_failure_during_the_swap_restores_the_installed_app(self):
        parent, app = self.make_install("portmaster")
        real = os.replace

        def failing(src, dst, *a, **k):
            if dst.endswith("PixelTether.sh"):
                raise OSError(30, "Read-only file system")
            return real(src, dst, *a, **k)
        with mock.patch.object(updater.os, "replace", side_effect=failing):
            with self.assertRaises(updater.UpdateError):
                updater.apply(self.fake_for("portmaster", build_pkg("portmaster", vstr(NEWER))))
        self.assert_untouched(parent, app, "portmaster")
        self.assertFalse(os.path.exists(os.path.join(app, ".launcher-PixelTether.sh")))

    def test_no_update_changes_nothing(self):
        parent, app = self.make_install("portmaster")
        rel = release("v" + vstr(INSTALLED), [("pixeltether.zip", b"z", None)])
        res = updater.apply(Fake([rel], {}))
        self.assertFalse(res["installed"])
        self.assert_untouched(parent, app, "portmaster")


class Https(Base):
    def test_plain_http_is_refused(self):
        with self.assertRaises(updater.UpdateError):
            updater.fetch("http://example.com/releases")

    def test_certificate_problem_falls_back_to_curl_or_wget(self):
        with mock.patch.object(updater, "_fetch_urllib", side_effect=updater._CertProblem("no CA")), \
                mock.patch.object(updater, "_fetch_tool", return_value={"size": 2, "sha256": "x", "data": b"[]"}) as t:
            self.assertEqual(updater.fetch("https://api.github.com/x")["data"], b"[]")
        t.assert_called_once()

    def test_no_secure_tool_means_clear_error_and_no_change(self):
        with mock.patch.object(updater, "_which", return_value=None):
            with self.assertRaises(updater.UpdateError) as c:
                updater._fetch_tool("https://api.github.com/x", None, 100, "a", 5)
        self.assertEqual(c.exception.key, "msg.update_no_https")

    def test_curl_keeps_certificate_checks(self):
        seen = []

        def run(cmd, **kw):
            seen.append(cmd)
            open(cmd[cmd.index("-o") + 1], "wb").write(b"[]")
            return mock.Mock(returncode=0, stderr=b"")
        with mock.patch.object(updater, "_which", side_effect=lambda n: "/usr/bin/" + n if n == "curl" else None), \
                mock.patch.object(updater.subprocess, "run", side_effect=run):
            self.assertEqual(updater._fetch_tool("https://api.github.com/x", None, 100, "a", 5)["data"], b"[]")
        cmd = " ".join(seen[0])
        for bad in ("-k", "--insecure"):
            self.assertNotIn(" " + bad + " ", " " + cmd + " ")
        self.assertIn("--proto =https", cmd)
        self.assertIn("PixelTether-updater", cmd)

    def test_busybox_wget_is_never_used(self):
        with mock.patch.object(updater, "_which", side_effect=lambda n: "/bin/" + n if n == "wget" else None), \
                mock.patch.object(updater, "_gnu_wget", return_value=False):
            with self.assertRaises(updater.UpdateError) as c:
                updater._fetch_tool("https://api.github.com/x", None, 100, "a", 5)
        self.assertEqual(c.exception.key, "msg.update_no_https")


class Cli(Base):
    def test_ptctl_update_reports_errors_as_message_keys(self):
        self.make_install("portmaster")
        with mock.patch.object(updater, "fetch", side_effect=updater.UpdateError("msg.update_offline", "no route")):
            out, code = updater.main(["check", "--quick"])
        self.assertEqual(code, 1)
        self.assertEqual(out["error"], "msg.update_offline")

    def test_check_output_has_no_internal_fields(self):
        self.make_install("portmaster")
        pkg = build_pkg("portmaster", vstr(NEWER))
        with mock.patch.object(updater, "fetch", Fake([release("v" + vstr(NEWER), [("pixeltether.zip", pkg, None)])], {})):
            out, code = updater.main(["check"])
        self.assertEqual(code, 0)
        self.assertFalse([k for k in out if k.startswith("_")])


if __name__ == "__main__":
    unittest.main()
