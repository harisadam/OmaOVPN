#!/usr/bin/env python3
"""Backend for the aac.openvpn Omarchy widget.

Every subcommand prints exactly one JSON object on stdout and exits.
Failures print {"ok": false, "error": "..."} and exit non-zero, so the QML
side never has to parse a traceback.
"""

import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

OWNER_TAG = "aac.openvpn"
SHA_TAG_PREFIX = "aac.sha="


class Ovpn3Error(Exception):
    """Anything openvpn3 refused to do, phrased for a human."""


@dataclass
class ScanEntry:
    name: str
    file: str
    path: str
    sha: str
    error: str = ""


def expand(dirpath):
    return os.path.expanduser(str(dirpath or ""))


def _ovpn_files(dirpath):
    # Non-recursive and case-sensitive on purpose: two files then cannot
    # produce the same config name, so that collision needs no handling.
    try:
        return sorted(p for p in Path(expand(dirpath)).glob("*.ovpn") if p.is_file())
    except OSError:
        return []


def scan_dir(dirpath):
    entries = []
    for p in _ovpn_files(dirpath):
        # A file we cannot read is still listed, with an empty sha and an
        # error. sync() then reports it and leaves any existing config alone,
        # rather than reading "unreadable" as "deleted" and tearing the
        # tunnel down.
        try:
            sha = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
            error = ""
        except OSError as exc:
            sha = ""
            error = "could not read %s: %s" % (p.name, exc.strerror or exc)
        entries.append(ScanEntry(name=p.stem, file=p.name, path=str(p),
                                 sha=sha, error=error))
    return entries


def fingerprint(dirpath):
    files = _ovpn_files(dirpath)
    if not files:
        return ""
    h = hashlib.sha256()
    for p in files:
        try:
            st = p.stat()
        except OSError:
            continue
        h.update(("%s:%d:%d\n" % (p.name, st.st_size, int(st.st_mtime))).encode())
    return h.hexdigest()[:16]


