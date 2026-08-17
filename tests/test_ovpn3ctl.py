import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ovpn3ctl


class ScanDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, body):
        p = Path(self.dir) / name
        p.write_text(body)
        return p

    def test_lists_only_ovpn_files_sorted_by_name(self):
        self.write("beta.ovpn", "client\n")
        self.write("alpha.ovpn", "client\n")
        self.write("notes.txt", "ignore me\n")

        names = [e.name for e in ovpn3ctl.scan_dir(self.dir)]

        self.assertEqual(["alpha", "beta"], names)

    def test_entry_carries_filename_path_and_short_sha(self):
        p = self.write("alpha.ovpn", "client\n")

        entry = ovpn3ctl.scan_dir(self.dir)[0]

        self.assertEqual("alpha.ovpn", entry.file)
        self.assertEqual(str(p), entry.path)
        self.assertEqual(16, len(entry.sha))

    def test_sha_changes_when_contents_change(self):
        self.write("alpha.ovpn", "client\n")
        before = ovpn3ctl.scan_dir(self.dir)[0].sha
        self.write("alpha.ovpn", "client\nverb 3\n")

        after = ovpn3ctl.scan_dir(self.dir)[0].sha

        self.assertNotEqual(before, after)

    def test_missing_directory_scans_as_empty(self):
        self.assertEqual([], ovpn3ctl.scan_dir(os.path.join(self.dir, "nope")))

    def test_unreadable_file_is_kept_with_an_error(self):
        if os.geteuid() == 0:
            self.skipTest("root can read anything")
        p = self.write("alpha.ovpn", "client\n")
        os.chmod(p, 0o000)
        self.addCleanup(os.chmod, p, 0o600)

        entry = ovpn3ctl.scan_dir(self.dir)[0]

        self.assertEqual("alpha", entry.name)
        self.assertEqual("", entry.sha)
        self.assertNotEqual("", entry.error)


class FingerprintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def test_stable_across_calls(self):
        (Path(self.dir) / "a.ovpn").write_text("client\n")

        self.assertEqual(ovpn3ctl.fingerprint(self.dir),
                         ovpn3ctl.fingerprint(self.dir))

    def test_changes_when_a_file_is_added(self):
        (Path(self.dir) / "a.ovpn").write_text("client\n")
        before = ovpn3ctl.fingerprint(self.dir)
        (Path(self.dir) / "b.ovpn").write_text("client\n")

        self.assertNotEqual(before, ovpn3ctl.fingerprint(self.dir))

    def test_missing_directory_fingerprints_as_empty_string(self):
        self.assertEqual("", ovpn3ctl.fingerprint(os.path.join(self.dir, "nope")))


class ExpandTest(unittest.TestCase):
    def test_expands_leading_tilde(self):
        self.assertEqual(os.path.expanduser("~/x"), ovpn3ctl.expand("~/x"))


class FakeOvpn3:
    """In-memory stand-in for the openvpn3 D-Bus services."""

    def __init__(self, configs=None, foreign=None, sessions=None):
        # configs: {name: sha} for configs tagged aac.openvpn
        self.configs = dict(configs or {})
        # foreign: config names that exist but were NOT imported by us
        self.foreign = set(foreign or [])
        # sessions: {config_name: session_id}
        self.sessions = dict(sessions or {})
        self.calls = []
        self.import_error = None
        self.remove_error = None

    def list_configs(self):
        return [ovpn3ctl.ConfigRef(name=n, sha=s) for n, s in sorted(self.configs.items())]

    def list_all_config_names(self):
        return sorted(list(self.configs) + list(self.foreign))

    def import_config(self, name, path, sha):
        self.calls.append(("import", name, sha))
        if self.import_error:
            raise ovpn3ctl.Ovpn3Error(self.import_error)
        self.configs[name] = sha

    def remove_config(self, name):
        self.calls.append(("remove", name))
        if self.remove_error:
            raise ovpn3ctl.Ovpn3Error(self.remove_error)
        self.configs.pop(name, None)

    def list_sessions(self, names):
        return [ovpn3ctl.SessionRef(id=self.sessions[n], config_name=n)
                for n in names if n in self.sessions]

    def disconnect_session(self, session_id):
        self.calls.append(("disconnect", session_id))
        for name, sid in list(self.sessions.items()):
            if sid == session_id:
                del self.sessions[name]


