"""Cosine scores of a query vector against the stored segments."""

from ..core import config
from .segments import _segments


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
