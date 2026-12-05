"""Core <-> linkd link info (link.sock), the player uid, survival of linkd when the app exits and the
diagnostics section. The real cores are exercised by tools/t_coreipc.sh (gpSP / Gambatte as root and
as uid 1000); here the Python side. Tests that change uids need root and skip otherwise."""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import linkd  # noqa: E402
import linksock  # noqa: E402
import net_common as nc  # noqa: E402
import sysreport  # noqa: E402

ROOT = os.geteuid() == 0
KEY = "5d1f0c7e2a9b4c3d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d"


def query_as(uid, path):
    """link.sock reply as seen by a client running as `uid` (fork + setuid; root only)."""
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)
            out = linksock.query(path)
            os.write(w, json.dumps(out).encode())
        finally:
            os._exit(0)
    os.close(w)
    data = b""
    while True:
        b = os.read(r, 65536)
        if not b:
            break
        data += b
    os.close(r)
    os.waitpid(pid, 0)
    return json.loads(data.decode() or "null")


class Env(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="ptipc")
        os.chmod(self.d, 0o755)
        self.env = mock.patch.dict(os.environ, {"PT_ALLOW_TEST": "1", "PT_STATE_DIR": self.d,
                                                "PIXELTETHER_STATUS": os.path.join(self.d, "status.json")})
        self.env.start()
        for k in ("SUDO_UID", "SUDO_GID", "PT_PLAYER_UID", "PT_PLAYER_SCAN", "PT_LINK_ABSTRACT"):
            os.environ.pop(k, None)
        nc._player_cache[:] = [0.0, None]

    def tearDown(self):
        self.env.stop()
        nc._player_cache[:] = [0.0, None]
        subprocess.run(["rm", "-rf", self.d])


class LinkSock(Env):
    INFO = {"service": "linkd", "state": "connected", "reason": "linked", "local_ip": "10.0.0.1",
            "peer_ip": "10.0.0.2", "session_id": "a1b2c3d4e5f60718", "session_key": KEY}

    def serve(self, **kw):
        s = linksock.LinkInfoServer(lambda: dict(self.INFO), log=lambda m: self.logs.append(m), **kw)
        self.logs = []
        self.assertTrue(s.start())
        self.addCleanup(s.stop)
        return s

    def test_socket_next_to_status_json_and_reply(self):
        s = self.serve()
        p = os.path.join(self.d, "link.sock")
        self.assertEqual(s.path, p)
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o666, "access control is SO_PEERCRED, not the mode")
        r = linksock.query(p)
        self.assertEqual((r["state"], r["reason"], r["session_key"]), ("connected", "linked", KEY))
        self.assertTrue(any("uid %d" % os.geteuid() in m for m in self.logs), self.logs)

    def test_test_dirs_never_claim_the_abstract_name(self):
        self.assertFalse(linksock.use_abstract())
        os.environ["PT_LINK_ABSTRACT"] = "1"
        self.assertTrue(linksock.use_abstract())
        with mock.patch.dict(os.environ, {"PIXELTETHER_STATUS": "/tmp/pixeltether/status.json"}):
            os.environ.pop("PT_LINK_ABSTRACT")
            self.assertTrue(linksock.use_abstract(), "the real state dir also listens on @pixeltether-link")

    def test_abstract_name_answers(self):
        name = "\0pixeltether-link-test-%d" % os.getpid()
        with mock.patch.object(linksock, "ABSTRACT", name):
            self.serve(abstract=True)
            r = linksock.query(name)
        self.assertEqual(r["reason"], "linked")

    def test_stale_socket_replaced_other_files_untouched(self):
        p = os.path.join(self.d, "link.sock")
        old = socket.socket(socket.AF_UNIX)
        old.bind(p)
        old.close()                                       # a dead daemon's socket
        s = self.serve()
        self.assertEqual(linksock.query(p)["reason"], "linked")
        s.stop()
        self.assertFalse(os.path.exists(p), "stop removes our socket")
        with open(p, "w") as f:
            f.write("not a socket")
        s2 = linksock.LinkInfoServer(lambda: {}, log=lambda m: None)
        s2.start()
        self.addCleanup(s2.stop)
        with open(p) as f:
            self.assertEqual(f.read(), "not a socket")

    def test_stop_returns_quickly_and_idles_in_select(self):
        s = self.serve()
        t0 = time.monotonic()
        s.stop()
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertFalse(s.thread.is_alive())

    @unittest.skipUnless(ROOT, "needs root (setuid)")
    def test_peercred_root_player_allowed_others_refused(self):
        os.environ["PT_PLAYER_UID"] = "1000"
        p = os.path.join(self.serve().path)
        self.assertEqual(query_as(1000, p)["session_key"], KEY, "the player (dArkOS: RetroArch as ark)")
        self.assertEqual(linksock.query(p)["session_key"], KEY, "root")
        r = query_as(1001, p)
        self.assertEqual(r.get("error"), "forbidden")
        self.assertNotIn("session_key", r)
        self.assertTrue(any("refused uid 1001" in m for m in self.logs), self.logs)

    @unittest.skipUnless(ROOT, "needs root (setuid)")
    def test_sudo_uid_is_a_player(self):
        os.environ["SUDO_UID"] = "1000"
        p = self.serve().path
        self.assertEqual(query_as(1000, p)["session_key"], KEY)