def entry(name, sha):
    return ovpn3ctl.ScanEntry(name=name, file=name + ".ovpn",
                              path="/tmp/" + name + ".ovpn", sha=sha)


class SyncTest(unittest.TestCase):
    def test_imports_a_new_file(self):
        o3 = FakeOvpn3()

        result = ovpn3ctl.sync(o3, [entry("alpha", "aaa")])

        self.assertEqual(["alpha"], result["imported"])
        self.assertEqual({"alpha": "aaa"}, o3.configs)

    def test_leaves_an_unchanged_config_alone(self):
        o3 = FakeOvpn3(configs={"alpha": "aaa"})

        result = ovpn3ctl.sync(o3, [entry("alpha", "aaa")])

        self.assertEqual({"imported": [], "updated": [], "removed": [], "failed": []}, result)
        self.assertEqual([], o3.calls)

    def test_reimports_a_changed_file(self):
        o3 = FakeOvpn3(configs={"alpha": "aaa"})

        result = ovpn3ctl.sync(o3, [entry("alpha", "bbb")])

        self.assertEqual(["alpha"], result["updated"])
        self.assertEqual({"alpha": "bbb"}, o3.configs)
        self.assertEqual([("remove", "alpha"), ("import", "alpha", "bbb")], o3.calls)

    def test_disconnects_before_replacing_a_changed_active_config(self):
        o3 = FakeOvpn3(configs={"alpha": "aaa"}, sessions={"alpha": "/s/1"})

        ovpn3ctl.sync(o3, [entry("alpha", "bbb")])

        self.assertEqual(("disconnect", "/s/1"), o3.calls[0])

    def test_removes_a_config_whose_file_is_gone(self):
        o3 = FakeOvpn3(configs={"alpha": "aaa"})

        result = ovpn3ctl.sync(o3, [])

        self.assertEqual(["alpha"], result["removed"])
        self.assertEqual({}, o3.configs)

    def test_disconnects_before_removing_an_active_config(self):
        o3 = FakeOvpn3(configs={"alpha": "aaa"}, sessions={"alpha": "/s/1"})

        ovpn3ctl.sync(o3, [])

        self.assertEqual([("disconnect", "/s/1"), ("remove", "alpha")], o3.calls)

    def test_never_touches_a_config_it_did_not_import(self):
        o3 = FakeOvpn3(foreign={"work"})

        result = ovpn3ctl.sync(o3, [])

        self.assertEqual([], result["removed"])
        self.assertEqual([], o3.calls)
        self.assertEqual({"work"}, o3.foreign)

    def test_refuses_to_clobber_a_foreign_config_of_the_same_name(self):
        o3 = FakeOvpn3(foreign={"alpha"})

        result = ovpn3ctl.sync(o3, [entry("alpha", "aaa")])

        self.assertEqual([], result["imported"])
        self.assertEqual(1, len(result["failed"]))
        self.assertEqual("alpha.ovpn", result["failed"][0]["file"])
        self.assertIn("already exists", result["failed"][0]["error"])
        self.assertEqual([], o3.calls)

    def test_one_bad_file_does_not_block_the_others(self):
        o3 = FakeOvpn3(foreign={"alpha"})

        result = ovpn3ctl.sync(o3, [entry("alpha", "aaa"), entry("beta", "bbb")])

        self.assertEqual(["beta"], result["imported"])
        self.assertEqual(1, len(result["failed"]))

    def test_unreadable_file_is_reported_and_its_config_left_alone(self):
        o3 = FakeOvpn3(configs={"alpha": "aaa"}, sessions={"alpha": "/s/1"})
        broken = ovpn3ctl.ScanEntry(name="alpha", file="alpha.ovpn",
                                    path="/tmp/alpha.ovpn", sha="",
                                    error="could not read alpha.ovpn: Permission denied")

        result = ovpn3ctl.sync(o3, [broken])

        self.assertEqual([], result["removed"])
        self.assertEqual([], result["updated"])
        self.assertEqual([], o3.calls)
        self.assertEqual({"alpha": "aaa"}, o3.configs)
        self.assertIn("Permission denied", result["failed"][0]["error"])

    def test_import_failure_is_reported_not_raised(self):
        o3 = FakeOvpn3()
        o3.import_error = "config-import: parse error on line 4"

        result = ovpn3ctl.sync(o3, [entry("alpha", "aaa")])

        self.assertEqual([], result["imported"])
        self.assertIn("parse error", result["failed"][0]["error"])


