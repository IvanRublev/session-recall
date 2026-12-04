"""Vector segments in the data folder: `vectors/chunks-NNN.npy` float32 rows next to `chunks-NNN.ids.npy`,
int64 rows of (session index, node id, JSONL line, char_start); a node id is the JSONL line of its typed prompt."""

import json
import os
import re

from ..core import config

_SEGMENT = re.compile(r"chunks-(\d+)\.ids\.npy")
_LEFTOVER = re.compile(r"chunks-(\d+)\.(?:npy|owners\.json)")


def _segments(root):
    """[(vectors file, ids file)] in number order."""
    found = sorted((root / "vectors").glob("chunks-*.ids.npy"))
    return [(f.with_name(f.name.replace(".ids.npy", ".npy")), f) for f in found if _SEGMENT.fullmatch(f.name)]


def exists(root):
    return bool(_segments(root))


def _crash(point):
    if os.environ.get("SESSION_RECALL_TEST_CRASH") == point:
        os._exit(9)  # test seam: a daemon killed at this point of a segment write


def _owners_file(ids_file):
    return ids_file.with_name(ids_file.name.replace(".ids.npy", ".owners.json"))


def _owners_of(ids):
    """The distinct session indexes of an ids array (its first column)."""
    import numpy

    return numpy.unique(ids[ids.dtype.names[0]] if ids.dtype.names else ids[:, 0]).tolist()


