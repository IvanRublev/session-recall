"""Explicit keyword search: rank the indexed sessions and print the top 10 (design sections 5 and 6.1)."""

from datetime import datetime, timezone

from ..core import config
from . import explicit
from ..index import keyword, mirror
from ..vector import vectors
from ..index.indexer import SessionNotFound, _read_json, find_jsonl
from ..core.paths import data_dir

PROJECT_BOOST = 1.05
VECTOR_PROJECT_BOOST = 0.05
RRF_K = 60
SHOWN = 10


def _project_of(sid):
    try:
        return find_jsonl(sid).parent.name if sid else None
    except SessionNotFound:
        return None


def _decay(last_prompt_time, now):
    days = max(0.0, (now - mirror.parse_time(last_prompt_time)).total_seconds() / 86400)
    floor = config.get("decay_floor")
    return floor + (1 - floor) * 0.5 ** (days / config.get("decay_half_life_days"))


def _meta(sid):
    meta = _read_json(data_dir() / "sessions" / sid / "meta.json", None)
    return meta if meta and meta.get("last_prompt_time") else None


class Query:
    """What one search computes once: the question, its vector (None without vectors) and its BM25 hits,
    `{sid: [(JSONL line, score)]}` best first, without the current session."""

    def __init__(self, text, current_sid=None, embed=None):
        self.text, self.current_sid = text, current_sid
        self.vector = embed(text) if embed is not None and vectors.exists(data_dir()) else None
        self.hits = {}
        for sid, line, score in keyword.search(text, current_sid):
            self.hits.setdefault(sid, []).append((line, score))


def _vector_scores(query, project):
    """{sid: (best chunk cosine + 0.05 in the current project, meta)} of the sessions whose `vectors` flag is set."""
    root = data_dir()
    if query.vector is None:
        return {}
    sessions = _read_json(root / "sessions.json", {})
    best = {}
    try:
        scores = vectors.scores(root, query.vector)
    except OSError:
        return {}  # a segment compacted away mid-read: this search falls back to keyword-only
    for idx, cosine in scores.items():
        sid = sessions.get(str(idx))
        meta = _meta(sid) if sid and sid != query.current_sid else None
        if meta and meta.get("vectors"):
            best[sid] = (cosine + (VECTOR_PROJECT_BOOST if meta.get("project") == project else 0), meta)
    return best


def _ranks(scored):
    """{sid: rank from 1} best score first, ties by session id."""
    return {sid: n for n, sid in enumerate(sorted(scored, key=lambda sid: (-scored[sid][0], sid)), 1)}


def rank(query, current_sid=None, embed=None, limit=SHOWN):
    """[(final score, sid, meta)] best first, at most `limit`, without the current session.

    A session's keyword score is its best message's BM25 score, times 1.05 in the current project; its vector
    score is its best chunk's cosine to `embed(query)`, plus 0.05 in the current project, when its `vectors`
    flag is set. The fused score is 1/(60 + rank) summed over the lists the session is in, times the recency decay.
    `query` is the question text or a `Query`.
    """
    if not isinstance(query, Query):
        query = Query(query, current_sid, embed)
    now = datetime.now(timezone.utc)
    project = _project_of(query.current_sid)
    best = {}
    for sid, found in query.hits.items():
        meta = _meta(sid)
        if meta:
            best[sid] = (found[0][1] * (PROJECT_BOOST if meta.get("project") == project else 1), meta)
    by_vector = _vector_scores(query, project)
    lists = [_ranks(best), _ranks(by_vector)]
    final = [
        (
            sum(1 / (RRF_K + r[sid]) for r in lists if sid in r)
            * _decay((best.get(sid) or by_vector[sid])[1]["last_prompt_time"], now),
            sid,
            (best.get(sid) or by_vector[sid])[1],
        )
        for sid in set(best) | set(by_vector)
    ]
    return sorted(final, key=lambda row: (-row[0], row[1]))[:limit]


def _first_prompt(sid):
    tree = _read_json(data_dir() / "sessions" / sid / "tree.json", {})
    title = next((n["title"] for n in tree.get("structure", [])), "")
    return title if len(title) <= 80 else title[:79] + "…"


def _top(rows):
    return "\n".join(
        "%d. %s  %s  %s  %.4f  [%s]"
        % (
            n,
            mirror.parse_time(meta["first_ts"]).astimezone().strftime("%Y-%m-%d"),
            meta["project"],
            _first_prompt(sid),
            score,
            sid,
        )
        for n, (score, sid, meta) in enumerate(rows, 1)
    )


def run(query, current_sid=None, embed=None, send=None, want=None):
    """The printed result of an explicit search. The top 10 go out through `send(reply dict)` at once, then the
    Haiku stage (explicit.py) judges the top 30 and its text is returned; without `send` the top 10 alone are returned.
    `want(session ids)` is told the sessions the result points into."""
    if keyword.doc_count() == 0:
        return "session-recall: nothing indexed yet. Run /session-recall index."
    found = Query(query, current_sid, embed)
    rows = rank(found, limit=max(SHOWN, int(config.get("explicit_candidates"))))
    if not rows:
        return "session-recall: no matches."
    if send is None:
        return _top(rows[:SHOWN])
    send({"output": _top(rows[:SHOWN])})
    return explicit.run(found, rows, send, want)
