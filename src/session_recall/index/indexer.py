"""Index one session: mirror.md, tree.json, keyword documents and meta.json in the data folder, no LLM call."""

import calendar
import json
import os
import re
import shutil
import time
from datetime import datetime
from functools import cmp_to_key
from pathlib import Path

from . import keyword, mirror
from ..vector import vectors
from ..core import ledger
from ..core.birthtime import birth_time
from ..core.paths import data_dir, projects_dir


NONINFORMATIVE = ("skipped: headless run", "skipped: fewer than 2 typed prompts")  # the deliberate skips of `prepare`


class SessionNotFound(Exception):
    pass


def find_jsonl(sid):
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_-]*", sid):
        raise SessionNotFound(sid) from None
    for path in sorted(projects_dir().glob("*/%s.jsonl" % sid)):
        return path
    raise SessionNotFound(sid) from None


def list_jsonl():
    """Every session JSONL under the projects folder, sorted by path: the one listing a sweep works from."""
    return sorted(projects_dir().glob("*/*.jsonl"))


def by_stem(listing):
    """{session id: path} of a listing; with one stem in two project folders, the first path, the one `find_jsonl` picks."""
    found = {}
    for path in listing:
        found.setdefault(path.stem, path)
    return found


def _read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))  # bytes: text mode would turn each \n into \r\n on Windows
    os.replace(str(tmp), str(path))


