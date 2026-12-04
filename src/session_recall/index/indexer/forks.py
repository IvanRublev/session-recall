"""Decide which indexed session keeps each node of a forked conversation, and move the vector rows that follow a node."""

import os
from collections import namedtuple
from functools import cmp_to_key

from .. import mirror
from . import store
from ...vector import vectors
from ...core.birthtime import birth_time

Claim = namedtuple("Claim", "kept forked_from taken heirs summaries")


def _created_first(a, b):
    """a, b: (sid, first record time, birth time or None). Earliest first record wins;
    on a tie the older JSONL by birth time; without birth times the lower session id."""
    (sid_a, ts_a, birth_a), (sid_b, ts_b, birth_b) = a, b
    if ts_a != ts_b:
        return ts_a < ts_b
    if birth_a is not None and birth_b is not None and birth_a != birth_b:
        return birth_a < birth_b
    return sid_a < sid_b


creation_order = cmp_to_key(lambda a, b: -1 if _created_first(a, b) else 1)  # sort key over session keys


held_cache = {}  # session folder name -> (file stamps, sort key, node ids), for the daemon's many index calls


def _stamp(path):
    info = path.stat()
    return info.st_mtime_ns, info.st_size


staged = {}  # sessions of the running group with their mirror and tree written: {sid: (session key, tree)}


def holder_of(folder):
    """(sort key, node ids) of an indexed session folder; (None, set()) when it cannot hold nodes."""
    meta, tree = store.read_json(folder / "meta.json", None), store.read_json(folder / "tree.json", None)
    jsonl = meta.get("jsonl") if meta else None
    if not tree or not jsonl or not meta.get("first_ts"):
        return None, set()
    birth = birth_time(jsonl) if os.path.exists(jsonl) else None
    return (folder.name, mirror.parse_time(meta["first_ts"]), birth), {n["node_id"] for n in tree["structure"]}


def _cached_holder(folder):
    """`holder_of(folder)` from the cache, reread when the stamps of its files changed; None when they are gone.

    shortcut: a folder is reread when the mtime or size of its meta.json or tree.json changes,
    so two rewrites of the same size inside one timestamp tick go unseen; compare content hashes then.
    """
    try:
        stamp = (_stamp(folder / "meta.json"), _stamp(folder / "tree.json"))
    except OSError:
        held_cache.pop(folder.name, None)
        return None
    cached = held_cache.get(folder.name)
    if cached is None or cached[0] != stamp:
        cached = held_cache[folder.name] = (stamp,) + holder_of(folder)
    return cached[1:]


def _indexed_holders(root, skip, ids):
    """(folder name, session key, tree, shared node ids) of each indexed session outside `skip` that holds a node of `ids`."""
    for folder in sorted((root / "sessions").glob("*")):
        cached = None if folder.name in skip else _cached_holder(folder)
        if cached is None or cached[0] is None or not ids & cached[1]:
            continue
        tree = store.read_json(folder / "tree.json", None)
        if tree:
            yield folder.name, cached[0], tree, ids & cached[1]


def _add(held, node_ids, key, tree):
    for node_id in node_ids:
        held.setdefault(node_id, []).append((key, tree))


def holders(root, sid, ids, gone=None):
    """{node_id: [(session key, tree)]} for the node ids in `ids` that another indexed session holds, `gone` not counted."""
    held, seen = {}, set()
    for name, key, tree, shared in _indexed_holders(root, (sid, gone), ids):
        seen.add(name)
        _add(held, shared, key, tree)
    for other, (key, tree) in staged.items():  # indexed earlier in the group, its meta.json not written yet
        if other not in (sid, gone) and other not in seen:
            _add(held, ids & {n["node_id"] for n in tree["structure"]}, key, tree)
    return held


def _summaries(*trees):
    """{node id: summary} of the trees, a later tree winning."""
    return {n["node_id"]: n["summary"] for tree in trees for n in tree.get("structure", []) if "summary" in n}


def _adopt_summary(summaries, node_id, tree):
    for n in tree["structure"]:
        if n["node_id"] == node_id and "summary" in n:
            summaries.setdefault(node_id, n["summary"])


def claim_nodes(nodes, held, me, old_tree, gone_tree):
    """Which of `nodes` the session with key `me` keeps: the ones no earlier session holds. `held` is `holders(...)`. A `Claim` of the kept nodes,
    the sessions it forked from, the sessions it takes nodes from (`taken`), the earliest holder of each node it held and
    drops (`heirs`: {sid: (tree, [node ids])}) and the summaries the kept nodes carry over."""
    summaries = _summaries(gone_tree, old_tree)
    old_ids = {n["node_id"] for n in old_tree.get("structure", [])}
    kept, forked_from, taken, heirs = [], set(), set(), {}
    for node in nodes:
        others = held.get(node["uuid"], [])
        earlier = [(key, tree) for key, tree in others if _created_first(key, me)]
        if earlier:
            forked_from.update(key[0] for key, _ in earlier)
            if node["uuid"] in old_ids:  # this session held it: the earliest holder takes its vectors
                key, tree = min(earlier, key=lambda found: creation_order(found[0]))
                heirs.setdefault(key[0], (tree, []))[1].append(node["uuid"])
            continue
        kept.append(node)
        for key, tree in others:
            taken.add(key[0])
            _adopt_summary(summaries, node["uuid"], tree)
    return Claim(kept, forked_from, taken, heirs, summaries)


def hand_to_heirs(root, sid, old_tree, heirs):
    """Moves the vector rows of the nodes session `sid` drops to the heir that keeps each, and marks that heir's vectors.
    Runs before the session drops the nodes, so a kill here is redone by the next run."""
    for heir, (heir_tree, ids) in heirs.items():
        move_vectors(root, (sid, old_tree), (heir, heir_tree), ids, move=True)
        meta_path = root / "sessions" / heir / "meta.json"
        heir_meta = store.read_json(meta_path, {})
        store.write_json(meta_path, dict(heir_meta, vectors=vectors.has_rows(root, store.session_index(root, heir))))


def move_vectors(root, src, dst, node_ids, move):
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
        vectors.hand_off(root, store.session_index(root, src[0]), store.session_index(root, dst[0]), nodes, move)
