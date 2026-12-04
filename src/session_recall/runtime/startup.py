"""Single-daemon start-up: the lock that allows one daemon per data folder, and the clean-up of what a killed daemon left."""

import shutil
import sys
import time

from ..index import indexer, keyword
from ..vector import vectors
from ..core.paths import data_dir
from . import ipc

LOCK_WAIT = 10


def _lock(handle):
    """Takes `handle`'s exclusive lock without waiting; OSError when another process holds it."""
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def acquire_lock():
    """The open lock file, held until the process ends; None when a daemon of this version already runs.

    A daemon of another version is on its way out (a hook told it to exit), so wait for its lock.
    """
    data_dir().mkdir(parents=True, exist_ok=True)
    handle = open(str(data_dir() / "daemon.lock"), "a+")
    deadline = time.time() + LOCK_WAIT
    while True:
        try:
            _lock(handle)
            return handle
        except OSError:
            if time.time() > deadline or ipc._running_version() == ipc.version():
                handle.close()
                return None
            time.sleep(0.1)


def recover():
    """Clears what a killed daemon left behind (design section 8, Storage)."""
    root = data_dir()
    for running in (root / "pending").glob("*.running"):
        running.unlink()
    for folder in (root / "sessions").glob("*"):
        if folder.is_dir() and not (folder / "meta.json").exists():
            shutil.rmtree(str(folder))
    sessions = indexer._read_json(root / "sessions.json", None)
    if not isinstance(sessions, dict):
        return  # absent or unreadable index of sessions: pruning against it would wipe every index
    keyword.keep_only(set(sessions.values()))
    vectors.prune(root, {int(i) for i in sessions})
    for sid in set(indexer.read_wanted(root)) - set(sessions.values()):
        indexer.clear_wanted(root, sid)
