"""Keyword index: one tantivy document per typed prompt and Claude text message."""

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


def replace_sessions(sessions):
    """Makes each message list in `sessions`, [(sid, [(jsonl line, text)])], that session's documents. One commit."""
    writer = _index().writer(heap_size=15_000_000, num_threads=1)
    for sid, messages in sessions:
        writer.delete_documents("sid", sid)
        for line, text in messages:
            key = "%s:%d" % (sid, line)
            writer.delete_documents("key", key)
            writer.add_document(tantivy.Document(body=text[:BODY_CHARS], sid=sid, line=line, key=key))
    writer.commit()


def replace_session(sid, messages):
    replace_sessions([(sid, messages)])


def delete_session(sid):
    writer = _index().writer(heap_size=15_000_000, num_threads=1)
    writer.delete_documents("sid", sid)
    writer.commit()


def keep_only(sids):
    """Deletes the documents of every session not in `sids`.

    shortcut: reads every stored sid into memory, switch to a terms dictionary walk past ~1M messages.
    """
    if not _path().exists():
        return
    index = _index()
    searcher = index.searcher()
    if searcher.num_docs == 0:
        return
    held = {searcher.doc(a)["sid"][0] for _, a in searcher.search(tantivy.Query.all_query(), searcher.num_docs).hits}
    if held <= set(sids):
        return
    writer = index.writer(heap_size=15_000_000, num_threads=1)
    for sid in held - set(sids):
        writer.delete_documents("sid", sid)
    writer.commit()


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