def _read_owners(ids_file):
    """The session indexes listed next to a segment, or None when the file is absent, unreadable or not a list of integers."""
    try:
        listed = json.loads(_owners_file(ids_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(listed, list) and all(isinstance(i, int) and not isinstance(i, bool) for i in listed)
    return listed if ok else None


def _write_owners(ids_file, owners):
    path = _owners_file(ids_file)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(owners), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _load_ids(ids_file):
    import numpy

    return numpy.load(str(ids_file), allow_pickle=False)


def _write(root, ids, rows):
    """Writes the next segment; its owners file goes in first and its ids file last, because a segment counts once its
    ids file exists and a crash must leave a list that holds at least the segment's session indexes."""
    import numpy

    folder = root / "vectors"
    folder.mkdir(parents=True, exist_ok=True)
    number = max((int(_SEGMENT.fullmatch(i.name).group(1)) for _, i in _segments(root)), default=-1) + 1
    swaps = []
    for name, array in (
        ("chunks-%03d.npy", rows.astype("float32", copy=False)),
        ("chunks-%03d.ids.npy", ids.astype("int64", copy=False)),
    ):
        path = folder / (name % number)
        tmp = path.with_name(path.name + ".tmp")
        with open(str(tmp), "wb") as handle:
            numpy.save(handle, array)
        swaps.append((tmp, path))
    _write_owners(folder / ("chunks-%03d.ids.npy" % number), _owners_of(ids))
    _crash("owners-before-ids")
    for tmp, path in swaps:
        os.replace(str(tmp), str(path))


def append(root, ids, rows):
    """Adds `rows` (one vector per row of `ids`) as new segments of at most `segment_rows` rows; earlier segments stay as they are."""
    size = int(config.get("segment_rows"))
    for start in range(0, max(len(ids), 1), size):
        _write(root, ids[start : start + size], rows[start : start + size])


def _ids(root):
    segments = _segments(root)
    if not segments:
        return []
    import numpy

    return [numpy.load(str(i), allow_pickle=False) for _, i in segments]


def lines_of(root, session_idx):
    """The JSONL lines of the session's messages that have vectors."""
    return {int(line) for ids in _ids(root) for line in ids[ids[:, 0] == session_idx][:, 2]}


def has_rows(root, session_idx):
    return any((ids[:, 0] == session_idx).any() for ids in _ids(root))


def _cosines(vectors_file, ids_file, query, session_idx=None):
    """(ids, cosine of each row with `query`) of one segment, through a read-only memory map in slices of `segment_rows`
    rows; with `session_idx`, only that session's rows. The map is released when this returns."""
    import numpy

    ids = numpy.load(str(ids_file), allow_pickle=False)
    rows = numpy.load(str(vectors_file), mmap_mode="r", allow_pickle=False)
    size = int(config.get("segment_rows"))
    if session_idx is not None:
        picked = numpy.flatnonzero(ids[:, 0] == session_idx)
        ids = ids[picked]
    cosine = numpy.empty(len(ids), "float32")
    for start in range(0, len(ids), size):
        cosine[start : start + size] = (
            rows[start : start + size] if session_idx is None else rows[picked[start : start + size]]
        ) @ query
    return ids, cosine


def scores(root, query):
    """{session index: best chunk cosine} for a unit-length query vector."""
    import numpy

    query = numpy.asarray(query, dtype="float32")
    best = {}
    for vectors_file, ids_file in _segments(root):
        ids, cosine = _cosines(vectors_file, ids_file, query)
        if len(ids):
            owners, inverse = numpy.unique(ids[:, 0], return_inverse=True)
            top = numpy.full(len(owners), -2.0, dtype="float32")
            numpy.maximum.at(top, inverse, cosine)
            for owner, value in zip(owners.tolist(), top.tolist()):
                best[owner] = max(best.get(owner, value), value)
    return best


def message_scores(root, query, session_idx):
    """{JSONL line: (best chunk cosine, char_start of that chunk)} of the session's messages that have vectors."""
    import numpy

    query = numpy.asarray(query, dtype="float32")
    best = {}
    for vectors_file, ids_file in _segments(root):
        ids, cosine = _cosines(vectors_file, ids_file, query, session_idx)
        for (_, _, line, start), value in zip(ids.tolist(), cosine.tolist()):
            if line not in best or value > best[line][0]:
                best[line] = (value, start)
    return best


def _delete(vectors_file, ids_file):
    """Deletes a segment: the ids file first, so a crash leaves files that are no segment."""
    ids_file.unlink()
    vectors_file.unlink()
    _owners_file(ids_file).unlink(missing_ok=True)


def compact(root, max_segments):
    """Deletes segments left empty by pruning; when more than `max_segments` segments are small (fewer than
    `segment_rows` rows), writes their rows again, in number order, as full segments plus one with the remainder.
    Full segments are never read or rewritten.

    shortcut: a crash between writing the repacked segments and deleting the old ones leaves duplicate rows,
    which search and `lines_of` tolerate; the next repack drops none of them.
    """
    import numpy

    size = int(config.get("segment_rows"))
    segments = _segments(root)
    held = {_SEGMENT.fullmatch(i.name).group(1) for _, i in segments}
    for leftover in (root / "vectors").glob("chunks-*"):  # a write that crashed before its ids swap
        match = _LEFTOVER.fullmatch(leftover.name)
        if match and match.group(1) not in held:
            leftover.unlink()
    small = []
    for vectors_file, ids_file in segments:
        count = len(numpy.load(str(ids_file), mmap_mode="r", allow_pickle=False))
        if not count:
            _delete(vectors_file, ids_file)
        elif count < size:
            small.append((vectors_file, ids_file))
    if len(small) > max_segments:
        rows, ids, filled = numpy.empty((size, 768), "float32"), numpy.empty((size, 4), "int64"), 0
        for vectors_file, ids_file in small:
            more_rows, more_ids = (
                numpy.load(str(vectors_file), allow_pickle=False),
                numpy.load(str(ids_file), allow_pickle=False),
            )
            start = 0
            while start < len(more_ids):
                take = min(size - filled, len(more_ids) - start)
                rows[filled : filled + take], ids[filled : filled + take] = (
                    more_rows[start : start + take],
                    more_ids[start : start + take],
                )
                filled, start = filled + take, start + take
                if filled == size:
                    _write(root, ids, rows)
                    filled = 0
        if filled:
            _write(root, ids[:filled], rows[:filled])
        for vectors_file, ids_file in small:
            _delete(vectors_file, ids_file)


def prune(root, session_idxs):
    """Drops the vector rows of sessions outside `session_idxs` from every `vectors/chunks-NNN` segment.

    A segment is `chunks-NNN.npy` (one row per id) next to `chunks-NNN.ids.npy`, whose first column is the session index.
    A segment whose `chunks-NNN.owners.json` lists only wanted sessions is not loaded; any other is loaded once and left
    with an exact list.
    """
    ids_files = sorted((root / "vectors").glob("chunks-*.ids.npy"))
    if not ids_files:
        return
    import numpy

    wanted = {int(i) for i in session_idxs}
    for ids_file in ids_files:
        listed = _read_owners(ids_file)
        if listed is not None and wanted.issuperset(listed):
            continue
        ids = _load_ids(ids_file)
        owners = _owners_of(ids)
        keep = numpy.isin(ids[ids.dtype.names[0]] if ids.dtype.names else ids[:, 0], list(wanted))
        if not keep.all():
            _keep_rows(ids_file, keep, ids)
        elif listed != owners:
            _write_owners(ids_file, owners)


def _keep_rows(ids_file, keep, ids=None):
    """Rewrites a segment with only its rows where `keep` is true; both files swap in after both temp files exist,
    then the exact owners list follows. `ids` is the segment's ids when the caller has loaded them."""
    import numpy

    if keep.all():
        return
    ids = _load_ids(ids_file) if ids is None else ids
    vectors_file = ids_file.with_name(ids_file.name.replace(".ids.npy", ".npy"))
    rows = numpy.load(str(vectors_file), allow_pickle=False)
    swaps = []
    for path, kept in ((vectors_file, rows[keep]), (ids_file, ids[keep])):
        tmp = path.with_name(path.name + ".tmp")
        with open(str(tmp), "wb") as handle:
            numpy.save(handle, kept)
        swaps.append((tmp, path))
    for tmp, path in swaps:
        os.replace(str(tmp), str(path))
    _crash("rewrite-before-owners")
    _write_owners(ids_file, _owners_of(ids[keep]))


def hand_off(root, src_idx, dst_idx, nodes, move):
    """Gives session `dst_idx` the rows of session `src_idx` for the nodes in `nodes`, {src node line: (dst node line,
    {src message line: dst message line})}. A row keeps its `char_start`; a row whose message has no counterpart is not copied,
    and a row `dst_idx` already holds is not added again. `move` also drops the source rows of those nodes."""
    if not _segments(root):
        return
    import numpy

    held, found, mine = set(), {}, []
    for vectors_file, ids_file in _segments(root):
        ids = numpy.load(str(ids_file), allow_pickle=False)
        held |= {tuple(r) for r in ids[ids[:, 0] == dst_idx].tolist()}
        chosen = (ids[:, 0] == src_idx) & numpy.isin(ids[:, 1], list(nodes))
        mine.append((ids_file, chosen))
        if chosen.any():
            for row, (_, node, line, start) in zip(
                numpy.load(str(vectors_file), allow_pickle=False)[chosen], ids[chosen].tolist()
            ):
                if line in nodes[node][1]:
                    found.setdefault((dst_idx, nodes[node][0], nodes[node][1][line], start), row)
    fresh = [key for key in found if key not in held]
    if fresh:
        _write(root, numpy.array(fresh), numpy.array([found[key] for key in fresh]))
    if move:
        for ids_file, chosen in mine:
            _keep_rows(ids_file, ~chosen)