AUTH_URL = "https://vpn.example.com/connect?a=webauth&s=token"


def make_status(state="connected", message="Client connected",
                needs_credentials=False, auth_url="", bytes_in=0, bytes_out=0,
                since=0):
    return ovpn3ctl.SessionStatus(state=state, message=message,
                                  needs_credentials=needs_credentials,
                                  auth_url=auth_url,
                                  bytes_in=bytes_in, bytes_out=bytes_out,
                                  since=since)


class StatusFake(FakeOvpn3):
    def __init__(self, statuses=None, **kwargs):
        super().__init__(**kwargs)
        self.statuses = statuses or {}

    def session_status(self, session_id):
        return self.statuses.get(session_id, make_status())


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        (Path(self.dir) / "alpha.ovpn").write_text("client\n")
        (Path(self.dir) / "beta.ovpn").write_text("client\nverb 3\n")

    def test_lists_every_file_in_the_folder(self):
        o3 = StatusFake()

        payload = ovpn3ctl.status(o3, self.dir)

        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dirExists"])
        self.assertEqual(["alpha", "beta"], [c["name"] for c in payload["configs"]])
        self.assertNotEqual("", payload["fingerprint"])

    def test_a_file_with_no_session_is_disconnected(self):
        payload = ovpn3ctl.status(StatusFake(), self.dir)

        self.assertEqual("disconnected", payload["configs"][0]["state"])
        self.assertIsNone(payload["active"])

    def test_reports_the_connected_config_as_active(self):
        o3 = StatusFake(configs={"beta": "x"}, sessions={"beta": "/s/1"},
                        statuses={"/s/1": make_status(bytes_in=10, bytes_out=20, since=99)})

        payload = ovpn3ctl.status(o3, self.dir)

        self.assertEqual("beta", payload["active"])
        beta = [c for c in payload["configs"] if c["name"] == "beta"][0]
        self.assertEqual("connected", beta["state"])
        self.assertEqual(10, beta["bytesIn"])
        self.assertEqual(20, beta["bytesOut"])
        self.assertEqual(99, beta["since"])

    def test_a_connecting_config_is_active_when_nothing_is_connected(self):
        o3 = StatusFake(configs={"alpha": "x"}, sessions={"alpha": "/s/1"},
                        statuses={"/s/1": make_status(state="connecting")})

        self.assertEqual("alpha", ovpn3ctl.status(o3, self.dir)["active"])

    def test_a_connected_config_outranks_a_connecting_one(self):
        o3 = StatusFake(configs={"alpha": "x", "beta": "y"},
                        sessions={"alpha": "/s/1", "beta": "/s/2"},
                        statuses={"/s/1": make_status(state="connecting"),
                                  "/s/2": make_status(state="connected")})

        self.assertEqual("beta", ovpn3ctl.status(o3, self.dir)["active"])

    def test_surfaces_a_credential_request(self):
        o3 = StatusFake(configs={"alpha": "x"}, sessions={"alpha": "/s/1"},
                        statuses={"/s/1": make_status(state="auth-required",
                                                      needs_credentials=True)})

        alpha = ovpn3ctl.status(o3, self.dir)["configs"][0]

        self.assertEqual("auth-required", alpha["state"])
        self.assertTrue(alpha["needsCredentials"])

    def test_a_browser_sign_in_is_flagged_without_blocking_the_row(self):
        # The panel refuses to act on a row it considers blocked, so a
        # web-auth handshake reported as needsCredentials would leave the
        # profile permanently unclickable — the exact failure this supports.
        o3 = StatusFake(configs={"alpha": "x"}, sessions={"alpha": "/s/1"},
                        statuses={"/s/1": make_status(state="connecting",
                                                      auth_url=AUTH_URL)})

        alpha = ovpn3ctl.status(o3, self.dir)["configs"][0]

        self.assertEqual("connecting", alpha["state"])
        self.assertTrue(alpha["webAuth"])
        self.assertFalse(alpha["needsCredentials"])

    def test_a_session_with_no_sign_in_pending_is_not_flagged(self):
        o3 = StatusFake(configs={"alpha": "x"}, sessions={"alpha": "/s/1"})

        self.assertFalse(ovpn3ctl.status(o3, self.dir)["configs"][0]["webAuth"])

    def test_a_transient_query_error_is_reported_as_error_not_off(self):
        # The adapter's "query-error" is internal to connect()'s retry loop
        # (a status-query glitch, not a confirmed state) and must never
        # reach the payload: the row-state contract is exactly
        # disconnected|connecting|connected|auth-required|error, and an
        # unrecognized state renders as "Off" in the widget -- which would
        # misreport a possibly-still-connected VPN as off.
        o3 = StatusFake(configs={"alpha": "x"}, sessions={"alpha": "/s/1"},
                        statuses={"/s/1": make_status(state="query-error")})

        payload = ovpn3ctl.status(o3, self.dir)

        alpha = payload["configs"][0]
        self.assertEqual("error", alpha["state"])
        self.assertIsNone(payload["active"])

    def test_a_scan_error_travels_to_the_row(self):
        if os.geteuid() == 0:
            self.skipTest("root can read anything")
        p = Path(self.dir) / "alpha.ovpn"
        os.chmod(p, 0o000)
        self.addCleanup(os.chmod, p, 0o600)

        alpha = ovpn3ctl.status(StatusFake(), self.dir)["configs"][0]

        self.assertNotEqual("", alpha["error"])

    def test_missing_folder_is_reported_not_fatal(self):
        payload = ovpn3ctl.status(StatusFake(), os.path.join(self.dir, "nope"))

        self.assertTrue(payload["ok"])
        self.assertFalse(payload["dirExists"])
        self.assertEqual([], payload["configs"])