def _write_json(path, value):
    _write(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def session_index(root, sid):
    """The session's number in sessions.json, added on first sight."""
    path = root / "sessions.json"
    sessions = _read_json(path, {})
    if sid not in sessions.values():
        sessions[str(max(map(int, sessions), default=-1) + 1)] = sid
        _write_json(path, sessions)
    return next(int(i) for i, s in sessions.items() if s == sid)


def _created_first(a, b):
    """a, b: (sid, first record time, birth time or None). Earliest first record wins;
    on a tie the older JSONL by birth time; without birth times the lower session id."""
    (sid_a, ts_a, birth_a), (sid_b, ts_b, birth_b) = a, b
    if ts_a != ts_b:
        return ts_a < ts_b
    if birth_a is not None and birth_b is not None and birth_a != birth_b:
        return birth_a < birth_b
    return sid_a < sid_b


_creation_order = cmp_to_key(lambda a, b: -1 if _created_first(a, b) else 1)  # sort key over session keys


_held = {}  # session folder name -> (file stamps, sort key, node ids), for the daemon's many index calls


def _stamp(path):
    info = path.stat()
    return info.st_mtime_ns, info.st_size


_staged = {}  # sessions of the running group with their mirror and tree written: {sid: (session key, tree)}


def _holders(root, sid, ids, gone=None):
    """{node_id: [(session key, tree)]} for the node ids in `ids` that another indexed session holds, `gone` not counted.

    shortcut: a folder is reread when the mtime or size of its meta.json or tree.json changes,
    so two rewrites of the same size inside one timestamp tick go unseen; compare content hashes then.
    """
    held, seen = {}, set()
    for folder in sorted((root / "sessions").glob("*")):
        if folder.name in (sid, gone):
            continue
        try:
            stamp = (_stamp(folder / "meta.json"), _stamp(folder / "tree.json"))
        except OSError:
            _held.pop(folder.name, None)
            continue
        cached = _held.get(folder.name)
        if cached is None or cached[0] != stamp:
            cached = _held[folder.name] = (stamp,) + _holder_of(folder)
        _, key, node_ids = cached
        if key is None or not ids & node_ids:
            continue
        tree = _read_json(folder / "tree.json", None)
        if tree:
            seen.add(folder.name)
            for node_id in ids & node_ids:
                held.setdefault(node_id, []).append((key, tree))
    for other, (key, tree) in _staged.items():  # indexed earlier in the group, its meta.json not written yet
        if other not in (sid, gone) and other not in seen:
            for node_id in ids & {n["node_id"] for n in tree["structure"]}:
                held.setdefault(node_id, []).append((key, tree))
    return held


def _holder_of(folder):
    """(sort key, node ids) of an indexed session folder; (None, set()) when it cannot hold nodes."""
    meta, tree = _read_json(folder / "meta.json", None), _read_json(folder / "tree.json", None)
    jsonl = meta.get("jsonl") if meta else None
    if not tree or not jsonl or not meta.get("first_ts"):
        return None, set()
    birth = birth_time(jsonl) if os.path.exists(jsonl) else None
    return (folder.name, mirror.parse_time(meta["first_ts"]), birth), {n["node_id"] for n in tree["structure"]}


def _same(sid, stat, path=None):
    """True when the modification time and size in the session's `meta.json` are those of `stat` and, given `path`, its
    `jsonl` is that path (a moved file keeps its mtime and size)."""
    meta = _read_json(data_dir() / "sessions" / sid / "meta.json", {})
    if path is not None and meta.get("jsonl") != str(path):
        return False
    return (meta.get("mtime"), meta.get("size")) == (stat.st_mtime_ns, stat.st_size)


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
        _skip_file = ((seen.st_mtime_ns, seen.st_size), read_skipped(data_dir()))
    found = _skip_file[1].get(sid)
    return _skip(found[2], stat) if found and tuple(found[:2]) == (stat.st_mtime_ns, stat.st_size) else None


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


def index_session(sid, force=False, gone=None, prepared=None):
    """Returns a status line. `force` rebuilds a session whose JSONL did not change. `prepared` is the result of `prepare`
    when a worker already parsed the JSONL.
    `gone` is a session being deleted: it holds no nodes, and its summaries and vectors go to the nodes this session takes from it."""
    staged = _stage(sid, force, gone, prepared)
    if isinstance(staged, str):
        return staged
    try:
        keyword.replace_session(sid, staged[0])
    finally:
        _staged.pop(sid, None)  # `finish` drops it too; this covers a failed commit
    return staged[1]()


def index_group(items):
    """Indexes `items`, [(sid, prepared)], with one keyword commit for the group: each session writes its mirror and tree,
    one commit makes all their keyword documents, then each session writes its `meta.json`.
    Returns [(sid, status line or the exception that session raised)] in the order of `items`.
    """
    found, staged = {}, []
    for sid, prepared in items:
        try:
            if isinstance(prepared, Exception):
                raise prepared
            one = _stage(sid, False, None, prepared)
        except Exception as e:
            found[sid] = e
            continue
        if isinstance(one, str):
            found[sid] = one
        else:
            staged.append((sid, one))
    try:
        if staged:
            keyword.replace_sessions([(sid, one[0]) for sid, one in staged])
    finally:
        for sid, _ in staged:
            _staged.pop(sid, None)
    for sid, one in staged:
        try:
            found[sid] = one[1]()
        except Exception as e:
            found[sid] = e
    return [(sid, found[sid]) for sid, _ in items]


def _stage(sid, force, gone, prepared):
    """The status line when there is nothing to write; else (keyword messages, finish), where `finish()` writes
    `meta.json` after the keyword commit and returns the status line."""
    if prepared is None:
        prepared = prepare(sid, force)
    if isinstance(prepared, str):
        return prepared
    path = Path(prepared["path"])
    root = data_dir()
    folder = root / "sessions" / sid
    old_meta = _read_json(folder / "meta.json", {})
    nodes, first_ts = prepared["nodes"], prepared["first_ts"]
    idx = session_index(root, sid)
    me = (sid, mirror.parse_time(first_ts), birth_time(path))
    old_tree = _read_json(folder / "tree.json", {})
    gone_tree = _read_json(root / "sessions" / gone / "tree.json", {}) if gone else {}
    summaries = {n["node_id"]: n["summary"] for n in gone_tree.get("structure", []) if "summary" in n}
    summaries.update({n["node_id"]: n["summary"] for n in old_tree.get("structure", []) if "summary" in n})
    old_ids = {n["node_id"] for n in old_tree.get("structure", [])}

    kept, forked_from, taken, heirs = [], set(), set(), {}
    held = _holders(root, sid, {n["uuid"] for n in nodes}, gone)
    for node in nodes:
        others = held.get(node["uuid"], [])
        earlier = [(key, tree) for key, tree in others if _created_first(key, me)]
        if earlier:
            forked_from.update(key[0] for key, _ in earlier)
            if node["uuid"] in old_ids:  # this session held it: the earliest holder takes its vectors
                key, tree = min(earlier, key=lambda found: _creation_order(found[0]))
                heirs.setdefault(key[0], (tree, []))[1].append(node["uuid"])
            continue
        kept.append(node)
        for key, tree in others:
            taken.add(key[0])
            for n in tree["structure"]:
                if n["node_id"] == node["uuid"] and "summary" in n:
                    summaries.setdefault(n["node_id"], n["summary"])

    text, structure = mirror.render(kept)
    for node in structure:
        if node["node_id"] in summaries:
            node["summary"] = summaries[node["node_id"]]
    closed = structure[:-1]
    meta = {
        "jsonl": str(path),
        "project": path.parent.name,
        "mtime": prepared["mtime"],
        "size": prepared["size"],
        "last_prompt_time": nodes[-1]["time"],
        "first_ts": first_ts,
        "summarized": bool(old_meta.get("summarized")) and all("summary" in n for n in closed),
        "forked_from": sorted(forked_from),
    }
    tree = dict({k: v for k, v in old_tree.items() if k != "structure"}, doc_name=sid, structure=structure)

    for heir, (
        heir_tree,
        ids,
    ) in heirs.items():  # before this session drops the nodes, so a kill here is redone by the next run
        _move_vectors(root, (sid, old_tree), (heir, heir_tree), ids, move=True)
        heir_meta = _read_json(root / "sessions" / heir / "meta.json", {})
        _write_json(
            root / "sessions" / heir / "meta.json",
            dict(heir_meta, vectors=vectors.has_rows(root, session_index(root, heir))),
        )
    _write(folder / "mirror.md", text)
    _write_json(folder / "tree.json", tree)
    if gone:
        _move_vectors(root, (gone, gone_tree), (sid, tree), [n["node_id"] for n in structure], move=False)
    meta["vectors"] = vectors.has_rows(root, idx)
    _staged[sid] = (me, tree)
    messages = [(n["line"], n["text"]) for n in kept] + [
        (number, text) for n in kept for number, _, text in n["replies"]
    ]

    def finish():
        _staged.pop(sid, None)
        if os.environ.get("SESSION_RECALL_TEST_CRASH") == "before-meta":
            os._exit(9)  # test seam: a daemon killed after the keyword commit
        if os.environ.get("SESSION_RECALL_TEST_DELETE_JSONL") == "before-meta":
            path.unlink()  # test seam: the JSONL is deleted while its session is being indexed
        if not path.exists():
            remove_session(sid)
            raise SessionNotFound(sid) from None
        _write_json(folder / "meta.json", meta)
        if not old_meta:
            ledger.index(sid, "keywords", mirror.message_count(text))

        for other in sorted(taken):
            try:
                index_session(other, force=True, gone=gone)
            except SessionNotFound:
                pass  # its JSONL is gone; the sweep deletes it and hands its nodes over
        return "indexed: %d nodes" % len(kept)

    return messages, finish


def read_skipped(root):
    """{session id: [mtime_ns, size, status line]} of the sessions indexing skipped as noninformative (a headless run, fewer than
    2 typed prompts) and that have no `meta.json`; the JSONL with that mtime and size is not parsed again. A record from before the
    stamp existed (a list of ids) has None for its value and is parsed once more."""
    found = _read_json(root / "skipped.json", {})
    if isinstance(found, list):
        return {sid: None for sid in found}
    return found if isinstance(found, dict) else {}


def read_wanted(root):
    """The wanted map: {session id: {"vectors": bool, "summaries": bool}}, the work a recall asked for and is not done."""
    found = _read_json(root / "wanted.json", {})
    return found if isinstance(found, dict) else {}


def clear_wanted(root, sid, work=None):
    """Clears `work` (`vectors` or `summaries`; both when None) of the session's entry; the session leaves the map when both are clear.
    The caller holds the daemon's writing lock."""
    wanted = read_wanted(root)
    if sid not in wanted:
        return
    entry = dict(wanted[sid], **{k: False for k in ([work] if work else ["vectors", "summaries"])})
    if any(entry.values()):
        wanted[sid] = entry
    else:
        del wanted[sid]
    _write_json(root / "wanted.json", wanted)


def _move_vectors(root, src, dst, node_ids, move):
    """Copies (`move`: moves) the vector rows of the nodes `node_ids` from session `src` to session `dst`, each (sid, tree),
    re-keying every row's JSONL line by message uuid to the line `dst` holds it at.

    shortcut: a tree written before message uuids existed maps only each node's prompt line; the other rows of its nodes
    are not copied (and dropped from `src` when moved), and the next embedding pass makes them again.
    """
    nodes, dst_nodes, node_ids = {}, {n["node_id"]: n for n in dst[1].get("structure", [])}, set(node_ids)
    for src_node in src[1].get("structure", []):
        dst_node = dst_nodes.get(src_node["node_id"])
        if dst_node is None or src_node["node_id"] not in node_ids:
            continue
        src_line, dst_line = src_node["jsonl_lines"][0], dst_node["jsonl_lines"][0]
        by_uuid = {
            u: int(n) for n, u in (dst_node.get("message_uuids") or {str(dst_line): dst_node["node_id"]}).items()
        }
        nodes[src_line] = (
            dst_line,
            {
                int(n): by_uuid[u]
                for n, u in (src_node.get("message_uuids") or {str(src_line): src_node["node_id"]}).items()
                if u in by_uuid
            },
        )
    if nodes:
        vectors.hand_off(root, session_index(root, src[0]), session_index(root, dst[0]), nodes, move)


def _hand_off(root, sid):
    """Before a session is deleted: each node of it goes to the earliest remaining fork whose JSONL holds it. The forks
    are rebuilt in creation order with no LLM call, so each takes the nodes no earlier fork holds, with the summary and
    the vector rows of the node; their keyword documents come from the rebuild."""
    forks = []
    for folder in sorted((root / "sessions").glob("*")):
        key = _holder_of(folder)[0]
        if key and sid in _read_json(folder / "meta.json", {}).get("forked_from", []):
            forks.append(key)
    for key in sorted(forks, key=_creation_order):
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
    tree = _read_json(data_dir() / "sessions" / sid / "tree.json", {})
    kept = {n["node_id"] for n in tree.get("structure", [])}
    try:
        raw = (path or find_jsonl(sid)).read_bytes().split(b"\n")
    except FileNotFoundError:  # deleted since the caller listed it
        raise SessionNotFound(sid) from None
    nodes = mirror.nodes_of(mirror.parse(raw), len(raw), sid)
    finished = _read_json(data_dir() / "setup.json", {}).get("finished")
    after = bool(finished) and any(mirror.parse_time(n["time"]) > mirror.parse_time(finished) for n in nodes)
    found = []
    for node in nodes:
        if node["uuid"] in kept:
            found.append((node["line"], node["line"], node["text"]))
            found += [(node["line"], number, text) for number, _, text in node["replies"]]
    return after, found


def kept_nodes(sid):
    """The typed-prompt nodes (text, replies, files) of an indexed session that its tree keeps, in tree order."""
    kept = {n["node_id"] for n in _read_json(data_dir() / "sessions" / sid / "tree.json", {}).get("structure", [])}
    raw = find_jsonl(sid).read_bytes().split(b"\n")
    return [n for n in mirror.nodes_of(mirror.parse(raw), len(raw), sid) if n["uuid"] in kept]


_PERIOD = re.compile(r"(\d{4})-(0[1-9]|1[0-2])|(\d+)([dwm])")


def period_bounds(period):
    """(start, end) epoch seconds of a `YYYY-MM` or `Nd`/`Nw`/`Nm` period, local time; None for anything else."""
    found = _PERIOD.fullmatch(period)
    if not found:
        return None
    try:
        return _bounds_of(found)
    except (ValueError, OverflowError):
        return None


def _bounds_of(found):
    now = datetime.now()
    if found.group(1):
        year, month = int(found.group(1)), int(found.group(2))
        end = datetime(year + month // 12, month % 12 + 1, 1)
        return datetime(year, month, 1).timestamp(), end.timestamp()
    n, unit = int(found.group(3)), found.group(4)
    if unit != "m":
        return time.time() - n * (1 if unit == "d" else 7) * 86400, float("inf")
    year, month = divmod(now.year * 12 + now.month - 1 - n, 12)
    day = min(now.day, calendar.monthrange(year, month + 1)[1])
    return now.replace(year=year, month=month + 1, day=day).timestamp(), float("inf")


def history(period=None):
    """[(JSONL modification time, session id)] of the sessions last written in `period`, or of every session, newest first."""
    return [(mtime, path.stem) for mtime, path in scan(period)]


def scan(period=None):
    """[(JSONL modification time, path)] of the sessions last written in `period`, or of every session, newest first.

    shortcut: a period selects by JSONL modification time, so a resumed old session counts as recent.
    """
    bounds = period_bounds(period) if period else (0, float("inf"))
    found = []
    for path in projects_dir().glob("*/*.jsonl"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if bounds[0] <= mtime < bounds[1]:
            found.append((mtime, path))
    return sorted(found, reverse=True)
