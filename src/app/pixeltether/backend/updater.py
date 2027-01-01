"""In-app updater: Tools > "Check for update" (`ptctl update check | apply`).

- Asks the GitHub releases API (/releases, not /releases/latest: pre-releases count) for the newest non-draft
  release and compares semantic versions: the installed contract.APP_VERSION ("0.8" reads as 0.8.0) against the
  release tag (v0.8.1 ...). Newer -> update offered; same or older -> up to date. The BUILD-ID file written by
  the packager is only a diagnostic line.
- Downloads the asset of this install: pixeltether.zip (PortMaster: <ports>/PixelTether.sh + <ports>/pixeltether/)
  or the .muxapp (muOS application folder, a zip with PixelTether/ inside). It never runs the muOS installer and
  never touches a file outside the app's own folder (plus, for PortMaster, its launcher next to it).
- Integrity: size against the API's asset size; sha256 against the API's asset "digest" when the API gives one;
  zipfile.testzip() (CRC of every member); expected top-level layout; no absolute paths, "..", links or devices;
  the package's own APP_VERSION must equal the release tag. Not verified: who built the package (no signature).
- Install: extract to a staging folder next to the app (same filesystem), keep conf/ and the logs (and anything
  else the package does not ship), move the current app aside, rename the staging folder into place, then keep
  the previous version in <app>/.bak/ (one version only, WITHOUT its core .so/.info copies: v0.8.2, so no
  firmware or file scanner ever sees an extra PixelTether core there). Any failure before the swap leaves the
  current app untouched; a failure during the swap renames everything back.
- HTTPS: urllib + ssl with certificate checks (system CA bundle); when the certificate store is missing, curl or
  GNU wget, both verifying TLS. Certificate checks are never disabled. User-Agent "PixelTether-updater", no
  personal data in any request.
Exit code RESTART_EXIT (77) from the UI asks the launcher to start the app once more after an update.

Where it looks (v0.10.20): updates.json at the top of the repository, written by tools/update_catalog.py after every
release: the newest app and the newest release of each core, with its link, size, sha256 and component manifest. One
small request answers everything; the API is not needed (120 releases, 1.3 MB, 60 requests an hour). When that file is
missing or unusable the release list of the API is used, as before v0.10.20 (and by `melee`).

Core updates (v0.8.2): each link core has its own version (backend/coreversion.py). App releases are tagged v*;
core releases are tagged gpsp-vX.Y.Z / gambatte-vX.Y.Z (pre-releases; assets: the core zip + its source zip) and
carry a component manifest in their notes. `check` compares the app with the newest v* release and each bundled
core (cores/components.json, else the version string inside the .so) with the newest core release of that core
whose min_app is not newer than the installed app. When only cores are newer, `apply` downloads ONLY those core
zips (same checks: size, API sha256, zip CRC, safe paths; plus each .so / .info sha256 and the embedded version
against the manifest), swaps them into <app>/cores/ with a rollback journal and updates cores/components.json;
the UI then runs the usual core install, which puts them into RetroArch's folders. An app update downloads the
app package, which always carries its cores (an app-only asset would break the five-asset rule); cores that did
not change are not reinstalled (cores_changed), and downloaded cores the package does not have, or has older, are
carried over (carry_cores). Core tags are never mistaken for app versions.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

import corecatalog
import coreversion
import vkdriver
import vulkan

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

REPO = "alemoraninstitucional-debug/pixeltether"
API_URL = "https://api.github.com/repos/%s/releases?per_page=100" % REPO
CATALOG_URL = "https://raw.githubusercontent.com/%s/main/updates.json" % REPO
DOWNLOADS = "https://github.com/%s/releases/download/" % REPO
MAX_CATALOG = 1 << 20
USER_AGENT = "PixelTether-updater"
ACCEPT_API = "application/vnd.github+json"
ACCEPT_BIN = "application/octet-stream"
MAX_API_BYTES = 4 << 20
MAX_PKG_BYTES = 128 << 20
MAX_CORE_ZIP = 160 << 20     # the neogeo core zip carries FBNeo for aarch64, armhf and Android
PER_PAGE = 100
CORE_TAG_RE = re.compile(r"^([a-z0-9][a-z0-9_-]{0,23})-v(\d{1,4}\.\d{1,4}\.\d{1,4})$")
MAX_PAGES = 5
TIMEOUT = 30
RESTART_EXIT = 77
STAGING = ".pixeltether-update"
OLD = ".pixeltether-old"
BAK = ".bak"
FLAG = "update-done.json"
LOG_NAMES = ("log.txt", "pixeltether-diag.txt")
CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem",
            "/etc/ssl/ca-bundle.pem", "/etc/pki/tls/cacert.pem", "/usr/share/ca-certificates/cacert.pem")


class UpdateError(Exception):
    def __init__(self, key, detail=""):
        Exception.__init__(self, key)
        self.key = key
        self.detail = detail


def _log(m):
    try:
        import ptlog
        ptlog.log("update: " + m)
    except Exception:
        pass


def _test_mode():
    return os.environ.get("PT_ALLOW_TEST") == "1"


# -- versions ---------------------------------------------------------------------------------
def parse_version(s):
    """'v0.8.1' / '0.8' / '0.8.2-rc1' -> (0, 8, 1) / (0, 8, 0) / (0, 8, 2); None when not a version."""
    m = re.match(r"^\s*[vV]?(\d+)\.(\d+)(?:\.(\d+))?(?:[-+][0-9A-Za-z.-]*)?\s*$", str(s or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def fmt_version(t):
    return "%d.%d.%d" % t


def installed_version():
    import contract
    return contract.APP_VERSION


def app_dir():
    if _test_mode() and os.environ.get("PT_UPDATE_APP_DIR"):
        return os.path.realpath(os.environ["PT_UPDATE_APP_DIR"])
    return os.path.dirname(HERE)


def build_id(adir=None):
    try:
        with open(os.path.join(adir or app_dir(), "BUILD-ID"), "r") as f:
            return f.read().strip()[:80] or None
    except OSError:
        return None


def variant(adir):
    """muos when the app was installed from the .muxapp (mux_launch.sh next to pixeltether.py), else portmaster."""
    return "muos" if os.path.isfile(os.path.join(adir, "mux_launch.sh")) else "portmaster"


def pick_asset(release, var):
    for a in release.get("assets") or []:
        n = str(a.get("name") or "")
        if (var == "muos" and n.lower().endswith(".muxapp")) or (var == "portmaster" and n == "pixeltether.zip"):
            return a
    return None


# -- HTTPS --------------------------------------------------------------------------------------
class _CertProblem(Exception):
    pass


def _check_url(url):
    if url.startswith("https://"):
        return
    if _test_mode() and (url.startswith("http://127.0.0.1") or url.startswith("file://")):
        return
    raise UpdateError("msg.update_failed", "refusing a non-HTTPS URL")


def _ssl_context():
    try:
        import ssl
    except ImportError:
        raise _CertProblem("python has no ssl module")
    ctx = ssl.create_default_context()           # CERT_REQUIRED + hostname check
    try:
        empty = not ctx.cert_store_stats().get("x509_ca")
    except Exception:
        empty = False
    if empty:
        for f in CA_FILES:
            if os.path.isfile(f):
                try:
                    ctx.load_verify_locations(cafile=f)
                    break
                except Exception:
                    continue
    # a store that is still empty (or a capath loaded lazily) fails the handshake: curl / GNU wget then
    return ctx


def _fetch_urllib(url, dest, limit, accept, timeout):
    import urllib.request
    import urllib.error
    try:
        import ssl
        cert_errors = (ssl.SSLCertVerificationError,) if hasattr(ssl, "SSLCertVerificationError") else ()
        ssl_errors = (ssl.SSLError,)
    except ImportError:
        raise _CertProblem("python has no ssl module")
    ctx = _ssl_context() if url.startswith("https://") else None
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        resp = urllib.request.urlopen(req, timeout=timeout, context=ctx)
    except urllib.error.HTTPError as e:
        raise UpdateError("msg.update_failed", "HTTP %s" % e.code)
    except urllib.error.URLError as e:
        r = e.reason
        if cert_errors and isinstance(r, cert_errors) or isinstance(r, ssl_errors) and "CERTIFICATE" in str(r).upper():
            raise _CertProblem(str(r))
        raise UpdateError("msg.update_offline", str(r)[:160])
    except cert_errors as e:
        raise _CertProblem(str(e))
    except (OSError, ValueError) as e:
        raise UpdateError("msg.update_offline", str(e)[:160])
    with resp:
        final = resp.geturl()
        if final.startswith("http://") and not _test_mode():
            raise UpdateError("msg.update_failed", "redirected to a non-HTTPS URL")
        return _read_into(resp.read, dest, limit)


_on_bytes = None      # set by apply() during the package download: progress for the UI


def _progress_path():
    st = os.environ.get("PIXELTETHER_STATUS") or "/tmp/pixeltether/status.json"
    return os.path.join(os.path.dirname(st), "update-progress.json")


def _progress(phase, done=0, total=0):
    """update-progress.json next to status.json (read by the UI's update screen). Never fails."""
    p = _progress_path()
    try:
        if phase is None:
            os.unlink(p)
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"phase": phase, "done": int(done), "total": int(total)}, f)
        os.replace(tmp, p)
    except OSError:
        pass