class ConnectFake(StatusFake):
    """Adds session lifecycle. `script` is a list of states served in order."""

    def __init__(self, script=None, **kwargs):
        super().__init__(**kwargs)
        self.script = list(script or ["connected"])
        self.started = []

    def start_session(self, name):
        self.started.append(name)
        sid = "/s/new"
        self.sessions[name] = sid
        return ovpn3ctl.SessionRef(id=sid, config_name=name)

    def session_status(self, session_id):
        state = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if state == "auth-required":
            return make_status(state=state, needs_credentials=True,
                               message="user credentials required")
        if state == "web-auth":
            return make_status(state="connecting", auth_url=AUTH_URL,
                               message=AUTH_URL)
        if state == "error":
            return make_status(state=state, message="connection failed")
        return make_status(state=state)


class FrozenClock:
    def __init__(self):
        self.t = 0.0

    def sleep(self, seconds):
        self.t += seconds

    def now(self):
        return self.t


class ConnectTest(unittest.TestCase):
    def test_starts_a_session_and_reports_connected(self):
        o3 = ConnectFake(configs={"alpha": "x"}, script=["connecting", "connected"])
        c = FrozenClock()

        result = ovpn3ctl.connect(o3, "alpha", sleep=c.sleep, clock=c.now)

        self.assertTrue(result["ok"])
        self.assertEqual("connected", result["state"])
        self.assertEqual(["alpha"], o3.started)

    def test_disconnects_another_session_first(self):
        o3 = ConnectFake(configs={"alpha": "x", "beta": "y"},
                         sessions={"beta": "/s/beta"}, script=["connected"])
        c = FrozenClock()

        ovpn3ctl.connect(o3, "alpha", sleep=c.sleep, clock=c.now)

        self.assertEqual(("disconnect", "/s/beta"), o3.calls[0])

    def test_refuses_an_unknown_config(self):
        o3 = ConnectFake(configs={"alpha": "x"})

        result = ovpn3ctl.connect(o3, "ghost")

        self.assertFalse(result["ok"])
        self.assertIn("ghost", result["error"])
        self.assertEqual([], o3.started)

    def test_credential_request_aborts_and_leaves_no_session(self):
        o3 = ConnectFake(configs={"alpha": "x"}, script=["auth-required"])
        c = FrozenClock()

        result = ovpn3ctl.connect(o3, "alpha", sleep=c.sleep, clock=c.now)

        self.assertFalse(result["ok"])
        self.assertEqual("auth-required", result["state"])
        self.assertTrue(result["needsCredentials"])
        self.assertIn(("disconnect", "/s/new"), o3.calls)
        self.assertEqual({}, o3.sessions)

    def test_browser_sign_in_opens_the_url_and_leaves_the_session_up(self):
        o3 = ConnectFake(configs={"alpha": "x"}, script=["web-auth"])
        c = FrozenClock()
        opened = []

        result = ovpn3ctl.connect(o3, "alpha", sleep=c.sleep, clock=c.now,
                                  open_url=lambda url: opened.append(url) or True)

        self.assertEqual([AUTH_URL], opened)
        self.assertTrue(result["ok"])
        self.assertEqual("connecting", result["state"])
        self.assertTrue(result["webAuth"])
        # Tearing it down here would cancel the very handshake the browser
        # was just sent to finish.
        self.assertEqual({"alpha": "/s/new"}, o3.sessions)

    def test_browser_sign_in_returns_before_the_deadline_can_expire(self):
        # The sign-in happens at human speed; waiting for it would outlive
        # both the helper's deadline and the panel's watchdog.
        o3 = ConnectFake(configs={"alpha": "x"}, script=["web-auth"])
        c = FrozenClock()

        ovpn3ctl.connect(o3, "alpha", timeout=25.0, sleep=c.sleep, clock=c.now,
                         open_url=lambda url: True)

        self.assertLess(c.t, 25.0)

    def test_browser_sign_in_hands_over_the_url_when_nothing_opens(self):
        o3 = ConnectFake(configs={"alpha": "x"}, script=["web-auth"])
        c = FrozenClock()

        result = ovpn3ctl.connect(o3, "alpha", sleep=c.sleep, clock=c.now,
                                  open_url=lambda url: False)

        self.assertFalse(result["ok"])
        self.assertIn(AUTH_URL, result["error"])
        self.assertEqual({"alpha": "/s/new"}, o3.sessions)

    def test_failure_tears_the_session_down(self):
        o3 = ConnectFake(configs={"alpha": "x"}, script=["error"])
        c = FrozenClock()

        result = ovpn3ctl.connect(o3, "alpha", sleep=c.sleep, clock=c.now)

        self.assertFalse(result["ok"])
        self.assertEqual("error", result["state"])
        self.assertIn("connection failed", result["error"])
        self.assertEqual({}, o3.sessions)

    def test_gives_up_after_the_timeout_and_cleans_up(self):
        o3 = ConnectFake(configs={"alpha": "x"}, script=["connecting"])
        c = FrozenClock()

        result = ovpn3ctl.connect(o3, "alpha", timeout=5.0, sleep=c.sleep, clock=c.now)

        self.assertFalse(result["ok"])
        self.assertIn("timed out", result["error"])
        self.assertEqual({}, o3.sessions)


