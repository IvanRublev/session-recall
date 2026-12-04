"""The read-only first half of indexing: is a session's JSONL unchanged or skipped, else its parsed nodes."""

from pathlib import Path

from .. import mirror
from . import store
from .sources import SessionNotFound, find_jsonl
from ...core.paths import data_dir

NONINFORMATIVE = ("skipped: headless run", "skipped: fewer than 2 typed prompts")  # the deliberate skips of `prepare`


class Skip(str):
    """A "skipped: ..." status line that carries the (mtime_ns, size) of the JSONL it was parsed from, for the skip record."""

    stamp = None


def _skip(line, stat):
    skip = Skip(line)
    skip.stamp = (stat.st_mtime_ns, stat.st_size)
    return skip


_skip_file = (
    None,
    {},
)  # (stat of skipped.json, its records): a worker reads the file again only when the daemon rewrote it


def _recorded_skip(sid, stat):
    """The status line recorded for the session when its JSONL is the one that was skipped, else None."""
    global _skip_file
    path = data_dir() / "skipped.json"
    try:
        seen = path.stat()
    except OSError:
        return None
    if _skip_file[0] != (seen.st_mtime_ns, seen.st_size):
        _skip_file = ((seen.st_mtime_ns, seen.st_size), store.read_skipped(data_dir()))
    found = _skip_file[1].get(sid)
    return _skip(found[2], stat) if found and tuple(found[:2]) == (stat.st_mtime_ns, stat.st_size) else None


def _same(sid, stat, path=None):
    """True when the modification time and size in the session's `meta.json` are those of `stat` and, given `path`, its
    `jsonl` is that path (a moved file keeps its mtime and size)."""
    meta = store.read_json(data_dir() / "sessions" / sid / "meta.json", {})
    if path is not None and meta.get("jsonl") != str(path):
        return False
    return (meta.get("mtime"), meta.get("size")) == (stat.st_mtime_ns, stat.st_size)


def unchanged(sid, path=None):
    """True when the session is indexed and its JSONL has not changed since. `path` is the session's JSONL when the caller
    already found it."""
    try:
        path = path or find_jsonl(sid)
        return _same(sid, path.stat(), path)
    except (OSError, SessionNotFound):
        return False


def prepare(sid, force=False, path=None):
    """The part of indexing that reads one JSONL and nothing else, so a worker process can run it (design section 8,
    Index workers): "unchanged", a "skipped: ..." status line, or the dict `index_session` takes as `prepared`.
    `path` is the session's JSONL when the caller already found it."""
    path = Path(path) if path else find_jsonl(sid)
    try:
        stat = path.stat()
        if not force and _same(sid, stat, path):
            return "unchanged"
        recorded = None if force else _recorded_skip(sid, stat)
        if recorded:
            return recorded
        raw = path.read_bytes().split(b"\n")
    except FileNotFoundError:  # deleted since find_jsonl: nothing is written yet
        raise SessionNotFound(sid) from None
    if raw[-1] == b"":
        raw.pop()
    records = mirror.parse(raw)
    if mirror.is_headless(records):
        return _skip(NONINFORMATIVE[0], stat)
    nodes = mirror.nodes_of(records, len(raw), sid)
    if len(nodes) < 2:
        return _skip(NONINFORMATIVE[1], stat)
    return {
        "path": str(path),
        "mtime": stat.st_mtime_ns,
        "size": stat.st_size,
        "nodes": nodes,
        "first_ts": mirror.first_timestamp(records),
    }
