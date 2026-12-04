"""Keyword index: one tantivy document per typed prompt and Claude text message."""

import json
import os
import re

import tantivy

from ..core.paths import data_dir

BODY_CHARS = 4000
TOP_MESSAGES = 500
_NOT_WORD = re.compile(r"[\W_]+")


def _path():
    return data_dir() / "keyword"


def _index():
    builder = tantivy.SchemaBuilder()
    builder.add_text_field("body", stored=False, tokenizer_name="en_stem")
    builder.add_text_field("sid", stored=True, tokenizer_name="raw")
    builder.add_integer_field("line", stored=True, indexed=True)
    builder.add_text_field("key", stored=False, tokenizer_name="raw")
    _path().mkdir(parents=True, exist_ok=True)
    return tantivy.Index(builder.build(), path=str(_path()))


def _sids_path():
    return data_dir() / "keyword-sids.json"


def _read_sids():
    """The session ids `keyword-sids.json` lists, or None when it is absent, unreadable or not a list of strings."""
    try:
        listed = json.loads(_sids_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return set(listed) if isinstance(listed, list) and all(isinstance(s, str) for s in listed) else None


def _write_sids(sids):
    path = _sids_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(sorted(sids)), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _crash(point):
    if os.environ.get("SESSION_RECALL_TEST_CRASH") == point:
        os._exit(9)  # test seam: a daemon killed at this point of a keyword write


def _scan(index):
    """The session ids of every document, the repair path for a missing `keyword-sids.json`.

    shortcut: fetches every document, so the cost grows with messages; matters on a large index whose file is lost.
    """
    searcher = index.searcher()
    return {searcher.doc(a)["sid"][0] for _, a in searcher.search(tantivy.Query.all_query(), searcher.num_docs).hits}


def _list_before_commit(index, sids):
    """Adds `sids` to the file before the commit that makes their documents visible. A missing file is not
    created while the index holds documents, since the list would lack the old sessions; `keep_only` rebuilds it."""
    listed = _read_sids()
    if listed is None:
        if index.searcher().num_docs:
            return
        listed = set()
    if not set(sids) <= listed:
        _write_sids(listed | set(sids))


def replace_sessions(sessions):
    """Makes each message list in `sessions`, [(sid, [(jsonl line, text)])], that session's documents. One commit."""
    index = _index()
    _list_before_commit(index, [sid for sid, _ in sessions])
    writer = index.writer(heap_size=15_000_000, num_threads=1)
    for sid, messages in sessions:
        writer.delete_documents("sid", sid)
        for line, text in messages:
            key = "%s:%d" % (sid, line)
            writer.delete_documents("key", key)
            writer.add_document(tantivy.Document(body=text[:BODY_CHARS], sid=sid, line=line, key=key))
    _crash("sids-before-commit")
    writer.commit()


def replace_session(sid, messages):
    replace_sessions([(sid, messages)])


def delete_session(sid):
    writer = _index().writer(heap_size=15_000_000, num_threads=1)
    writer.delete_documents("sid", sid)
    writer.commit()
    _crash("commit-before-sids")
    listed = _read_sids()
    if listed and sid in listed:
        _write_sids(listed - {sid})


def keep_only(sids):
    """Deletes the documents of every session not in `sids`, finding them in `keyword-sids.json`."""
    if not _path().exists():
        return
    index = _index()
    if index.searcher().num_docs == 0:
        return
    held = _read_sids()
    if held is None:
        held = _scan(index)
        _write_sids(held)
    stale = held - set(sids)
    if not stale:
        return
    writer = index.writer(heap_size=15_000_000, num_threads=1)
    for sid in stale:
        writer.delete_documents("sid", sid)
    _crash("sids-before-commit")
    writer.commit()
    _crash("commit-before-sids")
    _write_sids(held - stale)


def doc_count():
    return _index().searcher().num_docs if _path().exists() else 0


def search(query, skip_sid=None):
    """[(sid, jsonl line, BM25 score)], best first, at most TOP_MESSAGES, none of session `skip_sid`;
    [] when the query has no words.

    Punctuation is stripped and the query lowercased, so quotes, colons, brackets and AND/OR/NOT
    in a query are plain words to tantivy's query parser.
    """
    words = _NOT_WORD.sub(" ", query).strip().lower()
    if not words or not _path().exists():
        return []
    index = _index()
    searcher = index.searcher()
    parsed = index.parse_query(words, ["body"])
    if skip_sid:
        parsed = tantivy.Query.boolean_query(
            [
                (tantivy.Occur.Must, parsed),
                (tantivy.Occur.MustNot, tantivy.Query.term_query(index.schema, "sid", skip_sid)),
            ]
        )
    hits = searcher.search(parsed, TOP_MESSAGES).hits
    return [(doc["sid"][0], doc["line"][0], score) for score, doc in ((s, searcher.doc(a)) for s, a in hits)]