class Player(Env):
    def test_order_sudo_then_pt_player_uid(self):
        if not ROOT:
            self.skipTest("player_ids applies to root only")
        self.assertIsNone(nc.player_ids(), "test mode: no scan, nothing set -> root is the player")
        os.environ["PT_PLAYER_UID"] = "1002"
        nc._player_cache[:] = [0.0, None]
        self.assertEqual(nc.player_ids()[0], 1002)
        os.environ["SUDO_UID"], os.environ["SUDO_GID"] = "1000", "1000"
        nc._player_cache[:] = [0.0, None]
        self.assertEqual(nc.player_ids(), (1000, 1000, "SUDO_UID"))
        self.assertEqual(nc._owner(), (1000, 1000))
        os.environ["SUDO_UID"] = "0"
        nc._player_cache[:] = [0.0, None]
        self.assertIsNone(nc.player_ids(), "sudo from root: root is the player")

    def test_not_root_means_ourselves(self):
        with mock.patch.object(nc.os, "geteuid", return_value=1000):
            os.environ["SUDO_UID"] = "1001"
            self.assertIsNone(nc.player_ids())

    @unittest.skipUnless(ROOT, "needs root (runs a fake RetroArch as uid 1000)")
    def test_running_retroarch_of_another_user(self):
        exe = os.path.join(self.d, "retroarch")
        subprocess.run(["cp", "/bin/sleep", exe], check=True)
        os.chmod(exe, 0o755)
        p = subprocess.Popen(["setpriv", "--reuid=1000", "--regid=1000", "--clear-groups", exe, "30"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        os.environ["PT_PLAYER_SCAN"] = "1"
        for _ in range(50):
            nc._player_cache[:] = [0.0, None]
            got = nc.player_ids()
            if got:
                break
            time.sleep(0.05)
        self.assertEqual(got[:1], (1000,))
        self.assertEqual(got[2], "running frontend")
        self.assertIn(1000, nc.player_candidates())

    @unittest.skipUnless(ROOT, "needs root (chown)")
    def test_state_files_chowned_to_the_player(self):
        os.environ["SUDO_UID"], os.environ["SUDO_GID"] = "1000", "1000"
        nc.ensure_state_dir()
        nc.write_session("a1b2c3d4e5f60718", KEY)
        st = nc.Status()
        st.flush(force=True)
        for name, mode in ((".", 0o755), ("status.json", 0o644), ("session.json", 0o600)):
            s = os.stat(os.path.join(self.d, name))
            self.assertEqual((s.st_uid, s.st_mode & 0o777), (1000, mode), name)


class DaemonInfo(Env):
    def daemon(self):
        d = linkd.Daemon({"transport": "usb", "role": "transmit"})
        return d

    def test_reasons(self):
        d = self.daemon()
        d.status.set(state="searching")
        self.assertEqual(d.link_info()["reason"], "not_linked")
        d.status.set(state="connected", local_ip="169.254.3.1", peer_ip="169.254.3.2", usb_via="relay")
        d.session_id, d.key_hex = "a1b2c3d4e5f60718", KEY
        info = d.link_info()
        self.assertNotIn("session_key", info, "only once session.json was written (pairing done)")
        d.session_written = True
        info = d.link_info()
        self.assertEqual((info["reason"], info["session_key"], info["usb_via"]), ("linked", KEY, "relay"))
        d.ever_linked = True
        d.status.set(state="error", message="msg.peer_lost")
        info = d.link_info()
        self.assertEqual(info["reason"], "link_lost")
        self.assertNotIn("session_key", info)
        d.status.set(state="waiting_usb", message="msg.waiting_usb")
        self.assertEqual(d.link_info()["reason"], "link_lost", "after an unplug: was linked")


class Survival(Env):
    @unittest.skipUnless(ROOT, "process groups of a root test run")
    def test_linkd_survives_the_app_process_group(self):
        """The app (UI + ptctl) is killed with its whole process group / session: the daemon stays."""
        req = os.path.join(self.d, "req.json")
        with open(req, "w") as f:
            json.dump({"transport": "test-loopback", "action": "start", "local": "127.0.0.1",
                       "peer": "127.0.0.2"}, f)
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, PT_NO_PAIR="1", PT_PROBE_INTERVAL="0.2", PT_CONFIRM_TIMEOUT="30",
                   PT_PROTECTION_FAKE="/nonexistent")
        app = subprocess.Popen(["bash", "-c", "%s %s --request %s --daemonize; sleep 60" % (
            sys.executable, os.path.join(here, "linkd.py"), req)], env=env, start_new_session=True)
        pidf = os.path.join(self.d, "linkd.pid")
        for _ in range(100):
            if os.path.exists(pidf) and open(pidf).read().strip():
                break
            time.sleep(0.05)
        pid = int(open(pidf).read())
        self.addCleanup(lambda: os.kill(pid, signal.SIGKILL) if os.path.exists("/proc/%d" % pid) else None)
        os.killpg(app.pid, signal.SIGHUP)
        os.killpg(app.pid, signal.SIGKILL)
        app.wait()
        time.sleep(0.5)
        self.assertTrue(os.path.exists("/proc/%d" % pid), "linkd must outlive the app")
        self.assertNotEqual(os.getsid(pid), app.pid, "own session (setsid)")
        r = linksock.query(os.path.join(self.d, "link.sock"))
        self.assertEqual(r["service"], "linkd")
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not os.path.exists("/proc/%d" % pid) or open("/proc/%d/stat" % pid).read().split()[2] == "Z":
                break
            time.sleep(0.05)
        self.assertFalse(os.path.exists(os.path.join(self.d, "link.sock")), "socket removed on exit")


class Diagnostics(Env):
    def test_core_logs_and_owners_without_secrets(self):
        with open(os.path.join(self.d, "core-gpsp.log"), "w") as f:
            f.write("t [pid 1 euid 1000] link source: linked via link.sock [ok]\nleak %s\n" % KEY)
        with open(os.path.join(self.d, "session.json"), "w") as f:
            f.write(json.dumps({"session_key": KEY}))
        os.chmod(os.path.join(self.d, "session.json"), 0o600)
        text = "\n".join(sysreport.sec_link_ipc())
        self.assertIn("link source: linked via link.sock", text)
        self.assertIn("session.json: file uid", text)
        self.assertIn("mode 0600", text)
        self.assertNotIn(KEY, text)
        self.assertIn("<hex>", text)


if __name__ == "__main__":
    unittest.main()
