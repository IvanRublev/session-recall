"""The files of a vector segment: listing and numbering, the owners list, and the crash-safe write of a new segment."""

import json
import os
import re

_SEGMENT = re.compile(r"chunks-(\d+)\.ids\.npy")


def _segments(root):
    """[(vectors file, ids file)] in number order."""
    found = sorted((root / "vectors").glob("chunks-*.ids.npy"))
    return [(f.with_name(f.name.replace(".ids.npy", ".npy")), f) for f in found if _SEGMENT.fullmatch(f.name)]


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