class DisconnectTest(unittest.TestCase):
    def test_disconnects_every_session_we_own(self):
        o3 = ConnectFake(configs={"alpha": "x", "beta": "y"},
                         sessions={"alpha": "/s/1", "beta": "/s/2"})

        result = ovpn3ctl.disconnect(o3, ["alpha", "beta"])

        self.assertTrue(result["ok"])
        self.assertEqual(["alpha", "beta"], sorted(result["disconnected"]))
        self.assertEqual({}, o3.sessions)

    def test_disconnects_only_the_named_one(self):
        o3 = ConnectFake(configs={"alpha": "x", "beta": "y"},
                         sessions={"alpha": "/s/1", "beta": "/s/2"})

        result = ovpn3ctl.disconnect(o3, ["alpha", "beta"], name="alpha")

        self.assertEqual(["alpha"], result["disconnected"])
        self.assertEqual({"beta": "/s/2"}, o3.sessions)

    def test_disconnecting_nothing_is_success(self):
        result = ovpn3ctl.disconnect(ConnectFake(), [])

        self.assertTrue(result["ok"])
        self.assertEqual([], result["disconnected"])


class AuthRequiredMemoryTest(unittest.TestCase):
    """A profile that asked for credentials must stay flagged.

    connect() tears the session down the moment it sees a credential
    request, so nothing is left for the next status poll to read. Without a
    memory, the flag lives for exactly one reply and the switch re-enables
    itself under a second later — the user can flip it forever and it fails
    the same way every time.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.dir) / "alpha.ovpn"
        self.path.write_text("client\nauth-user-pass\n")
        self.sha = ovpn3ctl.scan_dir(self.dir)[0].sha

    def test_a_remembered_profile_is_flagged_with_no_session(self):
        o3 = StatusFake(configs={"alpha": "x"})

        alpha = ovpn3ctl.status(o3, self.dir,
                                auth_flags={"alpha": self.sha})["configs"][0]

        self.assertTrue(alpha["needsCredentials"])

    def test_the_flag_is_dropped_once_the_file_changes(self):
        # The sha is the invalidation: edit the profile to remove
        # auth-user-pass and the stale flag must not outlive it.
        self.path.write_text("client\n")
        o3 = StatusFake(configs={"alpha": "x"})

        alpha = ovpn3ctl.status(o3, self.dir,
                                auth_flags={"alpha": self.sha})["configs"][0]

        self.assertFalse(alpha["needsCredentials"])

    def test_no_memory_leaves_every_row_unflagged(self):
        o3 = StatusFake(configs={"alpha": "x"})

        alpha = ovpn3ctl.status(o3, self.dir)["configs"][0]

        self.assertFalse(alpha["needsCredentials"])

    def test_a_live_session_still_wins(self):
        # A real session's own answer must not be overridden by the memory.
        o3 = StatusFake(configs={"alpha": "x"}, sessions={"alpha": "/s/1"},
                        statuses={"/s/1": make_status(state="connected")})

        alpha = ovpn3ctl.status(o3, self.dir,
                                auth_flags={"alpha": "some-other-sha"})["configs"][0]

        self.assertEqual("connected", alpha["state"])
        self.assertFalse(alpha["needsCredentials"])


class LockScopeTest(unittest.TestCase):
    """status only reads, so it must not queue behind a mutator's lock.

    The lock is exclusive and blocking. A connect may hold it for its full
    25s deadline, and an import for 30s, while the QML watchdog kills an
    outstanding status poll at 15s and reports "helper stopped responding".
    A read-only command waiting on a writer's lock is what manufactures that
    false error.
    """

    def setUp(self):
        self.entered = []
        real_lock = ovpn3ctl._Lock
        recorder = self

        class RecordingLock:
            def __enter__(self):
                recorder.entered.append(True)
                return self

            def __exit__(self, *exc):
                return False

        ovpn3ctl._Lock = RecordingLock
        self.addCleanup(lambda: setattr(ovpn3ctl, "_Lock", real_lock))

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        class Unavailable:
            def __getattr__(self, name):
                raise ovpn3ctl.Ovpn3Error("no d-bus in tests")

        real_dbus = ovpn3ctl.Ovpn3Dbus
        ovpn3ctl.Ovpn3Dbus = lambda: Unavailable()
        self.addCleanup(lambda: setattr(ovpn3ctl, "Ovpn3Dbus", real_dbus))

    def run_cli(self, *argv):
        buf = io.StringIO()
        stdout, sys.stdout = sys.stdout, buf
        try:
            ovpn3ctl.main(list(argv) + ["--dir", self.tmp.name])
        finally:
            sys.stdout = stdout
        return buf.getvalue()

    def test_status_takes_no_lock(self):
        self.run_cli("status")

        self.assertEqual([], self.entered,
                         "status is read-only but queued behind the "
                         "exclusive lock a slow connect holds")

    def test_mutating_commands_still_take_the_lock(self):
        for command in ("sync", "disconnect"):
            self.entered = []
            self.run_cli(command)
            self.assertEqual([True], self.entered,
                             "%s mutates state and must stay serialised"
                             % command)


class RememberAuthTest(unittest.TestCase):
    """What a connect's verdict does to the remembered flag."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        (Path(self.dir) / "alpha.ovpn").write_text("client\n")
        self.sha = ovpn3ctl.scan_dir(self.dir)[0].sha
        self.store = str(Path(self.dir) / "auth.json")
        real = ovpn3ctl.AUTH_FLAGS_PATH
        ovpn3ctl.AUTH_FLAGS_PATH = self.store
        self.addCleanup(lambda: setattr(ovpn3ctl, "AUTH_FLAGS_PATH", real))

    def test_a_credential_request_is_recorded_against_the_sha(self):
        ovpn3ctl.remember_auth("alpha", self.dir, {"ok": False,
                                                   "needsCredentials": True})

        self.assertEqual({"alpha": self.sha}, ovpn3ctl.load_auth_flags())

    def test_a_successful_connect_retires_the_flag(self):
        ovpn3ctl.save_auth_flags({"alpha": self.sha})

        ovpn3ctl.remember_auth("alpha", self.dir, {"ok": True,
                                                   "state": "connected"})

        self.assertEqual({}, ovpn3ctl.load_auth_flags())

    def test_a_browser_sign_in_retires_a_flag_left_by_an_older_build(self):
        # A version that read every auth request as "credentials" flagged
        # web-auth profiles too, and the panel refuses to act on a flagged
        # row — so the flag has to clear itself, or the profile stays
        # unclickable forever and the fix never gets a chance to run.
        ovpn3ctl.save_auth_flags({"alpha": self.sha})

        ovpn3ctl.remember_auth("alpha", self.dir, {"ok": True,
                                                   "state": "connecting",
                                                   "webAuth": True})

        self.assertEqual({}, ovpn3ctl.load_auth_flags())

    def test_an_unrelated_failure_leaves_the_flag_alone(self):
        # "the server was unreachable" is no evidence about credentials.
        ovpn3ctl.save_auth_flags({"alpha": self.sha})

        ovpn3ctl.remember_auth("alpha", self.dir, {"ok": False,
                                                   "state": "error",
                                                   "error": "connection failed"})

        self.assertEqual({"alpha": self.sha}, ovpn3ctl.load_auth_flags())

    def test_a_corrupt_store_reads_as_empty_rather_than_raising(self):
        Path(self.store).write_text("{not json")

        self.assertEqual({}, ovpn3ctl.load_auth_flags())

    def test_a_store_holding_the_wrong_shape_reads_as_empty(self):
        Path(self.store).write_text("[1, 2, 3]")

        self.assertEqual({}, ovpn3ctl.load_auth_flags())

    def test_an_unwritable_store_does_not_raise(self):
        ovpn3ctl.AUTH_FLAGS_PATH = str(Path(self.dir) / "nope" / "x" / "f.json")
        Path(self.dir, "nope").write_text("i am a file, not a directory")

        ovpn3ctl.save_auth_flags({"alpha": self.sha})  # must not raise

    def test_a_deleted_profile_is_pruned(self):
        ovpn3ctl.save_auth_flags({"alpha": self.sha, "gone": "deadbeef"})

        ovpn3ctl.prune_auth_flags(["alpha"])

        self.assertEqual({"alpha": self.sha}, ovpn3ctl.load_auth_flags())

    def test_pruning_nothing_leaves_the_store_alone(self):
        ovpn3ctl.save_auth_flags({"alpha": self.sha})

        ovpn3ctl.prune_auth_flags(["alpha"])

        self.assertEqual({"alpha": self.sha}, ovpn3ctl.load_auth_flags())


if __name__ == "__main__":
    unittest.main()