def emit(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()
    return 0 if payload.get("ok") else 1


@dataclass
class ConfigRef:
    name: str
    sha: str


@dataclass
class SessionRef:
    id: str
    config_name: str


def sync(o3, entries):
    """Make openvpn3 match the folder, touching only configs we own."""
    result = {"imported": [], "updated": [], "removed": [], "failed": []}
    ours = {c.name: c for c in o3.list_configs()}
    foreign = set(o3.list_all_config_names()) - set(ours)
    wanted = {e.name: e for e in entries}
    sessions = {s.config_name: s for s in o3.list_sessions(list(ours))}

    def drop(name):
        session = sessions.get(name)
        if session is not None:
            o3.disconnect_session(session.id)
        o3.remove_config(name)

    for name, e in wanted.items():
        existing = ours.get(name)
        try:
            if e.error:
                # Still counted as wanted above, so the loop below will not
                # remove whatever config it already has.
                raise Ovpn3Error(e.error)
            if existing is None:
                if name in foreign:
                    raise Ovpn3Error(
                        "a config named '%s' already exists and was not imported "
                        "by this plugin" % name)
                o3.import_config(name, e.path, e.sha)
                result["imported"].append(name)
            elif existing.sha != e.sha:
                drop(name)
                o3.import_config(name, e.path, e.sha)
                result["updated"].append(name)
        except Ovpn3Error as exc:
            result["failed"].append({"file": e.file, "error": str(exc)})

    for name in ours:
        if name in wanted:
            continue
        try:
            drop(name)
            result["removed"].append(name)
        except Ovpn3Error as exc:
            result["failed"].append({"file": name + ".ovpn", "error": str(exc)})

    return result


@dataclass
class SessionStatus:
    state: str
    message: str = ""
    needs_credentials: bool = False
    # Set only for the web-authentication handshake (openvpn3's
    # SESS_AUTH_URL): the server wants the sign-in completed in a browser
    # rather than at a prompt, and hands us the URL to open. This is a
    # different thing from needs_credentials — nothing is being asked *of
    # the widget*, so it is answerable rather than a dead end.
    auth_url: str = ""
    bytes_in: int = 0
    bytes_out: int = 0
    since: int = 0


def status(o3, dirpath, auth_flags=None):
    """Current state of every profile in the folder.

    `auth_flags` is the {name: sha} memory of profiles that asked for
    credentials on a previous connect. It is consulted only when a profile
    has no live session to speak for it: connect() tears the session down
    the instant it sees a credential request, so without this the flag would
    survive exactly one reply and the switch would re-enable itself under a
    second later. Keying it by sha makes it self-invalidating — edit the
    .ovpn and the remembered verdict no longer applies to it.
    """
    entries = scan_dir(dirpath)
    flags = auth_flags or {}
    ours = {c.name: c for c in o3.list_configs()}
    sessions = {s.config_name: s for s in o3.list_sessions(list(ours))}

    configs = []
    connected = None
    connecting = None
    for e in entries:
        session = sessions.get(e.name)
        st = o3.session_status(session.id) if session is not None else None
        state = st.state if st is not None else "disconnected"
        if state == "query-error":
            # "query-error" is an adapter-internal signal for connect()'s
            # retry loop only — a transient status-query glitch, not a
            # confirmed state. The row-state contract is exactly
            # disconnected|connecting|connected|auth-required|error, and an
            # unrecognized state renders as "Off" in the widget, which would
            # misreport a possibly-still-connected VPN as off. Fold it into
            # "error" so a glitched poll shows as a (correct) anomaly rather
            # than a confidently wrong "disconnected"/"Off".
            state = "error"
        if state == "connected" and connected is None:
            connected = e.name
        elif state == "connecting" and connecting is None:
            connecting = e.name
        configs.append({
            "name": e.name,
            "file": e.file,
            "state": state,
            "error": e.error,
            "imported": e.name in ours,
            # A live session answers for itself; the remembered verdict only
            # speaks for a profile that has none. The empty-sha guard keeps an
            # unreadable file (sha "") from matching a stored empty string.
            "needsCredentials": (bool(st.needs_credentials) if st
                                 else bool(e.sha) and flags.get(e.name) == e.sha),
            # A browser sign-in is in flight. The row stays in the
            # "connecting" state — it is one — but the label wants to say
            # what it is actually waiting for.
            "webAuth": bool(st.auth_url) if st else False,
            "statusText": st.message if st else "",
            "bytesIn": st.bytes_in if st else 0,
            "bytesOut": st.bytes_out if st else 0,
            "since": st.since if st else 0,
        })

    return {
        "ok": True,
        "dirExists": os.path.isdir(expand(dirpath)),
        "fingerprint": fingerprint(dirpath),
        "active": connected or connecting,
        "configs": configs,
    }


def open_in_browser(url):
    """Hand a web-authentication URL to the desktop's browser.

    Fire and forget: xdg-open hands off to a browser that can take seconds to
    appear, and the helper must not sit behind it. Only the launch is
    reported — False means nothing was started at all, so the caller can put
    the URL in front of the user itself.
    """
    import subprocess
    try:
        subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def connect(o3, name, timeout=25.0, sleep=time.sleep, clock=time.monotonic,
            open_url=open_in_browser):
    names = [c.name for c in o3.list_configs()]
    if name not in names:
        return {"ok": False, "state": "error",
                "error": "no config named '%s' — is the .ovpn file in the folder?" % name}

    # One at a time: everything else we own goes down first.
    for session in o3.list_sessions(names):
        if session.config_name != name:
            o3.disconnect_session(session.id)

    existing = [s for s in o3.list_sessions([name]) if s.config_name == name]
    session = existing[0] if existing else o3.start_session(name)

    deadline = clock() + timeout
    while True:
        st = o3.session_status(session.id)
        if st.auth_url:
            # The tunnel is mid-handshake and waiting on a browser sign-in
            # that only the person at the keyboard can finish. Open it and
            # get out of the way: the session stays up, and the poll that
            # runs every few seconds reports it connected once the sign-in
            # lands. Blocking here instead would tie the connect to how fast
            # someone types their password, and both watchdogs — the
            # helper's own deadline and the panel's 45s one — would fire
            # long before an SSO round trip with a second factor is done.
            if open_url(st.auth_url):
                return {"ok": True, "state": "connecting", "webAuth": True,
                        "authUrl": st.auth_url}
            return {"ok": False, "state": "connecting", "webAuth": True,
                    "authUrl": st.auth_url,
                    "error": "'%s' needs a browser sign-in and no browser "
                             "could be opened — visit %s" % (name, st.auth_url)}
        if st.needs_credentials or st.state == "auth-required":
            o3.disconnect_session(session.id)
            return {"ok": False, "state": "auth-required", "needsCredentials": True,
                    "error": "'%s' asks for credentials, which this widget does "
                             "not provide" % name}
        if st.state == "connected":
            return {"ok": True, "state": "connected"}
        if st.state == "error":
            o3.disconnect_session(session.id)
            return {"ok": False, "state": "error",
                    "error": st.message or "connection failed"}
        # st.state == "query-error" (the status query itself glitched, as
        # opposed to the backend reporting a real failure) falls through
        # here along with "connecting" and is simply retried on the next
        # iteration, bounded by the existing deadline below — a transient
        # D-Bus hiccup right after start_session() must not tear down a
        # session that might still come up.
        if clock() >= deadline:
            o3.disconnect_session(session.id)
            return {"ok": False, "state": "error",
                    "error": "timed out connecting '%s' after %ds" % (name, timeout)}
        sleep(0.5)


def disconnect(o3, names, name=None):
    stopped = []
    for session in o3.list_sessions(list(names)):
        if name is not None and session.config_name != name:
            continue
        o3.disconnect_session(session.id)
        stopped.append(session.config_name)
    return {"ok": True, "disconnected": stopped}


# --- adapter -------------------------------------------------------------
# Imports live inside the class so the core stays importable (and testable)
# on a machine without D-Bus.

class Ovpn3Dbus:
    IMPORT_TIMEOUT = 30

    def __init__(self):
        import dbus
        import openvpn3
        self._dbus = dbus
        self._openvpn3 = openvpn3
        bus = dbus.SystemBus()
        self._cmgr = openvpn3.ConfigurationManager(bus)
        self._smgr = openvpn3.SessionManager(bus)

    # -- configs
    def _owned(self):
        return self._cmgr.SearchByTag(OWNER_TAG)

    def list_configs(self):
        out = []
        for cfg in self._owned():
            sha = ""
            for tag in cfg.GetTags():
                if tag.startswith(SHA_TAG_PREFIX):
                    sha = tag[len(SHA_TAG_PREFIX):]
            out.append(ConfigRef(name=str(cfg.GetConfigName()), sha=sha))
        return out

    def list_all_config_names(self):
        return [str(c.GetConfigName()) for c in self._cmgr.FetchAvailableConfigs()]

    def import_config(self, name, path, sha):
        import subprocess
        # The C++ importer behind the CLI accepts profiles the Python
        # ConfigParser rejects (--remap-usr1, --block-outside-dns, ...),
        # so import is the one operation that shells out.
        cmd = ["openvpn3", "config-import", "--config", path, "--name", name,
               "--persistent", "--tag", OWNER_TAG, "--tag", SHA_TAG_PREFIX + sha]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=self.IMPORT_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as exc:
            raise Ovpn3Error("could not run openvpn3 config-import: %s" % exc)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise Ovpn3Error(detail[-1] if detail else "config-import failed")

    def remove_config(self, name):
        for cfg in self._owned():
            if str(cfg.GetConfigName()) == name:
                try:
                    cfg.Remove()
                except Exception as exc:
                    raise Ovpn3Error("could not remove '%s': %s" % (name, exc))
                return
        raise Ovpn3Error("no config named '%s' to remove" % name)

    def _config_object(self, name):
        for cfg in self._owned():
            if str(cfg.GetConfigName()) == name:
                return cfg
        raise Ovpn3Error("no config named '%s'" % name)

    # -- sessions

    # Observed live (2026-08-15, openvpn3 v27.1): once a session's D-Bus
    # object is torn down, any method call on it — GetStatus(), Disconnect(),
    # whatever — raises dbus.exceptions.DBusException named
    # "org.freedesktop.DBus.Error.UnknownMethod" ("Object does not exist at
    # path ..."), not "UnknownObject" as the original code guessed. This is
    # the one D-Bus error name that genuinely means "that session is gone."
    _MISSING_SESSION_ERROR = "org.freedesktop.DBus.Error.UnknownMethod"

    def _is_missing_session(self, exc):
        return (isinstance(exc, self._dbus.exceptions.DBusException)
                and exc.get_dbus_name() == self._MISSING_SESSION_ERROR)

    def list_sessions(self, names):
        # LookupConfigName() does NOT raise for "no session with this name"
        # (verified live: it returns an empty array), so there is no benign
        # exception to swallow here. Any exception it does raise — the
        # service unreachable, a D-Bus timeout, a permission error — is a
        # genuine problem and must propagate: this method backs both
        # status()'s connected/disconnected read and connect()'s "is
        # something else already running" check, so silently treating a
        # lookup failure as "no sessions" can show a live VPN as
        # disconnected, spawn a duplicate session, or let a second tunnel
        # keep running alongside a new one.
        out = []
        for name in names:
            for path in self._smgr.LookupConfigName(name):
                out.append(SessionRef(id=str(path), config_name=name))
        return out

    def start_session(self, name):
        cfg = self._config_object(name)
        try:
            session = self._smgr.NewTunnel(cfg)
        except Exception as exc:
            raise Ovpn3Error("could not start '%s': %s" % (name, exc))

        # The backend takes a moment to come up. Ready() raises until it is
        # there — and also when it wants credentials, which is not an error
        # here: session_status() reports it and connect() tears it down.
        deadline = time.monotonic() + 10
        while True:
            try:
                session.Ready()
                session.Connect()
                break
            except Exception:
                if self._input_slots(session) or time.monotonic() >= deadline:
                    break
                time.sleep(0.25)
        return SessionRef(id=str(session.GetPath()), config_name=name)

    def _session(self, session_id):
        return self._smgr.Retrieve(self._dbus.ObjectPath(session_id))

    def _input_slots(self, session):
        try:
            return list(session.FetchUserInputSlots())
        except Exception:
            return []

    def disconnect_session(self, session_id):
        try:
            self._session(session_id).Disconnect()
        except Exception as exc:
            # A session that is already gone is the outcome we wanted — but
            # only when the D-Bus error name itself says so. A message-text
            # match ("unavailable" / "UnknownObject") can false-positive on
            # an unrelated real failure that happens to contain those words
            # and silently report a still-running session as stopped.
            if self._is_missing_session(exc):
                return
            raise Ovpn3Error("could not disconnect: %s" % exc)

    def session_status(self, session_id):
        StatusMinor = self._openvpn3.StatusMinor
        try:
            session = self._session(session_id)
            raw = session.GetStatus()
        except Exception as exc:
            if self._is_missing_session(exc):
                # Confirmed gone (matched the same narrow D-Bus error name
                # disconnect_session() relies on) — not a live tunnel to
                # protect, so report it plainly rather than retrying.
                return SessionStatus(state="error",
                                      message="session no longer exists")
            # Anything else is a query failure, not a reported tunnel
            # failure: the lookup/GetStatus call itself broke (D-Bus hiccup,
            # backend still registering interfaces right after NewTunnel,
            # timeout, ...). Keep this distinct from state="error" so
            # connect()'s poll loop retries within its existing deadline
            # instead of tearing down a session that might still come up.
            return SessionStatus(state="query-error", message=str(exc))

        minor = raw.get("minor")
        message = str(raw.get("message") or "")
        # SESS_AUTH_URL carries the sign-in URL as its message and nothing in
        # the input queue — the server is asking the *user's browser* for the
        # authentication, not asking us for a secret. Verified live against a
        # CloudConnexa profile (openvpn3 v27.1): the session sits on
        # SESS_AUTH_URL with FetchUserInputSlots() empty until the browser
        # flow completes, then connects on its own. So it is checked first
        # and never folded into needs_credentials, which is the widget's
        # "there is nothing I can do here" verdict.
        auth_url = message if minor == StatusMinor.SESS_AUTH_URL else ""
        needs = not auth_url and (bool(self._input_slots(session)) or minor in (
            StatusMinor.SESS_AUTH_USERPASS,
            StatusMinor.SESS_AUTH_CHALLENGE,
            StatusMinor.CFG_REQUIRE_USER,
        ))
        if needs:
            state = "auth-required"
        elif auth_url:
            state = "connecting"
        elif minor == StatusMinor.CONN_CONNECTED:
            state = "connected"
        elif minor in (StatusMinor.CONN_FAILED, StatusMinor.CONN_AUTH_FAILED,
                       StatusMinor.CFG_ERROR):
            state = "error"
        elif minor in (StatusMinor.CONN_DISCONNECTED, StatusMinor.CONN_DONE,
                       StatusMinor.SESS_REMOVED):
            state = "disconnected"
        else:
            state = "connecting"

        stats = {}
        try:
            stats = dict(session.GetStatistics())
        except Exception:
            pass
        return SessionStatus(
            state=state, message=message, needs_credentials=needs,
            auth_url=auth_url,
            bytes_in=int(stats.get("BYTES_IN", 0)),
            bytes_out=int(stats.get("BYTES_OUT", 0)),
            since=0,
        )


# --- cli -----------------------------------------------------------------

LOCK_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
    "omarchy-openvpn")


