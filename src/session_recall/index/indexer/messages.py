"""Read the messages of an indexed session: how many its mirror holds, and which of its JSONL lines are kept."""

from .. import mirror
from . import store
from .sources import SessionNotFound, find_jsonl
from ...core.paths import data_dir


def message_count(sid):
    """The typed prompts and Claude text messages in the session's mirror."""
    try:
        return mirror.message_count((data_dir() / "sessions" / sid / "mirror.md").read_text(encoding="utf-8"))
    except OSError:
        return 0


def messages_of(sid, path=None):
    """(has a typed prompt after setup, [(node line, message line, text)]) of the kept nodes of an indexed session.
    `path` is the session's JSONL when the caller already found it.

    A message is a typed prompt or a Claude text message, identified by its JSONL line.
    """
    tree = store.read_json(data_dir() / "sessions" / sid / "tree.json", {})
    kept = {n["node_id"] for n in tree.get("structure", [])}
    try:
        raw = (path or find_jsonl(sid)).read_bytes().split(b"\n")
    except FileNotFoundError:  # deleted since the caller listed it
        raise SessionNotFound(sid) from None
    nodes = mirror.nodes_of(mirror.parse(raw), len(raw), sid)
    finished = store.read_json(data_dir() / "setup.json", {}).get("finished")
    after = bool(finished) and any(mirror.parse_time(n["time"]) > mirror.parse_time(finished) for n in nodes)
    found = []
    for node in nodes:
        if node["uuid"] in kept:
            found.append((node["line"], node["line"], node["text"]))
            found += [(node["line"], number, text) for number, _, text in node["replies"]]
    return after, found


def kept_nodes(sid):
    """The typed-prompt nodes (text, replies, files) of an indexed session that its tree keeps, in tree order."""
    kept = {n["node_id"] for n in store.read_json(data_dir() / "sessions" / sid / "tree.json", {}).get("structure", [])}
    raw = find_jsonl(sid).read_bytes().split(b"\n")
    return [n for n in mirror.nodes_of(mirror.parse(raw), len(raw), sid) if n["uuid"] in kept]
