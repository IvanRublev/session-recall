"""Index one session: mirror.md, tree.json, keyword documents and meta.json in the data folder, no LLM call."""

import logging
import os
import shutil
from pathlib import Path

from .. import keyword, mirror
from .forks import claim_nodes, creation_order, hand_to_heirs, holder_of, holders, move_vectors, staged
from .forks import held_cache as _held  # noqa: F401  (re-exported: tests clear it)
from .messages import kept_nodes, message_count, messages_of  # noqa: F401  (re-exported)
from .period import history, period_bounds, scan  # noqa: F401  (re-exported)
from .prepare import NONINFORMATIVE, prepare, unchanged  # noqa: F401  (re-exported)
from .sources import SessionNotFound, by_stem, find_jsonl, list_jsonl  # noqa: F401  (re-exported)
from .store import clear_wanted, read_skipped, read_wanted  # noqa: F401  (re-exported)
from .store import read_json as _read_json, session_index, write as _write, write_json as _write_json
from ...vector import vectors
from ...core import ledger
from ...core.birthtime import birth_time
from ...core.paths import data_dir


def _attempt(call, *args):
    """`call(*args)`, or the exception it raised as the result, so one session's failure leaves the rest of its group
    running; the daemon reports it."""
    try:
        return call(*args)
    except Exception as e:
        logging.getLogger(__name__).debug("indexing failed", exc_info=e)
        return e


def index_session(sid, force=False, gone=None, prepared=None):
    """Returns a status line. `force` rebuilds a session whose JSONL did not change. `prepared` is the result of `prepare`
    when a worker already parsed the JSONL.
    `gone` is a session being deleted: it holds no nodes, and its summaries and vectors go to the nodes this session takes from it."""
    one = _stage(sid, force, gone, prepared)
    if isinstance(one, str):
        return one
    try:
        keyword.replace_session(sid, one[0])
    finally:
        staged.pop(sid, None)  # `finish` drops it too; this covers a failed commit
    return one[1]()


def _stage_member(sid, prepared):
    """`_stage` of a group member; a `prepared` that is an exception (a worker failed on it) is raised."""
    if isinstance(prepared, Exception):
        raise prepared
    return _stage(sid, False, None, prepared)


def index_group(items):
    """Indexes `items`, [(sid, prepared)], with one keyword commit for the group: each session writes its mirror and tree,
    one commit makes all their keyword documents, then each session writes its `meta.json`.
    Returns [(sid, status line or the exception that session raised)] in the order of `items`.
    """
    found, ready = {}, []
    for sid, prepared in items:
        one = _attempt(_stage_member, sid, prepared)
        if isinstance(one, (str, Exception)):
            found[sid] = one
        else:
            ready.append((sid, one))
    try:
        if ready:
            keyword.replace_sessions([(sid, one[0]) for sid, one in ready])
    finally:
        for sid, _ in ready:
            staged.pop(sid, None)
    for sid, one in ready:
        found[sid] = _attempt(one[1])
    return [(sid, found[sid]) for sid, _ in items]


def _meta_of(path, prepared, claim, old_meta, structure):
    return {
        "jsonl": str(path),
        "project": path.parent.name,
        "mtime": prepared["mtime"],
        "size": prepared["size"],
        "last_prompt_time": prepared["nodes"][-1]["time"],
        "first_ts": prepared["first_ts"],
        "summarized": bool(old_meta.get("summarized")) and all("summary" in n for n in structure[:-1]),
        "forked_from": sorted(claim.forked_from),
    }


def _test_seams(path):
    if os.environ.get("SESSION_RECALL_TEST_CRASH") == "before-meta":
        os._exit(9)  # a daemon killed after the keyword commit
    if os.environ.get("SESSION_RECALL_TEST_DELETE_JSONL") == "before-meta":
        path.unlink()  # the JSONL is deleted while its session is being indexed


def _reindex_takers(taken, gone):
    for other in sorted(taken):
        try:
            index_session(other, force=True, gone=gone)
        except SessionNotFound:
            pass  # its JSONL is gone; the sweep deletes it and hands its nodes over


def _stage(sid, force, gone, prepared):
    """The status line when there is nothing to write; else (keyword messages, finish), where `finish()` writes
    `meta.json` after the keyword commit and returns the status line."""
    if prepared is None:
        prepared = prepare(sid, force)
    if isinstance(prepared, str):
        return prepared
    path, root = Path(prepared["path"]), data_dir()
    folder = root / "sessions" / sid
    old_meta, old_tree = _read_json(folder / "meta.json", {}), _read_json(folder / "tree.json", {})
    idx = session_index(root, sid)
    me = (sid, mirror.parse_time(prepared["first_ts"]), birth_time(path))
    gone_tree = _read_json(root / "sessions" / gone / "tree.json", {}) if gone else {}
    held = holders(root, sid, {n["uuid"] for n in prepared["nodes"]}, gone)
    claim = claim_nodes(prepared["nodes"], held, me, old_tree, gone_tree)

    text, structure = mirror.render(claim.kept)
    for node in structure:
        if node["node_id"] in claim.summaries:
            node["summary"] = claim.summaries[node["node_id"]]
    meta = _meta_of(path, prepared, claim, old_meta, structure)
    tree = dict({k: v for k, v in old_tree.items() if k != "structure"}, doc_name=sid, structure=structure)

    hand_to_heirs(root, sid, old_tree, claim.heirs)
    _write(folder / "mirror.md", text)
    _write_json(folder / "tree.json", tree)
    if gone:
        move_vectors(root, (gone, gone_tree), (sid, tree), [n["node_id"] for n in structure], move=False)
    meta["vectors"] = vectors.has_rows(root, idx)
    staged[sid] = (me, tree)
    messages = [(n["line"], n["text"]) for n in claim.kept] + [
        (number, text) for n in claim.kept for number, _, text in n["replies"]
    ]

    def finish():
        staged.pop(sid, None)
        _test_seams(path)
        if not path.exists():
            remove_session(sid)
            raise SessionNotFound(sid) from None
        _write_json(folder / "meta.json", meta)
        if not old_meta:
            ledger.index(sid, "keywords", mirror.message_count(text))
        _reindex_takers(claim.taken, gone)
        return "indexed: %d nodes" % len(claim.kept)

    return messages, finish


def _hand_off(root, sid):
    """Before a session is deleted: each node of it goes to the earliest remaining fork whose JSONL holds it. The forks
    are rebuilt in creation order with no LLM call, so each takes the nodes no earlier fork holds, with the summary and
    the vector rows of the node; their keyword documents come from the rebuild."""
    forks = []
    for folder in sorted((root / "sessions").glob("*")):
        key = holder_of(folder)[0]
        if key and sid in _read_json(folder / "meta.json", {}).get("forked_from", []):
            forks.append(key)
    for key in sorted(forks, key=creation_order):
        try:
            index_session(key[0], force=True, gone=sid)
        except SessionNotFound:
            pass  # its own deletion is next


def remove_session(sid):
    """Hands the nodes of a session to its forks, then deletes everything of it: keyword documents, vector rows,
    its wanted-map entry, its `sessions.json` entry and its folder."""
    root = data_dir()
    _hand_off(root, sid)
    keyword.delete_session(sid)
    clear_wanted(root, sid)
    sessions = _read_json(root / "sessions.json", {})
    if sid in sessions.values():
        vectors.prune(root, {int(i) for i, s in sessions.items() if s != sid})
        _write_json(root / "sessions.json", {i: s for i, s in sessions.items() if s != sid})
    shutil.rmtree(str(root / "sessions" / sid), ignore_errors=True)