AUTH_FLAGS_PATH = os.path.join(LOCK_DIR, "auth-required.json")


def load_auth_flags(path=None):
    """{name: sha} of profiles that asked for credentials, or {}."""
    try:
        with open(path or AUTH_FLAGS_PATH) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def save_auth_flags(flags, path=None):
    target = path or AUTH_FLAGS_PATH
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(flags, fh)
        os.replace(tmp, target)
    except OSError:
        # A memory we cannot write is not worth failing the connect over.
        pass


class _Lock:
    """Serialises the mutating invocations so sync and connect cannot race.

    Exclusive and blocking, and held for as long as the command runs — a
    connect can hold it for its full 25s deadline and an import for 30s.
    Read-only commands must therefore stay outside it: see main().
    """

    def __init__(self):
        self._fh = None

    def __enter__(self):
        import fcntl
        os.makedirs(LOCK_DIR, exist_ok=True)
        self._fh = open(os.path.join(LOCK_DIR, "lock"), "w")
        fcntl.flock(self._fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        import fcntl
        fcntl.flock(self._fh, fcntl.LOCK_UN)
        self._fh.close()
        return False


def remember_auth(name, dirpath, result):
    """Record or retire the credential verdict a connect just produced.

    Set only on an actual credential request, cleared only on an actual
    success. A connect that failed for some other reason (the server was
    unreachable, say) says nothing about credentials, so it leaves the
    memory alone rather than clearing a flag it has no evidence against.
    """
    flags = load_auth_flags()
    if result.get("needsCredentials"):
        sha = next((e.sha for e in scan_dir(dirpath) if e.name == name), "")
        if not sha:
            return
        flags[name] = sha
    elif result.get("ok"):
        if flags.pop(name, None) is None:
            return
    else:
        return
    save_auth_flags(flags)


def prune_auth_flags(names):
    """Forget profiles whose .ovpn file is no longer in the folder."""
    flags = load_auth_flags()
    kept = {n: sha for n, sha in flags.items() if n in set(names)}
    if kept != flags:
        save_auth_flags(kept)


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(prog="ovpn3ctl", add_help=True)
    parser.add_argument("command",
                        choices=["status", "sync", "connect", "disconnect"])
    parser.add_argument("name", nargs="?", default=None)
    parser.add_argument("--dir", default="~/.config/omarchy/openvpn")
    parser.add_argument("--timeout", type=float, default=25.0)
    args = parser.parse_args(argv)

    try:
        # status only reads, so it deliberately runs outside the lock. The
        # lock is exclusive and blocking: queueing a poll behind a connect
        # made the poll take as long as the connect, and the QML watchdog
        # kills a poll at 15s — so every connect slower than that reported
        # "helper stopped responding" while it was still working normally.
        if args.command == "status":
            return emit(status(Ovpn3Dbus(), args.dir,
                               auth_flags=load_auth_flags()))

        with _Lock():
            o3 = Ovpn3Dbus()
            if args.command == "sync":
                entries = scan_dir(args.dir)
                payload = sync(o3, entries)
                # A stale flag never matches once the file is gone, so it is
                # harmless — but sync is the one place that already knows the
                # folder's whole contents, so it is where the memory gets
                # pruned rather than growing for the life of the install.
                prune_auth_flags([e.name for e in entries])
                payload["ok"] = True
                return emit(payload)
            if args.command == "connect":
                if not args.name:
                    return emit({"ok": False, "error": "connect needs a config name"})
                result = connect(o3, args.name, timeout=args.timeout)
                remember_auth(args.name, args.dir, result)
                return emit(result)
            names = [c.name for c in o3.list_configs()]
            return emit(disconnect(o3, names, name=args.name))
    except Exception as exc:
        # openvpn3 missing, D-Bus unreachable, service refusing to start.
        return emit({"ok": False, "reason": "unavailable",
                     "error": "%s: %s" % (type(exc).__name__, exc)})


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
