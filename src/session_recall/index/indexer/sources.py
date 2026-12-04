"""Find the JSONL files of Claude Code sessions under the projects folder."""

import re

from ...core.paths import projects_dir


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
