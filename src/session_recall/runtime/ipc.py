"""How to reach the daemon: its address, the wire format and the client side of starting it.

One request is one JSON line. A reply is one JSON line, or for a search several: those with `more` true come first
(`output` to print, `progress` to show), the last one answers.
"""

import hashlib
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..core.paths import data_dir

SOCKET_LIMIT = 104 if sys.platform == "darwin" else 108
SRC = Path(__file__).resolve().parents[2]
START_WAIT = 15


def version():
    """The plugin version; `SESSION_RECALL_TEST_VERSION` lets a test run a daemon of another version."""
    return (
        os.environ.get("SESSION_RECALL_TEST_VERSION")
        or json.loads((SRC.parent / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    )


def use_tcp():
    """Windows has no unix sockets; `SESSION_RECALL_TEST_TCP=1` makes the other systems take that path."""
    return sys.platform == "win32" or os.environ.get("SESSION_RECALL_TEST_TCP") == "1"


def _private_dir():
    """The short-path socket folder when it is the user's own and mode 0700, else None."""
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if sys.platform.startswith("linux") and xdg:
        folder = Path(xdg) / "session-recall"
    else:
        folder = Path(tempfile.gettempdir()) / ("session-recall-%d" % os.getuid())
    try:
        try:
            os.mkdir(str(folder), 0o700)
            os.chmod(str(folder), 0o700)
        except FileExistsError:
            pass
        info = os.lstat(str(folder))
    except OSError:
        return None
    if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700:
        return folder
    return None


def socket_path():
    """Path of the unix socket, or None when the data folder path is too long and no safe folder exists."""
    path = data_dir() / "daemon.sock"
    if len(os.fsencode(str(path))) < SOCKET_LIMIT:
        return path
    folder = _private_dir()
    if folder is None:
        return None
    return folder / ("daemon-%s.sock" % hashlib.sha1(os.fsencode(str(data_dir()))).hexdigest()[:12])


def _connect(timeout):
    try:
        if use_tcp():
            info = json.loads((data_dir() / "daemon.json").read_text(encoding="utf-8"))
            conn = socket.create_connection(("127.0.0.1", info["port"]), timeout)
            return conn, info["token"]
        path = socket_path()
        if path is None:
            raise ConnectionError("no safe folder for the socket")
        conn = socket.socket(socket.AF_UNIX)
        conn.settimeout(timeout)
        conn.connect(str(path))
        return conn, None
    except (ValueError, KeyError) as e:
        raise ConnectionError("unusable daemon.json: %s" % e) from e


def stream(op, timeout=5, **args):
    """Sends one request and yields each reply dict as it arrives, the last one without `more`.
    Raises OSError when no daemon answers."""
    conn, token = _connect(timeout)
    with conn:
        conn.sendall((json.dumps(dict(args, op=op, token=token)) + "\n").encode("utf-8"))
        replies = conn.makefile("rb")
        while True:
            line = replies.readline()
            if not line:
                raise ConnectionError("the daemon dropped the connection")
            reply = json.loads(line)
            yield reply
            if not reply.get("more"):
                return


def call(op, timeout=5, **args):
    """Sends one request and returns the last reply dict. Raises OSError when no daemon answers."""
    reply = None
    for reply in stream(op, timeout, **args):  # noqa: B007 (keeps the last reply)
        pass
    return reply


def _running_version():
    try:
        return call("version", timeout=2)["version"]
    except (OSError, ValueError, KeyError):
        return None


def _spawn():
    data_dir().mkdir(parents=True, exist_ok=True)
    flags = {"creationflags": 0x00000008 | 0x00000200} if sys.platform == "win32" else {"start_new_session": True}
    with open(str(data_dir() / "plugin.log"), "ab") as log:
        # argv carries the data folder, so `ps` tells the daemons of different data folders apart
        subprocess.Popen(
            [sys.executable, "-E", "-s", "-m", "session_recall.runtime.daemon", str(data_dir())],
            cwd=str(SRC),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            **flags,
        )


def ensure(wait):
    """Makes a daemon of this plugin version run. Returns True when one answers.

    A daemon of another version is told to exit. Without `wait` the new daemon starts in the
    background and the answer is False; the daemon takes `daemon.lock`, so concurrent callers
    end up with one daemon.
    """
    found = _running_version()
    if found == version():
        return True
    if found is not None:
        try:
            call("exit", timeout=2)
        except (OSError, ValueError):
            pass
    _spawn()
    if not wait:
        return False
    deadline = time.time() + START_WAIT
    while time.time() < deadline:
        if _running_version() == version():
            return True
        time.sleep(0.1)
    return False