def _read_into(read, dest, limit):
    total = 0
    step = 0
    h = hashlib.sha256()
    out = open(dest, "wb") if dest else None
    chunks = []
    try:
        while True:
            b = read(65536)
            if not b:
                break
            total += len(b)
            if total > limit:
                raise UpdateError("msg.update_failed", "download larger than %d bytes" % limit)
            h.update(b)
            if out:
                out.write(b)
                if _on_bytes and total - step >= (256 << 10):
                    step = total
                    _on_bytes(total)
            else:
                chunks.append(b)
    finally:
        if out:
            out.close()
    return {"size": total, "sha256": h.hexdigest(), "data": None if dest else b"".join(chunks)}


def _which(name):
    for d in (os.environ.get("PATH") or "/usr/bin:/bin").split(os.pathsep):
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def _gnu_wget(path):
    try:
        out = subprocess.run([path, "--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=10).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return "GNU Wget" in out        # BusyBox wget does not verify certificates: never used


def _fetch_tool(url, dest, limit, accept, timeout):
    """curl or GNU wget; both verify TLS certificates by default and no option here turns that off."""
    tmp = None
    if not dest:
        fd, tmp = tempfile.mkstemp(prefix="pt-update-")
        os.close(fd)
    target = dest or tmp
    tried = []
    budget = timeout * 20 if dest else timeout
    try:
        curl = _which("curl")
        wget = _which("wget")
        cmds = []
        if curl:
            cmds.append([curl, "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--max-time", str(budget),
                         "--max-filesize", str(limit), "-A", USER_AGENT, "-H", "Accept: " + accept, "-o", target, url])
        if wget and _gnu_wget(wget):
            cmds.append([wget, "-q", "--https-only", "-U", USER_AGENT, "--header=Accept: " + accept,
                         "-T", str(timeout), "-O", target, url])
        # a package download may take minutes; an API request stays within its timeout
        for c in cmds:
            try:
                r = subprocess.run(c, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=budget + 5)
            except (OSError, subprocess.SubprocessError) as e:
                tried.append("%s: %s" % (os.path.basename(c[0]), e))
                continue
            if r.returncode == 0:
                with open(target, "rb") as f:
                    res = _read_into(f.read, None, limit)
                if dest:
                    res["data"] = None
                return res
            tried.append("%s exit %d %s" % (os.path.basename(c[0]), r.returncode,
                                            r.stderr.decode("utf-8", "replace").strip()[:120]))
        if not cmds:
            raise UpdateError("msg.update_no_https", "no certificate store for python, no curl or GNU wget")
        raise UpdateError("msg.update_no_https", "; ".join(tried)[:300])
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def fetch(url, dest=None, limit=MAX_API_BYTES, accept=ACCEPT_API, timeout=TIMEOUT):
    """GET url over verified HTTPS. Returns {"size", "sha256", "data" (bytes, only when dest is None)}."""
    _check_url(url)
    if url.startswith("file://"):              # tests only (_check_url)
        with open(url[7:], "rb") as f:
            return _read_into(f.read, dest, limit)
    try:
        return _fetch_urllib(url, dest, limit, accept, timeout)
    except _CertProblem as e:
        _log("python cannot verify the certificate (%s); trying curl / GNU wget" % str(e)[:120])
        return _fetch_tool(url, dest, limit, accept, timeout)


# -- check ------------------------------------------------------------------------------------
def list_releases(fetcher=None, timeout=TIMEOUT):
    """Every release of the repository (all pages, pre-releases included), as the API lists them."""
    fetcher = fetcher or fetch
    url = os.environ.get("PT_UPDATE_API") if _test_mode() and os.environ.get("PT_UPDATE_API") else API_URL
    data = []
    for page in range(1, MAX_PAGES + 1):            # never "releases/latest": core releases are listed too
        purl = url if page == 1 else url + ("&" if "?" in url else "?") + "page=%d" % page
        raw = fetcher(purl, None, MAX_API_BYTES, ACCEPT_API, timeout)["data"]
        try:
            chunk = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise UpdateError("msg.update_failed", "release list is not JSON")
        if not isinstance(chunk, list):
            raise UpdateError("msg.update_failed", "unexpected release list")
        data += chunk
        if len(chunk) < PER_PAGE or url.startswith("file://"):
            break
    return data


def parse_catalog(raw):
    """updates.json (bytes) -> release entries in the shape of the API's, or None when it cannot be trusted as a whole.
    One bad core entry is skipped (logged) and does not hide the others. Every download must be an asset of this
    repository's release with that tag, and must have a sha256."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or d.get("schema") != 1 or d.get("kind") != "updates" or not isinstance(d.get("app"), dict):
        return None

    def release(e, tag):
        assets = []
        for a in e["assets"]:
            if not (re.match(r"^[A-Za-z0-9._-]{1,120}$", a["name"]) and corecatalog.SHA_RE.match(a["sha256"])
                    and type(a["size"]) is int and a["size"] > 0):
                raise ValueError("bad asset")
            assets.append({"name": a["name"], "size": a["size"], "digest": "sha256:" + a["sha256"],
                           "browser_download_url": "%s%s/%s" % (DOWNLOADS, tag, a["name"])})
        return {"tag_name": tag, "draft": False, "prerelease": bool(e.get("prerelease", True)),
                "published_at": str(e.get("date") or "")[:10], "assets": assets}
    try:
        if not coreversion.parse(d["app"]["version"]):
            return None
        out = [release(d["app"], "v" + d["app"]["version"])]
    except (KeyError, TypeError, ValueError):
        return None
    cores = d.get("cores") if isinstance(d.get("cores"), dict) else {}
    for cid, e in sorted(cores.items())[:64]:
        try:
            man = coreversion.validate(e["manifest"])
            if not man or man.get("kind") != "core" or man["core"] != cid:
                raise ValueError("bad manifest")
            out.append(dict(release(e, "%s-v%s" % (cid, man["version"])), _manifest=man))
        except (KeyError, TypeError, ValueError) as x:
            _log("updates.json: %s skipped (%s %s)" % (str(cid)[:24], type(x).__name__, x))
    return out


def catalog_releases(fetcher, timeout):
    """The newest app and cores as the repository's updates.json lists them (one small request); None when there is no
    usable catalog."""
    try:
        raw = fetcher(CATALOG_URL, None, MAX_CATALOG, "application/json", timeout)["data"]
        out = parse_catalog(raw)
        if out is not None:
            corecatalog.save_retired(app_dir(), json.loads(raw.decode("utf-8")).get("retired"))
    except UpdateError as e:
        if e.key != "msg.update_failed":            # no internet: the API would fail too
            raise
        _log("updates.json: %s" % e.detail)
        out = None
    if out is None:
        _log("updates.json not usable: asking the release list")
    return out


def check(fetcher=None, timeout=TIMEOUT):
    """timeout: seconds per request (the automatic check at launch uses about 5)."""
    fetcher = fetcher or fetch
    data = catalog_releases(fetcher, timeout)
    if data is None:
        data = list_releases(fetcher, timeout)
    rels = [r for r in data if isinstance(r, dict) and not r.get("draft") and parse_version(r.get("tag_name"))
            and str(r.get("tag_name")).lstrip().lower().startswith("v")]
    if not rels:
        raise UpdateError("msg.update_no_release")
    best = max(rels, key=lambda r: (parse_version(r["tag_name"]), str(r.get("published_at") or "")))
    adir = app_dir()
    var = variant(adir)
    cur = parse_version(installed_version()) or (0, 0, 0)
    lat = parse_version(best["tag_name"])
    asset = pick_asset(best, var)
    out = {"current": fmt_version(cur), "latest": fmt_version(lat), "tag": best["tag_name"],
           "date": str(best.get("published_at") or best.get("created_at") or "")[:10],
           "prerelease": bool(best.get("prerelease")), "variant": var, "update": lat > cur,
           "build_id": build_id(adir)}
    if asset:
        out["asset"] = {"name": asset.get("name"), "size": asset.get("size"),
                        "digest": asset.get("digest") or None, "updated_at": asset.get("updated_at")}
        out["_url"] = asset.get("browser_download_url")
    elif out["update"]:
        raise UpdateError("msg.update_no_asset", "%s has no %s package" % (best["tag_name"], var))
    out["app_update"] = out["update"]
    out["cores"] = {k: {"bundled": v} for k, v in coreversion.bundled_versions(adir).items()}
    no_driver = []
    ups, unsupported = core_updates(data, cur, adir, no_driver, quick=timeout < TIMEOUT)
    out["core_no_driver"] = no_driver
    if no_driver and timeout >= TIMEOUT:            # Vulkan cores that only lack a driver: can this console use ours?
        out["vulkan_driver"] = vkdriver.check(adir, _frontend_arch(adir))
        _log("check: Vulkan driver of ours: %s" % json.dumps(out["vulkan_driver"], sort_keys=True))
    for u in ups:
        c = out["cores"].setdefault(u["core"], {})
        c["latest"], c["name"], c["new"] = u["version"], u["name"], u["new"]
    out["core_unsupported"] = unsupported
    for u in unsupported:
        out["cores"].setdefault(u["core"], {}).update(latest=u["version"], name=u["name"], needs_app=True)
    out["core_updates"] = [{k: v for k, v in u.items() if k not in ("_url", "_manifest")} for u in ups]
    out["_core_updates"] = ups
    out["kind"] = "app" if out["app_update"] else ("cores" if ups else None)
    out["update"] = bool(out["app_update"] or ups)
    if out["kind"] == "cores":
        out["download_bytes"] = sum(int(u["asset"].get("size") or 0) for u in ups)
    _log("check: installed %s, newest %s (%s%s), %s, build %s; cores %s" % (
        out["current"], out["latest"], out["tag"], ", pre-release" if out["prerelease"] else "",
        "update available" if out["app_update"] else "up to date", out["build_id"] or "?",
        ", ".join("%s %s%s" % (k, v.get("bundled") or "?", " -> %s" % v["latest"] if v.get("latest") else "")
                  for k, v in sorted(out["cores"].items())) or "-"))
    return out


def _frontend_arch(adir):
    """The ABI of the RetroArch this console starts (retroarch.py), or None."""
    try:
        import cores
        return cores.Ctx(os.environ.get("PIXELTETHER_FW_ROOT") or "/", adir).arch
    except Exception as e:                      # never in the way of an update check
        _log("check: frontend not known (%s)" % e)
        return None


def _drop_by_console(best, adir, bundled, no_driver, quick):
    """What this console cannot use goes out of ``best``: cores without a build for its frontend, Vulkan cores without a
    driver, and the ordinary core where another takes its place. With a driver both the Vulkan and the OpenGL core are
    offered (the player picks by game; Vulkan goes first, corecatalog.choice). None is taken from who has it."""
    if not any(u["_manifest"]["requires"] or u["_manifest"]["instead_of"] or len(u["_manifest"]["files"]) == 1 for u in best.values()):
        return
    arch = _frontend_arch(adir)
    for name in sorted(best):
        if arch and arch not in best[name]["_manifest"]["files"]:
            _log("check: %s has no %s build: not offered" % (name, arch))
            del best[name]
    if not any(u["_manifest"]["requires"] for u in best.values()):
        return _drop_replaced(best, bundled)
    vk = (vulkan.cached(adir) if quick else None) or vulkan.detect(adir, arch)
    _log("check: Vulkan driver: %s" % (vk["gpu"] or "yes" if vk["driver"] else "none"))
    for name in sorted(best):
        man = best[name]["_manifest"] if name in best else None
        if not man or not man["requires"]:
            continue
        if not vk["driver"]:
            if name not in bundled:
                no_driver.append({"core": name, "name": man["name"], "instead_of": man["instead_of"]})
                del best[name]
    _drop_replaced(best, bundled)


def _drop_replaced(best, bundled):
    for of in {u["_manifest"]["instead_of"] for u in best.values()}:
        if of in best and of not in bundled:
            del best[of]


def core_updates(releases, app_version, adir, no_driver=None, quick=False):
    """(updates, unsupported): the newest core release per core id that is newer than the core the app carries
    (or a core the app does not have yet). A core release counts only with a valid manifest whose core /
    version match its tag and whose asset is attached; anything else is skipped (logged). A newer core that
    needs a newer app (min_app, or a capability this app does not provide) goes to ``unsupported``. Vulkan cores left
    out because the console has no driver are added to ``no_driver``; ``quick``: the last answer about it will do."""
    bundled = coreversion.bundled_versions(adir)
    gone = corecatalog.retired(adir)
    best, unsup = {}, {}
    for r in releases:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        m = CORE_TAG_RE.match(str(r.get("tag_name") or "").strip())
        if not m:
            continue
        name, ver = m.group(1), m.group(2)
        if name in gone:                            # its successors are offered
            continue
        man = r.get("_manifest") or coreversion.from_release_body(r.get("body"))
        if not man or man.get("kind") != "core" or man["core"] != name or man["version"] != ver:
            _log("check: %s skipped (no valid component manifest)" % r.get("tag_name"))
            continue
        ok, _why = corecatalog.supported(man)
        if ok and coreversion.parse(man["min_app"]) > app_version:
            ok = False
        if not ok:
            if name not in unsup or coreversion.parse(ver) > coreversion.parse(unsup[name]["version"]):
                unsup[name] = {"core": name, "version": ver, "name": man["name"], "tag": r["tag_name"],
                               "min_app": man["min_app"], "capability": man["capability"]}
            _log("check: %s needs a newer PixelTether (min_app %s, capability %s): not offered"
                 % (r["tag_name"], man["min_app"], man["capability"]))
            continue
        asset = next((a for a in r.get("assets") or [] if a.get("name") == man["asset"]), None)
        if not asset or not asset.get("browser_download_url"):
            _log("check: %s has no %s asset: skipped" % (r["tag_name"], man["asset"]))
            continue
        if name not in best or coreversion.parse(ver) > coreversion.parse(best[name]["version"]):
            best[name] = {"core": name, "version": ver, "from": bundled.get(name), "tag": r["tag_name"],
                          "name": man["name"], "new": name not in bundled, "capability": man["capability"],
                          "asset": {"name": asset.get("name"), "size": asset.get("size"),
                                    "digest": asset.get("digest") or None},
                          "_url": asset["browser_download_url"], "_manifest": man}
    _drop_by_console(best, adir, bundled, no_driver if no_driver is not None else [], quick)
    out = []
    for name in sorted(best):
        b = coreversion.parse(bundled.get(name) or "0.0.0")
        if coreversion.parse(best[name]["version"]) > b:
            out.append(best[name])
    newer_unsup = [u for n, u in sorted(unsup.items())
                   if coreversion.parse(u["version"]) > coreversion.parse(bundled.get(n) or "0.0.0")
                   and not (n in best and coreversion.parse(best[n]["version"]) >= coreversion.parse(u["version"]))]
    return out, newer_unsup


# -- package checks and install ----------------------------------------------------------------
def _layout(var):
    """(root folder inside the zip, files that must exist, extra top-level files allowed)."""
    if var == "muos":
        return "PixelTether", ["PixelTether/pixeltether.py", "PixelTether/mux_launch.sh",
                               "PixelTether/backend/ptctl.py", "PixelTether/backend/contract.py"], []
    return "pixeltether", ["PixelTether.sh", "pixeltether/pixeltether.py", "pixeltether/backend/ptctl.py",
                           "pixeltether/backend/contract.py"], ["PixelTether.sh"]


def verify_zip(path, var, want_version):
    root, required, extra = _layout(var)
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise UpdateError("msg.update_bad_package", "not a zip: %s" % e)
    with z:
        try:
            bad = z.testzip()
        except Exception as e:                      # truncated members raise instead of returning a name
            raise UpdateError("msg.update_bad_package", "zip check failed: %s" % e)
        if bad:
            raise UpdateError("msg.update_bad_package", "corrupt member %s" % bad)
        names = []
        for info in z.infolist():
            n = info.filename
            parts = n.replace("\\", "/").split("/")
            if n.startswith("/") or "\\" in n or ".." in parts or ":" in parts[0]:
                raise UpdateError("msg.update_bad_package", "unsafe path %s" % n[:80])
            mode = (info.external_attr >> 16) & 0o170000
            if mode and mode not in (stat.S_IFREG, stat.S_IFDIR):
                raise UpdateError("msg.update_bad_package", "link or special file %s" % n[:80])
            if not (parts[0] == root or n in extra):
                raise UpdateError("msg.update_bad_package", "unexpected top-level entry %s" % n[:80])
            if parts[0] == root and len(parts) > 1 and parts[1] in ("conf", BAK):
                raise UpdateError("msg.update_bad_package", "package must not ship %s" % n[:80])
            names.append(n)
        missing = [r for r in required if r not in names]
        if missing:
            raise UpdateError("msg.update_bad_package", "missing %s" % ", ".join(missing))
        src = z.read(root + "/backend/contract.py").decode("utf-8", "replace")
        m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)', src, re.M)
        if not m or parse_version(m.group(1)) != want_version:
            raise UpdateError("msg.update_bad_package", "package version %s, release %s"
                              % (m.group(1) if m else "?", fmt_version(want_version)))
    return root


def _extract(path, dest):
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            out = os.path.join(dest, *info.filename.split("/"))
            if info.filename.endswith("/"):
                os.makedirs(out, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst, 65536)
            if (info.external_attr >> 16) & 0o111:
                try:
                    os.chmod(out, 0o755)            # executables only; exFAT/vfat ignore modes
                except OSError:
                    pass


def _tree_hash(d):
    h = hashlib.sha256()
    if not os.path.isdir(d):
        return None
    for dp, dns, fns in os.walk(d):
        dns.sort()
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            h.update(os.path.relpath(p, d).encode("utf-8", "replace"))
            try:
                with open(p, "rb") as f:
                    for b in iter(lambda: f.read(65536), b""):
                        h.update(b)
            except OSError:
                pass
    return h.hexdigest()


def _cores_changed(old_app, new_app):
    """Does the new package bring a core version this app did not have? (components.json also names the app version, so
    comparing whole folders said yes on every update.)"""
    old, new = coreversion.bundled_versions(old_app), coreversion.bundled_versions(new_app)
    if not old or not new:                          # cores without version strings (before v0.8.2)
        return _tree_hash(os.path.join(old_app, "cores")) != _tree_hash(os.path.join(new_app, "cores"))
    return any(old.get(k) != v for k, v in new.items())


def carry_cores(old_app, new_app):
    """Copy into the new app the cores the old one downloaded from core releases and the new package lacks or has older.
    Every file must match the old app's components.json. Returns the ids; a core that cannot be carried is left out (the
    updater offers it again)."""
    old, new = coreversion.bundled(old_app), coreversion.bundled(new_app)
    if not old or not new:
        return []
    done = []
    ovar, nvar = _default_variant(old_app), _default_variant(new_app)
    for cid, c in sorted(old["cores"].items()):
        have = new["cores"].get(cid)
        if have and coreversion.parse(have["version"]) >= coreversion.parse(c["version"]):
            continue
        cat = os.path.join(corecatalog.catalog_dir(old_app), cid + ".json")
        if cid not in corecatalog.BUILTIN_IDS and not os.path.isfile(cat):
            continue
        copies = []
        for arch, kinds in c["files"].items():
            for kind, want in kinds.items():
                fn = {"so": "%s_pixeltether_libretro.so", "info": "%s_pixeltether_libretro.info",
                      "stock": "%s_pixeltether_stock.so"}[kind] % cid
                src = os.path.join(old_app, "cores", arch, ovar, fn)
                if not os.path.isfile(src) or coreversion.sha256(src) != want["sha256"]:
                    copies = None
                    break
                copies.append((src, os.path.join(new_app, "cores", arch, nvar, fn)))
            if copies is None:
                break
        if not copies:
            _log("%s %s not carried over: its files are missing or changed" % (cid, c["version"]))
            continue
        if cid not in corecatalog.BUILTIN_IDS:
            copies.append((cat, os.path.join(corecatalog.catalog_dir(new_app), cid + ".json")))
        for src, dst in copies:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        new["cores"][cid] = c
        done.append(cid)
    if done:
        with open(os.path.join(new_app, "cores", coreversion.MANIFEST), "w") as f:
            json.dump(new, f, indent=1, sort_keys=True)
    return done


def _is_log(name):
    return name.endswith(".log") or name in LOG_NAMES


def _copy_entry(src, dst):
    if os.path.islink(src):
        return
    if os.path.isdir(src):
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        shutil.copytree(src, dst, symlinks=True)
    else:
        shutil.copy2(src, dst)


def _rm(p):
    if os.path.isdir(p) and not os.path.islink(p):
        shutil.rmtree(p, ignore_errors=True)
    elif os.path.lexists(p):
        try:
            os.unlink(p)
        except OSError:
            pass


def strip_cores(d):
    """Remove the .so / .info files under ``d`` (the .bak copy of the previous version). Returns the count."""
    n = 0
    for base, _dirs, files in os.walk(d, followlinks=False):
        for f in files:
            if f.endswith((".so", ".info")):
                try:
                    os.unlink(os.path.join(base, f))
                    n += 1
                except OSError as e:
                    _log("could not remove %s from .bak: %s" % (f, e))
    return n


def apply(fetcher=None, info=None):
    """Check, download, verify and install. Returns a dict for the UI; raises UpdateError on failure (the
    installed app is then unchanged)."""
    fetcher = fetcher or fetch
    info = info or check(fetcher)
    if not info.get("update"):
        return dict(info, installed=False)
    if info.get("kind") == "cores":
        return apply_cores(info, fetcher)
    adir = app_dir()
    var = info["variant"]
    parent = os.path.dirname(adir)
    asset = info.get("asset") or {}
    url = info.get("_url")
    if not url:
        raise UpdateError("msg.update_no_asset")
    work = os.path.join(parent, STAGING)
    old = os.path.join(parent, OLD)
    _progress(None)
    _rm(work)
    try:
        os.makedirs(work)
    except OSError as e:
        raise UpdateError("msg.update_not_writable", str(e)[:160])
    try:
        need = int(asset.get("size") or 0)
        try:
            free = shutil.disk_usage(parent).free
        except OSError:
            free = None
        if free is not None and need and free < 3 * need + (8 << 20):
            raise UpdateError("msg.update_no_space", "%d bytes free, about %d needed" % (free, 3 * need))
        pkg = os.path.join(work, "download.zip")
        _log("downloading %s (%s bytes) for %s" % (asset.get("name"), need or "?", info["latest"]))
        global _on_bytes
        _progress("download", 0, need)
        _on_bytes = lambda n: _progress("download", n, need)
        try:
            got = fetcher(url, pkg, MAX_PKG_BYTES, ACCEPT_BIN, TIMEOUT)
        finally:
            _on_bytes = None
        _progress("verify", got["size"], need)
        if need and got["size"] != need:
            raise UpdateError("msg.update_bad_package", "size %d, release says %d" % (got["size"], need))
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:"):
            if got["sha256"] != digest[7:].lower():
                raise UpdateError("msg.update_bad_package", "sha256 mismatch")
            verified = "size, sha256 (from the release API), zip CRC, layout, version"
        else:
            verified = "size, zip CRC, layout, version (the release API gave no sha256)"
        root = verify_zip(pkg, var, parse_version(info["latest"]))
        new_tree = os.path.join(work, "new")
        _progress("install", got["size"], need)
        _extract(pkg, new_tree)
        new_app = os.path.join(new_tree, root)
        shipped = set(os.listdir(new_app))
        kept = []
        for e in sorted(os.listdir(adir)):
            if e in (BAK,):
                continue
            if e == "conf" or _is_log(e) or e not in shipped:
                _copy_entry(os.path.join(adir, e), os.path.join(new_app, e))
                kept.append(e)
        carried = carry_cores(adir, new_app)
        cores_changed = _cores_changed(adir, new_app)
        conf = os.path.join(new_app, "conf")
        os.makedirs(conf, exist_ok=True)
        with open(os.path.join(conf, FLAG), "w") as f:
            json.dump({"from": info["current"], "to": info["latest"], "cores_changed": cores_changed,
                       "at": int(time.time())}, f)
        os.remove(pkg)
    except UpdateError:
        _rm(work)
        _progress(None)
        raise
    except (OSError, zipfile.BadZipFile, ValueError) as e:
        _rm(work)
        _progress(None)
        raise UpdateError("msg.update_failed", "%s: %s" % (type(e).__name__, str(e)[:160]))

    # swap: nothing above touched the installed app
    launcher = os.path.join(parent, "PixelTether.sh")
    new_launcher = os.path.join(new_tree, "PixelTether.sh")
    _rm(old)
    try:
        os.rename(adir, old)
    except OSError as e:
        _rm(work)
        _progress(None)
        raise UpdateError("msg.update_not_writable", str(e)[:160])
    saved = os.path.join(old, ".launcher-PixelTether.sh")
    launcher_replaced = False
    try:
        os.rename(new_app, adir)
        if var == "portmaster":
            if os.path.isfile(launcher):
                shutil.copy2(launcher, saved)
            os.replace(new_launcher, launcher)
            launcher_replaced = True
            try:
                os.chmod(launcher, 0o755)
            except OSError:
                pass
    except OSError as e:
        _log("install failed (%s): rolling back" % e)
        for step in ("app", "launcher"):
            try:
                if step == "app":
                    if os.path.isdir(adir) and os.path.isdir(old):
                        os.rename(adir, os.path.join(work, "failed"))
                    if os.path.isdir(old) and not os.path.exists(adir):
                        os.rename(old, adir)
                restored = os.path.join(adir, ".launcher-PixelTether.sh")
                if step == "launcher" and os.path.isfile(restored):
                    if launcher_replaced:
                        os.replace(restored, launcher)
                    else:
                        os.remove(restored)
            except OSError as e2:
                _log("rollback step %s failed: %s" % (step, e2))
        _rm(work)
        _progress(None)
        raise UpdateError("msg.update_failed", "install: %s" % str(e)[:160])
    # the previous version becomes <app>/.bak (one version only); failures here are not fatal
    try:
        _rm(os.path.join(old, BAK))
        _rm(os.path.join(adir, BAK))
        os.rename(old, os.path.join(adir, BAK))
        n = strip_cores(os.path.join(adir, BAK))
        if n:
            _log("removed %d core/info copies from .bak (only the installed cores stay)" % n)
    except OSError as e:
        _log("could not keep the previous version in .bak: %s" % e)
    _rm(work)
    _progress(None)
    _log("installed %s -> %s (%s); verified: %s; kept: %s; downloaded cores carried over: %s; cores changed: %s"
         % (info["current"], info["latest"], var, verified, ", ".join(kept) or "-", ", ".join(carried) or "-", cores_changed))
    return {"installed": True, "from": info["current"], "to": info["latest"], "verified": verified,
            "cores_changed": cores_changed, "kept": kept, "restart_exit": RESTART_EXIT}


# -- core-only updates ---------------------------------------------------------------------------
def verify_core_zip(path, man):
    """Check a core zip against its manifest: zip CRC, safe paths, one top folder, and for every arch the
    manifest lists the .so (ELF, sha256, size, embedded version), the .info (sha256, size), and when declared
    the pinned stock core (ELF, sha256, size). Returns {arch: {"so": member, "info": member[, "stock": member]}}."""
    name = man["core"]
    so_fn, info_fn, stock_fn = man["so"], man["info"], man.get("stock_so")
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise UpdateError("msg.update_bad_package", "not a zip: %s" % e)
    with z:
        try:
            bad = z.testzip()
        except Exception as e:
            raise UpdateError("msg.update_bad_package", "zip check failed: %s" % e)
        if bad:
            raise UpdateError("msg.update_bad_package", "corrupt member %s" % bad)
        tops = set()
        names = {}
        for zi in z.infolist():
            n = zi.filename
            parts = n.replace("\\", "/").split("/")
            if n.startswith("/") or "\\" in n or ".." in parts or ":" in parts[0]:
                raise UpdateError("msg.update_bad_package", "unsafe path %s" % n[:80])
            mode = (zi.external_attr >> 16) & 0o170000
            if mode and mode not in (stat.S_IFREG, stat.S_IFDIR):
                raise UpdateError("msg.update_bad_package", "link or special file %s" % n[:80])
            tops.add(parts[0])
            names[n] = zi
        if len(tops) != 1:
            raise UpdateError("msg.update_bad_package", "expected one top folder, got %d" % len(tops))
        top = tops.pop()
        out = {}
        for arch, f in sorted(man["files"].items()):
            so_m, info_m = "%s/%s/%s" % (top, arch, so_fn), "%s/%s" % (top, info_fn)
            stock_m = ("%s/%s/%s" % (top, arch, stock_fn)) if (stock_fn and "stock" in f) else None
            checks = [(so_m, f["so"]), (info_m, f["info"])]
            if stock_m:
                checks.append((stock_m, f["stock"]))
            for m, want in checks:
                if m not in names:
                    raise UpdateError("msg.update_bad_package", "missing %s" % m[:100])
                data = z.read(m)
                if len(data) != want["size"] or hashlib.sha256(data).hexdigest() != want["sha256"]:
                    raise UpdateError("msg.update_bad_package", "%s does not match the manifest" % m[:100])
                if m in (so_m, stock_m) and data[:4] != b"\x7fELF":
                    raise UpdateError("msg.update_bad_package", "%s is not a shared object" % m[:100])
                if m == so_m:
                    got = coreversion.ID_RE.search(data)
                    if not got or got.group(1).decode() != name or got.group(2).decode() != man["version"]:
                        raise UpdateError("msg.update_bad_package", "%s does not carry version %s"
                                          % (m[:100], man["version"]))
            out[arch] = {"so": so_m, "info": info_m}
            if stock_m:
                out[arch]["stock"] = stock_m
    return out


def _default_variant(adir):
    try:
        with open(os.path.join(adir, "cores", "variants.json")) as f:
            v = json.load(f).get("default")
        if isinstance(v, str) and re.match(r"^[A-Za-z0-9._-]{1,32}$", v):
            return v
    except (OSError, ValueError, AttributeError):
        pass
    return "glibc2.28"


def apply_cores(info, fetcher=None):
    """Download only the newer core zips (one that cannot be downloaded or verified is left out and reported in
    "failed"; the others go on), verify them, swap the files into <app>/cores/<arch>/<variant>/ (every
    arch the app carries) with a rollback journal, then update cores/components.json. Raises UpdateError with
    the app's cores unchanged on any failure."""
    fetcher = fetcher or fetch
    ups = info.get("_core_updates") or []
    if not ups:
        return dict(info, installed=False)
    adir = app_dir()
    parent = os.path.dirname(adir)
    work = os.path.join(parent, STAGING)
    variant_dir = _default_variant(adir)
    _progress(None)
    _rm(work)
    try:
        os.makedirs(work)
    except OSError as e:
        raise UpdateError("msg.update_not_writable", str(e)[:160])
    need = sum(int(u["asset"].get("size") or 0) for u in ups)
    journal = []                                   # (dest, backup or None)
    try:
        try:
            free = shutil.disk_usage(parent).free
        except OSError:
            free = None
        if free is not None and need and free < 3 * need + (8 << 20):
            raise UpdateError("msg.update_no_space", "%d bytes free, about %d needed" % (free, 3 * need))
        done = 0
        staged = []                                # (core, manifest, zip path, members)
        failed, first = [], None
        global _on_bytes
        for u in ups:
            asset, man = u["asset"], u["_manifest"]
            size = int(asset.get("size") or 0)
            zp = os.path.join(work, "%s.zip" % u["core"])
            _log("core update: downloading %s (%s bytes): %s %s -> %s"
                 % (asset.get("name"), size or "?", u["core"], u.get("from") or "?", u["version"]))
            _progress("download", done, need)
            _on_bytes = lambda n, base=done: _progress("download", base + n, need)
            try:
                try:
                    got = fetcher(u["_url"], zp, MAX_CORE_ZIP, ACCEPT_BIN, TIMEOUT)
                finally:
                    _on_bytes = None
                _progress("verify", done + size, need)
                if size and got["size"] != size:
                    raise UpdateError("msg.update_bad_package", "%s: size %d, release says %d"
                                      % (asset.get("name"), got["size"], size))
                dg = str(asset.get("digest") or "")
                if dg.startswith("sha256:") and got["sha256"] != dg[7:].lower():
                    raise UpdateError("msg.update_bad_package", "%s: sha256 mismatch" % asset.get("name"))
                staged.append((u["core"], man, zp, verify_core_zip(zp, man)))
            except UpdateError as e:
                first = first or e
                failed.append({"core": u["core"], "name": u["name"], "error": e.key})
                _log("core update: %s %s left out: %s %s" % (u["core"], u["version"], e.key, e.detail))
            done += size
        if not staged:
            raise first
        ups = [u for u in ups if any(u["core"] == s[0] for s in staged)]
        _progress("install", done, need)
        bmeta = coreversion.bundled(adir) or {"schema": coreversion.SCHEMA, "kind": "app", "app": info.get("current"),
                                              "cores": {}}
        for core, man, zp, members in staged:
            files = {}
            with zipfile.ZipFile(zp) as z:
                for arch, mm in sorted(members.items()):
                    dest_dir = os.path.join(adir, "cores", arch, variant_dir)
                    if not os.path.isdir(os.path.join(adir, "cores", arch)):
                        _log("core update: the app carries no %s cores: %s skipped" % (arch, arch))
                        continue
                    os.makedirs(dest_dir, exist_ok=True)
                    items = [("so", mm["so"]), ("info", mm["info"])]
                    if "stock" in mm:
                        items.append(("stock", mm["stock"]))
                    for kind, member in items:
                        dest = os.path.join(dest_dir, os.path.basename(member))
                        tmp = os.path.join(dest_dir, ".%s.pt-new%d" % (os.path.basename(member), os.getpid()))
                        with z.open(member) as src, open(tmp, "wb") as dst:
                            shutil.copyfileobj(src, dst, 65536)
                        bak = None
                        if os.path.exists(dest):
                            bak = os.path.join(work, "old-%d" % len(journal))
                            shutil.copy2(dest, bak)
                        journal.append((dest, bak, tmp))
                        os.replace(tmp, dest)
                    files[arch] = man["files"][arch]
            bmeta["cores"][core] = {"version": man["version"], "files": files}
            if core not in corecatalog.BUILTIN_IDS:          # a core this app did not ship: its catalog entry
                cdir = corecatalog.catalog_dir(adir)
                os.makedirs(cdir, exist_ok=True)
                cp = os.path.join(cdir, core + ".json")
                cbak = None
                if os.path.isfile(cp):
                    cbak = os.path.join(work, "old-%d" % len(journal))
                    shutil.copy2(cp, cbak)
                journal.append((cp, cbak, None))
                with open(cp + ".pt-new", "w") as f:
                    json.dump(man, f, indent=1, sort_keys=True)
                os.replace(cp + ".pt-new", cp)
        cm = os.path.join(adir, "cores", coreversion.MANIFEST)
        old_cm = None
        if os.path.isfile(cm):
            old_cm = os.path.join(work, "old-components.json")
            shutil.copy2(cm, old_cm)
        journal.append((cm, old_cm, None))
        tmpc = cm + ".pt-new"
        with open(tmpc, "w") as f:
            json.dump(bmeta, f, indent=1, sort_keys=True)
        os.replace(tmpc, cm)
    except BaseException as e:
        for dest, bak, tmp in reversed(journal):
            try:
                if bak:
                    shutil.copy2(bak, dest + ".pt-back")
                    os.replace(dest + ".pt-back", dest)
                elif os.path.exists(dest):
                    os.remove(dest)
                if tmp and os.path.exists(tmp):
                    os.remove(tmp)
            except OSError as e2:
                _log("core update rollback of %s failed: %s" % (dest, e2))
        if journal:
            _log("core update failed (%s): %d file(s) rolled back" % (getattr(e, "detail", None) or e, len(journal)))
        _rm(work)
        _progress(None)
        if isinstance(e, UpdateError):
            raise
        if isinstance(e, (OSError, zipfile.BadZipFile, ValueError, KeyError)):
            raise UpdateError("msg.update_failed", "%s: %s" % (type(e).__name__, str(e)[:160]))
        raise
    _rm(work)
    _progress(None)
    frm = {u["core"]: u.get("from") for u in ups}
    to = {u["core"]: u["version"] for u in ups}
    _log("core update installed: %s; verified: size, sha256 (release API), zip CRC, per-file sha256 and version "
         "(manifest); the UI installs them into RetroArch next" % ", ".join(
             "%s %s -> %s" % (k, frm[k] or "?", to[k]) for k in sorted(to)))
    return {"installed": True, "kind": "cores", "cores": sorted(to), "from": frm, "to": to,
            "current": info.get("current"), "downloaded": need, "install_needed": True, "failed": failed,
            "names": {u["core"]: u["name"] for u in ups}, "new": sorted(u["core"] for u in ups if u["new"]),
            "verified": "size, sha256 (from the release API), zip CRC, per-file sha256 and version (manifest)"}


def take_flag(conf_dir):
    """The note left by apply() for the first start of the new version (read once, then removed)."""
    p = os.path.join(conf_dir, FLAG)
    try:
        with open(p, "r") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    try:
        os.remove(p)
    except OSError:
        pass
    return d if isinstance(d, dict) else None


def main(argv):
    """`update check [--quick]` / `update apply` / `update cores` (only the cores, also when the app has an update).
    Returns (dict, exit code)."""
    sub = argv[0] if argv else "check"
    try:
        if sub == "check":
            out = check(timeout=5 if "--quick" in argv else TIMEOUT)
        elif sub == "apply":
            out = apply()
        elif sub == "cores":
            out = apply_cores(check())
        elif sub == "vulkan-driver":
            adir = app_dir()
            out = vkdriver.install(adir, _frontend_arch(adir), fetch, ACCEPT_BIN, _log)
        else:
            return {"error": "msg.bad_args", "detail": "usage: update check|apply|cores|vulkan-driver"}, 2
    except UpdateError as e:
        _log("%s: %s %s" % (sub, e.key, e.detail))
        return {"error": e.key, "detail": e.detail}, 1
    out = {k: v for k, v in out.items() if not k.startswith("_")}
    return out, 0
