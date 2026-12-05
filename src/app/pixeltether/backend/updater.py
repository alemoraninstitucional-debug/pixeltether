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
  the previous version in <app>/.bak/ (one version only). Any failure before the swap leaves the current app
  untouched; a failure during the swap renames everything back.
- HTTPS: urllib + ssl with certificate checks (system CA bundle); when the certificate store is missing, curl or
  GNU wget, both verifying TLS. Certificate checks are never disabled. User-Agent "PixelTether-updater", no
  personal data in any request.
Exit code RESTART_EXIT (77) from the UI asks the launcher to start the app once more after an update.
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

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

REPO = "alemoraninstitucional-debug/pixeltether"
API_URL = "https://api.github.com/repos/%s/releases?per_page=30" % REPO
USER_AGENT = "PixelTether-updater"
ACCEPT_API = "application/vnd.github+json"
ACCEPT_BIN = "application/octet-stream"
MAX_API_BYTES = 4 << 20
MAX_PKG_BYTES = 128 << 20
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
def check(fetcher=None, timeout=TIMEOUT):
    """timeout: seconds per request (the automatic check at launch uses about 5)."""
    fetcher = fetcher or fetch
    url = os.environ.get("PT_UPDATE_API") if _test_mode() and os.environ.get("PT_UPDATE_API") else API_URL
    raw = fetcher(url, None, MAX_API_BYTES, ACCEPT_API, timeout)["data"]
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise UpdateError("msg.update_failed", "release list is not JSON")
    if not isinstance(data, list):
        raise UpdateError("msg.update_failed", "unexpected release list")
    rels = [r for r in data if isinstance(r, dict) and not r.get("draft") and parse_version(r.get("tag_name"))]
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
    _log("check: installed %s, newest %s (%s%s), %s, build %s" % (
        out["current"], out["latest"], out["tag"], ", pre-release" if out["prerelease"] else "",
        "update available" if out["update"] else "up to date", out["build_id"] or "?"))
    return out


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


def apply(fetcher=None, info=None):
    """Check, download, verify and install. Returns a dict for the UI; raises UpdateError on failure (the
    installed app is then unchanged)."""
    fetcher = fetcher or fetch
    info = info or check(fetcher)
    if not info.get("update"):
        return dict(info, installed=False)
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
        cores_changed = _tree_hash(os.path.join(adir, "cores")) != _tree_hash(os.path.join(new_app, "cores"))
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
    except OSError as e:
        _log("could not keep the previous version in .bak: %s" % e)
    _rm(work)
    _progress(None)
    _log("installed %s -> %s (%s); verified: %s; kept: %s; cores changed: %s"
         % (info["current"], info["latest"], var, verified, ", ".join(kept) or "-", cores_changed))
    return {"installed": True, "from": info["current"], "to": info["latest"], "verified": verified,
            "cores_changed": cores_changed, "kept": kept, "restart_exit": RESTART_EXIT}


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
    """`update check [--quick]` / `update apply`. Returns (dict, exit code)."""
    sub = argv[0] if argv else "check"
    try:
        if sub == "check":
            out = check(timeout=5 if "--quick" in argv else TIMEOUT)
        elif sub == "apply":
            out = apply()
        else:
            return {"error": "msg.bad_args", "detail": "usage: update check|apply"}, 2
    except UpdateError as e:
        _log("%s: %s %s" % (sub, e.key, e.detail))
        return {"error": e.key, "detail": e.detail}, 1
    out = {k: v for k, v in out.items() if not k.startswith("_")}
    return out, 0
